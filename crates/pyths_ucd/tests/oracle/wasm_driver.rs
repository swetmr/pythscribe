//! V-U2's wasm leg (plan MU2 2.3): the in-module DRIVER that calls the committed `ucd` blob's exports directly.
//!
//! Compiled by `tests/oracle.rs` (wasm32-unknown-unknown, `cdylib`, imported memory, data/stack far above the blob's
//! `[0, SPLICE_END)`), instantiated by a host (`wasm_run.mjs` on node, `wasm_run.py` on wasmtime) next to
//! `crates/pyths_codegen_wasm/src/crm/blob/ucd.wasm`, both on ONE imported memory. Its imports are exactly the blob's
//! `ucd_*` exports, so every value below comes from a wasm-to-wasm call into the blob, the way a spliced kernel calls
//! it; the driver only builds inputs, loops over the domain and encodes the results.
//!
//! `run(name, domain, in, tmp, out, cap)` writes ONE expectation-stream `O` record (the format of
//! `tests/oracle/expect.py`) for op `name` over `domain` (0 every cp, 1 every scalar value, 2 the corpus at `in`,
//! 3 the surrogates) at `out` and returns its length, or a negative code with a message at [`err_ptr`]: an export
//! returned an error code, a measuring and a writing export disagree, or a buffer one unit short was not
//! `ERR_SPACE` (the R-U-W6 exact-sizing checks of the native leg, here on the blob).
#![no_std]
#![allow(clippy::missing_safety_doc)]

#[path = "../support/input_rule.rs"]
mod input_rule;

use input_rule::{input_pieces, Piece};

const ERR_SPACE: i32 = -2;

#[link(wasm_import_module = "ucd")]
extern "C" {
    fn ucd_props(cp: u32) -> i32;
    fn ucd_decimal(cp: u32) -> i32;
    fn ucd_ccc(cp: u32) -> i32;
    fn ucd_case_full(cp: u32, kind: u32, o: u32, cap: u32) -> i32;
    fn ucd_decomp(cp: u32, o: u32, cap: u32) -> i32;
    fn ucd_lower_first(cp: u32) -> i32;
    fn ucd_upper_first(cp: u32) -> i32;
    fn ucd_is_cased(cp: u32) -> i32;
    fn ucd_casefix(cp: u32, o: u32, cap: u32) -> i32;
    fn ucd_is_decimal(cp: u32) -> i32;
    fn ucd_is_alnum(cp: u32) -> i32;
    fn ucd_is_space(cp: u32) -> i32;
    fn ucd_is_linebreak(cp: u32) -> i32;
    fn ucd_isalpha(p: u32, n: u32) -> i32;
    fn ucd_isdecimal(p: u32, n: u32) -> i32;
    fn ucd_isdigit(p: u32, n: u32) -> i32;
    fn ucd_isnumeric(p: u32, n: u32) -> i32;
    fn ucd_isalnum(p: u32, n: u32) -> i32;
    fn ucd_isspace(p: u32, n: u32) -> i32;
    fn ucd_isupper(p: u32, n: u32) -> i32;
    fn ucd_islower(p: u32, n: u32) -> i32;
    fn ucd_istitle(p: u32, n: u32) -> i32;
    fn ucd_isprintable(p: u32, n: u32) -> i32;
    fn ucd_isidentifier(p: u32, n: u32) -> i32;
    fn ucd_isascii(p: u32, n: u32) -> i32;
    fn ucd_ascii_flag(p: u32, n: u32) -> i32;
    fn ucd_utf8_valid_up_to(p: u32, n: u32) -> i32;
    fn ucd_case_len(op: u32, p: u32, n: u32) -> i32;
    fn ucd_case_into(op: u32, p: u32, n: u32, o: u32, cap: u32) -> i32;
    fn ucd_tnum_len(p: u32, n: u32) -> i32;
    fn ucd_tnum_into(p: u32, n: u32, o: u32, cap: u32) -> i32;
    fn ucd_strip(mode: u32, p: u32, n: u32, o: u32) -> i32;
    fn ucd_split_count(p: u32, n: u32) -> i32;
    fn ucd_split_into(p: u32, n: u32, o: u32, cap: u32) -> i32;
    fn ucd_lines_count(p: u32, n: u32) -> i32;
    fn ucd_lines_into(p: u32, n: u32, o: u32, cap: u32) -> i32;
    fn ucd_nf_scratch_len(f: u32, p: u32, n: u32) -> i32;
    fn ucd_nf_cps(f: u32, p: u32, n: u32, o: u32, cap: u32) -> i32;
    fn ucd_cps_len_utf8(c: u32, k: u32) -> i32;
    fn ucd_put_cps(c: u32, k: u32, o: u32, cap: u32) -> i32;
    fn ucd_is_normalized(f: u32, p: u32, n: u32, o: u32, cap: u32) -> i32;
    fn ucd_cmp(a: u32, an: u32, b: u32, bn: u32) -> i32;
}

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    core::arch::wasm32::unreachable()
}

