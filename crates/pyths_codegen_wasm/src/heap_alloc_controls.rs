//! #625 controls of THE heap allocator (`emit::alloc_function`, exported as `__alloc`) and of the
//! run-time size guard (`emit::emit_sized_bytes`), executed in wasmi.
//!
//! The rows are GENERATED: every start pointer of [`STARTS`] crossed with every request size of
//! [`sizes_for`] (fixed sizes plus the sizes that put the end exactly at, one below and one above
//! `HEAP_LIMIT` and `2**32`), under two memory caps (a small store limit, so `memory.grow` is refused,
//! and none). Each row is judged against the allocator CONTRACT, computed independently of the emitted
//! code ([`model`]): a request either returns the old pointer with the pointer advanced to the exact
//! end and the memory large enough to hold it, or it fails with the cause-4 status
//! (`__ovf == OVF_HEAP_EXHAUSTED` and a trap) with the pointer unchanged. Never a third outcome.
//!
//! The size guard rows cross the `(elem, extra)` pair of every guarded call site with the counts at
//! and around each pair's bound.
//!
//! Paired negative controls: the review mutants `alloc_wrap` (the pre-#625 allocator),
//! `alloc_grow_ignored` and `alloc_size_unguarded` each turn rows RED here. `alloc_no_limit` differs
//! only when the memory can really reach 4 GiB, which wasmi would commit eagerly; its rows run in the
//! node harness `tests/differential/heap_exhaustion/alloc_boundary.mjs` (V8 commits lazily).
use crate::abi::{HEAP_LIMIT, OVF_HEAP_EXHAUSTED};
use std::cell::Cell;

const PAGE: u64 = 65536;
/// The store cap of the "refused grow" arm: 16 pages.
const SMALL_CAP: u64 = 16 * PAGE;
/// The initial pointer of a fresh module in these rows (any 8-aligned value inside page 0).
const BASE: u64 = 1024;

/// The start pointers (set through the exported global before the call).
const STARTS: [u64; 8] = [
    BASE,
    SMALL_CAP - 8,
    (1 << 31) - 8,
    1 << 31,
    (1 << 32) - PAGE,
    (1 << 32) - 24,
    (1 << 32) - 16,
    HEAP_LIMIT,
];

/// The request sizes for start `s`: fixed sizes, the u32 extremes, and the sizes whose end lands one
/// below / at / one above `HEAP_LIMIT`, at `2**32`, and one page past the current cap.
fn sizes_for(s: u64) -> Vec<u64> {
    let mut v: Vec<u64> = vec![
        0,
        1,
        7,
        8,
        16,
        PAGE,
        (1 << 31) - 1,
        1 << 31,
        (1 << 32) - 16,
        (1 << 32) - 8,
        (1 << 32) - 1,
    ];
    for end in [
        HEAP_LIMIT - 1,
        HEAP_LIMIT,
        HEAP_LIMIT + 1,
        1 << 32,
        (1 << 32) + 8,
        SMALL_CAP,
        SMALL_CAP + 1,
    ] {
        if end >= s && end - s < (1 << 32) {
            v.push(end - s);
        }
    }
    v.sort_unstable();
    v.dedup();
    v
}

