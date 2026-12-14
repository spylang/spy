import sys

import pytest

from spy.console.introspect import Introspector, is_help_request
from spy.errors import SPyError
from spy.tests.support import CompilerTest, only_interp
from spy.vm.exc import W_Traceback
from spy.vm.primitive import W_Bool
from spy.vm.registry import ModuleRegistry
from spy.vm.str import W_Str
from spy.vm.vm import SPyVM

TESTMOD = ModuleRegistry("_test")


def _introspector(vm: "SPyVM") -> Introspector:
    # get the W_Traceback corresponding to the current app-level frame
    pyframe = sys._getframe().f_back.f_back.f_back  # type: ignore
    assert pyframe is not None
    w_tb = W_Traceback.from_py_frame(pyframe)
    f = w_tb.entries[-1]
    return Introspector(vm, f.spyframe, f.fqn.modname)


@TESTMOD.builtin_func
def w_complete(vm: "SPyVM", w_prefix: W_Str) -> W_Str:
    prefix = vm.unwrap_str(w_prefix)
    return vm.wrap(" ".join(_introspector(vm).complete(prefix)))  # type: ignore


@TESTMOD.builtin_func
def w_inspect(vm: "SPyVM", w_name: W_Str) -> W_Str:
    name = vm.unwrap_str(w_name)
    return vm.wrap(_introspector(vm).inspect(name))  # type: ignore


@TESTMOD.builtin_func
def w_is_variable(vm: "SPyVM", w_name: W_Str) -> W_Bool:
    name = vm.unwrap_str(w_name)
    return vm.wrap(_introspector(vm).is_variable(name))  # type: ignore


class TestIsHelpRequest:
    def test_help_requests(self):
        assert is_help_request("x?")
        assert is_help_request("math.sqrt?")

    def test_not_help_requests(self):
        assert not is_help_request("x")
        assert not is_help_request("?")
        assert not is_help_request("x = 1  # why?")
        assert not is_help_request("foo()?")


@only_interp
@pytest.mark.usefixtures("initmod")
class TestIntrospector(CompilerTest):
    SKIP_SPY_BACKEND_SANITY_CHECK = True

    @pytest.fixture
    def initmod(self):
        self.vm.make_module(TESTMOD)

    def test_complete_names(self):
        src = """
        from _test import complete

        def square(x: i32) -> i32:
            return x * x

        def foo(x: i32) -> str:
            y = x + 1
            return complete("sq") + "|" + complete("y") + "|" + complete("x")
        """
        mod = self.compile(src)
        sq, y, x = mod.foo(3).split("|")
        assert sq == "square"
        assert y == "y"
        assert x == "x"

    def test_complete_attributes(self):
        src = """
        from _test import complete
        import math

        def foo() -> str:
            w: list[i32] = [1, 2]
            return complete("math.sq") + "|" + complete(".x") + "|" + complete("w.")
        """
        mod = self.compile(src)
        math_sq, dot_x, w_attrs = mod.foo().split("|")
        assert math_sq == "math.sqrt"
        assert dot_x == ""  # nothing before the dot: no completions, no crash
        attrs = w_attrs.split()
        assert attrs
        # names starting with `_` are proposed only if explicitly typed
        assert all(not a.rpartition(".")[2].startswith("_") for a in attrs)

    def test_complete_hides_private_names(self):
        src = """
        from _test import complete

        def foo() -> str:
            return complete("s") + "|" + complete("_")
        """
        mod = self.compile(src)
        public, private = mod.foo().split("|")
        assert all(not n.startswith("_") for n in public.split())
        assert all(n.startswith("_") for n in private.split())

    def test_inspect(self):
        src = """
        from _test import inspect
        import math

        def square(x: i32) -> i32:
            "return the square of x"
            return x * x

        def foo(x: i32) -> str:
            w: list[i32] = [1]
            return (
                inspect("square") + "|" + inspect("math") + "|" + inspect("i32")
                + "|" + inspect("x") + "|" + inspect("w.append")
            )
        """
        mod = self.compile(src)
        square, math_mod, i32, x, append = mod.foo(3).split("|")
        assert "def square(i32) -> i32" in square
        assert "return the square of x" in square
        assert math_mod == "module math"
        assert i32 == "type i32"
        assert x == "type: i32"
        assert append.startswith("def w.append(")

    def test_inspect_unknown_name(self):
        src = """
        from _test import inspect

        def foo() -> str:
            return inspect("nosuch")
        """
        mod = self.compile(src)
        with pytest.raises(SPyError) as exc:
            mod.foo()
        assert exc.value.etype == "W_NameError"
        assert "name `nosuch` is not defined" in exc.value.w_exc.message

    def test_no_side_effects(self, capsys):
        # completing and inspecting never evaluate calls
        src = """
        from _test import complete

        def side_effect() -> i32:
            print("SIDE EFFECT")
            return 1

        def foo() -> str:
            return complete("side_effect().")
        """
        mod = self.compile(src)
        with pytest.raises(SPyError) as exc:
            mod.foo()
        assert exc.value.etype == "W_TypeError"
        assert "cannot evaluate `side_effect()`" in exc.value.w_exc.message
        assert capsys.readouterr().out == ""

    def test_is_variable(self):
        src = """
        from _test import is_variable

        G = 10

        def foo(x: i32) -> bool:
            return (
                is_variable("x") and is_variable("G") and not is_variable("abs")
                and not is_variable("nosuch")
            )
        """
        mod = self.compile(src)
        assert mod.foo(1)