// ------------------------------------------------------------------------------------------------ memory helpers
static mut ERR: [u8; 256] = [0; 256];
static mut ERR_LEN: usize = 0;

#[no_mangle]
pub extern "C" fn err_ptr() -> u32 {
    core::ptr::addr_of!(ERR) as u32
}

#[no_mangle]
pub extern "C" fn err_len() -> u32 {
    unsafe { ERR_LEN as u32 }
}

fn fail(what: &str, op: &[u8], cp: u32, got: i32) -> i32 {
    // "<what> op=<op> cp=<hex> got=<dec>"
    let mut w = Msg { n: 0 };
    w.s(what.as_bytes());
    w.s(b" op=");
    w.s(op);
    w.s(b" cp=");
    w.hex(cp);
    w.s(b" got=");
    w.dec(got);
    unsafe { ERR_LEN = w.n };
    -1
}

struct Msg {
    n: usize,
}

impl Msg {
    fn s(&mut self, b: &[u8]) {
        for &c in b {
            if self.n < 256 {
                unsafe { (*core::ptr::addr_of_mut!(ERR))[self.n] = c };
                self.n += 1;
            }
        }
    }
    fn hex(&mut self, v: u32) {
        let d = b"0123456789ABCDEF";
        for k in (0..8).rev() {
            self.s(&[d[((v >> (4 * k)) & 15) as usize]]);
        }
    }
    fn dec(&mut self, v: i32) {
        if v < 0 {
            self.s(b"-");
        }
        let mut x = v.unsigned_abs();
        let mut buf = [0u8; 10];
        let mut i = 10;
        loop {
            i -= 1;
            buf[i] = b'0' + (x % 10) as u8;
            x /= 10;
            if x == 0 {
                break;
            }
        }
        self.s(&buf[i..]);
    }
}

unsafe fn rd_u32(p: u32) -> u32 {
    core::ptr::read_unaligned(p as usize as *const u32)
}

unsafe fn slice<'a>(p: u32, n: u32) -> &'a [u8] {
    core::slice::from_raw_parts(p as usize as *const u8, n as usize)
}

/// The output record writer.
struct Out {
    base: u32,
    pos: u32,
    cap: u32,
    overflow: bool,
}

impl Out {
    fn u8(&mut self, b: u8) {
        if self.pos >= self.cap {
            self.overflow = true;
            return;
        }
        unsafe { *((self.base + self.pos) as usize as *mut u8) = b };
        self.pos += 1;
    }
    fn u32(&mut self, v: u32) {
        for b in v.to_le_bytes() {
            self.u8(b);
        }
    }
    fn bytes(&mut self, p: u32, n: u32) {
        self.u32(n);
        for i in 0..n {
            self.u8(unsafe { *((p + i) as usize as *const u8) });
        }
    }
    fn b(&mut self, v: bool) {
        self.u8(b'b');
        self.u8(v as u8);
    }
    fn i(&mut self, v: i32) {
        self.u8(b'i');
        self.u32(v as u32);
    }
    fn s(&mut self, p: u32, n: u32) {
        self.u8(b's');
        self.bytes(p, n);
    }
    fn c(&mut self, p: u32, n: u32) {
        self.u8(b'c');
        self.u8(n as u8);
        for k in 0..n {
            self.u32(unsafe { rd_u32(p + 4 * k) });
        }
    }
}

