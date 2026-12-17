#ifndef SPY_LIBSPY_SIMD_H
#define SPY_LIBSPY_SIMD_H

/*
 * Elementwise operations on SIMD vectors (GNU `vector_size` types).
 *
 * The C backend emits `spy_simd_<fn>(args)` for the `simd.elementwise` irtag.
 * Clang has real vector builtins (`__builtin_elementwise_*`). GCC does not, so
 * for it (and for clang when SPY_SIMD_NO_BUILTINS is defined, which is how the
 * fallbacks are tested) we use a generic implementation: lane-wise masks and
 * blends for min/max/abs, and a per-lane loop over the scalar builtins for
 * sqrt/floor/ceil/trunc/roundeven/fma.
 *
 * All the macros are statement expressions evaluating each argument once. The
 * semantics are the same in both implementations:
 *
 *   - min/max: a NaN lane is ignored (the non-NaN operand wins, like fmin)
 *     (the result of min/max on -0.0 and +0.0 is unspecified: it depends on the CPU)
 *   - abs: on signed ints it wraps (abs(INT_MIN) == INT_MIN)
 *   - sqrt of a negative lane is NaN
 *   - rounding keeps the sign of zero; roundeven is half-to-even
 *   - fma(a, b, c) is a * b + c with a single rounding, like C's fma/fmaf. It
 *     does not depend on the compiler's -ffp-contract: only an explicit fma is
 *     fused. Without hardware FMA (no -mfma / -march) it is a call to libm,
 *     which is correct but slower than a multiplication and an addition.
 *
 * abs is split in `spy_simd_abs_int` and `spy_simd_abs_float`, because the
 * generic implementations are different (the backend knows which to use).
 *
 * The `simd.lanewise` irtag is different: `spy_simd_lanewise_<fn>(args)` calls
 * the scalar libm function on every lane, with any compiler (see the end of
 * the file). There is no vector builtin behind it.
 */

#include <math.h>

// number of lanes of a vector
#define _SPY_SIMD_LANES(v) ((int)(sizeof(v) / sizeof((v)[0])))

/*
 * Per-lane loop over a scalar function of the lane type: `F32` for float lanes,
 * `F64` for double lanes. Used by the gcc fallbacks of the elementwise functions
 * (with the compiler builtins) and by the lanewise functions (with libm).
 * Note: without -fno-math-errno, gcc may keep a call to libm for sqrt.
 */
#define _SPY_SIMD_LANEWISE1(x, F32, F64)                                       \
    ({                                                                         \
        __typeof__(x) _spy_x = (x);                                            \
        __typeof__(x) _spy_r = _spy_x;                                         \
        for (int _spy_i = 0; _spy_i < _SPY_SIMD_LANES(_spy_x); _spy_i++)       \
            _spy_r[_spy_i] =                                                   \
                _Generic((_spy_x)[0], float: F32, double: F64)(_spy_x[_spy_i]);\
        _spy_r;                                                                \
    })

// Same as _SPY_SIMD_LANEWISE1, for a scalar function with three arguments
#define _SPY_SIMD_LANEWISE3(x, y, z, F32, F64)                                 \
    ({                                                                         \
        __typeof__(x) _spy_x = (x);                                            \
        __typeof__(x) _spy_y = (y);                                            \
        __typeof__(x) _spy_z = (z);                                            \
        __typeof__(x) _spy_r = _spy_x;                                         \
        for (int _spy_i = 0; _spy_i < _SPY_SIMD_LANES(_spy_x); _spy_i++)       \
            _spy_r[_spy_i] = _Generic((_spy_x)[0], float: F32, double: F64)(   \
                _spy_x[_spy_i], _spy_y[_spy_i], _spy_z[_spy_i]);               \
        _spy_r;                                                                \
    })

#if defined(__clang__) && !defined(SPY_SIMD_NO_BUILTINS)

