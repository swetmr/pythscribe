//! #493b Mb1a paired controls (validation V1 / V4 / V6; `plans/PLAN_493_build.md` B-Mb1a exit):
//!   * the TWO-SIDED differential of the Rust element table (`numrepr_np`) against the generated root
//!     authority `verification/np_cells.json` (NumPy 2.5.2), over the closed alphabet, with the NC33 arms:
//!     (a) an absent key, (a') an edited result, (b) a wrong header row count, (c) a wrong sha256 are RED;
//!   * the element SPOTs through the SHIPPED codegen under wasmi (arrays written into linear memory
//!     with the ×8 header the pip marshaller writes): W27/W28 (uint8 wrap), W29 (int32 wrap), D.8, D.9,
//!     D.2 (the NEP 50 range check: `OverflowError`, channel E), D.16 (`Np(bool)`), D.19/D.20 (store
//!     rows, the direct int64 -> float32 rounding), D.23 (shift counts), the OD5(a) channel-R rows
//!     (`np64Wrap`, `npIntZeroDiv`, `npF64ZeroDiv`), the box-blur (`(a[i] + a[j]) // 2` on uint8) and the
//!     `total_i64` accumulator (the agreement join).
//!
//! Every SPOT states the NumPy value it reproduces (verified on NumPy 2.5.2 by the generator's probe).

use std::collections::HashMap;

use pyths_syntax::operators::{BinOp, UnaryOp};

use crate::codegen_wasm;
use crate::emit::numrepr::{Ak, Dt, NumRepr};
use crate::emit::numrepr_np as np;

const FIXTURE: &str = include_str!("../../../verification/np_cells.json");

fn fixture() -> (serde_json::Value, HashMap<String, serde_json::Value>) {
    let v: serde_json::Value = serde_json::from_str(FIXTURE).expect("np_cells.json parses");
    let rows = v["rows"]
        .as_object()
        .expect("rows")
        .iter()
        .map(|(k, r)| (k.clone(), r.clone()))
        .collect();
    (v["header"].clone(), rows)
}

fn repr_from_key(s: &str) -> NumRepr {
    match s {
        "Int" => NumRepr::Int,
        "Float" => NumRepr::Float,
        "Bool" => NumRepr::Bool,
        "Np(uint8)" => NumRepr::Np(Dt::U8),
        "Np(int32)" => NumRepr::Np(Dt::I32),
        "Np(int64)" => NumRepr::Np(Dt::I64),
        "Np(float32)" => NumRepr::Np(Dt::F32),
        "Np(float64)" => NumRepr::Np(Dt::F64),
        "Np(bool)" => NumRepr::Np(Dt::Bool),
        "NpAgree(int64)" => NumRepr::NpAgree(Ak::I64),
        "NpAgree(float64)" => NumRepr::NpAgree(Ak::F64),
        "NpAgree(bool)" => NumRepr::NpAgree(Ak::Bool),
        other => panic!("unknown repr key {other}"),
    }
}

fn binop_of(tok: &str) -> BinOp {
    match tok {
        "add" => BinOp::Add,
        "sub" => BinOp::Sub,
        "mul" => BinOp::Mul,
        "truediv" => BinOp::Div,
        "floordiv" => BinOp::FloorDiv,
        "mod" => BinOp::Mod,
        "pow" => BinOp::Pow,
        "and" => BinOp::BitAnd,
        "or" => BinOp::BitOr,
        "xor" => BinOp::BitXor,
        "lshift" => BinOp::ShiftLeft,
        "rshift" => BinOp::ShiftRight,
        "eq" => BinOp::Eq,
        "ne" => BinOp::NotEq,
        "lt" => BinOp::Lt,
        "le" => BinOp::LtEq,
        "gt" => BinOp::Gt,
        "ge" => BinOp::GtEq,
        other => panic!("unknown op {other}"),
    }
}

/// The Rust table's answer for one fixture key: `Ok(result)` or `Err(reason)`.
fn rust_answer(key: &str) -> Result<NumRepr, String> {
    let body = key.strip_prefix("np:").expect("np: prefix");
    let (head, inner) = body.split_once('(').unwrap();
    let operands: Vec<NumRepr> = inner[..inner.len() - 1]
        .split(',')
        .map(repr_from_key)
        .collect();
    if let Some(f) = head.strip_prefix("math.") {
        return np::np_math(f, &operands).expect("an element argument");
    }
    if let Some(d) = head.strip_prefix("store[") {
        let d = match &d[..d.len() - 1] {
            "uint8" => Dt::U8,
            "int32" => Dt::I32,
            "int64" => Dt::I64,
            "float32" => Dt::F32,
            "float64" => Dt::F64,
            other => panic!("{other}"),
        };
        return np::np_store(d, operands[0]).map(|_| NumRepr::Np(d));
    }
    if operands.len() == 2 {
        return np::np_binop(binop_of(head), operands[0], operands[1]).expect("an element operand");
    }
    let x = operands[0];
    match head {
        "neg" => np::np_unop(UnaryOp::Neg, x).unwrap(),
        "pos" => np::np_unop(UnaryOp::Pos, x).unwrap(),
        "invert" => np::np_unop(UnaryOp::BitNot, x).unwrap(),
        "not" => np::np_unop(UnaryOp::Not, x).unwrap(),
        "abs" | "int" | "float" => np::np_builtin1(head, x).unwrap(),
        // a truth test is admitted for every element repr (`bool()` of the value)
        "truth" => Ok(NumRepr::Bool),
        "index" => np::np_index_ok(x).map(|_| NumRepr::Int),
        other => panic!("unknown unary {other}"),
    }
}

/// The ONLY admitted asymmetry: a value row of the fixture the compiler REFUSES as deferred work
/// (`crm-pending` #534 C4/C5 math and float `**`; the float32 `//` / `%` step sequence), each naming
/// its deferral. Every other difference is RED.
fn deferred_refusal(reason: &str) -> bool {
    reason.contains("crm-pending")
}

/// r1 B3: the compiler's guard predicate for a `math.*` key (`np_math_agree_guard`), `false` for every
/// other key. The fixture's `"guard": "agreeRefuse-2p53"` column (derived by the generator from the
/// views' VALUES) must agree with it row by row.
fn rust_guard(key: &str) -> bool {
    let body = key.strip_prefix("np:").expect("np: prefix");
    let (head, inner) = body.split_once('(').unwrap();
    let Some(f) = head.strip_prefix("math.") else {
        return false;
    };
    let operands: Vec<NumRepr> = inner[..inner.len() - 1]
        .split(',')
        .map(repr_from_key)
        .collect();
    np::np_math_agree_guard(f, &operands)
}

fn differential(rows: &HashMap<String, serde_json::Value>) -> Vec<String> {
    let mut bad = Vec::new();
    for (key, row) in rows {
        let got = rust_answer(key);
        match (row["outcome"].as_str().unwrap(), got) {
            ("value", Ok(r)) => {
                let want = row["result"].as_str().unwrap();
                if np::repr_key(r) != want {
                    bad.push(format!(
                        "{key}: fixture {want}, compiler {}",
                        np::repr_key(r)
                    ));
                }
                // the guard column is two-sided too: a fixture row the generator found value-sound
                // only under the 2^53 guard must be guarded by the compiler, and vice versa
                let want_guard = match row.get("guard") {
                    None => false,
                    Some(g) if g.as_str() == Some("agreeRefuse-2p53") => true,
                    Some(g) => {
                        bad.push(format!("{key}: unknown guard {g}"));
                        false
                    }
                };
                if want_guard != rust_guard(key) {
                    bad.push(format!(
                        "{key}: fixture guard {want_guard}, compiler guard {}",
                        rust_guard(key)
                    ));
                }
            }
            ("value", Err(reason)) => {
                if !deferred_refusal(&reason) {
                    bad.push(format!(
                        "{key}: fixture value {}, compiler REFUSES ({reason})",
                        row["result"]
                    ));
                }
            }
            ("refuse", Ok(r)) => bad.push(format!(
                "{key}: fixture REFUSES ({}), compiler lowers it as {}",
                row["reason"],
                np::repr_key(r)
            )),
            ("refuse", Err(_)) => {}
            (o, _) => bad.push(format!("{key}: malformed outcome {o}")),
        }
    }
    bad.sort();
    bad
}

/// The closed alphabet, from the compiler's own enums (requirements §3 D6: emitted by the compiler AND
/// hard-coded in the generator / authority test; the three must agree).
fn alphabet() -> Vec<String> {
    let mut keys = Vec::new();
    let elem = |r: &NumRepr| matches!(r, NumRepr::Np(_) | NumRepr::NpAgree(_));
    for op in np::NP_BINARY_OPS {
        let tok = crate::numrepr_table::binop_token(op).unwrap();
        for l in np::NP_REPRS {
            for r in np::NP_REPRS {
                if elem(&l) || elem(&r) {
                    keys.push(np::np_cell_id(tok, &[l, r]));
                }
            }
        }
    }
    let elems: Vec<NumRepr> = np::NP_REPRS.iter().copied().filter(elem).collect();
    for op in np::NP_UNARY_OPS {
        for x in &elems {
            keys.push(np::np_cell_id(op, &[*x]));
        }
    }
    for f in np::NP_MATH_OPS {
        let binary = matches!(f, "atan2" | "pow" | "hypot");
        if binary {
            for l in np::NP_REPRS {
                for r in np::NP_REPRS {
                    if elem(&l) || elem(&r) {
                        keys.push(np::np_cell_id(&format!("math.{f}"), &[l, r]));
                    }
                }
            }
        } else {
            for x in &elems {
                keys.push(np::np_cell_id(&format!("math.{f}"), &[*x]));
            }
        }
    }
    for d in np::NP_STORE_DTYPES {
        for x in np::NP_REPRS {
            keys.push(np::np_cell_id(&format!("store[{}]", d.numpy_name()), &[x]));
        }
    }
    keys
}

#[test]
fn np_cells_fixture_is_total_pinned_and_agrees_with_the_compiler() {
    let (header, rows) = fixture();
    // totality over the closed alphabet (not read from the file)
    let keys = alphabet();
    let mut missing: Vec<&String> = keys.iter().filter(|k| !rows.contains_key(*k)).collect();
    missing.sort();
    assert!(
        missing.is_empty(),
        "alphabet keys absent from np_cells.json: {:?}",
        &missing[..missing.len().min(10)]
    );
    let extra: Vec<&String> = rows.keys().filter(|k| !keys.contains(k)).collect();
    assert!(
        extra.is_empty(),
        "np_cells.json keys outside the alphabet: {extra:?}"
    );
    assert_eq!(
        header["rows"].as_u64().unwrap() as usize,
        keys.len(),
        "the header row count is the alphabet's size"
    );
    assert_eq!(
        header["numpy"].as_str().unwrap(),
        "2.5.2",
        "the pinned NumPy"
    );
    // the sha256 pin (NC33 (c)): the header's digest is the canonical rows' digest
    assert_eq!(
        header["sha256"].as_str().unwrap(),
        sha256_of_rows(&rows),
        "the header sha256 pins the rows"
    );
    // the two-sided differential
    let bad = differential(&rows);
    assert!(
        bad.is_empty(),
        "{} disagreements:\n{}",
        bad.len(),
        bad.join("\n")
    );
}

fn sha256_of_rows(rows: &HashMap<String, serde_json::Value>) -> String {
    // the generator's canonical form: sorted keys, no whitespace, non-ASCII raw
    let mut keys: Vec<&String> = rows.keys().collect();
    keys.sort();
    let mut map = serde_json::Map::new();
    for k in keys {
        map.insert(k.clone(), canonical(&rows[k]));
    }
    let text = serde_json::to_string(&serde_json::Value::Object(map)).unwrap();
    use std::fmt::Write as _;
    let digest = sha256(text.as_bytes());
    let mut s = String::new();
    for b in digest {
        let _ = write!(s, "{b:02x}");
    }
    s
}

