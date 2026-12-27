//! A.4 (spec `specs/22-10-26-lib-a4-string-subset`, requirements §4.1 / R-A4-1..R-A4-7, the
//! Unicode spec's R-U-W4 (a2)): the SEALED string-view tokens of the WASM codegen.
//!
//! A `str` value inside a kernel is the i32 address of a 16-byte VIEW HEADER
//! (`pyths-0.2.10-str-v1`):
//!
//! ```text
//!   +0  u32 ptr     address of the first UTF-8 byte (never inline: the bytes live elsewhere)
//!   +4  u32 len     byte length
//!   +8  i32 flag    1 = KNOWN_ASCII; any other value = walk (consumers test `flag == 1`)
//!   +12 u32 cplen   number of code points
//! ```
//!
//! `__strFinish(ptr, len) -> view` (`emit::WasmEmitter::emit_str_finish_function`) is the ONLY code
//! that allocates a header and the only writer of its four fields (R-A4-2). In the codegen every
//! `str` operand or result is a [`StrView`] token; its fields are private to this module, so the
//! ONLY ways to obtain one are the SEVEN constructors below (R-A4-3 + R-A4-7):
//!
//! 1. [`emit_str_finish`] (a [`FinishSrc`]: `OutBuf` | `HostBytes` | `DataBytes`),
//! 2. [`StrView::merge`] (the two arms of a str-valued conditional),
//! 3. [`emit_call_body`] (a user function's `$body` returning `str`),
//! 4. [`emit_load_str_elem`] (an in-kernel `list[str]` element; A4-O),
//! 5. [`emit_body_param`] (a `str` parameter of a `$body`),
//! 6. [`emit_str_local_get`] (a `str` local, the hoisted literals included),
//! 7. [`emit_narrow`] (an [`OptStrView`] on the branch where its `None` test excluded 0).
//!
//! [`OutBuf`] is the only byte-store handle; [`emit_str_finish`] CONSUMES it, so a store after the
//! finish does not compile. None of the token types derives `Clone`, `Copy` or `Default`: a token
//! cannot be duplicated or conjured. The in-crate `syn` scan (`seal_scan` below) pins the set.
//!
//! PROVENANCE (validation V-A4-2, the converse test): every token carries the raw origins of the
//! view it stands for; in a test build (`cfg(test)` / the `test-faults` feature) every consumer read,
//! local store, call argument and return is logged, and [`converse_problems`] resolves every read
//! through merges, callee returns, body parameters and locals to its leaves, which must all be
//! `emit_str_finish` sites. A release build compiles the log to nothing.

// The seal declares every token of R-A4-3 now (A4-R); the `list[str]` producers (`StrList`,
// `emit_load_str_elem`, `Raw::ListElem`, `Event::ListStore`) and `StrFnSig` are first USED by A4-O,
// and the provenance log is read only by the test builds' converse test.
#![allow(dead_code)]

use wasm_encoder::{Instruction, MemArg};

use crate::emit::Function;

/// The header field offsets (requirements §4.1).
pub const VIEW_PTR: u64 = 0;
pub const VIEW_LEN: u64 = 4;
pub const VIEW_FLAG: u64 = 8;
pub const VIEW_CPLEN: u64 = 12;
/// The header size (8-aligned, allocated only by `__strFinish`).
pub const VIEW_BYTES: i32 = 16;
/// The one flag value that means "every byte < 0x80". Any other value walks (`flag == 1`, §4.1).
pub const FLAG_KNOWN_ASCII: i32 = 1;
/// The walk values name the string's width class, CPython's `PyASCIIObject.state.kind` (computed once, by
/// `__strFinish`, from the largest byte: continuation bytes 0x80-0xBF sort below every multi-byte lead): a
/// non-ASCII string whose code points are all <= U+00FF (leads C2 / C3) is kind 1 and keeps the walk value 0; kind 2
/// (<= U+FFFF, leads C4-EF, the lone surrogates' ED included) is 0x200; kind 4 is 0x400. `flag >> 8` is the kind code
/// (0 for CPython's kind 1, ASCII included); the low byte is free (the walk probe ORs 3 into it).
pub const FLAG_UCS1: i32 = 0;
pub const FLAG_UCS2: i32 = 0x200;
pub const FLAG_UCS4: i32 = 0x400;
/// The kind code's shift (`flag >> FLAG_KIND_SHIFT`).
pub const FLAG_KIND_SHIFT: i32 = 8;

pub(crate) fn mem(offset: u64, align: u32) -> MemArg {
    MemArg {
        offset,
        align,
        memory_index: 0,
    }
}

// ------------------------------------------------------------------------------------- provenance
/// One raw origin of a view. `Finish` is the only legal leaf.
#[derive(Debug, Clone, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum Raw {
    /// An `emit_str_finish` site: (owner function, site label, source kind).
    Finish(String, &'static str, &'static str),
    /// A `$body` parameter: resolved through every call argument to it.
    BodyParam(String, u32),
    /// A callee's return: resolved through every `return` of the callee.
    CallRet(String),
    /// A local: resolved through every store to it.
    Local(String, u32),
    /// An in-kernel list element (A4-O): resolved through every element store of the list.
    ListElem(String, u32),
    /// A test-only forging plant (V-A4-2's forge-behind-* mutants). Never a legal leaf.
    Forged(&'static str),
}

