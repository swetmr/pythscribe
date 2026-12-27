//! A.4 A4-O (spec `specs/22-10-26-lib-a4-string-subset`, plan A4-O O.1-O.3; requirements §6.2, R-A4-50/51/56/57,
//! R11): the STRUCTURAL string operations, the binder's lowering and the in-kernel `list[str]` / `tuple[str, ...]`
//! (a `#[path]` child of `emit.rs`, like `str_lower.rs`, so it reads the emitter's private state).
//!
//! Two layers (build plan `plans/PLAN_a4o.md` O-4/O-5):
//! * the HELPERS, out-of-line functions emitted per module only when a lowering uses them (R-A4-57), indexed after
//!   the reserved `rep_bound` slot. A helper never builds a view: it returns an integer, or MEASURES (`dst = 0`) /
//!   WRITES (`dst = ` an `OutBuf` address) the bytes of a result. A helper never reads a view's flag either: the
//!   lowering tests the flag ONCE per operation through `emit_flag_is_ascii` and passes the answer as `fast`
//!   (R-A4-50, R-A4-56), so the walk-flag probe and the loose-flag mutants reach every A4-O lowering.
//! * the LOWERINGS at the call site: operands into the per-depth str scratch, then `measure -> OutBuf::alloc ->
//!   write -> emit_str_finish(OutBuf)` (R11, R-A4-51: every output is finished from its own bytes).
//!
//! The in-kernel list layout (`str_view::LIST_*`, review r1 B1): a STABLE header `[i32 len][i32 cap][i32 data]`
//! that is the list's identity and never moves, plus a data array `[i32 view; cap]` that `__l_append` alone
//! relocates; every element access goes through the ONE `emit_list_elem_addr`, and the str `for` re-reads `len`
//! each iteration (CPython's list iterator). A tuple is the same layout with a static length
//! (`PtrTuple([Ptr; n])`). Neither ever crosses a boundary (D-A4).
//!
//! The size bound (R-A4-31 / R-A4-81, review r1 B2): every multiplicative producer (`*`, the pad family) and every
//! list allocation sizes through the ONE overflow-safe `__s_bound(n, w, add)` helper (`n * w + add <= i32::MAX`
//! checked WITHOUT a wrapping multiply, else a loud `unreachable`); every measured producer is bounded again by
//! `produce` on the measured i64 count.

use pyths_hir::wasm_analysis::str_binder;
use pyths_syntax::ast::{Comprehension, Expr, ExprKind, Keyword, Stmt, StmtKind};
use pyths_syntax::operators::{AugAssignOp, BinOp, UnaryOp};
use wasm_encoder::{BlockType, Instruction as I, ValType};

use super::{FuncContext, Function, LoopLabels, WasmEmitter};
use crate::str_view::{
    emit_flag_is_ascii, emit_list_elem_addr, emit_load_str_elem, emit_narrow, emit_str_finish,
    emit_str_local_get, log_forged_list_store, log_list_alias, mem, str_fault, FinishSrc, ListIdx,
    OptStrView, OutBuf, StrLocal, StrView, FLAG_KIND_SHIFT, FLAG_KNOWN_ASCII, LIST_CAP, LIST_DATA,
    LIST_HEADER, LIST_LEN, VIEW_CPLEN, VIEW_FLAG, VIEW_LEN, VIEW_PTR,
};
use crate::types::WasmType;

/// The raise texts of A4-O's raise sites, each measured identical on CPython 3.12.10 and 3.14.7 (the minors
/// provisioned at the build; `kg_consult/KG_CONSULT_a4o.md`), pooled once per string module.
pub(crate) const MSG_SUBSTRING: &str = "substring not found";
pub(crate) const MSG_EMPTY_SEP: &str = "empty separator";
pub(crate) const MSG_STEP_ZERO: &str = "slice step cannot be zero";
pub(crate) const MSG_FILLCHAR: &str = "The fill character must be exactly one character long";
pub(crate) const MSG_LIST_INDEX: &str = "list index out of range";
pub(crate) const MSG_ORD_PRE: &str = "ord() expected a character, but string of length ";
pub(crate) const MSG_ORD_POST: &str = " found";
#[path = "str_ucd.rs"]
pub(super) mod ucd;
pub(crate) use ucd::ucd_key;

pub(crate) const A4O_MESSAGES: [&str; 7] = [
    MSG_SUBSTRING,
    MSG_EMPTY_SEP,
    MSG_STEP_ZERO,
    MSG_FILLCHAR,
    MSG_LIST_INDEX,
    MSG_ORD_PRE,
    MSG_ORD_POST,
];

/// The flag-dispatched lowerings with a test-only per-(lowering, arm) counter pair (the reachability rule,
/// validation preamble + §T 25). `getitem` keeps A4-R's `__a4_arm_ascii` / `__a4_arm_walk` names as well.
pub(crate) const ARM_LOWERINGS: [&str; 18] = [
    "getitem",
    "slice",
    "find",
    "rfind",
    "index",
    "rindex",
    "count",
    "startswith",
    "endswith",
    "replace",
    "center",
    "ljust",
    "rjust",
    "zfill",
    "isascii",
    // MU3: the UCD arms' flag tests (`case` / `pred` / `ws`, one lowering each)
    "case",
    "pred",
    "ws",
];

/// The out-of-line string helpers (each emitted at most once per module, only when used).
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub(crate) enum H {
    Cp2b,
    B2cp,
    Search,
    Find,
    Cmp,
    Slice,
    Replace,
    Strip,
    Affix,
    Pad,
    Repeat,
    Join,
    InList,
    /// `__s_contains(h, n) -> i32`: `n in h` (`PyUnicode_Contains`)
    Contains,
    /// `__s_copy(dst, src, n)`: THE byte copy of the string helpers (`memory.copy`'s operands and semantics)
    Copy,
    ListNew,
    ListAppend,
    ListReverse,
    Ord,
    OrdMsg,
    /// `__s_bound(n, w, add) -> i32`: THE overflow-safe size bound (R-A4-31; review r1 B2)
    SizeBound,
    // MU3 (`str_ucd.rs`): the in-kernel ASCII arms, `translate`, `repr`
    ACase,
    APred(ucd::Class, ucd::Class, bool),
    WsStrip,
    WsFields,
    Translate,
    Repr,
    /// E9 (`str_ucd.rs`): `__s_tnum(p, n, out) -> i32`, `_PyUnicode_TransformDecimalAndSpaceToASCII`
    Tnum,
    /// TEST-ONLY (`str_kind_per_search`, the perf control): `__s_kind_scan(v) -> i32`, the kind code of view `v`
    /// recomputed from its bytes (the shape CPython avoids by caching `state.kind`); never emitted by a release build
    KindScan,
}

/// Every helper (V-A4-20's `str_emit_all_helpers` mutant registers them all).
pub(crate) const ALL_HELPERS: [H; 21] = [
    H::Cp2b,
    H::B2cp,
    H::Search,
    H::Find,
    H::Cmp,
    H::Slice,
    H::Replace,
    H::Strip,
    H::Affix,
    H::Pad,
    H::Repeat,
    H::Join,
    H::InList,
    H::ListNew,
    H::ListAppend,
    H::ListReverse,
    H::Ord,
    H::OrdMsg,
    H::SizeBound,
    H::Contains,
    H::Copy,
];

impl H {
    pub(crate) fn sig(self) -> (Vec<ValType>, Vec<ValType>) {
        use ValType::{I32 as A, I64 as L};
        match self {
            H::SizeBound => (vec![L, L, L], vec![A]),
            H::Cp2b | H::B2cp => (vec![A, A, A], vec![A]),
            H::Search => (vec![A, A, A, A, A, A], vec![A]),
            H::Find => (vec![A, A, L, L, A, A, A], vec![L]),
            H::Cmp => (vec![A, A], vec![A]),
            H::Slice => (vec![A, A, L, L, L, A, A], vec![L]),
            H::Replace => (vec![A, A, A, A, L, A], vec![L]),
            H::Strip | H::Affix => (vec![A, A, A], vec![L]),
            H::Pad => (vec![A, A, A, A, A, A], vec![L]),
            H::Repeat | H::Join => (vec![A, A, A], vec![L]),
            H::InList | H::Contains => (vec![A, A], vec![A]),
            H::Copy => (vec![A, A, A], vec![]),
            H::ListNew => (vec![A], vec![A]),
            H::ListAppend => (vec![A, A], vec![A]),
            H::ListReverse => (vec![A], vec![]),
            H::Ord => (vec![A], vec![L]),
            H::OrdMsg => (vec![A], vec![A]),
            H::ACase => (vec![A, A, A, A], vec![]),
            H::APred(..) => (vec![A, A], vec![A]),
            H::WsStrip => (vec![A, A, A], vec![L]),
            H::WsFields => (vec![A, A, A], vec![A]),
            H::Translate => (vec![A, A, A, A], vec![L]),
            H::Repr => (vec![A, A], vec![L]),
            H::Tnum => (vec![A, A, A], vec![A]),
            H::KindScan => (vec![A], vec![A]),
        }
    }
}

// ------------------------------------------------------------------------------------------------ the builder
/// A small structured builder over `Function` with its OWN label depth (labels are absolute depths within the
/// code this builder emits; every block it opens it closes).
pub(crate) struct B<'f> {
    f: &'f mut Function,
    d: u32,
    /// the `__s_copy` helper `copy` calls (`None`: a plain `memory.copy`)
    cp: Option<u32>,
}

#[allow(dead_code)]
impl<'f> B<'f> {
    pub(crate) fn new(f: &'f mut Function) -> Self {
        B { f, d: 0, cp: None }
    }
    /// A builder whose `copy` calls the `__s_copy` helper at function index `cp`.
    pub(crate) fn with_copy(f: &'f mut Function, cp: u32) -> Self {
        B {
            f,
            d: 0,
            cp: Some(cp),
        }
    }
    fn i(&mut self, x: I<'_>) -> &mut Self {
        self.f.instruction(&x);
        self
    }
    fn get(&mut self, l: u32) -> &mut Self {
        self.i(I::LocalGet(l))
    }
    fn set(&mut self, l: u32) -> &mut Self {
        self.i(I::LocalSet(l))
    }
    fn tee(&mut self, l: u32) -> &mut Self {
        self.i(I::LocalTee(l))
    }
    fn c(&mut self, v: i32) -> &mut Self {
        self.i(I::I32Const(v))
    }
    fn c64(&mut self, v: i64) -> &mut Self {
        self.i(I::I64Const(v))
    }
    fn ld(&mut self, off: u64) -> &mut Self {
        self.i(I::I32Load(mem(off, 2)))
    }
    fn ld8(&mut self) -> &mut Self {
        self.i(I::I32Load8U(mem(0, 0)))
    }
    fn st(&mut self, off: u64) -> &mut Self {
        self.i(I::I32Store(mem(off, 2)))
    }
    fn st8(&mut self) -> &mut Self {
        self.i(I::I32Store8(mem(0, 0)))
    }
    /// `(dst, src, n)` on the stack: copy `n` bytes (through `__s_copy` when the builder has it)
    fn copy(&mut self) -> &mut Self {
        match self.cp {
            Some(cp) => self.call(cp),
            None => self.i(I::MemoryCopy {
                dst_mem: 0,
                src_mem: 0,
            }),
        }
    }
    fn call(&mut self, idx: u32) -> &mut Self {
        self.i(I::Call(idx))
    }
    fn blk(&mut self) -> u32 {
        self.i(I::Block(BlockType::Empty));
        self.d += 1;
        self.d - 1
    }
    fn lp(&mut self) -> u32 {
        self.i(I::Loop(BlockType::Empty));
        self.d += 1;
        self.d - 1
    }
    fn if_(&mut self) -> u32 {
        self.i(I::If(BlockType::Empty));
        self.d += 1;
        self.d - 1
    }
    fn if_r(&mut self, t: ValType) -> u32 {
        self.i(I::If(BlockType::Result(t)));
        self.d += 1;
        self.d - 1
    }
    fn els(&mut self) -> &mut Self {
        self.i(I::Else)
    }
    fn end(&mut self) -> &mut Self {
        // RELPREP2: at depth 0 this `end` is the function body's own terminator (every helper closes with
        // `b.get(..).end()`), which opened no label -- the old `self.d -= 1` underflowed there: a debug-build
        // panic ("attempt to subtract with overflow", 25+ lib tests), and in release a wrapped depth that nothing
        // read afterwards (the bytes are unchanged by this fix).
        if self.d > 0 {
            self.d -= 1;
        }
        self.i(I::End)
    }
    fn br(&mut self, lab: u32) -> &mut Self {
        let rel = self.d - 1 - lab;
        self.i(I::Br(rel))
    }
    fn br_if(&mut self, lab: u32) -> &mut Self {
        let rel = self.d - 1 - lab;
        self.i(I::BrIf(rel))
    }
    /// `l += 1` (i32)
    fn inc(&mut self, l: u32) -> &mut Self {
        self.get(l).c(1).i(I::I32Add).set(l)
    }
    /// push the address of element `k` (a local) of the list in local `list` (THE element-address helper)
    fn elem(&mut self, list: u32, k: u32) -> &mut Self {
        emit_list_elem_addr(self.f, list, ListIdx::Local(k));
        self
    }
    /// 8-align the bump pointer (global 0 = `__heap_ptr`) before an allocation
    fn align8(&mut self) -> &mut Self {
        self.i(I::GlobalGet(0))
            .c(7)
            .i(I::I32Add)
            .c(-8)
            .i(I::I32And)
            .i(I::GlobalSet(crate::status_globals::HEAP_GLOBAL))
    }
    /// push the UTF-8 width of the lead byte in local `b`: `b < 0x80 ? 1 : b < 0xE0 ? 2 : b < 0xF0 ? 3 : 4`
    fn width(&mut self, b: u32) -> &mut Self {
        self.c(1).c(2).c(3).c(4);
        self.get(b).c(0xF0).i(I::I32LtU).i(I::Select);
        self.get(b).c(0xE0).i(I::I32LtU).i(I::Select);
        self.get(b).c(0x80).i(I::I32LtU).i(I::Select)
    }
    /// `if (dst) memory.copy(dst + off, src, n)` with every operand a local (`off` i64 wrapped)
    fn copy_if(
        &mut self,
        dst: u32,
        off64: Option<u32>,
        off32: Option<u32>,
        src: u32,
        n: u32,
    ) -> &mut Self {
        self.get(dst);
        self.if_();
        self.get(dst);
        if let Some(o) = off64 {
            self.get(o).i(I::I32WrapI64).i(I::I32Add);
        }
        if let Some(o) = off32 {
            self.get(o).i(I::I32Add);
        }
        self.get(src).get(n).copy();
        self.end()
    }
}

/// The view fields, as instruction runs on a view address in local `v`.
fn vptr(b: &mut B, v: u32) {
    b.get(v).ld(VIEW_PTR);
}
fn vlen(b: &mut B, v: u32) {
    b.get(v).ld(VIEW_LEN);
}
fn vcplen(b: &mut B, v: u32) {
    b.get(v).ld(VIEW_CPLEN);
}

/// THE code-point-length rejection of every str operation that searches (`Objects/unicodeobject.c`:
/// `PyUnicode_Contains`, `split` / `rsplit`, `PyUnicode_Partition` / `PyUnicode_RPartition`, `replace`: `len1 < len2`
/// -> nothing found, before any search). Pushes i32 1 iff the needle in view local `needle` has more code points
/// than the haystack in `hay`. Bytes cannot stand in: an ASCII needle can have more code points and fewer bytes than
/// an astral haystack, and the byte search would then run in O(n*m) to find nothing.
fn cp_longer(b: &mut B, hay: u32, needle: u32) {
    if str_fault("str_cplen_guard_dropped") {
        // MUTANT (perf control): the rejection dropped at every searching site
        b.c(0);
        return;
    }
    vcplen(b, hay);
    vcplen(b, needle);
    b.i(I::I32LtU);
}

/// The class compare of both width rejections: `needle > hay` (MUTANT `str_kind_compare_flipped`: `<`, a narrower
/// needle rejected).
fn wider_op() -> I<'static> {
    if str_fault("str_kind_compare_flipped") {
        I::I32LtU
    } else {
        I::I32GtU
    }
}

/// Push the kind code of view local `v` (`flag >> 8`: 0 for CPython's kind 1, ASCII included; 2; 4).
fn vkind(b: &mut B, v: u32) {
    b.get(v).ld(VIEW_FLAG).c(FLAG_KIND_SHIFT).i(I::I32ShrU);
}

/// Push the MAX_CHAR_VALUE class of view local `v` (`Include/cpython/unicodeobject.h:PyUnicode_MAX_CHAR_VALUE`:
/// 0x7f ASCII, 0xff kind 1, 0xffff kind 2, 0x10ffff kind 4), as the monotone code `kind | (flag != ASCII)`: 0, 1, 3, 5.
fn vmaxclass(b: &mut B, v: u32) {
    vkind(b, v);
    b.get(v)
        .ld(VIEW_FLAG)
        .c(FLAG_KNOWN_ASCII)
        .i(I::I32Ne)
        .i(I::I32Or);
}

// ------------------------------------------------------------------------------------------------ the helpers
impl WasmEmitter {
    /// THE kind rejection of the str operations that search (`Objects/unicodeobject.c`: `PyUnicode_Contains`,
    /// `any_find_slice`, `unicode_count_impl`, `split` / `rsplit`, `PyUnicode_Partition` / `PyUnicode_RPartition`:
    /// `kind1 < kind2` -> nothing found, before any search). Pushes i32 1 iff the needle in view local `needle` is of
    /// a wider kind than the haystack in `hay`, read from the class `__strFinish` cached in each view (CPython's
    /// `state.kind`): O(1), never per comparison. A needle whose widest character comes late otherwise costs the
    /// byte search O(n*m) to find nothing.
    fn kind_wider(&self, b: &mut B, hay: u32, needle: u32) {
        if str_fault("str_kind_guard_dropped") {
            // MUTANT (perf control): the rejection dropped at every searching site
            b.c(0);
            return;
        }
        if str_fault("str_kind_per_search") {
            // MUTANT (perf control): the class recomputed from both strings' bytes at every operation
            let scan = self.str_helper(H::KindScan);
            b.get(needle).call(scan).get(hay).call(scan).i(I::I32GtU);
            return;
        }
        vkind(b, needle);
        vkind(b, hay);
        b.i(wider_op());
    }

    /// `replace`'s width rejection (`Objects/unicodeobject.c:replace`: `if (maxchar < maxchar_str1)` "substring too
    /// wide to be present"): pushes i32 1 iff the needle's MAX_CHAR_VALUE class exceeds the haystack's. Finer than
    /// the kind: a Latin-1 `old` is rejected in an ASCII string.
    fn maxchar_wider(&self, b: &mut B, hay: u32, needle: u32) {
        if str_fault("str_kind_guard_dropped") {
            b.c(0);
            return;
        }
        if str_fault("str_maxchar_as_kind") {
            // MUTANT (perf control): replace's MAX_CHAR_VALUE test degraded to the kind test (ASCII = Latin-1)
            vkind(b, needle);
            vkind(b, hay);
            b.i(wider_op());
            return;
        }
        vmaxclass(b, needle);
        vmaxclass(b, hay);
        b.i(wider_op());
    }

    /// The function index of helper `h`, registering it for emission on first use.
    pub(super) fn str_helper(&self, h: H) -> u32 {
        let mut v = self.str_helpers.borrow_mut();
        let pos = match v.iter().position(|x| *x == h) {
            Some(p) => p,
            None => {
                v.push(h);
                v.len() - 1
            }
        };
        self.str_helper_base.get() + pos as u32
    }

