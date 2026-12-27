/* NC-C21 trio: an include-only root, a planted reachable fegetround() caller, a planted unreachable one. */
#include <fenv.h>
double cr_inc(double x) { return x * 2.0; }
static int helper(void) { return fegetround(); }
double cr_reach(double x) { return helper() == FE_UPWARD ? x + 1.0 : x; }
int never_called(void) { return fegetround(); }
double cr_unreach(double x) { return x - 1.0; }
