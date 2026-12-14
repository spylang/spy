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
#define spy__math$cos cos
#define spy__math$sin sin
#define spy__math$tan tan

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

#define spy__math$exp exp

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

#endif /* SPY_MATH_H */
