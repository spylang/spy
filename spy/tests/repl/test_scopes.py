import pytest

from spy.errors import SPyError
from spy.repl import DEFAULT_PRELUDE
from spy.tests.repl.support import ReplTest


class TestScopes(ReplTest):
    def test_module_scope_workflow(self):
        s = self.bare_session(module_scope=True)
        assert s.mode == "module"
        assert s.filename == "<repl:prelude>"
        assert s.prelude == DEFAULT_PRELUDE

        s.add_module_input("import math")
        s.add_module_input("def area(r: f64) -> f64:\n    return math.pi * r * r")
        s.add_module_input("answer = 42")
        assert s.mode == "module"  # nothing ran yet

        # an input which fails the check is not appended to the prelude
        with pytest.raises(SPyError) as exc:
            s.add_module_input("print(1)")
        assert exc.value.etype == "W_ParseError"
        assert "print(1)" not in s.prelude

        s.enter_main()
        assert s.mode == "main"
        assert s.run("area(2.0)") == "12.566370614359172"
        assert s.run("answer") == "42"
        # names imported by the default prelude can be used without importing them
        assert s.run("as_red(42)") == "42"

    def test_main_scope_basics(self, capsys):
        s = self.make_session()
        assert s.run("1 + 2") == "3"
        assert s.run("print(42)") is None  # None is not displayed
        assert capsys.readouterr().out == "42\n"
        assert s.run("x = 3") is None
        assert s.run("y = x + 1") is None
        assert s.run("y") == "4"
        # the module scope (the FILE) is visible
        assert s.run("square(x)") == "9"
        # the repl main must not clash with a `main` defined in the FILE
        s.run("main()")
        assert capsys.readouterr().out == "hello from main\n"
        # the second assignment turns `x` from const to var: this is why we
        # re-analyze everything at each input
        s.run("x = 5")
        assert s.run("x") == "5"

    def test_main_scope_loops_and_lists(self):
        s = self.make_session()
        # a `for` is compiled to more than one stmt: check that we execute them all
        s.run("total = 0\nfor i in range(4):\n    total += i")
        assert s.run("total") == "6"
        # a list literal needs the implicit import of the corresponding module
        s.run("w = [1, 2, 3]")
        assert s.run("len(w)") == "3"

    def test_main_scope_errors_and_rollback(self):
        s = self.make_session()
        s.run("x = 1")
        # a scoping error is reported before running anything
        with pytest.raises(SPyError) as exc:
            s.run("undefined_name + 1")
        assert exc.value.etype == "W_NameError"
        assert s.run("x") == "1"

        # a runtime error undoes the assignments done by the failed input
        with pytest.raises(SPyError) as exc:
            s.run("x = 2\nraise ValueError('boom')")
        assert exc.value.etype == "W_ValueError"
        assert s.run("x") == "1"
        # the failed input is not part of the session: we can use its names again
        s.run("x = 7")
        assert s.run("x") == "7"

    def test_module_scope_duplicate_def(self):
        s = self.bare_session(module_scope=True)
        s.add_module_input("def f() -> i32:\n    return 1")
        # scope analysis allows re-declaring a name, but the duplicate is
        # rejected here, so that the prelude is not poisoned
        with pytest.raises(SPyError) as exc:
            s.add_module_input("def f() -> i32:\n    return 2")
        assert exc.value.etype == "W_ScopeError"
        assert "already declared" in exc.value.w_exc.message
        assert "return 2" not in s.prelude
        # the session is still usable
        s.enter_main()
        assert s.run("f()") == "1"

    def test_failed_main_can_be_retried(self):
        s = self.bare_session(module_scope=True)
        # passes the check of add_module_input, but fails when the prelude is
        # imported by %main
        s.add_module_input("x = 1 // 0")
        with pytest.raises(SPyError) as exc:
            s.enter_main()
        assert exc.value.etype == "W_ZeroDivisionError"
        assert s.mode == "module"
        # a second %main reports the same error, not an AssertionError
        with pytest.raises(SPyError) as exc2:
            s.enter_main()
        assert exc2.value.etype == "W_ZeroDivisionError"
        assert s.mode == "module"

    def test_main_scope_class(self):
        s = self.make_session()
        # a class in main scope works like a nested class in a function
        s.run("@struct\nclass P:\n    x: i32")
        s.run("p = P(3)")
        assert s.run("p.x") == "3"
        # a non-@struct class gives the usual error, not UnboundLocalError
        with pytest.raises(SPyError) as exc:
            s.run("class Q:\n    x: i32")
        assert exc.value.etype == "W_WIP"

    def test_module_name_already_in_use(self):
        with pytest.raises(SPyError) as exc:
            self.make_session("", name="time")
        assert exc.value.etype == "W_ImportError"
        assert "rename" in exc.value.w_exc.message

    def test_traceback_file(self):
        s = self.make_session("def boom() -> None:\n    raise ValueError('boom')\n")
        with pytest.raises(SPyError) as exc:
            s.run("boom()")
        out = exc.value.format(use_colors=False)
        # the frame of the input shows <repl>, with a line number relative to
        # the inputs, and the corresponding source line
        assert "  * <repl> at <repl>:1\n" in out
        assert "boom()" in out
        # the frame of boom() still points to the FILE
        assert f"  * mymod::boom at {s.filename}:" in out

    def test_traceback_no_file(self):
        # the pseudo-file of the prelude must not clash with `<repl>`
        s = self.bare_session()
        with pytest.raises(SPyError) as exc:
            s.run("raise ValueError('boom')")
        out = exc.value.format(use_colors=False)
        assert "  * <repl> at <repl>:1\n" in out
        assert "raise ValueError('boom')" in out