/// Generalized UTF-8 of `cp` at `o` (a surrogate gets its 3-byte form, which is ill-formed): the length.
unsafe fn enc(cp: u32, o: u32) -> u32 {
    let w = |i: u32, b: u32| *((o + i) as usize as *mut u8) = b as u8;
    if cp < 0x80 {
        w(0, cp);
        1
    } else if cp < 0x800 {
        w(0, 0xC0 | (cp >> 6));
        w(1, 0x80 | (cp & 0x3F));
        2
    } else if cp < 0x10000 {
        w(0, 0xE0 | (cp >> 12));
        w(1, 0x80 | ((cp >> 6) & 0x3F));
        w(2, 0x80 | (cp & 0x3F));
        3
    } else {
        w(0, 0xF0 | (cp >> 18));
        w(1, 0x80 | ((cp >> 12) & 0x3F));
        w(2, 0x80 | ((cp >> 6) & 0x3F));
        w(3, 0x80 | (cp & 0x3F));
        4
    }
}

/// `op`'s input around `cp`, built at `o`: its length.
unsafe fn build_input(op: &[u8], cp: u32, o: u32) -> u32 {
    let name = core::str::from_utf8(op).unwrap_or("");
    let mut n = 0;
    for p in input_pieces(name) {
        match p {
            Piece::Lit(l) => {
                for &b in l.as_bytes() {
                    *((o + n) as usize as *mut u8) = b;
                    n += 1;
                }
            }
            Piece::C => n += enc(cp, o + n),
        }
    }
    n
}

// ------------------------------------------------------------------------------------------------ the ops
#[derive(Clone, Copy)]
enum Kind {
    Lookup,
    Pred(unsafe extern "C" fn(u32, u32) -> i32),
    Case(u32),
    Tnum,
    Norm(u32),
    IsNorm(u32),
    Strip(u32),
    Split,
    Lines(bool),
    /// the export's raw `i32` (a value or a negative error code), unchecked here: the test pins it
    Raw(unsafe extern "C" fn(u32, u32) -> i32),
    Rank,
}

fn kind(op: &[u8]) -> Option<Kind> {
    Some(match op {
        b"props_word" | b"decimal" | b"ccc" | b"decomp" | b"case_lower" | b"case_upper"
        | b"case_title" | b"case_fold" | b"lower_first" | b"upper_first" | b"is_cased"
        | b"casefix" | b"is_decimal" | b"is_alnum" | b"is_space" | b"is_linebreak" => Kind::Lookup,
        b"isalpha" => Kind::Pred(ucd_isalpha),
        b"isdecimal" => Kind::Pred(ucd_isdecimal),
        b"isdigit" => Kind::Pred(ucd_isdigit),
        b"isnumeric" => Kind::Pred(ucd_isnumeric),
        b"isalnum" => Kind::Pred(ucd_isalnum),
        b"isspace" => Kind::Pred(ucd_isspace),
        b"isupper" | b"upper_ctx" => Kind::Pred(ucd_isupper),
        b"islower" | b"lower_ctx" => Kind::Pred(ucd_islower),
        b"istitle" | b"title_ctx" => Kind::Pred(ucd_istitle),
        b"isprintable" => Kind::Pred(ucd_isprintable),
        b"isidentifier" | b"ident_continue" => Kind::Pred(ucd_isidentifier),
        b"isascii" => Kind::Pred(ucd_isascii),
        b"lower" | b"ci_probe_A" | b"ci_probe_0" | b"sigma_right" => Kind::Case(0),
        b"upper" => Kind::Case(1),
        b"casefold" => Kind::Case(2),
        b"title" | b"cased_probe" => Kind::Case(3),
        b"capitalize" => Kind::Case(4),
        b"swapcase" => Kind::Case(5),
        b"tnum" | b"tnum_ws" => Kind::Tnum,
        b"NFC" => Kind::Norm(0),
        b"NFD" => Kind::Norm(1),
        b"NFKC" => Kind::Norm(2),
        b"NFKD" => Kind::Norm(3),
        b"is_nfc" => Kind::IsNorm(0),
        b"is_nfd" => Kind::IsNorm(1),
        b"is_nfkc" => Kind::IsNorm(2),
        b"is_nfkd" => Kind::IsNorm(3),
        b"strip" => Kind::Strip(0),
        b"lstrip" => Kind::Strip(1),
        b"rstrip" => Kind::Strip(2),
        b"split" => Kind::Split,
        b"splitlines" => Kind::Lines(false),
        b"splitlines_keep" => Kind::Lines(true),
        b"utf8_valid_up_to" => Kind::Raw(ucd_utf8_valid_up_to),
        b"ascii_flag" => Kind::Raw(ucd_ascii_flag),
        b"raw_isalpha" => Kind::Raw(ucd_isalpha),
        b"raw_tnum_len" => Kind::Raw(ucd_tnum_len),
        b"raw_split_count" => Kind::Raw(ucd_split_count),
        b"rank" => Kind::Rank,
        _ => return None,
    })
}

