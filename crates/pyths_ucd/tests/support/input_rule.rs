//! The input of a single-code-point string op: the ONE rule shared by `tests/oracle/expect.py::STR_OPS` (Python,
//! mirrored), the native leg (`tests/oracle.rs`) and the wasm leg's in-module driver (`tests/oracle/wasm_driver.rs`).
//! `no_std`: the driver includes this file with `#[path]`.

/// One piece of an op's input: a literal, or the code point under test.
#[derive(Clone, Copy, Debug)]
pub enum Piece {
    Lit(&'static str),
    C,
}

use Piece::{Lit, C};

/// The pieces of `op`'s input around the code point `c`.
pub fn input_pieces(op: &str) -> &'static [Piece] {
    match op {
        "ident_continue" | "lower_ctx" => &[Lit("a"), C],
        "upper_ctx" | "title_ctx" => &[Lit("A"), C],
        "strip" | "lstrip" | "rstrip" => &[C, Lit("x"), C],
        "split" | "splitlines" | "splitlines_keep" => &[Lit("a"), C, Lit("b")],
        "cased_probe" => &[C, Lit("a")],
        "ci_probe_A" => &[Lit("A"), C, Lit("\u{3a3}")],
        "ci_probe_0" => &[Lit("0"), C, Lit("\u{3a3}")],
        "sigma_right" => &[Lit("A\u{3a3}"), C],
        "tnum_ws" => &[C, Lit("5"), C],
        _ => &[C],
    }
}
