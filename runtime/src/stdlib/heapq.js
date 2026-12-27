// PythScribe stdlib — Python `heapq` (binary min-heap over a list, in place).
//
// Comparisons go through pyLt so tuple/list priorities order lexicographically
// like CPython (`(priority, item)` is the canonical heap element), not by JS
// array string-coercion.
import { __pyExcHost, __pyFnCall } from "../runtime.js"; // THE Python-call authority

import { pyLt, pyGe, pyNeg, __pyEqBool, __pyAsIndexInt, __pyIndexCheck } from "../operators.js";
import { pyBool } from "../types.js";
import { IndexError, TypeError as TypeError_, __pyIsKw, __pyImmutableSeq, __pyTypeName } from "../runtime.js";

// A.11 R19 r1 (B3): the heap algorithms mutate their list in place; a tuple /
// range is CPython's TypeError, never a silently re-ordered immutable value.
// the creation stamp shared by every runtime copy (runtime.js `__pyMade`)
export const __PY_STAMP_heapq = ((k, make) => { const g = globalThis, v = g[k]; if (v !== undefined && v !== null) return v; const s = make(); try { g[k] = s; } catch { /* a global that takes no new property (non-extensible, sealed, frozen, the key read-only): this module keeps its own */ } return s; })(Symbol.for("pyths.made.stamp"), () => { // <pyths-made-stamp>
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
function __stampGenFn_heapq(gen, name) {
    const fn = function () { return __PY_STAMP_heapq.fresh(gen.apply(this, arguments)); };
    Object.defineProperty(fn, "name", { value: name, configurable: true });
    Object.defineProperty(fn, "length", { value: gen.length, configurable: true });
    Object.setPrototypeOf(fn, Object.getPrototypeOf(gen));
    Object.defineProperty(fn, "prototype", { value: gen.prototype, writable: true });
    return fn;
}
function __heapList(h, fn, argn) {
    if (!Array.isArray(h) || __pyImmutableSeq(h)) {
        throw new TypeError_(`${fn}() argument${argn ? " 1" : ""} must be list, not ${__pyTypeName(h)}`);
    }
}

function _siftdown(heap, startpos, pos) {
    const newitem = heap[pos];
    while (pos > startpos) {
        const parentpos = (pos - 1) >> 1;
        const parent = heap[parentpos];
        if (pyLt(newitem, parent)) {
            heap[pos] = parent;
            pos = parentpos;
        } else {
            break;
        }
    }
    heap[pos] = newitem;
}

function _siftup(heap, pos) {
    const endpos = heap.length;
    const startpos = pos;
    const newitem = heap[pos];
    let childpos = 2 * pos + 1;
    while (childpos < endpos) {
        const rightpos = childpos + 1;
        if (rightpos < endpos && !pyLt(heap[childpos], heap[rightpos])) {
            childpos = rightpos;
        }
        heap[pos] = heap[childpos];
        pos = childpos;
        childpos = 2 * pos + 1;
    }
    heap[pos] = newitem;
    _siftdown(heap, startpos, pos);
}

export function heappush(heap, item) {
    __heapList(heap, "heappush", true);
    __pyFnCall(__pyExcHost(heap.push), heap, item);
    _siftdown(heap, 0, heap.length - 1);
}

export function heappop(heap) {
    __heapList(heap, "heappop", false);
    // CPython list.pop() on an empty heap raises IndexError; the old
    // unchecked JS Array.pop() returned undefined (silent None).
    if (heap.length === 0) throw new IndexError("index out of range");
    const lastelt = __pyFnCall(__pyExcHost(heap.pop), heap);
    if (heap.length === 0) return lastelt;
    const returnitem = heap[0];
    heap[0] = lastelt;
    _siftup(heap, 0);
    return returnitem;
}

export function heapreplace(heap, item) {
    __heapList(heap, "heapreplace", true);
    const returnitem = heap[0];
    heap[0] = item;
    _siftup(heap, 0);
    return returnitem;
}

export function heappushpop(heap, item) {
    __heapList(heap, "heappushpop", true);
    if (heap.length && pyLt(heap[0], item)) {
        const t = heap[0];
        heap[0] = item;
        item = t;
        _siftup(heap, 0);
    }
    return item;
}

export function heapify(x) {
    __heapList(x, "heapify", false);
    const n = x.length;
    for (let i = (n >> 1) - 1; i >= 0; i--) _siftup(x, i);
}

// Lib/heapq.py::nlargest / nsmallest on an `n` that is not an int: `n == 1` takes the max() / min() short cut;
// otherwise a sized iterable compares `n >= len(iterable)` (and then slices `[:n]`), and the general path builds
// `range(0, -n, -1)`. Each step raises CPython's TypeError for a value it cannot use; an `n` equal to 1 is 1.
function __heapqN(n, arr) {
    if (__pyIndexCheck(n)) return __pyAsIndexInt(n);
    if (__pyEqBool(n, 1)) return 1;
    if (pyGe(n, arr.length)) throw new TypeError_("slice indices must be integers or None or have an __index__ method");
    __pyAsIndexInt(pyNeg(n));
    return 0;
}
export function nlargest(n, iterable, key = null) {
    const arr = [...iterable];
    n = __heapqN(n, arr);
    // Sort a decorated copy descending by the (key or value), keep first n.
    const dec = arr.map((v, i) => [key ? __pyExcHost(key)(v) : v, i, v]);
    dec.sort((a, b) => (pyLt(a[0], b[0]) ? 1 : pyLt(b[0], a[0]) ? -1 : a[1] - b[1]));
    const out = []; // (RCA 17: a new list filled by index, never a species-sensitive method on a named array)
    for (let i = 0, k = Math.trunc(Math.min(Math.max(0, n), dec.length)); i < k; i++) out[i] = dec[i][2];
    return __PY_STAMP_heapq.fresh(out);
}

export function nsmallest(n, iterable, key = null) {
    const arr = [...iterable];
    n = __heapqN(n, arr);
    const dec = arr.map((v, i) => [key ? __pyExcHost(key)(v) : v, i, v]);
    dec.sort((a, b) => (pyLt(a[0], b[0]) ? -1 : pyLt(b[0], a[0]) ? 1 : a[1] - b[1]));
    const out = []; // (RCA 17: a new list filled by index, never a species-sensitive method on a named array)
    for (let i = 0, k = Math.trunc(Math.min(Math.max(0, n), dec.length)); i < k; i++) out[i] = dec[i][2];
    return __PY_STAMP_heapq.fresh(out);
}

// Lib/heapq.py: the max-heap variants `merge(reverse=True)` uses (`_siftdown_max`, `_siftup_max`, `heapify_max`,
// `heappop_max`, `heapreplace_max`), ported line for line.
function _siftdown_max(heap, startpos, pos) {
    const newitem = heap[pos];
    while (pos > startpos) {
        const parentpos = (pos - 1) >> 1;
        const parent = heap[parentpos];
        if (pyLt(parent, newitem)) {
            heap[pos] = parent;
            pos = parentpos;
            continue;
        }
        break;
    }
    heap[pos] = newitem;
}
function _siftup_max(heap, pos) {
    const endpos = heap.length;
    const startpos = pos;
    const newitem = heap[pos];
    let childpos = 2 * pos + 1;
    while (childpos < endpos) {
        const rightpos = childpos + 1;
        if (rightpos < endpos && !pyLt(heap[rightpos], heap[childpos])) childpos = rightpos;
        heap[pos] = heap[childpos];
        pos = childpos;
        childpos = 2 * pos + 1;
    }
    heap[pos] = newitem;
    _siftdown_max(heap, startpos, pos);
}

// lincint M9, Lib/heapq.py::merge, ported: a LAZY k-way merge. Only the HEADS of the inputs are ever
// compared (an input that is not sorted comes out in its own order, exactly as in CPython); a heap entry is the
// list `[value, order * direction, iterator]` (with a key: `[key(value), order * direction, value, iterator]`),
// compared as CPython compares lists, so a tie goes to the earlier input. (The old shim sorted the concatenation.)
function* merge$gen(...iterables) {
    let key = null;
    let reverse = false;
    const last = iterables[iterables.length - 1];
    if (
        __pyIsKw(last) // #490 audit: by MARK, never by shape
    ) {
        __pyFnCall(__pyExcHost(iterables.pop), iterables);
        if (last.key != null) key = last.key;
        reverse = pyBool(last.reverse === undefined ? false : last.reverse);
    }
    const h = [];
    const siftup = reverse ? _siftup_max : _siftup;
    const direction = reverse ? -1 : 1;
    const heappop = () => {
        const lastelt = __pyFnCall(__pyExcHost(h.pop), h);
        if (h.length === 0) return lastelt;
        const returnitem = h[0];
        h[0] = lastelt;
        siftup(h, 0);
        return returnitem;
    };
    const V = key === null ? 0 : 2, IT = key === null ? 2 : 3; // the entry slots of the VALUE and of the iterator
    for (let order = 0; order < iterables.length; order++) {
        const it = __pyFnCall(__pyExcHost(iterables[order][Symbol.iterator]), iterables[order]);
        const r = __pyFnCall(__pyExcHost(it.next), it);
        if (r.done) continue;
        __pyFnCall(__pyExcHost(h.push), h, key === null ? [r.value, order * direction, it] : [__pyExcHost(key)(r.value), order * direction, r.value, it]);
    }
    for (let i = (h.length >> 1) - 1; i >= 0; i--) siftup(h, i);
    while (h.length > 1) {
        for (;;) {
            const s = h[0];
            yield s[V];
            const r = __pyFnCall(__pyExcHost(s[IT].next), s[IT]);
            if (r.done) { heappop(); break; } // remove the empty iterator
            if (key !== null) s[0] = __pyExcHost(key)(r.value);
            s[V] = r.value;
            siftup(h, 0); // (`_heapreplace(h, s)`: s is already h[0])
        }
    }
    if (h.length > 0) {
        // fast case when only a single iterator remains
        const s = h[0];
        yield s[V];
        yield* { [Symbol.iterator]: () => s[IT] };
    }
}
export const merge = __stampGenFn_heapq(merge$gen, "merge");

// #490/#513 (R1.8): stamp every export — and its exported classes' methods —
// with its binding gate: a CPython signature (keywords bind through the ONE
// binder), a keyword-consumer flag, or nothing (keywords are LOUD, #513).
// The module's OWN namespace is walked, so a new export is stamped too.
import * as __pyStdlibSelf from "./heapq.js";
import { __pyStdlibStamp } from "../runtime.js";
__pyStdlibStamp("heapq", __pyStdlibSelf, {
    "nlargest": "(n, iterable, key=None)",
    "nsmallest": "(n, iterable, key=None)",
    "heappush": "(heap, item, /)",
    "heappop": "(heap, /)",
    "heapify": "(heap, /)",
    "heapreplace": "(heap, item, /)",
    "heappushpop": "(heap, item, /)"
}, ["merge(key, reverse)"]);

//# sourceMappingURL=heapq.js.map
