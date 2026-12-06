import textwrap
import traceback

import pytest

from spy.analyze.importing import ImportAnalyzer
from spy.backend.spy import (
    ALL_PRETTY_RULES,
    PRETTY_HELP,
    PRETTY_LEVELS,
    SPyBackend,
    pretty_level_to_items,
    resolve_pretty_rules,
)
from spy.tests.support import CompilerTest, only_interp
from spy.util import print_diff
from spy.vm.vm import SPyVM


def run_sanity_check_fixture(tmpdir_factory):
    """
    Run SPy backend sanity check at the end of the test session.

    This is called by the fixture in conftest.py. It checks all sources
    astcompiled during the test run and fails if any unsupported AST nodes
    are found.
    """
    sources = list(CompilerTest.ALL_COMPILED_SOURCES)
    if not sources:
        return

    tmpdir = tmpdir_factory.mktemp("spy_backend_sanity_check")
    vm = SPyVM()
    vm.path.append(str(tmpdir))
    b = SPyBackend(vm)

    for i, src in enumerate(sources):
        modname = f"test_backend_spy_{i}"
        src = textwrap.dedent(src)
        srcfile = tmpdir.join(f"{modname}.spy")
        srcfile.write(src)

        try:
            importer = ImportAnalyzer(vm, modname)
            importer.astcompile_all()
            mod = importer.getmod(modname)
        except Exception:
            continue

        b.modname = modname
        try:
            b.emit_decls(mod.decls)
        except NotImplementedError as exc:
            tb = traceback.extract_tb(exc.__traceback__)
            tb_lines = traceback.format_list(tb[-4:])

            print()
            print("=" * 70)
            print("SPy Backend Sanity Check FAILED")
            print("=" * 70)
            print("Traceback (last 4 entries):")
            for line in tb_lines:
                print(line, end="")
            print(f"\033[91m{exc.__class__.__name__}: {exc}\033[0m")
            print()
            print("Source code that triggered the error:")
            print(src)
            print("=" * 70)
            pytest.fail(f"SPy backend sanity check failed: {exc}")


