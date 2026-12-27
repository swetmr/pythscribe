//! Source-of-truth catalog of Python collection/string methods.
//!
//! This file enumerates **every** method on `str` (47), `list` (11),
//! `dict` (11), `set` (17), and `tuple` (2). Each entry says how the
//! codegen lowers a call site; entries marked `Strategy::Unsupported`
//! are explicit "we don't support this yet — here's why" rows that
//! produce a compile error rather than silently emitting broken JS.
//!
//! Adding a new method means adding a row here. Removing a row is a
//! breaking change. The dispatcher in `method_lowering.rs` consumes
//! this table; do not maintain the lowering data anywhere else.
//!
//! Authority: https://docs.python.org/3/library/stdtypes.html
//!
//! ## Strategies
//!
//! - `Rename(js_name)` — same args, swap the attribute name.
//!   `xs.append(v)` → `xs.push(v)`
//! - `Inline(spec)` — small JS expression, defined in `InlineSpec` enum
//!   and emitted by `emit_inline_spec` in `emit.rs`.
//! - `Hybrid` — Inline for simple-Name receivers, Runtime for complex.
//! - `Runtime(helper)` — `pyHelper(receiver, ...args)` from pyths-runtime.
//! - `Unsupported(reason)` — compile-time diagnostic.

use crate::method_lowering::InlineSpec;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ReceiverKind {
    /// Method only legal on string receivers.
    Str,
    /// Method only legal on list receivers.
    List,
    /// Method only legal on dict receivers (plain JS object backing).
    Dict,
    /// Method only legal on set receivers (JS Set).
    Set,
    /// Method only legal on tuple receivers (JS array — same shape as list).
    Tuple,
    /// Method legal on multiple receiver types — runtime helper sniffs
    /// the receiver shape (`Array.isArray`, `instanceof Set`, etc.) and
    /// dispatches accordingly.
    Multi,
    /// Method only legal on numeric receivers (int / float).
    Num,
}

