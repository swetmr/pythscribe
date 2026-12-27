//! `pyths_numtext`: the ONE number<->text codec unit of PythScribe's WASM string kernels
//! (spec `specs/22-10-26-lib-a4-string-subset/`, plan A4-F, requirements R-A4-40..R-A4-42, D-A9, decision Q2).
//!
//! * `no_std`, no allocation. No `unsafe` outside the vendored Rust core `flt2dec` module (its upstream
//!   `MaybeUninit` buffers) and the wasm32 ABI root `wasm/abi.rs`.
//! * [`spec`]: THE format-spec grammar (3.10-3.14 common subset) and its per-type validation, shared by the compiler
//!   (compile-time admission) and the run-time codec (the packed spec).
//! * [`fmt`]: `format()` / `str()` / `repr()` of int (i64), bool, float, None and str, equal to CPython. Float digits
//!   come only from Rust core's `flt2dec` (vendored: exact, round-half-even on the binary value).
//! * [`parse`]: F.3, the ASCII `float(s)` / `int(s, base)` parse for MU3 (Rust `core`'s exact dec2flt).
//! * Every output is written once against a [`sink::Sink`] (measure, then write).
#![no_std]
#![deny(unsafe_code)]

mod flt2dec;
pub mod fmt;
pub mod parse;
pub mod sink;
pub mod spec;

#[cfg(test)]
extern crate std;

#[cfg(test)]
mod oracle_tests;

pub use fmt::{format_value, Faults, Value};
pub use spec::{Kind, Refusal, Spec};

/// The codec request record the codegen writes (32 bytes, little-endian; `wasm/abi.rs` reads it):
/// `+0` the value (`i64` / `f64` bits / `bool` as 0|1; a `str` as `u32 ptr` at +0 and `u32 len` at +4),
/// `+8` `kind | conv << 8` (conv 1 = `str()` of the value first, then the spec as a str spec),
/// `+12..+28` the four [`Spec::pack`] words, `+28` reserved (0).
pub const REQ_BYTES: u32 = 32;
pub const REQ_VALUE: u32 = 0;
pub const REQ_KIND: u32 = 8;
pub const REQ_SPEC: u32 = 12;
