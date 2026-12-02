import pytest

from spy.errors import SPyError
from spy.tests.repl.support import ReplTest


class TestExecuteMode(ReplTest):
    """
    -x: run main() first, then start the session in its frame.
    """

    def test_main_frame(self, capsys):
        s = self.make_session(
            """
            def square(x: i32) -> i32:
                return x * x

            def main(argv: list[str]) -> i32:
                n = len(argv)
                x = 3
                for a in argv:
                    print(a)
                return 42
            """,
            name="xmod",
            run_main=["hello", "world"],
        )
        # main() ran, with argv = [FILE] + ARGS
        assert capsys.readouterr().out.splitlines() == [s.filename, "hello", "world"]
        assert s.mode == "main"
        assert s.main_error is None
        # an exit code does not end the session
        assert s.main_exit_code == 42

        # the locals of main() and the definitions of the FILE are visible
        assert s.run("n") == "3"
        assert s.run("square(6)") == "36"
        # the inputs run in the frame of main(), without re-executing its body
        s.run("x = 10")
        assert s.run("x + n") == "13"
        assert capsys.readouterr().out == ""

        # a failed input is undone, and its traceback shows <repl>
        with pytest.raises(SPyError) as exc:
            s.run("x = 2\nraise ValueError('boom')")
        assert exc.value.etype == "W_ValueError"
        out = exc.value.format(use_colors=False)
        assert "  * <repl> at <repl>:" in out
        assert "raise ValueError('boom')" in out
        assert s.run("x") == "10"

    def test_main_raises(self):
        s = self.make_session(
            """
            def main() -> None:
                x = 1
                raise ValueError('boom')
            """,
            name="xraise",
            run_main=[],
        )
        assert s.main_error is not None
        assert s.main_error.etype == "W_ValueError"
        # the error is shown, but the session starts anyway, in the frame of main()
        out, _ = self.run_lines(s, ["x", "1 + 1"])
        assert "boom" in out
        assert out.rstrip().endswith("1\n2")

    def test_single_line_main(self):
        s = self.make_session(
            "def main() -> None: x = 3\n", name="oneline", run_main=[]
        )
        assert s.run("x") == "3"
        s.run("x = 4")
        assert s.run("x") == "4"

    def test_main_must_be_indented_with_4_spaces(self):
        # the inputs are injected into the body of main with a 4-space indent
        with pytest.raises(SPyError) as exc:
            self.make_session("def main() -> None:\n  x = 1\n", run_main=[])
        assert exc.value.etype == "W_TypeError"
        assert "indented with 4 spaces" in exc.value.w_exc.message

    def test_no_main(self):
        with pytest.raises(SPyError) as exc:
            self.make_session("x = 1\n", name="nomain", run_main=[])
        assert exc.value.etype == "W_TypeError"
        assert "main" in exc.value.w_exc.message