#[derive(Debug, PartialEq, Eq, Clone, Copy)]
enum Outcome {
    /// (returned pointer, pointer after the call)
    Ok(u64, u64),
    /// the cause-4 failure, pointer unchanged
    Exhausted(u64),
    /// anything else: a trap without the cause, or a cause without a trap
    Other(&'static str),
}

/// The allocator contract, independent of the emitted code. `mem` = the memory size before the call,
/// `cap` = the most bytes the store lets the memory grow to.
fn model(s: u64, z: u64, mem: u64, cap: u64) -> Outcome {
    let end = s + z;
    if end > HEAP_LIMIT {
        return Outcome::Exhausted(s);
    }
    if end > mem {
        let pages = (end - mem).div_ceil(PAGE);
        if mem + pages * PAGE > cap {
            return Outcome::Exhausted(s);
        }
    }
    Outcome::Ok(s, end)
}

/// The control module (`emit::heap_control_module`): the shipped allocator at function 0 (`__alloc`), plus
/// one `sized_<i>(count) -> i32` per guard pair (the guard, the product, then `__alloc`).
fn module(pairs: &[(u32, u32)]) -> Vec<u8> {
    crate::emit::heap_control_module(pairs)
}

struct Inst {
    store: wasmi::Store<wasmi::StoreLimits>,
    inst: wasmi::Instance,
}

impl Inst {
    fn new(wasm: &[u8], cap: u64) -> Inst {
        let engine = wasmi::Engine::default();
        let module = wasmi::Module::new(&engine, wasm).expect("module");
        let limits = wasmi::StoreLimitsBuilder::new()
            .memory_size(cap as usize)
            .build();
        let mut store = wasmi::Store::new(&engine, limits);
        store.limiter(|l| l);
        let inst = wasmi::Linker::<wasmi::StoreLimits>::new(&engine)
            .instantiate(&mut store, &module)
            .expect("instantiate")
            .start(&mut store)
            .expect("start");
        Inst { store, inst }
    }
    fn global(&self, name: &str) -> wasmi::Global {
        self.inst.get_global(&self.store, name).expect(name)
    }
    fn heap(&self) -> u64 {
        u64::from(self.global("__heap_ptr").get(&self.store).i32().unwrap() as u32)
    }
    fn set_heap(&mut self, v: u64) {
        let g = self.global("__heap_ptr");
        g.set(&mut self.store, wasmi::Val::I32(v as u32 as i32))
            .unwrap();
    }
    fn ovf(&self) -> i32 {
        self.global("__ovf").get(&self.store).i32().unwrap()
    }
    fn mem(&self) -> u64 {
        let m = self.inst.get_memory(&self.store, "memory").unwrap();
        m.size(&self.store) * PAGE
    }
    /// Call `name(arg)`; classify the outcome the way every host does (trap + cause 4 = exhausted).
    fn call(&mut self, name: &str, arg: u64) -> Outcome {
        let f = self
            .inst
            .get_typed_func::<i32, i32>(&self.store, name)
            .expect(name);
        let before = self.heap();
        let r = f.call(&mut self.store, arg as u32 as i32);
        let ovf = self.ovf();
        match r {
            Ok(p) if ovf == 0 => {
                let after = self.heap();
                // the contract's "the memory holds the allocation" half, observed
                if after > self.mem() {
                    return Outcome::Other("returned a pointer whose end is past the memory");
                }
                Outcome::Ok(u64::from(p as u32), after)
            }
            Ok(_) => Outcome::Other("returned with the overflow flag set"),
            Err(_) if ovf == OVF_HEAP_EXHAUSTED && self.heap() == before => {
                Outcome::Exhausted(before)
            }
            Err(_) if ovf == OVF_HEAP_EXHAUSTED => Outcome::Other("failed but moved the pointer"),
            Err(_) => Outcome::Other("trapped without the heap-exhausted cause"),
        }
    }
}

/// Every generated allocator row: `(cap, start, size, expected, got)`.
fn alloc_rows() -> Vec<(Option<u64>, u64, u64, Outcome, Outcome)> {
    let wasm = module(&[]);
    let mut out = Vec::new();
    for cap in [Some(SMALL_CAP), None] {
        // the uncapped arm is a 2 GiB store cap: wasmi commits the memory it grows, so a row the contract
        // says SUCCEEDS by growing past 1 GiB is judged on the capped arm only
        let host_cap = cap.unwrap_or(1 << 31);
        for s in STARTS {
            for z in sizes_for(s) {
                let mut i = Inst::new(&wasm, host_cap);
                i.set_heap(s);
                let want = model(s, z, i.mem(), host_cap);
                if matches!(want, Outcome::Ok(_, end) if end > (1 << 30)) {
                    continue;
                }
                let got = i.call("__alloc", z);
                out.push((cap, s, z, want, got));
            }
        }
    }
    out
}

/// The guarded call sites' `(elem, extra)` pairs (emit.rs map / filter / sorted, str_ucd split /
/// splitlines, engine.rs result buffers).
const GUARD_PAIRS: [(u32, u32); 6] = [(8, 8), (4, 8), (8, 0), (12, 0), (4, 4), (1, 7)];

/// Every generated size-guard row: `(pair, count, expected_ok)`. The count axis is each pair's bound,
/// one either side, and the u32 extremes.
fn guard_rows() -> Vec<((u32, u32), u64, bool, Outcome)> {
    let wasm = module(&GUARD_PAIRS);
    let mut out = Vec::new();
    for (k, &(elem, extra)) in GUARD_PAIRS.iter().enumerate() {
        let bound = (HEAP_LIMIT - u64::from(extra)) / u64::from(elem);
        let mut counts = vec![0u64, 1, 1000, bound - 1, bound, bound + 1, (1u64 << 32) - 1];
        // the count whose i32 product wraps to a small size (the silent arm of an unguarded site)
        let wrap = ((1u64 << 32) / u64::from(elem)) + 1;
        if wrap < (1 << 32) {
            counts.push(wrap);
        }
        counts.sort_unstable();
        counts.dedup();
        for n in counts.into_iter().filter(|n| *n < (1 << 32)) {
            let bytes = n * u64::from(elem) + u64::from(extra);
            // a capped store: a guarded request either fails at the guard (> HEAP_LIMIT) or at the
            // grow (> the cap); it may succeed only when it really fits
            let mut i = Inst::new(&wasm, SMALL_CAP);
            let got = i.call(&format!("sized_{k}"), n);
            let fits = BASE + bytes <= SMALL_CAP;
            out.push(((elem, extra), n, fits, got));
        }
    }
    out
}

fn alloc_failures() -> Vec<String> {
    alloc_rows()
        .into_iter()
        .filter(|(_, _, _, w, g)| w != g)
        .map(|(c, s, z, w, g)| format!("cap {c:?} start {s:#x} size {z:#x}: want {w:?}, got {g:?}"))
        .collect()
}

fn guard_failures() -> Vec<String> {
    guard_rows()
        .into_iter()
        .filter(|((elem, extra), n, fits, g)| match g {
            // a success must have requested EXACTLY `count * elem + extra` bytes (the pointer moved by that much)
            Outcome::Ok(p, after) => {
                !fits || *p != BASE || *after != BASE + n * u64::from(*elem) + u64::from(*extra)
            }
            Outcome::Exhausted(_) => *fits,
            Outcome::Other(_) => true,
        })
        .map(|(p, n, fits, g)| format!("pair {p:?} count {n:#x}: fits={fits}, got {g:?}"))
        .collect()
}

fn with_mutant<T>(cell: &'static std::thread::LocalKey<Cell<bool>>, f: impl FnOnce() -> T) -> T {
    cell.with(|c| c.set(true));
    let out = std::panic::catch_unwind(std::panic::AssertUnwindSafe(f));
    cell.with(|c| c.set(false));
    out.unwrap_or_else(|e| std::panic::resume_unwind(e))
}

#[test]
fn test_heap_alloc_contract_generated_rows() {
    let rows = alloc_rows();
    eprintln!("[625] allocator rows: {}", rows.len());
    assert!(
        rows.len() >= 150,
        "the generated space shrank: {} rows",
        rows.len()
    );
    assert!(
        rows.iter().any(|r| matches!(r.3, Outcome::Ok(..)))
            && rows.iter().any(|r| matches!(r.3, Outcome::Exhausted(_))),
        "both outcome kinds are sampled"
    );
    let bad = alloc_failures();
    assert!(
        bad.is_empty(),
        "{} rows break the allocator contract: {bad:#?}",
        bad.len()
    );
}

#[test]
fn test_heap_size_guard_generated_rows() {
    let rows = guard_rows();
    assert!(
        rows.len() >= 40,
        "the generated space shrank: {} rows",
        rows.len()
    );
    eprintln!("[625] size-guard rows: {}", rows.len());
    let bad = guard_failures();
    assert!(bad.is_empty(), "{bad:#?}");
}

/// PAIRED CONTROL: the pre-#625 allocator (i32 sum, grow result dropped) breaks the contract.
#[test]
fn test_heap_alloc_control_wrap_is_red() {
    let bad = with_mutant(&crate::emit::ALLOC_WRAP, alloc_failures);
    eprintln!("[625] alloc_wrap kills {} rows", bad.len());
    assert!(
        bad.len() >= 10,
        "the wrapping allocator must break many rows: {bad:#?}"
    );
}

/// The control is the pre-#625 allocator byte for byte: it bumps THE heap global (`global.set HEAP_GLOBAL`, once)
/// and no other (round-4 mutants `rs-allocw-*`: a control that writes another global is still red, so only its
/// bytes can tell).
#[test]
fn test_heap_alloc_control_wrap_writes_the_heap_global() {
    let bytes = with_mutant(&crate::emit::ALLOC_WRAP, || {
        crate::emit::alloc_function(1)
            .encoder()
            .clone()
            .into_raw_body()
    });
    let sets: Vec<u8> = bytes
        .windows(2)
        .filter(|w| w[0] == 0x24) // global.set <idx> (each index here is < 128: one LEB byte)
        .map(|w| w[1])
        .collect();
    assert_eq!(
        sets,
        [crate::status_globals::HEAP_GLOBAL as u8],
        "{bytes:02x?}"
    );
}

/// PAIRED CONTROL: a refused `memory.grow` trusted again.
#[test]
fn test_heap_alloc_control_grow_ignored_is_red() {
    let bad = with_mutant(&crate::emit::ALLOC_GROW_IGNORED, alloc_failures);
    eprintln!("[625] alloc_grow_ignored kills {} rows", bad.len());
    assert!(!bad.is_empty(), "a trusted refused grow must break rows");
}

/// PAIRED CONTROL: the call sites' size products unguarded.
#[test]
fn test_heap_size_guard_control_unguarded_is_red() {
    let bad = with_mutant(&crate::emit::ALLOC_SIZE_UNGUARDED, guard_failures);
    eprintln!("[625] alloc_size_unguarded kills {} rows", bad.len());
    assert!(
        bad.len() >= GUARD_PAIRS.len(),
        "every pair's wrapping count must go RED unguarded: {bad:#?}"
    );
}