    /// The body of helper `h` (registering the helpers it calls).
    pub(super) fn str_helper_body(&self, h: H) -> Function {
        use ValType::{I32 as A, I64 as L};
        match h {
            H::ACase | H::APred(..) | H::WsStrip | H::WsFields | H::Translate | H::Repr => {
                self.ucd_helper_body(h)
            }
            H::Tnum => self.tnum_body(),
            // __s_kind_scan(v) -> the kind code of v's bytes (test-only, `str_kind_per_search`)
            H::KindScan => {
                let (v, p, e, m, by) = (0, 1, 2, 3, 4);
                let mut f = Function::new(vec![(4, A)]);
                let mut b = B::new(&mut f);
                vptr(&mut b, v);
                b.tee(p);
                vlen(&mut b, v);
                b.i(I::I32Add).set(e).c(0).set(m);
                let brk = b.blk();
                let top = b.lp();
                b.get(p).get(e).i(I::I32GeU).br_if(brk);
                b.get(p).ld8().tee(by).get(m).i(I::I32GtU);
                b.if_();
                b.get(by).set(m);
                b.end();
                b.inc(p).br(top);
                b.end().end();
                b.c(0).c(2).c(4);
                b.get(m).c(0xF0).i(I::I32LtU).i(I::Select);
                b.get(m).c(0xC4).i(I::I32LtU).i(I::Select);
                b.end();
                f
            }
            // __s_cp2b(v, k, fast) -> byte offset of code point k (0 <= k <= cplen)
            H::Cp2b => {
                let (v, k, fast, p, pos, i, by) = (0, 1, 2, 3, 4, 5, 6);
                let mut f = Function::new(vec![(4, A)]);
                let mut b = B::new(&mut f);
                b.get(fast);
                b.if_();
                b.get(k).i(I::Return);
                b.end();
                vptr(&mut b, v);
                b.set(p).c(0).set(pos).c(0).set(i);
                let brk = b.blk();
                let top = b.lp();
                b.get(i).get(k).i(I::I32GeU).br_if(brk);
                b.get(p).get(pos).i(I::I32Add).ld8().set(by);
                b.width(by).get(pos).i(I::I32Add).set(pos);
                b.inc(i).br(top);
                b.end().end();
                b.get(pos).end();
                f
            }
            // __s_b2cp(v, j, fast) -> code points in bytes [0, j): the deviation law's `cpOffset` (lead bytes)
            H::B2cp => {
                let (v, j, fast, p, i, n, by) = (0, 1, 2, 3, 4, 5, 6);
                let mut f = Function::new(vec![(4, A)]);
                let mut b = B::new(&mut f);
                b.get(fast);
                b.if_();
                b.get(j).i(I::Return);
                b.end();
                vptr(&mut b, v);
                b.set(p).c(0).set(i).c(0).set(n);
                let brk = b.blk();
                let top = b.lp();
                b.get(i).get(j).i(I::I32GeU).br_if(brk);
                b.get(p).get(i).i(I::I32Add).ld8().set(by);
                b.get(by).c(0xC0).i(I::I32And).c(0x80);
                if str_fault("str_m4_cont_count") {
                    // V-A4-7 M4: the conversion counts CONTINUATION bytes instead of lead bytes
                    b.i(I::I32Eq);
                } else {
                    b.i(I::I32Ne);
                }
                b.get(n).i(I::I32Add).set(n);
                b.inc(i).br(top);
                b.end().end();
                b.get(n).end();
                f
            }
            // __s_search(hp, from, to, np, nn, rev) -> first (rev=0) / last (rev=1) byte offset m with
            // from <= m and m + nn <= to where bytes match, else -1 (UTF-8 self-synchronisation: a match of a
            // valid needle in valid UTF-8 starts on a code-point boundary)
            H::Search => {
                let (hp, from, to, np, nn, rev, m, last, k) = (0, 1, 2, 3, 4, 5, 6, 7, 8);
                let mut f = Function::new(vec![(3, A)]);
                let mut b = B::new(&mut f);
                b.get(to)
                    .get(nn)
                    .i(I::I32Sub)
                    .tee(last)
                    .get(from)
                    .i(I::I32LtS);
                b.if_();
                b.c(-1).i(I::Return);
                b.end();
                b.get(last).get(from).get(rev).i(I::Select).set(m);
                let brk = b.blk();
                let top = b.lp();
                // rev ? m < from : m > last
                b.get(m).get(from).i(I::I32LtS);
                b.get(m).get(last).i(I::I32GtS);
                b.get(rev).i(I::Select).br_if(brk);
                b.c(0).set(k);
                let miss = b.blk();
                let cmp = b.lp();
                b.get(k).get(nn).i(I::I32GeU);
                b.if_();
                b.get(m).i(I::Return);
                b.end();
                b.get(hp).get(m).i(I::I32Add).get(k).i(I::I32Add).ld8();
                b.get(np).get(k).i(I::I32Add).ld8();
                b.i(I::I32Ne).br_if(miss);
                b.inc(k).br(cmp);
                b.end().end();
                b.get(m)
                    .c(-1)
                    .c(1)
                    .get(rev)
                    .i(I::Select)
                    .i(I::I32Add)
                    .set(m);
                b.br(top);
                b.end().end();
                b.c(-1).end();
                f
            }
            // __s_find(h, n, start, end, flags, fast, mode) -> i64: mode 0 find / 1 rfind / 2 count /
            // 3 startswith / 4 endswith, on code-point bounds (ADJUST_INDICES; flags bit0 = start given, bit1 =
            // end given)
            H::Find => {
                let (h, n, start, end, flags, fast, mode) = (0, 1, 2, 3, 4, 5, 6);
                let len = 7;
                let (bs, be, hp, np, nn, m, cnt, pos) = (8, 9, 10, 11, 12, 13, 14, 15);
                let nlen = 16;
                let search = self.str_helper(H::Search);
                let cp2b = self.str_helper(H::Cp2b);
                let b2cp = self.str_helper(H::B2cp);
                let mut f = Function::new(vec![(1, L), (8, A), (1, L)]);
                let mut b = B::new(&mut f);
                // find / rfind / count: `kind1 < kind2` -> -1 / 0 BEFORE the bounds are adjusted (`any_find_slice`,
                // `unicode_count_impl`); startswith / endswith (`tailmatch`) make no kind test
                b.get(mode).c(3).i(I::I32LtU);
                self.kind_wider(&mut b, h, n);
                b.i(I::I32And);
                b.if_();
                // MUTANT `str_kind_count_minus1`: count's rejection answers -1 (find's), not 0
                let count_ans = if str_fault("str_kind_count_minus1") {
                    -1
                } else {
                    0
                };
                b.c64(-1)
                    .c64(count_ans)
                    .get(mode)
                    .c(2)
                    .i(I::I32LtU)
                    .i(I::Select)
                    .i(I::Return);
                b.end();
                vcplen(&mut b, h);
                b.i(I::I64ExtendI32U).set(len);
                b.get(flags).c(1).i(I::I32And).i(I::I32Eqz);
                b.if_();
                b.c64(0).set(start);
                b.end();
                b.get(flags).c(2).i(I::I32And).i(I::I32Eqz);
                b.if_();
                b.get(len).set(end);
                b.end();
                adjust_end(&mut b, end, len);
                adjust_start(&mut b, start, len);
                vcplen(&mut b, n);
                b.i(I::I64ExtendI32U).set(nlen);
                // end - start < len(sub): not found / 0 / False
                b.get(end).get(start).i(I::I64Sub).get(nlen).i(I::I64LtS);
                b.if_();
                b.c64(-1)
                    .c64(0)
                    .get(mode)
                    .c(2)
                    .i(I::I32LtU)
                    .i(I::Select)
                    .i(I::Return);
                b.end();
                // a GIVEN bound is converted to its byte offset; an absent one is the byte bound itself (the
                // whole-string search never needs the conversion)
                b.get(flags).c(1).i(I::I32And);
                b.if_r(ValType::I32);
                b.get(h).get(start).i(I::I32WrapI64).get(fast).call(cp2b);
                b.els();
                b.c(0);
                b.end();
                b.set(bs);
                b.get(flags).c(2).i(I::I32And);
                b.if_r(ValType::I32);
                b.get(h).get(end).i(I::I32WrapI64).get(fast).call(cp2b);
                b.els();
                vlen(&mut b, h);
                b.end();
                b.set(be);
                vptr(&mut b, h);
                b.set(hp);
                vptr(&mut b, n);
                b.set(np);
                vlen(&mut b, n);
                b.set(nn);
                // startswith / endswith: one byte compare at the bound
                b.get(mode).c(3).i(I::I32GeU);
                b.if_();
                b.get(be).get(bs).i(I::I32Sub).get(nn).i(I::I32LtS);
                b.if_();
                b.c64(0).i(I::Return);
                b.end();
                b.get(be)
                    .get(nn)
                    .i(I::I32Sub)
                    .get(bs)
                    .get(mode)
                    .c(4)
                    .i(I::I32Eq)
                    .i(I::Select)
                    .set(pos);
                b.c(0).set(cnt);
                let brk = b.blk();
                let top = b.lp();
                b.get(cnt).get(nn).i(I::I32GeU);
                b.if_();
                b.c64(1).i(I::Return);
                b.end();
                b.get(hp).get(pos).i(I::I32Add).get(cnt).i(I::I32Add).ld8();
                b.get(np).get(cnt).i(I::I32Add).ld8();
                b.i(I::I32Ne).br_if(brk);
                b.inc(cnt).br(top);
                b.end().end();
                b.c64(0).i(I::Return);
                b.end();
                // count (non-overlapping); the empty needle counts end - start + 1 positions
                b.get(mode).c(2).i(I::I32Eq);
                b.if_();
                b.get(nlen).i(I::I64Eqz);
                b.if_();
                b.get(end)
                    .get(start)
                    .i(I::I64Sub)
                    .c64(1)
                    .i(I::I64Add)
                    .i(I::Return);
                b.end();
                b.c(0).set(cnt).get(bs).set(pos);
                let brk = b.blk();
                let top = b.lp();
                b.get(hp)
                    .get(pos)
                    .get(be)
                    .get(np)
                    .get(nn)
                    .c(0)
                    .call(search)
                    .tee(m);
                b.c(0).i(I::I32LtS).br_if(brk);
                b.inc(cnt);
                b.get(m).get(nn).i(I::I32Add).set(pos);
                b.br(top);
                b.end().end();
                b.get(cnt).i(I::I64ExtendI32U).i(I::Return);
                b.end();
                // find / rfind
                b.get(hp)
                    .get(bs)
                    .get(be)
                    .get(np)
                    .get(nn)
                    .get(mode)
                    .call(search)
                    .tee(m);
                b.c(0).i(I::I32LtS);
                b.if_();
                b.c64(-1).i(I::Return);
                b.end();
                if str_fault("str_find_no_convert") {
                    // V-A4-6 no-convert = V-A4-7 M1: the byte offset returned as the index
                    b.get(m).i(I::I64ExtendI32U);
                } else {
                    b.get(h).get(m).get(fast).call(b2cp).set(nn);
                    if str_fault("str_find_utf16") {
                        // V-A4-6 utf16-offset: + 1 per 4-byte code point before the match (a UTF-16 index)
                        b.get(fast).i(I::I32Eqz);
                        b.if_();
                        b.c(0).set(cnt);
                        vptr(&mut b, h);
                        b.set(pos);
                        let brk = b.blk();
                        let top = b.lp();
                        b.get(cnt).get(m).i(I::I32GeU).br_if(brk);
                        b.get(pos).get(cnt).i(I::I32Add).ld8().c(0xF0).i(I::I32GeU);
                        b.get(nn).i(I::I32Add).set(nn);
                        b.inc(cnt).br(top);
                        b.end().end();
                        b.end();
                    }
                    b.get(nn).i(I::I64ExtendI32U);
                }
                b.end();
                f
            }
            // __s_cmp(a, b) -> -1 / 0 / 1: UTF-8 byte order IS code-point order
            H::Cmp => {
                let (a, bb, pa, pb, na, nb, k, x, y, n) = (0, 1, 2, 3, 4, 5, 6, 7, 8, 9);
                let mut f = Function::new(vec![(8, A)]);
                let mut b = B::new(&mut f);
                vptr(&mut b, a);
                b.set(pa);
                vptr(&mut b, bb);
                b.set(pb);
                vlen(&mut b, a);
                b.set(na);
                vlen(&mut b, bb);
                b.set(nb);
                b.get(na)
                    .get(nb)
                    .get(na)
                    .get(nb)
                    .i(I::I32LtU)
                    .i(I::Select)
                    .set(n);
                b.c(0).set(k);
                let brk = b.blk();
                let top = b.lp();
                b.get(k).get(n).i(I::I32GeU).br_if(brk);
                b.get(pa).get(k).i(I::I32Add).ld8().set(x);
                b.get(pb).get(k).i(I::I32Add).ld8().set(y);
                b.get(x).get(y).i(I::I32Ne);
                b.if_();
                if str_fault("str_cmp_utf16") {
                    // V-A4-6 utf16-order: an astral code point (lead F0..F4) sorts BELOW U+E000..U+FFFF (leads
                    // EE / EF), as UTF-16 code units do
                    for (lo, hi, r) in [(x, y, -1), (y, x, 1)] {
                        b.get(lo).c(0xF0).i(I::I32GeU);
                        b.get(hi)
                            .c(0xEE)
                            .i(I::I32Eq)
                            .get(hi)
                            .c(0xEF)
                            .i(I::I32Eq)
                            .i(I::I32Or);
                        b.i(I::I32And);
                        b.if_();
                        b.c(r).i(I::Return);
                        b.end();
                    }
                }
                b.c(-1)
                    .c(1)
                    .get(x)
                    .get(y)
                    .i(I::I32LtU)
                    .i(I::Select)
                    .i(I::Return);
                b.end();
                b.inc(k).br(top);
                b.end().end();
                b.c(-1);
                b.get(na).get(nb).i(I::I32GtU);
                b.get(na).get(nb).i(I::I32LtU).i(I::Select);
                b.end();
                f
            }
            // __s_slice(dst, v, start, stop, step, flags, fast) -> bytes: `slice.indices` on code points, then
            // the selected code points (step != 0; the lowering raised ValueError for 0)
            H::Slice => {
                let (dst, v, start, stop, step, flags, fast) = (0, 1, 2, 3, 4, 5, 6);
                let (len, n, k) = (7, 8, 9);
                let (p, pos, out, w, j, by) = (10, 11, 12, 13, 14, 15);
                let cp2b = self.str_helper(H::Cp2b);
                let mut f = Function::new(vec![(3, L), (6, A)]);
                let cp = self.str_helper(H::Copy);
                let mut b = B::with_copy(&mut f, cp);
                vcplen(&mut b, v);
                b.i(I::I64ExtendI32U).set(len);
                b.get(step).c64(-i64::MAX).i(I::I64LtS);
                b.if_();
                b.c64(-i64::MAX).set(step);
                b.end();
                for (val, bit, neg, pos_default) in
                    [(start, 1, i64::MAX, 0i64), (stop, 2, i64::MIN, i64::MAX)]
                {
                    b.get(flags).c(bit).i(I::I32And).i(I::I32Eqz);
                    b.if_();
                    b.c64(neg)
                        .c64(pos_default)
                        .get(step)
                        .c64(0)
                        .i(I::I64LtS)
                        .i(I::Select)
                        .set(val);
                    b.end();
                    // PySlice_AdjustIndices
                    b.get(val).c64(0).i(I::I64LtS);
                    b.if_();
                    b.get(val).get(len).i(I::I64Add).set(val);
                    b.get(val).c64(0).i(I::I64LtS);
                    b.if_();
                    b.c64(-1)
                        .c64(0)
                        .get(step)
                        .c64(0)
                        .i(I::I64LtS)
                        .i(I::Select)
                        .set(val);
                    b.end();
                    b.els();
                    b.get(val).get(len).i(I::I64GeS);
                    b.if_();
                    b.get(len)
                        .c64(1)
                        .i(I::I64Sub)
                        .get(len)
                        .get(step)
                        .c64(0)
                        .i(I::I64LtS)
                        .i(I::Select)
                        .set(val);
                    b.end();
                    b.end();
                }
                // the slice length
                b.c64(0).set(n);
                b.get(step).c64(0).i(I::I64LtS);
                b.if_();
                b.get(stop).get(start).i(I::I64LtS);
                b.if_();
                b.get(start).get(stop).i(I::I64Sub).c64(1).i(I::I64Sub);
                b.c64(0)
                    .get(step)
                    .i(I::I64Sub)
                    .i(I::I64DivS)
                    .c64(1)
                    .i(I::I64Add)
                    .set(n);
                b.end();
                b.els();
                b.get(start).get(stop).i(I::I64LtS);
                b.if_();
                b.get(stop).get(start).i(I::I64Sub).c64(1).i(I::I64Sub);
                b.get(step).i(I::I64DivS).c64(1).i(I::I64Add).set(n);
                b.end();
                b.end();
                b.get(n).i(I::I64Eqz);
                b.if_();
                b.c64(0).i(I::Return);
                b.end();
                vptr(&mut b, v);
                b.set(p);
                b.get(fast);
                b.if_();
                // the ASCII arm: code point i is byte i
                b.get(step).c64(1).i(I::I64Eq);
                b.if_();
                b.get(dst);
                b.if_();
                b.get(dst)
                    .get(p)
                    .get(start)
                    .i(I::I32WrapI64)
                    .i(I::I32Add)
                    .get(n)
                    .i(I::I32WrapI64)
                    .copy();
                b.end();
                b.get(n).i(I::Return);
                b.end();
                b.get(dst);
                b.if_();
                b.c64(0).set(k);
                let brk = b.blk();
                let top = b.lp();
                b.get(k).get(n).i(I::I64GeS).br_if(brk);
                b.get(dst).get(k).i(I::I32WrapI64).i(I::I32Add);
                b.get(p)
                    .get(start)
                    .get(k)
                    .get(step)
                    .i(I::I64Mul)
                    .i(I::I64Add)
                    .i(I::I32WrapI64)
                    .i(I::I32Add)
                    .ld8();
                b.st8();
                b.get(k).c64(1).i(I::I64Add).set(k);
                b.br(top);
                b.end().end();
                b.end();
                b.get(n).i(I::Return);
                b.end();
                // the code-point walk
                b.get(v)
                    .get(start)
                    .i(I::I32WrapI64)
                    .c(0)
                    .call(cp2b)
                    .set(pos);
                b.c(0).set(out);
                b.c64(0).set(k);
                let brk = b.blk();
                let top = b.lp();
                b.get(k).get(n).i(I::I64GeS).br_if(brk);
                b.get(p).get(pos).i(I::I32Add).ld8().set(by);
                b.width(by).set(w);
                b.get(dst);
                b.if_();
                b.get(dst)
                    .get(out)
                    .i(I::I32Add)
                    .get(p)
                    .get(pos)
                    .i(I::I32Add)
                    .get(w)
                    .copy();
                b.end();
                b.get(out).get(w).i(I::I32Add).set(out);
                b.get(k).c64(1).i(I::I64Add).tee(k).get(n).i(I::I64LtS);
                b.if_();
                b.get(step).c64(0).i(I::I64GtS);
                b.if_();
                b.get(step).i(I::I32WrapI64).set(j);
                let b2 = b.blk();
                let t2 = b.lp();
                b.get(j).i(I::I32Eqz).br_if(b2);
                b.get(p).get(pos).i(I::I32Add).ld8().set(by);
                b.width(by).get(pos).i(I::I32Add).set(pos);
                b.get(j).c(1).i(I::I32Sub).set(j).br(t2);
                b.end().end();
                b.els();
                b.c64(0).get(step).i(I::I64Sub).i(I::I32WrapI64).set(j);
                let b2 = b.blk();
                let t2 = b.lp();
                b.get(j).i(I::I32Eqz).br_if(b2);
                // one code point back: skip the continuation bytes
                b.get(pos).c(1).i(I::I32Sub).set(pos);
                let b3 = b.blk();
                let t3 = b.lp();
                b.get(p)
                    .get(pos)
                    .i(I::I32Add)
                    .ld8()
                    .c(0xC0)
                    .i(I::I32And)
                    .c(0x80)
                    .i(I::I32Ne)
                    .br_if(b3);
                b.get(pos).c(1).i(I::I32Sub).set(pos).br(t3);
                b.end().end();
                b.get(j).c(1).i(I::I32Sub).set(j).br(t2);
                b.end().end();
                b.end();
                b.end();
                b.br(top);
                b.end().end();
                b.get(out).i(I::I64ExtendI32U).end();
                f
            }
            // __s_replace(dst, s, old, new, count, fast) -> bytes (count < 0: every occurrence; an empty `old`
            // inserts `new` at every code-point boundary, up to `count` times)
            H::Replace => {
                let (dst, s, old, new, count, fast) = (0, 1, 2, 3, 4, 5);
                let out = 6;
                let (sp, sn, op, on, np, nn, pos, m, w, by) = (7, 8, 9, 10, 11, 12, 13, 14, 15, 16);
                let search = self.str_helper(H::Search);
                let mut f = Function::new(vec![(1, L), (10, A)]);
                let cp = self.str_helper(H::Copy);
                let mut b = B::with_copy(&mut f, cp);
                for (x, pl, nl) in [(s, sp, sn), (old, op, on), (new, np, nn)] {
                    vptr(&mut b, x);
                    b.set(pl);
                    vlen(&mut b, x);
                    b.set(nl);
                }
                b.c64(0).set(out).c(0).set(pos);
                b.get(count).c64(0).i(I::I64LtS);
                b.if_();
                b.c64(i64::MAX).set(count);
                b.end();
                b.get(on).i(I::I32Eqz);
                b.if_();
                {
                    let brk = b.blk();
                    let top = b.lp();
                    b.get(count).i(I::I64Eqz).i(I::I32Eqz);
                    b.if_();
                    b.copy_if(dst, Some(out), None, np, nn);
                    b.get(out).get(nn).i(I::I64ExtendI32U).i(I::I64Add).set(out);
                    b.get(count).c64(1).i(I::I64Sub).set(count);
                    b.end();
                    b.get(pos).get(sn).i(I::I32GeU).br_if(brk);
                    b.get(sp).get(pos).i(I::I32Add).set(m);
                    b.get(m).ld8().set(by);
                    b.c(1);
                    b.width(by);
                    b.get(fast).i(I::Select).set(w);
                    b.copy_if(dst, Some(out), None, m, w);
                    b.get(out).get(w).i(I::I64ExtendI32U).i(I::I64Add).set(out);
                    b.get(pos).get(w).i(I::I32Add).set(pos);
                    b.br(top);
                    b.end().end();
                }
                b.els();
                {
                    // `slen < len1` in code points, or `maxchar < maxchar_str1` ("substring too wide to be present"):
                    // nothing to replace, no search (the loop below copies `s`)
                    cp_longer(&mut b, s, old);
                    self.maxchar_wider(&mut b, s, old);
                    b.i(I::I32Or);
                    b.if_();
                    b.c64(0).set(count);
                    b.end();
                    let brk = b.blk();
                    let top = b.lp();
                    b.get(count).i(I::I64Eqz).br_if(brk);
                    b.get(sp)
                        .get(pos)
                        .get(sn)
                        .get(op)
                        .get(on)
                        .c(0)
                        .call(search)
                        .tee(m);
                    b.c(0).i(I::I32LtS).br_if(brk);
                    // s[pos:m], then new
                    b.get(m).get(pos).i(I::I32Sub).set(w);
                    b.get(sp).get(pos).i(I::I32Add).set(by);
                    b.copy_if(dst, Some(out), None, by, w);
                    b.get(out).get(w).i(I::I64ExtendI32U).i(I::I64Add).set(out);
                    b.copy_if(dst, Some(out), None, np, nn);
                    b.get(out).get(nn).i(I::I64ExtendI32U).i(I::I64Add).set(out);
                    b.get(m).get(on).i(I::I32Add).set(pos);
                    b.get(count).c64(1).i(I::I64Sub).set(count);
                    b.br(top);
                    b.end().end();
                    b.get(sn).get(pos).i(I::I32Sub).set(w);
                    b.get(sp).get(pos).i(I::I32Add).set(by);
                    b.copy_if(dst, Some(out), None, by, w);
                    b.get(out).get(w).i(I::I64ExtendI32U).i(I::I64Add).set(out);
                }
                b.end();
                b.get(out).end();
                f
            }
            // __s_strip(s, chars, mode) -> (lo << 32) | hi, the byte range kept (mode 1 = left, 2 = right, 3 =
            // both); a code point is stripped iff its bytes occur in `chars` (self-synchronisation)
            H::Strip => {
                let (s, chars, mode) = (0, 1, 2);
                let (sp, sn, cp, cn, lo, hi, w, k, by) = (3, 4, 5, 6, 7, 8, 9, 10, 11);
                let search = self.str_helper(H::Search);
                let mut f = Function::new(vec![(9, A)]);
                let mut b = B::new(&mut f);
                vptr(&mut b, s);
                b.set(sp);
                vlen(&mut b, s);
                b.set(sn);
                vptr(&mut b, chars);
                b.set(cp);
                vlen(&mut b, chars);
                b.set(cn);
                b.c(0).set(lo).get(sn).set(hi);
                b.get(mode).c(1).i(I::I32And);
                b.if_();
                let brk = b.blk();
                let top = b.lp();
                b.get(lo).get(hi).i(I::I32GeU).br_if(brk);
                b.get(sp).get(lo).i(I::I32Add).tee(k).ld8().set(by);
                b.width(by).set(w);
                b.get(cp)
                    .c(0)
                    .get(cn)
                    .get(k)
                    .get(w)
                    .c(0)
                    .call(search)
                    .c(0)
                    .i(I::I32LtS)
                    .br_if(brk);
                b.get(lo).get(w).i(I::I32Add).set(lo);
                b.br(top);
                b.end().end();
                b.end();
                b.get(mode).c(2).i(I::I32And);
                b.if_();
                let brk = b.blk();
                let top = b.lp();
                b.get(hi).get(lo).i(I::I32LeU).br_if(brk);
                b.get(hi).c(1).i(I::I32Sub).set(k);
                let b2 = b.blk();
                let t2 = b.lp();
                b.get(sp)
                    .get(k)
                    .i(I::I32Add)
                    .ld8()
                    .c(0xC0)
                    .i(I::I32And)
                    .c(0x80)
                    .i(I::I32Ne)
                    .br_if(b2);
                b.get(k).c(1).i(I::I32Sub).set(k).br(t2);
                b.end().end();
                b.get(hi).get(k).i(I::I32Sub).set(w);
                b.get(cp)
                    .c(0)
                    .get(cn)
                    .get(sp)
                    .get(k)
                    .i(I::I32Add)
                    .get(w)
                    .c(0)
                    .call(search);
                b.c(0).i(I::I32LtS).br_if(brk);
                b.get(k).set(hi);
                b.br(top);
                b.end().end();
                b.end();
                b.get(lo).i(I::I64ExtendI32U).c64(32).i(I::I64Shl);
                b.get(hi).i(I::I64ExtendI32U).i(I::I64Or).end();
                f
            }
            // __s_affix(s, p, suffix) -> the byte range of s.removeprefix(p) / s.removesuffix(p)
            H::Affix => {
                let (s, p, suffix) = (0, 1, 2);
                let (sp, sn, pp, pn, k, off) = (3, 4, 5, 6, 7, 8);
                let mut f = Function::new(vec![(6, A)]);
                let mut b = B::new(&mut f);
                vptr(&mut b, s);
                b.set(sp);
                vlen(&mut b, s);
                b.set(sn);
                vptr(&mut b, p);
                b.set(pp);
                vlen(&mut b, p);
                b.set(pn);
                let whole = |b: &mut B| {
                    b.get(sn).i(I::I64ExtendI32U).i(I::Return);
                };
                b.get(pn).get(sn).i(I::I32GtU);
                b.if_();
                whole(&mut b);
                b.end();
                b.get(sn)
                    .get(pn)
                    .i(I::I32Sub)
                    .c(0)
                    .get(suffix)
                    .i(I::Select)
                    .set(off);
                b.c(0).set(k);
                let brk = b.blk();
                let top = b.lp();
                b.get(k).get(pn).i(I::I32GeU).br_if(brk);
                b.get(sp).get(off).i(I::I32Add).get(k).i(I::I32Add).ld8();
                b.get(pp).get(k).i(I::I32Add).ld8().i(I::I32Ne);
                b.if_();
                whole(&mut b);
                b.end();
                b.inc(k).br(top);
                b.end().end();
                b.get(suffix);
                b.if_r(ValType::I64);
                b.get(sn).get(pn).i(I::I32Sub).i(I::I64ExtendI32U);
                b.els();
                b.get(pn).i(I::I64ExtendI32U).c64(32).i(I::I64Shl);
                b.get(sn).i(I::I64ExtendI32U).i(I::I64Or);
                b.end();
                b.end();
                f
            }
            // __s_pad(dst, s, left, right, fill, zsign) -> bytes: `left` fills, s, `right` fills; fill 0 = the
            // byte ' ' (or '0' with zsign = 1, zfill, whose sign moves to the front)
            H::Pad => {
                let (dst, s, left, right, fill, zsign) = (0, 1, 2, 3, 4, 5);
                let out = 6;
                let (fp, fnn, k, sp, sn, o, by) = (7, 8, 9, 10, 11, 12, 13);
                let mut f = Function::new(vec![(1, L), (7, A)]);
                let cp = self.str_helper(H::Copy);
                let mut b = B::with_copy(&mut f, cp);
                b.get(fill);
                b.if_();
                vptr(&mut b, fill);
                b.set(fp);
                vlen(&mut b, fill);
                b.set(fnn);
                b.els();
                b.c(1).set(fnn);
                b.end();
                vptr(&mut b, s);
                b.set(sp);
                vlen(&mut b, s);
                b.set(sn);
                b.get(left).get(right).i(I::I32Add).i(I::I64ExtendI32U);
                b.get(fnn).i(I::I64ExtendI32U).i(I::I64Mul);
                b.get(sn).i(I::I64ExtendI32U).i(I::I64Add).set(out);
                b.get(dst);
                b.if_();
                b.c(0).set(o);
                let fills = |b: &mut B, count: u32| {
                    b.c(0).set(k);
                    let brk = b.blk();
                    let top = b.lp();
                    b.get(k).get(count).i(I::I32GeU).br_if(brk);
                    b.get(fill);
                    b.if_();
                    b.get(dst).get(o).i(I::I32Add).get(fp).get(fnn).copy();
                    b.els();
                    b.get(dst)
                        .get(o)
                        .i(I::I32Add)
                        .c(b'0' as i32)
                        .c(b' ' as i32)
                        .get(zsign)
                        .i(I::Select)
                        .st8();
                    b.end();
                    b.get(o).get(fnn).i(I::I32Add).set(o);
                    b.inc(k).br(top);
                    b.end().end();
                };
                fills(&mut b, left);
                b.get(dst).get(o).i(I::I32Add).get(sp).get(sn).copy();
                b.get(o).get(sn).i(I::I32Add).set(o);
                fills(&mut b, right);
                b.get(zsign)
                    .get(left)
                    .c(0)
                    .i(I::I32GtS)
                    .i(I::I32And)
                    .get(sn)
                    .c(0)
                    .i(I::I32GtU)
                    .i(I::I32And);
                b.if_();
                b.get(dst).get(left).i(I::I32Add).ld8().set(by);
                b.get(by)
                    .c(b'+' as i32)
                    .i(I::I32Eq)
                    .get(by)
                    .c(b'-' as i32)
                    .i(I::I32Eq)
                    .i(I::I32Or);
                b.if_();
                b.get(dst).get(by).st8();
                b.get(dst).get(left).i(I::I32Add).c(b'0' as i32).st8();
                b.end();
                b.end();
                b.end();
                b.get(out).end();
                f
            }
            // __s_repeat(dst, s, n) -> bytes of n copies (n > 0; the lowering bounded the size)
            H::Repeat => {
                let (dst, s, n) = (0, 1, 2);
                let (sp, sn, k, o) = (3, 4, 5, 6);
                let mut f = Function::new(vec![(4, A)]);
                let cp = self.str_helper(H::Copy);
                let mut b = B::with_copy(&mut f, cp);
                vptr(&mut b, s);
                b.set(sp);
                vlen(&mut b, s);
                b.set(sn);
                b.get(dst);
                b.if_();
                b.c(0).set(k).c(0).set(o);
                let brk = b.blk();
                let top = b.lp();
                b.get(k).get(n).i(I::I32GeU).br_if(brk);
                b.get(dst).get(o).i(I::I32Add).get(sp).get(sn).copy();
                b.get(o).get(sn).i(I::I32Add).set(o);
                b.inc(k).br(top);
                b.end().end();
                b.end();
                b.get(sn)
                    .i(I::I64ExtendI32U)
                    .get(n)
                    .i(I::I64ExtendI32U)
                    .i(I::I64Mul)
                    .end();
                f
            }
            // __s_join(dst, sep, list) -> bytes of sep.join(list)
            H::Join => {
                let (dst, sep, list) = (0, 1, 2);
                let out = 3;
                let (n, k, e, sp, sn, o, ep, en) = (4, 5, 6, 7, 8, 9, 10, 11);
                let mut f = Function::new(vec![(1, L), (8, A)]);
                let cp = self.str_helper(H::Copy);
                let mut b = B::with_copy(&mut f, cp);
                b.get(list).ld(0).set(n);
                vptr(&mut b, sep);
                b.set(sp);
                vlen(&mut b, sep);
                b.set(sn);
                b.c64(0).set(out).c(0).set(o).c(0).set(k);
                let brk = b.blk();
                let top = b.lp();
                b.get(k).get(n).i(I::I32GeU).br_if(brk);
                b.get(k);
                b.if_();
                b.copy_if(dst, None, Some(o), sp, sn);
                b.get(o).get(sn).i(I::I32Add).set(o);
                b.get(out).get(sn).i(I::I64ExtendI32U).i(I::I64Add).set(out);
                b.end();
                b.elem(list, k).ld(0).set(e);
                vptr(&mut b, e);
                b.set(ep);
                vlen(&mut b, e);
                b.set(en);
                b.copy_if(dst, None, Some(o), ep, en);
                b.get(o).get(en).i(I::I32Add).set(o);
                b.get(out).get(en).i(I::I64ExtendI32U).i(I::I64Add).set(out);
                b.inc(k).br(top);
                b.end().end();
                b.get(out).end();
                f
            }
            // __s_copy(dst, src, n): `memory.copy`'s semantics (a memmove) at a short copy's cost. For n <= 64 bytes
            // of non-overlapping ranges, the small-size memcpy shapes: two 8-byte words at 0 and n - 8 (8 <= n <= 16);
            // an 8-byte word loop and one last (overlapping) word at n - 8 (16 < n); two 4-byte words at 0 and n - 4 (4 <= n < 8); three bytes at 0, n / 2, n - 1
            // (1 <= n < 4). Anything else (longer, or overlapping) is one `memory.copy` -- an out-of-line call in the
            // engines (about 4 ns), which dominated the per-character work of a kernel.
            H::Copy => {
                let (dst, src, n, i) = (0, 1, 2, 3);
                let mut f = Function::new(vec![(1, A)]);
                let mut b = B::new(&mut f);
                // n <= 64 && (dst + n <= src || src + n <= dst)
                b.get(n).c(64).i(I::I32LeU);
                b.get(dst).get(n).i(I::I32Add).get(src).i(I::I32LeU);
                b.get(src).get(n).i(I::I32Add).get(dst).i(I::I32LeU);
                b.i(I::I32Or).i(I::I32And);
                b.if_();
                {
                    let no_tail = str_fault("str_copy_no_tail");
                    b.get(n).c(8).i(I::I32GeU);
                    b.if_();
                    // 8 <= n <= 16: two (overlapping) words at 0 and n - 8, no loop
                    b.get(n).c(16).i(I::I32LeU);
                    b.if_();
                    b.get(dst).get(src).i(I::I64Load(mem(0, 0)));
                    b.i(I::I64Store(mem(0, 0)));
                    if !no_tail {
                        b.get(dst).get(n).i(I::I32Add).c(8).i(I::I32Sub);
                        b.get(src)
                            .get(n)
                            .i(I::I32Add)
                            .c(8)
                            .i(I::I32Sub)
                            .i(I::I64Load(mem(0, 0)));
                        b.i(I::I64Store(mem(0, 0)));
                    }
                    b.i(I::Return);
                    b.end();
                    b.c(0).set(i);
                    let brk = b.blk();
                    let top = b.lp();
                    b.get(i).c(8).i(I::I32Add).get(n).i(I::I32GtU).br_if(brk);
                    b.get(dst).get(i).i(I::I32Add);
                    b.get(src).get(i).i(I::I32Add).i(I::I64Load(mem(0, 0)));
                    b.i(I::I64Store(mem(0, 0)));
                    b.get(i).c(8).i(I::I32Add).set(i);
                    b.br(top);
                    b.end().end();
                    if !no_tail {
                        // the last word, overlapping the loop's (MUTANT `str_copy_no_tail`: dropped, in both arms)
                        b.get(dst).get(n).i(I::I32Add).c(8).i(I::I32Sub);
                        b.get(src)
                            .get(n)
                            .i(I::I32Add)
                            .c(8)
                            .i(I::I32Sub)
                            .i(I::I64Load(mem(0, 0)));
                        b.i(I::I64Store(mem(0, 0)));
                    }
                    b.i(I::Return);
                    b.end();
                    b.get(n).c(4).i(I::I32GeU);
                    b.if_();
                    b.get(dst)
                        .get(src)
                        .i(I::I32Load(mem(0, 0)))
                        .i(I::I32Store(mem(0, 0)));
                    b.get(dst).get(n).i(I::I32Add).c(4).i(I::I32Sub);
                    b.get(src)
                        .get(n)
                        .i(I::I32Add)
                        .c(4)
                        .i(I::I32Sub)
                        .i(I::I32Load(mem(0, 0)));
                    b.i(I::I32Store(mem(0, 0)));
                    b.i(I::Return);
                    b.end();
                    b.get(n);
                    b.if_();
                    b.get(dst).get(src).ld8().st8();
                    b.get(dst).get(n).c(1).i(I::I32ShrU).i(I::I32Add);
                    b.get(src)
                        .get(n)
                        .c(1)
                        .i(I::I32ShrU)
                        .i(I::I32Add)
                        .ld8()
                        .st8();
                    b.get(dst).get(n).i(I::I32Add).c(1).i(I::I32Sub);
                    b.get(src).get(n).i(I::I32Add).c(1).i(I::I32Sub).ld8().st8();
                    b.end();
                    b.i(I::Return);
                }
                b.end();
                b.get(dst).get(src).get(n).i(I::MemoryCopy {
                    dst_mem: 0,
                    src_mem: 0,
                });
                b.end();
                f
            }
            // __s_contains(h, n) -> 1 iff `n in h` (Objects/unicodeobject.c:PyUnicode_Contains): an empty needle is
            // found (stringlib/find.h); a needle longer than the haystack is not; a ONE-byte needle is a byte scan
            // (stringlib/fastsearch.h:find_char, a memchr); any other needle goes to the substring search. Bytes
            // decide: in valid UTF-8 a byte match of a whole valid needle is a code-point match (self-synchronisation).
            H::Contains => {
                let (h, n) = (0, 1);
                let (hp, hn, np, nn, e, c) = (2, 3, 4, 5, 6, 7);
                let search = self.str_helper(H::Search);
                let mut f = Function::new(vec![(6, A)]);
                let mut b = B::new(&mut f);
                vlen(&mut b, n);
                b.tee(nn).i(I::I32Eqz);
                b.if_();
                b.c(1).i(I::Return);
                b.end();
                // `kind1 < kind2`, then `len1 < len2` in code points: not found, no search (a needle may have more
                // code points than the haystack and fewer bytes)
                self.kind_wider(&mut b, h, n);
                cp_longer(&mut b, h, n);
                b.i(I::I32Or);
                vlen(&mut b, h);
                b.tee(hn).get(nn).i(I::I32LtU);
                b.i(I::I32Or);
                b.if_();
                b.c(0).i(I::Return);
                b.end();
                vptr(&mut b, h);
                b.set(hp);
                vptr(&mut b, n);
                b.set(np);
                b.get(nn).c(1).i(I::I32Eq);
                b.if_();
                b.get(np).ld8().set(c);
                b.get(hp).get(hn).i(I::I32Add).set(e);
                let brk = b.blk();
                let top = b.lp();
                b.get(hp).get(e).i(I::I32GeU).br_if(brk);
                b.get(hp).ld8().get(c).i(I::I32Eq);
                b.if_();
                b.c(1).i(I::Return);
                b.end();
                b.inc(hp).br(top);
                b.end().end();
                b.c(0).i(I::Return);
                b.end();
                b.get(hp)
                    .c(0)
                    .get(hn)
                    .get(np)
                    .get(nn)
                    .c(0)
                    .call(search)
                    .c(0)
                    .i(I::I32GeS);
                b.end();
                f
            }
            // __s_in_list(list, v) -> 1 iff an element equals v
            H::InList => {
                let (list, v, n, k) = (0, 1, 2, 3);
                let cmp = self.str_helper(H::Cmp);
                let mut f = Function::new(vec![(2, A)]);
                let mut b = B::new(&mut f);
                b.get(list).ld(0).set(n).c(0).set(k);
                let brk = b.blk();
                let top = b.lp();
                b.get(k).get(n).i(I::I32GeU).br_if(brk);
                b.elem(list, k).ld(0).get(v).call(cmp).i(I::I32Eqz);
                b.if_();
                b.c(1).i(I::Return);
                b.end();
                b.inc(k).br(top);
                b.end().end();
                b.c(0).end();
                f
            }
            // __l_new(cap) -> an empty in-kernel list: the STABLE 16-byte header `[len 0][cap][data]` with its
            // data array `[view; cap]` right behind it (one 8-aligned allocation, sized through the bound)
            H::ListNew => {
                let (cap, l) = (0, 1);
                let bound = self.str_helper(H::SizeBound);
                let mut f = Function::new(vec![(1, A)]);
                let mut b = B::new(&mut f);
                b.align8();
                b.get(cap)
                    .i(I::I64ExtendI32U)
                    .c64(4)
                    .c64(i64::from(LIST_HEADER))
                    .call(bound)
                    .call(self.alloc_func_idx)
                    .set(l);
                b.get(l).c(0).st(LIST_LEN);
                b.get(l).get(cap).st(LIST_CAP);
                b.get(l).get(l).c(LIST_HEADER).i(I::I32Add).st(LIST_DATA);
                b.get(l).end();
                f
            }
            // __l_append(list, v) -> the list (the SAME address always: on growth only the data array is
            // reallocated — capacity doubled, elements copied — and the header's `data` / `cap` rewritten, so
            // every holder of the list sees the appended element; review r1 B1)
            H::ListAppend => {
                let (list, v, n, cap, nd) = (0, 1, 2, 3, 4);
                let bound = self.str_helper(H::SizeBound);
                let mut f = Function::new(vec![(3, A)]);
                let mut b = B::new(&mut f);
                b.get(list).ld(LIST_LEN).set(n);
                b.get(list).ld(LIST_CAP).set(cap);
                if !str_fault("str_list_no_grow") {
                    b.get(n).get(cap).i(I::I32GeU);
                    b.if_();
                    // cap = max(2 cap, 4); data = alloc(cap * 4) (bounded), the old elements copied
                    b.get(cap)
                        .c(1)
                        .i(I::I32Shl)
                        .c(4)
                        .get(cap)
                        .c(1)
                        .i(I::I32Shl)
                        .c(4)
                        .i(I::I32GtU);
                    b.i(I::Select).set(cap);
                    if str_fault("str_list_relocating_append") {
                        // MUTANT (review r1 B1, the pre-fix shape): growth allocates a NEW list (header + data)
                        // and returns ITS address — only the appending local follows; an alias / the `for`
                        // loop's iterated temp keeps the old, still-readable header
                        let new = self.str_helper(H::ListNew);
                        b.get(cap).call(new).set(nd);
                        b.get(nd)
                            .ld(LIST_DATA)
                            .get(list)
                            .ld(LIST_DATA)
                            .get(n)
                            .c(4)
                            .i(I::I32Mul)
                            .copy();
                        b.get(nd).set(list);
                    } else {
                        b.align8();
                        b.get(cap)
                            .i(I::I64ExtendI32U)
                            .c64(4)
                            .c64(0)
                            .call(bound)
                            .call(self.alloc_func_idx)
                            .set(nd);
                        b.get(nd)
                            .get(list)
                            .ld(LIST_DATA)
                            .get(n)
                            .c(4)
                            .i(I::I32Mul)
                            .copy();
                        b.get(list).get(nd).st(LIST_DATA);
                        b.get(list).get(cap).st(LIST_CAP);
                    }
                    b.end();
                }
                b.elem(list, n).get(v).st(0);
                b.get(list).get(n).c(1).i(I::I32Add).st(LIST_LEN);
                b.get(list).end();
                f
            }
            // __l_reverse(list): in place
            H::ListReverse => {
                let (list, lo, hi, t) = (0, 1, 2, 3);
                let mut f = Function::new(vec![(3, A)]);
                let mut b = B::new(&mut f);
                b.c(0).set(lo);
                b.get(list).ld(LIST_LEN).c(1).i(I::I32Sub).set(hi);
                let brk = b.blk();
                let top = b.lp();
                b.get(lo).get(hi).i(I::I32GeS).br_if(brk);
                b.elem(list, lo).ld(0).set(t);
                b.elem(list, lo);
                b.elem(list, hi).ld(0).st(0);
                b.elem(list, hi).get(t).st(0);
                b.inc(lo);
                b.get(hi).c(1).i(I::I32Sub).set(hi).br(top);
                b.end().end();
                b.end();
                f
            }
            // __s_bound(n, w, add) -> the i32 byte count `n * w + add` (n, w, add >= 0), or a LOUD `unreachable`
            // when it exceeds i32::MAX — checked WITHOUT a wrapping multiply (`n > i32::MAX / w` first), the ONE
            // size-bound authority of R-A4-31 / R-A4-81 (review r1 B2). The `str_wrapping_bound` mutant keeps
            // only the post-multiply test (the pre-fix shape: `'abcd' * 2**62` passed it as 0).
            H::SizeBound => {
                let (n, w, add, t) = (0, 1, 2, 3);
                let mut f = Function::new(vec![(1, L)]);
                let mut b = B::new(&mut f);
                if !str_fault("str_wrapping_bound") {
                    b.get(w).i(I::I64Eqz);
                    b.if_r(ValType::I32);
                    b.c(0);
                    b.els();
                    b.get(n)
                        .c64(i32::MAX as i64)
                        .get(w)
                        .i(I::I64DivU)
                        .i(I::I64GtU);
                    b.end();
                    b.if_();
                    b.i(I::Unreachable);
                    b.end();
                }
                b.get(n).get(w).i(I::I64Mul).get(add).i(I::I64Add).tee(t);
                b.c64(i32::MAX as i64);
                // (the mutant keeps the pad family's pre-fix SIGNED test, which a wrapped-negative product passes)
                b.i(if str_fault("str_wrapping_bound") {
                    I::I64GtS
                } else {
                    I::I64GtU
                });
                b.if_();
                b.i(I::Unreachable);
                b.end();
                b.get(t).i(I::I32WrapI64).end();
                f
            }
            // __s_ord(v) -> the code point of a one-code-point view
            H::Ord => {
                let (v, p, b0) = (0, 1, 2);
                let mut f = Function::new(vec![(2, A)]);
                let mut b = B::new(&mut f);
                vptr(&mut b, v);
                b.set(p);
                b.get(p).ld8().set(b0);
                let byte = |b: &mut B, k: i32| {
                    b.get(p).c(k).i(I::I32Add).ld8().c(0x3F).i(I::I32And);
                };
                b.get(b0).c(0x80).i(I::I32LtU);
                b.if_r(ValType::I32);
                b.get(b0);
                b.els();
                b.get(b0).c(0xE0).i(I::I32LtU);
                b.if_r(ValType::I32);
                b.get(b0).c(0x1F).i(I::I32And).c(6).i(I::I32Shl);
                byte(&mut b, 1);
                b.i(I::I32Or);
                b.els();
                b.get(b0).c(0xF0).i(I::I32LtU);
                b.if_r(ValType::I32);
                b.get(b0).c(0x0F).i(I::I32And).c(12).i(I::I32Shl);
                byte(&mut b, 1);
                b.c(6).i(I::I32Shl).i(I::I32Or);
                byte(&mut b, 2);
                b.i(I::I32Or);
                b.els();
                b.get(b0).c(0x07).i(I::I32And).c(18).i(I::I32Shl);
                byte(&mut b, 1);
                b.c(12).i(I::I32Shl).i(I::I32Or);
                byte(&mut b, 2);
                b.c(6).i(I::I32Shl).i(I::I32Or);
                byte(&mut b, 3);
                b.i(I::I32Or);
                b.end();
                b.end();
                b.end();
                b.i(I::I64ExtendI32U).end();
                f
            }
            // __s_ord_msg(n) -> the `[u32 len][bytes]` record of ord()'s TypeError text for length n
            H::OrdMsg => {
                let (n, rec, nd, t, pos, pre, post) = (0, 1, 2, 3, 4, 5, 6);
                let pre_off = self.string_dedup.get(MSG_ORD_PRE).copied().unwrap_or(0);
                let post_off = self.string_dedup.get(MSG_ORD_POST).copied().unwrap_or(0);
                let (pl, sl) = (MSG_ORD_PRE.len() as i32, MSG_ORD_POST.len() as i32);
                let mut f = Function::new(vec![(6, A)]);
                let cp = self.str_helper(H::Copy);
                let mut b = B::with_copy(&mut f, cp);
                b.c(1).set(nd).get(n).set(t);
                let brk = b.blk();
                let top = b.lp();
                b.get(t).c(10).i(I::I32LtU).br_if(brk);
                b.get(t).c(10).i(I::I32DivU).set(t);
                b.inc(nd).br(top);
                b.end().end();
                b.c(pl + sl + 4)
                    .get(nd)
                    .i(I::I32Add)
                    .call(self.alloc_func_idx)
                    .set(rec);
                b.get(rec).c(pl + sl).get(nd).i(I::I32Add).st(0);
                b.c(pre_off as i32 + 4)
                    .set(pre)
                    .c(post_off as i32 + 4)
                    .set(post);
                b.get(rec).c(4).i(I::I32Add).get(pre).c(pl).copy();
                b.get(rec)
                    .c(4 + pl)
                    .i(I::I32Add)
                    .get(nd)
                    .i(I::I32Add)
                    .get(post)
                    .c(sl)
                    .copy();
                b.get(rec)
                    .c(3 + pl)
                    .i(I::I32Add)
                    .get(nd)
                    .i(I::I32Add)
                    .set(pos);
                let brk = b.blk();
                let top = b.lp();
                b.get(pos)
                    .get(n)
                    .c(10)
                    .i(I::I32RemU)
                    .c(b'0' as i32)
                    .i(I::I32Add)
                    .st8();
                b.get(n).c(10).i(I::I32DivU).tee(n).i(I::I32Eqz).br_if(brk);
                b.get(pos).c(1).i(I::I32Sub).set(pos).br(top);
                b.end().end();
                b.get(rec).end();
                f
            }
        }
    }
}