@only_interp
class TestSPyBackend(CompilerTest):
    def assert_dump(
        self, expected: str, *, modname: str = "test", max_width: int = 88
    ) -> None:
        b = SPyBackend(self.vm, max_width=max_width)
        got = b.dump_mod(modname).strip()
        self.assert_same(got, expected)

    def assert_module_dump(self, expected: str, *, modname: str = "test") -> None:
        """
        Like assert_dump, but astcompile+dump the whole module.
        """
        importer = ImportAnalyzer(self.vm, modname)
        importer.astcompile_all()
        b = SPyBackend(self.vm)
        b.modname = modname
        b.emit_decls(importer.getmod(modname).decls)
        self.assert_same(b.out.build().strip(), expected)

    def assert_same(self, got: str, expected: str) -> None:
        expected = textwrap.dedent(expected).strip()
        if got != expected:
            print_diff(expected, got, "expected", "got")
            pytest.fail("assert_dump failed")

    def test_simple(self):
        mod = self.compile("""
        def foo() -> i32:
            pass
        """)
        self.assert_dump("""
        def foo() -> i32:
            pass
        """)

    def test_args_and_return(self):
        mod = self.compile("""
        def foo(x: i32, y: i32) -> i32:
            return 42
        """)
        self.assert_dump("""
        def foo(x: i32, y: i32) -> i32:
            return 42
        """)

    def test_expr_precedence(self):
        mod = self.compile("""
        def foo() -> None:
            a = 1 + 2 * 3
            b = 1 + (2 * 3)
            c = (1 + 2) * 3
        """)
        self.assert_dump("""
        def foo() -> None:
            a$0 = 1 + 2 * 3
            b$0 = 1 + 2 * 3
            c$0 = (1 + 2) * 3
        """)

    def test_expr_associativity(self):
        mod = self.compile("""
        def foo(a: i32, b: i32, c: i32) -> None:
            x = a - (b - c)
            xf = a - b - c
            y = (a - b) - c
            z = a - (b + c)
            w = a // (b // c)
            v = (a ** b) ** c
        """)
        self.assert_dump("""
        def foo(a: i32, b: i32, c: i32) -> None:
            x$0 = a$0 - (b$0 - c$0)
            xf$0 = a$0 - b$0 - c$0
            y$0 = a$0 - b$0 - c$0
            z$0 = a$0 - (b$0 + c$0)
            w$0 = a$0 // (b$0 // c$0)
            v$0 = (a$0 ** b$0) ** c$0
        """)

    def test_bool_ops(self):
        mod = self.compile("""
        def foo(a: bool, b: bool, c: bool) -> bool:
            return a and b or c

        def bar(a: bool, b: bool, c: bool) -> bool:
            return a or (b and c)

        def baz(a: bool, b: bool, c: bool) -> bool:
            return a or b or c

        def qux(a: bool, b: bool, c: bool) -> bool:
            return a and b and c
        """)
        self.assert_dump("""
        def foo(a: bool, b: bool, c: bool) -> bool:
            return a$0 and b$0 or c$0

        def bar(a: bool, b: bool, c: bool) -> bool:
            return a$0 or b$0 and c$0

        def baz(a: bool, b: bool, c: bool) -> bool:
            return a$0 or b$0 or c$0

        def qux(a: bool, b: bool, c: bool) -> bool:
            return a$0 and b$0 and c$0
        """)

    def test_unary_ops(self):
        mod = self.compile("""
        def foo(a: bool, b: i32, c: i32) -> None:
            x = not a
            y = not (b == c)
            z = -b
            w = -(b + c)
            v = ~b
        """)
        self.assert_dump("""
        def foo(a: bool, b: i32, c: i32) -> None:
            x$0 = not a$0
            y$0 = not b$0 == c$0
            z$0 = -b$0
            w$0 = -(b$0 + c$0)
            v$0 = ~b$0
        """)

    def test_assignexpr_expr(self):
        mod = self.compile("""
        def foo() -> i32:
            return (x := 1)
        """)
        self.assert_dump("""
        def foo() -> i32:
            return x$0 := 1
        """)

    def test_binop(self):
        mod = self.compile(r"""
        def foo() -> None:
            a + b
            a - b
            a * b
            a / b
            a // b
            a % b
            a << b
            a >> b
            a & b
            a | b
            a ^ b
            -a
        """)
        self.assert_dump(r"""
        def foo() -> None:
            a + b
            a - b
            a * b
            a / b
            a // b
            a % b
            a << b
            a >> b
            a & b
            a | b
            a ^ b
            -a
        """)

    def test_vardef(self):
        mod = self.compile("""
        def foo() -> None:
            x: i32 = 1
            y: f64 = 2.0
        """)
        self.assert_dump("""
        def foo() -> None:
            x$0: i32 = 1
            y$0: f64 = 2.0
        """)

    def test_implicit_declaration(self):
        self.backend = "doppler"
        mod = self.compile("""
        def foo() -> None:
            var x: i32 = 1
            var y = 2.0
        """)
        self.assert_dump("""
        def foo() -> None:
            x$0: i32 = 1
            y$0: f64 = 2.0
        """)

    def test_dont_dump_blue_func(self):
        """
        The primary use case for the SPy backend is to show what happens after
        redshift, so @blue funcs should not be dumped.
        """
        mod = self.compile("""
        @blue
        def GET_X():
            return 42

        def foo() -> None:
            pass
        """)
        self.assert_dump("""
        def foo() -> None:
            pass
        """)

    def test_func_aliases(self):
        mod = self.compile("""
        @blue.generic
        def add(T):
            def impl(x: T, y: T) -> T:
                return x + y
            return impl

        add_i32 = add[i32]
        add_f64 = add[f64]

        def foo() -> None:
            add_i32(1, 2)
            add_f64(3.4, 5.6)
        """)
        self.assert_dump("""
        add_i32 = `test::add[i32]`
        add_f64 = `test::add[f64]`

        def `test::add[i32]`(x: i32, y: i32) -> i32:
            return x$0 + y$0

        def `test::add[f64]`(x: f64, y: f64) -> f64:
            return x$0 + y$0

        def foo() -> None:
            add_i32(1, 2)
            add_f64(3.4, 5.6)
        """)

    def test_while(self):
        src = """
        def foo() -> None:
            while 1:
                pass
        """
        self.compile(src)
        self.assert_dump(src)

    def test_for_unroll(self):
        src = """
        def foo() -> None:
            for i in unroll(TUP):
                pass
        """
        self.compile(src)
        expected = """
        def foo() -> None:
            _$iter$0 = TUP
            for _$getter$0 in unroll(_$iter$0):
                i$0 = _$getter$0(_$iter$0)
                pass
        """
        self.assert_dump(expected)

    def test_FuncDef(self):
        src = """
        def outer() -> None:
            def inner(x: i32, y: i32) -> None:
                pass
        """
        self.compile(src)
        self.assert_dump(src)

    def test_call(self):
        src = """
        def add(x: i32, y: i32) -> i32:
            return x + y

        def foo() -> i32:
            return add(x, y)
        """
        expected = """
        def add(x: i32, y: i32) -> i32:
            return x$0 + y$0

        def foo() -> i32:
            return add(x, y)
        """
        self.compile(src)
        self.assert_dump(expected)

    def test_callmethod(self):
        src = """
        def foo() -> i32:
            return x.bar(1, 2, 3)
        """
        self.compile(src)
        self.assert_dump(src)

    def test_getitem(self):
        src = """
        def foo() -> None:
            return x[i, 1]
        """
        self.compile(src)
        self.assert_dump(src)

    def test_setitem(self):
        src = """
        def foo() -> None:
            x[i, 1] = 0
        """
        self.compile(src)
        self.assert_dump(src)

    def test_getattr(self):
        src = """
        def foo() -> None:
            return x.foo
        """
        self.compile(src)
        self.assert_dump(src)

    def test_setattr(self):
        src = """
        def foo() -> None:
            x.foo = 42
        """
        self.compile(src)
        self.assert_dump(src)

    def test_prefixed_int_literal(self):
        src = """
        def foo() -> None:
            i8(1)
            u8(2)
            i64(3)
            u64(4)
        """
        self.compile(src)
        self.assert_dump(src)

    def test_if(self):
        src = """
        def foo() -> None:
            if 1:
                aaa
            if 2:
                bbb
            else:
                ccc
        """
        self.compile(src)
        self.assert_dump(src)

    def test_list_literal(self):
        src = """
        def foo() -> dynamic:
            return [1, 2, 3]
        """
        expected = """
        def foo() -> dynamic:
            return [1, 2, 3]
        """
        self.compile(src)
        self.assert_dump(expected)

    def test_tuple_literal(self):
        src = """
        def foo() -> dynamic:
            return (1, 2, 3)
        """
        self.compile(src)
        self.assert_dump(src)

    def test_slice(self):
        src = """
        def foo() -> dynamic:
            return [1, 2, 3][:1:-1]
        """
        expected = """
        def foo() -> dynamic:
            return [1, 2, 3][:1:-1]
        """
        self.compile(src)
        self.assert_dump(expected)

    def test_unpack_assign(self):
        src = """
        def foo() -> None:
            a, b, c = x
        """
        expected = """
        def foo() -> None:
            _$t$0 = x
            a$0, b$0, c$0 = _$t$0
        """
        self.compile(src)
        self.assert_dump(expected)

    def test_aug_assign(self):
        src = """
        def foo() -> None:
            x = 0
            x += 1
        """
        expected = """
        def foo() -> None:
            x$0 = 0
            x$0 += 1
        """
        self.compile(src)
        self.assert_dump(expected)

    def test_ptr(self):
        src = """
        from unsafe import raw_ptr

        def foo(p: raw_ptr[i32]) -> None:
            pass
        """
        expected = """
        def foo(p: `unsafe::raw_ptr[i32]`) -> None:
            pass
        """
        self.compile(src)
        self.assert_dump(expected)

    def test_classdef(self):
        src = """
        def foo() -> None:
            @struct
            class Point:
                x: i32
                y: i32
        """
        self.compile(src)
        self.assert_dump(src)

    def test_global_classdef(self):
        src = """
        @struct
        class Point:
            x: i32
            y: i32

        def foo(p: Point) -> i32:
            return p.x
        """
        expected = """
        @struct
        class Point:
            x: i32
            y: i32

        def foo(p: Point) -> i32:
            return p$0.x
        """
        self.write_file("test.spy", src)
        self.assert_module_dump(expected)

    def test_raise(self):
        src = """
        def foo() -> None:
            raise Exception('foo')
        """
        self.compile(src)
        self.assert_dump(src)

    def test_varargs(self):
        src = """
        def foo(a: i32, b: i32, *args: i32) -> i32:
            pass
        """
        self.compile(src)
        self.assert_dump(src)

    def test_dict_literal(self):
        src = """
        def foo() -> None:
            x = {10: 50, 60: 40}
        """
        expected = """
        def foo() -> None:
            x$0 = {10: 50, 60: 40}
        """
        self.compile(src)
        self.assert_dump(expected)

    def test_blockexpr(self):
        self.compile("""
        def foo() -> i32:
            return __block__('''
                x: i32 = 1
                x
            ''') + 2
        """)
        self.assert_dump("""
        def foo() -> i32:
            return __block__(
                x$0: i32 = 1
                x$0
            ) + 2
        """)

    def test_blockexpr_nested_if(self):
        self.compile("""
        def foo(a: i32) -> i32:
            return __block__('''
                if a:
                    pass
                a
            ''') + 2
        """)
        self.assert_dump("""
        def foo(a: i32) -> i32:
            return __block__(
                if a$0:
                    pass
                a$0
            ) + 2
        """)

    def test_blockexpr_stmt(self):
        self.compile("""
        def foo() -> None:
            __block__('''
                x: i32 = 1
                x
            ''')
        """)
        self.assert_dump("""
        def foo() -> None:
            x$0: i32 = 1
            x$0
        """)

    def test_blockexpr_assign(self):
        self.compile("""
        def foo() -> None:
            y = __block__('''
                x: i32 = 1
                x
            ''')
        """)
        self.assert_dump("""
        def foo() -> None:
            x$0: i32 = 1
            y$0 = x$0
        """)

    def test_blockexpr_return(self):
        self.compile("""
        def foo() -> i32:
            return __block__('''
                x: i32 = 1
                x
            ''')
        """)
        self.assert_dump("""
        def foo() -> i32:
            x$0: i32 = 1
            return x$0
        """)

    def test_wrap_call(self):
        src = """
        def foo() -> None:
            bar(aaaaa, bbbbb)
        """
        expected = """
        def foo() -> None:
            bar(
                aaaaa, bbbbb
            )
        """
        self.compile(src)
        self.assert_dump(expected, max_width=20)

    def test_wrap_def(self):
        src = """
        def foo(a: i32, b: i32) -> None:
            def bar(a: i32, b: i32) -> None:
                pass
        """
        expected = """
        def foo(
            a: i32, b: i32
        ) -> None:
            def bar(
                a: i32, b: i32
            ) -> None:
                pass
        """
        self.compile(src)
        self.assert_dump(expected, max_width=24)

    def test_wrap_brackets(self):
        src = """
        def foo() -> None:
            obj.meth(aaaaa, bbbbb)
            obj[aaaaa, bbbbb]
            obj[aaaaa, bbbbb] = 0
            obj[aaaaa, bbbbb] += 1
            x = [aaaaa, bbbbb]
            y = (aaaaa, bbbbb)
            z = {aaaaa: bbbbb}
        """
        expected = """
        def foo() -> None:
            obj.meth(
                aaaaa, bbbbb
            )
            obj[
                aaaaa, bbbbb
            ]
            obj[
                aaaaa, bbbbb
            ] = 0
            obj[
                aaaaa, bbbbb
            ] += 1
            x$0 = [
                aaaaa, bbbbb
            ]
            y$0 = (
                aaaaa, bbbbb
            )
            z$0 = {
                aaaaa: bbbbb
            }
        """
        self.compile(src)
        self.assert_dump(expected, max_width=20)

    def test_wrap_dont_split_fstring(self):
        src = """
        def foo() -> str:
            return f"{bar(aaaaa, bbbbb)}"
        """
        self.compile(src)
        self.assert_dump(src, max_width=20)

    def test_wrap_blockexpr(self):
        self.compile("""
        def foo() -> i32:
            return __block__('''
                x: i32 = 1
                x
            ''') + 2
        """)
        expected = """
        def foo() -> i32:
            return __block__(
                x$0: i32 = 1
                x$0
            ) + 2
        """
        self.assert_dump(expected, max_width=24)

    def test_typed_consts(self):
        self.backend = "doppler"
        src = """
        def foo() -> None:
            var a = i8(1)
            var b = u8(1)
            var c = i32(1)
            var d = u32(1)
            var e = i64(1)
            var f = u64(1)
            var g = f32(1.0)
            var h = f64(1.0)
        """
        self.compile(src)
        self.assert_dump("""
        def foo() -> None:
            a$0: i8 = i8(1)
            b$0: u8 = u8(1)
            c$0: i32 = 1
            d$0: u32 = u32(1)
            e$0: i64 = i64(1)
            f$0: u64 = u64(1)
            g$0: f32 = f32(1.0)
            h$0: f64 = 1.0
        """)


