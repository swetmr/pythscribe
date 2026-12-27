//! THE compile-tier admission authority. ONE decision function over the
//! GENERATED inclusion table (`linc_table.rs`, a byte-checked twin of `admission/inclusion.json`):
//! `decide(axis, owner, name)` is ADMITTED (on the table), REFUSED (a CPython name off the table, with
//! its key `LINC:<axis>:<owner>.<name>`) or ABSENT (not a CPython name: CPython's own error applies).
//! No refusal point keeps its own list; `candidates_json` prints what the compiler IMPLEMENTS (the
//! mapping tables and the pre-pass lists), which `scripts/gen_linc.py` crosses with CPython's names
//! and the sweep verdicts to PRODUCE the table.

use crate::linc_table as t;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Decision {
    Admitted,
    Refused(String),
    Absent,
}

fn has(list: &[&str], name: &str) -> bool {
    list.binary_search(&name).is_ok()
}

fn row<'a>(
    rows: &'a [(&'a str, &'a [&'a str], &'a [&'a str])],
    owner: &str,
) -> Option<(&'a [&'a str], &'a [&'a str])> {
    rows.binary_search_by(|r| r.0.cmp(owner))
        .ok()
        .map(|i| (rows[i].1, rows[i].2))
}

/// The refusal key of a name off the table.
pub fn key(axis: &str, owner: &str, name: &str) -> String {
    format!("LINC:{axis}:{owner}.{name}")
}

/// THE refusal message (plan §3.4): the key first, on the first line.
pub fn message(axis: &str, owner: &str, name: &str) -> String {
    let q = if owner == "-" || owner == "builtins" {
        name.to_string()
    } else {
        format!("{}.{name}", owner.trim_start_matches("type:"))
    };
    format!(
        "{}: {q} is not supported by pythscribe (inclusion table; move it to @py / the server)",
        key(axis, owner, name)
    )
}

/// THE compile-tier decision. Axes: `M` (module; owner `-`), `A` (module attribute; owner the module),
/// `B` (builtin name; owner `builtins`), `T` (an attribute of a builtin type OBJECT; owner `type:<T>`),
/// `K` (a builtin base class; owner `-`).
pub fn decide(axis: &str, owner: &str, name: &str) -> Decision {
    let d = decide_table(axis, owner, name);
    // Paired control `linc_lower_offtable` (plan §5.2): a router that LOWERS a complement static read
    // (axes A and T). Never active in a shipped build (`test_faults`).
    if matches!(axis, "A" | "T")
        && matches!(d, Decision::Refused(_))
        && crate::test_faults::is_active("linc_lower_offtable")
    {
        return Decision::Admitted;
    }
    d
}

fn decide_table(axis: &str, owner: &str, name: &str) -> Decision {
    let refused = || Decision::Refused(key(axis, owner, name));
    match axis {
        "M" => {
            if has(t::M, name) || has(t::M_EXTRA, name) {
                Decision::Admitted
            } else if crate::cpython_stdlib_names::is_cpython_stdlib_module(name) {
                refused()
            } else {
                Decision::Absent
            }
        }
        "A" | "T" => match row(if axis == "A" { t::A } else { t::T }, owner) {
            // an owner with no row has no admitted name (fail closed)
            None => refused(),
            Some((adm, refd)) => {
                if has(adm, name) {
                    Decision::Admitted
                } else if has(refd, name) {
                    refused()
                } else {
                    Decision::Absent
                }
            }
        },
        "B" => {
            if has(t::B, name) {
                Decision::Admitted
            } else if has(t::B_REFUSED, name) {
                refused()
            } else {
                Decision::Absent
            }
        }
        "K" => {
            if has(t::K, name) {
                Decision::Admitted
            } else {
                refused()
            }
        }
        // axis D is stored inverted (the REFUSED dunders): owner `def` (a class-body def) or `attr`
        // (an attribute read / write). Every other name is admitted.
        "D" => {
            let list = if owner == "def" {
                t::D_REFUSED_DEFS
            } else {
                t::D_REFUSED_ATTRS
            };
            if has(list, name) {
                refused()
            } else {
                Decision::Admitted
            }
        }
        _ => refused(),
    }
}