#[derive(Debug, Clone, Copy)]
pub enum Strategy {
    Rename(&'static str),
    Inline(InlineSpec),
    Hybrid {
        inline: InlineSpec,
        runtime: &'static str,
    },
    Runtime(&'static str),
    /// Compile-time error. The string is shown to the user as the reason
    /// (with a "use X instead" hint where applicable).
    Unsupported(&'static str),
}

#[derive(Debug, Clone, Copy)]
pub struct Entry {
    pub name: &'static str,
    pub receiver: ReceiverKind,
    pub strategy: Strategy,
}

impl Entry {
    // A.4-U R-U-L4: no table row is a Rename today (lower/upper were the last;
    // VALUE_IDENTICAL_RENAMES is empty). The constructor stays for the
    // pinned-identical-rename mechanism (`renames_are_value_identical`).
    #[allow(dead_code)]
    const fn r(name: &'static str, receiver: ReceiverKind, js: &'static str) -> Self {
        Self {
            name,
            receiver,
            strategy: Strategy::Rename(js),
        }
    }
    const fn i(name: &'static str, receiver: ReceiverKind, spec: InlineSpec) -> Self {
        Self {
            name,
            receiver,
            strategy: Strategy::Inline(spec),
        }
    }
    const fn h(
        name: &'static str,
        receiver: ReceiverKind,
        inline: InlineSpec,
        runtime: &'static str,
    ) -> Self {
        Self {
            name,
            receiver,
            strategy: Strategy::Hybrid { inline, runtime },
        }
    }
    const fn rt(name: &'static str, receiver: ReceiverKind, helper: &'static str) -> Self {
        Self {
            name,
            receiver,
            strategy: Strategy::Runtime(helper),
        }
    }
}

/// The authoritative table of Python method lowerings. Read by
/// `method_lowering::lookup`. Order is: strings → lists → dicts → sets
/// → tuples. Within each group, alphabetical by Python name.
pub static TABLE: &[Entry] = &[
    // ============================================================
    // str methods (47) — docs.python.org/3/library/stdtypes.html#string-methods
    // ============================================================
    // E3: capitalize/casefold need the titlecase/casefold tables — runtime only.
    Entry::rt("capitalize", ReceiverKind::Str, "pyStrCapitalize"),
    Entry::rt("casefold", ReceiverKind::Str, "pyStrCasefold"),
    Entry::rt("center", ReceiverKind::Str, "pyStrCenter"),
    Entry::rt("count", ReceiverKind::Multi, "pyCount"), // shared with list/tuple — runtime dispatches
    // E3: common codecs (utf-8/ascii/latin-1) with strict/ignore/replace.
    Entry::rt("encode", ReceiverKind::Str, "pyStrEncode"),
    Entry::rt("endswith", ReceiverKind::Str, "pyStrEndswith"),
    Entry::rt("expandtabs", ReceiverKind::Str, "pyStrExpandtabs"),
    // #301: `.find` collides with Array.prototype.find(callback) — the old
    // Rename→indexOf silently broke JS array searches (`xs.find(lambda ...)`
    // → xs.indexOf(fn) → -1). pyFind: string receivers get full Python
    // str.find (start/end args now honored too); non-strings dispatch to
    // their own native .find.
    Entry::rt("find", ReceiverKind::Multi, "pyFind"),
    Entry::rt("format", ReceiverKind::Str, "pyStrFormat"),
    Entry::rt("format_map", ReceiverKind::Str, "pyStrFormatMap"),
    Entry::rt("index", ReceiverKind::Multi, "pyIndex"), // shared with list/tuple
    Entry::rt("isalnum", ReceiverKind::Str, "pyStrIsalnum"),
    // A.4-U R-U-L4: isalpha/isspace are Runtime-only (ONE copy): the inline
    // `\p{L}` / whitespace-class mirrors read the HOST's Unicode data (D-S8)
    // and duplicated the runtime's table; the runtime reads the pinned tables.
    Entry::rt("isalpha", ReceiverKind::Str, "pyStrIsalpha"),
    Entry::h(
        "isascii",
        ReceiverKind::Str,
        InlineSpec::Isascii,
        "pyStrIsascii",
    ),
    // E3: isdecimal/isdigit/isnumeric are THREE DISTINCT Unicode predicates
    // (Nd; +Numeric_Type=Digit; +Numeric_Type=Numeric) — generated tables.
    Entry::rt("isdecimal", ReceiverKind::Str, "pyStrIsdecimal"),
    Entry::rt("isdigit", ReceiverKind::Str, "pyStrIsdigit"),
    Entry::rt("isidentifier", ReceiverKind::Str, "pyStrIsidentifier"),
    Entry::rt("islower", ReceiverKind::Str, "pyStrIslower"),
    Entry::rt("isnumeric", ReceiverKind::Str, "pyStrIsnumeric"),
    Entry::rt("isprintable", ReceiverKind::Str, "pyStrIsprintable"),
    Entry::rt("isspace", ReceiverKind::Str, "pyStrIsspace"),
    Entry::rt("istitle", ReceiverKind::Str, "pyStrIstitle"),
    Entry::rt("isupper", ReceiverKind::Str, "pyStrIsupper"),
    Entry::rt("join", ReceiverKind::Str, "pyStrJoin"),
    Entry::rt("ljust", ReceiverKind::Str, "pyStrLjust"),
    // A.4-U R-U-L4: lower/upper are Runtime (pyStrLower/pyStrUpper on the pinned
    // tables; an all-ASCII receiver takes the guarded host fast path inside).
    // The `toLowerCase` rename is NOT value-identical on a non-ASCII receiver:
    // the host's case tables are its own Unicode version (D-S8).
    Entry::rt("lower", ReceiverKind::Str, "pyStrLower"),
    // E3: strip family — the inline JS-\s mirrors drifted from Python's
    // whitespace set; runtime only (ONE copy).
    Entry::rt("lstrip", ReceiverKind::Str, "pyStrLstrip"),
    Entry::rt("maketrans", ReceiverKind::Str, "pyStrMaketrans"),
    Entry::rt("partition", ReceiverKind::Str, "pyStrPartition"),
    // E3 r2: Runtime-only — the inline arm evaluated the AFFIX ARGUMENT twice
    // (side effects ran twice) and silently coerced non-str affixes.
    Entry::rt("removeprefix", ReceiverKind::Str, "pyStrRemoveprefix"),
    Entry::rt("removesuffix", ReceiverKind::Str, "pyStrRemovesuffix"),
    // WB-18: route through the runtime smart dispatcher so a regex held in a
    // VARIABLE (invisible to the WB-10 syntactic arg check) is applied as a
    // regex, not mis-routed to Python str.replace. Plain-string args keep
    // Python replace-all semantics (pyStrReplaceSmart falls back to
    // pyStrReplace); inline regex/fn still short-circuits to a verbatim native
    // `.replace` via container_dispatch_prefers_verbatim before reaching here.
    Entry::rt("replace", ReceiverKind::Str, "pyStrReplaceSmart"),
    // Wave-19 verification fix: raw lastIndexOf returns UTF-16 code-unit
    // offsets; Python counts code points ('𝔸x𝔸x'.rfind('x') is 3, not 5).
    Entry::rt("rfind", ReceiverKind::Str, "pyStrRfind"),
    Entry::rt("rindex", ReceiverKind::Str, "pyStrRindex"),
    Entry::rt("rjust", ReceiverKind::Str, "pyStrRjust"),
    Entry::rt("rpartition", ReceiverKind::Str, "pyStrRpartition"),
    Entry::rt("rsplit", ReceiverKind::Str, "pyStrRsplit"),
    Entry::rt("rstrip", ReceiverKind::Str, "pyStrRstrip"),
    Entry::rt("split", ReceiverKind::Str, "pyStrSplit"),
    Entry::rt("splitlines", ReceiverKind::Str, "pyStrSplitlines"),
    // Full CPython spec (tuple prefixes + start/end): runtime helper —
    // the bare .startsWith rename dropped every optional argument.
    Entry::rt("startswith", ReceiverKind::Str, "pyStrStartswith"),
    Entry::rt("strip", ReceiverKind::Str, "pyStrStrip"),
    Entry::rt("swapcase", ReceiverKind::Str, "pyStrSwapcase"),
    Entry::rt("title", ReceiverKind::Str, "pyStrTitle"),
    Entry::rt("translate", ReceiverKind::Str, "pyStrTranslate"),
    Entry::rt("upper", ReceiverKind::Str, "pyStrUpper"),
    Entry::rt("zfill", ReceiverKind::Str, "pyStrZfill"),
    // ============================================================
    // list methods (11) — docs.python.org/3/tutorial/datastructures.html
    // ============================================================
    // #301: `.append` collides with DOM ParentNode.append (and any JS/user
    // object exposing append). Bare Rename→push miscompiled every non-list
    // receiver (el.append(node) → el.push(node) → TypeError). Hybrid: the
    // `.push` inline only fires for receivers PROVABLY list-typed (gated in
    // `hybrid_inline_applies`); everything else dispatches through pyAppend,
    // which keeps Python list semantics for arrays and calls the receiver's
    // own native append otherwise.
    Entry::h(
        "append",
        ReceiverKind::List,
        InlineSpec::AppendList,
        "pyAppend",
    ),
    Entry::h(
        "clear",
        ReceiverKind::Multi,
        InlineSpec::ClearList,
        "pyClear",
    ), // shared with dict/set
    Entry::h("copy", ReceiverKind::Multi, InlineSpec::CopyList, "pyCopy"), // shared
    // count, index — shared with str above (Multi). Listed in str group.
    // #301: extend/insert — same receiver-collision discipline as `append`:
    // inline only on provably-list receivers, else runtime dispatch (native
    // method wins for non-list receivers that have one).
    Entry::h(
        "extend",
        ReceiverKind::List,
        InlineSpec::ExtendList,
        "pyExtend",
    ),
    Entry::h(
        "insert",
        ReceiverKind::List,
        InlineSpec::InsertList,
        "pyInsert",
    ),
    Entry::rt("pop", ReceiverKind::Multi, "pyPop"), // shared with dict/set
    Entry::rt("remove", ReceiverKind::Multi, "pyRemove"), // shared with set
    // #490s r1: NOT a rename — JS `Array.prototype.reverse` RETURNS the array
    // (`print(xs.reverse())` printed the list; CPython prints None). The
    // method authority's twin returns None and binds exactly.
    Entry::rt("reverse", ReceiverKind::List, "pyListReverse"),
    Entry::rt("sort", ReceiverKind::List, "pyListSort"),
    // ============================================================
    // generator methods (3) — round-4 pythonic sweep
    // docs.python.org/3/reference/expressions.html#generator-iterator-methods
    // JS generators speak a different protocol (`.next(v)` instead of
    // `.send(v)`, `{done}` instead of StopIteration) — runtime helpers
    // bridge it. Non-generator receivers with their own send/close/throw
    // (WebSocket, file-likes, user classes) dispatch straight to that
    // method, so JS interop is preserved.
    // ============================================================
    Entry::rt("close", ReceiverKind::Multi, "pyGenClose"),
    Entry::rt("send", ReceiverKind::Multi, "pyGenSend"),
    Entry::rt("throw", ReceiverKind::Multi, "pyGenThrow"),
    // ============================================================
    // dict methods (11) — docs.python.org/3/library/stdtypes.html#mapping-types-dict
    // ============================================================
    // clear, copy, pop — shared with list/set (above).
    // dict.fromkeys(it[, v]) / d.fromkeys(...) — CPython classmethod,
    // callable from the type or an instance; the receiver is ignored.
    Entry::rt("fromkeys", ReceiverKind::Dict, "pyDictFromkeys"),
    // autotester complex_numbers: x.conjugate() on ints/floats/complex.
    Entry::rt("conjugate", ReceiverKind::Multi, "pyConjugate"),
    // Always via the runtime helper (not a simple-receiver inline): `.get`
    // must dispatch on receiver shape so FormData / Map / URLSearchParams /
    // Headers (where `.get` is a real method) work as well as plain-object
    // dicts. Inlining `d[k]` was silently wrong for those (B-038 / #55).
    Entry::rt("get", ReceiverKind::Dict, "pyDictGet"),
    // keys/values/items were Object.keys/values/entries inlines until #83:
    // Map-backed dicts (non-string keys) have no own enumerable props, so
    // these now dispatch on receiver shape at runtime (plain object → the
    // Object.* form; Map/PyDict/FormData/URLSearchParams → real .keys()/
    // .values()/.entries()). pyDictItems additionally marks each pair as a
    // tuple so `repr(d.items())` shows `(k, v)` like CPython.
    Entry::rt("items", ReceiverKind::Dict, "pyDictItems"),
    Entry::rt("keys", ReceiverKind::Dict, "pyDictKeys"),
    Entry::rt("popitem", ReceiverKind::Dict, "pyDictPopitem"),
    Entry::rt("setdefault", ReceiverKind::Dict, "pyDictSetdefault"),
    // `update` exists on dict (merge other into d) AND set (union into s)
    // with different semantics. We can't tell them apart without type
    // info, so we dispatch through a runtime helper that sniffs the
    // receiver. Marked Multi so the duplicate-name check passes.
    Entry::rt("update", ReceiverKind::Multi, "pyUpdate"),
    Entry::rt("values", ReceiverKind::Dict, "pyDictValues"),
    // ============================================================
    // set methods (17) — docs.python.org/3/library/stdtypes.html#set-types-set-frozenset
    // ============================================================
    // #490s r1: NOT a rename — JS `Set.prototype.add` returns the Set (CPython
    // None) and a Set-typed receiver may be a frozenset (no add in CPython).
    Entry::rt("add", ReceiverKind::Set, "pySetAdd"),
    // clear, copy, pop, remove — shared above.
    Entry::rt("difference", ReceiverKind::Set, "pySetDifference"),
    Entry::rt(
        "difference_update",
        ReceiverKind::Set,
        "pySetDifferenceUpdate",
    ),
    // #301: runtime-dispatched so a non-Set receiver with its own .discard
    // (user classes) isn't silently sent to a nonexistent .delete.
    Entry::rt("discard", ReceiverKind::Set, "pyDiscard"),
    Entry::rt("intersection", ReceiverKind::Set, "pySetIntersection"),
    Entry::rt(
        "intersection_update",
        ReceiverKind::Set,
        "pySetIntersectionUpdate",
    ),
    Entry::rt("isdisjoint", ReceiverKind::Set, "pySetIsdisjoint"),
    Entry::rt("issubset", ReceiverKind::Set, "pySetIssubset"),
    Entry::rt("issuperset", ReceiverKind::Set, "pySetIssuperset"),
    Entry::rt(
        "symmetric_difference",
        ReceiverKind::Set,
        "pySetSymmetricDifference",
    ),
    Entry::rt(
        "symmetric_difference_update",
        ReceiverKind::Set,
        "pySetSymmetricDifferenceUpdate",
    ),
    Entry::rt("union", ReceiverKind::Set, "pySetUnion"),
    // `update` is consolidated above with ReceiverKind::Multi — runtime
    // helper pyUpdate sniffs the receiver to pick dict/set behavior.

    // ============================================================
    // tuple methods (2) — same backing as list, count/index already
    // covered as Multi above. No tuple-only entries.
    // ============================================================

    // ============================================================
    // numeric methods (int / float)
    // ============================================================
    // float.is_integer() / int.is_integer() (3.12+) → whether the value
    // has no fractional part. Number()-coerces so bigint-backed ints
    // (always integral) report True.
    Entry::i("is_integer", ReceiverKind::Num, InlineSpec::IsInteger),
    // #529: int.to_bytes(length=1, byteorder='big', *, signed=False) and the
    // classmethod int.from_bytes(bytes, byteorder='big', *, signed=False) —
    // full CPython 3.14 spec in the runtime (OverflowError / ValueError /
    // TypeError surface). Multi: the helper sniffs the receiver — an int /
    // bool (or, for from_bytes, the `int`/`bool` type object) gets the
    // builtin; any other receiver that defines the method (a user class)
    // gets ITS method, with keyword binding; otherwise AttributeError.
    Entry::rt("to_bytes", ReceiverKind::Multi, "pyIntToBytes"),
    Entry::rt("from_bytes", ReceiverKind::Multi, "pyIntFromBytes"),
];

/// Valid POSITIONAL-argument arity for the Python container method of a
/// given name, plus the container receiver kind(s) the method belongs to.
///
/// This is the **source of truth** for the receiver-context + arity
/// dispatch in `emit.rs` (the F2 root fix). A method call whose positional
/// arity is impossible for the Python container method CANNOT be that
/// method — so codegen emits it verbatim (preserving every argument)
/// instead of the container lowering, which would silently drop or corrupt
/// arguments (`FormData().append("k", v)` lowered as 1-arg `list.append`
/// dropped `v`). One uniform table closes the whole collision class rather
/// than patching each method.
///
/// Only methods with a **well-defined positional arity** are listed.
/// Variadic set operations (`update`, `union`, `intersection`,
/// `difference`, `symmetric_difference`, their `_update` variants,
/// `isdisjoint`/`issubset`/`issuperset`) take `*others` and thus cannot be
/// arity-discriminated — they are intentionally omitted (documented
/// residual; the receiver-shape runtime helper still dispatches them).
#[derive(Debug, Clone, Copy)]
pub struct ContainerArity {
    /// Minimum positional args (excluding the receiver).
    pub min: usize,
    /// Inclusive maximum positional args; `None` = unbounded.
    pub max: Option<usize>,
    /// Receiver container kinds for which this name IS the Python method.
    /// If the receiver is provably one of these, keep the container
    /// lowering regardless of the (still-valid) arity.
    pub containers: &'static [ReceiverKind],
}

impl ContainerArity {
    /// Is `argc` a legal positional-argument count for this Python method?
    pub fn accepts(&self, argc: usize) -> bool {
        argc >= self.min && self.max.is_none_or(|m| argc <= m)
    }
}

/// Positional-arity signature for a collision-prone container method, or
/// `None` if the name is not arity-gated (str-only methods, variadic set
/// ops, or names absent from the container catalog).
///
/// Authority for arities: docs.python.org/3/library/stdtypes.html and
/// docs.python.org/3/tutorial/datastructures.html.
pub fn container_method_arity(name: &str) -> Option<ContainerArity> {
    use ReceiverKind::{Dict, List, Set, Tuple};
    const fn ca(
        min: usize,
        max: Option<usize>,
        containers: &'static [ReceiverKind],
    ) -> ContainerArity {
        ContainerArity {
            min,
            max,
            containers,
        }
    }
    Some(match name {
        // --- list mutators (fixed arity; the F2 arg-drop class) ---
        "append" => ca(1, Some(1), &[List]),
        "extend" => ca(1, Some(1), &[List]),
        "insert" => ca(2, Some(2), &[List]),
        "reverse" => ca(0, Some(0), &[List]),
        // --- shared list/set mutator ---
        "remove" => ca(1, Some(1), &[List, Set]),
        // --- set mutators ---
        "add" => ca(1, Some(1), &[Set]),
        "discard" => ca(1, Some(1), &[Set]),
        // --- shared list/dict/set (0-arg) ---
        "clear" => ca(0, Some(0), &[List, Dict, Set]),
        "copy" => ca(0, Some(0), &[List, Dict, Set]),
        // --- pop: list[i]? 0-1, dict(k[,d]) 1-2, set() 0 → combined 0-2 ---
        "pop" => ca(0, Some(2), &[List, Dict, Set]),
        // --- dict (0-arg views / popitem) ---
        "keys" => ca(0, Some(0), &[Dict]),
        "values" => ca(0, Some(0), &[Dict]),
        "items" => ca(0, Some(0), &[Dict]),
        "popitem" => ca(0, Some(0), &[Dict]),
        // --- dict (k[, default]) ---
        "get" => ca(1, Some(2), &[Dict]),
        "setdefault" => ca(1, Some(2), &[Dict]),
        // --- count/index: list/tuple 1 / str 1-3 → combined 1-3 (str
        //     receiver is a scalar, never "provably container" here, so the
        //     wider str arity is what the range must admit) ---
        "count" => ca(1, Some(3), &[List, Tuple]),
        "index" => ca(1, Some(3), &[List, Tuple]),
        _ => return None,
    })
}

/// #490s R-B / r1: the runtime TWIN of each `Rename` fast path. A rename
/// (`s.upper()` → `s.toUpperCase()`) fires ONLY for the canonical call shape
/// (exactly `argc` positional args, no keyword, no `*`/`**`) on a receiver
/// provably of `receiver` kind; every other shape or receiver goes to
/// `helper` — a method twin built by the runtime's builtin-method authority
/// (`__pyMethTwin`), which binds a builtin receiver exactly and forwards the
/// EXACT arguments to any other receiver's own method.
///
/// A name may be a `Rename` ONLY when the JS member is VALUE-IDENTICAL to
/// the CPython method on the provable receiver — same result, same return
/// value, no mutation difference ([`VALUE_IDENTICAL_RENAMES`]). `reverse`
/// (JS returns the array; CPython None) and `add` (JS returns the Set;
/// frozenset has no add) are therefore plain `Runtime` twins.
#[derive(Debug, Clone, Copy)]
pub struct RenameTwin {
    pub helper: &'static str,
    pub argc: usize,
    pub receiver: ReceiverKind,
}

/// The only method names whose JS rename is value-identical to CPython on a
/// provably-matching receiver. Pinned by `renames_are_value_identical`.
/// A.4-U (R-U-L4): EMPTY. `lower`/`upper` were the last two; the host's
/// `toLowerCase`/`toUpperCase` read the engine's own Unicode version (D-S8),
/// so they are Runtime twins on the pinned tables now.
pub const VALUE_IDENTICAL_RENAMES: &[&str] = &[];

pub fn rename_twin(name: &str) -> Option<RenameTwin> {
    const fn t(helper: &'static str, argc: usize, receiver: ReceiverKind) -> RenameTwin {
        RenameTwin {
            helper,
            argc,
            receiver,
        }
    }
    // A.4-U (R-U-L4): no value-identical rename remains (VALUE_IDENTICAL_RENAMES).
    let _ = (name, t);
    None
}

/// #490s r1: the runtime twin helper a value-position read `recv.<name>`
/// may bind to (`pyBoundMethod` resolves a builtin receiver's method through
/// the runtime's twin registry; the inline runtime must carry that twin).
pub fn twin_helper(name: &str) -> Option<&'static str> {
    if let Some(t) = rename_twin(name) {
        return Some(t.helper);
    }
    match lookup(name)?.strategy {
        Strategy::Runtime(h) => Some(h),
        Strategy::Hybrid { runtime, .. } => Some(runtime),
        _ => None,
    }
}

/// #490s R-B: method names whose JS namesake on a BUILTIN container
/// (`Array.prototype.reverse/pop`, `Set.prototype.add/clear`, the Map-backed
/// dict's `get/keys/values/clear`) silently IGNORES extra arguments. When
/// the F2 arity backstop sends such a call verbatim (arity impossible for the
/// Python method), the codegen emits `__pyMethArity(recv, name, [args])`:
/// a builtin container receiver raises CPython's TypeError through the ONE
/// binder; any other receiver's own method runs with the exact arguments.
/// (`sort` is NOT here: a positional `xs.sort(cmp)` keeps the WB-3 verbatim
/// Array.sort comparator divert -- a non-function argument raises the
/// engine's TypeError, loud.)
/// jsc1 R1: since the #572 wording sweep EVERY impossible-arity site takes the `__pyMethArity`
/// arm (the emitter no longer consults this list); it stays as the documented set of names whose
/// JS namesake silently ignored extras before #490s R-B.
pub const NATIVE_ARG_IGNORING: &[&str] =
    &["reverse", "pop", "add", "clear", "get", "keys", "values"];

/// Spec 29-09-26-lib-js-branded-repr R3: the check-once FAST ENTRY for a
/// runtime twin `helper` called with `argc` plain positional arguments (a
/// CANONICAL shape — the caller checks: no keyword, no `*`/`**`). Returns
/// `helper$argc` (or the variadic `helper$v`) when the generated table
/// (`fast_entries.rs`, built FROM the runtime authority) lists it; `None`
/// means the generic twin.
pub fn fast_entry(helper: &str, argc: usize) -> Option<String> {
    let (_, arities, variadic) = crate::fast_entries::FAST_ENTRIES
        .iter()
        .find(|(h, _, _)| *h == helper)?;
    if arities.iter().any(|&a| a as usize == argc) {
        Some(fast_entry_name(helper, argc))
    } else if *variadic {
        Some(variadic_entry_name(helper))
    } else {
        None
    }
}

/// THE spelling of a twin's positional fast entry `helper$k` (shared by [`fast_entry`] and
/// [`entry_symbols`], so the emitter and the import manifest cannot disagree).
fn fast_entry_name(helper: &str, argc: usize) -> String {
    format!("{helper}${argc}")
}

/// THE spelling of a twin's variadic fast entry `helper$v`.
fn variadic_entry_name(helper: &str) -> String {
    format!("{helper}$v")
}

/// THE spelling of a twin's keyword entry `helper$K`.
fn kw_entry_name(helper: &str) -> String {
    format!("{helper}$K")
}

/// RELPREP2 (item 5): EVERY entry name the emitter can import from the generated tables
/// (`fast_entries.rs`, generated FROM the runtime by `runtime/scripts/gen_fast_entries.mjs`): `helper$k` for each
/// listed arity, `helper$v` for a variadic twin, `helper$K` for a keyword entry. DERIVED, never hand-listed: the
/// runtime-import manifest check (`emit::is_emittable_runtime_symbol`) reads it, and the node export-surface test
/// binds it to BOTH package entry points. Sorted, deduplicated, computed once.
pub fn entry_symbols() -> &'static [&'static str] {
    static NAMES: std::sync::OnceLock<Vec<&'static str>> = std::sync::OnceLock::new();
    NAMES.get_or_init(|| {
        let mut set = std::collections::BTreeSet::new();
        for (h, arities, variadic) in crate::fast_entries::FAST_ENTRIES {
            for &a in *arities {
                set.insert(fast_entry_name(h, a as usize));
            }
            if *variadic {
                set.insert(variadic_entry_name(h));
            }
        }
        for h in crate::fast_entries::KW_ENTRIES {
            set.insert(kw_entry_name(h));
        }
        set.into_iter()
            .map(|n| &*Box::leak(n.into_boxed_str()))
            .collect()
    })
}

/// V5 (keyword-shaped calls): the twin's `helper$K` entry, when the generated
/// table lists one. The caller checks the shape: plain `name=value` keywords
/// only, no `*`/`**`; the entry binds through the runtime's ONE binder (a
/// plan computed once per shape), so every binding error stays CPython's.
pub fn kw_entry(helper: &str) -> Option<String> {
    crate::fast_entries::KW_ENTRIES
        .iter()
        .find(|h| **h == helper)
        .map(|h| kw_entry_name(h))
}

/// Look up an entry by Python method name. O(N) linear scan over a small
/// static table — N ≈ 80, fast enough that hashing isn't worth the
/// dependency or constant-time overhead of a perfect hash.
///
/// Returns the *first* matching entry. Names that appear with multiple
/// receivers (e.g., `count` on str/list/tuple) are catalogued under
/// `ReceiverKind::Multi` with one row that delegates dispatch to a
/// runtime helper that sniffs the receiver shape at runtime. So the
/// "first match" lookup never gives the wrong answer.
pub fn lookup(name: &str) -> Option<&'static Entry> {
    TABLE.iter().find(|e| e.name == name)
}

