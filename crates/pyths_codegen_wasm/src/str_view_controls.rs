//! A.4 A4-R paired controls (spec `specs/22-10-26-lib-a4-string-subset`, validation V-A4-1,
//! V-A4-2, V-A4-3, V-A4-14, V-A4-17), driven in-crate through the SHIPPED codegen
//! (`codegen_wasm` over `pyths_parser::parse`) and run under wasmi with a host that speaks the
//! scalar boundary of D-A3 (`[u32 len][UTF-8 bytes]` in both directions, `0` = None), saves and
//! restores `__heap_ptr` around every call (the hosts' arena rule) and can POISON the free heap
//! (every i32 word set to 1) before a call. Each SPOT pins CPython's value (`py -3.14`); each
//! mutant is a `cfg(test)` str fault (`str_view::STR_FAULT`) that must turn its SPOT RED. The
//! shipped-host twins (pip wasmtime, the node glue, the Playwright shim) are
//! `tests/pythscribe/strings/test_a4r_*.py`, against a live CPython.

use crate::codegen_wasm;
use crate::str_view::{converse_problems, take_log, STR_FAULT};

// ---------------------------------------------------------------------------------------------
// V-A4-17 (structural): no dormant `[len][bytes]` lowering survives in the emitter.
// ---------------------------------------------------------------------------------------------
const EMITTER_SRC: &str = concat!(include_str!("emit.rs"), include_str!("str_lower.rs"));
const DORMANT: [&str; 10] = [
    "fn emit_fstring(",
    "fn emit_fstring_part(",
    "fn emit_string_concat(",
    "fn emit_string_concat_from_temps(",
    "fn emit_string_eq(",
    "fn emit_string_index(",
    "fn emit_string_case(",
    "fn emit_string_startswith(",
    "fn emit_string_endswith(",
    "fn emit_string_find(",
];

fn dormant_problems(src: &str) -> Vec<String> {
    DORMANT
        .iter()
        .filter(|d| src.contains(*d))
        .map(|d| format!("the dormant byte-indexed lowering `{d}` is back in the emitter (D-A8)"))
        .collect()
}

#[test]
fn v_a4_17_no_dormant_string_lowering() {
    let p = dormant_problems(EMITTER_SRC);
    assert!(p.is_empty(), "{p:?}");
}

/// PAIRED CONTROL: a restored `emit_string_case` is caught.
#[test]
fn v_a4_17_control_restored_case_helper_is_red() {
    let planted = format!("{EMITTER_SRC}\nfn emit_string_case() {{}}\n");
    assert_eq!(dormant_problems(&planted).len(), 1);
}

