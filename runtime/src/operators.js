// PythScribe Runtime — Operator dispatch
// Implements Python-compatible operator overloading via dunder methods.
import { __pyExcHost, __pyFnCall, __pyFnApply } from "./runtime.js"; // THE Python-call authority
import { __pyListCopy } from "./runtime.js"; // THE species-free copy of a sequence the runtime created
import { __pyComplexFormat } from "./runtime.js"; // complex.__format__ (formatter_unicode.c port, beside the float formatter)

import {
    __pyArgBind, __pyIsKw, __pyKwTail, __pyFwd, pyPrintKw,
    ZeroDivisionError, ValueError, OverflowError, IndexError, TypeError as TypeError_,
    NotImplementedError, MemoryError,
    // 609c r2 NB1: the set / dict OPERATORS read storage (never the method twins, which honour a
    // Python-level `union` / `update` override)
    __pySetOr, __pySetAnd, __pySetSub, __pySetXor, __pyDictIor, __PY_SUBREG,
    pyFrozensetOf,
    pyDictMerge, pySeq, __pyOwnKeys, __pyDictBrandScan, PySlice, __pyBytesKind, __pyTypeName,
    // #479: list `+=` extends from ANY iterable (list.__iadd__ === extend);
    // pyForIter is the canonical any-iterable adapter (raises CPython's
    // TypeError on a non-iterable). Call-time dereference keeps the cycle safe.
    // `pyExtend`'s list arm is THE list-extend authority (`+=` on a list).
    pyForIter, pyExtend,
    // 609a: bytes.join acquires its iterable through THE iter() authority;
    // hex(sep) sizes `sep` through len(). Call-time-only dereference.
    pyIter, pyLen,
    // jsc1 R4 round 3: THE acquisition as the `_n()` pull protocol (bytes / bytearray from an iterable)
    __pyIterNext,
    // F5-r2 (v0.2.4): THE slice-component validator (int/None/__index__ →
    // TypeError otherwise) — the bytearray slice write/delete paths validate
    // through it BEFORE any mutation, same guard as list get/set/del.
    // Call-time-only dereference keeps the deliberate import cycle safe.
    __pySliceIndex,
    // E3: printf-style `%` formatting engine (str % args). Call-time-only
    // dereference (same deliberate cycle as above).
    pyStrMod,
    // #529: int.to_bytes/from_bytes — the classmethod receivers, keyword
    // binding for a user-class forward, and CPython's AttributeError.
    // Call-time-only dereference (same deliberate cycle as above).
    __pyTypeInt, __pyTypeBool, __pyKwArgs, __pyTakeKw, AttributeError,
    // A.11 R5: the codec family — bytes(str, enc) encodes through the ONE
    // str.encode authority; the decoder raises UnicodeDecodeError /
    // LookupError. Call-time-only dereference (same deliberate cycle).
    LookupError, UnicodeDecodeError, pyStrEncode,
    // A.11 batch-2 r1 P1: the dict-view brand key (a registry symbol; the
    // import is the documented edge, not a load-order dependency).
    __PY_DICTVIEW,
    // A.11 R19 (#543): the range brand (registry symbol, same discipline).
    __PY_RANGE,
    // A.11 K1 (r1): the PyDict -> JS-object sink conversion (call-time deref).
    PyDict, __pyDictToJs,
    __pyImmutableSeq,
    // A.11 C9 r2: the ONE dict-shaped-plain-object predicate (tuple(d) → keys).
    __pyIsPlainDict,
 __pyExcIs } from "./runtime.js";
// A.11 R2 (#541): the type-level special-method lookup + the NotImplemented singleton
// (call-time-only dereference, cycle-safe like the import list above).
import { pyType, __pyIsModuleNs, __pyExcStr, __pyTypeMeth, __pyTypeSlot, __pyTypeOf, __pySlotCall, __pyAsDouble, __pyFloatResult, __pyIsExactFloat, __pyIsExactComplex, __pyNotImplemented, __pySubInstallUnbound, __pyDefClassmeth, __pyInstallTypeAttrs, __pySubOv, __pySetStore, __pyStrData, __pyUnbox, __pyBoxKindOf, __pyBoxValueOf, __PY_BOXES, __PY_BOXV, __pySubKind, __PY_CMP_GETTERS, __PY_CMP_NAMES, __pyCall, __PY_SUBKIND, __pySetUpdateInternal } from "./runtime.js";
// #529: Python truthiness for the `signed=` flag (types.js imports only
// runtime.js — no cycle through here).
import { pyBool } from "./types.js";
// A.4-U (spec 25-09-26-lib-full-unicode-strings, R-U-L1/L2): THE Unicode authority (the pinned CPython 3.14.7 /
// Unicode 16.0.0 tables); no host Unicode data in Python semantics (validation V-U6).
import { __ucdPrintable, __ucdTransformNumeric, __cpSlice, __ucdCmp, __PY_PORT_ENTRIES } from "./ucd.js";
// #534 C6 (requirements §4.10 mechanism 2b): the link table of the correctly rounded routines (read only: no
// core module imports anything under crm/) and THE loud refusal class (a leaf module, re-exported here).
import { __crmLinked } from "./crm_link.js";
import { PythscribeRefused } from "./refused.js";
import { __lincObjOf, __lincModuleOf, __lincRefuse, __lincRegisterBuiltins, __lincGenOf } from "./linc_table.js";
// the creation stamp shared by every runtime copy (runtime.js `__pyMade`)
export const __PY_STAMP_operators = ((k, make) => { const g = globalThis, v = g[k]; if (v !== undefined && v !== null) return v; const s = make(); try { g[k] = s; } catch { /* a global that takes no new property (non-extensible, sealed, frozen, the key read-only): this module keeps its own */ } return s; })(Symbol.for("pyths.made.stamp"), () => { // <pyths-made-stamp>
    // one stamp class per allocation family: list and tuple displays (L), the runtime's other arrays (A), dict displays
    // (D), compiled-class instances (I), every other runtime value (S). A class's field initializer has one inline cache, so a family's cache sees only the
    // object shapes of its own sites; `has` reads all four names (brand checks: no code of the value runs). A writer
    // never tests before it writes a value it allocated (a brand check that misses is the slow path of its cache).
    class B { constructor(o) { return o; } }
    class L extends B { #l; static has(o) { return #l in o; } }
    class A extends B { #a; static has(o) { return #a in o; } }
    class D extends B { #d; static has(o) { return #d in o; } }
    class I extends B { #i; static has(o) { return #i in o; } }
    class S extends B { #made; static has(o) { return #made in o; } }
    const spare = new WeakSet(), floats = [];
    // (a runtime float box carries its class's own brand, installed by its construction: each loaded copy registers its
    // brand test here. No answer is remembered: the memo below answers a repeated question about an unstamped object)
    const isFloat = (o) => { for (let i = 0; i < floats.length; i++) if (floats[i](o) === true) return true; return false; };
    // what the authority (runtime.js `__pyMade`) found unstamped, so that its next question about the same object skips
    // the brand checks: the last such object (`memo.last`, an identity compare; let go when the current job ends) and a
    // sample of them (`unseen`, a `WeakSet`, for an object asked about again after others). An object found unstamped
    // goes into the set at one sighting in eight, at random (`note`): an object read once or twice pays on average an
    // eighth of one insertion, and an object read pass after pass is in the set after a few passes. Every writer that
    // can stamp a value code has seen forgets it (`forget`). Neither runs code of the object.
    const unseen = new WeakSet();
    const later = typeof queueMicrotask === "function" ? queueMicrotask : undefined;
    const memo = { last: undefined, queued: false, r: 0x2545f491 };
    const clear = () => { memo.last = undefined; memo.queued = false; };
    const forget = (o) => { unseen.delete(o); if (memo.last === o) memo.last = undefined; };
    const note = (o, inSet) => {
        if (later !== undefined) { memo.last = o; if (!memo.queued) { memo.queued = true; later(clear); } }
        if (inSet) return;
        let x = memo.r; x ^= x << 13; x ^= x >>> 17; x ^= x << 5; memo.r = x;
        if ((x & 7) === 0) unseen.add(o);
    };
    // the family is chosen without running code of the value (`typeof`; `Array.isArray` sees through a Proxy without a
    // trap, and a revoked one, which throws, was never stamped); each brand-check site is first taken past its
    // monomorphic state, where a check that misses is a slow lookup
    for (const C of [L, A, D, I, S]) for (let k = 0; k < 8; k++) C.has({ ["w" + k]: k });
    const has = (o) => {
        if (typeof o === "function") return S.has(o);
        if (o === null || typeof o !== "object") return false;
        let a;
        try { a = Array.isArray(o); } catch { return false; }
        return a ? L.has(o) || A.has(o) : I.has(o) || D.has(o) || S.has(o) || isFloat(o);
    };
    return Object.freeze({
        has, spare, unseen, memo, note, forget, float(c) { floats[floats.length] = c; }, // a runtime float box's brand test (its class's construction is its stamp)
        fresh(o) { if (Array.isArray(o)) new A(o); else new S(o); return o; },
        own(o) { try { if (Array.isArray(o)) { new A(o); forget(o); } else if (o === null || (typeof o !== "object" && typeof o !== "function") || !S.has(o)) { new S(o); forget(o); } } catch { /* a revoked Proxy; an array stamped already (none is passed here: tuple and list builders own fresh arrays) */ } return o; },
        list(o) { new L(o); return o; },
        dict(o) { new D(o); return o; },
        inst(o) { if (!I.has(o)) { new I(o); forget(o); } return o; },
        newInst(o) { new I(o); return o; },
        mark(o) { if (o !== null && (typeof o === "object" || typeof o === "function") && !has(o)) { forget(o); try { new S(o); } catch { spare.add(o); } } return o; },
    });
}); // </pyths-made-stamp>
export { PythscribeRefused };

// #469 (was #322): the operand-type name in every operator error message
// comes from __pyTypeName (runtime.js) — THE ONE value-model type-name
// source, backed by pyType. The old local __opTypeName copy here lacked the
// function / class / plain-object arms, so operand messages leaked JS class
// names ('Function' for a function AND for a class, 'Object' for a
// plain-object dict) while iteration messages — already routed through
// __pyTypeName (#467) — said 'function'/'type'/'dict' for the SAME value.
// One computer ⇒ every message agrees by construction; a new value form
// added to pyType can never drift between operand/bit/iteration paths.

// ═══ THE BINARY-OP OPERAND-TYPE AUTHORITY (E2-lite; #466 class) ═══
//
// Terminal decision for a binary op whose operand pair matched NO valid
// combination: ALWAYS throws the CPython exception for the pair. Every
// binary-op helper's fall-through ends here instead of a raw JS operator
// (pyAdd's old `return a + b` string-coerced b"abc" + 1 into the silent
// value "97,98,991" — #466), so a future op cannot silently fall through.
// Reuses B's __pyBytesKind (bytes detection) and __pyTypeName (#469 — the
// ONE type-name source); messages are CPython 3.12-exact:
//   * `+` with a bytes-like LEFT   → "can't concat X to bytes|bytearray"
//   * `+` with a str LEFT          → 'can only concatenate str (not "X") to str'
//   * `+` with a list/tuple LEFT   → 'can only concatenate list (not "X") to list'
//   * `*` with a sequence operand  → "can't multiply sequence by non-int of type 'X'"
//                                    (X = the NON-sequence side's type — CPython
//                                    names the offending count operand)
//   * anything else                → "unsupported operand type(s) for OP: 'X' and 'Y'"
// Subsumes the old __arithNoneGuard (#322): __pyTypeName(None) is 'NoneType',
// so None operands land in the generic branch with the identical message.
export function __binOpTypeError(op, a, b) {
    if (op === "+") {
        const ak = __pyBytesKind(a);
        if (ak !== null) {
            throw new TypeError_(`can't concat ${__pyTypeName(b)} to ${ak}`);
        }
        if (typeof a === "string") {
            throw new TypeError_(`can only concatenate str (not "${__pyTypeName(b)}") to str`);
        }
        if (Array.isArray(a) && a[__PY_RANGE] === undefined) { // A.11 R19: a range is no concatenable sequence
            const an = a.__pytuple__ ? "tuple" : "list";
            throw new TypeError_(`can only concatenate ${an} (not "${__pyTypeName(b)}") to ${an}`);
        }
    } else if (op === "*") {
        const seq = (v) => typeof v === "string" || (Array.isArray(v) && v[__PY_RANGE] === undefined) || __pyBytesKind(v) !== null;
        if (seq(a)) {
            throw new TypeError_(`can't multiply sequence by non-int of type '${__pyTypeName(b)}'`);
        }
        if (seq(b)) {
            throw new TypeError_(`can't multiply sequence by non-int of type '${__pyTypeName(a)}'`);
        }
    }
    throw new TypeError_(
        `unsupported operand type(s) for ${op}: '${__pyTypeName(a)}' and '${__pyTypeName(b)}'`,
    );
}

// E2 (#466 class): sequence-replication count — CPython admits int and
// bool (bool ⊂ int) as `seq * n` counts, NEVER float (2.5 silently
// truncated through JS `.repeat`; a boxed 2.0 fell through entirely) or
// any other type. ONE rule for bytes/str/list alike; null = "not a valid
// count" (the caller falls through to __binOpTypeError's non-int message).
export const __mulRepCount = (v) => {
    if (typeof v === "boolean") return v ? 1 : 0;
    if (typeof v === "bigint") {
        // #471: CPython bounds the count to an index-sized (Py_ssize_t)
        // integer — `[1] * (10**30)` raises OverflowError, never a JS
        // RangeError ("Invalid array length") from the replication loop.
        if (v > 9223372036854775807n || v < -9223372036854775808n) {
            throw new OverflowError("cannot fit 'int' into an index-sized integer");
        }
        return Number(v);
    }
    if (typeof v === "number" && Number.isInteger(v)) {
        // #471: same index-size bound for a Number-typed integer count
        // (defensive — the hybrid int model keeps ints this large as
        // BigInt, but an interop caller can hand a huge Number). 2**63 is
        // exactly representable as f64; 2**63-1 is not.
        if (v >= 9223372036854775808 || v < -9223372036854775808) {
            throw new OverflowError("cannot fit 'int' into an index-sized integer");
        }
        return v;
    }
    return null;
};

// #595: sequence-replication SIZE bound — THE one rule every repeat site
// (pyMul, pyIMul, and the inline pyMul through the #170 extraction) applies
// BEFORE anything is allocated or mutated; the JS twin of the WASM
// `__rep_bound`. `n` is __repCount's count, `raw` the count operand (exact
// past 2**53 when a bigint), `s` the source; the kind ("str" | "bytes" |
// "bytearray" | "list") is classified HERE from `s` (one classifier, no
// per-site copy) unless a caller passes it.
//   (1) n <= 0 or an empty source -> 0 (the empty sequence);
//   (2) len * n > PY_SSIZE_T_MAX -> str/bytes: OverflowError ("repeated
//       string is too long" / "repeated bytes are too long", CPython's
//       unicode_repeat / bytes_repeat), list/tuple/bytearray: MemoryError
//       (list_repeat / tuple_repeat / bytearray_repeat);
//   (3) len * n above the engine's ceiling for that kind -> MemoryError
//       (CPython's allocation failure: the loud resource row). A byte buffer
//       (bytes AND bytearray) has the byte-buffer ceiling; only a list/tuple
//       has the element ceiling (r2: bytearray took the list's).
// Otherwise returns n. The fast path is one multiply and one compare.
const __REP_CAP_STR = 536870888;   // V8 String::kMaxLength (UTF-16 units)
const __REP_CAP_LIST = 134217727;  // V8 FixedArray ceiling (2**27 - 1 elements)
const __REP_CAP_BYTES = 2147483647; // the byte-buffer cap pyBytes' builders use
export const __repBound = (n, raw, s, kind) => {
    // (#595 r3: `raw` is the EXACT count when it is past 2**53 -- a bigint -- so the ssize
    // classification below never sees a count rounded by Number(): 2**63-1 stays below the bound)
    if (n <= 0 || s.length === 0) return 0;
    if (kind === undefined) kind = typeof s === "string" ? "str" : s instanceof Uint8Array ? (typeof s.append === "function" ? "bytearray" : "bytes") : "list";
    const cap = kind === "str" ? __REP_CAP_STR : kind === "list" ? __REP_CAP_LIST : __REP_CAP_BYTES;
    if (s.length * n <= cap) return n;
    // Slow path (always an error): classify exactly, on the PYTHON length.
    let plen = s.length;
    if (kind === "str") { plen = 0; for (const _ of s) plen++; } // code points (a lone surrogate is one)
    const exact = typeof raw === "bigint" ? raw
        : raw !== null && typeof raw === "object" && typeof __repCount.x === "bigint" ? __repCount.x : BigInt(n);
    const total = BigInt(plen) * exact;
    if (total > 9223372036854775807n) {
        if (kind === "str") throw new OverflowError("repeated string is too long");
        if (kind === "bytes") throw new OverflowError("repeated bytes are too long");
    }
    throw new MemoryError();
};
// #595 r2: THE repetition COUNT (CPython's sequence_repeat): an int / bool through
// __mulRepCount, else any object whose TYPE defines `__index__` (PyNumber_AsSsize_t with
// OverflowError: "__index__ returned non-int (type T)" for a bad result, the ssize bound on the
// int it returns). A float / complex is never a count. null = not a count (the caller's
// operand-type TypeError). The reflected operand's `__rmul__` has already been asked by the
// binary protocol before this runs (a type with both wins through `__rmul__`, like CPython).
// #595 r3: the count is THE index check + PyNumber_Index (a float / complex SUBCLASS defining
// `__index__` is a count, CPython's nb_index slot; a `__index__ = None` slot raises), and the caller
// classifies the size on the EXACT index value (__repCount.x) -- never on a Number rounded past 2**53.
export const __repCount = (v) => {
    const n = __mulRepCount(v);
    if (n !== null || v === null || typeof v !== "object" || !__pyIndexCheck(v)) return n;
    const r = __pyAsIndexInt(v);
    // (the ssize bound names the OPERAND's type: "cannot fit 'N' into an index-sized integer")
    if (typeof r === "bigint" ? (r > 9223372036854775807n || r < -9223372036854775808n)
        : (r >= 9223372036854775808 || r < -9223372036854775808)) {
        throw new OverflowError(`cannot fit '${__pyTypeName(v)}' into an index-sized integer`);
    }
    __repCount.x = typeof r === "bigint" ? r : BigInt(r); // the EXACT count (one `__index__` call), for __repBound
    return typeof r === "bigint" ? Number(r) : __mulRepCount(r);
};
// #595 r2: fill `out` (already sized to src.length * count) with `count` copies of `src` by
// doubling -- O(log count) copies, never a per-copy call (`bytearray(b'x') * 2**27` is 27 copies).
function __bytesFill(out, src, count) {
    const L = src.length, total = L * count;
    if (total === 0) return out;
    // (the typed-array primitives by their own prototype: a subclass's Python method named `set`
    // never answers a storage operation)
    Uint8Array.prototype.set.call(out, src, 0);
    for (let done = L; done < total;) {
        const k = Math.min(done, total - done);
        Uint8Array.prototype.copyWithin.call(out, done, 0, k);
        done += k;
    }
    return out;
}

// Wave-15 F9 (cat-C, NARROWED): the `-`/`/`/`//`/`%`/`**` slow paths must
// accept ONLY numeric operands — int/float/bool (bool ⊂ int), i.e. JS
// number/bigint/boolean. The old fallbacks coerced numeric STRINGS and
// singleton ARRAYS through Number()/BigInt() (`"4" // 2` → 2, `[4] // 2` →
// 2, `"4" - 2` → 2), where CPython raises TypeError. Called AFTER dunder
// dispatch and after the legitimate non-numeric overloads (set ops), so
// user classes and valid Python surfaces are untouched. Handles None too
// (__pyTypeName(None) is 'NoneType'). Mirrors the #320/#343 __reqBitInt
// discipline for the bitwise family. E2 (#466): the throw is delegated to
// __binOpTypeError, the ONE binary-op operand-type authority, so every
// helper renders identical CPython messages; `+` (pyAdd) and `*` (pyMul)
// route their own fall-throughs to the same authority (their valid
// non-numeric surfaces — concat, replication — are checked in-helper).
const __arithNumOk = (x) =>
    typeof x === "number" || typeof x === "bigint" || typeof x === "boolean"
    || (x != null && x.__pyfloat__ === true);
function __reqArithNum(op, a, b) {
    if (!__arithNumOk(a) || !__arithNumOk(b)) __binOpTypeError(op, a, b);
}
// Wave-15 F4: bool ⊂ int — when the OTHER operand is also numeric/bool,
// coerce a bool operand to its int value (True→1, False→0) BEFORE any
// arithmetic, so bool-with-BigInt takes the exact __intBin path
// (`True + 9007199254740993` must be 9007199254740994 — raw JS would
// throw "Cannot mix BigInt" on `+` and round through Number() on the
// other slow paths). Non-numeric partners are untouched, so dunder
// dispatch and the (deferred, workstream) str/list behavior of `+`/`*`
// are exactly as before.
const __boolNum = (x) => (x ? 1 : 0);

// F3-r2 (v0.2.4): THE "interpreted as an integer" validator — CPython's
// __index__ protocol (PyNumber_Index), used wherever a value must BE an int
// (int() base, round() ndigits, __index__-bearing receivers). Replaces the
// r1 __numProtoOk valueOf heuristic, which accepted ANY overridden-valueOf
// object (a JS-coercion test, not Python's protocol). Accepts: bool (⊂ int),
// int (integer Number of any magnitude / BigInt), or an object exposing
// __index__ whose result is an int (bool result accepted — CPython 3.12
// takes it with a DeprecationWarning). A float — native non-integer, or
// boxed — a str, None, or a protocol-less object raises CPython's exact
// TypeError; a bad __index__ result raises "__index__ returned non-int".
export function __pyAsIndexInt(v) {
    if (typeof v === "boolean") return v ? 1 : 0;
    if (typeof v === "bigint") return v;
    if (typeof v === "number") {
        if (Number.isInteger(v)) return v;
        throw new TypeError_("'float' object cannot be interpreted as an integer");
    }
    // 609c M2: an int subclass instance IS an int -- CPython's PyNumber_Index returns its value
    // without calling an `__index__` override
    if (v != null && typeof v === "object" && v[__PY_SUBKIND] === "int") return __pyUnbox(v);
    // #530 r3: THE `__index__` SLOT (present whatever its value: `__index__ = None` raises
    // "'NoneType' object is not callable"); a float box has none (a float SUBCLASS defining one has)
    const m = v != null && v.__pyfloat__ !== true ? __pyTypeSlot(v, "__index__") : undefined;
    if (m !== undefined) {
        const r = __pySlotCall(v, m);
        if (typeof r === "bigint") return r;
        if (typeof r === "number" && Number.isInteger(r)) return r;
        // a strict int subclass (bool, a user int subclass): CPython takes its value with a
        // DeprecationWarning (no warnings machinery here: taken silently)
        if (typeof r === "boolean") return r ? 1 : 0;
        if (r !== null && typeof r === "object" && r[__PY_SUBKIND] === "int") return __pyUnbox(r);
        throw new TypeError_(`__index__ returned non-int (type ${__pyTypeName(r)})`);
    }
    throw new TypeError_(`'${__pyTypeName(v)}' object cannot be interpreted as an integer`);
}
/** #530 r3: THE index check (CPython's _PyIndex_Check): an int / bool / int subclass, or a value
 *  whose TYPE has an `__index__` slot (any value; the float box has none). */
export function __pyIndexCheck(v) {
    const t = typeof v;
    if (t === "boolean" || t === "bigint") return true;
    if (t === "number") return Number.isInteger(v);
    if (v === null || v === undefined || (t !== "object" && t !== "function") || v.__pyfloat__ === true) return false;
    return v[__PY_SUBKIND] === "int" || __pyTypeSlot(v, "__index__") !== undefined;
}

// #529: int(str|bytes, base) — CPython's _PyLong_FromUnicodeObject +
// PyLong_FromString, to the full spec:
//   * str only: every Unicode decimal digit (Nd) becomes its ASCII digit and
//     every non-ASCII whitespace char a space; any other non-ASCII char is
//     invalid (`int('\u0661\u0662', 16)` → 0x12; `int('\xb2')` raises).
//     bytes are ASCII-only (non-ASCII bytes are invalid).
//   * strip C-isspace (' \t\n\v\f\r'; NOT \x1c-\x1f), one optional sign;
//   * base 16/8/2 accept their `0x`/`0o`/`0b` prefix (any case); base 0 takes
//     the base FROM the prefix, else 10 — where a leading `0` means the
//     literal must be all zeros (`int('010', 0)` raises, `'0_0'` is 0);
//   * one `_` may follow a prefix; otherwise `_` only BETWEEN digits;
//   * digits 0-9/a-z/A-Z valued < base; exact BigInt accumulation for EVERY
//     base (the old parseInt path lost precision past 2**53 for bases like 36);
//   * a non-power-of-two base caps the digit count at the I6 limit cell
//     (sys.get_int_max_str_digits(), default 4300) with CPython's ValueError,
//     checked after the literal validates;
//   * the error message names the ORIGINAL base and repr, repr capped at 200
//     chars (`%.200R`).
// A.4-U (requirements 3.4, D-S14b): a str argument goes through T-NUM (ucd.js __ucdTransformNumeric: the PROPS
// space bit -> ' ', the decimal value -> its ASCII digit, any other cp >= 127 -> '?' and a cut), never the host's
// \p{Nd}; the bytes arm keeps its ASCII rule.
function __pyIntDigit(c) {
    const o = __pyFnCall(__pyExcHost(c.charCodeAt), c, 0);
    if (o >= 48 && o <= 57) return o - 48;
    if (o >= 97 && o <= 122) return o - 87;
    if (o >= 65 && o <= 90) return o - 55;
    return 99;
}
// I6 (spec 15-10-26-lib-bigint-completion): THE int<->decimal-text digit limit. ONE cell, read by
// every conversion between an int and its text in a base that is not a power of two (both
// directions), set by `sys.set_int_max_str_digits` (0 = unlimited). CPython's default is 4300
// (sys.int_info.default_max_str_digits). The int->text half of the pair lands with M3.
// The cell is REALM-wide (a registered-symbol slot on globalThis): a `pyths run` program's inline
// runtime and the package stdlib modules it imports (`sys`, `json`) are separate module instances,
// and both must read the one cell `sys.set_int_max_str_digits` writes.
export const __INT_MAX_STR_DIGITS = ((k, make) => { const g = globalThis, v = g[k]; if (v !== undefined && v !== null) return v; const s = make(); try { g[k] = s; } catch { /* a global that takes no new property (non-extensible, sealed, frozen, the key read-only): this module keeps its own */ } return s; })(Symbol.for("pythscribe.int_max_str_digits"), () => ({ v: 4300 }));
const __INT_DIGIT_COUNT = { n: 0 }; // V-B10 (ii): digit-limit evaluations (0 on a small-int run)
export { __INT_DIGIT_COUNT };
// The text->int limit check: `ndigits` is the count of digits of the literal (sign, `_` and
// whitespace excluded), CPython's message verbatim.
export function __pyIntTextLimit(ndigits) {
    __INT_DIGIT_COUNT.n++;
    const lim = __INT_MAX_STR_DIGITS.v;
    if (lim > 0 && ndigits > lim) {
        throw new ValueError(
            `Exceeds the limit (${lim} digits) for integer string conversion: value has ${ndigits} digits; use sys.set_int_max_str_digits() to increase the limit`);
    }
}
// THE text->int authority for a validated ASCII decimal literal (`-?[0-9]+`, no `_`): the digit
// limit, then the exact value under the I2 representation (Number if safe, else BigInt).
export function __pyIntFromDec(text) {
    const neg = __pyFnCall(__pyExcHost(text.charCodeAt), text, 0) === 45;
    __pyIntTextLimit(text.length - (neg ? 1 : 0));
    return __norm(BigInt(text));
}
// THE int->text authority (base 10; I6). A safe-integer Number has at most 16 digits, so the
// magnitude test IS its whole check (no digit count: V-B10). A BigInt (or an inbound unsafe integer
// Number) is checked against THE cell: past the limit it is CPython's ValueError, raised before the
// conversion when the bit length alone proves it (as CPython does), else after counting the digits.
const __LOG10_2 = Math.log10(2);
function __pyIntTextOver(lim) {
    return new ValueError(
        `Exceeds the limit (${lim} digits) for integer string conversion; use sys.set_int_max_str_digits() to increase the limit`);
}
export function __pyIntToDec(n) {
    if (typeof n === "number" && Number.isSafeInteger(n)) return String(n);
    const b = typeof n === "bigint" ? n : BigInt(n);
    __INT_DIGIT_COUNT.n++;
    const lim = __INT_MAX_STR_DIGITS.v;
    const neg = b < 0n;
    const a = neg ? -b : b;
    if (lim > 0) {
        // a k-bit magnitude has at least floor((k - 1) * log10 2) + 1 digits (the epsilon keeps the
        // pre-check conservative; the exact count below decides)
        const bits = __bigBitLen(a);
        if (bits > 1 && Math.floor((bits - 1) * __LOG10_2 - 1e-9) + 1 > lim) throw __pyIntTextOver(lim);
    }
    const s = __pyFnCall(__pyExcHost(a.toString), a);
    if (lim > 0 && s.length > lim) throw __pyIntTextOver(lim);
    return neg ? "-" + s : s;
}
function __pyIntFromString(src, base, isBytes, reprText) {
    __PY_PORT_ENTRIES.n++;
    // %.200R keeps the first 200 CODE POINTS of the repr (a unit slice could split a pair, D-S14b); a str's repr is
    // built only for the error (`reprText` undefined: the repr of `src`)
    const bad = () => new ValueError(
        `invalid literal for int() with base ${base}: ${__cpSlice(reprText ?? pyRepr(src), 200)}`);
    let s;
    if (isBytes) {
        s = "";
        for (const ch of src) s += __pyFnCall(__pyExcHost(ch.charCodeAt), ch, 0) < 128 ? ch : "?";
    } else {
        s = __ucdTransformNumeric(src);
    }
    const sp = (c) => c === " " || c === "\t" || c === "\n" || c === "\v" || c === "\f" || c === "\r";
    let i = 0;
    let n = s.length;
    while (i < n && sp(s[i])) i++;
    while (n > i && sp(s[n - 1])) n--;
    let neg = false;
    if (s[i] === "+" || s[i] === "-") {
        neg = s[i] === "-";
        i++;
    }
    let b = base;
    let prefixed = false;
    if (s[i] === "0" && i + 1 < n) {
        const p = (($r) => __pyFnCall(__pyExcHost($r.toLowerCase), $r))(s[i + 1]);
        if ((p === "x" && (b === 16 || b === 0)) || (p === "o" && (b === 8 || b === 0))
            || (p === "b" && (b === 2 || b === 0))) {
            b = p === "x" ? 16 : p === "o" ? 8 : 2;
            i += 2;
            prefixed = true;
        }
    }
    let allZeros = false;
    if (b === 0) {
        allZeros = s[i] === "0";
        b = 10;
    }
    if (prefixed && s[i] === "_") i++;
    const body = __pyFnCall(__pyExcHost(s.slice), s, i, n);
    if (body.length === 0 || body[0] === "_" || body[body.length - 1] === "_" || __pyFnCall(__pyExcHost(body.includes), body, "__")) {
        throw bad();
    }
    let ndigits = 0;
    for (const c of body) {
        if (c === "_") continue;
        const d = __pyIntDigit(c);
        if (d >= b || (allZeros && d !== 0)) throw bad();
        ndigits++;
    }
    if ((b & (b - 1)) !== 0) __pyIntTextLimit(ndigits); // I6: THE limit cell (sys.set_int_max_str_digits)
    const clean = __pyFnCall(__pyExcHost(body.replace), body, /_/g, "");
    let big;
    if (b === 10) big = BigInt(clean);
    else if (b === 16) big = BigInt("0x" + clean);
    else if (b === 8) big = BigInt("0o" + clean);
    else if (b === 2) big = BigInt("0b" + clean);
    else {
        const B = BigInt(b);
        big = 0n;
        for (const c of clean) big = big * B + BigInt(__pyIntDigit(c));
    }
    if (neg) big = -big;
    return big >= -9007199254740991n && big <= 9007199254740991n ? Number(big) : big;
}

/** PyLong_FromString's base-10 answer for an exact str of at most 24 units (a length test first: the arm reads at most
 *  24 units of any input before it answers or gives up) and at most 15 after `Py_ISSPACE` and the sign: the value
 *  when the rest is ASCII digits (T-NUM is the identity on ASCII; no underscore; far under the digit limit; exact in a
 *  double); `null` (invalid) at an ASCII unit below 127 that is no digit, `_` or `Py_ISSPACE` (T-NUM keeps it, and no
 *  later unit can make the literal valid); else `undefined` (the port decides). */
function __pyIntAsciiDec(s) {
    if (s.length > 24) return undefined;
    let i = 0, j = s.length, c = 0;
    while (i < j && ((c = s.charCodeAt(i)) === 32 || (c >= 9 && c <= 13))) i++;
    while (j > i && ((c = s.charCodeAt(j - 1)) === 32 || (c >= 9 && c <= 13))) j--;
    c = s.charCodeAt(i);
    const neg = c === 45;
    if (neg || c === 43) i++;
    if (j - i < 1 || j - i > 15) return undefined;
    let v = 0;
    for (; i < j; i++) {
        const c = s.charCodeAt(i), d = c - 48;
        if (d < 0 || d > 9) return c >= 127 || c === 95 || c === 32 || (c >= 9 && c <= 13) ? undefined : null;
        v = v * 10 + d;
    }
    return neg ? 0 - v : v; // (an int is never -0: `int('-0')` is 0)
}

// F3 (v0.2.4): bytes-like receivers are legal for int()/float()
// (int(b'12') → 12, float(b'1.5') → 1.5) — decode as ASCII/latin-1 and
// take the string path. Returns null for non-bytes; otherwise the decoded
// string plus the CPython b'…' repr for error messages.
function __bytesArgDecode(x) {
    if (__pyBytesKind(x) === null) return null;
    let s = "";
    for (let i = 0; i < x.length; i++) s += String.fromCharCode(x[i]);
    return { s, repr: pyRepr(x) };
}

/**
 * F4: Python-compatible float() conversion.
 *
 * `Number("inf")` yields NaN, but Python's `float("inf")` is real Infinity.
 * Python accepts `inf`, `infinity`, `nan` (case-insensitive) with an optional
 * sign and surrounding whitespace, and raises ValueError on any other
 * non-numeric string (JS `Number("")`/`Number("0x10")` would silently return
 * 0/16). Numeric inputs pass straight through `Number`.
 */
/** Strip CPython's ASCII C-whitespace (Py_ISSPACE: \t \n \v \f \r and space) from both ends -- the float()
 * rule after T-NUM; a scan, not a regex replace (the per-call cost of the common no-whitespace case is two loads). */
function __asciiCStrip(t) {
    const ws = (c) => c === 32 || (c >= 9 && c <= 13);
    let i = 0, j = t.length;
    while (i < j && ws(__pyFnCall(__pyExcHost(t.charCodeAt), t, i))) i++;
    while (j > i && ws(__pyFnCall(__pyExcHost(t.charCodeAt), t, j - 1))) j--;
    return i === 0 && j === t.length ? t : __pyFnCall(__pyExcHost(t.slice), t, i, j);
}

export function pyFloat(x) {
    // #490/#483: ONE binding authority (guard -> bind -> re-enter with the Python argc).
    if (arguments.length > 1 || __pyIsKw(arguments[arguments.length - 1])) return pyFloat(...__pyArgBind("float", arguments));
    // #490: nullary `float()` is 0.0 (CPython's default). Keyed on argument
    // COUNT — `float(None)` (null) and `float(x?.m())` (undefined) both pass
    // one argument and must raise; only a true zero-arg call is 0.0.
    if (arguments.length === 0) return __pyF(0);
    if (typeof x === "boolean") return __pyF(x ? 1 : 0);
    // 609c M2: a str box without a `__float__` of its own converts its DATA, as CPython
    // (#530 r3: PyNumber_Float asks the slots first -- a str subclass with `__index__` converts through it)
    if (x !== null && typeof x === "object" && x[__PY_SUBKIND] === "str" && __pyTypeSlot(x, "__float__") === undefined && !__pyIndexCheck(x)) x = __pyStrData(x);
    // #493a M2 (negzero root fix): identity on an unboxed Number. A float -0.0 read from a
    // Float64Array / host array is an UNBOXED -0 and keeps its sign. (No int is -0: every int
    // producer returns the int 0 for a zero result; see the note above __norm.)
    if (typeof x === "number") return __pyF(x);
    if (x != null && x.__pyfloat__ === true) return x;
    // #319: float(huge_int) overflows to OverflowError in CPython, not inf.
    if (typeof x === "bigint") return __pyF(__reqNum(x));
    // F3 (v0.2.4): bytes-like → decode and parse like a string, with the
    // b'…' repr preserved in the ValueError message.
    let __bytesRepr = null;
    const __dec = __bytesArgDecode(x);
    if (__dec !== null) {
        __bytesRepr = __dec.repr;
        x = __dec.s;
    }
    if (typeof x === "string") {
        // A.4-U (requirements 3.4, D-S4/D-L1/D-L2): a str goes through T-NUM first (U+FEFF is not a space; U+0085,
        // U+3000 and the Unicode decimals are), then CPython strips ASCII C-whitespace only; a BYTES receiver skips
        // T-NUM (float(b'\xa01.5') raises). Never JS trim() (it strips U+FEFF).
        const t = __asciiCStrip(__bytesRepr !== null ? x : __ucdTransformNumeric(x));
        const m = /^([+-]?)(inf|infinity|nan)$/i.exec(t);
        if (m) {
            // J2a r4: the sign of a NaN is kept (CPython's _Py_parse_inf_or_nan: `-nan` is a negative NaN)
            if (__pyFnCall(__pyExcHost(m[2].toLowerCase), m[2]) === "nan") return m[1] === "-" ? -NaN : NaN;
            return __pyF(m[1] === "-" ? -Infinity : Infinity);
        }
        // #342: PEP 515 underscore digit separators — allowed only BETWEEN two
        // digits (no leading/trailing/double, none adjacent to '.'/'e'/sign).
        // Validate, then strip before Number().
        let t2 = t;
        if (__pyFnCall(__pyExcHost(t.indexOf), t, "_") !== -1) {
            const isDig = (c) => c >= 48 && c <= 57;
            for (let i = 0; i < t.length; i++) {
                if (__pyFnCall(__pyExcHost(t.charCodeAt), t, i) === 95 /* _ */
                    && !(isDig(__pyFnCall(__pyExcHost(t.charCodeAt), t, i - 1)) && isDig(__pyFnCall(__pyExcHost(t.charCodeAt), t, i + 1)))) {
                    throw new ValueError(`could not convert string to float: ${__bytesRepr ?? pyRepr(x)}`);
                }
            }
            t2 = __pyFnCall(__pyExcHost(t.replace), t, /_/g, "");
        }
        // Reject empty / non-numeric strings the way CPython does, rather
        // than inheriting JS's lenient Number() coercions.
        if (t2 === "" || !/^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$/.test(t2)) {
            throw new ValueError(`could not convert string to float: ${__bytesRepr ?? pyRepr(x)}`);
        }
        return __pyF(Number(t2));
    }
    // #530 r3: THE port of CPython's PyNumber_Float (Objects/abstract.c) past the str / bytes arms:
    //   * the TYPE's `__float__` SLOT (__pyTypeSlot: present whatever its value -- `__float__ = None`
    //     raises, never falls through to `__index__`), its result THE float-result check
    //     (__pyFloatResult: an exact float or a float subclass, else "T.__float__ returned non-float");
    //   * a float subclass with no override: its storage (the inherited float.__float__);
    //   * else the `__index__` slot (PyNumber_Index), the int as a float (__reqNum: OverflowError
    //     past the double range);
    //   * else PyFloat_FromString's TypeError.
    if (x != null) {
        const m = __pyTypeSlot(x, "__float__");
        if (m !== undefined) {
            // J2a r4 (identity): an EXACT float result is returned itself (PyNumber_Float's
            // PyFloat_CheckExact(res) arm); a float subclass result becomes a new exact float
            const r = __pySlotCall(x, m);
            return __pyIsExactFloat(r) ? r : __pyF(__pyFloatResult(x, r));
        }
        if (typeof x === "object" && x[__PY_SUBKIND] === "float") return __pyF(Number(__pyUnbox(x)));
        if (__pyIndexCheck(x)) return __pyF(__reqNum(__pyAsIndexInt(x)));
    }
    throw new TypeError_(
        `float() argument must be a string or a real number, not '${__pyTypeName(x)}'`,
    );
}

/**
 * Python-compatible int() conversion (issue #82).
 *
 * `Math.trunc(Number("abc"))` silently returns NaN; CPython raises
 * `ValueError: invalid literal for int() with base 10: 'abc'`. String
 * validation follows CPython: surrounding whitespace and a sign are
 * allowed, underscores are allowed BETWEEN digits, everything else is a
 * ValueError. Large numeric strings stay exact (BigInt-backed) and are
 * demoted to Number when they fit the safe-integer range — matching the
 * hybrid int representation used everywhere else. Floats truncate toward
 * zero; NaN/Infinity raise like CPython.
 */
export function pyInt(x, base) {
    // #490: nullary `int()` is 0 (CPython's default). Keyed on the ARGUMENT
    // COUNT, not on `x === undefined`: `int(None)` (null) and `int(x?.m())`
    // (an optional-chain short-circuit → undefined, still Python None) both
    // pass ONE argument and must raise, so only a true zero-arg call is 0.
    if (arguments.length > 2 || __pyIsKw(arguments[arguments.length - 1])) {
        // #490/#483: ONE binding authority; `int(base=16)` alone is CPython's
        // "missing string argument" (x absent, base bound).
        const b = __pyArgBind("int", arguments);
        if (b.length === 2 && !(0 in b)) throw new TypeError_("int() missing string argument");
        return pyInt(...b);
    }
    if (arguments.length === 0) return 0;
    if (typeof x === "string" && base === undefined) {
        const v = __pyIntAsciiDec(x);
        if (v === null) throw new ValueError(`invalid literal for int() with base 10: ${__cpSlice(pyRepr(x), 200)}`);
        if (v !== undefined) return v;
    }
    // 609c M2: a str box without an `__int__` of its own converts its DATA, as CPython
    // (#530 r3: PyNumber_Long asks the slots first -- a str subclass with `__index__` converts through it)
    // J2a r4: with an EXPLICIT base CPython never asks the slots (long_new_impl: a str is parsed by
    // PyLong_FromUnicodeObject) -- `int(S('101'), 2)` is 5 even when S defines `__index__`
    if (x !== null && typeof x === "object" && x[__PY_SUBKIND] === "str"
        && (base !== undefined || (__pyTypeSlot(x, "__int__") === undefined && !__pyIndexCheck(x)))) x = __pyStrData(x);
    // F3-r2 (v0.2.4): explicit-base form — CPython validates the BASE first
    // (via __index__: int('101', 2.0) → "'float' object cannot be interpreted
    // as an integer", int('101', 99) → the base-range ValueError), THEN
    // requires a str/bytes receiver (int(7, 2) → "int() can't convert
    // non-string with explicit base"; the old code ran the numeric branch
    // before ever looking at base, so int(7, 2) silently returned 7).
    let b = 10;
    if (base !== undefined) {
        b = __pyAsIndexInt(base);
        if (typeof b === "bigint") b = Number(b);
        if (b !== 0 && (b < 2 || b > 36)) {
            throw new ValueError("int() base must be >= 2 and <= 36, or 0");
        }
        if (typeof x !== "string" && !(x instanceof String) && __pyBytesKind(x) === null) {
            throw new TypeError_("int() can't convert non-string with explicit base");
        }
    }
    if (typeof x === "boolean") return x ? 1 : 0;
    if (typeof x === "bigint") return x;
    // Option-B spike: unwrap a boxed float before the number branch.
    if (x != null && x.__pyfloat__ === true) x = __pyFnCall(__pyExcHost(x.valueOf), x);
    // F3 (v0.2.4): bytes-like → decode and parse like a string
    // (int(b'12') → 12, int(b'ff', 16) → 255), with the b'…' repr
    // preserved in the ValueError message.
    let __bytesRepr = null;
    const __dec = __bytesArgDecode(x);
    if (__dec !== null) {
        __bytesRepr = __dec.repr;
        x = __dec.s;
    }
    if (typeof x === "number") {
        if (Number.isNaN(x)) throw new ValueError("cannot convert float NaN to integer");
        if (!Number.isFinite(x)) throw new OverflowError("cannot convert float infinity to integer");
        // Authority: canonical int form — Number iff safe, else exact BigInt
        // (int(1e300) is CPython's exact huge int, not an unsafe Number).
        // PyLong_FromDouble casts to a C long: int(-0.5) and int(-0.0) are the int 0, never -0.
        const t = Math.trunc(x);
        return Number.isSafeInteger(t) ? t + 0 : BigInt(t);
    }
    if (typeof x === "string" || x instanceof String) {
        return __pyIntFromString(String(x), b, __bytesRepr !== null, __bytesRepr ?? undefined);
    }
    // F3-r2 (v0.2.4): the Python numeric protocol, not a valueOf heuristic —
    // PyNumber_Long order: __int__ first (validated: the result must BE an
    // int — an __int__ returning 1.5 raises "__int__ returned non-int (type
    // float)"; a bool result is accepted as its int value, bool ⊂ int), then
    // __index__ (validated by __pyAsIndexInt). Decimal/Fraction implement
    // exact BigInt-backed __int__ (stdlib) — no more 2^53 precision loss
    // through Number(). A bare-valueOf object (the r1 __numProtoOk
    // allowance) raises the receiver TypeError like any protocol-less value.
    // #530 r3: THE `__int__` / `__index__` SLOTS (PyNumber_Long: a present slot is called whatever its
    // value -- `__int__ = None` raises, never falls through)
    const __im = x != null ? __pyTypeSlot(x, "__int__") : undefined;
    if (__im !== undefined) {
        const r = __pySlotCall(x, __im);
        if (typeof r === "boolean") return r ? 1 : 0;
        if (typeof r === "bigint") return r;
        if (typeof r === "number" && Number.isInteger(r)
            && (r == null || r.__pyfloat__ !== true)) {
            return r;
        }
        if (r !== null && typeof r === "object" && r[__PY_SUBKIND] === "int") return __pyUnbox(r); // (DeprecationWarning arm)
        throw new TypeError_(`__int__ returned non-int (type ${__pyTypeName(r)})`);
    }
    if (__pyIndexCheck(x)) return __pyAsIndexInt(x);
    throw new TypeError_(
        `int() argument must be a string, a bytes-like object or a real number, not '${__pyTypeName(x)}'`,
    );
}

/**
 * Python `divmod(a, b)` → tuple `(a // b, a % b)` with CPython's
 * floor-division/sign-of-divisor semantics and error messages
 * (issue #90).
 */
export function pyDivmod(a, b) {
    // CPython's divmod() is the nb_divmod slot (Objects/abstract.c:PyNumber_Divmod -> binary_op1): a type's
    // `__divmod__` / `__rdivmod__` answers first (decimal.Decimal, a user class); when both decline it is
    // "unsupported operand type(s) for divmod()" (a `__floordiv__` + `__mod__` pair is not a divmod)
    if (!(__numeric(a) && __numeric(b))) {
        const r = __pyBinDunder(a, b, "__divmod__", "__rdivmod__");
        if (r !== __pyNotImplemented) return r;
        if (!(__arithNumOk(a) && __arithNumOk(b))) __binOpTypeError("divmod()", a, b);
    }
    if ((__isFloat(a) || __isFloat(b)) && Number(b) === 0) {
        // CPython 3.14 unified every ZeroDivisionError from a division/modulo
        // to the single message "division by zero" (was "float divmod()").
        throw new ZeroDivisionError("division by zero");
    }
    return pyTuple(pyFloorDiv(a, b), pyMod(a, b));
}
__lincRegisterBuiltins(() => ({ divmod: pyDivmod })); // the builtin NAME's function object

/**
 * Python `sum(iterable, start=0)` — honors the positional AND keyword
 * `start` forms (issue #94; previously both were silently discarded).
 * #661: a port of CPython 3.14.7's builtin_sum_impl (bltinmodule.c): the
 * int, float and complex fast paths (the float and complex ones with
 * Neumaier compensated summation) and the generic `pyAdd` loop, in
 * CPython's order (plans/RCA_661.md).
 */
export function pySum(iterable, startArg) {
    // #490/#483: the keyword channel is the MARKED carrier (never a shape
    // sniff — `sum([1], {'start': 5})` adds a dict, a TypeError in CPython).
    // sum(iterable, /, start=0).
    // (`sum(x)`, one positional argument that is no keyword carrier: what the binding below makes of it, directly)
    let start = 0;
    if (arguments.length !== 1 || __pyIsKw(iterable)) {
        const args = Array.prototype.slice.call(arguments);
        const kw = __pyKwTail("sum", args, ["start"]);
        if (kw !== null) __pyFnCall(__pyExcHost(args.pop), args);
        if (args.length < 1) throw new TypeError_(`sum() takes at least 1 positional argument (${args.length} given)`);
        const hasKwStart = kw !== null && Object.prototype.hasOwnProperty.call(kw, "start");
        const given = args.length + (hasKwStart ? 1 : 0);
        if (given > 2) throw new TypeError_(`sum() takes at most 2 arguments (${given} given)`);
        iterable = args[0];
        if (hasKwStart) start = kw.start;
        else if (args.length === 2) start = args[1];
    }
    // Python/bltinmodule.c::builtin_sum_impl (v3.14.7): `iter = PyObject_GetIter(iterable)` FIRST, unconditionally;
    // only THEN `PyUnicode_Check(result)` / `PyBytes_Check` / `PyByteArray_Check` refuse a str / bytes / bytearray
    // start (the iterator released unadvanced). Those checks read the TYPE's flags: they run no program code and no
    // attribute can change them. Here: a primitive string, a str-subclass instance by the runtime's kind symbol
    // (__PY_SUBKIND, a key no Python name reaches), a bytearray by its class, any other Uint8Array a bytes. A value
    // with no [Symbol.iterator] goes through the loop authority (a plain-object dict iterates its keys; anything else
    // is CPython's "'T' object is not iterable").
    let src = iterable;
    if (src == null || typeof src[Symbol.iterator] !== "function") src = pyForIter(src);
    const it = __pyFnCall(__pyExcHost(src[Symbol.iterator]), src); // PyObject_GetIter (its exceptions first)
    let refuse = null;
    if (typeof start === "string" || (start !== null && typeof start === "object" && start[__PY_SUBKIND] === "str"))
        refuse = "sum() can't sum strings [use ''.join(seq) instead]";
    else if (start instanceof PyByteArray) refuse = "sum() can't sum bytearray [use b''.join(seq) instead]";
    else if (start instanceof Uint8Array) refuse = "sum() can't sum bytes [use b''.join(seq) instead]";
    if (refuse !== null) throw new TypeError_(refuse);
    src = { [Symbol.iterator]: () => it };
    // #661: the rest of builtin_sum_impl, ported as ONE unit (plans/RCA_661.md s3-s4; the [sum:*] tags are its port
    // table). CPython runs sequential blocks -- the int fast path, the float fast path, the complex fast path, the
    // generic `PyNumber_Add` loop -- each entered at most once, never re-entered. Here they are the states of `mode`
    // in ONE `for...of`, so the iterator protocol is main's (a raise mid-way closes the iterator, as `for...of` does;
    // CPython finalizes it by refcount at the same point). The float and complex blocks accumulate with Neumaier's
    // compensated sum (`cs_add`), so their value is NOT left-to-right `+`. `pyAdd` is called exactly where CPython
    // calls `PyNumber_Add`: on a block's first unadmitted item (with the block's result so far), and in the generic loop.
    // EVERY classification below (of the start, of each item, of a fallback's result) is trap-free and getter-free:
    // `typeof`, and private-brand tests only -- a registered float box (__pyFloatBoxHas), the exact complex
    // (PyComplex.__pyIsExact), an int / float subclass box (__pyBoxKindOf / __pyBoxValueOf). It never reads a
    // property, a symbol or a prototype of the value, so no Python property, host getter or Proxy trap runs
    // (CPython's Py*_CheckExact / Py*_Check read the type and run no code; r2 / r3, Codex). The str / bytes refusals
    // above are main's, unchanged.
    let acc = start, mode = 4; // 0 int, 1 int as BigInt, 2 float, 3 complex, 4 generic [sum:G]
    let ir = 0, irBig = 0n, hi = 0, lo = 0, ihi = 0, ilo = 0;
    // [sum:I0] PyLong_CheckExact(result) (a bool or an int-subclass start never enters) and PyLong_AsLongAndOverflow
    // without overflow (a C `long`, LP64: an int Number always fits; a BigInt within __SUM_LONG_MIN_N..MAX_N)
    if (typeof start === "number") {
        if (Number.isInteger(start)) {
            if (start >= __SUM_LONG_MIN && start < __SUM_LONG_LIM) { mode = 0; ir = start; }
        } else { mode = 2; hi = start; } // [sum:F0] PyFloat_CheckExact(result) (a non-integral Number): cs_from_double
    } else if (typeof start === "bigint") {
        if (start >= __SUM_LONG_MIN_N && start <= __SUM_LONG_MAX_N) { mode = 1; irBig = start; }
    } else if (__sumFloatBox(start) !== undefined) { // [sum:F0] PyFloat_CheckExact(result) (the integral float box)
        mode = 2; hi = __sumFloatBox(start);
    } else if (__sumIsExactComplex(start)) { // [sum:C0] PyComplex_CheckExact(result): PyComplex_AsCComplex
        mode = 3; hi = __sumRe(start); ihi = __sumIm(start);
    }
    for (const item of src) {
        if (mode === 0) {
            // [sum:I1] PyLong_CheckExact(item) || PyBool_Check(item), its value a C `long` (compact, or
            // PyLong_AsLongAndOverflow without overflow); [sum:I2] i_result + b inside Py_ssize_t
            let b;
            if (typeof item === "number") {
                if (Number.isInteger(item) && item >= __SUM_LONG_MIN && item < __SUM_LONG_LIM) b = item;
            } else if (typeof item === "boolean") b = item ? 1 : 0;
            else if (typeof item === "bigint" && item >= __SUM_LONG_MIN_N && item <= __SUM_LONG_MAX_N) {
                const r = BigInt(ir) + item; // the same int block, accumulated exactly in BigInt from here
                if (r >= __SUM_SSIZE_MIN && r <= __SUM_SSIZE_MAX) { irBig = r; mode = 1; continue; } // [sum:I2]
            }
            if (b !== undefined) {
                const r = ir + b;
                if (Number.isSafeInteger(r)) { ir = r; continue; }
                // i_result left the exact Number range: the same int block, accumulated exactly in BigInt, while the
                // total stays inside Py_ssize_t [sum:I2]
                const rb = BigInt(ir) + BigInt(b);
                if (rb >= __SUM_SSIZE_MIN && rb <= __SUM_SSIZE_MAX) { irBig = rb; mode = 1; continue; }
            }
            // [sum:I3] not an exact int / bool, or a value past a C long: PyLong_FromSsize_t(i_result), ONE
            // PyNumber_Add, and the int block is left for good
            acc = pyAdd(ir, item);
        } else if (mode === 1) {
            let b;
            if (typeof item === "number") {
                if (Number.isInteger(item) && item >= __SUM_LONG_MIN && item < __SUM_LONG_LIM) b = BigInt(item);
            } else if (typeof item === "boolean") b = item ? 1n : 0n;
            else if (typeof item === "bigint" && item >= __SUM_LONG_MIN_N && item <= __SUM_LONG_MAX_N) b = item;
            if (b !== undefined) {
                const r = irBig + b;
                if (r >= __SUM_SSIZE_MIN && r <= __SUM_SSIZE_MAX) { irBig = r; continue; } // [sum:I2]
            }
            acc = pyAdd(__norm(irBig), item); // [sum:I3]
        } else if (mode === 2) {
            // [sum:F1] PyFloat_CheckExact(item) (a non-integral Number or the float box; an integral Number is an
            // int whose PyLong_AsDouble is itself: [sum:F2]); [sum:F2] PyLong_Check(item) -> PyLong_AsDouble
            let x;
            if (typeof item === "number") x = item;
            else if ((x = __sumFloatBox(item)) === undefined) x = __sumLongAsDouble(item);
            if (x !== undefined) {
                let t = hi + x; // cs_add; a NaN `total.hi + x` is the reference build's (__cNaNOp: SSE2's first NaN operand)
                if (t !== t) t = __cNaNOp(hi, x);
                if (Math.abs(hi) >= Math.abs(x)) lo += (hi - t) + x; else lo += (x - t) + hi;
                hi = t;
                continue;
            }
            // [sum:F3] PyFloat_FromDouble(cs_to_double), ONE PyNumber_Add, the float block left for good (a float
            // subclass item comes here: its __radd__ answers first)
            acc = pyAdd(__pyF(__csToDouble(hi, lo)), item);
            mode = 4;
            if (__sumIsExactComplex(acc)) { mode = 3; hi = __sumRe(acc); lo = 0; ihi = __sumIm(acc); ilo = 0; }
            continue;
        } else if (mode === 3) {
            // [sum:C1] PyComplex_CheckExact(item): both parts; [sum:C2] PyLong_Check -> PyLong_AsDouble, real part;
            // [sum:C3] PyFloat_Check (float subclasses INCLUDED: their own value, no dunder), real part
            let x, y; // y: the imaginary part of a complex item only
            if (typeof item === "number") x = item;
            else if ((x = __sumFloatBox(item)) !== undefined) { /* the float box */ }
            else if (__sumIsExactComplex(item)) { x = __sumRe(item); y = __sumIm(item); }
            else if (__pyBoxKindOf(item) === "float") x = __sumNumValueOf.call(__pyBoxValueOf(item));
            else x = __sumLongAsDouble(item);
            if (x !== undefined) {
                let t = hi + x; // cs_add (real part), its NaN the reference build's
                if (t !== t) t = __cNaNOp(hi, x);
                if (Math.abs(hi) >= Math.abs(x)) lo += (hi - t) + x; else lo += (x - t) + hi;
                hi = t;
                if (y !== undefined) {
                    t = ihi + y; // cs_add (imaginary part): only for a complex item, as CPython
                    if (t !== t) t = __cNaNOp(ihi, y);
                    if (Math.abs(ihi) >= Math.abs(y)) ilo += (ihi - t) + y; else ilo += (y - t) + ihi;
                    ihi = t;
                }
                continue;
            }
            // [sum:C4] PyComplex_FromDoubles, ONE PyNumber_Add, the complex block left for good
            acc = pyAdd(new PyComplex(__csToDouble(hi, lo), __csToDouble(ihi, ilo)), item);
            mode = 4;
            continue;
        } else {
            acc = pyAdd(acc, item); // [sum:G] PyNumber_Add (never in-place: bpo-18305)
            continue;
        }
        // after the int block's one PyNumber_Add: CPython's next tests are PyFloat_CheckExact(result), then
        // PyComplex_CheckExact(result) (a block entered from here keeps compensating), else the generic loop
        mode = 4;
        if (typeof acc === "number" && !Number.isInteger(acc)) { mode = 2; hi = acc; lo = 0; }
        else if (__sumFloatBox(acc) !== undefined) { mode = 2; hi = __sumFloatBox(acc); lo = 0; }
        else if (__sumIsExactComplex(acc)) { mode = 3; hi = __sumRe(acc); lo = 0; ihi = __sumIm(acc); ilo = 0; }
    }
    // end of iteration: [sum:I4] PyLong_FromSsize_t(i_result); [sum:F4] PyFloat_FromDouble(cs_to_double);
    // [sum:C4] PyComplex_FromDoubles; generic: the result
    if (mode === 0) return ir;
    if (mode === 1) return __norm(irBig);
    if (mode === 2) return __pyF(__csToDouble(hi, lo));
    if (mode === 3) return new PyComplex(__csToDouble(hi, lo), __csToDouble(ihi, ilo));
    return acc;
}
__lincRegisterBuiltins(() => ({ sum: pySum })); // the builtin NAME's function object
// #661 (plans/RCA_661.md): the width of a C `long`, PyLong_AsLongAndOverflow's result type: LP64, 64 bits, as on
// Linux / macOS (owner decision 2026-12-08; Windows CPython's 32-bit LLP64 long differs for int items / starts in
// [2**31, 2**63): a documented host divergence, docs/known-limitations.md). It decides whether an int start enters
// sum()'s int block and whether an int item forces its generic fallback. The Number pair is exact (-2**63 and 2**63,
// the bound exclusive); the BigInt pair is the long's range.
const __SUM_LONG_MIN = -9223372036854775808, __SUM_LONG_LIM = 9223372036854775808;
const __SUM_LONG_MIN_N = -9223372036854775808n, __SUM_LONG_MAX_N = 9223372036854775807n;
// Py_ssize_t, the type of the int block's running total (64 bits on every 64-bit host)
const __SUM_SSIZE_MIN = -9223372036854775808n, __SUM_SSIZE_MAX = 9223372036854775807n;
// cs_to_double (bltinmodule.c): hi + lo only when lo is non-zero AND finite (C truthiness: a NaN lo is true, -0.0
// false), so a -0.0 sum keeps its sign and an infinite or overflowed sum never becomes a NaN
const __csToDouble = (hi, lo) => (lo !== 0 && Number.isFinite(lo) ? hi + lo : hi);
// a registered float box's own double (the intrinsic, captured at load: no property of the box is read)
const __sumNumValueOf = Number.prototype.valueOf;
// r5: PyFloat_CheckExact of a box + its value, or undefined. A registered brand (__pyFloatBoxHas) AND the
// [[NumberData]] slot the captured intrinsic `valueOf` reads: on an object without that slot (a class registered
// through the global checker hook that is not a Number) the intrinsic throws a TypeError and runs no trap, getter or
// program code, and the value is then no float box (the generic loop: main's behaviour). Host-registered brands are
// outside the supported contract (docs/known-limitations.md); this only keeps them from raising.
function __sumFloatBox(o) {
    if (!__pyFloatBoxHas(o)) return undefined;
    try { return __sumNumValueOf.call(o); } catch (_e) { return undefined; }
}
// PyComplex_CheckExact: the private exactness brand of the runtime's complex class (a subclass instance, a look-alike
// with a `__pycomplex__` property, a Proxy: no; no property, prototype or trap is read, so no program or host code runs)
// r7 (Codex r5): AND both stored components are primitive numbers (CPython's `cval` is two C doubles). A Python
// program can still make an exact complex whose stored component is an object -- `setattr(c, "real", P())` on a
// complex subclass, then `complex(c)` -- and a host can construct one (`new PyComplex(new Number(1), 2)`). Such a
// value is no complex to the fast path: it takes main's generic `pyAdd` path, and sum() never rebuilds a complex from
// a non-number part. The test is `typeof` on the private-field values: no property, getter or trap is read.
const __sumIsExactComplex = (o) => PyComplex.__pyIsExact(o)
    && typeof PyComplex.__pyRe(o) === "number" && typeof PyComplex.__pyIm(o) === "number";
// r4: an exact complex's components from its private fields (set by the constructor), never `.real` / `.imag`
const __sumRe = (o) => PyComplex.__pyRe(o);
const __sumIm = (o) => PyComplex.__pyIm(o);
// PyLong_Check(item) -> PyLong_AsDouble (longobject.c) for the shapes other than a JS number: a bool, an int past
// 2**53 (OverflowError "int too large to convert to float" past the double range), an int-subclass instance's own
// value (no __float__ / __index__ call; its kind and value from the box's private brand, r3). undefined: not an int.
function __sumLongAsDouble(v) {
    if (typeof v === "boolean") return v ? 1 : 0;
    if (typeof v === "bigint") return __sumBigAsDouble(v);
    if (__pyBoxKindOf(v) === "int") { // the int-subclass box's private brand (trap-free)
        const u = __pyBoxValueOf(v);
        return typeof u === "boolean" ? (u ? 1 : 0) : typeof u === "bigint" ? __sumBigAsDouble(u) : u;
    }
    return undefined;
}
function __sumBigAsDouble(b) {
    const n = Number(b);
    if (!Number.isFinite(n)) throw new OverflowError("int too large to convert to float");
    return n;
}

/**
 * Python `|` — set union, dict merge (PEP 584), or int bitwise-or
 * (BigInt-aware). Issue #93: sets previously fell into JS numeric
 * coercion (`Number(Set)` → NaN → 0).
 */
// JS bitwise ops truncate Numbers to 32 bits; Python ints are arbitrary
// precision. Fast-path the in-range case, BigInt everything else.
const __fits32 = (x) =>
    typeof x === "number" && Number.isInteger(x) && Math.abs(x) <= 0x7fffffff;

// #320: a bitwise operator requires int operands. A non-integer number (or any
// non-int value with no dunder) must raise TypeError like CPython, not leak the
// JS RangeError from BigInt(0.2) / SyntaxError from BigInt("x"). bool ⊆ int.
const __bitIntOk = (x) =>
    typeof x === "bigint" || typeof x === "boolean"
    || (typeof x === "number" && Number.isInteger(x));
// #343: `fctx` is a codegen bitmask (1=left operand statically float, 2=right,
// 3=both). A whole-valued float (`3.0`) is the same JS number as int `3` at
// runtime, so __bitIntOk can't reject it — CPython rejects ANY float in a
// bitwise position with TypeError. When fctx marks an operand float, raise and
// report its type as 'float' regardless of value.
function __reqBitInt(op, a, b, fctx) {
    fctx = fctx || 0;
    if (fctx || !__bitIntOk(a) || !__bitIntOk(b)) {
        const an = (fctx & 1) ? "float" : __pyTypeName(a);
        const bn = (fctx & 2) ? "float" : __pyTypeName(b);
        throw new TypeError_(
            `unsupported operand type(s) for ${op}: '${an}' and '${bn}'`,
        );
    }
}

/** 609c r2 NB1: a binary set operator on two sets -- CPython's `set_or` / `set_and` / `set_sub` /
 *  `set_xor`. A plain pair is the storage operation (one brand read each). A builtin-subclass
 *  operand first takes the special-method protocol (a user `__or__` / `__ror__` wins, with the
 *  reflected method's subclass priority), then the STORAGE operation: never the Python-level
 *  `union` / `intersection` / `difference` / `symmetric_difference` (CPython's C slot never calls
 *  them). The result has the left operand's base kind (set / frozenset). */
function __pySetBinop(a, b, name, rname, store) {
    if (a.__pysub__ !== undefined || b.__pysub__ !== undefined) {
        const r = __pyBinDunder(a, b, name, rname);
        if (r !== __pyNotImplemented) return r;
    }
    return store(a, b);
}
/** 609c r2 NB5: THE in-place hook lookup (`x OP= v` asks `type(x).__iOP__` first) -- except on
 *  the object a builtin base call is running on (`list.__iadd__(self, o)`, `super().__ior__(o)`,
 *  `__PY_SUBREG.bypass`): the builtin's own in-place operation then runs on its storage, as
 *  CPython's C slot does, and never re-enters the override. */
function __pyIHook(a, name) {
    const m = __pyTypeMeth(a, name);
    return m !== undefined && a === __PY_SUBREG.bypass ? undefined : m;
}

export function pyBitOr(a, b, fctx) {
    if (a instanceof Set && b instanceof Set) return __pySetBinop(a, b, "__or__", "__ror__", __pySetOr);
    { // A.11 R2 r1 (S2): THE binary special-method protocol (subclass priority)
        const __r = __pyBinDunder(a, b, "__or__", "__ror__");
        if (__r !== __pyNotImplemented) return __r;
    }
    // Dict merge `d | e` — both shapes, including mixed (#83). Result is
    // PyDict when either side is Map-backed, else a plain object.
    if ((a instanceof Map || __isPlainObject(a)) && (b instanceof Map || __isPlainObject(b))) {
        return pyDictMerge(a, b);
    }
    __reqBitInt("|", a, b, fctx); // #320/#343
    if (__fits32(a) && __fits32(b)) return a | b;
    return __norm(__toBig(a) | __toBig(b));
}

/** Python `&` — set intersection or int bitwise-and (issue #93). */
export function pyBitAnd(a, b, fctx) {
    if (a instanceof Set && b instanceof Set) return __pySetBinop(a, b, "__and__", "__rand__", __pySetAnd);
    { // A.11 R2 r1 (S2): THE binary special-method protocol (subclass priority)
        const __r = __pyBinDunder(a, b, "__and__", "__rand__");
        if (__r !== __pyNotImplemented) return __r;
    }
    __reqBitInt("&", a, b, fctx); // #320/#343
    if (__fits32(a) && __fits32(b)) return a & b;
    return __norm(__toBig(a) & __toBig(b));
}

/** Python `^` — set symmetric difference or int bitwise-xor (issue #93). */
export function pyBitXor(a, b, fctx) {
    if (a instanceof Set && b instanceof Set) return __pySetBinop(a, b, "__xor__", "__rxor__", __pySetXor);
    { // A.11 R2 r1 (S2): THE binary special-method protocol (subclass priority)
        const __r = __pyBinDunder(a, b, "__xor__", "__rxor__");
        if (__r !== __pyNotImplemented) return __r;
    }
    __reqBitInt("^", a, b, fctx); // #320/#343
    if (__fits32(a) && __fits32(b)) return a ^ b;
    return __norm(__toBig(a) ^ __toBig(b));
}

/**
 * Python unary `~` — arbitrary-precision bitwise inversion, `~x == -x - 1`
 * on the infinite two's-complement view (wave-14 F9). Raw JS `~` does
 * ToInt32, so `~(2**40)` compiled to `-1` instead of CPython's
 * `-1099511627777` (ints through 2^53-1 emit as JS Numbers). Same
 * #320/#343 int-operand discipline as the binary bitwise helpers, with
 * CPython's unary message shape (`bad operand type for unary ~: 'float'`);
 * `fctx` is truthy when the codegen knows the operand is statically float
 * (a whole-valued float is an indistinguishable JS number at runtime).
 */
export function pyBitNot(a, fctx) {
    {
        const __m = __pyTypeMeth(a, "__invert__");
        if (__m !== undefined) return __pyFnCall(__pyExcHost(__m), a);
    }
    if (fctx || !__bitIntOk(a)) {
        const an = fctx ? "float" : __pyTypeName(a);
        throw new TypeError_(`bad operand type for unary ~: '${an}'`);
    }
    if (__fits32(a)) return ~a;
    return __norm(-__toBig(a) - 1n);
}

// #249: Python `<<`/`>>` are arbitrary-precision (`1 << 99` is a 100-bit int)
// and never modulo the shift count — but JS `<<`/`>>` truncate to 32 bits and
// take the count mod 32. Always compute in BigInt then normalize back to a
// Number when it fits. BigInt `>>` is arithmetic (floors toward -inf), matching
// Python (`-8 >> 1 == -4`).
export function pyShiftLeft(a, b, fctx) {
    { // A.11 R2 r1 (S2): THE binary special-method protocol (subclass priority)
        const __r = __pyBinDunder(a, b, "__lshift__", "__rlshift__");
        if (__r !== __pyNotImplemented) return __r;
    }
    __reqBitInt("<<", a, b, fctx); // #320/#343
    // CPython raises for a negative count (`1 << -1`); JS BigInt `<<` with a
    // negative count silently shifts the OTHER way (1n << -1n === 0n).
    const bl = __toBig(b);
    if (bl < 0n) throw new ValueError("negative shift count");
    return __norm(__toBig(a) << bl);
}
export function pyShiftRight(a, b, fctx) {
    { // A.11 R2 r1 (S2): THE binary special-method protocol (subclass priority)
        const __r = __pyBinDunder(a, b, "__rshift__", "__rrshift__");
        if (__r !== __pyNotImplemented) return __r;
    }
    __reqBitInt(">>", a, b, fctx); // #320/#343
    // CPython raises for a negative count (`8 >> -2`); see pyShiftLeft.
    const br = __toBig(b);
    if (br < 0n) throw new ValueError("negative shift count");
    return __norm(__toBig(a) >> br);
}

// The R1 dict brand key (runtime.js __pyDictBrand) — Symbol.for, so this
// module and every runtime copy share it (R8).
const __PYDICT_SYM = Symbol.for("pyths.dict");
// V2′ audit only: does a plain dict hold an own callable under a brand key
// (the method names the classifier is consulted on — runtime.js's generated
// set, reached through the brand-scan authority on a throwaway copy)?
function __pyHoldsBrandCallable(obj) {
    const probe = {};
    for (const k of Object.keys(obj)) if (typeof obj[k] === "function") probe[k] = obj[k];
    return __pyDictBrandScan(probe)[__PYDICT_SYM] === probe;
}
const __isPlainObject = (x) =>
    x !== null && typeof x === "object" && Object.getPrototypeOf(x) === Object.prototype;

/**
 * Python equality check.
 *
 * Order of dispatch:
 *   1. JS reference / primitive equality (`===`).
 *   2. null/undefined — Python None compares equal only with None.
 *   3. User-defined `__eq__` on either operand.
 *   4. Element-wise compare for arrays / tuples (recursive).
 *   5. Key-by-key compare for plain dicts (recursive).
 *   6. Set-membership compare for `Set` / `Map`.
 *   7. Fallback `===`.
 *
 * Matches Python `==` semantics for list/dict/set/tuple values that
 * the JS `===` operator would otherwise compare by reference only.
 */
/**
 * A.11 R2 (#541): CPython's `PyObject_RichCompareBool(a, b, Py_EQ)` -- identity
 * first, then `==` coerced with `bool()`. THE element comparison of every
 * container operation (list/tuple/dict `==`, `in`, `index`/`count`/`remove`,
 * deque, OrderedDict, groupby): `[c] == [c]` and `c in [c]` never call
 * `c.__eq__`, and an `__eq__` answering a non-bool is truth-tested.
 */
export function __pyEqBool(a, b) {
    // A.11 R2 r1 (S1): identity first with the SAME predicate `is` lowers to
    // (Object.is) -- a NaN is identical to itself (`x in [x]`, `[x] == [x]`,
    // `[x].count(x)` with `x = nan` are True/True/1 in CPython), while
    // `x == x` itself stays IEEE (pyEq). `===` alone missed the NaN arm.
    if (a === b || (a !== a && Object.is(a, b))) return true;
    const r = pyEq(a, b);
    return r === true || (r !== false && pyBool(r));
}

/** dictview_richcompare's Py_EQ over two operands at least one of which is a dict view (`va` / `vb`: its kind). */
function __pyViewEq(a, va, b, vb) {
    const setLike = (x, vk) => vk === "dict_keys" || vk === "dict_items" || x instanceof Set;
    if (va === "dict_values" || vb === "dict_values" || !setLike(a, va) || !setLike(b, vb)) return a === b;
    const la = a instanceof Set ? a.size : a.length, lb = b instanceof Set ? b.size : b.length;
    if (la !== lb) return false;
    // all_contained_in(a, b): CPython iterates the left operand and tests membership in the right
    for (const x of (a instanceof Set ? __pySetStore(a) : a)) if (!__pyContainsAny(b, x)) return false;
    return true;
}
function __pyContainsAny(c, x) {
    if (c instanceof Set) return __pyFnCall(__pyExcHost(c.has), c, x); // (THE set's own membership: Python hashing / equality, as `__setLe`)
    for (const y of c) if (__pyEqBool(y, x)) return true;
    return false;
}
export function pyEq(a, b) {
    // Check-once fast path: two strings / two Numbers compare by value (no
    // dunders exist on primitives; NaN != NaN as in CPython).
    const ta = typeof a;
    if (ta === typeof b && (ta === "string" || ta === "number")) return a === b;
    // A.11 R2 (#541): identity is a fast path only for values WITHOUT a
    // type-level `__eq__` -- CPython calls `__eq__` for `x == x` too
    // (`cud1 == cud1` prints "__eq__ called"); primitives resolve no dunder
    // and keep the one-compare path.
    // n639: a PRESENT slot of any value (`__eq__ = None` included) is called (slot_tp_richcompare)
    if (a === b && !__pyCmpHas(a, 2)) return true;
    if (a == null || b == null) {
        // A.11 R2 (#541): `None == E()` / `E() == None` consult E's type
        // `__eq__` (CPython: NoneType.__eq__ returns NotImplemented, so the
        // other operand's method decides); only a user-less pair is `a == b`.
        const o = a == null ? b : a;
        if (!__pyCmpHas(o, 2)) return a == b;
    }
    // Option-B spike: boxed floats compare by value (8.0 == 8 → True;
    // two distinct boxes of the same value are equal).
    const a0 = a, b0 = b; // r3: the operands as given (a float box keeps its float kind for the subtype test;
    // n639: a slot receives the operands as given -- `0.0 == E()` hands E.__eq__ the float 0.0, never the int 0)
    if (a != null && a.__pyfloat__ === true) a = __pyFnCall(__pyExcHost(a.valueOf), a);
    if (b != null && b.__pyfloat__ === true) b = __pyFnCall(__pyExcHost(b.valueOf), b);
    // (unwrapped float boxes; an identical OBJECT with a type `__eq__` was
    // kept off the first fast path and must reach the protocol below)
    if (a === b && (typeof a !== "object" || a === null)) return true;
    // Numeric cross-representation: BigInt int vs Number float/int, plus bool
    // (Python `bool` ⊂ `int`, so `True == 1`, `False == 0`). JS loose `==`
    // matches across all three (5n == 5, 5n == 5.0, true == 1, false == 0).
    const numish = (x) =>
        typeof x === "bigint" || typeof x === "number" || typeof x === "boolean";
    if (numish(a) && numish(b)) {
        return a == b;
    }
    // Bound-method wrappers (S1): CPython methods compare equal when they
    // wrap the same __func__ and the same __self__ (`a.f == a.f` → True even
    // though each access makes a fresh wrapper, so `a.f is a.f` stays False).
    // A bound wrapper never equals a plain function or anything else.
    if (typeof a === "function" && typeof b === "function") {
        // r2 SF1: a generic alias compares by (origin, args)
        if (a.__pyalias__ === true) return __pyFnCall(__pyExcHost(a.__eq__), a, b);
        if (b.__pyalias__ === true) return __pyFnCall(__pyExcHost(b.__eq__), b, a);
        // A.11 R2 (#541, builtin_type_mro): the runtime's `PyObject` base and
        // the interned `object` type singleton are two handles of ONE Python
        // type (`C.__mro__[-1] == object`).
        if ((a.__name__ === "object" && a.__pytype__ === true && b.__name__ === "object" && b.prototype !== undefined)
            || (b.__name__ === "object" && b.__pytype__ === true && a.__name__ === "object" && a.prototype !== undefined)) return true;
        const fa = a.__pyboundfunc__ ?? a;
        const fb = b.__pyboundfunc__ ?? b;
        return fa === fb && (a.__pyboundself__ ?? null) === (b.__pyboundself__ ?? null);
    }
    // #543 (Objects/dictobject.c::dictview_richcompare): a dict KEYS / ITEMS view compares as a SET with a set, a
    // frozenset or another keys / items view (equal lengths and every element of one contained in the other); with
    // anything else it is NotImplemented on both sides, so `==` is identity. A VALUES view has no comparison of its
    // own: identity. (The representation is a branded array: without this arm it compared like a list.)
    {
        const va = a !== null && typeof a === "object" ? a[__PY_DICTVIEW] : undefined;
        const vb = b !== null && typeof b === "object" ? b[__PY_DICTVIEW] : undefined;
        if ((va !== undefined || vb !== undefined)
            && __pyTypeMeth(va !== undefined ? b : a, "__eq__") === undefined) return __pyViewEq(a, va, b, vb);
    }
    // A.11 R2 (#541): THE rich-comparison protocol for `==` on objects --
    // `type(a).__eq__(b)` first (the reflected `type(b).__eq__(a)` first when
    // type(b) is a strict subclass of type(a), inherited or not: n639), a
    // NotImplemented answer passes to the other side, and when neither side
    // answers the default is identity. The answer is returned UNCOERCED
    // (`E() == 1` prints what `__eq__` returned, e.g. 123); `pyBool` coerces
    // at the test/`in` sites.
    {
        // n639: THE do_richcompare dispatch (Py_EQ); every slot looked up when its call is reached
        const r = __pyRichCmp(a0, b0, 2);
        if (r !== __pyNotImplemented && r !== __PY_CMP_BUILTIN) return r;
        { const __bc = __pyBoxCmp(pyEq, a, b); if (__bc !== undefined) return __bc; } // 609c r1 S6
        if (r === __pyNotImplemented) return a === b; // (object_richcompare's identity default)
    }
    // Arrays / tuples: element-wise, length-aware. A list never equals a tuple
    // (crit-13): both are JS arrays, distinguished only by the __pytuple__ tag.
    if (Array.isArray(a) && Array.isArray(b)) {
        if (!!a.__pytuple__ !== !!b.__pytuple__) return false;
        // A.11 R19: a range equals only a range (same sequence); never a list.
        if ((a[__PY_RANGE] === undefined) !== (b[__PY_RANGE] === undefined)) return false;
        if (a.length !== b.length) return false;
        for (let i = 0; i < a.length; i++) {
            if (!__pyEqBool(a[i], b[i])) return false;
        }
        return true;
    }
    // bytes/bytearray: CONTENT equality, cross-type like CPython
    // (`b'a' == bytearray(b'a')` is True; item 5 of the 0.2.2 hold — the old
    // fallthrough to `a === b` made ALL distinct bytes objects unequal, even
    // `b'ab' == b'ab'`). A bytes-like never equals a str/list/int (falls
    // through to the shape checks below, ultimately `a === b` → false).
    if (a instanceof Uint8Array && b instanceof Uint8Array) {
        if (a.length !== b.length) return false;
        for (let i = 0; i < a.length; i++) {
            if (a[i] !== b[i]) return false;
        }
        return true;
    }
    // Sets: equal-size + every element in b.
    if (a instanceof Set && b instanceof Set) {
        if (a.size !== b.size) return false;
        for (const x of __pySetStore(a)) { // 609c: storage
            if (!b.has(x)) return false;
        }
        return true;
    }
    // Dicts — both shapes (plain object | Map/PyDict), including
    // cross-shape (#83): equal-size + key-by-key value compare.
    // Explicit .entries(): PyDict's default iterator yields KEYS.
    {
        const aMap = a instanceof Map, bMap = b instanceof Map;
        const aDict = aMap || __isPlainObject(a);
        const bDict = bMap || __isPlainObject(b);
        if (aDict && bDict) {
            // r6: __pyOwnKeys everywhere — a dict differing only in a
            // Symbol-keyed entry must compare UNEQUAL, and two dicts with the
            // same Symbol entry must compare equal.
            const aLen = aMap ? a.size : __pyOwnKeys(a).length;
            const bLen = bMap ? b.size : __pyOwnKeys(b).length;
            if (aLen !== bLen) return false;
            for (const [k, v] of (aMap ? __pyFnCall(__pyExcHost(a.entries), a) : (($r) => __pyFnCall(__pyExcHost($r.map), $r, (k) => [k, a[k]]))(__pyOwnKeys(a)))) {
                let bHas, bv;
                if (bMap) { bHas = __pyFnCall(__pyExcHost(b.has), b, k); bv = __pyFnCall(__pyExcHost(b.get), b, k); }
                else if (typeof k !== "string" && typeof k !== "symbol") return false; // plain dicts hold string/symbol keys
                else { bHas = Object.prototype.hasOwnProperty.call(b, k); bv = b[k]; }
                if (!bHas || !__pyEqBool(v, bv)) return false;
            }
            return true;
        }
    }
    return a === b;
}

// ═══ THE NUMERIC VALUE-BOUNDARY AUTHORITY (#460/#461/#464, umbrella #38) ═══
//
// PythScribe's runtime carries FOUR coexisting numeric value forms:
//   1. Number-as-int   — a Python int within the safe-integer range;
//   2. BigInt-as-int   — a Python int beyond 2**53-1 (exact, hybrid);
//   3. Number-as-float — a Python float with a non-integer value (3.14),
//      plus NaN/±Infinity;
//   4. PyFloat box     — a Python float with an integer value (8.0), branded
//      __pyfloat__ so it stays distinguishable from int 8 (Option B).
//
// SEMANTICS are CPython's (arbitrary-precision int; float distinct from
// int); the REPRESENTATION strategy is the Pyodide-style number↔bigint
// hybrid. This block is the ONE place that decides representation:
//
//   * classification      — __isFloat (float ⇔ brand or non-integer Number;
//                           an integer-valued Number is ALWAYS an int here:
//                           in-`.ps` float values that are integer-valued
//                           are boxed at creation by __pyF, so an unboxed
//                           integer Number can only be an int — including
//                           inbound native-JS values past 2**53, which the
//                           old !isSafeInteger classifier mislabeled float
//                           and rounded, #464);
//   * promotion/demotion  — __intBin (int ops promote to BigInt whenever an
//                           operand or result leaves the safe range, #460)
//                           and __norm (demote BigInt back to Number when
//                           safe);
//   * int→float coercion  — __reqNum (all four forms → native double; a
//                           BigInt beyond double range raises OverflowError
//                           like CPython) — this is also the coerce-on-mix
//                           path: a BigInt meeting a float NEVER reaches a
//                           raw JS operator, so "Cannot mix BigInt" cannot
//                           be thrown by Python-level arithmetic (#461);
//   * float box/unbox     — __pyF (box iff integer-valued) and __pyJs
//                           (unbox at native-JS sinks).
//
// No op site — runtime helper, stdlib module, codegen fast path, or WASM
// glue — may re-decide any of this locally: stdlib modules import these
// helpers (see stdlib/math.js), the codegen's inline runtime mirrors this
// block verbatim (PY_ARITH_JS in crates/pyths_codegen_js/src/emit.rs,
// gated by inline_runtime_parity.rs), and the WASM glue's __i64ToJs/
// __f64Box apply the same __norm/__pyF RULES. NOTE (#575): __f64Box builds
// a glue-local BRAND-ONLY box (__PyFloatW), not PyFloat — so "is a Python
// float" is the __pyfloat__ brand alone, and every float behaviour (truth,
// unary -/+, abs) must key on the brand, never on a PyFloat-only dunder
// (guarded by runtime/src/float_brand_boundary.test.mjs). The guard for
// all of this is runtime/src/numeric_boundary.test.mjs (the CPython-
// verified 4-form × op matrix) plus the single-authority freeze in
// inline_runtime_parity.rs.
const MAX_SAFE = 9007199254740991n;
// Float ⇔ __pyfloat__ brand OR non-integer Number (NaN/±Infinity included:
// Number.isInteger rejects them). An integer-valued Number of ANY magnitude
// is an int — exactness for the unsafe ones is restored by __intBin's
// BigInt promotion (#460/#464). (The old `!Number.isSafeInteger` rule
// pre-dates Option-B boxing; once integer-valued floats carry the brand,
// classifying unsafe integer Numbers as float only corrupted inbound ints.)
const __isFloat = (x) =>
    (typeof x === "number" && !Number.isInteger(x))
    || (x != null && x.__pyfloat__ === true);
// Coerce any numeric form to a native double for float-context arithmetic
// and float-only native sinks. A BigInt too large to represent as a double
// raises OverflowError, matching CPython's "int too large to convert to
// float" (the int→float conversion, distinct from float-arithmetic
// overflow which yields inf). #319.
const __reqNum = (x) => {
    if (typeof x === "bigint") {
        const n = Number(x);
        if (!isFinite(n)) throw new OverflowError("int too large to convert to float");
        return n;
    }
    if (x != null && x.__pyfloat__ === true) return __pyFnCall(__pyExcHost(x.valueOf), x);
    // #493a M2 (negzero root fix): IDENTITY. An unboxed Number is NOT always an int: a float
    // read from a Float64Array / host / interop array is an unboxed double, and its -0.0 must
    // keep its sign (CPython `-0.0 * 2.5` is -0.0). A sink never normalizes: an int is never
    // -0 because its PRODUCERS return the int 0 (see the note above __norm).
    return Number(x);
};
// #493a M2 (NEW-B): CPython's float_floor_div / float_rem (Objects/floatobject.c), verbatim,
// the ONE float `//` / `%` authority (pyFloorDiv, pyMod, pyDivmod). The copysign branches give
// the signed zeros CPython gives: `-0.0 // 1.0` is -0.0, `0.0 % -1.0` is -0.0. (C's `if (div)`
// is true for NaN, so the tests are `!== 0`, never JS truthiness.) `y` is non-zero here.
const __copysign0 = (v) => (v < 0 || Object.is(v, -0) ? -0 : 0);
const __floatFloorDiv = (x, y) => {
    let mod = x % y;
    let div = (x - mod) / y;
    if (mod !== 0) {
        if ((y < 0) !== (mod < 0)) { mod += y; div -= 1; }
    }
    if (div !== 0) {
        let fd = Math.floor(div);
        if (div - fd > 0.5) fd += 1;
        return fd;
    }
    return __copysign0(x / y);
};
const __floatMod = (x, y) => {
    let m = x % y;
    if (m !== 0) {
        if ((y < 0) !== (m < 0)) m += y;
        return m;
    }
    return __copysign0(y);
};
const __toBig = (x) => (typeof x === "bigint" ? x : BigInt(x));
// A Python int has no signed zero (CPython builds every int from a C integer), but the JS
// operations that stand in for its int arithmetic return -0 (`0 * -5`, `Math.floor(0 / -5)`,
// `-5 % 5`, unary `-0`, `Math.trunc(-0.5)`, `JSON.parse("-0")`). So every int PRODUCER returns
// the int 0 for a zero result: __intBin (`*`, `//`, `%`), pyNeg, pyInt, pyRound,
// math.floor / ceil / trunc, json.loads, and the compiler's bare `*` / literal `-0`. Sums,
// differences, bitwise ops and powers of such ints cannot make -0, so no int is ever -0, and an
// unboxed -0 is a float that entered unboxed from the host: it keeps IEEE semantics, and the
// sinks (float(), __reqNum, the formatter) never normalize. Normalizing in a sink or a generic
// helper instead (28ca9bd2) loses that host -0.0; normalizing only SOME producers (M2 r2/r3)
// broke the double negations (`float(-int(-0.5))`), which are right only when all of them are.
const __norm = (big) =>
    big >= -MAX_SAFE && big <= MAX_SAFE ? Number(big) : big;
// Exported for stdlib modules (math.js, …) and the parity battery: route
// EVERY numeric boundary through the authority instead of local ad-hoc
// copies. (__intBin is exported below, after its definition.)
export { __reqNum, __toBig, __norm, __isFloat };

const __numeric = (x) =>
    typeof x === "number" || typeof x === "bigint"
    || (x != null && x.__pyfloat__ === true);

// Option B (minimal): boxed Python float for INTEGER-VALUED floats only.
// A non-integer float (3.14) stays a native Number — it is already
// distinguishable from an int by `Number.isInteger`. Only the ambiguous
// case (8.0 vs 8) is boxed. Extends Number so native JS numeric APIs
// (Math.sin, toFixed, ToNumber coercion at the WASM boundary) keep
// working via the [[NumberData]] slot / valueOf, while the __pyfloat__
// brand makes an integer-valued float (8.0) distinguishable from int 8.
// <pyths-float-box-registry:begin>
// THE float-box checker registry (W1 r11, plans/RCA_W1.md section 10; ONE helper, byte-identical at every site: both
// runtime copies' operators.js, the glue bridge.rs emits, the three list_buffer.mjs copies). A float box class declares
// its brand IN the class (`#pyFloatBrand;`, a private field without an initializer: no superclass, no constructor, no
// call; the per-box cost is the brand's install) and registers its checker ONCE per class, at load: `static
// __pyIsBox(o) { return #pyFloatBrand in o; }`. A boundary admits a non-primitive as a float only if a registered
// checker says so (`__pyFloatBoxHas`): `#x in o` runs no trap and reads no property (a Proxy, a Number whose prototype
// is a Proxy, a Number re-prototyped onto a box prototype: all false). A checker is accepted only if its source (read
// by the intrinsic Function.prototype.toString, which runs no trap) is exactly a private-brand test of its own
// parameter, so a registered checker can run no user code (a look-alike, a bound function, a Proxy: ignored). The
// registry is ONE function `reg` (a function argument registers a checker, an object is tested), shared by separately
// bundled modules through one own DATA property of globalThis (read by descriptor: no getter runs), created
// non-writable / non-configurable by the first module to load and accepted only if it is a function with source text
// (never a Proxy or a bound function: tested by toString, no trap); otherwise a module-private registry (other modules'
// boxes then refused loudly). Trust boundary: code that runs BEFORE the first pythscribe module loads is the embedder
// (it can already replace the intrinsics every boundary captures at load).
const __pyFloatBoxRegistry = (() => {
    const key = Symbol.for("pythscribe.float-box-checkers/2");
    const call = Function.prototype.call, own = call.bind(Object.prototype.hasOwnProperty);
    const src = call.bind(Function.prototype.toString), exec = call.bind(RegExp.prototype.exec);
    const shape = /^(?:static\s+)?[\w$]+\s*\(\s*([\w$]+)\s*\)\s*\{\s*return\s*#[\w$]+\s+in\s+([\w$]+)\s*;?\s*\}$/;
    const native = /\{\s*\[native code\]\s*\}$/;
    const make = () => {
        const checks = [];
        return function reg(x) {
            if (typeof x !== "function") {
                for (let i = 0; i < checks.length; i++) if (__pyFnCall(__pyExcHost(checks[i]), checks, x) === true) return true;
                return false;
            }
            const m = exec(shape, src(x));
            if (m === null || m[1] !== m[2]) return false;
            for (let i = 0; i < checks.length; i++) if (checks[i] === x) return true;
            checks[checks.length] = x;
            return true;
        };
    };
    const d = Object.getOwnPropertyDescriptor(globalThis, key);
    if (d !== undefined) {
        const r = own(d, "value") ? d.value : undefined;
        return typeof r === "function" && exec(native, src(r)) === null ? r : make();
    }
    const reg = make();
    try { Object.defineProperty(globalThis, key, { value: reg }); } catch (e) { /* a non-extensible global */ }
    return reg;
})();
const __pyFloatBoxHas = (o) => typeof o === "object" && o !== null && __pyFloatBoxRegistry(o) === true;
// <pyths-float-box-registry:end>
// W1 r11: the trusted brand is declared IN the class (a private field, no initializer: every box and every subclass
// instance carries it from construction, with no extra superclass and no call; RCA section 10), and the class
// registers its checker ONCE, at load
export class PyFloat extends Number {
    #pyFloatBrand; // also the box's creation stamp: the stamp's `has` reads it through `__pyIsBox` (given below), so a box costs no stamp write
    static __pyIsBox(o) { return #pyFloatBrand in o; }
    get __pyfloat__() { return true; }
    __repr__() { return pyFormatFloat(this.valueOf()); }
    __str__() { return pyFormatFloat(this.valueOf()); }
    __bool__() { return this.valueOf() !== 0; }
    __neg__() { return new PyFloat(-this.valueOf()); }
    __pos__() { return this; }
    __abs__() { return new PyFloat(Math.abs(this.valueOf())); }
}
__pyFloatBoxRegistry(PyFloat.__pyIsBox);
__PY_STAMP_operators.float(PyFloat.__pyIsBox);
// The exact float box, tested by its private brand (no property of the value is read) and then by its prototype (a
// brand-bearing value is a real box, so this read runs no host code): a float SUBCLASS instance is not exact.
const __pyFloatBrand = PyFloat.__pyIsBox;
const __PY_FLOAT_PROTO = PyFloat.prototype;
/** Two operands whose richcompare is the builtin numeric one and that carry no comparison slot: exact ints (Number /
 *  BigInt), bools and floats (a Number, or the exact float box against a primitive). port: object.c:do_richcompare
 *  reaching longobject.c:long_richcompare / floatobject.c:float_richcompare with no user slot on either side; JS `<` on
 *  these values compares the mathematical values exactly (a BigInt against a Number included; NaN is unordered), which
 *  is float_richcompare's int-against-float exactness. An object left operand is answered first (two objects take the
 *  dispatch after two typeof tests), and a value that is not a box pays no brand test. */
function __pyCmpReal(a, b) {
    const ta = typeof a, tb = typeof b;
    if (ta === "object") {
        return (tb === "number" || tb === "bigint" || tb === "boolean") && a !== null && __pyFloatBrand(a) && Object.getPrototypeOf(a) === __PY_FLOAT_PROTO;
    }
    if (ta !== "number" && ta !== "bigint" && ta !== "boolean") return false;
    return tb === "number" || tb === "bigint" || tb === "boolean" || (tb === "object" && b !== null && __pyFloatBrand(b) && Object.getPrototypeOf(b) === __PY_FLOAT_PROTO);
}
// THE single float-box authority: box iff integer-valued (8.0, -0.0, 1e300);
// NaN/Infinity/3.14 stay native (Number.isInteger is false for all three).
export const __pyF = (v) => (Number.isInteger(v) ? new PyFloat(v) : v);
// THE single unbox authority for native-JS boundaries (typeof-dispatching
// sinks: Array(n), React style values, DOM/native call args). A non-boxed
// value passes through untouched.
// A.11 K1 (r1): a Map-backed Python dict crosses as a plain JS object (a
// React/library prop value; an empty `{}` filled later is a PyDict).
// 609c I8: a str / int / float subclass instance (a box) crosses as its BASE value (a React child /
// prop, a native call argument), never as an object.
export const __pyJs = (v) => (v != null && v.__pyfloat__ === true ? __pyFnCall(__pyExcHost(v.valueOf), v)
    : v instanceof PyDict ? __pyDictToJs(v)
        : v !== null && typeof v === "object" && v[__PY_SUBKIND] !== undefined && __pyUnbox(v) !== v ? __pyJs(__pyUnbox(v)) : v);

// Exact integer binary op (authority: promotion). Native Number math only
// when BOTH operands AND the result are safe integers; everything else —
// a BigInt operand, an inbound unsafe-integer Number (#460/#464), or a
// result crossing 2**53 — recomputes exactly in BigInt and __norm-demotes.
// The zero result `r` of a safe-integer int operation: the int 0, unless an operand is itself -0 (a float that
// entered unboxed from native JS), whose IEEE result `r` is kept.
function __intZero(a, b, r) { return Object.is(a, -0) || Object.is(b, -0) ? r : 0; }
function __intBin(a, b, numOp, bigOp) {
    if (typeof a === "number" && typeof b === "number"
        && Number.isSafeInteger(a) && Number.isSafeInteger(b)) {
        const r = numOp(a, b);
        // A Python int has no signed zero: CPython builds every int result from a C integer
        // (long_mul / fast_floor_div / fast_mod in Objects/longobject.c), and a C integer has no
        // -0. The JS `*`, `Math.floor(x / y)` and `%` that stand in for them DO return -0
        // (`0 * -5`, `0 // -5`, `-5 % 5`), so a zero result is the int 0. The one exception is an
        // operand that is itself -0: no int is -0 (every int producer, the stdlib modules' included,
        // returns +0), and every float a Python program computes is classified (__pyF), so that
        // operand is a float that entered unboxed from native JS, never through a Python producer:
        // a JS typed-array element read by pyGetItem, an argument a JS caller passes to a compiled
        // function, or a raw JS function's result / object property. The IEEE result is the float
        // result CPython gives it (`-0.0 * 2`, `-0.0 + -0.0` stay -0.0). A safe-integer `r` is falsy only when it
        // is a zero, so the fast path stays one test (its size keeps it inlined into pyAdd / pySub / pyMul);
        // the zero decision is the cold helper below.
        if (Number.isSafeInteger(r)) return r || __intZero(a, b, r); // common fast path
        return __norm(bigOp(BigInt(a), BigInt(b))); // overflow → exact BigInt
    }
    return __norm(bigOp(__toBig(a), __toBig(b)));
}
export { __intBin };

// I4 (spec 15-10-26-lib-bigint-completion, #38): THE int-true-division authority. `a / b` for two
// Python ints returns the IEEE-754 double nearest the EXACT rational quotient (ties to even), as
// CPython's `long_true_divide` (Objects/longobject.c) does, step for step: a quotient below the
// smallest subnormal is a signed 0.0 (never an exception), and OverflowError("integer division
// result too large for a float") only when that double overflows. Callers: pyDiv (and through it
// `/=`, operator.truediv, the WASM lane's JS twin), its inline mirror (extracted verbatim), and
// fractions.Fraction's float conversion. Callers keep native `/` when BOTH operands are Numbers
// (an int Number is an exact double, so one IEEE division is already correctly rounded); only a
// pair with a BigInt operand reaches here. `b` is a non-zero int (the caller raises
// ZeroDivisionError first). Returns a raw double (the caller boxes it with __pyF).
const __bigBitLen = (x) => {
    // bit length of a NON-NEGATIVE BigInt (0n -> 0); hex is a power-of-two base (no digit limit)
    if (x === 0n) return 0;
    const h = __pyFnCall(__pyExcHost(x.toString), x, 16);
    const c = __pyFnCall(__pyExcHost(h.charCodeAt), h, 0);
    return (h.length - 1) * 4 + (32 - Math.clz32(c <= 57 ? c - 48 : c - 87));
};
// The bit length of a non-negative BigInt to within 2 (cheap: one BigInt->double conversion and a
// log2; exact past the double range, where it falls back to __bigBitLen).
const __bigBitLenEst = (x) => {
    const n = Number(x);
    return n === Infinity ? __bigBitLen(x) : Math.floor(Math.log2(n)) + 1;
};
// x * 2**e for an integer-valued x < 2**61: exact except for the one final rounding, which the
// caller has already made exact (a normal-range result, or low bits cleared to the subnormal grid).
const __ldexpExact = (x, e) => (e < -1000 ? (x * 2 ** -600) * 2 ** (e + 600) : x * 2 ** e);
const __INT_TRUEDIV_COUNT = { n: 0 }; // V-B10 (ii): exact-division evaluations (0 on a safe-int run)
export { __INT_TRUEDIV_COUNT };
export const __intTrueDiv = (a, b) => {
    __INT_TRUEDIV_COUNT.n++;
    let x = __toBig(a), y = __toBig(b);
    const neg = (x < 0n) !== (y < 0n);
    if (x < 0n) x = -x;
    if (y < 0n) y = -y;
    if (x === 0n) return neg ? -0 : 0;
    // Normal-range fast path. `est` is the bit-length difference to within 2, so the quotient
    // lies in [2**(est-3), 2**(est+3)): est > 1026 is a certain overflow, est > -1018 a certain
    // normal-range result (>= 2**-1021). There q = x * 2**-shift // y carries 55-60 bits: the
    // inexact remainder ORed in as a sticky LOW bit lies below the rounding position, and
    // Number(q) is then exactly CPython's one round-half-even to 53 bits. The power-of-two scaling
    // is exact; a rounded value of 2**1024 or more is Infinity, CPython's overflow condition.
    const est = __bigBitLenEst(x) - __bigBitLenEst(y);
    if (est > 1026) throw new OverflowError("integer division result too large for a float");
    if (est > -1018) {
        const s = est - 57;
        let qn;
        let inex = false;
        if (s <= 0) qn = x << BigInt(-s);
        else {
            qn = x >> BigInt(s);
            if ((qn << BigInt(s)) !== x) inex = true;
        }
        const qq = qn / y;
        if (inex || qq * y !== qn) qn = qq | 1n;
        else qn = qq;
        const res = __ldexpExact(Number(qn), s);
        if (res === Infinity) throw new OverflowError("integer division result too large for a float");
        return neg ? -res : res;
    }
    // The subnormal / zero range: CPython's long_true_divide verbatim (exact bit lengths, the
    // rounding by hand on the coarser grid).
    // DBL_MANT_DIG = 53, DBL_MIN_EXP = -1021, DBL_MAX_EXP = 1024.
    const diff = __bigBitLen(x) - __bigBitLen(y);
    if (diff > 1024) throw new OverflowError("integer division result too large for a float");
    if (diff < -1021 - 53 - 1) return neg ? -0 : 0;
    // q = x * 2**-shift // y carries 55-56 significant bits (fewer in the subnormal range).
    const shift = Math.max(diff, -1021) - 53 - 2;
    let inexact = false;
    let q;
    if (shift <= 0) q = x << BigInt(-shift);
    else {
        q = x >> BigInt(shift);
        if ((q << BigInt(shift)) !== x) inexact = true;
    }
    const r = q % y;
    q /= y;
    if (r !== 0n) inexact = true;
    const qBits = __bigBitLen(q);
    // round away the `extra` low bits half-to-even, the inexact remainder as a sticky low bit
    const extra = Math.max(qBits, -1021 - shift) - 53;
    const half = 1n << BigInt(extra - 1);
    if (inexact) q |= 1n;
    if ((q & half) !== 0n && (q & (3n * half - 1n)) !== 0n) q += half;
    q &= ~((half << 1n) - 1n);
    const dq = Number(q); // exact: at most 53 significant bits remain
    if (shift + qBits >= 1024 && (shift + qBits > 1024 || dq === 2 ** qBits)) {
        throw new OverflowError("integer division result too large for a float");
    }
    const res = __ldexpExact(dq, shift);
    return neg ? -res : res;
};

/**
 * Python addition with operator overloading.
 */
export function pyAdd(a, b, fctx) {
    // Wave-15 F4: bool ⊂ int (see __boolNum) — exact bool+BigInt arithmetic.
    if (typeof a === "boolean" && __arithNumOk(b)) a = __boolNum(a);
    if (typeof b === "boolean" && __arithNumOk(a)) b = __boolNum(b);
    // Fast path: pure numeric operands skip the dunder/string lookups.
    if (__numeric(a) && __numeric(b)) {
        // #319: float context (fctx) coerces a BigInt operand to float — too
        // large → OverflowError, like CPython `(10**400) + 1.0`.
        if (fctx || __isFloat(a) || __isFloat(b)) return __pyF(__reqNum(a) + __reqNum(b));
        return __intBin(a, b, (x, y) => x + y, (x, y) => x + y);
    }
    { // A.11 R2 r1 (S2): THE binary special-method protocol (subclass priority)
        const __r = __pyBinDunder(a, b, "__add__", "__radd__");
        if (__r !== __pyNotImplemented) return __r;
    }
    // bytes + bytes -> concat (autotester byte_arrays).
    if (a instanceof Uint8Array && b instanceof Uint8Array) {
        // Item 5 (0.2.2 hold): the result TYPE follows the LEFT operand, like
        // CPython — bytearray + bytes-like -> bytearray, bytes + bytearray ->
        // bytes. `ba += b"…"` lowers to `ba = pyAdd(ba, …)`, so this is what
        // keeps a bytearray a bytearray (the old always-PyBytes result
        // silently REBOUND it to immutable bytes: wrong repr, and every later
        // mutator — pop/append/… — fell into the dict path, e.g. KeyError).
        // Duck-typed via the bytearray mutator surface so a bytes-only
        // program never references the bytearray class (extraction-safe).
        if (typeof a.copy === "function" && typeof a.extend === "function") {
            const out = __pyFnCall(__pyExcHost(a.copy), a);
            __pyFnCall(__pyExcHost(out.extend), out, b);
            return out;
        }
        const out = new PyBytes(a.length + b.length);
        out.set(a, 0); out.set(b, a.length);
        return out;
    }
    // Python sequence concat (JS `+` would string-coerce arrays). list+list and
    // tuple+tuple concatenate (preserving tuple-ness); mixing list and tuple is
    // a TypeError, like CPython (crit-13). Needed by pySum(xss, []) (#94).
    if (Array.isArray(a) && Array.isArray(b) && a[__PY_RANGE] === undefined && b[__PY_RANGE] === undefined) { // A.11 R19
        const at = !!a.__pytuple__, bt = !!b.__pytuple__;
        if (at !== bt) {
            throw new TypeError_(`can only concatenate ${at ? "tuple" : "list"} (not "${bt ? "tuple" : "list"}") to ${at ? "tuple" : "list"}`);
        }
        // 609c: over the STORAGE -- a subclass instance by index (never an __iter__ override); a
        // plain pair keeps the spread (one brand read each)
        // (the creation stamp of the new list / tuple: `list_concat` / `tuple_concat` -> `PyList_New` / `PyTuple_New`)
        const r = a.__pysub__ === undefined && b.__pysub__ === undefined ? __PY_STAMP_operators.fresh([...a, ...b])
            : __PY_STAMP_operators.fresh(Array.prototype.concat.call([], Array.prototype.slice.call(a), Array.prototype.slice.call(b)));
        if (at) Object.defineProperty(r, "__pytuple__", { value: true, enumerable: false });
        return r;
    }
    // crit-12: only str+str concatenates — never JS coercion ("a" + 1 → "a1").
    if (typeof a === "string" && typeof b === "string") return a + b;
    // E2 (#466): no valid combination matched — the operand-type authority
    // decides the CPython TypeError. (The old raw `return a + b` string-
    // coerced the leftovers: b"abc" + 1 → "97,98,991", [1] + 1 → "11",
    // set/dict + set/dict → "[object …][object …]". Also subsumes #322's
    // None guard and upgrades crit-12's message to CPython's exact
    // 'can only concatenate str (not "X") to str' form.)
    __binOpTypeError("+", a, b);
}

/**
 * Python subtraction with operator overloading.
 */
export function pySub(a, b) {
    // Wave-15 F4: bool ⊂ int (see __boolNum) — exact bool+BigInt arithmetic.
    if (typeof a === "boolean" && __arithNumOk(b)) a = __boolNum(a);
    if (typeof b === "boolean" && __arithNumOk(a)) b = __boolNum(b);
    if (__numeric(a) && __numeric(b)) {
        if (__isFloat(a) || __isFloat(b)) return __pyF(__reqNum(a) - __reqNum(b));
        return __intBin(a, b, (x, y) => x - y, (x, y) => x - y);
    }
    // Issue #93: `s1 - s2` on sets is Python set difference.
    if (a instanceof Set && b instanceof Set) return __pySetBinop(a, b, "__sub__", "__rsub__", __pySetSub);
    { // A.11 R2 r1 (S2): THE binary special-method protocol (subclass priority)
        const __r = __pyBinDunder(a, b, "__sub__", "__rsub__");
        if (__r !== __pyNotImplemented) return __r;
    }
    __reqArithNum("-", a, b); // #322 + wave-15 F9 (str/list no longer coerce)
    return Number(a) - Number(b); // defensive: guard admits only num/bool, F4 coerced bools above
}

/**
 * Python multiplication with operator overloading.
 */
// PEP 465 `a @ b` (matmul): pure dunder dispatch — CPython defines no
// builtin operands for `@`, so anything without __matmul__/__rmatmul__
// raises the CPython-shaped TypeError.
export function pyMatMul(a, b) {
    { // A.11 R2 r1 (S2): THE binary special-method protocol (subclass priority)
        const __r = __pyBinDunder(a, b, "__matmul__", "__rmatmul__");
        if (__r !== __pyNotImplemented) return __r;
    }
    throw new TypeError_(
        `unsupported operand type(s) for @: '${__pyTypeName(a)}' and '${__pyTypeName(b)}'`,
    );
}

// In-place matmul `a @= b`: CPython tries __imatmul__ on the target first
// and only falls back to the binary `__matmul__`/`__rmatmul__` protocol when
// the type defines no in-place hook. The aug-assign codegen lowers
// `n @= m` to `n = pyIMatMul(n, m)`, so a defined __imatmul__ (which may
// mutate in place and return self) wins over __matmul__.
export function pyIMatMul(a, b) {
    {
        const __m = __pyIHook(a, "__imatmul__");
        if (__m !== undefined) {
            const r = __pyFnCall(__pyExcHost(__m), a, b);
            if (r !== __pyNotImplemented) return r;
        }
    }
    return pyMatMul(a, b);
}

// ═══ CPython in-place augmented-assign protocol (aliasing soundness) ═══
//
// `x OP= v` lowers to `x = pyIOp(x, v)`. For a MUTABLE builtin target the
// in-place helper mutates the SAME object and returns it — the rebind is a
// no-op and every alias observes the change (`y = x; x += [5]` leaves
// `x is y` True, like CPython's __iadd__/__ior__/... slots). For immutables
// (int/float/str/tuple/bigint/...) there is no in-place slot: fall back to
// the binary value helper, which returns a fresh object (a genuine rebind —
// exactly CPython's fallback). User classes get their __iOP__ dunder
// dispatched first (may mutate in place and return self), then the binary
// protocol — the same shape as pyIMatMul above.
//
// Deliberately NOT in-place here (documented residuals, matching the binary
// helpers' surface): bytearray `+=`/`*=` still rebinds via pyAdd/pyMul (the
// result keeps its bytearray-ness but not its identity).

/** Python `+=` — a list extends IN PLACE from ANY iterable (list/tuple/str/
 * set/dict-keys/generator), exactly like `list.__iadd__ === list.extend`;
 * a non-iterable rhs raises TypeError; immutables rebind via pyAdd. */
export function pyIAdd(a, b, fctx) {
    {
        const __m = __pyIHook(a, "__iadd__");
        if (__m !== undefined) {
            const r = __pyFnCall(__pyExcHost(__m), a, b);
            if (r !== __pyNotImplemented) return r;
        }
    }
    if (Array.isArray(a) && !__pyImmutableSeq(a)) { // A.11 R19 r1: THE immutability authority
        // #479: list.__iadd__ IS list.extend (`listobject.c:list_inplace_concat`
        // -> `_list_extend`): every iterable, through THE list-extend authority
        // (self-extend doubles once; items are appended as they arrive; a
        // non-iterable raises "'int' object is not iterable"). The in-place push
        // keeps aliasing (`y = x; x += (1,2)` leaves `x is y` True).
        pyExtend.__pyimpls__.list(a, b);
        return a;
    }
    if (a instanceof Uint8Array && __bIsBA(a) && b instanceof Uint8Array) { // 609c: in place
        const src = b === a ? a.slice() : b;
        const n = a.length;
        PyByteArray.prototype.__resize.call(a, n + src.length);
        a.set(src, n);
        return a;
    }
    return pyAdd(a, b, fctx);
}

// A.11 R2 (#541, mp class_inplace_op2): the in-place dunders `/=`, `//=`, `%=`,
// `**=`, `<<=`, `>>=` -- `type(a).__iX__(b)` first (a NotImplemented answer or
// no method falls back to the binary operator, exactly like `pyIAdd`).
function __pyInplace(a, b, name, binop) {
    const __m = __pyIHook(a, name);
    if (__m !== undefined) {
        const r = __pyFnCall(__pyExcHost(__m), a, b);
        if (r !== __pyNotImplemented) return r;
    }
    return binop(a, b);
}
export function pyIDiv(a, b) { return __pyInplace(a, b, "__itruediv__", pyDiv); }
export function pyIFloorDiv(a, b) { return __pyInplace(a, b, "__ifloordiv__", pyFloorDiv); }
export function pyIMod(a, b) { return __pyInplace(a, b, "__imod__", pyMod); }
export function pyIPow(a, b) { return __pyInplace(a, b, "__ipow__", pyPow); }
export function pyIShiftLeft(a, b) { return __pyInplace(a, b, "__ilshift__", pyShiftLeft); }
export function pyIShiftRight(a, b) { return __pyInplace(a, b, "__irshift__", pyShiftRight); }

/** Python `-=` — set difference_update in place; numbers rebind. */
export function pyISub(a, b) {
    {
        const __m = __pyIHook(a, "__isub__");
        if (__m !== undefined) {
            const r = __pyFnCall(__pyExcHost(__m), a, b);
            if (r !== __pyNotImplemented) return r;
        }
    }
    if (a instanceof Set && b instanceof Set) {
        // frozenset (branded) REBINDS — and the rebound result is RE-BRANDED
        // frozen, so a SECOND in-place op on it also rebinds (CPython's
        // frozenset OP= yields a frozenset; an unbranded result would make
        // op #2 mutate in place and re-corrupt aliases). Only a real `set`
        // mutates in place.
        if (a.__pyfrozen__ === true) return pySub(a, b);
        for (const v of [...__pySetStore(b)]) a.delete(v); // r2 NB1: the operand's storage
        return a;
    }
    return pySub(a, b);
}

/** Python `*=` — list repeats in place (int/bool count, CPython
 * list.__imul__); everything else rebinds via pyMul. */
export function pyIMul(a, b, fctx) {
    {
        const __m = __pyIHook(a, "__imul__");
        if (__m !== undefined) {
            const r = __pyFnCall(__pyExcHost(__m), a, b);
            if (r !== __pyNotImplemented) return r;
        }
    }
    // 609c: a user `__mul__` (no `__imul__`) precedes list's in-place repeat (see pyIAdd)
    if (a !== null && typeof a === "object" && a.__pysub__ !== undefined && __pySubOv(a, "__mul__") !== undefined) {
        return pyMul(a, b, fctx);
    }
    if (Array.isArray(a) && !__pyImmutableSeq(a)) { // A.11 R19 r1: THE immutability authority
        let n = __repCount(b);
        if (n !== null) {
            n = __repBound(n, b, a, "list"); // #595: before the receiver is mutated
            const src = a.slice();
            a.length = 0;
            for (let i = 0; i < n; i++) for (const v of src) a.push(v);
            return a;
        }
    }
    if (a instanceof Uint8Array && __bIsBA(a)) { // 609c: in place
        let n = __repCount(b);
        if (n !== null) {
            n = __repBound(n, b, a); // #595: bytearray_irepeat (the byte-buffer ceiling, MemoryError)
            const src = a.slice();
            PyByteArray.prototype.__resize.call(a, src.length * n);
            __bytesFill(a, src, n);
            return a;
        }
    }
    return pyMul(a, b, fctx);
}

/** Python `|=` — set in-place union / dict update (dict.__ior__); ints
 * rebind via pyBitOr. */
export function pyIBitOr(a, b, fctx) {
    {
        const __m = __pyIHook(a, "__ior__");
        if (__m !== undefined) {
            const r = __pyFnCall(__pyExcHost(__m), a, b);
            if (r !== __pyNotImplemented) return r;
        }
    }
    if (a instanceof Set && b instanceof Set) {
        // frozenset (branded) rebinds, RE-BRANDED frozen — see pyISub.
        if (a.__pyfrozen__ === true) return pyBitOr(a, b, fctx);
        if (!__pySetUpdateInternal(a, b)) for (const v of [...__pySetStore(b)]) a.add(v); // r2 NB1: the operand's storage
        return a;
    }
    // r2 NB1: `dict.__ior__` (dict_update_arg) updates the LEFT dict's storage from anything
    // `dict.update` accepts (a mapping or an iterable of pairs) -- never a Python-level `update`
    // override of the receiver.
    if (a instanceof Map || __isPlainObject(a)) return __pyDictIor(a, b);
    return pyBitOr(a, b, fctx);
}

/** Python `&=` — set intersection_update in place; ints rebind. */
export function pyIBitAnd(a, b, fctx) {
    {
        const __m = __pyIHook(a, "__iand__");
        if (__m !== undefined) {
            const r = __pyFnCall(__pyExcHost(__m), a, b);
            if (r !== __pyNotImplemented) return r;
        }
    }
    if (a instanceof Set && b instanceof Set) {
        // frozenset (branded) rebinds, RE-BRANDED frozen — see pyISub.
        if (a.__pyfrozen__ === true) return pyBitAnd(a, b, fctx);
        const keep = __pySetAnd(a, b); // r2 NB1: storage
        a.clear();
        for (const v of keep) a.add(v);
        return a;
    }
    return pyBitAnd(a, b, fctx);
}

/** Python `^=` — set symmetric_difference_update in place; ints rebind. */
export function pyIBitXor(a, b, fctx) {
    {
        const __m = __pyIHook(a, "__ixor__");
        if (__m !== undefined) {
            const r = __pyFnCall(__pyExcHost(__m), a, b);
            if (r !== __pyNotImplemented) return r;
        }
    }
    if (a instanceof Set && b instanceof Set) {
        // frozenset (branded) rebinds, RE-BRANDED frozen — see pyISub.
        if (a.__pyfrozen__ === true) return pyBitXor(a, b, fctx);
        const out = __pySetXor(a, b); // r2 NB1: storage
        a.clear();
        for (const v of out) a.add(v);
        return a;
    }
    return pyBitXor(a, b, fctx);
}

export function pyMul(a, b, fctx) {
    // Wave-15 F4: bool ⊂ int (see __boolNum) — exact bool·BigInt arithmetic.
    // (E2: pyMul previously lacked this preamble; bool·int only worked by
    // falling into the tail's BigInt(true) coercion, and bool with a
    // sequence crashed with a raw JS SyntaxError instead of replicating.)
    if (typeof a === "boolean" && __arithNumOk(b)) a = __boolNum(a);
    if (typeof b === "boolean" && __arithNumOk(a)) b = __boolNum(b);
    // Fast path for pure numeric operands (string/list replication below).
    if (__numeric(a) && __numeric(b)) {
        // #319: float context coerces a BigInt operand to float — too large →
        // OverflowError, like CPython `(10**400) * 1.0`.
        if (fctx || __isFloat(a) || __isFloat(b)) return __pyF(__reqNum(a) * __reqNum(b));
        return __intBin(a, b, (x, y) => x * y, (x, y) => x * y);
    }
    { // A.11 R2 r1 (S2): THE binary special-method protocol (subclass priority)
        const __r = __pyBinDunder(a, b, "__mul__", "__rmul__");
        if (__r !== __pyNotImplemented) return __r;
    }
    // E2 (#466 class): sequence replication — bytes/str/list/tuple times an
    // INT (or bool) count, exactly one side a sequence. The count validates
    // through __mulRepCount (ONE rule); any non-int count or seq·seq pair
    // falls through to the operand-type authority, which raises CPython's
    // "can't multiply sequence by non-int of type 'X'". (The old branches
    // admitted ANY JS number as count: b"ab" * 2.5 → RangeError crash,
    // "ab" * 2.5 → silent "abab" via JS repeat-truncation, [1] * 2.5 →
    // silent 3-element list; "ab" * -1 crashed with RangeError instead of
    // returning "".)
    {
        // A.11 R19: a range does not replicate (`range(3) * 2` is a TypeError).
        const aSeq = typeof a === "string" || (Array.isArray(a) && a[__PY_RANGE] === undefined) || a instanceof Uint8Array;
        const bSeq = typeof b === "string" || (Array.isArray(b) && b[__PY_RANGE] === undefined) || b instanceof Uint8Array;
        if (aSeq !== bSeq) {
            const raw = aSeq ? b : a;
            // J2a r4 (perf): the common form -- a str times an exact safe-int count whose result fits --
            // is checked ONCE (the same answer __repCount / __repBound give it: n <= 0 is "", else repeat)
            if (typeof raw === "number" && (aSeq ? typeof a === "string" : typeof b === "string") && Number.isSafeInteger(raw)
                && (aSeq ? a : b).length * raw <= __REP_CAP_STR) return raw <= 0 ? "" : (($r) => __pyFnCall(__pyExcHost($r.repeat), $r, raw))(aSeq ? a : b);
            let n = __repCount(raw);
            if (n !== null) {
                const s = aSeq ? a : b;
                n = __repBound(n, raw, s); // #595: THE size bound, before anything is allocated
                if (s instanceof Uint8Array) return __bytesRepeat(s, n);
                if (typeof s === "string") return s.repeat(n);
                const result = __PY_STAMP_operators.fresh([]); // the creation stamp (`list_repeat` / `tuple_repeat`)
                const sv = Array.prototype.slice.call(s); // 609c: storage, never an __iter__ override
                for (let i = 0; i < n; i++) for (let j = 0; j < sv.length; j++) result.push(sv[j]);
                // tuple * int stays a tuple, like CPython (mirrors pyAdd's
                // tuple-concat marker handling).
                if (s.__pytuple__) Object.defineProperty(result, "__pytuple__", { value: true, enumerable: false });
                return result;
            }
        }
    }
    // E2 (#466): no valid combination matched — the operand-type authority
    // decides the CPython TypeError. (The old tail fell into __intBin, so
    // "a" * "b" crashed with a raw JS SyntaxError from BigInt("a") and
    // set * int with "[object Set]"-flavored garbage; subsumes #322.)
    __binOpTypeError("*", a, b);
}

/**
 * Python division — true division always returns float.
 *
 * (The old third parameter `floatDiv` — codegen's static-float hint, which
 * only ever selected 3.12's "float division by zero" wording — was removed
 * with the CPython 3.14 oracle bump: the message is unified and the result
 * is ALWAYS float, so the hint carried no remaining semantics. A stale
 * 3-arg call site is harmless in JS but should be cleaned up.)
 */
export function pyDiv(a, b) {
    // Wave-15 F4: bool ⊂ int (see __boolNum) — exact bool+BigInt arithmetic.
    if (typeof a === "boolean" && __arithNumOk(b)) a = __boolNum(a);
    if (typeof b === "boolean" && __arithNumOk(a)) b = __boolNum(b);
    if (!__numeric(a) || !__numeric(b)) { // A.11 R2 r1 (S2): THE binary special-method protocol (subclass priority)
     const __r = __pyBinDunder(a, b, "__truediv__", "__rtruediv__");
     if (__r !== __pyNotImplemented) return __r;
 }
    __reqArithNum("/", a, b); // #322 + wave-15 F9 (str/list no longer coerce)
    // I4: an int / int pair with a BigInt operand goes to THE exact authority (correctly rounded,
    // never convert-then-divide). Two Numbers stay on native `/` below (no authority call): an int
    // Number is an exact double, so one IEEE division is already CPython's result. A float operand
    // keeps CPython's convert-the-int-first rule (`(2**53+1) / 1.0`, `10**400 / 2.5` raising).
    if ((typeof a === "bigint" || typeof b === "bigint") && !__isFloat(a) && !__isFloat(b)) {
        if (b == 0) throw new ZeroDivisionError("division by zero");
        return __pyF(__intTrueDiv(a, b));
    }
    // #319: divisor converts to float too — a too-large BigInt → OverflowError.
    const bn = __reqNum(b);
    if (bn === 0) {
        // CPython 3.14 ORACLE: the old float/int distinction (F4 — `1/0`
        // "division by zero" vs `1.0/0.0` "float division by zero") was
        // removed upstream; every ZeroDivisionError message is now the single
        // "division by zero" (which is why the floatDiv hint parameter is gone).
        throw new ZeroDivisionError("division by zero");
    }
    // #319: true division always produces a float, so a BigInt operand must
    // convert to float — too large → OverflowError (CPython `(10**400)/1.0`).
    return __pyF(__reqNum(a) / bn);
}

/**
 * Python floor division //.
 */
export function pyFloorDiv(a, b) {
    // Wave-15 F4: bool ⊂ int (see __boolNum) — exact bool+BigInt arithmetic.
    if (typeof a === "boolean" && __arithNumOk(b)) a = __boolNum(a);
    if (typeof b === "boolean" && __arithNumOk(a)) b = __boolNum(b);
    if (!__numeric(a) || !__numeric(b)) { // A.11 R2 r1 (S2): THE binary special-method protocol (subclass priority)
     const __r = __pyBinDunder(a, b, "__floordiv__", "__rfloordiv__");
     if (__r !== __pyNotImplemented) return __r;
 }
    // Wave-15 F9 SHIPPING BUG: the old None-only guard let numeric strings
    // and singleton arrays fall into the BigInt fallback (`"4".strip("x") //
    // 2` → 2, `"4".split(",") // 2` → 2); CPython raises TypeError. The Lean
    // wave-15 model (`SgVal.asArith`: gstr/glist → none) was already correct
    // — this makes the shipped helper match it.
    __reqArithNum("//", a, b); // #322 + wave-15 F9
    if (__isFloat(a) || __isFloat(b)) {
        // #319: a BigInt operand converts to float (too large -> OverflowError, as CPython).
        const x = __reqNum(a), y = __reqNum(b);
        if (y === 0) throw new ZeroDivisionError("division by zero"); // CPython 3.14: unified (was "float floor division by zero")
        // CPython float_floor_div: floor toward -inf, correcting fmod's sign, so
        // 1.0 // 0.1 == 9.0 (not Math.floor(1.0/0.1) == 10), with its signed zeros. JS `%` is C fmod.
        // #493a M2 r4 B1: an UNBOXED zero dividend is an int 0 or a raw host Float64Array double —
        // float literals and float negation are boxed. CPython's int 0 has no sign, so it must not
        // steer the copysign branch (`(x*-1) // -1.0` is -0.0, `(-x) // 1.0` is 0.0). An exact host
        // -0.0 element gives up its sign here (main's value). `a` is untouched, only the operand
        // handed to the float authority.
        return __pyF(__floatFloorDiv(typeof a === "number" && a === 0 ? 0 : x, y));
    }
    if (Number(b) === 0) throw new ZeroDivisionError("division by zero"); // CPython 3.14: unified (was "integer division or modulo by zero")
    // Python floors toward -inf; BigInt `/` truncates toward zero.
    return __intBin(
        a, b,
        (x, y) => Math.floor(x / y),
        (x, y) => {
            let q = x / y;
            if (x % y !== 0n && (x < 0n) !== (y < 0n)) q -= 1n;
            return q;
        },
    );
}

/**
 * Python modulo % with correct negative handling (sign of divisor).
 */
export function pyMod(a, b) {
    // Wave-15 F4: bool ⊂ int (see __boolNum) — exact bool+BigInt arithmetic.
    if (typeof a === "boolean" && __arithNumOk(b)) a = __boolNum(a);
    if (typeof b === "boolean" && __arithNumOk(a)) b = __boolNum(b);
    if (!__numeric(a) || !__numeric(b)) { // A.11 R2 r1 (S2): THE binary special-method protocol (subclass priority)
     const __r = __pyBinDunder(a, b, "__mod__", "__rmod__");
     if (__r !== __pyNotImplemented) return __r;
 }
    // E3 (was wave-15 narrowed): `%` with a string LEFT operand is
    // printf-style formatting — now implemented to the CPython spec by
    // pyStrMod (runtime.js), the same render engine as f-strings/format().
    // (The old honest NotImplementedError is retired; `"4" % 2` raises
    // CPython's "unsupported format character" ValueError family or
    // formats, exactly as the oracle does.)
    if (typeof a === "string") {
        return pyStrMod(a, b);
    }
    if (a instanceof Uint8Array) return pyBytesMod(a, b); // jsc1 R4 (#542, RCA M4b): bytes.__mod__ / bytearray.__mod__
    __reqArithNum("%", a, b); // #322 + wave-15 F9 (str/list no longer coerce)
    if (__isFloat(a) || __isFloat(b)) {
        const bf = __reqNum(b);
        if (bf === 0) throw new ZeroDivisionError("division by zero"); // CPython 3.14: unified (was "float modulo by zero")
        // Sign-of-divisor correction WITHOUT the `(+y)%y` re-mod: at a huge
        // divisor, `(2.5 % 2**53) + 2**53` rounds and the final `%` returns
        // a corrupted residue (guard-matrix catch). Add the divisor only
        // when the sign actually needs correcting — no intermediate can
        // then leave the exact range. Matches CPython float_mod.
        // #493a M2 (NEW-B): a zero residue takes the divisor's sign (CPython float_rem).
        return __pyF(__floatMod(__reqNum(a), bf));
    }
    // CPython 3.14 ORACLE: every division/modulo ZeroDivisionError message was
    // unified to "division by zero" (3.12 said "integer modulo by zero" for
    // `%` and "integer division or modulo by zero" for `//`/divmod).
    if (Number(b) === 0) throw new ZeroDivisionError("division by zero");
    // Same sign-correction form for ints: `((x % y) + y) % y` overflowed
    // 2**53 in the INTERMEDIATE (x%y + y can reach 2y) and rounded before
    // the final `%`, silently corrupting results near MAX_SAFE.
    const __modFix = (x, y) => {
        let m = x % y;
        if (m !== 0 && (m < 0) !== (y < 0)) m += y;
        return m;
    };
    return __intBin(a, b, __modFix, (x, y) => {
        let m = x % y;
        if (m !== 0n && (m < 0n) !== (y < 0n)) m += y;
        return m;
    });
}

// #534 C6 (requirements §4.10 mechanism 2b): THE read of the link table. A routine the program does not
// link is LOUD (`crm-unlinked`), never host math (a link-collector miss surfaces here, NC-C24 (f)).
export function __crm(name) {
    const f = __crmLinked(name);
    if (f === undefined) {
        throw new PythscribeRefused("crm-unlinked: " + name + ": this program does not link the correctly rounded `"
            + name + "` (pyths-runtime/crm/" + name + "); refused, never host math");
    }
    return f;
}

// #pypow-specials + #534 C6: THE CPython float power authority (Objects/floatobject.c float_pow; the
// math.pow special-value table in Modules/mathmodule.c is the same) = #493a D5p steps 1-5 in CPython's
// order. Both operands are native doubles. Every finite value comes from the correctly rounded CORE-MATH
// `pow` (`__crm("pow")`, the same blob as the WASM cells), never from the JS `**`. A finite positive base
// other than 1 with a finite nonzero exponent is one routine call (the fast path); every other input is
// decided here. The three CPython error arms are the caller's `fail(kind, ax, y)`: 1 = zero to a negative
// power, 2 = a negative base `-ax` to a non-integer power `y`, 3 = finite overflow. An underflow is a zero.
export function __pyFloatPow(x, y, fail) {
    if (x > 0 && x !== 1 && x !== Infinity && y !== 0 && y - y === 0) {
        const r = __crm("pow")(x, y);
        return r !== Infinity ? r : fail(3);
    }
    if (y === 0) return 1; // x ** 0 is 1, even for a nan or zero base
    if (x !== x) return x; // nan ** y is nan
    if (y !== y) return x === 1 ? 1 : y; // 1 ** nan is 1
    if (y === Infinity || y === -Infinity) {
        const ax = Math.abs(x);
        if (ax === 1) return 1; // (-1) ** inf is 1
        return (y > 0) === (ax > 1) ? Infinity : 0;
    }
    const odd = Math.abs(y) % 2 === 1; // y is finite here
    if (x === Infinity || x === -Infinity) {
        if (y > 0) return odd ? x : Infinity;
        return odd && x < 0 ? -0 : 0;
    }
    if (x === 0) {
        if (y < 0) return fail(1);
        return odd ? x : 0; // the zero keeps its sign for an odd integer exponent
    }
    let neg = false;
    if (x < 0) {
        if (y !== Math.floor(y)) return fail(2, -x, y);
        x = -x;
        neg = odd;
    }
    if (x === 1) return neg ? -1 : 1; // (-1) ** an integer of any size
    const r = __crm("pow")(x, y);
    if (r === Infinity) return fail(3);
    return neg ? -r : r;
}
// The operator's error arms (float_pow): ZeroDivisionError; a negative base to a non-integer power is a
// COMPLEX result in CPython (complex_pow), which overflows ("complex exponentiation") exactly when
// |x| ** y does, else it is the #493a channel-R refusal (the WASM cell's outcome; a complex result is a
// later NEW-B fidelity item); a finite overflow is OverflowError with the errno text.
function __pyPowOpFail(kind, ax, y) {
    if (kind === 1) throw new ZeroDivisionError("zero to a negative power");
    if (kind === 2) {
        if (__crm("pow")(ax, y) === Infinity) throw new OverflowError("complex exponentiation");
        throw new PythscribeRefused("complex-result: a negative float base to a non-integer power is complex in CPython; "
            + "refused, never nan");
    }
    throw new OverflowError("(34, 'Result too large')");
}
// math.pow's error arms (CPython math_pow): a zero to a negative power and a negative base to a
// non-integer power are "math domain error" (never complex), a finite overflow is "math range error".
function __pyMathPowFail(kind) {
    if (kind === 3) throw new OverflowError("math range error");
    throw new ValueError("math domain error");
}
// #534 C6: THE D5p guard source of every Python-level float power on the JS backend (requirements §4.10
// mechanism 3): `**`, builtin `pow`, `operator.pow` (kind "op") and `math.pow` (kind "mathpow"). An int
// operand converts by `__reqNum` (ECMA-262 Number(bigint) rounds half-even = CPython's PyLong_AsDouble;
// OverflowError past DBL_MAX). The result is a native double.
export function __crmPow(a, b, kind) {
    return __pyFloatPow(__reqNum(a), __reqNum(b), kind === "mathpow" ? __pyMathPowFail : __pyPowOpFail);
}
// The operator `**` on two native doubles (kept for callers that name it): THE guard source above.
export function __pyFloatPowOp(x, y) {
    return __crmPow(x, y, "op");
}
// #534 C6 (requirements §4.10 mechanism 4): the exact int power on two safe-integer Numbers, `y >= 0`, by
// square-and-multiply. Every product of two safe integers whose exact value is a safe integer is exact; the
// first one that leaves the safe range returns NaN, and `__intBin` then recomputes exactly in BigInt. No
// host `**` on a Number (its exactness is an undocumented host property).
const __intPowExact = (x, y) => {
    let r = 1, b = x, e = y;
    while (e > 0) {
        if (e % 2 === 1) {
            r *= b;
            if (!Number.isSafeInteger(r)) return NaN;
        }
        e = Math.floor(e / 2);
        if (e > 0) {
            b *= b;
            if (!Number.isSafeInteger(b)) return NaN;
        }
    }
    return r;
};

/**
 * Python power **.
 */
export function pyPow(a, b, fctx) {
    // Wave-15 F4: bool ⊂ int (see __boolNum) — exact bool+BigInt arithmetic.
    if (typeof a === "boolean" && __arithNumOk(b)) a = __boolNum(a);
    if (typeof b === "boolean" && __arithNumOk(a)) b = __boolNum(b);
    if (__numeric(a) && __numeric(b)) {
        // Float context (a statically-known float operand — the codegen
        // passes fctx since a whole-valued `10.0` is an indistinguishable
        // JS number at runtime), a runtime float, or a negative exponent →
        // float result. #319: float ** overflow raises OverflowError in
        // CPython (unlike float * / + overflow, which yields inf).
        if (fctx || __isFloat(a) || __isFloat(b) || (typeof b === "bigint" ? b < 0n : b < 0)) {
            // #534 C6: CPython float_pow through THE D5p guard source (correctly rounded values; zero to a
            // negative power is ZeroDivisionError; a finite overflow is OverflowError; 1 ** nan,
            // (-1) ** inf, 1 ** -inf are 1.0).
            return __pyF(__crmPow(a, b, "op"));
        }
        return __intBin(a, b, __intPowExact, (x, y) => x ** y);
    }
    { // A.11 R2 r1 (S2): THE binary special-method protocol (subclass priority)
        const __r = __pyBinDunder(a, b, "__pow__", "__rpow__");
        if (__r !== __pyNotImplemented) return __r;
    }
    // Wave-15 F9 — CPython's `**` message names both spellings.
    __reqArithNum("** or pow()", a, b); // #322 + wave-15 F9
    // #534 C6 (J3): unreachable (the guard admits only numbers and bools, F4 coerced the bools above);
    // loud, never a host `**`.
    throw new PythscribeRefused("internal: pyPow operands passed the numeric guard but not the numeric arms");
}

// autotester: modular inverse via extended Euclid, for pow(a, -e, m).
// CPython raises ValueError when the base is not invertible (gcd != 1).
function __modInverse(a, m) {
    const absM = m < 0n ? -m : m;
    let [old_r, r] = [((a % absM) + absM) % absM, absM];
    let [old_s, s] = [1n, 0n];
    while (r !== 0n) {
        const q = old_r / r;
        [old_r, r] = [r, old_r - q * r];
        [old_s, s] = [s, old_s - q * s];
    }
    if (old_r !== 1n) {
        throw new ValueError("base is not invertible for the given modulus");
    }
    return ((old_s % absM) + absM) % absM;
}

/**
 * Python BUILTIN `pow()`. The 2-arg form (and the explicit `pow(a, b, None)`)
 * delegates to the `**` operator helper above; the 3-arg form is modular
 * exponentiation with CPython's rules: all three arguments must be integers
 * (TypeError otherwise), the modulus must be nonzero (ValueError), a negative
 * exponent requires an invertible base (ValueError), and the result carries
 * the SIGN of the modulus. Distinct from pyPow because the operator helper's
 * third parameter is the internal float-context flag — mapping the builtin
 * onto it silently ignored the modulus (pow(2, 10, 1000) → 1024, want 24).
 */
export function pyPowBuiltin(a, b, m) {
    if (m === undefined || m === null) return pyPow(a, b);
    // 609c M2: CPython's ternary_op -- an object operand's `__pow__` (a builtin-subclass instance's
    // base method included) answers with the modulus
    if (a !== null && typeof a === "object" && a.__pyfloat__ !== true && a.__pycomplex__ !== true) {
        const f = __pyTypeMeth(a, "__pow__");
        if (f !== undefined) {
            const r = __pyFnCall(__pyExcHost(f), a, b, m);
            if (r !== __pyNotImplemented) return r;
        }
    }
    // n639: port abstract.c:ternary_op's default -- three-argument pow consults only the first operand's
    // `__pow__` (typeobject.c:slot_nb_power never calls `__rpow__` with a modulus), so when an operand is not a
    // number and that slot declined, no slot answers: "unsupported operand type(s) for ** or pow(): 'A', 'B', 'C'"
    {
        const num = (v) => {
            const t = typeof v;
            return t === "number" || t === "bigint" || t === "boolean" || (v !== null && t === "object"
                && (v.__pyfloat__ === true || v.__pycomplex__ === true || v[__PY_SUBKIND] === "int" || v[__PY_SUBKIND] === "float"));
        };
        if (!num(a) || !num(b) || !num(m)) {
            throw new TypeError_(`unsupported operand type(s) for ** or pow(): '${__pyTypeName(a)}', '${__pyTypeName(b)}', '${__pyTypeName(m)}'`);
        }
        // a complex operand's slot (complexobject.c:complex_pow) answers every number triple: "complex modulo"
        if (a.__pycomplex__ === true || b.__pycomplex__ === true || m.__pycomplex__ === true) throw new ValueError("complex modulo");
    }
    b = __pyUnbox(b); m = __pyUnbox(m);
    const asBig = (v) => {
        if (typeof v === "boolean") return v ? 1n : 0n;
        if (typeof v === "bigint") return v;
        if (typeof v === "number" && Number.isSafeInteger(v)) return BigInt(v);
        throw new TypeError_(
            "pow() 3rd argument not allowed unless all arguments are integers",
        );
    };
    const mod = asBig(m);
    let base = asBig(a);
    let exp = asBig(b);
    if (mod === 0n) throw new ValueError("pow() 3rd argument cannot be 0");
    const absMod = mod < 0n ? -mod : mod;
    if (exp < 0n) {
        base = __modInverse(base, mod);
        exp = -exp;
    }
    // Right-to-left square-and-multiply over BigInt (exact at any size).
    let result = 1n % absMod;
    base = ((base % absMod) + absMod) % absMod;
    while (exp > 0n) {
        if (exp & 1n) result = (result * base) % absMod;
        base = (base * base) % absMod;
        exp >>= 1n;
    }
    if (mod < 0n && result !== 0n) result += mod; // sign follows the modulus
    return __norm(result);
}
__lincRegisterBuiltins(() => ({ pow: pyPowBuiltin })); // the builtin NAME's function object

/**
 * Python less-than comparison. Dispatches `__lt__` on the left operand,
 * falling back to the reflected `__gt__` on the right operand (Python's
 * reflected-comparison rule — e.g. `5 < Decimal('3')` dispatches
 * `Decimal('3').__gt__(5)`), before falling back to bare `<`.
 */
// #214: Python compares tuples/lists lexicographically element-by-element
// (`(-6, "s") < (-2, "x")`), but JS `<` on arrays coerces to a joined string
// ("-6,s" < "-2,x"). Route array<->array comparison through this recursive
// helper (recurses via pyLt so nested tuples and mixed element types work).
// Shorter sequence is smaller when it is a prefix of the longer.
function __seqLt(a, b) {
    const n = Math.min(a.length, b.length);
    for (let i = 0; i < n; i++) {
        if (pyLt(a[i], b[i])) return true;
        if (pyLt(b[i], a[i])) return false;
    }
    return a.length < b.length;
}


// Python set ordering: `a <= b` is the subset test (`<` proper subset).
/** 609c r2: a set's element count from its STORAGE (Set.prototype.size), never a shadowing name. */
const __SET_SIZE = Object.getOwnPropertyDescriptor(Set.prototype, "size").get;
function __pySetSize(s) { return __SET_SIZE.call(s); }
function __setLe(a, b) {
    for (const x of __pySetStore(a)) { if (!__pyFnCall(__pyExcHost(b.has), b, x)) return false; } // 609c: storage
    return true;
}

// F1 (v0.2.4): bytes/bytearray order lexicographically BY BYTE VALUE, like
// CPython (b"\x02" < b"\x10"). The old raw-`<` fallback compared the
// comma-joined decimal toString ("2" vs "16" → wrong answer, silently).
function __bytesLt(a, b) {
    const n = Math.min(a.length, b.length);
    for (let i = 0; i < n; i++) {
        if (a[i] !== b[i]) return a[i] < b[i];
    }
    return a.length < b.length;
}

// F1 (v0.2.4): THE cross-type ordering guard. CPython's rich comparisons
// raise TypeError when the operands are not order-compatible (`1 < 'a'`,
// `None < 1`, `[1] < 1`, `{} < {}`, unordered class instances); the old
// final fallback leaked JS `<` coercion and returned a silent-wrong
// boolean. Runs AFTER dunder dispatch and after the legitimate typed arms
// (set subset, sequence lexicographic, bytes), so it only fires where
// CPython itself would raise. Ordering is legal between:
//   * any two numerics — int/float/bool/boxed-float mix freely
//     (__arithNumOk is the same numeric-operand authority the arithmetic
//     guards use), and
//   * two strings.
// Everything else raises with CPython's message shape. pyLt is the ONE
// comparison authority — heapq/bisect and the __seqLt element recursion
// already route here, so the guard covers those derived surfaces in one
// place. (runtime.js's pySorted/pyListSort/__minmax still carry local
// raw-`<` comparators and must be consolidated onto pyLt/pyGt — tracked
// as the runtime.js half of this F1 class fix.)
function __cmpTypeGuard(op, a, b) {
    if (__arithNumOk(a) && __arithNumOk(b)) return;
    if (typeof a === "string" && typeof b === "string") return;
    throw new TypeError_(
        `'${op}' not supported between instances of `
        + `'${__pyTypeName(a)}' and '${__pyTypeName(b)}'`,
    );
}

// F1-r2 (v0.2.4): list and tuple are NOT order-compatible — both compile to
// JS arrays (distinguished only by the __pytuple__ brand), so the bare
// Array.isArray pair-check silently ordered `[1] < (2,)` where CPython
// raises TypeError. Same-kind pairs (list↔list, tuple↔tuple) still order
// lexicographically; a mixed pair falls through to __cmpTypeGuard, which
// renders CPython's exact 'list'/'tuple' operand names via __pyTypeName.
// A.11 R19 r1 (B3): a range has NO ordering (CPython: `range(3) < range(4)`
// is a TypeError) -- it never takes the lexicographic arm.
const __seqKindOk = (a, b) => !!a.__pytuple__ === !!b.__pytuple__
    && a[__PY_RANGE] === undefined && b[__PY_RANGE] === undefined;

// r2 should-fix: CPython's rich-comparison protocol tries the RIGHT
// operand's reflected method FIRST when type(b) is a strict subclass of
// type(a) AND overrides the reflected method (a different implementation
// than a's — an inherited copy keeps the normal left-first order). The r1
// dispatch was unconditionally left-first, so `A() < B()` for B(A)
// overriding __gt__ called A.__lt__ where CPython calls B.__gt__.
// 609c r3 (R3-B1): the subtype test is THE builtin-aware one (`__pyProperSub`): a frozenset
// subclass is no `set` subtype, sibling subclasses are no subtypes of each other, an int box is an
// `int` subtype (but no `float` / `bool` one).
// n639: that override test is `binary_op1`'s rule (SLOT1BINFULL) and stays the ARITHMETIC rule only
// (__pyBinDunder). Rich comparison has its own, below.

// ═══ n639: THE rich-comparison protocol (object.c:do_richcompare, typeobject.c:slot_tp_richcompare) ═══
// Every comparison operator (pyEq / pyNe / pyLt / pyLe / pyGt / pyGe, and through them containers, `in`,
// dict / set probes, `match`, sorting, min / max, bisect, heapq, `operator.*`) dispatches through ONE
// function, __pyRichCmp (do_richcompare), whose slot calls look each slot up at the call (__pyCmpSlotCall).
/** port: typeobject.c:slot_tp_richcompare -> lookup_maybe_method (-> lookup_method_ex). The comparison slot `name`
 *  of `o`'s TYPE, looked up NOW: the caller reaches it exactly where CPython's slot call looks it up (never
 *  earlier, never twice per call). `undefined` when the type has no such attribute (the slot answers
 *  NotImplemented); a JS function is the method itself (`m.call(o, other)`: `Py_TPFLAGS_METHOD_DESCRIPTOR`,
 *  unbound); any other value present on an INSTANCE's type is called with the other operand only
 *  (`vectorcall_unbound` with unbound = 0): `None` raises "'NoneType' object is not callable" (`__pyCall`'s
 *  message), a callable instance answers; a property BINDS here, through its getter with the instance
 *  (`tp_descr_get`), once. A class object keeps the function-only rule (its JS prototype chain is its bases'
 *  STATIC members, not its metatype's slots). */
export function __pyCmpSlot(o, name) {
    if (o === null || o === undefined) return undefined;
    const t = typeof o;
    if (t !== "object" && t !== "function") return undefined;
    const p = Object.getPrototypeOf(o);
    if (p === null) return undefined;
    let m;
    if (__PY_CMP_GETTERS.seen && t === "object") {
        // a class-body `@property` comparison dunder exists in this program: find the attribute's descriptor
        // without reading it (`_PyType_Lookup` along the MRO), then bind a registered getter with the instance
        let q = p, d;
        while (q !== null && (d = Object.getOwnPropertyDescriptor(q, name)) === undefined) q = Object.getPrototypeOf(q);
        if (d === undefined) return undefined;
        if (d.get !== undefined && __PY_CMP_GETTERS.set.has(d.get)) {
            let bound;
            try {
                bound = __pyFnCall(__pyExcHost(d.get), o);
            } catch (e) {
                // lookup_maybe_method CLEARS an AttributeError from the binding: the slot answers NotImplemented
                if (__pyExcIs(e, AttributeError)) return __pyCmpDeclines;
                throw e;
            }
            return function (other) { return __pyCall(bound, [other]); };
        }
        m = Reflect.get(q, name, o); // (a data slot's value; a runtime glue accessor is a view of a value, read with the instance)
    } else {
        m = p[name];
    }
    if (typeof m === "function") return m;
    if (m === undefined || t !== "object") return undefined;
    // lookup_method_ex's `tp_descr_get` arm for a `property` VALUE stored on the type: it binds through its getter
    // and the bound value is called with the other operand; an AttributeError from the binding (property_descr_get
    // with no getter, or a getter raising one) is CLEARED by lookup_maybe_method, so the slot answers NotImplemented
    if (m !== null && typeof m === "object" && m.__pyproperty__ === true) {
        if (typeof m.fget !== "function") return __pyCmpDeclines;
        let bound;
        try {
            // (a class-body `def` is a this-method; any other callable -- a module-level def, a lambda -- takes self)
            bound = m.fget[Symbol.for("pyths.thismethod")] === true ? __pyFnCall(__pyExcHost(m.fget), o) : __pyCall(m.fget, [o]);
        } catch (e) {
            if (__pyExcIs(e, AttributeError)) return __pyCmpDeclines;
            throw e;
        }
        return function (other) { return __pyCall(bound, [other]); };
    }
    // (no other descriptor can reach a slot: a class defining `__get__` is refused at compile time)
    return function (other) { return __pyCall(m, [other]); };
}
/** The slot of a binding that failed with a cleared AttributeError: NotImplemented (slot_tp_richcompare). */
function __pyCmpDeclines() { return __pyNotImplemented; }
/** Does `o`'s type carry a comparison slot for op code `op` (for `!=`: `__ne__`, or `__eq__`, which object.__ne__
 *  calls)? A PRESENCE test that reads no attribute value, so no user code (a property getter) runs: the
 *  dispatcher's choice between the slot protocol and the builtin arms, made before any slot is called. */
function __pyCmpHas(o, op) {
    if (o === null || o === undefined) return false;
    const t = typeof o;
    if (t === "object") {
        const p = Object.getPrototypeOf(o);
        return p !== null && (__PY_CMP_NAMES[op] in p || (op === 3 && "__eq__" in p));
    }
    // (a class object: its static members, read as __pyCmpSlot reads them)
    return t === "function" && (__pyCmpSlot(o, __PY_CMP_NAMES[op]) !== undefined || (op === 3 && __pyCmpSlot(o, "__eq__") !== undefined));
}
/** The answer of a slot call on a type with NO slot for the op (object_richcompare's NotImplemented, kept apart
 *  so the dispatcher can tell a builtin left operand, whose own richcompare takes the pair). */
const __PY_CMP_NOSLOT = Symbol("pyths.cmp.noslot");
/** port: typeobject.c:slot_tp_richcompare(self, other, op) -- `name_op[op]` looked up at this call
 *  (lookup_maybe_method, __pyCmpSlot), then called; absent: object_richcompare (typeobject.c), whose `Py_NE` arm
 *  calls the type's `Py_EQ` slot (looked up then) and inverts it (PyObject_IsTrue) unless NotImplemented, and
 *  whose other arms answer NotImplemented (`__PY_CMP_NOSLOT`; identity is the caller's default). */
function __pyCmpSlotCall(self, other, op) {
    const m = __pyCmpSlot(self, __PY_CMP_NAMES[op]);
    if (m !== undefined) return __pyFnCall(__pyExcHost(m), self, other);
    if (op !== 3) return __PY_CMP_NOSLOT;
    const e = __pyCmpSlot(self, "__eq__");
    if (e === undefined) return __PY_CMP_NOSLOT;
    const r = __pyFnCall(__pyExcHost(e), self, other);
    return r === __pyNotImplemented ? r : !pyBool(r);
}
/** CPython's `_Py_SwappedOp` (object.c): the reflected op code. */
const __PY_CMP_SWAPPED = [4, 5, 2, 3, 0, 1];
/** "Take the builtin arms": neither operand has a comparison slot, or a builtin left's richcompare takes the pair. */
export const __PY_CMP_BUILTIN = Symbol("pyths.cmp.builtin");
/** port: object.c:do_richcompare(v, w, op) -- THE rich-comparison dispatch for `<` `<=` `==` `!=` `>` `>=`
 *  (op codes 0-5), the one authority pyLt / pyLe / pyEq / pyNe / pyGt / pyGe route through:
 *    1. `checked_reverse_op`: type(w) a PROPER subtype of type(v) (types only, decided before any call):
 *       w's reflected slot first;
 *    2. v's slot;
 *    3. unless already asked, w's reflected slot -- except that a builtin left (no slot of its own) whose
 *       richcompare takes the pair answers it (`__pyLeftCmpTakes`: the right is never consulted).
 *  Each slot is looked up when its call is reached (slot_tp_richcompare), so a slot an earlier call rebound,
 *  removed or set to None is seen as it is then, and a property slot is bound exactly once per call.
 *  Answers the first non-NotImplemented result; __pyNotImplemented when every slot declined (the caller's
 *  default: identity for == / !=, the TypeError for ordering); __PY_CMP_BUILTIN for the builtin arms. */
export function __pyRichCmp(v, w, op) {
    const sw = __PY_CMP_SWAPPED[op];
    if (!__pyCmpHas(v, op) && !__pyCmpHas(w, sw)) return __PY_CMP_BUILTIN;
    let r;
    if (__pyProperSub(w, v)) {
        r = __pyCmpSlotCall(w, v, sw);
        if (r !== __pyNotImplemented && r !== __PY_CMP_NOSLOT) return r;
        r = __pyCmpSlotCall(v, w, op);
        return r !== __pyNotImplemented && r !== __PY_CMP_NOSLOT ? r : __pyNotImplemented;
    }
    r = __pyCmpSlotCall(v, w, op);
    if (r !== __pyNotImplemented && r !== __PY_CMP_NOSLOT) return r;
    // r3 (R3-B1): a builtin left (no slot, or the float box) whose richcompare answers a same-family pair
    if ((r === __PY_CMP_NOSLOT || (v !== null && typeof v === "object" && v.__pyfloat__ === true))
        && __pyLeftCmpTakes(v, w, op === 2 || op === 3)) return __PY_CMP_BUILTIN;
    r = __pyCmpSlotCall(w, v, sw);
    return r !== __pyNotImplemented && r !== __PY_CMP_NOSLOT ? r : __pyNotImplemented;
}

// ═══ 609c r3 (R3-B1): CPython's slot priority for a BUILTIN left operand ═══
// `binary_op1(v, w)` runs `type(w)`'s slot FIRST only when `type(w)` is a proper subtype of
// `type(v)`; otherwise `type(v)`'s slot runs first, and a builtin's slot (`set_or`, `dict_or`,
// `float_add`, `set_richcompare`, `list_richcompare` …) answers every pair of its own kind family
// without ever consulting the right operand's reflected method. The runtime's builtin values carry
// no compiled dunders, so "the left has a builtin slot that takes this pair" is decided here, ONCE,
// for the binary operators (`__pyBinDunder`) and the rich comparisons (pyEq / pyNe / pyLt …).
/** The builtin kind FAMILY of a value for the operator protocol (an exact value or a builtin-subclass
 *  instance): "num" (int / float / bool / BigInt / the float box / an int or float box), "str",
 *  "set" (set / frozenset), "dict", "list", "tuple", "bytes" (bytes / bytearray); else null. */
function __pyOpFamily(o) {
    const t = typeof o;
    if (t === "number" || t === "bigint" || t === "boolean") return "num";
    if (t === "string") return "str";
    if (o === null || t !== "object") return null;
    if (o.__pyfloat__ === true) return "num";
    const k = o[__PY_SUBKIND];
    if (k === "int" || k === "float") return "num";
    if (k === "str") return "str";
    if (o instanceof Set) return "set";
    if (o instanceof Map || __pyIsPlainDict(o)) return "dict";
    if (Array.isArray(o)) return o[__PY_RANGE] !== undefined || o[__PY_DICTVIEW] !== undefined ? null : (o.__pytuple__ === true ? "tuple" : "list");
    if (o instanceof Uint8Array) return "bytes";
    return null;
}
/** The EXACT builtin kind of a builtin value (a subclass instance: its base kind), else null. */
function __pyExactKind(o) {
    const t = typeof o;
    if (t === "number") return Number.isInteger(o) ? "int" : "float";
    if (t === "bigint") return "int";
    if (t === "boolean") return "bool";
    if (t === "string") return "str";
    if (o === null || t !== "object") return null;
    if (o.__pyfloat__ === true) return "float";
    if (o.__pysub__ !== undefined) return __pySubKind(o);
    if (o instanceof Set) return o.__pyfrozen__ === true ? "frozenset" : "set";
    if (o instanceof Map || __pyIsPlainDict(o)) return "dict";
    if (Array.isArray(o)) return o.__pytuple__ === true ? "tuple" : "list";
    if (o instanceof Uint8Array) return __pyBytesKind(o);
    return null;
}
/** Is `type(b)` a PROPER subtype of `type(a)`? (builtin-aware; a compiled-class pair by its chain) */
function __pyProperSub(b, a) {
    if (b === null || typeof b !== "object") return false;
    const aObj = a !== null && typeof a === "object";
    if (aObj && a.__pysub__ === undefined && __pyOpFamily(a) === null) {
        // (CPython's `do_richcompare` / `binary_op1` test `Py_IS_TYPE(w, Py_TYPE(v))` first -- one type is
        // no proper subtype of itself; `__pyTypeOf` reads the type off the prototype, so one prototype is one type)
        if (Object.getPrototypeOf(a) === Object.getPrototypeOf(b)) return false;
        const ac = __pyTypeOf(a), bc = __pyTypeOf(b);
        return !!ac && !!bc && ac !== bc && b instanceof ac;
    }
    if (b.__pysub__ === undefined) return false; // an exact builtin is no proper subtype of a builtin
    if (aObj && a.__pysub__ !== undefined) return __pyTypeOf(a) !== __pyTypeOf(b) && b instanceof __pyTypeOf(a);
    const ka = __pyExactKind(a);
    return ka !== null && ka === __pySubKind(b); // a builtin subclass of a's exact type
}
const __PY_SET_SLOTS = new Set(["__or__", "__and__", "__sub__", "__xor__"]);
/** The binary operator `name`: does the LEFT operand's builtin slot take the pair (it runs before a
 *  non-subtype right's reflected method)? sets: | & - ^ ; dicts: | ; numbers: the box arithmetic. */
function __pyLeftSlotFamily(a, b, name) {
    const fa = __pyOpFamily(a);
    if (fa === null || fa !== __pyOpFamily(b) || __pyIntTakesFloat(a, b)) return null;
    if (fa === "set") return __PY_SET_SLOTS.has(name) ? fa : null;
    if (fa === "dict") return name === "__or__" ? fa : null;
    return fa === "num" ? fa : null; // (sequences have no number slot: the right's reflected runs first)
}
/** A rich comparison: does the LEFT operand's builtin richcompare take the pair? (a dict orders
 *  nothing: only == / != take two dicts) */
function __pyLeftCmpTakes(a, b, eq) {
    const fa = __pyOpFamily(a);
    return fa !== null && fa === __pyOpFamily(b) && (eq || fa !== "dict") && !__pyIntTakesFloat(a, b) && !__pyProperSub(b, a);
}
/** An int / bool left with a float right: int's slots answer NotImplemented (`long_add`,
 *  `long_richcompare`), so the float's reflected method runs -- the num family is not one slot. */
function __pyIntTakesFloat(a, b) {
    const ka = __pyExactKind(a);
    return (ka === "int" || ka === "bool") && __pyExactKind(b) === "float";
}
/** The left operand's own method IS its builtin slot: no method (an exact builtin value or an
 *  un-overridden subclass instance), or the #451 float box (a builtin value carrying methods). */
function __pyLeftIsBuiltin(a, m) {
    return m === undefined || (a !== null && typeof a === "object" && a.__pyfloat__ === true);
}

// A.11 R2 r1 (S2): THE binary special-method protocol, for every binary and
// augmented-fallback arithmetic / bitwise operator (CPython binary_op1):
//   * operands of the SAME type: only `type(a).__op__` (the reflected method of
//     the same type is never consulted);
//   * `type(b)` a strict subclass of `type(a)` that OVERRIDES the reflected
//     method: `type(b).__rop__` FIRST, then `type(a).__op__` (binary_op1's
//     SLOT1BINFULL; rich comparison has no override test: __pyRichCmp);
//   * otherwise `type(a).__op__`, then `type(b).__rop__`.
// Answers __pyNotImplemented when no side handles the pair (the caller then
// takes its builtin arms / raises CPython's TypeError). Type-level lookup
// (__pyTypeMeth) and a NotImplemented answer passing on are unchanged.
// A.11 R2 r3 (S2 cost): the reflected lookup is LAZY -- `type(b).__rop__` is
// read only where it can matter: a strict-subclass pair (reflected-first
// candidate) or after `type(a).__op__` is missing / answers NotImplemented. A
// same-type pair consults `type(a).__op__` alone (whatever `type(b)` has), so
// the common `acc + one` costs one type-level lookup, as before the protocol.
export function __pyBinDunder(a, b, name, rname) {
    const am = __pyTypeMeth(a, name);
    if (a !== null && b !== null && typeof a === "object" && typeof b === "object") {
        const ac = __pyTypeOf(a);
        const bc = __pyTypeOf(b);
        if (ac === bc && ac !== undefined) {
            return am !== undefined ? __pyFnCall(__pyExcHost(am), a, b) : __pyNotImplemented;
        }
        if (ac && bc && __pyProperSub(b, a)) { // r3: THE builtin-aware subtype test
            const bm = __pyTypeMeth(b, rname);
            if (bm !== undefined && bm !== __pyTypeMeth(a, rname)) {
                const r = __pyFnCall(__pyExcHost(bm), b, a);
                if (r !== __pyNotImplemented) return r;
                return am !== undefined ? __pyFnCall(__pyExcHost(am), a, b) : __pyNotImplemented;
            }
        }
    }
    if (am !== undefined) {
        const r = __pyFnCall(__pyExcHost(am), a, b);
        if (r !== __pyNotImplemented) return r;
    }
    if (__pyLeftIsBuiltin(a, am) && b !== null && typeof b === "object" && !__pyProperSub(b, a)) {
        // r3 (R3-B1): the LEFT builtin's slot runs before a non-subtype right's reflected method:
        // a set / dict pair is the caller's storage operation; a number pair the base arithmetic
        const fam = __pyLeftSlotFamily(a, b, name);
        if (fam === "set" || fam === "dict") return __pyNotImplemented;
        if (fam === "num" && __PY_BOXES) {
            const r = __pyBoxBinop(a, b, name);
            if (r !== __pyNotImplemented) return r;
        }
    }
    const bm = __pyTypeMeth(b, rname);
    if (bm !== undefined) {
        const r = __pyFnCall(__pyExcHost(bm), b, a);
        if (r !== __pyNotImplemented || !__PY_BOXES) return r;
    }
    // 609c r1 S6: the box's own dunders answer NotImplemented for an operand of another kind
    // (CPython: `int.__add__(B(5), 1.5)`); the EXACT builtin operand's method is then CPython's
    // answer (`float.__radd__` accepts an int subclass), which the runtime's primitives carry as
    // the base operation over the boxes' values. Reached only after both sides declined, and only
    // once a box class exists in the process.
    return __PY_BOXES ? __pyBoxBinop(a, b, name) : __pyNotImplemented;
}
/** r1 S6: the real-number DATA of an exact int / float / bool or of an int / float box. */
function __pyRealData(o) {
    const t = typeof o;
    if (t === "number" || t === "bigint" || t === "boolean") return o;
    if (o === null || t !== "object") return undefined;
    if (o.__pyfloat__ === true) return o;
    const v = o[__PY_BOXV];
    return v !== undefined && typeof v !== "string" ? v : undefined;
}
function __pyIsSeqData(o) {
    return typeof o === "string" || Array.isArray(o) || o instanceof Uint8Array;
}
const __PY_BOX_BINOPS = {
    __add__: (a, b) => pyAdd(a, b), __sub__: (a, b) => pySub(a, b), __mul__: (a, b) => pyMul(a, b),
    __truediv__: (a, b) => pyDiv(a, b), __floordiv__: (a, b) => pyFloorDiv(a, b), __mod__: (a, b) => pyMod(a, b),
    __divmod__: (a, b) => pyDivmod(a, b), __pow__: (a, b) => pyPow(a, b), __and__: (a, b) => pyBitAnd(a, b),
    __or__: (a, b) => pyBitOr(a, b), __xor__: (a, b) => pyBitXor(a, b), __lshift__: (a, b) => pyShiftLeft(a, b),
    __rshift__: (a, b) => pyShiftRight(a, b),
};
/** r1 S6: the base operation of a binary operator with a primitive box operand whose builtin
 *  dunders declined, when the exact operand's builtin method accepts the box's base kind: two
 *  real numbers (any arithmetic), an int and a sequence (`*`).
 *  Any other pair stays NotImplemented, so the operator's TypeError names the box's type. */
export function __pyBoxBinop(a, b, name) {
    const ab = a !== null && typeof a === "object" && a[__PY_BOXV] !== undefined;
    const bb = b !== null && typeof b === "object" && b[__PY_BOXV] !== undefined;
    if (!ab && !bb) return __pyNotImplemented;
    // the other operand must be an exact builtin value (a user object answered for itself)
    if ((!ab && __pyIsUserObj(a)) || (!bb && __pyIsUserObj(b))) return __pyNotImplemented;
    const op = __PY_BOX_BINOPS[name];
    if (op === undefined) return __pyNotImplemented;
    const ua = ab ? a[__PY_BOXV] : a, ub = bb ? b[__PY_BOXV] : b;
    const ra = __pyRealData(ua), rb = __pyRealData(ub);
    const ok = (ra !== undefined && rb !== undefined)
        || (name === "__mul__" && ((__pyIsIntData(ua) && __pyIsSeqData(ub)) || (__pyIsSeqData(ua) && __pyIsIntData(ub))));
    // (a str LEFT operand of `%` is printf formatting: the operator formats the box OBJECT itself,
    // its `__int__` / `__format__` / `__str__` overrides included -- never the base value)
    return ok ? op(ua, ub) : __pyNotImplemented;
}
function __pyIsIntData(v) {
    return typeof v === "bigint" || typeof v === "boolean" || (typeof v === "number" && Number.isInteger(v));
}
function __pyIsUserObj(o) {
    return o !== null && typeof o === "object" && o[__PY_BOXV] === undefined && o.__pyfloat__ !== true
        && !Array.isArray(o) && !(o instanceof Uint8Array) && !(o instanceof Map) && !(o instanceof Set)
        && Object.getPrototypeOf(o) !== Object.prototype;
}
/** r1 S6: a comparison whose dunders all declined, with a primitive box against an exact
 *  int / float / str: the base comparison of the values (CPython: `float.__eq__(5.0, B(5))`).
 *  undefined when not applicable. */
export function __pyBoxCmp(op, a, b) {
    if (!__PY_BOXES) return undefined;
    const ab = a !== null && typeof a === "object" && a[__PY_BOXV] !== undefined;
    const bb = b !== null && typeof b === "object" && b[__PY_BOXV] !== undefined;
    if (!ab && !bb) return undefined;
    const ua = ab ? a[__PY_BOXV] : a, ub = bb ? b[__PY_BOXV] : b;
    const num = __pyRealData(ua) !== undefined && __pyRealData(ub) !== undefined;
    const str = typeof ua === "string" && typeof ub === "string";
    return num || str ? op(ua, ub) : undefined;
}

/** The three-way order of a sort's pair: -1, 0 or 1, as `pyLt(a, b) ? -1 : pyLt(b, a) ? 1 : 0`. port:
 *  listobject.c:list_sort_impl picks unsafe_latin_compare / unsafe_unicode_compare / unsafe_long_compare /
 *  unsafe_float_compare when the keys are all of one exact type, so no general comparison runs per pair. Here the
 *  kind test is per pair (a primitive str pair, or two exact numbers): it gives the same order, and a pair of any
 *  other kind takes the two general comparisons, so a user comparison method runs exactly as before. */
export function __pyCmp3(a, b) {
    const ta = typeof a;
    if (ta === "object" && typeof b === "object") return pyLt(a, b) ? -1 : pyLt(b, a) ? 1 : 0; // two objects: the dispatch
    if (ta === "string" && typeof b === "string") return __ucdCmp(a, b);
    if (__pyCmpReal(a, b)) return a < b ? -1 : b < a ? 1 : 0;
    return pyLt(a, b) ? -1 : pyLt(b, a) ? 1 : 0;
}

export function pyLt(a, b) {
    // D-S5 (requirements 3.5): two primitive strings order by CODE POINT through the ONE comparator; a
    // primitive str has no user dunder, so this arm comes first.
    if (typeof a === "string" && typeof b === "string") return __ucdCmp(a, b) < 0;
    if (__pyCmpReal(a, b)) return a < b; // two exact numbers: the builtin compare (no slot to consult)
    // 609c r2 NB1: a set subclass operand takes the protocol below first (a user override wins)
    if (a instanceof Set && b instanceof Set && a.__pysub__ === undefined && b.__pysub__ === undefined) return a.size < b.size && __setLe(a, b);
    {
        const __r = __pyRichCmp(a, b, 0); // n639: THE do_richcompare dispatch (Py_LT)
        if (__r !== __pyNotImplemented && __r !== __PY_CMP_BUILTIN) return __r;
    }
    if (a instanceof Set && b instanceof Set) return __pySetSize(a) < __pySetSize(b) && __setLe(a, b);
    if (Array.isArray(a) && Array.isArray(b) && __seqKindOk(a, b)) return __seqLt(a, b);
    if (a instanceof Uint8Array && b instanceof Uint8Array) return __bytesLt(a, b);
    { const __bc = __pyBoxCmp(pyLt, a, b); if (__bc !== undefined) return __bc; } // 609c r1 S6
    __cmpTypeGuard("<", a, b);
    return a < b;
}

/**
 * Python less-than-or-equal comparison (see `pyLt` for dispatch order).
 */
export function pyLe(a, b) {
    if (typeof a === "string" && typeof b === "string") return __ucdCmp(a, b) <= 0;
    if (__pyCmpReal(a, b)) return a <= b; // two exact numbers: the builtin compare (no slot to consult)
    // 609c r2 NB1: a set subclass operand takes the protocol below first (a user override wins)
    if (a instanceof Set && b instanceof Set && a.__pysub__ === undefined && b.__pysub__ === undefined) return __setLe(a, b);
    {
        const __r = __pyRichCmp(a, b, 1); // n639: THE do_richcompare dispatch (Py_LE)
        if (__r !== __pyNotImplemented && __r !== __PY_CMP_BUILTIN) return __r;
    }
    if (a instanceof Set && b instanceof Set) return __setLe(a, b);
    if (Array.isArray(a) && Array.isArray(b) && __seqKindOk(a, b)) return !__seqLt(b, a);
    if (a instanceof Uint8Array && b instanceof Uint8Array) return !__bytesLt(b, a);
    { const __bc = __pyBoxCmp(pyLe, a, b); if (__bc !== undefined) return __bc; } // 609c r1 S6
    __cmpTypeGuard("<=", a, b);
    return a <= b;
}

/**
 * Python greater-than comparison (see `pyLt` for dispatch order).
 */
export function pyGt(a, b) {
    if (typeof a === "string" && typeof b === "string") return __ucdCmp(a, b) > 0;
    if (__pyCmpReal(a, b)) return a > b; // two exact numbers: the builtin compare (no slot to consult)
    // 609c r2 NB1: a set subclass operand takes the protocol below first (a user override wins)
    if (a instanceof Set && b instanceof Set && a.__pysub__ === undefined && b.__pysub__ === undefined) return b.size < a.size && __setLe(b, a);
    {
        const __r = __pyRichCmp(a, b, 4); // n639: THE do_richcompare dispatch (Py_GT)
        if (__r !== __pyNotImplemented && __r !== __PY_CMP_BUILTIN) return __r;
    }
    if (a instanceof Set && b instanceof Set) return __pySetSize(b) < __pySetSize(a) && __setLe(b, a);
    if (Array.isArray(a) && Array.isArray(b) && __seqKindOk(a, b)) return __seqLt(b, a);
    if (a instanceof Uint8Array && b instanceof Uint8Array) return __bytesLt(b, a);
    { const __bc = __pyBoxCmp(pyGt, a, b); if (__bc !== undefined) return __bc; } // 609c r1 S6
    __cmpTypeGuard(">", a, b);
    return a > b;
}

/**
 * Python greater-than-or-equal comparison (see `pyLt` for dispatch order).
 */
export function pyGe(a, b) {
    if (typeof a === "string" && typeof b === "string") return __ucdCmp(a, b) >= 0;
    if (__pyCmpReal(a, b)) return a >= b; // two exact numbers: the builtin compare (no slot to consult)
    // 609c r2 NB1: a set subclass operand takes the protocol below first (a user override wins)
    if (a instanceof Set && b instanceof Set && a.__pysub__ === undefined && b.__pysub__ === undefined) return __setLe(b, a);
    {
        const __r = __pyRichCmp(a, b, 5); // n639: THE do_richcompare dispatch (Py_GE)
        if (__r !== __pyNotImplemented && __r !== __PY_CMP_BUILTIN) return __r;
    }
    if (a instanceof Set && b instanceof Set) return __setLe(b, a);
    if (Array.isArray(a) && Array.isArray(b) && __seqKindOk(a, b)) return !__seqLt(a, b);
    if (a instanceof Uint8Array && b instanceof Uint8Array) return !__bytesLt(a, b);
    { const __bc = __pyBoxCmp(pyGe, a, b); if (__bc !== undefined) return __bc; } // 609c r1 S6
    __cmpTypeGuard(">=", a, b);
    return a >= b;
}

/**
 * Python not-equal comparison.
 */
export function pyNe(a, b) {
    // A.11 R2 (#541): `!=` is its OWN protocol -- `type(a).__ne__(b)` (reflected
    // first for a strict-subclass override), NotImplemented passing to the
    // other side, and `object.__ne__` = `not __eq__` unless that is
    // NotImplemented; the default when neither answers is `a is not b`. The
    // answer is UNCOERCED (`F() != E()` prints -456). Pairs without any
    // user-level __eq__/__ne__ keep the fast `!pyEq`.
    // n639: THE do_richcompare dispatch (Py_NE): slot_tp_richcompare's `__ne__`, or object.__ne__ inverting the
    // `__eq__` slot (looked up when it runs), each side when its call is reached
    // (two strings / two Numbers: no slot on either side, so the answer below is `!pyEq`, whose first test is this)
    const ta = typeof a;
    if (ta === typeof b && (ta === "string" || ta === "number")) return a !== b;
    const r = __pyRichCmp(a, b, 3);
    if (r === __PY_CMP_BUILTIN) return !pyEq(a, b);
    if (r !== __pyNotImplemented) return r;
    { const __bc = __pyBoxCmp(pyNe, a, b); if (__bc !== undefined) return __bc; } // 609c r1 S6
    return a !== b;
}

// F4 (v0.2.4): THE unary operand-type guard. The wave-15 arithmetic guard
// was binary-only — unary minus/plus and abs() never entered its dispatch,
// so `-'a'` → NaN, `-[1]` → -1, `abs(None)` → 0 leaked silent-wrong JS
// coercions where CPython raises TypeError. Runs AFTER dunder dispatch
// (__neg__/__pos__/__abs__ — Decimal/Fraction/PyFloat/PyComplex keep their
// own arms) — a numeric operand (number/bigint/bool, __arithNumOk) passes;
// everything else raises CPython's exact message shape
// ("bad operand type for unary -: 'str'" / "bad operand type for abs(): 'NoneType'").
function __unaryTypeGuard(op, a) {
    if (__arithNumOk(a)) return;
    throw new TypeError_(`bad operand type for ${op}: '${__pyTypeName(a)}'`);
}

/**
 * Python `abs()`. Dispatches `__abs__` when defined (Decimal/Fraction
 * return their own type, not a coerced float) — otherwise falls back to
 * plain `Math.abs`, guarded on numeric operands (F4).
 */
export function pyAbs(x) {
    // #490/#483: ONE binding authority (guard -> bind -> re-enter with the Python argc).
    if (arguments.length !== 1 || __pyIsKw(arguments[arguments.length - 1])) return pyAbs(...__pyArgBind("abs", arguments));
    // #575 (C3): brand arm BEFORE the dunder dispatch — a brand-only float box
    // (the glue's __PyFloatW) has no __abs__; re-box so abs(-0.0) stays 0.0.
    if (x != null && x.__pyfloat__ === true) return __pyF(Math.abs(__pyFnCall(__pyExcHost(x.valueOf), x)));
    {
        const __m = __pyTypeMeth(x, "__abs__");
        if (__m !== undefined) return __pyFnCall(__pyExcHost(__m), x);
    }
    // Python: abs() of an int of any magnitude stays an exact int; JS
    // Math.abs throws on BigInt ("Cannot convert a BigInt value to a number").
    if (typeof x === "bigint") return x < 0n ? -x : x;
    __unaryTypeGuard("abs()", x);
    return Math.abs(x);
}
__lincRegisterBuiltins(() => ({ abs: pyAbs })); // the builtin NAME's function object

/**
 * Python negative unary operator.
 */
export function pyNeg(a) {
    // A plain Number (an int, or a float that entered unboxed) is checked ONCE, first: an int zero
    // negates to the int 0 (CPython long_neg: `-medium_value(v)` is a C integer, never -0), while
    // JS `-0` is -0; -(-0.0) is 0.0 for a float too, and every other Number keeps JS negation (it
    // flips a NaN's sign, as float_neg does). This is also the compiler's lowering of `-x` for a
    // provably-numeric operand.
    if (typeof a === "number") return a === 0 ? 0 : -a;
    // #575 (C3): brand arm BEFORE the dunder dispatch — a brand-only float box
    // has no __neg__ (was: `-box(5)` → int -5); re-box keeps the float and the
    // sign of zero.
    if (a != null && a.__pyfloat__ === true) return __pyF(-__pyFnCall(__pyExcHost(a.valueOf), a));
    {
        const __m = __pyTypeMeth(a, "__neg__");
        if (__m !== undefined) return __pyFnCall(__pyExcHost(__m), a);
    }
    if (typeof a === "bigint") return __norm(-a);
    __unaryTypeGuard("unary -", a);
    // `-False` is the int 0 (bool inherits long_neg), never JS -0; `-True` is -1.
    return a === false ? 0 : -a;
}

/**
 * Python positive unary operator. Authority (#38): raw JS `+x` throws
 * "Cannot convert a BigInt value to a number" on a large int — `+int` is
 * the identity in Python, at any magnitude. Dispatches `__pos__` (boxed
 * floats return themselves; Decimal keeps its type), keeps int forms
 * unchanged, and raises CPython's TypeError for non-numerics (F4 — the
 * old ToNumber fallback returned NaN for `+'a'`).
 */
export function pyPos(a) {
    // #575 (C3): brand arm BEFORE the dunder dispatch (a brand-only box has no
    // __pos__ and would fall to the int-identity arm).
    if (a != null && a.__pyfloat__ === true) return a; // J2a r4: float_pos on an exact float is itself (the box is exact)
    {
        const __m = __pyTypeMeth(a, "__pos__");
        if (__m !== undefined) return __pyFnCall(__pyExcHost(__m), a);
    }
    if (typeof a === "bigint" || (typeof a === "number" && Number.isInteger(a))) return a;
    if (typeof a === "boolean") return a ? 1 : 0;
    __unaryTypeGuard("unary +", a);
    return +a;
}

/**
 * Python `print`. `sep.join(str(a) for a in args)` (Python default
 * `sep=" "`), followed by a newline — i.e. every arg is converted via
 * [`pyStr`] (Python semantics: bools/None/floats/containers all format
 * the CPython way, not JS's `console.log` inspector formatting) before
 * being joined and written out.
 */
export function pyPrint(...args) {
    // `print` called as a value with keywords (`p = print; p(x, file=f)`, `functools.partial(print, ...)`): the
    // keywords arrive as the MARKED trailing carrier; the argument parser's keyword set, then the keyword form
    if (args.length > 0 && __pyIsKw(args[args.length - 1])) {
        const kw = __pyKwTail("print", args, ["sep", "end", "file", "flush"]);
        return pyPrintKw(kw, ...__pyListCopy(args, undefined, args.length - 1));
    }
    console.log((($r) => __pyFnCall(__pyExcHost($r.join), $r, " "))(__pyFnCall(__pyExcHost(args.map), args, (a) => pyStr(a)))); // A.11 R5: pyStr(x, enc) is the decode form; never pass the map index
}
__lincRegisterBuiltins(() => ({ print: pyPrint })); // the builtin NAME's function object

/**
 * Python `str()`. Top-level strings pass through unquoted (Python's
 * `str("hi") == "hi"`, no quotes) — everything else (bool/None/numbers/
 * containers, and custom classes without their own `__str__`) delegates
 * to [`pyRepr`], which is exactly Python's own fallback rule: `str(x)`
 * prefers `x.__str__()`, then falls back to `repr(x)` — and for
 * containers `str(list) == repr(list)` in CPython (nested elements are
 * always shown via repr(), e.g. nested strings stay quoted).
 */
export function pyStr(obj, encoding, errors) {
    // #490: nullary `str()` is '' (CPython's default). Keyed on argument
    // COUNT, NOT `obj === undefined`: `str(None)` (null) AND `str(x?.m())`
    // (an optional-chain short-circuit → undefined, still Python None) must
    // render 'None' via pyRepr below, so only a true zero-arg call is ''.
    if (arguments.length === 0) return "";
    // jsc1 R4 (#527, RCA M4c): a keyword call (`str(b, encoding=...)`, `str(object=b, errors=...)`) binds through
    // THE binder (the `__PY_SIGS` "str" row), as `int()` does: a bound encoding OR errors is the decode form
    // (`object` defaults to b''), else `str(object)`; more than 3 positional arguments is the arity TypeError.
    if (__pyIsKw(arguments[arguments.length - 1]) || arguments.length > 3) return __pyStrBound(__pyArgBind("str", arguments));
    // A.11 R5: `str(bytes_like, encoding[, errors])` DECODES (CPython; the
    // old path repr'd the bytes). The arguments are validated like
    // CPython's str() clinic; a non-bytes first argument is its TypeError.
    // (CPython unicode_new_impl: any second or third argument is the decode form, whatever its value -- `str(1, 2)`
    // and `str(x, 1, [..])` are the clinic's TypeError of `encoding`. The runtime never passes `pyStr` as a host
    // callback: `str` as a value is the type object, and a host call of it with (value, index, array) is a 3-argument
    // Python call. An `undefined` position is a binder hole, never a Python argument.)
    if (arguments.length > 1 && (encoding !== undefined || errors !== undefined)) {
        // (jsc1 R4: a binder HOLE -- the type object called with `errors=` only, bound by THE call authority
        // into positions -- is the default encoding; str()'s clinic names the argument's TYPE: `not NoneType`)
        if (encoding === undefined && typeof errors === "string") encoding = "utf-8";
        encoding = __pyClinicStr(encoding, "str", "encoding", __pyTypeName(encoding));
        if (errors !== undefined) errors = __pyClinicStr(errors, "str", "errors", __pyTypeName(errors));
        // (CPython's PyUnicode_FromEncodedObject: a str -- a str subclass instance too -- first)
        if (__pyStrData(obj) !== undefined) throw new TypeError_("decoding str is not supported");
        if (!(obj instanceof Uint8Array)) throw new TypeError_(`decoding to str: need a bytes-like object, ${__pyTypeName(obj)} found`);
        return __pyBytesDecode(obj, encoding, errors === undefined ? "strict" : errors);
    }
    if (typeof obj === "string") return obj;
    if (obj != null && obj.__pyfloat__ === true) return pyFormatFloat(__pyFnCall(__pyExcHost(obj.valueOf), obj));
    {
        const __m = __pyTypeMeth(obj, "__str__");
        if (__m !== undefined) return __pyFnCall(__pyExcHost(__m), obj);
    }
    return __pyStrRest(obj);
}

// pyStr's steps after the type's `__str__` (none found): the runtime f-string field (runtime.js __pyFormatField)
// finishes `str(v)` here once it has read the type's `__str__` itself.
export function __pyStrRest(obj) {
    // F4: an exception's str() is its message (the single arg), not a dict
    // dump of its enumerable own props. Without this, `print(e)` / `str(e)`
    // over a caught error rendered `{'name': 'ZeroDivisionError'}`.
    // a runtime exception: its class's tp_str slot (BaseException_str & co.), never a `message`
    // attribute a program may have assigned; any other Error: its message, read once
    {
        const s = __pyExcStr(obj);
        if (s !== undefined) return s;
    }
    if (obj instanceof Error) {
        const m = obj.message;
        return m != null ? String(m) : "";
    }
    // Issue #97: the codegen renames a user-defined `__str__` to
    // `toString()` (Python-dunder → JS-idiom key transformation), so the
    // `__str__` probe above never sees it. A toString that is NOT one of
    // the natives (Object/Array/Set/Map inherit Object.prototype's or
    // Array.prototype's) is a user override — Python's str() would have
    // dispatched to it. Numbers/bigints/booleans keep the pyRepr path
    // (their native toString is JS formatting, not Python's).
    if (obj !== null && typeof obj === "object" && !Array.isArray(obj)
        && typeof obj.toString === "function"
        && obj.toString !== Object.prototype.toString) {
        return __pyFnCall(__pyExcHost(obj.toString), obj);
    }
    return pyRepr(obj);
}

// jsc1 R4 round 2: Argument Clinic's `str` converter (PyUnicode_Check: a str OR a str subclass instance, whose
// data is the argument) for every `encoding` / `errors` parameter of str() / bytes() / bytearray() / decode();
// anything else is `<f>() argument '<name>' must be str, not <type>` (`shown`: the caller's type spelling).
function __pyClinicStr(v, fname, argname, shown) {
    const d = __pyStrData(v);
    if (d === undefined) throw new TypeError_(`${fname}() argument '${argname}' must be str, not ${shown}`);
    return d;
}

function __pyStrBound(b) {
    if (!(1 in b) && !(2 in b)) return 0 in b ? pyStr(b[0]) : "";
    const obj = 0 in b ? b[0] : new PyBytes(0);
    // (a keyword call is str()'s Argument Clinic path: `_PyArg_BadArgument` says "not None"; the positional-only
    // vectorcall path in pyStr below says "not NoneType")
    const argName = (v) => (v === null || v === undefined ? "None" : __pyTypeName(v));
    const enc = 1 in b ? __pyClinicStr(b[1], "str", "encoding", argName(b[1])) : "utf-8";
    const err = 2 in b ? __pyClinicStr(b[2], "str", "errors", argName(b[2])) : "strict";
    if (__pyStrData(obj) !== undefined) throw new TypeError_("decoding str is not supported");
    if (!(obj instanceof Uint8Array)) throw new TypeError_(`decoding to str: need a bytes-like object, ${__pyTypeName(obj)} found`);
    return __pyBytesDecode(obj, enc, err);
}

/**
 * CPython-compatible shortest-round-trip float repr.
 *
 * PythScribe floats are plain JS `number`s (ints are BigInt-backed — see
 * pyRepr below), so every `number` reaching this function is a Python
 * float. CPython's `repr(float)` is the shortest decimal string that
 * round-trips back to the same double — the same class of algorithm
 * `Number.prototype.toExponential()` (no argument) already implements in
 * V8 — but CPython formats that digit string differently:
 *   - whole numbers get a trailing `.0` (JS: `"1"`, Python: `"1.0"`)
 *   - the fixed/scientific-notation switchover threshold differs (Python:
 *     scientific when the decimal-point position `decpt` is `<= -4` or
 *     `> 16`; JS switches much later, at `< -6` or `>= 21`)
 *   - the scientific exponent is always signed and zero-padded to 2
 *     digits (Python: `1e+16`, `5e-07`; JS: `1e+16`, `5e-7`)
 *
 * `toExponential()`'s digit string is the canonical shortest-round-trip
 * representation (a mathematically unique value for a given double), so
 * reusing it here — rather than re-implementing dtoa — guarantees the
 * same digits CPython's own shortest-repr algorithm would produce; only
 * the *formatting* (fixed vs. scientific, `.0`, exponent padding) needs
 * to be redone Python-style.
 */
export function pyFormatFloat(n) {
    // #319: a float-typed result can arrive as a BigInt when a whole-valued
    // float operation fell through the __intBin path (e.g. `10.0 ** 308`).
    // Convert to a double: finite → float-format ("1e+308"); too large →
    // OverflowError, matching CPython's int→float conversion limit.
    if (typeof n === "bigint") {
        const f = Number(n);
        if (!isFinite(f)) throw new OverflowError("int too large to convert to float");
        n = f;
    }
    // Option-B spike: unwrap a boxed float (preserves -0 via valueOf).
    if (n != null && n.__pyfloat__ === true) n = __pyFnCall(__pyExcHost(n.valueOf), n);
    if (Number.isNaN(n)) return "nan";
    if (n === Infinity) return "inf";
    if (n === -Infinity) return "-inf";
    const negative = n < 0 || Object.is(n, -0);
    const abs = Math.abs(n);
    if (abs === 0) return negative ? "-0.0" : "0.0";

    const m = /^(\d)(?:\.(\d+))?e([+-]\d+)$/.exec(abs.toExponential());
    const digits = m[1] + (m[2] || "");
    const exponent = parseInt(m[3], 10);
    const decpt = exponent + 1; // CPython's format_float_short "decpt"

    let out;
    if (decpt <= -4 || decpt > 16) {
        const mantissa = digits.length > 1 ? `${digits[0]}.${digits.slice(1)}` : digits;
        const sign = exponent < 0 ? "-" : "+";
        const expDigits = String(Math.abs(exponent)).padStart(2, "0");
        out = `${mantissa}e${sign}${expDigits}`;
    } else if (decpt <= 0) {
        out = `0.${"0".repeat(-decpt)}${digits}`;
    } else if (decpt >= digits.length) {
        out = `${digits}${"0".repeat(decpt - digits.length)}.0`;
    } else {
        out = `${digits.slice(0, decpt)}.${digits.slice(decpt)}`;
    }
    return negative ? `-${out}` : out;
}

/**
 * Construct a Python tuple value: a real JS `Array` (so indexing,
 * `.length`, iteration, spread, `Array.isArray`, and `pyEq`'s
 * element-wise compare all keep working unchanged) stamped with a
 * non-enumerable `.__pytuple__` marker so [`pyRepr`]/[`pyStr`] can print
 * `(a, b)` instead of `[a, b]`. Non-enumerable means the marker is
 * invisible to `Object.keys`, `for...in`, `JSON.stringify` (which for
 * arrays only ever walks index keys regardless of enumerability), and
 * object-spread — so it can't leak into equality, serialization, or
 * iteration. It does NOT survive operations that build a fresh array
 * (concatenation via spread, `.slice`, comprehensions) — a tuple derived
 * that way currently prints as a list. That mirrors how the codebase
 * already treats lists (no new gap) and is the accepted, documented
 * scope of the A4 fix: literal tuple construction, not every derived
 * tuple value.
 */
export function pyTuple(...items) {
    Object.defineProperty(__PY_STAMP_operators.fresh(items), "__pytuple__", { value: true, enumerable: false });
    return items;
}

/**
 * CPython-compatible repr. Recurses into containers.
 *
 *   repr(None)       → 'None'
 *   repr(True)       → 'True'
 *   repr(False)      → 'False'
 *   repr(3)          → '3'
 *   repr(3.14)       → '3.14'
 *   repr(1.0)        → '1.0'
 *   repr('hi')       → "'hi'"     (single quotes; switches to double if single inside)
 *   repr([1,2])      → '[1, 2]'
 *   repr({'a': 1})   → "{'a': 1}"
 *   repr({1, 2})     → '{1, 2}'   (Set)
 *   repr((1, 2))     → '(1, 2)'   (Tuple — distinguished by .__pytuple__ marker, see pyTuple)
 */
/**
 * #110: `tuple(iterable)` / first-class `tuple` — a FACTORY over pyTuple
 * (the PyTuple class constructor cannot be invoked without `new`, and
 * tuple values are marked arrays, not class instances).
 */
export function pyTupleOf(iterable) {
    // #348 family (eager-spread overflow): the old `pyTuple(...[...iterable])`
    // spreads the iterable into FUNCTION ARGUMENTS, which blows the call stack
    // (`RangeError: Maximum call stack size exceeded`) on large inputs —
    // `tuple(large_list)` overflowed at ~10^5 elements (EvalPerf Mbpp/587).
    // Build the marked array by iterative consumption instead; no spread.
    if (iterable === undefined) return pyTuple();
    let items;
    if (Array.isArray(iterable)) {
        // 609c (c): a builtin-subclass instance's `__iter__` override feeds tuple()
        items = iterable.__pysub__ !== undefined && __pySubOv(iterable, "__iter__") !== undefined
            ? __PY_STAMP_operators.fresh([...iterable]) : __pyArrCopy(iterable);
    } else if (__pyIsPlainDict(iterable) && typeof iterable[Symbol.iterator] !== "function") {
        // Dict-shaped plain object (A.11 C9 r2: THE shared predicate — prototype
        // `Object.prototype` OR `null`, the same test every iteration authority
        // applies); it has no Symbol.iterator, so `[...iterable]` would throw.
        // CPython's `tuple(d)` yields the dict's KEYS.
        items = __PY_STAMP_operators.fresh(__pyOwnKeys(iterable)); // r6: symbol keys included (a new tuple: `PySequence_Tuple`)
    } else {
        // 609a: THE materialiser (pySeq): a Map-backed dict yields its KEYS,
        // a `__getitem__`-only instance the sequence protocol, a non-iterable
        // CPython's "'X' object is not iterable" (the bare spread yielded
        // entries / a JS-shaped error).
        items = pySeq(iterable);
        if (items === iterable) items = __pyArrCopy(items);
    }
    // (`items` is an array this function or `pySeq` allocated and stamped, or the result of a host value's own
    // `slice`, which keeps its ownership: `PyTuple_New` types only what it allocates)
    Object.defineProperty(items, "__pytuple__", { value: true, enumerable: false });
    return items;
}

// `list(iterable)` — a fresh mutable list. Routes through pySeq (which yields
// KEYS for plain-object / Map-backed dicts, code points for strings, and
// materializes ranges / generators / sets) and always COPIES so the result is
// independent of the source. Plain `Array.from` returned `[]` for plain-object
// dicts (no Symbol.iterator) and entries — not keys — for Maps.
export function pyListOf(iterable) {
    if (iterable === undefined) return __PY_STAMP_operators.fresh([]);
    const seq = pySeq(iterable);
    // pySeq returns the input array itself for arrays (and marked tuples); a
    // list must be an independent, unmarked array, so copy in that case. Every other result of pySeq is an array
    // pySeq allocated and stamped (`list_vectorcall` -> `PyList_New`), or a host iterator's own `__drain` result,
    // returned as it is.
    return seq === iterable ? __pyArrCopy(seq) : seq;
}

// The copy of an array for `list(x)` / `tuple(x)`: a sequence the runtime created (stamped) is copied by index, never
// through its species constructor, into a new array allocated here and stamped (`Objects/listobject.c:list_slice` ->
// `PyList_New`). Any other array is copied by its own `slice`, as main does, and the result keeps the ownership it
// has: a host value chooses what its `slice` returns.
function __pyArrCopy(x) {
    if (__PY_STAMP_operators.has(x)) return __PY_STAMP_operators.fresh(__pyListCopy(x));
    return __pyFnCall(__pyExcHost(x.slice), x);
}

// #329 / A.4-U D-S6: repr escapes exactly the cps `str.isprintable()` rejects, Cn INCLUDED (CPython escapes
// every unassigned cp; the old assigned-only __NP_RANGES table, deleted, left ~819,000 of them raw). The ONE
// source is the pinned PROPS `printable` bit (ucd.js __ucdPrintable).

// FULL_SURFACE #3: CPython's default object repr shows an identity address
// (`<__main__.Foo object at 0x7f9c1a2b3c40>`). JS has no addresses, so hand
// out a stable-per-object SYNTHETIC one (same object → same address for its
// lifetime; distinct live objects → distinct addresses), formatted like a
// CPython pointer (lowercase hex, 12 digits).
const __pyAddrMap = new WeakMap();
let __pyAddrNext = 0x7f6c00000000;
function __pyObjAddr(obj) {
    let a = __pyAddrMap.get(obj);
    if (a === undefined) {
        a = __pyAddrNext;
        __pyAddrNext += 0x40;
        __pyAddrMap.set(obj, a);
    }
    return (($r) => __pyFnCall(__pyExcHost($r.padStart), $r, 12, "0"))(__pyFnCall(__pyExcHost(a.toString), a, 16));
}

// E3: in-flight container repr tracking for the self-reference placeholder.
const __reprSeen = new Set();

export function pyRepr(obj) {
    if (obj === null || obj === undefined) return "None";
    if (typeof obj === "boolean") return obj ? "True" : "False";
    if (typeof obj === "bigint") return __pyIntToDec(obj); // I6: THE int->text authority
    // Option-B spike: any __pyfloat__-branded box (incl. the WASM glue's
    // local brand class) reprs as a Python float.
    if (obj.__pyfloat__ === true) return pyFormatFloat(__pyFnCall(__pyExcHost(obj.valueOf), obj));
    // Functions: interned builtin type objects and compiled classes repr as
    // CPython classes (`<class 'int'>` / `<class 'A'>`); plain functions get
    // the CPython function form (the address is synthetic — JS has none).
    if (typeof obj === "function") {
        if (obj.__pytype__) return `<class '${obj.__name__}'>`;
        if (obj === pyType) return "<class 'type'>"; // jsc1 R1 (#541 sweep): `type` is a class, not a function
        if (obj.__pyalias__ === true) return __pyFnCall(__pyExcHost(obj.__repr__), obj); // r2 SF1: a generic alias (`list[int]`)
        // a callable OBJECT of the inclusion table (a module's function or class, a builtin
        // function) reprs as CPython's text, or the observation refuses (a repr CPython prints with an address)
        const lo = __lincObjOf(obj);
        if (lo !== undefined) {
            if (lo[4] === null) __lincRefuse(lo[0], lo[1], lo[2], "repr");
            return lo[4];
        }
        // A.11 (#545): the builtin `TypeError` VALUE is the JS global (the
        // codegen never shadows it); it is Python's TypeError class.
        if (obj === TypeError) return "<class 'TypeError'>";
        if (/^class[\s{(]/.test(Function.prototype.toString.call(obj))) {
            // A.11 batch-2 r1 S3: a class that declares a non-builtins
            // `__module__` (`_io.TextIOWrapper`, `collections.defaultdict`)
            // reprs qualified, as CPython does.
            // jsc1 R1 (#541): a COMPILED class (own `__mro__`, no declared `__module__`) lives
            // in `__main__` (known-limitations D6: the one module name the JS target reports), so
            // it reprs `<class '__main__.Outer.Inner'>` by its qualname, as CPython does; the
            // runtime's own classes (the exception tree) stay `<class 'ValueError'>`.
            // (a JS static inherits down the class chain, so only an OWN `__module__` counts; the
            // root `object` -- the one compiled-class MRO of length 1 -- is `builtins`)
            let mod = Object.prototype.hasOwnProperty.call(obj, "__module__") ? obj.__module__ : undefined;
            if (mod === undefined && Object.prototype.hasOwnProperty.call(obj, "__mro__")) {
                mod = obj.__mro__.length === 1 ? "builtins" : "__main__";
            } else if (mod === undefined && Object.prototype.hasOwnProperty.call(obj, "__qualname__")) {
                mod = "__main__"; // a compiled exception subclass (no __pyClass, but the codegen's qualname stamp)
            }
            const qual = typeof mod === "string" && mod !== "builtins" ? `${mod}.` : "";
            return `<class '${qual}${obj.__qualname__ || obj.__name__ || obj.name}'>`;
        }
        return `<function ${obj.__name__ || obj.name || "<lambda>"} at 0x000000000000>`;
    }
    // Round-3 pythonic sweep: a user-defined `__repr__` wins (class
    // instances previously repr'd as their enumerable-own-props dict).
    // Containers (Array/Map/Set/plain dicts) never define __repr__, so
    // the probe is safe ahead of the container branches.
    if (typeof obj === "object" && typeof obj.__repr__ === "function") {
        return __pyFnCall(__pyExcHost(obj.__repr__), obj);
    }
    if (typeof obj === "number") {
        // PythScribe ints are usually BigInt-backed (see pyRepr's final
        // String(obj) fallback for bigint) — EXCEPT small ints (abs <=
        // Number.MAX_SAFE_INTEGER) and safe-range BigInt-arithmetic
        // results, which are demoted to plain `number` for performance
        // (see codegen's ExprKind::IntLiteral / __norm()). That means a
        // plain `number` that is an exact integer *within* the safe range
        // is genuinely ambiguous at this point — it could be a small
        // Python int (no trailing `.0`) or a whole-number Python float
        // (`1.0` — wants `.0`) — the two compile to the identical JS
        // value and there is no runtime tag to tell them apart.
        //
        // Outside the safe-integer range, a real Python int would have
        // stayed BigInt, so a huge plain `number` here is unambiguously a
        // float — and any non-integer value is unambiguously a float too
        // (Python ints are always exact). Both go through pyFormatFloat.
        //
        // For the ambiguous case, default to int-like display (no `.0`)
        // — ints are overwhelmingly more common, and this preserves prior
        // (pre-A4) behavior for the common case. The specific case this
        // leaves unfixed — a whole-number float value reaching pyRepr
        // through an untyped channel (nested in a list/dict/tuple
        // literal, returned from an unannotated function, etc.) — is a
        // documented, accepted residual gap of the A4 fix. Where the
        // float-ness IS statically known at compile time (a literal like
        // `1.0`, a `float`-annotated variable, `/` division, ...), the
        // *compiler* resolves the ambiguity upstream — see the A4 note
        // above emit_call's print/str/repr handling and the f-string
        // FStringPart::Expr case in crates/pyths_codegen_js/src/emit.rs
        // — by pre-formatting with pyFormatFloat at the call site, so
        // this ambiguous branch is never reached for those cases.
        if (Number.isInteger(obj) && Math.abs(obj) <= Number.MAX_SAFE_INTEGER) {
            return String(obj);
        }
        // Authority (#464): an integer-valued Number PAST the safe range is
        // an int too (it can only arrive from a native-JS boundary — in-`.ps`
        // large ints are BigInt and integer-valued floats are boxed). Print
        // it exactly as an int (String() would switch to exponent form at
        // 1e21; CPython int repr never does).
        if (Number.isInteger(obj)) {
            return __pyIntToDec(obj); // I6: THE int->text authority (the digit limit)
        }
        return pyFormatFloat(obj);
    }
    if (typeof obj === "string") {
        // CPython repr: prefer single quotes; use double if string
        // contains single but no double; escape both as backslash-quote
        // if both present. Since #95 string literals hold their DECODED
        // characters, repr must re-escape them the way CPython does:
        // backslash, \t \n \r by name, other control chars as \xNN.
        let body = "";
        for (const ch of obj) {
            if (ch === "\\") body += "\\\\";
            else if (ch === "\t") body += "\\t";
            else if (ch === "\n") body += "\\n";
            else if (ch === "\r") body += "\\r";
            else {
                const cp = __pyFnCall(__pyExcHost(ch.codePointAt), ch, 0);
                // #329 / A.4-U: escape every cp `str.isprintable()` rejects
                // (Cc/Cf/Cs/Co/Cn/Zl/Zp/Zs except ASCII space; the PROPS bit).
                // \xNN for <0x100, \uNNNN for <0x10000, else \UNNNNNNNN.
                if (!__ucdPrintable(cp)) {
                    body += cp < 0x100 ? "\\x" + (($r) => __pyFnCall(__pyExcHost($r.padStart), $r, 2, "0"))(__pyFnCall(__pyExcHost(cp.toString), cp, 16))
                        : cp < 0x10000 ? "\\u" + (($r) => __pyFnCall(__pyExcHost($r.padStart), $r, 4, "0"))(__pyFnCall(__pyExcHost(cp.toString), cp, 16))
                        : "\\U" + (($r) => __pyFnCall(__pyExcHost($r.padStart), $r, 8, "0"))(__pyFnCall(__pyExcHost(cp.toString), cp, 16));
                } else {
                    body += ch;
                }
            }
        }
        if (!__pyFnCall(__pyExcHost(body.includes), body, "'")) return `'${body}'`;
        if (!__pyFnCall(__pyExcHost(body.includes), body, '"')) return `"${body}"`;
        return `'${__pyFnCall(__pyExcHost(body.replace), body, /'/g, "\\'")}'`;
    }
    // E3: self-referential containers print CPython's placeholder instead
    // of recursing forever (list [...], tuple (...), dict {...}).
    if (__reprSeen.has(obj)) {
        if (obj.__pytuple__) return "(...)";
        if (Array.isArray(obj)) return "[...]";
        return "{...}";
    }
    if (typeof obj.__pytuple__ !== "undefined" || (Array.isArray(obj) && obj.__pytuple__)) {
        __reprSeen.add(obj);
        try {
            const inner = (($r) => __pyFnCall(__pyExcHost($r.join), $r, ", "))(__pyFnCall(__pyExcHost(obj.map), obj, pyRepr));
            return obj.length === 1 ? `(${inner},)` : `(${inner})`;
        } finally { __reprSeen.delete(obj); }
    }
    if (Array.isArray(obj)) {
        // A.11 R19 (#543): a range reprs as CPython's `range(0, 4)` /
        // `range(1, 4, 2)` (the step only when it is not 1).
        {
            const r = obj[__PY_RANGE];
            if (r !== undefined) {
                return r.step == 1 ? `range(${r.start}, ${r.stop})` : `range(${r.start}, ${r.stop}, ${r.step})`;
            }
        }
        __reprSeen.add(obj);
        try {
            const body = `[${(($r) => __pyFnCall(__pyExcHost($r.join), $r, ", "))(obj.map(pyRepr))}]`;
            // A.11 R18: a dict view (runtime.js __pyDictView brand) reprs as
            // CPython's `dict_keys([...])` / `dict_values` / `dict_items`.
            return obj[__PY_DICTVIEW] !== undefined ? `${obj[__PY_DICTVIEW]}(${body})` : body;
        } finally { __reprSeen.delete(obj); }
    }
    if (obj instanceof Set) {
        // #490s r1: a frozenset (brand) reprs as CPython's `frozenset({...})`.
        const frozen = obj.__pyfrozen__ === true;
        // 609c: a set / frozenset SUBCLASS reprs with its class name (`X({1, 2})`, `X()`), over
        // the storage (never an `__iter__` override)
        const sub = obj.__pysub__ !== undefined ? __pyTypeName(obj) : null;
        if (obj.size === 0) return sub !== null ? `${sub}()` : (frozen ? "frozenset()" : "set()");
        __reprSeen.add(obj);
        try {
            const items = sub !== null ? [...__pyFnCall(__pyExcHost(obj.__pysub__.prototype.values), obj)] : [...obj];
            const body = `{${items.map(pyRepr).join(", ")}}`;
            return sub !== null ? `${sub}(${body})` : (frozen ? `frozenset(${body})` : body);
        } finally { __reprSeen.delete(obj); }
    }
    if (obj instanceof Map) {
        // Explicit .entries(): PyDict's default iterator yields KEYS.
        __reprSeen.add(obj);
        try {
            const parts = [];
            for (const [k, v] of obj.entries()) parts.push(`${pyRepr(k)}: ${pyRepr(v)}`);
            return `{${parts.join(", ")}}`;
        } finally { __reprSeen.delete(obj); }
    }
    if (typeof obj.__repr__ === "function") return __pyFnCall(__pyExcHost(obj.__repr__), obj);
    // F4: CPython repr of an exception is `Name('message')`, not a dict of
    // its enumerable own props. Must precede the plain-object branch (an
    // Error's `name` is an own enumerable prop and would otherwise leak).
    if (obj instanceof Error) {
        // Round-4 sweep: prefer the class's `__name__` (set for runtime and
        // compiled user exception classes) over `obj.name`, which a subclass
        // inherits from its base; and render from `args` when present so
        // multi-arg exceptions repr as `MyErr('boom', 42)` like CPython.
        const nm = __pyTypeOf(obj)?.__name__ ?? obj.name;
        if (Array.isArray(obj.args)) {
            return `${nm}(${(($r) => __pyFnCall(__pyExcHost($r.join), $r, ", "))(__pyFnCall(__pyExcHost(obj.args.map), obj.args, (a) => pyRepr(a)))})`;
        }
        const msg = obj.message;
        return `${nm}(${msg != null && msg !== "" ? pyRepr(String(msg)) : ""})`;
    }
    if (typeof obj === "object") {
        // FULL_SURFACE #3: only PLAIN-prototype objects are the dict
        // representation. A class INSTANCE with no __repr__/__str__ gets
        // CPython's default `<module.Class object at 0x…>` (it used to fall
        // into the dict branch and print `{}`).
        const proto = Object.getPrototypeOf(obj);
        if (proto !== Object.prototype && proto !== null) {
            // 609b: a coroutine (`<coroutine object Q at 0x…>`, Q its __qualname__) and
            // its `__await__()` wrapper — before the generator duck-type arm below.
            const co = obj.__pycoro__;
            if (co !== undefined) {
                return co === obj
                    ? `<coroutine object ${co.__qualname__} at 0x${__pyObjAddr(obj)}>`
                    : `<coroutine_wrapper object at 0x${__pyObjAddr(obj)}>`;
            }
            // A.11 R18: a generator object reprs as CPython's
            // `<generator object f at 0x…>` (the name from the codegen's
            // __pyGenDef stamp; a generator expression is `<genexpr>`).
            if (typeof obj.next === "function" && typeof obj.throw === "function"
                && typeof obj.return === "function" && typeof obj[Symbol.iterator] === "function") {
                const lg = __lincGenOf(obj); // a standard-library iterator class's instance is not a `generator`
                if (lg !== undefined) __lincRefuse(lg[0], lg[1], lg[2], "repr");
                const gn = obj.__pygenname__ !== undefined ? obj.__pygenname__ : "<genexpr>";
                return `<generator object ${gn} at 0x${__pyObjAddr(obj)}>`;
            }
            // 609a: a builtin iterator object (runtime.js __PyIterBase)
            // reprs as its CPython type: `<map object at 0x…>`.
            const it = obj.__pytypeobj__;
            if (it !== undefined && it !== null && typeof it.__name__ === "string") {
                return `<${it.__name__} object at 0x${__pyObjAddr(obj)}>`;
            }
            const ctor = __pyTypeOf(obj);
            const nm = (ctor && (ctor.__name__ || ctor.name)) || "object";
            const mod = (ctor && ctor.__module__) || "__main__";
            // A.11 R18: builtins print bare (`<object object at 0x…>`).
            if (mod === "builtins") return `<${nm} object at 0x${__pyObjAddr(obj)}>`;
            return `<${mod}.${nm} object at 0x${__pyObjAddr(obj)}>`;
        }
        // a standard-library MODULE object is not a dict; CPython's repr names a platform
        // file path, so the observation refuses
        if (proto === null && __pyIsModuleNs(obj)) {
            const lm = __lincModuleOf(obj);
            if (lm !== undefined) __lincRefuse("A", lm, "__repr__");
        }
        // a `property` object reprs with an address: the observation refuses
        if (obj.__pyproperty__ === true) __lincRefuse("B", "builtins", "property", "repr");
        // Plain object → dict repr
        // branded repr V2′ (U-1b, test-only audit, read at CALL time): the
        // CPython differential sets `__PYTHS_BRAND_AUDIT__`, and an UNBRANDED
        // plain dict that holds an own CALLABLE under a brand key (R1′: it must
        // be branded) then reprs as `JSdict{…}` — so every such value CPython
        // reprs as a dict, in any row, must carry the brand or the row goes RED.
        const unbranded = globalThis.__PYTHS_BRAND_AUDIT__ === true && obj[__PYDICT_SYM] !== obj
            && Object.getPrototypeOf(obj) === Object.prototype && __pyHoldsBrandCallable(obj);
        __reprSeen.add(obj);
        try {
            const parts = [];
            for (const k of __pyOwnKeys(obj)) { // r6: symbol entries shown, not hidden
                parts.push(`${pyRepr(k)}: ${pyRepr(obj[k])}`);
            }
            return `${unbranded ? "JSdict" : ""}{${parts.join(", ")}}`;
        } finally { __reprSeen.delete(obj); }
    }
    return String(obj);
}
__lincRegisterBuiltins(() => ({ repr: pyRepr })); // the builtin NAME's function object

// ============================================================
// Complex numbers (#283 / delta4)
// ============================================================
// Minimal runtime `complex` type — the PACKAGE twin of the codegen's
// inlined PyComplex block (crates/pyths_codegen_js/src/emit.rs). The
// emitter lowers an imaginary literal `1j` to `pyComplex(0, 1)` and
// imports it from the runtime package, so BOTH entry points must
// export it (previously only the inline `pyths run` path had it —
// any compiled module using a complex literal failed ESM
// instantiation). Construction from real+imag, .real/.imag,
// + - * (mixed int/float/complex), abs() →
// hypot (a float), ==, and a CPython-matching repr. `cmath` and
// complex `/`, `**` are out of scope. Each dunder returns a fresh
// PyComplex; pyAdd/pySub/pyMul dispatch here through __add__ etc.

function __complexFmtPart(x, forceSign) {
    let s;
    if (!isFinite(x)) { s = Number.isNaN(x) ? "nan" : (x > 0 ? "inf" : "-inf"); }
    // (#530 r3: an integral part at or past 1e16 is repr'd in exponent form, CPython's 'r' format:
    // `complex(2**63, 1)` is (9.223372036854776e+18+1j), never the integer digits)
    else if (Number.isInteger(x) && Math.abs(x) < 1e16) { s = (Object.is(x, -0) ? "-0" : String(x)); }
    else { s = pyFormatFloat(x); }
    if (forceSign && s[0] !== "-") s = "+" + s;
    return s;
}
function __complexRepr(re, im) {
    // Pure-imaginary (real is +0.0): print just the imaginary part, no parens.
    if (re === 0 && !Object.is(re, -0)) return __complexFmtPart(im, false) + "j";
    return "(" + __complexFmtPart(re, false) + __complexFmtPart(im, true) + "j)";
}
function __toComplexLong(v) {
    const d = Number(v);
    if (d === Infinity || d === -Infinity) throw new OverflowError("int too large to convert to float");
    return d;
}
/** port: complexobject.c:complex_richcompare for `z` (a complex) and `w`, `eq` true for Py_EQ, false for Py_NE.
 *  - `PyLong_Check(w)` (an int, a bool, an int-subclass instance: its storage): `imag == 0` hands
 *    `(float(real), w)` to PyObject_RichCompare, i.e. floatobject.c:float_richcompare's EXACT int / double
 *    comparison (JS `Number == BigInt` and `Number == Number` are exact; a NaN is unequal); otherwise unequal;
 *  - `PyFloat_Check(w)` (a float, the float box, a float-subclass instance): `real == w && imag == 0`;
 *  - `PyComplex_Check(w)` (a complex, a subclass instance, the other runtime copy's complex): componentwise;
 *  - anything else: NotImplemented (so a Decimal / Fraction / user `__eq__` decides). */
function __pyCplxRich(z, w, eq) {
    const re = z.real, im = z.imag;
    let v = w;
    if (v !== null && typeof v === "object" && v[__PY_SUBKIND] !== undefined
        && (v[__PY_SUBKIND] === "int" || v[__PY_SUBKIND] === "float")) v = __pyUnbox(v);
    let equal;
    if (typeof v === "bigint" || typeof v === "boolean" || (typeof v === "number" && Number.isInteger(v))) {
        equal = im === 0 && (typeof v === "boolean" ? re === (v ? 1 : 0) : re == v); // (exact: see above)
    } else if (typeof v === "number") {
        equal = re === v && im === 0;
    } else if (v !== null && typeof v === "object" && v.__pyfloat__ === true) {
        equal = re === __pyFnCall(__pyExcHost(v.valueOf), v) && im === 0;
    } else if (v !== null && typeof v === "object" && v.__pycomplex__ === true) {
        equal = re === Number(v.real) && im === Number(v.imag);
    } else {
        return __pyNotImplemented;
    }
    return eq ? equal : !equal;
}
// ═══ n639: complexobject.c's arithmetic (CPython 3.14.7) ═══
// (every result is built as a PyComplex: no JS number ARRAY ever carries a part -- V8's packed-double arrays may
// rewrite a NaN's sign bit, the transport nanprop closed)
/** port: complexobject.c:real_to_double -- a float (a float box, a float-subclass instance: its storage) or an int (a
 *  bool, an int-subclass instance: PyLong_AsDouble, OverflowError past the double range); undefined for anything
 *  else. */
function __pyCplxRealOf(v) {
    if (v !== null && typeof v === "object" && (v[__PY_SUBKIND] === "int" || v[__PY_SUBKIND] === "float")) v = __pyUnbox(v);
    const t = typeof v;
    if (t === "number") return v;
    if (t === "boolean") return v ? 1 : 0;
    if (t === "bigint") return __toComplexLong(v);
    if (v !== null && t === "object" && v.__pyfloat__ === true) return __pyFnCall(__pyExcHost(v.valueOf), v);
    return undefined;
}
/** PyComplex_Check: a complex, a complex-subclass instance, the other runtime copy's complex (its brand). */
const __pyCplxIs = (v) => v !== null && typeof v === "object" && v.__pycomplex__ === true;
/** C's `errno == EDOM` for the complex kernels: ONE module variable, reset before each kernel runs. The kernels are
 *  pure arithmetic (no user code, no re-entry), so it is never observed by two operations at once, and nothing is
 *  allocated per operation (Mandelbrot `z*z + c`). */
let __cEdom = false;
/** port: complexobject.c:COMPLEX_BINOP(NAME, FUNC) for `v OP w`; `errno == EDOM` is "division by zero". */
function __pyCplxBinop(v, w, cc, cr, rc) {
    __cEdom = false;
    let r;
    // (one operand is always the complex receiver: COMPLEX_BINOP's "neither is a complex" arm cannot be reached)
    if (__pyCplxIs(v) && __pyCplxIs(w)) {
        r = cc(Number(v.real), Number(v.imag), Number(w.real), Number(w.imag));
    } else if (__pyCplxIs(w)) {
        const a = __pyCplxRealOf(v);
        if (a === undefined) return __pyNotImplemented;
        r = rc(a, Number(w.real), Number(w.imag));
    } else {
        const b = __pyCplxRealOf(w);
        if (b === undefined) return __pyNotImplemented;
        r = cr(Number(v.real), Number(v.imag), b);
    }
    if (__cEdom) throw new ZeroDivisionError("division by zero");
    return r;
}
// ── The NaN a complex kernel answers (complexobject.c's `+ - * /` kernels as the reference build compiles them) ──
// IEEE 754 leaves open WHICH NaN an operation answers when two meet, and JS leaves the NaN bits of every result open,
// so a kernel written as plain JS arithmetic answers whatever operand order V8's compiler picks (commuting a product
// or a sum, dropping a `* 1`) and whatever NaN its constant folding makes, and that can change between the
// interpreter and optimised code. CPython's answer is fixed by its compiled code, and two builds of one CPython
// version order the operands differently. The reference build is the release host's: CPython 3.14.7 for Windows
// x86-64 (the python.org build). It runs each kernel as SSE2 instructions in the operand order written at each
// kernel below, and an SSE2 operation answers its FIRST source operand when that is a NaN, else its second,
// quietened (Intel SDM vol. 1, table 4-7), and a NEW NaN (inf/inf, 0*inf, inf-inf) is the default NaN
// 0xfff8000000000000; a subtraction is a real subtraction (the subtrahend's NaN keeps its sign), and a negation is a
// sign-bit flip (`xorps`), of a NaN too. So an operand's NaN propagates with its sign and payload wherever it is the
// first NaN an operation meets in that order. Each kernel computes in plain JS first: a non-NaN result never depends
// on the operand order. Only a NaN part is re-computed through these operations.
const __cNaNView = new DataView(new ArrayBuffer(8));
function __cNaNBits(hi) { __cNaNView.setUint32(0, hi); __cNaNView.setUint32(4, 0); return __cNaNView.getFloat64(0); }
const __cDefNaN = __cNaNBits(0xfff80000); // the x86-64 default ("real indefinite") NaN
const __cPyNaN = __cNaNBits(0x7ff80000); // Py_NAN (pymath.h: `(double)NAN`)
/** SSE2's answer for `x OP y` once the result is a NaN: x (quietened) if a NaN, else y (quietened), else new. */
function __cNaNOp(x, y) {
    const n = x !== x ? x : y !== y ? y : undefined;
    if (n === undefined) return __cDefNaN;
    __cNaNView.setFloat64(0, n);
    const hi = __cNaNView.getUint32(0);
    if ((hi & 0x00080000) !== 0) return n;
    __cNaNView.setUint32(0, hi | 0x00080000); // a signalling NaN is quietened
    return __cNaNView.getFloat64(0);
}
// ── The NaN the C library answers (the reference build's maths library, for the functions _Py_c_pow and cmath call
// with a NaN) ── A function of one argument answers that argument, quietened, sign and payload kept; a NaN it makes
// itself (cos / sin of an infinity, log of a negative) is the default NaN. atan2(y, x) answers x's NaN when both
// are NaNs, else the one that is. hypot and pow answer their first NaN argument. Each non-NaN result is the host's
// (`r`, computed by the caller's `Math.<f>`): only the NaN is decided here, so no JS-chosen NaN leaves a kernel.
const __mNaN1 = (r, x) => (r === r ? r : __cNaNOp(x, x));
/** The C library's hypot(x, y) as the reference build's library computes it: `sqrt(x*x + y*y)`, each operation
 *  rounded once, the operands scaled by a power of two where a square would leave the normal doubles (so the scaling
 *  is exact and the value is the unscaled expression's on an unbounded exponent range). It is NOT the correctly
 *  rounded root, and _Py_c_pow's and cmathmodule.c's branches read its exact value: the magnitude of a point of the
 *  unit circle is exactly 1 here wherever it is in CPython (`log(vabs) == 0` decides _Py_c_pow's phase). An infinite
 *  part answers +inf (beside a NaN too); else a NaN part answers a NaN (the caller picks which). `abs`,
 *  `cmath.polar` and `cmath.isclose` (CPython's _Py_c_abs) answer it too. */
const __cTwo600 = 2 ** 600, __cTwoM600 = 2 ** -600, __cTwo500 = 2 ** 500, __cTwoM400 = 2 ** -400;
function __cHypot(x, y) {
    const r = Math.sqrt(x * x + y * y);
    // (r in this window: neither square overflowed, and a square that underflowed is below half an ulp of the sum)
    if (r >= __cTwoM400 && r <= __cTwo500) return r;
    if (x < 0) x = -x;
    if (y < 0) y = -y;
    if (x === Infinity || y === Infinity) return Infinity;
    if (x !== x || y !== y) return NaN;
    if (r > __cTwo500) {
        x *= __cTwoM600; y *= __cTwoM600;
        return Math.sqrt(x * x + y * y) * __cTwo600;
    }
    x *= __cTwo600; y *= __cTwo600;
    return Math.sqrt(x * x + y * y) * __cTwoM600;
}
const __mAtan2 = (y, x) => { const r = Math.atan2(y, x); return r === r ? r : __cNaNOp(x, y); };
const __mHypot = (x, y) => { const r = __cHypot(x, y); return r === r ? r : __cNaNOp(x, y); };
const __xAdd = (x, y) => { const r = x + y; return r === r ? r : __cNaNOp(x, y); };
const __xSub = (x, y) => { const r = x - y; return r === r ? r : __cNaNOp(x, y); };
const __xMul = (x, y) => { const r = x * y; return r === r ? r : __cNaNOp(x, y); };
const __xDiv = (x, y) => { const r = x / y; return r === r ? r : __cNaNOp(x, y); };
/** `xorps` with the sign mask: -x, the sign bit of a NaN flipped too. */
function __xNeg(x) {
    if (x === x) return -x;
    __cNaNView.setFloat64(0, x);
    __cNaNView.setUint8(0, __cNaNView.getUint8(0) ^ 0x80);
    return __cNaNView.getFloat64(0);
}
// port: complexobject.c:_Py_c_sum / _Py_cr_sum / _Py_rc_sum, _Py_c_diff / _Py_cr_diff / _Py_rc_diff, as
// complex_add / complex_sub inline them. The reference build's operand order, the LEFT operand of the Python
// operator first in every shape: a.real + b.real, a.imag + b.imag; a.real + x; x + b.real (the imaginary part
// copied); a.real - b.real, a.imag - b.imag; a.real - x; x - b.real with -b.imag
const __cSum = (a, b, c, d) => new PyComplex(__xAdd(a, c), __xAdd(b, d));
const __crSum = (a, b, x) => new PyComplex(__xAdd(a, x), b);
const __rcSum = (x, c, d) => new PyComplex(__xAdd(x, c), d);
const __cDiff = (a, b, c, d) => new PyComplex(__xSub(a, c), __xSub(b, d));
const __crDiff = (a, b, x) => new PyComplex(__xSub(a, x), b);
const __rcDiff = (x, c, d) => new PyComplex(__xSub(x, c), __xNeg(d));
// C's copysign(v, x): |v| with the SIGN BIT of x, read from its bytes (a NaN's sign bit included, as C reads it)
const __cSignView = new DataView(new ArrayBuffer(8));
function __cSign0(v, x) {
    __cSignView.setFloat64(0, x);
    return (__cSignView.getUint8(0) & 0x80) !== 0 ? -Math.abs(v) : Math.abs(v);
}
const __isInf = (x) => x === Infinity || x === -Infinity;
// port: complexobject.c:_Py_c_prod (with C11 Annex G.5.1's recovery of infinities computed as nan+nanj). The
// reference build's operand order: ac = c * a, bd = d * b, ad = d * a, bc = c * b; re = ac - bd; im = bc + ad;
// the recovery: re = (c * a - d * b) * inf; im = (c * b + d * a) * inf
function __cProd(a, b, c, d) {
    let ac = a * c, bd = b * d, ad = a * d, bc = b * c;
    let re = ac - bd, im = ad + bc;
    if (re !== re || im !== im) {
        ac = __xMul(c, a); bd = __xMul(d, b); ad = __xMul(d, a); bc = __xMul(c, b);
        re = __xSub(ac, bd); im = __xAdd(bc, ad);
    }
    if (re !== re && im !== im) {
        let recalc = false;
        if (__isInf(a) || __isInf(b)) {
            a = __cSign0(__isInf(a) ? 1 : 0, a); b = __cSign0(__isInf(b) ? 1 : 0, b);
            if (c !== c) c = __cSign0(0, c);
            if (d !== d) d = __cSign0(0, d);
            recalc = true;
        }
        if (__isInf(c) || __isInf(d)) {
            c = __cSign0(__isInf(c) ? 1 : 0, c); d = __cSign0(__isInf(d) ? 1 : 0, d);
            if (a !== a) a = __cSign0(0, a);
            if (b !== b) b = __cSign0(0, b);
            recalc = true;
        }
        if (!recalc && (__isInf(ac) || __isInf(bd) || __isInf(ad) || __isInf(bc))) {
            if (a !== a) a = __cSign0(0, a);
            if (b !== b) b = __cSign0(0, b);
            if (c !== c) c = __cSign0(0, c);
            if (d !== d) d = __cSign0(0, d);
            recalc = true;
        }
        if (recalc) {
            // (no operand is a NaN any more; a NaN here is NEW: 0 * inf, inf - inf)
            re = __xMul(__xSub(__xMul(c, a), __xMul(d, b)), Infinity);
            im = __xMul(__xAdd(__xMul(c, b), __xMul(d, a)), Infinity);
        }
    }
    return new PyComplex(re, im);
}
// port: complexobject.c:_Py_cr_prod (`r.real *= b; r.imag *= b`) and _Py_rc_prod (_Py_cr_prod(b, a)), as complex_mul
// inlines them. The reference build's operand order: complex * real is a.real * x, a.imag * x; real * complex is
// x * b.real, b.imag * x
const __crProd = (a, b, x) => new PyComplex(__xMul(a, x), __xMul(b, x));
const __rcProd = (x, c, d) => new PyComplex(__xMul(x, c), __xMul(d, x));
// port: complexobject.c:_Py_c_quot, branch for branch (Smith's algorithm, C11 Annex G.5.2's recovery of infinities
// and zeros computed as nan+nanj, a zero divisor setting EDOM). The reference build's operand order per line:
//   |b.real| >= |b.imag|: ratio = bi / br; denom = ratio * bi + br;
//                          re = (ai * ratio + ar) / denom;  im = (ai - ar * ratio) / denom
//   |b.imag| >  |b.real|: ratio = br / bi; denom = ratio * br + bi;
//                          re = (ratio * ar + ai) / denom;  im = (ratio * ai - ar) / denom
//   either is a NaN:       re = im = Py_NAN
//   recovery 1:            re = (bi * y + br * x) * inf;   im = (br * y - bi * x) * inf
//   recovery 2:            re = (ar * x + ai * y) * 0.0;   im = (ai * x - ar * y) * 0.0
function __cQuot(ar, ai, br, bi) {
    const abr = br < 0 ? -br : br, abi = bi < 0 ? -bi : bi;
    let re, im;
    if (abr >= abi) {
        if (abr === 0) {
            __cEdom = true;
            re = im = 0;
        } else {
            const ratio = bi / br, denom = ratio * bi + br;
            re = (ai * ratio + ar) / denom;
            im = (ai - ar * ratio) / denom;
            if (re !== re || im !== im) {
                const xr = __xDiv(bi, br), xd = __xAdd(__xMul(xr, bi), br);
                re = __xDiv(__xAdd(__xMul(ai, xr), ar), xd);
                im = __xDiv(__xSub(ai, __xMul(ar, xr)), xd);
            }
        }
    } else if (abi >= abr) {
        const ratio = br / bi, denom = ratio * br + bi;
        re = (ratio * ar + ai) / denom;
        im = (ratio * ai - ar) / denom;
        if (re !== re || im !== im) {
            const xr = __xDiv(br, bi), xd = __xAdd(__xMul(xr, br), bi);
            re = __xDiv(__xAdd(__xMul(xr, ar), ai), xd);
            im = __xDiv(__xSub(__xMul(xr, ai), ar), xd);
        }
    } else {
        re = im = __cPyNaN;
    }
    if (re !== re && im !== im) {
        if ((__isInf(ar) || __isInf(ai)) && Number.isFinite(br) && Number.isFinite(bi)) {
            const x = __cSign0(__isInf(ar) ? 1 : 0, ar), y = __cSign0(__isInf(ai) ? 1 : 0, ai);
            // (b finite, x / y in {+-0, +-1}: the sums are finite; a zero sum times inf is a NEW NaN)
            re = __xMul(bi * y + br * x, Infinity);
            im = __xMul(br * y - bi * x, Infinity);
        } else if ((__isInf(abr) || __isInf(abi)) && Number.isFinite(ar) && Number.isFinite(ai)) {
            const x = __cSign0(__isInf(br) ? 1 : 0, br), y = __cSign0(__isInf(bi) ? 1 : 0, bi);
            // (a finite, x / y in {+-0, +-1}: the sums are not NaN, but one can overflow to an infinity, and that
            // times 0.0 is a NEW NaN)
            re = __xMul(ar * x + ai * y, 0);
            im = __xMul(ai * x - ar * y, 0);
        }
    }
    return new PyComplex(re, im);
}
// port: complexobject.c:_Py_cr_quot (`if (b)`: a NaN divisor is true; the reference build divides both parts by b,
// each part the first operand)
function __crQuot(a, b, x) {
    if (x !== 0) return new PyComplex(__xDiv(a, x), __xDiv(b, x));
    __cEdom = true;
    return new PyComplex(0, 0);
}
// port: complexobject.c:_Py_rc_quot, branch for branch. The reference build's operand order per line:
//   |b.real| >= |b.imag|: ratio = bi / br; denom = ratio * bi + br;  re = x / denom;  im = (-x * ratio) / denom
//   |b.imag| >  |b.real|: ratio = br / bi; denom = ratio * br + bi;  re = (ratio * x) / denom;  im = -x / denom
//   either is a NaN:       re = im = Py_NAN
//   recovery:              re = (cx * x) * 0.0;  im = (-x * cy) * 0.0
function __rcQuot(x, br, bi) {
    const abr = br < 0 ? -br : br, abi = bi < 0 ? -bi : bi;
    let re, im;
    if (abr >= abi) {
        if (abr === 0) {
            __cEdom = true;
            re = im = 0;
        } else {
            const ratio = bi / br, denom = ratio * bi + br;
            re = x / denom;
            im = (-x * ratio) / denom;
            if (re !== re || im !== im) {
                const xr = __xDiv(bi, br), xd = __xAdd(__xMul(xr, bi), br);
                re = __xDiv(x, xd);
                im = __xDiv(__xMul(__xNeg(x), xr), xd);
            }
        }
    } else if (abi >= abr) {
        const ratio = br / bi, denom = ratio * br + bi;
        re = (ratio * x) / denom;
        im = (-x) / denom;
        if (re !== re || im !== im) {
            const xr = __xDiv(br, bi), xd = __xAdd(__xMul(xr, br), bi);
            re = __xDiv(__xMul(xr, x), xd);
            im = __xDiv(__xNeg(x), xd);
        }
    } else {
        re = im = __cPyNaN;
    }
    if (re !== re && im !== im && Number.isFinite(x) && (__isInf(abr) || __isInf(abi))) {
        const cx = __cSign0(__isInf(br) ? 1 : 0, br), cy = __cSign0(__isInf(bi) ? 1 : 0, bi);
        re = (cx * x) * 0;
        im = (-x * cy) * 0;
    }
    return new PyComplex(re, im);
}
/** The C library's pow(x, y) for x >= 0 or a NaN, as _Py_c_pow calls it: C99 Annex F's specials (pow(x, 0) and
 *  pow(1, y) are 1, even for a NaN), the correctly rounded CORE-MATH pow when the program links it (every program
 *  with a `**` does) on the finite fast path, else the host's (complex `**` is a documented host-maths row); a NaN
 *  result is the first NaN argument's. */
function __mPow(x, y) {
    if (y === 0 || x === 1) return 1;
    const f = x > 0 && x !== Infinity && y - y === 0 ? __crmLinked("pow") : undefined;
    const r = f !== undefined ? f(x, y) : Math.pow(x, y);
    return r === r ? r : __cNaNOp(x, y);
}
// port: complexobject.c:_Py_c_pow, line for line in the reference build's operand order (first operand first):
//   vabs = hypot(a.real, a.imag);  len = pow(vabs, b.real);  at = atan2(a.imag, a.real);  phase = at * b.real;
//   b.imag != 0 (a NaN too):  len = len * exp((-at) * b.imag);  phase = phase + log(vabs) * b.imag;
//   r.real = cos(phase) * len;  r.imag = sin(phase) * len
function __cPow(ar, ai, br, bi) {
    // (_Py_c_pow's `b == 0` arm is unreachable from complex_pow: an integral exponent, 0 included, takes c_powi)
    if (ar === 0 && ai === 0) {
        if (bi !== 0 || br < 0) __cEdom = true;
        return new PyComplex(0, 0);
    }
    const vabs = __mHypot(ar, ai);
    let mag = __mPow(vabs, br); // (CPython's `len`)
    const at = __mAtan2(ai, ar);
    let phase = __xMul(at, br);
    if (bi !== 0) {
        const e = __xMul(__xNeg(at), bi), l = Math.log(vabs);
        mag = __xMul(mag, __mNaN1(Math.exp(e), e));
        phase = __xAdd(phase, __xMul(__mNaN1(l, vabs), bi));
    }
    // the C library's cos / sin of an infinite argument is a domain error (errno = EDOM), which complex_pow reports
    // as ZeroDivisionError("zero to a negative or complex power"), exactly as CPython does
    if (phase === Infinity || phase === -Infinity) __cEdom = true;
    return new PyComplex(__xMul(__mNaN1(Math.cos(phase), phase), mag), __xMul(__mNaN1(Math.sin(phase), phase), mag));
}
// port: complexobject.c:_Py_c_abs, the ONE magnitude of `abs`, `cmath.polar` and `cmath.isclose`. An infinite part
// answers +inf even beside a NaN; else a NaN part answers Py_NAN; else the C library's hypot (`__cHypot`). C's
// errno = ERANGE (the hypot of two finite parts overflowed) is `__cAbsOver` of the answer.
function __cAbs(re, im) {
    if (re - re !== 0 || im - im !== 0) {
        if (__isInf(re) || __isInf(im)) return Infinity;
        return __cPyNaN;
    }
    return __cHypot(re, im);
}
const __cAbsOver = (r, re, im) => r === Infinity && re - re === 0 && im - im === 0;
/** _Py_c_quot for a caller that reads C's errno itself: null when the divisor is zero (errno = EDOM). */
function __cQuotOrNull(ar, ai, br, bi) {
    __cEdom = false;
    const r = __cQuot(ar, ai, br, bi);
    return __cEdom ? null : r;
}
// (the kernels and NaN operations `stdlib/cmath.js` is built from: the ONE place a complex NaN is made)
export { __xNeg, __xDiv, __cPyNaN, __cSign0, __mAtan2, __cAbs, __cAbsOver, __cQuotOrNull, __cHypot };
// port: complexobject.c:c_powu / c_powi
function __cPowu(ar, ai, n) {
    let r = new PyComplex(1, 0), p = new PyComplex(ar, ai);
    let mask = 1;
    while (mask > 0 && n >= mask) {
        if (n & mask) r = __cProd(r.real, r.imag, p.real, p.imag);
        mask *= 2;
        p = __cProd(p.real, p.imag, p.real, p.imag);
    }
    return r;
}
function __cPowi(ar, ai, n) {
    if (n > 0) return __cPowu(ar, ai, n);
    const d = __cPowu(ar, ai, -n);
    return __cQuot(1, 0, d.real, d.imag);
}
/** port: complexobject.c:complex_pow (TO_COMPLEX of both operands; a modulus is ValueError("complex modulo"); EDOM
 *  is ZeroDivisionError; an infinite result is OverflowError (`_Py_ADJUST_ERANGE2`)); a small integral exponent is
 *  c_powi, any other _Py_c_pow. */
function __pyCplxPow(v, w, z) {
    const toC = (x) => {
        if (__pyCplxIs(x)) return x;
        const r = __pyCplxRealOf(x);
        return r === undefined ? undefined : new PyComplex(r, 0);
    };
    const a = toC(v), b = toC(w);
    if (a === undefined || b === undefined) return __pyNotImplemented;
    if (z !== undefined && z !== null) throw new ValueError("complex modulo");
    const ar = Number(a.real), ai = Number(a.imag), br = Number(b.real), bi = Number(b.imag);
    __cEdom = false;
    let p;
    if (bi === 0 && br === Math.floor(br) && Math.abs(br) <= 100) p = __cPowi(ar, ai, br);
    else p = __cPow(ar, ai, br, bi);
    if (__cEdom) throw new ZeroDivisionError("zero to a negative or complex power");
    if (__isInf(p.real) || __isInf(p.imag)) throw new OverflowError("complex exponentiation");
    return p;
}
// The port side of each PyComplex dunder, out of line (the dunder holds only its test and the finite path, so it
// stays small enough for the engine to inline at its call sites): COMPLEX_BINOP's kernel for the operand pair, a
// complex receiver with a complex (`instanceof`: this copy's complex or a subclass instance) or a JS-number operand
// calling the kernel directly, every other operand (an int, a bool, a box, a subclass of int / float, the other
// copy's complex, a non-number) through __pyCplxBinop.
function __cAddPort(self, o) {
    if (self instanceof PyComplex) {
        if (o instanceof PyComplex) return __cSum(Number(self.real), Number(self.imag), Number(o.real), Number(o.imag));
        if (typeof o === "number") return __crSum(Number(self.real), Number(self.imag), o);
    }
    return __pyCplxBinop(self, o, __cSum, __crSum, __rcSum);
}
function __cRaddPort(self, o) {
    if (self instanceof PyComplex) {
        if (o instanceof PyComplex) return __cSum(Number(o.real), Number(o.imag), Number(self.real), Number(self.imag));
        if (typeof o === "number") return __rcSum(o, Number(self.real), Number(self.imag));
    }
    return __pyCplxBinop(o, self, __cSum, __crSum, __rcSum);
}
function __cSubPort(self, o) {
    if (self instanceof PyComplex) {
        if (o instanceof PyComplex) return __cDiff(Number(self.real), Number(self.imag), Number(o.real), Number(o.imag));
        if (typeof o === "number") return __crDiff(Number(self.real), Number(self.imag), o);
    }
    return __pyCplxBinop(self, o, __cDiff, __crDiff, __rcDiff);
}
function __cRsubPort(self, o) {
    if (self instanceof PyComplex) {
        if (o instanceof PyComplex) return __cDiff(Number(o.real), Number(o.imag), Number(self.real), Number(self.imag));
        if (typeof o === "number") return __rcDiff(o, Number(self.real), Number(self.imag));
    }
    return __pyCplxBinop(o, self, __cDiff, __crDiff, __rcDiff);
}
function __cMulPort(self, o) {
    if (self instanceof PyComplex) {
        if (o instanceof PyComplex) return __cProd(Number(self.real), Number(self.imag), Number(o.real), Number(o.imag));
        if (typeof o === "number") return __crProd(Number(self.real), Number(self.imag), o);
    }
    return __pyCplxBinop(self, o, __cProd, __crProd, __rcProd);
}
function __cRmulPort(self, o) {
    if (self instanceof PyComplex) {
        if (o instanceof PyComplex) return __cProd(Number(o.real), Number(o.imag), Number(self.real), Number(self.imag));
        if (typeof o === "number") return __rcProd(o, Number(self.real), Number(self.imag));
    }
    return __pyCplxBinop(o, self, __cProd, __crProd, __rcProd);
}
function __cDivPort(self, o) {
    if (self instanceof PyComplex && (o instanceof PyComplex || typeof o === "number")) {
        __cEdom = false;
        const r = typeof o === "number" ? __crQuot(Number(self.real), Number(self.imag), o)
            : __cQuot(Number(self.real), Number(self.imag), Number(o.real), Number(o.imag));
        if (__cEdom) throw new ZeroDivisionError("division by zero");
        return r;
    }
    return __pyCplxBinop(self, o, __cQuot, __crQuot, __rcQuot);
}
function __cRdivPort(self, o) {
    if (self instanceof PyComplex && (o instanceof PyComplex || typeof o === "number")) {
        __cEdom = false;
        const r = typeof o === "number" ? __rcQuot(o, Number(self.real), Number(self.imag))
            : __cQuot(Number(o.real), Number(o.imag), Number(self.real), Number(self.imag));
        if (__cEdom) throw new ZeroDivisionError("division by zero");
        return r;
    }
    return __pyCplxBinop(o, self, __cQuot, __crQuot, __rcQuot);
}
function __cAbsPort(self) {
    const re = Number(self.real), im = Number(self.imag), r = __cAbs(re, im);
    if (__cAbsOver(r, re, im)) throw new OverflowError("absolute value too large");
    return __pyF(r);
}
// A real operand's value when it has one of the two shapes a float or a small int has in a compiled program: a JS
// number, or the box of an integer-valued float; else undefined (an int past 2**53, a bool, a subclass instance, the
// other copy's values: the port converts those).
const __cReal = (o) => (typeof o === "number" ? o : o != null && o.__pyfloat__ === true ? __pyFnCall(__pyExcHost(o.valueOf), o) : undefined);
// #530 r3: a binary dunder of PyComplex answers NotImplemented (never undefined) for an operand it
// cannot coerce -- the binary protocol then tries the other side and the sequence / TypeError arms
// (`[1] * 1j` was a silent None: the undefined answer was taken as the result).
export class PyComplex {
    #pymade = __PY_STAMP_operators.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)
    // #661 r3: PyComplex_CheckExact as a private brand: true only for an instance this class itself constructed (a
    // subclass instance is constructed with another new.target). `#pyExact in o` runs no Proxy trap and reads no
    // property, so a classifier asking `__pyIsExact` runs no program or host code.
    // #661 r4: the components as CONSTRUCTED, in private fields (CPython's `cval`, immutable): a reader that must run
    // no code (`pySum`) takes them from here, never from the `real` / `imag` properties (configurable: a host can turn
    // them into getters). Read only after `__pyIsExact` (or `#pyExact in o`) holds.
    #pyExact; #re; #im;
    static __pyIsExact(o) { return typeof o === "object" && o !== null && #pyExact in o && o.#pyExact === true; }
    static __pyRe(o) { return o.#re; }
    static __pyIm(o) { return o.#im; }
    constructor(re, im) {
        this.#pyExact = new.target === PyComplex;
        // Option B: a boxed (integer-valued) float component unboxes ONCE
        // here — the constructor is the single entry for complex(), the
        // dunders and cross-copy coercion, so internals
        // (repr's `re === 0` check, the arithmetic) always see natives.
        const r = re != null && re.__pyfloat__ === true ? __pyFnCall(__pyExcHost(re.valueOf), re) : re;
        const i = im != null && im.__pyfloat__ === true ? __pyFnCall(__pyExcHost(im.valueOf), im) : im;
        this.real = r;
        this.imag = i;
        this.#re = r;
        this.#im = i;
    }
    // Brand for the attribute-read path: complex .real/.imag are FLOATS in
    // CPython (pyBoundMethod re-tags them via __pyF on the way out).
    get __pycomplex__() { return true; }
    // `+ - *`, inline for the two hot operand shapes; every other call takes the port of complexobject.c out of line
    // (the `__c*Port` functions above), computed from the operands.
    //   two complexes: the expression IS the first line of _Py_c_sum / _Py_c_diff / _Py_c_prod, so a finite result
    //   is CPython's value (a NaN or an infinite part takes the port: its NaN bits and Annex G recovery);
    //   a complex and a real (`__cReal`): CPython's mixed-mode kernel itself (_Py_cr_sum copies the imaginary part,
    //   _Py_rc_diff negates it, _Py_cr_prod scales both parts: the signs of zero are the kernel's, never those of a
    //   real operand coerced to `x + 0j`); a NaN result takes the port (its NaN bits).
    // port: complexobject.c:COMPLEX_BINOP (complex_add / sub / mul / div)
    __add__(o) {
        if (o instanceof PyComplex) {
            const re = this.real + o.real, im = this.imag + o.imag;
            if (re - re === 0 && im - im === 0) return new PyComplex(re, im);
        } else {
            const x = __cReal(o);
            if (x !== undefined) {
                const re = this.real + x;
                if (re === re) return new PyComplex(re, this.imag);
            }
        }
        return __cAddPort(this, o);
    }
    __radd__(o) {
        const x = __cReal(o);
        if (x !== undefined) {
            const re = x + this.real;
            if (re === re) return new PyComplex(re, this.imag);
        }
        return __cRaddPort(this, o);
    }
    __sub__(o) {
        if (o instanceof PyComplex) {
            const re = this.real - o.real, im = this.imag - o.imag;
            if (re - re === 0 && im - im === 0) return new PyComplex(re, im);
        } else {
            const x = __cReal(o);
            if (x !== undefined) {
                const re = this.real - x;
                if (re === re) return new PyComplex(re, this.imag);
            }
        }
        return __cSubPort(this, o);
    }
    __rsub__(o) {
        const x = __cReal(o);
        if (x !== undefined) {
            const re = x - this.real, b = this.imag;
            if (re === re && b === b) return new PyComplex(re, -b);
        }
        return __cRsubPort(this, o);
    }
    __mul__(o) {
        if (o instanceof PyComplex) {
            const re = this.real * o.real - this.imag * o.imag, im = this.real * o.imag + this.imag * o.real;
            if (re - re === 0 && im - im === 0) return new PyComplex(re, im);
        } else {
            const x = __cReal(o);
            if (x !== undefined) {
                const re = this.real * x, im = this.imag * x;
                if (re === re && im === im) return new PyComplex(re, im);
            }
        }
        return __cMulPort(this, o);
    }
    __rmul__(o) {
        const x = __cReal(o);
        if (x !== undefined) {
            const re = x * this.real, im = this.imag * x;
            if (re === re && im === im) return new PyComplex(re, im);
        }
        return __cRmulPort(this, o);
    }
    // port: complexobject.c:complex_neg (each part's sign bit flipped, a NaN's too)
    __neg__() {
        const a = this.real, b = this.imag;
        if (a - a + (b - b) === 0) return new PyComplex(-a, -b);
        return new PyComplex(__xNeg(Number(a)), __xNeg(Number(b)));
    }
    __pos__() { return new PyComplex(this.real, this.imag); }
    // port: complexobject.c:complex_abs (a FLOAT: abs(3.0+4.0j) is 5.0, not int 5; an overflow of finite parts is
    // OverflowError)
    __abs__() {
        const r = __cAbs(this.real, this.imag);
        if (r - r === 0) return __pyF(r);
        return __cAbsPort(this);
    }
    // port: complexobject.c:complex_bool (a complex with a nonzero finite part is true, as an object always was)
    __bool__() {
        const a = this.real, b = this.imag;
        if (a - a + (b - b) === 0 && (a !== 0 || b !== 0)) return true;
        return Number(a) !== 0 || Number(b) !== 0;
    }
    // port: complexobject.c:complex_richcompare (EQ / NE; an ordering operator has no slot: NotImplemented). Its
    // own `__ne__` (a subclass overriding `__eq__` only keeps complex's `!=`, which never calls that override).
    __eq__(o) { return __pyCplxRich(this, o, true); }
    __ne__(o) { return __pyCplxRich(this, o, false); }
    // port: complexobject.c:complex_conjugate_impl (`c.imag = -c.imag`)
    conjugate() {
        const a = this.real, b = this.imag;
        if (a - a + (b - b) === 0) return new PyComplex(a, -b);
        return new PyComplex(a, __xNeg(Number(b)));
    }
    // port: complexobject.c:complex_div -> _Py_c_quot / _Py_cr_quot / _Py_rc_quot (Smith's scaling, EDOM for a zero
    // divisor). A real operand in one of the two shapes a compiled program gives it (`__cReal`) takes the mixed-mode
    // kernel directly.
    __truediv__(o) {
        if (!(o instanceof PyComplex)) {
            const x = __cReal(o);
            if (x !== undefined) o = x;
        }
        return __cDivPort(this, o);
    }
    __rtruediv__(o) {
        const x = __cReal(o);
        return __cRdivPort(this, x !== undefined ? x : o);
    }
    // port: complexobject.c:complex_pow (`__pyCplxPow`)
    __pow__(o, z) { return __pyCplxPow(this, o, z); }
    __rpow__(o, z) { return __pyCplxPow(o, this, z); }
    __repr__() { return __complexRepr(this.real, this.imag); }
    __format__(spec) {
        // complex___format__ is METH_O (Objects/clinic/complexobject.c.h)
        if (arguments.length !== 1) throw new TypeError_(`complex.__format__() takes exactly one argument (${arguments.length} given)`);
        return __pyComplexFormat(this, spec);
    }
    // CPython: complex has no __str__ of its own (object.__str__ -> type(x).__repr__), so a
    // subclass's __repr__ override is str()'s too (609c)
    __str__() { return this.__pysub__ !== undefined ? __pyFnCall(__pyExcHost(this.__repr__), this) : __complexRepr(this.real, this.imag); }
}
// a bound `z.__format__` reads its function's qualified name (classobject.c method_getattro): the method
// descriptor's, `complex.__format__`
Object.defineProperty(PyComplex.prototype.__format__, "__qualname__", { value: "complex.__format__", configurable: true });
// a zero-length spec is str(self) (formatter_unicode.c; runtime.js __pyFormatField)
PyComplex.prototype.__format__[Symbol.for("pyths.formatEmptyStr")] = true;
export function pyComplex(re, im) { return new PyComplex(re, im); }

// ============================================================
// Bytes (autotester byte_arrays)
// ============================================================
// `bytes`/`bytearray` are Uint8Array subclasses: iteration yields ints,
// indexing yields ints, and the arithmetic helpers (pyAdd/pyMul) implement
// + (concat) and * (repeat). bytearray shares the representation; its
// mutability is element-level (Uint8Array writes), matching the common
// usage. repr is CPython's b'...' form.
function __bytesRepeat(src, n) {
    const count = n < 0 ? 0 : n;
    // Item 5 (0.2.2 hold): bytearray * n -> bytearray (CPython result type
    // follows the bytes-like operand; `ba *= n` must stay a bytearray).
    // Duck-typed via the mutator surface (extraction-safe — a bytes-only
    // program never references the bytearray class). #595 r2: sized once and
    // filled by doubling (the per-copy `extend` loop was O(count) calls).
    if (typeof src.copy === "function" && typeof src.clear === "function"
        && typeof src.extend === "function") {
        const out = __pyFnCall(__pyExcHost(src.copy), src);
        __pyFnCall(__pyExcHost(out.__resize), out, src.length * count); // (`copy()` is an EXACT bytearray: its own __resize)
        return __bytesFill(out, src, count);
    }
    return __bytesFill(new PyBytes(src.length * count), src, count);
}

// ------------------------------------------------------------------
// Bytes query engine — the ONE implementation of the bytes/bytearray
// method surface (#458 root fix). The methods live on the PyBytes
// PROTOTYPE (bytearray inherits), so BOTH dispatch surfaces reach the
// SAME code by construction:
//   * direct calls: the method-table Multi/Str runtime helpers
//     (pyCount/pyFind/pyIndex/pyStrStartswith/…) all follow the uniform
//     "the receiver's own method wins" rule and land here;
//   * value-position extraction (`m = b.count; m(x)`): pyBoundMethod's
//     prototype-function branch binds the SAME method.
// A future bytes method added here is picked up by both surfaces with no
// dispatch wiring. Semantics + messages are CPython 3.12-exact.
// ------------------------------------------------------------------

/** sub/needle argument of count/find/index/…: a bytes-like object or an
 *  int in range(0, 256) (bool ⊂ int). CPython-exact errors: a non-integer
 *  non-bytes TYPE is the "argument should be integer or bytes-like
 *  object" TypeError; an out-of-range int a ValueError (__byteVal). */
function __bytesNeedle(v) {
    if (v instanceof Uint8Array) return v;
    if (typeof v === "boolean" || typeof v === "bigint"
        || (typeof v === "number" && Number.isInteger(v))) {
        return Uint8Array.of(__byteVal(v));
    }
    throw new TypeError_(
        `argument should be integer or bytes-like object, not '${__pyTypeName(v)}'`);
}

/** CPython slice-rule clamp of optional start/end over a length-n bytes
 *  value (negative indices count from the end; missing → full range). */
function __bytesStartEnd(n, start, end) {
    start = __bytesIdx(start);
    end = __bytesIdx(end);
    let st = start === undefined || start === null ? 0 : Number(start);
    let en = end === undefined || end === null ? n : Number(end);
    if (st < 0) st = Math.max(0, n + st);
    if (en < 0) en = Math.max(0, n + en);
    if (en > n) en = n;
    return [st, en];
}
// bool ⊂ int for start/end indices (b.count(x, True) is start=1).
function __bytesIdx(v) { return typeof v === "boolean" ? (v ? 1 : 0) : v; }

function __bytesMatchAt(h, needle, i) {
    for (let k = 0; k < needle.length; k++) {
        if (h[i + k] !== needle[k]) return false;
    }
    return true;
}

/** Shared find/rfind core: first (or last) match offset within the
 *  clamped [start, end) window, -1 when absent. Empty needle matches at
 *  the window edge like CPython (b"abc".find(b"", 3) is 3; start past
 *  the end, or an inverted window, is -1). */
function __bytesFind(h, sub, start, end, last) {
    const needle = __bytesNeedle(sub);
    const n = h.length;
    let [st, en] = __bytesStartEnd(n, start, end);
    if (st > n) return -1;
    if (needle.length === 0) {
        if (st > en) return -1;
        return last ? en : st;
    }
    const limit = en - needle.length;
    if (last) {
        for (let i = limit; i >= st; i--) {
            if (__bytesMatchAt(h, needle, i)) return i;
        }
    } else {
        for (let i = st; i <= limit; i++) {
            if (__bytesMatchAt(h, needle, i)) return i;
        }
    }
    return -1;
}

/** startswith/endswith core — prefix must be bytes-like or a tuple of
 *  bytes-like (CPython-exact messages), never an int. */
function __bytesStartsEnds(h, fix, start, end, atEnd, meth) {
    const cands = Array.isArray(fix) ? fix : [fix];
    if (!Array.isArray(fix) && !(fix instanceof Uint8Array)) {
        throw new TypeError_(
            `${meth} first arg must be bytes or a tuple of bytes, not ${__pyTypeName(fix)}`);
    }
    const n = h.length;
    const [st, en] = __bytesStartEnd(n, start, end);
    if (st > n) return false;
    for (const p of cands) {
        if (!(p instanceof Uint8Array)) {
            throw new TypeError_(
                `a bytes-like object is required, not '${__pyTypeName(p)}'`);
        }
        const m = p.length;
        const at = atEnd ? en - m : st;
        if (at < st || at + m > en) continue;
        if (__bytesMatchAt(h, p, at)) return true;
    }
    return false;
}

// ------------------------------------------------------------------
// 609a: the REST of the bytes / bytearray method surface (CPython 3.14
// Objects/bytes_methods.c + Objects/stringlib/*), on the same PyBytes
// prototype as the query engine above. Shared cores below; the methods live
// in the class body so they travel with PyBytes into every #170 slice.
// Rules (CPython-exact): character classes are ASCII-only (Py_ISSPACE is
// " \t\n\v\f\r"); a bytes-like argument is a bytes / bytearray (memoryview is
// not a PythScribe value); a result keeps the RECEIVER's kind (bytearray
// methods return bytearray); an exact-bytes receiver returns ITSELF where
// CPython does (return_self: a no-op strip/pad/zfill/replace/translate/
// removeprefix/removesuffix, a partition/split miss, a single-item join).
// ------------------------------------------------------------------
function __bSpace(c) { return c === 0x20 || (c >= 0x09 && c <= 0x0d); }
function __bUpper(c) { return c >= 0x41 && c <= 0x5a; }
function __bLower(c) { return c >= 0x61 && c <= 0x7a; }
function __bDigit(c) { return c >= 0x30 && c <= 0x39; }
function __bAlpha(c) { return __bUpper(c) || __bLower(c); }

/** 609c: a bytes value's STORAGE as an iterable (a subclass's `__iter__` override never reaches
 *  a builtin bytes method). */
function __bStore(b) { return b.__pysub__ !== undefined ? Uint8Array.prototype.values.call(b) : b; }
/** Is `b` a bytearray (the authority's recognizer: the mutator surface)? */
function __bIsBA(b) { return typeof b.append === "function"; }

/** A fresh result of the RECEIVER's kind holding `src` (any byte array-like).
 *  An allocation the engine refuses is CPython's MemoryError. */
function __bOut(self, src) {
    try {
        if (__bIsBA(self)) {
            const out = __newByteArray(src.length);
            __pyFnCall(__pyExcHost(out.set), out, src);
            return out;
        }
        const out = new PyBytes(src.length);
        out.set(src);
        return out;
    } catch (e) {
        if (e instanceof RangeError) throw new MemoryError();
        throw e;
    }
}
/** CPython return_self: an exact bytes receiver is returned as-is; a
 *  bytearray yields a fresh copy. */
function __bSelf(self) { return __bIsBA(self) ? __bOut(self, self) : self; }
/** self[a:b] as a fresh value of the receiver's kind (a raw view, never a
 *  species-constructed PyByteArray). */
function __bSlice(self, a, b) {
    return __bOut(self, new Uint8Array(self.buffer, self.byteOffset + a, b - a));
}
/** A zero-filled byte buffer of length n (MemoryError when it cannot exist). */
function __bAlloc(n) {
    try { return new Uint8Array(n); } catch (e) {
        if (e instanceof RangeError) throw new MemoryError();
        throw e;
    }
}
/** A bytes-like argument (CPython's buffer converter). */
function __bArg(v) {
    if (v instanceof Uint8Array) return v;
    throw new TypeError_(`a bytes-like object is required, not '${__pyTypeName(v)}'`);
}
/** A Py_ssize_t argument (width / maxsplit / count): __index__ protocol, then
 *  the C ssize_t range. */
function __bSsize(v) {
    const x = __pyAsIndexInt(v);
    if (typeof x === "bigint") {
        if (x > 9223372036854775807n || x < -9223372036854775808n) {
            throw new OverflowError("Python int too large to convert to C ssize_t");
        }
        return Number(x);
    }
    return x;
}
/** A C int argument (tabsize / bytes_per_sep). */
function __bCint(v) {
    const x = __pyAsIndexInt(v);
    const n = typeof x === "bigint" ? Number(x) : x;
    if (n > 2147483647 || n < -2147483648) {
        throw new OverflowError("Python int too large to convert to C int");
    }
    return n;
}
/** center/ljust/rjust `fillchar`: a bytes / bytearray of length exactly 1. */
function __bFill(meth, f) {
    if (f === undefined) return 0x20;
    if (!(f instanceof Uint8Array)) {
        throw new TypeError_(`${meth}() argument 2 must be a byte string of length 1, not ${f === null ? "None" : __pyTypeName(f)}`);
    }
    if (f.length !== 1) {
        throw new TypeError_(`${meth}(): argument 2 must be a byte string of length 1, not a ${__pyBytesKind(f)} object of length ${f.length}`);
    }
    return f[0];
}
/** A marked keyword carrier reached a bytes method WITHOUT the table binder
 *  (a direct member call `b.hex(sep=":")` or an extracted bound method):
 *  bind by the method's `__PY_SIGS` row — the same one binder. Returns the
 *  bound arguments WITHOUT self. */
function __bKw(self, name, args) {
    return (($r) => __pyFnCall(__pyExcHost($r.slice), $r, 1))(__pyArgBind(`${__pyBytesKind(self) ?? "bytes"}.${name}`, [self, ...args]));
}
function __bHasKw(args) { return args.length > 0 && __pyIsKw(args[args.length - 1]); }

/** stringlib pad: `left` fill bytes, the receiver, `right` fill bytes. */
function __bPad(self, width, fill, mode) {
    const n = self.length;
    if (width <= n) return __bSelf(self);
    const marg = width - n;
    const left = mode === "l" ? 0 : mode === "r" ? marg : Math.floor(marg / 2) + (marg & width & 1);
    const out = __bAlloc(width);
    __pyFnCall(__pyExcHost(out.fill), out, fill);
    __pyFnCall(__pyExcHost(out.set), out, self, left);
    return __bOut(self, out);
}

/** strip / lstrip / rstrip core (`chars` None ⇒ ASCII whitespace). */
function __bStrip(self, chars, left, right) {
    let test = __bSpace;
    if (chars !== undefined && chars !== null) {
        const set = new Uint8Array(256);
        for (const c of __bArg(chars)) set[c] = 1;
        test = (c) => set[c] === 1;
    }
    const n = self.length;
    let i = 0, j = n;
    if (left) while (i < j && test(self[i])) i++;
    if (right) while (j > i && test(self[j - 1])) j--;
    if (i === 0 && j === n) return __bSelf(self);
    return __bSlice(self, i, j);
}

/** First / last index of `needle` in h[lo:hi), -1 when absent. */
function __bSearch(h, needle, lo, hi, last) {
    const m = needle.length;
    if (last) {
        for (let i = hi - m; i >= lo; i--) if (__bytesMatchAt(h, needle, i)) return i;
    } else {
        for (let i = lo; i + m <= hi; i++) if (__bytesMatchAt(h, needle, i)) return i;
    }
    return -1;
}

/** split / rsplit core — stringlib split_whitespace / split /
 *  rsplit_whitespace / rsplit, including the exact-bytes "no split ⇒ [self]"
 *  shortcut. maxsplit < 0 is unlimited. */
function __bSplit(self, sep, maxsplit, fromRight) {
    let max = maxsplit === undefined ? -1 : __bSsize(maxsplit);
    if (max < 0) max = Infinity;
    const n = self.length;
    const out = []; // the result list (`stringlib split` -> `PyList_New`)
    __PY_STAMP_operators.fresh(out);
    const exact = !__bIsBA(self);
    if (sep === undefined || sep === null) {
        if (!fromRight) {
            let i = 0;
            while (max-- > 0) {
                while (i < n && __bSpace(self[i])) i++;
                if (i === n) break;
                const j = i;
                i++;
                while (i < n && !__bSpace(self[i])) i++;
                if (j === 0 && i === n && exact) { out.push(self); i = n; break; }
                out.push(__bSlice(self, j, i));
            }
            if (i < n) {
                while (i < n && __bSpace(self[i])) i++;
                if (i !== n) out.push(__bSlice(self, i, n));
            }
            return out;
        }
        let i = n - 1;
        while (max-- > 0) {
            while (i >= 0 && __bSpace(self[i])) i--;
            if (i < 0) break;
            const j = i;
            i--;
            while (i >= 0 && !__bSpace(self[i])) i--;
            if (j === n - 1 && i < 0 && exact) { out.push(self); i = -1; break; }
            out.push(__bSlice(self, i + 1, j + 1));
        }
        if (i >= 0) {
            while (i >= 0 && __bSpace(self[i])) i--;
            if (i >= 0) out.push(__bSlice(self, 0, i + 1));
        }
        return out.reverse();
    }
    const s = __bArg(sep);
    if (s.length === 0) throw new ValueError("empty separator");
    const m = s.length;
    if (!fromRight) {
        let i = 0;
        while (max-- > 0) {
            const pos = __bSearch(self, s, i, n, false);
            if (pos < 0) break;
            out.push(__bSlice(self, i, pos));
            i = pos + m;
        }
        if (out.length === 0 && exact) return __PY_STAMP_operators.fresh([self]);
        out.push(__bSlice(self, i, n));
        return out;
    }
    let j = n;
    while (max-- > 0) {
        const pos = __bSearch(self, s, 0, j, true);
        if (pos < 0) break;
        out.push(__bSlice(self, pos + m, j));
        j = pos;
    }
    if (out.length === 0 && exact) return __PY_STAMP_operators.fresh([self]);
    out.push(__bSlice(self, 0, j));
    return out.reverse();
}

/** partition / rpartition core. A bytes receiver returns the SEP OBJECT
 *  itself as the middle item (stringlib partition), a bytearray a fresh
 *  bytearray copy; a miss returns (self, b'', b'') / (b'', b'', self). */
function __bPartition(self, sep, last) {
    const s = __bArg(sep);
    if (s.length === 0) throw new ValueError("empty separator");
    const n = self.length;
    const pos = __bSearch(self, s, 0, n, last);
    const ba = __bIsBA(self);
    const T = pyTuple;
    if (pos < 0) {
        const empty = () => __bOut(self, []);
        return last ? T(empty(), empty(), __bSelf(self)) : T(__bSelf(self), empty(), empty());
    }
    return T(__bSlice(self, 0, pos), ba ? __bOut(self, s) : sep, __bSlice(self, pos + s.length, n));
}

/** bytes.maketrans(frm, to) — a 256-byte translation table (always bytes). */
// 609a r1 B3: THE arity authority of the bytes / bytearray STATIC methods
// (`maketrans` / `fromhex` are not __PY_SIGS rows): CPython's exact texts.
export function __pyBytesStaticArgs(kind, name, args) {
    const n = args.length;
    if (n > 0 && __pyIsKw(args[n - 1])) throw new TypeError_(`${kind}.${name}() takes no keyword arguments`);
    if (name === "maketrans") {
        if (n !== 2) throw new TypeError_(`maketrans expected 2 arguments, got ${n}`);
    } else if (n !== 1) {
        throw new TypeError_(`${kind}.${name}() takes exactly one argument (${n} given)`);
    }
}
/** bytes.maketrans(frm, to) — a 256-byte translation table (always bytes);
 *  `kind` names the type the static method was reached through. */
export function __pyBytesMaketrans(kind, args) {
    __pyBytesStaticArgs(kind, "maketrans", args);
    const f = __bArg(args[0]), t = __bArg(args[1]);
    if (f.length !== t.length) throw new ValueError("maketrans arguments must have same length");
    const out = new PyBytes(256);
    for (let i = 0; i < 256; i++) out[i] = i;
    for (let k = 0; k < f.length; k++) out[f[k]] = t[k];
    return out;
}

/** bytes.fromhex(string) / bytearray.fromhex(string) — `_PyBytes_FromHex`:
 *  ASCII whitespace between byte pairs is skipped; a str position counts
 *  code points, a bytes-like position counts bytes. */
export function __pyBytesFromhex(string, asBytearray) {
    let units;
    if (typeof string === "string") {
        units = Array.from(string, (ch) => __pyFnCall(__pyExcHost(ch.codePointAt), ch, 0));
        // CPython: a non-ASCII str is rejected at its FIRST non-ASCII
        // character (before any hex parsing) — 609a r1 S5.
        const bad = __pyFnCall(__pyExcHost(units.findIndex), units, (c) => c > 0x7f);
        if (bad >= 0) throw new ValueError(`non-hexadecimal number found in fromhex() arg at position ${bad}`);
    }
    else if (string instanceof Uint8Array) units = string;
    else throw new TypeError_(`fromhex() argument must be str or bytes-like, not ${string === null || string === undefined ? "None" : __pyTypeName(string)}`);
    const hexv = (c) => (c >= 0x30 && c <= 0x39) ? c - 0x30
        : (c >= 0x61 && c <= 0x66) ? c - 0x57 : (c >= 0x41 && c <= 0x46) ? c - 0x37 : 16;
    const n = units.length;
    const out = [];
    let i = 0;
    while (i < n) {
        if (__bSpace(units[i])) {
            do { i++; } while (i < n && __bSpace(units[i]));
            if (i >= n) break;
        }
        const top = hexv(units[i]);
        if (top >= 16) throw new ValueError(`non-hexadecimal number found in fromhex() arg at position ${i}`);
        i++;
        const bot = i < n ? hexv(units[i]) : 16;
        if (bot >= 16) {
            if (i >= n) throw new ValueError("fromhex() arg must contain an even number of hexadecimal digits");
            throw new ValueError(`non-hexadecimal number found in fromhex() arg at position ${i}`);
        }
        i++;
        out.push((top << 4) + bot);
    }
    if (asBytearray) {
        const ba = __newByteArray(out.length);
        __pyFnCall(__pyExcHost(ba.set), ba, out);
        return ba;
    }
    return PyBytes.from(out);
}

export class PyBytes extends Uint8Array {
    #pymade = __PY_STAMP_operators.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)
    __repr__() {
        // CPython "smart quotes": double quotes when the value holds a ' and no
        // ". bytes_repr then escapes only the chosen quote; bytearray_repr
        // escapes a ' whichever quote it chose (`bytearray(b"\'")`).
        const dq = this.includes(0x27) && !this.includes(0x22);
        const sq = !dq || __bIsBA(this);
        let body = "";
        for (let __i = 0; __i < this.length; __i++) { // 609c: storage, never an __iter__ override
            const b = this[__i];
            if (b === 0x5c) body += "\\\\";
            else if (b === 0x27 && sq) body += "\\'";
            else if (b === 0x09) body += "\\t";
            else if (b === 0x0a) body += "\\n";
            else if (b === 0x0d) body += "\\r";
            else if (b >= 0x20 && b <= 0x7e) body += String.fromCharCode(b);
            else body += "\\x" + (($r) => __pyFnCall(__pyExcHost($r.padStart), $r, 2, "0"))(__pyFnCall(__pyExcHost(b.toString), b, 16));
        }
        return dq ? `b"${body}"` : `b'${body}'`;
    }
    __str__() { return PyBytes.prototype.__repr__.call(this); }

    /** bytes.count(sub[, start[, end]]) — non-overlapping occurrences of a
     *  bytes-like or single-int needle; empty needle counts the gaps
     *  (CPython: b"abc".count(b"") is 4). */
    count(sub, start, end) {
        const needle = __bytesNeedle(sub);
        const n = this.length;
        const [st, en] = __bytesStartEnd(n, start, end);
        if (st > n) return 0;
        if (needle.length === 0) return st > en ? 0 : en - st + 1;
        let c = 0;
        const limit = en - needle.length;
        let i = st;
        while (i <= limit) {
            if (__bytesMatchAt(this, needle, i)) { c++; i += needle.length; }
            else i++;
        }
        return c;
    }

    /** bytes.find/rfind(sub[, start[, end]]) — offset or -1. */
    find(sub, start, end) { return __bytesFind(this, sub, start, end, false); }
    rfind(sub, start, end) { return __bytesFind(this, sub, start, end, true); }

    /** bytes.index/rindex — like find/rfind but ValueError when absent
     *  (CPython's bytes wording: "subsection not found"). */
    index(sub, start, end) {
        const i = __bytesFind(this, sub, start, end, false);
        if (i < 0) throw new ValueError("subsection not found");
        return i;
    }
    rindex(sub, start, end) {
        const i = __bytesFind(this, sub, start, end, true);
        if (i < 0) throw new ValueError("subsection not found");
        return i;
    }

    /** bytes.startswith/endswith(prefix[, start[, end]]) — bytes-like or
     *  tuple of bytes-like. */
    startswith(prefix, start, end) {
        return __bytesStartsEnds(this, prefix, start, end, false, "startswith");
    }
    endswith(suffix, start, end) {
        return __bytesStartsEnds(this, suffix, start, end, true, "endswith");
    }

    // ---- 609a: classification (ASCII-only, CPython _Py_bytes_is*) ----
    isalnum() { if (this.length === 0) return false; for (const c of __bStore(this)) if (!__bAlpha(c) && !__bDigit(c)) return false; return true; }
    isalpha() { if (this.length === 0) return false; for (const c of __bStore(this)) if (!__bAlpha(c)) return false; return true; }
    isdigit() { if (this.length === 0) return false; for (const c of __bStore(this)) if (!__bDigit(c)) return false; return true; }
    isspace() { if (this.length === 0) return false; for (const c of __bStore(this)) if (!__bSpace(c)) return false; return true; }
    isascii() { for (const c of __bStore(this)) if (c >= 0x80) return false; return true; }
    islower() {
        let cased = false;
        for (const c of __bStore(this)) { if (__bUpper(c)) return false; if (__bLower(c)) cased = true; }
        return cased;
    }
    isupper() {
        let cased = false;
        for (const c of __bStore(this)) { if (__bLower(c)) return false; if (__bUpper(c)) cased = true; }
        return cased;
    }
    istitle() {
        let cased = false, prev = false;
        for (const c of __bStore(this)) {
            if (__bUpper(c)) { if (prev) return false; prev = true; cased = true; }
            else if (__bLower(c)) { if (!prev) return false; prev = true; cased = true; }
            else prev = false;
        }
        return cased;
    }

    // ---- 609a: case mapping (ASCII-only; always a fresh value) ----
    lower() { return __bOut(this, this.map((c) => (__bUpper(c) ? c + 32 : c))); }
    upper() { return __bOut(this, this.map((c) => (__bLower(c) ? c - 32 : c))); }
    swapcase() { return __bOut(this, this.map((c) => (__bUpper(c) ? c + 32 : __bLower(c) ? c - 32 : c))); }
    capitalize() {
        const out = __bAlloc(this.length);
        for (let i = 0; i < this.length; i++) {
            const c = this[i];
            out[i] = i === 0 ? (__bLower(c) ? c - 32 : c) : (__bUpper(c) ? c + 32 : c);
        }
        return __bOut(this, out);
    }
    title() {
        const out = __bAlloc(this.length);
        let prev = false;
        for (let i = 0; i < this.length; i++) {
            const c = this[i];
            if (__bLower(c)) { out[i] = prev ? c : c - 32; prev = true; }
            else if (__bUpper(c)) { out[i] = prev ? c + 32 : c; prev = true; }
            else { out[i] = c; prev = false; }
        }
        return __bOut(this, out);
    }

    // ---- 609a: padding ----
    center(width, fillchar) { const w = __bSsize(width); return __bPad(this, w, __bFill("center", fillchar), "c"); }
    ljust(width, fillchar) { const w = __bSsize(width); return __bPad(this, w, __bFill("ljust", fillchar), "l"); }
    rjust(width, fillchar) { const w = __bSsize(width); return __bPad(this, w, __bFill("rjust", fillchar), "r"); }
    zfill(width) {
        const w = __bSsize(width);
        const n = this.length;
        if (w <= n) return __bSelf(this);
        const fill = w - n;
        const out = __bAlloc(w);
        __pyFnCall(__pyExcHost(out.fill), out, 0x30, 0, fill);
        __pyFnCall(__pyExcHost(out.set), out, this, fill);
        if (n > 0 && (out[fill] === 0x2b || out[fill] === 0x2d)) { out[0] = out[fill]; out[fill] = 0x30; }
        return __bOut(this, out);
    }
    expandtabs(tabsize) {
        if (__bHasKw(arguments)) return __pyFnCall(__pyExcHost(this.expandtabs), this, ...__bKw(this, "expandtabs", arguments));
        const ts = tabsize === undefined ? 8 : __bCint(tabsize);
        const out = [];
        let col = 0;
        for (const c of __bStore(this)) {
            if (c === 0x09) {
                if (ts > 0) {
                    const inc = ts - (col % ts);
                    col += inc;
                    if (out.length + inc > 2147483647) throw new MemoryError();
                    for (let k = 0; k < inc; k++) out.push(0x20);
                }
            } else {
                out.push(c);
                col++;
                if (c === 0x0a || c === 0x0d) col = 0;
            }
        }
        return __bOut(this, out);
    }

    // ---- 609a: stripping / affixes ----
    strip(chars) { return __bStrip(this, chars, true, true); }
    lstrip(chars) { return __bStrip(this, chars, true, false); }
    rstrip(chars) { return __bStrip(this, chars, false, true); }
    removeprefix(prefix) {
        const p = __bArg(prefix);
        const n = this.length, m = p.length;
        if (m > 0 && m <= n && __bytesMatchAt(this, p, 0)) return __bSlice(this, m, n);
        return __bSelf(this);
    }
    removesuffix(suffix) {
        const p = __bArg(suffix);
        const n = this.length, m = p.length;
        if (m > 0 && m <= n && __bytesMatchAt(this, p, n - m)) return __bSlice(this, 0, n - m);
        return __bSelf(this);
    }

    // ---- 609a: splitting / joining ----
    split(sep, maxsplit) {
        if (__bHasKw(arguments)) return __pyFnCall(__pyExcHost(this.split), this, ...__bKw(this, "split", arguments));
        return __bSplit(this, sep, maxsplit, false);
    }
    rsplit(sep, maxsplit) {
        if (__bHasKw(arguments)) return __pyFnCall(__pyExcHost(this.rsplit), this, ...__bKw(this, "rsplit", arguments));
        return __bSplit(this, sep, maxsplit, true);
    }
    splitlines(keepends) {
        if (__bHasKw(arguments)) return __pyFnCall(__pyExcHost(this.splitlines), this, ...__bKw(this, "splitlines", arguments));
        const keep = keepends === undefined ? false : pyBool(keepends);
        const n = this.length;
        const out = __PY_STAMP_operators.fresh([]);
        let i = 0, j = 0;
        while (i < n) {
            while (i < n && this[i] !== 0x0a && this[i] !== 0x0d) i++;
            let eol = i;
            if (i < n) {
                if (this[i] === 0x0d && i + 1 < n && this[i + 1] === 0x0a) i += 2;
                else i++;
                if (keep) eol = i;
            }
            if (j === 0 && eol === n && !__bIsBA(this)) { out.push(this); break; }
            out.push(__bSlice(this, j, eol));
            j = i;
        }
        return out;
    }
    partition(sep) { return __bPartition(this, sep, false); }
    rpartition(sep) { return __bPartition(this, sep, true); }
    join(iterable_of_bytes) {
        let it;
        try {
            it = pyIter(iterable_of_bytes);
        } catch (e) {
            if (__pyExcIs(e, TypeError_)) throw new TypeError_("can only join an iterable");
            throw e;
        }
        const items = Array.isArray(it) ? it : pySeq(it); // the one materialiser (a drain for builtin iterators)
        for (let k = 0; k < items.length; k++) {
            if (!(items[k] instanceof Uint8Array)) {
                throw new TypeError_(`sequence item ${k}: expected a bytes-like object, ${__pyTypeName(items[k])} found`);
            }
        }
        if (items.length === 1 && !__bIsBA(this) && !__bIsBA(items[0]) && items[0] instanceof PyBytes) return items[0];
        let total = 0;
        for (const x of items) total += x.length;
        total += this.length * Math.max(0, items.length - 1);
        const out = __bAlloc(total);
        let p = 0;
        for (let k = 0; k < items.length; k++) {
            if (k > 0) { __pyFnCall(__pyExcHost(out.set), out, this, p); p += this.length; }
            __pyFnCall(__pyExcHost(out.set), out, items[k], p);
            p += items[k].length;
        }
        return __bOut(this, out);
    }

    // ---- 609a: replace / translate ----
    replace(old, new_, count) {
        const from = __bArg(old), to = __bArg(new_);
        let max = count === undefined ? -1 : __bSsize(count);
        const n = this.length, fl = from.length;
        if (n < fl) return __bSelf(this);
        if (max < 0) max = Infinity;
        else if (max === 0) return __bSelf(this);
        if (fl === 0) {
            if (to.length === 0) return __bSelf(this);
            const k = Math.min(max, n + 1);
            const out = [];
            for (let i = 0; i < k; i++) {
                for (const c of to) out.push(c);
                if (i < n && i < k - 1) out.push(this[i]);
            }
            for (let i = k - 1; i < n; i++) out.push(this[i]);
            return __bOut(this, out);
        }
        const out = [];
        let i = 0, done = 0;
        while (done < max) {
            const pos = __bSearch(this, from, i, n, false);
            if (pos < 0) break;
            for (let q = i; q < pos; q++) out.push(this[q]);
            for (const c of to) out.push(c);
            i = pos + fl;
            done++;
        }
        if (done === 0) return __bSelf(this);
        for (let q = i; q < n; q++) out.push(this[q]);
        return __bOut(this, out);
    }
    translate(table, delete_) {
        if (__bHasKw(arguments)) return __pyFnCall(__pyExcHost(this.translate), this, ...__bKw(this, "translate", arguments));
        let tbl = null;
        if (table !== null && table !== undefined) {
            tbl = __bArg(table);
            if (tbl.length !== 256) throw new ValueError("translation table must be 256 characters long");
        }
        let del = null;
        if (delete_ !== undefined) {
            const d = __bArg(delete_);
            if (d.length > 0) { del = new Uint8Array(256); for (const c of d) del[c] = 1; }
        }
        const out = [];
        let changed = false;
        for (const c of __bStore(this)) {
            if (del !== null && del[c] === 1) { changed = true; continue; }
            const v = tbl === null ? c : tbl[c];
            if (v !== c) changed = true;
            out.push(v);
        }
        if (!changed) return __bSelf(this);
        return __bOut(this, out);
    }
    // J2a r4: read through an INSTANCE these are the type's classmethod / staticmethod (pyBoundMethod
    // answers them from THE table through the value's type: `b'ab'.fromhex == bytes.fromhex`)
    static { for (const n of ["maketrans", "fromhex"]) Object.defineProperty(this.prototype[n], "__pyclsfwd__", { value: true }); }
    maketrans(frm, to) { return __pyBytesMaketrans(__bIsBA(this) ? "bytearray" : "bytes", Array.from(arguments)); }
    fromhex(string) {
        __pyBytesStaticArgs(__bIsBA(this) ? "bytearray" : "bytes", "fromhex", arguments);
        const v = __pyBytesFromhex(string, __bIsBA(this));
        // 609c r1 S1: a classmethod -- through a subclass instance it builds `type(self)(v)`
        return this.__pysub__ !== undefined ? new (__pyTypeOf(this))(v) : v;
    }

    // ---- 609a: hex(sep=<absent>, bytes_per_sep=1) — _Py_strhex_impl ----
    hex(sep, bytes_per_sep) {
        if (__bHasKw(arguments)) return __pyFnCall(__pyExcHost(this.hex), this, ...__bKw(this, "hex", arguments));
        if (arguments.length > 2) __bKw(this, "hex", arguments);
        // the clinic converts `bytes_per_sep` BEFORE _Py_strhex validates `sep`
        const bps = bytes_per_sep === undefined ? 1 : __bCint(bytes_per_sep);
        let sc = null;
        if (sep !== undefined) {
            let sepLen;
            if (typeof sep === "string") sepLen = [...sep].length;
            else if (sep instanceof Uint8Array) sepLen = sep.length;
            else sepLen = Number(pyLen(sep)); // CPython PyObject_Length (TypeError: no len())
            if (sepLen !== 1) throw new ValueError("sep must be length 1.");
            let code;
            if (typeof sep === "string") code = sep.codePointAt(0);
            else if (sep instanceof Uint8Array && !__bIsBA(sep)) code = sep[0];
            else throw new TypeError_("sep must be str or bytes.");
            if (code > 127) throw new ValueError("sep must be ASCII.");
            sc = String.fromCharCode(code);
        }
        const hx = (c) => (c < 16 ? "0" : "") + __pyFnCall(__pyExcHost(c.toString), c, 16);
        const n = this.length;
        if (sc === null || bps === 0 || n === 0) {
            let s = "";
            for (const c of __bStore(this)) s += hx(c);
            return s;
        }
        const abs = Math.abs(bps);
        const parts = [];
        if (bps < 0) {
            for (let i = 0; i < n; i += abs) {
                let g = "";
                for (let k = i; k < Math.min(n, i + abs); k++) g += hx(this[k]);
                parts.push(g);
            }
        } else {
            for (let e = n; e > 0; e -= abs) {
                let g = "";
                for (let k = Math.max(0, e - abs); k < e; k++) g += hx(this[k]);
                parts.push(g);
            }
            parts.reverse();
        }
        return parts.join(sc);
    }
}

// jsc1 R4 (#542, RCA M4b): `bytes % args` / `bytearray % args` -- THE printf engine (pyStrMod) in its bytes mode,
// over the latin-1 view of the format (one char per byte, so widths and precisions count bytes); the result is
// encoded back into the left operand's base type (a bytes subclass formats to bytes, a bytearray to bytearray).
const __latin1Key = (t) => { const b = new PyBytes(t.length); for (let i = 0; i < t.length; i++) b[i] = __pyFnCall(__pyExcHost(t.charCodeAt), t, i); return b; };
export function pyBytesMod(fmt, args) {
    let t = "";
    for (let i = 0; i < fmt.length; i += 8192) t += String.fromCharCode.apply(null, __pyFnCall(__pyExcHost(fmt.subarray), fmt, i, i + 8192));
    const out = pyStrMod(t, args, __latin1Key);
    const r = __pyBytesAlloc(__pyBytesKind(fmt), out.length);
    for (let i = 0; i < out.length; i++) r[i] = __pyFnCall(__pyExcHost(out.charCodeAt), out, i);
    return r;
}

/** Bytes literal constructor: `b'...'` lowers to pyBytes([..raw bytes..]). */
export function pyBytes(byteValues) {
    return PyBytes.from(byteValues);
}

// ------------------------------------------------------------------
// bytearray — the MUTABLE, growable sibling of bytes.
// ------------------------------------------------------------------
// A `PyByteArray` is a `PyBytes` (→ Uint8Array) subclass, so every
// `instanceof Uint8Array` operation — concat/repeat (pyAdd/pyMul), element
// indexing/iteration, and the emitted inline runtime — treats it exactly like
// bytes. Its data lives in a length-TRACKING view over a RESIZABLE
// ArrayBuffer: resizing the buffer grows/shrinks the SAME object every
// reference sees, matching CPython's in-place mutation. repr is the
// `bytearray(b'...')` form. The mutating methods below are dispatched to
// automatically by the receiver-fallback in pyAppend/pyExtend/pyInsert/pyPop/
// pyRemove/pyClear (which probe `typeof recv.<method> === "function"`), so no
// change to those helpers is needed.

// Resizable ArrayBuffers (Node >= 20 / modern engines) are what make in-place
// growth possible. Feature-detected once; on an engine without them a
// bytearray still reads and repr's correctly and only the mutators fail — with
// a clear message rather than a cryptic one.
const __RESIZABLE_BUFFERS = (() => {
    try {
        return typeof new ArrayBuffer(0, { maxByteLength: 1 }).resize === "function";
    } catch {
        return false;
    }
})();
// `maxByteLength` only RESERVES address space (committed lazily on resize), so
// a large per-bytearray growth headroom is effectively free — measured: 5000
// buffers with a 1 GiB max ≈ 39 MB RSS. 256 MiB of headroom covers every
// realistic bytearray while staying well inside V8's per-buffer limit; growth
// beyond it fails loud (never silently), like a memory limit.
const __BYTEARRAY_HEADROOM = 1 << 28;

/** Coerce a Python value to a byte (int in range(0, 256)); CPython-exact
 *  errors: a non-int TYPE is a TypeError, an out-of-range int a ValueError. */
function __byteVal(v) {
    // (609c r1 S7: an object converts through THE `__index__` authority)
    const n = typeof v === "boolean" ? (v ? 1 : 0)
        : typeof v === "bigint" ? Number(v)
            : v !== null && typeof v === "object" && v.__pyfloat__ !== true ? Number(__pyAsIndexInt(v)) : v;
    if (typeof n !== "number" || !Number.isInteger(n)) {
        throw new TypeError_(
            `'${__pyTypeName(v)}' object cannot be interpreted as an integer`);
    }
    if (n < 0 || n > 255) throw new ValueError("byte must be in range(0, 256)");
    return n;
}

/** Coerce a Python value to an integer index for insert/pop. */
function __intIndex(i) {
    // (609c r1 S7: an object converts through THE `__index__` authority)
    const n = typeof i === "boolean" ? (i ? 1 : 0)
        : typeof i === "bigint" ? Number(i)
            : i !== null && typeof i === "object" && i.__pyfloat__ !== true ? Number(__pyAsIndexInt(i)) : i;
    if (typeof n !== "number" || !Number.isInteger(n)) {
        throw new TypeError_(
            `'${__pyTypeName(i)}' object cannot be interpreted as an integer`);
    }
    return n;
}

export class PyByteArray extends PyBytes {
    __repr__() {
        // Reuse the byte-escaping of PyBytes (b'...') and wrap it. 609c: a subclass names itself.
        return `${this.__pysub__ !== undefined ? __pyTypeName(this) : "bytearray"}(${super.__repr__()})`;
    }
    __str__() { return PyByteArray.prototype.__repr__.call(this); }

    /** Resize the backing resizable buffer to `n` bytes; the length-tracking
     *  view's `.length` follows. Fails closed with a clear message on an
     *  engine without resizable buffers or past the reserved headroom. */
    __resize(n) {
        const buf = this.buffer;
        if (typeof buf.resize !== "function") {
            throw new TypeError_(
                "bytearray in-place growth requires a runtime with resizable "
                + "ArrayBuffers (Node.js >= 20)");
        }
        if (n > buf.maxByteLength) {
            throw new OverflowError(
                "bytearray exceeded its maximum in-place capacity of "
                + `${buf.maxByteLength} bytes`);
        }
        __pyFnCall(__pyExcHost(buf.resize), buf, n);
    }

    /** bytearray.append(int) — grow by one byte in place. */
    append(v) {
        const b = __byteVal(v);
        const n = this.length;
        __pyFnCall(__pyExcHost(this.__resize), this, n + 1);
        this[n] = b;
    }

    /** bytearray.extend(iterable) — a bytes-like extends by its raw bytes; any
     *  other iterable must yield ints in range(0, 256). */
    extend(iter) {
        let src;
        if (iter instanceof Uint8Array) {
            // jsc1 R4 (#542, RCA M4a): a source sharing the receiver's growable buffer (`b.extend(b)`) is
            // snapshotted BEFORE the resize -- the length-tracking view would otherwise grow with the receiver
            src = iter.buffer === this.buffer ? Uint8Array.prototype.slice.call(iter) : iter;
        } else {
            src = [];
            for (const x of pySeq(iter)) __pyFnCall(__pyExcHost(src.push), src, __byteVal(x));
        }
        const n = this.length;
        __pyFnCall(__pyExcHost(this.__resize), this, n + src.length);
        this.set(src, n);
    }

    /** bytearray.insert(i, int) — CPython clamps the index into [0, len]. */
    insert(i, v) {
        const b = __byteVal(v);
        const n = this.length;
        let idx = __intIndex(i);
        if (idx < 0) idx += n;
        if (idx < 0) idx = 0;
        if (idx > n) idx = n;
        __pyFnCall(__pyExcHost(this.__resize), this, n + 1);
        this.copyWithin(idx + 1, idx, n); // shift [idx, n) right by one
        this[idx] = b;
    }

    /** bytearray.pop([i]) — default last; bounds-checked like CPython. */
    pop(i) {
        const n = this.length;
        if (n === 0) throw new IndexError("pop from empty bytearray");
        let idx = i === undefined ? -1 : __intIndex(i);
        if (idx < 0) idx += n;
        if (idx < 0 || idx >= n) throw new IndexError("pop index out of range");
        const val = this[idx];
        this.copyWithin(idx, idx + 1, n); // shift tail left by one
        __pyFnCall(__pyExcHost(this.__resize), this, n - 1);
        return val;
    }

    /** bytearray.remove(int) — remove the first matching byte; ValueError if
     *  absent, matching CPython. */
    remove(v) {
        const b = __byteVal(v);
        const n = this.length;
        const idx = this.indexOf(b);
        if (idx < 0) throw new ValueError("value not found in bytearray");
        this.copyWithin(idx, idx + 1, n);
        __pyFnCall(__pyExcHost(this.__resize), this, n - 1);
    }

    /** bytearray.clear() — truncate to empty in place. */
    clear() { __pyFnCall(__pyExcHost(this.__resize), this, 0); }
    /** 609a: bytearray.resize(size) (3.14) — grow zero-filled or truncate in
     *  place; a negative size is CPython's ValueError. Returns None. */
    resize(size) {
        if (arguments.length !== 1 || __bHasKw(arguments)) __bKw(this, "resize", arguments);
        const n = __bSsize(size);
        if (n < 0) throw new ValueError(`Can only resize to positive sizes, got ${n}`);
        const old = this.length;
        __pyFnCall(__pyExcHost(this.__resize), this, n);
        if (n > old) this.fill(0, old, n);
        return null;
    }
    // branded repr R5: bytearray.reverse() reverses IN PLACE and returns None
    // (the dispatcher applies None); the TypedArray member is never reached.
    reverse() { Uint8Array.prototype.reverse.call(this); }

    /** ba[i] = v / ba[a:b:c] = xs — the bytearray WRITE protocol surface.
     *  pySetItem and pySetSlice dispatch here through their uniform
     *  `__setitem__` protocol branches (the same route user classes take),
     *  so bytearray writes are byte-validated (#455's class): a non-integer
     *  index TYPE is a TypeError, out-of-range index an IndexError, a
     *  non-byte value the __byteVal TypeError/ValueError — CPython-exact. */
    __setitem__(key, value) {
        if (key instanceof PySlice) {
            __byteArraySetSlice(this, key.start, key.stop, key.step, value);
            return;
        }
        const n = this.length;
        let idx = typeof key === "boolean" ? (key ? 1 : 0)
            : typeof key === "bigint" ? Number(key) : key;
        if (typeof idx !== "number" || !Number.isInteger(idx)) {
            throw new TypeError_(
                "bytearray indices must be integers or slices, not " + __pyTypeName(key));
        }
        if (idx < 0) idx += n;
        if (idx < 0 || idx >= n) throw new IndexError("bytearray index out of range");
        this[idx] = __byteVal(value);
    }

    /** del ba[i] / del ba[a:b:c] — remove byte(s) in place. pyDelItem and
     *  pyDelSlice dispatch here via their `__delitem__` branches (F7: a
     *  non-integer index TYPE is a TypeError, an out-of-range integer an
     *  IndexError). */
    __delitem__(key) {
        if (key instanceof PySlice) {
            __byteArrayDelSlice(this, key.start, key.stop, key.step);
            return;
        }
        const n = this.length;
        let idx = typeof key === "boolean" ? (key ? 1 : 0)
            : typeof key === "bigint" ? Number(key) : key;
        if (typeof idx !== "number" || !Number.isInteger(idx)) {
            throw new TypeError_(
                "bytearray indices must be integers or slices, not " + __pyTypeName(key));
        }
        if (idx < 0) idx += n;
        if (idx < 0 || idx >= n) throw new IndexError("bytearray index out of range");
        this.copyWithin(idx, idx + 1, n);
        __pyFnCall(__pyExcHost(this.__resize), this, n - 1);
    }

    /** bytearray.copy() — a fresh, independently-mutable bytearray. */
    copy() {
        const out = __newByteArray(this.length);
        __pyFnCall(__pyExcHost(out.set), out, this);
        return out;
    }
}

/** RHS of a bytearray slice assignment, coerced ONCE (before any mutation,
 *  like CPython validates first): a bytes-like object is used byte-wise; a
 *  str or non-iterable is CPython's "can assign only bytes, buffers, or
 *  iterables of ints in range(0, 256)" TypeError; any other iterable must
 *  yield ints in range(0, 256) (per-element __byteVal errors). A source
 *  sharing the destination's buffer (ba[1:3] = ba) is snapshotted. */
function __byteArraySrc(values, arr) {
    if (values instanceof Uint8Array) {
        return values.buffer === arr.buffer ? Uint8Array.from(values) : values;
    }
    if (typeof values === "string" || values == null
        || typeof values[Symbol.iterator] !== "function") {
        throw new TypeError_(
            "can assign only bytes, buffers, or iterables of ints in range(0, 256)");
    }
    const tmp = [];
    for (const x of values) tmp.push(__byteVal(x));
    return Uint8Array.from(tmp);
}

/** CPython slice.indices clamp shared by the bytearray slice write/delete
 *  paths — the same normalization pySetSlice/pyDelSlice use for lists, so
 *  bytearray reads and writes select identical index sets. */
function __byteArraySliceBounds(len, start, stop, step) {
    start = start == null ? null : Number(start);
    stop = stop == null ? null : Number(stop);
    const lower = step < 0 ? -1 : 0;
    const upper = step < 0 ? len - 1 : len;
    if (start == null) start = step < 0 ? upper : lower;
    else if (start < 0) start = Math.max(start + len, lower);
    else start = Math.min(start, upper);
    if (stop == null) stop = step < 0 ? lower : upper;
    else if (stop < 0) stop = Math.max(stop + len, lower);
    else stop = Math.min(stop, upper);
    return [start, stop];
}

/** ba[a:b:c] = xs — in-place, resizing slice assignment (#455). A simple
 *  slice (step 1/None) replaces the range and may grow/shrink the SAME
 *  object every alias sees; an extended slice assigns element-wise and
 *  requires an exactly-matching source length, CPython-exact message. */
function __byteArraySetSlice(arr, start, stop, step, values) {
    // F5-r2 (v0.2.4): validate the slice COMPONENTS before any mutation or
    // source coercion (CPython order: PySlice indices first, then the RHS).
    // The old path went straight to Number(...) coercion, so a string or
    // boxed-float bound silently selected a wrong range on a WRITE
    // (ba['0':2] = b'x' mutated; CPython raises the slice-indices TypeError
    // and leaves the bytearray untouched). Same validator as list get/set/del
    // (__pySliceIndex); BigInt bounds demote like pySetSlice.
    step = __pySliceIndex(step);
    if (step === 0 || step === 0n) throw new ValueError("slice step cannot be zero");
    start = __pySliceIndex(start);
    stop = __pySliceIndex(stop);
    if (typeof start === "bigint") start = Number(start);
    if (typeof stop === "bigint") stop = Number(stop);
    if (typeof step === "bigint") step = Number(step);
    const src = __byteArraySrc(values, arr);
    const n = arr.length;
    if (step == null || step === 1) {
        let s = start == null ? 0 : start < 0 ? Math.max(0, n + start) : Math.min(start, n);
        let e = stop == null ? n : stop < 0 ? Math.max(0, n + stop) : Math.min(stop, n);
        if (e < s) e = s;
        const removed = e - s;
        const m = src.length;
        if (m > removed) {
            __pyFnCall(__pyExcHost(arr.__resize), arr, n + m - removed);
            __pyFnCall(__pyExcHost(arr.copyWithin), arr, s + m, e, n);
        } else if (m < removed) {
            __pyFnCall(__pyExcHost(arr.copyWithin), arr, s + m, e, n);
            __pyFnCall(__pyExcHost(arr.__resize), arr, n - removed + m);
        }
        __pyFnCall(__pyExcHost(arr.set), arr, src, s);
        return;
    }
    if (step === 0) throw new ValueError("slice step cannot be zero");
    const [st, sp] = __byteArraySliceBounds(n, start, stop, step);
    const idxs = [];
    if (step > 0) {
        for (let i = st; i < sp; i += step) idxs.push(i);
    } else {
        for (let i = st; i > sp; i += step) idxs.push(i);
    }
    if (idxs.length !== src.length) {
        throw new ValueError(
            `attempt to assign bytes of size ${src.length} to extended slice of size ${idxs.length}`);
    }
    for (let i = 0; i < idxs.length; i++) arr[idxs[i]] = src[i];
}

/** del ba[a:b:c] — in-place slice deletion (the DELETE sibling of
 *  __byteArraySetSlice; out-of-range bounds clamp to a no-op like
 *  CPython slice.indices). */
function __byteArrayDelSlice(arr, start, stop, step) {
    // F5-r2 (v0.2.4): same pre-mutation component validation as
    // __byteArraySetSlice (del ba[0:'2'] must raise, not coerce).
    step = __pySliceIndex(step);
    if (step === 0 || step === 0n) throw new ValueError("slice step cannot be zero");
    start = __pySliceIndex(start);
    stop = __pySliceIndex(stop);
    if (typeof start === "bigint") start = Number(start);
    if (typeof stop === "bigint") stop = Number(stop);
    if (typeof step === "bigint") step = Number(step);
    const n = arr.length;
    if (step == null || step === 1) {
        let s = start == null ? 0 : start < 0 ? Math.max(0, n + start) : Math.min(start, n);
        let e = stop == null ? n : stop < 0 ? Math.max(0, n + stop) : Math.min(stop, n);
        if (e < s) e = s;
        __pyFnCall(__pyExcHost(arr.copyWithin), arr, s, e, n);
        __pyFnCall(__pyExcHost(arr.__resize), arr, n - (e - s));
        return;
    }
    if (step === 0) throw new ValueError("slice step cannot be zero");
    const [st, sp] = __byteArraySliceBounds(n, start, stop, step);
    const kill = new Set();
    if (step > 0) {
        for (let i = st; i < sp; i += step) kill.add(i);
    } else {
        for (let i = st; i > sp; i += step) kill.add(i);
    }
    let w = 0;
    for (let r = 0; r < n; r++) {
        if (!kill.has(r)) arr[w++] = arr[r];
    }
    __pyFnCall(__pyExcHost(arr.__resize), arr, w);
}

/** Build an empty, growable bytearray of `len` zero bytes (data is filled by
 *  the caller). Uses a resizable buffer where available; falls back to a fixed
 *  buffer otherwise (reads/repr work, mutators throw a clear message). */
function __newByteArray(len) {
    if (__RESIZABLE_BUFFERS) {
        const buf = new ArrayBuffer(len, { maxByteLength: len + __BYTEARRAY_HEADROOM });
        return new PyByteArray(buf); // length-tracking (no explicit length)
    }
    return new PyByteArray(len);
}

/** 609c: `bytearray.__new__(cls)` for a bytearray subclass — an EMPTY growable bytearray with
 *  prototype `cls.prototype`, sized for the `__init__` source the constructor arguments hold. */
export function __pyByteArrayAlloc(cls, args) {
    const a0 = args.length > 0 && !__pyIsKw(args[0]) ? args[0] : undefined;
    const cap = typeof a0 === "number" ? Math.max(0, a0) : (a0 != null && typeof a0.length === "number" ? a0.length : 0);
    let buf = 0;
    if (__RESIZABLE_BUFFERS) {
        // (jsc1 R4: a count the engine cannot reserve is THE construction authority's MemoryError / OverflowError,
        // raised by `__init__`; the reservation itself never throws a raw RangeError)
        try {
            buf = new ArrayBuffer(0, { maxByteLength: cap + __BYTEARRAY_HEADROOM });
        } catch (_e) { // (the reservation's only failure: a RangeError for a length the engine cannot reserve)
            buf = new ArrayBuffer(0, { maxByteLength: __BYTEARRAY_HEADROOM });
        }
    }
    return Reflect.construct(PyByteArray, [buf], cls);
}
/** 609c: `bytearray.__init__(self, source=..., encoding=..., errors=...)` — replaces the contents. */
export function __pyByteArrayInit(o, args) {
    // jsc1 R4: THE construction authority under bytearray's order and texts (was bytes() + a prefix rewrite);
    // round 2: bound by THE clinic parser (the arity check included, as every other entry)
    const data = __pyBytesNew("bytearray", ...__pyBytesArgs("bytearray", args));
    __pyFnCall(__pyExcHost(o.__resize), o, data.length);
    __pyFnCall(__pyExcHost(o.set), o, data);
}

// The `bytes(...)` / `bytearray(...)` BUILTINS: zero-arg -> b'', int n ->
// n zero bytes, str + encoding -> encoded text (utf-8 family), iterable of
// ints -> those bytes, bytes -> copy.
export function pyBytesOf(src, encoding, errors) {
    // r2 NB4 sibling: `bytes(source=, encoding=, errors=)` -- the keyword carrier bound to positions
    const n = arguments.length;
    // bytes_new_impl on an exact int: no `__bytes__`, not a str, `_PyIndex_Check` -> `_PyBytes_FromSize(size, 1)`
    if (n === 1 && typeof src === "number" && src >= 0 && Number.isSafeInteger(src)) return __pyBytesAlloc("bytes", src);
    if (n > 3 || (n > 0 && __pyIsKw(arguments[n - 1]))) return __pyBytesNew("bytes", ...__pyBytesArgs("bytes", arguments));
    return __pyBytesNew("bytes", src, encoding, errors);
}
// jsc1 R4 round 2: THE argument clinic of `bytes(source=, encoding=, errors=)` / `bytearray(...)` for every entry
// (the builtins and a bytearray subclass's `__init__`): at most 3 arguments counted with the keywords (the clinic's
// `_PyArg_UnpackKeywords` check comes first), then each keyword by name (an unknown name; one given by name and
// position).
function __pyBytesArgs(kind, args) {
    const n = args.length;
    const kw = n > 0 && __pyIsKw(args[n - 1]) ? args[n - 1] : null;
    const out = Array.prototype.slice.call(args, 0, kw === null ? n : n - 1);
    const keys = kw === null ? [] : Object.keys(kw);
    if (out.length + keys.length > 3) throw new TypeError_(`${kind}() takes at most 3 arguments (${out.length + keys.length} given)`);
    const names = ["source", "encoding", "errors"];
    for (const k of keys) {
        const i = names.indexOf(k);
        if (i < 0) throw new TypeError_(`${kind}() got an unexpected keyword argument '${k}'`);
        if (i < out.length) throw new TypeError_(`argument for ${kind}() given by name ('${k}') and position (${i + 1})`);
        out[i] = kw[k];
    }
    return out;
}

// jsc1 R4 (#542, RCA M4a): THE bytes / bytearray construction authority -- CPython's `bytes_new_impl` and
// `bytearray___init___impl` in their order, parameterised by the receiver KIND, which decides the texts
// (`bytes()` / `bytearray()` argument names, "to bytes" / "to bytearray", "bytes must" / "byte must") and the
// `__bytes__` arm (bytes only). Every entry reaches it: the builtin calls (pyBytesOf / pyBytearrayOf), the type
// objects called as values, a subclass's `__new__` / `__init__` (`__pyByteArrayInit`). A "bytearray" result is
// a growable PyByteArray allocated once (no bytes intermediate).
const __PY_SSIZE_MAX = 9223372036854775807n;
function __pyBytesAlloc(kind, len) {
    try {
        if (kind !== "bytearray") return new PyBytes(len);
        // a RESIZABLE buffer only reserves address space (a 1 TiB reservation succeeds where CPython's
        // PyByteArray_Resize is a MemoryError): past 4 GiB the length is first committed as a plain buffer, the
        // same allocation `bytes(n)` makes, so both kinds fail (or succeed) together
        if (len > 4294967296) new ArrayBuffer(len);
        return __newByteArray(len);
    } catch (e) {
        // the engine refused the allocation (a length past the typed-array ceiling, or no memory): CPython's
        // PyErr_NoMemory
        if (e instanceof RangeError) throw new MemoryError();
        throw e;
    }
}
/** THE count authority (`bytes(n)` / `bytearray(n)`): the index protocol to a Py_ssize_t (PyNumber_AsSsize_t with
 *  OverflowError), `negative count`, bytes' `_PyBytes_FromSize` header bound, the allocation. `undefined` when the
 *  value's `__index__` raised a TypeError (CPython clears it and falls through to the buffer / iterable arm). */
export function __pyBytesCount(kind, v) {
    let n;
    try {
        n = __pyAsIndexInt(v);
    } catch (e) {
        // (bytes_new_impl: a TypeError from the index protocol falls through to the buffer / iterable arms; the
        // builtin `TypeError` raised by user code is the JS global on this target)
        if (__pyExcIs(e, TypeError_)) return undefined;
        throw e;
    }
    // (PyNumber_AsSsize_t names the SOURCE's type: an `__index__` object, an int subclass)
    if (n > __PY_SSIZE_MAX || n < -__PY_SSIZE_MAX - 1n) throw new OverflowError(`cannot fit '${__pyTypeName(v)}' into an index-sized integer`);
    if (n < 0) throw new ValueError("negative count");
    // CPython `_PyBytes_FromSize`: PY_SSIZE_T_MAX - PyBytesObject_SIZE (33)
    if (kind === "bytes" && n > __PY_SSIZE_MAX - 33n) throw new OverflowError("byte string is too large");
    const len = Number(n);
    if (len > Number.MAX_SAFE_INTEGER) throw new MemoryError();
    return __pyBytesAlloc(kind, len);
}
// bytesobject.c bytes___bytes___impl: `PyBytes_CheckExact(self)` -> self, else a new exact bytes of its data.
function __pyBytesDunderBytes() {
    if (Object.getPrototypeOf(this) === PyBytes.prototype) return this;
    const o = new PyBytes(this.length);
    o.set(this);
    return o;
}
const __PY_ITER_END = Symbol.for("pyths.iter.end"); // runtime.js __PY_END (a registry symbol)
export function __pyBytesNew(kind, src, encoding, errors) {
    __PY_PORT_ENTRIES.n++;
    const argName = (v) => (v === null || v === undefined ? "None" : __pyTypeName(v));
    // the clinic: `encoding` / `errors` must be str
    if (encoding !== undefined) encoding = __pyClinicStr(encoding, kind, "encoding", argName(encoding));
    if (errors !== undefined) errors = __pyClinicStr(errors, kind, "errors", argName(errors));
    const noStr = () => new TypeError_(encoding !== undefined ? "encoding without a string argument" : "errors without a string argument");
    if (src === undefined) {
        if (encoding !== undefined || errors !== undefined) throw noStr();
        return __pyBytesAlloc(kind, 0);
    }
    const sd = __pyStrData(src); // a str, or a str subclass instance's data (609c M2)
    if (kind === "bytes") {
        if (encoding !== undefined) {
            if (sd === undefined) throw noStr();
            return pyStrEncode(sd, encoding, errors === undefined ? "strict" : errors);
        }
        if (errors !== undefined) {
            throw new TypeError_(sd !== undefined ? "string argument without an encoding" : "errors without a string argument");
        }
        // `__bytes__` (the special lookup on the TYPE) before the str / int arms: a str or int subclass defining
        // it converts through it
        // (round 2: the bytes TYPE's own slot is `bytes.__bytes__`, bytesobject.c bytes___bytes___impl -- an
        // exact bytes is returned itself (`bytes(b) is b`), a subclass instance as an exact copy)
        const m = __pyTypeMeth(src, "__bytes__") ?? (__pyBytesKind(src) === "bytes" ? __pyBytesDunderBytes : undefined);
        if (m !== undefined) {
            const r = __pyFnCall(__pyExcHost(m), src);
            if (__pyBytesKind(r) !== "bytes") throw new TypeError_(`__bytes__ returned non-bytes (type ${__pyTypeName(r)})`);
            return r;
        }
        if (sd !== undefined) throw new TypeError_("string argument without an encoding");
    } else {
        if (sd !== undefined) {
            if (encoding === undefined) throw new TypeError_("string argument without an encoding");
            const enc = pyStrEncode(sd, encoding, errors === undefined ? "strict" : errors);
            const ba = __pyBytesAlloc(kind, enc.length);
            __pyFnCall(__pyExcHost(ba.set), ba, enc);
            return ba;
        }
        if (encoding !== undefined || errors !== undefined) throw noStr();
    }
    if (__pyIndexCheck(src)) {
        const r = __pyBytesCount(kind, src);
        if (r !== undefined) return r;
    }
    const cannot = () => new TypeError_(`cannot convert '${__pyTypeName(src)}' object to ${kind}`);
    // r2 NB1: a bytes-like source is its BUFFER (CPython: the buffer protocol, never a subclass's
    // `__iter__` override); TypedArray.prototype.set copies storage
    if (src instanceof Uint8Array) { const o = __pyBytesAlloc(kind, src.length); __pyFnCall(__pyExcHost(o.set), o, src); return o; }
    if (src === null || (typeof src !== "object" && typeof src !== "function") || src.__pyfloat__ === true) throw cannot();
    // jsc1 R4 round 3: bytesobject.c PyBytes_FromObject / bytearray___init___impl's iterable arm, branch by branch.
    // PyObject_GetIter -- THE acquisition (__pyIterNext: the iterator protocol, `__getitem__`'s sequence protocol)
    // -- is the ONLY step whose TypeError becomes "cannot convert"; any other error there propagates.
    let it;
    try {
        it = __pyIterNext(src);
    } catch (e) {
        if (__pyExcIs(e, TypeError_)) throw cannot();
        throw e;
    }
    // _PyBytes_FromIterator: PyObject_LengthHint(x, 64) on the SOURCE first (bytes only; bytearray has no hint)
    if (kind === "bytes") __pyLengthHint(src);
    const range = kind === "bytes" ? "bytes must be in range(0, 256)" : "byte must be in range(0, 256)";
    // Run the iterator to exhaustion, ONE item at a time: next, then the item's conversion and range check, then
    // the next item (an error from `next()` or from a conversion propagates unchanged, in CPython's order)
    const acc = [];
    for (;;) {
        const v = __pyFnCall(__pyExcHost(it._n), it);
        if (v === __PY_ITER_END) break;
        let n = typeof v === "boolean" ? (v ? 1 : 0) : typeof v === "bigint" ? Number(v) : v;
        // 609c r1 S7: an object element converts through THE `__index__` authority (an int
        // subclass instance is its value; CPython's PyNumber_AsSsize_t)
        if (v !== null && typeof v === "object" && v.__pyfloat__ !== true) n = Number(__pyAsIndexInt(v));
        if (typeof n !== "number" || !Number.isInteger(n) || (v !== null && typeof v === "object" && v.__pyfloat__ === true)) {
            throw new TypeError_(`'${__pyTypeName(v)}' object cannot be interpreted as an integer`);
        }
        if (n < 0 || n > 255) throw new ValueError(range);
        acc.push(n);
    }
    const out = __pyBytesAlloc(kind, acc.length);
    __pyFnCall(__pyExcHost(out.set), out, acc);
    return out;
}

// abstract.c PyObject_LengthHint(o, default), the half that can RAISE (its value only sizes CPython's buffer): a
// type `__len__` (sq_length / mp_length) is called first -- a TypeError there is cleared, any other error (and a
// negative result's ValueError) propagates; else a type `__length_hint__`: a TypeError from the call is cleared,
// NotImplemented is the default, a non-int result is a TypeError, a negative one a ValueError.
function __pyLengthHint(o) {
    if (__pyTypeMeth(o, "__len__") !== undefined) {
        try {
            pyLen(o);
            return;
        } catch (e) {
            if (!__pyExcIs(e, TypeError_)) throw e;
        }
    }
    const hint = __pyTypeMeth(o, "__length_hint__");
    if (hint === undefined) return;
    let r;
    try {
        r = __pyFnCall(__pyExcHost(hint), o);
    } catch (e) {
        if (__pyExcIs(e, TypeError_)) return;
        throw e;
    }
    if (r === __pyNotImplemented) return;
    // (the result is PyLong_AsSsize_t'd: an int past the C ssize_t range is an OverflowError)
    if (!(typeof r === "number" && Number.isInteger(r)) && typeof r !== "bigint" && typeof r !== "boolean"
        && !(r !== null && typeof r === "object" && __pySubKind(r) === "int")) {
        throw new TypeError_(`__length_hint__ must be an integer, not ${__pyTypeName(r)}`);
    }
    const n = BigInt(__pyAsIndexInt(r));
    if (n > 9223372036854775807n || n < -9223372036854775808n) throw new OverflowError("Python int too large to convert to C ssize_t");
    if (n < 0n) throw new ValueError("__length_hint__() should return >= 0");
}

// A.11 R5: THE bytes→str decoder (bytes.decode / str(b, enc) / bytearray),
// over the same codec table str.encode uses (utf-8 / ascii / latin-1 +
// aliases) with CPython's error taxonomy: `encoding`/`errors` must be str,
// an unknown codec is LookupError, a strict failure UnicodeDecodeError
// (`'ascii' codec can't decode byte 0xff in position 0: ordinal not in
// range(128)`; utf-8 reports the invalid start/continuation byte), `ignore`
// drops, `replace` emits U+FFFD, an unknown handler is LookupError at the
// first failure.
export function __pyBytesDecode(b, encoding = "utf-8", errors = "strict") {
    const argName = (v) => (v === null || v === undefined ? "None" : __pyTypeName(v));
    encoding = __pyClinicStr(encoding, "decode", "encoding", argName(encoding));
    errors = __pyClinicStr(errors, "decode", "errors", argName(errors));
    // jsc1 R4: CPython's PyUnicode_FromEncodedObject decodes an EMPTY buffer to '' before any codec or handler lookup
    if (b.length === 0) return "";
    const enc = (($r) => __pyFnCall(__pyExcHost($r.replace), $r, /[\s_]/g, "-"))(__pyFnCall(__pyExcHost(encoding.toLowerCase), encoding));
    let codec;
    let sig = false;
    if (["utf-8", "utf8", "u8", "utf"].includes(enc)) codec = "utf-8";
    // A.11 batch-2 r1 B3: `utf-8-sig` (CPython's exact alias set) is utf-8
    // that strips ONE leading BOM; plain utf-8 keeps every U+FEFF.
    else if (enc === "utf-8-sig") { codec = "utf-8"; sig = true; }
    else if (["ascii", "us-ascii", "646"].includes(enc)) codec = "ascii";
    else if (["latin-1", "latin1", "latin", "l1", "iso-8859-1", "iso8859-1", "8859", "cp819"].includes(enc)) codec = "latin-1";
    else throw new LookupError(`unknown encoding: ${encoding}`);
    // utf-8-sig reports positions after the stripped BOM (CPython decodes the rest as utf-8)
    let base = 0;
    const fail = (pos, end, reason) => {
        if (errors === "ignore") return "";
        if (errors === "replace") return "\ufffd";
        // `surrogatepass` lets an encoded surrogate through (the utf-8 arm below); any other fault is strict
        if (errors !== "strict" && errors !== "surrogatepass") throw new LookupError(`unknown error handler name '${errors}'`);
        // (utf-8-sig decodes, and reports, the input after its BOM)
        throw new UnicodeDecodeError(codec, base === 0 ? b : __pyFnCall(__pyExcHost(b.subarray), b, base), pos - base, end - base, reason);
    };
    if (codec === "latin-1") {
        let out = "";
        for (let i = 0; i < b.length; i++) out += String.fromCharCode(b[i]);
        return out;
    }
    if (codec === "ascii") {
        let out = "";
        for (let i = 0; i < b.length; i++) {
            if (b[i] < 0x80) out += String.fromCharCode(b[i]);
            else out += fail(i, i + 1, "ordinal not in range(128)");
        }
        return out;
    }
    // utf-8: CPython's decoder decision by decision (Objects/stringlib/codecs.h utf8_decode): a lead byte outside
    // C2..F4 is "invalid start byte"; each continuation byte is checked in order -- the first one against its
    // lead's range (E0: A0..BF, ED: 80..9F, F0: 90..BF, F4: 80..8F, so an overlong form, an encoded surrogate
    // and a code point past U+10FFFF fault at the lead) -- and the first bad one is "invalid continuation
    // byte" over the bytes before it; a sequence cut by the end of the data with every present byte valid is
    // "unexpected end of data" over the rest.
    let out = "";
    const n = b.length;
    // utf-8-sig: exactly one LEADING BOM is dropped; nothing else is.
    let i = (sig && n >= 3 && b[0] === 0xef && b[1] === 0xbb && b[2] === 0xbf) ? 3 : 0;
    base = i;
    while (i < n) {
        const c = b[i];
        if (c < 0x80) { out += String.fromCharCode(c); i++; continue; }
        const len = c < 0xc2 ? 0 : c < 0xe0 ? 2 : c < 0xf0 ? 3 : c < 0xf5 ? 4 : 0;
        if (len === 0) { out += fail(i, i + 1, "invalid start byte"); i++; continue; }
        // surrogatepass (CPython): an encoded surrogate ED A0..BF 80..BF decodes to the lone surrogate
        if (c === 0xed && errors === "surrogatepass" && i + 2 < n && b[i + 1] >= 0xa0 && b[i + 1] <= 0xbf
            && (b[i + 2] & 0xc0) === 0x80) {
            out += String.fromCharCode(0xd000 | ((b[i + 1] & 0x3f) << 6) | (b[i + 2] & 0x3f));
            i += 3;
            continue;
        }
        let lo = c === 0xe0 ? 0xa0 : c === 0xf0 ? 0x90 : 0x80;
        let hi = c === 0xed ? 0x9f : c === 0xf4 ? 0x8f : 0xbf;
        let cp = c & (0xff >> (len + 1));
        let k = 1;
        for (; k < len && i + k < n; k++) {
            const x = b[i + k];
            if (x < lo || x > hi) break;
            cp = (cp << 6) | (x & 0x3f);
            lo = 0x80;
            hi = 0xbf;
        }
        if (k < len) {
            const cut = i + k >= n;
            out += fail(i, cut ? n : i + k, cut ? "unexpected end of data" : "invalid continuation byte");
            i = cut ? n : i + k;
            continue;
        }
        out += String.fromCodePoint(cp);
        i += len;
    }
    return out;
}
PyBytes.prototype.decode = function decode(encoding, errors) {
    // 609a: a direct member call carries keywords in the marked carrier
    // (`b.decode(errors="ignore")`) — bind by the `__PY_SIGS` row.
    if (arguments.length > 2 || __bHasKw(arguments)) return __pyFnCall(__pyExcHost(this.decode), this, ...__bKw(this, "decode", arguments));
    return __pyBytesDecode(this, encoding === undefined ? "utf-8" : encoding, errors === undefined ? "strict" : errors);
};
export function pyBytearrayOf(src, encoding, errors) {
    // The MUTABLE, growable PyByteArray (distinct repr + in-place mutators), built by THE construction
    // authority under bytearray's own order and texts (jsc1 R4: it was bytes() plus a copy, which dropped
    // `errors` and reported bytes' messages).
    const n = arguments.length;
    if (n > 3 || (n > 0 && __pyIsKw(arguments[n - 1]))) return __pyBytesNew("bytearray", ...__pyBytesArgs("bytearray", arguments));
    return __pyBytesNew("bytearray", src, encoding, errors);
}

// autotester complex_numbers: `x.conjugate()` on ANY Python number —
// ints/floats/bools are their own conjugate (CPython int.conjugate()).
export function pyConjugate(recv) {
    // (J2a r4: the integral float box too -- `(1.0).conjugate()` is the float itself, CPython's float_conjugate;
    // a bool is its int value)
    if (typeof recv === "boolean") return recv ? 1 : 0;
    if (typeof recv === "number" || typeof recv === "bigint" || (recv !== null && recv !== undefined && recv.__pyfloat__ === true)) {
        if (arguments.length > 1) throw new TypeError_(`${__isFloat(recv) ? "float" : "int"}.conjugate() takes no arguments (${arguments.length - 1} given)`);
        return recv;
    }
    if (recv !== null && recv !== undefined && typeof recv.conjugate === "function") return __pyFwd(recv, "conjugate", Array.prototype.slice.call(arguments, 1));
    const e = new Error(`'${__pyTypeName(recv)}' object has no attribute 'conjugate'`);
    e.name = "AttributeError";
    throw e;
}

// #529: int.to_bytes / int.from_bytes — CPython 3.14 argument clinic, full
// spec. The codegen lowers `<recv>.to_bytes(...)` / `<recv>.from_bytes(...)`
// by NAME (the receiver type is unknown statically), so the helpers sniff the
// receiver: an int/bool VALUE (and for from_bytes the `int`/`bool` TYPE
// object) gets the builtin; any other receiver that defines the method (a
// user class, a JS object) gets ITS method with keyword binding; anything
// else is CPython's AttributeError. Keyword arguments arrive as the codegen's
// SYMBOL-MARKED trailing carrier (`__pyMarkKw({...})`, see the codegen's
// `emit_runtime_method_args`) — never a bare plain object, which would be
// indistinguishable from a positional dict argument.
function __pyIntKwEntries(kw) {
    const entries = kw instanceof Map ? Array.from(kw.entries()) : Object.entries(kw);
    for (const [k] of entries) {
        if (typeof k !== "string") throw new TypeError_("keywords must be strings");
    }
    return entries;
}
function __pyIntMethodArgs(fname, args, names, required) {
    args = __pyFnCall(__pyExcHost(args.slice), args);
    const kwEntries = __pyIntKwEntries(__pyTakeKw(args));
    const npos = names.length - 1; // the last parameter (`signed`) is keyword-only
    if (args.length > npos) {
        throw new TypeError_(`${fname}() takes at most ${npos} positional arguments (${args.length} given)`);
    }
    const out = {};
    names.forEach((nm, k) => { if (k < args.length) out[nm] = args[k]; });
    for (const [k, v] of kwEntries) {
        const idx = names.indexOf(k);
        if (idx < 0) throw new TypeError_(`${fname}() got an unexpected keyword argument '${k}'`);
        if (idx < args.length) {
            throw new TypeError_(`argument for ${fname}() given by name ('${k}') and position (${idx + 1})`);
        }
        out[k] = v;
    }
    if (required !== null && !(required in out)) {
        throw new TypeError_(`${fname}() missing required argument '${required}' (pos 1)`);
    }
    return out;
}
function __pyIntByteorder(fname, v) {
    if (v === undefined) return false; // default 'big'
    if (typeof v !== "string" && !(v instanceof String)) {
        throw new TypeError_(`${fname}() argument 'byteorder' must be str, not ${__pyTypeName(v)}`);
    }
    const s = String(v);
    if (s === "little") return true;
    if (s === "big") return false;
    throw new ValueError("byteorder must be either 'little' or 'big'");
}
function __pyIntForward(recv, name, args) {
    const m = recv !== null && recv !== undefined ? recv[name] : undefined;
    if (typeof m !== "function") {
        throw new AttributeError(`'${__pyTypeName(recv)}' object has no attribute '${name}'`);
    }
    // Re-issue the call exactly like the verbatim method-call path would:
    // keywords (the marked carrier) bind through __pyKwArgs; a positional
    // dict stays positional.
    const pos = __pyFnCall(__pyExcHost(args.slice), args);
    const kw = __pyTakeKw(pos);
    const hasKw = kw instanceof Map ? kw.size > 0 : Object.keys(kw).length > 0;
    return hasKw ? __pyFnApply(__pyExcHost(m), recv, __pyKwArgs(m, pos, kw)) : __pyFnApply(__pyExcHost(m), recv, pos);
}
const __isPyIntValue = (v) => typeof v === "boolean" || typeof v === "bigint"
    || (typeof v === "number" && Number.isInteger(v));

/** #529 (review r1 S3): `(300).to_bytes` / `int.from_bytes` / `int.to_bytes`
 *  read as VALUES (bound/unbound method objects). The wrapper carries
 *  variadic keyword metadata so a keyword call through a variable
 *  (`m(2, byteorder='big')` → __pyCallKw) delivers the keywords as the
 *  marked carrier the helpers pop. */
export function __pyIntMethodValue(recv, name) {
    const impl = name === "to_bytes" ? pyIntToBytes : pyIntFromBytes;
    const f = (...a) => impl(recv, ...a);
    __PY_STAMP_operators.own(f).__pyparams__ = [];
    f.__pykw__ = true;
    f.__pyva__ = true;
    Object.defineProperty(f, "name", { value: name, configurable: true });
    return f;
}

/** `int.to_bytes(length=1, byteorder='big', *, signed=False)`. Also the
 *  unbound descriptor form `int.to_bytes(n, ...)` / `bool.to_bytes(n, ...)`. */
export function pyIntToBytes(recv, ...args) {
    if (recv === __pyTypeInt || recv === __pyTypeBool) {
        const pos = __pyFnCall(__pyExcHost(args.slice), args);
        __pyTakeKw(pos);
        if (pos.length === 0) throw new TypeError_("unbound method int.to_bytes() needs an argument");
        if (!__isPyIntValue(pos[0])) {
            throw new TypeError_(`descriptor 'to_bytes' for 'int' objects doesn't apply to a '${__pyTypeName(pos[0])}' object`);
        }
        recv = args[0];
        args = __pyFnCall(__pyExcHost(args.slice), args, 1);
    }
    if (!__isPyIntValue(recv)) return __pyIntForward(recv, "to_bytes", args);
    const a = __pyIntMethodArgs("to_bytes", args, ["length", "byteorder", "signed"], null);
    let nbytes = a.length === undefined ? 1 : __pyAsIndexInt(a.length);
    const little = __pyIntByteorder("to_bytes", a.byteorder);
    const signed = a.signed === undefined ? false : pyBool(a.signed);
    if (typeof nbytes === "bigint") {
        if (nbytes > 9223372036854775807n || nbytes < -9223372036854775808n) {
            throw new OverflowError("Python int too large to convert to C ssize_t");
        }
        nbytes = Number(nbytes);
    }
    if (nbytes < 0) throw new ValueError("length argument must be non-negative");
    let v = BigInt(typeof recv === "boolean" ? (recv ? 1 : 0) : recv);
    if (v < 0n && !signed) throw new OverflowError("can't convert negative int to unsigned");
    const bits = 8n * BigInt(nbytes);
    if (signed) {
        const half = nbytes === 0 ? 0n : 1n << (bits - 1n);
        if (nbytes === 0 ? v !== 0n : (v >= half || v < -half)) throw new OverflowError("int too big to convert");
    } else if (v >= (1n << bits)) {
        throw new OverflowError("int too big to convert");
    }
    if (v < 0n) v += 1n << bits;
    const out = new Array(nbytes);
    for (let k = nbytes - 1; k >= 0; k--) {
        out[k] = Number(v & 0xffn);
        v >>= 8n;
    }
    if (little) out.reverse();
    return pyBytes(out);
}

/** `int.from_bytes(bytes, byteorder='big', *, signed=False)` (classmethod —
 *  reached through the `int`/`bool` type object or an int/bool instance). */
export function pyIntFromBytes(recv, ...args) {
    const isBoolCls = recv === __pyTypeBool || typeof recv === "boolean";
    if (!(recv === __pyTypeInt || isBoolCls || __isPyIntValue(recv))) {
        return __pyIntForward(recv, "from_bytes", args);
    }
    const a = __pyIntMethodArgs("from_bytes", args, ["bytes", "byteorder", "signed"], "bytes");
    const little = __pyIntByteorder("from_bytes", a.byteorder);
    const signed = a.signed === undefined ? false : pyBool(a.signed);
    const src = a.bytes;
    let bytes;
    if (__pyBytesKind(src) !== null) {
        bytes = Array.from(src);
    } else {
        const cannot = () => new TypeError_(`cannot convert '${__pyTypeName(src)}' object to bytes`);
        if (src === null || src === undefined || typeof src === "string" || src instanceof String
            || typeof src === "number" || typeof src === "bigint" || typeof src === "boolean"
            || src.__pyfloat__ === true) {
            throw cannot();
        }
        let it;
        if (typeof src.__bytes__ === "function") {
            it = __pyFnCall(__pyExcHost(src.__bytes__), src);
        } else {
            try {
                it = pyForIter(src);
            } catch (e) {
                if (__pyExcIs(e, TypeError_)) throw cannot();
                throw e;
            }
        }
        bytes = [];
        for (const item of it) {
            const bv = __pyAsIndexInt(item);
            if (bv < 0 || bv > 255) throw new ValueError("bytes must be in range(0, 256)");
            __pyFnCall(__pyExcHost(bytes.push), bytes, Number(bv));
        }
    }
    if (little) __pyFnCall(__pyExcHost(bytes.reverse), bytes);
    let v = 0n;
    for (const bv of bytes) v = (v << 8n) | BigInt(bv);
    if (signed && bytes.length > 0 && bytes[0] >= 0x80) v -= 1n << (8n * BigInt(bytes.length));
    if (isBoolCls) return v !== 0n;
    return v >= -9007199254740991n && v <= 9007199254740991n ? Number(v) : v;
}

// A.4-U (requirements 3.4a, D-S4a/D-L3/D-L3g): complex(str) = T-NUM, then _Py_string_to_number_with_underscores
// (a `_` only between digits: "could not convert string to complex: %R"), then complex_from_string_inner on the
// ASCII text: Py_ISSPACE (ASCII) strip, an optional ( ... ), <float> | <float>j | <float><signed-float>j | <sign>j | j,
// each <float> the float() grammar incl. inf/infinity/nan; any other failure "complex() arg is a malformed string".
const __PY_FLOAT_PREFIX = /[+-]?(?:(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?|[iI][nN][fF](?:[iI][nN][iI][tT][yY])?|[nN][aA][nN])/y;
function __pyFloatPrefix(t, i) {
    __PY_FLOAT_PREFIX.lastIndex = i;
    const m = __PY_FLOAT_PREFIX.exec(t);
    if (m === null) return null;
    const txt = m[0];
    const body = txt[0] === "+" || txt[0] === "-" ? __pyFnCall(__pyExcHost(txt.slice), txt, 1) : txt;
    const c = __pyFnCall(__pyExcHost(body.charCodeAt), body, 0) | 0x20;
    let v;
    if (c === 0x69) v = Infinity;                  // inf / infinity
    else if (c === 0x6E) v = __cPyNaN;             // nan: pystrtod.c:_Py_parse_inf_or_nan's fabs(Py_NAN)
    else v = Number(body);
    return { v: txt[0] === "-" ? __xNeg(v) : v, end: i + txt.length }; // (a leading `-` negates a NaN too)
}
function __pyComplexFromStr(src) {
    const malformed = () => new ValueError("complex() arg is a malformed string");
    let t = __ucdTransformNumeric(src);
    if (__pyFnCall(__pyExcHost(t.indexOf), t, "_") !== -1) {
        let out = "", prev = "";
        for (const ch of t) {
            const dig = (c) => c >= "0" && c <= "9";
            if (ch === "_") {
                if (!dig(prev)) throw new ValueError(`could not convert string to complex: ${pyRepr(src)}`);
            } else {
                if (prev === "_" && !dig(ch)) throw new ValueError(`could not convert string to complex: ${pyRepr(src)}`);
                out += ch;
            }
            prev = ch;
        }
        if (prev === "_") throw new ValueError(`could not convert string to complex: ${pyRepr(src)}`);
        t = out;
    }
    const sp = (c) => c === " " || c === "\t" || c === "\n" || c === "\v" || c === "\f" || c === "\r";
    const n = t.length;
    let i = 0;
    while (i < n && sp(t[i])) i++;
    let bracket = false;
    if (t[i] === "(") {
        bracket = true;
        i++;
        while (i < n && sp(t[i])) i++;
    }
    let x = 0, y = 0;
    const f = __pyFloatPrefix(t, i);
    if (f !== null) {
        i = f.end;
        if (t[i] === "+" || t[i] === "-") {
            x = f.v;
            const g = __pyFloatPrefix(t, i);
            if (g !== null) {
                y = g.v;
                i = g.end;
            } else {
                y = t[i] === "+" ? 1 : -1;
                i++;
            }
            if (t[i] !== "j" && t[i] !== "J") throw malformed();
            i++;
        } else if (t[i] === "j" || t[i] === "J") {
            i++;
            y = f.v;
        } else {
            x = f.v;
        }
    } else {
        if (t[i] === "+" || t[i] === "-") {
            y = t[i] === "+" ? 1 : -1;
            i++;
        } else {
            y = 1;
        }
        if (t[i] !== "j" && t[i] !== "J") throw malformed();
        i++;
    }
    while (i < n && sp(t[i])) i++;
    if (bracket) {
        if (t[i] !== ")") throw malformed();
        i++;
        while (i < n && sp(t[i])) i++;
    }
    if (i !== n) throw malformed();
    return new PyComplex(x, y);
}

// autotester callable_test/complex_numbers: the BUILTIN `complex()`
// constructor — zero-arg, one numeric/complex arg, the two-arg form
// (complex(a, b) = a + b*1j, either possibly complex), and the common
// string forms CPython accepts ('2j', '1+2j', '-j', '(1.5-3j)', 'inf+nanj').
// 609c: `complex` is the builtin TYPE object (a class statement may subclass it; its value reprs
// `<class 'complex'>`, `isinstance(z, complex)` holds). Stamped at its declaration (hoisted).
// r2 NB6: THE complex() argument protocol, CPython 3.14's complex_new: the REAL argument -- a str
// (a str subclass instance too) is parsed; else the TYPE's `__complex__` (which must return a
// complex); else a complex is its storage; else a float (a float subclass instance too) is its
// storage; else the TYPE's `__float__` (an int / int subclass / user class), else `__index__`
// (PyNumber_Float). The IMAG argument: a complex is its storage, a str is a TypeError, anything
// else is `float(x)` (PyNumber_Float: a float subclass's `__float__` override counts). Each part
// raises CPython's TypeError when it has none of these.
function __pyIsComplexVal(v) {
    return v !== null && typeof v === "object" && (v instanceof PyComplex || v.__pycomplex__ === true);
}
// #530 r3: THE complex() argument protocol, ported from CPython 3.14's complexobject.c, on THE type
// slots (__pyTypeSlot: a slot set to None is present and raises when called, never skipped):
//   * try_complex_special_method -- the TYPE's `__complex__` slot; its result must be a complex (a
//     complex subclass is CPython's DeprecationWarning arm, taken silently), else
//     "__complex__ returned non-complex (type R)";
//   * one argument (actual_complex_new): a str (or str subclass) is parsed; else `__complex__`; else
//     a complex is its storage; else a value with a `__float__` or `__index__` slot is
//     PyFloat_AsDouble (__pyAsDouble: a float subclass's STORAGE, the float-result check);
//   * two arguments (complex_new_impl): the real part as above but never parsed, converted by
//     PyNumber_Float (pyFloat: a float subclass's override counts); the imag part a complex, else
//     PyNumber_Float; a str is NOT special-cased (`str` has no slot: TypeError; a str subclass
//     defining `__float__` / `__index__` converts through it);
//   * complex.from_number (PyComplex_AsCComplex): a complex (subclass) is its storage; else
//     `__complex__`; else PyFloat_AsDouble -- a str (subclass) is NEVER parsed (a str subclass with
//     `__float__` converts through it).
function __pyComplexSpecial(v) {
    const c = __pyTypeSlot(v, "__complex__");
    if (c === undefined) return undefined;
    const r = __pySlotCall(v, c);
    if (!__pyIsComplexVal(r)) throw new TypeError_(`__complex__ returned non-complex (type ${__pyTypeName(r)})`);
    return new PyComplex(r.real, r.imag);
}
/** nb_float || nb_index present (a number value included): the real-number test of complex(). */
function __pyHasRealConv(v) {
    const t = typeof v;
    if (t === "number" || t === "bigint" || t === "boolean") return true;
    if (v === null || v === undefined) return false;
    if (v.__pyfloat__ === true || v[__PY_SUBKIND] === "float") return true;
    return __pyTypeSlot(v, "__float__") !== undefined || __pyIndexCheck(v);
}
function __pyComplexReal(v, two) {
    // (two arguments: a str is not special-cased -- only the slots decide; `str` itself has none)
    const sp = __pyComplexSpecial(v);
    if (sp !== undefined) return sp;
    if (__pyIsComplexVal(v)) return new PyComplex(v.real, v.imag);
    if (typeof v === "number") return new PyComplex(v, 0);
    if (!__pyHasRealConv(v)) {
        throw new TypeError_(two ? `complex() argument 'real' must be a real number, not ${__pyTypeName(v)}`
            : `complex() argument must be a string or a number, not ${__pyTypeName(v)}`);
    }
    return new PyComplex(two ? Number(pyFloat(v)) : __pyAsDouble(v), 0);
}
function __pyComplexImag(v) {
    if (__pyIsComplexVal(v)) return new PyComplex(v.real, v.imag);
    if (typeof v === "number") return new PyComplex(v, 0);
    if (!__pyHasRealConv(v)) {
        throw new TypeError_(`complex() argument 'imag' must be a real number, not ${__pyTypeName(v)}`);
    }
    return new PyComplex(Number(pyFloat(v)), 0);
}
/** #530 r3: THE complex.from_number conversion (PyComplex_AsCComplex). */
export function __pyComplexFromNumber(x) {
    if (__pyIsComplexVal(x)) return new PyComplex(x.real, x.imag);
    const sp = x !== null && x !== undefined ? __pyComplexSpecial(x) : undefined;
    if (sp !== undefined) return sp;
    return new PyComplex(__pyAsDouble(x), 0);
}
// port: complexobject.c:complex_new_impl's combination of the two converted arguments: `cr.real -= ci.imag` when the
// imag argument is a complex, `ci.real += cr.imag` when the real argument is (the left operand first)
function __cNew2(a, b, ac, bc) {
    // check once, then main's code: finite parts combine by the long-standing expression
    if (a.real - a.real + (a.imag - a.imag) + (b.real - b.real) + (b.imag - b.imag) === 0) {
        return new PyComplex(bc ? a.real - b.imag : a.real, ac ? b.real + a.imag : b.real);
    }
    return new PyComplex(bc ? __xSub(Number(a.real), Number(b.imag)) : a.real, ac ? __xAdd(Number(b.real), Number(a.imag)) : b.real);
}
export function pyComplexOf(re, im) {
    const n = arguments.length;
    // (the plain-number forms: one check, the r1 cost; every other argument takes the protocol)
    if (typeof re === "number" && (n === 1 || (n === 2 && typeof im === "number"))) return new PyComplex(re, n === 1 ? 0 : im);
    if (n > 0 && __pyIsKw(arguments[n - 1])) {
        // r2 NB6 sibling: `complex(real=…, imag=…)` -- the clinic signature (real=0, imag=<unset>);
        // a keyword `real` is never parsed as a string
        const kw = arguments[n - 1];
        const ks = Object.keys(kw);
        if (n - 1 + ks.length > 2) throw new TypeError_(`complex() takes at most 2 arguments (${n - 1 + ks.length} given)`);
        let r = n > 1 ? re : undefined, i = n > 2 ? im : undefined;
        for (const k of ks) {
            if (k === "real" && n === 1) r = kw[k];
            else if (k === "imag" && n <= 2) i = kw[k];
            else if (k === "real" || k === "imag") throw new TypeError_(`argument for complex() given by name ('${k}') and position (${k === "real" ? 1 : 2})`);
            else throw new TypeError_(`complex() got an unexpected keyword argument '${k}'`);
        }
        if (r === undefined) r = 0;
        if (n === 1 && Object.prototype.hasOwnProperty.call(kw, "real") && __pyStrData(r) !== undefined) {
            throw new TypeError_(`complex() argument 'real' must be a real number, not ${__pyTypeName(r)}`);
        }
        return i === undefined ? pyComplexOf(r) : pyComplexOf(r, i);
    }
    if (n > 2) throw new TypeError_(`complex() takes at most 2 arguments (${n} given)`);
    if (re === undefined) return new PyComplex(0, 0);
    // J2a r4 (identity): `complex(z)` for an exact complex is z itself (complex_new_impl's
    // PyComplex_CheckExact(r) && i == NULL arm)
    if (im === undefined && __pyIsExactComplex(re)) return re;
    if (im === undefined) { const s = __pyStrData(re); if (s !== undefined) re = s; } // a str subclass instance is parsed
    if (typeof re === "string" && im === undefined) {
        return __pyComplexFromStr(re);
    }
    const a = __pyComplexReal(re, im !== undefined);
    if (im === undefined) return a;
    const b = __pyComplexImag(im);
    // complex(a, b) = a + b*1j -- CPython combines a part only when it IS complex, so a real
    // imag's sign survives (`complex(0.0, -0.0)` is `-0j`)
    const ac = __pyIsComplexVal(re) || __pyTypeSlot(re, "__complex__") !== undefined, bc = __pyIsComplexVal(im);
    return __cNew2(a, b, ac, bc);
}
__PY_STAMP_operators.own(pyComplexOf).__pytype__ = true;
__PY_STAMP_operators.own(pyComplexOf).__name__ = "complex";
Object.defineProperty(pyComplexOf, "name", { value: "complex", configurable: true });
__pySubInstallUnbound(pyComplexOf, "complex"); // 609c I4
__pyInstallTypeAttrs(pyComplexOf, "complex"); // #530 r2: real / imag, member descriptors
// #530 r3: `complex.from_number` -- a classmethod through THE table authority (runtime.js __pyCmImpl,
// the conversion __pyComplexFromNumber above).
__pyDefClassmeth(pyComplexOf, "from_number", "complex");

//# sourceMappingURL=operators.js.map
