//! err_channel_scan: the facts `scripts/err_channel_gate.py` decides on (#565): every write to the error channel of an
//! EMITTED WASM module, read from the module's bytes with the same parser the compiler workspace locks. Whatever Rust
//! source spelling produced a write, the write is an instruction of the module, so it is seen here by construction.
//!
//! Usage: err_channel_scan <module.wasm>...   -> one JSON object per module on stdout:
//!   {"file", "valid", "error", "funcs", "err_global", "err_type", "err_exports", "writes": [{"func", "offset", "producer",
//!    "value"}], "msg_writes": <n>}
//! `err_global`: the index the `__err_code` export names (null: the module has no error channel); `err_type`:
//! "i32 mut" / "i32 const" / ... / "imported" / "not a global"; `writes`: EVERY `global.set err_global` in every
//! function body, with the operator that immediately precedes it (`producer`, `value` when it is an `i32.const`).
use std::fmt::Write as _;
use wasmparser::{ExternalKind, Operator, Parser, Payload, TypeRef, ValType, Validator};

struct Write {
    func: u32,
    offset: usize,
    producer: String,
    value: Option<i32>,
}

fn esc(s: &str) -> String {
    let mut o = String::with_capacity(s.len() + 2);
    o.push('"');
    for c in s.chars() {
        match c {
            '"' => o.push_str("\\\""),
            '\\' => o.push_str("\\\\"),
            c if (c as u32) < 0x20 => {
                let _ = write!(o, "\\u{:04x}", c as u32);
            }
            c => o.push(c),
        }
    }
    o.push('"');
    o
}

fn op_name(op: &Operator) -> String {
    let d = format!("{op:?}");
    d.split([' ', '{', '(']).next().unwrap_or("").to_string()
}

fn scan(bytes: &[u8]) -> Result<String, String> {
    Validator::new()
        .validate_all(bytes)
        .map_err(|e| format!("invalid module: {e}"))?;
    let mut imported_globals = 0u32;
    let mut imported_funcs = 0u32;
    let mut globals: Vec<(ValType, bool)> = Vec::new();
    let mut err_exports: Vec<(ExternalKind, u32)> = Vec::new();
    let mut msg_export: Option<u32> = None;
    let mut bodies = Vec::new();
    for payload in Parser::new(0).parse_all(bytes) {
        match payload.map_err(|e| e.to_string())? {
            Payload::ImportSection(r) => {
                for imp in r {
                    match imp.map_err(|e| e.to_string())?.ty {
                        TypeRef::Global(_) => imported_globals += 1,
                        TypeRef::Func(_) => imported_funcs += 1,
                        _ => {}
                    }
                }
            }
            Payload::GlobalSection(r) => {
                for g in r {
                    let g = g.map_err(|e| e.to_string())?;
                    globals.push((g.ty.content_type, g.ty.mutable));
                }
            }
            Payload::ExportSection(r) => {
                for e in r {
                    let e = e.map_err(|e| e.to_string())?;
                    if e.name == "__err_code" {
                        err_exports.push((e.kind, e.index));
                    } else if e.name == "__err_msg" && e.kind == ExternalKind::Global {
                        msg_export = Some(e.index);
                    }
                }
            }
            Payload::CodeSectionEntry(body) => bodies.push(body),
            _ => {}
        }
    }
    let err = match err_exports.as_slice() {
        [(ExternalKind::Global, i)] => Some(*i),
        _ => None,
    };
    let err_type = match (err_exports.as_slice(), err) {
        ([], _) => "absent".to_string(),
        (_, None) => "not a global".to_string(),
        (_, Some(i)) if i < imported_globals => "imported".to_string(),
        (_, Some(i)) => match globals.get((i - imported_globals) as usize) {
            Some((t, m)) => format!(
                "{} {}",
                format!("{t:?}").to_lowercase(),
                if *m { "mut" } else { "const" }
            ),
            None => "out of range".to_string(),
        },
    };
    let mut writes: Vec<Write> = Vec::new();
    let mut msg_writes = 0usize;
    for (k, body) in bodies.iter().enumerate() {
        let func = imported_funcs + k as u32;
        let mut prev: Option<Operator> = None;
        let mut rd = body.get_operators_reader().map_err(|e| e.to_string())?;
        while !rd.eof() {
            let (op, offset) = rd.read_with_offset().map_err(|e| e.to_string())?;
            if let Operator::GlobalSet { global_index } = op {
                if Some(global_index) == err {
                    let (producer, value) = match &prev {
                        Some(Operator::I32Const { value }) => {
                            ("i32.const".to_string(), Some(*value))
                        }
                        Some(p) => (op_name(p), None),
                        None => ("<function entry>".to_string(), None),
                    };
                    writes.push(Write {
                        func,
                        offset,
                        producer,
                        value,
                    });
                }
                if Some(global_index) == msg_export {
                    msg_writes += 1;
                }
            }
            prev = Some(op);
        }
    }
    let mut o = String::new();
    let _ = write!(
        o,
        "\"valid\":true,\"funcs\":{},\"err_global\":{},\"err_type\":{},\"err_exports\":{},\"msg_writes\":{},\"writes\":[",
        bodies.len(),
        err.map_or("null".to_string(), |i| i.to_string()),
        esc(&err_type),
        err_exports.len(),
        msg_writes
    );
    for (i, w) in writes.iter().enumerate() {
        let _ = write!(
            o,
            "{}{{\"func\":{},\"offset\":{},\"producer\":{},\"value\":{}}}",
            if i == 0 { "" } else { "," },
            w.func,
            w.offset,
            esc(&w.producer),
            w.value.map_or("null".to_string(), |v| v.to_string())
        );
    }
    o.push(']');
    Ok(o)
}

fn main() {
    let mut rc = 0;
    for path in std::env::args().skip(1) {
        let line = match std::fs::read(&path) {
            Err(e) => {
                rc = 2;
                format!(
                    "{{\"file\":{},\"valid\":false,\"error\":{}}}",
                    esc(&path),
                    esc(&e.to_string())
                )
            }
            Ok(bytes) => match scan(&bytes) {
                Ok(body) => format!("{{\"file\":{},{}}}", esc(&path), body),
                Err(e) => format!(
                    "{{\"file\":{},\"valid\":false,\"error\":{}}}",
                    esc(&path),
                    esc(&e)
                ),
            },
        };
        println!("{line}");
    }
    std::process::exit(rc);
}
