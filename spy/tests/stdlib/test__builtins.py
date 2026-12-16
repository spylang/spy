import math
import sys

from spy.errors import SPyError
from spy.tests.support import CompilerTest


class TestBuiltins(CompilerTest):
    def test_abs(self):
        src = """
        def myabs_i32(x: i32) -> i32: return abs(x)
        def myabs_f64(x: f64) -> f64: return abs(x)
        """
        mod = self.compile(src)
        assert mod.myabs_i32(10) == 10
        assert mod.myabs_i32(-20) == 20
        assert mod.myabs_f64(10.0) == 10.0
        assert mod.myabs_f64(-20.0) == 20.0

    def test_max_min(self):
        src = """
        def mymax_i32(x: i32, y: i32) -> i32: return max(x, y)
        def mymin_i32(x: i32, y: i32) -> i32: return min(x, y)

        def mymax_f64(x: f64, y: f64) -> f64: return max(x, y)
        def mymin_f64(x: f64, y: f64) -> f64: return min(x, y)
        """
        mod = self.compile(src)
        assert mod.mymax_i32(2, 3) == 3
        assert mod.mymin_i32(2, 3) == 2
        assert mod.mymax_f64(2.0, 2.5) == 2.5
        assert mod.mymin_f64(2.0, 2.5) == 2.0

    def test_max_min_f64_i32(self):
        src = """
        def mymax_fi(x: f64, y: i32) -> f64: return max(x, y)
        def mymin_fi(x: f64, y: i32) -> f64: return min(x, y)
        def mymax_if(x: i32, y: f64) -> f64: return max(x, y)
        def mymin_if(x: i32, y: f64) -> f64: return min(x, y)
        """
        mod = self.compile(src)
        assert mod.mymax_fi(2.0, 3) == 3.0
        assert mod.mymin_fi(2.0, 3) == 2.0
        assert mod.mymax_if(2, 3.0) == 3.0
        assert mod.mymin_if(2, 3.0) == 2.0

    def test_round(self):
        src = """
        def r_f64(x: f64) -> int: return round(x)
        def r_f64_n(x: f64, n: int) -> f64: return round(x, n)
        def r_int(x: int) -> int: return round(x)
        def r_int_n(x: int, n: int) -> int: return round(x, n)
        """
        mod = self.compile(src)
        # round(x) -> int, with banker's rounding (round half to even)
        assert mod.r_f64(2.2) == 2
        assert mod.r_f64(2.7) == 3
        assert mod.r_f64(-2.2) == -2
        assert mod.r_f64(2.5) == 2
        assert mod.r_f64(3.5) == 4
        assert mod.r_f64(-2.5) == -2
        assert mod.r_f64(-3.5) == -4
        # round(x, n) -> f64
        assert mod.r_f64_n(2.2, 1) == 2.2
        assert mod.r_f64_n(123.456, 2) == 123.46
        assert mod.r_f64_n(123.456, 1) == 123.5
        assert mod.r_f64_n(123.456, 0) == 123.0
        assert mod.r_f64_n(123.456, -1) == 120.0
        assert mod.r_f64_n(-123.456, 2) == -123.46
        # round on ints
        assert mod.r_int(42) == 42
        assert mod.r_int_n(123, 2) == 123
        assert mod.r_int_n(123, -1) == 120
        assert mod.r_int_n(125, -1) == 120
        assert mod.r_int_n(135, -1) == 140
        assert mod.r_int_n(-125, -1) == -120

    def test_round_f64_range_and_special_values(self):
        src = """
        def r(x: f64) -> int: return round(x)
        """
        mod = self.compile(src)
        # the extreme values which fit in an int
        assert mod.r(2147483647.0) == 2147483647
        assert mod.r(2147483647.4) == 2147483647
        assert mod.r(-2147483648.0) == -2147483648
        assert mod.r(-2147483648.5) == -2147483648  # tie, goes to the even one
        # everything else does not fit
        for x in [2147483647.5, -2147483649.0, 3e9, -3e9, 1e300, math.inf, -math.inf]:
            with SPyError.raises("W_OverflowError"):
                mod.r(x)
        with SPyError.raises("W_ValueError"):
            mod.r(math.nan)

    def test_round_f64_ndigits_large_values(self):
        src = """
        def rn(x: f64, n: int) -> f64: return round(x, n)
        """
        mod = self.compile(src)
        # no detour through an int: large values must not overflow
        assert mod.rn(1e9, 2) == 1e9
        assert mod.rn(123456789.123, 2) == 123456789.12
        assert mod.rn(1e300, 2) == 1e300
        assert mod.rn(1234.5, -2) == 1200.0
        assert mod.rn(1.5e300, -299) == 1.5e300
        # |n| too large to scale by 10**n: no-op or zero
        assert mod.rn(1.5, 400) == 1.5
        assert mod.rn(1.5, -400) == 0.0
        # inf and nan are returned unchanged
        assert mod.rn(math.inf, 2) == math.inf
        assert mod.rn(-math.inf, -2) == -math.inf
        assert math.isnan(mod.rn(math.nan, 2))
        # the sign of zero is preserved, as in CPython. We cannot check it for the C
        # backend under pyodide: the -0.0 returned by the WASM function is a JS number,
        # and pyodide converts it into the int 0
        if not (self.backend == "C" and sys.platform == "emscripten"):
            assert math.copysign(1.0, mod.rn(-0.04, 1)) == -1.0
            assert math.copysign(1.0, mod.rn(-0.4, -1)) == -1.0
            assert math.copysign(1.0, mod.rn(-1.5, -400)) == -1.0
            assert math.copysign(1.0, mod.rn(0.04, 1)) == 1.0

    def test_round_int_ndigits_range(self):
        src = """
        def ri(x: int, n: int) -> int: return round(x, n)
        """
        mod = self.compile(src)
        assert mod.ri(2147483644, -1) == 2147483640
        assert mod.ri(2147483647, -9) == 2000000000
        # 10**(-n) does not fit in an int, but the result is 0
        assert mod.ri(123, -10) == 0
        assert mod.ri(123, -12) == 0
        assert mod.ri(-2147483648, -10) == 0
        # rounded values which do not fit in an int
        for x in [2147483647, -2147483647, -2147483648]:
            with SPyError.raises("W_OverflowError"):
                mod.ri(x, -1)
