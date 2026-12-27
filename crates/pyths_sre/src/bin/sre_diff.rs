//! `sre_diff`: the differential harness binary (validation V-E1 .. V-E5; spec 25-09-26-lib-regex). CPython generates
//! the cases, this binary answers for the Rust engine, pytest (`tests/pythscribe/regex/`) compares. Built with
//! `--features native` (and a `fault-<name>` feature for a control's RED arm).
//!
//! Line protocol on stdin -> stdout, one request per line, tab-separated fields; strings are code points in hex
//! separated by spaces (an empty field = the empty string):
//!   `faults`                              -> `OK\t<comma list of compiled fault names>`
//!   `parse\t<flags>\t<pattern>`           -> `OK\t<hex utf8 of SubPattern.dump()>`
//!   `code\t<flags>\t<pattern>`            -> `OK\t<words,...>\t<groups>\t<flags>\t<name=gid;...>\t<hex utf8 of dis()>`
//!   `template\t<flags>\t<pattern>\t<tpl>` -> `OK\t<L:<hex cps>|G:<n>;...>`
//!   `x\t<op>\t<code>\t<subject>\t<width>\t<pos>\t<endpos>\t<start>\t<ma>\t<mode>\t<count>\t<aux>\t<flags>`
//!                                         -> `OK\t<OutRec words, hex>` through the ONE ABI (`abi::call`, the bytes of an
//!                                            `InRec` in one buffer): the same request file is what the node runner feeds
//!                                            the blob (V-E6), so the two answers compare byte for byte. `<op>` is an
//!                                            `abi` op name, or `steps` (the host's step loop over `sre_step`; the
//!                                            records joined by `;`). `<code>` / `<aux>`: comma-separated decimal words;
//!                                            `<subject>`: code points in hex, `R:<lo>:<hi>` for `lo..hi` in order, or
//!                                            `F:<path>` for a file of that hex text.
//!   `adapter\t<prop>`                     -> `OK\t<run-length list>`: V-E5 / TO-1, every code point through `ucd.rs`
//!   `sweep\t<opcode>\t<file>`              -> `OK\t<misses>\t<first miss|-1>`: V-E5 / TO-1, one match per code point of a
//!                                            hand-built code array whose operand is the file's value for that cp
//!   `templates`                           -> `OK\t<id>=<hex utf8 of the text>;...`
//! Errors: `ERR\t<kind>\t<template id>\t<template text, % markers kept>\t<pos|->\t<lineno|->\t<colno|->\t<args>`
//! with args `S:<start>:<end>` (a span of the pattern/template, `%r`/`%s`), `D:<start>:<end>` (digits, `%d`),
//! `I:<n>` (`%d`); several separated by `;`. A malformed request is `BAD\t<reason>`.
// The harness is std tooling that never enters the engine blob: the crate-wide `alloc` bans of clippy.toml (V-S5 (1),
// which bind the LIBRARY) do not apply to it.
#![allow(
    clippy::disallowed_types,
    clippy::disallowed_methods,
    clippy::disallowed_macros
)]
use pyths_sre::alloc::native::{ArenaAlloc, SystemAlloc};
use pyths_sre::error::{Arg, SreError, Template};
use pyths_sre::parser::TemplateItem;
use pyths_sre::text::Text;
use pyths_sre::{abi, compiler, parser, ucd};
use std::cell::{Cell, RefCell};
use std::fmt::Write as _;
use std::io::{self, BufRead, Write};

fn parse_cps(field: &str) -> Result<Vec<u32>, String> {
    field
        .split(' ')
        .filter(|s| !s.is_empty())
        .map(|h| u32::from_str_radix(h, 16).map_err(|e| format!("bad hex {h:?}: {e}")))
        .collect()
}

fn hex_bytes(s: &[u8]) -> String {
    let mut out = String::with_capacity(s.len() * 2);
    for b in s {
        let _ = write!(out, "{b:02x}");
    }
    out
}

