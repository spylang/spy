import codeop
import os
import sys
from dataclasses import dataclass
from typing import Any, Optional

from spy.cli.commands.shared_args import Base_Args
from spy.errors import SPyError
from spy.magic_py_parse import preprocess
from spy.parser import InteractiveMode
from spy.vm.interactiveframe import InteractiveFrame, format_error
from spy.vm.vm import SPyVM

try:
    # <ai>`_pyrepl` is the private package which implements the REPL of CPython 3.13+. It
    # gives multiline editing, history and colors. We use it only if it is available.</ai>
    from _pyrepl.commands import Command  # type: ignore
    from _pyrepl.console import InteractiveColoredConsole  # type: ignore
    from _pyrepl.readline import _get_reader, _setup, maybe_accept  # type: ignore
    from _pyrepl.simple_interact import (  # type: ignore
        run_multiline_interactive_console,
    )

    HAVE_PYREPL = True
except ImportError:
    HAVE_PYREPL = False

# <ai>Ctrl-X cycles through these modes. See `Parser.parse_interactive`. "auto" is the
# line-by-line REPL. `mod` and `run` are cells: see `run_source`.</ai>
MODES: tuple[InteractiveMode, ...] = ("auto", "mod", "run")

# <ai>text which the prompt shows for each mode. "auto" has none: it is the default.</ai>
MODE_LABELS: dict[InteractiveMode, str] = {
    "auto": "",
    "mod": "mod ",
    "run": "run ",
}


def prompts_for(mode: InteractiveMode) -> tuple[str, str]:
    """
    <ai>Return the main prompt and the continuation prompt for the given mode. The
    continuation prompt has the same width as the main one, so that the input lines
    up. We use only ASCII characters: the width of an emoji is not the same in all the
    terminals, and the input would not line up.</ai>
    """
    label = MODE_LABELS[mode]
    ps1 = f"{label}>>> "
    ps2 = "...".rjust(len(ps1) - 1) + " "
    return ps1, ps2


def next_mode(mode: InteractiveMode) -> InteractiveMode:
    return MODES[(MODES.index(mode) + 1) % len(MODES)]


@dataclass
class Repl_Args(Base_Args): ...


async def repl(args: Repl_Args) -> None:
    """Start an interactive session"""
    vm = await SPyVM.async_new()
    vm.path.append(os.getcwd())
    frame = InteractiveFrame(vm)
    print("SPy REPL. Press Ctrl-D to exit.")
    if HAVE_PYREPL and sys.stdin.isatty():
        print("Ctrl-X switches between auto, mod cell and run cell.")
        print(
            "In a cell, Enter adds a line (twice to dedent) and Alt-Enter runs the cell."
        )
        run_pyrepl(frame)
    else:
        run_basic_repl(frame)


def run_source(frame: InteractiveFrame, source: str) -> None:
    """
    <ai>Execute the source and print the errors. An error does not stop the session.

    In the "mod" and "run" modes the source is a cell: it runs as one
    transaction, so if a statement fails, none of the others has any effect on the
    scopes.</ai>
    """
    try:
        frame.run(source, atomic=frame.mode != "auto")
    except SPyError as e:
        print(format_error(e, use_colors=sys.stdout.isatty()))


class SPyCompile:
    """
    <ai>Replacement for `console.compile`, which the REPLs use to check if an input is
    complete. SPy syntax such as `var x = 1` is not valid Python, so we convert it with
    `preprocess` first.</ai>
    """

    def __init__(self) -> None:
        self.compiler = codeop.CommandCompiler()

    def __call__(
        self, source: str, filename: str = "<input>", symbol: str = "single"
    ) -> Any:
        try:
            source = preprocess(source, filename)
        except SPyError:
            # <ai>the tokenizer fails when the input is not complete (e.g. an open
            # parenthesis): let Python decide on the original source.</ai>
            pass
        return self.compiler(source, filename, symbol)


def run_pyrepl(frame: InteractiveFrame) -> None:
    class SPyConsole(InteractiveColoredConsole):  # type: ignore
        def runsource(
            self, source: str, filename: str = "<stdin>", symbol: str = "single"
        ) -> bool:
            # <ai>pyrepl decides by itself when the input is complete, and it asserts
            # that we do not ask for more lines.</ai>
            if source.strip():
                run_source(frame, source)
            return False

    sys.ps1, sys.ps2 = prompts_for(frame.mode)
    console = SPyConsole(locals={}, filename="<stdin>")
    console.compile = SPyCompile()
    install_keybindings(frame, console)
    run_multiline_interactive_console(console)


# <ai>Keys which run the cell, in addition to Alt-Enter, which pyrepl binds already.
#
#   - Ctrl-Enter has no byte of its own in a terminal. A terminal sends one of these
#     sequences only if the application enables the "kitty keyboard protocol" (we do
#     not, see `install_keybindings`) or if the user configures it. In kitty, add
#     `map ctrl+enter send_text all \x1b[13;5u` to kitty.conf. The second sequence is
#     the one of xterm's `modifyOtherKeys`.
#
#   - F5 needs no modifier. Alt-Enter does not work in terminals where Alt does not
#     send Escape, e.g. Terminal.app on macOS with the default settings.</ai>
RUN_CELL_KEYS = (r"\<f5>", r"\x1b[13;5u", r"\x1b[27;5;13~")


