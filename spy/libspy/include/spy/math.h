#ifndef SPY_MATH_H
#define SPY_MATH_H

#include <math.h>

#define spy__math$sqrt sqrt
#define spy__math$cos cos
#define spy__math$sin sin
#define spy__math$tan tan
#define spy__math$log log
#define spy__math$log10 log10
#define spy__math$exp exp
#define spy__math$acos acos
#define spy__math$asin asin
#define spy__math$atan atan
#define spy__math$atan2 atan2
#define spy__math$ceil ceil
#define spy__math$floor floor
#define spy__math$pow pow
#define spy__math$fabs fabs
#define spy__math$rint rint

// f32 variants, see src/math.c
float WASM_EXPORT(spy_math$f32_sin)(float x);
float WASM_EXPORT(spy_math$f32_cos)(float x);
float WASM_EXPORT(spy_math$f32_tan)(float x);
float WASM_EXPORT(spy_math$f32_asin)(float x);
float WASM_EXPORT(spy_math$f32_acos)(float x);
float WASM_EXPORT(spy_math$f32_atan)(float x);
float WASM_EXPORT(spy_math$f32_exp)(float x);
float WASM_EXPORT(spy_math$f32_log)(float x);
float WASM_EXPORT(spy_math$f32_log10)(float x);
float WASM_EXPORT(spy_math$f32_fma)(float x, float y, float z);

#endif /* SPY_MATH_H */
