//! `pyths_sre`: the regex engine of PythScribe, a port of CPython 3.14.7's `sre` (spec `specs/25-09-26-lib-regex/`,
//! requirements 4.2). The PARSER (`Lib/re/_parser.py`) and the COMPILER (`Lib/re/_compiler.py`) are bit-for-bit against
//! CPython's own `re._parser.parse(...).dump()` and `re._compiler._code(...)` (validation V-E1, V-E2); the MATCHER
//! ([`matcher`], `Modules/_sre/sre_lib.h`) and the OPS layer ([`ops`], `sre.c`'s semantics) against `_sre` itself (V-E3,
//! V-E4, V-E5), natively and through the pinned wasm32 blob (V-E6). [`abi`] is the ONE engine ABI.
//!
//! * `#![no_std]` and NO `alloc` crate (requirements 4.2.5): every growing structure is [`alloc::SreVec`] over ONE
//!   fallible [`alloc::SreAlloc`]; allocation failure is `MemoryError`, never an abort.
//! * No floating point. The parser and the compiler recurse as CPython's do, under ONE depth counter
//!   ([`constants::SRE_MAX_DEPTH`] = 300 -> `RecursionError`).
//! * Unicode data comes ONLY from `pyths_ucd` ([`ucd`]): natively as the crate's functions, in the blob as imports.
//! * Errors are STRUCTURED ([`error::SreError`]): kind + message template + argument spans + pos/lineno/colno; the
//!   consumer formats `%r` with its ONE repr authority.
//!
//! Licence: our code MIT; the ported material under CPython's stacked licence, SPDX `Python-2.0.1` (NOTICE,
//! UPSTREAM.toml). Summary of changes (PSF clause 3): ported from Python and C to Rust; bytes/LOCALE paths removed;
//! `\N{...}` refused; structured errors; a fixed recursion depth bound.
#![no_std]
#![deny(unsafe_op_in_unsafe_fn)]

#[cfg(feature = "native")]
extern crate std;

// CONTROL C-45's planted fault (validation 3.1): the `alloc` crate pulled in under a feature so V-S5 (1)'s source lint
// and clippy name it. Never compiled otherwise.
#[cfg(feature = "fault-c45-alloc")]
extern crate alloc as fault_alloc;

pub mod abi;
pub mod alloc;
pub mod compiler;
pub mod constants;
pub mod error;
pub mod faults;
pub mod matcher;
pub mod ops;
pub mod parser;
pub mod text;
pub mod ucd;

pub use crate::alloc::{Alloc, MemoryError, SreAlloc, SreVec};
pub use compiler::{code, compile, dis, Compiled};
pub use error::{Arg, ErrKind, SreError, Template};
pub use parser::{parse, parse_template, SubPattern, TemplateItem};