/// Iterate the catalog. Used by tests + diagnostic tooling.
pub fn iter() -> impl Iterator<Item = &'static Entry> {
    TABLE.iter()
}

#[cfg(test)]
mod twin_authority_tests {
    use super::*;

    /// RELPREP2 (item 5): every LITERAL `need_runtime("...")` in this crate's source is an emittable runtime
    /// symbol -- a STRUCTURAL check that runs in a release build too (the `need_runtime` debug assert only
    /// fires in a debug build, on the paths a test happens to drive; `__pyNewDict`, `__pyDictBrandScan` and
    /// `__pyDictBrandKeys` were emitted without a manifest row, and only the debug suite saw it). PAIRED CONTROL:
    /// a name outside the manifest is reported, and the scan finds the literals (non-vacuous).
    #[test]
    fn every_literal_need_runtime_is_an_emittable_symbol() {
        let src = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("src");
        let mut lits: Vec<(String, String)> = Vec::new();
        for e in std::fs::read_dir(&src).unwrap() {
            let p = e.unwrap().path();
            if p.extension().and_then(|x| x.to_str()) != Some("rs") {
                continue;
            }
            let text = std::fs::read_to_string(&p).unwrap();
            lits.extend(
                literal_need_runtime_names(&text)
                    .into_iter()
                    .map(|n| (p.display().to_string(), n)),
            );
        }
        assert!(
            lits.len() > 100,
            "the scan found only {} literals (anchor missing)",
            lits.len()
        );
        let missing: Vec<_> = lits
            .iter()
            .filter(|(_, n)| !crate::emit::is_emittable_runtime_symbol(n))
            .collect();
        assert!(
            missing.is_empty(),
            "need_runtime literals outside EMITTABLE_RUNTIME_SYMBOLS: {missing:?}"
        );
        let planted = literal_need_runtime_names("self.need_runtime(\"__pyNotARealHelper\");");
        assert_eq!(planted, vec!["__pyNotARealHelper".to_string()]);
        assert!(
            !crate::emit::is_emittable_runtime_symbol(&planted[0]),
            "control vacuous"
        );
    }

