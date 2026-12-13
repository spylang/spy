"""
Interactive line editing for the SPy debugger (spdb).

This is the *only* module which imports `pyrepl`.

The user is asked for one *block* of input at a time. With pyrepl, the user
edits the whole block like in a small text editor, the history stores one
entry per block, and Ctrl-R searches in it. Tab completion and the history
file are handled here too.

If pyrepl cannot be used (not a terminal, Windows, Pyodide), `make_editor`
falls back to PlainEditor.
"""

import builtins
import codeop
import sys
import unicodedata
from pathlib import Path
from types import ModuleType
from typing import Callable, Optional, Protocol

from spy.console.terminal import COMPLETER_DELIMS, HISTORY_LENGTH

# Tells whether the text typed so far needs more lines, i.e. whether pressing
# Enter should insert a new line (True) or accept the block (False).
MoreLines = Callable[[str], bool]

Completer = Callable[[str, int], Optional[str]]


def is_complete(src: str) -> bool:
    """
    Tell whether `src` is a complete input, or whether we should ask for more
    lines. SPy syntax is Python syntax, so we ask Python.
    """
    try:
        return codeop.compile_command(src, symbol="single") is not None
    except (SyntaxError, ValueError, OverflowError):
        # we let SPy report the real error
        return True


def narrow_prompt(prompt: str) -> str:
    """
    Make the prompt safe for pyrepl, which assumes that one character takes one
    terminal column. A wide character (e.g. the emoji of the spdb prompt) takes
    two, which shifts the cursor and garbles the line when completing or
    redrawing it. So the prompt given to pyrepl must not contain any.
    """
    return "".join(
        c for c in prompt if unicodedata.east_asian_width(c) not in ("W", "F")
    )


class LineEditor(Protocol):
    def read_block(self, ps1: str, ps2: str, more_lines: MoreLines) -> str:
        """
        Read one block of input. `ps1` is the prompt of the first line, `ps2`
        the prompt of the following ones. The block is accepted when the user
        presses Enter and `more_lines(text)` is False.

        Raise EOFError on Ctrl-D and KeyboardInterrupt on Ctrl-C.
        """

    def line_buffer(self) -> str:
        """
        The text being edited on the current line, as seen by the backend. The
        completer uses it to tell whether it is completing the first word of
        the line or one of the following ones.
        """

    def close(self) -> None:
        """
        Called when the REPL ends: save the history.
        """


class PlainEditor:
    """
    No editing: lines are read one by one with `read_line`, until
    `more_lines` says that the block is complete.
    """

    def __init__(self, read_line: Callable[[str], str] = input) -> None:
        self.read_line = read_line

    def read_block(self, ps1: str, ps2: str, more_lines: MoreLines) -> str:
        lines = [self.read_line(ps1)]
        while more_lines("\n".join(lines)):
            lines.append(self.read_line(ps2))
        return "\n".join(lines)

    def line_buffer(self) -> str:
        # there is no live buffer: completion is not available anyway
        return ""

    def close(self) -> None:
        pass


class PyreplEditor:
    """
    Multi-line editing, history and completion, provided by pyrepl.

    The editor can be entered from another prompt (e.g. `breakpoint()` called
    by code run in the REPL): the completer, the delimiters and the history of
    the caller are saved on entry and restored by close().
    """

    def __init__(
        self,
        backend: ModuleType,
        completer: Completer,
        history_file: Optional[Path],
    ) -> None:
        self.backend = backend
        self.history_file = history_file
        # save the state of the caller, to restore it in close()
        self.old_completer = backend.get_completer()
        self.old_delims = backend.get_completer_delims()
        n = backend.get_current_history_length()
        self.old_history = [backend.get_history_item(i) for i in range(1, n + 1)]
        backend.clear_history()
        #
        backend.set_history_length(HISTORY_LENGTH)
        # '.' must NOT be a word delimiter: `math.sq` is completed as a whole
        backend.set_completer_delims(COMPLETER_DELIMS)
        backend.set_completer(completer)
        if history_file is not None:
            try:
                backend.read_history_file(str(history_file))
            except OSError:
                pass  # no history yet

    def read_block(self, ps1: str, ps2: str, more_lines: MoreLines) -> str:
        res = self.backend.multiline_input(
            more_lines, narrow_prompt(ps1), narrow_prompt(ps2), get_bytes=False
        )
        assert isinstance(res, str)
        return res

    def line_buffer(self) -> str:
        # pyrepl.readline.get_line_buffer, not the one of the standard library:
        # the latter does not see what pyrepl is editing
        return self.backend.get_line_buffer()

    def close(self) -> None:
        if self.history_file is not None:
            try:
                self.history_file.parent.mkdir(parents=True, exist_ok=True)
                self.backend.write_history_file(str(self.history_file))
            except OSError:
                pass  # e.g. a read-only home directory: history is best-effort
        # restore the state of the caller
        backend = self.backend
        backend.clear_history()
        for item in self.old_history:
            if item is not None:
                backend.add_history(item)
        backend.set_completer(self.old_completer)
        backend.set_completer_delims(self.old_delims)


def _import_backend() -> ModuleType:
    """
    Import the module which implements the editing. Raise ImportError if it
    cannot be used on this platform.
    """
    # Importing pyrepl.readline has a side effect: when stdin and stdout are
    # terminals, it replaces the builtin `input` with its own. We don't want to
    # change `input` for the whole process, so we put the original back.
    orig_input = builtins.input
    try:
        import pyrepl.readline as backend  # type: ignore[import-untyped]
    finally:
        builtins.input = orig_input
    return backend


def make_editor(
    completer: Completer,
    history_file: Optional[Path],
) -> LineEditor:
    """
    The best editor available: PyreplEditor on a terminal, else PlainEditor.
    """
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return PlainEditor()
    try:
        backend = _import_backend()
    except ImportError:
        return PlainEditor()
    return PyreplEditor(backend, completer, history_file)
