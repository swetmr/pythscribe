//! V-U2, the `pyths_ucd` WASM leg (plan MU2 2.3): the COMMITTED blob unit `crates/pyths_codegen_wasm/src/crm/blob/
//! ucd.wasm` (the bytes `pyths` embeds), its exports called directly under **wasmtime** (`wasm_run.py`, the pip
//! runtime's engine) and **node** (`wasm_run.mjs`), over every code point, against the SAME expectation streams as
//! the native leg (`tests/oracle/expect.py`: `ucd_ref.py` and, for the R-DEP-3 exports, the live CPython 3.14.7).
//!
//! The calls are made by an in-module driver (`wasm_driver.rs`, compiled here for wasm32 with the active rustc)
//! that imports the blob's exports, so each value is a wasm-to-wasm call into the blob (a host-to-wasm call per
//! code point would be ~10^8 host calls). The driver also checks every measure/write pair and every one-unit-short
//! buffer (R-U-W6) on the blob. Beyond the native phases, the leg pins the exports no native phase reaches through
//! the ABI: `ascii_flag` and `utf8_valid_up_to` on every cp (a surrogate gets its ill-formed 3-byte encoding), and
//! the loud `ERR_UTF8` of a predicate, a measuring pass and a scanner on every surrogate.
//!
//! Paired control: the blob with the `lower`/`upper` PROPS bits swapped INSIDE its data segment (the native leg's
//! flag-bit-swap mutant, applied to the wasm bytes) is RED on both hosts, first at U+0041 (`'A'.islower()`).
use super::*;
use std::path::PathBuf;
use std::sync::OnceLock;
use support::{corpus_record, node, python, repo, run_child};

#[derive(Clone, Copy, Debug)]
enum Host {
    Node,
    Wasmtime,
}

fn blob_path() -> PathBuf {
    repo().join("crates/pyths_codegen_wasm/src/crm/blob/ucd.wasm")
}

/// The driver, compiled once per test binary (no skip switch: a missing rustc or wasm32 target FAILS).
fn driver() -> &'static PathBuf {
    static D: OnceLock<PathBuf> = OnceLock::new();
    D.get_or_init(|| {
        let out = PathBuf::from(env!("CARGO_TARGET_TMPDIR")).join("pyths_ucd_wasm_leg_driver.wasm");
        let rustc = std::env::var("RUSTC").unwrap_or_else(|_| "rustc".to_string());
        let src = repo().join("crates/pyths_ucd/tests/oracle/wasm_driver.rs");
        let argv: Vec<String> = [
            rustc.as_str(),
            "--edition=2021",
            "--target=wasm32-unknown-unknown",
            "--crate-type=cdylib",
            "-Copt-level=2",
            "-Cpanic=abort",
            "-Cstrip=debuginfo",
            // the driver lives far above the blob's [0, SPLICE_END) on the shared memory
            "-Clink-arg=--import-memory",
            "-Clink-arg=--global-base=8388608",
            "-Clink-arg=-zstack-size=1048576",
            &src.display().to_string(),
            "-o",
            &out.display().to_string(),
        ]
        .iter()
        .map(|s| s.to_string())
        .collect();
        run_child(
            &argv,
            None,
            "rustc (the wasm-leg driver; needs the wasm32-unknown-unknown target)",
        );
        out
    })
}

/// The splice region's end, read from the ONE layout map (the driver's base must lie above it).
fn splice_end() -> u64 {
    let text =
        std::fs::read_to_string(repo().join("crates/pyths_codegen_wasm/src/crm/layout.json"))
            .unwrap();
    let v: serde_json::Value = serde_json::from_str(&text).unwrap();
    v["SPLICE_END"].as_u64().unwrap()
}

/// Run `ops` (`name:domain`) on `host` over the blob at `blob`; `corpus_of` supplies the `C` record for domain 2.
fn host_stream(
    host: Host,
    blob: &std::path::Path,
    ops: &[(String, u8)],
    corpus_of: Option<&[u8]>,
) -> Vec<u8> {
    assert!(
        splice_end() < 8 << 20,
        "the driver's base (8 MiB) must lie above SPLICE_END"
    );
    let dir = repo().join("crates/pyths_ucd/tests/oracle");
    let mut argv: Vec<String> = match host {
        Host::Node => vec![
            node().to_string(),
            dir.join("wasm_run.mjs").display().to_string(),
        ],
        Host::Wasmtime => {
            let mut a = python().to_vec();
            a.push(dir.join("wasm_run.py").display().to_string());
            a
        }
    };
    argv.push(blob.display().to_string());
    argv.push(driver().display().to_string());
    argv.extend(ops.iter().map(|(n, d)| format!("{n}:{d}")));
    let stdin = ops
        .iter()
        .any(|(_, d)| *d == 2)
        .then(|| corpus_record(corpus_of.expect("a corpus")));
    run_child(&argv, stdin.as_deref(), &format!("wasm leg ({host:?})"))
}

