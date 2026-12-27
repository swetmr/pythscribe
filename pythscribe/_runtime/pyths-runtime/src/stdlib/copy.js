// PythScribe stdlib — Python `copy` module.
//
// `copy(x)` is a shallow copy; `deepcopy(x)` recursively copies, sharing
// structure only where Python does (via a memo that also makes cyclic
// structures terminate). Primitives / strings / immutables are returned as-is.
// Tuples are arrays carrying a non-enumerable `__pytuple__` marker; it is
// preserved so a copied tuple still reports as a tuple.
import { __pyExcHost, __pyFnCall } from "../runtime.js"; // THE Python-call authority; the creation mark

// the creation stamp shared by every runtime copy (runtime.js `__pyMade`)
export const __PY_STAMP_copy = ((k, make) => { const g = globalThis, v = g[k]; if (v !== undefined && v !== null) return v; const s = make(); try { g[k] = s; } catch { /* a global that takes no new property (non-extensible, sealed, frozen, the key read-only): this module keeps its own */ } return s; })(Symbol.for("pyths.made.stamp"), () => { // <pyths-made-stamp>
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
function markTuple(src, dst) {
    if (Array.isArray(src) && src.__pytuple__) {
        Object.defineProperty(__PY_STAMP_copy.own(dst), "__pytuple__", { value: true, enumerable: false });
    }
    return dst;
}

// r1 B10: CPython's copy protocol for a Python OBJECT (a compiled-class instance, a builtin-
// subclass instance): the TYPE's `__copy__` / `__deepcopy__(memo)` first, then a user
// `__reduce_ex__(4)` / `__reduce__()` reconstructed as copy._reconstruct does, then the
// default `object.__reduce_ex__(4)` -- for a builtin subclass its base's reduction
// (`__pySubCopy`), for any other instance a new object of the same class whose `__dict__` is
// the original's (deep: deep-copied). The user hook always wins.
function __hook(x, name) {
    const m = __pyTypeMeth(x, name);
    return m !== undefined && m !== __PY_NO_HOOK[name] ? m : undefined;
}
// the runtime's own base classes define none of these, so any found is the user's
const __PY_NO_HOOK = {};
function __isPyObject(x) {
    if (x.__pysub__ !== undefined) return __pySubKind(x) !== null;
    if (x instanceof Error) return false;
    if (__pyIsCompiledInstance(x)) return true;
    // a compiled class the object model does not run through `__pyClass` (a `@dataclass`): the
    // codegen stamps its own `__qualname__` on every compiled class
    const C = x.constructor;
    return typeof C === "function" && C !== Object && Object.prototype.hasOwnProperty.call(C, "__qualname__");
}
function __objCopy(x, memo) {
    const deep = memo !== null;
    const red = __hook(x, "__reduce_ex__") ?? __hook(x, "__reduce__");
    if (red !== undefined) {
        const rv = red === __hook(x, "__reduce_ex__") ? __pyFnCall(__pyExcHost(red), x, 4) : __pyFnCall(__pyExcHost(red), x);
        return __reconstruct(x, rv, memo);
    }
    if (x.__pysub__ !== undefined) return __pySubCopy(x, memo, deepcopy);
    // object.__reduce_ex__(4): `cls.__new__(cls)`, then the state (`__getstate__()`, default the
    // instance attributes) through `__setstate__` or a `__dict__` update
    // (`cls.__new__(cls)` allocates without running a constructor: the allocation writes the creation mark,
    // CPython `Objects/typeobject.c:object_new` -> `PyType_GenericAlloc` -> `_PyObject_Init`)
    const y = __PY_STAMP_copy.own(Object.create(Object.getPrototypeOf(x)));
    if (deep) __pyFnCall(__pyExcHost(memo.set), memo, x, y);
    const gs = __hook(x, "__getstate__");
    if (gs !== undefined) {
        __setState(y, deep ? deepcopy(__pyFnCall(__pyExcHost(gs), x), memo) : __pyFnCall(__pyExcHost(gs), x));
        return y;
    }
    for (const k of Reflect.ownKeys(x)) {
        const d = Object.getOwnPropertyDescriptor(x, k);
        if (deep && d.enumerable && typeof k === "string" && "value" in d) d.value = deepcopy(d.value, memo);
        Object.defineProperty(y, k, d);
    }
    // (a frozen dataclass instance stays frozen; no other Python object is non-extensible -- the
    // bound method, test_a11_cheap's invariant, never reaches this reduction)
    if (Object.isFrozen(x)) Object.freeze(y);
    return y;
}
function __setState(y, state) {
    const ss = __hook(y, "__setstate__");
    if (ss !== undefined) { __pyFnCall(__pyExcHost(ss), y, state); return; }
    let slots = null;
    if (Array.isArray(state) && state.__pytuple__ === true && state.length === 2) { slots = state[1]; state = state[0]; }
    for (const part of [state, slots]) {
        if (part === null || part === undefined) continue;
        for (const [k, v] of __pyMappingEntries(part) ?? []) y[k] = v;
    }
}
/** copy._reconstruct(x, memo, func, args, state, listiter, dictiter). */
function __reconstruct(x, rv, memo) {
    if (typeof rv === "string") return x;
    const deep = memo !== null;
    const D = deep ? (v) => deepcopy(v, memo) : (v) => v;
    const [func, args0, state, listiter, dictiter] = rv;
    const args = deep ? D(args0) : args0;
    const y = __pyCall(func, args === null || args === undefined ? [] : [...args]);
    if (deep) __pyFnCall(__pyExcHost(memo.set), memo, x, y);
    if (state !== null && state !== undefined) __setState(y, D(state));
    if (listiter !== null && listiter !== undefined) for (const v of pyForIter(listiter)) pyAppend(y, D(v));
    if (dictiter !== null && dictiter !== undefined) {
        for (const kv of pyForIter(dictiter)) pySetItem(y, D(kv[0]), D(kv[1]));
    }
    return y;
}

export function copy(x) {
    if (x !== null && typeof x === "object" && __isPyObject(x)) {
        const c = __hook(x, "__copy__");
        return c !== undefined ? __pyFnCall(__pyExcHost(c), x) : __objCopy(x, null);
    }
    // #490s r1: CPython returns an immutable tuple / frozenset ITSELF; every
    // mutable builtin container copies through THE method twin (pyCopy) —
    // insertion order for array-index dict keys (`{ ...x }` re-enumerated in
    // JS order), the PyDict / PySet class (canonical keys), and a Counter /
    // OrderedDict / defaultdict's own copy(). V5: the plain dict (the common
    // case) is tested first; the dispatch is unchanged.
    if (x === null || typeof x !== "object") return x;
    if (Object.getPrototypeOf(x) === Object.prototype) {
        // V5 pass 2: the plain-object arm of pyCopy$0, taken directly (the
        // prototype is already known): a Python dict (no callable `copy`,
        // or branded) is THE plain-dict copy; a JS-interop object's own
        // copy() is the twin's miss on the SAME member read.
        const m = x.copy;
        return typeof m !== "function" || __pyIsDict(x) ? __pyDictCopy(x) : __pyMethMissM0(pyCopy, "copy", x, m);
    }
    if (Array.isArray(x)) return x.__pytuple__ ? x : pyCopy$0(x);
    if (x instanceof Set) return x.__pyfrozen__ === true ? x : pyCopy$0(x);
    if (x instanceof Map) return pyCopy$0(x);
    return x;
}

export function deepcopy(x, memo) {
    // Lib/copy.py::deepcopy reads `memo.get(id(x))` before anything else: a memo other than None must have `get`
    // (a dict; the runtime keeps its own identity map, a user dict's contents are not ids of this runtime)
    // (an atomic value -- None, a number, str, a function, a float / complex box -- returns before the memo is read)
    if (x === null || typeof x !== "object" || x.__pyfloat__ === true || x.__pycomplex__ === true) return x;
    // (the runtime's own memo is a plain host Map; a user dict -- of any runtime copy -- is not)
    if (memo !== undefined && memo !== null && !(memo instanceof Map && Object.getPrototypeOf(memo) === Map.prototype)) {
        // a user dict: the memo's keys are CPython ids, which this runtime does not have; it keeps its own map
        if (memo instanceof Map || (typeof memo === "object" && Object.getPrototypeOf(memo) === Object.prototype)) memo = undefined;
        else if (__pyTypeName(memo) !== "dict") throw new AttributeError(`'${__pyTypeName(memo)}' object has no attribute 'get'`);
    }
    memo = memo || new Map();
    if (__pyFnCall(__pyExcHost(memo.has), memo, x)) return __pyFnCall(__pyExcHost(memo.get), memo, x);
    if (__isPyObject(x)) { // r1 B10: the copy protocol (the user hook wins)
        const c = __hook(x, "__deepcopy__");
        if (c !== undefined) {
            const y = __pyFnCall(__pyExcHost(c), x, memo);
            __pyFnCall(__pyExcHost(memo.set), memo, x, y);
            return y;
        }
        return __objCopy(x, memo);
    }
    if (Array.isArray(x)) {
        const r = __PY_STAMP_copy.own([]); // the new list / tuple (`Lib/copy.py:_deepcopy_list` -> `PyList_New`)
        markTuple(x, r);
        __pyFnCall(__pyExcHost(memo.set), memo, x, r);
        for (const v of x) r.push(deepcopy(v, memo));
        return r;
    }
    if (x instanceof Set) {
        const r = __PY_STAMP_copy.own(new Set()); // the new set
        __pyFnCall(__pyExcHost(memo.set), memo, x, r);
        for (const v of x) r.add(deepcopy(v, memo));
        return r;
    }
    if (x instanceof Map) {
        // (backlog HIGH, fixed with r1 B10: a Map-backed dict deep-copies its ENTRIES -- its default
        // iterator yields keys -- into the runtime's dict class, so tuple / object keys keep THE key
        // authority; it used to destructure each key as a [key, value] pair)
        const r = new PyDict();
        __pyFnCall(__pyExcHost(memo.set), memo, x, r);
        for (const [k, v] of x.entries()) r.set(deepcopy(k, memo), deepcopy(v, memo));
        return r;
    }
    if (Object.getPrototypeOf(x) === Object.prototype) {
        const r = __pyNewDict();
        __pyFnCall(__pyExcHost(memo.set), memo, x, r);
        // #490s R-D + U-1b: THE mapped plain-dict copy (insertion order,
        // proto-safe, branded iff a callable lands under a brand key).
        return __pyDictFill(x, r, deepcopy, memo);
    }
    // Exotic (JS interop) objects: passthrough (a Python object took the protocol above).
    return x;
}

// #490/#513 (R1.8): stamp every export — and its exported classes' methods —
// with its binding gate: a CPython signature (keywords bind through the ONE
// binder), a keyword-consumer flag, or nothing (keywords are LOUD, #513).
// The module's OWN namespace is walked, so a new export is stamped too.
import * as __pyStdlibSelf from "./copy.js";
import { __pyStdlibStamp, pyCopy, pyCopy$0, __pyNewDict, __pyDictFill, __pyDictCopy, __pyIsDict, __pyMethMissM0, __pySubCopy, __pySubKind, __pyIsCompiledInstance, __pyTypeMeth, __pyCall, __pyMappingEntries, pyForIter, pyAppend, pySetItem, PyDict, __pyTypeName, AttributeError } from "../runtime.js";
__pyStdlibStamp("copy", __pyStdlibSelf, {}, []);

//# sourceMappingURL=copy.js.map
