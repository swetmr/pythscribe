//! #565 round 2 (sweep5b B1): THE per-site authorization of every `__err_code` write, checked at the module's
//! publication (the codegen output of every build, `emit::emit_module`, and the splice, `crm::publish_with_trailer`).
//!
//! Round 1 decided the error channel on the emitted bytes but authorized a CLASS code module-wide ("the module's
//! source raises class X somewhere") and only over a corpus. Here every write carries its own provenance: the
//! emitter's ONE raise primitive (`emit_raise_code`) appends `(code, provenance)` to the module's ledger, and
//! [`check`] walks the emitted code section, function by function in code order, and requires of every write of the
//! exported `__err_code` global:
//! - it is `i32.const c; global.set` (any other producer of the value is refused);
//! - `c == 0` (a reset: a handler's clear, the batch entry's per-row reset), or the NEXT ledger entry has code `c`
//!   and its provenance authorizes `c` on its own:
//!   * a user `raise` -> the module's source has a `raise` statement whose raised expression has exactly that span
//!     and whose class resolves to `c` (`exception_code`, or the module's OWN `exceptions` row read from the
//!     emitted `pyths.abi` section), each such statement used once;
//!   * an `assert` -> `c` is `AssertionError`'s code and an `assert` statement has exactly that span, used once;
//!   * a generated site kind -> `c` is that kind's row in the generated-raise table
//!     (`verification/message-table.json` `generated_raises`, read HERE, never through the emitter's enum codes);
//! - no ledger entry is left over.
//!
//! The check ports nothing of CPython (it is a property of the emitted module); the classes it protects per site are
//! CPython's: `Python/ceval.c` `RAISE_VARARGS` raises the class the user named, and each C raise site of
//! `Objects/longobject.c` / `floatobject.c` / `listobject.c` / `Modules/mathmodule.c` raises its own class and text
//! (the table's rows).

use std::collections::HashMap;

use pyths_hir::{exception_code, GenRaise};
use pyths_syntax::ast::{ExprKind, Module, Stmt, StmtKind};
use pyths_syntax::span::Span;
use pyths_syntax::walk::walk_stmts;
use wasmparser::{Operator, Parser, Payload};

/// Where one error-channel write comes from (recorded by the emitter at the write).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum RaiseProv {
    /// a user `raise X` / `raise X("m")`: the span of the RAISED expression (`X` / `X("m")`)
    User(Span),
    /// a user `assert`: the statement's span
    Assert(Span),
    /// a raise the compiler generates (one CPython deciding function)
    Generated(GenRaise),
    /// test-faults only: the V-A2-5d control's refusal stub on channel E (`engine::refuse_as_exc_body`)
    FaultStub,
}

/// One ledger entry: the code written, its provenance and the function that was being emitted.
#[derive(Clone, Debug)]
pub struct Entry {
    pub code: i32,
    pub prov: RaiseProv,
    pub func: String,
}

/// The generated-raise table's `id -> code`, parsed from `verification/message-table.json` (the table every lane copy
/// is generated from; the check reads it itself).
pub(crate) fn table() -> HashMap<String, i32> {
    const TABLE: &str = include_str!("../../../verification/message-table.json");
    let v: serde_json::Value =
        serde_json::from_str(TABLE).expect("verification/message-table.json is JSON");
    let mut out = HashMap::new();
    for row in v["generated_raises"]
        .as_array()
        .expect("message-table.json carries `generated_raises`")
    {
        let id = row["id"]
            .as_str()
            .expect("a generated_raises row has an id");
        let code = row["code"]
            .as_i64()
            .expect("a generated_raises row has a code") as i32;
        out.insert(id.to_string(), code);
    }
    out
}

/// The test fault `err_ledger_table_row_dropped` (a control): the check's table loses `negative_shift`'s row.
#[cfg(feature = "test-faults")]
fn table_fault(t: &mut HashMap<String, i32>) {
    if crate::test_faults::active().as_deref() == Some("err_ledger_table_row_dropped") {
        t.remove("negative_shift");
    }
}
#[cfg(not(feature = "test-faults"))]
fn table_fault(_t: &mut HashMap<String, i32>) {}

/// The source facts the user provenances are judged against: every `raise` statement (the raised expression's span
/// -> the class name it names, one entry per statement) and every `assert` statement span, at any depth of every
/// function and class body of the module.
struct SourceFacts {
    raises: HashMap<Span, Vec<String>>,
    asserts: HashMap<Span, usize>,
}

