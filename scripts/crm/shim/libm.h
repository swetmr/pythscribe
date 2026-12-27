/* C0 libm.h shim for musl round.c/roundf.c */
#include <float.h>
#include <stdint.h>
#include <math.h>
#define FORCE_EVAL(x) do { volatile __typeof__(x) __crm_v = (x); (void)__crm_v; } while (0)
