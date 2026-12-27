# musl — provenance (#534, requirements §4.7)

The libc math helpers the CORE-MATH routines call. WebAssembly MVP has no scalar fused multiply-add,
so every CORE-MATH `fma` lowers to a libcall that MUST be correctly rounded (H1): musl's integer
`fma` is. Vendored UNMODIFIED; compiled from source with the blob recipe plus `-fno-builtin`.

| item | value |
|---|---|
| upstream | https://git.musl-libc.org/cgit/musl |
| tag | `v1.2.5` |
| licence | MIT (`COPYRIGHT`, verbatim). The vendored `.c` files carry no per-file header, so their notice is the component's `COPYRIGHT` (requirements §4.7, headerless fallback) |
| symbols | `fma`, `scalbn`, `round`, `roundf`, `fmax`, `fmin` (the C0 link's undefined-symbol report, F-UNDEF) |

| file | upstream path | sha256 |
|---|---|---|
| `COPYRIGHT` | `COPYRIGHT` | `f9bc4423732350eb0b3f7ed7e91d530298476f8fec0c6c427a1c04ade22655af` |
| `src/math/fma.c` | `src/math/fma.c` | `f15e2db8c727f6cb3886dbc8817bebfcd7afff155b284be409fb961e0b985894` |
| `src/math/scalbn.c` | `src/math/scalbn.c` | `a2e766283ed30c2b30c71e01dbdabef58faf92cc9aa84a01c1ce1069b6625696` |
| `src/math/round.c` | `src/math/round.c` | `2349e599e99052603794087193725d28180b5d3466d43d6e6e1b254627bf37ae` |
| `src/math/roundf.c` | `src/math/roundf.c` | `3f8cc14771a866a06184a3d9d654f63de9a077316a4905aae19884cc9b292d2e` |
| `src/math/fmax.c` | `src/math/fmax.c` | `70d8ee2a5c78bf10a45a5e39ab346a9527867cfc16246d162e07c39d29e77c1f` |
| `src/math/fmin.c` | `src/math/fmin.c` | `8f174565b041802c3ee1b141caf2c7240b4ed5f45e920caec11c1585682199a4` |
| `shim/atomic.h` | lines 297–316 of `src/internal/atomic.h` (the generic `a_clz_64`), verbatim, under a 3-line header | `3732c9d118f29ebe8b2a6407787c2565feba60907f937e2816e41d6c531e7a6a` |

`fma.c` includes `"atomic.h"` only for `a_clz_64`; the shim replaces musl's full `atomic.h`. `round.c`
and `roundf.c` include musl's internal `"libm.h"` for `FORCE_EVAL`; the blob uses the first-party shim
`scripts/crm/shim/libm.h` (component `pythscribe-crm-shim`), which defines `FORCE_EVAL` as a `volatile`
store, the same semantics. `fma.c`'s `#pragma STDC FENV_ACCESS ON` is IGNORED by clang 23 on wasm32
(finding F-PRAGMA): value-neutral, no byte effect.
