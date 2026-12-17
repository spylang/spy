"""
Test libspy's simd.h with every available C compiler. The header has two
implementations of the elementwise functions: clang's builtins, and a generic one
for gcc (forced on clang with -DSPY_SIMD_NO_BUILTINS). All of them must give the
same results.
"""

import shutil
import subprocess
import sys

import pytest

import spy

SRC = spy.ROOT.join("tests", "simd_header_check.c")
INCLUDE = spy.ROOT.join("libspy", "include")

ZIG_CC = [sys.executable, "-m", "ziglang", "cc"]

EXPECTED = """\
u32 min 1 1 5 3 max 4294967295 4294967295 5 7
i8 abs -128 5 5 127
i32 abs -2147483648 3 0 9
i64 abs -9223372036854775808 7
f32 min 1 1 -0 -3 max 1 1 -0 2 abs nan 1 0 3
f64 round -2 0 floor -3 0 ceil -0 inf trunc -0 inf sqrt nan 0.707107 abs 2.5 0.5
signbit ceil(-0.5)=1
f32 sqrt 2 nan 1.41421 0
f32 ldexp 8 -1 0 inf
f64 ldexp inf -0
f64 ldexp 0 -0
f32 sin 0 -0 nan nan
f64 log -inf nan
f32 exp inf 0 1 0
f32 fma 5.96046e-08 2.5 inf nan
f64 fma 8.67362e-19 inf
"""

CONFIGS = {
    "zigcc": (ZIG_CC, []),
    "zigcc-generic": (ZIG_CC, ["-DSPY_SIMD_NO_BUILTINS"]),
    "cc-O0": (["cc"], ["-O0"]),
    "cc-O2": (["cc"], ["-O2"]),
}


@pytest.mark.parametrize("name", list(CONFIGS))
def test_simd_header(tmpdir, name):
    cc, flags = CONFIGS[name]
    if cc == ["cc"] and shutil.which("cc") is None:
        pytest.skip("no cc")
    if cc == ZIG_CC and sys.platform == "darwin":
        # `zig cc` fails to link libc on macOS (undefined symbol _printf).
        pytest.skip("native zig cc cannot link libc on macOS")
    exe = tmpdir.join("check")
    res = subprocess.run(
        [*cc, *flags, "-Wall", "-I", str(INCLUDE), str(SRC), "-o", str(exe), "-lm"],
        capture_output=True,
        text=True,
    )
    # show the compiler output in the pytest report (check=True hides it)
    assert res.returncode == 0, res.stdout + res.stderr
    out = subprocess.run([str(exe)], check=True, capture_output=True, text=True).stdout
    # the sign of NaN is printed differently by different libcs
    assert out.replace("-nan", "nan") == EXPECTED
