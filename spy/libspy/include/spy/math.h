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

#endif /* SPY_MATH_H */
