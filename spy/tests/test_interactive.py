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

    def atomic(self, src: str) -> list[str]:
        self.out.clear()
        self.frame.run(textwrap.dedent(src), atomic=True)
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
        with SPyError.raises("W_NameError"):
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

    def test_no_forward_reference(self):
        self.run("def foo() -> int:\n    return bar()\n")
        with SPyError.raises("W_NameError"):
            self.run("foo()")
        self.run("def bar() -> int:\n    return 42\n")
        # foo was compiled when bar did not exist: it keeps the NameError
        with SPyError.raises("W_NameError"):
            self.run("foo()")

    def test_redefine_function(self):
        self.run("def bar() -> int:\n    return 42\n")
        self.run("def foo() -> int:\n    return bar()\n")
        assert self.run("foo()") == ["42"]
        self.run("def bar() -> int:\n    return 100\n")
        assert self.run("bar()") == ["100"]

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

    def test_failed_local_can_be_defined_again(self):
        with SPyError.raises("W_ZeroDivisionError"):
            self.run("z = 1 // 0")
        with SPyError.raises("W_NameError"):
            self.run("z")
        self.run("z = 5")
        assert self.run("z") == ["5"]

    def test_failed_loop_can_be_run_again(self):
        src = """
        for i in range(3):
            1 // (1 - i)
        """
        with SPyError.raises("W_ZeroDivisionError"):
            self.run(src)
        with SPyError.raises("W_NameError"):
            self.run("i")
        assert self.run("for i in range(2):\n    print(i)\n") == []

    def test_failed_scope_analysis_keeps_the_old_definition(self):
        self.run("def bar() -> int:\n    return 1\n")
        src = """
        def bar() -> int:
            var x: i32 = 1
            var x: i32 = 2
            return x
        """
        with SPyError.raises("W_ScopeError"):
            self.run(src)
        assert self.run("bar()") == ["1"]

    def test_failed_definition_keeps_the_old_definition(self):
        self.run("def foo() -> int:\n    return 1\n")
        src = """
        @struct
        class foo:
            x: undefined_type
        """
        with SPyError.raises("W_NameError"):
            self.run(src)
        assert self.run("foo()") == ["1"]
        self.run("def foo() -> int:\n    return 2\n")
        assert self.run("foo()") == ["2"]

    def test_failed_global_assign(self):
        self.run("global g")
        with SPyError.raises("W_ZeroDivisionError"):
            self.run("g = 1 // 0")
        self.run("g = 7")
        assert self.run("g") == ["7"]

    def test_not_atomic_by_default(self):
        with SPyError.raises("W_ZeroDivisionError"):
            self.run("a = 1\nb = 1 // 0")
        assert self.run("a") == ["1"]

    def test_atomic_failure_rolls_back_all_the_statements(self):
        src = """
        a = 1
        def foo() -> int:
            return 42
        global g
        g = 5
        b = 1 // 0
        """
        with SPyError.raises("W_ZeroDivisionError"):
            self.atomic(src)
        for name in ("a", "foo()", "g"):
            with SPyError.raises("W_NameError"):
                self.run(name)

    def test_atomic_failure_keeps_the_old_definitions(self):
        self.run("def foo() -> int:\n    return 1\n")
        src = """
        def foo() -> int:
            return 2
        1 // 0
        """
        with SPyError.raises("W_ZeroDivisionError"):
            self.atomic(src)
        assert self.run("foo()") == ["1"]
        self.run("def foo() -> int:\n    return 3\n")
        assert self.run("foo()") == ["3"]

    def test_atomic_success(self):
        src = """
        def foo() -> int:
            return 42
        a = foo()
        a
        """
        assert self.atomic(src) == ["42"]
        assert self.run("a") == ["42"]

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

    def test_mod_cell_assign_is_global(self):
        self.frame.mode = "mod"
        self.run("x = 10")
        self.run("def getx() -> int:\n    return x\n")
        assert self.run("getx()") == ["10"]
        assert self.run("x") == ["10"]

    def test_mod_cell_redefine_global(self):
        self.frame.mode = "mod"
        self.run("x = 1")
        self.run("x = 2")
        assert self.run("x") == ["2"]

    def test_mod_cell_annotated_assign(self):
        self.frame.mode = "mod"
        self.run("x: i32 = 5")
        assert self.run("x") == ["5"]
        with SPyError.raises("W_ParseError", match="must be initialized"):
            self.run("y: i32")

    def test_mod_cell_does_not_create_locals(self):
        self.frame.mode = "mod"
        self.run("x = 1")
        self.frame.mode = "auto"
        self.run("y = x + 1")
        assert self.run("y") == ["2"]

    def test_mod_cell_rejects_other_statements(self):
        self.frame.mode = "mod"
        with SPyError.raises("W_ParseError", match="only function and variable"):
            self.run("for i in range(3):\n    print(i)\n")
        with SPyError.raises("W_ParseError", match="only simple assignments"):
            self.run("a, b = 1, 2")

    def test_mod_cell_def_class_import(self):
        self.frame.mode = "mod"
        self.run("import math")
        self.run("def f() -> float:\n    return math.sqrt(4.0)\n")
        assert self.run("f()") == ["2.0"]
        self.run("@struct\nclass P:\n    x: i32\n")
        assert self.run("P(3).x") == ["3"]

    def test_run_cell_assign_is_local(self):
        self.frame.mode = "run"
        self.run("var x = 1")
        self.run("const y = 2")
        self.frame.mode = "auto"
        assert self.run("x + y") == ["3"]
        self.run("def f() -> int:\n    return x\n")
        with SPyError.raises("W_NameError"):
            self.run("f()")

    def test_run_cell_def_sees_locals(self):
        self.frame.mode = "run"
        self.run("N = 10")
        self.run("def getN() -> int:\n    return N\n")
        assert self.run("getN()") == ["10"]

    def test_run_cell_redefine_def(self):
        self.frame.mode = "run"
        self.run("def foo() -> int:\n    return 1\n")
        self.run("def foo() -> int:\n    return 2\n")
        assert self.run("foo()") == ["2"]

    def test_run_cell_class(self):
        self.frame.mode = "run"
        self.run("@struct\nclass P:\n    x: i32\n")
        assert self.run("P(3).x") == ["3"]
        self.run("@struct\nclass P:\n    x: i32\n    y: i32\n")
        assert self.run("P(3, 4).y") == ["4"]

    def test_run_cell_rejects_import_and_generics(self):
        self.frame.mode = "run"
        with SPyError.raises("W_ParseError", match="imports are not supported"):
            self.run("import math")
        with SPyError.raises("W_ParseError", match="generics are not supported"):
            self.run("def ident[T](x: T) -> T:\n    return x\n")

    def test_run_cell_failed_def_keeps_the_old_one(self):
        self.frame.mode = "run"
        self.run("def foo() -> int:\n    return 1\n")
        with SPyError.raises("W_NameError"):
            self.run("@struct\nclass foo:\n    x: undefined_type\n")
        assert self.run("foo()") == ["1"]

    def test_forward_reference_in_the_same_input(self):
        src = """
        def foo() -> int:
            return bar()

        def bar() -> int:
            return 42
        """
        self.run(src)
        assert self.run("foo()") == ["42"]

    def test_forward_reference_to_a_type_in_the_same_input(self):
        src = """
        def mk() -> P:
            return P(3)

        @struct
        class P:
            x: i32
        """
        self.run(src)
        assert self.run("mk().x") == ["3"]

    def test_forward_reference_in_mod_cell(self):
        self.frame.mode = "mod"
        src = """
        def foo() -> int:
            return bar() + N

        N = 1

        def bar() -> int:
            return 41
        """
        self.atomic(src)
        assert self.run("foo()") == ["42"]

    def test_forward_reference_does_not_cross_inputs(self):
        self.run("def foo() -> int:\n    return bar()\n")
        self.run("def bar() -> int:\n    return 42\n")
        with SPyError.raises("W_NameError"):
            self.run("foo()")

    def test_failed_group_of_decls_keeps_the_old_definitions(self):
        self.run("def foo() -> int:\n    return 1\n")
        src = """
        def foo() -> int:
            return 2

        @struct
        class Q:
            x: undefined_type
        """
        with SPyError.raises("W_NameError"):
            self.run(src)
        assert self.run("foo()") == ["1"]

    def test_redefine_two_names_in_one_input(self):
        self.run("def a() -> int:\n    return 1\n\ndef b() -> int:\n    return a()\n")
        self.run(
            "def a() -> int:\n    return 10\n\ndef b() -> int:\n    return a() + 1\n"
        )
        assert self.run("b()") == ["11"]

    def test_attr_names_module(self):
        self.run("import math")
        names = self.frame.attr_names("math")
        assert "sqrt" in names
        assert "__repr__" in names

    def test_attr_names_struct(self):
        src = """
        @struct
        class P:
            x: i32
            y: i32

            def norm(self) -> i32:
                return self.x
        """
        self.run(src)
        self.run("p = P(1, 2)")
        for name in ("P", "p"):
            names = self.frame.attr_names(name)
            assert {"x", "y", "norm"} <= set(names)

    def test_attr_names_nested(self):
        self.run("import math")
        assert "sqrt" in self.frame.attr_names("math")
        assert self.frame.attr_names("math.sqrt") != []

    def test_attr_names_does_not_call_or_change_anything(self):
        src = """
        def foo() -> int:
            print("called")
            return 1
        """
        self.run(src)
        scopes = (
            set(self.frame.mod_scope.symbols),
            set(self.frame.inter_scope.symbols),
        )
        assert self.frame.attr_names("foo()") == []
        assert self.frame.attr_names("foo().bar") == []
        assert self.frame.attr_names("1 + 2") == []
        assert self.frame.attr_names("nosuch") == []
        assert self.frame.attr_names("math.sqrt.nosuch") == []
        assert self.frame.attr_names("foo") != []
        assert scopes == (
            set(self.frame.mod_scope.symbols),
            set(self.frame.inter_scope.symbols),
        )
        assert self.out == []

    def test_attr_names_after_failed_name(self):
        assert self.frame.attr_names("nosuch") == []
        self.run("x = 1")
        assert self.run("x") == ["1"]
