import textwrap
from typing import Optional

import pytest

import spy.ast as ast
from spy.analyze.importing import ImportAnalyzer
from spy.astcompile import astcompile_interactive
from spy.backend.spy import SPyBackend
from spy.fqn import FQN
from spy.parser import Parser
from spy.tests.test_parser import assert_node_dump
from spy.util import print_diff
from spy.vm.function import W_ASTFunc
from spy.vm.vm import SPyVM

# pretty rules to show RAW AST node classes, e.g. LocalDirect(x) instead of x
RAW_NODES = ("no-name", "no-assign", "no-poison")


@pytest.mark.usefixtures("init")
class TestASTCompile:
    @pytest.fixture
    def init(self, tmpdir):
        self.tmpdir = tmpdir
        self.vm = SPyVM()
        self.vm.path.append(str(self.tmpdir))

    def compile_src(self, src: str) -> None:
        """
        Compile source code without redshifting, to test astcompile output.
        """
        f = self.tmpdir.join("test.spy")
        src = textwrap.dedent(src)
        f.write(src)
        self.vm.import_("test")

    def write_src(self, src: str) -> None:
        """
        Write source code to test.spy without importing.
        """
        f = self.tmpdir.join("test.spy")
        src = textwrap.dedent(src)
        f.write(src)

    def compile_interactive(self, src: str) -> ast.Expr:
        """
        Parse a single expression and astcompile it in interactive mode against the
        lexical scope of `test::foo`'s body. This is meant to be similar to what
        SPdb does when evaluating interactive exprs.
        """
        fqn = FQN("test::foo")
        w_foo = self.vm.globals_get(fqn)
        assert isinstance(w_foo, W_ASTFunc)
        scope = w_foo.funcdef.body.scope
        assert scope is not None
        parser = Parser(src, "<test>")
        stmt = parser.parse_single_stmt()
        assert isinstance(stmt, ast.StmtExpr)
        return astcompile_interactive(stmt.value, scope)

    def assert_dump(
        self,
        expected: str,
        *,
        pretty: tuple[str, ...] = (),
        funcname: Optional[str] = None,
    ) -> None:
        b = SPyBackend(self.vm, pretty=pretty)
        if funcname is not None:
            fqn = FQN(f"test::{funcname}")
            w_func = self.vm.globals_get(fqn)
            assert isinstance(w_func, W_ASTFunc)
            b.modname = "test"
            b.dump_w_func(fqn, w_func)
            got = b.out.build().strip()
        else:
            got = b.dump_mod("test").strip()
        expected = textwrap.dedent(expected).strip()
        if got != expected:
            print_diff(expected, got, "expected", "got")
            pytest.fail("assert_dump failed")

    def assert_dump_decls(
        self,
        expected: str,
    ) -> None:
        """
        Dump all declarations using emit_decl, like the CLI does.
        """
        importer = ImportAnalyzer(self.vm, "test", use_spyc=False)
        importer.astcompile_all()
        mod = importer.getmod("test")
        b = SPyBackend(self.vm)
        b.modname = "test"
        b.emit_decls(mod.decls)
        got = b.out.build().strip()
        expected = textwrap.dedent(expected).strip()
        if got != expected:
            print_diff(expected, got, "expected", "got")
            pytest.fail("assert_dump_decls failed")

    def test_name_lowered_to_nameerror(self):
        self.compile_src("""
        def foo() -> i32:
            return bla
        """)
        expected = """
        def foo() -> i32:
            return PoisonExpr('name `bla` is not defined')
        """
        self.assert_dump(expected, pretty=RAW_NODES)

    def test_for(self):
        self.compile_src("""
        def foo(lst: dynamic) -> None:
            for i in lst:
                print(i)
        """)

        expected_pretty = """
        def foo(lst: dynamic) -> None:
            for i$0 in lst$0:
                print(i$0)
        """
        self.assert_dump(expected_pretty)

        expected_unpretty = """
        def foo(lst: dynamic) -> None:
            _$iter$0 = lst$0.__fastiter__()
            while _$iter$0.__continue_iteration__():
                i$0 = _$iter$0.__item__()
                _$iter$0 = _$iter$0.__next__()
                print(i$0)
        """
        self.assert_dump(expected_unpretty, pretty=("no-for",))

    def test_local_direct(self):
        self.compile_src("""
        def foo(x: i32) -> i32:
            y = x
            return y
        """)
        expected = """
        def foo(x: i32) -> i32:
            AssignLocal(y$0 := LocalDirect(x$0))
            return LocalDirect(y$0)
        """
        self.assert_dump(expected, pretty=RAW_NODES)

    def test_import_ref(self):
        self.compile_src("""
        def foo() -> None:
            print('hello')
        """)
        expected = """
        def foo() -> None:
            ImportRef(print)('hello')
        """
        self.assert_dump(expected, pretty=RAW_NODES)

    def test_outer_cell(self):
        self.compile_src("""
        var x: i32 = 0
        def foo() -> i32:
            global x
            x = 1
            return x
        """)
        expected = """
        def foo() -> i32:
            AssignCell(x := 1)
            return OuterCell(x)
        """
        self.assert_dump(expected, pretty=RAW_NODES, funcname="foo")

    def test_outer_direct(self):
        self.compile_src("""
        def outer() -> dynamic:
            x = 1
            def inner() -> i32:
                return x
            return inner
        """)
        expected = """
        def outer() -> dynamic:
            AssignLocal(x$0 := 1)
            def inner() -> ImportRef(i32):
                return OuterDirect(x$0)
            return LocalDirect(inner$0)
        """
        self.assert_dump(expected, pretty=RAW_NODES, funcname="outer")

    def test_global_vardef(self):
        self.write_src("""
        var x: i32 = 42
        def foo() -> i32:
            return x
        """)
        expected = """
        var x: i32 = 42

        def foo() -> i32:
            return x
        """
        self.assert_dump_decls(expected)

    def test_local_vardef_decls(self):
        self.write_src("""
        def foo() -> i32:
            var x: i32 = 1
            return x
        """)
        expected = """
        def foo() -> i32:
            x$0: i32 = 1
            return x$0
        """
        self.assert_dump_decls(expected)

    def test_import(self):
        self.write_src("""
        import math
        import math as m
        from math import sqrt
        from math import sqrt as sq
        """)
        expected = """
        import math
        import math as m
        from math import sqrt
        from math import sqrt as sq
        """
        self.assert_dump_decls(expected)

    def test_augassign(self):
        self.compile_src("""
        def foo(x: i32) -> i32:
            x += 1
            return x
        """)

        expected_pretty = """
        def foo(x: i32) -> i32:
            x$0 += 1
            return x$0
        """
        self.assert_dump(expected_pretty)

        expected_unpretty = """
        def foo(x: i32) -> i32:
            x$0 = x$0 + 1
            return x$0
        """
        self.assert_dump(expected_unpretty, pretty=("no-aug",))

    def test_augsetitem(self):
        self.compile_src("""
        def foo(items: dynamic, i: i32, j: i32, val: i32) -> None:
            items[i, j] += val
        """)

        expected_pretty = """
        def foo(items: dynamic, i: i32, j: i32, val: i32) -> None:
            items$0[i$0, j$0] += val$0
        """
        self.assert_dump(expected_pretty)

        expected_unpretty = """
        def foo(items: dynamic, i: i32, j: i32, val: i32) -> None:
            _$t$0 = items$0
            _$a$0 = i$0
            _$a$1 = j$0
            _$t$0[_$a$0, _$a$1] = _$t$0[_$a$0, _$a$1] + val$0
        """
        self.assert_dump(expected_unpretty, pretty=("no-aug",))

    def test_augsetattr(self):
        self.compile_src("""
        def foo(obj: dynamic, val: i32) -> None:
            obj.x += val
        """)

        expected_pretty = """
        def foo(obj: dynamic, val: i32) -> None:
            obj$0.x += val$0
        """
        self.assert_dump(expected_pretty)

        expected_unpretty = """
        def foo(obj: dynamic, val: i32) -> None:
            _$t$0 = obj$0
            _$t$0.x = _$t$0.x + val$0
        """
        self.assert_dump(expected_unpretty, pretty=("no-aug",))

    def test_interactive_name_resolution(self):
        self.compile_src("""
        X = 10

        def foo() -> None:
            Y = 20
        """)
        # X is an outer module-level const, resolved by walking the scope tree
        expr_X = self.compile_interactive("X")
        expected = """
        NameOuterDirect(
            sym=Symbol('X', 'const', 'direct'),
        )
        """
        assert_node_dump(expr_X, expected)

        expr_Y = self.compile_interactive("Y")
        expected = """
        NameLocalDirect(
            sym=Symbol('Y$0', 'const', 'direct'),
        )
        """
        assert_node_dump(expr_Y, expected)

        # an undefined name resolves to a lazy PoisonExpr
        expr_Z = self.compile_interactive("Z")
        expected = """
        PoisonExpr(err=SPyError('name `Z` is not defined'))
        """
        assert_node_dump(expr_Z, expected)
