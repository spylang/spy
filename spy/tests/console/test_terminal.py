from io import StringIO

from spy.console.terminal import (
    COMPLETER_DELIMS,
    HISTORY_LENGTH,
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
