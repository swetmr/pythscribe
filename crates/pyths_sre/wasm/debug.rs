//! `pyths_sre_debug_wasm`: the second, lazily loaded module of the JS path (spec 25-09-26-lib-regex, requirements 5,
//! remedy (a)): `sre_dump` and `sre_dis`, the only exports `re.DEBUG` needs, so a program that never sets the flag loads
//! neither. The same crate and the same ONE ABI as `abi.rs`; it is the unit `sre_debug` of `scripts/crm/recipe.json`.
//! Nothing is shared at run time: its own instance, its own memory, its own stack (requirements 4.7.7 L7).
#![no_std]
#![deny(warnings)]

use pyths_sre::abi;
use pyths_sre::alloc::{sre_arena_begin, HostAlloc};

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    core::arch::wasm32::unreachable()
}

#[inline(always)]
fn enter(op: u32, in_ptr: u32) -> u32 {
    // SAFETY: as `abi.rs`: the host wrote an 8-aligned `InRec` at `in_ptr`.
    unsafe {
        sre_arena_begin(abi::arena_start(in_ptr));
        abi::call_debug(op, core::ptr::null_mut(), in_ptr, &HostAlloc)
    }
}

#[no_mangle]
pub extern "C" fn sre_dump(in_ptr: u32) -> u32 {
    enter(abi::OP_DUMP, in_ptr)
}

#[no_mangle]
pub extern "C" fn sre_dis(in_ptr: u32) -> u32 {
    enter(abi::OP_DIS, in_ptr)
}
