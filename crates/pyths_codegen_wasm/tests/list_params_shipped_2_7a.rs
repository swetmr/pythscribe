//! Spine 2.7a M-B (plan `plans/PLAN_spine_2_7a.md` §1.10, §5 M-B, should-fix 8): the (G-a)/(G-b)/(G-c)
//! soundness gates against the committed `py -3.14` oracle, stated on the row read from the SHIPPED
//! `pyths.abi` section of the COMPILED module (`codegen_wasm` → `abi::read_abi_sections` → `exports` → the
//! row by `name`). This REPLACES the M-A pure-API driver (deleted from `pyths_hir/tests/list_params_2_7a.rs`):
//! from M-B on, the gate binds what a host actually reads, not a model of it.
//!
//! Domain: a row exists only for an export the compiler ADMITTED; a kernel it does not admit ships no row,
//! so no host derives W from it — those kernels are counted (`unshipped`) and floor-pinned, never dropped
//! silently. The paired controls: a declaration edit (both directions, every build), and — under
//! `--features test-faults` (`scripts/pip_suite_gate.sh` runs it) — the compiler mutants (g)(h)(k)(l) and
//! `abi_rows_dropped`, each delivered through the `test_faults` registry (`set_thread`) and each going RED
//! THROUGH THE SHIPPED SECTION.

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::path::{Path, PathBuf};

use pyths_codegen_wasm::{abi, codegen_wasm};
use serde_json::Value;

fn root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../..")
}

fn read(rel: &str) -> String {
    std::fs::read_to_string(root().join(rel)).unwrap_or_else(|e| panic!("read {rel}: {e}"))
}

// ---------------------------------------------------------------------------------------------------
// the oracle (committed JSON) and the declaration
// ---------------------------------------------------------------------------------------------------

struct Kernel {
    id: String,
    kind: String,
    tag: Option<String>,
    source: String,
    /// the repo file the source is READ from (a `path` kernel), `None` for a committed literal
    path: Option<String>,
    f: String,
    py: bool,
    py_set: BTreeSet<usize>,
}

fn oracle() -> Vec<Kernel> {
    let doc: Value =
        serde_json::from_str(&read("tests/fixtures/spine_2_7a/list_param_oracle.json")).unwrap();
    assert_eq!(
        doc["oracle"], "CPython 3.14",
        "the oracle is py -3.14 only (Q-4)"
    );
    doc["kernels"]
        .as_array()
        .unwrap()
        .iter()
        .map(|k| Kernel {
            id: k["id"].as_str().unwrap().into(),
            kind: k["kind"].as_str().unwrap().into(),
            tag: k.get("tag").and_then(Value::as_str).map(str::to_string),
            source: match k.get("source").and_then(Value::as_str) {
                Some(s) => s.to_string(),
                None => read(k["path"].as_str().unwrap()),
            },
            path: match k.get("source") {
                Some(_) => None,
                None => k.get("path").and_then(Value::as_str).map(str::to_string),
            },
            f: k["fn"].as_str().unwrap().into(),
            py: k["py"].as_bool().unwrap(),
            py_set: k["PY"]
                .as_array()
                .unwrap()
                .iter()
                .map(|v| v.as_u64().unwrap() as usize)
                .collect(),
        })
        .collect()
}

#[derive(Clone)]
struct DeclRow {
    key: String,
    class: String,
}

fn declaration() -> Vec<DeclRow> {
    let doc: Value = serde_json::from_str(&read("tests/fixtures/rs_declaration.json")).unwrap();
    doc["rows"]
        .as_array()
        .unwrap()
        .iter()
        .map(|r| DeclRow {
            key: r["key"].as_str().unwrap().into(),
            class: r["class"].as_str().unwrap().into(),
        })
        .collect()
}

// ---------------------------------------------------------------------------------------------------
// the SHIPPED row
// ---------------------------------------------------------------------------------------------------

#[derive(Debug, Clone, PartialEq, Eq)]
struct ShippedRow {
    mutates: BTreeSet<usize>,
    /// the `EscapeClass` prefix of `mutates_reason` (`"Alias: ..."` → `Alias`), `None` when null.
    class: Option<String>,
}

