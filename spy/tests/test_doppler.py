import textwrap
from typing import Optional

import pytest

from spy import ast
from spy.analyze.sym import Color
from spy.backend.spy import SPyBackend
from spy.errors import SPyError
from spy.fqn import FQN
from spy.util import print_diff
from spy.vm.function import W_ASTFunc
from spy.vm.vm import SPyVM


@pytest.mark.usefixtures("init")
class TestDoppler:
    @pytest.fixture
    def init(self, tmpdir):
        # XXX there is a lot of code duplication with CompilerTest
        self.tmpdir = tmpdir
        self.vm = SPyVM()
        self.vm.path.append(str(self.tmpdir))

    def import_src(self, src: str) -> None:
        f = self.tmpdir.join("test.spy")
        src = textwrap.dedent(src)
        f.write(src)
        self.vm.import_("test")

    def redshift(self, src: str, *, error_mode="eager") -> None:
        self.import_src(src)
        self.vm.redshift(error_mode=error_mode)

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

    def test_simple(self):
        src = """
        def foo() -> i32:
            return 1 + 2
        """
        self.redshift(src)
        self.assert_dump("""
        def foo() -> i32:
            return 3
        """)

    def test_red_vars(self):
        src = """
        def foo(x: i32) -> i32:
            return x
        """
        self.redshift(src)
        self.assert_dump("""
        def foo(x: i32) -> i32:
            return x$0
        """)

    def test_funcargs(self):
        src = """
        def foo(x: i32, y: i32) -> i32:
            return x + y
        """
        self.redshift(src)
        self.assert_dump("""
        def foo(x: i32, y: i32) -> i32:
            return x$0 + y$0
        """)

    def test_fqn_format(self):
        src = """
        def foo(x: i32) -> None:
            var y: str = 'hello'
        """
        self.redshift(src)
        expected = """
        def `test::foo`(x: `builtins::i32`) -> `types::NoneType`:
            y$0: `builtins::str` = 'hello'
        """
        self.assert_dump(expected, pretty=("no-fqn",))

    def test_for_resugared(self):
        # by default we have pretty=for, so we print the SURFACE version of the for
        # loop. However, we want to make sure that we show the redshifted inner body (as
        # opposed to the original one). In this example, (1 + 2) is redshifted to 3.
        src = """
        from _testing_helpers import Dummy

        def foo(d: Dummy) -> i32:
            var s: i32 = 0
            for i in d.repeat(1 + 2):
                s = s + (1 + 2)
            return s
        """
        self.redshift(src)
        expected_pretty = """
        def foo(d: `_testing_helpers::Dummy`) -> i32:
            s$0: i32 = 0
            for i$0 in d$0.repeat(3):
                s$0 = s$0 + 3
            return s$0
        """
        self.assert_dump(expected_pretty)

        expected_unpretty = """
        def foo(d: `_testing_helpers::Dummy`) -> i32:
            s$0: i32 = 0
            _$iter$0: `_testing_helpers::DummyIterator` = d$0.repeat(3).__fastiter__()
            while _$iter$0.__continue_iteration__():
                i$0: i32 = _$iter$0.__item__()
                _$iter$0 = _$iter$0.__next__()
                s$0 = s$0 + 3
            return s$0
        """
        self.assert_dump(expected_unpretty, pretty=("no-for",))

    def test_augassign_resugared(self):
        # (1 + 2) must be shown redshifted, as in test_for_resugared
        src = """
        def foo(x: i32) -> i32:
            x += 1 + 2
            return x
        """
        self.redshift(src)
        expected_pretty = """
        def foo(x: i32) -> i32:
            x$0 += 3
            return x$0
        """
        self.assert_dump(expected_pretty)

        expected_unpretty = """
        def foo(x: i32) -> i32:
            x$0: i32 = x$0 + 3
            return x$0
        """
        self.assert_dump(expected_unpretty, pretty=("no-aug",))

    def test_augsetattr_resugared(self):
        src = """
        from unsafe import raw_ptr

        @struct
        class Box:
            value: i32

        def foo(b: raw_ptr[Box]) -> None:
            b.value += 1 + 2
        """
        self.redshift(src)
        expected_pretty = """
        def foo(b: `unsafe::raw_ptr[test::Box]`) -> None:
            b$0.value += 3
        """
        self.assert_dump(expected_pretty, funcname="foo")

        expected_unpretty = """
        def foo(b: `unsafe::raw_ptr[test::Box]`) -> None:
            _$t$0: `unsafe::raw_ptr[test::Box]` = b$0
            `unsafe::ptr_setfield[i32]::impl`(_$t$0, 'value', 0, `unsafe::ptr_getfield[i32]::byval`(_$t$0, 'value', 0) + 3)
        """
        self.assert_dump(
            expected_unpretty, funcname="foo", pretty=("no-aug", "no-metafunc")
        )

    def test_augsetitem_resugared(self):
        src = """
        from _testing_helpers import Dummy

        def foo(d: Dummy) -> None:
            d[1 + 1] += 1 + 2
        """
        self.redshift(src)
        expected_pretty = """
        def foo(d: `_testing_helpers::Dummy`) -> None:
            d$0[2] += 3
        """
        self.assert_dump(expected_pretty, funcname="foo")

        expected_unpretty = """
        def foo(d: `_testing_helpers::Dummy`) -> None:
            _$t$0: `_testing_helpers::Dummy` = d$0
            _$a$0: i32 = 2
            `_testing_helpers::Dummy::__setitem__`(_$t$0, _$a$0, `_testing_helpers::Dummy::__getitem__`(_$t$0, _$a$0) + 3)
        """
        self.assert_dump(
            expected_unpretty, funcname="foo", pretty=("no-aug", "no-metafunc")
        )

    def test_fstring_resugared(self):
        # (1 + 2) and (3 + 4) must be shown redshifted
        src = """
        def foo(x: i32, w: i32) -> str:
            return f"a {x + (1 + 2)!r:>{w + (3 + 4)}} {{b}}"
        """
        self.redshift(src)
        expected_pretty = """
        def foo(x: i32, w: i32) -> str:
            return f"a {x$0 + 3!r:>{w$0 + 7}} {{b}}"
        """
        self.assert_dump(expected_pretty, funcname="foo")

        expected_unpretty = """
        def foo(x: i32, w: i32) -> str:
            return `__spy__::fstring`('a ', `_fstring::f`(x$0 + 3, 'r', `__spy__::fstring`('>', `_fstring::f`(w$0 + 7, '', ''))), ' {b}')
        """
        self.assert_dump(expected_unpretty, funcname="foo", pretty=("no-fstring",))

    def test_fstring_resugared_escapes(self):
        src = r"""
        def foo(x: i32) -> str:
            return f"it's \"{x}\"\n"
        """
        self.redshift(src)
        expected = r"""
        def foo(x: i32) -> str:
            return f"it's \"{x$0}\"\n"
        """
        self.assert_dump(expected, funcname="foo")

    def test_op_between_red_and_blue(self):
        src = """
        def foo(x: i32) -> i32:
            return x + 1
        """
        self.redshift(src)
        self.assert_dump("""
        def foo(x: i32) -> i32:
            return x$0 + 1
        """)

    def test_dont_redshift_function_calls(self):
        src = """
        def inc(x: i32) -> i32:
            return x + 1

        def foo() -> i32:
            return inc(5)
        """
        self.redshift(src)
        expected = """
        def inc(x: i32) -> i32:
            return x$0 + 1

        def foo() -> i32:
            return `test::inc`(5)
        """
        self.redshift(src)
        self.assert_dump(expected)

    def test_blue_call(self):
        self.redshift("""
        @blue
        def ANSWER() -> i32:
            return 42

        def foo() -> i32:
            return ANSWER()
        """)
        self.assert_dump("""
        def foo() -> i32:
            return 42
        """)

    def test_blue_local_assign(self):
        self.redshift("""
        def foo() -> i32:
            x = 42
            return x
        """)
        self.assert_dump("""
        def foo() -> i32:
            return 42
        """)

    def test_blue_local_vardef(self):
        self.redshift("""
        def foo() -> i32:
            x: i32 = 42
            return x
        """)
        self.assert_dump("""
        def foo() -> i32:
            return 42
        """)

    def test_fold_blue_and_or_but_keep_side_effects(self):
        self.redshift("""
        from operator import OpSpec

        @blue.metafunc
        def foo(m_x):
            return OpSpec.const(True)

        def f() -> i32:
            return 0

        def call_and() -> bool:
            y = foo(f()) and True
            return y

        def call_or() -> bool:
            y = True or foo(f())
            return y

        """)

        expected = """
        def call_and() -> bool:
            tmp$0: i32 = `test::f`()
            tmp$1: bool = True
            return True
        """
        self.assert_dump(expected, funcname="call_and")

        expected = """
        def call_or() -> bool:
            tmp$0: i32 = `test::f`()
            tmp$1: bool = True
            return True
        """
        self.assert_dump(expected, funcname="call_or")

    def test_assignexpr_argument_is_not_folded(self):
        self.redshift("""
        def inc(x: i32) -> i32:
            return x + 1

        def foo() -> i32:
            x = 0
            y = inc(x := 1)
            return x + y
        """)
        self.assert_dump("""
        def inc(x: i32) -> i32:
            return x$0 + 1

        def foo() -> i32:
            x$0: i32 = 0
            y$0: i32 = `test::inc`(x$0 := 1)
            return x$0 + y$0
        """)

    def test_assignexpr_const_target_is_folded(self):
        self.redshift("""
        def foo(x: i32) -> None:
            pass

        def main() -> None:
            x = 0
            foo(x := 1)
            foo(y := 2)
            print(x)
            print(y)
        """)
        self.assert_dump("""
        def foo(x: i32) -> None:
            pass

        def main() -> None:
            x$0: i32 = 0
            `test::foo`(x$0 := 1)
            `test::foo`(2)
            print(x$0)
            print(2)
        """)

    def test_call_blue_closure(self):
        self.redshift("""
        @blue
        def make_fn():
            def fn(x: i32) -> i32:
                return x * 2
            return fn

        def foo() -> i32:
            return make_fn()(21)
        """)
        self.assert_dump("""
        def foo() -> i32:
            return `test::make_fn::fn`(21)

        def `test::make_fn::fn`(x: i32) -> i32:
            return x$0 * 2
        """)

    def test_call_func_already_redshifted(self):
        self.redshift("""
        @blue
        def make_foo():
            def fn() -> None:
                print('fn')

            def foo() -> None:
                fn()
                fn()
            return foo

        def main() -> None:
            make_foo()()
        """)
        self.assert_dump("""
        def main() -> None:
            `test::make_foo::foo`()

        def `test::make_foo::fn`() -> None:
            print('fn')

        def `test::make_foo::foo`() -> None:
            `test::make_foo::fn`()
            `test::make_foo::fn`()
        """)

    def test_binops(self):
        src = """
        def foo(i: i32, f: f64) -> None:
            i + i
            i - i
            i * i
            i / i
            i == i
            i != i
            i < i
            i <= i
            i > i
            i >= i
            f + f
            f - f
            f * f
            f / f
            f == f
            f != f
            f < f
            f <= f
            f > f
            f >= f
        """
        self.redshift(src)
        self.assert_dump("""
        def foo(i: i32, f: f64) -> None:
            i$0 + i$0
            i$0 - i$0
            i$0 * i$0
            i$0 / i$0
            i$0 == i$0
            i$0 != i$0
            i$0 < i$0
            i$0 <= i$0
            i$0 > i$0
            i$0 >= i$0
            f$0 + f$0
            f$0 - f$0
            f$0 * f$0
            f$0 / f$0
            f$0 == f$0
            f$0 != f$0
            f$0 < f$0
            f$0 <= f$0
            f$0 > f$0
            f$0 >= f$0
        """)

    def test_list(self):
        src = """
        def foo() -> dynamic:
            return [1, 3*4]
        """
        self.redshift(src)
        expected_pretty = """
        def foo() -> dynamic:
            return [1, 12]
        """
        self.assert_dump(expected_pretty)

        expected_call = """
        def foo() -> dynamic:
            return `__spy__::list_literal`(1, 12)
        """
        self.assert_dump(expected_call, pretty=("no-list",))

        expected_unpretty = """
        def foo() -> dynamic:
            arg0$0: i32 = 1
            arg1$0: i32 = 12
            return \
`list[i32]::_push`(\
`list[i32]::_push`(\
`list[i32]::new`(), arg0$0), arg1$0)
        """
        self.assert_dump(
            expected_unpretty,
            pretty=("no-list", "no-metafunc", "no-inlined-call"),
        )

    def test_tuple(self):
        src = """
        def foo(x: i32) -> dynamic:
            return (1, x + (2 + 3))
        """
        self.redshift(src)
        expected_pretty = """
        def foo(x: i32) -> dynamic:
            return (1, x$0 + 5)
        """
        self.assert_dump(expected_pretty)

        expected_unpretty = """
        def foo(x: i32) -> dynamic:
            return `tuple[i32, i32]::__make__`(1, x$0 + 5)
        """
        self.assert_dump(expected_unpretty, pretty=("no-tuple",))

    def test_dict(self):
        src = """
        def foo() -> dynamic:
            return {1: 2 + 3, 4: 5}
        """
        self.redshift(src)
        expected_pretty = """
        def foo() -> dynamic:
            return {1: 5, 4: 5}
        """
        self.assert_dump(expected_pretty)

        expected_unpretty = """
        def foo() -> dynamic:
            return `__spy__::dict_literal`(1, 5, 4, 5)
        """
        self.assert_dump(expected_unpretty, pretty=("no-dict",))

    def test_pure_blue_call_folded(self):
        src = """
        def foo() -> f64:
            return 1 + 2.5
        """
        self.redshift(src)
        self.assert_dump("""
        def foo() -> f64:
            return 3.5
        """)

    def test_blue_namespace(self):
        self.redshift("""
        @blue
        def add(T):
            def impl(x: T, y: T) -> T:
                return x + y
            return impl

        def foo() -> None:
            x = add(i32)(1, 2)
            y = add(f64)(1.0, 2.0)
        """)
        self.assert_dump("""
        def foo() -> None:
            x$0: i32 = `test::add[i32]::impl`(1, 2)
            y$0: f64 = `test::add[f64]::impl`(1.0, 2.0)

        def `test::add[i32]::impl`(x: i32, y: i32) -> i32:
            return x$0 + y$0

        def `test::add[f64]::impl`(x: f64, y: f64) -> f64:
            return x$0 + y$0
        """)

    def test_store_outer_var(self):
        self.redshift("""
        var x: i32 = 0
        def foo() -> None:
            global x
            x = 1
        """)
        self.assert_dump("""
        def foo() -> None:
            `test::x` = 1
        """)

    def test_format_prebuilt_exception(self):
        fname = str(self.tmpdir.join("test.spy"))
        self.redshift("""
        def foo() -> None:
            raise TypeError('foo')
            raise ValueError
        """)
        # without the "raise" rule, we show a call to operator::raise
        expected = f"""
        def foo() -> None:
            `operator::raise`('TypeError', 'foo', '{fname}', 3)
            `operator::raise`('ValueError', '', '{fname}', 4)
        """
        self.assert_dump(expected, pretty=("no-raise",))

        # by default, we show just a raise
        self.assert_dump("""
        def foo() -> None:
            raise TypeError('foo') # /.../test.spy:3
            raise ValueError # /.../test.spy:4
        """)

    def test_ast_color_map_populated(self):
        self.vm.ast_color_map = {}
        src = """
        def foo(i: i32) -> i32:
            return i + 2 * 3
        """
        self.import_src(src)
        w_foo_orig = self.vm.lookup_global(FQN("test::foo"))
        self.redshift(src)
        w_foo_rs = self.vm.lookup_global(FQN("test::foo"))

        def get_color(root: ast.Node, NodeType: type, src: Optional[str]) -> Color:
            assert self.vm.ast_color_map is not None
            node = root.find(NodeType, src)
            return self.vm.ast_color_map[node]

        foo_orig = w_foo_orig.funcdef  # type: ignore
        foo_rs = w_foo_rs.funcdef  # type: ignore

        # check the colors of the original function
        assert get_color(foo_orig, ast.Literal, "2") == "blue"
        assert get_color(foo_orig, ast.BinOp, "2 * 3") == "blue"
        assert get_color(foo_orig, ast.NameLocalDirect, "i") == "red"
        assert get_color(foo_orig, ast.BinOp, "i + 2 * 3") == "red"

        # check the colors of the redshifted function
        #
        # this is the node "6". Keep in mind that get_src() always points to the
        # original src "2 * 3"
        assert get_color(foo_rs, ast.Const, None) == "blue"
        #
        # this is the "+", but it has been shifted into a call to i32_add
        assert get_color(foo_rs, ast.Call, "i + 2 * 3") == "red"

    def test_blue_struct_const(self):
        src = """
        @struct
        class Point:
            x: i32
            y: i32

        @blue
        def make_point() -> Point:
            return Point(1, 2)

        def foo() -> Point:
            return make_point()
        """
        self.redshift(src)
        expected = """
        def foo() -> `test::Point`:
            return `test::Point::__make__`(1, 2)
        """
        self.assert_dump(expected, funcname="foo")

    def test_blue_struct_assign_no_dead_code(self):
        src = """
        @struct
        class Point:
            x: i32
            y: i32

        def foo() -> i32:
            # p is blue and unused, should be removed
            p = Point(1, 2)
            return 0
        """
        self.redshift(src)
        expected = """
        def foo() -> i32:
            return 0
        """
        self.assert_dump(expected, funcname="foo")

    def test_blue_struct_null_pointer_const(self):
        src = """
        from unsafe import gc_ptr

        @struct
        class Holder:
            ptr: gc_ptr[i32]

        @blue
        def make_holder() -> Holder:
            return Holder(gc_ptr[i32].NULL)

        def foo() -> Holder:
            return make_holder()
        """
        self.redshift(src)
        expected = """
        def foo() -> `test::Holder`:
            return `test::Holder::__make__`(`unsafe::gc_ptr[i32]::NULL`)
        """
        self.assert_dump(expected, funcname="foo")

    def test_dumper_uses_ast_color_map_for_bg(self, monkeypatch):
        # Verify that Dumper._dump_node passes correct bg argument based on ast_color_map
        from unittest.mock import Mock

        from spy.ast_dump import Dumper

        red_node = Mock()
        blue_node = Mock()

        monkeypatch.setattr(
            self.vm, "ast_color_map", {red_node: "red", blue_node: "blue"}
        )
        dumper = Dumper(use_colors=True, vm=self.vm)
        mock_write = Mock()
        monkeypatch.setattr(dumper, "write", mock_write)

        dumper._dump_node(red_node, "test", [], text_color="turquoise")
        mock_write.assert_any_call("test", color=None, bg="red")

        mock_write.reset_mock()

        dumper._dump_node(blue_node, "test", [], text_color="turquoise")
        mock_write.assert_any_call("test", color=None, bg="blue")

    def test_force_inline_call(self):
        # check that:
        #   - whole-module don't dump @force_inline functions
        #   - with pretty print we keep the function call BUT the args are redshifted
        #   - with no-inlined-call we show the body
        src = """
        from __spy__ import force_inline

        @force_inline
        def inc(x: i32) -> i32:
            return x + 1

        def foo(a: i32) -> i32:
            return inc(a + (1 + 2))
        """
        self.redshift(src)
        expected_pretty = """
        def foo(a: i32) -> i32:
            return `test::inc#__bare__`(a$0 + 3)
        """
        self.assert_dump(expected_pretty)

        expected_unpretty = """
        def foo(a: i32) -> i32:
            x$0: i32 = a$0 + 3
            return x$0 + 1
        """
        self.assert_dump(expected_unpretty, pretty=("no-inlined-call",))

    def test_metafunc_call(self):
        src = """
        def foo(x: i32) -> None:
            print(x + (1 + 2))
            print(x, "a")
        """
        self.redshift(src)
        expected_pretty = """
        def foo(x: i32) -> None:
            print(x$0 + 3)
            print(x$0, 'a')
        """
        self.assert_dump(expected_pretty, funcname="foo")

        expected_call = """
        def foo(x: i32) -> None:
            `_print::println[i32]`(x$0 + 3)
            `_print::print::impl`(x$0, 'a')
        """
        self.assert_dump(expected_call, funcname="foo", pretty=("no-metafunc",))

    def test_metafunc_type_call(self):
        # the callee is a type, but `type.__call__` is a metafunc
        src = """
        @struct
        class P:
            x: i32
            y: i32

        def foo(a: i32) -> P:
            return P(a, a + (1 + 2))
        """
        self.redshift(src)
        expected_pretty = """
        def foo(a: i32) -> `test::P`:
            return `test::P`(a$0, a$0 + 3)
        """
        self.assert_dump(expected_pretty, funcname="foo")

        expected_call = """
        def foo(a: i32) -> `test::P`:
            return `test::P::__make__`(a$0, a$0 + 3)
        """
        self.assert_dump(expected_call, funcname="foo", pretty=("no-metafunc",))

    def test_metafunc_getitem(self):
        src = """
        from _testing_helpers import Dummy

        def foo(d: Dummy, i: i32) -> i32:
            return d[i + (1 + 2)]
        """
        self.redshift(src)

        expected_pretty = """
        def foo(d: `_testing_helpers::Dummy`, i: i32) -> i32:
            return d$0[i$0 + 3]
        """
        self.assert_dump(expected_pretty, funcname="foo")

        expected_unpretty = """
        def foo(d: `_testing_helpers::Dummy`, i: i32) -> i32:
            return `_testing_helpers::Dummy::__getitem__`(d$0, i$0 + 3)
        """
        self.assert_dump(expected_unpretty, funcname="foo", pretty=("no-metafunc",))

    def test_metafunc_getattr(self):
        src = """
        @struct
        class P:
            x: i32
            y: i32

        def foo(p: P) -> i32:
            return p.x + (1 + 2)
        """
        self.redshift(src)
        expected_pretty = """
        def foo(p: `test::P`) -> i32:
            return p$0.x + 3
        """
        self.assert_dump(expected_pretty, funcname="foo")

        expected_unpretty = """
        def foo(p: `test::P`) -> i32:
            return `test::P::__get_x__`(p$0) + 3
        """
        self.assert_dump(expected_unpretty, funcname="foo", pretty=("no-metafunc",))

    def test_metafunc_callmethod(self):
        src = """
        from _testing_helpers import Dummy

        def foo(d: Dummy, i: i32) -> i32:
            return d.get(i + (1 + 2)) + (1 + 2)
        """
        self.redshift(src)
        expected_pretty = """
        def foo(d: `_testing_helpers::Dummy`, i: i32) -> i32:
            return d$0.get(i$0 + 3) + 3
        """
        self.assert_dump(expected_pretty, funcname="foo")

        expected_unpretty = """
        def foo(d: `_testing_helpers::Dummy`, i: i32) -> i32:
            return `_testing_helpers::Dummy::get`(d$0, i$0 + 3) + 3
        """
        self.assert_dump(expected_unpretty, funcname="foo", pretty=("no-metafunc",))

    def test_metafunc_binop(self):
        src = """
        from _testing_helpers import Dummy

        def foo(a: Dummy, b: Dummy) -> Dummy:
            return a + b
        """
        self.redshift(src)
        expected_pretty = """
        def foo(a: `_testing_helpers::Dummy`, b: `_testing_helpers::Dummy`) -> `_testing_helpers::Dummy`:
            return a$0 + b$0
        """
        self.assert_dump(expected_pretty, funcname="foo")

        expected_unpretty = """
        def foo(a: `_testing_helpers::Dummy`, b: `_testing_helpers::Dummy`) -> `_testing_helpers::Dummy`:
            return `_testing_helpers::Dummy::__add__`(a$0, b$0)
        """
        self.assert_dump(expected_unpretty, funcname="foo", pretty=("no-metafunc",))

    def test_metafunc_cmpop(self):
        src = """
        def foo(s: str, a: i32) -> bool:
            return s == str(a + (1 + 2))
        """
        self.redshift(src)
        expected_pretty = """
        def foo(s: str, a: i32) -> bool:
            return s$0 == str(a$0 + 3)
        """
        self.assert_dump(expected_pretty, funcname="foo")

        expected_unpretty = """
        def foo(s: str, a: i32) -> bool:
            return `operator::str_eq`(s$0, `i32::__str__`(a$0 + 3))
        """
        self.assert_dump(expected_unpretty, funcname="foo", pretty=("no-metafunc",))

    def test_metafunc_unaryop(self):
        src = """
        def foo(a: i32) -> i32:
            return -(a + (1 + 2))
        """
        self.redshift(src)
        expected_pretty = """
        def foo(a: i32) -> i32:
            return -(a$0 + 3)
        """
        self.assert_dump(expected_pretty, funcname="foo")

        expected_unpretty = """
        def foo(a: i32) -> i32:
            return `operator::i32_neg`(a$0 + 3)
        """
        self.assert_dump(expected_unpretty, funcname="foo", pretty=("no-metafunc",))

    def test_metafunc_getattr_setattr(self):
        src = """
        from unsafe import raw_ptr

        @struct
        class Box:
            value: i32

        def foo(b: raw_ptr[Box]) -> i32:
            setattr(b, "value", 1 + 2)
            return getattr(b, "value")
        """
        self.redshift(src)
        expected_pretty = """
        def foo(b: `unsafe::raw_ptr[test::Box]`) -> i32:
            setattr(b$0, 'value', 3)
            return getattr(b$0, 'value')
        """
        self.assert_dump(expected_pretty, funcname="foo")

        expected_unpretty = """
        def foo(b: `unsafe::raw_ptr[test::Box]`) -> i32:
            `unsafe::ptr_setfield[i32]::impl`(b$0, 'value', 0, 3)
            return `unsafe::ptr_getfield[i32]::byval`(b$0, 'value', 0)
        """
        self.assert_dump(expected_unpretty, funcname="foo", pretty=("no-metafunc",))

    def test_metafunc_setitem(self):
        src = """
        from _testing_helpers import Dummy

        def foo(d: Dummy, i: i32) -> None:
            d[i + (1 + 2)] = i + (1 + 2)
        """
        self.redshift(src)
        expected_pretty = """
        def foo(d: `_testing_helpers::Dummy`, i: i32) -> None:
            d$0[i$0 + 3] = i$0 + 3
        """
        self.assert_dump(expected_pretty, funcname="foo")

        expected_unpretty = """
        def foo(d: `_testing_helpers::Dummy`, i: i32) -> None:
            `_testing_helpers::Dummy::__setitem__`(d$0, i$0 + 3, i$0 + 3)
        """
        self.assert_dump(expected_unpretty, funcname="foo", pretty=("no-metafunc",))

    def test_metafunc_setattr(self):
        src = """
        from unsafe import raw_ptr

        @struct
        class Box:
            value: i32

        def foo(b: raw_ptr[Box]) -> None:
            b.value = 1 + 2
        """
        self.redshift(src)
        expected_pretty = """
        def foo(b: `unsafe::raw_ptr[test::Box]`) -> None:
            b$0.value = 3
        """
        self.assert_dump(expected_pretty, funcname="foo")

        expected_unpretty = """
        def foo(b: `unsafe::raw_ptr[test::Box]`) -> None:
            `unsafe::ptr_setfield[i32]::impl`(b$0, 'value', 0, 3)
        """
        self.assert_dump(expected_unpretty, funcname="foo", pretty=("no-metafunc",))

    def test_hide_autogen(self):
        src = """
        @struct
        class P:
            x: i32
            y: i32

        def foo(a: P, b: P) -> bool:
            return a == b
        """
        self.redshift(src)
        expected_pretty = """
        def foo(a: `test::P`, b: `test::P`) -> bool:
            return a$0 == b$0
        """
        self.assert_dump(expected_pretty)

        expected_all = """
        def `test::P::__eq__`(a: `test::P`, b: `test::P`) -> bool:
            return a$0.x == b$0.x and a$0.y == b$0.y

        def `test::P::__ne__`(a: `test::P`, b: `test::P`) -> bool:
            return not (a$0.x == b$0.x and a$0.y == b$0.y)

        def foo(a: `test::P`, b: `test::P`) -> bool:
            return a$0 == b$0
        """
        self.assert_dump(expected_all, pretty=("no-hide-autogen",))

    def test_precedence_of_desugared_expr(self):
        src = """
        from _testing_helpers import Dummy

        def foo(a: i32, b: i32, c: i32, d: Dummy) -> i32:
            x = a * (b + c)
            y = d + (d + d)
            return x
        """
        self.redshift(src)
        expected_pretty = """
        def foo(a: i32, b: i32, c: i32, d: `_testing_helpers::Dummy`) -> i32:
            x$0: i32 = a$0 * (b$0 + c$0)
            y$0: `_testing_helpers::Dummy` = d$0 + (d$0 + d$0)
            return x$0
        """
        self.assert_dump(expected_pretty, funcname="foo")

        expected_call = """
        def foo(a: i32, b: i32, c: i32, d: `_testing_helpers::Dummy`) -> i32:
            x$0: i32 = a$0 * (b$0 + c$0)
            y$0: `_testing_helpers::Dummy` = `_testing_helpers::Dummy::__add__`(d$0, `_testing_helpers::Dummy::__add__`(d$0, d$0))
            return x$0
        """
        self.assert_dump(expected_call, funcname="foo", pretty=("no-metafunc",))

    def test_force_inline_multiple_sites_unique_names(self):
        self.redshift("""
        from __spy__ import force_inline

        @force_inline
        def inc(x: i32) -> i32:
            return x + 1

        def foo(a: i32, b: i32) -> i32:
            return inc(a) + inc(b)
        """)
        expected = """
        def foo(a: i32, b: i32) -> i32:
            return __block__(x$0: i32 = a$0; x$0 + 1) + __block__(x$1: i32 = b$0; x$1 + 1)
        """
        self.assert_dump(expected, funcname="foo", pretty=("no-inlined-call",))

    def test_force_inline_renames_DesgugaredStmt(self):
        # both foo and total have three locals: s, i, n
        # when we inline, {s,i,n}$0 must be renamed to {s,i,n}$1
        #
        # NOTE: this tests that we do the rename inside the DesugaredStmt. It's purely
        # cosmetic, as DesugaredStmt is never executed and only used to pretty print.
        # See the comment about "memo mechanism" in rename_syms.
        self.redshift("""
        from __spy__ import force_inline
        from _testing_helpers import Dummy

        @force_inline
        def total(d: Dummy, n: i32) -> None:
            var s: i32 = 0
            for i in d.repeat(n):
                s = s + i

        def foo(d: Dummy) -> None:
            var s: i32 = 100
            var i: i32 = 101
            var n: i32 = 102
            total(d, 4)
        """)
        expected = """
        def foo(d: `_testing_helpers::Dummy`) -> None:
            s$0: i32 = 100
            i$0: i32 = 101
            n$0: i32 = 102
            d$1: `_testing_helpers::Dummy` = d$0
            n$1: i32 = 4
            s$1: i32 = 0
            for i$1 in d$1.repeat(n$1):
                s$1 = s$1 + i$1
            None
        """
        self.assert_dump(expected, funcname="foo", pretty=("no-inlined-call",))

    def test_force_inline_in_metafunc(self):
        # check that if we return a @force_inline OpSpec, we inline it
        # see also test_force_inline.py:test_metafunc
        self.redshift("""
        from __spy__ import force_inline
        from operator import OpSpec

        @blue.metafunc
        def double(m_x):
            @force_inline
            def impl(x: i32) -> i32:
                return x + x
            return OpSpec(impl)

        def foo() -> i32:
            return double(21)
        """)
        expected = """
        def foo() -> i32:
            x$0: i32 = 21
            return x$0 + x$0
        """
        self.assert_dump(
            expected,
            funcname="foo",
            pretty=("no-metafunc", "no-inlined-call"),
        )

    def test_nested_force_inline(self):
        self.redshift("""
        from __spy__ import force_inline

        @force_inline
        def inc(x: i32) -> i32:
            return x + 1

        @force_inline
        def add2(x: i32) -> i32:
            return inc(inc(x))

        def foo() -> i32:
            return add2(10)
        """)
        expected = """
        def foo() -> i32:
            x$0: i32 = 10
            x$1: i32 = x$0
            x$2: i32 = x$1 + 1
            return x$2 + 1
        """
        self.assert_dump(expected, funcname="foo", pretty=("no-inlined-call",))

    def test_pure_builtin_method(self):
        self.redshift("""
        def foo() -> str:
            return str(True)
        """)
        expected = """
        def foo() -> str:
            return 'True'
        """
        self.assert_dump(expected, funcname="foo")

    def test_residual_type_conversion(self):
        src = """
        def bar(x: f64) -> None:
            pass

        def foo(x: i32) -> f64:
            bar(x)           # func arg conv
            flag: bool = x   # local var conv
            if x:            # 'if conditional' conv
                pass
            return x         # return value conv
        """
        self.redshift(src)
        self.assert_dump("""
        def bar(x: f64) -> None:
            pass

        def foo(x: i32) -> f64:
            `test::bar`(`operator::i32_to_f64`(x$0))
            flag$0: bool = `operator::i32_to_bool`(x$0)
            if `operator::i32_to_bool`(x$0):
                pass
            return `operator::i32_to_f64`(x$0)
       """)

    def test_eager_type_conversion(self):
        src = """
        def bar(x: f64) -> None:
            pass

        def foo() -> f64:
            x = 42
            bar(x)               # func arg conv
            var flag: bool = x   # local var conv
            if x:                # 'if conditional' conv
                pass
            return x             # return value conv
        """
        self.redshift(src)
        self.assert_dump("""
        def bar(x: f64) -> None:
            pass

        def foo() -> f64:
            `test::bar`(42.0)
            flag$0: bool = True
            if True:
                pass
            return 42.0
        """)

    def test_eager_conversion_becomes_static_error(self):
        src = """
        def foo() -> str:
            x: object = 1
            return x
        """
        with SPyError.raises(
            "W_TypeError", match="Invalid cast. Expected `str`, got `i32`"
        ):
            self.redshift(src)

    def test_eager_conversion_become_lazy_error(self):
        src = """
        def foo() -> str:
            x: object = 1
            return x
        """
        self.redshift(src, error_mode="lazy")
        self.assert_dump("""
        def foo() -> str:
            raise TypeError('Invalid cast. Expected `str`, got `i32`') # /.../test.spy:4
        """)

    def test_for_lazy_error_in_iter(self):
        # an error in `iter` turns the lowered stmts into `raise`: there is nothing
        # left to resugar, so we must print the lowered stmts.
        #
        # NOTE: UnboundLocalError is a misproduct of lazy errors: the astcompiled code
        # tries to read $_iter but it was never assigned.
        src = """
        def foo() -> None:
            for x in 42:
                pass
        """
        self.redshift(src, error_mode="lazy")
        expected = """
        def foo() -> None:
            raise TypeError('method `i32::__fastiter__` does not exist') # /.../test.spy:3
            raise UnboundLocalError('read from uninitialized local') # /.../test.spy:3
        """
        self.assert_dump(expected)

    def test_unroll_simple(self):
        src = """
        from __spy__ import interp_tuple

        TUP = interp_tuple(1, 2, 3)

        def foo() -> i32:
            total = 0
            for i in unroll(TUP):
                y = i * 2
                total = total + y
            return total
        """
        self.redshift(src)
        expected = """
        def foo() -> i32:
            total$0: i32 = 0
            if True:  # unrolled #0
                total$0 = total$0 + 2
            if True:  # unrolled #1
                total$0 = total$0 + 4
            if True:  # unrolled #2
                total$0 = total$0 + 6
            return total$0
        """
        self.assert_dump(expected, funcname="foo")

    def test_unroll_nested(self):
        src = """
        from __spy__ import interp_tuple

        A = interp_tuple(1, 2)
        B = interp_tuple(10, 20)

        def foo() -> i32:
            total = 0
            for i in unroll(A):
                x = i * 100
                for j in unroll(B):
                    y = x + j
                    total = total + y
            return total
        """
        self.redshift(src)
        expected = """
        def foo() -> i32:
            total$0: i32 = 0
            if True:  # unrolled #0
                if True:  # unrolled #0
                    total$0 = total$0 + 110
                if True:  # unrolled #1
                    total$0 = total$0 + 120
            if True:  # unrolled #1
                if True:  # unrolled #0
                    total$0 = total$0 + 210
                if True:  # unrolled #1
                    total$0 = total$0 + 220
            return total$0
        """
        self.assert_dump(expected, funcname="foo")
