import readline
from io import StringIO

from spy.console.terminal import (
    COMPLETER_DELIMS,
    HISTORY_LENGTH,
    readline_session,
    run_shell,
)


class TestRunShell:
    def test_run_command(self):
        out = StringIO()
        run_shell("!echo hello", out=out)
        assert out.getvalue() == "hello\n"

    def test_empty_command(self):
        out = StringIO()
        run_shell("!", out=out)
        assert out.getvalue() == "usage: !CMD\n"

    def test_constants(self):
        # '.' must NOT be a delimiter: `math.sq` is completed as a whole
        assert "." not in COMPLETER_DELIMS
        assert HISTORY_LENGTH > 0


class TestReadlineSession:
    def test_restores_the_state_of_the_caller(self, tmp_path):
        # e.g. `breakpoint()` called by code run in another prompt
        def outer(text: str, state: int) -> None:
            return None

        def inner(text: str, state: int) -> None:
            return None

        hf = tmp_path / "history"
        readline.clear_history()
        readline.add_history("outer")
        readline.set_completer(outer)

        with readline_session(inner, hf):
            assert readline.get_completer() is inner
            assert readline.get_current_history_length() == 0
            readline.add_history("inner")

        assert readline.get_completer() is outer
        assert readline.get_current_history_length() == 1
        assert readline.get_history_item(1) == "outer"
        assert "inner" in hf.read_text()
