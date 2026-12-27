//! A.4 A4-R codex r1 B1 + B2 paired controls (a child of `str_view_controls`: the same wasmi host).
//!
//! **B1 (compiler temporaries in the user namespace).** Every temporary family of
//! `emit::TEMP_FAMILIES` that an admitted function can reach has a WITNESS: a function whose
//! parameter (or local) is spelled like that family's pre-fix key `__<family><suffix>`. Each SPOT pins
//! CPython's value (`py -3.14`; the shipped-host twins are `tests/pythscribe/strings/
//! test_a4r_temp_names.py`). The mutant `emit::TEMP_IN_USER_NS = family` spells that ONE family
//! back in the user namespace and must turn its witness RED (a wrong value, a refusal, an invalid
//! module or a trap: anything but CPython's value). A family with no witness must be listed, with
//! its reason, in `NO_WITNESS` (completeness guard), and no allocating call site may build a
//! temporary's key outside `tmp_name` (structural guard + its planted control).
//!
//! **B2 (a str value in an array kernel).** Refused at the ONE admission every lane reads, with the
//! closed R-A4-80 tag; the `frozen_str_admitted` admission mutant admits it again (RED).

use super::*;
use crate::emit::{TEMP_FAMILIES, TEMP_IN_USER_NS};

/// (family, source, function, args, ret kind, CPython's value)
type Witness = (
    &'static str,
    &'static str,
    &'static str,
    Vec<A>,
    &'static str,
    Out,
);

/// A str kernel in the module (so the string temps `t` / `sv` exist); `zz` is never called.
const STR_ANCHOR: &str = "@wasm\ndef zz(word: str) -> str:\n    return word\n\n";

