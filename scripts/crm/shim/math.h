/* C0 freestanding math.h shim: the wasi sysroot headers #error on wasm32-unknown-unknown (finding F-HDR). */
#ifndef PYTHS_CRM_MATH_H
#define PYTHS_CRM_MATH_H
typedef double double_t;
typedef float float_t;
#define NAN (__builtin_nanf(""))
#define INFINITY (__builtin_inff())
#define HUGE_VAL (__builtin_huge_val())
#define HUGE_VALF (__builtin_huge_valf())
#define FP_NAN 0
#define FP_INFINITE 1
#define FP_ZERO 2
#define FP_SUBNORMAL 3
#define FP_NORMAL 4
#define fpclassify(x) __builtin_fpclassify(FP_NAN, FP_INFINITE, FP_NORMAL, FP_SUBNORMAL, FP_ZERO, x)
#define isnan(x) __builtin_isnan(x)
#define isinf(x) __builtin_isinf(x)
#define isfinite(x) __builtin_isfinite(x)
#define isnormal(x) __builtin_isnormal(x)
#define signbit(x) __builtin_signbit(x)
#define MATH_ERRNO 1
#define MATH_ERREXCEPT 2
#define math_errhandling 2
double fabs(double); float fabsf(float); double sqrt(double); float sqrtf(float);
double fma(double, double, double); float fmaf(float, float, float);
double copysign(double, double); float copysignf(float, float);
double floor(double); double ceil(double); double trunc(double); double rint(double); double nearbyint(double);
double round(double); double roundeven(double); float floorf(float); float ceilf(float); float truncf(float); float roundevenf(float); float rintf(float);
double scalbn(double, int); double ldexp(double, int); double frexp(double, int *);
double fmin(double, double); double fmax(double, double);
#endif
