import re
import sys

from typer.testing import CliRunner

import spy.cli
from spy.cli import app
from spy.repl import MAIN_INTRO
from spy.tests.repl.support import DEFAULT_SRC, ReplTest


class TestReplCommand(ReplTest):
    def test_without_file(self):
        # `ispy` without a file starts in module scope, with the default prelude
        res = CliRunner().invoke(
            app,
            ["repl"],
            input="def cube(x: i32) -> i32:\n    return x * x * x\n\n%main\ncube(3)\n",
        )
        assert res.exit_code == 0, res.output
        assert "27" in res.stdout

    def test_file(self):
        f = self.write_file("mymod.spy", DEFAULT_SRC)
        res = CliRunner().invoke(app, ["repl", str(f)], input="x = 6\nsquare(x)\n")
        assert res.exit_code == 0, res.output
        assert "36" in res.stdout

    def test_x(self):
        f = self.write_file(
            "mymod.spy",
            """
            def main(argv: list[str]) -> None:
                n = len(argv)
                for a in argv:
                    print(a)
            """,
        )
        res = CliRunner().invoke(app, ["repl", "-x", str(f), "hello"], input="n\n")
        assert res.exit_code == 0, res.output
        lines = res.stdout.splitlines()
        assert lines[0] == str(f)
        assert lines[1] == "hello"
        assert lines[2] == MAIN_INTRO
        assert lines[3] == ">>> 2"  # the repr of `n`, after the prompt

    def test_usage_errors(self):
        res = CliRunner().invoke(app, ["repl", "-x"], input="")
        assert res.exit_code != 0
        assert "requires a FILE" in res.output

        f = self.write_file("mymod.spy", DEFAULT_SRC)
        res = CliRunner().invoke(app, ["repl", str(f), "extra"], input="")
        assert res.exit_code != 0
        # in CI rich forces colors and highlights `-x` and `--execute`
        # separately, so strip the ANSI escapes before looking for the text
        output = re.sub(r"\x1b\[[0-9;]*m", "", res.output)
        assert "-x/--execute" in output

    def test_execute_interactive(self):
        # `spy -i FILE [ARGS...]` is the same as `ispy -x FILE [ARGS...]`
        f = self.write_file(
            "mymod.spy",
            """
            def main(argv: list[str]) -> None:
                n = len(argv)
            """,
        )
        res = CliRunner().invoke(app, ["-i", str(f), "a", "b"], input="n\n")
        assert res.exit_code == 0, res.output
        assert ">>> 3\n" in res.stdout

    def test_ispy_entry_point(self, monkeypatch):
        calls = []
        monkeypatch.setattr(
            spy.cli, "pyproject_entry_point", lambda: calls.append(list(sys.argv))
        )
        monkeypatch.setattr(sys, "argv", ["ispy", "foo.spy"])
        spy.cli.ispy_entry_point()
        assert sys.argv == ["ispy", "repl", "foo.spy"]
        assert calls == [["ispy", "repl", "foo.spy"]]