fn hex_cps(cps: &[u32]) -> String {
    cps.iter()
        .map(|c| format!("{c:x}"))
        .collect::<Vec<_>>()
        .join(" ")
}

fn err_line(e: &SreError) -> String {
    let opt = |v: Option<i64>| v.map_or("-".to_string(), |x| x.to_string());
    let args = e
        .args()
        .iter()
        .map(|a| match a {
            Arg::Span(s, t) => format!("S:{s}:{t}"),
            Arg::Decimal(s, t) => format!("D:{s}:{t}"),
            Arg::Int(n) => format!("I:{n}"),
        })
        .collect::<Vec<_>>()
        .join(";");
    format!(
        "ERR\t{}\t{}\t{}\t{}\t{}\t{}\t{}",
        e.kind.name(),
        e.template.id(),
        e.template.text(),
        opt(e.pos),
        opt(e.lineno),
        opt(e.colno),
        args
    )
}

fn handle(line: &str) -> String {
    let fields: Vec<&str> = line.split('\t').collect();
    let alloc = SystemAlloc;
    match fields[0] {
        "faults" => format!("OK\t{}", pyths_sre::faults::FAULTS.join(",")),
        "parse" | "code" | "template" if fields.len() >= 3 => {
            let Ok(flags) = fields[1].parse::<u32>() else {
                return "BAD\tflags".into();
            };
            let pattern = match parse_cps(fields[2]) {
                Ok(p) => p,
                Err(e) => return format!("BAD\t{e}"),
            };
            // parse / code accept an optional 4th field: the preset group counter (V-E1's MAXGROUPS boundary)
            let preset: u32 = if fields[0] != "template" && fields.len() >= 4 {
                match fields[3].parse() {
                    Ok(n) => n,
                    Err(_) => return "BAD\tpreset".into(),
                }
            } else {
                0
            };
            match fields[0] {
                "parse" => match parser::parse_presetting_groups(&alloc, &pattern, flags, preset) {
                    Err(e) => err_line(&e),
                    Ok(parsed) => {
                        let mut t = Text::new(&alloc);
                        if parsed.p.dump(0, &mut t).is_err() {
                            return "BAD\tdump".into();
                        }
                        format!("OK\t{}", hex_bytes(t.as_bytes()))
                    }
                },
                "code" => {
                    match compiler::compile_presetting_groups(&alloc, &pattern, flags, preset) {
                        Err(e) => err_line(&e),
                        Ok(c) => {
                            let words = c
                                .code
                                .as_slice()
                                .iter()
                                .map(|w| w.to_string())
                                .collect::<Vec<_>>()
                                .join(",");
                            let gi = c
                                .groupindex
                                .as_slice()
                                .iter()
                                .map(|&(s, e, g)| {
                                    format!("{}={g}", hex_cps(&pattern[s as usize..e as usize]))
                                })
                                .collect::<Vec<_>>()
                                .join(";");
                            let mut d = Text::new(&alloc);
                            if compiler::dis(&alloc, c.code.as_slice(), &mut d).is_err() {
                                return "BAD\tdis".into();
                            }
                            format!(
                                "OK\t{words}\t{}\t{}\t{gi}\t{}",
                                c.groups,
                                c.flags,
                                hex_bytes(d.as_bytes())
                            )
                        }
                    }
                }
                _ => {
                    if fields.len() < 4 {
                        return "BAD\ttemplate field".into();
                    }
                    let tpl = match parse_cps(fields[3]) {
                        Ok(t) => t,
                        Err(e) => return format!("BAD\t{e}"),
                    };
                    let compiled = match compiler::compile(&alloc, &pattern, flags) {
                        Err(e) => return err_line(&e),
                        Ok(c) => c,
                    };
                    let names: Vec<(&[u32], u32)> = compiled
                        .groupindex
                        .as_slice()
                        .iter()
                        .map(|&(s, e, g)| (&pattern[s as usize..e as usize], g))
                        .collect();
                    match parser::parse_template(&alloc, &tpl, compiled.groups, &names) {
                        Err(e) => err_line(&e),
                        Ok(items) => {
                            let body = items
                                .as_slice()
                                .iter()
                                .map(|it| match it {
                                    TemplateItem::Literal(cps) => {
                                        format!("L:{}", hex_cps(cps.as_slice()))
                                    }
                                    TemplateItem::Group(g) => format!("G:{g}"),
                                })
                                .collect::<Vec<_>>()
                                .join(";");
                            format!("OK\t{body}")
                        }
                    }
                }
            }
        }
        "x" => exec(&fields),
        "adapter" if fields.len() == 2 => adapter(fields[1]),
        "sweep" if fields.len() == 3 => sweep(fields[1], fields[2]),
        "templates" => {
            let items: Vec<String> = (0..Template::COUNT)
                .filter_map(Template::from_id)
                .map(|t| format!("{}={}", t.id(), hex_bytes(t.text().as_bytes())))
                .collect();
            format!("OK\t{}", items.join(";"))
        }
        _ => "BAD\tunknown request".into(),
    }
}