/// The raw origins of one view token (a set, kept sorted).
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Origin(pub Vec<Raw>);

impl Origin {
    fn one(r: Raw) -> Origin {
        Origin(vec![r])
    }
    fn union(mut self, other: Origin) -> Origin {
        for r in other.0 {
            if !self.0.contains(&r) {
                self.0.push(r);
            }
        }
        self.0.sort();
        self
    }
}

/// A provenance event (test builds only).
#[derive(Debug, Clone)]
pub enum Event {
    /// A consumer read a view: (owner function, consumer label, origin).
    Consume(String, &'static str, Origin),
    /// A view was stored into a local of the owner function.
    LocalStore(String, u32, Origin),
    /// A view was passed as argument `idx` of a call of `callee`.
    CallArg(String, u32, Origin),
    /// A view was returned by the owner function.
    Return(String, Origin),
    /// A view was stored as an element of an in-kernel list (A4-O).
    ListStore(String, u32, Origin),
}

#[cfg(any(test, feature = "test-faults"))]
thread_local! {
    static LOG: std::cell::RefCell<Vec<Event>> = const { std::cell::RefCell::new(Vec::new()) };
}

#[cfg(any(test, feature = "test-faults"))]
fn log(e: Event) {
    LOG.with(|l| l.borrow_mut().push(e));
}
#[cfg(not(any(test, feature = "test-faults")))]
#[inline]
fn log(_e: Event) {}

/// Drain the provenance log of the current thread (test builds only).
#[cfg(any(test, feature = "test-faults"))]
pub fn take_log() -> Vec<Event> {
    LOG.with(|l| std::mem::take(&mut *l.borrow_mut()))
}

/// The converse provenance test (V-A4-2): every view any consumer read resolves, through merges,
/// callee returns, body parameters and locals, to a non-empty set of `emit_str_finish` leaves.
/// Returns one problem per offending read (empty = GREEN).
pub fn converse_problems(events: &[Event]) -> Vec<String> {
    use std::collections::{BTreeMap, BTreeSet};
    let mut graph: BTreeMap<Raw, BTreeSet<Raw>> = BTreeMap::new();
    let mut add = |k: Raw, o: &Origin| {
        graph.entry(k).or_default().extend(o.0.iter().cloned());
    };
    for e in events {
        match e {
            Event::LocalStore(f, l, o) => add(Raw::Local(f.clone(), *l), o),
            Event::CallArg(callee, i, o) => add(Raw::BodyParam(callee.clone(), *i), o),
            Event::Return(f, o) => add(Raw::CallRet(f.clone()), o),
            Event::ListStore(f, l, o) => add(Raw::ListElem(f.clone(), *l), o),
            Event::Consume(..) => {}
        }
    }
    fn leaves(
        r: &Raw,
        graph: &BTreeMap<Raw, BTreeSet<Raw>>,
        seen: &mut BTreeSet<Raw>,
        out: &mut BTreeSet<Raw>,
    ) {
        if !seen.insert(r.clone()) {
            return;
        }
        match r {
            Raw::Finish(..) | Raw::Forged(_) => {
                out.insert(r.clone());
            }
            other => {
                for n in graph.get(other).into_iter().flatten() {
                    leaves(n, graph, seen, out);
                }
            }
        }
    }
    let mut probs = Vec::new();
    for e in events {
        if let Event::Consume(f, site, o) = e {
            let mut out = BTreeSet::new();
            for r in &o.0 {
                leaves(r, &graph, &mut BTreeSet::new(), &mut out);
            }
            if out.is_empty() {
                probs.push(format!(
                    "{f}: the view read by `{site}` resolves to no emit_str_finish site ({o:?})"
                ));
            }
            for leaf in &out {
                if !matches!(leaf, Raw::Finish(..)) {
                    probs.push(format!(
                        "{f}: the view read by `{site}` has a non-finish origin {leaf:?}"
                    ));
                }
            }
        }
    }
    probs
}

// ------------------------------------------------------------------------------------- test faults
// The A.4 codegen mutants (validation V-A4-1..V-A4-3, V-A4-17): a `cfg(test)` thread-local in the
// in-crate controls, the `test-faults` registry (`pyths --test-fault NAME`) on the shipped path,
// `false` in a release build. ONE predicate for every str plant.
// A plant may be COMBINED with the walk-flag probe or the arm counters (`a+b`): the loose-flag-test
// mutants are RED only under the probe (§4.1), and the reachability rule counts arms beside a plant.
#[cfg(test)]
thread_local! {
    pub(crate) static STR_FAULT: std::cell::RefCell<Vec<&'static str>> = const { std::cell::RefCell::new(Vec::new()) };
}
#[cfg(test)]
pub(crate) fn str_fault(name: &str) -> bool {
    STR_FAULT.with(|f| f.borrow().contains(&name))
}
#[cfg(all(not(test), feature = "test-faults"))]
pub(crate) fn str_fault(name: &str) -> bool {
    crate::test_faults::active().is_some_and(|a| a.split('+').any(|p| p == name))
}
#[cfg(all(not(test), not(feature = "test-faults")))]
#[inline]
pub(crate) fn str_fault(_name: &str) -> bool {
    false
}

// ------------------------------------------------------------------------------------- the tokens
/// The per-function emission context the constructors need.
pub struct StrEnv {
    /// The function index of `__strFinish`.
    pub finish_idx: u32,
    /// The function index of `__alloc`.
    pub alloc_idx: u32,
    /// The owner function (provenance key).
    pub owner: String,
}

/// A finished view whose i32 address is on top of the WASM operand stack. Not `Clone`, not
/// `Copy`, not `Default`: built only by the seven constructors of this module.
#[must_use = "a StrView stands for a value on the WASM stack: consume it"]
#[derive(Debug)]
pub struct StrView {
    origin: Origin,
}

/// A `str | None` value on the stack: the address 0 (None) or a finished view (R-A4-7). Built only
/// from `None` ([`OptStrView::none`]), from a [`StrView`] ([`OptStrView::some`]), by merging two of
/// them, or as a callee's `str | None` result (whose every `return` was one of those).
#[must_use = "an OptStrView stands for a value on the WASM stack: consume it"]
#[derive(Debug)]
pub struct OptStrView {
    origin: Origin,
}

/// The only byte-store handle: a fresh allocation of `len` bytes whose address is in `ptr_local`.
/// Consumed by [`emit_str_finish`] (`FinishSrc::OutBuf`).
#[derive(Debug)]
pub struct OutBuf {
    ptr_local: u32,
    len_local: u32,
}

/// A body-parameter slot of type `str` (the wrapper / `$body` split, requirements §4.2).
#[derive(Debug)]
pub struct StrParam {
    pub idx: u32,
}

/// A local slot holding a view.
#[derive(Debug)]
pub struct StrLocal {
    pub idx: u32,
}

/// An in-kernel `list[str]` value (A4-O; declared here so the seal covers it).
#[derive(Debug)]
pub struct StrList {
    origin: Origin,
}

/// The str shape of a function signature: which params are `str`, and the return kind.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct StrFnSig {
    pub str_params: Vec<u32>,
    pub ret: StrRet,
}

