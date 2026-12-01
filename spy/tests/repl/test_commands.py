from spy.tests.repl.support import ReplTest


class TestCommands(ReplTest):
    def test_module_scope(self):
        good = self.write_file(
            "good.spy", "def cube(x: i32) -> i32:\n    return x * x * x\n"
        )
        bad = self.write_file("bad.spy", "print(1)\n")
        s = self.bare_session(module_scope=True)
        lines = [
            f"%load {good}",
            "%load",
            "%load /does/not/exist.spy",
            f"%load {bad}",
            "import does_not_exist",  # fails immediately: not added to the prelude
            "%frobnicate",
            "%main",  # works: the bad inputs did not block the session
            "cube(2)",
        ]
        out, prompts = self.run_lines(s, lines)
        assert "usage: %load FILE" in out
        assert "cannot load `/does/not/exist.spy`" in out
        assert "ParseError" in out
        assert "ImportError" in out
        assert "unknown command `%frobnicate`" in out
        assert out.rstrip().endswith("8")
        assert prompts[:7] == ["module>>> "] * 7
        assert s.mode == "main"

    def test_main_error(self):
        # the error happens when the prelude is imported, not when it is checked
        s = self.bare_session(module_scope=True)
        out, _ = self.run_lines(s, ["x = 1 // 0", "%main"])
        assert "ZeroDivisionError" in out
        assert s.mode == "module"

    def test_main_scope(self):
        s = self.make_session()
        out, _ = self.run_lines(s, ["%main", "%load foo.spy", "1 + 1"])
        assert "`%main` is only available in module scope" in out
        assert "`%load` is only available in module scope" in out
        assert out.rstrip().endswith("2")

    def test_reset(self):
        # a -x session: %reset must forget main() and its locals
        s = self.make_session(
            "def main() -> None:\n    x = 1\n", name="xmod", run_main=[]
        )
        lines = [
            "%reset",
            "def f() -> i32:",
            "    return 7",
            "",
            "%main",
            "f()",
            "x",  # forgotten
            "%reset",
        ]
        out, prompts = self.run_lines(s, lines)
        assert "7\n" in out
        assert "NameError: name `x` is not defined" in out
        assert prompts[:5] == [">>> ", "module>>> ", "... ", "... ", "module>>> "]
        assert s.mode == "module"
        assert s.run_main is None
        assert s.filename == "<repl:prelude>"
        # `xmod` is already imported and cannot be redefined: a fresh module name
        # is used, and another one after the second reset, as `repl` is taken
        assert s.modname == "repl_2"

    def test_help(self):
        s = self.bare_session(module_scope=True)
        out, _ = self.run_lines(s, ["%help", "exit"])
        # the scopes, then the commands, then the shortcuts
        assert "prelude" in out
        assert "%load FILE" in out
        assert "?NAME" in out

    def test_help_one_command(self):
        s = self.bare_session(module_scope=True)
        out, _ = self.run_lines(s, ["%help %load", "%help %frobnicate", "exit"])
        assert "%load FILE\n\n  check FILE and append its content to the prelude" in out
        assert "unknown command `%frobnicate`" in out

    def test_bare_help(self):
        # `help` shows the same help, unless a variable hides it
        s = self.bare_session()
        out, _ = self.run_lines(s, ["help", "help = 3", "help"])
        assert "%reset" in out
        assert "NameError" not in out
        assert out.rstrip().endswith("3")