// ------------------------------------------------------------------------------------------------ the ABI requests

/// The one linear memory of the native run (`abi::call`'s `base`): untouched pages cost nothing.
const MEM: usize = 512 << 20;
const IN_ALIGN: usize = 16;

thread_local! {
    static BUF: RefCell<Vec<u8>> = const { RefCell::new(Vec::new()) };
}

fn words(field: &str) -> Result<Vec<u32>, String> {
    field
        .split(',')
        .filter(|s| !s.is_empty())
        .map(|w| w.parse::<u32>().map_err(|e| format!("bad word {w:?}: {e}")))
        .collect()
}

fn subject(field: &str) -> Result<Vec<u32>, String> {
    if let Some(r) = field.strip_prefix("R:") {
        let (lo, hi) = r.split_once(':').ok_or("bad range")?;
        let lo = u32::from_str_radix(lo, 16).map_err(|e| e.to_string())?;
        let hi = u32::from_str_radix(hi, 16).map_err(|e| e.to_string())?;
        return Ok((lo..hi).collect());
    }
    if let Some(path) = field.strip_prefix("F:") {
        return parse_cps(
            std::fs::read_to_string(path)
                .map_err(|e| e.to_string())?
                .trim(),
        );
    }
    parse_cps(field)
}

fn op_of(name: &str) -> Option<u32> {
    Some(match name {
        "compile" => abi::OP_COMPILE,
        "template" => abi::OP_TEMPLATE,
        "match" => abi::OP_MATCH,
        "fullmatch" => abi::OP_FULLMATCH,
        "search" => abi::OP_SEARCH,
        "step" | "steps" => abi::OP_STEP,
        "findall" => abi::OP_FINDALL,
        "split" => abi::OP_SPLIT,
        "sub" => abi::OP_SUB,
        "escape" => abi::OP_ESCAPE,
        "dump" => abi::OP_DUMP,
        "dis" => abi::OP_DIS,
        _ => return None,
    })
}

fn put_u32s(mem: &mut [u8], at: usize, xs: &[u32]) -> usize {
    for (i, x) in xs.iter().enumerate() {
        mem[at + 4 * i..at + 4 * i + 4].copy_from_slice(&x.to_le_bytes());
    }
    at + 4 * xs.len()
}

fn exec(f: &[&str]) -> String {
    if f.len() != 13 {
        return "BAD\tx fields".into();
    }
    BUF.with(|b| {
        let mut b = b.borrow_mut();
        if b.is_empty() {
            *b = vec![0u8; MEM];
        }
        exec_in(f, &mut b).unwrap_or_else(|e| format!("BAD\t{e}"))
    })
}