/// What one compile shipped: the rows of its `pyths.abi` section by export name (`None` when the section
/// carries no `exports` field), and whether `WasmCodegenOutput.exports_rows` IS that section.
struct Shipped {
    rows: Option<HashMap<String, ShippedRow>>,
    /// `row_contract_problems` over every shipped row (review r1 SF2a/SF2c).
    contract: Vec<String>,
    rows_match_output: bool,
    max_row_bytes: usize,
}

/// The section's `exception_uses` field (#585): export -> codes; empty when the module has none.
fn exception_uses(doc: &Value) -> BTreeMap<String, Vec<i32>> {
    serde_json::from_value(doc.get("exception_uses").cloned().unwrap_or_default())
        .unwrap_or_default()
}

fn ship(src: &str) -> Option<Shipped> {
    let module = pyths_parser::parse(src).ok()?;
    let out = codegen_wasm(&module);
    if out.wasm.is_empty() {
        return Some(Shipped {
            rows: Some(HashMap::new()),
            contract: vec![],
            rows_match_output: out.exports_rows.is_empty(),
            max_row_bytes: 0,
        });
    }
    let secs = abi::read_abi_sections(&out.wasm);
    assert_eq!(secs.len(), 1, "exactly one pyths.abi section");
    let doc: Value = serde_json::from_slice(&secs[0]).expect("the section is JSON");
    let uses = exception_uses(&doc);
    // #585: `exception_uses` names only this module's exports and its own exception rows (its content per export is
    // gated by test_custom_exc_585_r6.py / _r7.py); every other byte of the section must be the output's rows
    let uses_known = uses.iter().all(|(export, codes)| {
        doc["exports"]
            .as_array()
            .is_none_or(|rows| rows.iter().any(|r| r["name"] == export.as_str()))
            && codes
                .iter()
                .all(|c| (0..out.exception_rows.len() as i32).contains(&(c - 100)))
    });
    let base = abi::abi_section_json_with_exceptions(&out.exports_rows, &out.exception_rows);
    let rows_match_output =
        uses_known && secs[0] == abi::with_exception_uses(base, &uses).as_bytes();
    let Some(exports) = doc.get("exports").and_then(Value::as_array) else {
        return Some(Shipped {
            rows: None,
            contract: vec![],
            rows_match_output,
            max_row_bytes: 0,
        });
    };
    let mut rows = HashMap::new();
    let mut max_row_bytes = 0;
    let mut contract = Vec::new();
    for r in exports {
        contract.extend(row_contract_problems(r));
        max_row_bytes = max_row_bytes.max(r.to_string().len());
        let name = r["name"].as_str().expect("row name").to_string();
        let mutates = r["mutates"]
            .as_array()
            .expect("row mutates")
            .iter()
            .map(|v| v.as_u64().unwrap() as usize)
            .collect();
        let class = match &r["mutates_reason"] {
            Value::Null => None,
            Value::String(s) => Some(s.split(':').next().unwrap().to_string()),
            other => panic!("mutates_reason must be a string or null, got {other}"),
        };
        rows.insert(name, ShippedRow { mutates, class });
    }
    Some(Shipped {
        rows: Some(rows),
        contract,
        rows_match_output,
        max_row_bytes,
    })
}