/// The return kind of a function with a str signature.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum StrRet {
    /// Not a str return.
    Other,
    /// `-> str`.
    Str,
    /// `-> str | None`.
    OptStr,
}

/// Where the bytes a finish reads come from (R-U-W4 (a)): a fresh [`OutBuf`] this kernel just
/// wrote, a host record / Arrow slice (`HostBytes`), or the data segment (`DataBytes`).
#[derive(Debug)]
pub enum FinishSrc {
    OutBuf(OutBuf),
    HostBytes { ptr_local: u32, len_local: u32 },
    DataBytes { ptr: u32, len: u32 },
}

impl OutBuf {
    /// Allocate `len` bytes (the byte count is in `len_local`); the address lands in `ptr_local`.
    pub fn alloc(env: &StrEnv, len_local: u32, ptr_local: u32, func: &mut Function) -> OutBuf {
        func.instruction(&Instruction::LocalGet(len_local));
        func.instruction(&Instruction::Call(env.alloc_idx));
        func.instruction(&Instruction::LocalSet(ptr_local));
        OutBuf {
            ptr_local,
            len_local,
        }
    }
    /// The local holding the buffer address (for stores, which take `&self`).
    pub fn ptr_local(&self) -> u32 {
        self.ptr_local
    }
    /// The local holding the byte count.
    pub fn len_local(&self) -> u32 {
        self.len_local
    }
    /// `memory.copy(buf + dst_off_local, src_ptr_local, n_local)`; `dst_off_local = None` = offset 0.
    pub fn copy_in(
        &self,
        dst_off_local: Option<u32>,
        src_ptr_local: u32,
        n_local: u32,
        func: &mut Function,
    ) {
        func.instruction(&Instruction::LocalGet(self.ptr_local));
        if let Some(o) = dst_off_local {
            func.instruction(&Instruction::LocalGet(o));
            func.instruction(&Instruction::I32Add);
        }
        func.instruction(&Instruction::LocalGet(src_ptr_local));
        func.instruction(&Instruction::LocalGet(n_local));
        func.instruction(&Instruction::MemoryCopy {
            dst_mem: 0,
            src_mem: 0,
        });
    }
}

/// CONSTRUCTOR 1/7 — the one finish: push (ptr, len) of `src` and call `__strFinish`. `site` names
/// the producer (provenance).
pub fn emit_str_finish(
    env: &StrEnv,
    src: FinishSrc,
    site: &'static str,
    func: &mut Function,
) -> StrView {
    let kind = match src {
        FinishSrc::OutBuf(b) => {
            func.instruction(&Instruction::LocalGet(b.ptr_local));
            func.instruction(&Instruction::LocalGet(b.len_local));
            "OutBuf"
        }
        FinishSrc::HostBytes {
            ptr_local,
            len_local,
        } => {
            func.instruction(&Instruction::LocalGet(ptr_local));
            func.instruction(&Instruction::LocalGet(len_local));
            "HostBytes"
        }
        FinishSrc::DataBytes { ptr, len } => {
            func.instruction(&Instruction::I32Const(ptr as i32));
            func.instruction(&Instruction::I32Const(len as i32));
            "DataBytes"
        }
    };
    func.instruction(&Instruction::Call(env.finish_idx));
    StrView {
        origin: Origin::one(Raw::Finish(env.owner.to_string(), site, kind)),
    }
}

