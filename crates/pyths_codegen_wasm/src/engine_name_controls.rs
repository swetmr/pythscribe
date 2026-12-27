//! K2NS (codex r2 on A4-R) paired controls: the engine-synthesised identifiers vs user bindings.
//!
//! **The class.** `engine::specialise` synthesises identifiers INTO the user's kernel: the K2 field variables, the
//! hidden kind parameters of a slot lane, and the engine helpers the slot desugarer calls. They used to be spelled
//! `__pyths_<base>`, and only top-level definitions and parameters with that prefix were refused, so a user BODY
//! binding of the same spelling silently rebound the field / the kind (codex's witness: 200 where CPython gives
//! 107), and an unbound helper-spelled call resolved to the helper (a value where CPython raises `NameError`).
//! The root fix is `engine::engine_name`: every synthesised identifier lives in `engine::ENGINE_NS` (`$pyths_`),
//! which no Python / PythScribe identifier can spell.
//!
//! **The controls.**
//! * SPOTs: every binding form the engine admits (assignment, augmented / annotated assignment, `for` target,
//!   `while` rebinding, a branch-bound local, a second field, a K2 slot kind, a K1 kind, a helper-spelled local, an
//!   Optional return's helper) has a witness pinned to CPython's value (`py -3.14`; the shipped-path twins are
//!   `tests/pythscribe/data_engine/test_k2ns_names.py`, live against pandas / CPython). An unbound helper-spelled
//!   call is refused (CPython raises `NameError`).
//! * ONE mutant PER CLASS (r1 SF-2): `engine::NAMES_IN_USER_NS` holds a bit per `engine::NameClass` (field
//!   variables, kind parameters, helpers); a set bit spells THAT class back as `__pyths_<base>` (the pre-fix state,
//!   whose only guard is the top-level definition / parameter refusal). Each class's mutant must turn every witness
//!   OF THAT CLASS RED on its own (anything but CPython's value: a wrong value or a refusal; the helper mutant also
//!   lets the unbound call compile), so no class rides on another class's witnesses.
//! * The namespace invariant, BY SCOPE (r1 SF-2): the user source is first marked (every identifier the user binds
//!   is respelled `<name>__u7<scope>`, a spelling the engine never synthesises), then specialised. In every scope
//!   of the specialised module -- the module scope, the target function, each helper -- an identifier the user did
//!   not write in THAT scope must be an `ENGINE_NS` name. No user spelling is subtracted, so a synthesised name that
//!   duplicates one is still seen (the pre-r1 check subtracted every user-source spelling, module-wide, and walked
//!   only the target's header, never its body). Each class's mutant turns exactly its own corpus subset RED, with
//!   every flagged identifier of that class; the colliding corpus shows the pre-r1 subtraction masking a class
//!   mutant that the scoped check catches.
//! * Byte identity: a NON-colliding kernel emits the same bytes under the fix and under every mutant (the pre-fix
//!   spelling): names never reach the binary, so the fix changes no numeric emission.

use std::collections::{BTreeMap, BTreeSet};

use pyths_syntax::ast::{Expr, ExprKind, Module, Stmt, StmtKind};
use pyths_syntax::walk;

use crate::abi;
use crate::engine::{self, EngineSpec, NameClass, ENGINE_NS, NAMES_IN_USER_NS, RESERVED_PREFIX};

/// Every class's mutant bit at once (the full pre-fix spelling; the byte-identity control).
const ALL_CLASSES: u8 = 0b111;

fn helpers() -> Module {
    pyths_parser::parse(&engine::helper_source()).expect("helpers parse")
}

fn compile(src: &str, spec: &str) -> Result<Vec<u8>, engine::EngineRefusal> {
    let module = pyths_parser::parse(src).expect("parse");
    let spec = EngineSpec::parse(spec).expect("spec");
    crate::codegen_engine(&module, &helpers(), &spec).map(|o| o.wasm)
}

/// Run `f` with the mutant bits `mask` set (0 = the fix; `NameClass::bit` per class).
fn with_mutant<T>(mask: u8, f: impl FnOnce() -> T) -> T {
    NAMES_IN_USER_NS.with(|c| c.set(mask));
    let r = f();
    NAMES_IN_USER_NS.with(|c| c.set(0));
    r
}

/// One int64 wire column; `None` rows are a 0 validity bit (`missing` says how a missing row is observed).
struct Col {
    missing: u32,
    vals: Vec<Option<i64>>,
}