/// The scratch layout inside `tmp` (1 MiB): the built input, the byte output, the code-point buffers.
const T_IN: u32 = 0;
const T_OUT: u32 = 0x1000;
const T_CPS: u32 = 0x4_0000;

/// One per-cp lookup value.
unsafe fn lookup(op: &[u8], cp: u32, tmp: u32, w: &mut Out) -> i32 {
    let buf = tmp + T_CPS;
    let list = |r: i32, w: &mut Out| -> i32 {
        if r < 0 {
            return r;
        }
        w.c(buf, r as u32);
        0
    };
    match op {
        b"props_word" => w.i(ucd_props(cp)),
        b"decimal" => w.i(ucd_decimal(cp)),
        b"ccc" => w.i(ucd_ccc(cp)),
        b"lower_first" => w.i(ucd_lower_first(cp)),
        b"upper_first" => w.i(ucd_upper_first(cp)),
        b"is_cased" => w.b(ucd_is_cased(cp) == 1),
        b"is_decimal" => w.b(ucd_is_decimal(cp) == 1),
        b"is_alnum" => w.b(ucd_is_alnum(cp) == 1),
        b"is_space" => w.b(ucd_is_space(cp) == 1),
        b"is_linebreak" => w.b(ucd_is_linebreak(cp) == 1),
        b"decomp" => {
            let r = ucd_decomp(cp, buf, 32);
            if r < 0 {
                return fail("decomp error", op, cp, r);
            }
            if r == 0 {
                w.u8(b'n');
            } else {
                let short = ucd_decomp(cp, buf + 256, r as u32 - 1);
                if short != ERR_SPACE {
                    return fail("decomp short buffer not ERR_SPACE", op, cp, short);
                }
                w.c(buf, r as u32);
            }
        }
        b"case_lower" | b"case_upper" | b"case_title" | b"case_fold" => {
            let k = match op {
                b"case_lower" => 0,
                b"case_upper" => 1,
                b"case_title" => 2,
                _ => 3,
            };
            let r = ucd_case_full(cp, k, buf, 3);
            if list(r, w) < 0 {
                return fail("case_full error", op, cp, r);
            }
        }
        b"casefix" => {
            let r = ucd_casefix(cp, buf, 8);
            if r < 0 {
                return fail("casefix error", op, cp, r);
            }
            // the native leg and the oracle compare the row SORTED
            let n = r as usize;
            let p = buf as usize as *mut u32;
            for i in 1..n {
                let mut j = i;
                while j > 0 && *p.add(j - 1) > *p.add(j) {
                    core::ptr::swap(p.add(j - 1), p.add(j));
                    j -= 1;
                }
            }
            w.c(buf, n as u32);
        }
        _ => return fail("unknown lookup", op, cp, 0),
    }
    0
}