fn witnesses() -> Vec<Witness> {
    use A::*;
    let int1 = |fam: &'static str, src: &'static str, f: &'static str| -> Witness {
        (fam, src, f, vec![I(41)], "int", Out::Int(42))
    };
    vec![
        // ---- A.4 A4-R str-kernel temporaries (codex's two witnesses + the scratch twins)
        (
            "lit",
            "@wasm\ndef w_lit(__lit0: str) -> str:\n    return __lit0 + \"x\"\n",
            "w_lit",
            vec![S("a")],
            "str",
            s("ax"),
        ),
        (
            "lit",
            "@wasm\ndef w_lit_loc(word: str) -> str:\n    __lit0 = word\n    return __lit0 + \"x\"\n",
            "w_lit_loc",
            vec![S("a")],
            "str",
            s("ax"),
        ),
        (
            "sl",
            "@wasm\ndef w_sl(word: str, __sl0_0: int) -> str:\n    return word[__sl0_0]\n",
            "w_sl",
            vec![S("ab"), I(1)],
            "str",
            s("b"),
        ),
        (
            "st",
            "@wasm\ndef w_st(word: str, __st0_0: int) -> int:\n    return __st0_0 + len(word)\n",
            "w_st",
            vec![S("ab"), I(5)],
            "int",
            Out::Int(7),
        ),
        (
            "t",
            "@wasm\ndef w_t(word: str, __t0: int) -> int:\n    return __t0 + len(word)\n",
            "w_t",
            vec![S("ab"), I(5)],
            "int",
            Out::Int(7),
        ),
        (
            "sv",
            "@wasm\ndef w_sv(word: str, __sv0: int) -> int:\n    return __sv0 + len(word)\n",
            "w_sv",
            vec![S("ab"), I(5)],
            "int",
            Out::Int(7),
        ),
        // ---- numeric temporaries that PREDATE A4-R (pre-existing silent wrong values)
        int1("subl", "def w(__subl0: int) -> int:\n    return __subl0 + 1\n", "w"),
        int1("subi", "def w(__subi0: int) -> int:\n    return __subi0 + 1\n", "w"),
        int1("subn", "def w(__subn0: int) -> int:\n    return __subn0 + 1\n", "w"),
        int1("subL", "def w(__subL7: int) -> int:\n    return __subL7 + 1\n", "w"),
        int1("ck", "def w(__ck0: int) -> int:\n    return __ck0 + 1\n", "w"),
        int1("pw", "def w(__pw2: int) -> int:\n    return __pw2 + 1\n", "w"),
        int1("ckf", "def w(__ckf0: int) -> int:\n    return __ckf0 + 1\n", "w"),
        int1("lg_", "def w(__lg_i64: int) -> int:\n    return __lg_i64 + 1\n", "w"),
        int1("chl_", "def w(__chl_i64: int) -> int:\n    return __chl_i64 + 1\n", "w"),
        int1("chr_", "def w(__chr_i64: int) -> int:\n    return __chr_i64 + 1\n", "w"),
        int1("lca_", "def w(__lca_i64: int) -> int:\n    return __lca_i64 + 1\n", "w"),
        int1("lcb_", "def w(__lcb_i64: int) -> int:\n    return __lcb_i64 + 1\n", "w"),
        (
            "lc_",
            "def w(__lc_pa: bool) -> int:\n    return 7 if __lc_pa else 3\n",
            "w",
            vec![B(true)],
            "int",
            Out::Int(7),
        ),
        // the #515 store pool (a chained assignment needs it)
        (
            "asv_",
            "def w(__asv_i64: int) -> int:\n    m = n = 3\n    return m + n + __asv_i64\n",
            "w",
            vec![I(5)],
            "int",
            Out::Int(11),
        ),
        (
            "augc_",
            "def w(__augc_i32: bool) -> int:\n    m = n = 3\n    return m + n + (10 if __augc_i32 else 0)\n",
            "w",
            vec![B(true)],
            "int",
            Out::Int(16),
        ),
        (
            "augi_",
            "def w(__augi_i64: int) -> int:\n    m = n = 3\n    return m + n + __augi_i64\n",
            "w",
            vec![I(5)],
            "int",
            Out::Int(11),
        ),
        (
            "augj_",
            "def w(__augj_i64: int) -> int:\n    m = n = 3\n    return m + n + __augj_i64\n",
            "w",
            vec![I(5)],
            "int",
            Out::Int(11),
        ),
        // the per-loop hidden iteration state
        (
            "stop_",
            "def w(n: int, __stop_k: int) -> int:\n    acc = 0\n    for k in range(n):\n        acc += 1\n    return acc + __stop_k\n",
            "w",
            vec![I(3), I(100)],
            "int",
            Out::Int(103),
        ),
        (
            "step_",
            "def w(n: int, __step_k: int) -> int:\n    acc = 0\n    for k in range(n):\n        acc += 1\n    return acc + __step_k\n",
            "w",
            vec![I(3), I(100)],
            "int",
            Out::Int(103),
        ),
        (
            "for_c_",
            "def w(n: int, __for_c_k: int) -> int:\n    acc = 0\n    for k in range(n):\n        acc += 1\n    return acc + __for_c_k\n",
            "w",
            vec![I(3), I(100)],
            "int",
            Out::Int(103),
        ),
        (
            "for_tc_",
            "def w(n: int, __for_tc_k: int) -> int:\n    acc = 0\n    for k in range(0, n, 2):\n        acc += 1\n    return acc + __for_tc_k\n",
            "w",
            vec![I(5), I(100)],
            "int",
            Out::Int(103),
        ),
        (
            "for_i_",
            "def w(__for_i_v: bool) -> int:\n    xs = [1, 2, 3]\n    acc = 0\n    for v in xs:\n        acc += v\n    return acc + (100 if __for_i_v else 0)\n",
            "w",
            vec![B(false)],
            "int",
            Out::Int(6),
        ),
        (
            "for_n_",
            "def w(__for_n_v: bool) -> int:\n    xs = [1, 2, 3]\n    acc = 0\n    for v in xs:\n        acc += v\n    return acc + (100 if __for_n_v else 0)\n",
            "w",
            vec![B(false)],
            "int",
            Out::Int(6),
        ),
        (
            "for_p_",
            // (a first list, so `xs` never sits at the heap's first address 0: the clobbered
            // flag must read as a nonzero pointer)
            "def w(__for_p_v: bool) -> int:\n    ys = [9]\n    xs = [1, 2, 3]\n    acc = ys[0] - 9\n    for v in xs:\n        acc += v\n    return acc + (100 if __for_p_v else 0)\n",
            "w",
            vec![B(false)],
            "int",
            Out::Int(6),
        ),
    ]
}