fn image(base: u32, cols: &[Col]) -> Vec<u8> {
    let n_rows = cols.first().map_or(0, |c| c.vals.len()) as u32;
    let mut buf = vec![0u8; 16 + 48 * cols.len()];
    fn w(buf: &mut [u8], off: usize, v: u32) {
        buf[off..off + 4].copy_from_slice(&v.to_le_bytes())
    }
    fn put(buf: &mut Vec<u8>, base: u32, bytes: &[u8]) -> u32 {
        let at = (buf.len() + 7) & !7;
        buf.resize(at, 0);
        buf.extend_from_slice(bytes);
        base + at as u32
    }
    w(&mut buf, 0, abi::IN_MAGIC);
    w(&mut buf, 4, n_rows);
    w(&mut buf, 8, cols.len() as u32);
    w(&mut buf, 12, 0);
    for (i, c) in cols.iter().enumerate() {
        let nulls = c.vals.iter().filter(|v| v.is_none()).count() as u32;
        let mut valid = vec![0u8; c.vals.len().div_ceil(8)];
        for (r, v) in c.vals.iter().enumerate() {
            if v.is_some() {
                valid[r >> 3] |= 1 << (r & 7);
            }
        }
        let data: Vec<u8> = c
            .vals
            .iter()
            .flat_map(|v| v.unwrap_or(0).to_le_bytes())
            .collect();
        let vptr = if nulls > 0 {
            put(&mut buf, base, &valid)
        } else {
            0
        };
        let dptr = put(&mut buf, base, &data);
        let at = 16 + 48 * i;
        w(&mut buf, at, abi::TAG_INT64);
        w(&mut buf, at + 4, c.missing);
        w(&mut buf, at + 8, c.vals.len() as u32);
        w(&mut buf, at + 12, nulls);
        w(&mut buf, at + 16, vptr);
        w(&mut buf, at + 24, dptr);
        w(&mut buf, at + 28, data.len() as u32);
    }
    buf
}

/// The batch's int64 result column (`None` = a missing result), or the non-zero status.
fn run(wasm: &[u8], fname: &str, cols: &[Col]) -> Result<Vec<Option<i64>>, String> {
    let eng = wasmi::Engine::default();
    let module = wasmi::Module::new(&eng, wasm).map_err(|e| e.to_string())?;
    let mut store = wasmi::Store::new(&eng, ());
    let linker = <wasmi::Linker<()>>::new(&eng);
    let inst = linker
        .instantiate(&mut store, &module)
        .and_then(|p| p.start(&mut store))
        .map_err(|e| e.to_string())?;
    let mem = inst.get_memory(&store, "memory").expect("memory");
    let alloc = inst
        .get_typed_func::<i32, i32>(&store, "__alloc")
        .expect("__alloc");
    let base = (alloc.call(&mut store, 8192).unwrap() as u32 + 7) & !7;
    let img = image(base, cols);
    assert!(img.len() < 8000);
    mem.write(&mut store, base as usize, &img).unwrap();
    let out = (alloc.call(&mut store, 104).unwrap() as u32 + 7) & !7;
    mem.write(&mut store, out as usize, &[0u8; 96]).unwrap();
    let batch = inst
        .get_typed_func::<(i32, i32), i32>(&store, &format!("{}{fname}", engine::BATCH_PREFIX))
        .expect("batch export");
    batch
        .call(&mut store, (base as i32, out as i32))
        .map_err(|e| e.to_string())?;
    let mut rec = [0u8; 96];
    mem.read(&store, out as usize, &mut rec).unwrap();
    let u = |o: usize| u32::from_le_bytes(rec[o..o + 4].try_into().unwrap());
    if u(0) != 0 {
        return Err(format!("status {} (row {}, code {})", u(0), u(4), u(8)));
    }
    let (tag, n, vptr, dptr) = (u(24), u(32) as usize, u(40), u(48));
    assert_eq!(tag, abi::TAG_INT64, "the witnesses return int");
    let mut data = vec![0u8; 8 * n];
    if n > 0 {
        mem.read(&store, dptr as usize, &mut data).unwrap();
    }
    let mut valid = vec![0xffu8; n.div_ceil(8)];
    if vptr != 0 {
        mem.read(&store, vptr as usize, &mut valid).unwrap();
    }
    Ok((0..n)
        .map(|i| {
            (valid[i >> 3] >> (i & 7) & 1 == 1)
                .then(|| i64::from_le_bytes(data[8 * i..8 * i + 8].try_into().unwrap()))
        })
        .collect())
}

/// (binding form, source, function, spec, columns, CPython's value, the class of the synthesised name it collides
/// with)
type Witness = (
    &'static str,
    &'static str,
    &'static str,
    &'static str,
    Vec<Col>,
    Vec<Option<i64>>,
    NameClass,
);

fn plain(v: &[i64]) -> Col {
    Col {
        missing: abi::MISSING_NONE_POSSIBLE,
        vals: v.iter().map(|x| Some(*x)).collect(),
    }
}

fn none_col(v: &[Option<i64>]) -> Col {
    Col {
        missing: abi::MISSING_AS_NONE,
        vals: v.to_vec(),
    }
}

