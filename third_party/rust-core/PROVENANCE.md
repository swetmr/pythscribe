# Rust `core` -- provenance (MU2 2.3; user decision 2026-10-22: the Rust notices are shipped)

The `ucd` unit of the blob (`crates/pyths_codegen_wasm/src/crm/blob/ucd.wasm`) is fat-LTO'd against the PREBUILT
`core` of the pinned rustc; it keeps three `core` functions (`panic_fmt`, `panic_bounds_check`, `slice_index_fail`,
each a trap here). The code is not vendored (the rlib is pinned by sha256 in `scripts/crm/recipe.json`
`rust_toolchain`); only the notice texts are, copied UNMODIFIED from the pinned toolchain's own docs (no network).

| item | value |
|---|---|
| upstream | https://github.com/rust-lang/rust (`library/core`) |
| pin | `rustc 1.94.0 (4a4ef493e 2026-03-02)` (rustup `stable-x86_64-pc-windows-msvc`, rust-std `wasm32-unknown-unknown`) |
| licence | MIT OR Apache-2.0 (`library/core/Cargo.toml`: `license = "MIT OR Apache-2.0"`); PythScribe ships the MIT text |
| copyright | `Copyright: The Rust Project Developers (see https://thanks.rust-lang.org)` -- `COPYRIGHT-library.html`, In-tree files, `File/Directory: .` (its exceptions cover no function the blob links) |

| file | source (pinned toolchain sysroot) | sha256 |
|---|---|---|
| `LICENSE-MIT` | `share/doc/rust/html/static.files/LICENSE-MIT-23f18e03.txt` (rust-lang/rust `LICENSE-MIT`, verbatim) | `23f18e03dc49df91622fe2a76176497404e46ced8a715d9d2b67a7446571cca3` |
| `COPYRIGHT-library.txt` | `share/doc/rust/COPYRIGHT-library.html`: the title, "Short version", "Longer version" and the In-tree `.` entry, HTML tags stripped, paragraph text verbatim | `22aaef8154d1bd8cbd2a8bcaa353f4cf024264db2e47ed3198609339aa06d582` |
