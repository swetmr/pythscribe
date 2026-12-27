// PythScribe stdlib — Python `bisect` (binary search on a sorted list).
// Comparisons go through pyLt so tuple/custom keys order like CPython.
//
// #529: full CPython 3.14 signatures —
//   bisect_left(a, x, lo=0, hi=len(a), *, key=None)   (bisect_right likewise)
//   insort_left(a, x, lo=0, hi=len(a), *, key=None)   (insort_right likewise)
// `key=None` is the identity (the old code had no keyword support at all:
// `bisect_left(a, x, key=None)` bound the kwargs bag to `lo` and silently
// RETURNED it). With a key, `bisect_*` compares `x` against `key(a[i])` (x is
// NOT keyed), while `insort_*` keys `x` too — exactly CPython's contract.
// `lo` < 0 raises ValueError("lo must be non-negative"); `hi` None/-1 means
// len(a); lo/hi go through the index protocol (a float raises TypeError).
// `insort_*` return None (the old code returned the list).
import { __pyExcHost, __pyFnCall } from "../runtime.js"; // THE Python-call authority

import { pyLt, __pyAsIndexInt } from "../operators.js";
import {
    pyLen, pyGetItem, TypeError as TypeError_, ValueError, AttributeError, __pyTypeName, __pyImmutableSeq,
} from "../runtime.js";

function __bisectArgs(fname, args) {
    let kw = null;
    const last = args.length > 2 ? args[args.length - 1] : undefined;
    if (last !== null && typeof last === "object" && !(last instanceof Map)
        && (Object.getPrototypeOf(last) === Object.prototype || Object.getPrototypeOf(last) === null)) {
        kw = last;
        args = __pyFnCall(__pyExcHost(args.slice), args, 0, -1);
    }
    const names = ["a", "x", "lo", "hi"];
    if (args.length > 4) {
        throw new TypeError_(`${fname}() takes at most 4 positional arguments (${args.length} given)`);
    }
    const out = { key: null };
    names.forEach((nm, k) => { if (k < args.length) out[nm] = args[k]; });
    if (kw !== null) {
        for (const k of Object.keys(kw)) {
            const idx = names.indexOf(k);
            if (idx < 0 && k !== "key") {
                throw new TypeError_(`${fname}() got an unexpected keyword argument '${k}'`);
            }
            if (idx >= 0 && idx < args.length) {
                throw new TypeError_(`argument for ${fname}() given by name ('${k}') and position (${idx + 1})`);
            }
            out[k] = kw[k];
        }
    }
    for (const req of ["a", "x"]) {
        if (!(req in out)) {
            throw new TypeError_(`${fname}() missing required argument '${req}' (pos ${req === "a" ? 1 : 2})`);
        }
    }
    let lo = out.lo === undefined ? 0 : Number(__pyAsIndexInt(out.lo));
    if (lo < 0) throw new ValueError("lo must be non-negative");
    let hi = out.hi === undefined || out.hi === null ? -1 : Number(__pyAsIndexInt(out.hi));
    if (hi === -1) hi = pyLen(out.a);
    const key = out.key === undefined ? null : out.key;
    return { a: out.a, x: out.x, lo, hi, key };
}

function __right(a, x, lo, hi, key) {
    while (lo < hi) {
        const mid = Math.floor((lo + hi) / 2);
        const v = pyGetItem(a, mid);
        if (pyLt(x, key === null ? v : __pyExcHost(key)(v))) hi = mid;
        else lo = mid + 1;
    }
    return lo;
}

function __left(a, x, lo, hi, key) {
    while (lo < hi) {
        const mid = Math.floor((lo + hi) / 2);
        const v = pyGetItem(a, mid);
        if (pyLt(key === null ? v : __pyExcHost(key)(v), x)) lo = mid + 1;
        else hi = mid;
    }
    return lo;
}

export function bisect_right(...args) {
    const { a, x, lo, hi, key } = __bisectArgs("bisect_right", args);
    return __right(a, x, lo, hi, key);
}

export function bisect_left(...args) {
    const { a, x, lo, hi, key } = __bisectArgs("bisect_left", args);
    return __left(a, x, lo, hi, key);
}

// `a.insert(i, x)` exactly as CPython's insort does: a list splices; a tuple
// (an Array carrying __pytuple__), a str or any receiver without `insert`
// raises CPython's AttributeError (review r1 S2: a tuple was silently mutated).
function __insert(a, i, x) {
    if (Array.isArray(a) && !__pyImmutableSeq(a)) { // A.11 R19 r1
        a.splice(i, 0, x);
        return;
    }
    if (!Array.isArray(a) && a !== null && a !== undefined && typeof a.insert === "function") {
        __pyFnCall(__pyExcHost(a.insert), a, i, x);
        return;
    }
    throw new AttributeError(`'${__pyTypeName(a)}' object has no attribute 'insert'`);
}

export function insort_right(...args) {
    const { a, x, lo, hi, key } = __bisectArgs("insort_right", args);
    __insert(a, __right(a, key === null ? x : __pyExcHost(key)(x), lo, hi, key), x);
    return null;
}

export function insort_left(...args) {
    const { a, x, lo, hi, key } = __bisectArgs("insort_left", args);
    __insert(a, __left(a, key === null ? x : __pyExcHost(key)(x), lo, hi, key), x);
    return null;
}

// Aliases (Python exposes both `bisect`/`bisect_right` and `insort`/`insort_right`).
export const bisect = bisect_right;
export const insort = insort_right;

// #490/#513 (R1.8): stamp every export — and its exported classes' methods —
// with its binding gate: a CPython signature (keywords bind through the ONE
// binder), a keyword-consumer flag, or nothing (keywords are LOUD, #513).
// The module's OWN namespace is walked, so a new export is stamped too.
import * as __pyStdlibSelf from "./bisect.js";
import { __pyStdlibStamp } from "../runtime.js";
__pyStdlibStamp("bisect", __pyStdlibSelf, {}, ["bisect_right", "bisect_left", "insort_right", "insort_left", "bisect", "insort"]);

//# sourceMappingURL=bisect.js.map
