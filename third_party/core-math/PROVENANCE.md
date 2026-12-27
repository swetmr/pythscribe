# CORE-MATH — provenance (#534, requirements §4.7 / §4.8)

The correctly rounded routines that PythScribe compiles INTO emitted WebAssembly modules. They are
vendored UNMODIFIED from upstream; the gate `crm-source-provenance` hashes every file below against
this table and `third_party/vendored.json` (a comment-only edit is RED, NC-C14).

## Pin

| item | value |
|---|---|
| upstream | https://gitlab.inria.fr/core-math/core-math |
| commit | `708e86ef634414431070336099bb5745f061dc21` (2026-09-23, "[pow] avoid spurious underflow") |
| layout | the upstream per-function layout (`log/dint.h` and `log10/dint.h` are different files) |
| licence | MIT (`LICENSE`, verbatim); every vendored file carries its own MIT header and copyright line |
| line endings | the UPSTREAM bytes (LF). `.gitattributes` marks the tree `-text`: a Windows `core.autocrlf=true` checkout would otherwise rewrite them, and every hash below would go RED (finding F-CRLF: the C0 survey hashes in `specs/24-09-26-lib-cr-wasm-math/witnesses/out_coremath_pin_survey.txt` were taken over a CRLF-converted clone and are NOT the upstream bytes) |

## Files (sha256 of the vendored bytes)

| file | sha256 |
|---|---|
| `LICENSE` | `81830875362f4d477637de58eecd6d458db108cc90c40904fca3694807b86de3` |
| `src/binary32/pow/powf.c` | `c9b5f74aeb91fae7dd4f850be349359918cc2e55c3fc7dd7324806be4a92d492` |
| `src/binary64/acos/acos.c` | `ecd6173837214367f0140c038c615a4f37d27795c0cc74e16bdaa59f7df8cff1` |
| `src/binary64/asin/asin.c` | `08c4d31ad429e4aac3cc1adf9dbc6e31d59b6ff997626fbfcd3b60ebe2cbffe8` |
| `src/binary64/atan/atan.c` | `2d62a4d780f233fd0460b8e6076880fcb9d2f55280ead5799180983b6b77c863` |
| `src/binary64/atan2/atan2.c` | `404b0db90e536f8248101544d0fcad9141fd76b2a6cc3d189dd80dbfc865bd91` |
| `src/binary64/atan2/tint.h` | `41264d54812a8ce2b3f8ca4c8c033094df7cbf2d214da1c7555783328171b921` |
| `src/binary64/cos/cos.c` | `04bffbc8b483c886f78f2c9ab3f2a1ca318dda78ab637a2983a4a9d82374e9d9` |
| `src/binary64/exp/exp.c` | `024b63b3433b455be57a6523f3acf3c82e7db1edf2cee414dc03d01be4359c63` |
| `src/binary64/log/dint.h` | `0da80a15d311bb1e550035f98edc2266ef31828cd423aec3a2e4507d2dad5e0e` |
| `src/binary64/log/log.c` | `5f923601d1d0aab2e42136f5432794ecfcf4c23568f273ad8d32921bd1832bcf` |
| `src/binary64/log10/dint.h` | `3bdfe6175e6d107506badbaf3f6cd1005165bee4e601827d1f1da2560f84d264` |
| `src/binary64/log10/log10.c` | `a83f2e651a55ee707876b0ba60094475c77028d785de30cb304b8d8a446e5ef0` |
| `src/binary64/log2/log2.c` | `b06b3c6ce071ad4298bc584f8087cbf9970b774bdab222ee05a08bbfc9a6f4a2` |
| `src/binary64/pow/dint.h` | `c62a9788d872c314c743a821602d6819e5c13113b70f6d4a5d0076695dc413ef` |
| `src/binary64/pow/pow.c` | `abec16a142154d9de8ea9e14f333c335ecc69f7b3106d66dc573a84e1a15a95c` |
| `src/binary64/pow/pow.h` | `b7c21d4cf273c09e5d0d347907832de6013d18199bdf67f532132567dd9fcb0c` |
| `src/binary64/pow/qint.h` | `32de9c10388056e2294339e3302c3695cdf4abc87ca790ad48917d9794bfb6e4` |
| `src/binary64/sin/sin.c` | `e97d6d5a88119a6a5a2d12df624cdbac7969eefb15898d959965f932e391200c` |
| `src/binary64/tan/tan.c` | `dd662b7af88a86d85e01b88c57f9df4b6019ddfd02120ca381b5ba42283987ae` |

## Upstream correctness status at the pin (requirements §3.1)