/// THE compile-tier arity decision. `Some(key)` when the table's arity record of
/// the callable entry (the oracle's argument-count bounds, `linc_table.rs::ARITY`) rejects a call with `npos`
/// positional and `nkw` keyword arguments and no `*` / `**` operand: more positional arguments than CPython's
/// signature has positional parameters, or fewer arguments in all than it has parameters without a default. An
/// argument fills at most one parameter, so CPython raises TypeError for such a call whatever the values are.
/// An entry with no record (the oracle states no signature) is never refused here.
pub fn arity_refusal(
    axis: &str,
    owner: &str,
    name: &str,
    npos: usize,
    nkw: usize,
) -> Option<String> {
    let k = format!("{axis}:{owner}.{name}");
    let i = t::ARITY.binary_search_by(|r| r.0.cmp(k.as_str())).ok()?;
    let (_, min, max) = t::ARITY[i];
    let too_many = max >= 0 && npos > max as usize;
    let too_few = npos + nkw < min as usize;
    // Paired control `linc_arity_off` (never active in a shipped build): the check answers "in range".
    if (too_many || too_few) && !crate::test_faults::is_active("linc_arity_off") {
        Some(format!("{}#arity", key(axis, owner, name)))
    } else {
        None
    }
}

/// The entries whose `*` call / builtin value is counted at run time (`linc_table.rs::ARITY_RUN`: a class export or a
/// builtin name with a refused side; the facade counts a module function itself).
pub fn run_arity(axis: &str, owner: &str, name: &str) -> bool {
    let k = format!("{axis}:{owner}.{name}");
    t::ARITY_RUN
        .binary_search_by(|r| r.0.cmp(k.as_str()))
        .is_ok()
        && !crate::test_faults::is_active("linc_star_arity_off")
}

/// THE arity refusal message: the key first, then CPython's bounds.
pub fn arity_message(
    axis: &str,
    owner: &str,
    name: &str,
    npos: usize,
    nkw: usize,
) -> Option<String> {
    let k = arity_refusal(axis, owner, name, npos, nkw)?;
    let q = if owner == "builtins" {
        name.to_string()
    } else {
        format!("{owner}.{name}")
    };
    Some(format!(
        "{k}: {q}() is called with {} argument(s); CPython rejects this argument count (TypeError), and \
         pythscribe refuses the call at compile time (inclusion table)",
        npos + nkw
    ))
}

/// Is `name` a method name that is HOST-ONLY for every Python type (a function
/// member of a JS host prototype behind a Python value, and not a name of any CPython type)? `Some(key)`.
pub fn host_only_refusal(name: &str) -> Option<String> {
    // Paired control `linc_host_only_off` (never active in a shipped build): no name is host-only.
    if has(t::HOST_ONLY, name) && !crate::test_faults::is_active("linc_host_only_off") {
        Some(format!("{}#host", key("T", "-", name)))
    } else {
        None
    }
}

/// is the builtin NAME `name` refused (a CPython builtin name off the table)?
pub fn builtin_refused(name: &str) -> bool {
    matches!(decide("B", "builtins", name), Decision::Refused(_))
        && !JS_INTEROP_GLOBALS.contains(&name)
}

/// The CPython builtin names that are ALSO ECMAScript standard globals and that the runtime does not
/// implement as Python classes: a bare read is the JS global (the JS-interop lane, out of the table's
/// scope; DIFFKIT's own JS-lane observer names `ReferenceError`). Pre-existing on main; listed in
/// plans/LINC_V1_status.md as a residual (the read yields the JS class, not Python's).
pub const JS_INTEROP_GLOBALS: &[&str] = &["ReferenceError", "SyntaxError"];

/// The C3 diagnostic: the key first, then the legacy explanation (its hints name the interop escape hatch).
pub fn builtin_message(name: &str) -> String {
    format!(
        "{}: {}",
        key("B", "builtins", name),
        crate::builtins::unsupported_builtin_message(name)
    )
}

/// (value position) an admitted builtin whose VALUE read is off the table (`#value` sub-key: the
/// compiler lowers the call form only).
pub fn builtin_value_refused(name: &str) -> bool {
    has(t::B_VALUE_REFUSED, name)
}

/// is `owner` (`<module>.<Class>`) a standard-library class that is NOT an admitted base (axis K)?
pub fn base_refused(owner: &str) -> bool {
    has(t::K_CLASSES, owner) && !has(t::K, owner)
}

/// is `name` a builtin type whose type OBJECT has a table row (`type:<name>`)? Only such an
/// owner is decided statically; a builtin type without a row (an exception class, `slice`, `property`)
/// is left to the run-time tier.
pub fn builtin_type_owner(name: &str) -> bool {
    !name.contains('.')
        && name != "userclass"
        && has(t::B, name)
        && row(t::T, &format!("type:{name}")).is_some()
}

/// Is `module` an admitted standard-library module with a runtime shim (axis M proper)?
pub fn module_admitted(module: &str) -> bool {
    has(t::M, module)
}