/// Measure, write, and check that a buffer one unit short is `ERR_SPACE`: the written length.
unsafe fn sized(
    op: &[u8],
    cp: u32,
    measure: i32,
    write: &dyn Fn(u32, u32) -> i32,
    out: u32,
    short_out: u32,
) -> Result<u32, i32> {
    if measure < 0 {
        return Err(fail("measure error", op, cp, measure));
    }
    let n = measure as u32;
    let got = write(out, n);
    if got != measure {
        return Err(fail("write != measure", op, cp, got));
    }
    if n > 0 {
        let s = write(short_out, n - 1);
        if s != ERR_SPACE {
            return Err(fail("short buffer not ERR_SPACE", op, cp, s));
        }
    }
    Ok(n)
}

/// One string-op value on the input `(p, n)`.
unsafe fn string(op: &[u8], k: Kind, p: u32, n: u32, cp: u32, tmp: u32, w: &mut Out) -> i32 {
    let out = tmp + T_OUT;
    let short = tmp + T_OUT + 0x1_0000;
    let cps = tmp + T_CPS;
    let cps2 = tmp + T_CPS + 0x4_0000;
    match k {
        Kind::Pred(f) => {
            let r = f(p, n);
            if !(0..=1).contains(&r) {
                return fail("predicate error", op, cp, r);
            }
            w.b(r == 1);
        }
        Kind::Case(c) => {
            match sized(
                op,
                cp,
                ucd_case_len(c, p, n),
                &|o, cap| ucd_case_into(c, p, n, o, cap),
                out,
                short,
            ) {
                Ok(len) => w.s(out, len),
                Err(e) => return e,
            }
        }
        Kind::Tnum => match sized(
            op,
            cp,
            ucd_tnum_len(p, n),
            &|o, cap| ucd_tnum_into(p, n, o, cap),
            out,
            short,
        ) {
            Ok(len) => w.s(out, len),
            Err(e) => return e,
        },
        Kind::Norm(f) | Kind::IsNorm(f) => {
            let k_len = ucd_nf_scratch_len(f, p, n);
            if k_len < 0 {
                return fail("nf_scratch_len error", op, cp, k_len);
            }
            let m = ucd_nf_cps(f, p, n, cps, k_len as u32);
            if m < 0 {
                return fail("nf_cps error", op, cp, m);
            }
            if k_len > 0 {
                let s = ucd_nf_cps(f, p, n, cps2, k_len as u32 - 1);
                if s != ERR_SPACE {
                    return fail("nf_cps short scratch not ERR_SPACE", op, cp, s);
                }
            }
            if let Kind::IsNorm(_) = k {
                let r = ucd_is_normalized(f, p, n, cps2, k_len as u32);
                if !(0..=1).contains(&r) {
                    return fail("is_normalized error", op, cp, r);
                }
                w.b(r == 1);
            } else {
                let m = m as u32;
                match sized(
                    op,
                    cp,
                    ucd_cps_len_utf8(cps, m),
                    &|o, cap| ucd_put_cps(cps, m, o, cap),
                    out,
                    short,
                ) {
                    Ok(len) => w.s(out, len),
                    Err(e) => return e,
                }
            }
        }
        Kind::Strip(mode) => {
            let r = ucd_strip(mode, p, n, cps);
            if r != 0 {
                return fail("strip error", op, cp, r);
            }
            let (a, z) = (rd_u32(cps), rd_u32(cps + 4));
            w.s(p + a, z - a);
        }
        Kind::Split | Kind::Lines(_) => {
            let lines = !matches!(k, Kind::Split);
            let per = if lines { 3 } else { 2 };
            let cnt = if lines {
                ucd_lines_count(p, n)
            } else {
                ucd_split_count(p, n)
            };
            if cnt < 0 {
                return fail("count error", op, cp, cnt);
            }
            let into = |o: u32, cap: u32| {
                if lines {
                    ucd_lines_into(p, n, o, cap)
                } else {
                    ucd_split_into(p, n, o, cap)
                }
            };
            let got = into(cps, per * cnt as u32);
            if got != cnt {
                return fail("into != count", op, cp, got);
            }
            if cnt > 0 {
                let s = into(cps2, per * cnt as u32 - 1);
                if s != ERR_SPACE {
                    return fail("short ranges not ERR_SPACE", op, cp, s);
                }
            }
            w.u8(b'l');
            w.u32(cnt as u32);
            for i in 0..cnt as u32 {
                let a = rd_u32(cps + 4 * per * i);
                let z = match k {
                    Kind::Lines(true) => rd_u32(cps + 4 * (per * i + 2)),
                    _ => rd_u32(cps + 4 * (per * i + 1)),
                };
                w.bytes(p + a, z - a);
            }
        }
        Kind::Raw(f) => w.i(f(p, n)),
        Kind::Lookup | Kind::Rank => return fail("not a string op", op, cp, 0),
    }
    0
}

