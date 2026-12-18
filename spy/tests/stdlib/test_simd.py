import math
import struct

import pytest

from spy.errors import SPyError
from spy.tests.support import CompilerTest, expect_errors, only_interp


class TestSIMD(CompilerTest):
    @only_interp
    def test_imports(self):
        src = """
        from simd import SIMD, min, max, abs, sqrt, floor, ceil, trunc, round, ldexp, frexp
        """
        self.compile(src)

    def test_align_offset(self):
        src = """
        from simd import align_offset
        from unsafe import gc_alloc, align, ptr_to_addr

        def already_aligned() -> i32:
            p = gc_alloc[i32, align(16)](10)
            return align_offset(p, 16, 10)

        def not_aligned(align: i32) -> tuple[i32, i32]:
            p = gc_alloc[i32](20)
            return align_offset(p, align, 20), ptr_to_addr(p)

        def clamped() -> i32:
            # a buffer of 3 items cannot reach a 1 MiB boundary: result is n
            p = gc_alloc[i32](3)
            return align_offset(p, 1048576, 3)
        """
        mod = self.compile(src)
        assert mod.already_aligned() == 0
        for align in [16, 64]:
            offset, addr = mod.not_aligned(align)
            assert 0 <= offset < align // 4
            assert (addr + 4 * offset) % align == 0
        assert mod.clamped() == 3

    def test_align_not_power_of_two(self):
        src = """
        from simd import align_offset
        from unsafe import gc_alloc

        def foo(align: i32) -> i32:
            p = gc_alloc[i32](50)
            return align_offset(p, align, 50)
        """
        mod = self.compile(src)
        with pytest.raises(SPyError):
            mod.foo(24)

    @only_interp
    def test_align_not_power_of_two_blue(self):
        src = """
        from simd import align_offset
        from unsafe import gc_alloc

        def foo() -> i32:
            p = gc_alloc[i32](50)
            return align_offset(p, 24, 50)
        """
        self.compile_raises(src, "foo", expect_errors("align must be a power of two"))

    def test_clamp(self):
        src = """
        from simd import SIMD, clamp

        def func[T](x: T, lo: T, hi: T) -> T:
            v = SIMD[T, 2].splat(x)
            return clamp(v, SIMD[T, 2].splat(lo), SIMD[T, 2].splat(hi))[1]

        f_i8 = func[i8]
        f_u32 = func[u32]
        f_f32 = func[f32]
        f_f64 = func[f64]
        """
        mod = self.compile(src)
        assert mod.f_i8(-100, -10, 10) == -10
        assert mod.f_i8(100, -10, 10) == 10
        assert mod.f_i8(3, -10, 10) == 3
        assert mod.f_u32(0xFFFFFFFF, 1, 0x80000000) == 0x80000000
        assert mod.f_f32(0.5, 0.0, 1.0) == 0.5
        assert mod.f_f64(float("nan"), 0.0, 1.0) == 0.0  # NaN gives lo
        assert mod.f_f64(5.0, 2.0, 1.0) == 1.0  # lo > hi gives hi

    @only_interp
    def test_clamp_rejections(self):
        src = """
        from simd import SIMD, clamp

        def clamp_different_types() -> None:
            v = SIMD[f32, 2].splat(1.0)
            clamp(v, v, SIMD[f64, 2].splat(1.0))
        """

        # `clamp` takes three arguments of the same type
        errors = expect_errors(
            "mismatched types",
            ("expected `SIMD[f32, 2]`, got `SIMD[f64, 2]`", "SIMD[f64, 2].splat(1.0)"),
        )
        self.compile_raises(src, "clamp_different_types", errors)

    def test_frexp(self):
        src = """
        from simd import SIMD, frexp, ldexp

        # lane 0 and lane 1 get x and -x
        def func[T, E](x: T) -> tuple[T, E, T, E, T]:
            v = SIMD[T, 2](x, -x)
            m, e = frexp(v)
            back = ldexp(m, e)
            return m[0], e[0], m[1], e[1], back[0]

        f_f32 = func[f32, i32]
        f_f64 = func[f64, i64]
        """
        mod = self.compile(src)
        inf = float("inf")

        def to_f32(x: float) -> float:
            return struct.unpack("f", struct.pack("f", x))[0]

        def to_f64(x: float) -> float:
            return x

        # (function, smallest subnormal, rounding to the lane type)
        cases = [(mod.f_f32, 2.0**-149, to_f32), (mod.f_f64, 5e-324, to_f64)]
        for f, tiny, rnd in cases:
            for x in [1.0, 0.5, 3.0, 6.5, 1e30, 1e-30, 1.5 * tiny, tiny]:
                x = rnd(x)
                m0, e0, m1, e1, back = f(x)
                want_m, want_e = math.frexp(x)
                assert (m0, e0) == (want_m, want_e)
                assert (m1, e1) == (-want_m, want_e)
                assert back == x
            # zero keeps its sign, inf and NaN are returned unchanged
            m0, e0, m1, e1, _ = f(0.0)
            assert (e0, e1) == (0, 0)
            assert [str(float(m)) for m in (m0, m1)] == ["0.0", "-0.0"]
            assert f(inf)[:4] == (inf, 0, -inf, 0)
            m0, e0, m1, e1, _ = f(float("nan"))
            assert m0 != m0 and m1 != m1 and (e0, e1) == (0, 0)

    @only_interp
    def test_frexp_rejects_int(self):
        src = """
        from simd import SIMD, frexp

        def int_vector() -> None:
            frexp(SIMD[i32, 2].splat(1))
        """
        self.compile_raises(
            src, "int_vector", expect_errors("frexp expects a SIMD vector of floats")
        )

    def test_exp(self):
        src = """
        from simd import SIMD, exp

        def func[T](x: T, y: T) -> tuple[T, T]:
            v = exp(SIMD[T, 2](x, y))
            return v[0], v[1]

        f_f32 = func[f32]
        f_f64 = func[f64]
        """
        mod = self.compile(src)
        inf, nan = float("inf"), float("nan")

        def to_f32(x: float) -> float:
            return struct.unpack("f", struct.pack("f", x))[0]

        def to_f64(x: float) -> float:
            return x

        # (function, rounding to the lane type, relative tolerance,
        #  smallest normal, largest finite)
        cases = [
            (mod.f_f32, to_f32, 1.5e-7, 2.0**-126, 3.4e38),
            (mod.f_f64, to_f64, 4e-16, 2.0**-1022, 1.7e308),
        ]
        for f, rnd, rel, tiny, huge in cases:
            xs = [i * 0.37 - 80 for i in range(430)] + [0.0, 1e-9, -1e-9]
            for x in xs:
                for got, arg in zip(f(x, x + 0.1), (x, x + 0.1)):
                    want = math.exp(rnd(arg))
                    if tiny < want < huge:
                        assert float(got) == pytest.approx(want, rel=rel)
            # NaN gives NaN, overflow gives inf and underflow gives 0
            assert f(0.0, 0.0) == (1.0, 1.0)
            assert f(inf, -inf) == (inf, 0.0)
            assert f(1000.0, -1000.0) == (inf, 0.0)
            nan_res = f(nan, 1.0)[0]
            assert nan_res != nan_res
        # exact limits of the range
        got32 = float(mod.f_f32(88.72, -103.0)[0])
        assert got32 == pytest.approx(math.exp(to_f32(88.72)), rel=1.5e-7)
        got64 = float(mod.f_f64(709.78, -745.0)[0])
        assert got64 == pytest.approx(math.exp(709.78), rel=4e-16)

    @only_interp
    def test_exp_rejects_int(self):
        src = """
        from simd import SIMD, exp

        def int_vector() -> None:
            exp(SIMD[i32, 2].splat(1))
        """
        self.compile_raises(
            src, "int_vector", expect_errors("exp expects a SIMD vector of floats")
        )