/// ADJUST_INDICES for `end` (i64 locals).
/// The byte length from which a str iteration takes its ASCII characters from the one-character cache.
const CP_CACHE_MIN: i32 = 32;

/// The locals of the invocation's one-character view cache (`WasmEmitter::emit_cp_view`).
#[derive(Clone, Copy)]
struct CpCache {
    list: u32,
    lo: u32,
    hi: u32,
    bit: u32,
}

/// The exact 128-bit byte set `(bits 0-63, bits 64-127)` of a str LITERAL whose bytes are all ASCII (`None` for
/// any other operand): the one-byte arm of `x in "<literal>"`.
fn ascii_literal_set(e: &Expr) -> Option<(i64, i64)> {
    let ExprKind::StringLiteral(text) = &e.kind else {
        return None;
    };
    let (mut lo, mut hi) = (0u64, 0u64);
    for &byte in text.as_bytes() {
        match byte {
            0..=63 => lo |= 1 << byte,
            64..=127 => hi |= 1 << (byte - 64),
            _ => return None,
        }
    }
    Some((lo as i64, hi as i64))
}

fn adjust_end(b: &mut B, end: u32, len: u32) {
    b.get(end).get(len).i(I::I64GtS);
    b.if_();
    b.get(len).set(end);
    b.els();
    b.get(end).c64(0).i(I::I64LtS);
    b.if_();
    b.get(end).get(len).i(I::I64Add).set(end);
    b.get(end).c64(0).i(I::I64LtS);
    b.if_();
    b.c64(0).set(end);
    b.end();
    b.end();
    b.end();
}

