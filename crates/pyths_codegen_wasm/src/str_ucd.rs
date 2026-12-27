//! MU3 3.2 (spec `specs/25-09-26-lib-full-unicode-strings`, R-U-W3..R-U-W6, N-6; a `#[path]` child of `str_ops.rs`, so
//! it reads the builder and the common producer): the lowerings of the UCD-reading `str` operations.
//!
//! Each operation is specialised at compile time and tests the view's flag ONCE (`emit_fast`, R-A4-50 / R-A4-56):
//! * flag `== 1`: an IN-KERNEL byte helper over the ASCII class tables (`__s_acase`, `__s_apred`, `__s_ws_strip`,
//!   `__s_ws_fields`), emitted per module only when used (R-A4-57);
//! * otherwise the spliced `pyths_ucd` helper, reached through its placeholder import `pythscribe:crm.ucd_<entry>`
//!   (i32^arity -> i32, resolved by the splicer, plan 3.3). A negative result of one of these is a defect of the
//!   UTF-8 invariant, never a value: a loud trap ([`WasmEmitter::emit_ucd_call`]).
//!
//! `istitle`, `isidentifier` and `splitlines` have no fast arm: the helper's walk is their only path, which N-6 allows
//! (the fast arm is an optimisation that must equal the walk, L-U1b). `translate` and `repr` read the bytes
//! themselves: `__s_translate` walks a pooled constant table (`str_binder::encode_table`), and `__s_repr` calls
//! `ucd_isprintable` on non-ASCII code points only.
//!
//! Sizing (R-U-W6): casing measures with `ucd_case_len`, `translate` and `repr` measure through `produce`'s `dst = 0`
//! pass, and every output goes through `finish_out` (`OutBuf` -> `__strFinish`): no lowering here writes a header, a
//! flag or a `StrView` (R-A4-3, R-A4-51).

use pyths_hir::wasm_analysis::str_binder;
use pyths_syntax::ast::{Expr, Keyword};
use wasm_encoder::{BlockType, Instruction as I, ValType};

use std::sync::OnceLock;

use super::super::str_format::num_key;
use super::super::{FuncContext, Function, WasmEmitter};
use super::{str_fault, OutBuf, StrView, B, H, VIEW_LEN, VIEW_PTR};
use crate::str_view::{emit_str_local_get, mem, StrLocal, FLAG_KNOWN_ASCII, VIEW_FLAG};
use crate::types::WasmType;

/// The placeholder-import key of the UCD entry `ucd_<entry>` in `import_indices`.
pub(crate) fn ucd_key(entry: &str) -> String {
    format!("ucd:{entry}")
}

/// A 128-bit ASCII class: bit `c` set = code point `c` is in the class.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub(crate) struct Class(u64, u64);

const fn ranges(rs: &[(u8, u8)]) -> Class {
    let (mut lo, mut hi) = (0u64, 0u64);
    let mut i = 0;
    while i < rs.len() {
        let mut c = rs[i].0;
        while c <= rs[i].1 {
            if c < 64 {
                lo |= 1 << c;
            } else {
                hi |= 1 << (c - 64);
            }
            c += 1;
        }
        i += 1;
    }
    Class(lo, hi)
}

const fn or(a: Class, b: Class) -> Class {
    Class(a.0 | b.0, a.1 | b.1)
}

const fn not(a: Class) -> Class {
    Class(!a.0, !a.1)
}

const UPPER: Class = ranges(&[(b'A', b'Z')]);
const LOWER: Class = ranges(&[(b'a', b'z')]);
const DIGIT: Class = ranges(&[(b'0', b'9')]);
const ALPHA: Class = or(UPPER, LOWER);
const ALNUM: Class = or(ALPHA, DIGIT);
/// `str.isspace` / the whitespace of `strip()` and `split()` on ASCII (CPython: U+0009..U+000D, U+001C..U+0020).
const SPACE: Class = ranges(&[(9, 13), (28, 32)]);
const PRINT: Class = ranges(&[(32, 126)]);

/// The in-kernel fast arm of a predicate: `(bad, need, empty_true)`: the answer is `false` on any byte of `bad`, else
/// (a byte of `need` was seen, or `empty_true`). Every row equals the table for the 128 ASCII code points (V-U12).
pub(crate) fn ascii_pred(method: &str) -> Option<(Class, Class, bool)> {
    Some(match method {
        "isalpha" => (not(ALPHA), ALPHA, false),
        "isdigit" | "isdecimal" | "isnumeric" => (not(DIGIT), DIGIT, false),
        "isalnum" => (not(ALNUM), ALNUM, false),
        "isspace" => (not(SPACE), SPACE, false),
        "isupper" => (LOWER, UPPER, false),
        "islower" => (UPPER, LOWER, false),
        "isprintable" => (not(PRINT), Class(0, 0), true),
        _ => return None,
    })
}

/// Push `1` iff the byte in local `by` is in `c`; a byte >= 0x80 answers `high` (unreachable on a sound flag: it never
/// aliases an ASCII entry, so a lying flag reads as a wrong answer of the class, not as a silent right one).
fn in_class(b: &mut B<'_>, by: u32, c: Class, high: bool) {
    b.get(by).c(0x80).i(I::I32GeU);
    b.if_r(ValType::I32);
    b.c(i32::from(high));
    b.els();
    b.get(by).c(64).i(I::I32LtU);
    b.if_r(ValType::I64);
    b.c64(c.0 as i64);
    b.els();
    b.c64(c.1 as i64);
    b.end();
    b.get(by)
        .c(63)
        .i(I::I32And)
        .i(I::I64ExtendI32U)
        .i(I::I64ShrU);
    b.c64(1).i(I::I64And).i(I::I32WrapI64);
    b.end();
}

impl WasmEmitter {
    /// Call the spliced `ucd_<entry>` (its arguments on the stack). A negative result is never a value: a trap.
    pub(super) fn emit_ucd_call(&self, entry: &str, tmp: u32, func: &mut Function) -> Option<()> {
        let Some(&f) = self.import_indices.get(&ucd_key(entry)) else {
            self.ice_str(
                &format!("the UCD entry `{entry}` in a module without its placeholder"),
                func,
            );
            return None;
        };
        func.instruction(&I::Call(f));
        func.instruction(&I::LocalTee(tmp));
        func.instruction(&I::I32Const(0));
        func.instruction(&I::I32LtS);
        func.instruction(&I::If(BlockType::Empty));
        func.instruction(&I::Unreachable);
        func.instruction(&I::End);
        func.instruction(&I::LocalGet(tmp));
        Some(())
    }

    /// The receiver into local `v`, its read logged (the converse provenance test), then `ptr` / `len` into `p` / `n`.
    #[allow(clippy::too_many_arguments)]
    fn ucd_recv(
        &self,
        recv: &Expr,
        v: u32,
        p: u32,
        n: u32,
        site: &'static str,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<()> {
        let env = self.str_env();
        self.str_into(recv, v, ctx, func)?;
        let view = emit_str_local_get(&env, &StrLocal { idx: v }, func);
        view.consume(&env, site);
        func.instruction(&I::Drop);
        let mut b = B::new(func);
        b.get(v).ld(VIEW_PTR).set(p);
        b.get(v).ld(VIEW_LEN).set(n);
        Some(())
    }

