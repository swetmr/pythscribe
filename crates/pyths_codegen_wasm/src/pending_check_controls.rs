//! Paired controls of the pending-error check on the EMITTED module (`pending_check`).
//!
//! * SPOT: real modules of every user-call shape (direct, transitive, in a try, a closure `call_indirect`, `map`,
//!   an export wrapper of a str function, an engine batch entry) pass the sink check inside `emit_module`, and
//!   `check_module` agrees on their bytes.
//! * (c) planted off-list writes, with the sink check ON: a direct `call` emitted without the check
//!   (`UNCHECKED_DIRECT_CALL`), a `call_indirect` without it (`UNCHECKED_INDIRECT_CALL`), and a module assembled
//!   outside the emitter whose raw `call` has no check (the shape of a call written from a file the source lint
//!   never read): each is RED.
//! * (b) the committed list: an engine module with a raising kernel passes with `UNCHECKED_CALLERS` and is RED once
//!   its one entry (`batch_entry`) is dropped.

use std::collections::{HashMap, HashSet};

use crate::codegen_wasm;
use crate::emit::{
    WasmEmitter, PENDING_ALLOWED_OVERRIDE, UNCHECKED_DIRECT_CALL, UNCHECKED_INDIRECT_CALL,
};
use crate::pending_check::{check_module, PendingSpec, UNCHECKED_CALLERS};

const ICE: &str = "is not followed by the pending-error check";

fn with_flag<T>(
    flag: &'static std::thread::LocalKey<std::cell::Cell<bool>>,
    f: impl FnOnce() -> T,
) -> T {
    flag.with(|c| c.set(true));
    let out = std::panic::catch_unwind(std::panic::AssertUnwindSafe(f));
    flag.with(|c| c.set(false));
    out.unwrap_or_else(|e| std::panic::resume_unwind(e))
}

/// Run `f`, returning the panic message if it panicked.
fn panic_message(f: impl FnOnce()) -> Option<String> {
    let r = std::panic::catch_unwind(std::panic::AssertUnwindSafe(f));
    r.err().map(|e| {
        e.downcast_ref::<String>()
            .cloned()
            .or_else(|| e.downcast_ref::<&str>().map(|s| s.to_string()))
            .unwrap_or_default()
    })
}

const G: &str = "def g(xs: list[int], i: int) -> int:\n    if i > 100:\n        raise ValueError\n    return xs[i]\n\n";
const H: &str = "def h(j: int) -> int:\n    a = [1, 2, 3]\n    if j > 100:\n        raise ValueError\n    return a[j]\n\n";

fn direct_programs() -> Vec<(&'static str, String)> {
    vec![
        ("direct", format!("{G}def f(xs: list[int], out: list[int]) -> int:\n    v = g(xs, 10)\n    out[0] = 99\n    return v\n")),
        ("transitive", format!("{G}def h2(xs: list[int], i: int) -> int:\n    v = g(xs, i)\n    return v + 1\n\ndef f(xs: list[int], out: list[int]) -> int:\n    v = h2(xs, 10)\n    out[0] = v\n    return v\n")),
        ("in-try (forced)", "def g(n: int) -> int:\n    a = [1, 2, 3]\n    return a[n]\n\ndef f(n: int) -> int:\n    out = [7, 7, 7]\n    try:\n        out[0] = g(n)\n    except IndexError:\n        return out[0]\n    return -1\n".to_string()),
        // a str-signature function: its export WRAPPER calls the `$body` (a user index) and must carry the check
        ("str-wrapper", "@wasm\ndef f(word: str, ix: int) -> str:\n    return word[ix]\n".to_string()),
    ]
}

fn closure_programs() -> Vec<(&'static str, String)> {
    vec![
        ("closure", format!("{G}{H}def f(xs: list[int], out: list[int], i: int) -> int:\n    k = lambda j: h(j) + 1\n    v = k(i)\n    out[0] = v\n    return v\n")),
        ("map", format!("{G}{H}def f(xs: list[int], out: list[int], i: int) -> int:\n    ys = map(lambda j: h(j), [0, i, 1])\n    out[0] = len(ys)\n    return 0\n")),
    ]
}

/// The shipped driver; a program the #445-interim guard still refuses (`(forced)`) is emitted with `f` forced
/// eligible, through the same `emit_module` (and so the same sink).
fn shipped(src: &str) -> (Vec<u8>, Vec<String>) {
    if src.contains("try:") {
        return (force_emit(src), vec!["f".to_string()]);
    }
    let out = codegen_wasm(&pyths_parser::parse(src).unwrap());
    (out.wasm, out.compiled_functions)
}

fn force_emit(src: &str) -> Vec<u8> {
    let module = pyths_parser::parse(src).expect("parse");
    let analysis = crate::err_propagation_controls::forced_analysis(&module, "f");
    WasmEmitter::new().emit_module(&module, &analysis)
}

fn engine_compile(src: &str, spec: &str) -> Result<Vec<u8>, String> {
    let module = pyths_parser::parse(src).expect("parse");
    let helpers = pyths_parser::parse(&crate::engine::helper_source()).expect("helpers parse");
    let spec = crate::engine::EngineSpec::parse(spec).expect("spec");
    crate::codegen_engine(&module, &helpers, &spec)
        .map(|o| o.wasm)
        .map_err(|e| e.message)
}

/// An engine kernel that can raise: its module has the error channel, so the batch entry's call is a user call.
const ENGINE_SRC: &str =
    "def h(x: int) -> int:\n    if x < 0:\n        raise ValueError\n    return x * 2\n";