const A: &str = "f@row:row[\"a\"]: int";
const X_NONE: &str = "f@row:row[\"x\"]: int | None";

/// Every value pinned from CPython 3.14 (`def`s run on the same rows; `tests/pythscribe/data_engine/
/// k2ns_kernels.py` holds the same kernels for the live shipped-path twins).
fn witnesses() -> Vec<Witness> {
    let a = || vec![plain(&[7, 3])];
    let x = || vec![none_col(&[Some(7), None, Some(3)])];
    let s = |v: &[Option<i64>]| v.to_vec();
    vec![
        (
            "assignment (codex r2's witness)",
            "def f(row) -> int:\n    __pyths_f0 = 100\n    return row[\"a\"] + __pyths_f0\n",
            "f",
            A,
            a(),
            s(&[Some(107), Some(103)]),
            NameClass::Field,
        ),
        (
            "assignment to the SECOND field's variable",
            "def f(row) -> int:\n    __pyths_f1 = 1000\n    return row[\"a\"] + row[\"b\"] + __pyths_f1\n",
            "f",
            "f@row:row[\"a\"]: int;row[\"b\"]: int",
            vec![plain(&[7, 3]), plain(&[1, 2])],
            s(&[Some(1008), Some(1005)]),
            NameClass::Field,
        ),
        (
            "augmented assignment",
            "def f(row) -> int:\n    __pyths_f0 = 1\n    __pyths_f0 += 99\n    return row[\"a\"] + __pyths_f0\n",
            "f",
            A,
            a(),
            s(&[Some(107), Some(103)]),
            NameClass::Field,
        ),
        (
            "annotated assignment",
            "def f(row) -> int:\n    __pyths_f0: int = 100\n    return row[\"a\"] + __pyths_f0\n",
            "f",
            A,
            a(),
            s(&[Some(107), Some(103)]),
            NameClass::Field,
        ),
        (
            "for target",
            "def f(row) -> int:\n    t = 0\n    for __pyths_f0 in range(3):\n        t += __pyths_f0\n    return row[\"a\"] + t * 100\n",
            "f",
            A,
            a(),
            s(&[Some(307), Some(303)]),
            NameClass::Field,
        ),
        (
            "while rebinding",
            "def f(row) -> int:\n    __pyths_f0 = 0\n    while __pyths_f0 < 100:\n        __pyths_f0 += 50\n    return row[\"a\"] + __pyths_f0\n",
            "f",
            A,
            a(),
            s(&[Some(107), Some(103)]),
            NameClass::Field,
        ),
        (
            "branch-bound local",
            "def f(row) -> int:\n    if row[\"a\"] > 0:\n        __pyths_f0 = 100\n    else:\n        __pyths_f0 = 5\n    return row[\"a\"] + __pyths_f0\n",
            "f",
            A,
            a(),
            s(&[Some(107), Some(103)]),
            NameClass::Field,
        ),
        (
            "an alias spelled like the field variable",
            "def f(row) -> int:\n    __pyths_f0 = row[\"a\"]\n    return __pyths_f0 + 100\n",
            "f",
            A,
            a(),
            s(&[Some(107), Some(103)]),
            NameClass::Field,
        ),
        (
            "the K2 slot kind (`k0`)",
            "def f(row) -> int:\n    __pyths_k0 = 0\n    if row[\"x\"] is None:\n        return -1\n    return row[\"x\"] + __pyths_k0\n",
            "f",
            X_NONE,
            x(),
            s(&[Some(7), Some(-1), Some(3)]),
            NameClass::Kind,
        ),
        (
            "a K2 local spelled like a helper (`val_int`)",
            "def f(row) -> int:\n    __pyths_val_int = 100\n    if row[\"x\"] is None:\n        return -1\n    return row[\"x\"] + __pyths_val_int\n",
            "f",
            X_NONE,
            x(),
            s(&[Some(107), Some(-1), Some(103)]),
            NameClass::Helper,
        ),
        (
            "the K1 kind (`k`)",
            "def e(x: int | None) -> int:\n    __pyths_k = 0\n    if x is None:\n        return -1\n    return x + __pyths_k\n",
            "e",
            "e:int | None",
            x(),
            s(&[Some(7), Some(-1), Some(3)]),
            NameClass::Kind,
        ),
        (
            "a K1 local spelled like a helper (`val_int`)",
            "def e(x: int | None) -> int:\n    __pyths_val_int = 100\n    if x is None:\n        return -1\n    return x + __pyths_val_int\n",
            "e",
            "e:int | None",
            x(),
            s(&[Some(107), Some(-1), Some(103)]),
            NameClass::Helper,
        ),
        (
            "a local spelled like the Optional-return helper (`none_ret_int`)",
            "def e(x: int) -> int | None:\n    __pyths_none_ret_int = 5\n    if x < 0:\n        return None\n    return x + __pyths_none_ret_int\n",
            "e",
            "e:int",
            vec![plain(&[7, -1])],
            s(&[Some(12), None]),
            NameClass::Helper,
        ),
    ]
}

