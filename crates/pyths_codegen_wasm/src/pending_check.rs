//! The pending-error check, verified on the EMITTED module.
//!
//! Property: in a module with the error channel (`__err_code`), every call of a user function (a direct `call`
//! of a module function, an export wrapper, a lambda, or a `call_indirect` through the closure table, which holds
//! only lambdas) is followed at once by `global.get $__err_code; if`, the check that stops the caller when the
//! callee left an exception pending (CPython: `Python/bytecodes.c` `CALL`, `ERROR_IF(res == NULL)`).
//!
//! The check reads the finished bytes at the end of `WasmEmitter::emit_module`, the one place every emitted module
//! passes, so it holds whichever Rust file wrote the call and however its index was computed. A caller that
//! reads the pending code by another, reviewed protocol is named in [`UNCHECKED_CALLERS`] with its reason; a new
//! caller kind fails until a reviewer adds it there.

use std::collections::{HashMap, HashSet};

/// The caller roles allowed to call a user function without the immediate check: (role, reason).
pub const UNCHECKED_CALLERS: &[(&str, &str)] = &[(
    "batch_entry",
    "the engine batch entry stores the row's result, then reads `__ovf` and `__err_code` in its row-status block \
     (overflow first) and returns the row's status code to the host; it never computes on the sentinel",
)];

/// What the emitter knows about the module it just finished.
pub struct PendingSpec {
    /// the index of the `__err_code` global
    pub err_global: u32,
    /// every user function index: module functions, export wrappers, lambdas
    pub user_funcs: HashSet<u32>,
    /// function index -> caller role, for the callers that take a role from [`UNCHECKED_CALLERS`]
    pub roles: HashMap<u32, &'static str>,
}

/// Check `wasm` against `spec`, exempting only the roles in `allowed`. Returns every unchecked call site as
/// `(caller function index, operator offset, callee)`.
pub fn check_module(
    wasm: &[u8],
    spec: &PendingSpec,
    allowed: &[(&str, &str)],
) -> Result<(), Vec<String>> {
    use wasmparser::{Operator, Parser, Payload, TypeRef};
    let mut bad = Vec::new();
    let mut n_imported: u32 = 0;
    let mut next_body: u32 = 0;
    for payload in Parser::new(0).parse_all(wasm) {
        let payload = match payload {
            Ok(p) => p,
            Err(e) => return Err(vec![format!("the module does not parse: {e}")]),
        };
        match payload {
            Payload::ImportSection(r) => {
                for imp in r.into_iter().flatten() {
                    if matches!(imp.ty, TypeRef::Func(_)) {
                        n_imported += 1;
                    }
                }
            }
            Payload::CodeSectionEntry(body) => {
                let caller = n_imported + next_body;
                next_body += 1;
                let exempt = spec
                    .roles
                    .get(&caller)
                    .is_some_and(|role| allowed.iter().any(|(r, _)| r == role));
                if exempt {
                    continue;
                }
                let ops: Vec<(usize, Operator)> = match body
                    .get_operators_reader()
                    .and_then(|r| r.into_iter_with_offsets().collect::<Result<Vec<_>, _>>())
                {
                    Ok(v) => v.into_iter().map(|(o, p)| (p, o)).collect(),
                    Err(e) => return Err(vec![format!("function {caller} does not parse: {e}")]),
                };
                for (i, (off, op)) in ops.iter().enumerate() {
                    let callee = match op {
                        Operator::Call { function_index }
                            if spec.user_funcs.contains(function_index) =>
                        {
                            format!("call {function_index}")
                        }
                        Operator::CallIndirect { .. } => "call_indirect".to_string(),
                        _ => continue,
                    };
                    let checked = matches!(
                        ops.get(i + 1),
                        Some((_, Operator::GlobalGet { global_index })) if *global_index == spec.err_global
                    ) && matches!(ops.get(i + 2), Some((_, Operator::If { .. })));
                    if !checked {
                        bad.push(format!(
                            "function {caller} at offset {off}: `{callee}` is not followed by the \
                             `__err_code` check"
                        ));
                    }
                }
            }
            _ => {}
        }
    }
    if bad.is_empty() {
        Ok(())
    } else {
        Err(bad)
    }
}
