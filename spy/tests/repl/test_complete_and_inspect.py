import pytest

from spy.errors import SPyError
from spy.repl import ReplSession, _make_completer, is_complete
from spy.tests.repl.support import ReplTest

CMOD_SRC = """
import math

def square(x: i32) -> i32:
    "return the square of x"
    return x * x

def side_effect() -> i32:
    print("SIDE EFFECT")
    return 1
"""


class TestIsComplete:
    def test_is_complete(self):
        assert is_complete("x = 1")
        assert not is_complete("for i in range(3):")
        # not valid Python: SPy must be the one reporting the error
        assert is_complete("x = = 1")


class TestCompleteAndInspect(ReplTest):
    def make_cmod_session(self) -> ReplSession:
        s = self.make_session(CMOD_SRC, name="cmod")
        s.run("x = 3")
        s.run("w = [1, 2, 3]")
        return s

    def test_complete(self):
        s = self.make_cmod_session()
        # plain names: locals, globals of the module
        assert s.complete("x") == ["x"]
        assert s.complete("squa") == ["square"]
        # attributes; names starting with `_` are proposed only if explicit
        assert s.complete("math.sq") == ["math.sqrt"]
        names = s.complete("w.")
        assert names
        assert all(not n.rpartition(".")[2].startswith("_") for n in names)
        # nothing before the dot: no completions, and no crash
        assert s.complete(".x") == []

    def test_inspect(self):
        s = self.make_cmod_session()
        out = s.inspect("square")
        assert "def square(i32) -> i32" in out
        assert "return the square of x" in out
        assert s.inspect("math") == "module math"
        assert s.inspect("math.sqrt").startswith("def math.sqrt(")
        assert s.inspect("i32") == "type i32"
        assert s.inspect("x") == "type: i32"
        assert s.inspect("w.append").startswith("def w.append(")
        with pytest.raises(SPyError) as exc:
            s.inspect("math.nosuch")
        assert exc.value.etype == "W_TypeError"
        assert "has no attribute `nosuch`" in exc.value.w_exc.message

    def test_no_side_effects(self, capsys):
        # completing and inspecting never evaluate calls
        s = self.make_cmod_session()
        with pytest.raises(SPyError) as exc:
            s.complete("side_effect().")
        assert exc.value.etype == "W_TypeError"
        assert "cannot evaluate `side_effect()`" in exc.value.w_exc.message
        assert capsys.readouterr().out == ""

    def test_readline_completer(self):
        s = self.make_cmod_session()
        completer = _make_completer(s)
        assert completer("squa", 0) == "square"
        assert completer("squa", 1) is None
        assert completer("nosuch.", 0) is None  # errors are swallowed
        # a word starting with % is completed as a REPL command
        assert completer("%re", 0) == "%reset"
        assert completer("%re", 1) is None
