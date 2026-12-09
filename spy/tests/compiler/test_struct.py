import pytest

from spy.errors import SPyError
from spy.fqn import FQN
from spy.tests.support import CompilerTest, expect_errors, only_interp
from spy.tests.wasm_wrapper import WasmPtr
from spy.vm.b import B
from spy.vm.modules.unsafe import UNSAFE
from spy.vm.object import W_Type
from spy.vm.registry import ModuleRegistry
from spy.vm.struct import UnwrappedStruct


def test_UnwrappedStruct():
    us1 = UnwrappedStruct(FQN("test::Point"), {"x": 1, "y": 2})
    us2 = UnwrappedStruct(FQN("test::Point"), {"x": 1, "y": 2})
    us3 = UnwrappedStruct(FQN("test::Point"), {"x": 3, "y": 4})
    us4 = UnwrappedStruct(FQN("aaaa::bbbbb"), {"x": 1, "y": 2})
    assert us1 == us2
    assert us1 != us3
    assert us1 != us4
    assert us1 == (1, 2)


class TestStructOnStack(CompilerTest):
    """
    Test for structs allocated on the stack, passed around by value as
    primitive types.

    There are additional tests for ptr-to-structs in tests/compiler/unsafe.
    """

    def test_simple(self):
        src = """
        @struct
        class Point:
            x: i32
            y: i32

        def foo(x: i32, y: i32) -> i32:
            p = Point(x, y)
            return p.x + p.y

        def bar(x: i32, y: i32) -> i32:
            p = Point.__make__(x, y)
            return p.x + p.y
        """
        mod = self.compile(src)
        assert mod.foo(3, 4) == 7
        assert mod.bar(5, 6) == 11

    def test_make_blue(self):
        src = """
        from __spy__ import COLOR

        @struct
        class Point:
            x: i32
            y: i32

        @blue
        def sum_fields(p: Point) -> i32:
            return p.x + p.y

        def ctor() -> i32:
            return sum_fields(Point(1, 2))

        def ctor_color() -> str:
            return COLOR(Point(1, 2))

        def item_color() -> str:
            return COLOR(Point(1, 2).x)

        def make() -> i32:
            return sum_fields(Point.__make__(3, 4))

        def make_color() -> str:
            return COLOR(Point.__make__(3, 4))
        """
        mod = self.compile(src)
        assert mod.ctor() == 3
        assert mod.ctor_color() == "blue"
        assert mod.item_color() == "blue"
        assert mod.make() == 7
        assert mod.make_color() == "blue"

    def test_make_mixed_args(self):
        src = """
        from __spy__ import COLOR

        @struct
        class Point:
            x: i32
            y: i32

        def ctor(x: i32) -> Point:
            return Point(x, 2)

        def ctor_color(x: i32) -> str:
            return COLOR(Point(x, 2))

        def make(y: i32) -> Point:
            return Point.__make__(1, y)

        def make_color(y: i32) -> str:
            return COLOR(Point.__make__(1, y))
        """
        mod = self.compile(src)
        assert mod.ctor(3) == (3, 2)
        assert mod.ctor_color(3) == "red"
        assert mod.make(4) == (1, 4)
        assert mod.make_color(4) == "red"

    def test_blue_nested_struct(self):
        src = """
        from unsafe import gc_ptr, raw_ptr

        @struct
        class Inner:
            value: i32
            name: str
            gc: gc_ptr[i32]
            raw: raw_ptr[i32]

        @struct
        class Outer:
            inner: Inner
            value: i32

        @blue
        def assert_blue(value):
            return value

        def foo() -> i32:
            inner = Inner(42, "hello", gc_ptr[i32].NULL, raw_ptr[i32].NULL)
            outer = assert_blue(Outer(inner, 7))
            if outer.inner.gc != gc_ptr[i32].NULL:
                return -1
            if outer.inner.raw != raw_ptr[i32].NULL:
                return -2
            return outer.inner.value + outer.value + len(outer.inner.name)
        """
        mod = self.compile(src)
        assert mod.foo() == 54

    def test_blue_fields(self):
        src = """
        from __spy__ import COLOR

        @struct
        class Point:
            x: int
            y: int

        def color_of_struct() -> str:
            p = Point(1, 2)
            return COLOR(p)

        def color_of_field() -> str:
            p = Point(1, 2)
            return COLOR(p.x)
        """
        mod = self.compile(src)
        assert mod.color_of_struct() == "blue"
        assert mod.color_of_field() == "blue"

    def test_str_field(self):
        mod = self.compile("""
        @struct
        class Named:
            name: str
            value: i32

        def make(n: str, v: i32) -> Named:
            return Named(n, v)
        """)
        s = mod.make("hello", 42)
        assert s == ("hello", 42)
        assert s.name == "hello"
        assert s.value == 42

    def test_wrong_field(self):
        src = """
        @struct
        class Point:
            x: i32
            y: i32

        def foo() -> i32:
            p = Point(0, 0)
            return p.z
        """
        errors = expect_errors(
            "type `test::Point` has no attribute 'z'",
            ("this is `test::Point`", "p"),
            ("`p` defined here", "p"),
        )
        self.compile_raises(src, "foo", errors)

    def test_spy_unwrap(self):
        src = """
        @struct
        class Point:
            x: i32
            y: i32

        def make_point(x: i32, y: i32) -> Point:
            return Point(x, y)

        def get_x(p: Point) -> i32:
            return p.x
        """
        mod = self.compile(src)
        p = mod.make_point(1, 2)
        assert p == (1, 2)
        assert mod.get_x(p) == 1

    def test_module_registry_struct_type(self):
        # check that ModuleRegistry.struct_type works
        self.SKIP_SPY_BACKEND_SANITY_CHECK = True
        EXT = ModuleRegistry("ext")
        EXT.struct_type(
            "MyPoint",
            [
                ("x", B.w_i32),
                ("y", B.w_i32),
            ],
        )
        self.vm.make_module(EXT)
        src = """
        from ext import MyPoint

        def foo(x: i32, y: i32) -> i32:
            p = MyPoint(x, y)
            return p.x + p.y
        """
        mod = self.compile(src)
        assert mod.foo(3, 4) == 7
        assert mod.foo(10, 20) == 30

    def test_pass_and_return(self):
        src = """
        @struct
        class Point:
            x: i32
            y: i32

        def move(p: Point, delta: i32) -> Point:
            return Point(p.x + delta, p.y + delta)

        def foo(x: i32, y: i32) -> Point:
            p = Point(x, y)
            return move(p, 3)
        """
        mod = self.compile(src)
        assert mod.foo(1, 2) == (4, 5)

    def test_cannot_mutate(self):
        src = """
        @struct
        class Point:
            x: i32
            y: i32

        def mutate(p: Point) -> None:
            p.x = 0

        def foo() -> None:
            p = Point(1, 2)
            mutate(p)
        """
        errors = expect_errors(
            "type `test::Point` does not support assignment to attribute 'x'",
            ("this is `test::Point`", "p"),
            ("`p` defined here", "p: Point"),
        )
        self.compile_raises(src, "foo", errors)

    def test_nested_struct(self):
        src = """
        @struct
        class Point:
            x: i32
            y: i32

        @struct
        class Rect:
            a: Point
            b: Point

        def make_rect(x0: i32, y0: i32, x1: i32, y1: i32) -> Rect:
            return Rect(Point(x0, y0), Point(x1, y1))

        def foo() -> Rect:
            r = make_rect(1, 2, 3, 4)
            return r
        """
        mod = self.compile(src)
        assert mod.foo() == ((1, 2), (3, 4))

    def test_method(self):
        src = """
        from math import sqrt

        @struct
        class Point:
            x: f64
            y: f64

            def hypot(self) -> f64:
                return sqrt(self.x * self.x + self.y * self.y)

        def foo(x: f64, y: f64) -> f64:
            p = Point(x, y)
            return p.hypot()

        def wrong_args(x: f64) -> f64:
            p = Point(x, x)
            return p.hypot(1, 2, 3)

        def wrong_meth(x: f64) -> f64:
            p = Point(x, x)
            return p.dont_exist()

        """
        mod = self.compile(src, error_mode="lazy")
        assert mod.foo(5.0, 12.0) == 13.0

        msg = "this function takes 1 argument but 4 arguments were supplied"
        with SPyError.raises("W_TypeError", match=msg):
            mod.wrong_args(10.0)

        msg = "method `test::Point::dont_exist` does not exist"
        with SPyError.raises("W_TypeError", match=msg):
            mod.wrong_meth(10.0)

    def test_default_args_method(self):
        src = """
        @struct
        class Point:
            x: i32
            y: i32

            def move(self, dx: i32 = 0, dy: i32 = 0) -> Point:
                return Point(self.x + dx, self.y + dy)

        def move00(x: i32, y: i32) -> Point:
            p = Point(x, y)
            return p.move()

        def movex0(x: i32, y: i32) -> Point:
            p = Point(x, y)
            return p.move(1)

        def movexy(x: i32, y: i32) -> Point:
            p = Point(x, y)
            return p.move(1, 1)
        """
        mod = self.compile(src)
        assert mod.move00(3, 7) == (3, 7)
        assert mod.movex0(3, 7) == (4, 7)
        assert mod.movexy(3, 7) == (4, 8)

    def test_default_eq(self):
        src = """
        @struct
        class Point:
            x: i32
            y: i32

        def foo(x0: i32, y0: i32, x1: i32, y1: i32) -> bool:
            p0 = Point(x0, y0)
            p1 = Point(x1, y1)
            return p0 == p1
        """
        mod = self.compile(src)
        assert mod.foo(1, 2, 3, 4) == False
        assert mod.foo(1, 2, 1, 2) == True

    def test_default_eq_nested(self):
        src = """
        @struct
        class Point:
            x: i32
            y: i32

        @struct
        class Rect:
            top_left: Point
            bottom_right: Point

        def foo(x0: i32, y0: i32, x1: i32, y1: i32,
                x2: i32, y2: i32, x3: i32, y3: i32) -> bool:
            r0 = Rect(Point(x0, y0), Point(x1, y1))
            r1 = Rect(Point(x2, y2), Point(x3, y3))
            return r0 == r1
        """
        mod = self.compile(src)
        assert mod.foo(0, 0, 1, 1, 0, 0, 1, 1) == True
        assert mod.foo(0, 0, 1, 1, 0, 0, 1, 2) == False

    def test_custom_new(self):
        src = """
        @struct
        class Point:
            x: i32
            y: i32

            def __new__() -> Point:
                return Point.__make__(0, 0)

        def foo() -> Point:
            return Point()
        """
        mod = self.compile(src)
        assert mod.foo() == (0, 0)

    def test_bool_ops_in_modframe_and_classframe(self):
        src = """
            x = True and False
            y = True or False

            @struct
            class Point:
                if True and False:
                    a: i32
                if True or False:
                    b: i32

            def read_x() -> bool:
                return x

            def read_y() -> bool:
                return y

            def read_b(value: i32) -> i32:
                return Point(value).b
            """
        mod = self.compile(src)

        assert mod.read_x() is False
        assert mod.read_y() is True
        assert mod.read_b(7) == 7

        w_Point = mod.w_mod.getattr("Point")
        field_names = {w_field.name for w_field in w_Point.iterfields_w()}
        assert field_names == {"b"}

    def test_custom_eq(self):
        src = """
        @struct
        class Point:
            x: i32
            y: i32

            def __eq__(self, other: Point) -> bool:
                return self.x + self.y == other.x + other.y

        def foo(x0: i32, y0: i32, x1: i32, y1: i32) -> bool:
            p0 = Point(x0, y0)
            p1 = Point(x1, y1)
            return p0 == p1
        """
        mod = self.compile(src)
        assert mod.foo(1, 2, 3, 4) == False
        assert mod.foo(1, 2, 3, 0) == True

    @only_interp
    def test_dir(self):
        src = """
        from __spy__ import interp_list

        @struct
        class Point:
            x: i32
            y: i32

        def dir_type() -> interp_list[str]:
            return dir(Point)

        def dir_inst() -> interp_list[str]:
            p = Point(1, 2)
            return dir(p)
        """
        mod = self.compile(src)
        dt = mod.dir_type()
        assert "__str__" in dt
        assert "__make__" in dt
        assert "x" in dt
        assert "y" in dt

        di = mod.dir_inst()
        assert "__str__" in di
        assert "__make__" in di
        assert "x" in di
        assert "y" in di

    def test_reserved_bool_locals_not_exposed(self):
        src = """
        @struct
        class Foo:
            pass
        """
        mod = self.compile(src)
        w_Foo = mod.w_mod.getattr("Foo")
        reserved = {"@if", "@and", "@or", "@while", "@assert"}

        field_names = {w_field.name for w_field in w_Foo.iterfields_w()}
        assert field_names == set()
        assert reserved.isdisjoint(w_Foo.dict_w)

    def test_operator(self):
        mod = self.compile("""
        @struct
        class MyInt:
            __ll__: i32

            def __getitem__(m: MyInt, i: i32) -> i32:
                return m.__ll__ + i*2

        def foo(x: i32, y: i32) -> i32:
            m = MyInt(x)
            return m[y]
        """)
        assert mod.foo(30, 6) == 42

    def test_if_inside_classdef(self):
        src = """
        @blue
        def make_Foo(DOUBLE):
            @struct
            class Foo:
                __ll__: i32

                if DOUBLE:
                    def get(self) -> i32:
                        return self.__ll__ * 2
                else:
                    def get(self) -> i32:
                        return self.__ll__

            return Foo

        def test1(x: i32) -> i32:
            a = make_Foo(True)(x)
            return a.get()

        def test2(x: i32) -> i32:
            b = make_Foo(False)(x)
            return b.get()
        """
        mod = self.compile(src)
        assert mod.test1(10) == 20
        assert mod.test2(10) == 10

    def test_staticmethod(self):
        src = """
        from operator import OpSpec

        @struct
        class MyInt:
            __ll__: i32

            @staticmethod
            def one() -> MyInt:
                return MyInt.__make__(1)

            @staticmethod
            def from_pair(x: i32, y: i32) -> MyInt:
                return MyInt.__make__(x + y)

            @staticmethod
            @blue.metafunc
            def from_many(*args_m):
                if len(args_m) == 3:
                    def from3(x: i32, y: i32, z: i32) -> MyInt:
                        return MyInt.__make__(x + y + z)
                    return OpSpec(from3)
                raise TypeError('invalid number of args')

        def one() -> i32:
            m = MyInt.one()
            return m.__ll__

        def staticmethod_get_from_class() -> i32:
            # this does first getattr and then call
            meth = MyInt.one
            return meth().__ll__

        def staticmethod_get_from_instance() -> i32:
            # this does first getattr and then call
            m = MyInt.one()
            meth = m.one
            return meth().__ll__

        def from_pair(x: i32, y: i32) -> i32:
            m = MyInt.from_pair(x, y)
            return m.__ll__

        def from_triple(x: i32, y: i32, z: i32) -> i32:
            m = MyInt.from_many(x, y, z)
            return m.__ll__

        def from_quadruple(x: i32, y: i32, z: i32, w: i32) -> i32:
            # this raises TypeError
            MyInt.from_many(x, y, z, w)
            return 9999 # never reached

        """
        mod = self.compile(src, error_mode="lazy")
        assert mod.one() == 1
        assert mod.staticmethod_get_from_class() == 1
        assert mod.staticmethod_get_from_instance() == 1
        assert mod.from_pair(4, 5) == 9
        assert mod.from_triple(4, 5, 6) == 15
        with SPyError.raises("W_TypeError", match="invalid number of args"):
            mod.from_quadruple(4, 5, 6, 7)

    def test_MetaArg_are_keyed_by_index(self):
        # `sub` is reached in two ways, with the same colors and types but at
        # different positions in the operator's arguments:
        #   - sub(a, b)         -> CALL(sub, a, b),          a is 1, b is 2
        #   - a.sub_method(b)   -> CALL_METHOD(a, "...", b), a is 0, b is 2
        # The blue cache must not reuse the OpSpec of the first call for the
        # second one.
        src = """
        from operator import OpSpec

        @blue.metafunc
        def sub(m_a, m_b):
            def impl(a: P, b: P) -> i32:
                return a.__ll__ - b.__ll__
            return OpSpec(impl, [m_a, m_b])

        @struct
        class P:
            __ll__: i32
            sub_method = sub

        def via_call(x: i32, y: i32) -> i32:
            a = P.__make__(x)
            b = P.__make__(y)
            return sub(a, b)

        def via_method(x: i32, y: i32) -> i32:
            a = P.__make__(x)
            b = P.__make__(y)
            return a.sub_method(b)
        """
        mod = self.compile(src)
        assert mod.via_call(10, 3) == 7
        assert mod.via_method(10, 3) == 7

    def test_property(self):
        src = """
        @struct
        class Point:
            x: i32
            y: i32

            @property
            def xy(self) -> i32:
                return self.x + self.y

        def foo(x: i32, y: i32) -> i32:
            p = Point(x, y)
            return p.xy
        """
        mod = self.compile(src)
        assert mod.foo(3, 4) == 7

    def test_field_default_value_rejected_inside_body(self):
        src = """
        @struct
        class Foo:
            if True:
                x: i32 = 0
        """
        errors = expect_errors("default values in fields not supported yet")
        self.compile_raises(src, "", errors, error_reporting="eager")

    def test_for_statement_rejected_inside_class_body(self):
        src = """
        @struct
        class Foo:
            if True:
                for i in [1,2,3]:
                    pass
        """
        errors = expect_errors("`For` not supported inside a classdef")
        self.compile_raises(src, "", errors, error_reporting="eager")

    def test_fwdecl_is_ignored_by_C_backend(self):
        src = """
        @blue
        def make_point_maybe(make_it: bool):
            if not make_it:
                return

            @struct
            class Point:
                x: i32
                y: i32

        def foo() -> i32:
            make_point_maybe(False)
            return 42
        """
        # make_point_maybe::Point is declared unconditionally just by entering
        # make_point_maybe(), even if it's never used. The point of the test is to
        # ensure that the C backend knows how to deal with it and doesn't crash.
        mod = self.compile(src)
        assert mod.foo() == 42
        w_Point = self.vm.lookup_global(FQN("test::make_point_maybe::Point"))
        assert isinstance(w_Point, W_Type)
        assert not w_Point.is_defined()  # it's a fwdecl

    def test_struct_fields_dont_leak(self):
        # See https://github.com/spylang/spy/issues/231
        src = """
        @struct
        class Point:
            x: int
            y: int

            def __new__(x: int, y: int) -> Point:
                return Point.__make__(x*2, y*2)

        def foo() -> Point:
            return Point(1, 2)
        """
        mod = self.compile(src)
        assert mod.foo() == (2, 4)

    def test_struct_fields_require_self(self):
        # See https://github.com/spylang/spy/issues/231
        src = """
        @struct
        class Point:
            x: i32
            y: i32

            def foo(self: Point) -> None:
                return x


        def main() -> None:
            p = Point(1, 2)
            p.foo()
        """
        errors = expect_errors(
            "name `x` is not defined",
            ("not found in this scope", "x"),
        )
        self.compile_raises(src, "main", errors)

    def test_extra_fields(self):
        src = """
        @blue
        def make_Point():
            fields = {
                "x": i32,
                "y": i32,
            }

            @struct
            class Point:
                __extra_fields__ = fields

            return Point

        Point = make_Point()

        def foo() -> Point:
            return Point(1, 2)
        """
        mod = self.compile(src)
        assert mod.foo() == (1, 2)

    def test_extra_fields_wrong_type(self):
        src = """
        @blue
        def make_Point():
            @struct
            class Point:
                __extra_fields__ = 42

            return Point

        Point = make_Point()
        """
        errors = expect_errors(
            "mismatched types",
            ("expected `__spy__::interp_dict[str, type]`, got `i32`", "42"),
        )
        self.compile_raises(src, "", errors, error_reporting="eager")

    def test_single_field_struct(self):
        src = """
        @struct
        class Point:
            x: i32

        def func() -> Point:
            p: Point = Point(42)
            return p
        """
        mod = self.compile(src)
        p = mod.func()
        assert p.x == 42

    def test_repr_fallback_uses_human_name(self):
        src = """
        @blue.generic
        def MyType(T):
            @struct
            class _impl:
                x: T
            return _impl

        def foo(x: i32) -> str:
            return repr(MyType[i32](x))
        """
        mod = self.compile(src)
        res = mod.foo(2)
        assert res.startswith("<spy `test::MyType[i32]` object")

    @only_interp
    def test_dunder_fields(self):
        src = """
        @struct
        class Point:
            x: i32
            y: str

        def get_dunder_field(name: str) -> tuple[str, str, i32]:
            f = Point.__fields__[name]
            return f.name, str(f.T), f.offset

        def get_dunder_field_repr(name: str) -> str:
            f = Point.__fields__[name]
            return repr(f)
        """
        mod = self.compile(src)
        t = mod.get_dunder_field("y")
        assert t == ("y", "<spy type 'str'>", 8)
        assert mod.get_dunder_field_repr("y") == "<spy struct field y: `str` (+8)>"

    def test_unroll_dunder_fields(self):
        src = """
        @struct
        class Point:
            x: i32
            y: str

        def names() -> str:
            res = ""
            for name in unroll(Point.__fields__):
                res = res + name + ";"
            return res
        """
        mod = self.compile(src)
        assert mod.names() == "x;y;"
