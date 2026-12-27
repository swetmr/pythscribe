//! #493a M0 exit (plan §1 "Exit", validation V5): the ONE typing engine AGREES with the BASE
//! typers. For every function of every corpus module, `compute_type(repr_of(e))` equals the
//! BASE `expr_type(e)` at every non-`Mixed` expression — 0 disagreements — and the `Mixed`
//! census is written out (`NUMREPR_CENSUS_OUT`, the M1 refusal list).
//!
//! Corpora: `examples/`, `demos/` (`.ps` and `.py` that the pyths parser accepts), the
//! Livermore 24 (`tests/differential/livermore`), the wasm_net corpus and the v0.2.5-M4
//! Numba-admission kernels (both dumped by `wasm_net.py --dump-corpus` into
//! `tests/differential/wasm_net/corpus_dump/`).
//!
//! Two lanes share the disagreement list: the `expr_type` lane (A1 vs BASE, `… A1=… BASE=…`
//! rows) and the PRE-SCAN lane (review B1: the locals pre-scan's LIVE answer vs BASE,
//! `prescan … LIVE=… BASE=…` rows). At M0 the pre-scan's live answer is BASE; the A1 answer
//! is recorded as the M1 pre-scan census (`prescan_census`, written after the Mixed census).
//!
//! Anti-vacuity: (a) the corpus is pinned non-empty per lane (the Livermore count and the
//! dump count are asserted); (b) the paired controls live in-crate
//! (`src/numrepr_controls.rs`, `cfg(test)` thread-local mutants, run by `cargo test
//! --workspace`): `NEG_BOOL_IS_INT` must be RECORDED by the expr_type lane, and
//! `PRESCAN_A1_LIVE` must be recorded by the pre-scan lane on every B1 witness AND turn
//! `prescan_witnesses_admitted_set_is_base` RED.

use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};

use pyths_codegen_wasm::numrepr_report;

fn repo_root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../..")
        .canonicalize()
        .unwrap()
}

fn walk(dir: &Path, out: &mut Vec<PathBuf>) {
    let Ok(rd) = fs::read_dir(dir) else { return };
    for e in rd.flatten() {
        let p = e.path();
        let name = p.file_name().unwrap().to_string_lossy().to_string();
        if p.is_dir() {
            if matches!(
                name.as_str(),
                "node_modules"
                    | "__pythscribe__"
                    | "clones"
                    | ".scratch"
                    | "target"
                    | "dist"
                    | ".next"
            ) {
                continue;
            }
            walk(&p, out);
        } else if name.ends_with(".ps") || name.ends_with(".py") {
            out.push(p);
        }
    }
}

struct Lane {
    name: &'static str,
    files: Vec<PathBuf>,
    parsed: usize,
    emitted_fns: usize,
    disagreements: Vec<String>,
    census: Vec<String>,
    prescan_census: Vec<String>,
}

fn run_lane(name: &'static str, files: Vec<PathBuf>) -> Lane {
    let mut lane = Lane {
        name,
        files: files.clone(),
        parsed: 0,
        emitted_fns: 0,
        disagreements: vec![],
        census: vec![],
        prescan_census: vec![],
    };
    for f in &files {
        let Ok(src) = fs::read_to_string(f) else {
            continue;
        };
        // the pyths parser accepts a Python subset; a file it refuses is not a WASM corpus
        // entry (the count pins keep the lane from silently emptying).
        let Ok(module) = pyths_parser::parse(&src) else {
            continue;
        };
        lane.parsed += 1;
        let rep = numrepr_report(&module);
        let tag = f
            .strip_prefix(repo_root())
            .unwrap_or(f)
            .to_string_lossy()
            .replace('\\', "/");
        lane.emitted_fns += rep.emitted.len();
        lane.disagreements
            .extend(rep.disagreements.iter().map(|d| format!("{tag} :: {d}")));
        lane.census
            .extend(rep.census.iter().map(|c| format!("{tag} :: {c}")));
        lane.prescan_census
            .extend(rep.prescan_census.iter().map(|c| format!("{tag} :: {c}")));
    }
    lane
}

fn lanes() -> Vec<Lane> {
    let root = repo_root();
    let mut ex = Vec::new();
    walk(&root.join("examples"), &mut ex);
    walk(&root.join("demos"), &mut ex);
    ex.sort();
    let mut liv: Vec<PathBuf> = fs::read_dir(root.join("tests/differential/livermore"))
        .unwrap()
        .flatten()
        .map(|e| e.path())
        .filter(|p| p.extension().map(|x| x == "ps").unwrap_or(false))
        .collect();
    liv.sort();
    let dump = root.join("tests/differential/wasm_net/corpus_dump");
    let mut net: Vec<PathBuf> = fs::read_dir(&dump)
        .unwrap_or_else(|_| panic!("missing {} — run `python tests/differential/wasm_net/wasm_net.py --dump-corpus tests/differential/wasm_net/corpus_dump`", dump.display()))
        .flatten()
        .map(|e| e.path())
        .filter(|p| p.extension().map(|x| x == "ps").unwrap_or(false))
        .collect();
    net.sort();
    let (numba, wasm_net): (Vec<PathBuf>, Vec<PathBuf>) = net.into_iter().partition(|p| {
        p.file_name()
            .unwrap()
            .to_string_lossy()
            .starts_with("numba_")
    });
    vec![
        run_lane("examples+demos", ex),
        run_lane("livermore", liv),
        run_lane("wasm_net", wasm_net),
        run_lane("numba_admission", numba),
    ]
}

