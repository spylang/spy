import math

from spy.errors import SPyError
from spy.tests.support import CompilerTest


class TestMath(CompilerTest):
    def test_sqrt(self):
        src = """
        from _math import sqrt

        def foo(x: f64) -> f64:
            return sqrt(x)
        """
        mod = self.compile(src)
        assert mod.foo(64.0) == 8
        assert mod.foo(2.0) == math.sqrt(2)

        with SPyError.raises("W_ValueError", match="math domain error"):
            mod.foo(-1.0)

    def test_constants(self):
        src = """
        from _math import pi, e, tau

        def get_pi() -> f64:
            return pi

        def get_e() -> f64:
            return e

        def get_tau() -> f64:
            return tau
        """
        mod = self.compile(src)
        assert mod.get_pi() == math.pi
        assert mod.get_e() == math.e
        assert mod.get_tau() == math.tau

    def test_cos_sin_tan(self):
        src = """
        import _math

        def cos(x: f64) -> f64:
            return _math.cos(x)

        def sin(x: f64) -> f64:
            return _math.sin(x)

        def tan(x: f64) -> f64:
            return _math.tan(x)
        """
        mod = self.compile(src)
        assert mod.cos(0.0) == 1.0
        assert mod.cos(math.pi) == -1.0
        assert mod.sin(0.0) == 0.0
        assert abs(mod.sin(math.pi / 2) - 1.0) < 1e-10
        assert mod.tan(0.0) == 0.0
        assert abs(mod.tan(math.pi / 4) - 1.0) < 1e-10

        with SPyError.raises("W_ValueError", match="math domain error"):
            mod.cos(float("inf"))
        with SPyError.raises("W_ValueError", match="math domain error"):
            mod.cos(float("-inf"))
        with SPyError.raises("W_ValueError", match="math domain error"):
            mod.sin(float("inf"))
        with SPyError.raises("W_ValueError", match="math domain error"):
            mod.tan(float("-inf"))

    def test_log_log10(self):
        src = """
        import _math

        def log(x: f64) -> f64:
            return _math.log(x)

        def log10(x: f64) -> f64:
            return _math.log10(x)
        """
        mod = self.compile(src)
        assert mod.log(1.0) == 0.0
        assert mod.log(math.e) == 1.0
        assert mod.log10(1.0) == 0.0
        assert mod.log10(10.0) == 1.0

        with SPyError.raises("W_ValueError", match="math domain error"):
            mod.log(0.0)
        with SPyError.raises("W_ValueError", match="math domain error"):
            mod.log(-1.0)
        with SPyError.raises("W_ValueError", match="math domain error"):
            mod.log10(0.0)
        with SPyError.raises("W_ValueError", match="math domain error"):
            mod.log10(-1.0)

    def test_exp(self):
        src = """
        from _math import exp

        def foo(x: f64) -> f64:
            return exp(x)
        """
        mod = self.compile(src)
        assert mod.foo(0.0) == 1.0
        assert mod.foo(1.0) == math.e

        with SPyError.raises("W_OverflowError", match="math range error"):
            mod.foo(1000.0)

    def test_acos_asin_atan_atan2(self):
        src = """
        import _math

        def acos(x: f64) -> f64:
            return _math.acos(x)

        def asin(x: f64) -> f64:
            return _math.asin(x)

        def atan(x: f64) -> f64:
            return _math.atan(x)

        def atan2(y: f64, x: f64) -> f64:
            return _math.atan2(y, x)
        """
        mod = self.compile(src)
        assert mod.acos(1.0) == 0.0
        assert abs(mod.acos(0.0) - math.pi / 2) < 1e-10
        assert mod.asin(0.0) == 0.0
        assert abs(mod.asin(1.0) - math.pi / 2) < 1e-10
        assert mod.atan(0.0) == 0.0
        assert abs(mod.atan(1.0) - math.pi / 4) < 1e-10
        assert mod.atan2(0.0, 1.0) == 0.0
        assert abs(mod.atan2(1.0, 1.0) - math.pi / 4) < 1e-10

        with SPyError.raises("W_ValueError", match="math domain error"):
            mod.acos(2.0)
        with SPyError.raises("W_ValueError", match="math domain error"):
            mod.acos(-2.0)
        with SPyError.raises("W_ValueError", match="math domain error"):
            mod.asin(2.0)
        with SPyError.raises("W_ValueError", match="math domain error"):
            mod.asin(-2.0)

    def test_ceil_floor(self):
        src = """
        import _math

        def ceil(x: f64) -> f64:
            return _math.ceil(x)

        def floor(x: f64) -> f64:
            return _math.floor(x)
        """
        mod = self.compile(src)
        assert mod.ceil(1.0) == 1.0
        assert mod.ceil(1.3) == 2.0
        assert mod.ceil(-1.7) == -1.0
        assert mod.floor(1.0) == 1.0
        assert mod.floor(1.3) == 1.0
        assert mod.floor(-1.7) == -2.0

    def test_pow(self):
        src = """
        from _math import pow

        def foo(x: f64, y: f64) -> f64:
            return pow(x, y)
        """
        mod = self.compile(src)
        assert mod.foo(2.0, 3.0) == 8.0
        assert mod.foo(10.0, 2.0) == 100.0
        assert mod.foo(4.0, 0.5) == 2.0

        with SPyError.raises("W_ValueError", match="math domain error"):
            mod.foo(-2.0, 0.5)
        with SPyError.raises("W_ValueError", match="math domain error"):
            mod.foo(0.0, -1.0)

    def test_fabs(self):
        src = """
        from _math import fabs

        def foo(x: f64) -> f64:
            return fabs(x)
        """
        mod = self.compile(src)
        assert mod.foo(3.5) == 3.5
        assert mod.foo(-3.5) == 3.5
        assert mod.foo(0.0) == 0.0

    def test_trunc(self):
        src = """
        from _math import trunc

        def foo(x: f64) -> i64:
            return trunc(x)
        """
        mod = self.compile(src)
        assert mod.foo(1.7) == 1
        assert mod.foo(-1.7) == -1
        assert mod.foo(0.5) == 0
        assert mod.foo(-0.5) == 0

        with SPyError.raises(
            "W_ValueError", match="cannot convert float NaN to integer"
        ):
            mod.foo(float("nan"))
        with SPyError.raises(
            "W_OverflowError", match="cannot convert float infinity to integer"
        ):
            mod.foo(float("inf"))
        with SPyError.raises(
            "W_OverflowError", match="cannot convert float to integer"
        ):
            mod.foo(1e30)

    def test_ldexp(self):
        src = """
        from _math import ldexp

        def foo(x: f64, i: i32) -> f64:
            return ldexp(x, i)
        """
        mod = self.compile(src)
        assert mod.foo(1.5, 2) == 6.0
        assert mod.foo(1.0, -1) == 0.5
        assert mod.foo(0.0, 100) == 0.0

        with SPyError.raises("W_OverflowError", match="math range error"):
            mod.foo(1.0, 100000)

    def test_copysign(self):
        src = """
        from _math import copysign

        def foo(x: f64, y: f64) -> f64:
            return copysign(x, y)
        """
        mod = self.compile(src)
        assert mod.foo(1.0, -1.0) == -1.0
        assert mod.foo(-1.0, 1.0) == 1.0
        assert mod.foo(3.5, -0.0) == -3.5

    def test_fma(self):
        src = """
        from _math import fma

        def foo(x: f64, y: f64, z: f64) -> f64:
            return fma(x, y, z)
        """
        mod = self.compile(src)
        assert mod.foo(2.0, 3.0, 1.0) == 7.0
        assert mod.foo(1.5, 2.0, -1.0) == 2.0

    def test_isnan_isinf_isfinite(self):
        src = """
        import _math

        def isnan(x: f64) -> bool:
            return _math.isnan(x)

        def isinf(x: f64) -> bool:
            return _math.isinf(x)

        def isfinite(x: f64) -> bool:
            return _math.isfinite(x)
        """
        mod = self.compile(src)
        assert mod.isnan(float("nan"))
        assert not mod.isnan(1.0)
        assert not mod.isnan(float("inf"))
        assert mod.isinf(float("inf"))
        assert mod.isinf(float("-inf"))
        assert not mod.isinf(1.0)
        assert not mod.isinf(float("nan"))
        assert mod.isfinite(1.0)
        assert not mod.isfinite(float("inf"))
        assert not mod.isfinite(float("nan"))
