//! THE one authority for every compiler-generated JS binding name (#jstmp).
//!
//! The JS identifier space of an emitted module is partitioned:
//!
//! * USER names are the image of the user-identifier mapping: a Python identifier (which can never
//!   contain `$`), the `sanitize_ident` escape `<reserved word>$` (a `$` SUFFIX), or the
//!   captured-global rename `<name>$l<k>` (a `$` infix after a Python identifier). None of them
//!   begins with `$`.
//! * COMPILER temporaries -- loop counters / bounds / break flags, unpack / match / with / except /
//!   aug-assign / comparison / optional-chain scratch, hoisted defaults, import renames, the
//!   `__wasm`-cell aliases, the bundler's module namespaces -- are minted ONLY by [`js_temp`], as
//!   `$<family><suffix>`. `$` is a legal JS identifier start and is not a Python identifier
//!   character, so no PythScribe binding form (assignment, aug / ann, for, while, walrus,
//!   comprehension, except / with targets, def / class / lambda / parameter, import-as, global,
//!   match capture) and no read can spell one -- whatever the user names.
//!
//! The pre-fix spellings (`__ri_<k>`, `__r_stop_<k>`, `__for_broke_<n>`, `__exc`, `__x`, ...) lived
//! in the USER namespace: `__ri_0 = 100; for i in range(3): t += __ri_0` read the loop counter
//! (CPython 300, pyths 3), `xs.count(__x)` counted every element, and a user `__exc` / `__match0` /
//! `__aug_o0` was a SyntaxError or TypeError. The earlier `fresh_temp` patch (#452/#453) covered 10
//! of ~45 sites with a module-wide pre-pass; this authority replaces it for every site.
//!
//! NOT in this authority (separate namespaces, see kg_consult/KG_CONSULT_jstmp.md): the runtime
//! helper imports and the inline-runtime helpers (`py*`, `__py*`, `__reqNum`, `__UNBOUND`, ...),
//! object-property keys (`__pydel__<name>`), the glue's `__pyx$<name>` export names, and the
//! bodies of compiler-authored helper functions (no user code inside them).

use std::fmt::Display;

/// Every registered temporary family. A family is the stem after the `$`; [`js_temp`], the one
/// constructor every temporary goes through, refuses a family that is not listed, in every build
/// (an internal compiler error naming it), literal or computed. Families whose suffix is not a bare
/// counter are in [`FREE_SUFFIX_FAMILIES`].
pub const JS_TEMP_FAMILIES: &[&str] = &[
    // boolean-operator value temp (`pyBool($bo = a) ? ... : $bo`)
    "bo",
    // the call-guard pair (`let $cr, $cm;`) and the `with` manager (`$cm<n>`)
    "cr",
    "cm",
    // comprehension / generator-expression iterator + result
    "comp_it",
    "result",
    "gen_it",
    // augmented assignment: the receiver, slice bounds, the subscript key
    "aug_o",
    "aug_l",
    "aug_u",
    "aug_s",
    "aug_k",
    // `*args` spread namespace in a call with star-args
    "pyStar",
    // chained / tuple / nested unpack / RHS hoists of assignments
    "chain_",
    "unpack",
    "nest",
    "rhs",
    // the hidden def-time default of a parameter (`$def<n>_<param>`)
    "def",
    // the keyword-rest parameter and the keyword-only bag
    "pykwrest",
    "kwonly",
    // a class-body attribute hoist
    "clsattr",
    // n623: the construction identifier of a class (`$cls_<n>`) and of a decorated def (`$fn_<n>`):
    // the value is built under it and the user name is stored once, after the decorators returned
    "cls_",
    "fn_",
    // dataclass `collect_errors` list
    "errors",
    // a dataclass constructor's call arguments and its `__init__`'s return value
    "dcargs",
    "dcret",
    // the receiver alias of a method (`const $self = this;`)
    "self",
    // loops: while / for break flags, the range-loop counter + bounds, the async-iter pair
    "while_broke_",
    "ri_",
    "r_start_",
    "r_stop_",
    "r_step_",
    "for_broke_",
    // a `for` / comprehension item whose tuple target is unpacked through `__pyUnpack`
    "for_it",
    "ai",
    "an",
    // decorator hoist (also a class-body method / class decorator's evaluated expression, J1 r3,
    // and a class base expression evaluated once in source order, J1 r4)
    "dec",
    // J1 r3: the hidden class-literal key of a class-body def whose name the body defines twice
    "mfn",
    // try / finally: the pending exception, its raw catch binding, the `else` flag, the caught value
    "fx",
    "fe",
    "else_",
    "exc",
    // jsc1 R3 (#545): the catch binding of a handler / exceptional-finally / `__exit__` body's exit
    // (`$cx`, handed to __pyExcLeave)
    "cx",
    // the `match` subject, and the slots of its keyword class sub-patterns' attributes
    "match",
    "matchkw",
    // `__name__` read receiver
    "o",
    // a lazily bound default (`$ld<n>`)
    "ld",
    // comparison chains: right / left operand temps
    "cmp",
    "cmpl",
    // optional chaining: the value, the call receiver, the optional receiver
    "opt",
    "recv",
    "optrecv",
    // a star-args call whose callee is a call / subscript
    "pc",
    // inline `list.count` / `str.isascii` lambdas
    "x",
    "c",
    // import renames (`$pyimp_<binding>_<n>`), the module-global getter (`$pyModG_<name>`), the
    // WASM-cell alias (`$wasm_<name>`)
    "pyimp_",
    "pyModG_",
    "wasm_",
    // jsc1s5: a module constant the runtime represents by an object (`$k<n>`, one per distinct
    // constant of the module: `Generator::module_const`)
    "k",
    // #858: the module's `__name__`, computed at its first read (`$modname`, `module_name_read`)
    "modname",
    // #592: a class-body assignment's value and the elements of its unpacked pattern
    "clsv",
    "clsel",
    // the bundler's per-module namespace and the re-exported default (`pyths bundle`)
    "pyMod_",
    "pyModDefault",
    // the one checked helper every computed dynamic import goes through (`module_sink::import_module_helper`)
    "importModule",
];

