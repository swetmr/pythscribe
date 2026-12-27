#include <fenv.h>
unsigned unit(void) { fexcept_t f = 7; fegetexceptflag(&f, FE_ALL_EXCEPT); return f; }