/// ADJUST_INDICES for `start` (never clamped to len: `start > len` is "not found").
fn adjust_start(b: &mut B, start: u32, len: u32) {
    b.get(start).c64(0).i(I::I64LtS);
    b.if_();
    b.get(start).get(len).i(I::I64Add).set(start);
    b.get(start).c64(0).i(I::I64LtS);
    b.if_();
    b.c64(0).set(start);
    b.end();
    b.end();
}

/// The str kinds of the codegen: a view, a `str | None`, an in-kernel `list[str]`, a `tuple[str, ...]`.
pub(crate) fn is_str_kind(t: &WasmType) -> bool {
    match t {
        WasmType::Ptr | WasmType::OptStr => true,
        WasmType::PtrList(e) => **e == WasmType::Ptr,
        WasmType::PtrTuple(es) => es.iter().all(|e| *e == WasmType::Ptr),
        _ => false,
    }
}

fn str_list() -> WasmType {
    WasmType::PtrList(Box::new(WasmType::Ptr))
}

/// The producer methods (a `str` result) and the others (their result type).
fn method_type(attr: &str) -> Option<WasmType> {
    Some(match attr {
        "find" | "rfind" | "index" | "rindex" | "count" => WasmType::I64,
        "startswith" | "endswith" | "isascii" | "isalpha" | "isdigit" | "isdecimal"
        | "isnumeric" | "isalnum" | "isspace" | "isupper" | "islower" | "istitle"
        | "isprintable" | "isidentifier" => WasmType::I32,
        "split" | "rsplit" | "splitlines" => str_list(),
        "partition" | "rpartition" => WasmType::PtrTuple(vec![WasmType::Ptr; 3]),
        "replace" | "removeprefix" | "removesuffix" | "join" | "strip" | "lstrip" | "rstrip"
        | "zfill" | "ljust" | "rjust" | "center" | "lower" | "upper" | "casefold" | "title"
        | "capitalize" | "swapcase" | "translate" => WasmType::Ptr,
        _ => return None,
    })
}

// ------------------------------------------------------------------------------------------------ the lowerings
impl WasmEmitter {
    /// Is `n` the builtin of that name in this function (not a user def, not a local)?
    fn str_builtin(&self, n: &str, ctx: &FuncContext) -> bool {
        !self.user_def_names.contains(n)
            && ctx.get_local(n).is_none()
            && !self.func_info.contains_key(n)
    }

    /// THE str-kernel typer override (build plan O-3): the WASM type of every str-owned form; `None` for every
    /// other expression (the numeric typer answers).
    pub(super) fn str_type_of(&self, e: &Expr, ctx: &FuncContext) -> Option<WasmType> {
        use WasmType as W;
        let ty = |x: &Expr| self.expr_type(x, ctx);
        match &e.kind {
            ExprKind::StringLiteral(_) => Some(W::Ptr),
            ExprKind::Name(n) => ctx.get_local(n).map(|(_, t)| t).filter(is_str_kind),
            ExprKind::IfExpr { .. } => self.str_conditional_type(e, ctx),
            ExprKind::BinOp { left, op, right } => {
                let (l, r) = (ty(left), ty(right));
                match op {
                    BinOp::Add if l == W::Ptr && r == W::Ptr => Some(W::Ptr),
                    BinOp::Mul
                        if (l == W::Ptr && matches!(r, W::I64 | W::I32))
                            || (r == W::Ptr && matches!(l, W::I64 | W::I32)) =>
                    {
                        Some(W::Ptr)
                    }
                    BinOp::Or
                        if matches!(l, W::Ptr | W::OptStr) && matches!(r, W::Ptr | W::OptStr) =>
                    {
                        Some(if r == W::Ptr { W::Ptr } else { W::OptStr })
                    }
                    BinOp::And
                        if matches!(l, W::Ptr | W::OptStr) && matches!(r, W::Ptr | W::OptStr) =>
                    {
                        Some(if l == W::Ptr && r == W::Ptr {
                            W::Ptr
                        } else {
                            W::OptStr
                        })
                    }
                    BinOp::In | BinOp::NotIn if l == W::Ptr => Some(W::I32),
                    _ => None,
                }
            }
            ExprKind::Compare { left, comparisons } if comparisons.len() == 1 => {
                let (op, re) = &comparisons[0];
                let (l, r) = (ty(left), ty(re));
                match op {
                    BinOp::In | BinOp::NotIn if l == W::Ptr && is_str_kind(&r) => Some(W::I32),
                    // plan O-9: `x is None` / `x is not None` on a `str` / `str | None` value (review r1 OQ-A)
                    BinOp::Is | BinOp::IsNot
                        if matches!(l, W::Ptr | W::OptStr) && str_binder::is_none_literal(re) =>
                    {
                        Some(W::I32)
                    }
                    _ if l == W::Ptr && r == W::Ptr => Some(W::I32),
                    _ => None,
                }
            }
            ExprKind::UnaryOp {
                op: UnaryOp::Not,
                operand,
            } if is_str_kind(&ty(operand)) => Some(W::I32),
            ExprKind::Subscript { value, .. } => match ty(value) {
                W::Ptr => Some(W::Ptr),
                t if is_str_kind(&t) && t != W::OptStr => Some(W::Ptr),
                _ => None,
            },
            ExprKind::Call { func, args, .. } => match &func.kind {
                ExprKind::Attribute { value, attr, .. } if ty(value) == W::Ptr => method_type(attr),
                ExprKind::Name(n) if self.str_builtin(n, ctx) => {
                    match (n.as_str(), args.as_slice()) {
                        ("len", [a]) if is_str_kind(&ty(a)) => Some(W::I64),
                        ("ord", [a]) if ty(a) == W::Ptr => Some(W::I64),
                        // E9 (admitted by the typed str checker in engine modules only)
                        ("int", [a] | [a, _]) if ty(a) == W::Ptr => Some(W::I64),
                        ("float", [a]) if ty(a) == W::Ptr => Some(W::F64),
                        ("bool", [a]) if is_str_kind(&ty(a)) => Some(W::I32),
                        ("isinstance", [a, _]) if matches!(ty(a), W::Ptr | W::OptStr) => {
                            Some(W::I32)
                        }
                        _ => None,
                    }
                }
                _ => None,
            },
            ExprKind::List(elts) if elts.iter().all(|x| ty(x) == W::Ptr) => Some(str_list()),
            ExprKind::Tuple(elts) if !elts.is_empty() && elts.iter().all(|x| ty(x) == W::Ptr) => {
                Some(W::PtrTuple(vec![W::Ptr; elts.len()]))
            }
            ExprKind::ListComp { .. } | ExprKind::GeneratorExp { .. } => Some(str_list()),
            _ => None,
        }
    }

    /// Is `e` a form the str lowering owns (its typed-check arms are this module's, build plan O-1)?
    pub(super) fn str_owned(&self, e: &Expr, ctx: &FuncContext) -> bool {
        ctx.str_kernel && self.str_type_of(e, ctx).is_some()
    }

    /// Plan O-9's identity test, `x is None` / `x is not None` with `x` a `str` / `str | None` value of a str
    /// kernel: THE one predicate both the operator-table admission walk (`op_row_of_expr`) and the emit-time row
    /// check (`emit_str_compare`) consult. The table (O-8) is keyed on operand CLASSES and cannot spell "the
    /// `None` literal" (a `str | None` is `Opnd::Other`, `None` an int stand-in), so this form is the typed str
    /// checker's (`compare_link` admits `is` / `is not` only for a str kind against the `None` literal) and its
    /// lowering is `str_ops`' (the OptStr's 0 test); every other `is` pair keeps the table's no-lowering row.
    pub(super) fn str_is_none_form(&self, e: &Expr, ctx: &FuncContext) -> bool {
        if !ctx.str_kernel {
            return false;
        }
        let ExprKind::Compare { left, comparisons } = &e.kind else {
            return false;
        };
        let [(op, right)] = comparisons.as_slice() else {
            return false;
        };
        matches!(op, BinOp::Is | BinOp::IsNot)
            && str_binder::is_none_literal(right)
            && matches!(self.expr_type(left, ctx), WasmType::Ptr | WasmType::OptStr)
    }

    /// The per-(lowering, arm) counter bump (test-faults only) and the ONE flag test of the operation:
    /// `fast_l = (flag == 1)` of the view in `view_l`.
    fn emit_fast(&self, low: &'static str, view_l: u32, fast_l: u32, func: &mut Function) {
        emit_flag_is_ascii(view_l, func);
        func.instruction(&I::LocalSet(fast_l));
        if self.str_arm_map.borrow().contains_key(low) {
            func.instruction(&I::LocalGet(fast_l));
            func.instruction(&I::If(BlockType::Empty));
            Self::bump_global(self.str_arm_global(low, true), func);
            func.instruction(&I::Else);
            Self::bump_global(self.str_arm_global(low, false), func);
            func.instruction(&I::End);
        }
    }

    /// Lower `e` (a `str`) into local `l` (provenance: the local's store).
    fn str_into(&self, e: &Expr, l: u32, ctx: &mut FuncContext, func: &mut Function) -> Option<()> {
        let env = self.str_env();
        let v = self.emit_str_operand(e, ctx, func)?;
        v.store_local(&env, l, func);
        Some(())
    }

