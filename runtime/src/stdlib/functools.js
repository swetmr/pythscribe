// PythScribe standard library: functools module

// #478: partial must honor keyword arguments (both construction-time and
// call-time). Keywords travel through the codegen's marked kwargs carrier;
// __pyTakeKw pops it, __pyCallKw re-binds them against the wrapped callable.
import { __pyCallKw, __pyCallableArgError, __pyExcHost, __pyTakeKw, __pyStamp, __pyIsKw, PyDict, pyType, TypeError as TypeError_, __pyFnCall, OverflowError, pyCallable, __pyListCopy } from "../runtime.js";
import { namedtuple } from "./collections.js";
import { __lincRegisterResult } from "../linc_table.js";

// the creation stamp shared by every runtime copy (runtime.js `__pyMade`)
export const __PY_STAMP_functools = ((k, make) => { const g = globalThis, v = g[k]; if (v !== undefined && v !== null) return v; const s = make(); try { g[k] = s; } catch { /* a global that takes no new property (non-extensible, sealed, frozen, the key read-only): this module keeps its own */ } return s; })(Symbol.for("pyths.made.stamp"), () => { // <pyths-made-stamp>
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
export function reduce(func, iterable, initializer) {
    const iter = __pyFnCall(__pyExcHost(iterable[Symbol.iterator]), iterable);
    let accumulator;
    if (initializer !== undefined) {
        accumulator = initializer;
    } else {
        const first = __pyFnCall(__pyExcHost(iter.next), iter);
        if (first.done) throw __PY_STAMP_functools.fresh(new TypeError("reduce() of empty iterable with no initial value"));
        accumulator = first.value;
    }
    for (const item of { [Symbol.iterator]: () => iter }) {
        accumulator = __pyExcHost(func)(accumulator, item);
    }
    return accumulator;
}

export function partial(func, ...args) {
    // functools.partial(func, /, *args, **keywords): capture construction-time
    // keywords (arriving via the marked kwargs carrier — see partial's own
    // metadata below), leaving only the frozen positional prefix in `args`.
    const keywords = __pyTakeKw(args);
    // Modules/_functoolsmodule.c::partial_new: `the first argument must be callable`
    if (!pyCallable(func)) throw new TypeError_("the first argument must be callable");
    const hasCtorKw = Object.keys(keywords).length > 0;
    const p = function (...moreArgs) {
        // Call-time keywords override construction-time ones, exactly like
        // CPython's `func(*args, *fargs, **{**keywords, **fkeywords})`.
        const callKw = __pyTakeKw(moreArgs);
        const allPos = [...args, ...moreArgs];
        // Fast/interop path: no keywords anywhere → call positionally,
        // preserving the original behavior (a metadata-less JS callee must
        // not receive a spurious trailing options object).
        if (!hasCtorKw && Object.keys(callKw).length === 0) {
            // (a host-called coroutine function: its deferred twin, `__pyExcHostDef`)
            // (#763 / #771: a class or a callable instance fails here; its error carries the compiler's key)
            try { return __pyExcHost(func)(...allPos); } catch (e) { throw __pyCallableArgError("functools.partial", func) ?? e; }
        }
        // Re-bind keywords against the wrapped callable's parameters.
        return __pyCallKw(func, allPos, { ...keywords, ...callKw });
    };
    // Route BOTH construction and call keywords through the marked variadic
    // kwargs carrier rather than the legacy trailing-object shape.
    __PY_STAMP_functools.own(p).__pyparams__ = [];
    p.__pyva__ = true;
    p.__pykw__ = true;
    // CPython's result is a `functools.partial` object, not a function
    return __lincRegisterResult(p, "functools", "partial");
}
// partial(func, *args, **keywords): declare `func` positional + a variadic
// keyword channel so its OWN construction keywords route through the marked
// carrier (__pyTakeKw above) instead of the legacy trailing-object shape.
__PY_STAMP_functools.own(partial).__pyparams__ = ["func"];
partial.__pyva__ = true;
partial.__pykw__ = true;

// #490s R-C: the cache key is CPython's functools._make_key — the positional
// args, then (only when keywords were passed) a unique keyword MARK followed
// by the keyword name/value pairs IN CALL ORDER, then (typed=True) the type of
// every value. Keys hash/compare through the ONE dict-key authority (a
// PyDict keyed by a marked tuple): 1 == 1.0 == True fold unless typed,
// tuples compare structurally, every other object (generators, instances,
// functions) by IDENTITY, and an unhashable argument (list/dict/set) raises
// CPython's `TypeError: unhashable type`. The old JSON.stringify(args) key
// dropped the keyword mark and serialized every generator/object to `{}`, so
// distinct calls COLLIDED and returned a stale value (e.g. cache(heapq.merge)).
const __KWD_MARK = Object.freeze(new (class _KwdMark {})());
function __lruKey(args, kw, typed) {
    const kwNames = kw === null ? [] : Object.keys(kw);
    // CPython's fast path: ONE positional int/str argument (exact type — not
    // bool, not float), no keywords, not typed → the key is the bare value,
    // which never equals a 1-tuple key (so `f(1)` then `f(True)` recomputes
    // while `f(True)` then `f(1.0)` hits — faithfully).
    if (!typed && kwNames.length === 0 && args.length === 1) {
        const a = args[0];
        if (typeof a === "string" || typeof a === "bigint" || (typeof a === "number" && Number.isInteger(a))) return a;
    }
    const key = __pyListCopy(args); // (a new tuple, `_make_key`: never chosen by the argument array)
    if (kwNames.length > 0) {
        __pyFnCall(__pyExcHost(key.push), key, __KWD_MARK);
        for (const k of kwNames) __pyFnCall(__pyExcHost(key.push), key, k, kw[k]);
    }
    if (typed) {
        for (const v of args) __pyFnCall(__pyExcHost(key.push), key, pyType(v));
        for (const k of kwNames) __pyFnCall(__pyExcHost(key.push), key, pyType(kw[k]));
    }
    Object.defineProperty(__PY_STAMP_functools.fresh(key), "__pytuple__", { value: true, enumerable: false });
    return key;
}

let __CacheInfo = null;
function __cacheInfo(hits, misses, maxsize, currsize) {
    if (__CacheInfo === null) __CacheInfo = namedtuple("CacheInfo", ["hits", "misses", "maxsize", "currsize"]);
    return new __CacheInfo(hits, misses, maxsize, currsize);
}

function __lruWrap(func, maxsize, typed, entry = "lru_cache") {
    // Modules/_functoolsmodule.c::lru_cache_new: maxsize is a Py_ssize_t (`PyNumber_AsSsize_t`, OverflowError)
    if (typeof maxsize === "bigint") {
        if (maxsize > 9223372036854775807n || maxsize < -9223372036854775808n) {
            throw new OverflowError("cannot fit 'int' into an index-sized integer");
        }
        maxsize = Number(maxsize);
    }
    // CPython: a negative maxsize is treated as 0 (nothing is ever cached).
    if (maxsize !== null && maxsize < 0) maxsize = 0;
    const cache = new PyDict();
    let hits = 0, misses = 0;
    function wrapper(...args) {
        // The wrapper consumes the marked keyword carrier itself (see the
        // stamp below), so keywords reach the key instead of being pre-bound
        // into positional slots by the call site.
        const n = args.length;
        const kw = n > 0 && __pyIsKw(args[n - 1]) ? __pyFnCall(__pyExcHost(args.pop), args) : null;
        const call = () => (kw !== null && Object.keys(kw).length > 0 ? __pyCallKw(func, args, kw) : __pyExcHost(func)(...args));
        if (maxsize === 0) { misses++; return call(); }
        const key = __lruKey(args, kw, typed);
        if (cache.has(key)) {
            hits++;
            const value = cache.get(key);
            cache.delete(key); // LRU: move to the most-recent end
            cache.set(key, value);
            return value;
        }
        misses++;
        const result = call();
        cache.set(key, result);
        if (maxsize !== null && cache.size > maxsize) {
            cache.delete(cache.keys().next().value);
        }
        return result;
    }
    wrapper.cache_info = () => __cacheInfo(hits, misses, maxsize, cache.size);
    wrapper.cache_clear = () => { cache.clear(); hits = 0; misses = 0; };
    wrapper.cache_parameters = () => ({ maxsize, typed });
    wrapper.__wrapped__ = func;
    // BG-2 / #490s: the wrapper is a keyword CONSUMER (__pykwbind__): it
    // receives keywords as the MARKED carrier so the key can carry them, and
    // `func` re-binds them on a miss through __pyCallKw — raising exactly as
    // a direct call would (never the legacy positional-bag path).
    __pyStamp(wrapper, "functools._lru_cache_wrapper", true);
    // CPython's result is a `functools._lru_cache_wrapper` object. Its `__name__` is the
    // wrapped callable's (Lib/functools.py::update_wrapper); this module cannot name a builtin handed over by an
    // inline `pyths run` program (that program's copy of the runtime registers its own builtins), so the read
    // refuses (`#name`) rather than answer the helper's host name.
    return __lincRegisterResult(wrapper, "functools", entry);
}

export function lru_cache(maxsize = 128, typed = false) {
    // CPython 3.8+: `@lru_cache` without parentheses — the first argument is
    // the user function itself (maxsize defaults to 128).
    if (typeof maxsize === "function") return __lruWrap(maxsize, 128, !!typed);
    if (typeof maxsize === "boolean") maxsize = maxsize ? 1 : 0; // bool ⊂ int
    if (maxsize !== null && typeof maxsize !== "bigint" && !(typeof maxsize === "number" && Number.isInteger(maxsize))) {
        throw new TypeError_("Expected first argument to be an integer, a callable, or None");
    }
    return __pyStamp(function (func) {
        return __lruWrap(func, maxsize, !!typed);
    }, "functools.lru_cache.decorating_function", "(user_function)");
}

export function cache(func) {
    return __lruWrap(func, null, false, "cache");
}

export function wraps(wrapped) {
    // (CPython's result is a `functools.partial` of `update_wrapper`)
    return __lincRegisterResult(__pyStamp(function (wrapper) {
        wrapper.__wrapped__ = wrapped;
        wrapper.__name__ = wrapped.name;
        return wrapper;
    }, "functools.wraps.decorator", "(wrapper)"), "functools", "wraps");
}

export function cmp_to_key(mycmp) {
    // #264: the key object must compare via `mycmp`, not its wrapped value.
    // pySorted/pyLt dispatch the __lt__ etc. dunders, so define them (the old
    // Symbol.toPrimitive/valueOf fallback silently sorted by the raw value and
    // ignored a non-trivial comparator).
    class K {
        #pymade = __PY_STAMP_functools.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)
        constructor(obj) { this.obj = obj; }
        __lt__(other) { return __pyExcHost(mycmp)(this.obj, other.obj) < 0; }
        __le__(other) { return __pyExcHost(mycmp)(this.obj, other.obj) <= 0; }
        __gt__(other) { return __pyExcHost(mycmp)(this.obj, other.obj) > 0; }
        __ge__(other) { return __pyExcHost(mycmp)(this.obj, other.obj) >= 0; }
        __eq__(other) { return __pyExcHost(mycmp)(this.obj, other.obj) === 0; }
    }
    // (CPython's result is the `functools.KeyWrapper` type's object)
    return __lincRegisterResult(__pyStamp((obj) => new K(obj), "functools.KeyWrapper", "(obj)"), "functools", "cmp_to_key");
}

export function total_ordering(cls) {
    const methods = Object.getOwnPropertyNames(cls.prototype);
    if (methods.includes("__lt__")) {
        if (!methods.includes("__le__"))
            cls.prototype.__le__ = function (other) { return __pyFnCall(__pyExcHost(this.__lt__), this, other) || __pyFnCall(__pyExcHost(this.__eq__), this, other); };
        if (!methods.includes("__gt__"))
            cls.prototype.__gt__ = function (other) { return !__pyFnCall(__pyExcHost(this.__lt__), this, other) && !__pyFnCall(__pyExcHost(this.__eq__), this, other); };
        if (!methods.includes("__ge__"))
            cls.prototype.__ge__ = function (other) { return !__pyFnCall(__pyExcHost(this.__lt__), this, other); };
    } else if (methods.includes("__gt__")) {
        if (!methods.includes("__ge__"))
            cls.prototype.__ge__ = function (other) { return __pyFnCall(__pyExcHost(this.__gt__), this, other) || __pyFnCall(__pyExcHost(this.__eq__), this, other); };
        if (!methods.includes("__lt__"))
            cls.prototype.__lt__ = function (other) { return !__pyFnCall(__pyExcHost(this.__gt__), this, other) && !__pyFnCall(__pyExcHost(this.__eq__), this, other); };
        if (!methods.includes("__le__"))
            cls.prototype.__le__ = function (other) { return !__pyFnCall(__pyExcHost(this.__gt__), this, other); };
    }
    return cls;
}

// #490/#513 (R1.8): stamp every export — and its exported classes' methods —
// with its binding gate: a CPython signature (keywords bind through the ONE
// binder), a keyword-consumer flag, or nothing (keywords are LOUD, #513).
// The module's OWN namespace is walked, so a new export is stamped too.
import * as __pyStdlibSelf from "./functools.js";
import { __pyStdlibStamp } from "../runtime.js";
__pyStdlibStamp("functools", __pyStdlibSelf, {
    "reduce": "(function, iterable, /, initial=)",
    "lru_cache": "(maxsize=128, typed=False)",
    "cache": "(user_function, /)",
    "wraps": "(wrapped, assigned=, updated=)",
    "cmp_to_key": "(mycmp)",
    "total_ordering": "(cls)"
}, []);

//# sourceMappingURL=functools.js.map
