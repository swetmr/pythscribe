/* PythScribe #534 C0 fenv shim (requirements §4.8): WASM has only round-to-nearest and no flags. */
#ifndef PYTHS_CRM_FENV_H
#define PYTHS_CRM_FENV_H
typedef unsigned int fenv_t;
typedef unsigned int fexcept_t;
#define FE_TONEAREST  0
#define FE_DOWNWARD   0x400
#define FE_UPWARD     0x800
#define FE_TOWARDZERO 0xc00
#define FE_INVALID    1
#define FE_DIVBYZERO  4
#define FE_OVERFLOW   8
#define FE_UNDERFLOW  16
#define FE_INEXACT    32
#define FE_ALL_EXCEPT 61
#ifndef CRM_SHIM_ROUND
#define CRM_SHIM_ROUND FE_TONEAREST
#endif
/* CRM_SHIM_FLAGS: the mutant-shim knob (NC-C16). Shipped value 0 = "no flag set". */
#ifndef CRM_SHIM_FLAGS
#define CRM_SHIM_FLAGS 0
#endif
static inline int fegetround(void) { return CRM_SHIM_ROUND; }
static inline int fetestexcept(int m) { return m & CRM_SHIM_FLAGS; }
static inline int fegetexceptflag(fexcept_t *p, int m) { *p = (fexcept_t)(m & CRM_SHIM_FLAGS); return 0; }
static inline int fesetexceptflag(const fexcept_t *p, int m) { (void)*p; (void)m; return 0; }
static inline int feclearexcept(int m) { (void)m; return 0; }
static inline int feraiseexcept(int m) { (void)m; return 0; }
static inline int feholdexcept(fenv_t *e) { *e = 0; return 0; }
static inline int feupdateenv(const fenv_t *e) { (void)e; return 0; }
static inline int fesetround(int r) { (void)r; return 0; }
#endif
