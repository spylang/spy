import pytest

from spy.tests.support import CompilerTest, only_native


@only_native
class TestNative(CompilerTest):
    def test_call_order(self):
        # see also the related TestLinearize.test_call_order.
        #
        # In C, call order is not specified. This test happened to pass "by chance" when
        # compiled to WASM (the default for the C backend), but to fail when compiled to
        # x86_64, which is what we test here.
        src = """
        def foo() -> i32:
            print("foo")
            return 10

        def bar() -> i32:
            print("bar")
            return 3

        def sub(a: i32, b: i32) -> i32:
            return a - b

        def main() -> None:
            res = sub(foo(), bar())
            print(res)
        """
        exe = self.compile(src)
        out = exe.run()
        lines = out.splitlines()
        assert lines == ["foo", "bar", "7"]

    def test_f32_mod_link(self):
        # Make sure that `-lm` is placed in the correct place in the LDFLAGS. See the
        # big comment in CompilerConfig.__init__.
        src = """
        def compute(x: f32, y: f32) -> f32:
            return x % y

        def main() -> None:
            print(compute(200.0, 64.0))
        """
        exe = self.compile(src)
        out = exe.run()
        assert out.strip() == "8.0"

    def test_simd_elementwise(self):
        # `cc` is gcc on many machines, which has no __builtin_elementwise_*: the
        # simd.elementwise functions use the generic fallback of libspy's simd.h.
        src = """
        from simd import min, max, abs, sqrt, floor, ceil, trunc, round, clamp
        from _simd import SIMD

        def mul(a: f64, b: f64) -> f64:
            return a * b

        def sub(a: f64, b: f64) -> f64:
            return a - b

        def main() -> None:
            # computed at runtime: a folded NaN constant is not emitted correctly
            inf = mul(1e308, 10.0)
            nan = sub(inf, inf)

            # ints, including unsigned ordering and the wrapping abs
            a = SIMD[u32, 2](u32(0xFFFFFFFF), 1)
            b = SIMD[u32, 2](1, u32(0xFFFFFFFF))
            print(min(a, b)[0], max(a, b)[0])
            print(abs(SIMD[i8, 2](-128, -5))[0], abs(SIMD[i8, 2](-128, -5))[1])
            print(abs(SIMD[i64, 2](-7, 3))[0])

            # floats: NaN lanes are ignored by min/max
            x = SIMD[f64, 2](nan, 1.5)
            y = SIMD[f64, 2](2.0, nan)
            print(min(x, y)[0], min(x, y)[1], max(y, x)[0], max(y, x)[1])
            print(abs(SIMD[f32, 2](-1.5, 2.0))[0])
            print(sqrt(SIMD[f64, 2](9.0, 2.25))[0], sqrt(SIMD[f32, 2](4.0, 1.0))[0])

            # rounding
            h = SIMD[f64, 2](2.5, -2.5)
            print(floor(h)[0], ceil(h)[0], trunc(h)[1], round(h)[0], round(h)[1])

            c = clamp(SIMD[i32, 2](-5, 50), SIMD[i32, 2](0, 0), SIMD[i32, 2](10, 10))
            print(c[0], c[1])
        """
        exe = self.compile(src)
        out = exe.run()
        assert out.splitlines() == [
            "1 4294967295",
            "-128 5",
            "7",
            "2.0 1.5 2.0 1.5",
            "1.5",
            "3.0 2.0",
            "2.0 3.0 -2.0 2.0 -2.0",
            "0 10",
        ]

    def test_simd_lanewise(self):
        # simd.lanewise: a loop over the scalar libm function, with any C compiler
        src = """
        from _simd import SIMD, ldexp, sin, log

        def main() -> None:
            x = SIMD[f64, 2](1.5, -3.0)
            e = SIMD[i64, 2](4, -1)
            r = ldexp(x, e)
            print(r[0], r[1])
            y = ldexp(SIMD[f32, 2].splat(1.0), SIMD[i32, 2](10, 200))
            print(y[0], y[1])
            big = ldexp(SIMD[f64, 2].splat(1.0), SIMD[i64, 2].splat(5000))
            s = sin(SIMD[f64, 2](0.0, big[0]))
            print(s[0], s[1])
            l = log(SIMD[f32, 2](1.0, 0.0))
            print(l[0], l[1])
        """
        exe = self.compile(src)
        out = exe.run()
        assert out.splitlines() == ["24.0 -1.5", "1024.0 inf", "0.0 nan", "0.0 -inf"]
