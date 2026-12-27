// PythScribe stdlib — a minimal Python `sys` (the parts that make sense on an
// AOT/edge target). Platform/runtime-introspection members (getsizeof,
// getrefcount, settrace, ...) are intentionally omitted — they have no
// meaningful edge-runtime equivalent.
import { __pyExcHost, __pyFnCall } from "../runtime.js"; // THE Python-call authority
import { __pyRealmOwn } from "../runtime.js"; // the copy's own realm-wide slots (runtime.js `__pyRealmSlot`)

import { TypeError as TypeError_, ValueError, OverflowError, __pyTypeName, __pyExcInfo, __pyExcCurrent, SystemExit, __pyUnbox, __pyListCopy } from "../runtime.js";
import { __pyF } from "../operators.js";

/** `sys.exit([code])` — raises SystemExit (A.11 cheap batch, #538); at top level
 *  the runtime's exit hook turns it into CPython's process status. */
// the creation stamp shared by every runtime copy (runtime.js `__pyMade`)
export const __PY_STAMP_sys = ((k, make) => { const g = globalThis, v = g[k]; if (v !== undefined && v !== null) return v; const s = make(); try { g[k] = s; } catch { /* a global that takes no new property (non-extensible, sealed, frozen, the key read-only): this module keeps its own */ } return s; })(Symbol.for("pyths.made.stamp"), () => { // <pyths-made-stamp>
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
export function exit(code = null) {
    if (arguments.length > 1) throw new TypeError_(`exit expected at most 1 argument, got ${arguments.length}`);
    throw code === null ? new SystemExit() : new SystemExit(code);
}
import { pyRepr as __pyRepr, __INT_MAX_STR_DIGITS } from "../operators.js";

// I6 (spec 15-10-26-lib-bigint-completion): the int<->str digit limit, THE one cell
// (operators.js `__INT_MAX_STR_DIGITS`). `set_` changes both directions at once.
export function get_int_max_str_digits() {
    if (arguments.length > 0) {
        throw new TypeError_(`sys.get_int_max_str_digits() takes no arguments (${arguments.length} given)`);
    }
    return __INT_MAX_STR_DIGITS.v;
}
export function set_int_max_str_digits(maxdigits) {
    if (arguments.length !== 1) {
        throw new TypeError_(arguments.length === 0
            ? "set_int_max_str_digits() missing required argument 'maxdigits' (pos 1)"
            : `set_int_max_str_digits() takes at most 1 argument (${arguments.length} given)`);
    }
    let v = __pyUnbox(maxdigits); // 609c: an int subclass instance is an int (PyNumber_Index)
    if (typeof v === "boolean") v = v ? 1 : 0;
    if (typeof v === "bigint") {
        if (v > 2147483647n || v < -2147483648n) throw new OverflowError("Python int too large to convert to C int");
        v = Number(v);
    }
    if (typeof v !== "number" || !Number.isInteger(v)) {
        throw new TypeError_(`'${__pyTypeName(maxdigits)}' object cannot be interpreted as an integer`);
    }
    if (v > 2147483647 || v < -2147483648) throw new OverflowError("Python int too large to convert to C int");
    if (v !== 0 && v < 640) throw new ValueError("maxdigits must be >= 640 or 0 for unlimited");
    __INT_MAX_STR_DIGITS.v = v;
    return null;
}
// `sys.int_info`: CPython's struct sequence (review r1 S2) -- a tuple (index, len, ==, iteration,
// unpacking) whose fields also read by attribute and whose repr/str names them:
// `sys.int_info(bits_per_digit=30, sizeof_digit=4, ...)`.
function __structSeq(name, fields, values) {
    const t = __PY_STAMP_sys.fresh(__pyListCopy(values)); // a new tuple (`PyStructSequence_New`)
    const hide = (k, v) => Object.defineProperty(t, k, { value: v, enumerable: false });
    hide("__pytuple__", true);
    fields.forEach((f, i) => hide(f, values[i]));
    // (CPython's structseq type attributes, listed by dir() like the fields)
    hide("n_fields", fields.length);
    hide("n_sequence_fields", fields.length);
    hide("n_unnamed_fields", 0);
    const repr = () => `${name}(${fields.map((f, i) => `${f}=${__pyRepr(values[i])}`).join(", ")})`;
    hide("__repr__", repr);
    hide("__str__", repr);
    return Object.freeze(t);
}
export const int_info = __structSeq("sys.int_info",
    ["bits_per_digit", "sizeof_digit", "default_max_str_digits", "str_digits_check_threshold"], [30, 4, 4300, 640]);

// A.11 R22: the module surface a program introspects — `sys.__name__`,
// `sys.path` / `sys.argv` (lists), `sys.byteorder`, `sys.maxsize` (an exact
// int: 2**63 - 1 is beyond the safe Number range, so it is a BigInt like every
// other large PythScribe int — `sys.maxsize + 1` then raises CPython's
// "cannot fit 'int' into an index-sized integer" as an index), and
// `sys.implementation` (honestly `pythscribe`, never a claim to be cpython).
export const __name__ = "sys";
// A.11 (#545): the exception being handled -- `(type, value, traceback)` /
// the value, `(None, None, None)` / None outside any handler.
export function exc_info() { return __pyExcInfo(); }
export function exception() { return __pyExcCurrent(); }
export const maxsize = 9223372036854775807n;
export const maxsize_big = 9223372036854775807n;
// `max` is a whole-valued double, so it goes through the float box authority (an unboxed one would read as an int).
export const float_info = __PY_STAMP_sys.fresh({ max: __pyF(Number.MAX_VALUE), min: Number.MIN_VALUE, epsilon: Number.EPSILON });
// A.11 batch-2 r1 S1: the LANGUAGE level is the one the CPython oracle pins
// (3.14 — see docs/python-oracle-policy.md); `version_info` below agrees.
export const version = "3.14.0 (PythScribe)";
export const byteorder = "little";
// `sys.path` and `sys.argv` are lists the module creates (`Python/sysmodule.c:_PySys_UpdateConfig` ->
// `_PyWideStringList_AsList` -> `PyList_New`), so each carries the creation stamp
export const path = __PY_STAMP_sys.fresh([]);
export const argv = __PY_STAMP_sys.fresh(typeof process !== "undefined" && Array.isArray(process.argv) ? __pyListCopy(process.argv, 1) : []);
// `sys.implementation` is a namespace object (CPython: `namespace(name='cpython',
// cache_tag=..., version=sys.version_info(...), ...)`), read by attribute.
class __PyNamespace {
    #pymade = __PY_STAMP_sys.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)
    static __name__ = "SimpleNamespace";
    static { __PY_STAMP_sys.own(this); } // the creation stamp of the class object (`type_new`)
    constructor(fields) { Object.assign(this, fields); }
    __repr__() {
        const parts = Object.keys(this).map((k) => `${k}=${__pyRepr(this[k])}`);
        return `namespace(${parts.join(", ")})`;
    }
    __str__() { return __pyFnCall(__pyExcHost(this.__repr__), this); }
}
// The LANGUAGE version this runtime implements (consistent with `sys.version`), not the
// implementation release (that is `sys.implementation.version`).
const __version_info = [3, 14, 0, "final", 0];
Object.defineProperty(__PY_STAMP_sys.own(__version_info), "__pytuple__", { value: true, enumerable: false });
export const version_info = __version_info;
const __impl_version = [0, 2, 10, "final", 0];
Object.defineProperty(__PY_STAMP_sys.own(__impl_version), "__pytuple__", { value: true, enumerable: false });
export const implementation = new __PyNamespace({ name: "pythscribe", cache_tag: null, version: __impl_version, hexversion: 0x00020A00 });

/** `sys.intern(s)` — strings are immutable values here; identity is the string. */
export function intern(s) {
    if (typeof s !== "string") {
        throw new TypeError_(`intern() argument must be str, not ${__pyTypeName(s)}`);
    }
    return s;
}

// A.11 R18: the standard streams are `_io.TextIOWrapper` objects (CPython's
// repr `<_io.TextIOWrapper name='<stdout>' mode='w' encoding='utf-8'>`);
// `write` goes to the host stream when one exists.
class TextIOWrapper {
    #pymade = __PY_STAMP_sys.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)
    // S3: CPython's `type(sys.stdout).__name__` is 'TextIOWrapper' with
    // `__module__` '_io' (the class repr qualifies: `<class '_io.TextIOWrapper'>`).
    static __name__ = "TextIOWrapper";
    static { __PY_STAMP_sys.own(this); } // the creation stamp of the class object (`type_new`)
    static __module__ = "_io";
    constructor(name, mode, fd) {
        this.name = name;
        this.mode = mode;
        this.encoding = "utf-8";
        this._fd = fd;
    }
    write(s) {
        const text = typeof s === "string" ? s : String(s);
        if (typeof process !== "undefined" && this._fd === 1 && process.stdout) process.stdout.write(text);
        else if (typeof process !== "undefined" && this._fd === 2 && process.stderr) process.stderr.write(text);
        return [...text].length;
    }
    flush() { return null; }
    fileno() { return this._fd; }
    isatty() { return false; }
    readable() { return this._fd === 0; }
    writable() { return this._fd !== 0; }
    __repr__() { return `<_io.TextIOWrapper name='${this.name}' mode='${this.mode}' encoding='${this.encoding}'>`; }
    __str__() { return __pyFnCall(__pyExcHost(this.__repr__), this); }
}
export const stdin = new TextIOWrapper("<stdin>", "r", 0);
export const stdout = new TextIOWrapper("<stdout>", "w", 1);
export const stderr = new TextIOWrapper("<stderr>", "w", 2);
// `print(..., file=sys.stdout / sys.stderr)` writes these two to the host stream directly (runtime.js `pyPrintKw`)
__pyRealmOwn(Symbol.for("pyths.std.streams"), ((k, make) => { const g = globalThis, v = g[k]; if (v !== undefined && v !== null) return v; const s = make(); try { g[k] = s; } catch { /* a global that takes no new property (non-extensible, sealed, frozen, the key read-only): this module keeps its own */ } return s; })(Symbol.for("pyths.std.streams"), () => (new WeakMap())).set(stdout, 1).set(stderr, 2));

// #490/#513 (R1.8): stamp every export — and its exported classes' methods —
// with its binding gate: a CPython signature (keywords bind through the ONE
// binder), a keyword-consumer flag, or nothing (keywords are LOUD, #513).
// The module's OWN namespace is walked, so a new export is stamped too.
import * as __pyStdlibSelf from "./sys.js";
import { __pyStdlibStamp } from "../runtime.js";
__pyStdlibStamp("sys", __pyStdlibSelf, {}, []);

//# sourceMappingURL=sys.js.map