/// The families with no in-crate witness, each with its reason.
const NO_WITNESS: &[(&str, &str)] = &[
    // the 2-D element-access scratch exists only in a 2-D ARRAY kernel: witnessed through pip +
    // numpy (`tests/pythscribe/strings/test_a4r_temp_names.py::test_b1_2d_array_scratch`)
    ("a2arr", "2-D array kernels: pip twin"),
    ("a2i", "2-D array kernels: pip twin"),
    ("a2j", "2-D array kernels: pip twin"),
    ("a2oob", "2-D array kernels: pip twin"),
    ("a2n0", "2-D array kernels: pip twin"),
    ("a2l0", "2-D array kernels: pip twin"),
    ("a2n1", "2-D array kernels: pip twin"),
    ("a2l1", "2-D array kernels: pip twin"),
    // `sorted` / `reduce` are not on the #364 numeric-kernel call whitelist (`WASM_CALL_BUILTINS`):
    // no admitted function reaches their lowering, which still keys its scratch through `tmp_name`
    (
        "sort_key",
        "unreachable: `sorted` is not admitted (#364 whitelist)",
    ),
    (
        "sort_key_f64",
        "unreachable: `sorted` is not admitted (#364 whitelist)",
    ),
    (
        "sort_key_i32",
        "unreachable: `sorted` is not admitted (#364 whitelist)",
    ),
    (
        "reduce_i64",
        "unreachable: `reduce` is not admitted (#364 whitelist)",
    ),
    (
        "reduce_f64",
        "unreachable: `reduce` is not admitted (#364 whitelist)",
    ),
];

/// One witness run: `Ok(out)` or `Err(why)` (refused / panicked / invalid module).
fn run_witness(w: &Witness) -> Result<Out, String> {
    let (fam, src, f, args, ret, _) = w;
    let src = if matches!(*fam, "t" | "sv") || src.contains("str") {
        format!("{STR_ANCHOR}{src}")
    } else {
        src.to_string()
    };
    let f = f.to_string();
    let args = args.clone();
    let ret = ret.to_string();
    std::panic::catch_unwind(move || {
        if let Some(r) = refusal_of(&src, &f) {
            return Err(format!("refused: {r}"));
        }
        let wasm = compile(&src, &[f.as_str()]);
        let mut h = Host::new(&wasm);
        Ok(h.call(&f, &args, &ret, false))
    })
    .unwrap_or_else(|e| {
        Err(e
            .downcast_ref::<String>()
            .cloned()
            .or_else(|| e.downcast_ref::<&str>().map(|x| x.to_string()))
            .unwrap_or_else(|| "panic".into()))
    })
}

fn with_temp_in_user_ns<T>(fam: &'static str, f: impl FnOnce() -> T) -> T {
    TEMP_IN_USER_NS.with(|c| c.set(Some(fam)));
    let out = std::panic::catch_unwind(std::panic::AssertUnwindSafe(f));
    TEMP_IN_USER_NS.with(|c| c.set(None));
    out.unwrap_or_else(|e| std::panic::resume_unwind(e))
}

/// SPOT: every witness equals CPython through the shipped codegen.
#[test]
fn b1_every_temp_family_witness_equals_cpython() {
    let mut bad = Vec::new();
    for w in witnesses() {
        let got = run_witness(&w);
        if got.as_ref() != Ok(&w.5) {
            bad.push(format!("{} `{}`: {:?} != CPython {:?}", w.0, w.2, got, w.5));
        }
    }
    assert!(bad.is_empty(), "{bad:#?}");
}

/// PAIRED CONTROL: each family spelled back in the user namespace turns its witness RED.
#[test]
fn b1_control_each_family_in_the_user_namespace_is_red() {
    let mut green = Vec::new();
    for w in witnesses() {
        let fam: &'static str = w.0;
        let got = with_temp_in_user_ns(fam, || run_witness(&w));
        if got.as_ref() == Ok(&w.5) {
            green.push(format!("{fam} `{}` stayed {:?}", w.2, w.5));
        }
    }
    assert!(
        green.is_empty(),
        "a mutant left its witness GREEN: {green:#?}"
    );
}

