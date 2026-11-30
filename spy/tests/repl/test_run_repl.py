import builtins
import readline
from io import StringIO

from spy.repl import MAIN_INTRO, MODULE_INTRO, run_repl
from spy.tests.repl.support import ReplTest


class TestRunRepl(ReplTest):
    def test_loop(self):
        s = self.bare_session()
        lines = [
            "x = 3",
            "x + 1",
            "",
            "while x < 5:",
            "    x += 1",
            "",
            "x",
            "z",  # an error does not stop the loop
            "if x:",
            KeyboardInterrupt,  # neither does ^C, which also drops the pending input
            "1 + 1",
            "exit",
            "99",  # never executed
        ]
        out, prompts = self.run_lines(s, lines)
        assert out.startswith(MAIN_INTRO + "\n4\n5\n")
        assert "NameError: name `z` is not defined" in out
        assert "\nKeyboardInterrupt\n" in out
        assert out.rstrip().endswith("2")
        assert "99" not in out
        assert (
            prompts
            == [">>> "] * 4 + ["... "] * 2 + [">>> "] * 3 + ["... "] + [">>> "] * 2
        )

    def test_module_scope_loop(self):
        s = self.bare_session(module_scope=True)
        lines = [
            "def square(x: i32) -> i32:",
            "    return x * x",
            "",
            "print(1)",  # an error does not stop the loop
            "%main",
            "square(4)",
        ]
        out, prompts = self.run_lines(s, lines)
        assert "ParseError" in out
        assert out.startswith(MODULE_INTRO + "\n")
        assert out.rstrip().endswith("16")
        assert prompts == ["module>>> ", "... ", "... ", "module>>> ", "module>>> "] + [
            ">>> ",
            ">>> ",
        ]

    def test_errors_during_execution(self, monkeypatch):
        # neither ^C while an input is running, nor an internal bug, kill the REPL
        s = self.bare_session()
        orig_run = s.run

        def run(src):
            if src == "interrupt":
                raise KeyboardInterrupt
            if src == "bug":
                raise RecursionError("maximum recursion depth exceeded")
            return orig_run(src)

        monkeypatch.setattr(s, "run", run)
        out, _ = self.run_lines(s, ["1 + 1", "interrupt", "bug", "2 + 2"])
        assert out.startswith(MAIN_INTRO + "\n2\n")
        assert "\nKeyboardInterrupt\n" in out
        assert "Traceback (most recent call last)" in out
        assert "RecursionError: maximum recursion depth exceeded" in out
        assert out.rstrip().endswith("4")

    def test_help_requests(self):
        s = self.make_session()
        lines = [
            "?square",
            "square?",
            "?",
            "?nosuch",
            "x = 1  # why?",  # not a help request: executed as normal code
            "x",
        ]
        out, _ = self.run_lines(s, lines)
        assert out.count("def square(i32) -> i32") == 2
        assert "usage: ?NAME or NAME?" in out
        assert "NameError: name `nosuch` is not defined" in out
        assert out.rstrip().endswith("1")

    def test_shell_escape(self):
        s = self.make_session()
        lines = ["!echo hello", "!echo oops 1>&2", "!", "1 + 1"]
        out, prompts = self.run_lines(s, lines)
        assert "hello\n" in out
        assert "oops\n" in out
        assert "usage: !CMD" in out
        assert out.rstrip().endswith("2")

    def test_history_file(self, monkeypatch):
        readline.clear_history()
        hf = self.tmp_path / "ispy_history"
        lines = iter(["1 + 1", "x = 3", "exit"])
        monkeypatch.setattr(builtins, "input", lambda prompt="": next(lines))
        s = self.make_session()
        out = StringIO()
        run_repl(s, out=out, use_colors=False, history_file=hf)
        assert out.getvalue() == MAIN_INTRO + "\n2\n"
        # the history was saved to the file, and can be read back
        readline.clear_history()
        readline.read_history_file(str(hf))
        n = readline.get_current_history_length()
        items = [readline.get_history_item(i) for i in range(1, n + 1)]
        assert items == ["1 + 1", "x = 3", "exit"]

        # saving the history is best-effort: an unwritable file is not an error
        lines = iter(["exit"])
        run_repl(s, out=out, use_colors=False, history_file=self.tmp_path / "no" / "hf")
