//! WB-20 root fix — the inline-vs-package runtime PARITY GATE.
//!
//! `pyths run`/`bundle`/`test` embed an INLINE runtime assembled in emit.rs;
//! `pyths compile` imports the PACKAGE runtime (runtime/src/*.js). Fixes
//! repeatedly landed in one copy only (WB-20's pyDictGet MobX read landed in
//! the package but not inline; pyContains had the same un-fixed sibling;
//! earlier: pyFormatSpec, the exception classes, popitem, …). This gate
//! closes the CLASS three ways:
//!
//!   A. FREEZE — the set of hand-inlined helpers that shadow a package
//!      top-level name is frozen. A NEW hand-inline of a package name fails
//!      this test: new shared helpers MUST flow through the #170 extraction
//!      (`append_extracted_helpers`), which copies the canonical package
//!      source verbatim — identical by construction. The migrated names
//!      (pyDictGet/pyContains/pyUpdate/pyDictItems/pyDictSetdefault/pyClear/
//!      pyCopy/__pyEffect/pySetItem/pyDelItem/…, see MIGRATED_TO_EXTRACTION)
//!      must STAY extracted.
//!
//!   B. BEHAVIORAL BATTERY — every drift-prone frozen helper runs a battery
//!      of real invocations under BOTH runtimes in one node process; any
//!      outcome difference (value, error kind, mutation) fails. Reintroduced
//!      drift in a battery-covered helper can no longer ship silently.
//!
//!      BATTERY-COVERAGE RULE (0.2.2 hold blocker 2): when a fix changes a
//!      helper's behavior, the battery MUST cover the cases the fix changed —
//!      ERROR paths and KINDS included, not just happy paths. The pyDelItem/
//!      pySetItem drift (1b28bae5 fixed error kinds in the package only; the
//!      stale inline copy shipped IndexError-for-TypeError and a SILENT tuple
//!      splice) sailed through a GREEN battery because its entries exercised
//!      only happy paths. "Drift can't recur silently" holds only if the
//!      battery discriminates the drift. Concretely:
//!        * every battery entry should probe each shape-dispatch branch AND
//!          the error kind each branch raises (`t()` serializes error NAMES,
//!          so a wrong-kind regression fails the diff);
//!        * every helper in MIGRATED_TO_EXTRACTION must HAVE a battery entry
//!          (enforced by `migrated_helpers_have_battery_entries` below) — the
//!          entry pins package behavior itself, so a package-side regression
//!          is caught even though inline == package by construction.
//!
//!   C. WB-20 ABSOLUTE SEMANTICS — pyDictGet and pyContains must fire a host
//!      read-trap (`get`) even for a MISSING key, in BOTH runtimes (the MobX
//!      observable-tracking contract). Asserted absolutely, not just parity.
//!
//! Behavioral parts skip when node is unavailable; the freeze (A) is pure
//! Rust and always runs.

use std::collections::BTreeSet;
use std::process::Command;

// ─────────────────────────────────────────────────────────────────────────────
// Shared parsing: top-level declaration names, the same line-based rule as
// emit.rs's package_runtime_slices (column-0 `[export] [async] function/
// class/const/let NAME`).
// ─────────────────────────────────────────────────────────────────────────────

fn decl_names(src: &str) -> BTreeSet<String> {
    let mut out = BTreeSet::new();
    for line in src.lines() {
        let mut rest = line;
        if let Some(r) = rest.strip_prefix("export ") {
            rest = r;
        }
        if let Some(r) = rest.strip_prefix("async ") {
            rest = r;
        }
        for kw in ["function*", "function", "class", "const", "let"] {
            if let Some(r) = rest.strip_prefix(kw) {
                let name: String = r
                    .trim_start()
                    .chars()
                    .take_while(|c| c.is_ascii_alphanumeric() || *c == '_' || *c == '$')
                    .collect();
                if !name.is_empty() {
                    out.insert(name);
                }
                break;
            }
        }
    }
    out
}

/// relfix2 (M1a): how many times `src` DECLARES exactly the identifier that `decl` (a `"<keyword> <name>"`
/// pair such as `"const __pyF"`) names. A plain substring count also counts every LONGER identifier that
/// starts with the name (`const __pyFloatBoxRegistry` counted as a second `const __pyF`, W1 r11), and
/// a keyword glued to a preceding identifier. A match is counted only when the characters on both sides
/// are not identifier characters, so the count is of the declaration, not of the spelling.
fn decl_count(src: &str, decl: &str) -> usize {
    let ident = |c: char| c.is_ascii_alphanumeric() || c == '_' || c == '$';
    src.match_indices(decl)
        .filter(|(i, m)| {
            let before = src[..*i].chars().next_back();
            let after = src[i + m.len()..].chars().next();
            !before.is_some_and(ident) && !after.is_some_and(ident)
        })
        .count()
}

#[test]
fn decl_count_counts_the_declaration_not_the_prefix() {
    // the W1 r11 shape: two longer identifiers share the prefix; one real declaration
    let w1 = "export const __pyF = (v) => v;\nconst __pyFloatBoxRegistry = 1;\nconst __pyFloatBoxHas = 2;\n";
    assert_eq!(
        w1.matches("const __pyF").count(),
        3,
        "the substring count the test used"
    );
    assert_eq!(decl_count(w1, "const __pyF"), 1);
    // a second REAL declaration is still counted (the drift the authority test exists to catch)
    assert_eq!(
        decl_count(&format!("{w1}const __pyF=(v)=>v;\n"), "const __pyF"),
        2
    );
    assert_eq!(
        decl_count(
            "function __intBin(a, b) {}\nfunction __intBin2() {}",
            "function __intBin"
        ),
        1
    );
    assert_eq!(decl_count("xconst __pyF = 1;", "const __pyF"), 0);
    assert_eq!(decl_count("", "const __pyF"), 0);
}

const EXTRACTION_MARKER: &str = "// --- Extracted from package runtime (#170 fallback) ---";

fn full_inline_runtime() -> String {
    pyths_codegen_js::inline_runtime_for_test(pyths_codegen_js::EMITTABLE_RUNTIME_SYMBOLS)
}

fn package_source() -> String {
    let mut pkg = String::new();
    for s in [
        include_str!("../../../runtime/src/runtime.js"),
        include_str!("../../../runtime/src/operators.js"),
        include_str!("../../../runtime/src/types.js"),
        include_str!("../../../runtime/src/classes.js"),
    ] {
        pkg.push_str(s);
        pkg.push('\n');
    }
    pkg
}

// ─────────────────────────────────────────────────────────────────────────────
// A. The freeze. Sorted; snapshot as of the WB-20 gate landing. Shrinking it
// (migrating a helper to extraction) is ALWAYS welcome — delete the name
// here. GROWING it is the drift class this gate exists to prevent: hand-
// inlining a package helper requires (1) a reason extraction cannot serve,
// (2) a battery entry below, (3) adding the name here.
// ─────────────────────────────────────────────────────────────────────────────

const FROZEN_HAND_INLINED: &[&str] = &[
    "__arithNumOk",
    // E2 (#466): the binary-op operand-type authority + the replication-
    // count rule are hand-inlined for the same reason as the rest of the
    // arith family (self-contained plain-Error construction via
    // __arithTypeErr instead of the package exception classes); their
    // battery entries below compare full error MESSAGES, not just kinds.
    // (__arithNoneGuard was deleted in both copies — subsumed by
    // __binOpTypeError's generic branch.)
    "__binOpTypeError",
    "__bitIntOk",
    "__boolNum",
    "__fits32",
    "__fixedHalfEven",
    "__intBin",
    "__isFloat",
    "__mulRepCount",
    "__norm",
    "__numeric",
    // #469: __opTypeName (operators.js) and the inline __bitTypeName were
    // DELETED — both were incomplete copies of the type-name computation
    // (no function/class/plain-object arms → leaked 'Function'/'Object';
    // no __pyfloat__ arm → leaked 'PyFloat'). Every operand/bit message now
    // routes through __pyTypeName, extracted from the canonical runtime.js
    // (see MIGRATED_TO_EXTRACTION).
    "__pyPropKey",
    "__reqArithNum",
    "__reqBitInt",
    "__reqNum",
    "__toBig",
    "pyAdd",
    "pyBitAnd",
    "pyBitNot",
    "pyBitOr",
    "pyBitXor",
    "pyDiv",
    "pyDivmod",
    "pyFloorDiv",
    "pyMod",
    "pyMul",
    "pySub",
    "pyTuple",
];

/// Names whose hand-inlined copies were DELETED in favor of #170 extraction —
/// they must never re-appear in the hand region.
const MIGRATED_TO_EXTRACTION: &[&str] = &[
    // jsc1 R1: the hand pyTupleOf spread its argument raw (`tuple(1)`: the engine's "iterable is not
    // iterable" under `pyths run`, CPython's "'int' object is not iterable" in the package).
    "pyTupleOf",
    // #530 r3: the complex value class -- its hand copy drifted twice (binary dunders answering
    // `undefined` for a foreign operand: `[1] * 1j` a silent None; an integral part past 1e16
    // repr'd as integer digits). `__toComplex` / `__complexRepr` / `__complexFmtPart` extract as
    // its dependencies (package-internal: no battery key of their own).
    "PyComplex",
    "pyComplex",
    // #534 C6 (J12): the hand pyPow (a host `**` on Numbers) was DELETED; pyPow extracts with THE D5p guard
    // source `__crmPow` and the correctly rounded value source (requirements §4.10).
    "pyPow",
    // 609c M2 (I10): THE key authority (PyDict / __pyKey / __encodeTupleKey / __encodeFrozenKey and
    // the object-id table) gained arms 2-4 and CPython 3.14's unhashable-key wording; its hand
    // copy would have been a second key authority.
    "PyDict",
    // A.11 M batch: the cooperative-MRO object model -- its hand copy drifted
    // three times in one batch (R23 forwarders, C11 __pyClassCall, R2 tuple __mro__).
    "PyObject",
    "__pyC3",
    "__pyClass",
    "__pyClassAttr",
    "__pyClassCall",
    "__pyIsInstance",
    "__pySuper",
    "pyProperty",
    // #490s: the dict-view receiver classifier (R-A) and the plain-dict
    // insertion-order shadow (R-D) live in the canonical copies only.
    "pyDictKeys",
    "pyDictValues",
    "__pyDictWrite",
    "__pyOwnKeys",
    "pyDictPopitem", // #490 R2: direct popitem call → __pyFwd (canonical)
    // Bytes-completeness root fix: the hand-inlined pyBool had no bytes/
    // bytearray branch (#457 stayed broken under `pyths run` after the
    // package fix) -- truthiness and its four dependents now extract from
    // the canonical types.js.
    "pyBool",
    "pyAnd",
    "pyOr",
    "pyAny",
    "pyAll",
    // A.11 C9 r1-B1: the two iteration authorities gained the shared
    // `__pyIsPlainDict` gate (a user instance is NOT a dict); the hand
    // copies' `typeof x === "object"` arm would have kept spreading its
    // attribute names under `pyths run`. Extraction pulls the canonical pair
    // plus the predicate.
    "pyForIter",
    "pySeq",
    "__pyEffect",
    "pyDelItem",
    "pyPop",
    "pySetItem",
    "__pyEffectArgs",
    "pyClear",
    "pyContains",
    "pyCopy",
    "pyDictGet",
    "pyDictItems",
    "pyDictSetdefault",
    "pyFormatSpec",
    // bigint review r1 S3: the hand copy kept `Number(x)` (an int past the double range
    // formatted as 'inf' under `pyths run`); the canonical pyFixed converts through __reqNum.
    "pyFixed",
    "pyUpdate",
    // #469: THE ONE type-name source. Already extracted for the #467 sites
    // (pySeq/pyGetItem/pyLen/…); now ALSO the operand (+) and bit (&, ~)
    // message paths reference it — the incomplete __opTypeName/__bitTypeName
    // copies were deleted, so a hand copy re-appearing would re-open the
    // three-computers divergence.
    "__pyTypeName",
    // E7/F7: the hand-inlined pyChr lacked the receiver-type guard
    // (chr('a') raised ValueError where CPython raises TypeError "'str'
    // object cannot be interpreted as an integer") — migrated to the
    // canonical runtime/src/runtime.js pyChr with its deps.
    "pyChr",
    // F6 (v0.2.4): the hand-inlined pyRound kept the scale-multiply ndigits
    // path after the package moved to exact decimal rounding
    // (__pyRoundDecimal) — inline `pyths run` would have silently mis-rounded
    // (round(0.05, 1) → 0.0). pyRound + __roundBigNeg (+ the new
    // __pyRoundDecimal) now extract from the canonical runtime.js.
    "pyRound",
    "__roundBigNeg",
    // E3: the text-authority family was de-inlined — the hand mirrors had
    // drifted (stale parseFormatSpec grammar with silent-no-op invalid
    // specs; pyRepr without the __reprSeen self-reference guard, the
    // titlecase/casefold tables, or the new string-spec validation). All
    // six now extract from the canonical runtime/src with transitive deps
    // (__specPad, __ucdPrintable (ucd.js), __pyObjAddr, the generated
    // Unicode tables).
    "pyFormatFloat",
    "pyRepr",
    "pyStr",
    "pyPrint",
    "pyFormatDynamic",
    "parseFormatSpec",
    // (their non-exported deps — __ucdPrintable/__pyObjAddr/
    // __pyAddrMap/__pyAddrNext/__specPad and the generated Unicode tables —
    // extract transitively and are deliberately not listed: the battery
    // resolves entries against the package EXPORT surface; the freeze scan
    // catches any re-appearing hand copy.)
    // F1/F3/F4 (v0.2.4): the compare family (pyLt/pyLe/pyGt/pyGe — plus
    // their non-exported deps __seqLt/__setLe/__bytesLt/__cmpTypeGuard),
    // the unary family (pyNeg/pyAbs), the int()/float() conversions, and
    // pySorted were de-inlined: their hand copies had drifted (no cross-type
    // TypeError guard, no bytes ordering, no unary guard, no int()/float()
    // receiver guard, pySorted's local raw-`<` comparator), so inline
    // `pyths run` kept every silent-wrong coercion the package fixed
    // (1 < 'a' → False, -'a' → NaN, int(None) → 0, sorted([1,'a']) no-raise).
    "pyLt",
    "pyLe",
    "pyGt",
    "pyGe",
    "pyNeg",
    "pyAbs",
    "pyInt",
    "pyFloat",
    "pySorted",
    // F1-r2 (v0.2.4): __seqLt (with __setLe/__bytesLt/__cmpTypeGuard) is a
    // NON-EXPORTED dep of the compare family — it extracts transitively and
    // is deliberately NOT listed here: the battery harness resolves entries
    // against the package's EXPORT surface, and the freeze test already
    // catches a re-appearing hand copy via the package decl-name scan. Its
    // behavior (same-kind lexicographic order + the r2 list-vs-tuple
    // TypeError) is pinned through the pyLt/pyLe/pyGt/pyGe entries.
    // #490 B3 (independent review): the hand copies of these had not taken
    // the #490/#483 binding guards (arity / marked-carrier keywords / the ONE
    // `**` entries authority) — `pyths run` diverged from compile. Deleted;
    // extraction makes inline == package by construction.
    "pyDictMerge",
    "pyEnumerate",
    "pyLen",
    "pyRange",
    "pySum",
    "pyZip",
    // A.11 batch-2 r1 B5: the hand copy of pyGetItem had not taken the R11
    // arms (bytes negative / out-of-range / float index, the compiled-instance
    // TypeError, the 3.12+ slice-key dict arm) — `pyths run` returned None /
    // 98 where `pyths compile` raised. Deleted; extraction makes the two
    // shipping paths one definition. The battery entry below pins every arm
    // the review listed (T13), so a re-appearing hand copy fails on content
    // as well as on the freeze scan.
    "pyGetItem",
    // 609a: the hand copy of pyOrd had no bytes arm (`ord(b"a")` raised) and
    // the wrong non-str text; deleted, extraction makes it the package's.
    "pyOrd",
    // 609a: the builtin iterator OBJECTS (boundary:builtin-iterator-as-value
    // lift). The hand copies were eager arrays / raw JS iterators (no type
    // identity, no laziness); the battery entries pin laziness, one-shot
    // exhaustion, the CPython type names and the error texts.
    "pyIter",
    "pyMap",
    "pyNext",
    "pyReversed",
];

