// PythScribe Runtime — Type classes
// Implements Python-compatible container types.
import { __pyExcHost, __pyFnCall } from "./runtime.js"; // THE Python-call authority

import { __lincRegisterBuiltins } from "./linc_table.js";
import { __pyOwnKeys, __pyBytesKind, __pySubBool, __pyBoolResult, __pyLenResult, __pyIsDict, pyForIter } from "./runtime.js"; // r6: symbol-aware dict emptiness; bytes authority; 609c; jsc1 R1 slot results

/**
 * Python truthiness check.
 * Empty containers, 0, null, undefined, empty string, false → falsy.
 */
// the creation stamp shared by every runtime copy (runtime.js `__pyMade`)
export const __PY_STAMP_types = ((k, make) => { const g = globalThis, v = g[k]; if (v !== undefined && v !== null) return v; const s = make(); try { g[k] = s; } catch { /* a global that takes no new property (non-extensible, sealed, frozen, the key read-only): this module keeps its own */ } return s; })(Symbol.for("pyths.made.stamp"), () => { // <pyths-made-stamp>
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
export function pyBool(x) {
    if (x == null) return false;
    if (typeof x === "boolean") return x;
    if (typeof x === "number") return x !== 0;
    if (typeof x === "string") return x.length > 0;
    // 609c (c): a builtin-subclass instance's `__bool__` / `__len__` override (one brand read)
    if (Array.isArray(x)) return x.__pysub__ === undefined ? x.length > 0 : __pySubBool(x, x.length);
    if (x instanceof Set || x instanceof Map) return x.__pysub__ === undefined ? x.size > 0 : __pySubBool(x, x.size);
    // #575 (C3): the __pyfloat__ BRAND is the one float-box authority — a
    // brand-only box (the js+wasm glue's __PyFloatW) has no __bool__, so the
    // dunder arm below would make 0.0/-0.0 truthy. float_bool: v != 0 (NaN
    // is truthy, as in CPython).
    if (x.__pyfloat__ === true) return __pyFnCall(__pyExcHost(x.valueOf), x) !== 0;
    // #457: bytes/bytearray truthiness is emptiness — routed through the
    // bytes dispatch authority (bool(b"") is False, like CPython).
    if (__pyBytesKind(x) !== null) return x.__pysub__ === undefined ? x.length > 0 : __pySubBool(x, x.length);
    // r1: a type / class / function is truthy (its TYPE has no `__bool__` / `__len__`; the
    // object's own attributes -- a type's unbound methods -- are never the implicit protocol)
    if (typeof x === "function") return true;
    // jsc1 R1 (#572): a BRANDED plain-object dict's keys are data -- never its `__bool__` / `__len__` slot
    if (__pyIsDict(x)) return __pyOwnKeys(x).length > 0;
    // jsc1 R1 (#541): CPython's slot contracts -- `__bool__` must return a bool (a `1` is a
    // TypeError, not truthy), `__len__` an integer >= 0 (THE len() result rule); the old arms
    // accepted any value silently (`bool(x)` with `__bool__` returning 1 printed True).
    if (typeof x.__bool__ === "function") return __pyBoolResult(__pyFnCall(__pyExcHost(x.__bool__), x));
    if (typeof x.__len__ === "function") return __pyLenResult(__pyFnCall(__pyExcHost(x.__len__), x)) > 0;
    // Plain dict literal: `{}` is truthy in JS but falsy in Python.
    if (typeof x === "object" && Object.getPrototypeOf(x) === Object.prototype) {
        return __pyOwnKeys(x).length > 0; // r6: a symbol-only dict is truthy
    }
    return true;
}

// #348: any()/all() must consume the iterable LAZILY and short-circuit on the
// first truthy/falsy element — Python semantics. The old codegen lowered these
// to `[...iter].some/.every`, which fully materialises the iterable first: that
// breaks short-circuit side-effect ordering, loses early-exit asymptotics
// (O(n²) product on Mbpp/414 vs CPython's O(1) exit), and OOMs on large or
// unbounded generators (HumanEval/0 spreads a ~10^12-element nested-for
// generator). Mirrors the lazy pyNext/pySum treatment (the #155 pattern).
// Truthiness is Python truthiness (pyBool) — `any([[]])` is False, not JS's
// truthy empty array.
export function pyAny(iterable) {
    // CPython builtin_any: PyObject_GetIter of the argument (a dict iterates its keys) -- THE iteration authority
    for (const item of pyForIter(iterable)) {
        if (pyBool(item)) return true;
    }
    return false;
}
__lincRegisterBuiltins(() => ({ any: pyAny })); // the builtin NAME's function object
export function pyAll(iterable) {
    // CPython builtin_all: PyObject_GetIter of the argument (a dict iterates its keys) -- THE iteration authority
    for (const item of pyForIter(iterable)) {
        if (!pyBool(item)) return false;
    }
    return true;
}
__lincRegisterBuiltins(() => ({ all: pyAll })); // the builtin NAME's function object

// #273: Python `and`/`or` short-circuit on PYTHON truthiness and return the
// deciding OPERAND (not a coerced bool). Raw JS `a && b` diverges when `a` is
// Python-falsy but JS-truthy — an empty list/dict/set/deque or any `__len__`/
// `__bool__` object (`while stack and stack[-1]: ...` would evaluate `stack[-1]`
// on an empty stack). The right operand is a thunk so it stays lazily evaluated.
// A.11 C10 r1-B2: the compiler no longer emits these for `and`/`or` — a
// value-position BoolOp lowers INLINE to a temp jump form
// (`(pyBool($bo = a) && pyBool($bo = b) ? c : $bo)`, see
// `emit_boolop_value` in crates/pyths_codegen_js/src/emit.rs), which tests
// each operand exactly once at ~2 ns/op (the thunk forms cost 10–160 ns/op and
// a thunk cannot hold `await`/`yield`). They stay as public runtime API.
export function pyAnd(a, b) { return pyBool(a) ? b() : a; }
export function pyOr(a, b) { return pyBool(a) ? a : b(); }

// Python dict — Map-backed with CPython key canonicalization (#83).
// The real implementation lives in runtime.js (it needs the Python
// exception classes, which would be an import cycle from here);
// re-exported under the historical name for back-compat.
export { PyDict } from "./runtime.js";

// #297: Python set — canonicalizing Set subclass (bool/int/float hash
// identity, structural tuple membership, first-inserted-original repr).
// The real implementation lives in runtime.js (shares PyDict's __pyKey
// infrastructure); re-exported under the historical name, replacing the
// old non-canonicalizing wrapper class.
export { PySet } from "./runtime.js";

export class PyTuple {

    #pymade = __PY_STAMP_types.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)
    constructor(iterable) {
        this._items = Object.freeze([...(iterable || [])]);
    }

    __getitem__(index) {
        if (index < 0) index = this._items.length + index;
        if (index < 0 || index >= this._items.length) {
            throw new Error("IndexError: tuple index out of range");
        }
        return this._items[index];
    }

    __contains__(item) {
        return __pyFnCall(__pyExcHost(this._items.includes), this._items, item);
    }

    __len__() {
        return this._items.length;
    }

    __bool__() {
        return this._items.length > 0;
    }

    get length() {
        return this._items.length;
    }

    [Symbol.iterator]() {
        return this._items[Symbol.iterator]();
    }

    toString() {
        const items = (($r) => __pyFnCall(__pyExcHost($r.join), $r, ", "))(__pyFnCall(__pyExcHost(this._items.map), this._items, x => JSON.stringify(x)));
        return `(${items})`;
    }
}

//# sourceMappingURL=types.js.map