fn raised_name(e: &pyths_syntax::ast::Expr) -> Option<String> {
    match &e.kind {
        ExprKind::Name(n) => Some(n.clone()),
        ExprKind::Call { func, .. } => match &func.kind {
            ExprKind::Name(n) => Some(n.clone()),
            _ => None,
        },
        _ => None,
    }
}

impl SourceFacts {
    fn of(module: &Module) -> SourceFacts {
        let mut facts = SourceFacts {
            raises: HashMap::new(),
            asserts: HashMap::new(),
        };
        let mut scopes: Vec<&[Stmt]> = vec![&module.body];
        while let Some(body) = scopes.pop() {
            let mut nested: Vec<&[Stmt]> = vec![];
            walk_stmts(body, &mut |s| match &s.kind {
                StmtKind::Raise(Some(exc), _) => {
                    if let Some(n) = raised_name(exc) {
                        facts.raises.entry(exc.span).or_default().push(n);
                    }
                }
                StmtKind::Assert { .. } => *facts.asserts.entry(s.span).or_default() += 1,
                StmtKind::FuncDef { body, .. } | StmtKind::ClassDef { body, .. } => {
                    nested.push(body)
                }
                _ => {}
            });
            scopes.extend(nested);
        }
        facts
    }
}

/// Every write of the exported `__err_code` global in a module's code section, in code order:
/// `(defined-function position, Some(c))` for an `i32.const c; global.set`, `None` for any other producer.
pub fn err_code_writes(bytes: &[u8]) -> Result<Vec<(usize, Option<i32>)>, String> {
    let mut err_global: Option<u32> = None;
    let mut bodies = vec![];
    for payload in Parser::new(0).parse_all(bytes) {
        match payload.map_err(|e| format!("the module does not parse ({e})"))? {
            Payload::ExportSection(r) => {
                for ex in r {
                    let ex = ex.map_err(|e| format!("export section ({e})"))?;
                    if ex.name == "__err_code" && ex.kind == wasmparser::ExternalKind::Global {
                        err_global = Some(ex.index);
                    }
                }
            }
            Payload::CodeSectionEntry(body) => bodies.push(body),
            _ => {}
        }
    }
    let Some(g) = err_global else {
        return Ok(vec![]);
    };
    let mut out = vec![];
    for (i, body) in bodies.iter().enumerate() {
        let mut prev: Option<i32> = None;
        let mut ops = body
            .get_operators_reader()
            .map_err(|e| format!("function {i} ({e})"))?;
        while !ops.eof() {
            let op = ops.read().map_err(|e| format!("function {i} ({e})"))?;
            match op {
                Operator::GlobalSet { global_index } if global_index == g => out.push((i, prev)),
                _ => {}
            }
            prev = match op {
                Operator::I32Const { value } => Some(value),
                _ => None,
            };
        }
    }
    Ok(out)
}

/// The module's own user exception rows (`name -> code`), from its emitted `pyths.abi` section.
fn section_rows(bytes: &[u8]) -> Result<HashMap<String, i32>, String> {
    let mut out = HashMap::new();
    for payload in Parser::new(0).parse_all(bytes) {
        if let Ok(Payload::CustomSection(c)) = payload {
            if c.name() != crate::abi::ABI_SECTION_NAME {
                continue;
            }
            let v: serde_json::Value = serde_json::from_slice(c.data())
                .map_err(|e| format!("the `pyths.abi` section is not JSON ({e})"))?;
            if let Some(rows) = v.get("exceptions").and_then(|r| r.as_array()) {
                for r in rows {
                    if let (Some(n), Some(c)) = (r["name"].as_str(), r["code"].as_i64()) {
                        out.insert(n.to_string(), c as i32);
                    }
                }
            }
        }
    }
    Ok(out)
}

/// THE check (see the module doc). `Err` names the function, the code and the site of the first violation.
pub fn check(bytes: &[u8], ledger: &[Entry], module: &Module) -> Result<(), String> {
    let mut gen = table();
    table_fault(&mut gen);
    check_with(bytes, ledger, module, &gen)
}

