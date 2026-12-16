import pytest

from spy.errors import SPyError
from spy.tests.support import CompilerTest, expect_errors, only_interp


class TestSIMD(CompilerTest):
    @only_interp
    def test_imports(self):
        src = """
        from simd import SIMD, min, max, abs, sqrt, floor, ceil, trunc, round, ldexp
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