#define spy_simd_min(a, b) __builtin_elementwise_min((a), (b))
#define spy_simd_max(a, b) __builtin_elementwise_max((a), (b))
#define spy_simd_abs_int(x) __builtin_elementwise_abs((x))
#define spy_simd_abs_float(x) __builtin_elementwise_abs((x))
#define spy_simd_sqrt(x) __builtin_elementwise_sqrt((x))
#define spy_simd_floor(x) __builtin_elementwise_floor((x))
#define spy_simd_ceil(x) __builtin_elementwise_ceil((x))
#define spy_simd_trunc(x) __builtin_elementwise_trunc((x))
#define spy_simd_roundeven(x) __builtin_elementwise_roundeven((x))
#define spy_simd_fma(a, b, c) __builtin_elementwise_fma((a), (b), (c))

#else /* generic implementation (gcc) */

// Declare `M`, the signed int vector type with the same lane width as `x`
// (the type of a comparison mask). We cannot use __typeof__(x < x): for float
// vectors gcc gives an "opaque" type which cannot be initialized.
#define _SPY_SIMD_DEF_MASK(M, x)                                               \
    typedef __typeof__(_Generic((x)[0],                                        \
        signed char: (signed char)0, unsigned char: (signed char)0,            \
        short: (short)0, unsigned short: (short)0,                             \
        int: 0, unsigned int: 0,                                               \
        long: 0l, unsigned long: 0l,                                           \
        long long: 0ll, unsigned long long: 0ll,                               \
        float: 0, double: 0ll)) M##_lane;                                   \
    typedef M##_lane M __attribute__((vector_size(sizeof(x))))

// `b` wins where it is smaller than `a`, or where `a` is NaN. For integers
// `a != a` is always false, so the same code works for all the dtypes.
#define _SPY_SIMD_MINMAX(a, b, CMP)                                            \
    ({                                                                         \
        __typeof__(a) _spy_a = (a);                                            \
        __typeof__(a) _spy_b = (b);                                            \
        _SPY_SIMD_DEF_MASK(_spy_M, _spy_a);                                    \
        _spy_M _spy_m = (_spy_M)((_spy_b CMP _spy_a) | (_spy_a != _spy_a));    \
        (__typeof__(_spy_a))((_spy_m & (_spy_M)_spy_b) |                       \
                             (~_spy_m & (_spy_M)_spy_a));                      \
    })

#define spy_simd_min(a, b) _SPY_SIMD_MINMAX(a, b, <)
#define spy_simd_max(a, b) _SPY_SIMD_MINMAX(a, b, >)

// signed int abs: (x ^ s) - s, with s = x >> (bits - 1), computed on the
// unsigned vector so that abs(INT_MIN) wraps instead of being undefined
#define spy_simd_abs_int(x)                                                    \
    ({                                                                         \
        __typeof__(x) _spy_x = (x);                                            \
        typedef __typeof__(_Generic((_spy_x)[0],                               \
            signed char: (unsigned char)0,                                     \
            short: (unsigned short)0,                                          \
            int: 0u,                                                           \
            long: 0ul,                                                         \
            long long: 0ull)) _spy_ulane;                                      \
        typedef _spy_ulane _spy_U __attribute__((vector_size(sizeof(_spy_x))));\
        _spy_U _spy_ux = (_spy_U)_spy_x;                                       \
        _spy_U _spy_s = (_spy_U)(_spy_x >> (sizeof((_spy_x)[0]) * 8 - 1));     \
        (__typeof__(_spy_x))((_spy_ux ^ _spy_s) - _spy_s);                     \
    })

// float abs: clear the sign bit
#define spy_simd_abs_float(x)                                                  \
    ({                                                                         \
        __typeof__(x) _spy_x = (x);                                            \
        _SPY_SIMD_DEF_MASK(_spy_M, _spy_x);                                    \
        _spy_M_lane _spy_sign = (_spy_M_lane)(1ull << (sizeof(_spy_M_lane) * 8 - 1)); \
        (__typeof__(_spy_x))((_spy_M)_spy_x & ~_spy_sign);                     \
    })

