import codeop
import os
import sys
from dataclasses import dataclass
from typing import Any, Optional

from spy.cli.commands.shared_args import Base_Args
from spy.errors import SPyError
from spy.magic_py_parse import preprocess
from spy.vm.interactiveframe import InteractiveFrame, format_error
from spy.vm.vm import SPyVM

try:
    # <ai>`_pyrepl` is the private package which implements the REPL of CPython 3.13+. It
    # gives multiline editing, history and colors. We use it only if it is available.</ai>
    from _pyrepl.console import InteractiveColoredConsole  # type: ignore
    from _pyrepl.simple_interact import (  # type: ignore
        run_multiline_interactive_console,
    )

    HAVE_PYREPL = True
except ImportError:
    HAVE_PYREPL = False

PS1 = "🥸 >>> "
PS2 = "  ...  "


@dataclass
class Repl_Args(Base_Args): ...


async def repl(args: Repl_Args) -> None:
    """Start an interactive session"""
    vm = await SPyVM.async_new()
    vm.path.append(os.getcwd())
    frame = InteractiveFrame(vm)
    print("SPy REPL. Press Ctrl-D to exit.")
    if HAVE_PYREPL and sys.stdin.isatty():
        run_pyrepl(frame)
    else:
        run_basic_repl(frame)


def run_source(frame: InteractiveFrame, source: str) -> None:
    """
    <ai>Execute the source and print the errors. An error does not stop the session.</ai>
    """
    try:
        frame.run(source)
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

    sys.ps1 = PS1
    sys.ps2 = PS2
    console = SPyConsole(locals={}, filename="<stdin>")
    console.compile = SPyCompile()
    run_multiline_interactive_console(console)


def read_input() -> Optional[str]:
    """
    <ai>Read one complete input with `input()`. Return None on end of file.</ai>
    """
    compile = SPyCompile()
    lines: list[str] = []
    prompt = PS1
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
        prompt = PS2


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
            source = read_input()
        except KeyboardInterrupt:
            print("\nKeyboardInterrupt")
            continue
        if source is None:
            break
        if source.strip():
            run_source(frame, source)