/// The per-row contract every SHIPPED row must satisfy, read from the row ALONE (review r1 SF2):
///  * (SF2c) `mutates ⊆ {i | params[i] is spelled `list[...]` / `Array[...]`}` — the §1.3 reader invariant,
///    stated at the writer; and a reasoned row writes back EVERY such index;
///  * (SF2a) the SCALAR-ELEMENT coupling: every list param is `list[int|float|bool]` and every Array param is
///    `Array[<dtype>, 1|2]`. The walk's R1 admits `p[i]` as a VALUE for any index, which is sound ONLY while the
///    element is a scalar (`row = grid[i]; row[j] = v` on a `list[list[int]]` is `Ok, written = {}` while CPython
///    mutates `grid` — issue filed). Admission refuses every mutable-element param today; the day it admits one,
///    this leg is RED before a narrowed row can ship.
fn row_contract_problems(r: &Value) -> Vec<String> {
    let name = r["name"].as_str().unwrap_or("?");
    let params: Vec<&str> = r["params"]
        .as_array()
        .map(|a| a.iter().filter_map(Value::as_str).collect())
        .unwrap_or_default();
    let mutates: BTreeSet<usize> = r["mutates"]
        .as_array()
        .map(|a| {
            a.iter()
                .filter_map(|v| v.as_u64().map(|x| x as usize))
                .collect()
        })
        .unwrap_or_default();
    let tracked: BTreeSet<usize> = params
        .iter()
        .enumerate()
        .filter(|(_, p)| p.starts_with("list[") || p.starts_with("Array["))
        .map(|(i, _)| i)
        .collect();
    let mut bad = Vec::new();
    if !mutates.is_subset(&tracked) {
        bad.push(format!(
            "{name}: mutates {mutates:?} ⊄ the list/Array-spelled params {tracked:?} ({params:?})"
        ));
    }
    if !r["mutates_reason"].is_null() && mutates != tracked {
        bad.push(format!(
            "{name}: a reasoned row must write back every list/Array param {tracked:?}, got {mutates:?}"
        ));
    }
    for p in &params {
        let scalar_list = matches!(*p, "list[int]" | "list[float]" | "list[bool]");
        let scalar_array = p.starts_with("Array[") && (p.ends_with(", 1]") || p.ends_with(", 2]"));
        if (p.starts_with("list[") && !scalar_list) || (p.starts_with("Array[") && !scalar_array) {
            bad.push(format!(
                "{name}: param `{p}` has a NON-SCALAR element: the R1 element-read rule is unsound for it"
            ));
        }
    }
    bad
}

#[derive(Default, Debug)]
struct GateReport {
    /// (G-a): `¬py ⇒ Err` and `mutates ⊇ PY`, every shipped row.
    ga: Vec<String>,
    /// (G-b): `{py ∧ Err} == DECLARED` both directions (+ class), and `py ∧ Ok ⇒ mutates == PY`.
    gb: Vec<String>,
    /// (G-c): each declared spot kernel individually `py ∧ Err` with its class, on its shipped row.
    gc: Vec<String>,
    /// a compiled module whose section carries no `exports` field (table-less) or whose rows are not
    /// `exports_rows` — the writer itself is wrong.
    writer: Vec<String>,
    unparsed: Vec<String>,
    /// unparsed kernels READ from a conformance-harness scaffolding module (`is_harness_scaffolding`):
    /// reported, never counted against the unparsed floor.
    scaffolding_unparsed: Vec<String>,
    /// kernels the compiler did not admit (no row shipped, no W derived).
    unshipped: Vec<String>,
    /// declared keys none of whose kernels ships a row: outside the shipped domain; each is pinned on
    /// the analysis by its named RS SPOT (`pyths_hir/tests/list_params_2_7a.rs::rs*`, (G-c) per kernel).
    declared_unshipped: Vec<String>,
    /// declared keys witnessed as py ∧ Err on a SHIPPED row.
    declared_shipped: Vec<String>,
    shipped: usize,
    shipped_tracked: usize,
    max_row_bytes: usize,
}

