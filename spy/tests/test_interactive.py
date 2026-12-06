import textwrap

import pytest

from spy.errors import SPyError
from spy.vm.interactiveframe import InteractiveFrame, format_error
from spy.vm.vm import SPyVM


@pytest.mark.usefixtures("init")
class TestInteractive:
    @pytest.fixture
    def init(self):
        self.vm = SPyVM()
        self.out: list[str] = []
        self.frame = InteractiveFrame(self.vm, display=self.out.append)

    def run(self, src: str) -> list[str]:
        """
        Run `src` and return what was displayed by it.
        """
        self.out.clear()
        self.frame.run(textwrap.dedent(src))
        return list(self.out)

    def test_expr(self):
        assert self.run("1 + 2") == ["3"]

    def test_none_is_not_displayed(self):
        assert self.run("None") == []

    def test_many_statements(self):
        assert self.run("1\n2\n3") == ["1", "2", "3"]

    def test_def(self):
        src = """
        def foo() -> int:
            return 42
        """
        assert self.run(src) == []
        assert self.run("foo()") == ["42"]

    def test_locals(self):
        self.run("a = 20")
        assert self.run("a") == ["20"]
        self.run("a = a + 22")
        assert self.run("a") == ["42"]

    def test_locals_are_visible_to_other_stmts_only(self):
        self.run("N = 10")
        self.run("def getN() -> int:\n    return N\n")
        with SPyError.raises("W_UnboundLocalError"):
            self.run("getN()")

    def test_local_keeps_its_type(self):
        self.run("a = 1")
        with SPyError.raises("W_TypeError"):
            self.run("a = 'hello'")

    def test_compound_stmt(self):
        src = """
        total = 0
        for i in range(4):
            total = total + i
        total
        """
        assert self.run(src) == ["6"]

    def test_implicit_imports(self):
        assert self.run("[1, 2, 3]") == ["[1, 2, 3]"]

    def test_import(self):
        self.run("import math")
        assert self.run("math.sqrt(16.0)") == ["4.0"]

    def test_from_import(self):
        self.run("from math import sqrt")
        assert self.run("sqrt(16.0)") == ["4.0"]

    def test_import_inside_def(self):
        src = """
        import math
        def f() -> float:
            return math.sqrt(4.0)
        """
        self.run(src)
        assert self.run("f()") == ["2.0"]

    def test_forward_reference(self):
        src = """
        def foo() -> int:
            return bar()
        """
        self.run(src)
        with SPyError.raises("W_UnboundLocalError"):
            self.run("foo()")
        self.run("def bar() -> int:\n    return 42\n")
        assert self.run("foo()") == ["42"]

    def test_redefine_function(self):
        self.run("def foo() -> int:\n    return bar()\n")
        self.run("def bar() -> int:\n    return 42\n")
        assert self.run("foo()") == ["42"]
        self.run("def bar() -> int:\n    return 100\n")
        assert self.run("foo()") == ["100"]

    def test_redefine_function_with_another_type(self):
        self.run("def foo() -> int:\n    return 1\n")
        self.run("def foo() -> str:\n    return 'hello'\n")
        assert self.run("foo()") == ["'hello'"]

    def test_undefined_name(self):
        with SPyError.raises("W_NameError"):
            self.run("undefined_name")

    def test_undefined_name_in_class_body(self):
        src = """
        @struct
        class P:
            x: undefined_type
        """
        with SPyError.raises("W_NameError"):
            self.run(src)

    def test_global(self):
        self.run("a = 20")
        self.run("global b")
        self.run("b = a + 22")
        assert self.run("b") == ["42"]
        self.run("def getb() -> int:\n    return b\n")
        assert self.run("getb()") == ["42"]
        self.run("b = 7")
        assert self.run("getb()") == ["7"]

    def test_global_in_def(self):
        src = """
        global counter
        counter = 0
        def inc() -> None:
            global counter
            counter = counter + 1
        """
        self.run(src)
        self.run("inc()\ninc()")
        assert self.run("counter") == ["2"]

    def test_explicit_var_and_const_are_global(self):
        self.run("var x = 1")
        self.run("const y = 10")
        self.run("def f() -> int:\n    return x + y\n")
        assert self.run("f()") == ["11"]
        self.run("global x")
        self.run("x = 5")
        assert self.run("f()") == ["15"]

    def test_redefine_global_var(self):
        self.run("var x = 1")
        self.run("var x = 2")
        assert self.run("x") == ["2"]

    def test_global_const_type_alias(self):
        self.run("const T = list[i32]")
        self.run("def f() -> T:\n    return [1, 2]\n")
        assert self.run("f()") == ["[1, 2]"]

    def test_global_must_be_initialized(self):
        with SPyError.raises("W_ParseError", match="must be initialized"):
            self.run("var x: i32")

    def test_struct(self):
        src = """
        @struct
        class P:
            x: i32
            y: i32
        """
        self.run(src)
        self.run("p = P(1, 2)")
        assert self.run("p.x + p.y") == ["3"]

    def test_redefine_class(self):
        src = """
        @struct
        class P:
            x: i32
        """
        self.run(src)
        self.run("def getx(p: P) -> i32:\n    return p.x\n")
        assert self.run("getx(P(1))") == ["1"]
        src = """
        @struct
        class P:
            x: i32
            y: i32
        """
        self.run(src)
        assert self.run("P(1, 2).y") == ["2"]

    def test_generic_function(self):
        src = """
        def ident[T](x: T) -> T:
            return x
        """
        self.run(src)
        assert self.run("ident[i32](42)") == ["42"]
        assert self.run("ident[str]('hello')") == ["'hello'"]

    def test_generic_class(self):
        src = """
        @struct
        class Box[T]:
            value: T
        """
        self.run(src)
        assert self.run("Box[i32](42).value") == ["42"]

    def test_error_in_one_input_does_not_break_the_session(self):
        with SPyError.raises("W_NameError"):
            self.run("a = undefined_name")
        assert self.run("1 + 1") == ["2"]

    def test_parse_error_executes_nothing(self):
        with SPyError.raises("W_ParseError"):
            self.run("a = 1\nb = = 2")
        with SPyError.raises("W_NameError"):
            self.run("a")

    def test_format_error(self):
        self.run("def foo() -> int:\n    return 1 // 0\n")
        with pytest.raises(SPyError) as excinfo:
            self.run("foo()")
        msg = format_error(excinfo.value, use_colors=False)
        assert "Traceback (most recent call last)" in msg
        assert "repl::_interactive" in msg
        assert "repl::foo" in msg
        assert "ZeroDivisionError" in msg

    def test_format_error_in_decl(self):
        src = """
        @struct
        class P:
            x: undefined_type
        """
        with pytest.raises(SPyError) as excinfo:
            self.run(src)
        msg = format_error(excinfo.value, use_colors=False)
        assert "[module] repl" in msg

    def test_format_error_without_frame(self):
        with pytest.raises(SPyError) as excinfo:
            self.run("a = = 1")
        msg = format_error(excinfo.value, use_colors=False)
        assert "Traceback" not in msg
        assert "ParseError" in msg