/// Completeness: every registered family has a witness or a recorded reason (a new family must
/// come with its witness).
#[test]
fn b1_every_temp_family_is_witnessed_or_explained() {
    let ws: Vec<&str> = witnesses().iter().map(|w| w.0).collect();
    let missing: Vec<&&str> = TEMP_FAMILIES
        .iter()
        .filter(|f| !ws.contains(f) && !NO_WITNESS.iter().any(|(n, _)| n == *f))
        .collect();
    assert!(
        missing.is_empty(),
        "families with no witness and no reason: {missing:?}"
    );
    let stale: Vec<&str> = NO_WITNESS
        .iter()
        .map(|(n, _)| *n)
        .filter(|n| !TEMP_FAMILIES.contains(n) || ws.contains(n))
        .collect();
    assert!(stale.is_empty(), "stale NO_WITNESS rows: {stale:?}");
}

/// Structural guard: no allocating call site of the locals table builds a key from a literal or a
/// `format!` (every temporary's key comes from `tmp_name`; a user binding's key is a variable).
fn literal_key_sites(src: &str) -> Vec<String> {
    let mut out = Vec::new();
    // whitespace removed: rustfmt splits `ctx.locals` / `.insert(` over lines
    let flat: String = src.chars().filter(|c| !c.is_whitespace()).collect();
    for call in [
        "locals.insert(",
        "get_or_alloc_local(",
        "alloc_named(",
        "locals.push((",
    ] {
        let mut from = 0;
        while let Some(i) = flat[from..].find(call) {
            let at = from + i + call.len();
            let rest = flat[at..].trim_start_matches('&');
            if rest.starts_with("format!(") || rest.starts_with('"') {
                out.push(flat[from + i..].chars().take(80).collect());
            }
            from = at;
        }
    }
    out
}

#[test]
fn b1_no_temp_key_outside_tmp_name() {
    let p = literal_key_sites(EMITTER_SRC);
    assert!(
        p.is_empty(),
        "a locals key built outside `tmp_name`: {p:#?}"
    );
}

/// PAIRED CONTROL: a planted `__`-spelled scratch key is caught.
#[test]
fn b1_control_planted_literal_key_is_red() {
    let planted = format!(
        "{EMITTER_SRC}\nfn x() {{ ctx.locals\n    .insert(format!(\"__new{{}}\", i), (l, WasmType::I32)); }}\n"
    );
    assert_eq!(literal_key_sites(&planted).len(), 1);
}

// ---------------------------------------------------------------------------------------------
// B2: a str value in an array (frozen) kernel is refused at admission, every twin
// ---------------------------------------------------------------------------------------------
const B2_TWINS: [(&str, &str); 4] = [
    ("fa", "@wasm\ndef fa(xs: Array[int64]) -> str:\n    return \"x\"\n"),
    ("fb", "@wasm\ndef fb(xs: Array[int64], word: str) -> int:\n    return len(word)\n"),
    ("fc", "@wasm\ndef fc(xs: Array[int64]) -> str | None:\n    return None if len(xs) > 0 else \"x\"\n"),
    ("fd", "@wasm\ndef fd(xs: Array[int64]) -> int:\n    return len(\"abc\")\n"),
];

#[test]
fn b2_str_in_an_array_kernel_is_refused_with_the_closed_tag() {
    for (f, src) in B2_TWINS {
        let r = refusal_of(src, f).unwrap_or_else(|| panic!("`{f}` must be refused:\n{src}"));
        assert!(
            r.contains("[A.4 str-form-not-admitted]") && r.contains("array kernel"),
            "{f}: {r}"
        );
    }
    // the numeric array kernel and the scalar str kernel are each still admitted
    assert!(refusal_of(
        "@wasm\ndef fn_(xs: Array[int64]) -> int:\n    return len(xs)\n",
        "fn_"
    )
    .is_none());
    assert!(refusal_of(
        "@wasm\ndef fs(word: str) -> str:\n    return word + \"x\"\n",
        "fs"
    )
    .is_none());
}

/// PAIRED CONTROL: the `frozen_str_admitted` mutant admits every twin again (RED).
#[test]
fn b2_control_frozen_str_admitted_is_red() {
    for (f, src) in B2_TWINS {
        let m = pyths_parser::parse(src).unwrap();
        let a = pyths_hir::analyze_module_with_faults(
            &m,
            pyths_hir::AdmissionFaults {
                frozen_str_admitted: true,
                ..Default::default()
            },
        );
        assert!(
            a.eligible.contains_key(f),
            "the mutant admits `{f}`: {:?}",
            a.rejected
        );
        assert!(a.array_kernels.contains(f), "`{f}` is an array kernel");
    }
}