/// Unbound helper-spelled calls: CPython raises `NameError`; the engine must refuse (never resolve a helper).
const UNBOUND_CALLS: &[(&str, &str)] = &[
    (
        "def f(row) -> int:\n    return __pyths_retplain_int(row[\"a\"], 0)\n",
        A,
    ),
    (
        "def e(x: int) -> int:\n    return __pyths_retplain_int(x, 0)\n",
        "e:int",
    ),
    (
        "def e(x: int) -> int:\n    return __pyths_naguard(x)\n",
        "e:int",
    ),
];

fn outcome(w: &Witness) -> Result<Vec<Option<i64>>, String> {
    let (_, src, f, spec, cols, _, _) = w;
    let wasm = compile(src, spec).map_err(|r| format!("refused [{}]: {}", r.reason, r.message))?;
    run(&wasm, f, cols)
}

#[test]
fn every_binding_form_witness_equals_cpython() {
    for w in witnesses() {
        assert_eq!(outcome(&w), Ok(w.5.clone()), "{}", w.0);
    }
}

#[test]
fn an_unbound_helper_spelled_call_is_refused() {
    for (src, spec) in UNBOUND_CALLS {
        assert!(compile(src, spec).is_err(), "{src}");
    }
}

#[test]
fn each_class_mutant_turns_every_witness_of_its_class_red() {
    for class in NameClass::ALL {
        let mine: Vec<Witness> = witnesses().into_iter().filter(|w| w.6 == class).collect();
        assert!(
            !mine.is_empty(),
            "{class:?}: a class with no witness of its own"
        );
        for w in &mine {
            let got = with_mutant(class.bit(), || outcome(w));
            assert_ne!(
                got,
                Ok(w.5.clone()),
                "the {class:?} mutant left `{}` green: a vacuous witness",
                w.0
            );
        }
    }
    for (src, spec) in UNBOUND_CALLS {
        assert!(
            with_mutant(NameClass::Helper.bit(), || compile(src, spec)).is_ok(),
            "the Helper mutant left the unbound call `{src}` refused: a vacuous witness"
        );
    }
}

// ------------------------------------------------------------------------------- the namespace invariant, by scope
/// The scope a marked spelling belongs to: `m` (module) or `s<i>` (the user's top-level `def` at statement `i`).
const MARK: &str = "__u7";

/// The user source with every identifier the user BINDS respelled `<name>__u7<scope>`: a module-scope binding
/// (`def` / `class` name, an assignment target) `__u7m`, a function-scope binding (a parameter, an assignment /
/// augmented / annotated / `for` / walrus target) `__u7s<i>`, at every occurrence in that scope. Free names
/// (builtins, imported modules, annotation types) keep their spelling. The edits are made at the parser's own
/// spans (each one asserted to cover exactly the name), so a string key such as `row["a"]` is never touched.
/// Returns the marked source and the target's marked name.
fn mark_user_bindings(src: &str, target: &str) -> (String, String) {
    let user = pyths_parser::parse(src).expect("parse");
    fn stores(body: &[Stmt]) -> BTreeSet<String> {
        let mut out = BTreeSet::new();
        let mut names = |e: &Expr| {
            walk::walk_expr(e, &mut |x| {
                if let ExprKind::Name(n) = &x.kind {
                    out.insert(n.clone());
                }
            })
        };
        walk::walk_stmts(body, &mut |s| match &s.kind {
            StmtKind::Assign { targets, .. } => targets.iter().for_each(&mut names),
            StmtKind::AugAssign { target, .. }
            | StmtKind::AnnAssign { target, .. }
            | StmtKind::For { target, .. } => names(target),
            _ => {}
        });
        let mut walrus = BTreeSet::new();
        walk::walk_body_exprs(body, &mut |e| {
            if let ExprKind::NamedExpr { target, .. } = &e.kind {
                if let ExprKind::Name(n) = &target.kind {
                    walrus.insert(n.clone());
                }
            }
        });
        out.extend(walrus);
        out
    }
    let module_bound: BTreeSet<String> = user
        .body
        .iter()
        .filter_map(|s| match &s.kind {
            StmtKind::FuncDef { name, .. } | StmtKind::ClassDef { name, .. } => Some(name.clone()),
            _ => None,
        })
        .chain(stores(&user.body))
        .collect();
    let mut edits: BTreeMap<usize, (usize, String)> = BTreeMap::new();
    let mut edit = |start: usize, name: &str, mark: &str| {
        assert_eq!(
            &src[start..start + name.len()],
            name,
            "a span that is not the name `{name}`"
        );
        edits.insert(start, (start + name.len(), format!("{name}{MARK}{mark}")));
    };
    let mark_names = |body: &[Stmt],
                      bound: &BTreeSet<String>,
                      scope: &str,
                      edit: &mut dyn FnMut(usize, &str, &str)| {
        walk::walk_body_exprs(body, &mut |e| {
            if let ExprKind::Name(n) = &e.kind {
                if bound.contains(n) {
                    edit(e.span.start, n, scope);
                } else if module_bound.contains(n) {
                    edit(e.span.start, n, "m");
                }
            }
        })
    };
    mark_names(&user.body, &module_bound, "m", &mut edit);
    for (i, s) in user.body.iter().enumerate() {
        if let StmtKind::FuncDef {
            name, params, body, ..
        } = &s.kind
        {
            let at = s.span.start
                + "def ".len()
                + src[s.span.start..]
                    .find(&format!("def {name}"))
                    .expect("the def name");
            edit(at, name, "m");
            let scope = format!("s{i}");
            let mut bound = stores(body);
            for p in params {
                edit(p.span.start, &p.name, &scope);
                bound.insert(p.name.clone());
            }
            mark_names(body, &bound, &scope, &mut edit);
        }
    }
    let mut out = String::new();
    let mut at = 0;
    for (start, (end, new)) in edits {
        out.push_str(&src[at..start]);
        out.push_str(&new);
        at = end;
    }
    out.push_str(&src[at..]);
    (out, format!("{target}{MARK}m"))
}

