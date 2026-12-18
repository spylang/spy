import math
from typing import Any, Callable

import pytest

from spy.errors import SPyError
from spy.tests.support import CompilerTest, expect_errors, only_interp


class TestSIMD(CompilerTest):
    def test_sizes(self):
        src = """
        from _simd import SIMD

        def get_last[N](x: i32) -> i32:
            v = SIMD[i32, N].splat(x)
            return v[N - 1]

        s1 = get_last[1]
        s2 = get_last[2]
        s4 = get_last[4]
        s8 = get_last[8]
        """
        mod = self.compile(src)
        assert mod.s1(1) == 1
        assert mod.s2(2) == 2
        assert mod.s4(3) == 3
        assert mod.s8(7) == 7

    @only_interp
    def test_invalid_params(self):
        src = """
        from _simd import SIMD

        @struct
        class Point:
            x: i32
            y: i32

        def length_not_power_of_two() -> None:
            v = SIMD[f32, 3]

        def length_zero() -> None:
            v = SIMD[f32, 0]

        def length_negative() -> None:
            v = SIMD[f32, -2]

        def dtype_bool() -> None:
            v = SIMD[bool, 4]

        def dtype_str() -> None:
            v = SIMD[str, 4]

        def dtype_struct() -> None:
            v = SIMD[Point, 4]
        """

        def check_error(funcname: str, msg: str) -> None:
            self.compile_raises(src, funcname, expect_errors(msg))

        check_error(
            "length_not_power_of_two", "SIMD length must be a power of two, got 3"
        )
        check_error("length_zero", "SIMD length must be a positive power of two, got 0")
        check_error(
            "length_negative", "SIMD length must be a positive power of two, got -2"
        )
        check_error(
            "dtype_bool", "SIMD element type must be a numeric primitive, got `bool`"
        )
        check_error(
            "dtype_str", "SIMD element type must be a numeric primitive, got `str`"
        )
        check_error(
            "dtype_struct",
            "SIMD element type must be a numeric primitive, got `test::Point`",
        )

    def test_constructors(self):
        src = """
        from __spy__ import COLOR
        from _simd import SIMD

        VEC = SIMD[i32, 4]

        def lanes(v: VEC) -> tuple[i32, i32, i32, i32]:
            return v[0], v[1], v[2], v[3]

        def zeros() -> tuple[i32, i32, i32, i32]:
            v = VEC.zeros()
            assert COLOR(v) == "blue"
            return lanes(v)

        def splat(x: i32) -> tuple[i32, i32, i32, i32]:
            return lanes(VEC.splat(x))

        def splat_literal() -> tuple[i32, i32, i32, i32]:
            v = VEC.splat(42)
            assert COLOR(v) == "blue"
            return lanes(v)

        def explicit(a: i32, b: i32, c: i32, d: i32) -> tuple[i32, i32, i32, i32]:
            return lanes(VEC(a, b, c, d))

        def convert(a: i32, b: i32, c: i32, d: i32) -> tuple[i32, i32, i32, i32]:
            v: VEC = [a, b, c, d]
            return lanes(v)

        def convert_blue_tuple() -> tuple[i32, i32, i32, i32]:
            tup = (1, 2, 3, 4)
            assert COLOR(tup) == "blue"
            v: VEC = tup
            assert COLOR(v) == "blue"
            return lanes(v)

        def splat_is_explicit(x: i32) -> bool:
            v = VEC.splat(x)
            w = VEC(x, x, x, x)
            return lanes(v) == lanes(w)
        """
        mod = self.compile(src)
        assert mod.zeros() == (0, 0, 0, 0)
        assert mod.splat(42) == (42, 42, 42, 42)
        assert mod.splat_literal() == (42, 42, 42, 42)
        assert mod.explicit(1, 2, 3, 4) == (1, 2, 3, 4)
        assert mod.convert(5, 6, 7, 8) == (5, 6, 7, 8)
        assert mod.convert_blue_tuple() == (1, 2, 3, 4)
        assert mod.splat_is_explicit(9)

    def test_constructors_all_dtypes(self):
        src = """
        from _simd import SIMD

        def func[T](x: T) -> tuple[T, T, T, T]:
            z = SIMD[T, 4].zeros()
            s = SIMD[T, 4].splat(x)
            v = SIMD[T, 4](z[0], s[1], x, z[3])
            return v[0], v[1], v[2], v[3]

        f_i8 = func[i8]
        f_u8 = func[u8]
        f_i32 = func[i32]
        f_u32 = func[u32]
        f_i64 = func[i64]
        f_u64 = func[u64]
        f_f32 = func[f32]
        f_f64 = func[f64]
        """
        mod = self.compile(src)
        assert mod.f_i8(-5) == (0, -5, -5, 0)
        assert mod.f_u8(200) == (0, 200, 200, 0)
        assert mod.f_i32(-42) == (0, -42, -42, 0)
        assert mod.f_u32(42) == (0, 42, 42, 0)
        assert mod.f_i64(-42) == (0, -42, -42, 0)
        assert mod.f_u64(42) == (0, 42, 42, 0)
        assert mod.f_f32(1.5) == (0.0, 1.5, 1.5, 0.0)
        assert mod.f_f64(2.25) == (0.0, 2.25, 2.25, 0.0)

    def test_no_default_constructor(self):
        src = """
        from _simd import SIMD

        VEC = SIMD[i32, 4]

        def bad() -> None:
            v = VEC()
        """
        errors = expect_errors(
            "SIMD requires explicit initialization",
            (
                "use `SIMD[i32, 4].zeros()`, `SIMD[i32, 4].splat(x)` or pass 4 values",
                "VEC",
            ),
        )
        self.compile_raises(src, "bad", errors)

    def test_wrong_number_of_args(self):
        src = """
        from _simd import SIMD

        def bad() -> None:
            v = SIMD[i32, 4](1, 2)
        """
        errors = expect_errors(
            "`SIMD[i32, 4]` expects 4 values, got 2",
            ("this is `SIMD[i32, 4]`", "SIMD[i32, 4]"),
        )
        self.compile_raises(src, "bad", errors)

    def test_convert_from_list_and_tuple(self):
        # items are implicitly converted to the dtype: here i32 -> f64
        src = """
        from _simd import SIMD

        VEC = SIMD[f64, 2]

        def list_literal() -> tuple[f64, f64]:
            v: VEC = [1, 2]
            return v[0], v[1]

        def tuple_literal() -> tuple[f64, f64]:
            v: VEC = (1, 2)
            return v[0], v[1]

        def list_runtime(a: i32, b: i32) -> tuple[f64, f64]:
            v: VEC = [a, b]
            return v[0], v[1]

        def tuple_runtime(a: i32, b: f64) -> tuple[f64, f64]:
            v: VEC = (a, b)
            return v[0], v[1]
        """
        mod = self.compile(src)
        assert mod.list_literal() == (1.0, 2.0)
        assert mod.tuple_literal() == (1.0, 2.0)
        assert mod.list_runtime(1, 2) == (1.0, 2.0)
        assert mod.tuple_runtime(1, 2.5) == (1.0, 2.5)

    def test_convert_from_tuple_wrong_length(self):
        # the length of a tuple is part of its type: this is a compile-time error
        src = """
        from _simd import SIMD

        def bad() -> None:
            v: SIMD[f64, 2] = (1, 2, 3)
        """
        errors = expect_errors(
            "`SIMD[f64, 2]` expects 2 values, got 3",
            ("this is `tuple[i32, i32, i32]`", "(1, 2, 3)"),
        )
        self.compile_raises(src, "bad", errors)

    def test_convert_from_wrong_length(self):
        # the length of a list is known only at runtime
        src = """
        from _simd import SIMD

        def bad(n: i32) -> i32:
            lst = [1, 2, 3]
            v: SIMD[i32, 4] = lst
            return v[0]
        """
        mod = self.compile(src)
        with SPyError.raises("W_ValueError", match="expected 4 elements"):
            mod.bad(0)

    def test_runtime_index(self):
        src = """
        from _simd import SIMD

        def get_lane(idx: i32) -> f64:
            v = SIMD[f64, 4](10.0, 20.0, 30.0, 40.0)
            return v[idx]

        def sum_lanes(a: i32, b: i32, c: i32, d: i32) -> i32:
            v = SIMD[i32, 4](a, b, c, d)
            s: i32 = 0
            for i in range(4):
                s = s + v[i]
            return s
        """
        mod = self.compile(src)
        assert [mod.get_lane(i) for i in range(4)] == [10.0, 20.0, 30.0, 40.0]
        assert mod.sum_lanes(1, 2, 3, 4) == 10
        assert mod.sum_lanes(10, 20, 30, 40) == 100

    @only_interp
    def test_index_out_of_bounds(self):
        src = """
        from _simd import SIMD

        def bad(i: i32) -> f32:
            v = SIMD[f32, 4].splat(1.0)
            return v[i]
        """
        mod = self.compile(src)
        with SPyError.raises("W_PanicError", match="SIMD index out of bounds"):
            mod.bad(4)
        with SPyError.raises("W_PanicError", match="SIMD index out of bounds"):
            mod.bad(-1)

    def test_store_load(self):
        src = """
        from unsafe import gc_alloc, gc_ptr
        from _simd import SIMD

        VEC = SIMD[i32, 2]

        def roundtrip(a: i32, b: i32) -> tuple[i32, i32]:
            p: gc_ptr[VEC] = gc_alloc[VEC](1)
            p[0] = VEC(a, b)
            v = p[0]
            return v[0], v[1]

        def overwrite() -> tuple[i32, i32]:
            p: gc_ptr[VEC] = gc_alloc[VEC](1)
            p[0] = VEC(1, 2)
            p[0] = VEC(3, 4)
            v = p[0]
            return v[0], v[1]

        def multiple() -> i32:
            p: gc_ptr[VEC] = gc_alloc[VEC](3)
            p[0] = VEC(1, 2)
            p[1] = VEC(3, 4)
            p[2] = VEC(5, 6)
            s: i32 = 0
            for i in range(3):
                v = p[i]
                s = s + v[0] + v[1]
            return s
        """
        mod = self.compile(src)
        assert mod.roundtrip(7, 8) == (7, 8)
        assert mod.overwrite() == (3, 4)
        assert mod.multiple() == 21

    def test_store_load_all_dtypes(self):
        src = """
        from unsafe import gc_alloc, gc_ptr
        from _simd import SIMD

        def func[T](x: T) -> tuple[T, T]:
            p: gc_ptr[SIMD[T, 2]] = gc_alloc[SIMD[T, 2]](1)
            p[0] = SIMD[T, 2].splat(x)
            v = p[0]
            return v[0], v[1]

        rt_i8 = func[i8]
        rt_u8 = func[u8]
        rt_i32 = func[i32]
        rt_u32 = func[u32]
        rt_i64 = func[i64]
        rt_u64 = func[u64]
        rt_f32 = func[f32]
        rt_f64 = func[f64]
        """
        mod = self.compile(src)
        assert mod.rt_i8(-5) == (-5, -5)
        assert mod.rt_u8(200) == (200, 200)
        assert mod.rt_i32(-42) == (-42, -42)
        assert mod.rt_u32(42) == (42, 42)
        assert mod.rt_i64(-42) == (-42, -42)
        assert mod.rt_u64(42) == (42, 42)
        assert mod.rt_f32(1.5) == (1.5, 1.5)
        assert mod.rt_f64(2.25) == (2.25, 2.25)

    def test_pass_and_return_by_value(self):
        src = """
        from _simd import SIMD

        VEC = SIMD[f32, 4]

        def identity(v: VEC) -> VEC:
            return v

        def entry() -> tuple[f32, f32, f32, f32]:
            v = VEC(1.0, 2.0, 3.0, 4.0)
            w = identity(v)
            return w[0], w[1], w[2], w[3]
        """
        mod = self.compile(src)
        assert mod.entry() == (1.0, 2.0, 3.0, 4.0)

    def test_iota(self):
        src = """
        from __spy__ import COLOR
        from _simd import SIMD

        def lanes[T](v: SIMD[T, 4]) -> tuple[T, T, T, T]:
            return v[0], v[1], v[2], v[3]

        def default[T]() -> tuple[T, T, T, T]:
            v = SIMD[T, 4].iota()
            assert COLOR(v) == "blue"
            return lanes[T](v)

        def start[T](start: T) -> tuple[T, T, T, T]:
            return lanes[T](SIMD[T, 4].iota(start))

        def start_step[T](start: T, step: T) -> tuple[T, T, T, T]:
            return lanes[T](SIMD[T, 4].iota(start, step))

        def blue_literals() -> tuple[i32, i32, i32, i32]:
            v = SIMD[i32, 4].iota(10, 2)
            assert COLOR(v) == "blue"
            return lanes[i32](v)

        def last[T, N]() -> T:
            return SIMD[T, N].iota()[N - 1]

        def last_start_step[T, N](start: T, step: T) -> T:
            return SIMD[T, N].iota(start, step)[N - 1]

        default_i32 = default[i32]
        default_u32 = default[u32]
        default_f64 = default[f64]

        start_i32 = start[i32]
        start_u32 = start[u32]
        start_f64 = start[f64]

        start_step_i32 = start_step[i32]
        start_step_u32 = start_step[u32]
        start_step_f64 = start_step[f64]

        last_1 = last[i32, 1]
        last_2 = last[i32, 2]
        last_8 = last[i32, 8]
        last_16 = last[i32, 16]
        last_ss_1 = last_start_step[i32, 1]
        last_ss_8 = last_start_step[i32, 8]
        """
        mod = self.compile(src)

        assert mod.default_i32() == (0, 1, 2, 3)
        assert mod.default_u32() == (0, 1, 2, 3)
        assert mod.default_f64() == (0.0, 1.0, 2.0, 3.0)

        assert mod.start_i32(10) == (10, 11, 12, 13)
        assert mod.start_i32(-2) == (-2, -1, 0, 1)
        assert mod.start_u32(10) == (10, 11, 12, 13)
        assert mod.start_f64(0.5) == (0.5, 1.5, 2.5, 3.5)

        assert mod.start_step_i32(10, 2) == (10, 12, 14, 16)
        assert mod.start_step_i32(0, -1) == (0, -1, -2, -3)
        assert mod.start_step_i32(5, 0) == (5, 5, 5, 5)
        assert mod.start_step_u32(10, 3) == (10, 13, 16, 19)
        assert mod.start_step_f64(0.5, -0.25) == (0.5, 0.25, 0.0, -0.25)

        assert mod.blue_literals() == (10, 12, 14, 16)

        assert mod.last_1() == 0
        assert mod.last_2() == 1
        assert mod.last_8() == 7
        assert mod.last_16() == 15
        assert mod.last_ss_1(100, 3) == 100
        assert mod.last_ss_8(100, 3) == 121

        i32_min, i32_max = -(2**31), 2**31 - 1
        u32_max = 2**32 - 1
        # only the lanes have to fit in the dtype, not `step * i`
        assert mod.start_step_i32(i32_min, 2**30) == tuple(
            i32_min + i * 2**30 for i in range(4)
        )
        assert mod.last_ss_1(7, i32_max) == 7
        assert mod.start_step_i32(i32_min, 1) == tuple(i32_min + i for i in range(4))
        assert mod.start_step_i32(i32_max - 3, 1) == tuple(
            i32_max - 3 + i for i in range(4)
        )
        assert mod.start_step_u32(u32_max - 3, 1) == tuple(
            u32_max - 3 + i for i in range(4)
        )

        # red arguments: overflow raises at runtime instead of wrapping
        with SPyError.raises("W_PanicError", match="overflows `i32`"):
            mod.start_step_i32(i32_max - 1, 1)
        with SPyError.raises("W_PanicError", match="overflows `i32`"):
            mod.start_step_i32(i32_min, -1)
        with SPyError.raises("W_PanicError", match="overflows `u32`"):
            mod.start_step_u32(u32_max - 2, 1)

    @only_interp
    def test_iota_overflow(self):
        # when start and step are blue, we know all the lanes at compile time
        src = """
        from _simd import SIMD

        def default_u8() -> None:
            v = SIMD[u8, 1024].iota()

        def default_i8() -> None:
            v = SIMD[i8, 256].iota()

        def start_u8() -> None:
            v = SIMD[u8, 4].iota(254)

        def start_i8() -> None:
            v = SIMD[i8, 256].iota(-129)

        def negative_step_u8() -> None:
            v = SIMD[u8, 4].iota(2, -1)

        def big_step_i32() -> None:
            v = SIMD[i32, 4].iota(0, 1_000_000_000)
        """

        def check_error(funcname: str, msg: str, t: str) -> None:
            errors = expect_errors(msg, (f"this is `{t}`", t))
            self.compile_raises(src, funcname, errors)

        check_error(
            "default_u8",
            "`SIMD[u8, 1024].iota` overflows `u8`: lane 256 would be 256",
            "SIMD[u8, 1024]",
        )
        check_error(
            "default_i8",
            "`SIMD[i8, 256].iota` overflows `i8`: lane 128 would be 128",
            "SIMD[i8, 256]",
        )
        check_error(
            "start_u8",
            "`SIMD[u8, 4].iota` overflows `u8`: lane 2 would be 256",
            "SIMD[u8, 4]",
        )
        check_error(
            "start_i8",
            "`SIMD[i8, 256].iota` overflows `i8`: lane 0 would be -129",
            "SIMD[i8, 256]",
        )
        check_error(
            "negative_step_u8",
            "`SIMD[u8, 4].iota` overflows `u8`: lane 3 would be -1",
            "SIMD[u8, 4]",
        )
        check_error(
            "big_step_i32",
            "`SIMD[i32, 4].iota` overflows `i32`: lane 3 would be 3000000000",
            "SIMD[i32, 4]",
        )

    def test_arithmetic_all_dtypes(self):
        src = """
        from _simd import SIMD

        def func[T](x: T, y: T) -> tuple[T, T, T]:
            a = SIMD[T, 2](x, y)
            b = SIMD[T, 2](y, x)
            s = a + b
            d = a - b
            m = a * b
            return s[1], d[0], m[0]

        f_i8 = func[i8]
        f_u8 = func[u8]
        f_i32 = func[i32]
        f_u32 = func[u32]
        f_i64 = func[i64]
        f_u64 = func[u64]
        f_f32 = func[f32]
        f_f64 = func[f64]
        """
        mod = self.compile(src)
        assert mod.f_i8(7, 3) == (10, 4, 21)
        assert mod.f_u8(7, 3) == (10, 4, 21)
        assert mod.f_i32(7, 3) == (10, 4, 21)
        assert mod.f_u32(7, 3) == (10, 4, 21)
        assert mod.f_i64(7, 3) == (10, 4, 21)
        assert mod.f_u64(7, 3) == (10, 4, 21)
        assert mod.f_f32(1.5, 0.5) == (2.0, 1.0, 0.75)
        assert mod.f_f64(1.5, 0.5) == (2.0, 1.0, 0.75)

    def test_integer_wraparound(self):
        src = """
        from _simd import SIMD

        def func[T](x: T, y: T) -> tuple[T, T, T]:
            a = SIMD[T, 2].splat(x)
            b = SIMD[T, 2].splat(y)
            return (a + b)[0], (a - b)[0], (a * b)[0]

        f_i8 = func[i8]
        f_u8 = func[u8]
        f_i32 = func[i32]
        f_u32 = func[u32]
        """
        mod = self.compile(src)
        assert mod.f_i8(100, 100) == (-56, 0, 16)
        assert mod.f_u8(100, 200) == (44, 156, 32)
        assert mod.f_i32(2147483647, 2) == (-2147483647, 2147483645, -2)
        assert mod.f_u32(0, 1) == (1, 4294967295, 0)

    def test_float_division(self):
        src = """
        from _simd import SIMD

        def func[T](x: T, y: T) -> tuple[T, T]:
            q = SIMD[T, 2](x, y) / SIMD[T, 2](y, x)
            return q[0], q[1]

        f_f32 = func[f32]
        f_f64 = func[f64]
        """
        mod = self.compile(src)
        assert mod.f_f32(6.0, 3.0) == (2.0, 0.5)
        assert mod.f_f64(6.0, 3.0) == (2.0, 0.5)

    def test_f32_arithmetic_is_32bit(self):
        # 2**24 + 1 is not representable in f32 (but it is in f64)
        src = """
        from _simd import SIMD

        def func(x: f32, y: f32) -> tuple[f32, f32, f32]:
            a = SIMD[f32, 2].splat(x)
            b = SIMD[f32, 2].splat(y)
            return (a + b)[0], (a - b)[0], (a / b)[0]
        """
        mod = self.compile(src)
        assert mod.func(16777216.0, 1.0) == (16777216.0, 16777215.0, 16777216.0)

    def test_f32_division_by_zero(self):
        src = """
        from _simd import SIMD

        def func(x: f32, y: f32) -> tuple[f32, f32]:
            q = SIMD[f32, 2](x, y) / SIMD[f32, 2].zeros()
            return q[0], q[1]
        """
        mod = self.compile(src)
        q0, q1 = mod.func(1.0, -1.0)
        assert q0 == float("inf") and q1 == float("-inf")

    def test_integer_division_rejected(self):
        src = """
        from _simd import SIMD

        def bad() -> None:
            v = SIMD[i32, 4].splat(1)
            w = v / v
        """
        errors = expect_errors("cannot do `SIMD[i32, 4]` / `SIMD[i32, 4]`")
        self.compile_raises(src, "bad", errors)

    def test_comparison(self):
        src = """
        from _simd import SIMD

        def lt[T, M](x: T, y: T) -> tuple[M, M, M, M]:
            a = SIMD[T, 4](x, y, y, x)
            b = SIMD[T, 4](y, y, x, x)
            m = a < b
            return m[0], m[1], m[2], m[3]

        def le[T, M](x: T, y: T) -> tuple[M, M, M, M]:
            a = SIMD[T, 4](x, y, y, x)
            b = SIMD[T, 4](y, y, x, x)
            m = a <= b
            return m[0], m[1], m[2], m[3]

        def gt[T, M](x: T, y: T) -> tuple[M, M, M, M]:
            a = SIMD[T, 4](x, y, y, x)
            b = SIMD[T, 4](y, y, x, x)
            m = a > b
            return m[0], m[1], m[2], m[3]

        def ge[T, M](x: T, y: T) -> tuple[M, M, M, M]:
            a = SIMD[T, 4](x, y, y, x)
            b = SIMD[T, 4](y, y, x, x)
            m = a >= b
            return m[0], m[1], m[2], m[3]

        def eq[T, M](x: T, y: T) -> tuple[M, M, M, M]:
            a = SIMD[T, 4](x, y, y, x)
            b = SIMD[T, 4](y, y, x, x)
            m = a == b
            return m[0], m[1], m[2], m[3]

        def ne[T, M](x: T, y: T) -> tuple[M, M, M, M]:
            a = SIMD[T, 4](x, y, y, x)
            b = SIMD[T, 4](y, y, x, x)
            m = a != b
            return m[0], m[1], m[2], m[3]

        lt_i32 = lt[i32, i32]
        le_i32 = le[i32, i32]
        gt_i32 = gt[i32, i32]
        ge_i32 = ge[i32, i32]
        eq_i32 = eq[i32, i32]
        ne_i32 = ne[i32, i32]

        lt_i8 = lt[i8, i8]
        lt_u8 = lt[u8, i8]
        lt_u32 = lt[u32, i32]
        lt_f32 = lt[f32, i32]
        lt_i64 = lt[i64, i64]
        lt_u64 = lt[u64, i64]
        lt_f64 = lt[f64, i64]
        """
        mod = self.compile(src)
        assert mod.lt_i32(1, 2) == (-1, 0, 0, 0)
        assert mod.le_i32(1, 2) == (-1, -1, 0, -1)
        assert mod.gt_i32(1, 2) == (0, 0, -1, 0)
        assert mod.ge_i32(1, 2) == (0, -1, -1, -1)
        assert mod.eq_i32(1, 2) == (0, -1, 0, -1)
        assert mod.ne_i32(1, 2) == (-1, 0, -1, 0)

        assert mod.lt_i8(-1, 2) == (-1, 0, 0, 0)
        assert mod.lt_u8(200, 250) == (-1, 0, 0, 0)  # unsigned comparison
        assert mod.lt_u32(1, 4000000000) == (-1, 0, 0, 0)
        assert mod.lt_f32(1.5, 2.5) == (-1, 0, 0, 0)
        assert mod.lt_i64(1, 2) == (-1, 0, 0, 0)
        assert mod.lt_u64(1, 2) == (-1, 0, 0, 0)
        assert mod.lt_f64(1.5, 2.5) == (-1, 0, 0, 0)

    def test_select(self):
        src = """
        from _simd import SIMD

        def func[T](x: T, y: T) -> tuple[T, T, T, T]:
            a = SIMD[T, 4].splat(x)
            b = SIMD[T, 4].splat(y)
            m = SIMD[T, 4](x, y, y, x) < SIMD[T, 4](y, y, x, x)
            r = m.select(a, b)
            return r[0], r[1], r[2], r[3]

        # any integer vector of the same lane width can be a mask
        def handmade_mask() -> tuple[f32, f32, f32, f32]:
            m = SIMD[i32, 4](-1, 0, -1, 0)
            r = m.select(SIMD[f32, 4].splat(1.0), SIMD[f32, 4].splat(2.0))
            return r[0], r[1], r[2], r[3]

        f_i8 = func[i8]
        f_u8 = func[u8]
        f_i32 = func[i32]
        f_u32 = func[u32]
        f_i64 = func[i64]
        f_u64 = func[u64]
        f_f32 = func[f32]
        f_f64 = func[f64]
        """
        mod = self.compile(src)
        assert mod.f_i8(1, 2) == (1, 2, 2, 2)
        assert mod.f_u8(1, 2) == (1, 2, 2, 2)
        assert mod.f_i32(1, 2) == (1, 2, 2, 2)
        assert mod.f_u32(1, 2) == (1, 2, 2, 2)
        assert mod.f_i64(1, 2) == (1, 2, 2, 2)
        assert mod.f_u64(1, 2) == (1, 2, 2, 2)
        assert mod.f_f32(1.5, 2.5) == (1.5, 2.5, 2.5, 2.5)
        assert mod.f_f64(1.5, 2.5) == (1.5, 2.5, 2.5, 2.5)
        assert mod.handmade_mask() == (1.0, 2.0, 1.0, 2.0)

    @only_interp
    def test_select_invalid_mask(self):
        src = """
        from _simd import SIMD

        def bad_size() -> None:
            m = SIMD[i32, 2].zeros()
            m.select(SIMD[f32, 4].zeros(), SIMD[f32, 4].zeros())

        def bad_width() -> None:
            m = SIMD[i8, 4].zeros()
            m.select(SIMD[f32, 4].zeros(), SIMD[f32, 4].zeros())

        def bad_float() -> None:
            m = SIMD[f32, 4].zeros()
            m.select(SIMD[f32, 4].zeros(), SIMD[f32, 4].zeros())
        """

        def check_error(funcname: str, mask_t: str) -> None:
            msg = (
                "expected an integer SIMD with length 4 and 4-byte lanes "
                f"(e.g. `SIMD[i32, 4]`), got `{mask_t}`"
            )
            errors = expect_errors("invalid mask for `select`", (msg, "m"))
            self.compile_raises(src, funcname, errors)

        check_error("bad_size", "SIMD[i32, 2]")
        check_error("bad_width", "SIMD[i8, 4]")
        check_error("bad_float", "SIMD[f32, 4]")

    def test_reduce(self):
        src = """
        from _simd import SIMD

        def reduce_all[T, N](start: T, step: T) -> tuple[T, T, T, T]:
            v = SIMD[T, N].iota(start, step)
            return v.reduce_add(), v.reduce_mul(), v.reduce_min(), v.reduce_max()

        rt_i32 = reduce_all[i32, 4]
        rt_u8 = reduce_all[u8, 4]
        rt_f32 = reduce_all[f32, 8]
        """
        mod = self.compile(src)
        # add, mul, min, max. Signed overflow wraps (UB in C if done naively)
        # 1000 * 2000 * 3000 * 4000 = 24_000_000_000_000 -> wraps in i32
        assert mod.rt_i32(1000, 1000) == (10000, -277250048, 1000, 4000)
        # (100, 150, 200, 250): sum and product wrap in u8, and min/max must
        # compare as unsigned (as i8, 250 would be smaller than 100)
        assert mod.rt_u8(100, 50) == (188, 128, 100, 250)
        # (1.0, ..., 8.0)
        assert mod.rt_f32(1.0, 1.0) == (36.0, 40320.0, 1.0, 8.0)

    def test_any_all(self):
        src = """
        from _simd import SIMD

        def any_all[T](start: T, step: T) -> tuple[bool, bool]:
            v = SIMD[T, 4].iota(start, step)
            return v.any(), v.all()

        def any_all_mask() -> tuple[bool, bool]:
            mask = SIMD[i32, 4].iota() < SIMD[i32, 4].splat(2)
            return mask.any(), mask.all()

        def any_all_nan() -> tuple[bool, bool]:
            # lanes are (nan, 0.0): a NaN lane counts as non-zero
            v = SIMD[f64, 2](0.0, 0.0) / SIMD[f64, 2](0.0, 2.0)
            return v.any(), v.all()

        any_all_i32 = any_all[i32]
        any_all_f64 = any_all[f64]
        """
        mod = self.compile(src)
        # iota(0, 0) -> all zeros, iota(0, 1) -> (0, 1, 2, 3), iota(1, 1) -> (1, ..., 4)
        assert mod.any_all_i32(0, 0) == (False, False)
        assert mod.any_all_i32(0, 1) == (True, False)
        assert mod.any_all_i32(1, 1) == (True, True)
        assert mod.any_all_f64(0.0, 0.0) == (False, False)
        assert mod.any_all_f64(0.0, 1.0) == (True, False)
        assert mod.any_all_f64(1.0, 1.0) == (True, True)
        assert mod.any_all_mask() == (True, False)
        assert mod.any_all_nan() == (True, False)

    def test_reinterpret(self):
        src = """
        from _simd import SIMD

        def generic[T_src, T_dst](x: T_src) -> T_dst:
            return SIMD[T_src, 2].splat(x).reinterpret_as(T_dst)[0]

        f32_u32 = generic[f32, u32]
        u32_f32 = generic[u32, f32]
        f64_u64 = generic[f64, u64]
        i8_u8 = generic[i8, u8]
        u8_i8 = generic[u8, i8]
        i32_i32 = generic[i32, i32]
        """
        mod = self.compile(src)
        assert mod.f32_u32(1.0) == 0x3F800000
        assert mod.f32_u32(-0.0) == 0x80000000
        assert mod.u32_f32(0x3F800000) == 1.0
        assert mod.f64_u64(-1.0) == 0xBFF0000000000000
        assert mod.i8_u8(-1) == 255
        assert mod.u8_i8(128) == -128
        assert mod.i32_i32(-5) == -5

    @only_interp
    def test_reduce_reinterpret_rejections(self):
        src = """
        from _simd import SIMD

        @struct
        class Point:
            x: i32
            y: i32

        def reduce_extra_arg() -> i32:
            v = SIMD[i32, 4].zeros()
            return v.reduce_add(1)

        def width_mismatch() -> u8:
            v = SIMD[i32, 4].zeros()
            return v.reinterpret_as(u8)[0]

        def simd_target() -> u32:
            v = SIMD[i32, 4].zeros()
            return v.reinterpret_as(SIMD[u32, 4])[0]

        def non_dtype_target() -> i32:
            v = SIMD[i32, 4].zeros()
            return v.reinterpret_as(Point)[0]
        """
        errors = expect_errors(
            "`SIMD[i32, 4].reduce_add()` takes no arguments, got 1",
            ("this is `SIMD[i32, 4]`", "v"),
        )
        self.compile_raises(src, "reduce_extra_arg", errors)

        errors = expect_errors(
            "cannot reinterpret `SIMD[i32, 4]` as `SIMD[u8, 4]`: "
            "lane byte-width mismatch",
            ("this is `SIMD[i32, 4]`", "v"),
        )
        self.compile_raises(src, "width_mismatch", errors)

        errors = expect_errors(
            "expected a lane dtype, got a SIMD type",
            ("this is `SIMD[u32, 4]`", "SIMD[u32, 4]"),
        )
        self.compile_raises(src, "simd_target", errors)

        errors = expect_errors(
            "SIMD element type must be a numeric primitive, got `test::Point`",
            ("this is `test::Point`", "Point"),
        )
        self.compile_raises(src, "non_dtype_target", errors)

    def test_cast_to(self):
        src = """
        from _simd import SIMD

        def generic[T_src, T_dst](x: T_src) -> T_dst:
            return SIMD[T_src, 2].splat(x).cast_to(T_dst)[0]

        i32_f32 = generic[i32, f32]
        u32_f32 = generic[u32, f32]
        i64_f64 = generic[i64, f64]
        u64_f64 = generic[u64, f64]
        i32_i32 = generic[i32, i32]

        def to_float(x: i32) -> f32:
            v = SIMD[i32, 4].iota(x, 1)
            return v.cast_to(f32)[3]

        def not_the_same() -> tuple[i32, u32]:
            v = SIMD[i32, 2].splat(1)
            return v.cast_to(f32).reinterpret_as(i32)[0], v.reinterpret_as(u32)[0]
        """
        mod = self.compile(src)
        # small values convert exactly
        assert mod.i32_f32(1) == 1.0
        assert mod.i32_f32(-3) == -3.0
        assert mod.u32_f32(42) == 42.0
        assert mod.i64_f64(-5) == -5.0
        assert mod.u64_f64(123456789) == 123456789.0
        # large values: round-to-nearest-even, as for the scalar conversions
        assert mod.i32_f32(16777217) == 16777216.0  # 2**24 + 1 -> 2**24
        assert mod.i32_f32(-16777217) == -16777216.0
        assert mod.u32_f32(4294967295) == 4294967296.0  # 2**32 - 1 -> 2**32
        assert mod.i64_f64(2**53 + 1) == 9007199254740992.0  # -> 2**53
        assert mod.u64_f64(2**64 - 1) == 18446744073709551616.0  # -> 2**64
        # identity: nothing to convert
        assert mod.i32_i32(-5) == -5
        # iota + cast_to, and cast_to vs reinterpret_as on the same input
        assert mod.to_float(10) == 13.0
        assert mod.not_the_same() == (0x3F800000, 1)

    @only_interp
    def test_cast_to_rejections(self):
        src = """
        from _simd import SIMD

        @struct
        class Point:
            x: i32
            y: i32

        def int_to_int() -> u32:
            v = SIMD[i32, 4].zeros()
            return v.cast_to(u32)[0]

        def float_to_int() -> i32:
            v = SIMD[f32, 4].zeros()
            return v.cast_to(i32)[0]

        def width_mismatch() -> f64:
            v = SIMD[i32, 4].zeros()
            return v.cast_to(f64)[0]

        def simd_target() -> f32:
            v = SIMD[i32, 4].zeros()
            return v.cast_to(SIMD[f32, 4])[0]

        def non_dtype_target() -> f32:
            v = SIMD[i32, 4].zeros()
            return v.cast_to(Point)[0]

        def scalar_receiver() -> u32:
            x: i32 = 0
            return x.cast_to(u32)
        """
        errors = expect_errors(
            "cannot cast `SIMD[i32, 4]` to `SIMD[u32, 4]`: same-width int-to-int "
            "conversion keeps the bits, use `reinterpret_as` instead",
            ("this is `SIMD[i32, 4]`", "v"),
        )
        self.compile_raises(src, "int_to_int", errors)

        errors = expect_errors(
            "cannot cast `SIMD[f32, 4]` to `SIMD[i32, 4]`: "
            "float-to-int conversion is not supported yet",
            ("this is `SIMD[f32, 4]`", "v"),
        )
        self.compile_raises(src, "float_to_int", errors)

        errors = expect_errors(
            "cannot cast `SIMD[i32, 4]` to `SIMD[f64, 4]`: lane byte-width mismatch",
            ("this is `SIMD[i32, 4]`", "v"),
        )
        self.compile_raises(src, "width_mismatch", errors)

        errors = expect_errors(
            "expected a lane dtype, got a SIMD type",
            ("this is `SIMD[f32, 4]`", "SIMD[f32, 4]"),
        )
        self.compile_raises(src, "simd_target", errors)

        errors = expect_errors(
            "SIMD element type must be a numeric primitive, got `test::Point`",
            ("this is `test::Point`", "Point"),
        )
        self.compile_raises(src, "non_dtype_target", errors)

        errors = expect_errors(
            "method `i32::cast_to` does not exist",
            ("this is `i32`", "x"),
        )
        self.compile_raises(src, "scalar_receiver", errors)

    # ===== elementwise functions =====

    def test_min_max(self):
        src = """
        from _simd import SIMD, min, max

        def func[T](x: T, y: T) -> tuple[T, T, T, T]:
            a = SIMD[T, 2](x, y)
            b = SIMD[T, 2](y, x)
            lo = min(a, b)
            hi = max(a, b)
            return lo[0], lo[1], hi[0], hi[1]

        f_i8 = func[i8]
        f_u8 = func[u8]
        f_i32 = func[i32]
        f_u32 = func[u32]
        f_i64 = func[i64]
        f_u64 = func[u64]
        f_f32 = func[f32]
        f_f64 = func[f64]

        def unsigned_ordering(x: u32, y: u32) -> tuple[u32, u32]:
            a = SIMD[u32, 2].splat(x)
            b = SIMD[u32, 2].splat(y)
            return min(a, b)[0], max(a, b)[0]

        def check_nan[T](x: T, y: T) -> tuple[T, T, T, T]:
            a = SIMD[T, 2].splat(x)
            b = SIMD[T, 2].splat(y)
            return min(a, b)[0], min(b, a)[0], max(a, b)[0], max(b, a)[0]

        check_nan_f32 = check_nan[f32]
        check_nan_f64 = check_nan[f64]
        """
        mod = self.compile(src)
        for f in (mod.f_i8, mod.f_u8, mod.f_i32, mod.f_u32, mod.f_i64, mod.f_u64):
            assert f(7, 3) == (3, 3, 7, 7)
        assert mod.f_f32(1.5, -0.5) == (-0.5, -0.5, 1.5, 1.5)
        assert mod.f_f64(1.5, -0.5) == (-0.5, -0.5, 1.5, 1.5)

        assert mod.unsigned_ordering(0xFFFFFFFF, 1) == (1, 0xFFFFFFFF)

        # C semantics (fmin/fmax): the non-NaN operand wins, in any order
        nan = float("nan")
        assert mod.check_nan_f32(nan, 1.0) == (1.0, 1.0, 1.0, 1.0)
        assert mod.check_nan_f64(nan, 1.0) == (1.0, 1.0, 1.0, 1.0)

    def test_abs(self):
        src = """
        from _simd import SIMD, abs

        def func[T](x: T) -> T:
            return abs(SIMD[T, 2].splat(x))[1]

        f_i8 = func[i8]
        f_i32 = func[i32]
        f_i64 = func[i64]
        f_f32 = func[f32]
        f_f64 = func[f64]
        """
        mod = self.compile(src)
        assert mod.f_i8(-5) == 5
        assert mod.f_i8(-128) == -128  # wraps, like the arithmetic
        assert mod.f_i32(-2147483648) == -2147483648
        assert mod.f_i64(-7) == 7
        assert mod.f_f32(-1.5) == 1.5
        assert mod.f_f64(-0.0) == 0.0

    def test_sqrt(self):
        src = """
        from _simd import SIMD, sqrt

        def func[T](x: T) -> T:
            return sqrt(SIMD[T, 2].splat(x))[1]

        f_f32 = func[f32]
        f_f64 = func[f64]
        """
        mod = self.compile(src)
        inf = float("inf")
        for f in (mod.f_f32, mod.f_f64):
            assert f(9.0) == 3.0
            assert f(inf) == inf
            assert f(-1.0) != f(-1.0)  # negative gives NaN, no exception
            assert f(float("nan")) != f(float("nan"))
        assert str(mod.f_f64(-0.0)) == "-0.0"

    def test_rounding(self):
        src = """
        from _simd import SIMD, floor, ceil, trunc, round

        def func[T](x: T) -> tuple[T, T, T, T]:
            v = SIMD[T, 2].splat(x)
            return floor(v)[1], ceil(v)[1], trunc(v)[1], round(v)[1]

        f_f32 = func[f32]
        f_f64 = func[f64]
        """
        mod = self.compile(src)
        inf = float("inf")
        for f in (mod.f_f32, mod.f_f64):
            assert f(2.5) == (2.0, 3.0, 2.0, 2.0)  # round: half to even
            assert f(1.5) == (1.0, 2.0, 1.0, 2.0)
            assert f(0.5) == (0.0, 1.0, 0.0, 0.0)
            assert f(-2.5) == (-3.0, -2.0, -2.0, -2.0)
            assert f(inf) == (inf, inf, inf, inf)
            assert f(-inf) == (-inf, -inf, -inf, -inf)
            nan_res = f(float("nan"))
            assert all(r != r for r in nan_res)
            # signed zeros are kept; float(...) to avoid "float32(...)"
            res = [str(float(r)) for r in f(-0.5)]
            assert res == ["-1.0", "-0.0", "-0.0", "-0.0"]

    def test_fma(self):
        src = """
        from _simd import SIMD, fma

        # lanes are independent; `a * b + c` and `a * b - c`
        def lanes[T](a: T, b: T, c: T) -> tuple[T, T]:
            v = fma(SIMD[T, 2].splat(a), SIMD[T, 2].splat(b), SIMD[T, 2](c, -c))
            return v[0], v[1]

        def first[T](a: T, b: T, c: T) -> T:
            return fma(SIMD[T, 2].splat(a), SIMD[T, 2].splat(b), SIMD[T, 2].splat(c))[0]

        lanes_f32 = lanes[f32]
        lanes_f64 = lanes[f64]
        first_f32 = first[f32]
        first_f64 = first[f64]
        """
        mod = self.compile(src)
        inf = float("inf")

        assert mod.lanes_f32(1.5, 2.0, 0.25) == (3.25, 2.75)
        assert mod.lanes_f64(1.5, 2.0, 0.25) == (3.25, 2.75)

        # a * a is not exactly representable: a single rounding keeps the part
        # of the product that a rounded multiplication loses
        assert mod.first_f32(1 + 2.0**-12, 1 + 2.0**-12, -(1 + 2.0**-11)) == 2.0**-24
        assert mod.first_f64(1 + 2.0**-30, 1 + 2.0**-30, -(1 + 2.0**-29)) == 2.0**-60

        # C semantics: invalid operations give NaN and overflow gives inf, no
        # exception (Python's math.fma raises ValueError and OverflowError)
        for f in (mod.first_f32, mod.first_f64):
            assert f(inf, 0.0, 1.0) != f(inf, 0.0, 1.0)
            assert f(inf, 1.0, -inf) != f(inf, 1.0, -inf)
            assert f(inf, 2.0, 1.0) == inf
        assert mod.first_f32(3e38, 2.0, 0.0) == inf
        assert mod.first_f32(-3e38, 2.0, 0.0) == -inf
        # overflow of the product, then overflow of the sum
        assert mod.first_f64(1e308, 10.0, 0.0) == inf
        assert mod.first_f64(-1e308, 10.0, 0.0) == -inf
        assert mod.first_f64(1e308, 1.7, 1.7e308) == inf
        assert mod.first_f64(-1e308, 1.7, -1.7e308) == -inf

    def test_elementwise_in_unrolled_loop(self):
        # the same builtin is registered at each iteration
        src = """
        from _simd import SIMD, fma, min

        def func(x: f64) -> f64:
            v = SIMD[f64, 2].splat(x)
            w = v
            for c in unroll((1.0, 2.0, 3.0)):
                w = min(fma(w, v, SIMD[f64, 2].splat(c)), v * v * v)
            return w[0]
        """
        mod = self.compile(src)
        assert mod.func(1.0) == 1.0

    @only_interp
    def test_elementwise_rejections(self):
        src = """
        from _simd import SIMD, min, abs, sqrt, floor, fma

        def min_different_types() -> None:
            min(SIMD[i32, 2].splat(1), SIMD[i8, 2].splat(1))

        def min_not_simd() -> None:
            min(1, 2)

        def abs_unsigned() -> None:
            abs(SIMD[u32, 2].splat(1))

        def sqrt_int() -> None:
            sqrt(SIMD[i32, 2].splat(1))

        def floor_int() -> None:
            floor(SIMD[i64, 2].splat(1))

        def fma_int() -> None:
            v = SIMD[i32, 2].splat(1)
            fma(v, v, v)

        """

        def check_error(funcname: str, msg: str, got: str, extract: str) -> None:
            errors = expect_errors(msg, (got, extract))
            self.compile_raises(src, funcname, errors)

        check_error(
            "min_different_types",
            "invalid argument for `simd.min`",
            "expected a SIMD vector, all of the same type, "
            "got `SIMD[i32, 2]`, `SIMD[i8, 2]`",
            "SIMD[i8, 2].splat(1)",
        )
        check_error(
            "min_not_simd",
            "invalid argument for `simd.min`",
            "expected a SIMD vector, all of the same type, got `i32`",
            "1",
        )
        check_error(
            "abs_unsigned",
            "invalid argument for `simd.abs`",
            "expected a SIMD vector of signed ints or floats, got `SIMD[u32, 2]`",
            "SIMD[u32, 2].splat(1)",
        )
        check_error(
            "sqrt_int",
            "invalid argument for `simd.sqrt`",
            "expected a SIMD vector of floats, got `SIMD[i32, 2]`",
            "SIMD[i32, 2].splat(1)",
        )
        check_error(
            "floor_int",
            "invalid argument for `simd.floor`",
            "expected a SIMD vector of floats, got `SIMD[i64, 2]`",
            "SIMD[i64, 2].splat(1)",
        )
        check_error(
            "fma_int",
            "invalid argument for `simd.fma`",
            "expected a SIMD vector of floats, all of the same type, "
            "got `SIMD[i32, 2]`",
            "v",
        )

    def test_ldexp(self):
        src = """
        from _simd import SIMD, ldexp

        # lane 0 is scaled by 2**e, lane 1 by 2**-e
        def func[T, E](x: T, e: E) -> tuple[T, T]:
            v = ldexp(SIMD[T, 2].splat(x), SIMD[E, 2](e, -e))
            return v[0], v[1]

        f_f32 = func[f32, i32]
        f_f64 = func[f64, i64]
        """
        mod = self.compile(src)
        inf = float("inf")
        for f in (mod.f_f32, mod.f_f64):
            assert f(1.5, 3) == (12.0, 0.1875)
            assert f(-3.0, 0) == (-3.0, -3.0)
            assert f(inf, 2) == (inf, inf)
            nan_res = f(float("nan"), 2)
            assert all(r != r for r in nan_res)
            # signed zeros are kept; float(...) to avoid "float32(...)"
            assert [str(float(r)) for r in f(-0.0, 3)] == ["-0.0", "-0.0"]

        # C semantics: overflow gives inf and underflow gives 0, no exception
        assert mod.f_f32(1.0, 200) == (inf, 0.0)
        assert mod.f_f64(-1.0, 2000) == (-inf, -0.0)
        # smallest f32 subnormal, and the tie below it (rounded to even)
        assert mod.f_f32(1.0, -149) == (2.0**-149, inf)
        assert mod.f_f32(1.0, -150)[0] == 0.0
        # f64 exponents wider than a C int
        assert mod.f_f64(1.0, 2**40) == (inf, 0.0)
        assert mod.f_f64(1.0, -(2**40)) == (0.0, inf)

    @only_interp
    def test_ldexp_rejections(self):
        src = """
        from _simd import SIMD, ldexp

        def int_mantissa() -> None:
            ldexp(SIMD[i32, 2].splat(1), SIMD[i32, 2].splat(1))

        def not_simd() -> None:
            ldexp(1.0, 2)

        def f32_with_i64() -> None:
            ldexp(SIMD[f32, 2].splat(1.0), SIMD[i64, 2].splat(1))

        def f64_with_i32() -> None:
            ldexp(SIMD[f64, 2].splat(1.0), SIMD[i32, 2].splat(1))

        def float_exponent() -> None:
            ldexp(SIMD[f64, 2].splat(1.0), SIMD[f64, 2].splat(1.0))

        def different_lengths() -> None:
            ldexp(SIMD[f32, 2].splat(1.0), SIMD[i32, 4].splat(1))
        """

        def check_error(funcname: str, msg: str, got: str, extract: str) -> None:
            errors = expect_errors(msg, (got, extract))
            self.compile_raises(src, funcname, errors)

        msg = "invalid argument for `simd.ldexp`"
        check_error(
            "int_mantissa",
            msg,
            "expected a SIMD vector of floats, got `SIMD[i32, 2]`",
            "SIMD[i32, 2].splat(1)",
        )
        check_error(
            "not_simd",
            msg,
            "expected a SIMD vector of floats, got `f64`",
            "1.0",
        )
        # the exponents have the same lane width and length as the floats
        check_error(
            "f32_with_i64",
            msg,
            "expected `SIMD[i32, 2]` for the exponents, got `SIMD[i64, 2]`",
            "SIMD[i64, 2].splat(1)",
        )
        check_error(
            "f64_with_i32",
            msg,
            "expected `SIMD[i64, 2]` for the exponents, got `SIMD[i32, 2]`",
            "SIMD[i32, 2].splat(1)",
        )
        check_error(
            "float_exponent",
            msg,
            "expected `SIMD[i64, 2]` for the exponents, got `SIMD[f64, 2]`",
            "SIMD[f64, 2].splat(1.0)",
        )
        check_error(
            "different_lengths",
            msg,
            "expected `SIMD[i32, 2]` for the exponents, got `SIMD[i32, 4]`",
            "SIMD[i32, 4].splat(1)",
        )

    def test_lanewise_unary(self):
        src = """
        from _simd import SIMD, sin, cos, tan, asin, acos, atan, exp, log, log10

        def values[T](x: T) -> tuple[T, T, T, T, T, T, T, T, T]:
            v = SIMD[T, 2].splat(x)
            return (
                sin(v)[0], cos(v)[0], tan(v)[0], asin(v)[0], acos(v)[0],
                atan(v)[0], exp(v)[0], log(v)[0], log10(v)[0],
            )

        # the lanes are independent
        def lanes[T](x: T, y: T) -> tuple[T, T]:
            v = sin(SIMD[T, 2](x, y))
            return v[0], v[1]

        def trig_edge[T](x: T) -> tuple[T, T, T]:
            v = SIMD[T, 2].splat(x)
            return sin(v)[0], cos(v)[1], tan(v)[0]

        def other_edge[T](x: T) -> tuple[T, T, T, T, T, T]:
            v = SIMD[T, 2].splat(x)
            return (
                asin(v)[0], acos(v)[0], atan(v)[1], exp(v)[0], log(v)[0], log10(v)[1]
            )

        values_f32 = values[f32]
        values_f64 = values[f64]
        lanes_f32 = lanes[f32]
        lanes_f64 = lanes[f64]
        trig_f32 = trig_edge[f32]
        trig_f64 = trig_edge[f64]
        other_f32 = other_edge[f32]
        other_f64 = other_edge[f64]
        """
        mod = self.compile(src)
        inf, nan = math.inf, math.nan
        fns: list[Callable[[float], float]] = [
            math.sin, math.cos, math.tan, math.asin, math.acos,
            math.atan, math.exp, math.log, math.log10,
        ]  # fmt: skip

        # Ordinary values: approximate comparisons. `sinf` and co are not
        # correctly rounded and differ between libms, so f32 results cannot be
        # compared exactly with anything but the same libm.
        for f, rel in ((mod.values_f32, 1e-6), (mod.values_f64, 1e-14)):
            got = [float(g) for g in f(0.5)]
            assert got == pytest.approx([fn(0.5) for fn in fns], rel=rel)
        assert [float(g) for g in mod.lanes_f64(0.5, 2.0)] == pytest.approx(
            (math.sin(0.5), math.sin(2.0)), rel=1e-14
        )
        assert [float(g) for g in mod.lanes_f32(0.5, 2.0)] == pytest.approx(
            (math.sin(0.5), math.sin(2.0)), rel=1e-6
        )

        # Special values are exact and mirror C, not Python: no exception, and
        # the sign of zero is kept
        def check(got: Any, expected: Any) -> None:
            assert len(got) == len(expected)
            for g, e in zip(got, expected):
                g = float(g)
                if e == "nan":
                    assert g != g, (got, expected)
                else:
                    assert str(g) == str(float(e)), (got, expected)

        for trig in (mod.trig_f32, mod.trig_f64):
            check(trig(inf), ["nan", "nan", "nan"])  # Python raises ValueError
            check(trig(-inf), ["nan", "nan", "nan"])
            check(trig(nan), ["nan", "nan", "nan"])
            check(trig(0.0), [0.0, 1.0, 0.0])
            check(trig(-0.0), [-0.0, 1.0, -0.0])

        # asin, acos, atan, exp, log, log10
        for other in (mod.other_f32, mod.other_f64):
            check(other(2.0)[:2], ["nan", "nan"])
            check(other(-1.0)[4:], ["nan", "nan"])
            check(other(0.0)[3:], [1.0, -inf, -inf])  # Python raises for log(0)
            check([other(0.0)[0], other(0.0)[2]], [0.0, 0.0])
            check([other(-0.0)[0], other(-0.0)[2]], [-0.0, -0.0])
            check(other(-0.0)[4:], [-inf, -inf])
            check(other(inf)[3:], [inf, inf, inf])
            check(other(-inf)[3:4], [0.0])
            check(other(1000.0)[3:4], [inf])  # Python raises OverflowError
            check(other(-1000.0)[3:4], [0.0])
            assert float(other(inf)[2]) == pytest.approx(math.pi / 2, rel=1e-6)

    @only_interp
    def test_lanewise_unary_rejections(self):
        src = """
        from _simd import SIMD, sin, log

        def int_vector() -> None:
            sin(SIMD[i32, 2].splat(1))

        def not_simd() -> None:
            log(1.0)
        """

        def check_error(funcname: str, msg: str, got: str, extract: str) -> None:
            errors = expect_errors(msg, (got, extract))
            self.compile_raises(src, funcname, errors)

        check_error(
            "int_vector",
            "invalid argument for `simd.sin`",
            "expected a SIMD vector of floats, got `SIMD[i32, 2]`",
            "SIMD[i32, 2].splat(1)",
        )
        check_error(
            "not_simd",
            "invalid argument for `simd.log`",
            "expected a SIMD vector of floats, got `f64`",
            "1.0",
        )

    def test_bitwise(self):
        src = """
        from _simd import SIMD

        def func[T](x: T, y: T, n: T) -> tuple[T, T, T, T, T]:
            a = SIMD[T, 2].splat(x)
            b = SIMD[T, 2].splat(y)
            c = SIMD[T, 2].splat(n)
            return (a & b)[1], (a | b)[1], (a ^ b)[1], (a << c)[1], (a >> c)[1]

        f_i8 = func[i8]
        f_u8 = func[u8]
        f_i32 = func[i32]
        f_u64 = func[u64]
        """
        mod = self.compile(src)
        assert mod.f_i8(0b0110, 0b0011, 1) == (0b0010, 0b0111, 0b0101, 0b1100, 0b0011)
        # << wraps, >> is arithmetic for signed lanes and logical for unsigned
        assert mod.f_i8(-128, 1, 1) == (0, -127, -127, 0, -64)
        assert mod.f_u8(0x80, 1, 7) == (0, 0x81, 0x81, 0, 1)
        assert mod.f_i32(-16, 0xFF, 2) == (0xF0, -1, -241, -64, -4)
        assert mod.f_u64(2**63, 1, 63) == (0, 2**63 + 1, 2**63 + 1, 0, 1)

    @only_interp
    def test_bitwise_rejections(self):
        src = """
        from _simd import SIMD

        def float_and() -> None:
            v = SIMD[f32, 2].splat(1.0)
            v & v

        def float_shift() -> None:
            v = SIMD[f64, 2].splat(1.0)
            v << v

        def shift_too_large() -> None:
            v = SIMD[u8, 2].splat(1)
            v << SIMD[u8, 2].splat(8)

        def shift_negative() -> None:
            v = SIMD[i32, 2].splat(1)
            v >> SIMD[i32, 2].splat(-1)
        """
        self.compile_raises(
            src,
            "float_and",
            expect_errors("cannot do `SIMD[f32, 2]` & `SIMD[f32, 2]`"),
        )
        self.compile_raises(
            src,
            "float_shift",
            expect_errors("cannot do `SIMD[f64, 2]` << `SIMD[f64, 2]`"),
        )
        # like in C the shift count must be in [0, bits), but only the
        # interpreter checks it
        mod = self.compile(src)
        with pytest.raises(SPyError, match=r"shift count must be in \[0, 8\), got 8"):
            mod.shift_too_large()
        with pytest.raises(SPyError, match=r"shift count must be in \[0, 32\), got -1"):
            mod.shift_negative()

    def test_dtype_length_and_tuple_eq(self):
        src = """
        from _simd import SIMD

        def type_params() -> tuple[bool, bool]:
            T = SIMD[u8, 16]
            return T.dtype == u8, T.length == 16

        def tuple_eq() -> tuple[bool, bool]:
            v = SIMD[i32, 2].splat(1)
            w = SIMD[i32, 2](1, 2)
            # `==` on a tuple of vectors is true if all the lanes are equal
            return (v, w) == (v, w), (v, w) == (v, v)
        """
        mod = self.compile(src)
        assert mod.type_params() == (True, True)
        assert mod.tuple_eq() == (True, False)
