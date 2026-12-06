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

# <ai>Bold orange (256-color 208) for the prompt. CPython uses bold magenta, SPy uses red
# and blue for the colors of the code, and purple for the names of frames in a traceback.</ai>
PROMPT_COLOR = "\x1b[1;38;5;208m"
PROMPT_RESET = "\x1b[0m"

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
        print("Shift-Tab (or Ctrl-X) switches between auto, mod cell and run cell.")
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
    scopes. After a cell, whether it worked or not, the mode goes back to "auto".</ai>
    """
    try:
        frame.run(source, atomic=frame.mode != "auto")
    except SPyError as e:
        print(format_error(e, use_colors=sys.stdout.isatty()))
    finally:
        frame.mode = "auto"
        sys.ps1, sys.ps2 = prompts_for("auto")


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
    modes = HistoryModes(frame)

    class SPyConsole(InteractiveColoredConsole):  # type: ignore
        def runsource(
            self, source: str, filename: str = "<stdin>", symbol: str = "single"
        ) -> bool:
            # <ai>pyrepl decides by itself when the input is complete, and it asserts
            # that we do not ask for more lines.</ai>
            if source.strip():
                modes.remember(source)
                run_source(frame, source)
            return False

    sys.ps1, sys.ps2 = prompts_for(frame.mode)
    console = SPyConsole(locals={}, filename="<stdin>")
    console.compile = SPyCompile()
    install_keybindings(frame, console, modes)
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


class AttrCompleter:
    """
    <ai>Tab completion of the attributes: `math.sq<TAB>` gives `math.sqrt`. Only a name
    followed by attributes is completed (see `InteractiveFrame.attr_names`): we do not
    complete the first name, and we do not evaluate calls. A name which starts with an
    underscore is shown only if you typed the underscore.

    It has the interface of `rlcompleter.Completer.complete`, which pyrepl and readline
    call with `state` 0, 1, 2... until we return None.</ai>
    """

    frame: InteractiveFrame
    matches: list[str]

    def __init__(self, frame: InteractiveFrame) -> None:
        self.frame = frame
        self.matches = []

    def __call__(self, text: str, state: int) -> Optional[str]:
        if state == 0:
            self.matches = self.complete(text)
        return self.matches[state] if state < len(self.matches) else None

    def complete(self, text: str) -> list[str]:
        prefix, dot, attr = text.rpartition(".")
        if not dot:
            return []
        show_private = attr.startswith("_")
        return [
            f"{prefix}.{name}"
            for name in self.frame.attr_names(prefix)
            if name.startswith(attr) and (show_private or not name.startswith("_"))
        ]


class HistoryModes:
    """
    <ai>Remember the mode of each input, so that the history brings back the mode with
    the text. When you press Up on a cell, the REPL goes to the mode in which the cell
    was typed, and you can edit it and run it again.

    The history of pyrepl is a list of strings, so we cannot store the mode there. We
    keep a dict from the text to the mode. The history from a previous session has no
    modes: its entries are "auto".</ai>
    """

    frame: InteractiveFrame
    by_text: dict[str, InteractiveMode]
    # <ai>the mode of the entries which the user is looking at, by the index in the
    # history. The reader does the same with the text which the user edits: an entry
    # can have been changed to another mode while it is edited, and the line which
    # the user is typing is not in the history yet.</ai>
    transient: dict[int, InteractiveMode]

    def __init__(self, frame: InteractiveFrame) -> None:
        self.frame = frame
        self.by_text = {}
        self.transient = {}

    @staticmethod
    def key(text: str) -> str:
        return text.rstrip()

    def remember(self, source: str) -> None:
        self.by_text[self.key(source)] = self.frame.mode

    def mode_of(self, index: int, text: str) -> InteractiveMode:
        mode = self.transient.get(index)
        if mode is None:
            mode = self.by_text.get(self.key(text), "auto")
        return mode


def install_keybindings(
    frame: InteractiveFrame, console: Any, modes: HistoryModes
) -> None:
    """
    <ai>Add the keys of the REPL to pyrepl:

      - Ctrl-X and Shift-Tab switch `frame.mode` and redraw the prompt;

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

    def set_mode(r: Any, mode: InteractiveMode) -> None:
        frame.mode = mode
        ps1, ps2 = prompts_for(mode)
        # <ai>`sys.ps1` and `sys.ps2` are for the next inputs. The reader has its own
        # copy for the input which the user is editing. It uses the names which
        # `multiline_input` gives them.</ai>
        sys.ps1, sys.ps2 = ps1, ps2
        r.ps1 = r.ps2 = ps1
        r.ps3 = ps2
        r.dirty = True

    class switch_scope(Command):  # type: ignore
        def do(self) -> None:
            set_mode(self.reader, next_mode(frame.mode))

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
    reader.config.readline_completer = AttrCompleter(frame)

    # <ai>pyrepl colors the prompt inside `get_prompt`, with a color which is not the
    # same in all the versions (`ANSIColors` in 3.13, the theme in 3.14). We turn its
    # coloring off for the call and we add our color. `can_colorize` is also what
    # honors NO_COLOR and a terminal which is not a tty.</ai>
    orig_get_prompt = reader.get_prompt

    def get_prompt(lineno: int, cursor_on_line: bool) -> str:
        colorize = reader.can_colorize
        reader.can_colorize = False
        try:
            prompt = orig_get_prompt(lineno, cursor_on_line)
        finally:
            reader.can_colorize = colorize
        return f"{PROMPT_COLOR}{prompt}{PROMPT_RESET}" if colorize else prompt

    reader.get_prompt = get_prompt

    # <ai>Up, Down and the search in the history call `select_item`: we wrap it, to set
    # the mode of the entry which it selects. `prepare` runs at the start of each
    # input.</ai>
    orig_select_item = reader.select_item
    orig_prepare = reader.prepare

    def select_item(i: int) -> None:
        modes.transient[reader.historyi] = frame.mode
        orig_select_item(i)
        set_mode(reader, modes.mode_of(i, reader.get_unicode()))

    def prepare() -> None:
        modes.transient.clear()
        orig_prepare()

    reader.select_item = select_item
    reader.prepare = prepare
    reader.commands["switch-scope"] = switch_scope
    reader.commands["smart-enter"] = smart_enter
    # <ai>Ctrl-X is the prefix of the default Ctrl-X Ctrl-U (upcase-region): the two
    # bindings clash, so we remove the default one.</ai>
    reader.keymap = tuple(
        (spec, cmd) for spec, cmd in reader.keymap if spec != r"\C-x\C-u"
    )
    reader.bind(r"\C-x", "switch-scope")
    # <ai>Shift-Tab. pyrepl has no name for it, so we bind the sequence which most
    # terminals send ("backtab"). Ctrl-X works in all the terminals.</ai>
    reader.bind(r"\x1b[Z", "switch-scope")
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
        import readline

        readline.set_completer(AttrCompleter(frame))
        # <ai>readline splits the word at the dot by default: we need the whole
        # `math.sq`. These are the delimiters of pyrepl, without the dot.</ai>
        readline.set_completer_delims(" \t\n`~!@#$%^&*()-=+[{]}\\|;:'\",<>/?")
        if "libedit" in (readline.__doc__ or ""):
            readline.parse_and_bind("bind ^I rl_complete")
        else:
            readline.parse_and_bind("tab: complete")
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
