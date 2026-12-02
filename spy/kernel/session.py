"""
The protocol-independent core of the SPy Jupyter kernel.

The kernel wraps a ReplSession (see spy/repl.py) and maps notebook *cells*
onto the two REPL modes:

  - a cell starting with `%%module` is a module-scope input: it is checked
    and appended to the prelude, like in the REPL; consecutive `%%module`
    cells accumulate in the prelude;
  - a `%reset` cell forgets everything and restarts in module scope;
  - any other cell switches to main scope (if the session is not already
    there) and runs there.

KernelSession talks no Jupyter protocol: execute() returns plain data (status,
repr of the cell result, captured stdout/stderr, error), and
spy/kernel/kernel.py adapts it to ipykernel. This way the logic of the kernel
can be tested without ipykernel or jupyter installed: see
spy/tests/test_kernel.py.
"""

import contextlib
import dataclasses
import io
import os
import re
from typing import Literal, Optional

from spy.errors import SPyError
from spy.repl import ReplSession
from spy.repl import is_complete as repl_is_complete
from spy.vm.vm import SPyVM

MODULE_CELL_MAGIC = "%%module"


@dataclasses.dataclass
class ExecuteResult:
    """
    The outcome of executing one cell: `result` is the repr of the last
    expression of the cell (None if there is nothing to display), and `data` is
    the same value as a MIME bundle (see ReplSession.run_rich), `stream` is
    the output captured while running (print writes to sys.stdout), `error`
    is the SPyError if the cell failed.
    """

    status: Literal["ok", "error"]
    result: Optional[str] = None
    # the MIME bundle of the result: always has "text/plain" (the same as `result`)
    # when there is a result, and the richer formats of the value, if it has any
    data: dict[str, str] = dataclasses.field(default_factory=dict)
    stream: list[tuple[str, str]] = dataclasses.field(default_factory=list)
    error: Optional[SPyError] = None


def _error(message: str) -> ExecuteResult:
    return ExecuteResult(status="error", error=SPyError("W_ValueError", message))


def _word_at(code: str, cursor_pos: int) -> str:
    """
    The identifier or attribute chain ending at cursor_pos (e.g. `math.sq`),
    or "" if the cursor is not right after a word.
    """
    m = re.search(r"[\w.]+$", code[:cursor_pos])
    return m.group(0) if m else ""


class KernelSession:
    """
    A kernel session: wraps a ReplSession, which starts in module scope.
    """

    session: ReplSession

    def __init__(self, vm: Optional[SPyVM] = None, *, use_spyc: bool = True) -> None:
        if vm is None:
            vm = SPyVM()
            # like `ispy` without a FILE: modules of the current directory can
            # be imported from the notebook
            vm.path.append(os.getcwd())
        self.session = ReplSession(vm, None, module_scope=True, use_spyc=use_spyc)

    def execute(self, code: str) -> ExecuteResult:
        """
        Execute one cell.
        """
        stripped = code.strip()
        if stripped.startswith("%%"):
            return self._execute_cell_magic(stripped)
        if stripped.startswith("%") and "\n" not in stripped:
            return self._execute_command(stripped)
        if not stripped:
            return ExecuteResult(status="ok")
        try:
            if self.session.mode == "module":
                # any cell which is not a `%%module` cell switches to main scope
                self.session.enter_main()
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                data = self.session.run_rich(code)
        except SPyError as e:
            return ExecuteResult(status="error", error=e)
        stream = []
        if out.getvalue():
            stream.append(("stdout", out.getvalue()))
        if err.getvalue():
            stream.append(("stderr", err.getvalue()))
        result = data["text/plain"] if data is not None else None
        return ExecuteResult(status="ok", result=result, data=data or {}, stream=stream)

    def _execute_cell_magic(self, code: str) -> ExecuteResult:
        magic, _, body = code.partition("\n")
        if magic != MODULE_CELL_MAGIC:
            return _error(f"unknown cell magic `{magic}`")
        if self.session.mode == "main":
            return _error(
                "a `%%module` cell is only allowed in module scope: "
                "use `%reset` to start a new session"
            )
        try:
            self.session.add_module_input(body)
        except SPyError as e:
            return ExecuteResult(status="error", error=e)
        return ExecuteResult(status="ok")

    def _execute_command(self, line: str) -> ExecuteResult:
        parts = line.split()
        cmd, args = parts[0], parts[1:]
        try:
            if cmd == "%reset":
                self.session.reset()
            elif cmd in ("%main", "%load"):
                if self.session.mode == "main":
                    raise SPyError(
                        "W_ValueError", f"`{cmd}` is only available in module scope"
                    )
                if cmd == "%main":
                    self.session.enter_main()
                else:
                    if len(args) != 1:
                        raise SPyError("W_ValueError", "usage: %load FILE")
                    self.session.load(args[0])
            else:
                raise SPyError("W_ValueError", f"unknown command `{cmd}`")
        except SPyError as e:
            return ExecuteResult(status="error", error=e)
        except OSError as e:
            return _error(f"cannot load `{args[0]}`: {e.strerror}")
        return ExecuteResult(status="ok")

    def is_complete(self, code: str) -> tuple[str, str]:
        """
        Map repl.is_complete onto the Jupyter statuses: returns (status,
        indent). `%%module` cells are checked on their body, so that a
        multi-line module cell gets continuation lines.
        """
        if code.startswith("%%"):
            code = code.partition("\n")[2]
        elif code.startswith("%"):
            return ("complete", "")
        if not code.strip() or repl_is_complete(code):
            return ("complete", "")
        return ("incomplete", "    ")

    def complete(self, code: str, cursor_pos: int) -> tuple[list[str], int, int]:
        """
        Tab completion at cursor_pos: returns (matches, cursor_start, cursor_end).
        """
        prefix = _word_at(code, cursor_pos)
        matches = self.session.complete(prefix)
        return matches, cursor_pos - len(prefix), cursor_pos

    def inspect(self, code: str, cursor_pos: int) -> Optional[str]:
        """
        Help about the name at cursor_pos, or None if there is nothing to
        inspect there.
        """
        name = _word_at(code, cursor_pos)
        if not name:
            return None
        try:
            return self.session.inspect(name)
        except SPyError:
            return None