    /// `s.isalpha()` & co: pushes the i32 answer.
    pub(super) fn emit_ucd_predicate(
        &self,
        recv: &Expr,
        attr: &str,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<()> {
        let d = ctx.str_depth;
        let (t, _) = self.sv_at(ctx, d, func)?;
        ctx.str_depth = d + 1;
        let r = (|| -> Option<()> {
            self.ucd_recv(recv, t[0], t[2], t[3], "ucd-predicate", ctx, func)?;
            let Some(pred) = ascii_pred(attr) else {
                // no fast arm: the helper is the only path
                func.instruction(&I::LocalGet(t[2]));
                func.instruction(&I::LocalGet(t[3]));
                return self.emit_ucd_call(attr, t[4], func);
            };
            self.emit_fast("pred", t[0], t[1], func);
            func.instruction(&I::LocalGet(t[1]));
            func.instruction(&I::If(BlockType::Result(ValType::I32)));
            let h = self.str_helper(H::APred(pred.0, pred.1, pred.2));
            func.instruction(&I::LocalGet(t[2]));
            func.instruction(&I::LocalGet(t[3]));
            func.instruction(&I::Call(h));
            func.instruction(&I::Else);
            func.instruction(&I::LocalGet(t[2]));
            func.instruction(&I::LocalGet(t[3]));
            self.emit_ucd_call(attr, t[4], func)?;
            func.instruction(&I::End);
            Some(())
        })();
        ctx.str_depth = d;
        r
    }

    /// `s.lower()` & co: exact sizing (R-U-W6). ASCII output has the input's length; otherwise `ucd_case_len` measures.
    pub(super) fn emit_ucd_case(
        &self,
        recv: &Expr,
        attr: &str,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<StrView> {
        let op = str_binder::case_op(attr)?;
        let env = self.str_env();
        let d = ctx.str_depth;
        let (t, _) = self.sv_at(ctx, d, func)?;
        ctx.str_depth = d + 1;
        let r = (|| -> Option<StrView> {
            self.ucd_recv(recv, t[0], t[2], t[3], "ucd-case", ctx, func)?;
            self.emit_fast("case", t[0], t[1], func);
            if str_fault("ucd_byte_case") {
                // V-U11: the resurrected `emit_string_case`, the byte loop on every buffer
                func.instruction(&I::I32Const(1));
                func.instruction(&I::LocalSet(t[1]));
            }
            func.instruction(&I::LocalGet(t[1]));
            func.instruction(&I::If(BlockType::Result(ValType::I32)));
            let fast = {
                func.instruction(&I::LocalGet(t[3]));
                func.instruction(&I::LocalSet(t[4]));
                let buf = OutBuf::alloc(&env, t[4], t[5], func);
                let h = self.str_helper(H::ACase);
                let (src, n) = (t[2], t[3]);
                let write = move |f: &mut Function, p: u32| {
                    f.instruction(&I::LocalGet(p));
                    f.instruction(&I::LocalGet(src));
                    f.instruction(&I::LocalGet(n));
                    f.instruction(&I::I32Const(op));
                    f.instruction(&I::Call(h));
                };
                self.finish_out("case", buf, &write, t[4], t[6], Some(t[0]), func)
            };
            func.instruction(&I::Else);
            func.instruction(&I::I32Const(op));
            func.instruction(&I::LocalGet(t[2]));
            func.instruction(&I::LocalGet(t[3]));
            self.emit_ucd_call("case_len", t[7], func)?;
            func.instruction(&I::LocalSet(t[4]));
            let walk = {
                let Some(&into) = self.import_indices.get(&ucd_key("case_into")) else {
                    self.ice_str("`ucd_case_into` without its placeholder", func);
                    return None;
                };
                let buf = OutBuf::alloc(&env, t[4], t[5], func);
                let (src, n, out_n) = (t[2], t[3], t[4]);
                let write = move |f: &mut Function, p: u32| {
                    f.instruction(&I::I32Const(op));
                    f.instruction(&I::LocalGet(src));
                    f.instruction(&I::LocalGet(n));
                    f.instruction(&I::LocalGet(p));
                    f.instruction(&I::LocalGet(out_n));
                    f.instruction(&I::Call(into));
                    // the write pass must produce exactly what the measuring pass said (R-U-W6)
                    f.instruction(&I::LocalGet(out_n));
                    f.instruction(&I::I32Ne);
                    f.instruction(&I::If(BlockType::Empty));
                    f.instruction(&I::Unreachable);
                    f.instruction(&I::End);
                };
                self.finish_out("case", buf, &write, t[4], t[6], Some(t[0]), func)
            };
            func.instruction(&I::End);
            Some(StrView::merge(fast, walk))
        })();
        ctx.str_depth = d;
        r
    }

    /// `s.strip()` / `lstrip()` / `rstrip()` (no argument, or `None`).
    pub(super) fn emit_ucd_strip(
        &self,
        recv: &Expr,
        attr: &str,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<StrView> {
        let mode = match attr {
            "lstrip" => 1,
            "rstrip" => 2,
            _ => 0,
        };
        let d = ctx.str_depth;
        let (t, l) = self.sv_at(ctx, d, func)?;
        ctx.str_depth = d + 1;
        let r = (|| -> Option<StrView> {
            self.ucd_recv(recv, t[0], t[2], t[3], "ucd-strip", ctx, func)?;
            self.emit_fast("ws", t[0], t[1], func);
            func.instruction(&I::LocalGet(t[1]));
            func.instruction(&I::If(BlockType::Empty));
            let h = self.str_helper(H::WsStrip);
            B::new(func).get(t[2]).get(t[3]).c(mode).call(h).set(l[0]);
            func.instruction(&I::Else);
            // `ucd_strip` writes `[start, end)` as two u32 slots at a 4-aligned scratch
            B::new(func)
                .align8()
                .c(8)
                .call(self.alloc_func_idx)
                .set(t[6])
                .c(mode)
                .get(t[2])
                .get(t[3])
                .get(t[6]);
            self.emit_ucd_call("strip", t[7], func)?;
            func.instruction(&I::Drop);
            let mut b = B::new(func);
            b.get(t[6]).ld(0).i(I::I64ExtendI32U).c64(32).i(I::I64Shl);
            b.get(t[6]).ld(4).i(I::I64ExtendI32U).i(I::I64Or).set(l[0]);
            func.instruction(&I::End);
            let mut b = B::new(func);
            b.get(l[0]).c64(32).i(I::I64ShrU).i(I::I32WrapI64).set(t[8]);
            b.get(l[0]).i(I::I32WrapI64).set(t[9]);
            Some(self.finish_range("strip", t[0], t[8], t[9], t[4], t[5], func))
        })();
        ctx.str_depth = d;
        r
    }

    /// Append the exact fields `[j, to)` of the `(start, end)` pairs at local `pairs` to the list, `stride` bytes per
    /// field, `end_off` the slot of the field's end.
    #[allow(clippy::too_many_arguments)]
    fn emit_fields_loop(
        &self,
        view: u32,
        pairs: u32,
        j: u32,
        to: u32,
        stride: i32,
        end_slot: &dyn Fn(&mut Function, u32),
        rec: u32,
        lo: u32,
        hi: u32,
        n_l: u32,
        p_l: u32,
        into: u32,
        app: u32,
        func: &mut Function,
    ) {
        func.instruction(&I::Block(BlockType::Empty));
        func.instruction(&I::Loop(BlockType::Empty));
        B::new(func).get(j).get(to).i(I::I32GeU).i(I::BrIf(1));
        B::new(func)
            .get(pairs)
            .get(j)
            .c(stride)
            .i(I::I32Mul)
            .i(I::I32Add)
            .tee(rec)
            .ld(0)
            .set(lo);
        end_slot(func, rec);
        func.instruction(&I::LocalSet(hi));
        self.emit_list_part(view, lo, hi, n_l, p_l, into, app, func);
        B::new(func).inc(j).i(I::Br(0));
        func.instruction(&I::End);
        func.instruction(&I::End);
    }

    /// `s.split()` / `s.rsplit()` (no `sep`, or `None`), `maxsplit` at CPython's rule: a split keeps the rest of the
    /// string as the last field (its trailing whitespace included), a rsplit keeps the head as the first field.
    pub(super) fn emit_ucd_split(
        &self,
        recv: &Expr,
        attr: &str,
        maxsplit: Option<&Expr>,
        into: u32,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<()> {
        let rev = attr == "rsplit";
        let d = ctx.str_depth;
        let (t, l) = self.sv_at(ctx, d, func)?;
        ctx.str_depth = d + 1;
        let r = (|| -> Option<()> {
            self.ucd_recv(recv, t[0], t[2], t[3], "ucd-split", ctx, func)?;
            let given = self.int_into(maxsplit, l[0], ctx, func)?;
            if !given || str_fault("str_maxsplit_dropped") {
                func.instruction(&I::I64Const(-1));
                func.instruction(&I::LocalSet(l[0]));
            }
            self.emit_fast("ws", t[0], t[1], func);
            let fields = self.str_helper(H::WsFields);
            // t4 = the field count; t5 = the (start, end) pairs (two u32 slots each)
            func.instruction(&I::LocalGet(t[1]));
            func.instruction(&I::If(BlockType::Empty));
            B::new(func).get(t[2]).get(t[3]).c(0).call(fields).set(t[4]);
            func.instruction(&I::Else);
            B::new(func).get(t[2]).get(t[3]);
            self.emit_ucd_call("split_count", t[7], func)?;
            func.instruction(&I::LocalSet(t[4]));
            func.instruction(&I::End);
            B::new(func).align8();
            // #625: the field-table size `count * 8` through the size guard (the count of a long str can
            // pass 2**32 / 8, and the i32 product would wrap)
            crate::emit::emit_sized_bytes(self.ovf_global_idx, t[4], 8, 0, func);
            B::new(func).call(self.alloc_func_idx).set(t[5]);
            func.instruction(&I::LocalGet(t[1]));
            func.instruction(&I::If(BlockType::Empty));
            B::new(func)
                .get(t[2])
                .get(t[3])
                .get(t[5])
                .call(fields)
                .i(I::Drop);
            func.instruction(&I::Else);
            B::new(func)
                .get(t[2])
                .get(t[3])
                .get(t[5])
                .get(t[4])
                .c(2)
                .i(I::I32Mul);
            self.emit_ucd_call("split_into", t[7], func)?;
            func.instruction(&I::Drop);
            func.instruction(&I::End);
            let (j, to, lo, hi) = (t[6], t[7], t[8], t[9]);
            let new = self.str_helper(H::ListNew);
            let app = self.str_helper(H::ListAppend);
            let mut b = B::new(func);
            b.c(4).call(new).set(into);
            // limited = 0 <= maxsplit < count
            b.get(l[0]).c64(0).i(I::I64GeS);
            b.get(l[0]).get(t[4]).i(I::I64ExtendI32U).i(I::I64LtS);
            b.i(I::I32And).set(t[1]);
            if rev {
                // from = limited ? count - maxsplit : 0; the head [0, end of field from - 1) comes first
                b.get(t[4])
                    .get(l[0])
                    .i(I::I32WrapI64)
                    .i(I::I32Sub)
                    .c(0)
                    .get(t[1])
                    .i(I::Select)
                    .set(j);
                b.get(t[4]).set(to);
                func.instruction(&I::LocalGet(t[1]));
                func.instruction(&I::If(BlockType::Empty));
                let mut b = B::new(func);
                b.c(0).set(lo);
                b.get(t[5])
                    .get(j)
                    .c(8)
                    .i(I::I32Mul)
                    .i(I::I32Add)
                    .c(4)
                    .i(I::I32Sub)
                    .ld(0)
                    .set(hi);
                self.emit_list_part(t[0], lo, hi, t[10], t[11], into, app, func);
                func.instruction(&I::End);
            } else {
                // to = limited ? maxsplit : count
                b.c(0).set(j);
                b.get(l[0])
                    .i(I::I32WrapI64)
                    .get(t[4])
                    .get(t[1])
                    .i(I::Select)
                    .set(to);
            }
            let end_of = |f: &mut Function, rec: u32| {
                B::new(f).get(rec).ld(4);
            };
            self.emit_fields_loop(
                t[0], t[5], j, to, 8, &end_of, t[4], lo, hi, t[10], t[11], into, app, func,
            );
            if !rev {
                // the remainder: from the start of field `maxsplit` to the end of the string
                func.instruction(&I::LocalGet(t[1]));
                func.instruction(&I::If(BlockType::Empty));
                B::new(func)
                    .get(t[5])
                    .get(to)
                    .c(8)
                    .i(I::I32Mul)
                    .i(I::I32Add)
                    .ld(0)
                    .set(lo)
                    .get(t[3])
                    .set(hi);
                self.emit_list_part(t[0], lo, hi, t[10], t[11], into, app, func);
                func.instruction(&I::End);
            }
            Some(())
        })();
        ctx.str_depth = d;
        r
    }

    /// `s.splitlines([keepends])`.
    pub(super) fn emit_ucd_splitlines(
        &self,
        recv: &Expr,
        args: &[Expr],
        kwargs: &[Keyword],
        into: u32,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<()> {
        let bound = str_binder::bind("splitlines", args, kwargs, str_binder::lowering_faults());
        let Ok(bound) = bound else {
            self.ice_str("a `splitlines` the binder refuses", func);
            return None;
        };
        let d = ctx.str_depth;
        let (t, l) = self.sv_at(ctx, d, func)?;
        ctx.str_depth = d + 1;
        let r = (|| -> Option<()> {
            self.ucd_recv(recv, t[0], t[2], t[3], "ucd-lines", ctx, func)?;
            self.int_into(bound.get("keepends"), l[0], ctx, func)?;
            B::new(func).get(t[2]).get(t[3]);
            self.emit_ucd_call("lines_count", t[7], func)?;
            func.instruction(&I::LocalSet(t[4]));
            B::new(func).align8();
            // #625: the field-table size `count * 12` through the size guard (the count of a long str can
            // pass 2**32 / 12, and the i32 product would wrap)
            crate::emit::emit_sized_bytes(self.ovf_global_idx, t[4], 12, 0, func);
            B::new(func)
                .call(self.alloc_func_idx)
                .set(t[5])
                .get(t[2])
                .get(t[3])
                .get(t[5])
                .get(t[4])
                .c(3)
                .i(I::I32Mul);
            self.emit_ucd_call("lines_into", t[7], func)?;
            func.instruction(&I::Drop);
            let new = self.str_helper(H::ListNew);
            let app = self.str_helper(H::ListAppend);
            B::new(func).c(4).call(new).set(into).c(0).set(t[6]);
            // `(start, end, end_with_eol)`: keepends takes the third slot
            let keep = l[0];
            let end_of = move |f: &mut Function, rec: u32| {
                let mut b = B::new(f);
                b.get(rec).ld(8).get(rec).ld(4);
                b.get(keep).c64(0).i(I::I64Ne).i(I::Select);
            };
            self.emit_fields_loop(
                t[0], t[5], t[6], t[4], 12, &end_of, t[7], t[8], t[9], t[10], t[11], into, app,
                func,
            );
            Some(())
        })();
        ctx.str_depth = d;
        r
    }

    /// `s.translate(str.maketrans(...))`: the constant table is a pooled literal (U-4's limit); `produce` measures and
    /// writes (R-U-W6: a value may be longer or shorter than its key, or delete it).
    pub(super) fn emit_ucd_translate(
        &self,
        recv: &Expr,
        table: &Expr,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<StrView> {
        let enc = str_binder::trans_table(table).and_then(|t| str_binder::encode_table(&t));
        let Ok(enc) = enc else {
            self.ice_str("a `translate` table the admission refuses", func);
            return None;
        };
        let Some(&off) = self.string_dedup.get(enc.as_str()) else {
            self.ice_str("a `translate` table missing from the data section", func);
            return None;
        };
        let (ptr, len) = ((off + 4) as i32, enc.len() as i32);
        let d = ctx.str_depth;
        let (t, l) = self.sv_at(ctx, d, func)?;
        ctx.str_depth = d + 1;
        let r = (|| -> Option<StrView> {
            self.ucd_recv(recv, t[0], t[2], t[3], "ucd-translate", ctx, func)?;
            let h = self.str_helper(H::Translate);
            let s = t[0];
            let args = move |f: &mut Function| {
                f.instruction(&I::LocalGet(s));
                f.instruction(&I::I32Const(ptr));
                f.instruction(&I::I32Const(len));
            };
            Some(self.produce(
                "translate",
                h,
                &args,
                t[4],
                t[5],
                t[6],
                l[3],
                Some(t[0]),
                func,
            ))
        })();
        ctx.str_depth = d;
        r
    }

    /// `repr(s)` / `{s!r}` of the str in local `view_l`, through `produce`.
    #[allow(clippy::too_many_arguments)]
    pub(in crate::emit) fn emit_ucd_repr(
        &self,
        view_l: u32,
        n_l: u32,
        p_l: u32,
        tmp_l: u32,
        m64: u32,
        func: &mut Function,
    ) -> StrView {
        let h = self.str_helper(H::Repr);
        let args = move |f: &mut Function| {
            f.instruction(&I::LocalGet(view_l));
        };
        self.produce("repr", h, &args, n_l, p_l, tmp_l, m64, Some(view_l), func)
    }

    /// The body of an MU3 helper.
    pub(super) fn ucd_helper_body(&self, h: H) -> Function {
        use ValType::{I32 as A, I64 as L};
        match h {
            // __s_acase(dst, src, n, op): the ASCII case map (op = the blob's selector); output length = n
            H::ACase => {
                let (dst, src, n, op, i, by, prev, letter) = (0, 1, 2, 3, 4, 5, 6, 7);
                let mut f = Function::new(vec![(4, A)]);
                let mut b = B::new(&mut f);
                let brk = b.blk();
                let top = b.lp();
                b.get(i).get(n).i(I::I32GeU).br_if(brk);
                b.get(src).get(i).i(I::I32Add).ld8().set(by);
                // letter = (b | 0x20) - 'a' < 26
                b.get(by)
                    .c(0x20)
                    .i(I::I32Or)
                    .c(0x61)
                    .i(I::I32Sub)
                    .c(26)
                    .i(I::I32LtU)
                    .set(letter);
                b.get(letter);
                b.if_();
                // want-upper: op 1 | (op 3 & !prev) | (op 4 & i == 0) | (op 5 & lower-case input)
                b.get(op).c(1).i(I::I32Eq);
                b.get(op)
                    .c(3)
                    .i(I::I32Eq)
                    .get(prev)
                    .i(I::I32Eqz)
                    .i(I::I32And)
                    .i(I::I32Or);
                b.get(op)
                    .c(4)
                    .i(I::I32Eq)
                    .get(i)
                    .i(I::I32Eqz)
                    .i(I::I32And)
                    .i(I::I32Or);
                b.get(op)
                    .c(5)
                    .i(I::I32Eq)
                    .get(by)
                    .c(0x61)
                    .i(I::I32GeU)
                    .i(I::I32And)
                    .i(I::I32Or);
                b.if_r(A);
                b.get(by).c(!0x20).i(I::I32And);
                b.els();
                b.get(by).c(0x20).i(I::I32Or);
                b.end();
                b.set(by);
                if str_fault("ucd_wrong_ascii_entry") {
                    // V-U12: the fast path maps 'I' to a wrong entry under `lower`
                    b.get(by).c(b'i' as i32).i(I::I32Eq);
                    b.get(op).i(I::I32Eqz).i(I::I32And);
                    b.if_();
                    b.c(b'j' as i32).set(by);
                    b.end();
                }
                b.end();
                b.get(letter).set(prev);
                b.get(dst).get(i).i(I::I32Add).get(by).st8();
                b.inc(i).br(top);
                b.end().end();
                b.i(I::End);
                f
            }
            // __s_apred(p, n) -> i32: the class test of one predicate (`ascii_pred`)
            H::APred(bad, need, empty) => {
                let (p, n, i, by, found) = (0, 1, 2, 3, 4);
                let mut f = Function::new(vec![(3, A)]);
                let mut b = B::new(&mut f);
                b.c(i32::from(empty)).set(found);
                let brk = b.blk();
                let top = b.lp();
                b.get(i).get(n).i(I::I32GeU).br_if(brk);
                b.get(p).get(i).i(I::I32Add).ld8().set(by);
                in_class(&mut b, by, bad, true);
                b.if_();
                b.c(0).i(I::Return);
                b.end();
                in_class(&mut b, by, need, false);
                b.get(found).i(I::I32Or).set(found);
                b.inc(i).br(top);
                b.end().end();
                b.get(found).i(I::End);
                f
            }
            // __s_ws_strip(p, n, mode) -> (start << 32) | end, in bytes (mode: the blob's selector)
            H::WsStrip => {
                let (p, n, mode, a, z, by) = (0, 1, 2, 3, 4, 5);
                let mut f = Function::new(vec![(3, A)]);
                let mut b = B::new(&mut f);
                b.get(n).set(z);
                b.get(mode).c(2).i(I::I32Ne);
                b.if_();
                let brk = b.blk();
                let top = b.lp();
                b.get(a).get(z).i(I::I32GeU).br_if(brk);
                b.get(p).get(a).i(I::I32Add).ld8().set(by);
                in_class(&mut b, by, SPACE, false);
                b.i(I::I32Eqz).br_if(brk);
                b.inc(a).br(top);
                b.end().end();
                b.end();
                b.get(mode).c(1).i(I::I32Ne);
                b.if_();
                let brk = b.blk();
                let top = b.lp();
                b.get(z).get(a).i(I::I32LeU).br_if(brk);
                b.get(p).get(z).i(I::I32Add).c(1).i(I::I32Sub).ld8().set(by);
                in_class(&mut b, by, SPACE, false);
                b.i(I::I32Eqz).br_if(brk);
                b.get(z).c(1).i(I::I32Sub).set(z);
                b.br(top);
                b.end().end();
                b.end();
                b.get(a).i(I::I64ExtendI32U).c64(32).i(I::I64Shl);
                b.get(z).i(I::I64ExtendI32U).i(I::I64Or).i(I::End);
                f
            }
            // __s_ws_fields(p, n, o) -> the count of whitespace-separated fields; `o != 0` writes each as two u32
            // (`[start, end)` in bytes), the layout of `ucd_split_into`
            H::WsFields => {
                let (p, n, o, i, by, k, start) = (0, 1, 2, 3, 4, 5, 6);
                let mut f = Function::new(vec![(4, A)]);
                let mut b = B::new(&mut f);
                let done = b.blk();
                let top = b.lp();
                // skip whitespace
                let skip = b.blk();
                let sk = b.lp();
                b.get(i).get(n).i(I::I32GeU).br_if(done);
                b.get(p).get(i).i(I::I32Add).ld8().set(by);
                in_class(&mut b, by, SPACE, false);
                b.i(I::I32Eqz).br_if(skip);
                b.inc(i).br(sk);
                b.end().end();
                b.get(i).set(start);
                // the field
                let fld = b.blk();
                let fl = b.lp();
                b.get(i).get(n).i(I::I32GeU).br_if(fld);
                b.get(p).get(i).i(I::I32Add).ld8().set(by);
                in_class(&mut b, by, SPACE, false);
                b.br_if(fld);
                b.inc(i).br(fl);
                b.end().end();
                b.get(o);
                b.if_();
                b.get(o)
                    .get(k)
                    .c(8)
                    .i(I::I32Mul)
                    .i(I::I32Add)
                    .get(start)
                    .st(0);
                b.get(o).get(k).c(8).i(I::I32Mul).i(I::I32Add).get(i).st(4);
                b.end();
                b.inc(k).br(top);
                b.end().end();
                b.get(k).i(I::End);
                f
            }
            // __s_translate(dst, v, tbl, tn) -> i64 bytes: each code point of `v` replaced per the pooled table
            // (`str_binder::encode_table`), unmapped ones copied; `dst = 0` measures
            H::Translate => {
                let (dst, v, tbl, tn) = (0, 1, 2, 3);
                let (p, n, i, w, by, t, kw, c, j, hit, src) =
                    (4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14);
                let out = 15;
                let mut f = Function::new(vec![(11, A), (1, L)]);
                let mut b = B::new(&mut f);
                b.get(v).ld(VIEW_PTR).set(p);
                b.get(v).ld(VIEW_LEN).set(n);
                let brk = b.blk();
                let top = b.lp();
                b.get(i).get(n).i(I::I32GeU).br_if(brk);
                b.get(p).get(i).i(I::I32Add).ld8().set(by);
                b.width(by).set(w);
                b.c(0).set(t).c(0).set(hit);
                let sb = b.blk();
                let st = b.lp();
                b.get(t).get(tn).i(I::I32GeU).br_if(sb);
                b.get(tbl).get(t).i(I::I32Add).ld8().set(by);
                b.width(by).set(kw);
                b.get(tbl)
                    .get(t)
                    .i(I::I32Add)
                    .get(kw)
                    .i(I::I32Add)
                    .ld8()
                    .c(1)
                    .i(I::I32Sub)
                    .set(c);
                b.get(kw).get(w).i(I::I32Eq);
                b.if_();
                b.c(0).set(j);
                let cb = b.blk();
                let ct = b.lp();
                b.get(j).get(w).i(I::I32GeU).br_if(cb);
                b.get(p).get(i).i(I::I32Add).get(j).i(I::I32Add).ld8();
                b.get(tbl).get(t).i(I::I32Add).get(j).i(I::I32Add).ld8();
                b.i(I::I32Ne);
                b.if_();
                b.c(-1).set(j);
                b.br(cb);
                b.end();
                b.inc(j).br(ct);
                b.end().end();
                b.get(j).c(0).i(I::I32GeS);
                b.if_();
                b.get(tbl)
                    .get(t)
                    .i(I::I32Add)
                    .get(kw)
                    .i(I::I32Add)
                    .c(1)
                    .i(I::I32Add)
                    .set(src);
                b.copy_if(dst, Some(out), None, src, c);
                b.get(out).get(c).i(I::I64ExtendI32U).i(I::I64Add).set(out);
                b.c(1).set(hit);
                b.br(sb);
                b.end();
                b.end();
                b.get(t)
                    .get(kw)
                    .i(I::I32Add)
                    .c(1)
                    .i(I::I32Add)
                    .get(c)
                    .i(I::I32Add)
                    .set(t);
                b.br(st);
                b.end().end();
                b.get(hit).i(I::I32Eqz);
                b.if_();
                b.get(p).get(i).i(I::I32Add).set(src);
                b.copy_if(dst, Some(out), None, src, w);
                b.get(out).get(w).i(I::I64ExtendI32U).i(I::I64Add).set(out);
                b.end();
                b.get(i).get(w).i(I::I32Add).set(i);
                b.br(top);
                b.end().end();
                if str_fault("ucd_translate_fixed_width") {
                    // V-U11: the output sized as the input length, whatever the table maps
                    b.get(dst).i(I::I32Eqz);
                    b.if_();
                    b.get(n).i(I::I64ExtendI32U).i(I::Return);
                    b.end();
                }
                b.get(out).i(I::End);
                f
            }
            H::Repr => self.repr_body(),
            _ => unreachable!("not a Unicode-database helper"),
        }
    }

    /// `__s_repr(dst, v) -> i64` (CPython `unicode_repr`, the two-pass form: `dst = 0` measures).
    fn repr_body(&self) -> Function {
        use ValType::{I32 as A, I64 as L};
        let (dst, v) = (0, 1);
        let (p, n, i, by, q, w, cp, k, sh, tmp) = (2, 3, 4, 5, 6, 7, 8, 9, 10, 11);
        let out = 12;
        let print = self
            .import_indices
            .get(&ucd_key("isprintable"))
            .copied()
            .unwrap_or(0);
        let mut f = Function::new(vec![(10, A), (1, L)]);
        let mut b = B::new(&mut f);
        // one output byte: the value on the stack goes to `tmp`, stored when writing
        fn put(b: &mut B<'_>, dst: u32, out: u32, tmp: u32) {
            b.set(tmp);
            b.get(dst);
            b.if_();
            b.get(dst)
                .get(out)
                .i(I::I32WrapI64)
                .i(I::I32Add)
                .get(tmp)
                .st8();
            b.end();
            b.get(out).c64(1).i(I::I64Add).set(out);
        }
        b.get(v).ld(VIEW_PTR).set(p);
        b.get(v).ld(VIEW_LEN).set(n);
        // the quote: a double quote only when the string holds ' and no " (CPython)
        b.c(0x27).set(q);
        let brk = b.blk();
        let top = b.lp();
        b.get(i).get(n).i(I::I32GeU).br_if(brk);
        b.get(p).get(i).i(I::I32Add).ld8().set(by);
        b.get(by).c(0x22).i(I::I32Eq);
        b.if_();
        b.c(0x27).set(q);
        b.br(brk);
        b.end();
        b.get(by).c(0x27).i(I::I32Eq);
        b.if_();
        b.c(0x22).set(q);
        b.end();
        b.inc(i).br(top);
        b.end().end();
        b.get(q);
        put(&mut b, dst, out, tmp);
        b.c(0).set(i);
        let brk = b.blk();
        let top = b.lp();
        b.get(i).get(n).i(I::I32GeU).br_if(brk);
        b.get(p).get(i).i(I::I32Add).ld8().set(by);
        b.width(by).set(w);
        // k = the escape letter (0 = none)
        b.c(0).set(k);
        for (ch, esc) in [(10, b'n'), (13, b'r'), (9, b't')] {
            b.get(by).c(ch).i(I::I32Eq);
            b.if_();
            b.c(esc as i32).set(k);
            b.end();
        }
        b.get(by)
            .c(0x5c)
            .i(I::I32Eq)
            .get(by)
            .get(q)
            .i(I::I32Eq)
            .i(I::I32Or);
        b.if_();
        b.get(by).set(k);
        b.end();
        b.get(k);
        b.if_();
        b.c(0x5c);
        put(&mut b, dst, out, tmp);
        b.get(k);
        put(&mut b, dst, out, tmp);
        b.get(i).c(1).i(I::I32Add).set(i);
        b.br(top);
        b.end();
        // the printable test: a table read only off the ASCII range
        b.get(by).c(0x80).i(I::I32LtU);
        b.if_r(A);
        b.get(by)
            .c(0x20)
            .i(I::I32GeU)
            .get(by)
            .c(0x7f)
            .i(I::I32Ne)
            .i(I::I32And);
        b.els();
        b.get(p).get(i).i(I::I32Add).get(w).call(print).tee(tmp);
        b.c(0).i(I::I32LtS);
        b.if_();
        b.i(I::Unreachable);
        b.end();
        b.get(tmp);
        b.end();
        b.if_();
        b.get(p).get(i).i(I::I32Add).set(tmp);
        b.copy_if(dst, Some(out), None, tmp, w);
        b.get(out).get(w).i(I::I64ExtendI32U).i(I::I64Add).set(out);
        b.get(i).get(w).i(I::I32Add).set(i);
        b.br(top);
        b.end();
        // the code point (a view holds valid UTF-8, R-A4-1)
        b.get(by).c(0xE0).i(I::I32LtU);
        b.if_r(A);
        b.get(by).c(0x1F).i(I::I32And);
        b.els();
        b.get(by).c(0xF0).i(I::I32LtU);
        b.if_r(A);
        b.get(by).c(0x0F).i(I::I32And);
        b.els();
        b.get(by).c(0x07).i(I::I32And);
        b.end();
        b.end();
        b.set(cp);
        b.get(by).c(0x80).i(I::I32LtU);
        b.if_();
        b.get(by).set(cp);
        b.end();
        b.c(1).set(k);
        let cb = b.blk();
        let ct = b.lp();
        b.get(k).get(w).i(I::I32GeU).br_if(cb);
        b.get(cp).c(6).i(I::I32Shl);
        b.get(p)
            .get(i)
            .i(I::I32Add)
            .get(k)
            .i(I::I32Add)
            .ld8()
            .c(0x3F)
            .i(I::I32And);
        b.i(I::I32Or).set(cp);
        b.inc(k).br(ct);
        b.end().end();
        // \xNN, \uNNNN, \UNNNNNNNN
        b.c(0x5c);
        put(&mut b, dst, out, tmp);
        b.c(b'u' as i32)
            .c(b'U' as i32)
            .get(cp)
            .c(0x10000)
            .i(I::I32LtU)
            .i(I::Select);
        b.c(b'x' as i32).get(cp).c(0x100).i(I::I32GeU).i(I::Select);
        put(&mut b, dst, out, tmp);
        b.c(12).c(28).get(cp).c(0x10000).i(I::I32LtU).i(I::Select);
        b.c(4).get(cp).c(0x100).i(I::I32GeU).i(I::Select);
        b.set(sh);
        let cb = b.blk();
        let ct = b.lp();
        b.get(sh).c(0).i(I::I32LtS).br_if(cb);
        b.get(cp).get(sh).i(I::I32ShrU).c(15).i(I::I32And).set(k);
        // '0'..'9', 'a'..'f'
        b.get(k).c(0x57).i(I::I32Add).get(k).c(0x30).i(I::I32Add);
        b.get(k).c(10).i(I::I32GeU).i(I::Select);
        put(&mut b, dst, out, tmp);
        b.get(sh).c(4).i(I::I32Sub).set(sh);
        b.br(ct);
        b.end().end();
        b.get(i).get(w).i(I::I32Add).set(i);
        b.br(top);
        b.end().end();
        b.get(q);
        put(&mut b, dst, out, tmp);
        b.get(out).i(I::End);
        f
    }
}

/// Every constant `translate` table of a body, encoded (the pool must hold them).
pub(crate) fn translate_tables(body: &[pyths_syntax::ast::Stmt]) -> Vec<String> {
    use pyths_syntax::ast::ExprKind;
    let mut out = vec![];
    pyths_syntax::walk::walk_body_exprs(body, &mut |e| {
        if let ExprKind::Call { func, args, .. } = &e.kind {
            if let (ExprKind::Attribute { attr, .. }, [a]) = (&func.kind, args.as_slice()) {
                if attr == "translate" {
                    if let Ok(t) =
                        str_binder::trans_table(a).and_then(|t| str_binder::encode_table(&t))
                    {
                        out.push(t);
                    }
                }
            }
        }
    });
    out
}

// ======================================================================== E9: `int(s)` / `float(s)`
//  `int(s)` / `int(s, base)` / `float(s)` of a `str` value in an ENGINE kernel (the typed str checker admits the
//  forms only there, `str_subset.rs`).
//
//  CPython 3.14.7 decides each step here:
//  * `Objects/longobject.c:long_new_impl`: the base is read with `PyNumber_AsSsize_t(obase, NULL)` (clamped) and
//    checked before anything else; the codec checks it first too (status -2), so a base outside `[0, 36]` is
//    passed as 99 (any invalid base).
//  * `Objects/unicodeobject.c:_PyUnicode_TransformDecimalAndSpaceToASCII`: an ASCII str is used as it is (the view's
//    flag); otherwise every code point < 127 is kept, an `isspace` one becomes `' '`, a decimal digit its ASCII
//    digit, anything else `'?'` and the text is cut right after it. The helper `__s_tnum` is that loop; its class
//    table comes, at compile time, from `pyths_ucd::UCD.transform_numeric` (the pinned Unicode 16.0.0 tables of
//    CPython 3.14.7), except the code points whose answer differs between the supported interpreters
//    ([`DIVERGENT`], the committed per-minor lists): those are refused loudly (channel O), never answered.
//  * the grammar and the value: the NUM unit's `num_parse_int` / `num_parse_float` (`pyths_numtext::parse`, the
//    ports of `PyLong_FromString` / `long_from_string_base` and of `_Py_string_to_number_with_underscores` /
//    `float_from_string_inner` / `_Py_dg_strtod` / `_Py_parse_inf_or_nan`).
//  * `long_from_string_base`'s digit limit: past `_PY_LONG_MAX_STR_DIGITS_THRESHOLD` (640) digits CPython's answer
//    depends on `sys.get_int_max_str_digits()`, host state a kernel cannot read: a valid literal whose (transformed)
//    text is longer than 640 bytes is refused loudly (channel O; the text length bounds the digit count from above,
//    so this over-refuses, never under-refuses).
//
//  Outcomes: a value; CPython's `ValueError` through channel E (`emit_raise_code`: the kernel's own `try` sees it,
//  and an uncaught one is CPython's own exception for the row, the pip replay); or channel O (`__ovf = 1`, the row
//  refused `output-int64-overflow`, which no `except` can catch): a valid literal outside int64, the digit limit, a
//  divergent code point.

/// `_PY_LONG_MAX_STR_DIGITS_THRESHOLD` (`Include/internal/pycore_long.h`).
pub(crate) const MAX_STR_DIGITS_THRESHOLD: i32 = 640;

/// The code points (>= 127) whose `_PyUnicode_TransformDecimalAndSpaceToASCII` answer differs between the
/// interpreters the data engine supports: the union, over `pythscribe/_semantics_divergence/<minor>/ucd.json`
/// (3.10 .. 3.13 against the 16.0.0 pin), of the ops `decimal` and `isspace` (inclusive ranges). Pinned against the
/// files by `tests::divergent_table_is_the_committed_lists`.
pub(crate) const DIVERGENT: &[(u32, u32)] = &[
    (68928, 68937),
    (71376, 71395),
    (72688, 72697),
    (73552, 73561),
    (90416, 90425),
    (92864, 92873),
    (93552, 93561),
    (118000, 118009),
    (124144, 124153),
    (124401, 124410),
];

/// The class value of a [`tnum_ranges`] row: `0..=9` the digit of `lo` (a run of consecutive digits), or one of these.
pub(crate) const CLASS_SPACE: u32 = 10;
pub(crate) const CLASS_DIVERGENT: u32 = 12;

/// The transform's table for every code point >= 127 whose answer is not `'?'`: sorted, disjoint, inclusive
/// `(lo, hi, class)` rows (a digit run maps `cp` to `class + (cp - lo)`).
pub(crate) fn tnum_ranges() -> &'static [(u32, u32, u32)] {
    static T: OnceLock<Vec<(u32, u32, u32)>> = OnceLock::new();
    T.get_or_init(|| {
        let mut out: Vec<(u32, u32, u32)> = Vec::new();
        let mut buf = [0u8; 4];
        let mut o = [0u8; 4];
        for cp in 127u32..=0x10FFFF {
            let Some(ch) = char::from_u32(cp) else {
                continue; // a surrogate is never in a finished view (R-A4-1)
            };
            let s = ch.encode_utf8(&mut buf);
            let n = pyths_ucd::UCD
                .transform_numeric_into(s.as_bytes(), &mut o)
                .expect("one valid scalar transforms to one byte");
            debug_assert_eq!(n, 1);
            let class = if DIVERGENT.iter().any(|&(a, b)| (a..=b).contains(&cp)) {
                CLASS_DIVERGENT
            } else {
                match o[0] {
                    b' ' => CLASS_SPACE,
                    d @ b'0'..=b'9' => u32::from(d - b'0'),
                    b'?' => continue,
                    other => panic!("transform of U+{cp:04X} gave {other:#x}"),
                }
            };
            if let Some(last) = out.last_mut() {
                let extends = last.1 + 1 == cp
                    && if last.2 < 10 {
                        class < 10 && class == last.2 + (cp - last.0)
                    } else {
                        class == last.2
                    };
                if extends {
                    last.1 = cp;
                    continue;
                }
            }
            out.push((cp, cp, class));
        }
        out
    })
}

/// The answer of the transform for one code point >= 127 per the emitted table: the output byte, or `None` for a
/// divergent code point (refused). `'?'` cuts.
#[cfg(test)]
fn table_answer(cp: u32) -> Option<u8> {
    for &(lo, hi, c) in tnum_ranges() {
        if (lo..=hi).contains(&cp) {
            return match c {
                CLASS_SPACE => Some(b' '),
                CLASS_DIVERGENT => None,
                d => Some(b'0' + (d + cp - lo) as u8),
            };
        }
    }
    Some(b'?')
}

/// E9 control: the parse entries are not collected (a parse kernel meets the ICE arm of the lowering).
pub(crate) fn parse_unlinked() -> bool {
    str_fault("engine_parse_unlinked")
}

impl WasmEmitter {
    /// `int(a)` / `int(a, base)` (`is_int`) or `float(a)`: pushes the i64 / f64 (see the module doc for the outcomes).
    pub(in crate::emit) fn emit_str_parse(
        &self,
        is_int: bool,
        a: &Expr,
        base: Option<&Expr>,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<()> {
        let entry = if is_int { "parse_int" } else { "parse_float" };
        let Some(&parse) = self.import_indices.get(&num_key(entry)) else {
            self.ice_str(
                &format!("`{entry}` in a module without its NUM placeholder"),
                func,
            );
            return None;
        };
        let env = self.str_env();
        let d = ctx.str_depth;
        let (t, l) = self.sv_at(ctx, d, func)?;
        // t0 the view, t1 the base, t2 / t3 the text (ptr, len), t4 the 8-byte result, t5 the status, t6 the
        // transform's buffer, t7 the float scratch
        let (view, b32, p, n, out, st, tb, sc) = (t[0], t[1], t[2], t[3], t[4], t[5], t[6], t[7]);
        ctx.str_depth = d + 1;
        let r = self.str_into(a, view, ctx, func);
        if r.is_none() {
            ctx.str_depth = d;
            return None;
        }
        // CPython evaluates the base after the string (left to right), then validates it first
        match base {
            Some(bx) => {
                let bt = self.expr_type(bx, ctx);
                self.emit_expr(bx, ctx, func);
                match bt {
                    WasmType::I64 => {}
                    WasmType::I32 => {
                        func.instruction(&I::I64ExtendI32U);
                    }
                    _ => {
                        ctx.str_depth = d;
                        self.ice_str("an `int(s, base)` base that is not an int / bool", func);
                        return None;
                    }
                }
                func.instruction(&I::LocalSet(l[0]));
                // [0, 36] -> itself; anything else -> 99 (invalid: the codec's base check answers ValueError)
                func.instruction(&I::LocalGet(l[0]));
                if str_fault("engine_parse_base_unclamped") {
                    // MUTANT: the i64 base wrapped to i32 unclamped (2**32 + 10 reads as 10)
                    func.instruction(&I::Drop);
                    func.instruction(&I::I64Const(0));
                }
                func.instruction(&I::I64Const(36));
                func.instruction(&I::I64GtU);
                func.instruction(&I::If(BlockType::Result(ValType::I32)));
                func.instruction(&I::I32Const(99));
                func.instruction(&I::Else);
                func.instruction(&I::LocalGet(l[0]));
                func.instruction(&I::I32WrapI64);
                func.instruction(&I::End);
                func.instruction(&I::LocalSet(b32));
            }
            None => {
                func.instruction(&I::I32Const(10));
                func.instruction(&I::LocalSet(b32));
            }
        }
        ctx.str_depth = d;
        let v = emit_str_local_get(&env, &StrLocal { idx: view }, func);
        v.consume(&env, if is_int { "int" } else { "float" });
        func.instruction(&I::LocalSet(view));
        let mut b = B::new(func);
        b.get(view).ld(VIEW_PTR).set(p);
        b.get(view).ld(VIEW_LEN).set(n);
        b.c(2).set(st); // 2 = not decided yet
        if is_int && !str_fault("engine_parse_transform_before_base") {
            // `long_new_impl` checks the base BEFORE the text is read: an invalid base is CPython's ValueError on
            // every input (the codec's status -2), so the transform is skipped for it
            b.get(b32).c(1).i(I::I32Eq);
            b.get(b32).c(36).i(I::I32GtU);
            b.i(I::I32Or);
            b.if_();
            b.c(-2).set(st);
            b.end();
        }
        // the transform, unless the view is known ASCII (CPython: `PyUnicode_IS_ASCII` -> the same object) or the
        // base already decided the outcome
        b.get(view).ld(VIEW_FLAG).c(FLAG_KNOWN_ASCII).i(I::I32Ne);
        b.get(st).c(2).i(I::I32Eq);
        b.i(I::I32And);
        b.if_();
        b.get(n).call(self.alloc_func_idx).set(tb);
        b.get(p)
            .get(n)
            .get(tb)
            .call(self.str_helper(H::Tnum))
            .set(n);
        b.get(tb).set(p);
        b.get(n).c(0).i(I::I32LtS);
        b.if_();
        b.c(-1).set(st).c(0).set(n); // a divergent code point: channel O
        b.end();
        b.end();
        b.get(st).c(2).i(I::I32Eq);
        b.if_();
        b.c(8).call(self.alloc_func_idx).set(out);
        if is_int {
            b.get(p).get(n).get(b32).get(out).call(parse).set(st);
        } else {
            b.get(n).call(self.alloc_func_idx).set(sc);
            b.get(p).get(n).get(sc).get(out).call(parse).set(st);
        }
        b.end();
        if str_fault("engine_parse_status_ignored") {
            b.c(1).set(st); // MUTANT: every status read as success
        }
        if is_int && !str_fault("engine_parse_no_digit_limit") {
            // `long_from_string_base`: past 640 digits the answer is the interpreter's digit limit's
            b.get(st).c(1).i(I::I32Eq);
            b.get(n).c(MAX_STR_DIGITS_THRESHOLD).i(I::I32GtU);
            b.i(I::I32And);
            b.if_();
            b.c(-1).set(st);
            b.end();
        }
        // #515 r4: the raise cell's owner and whether it sits in a try (the D5c propagation gate's record)
        self.raise_cell_sites
            .borrow_mut()
            .push((self.rejection_owner(), ctx.in_try()));
        // #565 `engine_int_parse`: CPython's message names the literal (the host replays the row for it)
        let value_error = pyths_hir::GenRaise::EngineIntParse;
        // status -1: channel O (a valid literal outside int64 / the digit limit / a divergent code point)
        func.instruction(&I::LocalGet(st));
        func.instruction(&I::I32Const(-1));
        func.instruction(&I::I32Eq);
        func.instruction(&I::If(BlockType::Empty));
        if str_fault("engine_parse_ovf_as_valueerror") {
            // MUTANT: the value-domain refusal raised as a catchable ValueError
            func.instruction(&I::I32Const(0));
            func.instruction(&I::GlobalSet(self.err_msg_global_idx));
            self.emit_generated_raise(value_error, ctx, func);
        } else {
            func.instruction(&I::I32Const(1));
            func.instruction(&I::GlobalSet(self.ovf_global_idx));
        }
        func.instruction(&I::End);
        // status 0 (invalid literal) / -2 (invalid base): CPython's ValueError (its message is CPython's own: the
        // host replays the row; no kernel text)
        func.instruction(&I::LocalGet(st));
        func.instruction(&I::I32Eqz);
        func.instruction(&I::LocalGet(st));
        func.instruction(&I::I32Const(-2));
        func.instruction(&I::I32Eq);
        func.instruction(&I::I32Or);
        func.instruction(&I::If(BlockType::Empty));
        func.instruction(&I::I32Const(0));
        func.instruction(&I::GlobalSet(self.err_msg_global_idx));
        self.emit_generated_raise(value_error, ctx, func);
        func.instruction(&I::End);
        // the value (status 1), else a placeholder channel O makes unobservable
        func.instruction(&I::LocalGet(st));
        func.instruction(&I::I32Const(1));
        func.instruction(&I::I32Eq);
        if is_int {
            func.instruction(&I::If(BlockType::Result(ValType::I64)));
            func.instruction(&I::LocalGet(out));
            func.instruction(&I::I64Load(mem(0, 0)));
            func.instruction(&I::Else);
            func.instruction(&I::I64Const(0));
        } else {
            func.instruction(&I::If(BlockType::Result(ValType::F64)));
            func.instruction(&I::LocalGet(out));
            func.instruction(&I::F64Load(mem(0, 0)));
            func.instruction(&I::Else);
            func.instruction(&I::F64Const(0.0f64));
        }
        func.instruction(&I::End);
        Some(())
    }

    /// `__s_tnum(p, n, out) -> m`: `_PyUnicode_TransformDecimalAndSpaceToASCII` of the UTF-8 text `[p, p + n)` (a
    /// finished view's bytes: valid UTF-8) into `out` (>= n bytes); `m` = the output length, or -1 when a code point
    /// of [`DIVERGENT`] is met before the cut.
    pub(super) fn tnum_body(&self) -> Function {
        use ValType::I32 as A;
        let (p, n, out, i, o, b0, cp, w, c) = (0, 1, 2, 3, 4, 5, 6, 7, 8);
        let mut f = Function::new(vec![(6, A)]);
        let mut b = B::new(&mut f);
        b.c(0).set(i).c(0).set(o);
        let brk = b.blk();
        let top = b.lp();
        b.get(i).get(n).i(I::I32GeU).br_if(brk);
        b.get(p).get(i).i(I::I32Add).ld8().set(b0);
        b.width(b0).set(w);
        // the code point (the lead byte's payload, then each continuation's 6 bits)
        let cont = |b: &mut B, k: i32| {
            b.get(p)
                .get(i)
                .i(I::I32Add)
                .c(k)
                .i(I::I32Add)
                .ld8()
                .c(0x3F)
                .i(I::I32And);
        };
        b.get(w).c(1).i(I::I32Eq);
        b.if_r(ValType::I32);
        b.get(b0);
        b.els();
        b.get(w).c(2).i(I::I32Eq);
        b.if_r(ValType::I32);
        b.get(b0).c(0x1F).i(I::I32And).c(6).i(I::I32Shl);
        cont(&mut b, 1);
        b.i(I::I32Or);
        b.els();
        b.get(w).c(3).i(I::I32Eq);
        b.if_r(ValType::I32);
        b.get(b0).c(0x0F).i(I::I32And).c(12).i(I::I32Shl);
        cont(&mut b, 1);
        b.c(6).i(I::I32Shl).i(I::I32Or);
        cont(&mut b, 2);
        b.i(I::I32Or);
        b.els();
        b.get(b0).c(0x07).i(I::I32And).c(18).i(I::I32Shl);
        cont(&mut b, 1);
        b.c(12).i(I::I32Shl).i(I::I32Or);
        cont(&mut b, 2);
        b.c(6).i(I::I32Shl).i(I::I32Or);
        cont(&mut b, 3);
        b.i(I::I32Or);
        b.end();
        b.end();
        b.end();
        b.set(cp);
        b.get(i).get(w).i(I::I32Add).set(i);
        // `ch < 127`: kept
        b.get(cp).c(127).i(I::I32LtU);
        b.if_();
        b.get(out).get(o).i(I::I32Add).get(cp).st8();
        b.inc(o).br(top);
        b.end();
        // the class of a code point >= 127: 11 (`'?'`) unless a table row holds it
        b.c(11).set(c);
        for &(lo, hi, class) in tnum_ranges() {
            if class == CLASS_DIVERGENT && str_fault("engine_tnum_divergent_admitted") {
                continue; // MUTANT: the divergent rows dropped (answered `'?'`, the 3.10 interpreter's answer)
            }
            b.get(cp).c(lo as i32).i(I::I32GeU);
            b.get(cp).c(hi as i32).i(I::I32LeU);
            b.i(I::I32And);
            b.if_();
            if class < 10 {
                // (MUTANT `engine_tnum_digit_off_by_one`: every non-ASCII digit read one too high)
                let off = i32::from(str_fault("engine_tnum_digit_off_by_one"));
                b.get(cp).c((lo - class) as i32 - off).i(I::I32Sub).set(c);
            } else if class == CLASS_SPACE && str_fault("engine_tnum_space_dropped") {
                // MUTANT: a Unicode space answered `'?'`
            } else {
                b.c(class as i32).set(c);
            }
            b.end();
        }
        // divergent -> -1
        b.get(c).c(CLASS_DIVERGENT as i32).i(I::I32Eq);
        b.if_();
        b.c(-1).i(I::Return);
        b.end();
        // space -> ' '; digit -> '0' + d; else '?' and the cut
        b.get(c).c(CLASS_SPACE as i32).i(I::I32Eq);
        b.if_();
        b.get(out).get(o).i(I::I32Add).c(i32::from(b' ')).st8();
        b.inc(o).br(top);
        b.end();
        b.get(c).c(10).i(I::I32LtU);
        b.if_();
        b.get(out)
            .get(o)
            .i(I::I32Add)
            .get(c)
            .c(i32::from(b'0'))
            .i(I::I32Add)
            .st8();
        b.inc(o).br(top);
        b.end();
        b.get(out).get(o).i(I::I32Add).c(i32::from(b'?')).st8();
        b.inc(o);
        if str_fault("engine_tnum_no_cut") {
            b.br(top); // MUTANT: no cut after the `'?'`
        }
        b.br(brk);
        b.end().end();
        b.get(o).end();
        f
    }
}

#[cfg(test)]
mod parse_tests {
    use super::*;

    /// The emitted table answers exactly `pyths_ucd::UCD.transform_numeric` on every scalar >= 127, except the
    /// divergent code points, which it refuses.
    #[test]
    fn tnum_table_equals_the_ucd_transform_on_every_scalar() {
        let mut buf = [0u8; 4];
        let mut o = [0u8; 4];
        let mut digits = 0;
        for cp in 127u32..=0x10FFFF {
            let Some(ch) = char::from_u32(cp) else {
                continue;
            };
            let s = ch.encode_utf8(&mut buf);
            pyths_ucd::UCD
                .transform_numeric_into(s.as_bytes(), &mut o)
                .unwrap();
            let div = DIVERGENT.iter().any(|&(a, b)| (a..=b).contains(&cp));
            let got = table_answer(cp);
            if div {
                assert_eq!(got, None, "U+{cp:04X}");
            } else {
                assert_eq!(got, Some(o[0]), "U+{cp:04X}");
                digits += usize::from(o[0].is_ascii_digit());
            }
        }
        // non-vacuity: Unicode 16.0 has 750 decimal digits >= U+0080 (110 of them divergent)
        assert_eq!(digits, 640);
        assert!(tnum_ranges().len() > 50, "{}", tnum_ranges().len());
    }

    /// [`DIVERGENT`] is the union of the committed per-minor lists' `decimal` and `isspace` ranges.
    #[test]
    fn divergent_table_is_the_committed_lists() {
        let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../pythscribe/_semantics_divergence");
        let mut cps = std::collections::BTreeSet::new();
        let mut minors = 0;
        for m in ["3.10", "3.11", "3.12", "3.13"] {
            let text =
                std::fs::read_to_string(root.join(m).join("ucd.json")).expect("the committed list");
            let v: serde_json::Value = serde_json::from_str(&text).unwrap();
            for op in ["decimal", "isspace"] {
                for r in v["ops"][op].as_array().expect("an op list") {
                    let (a, b) = (r[0].as_u64().unwrap() as u32, r[1].as_u64().unwrap() as u32);
                    cps.extend(a..=b);
                }
            }
            minors += 1;
        }
        let ours: std::collections::BTreeSet<u32> =
            DIVERGENT.iter().flat_map(|&(a, b)| a..=b).collect();
        assert_eq!(minors, 4);
        assert!(!ours.is_empty());
        assert_eq!(ours, cps);
    }
}