#[test]
fn freeze_no_new_hand_inlined_package_helpers() {
    let rt = full_inline_runtime();
    let hand = rt
        .split(EXTRACTION_MARKER)
        .next()
        .expect("inline runtime text");
    let hand_names = decl_names(hand);
    let pkg_names = decl_names(&package_source());
    let shared: BTreeSet<&str> = hand_names
        .intersection(&pkg_names)
        .map(|s| s.as_str())
        .collect();
    let frozen: BTreeSet<&str> = FROZEN_HAND_INLINED.iter().copied().collect();

    let new_names: Vec<&&str> = shared.difference(&frozen).collect();
    assert!(
        new_names.is_empty(),
        "NEW hand-inlined copies of package runtime helpers: {new_names:?}.\n\
         This is the inline-drift class (WB-20). Do NOT hand-inline a package \
         helper — delete the inline copy and let the #170 extraction \
         (append_extracted_helpers) pull the canonical package source. If a \
         hand-inline is truly unavoidable, add a behavioral battery entry in \
         inline_runtime_parity.rs AND extend FROZEN_HAND_INLINED."
    );
    let gone: Vec<&&str> = frozen.difference(&shared).collect();
    assert!(
        gone.is_empty(),
        "frozen hand-inlined helpers no longer found in the hand region: \
         {gone:?}. If migrated to extraction (good!), remove them from \
         FROZEN_HAND_INLINED and add them to MIGRATED_TO_EXTRACTION."
    );
}

/// #477: a DUPLICATE battery key silently shadows the earlier (richer)
/// entry — JS object literals keep the last one. Coverage then shrinks with
/// no signal. Assert key uniqueness so a duplicate fails loud.
#[test]
fn test_battery_keys_are_unique() {
    let names = battery_entry_names();
    let mut seen = BTreeSet::new();
    let dupes: Vec<&&str> = names.iter().filter(|n| !seen.insert(**n)).collect();
    assert!(
        dupes.is_empty(),
        "duplicate battery keys (the later entry silently SHADOWS the          earlier one — #477): {dupes:?}"
    );
}

fn battery_entry_names() -> Vec<&'static str> {
    let mut names: Vec<&str> = Vec::new();
    for line in BATTERY_JS.lines() {
        let l = line.trim_start();
        if let Some(colon) = l.find(": (H) =>") {
            names.push(&l[..colon]);
        }
    }
    names
}

/// Battery-coverage rule (0.2.2 hold blocker 2): every helper migrated to
/// #170 extraction must keep a behavioral battery entry. Inline == package by
/// construction for these, so the entry's job is to PIN the package behavior
/// (a package-side regression fails the diff against the recorded shape of
/// the other runtime the moment they diverge again — e.g. if a helper is ever
/// hand-inlined anew, the entry immediately discriminates drift). Migrating a
/// helper without battery coverage re-opens the hole this gate closed.
#[test]
fn migrated_helpers_have_battery_entries() {
    let names = battery_entry_names();
    for name in MIGRATED_TO_EXTRACTION {
        assert!(
            names.contains(name),
            "`{name}` was migrated to #170 extraction but has NO behavioral \
             battery entry in BATTERY_JS. Add one covering each dispatch \
             branch and the error KIND it raises (battery-coverage rule)."
        );
    }
}