    /// The string literals passed straight to `need_runtime(...)` in a source text (whitespace allowed).
    fn literal_need_runtime_names(text: &str) -> Vec<String> {
        let mut out = Vec::new();
        let mut rest = text;
        while let Some(i) = rest.find("need_runtime(") {
            rest = &rest[i + "need_runtime(".len()..];
            let t = rest.trim_start();
            if let Some(body) = t.strip_prefix('"') {
                if let Some(j) = body.find('"') {
                    let n = &body[..j];
                    // a JS identifier only (skips this scanner's own text: `"..."`, a format fragment)
                    let ident = !n.is_empty()
                        && !n.starts_with(|c: char| c.is_ascii_digit())
                        && n.chars()
                            .all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '$');
                    if ident {
                        out.push(n.to_string());
                    }
                }
            }
        }
        out
    }

    /// RELPREP2 (item 5): every entry name the emitter can build from the generated tables is an emittable
    /// runtime symbol, through the DERIVED set. PAIRED CONTROL: the hand-kept manifest alone (the pre-fix
    /// `need_runtime` check) rejects `pyListSort$0`, the symbol the debug suite panicked on; an arity the table
    /// does not list is rejected by both.
    #[test]
    fn derived_entry_symbols_cover_every_entry_the_emitter_builds() {
        let mut n = 0;
        for (h, arities, variadic) in crate::fast_entries::FAST_ENTRIES {
            for &a in *arities {
                let name = fast_entry(h, a as usize).expect("listed arity");
                assert!(crate::emit::is_emittable_runtime_symbol(&name), "{name}");
                n += 1;
            }
            if *variadic {
                let name = fast_entry(h, 99).expect("variadic");
                assert!(crate::emit::is_emittable_runtime_symbol(&name), "{name}");
                n += 1;
            }
        }
        for h in crate::fast_entries::KW_ENTRIES {
            let name = kw_entry(h).expect("kw entry");
            assert!(crate::emit::is_emittable_runtime_symbol(&name), "{name}");
            n += 1;
        }
        assert_eq!(
            n,
            entry_symbols().len(),
            "the derived set is exactly the entries the emitter builds"
        );
        assert!(
            !crate::emit::EMITTABLE_RUNTIME_SYMBOLS.contains(&"pyListSort$0"),
            "control vacuous"
        );
        assert!(crate::emit::is_emittable_runtime_symbol("pyListSort$0"));
        assert!(!crate::emit::is_emittable_runtime_symbol("pyListSort$9"));
    }

    /// #490s r1: a `Rename` is emitted only where the JS member is
    /// value-identical to CPython, and every rename has a runtime twin for
    /// non-canonical shapes / receivers. NEGATIVE CONTROL: re-adding
    /// `Entry::r("reverse", …)` (the pre-r1 row) turns this RED.
    #[test]
    fn renames_are_value_identical() {
        for e in iter() {
            if let Strategy::Rename(_) = e.strategy {
                assert!(
                    VALUE_IDENTICAL_RENAMES.contains(&e.name),
                    "`{}` is a Rename but its JS member is not value-identical to CPython \
                     (return value / mutation) — lower it to its runtime twin instead",
                    e.name
                );
                assert!(
                    rename_twin(e.name).is_some(),
                    "rename `{}` has no runtime twin",
                    e.name
                );
            }
        }
        for n in VALUE_IDENTICAL_RENAMES {
            assert!(
                matches!(lookup(n).map(|e| e.strategy), Some(Strategy::Rename(_))),
                "VALUE_IDENTICAL_RENAMES lists `{n}` but the table does not rename it"
            );
        }
    }
}