/// [`check`] against a given generated-raise table (`id -> code`).
pub(crate) fn check_with(
    bytes: &[u8],
    ledger: &[Entry],
    module: &Module,
    gen: &HashMap<String, i32>,
) -> Result<(), String> {
    let writes = err_code_writes(bytes)?;
    let rows = section_rows(bytes)?;
    let mut facts = SourceFacts::of(module);
    let assert_code = exception_code("AssertionError").expect("AssertionError has a code");
    let mut next = ledger.iter();
    for (fpos, w) in writes {
        let Some(c) = w else {
            return Err(format!(
                "defined function #{fpos} writes `__err_code` from a value that is not an `i32.const` (no write \
                 provenance can authorize it)"
            ));
        };
        if c == 0 {
            continue; // a reset
        }
        let Some(e) = next.next() else {
            return Err(format!(
                "defined function #{fpos} writes code {c} with no ledger entry (a write the raise primitive did \
                 not make)"
            ));
        };
        let site = format!("in `{}` (defined function #{fpos})", e.func);
        if e.code != c {
            return Err(format!(
                "{site}: the write is code {c} but its ledger entry is code {} ({:?})",
                e.code, e.prov
            ));
        }
        match e.prov {
            RaiseProv::Generated(kind) => match gen.get(kind.id()) {
                Some(&t) if t == c => {}
                Some(&t) => {
                    return Err(format!(
                        "{site}: generated site `{}` writes code {c}; the generated-raise table's row is {t}",
                        kind.id()
                    ))
                }
                None => {
                    return Err(format!(
                        "{site}: generated site `{}` writes code {c}; the generated-raise table has no such row",
                        kind.id()
                    ))
                }
            },
            RaiseProv::User(span) => {
                // a raise inside an engine helper is the compiler's stand-in for CPython's own raise, never a user
                // raise: its source statement is the compiler's, so no user provenance can authorize its write
                if crate::engine::is_engine_helper(&e.func) {
                    return Err(format!(
                        "{site}: code {c} claims a user `raise`, but `{}` is an engine helper (a compiler-generated \
                         raise must write its generated row)",
                        e.func
                    ));
                }
                let names = facts.raises.get_mut(&span);
                let Some(names) = names.filter(|n| !n.is_empty()) else {
                    return Err(format!(
                        "{site}: code {c} claims a user `raise` at {span:?}, but no (unused) `raise` statement of the \
                         source raises an expression with that span"
                    ));
                };
                let pos = names.iter().position(|n| {
                    exception_code(n).or_else(|| rows.get(n.as_str()).copied()) == Some(c)
                });
                let Some(pos) = pos else {
                    return Err(format!(
                        "{site}: code {c} claims the `raise` at {span:?}, which raises {names:?}, whose code is not {c}"
                    ));
                };
                names.remove(pos);
            }
            RaiseProv::Assert(span) => {
                let n = facts.asserts.get_mut(&span);
                match n {
                    Some(n) if *n > 0 && c == assert_code => *n -= 1,
                    _ => {
                        return Err(format!(
                            "{site}: code {c} claims an `assert` at {span:?}, but there is no (unused) `assert` \
                             statement there or the code is not AssertionError's ({assert_code})"
                        ))
                    }
                }
            }
            RaiseProv::FaultStub => {
                if !cfg!(feature = "test-faults") {
                    return Err(format!("{site}: a test-fault stub's write in a non-test build"));
                }
            }
        }
    }
    if let Some(e) = next.next() {
        return Err(format!(
            "the ledger records code {} ({:?}) in `{}`, but the module has no such write left (the emitted bytes lost \
             a raise the primitive recorded)",
            e.code, e.prov, e.func
        ));
    }
    Ok(())
}

/// The splice's half (`crm::publish_with_trailer`): the published module carries EXACTLY the error-channel writes of
/// the codegen's output (the splice adds, drops and changes none).
pub fn same_writes(input: &[u8], output: &[u8]) -> Result<(), String> {
    let a: Vec<Option<i32>> = err_code_writes(input)?
        .into_iter()
        .map(|(_, c)| c)
        .collect();
    let b: Vec<Option<i32>> = err_code_writes(output)?
        .into_iter()
        .map(|(_, c)| c)
        .collect();
    if a != b {
        return Err(format!(
            "[err-channel] the published module's `__err_code` writes {b:?} differ from the codegen output's {a:?} \
             (the splice must add, drop and change no error-channel write)"
        ));
    }
    Ok(())
}
