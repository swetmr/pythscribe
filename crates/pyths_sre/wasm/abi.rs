//! `pyths_sre_wasm`: the wasm32 export surface of `pyths_sre` (spec 25-09-26-lib-regex, requirements 4.3, plan R2b/R2c).
//!
//! The ROOT of the `sre` unit of the #534 blob: `scripts/crm/build_crm_blob.py` compiles `pyths_sre` (an rlib, default
//! features, so the `extern "C"` imports of `imports.txt`) and this file (a `staticlib`, fat LTO) with the pinned rustc
//! and the recipe's `rustflags`, then links the archive with the SAME wasm-ld command as every unit. Every export is
//! `op(in_ptr) -> out_ptr`: one `i32` in, one `i32` out, no multi-value, no state. The ONE ABI is `pyths_sre::abi`.
//!
//! This root is the JS module's surface (requirements 5, remedies (a) and (b)): no `u8` monomorphisation (the host widens
//! a Latin-1 subject once per string, and a width-1 record is refused) and no `dump` / `dis` (`debug.rs`, the second
//! module).
#![no_std]
#![deny(warnings)]

use pyths_sre::abi;
use pyths_sre::alloc::{sre_arena_begin, HostAlloc};

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    // every panic path in the unit (a bounds check no pattern or subject reaches) is a trap: loud, never a value
    core::arch::wasm32::unreachable()
}

/// The engine's first action in every call: the arena's bump pointer goes just after the `InRec` (requirements 4.3).
#[inline(always)]
fn enter(op: u32, in_ptr: u32) -> u32 {
    // SAFETY: the ONE call function wrote an 8-aligned `InRec` at `in_ptr` (requirements 4.3 O-3).
    unsafe {
        sre_arena_begin(abi::arena_start(in_ptr));
        abi::call::<false>(op, core::ptr::null_mut(), in_ptr, &HostAlloc)
    }
}

macro_rules! exports {
    ($($name:ident = $op:ident),* $(,)?) => {$(
        #[no_mangle]
        pub extern "C" fn $name(in_ptr: u32) -> u32 {
            enter(abi::$op, in_ptr)
        }
    )*};
}

exports!(
    sre_compile = OP_COMPILE,
    sre_template = OP_TEMPLATE,
    sre_match = OP_MATCH,
    sre_fullmatch = OP_FULLMATCH,
    sre_search = OP_SEARCH,
    sre_step = OP_STEP,
    sre_findall = OP_FINDALL,
    sre_split = OP_SPLIT,
    sre_sub = OP_SUB,
    sre_escape = OP_ESCAPE,
);
