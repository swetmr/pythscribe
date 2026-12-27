/* NC-C16 planted flag-dependent routine: branches on fetestexcept(FE_INEXACT) (the refused idiom). */
#include <fenv.h>
double cr_exp(double x) { volatile double y = x * 3.0; return fetestexcept(FE_INEXACT) ? y : y + 1.0; }