impl StrView {
    /// CONSTRUCTOR 2/7 — the join of the two arms of a str-valued conditional (no instruction: each
    /// arm left its own view on the stack of its `if` block).
    pub fn merge(a: StrView, b: StrView) -> StrView {
        let origin = if str_fault("str_forge_merge") {
            // V-A4-2 forge-behind-merge: the join forgets its arms
            Origin::one(Raw::Forged("forge-behind-merge"))
        } else {
            a.origin.union(b.origin)
        };
        StrView { origin }
    }

    /// A consumer reads the view (provenance). Returns nothing: the consumer emits its own reads.
    pub fn consume(self, env: &StrEnv, site: &'static str) {
        log(Event::Consume(env.owner.to_string(), site, self.origin));
    }

    /// The view is stored into `local` (the instruction is emitted here).
    pub fn store_local(self, env: &StrEnv, local: u32, func: &mut Function) {
        func.instruction(&Instruction::LocalSet(local));
        log(Event::LocalStore(env.owner.to_string(), local, self.origin));
    }

    /// The view is argument `idx` of a call of `callee` (left on the stack for the call).
    pub fn pass_arg(self, callee: &str, idx: u32) {
        log(Event::CallArg(callee.to_string(), idx, self.origin));
    }

    /// The view is the owner's return value (left on the stack).
    pub fn ret(self, env: &StrEnv) {
        log(Event::Return(env.owner.to_string(), self.origin));
    }
}

/// CONSTRUCTOR 3/7 — a call of `callee`'s `$body` that returns `str`. `emit_call` emits the call
/// instruction (and the post-call error check) through the ONE user-call helper.
pub fn emit_call_body(callee: &str, emit_call: impl FnOnce()) -> StrView {
    emit_call();
    let raw = if str_fault("str_forge_call") {
        // V-A4-2 forge-behind-call: a callee result not traced to the callee's returns
        Raw::Forged("forge-behind-call")
    } else {
        Raw::CallRet(callee.to_string())
    };
    StrView {
        origin: Origin::one(raw),
    }
}

/// The in-kernel `list[str]` / `tuple[str, ...]` layout (A4-O; review r1 B1): a STABLE 16-byte header
/// `[i32 len][i32 cap][i32 data][pad]` that is the list's identity — it never moves, so every holder (the
/// binding local, an alias `ys = xs`, a `for` loop's iterated temp) reads the same `len` / `data` — and a data
/// array `[i32 view; cap]` at `data` that `__l_append` alone may relocate (it rewrites `data` / `cap` in the
/// header). A tuple is the same header with a static length. Neither ever crosses a boundary (D-A4).
pub const LIST_LEN: u64 = 0;
pub const LIST_CAP: u64 = 4;
pub const LIST_DATA: u64 = 8;
/// The header size (8-aligned, like a view header).
pub const LIST_HEADER: i32 = 16;

/// An element index for [`emit_list_elem_addr`]: a local or a static constant.
#[derive(Clone, Copy)]
pub enum ListIdx {
    Local(u32),
    Const(u32),
}

/// THE element-address helper: pushes the address of element `idx` of the list in `list_local`,
/// `data + 4 * idx`, reading `data` from the header every time (never a cached data pointer: `__l_append` may
/// have relocated it). Every element read and write of a list / tuple — the helpers (`__s_join`, `__s_in_list`,
/// `__l_append`, `__l_reverse`), the display / partition builders, the loop and index loads — goes through it.
pub fn emit_list_elem_addr(func: &mut Function, list_local: u32, idx: ListIdx) {
    func.instruction(&Instruction::LocalGet(list_local));
    func.instruction(&Instruction::I32Load(mem(LIST_DATA, 2)));
    match idx {
        ListIdx::Local(k) => {
            func.instruction(&Instruction::LocalGet(k));
            func.instruction(&Instruction::I32Const(4));
            func.instruction(&Instruction::I32Mul);
            func.instruction(&Instruction::I32Add);
        }
        ListIdx::Const(0) => {}
        ListIdx::Const(k) => {
            func.instruction(&Instruction::I32Const(4 * k as i32));
            func.instruction(&Instruction::I32Add);
        }
    }
}

/// CONSTRUCTOR 4/7 — load element `idx_local` of the in-kernel `list[str]` in `list_local` (A4-O):
/// `i32.load(data + 4 * idx)` through [`emit_list_elem_addr`].
pub fn emit_load_str_elem(
    env: &StrEnv,
    list_local: u32,
    idx_local: u32,
    func: &mut Function,
) -> StrView {
    emit_list_elem_addr(func, list_local, ListIdx::Local(idx_local));
    func.instruction(&Instruction::I32Load(mem(0, 2)));
    StrView {
        origin: Origin::one(Raw::ListElem(env.owner.to_string(), list_local)),
    }
}

/// CONSTRUCTOR 5/7 — a `str` parameter of the owner's `$body`.
pub fn emit_body_param(env: &StrEnv, p: &StrParam, func: &mut Function) -> StrView {
    func.instruction(&Instruction::LocalGet(p.idx));
    StrView {
        origin: Origin::one(Raw::BodyParam(env.owner.to_string(), p.idx)),
    }
}