def test_resolve_pretty_rules():
    ALL = frozenset(ALL_PRETTY_RULES)
    assert resolve_pretty_rules() == ALL
    assert resolve_pretty_rules(["all"]) == ALL
    assert resolve_pretty_rules(["none"]) == set()
    assert resolve_pretty_rules(["no-fqn"]) == ALL - {"fqn"}
    assert resolve_pretty_rules(["no-fqn", "no-name"]) == ALL - {"fqn", "name"}
    # a rule which is already pretty is a no-op
    assert resolve_pretty_rules(["fqn"]) == ALL
    # items are applied from left to right
    assert resolve_pretty_rules(["none", "fqn"]) == {"fqn"}
    assert resolve_pretty_rules(["none", "fqn", "no-fqn"]) == set()
    assert resolve_pretty_rules(["no-fqn", "all"]) == ALL
    assert resolve_pretty_rules(["no-fqn", "fqn"]) == ALL
    with pytest.raises(ValueError, match="unknown rule `xyz`"):
        resolve_pretty_rules(["xyz"])
    with pytest.raises(ValueError, match="unknown rule `no-xyz`"):
        resolve_pretty_rules(["no-xyz"])


def test_pretty_level_to_items():
    def rules(level: str) -> frozenset[str]:
        return resolve_pretty_rules(pretty_level_to_items(level))

    ALL = frozenset(ALL_PRETTY_RULES)
    assert rules("0") == set()
    assert rules("1") == {"name", "assign", "poison"}
    assert rules("2") == {
        "name",
        "assign",
        "poison",
        "fqn",
        "op",
        "raise",
        "hide-autogen",
    }
    assert rules("all") == ALL


def test_pretty_help_levels():
    # sanity check that levels in PRETTY_HELP are accurate
    lines = PRETTY_HELP.splitlines()
    for n, rules in enumerate(PRETTY_LEVELS):
        if not rules:
            continue
        start = lines.index(f"  -P{n}") + 1
        block = []
        while start < len(lines) and lines[start].strip():
            block.append(lines[start].split()[0])
            start += 1
        assert block == rules
