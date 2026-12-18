import math
from typing import TYPE_CHECKING

from spy.errors import SPyError
from spy.vm.primitive import W_F64, W_I32, W_I64, W_Bool
from spy.vm.registry import ModuleRegistry

if TYPE_CHECKING:
    from spy.vm.vm import SPyVM

MATH = ModuleRegistry("_math")


@MATH.builtin_func("__INIT__", color="blue")
def w_INIT(vm: "SPyVM") -> None:
    w_mod = vm.modules_w["_math"]
    w_mod.setattr("pi", vm.wrap(math.pi))
    w_mod.setattr("tau", vm.wrap(math.tau))
    w_mod.setattr("e", vm.wrap(math.e))


@MATH.builtin_func
def w_sqrt(vm: "SPyVM", w_x: W_F64) -> W_F64:
    x = vm.unwrap_f64(w_x)
    if x < 0:
        raise SPyError("W_ValueError", "math domain error")
    res = math.sqrt(x)
    return vm.wrap(res)


@MATH.builtin_func
def w_cos(vm: "SPyVM", w_x: W_F64) -> W_F64:
    x = vm.unwrap_f64(w_x)
    if math.isinf(x):
        raise SPyError("W_ValueError", "math domain error")
    res = math.cos(x)
    return vm.wrap(res)


@MATH.builtin_func
def w_sin(vm: "SPyVM", w_x: W_F64) -> W_F64:
    x = vm.unwrap_f64(w_x)
    if math.isinf(x):
        raise SPyError("W_ValueError", "math domain error")
    res = math.sin(x)
    return vm.wrap(res)


@MATH.builtin_func
def w_tan(vm: "SPyVM", w_x: W_F64) -> W_F64:
    x = vm.unwrap_f64(w_x)
    if math.isinf(x):
        raise SPyError("W_ValueError", "math domain error")
    res = math.tan(x)
    return vm.wrap(res)


@MATH.builtin_func
def w_log(vm: "SPyVM", w_x: W_F64) -> W_F64:
    x = vm.unwrap_f64(w_x)
    if x <= 0:
        raise SPyError("W_ValueError", "math domain error")
    res = math.log(x)
    return vm.wrap(res)


@MATH.builtin_func
def w_log10(vm: "SPyVM", w_x: W_F64) -> W_F64:
    x = vm.unwrap_f64(w_x)
    if x <= 0:
        raise SPyError("W_ValueError", "math domain error")
    res = math.log10(x)
    return vm.wrap(res)


@MATH.builtin_func
def w_exp(vm: "SPyVM", w_x: W_F64) -> W_F64:
    x = vm.unwrap_f64(w_x)
    try:
        res = math.exp(x)
    except OverflowError:
        raise SPyError("W_OverflowError", "math range error")
    return vm.wrap(res)


@MATH.builtin_func
def w_acos(vm: "SPyVM", w_x: W_F64) -> W_F64:
    x = vm.unwrap_f64(w_x)
    if x < -1.0 or x > 1.0:
        raise SPyError("W_ValueError", "math domain error")
    res = math.acos(x)
    return vm.wrap(res)


@MATH.builtin_func
def w_asin(vm: "SPyVM", w_x: W_F64) -> W_F64:
    x = vm.unwrap_f64(w_x)
    if x < -1.0 or x > 1.0:
        raise SPyError("W_ValueError", "math domain error")
    res = math.asin(x)
    return vm.wrap(res)


@MATH.builtin_func
def w_atan(vm: "SPyVM", w_x: W_F64) -> W_F64:
    x = vm.unwrap_f64(w_x)
    res = math.atan(x)
    return vm.wrap(res)


@MATH.builtin_func
def w_atan2(vm: "SPyVM", w_y: W_F64, w_x: W_F64) -> W_F64:
    y = vm.unwrap_f64(w_y)
    x = vm.unwrap_f64(w_x)
    res = math.atan2(y, x)
    return vm.wrap(res)


