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
