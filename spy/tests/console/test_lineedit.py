import builtins
import inspect
import sys
from pathlib import Path
from typing import Callable, Optional

import pytest

import spy.console.lineedit as lineedit
from spy.console.lineedit import (
    PlainEditor,
    PyreplEditor,
    _import_backend,
    is_complete,
    make_editor,
    strip_final_indent,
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


def test_strip_final_indent():
    assert strip_final_indent("for i in x:\n    y\n    ") == "for i in x:\n    y\n"
    assert strip_final_indent("for i in x:\n\t") == "for i in x:\n"
    # not an auto-indent: the indentation does not follow a newline
    assert strip_final_indent("x = 1  ") == "x = 1  "
    assert strip_final_indent("    ") == "    "
    assert strip_final_indent("") == ""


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

    def test_line_buffer(self):
        # no live buffer without a real editor
        editor = PlainEditor(lambda prompt: "x = 1")
        assert editor.line_buffer() == ""


class FakeBackend:
    """
    A module-like object with the _pyrepl.readline API, which records the calls.
    """

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.history_length: Optional[int] = None
        self.delims: Optional[str] = "default delims"
        self.completer: Optional[Callable[[str, int], Optional[str]]] = None
        self.history: list[str] = []
        self.line_buffer_text = ""
        self.files_read: list[str] = []
        self.files_written: list[str] = []
        self.raise_on_read = False
        self.raise_on_write = False
        self.next_block = "x = 1"

    def set_history_length(self, n: int) -> None:
        self.calls.append(("set_history_length", n))
        self.history_length = n

    def get_completer(self):
        return self.completer

    def set_completer(self, completer) -> None:
        self.calls.append(("set_completer", completer))
        self.completer = completer

    def get_completer_delims(self) -> Optional[str]:
        return self.delims

    def set_completer_delims(self, delims: str) -> None:
        self.calls.append(("set_completer_delims", delims))
        self.delims = delims

    def get_current_history_length(self) -> int:
        return len(self.history)

    def get_history_item(self, i: int) -> str:
        # like readline, items are 1-based
        return self.history[i - 1]

    def clear_history(self) -> None:
        self.calls.append(("clear_history",))
        self.history = []

    def add_history(self, item: str) -> None:
        self.calls.append(("add_history", item))
        self.history.append(item)

    def get_line_buffer(self) -> str:
        return self.line_buffer_text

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

    def multiline_input(self, more_lines, ps1: str, ps2: str) -> str:
        self.calls.append(("multiline_input", more_lines, ps1, ps2))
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

        received = []

        def more_lines(text: str) -> bool:
            received.append(text)
            return True

        res = editor.read_block(">>> ", "... ", more_lines)
        assert isinstance(res, str)
        assert res == "for i in x:\n    y\n"
        name, callback, ps1, ps2 = backend.calls[-1]
        assert (name, ps1, ps2) == ("multiline_input", ">>> ", "... ")
        # _pyrepl auto-indents new lines: the indentation is hidden from more_lines
        assert callback("for i in x:\n    y\n    ") is True
        assert callback("x = 1") is True
        assert received == ["for i in x:\n    y\n", "x = 1"]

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

    def test_line_buffer_delegates_to_the_backend(self):
        backend = FakeBackend()
        backend.line_buffer_text = "print c"
        editor = PyreplEditor(backend, completer, None)  # type: ignore
        assert editor.line_buffer() == "print c"

    def test_close_restores_the_state_of_the_caller(self, tmp_path):
        # e.g. `breakpoint()` called by code run in another prompt
        def outer(text: str, state: int) -> Optional[str]:
            return None

        backend = FakeBackend()
        backend.completer = outer
        backend.delims = "outer delims"
        backend.history = ["outer1", "outer2"]
        history_file = tmp_path / "history"
        editor = PyreplEditor(backend, completer, history_file)  # type: ignore
        # the state of the caller was saved, and its history cleared
        assert editor.old_completer is outer
        assert editor.old_delims == "outer delims"
        assert editor.old_history == ["outer1", "outer2"]
        assert backend.get_current_history_length() == 0
        assert backend.completer is completer
        backend.add_history("inner")
        editor.close()
        # the history was saved, then the state of the caller restored
        assert backend.files_written == [str(history_file)]
        assert backend.completer is outer
        assert backend.delims == "outer delims"
        assert backend.history == ["outer1", "outer2"]


class TestMakeEditor:
    def test_not_a_terminal_gives_plain_editor(self, monkeypatch):
        monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
        monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
        assert isinstance(make_editor(completer, None), PlainEditor)

    def test_import_error_gives_plain_editor(self, monkeypatch):
        monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
        monkeypatch.setattr(sys.stdout, "isatty", lambda: True)

        def raising_import() -> None:
            raise ImportError("no _pyrepl")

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
    # needs no terminal. The API of _pyrepl.readline is private and changes
    # between Python versions: this test runs in the py-versions workflow.
    pytest.importorskip("_pyrepl.readline")
    orig_input = builtins.input
    backend = _import_backend()
    # importing _pyrepl.readline must not change the builtin input for the process
    assert builtins.input is orig_input
    for fname in (
        "set_history_length",
        "get_completer",
        "set_completer",
        "get_completer_delims",
        "set_completer_delims",
        "get_current_history_length",
        "get_history_item",
        "clear_history",
        "add_history",
        "get_line_buffer",
        "read_history_file",
        "write_history_file",
        "multiline_input",
    ):
        assert callable(getattr(backend, fname)), fname
    # the arguments which PyreplEditor.read_block passes
    inspect.signature(backend.multiline_input).bind(lambda text: False, "> ", ". ")
