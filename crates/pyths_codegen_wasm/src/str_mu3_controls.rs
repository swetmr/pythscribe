//! MU3 3.1 / 3.2 paired controls (spec `specs/25-09-26-lib-full-unicode-strings`, validation V-U11, V-U12, read through
//! A.4 section 7 R5), driven in-crate through the SHIPPED codegen and run under wasmi. A `pythscribe:crm.ucd_<entry>`
//! placeholder forwards to the REAL `ucd` unit of the embedded blob on the kernel's own memory (`Host::new`): the splice
//! itself is plan 3.3. The live CPython differential is `tests/pythscribe/strings/test_mu3_admission.py`; every value
//! below was measured on `py -3.14` (3.14.7).

use crate::str_view::{converse_problems, take_log};
use crate::str_view_controls::{s, with_faults, Host, Out, A};
use pyths_hir::AdmissionFaults;

const KERNELS: &str = r#"
@wasm
def kupper(word: str) -> str:
    return word.upper()

@wasm
def klower(word: str) -> str:
    return word.lower()

@wasm
def ktitle(word: str) -> str:
    return word.title()

@wasm
def kalpha(word: str) -> bool:
    return word.isalpha()

@wasm
def kstrip(word: str) -> str:
    return word.strip()

@wasm
def ksplit(word: str, cnt: int) -> str:
    return "|".join(word.split(None, cnt))

@wasm
def krsplit(word: str, cnt: int) -> str:
    return "|".join(word.rsplit(None, cnt))

@wasm
def krepr(word: str) -> str:
    return repr(word)

@wasm
def kdict(word: str) -> str:
    return word.translate(str.maketrans({'é': 'xyz', 'a': None}))

@wasm
def ktrup(word: str) -> str:
    return word.translate(str.maketrans({'a': 'é'})).upper()

@wasm
def ktwo(word: str, cnt: int) -> str:
    return (word.lower() if cnt else word.replace('x', 'y')).upper()

@wasm
def klit(cnt: int) -> str:
    return 'é'.upper() if cnt else 'a'.upper()

@wasm
def kcallee(word: str) -> str:
    return word.upper()

@wasm
def kcaller(word: str) -> str:
    return kcallee(word.lower())

@wasm
def klocal(word: str) -> str:
    low = word.lower()
    return low.upper()

@wasm
def kloop(word: str, cnt: int) -> str:
    cur = word
    idx = 0
    while idx < cnt:
        cur = cur.lower()
        idx += 1
    return cur.upper()

@wasm
def klist(word: str) -> str:
    parts = [word.lower(), word.replace('x', 'y')]
    return parts[1].upper()

@wasm
def kloopvar(word: str) -> str:
    out = word
    for piece in [word.replace('x', 'y')]:
        out = piece.upper()
    return out
"#;

fn live() -> AdmissionFaults {
    AdmissionFaults {
        ucd_arms_live: true,
        ..Default::default()
    }
}

fn compile_live(src: &str) -> Vec<u8> {
    let m = pyths_parser::parse(src).expect("parse");
    let a = pyths_hir::analyze_module_with_faults(&m, live());
    let out = crate::codegen_wasm_from(&m, a);
    assert!(
        out.rejected_functions.is_empty(),
        "every kernel is admitted and lowered: {:?}",
        out.rejected_functions
    );
    out.wasm
}

fn kernels_wasm() -> Vec<u8> {
    compile_live(KERNELS)
}