/// The cps of a domain (3 = the surrogates, for the loud legs).
fn cps_of(domain: u8) -> Vec<u32> {
    if domain == 3 {
        (0xD800..0xE000).collect()
    } else {
        domain_cps(domain)
    }
}

/// Compare the host's stream with the expectation of `phase_name` (op list `ops`), value by value.
fn check_wasm_phase(
    host: Host,
    blob: &std::path::Path,
    phase_name: &str,
    ops: &[&str],
) -> BTreeMap<String, OpResult> {
    let want_bytes = phase(phase_name);
    let want = Stream::parse(&want_bytes);
    let names: Vec<&str> = want.ops.iter().map(|o| o.name.as_str()).collect();
    assert_eq!(
        names, ops,
        "{phase_name}: the producer's op list != the checker's"
    );
    let spec: Vec<(String, u8)> = want
        .ops
        .iter()
        .map(|o| (o.name.clone(), o.domain))
        .collect();
    let got_bytes = host_stream(host, blob, &spec, Some(&want_bytes));
    let got = Stream::parse(&got_bytes);
    compare(&format!("{phase_name}/{host:?}"), &want, &got)
}

fn compare(label: &str, want: &Stream, got: &Stream) -> BTreeMap<String, OpResult> {
    assert_eq!(got.ops.len(), want.ops.len(), "{label}: op count");
    let mut out = BTreeMap::new();
    for (w, g) in want.ops.iter().zip(&got.ops) {
        assert_eq!(
            (&g.name, g.domain, g.count),
            (&w.name, w.domain, w.count),
            "{label}: op header"
        );
        let mut r = OpResult::default();
        let cps = if w.domain == 2 {
            vec![]
        } else {
            cps_of(w.domain)
        };
        for (i, (wv, gv)) in w.values().zip(g.values()).enumerate() {
            let (cp, inp) = if w.domain == 2 {
                (None, want.corpus[i].to_vec())
            } else {
                let c = char::from_u32(cps[i])
                    .map(|c| c.to_string())
                    .unwrap_or_default();
                (Some(cps[i]), input_for(&w.name, &c).into_bytes())
            };
            let wv = match wv {
                Expect::V(v) => v,
                Expect::Same => Val::S(inp.clone()),
            };
            let gv = match gv {
                Expect::V(v) => v,
                Expect::Same => panic!("{label}: the driver never writes `x`"),
            };
            if wv != gv {
                r.mismatches += 1;
                r.mismatch_index.push(i);
                if r.first_cp.is_none() {
                    r.first_cp = cp;
                }
                if r.witnesses.len() < 8 {
                    r.witnesses.push(format!(
                        "{} input {:?}: expected {} got {}",
                        cp.map(|c| format!("U+{c:04X}"))
                            .unwrap_or_else(|| format!("corpus[{i}]")),
                        String::from_utf8_lossy(&inp),
                        show(&wv),
                        show(&gv)
                    ));
                }
            }
            r.checked += 1;
        }
        out.insert(w.name.clone(), r);
    }
    out
}

fn wasm_green(host: Host, phases: &[(&str, &[&str])]) {
    for (p, ops) in phases {
        let res = check_wasm_phase(host, &blob_path(), p, ops);
        assert_green(&format!("wasm/{host:?}/{p}"), &res);
    }
}

const LOOKUPS: &[(&str, &[&str])] = &[
    ("lookupA", &["props_word", "decimal", "ccc", "decomp"]),
    (
        "lookupB",
        &["case_lower", "case_upper", "case_title", "case_fold"],
    ),
    ("rdep", RDEP),
];
const STRINGS: &[(&str, &[&str])] = &[
    ("predA", PRED_A),
    ("predB", PRED_B),
    ("predC", PRED_C),
    ("predD", PRED_D),
    ("wsA", &["strip", "lstrip", "rstrip"]),
    ("wsB", &["split", "splitlines", "splitlines_keep"]),
    ("caseA", CASE_A),
    ("caseB", &["cased_probe", "ci_probe_A"]),
    ("caseC", &["ci_probe_0", "sigma_right"]),
    ("norm", &["NFC", "NFD", "NFKC", "NFKD"]),
    ("num", &["tnum", "tnum_ws"]),
];
const CONTEXT: &[(&str, &[&str])] = &[("ctx", CTX), ("cmp", &["rank"])];