fn exec_in(f: &[&str], mem: &mut [u8]) -> Result<String, String> {
    let op = op_of(f[1]).ok_or("unknown op")?;
    let code = words(f[2])?;
    let subj = subject(f[3])?;
    let num = |i: usize| f[i].parse::<i64>().map_err(|e| format!("field {i}: {e}"));
    let (width, pos, endpos, start, ma, mode, count) = (
        num(4)? as u32,
        num(5)? as i32,
        num(6)? as i32,
        num(7)? as i32,
        num(8)? as u32,
        num(9)? as u32,
        num(10)?,
    );
    let aux = words(f[11])?;
    let flags = num(12)? as u32;
    let code_ptr = 16usize;
    let mut at = put_u32s(mem, code_ptr, &code);
    at = (at + 15) & !15;
    let subj_ptr = at;
    if width == 1 {
        for (i, &c) in subj.iter().enumerate() {
            if c > 255 {
                return Err("a wide code point in a narrow subject".into());
            }
            mem[at + i] = c as u8;
        }
        at += subj.len();
    } else {
        at = put_u32s(mem, at, &subj);
    }
    let in_off = (at + IN_ALIGN - 1) & !(IN_ALIGN - 1);
    let aux_ptr = in_off + 64;
    let tail = put_u32s(mem, aux_ptr, &aux);
    let inrec_size = (tail - in_off + 7) & !7;
    let mut rec = abi::InRec {
        code_ptr: code_ptr as u32,
        code_len: code.len() as u32,
        subj_ptr: subj_ptr as u32,
        subj_len: subj.len() as u32,
        width,
        pos,
        endpos,
        start,
        must_advance: ma,
        mode,
        count,
        aux_ptr: aux_ptr as u32,
        aux_len: aux.len() as u32,
        flags,
        inrec_size: inrec_size as u32,
    };
    let base = mem.as_mut_ptr();
    let call = |r: &abi::InRec| -> Vec<u32> {
        // SAFETY: the record and its inputs are inside `mem`, `in_off` is 16-aligned, the arena starts after them.
        unsafe {
            std::ptr::write(base.add(in_off) as *mut abi::InRec, *r);
            let arena = ArenaAlloc {
                base,
                cap: MEM,
                bump: Cell::new(in_off + inrec_size),
            };
            let out = if op == abi::OP_DUMP || op == abi::OP_DIS {
                abi::call_debug(op, base, in_off as u32, &arena)
            } else {
                abi::call::<true>(op, base, in_off as u32, &arena)
            } as usize;
            assert!(out != 0, "no room for an error record");
            let n = *(base.add(out + 4) as *const u32) as usize;
            (0..n)
                .map(|k| *(base.add(out + 4 * k) as *const u32))
                .collect()
        }
    };
    let hex = |w: &[u32]| -> String {
        let mut s = String::with_capacity(w.len() * 4);
        for (i, x) in w.iter().enumerate() {
            if i != 0 {
                s.push(' ');
            }
            let _ = write!(s, "{x:x}");
        }
        s
    };
    if f[1] != "steps" {
        return Ok(format!("OK\t{}", hex(&call(&rec))));
    }
    // the host's step loop (requirements 4.3): the state out of each step is the state in of the next
    let mut parts = Vec::new();
    let limit = 2 * subj.len() + 3;
    for _ in 0..limit {
        let out = call(&rec);
        parts.push(hex(&out));
        if out[0] as i32 != abi::STATUS_OK {
            return Ok(format!("OK\t{}", parts.join(";")));
        }
        rec.start = out[3] as i32;
        rec.must_advance = out[4];
    }
    Err("the step loop did not end".into())
}

