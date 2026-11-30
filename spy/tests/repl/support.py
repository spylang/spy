import textwrap
from io import StringIO
from pathlib import Path
from typing import Any

import pytest

from spy.repl import ReplSession, run_repl
from spy.vm.vm import SPyVM

# The source of the FILE given to `make_session` when a test does not need
# anything special.
DEFAULT_SRC = """
from math import sqrt

def square(x: i32) -> i32:
    return x * x

def main() -> None:
    print("hello from main")
"""


@pytest.mark.usefixtures("init")
class ReplTest:
    """
    Base class for the tests of `ReplSession` and `run_repl`.

    Use `self.make_session` to create a session on a FILE, `self.bare_session`
    to create one without FILE, and `self.run_lines` to type lines in a REPL.
    """

    tmp_path: Path

    @pytest.fixture
    def init(self, tmp_path):
        self.tmp_path = tmp_path
        self.sessions: list[ReplSession] = []
        yield
        # pytest keeps the test instances alive until the end of the run: drop
        # the sessions (and their SPyVM) now, to not leak file descriptors
        self.sessions.clear()
        self.tmp_path = None  # type: ignore

    def write_file(self, filename: str, src: str) -> Path:
        """
        Write `src` (dedented) to `filename` in the tmp dir.
        """
        path = self.tmp_path / filename
        path.write_text(textwrap.dedent(src))
        return path

    def make_session(
        self, src: str = DEFAULT_SRC, name: str = "mymod", **kwargs: Any
    ) -> ReplSession:
        """
        Make a session on the FILE `<name>.spy`, which contains `src`.

        Each test which needs a module name already used by another test (or by
        the stdlib) must pass its own `name`. Use `run_main=[...]` to make a
        `-x` session: main() of the FILE is run first, with the given ARGS, and
        the session starts in its frame.
        """
        f = self.write_file(f"{name}.spy", src)
        vm = SPyVM()
        vm.path.append(str(self.tmp_path))
        s = ReplSession(vm, f, use_spyc=False, **kwargs)
        self.sessions.append(s)
        return s

    def bare_session(self, *, module_scope: bool = False) -> ReplSession:
        """
        Make a session without FILE: it contains only the default prelude.
        """
        s = ReplSession(SPyVM(), None, module_scope=module_scope, use_spyc=False)
        self.sessions.append(s)
        return s

    def run_lines(self, session: ReplSession, lines: list) -> tuple[str, list]:
        """
        Run the REPL on `session`, typing `lines` one after the other.

        When `lines` contains an exception class (e.g. KeyboardInterrupt), it is
        raised at that point, as if the user had typed it. When `lines` is
        exhausted, the REPL gets an EOF and stops.

        Return `(output, prompts)`: all the text written by the REPL, and the
        list of the prompts it displayed.
        """
        it = iter(lines)
        prompts = []

        def read_line(prompt):
            prompts.append(prompt)
            try:
                item = next(it)
            except StopIteration:
                raise EOFError
            if isinstance(item, type) and issubclass(item, BaseException):
                raise item
            return item

        out = StringIO()
        run_repl(session, read_line=read_line, out=out, use_colors=False)
        return out.getvalue(), prompts
