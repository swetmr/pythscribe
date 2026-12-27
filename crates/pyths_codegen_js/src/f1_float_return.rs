//! #493a M2 F.1 (requirements D8): the #136 `-> float` fast path keyed on a BODY-derived fact,
//! never on the annotation.
//!
//! The #136 arm (`float_returning_functions`, read by `is_definitely_float`) formats a call to a
//! `-> float`-annotated function through `pyFormatFloat`. Trusting the annotation is the JS arm of
//! #489: `def f(a: int) -> float: return a` then `print(repr(f(5)))` printed `5.0` where CPython
//! prints `5` (W34). The rule is: a function is in the set only when EVERY `return` of its body is
//! definitely a float (a float literal, a signed float literal, or a call to another member of the
//! set, to a fixpoint) and the body cannot fall off its end (an implicit `None`). Otherwise its
//! call takes the runtime `pyStr`/`pyRepr` path, which is #451-faithful (a float the runtime
//! computes is a boxed PyFloat when integer-valued, so `return a * 1.0` still prints `5.0`).
//!
//! #493b Mb1a deleted the #493a A5(f) frozen annotation arm: an ARRAY KERNEL takes the body rule
//! like every other function. On the pure `--target js` build its element reads are raw JS
//! numbers, so `s2([6, 7])` prints `13` where CPython on a float64 array prints `13.0`: that is
//! NEW-H (the JS backend has no NumPy typed-array semantics; requirements §6, scoped to
//! `--target js` with a compile-time warning), not a fact an annotation arm may paper over.

use pyths_syntax::ast::{Expr, ExprKind, Stmt, StmtKind};
use pyths_syntax::operators::UnaryOp;
use std::collections::HashSet;

// Test-only lever for the paired control (validation NC14). `0` = the shipped rule; `1` = the
// annotation-trusting arm restored for EVERY `-> float` function (NC14).
#[cfg(test)]
thread_local! {
    pub(crate) static MUTANT: std::cell::Cell<u8> = const { std::cell::Cell::new(0) };
}

fn mutant() -> u8 {
    #[cfg(test)]
    {
        MUTANT.with(|m| m.get())
    }
    #[cfg(not(test))]
    {
        0
    }
}

/// The `-> float` set from the module's `-> float` candidates `(name, body)` (each already has ONE
/// module binder, the #491 rule).
pub(crate) fn float_returning(candidates: &[(String, &[Stmt])]) -> HashSet<String> {
    let lever = mutant();
    let mut set: HashSet<String> = HashSet::new();
    if lever == 1 {
        return candidates.iter().map(|(n, _)| n.clone()).collect();
    }
    loop {
        let mut grew = false;
        for (n, body) in candidates {
            if set.contains(n) {
                continue;
            }
            if body_returns_float(body, &set) {
                set.insert(n.clone());
                grew = true;
            }
        }
        if !grew {
            return set;
        }
    }
}

/// Every `return` in `body` (nested `def`/`class` bodies excluded) returns a definitely-float
/// value, there is at least one, and the body cannot fall off its end.
fn body_returns_float(body: &[Stmt], set: &HashSet<String>) -> bool {
    let mut n = 0usize;
    returns_all_float(body, set, &mut n) && n > 0 && ends_in_exit(body)
}

fn returns_all_float(body: &[Stmt], set: &HashSet<String>, n: &mut usize) -> bool {
    body.iter().all(|s| match &s.kind {
        StmtKind::Return(Some(e)) => {
            *n += 1;
            expr_is_float(e, set)
        }
        StmtKind::Return(None) => false,
        StmtKind::If {
            body, else_body, ..
        }
        | StmtKind::While {
            body, else_body, ..
        }
        | StmtKind::For {
            body, else_body, ..
        } => {
            returns_all_float(body, set, n)
                && else_body
                    .as_deref()
                    .is_none_or(|b| returns_all_float(b, set, n))
        }
        StmtKind::Try {
            body,
            handlers,
            else_body,
            finally_body,
        } => {
            returns_all_float(body, set, n)
                && handlers.iter().all(|h| returns_all_float(&h.body, set, n))
                && else_body
                    .as_deref()
                    .is_none_or(|b| returns_all_float(b, set, n))
                && finally_body
                    .as_deref()
                    .is_none_or(|b| returns_all_float(b, set, n))
        }
        StmtKind::With { body, .. } => returns_all_float(body, set, n),
        // a `match` (or any other compound form) is not analysed: conservatively not float
        StmtKind::Match { .. } => false,
        StmtKind::FuncDef { .. } | StmtKind::ClassDef { .. } => true,
        _ => true,
    })
}