def install_keybindings(frame: InteractiveFrame, console: Any) -> None:
    """
    <ai>Add the keys of the REPL to pyrepl:

      - Ctrl-X switches `frame.mode` and redraws the prompt;

      - Enter adds a line in the "mod" and "run" cells, instead of running the
        input: you edit a cell, like in a notebook. In the "auto" mode Enter
        works like in the REPL of CPython;

      - Alt-Enter, F5 and Ctrl-Enter (see `RUN_CELL_KEYS`) run the input in all the
        modes.

    We do not enable the kitty keyboard protocol to get Ctrl-Enter. It changes the
    bytes of all the Ctrl and Alt keys, and we would have to translate every pyrepl
    binding. Moreover, the terminal stays in that mode if we crash or if the user
    suspends us.</ai>
    """

    class switch_scope(Command):  # type: ignore
        def do(self) -> None:
            frame.mode = next_mode(frame.mode)
            ps1, ps2 = prompts_for(frame.mode)
            # <ai>`sys.ps1` and `sys.ps2` are for the next inputs. The reader has its
            # own copy for the input which the user is editing. It uses the names
            # which `multiline_input` gives them.</ai>
            sys.ps1, sys.ps2 = ps1, ps2
            r = self.reader
            r.ps1 = r.ps2 = ps1
            r.ps3 = ps2
            r.dirty = True

    class smart_enter(maybe_accept):  # type: ignore
        def do(self) -> None:
            r = self.reader
            if frame.mode == "auto":
                super().do()
            elif getattr(r, "in_bracketed_paste", False) or r.paste_mode:
                # <ai>the pasted text has its own indentation. Python 3.14 has no
                # `in_bracketed_paste`: a paste is inserted by one command, which does
                # not call us.</ai>
                r.dirty = True
                r.insert("\n")
            else:
                # <ai>pyrepl would run the input after an empty line, but a cell
                # can contain empty lines.</ai>
                r.dirty = True
                line_start = r.pos
                while line_start > 0 and r.buffer[line_start - 1] != "\n":
                    line_start -= 1
                last_line = "".join(r.buffer[line_start : r.pos])
                if not last_line.strip():
                    # <ai>Enter on a blank line ends the block: the next line starts
                    # at column 0. Without this, the `def` which follows a function
                    # would be typed inside it. The spaces of the blank line go away.</ai>
                    del r.buffer[line_start : r.pos]
                    r.pos = line_start
                    r.insert("\n")
                    return
                indent = last_line[: len(last_line) - len(last_line.lstrip())]
                if last_line.rstrip().endswith(":"):
                    indent += " " * 4
                r.insert("\n" + indent)

    # <ai>`run_multiline_interactive_console` calls `_setup`, but we need the reader
    # before. `_setup` does nothing the second time.</ai>
    _setup(console.locals)
    reader = _get_reader()
    reader.commands["switch-scope"] = switch_scope
    reader.commands["smart-enter"] = smart_enter
    # <ai>Ctrl-X is the prefix of the default Ctrl-X Ctrl-U (upcase-region): the two
    # bindings clash, so we remove the default one.</ai>
    reader.keymap = tuple(
        (spec, cmd) for spec, cmd in reader.keymap if spec != r"\C-x\C-u"
    )
    reader.bind(r"\C-x", "switch-scope")
    # <ai>The terminal turns the Enter key into "\n". The other two are for the
    # terminals where it stays "\r".</ai>
    for spec in (r"\n", r"\<return>", r"\C-m"):
        reader.bind(spec, "smart-enter")
    for spec in RUN_CELL_KEYS:
        reader.bind(spec, "accept")


def read_input(frame: InteractiveFrame) -> Optional[str]:
    """
    <ai>Read one complete input with `input()`. Return None on end of file.</ai>
    """
    compile = SPyCompile()
    lines: list[str] = []
    ps1, ps2 = prompts_for(frame.mode)
    prompt = ps1
    while True:
        try:
            lines.append(input(prompt))
        except EOFError:
            print()
            return None
        source = "\n".join(lines)
        try:
            incomplete = compile(source, "<stdin>", "single") is None
        except (SyntaxError, OverflowError, ValueError):
            # <ai>the input is broken: the SPy parser will report the error.</ai>
            incomplete = False
        # <ai>an empty line ends a block, like in the REPL of CPython.</ai>
        if not incomplete or (len(lines) > 1 and lines[-1] == ""):
            return source
        prompt = ps2


def run_basic_repl(frame: InteractiveFrame) -> None:
    """
    <ai>A simple REPL for when `_pyrepl` is not available, e.g. before Python 3.13 or
    when stdin is not a terminal.</ai>
    """
    try:
        import readline  # noqa: F401  (side effect: line editing and history)
    except ImportError:
        pass

    while True:
        try:
            source = read_input(frame)
        except KeyboardInterrupt:
            print("\nKeyboardInterrupt")
            continue
        if source is None:
            break
        if source.strip():
            run_source(frame, source)
