/* C0 finding F-DIAG: pow.c and atan2.c reference printf/puts/exit on their "unexpected worst case" diagnostic
   paths. No stdio is vendored; these stubs TRAP (unreachable), so a CORE-MATH internal failure is loud. */
int printf(const char *f, ...) { (void)f; __builtin_trap(); }
int puts(const char *s) { (void)s; __builtin_trap(); }
_Noreturn void exit(int c) { (void)c; __builtin_trap(); }