Every vendored routine's file header states that it is correctly rounded ("Correctly rounded
exponential function for binary64 values", "Correctly-rounded power function for two binary64
values", …); none is marked as unproven or as not yet exhaustively checked at the pin. PythScribe
claims ONLY (TRUST): the compiled WebAssembly routines equal the correctly rounded reference on the
committed corpus on every host, and the blob is reproducibly derived from these pinned sources.
WebAssembly has round-to-nearest-even only; the routines' directed-rounding arms are dead code here.

## Toolchain and recipe

The recipe is `scripts/crm/recipe.json` (the ONE authority; `scripts/crm/build_crm_blob.py` reads it).

| item | value |
|---|---|
| toolchain | wasi-sdk-34 (`wasi-sdk-34.0-x86_64-windows.tar.gz`, sha256 `cccb5c323a9b34f0349a9b09e8804a0a7632c68c3310f4b5f437ed57d7e71d8f`): clang 23.1.0-rc3, llvm-project `895aa2c896ada719451be2e3673c83da8ddf1141` (user decision Q6, kept 2026-10-20). Only clang, wasm-ld, llvm-objcopy, llvm-nm and llvm-ar are used; no sysroot file and no prebuilt archive is ever linked |
| compile | `--target=wasm32-unknown-unknown -O2 -ffp-contract=off -fno-fast-math -mcpu=mvp -mno-nontrapping-fptoint -mno-sign-ext -mno-bulk-memory -mno-bulk-memory-opt -mno-call-indirect-overlong -mno-multivalue -mno-reference-types -mno-simd128 -ffunction-sections -fdata-sections -fsanitize=float-cast-overflow -fsanitize-trap=float-cast-overflow -I scripts/crm/shim`; musl / compiler-rt / the stub also `-fno-builtin`; the trig unit's three TUs also `-flto -fmerge-all-constants` |
| link | `wasm-ld --gc-sections --no-entry --import-memory --stack-first -z stack-size=STACK_TOP --global-base=<unit base> --export=cr_<f>…` (no `-nostdlib`: F-NOSTDLIB) |
| strip | `llvm-objcopy --remove-section=producers --remove-section=target_features` (the `name` section is KEPT; the attribution reads it; the splicer never copies it) |
| not passed | `-DCORE_MATH_SUPPORT_ERRNO`, `-frounding-math`, `-ffp-exception-behavior=…`, `-fno-builtin-fma`, `-g` |

### Recipe findings from C0, applied in C1

| id | finding | resolution |
|---|---|---|
| F-HDR | the wasi sysroot headers `#error` on `wasm32-unknown-unknown` | a freestanding shim set `scripts/crm/shim/{fenv,math,errno,stdio,stdlib,inttypes,libm}.h` plus clang's own `stdint.h`/`float.h`/`limits.h`/`stdbool.h`; NO sysroot header is used (requirements §4.8's "the pinned sysroot's include/" is superseded) |
| F-PRAGMA | clang 23 IGNORES `#pragma STDC FENV_ACCESS ON` on wasm32 (`-Wignored-pragmas`: not supported on this target) in musl `fma.c` and in every CORE-MATH TU | value-neutral (WebAssembly has round-to-nearest only and no flags); requirements §4.8's "clang honours it … changes bytes" is withdrawn: the pragma changes NO byte on this target. The warning is recorded in the build log |
| F-NOSTDLIB | `wasm-ld` rejects `-nostdlib` (a driver flag) | dropped; `wasm-ld` links nothing implicitly, so every symbol still comes from a vendored object or the link fails on an undefined symbol |
| F-UNDEF | the first link named `round`, `roundf`, `fmax`, `fmin`, and `printf`/`puts`/`exit` (the "unexpected worst case, please report" diagnostics of `pow.c` and `atan2.c`); no `__ubsan_*` | `round`, `roundf`, `fmax`, `fmin` are vendored from musl v1.2.5. The diagnostic `printf`/`puts`/`exit` are linked as TRAP STUBS (`scripts/crm/crm_diag_stub.c`: each is `__builtin_trap()`, i.e. `unreachable`), user decision Q8 = (a) and the minimal safe resolution: a CORE-MATH internal failure is LOUD, the vendored sources stay unmodified and these hashes unchanged. The final link has no undefined symbol |
| F-TF | with `-mcpu=mvp` wasm-ld emits no `target_features` section, so stripping it is a no-op | kept in the recipe (belt), and the feature scan asserts the absence of both sections |
| F-DEDUPE | `sin`, `cos` and `tan` carry six byte-identical data tables (C0 §2.2); an absolute-address table cannot be deduplicated at SPLICE time without relocations (S2) | user decision Q2 = yes: the three TUs are compiled `-flto -fmerge-all-constants` and linked as ONE unit `trig` (exports `cr_sin`, `cr_cos`, `cr_tan`); LLVM's ConstantMerge keeps one copy of each identical table. The unit's data is 25,424 B instead of 71,674 B for three separate links |
| F-CRLF | see Pin above | the tree is `-text` in `.gitattributes`; the hashes are the upstream LF bytes |