/// CONSTRUCTOR 6/7 — a `str` local of the owner (a hoisted literal is one).
pub fn emit_str_local_get(env: &StrEnv, l: &StrLocal, func: &mut Function) -> StrView {
    func.instruction(&Instruction::LocalGet(l.idx));
    let raw = if str_fault("str_forge_local") {
        // V-A4-2 forge-behind-local: the local read is not traced to its stores (a view made
        // outside the seal). The converse provenance test must go RED.
        Raw::Forged("forge-behind-local")
    } else {
        Raw::Local(env.owner.to_string(), l.idx)
    };
    StrView {
        origin: Origin::one(raw),
    }
}

/// CONSTRUCTOR 7/7 — narrow an `OptStrView` on the branch where the caller's own `is None` test
/// (or its own `== 0` test) excluded address 0 (R-A4-7). No instruction.
pub fn emit_narrow(v: OptStrView) -> StrView {
    StrView { origin: v.origin }
}

impl OptStrView {
    /// `None`: the address 0.
    pub fn none(func: &mut Function) -> OptStrView {
        func.instruction(&Instruction::I32Const(0));
        OptStrView {
            origin: Origin::default(),
        }
    }
    /// A finished view, typed `str | None`.
    pub fn some(v: StrView) -> OptStrView {
        OptStrView { origin: v.origin }
    }
    /// The join of two `str | None` arms.
    pub fn merge(a: OptStrView, b: OptStrView) -> OptStrView {
        OptStrView {
            origin: a.origin.union(b.origin),
        }
    }
    /// A call of `callee`'s `$body` that returns `str | None`.
    pub fn call_body(callee: &str, emit_call: impl FnOnce()) -> OptStrView {
        emit_call();
        OptStrView {
            origin: Origin::one(Raw::CallRet(callee.to_string())),
        }
    }
    /// The value is the owner's `str | None` return (left on the stack).
    pub fn ret(self, env: &StrEnv) {
        if !self.origin.0.is_empty() {
            log(Event::Return(env.owner.to_string(), self.origin));
        }
    }
    /// The value is argument `idx` of a call of `callee`.
    pub fn pass_arg(self, callee: &str, idx: u32) {
        if !self.origin.0.is_empty() {
            log(Event::CallArg(callee.to_string(), idx, self.origin));
        }
    }
    /// A consumer reads the value (provenance), e.g. the `len` TypeError cell.
    pub fn consume(self, env: &StrEnv, site: &'static str) {
        if !self.origin.0.is_empty() {
            log(Event::Consume(env.owner.to_string(), site, self.origin));
        }
    }
    /// Store into a local (the instruction is emitted here).
    pub fn store_local(self, env: &StrEnv, local: u32, func: &mut Function) {
        func.instruction(&Instruction::LocalSet(local));
        if !self.origin.0.is_empty() {
            log(Event::LocalStore(env.owner.to_string(), local, self.origin));
        }
    }
    /// Re-read a local typed `str | None`.
    pub fn local_get(env: &StrEnv, local: u32, func: &mut Function) -> OptStrView {
        func.instruction(&Instruction::LocalGet(local));
        OptStrView {
            origin: Origin::one(Raw::Local(env.owner.to_string(), local)),
        }
    }
}

impl StrList {
    /// The list's origin (its element stores); A4-O.
    pub fn origin(&self) -> &Origin {
        &self.origin
    }
}

// ------------------------------------------------------------------------------- A4-O list provenance
// An in-kernel `list[str]` / `tuple[str, ...]` (A4-O, D-A4) holds view ADDRESSES: no new view is built by
// storing or loading one (a load is constructor 4, `emit_load_str_elem`). Its provenance is keyed by the local
// that holds the list: every element store is logged against that local, and a list moved into another local
// is logged as an alias, so the converse test resolves a load through every store that can reach it.

impl StrView {
    /// The view becomes an element of the list held in `list_local` (the caller emits the store).
    pub fn list_store(self, env: &StrEnv, list_local: u32) {
        log(Event::ListStore(
            env.owner.to_string(),
            list_local,
            self.origin,
        ));
    }
}

/// The list held in local `from` is now (also) held in local `to`.
pub fn log_list_alias(env: &StrEnv, from: u32, to: u32) {
    log(Event::ListStore(
        env.owner.to_string(),
        to,
        Origin::one(Raw::ListElem(env.owner.to_string(), from)),
    ));
}

/// V-A4-22 `list-forge`: an element stored into the list in `list_local` WITHOUT a view (a forged header). Logged
/// as a forged leaf, so the converse provenance test goes RED (test builds only ever take this path).
pub fn log_forged_list_store(env: &StrEnv, list_local: u32, what: &'static str) {
    log(Event::ListStore(
        env.owner.to_string(),
        list_local,
        Origin::one(Raw::Forged(what)),
    ));
}

impl OutBuf {
    /// Write into the buffer through its handle: `w` receives the local holding the buffer address. Stores
    /// take `&self`, so none can follow `emit_str_finish` (which consumes the buffer).
    pub fn write_with(&self, func: &mut Function, w: impl FnOnce(&mut Function, u32)) {
        w(func, self.ptr_local);
    }
}

