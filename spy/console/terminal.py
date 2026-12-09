"""
Terminal helpers shared by the SPy debugger (spy.vm.debugger.spdb) and the
future SPy REPL: `!command` shell escape, history file and readline setup.
"""

import subprocess
from contextlib import contextmanager
from pathlib import Path
from typing import IO, Any, Callable, Iterator, Optional

# '.' must NOT be a word delimiter: `math.sq` is completed as a whole
COMPLETER_DELIMS = " \t\n()[]{}'\",:;"

HISTORY_LENGTH = 1000


def run_shell(line: str, *, out: IO[str]) -> None:
    """
    `!CMD`: run CMD in a shell, like in IPython, and print its output.
    """
    cmd = line[1:].strip()
    if not cmd:
        print("usage: !CMD", file=out)
        return
    res = subprocess.run(cmd, shell=True, capture_output=True, text=True, check=False)
    if res.stdout:
        print(res.stdout, end="", file=out)
    if res.stderr:
        print(res.stderr, end="", file=out)


def read_history_file(readline: Any, history_file: Path) -> None:
    try:
        readline.read_history_file(str(history_file))
    except OSError:
        pass  # no history yet


def write_history_file(readline: Any, history_file: Path) -> None:
    try:
        readline.write_history_file(str(history_file))
    except OSError:
        pass  # e.g. a read-only home directory: history is best-effort


def is_libedit(readline: Any) -> bool:
    # readline.backend was introduced in Python 3.13
    backend = getattr(readline, "backend", None)
    if backend is not None:
        return bool(backend == "editline")
    return "libedit" in (readline.__doc__ or "")


def setup_readline(
    completer: Callable[[str, int], Optional[str]],
    history_file: Optional[Path],
) -> Any:
    """
    Enable line editing, history and tab completion for `input()`. Return the
    `readline` module, or None if it is not available.
    """
    try:
        import readline
    except ImportError:
        return None
    # cap the history, so that the file does not grow without bounds
    readline.set_history_length(HISTORY_LENGTH)
    if history_file is not None:
        read_history_file(readline, history_file)
    readline.set_completer_delims(COMPLETER_DELIMS)
    readline.set_completer(completer)
    if is_libedit(readline):
        readline.parse_and_bind("bind ^I rl_complete")
    else:
        readline.parse_and_bind("tab: complete")
    return readline


@contextmanager
def readline_session(
    completer: Callable[[str, int], Optional[str]],
    history_file: Optional[Path],
) -> Iterator[Any]:
    """
    Like `setup_readline`, but for a tool which can be entered from another
    one (e.g. `breakpoint()` called by code run in the REPL): the history,
    the completer and the delimiters of the caller are put back when we leave.
    """
    try:
        import readline
    except ImportError:
        yield None
        return
    old_completer = readline.get_completer()
    old_delims = readline.get_completer_delims()
    n = readline.get_current_history_length()
    old_history = [readline.get_history_item(i) for i in range(1, n + 1)]
    readline.clear_history()
    try:
        yield setup_readline(completer, history_file)
    finally:
        if history_file is not None:
            write_history_file(readline, history_file)
        readline.clear_history()
        for item in old_history:
            if item is not None:
                readline.add_history(item)
        readline.set_completer(old_completer)
        readline.set_completer_delims(old_delims)