#[test]
fn migrated_helpers_stay_extracted() {
    let rt = full_inline_runtime();
    let hand = rt
        .split(EXTRACTION_MARKER)
        .next()
        .expect("inline runtime text");
    let hand_names = decl_names(hand);
    let full_names = decl_names(&rt);
    for name in MIGRATED_TO_EXTRACTION {
        assert!(
            !hand_names.contains(*name),
            "`{name}` has a hand-inlined copy again — it was migrated to \
             #170 extraction exactly because its hand copy drifted (WB-20 \
             family). Delete the hand copy."
        );
        assert!(
            full_names.contains(*name),
            "`{name}` is missing from the full inline runtime — extraction \
             failed to pull it from the package sources."
        );
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// Numeric value-boundary SINGLE-AUTHORITY freeze (#460/#461/#464, #38).
// The 4-form × op behavioral matrix lives in
// runtime/src/numeric_boundary.test.mjs; this test pins the STRUCTURAL
// invariant behind it: int/float classification, safe-range promotion, and
// float box/unbox are each defined in exactly ONE place per runtime copy,
// with the same classifier semantics, and no stdlib module re-decides
// representation with a local coercion copy (the #461 "Cannot mix BigInt"
// class was exactly such copies in stdlib/math.js).
// ─────────────────────────────────────────────────────────────────────────────

#[test]
fn numeric_boundary_single_authority() {
    // 1. Exactly one definition of each authority helper in the package
    //    runtime (they all live in operators.js).
    let pkg = package_source();
    for (pat, what) in [
        ("const __isFloat", "int/float classifier"),
        ("function __intBin", "exact-int promotion"),
        // `const __pyF ` with the trailing space: the bare prefix also counted `__pyFloatBoxRegistry` /
        // `__pyFloatBoxHas` (3 on main at 7608f42e, where this test is RED for that reason alone).
        ("const __pyF ", "float box rule"),
        ("const __pyJs", "native-sink unbox rule"),
        ("const __reqNum", "int→float coercion"),
        ("const __norm", "BigInt demotion"),
        ("const __intTrueDiv", "int true division (I4)"),
        (
            "const __INT_MAX_STR_DIGITS",
            "the int<->str digit-limit cell (I6)",
        ),
        (
            "function __pyIntTextLimit",
            "the text->int digit-limit check (I6)",
        ),
    ] {
        let n = decl_count(&pkg, pat);
        assert_eq!(
            n, 1,
            "the package runtime must define the {what} (`{pat}`) exactly \
             once — found {n}. A second copy is the drift class the \
             value-boundary authority (#38) exists to prevent."
        );
    }
    // The classifier is the AUTHORITY form: brand OR non-integer Number.
    // (The pre-fix `!Number.isSafeInteger` form classified inbound unsafe
    // integer Numbers as float and rounded them — #464.)
    assert!(
        pkg.contains("(typeof x === \"number\" && !Number.isInteger(x))"),
        "package __isFloat lost the authority classifier form"
    );

    // 2. The inline mirror carries the SAME single authority.
    let rt = full_inline_runtime();
    assert_eq!(
        decl_count(&rt, "const __isFloat"),
        1,
        "inline runtime must define __isFloat exactly once"
    );
    assert_eq!(
        decl_count(&rt, "function __intBin"),
        1,
        "inline runtime must define __intBin exactly once"
    );
    assert!(
        rt.contains("(typeof x === \"number\" && !Number.isInteger(x))"),
        "inline __isFloat drifted from the authority classifier form"
    );
    assert!(
        rt.contains("Number.isSafeInteger(a) && Number.isSafeInteger(b)"),
        "inline __intBin lost the unsafe-operand promotion (#460/#464)"
    );
    // I4 (spec 15-10-26-lib-bigint-completion): the inline arith mirror's pyDiv reaches THE ONE
    // int-true-division authority, extracted verbatim (never a hand copy), and both copies keep
    // native `/` for two Numbers: the BigInt guard is the only way into the authority (V-B10 (i)).
    assert_eq!(
        decl_count(&rt, "const __intTrueDiv"),
        1,
        "inline runtime must define __intTrueDiv exactly once (extracted from operators.js)"
    );
    let guard = "if ((typeof a === \"bigint\" || typeof b === \"bigint\") && !__isFloat(a) && !__isFloat(b)) {";
    for (label, src) in [("package", pkg.as_str()), ("inline", rt.as_str())] {
        let body = src
            .split("function pyDiv(a, b) {")
            .nth(1)
            .unwrap_or_else(|| panic!("{label} pyDiv not found"));
        let body = &body[..body.find("\n}\n").expect("pyDiv end")];
        let g = body
            .find(guard)
            .unwrap_or_else(|| panic!("{label} pyDiv lost the I4 BigInt guard"));
        let call = body
            .find("__intTrueDiv(")
            .expect("pyDiv calls the authority");
        assert!(
            g < call && body.matches("__intTrueDiv(").count() == 1,
            "{label} pyDiv: the authority must be reached ONLY under the BigInt guard (V-B10 (i))"
        );
    }

    // 3. No stdlib module may carry a local numeric-coercion copy — every
    //    boundary must import the operators.js authority. (`__n` in math.js
    //    was the local copy behind the #461 throws; it is now an import
    //    alias of __reqNum.)
    let stdlib_dir =
        std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../../runtime/src/stdlib");
    let mut scanned = 0usize;
    for entry in std::fs::read_dir(&stdlib_dir).expect("stdlib dir") {
        let path = entry.expect("dir entry").path();
        let name = path.file_name().unwrap().to_string_lossy().to_string();
        if !name.ends_with(".js") || name.ends_with(".test.mjs") {
            continue;
        }
        let src = std::fs::read_to_string(&path).expect("read stdlib file");
        scanned += 1;
        for bad in [
            "Number.isSafeInteger", // classification/promotion is operators.js's job
            "const __isFloat",
            "function __intBin",
            "const __n = (x) => (typeof x === \"bigint\"", // the old local coercion copy
        ] {
            assert!(
                !src.contains(bad),
                "stdlib/{name} contains a local numeric-boundary decision \
                 (`{bad}`) — route through the operators.js authority \
                 (import __reqNum/__toBig/__norm/__pyF or the pyXxx ops) \
                 instead of re-deciding representation locally (#38)."
            );
        }
    }
    assert!(
        scanned >= 10,
        "stdlib scan looks wrong: only {scanned} files"
    );
}

// ─────────────────────────────────────────────────────────────────────────────
// Type-name SINGLE-AUTHORITY freeze (#469) — same pattern as
// numeric_boundary_single_authority above. Three type-name computers used to
// coexist and DISAGREE: __pyTypeName (runtime.js, complete), __opTypeName
// (operators.js + an emit.rs inline mirror — no function/class/plain-object
// arms → leaked 'Function'/'Object'), and the inline __bitTypeName (no
// __pyfloat__ arm → leaked 'PyFloat'). This test pins the STRUCTURAL
// invariant behind the cross-authority behavioral matrix (#469 rows in
// runtime/src/operand_type.test.mjs and the battery below): EXACTLY ONE
// function computes a Python type name, in the package runtime, in the
// emit.rs inline templates, and in the assembled inline runtime — so every
// error-message path agrees by construction and a future value form cannot
// drift between operand/bit/iteration messages.
// One-liner rationale: a single source is what brings the type-name family
// under the two_copy_drift_refuted internal-consistency theorem (it covers
// copies of ONE helper — it only engages once there IS one); this guard
// keeps a third computer from re-opening the gap the Wave-3 meta-review
// found (#469).
// ─────────────────────────────────────────────────────────────────────────────

#[test]
fn type_name_single_authority() {
    let pkg = package_source();
    let emit_src = include_str!("../src/emit.rs");
    let rt = full_inline_runtime();

    // 1. __pyTypeName is defined EXACTLY once in the package runtime, with
    //    the canonical pyType-backed body (not an ad-hoc re-computation).
    assert_eq!(
        decl_count(&pkg, "function __pyTypeName"),
        1,
        "the package runtime must define __pyTypeName (THE type-name source) \
         exactly once"
    );
    assert!(
        pkg.contains("return (t && (t.__name__ || t.name)) || typeof o;"),
        "package __pyTypeName lost its canonical pyType-backed body"
    );

    // 2. No second computer survives or reappears — as a definition — in the
    //    package sources, the emit.rs inline templates, or the assembled
    //    inline runtime. (Substring, not decl_names(): the emit.rs inline JS
    //    lives inside Rust string literals where a definition is not at
    //    column 0 of the Rust file.)
    for name in ["__opTypeName", "__bitTypeName"] {
        for kw in ["function ", "const ", "let ", "var "] {
            let def = format!("{kw}{name}");
            assert!(
                !pkg.contains(&def),
                "`{def}` reappeared in the package runtime — #469 deleted it; \
                 route the message through __pyTypeName instead"
            );
            assert!(
                !emit_src.contains(&def),
                "`{def}` reappeared in emit.rs — #469 deleted the inline \
                 mirror; reference __pyTypeName (extracted on use) instead"
            );
            assert!(
                !rt.contains(&def),
                "`{def}` is defined in the assembled inline runtime — a \
                 second type-name computer is the #469 divergence class"
            );
        }
    }

    // 3. No independent constructor-name fallback logic outside __pyTypeName:
    //    `|| "object"` after a constructor-name read was the discriminating
    //    tail of BOTH deleted copies (the exact code that leaked 'Function'/
    //    'Object'). If a delegator must exist for import-structure reasons it
    //    must be a pass-through to __pyTypeName, never carry this logic.
    for (src, what) in [(pkg.as_str(), "package runtime"), (emit_src, "emit.rs")] {
        assert!(
            !src.contains(r#"(c && (c.__name__ || c.name)) || "object""#),
            "{what} contains an independent constructor-name type-name \
             fallback — the #469 leak pattern; use __pyTypeName"
        );
    }

    // 4. The assembled inline runtime carries EXACTLY one __pyTypeName
    //    definition (the extracted canonical copy) — extraction dedupe holds.
    assert_eq!(
        decl_count(&rt, "function __pyTypeName"),
        1,
        "the assembled inline runtime must define __pyTypeName exactly once \
         (extracted from the canonical runtime.js)"
    );
}

// ─────────────────────────────────────────────────────────────────────────────
// B + C. Behavioral battery under node.
// ─────────────────────────────────────────────────────────────────────────────

/// Battery entries: `NAME: (H) => [outcome, ...]` — executed against the
/// inline helpers and the package helpers; the serialized outcome arrays
/// must match exactly. `t(fn)` runs fn catching Python-kind errors.
const BATTERY_JS: &str = r#"
function ser(v, d = 0) {
    if (d > 4) return "deep";
    if (v === undefined) return "undef";
    if (v === null) return "null";
    const t = typeof v;
    if (t === "number") return Object.is(v, -0) ? "-0" : String(v);
    if (t === "bigint") return v + "n";
    if (t === "string") return JSON.stringify(v);
    if (t === "boolean") return String(v);
    if (t === "function") return "[fn]";
    if (Array.isArray(v)) return (v.__pytuple__ ? "tup[" : "arr[") + v.map((x) => ser(x, d + 1)).join(",") + "]";
    if (v instanceof Map) return "map{" + [...v.entries()].map(([k, x]) => ser(k, d + 1) + ":" + ser(x, d + 1)).join(",") + "}";
    if (v instanceof Set) return "set{" + [...v].map((x) => ser(x, d + 1)).join(",") + "}";
    if (v instanceof Error) return "err(" + v.name + ")";
    if (t === "object") return "obj{" + Object.keys(v).map((k) => k + ":" + ser(v[k], d + 1)).join(",") + "}";
    return String(v);
}
// #490s: an instance whose methods carry compiled-def metadata (what a
// compiled Python class's methods look like to the runtime).
function pyInst(methods) {
    class U {}
    for (const [k, f] of Object.entries(methods)) { f.__pyparams__ = []; U.prototype[k] = f; }
    return new U();
}
function t(f) { try { return ser(f()); } catch (e) { return "throw(" + ((e && e.name) || "Error") + ")"; } }
// #575 (C3): a BRAND-ONLY float box — what the js+wasm glue's __f64Box builds
// (`class __PyFloatW extends Number { get __pyfloat__() }`): the brand, no
// PyFloat dunders. The brand is the one float-box authority.
class __BrandOnly extends Number { get __pyfloat__() { return true; } }
const bo = (v) => new __BrandOnly(v);
// #467: message-inclusive probe — the type-NAME in runtime error messages is
// part of the contract ("'float' object is not iterable", not "'number' …").
// Use for entries whose fix changed the MESSAGE, which name-only t() cannot
// discriminate.
// 609a: an iterator object's CPython TYPE, read through its repr (the address stripped).
function rn(H, v) { return H.pyRepr(v).replace(/ at 0x[0-9a-f]+/, ""); }
function tm(f) { try { return ser(f()); } catch (e) { return "throw(" + ((e && e.name) || "Error") + ": " + ((e && e.message) || "") + ")"; } }
// E2 (#466): message-level probe — operand-type errors must carry the SAME
// CPython message in both runtimes, not just the same kind.
function em(f) { try { return "ok " + ser(f()); } catch (e) { return ((e && e.name) || "Error") + ": " + e.message; } }
// A.11 R2 (#541): the binary special-method protocol every arith/bit helper
// shares -- the method is looked up on the TYPE (an instance attribute of the
// same name does not shadow it), a NotImplemented answer passes to the
// reflected method of the other operand, and both declining is CPython's
// TypeError. Discriminates the inline hand mirror from the package copy.
function __r2(H, op, m, rm) {
    const NI = H.__pyNotImplemented;
    class L { [m]() { return NI; } }
    class R { [rm]() { return "r:" + rm; } }
    class S { [m]() { return "cls"; } }
    const sh = new S(); sh[m] = () => "own";
    class D { [m]() { return NI; } }
    return [t(() => H[op](new L(), new R())), t(() => H[op](sh, 1)), em(() => H[op](new D(), new D()))];
}

const battery = {
    // ---- A.11 R2 (#541) / R19 (#543) protocol primitives (both copies extract them) ----
    // ---- A.11 M batch: the object model (migrated to extraction) ----
    __pyC3: (H) => { const k = (n, mro) => { const c = { name: n }; c.__mro__ = mro ? [c, ...mro] : [c]; return c; };
        const O = k("O"); const A = k("A", [O]); const B = k("B", [O]); const C = { name: "C" };
        const X = k("X", [A, B, O]); const Y = k("Y", [B, A, O]); const Z = { name: "Z" };
        return [tm(() => H.__pyC3(C, [A, B]).map((c) => c.name).join()), tm(() => H.__pyC3(Z, [X, Y]).map((c) => c.name).join())]; },
    __pyClass: (H) => { class K extends H.PyObject { m(a) { return "m" + a; } __iter__() { return [1, 2][Symbol.iterator](); } }
        H.__pyClass(K, []); K.__name__ = "K"; K.prototype.m.__pyparams__ = ["a"]; const k = new K();
        return [ser(K.__mro__.length), ser(!!K.__mro__.__pytuple__), ser(typeof K.m), t(() => K.m(k, 3)), ser(K.m.__qualname__), ser(K.m.__pyparams__), ser([...k]), ser(K.m === K.m)]; },
    __pyClassAttr: (H) => { class K extends H.PyObject {} H.__pyClass(K, []); H.__pyClassAttr(K, "v", 5);
        const p = H.pyProperty(function () { return "got"; }); H.__pyClassAttr(K, "p", p); const k = new K();
        return [ser(k.v), ser(K.v), t(() => { k.v = 9; return [k.v, K.v]; }), ser(k.p), t(() => { k.p = 1; return 0; })]; },
    __pyClassCall: (H) => { class In extends H.PyObject {} H.__pyClass(In, []); class K extends H.PyObject { m(x) { return "m" + x; } }
        H.__pyClass(K, []); K.In = In; K.st = (a) => "st" + a;
        return [t(() => H.__pyClassCall(K, "In", []) instanceof In), t(() => H.__pyClassCall(K, "st", [1])), t(() => H.__pyClassCall(K, "m", [new K(), 2])), t(() => H.__pyClassCall(K, "nope", []))]; },
    __pyIsInstance: (H) => [t(() => H.__pyIsInstance(1, "int")), t(() => H.__pyIsInstance(true, "int")), t(() => H.__pyIsInstance([], "list")),
        t(() => H.__pyIsInstance(H.pyRange(2), "range")), t(() => H.__pyIsInstance(H.pyRange(2), "list")), t(() => H.__pyIsInstance(H.pyTuple(1), "tuple")),
        t(() => H.__pyIsInstance("s", "str")), t(() => H.__pyIsInstance(null, "NoneType")), t(() => H.__pyIsInstance(2.5, "float"))],
    pyProperty: (H) => { const p = H.pyProperty(1, 2, 3, "d"); return [ser(p.__pyproperty__), ser(p.fget), ser(p.doc)]; },
    __pyNotImplemented: (H) => [t(() => H.__pyNotImplemented.__repr__()), t(() => H.pyBool(H.__pyNotImplemented))],
    __pyTypeMeth: (H) => { class K { __add__() { return 1; } } const k = new K(); k.__sub__ = () => 2;
        return [ser(typeof H.__pyTypeMeth(k, "__add__")), ser(H.__pyTypeMeth(k, "__sub__")), ser(H.__pyTypeMeth(5, "__add__")), ser(H.__pyTypeMeth(null, "__eq__")), ser(H.__pyTypeMeth("s", "__eq__"))]; },
    // ---- dict family (the WB-6/WB-20 drift epicenter) ----
    // #490s R-A: a user keys()/values() is FORWARDED (its tuple returned
    // unchanged), a non-dict builtin raises AttributeError, an extra argument
    // on a builtin dict raises TypeError.
    pyDictKeys: (H) => [t(() => H.pyDictKeys({ a: 1, b: 2 })), t(() => H.pyDictKeys(new Map([["x", 1]]))), t(() => H.pyDictKeys(null)),
        t(() => H.pyDictKeys(pyInst({ keys() { return Object.defineProperty(["x", "y"], "__pytuple__", { value: true }); } }))),
        t(() => H.pyDictKeys(new (class { keys() { return ["interop"].values(); } })())),
        t(() => H.pyDictKeys([1, 2])), t(() => H.pyDictKeys("ab")), t(() => H.pyDictKeys({ a: 1 }, 5))],
    pyDictValues: (H) => [t(() => H.pyDictValues({ a: 1 })), t(() => H.pyDictValues(new Map([["x", 9]]))), t(() => H.pyDictValues(null)),
        t(() => H.pyDictValues(pyInst({ values() { return 7; } }))), t(() => H.pyDictValues(new Set([1]))), t(() => H.pyDictValues(new Map(), 1))],
    // #490s R-D: the insertion-order shadow — an array-index key keeps its
    // Python position; update keeps position; delete + re-add moves to end.
    __pyDictWrite: (H) => { const o = { b: 1 }; H.__pyDictWrite(o, "1", 2); H.__pyDictWrite(o, "a", 3); H.__pyDictWrite(o, "b", 9); delete o["1"]; H.__pyDictWrite(o, "1", 4);
        return [ser(H.__pyOwnKeys(o)), ser(o.b), ser(o["1"])]; },
    __pyOwnKeys: (H) => { const o = {}; H.__pyDictWrite(o, "z", 1); H.__pyDictWrite(o, "0", 2); o.native = 3; H.__pyDictWrite(o, "7", 4);
        return [ser(H.__pyOwnKeys(o)), ser(H.__pyOwnKeys({ b: 1, 1: 2 }))]; },
    // #490s R-B: the runtime twins of the Rename fast paths.
    pyStrUpper: (H) => [t(() => H.pyStrUpper("ab")), t(() => H.pyStrUpper("ab", 1)), t(() => H.pyStrUpper(new (class { upper(n) { return "U" + n; } })(), 3)), t(() => H.pyStrUpper(5))],
    pyStrLower: (H) => [t(() => H.pyStrLower("AB")), t(() => H.pyStrLower("AB", 1)), t(() => H.pyStrLower(null))],
    pyListReverse: (H) => { const xs = [1, 2]; return [t(() => H.pyListReverse(xs)), ser(xs), t(() => H.pyListReverse(xs, 1)), ser(xs),
        t(() => H.pyListReverse(Object.defineProperty([1, 2], "__pytuple__", { value: true })))]; },
    pySetAdd: (H) => { const st = new Set([1]); return [t(() => H.pySetAdd(st, 2)), ser(st), t(() => H.pySetAdd(st, 3, 4)), ser(st), t(() => H.pySetAdd([], 1))]; },
    __pyMethArity: (H) => [t(() => H.__pyMethArity([1, 2], "reverse", [1])), t(() => H.__pyMethArity(new Set(), "add", [1, 2])),
        t(() => H.__pyMethArity(new Map(), "get", [1, 2, 3])), t(() => H.__pyMethArity({ reverse(a) { return "own" + a; } }, "reverse", [1])),
        t(() => H.__pyMethArity(Object.defineProperty([1], "__pytuple__", { value: true }), "pop", [1, 2, 3]))],
    pyDictPopitem: (H) => { const d = { a: 1, b: 2 }; return [t(() => H.pyDictPopitem(d)), ser(d), t(() => H.pyDictPopitem({}))]; },
    // #490 B1: `{**m}` over a Map-backed dict AND a mapping object (keys() +
    // __getitem__) — the ONE entries authority shared with `f(**m)`.
    pyDictMerge: (H) => [t(() => H.pyDictMerge({ a: 1 }, { b: 2, a: 3 })), t(() => H.pyDictMerge({}, new Map([["a", 1], ["bc", 2]]))),
        t(() => H.pyDictMerge({}, new (class { keys() { return ["k"]; } __getitem__(k) { return k + "!"; } })())),
        t(() => H.pyDictMerge({}, { keys: 1, __getitem__: 2 }))],
    // pyPop: list/dict happy paths PLUS the receiver-class cases item 3
    // changed — set.pop() is a real method (arbitrary element / empty
    // KeyError / arg TypeError), and None/int/str/bytes receivers raise
    // AttributeError, not the dict-path KeyError.
    pyPop: (H) => {
        const xs = [1, 2, 3]; const d = { k: 9 };
        const out = [t(() => H.pyPop(xs)), ser(xs), t(() => H.pyPop(d, "k")), ser(d), t(() => H.pyPop({}, "nope"))];
        const st = new Set([7, 8]);
        out.push(t(() => H.pyPop(st)), ser(st));            // arbitrary elem removed
        out.push(t(() => H.pyPop(new Set())));               // KeyError (empty)
        out.push(t(() => H.pyPop(new Set([1]), 1)));         // TypeError (arg given)
        out.push(t(() => H.pyPop(null)));                     // AttributeError
        out.push(t(() => H.pyPop(5)));                        // AttributeError
        out.push(t(() => H.pyPop("ab")));                     // AttributeError
        out.push(t(() => H.pyPop(new Uint8Array([65]))));     // AttributeError (bytes)
        out.push(t(() => H.pyPop([], 0)));                    // IndexError (empty list)
        out.push(t(() => H.pyPop([1], 5)));                   // IndexError (oob)
        // bytearray dispatches to its own pop (mutator surface)
        out.push(t(() => { const ba = H.pyBytearrayOf([97, 98]); const v = H.pyPop(ba); return [v, ba.__repr__()]; }));
        out.push(t(() => H.pyPop(H.pyBytearrayOf([97]), 5))); // IndexError (oob)
        return out;
    },
    // #467: tm() probes pin the not-subscriptable MESSAGE type-name.
    pyGetItem: (H) => {
        // A.11 batch-2 r1 B5: the R11 arms the deleted hand copy lacked —
        // message-level (tm) so a wrong KIND or TEXT drifts RED.
        class K { } K.__mro__ = [K]; // a compiled-class instance (own __mro__) without __getitem__
        const d = new H.PyDict(); d.set(H.pySliceOf(1, 2), "sv");
        return [t(() => H.pyGetItem([10, 20, 30], -1)), t(() => H.pyGetItem("abc", -1)), t(() => H.pyGetItem({ k: 1 }, "k")), t(() => H.pyGetItem([1], 5)), tm(() => H.pyGetItem(8.5, 0)), tm(() => H.pyGetItem(7, 0)), tm(() => H.pyGetItem(9007199254740993n, 0)), tm(() => H.pyGetItem(true, 0)),
            tm(() => H.pyGetItem(new K(), 1)),                                   // 'K' object is not subscriptable
            t(() => H.pyGetItem({ __getitem__(k) { return k * 2; } }, 4)),       // user __getitem__
            t(() => H.pyGetItem(H.pyBytesOf([49, 50, 51]), -1)),                 // b'123'[-1] → 51
            tm(() => H.pyGetItem(H.pyBytesOf([49, 50, 51]), 5)),                 // IndexError: index out of range
            tm(() => H.pyGetItem(H.pyBytesOf([49, 50, 51]), 1.5)),               // byte indices must be integers or slices, not float
            tm(() => H.pyGetItem(H.pyBytesOf([49, 50, 51]), "a")),               // … not str
            t(() => H.pyGetItem(H.pyBytearrayOf([1, 2, 3]), -3)),                // bytearray negative index
            tm(() => H.pyGetItem(H.pyBytearrayOf([1, 2, 3]), 9)),                // bytearray index out of range
            t(() => H.pyGetItem([10, 20, 30], H.pySliceOf(1, 3))),               // slice object on a list → pySlice
            t(() => H.pyGetItem("abcd", H.pySliceOf(null, null, -1))),           // slice object on a str
            t(() => H.pyGetItem(d, H.pySliceOf(1, 2))),                          // dict slice key (3.12+, by value)
            tm(() => H.pyGetItem(d, H.pySliceOf(2, 3))),                         // KeyError: slice(2, 3, None)
            tm(() => H.pyGetItem([1], 2n ** 70n)),                               // cannot fit 'int' into an index-sized integer
            tm(() => H.pyGetItem(new H.PyDict(), [1])),                          // unhashable type: 'list'
            tm(() => H.pyGetItem([1, 2], null)),                                 // list indices must be integers or slices, not NoneType
            tm(() => H.pyGetItem(new Set([1]), 0))];                             // 'set' object is not subscriptable
    },
    // pySetItem/pyDelItem: happy paths PLUS the error KINDS the 1b28bae5 fix
    // changed (battery-coverage rule — the pre-fix inline copy raised
    // IndexError for a non-integer list index and SILENTLY SPLICED a tuple;
    // these entries fail on that shape).
    pySetItem: (H) => {
        const d = {}; const xs = [1, 2];
        const out = [t(() => H.pySetItem(d, "a", 1)), ser(d), t(() => H.pySetItem(xs, -1, 9)), ser(xs)];
        // non-integer index TYPE → TypeError (NOT IndexError); message carries the index type
        out.push(t(() => H.pySetItem([1, 2], null, 5)));
        out.push(t(() => H.pySetItem([1, 2], 1.5, 5)));
        out.push(t(() => H.pySetItem([1, 2], "k", 5)));
        // genuinely out-of-range integer stays IndexError
        out.push(t(() => H.pySetItem([1, 2], 99, 5)));
        // tuple is immutable → TypeError, and the tuple must NOT mutate
        const tp = H.pyTuple(1, 2);
        out.push(t(() => H.pySetItem(tp, 0, 9)), ser(tp));
        // None receiver → TypeError
        out.push(t(() => H.pySetItem(null, 0, 1)));
        return out;
    },
    pyDelItem: (H) => {
        const d = { a: 1 }; const xs = [1, 2, 3];
        const out = [t(() => H.pyDelItem(d, "a")), ser(d), t(() => H.pyDelItem(xs, 0)), ser(xs)];
        // non-integer index TYPE → TypeError (NOT "list assignment index out of range")
        out.push(t(() => H.pyDelItem([1, 2], null)));
        out.push(t(() => H.pyDelItem([1, 2], 2.5)));
        out.push(t(() => H.pyDelItem([1, 2], "x")));
        // out-of-range integer stays IndexError
        out.push(t(() => H.pyDelItem([1, 2], 99)));
        // tuple → TypeError AND no silent splice (the pre-fix inline spliced)
        const tp = H.pyTuple(1, 2, 3);
        out.push(t(() => H.pyDelItem(tp, 0)), ser(tp));
        // non-subscriptable / immutable receivers → TypeError (not KeyError)
        out.push(t(() => H.pyDelItem(5, 0)));
        out.push(t(() => H.pyDelItem("ab", 0)));
        out.push(t(() => H.pyDelItem(new Set([1]), 0)));
        out.push(t(() => H.pyDelItem(new Uint8Array([65, 66]), 0)));
        // missing dict key stays KeyError; None receiver → TypeError
        out.push(t(() => H.pyDelItem({}, "missing")));
        out.push(t(() => H.pyDelItem(null, 0)));
        return out;
    },
    // migrated helper (battery-coverage rule): pins package format-spec
    // behavior — float precision, zero-pad width, numeric code on a str.
    pyFormatSpec: (H) => [t(() => H.pyFormatSpec(3.14159, { precision: 2, type: "f" })), t(() => H.pyFormatSpec(42, { width: 6, zero: true, type: "d" })), t(() => H.pyFormatSpec("hi", { type: "f" })), t(() => H.pyFormatSpec(1234, { width: 11, zero: true, grouping: "," })), t(() => H.pyFormatSpec("ab", { align: "=", width: 4 })), t(() => H.pyFormatSpec(255, { grouping: ",", type: "x" })), t(() => H.pyFormatSpec(5, { precision: 2, type: "d" })), t(() => H.pyFormatSpec(true, { width: 6, align: ">" })), t(() => H.pyFormatSpec(null, {})), t(() => H.pyFormatSpec([1], { width: 8 })), t(() => H.pyFormatSpec(10n ** 400n, { type: "e" })), t(() => H.pyFormatSpec(10n ** 20n, { precision: 3, type: "e" }))],
    // bigint review r1 S3 (battery-coverage rule): the migrated .Nf fast path -- half-even,
    // signs, non-finite, a safe BigInt, an int past the double range (OverflowError), a str.
    pyFixed: (H) => [t(() => H.pyFixed(3.14159, 2)), t(() => H.pyFixed(0.125, 2)), t(() => H.pyFixed(-2.5, 0)), t(() => H.pyFixed(-0, 1)), t(() => H.pyFixed(NaN, 2)), t(() => H.pyFixed(-Infinity, 2)), t(() => H.pyFixed(10n ** 20n, 2)), t(() => H.pyFixed(10n ** 400n, 2)), t(() => H.pyFixed("x", 2))],
    // E3 migrated text-authority family (battery-coverage rule): value,
    // error KIND, and message paths for each.
    pyFormatFloat: (H) => [t(() => H.pyFormatFloat(1)), t(() => H.pyFormatFloat(1e16)), t(() => H.pyFormatFloat(1e17)), t(() => H.pyFormatFloat(5e-7)), t(() => H.pyFormatFloat(-0)), t(() => H.pyFormatFloat(NaN)), t(() => H.pyFormatFloat(Infinity)), t(() => H.pyFormatFloat(0.1)), t(() => H.pyFormatFloat(1e20))],
    pyRepr: (H) => { const xs = [1, "a"]; xs.push(xs); return [t(() => H.pyRepr("a'b\u0007")), t(() => H.pyRepr([1.5, "x"])), t(() => H.pyRepr(xs)), t(() => H.pyRepr(new Map([["k", 1n]]))), t(() => H.pyRepr(null)), t(() => H.pyRepr(true)), t(() => H.pyRepr("\ud800")), t(() => H.pyRepr(1.5)), t(() => H.pyRepr([1, "x", true, null]))]; },
    pyStr: (H) => [t(() => H.pyStr("hi")), t(() => H.pyStr(true)), t(() => H.pyStr(null)), t(() => H.pyStr([1, "a"])), t(() => H.pyStr(new Map())), t(() => H.pyStr(1.5))],
    pyPrint: (H) => { const logs = []; const orig = console.log; console.log = (s) => logs.push(s); try { H.pyPrint(1.5, "x", [1, null]); } finally { console.log = orig; } return [ser(logs)]; },
    // A.11 R12 (hand-inlined object model): `__init__` returning non-None is CPython's TypeError (message-level).
    // (The battery namespace exposes battery KEYS only, so the MRO is stamped by hand — exactly what __pyClass does.)
    PyObject: (H) => { class C1 extends H.PyObject { __init__() { this.x = 1; } } C1.__mro__ = [C1, H.PyObject]; class C3 extends H.PyObject { __init__() { return 10; } } C3.__mro__ = [C3, H.PyObject]; class C4 extends H.PyObject { __init__() { return null; } } C4.__mro__ = [C4, H.PyObject];
        return [t(() => new C1().x), tm(() => new C3()), t(() => new C4() instanceof C4)]; },
    // A.11 R26 (hand-inlined object model): the explicit `super(type, obj)` form validates both arguments (message-level); the cooperative form still chains.
    // `S`/`I` stand in for the interned `str`/`int` type singletons (the `__pytype__` arm of the validation).
    __pySuper: (H) => { class A extends H.PyObject { m() { return "A"; } } A.__mro__ = [A, H.PyObject]; class B extends A { m() { return "B" + H.__pySuper(B, this).m(); } } B.__mro__ = [B, A, H.PyObject];
        const S = function () {}; S.__pytype__ = true; S.__name__ = "str"; const I = function () {}; I.__pytype__ = true; I.__name__ = "int";
        return [t(() => new B().m()), tm(() => H.__pySuper(S, 0)), tm(() => H.__pySuper(S, I)), tm(() => H.__pySuper(0, I)), tm(() => H.__pySuper(A, 0)), t(() => H.__pySuper(A, new B()).m())]; },
    // jsc1 R1: tuple() -- every shape arm (array copy, marked tuple, plain-object dict keys, a Map's keys, a
    // string's code points, a generator, a set) AND the error MESSAGE for a non-iterable (the hand copy
    // spread raw: the engine's "iterable is not iterable").
    pyTupleOf: (H) => [t(() => H.pyTupleOf([1, 2])), t(() => H.pyTupleOf(H.pyTuple(1, 2))), t(() => H.pyTupleOf({a: 1, b: 2})), t(() => H.pyTupleOf(new Map([[1, 2]]))), t(() => H.pyTupleOf("ab")), t(() => H.pyTupleOf(new Set([3]))), t(() => H.pyTupleOf((function* () { yield 9; })())), em(() => H.pyTupleOf(1)), em(() => H.pyTupleOf(null)), em(() => H.pyTupleOf(2.5)), t(() => H.pyTupleOf())],
    pyFormatDynamic: (H) => [t(() => H.pyFormatDynamic(255, '#06x')), t(() => H.pyFormatDynamic(3.5, "q")), t(() => H.pyFormatDynamic("ab", "z")), t(() => H.pyFormatDynamic(-0.0001, "z.1f")), t(() => H.pyFormatDynamic(12345, ".2")), t(() => H.pyFormatDynamic(3.14159, ".2f")), t(() => H.pyFormatDynamic(42, "06d")), t(() => H.pyFormatDynamic("hi", ">5"))],
    parseFormatSpec: (H) => [t(() => JSON.stringify(H.parseFormatSpec('+#010_.3f'))), t(() => JSON.stringify(H.parseFormatSpec("*<8s"))), t(() => H.parseFormatSpec(".x")), t(() => H.parseFormatSpec("qq"))],
    // ---- extracted dict family: pins behavior against the package ----
    pyDictGet: (H) => [t(() => H.pyDictGet({ k: 1 }, "k")), t(() => H.pyDictGet({}, "m", "dflt")), t(() => H.pyDictGet(new Map([["k", 2]]), "k")), t(() => H.pyDictGet(null, "k", "d")),
        // #490s R-A: a user get receives the EXACT args (its default logic
        // runs; a None result is not replaced); non-dict builtins raise
        // AttributeError; a wrong-shape call on a builtin dict raises TypeError.
        t(() => H.pyDictGet(pyInst({ get(k, d = "own") { return d === 5 ? null : "u:" + k + ":" + d; } }), "k", 5)),
        t(() => H.pyDictGet(pyInst({ get(k, d = "own") { return "u:" + k + ":" + d; } }), "k")),
        // a JS-interop get (no Python metadata) keeps the #301 shape
        t(() => H.pyDictGet(new (class { get(k) { return null; } })(), "k", "dflt")),
        t(() => H.pyDictGet("ab", 0)), t(() => H.pyDictGet([1], 0)), t(() => H.pyDictGet({ a: 1 }, "a", 2, 3)), t(() => H.pyDictGet({ a: 1 }))],
    pyDictItems: (H) => {
        const q = Object.create({ items() { return "user items"; } });
        return [t(() => H.pyDictItems({ a: 1 })), t(() => H.pyDictItems(q)), t(() => H.pyDictItems(null))];
    },
    pyDictSetdefault: (H) => { const d = { a: 1 }; return [t(() => H.pyDictSetdefault(d, "b", 2)), ser(d), t(() => H.pyDictSetdefault(d, "a", 99))]; },
    pyUpdate: (H) => {
        const d = {}; const m = new Map(); const s = new Set([1]);
        return [t(() => H.pyUpdate(d, [["k", "v"]])), ser(d),
                t(() => H.pyUpdate(m, [["a", 1]])), ser(m),
                t(() => H.pyUpdate(s, [2, 3])), ser(s),
                t(() => H.pyUpdate({}, [["only-one"]]))];
    },
    pyClear: (H) => {
        const d = { a: 1 }; const xs = [1]; const u = Object.create({ clear() { return "user clear"; } });
        return [t(() => H.pyClear(d)), ser(d), t(() => H.pyClear(xs)), ser(xs), t(() => H.pyClear(u))];
    },
    pyCopy: (H) => { const xs = [1, 2]; const c = H.pyCopy(xs); xs.push(3);
        const o = {}; H.__pyDictWrite(o, "b", 1); H.__pyDictWrite(o, "1", 2);
        return [ser(c), t(() => H.pyCopy({ a: 1 })), t(() => H.pyCopy(5)), t(() => H.pyCopy(xs, 1)),
            t(() => H.pyCopy(Object.defineProperty([1], "__pytuple__", { value: true }))), ser(H.__pyOwnKeys(H.pyCopy(o)))]; },
    pyContains: (H) => [t(() => H.pyContains([1, 2], 2)), t(() => H.pyContains({ k: 1 }, "k")), t(() => H.pyContains("abc", "b")), t(() => H.pyContains("abc", 1)), t(() => H.pyContains(new Set([1]), true)), t(() => H.pyContains(null, 1))],
    // ---- truthiness family (bytes-completeness migration): pyBool and its
    // four dependents extract from types.js; the entries pin every dispatch
    // branch INCLUDING the bytes/bytearray one the old hand copy lacked ----
    pyBool: (H) => [t(() => H.pyBool(null)), t(() => H.pyBool(undefined)), t(() => H.pyBool(0)), t(() => H.pyBool(2)), t(() => H.pyBool("")), t(() => H.pyBool("x")), t(() => H.pyBool([])), t(() => H.pyBool([0])), t(() => H.pyBool(new Set())), t(() => H.pyBool(new Map([["a", 1]]))), t(() => H.pyBool({})), t(() => H.pyBool({ k: 1 })), t(() => H.pyBool(H.pyBytesOf(undefined))), t(() => H.pyBool(H.pyBytesOf([97]))), t(() => H.pyBool(H.pyBytearrayOf(undefined))), t(() => H.pyBool(H.pyBytearrayOf([97]))), t(() => H.pyBool({ __bool__() { return false; } })), t(() => H.pyBool({ __len__() { return 0; } })),
        // #575: brand-only float boxes — 0.0/-0.0 falsy, NaN/inf truthy (float_bool).
        t(() => H.pyBool(bo(0))), t(() => H.pyBool(bo(-0))), t(() => H.pyBool(bo(NaN))), t(() => H.pyBool(bo(Infinity))), t(() => H.pyBool(bo(2.5)))],
    pyAnd: (H) => [t(() => H.pyAnd([], () => "rhs")), t(() => H.pyAnd([1], () => "rhs")), t(() => H.pyAnd(H.pyBytesOf(undefined), () => "rhs"))],
    pyOr: (H) => [t(() => H.pyOr([], () => "rhs")), t(() => H.pyOr("x", () => "rhs")), t(() => H.pyOr(H.pyBytesOf(undefined), () => "rhs"))],
    pyAny: (H) => [t(() => H.pyAny([[], "", 0])), t(() => H.pyAny([[], [0]])), t(() => H.pyAny([])), t(() => H.pyAny([H.pyBytesOf(undefined)])), t(() => H.pyAny([H.pyBytesOf([97])]))],
    pyAll: (H) => [t(() => H.pyAll([1, "a"])), t(() => H.pyAll([1, []])), t(() => H.pyAll([])), t(() => H.pyAll([H.pyBytesOf([97]), H.pyBytearrayOf([98])])), t(() => H.pyAll([H.pyBytesOf(undefined)]))],
    // ---- effect wrappers (WF-1) ----
    __pyEffect: (H) => {
        const wrapped = H.__pyEffect(() => null);
        const wrapped2 = H.__pyEffect(() => () => 7);
        return [ser(wrapped()), ser(typeof wrapped2())];
    },
    __pyEffectArgs: (H) => [ser(H.__pyEffectArgs(() => null, [1, 2]).length), ser(typeof H.__pyEffectArgs(() => null)[0]), ser(H.__pyEffectArgs("notfn", [1])[0])],
    // ---- bytes/bytearray constructors (item 5: give other entries typed
    // bytes-likes to probe with; __repr__ discriminates bytes vs bytearray) ----
    pyBytesOf: (H) => [t(() => H.pyBytesOf([97, 98]).__repr__()), t(() => H.pyBytesOf(undefined).__repr__()), t(() => H.pyBytesOf(3).__repr__())],
    pyBytearrayOf: (H) => [t(() => H.pyBytearrayOf([97]).__repr__()), t(() => { const ba = H.pyBytearrayOf([97]); ba.append(98); return ba.__repr__(); })],
    // A.11 batch-2 r1: slice objects (R17) — the value-hashed dict key (B6) and
    // pyGetItem's slice arm (B5) build their probes from this entry.
    pySliceOf: (H) => [t(() => H.pySliceOf(1, 2).__repr__()), t(() => H.pySliceOf(5).stop), t(() => H.pySliceOf(1, 2, 3).indices(10)), tm(() => H.pySliceOf()), tm(() => H.pySliceOf(1, 2).indices(-1))],
    // ---- equality (item 5: bytes/bytearray content equality, cross-type) ----
    pyEq: (H) => [t(() => H.pyEq(H.pyBytesOf([97]), H.pyBytesOf([97]))), t(() => H.pyEq(H.pyBytearrayOf([97]), H.pyBytesOf([97]))), t(() => H.pyEq(H.pyBytesOf([97]), H.pyBytesOf([98]))), t(() => H.pyEq(H.pyBytesOf([97]), "a")), t(() => H.pyEq([1, [2]], [1, [2]])), t(() => H.pyEq({ a: 1 }, { a: 1 }))],
    // ---- arithmetic ----
    // pyAdd/pyMul bytes cases (item 5): the result TYPE must follow the
    // bytes-like operand — bytearray + bytes -> bytearray, bytes + bytearray
    // -> bytes, bytearray * n -> bytearray (repr discriminates the type).
    pyAdd: (H) => [...__r2(H, "pyAdd", "__add__", "__radd__"), em(() => H.pyAdd(H.pyRange(2), [1])), em(() => H.pyAdd([1], H.pyRange(2))), t(() => H.pyAdd(1, 2)), t(() => H.pyAdd("a", "b")), t(() => H.pyAdd([1], [2])), t(() => H.pyAdd(1, "x")), t(() => H.pyAdd(null, 1)), t(() => H.pyAdd(H.pyBytearrayOf([97]), H.pyBytesOf([98])).__repr__()), t(() => H.pyAdd(H.pyBytesOf([97]), H.pyBytearrayOf([98])).__repr__()), t(() => H.pyAdd(H.pyBytesOf([97]), H.pyBytesOf([98])).__repr__()),
        // E2 (#466) operand-type rows — message-level parity via em():
        em(() => H.pyAdd(H.pyBytesOf([97, 98, 99]), 1)),          // can't concat int to bytes (#466)
        em(() => H.pyAdd(H.pyBytearrayOf([97]), "x")),            // can't concat str to bytearray
        em(() => H.pyAdd("a", 1)),                                 // can only concatenate str (not "int") to str
        em(() => H.pyAdd("a", H.pyBytesOf([98]))),                 // … (not "bytes") …
        em(() => H.pyAdd([1], 1)),                                 // can only concatenate list (not "int") to list
        em(() => H.pyAdd(1, "a")),                                 // unsupported +: 'int' and 'str'
        em(() => H.pyAdd(new Set([1]), new Set([2]))),             // unsupported +: 'set' and 'set'
        em(() => H.pyAdd(null, 1)),                                // unsupported +: 'NoneType' and 'int' (#322 kept)
        // #469 cross-authority rows — the forms the deleted __opTypeName
        // copies mis-named ('Function'/'Function'/'Object'):
        em(() => { function fx() {} return H.pyAdd(fx, 1); }),     // 'function' and 'int'
        em(() => { class Kls {} return H.pyAdd(Kls, 1); }),        // 'type' and 'int'
        em(() => H.pyAdd({ a: 1 }, 1)),                            // 'dict' and 'int'
        em(() => H.pyAdd(H.__pyF(2), []))],                        // 'float' and 'list' (boxed 2.0)
    // #490s r1: set operators delegate to THE set-algebra twins (the result
    // has the LEFT operand's kind: frozenset | set is a frozenset).
    pySub: (H) => [...__r2(H, "pySub", "__sub__", "__rsub__"), t(() => H.pySub(5, 3)), t(() => H.pySub(5.5, 0.5)), t(() => H.pySub("a", 1)), ...(() => { const f = H.pyFrozensetOf([1, 2]); const s = new Set([2, 3]); return [H.pySub(f, s), H.pySub(s, f)].map((x) => String(x.__pyfrozen__ === true) + ser([...x].sort())); })()],
    // ---- numeric value-boundary authority (#460/#461/#464): the 4 forms
    // (Number-int, unsafe-Number-int, BigInt-int, boxed float) must behave
    // identically under BOTH runtimes — values via pyRepr (box-aware) and
    // representation via typeof. ----
    __intBin: (H) => [
        t(() => H.pyRepr(H.pyAdd(9007199254740992, 1))),          // inbound 2**53 + 1 → exact (#464)
        t(() => typeof H.pyAdd(9007199254740992, 1)),              // → bigint (promotion, #460)
        t(() => H.pyRepr(H.pySub(9007199254740993n, 2))),          // demote back to Number
        t(() => typeof H.pySub(9007199254740993n, 2)),
        t(() => H.pyRepr(H.pyMul(9007199254740992, 9007199254740992))),
        t(() => H.pyRepr(H.pyMod(9007199254740990, 9007199254740991))), // intermediate-overflow guard
        t(() => H.pyRepr(H.pyFloorDiv(9007199254740992, 3))),
        t(() => H.pyRepr(H.pyPow(9007199254740992, 2))),
    ],
    __isFloat: (H) => [
        t(() => H.pyRepr(H.pyAdd(9007199254740993n, H.__pyF(8)))), // bigint + boxed float, no throw (#461)
        t(() => H.pyRepr(H.pyMul(9007199254740993n, 2.5))),        // bigint × native float
        t(() => H.pyRepr(H.pyDiv(9007199254740992, 4))),           // int/int → float
        t(() => H.pyRepr(H.pyMod(2.5, 9007199254740992))),         // float % huge int → 2.5 (no re-mod rounding)
        t(() => H.pyRepr(9007199254740992)),                        // raw unsafe int Number reprs as int
    ],
    __pyF: (H) => [
        t(() => H.pyRepr(H.__pyF(8))),                              // box iff integer-valued
        t(() => typeof H.__pyF(2.5)),                               // non-integer stays native
        t(() => H.__pyF(8).__pyfloat__ === true),
    ],
    pyPos: (H) => [
        t(() => H.pyRepr(H.pyPos(9007199254740993n))),             // +int identity at any magnitude
        t(() => H.pyPos(7)),
        t(() => H.pyRepr(H.pyPos(H.__pyF(8)))),                     // +float keeps the box
        t(() => H.pyPos(true)),
        // #575: brand-only box keeps float-ness (was the int-identity arm).
        t(() => H.pyRepr(H.pyPos(bo(5)))), t(() => H.pyRepr(H.pyPos(bo(-0)))),
    ],
    pyMul: (H) => [...__r2(H, "pyMul", "__mul__", "__rmul__"), em(() => H.pyMul(H.pyRange(2), 2)), em(() => H.pyMul(3, H.pyRange(2))), t(() => H.pyMul(3, 4)), t(() => H.pyMul("ab", 2)), t(() => H.pyMul([0], 3)), t(() => H.pyMul(H.pyBytearrayOf([97]), 2).__repr__()), t(() => H.pyMul(2, H.pyBytearrayOf([98])).__repr__()), t(() => H.pyMul(H.pyBytesOf([97]), 2).__repr__()), t(() => H.pyMul(H.pyBytesOf([97]), -1).__repr__()),
        // E2 (#466) operand-type rows — message-level parity via em():
        em(() => H.pyMul(H.pyBytesOf([97]), 2.5)),                 // can't multiply sequence by non-int of type 'float'
        em(() => H.pyMul(H.pyBytesOf([97]), H.pyBytesOf([98]))),   // … of type 'bytes'
        em(() => H.pyMul("ab", 2.5)),                              // … of type 'float' (was silent "abab")
        em(() => H.pyMul("ab", "c")),                              // … of type 'str' (was SyntaxError crash)
        em(() => H.pyMul([1], 2.5)),                               // … of type 'float' (was silent 3-elem list)
        em(() => H.pyMul(2.5, "ab")),                              // … of type 'float' (right-hand sequence)
        em(() => H.pyMul(new Set([1]), 2)),                        // unsupported *: 'set' and 'int'
        // #471: index-sized replication count — OverflowError, not a JS
        // RangeError/hang from the replication loop:
        em(() => H.pyMul([1], 10n ** 30n)),                        // OverflowError: cannot fit 'int' into an index-sized integer
        em(() => H.pyMul("ab", 10n ** 30n)),                       // same via str * huge
        em(() => H.pyMul(10n ** 30n, [1])),                        // right-hand sequence, huge left count
        em(() => H.pyMul(H.pyBytesOf([97]), 10n ** 30n)),          // same via bytes * huge
        em(() => H.pyMul([1], -(10n ** 30n))),                     // negative out-of-range count overflows too
        // valid counts that were crashes/misvalues on base:
        em(() => H.pyMul("ab", true)),                             // "ab" (bool count)
        em(() => H.pyMul("ab", -1)),                               // "" (was RangeError)
        em(() => H.pyMul(H.pyBytesOf([97]), true).__repr__()),     // b'a' (was SyntaxError)
        em(() => H.pyMul(true, 2)),                                // 2 (bool·int via preamble)
        em(() => { const tp = H.pyTuple(1, 2); const r = H.pyMul(tp, 2); return [r.__pytuple__ === true, r]; })], // tuple*int stays tuple
    // E2 (#466): the operand-type authority itself — every branch, message-level.
    __binOpTypeError: (H) => [
        em(() => H.__binOpTypeError("+", H.pyBytesOf([97]), 1)),       // bytes concat branch
        em(() => H.__binOpTypeError("+", H.pyBytearrayOf([97]), "x")), // bytearray concat branch
        em(() => H.__binOpTypeError("+", "a", null)),                  // str concat branch
        em(() => H.__binOpTypeError("+", [1], "x")),                   // list concat branch
        em(() => H.__binOpTypeError("+", H.pyTuple(1), 1)),            // tuple concat branch
        em(() => H.__binOpTypeError("*", "ab", 2.5)),                  // seq-left multiply branch
        em(() => H.__binOpTypeError("*", null, [1])),                  // seq-right multiply branch
        em(() => H.__binOpTypeError("-", "a", 1)),                     // generic branch
        em(() => H.__binOpTypeError("+", 1, "a"))],                    // generic branch on +
    // E2 (#466): replication-count rule — int/bool admitted, float/boxed/str not.
    __mulRepCount: (H) => [t(() => H.__mulRepCount(3)), t(() => H.__mulRepCount(-1)), t(() => H.__mulRepCount(true)), t(() => H.__mulRepCount(false)), t(() => H.__mulRepCount(2n)), t(() => H.__mulRepCount(2.5)), t(() => H.__mulRepCount(H.__pyF(2))), t(() => H.__mulRepCount(null)), t(() => H.__mulRepCount("2"))],
    pyDiv: (H) => [...__r2(H, "pyDiv", "__truediv__", "__rtruediv__"), t(() => H.pyDiv(7, 2)), t(() => H.pyDiv(1, 0)),
        // I4 (spec 15-10-26-lib-bigint-completion): THE correctly rounded int true division on BOTH
        // copies -- a BigInt operand on either side, the mixed safe/unsafe pair, a bool, underflow,
        // overflow (message pinned), the zero divisor, and the float operand that converts first.
        ...[[1897200288808408930378n, 261], [1, 9007199254740993n], [true, 9007199254740993n],
            [10n ** 400n, 10n ** 399n], [1, 10n ** 400n], [-1, 10n ** 400n], [10n ** 400n, 3],
            [0, -(2n ** 60n)], [10n ** 400n, 0], [9007199254740993n, 3], [-(2n ** 63n) - 1n, 7]].map(
            ([a, b]) => { try { return H.pyRepr(H.pyDiv(a, b)); } catch (e) { return e.name + ":" + e.message; } }),
        t(() => H.pyRepr(H.pyDiv(9007199254740993n, H.__pyF(2)))), t(() => H.pyDiv(10n ** 400n, H.__pyF(2.5)))],
    pyFloorDiv: (H) => [...__r2(H, "pyFloorDiv", "__floordiv__", "__rfloordiv__"), t(() => H.pyFloorDiv(-7, 2)), t(() => H.pyFloorDiv(7, 2)), t(() => H.pyFloorDiv(1, 0)),
        // #493a M2 (NEW-B): CPython float_floor_div's signed zeros, and the int -0 that the float
        // conversion (`__reqNum`) of an int operand must not keep (`0 * -1` is int 0).
        t(() => H.pyFloorDiv(H.__pyF(-0), H.__pyF(1)).valueOf()), t(() => H.pyFloorDiv(H.__pyF(0), H.__pyF(-1)).valueOf()),
        t(() => H.pyFloorDiv(H.__pyF(-0), H.__pyF(-1)).valueOf()), t(() => H.pyFloorDiv(H.__pyF(1), 0.1).valueOf()),
        t(() => H.pyFloorDiv(H.__pyF(-1), Infinity).valueOf()), t(() => H.pyFloorDiv(0 * -1, H.__pyF(-1)).valueOf())],
    pyMod: (H) => [...__r2(H, "pyMod", "__mod__", "__rmod__"), t(() => H.pyMod(-7, 2)), t(() => H.pyMod(7, -2)),
        // #493a M2 (NEW-B): CPython float_rem — a zero residue takes the divisor's sign. (`.valueOf()`: a boxed
        // PyFloat serializes as `obj{}`, which would hide the sign.)
        t(() => H.pyMod(H.__pyF(0), H.__pyF(-1)).valueOf()), t(() => H.pyMod(H.__pyF(-0), H.__pyF(1)).valueOf()),
        t(() => H.pyMod(H.__pyF(-5), H.__pyF(5)).valueOf()), t(() => H.pyMod(H.__pyF(5), H.__pyF(-5)).valueOf()),
        t(() => H.pyMod(0 * -1, H.__pyF(-1)).valueOf()),
        // em() carries the MESSAGE (battery-coverage rule): a drift in the
        // "division by zero" text is the same ZeroDivisionError NAME, so t()
        // alone would not catch it. (CPython 3.14 unified every division/modulo
        // ZeroDivisionError message to "division by zero".)
        em(() => H.pyMod(1, 0)),                                   // division by zero (3.14 unified; was "integer modulo by zero")
        em(() => H.pyMod(2.5, 0))],                                // division by zero (3.14 unified; was "float modulo by zero")
    pyPow: (H) => [...__r2(H, "pyPow", "__pow__", "__rpow__"), t(() => H.pyPow(2, 10)), t(() => H.pyPow(2, -1)), t(() => H.pyPow(4, 0.5)),
        // Bug 3 (enriched differential): zero to a negative power is
        // CPython's ZeroDivisionError with its exact message, never the
        // OverflowError the raw Infinity used to mislabel.
        em(() => H.pyPow(0, -1)),
        em(() => H.pyPow(0.5, -1, 1)),                             // fctx float path unaffected
        t(() => H.pyPow(0, 0)), t(() => H.pyPow(0, 2)),
        // #pypow-specials: CPython float_pow's special values through THE authority
        // (__pyFloatPowOp), in both copies -- 1 ** nan, (-1) ** inf, 1 ** -inf are 1.0
        // (JS `**`: NaN), 0 ** -inf is inf (was ZeroDivisionError), a nan base to the zero
        // power is 1.0, the sign of an odd power of -0.0 / -inf, and the error arms
        // (message-exact: zero to a negative power, finite overflow, the loud negative base
        // to a non-integer power).
        t(() => +H.pyPow(1, NaN, true)), t(() => +H.pyPow(-1, Infinity, true)), t(() => +H.pyPow(1, -Infinity, true)),
        t(() => +H.pyPow(0, -Infinity, true)), t(() => +H.pyPow(NaN, 0, true)), t(() => +H.pyPow(NaN, -0, true)),
        t(() => +H.pyPow(-0, 3, true)), t(() => +H.pyPow(-0, -0.5 + 1, true)), t(() => +H.pyPow(-Infinity, -3, true)),
        t(() => +H.pyPow(-Infinity, 3, true)), t(() => +H.pyPow(-1, 9007199254740991, true)), t(() => +H.pyPow(-2, -1074, true)),
        t(() => +H.pyPow(1, NaN)), t(() => +H.pyPow(0.5, Infinity)), t(() => +H.pyPow(1e-300, -Infinity)),
        em(() => H.pyPow(-0, -3, true)), em(() => H.pyPow(1e300, 2, true)), em(() => H.pyPow(-1e300, 3, true)),
        em(() => H.pyPow(-8, 0.5, true))],
    // Bug 2 (enriched differential): a negative shift count raises
    // ValueError("negative shift count") — JS BigInt shifts silently shift
    // the other way. Happy paths pin arbitrary-precision behavior.
    pyShiftLeft: (H) => [t(() => H.pyShiftLeft(1, 3)), t(() => H.pyShiftLeft(1, 99)), em(() => H.pyShiftLeft(1, -1)), em(() => H.pyShiftLeft(1.5, 1))],
    pyShiftRight: (H) => [t(() => H.pyShiftRight(8, 2)), t(() => H.pyShiftRight(-8, 1)), em(() => H.pyShiftRight(8, -2))],
    // Bug 1 (aliasing soundness): the in-place aug-assign protocol helpers —
    // mutable targets are mutated IN PLACE and returned (identity preserved,
    // serialized via the `same` flag), immutables fall back to the binary
    // value helper (fresh object).
    pyIAdd: (H) => { const xs = [1, 2]; const r = H.pyIAdd(xs, [5]); return [ser(r), String(r === xs), t(() => H.pyIAdd("x", "y")), t(() => H.pyIAdd(1, 2)), em(() => H.pyIAdd([1], 1))]; },
    pyISub: (H) => { const s = new Set([1, 2]); const r = H.pyISub(s, new Set([2])); return [ser(r), String(r === s), t(() => H.pyISub(5, 2)), em(() => H.pyISub([1], [1]))]; },
    pyIMul: (H) => { const xs = [1, 2]; const r = H.pyIMul(xs, 2); const e = H.pyIMul(xs.slice(), 0); return [ser(r), String(r === xs), ser(e), t(() => H.pyIMul(3, 4)), em(() => H.pyIMul([1], 1.5))]; },
    pyIBitOr: (H) => {
        const s = new Set([1]); const rs = H.pyIBitOr(s, new Set([2]));
        const d = { a: 1 }; const rd = H.pyIBitOr(d, { b: 2 });
        const m = new Map([["x", 1]]); const rm = H.pyIBitOr(m, { y: 2 });
        return [ser(rs), String(rs === s), ser(rd), String(rd === d), ser(rm), String(rm === m), t(() => H.pyIBitOr(4, 1)), em(() => H.pyIBitOr(1.5, 1))];
    },
    pyIBitAnd: (H) => { const s = new Set([1, 2, 3]); const r = H.pyIBitAnd(s, new Set([2, 3, 4])); return [ser(r), String(r === s), t(() => H.pyIBitAnd(6, 3)), em(() => H.pyIBitAnd(1.5, 1))]; },
    // frozenset brand: pyFrozensetOf stamps __pyfrozen__, and every in-place
    // set helper must then REBIND (fresh set, frozen original untouched)
    // instead of mutating — AND the rebound result is RE-BRANDED frozen, so
    // a SECOND in-place op also rebinds (the aliasing-soundness contract
    // must hold across repeated ops, not just the first).
    pyFrozensetOf: (H) => {
        const f = H.pyFrozensetOf([1, 2, 3]);
        const and = H.pyIBitAnd(f, new Set([2, 3, 4]));
        const or = H.pyIBitOr(f, new Set([9]));
        const sub = H.pyISub(f, new Set([1]));
        const xor = H.pyIBitXor(f, new Set([3, 9]));
        // second-op chain: |= on the |= result must rebind again.
        const or2 = H.pyIBitOr(or, new Set([10]));
        return [
            String(f.__pyfrozen__ === true),
            String(and === f), ser([...and].sort()), String(and.__pyfrozen__ === true),
            String(or === f), ser([...or].sort()), String(or.__pyfrozen__ === true),
            String(sub === f), ser([...sub].sort()), String(sub.__pyfrozen__ === true),
            String(xor === f), ser([...xor].sort()), String(xor.__pyfrozen__ === true),
            String(or2 === or), ser([...or].sort()), ser([...or2].sort()),
            ser([...f].sort()), // original untouched by all four
        ];
    },
    // #490s r1: a frozenset is HASHABLE (hand-inlined PyDict / __pyKey /
    // __encodeTupleKey / __encodeFrozenKey == package): equal frozensets are
    // ONE key whatever their order; a plain set stays unhashable; a
    // frozenset inside a tuple key hashes too.
    // #530 r3: the extracted complex value class (NotImplemented for a foreign operand, the repr's
    // exponent form past 1e16, the arithmetic and comparison arms).
    PyComplex: (H) => [t(() => new H.PyComplex(1.5, -0).__repr__()), t(() => new H.PyComplex(2 ** 63, 1).__repr__()),
        t(() => new H.PyComplex(0, 1).__rmul__([1]) === undefined), t(() => typeof new H.PyComplex(1, 1).__add__("x")),
        t(() => new H.PyComplex(1, 0).__eq__(1)), t(() => new H.PyComplex(1, 2).__truediv__(new H.PyComplex(3, 4)).__repr__()),
        t(() => new H.PyComplex(0, -0).__repr__()), t(() => new H.PyComplex(1e16, 1e-5).__repr__())],
    pyComplex: (H) => [t(() => H.pyComplex(1, 2).__repr__()), t(() => H.pyComplex(1, 2).__mul__(H.pyComplex(3, 4)).__repr__()),
        t(() => H.pyComplex(2, 0).__pow__(2).__repr__()), t(() => H.pyComplex(3, 4).__abs__().valueOf())],
    PyDict: (H) => {
        const d = new H.PyDict(); d.set(H.pyFrozensetOf([1, 2]), "a"); d.set(H.pyFrozensetOf([2, 1]), "b");
        const tk = () => Object.defineProperty([1, H.pyFrozensetOf([2])], "__pytuple__", { value: true });
        // A.11 batch-2 r1 B6: slice keys hash by (start, stop, step) VALUE —
        // two equal slices are ONE key, keys() hands back the slice object, an
        // unhashable component is its TypeError, a slice inside a tuple key too.
        const sd = new H.PyDict(); sd.set(H.pySliceOf(1, 2), 5); sd.set(H.pySliceOf(1, 2), 6); sd.set(H.pySliceOf(2, 3), 7);
        const stk = () => Object.defineProperty([H.pySliceOf(0, 1), 9], "__pytuple__", { value: true });
        return [String(d.size), ser(d.get(H.pyFrozensetOf([2, 1]))), t(() => d.set(new Set([1]), 1)),
            t(() => { const e = new H.PyDict(); e.set(tk(), 5); return e.get(tk()); }),
            t(() => new H.PyDict([[1, "x"], [true, "y"]]).size),
            String(sd.size), ser(sd.get(H.pySliceOf(1, 2))), String([...sd.keys()][0].__pyslice__ === true), String(sd.has(H.pySliceOf(2, 3, null))),
            tm(() => sd.set(H.pySliceOf([1], 2), 0)),
            t(() => { const e = new H.PyDict(); e.set(stk(), 1); return e.get(stk()); }),
            // 609c M2 (I10): bytes / complex key by VALUE (`1+0j` folds with 1), the 3.14
            // "cannot use 'T' as a dict key" wording, a user `__hash__` key found by hash + `==`
            t(() => { const e = new H.PyDict(); e.set(H.pyBytesOf([97]), 1); return e.get(H.pyBytesOf([97])); }),
            t(() => { class Cz { constructor() { this.real = 1; this.imag = 0; } get __pycomplex__() { return true; } } const e = new H.PyDict(); e.set(1, "one"); return e.get(new Cz()); }),
            tm(() => new H.PyDict().set([1], 0)),
            tm(() => new H.PyDict().get(Object.defineProperty([1, [2]], "__pytuple__", { value: true }))),
            t(() => {
                class K { __hash__() { return 7; } __eq__(o) { return o instanceof K; } }
                const e = new H.PyDict(); e.set(new K(), "k"); return [e.get(new K()), e.has(7), e.size];
            })];
    },
    pyIBitXor: (H) => { const s = new Set([1, 2]); const r = H.pyIBitXor(s, new Set([2, 3])); return [ser(r), String(r === s), t(() => H.pyIBitXor(6, 3)), em(() => H.pyIBitXor(1.5, 1))]; },
    pyDivmod: (H) => [t(() => H.pyDivmod(7, 2)), t(() => H.pyDivmod(-7, 2))],
    // F4 (v0.2.4): em() rows pin the __unaryTypeGuard TypeError the old
    // inline copies lacked (abs('x') → NaN, -'a' → NaN, abs(None) → 0).
    pyAbs: (H) => [t(() => H.pyAbs(-5)), t(() => H.pyAbs(-5.5)),
        em(() => H.pyAbs("x")), em(() => H.pyAbs(null)),
        t(() => H.pyRepr(H.pyAbs(-(10n ** 20n)))),
        // #575: brand-only box — abs(-0.0) is 0.0, abs(-3.0) is 3.0 (a float).
        t(() => H.pyRepr(H.pyAbs(bo(-0)))), t(() => H.pyRepr(H.pyAbs(bo(-3)))), t(() => H.pyRepr(H.pyAbs(bo(-Infinity))))],
    pyNeg: (H) => [t(() => H.pyNeg(5)), t(() => H.pyNeg(-0.0)),
        em(() => H.pyNeg("a")), em(() => H.pyNeg(null)),
        t(() => H.pyRepr(H.pyNeg(10n ** 20n))),
        // #575: brand-only box — -box(5) is -5.0 (was int -5), -box(0) is -0.0.
        t(() => H.pyRepr(H.pyNeg(bo(5)))), t(() => H.pyRepr(H.pyNeg(bo(0)))), t(() => H.pyRepr(H.pyNeg(bo(NaN))))],
    pyRound: (H) => [t(() => H.pyRound(2.5)), t(() => H.pyRound(3.5)), t(() => H.pyRound(-2.5)), t(() => H.pyRound(2.675, 2)),
        // F6: exact decimal rounding (scale-multiply mis-rounded all of these)
        t(() => H.pyRound(0.05, 1)), t(() => H.pyRound(0.015, 2)), t(() => H.pyRound(-0.005, 2)),
        t(() => H.pyRound(0.125, 2)), t(() => H.pyRound(1234.5678, -2)),
        em(() => H.pyRound(1.7e308, -308)),
        // F6-r2: ndigits validates via __index__; huge-negative saturates
        em(() => H.pyRound(1.25, 1.5)),                            // 'float' cannot be interpreted
        em(() => H.pyRound(1.25, "1")),                            // 'str' cannot be interpreted
        t(() => H.pyRound(1.567, { __index__: () => 2 })),         // 1.57
        t(() => H.pyRound(2n ** 60n, -(10n ** 5n))),               // 0, not RangeError
        t(() => H.pyRepr(H.pyRound(-1.5, -400)))],                 // '-0.0'
    // F6: BigInt negative-ndigits arm (round(int, -k) half-even to a power of 10)
    __roundBigNeg: (H) => [t(() => H.pyRound(1235n, -1)), t(() => H.pyRound(-1235n, -1)), t(() => H.pyRound(12345678901234567890123n, -2)), t(() => H.pyRound(150n, -2)), t(() => H.pyRound(250n, -2))],
    pyBitAnd: (H) => [...__r2(H, "pyBitAnd", "__and__", "__rand__"), ...(() => { const f = H.pyFrozensetOf([1, 2]); const s = new Set([2, 3]); return [H.pyBitAnd(f, s), H.pyBitAnd(s, f)].map((x) => String(x.__pyfrozen__ === true) + ser([...x].sort())); })(), t(() => H.pyBitAnd(6, 3)), t(() => H.pyBitAnd(true, 1)), t(() => H.pyBitAnd(1.5, 1)),
        // E2 (#466): bytes operand must be named 'bytes' in BOTH copies.
        em(() => H.pyBitAnd(H.pyBytesOf([97]), 1)),
        // #469 cross-authority rows — the bit path names the SAME CPython
        // type as the operand path (the deleted inline __bitTypeName said
        // 'PyFloat' for a boxed 2.0; both deleted copies said 'Function'/
        // 'Object' for function/class/plain-object):
        em(() => H.pyBitAnd(H.__pyF(2), 1)),                       // 'float' and 'int'
        em(() => { function fx() {} return H.pyBitAnd(fx, 1); }),  // 'function' and 'int'
        em(() => { class Kls {} return H.pyBitAnd(Kls, 1); }),     // 'type' and 'int'
        em(() => H.pyBitAnd({ a: 1 }, 1))],                        // 'dict' and 'int'
    pyBitOr: (H) => [...__r2(H, "pyBitOr", "__or__", "__ror__"), t(() => H.pyBitOr(4, 1)), ...(() => { const f = H.pyFrozensetOf([1, 2]); const s = new Set([2, 3]); return [H.pyBitOr(f, s), H.pyBitOr(s, f)].map((x) => String(x.__pyfrozen__ === true) + ser([...x].sort())); })()],
    pyBitXor: (H) => [...__r2(H, "pyBitXor", "__xor__", "__rxor__"), t(() => H.pyBitXor(6, 3)), ...(() => { const f = H.pyFrozensetOf([1, 2]); const s = new Set([2, 3]); return [H.pyBitXor(f, s), H.pyBitXor(s, f)].map((x) => String(x.__pyfrozen__ === true) + ser([...x].sort())); })()],
    pyBitNot: (H) => [t(() => { class S { __invert__() { return "cls"; } } const sh = new S(); sh.__invert__ = () => "own"; return H.pyBitNot(sh); }), t(() => H.pyBitNot(5)),
        // #469: unary ~ names boxed 2.0 'float' and a function 'function'.
        em(() => H.pyBitNot(H.__pyF(2))),
        em(() => { function fx() {} return H.pyBitNot(fx); })],
    // #469: THE ONE type-name source, probed directly across the full value
    // model (function / class / plain-object / boxed float are the forms the
    // deleted copies mis-named; the rest are the regression sweep).
    __pyTypeName: (H) => { function fx() {} class Kls {} return [t(() => H.__pyTypeName(fx)), t(() => H.__pyTypeName(Kls)), t(() => H.__pyTypeName({ a: 1 })), t(() => H.__pyTypeName(H.__pyF(2))), t(() => H.__pyTypeName(7)), t(() => H.__pyTypeName(9007199254740993n)), t(() => H.__pyTypeName(true)), t(() => H.__pyTypeName("ab")), t(() => H.__pyTypeName([1])), t(() => H.__pyTypeName(H.pyTuple(1))), t(() => H.__pyTypeName(new Set([1]))), t(() => H.__pyTypeName(new Map())), t(() => H.__pyTypeName(H.pyBytesOf([97]))), t(() => H.__pyTypeName(H.pyBytearrayOf([97]))), t(() => H.__pyTypeName(null)), t(() => H.__pyTypeName(2.5))]; },
    // ---- comparisons ----
    // F1 (v0.2.4): the em() rows pin the cross-type __cmpTypeGuard TypeError
    // (message included) and the __bytesLt byte-value ordering the old inline
    // copies lacked (battery-coverage rule — these are the fix-changed cases).
    pyLt: (H) => [t(() => H.pyLt(1, 2)), t(() => H.pyLt("a", "b")), t(() => H.pyLt([1, 2], [1, 3])),
        em(() => H.pyLt(1, "a")),                                  // '<' not supported: 'int' and 'str'
        em(() => H.pyLt(null, 1)),                                 // NoneType never orders
        em(() => H.pyLt(1, H.pyBytesOf([97]))),                    // 'int' and 'bytes'
        t(() => H.pyLt(H.pyBytesOf([2]), H.pyBytesOf([16]))),      // byte-value order (b'\x02' < b'\x10')
        t(() => H.pyLt(1, H.__pyF(2))), t(() => H.pyLt(false, true)),
        em(() => H.pyLt([1], H.pyTuple(2))),                       // F1-r2: 'list' and 'tuple'
        em(() => H.pyLe(H.pyTuple(1), [1]))],                      // F1-r2: 'tuple' and 'list'
    pyLe: (H) => [t(() => H.pyLe(2, 2)), t(() => H.pyLe([1], [1])),
        em(() => H.pyLe(1, "a")), t(() => H.pyLe(H.pyBytesOf([97, 98]), H.pyBytesOf([97, 98])))],
    pyGt: (H) => [t(() => H.pyGt(2, 1)), t(() => H.pyGt("b", "a")),
        em(() => H.pyGt(null, null)), t(() => H.pyGt(H.pyBytesOf([98]), H.pyBytesOf([97, 98]))),
        t(() => H.pyGt(H.pyTuple(1, "b"), H.pyTuple(1, "a"))),     // __seqLt nested/typed recursion
        em(() => H.pyGt([1, 2], H.pyTuple(1, 2)))],                // F1-r2: 'list' and 'tuple'

    pyGe: (H) => [t(() => H.pyGe(2, 2)), t(() => H.pyGe([2], [1, 9])),
        em(() => H.pyGe("a", 1)), t(() => H.pyGe(H.pyBytesOf([97]), H.pyBytesOf([97]))),
        t(() => H.pyGe([1, 2], [1, 2, 0])),                        // __seqLt prefix rule
        em(() => H.pyGe(H.pyTuple(), []))],                        // F1-r2: 'tuple' and 'list'
    // ---- conversions / predicates ----
    // F3 (v0.2.4): em() rows pin the receiver-type guard (int(None)/int([1])/
    // float(None)/float([1]) were silent-wrong JS coercions) and the
    // bytes-like arm the old inline copies lacked.
    pyInt: (H) => [t(() => H.pyInt("42")), t(() => H.pyInt(3.9)), t(() => H.pyInt(-3.9)), t(() => H.pyInt("3.5")), t(() => H.pyInt("ff", 16)),
        em(() => H.pyInt(null)),                                   // TypeError, not 0
        em(() => H.pyInt([1])),                                    // TypeError, not 1
        t(() => H.pyInt(H.pyBytesOf([49, 50]))),                   // int(b'12') → 12
        em(() => H.pyInt(H.pyBytesOf([120]))),                     // ValueError with b'x' repr
        t(() => H.pyInt(H.__pyF(8))),                              // boxed 8.0 → 8
        // F3-r2: numeric protocol + explicit-base validation
        em(() => H.pyInt({ __int__: () => 1.5 })),                 // __int__ returned non-int
        t(() => H.pyInt({ __int__: () => 7, __index__: () => 3 })), // __int__ wins → 7
        t(() => H.pyInt({ __index__: () => 5 })),                  // __index__ → 5
        em(() => H.pyInt({ valueOf: () => 42 })),                  // bare valueOf rejected
        em(() => H.pyInt(7, 2)),                                   // non-string with explicit base
        em(() => H.pyInt("101", "2")),                             // base via __index__ only
        em(() => H.pyInt("101", 99)),                              // base range ValueError
        t(() => H.pyInt("101", { __index__: () => 2 }))],          // base __index__ → 5
    pyFloat: (H) => [t(() => H.pyFloat("3.5")), t(() => H.pyFloat("nan")), t(() => H.pyFloat("x")),
        em(() => H.pyFloat(null)),                                 // TypeError, not 0.0
        em(() => H.pyFloat([1])),                                  // TypeError, not 1.0
        t(() => H.pyRepr(H.pyFloat(H.pyBytesOf([49, 46, 53])))),   // float(b'1.5') → 1.5
        // F3-r2: numeric protocol (__float__ validated, then __index__)
        t(() => H.pyFloat({ __float__: () => 2.5 })),
        em(() => H.pyFloat({ __float__: () => 3 })),               // returned non-float
        t(() => H.pyRepr(H.pyFloat({ __index__: () => 5 }))),      // 5.0
        em(() => H.pyFloat({ valueOf: () => 1.5 }))],              // bare valueOf rejected
    // #467: the trailing tm() probes pin the MESSAGE type-name ('float'/'int'/
    // 'bool', not JS 'number'/'boolean') — name-only t() cannot see that drift.
    // #490 B3: over-arity binds through the ONE binder (TypeError).
    pyLen: (H) => [tm(() => H.pyLen([1], 2)), t(() => H.pyLen([1, 2])), t(() => H.pyLen("ab")), t(() => H.pyLen({ a: 1 })), t(() => H.pyLen(new Map())), t(() => H.pyLen(new Set([1]))), t(() => H.pyLen(5)), tm(() => H.pyLen(8.5)), tm(() => H.pyLen(true))],
    pyChr: (H) => [t(() => H.pyChr(97)), t(() => H.pyChr(128512)),
                   // E7/F7 receiver-type + range arms (TypeError vs ValueError)
                   t(() => H.pyChr("a")), t(() => H.pyChr(-1)), t(() => H.pyChr(true))],
    pyOrd: (H) => [t(() => H.pyOrd("a")), tm(() => H.pyOrd("ab")), t(() => H.pyOrd(Uint8Array.of(97))), tm(() => H.pyOrd(Uint8Array.of(97, 98))), tm(() => H.pyOrd(5)), t(() => H.pyOrd("\u{1F600}"))],
    // ---- iteration / builtins ----
    // #490/#483: `start=` arrives MARKED; a positional dict is a value.
    pySum: (H) => { const mk = (o) => Object.defineProperty(o, Symbol.for("pyths.kwargs"), { value: true }); return [t(() => H.pySum([1, 2, 3])), t(() => H.pySum([0.1, 0.2])),
        t(() => H.pySum([1], { start: 5 })), t(() => H.pySum([1], mk({ start: 5 }))), tm(() => H.pySum([1], 2, 3)),
        // #661: builtin_sum_impl's blocks -- the float block's Neumaier compensation (`cs_add` / `cs_to_double`,
        // its overflow and NaN arms), the int block's exact BigInt total and its LP64 C-long width, the switch-overs,
        // and a start classified without running program code (a `__pyfloat__` getter is never read)
        t(() => H.pyRepr(H.pySum(Array(10).fill(0.1)))), t(() => H.pyRepr(H.pySum([0.5, 1e100, 1, -1e100]))),
        t(() => H.pyRepr(H.pySum([0.1, 0.2, 0.3], 0.5))), t(() => H.pyRepr(H.pySum([0.5, 1e308, 1e308, -1e308]))),
        t(() => H.pyRepr(H.pySum([Infinity, -Infinity]))), t(() => H.pyRepr(H.pySum([-0, -0], -0))),
        t(() => H.pyRepr(H.pySum([2 ** 31 + 1, 0.1, 0.3, 0.1, 0.7, 0.7, 0.7]))), t(() => H.pySum([2 ** 53, 2 ** 53, true])),
        t(() => H.pySum([2n ** 62n, 2n ** 62n - 1n, 1, 2])), t(() => H.pyRepr(H.pySum([1, true, 0.1, 0.2, 0.3]))),
        t(() => H.pyRepr(H.pySum([0.1, 0.2], 2n ** 70n))),
        t(() => { const s = new (class { get __pyfloat__() { throw new Error("probe"); } })(); return H.pySum([], s) === s; })]; },
    // F1 (v0.2.4): pySorted now compares through pyLt — the em() row pins the
    // cross-type TypeError (sorted([1,'a']) was silently permissive), the
    // bytes row the byte-value ordering, the mixed row numeric bool/int/float.
    pySorted: (H) => [t(() => H.pySorted([3, 1, 2])), t(() => H.pySorted(["b", "a"])),
        em(() => H.pySorted([1, "a"])),
        t(() => H.pySorted([H.pyBytesOf([16]), H.pyBytesOf([2])]).map((b) => b.__repr__())),
        t(() => H.pySorted([2.5, 1, true]))],
    // #490 B3: over-arity / zero-arity bind through the ONE binder (TypeError).
    pyRange: (H) => [t(() => [...H.pyRange(3)]), t(() => [...H.pyRange(5, 1, -2)]), tm(() => [...H.pyRange(0, 3, 1, 2)]), tm(() => [...H.pyRange()])],
    // #467: tm() probes pin the not-iterable MESSAGE type-name.
    // 609a: the builtin iterator OBJECTS -- CPython type names, one-shot exhaustion,
    // iter(it) is it, iter(f, sentinel), the error texts (the hand copies returned raw JS
    // iterators / eager arrays).
    pyIter: (H) => [t(() => { const it = H.pyIter([7]); return typeof it.next; }), tm(() => H.pyIter(8.5)), tm(() => H.pyIter(7)), tm(() => H.pyIter(true)),
        t(() => rn(H, H.pyIter([7]))), t(() => rn(H, H.pyIter("aé"))), t(() => rn(H, H.pyIter(new Map([[1, 2]])))),
        t(() => { const it = H.pyIter([1, 2]); return [[...it], [...it], H.pyIter(it) === it]; }),
        t(() => { let k = 0; return [...H.pyIter(() => ++k, 3)]; }), tm(() => H.pyIter()), tm(() => H.pyIter(5, 1))],
    pyNext: (H) => [t(() => H.pyNext(H.pyIter([7]))), t(() => H.pyNext(H.pyIter([]))), tm(() => H.pyNext([1])), t(() => H.pyNext(H.pyIter([]), "d")), tm(() => H.pyNext())],
    // #490 B3: a positional dict is a VALUE (TypeError), never a keyword bag;
    // the MARKED carrier binds `start=`; over-arity raises.
    pyEnumerate: (H) => { const mk = (o) => Object.defineProperty(o, Symbol.for("pyths.kwargs"), { value: true }); return [t(() => [...H.pyEnumerate(["a", "b"])]), t(() => [...H.pyEnumerate(["a"], 5)]),
        tm(() => [...H.pyEnumerate([1], { start: 5 })]), t(() => [...H.pyEnumerate([1], mk({ start: 5 }))]), tm(() => [...H.pyEnumerate([1], 0, 1)])]; },
    // #490/#483: `strict=` arrives MARKED; a positional dict is an iterable.
    pyZip: (H) => { const mk = (o) => Object.defineProperty(o, Symbol.for("pyths.kwargs"), { value: true }); return [t(() => [...H.pyZip([1, 2], ["a", "b", "c"])]),
        t(() => [...H.pyZip([1], { strict: 1 })]), t(() => [...H.pyZip([1, 2], [1], mk({ strict: true }))]), t(() => [...H.pyZip([1], mk({ foo: 1 }))])]; },
    pyMap: (H) => [t(() => [...H.pyMap((x) => x * 2, [1, 2])]),
        t(() => { let n = 0; const m = H.pyMap((x) => { n++; return x; }, [1, 2, 3]); const before = n; H.pyNext(m); return [before, n, rn(H, m)]; }),
        t(() => [...H.pyMap((a, b) => a + b, [1, 2, 3], [10, 20])]), tm(() => H.pyMap((x) => x)),
        t(() => { const m = H.pyMap((x) => x, [1]); return [[...m], [...m]]; })],
    pyReversed: (H) => [t(() => [...H.pyReversed([1, 2, 3])]), t(() => [...H.pyReversed("ab")]),
        t(() => rn(H, H.pyReversed([1]))), t(() => rn(H, H.pyReversed("ab"))),
        tm(() => H.pyReversed(new Set([1]))), t(() => { const xs = [1, 2, 3]; const r = H.pyReversed(xs); xs.pop(); return [...r]; })],
    // #467: tm() probes pin the not-iterable MESSAGE type-name (and the
    // boxed-float / primitive raise pyForIter previously deferred to for..of).
    pyForIter: (H) => [t(() => [...H.pyForIter({ a: 1, b: 2 })]), t(() => [...H.pyForIter(new Map([["k", 1]]))]), tm(() => [...H.pyForIter(8.5)]), tm(() => [...H.pyForIter(7)]), tm(() => [...H.pyForIter(true)])],
    // #467: pySeq (the comprehension path — the literal #467 repro).
    pySeq: (H) => [t(() => H.pySeq([1, 2])), t(() => H.pySeq("ab")), t(() => H.pySeq({ a: 1 })), tm(() => H.pySeq(8.5)), tm(() => H.pySeq(7)), tm(() => H.pySeq(true)), tm(() => H.pySeq(null))],
    pyTuple: (H) => [t(() => H.pyTuple(1, 2)), t(() => H.pyTuple(1, 2).__pytuple__ === true)],
};

// C. WB-20 absolute semantics: a MISSING-key probe must fire the host `get`
// trap in BOTH runtimes (MobX dependency tracking).
function wb20(H, label) {
    const log = [];
    const target = {};
    const proxy = new Proxy(target, {
        get(t_, k, r) { if (typeof k === "string") log.push("get:" + k); return Reflect.get(t_, k, r); },
        has(t_, k) { if (typeof k === "string") log.push("has:" + k); return Reflect.has(t_, k); },
    });
    const got = H.pyDictGet(proxy, "missing", "dflt");
    if (got !== "dflt") return label + ": pyDictGet default wrong: " + ser(got);
    if (!log.includes("get:missing")) return label + ": pyDictGet did NOT read d[k] for a missing key (WB-20 regressed). log=" + JSON.stringify(log);
    log.length = 0;
    const has = H.pyContains(proxy, "absent");
    if (has !== false) return label + ": pyContains wrong: " + ser(has);
    if (!log.includes("get:absent")) return label + ": pyContains did NOT read container[k] for a missing key (WB-20 sibling regressed). log=" + JSON.stringify(log);
    return null;
}
"#;

fn node_run_gate(script: &str) -> Option<(bool, String, String)> {
    let dir = std::env::temp_dir().join(format!("pyths_parity_{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).unwrap();
    pyths_runtime::materialize_runtime_package(&dir).expect("materialize runtime");
    let path = dir.join("gate.mjs");
    std::fs::write(&path, script).unwrap();
    let out = Command::new("node").arg(&path).output().ok()?;
    let stdout = String::from_utf8_lossy(&out.stdout).to_string();
    let stderr = String::from_utf8_lossy(&out.stderr).to_string();
    let _ = std::fs::remove_dir_all(&dir);
    Some((out.status.success(), stdout, stderr))
}

#[test]
fn behavioral_parity_battery() {
    let rt = full_inline_runtime();
    // #534 C6: the full inline runtime carries its own (never-inline) link table; register every
    // CORE-MATH routine of the package in it, as an emitted program that links them would, so both
    // runtimes compute the correctly rounded values from the same routine modules.
    let mut links = String::new();
    let mut register = String::new();
    for r in pyths_codegen_js::crm_deps::CRM_ROUTINES {
        links.push_str(&format!(
            "import {{ crm_{r} }} from \"pyths-runtime/crm/{r}\";\n"
        ));
        register.push_str(&format!("inlineNS.__crmLink(\"{r}\", crm_{r});\n"));
    }
    // Names the node script needs back from the inline text: every battery
    // key (declared in BATTERY_JS as `NAME:`) — extracted or hand-inlined,
    // all are defined somewhere in the full inline runtime.
    let names = battery_entry_names();
    assert!(
        names.len() >= 50,
        "battery parse found only {} entries — the `NAME: (H) =>` convention changed?",
        names.len()
    );
    let script = format!(
        "import * as pkg from \"pyths-runtime\";\n\
         {links}\
         const inlineNS = new Function({rt_json} + \"\\n; return {{ {names}, __crmLink }};\")();\n\
         {register}\
         {battery}\n\
         let bad = 0;\n\
         for (const [name, run] of Object.entries(battery)) {{\n\
             if (typeof pkg[name] === \"undefined\") {{ console.log(\"MISSING-IN-PKG \" + name); bad++; continue; }}\n\
             if (typeof inlineNS[name] === \"undefined\") {{ console.log(\"MISSING-IN-INLINE \" + name); bad++; continue; }}\n\
             let a, b;\n\
             try {{ a = JSON.stringify(run(inlineNS)); }} catch (e) {{ a = \"BATTERY-THREW \" + e; }}\n\
             try {{ b = JSON.stringify(run(pkg)); }} catch (e) {{ b = \"BATTERY-THREW \" + e; }}\n\
             if (a !== b) {{ console.log(\"DRIFT \" + name + \"\\n  inline:  \" + a + \"\\n  package: \" + b); bad++; }}\n\
         }}\n\
         const w1 = wb20(inlineNS, \"inline\");\n\
         if (w1) {{ console.log(\"WB20 \" + w1); bad++; }}\n\
         const w2 = wb20(pkg, \"package\");\n\
         if (w2) {{ console.log(\"WB20 \" + w2); bad++; }}\n\
         if (bad) {{ console.log(\"PARITY FAILED: \" + bad); process.exit(1); }}\n\
         console.log(\"PARITY OK: \" + Object.keys(battery).length + \" helpers\");\n",
        rt_json = js_string(&rt),
        names = names.join(", "),
        battery = BATTERY_JS,
        links = links,
        register = register,
    );
    let Some((ok, stdout, stderr)) = node_run_gate(&script) else {
        return; // node unavailable → skip (freeze tests still gate)
    };
    assert!(
        ok && stdout.contains("PARITY OK"),
        "inline-vs-package parity gate failed:\n{stdout}\n{stderr}"
    );
}

/// Minimal JS string literal fallback (no serde_json dependency needed).
fn js_string(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 16);
    out.push('"');
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{2028}' => out.push_str("\\u2028"),
            '\u{2029}' => out.push_str("\\u2029"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out.push('"');
    out
}