/// (kernel, args, CPython 3.14.7)
fn spots() -> Vec<(&'static str, Vec<A>, Out)> {
    use A::*;
    vec![
        ("kupper", vec![S("é")], s("É")),
        ("kupper", vec![S("")], s("")),
        ("kupper", vec![S("ß")], s("SS")),
        ("kupper", vec![S("aÉb😀")], s("AÉB😀")),
        ("klower", vec![S("I")], s("i")),
        ("klower", vec![S("É")], s("é")),
        ("klower", vec![S("ΑΣ")], s("ας")),
        ("ktitle", vec![S("hello wORLD")], s("Hello World")),
        ("ktitle", vec![S("ǆx")], s("ǅx")),
        ("kalpha", vec![S("É")], Out::Int(1)),
        ("kalpha", vec![S("")], Out::Int(0)),
        ("kalpha", vec![S("a1")], Out::Int(0)),
        ("kstrip", vec![S("  a b \n")], s("a b")),
        ("kstrip", vec![S("\u{3000}é\u{a0}")], s("é")),
        ("kstrip", vec![S("   ")], s("")),
        ("ksplit", vec![S("  a b  c  "), I(1)], s("a|b  c  ")),
        ("ksplit", vec![S("  a b  "), I(0)], s("a b  ")),
        ("ksplit", vec![S("\u{3000}é\u{a0}x "), I(-1)], s("é|x")),
        ("krsplit", vec![S("  a b  c  "), I(1)], s("  a b|c")),
        ("krsplit", vec![S("  a b  "), I(0)], s("  a b")),
        ("krepr", vec![S("é\n'")], s("\"é\\n'\"")),
        (
            "krepr",
            vec![S("\u{85}\u{378}\u{e0001}")],
            s("'\\x85\\u0378\\U000e0001'"),
        ),
        ("kdict", vec![S("aéb")], s("xyzb")),
        ("ktrup", vec![S("a")], s("É")),
        ("kcaller", vec![S("Aé")], s("AÉ")),
        ("klocal", vec![S("Aé")], s("AÉ")),
        ("kloop", vec![S("Aé"), I(2)], s("AÉ")),
        ("klist", vec![S("éx")], s("ÉY")),
        ("kloopvar", vec![S("éx")], s("ÉY")),
    ]
}

fn ret_of(k: &str) -> &'static str {
    if k == "kalpha" {
        "bool"
    } else {
        "str"
    }
}

fn run_spots(wasm: &[u8], poison: bool) -> Vec<String> {
    let mut h = Host::new(wasm);
    let mut bad = vec![];
    for (k, args, want) in spots() {
        let got = h.call(k, &args, ret_of(k), poison);
        if got != want {
            bad.push(format!("{k}{args:?}: got {got:?}, CPython {want:?}"));
        }
    }
    bad
}

/// V-U11 + V-U12 r8: every SPOT equals CPython on fresh memory and with the free heap poisoned before each call, all in
/// ONE instance.
#[test]
fn v_u11_spots_equal_cpython_fresh_and_poisoned() {
    let w = kernels_wasm();
    assert_eq!(run_spots(&w, false), Vec::<String>::new());
    assert_eq!(run_spots(&w, true), Vec::<String>::new());
}

/// The fast arm is the ASCII arm and the walk the rest, each MEASURED (the reachability rule), and the walk-flag probe
/// keeps every SPOT GREEN (any flag != 1 walks).
#[test]
fn v_u12_both_arms_run_and_the_walk_flag_probe_stays_green() {
    let w = with_faults(&["str_walk_flag_probe", "a4_arm_counters"], kernels_wasm);
    assert_eq!(run_spots(&w, false), Vec::<String>::new());
    let mut h = Host::new(&w);
    h.call("kupper", &[A::S("ab")], "str", false);
    h.call("kupper", &[A::S("é")], "str", false);
    h.call("kalpha", &[A::S("ab")], "bool", false);
    h.call("kalpha", &[A::S("é")], "bool", false);
    h.call("kstrip", &[A::S(" a ")], "str", false);
    h.call("kstrip", &[A::S(" é ")], "str", false);
    for g in [
        "__a4_arm_ascii_case",
        "__a4_arm_walk_case",
        "__a4_arm_ascii_pred",
        "__a4_arm_walk_pred",
        "__a4_arm_ascii_ws",
        "__a4_arm_walk_ws",
    ] {
        assert!(h.gi32(g).unwrap_or(0) >= 1, "{g} never counted");
    }
}