/// Families whose suffix carries a user-derived name (not a bare counter). They must not be a
/// prefix of any other family and vice versa (checked by `js_temp_controls`), so a minted name
/// decodes to one family.
pub const FREE_SUFFIX_FAMILIES: &[&str] = &["def", "pyimp_", "pyModG_", "wasm_", "pyMod_"];

/// The test-fault (shipped path, `pyths --test-fault js_temps_in_user_ns`) that spells EVERY family
/// back in the user namespace (`__<family><suffix>`, the pre-fix spelling) -- the paired control.
pub const FAULT_ALL_IN_USER_NS: &str = "js_temps_in_user_ns";

/// The ONE constructor of a compiler-generated JS binding name: `$<family><suffix>`. Nothing else
/// spells a temporary. The family is checked against [`JS_TEMP_FAMILIES`] here, in release builds
/// too: the binary users run never mints an unregistered family.
pub fn js_temp(family: &'static str, suffix: impl Display) -> String {
    assert!(
        JS_TEMP_FAMILIES.contains(&family),
        "internal compiler error: unregistered JS temporary family `{family}` (add it to js_temps::JS_TEMP_FAMILIES)"
    );
    if crate::test_faults::is_active(FAULT_ALL_IN_USER_NS) {
        return format!("__{family}{suffix}");
    }
    #[cfg(test)]
    if TEMP_IN_USER_NS.with(|c| c.get()) == Some(family) {
        return format!("__{family}{suffix}");
    }
    format!("${family}{suffix}")
}

// The per-family paired control: the `cfg(test)` mutant that spells ONE family back in the user
// namespace, flipped only by `js_temp_controls`.
#[cfg(test)]
thread_local! {
    pub(crate) static TEMP_IN_USER_NS: std::cell::Cell<Option<&'static str>> =
        const { std::cell::Cell::new(None) };
}

// #668 paired controls of the constructor's own check (plain `assert!`, so `cargo test --release`
// runs the same check the shipped binary runs): an off-list family is refused, naming it; every
// registered family is accepted.
#[cfg(test)]
mod family_check_tests {
    #[test]
    #[should_panic(expected = "unregistered JS temporary family `offlist_`")]
    fn js_temp_refuses_an_off_list_family() {
        super::js_temp(["bo", "offlist_"][1], 0);
    }

    #[test]
    fn js_temp_accepts_every_registered_family() {
        for f in super::JS_TEMP_FAMILIES {
            assert!(super::js_temp(f, 0).starts_with('$'));
        }
    }
}
