pub mod generated_raises;
pub mod wasm_analysis;

// #565: the generated-raise table (one entry per compiler-generated raise site kind)
pub use generated_raises::GenRaise;

pub use wasm_analysis::list_params::{
    analyse_list_params, element_shape, resolved_params, ElementShape, EscapeClass, EscapeReason,
    ListParamAnalysis, MutatesFaults, MutatesRow, READ_ONLY_BUILTINS, UNANALYSED_KINDS,
};
pub use wasm_analysis::own_exc::{is_own_exc_refusal, OWN_EXC_KEY};
pub use wasm_analysis::{
    analyze_module, analyze_module_with_faults, array_param_names, check_implicit_none_exit,
    class_registry_with_faults, exc_closed_rows, exception_code, exception_name_from_expr,
    is_array_kernel, is_numeric_kernel_param, is_scalar_wasm_return, is_wasm_eligible,
    max_subscript_depth, max_subscript_depth_in_stmts, resolve_param_type, shadowed_array_reason,
    wasm_builtin_arity, wasm_math_arity, AdmissionFaults, ExceptionClass, WasmAnalysis,
    WasmFuncInfo, WASM_MAX_SUBSCRIPT_NESTING,
};
// A.4 A4-R: the explicit-request predicates (the marshalling table's explicit section reads them)
pub use wasm_analysis::str_subset::{
    explicit_noop_view, is_explicit_kernel_param, is_explicit_wasm_return, is_noop_str_stmt,
    is_opt_str, RequestKind,
};