fn ends_in_exit(body: &[Stmt]) -> bool {
    match body.last().map(|s| &s.kind) {
        Some(StmtKind::Return(_)) | Some(StmtKind::Raise(..)) => true,
        Some(StmtKind::If {
            body,
            else_body: Some(e),
            ..
        }) => ends_in_exit(body) && ends_in_exit(e),
        _ => false,
    }
}

fn expr_is_float(e: &Expr, set: &HashSet<String>) -> bool {
    match &e.kind {
        ExprKind::FloatLiteral(_) => true,
        ExprKind::UnaryOp {
            op: UnaryOp::Neg | UnaryOp::Pos,
            operand,
        } => {
            matches!(operand.kind, ExprKind::FloatLiteral(_))
        }
        ExprKind::Call { func, .. } => matches!(&func.kind, ExprKind::Name(c) if set.contains(c)),
        _ => false,
    }
}

#[cfg(test)]
mod tests {
    //! F.1 SPOTs through the SHIPPED JS backend under node, with the CPython witness of each
    //! (validation W34; the #493b Mb1a flip of Z.5) and the paired control NC14.
    use super::MUTANT;
    use std::process::Command;

    fn run(src: &str, tag: &str) -> Option<String> {
        let module = pyths_parser::parse(src).expect("parse");
        let mut gen = crate::emit::JsCodegen::new_inline();
        gen.emit_module(&module);
        let js = gen.finish();
        let dir = std::env::temp_dir().join(format!("pyths_f1_{}_{}", tag, std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        pyths_runtime::materialize_runtime_package(&dir).expect("runtime");
        let p = dir.join("m.mjs");
        std::fs::write(&p, &js).unwrap();
        let out = Command::new("node").arg(&p).output().ok()?;
        let _ = std::fs::remove_dir_all(&dir);
        assert!(
            out.status.success(),
            "node failed: {}\n{js}",
            String::from_utf8_lossy(&out.stderr)
        );
        Some(String::from_utf8_lossy(&out.stdout).trim().to_string())
    }

    const W34: &str = "def f(a: int) -> float:\n    return a\n\ndef g(a: float) -> float:\n    return a * 1.0\n\ndef h() -> float:\n    return 5.0\n\nprint(repr(f(5)), repr(g(5.0)), repr(h()), str(f(5)), f(5))\n";
    // Z.5 (flipped by #493b Mb1a): a float64 array's element reads are RAW JS numbers in the JS
    // backend (a Float64Array element 6.0 reads as the Number 6). `[6, 7]` stands in for those raw
    // reads; CPython on the float64 array prints `13.0`. With the frozen annotation arm gone the
    // array kernel takes the body rule and prints `13`: NEW-H's documented `--target js` defect.
    const Z5: &str =
        "def s2(a: Array[float64, 1]) -> float:\n    return a[0] + a[1]\n\nprint(s2([6, 7]))\n";

    #[test]
    fn w34_body_derived_and_nc14() {
        // CPython: `5 5.0 5.0 5 5`
        let Some(got) = run(W34, "w34") else { return };
        assert_eq!(got, "5 5.0 5.0 5 5", "W34");
        MUTANT.with(|m| m.set(1));
        let bad = run(W34, "nc14");
        MUTANT.with(|m| m.set(0));
        assert_eq!(
            bad.as_deref(),
            Some("5.0 5.0 5.0 5.0 5.0"),
            "NC14: the annotation arm restored must be RED"
        );
    }

    #[test]
    fn z5_array_kernel_takes_the_body_rule_new_h() {
        // the body rule for every function (no input set, no annotation arm): `13` (NEW-H)
        let Some(got) = run(Z5, "z5") else { return };
        assert_eq!(
            got, "13",
            "Z.5 flipped: the body rule applies to an array kernel too (NEW-H)"
        );
        // the control: the annotation arm restored prints CPython's `13.0` by trusting the
        // annotation, the very arm W34 shows to be wrong elsewhere -> it must differ
        MUTANT.with(|m| m.set(1));
        let bad = run(Z5, "nc14_z5");
        MUTANT.with(|m| m.set(0));
        assert_eq!(
            bad.as_deref(),
            Some("13.0"),
            "control: the annotation arm is load-bearing"
        );
    }
}