    /// Lower an int / bool / `None` operand (an index bound) into the i64 local `l`; returns whether it was given
    /// (a `None` literal / absent = not given).
    fn int_into(
        &self,
        e: Option<&Expr>,
        l: u32,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<bool> {
        let Some(e) = e else {
            func.instruction(&I::I64Const(0));
            func.instruction(&I::LocalSet(l));
            return Some(false);
        };
        if str_binder::is_none_literal(e) {
            func.instruction(&I::I64Const(0));
            func.instruction(&I::LocalSet(l));
            return Some(false);
        }
        match self.expr_type(e, ctx) {
            WasmType::I64 => self.emit_expr(e, ctx, func),
            WasmType::I32 => {
                self.emit_expr(e, ctx, func);
                func.instruction(&I::I64ExtendI32U);
            }
            other => {
                self.ice_str(&format!("a str index / count of type {other:?}"), func);
                return None;
            }
        }
        func.instruction(&I::LocalSet(l));
        Some(true)
    }

    /// The common producer: `measure` (`call(0, args...)`) -> `OutBuf::alloc` -> `write` (`call(buf, args...)`)
    /// -> `emit_str_finish`. `args` pushes the helper's operands after `dst`; the measured i64 is bounded to the
    /// i32 offset space (R-A4-31: over it, a loud trap). The V-A4-1 plants (`str_missing_finish`,
    /// `str_finish_before_fill`, `str_propagated_flag` keyed on `flag_src`) live here for every A4-O producer.
    #[allow(clippy::too_many_arguments)]
    fn produce(
        &self,
        site: &'static str,
        helper: u32,
        args: &dyn Fn(&mut Function),
        n_l: u32,
        p_l: u32,
        tmp_l: u32,
        m64: u32,
        flag_src: Option<u32>,
        func: &mut Function,
    ) -> StrView {
        let env = self.str_env();
        func.instruction(&I::I32Const(0));
        args(func);
        func.instruction(&I::Call(helper));
        // the measured size bounded to the i32 offset space (R-A4-31: over it, a loud trap)
        func.instruction(&I::LocalTee(m64));
        func.instruction(&I::I64Const(i32::MAX as i64));
        func.instruction(&I::I64GtU);
        func.instruction(&I::If(BlockType::Empty));
        func.instruction(&I::Unreachable);
        func.instruction(&I::End);
        func.instruction(&I::LocalGet(m64));
        func.instruction(&I::I32WrapI64);
        func.instruction(&I::LocalSet(n_l));
        let buf = OutBuf::alloc(&env, n_l, p_l, func);
        let write = |func: &mut Function, p: u32| {
            func.instruction(&I::LocalGet(p));
            args(func);
            func.instruction(&I::Call(helper));
            func.instruction(&I::Drop);
        };
        self.finish_out(site, buf, &write, n_l, tmp_l, flag_src, func)
    }

    /// The tail of every producer: `write` fills the buffer, then the ONE finish. The V-A4-1 / V-U12 plants live here
    /// for every producer (A4-O's and MU3's).
    #[allow(clippy::too_many_arguments)]
    fn finish_out(
        &self,
        site: &'static str,
        buf: OutBuf,
        write: &dyn Fn(&mut Function, u32),
        n_l: u32,
        tmp_l: u32,
        flag_src: Option<u32>,
        func: &mut Function,
    ) -> StrView {
        let env = self.str_env();
        if str_fault("str_finish_before_fill") {
            let p = buf.ptr_local();
            let v = emit_str_finish(&env, FinishSrc::OutBuf(buf), site, func);
            func.instruction(&I::LocalSet(tmp_l));
            write(func, p);
            func.instruction(&I::LocalGet(tmp_l));
            return v;
        }
        buf.write_with(func, write);
        if str_fault("str_missing_finish") {
            // S4 forge: a header with valid ptr / len / cplen and NO flag write; the token comes from a local
            // whose store is not logged (the converse test sees it too)
            let v = emit_str_finish(&env, FinishSrc::OutBuf(buf), site, func);
            func.instruction(&I::LocalSet(tmp_l));
            drop(v);
            self.emit_forged_header(tmp_l, n_l, func);
            return emit_str_local_get(&env, &StrLocal { idx: n_l }, func);
        }
        let v = emit_str_finish(&env, FinishSrc::OutBuf(buf), site, func);
        if let (true, Some(src)) = (str_fault("str_propagated_flag"), flag_src) {
            func.instruction(&I::LocalTee(tmp_l));
            func.instruction(&I::LocalGet(tmp_l));
            func.instruction(&I::LocalGet(src));
            func.instruction(&I::I32Load(mem(crate::str_view::VIEW_FLAG, 2)));
            func.instruction(&I::I32Store(mem(crate::str_view::VIEW_FLAG, 2)));
        }
        v
    }

    /// The S4 forge shape (test builds): a fresh 8-aligned header in `out_l` copying `ptr` / `len` / `cplen` of the
    /// finished view in `real_l`, the flag word left as memory holds it.
    fn emit_forged_header(&self, real_l: u32, out_l: u32, func: &mut Function) {
        let mut b = B::new(func);
        b.i(I::GlobalGet(0))
            .c(7)
            .i(I::I32Add)
            .c(-8)
            .i(I::I32And)
            .i(I::GlobalSet(crate::status_globals::HEAP_GLOBAL));
        b.c(16).call(self.alloc_func_idx).set(out_l);
        for off in [VIEW_PTR, VIEW_LEN, VIEW_CPLEN] {
            b.get(out_l).get(real_l).ld(off).st(off);
        }
    }

    /// Copy the byte range `[lo, hi)` (i32 locals) of the view in `view_l` into a fresh OutBuf and finish it.
    #[allow(clippy::too_many_arguments)]
    fn finish_range(
        &self,
        site: &'static str,
        view_l: u32,
        lo_l: u32,
        hi_l: u32,
        n_l: u32,
        p_l: u32,
        func: &mut Function,
    ) -> StrView {
        let env = self.str_env();
        func.instruction(&I::LocalGet(hi_l));
        func.instruction(&I::LocalGet(lo_l));
        func.instruction(&I::I32Sub);
        func.instruction(&I::LocalSet(n_l));
        let cp = self.str_helper(H::Copy);
        let buf = OutBuf::alloc(&env, n_l, p_l, func);
        buf.write_with(func, |func, p| {
            func.instruction(&I::LocalGet(p));
            func.instruction(&I::LocalGet(view_l));
            func.instruction(&I::I32Load(mem(VIEW_PTR, 2)));
            func.instruction(&I::LocalGet(lo_l));
            func.instruction(&I::I32Add);
            func.instruction(&I::LocalGet(n_l));
            func.instruction(&I::Call(cp));
        });
        emit_str_finish(&env, FinishSrc::OutBuf(buf), site, func)
    }

    /// The A4-O arms of THE str operand (`emit_str_operand` asks first): `Some(r)` = the form is A4-O's.
    pub(super) fn emit_str_operand_a4o(
        &self,
        e: &Expr,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<Option<StrView>> {
        match &e.kind {
            ExprKind::Call {
                func: callee,
                args,
                kwargs,
                ..
            } => {
                let ExprKind::Attribute { value, attr, .. } = &callee.kind else {
                    return None;
                };
                if self.expr_type(value, ctx) != WasmType::Ptr
                    || method_type(attr) != Some(WasmType::Ptr)
                {
                    return None;
                }
                Some(self.emit_str_method(value, attr, args, kwargs, ctx, func))
            }
            ExprKind::Subscript { value, index, .. } => {
                let vt = self.expr_type(value, ctx);
                if let ExprKind::Slice { lower, upper, step } = &index.kind {
                    if vt != WasmType::Ptr {
                        return None;
                    }
                    return Some(self.emit_str_slice(
                        value,
                        lower.as_deref(),
                        upper.as_deref(),
                        step.as_deref(),
                        ctx,
                        func,
                    ));
                }
                if matches!(vt, WasmType::PtrList(_) | WasmType::PtrTuple(_)) {
                    return Some(self.emit_list_index(value, index, &vt, ctx, func));
                }
                None
            }
            ExprKind::BinOp {
                left,
                op: BinOp::Mul,
                right,
            } => Some(self.emit_str_repeat(left, right, ctx, func)),
            ExprKind::BinOp {
                left,
                op: op @ (BinOp::And | BinOp::Or),
                right,
            } if self.str_type_of(e, ctx) == Some(WasmType::Ptr) => {
                Some(self.emit_str_logic(*op, left, right, ctx, func))
            }
            _ => None,
        }
    }

    /// `a or b` / `a and b` with a `str` result (R-A4-22: the deciding operand, never re-typed).
    fn emit_str_logic(
        &self,
        op: BinOp,
        left: &Expr,
        right: &Expr,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<StrView> {
        let env = self.str_env();
        let d = ctx.str_depth;
        let (t, _) = self.sv_at(ctx, d, func)?;
        ctx.str_depth = d + 1;
        let lt = self.expr_type(left, ctx);
        let r = (|| {
            if lt == WasmType::OptStr {
                // only `opt or str` is a str
                let o = self.emit_optstr_operand(left, ctx, func)?;
                o.store_local(&env, t[0], func);
                self.emit_opt_truth(t[0], func);
                func.instruction(&I::If(BlockType::Result(ValType::I32)));
                let a = emit_narrow(OptStrView::local_get(&env, t[0], func));
                func.instruction(&I::Else);
                let b = self.emit_str_operand(right, ctx, func)?;
                func.instruction(&I::End);
                return Some(StrView::merge(a, b));
            }
            self.str_into(left, t[0], ctx, func)?;
            func.instruction(&I::LocalGet(t[0]));
            func.instruction(&I::I32Load(mem(VIEW_LEN, 2)));
            func.instruction(&I::I32Const(0));
            func.instruction(&I::I32Ne);
            func.instruction(&I::If(BlockType::Result(ValType::I32)));
            let (a, b) = if op == BinOp::Or {
                let a = emit_str_local_get(&env, &StrLocal { idx: t[0] }, func);
                func.instruction(&I::Else);
                (a, self.emit_str_operand(right, ctx, func)?)
            } else {
                let a = self.emit_str_operand(right, ctx, func)?;
                func.instruction(&I::Else);
                (a, emit_str_local_get(&env, &StrLocal { idx: t[0] }, func))
            };
            func.instruction(&I::End);
            Some(StrView::merge(a, b))
        })();
        ctx.str_depth = d;
        r
    }

    /// `x or y` / `x and y` with a `str | None` result.
    pub(super) fn emit_optstr_logic(
        &self,
        op: BinOp,
        left: &Expr,
        right: &Expr,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<OptStrView> {
        let env = self.str_env();
        let d = ctx.str_depth;
        let (t, _) = self.sv_at(ctx, d, func)?;
        ctx.str_depth = d + 1;
        let r = (|| {
            let o = self.emit_optstr_operand(left, ctx, func)?;
            o.store_local(&env, t[0], func);
            self.emit_opt_truth(t[0], func);
            func.instruction(&I::If(BlockType::Result(ValType::I32)));
            let (a, b) = if op == BinOp::Or {
                let a = OptStrView::local_get(&env, t[0], func);
                func.instruction(&I::Else);
                (a, self.emit_optstr_operand(right, ctx, func)?)
            } else {
                let a = self.emit_optstr_operand(right, ctx, func)?;
                func.instruction(&I::Else);
                (a, OptStrView::local_get(&env, t[0], func))
            };
            func.instruction(&I::End);
            Some(OptStrView::merge(a, b))
        })();
        ctx.str_depth = d;
        r
    }

    /// The truth of the `str | None` in local `l`: `l != 0 && len(l) != 0` (None is falsy).
    fn emit_opt_truth(&self, l: u32, func: &mut Function) {
        func.instruction(&I::LocalGet(l));
        func.instruction(&I::If(BlockType::Result(ValType::I32)));
        func.instruction(&I::LocalGet(l));
        func.instruction(&I::I32Load(mem(VIEW_LEN, 2)));
        func.instruction(&I::I32Const(0));
        func.instruction(&I::I32Ne);
        func.instruction(&I::Else);
        func.instruction(&I::I32Const(0));
        func.instruction(&I::End);
    }

    /// THE truth of a str-kind value (R-A4-22 truth cells): pushes the i32 `bool(e)`.
    pub(super) fn emit_str_truth(
        &self,
        e: &Expr,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<()> {
        let env = self.str_env();
        match self.expr_type(e, ctx) {
            WasmType::Ptr => {
                let v = self.emit_str_operand(e, ctx, func)?;
                v.consume(&env, "truth");
                func.instruction(&I::I32Load(mem(VIEW_LEN, 2)));
                func.instruction(&I::I32Const(0));
                func.instruction(&I::I32Ne);
            }
            WasmType::OptStr => {
                let d = ctx.str_depth;
                let (t, _) = self.sv_at(ctx, d, func)?;
                ctx.str_depth = d + 1;
                let o = self.emit_optstr_operand(e, ctx, func);
                ctx.str_depth = d;
                let o = o?;
                o.store_local(&env, t[0], func);
                self.emit_opt_truth(t[0], func);
            }
            WasmType::PtrList(_) => {
                self.emit_str_list_value(e, ctx, func)?;
                func.instruction(&I::I32Load(mem(0, 2)));
                func.instruction(&I::I32Const(0));
                func.instruction(&I::I32Ne);
            }
            WasmType::PtrTuple(es) => {
                self.emit_str_list_value(e, ctx, func)?;
                func.instruction(&I::Drop);
                func.instruction(&I::I32Const(i32::from(!es.is_empty())));
            }
            other => {
                self.ice_str(&format!("the truth of a {other:?} in a str position"), func);
                return None;
            }
        }
        Some(())
    }

    /// A str method with a `str` result (`replace`, `removeprefix/suffix`, `join`, `strip(chars)`, `zfill`,
    /// `ljust` / `rjust` / `center`), its arguments bound by THE binder.
    fn emit_str_method(
        &self,
        recv: &Expr,
        attr: &str,
        args: &[Expr],
        kwargs: &[Keyword],
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<StrView> {
        let env = self.str_env();
        // V-A4-8 kw-dropped: the lowering ignores the optional keywords (`sep=` kept, or the call is MU3's)
        let kept: Vec<Keyword>;
        let kw: &[Keyword] = if str_fault("str_kw_dropped") {
            kept = kwargs
                .iter()
                .filter(|k| k.name.as_deref() == Some("sep"))
                .cloned()
                .collect();
            &kept
        } else {
            kwargs
        };
        let bound = match str_binder::bind(attr, args, kw, str_binder::lowering_faults()) {
            Ok(b) => b,
            Err(e) => {
                self.ice_str(&format!("a str method the binder refuses ({e})"), func);
                return None;
            }
        };
        // MU3 (`str_ucd.rs`): the casing family, the whitespace `strip` family, `translate`
        if str_binder::case_op(attr).is_some() {
            return self.emit_ucd_case(recv, attr, ctx, func);
        }
        if matches!(attr, "strip" | "lstrip" | "rstrip")
            && str_binder::is_ws_slot(bound.get("chars"))
        {
            return self.emit_ucd_strip(recv, attr, ctx, func);
        }
        if attr == "translate" {
            return self.emit_ucd_translate(recv, bound.get("table")?, ctx, func);
        }
        let d = ctx.str_depth;
        let (t, l) = self.sv_at(ctx, d, func)?;
        ctx.str_depth = d + 1;
        let r = (|| -> Option<StrView> {
            self.str_into(recv, t[0], ctx, func)?;
            match attr {
                "replace" => {
                    self.str_into(bound.get("old")?, t[1], ctx, func)?;
                    self.str_into(bound.get("new")?, t[2], ctx, func)?;
                    let given = self.int_into(bound.get("count"), l[0], ctx, func)?;
                    if !given {
                        func.instruction(&I::I64Const(-1));
                        func.instruction(&I::LocalSet(l[0]));
                    }
                    self.emit_fast("replace", t[0], t[3], func);
                    let h = self.str_helper(H::Replace);
                    let (s, o, n, c, fl) = (t[0], t[1], t[2], l[0], t[3]);
                    let args = move |f: &mut Function| {
                        for x in [s, o, n] {
                            f.instruction(&I::LocalGet(x));
                        }
                        f.instruction(&I::LocalGet(c));
                        f.instruction(&I::LocalGet(fl));
                    };
                    Some(self.produce(
                        "replace",
                        h,
                        &args,
                        t[4],
                        t[5],
                        t[6],
                        l[3],
                        Some(t[0]),
                        func,
                    ))
                }
                "removeprefix" | "removesuffix" => {
                    self.str_into(bound.get("prefix")?, t[1], ctx, func)?;
                    let h = self.str_helper(H::Affix);
                    let mut b = B::new(func);
                    b.get(t[0])
                        .get(t[1])
                        .c(i32::from(attr == "removesuffix"))
                        .call(h);
                    b.i(I::LocalTee(l[0]))
                        .c64(32)
                        .i(I::I64ShrU)
                        .i(I::I32WrapI64)
                        .set(t[2]);
                    b.get(l[0]).i(I::I32WrapI64).set(t[3]);
                    Some(self.finish_range(
                        if attr == "removeprefix" {
                            "removeprefix"
                        } else {
                            "removesuffix"
                        },
                        t[0],
                        t[2],
                        t[3],
                        t[4],
                        t[5],
                        func,
                    ))
                }
                "strip" | "lstrip" | "rstrip" => {
                    self.str_into(bound.get("chars")?, t[1], ctx, func)?;
                    let mode = match attr {
                        "lstrip" => 1,
                        "rstrip" => 2,
                        _ => 3,
                    };
                    let h = self.str_helper(H::Strip);
                    let mut b = B::new(func);
                    b.get(t[0]).get(t[1]).c(mode).call(h);
                    b.i(I::LocalTee(l[0]))
                        .c64(32)
                        .i(I::I64ShrU)
                        .i(I::I32WrapI64)
                        .set(t[2]);
                    b.get(l[0]).i(I::I32WrapI64).set(t[3]);
                    Some(self.finish_range("strip", t[0], t[2], t[3], t[4], t[5], func))
                }
                "join" => {
                    let it = bound.get("iterable")?;
                    self.emit_iterable_list(it, t[1], ctx, func)?;
                    let h = self.str_helper(H::Join);
                    let (s, lst) = (t[0], t[1]);
                    let args = move |f: &mut Function| {
                        f.instruction(&I::LocalGet(s));
                        f.instruction(&I::LocalGet(lst));
                    };
                    Some(self.produce("join", h, &args, t[4], t[5], t[6], l[3], None, func))
                }
                "zfill" | "ljust" | "rjust" | "center" => {
                    self.int_into(bound.get("width"), l[0], ctx, func)?;
                    let fill = bound.get("fillchar");
                    if let Some(fc) = fill {
                        self.str_into(fc, t[1], ctx, func)?;
                        // CPython converts the fill character first (TypeError even when no padding is needed)
                        func.instruction(&I::LocalGet(t[1]));
                        func.instruction(&I::I32Load(mem(VIEW_CPLEN, 2)));
                        func.instruction(&I::I32Const(1));
                        func.instruction(&I::I32Ne);
                        func.instruction(&I::If(BlockType::Empty));
                        self.emit_str_raise(pyths_hir::GenRaise::FillChar, ctx, func);
                        func.instruction(&I::End);
                    } else {
                        func.instruction(&I::I32Const(0));
                        func.instruction(&I::LocalSet(t[1]));
                    }
                    let low: &'static str = match attr {
                        "zfill" => "zfill",
                        "ljust" => "ljust",
                        "rjust" => "rjust",
                        _ => "center",
                    };
                    // the arm counter: the padding arithmetic is shared; the flag is tested once
                    self.emit_fast(low, t[0], t[3], func);
                    // marg = width - cplen (i64); <= 0: the receiver itself (CPython returns it unchanged)
                    let mut b = B::new(func);
                    b.get(l[0])
                        .get(t[0])
                        .ld(VIEW_CPLEN)
                        .i(I::I64ExtendI32U)
                        .i(I::I64Sub)
                        .set(l[1]);
                    b.get(l[1]).c64(0).i(I::I64LeS);
                    func.instruction(&I::If(BlockType::Result(ValType::I32)));
                    let same = emit_str_local_get(&env, &StrLocal { idx: t[0] }, func);
                    func.instruction(&I::Else);
                    let mut b = B::new(func);
                    // the output size bound (R-A4-31): marg * fill bytes + len <= i32::MAX, through THE
                    // overflow-safe `__s_bound` (a wrapped product never passes; the count itself is measured
                    // again by the helper, so the value is dropped here)
                    let bound = self.str_helper(H::SizeBound);
                    b.get(l[1]);
                    if fill.is_some() {
                        b.get(t[1]).ld(VIEW_LEN).i(I::I64ExtendI32U);
                    } else {
                        b.c64(1);
                    }
                    b.get(t[0]).ld(VIEW_LEN).i(I::I64ExtendI32U);
                    b.call(bound).i(I::Drop);
                    // left / right
                    match low {
                        "ljust" => {
                            b.c(0).set(t[7]);
                            b.get(l[1]).i(I::I32WrapI64).set(t[8]);
                        }
                        "rjust" | "zfill" => {
                            b.get(l[1]).i(I::I32WrapI64).set(t[7]);
                            b.c(0).set(t[8]);
                        }
                        _ => {
                            // left = marg / 2 + (marg & width & 1)   (CPython `pad` in `center`)
                            b.get(l[1]).c64(1).i(I::I64ShrS);
                            if !str_fault("str_naive_center") {
                                b.get(l[1])
                                    .get(l[0])
                                    .i(I::I64And)
                                    .c64(1)
                                    .i(I::I64And)
                                    .i(I::I64Add);
                            }
                            b.i(I::I32WrapI64).set(t[7]);
                            b.get(l[1])
                                .i(I::I32WrapI64)
                                .get(t[7])
                                .i(I::I32Sub)
                                .set(t[8]);
                        }
                    }
                    let h = self.str_helper(H::Pad);
                    let (s, lf, rt, fl, z) = (t[0], t[7], t[8], t[1], i32::from(low == "zfill"));
                    let args = move |f: &mut Function| {
                        for x in [s, lf, rt, fl] {
                            f.instruction(&I::LocalGet(x));
                        }
                        f.instruction(&I::I32Const(z));
                    };
                    let v = self.produce(low, h, &args, t[4], t[5], t[6], l[3], Some(t[0]), func);
                    func.instruction(&I::End);
                    Some(StrView::merge(same, v))
                }
                _ => {
                    self.ice_str(&format!("the str method `.{attr}()`"), func);
                    None
                }
            }
        })();
        ctx.str_depth = d;
        r
    }

    /// `s * n` / `n * s`.
    fn emit_str_repeat(
        &self,
        left: &Expr,
        right: &Expr,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<StrView> {
        let (sv, nv) = if self.expr_type(left, ctx) == WasmType::Ptr {
            (left, right)
        } else {
            (right, left)
        };
        let d = ctx.str_depth;
        let (t, l) = self.sv_at(ctx, d, func)?;
        ctx.str_depth = d + 1;
        let r = (|| -> Option<StrView> {
            // CPython evaluates left to right
            if std::ptr::eq(sv, left) {
                self.str_into(sv, t[0], ctx, func)?;
                self.int_into(Some(nv), l[0], ctx, func)?;
            } else {
                self.int_into(Some(nv), l[0], ctx, func)?;
                self.str_into(sv, t[0], ctx, func)?;
            }
            // n <= 0, or an empty receiver (CPython: `'' * n == ''` for every n): 0 copies; then the size
            // bound (R-A4-31) through THE overflow-safe `__s_bound` (`n * len` never wraps; past it `n` fits i32)
            let bound = self.str_helper(H::SizeBound);
            let mut b = B::new(func);
            b.get(l[0]).c64(0).i(I::I64LtS);
            b.get(t[0]).ld(VIEW_LEN).i(I::I32Eqz);
            b.i(I::I32Or);
            b.if_();
            b.c64(0).set(l[0]);
            b.end();
            b.get(l[0])
                .get(t[0])
                .ld(VIEW_LEN)
                .i(I::I64ExtendI32U)
                .c64(0)
                .call(bound)
                .i(I::Drop);
            b.get(l[0]).i(I::I32WrapI64).set(t[1]);
            let h = self.str_helper(H::Repeat);
            let (s, n) = (t[0], t[1]);
            let args = move |f: &mut Function| {
                f.instruction(&I::LocalGet(s));
                f.instruction(&I::LocalGet(n));
            };
            Some(self.produce("repeat", h, &args, t[4], t[5], t[6], l[3], None, func))
        })();
        ctx.str_depth = d;
        r
    }

    /// `s[a:b:c]` on code points (`slice.indices`; a zero step raises ValueError).
    fn emit_str_slice(
        &self,
        value: &Expr,
        lower: Option<&Expr>,
        upper: Option<&Expr>,
        step: Option<&Expr>,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<StrView> {
        let d = ctx.str_depth;
        let (t, l) = self.sv_at(ctx, d, func)?;
        ctx.str_depth = d + 1;
        let r = (|| -> Option<StrView> {
            self.str_into(value, t[0], ctx, func)?;
            let g0 = self.int_into(lower, l[0], ctx, func)?;
            let g1 = self.int_into(upper, l[1], ctx, func)?;
            let g2 = self.int_into(step, l[2], ctx, func)?;
            if !g2 {
                func.instruction(&I::I64Const(1));
                func.instruction(&I::LocalSet(l[2]));
            } else {
                func.instruction(&I::LocalGet(l[2]));
                func.instruction(&I::I64Eqz);
                func.instruction(&I::If(BlockType::Empty));
                self.emit_str_raise(pyths_hir::GenRaise::SliceStepZero, ctx, func);
                func.instruction(&I::End);
            }
            self.emit_fast("slice", t[0], t[1], func);
            let h = self.str_helper(H::Slice);
            let flags = i32::from(g0) | (i32::from(g1) << 1);
            let (s, a, b2, c, fl) = (t[0], l[0], l[1], l[2], t[1]);
            let args = move |f: &mut Function| {
                f.instruction(&I::LocalGet(s));
                for x in [a, b2, c] {
                    f.instruction(&I::LocalGet(x));
                }
                f.instruction(&I::I32Const(flags));
                f.instruction(&I::LocalGet(fl));
            };
            Some(self.produce("slice", h, &args, t[4], t[5], t[6], l[3], Some(t[0]), func))
        })();
        ctx.str_depth = d;
        r
    }

    /// `xs[i]` of a `list[str]` (IndexError) / `tp[k]` of a tuple (a static in-range literal).
    fn emit_list_index(
        &self,
        value: &Expr,
        index: &Expr,
        vt: &WasmType,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<StrView> {
        let env = self.str_env();
        let d = ctx.str_depth;
        let (t, l) = self.sv_at(ctx, d, func)?;
        ctx.str_depth = d + 1;
        let r = (|| -> Option<StrView> {
            let list_l = self.emit_str_list_into(value, t[0], ctx, func)?;
            match vt {
                WasmType::PtrTuple(es) => {
                    let n = es.len() as i128;
                    let k = match &index.kind {
                        ExprKind::IntLiteral(k) => *k,
                        ExprKind::UnaryOp {
                            op: UnaryOp::Neg,
                            operand,
                        } => match operand.kind {
                            ExprKind::IntLiteral(k) => -k,
                            _ => i128::MAX,
                        },
                        _ => i128::MAX,
                    };
                    let k = if k < 0 { k + n } else { k };
                    if !(0..n).contains(&k) {
                        self.ice_str("a tuple index that is not an in-range literal", func);
                        return None;
                    }
                    func.instruction(&I::I32Const(k as i32));
                    func.instruction(&I::LocalSet(t[1]));
                }
                _ => {
                    self.int_into(Some(index), l[0], ctx, func)?;
                    let mut b = B::new(func);
                    b.get(list_l).ld(0).i(I::I64ExtendI32U).set(l[1]);
                    b.get(l[0]).c64(0).i(I::I64LtS);
                    b.if_();
                    b.get(l[0]).get(l[1]).i(I::I64Add).set(l[0]);
                    b.end();
                    b.get(l[0])
                        .c64(0)
                        .i(I::I64LtS)
                        .get(l[0])
                        .get(l[1])
                        .i(I::I64GeS)
                        .i(I::I32Or);
                    func.instruction(&I::If(BlockType::Empty));
                    self.emit_str_raise(pyths_hir::GenRaise::ListIndex, ctx, func);
                    func.instruction(&I::End);
                    func.instruction(&I::LocalGet(l[0]));
                    func.instruction(&I::I32WrapI64);
                    func.instruction(&I::LocalSet(t[1]));
                }
            }
            Some(emit_load_str_elem(&env, list_l, t[1], func))
        })();
        ctx.str_depth = d;
        r
    }

    /// Lower a list / tuple value (a local, a display, a comprehension, a split / partition result) and leave its
    /// address in local `into` (or return the user local that already holds it). Provenance: `into` aliases the
    /// source local, or its element stores are logged against `into`.
    fn emit_str_list_into(
        &self,
        e: &Expr,
        into: u32,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<u32> {
        if let ExprKind::Name(n) = &e.kind {
            if let Some((idx, t)) = ctx.get_local(n) {
                if is_str_kind(&t) && t != WasmType::Ptr && t != WasmType::OptStr {
                    return Some(idx);
                }
            }
        }
        self.emit_str_list_build(e, into, ctx, func)?;
        Some(into)
    }

    /// Push a list / tuple value's address (a generic position).
    pub(super) fn emit_str_list_value(
        &self,
        e: &Expr,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<()> {
        let d = ctx.str_depth;
        let (t, _) = self.sv_at(ctx, d, func)?;
        ctx.str_depth = d + 1;
        let r = self.emit_str_list_into(e, t[11], ctx, func);
        ctx.str_depth = d;
        func.instruction(&I::LocalGet(r?));
        Some(())
    }

    /// Build a list / tuple value into local `into` (every element store logged against `into`).
    fn emit_str_list_build(
        &self,
        e: &Expr,
        into: u32,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<()> {
        let env = self.str_env();
        match &e.kind {
            ExprKind::List(elts) | ExprKind::Tuple(elts) => {
                let d = ctx.str_depth;
                let (t, _) = self.sv_at(ctx, d, func)?;
                ctx.str_depth = d + 1;
                let r = (|| -> Option<()> {
                    let new = self.str_helper(H::ListNew);
                    // evaluate every element first (left to right), then build
                    let n = elts.len();
                    func.instruction(&I::I32Const(n.max(1) as i32));
                    func.instruction(&I::Call(new));
                    func.instruction(&I::LocalSet(into));
                    for (k, x) in elts.iter().enumerate() {
                        let v = self.emit_str_operand(x, ctx, func)?;
                        if k == 1 && str_fault("str_list_forge") {
                            // V-A4-22 list-forge (S4 shape): the element is a forged header
                            func.instruction(&I::LocalSet(t[0]));
                            drop(v);
                            self.emit_forged_header(t[0], t[1], func);
                            log_forged_list_store(&env, into, "list-forge");
                            func.instruction(&I::LocalGet(t[1]));
                        } else {
                            v.list_store(&env, into);
                        }
                        func.instruction(&I::LocalSet(t[2]));
                        emit_list_elem_addr(func, into, ListIdx::Const(k as u32));
                        func.instruction(&I::LocalGet(t[2]));
                        func.instruction(&I::I32Store(mem(0, 2)));
                    }
                    let mut b = B::new(func);
                    b.get(into).c(n as i32).st(LIST_LEN);
                    Some(())
                })();
                ctx.str_depth = d;
                r
            }
            ExprKind::ListComp { elt, generators } | ExprKind::GeneratorExp { elt, generators } => {
                self.emit_str_comprehension(elt, generators, into, ctx, func)
            }
            ExprKind::Call {
                func: callee,
                args,
                kwargs,
                ..
            } => {
                let ExprKind::Attribute { value, attr, .. } = &callee.kind else {
                    self.ice_str("a list value of this form", func);
                    return None;
                };
                match attr.as_str() {
                    "split" | "rsplit" => {
                        self.emit_str_split(value, attr, args, kwargs, into, ctx, func)
                    }
                    "splitlines" => self.emit_ucd_splitlines(value, args, kwargs, into, ctx, func),
                    "partition" | "rpartition" => {
                        self.emit_str_partition(value, attr, args, kwargs, into, ctx, func)
                    }
                    _ => {
                        self.ice_str(&format!("the list-valued method `.{attr}()`"), func);
                        None
                    }
                }
            }
            ExprKind::Name(n) => {
                let Some((idx, _)) = ctx.get_local(n) else {
                    self.ice_str("an unbound list name", func);
                    return None;
                };
                func.instruction(&I::LocalGet(idx));
                func.instruction(&I::LocalSet(into));
                log_list_alias(&env, idx, into);
                Some(())
            }
            _ => {
                self.ice_str("a list value of this form", func);
                None
            }
        }
    }

    /// `join`'s iterable as a list in local `into` (a str becomes the list of its code points).
    fn emit_iterable_list(
        &self,
        e: &Expr,
        into: u32,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<()> {
        if self.expr_type(e, ctx) == WasmType::Ptr {
            // a str: its code points (one finished view each)
            return self.emit_str_codepoints(e, into, ctx, func);
        }
        let got = self.emit_str_list_into(e, into, ctx, func)?;
        if got != into {
            func.instruction(&I::LocalGet(got));
            func.instruction(&I::LocalSet(into));
            log_list_alias(&self.str_env(), got, into);
        }
        Some(())
    }

    /// The list of the code points of a str (each a finished one-code-point view).
    fn emit_str_codepoints(
        &self,
        e: &Expr,
        into: u32,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<()> {
        let env = self.str_env();
        let d = ctx.str_depth;
        let (t, l) = self.sv_at(ctx, d, func)?;
        ctx.str_depth = d + 1;
        let r = (|| -> Option<()> {
            self.str_into(e, t[0], ctx, func)?;
            let new = self.str_helper(H::ListNew);
            let app = self.str_helper(H::ListAppend);
            let mut b = B::new(func);
            b.get(t[0])
                .ld(VIEW_CPLEN)
                .c(1)
                .i(I::I32Add)
                .call(new)
                .set(into);
            b.get(t[0]).ld(VIEW_PTR).set(t[1]);
            b.get(t[0]).ld(VIEW_LEN).set(t[2]);
            b.c(0).set(t[3]);
            func.instruction(&I::Block(BlockType::Empty));
            func.instruction(&I::Loop(BlockType::Empty));
            func.instruction(&I::LocalGet(t[3]));
            func.instruction(&I::LocalGet(t[2]));
            func.instruction(&I::I32GeU);
            func.instruction(&I::BrIf(1));
            let c = self.cp_cache(ctx, l[0], func)?;
            let v = self.emit_cp_view(t[1], t[3], t[4], t[5], t[6], t[2], c, func);
            v.list_store(&env, into);
            func.instruction(&I::LocalSet(t[7]));
            let mut b = B::new(func);
            b.get(into).get(t[7]).call(app).set(into);
            b.get(t[3]).get(t[4]).i(I::I32Add).set(t[3]);
            func.instruction(&I::Br(0));
            func.instruction(&I::End);
            func.instruction(&I::End);
            Some(())
        })();
        ctx.str_depth = d;
        r
    }

    /// The one-code-point view at byte `pos` of the bytes at `p` (its width lands in `w`). An ASCII code point's
    /// view is taken from the invocation's one-character cache (`c.list`: an in-kernel list of 128 slots, allocated
    /// at the first ASCII character the invocation iterates; `c.lo` / `c.hi`: the 128-bit set of the slots already
    /// finished). Each is a WASM local, 0 at every call, so the cache never outlives its invocation (R-A4-4). A
    /// character is finished once per invocation from its own one-byte OutBuf -- CPython's
    /// `unicode_ascii_iter_next` likewise hands out one shared object per ASCII character
    /// (`_Py_SINGLETON(strings).ascii`); a str is immutable and `is` on str is refused, so sharing is unobservable.
    /// A wider code point gets a fresh OutBuf of its `w` bytes, finished.
    #[allow(clippy::too_many_arguments)]
    fn emit_cp_view(
        &self,
        p: u32,
        pos: u32,
        w: u32,
        n_l: u32,
        ptr_l: u32,
        len_l: u32,
        c: CpCache,
        func: &mut Function,
    ) -> StrView {
        let env = self.str_env();
        if str_fault("str_iter_fresh_copy") {
            // MUTANT (perf control): the pre-port shape, every character a `memory.copy` into its own OutBuf
            let mut b = B::new(func);
            b.get(p).get(pos).i(I::I32Add).ld8().set(n_l);
            b.width(n_l).set(w);
            let buf = OutBuf::alloc(&env, w, ptr_l, func);
            buf.write_with(func, |func, q| {
                let mut b = B::new(func);
                b.get(q).get(p).get(pos).i(I::I32Add).get(w).copy();
            });
            return emit_str_finish(&env, FinishSrc::OutBuf(buf), "iter", func);
        }
        let cp = self.str_helper(H::Copy);
        let new = self.str_helper(H::ListNew);
        let mut b = B::new(func);
        b.get(p).get(pos).i(I::I32Add).ld8().set(n_l);
        b.width(n_l).set(w);
        // the cache serves an ASCII code point of a string of CP_CACHE_MIN bytes or more (below that, creating the
        // cache costs more than the repeats it saves: measured)
        b.get(n_l).c(0x80).i(I::I32LtU);
        b.get(len_l).c(CP_CACHE_MIN).i(I::I32GeU).i(I::I32And);
        b.if_r(ValType::I32);
        // ASCII: is the character's bit in the finished set? (lo holds 0-63, hi 64-127; shift counts are mod 64)
        // (MUTANT `str_iter_cache_lo_only`: the set keyed on `byte % 64`, so b and b + 64 share a bit)
        let lo_only = str_fault("str_iter_cache_lo_only");
        b.get(c.lo)
            .get(if lo_only { c.lo } else { c.hi })
            .get(n_l)
            .c(64)
            .i(I::I32LtU)
            .i(I::Select);
        b.get(n_l)
            .i(I::I64ExtendI32U)
            .i(I::I64ShrU)
            .c64(1)
            .i(I::I64And)
            .i(I::I64Eqz);
        b.if_();
        b.get(c.list).i(I::I32Eqz);
        b.if_();
        b.c(128).call(new).set(c.list);
        b.end();
        let buf = OutBuf::alloc(&env, w, ptr_l, func);
        buf.write_with(func, |func, q| {
            func.instruction(&I::LocalGet(q));
            func.instruction(&I::LocalGet(n_l));
            func.instruction(&I::I32Store8(mem(0, 0)));
        });
        let v = emit_str_finish(&env, FinishSrc::OutBuf(buf), "iter", func);
        func.instruction(&I::LocalSet(ptr_l));
        v.list_store(&env, c.list);
        emit_list_elem_addr(func, c.list, ListIdx::Local(n_l));
        func.instruction(&I::LocalGet(ptr_l));
        func.instruction(&I::I32Store(mem(0, 2)));
        // the bit joins the set
        let mut b = B::new(func);
        b.c64(1)
            .get(n_l)
            .i(I::I64ExtendI32U)
            .i(I::I64Shl)
            .set(c.bit);
        b.get(n_l).c(64).i(I::I32LtU);
        if lo_only {
            b.i(I::Drop).c(1);
        }
        b.if_();
        b.get(c.lo).get(c.bit).i(I::I64Or).set(c.lo);
        b.els();
        b.get(c.hi).get(c.bit).i(I::I64Or).set(c.hi);
        b.end();
        b.end();
        let ascii = emit_load_str_elem(&env, c.list, n_l, func);
        func.instruction(&I::Else);
        // otherwise: its own OutBuf of its `w` (1-4) bytes (one byte store for an ASCII one)
        let buf = OutBuf::alloc(&env, w, ptr_l, func);
        buf.write_with(func, |func, q| {
            let mut b = B::new(func);
            b.get(w).c(1).i(I::I32Eq);
            b.if_();
            b.get(q).get(n_l).st8();
            b.els();
            b.get(q).get(p).get(pos).i(I::I32Add).get(w).call(cp);
            b.end();
        });
        let wide = emit_str_finish(&env, FinishSrc::OutBuf(buf), "iter", func);
        func.instruction(&I::End);
        StrView::merge(ascii, wide)
    }

    /// The invocation's one-character cache locals (`emit_cp_view`), pre-declared for every str kernel; `bit` is
    /// an i64 scratch of the caller's depth.
    fn cp_cache(&self, ctx: &FuncContext, bit: u32, func: &mut Function) -> Option<CpCache> {
        let get = |k: &str| ctx.get_local(&super::tmp_name("t", k)).map(|(l, _)| l);
        match (get("cpc"), get("cpl"), get("cph")) {
            (Some(list), Some(lo), Some(hi)) => Some(CpCache { list, lo, hi, bit }),
            _ => {
                self.ice_str("a str iteration with no one-character cache locals", func);
                None
            }
        }
    }

    /// `[elt for var in it if ...]` (one `for` clause; a generator as `join`'s argument is materialised the
    /// same way) into the list in local `into`. The comprehension variable is the pre-declared `str` local of
    /// its name (the typed checker refused any other use of the name, build plan O-3).
    fn emit_str_comprehension(
        &self,
        elt: &Expr,
        generators: &[Comprehension],
        into: u32,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<()> {
        let env = self.str_env();
        let [g] = generators else {
            self.ice_str("a comprehension with more than one `for` clause", func);
            return None;
        };
        let ExprKind::Name(var) = &g.target.kind else {
            self.ice_str("a comprehension target that is not a name", func);
            return None;
        };
        let Some((var_l, WasmType::Ptr)) = ctx.get_local(var) else {
            self.ice_str("a comprehension variable with no str local", func);
            return None;
        };
        let d = ctx.str_depth;
        let (t, l) = self.sv_at(ctx, d, func)?;
        ctx.str_depth = d + 1;
        let r = (|| -> Option<()> {
            let new = self.str_helper(H::ListNew);
            let app = self.str_helper(H::ListAppend);
            let it_t = self.expr_type(&g.iter, ctx);
            // t0 = the iterated view / list, t1 = its byte ptr, t2 = byte length / element count, t3 = position
            if it_t == WasmType::Ptr {
                self.str_into(&g.iter, t[0], ctx, func)?;
                let mut b = B::new(func);
                b.get(t[0]).ld(VIEW_PTR).set(t[1]);
                b.get(t[0]).ld(VIEW_LEN).set(t[2]);
            } else {
                let got = self.emit_str_list_into(&g.iter, t[0], ctx, func)?;
                if got != t[0] {
                    func.instruction(&I::LocalGet(got));
                    func.instruction(&I::LocalSet(t[0]));
                    log_list_alias(&env, got, t[0]);
                }
                let mut b = B::new(func);
                b.get(t[0]).ld(0).set(t[2]);
            }
            func.instruction(&I::I32Const(4));
            func.instruction(&I::Call(new));
            func.instruction(&I::LocalSet(into));
            func.instruction(&I::I32Const(0));
            func.instruction(&I::LocalSet(t[3]));
            func.instruction(&I::Block(BlockType::Empty));
            func.instruction(&I::Loop(BlockType::Empty));
            func.instruction(&I::LocalGet(t[3]));
            func.instruction(&I::LocalGet(t[2]));
            func.instruction(&I::I32GeU);
            func.instruction(&I::BrIf(1));
            if it_t == WasmType::Ptr {
                let c = self.cp_cache(ctx, l[0], func)?;
                let v = self.emit_cp_view(t[1], t[3], t[4], t[5], t[6], t[2], c, func);
                v.store_local(&env, var_l, func);
                // advance by the width
                func.instruction(&I::LocalGet(t[3]));
                func.instruction(&I::LocalGet(t[4]));
                func.instruction(&I::I32Add);
                func.instruction(&I::LocalSet(t[3]));
            } else {
                let v = emit_load_str_elem(&env, t[0], t[3], func);
                v.store_local(&env, var_l, func);
                func.instruction(&I::LocalGet(t[3]));
                func.instruction(&I::I32Const(1));
                func.instruction(&I::I32Add);
                func.instruction(&I::LocalSet(t[3]));
            }
            // the filters, then the element
            for c in &g.ifs {
                self.emit_condition(c, ctx, func);
                func.instruction(&I::I32Eqz);
                func.instruction(&I::BrIf(0));
            }
            let v = self.emit_str_operand(elt, ctx, func)?;
            v.list_store(&env, into);
            func.instruction(&I::LocalSet(t[7]));
            let mut b = B::new(func);
            b.get(into).get(t[7]).call(app).set(into);
            func.instruction(&I::Br(0));
            func.instruction(&I::End);
            func.instruction(&I::End);
            Some(())
        })();
        ctx.str_depth = d;
        r
    }

    /// `s.split(sep, maxsplit)` / `s.rsplit(...)` with a `str` sep into a new list in `into`.
    #[allow(clippy::too_many_arguments)]
    fn emit_str_split(
        &self,
        recv: &Expr,
        attr: &str,
        args: &[Expr],
        kwargs: &[Keyword],
        into: u32,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<()> {
        let env = self.str_env();
        // V-A4-8 kw-dropped: the lowering ignores the optional keywords (`sep=` kept, or the call is MU3's)
        let kept: Vec<Keyword>;
        let kw: &[Keyword] = if str_fault("str_kw_dropped") {
            kept = kwargs
                .iter()
                .filter(|k| k.name.as_deref() == Some("sep"))
                .cloned()
                .collect();
            &kept
        } else {
            kwargs
        };
        let bound = match str_binder::bind(attr, args, kw, str_binder::lowering_faults()) {
            Ok(b) => b,
            Err(e) => {
                self.ice_str(&format!("a split the binder refuses ({e})"), func);
                return None;
            }
        };
        if str_binder::is_ws_slot(bound.get("sep")) {
            return self.emit_ucd_split(recv, attr, bound.get("maxsplit"), into, ctx, func);
        }
        let rev = attr == "rsplit";
        let d = ctx.str_depth;
        let (t, l) = self.sv_at(ctx, d, func)?;
        ctx.str_depth = d + 1;
        let r = (|| -> Option<()> {
            self.str_into(recv, t[0], ctx, func)?;
            self.str_into(bound.get("sep")?, t[1], ctx, func)?;
            let given = self.int_into(bound.get("maxsplit"), l[0], ctx, func)?;
            if !given || str_fault("str_maxsplit_dropped") {
                func.instruction(&I::I64Const(-1));
                func.instruction(&I::LocalSet(l[0]));
            }
            // an empty separator: ValueError
            func.instruction(&I::LocalGet(t[1]));
            func.instruction(&I::I32Load(mem(VIEW_LEN, 2)));
            func.instruction(&I::I32Eqz);
            func.instruction(&I::If(BlockType::Empty));
            self.emit_str_raise(pyths_hir::GenRaise::EmptySeparator, ctx, func);
            func.instruction(&I::End);
            // `kind1 < kind2 || len1 < len2` (code points): `[s]`, no search (maxsplit 0: the loop below takes the
            // one part)
            let mut b = B::new(func);
            self.kind_wider(&mut b, t[0], t[1]);
            cp_longer(&mut b, t[0], t[1]);
            b.i(I::I32Or);
            b.if_();
            b.c64(0).set(l[0]);
            b.end();
            let new = self.str_helper(H::ListNew);
            let app = self.str_helper(H::ListAppend);
            let search = self.str_helper(H::Search);
            // t2 = sp, t3 = sn, t4 = np, t5 = nn, t6 = pos (split) / end (rsplit), t7 = m, t8/t9 = range
            let mut b = B::new(func);
            b.c(4).call(new).set(into);
            b.get(t[0]).ld(VIEW_PTR).set(t[2]);
            b.get(t[0]).ld(VIEW_LEN).set(t[3]);
            b.get(t[1]).ld(VIEW_PTR).set(t[4]);
            b.get(t[1]).ld(VIEW_LEN).set(t[5]);
            if rev {
                b.get(t[3]).set(t[6]);
            } else {
                b.c(0).set(t[6]);
            }
            func.instruction(&I::Block(BlockType::Empty));
            func.instruction(&I::Loop(BlockType::Empty));
            func.instruction(&I::LocalGet(l[0]));
            func.instruction(&I::I64Eqz);
            func.instruction(&I::BrIf(1));
            let mut b = B::new(func);
            if rev {
                b.get(t[2])
                    .c(0)
                    .get(t[6])
                    .get(t[4])
                    .get(t[5])
                    .c(1)
                    .call(search)
                    .tee(t[7]);
            } else {
                b.get(t[2])
                    .get(t[6])
                    .get(t[3])
                    .get(t[4])
                    .get(t[5])
                    .c(0)
                    .call(search)
                    .tee(t[7]);
            }
            b.c(0).i(I::I32LtS).i(I::BrIf(1));
            if rev {
                // the part after the match: [m + nn, end)
                b.get(t[7])
                    .get(t[5])
                    .i(I::I32Add)
                    .set(t[8])
                    .get(t[6])
                    .set(t[9]);
            } else {
                b.get(t[6]).set(t[8]).get(t[7]).set(t[9]);
            }
            self.emit_list_part(t[0], t[8], t[9], t[10], t[11], into, app, func);
            let mut b = B::new(func);
            if rev {
                b.get(t[7]).set(t[6]);
            } else {
                b.get(t[7]).get(t[5]).i(I::I32Add).set(t[6]);
            }
            b.get(l[0]).c64(1).i(I::I64Sub).set(l[0]);
            b.i(I::Br(0));
            func.instruction(&I::End);
            func.instruction(&I::End);
            // the last part: [pos, sn) (split) / [0, end) (rsplit)
            let mut b = B::new(func);
            if rev {
                b.c(0).set(t[8]).get(t[6]).set(t[9]);
            } else {
                b.get(t[6]).set(t[8]).get(t[3]).set(t[9]);
            }
            self.emit_list_part(t[0], t[8], t[9], t[10], t[11], into, app, func);
            if rev {
                let h = self.str_helper(H::ListReverse);
                func.instruction(&I::LocalGet(into));
                func.instruction(&I::Call(h));
            }
            let _ = env;
            Some(())
        })();
        ctx.str_depth = d;
        r
    }

    /// Append the byte range `[lo, hi)` of the view in `view_l` (a fresh finished view) to the list in `list_l`.
    #[allow(clippy::too_many_arguments)]
    fn emit_list_part(
        &self,
        view_l: u32,
        lo_l: u32,
        hi_l: u32,
        n_l: u32,
        p_l: u32,
        list_l: u32,
        app: u32,
        func: &mut Function,
    ) {
        let env = self.str_env();
        let v = self.finish_range("split", view_l, lo_l, hi_l, n_l, p_l, func);
        v.list_store(&env, list_l);
        func.instruction(&I::LocalSet(n_l));
        func.instruction(&I::LocalGet(list_l));
        func.instruction(&I::LocalGet(n_l));
        func.instruction(&I::Call(app));
        func.instruction(&I::LocalSet(list_l));
    }

    /// `s.partition(sep)` / `s.rpartition(sep)` into a new 3-tuple in `into`.
    #[allow(clippy::too_many_arguments)]
    fn emit_str_partition(
        &self,
        recv: &Expr,
        attr: &str,
        args: &[Expr],
        kwargs: &[Keyword],
        into: u32,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<()> {
        let env = self.str_env();
        let bound = match str_binder::bind(attr, args, kwargs, Default::default()) {
            Ok(b) => b,
            Err(e) => {
                self.ice_str(&format!("a partition the binder refuses ({e})"), func);
                return None;
            }
        };
        let rev = attr == "rpartition";
        let d = ctx.str_depth;
        let (t, _) = self.sv_at(ctx, d, func)?;
        ctx.str_depth = d + 1;
        let r = (|| -> Option<()> {
            self.str_into(recv, t[0], ctx, func)?;
            self.str_into(bound.get("sep")?, t[1], ctx, func)?;
            func.instruction(&I::LocalGet(t[1]));
            func.instruction(&I::I32Load(mem(VIEW_LEN, 2)));
            func.instruction(&I::I32Eqz);
            func.instruction(&I::If(BlockType::Empty));
            self.emit_str_raise(pyths_hir::GenRaise::EmptySeparator, ctx, func);
            func.instruction(&I::End);
            let new = self.str_helper(H::ListNew);
            let search = self.str_helper(H::Search);
            let mut b = B::new(func);
            b.c(3).call(new).set(into);
            b.get(into).c(3).st(LIST_LEN);
            b.get(t[0]).ld(VIEW_PTR).set(t[2]);
            b.get(t[0]).ld(VIEW_LEN).set(t[3]);
            // `kind1 < kind2 || len1 < len2` (code points): the not-found arm, no search
            self.kind_wider(&mut b, t[0], t[1]);
            cp_longer(&mut b, t[0], t[1]);
            b.i(I::I32Or);
            b.if_r(ValType::I32);
            b.c(-1);
            b.els();
            b.get(t[2])
                .c(0)
                .get(t[3])
                .get(t[1])
                .ld(VIEW_PTR)
                .get(t[1])
                .ld(VIEW_LEN)
                .c(i32::from(rev));
            b.call(search);
            b.end();
            b.set(t[4]);
            b.get(t[4]).c(0).i(I::I32LtS);
            // the three elements, each finished (or the receiver / the sep shared: immutable views)
            let elem = |this: &Self, k: u32, v: StrView, func: &mut Function| {
                v.list_store(&this.str_env(), into);
                func.instruction(&I::LocalSet(t[9]));
                emit_list_elem_addr(func, into, ListIdx::Const(k));
                func.instruction(&I::LocalGet(t[9]));
                func.instruction(&I::I32Store(mem(0, 2)));
            };
            func.instruction(&I::If(BlockType::Empty));
            {
                // not found: (s, '', '') / ('', '', s)
                func.instruction(&I::I32Const(0));
                func.instruction(&I::LocalSet(t[5]));
                for k in 0..3u32 {
                    let whole = if rev { k == 2 } else { k == 0 };
                    let v = if whole {
                        emit_str_local_get(&env, &StrLocal { idx: t[0] }, func)
                    } else {
                        self.finish_range("partition", t[0], t[5], t[5], t[6], t[7], func)
                    };
                    elem(self, k, v, func);
                }
            }
            func.instruction(&I::Else);
            {
                // found at m: (s[:m], sep, s[m + nn:])
                func.instruction(&I::I32Const(0));
                func.instruction(&I::LocalSet(t[5]));
                let v = self.finish_range("partition", t[0], t[5], t[4], t[6], t[7], func);
                elem(self, 0, v, func);
                let v = emit_str_local_get(&env, &StrLocal { idx: t[1] }, func);
                elem(self, 1, v, func);
                let mut b = B::new(func);
                b.get(t[4]).get(t[1]).ld(VIEW_LEN).i(I::I32Add).set(t[5]);
                let v = self.finish_range("partition", t[0], t[5], t[3], t[6], t[7], func);
                elem(self, 2, v, func);
            }
            func.instruction(&I::End);
            Some(())
        })();
        ctx.str_depth = d;
        r
    }

    /// THE non-str-valued A4-O forms in a generic position (the `emit_expr` hook): find family, affixes, `in`,
    /// ordering, `not`, `bool`, `isinstance`, `ord`, `len` of a list / tuple / str. Returns whether it emitted.
    pub(super) fn str_emit_expr(
        &self,
        e: &Expr,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> bool {
        let Some(ty) = self.str_type_of(e, ctx) else {
            return false;
        };
        let env = self.str_env();
        match ty {
            WasmType::Ptr => {
                if let Some(v) = self.emit_str_operand(e, ctx, func) {
                    v.consume(&env, "value");
                }
            }
            WasmType::OptStr => {
                if let Some(o) = self.emit_optstr_operand(e, ctx, func) {
                    o.consume(&env, "value");
                }
            }
            WasmType::PtrList(_) | WasmType::PtrTuple(_) => {
                let _ = self.emit_str_list_value(e, ctx, func);
            }
            _ => {
                let _ = self.emit_str_scalar(e, ctx, func);
            }
        }
        true
    }

    fn emit_str_scalar(&self, e: &Expr, ctx: &mut FuncContext, func: &mut Function) -> Option<()> {
        let env = self.str_env();
        match &e.kind {
            ExprKind::Call {
                func: callee,
                args,
                kwargs,
                ..
            } => match &callee.kind {
                ExprKind::Attribute { value, attr, .. } => {
                    self.emit_str_query(value, attr, args, kwargs, ctx, func)
                }
                ExprKind::Name(n) => match (n.as_str(), args.as_slice()) {
                    ("len", [a]) => {
                        match self.expr_type(a, ctx) {
                            WasmType::Ptr | WasmType::OptStr => self.emit_str_len(a, ctx, func),
                            WasmType::PtrList(_) => {
                                self.emit_str_list_value(a, ctx, func)?;
                                func.instruction(&I::I32Load(mem(0, 2)));
                                func.instruction(&I::I64ExtendI32U);
                            }
                            WasmType::PtrTuple(es) => {
                                self.emit_str_list_value(a, ctx, func)?;
                                func.instruction(&I::Drop);
                                func.instruction(&I::I64Const(es.len() as i64));
                            }
                            _ => self.ice_str("`len` of this value", func),
                        }
                        Some(())
                    }
                    ("bool", [a]) => self.emit_str_truth(a, ctx, func),
                    ("int", [a]) => self.emit_str_parse(true, a, None, ctx, func),
                    ("int", [a, base]) => self.emit_str_parse(true, a, Some(base), ctx, func),
                    ("float", [a]) => self.emit_str_parse(false, a, None, ctx, func),
                    ("ord", [a]) => {
                        let d = ctx.str_depth;
                        let (t, _) = self.sv_at(ctx, d, func)?;
                        ctx.str_depth = d + 1;
                        let r = self.str_into(a, t[0], ctx, func);
                        ctx.str_depth = d;
                        r?;
                        let msg = self.str_helper(H::OrdMsg);
                        let ord = self.str_helper(H::Ord);
                        func.instruction(&I::LocalGet(t[0]));
                        func.instruction(&I::I32Load(mem(VIEW_CPLEN, 2)));
                        func.instruction(&I::I32Const(1));
                        func.instruction(&I::I32Ne);
                        func.instruction(&I::If(BlockType::Empty));
                        func.instruction(&I::LocalGet(t[0]));
                        func.instruction(&I::I32Load(mem(VIEW_CPLEN, 2)));
                        func.instruction(&I::Call(msg));
                        func.instruction(&I::GlobalSet(self.err_msg_global_idx));
                        // the message is the length-dependent `__err_msg` the helper just built (#565 entry `ord_length`)
                        self.emit_generated_raise(pyths_hir::GenRaise::OrdLength, ctx, func);
                        func.instruction(&I::End);
                        let v = emit_str_local_get(&env, &StrLocal { idx: t[0] }, func);
                        v.consume(&env, "ord");
                        func.instruction(&I::Call(ord));
                        Some(())
                    }
                    ("isinstance", [a, tys]) => {
                        let names = pyths_hir::wasm_analysis::str_subset::isinstance_types(tys)
                            .unwrap_or_default();
                        let has = |n: &str| names.contains(&n);
                        match self.expr_type(a, ctx) {
                            WasmType::Ptr => {
                                let v = self.emit_str_operand(a, ctx, func)?;
                                v.consume(&env, "isinstance");
                                func.instruction(&I::Drop);
                                func.instruction(&I::I32Const(i32::from(has("str"))));
                            }
                            _ => {
                                let o = self.emit_optstr_operand(a, ctx, func)?;
                                o.consume(&env, "isinstance");
                                // a view -> `str in T`; None -> `NoneType in T`
                                func.instruction(&I::If(BlockType::Result(ValType::I32)));
                                func.instruction(&I::I32Const(i32::from(has("str"))));
                                func.instruction(&I::Else);
                                func.instruction(&I::I32Const(i32::from(has("NoneType"))));
                                func.instruction(&I::End);
                            }
                        }
                        Some(())
                    }
                    _ => {
                        self.ice_str(&format!("the builtin `{n}` in a str position"), func);
                        None
                    }
                },
                _ => {
                    self.ice_str("a str call of this form", func);
                    None
                }
            },
            ExprKind::UnaryOp { operand, .. } => {
                self.emit_str_truth(operand, ctx, func)?;
                func.instruction(&I::I32Eqz);
                Some(())
            }
            ExprKind::Compare { left, comparisons } => {
                let (op, r) = &comparisons[0];
                self.emit_str_compare(left, *op, r, ctx, func)
            }
            ExprKind::BinOp { left, op, right } => {
                self.emit_str_compare(left, *op, right, ctx, func)
            }
            _ => {
                self.ice_str("a str-typed expression of this form", func);
                None
            }
        }
    }

    /// One str comparison link: `==` / `!=` (A4-R), the ordering (`__s_cmp`), `in` / `not in`.
    fn emit_str_compare(
        &self,
        left: &Expr,
        op: BinOp,
        right: &Expr,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<()> {
        let lt = self.expr_type(left, ctx);
        let rt = self.expr_type(right, ctx);
        // the identity test against `None` is the typed str checker's form, not a table row (`str_is_none_form`)
        let is_none_form = matches!(op, BinOp::Is | BinOp::IsNot)
            && str_binder::is_none_literal(right)
            && matches!(lt, WasmType::Ptr | WasmType::OptStr);
        if !is_none_form
            && !self.op_row_at_emit(crate::opcells::OpSite::Binary(op), &lt, Some(&rt), func)
        {
            return None;
        }
        match op {
            // plan O-9 (review r1 OQ-A): `x is None` / `x is not None`. A `str | None` local is its i32 (0 = None);
            // a `str` value is never None (evaluated for its effects, then the constant)
            BinOp::Is | BinOp::IsNot if is_none_form => {
                let env = self.str_env();
                match lt {
                    WasmType::OptStr => {
                        let o = self.emit_optstr_operand(left, ctx, func)?;
                        o.consume(&env, "is None");
                        if op == BinOp::Is {
                            func.instruction(&I::I32Eqz);
                        } else {
                            func.instruction(&I::I32Const(0));
                            func.instruction(&I::I32Ne);
                        }
                    }
                    _ => {
                        let v = self.emit_str_operand(left, ctx, func)?;
                        v.consume(&env, "is None");
                        func.instruction(&I::Drop);
                        func.instruction(&I::I32Const(i32::from(op == BinOp::IsNot)));
                    }
                }
                Some(())
            }
            BinOp::Eq | BinOp::NotEq => {
                self.emit_str_eq(left, right, op == BinOp::NotEq, ctx, func);
                Some(())
            }
            BinOp::Lt | BinOp::LtEq | BinOp::Gt | BinOp::GtEq => {
                let d = ctx.str_depth;
                let (t, _) = self.sv_at(ctx, d, func)?;
                ctx.str_depth = d + 1;
                let r = self
                    .str_into(left, t[0], ctx, func)
                    .and_then(|_| self.str_into(right, t[1], ctx, func));
                ctx.str_depth = d;
                r?;
                let cmp = self.str_helper(H::Cmp);
                func.instruction(&I::LocalGet(t[0]));
                func.instruction(&I::LocalGet(t[1]));
                func.instruction(&I::Call(cmp));
                func.instruction(&I::I32Const(0));
                func.instruction(&match op {
                    BinOp::Lt => I::I32LtS,
                    BinOp::LtEq => I::I32LeS,
                    BinOp::Gt => I::I32GtS,
                    _ => I::I32GeS,
                });
                Some(())
            }
            BinOp::In | BinOp::NotIn => {
                let d = ctx.str_depth;
                let (t, l) = self.sv_at(ctx, d, func)?;
                ctx.str_depth = d + 1;
                let r = (|| -> Option<()> {
                    self.str_into(left, t[0], ctx, func)?;
                    if rt == WasmType::Ptr {
                        // substring (`PyUnicode_Contains`): a byte search (found / not found is arm-independent)
                        self.str_into(right, t[1], ctx, func)?;
                        if str_fault("str_contains_via_find") {
                            // MUTANT (perf control): the pre-port shape, the general find
                            let find = self.str_helper(H::Find);
                            let mut b = B::new(func);
                            b.get(t[1])
                                .get(t[0])
                                .c64(0)
                                .c64(0)
                                .c(0)
                                .c(1)
                                .c(0)
                                .call(find);
                            b.c64(0).i(I::I64GeS);
                            return Some(());
                        }
                        let contains = self.str_helper(H::Contains);
                        match ascii_literal_set(right) {
                            Some((lo, hi)) => {
                                // the haystack is an ASCII literal: a ONE-byte needle is decided by the literal's
                                // exact byte set (a non-ASCII byte is in no ASCII literal: `PyUnicode_Contains`'s
                                // `kind1 < kind2`); any other needle (empty, longer) takes the helper
                                let mut b = B::new(func);
                                b.get(t[0]).ld(VIEW_LEN).c(1).i(I::I32Eq);
                                b.if_r(ValType::I32);
                                b.get(t[0]).ld(VIEW_PTR).ld8().set(t[2]);
                                // bit(byte) of the 128-bit set: lo for byte < 64, hi for 64..127, 0 above
                                b.c64(lo)
                                    .get(t[2])
                                    .i(I::I64ExtendI32U)
                                    .i(I::I64ShrU)
                                    .c64(1)
                                    .i(I::I64And)
                                    .i(I::I32WrapI64);
                                b.c64(hi)
                                    .get(t[2])
                                    .i(I::I64ExtendI32U)
                                    .i(I::I64ShrU)
                                    .c64(1)
                                    .i(I::I64And)
                                    .i(I::I32WrapI64);
                                b.c(0);
                                b.get(t[2]).c(0x80).i(I::I32LtU).i(I::Select);
                                b.get(t[2]).c(0x40).i(I::I32LtU);
                                if str_fault("str_contains_set_wrong_half") {
                                    // MUTANT: the halves swapped (a byte < 64 tested in the 64-127 half)
                                    b.i(I::I32Eqz);
                                }
                                b.i(I::Select);
                                b.els();
                                b.get(t[1]).get(t[0]).call(contains);
                                b.end();
                            }
                            None => {
                                let mut b = B::new(func);
                                b.get(t[1]).get(t[0]).call(contains);
                            }
                        }
                    } else {
                        let lst = self.emit_str_list_into(right, t[1], ctx, func)?;
                        let inl = self.str_helper(H::InList);
                        func.instruction(&I::LocalGet(lst));
                        func.instruction(&I::LocalGet(t[0]));
                        func.instruction(&I::Call(inl));
                    }
                    let _ = l;
                    Some(())
                })();
                ctx.str_depth = d;
                r?;
                if op == BinOp::NotIn {
                    func.instruction(&I::I32Eqz);
                }
                Some(())
            }
            _ => {
                self.ice_str(&format!("the comparison {op:?} of str operands"), func);
                None
            }
        }
    }

    /// The int / bool-valued str methods: the find family, startswith / endswith, isascii.
    fn emit_str_query(
        &self,
        recv: &Expr,
        attr: &str,
        args: &[Expr],
        kwargs: &[Keyword],
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<()> {
        let env = self.str_env();
        // V-A4-8 kw-dropped: the lowering ignores the optional keywords (`sep=` kept, or the call is MU3's)
        let kept: Vec<Keyword>;
        let kw: &[Keyword] = if str_fault("str_kw_dropped") {
            kept = kwargs
                .iter()
                .filter(|k| k.name.as_deref() == Some("sep"))
                .cloned()
                .collect();
            &kept
        } else {
            kwargs
        };
        let bound = match str_binder::bind(attr, args, kw, str_binder::lowering_faults()) {
            Ok(b) => b,
            Err(e) => {
                self.ice_str(&format!("a str method the binder refuses ({e})"), func);
                return None;
            }
        };
        if attr != "isascii" && attr.starts_with("is") {
            return self.emit_ucd_predicate(recv, attr, ctx, func);
        }
        let d = ctx.str_depth;
        let (t, l) = self.sv_at(ctx, d, func)?;
        ctx.str_depth = d + 1;
        let r = (|| -> Option<()> {
            self.str_into(recv, t[0], ctx, func)?;
            if attr == "isascii" {
                self.emit_fast("isascii", t[0], t[1], func);
                func.instruction(&I::LocalGet(t[1]));
                return Some(());
            }
            let mode: i32 = match attr {
                "find" | "index" => 0,
                "rfind" | "rindex" => 1,
                "count" => 2,
                "startswith" => 3,
                _ => 4,
            };
            let first = bound.slots[0]?;
            // the needle: a str, or a tuple (display / value) of str (startswith / endswith)
            let tuple = mode >= 3 && matches!(self.expr_type(first, ctx), WasmType::PtrTuple(_));
            if tuple {
                let got = self.emit_str_list_into(first, t[1], ctx, func)?;
                if got != t[1] {
                    func.instruction(&I::LocalGet(got));
                    func.instruction(&I::LocalSet(t[1]));
                    log_list_alias(&env, got, t[1]);
                }
            } else {
                self.str_into(first, t[1], ctx, func)?;
            }
            let g0 = self.int_into(bound.slots[1], l[0], ctx, func)?;
            let g1 = self.int_into(bound.slots[2], l[1], ctx, func)?;
            let low: &'static str = match attr {
                "find" => "find",
                "rfind" => "rfind",
                "index" => "index",
                "rindex" => "rindex",
                "count" => "count",
                "startswith" => "startswith",
                _ => "endswith",
            };
            self.emit_fast(low, t[0], t[2], func);
            let find = self.str_helper(H::Find);
            let flags = i32::from(g0) | (i32::from(g1) << 1);
            if tuple {
                // any element matches (CPython tries them in order; no side effects)
                let mut b = B::new(func);
                b.c(0).set(t[3]).c(0).set(t[4]);
                let brk = b.blk();
                let top = b.lp();
                b.get(t[4]).get(t[1]).ld(LIST_LEN).i(I::I32GeU).br_if(brk);
                b.get(t[0]);
                b.elem(t[1], t[4]).ld(0);
                b.get(l[0])
                    .get(l[1])
                    .c(flags)
                    .get(t[2])
                    .c(mode)
                    .call(find)
                    .i(I::I32WrapI64);
                b.if_();
                b.c(1).set(t[3]).br(brk);
                b.end();
                b.inc(t[4]).br(top);
                b.end().end();
                b.get(t[3]);
                return Some(());
            }
            let mut b = B::new(func);
            b.get(t[0])
                .get(t[1])
                .get(l[0])
                .get(l[1])
                .c(flags)
                .get(t[2])
                .c(mode)
                .call(find);
            match attr {
                "startswith" | "endswith" => {
                    func.instruction(&I::I32WrapI64);
                }
                "index" | "rindex" => {
                    func.instruction(&I::LocalTee(l[2]));
                    func.instruction(&I::I64Const(0));
                    func.instruction(&I::I64LtS);
                    func.instruction(&I::If(BlockType::Empty));
                    self.emit_str_raise(pyths_hir::GenRaise::SubstringNotFound, ctx, func);
                    func.instruction(&I::End);
                    func.instruction(&I::LocalGet(l[2]));
                }
                _ => {}
            }
            Some(())
        })();
        ctx.str_depth = d;
        r
    }

    /// THE str-kernel statement hook: assignments of str kinds (and tuple unpacking), `x += t`, a `for` over a
    /// str / list / tuple, `xs.append(v)`, and expression statements of str-owned forms. Returns whether it
    /// emitted the statement.
    pub(super) fn str_emit_stmt(
        &self,
        s: &Stmt,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> bool {
        let env = self.str_env();
        match &s.kind {
            StmtKind::Assign { targets, value } => {
                let [tg] = targets.as_slice() else {
                    return false;
                };
                match &tg.kind {
                    ExprKind::Name(n) => {
                        let Some((idx, lt)) = ctx.get_local(n) else {
                            return false;
                        };
                        match lt {
                            WasmType::OptStr => {
                                if let Some(o) = self.emit_optstr_operand(value, ctx, func) {
                                    o.store_local(&env, idx, func);
                                }
                                true
                            }
                            WasmType::PtrList(_) | WasmType::PtrTuple(_) if is_str_kind(&lt) => {
                                let d = ctx.str_depth;
                                if let Some((t, _)) = self.sv_at(ctx, d, func) {
                                    ctx.str_depth = d + 1;
                                    let got = self.emit_str_list_into(value, t[11], ctx, func);
                                    ctx.str_depth = d;
                                    if let Some(got) = got {
                                        func.instruction(&I::LocalGet(got));
                                        func.instruction(&I::LocalSet(idx));
                                        log_list_alias(&env, got, idx);
                                    }
                                }
                                true
                            }
                            _ => false,
                        }
                    }
                    ExprKind::Tuple(elts) => {
                        let d = ctx.str_depth;
                        let Some((t, _)) = self.sv_at(ctx, d, func) else {
                            return true;
                        };
                        ctx.str_depth = d + 1;
                        let got = self.emit_str_list_into(value, t[11], ctx, func);
                        ctx.str_depth = d;
                        let Some(got) = got else { return true };
                        for (k, x) in elts.iter().enumerate() {
                            let ExprKind::Name(n) = &x.kind else {
                                self.ice_str("a tuple-unpacking target that is not a name", func);
                                return true;
                            };
                            let Some((idx, WasmType::Ptr)) = ctx.get_local(n) else {
                                self.ice_str("a tuple-unpacking target with no str local", func);
                                return true;
                            };
                            func.instruction(&I::I32Const(k as i32));
                            func.instruction(&I::LocalSet(t[10]));
                            let v = emit_load_str_elem(&env, got, t[10], func);
                            v.store_local(&env, idx, func);
                        }
                        true
                    }
                    _ => false,
                }
            }
            StmtKind::AugAssign {
                target,
                op: AugAssignOp::Add,
                value,
            } => {
                let ExprKind::Name(n) = &target.kind else {
                    return false;
                };
                let Some((idx, WasmType::Ptr)) = ctx.get_local(n) else {
                    return false;
                };
                if let Some(v) = self.emit_str_concat(target, value, ctx, func) {
                    v.store_local(&env, idx, func);
                }
                true
            }
            StmtKind::For {
                target,
                iter,
                body,
                else_body,
                ..
            } => {
                let it = self.expr_type(iter, ctx);
                if !(matches!(it, WasmType::Ptr) || (is_str_kind(&it) && it != WasmType::OptStr)) {
                    return false;
                }
                self.emit_str_for(target, iter, &it, body, else_body, ctx, func);
                true
            }
            StmtKind::Expr(e) => {
                if let ExprKind::Call {
                    func: callee, args, ..
                } = &e.kind
                {
                    if let ExprKind::Attribute { value, attr, .. } = &callee.kind {
                        if attr == "append" {
                            if let ExprKind::Name(n) = &value.kind {
                                if let Some((idx, lt)) = ctx.get_local(n) {
                                    if matches!(lt, WasmType::PtrList(_)) && is_str_kind(&lt) {
                                        let app = self.str_helper(H::ListAppend);
                                        func.instruction(&I::LocalGet(idx));
                                        if let Some(v) = args
                                            .first()
                                            .and_then(|a| self.emit_str_operand(a, ctx, func))
                                        {
                                            v.list_store(&env, idx);
                                            func.instruction(&I::Call(app));
                                            func.instruction(&I::LocalSet(idx));
                                        }
                                        return true;
                                    }
                                }
                            }
                        }
                    }
                }
                if self.str_type_of(e, ctx).is_some() {
                    self.str_emit_expr(e, ctx, func);
                    func.instruction(&I::Drop);
                    return true;
                }
                false
            }
            _ => false,
        }
    }

    /// `for var in <str | list[str] | tuple[str]>`: the B1 loop layout of `emit_for_list` (`break` / `continue`
    /// through the label stack), the per-target temps `$for_p_` (the view / list), `$for_i_` (byte position /
    /// index), `$for_n_` (byte length / count).
    #[allow(clippy::too_many_arguments)]
    fn emit_str_for(
        &self,
        target: &Expr,
        iter: &Expr,
        it: &WasmType,
        body: &[Stmt],
        else_body: &Option<Vec<Stmt>>,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) {
        let env = self.str_env();
        let ExprKind::Name(var) = &target.kind else {
            return self.ice_str("a str `for` target that is not a name", func);
        };
        let Some((var_l, WasmType::Ptr)) = ctx.get_local(var) else {
            return self.ice_str("a str `for` target with no str local", func);
        };
        let p_l = ctx.get_or_alloc_local(&super::tmp_name("for_p_", var), WasmType::I32);
        let i_l = ctx.get_or_alloc_local(&super::tmp_name("for_i_", var), WasmType::I32);
        let n_l = ctx.get_or_alloc_local(&super::tmp_name("for_n_", var), WasmType::I32);
        let is_str = *it == WasmType::Ptr;
        // the iterable, once
        let d = ctx.str_depth;
        let Some((t, _)) = self.sv_at(ctx, d, func) else {
            return;
        };
        ctx.str_depth = d + 1;
        let ok = if is_str {
            self.str_into(iter, p_l, ctx, func).is_some()
        } else {
            match self.emit_str_list_into(iter, t[11], ctx, func) {
                Some(got) => {
                    func.instruction(&I::LocalGet(got));
                    func.instruction(&I::LocalSet(p_l));
                    log_list_alias(&env, got, p_l);
                    true
                }
                None => false,
            }
        };
        ctx.str_depth = d;
        if !ok {
            return;
        }
        // a str's byte length is fixed (immutable), read once into `n_l`; a LIST's length is re-read from the
        // header on every iteration (CPython's list iterator: `for x in xs: xs.append(x)` sees the growth;
        // review r1 B1)
        // (`str_for_cached_len` MUTANT: the pre-fix shape — the list's length read once, before the loop)
        let cached = is_str || str_fault("str_for_cached_len");
        if cached {
            func.instruction(&I::LocalGet(p_l));
            func.instruction(&I::I32Load(mem(
                if is_str { VIEW_LEN } else { LIST_LEN },
                2,
            )));
            func.instruction(&I::LocalSet(n_l));
        }
        func.instruction(&I::I32Const(0));
        func.instruction(&I::LocalSet(i_l));
        let has_else = else_body.is_some();
        let break_abs = ctx.push_label();
        func.instruction(&I::Block(BlockType::Empty));
        let normal_abs = if has_else {
            let n = ctx.push_label();
            func.instruction(&I::Block(BlockType::Empty));
            n
        } else {
            break_abs
        };
        let top_abs = ctx.push_label();
        func.instruction(&I::Loop(BlockType::Empty));
        func.instruction(&I::LocalGet(i_l));
        if cached {
            func.instruction(&I::LocalGet(n_l));
        } else {
            func.instruction(&I::LocalGet(p_l));
            func.instruction(&I::I32Load(mem(LIST_LEN, 2)));
        }
        func.instruction(&I::I32GeU);
        func.instruction(&I::BrIf(ctx.br_depth_to(normal_abs)));
        // the element
        if is_str {
            // the code point at byte i (its own finished view), then i += its width
            let Some((t, l)) = self.sv_at(ctx, ctx.str_depth, func) else {
                return;
            };
            let mut b = B::new(func);
            b.get(p_l).ld(VIEW_PTR).set(t[0]);
            let Some(c) = self.cp_cache(ctx, l[0], func) else {
                return;
            };
            let v = self.emit_cp_view(t[0], i_l, t[1], t[2], t[3], n_l, c, func);
            self.emit_loop_var_store(v, var_l, t[4], func);
            func.instruction(&I::LocalGet(i_l));
            func.instruction(&I::LocalGet(t[1]));
            func.instruction(&I::I32Add);
            func.instruction(&I::LocalSet(i_l));
        } else {
            let v = emit_load_str_elem(&env, p_l, i_l, func);
            let Some((t, _)) = self.sv_at(ctx, ctx.str_depth, func) else {
                return;
            };
            self.emit_loop_var_store(v, var_l, t[4], func);
            func.instruction(&I::LocalGet(i_l));
            func.instruction(&I::I32Const(1));
            func.instruction(&I::I32Add);
            func.instruction(&I::LocalSet(i_l));
        }
        let continue_abs = ctx.push_label();
        func.instruction(&I::Block(BlockType::Empty));
        ctx.loop_labels.push(LoopLabels {
            break_abs,
            continue_abs,
        });
        for st in body {
            self.emit_stmt(st, ctx, func);
        }
        ctx.loop_labels.pop();
        func.instruction(&I::End);
        ctx.pop_label();
        func.instruction(&I::Br(ctx.br_depth_to(top_abs)));
        func.instruction(&I::End);
        ctx.pop_label();
        if let Some(else_b) = else_body {
            func.instruction(&I::End);
            ctx.pop_label();
            for st in else_b {
                self.emit_stmt(st, ctx, func);
            }
        }
        func.instruction(&I::End);
        ctx.pop_label();
    }

    /// The loop variable's store. V-A4-22 `loop-var-forge` (S4 shape): a forged header copy, the token from an
    /// unlogged local.
    fn emit_loop_var_store(&self, v: StrView, var_l: u32, tmp_l: u32, func: &mut Function) {
        let env = self.str_env();
        if str_fault("str_loopvar_forge") {
            func.instruction(&I::LocalSet(tmp_l));
            drop(v);
            self.emit_forged_header(tmp_l, var_l, func);
            return;
        }
        v.store_local(&env, var_l, func);
    }
}
