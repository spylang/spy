#ifndef SPY_MATH_H
#define SPY_MATH_H

#include <math.h>

#include "spy/debug.h"

static inline double
spy__math$sqrt(double x) {
    if (x < 0) {
        spy_panic("ValueError", "math domain error", __FILE__, __LINE__);
    }
    return sqrt(x);
}
static inline double
spy__math$cos(double x) {
    if (isinf(x)) {
        spy_panic("ValueError", "math domain error", __FILE__, __LINE__);
    }
    return cos(x);
}

static inline double
spy__math$sin(double x) {
    if (isinf(x)) {
        spy_panic("ValueError", "math domain error", __FILE__, __LINE__);
    }
    return sin(x);
}

static inline double
spy__math$tan(double x) {
    if (isinf(x)) {
        spy_panic("ValueError", "math domain error", __FILE__, __LINE__);
    }
    return tan(x);
}

static inline double
spy__math$log(double x) {
    if (x <= 0) {
        spy_panic("ValueError", "math domain error", __FILE__, __LINE__);
    }
    return log(x);
}

static inline double
spy__math$log10(double x) {
    if (x <= 0) {
        spy_panic("ValueError", "math domain error", __FILE__, __LINE__);
    }
    return log10(x);
}

static inline double
spy__math$exp(double x) {
    double res = exp(x);
    if (isinf(res) && isfinite(x)) {
        spy_panic("OverflowError", "math range error", __FILE__, __LINE__);
    }
    return res;
}

static inline double
spy__math$acos(double x) {
    if (x < -1.0 || x > 1.0) {
        spy_panic("ValueError", "math domain error", __FILE__, __LINE__);
    }
    return acos(x);
}

static inline double
spy__math$asin(double x) {
    if (x < -1.0 || x > 1.0) {
        spy_panic("ValueError", "math domain error", __FILE__, __LINE__);
    }
    return asin(x);
}

#define spy__math$atan atan
#define spy__math$atan2 atan2
#define spy__math$ceil ceil
#define spy__math$floor floor

static inline double
spy__math$pow(double x, double y) {
    if (x == 0.0 && y < 0.0) {
        spy_panic("ValueError", "math domain error", __FILE__, __LINE__);
    }
    if (x < 0.0 && isfinite(y) && y != trunc(y)) {
        spy_panic("ValueError", "math domain error", __FILE__, __LINE__);
    }
    return pow(x, y);
}

#define spy__math$fabs fabs
#define spy__math$rint rint
#define spy__math$copysign copysign
#define spy__math$fma fma

static inline int64_t
spy__math$trunc(double x) {
    if (isnan(x)) {
        spy_panic("ValueError", "cannot convert float NaN to integer", __FILE__, __LINE__);
    }
    if (isinf(x)) {
        spy_panic("OverflowError", "cannot convert float infinity to integer", __FILE__, __LINE__);
    }
    double t = trunc(x);
    if (t < -9223372036854775808.0 || t >= 9223372036854775808.0) {
        spy_panic("OverflowError", "cannot convert float to integer", __FILE__, __LINE__);
    }
    return (int64_t)t;
}

static inline double
spy__math$ldexp(double x, int32_t i) {
    double res = ldexp(x, (int)i);
    if (isinf(res) && isfinite(x)) {
        spy_panic("OverflowError", "math range error", __FILE__, __LINE__);
    }
    return res;
}

static inline bool
spy__math$isnan(double x) {
    return isnan(x);
}

static inline bool
spy__math$isinf(double x) {
    return isinf(x);
}

static inline bool
spy__math$isfinite(double x) {
    return isfinite(x);
}

#endif /* SPY_MATH_H */