// ---------------------------------------------------------------------------------------------
// The host (D-A3) and the fault switch
// ---------------------------------------------------------------------------------------------
pub(super) fn with_faults<T>(faults: &[&'static str], f: impl FnOnce() -> T) -> T {
    STR_FAULT.with(|c| *c.borrow_mut() = faults.to_vec());
    let out = std::panic::catch_unwind(std::panic::AssertUnwindSafe(f));
    STR_FAULT.with(|c| c.borrow_mut().clear());
    out.unwrap_or_else(|e| std::panic::resume_unwind(e))
}

#[derive(Clone, Debug)]
pub(super) enum A {
    S(&'static str),
    I(i64),
    /// a `bool` param (an i32 at the boundary)
    B(bool),
}

/// The observable outcome of one call.
#[derive(Debug, PartialEq, Eq)]
pub(super) enum Out {
    Str(String),
    None,
    Int(i64),
    /// (exception code, message)
    Raise(i32, Option<String>),
    /// the return record's bytes are not valid UTF-8 (the strict decoder's WasmInternalError)
    BadUtf8(Vec<u8>),
    Trap(String),
}

pub(super) fn s(x: &str) -> Out {
    Out::Str(x.to_string())
}

/// One instance; calls keep the instance (the "two calls in ONE instance" shape).
pub(super) struct Host {
    store: wasmi::Store<Option<wasmi::Instance>>,
    inst: wasmi::Instance,
}

impl Host {
    pub(super) fn new(wasm: &[u8]) -> Host {
        wasmparser::Validator::new()
            .validate_all(wasm)
            .expect("wasmparser: the module validates");
        let mut config = wasmi::Config::default();
        config.consume_fuel(true);
        let engine = wasmi::Engine::new(&config);
        let module = wasmi::Module::new(&engine, wasm).expect("valid module");
        let mut store = wasmi::Store::new(&engine, None);
        store.set_fuel(500_000_000).unwrap();
        let mut linker = <wasmi::Linker<Option<wasmi::Instance>>>::new(&engine);
        // MU3 (the 3.2 boundary, plan 3.3 is out): a `pythscribe:crm.ucd_<entry>` placeholder forwards to the REAL
        // `ucd` unit of the embedded blob, instantiated on this module's own memory. The splicer replaces this
        // forwarding by the spliced body; the code that runs and the memory it reads are the same.
        let mut ucd = false;
        for imp in module.imports() {
            if imp.module() == crate::crm::PLACEHOLDER_MODULE && imp.name().starts_with("ucd_") {
                ucd = true;
                let sym = imp.name().to_string();
                let ty = imp.ty().func().expect("a function placeholder").clone();
                linker
                    .func_new(imp.module(), imp.name(), ty, move |mut c, args, out| {
                        let unit = c.data().expect("the ucd unit is linked");
                        let f = unit.get_func(&c, &sym).expect("a ucd export");
                        f.call(&mut c, args, out)
                    })
                    .unwrap();
            }
        }
        let inst = linker
            .instantiate(&mut store, &module)
            .expect("instantiate")
            .start(&mut store)
            .expect("start");
        if ucd {
            let blob = crate::crm::Blob::embedded();
            let unit = blob.units.iter().find(|u| u.name == "ucd").expect("ucd");
            let unit = wasmi::Module::new(&engine, &unit.bytes[..]).expect("the ucd unit");
            let mem = inst.get_memory(&store, "memory").expect("memory");
            let mut l2 = <wasmi::Linker<Option<wasmi::Instance>>>::new(&engine);
            l2.define("env", "memory", mem).unwrap();
            let u = l2
                .instantiate(&mut store, &unit)
                .expect("instantiate ucd")
                .start(&mut store)
                .expect("start ucd");
            *store.data_mut() = Some(u);
        }
        Host { store, inst }
    }

    pub(super) fn gi32(&self, name: &str) -> Option<i32> {
        self.inst
            .get_global(&self.store, name)
            .map(|g| g.get(&self.store).i32().unwrap())
    }

    fn set_g(&mut self, name: &str, v: i32) {
        if let Some(g) = self.inst.get_global(&self.store, name) {
            g.set(&mut self.store, wasmi::Val::I32(v)).unwrap();
        }
    }

    fn put(&mut self, text: &str) -> i32 {
        let b = text.as_bytes();
        let alloc = self
            .inst
            .get_typed_func::<i32, i32>(&self.store, "__alloc")
            .unwrap();
        let p = alloc.call(&mut self.store, b.len() as i32 + 4).unwrap();
        let mem = self.inst.get_memory(&self.store, "memory").unwrap();
        let mut rec = (b.len() as u32).to_le_bytes().to_vec();
        rec.extend_from_slice(b);
        mem.write(&mut self.store, p as usize, &rec).unwrap();
        p
    }

    fn read_rec(&self, p: i32) -> Result<String, Vec<u8>> {
        let mem = self.inst.get_memory(&self.store, "memory").unwrap();
        let mut n = [0u8; 4];
        mem.read(&self.store, p as usize, &mut n).unwrap();
        let n = u32::from_le_bytes(n) as usize;
        let mut b = vec![0u8; n];
        mem.read(&self.store, p as usize + 4, &mut b).unwrap();
        String::from_utf8(b.clone()).map_err(|_| b)
    }

    fn poison(&mut self) {
        let mem = self.inst.get_memory(&self.store, "memory").unwrap();
        let sp = self.gi32("__heap_ptr").unwrap() as usize;
        let start = (sp + 7) & !7;
        let size = mem.data_size(&self.store);
        let words = [1u8, 0, 0, 0].repeat((size - start) / 4);
        mem.write(&mut self.store, start, &words).unwrap();
    }

    /// Call `f` with `args`; `ret` = "str" | "opt" | "int" | "bool"; `poison` fills the free heap
    /// with the i32 word 1 first. The heap pointer is restored after the call (the arena rule).
    pub(super) fn call(&mut self, f: &str, args: &[A], ret: &str, poison: bool) -> Out {
        // a numeric-only module has no heap (B1 witnesses): nothing to save or restore
        let sp = self.gi32("__heap_ptr");
        if poison {
            self.poison();
        }
        let mut vals = Vec::new();
        for a in args {
            match a {
                A::S(t) => {
                    let p = self.put(t);
                    vals.push(wasmi::Val::I32(p));
                }
                A::I(v) => vals.push(wasmi::Val::I64(*v)),
                A::B(v) => vals.push(wasmi::Val::I32(*v as i32)),
            }
        }
        self.set_g("__err_code", 0);
        self.set_g("__err_msg", 0);
        let func = self.inst.get_func(&self.store, f).expect("export");
        let mut out = [wasmi::Val::I32(0)];
        let r = func.call(&mut self.store, &vals, &mut out);
        let res = match r {
            Err(e) => Out::Trap(e.to_string()),
            Ok(()) => {
                let code = self.gi32("__err_code").unwrap_or(0);
                if code != 0 {
                    let mp = self.gi32("__err_msg").unwrap_or(0);
                    Out::Raise(
                        code,
                        if mp != 0 {
                            self.read_rec(mp).ok()
                        } else {
                            None
                        },
                    )
                } else {
                    match (ret, &out[0]) {
                        ("int", wasmi::Val::I64(v)) => Out::Int(*v),
                        ("bool", wasmi::Val::I32(v)) => Out::Int(*v as i64),
                        ("opt", wasmi::Val::I32(0)) => Out::None,
                        ("str" | "opt", wasmi::Val::I32(p)) => match self.read_rec(*p) {
                            Ok(t) => Out::Str(t),
                            Err(b) => Out::BadUtf8(b),
                        },
                        other => panic!("unexpected result {other:?}"),
                    }
                }
            }
        };
        if let Some(sp) = sp {
            self.set_g("__heap_ptr", sp);
        }
        res
    }
}

pub(super) fn compile(src: &str, must: &[&str]) -> Vec<u8> {
    let out = codegen_wasm(&pyths_parser::parse(src).expect("parse"));
    for m in must {
        assert!(
            out.compiled_functions.iter().any(|n| n == m),
            "`{m}` must be admitted: {:?}\n{src}",
            out.rejected_functions
        );
    }
    out.wasm
}

pub(super) fn refusal_of(src: &str, fname: &str) -> Option<String> {
    let out = codegen_wasm(&pyths_parser::parse(src).expect("parse"));
    if out.compiled_functions.iter().any(|n| n == fname) {
        return None;
    }
    Some(
        out.rejected_functions
            .iter()
            .find(|(n, _)| n == fname)
            .map(|(_, r)| r.clone())
            .unwrap_or_else(|| "<no reason>".into()),
    )
}

/// The A4-R SPOT kernels (validation V-A4-1..V-A4-3 witnessed with A4-R's own producers and
/// consumers, build plan B-9). `.ps` names avoid the intrinsic HTML tags (`s`, `a`, `b`, ...).
const KERNELS: &str = r#"
@wasm
def kget(word: str, ix: int) -> str:
    return word[ix]

@wasm
def kcat0(word: str) -> str:
    return (word + "b")[0]

@wasm
def kpre1(word: str) -> str:
    return ("a" + word)[1]

@wasm
def klen(word: str) -> int:
    return len(word)

@wasm
def kcatlen(word: str) -> int:
    return len(word + "t")

@wasm
def keq(left: str, right: str) -> bool:
    return left == right

@wasm
def kne(left: str, right: str) -> bool:
    return left != right

@wasm
def lit(word: str) -> str:
    return word + "é"

@wasm
def maybe_e(word: str) -> str | None:
    return None if word == "" else word + "é"

@wasm
def klen_opt(word: str) -> int:
    return len(maybe_e(word))

@wasm
def tail1(word: str) -> str:
    return word[1]

@wasm
def kh(word: str) -> str:
    return tail1(word + "é")

@wasm
def hplus(word: str) -> str:
    return word + "é"

@wasm
def kk(word: str) -> str | None:
    return hplus(word) if len(word) > 1 else None

@wasm
def kloc(word: str) -> str:
    joined = word + "-"
    return joined + joined

@wasm
def kpick(word: str, n: int) -> str:
    return (word if n > 0 else "z") + "!"
"#;

const ALL: [&str; 16] = [
    "kget", "kcat0", "kpre1", "klen", "kcatlen", "keq", "kne", "lit", "maybe_e", "klen_opt",
    "tail1", "kh", "hplus", "kk", "kloc", "kpick",
];

/// Every A4-R SPOT (kernel, args, ret kind, CPython's value; `py -3.14` for each line).
fn spots() -> Vec<(&'static str, Vec<A>, &'static str, Out)> {
    use A::*;
    vec![
        ("kget", vec![S("éx"), I(1)], "str", s("x")),
        ("kget", vec![S("ax"), I(1)], "str", s("x")),
        ("kget", vec![S("aé"), I(-1)], "str", s("é")),
        ("kget", vec![S("𝔸x"), I(0)], "str", s("𝔸")),
        ("kget", vec![S("a𝔸é"), I(2)], "str", s("é")),
        (
            "kget",
            vec![S("ab"), I(9)],
            "str",
            Out::Raise(
                pyths_hir::GenRaise::StrIndex.code(),
                Some("string index out of range".into()),
            ),
        ),
        (
            "kget",
            vec![S("éb"), I(9)],
            "str",
            Out::Raise(
                pyths_hir::GenRaise::StrIndex.code(),
                Some("string index out of range".into()),
            ),
        ),
        (
            "kget",
            vec![S("éb"), I(-3)],
            "str",
            Out::Raise(
                pyths_hir::GenRaise::StrIndex.code(),
                Some("string index out of range".into()),
            ),
        ),
        ("kcat0", vec![S("ab")], "str", s("a")),
        ("kcat0", vec![S("éb")], "str", s("é")),
        ("kcat0", vec![S("é")], "str", s("é")),
        ("kpre1", vec![S("é")], "str", s("é")),
        ("kpre1", vec![S("x")], "str", s("x")),
        ("klen", vec![S("é")], "int", Out::Int(1)),
        ("klen", vec![S("a")], "int", Out::Int(1)),
        ("klen", vec![S("é𝔸\u{0}x")], "int", Out::Int(4)),
        ("kcatlen", vec![S("ab")], "int", Out::Int(3)),
        ("keq", vec![S("é"), S("é")], "bool", Out::Int(1)),
        ("keq", vec![S("é"), S("e")], "bool", Out::Int(0)),
        ("keq", vec![S(""), S("")], "bool", Out::Int(1)),
        ("keq", vec![S("ab"), S("abc")], "bool", Out::Int(0)),
        ("kne", vec![S("é"), S("e")], "bool", Out::Int(1)),
        ("lit", vec![S("a")], "str", s("aé")),
        ("maybe_e", vec![S("")], "opt", Out::None),
        ("maybe_e", vec![S("b")], "opt", s("bé")),
        (
            "klen_opt",
            vec![S("")],
            "int",
            Out::Raise(
                pyths_hir::GenRaise::LenNone.code(),
                Some("object of type 'NoneType' has no len()".into()),
            ),
        ),
        ("klen_opt", vec![S("b")], "int", Out::Int(2)),
        ("kh", vec![S("éa")], "str", s("a")),
        ("kh", vec![S("a")], "str", s("é")),
        ("kk", vec![S("ab")], "opt", s("abé")),
        ("kk", vec![S("a")], "opt", Out::None),
        ("kloc", vec![S("é")], "str", s("é-é-")),
        ("kpick", vec![S("é"), I(1)], "str", s("é!")),
        ("kpick", vec![S("é"), I(0)], "str", s("z!")),
    ]
}

fn kernels_wasm() -> Vec<u8> {
    compile(KERNELS, &ALL)
}

fn run_spots(wasm: &[u8], poison: bool) -> Vec<String> {
    let mut h = Host::new(wasm);
    let mut bad = Vec::new();
    for (f, args, ret, want) in spots() {
        let got = h.call(f, &args, ret, poison);
        if got != want {
            bad.push(format!("{f}{args:?}: got {got:?}, CPython {want:?}"));
        }
    }
    bad
}

/// The A4-R SPOTs equal CPython, on fresh memory and with the free heap poisoned before each call
/// (V-A4-1's heap-poison leg: a stale flag word reads ASCII, a stale ptr/len reads 1).
#[test]
fn v_a4_r_spots_equal_cpython_fresh_and_poisoned() {
    let w = kernels_wasm();
    assert_eq!(run_spots(&w, false), Vec::<String>::new());
    assert_eq!(run_spots(&w, true), Vec::<String>::new());
}

/// The walk-flag probe (B1): `__strFinish` writes 3 for a walk view; every SPOT stays GREEN (§4.1:
/// any value != 1 walks), with the walk arm COUNTED on the non-ASCII `s[i]` inputs.
#[test]
fn v_a4_1_walk_flag_probe_keeps_every_spot_green_with_the_walk_counted() {
    let w = with_faults(&["str_walk_flag_probe", "a4_arm_counters"], kernels_wasm);
    assert_eq!(run_spots(&w, false), Vec::<String>::new());
    let mut h = Host::new(&w);
    assert_eq!(h.call("kget", &[A::S("éx"), A::I(1)], "str", false), s("x"));
    assert!(
        h.gi32("__a4_arm_walk").unwrap() >= 1,
        "the walk arm never ran"
    );
    let ascii_before = h.gi32("__a4_arm_ascii").unwrap();
    assert_eq!(h.call("kget", &[A::S("ax"), A::I(1)], "str", false), s("x"));
    assert_eq!(
        h.gi32("__a4_arm_ascii").unwrap(),
        ascii_before + 1,
        "the ASCII twin took the walk"
    );
}

/// The two-call ONE-instance witness (V-A4-1): call 1 `kcat0('ab')`, call 2 `kcat0('éb')`.
#[test]
fn v_a4_1_two_calls_one_instance() {
    let w = kernels_wasm();
    let mut h = Host::new(&w);
    assert_eq!(h.call("kcat0", &[A::S("ab")], "str", false), s("a"));
    assert_eq!(h.call("kcat0", &[A::S("éb")], "str", false), s("é"));
    assert_eq!(h.call("kget", &[A::S("ab"), A::I(0)], "str", false), s("a"));
    assert_eq!(h.call("kget", &[A::S("éb"), A::I(0)], "str", false), s("é"));
}

fn red(o: &Out, want: &Out) -> bool {
    o != want
}

/// V-A4-1 missing-finish (S4): the `+` lowering forges a header with valid ptr/len/cplen and NO
/// flag write. (i) fresh memory GREEN (a zero flag walks); (ii) poisoned memory RED (the flag
/// word reads 1: the ASCII arm returns the lone lead byte 0xC3 for `'é'`).
#[test]
fn v_a4_1_control_missing_finish() {
    let w = with_faults(&["str_missing_finish"], kernels_wasm);
    let mut h = Host::new(&w);
    assert_eq!(
        h.call("kcat0", &[A::S("é")], "str", false),
        s("é"),
        "(i) fresh memory"
    );
    let mut h = Host::new(&w);
    let o = h.call("kcat0", &[A::S("é")], "str", true);
    assert_eq!(
        o,
        Out::BadUtf8(vec![0xC3]),
        "(ii) poisoned memory must be RED with the lone lead byte"
    );
}

/// V-A4-1 loose-flag-test (`!= 0`, `& 1`, `> 0`) under the walk-flag probe: RED on `'éx'[1]`
/// (byte 0xA9 for `'x'`), GREEN on the ASCII twin. Without the probe, a correct writer emits 1 and
/// the kind-1 walk value 0 for every view whose code points are all <= U+00FF, so on those SPOTs
/// the loose tests are GREEN (which is why the probe is required); a kind-2 / kind-4 view carries
/// its class (0x200 / 0x400, #633), which `!= 0` and `> 0` misread as ASCII on their own: exactly
/// the SPOTs with such an argument are RED, and `& 1` (both classes even) stays GREEN everywhere.
#[test]
fn v_a4_1_control_loose_flag_tests() {
    for loose in ["str_flag_ne0", "str_flag_and1", "str_flag_gt0"] {
        let w = with_faults(&[loose, "str_walk_flag_probe"], kernels_wasm);
        let mut h = Host::new(&w);
        let o = h.call("kget", &[A::S("éx"), A::I(1)], "str", false);
        assert!(
            red(&o, &s("x")),
            "{loose} under the probe must be RED: {o:?}"
        );
        assert_eq!(
            h.call("kget", &[A::S("ax"), A::I(1)], "str", false),
            s("x"),
            "{loose}: ASCII twin"
        );
        let w = with_faults(&[loose], kernels_wasm);
        let mut h = Host::new(&w);
        assert_eq!(
            h.call("kget", &[A::S("éx"), A::I(1)], "str", false),
            s("x"),
            "{loose} WITHOUT the probe is GREEN on a kind-1 walk view"
        );
        let wide = |args: &[A]| {
            args.iter()
                .any(|a| matches!(a, A::S(t) if t.chars().any(|c| u32::from(c) > 0xFF)))
        };
        let want: Vec<String> = if loose == "str_flag_and1" {
            Vec::new()
        } else {
            spots()
                .into_iter()
                .filter(|(_, args, _, _)| wide(args))
                .map(|(f, args, _, _)| format!("{f}{args:?}"))
                .collect()
        };
        let got: Vec<String> = run_spots(&w, false)
            .into_iter()
            .map(|r| r.split(": got").next().unwrap_or("").to_string())
            .collect();
        let narrow_red: Vec<&String> = got.iter().filter(|g| !want.contains(g)).collect();
        assert!(
            narrow_red.is_empty(),
            "{loose} WITHOUT the probe is GREEN on every SPOT of code points <= U+00FF: {narrow_red:?}"
        );
        if loose != "str_flag_and1" {
            assert!(
                !got.is_empty(),
                "{loose} WITHOUT the probe must be RED on a kind-2 / kind-4 SPOT"
            );
        }
    }
}

/// V-A4-1 lying-flag (`__strFinish` writes 1 always): RED on `'éx'[1]`; ASCII twin GREEN (T-26).
#[test]
fn v_a4_1_control_lying_flag() {
    let w = with_faults(&["str_lying_flag"], kernels_wasm);
    let mut h = Host::new(&w);
    assert!(red(
        &h.call("kget", &[A::S("éx"), A::I(1)], "str", false),
        &s("x")
    ));
    assert_eq!(h.call("kget", &[A::S("ax"), A::I(1)], "str", false), s("x"));
}

/// V-A4-1 lying-cplen (`cplen = len`): RED on `len('é')`; ASCII twin `len('a')` GREEN (T-26).
#[test]
fn v_a4_1_control_lying_cplen() {
    let w = with_faults(&["str_lying_cplen"], kernels_wasm);
    let mut h = Host::new(&w);
    assert_eq!(
        h.call("klen", &[A::S("é")], "int", false),
        Out::Int(2),
        "RED: bytes counted"
    );
    assert_eq!(h.call("klen", &[A::S("a")], "int", false), Out::Int(1));
}

/// V-A4-1 finish-before-fill: RED on a first (fresh) call and on a poisoned first call (the finish
/// scans zero / poison bytes: all ASCII), and on call 2 of one instance.
#[test]
fn v_a4_1_control_finish_before_fill() {
    let w = with_faults(&["str_finish_before_fill"], kernels_wasm);
    let mut h = Host::new(&w);
    assert!(
        red(&h.call("kcat0", &[A::S("é")], "str", false), &s("é")),
        "fresh first call"
    );
    let mut h = Host::new(&w);
    assert!(
        red(&h.call("kcat0", &[A::S("é")], "str", true), &s("é")),
        "poisoned first call"
    );
    let mut h = Host::new(&w);
    let _ = h.call("kcat0", &[A::S("ab")], "str", false);
    assert!(
        red(&h.call("kcat0", &[A::S("éb")], "str", false), &s("é")),
        "call 2"
    );
}

/// V-A4-1 propagated-flag (`+` copies its LEFT operand's flag): RED on `('a' + 'é')[1]` (a byte for
/// `'é'`); the exact AND plant stays GREEN (the control keys on propagation, not concatenation),
/// and the AND plant under the walk-flag probe is RED (T-27: `1 & 3 = 1`).
#[test]
fn v_a4_1_control_propagated_flag_and_the_and_plant() {
    let w = with_faults(&["str_propagated_flag"], kernels_wasm);
    let mut h = Host::new(&w);
    assert!(red(&h.call("kpre1", &[A::S("é")], "str", false), &s("é")));
    let w = with_faults(&["str_and_flag"], kernels_wasm);
    assert_eq!(
        run_spots(&w, false),
        Vec::<String>::new(),
        "the AND plant is exact"
    );
    let w = with_faults(&["str_and_flag", "str_walk_flag_probe"], kernels_wasm);
    let mut h = Host::new(&w);
    assert!(
        red(&h.call("kpre1", &[A::S("é")], "str", false), &s("é")),
        "T-27"
    );
}

// ---------------------------------------------------------------------------------------------
// V-A4-2: R-A4-7 narrowing + the converse provenance test
// ---------------------------------------------------------------------------------------------

/// `len(maybe_e(''))` is CPython's TypeError, twice in one instance; the unnarrowed-use mutant
/// reads the header of address 0 instead (a silent length): RED.
#[test]
fn v_a4_2_narrowing_and_the_unnarrowed_use_control() {
    let w = kernels_wasm();
    let mut h = Host::new(&w);
    let te = Out::Raise(
        pyths_hir::GenRaise::LenNone.code(),
        Some("object of type 'NoneType' has no len()".into()),
    );
    assert_eq!(h.call("klen_opt", &[A::S("")], "int", false), te);
    assert_eq!(h.call("klen_opt", &[A::S("")], "int", false), te);
    let w = with_faults(&["str_unnarrowed_len"], kernels_wasm);
    let mut h = Host::new(&w);
    let o = h.call("klen_opt", &[A::S("")], "int", false);
    assert!(
        matches!(o, Out::Int(_)),
        "the unnarrowed read must give a silent length: {o:?}"
    );
}

fn provenance_problems(faults: &[&'static str]) -> Vec<String> {
    with_faults(faults, || {
        take_log();
        let _ = codegen_wasm(&pyths_parser::parse(KERNELS).unwrap());
        converse_problems(&take_log())
    })
}

/// The converse provenance test: every view any consumer reads resolves, through merges, callee
/// returns, body parameters and locals, to `emit_str_finish` sites only.
#[test]
fn v_a4_2_every_read_view_traces_to_a_finish() {
    let p = provenance_problems(&[]);
    assert!(p.is_empty(), "{p:?}");
    // non-vacuity: the log saw reads of every origin kind
    let events = with_faults(&[], || {
        take_log();
        let _ = codegen_wasm(&pyths_parser::parse(KERNELS).unwrap());
        take_log()
    });
    let dbg = format!("{events:?}");
    for kind in [
        "BodyParam",
        "CallRet",
        "Local",
        "OutBuf",
        "HostBytes",
        "DataBytes",
    ] {
        assert!(dbg.contains(kind), "the provenance log never saw `{kind}`");
    }
}

/// PAIRED CONTROLS: forge-behind-local / -call / -merge plants are caught.
#[test]
fn v_a4_2_controls_forged_provenance_is_red() {
    for (fault, needle) in [
        ("str_forge_local", "forge-behind-local"),
        ("str_forge_call", "forge-behind-call"),
        ("str_forge_merge", "forge-behind-merge"),
    ] {
        let p = provenance_problems(&[fault]);
        assert!(p.iter().any(|x| x.contains(needle)), "{fault}: {p:?}");
    }
}

// ---------------------------------------------------------------------------------------------
// V-A4-3: the wrapper / `$body` split and literal hoisting
// ---------------------------------------------------------------------------------------------

/// An internal call passes a VIEW (never a host record); the call-the-wrapper mutant is RED.
#[test]
fn v_a4_3_internal_call_and_the_call_the_wrapper_control() {
    let w = kernels_wasm();
    let mut h = Host::new(&w);
    assert_eq!(h.call("kh", &[A::S("éa")], "str", false), s("a"));
    let w = with_faults(&["str_call_the_wrapper"], kernels_wasm);
    let mut h = Host::new(&w);
    let o = h.call("kh", &[A::S("éa")], "str", false);
    assert!(red(&o, &s("a")), "the wrapper target must be RED: {o:?}");
}

/// `lit('a')` then (heap poisoned) `lit('b')` on ONE instance; the literal-in-global mutant (one
/// finish per module, in a global) is RED on the poisoned second call.
#[test]
fn v_a4_3_literal_hoisting_and_the_literal_in_global_control() {
    let w = kernels_wasm();
    let mut h = Host::new(&w);
    assert_eq!(h.call("lit", &[A::S("a")], "str", false), s("aé"));
    assert_eq!(h.call("lit", &[A::S("b")], "str", true), s("bé"));
    let w = with_faults(&["str_literal_in_global"], kernels_wasm);
    let mut h = Host::new(&w);
    assert_eq!(
        h.call("lit", &[A::S("a")], "str", false),
        s("aé"),
        "call 1 is fine"
    );
    let o = h.call("lit", &[A::S("b")], "str", true);
    assert!(
        red(&o, &s("bé")),
        "the cached header lies in reclaimed, poisoned memory: {o:?}"
    );
}

/// A lone-surrogate literal never reaches admission: the lexer refuses it by key (#603). The
/// escape SPELLING kept as text (an escaped backslash) still makes the function inadmissible,
/// named `lone-surrogate` (R-U-W5, conservative); the admitted-anyway mutant is RED on this
/// admission leg.
#[test]
fn v_a4_3_lone_surrogate_literal_is_refused() {
    let genuine = "@wasm\ndef bad(word: str) -> str:\n    return word + \"\\ud800\"\n";
    let e = format!(
        "{:?}",
        pyths_parser::parse(genuine).expect_err("refused by the lexer")
    );
    assert!(e.contains("refusal:lone-surrogate-literal"), "{e}");
    let src = "@wasm\ndef bad(word: str) -> str:\n    return word + \"\\\\ud800\"\n";
    let r = refusal_of(src, "bad").expect("refused");
    assert!(r.contains("[lone-surrogate]"), "{r}");
    let m = pyths_parser::parse(src).unwrap();
    let off = pyths_hir::AdmissionFaults {
        lone_surrogate_literal_admitted: true,
        ..Default::default()
    };
    let a = pyths_hir::analyze_module_with_faults(&m, off);
    assert!(
        a.eligible.contains_key("bad"),
        "the mutant admits it (the control's RED)"
    );
}

// ---------------------------------------------------------------------------------------------
// V-A4-14 (unit): explicit-only routing (R-A4-70, decision Q1)
// ---------------------------------------------------------------------------------------------
#[test]
fn v_a4_14_explicit_only_and_the_auto_admits_str_control() {
    let auto = "def f(word: str) -> int:\n    return len(word)\n";
    let r = refusal_of(auto, "f").expect("automatic routing keeps a str function on JS");
    assert!(r.contains("str"), "the reason names the str: {r}");
    assert!(
        refusal_of(&format!("@wasm\n{auto}"), "f").is_none(),
        "an explicit request admits it"
    );
    // an automatic-routing caller of an explicit string function stays JS too
    let mixed = "@wasm\ndef g(n: int) -> str:\n    return \"ab\"\n\ndef f(n: int) -> int:\n    return len(g(n))\n";
    let r = refusal_of(mixed, "f").expect("auto caller of a str fn stays JS");
    assert!(r.contains("R-A4-70"), "{r}");
    let m = pyths_parser::parse(auto).unwrap();
    let a = pyths_hir::analyze_module_with_faults(
        &m,
        pyths_hir::AdmissionFaults {
            auto_admits_str: true,
            ..Default::default()
        },
    );
    assert!(
        a.eligible.contains_key("f"),
        "auto_admits_str admits it (the control's RED)"
    );
}

// ---------------------------------------------------------------------------------------------
// V-A4-17: an unadmitted method reaching codegen is an internal compiler error
// ---------------------------------------------------------------------------------------------
const UNLOWERED: &str = "@wasm\ndef tt(word: str) -> str:\n    return word.expandtabs()\n";

fn unlowered_out() -> (Vec<String>, Vec<(String, String)>, Vec<u8>) {
    let m = pyths_parser::parse(UNLOWERED).unwrap();
    let a = pyths_hir::analyze_module_with_faults(
        &m,
        pyths_hir::AdmissionFaults {
            admit_str_unlowered: true,
            ..Default::default()
        },
    );
    assert!(
        a.eligible.contains_key("tt"),
        "the planted admission reaches codegen"
    );
    let out = crate::codegen_wasm_from(&m, a);
    (out.compiled_functions, out.rejected_functions, out.wasm)
}

#[test]
fn v_a4_17_unadmitted_method_is_an_ice_and_the_arm_restored_control() {
    assert!(
        refusal_of(UNLOWERED, "tt").is_some_and(|r| r.contains("expandtabs")),
        "unplanted: refused at admission"
    );
    let (compiled, rejected, _) = unlowered_out();
    assert!(!compiled.contains(&"tt".to_string()));
    let r = &rejected.iter().find(|(n, _)| n == "tt").unwrap().1;
    assert!(
        r.contains("internal compiler error") && r.contains(".expandtabs()"),
        "{r}"
    );
    let (compiled, _, wasm) = with_faults(&["str_method_arm_restored"], unlowered_out);
    assert!(
        compiled.contains(&"tt".to_string()),
        "arm-restored compiles (RED)"
    );
    let mut h = Host::new(&wasm);
    // the restored arm's placeholder 0 is a NULL view: the wrapper returns record 0 (no str)
    let o = h.call("tt", &[A::S("ab cd")], "opt", false);
    assert_eq!(
        o,
        Out::None,
        "the silent placeholder, not CPython's 'ab cd'"
    );
}

// ---------------------------------------------------------------------------------------------
// S-1 (Fable r1): a no-op string statement (a docstring) never makes a function a str kernel
// ---------------------------------------------------------------------------------------------
/// (documented source, undocumented twin with the SAME line count, the function name)
const DOC_TWINS: [(&str, &str, &str); 4] = [
    // a numeric explicit kernel with a docstring
    (
        "@wasm\ndef kdoc(x: int) -> int:\n    \"\"\"doc\"\"\"\n    return x + 1\n",
        "@wasm\ndef kdoc(x: int) -> int:\n    # doc\n    return x + 1\n",
        "kdoc",
    ),
    // a str kernel with a docstring (no per-call finish of the docstring)
    (
        "@wasm\ndef sdoc(word: str) -> int:\n    \"\"\"doc\"\"\"\n    return len(word)\n",
        "@wasm\ndef sdoc(word: str) -> int:\n    # doc\n    return len(word)\n",
        "sdoc",
    ),
    // a bare string statement in a nested block, next to a real statement
    (
        "@wasm\ndef knest(x: int) -> int:\n    if x > 0:\n        \"note\"\n        x = x + 1\n    return x\n",
        "@wasm\ndef knest(x: int) -> int:\n    if x > 0:\n        # note\n        x = x + 1\n    return x\n",
        "knest",
    ),
    // a docstring holding a lone-surrogate escape SPELLING (an escaped backslash): never a
    // value, so never refused (a docstring decoding to a lone surrogate is a lexer refusal, #603)
    (
        "@wasm\ndef ksur(x: int) -> int:\n    \"\"\"\\\\ud800\"\"\"\n    return x * 2\n",
        "@wasm\ndef ksur(x: int) -> int:\n    # surrogate\n    return x * 2\n",
        "ksur",
    ),
];

fn doc_twin_problems(emit: impl Fn(&str) -> crate::WasmCodegenOutput) -> Vec<String> {
    let mut p = Vec::new();
    for (doc, plain, name) in DOC_TWINS {
        let (d, t) = (emit(doc), emit(plain));
        if !t.compiled_functions.iter().any(|n| n == name) {
            p.push(format!(
                "the undocumented twin `{name}` is not admitted (fixture)"
            ));
        }
        if !d.compiled_functions.iter().any(|n| n == name) {
            p.push(format!(
                "`{name}` with a docstring is not admitted: {:?}",
                d.rejected_functions
            ));
        } else if d.wasm != t.wasm {
            p.push(format!(
                "`{name}`: the docstring changed the emitted module ({} B vs {} B)",
                d.wasm.len(),
                t.wasm.len()
            ));
        }
    }
    p
}

fn shipped(src: &str) -> crate::WasmCodegenOutput {
    codegen_wasm(&pyths_parser::parse(src).expect("parse"))
}

#[test]
fn s1_docstring_emits_byte_identically_to_the_undocumented_twin() {
    let p = doc_twin_problems(shipped);
    assert!(p.is_empty(), "{p:?}");
    // the numeric kernel is not a str kernel: no `__strFinish`, no pooled text
    let m = pyths_parser::parse(DOC_TWINS[0].0).unwrap();
    let a = pyths_hir::analyze_module(&m);
    assert!(
        !a.eligible["kdoc"].str_kernel,
        "a docstring made `kdoc` a str kernel"
    );
}

/// Automatic routing is untouched by the view: a documented automatic function keeps the base
/// refusal byte for byte (R-A4-70 / V-A4-14: the routing table equals the base table).
#[test]
fn s1_automatic_routing_keeps_the_docstring_refusal() {
    let r = refusal_of(
        "def adoc(x: int) -> int:\n    \"\"\"doc\"\"\"\n    return x + 1\n",
        "adoc",
    )
    .expect("automatic routing keeps a documented function on JS, as the base did");
    assert!(r.contains("string literals are not supported"), "{r}");
}

/// PAIRED CONTROL (admission): the admission reads the raw module, so the docstring counts as a
/// str value again (`kdoc` becomes a str kernel) -- RED.
#[test]
fn s1_control_docstring_counted_at_admission_is_red() {
    let counted = pyths_hir::AdmissionFaults {
        noop_str_stmt_counted: true,
        ..Default::default()
    };
    let p = doc_twin_problems(|src| {
        let m = pyths_parser::parse(src).expect("parse");
        crate::codegen_wasm_from(&m, pyths_hir::analyze_module_with_faults(&m, counted))
    });
    assert!(
        p.iter().any(|x| x.contains("`kdoc`")),
        "the counted docstring must change the kdoc module: {p:?}"
    );
    let m = pyths_parser::parse(DOC_TWINS[0].0).unwrap();
    let a = pyths_hir::analyze_module_with_faults(&m, counted);
    assert!(
        a.eligible["kdoc"].str_kernel,
        "the mutant makes kdoc a str kernel"
    );
}

/// PAIRED CONTROL (emission): the emitter reads the raw module, so the docstring is pooled /
/// lowered again -- RED.
#[test]
fn s1_control_docstring_emitted_is_red() {
    let p = with_faults(&["noop_str_stmt_emitted"], || doc_twin_problems(shipped));
    assert!(!p.is_empty(), "the emitted docstring must change a module");
}

// ---------------------------------------------------------------------------------------------
// S-3 (Fable r1): a refusal names the construct (a module global read; a keyword call)
// ---------------------------------------------------------------------------------------------
#[test]
fn s3_module_global_read_is_refused_by_name() {
    let src =
        "PREFIX = \"ab\"\n\n@wasm\ndef g(word: str) -> int:\n    return len(PREFIX) + len(word)\n";
    let r = refusal_of(src, "g").expect("refused");
    assert!(
        r.contains("[A.4 str-form-not-admitted]") && r.contains("module-level binding `PREFIX`"),
        "{r}"
    );
    assert!(!r.contains("515 stand-in"), "the old wrong text: {r}");
    // a param / local that shadows the module name is a value of the function: admitted
    let shadow = "PREFIX = \"ab\"\n\n@wasm\ndef g2(PREFIX: str) -> int:\n    return len(PREFIX)\n";
    assert!(
        refusal_of(shadow, "g2").is_none(),
        "{:?}",
        refusal_of(shadow, "g2")
    );
    let local = "PREFIX = \"ab\"\n\n@wasm\ndef g3(word: str) -> int:\n    PREFIX = word + \"x\"\n    return len(PREFIX)\n";
    assert!(
        refusal_of(local, "g3").is_none(),
        "{:?}",
        refusal_of(local, "g3")
    );
}

#[test]
fn s3_keyword_call_is_refused_as_a_keyword_call() {
    let src = "@wasm\ndef hh(word: str) -> str:\n    return word + \"x\"\n\n@wasm\ndef kk(word: str) -> int:\n    return len(hh(word=word))\n";
    let r = refusal_of(src, "kk").expect("refused");
    assert!(
        r.contains("[A.4 str-form-not-admitted]")
            && r.contains("keyword argument in a call of `hh`"),
        "{r}"
    );
    assert!(!r.contains("wrong arity"), "the old wrong text: {r}");
    // the positional twin is admitted
    let pos = src.replace("hh(word=word)", "hh(word)");
    assert!(
        refusal_of(&pos, "kk").is_none(),
        "{:?}",
        refusal_of(&pos, "kk")
    );
}

// A.4 A4-R codex r1 B1 + B2 controls (the same host)
#[path = "str_view_controls_b1.rs"]
mod b1;