fn gates(kernels: &[Kernel], decl: &[DeclRow]) -> GateReport {
    let mut rep = GateReport::default();
    let declared: BTreeMap<&str, &DeclRow> = decl.iter().map(|r| (r.key.as_str(), r)).collect();
    let mut seen_py_err: HashSet<String> = HashSet::new();
    let mut shipped_keys: HashSet<String> = HashSet::new();
    let mut cache: HashMap<String, Option<Shipped>> = HashMap::new();
    for k in kernels {
        let shipped = cache
            .entry(k.source.clone())
            .or_insert_with(|| ship(&k.source));
        let Some(shipped) = shipped else {
            if is_harness_scaffolding(k) {
                rep.scaffolding_unparsed.push(k.id.clone());
            } else {
                rep.unparsed.push(k.id.clone());
            }
            continue;
        };
        rep.writer
            .extend(shipped.contract.iter().map(|c| format!("{}: {c}", k.id)));
        if !shipped.rows_match_output {
            rep.writer.push(format!(
                "{}: the shipped section is not `exports_rows`",
                k.id
            ));
        }
        rep.max_row_bytes = rep.max_row_bytes.max(shipped.max_row_bytes);
        let Some(rows) = &shipped.rows else {
            rep.writer
                .push(format!("{}: compiled module is TABLE-LESS", k.id));
            continue;
        };
        let Some(row) = rows.get(&k.f) else {
            rep.unshipped.push(k.id.clone());
            continue;
        };
        rep.shipped += 1;
        if !k.py_set.is_empty() || row.class.is_some() || !row.mutates.is_empty() {
            rep.shipped_tracked += 1;
        }
        if !k.py && row.class.is_none() {
            rep.ga.push(format!(
                "{}: Python refuses but the shipped row narrows (¬py ∧ Ok)",
                k.id
            ));
        }
        if !row.mutates.is_superset(&k.py_set) {
            rep.ga.push(format!(
                "{}: shipped mutates {:?} ⊉ PY {:?}",
                k.id, row.mutates, k.py_set
            ));
        }
        let key = match (&k.kind[..], &k.tag) {
            ("pbt", Some(t)) => format!("tag:{t}"),
            ("pbt", None) => format!("tag:<none>#{}", k.id),
            _ => k.id.clone(),
        };
        shipped_keys.insert(key.clone());
        match (&row.class, k.py) {
            (Some(class), true) => {
                seen_py_err.insert(key.clone());
                match declared.get(key.as_str()) {
                    None => rep.gb.push(format!(
                        "{}: py ∧ Err({class}) on an UNDECLARED kernel ({key})",
                        k.id
                    )),
                    Some(d) if &d.class != class => rep
                        .gb
                        .push(format!("{}: class {class} != declared {}", k.id, d.class)),
                    Some(_) => {}
                }
            }
            (None, true) => {
                if declared.contains_key(key.as_str()) {
                    rep.gb.push(format!(
                        "{}: DECLARED ({key}) but the shipped row is narrowed (py ∧ Ok)",
                        k.id
                    ));
                }
                if row.mutates != k.py_set {
                    rep.gb.push(format!(
                        "{}: py ∧ Ok but shipped mutates {:?} != PY {:?}",
                        k.id, row.mutates, k.py_set
                    ));
                }
            }
            (_, false) => {
                if declared.contains_key(key.as_str()) {
                    rep.gb
                        .push(format!("{}: DECLARED ({key}) but Python refuses it", k.id));
                }
            }
        }
        if let Some(d) = declared.get(key.as_str()) {
            if key.starts_with("spot:") && !(k.py && row.class.as_deref() == Some(&d.class)) {
                rep.gc.push(format!(
                    "{}: expected py ∧ Err({}) on the shipped row, got py={} class={:?}",
                    k.id, d.class, k.py, row.class
                ));
            }
        }
    }
    // the other direction: every declared key that SHIPS is witnessed as py ∧ Err on its shipped row(s)
    for d in decl {
        if !shipped_keys.contains(&d.key) {
            rep.declared_unshipped.push(d.key.clone());
        } else if seen_py_err.contains(&d.key) {
            rep.declared_shipped.push(d.key.clone());
        } else {
            rep.gb.push(format!(
                "declared {} ships but never appears as py ∧ Err on a shipped row",
                d.key
            ));
        }
    }
    rep
}

/// The conformance HARNESS's own modules (`tests/conformance/<module>.py`: the corpus runner, its
/// normaliser, its evidence emitter) are CPython-run tooling the compiler was never meant to compile, so
/// one that stops parsing (an `rf"..."` regex, ...) says nothing about the compiler. The rule is narrow by
/// construction: only a kernel whose source is READ from such a file (a committed literal never
/// qualifies, whatever its id names), and only a file DIRECTLY in tests/conformance/ (the corpus PROGRAMS
/// live in its subdirectories and stay counted). A scaffolding kernel that parses is gated like any other.
fn is_harness_scaffolding(k: &Kernel) -> bool {
    k.path
        .as_deref()
        .and_then(|p| p.strip_prefix("tests/conformance/"))
        .is_some_and(|rest| !rest.contains('/') && rest.ends_with(".py"))
}

