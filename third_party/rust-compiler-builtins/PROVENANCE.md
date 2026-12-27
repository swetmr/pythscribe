# Rust `compiler_builtins` -- provenance (MU2 2.3; user decision 2026-10-22: the Rust notices are shipped)

The `ucd` unit of the blob links `memcpy` / `memcmp` from the PREBUILT `compiler_builtins` rlib of the pinned
rustc (`compiler_builtins/src/mem`). The code is not vendored (the rlib is pinned by sha256 in
`scripts/crm/recipe.json` `rust_toolchain`); only the licence file is, copied UNMODIFIED from the pinned
toolchain's `rust-src` component (no network).

| item | value |
|---|---|
| upstream | https://github.com/rust-lang/compiler-builtins (in-tree at rust-lang/rust `library/compiler-builtins`) |
| pin | `rustc 1.94.0 (4a4ef493e 2026-03-02)` (rustup `stable-x86_64-pc-windows-msvc`, rust-std `wasm32-unknown-unknown`, rust-src) |
| licence | `compiler-builtins/Cargo.toml`: `license = "MIT AND Apache-2.0 WITH LLVM-exception AND (MIT OR Apache-2.0)"`; the `mem` routines are original Rust-project work, `MIT OR Apache-2.0` (`LICENSE.txt`: "the default license for all other source in this repository"); PythScribe ships `LICENSE.txt` whole (its MIT text first) |
| copyright | `Copyright: The Rust Project Developers (see https://thanks.rust-lang.org)` -- `../rust-core/COPYRIGHT-library.txt` (the In-tree `.` entry covers `library/compiler-builtins`) |

| file | source (pinned toolchain sysroot) | sha256 |
|---|---|---|
| `LICENSE.txt` | `lib/rustlib/src/rust/library/compiler-builtins/LICENSE.txt` (verbatim) | `ab6eec6caf0fa5775e411c7a8bc6a45c4ef2956b0980b157ab74fc5cd62a928b` |