/// The identifiers bound or read in ONE scope: the def's own parameters (for a function scope) and every name of
/// the same-scope statements (a nested `def` / `class` body is another scope: not walked), plus the `def` /
/// `class` names the scope binds. Annotations are type syntax, not a binding or a read: not collected.
fn scope_idents(params: &[pyths_syntax::ast::Param], body: &[Stmt]) -> BTreeSet<String> {
    let mut out: BTreeSet<String> = params.iter().map(|p| p.name.clone()).collect();
    walk::walk_stmts(body, &mut |s| match &s.kind {
        StmtKind::FuncDef { name, .. } | StmtKind::ClassDef { name, .. } => {
            out.insert(name.clone());
        }
        StmtKind::Import { names } => out.extend(
            names
                .iter()
                .map(|a| a.alias.clone().unwrap_or(a.name.clone())),
        ),
        StmtKind::Try { handlers, .. } => {
            out.extend(handlers.iter().filter_map(|h| h.name.clone()))
        }
        StmtKind::Global(ns) | StmtKind::Nonlocal(ns) => out.extend(ns.iter().cloned()),
        _ => {}
    });
    walk::walk_body_exprs(body, &mut |e| match &e.kind {
        ExprKind::Name(n) => {
            out.insert(n.clone());
        }
        ExprKind::Lambda { params, .. } => out.extend(params.iter().map(|p| p.name.clone())),
        _ => {}
    });
    out
}

/// The names a helper scope reads but does not bind (they resolve in the MODULE scope, where the user writes).
fn free_reads(params: &[pyths_syntax::ast::Param], body: &[Stmt]) -> BTreeSet<String> {
    let mut local: BTreeSet<String> = params.iter().map(|p| p.name.clone()).collect();
    walk::walk_stmts(body, &mut |s| {
        if let StmtKind::Assign { targets, .. } = &s.kind {
            for t in targets {
                if let ExprKind::Name(n) = &t.kind {
                    local.insert(n.clone());
                }
            }
        }
    });
    scope_idents(&[], body)
        .into_iter()
        .filter(|n| !local.contains(n))
        .collect()
}

/// The builtins a helper body may read free: the exception it raises (the helpers' `raise TypeError()`).
const HELPER_BUILTINS: &[&str] = &["TypeError"];

/// The user module and its specialised module, the target's name in both, for `src` / `spec` (marked first when
/// `mark`).
fn specialised(src: &str, spec: &str, mark: bool) -> (Module, Module, String) {
    let target = spec.split(['@', ':']).next().expect("the spec's function");
    let (src, spec, target) = if mark {
        let (marked, t) = mark_user_bindings(src, target);
        let spec = spec.replacen(target, &t, 1);
        (marked, spec, t)
    } else {
        (src.to_string(), spec.to_string(), target.to_string())
    };
    let user = pyths_parser::parse(&src).expect("the source parses");
    let (m, plan) = engine::specialise(&user, &helpers(), &EngineSpec::parse(&spec).expect("spec"))
        .expect("the corpus specialises");
    assert_eq!(plan.target, target);
    (user, m, target)
}