/// The emitted helper `__strFinish(ptr: i32, len: i32) -> i32` (R-A4-2): align the heap to 8,
/// allocate the 16-byte header, scan the bytes ONCE for the flag (the width class of the largest byte:
/// ASCII = 1, else CPython's kind, `FLAG_UCS1` / `FLAG_UCS2` / `FLAG_UCS4`) and the code-point count
/// (non-continuation bytes), write the four fields, return the header address.
/// The scan reads the bytes present when it runs, so every producer calls it AFTER its last store
/// (the finish-before-fill control). Test-only mutants (`str_fault`): `str_lying_flag` (flag 1
/// always), `str_lying_cplen` (cplen = len), `str_walk_flag_probe` (a non-ASCII view gets 3 ORed into
/// its flag, a value that must still walk: section 4.1 "any other value = walk"), `str_kind_ucs4_as_ucs1` /
/// `str_kind_ucs1_as_ucs4` (a non-monotone class).
pub fn str_finish_function(alloc_idx: u32) -> Function {
    // params: 0 = ptr, 1 = len; locals: 2 = header, 3 = i, 4 = cplen, 5 = flag, 6 = byte, 7 = the largest
    // non-ASCII byte (0 if none)
    let mut f = Function::new(vec![(6, wasm_encoder::ValType::I32)]);
    // align __heap_ptr (global 0) up to 8 so the header is 8-aligned (§4.1)
    f.instruction(&Instruction::GlobalGet(0));
    f.instruction(&Instruction::I32Const(7));
    f.instruction(&Instruction::I32Add);
    f.instruction(&Instruction::I32Const(-8));
    f.instruction(&Instruction::I32And);
    f.instruction(&Instruction::GlobalSet(crate::status_globals::HEAP_GLOBAL));
    f.instruction(&Instruction::I32Const(VIEW_BYTES));
    f.instruction(&Instruction::Call(alloc_idx));
    f.instruction(&Instruction::LocalSet(2));
    f.instruction(&Instruction::I32Const(FLAG_KNOWN_ASCII));
    f.instruction(&Instruction::LocalSet(5));
    // for i in 0..len: b = load8_u(ptr + i); if b >= 0x80 { flag = 0; maxb = max(maxb, b) };
    // if (b & 0xC0) != 0x80 { cplen++ }
    f.instruction(&Instruction::Block(wasm_encoder::BlockType::Empty));
    f.instruction(&Instruction::Loop(wasm_encoder::BlockType::Empty));
    f.instruction(&Instruction::LocalGet(3));
    f.instruction(&Instruction::LocalGet(1));
    f.instruction(&Instruction::I32GeU);
    f.instruction(&Instruction::BrIf(1));
    f.instruction(&Instruction::LocalGet(0));
    f.instruction(&Instruction::LocalGet(3));
    f.instruction(&Instruction::I32Add);
    f.instruction(&Instruction::I32Load8U(mem(0, 0)));
    // the max is kept only under the (rarely taken, well predicted) non-ASCII test, so ASCII text runs the
    // ASCII-flag scan unchanged (a per-byte max is a loop-carried dependency: measured +15-20 % on short text)
    f.instruction(&Instruction::LocalTee(6));
    f.instruction(&Instruction::I32Const(0x80));
    f.instruction(&Instruction::I32GeU);
    f.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
    f.instruction(&Instruction::I32Const(0));
    f.instruction(&Instruction::LocalSet(5));
    f.instruction(&Instruction::LocalGet(6));
    f.instruction(&Instruction::LocalGet(7));
    f.instruction(&Instruction::LocalGet(6));
    f.instruction(&Instruction::LocalGet(7));
    f.instruction(&Instruction::I32GtU);
    f.instruction(&Instruction::Select);
    f.instruction(&Instruction::LocalSet(7));
    f.instruction(&Instruction::End);
    f.instruction(&Instruction::LocalGet(6));
    f.instruction(&Instruction::I32Const(0xC0));
    f.instruction(&Instruction::I32And);
    f.instruction(&Instruction::I32Const(0x80));
    f.instruction(&Instruction::I32Ne);
    f.instruction(&Instruction::LocalGet(4));
    f.instruction(&Instruction::I32Add);
    f.instruction(&Instruction::LocalSet(4));
    f.instruction(&Instruction::LocalGet(3));
    f.instruction(&Instruction::I32Const(1));
    f.instruction(&Instruction::I32Add);
    f.instruction(&Instruction::LocalSet(3));
    f.instruction(&Instruction::Br(0));
    f.instruction(&Instruction::End);
    f.instruction(&Instruction::End);
    // the class of the largest byte: < 0x80 ASCII (1), < 0xC4 kind 1 (0), < 0xF0 kind 2, else kind 4
    // MUTANTS (value controls, a non-monotone class): a kind-4 string classed as kind 1 (`'中中' in '中中😀'`
    // False); a kind-1 string classed as kind 4 (`'éé' in 'éé中'` False)
    let ucs4 = if str_fault("str_kind_ucs4_as_ucs1") {
        FLAG_UCS1
    } else {
        FLAG_UCS4
    };
    let ucs1 = if str_fault("str_kind_ucs1_as_ucs4") {
        FLAG_UCS4
    } else {
        FLAG_UCS1
    };
    // ASCII (flag 1) keeps its flag; a walk view takes its class, select(a, b, c) = c ? a : b, widest first:
    // (maxb < 0xF0 ? UCS2 : UCS4), then (maxb < 0xC4 ? UCS1 : that)
    f.instruction(&Instruction::LocalGet(5));
    f.instruction(&Instruction::I32Eqz);
    f.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
    f.instruction(&Instruction::I32Const(ucs1));
    f.instruction(&Instruction::I32Const(FLAG_UCS2));
    f.instruction(&Instruction::I32Const(ucs4));
    f.instruction(&Instruction::LocalGet(7));
    f.instruction(&Instruction::I32Const(0xF0));
    f.instruction(&Instruction::I32LtU);
    f.instruction(&Instruction::Select);
    f.instruction(&Instruction::LocalGet(7));
    f.instruction(&Instruction::I32Const(0xC4));
    f.instruction(&Instruction::I32LtU);
    f.instruction(&Instruction::Select);
    f.instruction(&Instruction::LocalSet(5));
    f.instruction(&Instruction::End);
    // header[0] = ptr; header[4] = len; header[8] = flag; header[12] = cplen
    f.instruction(&Instruction::LocalGet(2));
    f.instruction(&Instruction::LocalGet(0));
    f.instruction(&Instruction::I32Store(mem(VIEW_PTR, 2)));
    f.instruction(&Instruction::LocalGet(2));
    f.instruction(&Instruction::LocalGet(1));
    f.instruction(&Instruction::I32Store(mem(VIEW_LEN, 2)));
    f.instruction(&Instruction::LocalGet(2));
    if str_fault("str_lying_flag") {
        f.instruction(&Instruction::I32Const(FLAG_KNOWN_ASCII));
    } else if str_fault("str_walk_flag_probe") {
        // flag 1 stays 1; every walk flag gets 3 ORed into its free low byte (0 -> 3, 0x200 -> 0x203, 0x400 ->
        // 0x403): nonzero, odd and positive, still "walk", the kind code (`flag >> 8`) kept
        f.instruction(&Instruction::LocalGet(5));
        f.instruction(&Instruction::LocalGet(5));
        f.instruction(&Instruction::I32Const(3));
        f.instruction(&Instruction::I32Or);
        f.instruction(&Instruction::LocalGet(5));
        f.instruction(&Instruction::I32Const(FLAG_KNOWN_ASCII));
        f.instruction(&Instruction::I32Eq);
        f.instruction(&Instruction::Select);
    } else {
        f.instruction(&Instruction::LocalGet(5));
    }
    f.instruction(&Instruction::I32Store(mem(VIEW_FLAG, 2)));
    f.instruction(&Instruction::LocalGet(2));
    if str_fault("str_lying_cplen") {
        f.instruction(&Instruction::LocalGet(1));
    } else {
        f.instruction(&Instruction::LocalGet(4));
    }
    f.instruction(&Instruction::I32Store(mem(VIEW_CPLEN, 2)));
    f.instruction(&Instruction::LocalGet(2));
    f.instruction(&Instruction::End);
    f
}

