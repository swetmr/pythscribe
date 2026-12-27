# Provenance — vendored Rust core `flt2dec` (A.4 A4-F, decision Q2)

| item | value |
|---|---|
| upstream | `rust-lang/rust` `library/core/src/num/{bignum.rs, diy_float.rs, flt2dec/estimator.rs, flt2dec/strategy/dragon.rs, flt2dec/strategy/grisu.rs}` and the `MAX_SIG_DIGITS` / `round_up` items of `flt2dec/mod.rs` |
| version | the rust-src component of the pinned toolchain `rustc 1.94.0 (4a4ef493e 2026-03-02)` (`scripts/crm/recipe.json` `rust_toolchain`); upstream sha256 of every file in `UPSTREAM_SHA256.json` |
| licence | MIT OR Apache-2.0 (the Rust Project Developers); the notices are the `rust-core` component's (`third_party/rust-core/LICENSE-MIT`, `COPYRIGHT-library.txt`), shipped in the object-form notices of every module that splices the `num` unit (`crates/pyths_codegen_wasm/src/crm/notices_num.txt`) |
| generator | `scripts/vendor_flt2dec.py` (`--check` byte-compares a fresh vendoring) |
| first-party | `mod.rs` only: the f64 decoder (a transliteration of `flt2dec/decoder.rs` + `RawFloat::integer_decode` for `f64`) and the two entry points |

## Why vendored

`core::fmt` reaches these algorithms only through `&mut dyn fmt::Write` (an indirect call + a function table), which the
#534 splice mechanism's S4 invariant refuses. The algorithms themselves are `#[unstable]` (`core_private_bignum`,
`flt2dec`) and not reachable on stable Rust. Compiling the pinned toolchain's own source keeps the digit generation
"Rust core's exact algorithms" (decision Q2) with no indirect call.

## The edits (mechanical; no algorithm line changes)

1. `#![unstable(..)]` attributes removed.
2. `crate::num::…` paths rewritten to this module (`crate::flt2dec::…`); `crate::{cmp, mem, option, clone}` to `core::…`.
3. `u32::carrying_mul_add` (unstable) in `bignum.rs`'s `full_mul_add` → the same exact widening arithmetic in the
   double-width type (`(self as $bigty) * (other as $bigty) + other2 + carry`, split into `(lo, hi)`).
4. `u64::widening_mul` (unstable) in `diy_float.rs`'s `Fp::mul` → the exact `u128` product split into `(lo, hi)`.
5. The `UseCloned` / `Debug` impls of the bignum and the test-only `Big8x3` removed (unused; `Debug` would pull in
   `core::fmt`).

Symbol attribution: `scripts/crm/recipe.json` attributes `pyths_numtext::flt2dec::*` to the `rust-core` component.