fn def_of(module: &Module, name: &str) -> (Vec<pyths_syntax::ast::Param>, Vec<Stmt>, Option<Expr>) {
    module
        .body
        .iter()
        .find_map(|s| match &s.kind {
            StmtKind::FuncDef {
                name: n,
                params,
                body,
                return_type,
                ..
            } if n == name => Some((params.clone(), body.clone(), return_type.clone())),
            _ => None,
        })
        .expect("the def")
}

/// The scope-checked namespace invariant: every identifier bound or read in a scope of the specialised module `m`
/// that the user (the MARKED `user` module) did not write in THAT scope, and is not an `ENGINE_NS` name, as
/// `(scope, identifier)`.
///
/// * module scope: every top-level binding (`def` / `class` / `import` / assignment) and read is the user's, or
///   `ENGINE_NS`;
/// * the target: every parameter and every name its body binds or reads is one the user wrote in the target, or
///   `ENGINE_NS`; its annotations are exactly the observed scalar types (synthesised type syntax);
/// * each engine helper: its own parameters / locals are a scope the user never writes in (no marked user name may
///   appear there), and every name it reads FREE -- resolved in the module scope, where the user writes -- is
///   `ENGINE_NS` or one of `HELPER_BUILTINS`.
fn scoped_check(user: &Module, m: &Module, target: &str) -> Vec<(String, String)> {
    let ns = |n: &str| n.starts_with(ENGINE_NS);
    let mut bad = Vec::new();
    let user_module = scope_idents(&[], &user.body);
    for n in scope_idents(&[], &m.body) {
        if !user_module.contains(&n) && !ns(&n) {
            bad.push(("module".to_string(), n));
        }
    }
    let (up, ub, _) = def_of(user, target);
    let (tp, tb, tr) = def_of(m, target);
    let user_target = scope_idents(&up, &ub);
    for n in scope_idents(&tp, &tb) {
        if !user_target.contains(&n) && !ns(&n) {
            bad.push(("target".to_string(), n));
        }
    }
    for a in tp
        .iter()
        .filter_map(|p| p.annotation.as_deref())
        .chain(tr.as_ref())
    {
        if !matches!(&a.kind, ExprKind::Name(n) if matches!(n.as_str(), "int" | "float" | "bool")) {
            bad.push(("target annotation".to_string(), format!("{a:?}")));
        }
    }
    let user_defs: BTreeSet<&str> = user
        .body
        .iter()
        .filter_map(|s| match &s.kind {
            StmtKind::FuncDef { name, .. } => Some(name.as_str()),
            _ => None,
        })
        .collect();
    for s in &m.body {
        if let StmtKind::FuncDef {
            name, params, body, ..
        } = &s.kind
        {
            if user_defs.contains(name.as_str()) {
                continue; // a user scope (the target is checked above; a sibling def is the user's own code)
            }
            let scope = format!("helper {name}");
            for n in scope_idents(params, body)
                .into_iter()
                .filter(|n| n.contains(MARK))
            {
                bad.push((scope.clone(), n));
            }
            for n in free_reads(params, body) {
                if !ns(&n) && !HELPER_BUILTINS.contains(&n.as_str()) {
                    bad.push((scope.clone(), n));
                }
            }
        }
    }
    bad.sort();
    bad.dedup();
    bad
}

fn scoped_violations(src: &str, spec: &str) -> Vec<(String, String)> {
    let (user, m, target) = specialised(src, spec, true);
    scoped_check(&user, &m, &target)
}

/// The pre-r1 check, kept ONLY as the control below: every user-source spelling subtracted module-wide (the
/// top-level names and every `def`'s parameters), and the target walked through its header alone (`walk_stmts`
/// never enters a `def` body).
fn legacy_check(user: &Module, m: &Module, target: &str) -> Vec<String> {
    let header = |body: &[Stmt]| -> BTreeSet<String> {
        let mut out = BTreeSet::new();
        walk::walk_stmts(body, &mut |s| {
            if let StmtKind::FuncDef { name, params, .. } = &s.kind {
                out.insert(name.clone());
                out.extend(params.iter().map(|p| p.name.clone()));
            }
        });
        walk::walk_body_exprs(body, &mut |e| {
            if let ExprKind::Name(n) = &e.kind {
                out.insert(n.clone());
            }
        });
        out
    };
    let theirs = header(&user.body);
    let t = m
        .body
        .iter()
        .find(|s| matches!(&s.kind, StmtKind::FuncDef { name, .. } if name == target))
        .expect("the target");
    let mut seen = header(std::slice::from_ref(t));
    seen.extend(m.body.iter().filter_map(|s| match &s.kind {
        StmtKind::FuncDef { name, .. } => Some(name.clone()),
        _ => None,
    }));
    seen.into_iter()
        .filter(|n| !theirs.contains(n) && !n.starts_with(ENGINE_NS))
        .filter(|n| !matches!(n.as_str(), "int" | "float" | "bool" | "None" | "TypeError"))
        .collect()
}