#[test]
fn a1_agrees_with_base_on_every_corpus() {
    let lanes = lanes();
    let mut census_out = String::new();
    let mut prescan_out = String::new();
    let mut all_bad = Vec::new();
    let mut summary = BTreeMap::new();
    for l in &lanes {
        summary.insert(
            l.name,
            (
                l.files.len(),
                l.parsed,
                l.emitted_fns,
                l.census.len(),
                l.prescan_census.len(),
            ),
        );
        for c in &l.prescan_census {
            prescan_out.push_str(c);
            prescan_out.push('\n');
        }
        all_bad.extend(l.disagreements.iter().cloned());
        for c in &l.census {
            census_out.push_str(c);
            census_out.push('\n');
        }
    }
    // Anti-vacuity: the corpus lanes are non-empty and actually emitted functions.
    let liv = &lanes[1];
    assert_eq!(
        liv.files.len(),
        24,
        "Livermore lane pinned at 24 `.ps` files (LFK 1-24)"
    );
    assert!(
        liv.emitted_fns >= 20,
        "Livermore lane emitted {} functions (expected >= 20)",
        liv.emitted_fns
    );
    let net = &lanes[2];
    assert!(
        net.files.len() >= 60,
        "wasm_net dump has {} modules (expected >= 60; re-run --dump-corpus)",
        net.files.len()
    );
    assert!(
        net.emitted_fns >= 150,
        "wasm_net lane emitted {} functions (expected >= 150)",
        net.emitted_fns
    );
    assert!(
        lanes[3].parsed >= 3,
        "numba lane parsed {} kernels",
        lanes[3].parsed
    );
    let header = format!(
        "# #493a M0 Mixed census — every site where two distinct reprs meet and the BASE compute type is kept (the M1 refusal list)\n# lane: files parsed emitted_fns census_rows prescan_census_rows\n{}\n",
        summary.iter().map(|(k, v)| format!("# {k}: {} {} {} {} {}", v.0, v.1, v.2, v.3, v.4)).collect::<Vec<_>>().join("\n")
    );
    if let Ok(out) = std::env::var("NUMREPR_CENSUS_OUT") {
        let prescan_hdr = "# #493a M0 PRE-SCAN census (review B1): locals pre-scan sites where the A1 answer differs from the live BASE answer (A1.2/A1.3/A1.7; land with M1's A2/D2)\n";
        fs::write(
            &out,
            header.clone() + &census_out + prescan_hdr + &prescan_out,
        )
        .unwrap();
    }
    eprintln!("{header}");
    assert!(
        all_bad.is_empty(),
        "A1 disagrees with the BASE typer at {} site(s):\n{}",
        all_bad.len(),
        all_bad.join("\n")
    );
}

/// The census fires: a SPOT with an int/float conditional expression is recorded as `Mixed`
/// while the BASE compute type (f64) is kept — the M0 contract at a Mixed site.
/// SPOT (found by pbt_cluster_a, M0 exit run): the conditional expression over every arm-repr
/// pair, including `Bool`/`Bool`, which BASE lowers as an i64 block. A1 typed it `Bool` (i32)
/// and the function turned into invalid WASM (a #364 fallback BASE did not take). The corpora
/// above never held that shape, so the agreement is also pinned here, shape by shape.
#[test]
fn ifexpr_every_arm_pair_agrees_with_base() {
    let src = "\
def bb(a: int, b: int) -> int:\n    return (a < b) if (a < a) else (b < a)\n\
def bb_bool(a: int, b: int) -> bool:\n    return (a < b) if (a < a) else (b < a)\n\
def bb_local(a: int, b: int) -> int:\n    t = (a < b) if (a < a) else (b < a)\n    return t + 1\n\
def ii(c: bool, a: int, b: int) -> int:\n    return a if c else b\n\
def ff(c: bool, x: float, y: float) -> float:\n    return x if c else y\n\
def bi(c: bool, a: int) -> int:\n    return c if c else a\n";
    let module = pyths_parser::parse(src).unwrap();
    let rep = numrepr_report(&module);
    assert!(
        rep.disagreements.is_empty(),
        "A1 disagrees with BASE on an if-expression: {:?}",
        rep.disagreements
    );
    assert!(
        rep.emitted.len() >= 6,
        "every witness must reach the emitter: {:?}",
        rep.emitted
    );
    // M1 (A2/D2): `bool`/`bool` arms are an i32 block (the value is CPython's bool); `bb` returns
    // that bool under `-> int` and `bi` joins bool with int (Mixed): both refused.
    let mut got = pyths_codegen_wasm::codegen_wasm(&module).compiled_functions;
    got.sort();
    assert_eq!(
        got,
        vec!["bb_bool", "bb_local", "ff", "ii"],
        "M1 admitted set"
    );
}