/// The names `from <module> import <name>` may bind for the table's modules that have no axis-A row (axis
/// M_extra and M_from_only): `asyncio` (the exports of the shipped `runtime/asyncio.js`), `dataclasses` (what
/// the compiler lowers), `importlib` (`import_module`, lowered to a dynamic `import()`), `typing` (CPython's
/// annotation forms, erased by the compiler; its functions, constants and constructed classes are values the
/// erased module does not provide). Sorted. `None`: the module's from-imports are decided elsewhere (an axis-A
/// row, or `__future__`'s directive table in the parser).
pub fn from_import_provided(module: &str) -> Option<&'static [&'static str]> {
    let names: &'static [&'static str] = match module {
        "asyncio" => &[
            "ensure_future",
            "gather",
            "gather_settled",
            "run",
            "sleep",
            "wait_first",
        ],
        "dataclasses" => &["Field", "dataclass", "field"],
        "importlib" => &["import_module"],
        "typing" => typing_annotation_forms(),
        _ => return None,
    };
    // Paired control `comp1_drop_provided` (never active in a shipped build): `gather` is not provided.
    if module == "asyncio" && crate::test_faults::is_active("comp1_drop_provided") {
        return Some(&["run"]);
    }
    Some(names)
}

/// `typing`'s public names (CPython 3.14.7 `typing.__all__`) that are annotation forms (sorted).
fn typing_annotation_forms() -> &'static [&'static str] {
    static SET: std::sync::OnceLock<Vec<&'static str>> = std::sync::OnceLock::new();
    SET.get_or_init(|| {
        "AbstractSet Annotated Any AnyStr AsyncContextManager AsyncGenerator AsyncIterable AsyncIterator \
         Awaitable BinaryIO ByteString Callable ChainMap ClassVar Collection Concatenate Container \
         ContextManager Coroutine Counter DefaultDict Deque Dict Final FrozenSet Generator Hashable IO \
         ItemsView Iterable Iterator KeysView List Literal LiteralString Mapping MappingView Match \
         MutableMapping MutableSequence MutableSet Never NoReturn NotRequired Optional OrderedDict Pattern \
         ReadOnly Required Reversible Self Sequence Set Sized SupportsAbs SupportsBytes SupportsComplex \
         SupportsFloat SupportsIndex SupportsInt SupportsRound Text TextIO Tuple Type TypeAlias TypeGuard \
         TypeIs Union Unpack ValuesView"
            .split_whitespace()
            .collect()
    })
}

/// The admitted modules (for diagnostics).
pub fn modules() -> &'static [&'static str] {
    t::M
}

/// The admitted attributes of a module, sorted (None: no row).
pub fn module_names(module: &str) -> Option<&'static [&'static str]> {
    row(t::A, module).map(|r| r.0)
}

/// CPython's `from m import *` set of an admitted module (its `__all__`, or its public names).
pub fn star_set(module: &str) -> Option<&'static [&'static str]> {
    row(t::STAR, module).map(|r| r.0)
}

/// The class-body dunders / dunder attributes the pre-pass refuses (axis D, inverted).
pub fn dunder_def_refused(name: &str) -> bool {
    matches!(decide("D", "def", name), Decision::Refused(_))
}
pub fn dunder_attr_refused(name: &str) -> bool {
    matches!(decide("D", "attr", name), Decision::Refused(_))
}

