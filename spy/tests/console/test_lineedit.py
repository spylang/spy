import builtins
import sys
from pathlib import Path
from typing import Optional

import pytest

import spy.console.lineedit as lineedit
from spy.console.lineedit import (
    PlainEditor,
    PyreplEditor,
    _import_backend,
    is_complete,
    make_editor,
)
from spy.console.terminal import COMPLETER_DELIMS, HISTORY_LENGTH


def completer(text: str, state: int) -> Optional[str]:
    return None


class TestIsComplete:
    def test_complete_inputs(self):
        assert is_complete("x = 1")
        assert is_complete("x + 1")

    def test_incomplete_inputs(self):
        assert not is_complete("for i in range(3):")
        assert not is_complete("def f():\n    x = 1")

    def test_invalid_input_is_complete(self):
        # not valid Python: SPy must be the one reporting the error
        assert is_complete("x = = 1")


class TestPlainEditor:
    def test_single_line(self):
        lines = iter(["x = 1"])
        editor = PlainEditor(lambda prompt: next(lines))
        assert editor.read_block(">>> ", "... ", lambda text: False) == "x = 1"

    def test_multi_line_block(self):
        lines = iter(["for i in x:", "    y", "", "z"])
        prompts = []

        def read_line(prompt):
            prompts.append(prompt)
            return next(lines)

        def more_lines(text):
            return text.startswith("for") and not text.endswith("\n")

        editor = PlainEditor(read_line)
        assert editor.read_block("a ", "b ", more_lines) == "for i in x:\n    y\n"
        assert editor.read_block("a ", "b ", more_lines) == "z"
        assert prompts == ["a ", "b ", "b ", "a "]

    def test_eof(self):
        def read_line(prompt):
            raise EOFError

        editor = PlainEditor(read_line)
        with pytest.raises(EOFError):
            editor.read_block(">>> ", "... ", lambda text: True)


class FakeBackend:
    """
    A module-like object with the pyrepl.readline API, which records the calls.
    """

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.history_length: Optional[int] = None
        self.delims: Optional[str] = None
        self.completer = None
        self.files_read: list[str] = []
        self.files_written: list[str] = []
        self.raise_on_read = False
        self.raise_on_write = False
        self.next_block = "x = 1"

    def set_history_length(self, n: int) -> None:
        self.calls.append(("set_history_length", n))
        self.history_length = n

    def set_completer_delims(self, delims: str) -> None:
        self.calls.append(("set_completer_delims", delims))
        self.delims = delims

    def set_completer(self, completer) -> None:
        self.calls.append(("set_completer", completer))
        self.completer = completer

    def read_history_file(self, filename: str) -> None:
        self.calls.append(("read_history_file", filename))
        if self.raise_on_read:
            raise OSError("no such file")
        self.files_read.append(filename)

    def write_history_file(self, filename: str) -> None:
        self.calls.append(("write_history_file", filename))
        if self.raise_on_write:
            raise OSError("read-only file system")
        self.files_written.append(filename)

    def multiline_input(self, more_lines, ps1: str, ps2: str, get_bytes: bool):
        self.calls.append(("multiline_input", more_lines, ps1, ps2, get_bytes))
        return self.next_block


class TestPyreplEditor:
    def test_constructor_sets_up_the_backend(self, tmp_path):
        backend = FakeBackend()
        history_file = tmp_path / "history"
        history_file.write_text("x = 0\n")
        editor = PyreplEditor(backend, completer, history_file)  # type: ignore
        assert editor.backend is backend
        assert backend.history_length == HISTORY_LENGTH
        assert backend.delims == COMPLETER_DELIMS
        assert backend.completer is completer
        assert backend.files_read == [str(history_file)]

    def test_constructor_missing_history_file(self, tmp_path):
        backend = FakeBackend()
        backend.raise_on_read = True
        PyreplEditor(backend, completer, tmp_path / "missing")  # type: ignore

    def test_read_block(self):
        backend = FakeBackend()
        backend.next_block = "for i in x:\n    y\n"
        editor = PyreplEditor(backend, completer, None)  # type: ignore

        def more_lines(text: str) -> bool:
            return True

        res = editor.read_block(">>> ", "... ", more_lines)
        assert isinstance(res, str)
        assert res == "for i in x:\n    y\n"
        assert backend.calls[-1] == (
            "multiline_input",
            more_lines,
            ">>> ",
            "... ",
            False,
        )

    def test_close_writes_the_history(self, tmp_path):
        backend = FakeBackend()
        history_file = tmp_path / "history"
        editor = PyreplEditor(backend, completer, history_file)  # type: ignore
        editor.close()
        assert backend.files_written == [str(history_file)]

    def test_close_ignores_oserror(self, tmp_path):
        backend = FakeBackend()
        backend.raise_on_write = True
        editor = PyreplEditor(backend, completer, tmp_path / "history")  # type: ignore
        editor.close()  # no error

    def test_close_without_history_file(self):
        backend = FakeBackend()
        editor = PyreplEditor(backend, completer, None)  # type: ignore
        editor.close()
        assert backend.files_written == []


class TestMakeEditor:
    def test_not_a_terminal_gives_plain_editor(self, monkeypatch):
        monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
        monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
        assert isinstance(make_editor(completer, None), PlainEditor)

    def test_import_error_gives_plain_editor(self, monkeypatch):
        monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
        monkeypatch.setattr(sys.stdout, "isatty", lambda: True)

        def raising_import() -> None:
            raise ImportError("no pyrepl")

        monkeypatch.setattr(lineedit, "_import_backend", raising_import)
        assert isinstance(make_editor(completer, None), PlainEditor)

    def test_terminal_with_backend_gives_pyrepl_editor(self, monkeypatch, tmp_path):
        monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
        monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
        backend = FakeBackend()
        monkeypatch.setattr(lineedit, "_import_backend", lambda: backend)
        history_file = tmp_path / "history"
        editor = make_editor(completer, history_file)
        assert isinstance(editor, PyreplEditor)
        assert editor.backend is backend
        assert editor.history_file == history_file


def test_import_backend_smoke():
    # needs no terminal; skipped if pyrepl is not installed
    pytest.importorskip("pyrepl")
    orig_input = builtins.input
    backend = _import_backend()
    # importing pyrepl.readline must not change the builtin input for the process
    assert builtins.input is orig_input
    for fname in (
        "set_history_length",
        "set_completer_delims",
        "set_completer",
        "read_history_file",
        "write_history_file",
        "multiline_input",
    ):
        assert callable(getattr(backend, fname)), fname