fn red(m: &[&'static str], k: &str, args: &[A], want: Out) {
    let w = with_faults(m, kernels_wasm);
    let mut h = Host::new(&w);
    let got = h.call(k, args, ret_of(k), false);
    assert_ne!(got, want, "{m:?}: {k}{args:?} must be RED");
    // the unmutated build is GREEN on the same witness
    let w = kernels_wasm();
    let mut h = Host::new(&w);
    assert_eq!(h.call(k, args, ret_of(k), false), want, "{m:?}: unmutated");
}

/// V-U12's and V-U11's value mutants, each RED on its named witness.
#[test]
fn v_u12_value_mutants_are_red() {
    use A::*;
    red(&["ucd_wrong_ascii_entry"], "klower", &[S("I")], s("i"));
    red(&["str_lying_flag"], "kupper", &[S("é")], s("É"));
    red(&["str_lying_flag"], "kalpha", &[S("É")], Out::Int(1));
    red(&["ucd_byte_case"], "kupper", &[S("é")], s("É"));
    red(&["ucd_translate_fixed_width"], "kdict", &[S("é")], s("xyz"));
    red(&["str_propagated_flag"], "ktrup", &[S("a")], s("É"));
    red(&["str_literal_flag"], "klit", &[I(1)], s("É"));
    red(&["str_call_the_wrapper"], "kcaller", &[S("Aé")], s("AÉ"));
    for loose in ["str_flag_ne0", "str_flag_and1", "str_flag_gt0"] {
        red(&[loose, "str_walk_flag_probe"], "kupper", &[S("é")], s("É"));
    }
}

/// R-U-W4 half (ii) with a UCD consumer: the two-call witness on ONE instance, and the mutants that need the reused or
/// poisoned memory.
#[test]
fn v_u12_two_call_witness_and_the_missing_finish_mutant() {
    use A::*;
    let w = kernels_wasm();
    let mut h = Host::new(&w);
    assert_eq!(h.call("ktwo", &[S("aa"), I(1)], "str", false), s("AA"));
    assert_eq!(h.call("ktwo", &[S("é"), I(0)], "str", false), s("É"));
    let mut h = Host::new(&w);
    assert_eq!(h.call("ktwo", &[S("é"), I(0)], "str", true), s("É"));
    for m in ["str_missing_finish", "str_finish_before_fill"] {
        let w = with_faults(&[m], kernels_wasm);
        let mut h = Host::new(&w);
        assert_ne!(
            h.call("ktwo", &[S("é"), I(0)], "str", true),
            s("É"),
            "{m} on the poisoned heap"
        );
    }
}

/// V-U12's flag-writer structural test: in a kernel per producing op, exactly one function stores to the flag field
/// (`i32.store offset=8`, `__strFinish`); the plant in `translate` makes a second.
#[test]
fn v_u12_only_str_finish_writes_the_flag() {
    fn writers(wasm: &[u8]) -> usize {
        let mut n = 0;
        for p in wasmparser::Parser::new(0).parse_all(wasm) {
            if let wasmparser::Payload::CodeSectionEntry(b) = p.unwrap() {
                let mut ops = b.get_operators_reader().unwrap();
                let mut hit = false;
                while !ops.eof() {
                    if let wasmparser::Operator::I32Store { memarg } = ops.read().unwrap() {
                        hit |= memarg.offset == crate::str_view::VIEW_FLAG;
                    }
                }
                n += usize::from(hit);
            }
        }
        n
    }
    for body in [
        "word.upper()",
        "word.title()",
        "word.strip()",
        "repr(word)",
        "word.translate(str.maketrans({'a': 'bc'}))",
    ] {
        let src = format!("@wasm\ndef kone(word: str) -> str:\n    return {body}\n");
        assert_eq!(writers(&compile_live(&src)), 1, "{body}");
    }
    let src = "@wasm\ndef kone(word: str) -> str:\n    return word.translate(str.maketrans({'a': 'bc'}))\n";
    let planted = with_faults(&["str_propagated_flag"], || compile_live(src));
    assert_eq!(writers(&planted), 2, "the plant is a second flag writer");
}

/// The converse provenance test over every MU3 producer, and the forge plants RED with a UCD consumer.
#[test]
fn v_u12_converse_provenance_holds_and_the_forges_are_red() {
    let log = |faults: &[&'static str]| {
        with_faults(faults, || {
            take_log();
            let _ = kernels_wasm();
            converse_problems(&take_log())
        })
    };
    assert_eq!(log(&[]), Vec::<String>::new());
    for f in ["str_forge_merge", "str_forge_call", "str_forge_local"] {
        assert!(!log(&[f]).is_empty(), "{f} stayed GREEN");
    }
}

/// The ABI split reaches the body: the export section has no `$body`; a module with a UCD kernel exports the same names.
#[test]
fn v_u12_the_exports_are_the_source_names() {
    let w = kernels_wasm();
    let mut names = vec![];
    for p in wasmparser::Parser::new(0).parse_all(&w) {
        if let wasmparser::Payload::ExportSection(r) = p.unwrap() {
            for e in r {
                names.push(e.unwrap().name.to_string());
            }
        }
    }
    assert!(names.iter().any(|n| n == "kcallee") && names.iter().any(|n| n == "kcaller"));
    assert!(!names.iter().any(|n| n.contains("$body")), "{names:?}");
}

/// The placeholders are exactly the entries the admission recorded, typed by the recipe arity, and `ucd_key`'s prefix is
/// the only new import form. A string kernel that reads no UCD imports none (R-A4-57, `reads_ucd` stays false).
#[test]
fn the_placeholders_are_the_recorded_entries_and_no_others() {
    fn imports(wasm: &[u8]) -> Vec<String> {
        let mut out = vec![];
        for p in wasmparser::Parser::new(0).parse_all(wasm) {
            if let wasmparser::Payload::ImportSection(r) = p.unwrap() {
                for i in r {
                    let i = i.unwrap();
                    out.push(format!("{}.{}", i.module, i.name));
                }
            }
        }
        out
    }
    let one = compile_live("@wasm\ndef kone(word: str) -> bool:\n    return word.isalpha()\n");
    assert_eq!(
        imports(&one),
        vec!["pythscribe:crm.ucd_isalpha".to_string()]
    );
    let none =
        compile_live("@wasm\ndef kone(word: str) -> str:\n    return word.replace('a', 'b')\n");
    assert_eq!(imports(&none), Vec::<String>::new());
    // R-U-W1: a constant table is pooled data: no dict import, no host import of any kind
    let tr = compile_live(
        "@wasm\ndef kone(word: str) -> str:\n    return word.translate(str.maketrans({'a': 'b'}))\n",
    );
    assert_eq!(imports(&tr), Vec::<String>::new());
    let num = compile_live("@wasm\ndef kone(cnt: int) -> str:\n    return repr(cnt)\n");
    assert!(
        !imports(&num).iter().any(|i| i.contains("ucd_")),
        "repr of an int reads no UCD"
    );
}

/// THE 3.2 BOUNDARY (plan 3.3 is out): the splicer refuses a UCD placeholder, so no UCD kernel can publish today. When
/// 3.3 lands this test goes RED on purpose: replace it with the real splice legs, and flip `UCD_ARMS_LIVE` with 3.5.
#[test]
fn the_splicer_refuses_a_ucd_placeholder_until_3_3_lands() {
    let w = compile_live("@wasm\ndef kone(word: str) -> bool:\n    return word.isalpha()\n");
    let e = crate::crm::finalize(&w).expect_err("3.3 landed: see this test's doc");
    assert!(e.contains("ucd_isalpha"), "{e}");
}

/// The capability certificate takes a UCD placeholder of the blob's namespace at its recipe signature, nothing else:
/// an unknown entry and a wrong arity stay violations (the same-length byte patches of the import name).
#[test]
fn the_certificate_takes_only_a_real_ucd_placeholder() {
    let w = compile_live("@wasm\ndef kone(word: str) -> bool:\n    return word.isalpha()\n");
    assert!(crate::cert::certify_kernel_imports(&w, &["kone"]).is_ok());
    let patched = |to: &[u8; 11]| {
        let at = w
            .windows(11)
            .position(|x| x == b"ucd_isalpha")
            .expect("the import name");
        let mut m = w.clone();
        m[at..at + 11].copy_from_slice(to);
        m
    };
    for bad in [b"ucd_isalphX", b"ucd_casefix"] {
        let e =
            crate::cert::certify_kernel_imports(&patched(bad), &["kone"]).expect_err("a violation");
        assert!(e.contains("allowlist"), "{e}");
    }
}

/// The default admission keeps the shipped refusal, named, on every arm; the paired control is every test above.
#[test]
// C0 lint: kept a RUNTIME assertion on purpose -- flipping the switch must fail this test, not the crate build.
#[allow(clippy::assertions_on_constants)]
fn the_switch_is_off_and_the_default_admission_refuses_by_name() {
    assert!(!pyths_hir::wasm_analysis::str_binder::UCD_ARMS_LIVE);
    for body in [
        "word.upper()",
        "word.strip()",
        "'|'.join(word.split())",
        "word.translate(str.maketrans({'a': 'b'}))",
        "repr(word)",
    ] {
        let src = format!("@wasm\ndef kone(word: str) -> str:\n    return {body}\n");
        let r = crate::str_view_controls::refusal_of(&src, "kone").expect("refused");
        assert!(r.contains("str-form-not-admitted"), "{body}: {r}");
    }
}