/// A planted synthesis defect: an identifier the "engine" adds to the specialised module, spelled like something
/// the user wrote in ANOTHER scope.
#[derive(Clone, Copy, Debug)]
enum Plant {
    /// a hidden target parameter spelled like a sibling `def`'s parameter
    ParamLikeSiblingParam,
    /// a hidden target parameter spelled like a user top-level `def`
    ParamLikeUserDef,
    /// a target read (a call) of a name spelled like a sibling `def`'s parameter
    ReadLikeSiblingParam,
    /// an appended helper `def` spelled like a sibling `def`'s parameter
    HelperLikeSiblingParam,
}

/// The kernel the plants act on: a target with a slot lane and an UNCALLED sibling `def h(v)`.
const PLANT_SRC: &str =
    "def h(v: int) -> int:\n    return v + 1\n\ndef t(x: int | None) -> int:\n    if x is None:\n        return -1\n    return x\n";
const PLANT_SPEC: &str = "t:int | None";

/// Plant `p` into the specialised module `m` of the (marked or unmarked) user module, spelled with the user's
/// UNMARKED names (`v`, `h`): what an engine that synthesised a plain name would emit.
fn plant(m: &mut Module, target: &str, p: Plant) {
    let idx = m
        .body
        .iter()
        .position(|s| matches!(&s.kind, StmtKind::FuncDef { name, .. } if name == target))
        .expect("the target");
    let helper_at = m.body.len() - 1;
    match p {
        Plant::HelperLikeSiblingParam => {
            let mut h = m.body[helper_at].clone();
            if let StmtKind::FuncDef { name, .. } = &mut h.kind {
                *name = "v".to_string();
            }
            m.body.push(h);
        }
        _ => {
            let StmtKind::FuncDef { params, body, .. } = &mut m.body[idx].kind else {
                unreachable!()
            };
            match p {
                Plant::ParamLikeSiblingParam | Plant::ParamLikeUserDef => {
                    let mut q = params.last().expect("a kind parameter").clone();
                    q.name = if matches!(p, Plant::ParamLikeUserDef) {
                        "h"
                    } else {
                        "v"
                    }
                    .to_string();
                    params.push(q);
                }
                Plant::ReadLikeSiblingParam => {
                    let sp = body[0].span;
                    let call = Expr::new(
                        ExprKind::Call {
                            func: Box::new(Expr::name("v", sp)),
                            args: vec![],
                            kwargs: vec![],
                            optional: false,
                        },
                        sp,
                    );
                    body.insert(0, Stmt::new(StmtKind::Expr(call), sp));
                }
                Plant::HelperLikeSiblingParam => unreachable!(),
            }
        }
    }
}

/// The class of a PRE-FIX (`__pyths_<base>`) spelling: `f<i>` a field variable, `k` / `k<i>` a kind, anything
/// else a helper.
fn class_of_pre_fix(n: &str) -> Option<NameClass> {
    let rest = n.strip_prefix(RESERVED_PREFIX)?;
    let digits = |s: &str| s.chars().all(|c| c.is_ascii_digit());
    Some(match rest.split_at(1) {
        ("f", d) if !d.is_empty() && digits(d) => NameClass::Field,
        ("k", d) if digits(d) => NameClass::Kind,
        _ => NameClass::Helper,
    })
}

/// (source, spec, has projected fields, has slot lanes): K1 / K2, plain / None / NA slots, two slots, an Optional
/// return, a constant, `isnan`, a module-level import.
const CORPUS: &[(&str, &str, bool, bool)] = &[
    ("def d(x: float) -> float:\n    return x * 2.0\n", "d:float", false, false),
    (
        "import math\n\ndef k(x: float | None) -> int:\n    return 2 if x is None else (1 if math.isnan(x) else 0)\n",
        "k:float | None",
        false,
        true,
    ),
    ("def g(x: int) -> int | None:\n    return None if x < 0 else x\n", "g:int", false, false),
    ("def s(x: int, c: int) -> int:\n    return x * c\n", "s:int;int", false, false),
    ("def t(x: int | None) -> int:\n    return x + 1\n", "t:int | NA", false, true),
    (
        "def b(x: int | None) -> bool:\n    if x:\n        return True\n    return x == 3\n",
        "b:int | None",
        false,
        true,
    ),
    (
        "def r(row) -> int:\n    a = row[\"a\"]\n    return a + row[\"b\"]\n",
        "r@row:row[\"a\"]: int | None;row[\"b\"]: int | None",
        true,
        true,
    ),
    (
        "def q(row, c: float) -> float | None:\n    if row[\"p\"] is None:\n        return None\n    return row[\"p\"] * c + row.w\n",
        "q@row:row[\"p\"]: float | None;row[\"w\"]: float | NA;float",
        true,
        true,
    ),
];