/// The consumer flag test (§4.1): pushes `1` iff the view (whose address is in `view_local`) is
/// KNOWN_ASCII, i.e. `flag == 1` EXACTLY. The loose-flag-test mutants (`str_flag_ne0`,
/// `str_flag_and1`, `str_flag_gt0`) plant `!= 0`, `& 1`, `> 0` (GREEN on a correct writer, which
/// only emits 0 and 1; RED under the walk-flag probe).
pub fn emit_flag_is_ascii(view_local: u32, func: &mut Function) {
    func.instruction(&Instruction::LocalGet(view_local));
    func.instruction(&Instruction::I32Load(mem(VIEW_FLAG, 2)));
    if str_fault("str_flag_ne0") {
        func.instruction(&Instruction::I32Const(0));
        func.instruction(&Instruction::I32Ne);
    } else if str_fault("str_flag_and1") {
        func.instruction(&Instruction::I32Const(1));
        func.instruction(&Instruction::I32And);
    } else if str_fault("str_flag_gt0") {
        func.instruction(&Instruction::I32Const(0));
        func.instruction(&Instruction::I32GtS);
    } else {
        func.instruction(&Instruction::I32Const(FLAG_KNOWN_ASCII));
        func.instruction(&Instruction::I32Eq);
    }
}

#[cfg(test)]
mod seal_scan {
    //! V-A4-2's structural half: the in-crate `syn` scan over this file. Exactly seven functions
    //! build a `StrView { .. }` struct literal, with the names of R-A4-3; `FinishSrc` has exactly
    //! three variants; no token type derives `Clone` / `Copy` / `Default`. The paired controls run
    //! the SAME scan over a planted copy of the source (a forged constructor; a derived `Clone`).
    use syn::visit::Visit;

    const SOURCE: &str = include_str!("str_view.rs");
    const CONSTRUCTORS: [&str; 7] = [
        "emit_str_finish",
        "merge",
        "emit_call_body",
        "emit_load_str_elem",
        "emit_body_param",
        "emit_str_local_get",
        "emit_narrow",
    ];
    const TOKENS: [&str; 4] = ["StrView", "OptStrView", "OutBuf", "StrList"];