/// The exports no native phase reaches through the ABI, with their expectations computed here: `ascii_flag` and
/// `utf8_valid_up_to` on every cp, and `ERR_UTF8` (-1) from a predicate, a measuring pass and a scanner on every
/// surrogate (its 3-byte encoding is ill-formed UTF-8: loud, never a value).
fn abi_extras(host: Host) {
    let ops: Vec<(String, u8)> = [
        ("ascii_flag", 0),
        ("utf8_valid_up_to", 0),
        ("raw_isalpha", 3),
        ("raw_tnum_len", 3),
        ("raw_split_count", 3),
    ]
    .iter()
    .map(|(n, d)| (n.to_string(), *d))
    .collect();
    let got_bytes = host_stream(host, &blob_path(), &ops, None);
    let got = Stream::parse(&got_bytes);
    let mut res = BTreeMap::new();
    for g in &got.ops {
        let cps = cps_of(g.domain);
        assert_eq!(g.count, cps.len(), "{}: count", g.name);
        let mut r = OpResult::default();
        for (cp, v) in cps.iter().zip(g.values()) {
            let surrogate = (0xD800..0xE000).contains(cp);
            let want = match g.name.as_str() {
                "ascii_flag" => (*cp < 0x80) as i32,
                "utf8_valid_up_to" if surrogate => 0,
                "utf8_valid_up_to" => char::from_u32(*cp).unwrap().len_utf8() as i32,
                _ => -1,
            };
            if v != Expect::V(Val::I(want)) {
                r.mismatches += 1;
                r.first_cp.get_or_insert(*cp);
                if r.witnesses.len() < 8 {
                    r.witnesses
                        .push(format!("U+{cp:04X}: expected {want} got {v:?}"));
                }
            }
            r.checked += 1;
        }
        res.insert(g.name.clone(), r);
    }
    assert_eq!(res.len(), ops.len());
    assert_green(&format!("wasm/{host:?}/abi"), &res);
}

#[test]
fn wasm_leg_wasmtime_lookups_every_cp() {
    wasm_green(Host::Wasmtime, LOOKUPS);
}

#[test]
fn wasm_leg_wasmtime_string_ops_every_scalar() {
    wasm_green(Host::Wasmtime, STRINGS);
}

#[test]
fn wasm_leg_wasmtime_corpus_order_and_abi() {
    wasm_green(Host::Wasmtime, CONTEXT);
    abi_extras(Host::Wasmtime);
}

#[test]
fn wasm_leg_node_lookups_every_cp() {
    wasm_green(Host::Node, LOOKUPS);
}

#[test]
fn wasm_leg_node_string_ops_every_scalar() {
    wasm_green(Host::Node, STRINGS);
}

#[test]
fn wasm_leg_node_corpus_order_and_abi() {
    wasm_green(Host::Node, CONTEXT);
    abi_extras(Host::Node);
}

/// The paired control: the COMMITTED blob with the `lower` / `upper` bits swapped in every PROPS word of its data
/// segment (located by the pinned table bytes it embeds) is RED on both hosts, first at U+0041.
#[test]
fn wasm_leg_control_flag_swap_blob_is_red_on_both_hosts() {
    let wasm = std::fs::read(blob_path()).unwrap();
    let real = pyths_ucd::BLOB.as_slice();
    let at = wasm
        .windows(real.len())
        .position(|w| w == real)
        .expect("the committed blob embeds the pinned table bytes verbatim");
    let (lo, up) = (flag::LOWER, flag::UPPER);
    let mutant_tables = props_mutant_blob(|w| {
        let swapped = (if w & lo != 0 { up } else { 0 }) | (if w & up != 0 { lo } else { 0 });
        (w & !(lo | up)) | swapped
    });
    assert_ne!(mutant_tables.as_slice(), real, "the mutant must differ");
    let mut m = wasm.clone();
    m[at..at + real.len()].copy_from_slice(&mutant_tables);
    let path = PathBuf::from(env!("CARGO_TARGET_TMPDIR")).join("pyths_ucd_flag_swap_mutant.wasm");
    std::fs::write(&path, &m).unwrap();
    for host in [Host::Wasmtime, Host::Node] {
        let res = check_wasm_phase(host, &path, "predB", PRED_B);
        println!(
            "[wasm control flag-swap/{host:?}] islower: {} mismatches, first {:x?}",
            res["islower"].mismatches, res["islower"].first_cp
        );
        assert_eq!(
            res["islower"].first_cp,
            Some(0x41),
            "{host:?}: RED first on 'A'"
        );
        assert!(
            res["isupper"].mismatches > 0,
            "{host:?}: isupper must be RED too"
        );
    }
}
