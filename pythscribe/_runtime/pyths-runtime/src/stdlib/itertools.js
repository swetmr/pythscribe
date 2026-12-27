// PythScribe standard library: itertools module

import { __pyEqBool, pyAdd, __pyAsIndexInt } from "../operators.js";
import { __pyIsKw, __pyCallableArgError, __pyExcHost, __pyFnCall, __pyUnbox, __pyTypeMeth, __pyTypeName, TypeError as TypeError_, ValueError } from "../runtime.js";
import { pyBool } from "../types.js";

// Non-enumerable tuple marker (local twin of operators.js pyTuple — see
// runtime.js __markTuple). CPython's combinatoric/pairing iterators all
// yield TUPLES; marking lets pyRepr print `(a, b)` instead of `[a, b]`.
// the creation stamp shared by every runtime copy (runtime.js `__pyMade`)
export const __PY_STAMP_itertools = ((k, make) => { const g = globalThis, v = g[k]; if (v !== undefined && v !== null) return v; const s = make(); try { g[k] = s; } catch { /* a global that takes no new property (non-extensible, sealed, frozen, the key read-only): this module keeps its own */ } return s; })(Symbol.for("pyths.made.stamp"), () => { // <pyths-made-stamp>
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
// a generator function of this module makes a Python iterator object on every call (CPython: the
// iterator type's `tp_new`, e.g. `Modules/itertoolsmodule.c:count_new`): the object is stamped where it is made. The
// wrapper keeps the generator function's own prototype chain and `prototype` (the iterator-class registry keys on
// it) and its name / length; runtime.js `__pyGenFn` is the compiled-code twin.
function __stampGenFn_itertools(gen, name) {
    const fn = function () { return __PY_STAMP_itertools.fresh(gen.apply(this, arguments)); };
    Object.defineProperty(fn, "name", { value: name, configurable: true });
    Object.defineProperty(fn, "length", { value: gen.length, configurable: true });
    Object.setPrototypeOf(fn, Object.getPrototypeOf(gen));
    Object.defineProperty(fn, "prototype", { value: gen.prototype, writable: true });
    return fn;
}
function __tup(items) {
    Object.defineProperty(__PY_STAMP_itertools.own(items), "__pytuple__", { value: true, enumerable: false });
    return items;
}

// The codegen's calling convention wraps keyword arguments into a single
// trailing plain-object literal (`product(xs, repeat=2)` →
// `product(xs, {repeat: 2})`). Detect that shape.
// #490 audit: the keyword carrier is recognized ONLY by its MARK, never by
// shape — a positional dict `{'maxlen': 1}` is data, and an empty carrier
// (`f(**{})`) is still keywords. (`keys` documents the consumer's names.)
function __isKwargs(x, ...keys) {
    return __pyIsKw(x);
}

function* chain$gen(...iterables) {
    for (const it of iterables) yield* it;
}
export const chain = __stampGenFn_itertools(chain$gen, "chain");

function* chain_from_iterable$gen(iterable) {
    for (const it of iterable) yield* it;
}
export const chain_from_iterable = __stampGenFn_itertools(chain_from_iterable$gen, "chain_from_iterable");
// Python spells it `chain.from_iterable` (classmethod on the chain type).
chain.from_iterable = chain_from_iterable;

// CPython's argument conversion of an int parameter (PyArg "n": THE __index__ authority); a negative value is the
// caller's to judge
function __ssize(v) {
    const n = __pyAsIndexInt(v);
    return typeof n === "bigint" ? Number(n) : n;
}
// Modules/itertoolsmodule.c::islice_new: every bound is None or an int in [0, sys.maxsize] (a bound that is not an
// int, or is out of range, is a ValueError naming the argument); the step is a positive int or None
const __ISLICE_STOP = "Stop argument for islice() must be None or an integer: 0 <= x <= sys.maxsize.";
const __ISLICE_IDX = "Indices for islice() must be None or an integer: 0 <= x <= sys.maxsize.";
function __isliceBound(v) {
    try { return __ssize(v); } catch (e) { if (e instanceof TypeError_) return -1; throw e; }
}
function* islice$gen(iterable, ...args) {
    let start = 0, stop = -1, step = 1;
    if (args.length === 1) {
        if (args[0] !== null) { stop = __isliceBound(args[0]); if (stop < 0) throw new ValueError(__ISLICE_STOP); }
    } else {
        if (args[0] !== null) start = __isliceBound(args[0]);
        if (args[1] !== null) { stop = __isliceBound(args[1]); if (stop < 0) throw new ValueError(__ISLICE_STOP); }
    }
    if (start < 0 || stop < -1) throw new ValueError(__ISLICE_IDX);
    if (args.length === 3 && args[2] !== null) { step = __isliceBound(args[2]); }
    if (step < 1) throw new ValueError("Step for islice() must be a positive integer or None.");
    if (stop === -1) stop = Infinity; // islice(it, start, None)
    let i = 0;
    for (const item of iterable) {
        if (i >= stop) return;
        if (i >= start && (i - start) % step === 0) yield item;
        i++;
    }
}
export const islice = __stampGenFn_itertools(islice$gen, "islice");

function* cycle$gen(iterable) {
    const saved = [];
    for (const item of iterable) { yield item; saved.push(item); }
    while (saved.length > 0) yield* saved;
}
export const cycle = __stampGenFn_itertools(cycle$gen, "cycle");

function* repeat$gen(value, times) {
    if (arguments.length === 0) throw new TypeError_("repeat() missing required argument 'object' (pos 1)");
    if (__isKwargs(times, "times")) times = times.times;
    // repeat_new: `times` is PyArg "n" (an int through __index__; None is not accepted, only an absent argument)
    if (times !== undefined) times = __ssize(times);
    if (times === undefined) { while (true) yield value; }
    else { for (let i = 0; i < times; i++) yield value; }
}
export const repeat = __stampGenFn_itertools(repeat$gen, "repeat");

function* count$gen(start = 0, step = 1) {
    if (arguments.length > 2) throw new TypeError_(`count() takes at most 2 arguments (${arguments.length} given)`);
    if (__isKwargs(start, "start", "step")) {
        const kw = start;
        start = kw.start ?? 0;
        step = kw.step ?? 1;
    } else if (__isKwargs(step, "step")) {
        step = step.step;
    }
    // lincint M4, CPython Modules/itertoolsmodule.c::itertools_count_impl / count_next / count_nextlong:
    // both arguments are numbers (`a number is required`); FAST mode (an int start, the int step 1) yields a fresh
    // int each time (`count(True)` yields 1); otherwise the value yielded is the counter itself and the next one is
    // `counter + step` through THE add authority (a float stays a float: `count(0, 2.5)` yields 0, 2.5, 5.0).
    if (!__isNumber(start) || !__isNumber(step)) throw new TypeError_("a number is required");
    let n = start;
    if (__isInt(start) && __isInt(step) && __pyEqBool(step, 1)) {
        n = typeof start === "boolean" ? (start ? 1 : 0) : __pyUnbox(start);
        step = 1;
    }
    // (count_nextlong computes the NEXT counter before it returns the current one: a counter that cannot be added
    // to raises on the first `next`)
    while (true) { const cur = n; n = pyAdd(n, step); yield cur; }
}
export const count = __stampGenFn_itertools(count$gen, "count");
// PyLong_Check: an int, a bool, an int-subclass instance (never a float, whole or not)
function __isInt(v) {
    if (typeof v === "boolean" || typeof v === "bigint") return true;
    if (typeof v === "number") return Number.isInteger(v);
    return v !== null && typeof v === "object" && v[__PY_SUBKIND] === "int";
}
// PyNumber_Check: an int / float / complex (or a subclass), or an object whose type defines __index__ / __int__ /
// __float__ / __complex__
function __isNumber(v) {
    if (typeof v === "number" || typeof v === "bigint" || typeof v === "boolean") return true;
    if (v === null || v === undefined || typeof v !== "object") return false;
    if (v.__pyfloat__ === true || v.__pycomplex__ === true || __isInt(v)) return true;
    for (const d of ["__index__", "__int__", "__float__", "__complex__"]) {
        if (__pyTypeMeth(v, d) !== undefined) return true;
    }
    return false;
}

function* zip_longest$gen(...iterables) {
    let fillvalue = null; // Python default fillvalue=None
    if (iterables.length > 0 && __isKwargs(iterables[iterables.length - 1], "fillvalue")) {
        fillvalue = iterables[iterables.length - 1].fillvalue;
        iterables = __pyFnCall(__pyExcHost(iterables.slice), iterables, 0, -1);
    }
    const iters = __pyFnCall(__pyExcHost(iterables.map), iterables, it => __pyFnCall(__pyExcHost(it[Symbol.iterator]), it));
    while (true) {
        const results = __pyFnCall(__pyExcHost(iters.map), iters, it => __pyFnCall(__pyExcHost(it.next), it));
        if (__pyFnCall(__pyExcHost(results.every), results, r => r.done)) return;
        const t = []; // (RCA 17: a new list filled by index, never a species-sensitive method on a named array)
        for (let i = 0; i < results.length; i++) { const r = results[i]; t[i] = r.done ? fillvalue : r.value; }
        yield __tup(t);
    }
}
export const zip_longest = __stampGenFn_itertools(zip_longest$gen, "zip_longest");

function* accumulate$gen(iterable, func, opts) {
    // Keyword forms: accumulate(xs, initial=...) arrives with the kwargs
    // object in `func` position; accumulate(xs, f, initial=...) in `opts`.
    if (__isKwargs(func, "initial", "func")) { opts = func; func = opts.func; }
    const initial = __isKwargs(opts, "initial") ? opts.initial : undefined;
    let total;
    let started = false;
    if (initial !== undefined) { total = initial; yield total; started = true; }
    for (const item of iterable) {
        if (!started) { total = item; started = true; }
        // accumulate_next: `func` None is operator.add (THE add authority); any other object is CALLED
        else if (func === undefined || func === null) { total = pyAdd(total, item); }
        else if (typeof func !== "function") { throw __pyCallableArgError("itertools.accumulate", func) ?? new TypeError_(`'${__pyTypeName(func)}' object is not callable`); }
        // (#763: a class fails here; its error carries the compiler's key)
        else { try { total = __pyExcHost(func)(total, item); } catch (e) { throw __pyCallableArgError("itertools.accumulate", func) ?? e; } }
        yield total;
    }
}
export const accumulate = __stampGenFn_itertools(accumulate$gen, "accumulate");

function* takewhile$gen(predicate, iterable) {
    for (const item of iterable) {
        if (!__pyExcHost(predicate)(item)) return;
        yield item;
    }
}
export const takewhile = __stampGenFn_itertools(takewhile$gen, "takewhile");

function* dropwhile$gen(predicate, iterable) {
    let dropping = true;
    for (const item of iterable) {
        if (dropping && __pyExcHost(predicate)(item)) continue;
        dropping = false;
        yield item;
    }
}
export const dropwhile = __stampGenFn_itertools(dropwhile$gen, "dropwhile");

// CPython itertools.compress(data, selectors): yield the data elements
// whose corresponding selector is truthy (Python truthiness — stops at the
// shorter of the two).
function* compress$gen(data, selectors) {
    const sel = __pyFnCall(__pyExcHost(selectors[Symbol.iterator]), selectors);
    for (const d of data) {
        const s = __pyFnCall(__pyExcHost(sel.next), sel);
        if (s.done) return;
        if (pyBool(s.value)) yield d;
    }
}
export const compress = __stampGenFn_itertools(compress$gen, "compress");

// #529: `filterfalse(None, it)` keeps the FALSY items (None = identity), and
// the test is Python truthiness (pyBool), not JS's (`[]`/`{}` are falsy).
// ONLY `null` is None: an `undefined` predicate (a missing value) stays loud.
function* filterfalse$gen(predicate, iterable) {
    const none = predicate === null;
    for (const item of iterable) {
        if (!pyBool(none ? item : __pyExcHost(predicate)(item))) yield item;
    }
}
export const filterfalse = __stampGenFn_itertools(filterfalse$gen, "filterfalse");

function* starmap$gen(func, iterable) {
    // (a host-called coroutine function: its deferred twin, `__pyExcHostDef`)
    const f = __pyExcHost(func);
    // (#763 / #771: a class or a callable instance fails here; its error carries the compiler's key)
    for (const args of iterable) {
        let v;
        try { v = f(...args); } catch (e) { throw __pyCallableArgError("itertools.starmap", func) ?? e; }
        yield v;
    }
}
export const starmap = __stampGenFn_itertools(starmap$gen, "starmap");

function* product$gen(...iterables) {
    let repeatN = 1;
    if (iterables.length > 0 && __isKwargs(iterables[iterables.length - 1], "repeat")) {
        repeatN = iterables[iterables.length - 1].repeat;
        iterables = __pyFnCall(__pyExcHost(iterables.slice), iterables, 0, -1);
    }
    let pools = __pyFnCall(__pyExcHost(iterables.map), iterables, it => [...it]);
    if (repeatN !== 1) {
        const base = pools;
        pools = [];
        for (let i = 0; i < repeatN; i++) __pyFnCall(__pyExcHost(pools.push), pools, ...base);
    }
    if (pools.length === 0) { yield __tup([]); return; }
    if (__pyFnCall(__pyExcHost(pools.some), pools, pool => pool.length === 0)) return;
    let indices = new Array(pools.length).fill(0);
    const t0 = []; // (RCA 17: a new list filled by index, never a species-sensitive method on a named array)
    for (let i = 0; i < pools.length; i++) t0[i] = pools[i][indices[i]];
    yield __tup(t0);
    while (true) {
        let i = pools.length - 1;
        while (i >= 0) {
            indices[i]++;
            if (indices[i] < pools[i].length) break;
            indices[i] = 0;
            i--;
        }
        if (i < 0) return;
        const t = [];
        for (let j = 0; j < pools.length; j++) t[j] = pools[j][indices[j]];
        yield __tup(t);
    }
}
export const product = __stampGenFn_itertools(product$gen, "product");

function* permutations$gen(iterable, r) {
    // permutations_new: r is None or an int (PyLong_Check), not negative
    if (r !== undefined && r !== null) {
        if (!(typeof r === "boolean" || typeof r === "bigint" || (typeof r === "number" && Number.isInteger(r))
              || (r !== null && typeof r === "object" && r[__PY_SUBKIND] === "int"))) throw new TypeError_("Expected int as r");
        r = __ssize(r);
        if (r < 0) throw new ValueError("r must be non-negative");
    }
    const pool = [...iterable];
    const n = pool.length;
    r = (r === undefined || r === null) ? n : r;
    if (r > n) return;
    let indices = Array.from({ length: n }, (_, i) => i);
    let cycles = Array.from({ length: r }, (_, i) => n - i);
    const t0 = []; // (RCA 17: a new list filled by index, never a species-sensitive method on a named array)
    for (let k = 0; k < r; k++) t0[k] = pool[indices[k]];
    yield __tup(t0);
    while (true) {
        let found = false;
        for (let i = r - 1; i >= 0; i--) {
            cycles[i]--;
            if (cycles[i] === 0) {
                indices.push(indices.splice(i, 1)[0]);
                cycles[i] = n - i;
            } else {
                const j = indices.length - cycles[i];
                [indices[i], indices[j]] = [indices[j], indices[i]];
                const t = [];
                for (let k = 0; k < r; k++) t[k] = pool[indices[k]];
                yield __tup(t);
                found = true;
                break;
            }
        }
        if (!found) return;
    }
}
export const permutations = __stampGenFn_itertools(permutations$gen, "permutations");

function* combinations$gen(iterable, r) {
    // combinations_new: r is PyArg "n", not negative
    r = __ssize(r);
    if (r < 0) throw new ValueError("r must be non-negative");
    const pool = [...iterable];
    const n = pool.length;
    if (r > n) return;
    let indices = Array.from({ length: r }, (_, i) => i);
    const t0 = []; // (RCA 17: a new list filled by index, never a species-sensitive method on a named array)
    for (let k = 0; k < r; k++) t0[k] = pool[indices[k]];
    yield __tup(t0);
    while (true) {
        let i = r - 1;
        while (i >= 0 && indices[i] === i + n - r) i--;
        if (i < 0) return;
        indices[i]++;
        for (let j = i + 1; j < r; j++) indices[j] = indices[j - 1] + 1;
        const t = [];
        for (let k = 0; k < r; k++) t[k] = pool[indices[k]];
        yield __tup(t);
    }
}
export const combinations = __stampGenFn_itertools(combinations$gen, "combinations");

function* combinations_with_replacement$gen(iterable, r) {
    r = __ssize(r);
    if (r < 0) throw new ValueError("r must be non-negative");
    const pool = [...iterable];
    const n = pool.length;
    if (n === 0 && r > 0) return;
    let indices = new Array(r).fill(0);
    const t0 = []; // (RCA 17: a new list filled by index, never a species-sensitive method on a named array)
    for (let k = 0; k < r; k++) t0[k] = pool[indices[k]];
    yield __tup(t0);
    while (true) {
        let i = r - 1;
        while (i >= 0 && indices[i] === n - 1) i--;
        if (i < 0) return;
        const val = indices[i] + 1;
        for (let j = i; j < r; j++) indices[j] = val;
        const t = [];
        for (let k = 0; k < r; k++) t[k] = pool[indices[k]];
        yield __tup(t);
    }
}
export const combinations_with_replacement = __stampGenFn_itertools(combinations_with_replacement$gen, "combinations_with_replacement");

function* groupby$gen(iterable, key) {
    if (__isKwargs(key, "key")) key = key.key;
    key = key || (x => x);
    let currentKey, group = [];
    let first = true;
    for (const item of iterable) {
        const k = __pyExcHost(key)(item);
        // CPython groupby compares consecutive keys by `==` (value equality),
        // so equal-by-value lists/dicts/tuples group together — JS `!==`
        // identity-compares references and split every composite key.
        if (first || !__pyEqBool(currentKey, k)) {
            if (!first) yield __tup([currentKey, group]);
            currentKey = k;
            group = [item];
            first = false;
        } else {
            group.push(item);
        }
    }
    if (!first) yield __tup([currentKey, group]);
}
export const groupby = __stampGenFn_itertools(groupby$gen, "groupby");

export function tee(iterable, n = 2) {
    // CPython returns a TUPLE of n independent iterators (not a generator
    // of them — `a, b = tee(xs)` destructures immediately).
    // itertools_tee_impl: n is PyArg "n", not negative
    n = __ssize(n);
    if (n < 0) throw new ValueError("n must be >= 0");
    const source = [...iterable];
    return __tup(Array.from({ length: n }, () => __pyFnCall(__pyExcHost(source[Symbol.iterator]), source)));
}

function* pairwise$gen(iterable) {
    const iter = __pyFnCall(__pyExcHost(iterable[Symbol.iterator]), iterable);
    let prev = __pyFnCall(__pyExcHost(iter.next), iter);
    if (prev.done) return;
    for (const item of { [Symbol.iterator]: () => iter }) {
        yield __tup([prev.value, item]);
        prev = { value: item, done: false };
    }
}
export const pairwise = __stampGenFn_itertools(pairwise$gen, "pairwise");

// #490/#513 (R1.8): stamp every export — and its exported classes' methods —
// with its binding gate: a CPython signature (keywords bind through the ONE
// binder), a keyword-consumer flag, or nothing (keywords are LOUD, #513).
// The module's OWN namespace is walked, so a new export is stamped too.
import * as __pyStdlibSelf from "./itertools.js";
import { __pyStdlibStamp, __PY_SUBKIND } from "../runtime.js";
__pyStdlibStamp("itertools", __pyStdlibSelf, {}, ["repeat(times)", "count(start, step)", "zip_longest(fillvalue)", "accumulate(func, initial)", "product(repeat)", "groupby(key)"]);

//# sourceMappingURL=itertools.js.map
