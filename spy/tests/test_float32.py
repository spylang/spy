import math
import operator
import struct

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from spy.errors import SPyError
from spy.vm.float32 import float32
from spy.vm.vm import SPyVM


def test_rounding():
    # 0.1 is not representable: we get the closest f32, as a Python float
    assert float(float32(0.1)) == 0.10000000149011612
    assert float(float32(0.5)) == 0.5
    assert float32(float32(0.1)) == float32(0.1)
    # round to nearest, ties to even: 2**24 + 1 is half-way between
    # 2**24 and 2**24 + 2
    assert float(float32(2.0**24 + 1)) == 2.0**24
    assert float(float32(2.0**24 + 3)) == 2.0**24 + 4


def test_overflow_and_special_values():
    assert float(float32(1e300)) == math.inf
    assert float(float32(-1e300)) == -math.inf
    assert float(float32(3.4028235e38)) == 3.4028234663852886e38  # FLT_MAX
    assert float(float32(1e-300)) == 0.0
    assert math.isnan(float(float32(math.nan)))
    assert float(float32(-math.inf)) == -math.inf
    assert math.copysign(1.0, float(float32(-0.0))) == -1.0


def test_from_int():
    assert float(float32(3)) == 3.0
    assert float(float32(2**24 + 1)) == 2.0**24
    # int -> f64 -> f32 would round twice and give 2**60 here, but the exact
    # value 2**60 + 2**36 + 1 is above the f32 half-way point
    n = 2**60 + 2**36 + 1
    assert float(float32(n)) == 2.0**60 + 2.0**37
    assert float(float32(2**200)) == math.inf
    assert float(float32(-(2**200))) == -math.inf


def test_arithmetic_is_rounded_to_f32():
    a = float32(0.1)
    b = float32(0.2)
    # in f64, 0.1f + 0.2f is not an f32: the result must be rounded
    exact = float(a) + float(b)
    assert exact != float(float32(exact))
    assert float(a + b) == float(float32(exact))
    assert float(a - b) == float(float32(float(a) - float(b)))
    assert float(a * b) == float(float32(float(a) * float(b)))
    assert float(a / b) == float(float32(float(a) / float(b)))
    assert float(-a) == -float(a)
    assert float(abs(-a)) == float(a)
    # 1 + 2**-24 is not representable in f32 (ties to even gives 1)
    assert float32(1.0) + float32(2.0**-24) == float32(1.0)
    # overflow gives inf, like C
    big = float32(3e38)
    assert float(big + big) == math.inf
    assert float(big * big) == math.inf
    assert math.isnan(float(float32(math.inf) - float32(math.inf)))


def test_division_by_zero_raises_like_python():
    with pytest.raises(ZeroDivisionError):
        float32(1.0) / float32(0.0)


def test_no_mixed_arithmetic():
    x = float32(1.5)
    with pytest.raises(TypeError):
        x + 1.0  # type: ignore[operator]
    with pytest.raises(TypeError):
        1.0 + x  # type: ignore[operator]
    with pytest.raises(TypeError):
        x * 2  # type: ignore[operator]
    with pytest.raises(TypeError):
        2 * x  # type: ignore[operator]


def test_comparisons():
    a, b = float32(1.5), float32(2.5)
    assert a < b and a <= b and b > a and b >= a and a != b
    assert a == float32(1.5)
    # comparisons with Python numbers are exact
    assert a == 1.5
    assert a != 1.4
    assert float32(0.1) != 0.1  # the f32 closest to 0.1 is not the f64 0.1
    nan = float32(math.nan)
    assert nan != nan
    assert not (nan == nan)
    assert not (nan < a)


def test_hash_and_immutability():
    assert hash(float32(1.5)) == hash(float32(1.5))
    assert {float32(1.5): 1}[float32(1.5)] == 1
    x = float32(1.5)
    with pytest.raises(AttributeError):
        x._x = 2.0  # type: ignore[misc]
    assert repr(float32(3.5)) == "float32(3.5)"


# ==== hypothesis-based check against libspy's spy_operator$f32_* ====

_f32_strategy = st.floats(
    allow_nan=True, allow_infinity=True, allow_subnormal=True
).map(float32)

_BIN_OPS = {
    "add": operator.add,
    "sub": operator.sub,
    "mul": operator.mul,
    "div": operator.truediv,
    "eq": operator.eq,
    "ne": operator.ne,
    "lt": operator.lt,
    "le": operator.le,
    "gt": operator.gt,
    "ge": operator.ge,
}

_vm: SPyVM | None = None


def _get_vm() -> SPyVM:
    global _vm
    if _vm is None:
        _vm = SPyVM()
    return _vm


def _assert_same_f32(expected: float32, actual: float) -> None:
    e = float(expected)
    if math.isnan(e):
        assert math.isnan(actual)
    else:
        # bit comparison, so that e.g. 0.0 and -0.0 are distinguished
        assert struct.pack("<f", e) == struct.pack("<f", actual)


@given(
    op=st.sampled_from(
        ["add", "sub", "mul", "div", "neg", "eq", "ne", "lt", "le", "gt", "ge"]
    ),
    a=_f32_strategy,
    b=_f32_strategy,
)
@settings(deadline=None)
def test_f32_ops_match_libspy(op: str, a: float32, b: float32) -> None:
    print(op, a, b)
    vm = _get_vm()
    if op == "neg":
        expected = -a
        actual = vm.ll.call("spy_operator$f32_neg", float(a))
    else:
        py_op = _BIN_OPS[op]
        if op == "div" and b == 0:
            with pytest.raises(ZeroDivisionError):
                py_op(a, b)
            with pytest.raises(SPyError) as excinfo:
                vm.ll.call("spy_operator$f32_div", float(a), float(b))
            assert excinfo.value.etype == "W_ZeroDivisionError"
            return
        expected = py_op(a, b)
        actual = vm.ll.call(f"spy_operator$f32_{op}", float(a), float(b))
    if isinstance(expected, bool):
        assert expected == bool(actual)
    else:
        _assert_same_f32(expected, actual)