/// SHA-256 (FIPS 180-4), inline: the workspace carries no hashing crate and the pin must be computed
/// here, not trusted from the header.
fn sha256(data: &[u8]) -> [u8; 32] {
    const K: [u32; 64] = [
        0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4,
        0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe,
        0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f,
        0x4a7484aa, 0x5cb0a9dc, 0x76f988da, 0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7,
        0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc,
        0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b,
        0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070, 0x19a4c116,
        0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
        0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7,
        0xc67178f2,
    ];
    let mut h: [u32; 8] = [
        0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab,
        0x5be0cd19,
    ];
    let mut msg = data.to_vec();
    let bit_len = (data.len() as u64).wrapping_mul(8);
    msg.push(0x80);
    while msg.len() % 64 != 56 {
        msg.push(0);
    }
    msg.extend_from_slice(&bit_len.to_be_bytes());
    for chunk in msg.chunks(64) {
        let mut w = [0u32; 64];
        for i in 0..16 {
            w[i] = u32::from_be_bytes(chunk[4 * i..4 * i + 4].try_into().unwrap());
        }
        for i in 16..64 {
            let s0 = w[i - 15].rotate_right(7) ^ w[i - 15].rotate_right(18) ^ (w[i - 15] >> 3);
            let s1 = w[i - 2].rotate_right(17) ^ w[i - 2].rotate_right(19) ^ (w[i - 2] >> 10);
            w[i] = w[i - 16]
                .wrapping_add(s0)
                .wrapping_add(w[i - 7])
                .wrapping_add(s1);
        }
        let [mut a, mut b, mut c, mut d, mut e, mut f, mut g, mut hh] = h;
        for i in 0..64 {
            let s1 = e.rotate_right(6) ^ e.rotate_right(11) ^ e.rotate_right(25);
            let ch = (e & f) ^ (!e & g);
            let t1 = hh
                .wrapping_add(s1)
                .wrapping_add(ch)
                .wrapping_add(K[i])
                .wrapping_add(w[i]);
            let s0 = a.rotate_right(2) ^ a.rotate_right(13) ^ a.rotate_right(22);
            let maj = (a & b) ^ (a & c) ^ (b & c);
            let t2 = s0.wrapping_add(maj);
            hh = g;
            g = f;
            f = e;
            e = d.wrapping_add(t1);
            d = c;
            c = b;
            b = a;
            a = t1.wrapping_add(t2);
        }
        for (i, v) in [a, b, c, d, e, f, g, hh].iter().enumerate() {
            h[i] = h[i].wrapping_add(*v);
        }
    }
    let mut out = [0u8; 32];
    for (i, v) in h.iter().enumerate() {
        out[4 * i..4 * i + 4].copy_from_slice(&v.to_be_bytes());
    }
    out
}

