"""
A real 32-bit IEEE-754 float for the interpreter.

In contrast to `ctypes.c_float`, `float32` supports arithmetic, so we can just
write `x + y` in interpreter code and get exactly the value that would be
obtained in C (assuming C evaluates in strict f32, without extended precision
or FMA contraction).

Arithmetic is only defined between two `float32`: mixing with a Python `int` or
`float` is a TypeError, because it would silently compute in a wider type.
Comparisons with Python numbers are allowed (they are exact, no rounding
involved).

Warning: `float32(sqrt(float(f32_value)))` is correct: like `+ - * /`, `sqrt`
is correctly rounded in f64, and the double rounding to f32 is innocuous, so
the result is the same as C's `sqrtf`. However, this does NOT extend to other
math functions (`exp`, `log`, `sin`, `pow`, ...), for which rounding the f64
result is not guaranteed to match the C implementation of the f32 variant.
"""

import math
import struct
from typing import Any

_STRUCT_F32 = struct.Struct("<f")


def _round_to_f32(x: float) -> float:
    """
    Round a Python float (f64) to the nearest f32 (ties to even), as a Python
    float.
    """
    try:
        return _STRUCT_F32.unpack(_STRUCT_F32.pack(x))[0]  # type: ignore[no-any-return]
    except OverflowError:
        # struct refuses finite values that round to infinity; C gives +-inf
        return math.copysign(math.inf, x)


def _int_to_f32(n: int) -> float:
    """
    Round an int to the nearest f32. `float(n)` alone would round twice
    (int -> f64 -> f32), which can give a different result for |n| > 2**53.
    Instead, we first reduce |n| to 53 bits with "round to odd" (if any dropped
    bit is set, the lowest kept bit is forced to 1). This is exact in f64, and
    the final rounding to f32 is then correct.
    """
    if n.bit_length() > 128:
        return math.copysign(math.inf, n)
    sign = -1 if n < 0 else 1
    m = abs(n)
    shift = m.bit_length() - 53
    if shift > 0:
        sticky = 1 if m & ((1 << shift) - 1) else 0
        m = ((m >> shift) | sticky) << shift
    return _round_to_f32(sign * float(m))


class float32:
    """
    Immutable f32 value. `float(x)` gives the exact value as a Python float.

    `+`, `-`, `*`, `/` are computed in f64 and rounded once to f32. This is
    exactly the correctly rounded f32 result, because f64 has more than
    2 * 24 + 2 bits of precision (so the double rounding is innocuous).

    See Figueroa (1995, https://doi.org/10.1145/221332.221334).
    """

    __slots__ = ("_x",)
    _x: float

    def __init__(self, x: "float | int | float32" = 0.0) -> None:
        if isinstance(x, float32):
            r = x._x
        elif isinstance(x, int):
            r = _int_to_f32(x)
        else:
            r = _round_to_f32(float(x))
        object.__setattr__(self, "_x", r)

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError("float32 is immutable")

    def __float__(self) -> float:
        return self._x

    def __repr__(self) -> str:
        return f"float32({self._x!r})"

    def __hash__(self) -> int:
        return hash(self._x)

    def __bool__(self) -> bool:
        return self._x != 0.0

    # arithmetic: only between two float32

    def __add__(self, other: Any) -> "float32":
        if not isinstance(other, float32):
            return NotImplemented
        return float32(self._x + other._x)

    def __sub__(self, other: Any) -> "float32":
        if not isinstance(other, float32):
            return NotImplemented
        return float32(self._x - other._x)

    def __mul__(self, other: Any) -> "float32":
        if not isinstance(other, float32):
            return NotImplemented
        return float32(self._x * other._x)

    def __truediv__(self, other: Any) -> "float32":
        # like Python floats, raises ZeroDivisionError when other == 0
        if not isinstance(other, float32):
            return NotImplemented
        return float32(self._x / other._x)

    def __neg__(self) -> "float32":
        return float32(-self._x)

    def __pos__(self) -> "float32":
        return self

    def __abs__(self) -> "float32":
        return float32(abs(self._x))

    # comparisons: exact, so Python numbers are accepted too

    def __eq__(self, other: object) -> bool:
        if isinstance(other, float32):
            return self._x == other._x
        if isinstance(other, (int, float)):
            return self._x == other
        return NotImplemented

    def __ne__(self, other: object) -> bool:
        if isinstance(other, float32):
            return self._x != other._x
        if isinstance(other, (int, float)):
            return self._x != other
        return NotImplemented

    def __lt__(self, other: Any) -> bool:
        if isinstance(other, float32):
            return self._x < other._x
        if isinstance(other, (int, float)):
            return self._x < other
        return NotImplemented

    def __le__(self, other: Any) -> bool:
        if isinstance(other, float32):
            return self._x <= other._x
        if isinstance(other, (int, float)):
            return self._x <= other
        return NotImplemented

    def __gt__(self, other: Any) -> bool:
        if isinstance(other, float32):
            return self._x > other._x
        if isinstance(other, (int, float)):
            return self._x > other
        return NotImplemented

    def __ge__(self, other: Any) -> bool:
        if isinstance(other, float32):
            return self._x >= other._x
        if isinstance(other, (int, float)):
            return self._x >= other
        return NotImplemented