/// The unparsed floor: at most 3 oracle kernels the compiler cannot parse (harness scaffolding excluded).
fn unparsed_floor(rep: &GateReport) -> Result<(), String> {
    if rep.unparsed.len() <= 3 {
        Ok(())
    } else {
        Err(format!(
            "pyths no longer parses {} oracle kernels:\n{}",
            rep.unparsed.len(),
            rep.unparsed.join("\n")
        ))
    }
}

fn assert_floors(ks: &[Kernel], rep: &GateReport) {
    if let Err(e) = unparsed_floor(rep) {
        panic!("{e}");
    }
    // anti-shrink floors: the shipped differential keeps running over a real population (a compiler that
    // stops admitting the corpus, or an emptied oracle, turns this RED, never vacuously green)
    assert!(
        rep.shipped >= 300,
        "only {} oracle kernels ship a row (unshipped: {})",
        rep.shipped,
        rep.unshipped.len()
    );
    assert!(
        rep.shipped_tracked >= 200,
        "only {} shipped rows track a list param",
        rep.shipped_tracked
    );
    for kind in ["spot", "corpus", "pbt"] {
        assert!(
            ks.iter().any(|k| k.kind == kind),
            "the oracle lost its `{kind}` population"
        );
    }
    // the oracle's PBT productions (incl. the RS-tagged ones) keep their population (moved from M-A)
    for tag in ["rs1_alias", "rs2_shadow", "rs3_capture", "escape"] {
        assert!(
            ks.iter().filter(|k| k.tag.as_deref() == Some(tag)).count() >= 20,
            "the PBT generator under-produces `{tag}`"
        );
    }
    let pin = declared_pin_problems(&rep.declared_shipped, &rep.declared_unshipped);
    assert!(pin.is_empty(), "{}", pin.join("\n"));
}

/// Review r1 SF1: the declaration's split across the shipped domain is an EXACT pinned set, both sides — a
/// declared key that stops shipping, starts shipping, or SWAPS with another is RED (a count floor let a swap
/// through). Moving a key between the pins is a reviewed edit of these two constants.
const PIN_DECLARED_SHIPPED: &[&str] = &[
    "spot:alias_List_int",
    "spot:shadow_len",
    "tag:rs1_alias",
    "tag:rs2_shadow",
];
/// The declared RS keys the compiler does NOT admit today (no row ships; each is pinned on the analysis by its
/// named RS SPOT in `pyths_hir/tests/list_params_2_7a.rs`).
const PIN_DECLARED_UNSHIPPED: &[&str] = &[
    "spot:alias_bare_list",
    "spot:capture_g",
    "spot:capture_lambda",
    "spot:shadow_len_append",
    "spot:shadow_len_local",
    "tag:rs3_capture",
];

fn declared_pin_problems(shipped: &[String], unshipped: &[String]) -> Vec<String> {
    let sorted = |v: &[String]| {
        let mut v = v.to_vec();
        v.sort();
        v
    };
    let mut bad = Vec::new();
    if sorted(shipped) != PIN_DECLARED_SHIPPED {
        bad.push(format!(
            "declared keys witnessed on SHIPPED rows {:?} != pin {PIN_DECLARED_SHIPPED:?}",
            sorted(shipped)
        ));
    }
    if sorted(unshipped) != PIN_DECLARED_UNSHIPPED {
        bad.push(format!(
            "declared keys with NO shipped row {:?} != pin {PIN_DECLARED_UNSHIPPED:?}",
            sorted(unshipped)
        ));
    }
    bad
}

