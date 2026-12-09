"""
Terminal helpers shared by the SPy debugger (spy.vm.debugger.spdb) and the
future SPy REPL: the `!command` shell escape. Line editing, history and
completion live in spy.console.lineedit.
"""

import subprocess
from typing import IO

# '.' must NOT be a word delimiter: `math.sq` is completed as a whole
COMPLETER_DELIMS = " \\t\\n()[]{}'\",:;"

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