/// `sweep`: see the protocol above. `RANGE_UNI_IGNORE` runs as `IN_UNI_IGNORE [RANGE_UNI_IGNORE v v]`.
fn sweep(op: &str, path: &str) -> String {
    let Ok(op) = op.parse::<u32>() else {
        return "BAD\topcode".into();
    };
    let Ok(bytes) = std::fs::read(path) else {
        return "BAD\tfile".into();
    };
    let want: Vec<u32> = bytes
        .chunks_exact(4)
        .map(|c| u32::from_le_bytes([c[0], c[1], c[2], c[3]]))
        .collect();
    let (mut code, slots): (Vec<u32>, &[usize]) = if op == 42 {
        (vec![39, 5, 42, 0, 0, 0, 1], &[3, 4])
    } else {
        (vec![op, 0, 1], &[1])
    };
    let alloc = SystemAlloc;
    let (mut miss, mut first) = (0u32, -1i64);
    for (cp, &v) in want.iter().enumerate() {
        for &k in slots {
            code[k] = v;
        }
        let subj = [cp as u32];
        let hit = pyths_sre::ops::Scan::new(&alloc, &subj[..], &code, 0, 0, 1)
            .and_then(|mut sc| sc.once(pyths_sre::ops::MODE_MATCH));
        if !matches!(hit, Ok(true)) {
            miss += 1;
            if first < 0 {
                first = cp as i64;
            }
        }
    }
    format!("OK\t{miss}\t{first}")
}

/// V-E5 / TO-1: one property of every code point through the adapters of `ucd.rs`, run-length encoded
/// (`<first cp hex>:<value>` at each change; a value relative to the cp for `lower` / `upper`).
fn adapter(prop: &str) -> String {
    let mut runs = String::new();
    let mut last: Option<i64> = None;
    for cp in 0..0x11_0000u32 {
        let v: i64 = match prop {
            "lower" => ucd::lower_first(cp) as i64 - cp as i64,
            "upper" => ucd::upper_first(cp) as i64 - cp as i64,
            "cased" => ucd::is_cased(cp) as i64,
            "decimal" => ucd::is_decimal(cp) as i64,
            "alnum" => ucd::is_alnum(cp) as i64,
            "space" => ucd::is_space(cp) as i64,
            "linebreak" => ucd::is_linebreak(cp) as i64,
            "casefix" => match ucd::casefix(cp) {
                Err(_) => return format!("REFUSED\t{cp:x}"),
                Ok(f) => {
                    let s = f.as_slice();
                    let mut h = s.len() as i64;
                    for &x in s {
                        h = h * 0x11_0000 + x as i64;
                    }
                    h
                }
            },
            _ => return "BAD\tprop".into(),
        };
        if last != Some(v) {
            let _ = write!(runs, "{cp:x}:{v} ");
            last = Some(v);
        }
    }
    format!("OK\t{}", runs.trim_end())
}

fn main() {
    // The parser / compiler recurse to SRE_MAX_DEPTH (300) by design (requirements 4.2.5 sizes the blob's stack
    // from the measured per-level cost); the native harness just runs on a generous thread stack.
    let worker = std::thread::Builder::new()
        .stack_size(256 << 20)
        .spawn(serve)
        .expect("spawn the sre_diff worker thread");
    let _ = worker.join();
}

fn serve() {
    // `sre_diff --file <path>`: requests from a file (the capped spawner of the pytest driver has no stdin);
    // otherwise stdin.
    let args: Vec<String> = std::env::args().collect();
    let input: Box<dyn BufRead> = if args.len() >= 3 && args[1] == "--file" {
        match std::fs::File::open(&args[2]) {
            Ok(f) => Box::new(io::BufReader::new(f)),
            Err(e) => {
                eprintln!("sre_diff: cannot open {}: {e}", args[2]);
                std::process::exit(2);
            }
        }
    } else {
        Box::new(io::BufReader::new(io::stdin()))
    };
    let stdout = io::stdout();
    let mut out = io::BufWriter::new(stdout.lock());
    for line in input.lines() {
        let Ok(line) = line else { break };
        let line = line.trim_end_matches(['\r', '\n']);
        if line.is_empty() {
            continue;
        }
        let resp = handle(line);
        let _ = writeln!(out, "{resp}");
        let _ = out.flush();
    }
}