/// SF1's control: a swap (one key leaves the shipped side, another enters) and a shrink are both RED.
#[test]
fn control_declared_pins_catch_a_swap_and_a_shrink() {
    let own = |v: &[&str]| v.iter().map(|s| s.to_string()).collect::<Vec<_>>();
    assert!(
        declared_pin_problems(&own(PIN_DECLARED_SHIPPED), &own(PIN_DECLARED_UNSHIPPED)).is_empty()
    );
    let mut shipped = own(PIN_DECLARED_SHIPPED);
    let mut unshipped = own(PIN_DECLARED_UNSHIPPED);
    let moved = shipped.remove(0);
    let entered = unshipped.remove(0);
    shipped.push(entered);
    unshipped.push(moved);
    let swap = declared_pin_problems(&shipped, &unshipped);
    assert_eq!(
        swap.len(),
        2,
        "a same-count SWAP must be RED on both pins: {swap:?}"
    );
    let shrink = declared_pin_problems(
        &own(&PIN_DECLARED_SHIPPED[1..]),
        &own(PIN_DECLARED_UNSHIPPED),
    );
    assert_eq!(shrink.len(), 1, "{shrink:?}");
}

/// SF2's control: the per-row contract goes RED on a non-scalar element and on a write-back index that is
/// not a list/Array param, and on a reasoned row that narrows; a clean row is GREEN.
#[test]
fn control_row_contract_is_red_on_each_clause() {
    let row = |params: &str, mutates: &str, reason: &str| -> Value {
        serde_json::from_str(&format!(
            r#"{{"name":"k","kind":"scalar","kernel":"K1","params":{params},"returns":"int","mutates":{mutates},"mutates_reason":{reason},"frozen":false,"numrepr":null}}"#
        ))
        .unwrap()
    };
    assert!(row_contract_problems(&row(r#"["list[int]","int"]"#, "[0]", "null")).is_empty());
    assert!(row_contract_problems(&row(r#"["Array[uint8, 2]","int"]"#, "[]", "null")).is_empty());
    let nested = row_contract_problems(&row(r#"["list[list[int]]","int"]"#, "[]", "null"));
    assert!(
        nested.iter().any(|b| b.contains("NON-SCALAR")),
        "{nested:?}"
    );
    let scalar_idx = row_contract_problems(&row(r#"["list[int]","int"]"#, "[1]", "null"));
    assert!(scalar_idx.iter().any(|b| b.contains("⊄")), "{scalar_idx:?}");
    let narrowed =
        row_contract_problems(&row(r#"["list[int]","list[int]"]"#, "[0]", r#""Alias: x""#));
    assert!(
        narrowed.iter().any(|b| b.contains("reasoned row")),
        "{narrowed:?}"
    );
}

#[test]
fn soundness_gates_hold_on_the_shipped_section() {
    let ks = oracle();
    let rep = gates(&ks, &declaration());
    eprintln!(
        "kernels={} shipped={} shipped_tracked={} unshipped={} unparsed={} scaffolding_unparsed={} max_row_bytes={}",
        ks.len(),
        rep.shipped,
        rep.shipped_tracked,
        rep.unshipped.len(),
        rep.unparsed.len(),
        rep.scaffolding_unparsed.len(),
        rep.max_row_bytes
    );
    eprintln!(
        "unparsed: {:?}; harness scaffolding (not counted): {:?}",
        rep.unparsed, rep.scaffolding_unparsed
    );
    eprintln!(
        "declared: witnessed on shipped rows {:?}; outside the shipped domain (analysis RS SPOTs): {:?}",
        rep.declared_shipped, rep.declared_unshipped
    );
    assert!(rep.writer.is_empty(), "writer:\n{}", rep.writer.join("\n"));
    assert!(rep.ga.is_empty(), "(G-a) violated:\n{}", rep.ga.join("\n"));
    assert!(rep.gb.is_empty(), "(G-b) violated:\n{}", rep.gb.join("\n"));
    assert!(rep.gc.is_empty(), "(G-c) violated:\n{}", rep.gc.join("\n"));
    assert_floors(&ks, &rep);
    // §4: the section grows O(rows) — every row stays well under 1 KiB
    assert!(
        rep.max_row_bytes < 1024,
        "an exports row is {} bytes",
        rep.max_row_bytes
    );
}

/// Paired control of the scaffolding exclusion: it exempts ONLY harness-module kernels. Four unparsable
/// kernels read from a non-scaffolding file (a corpus program under tests/conformance/<suite>/, an
/// example module, a look-alike path) turn the floor RED; the same four read from a harness module stay
/// GREEN; and a committed LITERAL whose id names a harness module is still counted.
#[test]
fn control_unparsed_floor_exempts_only_harness_scaffolding() {
    let mk = |id: &str, path: Option<&str>| Kernel {
        id: id.into(),
        kind: "corpus".into(),
        tag: None,
        // unparsable by design: a template string is refused (`refusal:template-string`); `rf"{xs}"`, used
        // here before #757, parses now that raw f-strings are lexed (it compiles under CPython too)
        source: "def f(xs: list[int]) -> int:\n    return t\"{xs}\"\n".into(),
        path: path.map(str::to_string),
        f: "f".into(),
        py: false,
        py_set: BTreeSet::new(),
    };
    let decl = declaration();
    for path in [
        "tests/conformance/micropython/programs/basics/x.py",
        "examples/wasm-use-cases/kernels.py",
        "tests/conformance_extra.py",
    ] {
        let ks: Vec<Kernel> = (0..4)
            .map(|i| mk(&format!("file:{path}::f{i}"), Some(path)))
            .collect();
        let rep = gates(&ks, &decl);
        assert_eq!(rep.unparsed.len(), 4, "{path}: {:?}", rep.unparsed);
        assert!(
            unparsed_floor(&rep).is_err(),
            "{path}: 4 unparsed kernels must be RED"
        );
    }
    let ks: Vec<Kernel> = (0..4)
        .map(|i| {
            mk(
                &format!("file:tests/conformance/harness.py::f{i}"),
                Some("tests/conformance/harness.py"),
            )
        })
        .collect();
    let rep = gates(&ks, &decl);
    assert!(
        rep.unparsed.is_empty() && rep.scaffolding_unparsed.len() == 4,
        "{rep:?}"
    );
    assert!(unparsed_floor(&rep).is_ok());
    let ks: Vec<Kernel> = (0..4)
        .map(|i| mk(&format!("lit:tests/conformance/harness.py#{i}::f"), None))
        .collect();
    let rep = gates(&ks, &decl);
    assert_eq!(
        rep.unparsed.len(),
        4,
        "a literal is never scaffolding: {rep:?}"
    );
    assert!(unparsed_floor(&rep).is_err());
}

#[test]
fn control_declaration_edit_turns_gb_red_in_both_directions() {
    let ks: Vec<Kernel> = oracle().into_iter().filter(|k| k.kind == "spot").collect();
    // a reviewer-visible edit: claim `reverse_list` is RS-1 (escape-free on both sides)
    let mut decl = declaration();
    decl.push(DeclRow {
        key: "spot:reverse_list".into(),
        class: "Alias".into(),
    });
    let rep = gates(&ks, &decl);
    assert!(
        rep.gb.iter().any(|m| m.contains("spot:reverse_list")),
        "a declared kernel whose shipped row is narrowed must be RED: {:?}",
        rep.gb
    );
    // and dropping a row makes its kernel UNDECLARED
    let decl: Vec<DeclRow> = declaration()
        .into_iter()
        .filter(|r| r.key != "spot:shadow_len")
        .collect();
    let rep = gates(&ks, &decl);
    assert!(
        rep.gb
            .iter()
            .any(|m| m.contains("spot:shadow_len") && m.contains("UNDECLARED")),
        "{:?}",
        rep.gb
    );
}

// ---- the compiler mutants, THROUGH THE SHIPPED SECTION (test-faults builds only) ----

#[cfg(feature = "test-faults")]
mod faulted {
    use super::*;
    use pyths_codegen_wasm::test_faults::set_thread;

    fn faulted_report(fault: &str) -> GateReport {
        faulted_report_over(fault, &oracle())
    }

    fn faulted_report_over(fault: &str, kernels: &[Kernel]) -> GateReport {
        set_thread(Some(fault));
        let rep = gates(kernels, &declaration());
        set_thread(None);
        // T13 evidence: the gate's own RED output under the mutant (`--nocapture`)
        for (leg, v) in [("G-a", &rep.ga), ("G-b", &rep.gb), ("writer", &rep.writer)] {
            eprintln!(
                "[{fault}] {leg}: {} violation(s); first: {:?}",
                v.len(),
                v.first()
            );
        }
        rep
    }

    fn has_exception_uses(src: &str) -> bool {
        let Ok(module) = pyths_parser::parse(src) else {
            return false;
        };
        let out = codegen_wasm(&module);
        !out.wasm.is_empty()
            && abi::read_abi_sections(&out.wasm).iter().any(|s| {
                serde_json::from_slice::<Value>(s).is_ok_and(|d| !exception_uses(&d).is_empty())
            })
    }

    /// (g) `mutates_every_list_param`: a never-narrowing emitter puts undeclared kernels in py ∧ Err.
    #[test]
    fn control_fault_g_every_list_param_turns_gb_red_on_the_shipped_rows() {
        let rep = faulted_report("mutates_every_list_param");
        assert!(
            rep.gb.iter().any(|m| m.contains("UNDECLARED")),
            "(g) must put undeclared kernels in py ∧ Err: {:?}",
            rep.gb.first()
        );
    }

    /// (k) `mutates_narrow_trusted`: the shipped row narrows a Python-refused kernel.
    #[test]
    fn control_fault_k_narrow_trusted_turns_ga_red_on_the_shipped_rows() {
        let rep = faulted_report("mutates_narrow_trusted");
        assert!(
            rep.ga.iter().any(|m| m.contains("¬py ∧ Ok")),
            "(k) must narrow a Python-refused kernel: {:?}",
            rep.ga.first()
        );
    }

    /// (h) `mutates_misses_augassign` / (l) `mutates_immediate_base`: a write the shipped row drops.
    #[test]
    fn control_fault_h_and_l_turn_ga_red_on_the_shipped_rows() {
        for fault in ["mutates_misses_augassign", "mutates_immediate_base"] {
            let rep = faulted_report(fault);
            assert!(
                rep.ga.iter().any(|m| m.contains("⊉ PY")),
                "{fault} must under-report a write on the shipped row: {:?}",
                rep.ga.first()
            );
        }
    }

    /// `abi_rows_dropped`: the compiled module is TABLE-LESS and its section is not `exports_rows`.
    /// A module with `exception_uses` (#585) is left out: the writer splices that field before `exports`, so with the
    /// rows dropped it panics ("a tabled section carries `exports`") and ships nothing to judge. Since a function that
    /// raises or handles a class of its own module has no kernel, no oracle kernel carries `exception_uses` and the
    /// filter keeps every kernel; the guard below asserts what keeps the control non-vacuous (the judged set is the
    /// oracle, or more than 90% of it, and not empty), not that the filter removed something. The count of kernels
    /// with `exception_uses` is printed beside the kept count, so a later tree that has some again is visible.
    #[test]
    fn control_abi_rows_dropped_makes_the_writer_red() {
        let mut noted: HashMap<String, bool> = HashMap::new();
        let mut kernels = oracle();
        let all = kernels.len();
        kernels.retain(|k| {
            !*noted
                .entry(k.source.clone())
                .or_insert_with(|| has_exception_uses(&k.source))
        });
        let with_uses = all - kernels.len();
        eprintln!(
            "abi_rows_dropped control: {} of {all} kernels kept, {with_uses} with exception_uses",
            kernels.len()
        );
        assert!(
            !kernels.is_empty() && kernels.len() * 10 > all * 9,
            "{} of {all} kernels kept, {with_uses} with exception_uses",
            kernels.len()
        );
        let rep = faulted_report_over("abi_rows_dropped", &kernels);
        assert!(
            rep.writer.iter().any(|m| m.contains("TABLE-LESS")),
            "{:?}",
            rep.writer.first()
        );
        assert!(
            rep.writer
                .iter()
                .any(|m| m.contains("is not `exports_rows`")),
            "{:?}",
            rep.writer.first()
        );
    }
}