    /// The functions whose bodies build a `StrView { .. }` literal.
    #[derive(Default)]
    struct Builders {
        cur: Vec<String>,
        found: Vec<String>,
    }
    impl<'ast> Visit<'ast> for Builders {
        fn visit_item_fn(&mut self, f: &'ast syn::ItemFn) {
            self.cur.push(f.sig.ident.to_string());
            syn::visit::visit_item_fn(self, f);
            self.cur.pop();
        }
        fn visit_impl_item_fn(&mut self, f: &'ast syn::ImplItemFn) {
            self.cur.push(f.sig.ident.to_string());
            syn::visit::visit_impl_item_fn(self, f);
            self.cur.pop();
        }
        fn visit_expr_struct(&mut self, e: &'ast syn::ExprStruct) {
            if e.path.is_ident("StrView") {
                self.found
                    .push(self.cur.last().cloned().unwrap_or_else(|| "<top>".into()));
            }
            syn::visit::visit_expr_struct(self, e);
        }
    }

    /// The scan's problems on `src` (empty = GREEN).
    pub(super) fn scan(src: &str) -> Vec<String> {
        let file = syn::parse_file(src).expect("str_view.rs parses");
        let mut probs = Vec::new();
        let mut b = Builders::default();
        b.visit_file(&file);
        let mut found = b.found.clone();
        found.sort();
        found.dedup();
        let mut want: Vec<String> = CONSTRUCTORS.iter().map(|s| s.to_string()).collect();
        want.sort();
        if found != want {
            probs.push(format!(
                "StrView constructors are {found:?}, the seal pins exactly {want:?}"
            ));
        }
        if b.found.len() != CONSTRUCTORS.len() {
            probs.push(format!(
                "{} StrView struct literals, the seal pins {}",
                b.found.len(),
                CONSTRUCTORS.len()
            ));
        }
        for item in &file.items {
            match item {
                syn::Item::Enum(e) if e.ident == "FinishSrc" && e.variants.len() != 3 => probs
                    .push(format!(
                        "FinishSrc has {} variants, not 3",
                        e.variants.len()
                    )),
                syn::Item::Struct(s) if TOKENS.contains(&s.ident.to_string().as_str()) => {
                    for a in &s.attrs {
                        if let syn::Meta::List(l) = &a.meta {
                            if !l.path.is_ident("derive") {
                                continue;
                            }
                            let txt = l.tokens.to_string();
                            for bad in ["Clone", "Copy", "Default"] {
                                if txt.split(|c: char| !c.is_alphanumeric()).any(|w| w == bad) {
                                    probs.push(format!("{} derives {bad}", s.ident));
                                }
                            }
                        }
                    }
                    if !matches!(s.fields, syn::Fields::Named(ref n) if n.named.iter().all(|f| matches!(f.vis, syn::Visibility::Inherited)))
                    {
                        probs.push(format!("{} has a non-private field", s.ident));
                    }
                }
                _ => {}
            }
        }
        probs
    }

    #[test]
    fn the_seal_holds_seven_constructors() {
        let p = scan(SOURCE);
        assert!(p.is_empty(), "the str-view seal is broken: {p:?}");
    }

    /// PAIRED CONTROL (forge plant): a seventh+1 constructor `from_ptr` is caught.
    #[test]
    fn control_forged_constructor_is_red() {
        let anchor = "\nimpl StrList {";
        assert_eq!(SOURCE.matches(anchor).count(), 1, "anchor drifted");
        let planted = SOURCE.replacen(
            anchor,
            "\npub fn from_ptr() -> StrView { StrView { origin: Origin::default() } }\nimpl StrList {",
            1,
        );
        let p = scan(&planted);
        assert!(
            p.iter().any(|x| x.contains("from_ptr")),
            "the forged constructor was not caught: {p:?}"
        );
    }

    /// PAIRED CONTROL (derive-Clone on `OutBuf`): the scan names it.
    #[test]
    fn control_derive_clone_is_red() {
        let anchor = "#[derive(Debug)]\npub struct OutBuf {";
        assert_eq!(SOURCE.matches(anchor).count(), 1, "anchor drifted");
        let planted = SOURCE.replacen(anchor, "#[derive(Debug, Clone)]\npub struct OutBuf {", 1);
        let p = scan(&planted);
        assert!(
            p.iter().any(|x| x == "OutBuf derives Clone"),
            "derive(Clone) was not caught: {p:?}"
        );
    }

    /// PAIRED CONTROL: a fourth `FinishSrc` variant is caught.
    #[test]
    fn control_fourth_finish_src_is_red() {
        let anchor = "    DataBytes { ptr: u32, len: u32 },\n}";
        assert_eq!(SOURCE.matches(anchor).count(), 1, "anchor drifted");
        let planted = SOURCE.replacen(
            anchor,
            "    DataBytes { ptr: u32, len: u32 },\n    Raw(u32),\n}",
            1,
        );
        let p = scan(&planted);
        assert!(p.iter().any(|x| x.contains("FinishSrc has 4")), "{p:?}");
    }
}