## Audit (i): the `fenv` classification and the flag→value data flow

Derived at TEST time by `scripts/crm/fenv_readers.py` (a call-graph reachability from each `cr_<f>`
over clang's -O0 IR with the recipe's target flags; never a text grep: the shim's `static inline`
definitions are in every TU's text). The gate `crm-flag-independence` asserts this table MATCHES the
derivation (a routine in a derived set without an entry here, or an entry for a routine not in it,
is RED).

<!-- fenv-classification: the lines below are machine-read by test_crm_flag_independence.py -->
| routine | rounding-mode reads | flag reads | flag writes |
|---|---|---|---|
| exp | - | - | feraiseexcept |
| log | - | - | - |
| log2 | - | - | - |
| log10 | - | - | - |
| sin | fegetround | - | - |
| cos | fegetround | - | - |
| tan | fegetround | - | - |
| asin | - | - | - |
| acos | - | - | - |
| atan | - | - | - |
| atan2 | - | fegetexceptflag,feholdexcept,fetestexcept,feupdateenv | feclearexcept,fesetexceptflag |
| pow | fegetround | fegetexceptflag | feraiseexcept,fesetexceptflag |
| powf | - | fegetexceptflag | fesetexceptflag |
<!-- /fenv-classification -->

Derived sets at the pin: **rounding-mode readers `sin cos tan pow`**, **flag readers `atan2 pow powf`**,
flag-writes-only `exp`. Note: requirements §3.1 lists `powf.c:500` as a rounding-mode read; that read
is inside `#ifdef CORE_MATH_SUPPORT_ERRNO` (`powf.c:492–507`), which the recipe never defines, so it is
not compiled and not reachable: `powf` is NOT a rounding-mode reader at this pin (the derivation is the
authority, as §3.1 requires).

The flag→value data-flow trace of every flag READ (requirements §4.8). The shim answers every read
with "no flag set" (`fetestexcept → 0`; `fegetexceptflag` WRITES `*flagp = 0`; `feholdexcept`
writes `*envp = 0`); the trace shows no read reaches a returned value:

- **atan2** (`atan2_accurate`, `atan2.c:200–394`): `overflow = fetestexcept(FE_OVERFLOW)` (:206),
  `inexact = fetestexcept(FE_INEXACT)` (:216) and `underflow = x > 0 && (fetestexcept(FE_UNDERFLOW) ||
  (!inexact && …))` (:220) inside `feholdexcept(&env)` … `feupdateenv(&env)`. `underflow` flows only
  into `errno = ERANGE` (every use is under `#ifdef CORE_MATH_SUPPORT_ERRNO`: :229, :248, :261, :389)
  and into `if (!underflow) feclearexcept(FE_UNDERFLOW)` (:387); `overflow` only into
  `if (!overflow) feclearexcept(FE_OVERFLOW)` (:385); `inexact` only into `underflow`. The returned
  `t`, `fma(t, -0x1p-54, t)`, `res` and `tint_tod(...)` never read them. `fegetexceptflag(&flag,
  FE_UNDERFLOW)` / `fesetexceptflag(&flag, FE_UNDERFLOW)` (:558/:560) save and restore the flag around
  a computation; `flag` is not used otherwise. VALUE-NEUTRAL.
- **pow** (`cr_pow`, `pow.c:1721–1773`): `FLAG_T flag = get_flag()` (:1721; `get_flag` is the non-x86
  arm `pow.c:90–99`, `fegetexceptflag(&flag, FE_INEXACT)`), restored by `set_flag(flag)` at :1757 (the
  spurious-underflow path) and :1773 (`if (exact) set_flag(flag)`); `flag` is used for nothing else.
  The shim's `*p = 0` write keeps `flag` initialised (no uninitialised read). VALUE-NEUTRAL.
- **powf** (`cr_powf`, `powf.c:331–621`): `volatile FLAG_T flag = get_flag()` (:331; `powf.c:158–167`),
  passed to `as_powf_accurate2(..., flag)` and restored by `set_flag(flag)` at :621 (`if (is_exact)`);
  used for nothing else. VALUE-NEUTRAL.

No routine uses a flag read as an exact-case decision (the refused "was the fast path exact?" idiom).
The behavioural backing is `crm-flag-independence` (NC-C16): the blob rebuilt with the shim answering
ALL flags set and each single flag gives byte-identical modules or bit-identical corpus results.

## Audit (ii): the double→integer cast sites (requirements §5 H8)

Route A (user decision Q5): every TU is compiled with the float-cast-overflow sanitizer in TRAP mode,
so an out-of-range or NaN cast is a loud `unreachable` on every host, never LLVM's silent `INT_MIN`
substitute (`crm-cast-trap`). The bound below is the argument that the trap is UNREACHABLE on valid
inputs; a wrong bound fails LOUD on the H8 corpus rows instead of shipping a wrong value. The sites
are every `fptosi`/`fptoui` that survives -O2 (C0 `evidence/cast_sites.txt`, 16 sites).

| site | cast | dominating bound |
|---|---|---|
| `exp.c:388` (`cr_exp`) | `i64 jt = t`, `t = roundeven(x·2^12/ln2)` | the early exits at `exp.c:360–386` return for `x ≥ 0x1.62e42fefa39fp+9` and `x ≤ -0x1.74910d52d3052p+9`, so `|x| < 746` and `|t| < 746·5909 < 2^23` |
| `exp.c:311` (`as_exp_accurate`) | the same `i64 jt = t` | called only from `cr_exp` after the same exits (and returns early for `|x| < 2^-54`); `|t| < 2^23` |
| `sin.c:1754` (`reduce_fast`) | `i = floor(h·2^11)` returned as `int` | `|h| < 1` (`set_dd` ensures `|h| < 1`, comment at :1751), so `|i| ≤ 2^11` |
| `cos.c:1742` (`reduce_fast`) | the same | `|h| < 1`, `|i| ≤ 2^11` |
| `tan.c:1881` (`reduce_fast`) | the same | `|h| < 1`, `|i| ≤ 2^11` |
| `asin.c:240` | `int64_t j = jd`, `jd = roundeven(128·x²)` | on the `|x| ≤ 0.5` arm `jd = roundeven(128·x²) ≤ 32`; on the `|x| > 0.5` arm (`asin.c:205–219`) `jd` is computed from `t = (1−|x|)/2 ≤ 1/4`, so `0 ≤ jd ≤ 64` on both |
| `asin.c:269` | `int64_t jf = roundeven(|phi|·64/π)` | `phi` is an angle in `[0, π/2]` (`asin` of `|x| ≤ 1`), so `0 ≤ jf ≤ 32` |
| `acos.c:281` | `int64_t j = jd` | as `asin.c:240`: `0 ≤ jd ≤ 64` on both arms |
| `acos.c:315` | `int jf = roundeven(|phi − π/2|·64/π)` | `phi ∈ [0, π]`, so `0 ≤ jf ≤ 32` |
| `pow.c:1036` (`exp_1`) | `int64_t K = k` | `k = roundeven(r·2^12/ln2)` with `r` the log of the result; the over/underflow exits of `cr_pow` bound `|r| < 1100·ln2`, so `|k| < 2^23` ("k is an integer, this is just a conversion", :1035) |
| `pow.c:1248` (`exact_pow`) | `int64_t g = (int64_t) G`, `G = E·y` | `exact_pow`'s precondition (`pow.c:1218–1225`, called from :1898 only under it): `y` is an integer in `[2, 34]` or `y = 2^F·n` with `−5 ≤ F < 0`, `3 ≤ n ≤ 34`; `|E| ≤ 1074`, so `|G| < 2^16` |
| `pow.c:1400` (`is_exact`) | `int y_int = (int) y` | immediately preceded by `if (y < 0 || 33 < y) return 0` and the `y` integer test, so `2 ≤ y ≤ 33` |
| `pow.c:1468` (`is_exact`) | `m = (uint64_t) s`, `s = round(sqrt(m))` | `m < 2^53` (an odd significand), so `0 ≤ s ≤ 2^27` |
| `pow.c:1708` (`cr_pow`) | `(int64_t) y & 0x1` | guarded by `__builtin_fabs(y) >= 0x1p53 ? 0 : …` on the same line: `|y| < 2^53` |
| `powf.c:472` | `int64_t il = ia` | `ia` is a table index computed from `x`'s significand bits (`ia ≤ 2^8`) |
| `powf.c:549` | `(int64_t) ee`, `ee = roundeven(eh)` | `eh ≈ y·log2|x|` after `cr_powf`'s over/underflow exits, so `|ee| ≤ 151` |

The H8 rows of the corpus (`pow`/`powf` with `|y| ≥ 2^31, 2^53, 2^63, 2^1000`; `sin`/`cos`/`tan` with
`|x| ≥ 2^63, 2^1000`) drive every bound above to its extreme; with the trap they are a real
observation. Re-do this audit at every pin bump.

## The blob

The committed blob is `crates/pyths_codegen_wasm/src/crm/blob/*.wasm` with `SHA256SUMS`, and the
layout map `crates/pyths_codegen_wasm/src/crm/layout.json`; `crm-blob-reproducible` rebuilds them and
byte-compares (the current digests are in `SHA256SUMS`, which this file does not duplicate so that a
layout change never needs a hand edit here).