#define spy_simd_sqrt(x) _SPY_SIMD_LANEWISE1(x, __builtin_sqrtf, __builtin_sqrt)
#define spy_simd_floor(x) _SPY_SIMD_LANEWISE1(x, __builtin_floorf, __builtin_floor)
#define spy_simd_ceil(x) _SPY_SIMD_LANEWISE1(x, __builtin_ceilf, __builtin_ceil)
#define spy_simd_trunc(x) _SPY_SIMD_LANEWISE1(x, __builtin_truncf, __builtin_trunc)
#define spy_simd_roundeven(x)                                                  \
    _SPY_SIMD_LANEWISE1(x, __builtin_roundevenf, __builtin_roundeven)
#define spy_simd_fma(a, b, c)                                                  \
    _SPY_SIMD_LANEWISE3(a, b, c, __builtin_fmaf, __builtin_fma)

#endif

/*
 * Lanewise functions: a loop calling the scalar libm function on every lane.
 */

/*
 * Unary lanewise functions: spy_simd_lanewise_<fn>(x), x a vector of float or
 * double. They call libm's `<fn>f` / `<fn>` on every lane, with C semantics: no
 * exception, NaN for a domain error (sin(inf), asin(2), log(-1)), -inf for
 * log(0), and the sign of zero is kept for sin/tan/asin/atan.
 * The f32 results are those of the C `<fn>f` of the platform: they are not
 * correctly rounded, and are not always equal to the f64 result rounded to f32.
 */
#define spy_simd_lanewise_sin(x) _SPY_SIMD_LANEWISE1(x, sinf, sin)
#define spy_simd_lanewise_cos(x) _SPY_SIMD_LANEWISE1(x, cosf, cos)
#define spy_simd_lanewise_tan(x) _SPY_SIMD_LANEWISE1(x, tanf, tan)
#define spy_simd_lanewise_asin(x) _SPY_SIMD_LANEWISE1(x, asinf, asin)
#define spy_simd_lanewise_acos(x) _SPY_SIMD_LANEWISE1(x, acosf, acos)
#define spy_simd_lanewise_atan(x) _SPY_SIMD_LANEWISE1(x, atanf, atan)
#define spy_simd_lanewise_exp(x) _SPY_SIMD_LANEWISE1(x, expf, exp)
#define spy_simd_lanewise_log(x) _SPY_SIMD_LANEWISE1(x, logf, log)
#define spy_simd_lanewise_log10(x) _SPY_SIMD_LANEWISE1(x, log10f, log10)

/*
 * spy_simd_lanewise_ldexp(x, e): x is a vector of float or double, e a vector
 * of ints with the same lane width (int32_t for float, int64_t for double).
 * libm takes an `int`, so the exponents are clamped first: for |e| >= 100000
 * the result is already inf or 0 (with the sign of x) for both float and double.
 */
#define _SPY_SIMD_EXP(e) ((int)((e) < -100000 ? -100000 : (e) > 100000 ? 100000 : (e)))

#define spy_simd_lanewise_ldexp(x, e)                                          \
    ({                                                                         \
        __typeof__(x) _spy_x = (x);                                            \
        __typeof__(e) _spy_e = (e);                                            \
        __typeof__(x) _spy_r = _spy_x;                                         \
        for (int _spy_i = 0; _spy_i < _SPY_SIMD_LANES(_spy_x); _spy_i++)       \
            _spy_r[_spy_i] = _Generic((_spy_x)[0], float: ldexpf, double: ldexp)( \
                _spy_x[_spy_i], _SPY_SIMD_EXP(_spy_e[_spy_i]));                \
        _spy_r;                                                                \
    })

#endif /* SPY_LIBSPY_SIMD_H */