#[test]
fn spot_670_every_user_call_shape_passes_the_sink() {
    for (id, src) in direct_programs() {
        let (wasm, compiled) = shipped(&src);
        assert!(
            compiled.iter().any(|n| n == "f"),
            "{id}: `f` admitted:\n{src}"
        );
        assert!(!wasm.is_empty(), "{id}");
    }
    for (id, src) in closure_programs() {
        let wasm = force_emit(&src);
        assert!(!wasm.is_empty(), "{id}");
    }
    // the engine batch entry, exempt by its committed role
    engine_compile(ENGINE_SRC, "h:int").expect("the raising engine kernel compiles");
}

#[test]
fn nc_670_planted_unchecked_direct_call_is_red() {
    for (id, src) in direct_programs() {
        let msg = panic_message(|| {
            with_flag(&UNCHECKED_DIRECT_CALL, || {
                let _ = shipped(&src);
            })
        });
        let msg = msg.unwrap_or_else(|| panic!("{id}: the planted unchecked `call` must be RED"));
        assert!(msg.contains(ICE) && msg.contains("`call "), "{id}: {msg}");
    }
}

#[test]
fn nc_670_planted_unchecked_call_indirect_is_red() {
    for (id, src) in closure_programs() {
        let msg = panic_message(|| {
            with_flag(&UNCHECKED_INDIRECT_CALL, || {
                let _ = force_emit(&src);
            })
        });
        let msg = msg
            .unwrap_or_else(|| panic!("{id}: the planted unchecked `call_indirect` must be RED"));
        assert!(
            msg.contains(ICE) && msg.contains("call_indirect"),
            "{id}: {msg}"
        );
    }
}

#[test]
fn nc_670_drop_list_entry_is_red() {
    let msg = panic_message(|| {
        PENDING_ALLOWED_OVERRIDE.with(|o| *o.borrow_mut() = Some(Vec::new()));
        let r = std::panic::catch_unwind(|| engine_compile(ENGINE_SRC, "h:int"));
        PENDING_ALLOWED_OVERRIDE.with(|o| *o.borrow_mut() = None);
        let _ = r.unwrap_or_else(|e| std::panic::resume_unwind(e));
    });
    let msg = msg.expect("dropping `batch_entry` from the list must turn the engine module RED");
    assert!(msg.contains(ICE), "{msg}");
    // every listed role carries a reason
    assert!(UNCHECKED_CALLERS
        .iter()
        .all(|(r, why)| !r.is_empty() && why.len() > 20));
}

/// A module assembled outside the emitter, byte by byte (the shape of a raw `call` written by any file): func 0
/// is a user function, func 1 calls it; with and without the check; with an exempt role listed and dropped.
/// (Hand-assembled, not built with the encoder crate: `tools/prod_exec/regions.py` lists the files that may name
/// the encoder, and a control file is not a lowering file.)
fn tiny(checked: bool) -> Vec<u8> {
    let mut m = vec![0x00, 0x61, 0x73, 0x6d, 0x01, 0x00, 0x00, 0x00];
    m.extend([0x01, 0x04, 0x01, 0x60, 0x00, 0x00]); // type: () -> ()
    m.extend([0x03, 0x03, 0x02, 0x00, 0x00]); // two functions of type 0
    m.extend([0x06, 0x06, 0x01, 0x7f, 0x01, 0x41, 0x00, 0x0b]); // global 0: mut i32 = 0
    let f0 = [0x00, 0x0b]; // no locals; end
    let mut f1 = vec![0x00, 0x10, 0x00]; // no locals; call 0
    if checked {
        f1.extend([0x23, 0x00, 0x04, 0x40, 0x0f, 0x0b]); // global.get 0; if; return; end
    }
    f1.push(0x0b); // end
    let mut code = vec![0x02, f0.len() as u8];
    code.extend(f0);
    code.push(f1.len() as u8);
    code.extend(f1);
    m.push(0x0a);
    m.push(code.len() as u8);
    m.extend(code);
    m
}

#[test]
fn nc_670_check_module_judges_raw_bytes() {
    let spec = |roles: HashMap<u32, &'static str>| PendingSpec {
        err_global: 0,
        user_funcs: HashSet::from([0]),
        roles,
    };
    assert_eq!(
        check_module(&tiny(true), &spec(HashMap::new()), UNCHECKED_CALLERS),
        Ok(())
    );
    let bad = check_module(&tiny(false), &spec(HashMap::new()), UNCHECKED_CALLERS).unwrap_err();
    assert!(bad.len() == 1 && bad[0].contains("function 1"), "{bad:?}");
    // a check reading another global is not the check
    let other = PendingSpec {
        err_global: 7,
        user_funcs: HashSet::from([0]),
        roles: HashMap::new(),
    };
    assert!(check_module(&tiny(true), &other, UNCHECKED_CALLERS).is_err());
    // a caller with a listed role is exempt; with the role dropped from the list it is RED
    let roled = spec(HashMap::from([(1, "batch_entry")]));
    assert_eq!(
        check_module(&tiny(false), &roled, UNCHECKED_CALLERS),
        Ok(())
    );
    assert!(check_module(&tiny(false), &roled, &[]).is_err());
    // a call of a NON-user index (an import or a runtime helper) needs no check
    let helper_only = PendingSpec {
        err_global: 0,
        user_funcs: HashSet::new(),
        roles: HashMap::new(),
    };
    assert_eq!(
        check_module(&tiny(false), &helper_only, UNCHECKED_CALLERS),
        Ok(())
    );
}
