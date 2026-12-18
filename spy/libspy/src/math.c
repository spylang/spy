#include "spy.h"

/*
 * The f32 variants of the libm functions, exported to WASM so that the
 * interpreter can call exactly the C function (`sinf`, ...) that the C backend
 * calls. Computing in f64 and rounding to f32 would not give the same result.
 */

float
spy_math$f32_sin(float x) {
    return sinf(x);
}

float
spy_math$f32_cos(float x) {
    return cosf(x);
}

float
spy_math$f32_tan(float x) {
    return tanf(x);
}

float
spy_math$f32_asin(float x) {
    return asinf(x);
}

float
spy_math$f32_acos(float x) {
    return acosf(x);
}

float
spy_math$f32_atan(float x) {
    return atanf(x);
}

float
spy_math$f32_exp(float x) {
    return expf(x);
}

float
spy_math$f32_log(float x) {
    return logf(x);
}

float
spy_math$f32_log10(float x) {
    return log10f(x);
}

float
spy_math$f32_fma(float x, float y, float z) {
    return fmaf(x, y, z);
}