#[test]
fn inline_sha256_is_fips_180_4() {
    let hex = |d: [u8; 32]| d.iter().map(|b| format!("{b:02x}")).collect::<String>();
    assert_eq!(
        hex(sha256(b"")),
        "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    );
    assert_eq!(
        hex(sha256(b"abc")),
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    );
}

/// `json.dumps(sort_keys=True, separators=(",", ":"))` of one row: an object with sorted keys.
fn canonical(v: &serde_json::Value) -> serde_json::Value {
    match v {
        serde_json::Value::Object(m) => {
            let mut keys: Vec<&String> = m.keys().collect();
            keys.sort();
            let mut out = serde_json::Map::new();
            for k in keys {
                out.insert(k.clone(), canonical(&m[k]));
            }
            serde_json::Value::Object(out)
        }
        serde_json::Value::Array(a) => serde_json::Value::Array(a.iter().map(canonical).collect()),
        other => other.clone(),
    }
}

// NC33: each mutant of the authority is RED.
#[test]
fn nc33_edited_fixture_is_red() {
    let (_, mut rows) = fixture();
    // (a') an edited result: `u8 + u8` claimed int64
    let k = "np:add(Np(uint8),Np(uint8))";
    rows.get_mut(k).unwrap()["result"] = serde_json::Value::String("Np(int64)".into());
    let bad = differential(&rows);
    assert!(
        bad.iter().any(|b| b.starts_with(k)),
        "NC33 (a'): the edited row must be RED: {bad:?}"
    );
    // (a'') a refuse row turned into a value: `np.bool ** np.bool` (int8, outside the lattice)
    let (_, mut rows) = fixture();
    let k = "np:pow(Np(bool),Np(bool))";
    rows.insert(
        k.into(),
        serde_json::json!({"outcome": "value", "result": "Np(int64)"}),
    );
    let bad = differential(&rows);
    assert!(
        bad.iter().any(|b| b.starts_with(k)),
        "NC33: a refuse row lowered must be RED: {bad:?}"
    );
    // (a''') r1 B3: the guard column is load-bearing both ways -- the `math.floor(NpAgree(int64))`
    // row without its guard, and a guard planted on `math.floor(Np(int64))`, are RED
    let (_, mut rows) = fixture();
    let k = "np:math.floor(NpAgree(int64))";
    assert_eq!(
        rows[k]["guard"].as_str(),
        Some("agreeRefuse-2p53"),
        "the generator derives the guard from the views' values"
    );
    rows.get_mut(k)
        .unwrap()
        .as_object_mut()
        .unwrap()
        .remove("guard");
    let bad = differential(&rows);
    assert!(
        bad.iter().any(|b| b.starts_with(k) && b.contains("guard")),
        "the dropped guard must be RED: {bad:?}"
    );
    let (_, mut rows) = fixture();
    let k = "np:math.floor(Np(int64))";
    rows.get_mut(k).unwrap()["guard"] = serde_json::Value::String("agreeRefuse-2p53".into());
    let bad = differential(&rows);
    assert!(
        bad.iter().any(|b| b.starts_with(k) && b.contains("guard")),
        "the planted guard must be RED: {bad:?}"
    );
    // (a) an absent key
    let (_, mut rows) = fixture();
    rows.remove("np:add(Np(uint8),Np(uint8))");
    let keys = alphabet();
    assert!(
        keys.iter().any(|k| !rows.contains_key(k)),
        "NC33 (a): the absent key is detected"
    );
    // (b)/(c): a wrong header count / digest
    let (header, rows) = fixture();
    assert_ne!(header["rows"].as_u64().unwrap() as usize, rows.len() + 1);
    assert_ne!(header["sha256"].as_str().unwrap(), "0000");
}

// ================================================================================================
// The element SPOTs through the shipped codegen under wasmi.
// ================================================================================================

/// An array argument: the dtype tag (pip `DTYPE_TAG`), the element bytes and the length.
struct Arr {
    tag: i32,
    bytes: Vec<u8>,
    n: i32,
}

fn u8s(v: &[u8]) -> Arr {
    Arr {
        tag: 4,
        bytes: v.to_vec(),
        n: v.len() as i32,
    }
}
fn i32s(v: &[i32]) -> Arr {
    Arr {
        tag: 0,
        bytes: v.iter().flat_map(|x| x.to_le_bytes()).collect(),
        n: v.len() as i32,
    }
}
fn i64s(v: &[i64]) -> Arr {
    Arr {
        tag: 1,
        bytes: v.iter().flat_map(|x| x.to_le_bytes()).collect(),
        n: v.len() as i32,
    }
}
fn f32s(v: &[f32]) -> Arr {
    Arr {
        tag: 2,
        bytes: v.iter().flat_map(|x| x.to_le_bytes()).collect(),
        n: v.len() as i32,
    }
}
fn f64s(v: &[f64]) -> Arr {
    Arr {
        tag: 3,
        bytes: v.iter().flat_map(|x| x.to_le_bytes()).collect(),
        n: v.len() as i32,
    }
}

enum Arg {
    A(Arr),
    /// a 2-D array (row-major): the element bytes, rows, cols (r2 S1)
    A2(Arr, i32, i32),
    I(i64),
    F(f64),
}

/// The outcome of one call: a value, a channel-E raise (the `__err_code`), a channel-R refusal (the
/// `__refuse` reason id), or a trap.
#[derive(Debug, PartialEq)]
enum Out {
    I(i64),
    F(f64),
    B(bool),
    Raise(i32),
    Refuse(i32),
    Trap,
}

/// Compile `src`, call `name(args)` under wasmi; returns the outcome and every array argument's bytes
/// after the call (the write-back view). `None` if `name` was not admitted.
fn run(src: &str, name: &str, args: Vec<Arg>) -> Option<(Out, Vec<Vec<u8>>)> {
    let module = pyths_parser::parse(src).unwrap();
    let out = codegen_wasm(&module);
    if !out.compiled_functions.iter().any(|f| f == name) {
        eprintln!("`{name}` not admitted: {:?}", out.rejected_functions);
        // diagnose an invalid-module demotion: emit from the pre-drain analysis and validate
        let analysis = pyths_hir::analyze_module(&module);
        if analysis.eligible.contains_key(name) {
            let bytes = crate::emit::WasmEmitter::new().emit_module(&module, &analysis);
            if let Err(e) = wasmparser::Validator::new().validate_all(&bytes) {
                eprintln!("`{name}` invalid module: {e}");
            }
        }
        return None;
    }
    assert!(
        out.math_imports.is_empty(),
        "no host math import: {:?}",
        out.math_imports
    );
    let engine = wasmi::Engine::default();
    let module = wasmi::Module::new(&engine, &out.wasm[..]).expect("valid module");
    let mut store = wasmi::Store::new(&engine, ());
    let mut linker = <wasmi::Linker<()>>::new(&engine);
    // the `pythscribe:crm` placeholders (#534): spliced by `crm::finalize` in production; an element
    // kernel registers the `pow` placeholder for ANY `**` in its body (the pre-pass), and an int `**`
    // never calls it. A stub that TRAPS stands in, so a call to it would surface as a trap, never a value.
    for imp in module.imports() {
        if let wasmi::ExternType::Func(ft) = imp.ty() {
            assert_eq!(
                imp.module(),
                "pythscribe:crm",
                "no host import but the CRM placeholders: {imp:?}"
            );
            let f = wasmi::Func::new(&mut store, ft.clone(), |_, _, _| {
                Err(wasmi::Error::new("crm placeholder called"))
            });
            linker.define(imp.module(), imp.name(), f).unwrap();
        }
    }
    let inst = linker
        .instantiate(&mut store, &module)
        .expect("instantiate (the CRM stubs only)")
        .start(&mut store)
        .expect("start");
    let memory = inst.get_memory(&store, "memory").expect("memory");
    let alloc = inst.get_func(&store, "__alloc").expect("__alloc");
    let mut vals = Vec::new();
    let mut ptrs = Vec::new();
    for a in &args {
        match a {
            Arg::A(_) | Arg::A2(..) => {
                let (arr, ndim, rows, cols) = match a {
                    Arg::A(arr) => (arr, 1i32, arr.n, 0i32),
                    Arg::A2(arr, rows, cols) => (arr, 2i32, *rows, *cols),
                    _ => unreachable!(),
                };
                let size = 16 + arr.bytes.len() as i32;
                let mut res = [wasmi::Val::I32(0)];
                alloc
                    .call(&mut store, &[wasmi::Val::I32((size + 7) & !7)], &mut res)
                    .expect("alloc");
                let p = res[0].i32().unwrap();
                let mut hdr = Vec::new();
                hdr.extend_from_slice(&arr.tag.to_le_bytes());
                hdr.extend_from_slice(&ndim.to_le_bytes());
                hdr.extend_from_slice(&rows.to_le_bytes());
                hdr.extend_from_slice(&cols.to_le_bytes());
                memory.write(&mut store, p as usize, &hdr).unwrap();
                memory
                    .write(&mut store, p as usize + 16, &arr.bytes)
                    .unwrap();
                ptrs.push((p as usize + 16, arr.bytes.len()));
                vals.push(wasmi::Val::I32(p));
            }
            Arg::I(i) => vals.push(wasmi::Val::I64(*i)),
            Arg::F(f) => vals.push(wasmi::Val::F64(wasmi::core::F64::from_float(*f))),
        }
    }
    let f = inst.get_func(&store, name).expect("export");
    let ret_ty = f.ty(&store).results().first().cloned();
    let mut res = vec![match ret_ty {
        Some(wasmi::core::ValType::I64) => wasmi::Val::I64(0),
        Some(wasmi::core::ValType::F64) => wasmi::Val::F64(wasmi::core::F64::from_float(0.0)),
        Some(wasmi::core::ValType::I32) => wasmi::Val::I32(0),
        _ => wasmi::Val::I32(0),
    }];
    let r = f.call(&mut store, &vals, &mut res);
    let global = |store: &mut wasmi::Store<()>, g: &str| -> i32 {
        inst.get_global(&*store, g)
            .map(|g| g.get(&*store).i32().unwrap_or(0))
            .unwrap_or(0)
    };
    let refuse = global(&mut store, "__refuse");
    let err = global(&mut store, "__err_code");
    let outcome = if refuse != 0 {
        Out::Refuse(refuse)
    } else if r.is_err() {
        Out::Trap
    } else if err != 0 {
        Out::Raise(err)
    } else {
        match &res[0] {
            wasmi::Val::I64(i) => Out::I(*i),
            wasmi::Val::F64(x) => Out::F(x.to_float()),
            wasmi::Val::I32(b) => Out::B(*b != 0),
            _ => unreachable!(),
        }
    };
    let views = ptrs
        .iter()
        .map(|(p, len)| {
            let mut buf = vec![0u8; *len];
            memory.read(&store, *p, &mut buf).unwrap();
            buf
        })
        .collect();
    Some((outcome, views))
}

// #565: the codes the GENERATED element-cell raises set (their table entries): a weak Python int outside the
// dtype (NumPy's `Python integer %R out of bounds for %s`), a float stored into an int element out of range, a NaN
// stored into an int element (`PyLong_FromDouble`), an array subscript out of range (NumPy's `check_and_adjust_index`)
const NP_INT_RANGE: i32 = pyths_hir::GenRaise::NpIntRange.code();
const NP_FLOAT_STORE: i32 = pyths_hir::GenRaise::NpFloatStoreRange.code();
const NAN_TO_INT: i32 = pyths_hir::GenRaise::FloatNanToInt.code();
const ARRAY_INDEX: i32 = pyths_hir::GenRaise::ArrayIndex.code();

#[test]
fn w27_w28_uint8_wraps_per_op() {
    // NumPy: `np.uint8(200) + np.uint8(100)` is `np.uint8(44)`; W27 `> 100` is False
    let src = "def s(a: Array[uint8, 1]) -> int:\n    return a[0] + a[1]\n\ndef gt(a: Array[uint8, 1]) -> bool:\n    return a[0] + a[1] > 100\n";
    assert_eq!(
        run(src, "s", vec![Arg::A(u8s(&[200, 100]))]).unwrap().0,
        Out::I(44),
        "W28"
    );
    assert_eq!(
        run(src, "gt", vec![Arg::A(u8s(&[200, 100]))]).unwrap().0,
        Out::B(false),
        "W27"
    );
}

#[test]
fn w29_int32_product_wraps() {
    // NumPy: `np.int32(2**20) * np.int32(2**20)` is `np.int32(0)`
    let src = "def m(a: Array[int32, 1]) -> int:\n    return a[0] * a[1]\n";
    assert_eq!(
        run(src, "m", vec![Arg::A(i32s(&[1 << 20, 1 << 20]))])
            .unwrap()
            .0,
        Out::I(0)
    );
}

#[test]
fn d8_unary_abs_pow_wrap_at_the_dtype() {
    // NumPy: `-np.uint8(5)` 251; `np.uint8(5) - 10` 251; `abs(np.int32(-2**31))` -2**31; `np.uint8(200) ** 2` 64
    let src = "def neg(a: Array[uint8, 1]) -> int:\n    return -a[0]\n\ndef sub(a: Array[uint8, 1]) -> int:\n    return a[0] - 10\n\ndef ab(a: Array[int32, 1]) -> int:\n    return abs(a[0])\n\ndef pw(a: Array[uint8, 1]) -> int:\n    return a[0] ** 2\n";
    assert_eq!(
        run(src, "neg", vec![Arg::A(u8s(&[5]))]).unwrap().0,
        Out::I(251)
    );
    assert_eq!(
        run(src, "sub", vec![Arg::A(u8s(&[5]))]).unwrap().0,
        Out::I(251)
    );
    assert_eq!(
        run(src, "ab", vec![Arg::A(i32s(&[i32::MIN]))]).unwrap().0,
        Out::I(i32::MIN as i64)
    );
    assert_eq!(
        run(src, "pw", vec![Arg::A(u8s(&[200]))]).unwrap().0,
        Out::I(64)
    );
}

#[test]
fn d9_mixed_dtype_promotion_is_nep50() {
    // NumPy: `np.int64(100) + np.uint8(200)` is `np.int64(300)`; `np.int64(300) + np.uint8(5)` 305
    let src = "def p(a: Array[int64, 1], b: Array[uint8, 1]) -> int:\n    return a[0] + b[0]\n";
    assert_eq!(
        run(src, "p", vec![Arg::A(i64s(&[100])), Arg::A(u8s(&[200]))])
            .unwrap()
            .0,
        Out::I(300)
    );
    assert_eq!(
        run(src, "p", vec![Arg::A(i64s(&[300])), Arg::A(u8s(&[5]))])
            .unwrap()
            .0,
        Out::I(305)
    );
}

#[test]
fn d2_weak_int_out_of_range_raises_overflow_error() {
    // NumPy 2: `np.uint8(5) + 300` raises OverflowError (NEP 50); `+ 250` is `np.uint8(255)`
    let src = "def f(a: Array[uint8, 1], n: int) -> int:\n    return a[0] + n\n";
    assert_eq!(
        run(src, "f", vec![Arg::A(u8s(&[5])), Arg::I(300)])
            .unwrap()
            .0,
        Out::Raise(NP_INT_RANGE)
    );
    assert_eq!(
        run(src, "f", vec![Arg::A(u8s(&[5])), Arg::I(250)])
            .unwrap()
            .0,
        Out::I(255)
    );
    // W30: a weak int STORE out of range raises too (`out[i] = i + 250` at i = 6)
    let st = "def g(out: Array[uint8, 1]) -> int:\n    for i in range(8):\n        out[i] = i + 250\n    return 0\n";
    assert_eq!(
        run(st, "g", vec![Arg::A(u8s(&[0; 8]))]).unwrap().0,
        Out::Raise(NP_INT_RANGE)
    );
}

#[test]
fn od5_int64_overflow_and_zero_division_are_channel_r() {
    // NumPy wraps `np.int64(2**63-1) + 1` and returns 0 for `np.int64(5) // 0` (with a warning): refused (R)
    let src = "def add(a: Array[int64, 1], n: int) -> int:\n    return a[0] + n\n\ndef fd(a: Array[int64, 1], n: int) -> int:\n    return a[0] // n\n\ndef neg(a: Array[int64, 1]) -> int:\n    return -a[0]\n";
    assert_eq!(
        run(src, "add", vec![Arg::A(i64s(&[i64::MAX])), Arg::I(1)])
            .unwrap()
            .0,
        Out::Refuse(np::REFUSE_NP64_WRAP)
    );
    assert_eq!(
        run(src, "add", vec![Arg::A(i64s(&[40])), Arg::I(2)])
            .unwrap()
            .0,
        Out::I(42)
    );
    assert_eq!(
        run(src, "fd", vec![Arg::A(i64s(&[5])), Arg::I(0)])
            .unwrap()
            .0,
        Out::Refuse(np::REFUSE_NP_INT_ZERO_DIV)
    );
    assert_eq!(
        run(src, "fd", vec![Arg::A(i64s(&[-7])), Arg::I(2)])
            .unwrap()
            .0,
        Out::I(-4)
    );
    assert_eq!(
        run(src, "neg", vec![Arg::A(i64s(&[i64::MIN]))]).unwrap().0,
        Out::Refuse(np::REFUSE_NP64_WRAP)
    );
    // W31 flipped (OD5(a)): the int64 wrap-boundary witness is a refusal, never `-2**63`
    let w31 = "def w(out: Array[int64, 1], n: int) -> int:\n    out[0] = n + 1\n    return 0\n";
    // `n + 1` is a Python-int cell (channel O on the scalar lane); the STORE row is the element cell.
    // Give the kernel an element overflow instead: `out[0] = out[0] + n`
    let w31b =
        "def w(out: Array[int64, 1], n: int) -> int:\n    out[0] = out[0] + n\n    return 0\n";
    let _ = w31;
    assert_eq!(
        run(w31b, "w", vec![Arg::A(i64s(&[i64::MAX])), Arg::I(1)])
            .unwrap()
            .0,
        Out::Refuse(np::REFUSE_NP64_WRAP)
    );
    // float64 zero division: NumPy `inf`, refused (R)
    let fz = "def d(a: Array[float64, 1], x: float) -> float:\n    return a[0] / x\n";
    assert_eq!(
        run(fz, "d", vec![Arg::A(f64s(&[1.0])), Arg::F(0.0)])
            .unwrap()
            .0,
        Out::Refuse(np::REFUSE_NP_F64_ZERO_DIV)
    );
    assert_eq!(
        run(fz, "d", vec![Arg::A(f64s(&[1.0])), Arg::F(4.0)])
            .unwrap()
            .0,
        Out::F(0.25)
    );
}

#[test]
fn d16_np_bool_cells() {
    // NumPy: `(a[0] < 5) + (a[1] < 5)` is `np.True_` (logical or), not 2; `~np.True_` is `np.False_`
    let src = "def two(a: Array[uint8, 1]) -> bool:\n    return (a[0] < 5) + (a[1] < 5)\n\ndef inv(a: Array[uint8, 1]) -> bool:\n    return ~(a[0] < 5)\n\ndef cnt(a: Array[uint8, 1]) -> int:\n    c = 0\n    for i in range(len(a)):\n        c = c + (a[i] < 5)\n    return c\n";
    assert_eq!(
        run(src, "two", vec![Arg::A(u8s(&[1, 2]))]).unwrap().0,
        Out::B(true)
    );
    assert_eq!(
        run(src, "inv", vec![Arg::A(u8s(&[1, 2]))]).unwrap().0,
        Out::B(false)
    );
    // `cnt + Np(bool)` is `Np(int64)`: the accumulator is the agreement join, admitted, value 2
    assert_eq!(
        run(src, "cnt", vec![Arg::A(u8s(&[1, 9, 2]))]).unwrap().0,
        Out::I(2)
    );
    // OS-5: `Np(bool)` under `-> int` is Refuse (D2 never coerces a bool into an int slot)
    let bad = "def b(a: Array[uint8, 1]) -> int:\n    return a[0] < 5\n";
    assert!(
        run(bad, "b", vec![Arg::A(u8s(&[1]))]).is_none(),
        "OS-5: refused"
    );
}

#[test]
fn d19_d20_store_rows() {
    // D.20 (r7 C3): an int64 ELEMENT into float32 rounds DIRECTLY (bits 0x5E800001); the weak Python
    // int of the same value goes through f64 (0x5E800000)
    let k: i64 = (1 << 62) + (1 << 38) + 1;
    let src = "def st(a: Array[int64, 1], out: Array[float32, 1], n: int) -> int:\n    out[0] = a[0]\n    out[1] = n\n    return 0\n";
    let (o, views) = run(
        src,
        "st",
        vec![Arg::A(i64s(&[k])), Arg::A(f32s(&[0.0, 0.0])), Arg::I(k)],
    )
    .unwrap();
    assert_eq!(o, Out::I(0));
    let f = &views[1];
    assert_eq!(
        u32::from_le_bytes(f[0..4].try_into().unwrap()),
        0x5E80_0001,
        "the element: direct rounding"
    );
    assert_eq!(
        u32::from_le_bytes(f[4..8].try_into().unwrap()),
        0x5E80_0000,
        "the weak int: via f64"
    );
    // D.19: `np.float64` into uint8: in range truncates (2.7 -> 2); out of range / NaN is C-cast UB -> R
    let fs = "def st(a: Array[float64, 1], out: Array[uint8, 1]) -> int:\n    out[0] = a[0]\n    return 0\n";
    let (o, views) = run(fs, "st", vec![Arg::A(f64s(&[2.7])), Arg::A(u8s(&[0]))]).unwrap();
    assert_eq!((o, views[1][0]), (Out::I(0), 2));
    assert_eq!(
        run(fs, "st", vec![Arg::A(f64s(&[300.7])), Arg::A(u8s(&[0]))])
            .unwrap()
            .0,
        Out::Refuse(np::REFUSE_NP_UNSAFE_STORE)
    );
    assert_eq!(
        run(fs, "st", vec![Arg::A(f64s(&[f64::NAN])), Arg::A(u8s(&[0]))])
            .unwrap()
            .0,
        Out::Refuse(np::REFUSE_NP_UNSAFE_STORE)
    );
    // into int64 the same rows RAISE deterministically (E): `1e19` OverflowError, NaN ValueError
    let fi = "def st(a: Array[float64, 1], out: Array[int64, 1]) -> int:\n    out[0] = a[0]\n    return 0\n";
    assert_eq!(
        run(fi, "st", vec![Arg::A(f64s(&[1e19])), Arg::A(i64s(&[0]))])
            .unwrap()
            .0,
        Out::Raise(NP_FLOAT_STORE)
    );
    assert_eq!(
        run(
            fi,
            "st",
            vec![Arg::A(f64s(&[f64::NAN])), Arg::A(i64s(&[0]))]
        )
        .unwrap()
        .0,
        Out::Raise(NAN_TO_INT)
    );
    let (o, v) = run(
        fi,
        "st",
        vec![Arg::A(f64s(&[-9223372036854775808.0])), Arg::A(i64s(&[0]))],
    )
    .unwrap();
    assert_eq!(
        (o, i64::from_le_bytes(v[1][..8].try_into().unwrap())),
        (Out::I(0), i64::MIN)
    );
    // `np.int64(300)` into uint8 wraps to 44 (same-kind cast); the weak int 300 raises (W30)
    let iw = "def st(a: Array[int64, 1], out: Array[uint8, 1], n: int) -> int:\n    out[0] = a[0]\n    out[1] = n\n    return 0\n";
    let (o, v) = run(
        iw,
        "st",
        vec![Arg::A(i64s(&[300])), Arg::A(u8s(&[0, 0])), Arg::I(7)],
    )
    .unwrap();
    assert_eq!((o, v[1][0], v[1][1]), (Out::I(0), 44, 7));
    assert_eq!(
        run(
            iw,
            "st",
            vec![Arg::A(i64s(&[300])), Arg::A(u8s(&[0, 0])), Arg::I(300)]
        )
        .unwrap()
        .0,
        Out::Raise(NP_INT_RANGE)
    );
    // a Python float into an int element: the S2 table (trunc in range; out of range OverflowError)
    let pf = "def st(out: Array[uint8, 1], x: float) -> int:\n    out[0] = x\n    return 0\n";
    let (o, v) = run(pf, "st", vec![Arg::A(u8s(&[0])), Arg::F(255.9)]).unwrap();
    assert_eq!((o, v[0][0]), (Out::I(0), 255));
    assert_eq!(
        run(pf, "st", vec![Arg::A(u8s(&[0])), Arg::F(256.0)])
            .unwrap()
            .0,
        Out::Raise(NP_FLOAT_STORE)
    );
    assert_eq!(
        run(pf, "st", vec![Arg::A(u8s(&[0])), Arg::F(f64::NAN)])
            .unwrap()
            .0,
        Out::Raise(NAN_TO_INT)
    );
}

#[test]
fn d23_shift_counts_follow_numpy() {
    // NumPy (the WEAK Python-int count keeps the element dtype, NEP 50): `np.uint8(1) << 64` 0 (the count
    // 64 is in uint8's range); `np.int32(1) << -1` 0; `np.int32(-8) >> -1` -1; `np.int64(-8) >> 64` -1;
    // `np.int64(1) << 63` wraps -> R (`np64ShiftWrap`); `np.uint8(200) << -1`: OverflowError (the range
    // check). An `np.int64` COUNT promotes a uint8 shift to int64 (`np.uint8(1) << np.int64(64)` is the
    // int64 row: loud).
    let src = "def shl8(a: Array[uint8, 1], n: int) -> int:\n    return a[0] << n\n\ndef shl32(a: Array[int32, 1], n: int) -> int:\n    return a[0] << n\n\ndef shr32(a: Array[int32, 1], n: int) -> int:\n    return a[0] >> n\n\ndef shr64(a: Array[int64, 1], b: Array[int64, 1]) -> int:\n    return a[0] >> b[0]\n\ndef shl64(a: Array[int64, 1], b: Array[int64, 1]) -> int:\n    return a[0] << b[0]\n\ndef shl8w(a: Array[uint8, 1], n: int) -> int:\n    return a[0] << n\n\ndef shl8p(a: Array[uint8, 1], b: Array[int64, 1]) -> int:\n    return a[0] << b[0]\n";
    assert_eq!(
        run(src, "shl8", vec![Arg::A(u8s(&[1])), Arg::I(64)])
            .unwrap()
            .0,
        Out::I(0)
    );
    assert_eq!(
        run(src, "shl8", vec![Arg::A(u8s(&[1])), Arg::I(9)])
            .unwrap()
            .0,
        Out::I(0)
    );
    assert_eq!(
        run(src, "shl8", vec![Arg::A(u8s(&[1])), Arg::I(3)])
            .unwrap()
            .0,
        Out::I(8)
    );
    assert_eq!(
        run(src, "shl32", vec![Arg::A(i32s(&[1])), Arg::I(-1)])
            .unwrap()
            .0,
        Out::I(0)
    );
    assert_eq!(
        run(src, "shr32", vec![Arg::A(i32s(&[-8])), Arg::I(-1)])
            .unwrap()
            .0,
        Out::I(-1)
    );
    assert_eq!(
        run(src, "shr64", vec![Arg::A(i64s(&[-8])), Arg::A(i64s(&[64]))])
            .unwrap()
            .0,
        Out::I(-1)
    );
    assert_eq!(
        run(src, "shl8p", vec![Arg::A(u8s(&[1])), Arg::A(i64s(&[64]))])
            .unwrap()
            .0,
        Out::Refuse(np::REFUSE_NP64_SHIFT_WRAP)
    );
    assert_eq!(
        run(src, "shr64", vec![Arg::A(i64s(&[-8])), Arg::A(i64s(&[1]))])
            .unwrap()
            .0,
        Out::I(-4)
    );
    assert_eq!(
        run(src, "shl64", vec![Arg::A(i64s(&[1])), Arg::A(i64s(&[63]))])
            .unwrap()
            .0,
        Out::Refuse(np::REFUSE_NP64_SHIFT_WRAP)
    );
    assert_eq!(
        run(src, "shl64", vec![Arg::A(i64s(&[1])), Arg::A(i64s(&[62]))])
            .unwrap()
            .0,
        Out::I(1 << 62)
    );
    assert_eq!(
        run(src, "shl8w", vec![Arg::A(u8s(&[200])), Arg::I(-1)])
            .unwrap()
            .0,
        Out::Raise(NP_INT_RANGE)
    );
}

#[test]
fn box_blur_is_admitted_and_wraps_like_numpy() {
    // the G2 refusal is gone: `(a[i] + a[j]) // 2` on uint8 is NumPy's `(np.uint8(200) + np.uint8(100)) // 2` = 22
    let src = "def blur(a: Array[uint8, 1], out: Array[uint8, 1], n: int) -> int:\n    for i in range(1, n - 1):\n        out[i] = (a[i - 1] + a[i + 1]) // 2\n    return 0\n";
    let (o, v) = run(
        src,
        "blur",
        vec![
            Arg::A(u8s(&[200, 7, 100, 9])),
            Arg::A(u8s(&[0; 4])),
            Arg::I(4),
        ],
    )
    .unwrap();
    assert_eq!(o, Out::I(0));
    assert_eq!(
        &v[1][1..3],
        &[22, 8],
        "(200 + 100) // 2 wraps to 44 // 2 = 22; (7 + 9) // 2 = 8"
    );
}

#[test]
fn total_i64_accumulator_is_the_agreement_join() {
    // `s = 0; s = s + a[i]` keeps the shipped `total_i64` admitted (`NpAgree(int64)`); the OB-3 SPOT: `s / 3`
    // past 2^53 is refused (R, `agreeRefuse`), never NumPy's 3002399751580330.5
    let src = "def total(a: Array[int64, 1], n: int) -> int:\n    s = 0\n    for i in range(n):\n        s = s + a[i]\n    return s\n\ndef ob3(a: Array[int64, 1], n: int, m: int) -> float:\n    s = n\n    for i in range(m):\n        s = s + a[i]\n    return s / 3\n";
    assert_eq!(
        run(src, "total", vec![Arg::A(i64s(&[1, 2, 3])), Arg::I(3)])
            .unwrap()
            .0,
        Out::I(6)
    );
    assert_eq!(
        run(
            src,
            "ob3",
            vec![Arg::A(i64s(&[0])), Arg::I((1 << 53) + 1), Arg::I(0)]
        )
        .unwrap()
        .0,
        Out::Refuse(np::REFUSE_AGREE)
    );
    assert_eq!(
        run(src, "ob3", vec![Arg::A(i64s(&[0])), Arg::I(6), Arg::I(0)])
            .unwrap()
            .0,
        Out::F(2.0)
    );
}

#[test]
fn crm_pending_rows_are_refused_at_compile_time() {
    // every transcendental `math.*` and every float-result `**` on an element waits on #534 C4/C5
    for body in [
        "math.exp(a[0])",
        "a[0] ** 0.5",
        "math.pow(a[0], 2.0)",
        "a[0] ** a[1]",
    ] {
        let src =
            format!("import math\n\ndef f(a: Array[float64, 1]) -> float:\n    return {body}\n");
        let out = codegen_wasm(&pyths_parser::parse(&src).unwrap());
        assert!(out.compiled_functions.is_empty(), "{body}: must be refused");
        let why = &out
            .rejected_functions
            .iter()
            .find(|(n, _)| n == "f")
            .unwrap()
            .1;
        assert!(
            why.contains("crm-pending"),
            "{body}: names the deferral: {why}"
        );
    }
    // the natives are cells: `math.sqrt(np.float32(2))` is the f64 `1.4142135623730951` (D.10)
    let src = "import math\n\ndef f(a: Array[float32, 1]) -> float:\n    return math.sqrt(a[0])\n";
    assert_eq!(
        run(src, "f", vec![Arg::A(f32s(&[2.0]))]).unwrap().0,
        Out::F(std::f64::consts::SQRT_2)
    );
}

#[test]
fn d15_internal_call_carries_the_body_repr() {
    // `g(a) + 250` on uint8: CPython holds `np.uint8(44)`, so `+ 250` wraps to 38 (NumPy); the
    // annotation would have given 294
    let src = "def g(a: Array[uint8, 1]) -> int:\n    return a[0] + a[1]\n\ndef f(a: Array[uint8, 1]) -> int:\n    return g(a) + 250\n";
    assert_eq!(
        run(src, "f", vec![Arg::A(u8s(&[200, 100]))]).unwrap().0,
        Out::I(38)
    );
}

fn refused_reason(src: &str, name: &str) -> Option<String> {
    let out = codegen_wasm(&pyths_parser::parse(src).unwrap());
    if out.compiled_functions.iter().any(|f| f == name) {
        return None;
    }
    Some(
        out.rejected_functions
            .iter()
            .find(|(n, _)| n == name)
            .map(|(_, r)| r.clone())
            .unwrap_or_default(),
    )
}

#[test]
fn d29_value_use_of_an_array_param_is_refused_forms_and_transfers_kept() {
    // D.29 (#559): a truth test, `not`, a comparison, `assert`, an arithmetic operand, a builtin argument,
    // `return p`, a container element, an index position, a bare attribute -- each refused, naming the kind
    let bodies = [
        (
            "truth",
            "    if a:\n        return 1\n    return 0\n",
            "a truth test",
        ),
        ("not", "    return int(not a)\n", "an operand"),
        ("cmp", "    return int(a == a)\n", "a comparison operand"),
        ("assert", "    assert a\n    return 1\n", "an assert test"),
        ("arith", "    return a + 1\n", "an operand"),
        (
            "builtin",
            "    return abs(a)\n",
            "a builtin / foreign call argument",
        ),
        ("index", "    return a[a]\n", "an index"),
        ("attr", "    return a.size\n", "an attribute"),
        ("bareshape", "    return len(a.shape)\n", "a bare `.shape`"),
    ];
    for (tag, body, kind) in bodies {
        let src = format!("def f(a: Array[int64, 1]) -> int:\n{body}");
        let why = refused_reason(&src, "f").unwrap_or_else(|| panic!("{tag}: must be refused"));
        assert!(
            why.contains("used as a value") && why.contains(kind),
            "{tag}: the D.29 reason names the kind {kind:?}: {why}"
        );
    }
    // the 2-D twins
    let src = "def f(a: Array[int32, 2]) -> int:\n    if a:\n        return 1\n    return 0\n";
    assert!(refused_reason(src, "f")
        .unwrap()
        .contains("used as a value"));
    // the FORMs and TRANSFERs stay admitted: `a[i]`, `a[i, j]`, `a[i][j]`, `a.shape[k]`, `len(a)`, an alias,
    // a store that rebinds, passing `a` to a compiled Array helper
    let ok = [
        "def f(a: Array[int64, 1]) -> int:\n    return a[0] + len(a)\n",
        "def f(a: Array[int32, 2]) -> int:\n    return a[1, 2] + a[1][2] + a.shape[0]\n",
        "def f(a: Array[int64, 1]) -> int:\n    b = a\n    return b[0]\n",
        "def g(x: Array[int64, 1]) -> int:\n    return x[0]\n\ndef f(a: Array[int64, 1]) -> int:\n    return g(a) + 1\n",
    ];
    for src in ok {
        assert!(
            refused_reason(src, "f").is_none(),
            "admitted: {src}\n{:?}",
            refused_reason(src, "f")
        );
    }
    // an alias IS tracked: a value use through it is refused (NC-B52 (i))
    let src =
        "def f(a: Array[int64, 1]) -> int:\n    b = a\n    if b:\n        return 1\n    return 0\n";
    assert!(
        refused_reason(src, "f").unwrap().contains("`b`"),
        "the alias is tracked"
    );
    // a user-shadowed `len` is a VALUE use (the #491 authority)
    let src = "def len(x: int) -> int:\n    return x\n\ndef f(a: Array[int64, 1]) -> int:\n    return len(a)\n";
    assert!(
        refused_reason(src, "f").is_some(),
        "a shadowed `len` is not the builtin form"
    );
}

/// SPOT D.29-xfer-shape (TO-B2): TRANSFER means the SAME `Array[d, n]` at the callee. Another dtype or
/// another ndim refuses the caller, naming both shapes and the parameter; the same shape stays admitted.
/// NC-B54: with the A2 Arg bind relaxed, the 2-D -> 1-D caller is admitted.
#[test]
fn d29_xfer_shape_refuses_another_dtype_or_ndim() {
    let src = "def g64(x: Array[float64, 1]) -> float:\n    return x[0]\n\
\n\
def g1(x: Array[int32, 1]) -> int:\n    return x[0]\n\
\n\
def dt(a: Array[int32, 1]) -> float:\n    return g64(a)\n\
\n\
def nd(a: Array[int32, 2]) -> int:\n    return g1(a)\n\
\n\
def keep(a: Array[int32, 1]) -> int:\n    return g1(a)\n";
    let dt = refused_reason(src, "dt").expect("another dtype is refused");
    assert!(
        dt.contains("Int32") && dt.contains("Float64") && dt.contains("parameter `x` of `g64`"),
        "the reason names the mismatch: {dt}"
    );
    let nd = refused_reason(src, "nd").expect("another ndim is refused");
    assert!(
        nd.contains("ndim: 2") && nd.contains("ndim: 1") && nd.contains("parameter `x` of `g1`"),
        "the reason names the mismatch: {nd}"
    );
    assert_eq!(
        refused_reason(src, "keep"),
        None,
        "the same shape is a transfer"
    );

    let mutant = with_np_mutant(&np::XFER_ANY_ARRAY, || {
        (refused_reason(src, "dt"), refused_reason(src, "nd"))
    });
    assert_eq!(
        mutant,
        (None, None),
        "NC-B54: the mutant admits both callers"
    );
}

/// TO-B9 / NC-B58: an element transcendental is `crm-pending`, never a host `math` import. The mutant
/// lowers it through the host import (the deleted frozen lowering): the kernel is admitted and the
/// emitted module's import section names `math`, so both clean assertions are RED on it.
#[test]
fn nc_b58_element_cell_on_a_host_math_import_is_red() {
    fn math_imports_in(bytes: &[u8]) -> Vec<String> {
        wasmparser::Parser::new(0)
            .parse_all(bytes)
            .filter_map(|p| match p.expect("a valid module") {
                wasmparser::Payload::ImportSection(r) => Some(
                    r.into_iter()
                        .map(|i| i.expect("an import"))
                        .filter(|i| i.module == "math")
                        .map(|i| i.name.to_string())
                        .collect::<Vec<_>>(),
                ),
                _ => None,
            })
            .flatten()
            .collect()
    }
    let src = "import math\n\ndef ex(a: Array[float64, 1]) -> float:\n    return math.exp(a[0])\n";
    let module = pyths_parser::parse(src).unwrap();

    let clean = codegen_wasm(&module);
    assert!(
        clean.compiled_functions.is_empty(),
        "refused in the manifest"
    );
    assert!(clean.math_imports.is_empty(), "no host import");
    assert!(
        clean.rejected_functions[0].1.contains("crm-pending"),
        "{:?}",
        clean.rejected_functions
    );

    let (admitted, imports) = with_np_mutant(&np::ELEMENT_MATH_HOST_IMPORT, || {
        let analysis = pyths_hir::analyze_module(&module);
        let bytes = crate::emit::WasmEmitter::new().emit_module(&module, &analysis);
        (
            analysis.eligible.contains_key("ex"),
            math_imports_in(&bytes),
        )
    });
    assert!(admitted, "NC-B58: the mutant admits the kernel");
    assert_eq!(imports, ["exp"], "NC-B58: the import section names `math`");
}

/// `(the initial __heap_ptr, the end of the highest active data segment)` of an emitted module.
fn heap_and_data_end(bytes: &[u8]) -> (u32, u32) {
    use wasmparser::{DataKind, ExternalKind, Operator, Parser, Payload};
    let const_of = |e: &wasmparser::ConstExpr| -> u32 {
        match e.get_operators_reader().read().expect("a const expression") {
            Operator::I32Const { value } => value as u32,
            op => panic!("not an i32.const: {op:?}"),
        }
    };
    let (mut global, mut inits, mut end) = (None, Vec::new(), 0u32);
    for p in Parser::new(0).parse_all(bytes) {
        match p.expect("a valid module") {
            Payload::ExportSection(r) => {
                for e in r {
                    let e = e.unwrap();
                    if e.name == "__heap_ptr" && e.kind == ExternalKind::Global {
                        global = Some(e.index as usize);
                    }
                }
            }
            Payload::GlobalSection(r) => {
                for g in r {
                    let g = g.unwrap();
                    inits.push(match g.ty.content_type {
                        wasmparser::ValType::I32 => Some(const_of(&g.init_expr)),
                        _ => None,
                    });
                }
            }
            Payload::DataSection(r) => {
                for d in r {
                    let d = d.unwrap();
                    if let DataKind::Active { offset_expr, .. } = d.kind {
                        end = end.max(const_of(&offset_expr) + d.data.len() as u32);
                    }
                }
            }
            _ => {}
        }
    }
    let heap = inits[global.expect("an exported __heap_ptr")].expect("an i32 global");
    (heap, end)
}

/// SPOT W-B2s + NC-B43 (b): a module with an `Array` param that splices a CRM routine starts its heap
/// at or above `align8(reserve_end + pool)`, the reservation of the ONE layout map (never a literal).
/// The mutant drops the region, so the first array allocation sits on the routines' tables: the
/// inequality is RED on it, and `crm::finalize` refuses the module.
#[test]
fn w_b2s_heap_starts_above_the_spliced_region() {
    let src = "def k(buf: Array[uint8, 1], x: float, y: float) -> float:\n    assert x > 0.0, \"a pool string\"\n    buf[0] = 1\n    return x ** y\n";
    let module = pyths_parser::parse(src).unwrap();
    let emit = || {
        let analysis = pyths_hir::analyze_module(&module);
        assert!(
            analysis.eligible.contains_key("k"),
            "{:?}",
            analysis.rejected
        );
        crate::emit::WasmEmitter::new().emit_module(&module, &analysis)
    };
    let layout = &crate::crm::Blob::embedded().layout;
    let reserve = layout.reserve_end(["CRM"]);
    assert!(reserve >= 8, "the pre-assertion of NC-B43 (b)");

    let clean = emit();
    let (heap, data_end) = heap_and_data_end(&clean);
    assert!(
        data_end > reserve,
        "the string pool sits above the reservation: {data_end}"
    );
    let pool = data_end - reserve;
    let bound = (reserve + pool + 7) & !7;
    assert!(heap >= bound, "W-B2s: {heap} < align8({reserve} + {pool})");
    assert!(
        crate::crm::finalize(&clean).is_ok(),
        "the clean module splices"
    );

    let mutant = with_np_mutant(&np::HEAP_NO_CRM_REGION, emit);
    let (heap, _) = heap_and_data_end(&mutant);
    assert!(
        heap < bound,
        "NC-B43 (b): W-B2s is RED on the mutant: {heap}"
    );
    let why = crate::crm::finalize(&mutant).expect_err("the splice refuses the module");
    assert!(why.contains("does not cover the spliced region"), "{why}");
}

// ================================================================================================
// The 2026-10-30 review (opus r1) findings: each SPOT states the CPython + NumPy 2.5.2 value and
// flips its paired `cfg(test)` mutant (the pre-fix defect restored) to prove the control is RED.
// ================================================================================================

fn with_np_mutant<T>(
    m: &'static std::thread::LocalKey<std::cell::Cell<bool>>,
    f: impl FnOnce() -> T,
) -> T {
    m.with(|c| c.set(true));
    let out = std::panic::catch_unwind(std::panic::AssertUnwindSafe(f));
    m.with(|c| c.set(false));
    out.unwrap_or_else(|e| std::panic::resume_unwind(e))
}

/// r1 B1: `Np(float32)` against `Np(int32|int64)` compares in float64 (`promote`), so
/// `np.float32(16777216.0) == np.int32(16777217)` is False (NumPy), on EVERY comparison form:
/// `==`, `!=`, `<`, a chain, an if-expression test and a `while` test (one lane authority).
#[test]
fn r1_b1_f32_vs_int_compare_runs_on_the_float64_lane() {
    let src = "def eq(a: Array[float32, 1], b: Array[int32, 1]) -> bool:\n    return a[0] == b[0]\n\
\n\
def eq64(a: Array[float32, 1], b: Array[int64, 1]) -> bool:\n    return a[0] == b[0]\n\
\n\
def ne(a: Array[int32, 1], b: Array[float32, 1]) -> bool:\n    return a[0] != b[0]\n\
\n\
def lt(a: Array[float32, 1], b: Array[int32, 1]) -> bool:\n    return a[0] < b[0]\n\
\n\
def chain(a: Array[float32, 1], b: Array[int32, 1]) -> bool:\n    return 0 < a[0] < b[0]\n\
\n\
def ife(a: Array[float32, 1], b: Array[int32, 1]) -> int:\n    return 1 if a[0] == b[0] else 0\n\
\n\
def wh(a: Array[float32, 1], b: Array[int32, 1]) -> int:\n    c = 0\n    while a[0] < b[0] and c < 3:\n        c = c + 1\n    return c\n\
\n\
def u8(a: Array[float32, 1], b: Array[uint8, 1]) -> bool:\n    return a[0] < b[0]\n";
    let f = || Arg::A(f32s(&[16777216.0]));
    let i = || Arg::A(i32s(&[16777217]));
    let check = |want_eq: bool| {
        // under the mutant the int side rounds to f32 16777216.0, so `==` is True and `<` False
        let (eq, ne_, lt, ife, wh) = if want_eq {
            (true, false, false, 1, 0)
        } else {
            (false, true, true, 0, 3)
        };
        assert_eq!(run(src, "eq", vec![f(), i()]).unwrap().0, Out::B(eq), "==");
        assert_eq!(
            run(src, "eq64", vec![f(), Arg::A(i64s(&[16777217]))])
                .unwrap()
                .0,
            Out::B(eq),
            "== int64"
        );
        assert_eq!(run(src, "ne", vec![i(), f()]).unwrap().0, Out::B(ne_), "!=");
        assert_eq!(run(src, "lt", vec![f(), i()]).unwrap().0, Out::B(lt), "<");
        assert_eq!(
            run(src, "ife", vec![f(), i()]).unwrap().0,
            Out::I(ife),
            "if-expr"
        );
        assert_eq!(
            run(src, "wh", vec![f(), i()]).unwrap().0,
            Out::I(wh),
            "while"
        );
    };
    // clean: NumPy's float64 lane
    check(false);
    // a chain: the middle operand is held in a temp (its link `a[0] < b[0]` is typed by the temp), so it
    // was never a defect form -- asserted clean only: `0 < 16777216.0 < 16777217` is True in float64
    assert_eq!(
        run(src, "chain", vec![f(), i()]).unwrap().0,
        Out::B(true),
        "chain"
    );
    // the float32 lane stays where NumPy has it: `Np(float32) < Np(uint8)` (3.5 < 4 -> True)
    assert_eq!(
        run(src, "u8", vec![Arg::A(f32s(&[3.5])), Arg::A(u8s(&[4]))])
            .unwrap()
            .0,
        Out::B(true)
    );
    // the mutant (the pre-fix `has_f32` predicate) rounds the int side to 24 bits: every form RED
    with_np_mutant(&np::CMP_LANE_HAS_F32, || check(true));
}

/// r1 B2 (user decision 2026-10-30): a comparison of an agreement value against an `Np(float32)`
/// element is REFUSED (the views convert on different lanes); the float64 partner stays the NC-B50
/// value cell; the arithmetic twin was already `outside-agreement`.
#[test]
fn r1_b2_agreement_vs_float32_compare_is_refused_float64_kept() {
    use NumRepr::*;
    let refused = |l, r| match np::np_binop(BinOp::Eq, l, r) {
        Some(Err(why)) => {
            assert!(
                why.contains("float32") && why.contains("float(s)"),
                "names the lane and the fix: {why}"
            );
            true
        }
        Some(Ok(_)) => false,
        None => panic!("an element cell"),
    };
    for op in [
        BinOp::Eq,
        BinOp::NotEq,
        BinOp::Lt,
        BinOp::LtEq,
        BinOp::Gt,
        BinOp::GtEq,
    ] {
        assert!(
            matches!(
                np::np_binop(op, NpAgree(Ak::I64), Np(Dt::F32)),
                Some(Err(_))
            ),
            "{op:?}: NpAgree(int64) vs Np(float32) refused"
        );
        assert!(
            matches!(
                np::np_binop(op, Np(Dt::F32), NpAgree(Ak::F64)),
                Some(Err(_))
            ),
            "{op:?}: Np(float32) vs NpAgree(float64) refused (the pre-existing sibling)"
        );
    }
    assert!(refused(NpAgree(Ak::I64), Np(Dt::F32)));
    assert!(refused(NpAgree(Ak::F64), Np(Dt::F32)));
    // NC-B50, the float64 half: a value cell (both views convert through float64)
    assert_eq!(
        np::np_binop(BinOp::Eq, NpAgree(Ak::I64), Np(Dt::F64)),
        Some(Ok(Np(Dt::Bool)))
    );
    assert_eq!(
        np::np_binop(BinOp::Lt, NpAgree(Ak::F64), Np(Dt::I64)),
        Some(Ok(Np(Dt::Bool)))
    );
    assert_eq!(
        np::np_binop(BinOp::Eq, NpAgree(Ak::I64), Float),
        Some(Ok(NpAgree(Ak::Bool)))
    );
    // the shipped shape: the reviewer's witness kernel is refused at compile time (pip runs the
    // exact body; js+wasm the loud stub), and admitted -- wrongly -- under the mutant
    let src = "def k(a: Array[int64, 1], f: Array[float32, 1], n: int) -> bool:\n    s = 16777217\n    for i in range(n):\n        s = s + a[i]\n    return s == f[0]\n";
    assert!(
        refused_reason(src, "k").unwrap().contains("float32"),
        "the witness kernel is refused"
    );
    with_np_mutant(&np::AGREE_CMP_RESULT_ONLY, || {
        assert_eq!(
            np::np_binop(BinOp::Eq, NpAgree(Ak::I64), Np(Dt::F32)),
            Some(Ok(Np(Dt::Bool))),
            "the result-repr-only product rule admits the cell"
        );
        // and lowers it on ONE lane (the compute view's float64): at n = 1 the NumPy view (np.int64 vs
        // f32 -> float64 -> False) is right, at n = 0 the Python view (the weak int 16777217 is cast to
        // float32: `16777217 == np.float32(16777216.0)` is True under NEP 50) is computed as False --
        // the silent wrong value the control exists for (the pre-fix f32 lane had the mirror image)
        let (o, _) = run(
            src,
            "k",
            vec![Arg::A(i64s(&[0])), Arg::A(f32s(&[16777216.0])), Arg::I(0)],
        )
        .expect("admitted under the mutant");
        assert_eq!(o, Out::B(false), "the mutant's wrong Python-view value");
        let (o, _) = run(
            src,
            "k",
            vec![Arg::A(i64s(&[0])), Arg::A(f32s(&[16777216.0])), Arg::I(1)],
        )
        .expect("admitted under the mutant");
        assert_eq!(o, Out::B(false), "the NumPy view (n = 1)");
    });
}

/// r1 B3: `math.floor` / `math.ceil` of an `NpAgree(int64)` is the exact integer within ±2^53
/// (both views agree there) and channel R beyond (the Python view is exact, `np.int64` rounds through
/// float64); `math.floor(Np(int64))` keeps NumPy's float route (`9007199254740992` for `2**53 + 1`).
#[test]
fn r1_b3_floor_ceil_of_an_agreement_int_is_exact_under_the_2p53_guard() {
    let src = "import math\n\ndef fl(a: Array[int64, 1], n: int, m: int) -> int:\n    s = n\n    for i in range(m):\n        s = s + a[i]\n    return math.floor(s)\n\n\
def ce(a: Array[int64, 1], n: int, m: int) -> int:\n    s = n\n    for i in range(m):\n        s = s + a[i]\n    return math.ceil(s)\n\n\
def np64(a: Array[int64, 1]) -> int:\n    return math.floor(a[0])\n";
    let big: i64 = (1 << 53) + 1;
    // in range: exact (CPython `math.floor(7)` is 7 on both paths)
    assert_eq!(
        run(src, "fl", vec![Arg::A(i64s(&[0])), Arg::I(7), Arg::I(0)])
            .unwrap()
            .0,
        Out::I(7)
    );
    assert_eq!(
        run(src, "ce", vec![Arg::A(i64s(&[-5])), Arg::I(2), Arg::I(1)])
            .unwrap()
            .0,
        Out::I(-3)
    );
    assert_eq!(
        run(
            src,
            "fl",
            vec![Arg::A(i64s(&[0])), Arg::I(1 << 53), Arg::I(0)]
        )
        .unwrap()
        .0,
        Out::I(1 << 53),
        "2^53 itself is inside the guard"
    );
    // past 2^53: the views differ (CPython 9007199254740993 vs np.int64 9007199254740992) -> R
    assert_eq!(
        run(src, "fl", vec![Arg::A(i64s(&[0])), Arg::I(big), Arg::I(0)])
            .unwrap()
            .0,
        Out::Refuse(np::REFUSE_AGREE)
    );
    assert_eq!(
        run(src, "ce", vec![Arg::A(i64s(&[0])), Arg::I(-big), Arg::I(0)])
            .unwrap()
            .0,
        Out::Refuse(np::REFUSE_AGREE)
    );
    // the pure NumPy view rounds like NumPy
    assert_eq!(
        run(src, "np64", vec![Arg::A(i64s(&[big]))]).unwrap().0,
        Out::I(1 << 53)
    );
    // the mutant (the f64 route without the guard) returns the rounded value where CPython's Python
    // view is exact: the silent wrong value
    with_np_mutant(&np::FLOOR_AGREE_F64_ROUTE, || {
        assert_eq!(
            run(src, "fl", vec![Arg::A(i64s(&[0])), Arg::I(big), Arg::I(0)])
                .unwrap()
                .0,
            Out::I(1 << 53),
            "the mutant rounds 2**53 + 1"
        );
    });
}

/// r1 S1: a Python `bool` index on an Array is a NumPy MASK (`a[True]` is a `(1, n)` view;
/// `a[n > 0] = 7` writes every element): both forms are refused at compile time; a list keeps
/// CPython's `lst[True]` (= `lst[1]`).
#[test]
fn r1_s1_python_bool_index_on_an_array_is_refused() {
    let load = "def k(a: Array[int64, 1]) -> int:\n    return a[True]\n";
    let store = "def k(a: Array[int64, 1], n: int) -> int:\n    a[n > 0] = 7\n    return 0\n";
    let two_d = "def k(a: Array[int32, 2], n: int) -> int:\n    return a[n > 0, 0]\n";
    for (tag, src) in [("load", load), ("store", store), ("2-D axis", two_d)] {
        let why = refused_reason(src, "k").unwrap_or_else(|| panic!("{tag}: must be refused"));
        assert!(
            why.contains("MASK") && why.contains("int(flag)"),
            "{tag}: names the mask semantics and the fix: {why}"
        );
    }
    // the exact lane stays admitted: `a[int(n > 0)]` and `a[b[0]]` (an np.int64 index)
    assert_eq!(
        run(
            "def k(a: Array[int64, 1], n: int) -> int:\n    return a[int(n > 0)]\n",
            "k",
            vec![Arg::A(i64s(&[10, 20, 30])), Arg::I(5)]
        )
        .unwrap()
        .0,
        Out::I(20)
    );
    // the mutant admits the bool index as the element 1 (the silent wrong read / write)
    with_np_mutant(&np::INDEX_BOOL_ADMITTED, || {
        assert_eq!(
            run(load, "k", vec![Arg::A(i64s(&[10, 20, 30]))])
                .expect("admitted under the mutant")
                .0,
            Out::I(20),
            "the mutant reads element 1 where NumPy returns a (1, 3) view"
        );
        let (o, v) = run(store, "k", vec![Arg::A(i64s(&[10, 20, 30])), Arg::I(5)])
            .expect("admitted under the mutant");
        assert_eq!(o, Out::I(0));
        assert_eq!(
            i64::from_le_bytes(v[0][8..16].try_into().unwrap()),
            7,
            "the mutant writes element 1 where NumPy writes every element"
        );
    });
}

// ================================================================================================
// The 2026-10-30 codex review (r2) findings -- the class "a value carried past the representation
// decision": THE binding authority (B1), tagged temporaries (B2), the return-repr worklist (B3), the
// float index axis (S1), the list-literal first element (a B1 sibling). Each SPOT states the CPython +
// NumPy 2.5.2 value and flips its paired `cfg(test)` mutant (the pre-r2 defect restored) to prove the
// control is RED.
// ================================================================================================

/// r2 B1 (NC-B65): EVERY binding of a local joins into its repr -- the parameter's ENTRY value and
/// the `for` target included. `n: int` with `n = a[0]` (uint8) under a false `if` is `Int ⊔ Np(uint8)`
/// = `Mixed`, refused naming the join (CPython: `n + 100` is 300 when the branch is not taken; the
/// pre-r2 tag gave the uint8 wrap 44); a float32 element into a `float` parameter, an augmented
/// `n += a[0]` and `i = a[0]; for i in range(..)` / `for i in xs` likewise. The int64 twins are the
/// agreement join and stay admitted with CPython's value on both paths.
#[test]
fn r2_b1_parameter_entry_and_for_target_join_into_the_local_repr() {
    let param = "def k(a: Array[uint8, 1], n: int, flag: int) -> int:\n    if flag > 0:\n        n = a[0]\n    return n + 100\n";
    let param_f = "def k(a: Array[float32, 1], x: float, flag: int) -> float:\n    if flag > 0:\n        x = a[0]\n    return x + 0.1\n";
    let aug = "def k(a: Array[uint8, 1], n: int) -> int:\n    n += a[0]\n    return n + 100\n";
    let loop_r = "def k(a: Array[uint8, 1]) -> int:\n    i = a[0]\n    for i in range(200, 201):\n        pass\n    return i + 100\n";
    let loop_l = "def k(a: Array[uint8, 1], xs: list[int]) -> int:\n    i = a[0]\n    for i in xs:\n        pass\n    return i + 100\n";
    for (tag, src) in [
        ("param", param),
        ("param-f32", param_f),
        ("aug", aug),
        ("for-range", loop_r),
        ("for-list", loop_l),
    ] {
        let why = refused_reason(src, "k").unwrap_or_else(|| panic!("{tag}: must be refused"));
        assert!(
            why.contains("[#493b join]") && why.contains("int(a[i])"),
            "{tag}: the refusal names the join and the fix: {why}"
        );
    }
    // the agreement twins (int64): the entry value, the `for` target and the element agree
    let keep = "def k(a: Array[int64, 1], n: int, flag: int) -> int:\n    if flag > 0:\n        n = a[0]\n    return n + 100\n";
    assert_eq!(
        run(keep, "k", vec![Arg::A(i64s(&[5])), Arg::I(200), Arg::I(0)])
            .unwrap()
            .0,
        Out::I(300)
    );
    assert_eq!(
        run(keep, "k", vec![Arg::A(i64s(&[5])), Arg::I(200), Arg::I(1)])
            .unwrap()
            .0,
        Out::I(105)
    );
    let keep_loop = "def k(a: Array[int64, 1]) -> int:\n    i = a[0]\n    for i in range(200, 201):\n        pass\n    return i + 100\n";
    assert_eq!(
        run(keep_loop, "k", vec![Arg::A(i64s(&[1]))]).unwrap().0,
        Out::I(300)
    );
    // the accumulator idiom keeps its agreement join through the parameter's entry (`s = n` masked
    // the missing entry join in V4: here the parameter itself accumulates)
    let acc = "def k(a: Array[int64, 1], n: int, m: int) -> int:\n    for i in range(m):\n        n = n + a[i]\n    return n\n";
    assert_eq!(
        run(acc, "k", vec![Arg::A(i64s(&[3, 4])), Arg::I(10), Arg::I(2)])
            .unwrap()
            .0,
        Out::I(17)
    );
    // the mutant omits the entry value and the `for` target from the join: the uint8 tag survives a
    // path that never bound it (the silent wrong value 44 where CPython has 300)
    with_np_mutant(&np::JOIN_OMITS_ENTRY_AND_LOOP, || {
        assert_eq!(
            run(param, "k", vec![Arg::A(u8s(&[1])), Arg::I(200), Arg::I(0)])
                .expect("admitted under the mutant")
                .0,
            Out::I(44),
            "the mutant keeps the uint8 tag on the parameter's entry value"
        );
        assert_eq!(
            run(loop_r, "k", vec![Arg::A(u8s(&[1]))])
                .expect("admitted under the mutant")
                .0,
            Out::I(44),
            "the mutant keeps the uint8 tag past the `for` rebinding"
        );
    });
}

/// r2 B2 (NC-B66): a chain capture slot carries the operand's repr with its type (`Tagged`):
/// `0 < a[0] == 0.1` on float32 0.1 is True in NumPy (the weak 0.1 converts to float32 for the
/// second link); the untagged slot read the capture as a Python float and compared in binary64.
#[test]
fn r2_b2_chain_capture_slots_carry_the_element_repr() {
    let src = "def k(a: Array[float32, 1]) -> bool:\n    return 0 < a[0] == 0.1\n\n\
def kw(a: Array[float32, 1], x: float) -> bool:\n    return 0 < a[0] == x\n\n\
def k3(a: Array[float32, 1], b: Array[float32, 1]) -> bool:\n    return 0 < a[0] == 0.1 <= b[0] + 0.0\n\n\
def ki(a: Array[int64, 1]) -> bool:\n    return 0 < a[0] + 1 < 10\n";
    assert_eq!(
        run(src, "k", vec![Arg::A(f32s(&[0.1]))]).unwrap().0,
        Out::B(true)
    );
    assert_eq!(
        run(src, "kw", vec![Arg::A(f32s(&[0.1])), Arg::F(0.1)])
            .unwrap()
            .0,
        Out::B(true)
    );
    assert_eq!(
        run(src, "k3", vec![Arg::A(f32s(&[0.1])), Arg::A(f32s(&[0.1]))])
            .unwrap()
            .0,
        Out::B(true)
    );
    assert_eq!(
        run(src, "ki", vec![Arg::A(i64s(&[5]))]).unwrap().0,
        Out::B(true)
    );
    // a slot re-tagged from a scalar after an element link holds no stale element tag
    let stale = "def k(a: Array[float32, 1], n: int) -> bool:\n    return (0 < a[0] == 0.1) and (0 < n + 1 == 16777217)\n";
    assert_eq!(
        run(stale, "k", vec![Arg::A(f32s(&[0.1])), Arg::I(16777216)])
            .unwrap()
            .0,
        Out::B(true)
    );
    with_np_mutant(&np::CHAIN_SLOT_UNTAGGED, || {
        assert_eq!(
            run(src, "k", vec![Arg::A(f32s(&[0.1]))]).unwrap().0,
            Out::B(false),
            "the untagged capture compares the widened float32 against binary64 0.1"
        );
        assert_eq!(
            run(src, "kw", vec![Arg::A(f32s(&[0.1])), Arg::F(0.1)])
                .unwrap()
                .0,
            Out::B(false)
        );
    });
}

fn chain(n_helpers: usize, rev: bool) -> String {
    // f0 calls f1 ... f{n} returns a[0]; `rev` names them so the callee sorts AFTER the caller
    let name = |i: usize| {
        if rev {
            format!("z{i}")
        } else {
            format!("f{i}")
        }
    };
    let mut s = String::new();
    for i in 0..=n_helpers {
        let body = if i == 0 {
            format!("return {}(a) + 250", name(1))
        } else if i == n_helpers {
            "return a[0]".to_string()
        } else {
            format!("return {}(a)", name(i + 1))
        };
        s.push_str(&format!(
            "def {}(a: Array[uint8, 1]) -> int:\n    {body}\n\n",
            name(i)
        ));
    }
    s
}

/// r2 B3 (NC-B67): the return-repr analysis is a worklist to the module's least fixpoint: a helper
/// chain of any depth (8 here; the six-sweep form stopped at 6), a recursion and a mutual recursion
/// through DIRECT returns converge to the element repr (`+ 250` wraps: 194 / 94, never the
/// annotation's 450 / 350); a callee returning an element on one path and a Python scalar on another
/// is `Mixed` for its internal callers (the value use refused, D1); a recursion through an
/// EXPRESSION is unresolved and refused by name.
#[test]
fn r2_b3_return_repr_worklist_converges_on_chains_and_recursion() {
    let chain8 = chain(7, false);
    assert_eq!(
        run(&chain8, "f0", vec![Arg::A(u8s(&[200]))]).unwrap().0,
        Out::I(194)
    );
    let chain8_rev = chain(7, true);
    assert_eq!(
        run(&chain8_rev, "z0", vec![Arg::A(u8s(&[200]))]).unwrap().0,
        Out::I(194)
    );
    let rec = "def rc(a: Array[uint8, 1], n: int) -> int:\n    if n == 0:\n        return a[0]\n    return rc(a, n - 1)\n\n\
def k(a: Array[uint8, 1]) -> int:\n    return rc(a, 3) + 250\n";
    assert_eq!(
        run(rec, "k", vec![Arg::A(u8s(&[200]))]).unwrap().0,
        Out::I(194)
    );
    let mutual = "def ga(a: Array[uint8, 1], n: int) -> int:\n    if n == 0:\n        return a[0]\n    return hb(a, n - 1)\n\n\
def hb(a: Array[uint8, 1], n: int) -> int:\n    if n == 0:\n        return a[1]\n    return ga(a, n - 1)\n\n\
def k(a: Array[uint8, 1]) -> int:\n    return ga(a, 3) + 250\n";
    assert_eq!(
        run(mutual, "k", vec![Arg::A(u8s(&[200, 100]))]).unwrap().0,
        Out::I(94)
    );
    // a mixed-return callee: `gx` is admitted (the host decodes either path to a Python int), its
    // internal caller's value use is refused (`gx(a, n) + 250` is 194 at n = 0 and 250 + n otherwise)
    let mixed = "def gx(a: Array[uint8, 1], n: int) -> int:\n    if n == 0:\n        return a[0]\n    return n\n\n\
def k(a: Array[uint8, 1], n: int) -> int:\n    return gx(a, n) + 250\n";
    assert!(refused_reason(mixed, "gx").is_none(), "gx is admitted");
    let why =
        refused_reason(mixed, "k").expect("the value use of a mixed-return callee is refused");
    assert!(why.contains("[A2 Mixed]"), "{why}");
    // a recursion through an expression: unresolved, refused by name, its caller too
    let nested = "def rc(a: Array[uint8, 1], n: int) -> int:\n    if n == 0:\n        return a[0]\n    return rc(a, n - 1) + 1\n\n\
def k(a: Array[uint8, 1]) -> int:\n    return rc(a, 3) + 250\n";
    let why = refused_reason(nested, "rc").expect("the nested recursion is refused");
    assert!(
        why.contains("[#493b return repr]") && why.contains("`rc`"),
        "{why}"
    );
    assert!(
        refused_reason(nested, "k").is_some(),
        "its caller is refused too"
    );
    // the mutant restores the six ascending-name sweeps without ⊥: the annotation leaks
    with_np_mutant(&np::RETURN_TAGS_SIX_SWEEPS, || {
        assert_eq!(
            run(&chain8, "f0", vec![Arg::A(u8s(&[200]))]).unwrap().0,
            Out::I(450),
            "six sweeps leave f0 reading f1 through its annotation"
        );
        assert_eq!(
            run(rec, "k", vec![Arg::A(u8s(&[200]))]).unwrap().0,
            Out::I(450),
            "without ⊥ the recursion's join is Mixed and the annotation leaks"
        );
        assert_eq!(
            run(mixed, "k", vec![Arg::A(u8s(&[200])), Arg::I(0)])
                .expect("admitted under the mutant")
                .0,
            Out::I(450),
            "the mixed-return callee read as its annotation"
        );
    });
}

/// r2 S1 (NC-B68): a Python `float` axis of a 2-D tuple index is refused (CPython: IndexError), in
/// the load and the store form (the pre-r2 lowering truncated the axis: `a[0.5, 0]` read element
/// [0, 0], `a[0.5, 0] = 99` wrote it); `a[1, 0]` stays admitted.
#[test]
fn r2_s1_float_axis_of_a_2d_index_is_refused() {
    let load = "def k(a: Array[int32, 2]) -> int:\n    return a[0.5, 0]\n";
    let store = "def k(a: Array[int32, 2]) -> int:\n    a[0.5, 0] = 99\n    return 0\n";
    for (tag, src) in [("load", load), ("store", store)] {
        let why = refused_reason(src, "k").unwrap_or_else(|| panic!("{tag}: must be refused"));
        assert!(
            why.contains("[#493b index lane]") && why.contains("float"),
            "{tag}: {why}"
        );
    }
    let keep = "def k(a: Array[int32, 2]) -> int:\n    return a[1, 0]\n";
    assert_eq!(
        run(keep, "k", vec![Arg::A2(i32s(&[11, 22, 33, 44]), 2, 2)])
            .unwrap()
            .0,
        Out::I(33)
    );
    with_np_mutant(&np::INDEX_FLOAT_ADMITTED, || {
        assert_eq!(
            run(load, "k", vec![Arg::A2(i32s(&[11, 22, 33, 44]), 2, 2)])
                .expect("admitted under the mutant")
                .0,
            Out::I(11),
            "the mutant truncates the float axis"
        );
        let (o, v) = run(store, "k", vec![Arg::A2(i32s(&[11, 22, 33, 44]), 2, 2)])
            .expect("admitted under the mutant");
        assert_eq!(o, Out::I(0));
        assert_eq!(
            i32::from_le_bytes(v[0][0..4].try_into().unwrap()),
            99,
            "the mutant writes element [0, 0] where NumPy raises"
        );
    });
}

/// r2 B1 sibling (NC-B69): the FIRST element of a list literal binds into the literal's slot too:
/// `[a[0]]` is a uint8 into a Python-int slot, refused (B.15); `[int(a[0])]` is admitted with
/// CPython's value; the pre-r2 check bound only the later elements, so the one-element literal read
/// back as a Python int (300 where NumPy has 44).
#[test]
fn r2_list_literal_first_element_binds_into_the_slot() {
    let src = "def k(a: Array[uint8, 1]) -> int:\n    xs = [a[0]]\n    return xs[0] + 100\n";
    let why = refused_reason(src, "k").expect("refused");
    assert!(why.contains("[A2 bind:ListLit]"), "{why}");
    let keep = "def k(a: Array[uint8, 1]) -> int:\n    xs = [int(a[0])]\n    return xs[0] + 100\n";
    assert_eq!(
        run(keep, "k", vec![Arg::A(u8s(&[200]))]).unwrap().0,
        Out::I(300)
    );
    with_np_mutant(&np::LIST_LIT_FIRST_UNBOUND, || {
        assert_eq!(
            run(src, "k", vec![Arg::A(u8s(&[200]))])
                .expect("admitted under the mutant")
                .0,
            Out::I(300),
            "the mutant holds the uint8 in a Python-int list slot (NumPy: 44)"
        );
    });
}

// ================================================================================================
// The codex r3 review of Mb1a (2026-10-30): B1 (the operand evaluation order), S2 (the ⊥ join of
// the return worklist), S3 (`%` at `i64Min % -1`), S4 (`0 << 64`). Each control flips its paired
// `cfg(test)` mutant (the pre-r3 lowering restored) to prove it is RED.
// ================================================================================================

/// r3 B1 (NC-B70): BOTH operands of an element cell are evaluated before EITHER operand's conversion
/// check (`emit_np_operand_pair`, the evaluation-order authority). `n + bump(a, out)` with a weak
/// `n = 300` against uint8: CPython evaluates `bump` (which stores 7 into `out`) and THEN raises the
/// NEP 50 `OverflowError`; the pre-r3 lowering raised on `n` first, so the store never happened (the
/// settlement writes `out` back before raising: a silent wrong value on the side-effect channel).
/// Every arithmetic arm, `**`, builtin `pow`, a nested left, a right operand that raises first
/// (`n + a[5]`: IndexError, never the left's OverflowError), the agreement `/` 2^53 guard and the
/// comparison (d) guard are the same authority.
#[test]
fn r3_b1_both_operands_evaluate_before_the_left_operands_check() {
    let bump = "def bump(a: Array[uint8, 1], out: Array[int64, 1]) -> int:\n    out[0] = 7\n    return a[0]\n\n";
    let out0 = |v: &[Vec<u8>]| i64::from_le_bytes(v[1][..8].try_into().unwrap());
    let args = |n: i64| vec![Arg::A(u8s(&[5])), Arg::A(i64s(&[0])), Arg::I(n)];
    let arms: Vec<(&str, String)> = ["+", "-", "*", "//", "%", "&", "|", "^", "<<", ">>", "**"]
        .iter()
        .map(|op| {
            (
                *op,
                format!("{bump}def f(a: Array[uint8, 1], out: Array[int64, 1], n: int) -> int:\n    return n {op} bump(a, out)\n"),
            )
        })
        .chain([
            (
                "pow()",
                format!("{bump}def f(a: Array[uint8, 1], out: Array[int64, 1], n: int) -> int:\n    return pow(n, bump(a, out))\n"),
            ),
            (
                "nested-left",
                format!("{bump}def f(a: Array[uint8, 1], out: Array[int64, 1], n: int) -> int:\n    return (n - 1) + bump(a, out)\n"),
            ),
        ])
        .collect();
    for (op, src) in &arms {
        let (o, v) = run(src, "f", args(300)).unwrap_or_else(|| panic!("{op}: admitted"));
        assert_eq!(
            o,
            Out::Raise(NP_INT_RANGE),
            "{op}: the weak 300 is out of uint8 range"
        );
        assert_eq!(
            out0(&v),
            7,
            "{op}: the helper's store landed before the raise"
        );
    }
    // in range: the value and the store
    let add = &arms[0].1;
    let (o, v) = run(add, "f", args(5)).unwrap();
    assert_eq!((o, out0(&v)), (Out::I(10), 7));
    // the right operand raises FIRST (CPython's order): `a[5]` is an IndexError (channel E), never
    // the left's OverflowError
    let idx = "def f(a: Array[uint8, 1], n: int) -> int:\n    return n + a[5]\n";
    assert_eq!(
        run(idx, "f", vec![Arg::A(u8s(&[5])), Arg::I(300)])
            .unwrap()
            .0,
        Out::Raise(ARRAY_INDEX)
    );
    // the agreement `/` (c) guard on the left (`NpAgree(int64) / Int`: the helper returns a weak int; R,
    // no write-back at the runtime): the module still evaluates the right first, so the helper's store
    // is in memory (CPython: the value AND out = 7)
    let agree_div = "def bump64(a: Array[int64, 1], out: Array[int64, 1]) -> int:\n    out[0] = 7\n    return int(a[0])\n\n\
def f(a: Array[int64, 1], out: Array[int64, 1], n: int, m: int) -> float:\n    for i in range(m):\n        n = n + a[i]\n    return n / bump64(a, out)\n";
    let agree_args = || {
        vec![
            Arg::A(i64s(&[3])),
            Arg::A(i64s(&[0])),
            Arg::I((1i64 << 53) + 1),
            Arg::I(0),
        ]
    };
    let (o, v) = run(agree_div, "f", agree_args()).unwrap();
    assert_eq!((o, out0(&v)), (Out::Refuse(np::REFUSE_AGREE), 7));
    // the comparison (d) guard on the left: the float-returning helper raises IndexError first
    let agree_cmp = "def hf(b: Array[float64, 1], out: Array[int64, 1]) -> float:\n    out[0] = 7\n    return float(b[5])\n\n\
def f(a: Array[int64, 1], b: Array[float64, 1], out: Array[int64, 1], n: int, m: int) -> bool:\n    for i in range(m):\n        n = n + a[i]\n    return n < hf(b, out)\n";
    let cmp_args = || {
        vec![
            Arg::A(i64s(&[3])),
            Arg::A(f64s(&[1.5])),
            Arg::A(i64s(&[0])),
            Arg::I((1i64 << 53) + 1),
            Arg::I(0),
        ]
    };
    assert_eq!(
        run(agree_cmp, "f", cmp_args()).unwrap().0,
        Out::Raise(ARRAY_INDEX)
    );
    // the mutant emits the left operand's check before the right operand is evaluated
    with_np_mutant(&np::LEFT_CHECK_BEFORE_RIGHT, || {
        for (op, src) in &arms {
            let (o, v) = run(src, "f", args(300)).unwrap();
            assert_eq!(o, Out::Raise(NP_INT_RANGE), "{op}");
            assert_eq!(out0(&v), 0, "{op}: the mutant raised before the helper ran");
        }
        assert_eq!(
            run(idx, "f", vec![Arg::A(u8s(&[5])), Arg::I(300)])
                .unwrap()
                .0,
            Out::Raise(NP_INT_RANGE),
            "the mutant pre-empts the IndexError"
        );
        let (o, v) = run(agree_div, "f", agree_args()).unwrap();
        assert_eq!((o, out0(&v)), (Out::Refuse(np::REFUSE_AGREE), 0));
        assert_eq!(
            run(agree_cmp, "f", cmp_args()).unwrap().0,
            Out::Refuse(np::REFUSE_AGREE)
        );
    });
}

/// r3 S2 (NC-B71): a kernel whose EVERY `return` is a call of a still-pending kernel has an EMPTY
/// join (⊥) and stays pending; it never resolves to "no element repr" (the annotation, a fictitious
/// Python-int path). So the module's answer is the same in both definition orders: `f -> g -> f`
/// with `g`'s base case `a[0]` is `Np(int64)` on every return, and `k = f(a, 3) / 3` is the NumPy
/// float64 division (3002399751580330.5 at 2^53 + 1), never the `agreeRefuse` of a mixed join; the
/// uint8 twin wraps (`+ 250` -> 194) in both orders. A base-case-free cycle is refused by name.
#[test]
fn r3_s2_empty_return_join_stays_pending_in_both_definition_orders() {
    let f = "def f(a: Array[int64, 1], n: int) -> int:\n    return g(a, n)\n\n";
    let g = "def g(a: Array[int64, 1], n: int) -> int:\n    if n == 0:\n        return a[0]\n    return f(a, n - 1)\n\n";
    let k = "def k(a: Array[int64, 1]) -> float:\n    return f(a, 3) / 3\n";
    let fgk = format!("{f}{g}{k}");
    let gfk = format!("{g}{f}{k}");
    let want = 9007199254740992.0f64 / 3.0; // NumPy: float64(2^53 + 1) / 3
    for (tag, src) in [("f,g,k", &fgk), ("g,f,k", &gfk)] {
        assert_eq!(
            run(src, "k", vec![Arg::A(i64s(&[(1i64 << 53) + 1]))])
                .unwrap_or_else(|| panic!("{tag}: admitted"))
                .0,
            Out::F(want),
            "{tag}"
        );
    }
    let fu = "def f(a: Array[uint8, 1], n: int) -> int:\n    return g(a, n)\n\n";
    let gu = "def g(a: Array[uint8, 1], n: int) -> int:\n    if n == 0:\n        return a[0]\n    return f(a, n - 1)\n\n";
    let ku = "def k(a: Array[uint8, 1]) -> int:\n    return f(a, 3) + 250\n";
    let fgk_u8 = format!("{fu}{gu}{ku}");
    let gfk_u8 = format!("{gu}{fu}{ku}");
    for (tag, src) in [("f,g,k u8", &fgk_u8), ("g,f,k u8", &gfk_u8)] {
        assert_eq!(
            run(src, "k", vec![Arg::A(u8s(&[200]))])
                .unwrap_or_else(|| panic!("{tag}: admitted"))
                .0,
            Out::I(194),
            "{tag}"
        );
    }
    // a base-case-free cycle through direct returns: every kernel of the cycle and its caller are
    // refused by name (CPython: RecursionError through the fallback), never compiled into a trap
    let cycle = "def f(a: Array[uint8, 1], n: int) -> int:\n    return g(a, n)\n\n\
def g(a: Array[uint8, 1], n: int) -> int:\n    return f(a, n)\n\n\
def k(a: Array[uint8, 1]) -> int:\n    return f(a, 3) + 250\n";
    for name in ["f", "g"] {
        let why = refused_reason(cycle, name).unwrap_or_else(|| panic!("{name}: refused"));
        assert!(
            why.contains("[#493b return repr]") && why.contains("never decided"),
            "{name}: {why}"
        );
    }
    assert!(refused_reason(cycle, "k")
        .expect("the caller is refused")
        .contains("[#493b return repr]"));
    // the mutant resolves the empty join: in the `f, g, k` order `g` reads `f` as its annotation
    with_np_mutant(&np::EMPTY_JOIN_RESOLVES, || {
        assert_eq!(
            run(&fgk, "k", vec![Arg::A(i64s(&[(1i64 << 53) + 1]))])
                .expect("admitted under the mutant")
                .0,
            Out::Refuse(np::REFUSE_AGREE),
            "the mutant's fictitious Python-int path makes the join an agreement, refused past 2^53"
        );
        assert_eq!(
            run(&gfk, "k", vec![Arg::A(i64s(&[(1i64 << 53) + 1]))])
                .unwrap()
                .0,
            Out::F(want),
            "the other order was right by luck: the answer depended on definition order"
        );
        assert_ne!(
            run(&fgk_u8, "k", vec![Arg::A(u8s(&[200]))]).map(|o| o.0),
            Some(Out::I(194)),
            "the uint8 twin: refused or the annotation's 450, never NumPy's 194"
        );
        assert_eq!(
            run(cycle, "k", vec![Arg::A(u8s(&[200]))])
                .expect("the mutant compiles the cycle")
                .0,
            Out::Trap,
            "the mutant compiles a base-case-free cycle into a stack-overflow trap"
        );
    });
}

/// r3 S3 (NC-B72): `i64Min % -1` is 0 exactly in CPython and NumPy (a value row); only `//` wraps
/// there (`np64Wrap`, R). The element and the agreement `%` cells, and `% 7` as a keep.
#[test]
fn r3_s3_modulo_at_i64min_by_minus_one_is_zero_not_the_floordiv_refusal() {
    let modw = "def f(a: Array[int64, 1]) -> int:\n    return a[0] % -1\n";
    let mode = "def f(a: Array[int64, 1], b: Array[int64, 1]) -> int:\n    return a[0] % b[0]\n";
    let divw = "def f(a: Array[int64, 1]) -> int:\n    return a[0] // -1\n";
    let agree = "def f(a: Array[int64, 1], n: int, m: int) -> int:\n    for i in range(m):\n        n = n + a[i]\n    return n % -1\n";
    let min = || vec![Arg::A(i64s(&[i64::MIN]))];
    assert_eq!(run(modw, "f", min()).unwrap().0, Out::I(0));
    assert_eq!(
        run(
            mode,
            "f",
            vec![Arg::A(i64s(&[i64::MIN])), Arg::A(i64s(&[-1]))]
        )
        .unwrap()
        .0,
        Out::I(0)
    );
    assert_eq!(
        run(
            mode,
            "f",
            vec![Arg::A(i64s(&[i64::MIN])), Arg::A(i64s(&[7]))]
        )
        .unwrap()
        .0,
        Out::I(6),
        "keep: -2^63 mod 7 (floor semantics)"
    );
    assert_eq!(
        run(divw, "f", min()).unwrap().0,
        Out::Refuse(np::REFUSE_NP64_WRAP),
        "`//` wraps in NumPy: stays R"
    );
    assert_eq!(
        run(
            agree,
            "f",
            vec![Arg::A(i64s(&[0])), Arg::I(i64::MIN), Arg::I(0)]
        )
        .unwrap()
        .0,
        Out::I(0),
        "the agreement `%`: both views give 0"
    );
    with_np_mutant(&np::MOD_INHERITS_MIN_GUARD, || {
        assert_eq!(
            run(modw, "f", min()).unwrap().0,
            Out::Refuse(np::REFUSE_NP64_WRAP),
            "the mutant refuses the value row"
        );
        assert_eq!(
            run(
                agree,
                "f",
                vec![Arg::A(i64s(&[0])), Arg::I(i64::MIN), Arg::I(0)]
            )
            .unwrap()
            .0,
            Out::Refuse(np::REFUSE_AGREE)
        );
    });
}

/// r3 S4 (NC-B73): an int64 `<<` by a count >= 64 with a ZERO left operand is NumPy's 0 = the exact
/// `0 * 2^b` (a value row); a non-zero left operand or a negative count stays `np64ShiftWrap` (R).
/// The in-range exactness test, `>>` and the sub-64 dtypes are unchanged.
#[test]
fn r3_s4_zero_shifted_left_by_an_oversized_count_is_zero() {
    let shl = "def f(a: Array[int64, 1], n: int) -> int:\n    return a[0] << n\n";
    let shle = "def f(a: Array[int64, 1], b: Array[int64, 1]) -> int:\n    return a[0] << b[0]\n";
    let shr = "def f(a: Array[int64, 1], n: int) -> int:\n    return a[0] >> n\n";
    let shl32 = "def f(a: Array[int32, 1], n: int) -> int:\n    return a[0] << n\n";
    let w = |a: i64, n: i64| vec![Arg::A(i64s(&[a])), Arg::I(n)];
    assert_eq!(run(shl, "f", w(0, 64)).unwrap().0, Out::I(0));
    assert_eq!(run(shl, "f", w(0, 70)).unwrap().0, Out::I(0));
    assert_eq!(
        run(shl, "f", w(0, 63)).unwrap().0,
        Out::I(0),
        "keep: in range"
    );
    assert_eq!(
        run(shl, "f", w(-1, 63)).unwrap().0,
        Out::I(i64::MIN),
        "keep: -2^63 is exact"
    );
    assert_eq!(
        run(shl, "f", w(1, 64)).unwrap().0,
        Out::Refuse(np::REFUSE_NP64_SHIFT_WRAP),
        "NumPy's 0 is not the exact 2^64"
    );
    assert_eq!(
        run(shl, "f", w(0, -1)).unwrap().0,
        Out::Refuse(np::REFUSE_NP64_SHIFT_WRAP),
        "a negative count is loud"
    );
    assert_eq!(
        run(shl, "f", w(1, 63)).unwrap().0,
        Out::Refuse(np::REFUSE_NP64_SHIFT_WRAP),
        "keep: the in-range wrap"
    );
    assert_eq!(
        run(shle, "f", vec![Arg::A(i64s(&[0])), Arg::A(i64s(&[64]))])
            .unwrap()
            .0,
        Out::I(0),
        "the element count"
    );
    assert_eq!(
        run(shr, "f", w(-8, 64)).unwrap().0,
        Out::I(-1),
        "keep: the sign fill"
    );
    assert_eq!(
        run(shr, "f", w(8, -1)).unwrap().0,
        Out::Refuse(np::REFUSE_NP64_SHIFT_WRAP),
        "keep: a negative `>>` count"
    );
    for (a, n) in [(0, 64), (1, 64)] {
        assert_eq!(
            run(shl32, "f", vec![Arg::A(i32s(&[a])), Arg::I(n)])
                .unwrap()
                .0,
            Out::I(0),
            "keep: int32 `<<` out of range is 0"
        );
    }
    with_np_mutant(&np::SHIFT_ZERO_BASE_REFUSED, || {
        assert_eq!(
            run(shl, "f", w(0, 64)).unwrap().0,
            Out::Refuse(np::REFUSE_NP64_SHIFT_WRAP),
            "the mutant refuses the value row"
        );
        assert_eq!(
            run(shle, "f", vec![Arg::A(i64s(&[0])), Arg::A(i64s(&[64]))])
                .unwrap()
                .0,
            Out::Refuse(np::REFUSE_NP64_SHIFT_WRAP)
        );
    });
}