/// Kernels whose user body spells a pre-fix synthesised name (the witnesses' collisions), with the class whose
/// mutant re-creates the duplicate.
const COLLIDING: &[(&str, &str, NameClass)] = &[
    (
        "def f(row) -> int:\n    __pyths_f0 = 100\n    return row[\"a\"] + __pyths_f0\n",
        A,
        NameClass::Field,
    ),
    (
        "def e(x: int | None) -> int:\n    __pyths_k = 0\n    if x is None:\n        return -1\n    return x + __pyths_k\n",
        "e:int | None",
        NameClass::Kind,
    ),
];

fn corpus_red(mask: u8) -> Vec<(usize, Vec<(String, String)>)> {
    with_mutant(mask, || {
        CORPUS
            .iter()
            .enumerate()
            .map(|(i, (src, spec, _, _))| (i, scoped_violations(src, spec)))
            .filter(|(_, v)| !v.is_empty())
            .collect()
    })
}

#[test]
fn every_synthesised_identifier_is_in_the_engine_namespace_in_every_scope() {
    assert_eq!(corpus_red(0), vec![]);
    for (src, spec, _) in COLLIDING {
        assert_eq!(scoped_violations(src, spec), vec![], "{src}");
    }
}

#[test]
fn each_class_mutant_turns_exactly_its_own_corpus_subset_red() {
    for class in NameClass::ALL {
        let want: Vec<usize> = CORPUS
            .iter()
            .enumerate()
            .filter(|(_, (_, _, fields, slots))| match class {
                NameClass::Field => *fields,
                NameClass::Kind => *slots,
                NameClass::Helper => true,
            })
            .map(|(i, _)| i)
            .collect();
        assert!(!want.is_empty(), "{class:?}: no corpus kernel of its own");
        let red = corpus_red(class.bit());
        assert_eq!(
            red.iter().map(|(i, _)| *i).collect::<Vec<_>>(),
            want,
            "the {class:?} mutant's RED subset: {red:?}"
        );
        for (i, v) in &red {
            for (scope, n) in v {
                assert_eq!(
                    class_of_pre_fix(n),
                    Some(class),
                    "kernel {i}: `{n}` ({scope}) flagged under the {class:?} mutant is not of that class"
                );
            }
        }
    }
}

#[test]
fn the_scoped_check_flags_each_class_where_the_user_body_spells_the_pre_fix_name() {
    for (src, spec, class) in COLLIDING {
        let scoped = with_mutant(class.bit(), || scoped_violations(src, spec));
        assert!(
            scoped
                .iter()
                .any(|(scope, n)| scope == "target" && class_of_pre_fix(n) == Some(*class)),
            "{class:?}: the scoped check missed the synthesised duplicate: {scoped:?}"
        );
    }
}

#[test]
fn a_planted_duplicate_of_a_user_spelling_is_red_scoped_and_masked_by_the_pre_r1_subtraction() {
    // both checks are GREEN on the unplanted kernel (the premise)
    let (mu, mm, mt) = specialised(PLANT_SRC, PLANT_SPEC, true);
    let (lu, lm, lt) = specialised(PLANT_SRC, PLANT_SPEC, false);
    assert_eq!(scoped_check(&mu, &mm, &mt), vec![]);
    assert_eq!(legacy_check(&lu, &lm, &lt), Vec::<String>::new());
    for p in [
        Plant::ParamLikeSiblingParam,
        Plant::ParamLikeUserDef,
        Plant::ReadLikeSiblingParam,
        Plant::HelperLikeSiblingParam,
    ] {
        let (mut m1, mut l1) = (mm.clone(), lm.clone());
        plant(&mut m1, &mt, p);
        plant(&mut l1, &lt, p);
        let scoped = scoped_check(&mu, &m1, &mt);
        assert!(
            !scoped.is_empty(),
            "{p:?}: the scoped check missed the planted duplicate"
        );
        // the discriminating half: the pre-r1 subtraction is blind to the same plant
        assert_eq!(
            legacy_check(&lu, &l1, &lt),
            Vec::<String>::new(),
            "{p:?}: the control's premise"
        );
    }
}

#[test]
fn a_non_colliding_kernel_emits_the_same_bytes_as_the_pre_fix_spelling() {
    for (src, spec, _, _) in CORPUS {
        let fixed = compile(src, spec).expect("compiles");
        let pre_fix = with_mutant(ALL_CLASSES, || compile(src, spec)).expect("compiles");
        assert!(
            fixed == pre_fix,
            "`{spec}`: the namespace move changed the emitted bytes"
        );
    }
}