#[test]
fn census_records_a_mixed_site_and_keeps_base_type() {
    let module = pyths_parser::parse(
        "def f(c: bool, a: int, x: float) -> float:\n    return a if c else x\n",
    )
    .unwrap();
    let rep = numrepr_report(&module);
    assert!(rep.disagreements.is_empty(), "{:?}", rep.disagreements);
    assert!(
        rep.census.iter().any(|c| c.starts_with("f: ifexpr")),
        "census: {:?}",
        rep.census
    );
    // #493b Mb1a: an ARRAY KERNEL is typed by A1 like every function (the frozen arm is gone), so
    // its `Mixed` join (`i if c else x`: Int / Float arms) IS recorded in the census.
    let kernel = pyths_parser::parse(
        "def g(a: Array[float64, 1], c: bool, i: int, x: float) -> float:\n    return a[0] + (i if c else x)\n",
    )
    .unwrap();
    let rep = numrepr_report(&kernel);
    assert_eq!(rep.array_kernels, vec!["g".to_string()]);
    assert!(
        rep.census.iter().any(|c| c.starts_with("g: ifexpr")),
        "an array kernel reaches A1: its Mixed conditional is in the census: {:?}",
        rep.census
    );
}

/// SPOT (review B1 → M1): the admitted set on the pre-scan witnesses. At M0 it was BASE's
/// (`{"g"}`); M1 lands the A1 pre-scan (A1.2/A1.3/A1.7) TOGETHER with A2/D2, so every witness
/// either runs CPython's value on WASM (`boolsum`, `absloc`, `forloc`, `crossparam`; the values
/// are checked through wasmi in `numrepr_controls::prescan_witnesses_run_cpython_values`) or is
/// refused (`bs`, `bl`: D2 — a value whose type differs from the annotation) — never the M0-review
/// silent wrong value. The in-crate `PRESCAN_BASE_LIVE` control turns this RED.
#[test]
fn prescan_witnesses_admitted_set_is_m1() {
    let src = include_str!("fixtures/numrepr_prescan_witnesses.py");
    // each `# ---` section is its own module
    let mut admitted = Vec::new();
    let mut census = Vec::new();
    for sec in src.split(
        "# ---
",
    ) {
        let module = pyths_parser::parse(sec).unwrap();
        let mut got = pyths_codegen_wasm::codegen_wasm(&module).compiled_functions;
        got.sort();
        admitted.push(got);
        let rep = numrepr_report(&module);
        assert!(rep.disagreements.is_empty(), "{:?}", rep.disagreements);
        census.extend(rep.prescan_census);
    }
    let m1: Vec<Vec<String>> = vec![
        vec!["boolsum".to_string()],
        vec!["absloc".to_string()],
        vec!["forloc".to_string()],
        vec!["crossparam".to_string(), "g".to_string()],
        vec![],
        vec![],
    ];
    assert_eq!(
        admitted, m1,
        "M1's admitted set on the pre-scan witnesses (CPython's value or refused)"
    );
    // the pre-scan census names every witness whose (now LIVE) A1 answer differs from BASE (a
    // non-vacuous record; `bl`'s bool/bool conditional agrees with BASE's i32 from M1)
    for w in ["boolsum", "absloc", "forloc", "crossparam", "bs"] {
        assert!(
            census
                .iter()
                .any(|c| c.starts_with(&format!("{w}: prescan"))),
            "pre-scan census lacks {w}: {census:?}"
        );
    }
}

/// SPOT (review S1): the array-kernel set is keyed by the def's IDENTITY (the name's final
/// binding), never by name. A dead array-kernel redefinition must not classify the live scalar
/// def, and a live array kernel after a dead scalar def is still in the set.
#[test]
fn array_kernel_set_is_keyed_by_the_final_binding() {
    let dead_frozen = pyths_parser::parse(
        "def f(a: Array[float64, 1]) -> float:\n    return a[0]\n\ndef f(x: int) -> int:\n    return x + 1\n",
    )
    .unwrap();
    let rep = numrepr_report(&dead_frozen);
    assert!(
        rep.array_kernels.is_empty(),
        "a dead array-kernel def leaked its signature onto the live `f`: {:?}",
        rep.array_kernels
    );
    let live_frozen = pyths_parser::parse(
        "def f(x: int) -> int:\n    return x + 1\n\ndef f(a: Array[float64, 1]) -> float:\n    return a[0]\n",
    )
    .unwrap();
    assert_eq!(
        numrepr_report(&live_frozen).array_kernels,
        vec!["f".to_string()]
    );
}