/// The corpus at `inp`: `count u32`, then `len u32, bytes` per string. Returns (count, first string address).
unsafe fn corpus(inp: u32) -> (u32, u32) {
    (rd_u32(inp), inp + 4)
}

/// The record of op `(name, nlen)` over `domain` into `(out, cap)`: its length, or -1 (message at `err_ptr`).
#[no_mangle]
pub unsafe extern "C" fn run(
    name: u32,
    nlen: u32,
    domain: u32,
    inp: u32,
    tmp: u32,
    out: u32,
    cap: u32,
) -> i32 {
    let op = slice(name, nlen);
    let Some(k) = kind(op) else {
        return fail("unknown op", op, 0, 0);
    };
    let mut w = Out {
        base: out,
        pos: 0,
        cap,
        overflow: false,
    };
    w.u8(b'O');
    w.u8(nlen as u8);
    w.u8((nlen >> 8) as u8);
    for &b in op {
        w.u8(b);
    }
    w.u8(domain as u8);
    let count_at = w.pos;
    w.u32(0);
    let mut count = 0u32;
    match domain {
        0 | 1 | 3 => {
            let (lo, hi) = if domain == 3 {
                (0xD800, 0xE000)
            } else {
                (0, 0x11_0000)
            };
            for cp in lo..hi {
                if domain == 1 && (0xD800..0xE000).contains(&cp) {
                    continue;
                }
                let r = if let Kind::Lookup = k {
                    lookup(op, cp, tmp, &mut w)
                } else {
                    let n = build_input(op, cp, tmp + T_IN);
                    string(op, k, tmp + T_IN, n, cp, tmp, &mut w)
                };
                if r < 0 {
                    return r;
                }
                count += 1;
            }
        }
        2 => {
            let (n, first) = corpus(inp);
            if let Kind::Rank = k {
                // rank_i = #{j : s_j < s_i}; and cmp(s_i, s_j) == equal iff i == j (the corpus is distinct)
                let mut pi = first;
                for i in 0..n {
                    let (ai, li) = (pi + 4, rd_u32(pi));
                    let mut rank = 0;
                    let mut pj = first;
                    for j in 0..n {
                        let (aj, lj) = (pj + 4, rd_u32(pj));
                        let c = ucd_cmp(aj, lj, ai, li);
                        if !(0..=2).contains(&c) || ((c == 1) != (i == j)) {
                            return fail("cmp", op, i, c);
                        }
                        if c == 0 {
                            rank += 1;
                        }
                        pj = aj + lj;
                    }
                    w.i(rank);
                    count += 1;
                    pi = ai + li;
                }
            } else {
                let mut ps = first;
                for i in 0..n {
                    let (a, l) = (ps + 4, rd_u32(ps));
                    let r = string(op, k, a, l, i, tmp, &mut w);
                    if r < 0 {
                        return r;
                    }
                    count += 1;
                    ps = a + l;
                }
            }
        }
        _ => return fail("bad domain", op, domain, 0),
    }
    if w.overflow {
        return fail("output overflow", op, 0, cap as i32);
    }
    let end = w.pos;
    w.pos = count_at;
    w.u32(count);
    end as i32
}