/// What the compiler IMPLEMENTS, as JSON (the `pyths linc-candidates` hidden command; `names` is
/// CPython's `dir(builtins)`, one per line on stdin): the candidate source of axes M, B, K and D.
pub fn candidates_json(names: &[String]) -> String {
    let q = |xs: Vec<String>| {
        xs.iter()
            .map(|s| format!("\"{s}\""))
            .collect::<Vec<_>>()
            .join(", ")
    };
    let strs = |xs: &[&str]| q(xs.iter().map(|s| s.to_string()).collect());
    let builtins: Vec<String> = names
        .iter()
        .filter(|n| crate::emit::linc_builtin_implemented(n))
        .cloned()
        .collect();
    format!(
        "{{\"stdlib_modules\": [{}], \"extra_modules\": [{}], \"erased_from_modules\": [{}], \
         \"builtins\": [{}], \"bases\": [{}], \"dunder_defs\": [{}], \"dunder_attrs\": [{}]}}\n",
        strs(crate::emit::LINC_STDLIB_SHIMS),
        strs(&["asyncio", "importlib"]),
        strs(&["__future__", "dataclasses", "typing"]),
        q(builtins),
        strs(crate::boundary::BUILTIN_BASES),
        strs(crate::boundary::DUNDER_DEFS),
        strs(crate::boundary::DUNDER_ATTRS),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    fn repo() -> std::path::PathBuf {
        std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("..")
            .join("..")
    }

    fn strs(v: &serde_json::Value) -> Vec<String> {
        v.as_array()
            .expect("array")
            .iter()
            .map(|x| x.as_str().expect("str").to_string())
            .collect()
    }

    /// The shipped compile-tier table IS the committed `admission/inclusion.json` (the binding shape of
    /// `wasm_admission_table_matches_committed_fixture`): every axis, name for name.
    #[test]
    fn linc_table_matches_committed_fixture() {
        let text = std::fs::read_to_string(repo().join("admission").join("inclusion.json"))
            .expect("admission/inclusion.json");
        let j: serde_json::Value = serde_json::from_str(&text).expect("json");
        let own = |xs: &[&str]| xs.iter().map(|s| s.to_string()).collect::<Vec<_>>();
        assert_eq!(own(t::M), strs(&j["M"]), "axis M");
        assert_eq!(own(t::B), strs(&j["B"]), "axis B");
        assert_eq!(own(t::K), strs(&j["K"]), "axis K");
        assert_eq!(
            own(t::D_REFUSED_DEFS),
            strs(&j["D"]["refused_defs"]),
            "axis D defs"
        );
        assert_eq!(
            own(t::D_REFUSED_ATTRS),
            strs(&j["D"]["refused_attrs"]),
            "axis D attrs"
        );
        let a = j["A"].as_object().expect("A");
        assert_eq!(t::A.len(), a.len().max(t::A.len()), "axis A owners");
        for (m, names) in a {
            assert_eq!(own(row(t::A, m).expect("row").0), strs(names), "axis A {m}");
        }
        for (o, names) in j["T"].as_object().expect("T") {
            if o.starts_with("type:") {
                assert_eq!(own(row(t::T, o).expect("row").0), strs(names), "axis T {o}");
            }
        }
    }

    /// The paired negative control (N2-shaped, compile tier): a name the table does not carry is never
    /// ADMITTED, and a table name is never refused.
    #[test]
    fn decide_is_the_table() {
        assert_eq!(decide("A", "math", "sqrt"), Decision::Admitted);
        assert_eq!(
            decide("A", "sys", "getsizeof"),
            Decision::Refused("LINC:A:sys.getsizeof".into())
        );
        assert_eq!(decide("A", "math", "abs"), Decision::Absent);
        assert_eq!(decide("M", "-", "math"), Decision::Admitted);
        assert_eq!(
            decide("M", "-", "pprint"),
            Decision::Refused("LINC:M:-.pprint".into())
        );
        assert_eq!(decide("M", "-", "left_pad"), Decision::Absent);
        assert_eq!(decide("B", "builtins", "len"), Decision::Admitted);
        assert_eq!(
            decide("B", "builtins", "id"),
            Decision::Refused("LINC:B:builtins.id".into())
        );
        assert_eq!(decide("B", "builtins", "frobnicate"), Decision::Absent);
        assert_eq!(
            decide("T", "type:type", "__prepare__"),
            Decision::Refused("LINC:T:type:type.__prepare__".into())
        );
        assert!(dunder_attr_refused("__dict__") && !dunder_attr_refused("__name__"));
    }

    fn errors(src: &str) -> Vec<String> {
        let module = pyths_parser::parse(src).expect("parse");
        crate::codegen_inline_checked(&module).errors
    }

    /// Does compiling `src` refuse with `key` on the FIRST line of a diagnostic?
    fn refused_with(src: &str, key: &str) -> bool {
        errors(src).iter().any(|e| {
            let first = e.lines().next().unwrap_or("");
            first.starts_with(key) && first[key.len()..].starts_with([':', ' ', '#'])
        })
    }

    /// Every compile-time point (C1-C6), one static complement read each: `(source, key)`.
    const STATIC_COMPLEMENT_READS: &[(&str, &str)] = &[
        // C1
        ("import pprint\n", "LINC:M:-.pprint"),
        ("import pprint as pp\n", "LINC:M:-.pprint"),
        // C2: attribute, alias, from-import, a dunder (the exemption is dropped), star import
        (
            "import sys\nprint(sys.getsizeof(1))\n",
            "LINC:A:sys.getsizeof",
        ),
        (
            "import sys as s\nprint(s.getsizeof(1))\n",
            "LINC:A:sys.getsizeof",
        ),
        ("from sys import getsizeof\n", "LINC:A:sys.getsizeof"),
        (
            "import math\nprint(math.__spec__)\n",
            "LINC:A:math.__spec__",
        ),
        ("from re import *\nprint(ASCII)\n", "LINC:A:re.ASCII"),
        // C3 (#533 `id`, #527 `memoryview`), and a call-only builtin read as a value
        ("print(id(1))\n", "LINC:B:builtins.id"),
        ("m = memoryview(b'ab')\n", "LINC:B:builtins.memoryview"),
        ("f = isinstance\n", "LINC:B:builtins.isinstance#value"),
        // C4
        // (lincint: `Counter` and `OrderedDict` are admitted bases now, lincint K1; `deque` is not)
        (
            "from collections import deque\nclass C(deque):\n    pass\n",
            "LINC:K:-.collections.deque",
        ),
        (
            "import collections\nclass C(collections.deque):\n    pass\n",
            "LINC:K:-.collections.deque",
        ),
        // C5 / axis D (#541)
        (
            "class C:\n    def __getattribute__(self, n):\n        return 1\n",
            "LINC:D:def.__getattribute__",
        ),
        (
            "def f():\n    pass\nprint(f.__code__)\n",
            "LINC:D:attr.__code__",
        ),
        (
            "class C:\n    pass\nC().__dict__['x'] = 1\n",
            "LINC:D:attr.__dict__",
        ),
        // C6
        ("print(type.__prepare__)\n", "LINC:T:type:type.__prepare__"),
        (
            "f = type.__prepare__\nprint(f('C', ()))\n",
            "LINC:T:type:type.__prepare__",
        ),
        (
            "print(int.__subclasses__())\n",
            "LINC:T:type:int.__subclasses__",
        ),
    ];

    #[test]
    fn every_static_complement_read_is_refused_with_its_key_first() {
        for (src, key) in STATIC_COMPLEMENT_READS {
            assert!(
                refused_with(src, key),
                "expected `{key}` first on a diagnostic of:\n{src}\ngot {:?}",
                errors(src)
            );
        }
    }

    fn plain_ident(n: &str) -> bool {
        const KW: &[&str] = &[
            "False", "None", "True", "and", "as", "assert", "async", "await", "break", "class",
            "continue", "def", "del", "elif", "else", "except", "finally", "for", "from", "global",
            "if", "import", "in", "is", "lambda", "nonlocal", "not", "or", "pass", "raise",
            "return", "try", "while", "with", "yield",
        ];
        !n.is_empty()
            && n.chars().all(|c| c.is_ascii_alphanumeric() || c == '_')
            && !n.starts_with(|c: char| c.is_ascii_digit())
            && !KW.contains(&n)
    }

    /// EVERY static complement read the table defines, end to end through the shipped emitter: each
    /// refused attribute of each admitted module (`m.x` and `from m import x`) and each refused name of
    /// each builtin type OBJECT (`T.x`) is a compile refusal with ITS key first. A refused dunder
    /// attribute of axis D answers with the D key (the pre-pass decides it before the owner's row).
    #[test]
    fn the_whole_static_complement_is_refused_with_its_key() {
        let mut cells = 0usize;
        let mut bad: Vec<String> = Vec::new();
        for (m, _adm, refd) in t::A {
            if !module_admitted(m) {
                continue;
            }
            for n in refd.iter().filter(|n| plain_ident(n)) {
                let a_key = key("A", m, n);
                let read_key = if has(t::D_REFUSED_ATTRS, n) {
                    key("D", "attr", n)
                } else {
                    a_key.clone()
                };
                for (src, k) in [
                    (format!("import {m}\nv = {m}.{n}\n"), &read_key),
                    (format!("from {m} import {n}\n"), &a_key),
                ] {
                    cells += 1;
                    if !refused_with(&src, k) {
                        bad.push(format!("{k} <- {src:?}"));
                    }
                }
            }
        }
        for (owner, _adm, refd) in t::T {
            let Some(ty) = owner.strip_prefix("type:") else {
                continue;
            };
            if !builtin_type_owner(ty) {
                continue;
            }
            for n in refd.iter().filter(|n| plain_ident(n)) {
                // (the type row is the specific owner of a read on a builtin type: its key, even for a name the
                // generic object-model rule also refuses)
                let k = key("T", owner, n);
                cells += 1;
                let src = format!("v = {ty}.{n}\n");
                if !refused_with(&src, &k) {
                    bad.push(format!("{k} <- {src:?}"));
                }
            }
        }
        assert!(cells > 1500, "the complement is not empty ({cells} cells)");
        assert!(
            bad.is_empty(),
            "{} of {cells} static complement reads are NOT refused with their key:\n{}",
            bad.len(),
            bad.iter().take(40).cloned().collect::<Vec<_>>().join("\n")
        );
        eprintln!("[linc] static complement: {cells} cells, every one refused with its key");
    }

    /// sweep2c (#631, R3.2 F2): a MODULE-namespace binding of a refused builtin name is refused with
    /// the read refusal's key (the order of the binding is not followed by the compiled module).
    #[test]
    fn module_level_rebinding_of_a_refused_name_is_refused() {
        let errs = errors("def id(x):\n    return 7\nprint(id(1))\n");
        assert!(
            errs.iter()
                .any(|e| e.starts_with("LINC:B:builtins.id: a binding of the builtin name")),
            "{errs:?}"
        );
    }

    /// The shadowing rule (the module binds the name) and the table's own names: no table refusal.
    #[test]
    fn admitted_and_shadowed_static_reads_compile_clean() {
        for src in [
            "import math\nprint(math.sqrt(4.0), math.__name__)\n",
            "print(str.join('-', ['a', 'b']), int.from_bytes(b'\\x01', 'big'), dict.fromkeys('ab'))\n",
            "print(int.__name__, type.__name__, object.__mro__)\n",
            // shadowed: the user's `type` / `id` / `sys`
            "class type:\n    __prepare__ = 3\nprint(type.__prepare__)\n",
            // (a FUNCTION-scope shadow: a module-namespace binding of `id` is refused by #631's
            // decision, sweep2c R3.2 F2, see `module_level_rebinding_of_a_refused_name_is_refused`)
            "def f():\n    def id(x):\n        return 7\n    return id(1)\nprint(f())\n",
            "class S:\n    getsizeof = 1\nsys = S()\nprint(sys.getsizeof)\n",
            // not a CPython name: ABSENT, CPython's own AttributeError at run time
            "try:\n    int.frobnicate\nexcept AttributeError:\n    print('absent')\n",
        ] {
            let errs = errors(src);
            assert!(
                !errs.iter().any(|e| e.contains("LINC:")),
                "must compile without a LINC refusal:\n{src}\ngot {errs:?}"
            );
        }
    }

    /// C2, the star import: exact or refused. A star name the module also binds, and a star name read
    /// above the statement that binds it, refuse (`#star`); the plain uses compile clean.
    #[test]
    fn star_import_is_exact_or_refused() {
        for (src, key) in [
            (
                "error = 2\nfrom re import *\nprint(error)\n",
                "LINC:A:re.error#star",
            ),
            (
                "sub = 5\nfrom re import *\nprint(sub('a', 'b', 'aa'))\n",
                "LINC:A:re.sub#star",
            ),
            (
                "from re import *\ndef escape(s):\n    return s\n",
                "LINC:A:re.escape#star",
            ),
            (
                "def f():\n    return escape('a.b')\nfrom re import *\nprint(f())\n",
                "LINC:A:re.escape#star",
            ),
            (
                "def f():\n    return ASCII\nfrom re import *\nprint(f())\n",
                "LINC:A:re.ASCII#star",
            ),
            (
                "def f():\n    return pow(2, 3)\nfrom math import *\nprint(f())\n",
                "LINC:A:math.pow#star",
            ),
        ] {
            assert!(
                refused_with(src, key),
                "expected `{key}`:\n{src}\ngot {:?}",
                errors(src)
            );
        }
        for src in [
            "from re import *\nprint(escape('a.b'), compile('a').match('a') is not None)\n",
            "from math import *\ndef f():\n    return pow(2, 3), floor(2.5)\nprint(f())\n",
            "from re import *\nerror2 = 2\nprint(error2)\n",
            "from collections import Counter\nfrom collections import *\nprint(Counter('aab'))\n",
            "print(abs(-1))\nimport math\nprint(math.pow(2, 3))\n",
        ] {
            let errs = errors(src);
            assert!(errs.is_empty(), "must compile clean:\n{src}\ngot {errs:?}");
        }
    }

    /// The paired control `linc_star_tableonly` (plan §5.2): with the star import binding the table
    /// subset only, a read of a star name off the table is NOT refused (RED on the P6 star witness).
    #[test]
    fn control_linc_star_tableonly_is_red() {
        let (src, key) = ("from re import *\nprint(ASCII)\n", "LINC:A:re.ASCII");
        assert!(refused_with(src, key), "green on the tree first");
        crate::test_faults::set_thread(Some("linc_star_tableonly"));
        let still = refused_with(src, key);
        crate::test_faults::set_thread(None);
        assert!(
            !still,
            "the fault must stop the refusal of `{key}` (control stays green)"
        );
    }

    /// The host-only method name on a receiver of unknown type: `(source, key)`, each refused at compile time.
    const HOST_ONLY_REFUSALS: &[(&str, &str)] = &[
        // a parameter, a float, an element, a call result
        (
            "def f(o):\n    return o.slice(0, 1)\nprint(f([1]))\n",
            "LINC:T:-.slice#host",
        ),
        (
            "def f(o):\n    return o.toFixed(2)\nprint(f(1.5))\n",
            "LINC:T:-.toFixed#host",
        ),
        (
            "def f(o):\n    return o[0].push(1)\nprint(f([[1]]))\n",
            "LINC:T:-.push#host",
        ),
        (
            "def f(o, g):\n    return g(o).entries()\nprint(f({}, dict))\n",
            "LINC:T:-.entries#host",
        ),
        // a local bound from a Python value; a name that is ALSO a parameter somewhere is not a JS value's
        (
            "def f(a):\n    xs = a\n    return xs.slice(0)\nprint(f([1]))\n",
            "LINC:T:-.slice#host",
        ),
        (
            "xs = Array.of(1)\ndef g(xs):\n    return xs.slice(0)\nprint(g([1]))\n",
            "LINC:T:-.slice#host",
        ),
    ];

    /// One static call per refused bound of every arity record of the table: `(source, key)`. The shapes rotate
    /// over the namespace call, the aliased namespace, the from-import and (for the minimum) keyword arguments.
    fn arity_refusals() -> Vec<(String, String)> {
        let mut out = Vec::new();
        for (i, (k, min, max)) in t::ARITY.iter().enumerate() {
            let (axis, rest) = k.split_once(':').expect("axis");
            let (owner, name) = rest.rsplit_once('.').expect("owner.name");
            let key = format!("LINC:{k}#arity");
            let call = |args: &str| match (axis, i % 3) {
                ("B", _) => format!("print({name}({args}))\n"),
                (_, 0) => format!("import {owner}\nprint({owner}.{name}({args}))\n"),
                (_, 1) => format!("import {owner} as linc_m\nprint(linc_m.{name}({args}))\n"),
                _ => format!("from {owner} import {name} as linc_f\nprint(linc_f({args}))\n"),
            };
            if *max >= 0 {
                let args = vec!["1"; *max as usize + 1].join(", ");
                out.push((call(&args), key.clone()));
            }
            if *min > 0 {
                let args = vec!["1"; *min as usize - 1].join(", ");
                out.push((call(&args), key.clone()));
            }
        }
        out
    }

    /// What the two decisions leave alone: a count in range, a spread operand (decided at the facade), a shadowed
    /// name, an entry with no arity record; a name that is also a CPython method, an interop receiver (a chain
    /// rooted at a name the program does not bind), a module with a foreign import, a member the module defines.
    const ARITY_AND_HOST_CLEAN: &[&str] = &[
        "import heapq\nh = [1]\nprint(heapq.heappop(h), heapq.nlargest(1, [1, 2], key=abs))\n",
        "import heapq\na = [[1]]\nprint(heapq.heappop(*a), heapq.heappush(**{'heap': [], 'item': 2}))\n",
        "def f(heapq):\n    return heapq.heappop()\n",
        "def f(heappop):\n    return heappop()\nfrom heapq import heappop\n",
        "def len(*a):\n    return 7\nprint(len())\n",
        // no refused bound: the runtime's own TypeError is CPython's (it stays the program's to catch), or the
        // oracle states no signature
        "import math\ntry:\n    print(len(), math.sqrt(1, 2))\nexcept TypeError:\n    pass\n",
        "import math\nprint(math.gcd(), math.hypot(), math.log(8, 2), max(1, 2, 3))\n",
        "def f(o):\n    return o.get(1), o.keys(), o.pop(), o.find('a')\n",
        "print(document.body.children.slice(0))\nprint(Array.from([1]).map(str))\n",
        "from mylib import thing\ndef f(o):\n    return o.slice(0)\n",
        // a name bound only from JS globals is a JS value
        "xs = Array.of(1, 2)\nd = Date(0)\nprint(xs.slice(0, 1), d.toString())\n",
        "def f():\n    n = Number(3.14159)\n    return n.toFixed(2)\n",
        "class C:\n    def slice(self, a):\n        return a\ndef f(o):\n    return o.slice(0)\n",
        "class C:\n    def __init__(self, f):\n        self.filter = f\ndef f(o):\n    return o.filter(0)\n",
    ];

    #[test]
    fn arity_and_host_only_refusals_carry_their_key_first() {
        let arity = arity_refusals();
        assert!(arity.len() > 100, "the refused bounds are populated");
        for (src, key) in arity
            .iter()
            .map(|(s, k)| (s.as_str(), k.as_str()))
            .chain(HOST_ONLY_REFUSALS.iter().copied())
        {
            assert!(
                refused_with(src, key),
                "must refuse with `{key}`:\n{src}\ngot {:?}",
                errors(src)
            );
        }
        // keywords count toward the minimum, never toward the positional maximum
        assert!(refused_with(
            "import heapq\nprint(heapq.heapreplace(heap=[]))\n",
            "LINC:A:heapq.heapreplace#arity"
        ));
        for src in ARITY_AND_HOST_CLEAN {
            let errs = errors(src);
            assert!(
                !errs
                    .iter()
                    .any(|e| e.contains("#arity") || e.contains("#host")),
                "must compile without an arity / host-only refusal:\n{src}\ngot {errs:?}"
            );
        }
    }

    /// Every arity record is a decision: one argument past the positional maximum, and one short of the minimum,
    /// is refused; the bounds themselves are not.
    #[test]
    fn every_arity_record_decides_its_bounds() {
        assert!(t::ARITY.len() > 100, "the arity table is populated");
        assert!(
            t::ARITY.iter().all(|r| r.1 > 0 || r.2 >= 0),
            "a record refuses at least one side"
        );
        assert!(
            t::ARITY.windows(2).all(|w| w[0].0 < w[1].0),
            "sorted (binary search)"
        );
        for (k, min, max) in t::ARITY {
            let (axis, rest) = k.split_once(':').expect("axis");
            let (owner, name) = rest.rsplit_once('.').expect("owner.name");
            let min = *min as usize;
            if min > 0 {
                assert!(
                    arity_refusal(axis, owner, name, min - 1, 0).is_some(),
                    "{k} lo"
                );
                assert!(
                    arity_refusal(axis, owner, name, 0, min - 1).is_some(),
                    "{k} lo (keywords)"
                );
            }
            assert!(
                arity_refusal(axis, owner, name, min, 0).is_none(),
                "{k} min"
            );
            if *max >= 0 {
                let max = *max as usize;
                assert!(
                    arity_refusal(axis, owner, name, max + 1, 0).is_some(),
                    "{k} hi"
                );
                assert!(
                    arity_refusal(axis, owner, name, max, 0).is_none() || max < min,
                    "{k} max"
                );
            }
        }
        assert!(
            arity_refusal("A", "math", "gcd", 0, 0).is_none(),
            "no record: never refused"
        );
    }

    /// The paired controls `linc_arity_off` / `linc_host_only_off`: with the decision switched off, the witness
    /// programs above compile, so `arity_and_host_only_refusals_carry_their_key_first` is RED.
    #[test]
    fn control_linc_arity_off_and_host_only_off_are_red() {
        let with = |fault: &str, src: &str, key: &str| {
            crate::test_faults::set_thread(Some(fault));
            let r = refused_with(src, key);
            crate::test_faults::set_thread(None);
            r
        };
        let (mut arity, mut host) = (0, 0);
        let cases = arity_refusals();
        for (src, key) in cases
            .iter()
            .map(|(s, k)| (s.as_str(), k.as_str()))
            .chain(HOST_ONLY_REFUSALS.iter().copied())
        {
            let fault = if key.ends_with("#arity") {
                arity += 1;
                "linc_arity_off"
            } else {
                host += 1;
                "linc_host_only_off"
            };
            assert!(refused_with(src, key), "green on the tree first: {key}");
            assert!(
                !with(fault, src, key),
                "the fault `{fault}` must admit `{key}` (control stays green):\n{src}"
            );
        }
        assert!(arity > 100 && host >= 4);
    }

    /// The paired control `linc_lower_offtable` (plan §5.2): with the compile-tier decision lowering a
    /// complement name, the static A and T reads are NOT refused, so the witness test above is RED.
    #[test]
    fn control_linc_lower_offtable_is_red() {
        let lowered = |src: &str, key: &str| {
            crate::test_faults::set_thread(Some("linc_lower_offtable"));
            let r = refused_with(src, key);
            crate::test_faults::set_thread(None);
            !r
        };
        let mut red = 0;
        for (src, key) in STATIC_COMPLEMENT_READS {
            if key.starts_with("LINC:A:") || key.starts_with("LINC:T:") {
                assert!(refused_with(src, key), "green on the tree first: {key}");
                assert!(
                    lowered(src, key),
                    "the fault must lower `{key}` (control stays green):\n{src}"
                );
                red += 1;
            }
        }
        assert!(
            red >= 8,
            "the control covers every static A and T witness ({red})"
        );
    }
}