@MATH.builtin_func
def w_ceil(vm: "SPyVM", w_x: W_F64) -> W_F64:
    x = vm.unwrap_f64(w_x)
    res = math.ceil(x)
    return vm.wrap(float(res))


@MATH.builtin_func
def w_floor(vm: "SPyVM", w_x: W_F64) -> W_F64:
    x = vm.unwrap_f64(w_x)
    res = math.floor(x)
    return vm.wrap(float(res))


@MATH.builtin_func
def w_pow(vm: "SPyVM", w_x: W_F64, w_y: W_F64) -> W_F64:
    x = vm.unwrap_f64(w_x)
    y = vm.unwrap_f64(w_y)
    if x == 0.0 and y < 0.0:
        raise SPyError("W_ValueError", "math domain error")
    if x < 0.0 and math.isfinite(y) and y % 1.0 != 0.0:
        raise SPyError("W_ValueError", "math domain error")
    res = math.pow(x, y)
    return vm.wrap(res)


@MATH.builtin_func
def w_fabs(vm: "SPyVM", w_x: W_F64) -> W_F64:
    x = vm.unwrap_f64(w_x)
    res = math.fabs(x)
    return vm.wrap(res)


@MATH.builtin_func
def w_rint(vm: "SPyVM", w_x: W_F64) -> W_F64:
    """Round to the nearest integral value, ties to even, as a float."""
    x = vm.unwrap_f64(w_x)
    if math.isnan(x) or math.isinf(x):
        return vm.wrap(x)
    # keep the sign of zero, like C's rint
    return vm.wrap(math.copysign(float(round(x)), x))


@MATH.builtin_func
def w_trunc(vm: "SPyVM", w_x: W_F64) -> W_I64:
    x = vm.unwrap_f64(w_x)
    if math.isnan(x):
        raise SPyError("W_ValueError", "cannot convert float NaN to integer")
    if math.isinf(x):
        raise SPyError("W_OverflowError", "cannot convert float infinity to integer")
    res = math.trunc(x)
    if res < -(2**63) or res >= 2**63:
        raise SPyError("W_OverflowError", "cannot convert float to integer")
    return W_I64(res)


@MATH.builtin_func
def w_ldexp(vm: "SPyVM", w_x: W_F64, w_i: W_I32) -> W_F64:
    x = vm.unwrap_f64(w_x)
    i = vm.unwrap_i32(w_i)
    try:
        res = math.ldexp(x, i)
    except OverflowError:
        raise SPyError("W_OverflowError", "math range error")
    return vm.wrap(res)


@MATH.builtin_func
def w_copysign(vm: "SPyVM", w_x: W_F64, w_y: W_F64) -> W_F64:
    x = vm.unwrap_f64(w_x)
    y = vm.unwrap_f64(w_y)
    res = math.copysign(x, y)
    return vm.wrap(res)


@MATH.builtin_func
def w_fma(vm: "SPyVM", w_x: W_F64, w_y: W_F64, w_z: W_F64) -> W_F64:
    x = vm.unwrap_f64(w_x)
    y = vm.unwrap_f64(w_y)
    z = vm.unwrap_f64(w_z)
    res = math.fma(x, y, z)
    return vm.wrap(res)


@MATH.builtin_func
def w_isnan(vm: "SPyVM", w_x: W_F64) -> W_Bool:
    x = vm.unwrap_f64(w_x)
    return vm.wrap(math.isnan(x))


@MATH.builtin_func
def w_isinf(vm: "SPyVM", w_x: W_F64) -> W_Bool:
    x = vm.unwrap_f64(w_x)
    return vm.wrap(math.isinf(x))


@MATH.builtin_func
def w_isfinite(vm: "SPyVM", w_x: W_F64) -> W_Bool:
    x = vm.unwrap_f64(w_x)
    return vm.wrap(math.isfinite(x))
