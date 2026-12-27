// PythScribe standard library: collections module

import { __lincRegisterClass } from "../linc_table.js";
import { __pyCallableArgError, __pyExcHost, KeyError, IndexError, ValueError, OverflowError, PyDict, TypeError as TypeError_, AttributeError, __pyIsKw, __pyBindSig, __pyOwnKeys, __pyNewDict, __pyDictBrandScan, __pyTypeName, PySlice, __pyMappingEntries, __pyPlainKey, __pyDictWrite, pyStrSplit, __pyFnCall, __pyFnApply, __pyTypeOf, pyContains, pyGetItem, pyIter, pyDict, pyStrIsidentifier, __pyListCopy } from "../runtime.js";
import { pyRepr, pyEq, __pyEqBool, pyLt, pyLe, pyGt, pyGe, __pyAsIndexInt, pyAdd, pySub, pyStr, pyListOf } from "../operators.js";
import { pyBool } from "../types.js";

// Non-enumerable tuple marker (local twin of operators.js pyTuple).
// the creation stamp shared by every runtime copy (runtime.js `__pyMade`)
export const __PY_STAMP_collections = ((k, make) => { const g = globalThis, v = g[k]; if (v !== undefined && v !== null) return v; const s = make(); try { g[k] = s; } catch { /* a global that takes no new property (non-extensible, sealed, frozen, the key read-only): this module keeps its own */ } return s; })(Symbol.for("pyths.made.stamp"), () => { // <pyths-made-stamp>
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
function __tup(items) {
    Object.defineProperty(__PY_STAMP_collections.own(items), "__pytuple__", { value: true, enumerable: false });
    return items;
}

// Codegen kwargs convention: keyword args arrive as a single trailing
// plain-object literal.
// #490 audit: the keyword carrier is recognized ONLY by its MARK, never by
// shape — a positional dict `{'maxlen': 1}` is data, and an empty carrier
// (`f(**{})`) is still keywords. (`keys` documents the consumer's names.)
function __isKwargs(x, ...keys) {
    return __pyIsKw(x);
}

// #277: extend PyDict (not native Map) so non-primitive keys — tuples,
// bool-vs-int folding — canonicalize like a plain `{}` dict. Native Map keys
// tuple arrays by identity, so `Counter()[(1,2)] += 1` never matched itself.
export class Counter extends PyDict {
    static __name__ = "Counter"; // A.11 batch-2 r1 S3: CPython type identity
    static { __PY_STAMP_collections.own(this); } // the creation stamp of the class object (`type_new`)
    static __module__ = "collections";
    constructor(iterable) {
        super();
        // Counter(iterable=None): None is no argument; a mapping adds counts; anything else must be iterable
        if (iterable !== undefined && iterable !== null) {
            if (!(iterable instanceof Map) && !__pyIsKw(iterable)
                && !(typeof iterable === "object" && Object.getPrototypeOf(iterable) === Object.prototype)) __needIterable(iterable);
            __pyFnCall(__pyExcHost(this.update), this, iterable);
        }
    }

    // pyGetItem dispatches __missing__ on Map subclasses: a missing
    // Counter key reads as 0 (and is NOT inserted), like CPython.
    __missing__() { return 0; }

    most_common(n) {
        // Stable sort by count desc — insertion order breaks ties (CPython).
        const es = [...__pyFnCall(__pyExcHost(this.entries), this)].sort((a, b) => b[1] - a[1]);
        // (RCA 17: the first n pairs into a new list, filled by index; `n` clamps as `slice(0, n)` does)
        const k = (n === undefined || n === null) ? es.length : __pyListCopy(es, undefined, n).length;
        const out = [];
        for (let i = 0; i < k; i++) out[i] = __tup([es[i][0], es[i][1]]);
        return __PY_STAMP_collections.fresh(out);
    }

    elements() {
        const self = this;
        // (the iterator object is stamped where it is made, CPython `Lib/collections/__init__.py:Counter.elements`)
        return __PY_STAMP_collections.fresh((function* () {
            // #277: PyDict's default iterator yields KEYS — use .entries().
            for (const [elem, count] of __pyFnCall(__pyExcHost(self.entries), self)) {
                for (let i = 0; i < count; i++) yield elem;
            }
        })());
    }

    // A count read as CPython's `self.get(elem, 0)`.
    _count(key) { return __pyFnCall(__pyExcHost(this.has), this, key) ? __pyFnCall(__pyExcHost(this.get), this, key) : 0; }

    // Every count is computed through the arithmetic authorities (pyAdd / pySub), as CPython's
    // Counter (Lib/collections/__init__.py) computes it with the `+` / `-` operators: a float count stays a
    // float (`Counter(a=1.0)` + 1.0 is 2.0, never the int 2) and an int count stays a canonical int.
    update(iterable) {
        // Map/PyDict first: Maps are iterable, so the generic-iterable
        // branch would otherwise swallow them (and PyDict's default
        // iterator yields KEYS — use .entries() explicitly). CPython
        // Counter.update(mapping) adds COUNTS, not elements: `count + self.get(elem, 0)`, or, into an EMPTY
        // counter, the mapping's counts as they are (`super().update(iterable)`, its fast path).
        if (iterable instanceof Map) {
            const empty = this.size === 0;
            for (const [key, value] of iterable.entries()) {
                __pyFnCall(__pyExcHost(this.set), this, key, empty ? value : pyAdd(value, __pyFnCall(__pyExcHost(this._count), this, key)));
            }
        } else if (typeof iterable === "string" || Array.isArray(iterable) || iterable[Symbol.iterator]) {
            for (const item of iterable) {
                __pyFnCall(__pyExcHost(this.set), this, item, pyAdd(__pyFnCall(__pyExcHost(this._count), this, item), 1)); // _count_elements: mapping_get(elem, 0) + 1
            }
        } else if (typeof iterable === "object") {
            const empty = this.size === 0;
            for (const [key, value] of (($r) => __pyFnCall(__pyExcHost($r.map), $r, (k) => [k, iterable[k]]))(__pyOwnKeys(iterable))) { // #490s R-D: insertion order
                __pyFnCall(__pyExcHost(this.set), this, key, empty ? value : pyAdd(value, __pyFnCall(__pyExcHost(this._count), this, key)));
            }
        }
    }

    subtract(iterable) {
        if (iterable instanceof Map) {
            for (const [key, value] of iterable.entries()) {
                __pyFnCall(__pyExcHost(this.set), this, key, pySub(__pyFnCall(__pyExcHost(this._count), this, key), value));
            }
        } else if (typeof iterable === "string" || Array.isArray(iterable) || (iterable && iterable[Symbol.iterator])) {
            for (const item of iterable) {
                __pyFnCall(__pyExcHost(this.set), this, item, pySub(__pyFnCall(__pyExcHost(this._count), this, item), 1));
            }
        } else if (typeof iterable === "object" && iterable !== null) {
            for (const [key, value] of (($r) => __pyFnCall(__pyExcHost($r.map), $r, (k) => [k, iterable[k]]))(__pyOwnKeys(iterable))) { // #490s R-D: insertion order
                __pyFnCall(__pyExcHost(this.set), this, key, pySub(__pyFnCall(__pyExcHost(this._count), this, key), value));
            }
        }
    }

    // CPython: `sum(self.values())`.
    total() {
        let sum = 0;
        for (const count of __pyFnCall(__pyExcHost(this.values), this)) sum = pyAdd(sum, count);
        return sum;
    }

    copy() { return new Counter(this); }

    // Counter arithmetic (CPython: results keep only positive counts;
    // iteration order = self's keys first, then other-only keys).
    __add__(other) {
        const result = new Counter();
        for (const [k, v] of __pyFnCall(__pyExcHost(this.entries), this)) {
            const nv = pyAdd(v, __pyFnCall(__pyExcHost(other.has), other, k) ? __pyFnCall(__pyExcHost(other.get), other, k) : 0);
            if (pyGt(nv, 0)) result.set(k, nv);
        }
        for (const [k, v] of __pyFnCall(__pyExcHost(other.entries), other)) {
            if (!__pyFnCall(__pyExcHost(this.has), this, k) && pyGt(v, 0)) result.set(k, v);
        }
        return result;
    }

    __sub__(other) {
        const result = new Counter();
        for (const [k, v] of __pyFnCall(__pyExcHost(this.entries), this)) {
            const nv = pySub(v, __pyFnCall(__pyExcHost(other.has), other, k) ? __pyFnCall(__pyExcHost(other.get), other, k) : 0);
            if (pyGt(nv, 0)) result.set(k, nv);
        }
        for (const [k, v] of __pyFnCall(__pyExcHost(other.entries), other)) {
            if (!__pyFnCall(__pyExcHost(this.has), this, k) && pyLt(v, 0)) result.set(k, pySub(0, v)); // CPython: `0 - count`
        }
        return result;
    }

    __and__(other) {
        const result = new Counter();
        for (const [k, v] of __pyFnCall(__pyExcHost(this.entries), this)) {
            const ov = __pyFnCall(__pyExcHost(other.has), other, k) ? __pyFnCall(__pyExcHost(other.get), other, k) : 0;
            const nv = v < ov ? v : ov;
            if (nv > 0) result.set(k, nv);
        }
        return result;
    }

    __or__(other) {
        const result = new Counter();
        for (const [k, v] of __pyFnCall(__pyExcHost(this.entries), this)) {
            const ov = __pyFnCall(__pyExcHost(other.has), other, k) ? __pyFnCall(__pyExcHost(other.get), other, k) : 0;
            const nv = v > ov ? v : ov;
            if (nv > 0) result.set(k, nv);
        }
        for (const [k, v] of __pyFnCall(__pyExcHost(other.entries), other)) {
            if (!__pyFnCall(__pyExcHost(this.has), this, k) && v > 0) result.set(k, v);
        }
        return result;
    }

    // (CPython: `f'{self.__class__.__name__}({dict(self)!r})'`: a subclass reprs under its own name, K1)
    __repr__() {
        const name = __clsName(this, "Counter");
        if (this.size === 0) return `${name}()`;
        const parts = (($r) => __pyFnCall(__pyExcHost($r.map), $r, ([k, v]) => `${pyRepr(k)}: ${pyRepr(v)}`))(__pyFnCall(__pyExcHost(this.most_common), this));
        return `${name}({${__pyFnCall(__pyExcHost(parts.join), parts, ", ")}})`;
    }
}
// lincint K1: the CPython ancestors of a dict-backed shim class, for the C3 merge of a subclass
// (`classes.js::__pyC3`); a runtime slot, never a Python attribute
Object.defineProperty(Counter, "__pymro__", { value: ["dict"] });
/** `type(self).__name__` of a shim-class instance or of an instance of a compiled subclass of it. */
function __clsName(o, dflt) {
    const C = __pyTypeOf(o);
    const n = typeof C === "function" ? (C.__name__ !== undefined ? C.__name__ : C.name) : undefined;
    return typeof n === "string" && n !== "" ? n : dflt;
}

// The positional argument of a dict subclass's constructor (OrderedDict, defaultdict): the SAME conversion as dict()
// (a mapping, or an iterable of pairs; anything else is dict()'s TypeError / ValueError), as [key, value] pairs.
function __dictArgPairs(src) {
    if (src instanceof Map) return [...__pyFnCall(__pyExcHost(src.entries), src)];
    if (src !== null && typeof src === "object" && __pyIsKw(src)) return (($r) => __pyFnCall(__pyExcHost($r.map), $r, (k) => [k, src[k]]))(__pyOwnKeys(src));
    if (src === null) throw new TypeError_("'NoneType' object is not iterable");
    const d = pyDict(src);
    return d instanceof Map ? [...__pyFnCall(__pyExcHost(d.entries), d)] : (($r) => __pyFnCall(__pyExcHost($r.map), $r, (k) => [k, d[k]]))(__pyOwnKeys(d));
}
// An iterable for collections' constructors (CPython: PyObject_GetIter's "'T' object is not iterable").
function __needIterable(x) {
    if (typeof x === "string" || (x !== null && x !== undefined && typeof x[Symbol.iterator] === "function")) return x;
    throw new TypeError_(`'${__pyTypeName(x)}' object is not iterable`);
}
class DefaultDict extends PyDict {
    #checked = undefined; // the factory `__missing__` last classified (#763)
    static __name__ = "defaultdict"; // S3: `type(defaultdict()).__name__`
    static { __PY_STAMP_collections.own(this); } // the creation stamp of the class object (`type_new`)
    static __module__ = "collections";
    constructor(default_factory, entries) {
        super();
        // defdict_init: the factory is a callable or None
        if (default_factory !== undefined && default_factory !== null && typeof default_factory !== "function") {
            throw __pyCallableArgError("collections.defaultdict", default_factory) ?? new TypeError_("first argument must be callable or None");
        }
        this.default_factory = default_factory === undefined ? null : default_factory;
        if (entries !== undefined) {
            for (const [key, value] of __dictArgPairs(entries)) __pyFnCall(__pyExcHost(this.set), this, key, value);
        }
    }

    // pyGetItem __missing__ protocol: d[missing] creates + returns the
    // default (CPython). NOTE: plain .get(missing) does NOT create —
    // dict.get semantics are preserved (pyDictGet uses has/get).
    __missing__(key) {
        if (this.default_factory === null) {
            throw new KeyError(typeof key === "string" ? `'${key}'` : String(key));
        }
        // (a host-called coroutine function as the factory: its deferred twin, `__pyExcHostDef`)
        // (#763: a class fails here; its error carries the compiler's key. The factory is classified once per value
        // it holds: `#checked` is the last factory found callable as a function)
        if (!(#checked in this && this.#checked === this.default_factory)) {
            const e = __pyCallableArgError("collections.defaultdict", this.default_factory);
            if (e !== undefined) throw e;
            if (#checked in this) this.#checked = this.default_factory;
        }
        const value = __pyExcHost(this.default_factory)();
        __pyFnCall(__pyExcHost(this.set), this, key, value);
        return value;
    }

    copy() { return new DefaultDict(this.default_factory, this); }

    // #257: CPython repr is `defaultdict(<factory>, {..})`, not a plain dict.
    // The factory's name is recovered by probing its result type (pure for the
    // builtin factories int/list/dict/set/str — the common case); a factory
    // with side effects would run once here (repr only). `float` reads as
    // `int` (a whole float is the same JS number — the documented D1 residual).
    __factoryName() {
        try {
            const v = __pyFnCall(__pyExcHost(this.default_factory), this);
            if (typeof v === "boolean") return "bool";
            if (typeof v === "number") return Number.isInteger(v) ? "int" : "float";
            if (typeof v === "string") return "str";
            if (Array.isArray(v)) return "list";
            if (v instanceof Set) return "set";
            if (v instanceof Map || (v && typeof v === "object")) return "dict";
        } catch (_e) { /* fall through */ }
        return "function";
    }
    __repr__() {
        const f = this.default_factory === null ? "None" : `<class '${__pyFnCall(__pyExcHost(this.__factoryName), this)}'>`;
        const parts = [];
        for (const [k, v] of __pyFnCall(__pyExcHost(this.entries), this)) parts.push(`${pyRepr(k)}: ${pyRepr(v)}`);
        return `defaultdict(${f}, {${parts.join(", ")}})`;
    }
}

// Python spells the constructor lowercase; the codegen's `new`-insertion
// heuristic is capitalization-based, so expose a plain factory function.
export function defaultdict(default_factory, entries) {
    return new DefaultDict(default_factory, entries);
}
defaultdict.class = DefaultDict;

class Deque {

    #pymade = __PY_STAMP_collections.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)
    static __name__ = "deque"; // S3
    static { __PY_STAMP_collections.own(this); } // the creation stamp of the class object (`type_new`)
    static __module__ = "collections";
    constructor(iterable, maxlen) {
        if (__isKwargs(maxlen, "maxlen")) maxlen = maxlen.maxlen;
        // deque_init: maxlen is None or an int ("an integer is required"), not negative; the iterable is iterated
        if (maxlen !== undefined && maxlen !== null) {
            try { maxlen = __pyAsIndexInt(maxlen); } catch (e) { if (e instanceof TypeError_) throw new TypeError_("an integer is required"); throw e; }
            if (typeof maxlen === "bigint") maxlen = Number(maxlen);
            if (maxlen < 0) throw new ValueError("maxlen must be non-negative");
        }
        this._data = iterable === undefined ? [] : [...__needIterable(iterable)];
        this.maxlen = maxlen === undefined || maxlen === null ? null : maxlen;
        if (this.maxlen !== null) {
            while (this._data.length > this.maxlen) __pyFnCall(__pyExcHost(this._data.shift), this._data);
        }
    }

    append(x) {
        __pyFnCall(__pyExcHost(this._data.push), this._data, x);
        if (this.maxlen !== null && this._data.length > this.maxlen) __pyFnCall(__pyExcHost(this._data.shift), this._data);
    }

    // The codegen lowers Python `.append(x)` to JS `.push(x)` and
    // `.extend(xs)` to `.push(...xs)` (list idiom) — alias push so deques
    // survive that lowering, including maxlen trimming.
    push(...items) {
        for (const x of items) __pyFnCall(__pyExcHost(this.append), this, x);
    }

    appendleft(x) {
        __pyFnCall(__pyExcHost(this._data.unshift), this._data, x);
        if (this.maxlen !== null && this._data.length > this.maxlen) __pyFnCall(__pyExcHost(this._data.pop), this._data);
    }

    pop() {
        if (this._data.length === 0) throw new IndexError("pop from an empty deque");
        return __pyFnCall(__pyExcHost(this._data.pop), this._data);
    }

    popleft() {
        if (this._data.length === 0) throw new IndexError("pop from an empty deque");
        return __pyFnCall(__pyExcHost(this._data.shift), this._data);
    }

    extend(iterable) {
        for (const item of iterable) __pyFnCall(__pyExcHost(this.append), this, item);
    }

    extendleft(iterable) {
        for (const item of iterable) __pyFnCall(__pyExcHost(this.appendleft), this, item);
    }

    rotate(n = 1) {
        if (this._data.length === 0) return;
        n = n % this._data.length;
        if (n > 0) {
            const tail = __pyFnCall(__pyExcHost(this._data.splice), this._data, -n);
            __pyFnCall(__pyExcHost(this._data.unshift), this._data, ...tail);
        } else if (n < 0) {
            const head = __pyFnCall(__pyExcHost(this._data.splice), this._data, 0, -n);
            __pyFnCall(__pyExcHost(this._data.push), this._data, ...head);
        }
    }

    clear() { this._data = []; }

    count(x) {
        return __pyFnCall(__pyExcHost(this._data.filter), this._data, item => item === x).length;
    }

    index(x, start = 0, stop) {
        stop = stop === undefined ? this._data.length : stop;
        for (let i = start; i < stop; i++) {
            if (this._data[i] === x) return i;
        }
        throw new ValueError(`${pyRepr(x)} is not in deque`);
    }

    remove(x) {
        const idx = __pyFnCall(__pyExcHost(this._data.indexOf), this._data, x);
        if (idx === -1) throw new ValueError("deque.remove(x): x not in deque");
        __pyFnCall(__pyExcHost(this._data.splice), this._data, idx, 1);
    }

    reverse() { __pyFnCall(__pyExcHost(this._data.reverse), this._data); }

    // jsc1 R2 (#532 / #543): CPython's deque_insert -- METH_FASTCALL "nO:insert" (the index protocol to a
    // Py_ssize_t, list.insert's clamp), and a full bounded deque refuses before any index is applied.
    insert(i, x) {
        const argc = arguments.length;
        if (argc > 0 && __pyIsKw(arguments[argc - 1])) throw new TypeError_("deque.insert() takes no keyword arguments");
        if (argc !== 2) throw new TypeError_(`insert expected 2 arguments, got ${argc}`);
        let n = __pyAsIndexInt(i);
        if (typeof n === "bigint") {
            if (n > 9223372036854775807n || n < -9223372036854775808n) throw new OverflowError("Python int too large to convert to C ssize_t");
            n = Number(n);
        }
        const len = this._data.length;
        if (this.maxlen !== null && len >= this.maxlen) throw new IndexError("deque already at its maximum size");
        if (n < 0) { n += len; if (n < 0) n = 0; } else if (n > len) n = len;
        __pyFnCall(__pyExcHost(this._data.splice), this._data, n, 0, x);
        return null;
    }

    copy() { return new Deque(this._data, this.maxlen); }

    // A.11 R20: CPython's deque index contract — an int (bool ⊂ int), never
    // a slice (`sequence index must be integer, not 'slice'`); the three
    // item protocols share the ONE validator.
    __index(i) {
        if (i instanceof PySlice) throw new TypeError_("sequence index must be integer, not 'slice'");
        const n0 = typeof i === "boolean" ? (i ? 1 : 0) : typeof i === "bigint" ? Number(i) : i;
        if (typeof n0 !== "number" || !Number.isInteger(n0) || (i !== null && typeof i === "object")) {
            throw new TypeError_(`sequence index must be integer, not '${__pyTypeName(i)}'`);
        }
        const n = this._data.length;
        const idx = n0 < 0 ? n0 + n : n0;
        if (idx < 0 || idx >= n) throw new IndexError("deque index out of range");
        return idx;
    }

    __getitem__(i) {
        return this._data[__pyFnCall(__pyExcHost(this.__index), this, i)];
    }

    __setitem__(i, v) {
        this._data[__pyFnCall(__pyExcHost(this.__index), this, i)] = v;
    }

    __delitem__(i) {
        __pyFnCall(__pyExcHost(this._data.splice), this._data, __pyFnCall(__pyExcHost(this.__index), this, i), 1);
    }

    __contains__(x) { return __pyFnCall(__pyExcHost(this._data.some), this._data, (item) => __pyEqBool(item, x)); }

    // A.11 R20: deque equality / ordering is element-wise (lexicographic,
    // like a list) against another deque only; `d * n` repeats within maxlen.
    __eq__(o) {
        if (!(o instanceof Deque)) return false;
        if (o._data.length !== this._data.length) return false;
        for (let i = 0; i < this._data.length; i++) if (!__pyEqBool(this._data[i], o._data[i])) return false;
        return true;
    }
    __ne__(o) { return !__pyFnCall(__pyExcHost(this.__eq__), this, o); }
    __cmp(o, name) {
        if (!(o instanceof Deque)) {
            throw new TypeError_(`'${name}' not supported between instances of 'collections.deque' and '${__pyTypeName(o)}'`);
        }
        return o._data;
    }
    __lt__(o) { return pyLt(this._data, __pyFnCall(__pyExcHost(this.__cmp), this, o, "<")); }
    __le__(o) { return pyLe(this._data, __pyFnCall(__pyExcHost(this.__cmp), this, o, "<=")); }
    __gt__(o) { return pyGt(this._data, __pyFnCall(__pyExcHost(this.__cmp), this, o, ">")); }
    __ge__(o) { return pyGe(this._data, __pyFnCall(__pyExcHost(this.__cmp), this, o, ">=")); }
    __mul__(n) {
        const k = typeof n === "boolean" ? (n ? 1 : 0) : typeof n === "bigint" ? Number(n) : n;
        if (typeof k !== "number" || !Number.isInteger(k)) {
            throw new TypeError_(`can't multiply sequence by non-int of type '${__pyTypeName(n)}'`);
        }
        const out = new Deque([], this.maxlen);
        for (let i = 0; i < k; i++) out.extend(this._data);
        return out;
    }
    __rmul__(n) { return __pyFnCall(__pyExcHost(this.__mul__), this, n); }

    // #271: `bool(deque())` / `if q:` — pyBool consults __len__, so an empty
    // deque was truthy without it (a deque is otherwise a generic object).
    __len__() { return this._data.length; }

    get length() { return this._data.length; }

    *[Symbol.iterator]() { yield* this._data; }

    __repr__() {
        const body = `[${(($r) => __pyFnCall(__pyExcHost($r.join), $r, ", "))(__pyFnCall(__pyExcHost(this._data.map), this._data, pyRepr))}]`;
        return this.maxlen !== null ? `deque(${body}, maxlen=${this.maxlen})` : `deque(${body})`;
    }
}

// Lowercase factory — see defaultdict note above.
// the classes behind the `deque` / `defaultdict` factories, under their CPython names (the owner of an
// instance's attribute reads in the inclusion table).
__lincRegisterClass(Deque, "collections.deque");
__lincRegisterClass(DefaultDict, "collections.defaultdict");
export function deque(iterable, maxlen) {
    // A.11 R20: `deque(maxlen=3)` — the keyword carrier arrives FIRST when
    // there is no positional iterable.
    if (__isKwargs(iterable, "maxlen")) { maxlen = iterable; iterable = undefined; }
    return new Deque(iterable, maxlen);
}
deque.class = Deque;
// jsc1 R2: the unbound methods `deque.insert(d, 0, 5)` (the factory stands in for the type object): each
// checks its receiver like CPython's method descriptor, then calls the bound method.
for (const name of Object.getOwnPropertyNames(Deque.prototype)) {
    const desc = Object.getOwnPropertyDescriptor(Deque.prototype, name);
    if (name === "constructor" || __pyFnCall(__pyExcHost(name.startsWith), name, "_") || name === "push" || typeof desc.value !== "function") continue;
    if (Object.prototype.hasOwnProperty.call(deque, name)) continue;
    Object.defineProperty(deque, name, {
        value: function (self, ...args) {
            if (!(self instanceof Deque)) {
                throw new TypeError_(arguments.length === 0
                    ? `unbound method deque.${name}() needs an argument`
                    : `descriptor '${name}' for 'collections.deque' objects doesn't apply to a '${__pyTypeName(self)}' object`);
            }
            return __pyFnApply(__pyExcHost(Deque.prototype[name]), self, args);
        },
        writable: true, configurable: true, enumerable: false,
    });
}

export class OrderedDict extends PyDict {
    static __name__ = "OrderedDict"; // S3
    static { __PY_STAMP_collections.own(this); } // the creation stamp of the class object (`type_new`)
    static __module__ = "collections";
    constructor(entries) {
        super();
        if (entries !== undefined) {
            for (const [key, value] of __dictArgPairs(entries)) __pyFnCall(__pyExcHost(this.set), this, key, value);
        }
    }

    move_to_end(key, last = true) {
        if (__isKwargs(last, "last")) last = last.last;
        if (!__pyFnCall(__pyExcHost(this.has), this, key)) {
            throw new KeyError(typeof key === "string" ? `'${key}'` : String(key));
        }
        const value = __pyFnCall(__pyExcHost(this.get), this, key);
        __pyFnCall(__pyExcHost(this.delete), this, key);
        if (last) {
            __pyFnCall(__pyExcHost(this.set), this, key, value);
        } else {
            const entries = [...__pyFnCall(__pyExcHost(this.entries), this)];
            __pyFnCall(__pyExcHost(this.clear), this);
            __pyFnCall(__pyExcHost(this.set), this, key, value);
            for (const [k, v] of entries) __pyFnCall(__pyExcHost(this.set), this, k, v);
        }
    }

    popitem(last = true) {
        if (__isKwargs(last, "last")) last = last.last;
        if (this.size === 0) throw new KeyError("'dictionary is empty'");
        const entries = [...__pyFnCall(__pyExcHost(this.entries), this)];
        const [key, value] = last ? entries[entries.length - 1] : entries[0];
        __pyFnCall(__pyExcHost(this.delete), this, key);
        return __tup([key, value]);
    }

    copy() { return new OrderedDict(this); }

    // A.11 R18: `OrderedDict.fromkeys(iterable[, value])` returns an OrderedDict.
    static fromkeys(iterable, value) {
        const out = new OrderedDict();
        const v = value === undefined ? null : value;
        for (const k of iterable) out.set(k, v);
        return out;
    }

    // A.11 R20: equality against another OrderedDict is ORDER-SENSITIVE
    // (CPython); against any other mapping it is plain dict equality.
    __eq__(o) {
        if (o === null || typeof o !== "object") return false;
        if (o instanceof OrderedDict) {
            if (o.size !== this.size) return false;
            const a = [...__pyFnCall(__pyExcHost(this.entries), this)], b = [...__pyFnCall(__pyExcHost(o.entries), o)];
            for (let i = 0; i < a.length; i++) {
                if (!__pyEqBool(a[i][0], b[i][0]) || !__pyEqBool(a[i][1], b[i][1])) return false;
            }
            return true;
        }
        const ents = __pyMappingEntries(o);
        if (ents === null || ents === undefined) return false;
        if (ents.length !== this.size) return false;
        for (const [k, v] of ents) {
            if (!__pyFnCall(__pyExcHost(this.has), this, k) || !__pyEqBool(__pyFnCall(__pyExcHost(this.get), this, k), v)) return false;
        }
        return true;
    }
    __ne__(o) { return !__pyFnCall(__pyExcHost(this.__eq__), this, o); }

    __repr__() {
        // CPython 3.12 repr: OrderedDict({'b': 2, 'a': 1}), under `type(self).__name__` (K1)
        const name = __clsName(this, "OrderedDict");
        if (this.size === 0) return `${name}()`;
        const parts = [];
        for (const [k, v] of __pyFnCall(__pyExcHost(this.entries), this)) parts.push(`${pyRepr(k)}: ${pyRepr(v)}`);
        return `${name}({${parts.join(", ")}})`;
    }
}
Object.defineProperty(OrderedDict, "__pymro__", { value: ["dict"] });

// Generic accessors over a single underlying mapping. A ChainMap's maps may
// be plain-object dicts (`{'a': 1}` — string keys) or Map-backed PyDicts
// (non-string keys); handle both shapes uniformly.
// A.11 K1 r3 (B-r2-4): a plain-object map holds str keys only -- its probe goes
// through THE plain-dict key authority (a non-str key is absent, never a
// stringified hit), its write through THE write primitive (loud on a non-str key).
// lincint M12: CPython's ChainMap does not validate its maps: each operation asks the map the
// ordinary protocol question (`key in m`, `m[key]`, iteration through `dict.fromkeys(m)`), so a list, a str or an
// iterator "map" answers with its ELEMENTS and an int raises CPython's TypeError when it is first asked. A dict
// (either representation) keeps the direct accessors below; anything else goes through the runtime's authorities
// (the old helpers read a non-dict as a plain JS object: `ChainMap([5])` iterated the index names `'0'`).
function __cmIsDict(m) {
    return m instanceof Map || (m !== null && typeof m === "object" && Object.getPrototypeOf(m) === Object.prototype);
}
function __cmHas(m, k) {
    if (m instanceof Map) return m.has(k);
    if (!__cmIsDict(m)) return pyContains(m, k);
    const pk = __pyPlainKey(k, m);
    return pk !== undefined && Object.prototype.hasOwnProperty.call(m, pk);
}
function __cmGet(m, k) {
    return (m instanceof Map) ? m.get(k) : m[__pyPlainKey(k, m)];
}
function __cmKeys(m) {
    if (m instanceof Map) return [...m.keys()];
    if (!__cmIsDict(m)) return pyListOf(m); // (`dict.fromkeys(m)`: TypeError for a value that is not iterable)
    return __pyOwnKeys(m); // #490s R-D: insertion order
}

// #284: collections.ChainMap — a single view over multiple mappings. Lookups
// search the maps left-to-right (FIRST map wins for a value); mutations act on
// the first map only. CPython builds its key view by updating a fresh dict from
// `reversed(self.maps)` (`dict.fromkeys`), so a key's POSITION is set by the
// last (right-most) map that contains it while its VALUE comes from the first
// (left-most) — verified against CPython 3.12. Not a Map subclass: it is a view,
// not a dict, and mutation must land in maps[0], not a merged copy.
export class ChainMap {
    #pymade = __PY_STAMP_collections.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)
    static __name__ = "ChainMap"; // S3
    static { __PY_STAMP_collections.own(this); } // the creation stamp of the class object (`type_new`)
    static __module__ = "collections";
    constructor(...maps) {
        // CPython: `ChainMap()` with no args wraps a single empty dict.
        // A.11 K1 r3: the implicit empty dict is a PyDict (holds any key), as `{}` is.
        this.maps = maps.length === 0 ? [new PyDict()] : maps;
    }

    // Lib/collections/__init__.py::ChainMap.__getitem__: `mapping[key]` of each map, a KeyError moves on
    __getitem__(key) {
        for (const m of this.maps) {
            if (__cmIsDict(m)) {
                if (__cmHas(m, key)) return __cmGet(m, key);
                continue;
            }
            try {
                return pyGetItem(m, key);
            } catch (e) {
                if (!(e instanceof KeyError)) throw e;
            }
        }
        throw new KeyError(key);
    }

    // `self[key] if key in self else default`
    get(key, defaultValue = null) {
        return __pyFnCall(__pyExcHost(this.__contains__), this, key) ? __pyFnCall(__pyExcHost(this.__getitem__), this, key) : defaultValue;
    }

    __contains__(key) {
        for (const m of this.maps) if (__cmHas(m, key)) return true;
        return false;
    }

    // `any(self.maps)`
    __bool__() {
        for (const m of this.maps) if (pyBool(m)) return true;
        return false;
    }

    // Unique keys in CPython view order (right-most map first-seen — see class
    // note). Backs keys()/values()/items()/__iter__/__len__.
    __keyList() {
        const seen = new Set();
        const order = [];
        for (let i = this.maps.length - 1; i >= 0; i--) {
            for (const k of __cmKeys(this.maps[i])) {
                if (!seen.has(k)) { seen.add(k); order.push(k); }
            }
        }
        return order;
    }

    keys() { return __pyFnCall(__pyExcHost(this.__keyList), this); }
    values() { return (($r) => __pyFnCall(__pyExcHost($r.map), $r, (k) => __pyFnCall(__pyExcHost(this.__getitem__), this, k)))(__pyFnCall(__pyExcHost(this.__keyList), this)); }
    items() { return (($r) => __pyFnCall(__pyExcHost($r.map), $r, (k) => __tup([k, __pyFnCall(__pyExcHost(this.__getitem__), this, k)])))(__pyFnCall(__pyExcHost(this.__keyList), this)); }
    // pyDictItems lowering probes `.entries()`; mirror items() so `dict()` and
    // `.items()` both yield tuple-marked pairs regardless of dispatch path.
    entries() { return __pyFnCall(__pyExcHost(this.items), this); }

    __len__() { return __pyFnCall(__pyExcHost(this.__keyList), this).length; }

    // `__iter__` builds the key dict when it is CALLED (a map that is not iterable raises here, not at the first
    // `next`), and returns that dict's key iterator
    __iter__() { return pyIter(__pyFnCall(__pyExcHost(this.__keyDict), this)); }
    [Symbol.iterator]() { return __pyFnCall(__pyExcHost(this.__iter__), this); }
    __keyDict() {
        const d = new PyDict();
        for (const k of __pyFnCall(__pyExcHost(this.__keyList), this)) __pyFnCall(__pyExcHost(d.set), d, k, null);
        return d;
    }

    // Mutating ops target the FIRST map only (CPython).
    __setitem__(key, value) {
        const m = this.maps[0];
        if (m instanceof Map) m.set(key, value); else __pyDictWrite(m, key, value);
    }
    __delitem__(key) {
        const m = this.maps[0];
        if (__cmHas(m, key)) {
            if (m instanceof Map) m.delete(key); else delete m[__pyPlainKey(key, m)];
            return;
        }
        throw new KeyError(`Key not found in the first mapping: ${pyRepr(key)}`);
    }

    // new_child(m=None): new ChainMap with `m` (or a fresh empty dict) prepended.
    new_child(m) {
        return new ChainMap(m === undefined || m === null ? new PyDict() : m, ...this.maps);
    }
    // parents: a ChainMap over maps[1:] (skips the first map).
    get parents() {
        return new ChainMap(...__pyFnCall(__pyExcHost(this.maps.slice), this.maps, 1));
    }

    __repr__() {
        return `ChainMap(${(($r) => __pyFnCall(__pyExcHost($r.join), $r, ", "))(__pyFnCall(__pyExcHost(this.maps.map), this.maps, pyRepr))})`;
    }
    toString() { return __pyFnCall(__pyExcHost(this.__repr__), this); }
}

const __NT_KEYWORDS = new Set(["False", "None", "True", "and", "as", "assert", "async", "await", "break",
    "class", "continue", "def", "del", "elif", "else", "except", "finally", "for", "from", "global", "if",
    "import", "in", "is", "lambda", "nonlocal", "not", "or", "pass", "raise", "return", "try", "while",
    "with", "yield"]);
export function namedtuple(name, fields, kw) {
    // #490 S2: namedtuple(typename, field_names, *, rename=False,
    // defaults=None, module=None) — the keywords BIND (never silently drop).
    const opts = __pyIsKw(kw) ? kw : {};
    if (typeof fields === "string") {
        // CPython: field_names.replace(',', ' ').split() -- Python whitespace (the generated isspace class through
        // str.split), never JS \s (A.4-U V-U6: U+FEFF is not Python space; U+001C..U+001F and U+0085 are).
        fields = pyStrSplit(fields.replaceAll(",", " "));
    } else {
        // A.11 R20: `field_names` must be an iterable of strings (CPython:
        // `'int' object is not iterable`).
        if (fields === null || fields === undefined || typeof fields[Symbol.iterator] !== "function") {
            throw new TypeError_(`'${__pyTypeName(fields)}' object is not iterable`);
        }
        fields = Array.from(fields, (f) => pyStr(f));
    }
    // Lib/collections/__init__.py::namedtuple: `typename = str(typename)`; the type name and every field name is an
    // identifier and not a keyword; then (unless `rename`) no field starts with '_' and none repeats
    name = pyStr(name);
    if (opts.rename) {
        const seen = new Set();
        fields = __pyFnCall(__pyExcHost(fields.map), fields, (f, i) => {
            const bad = !/^[A-Za-z_][A-Za-z0-9_]*$/.test(f) || __NT_KEYWORDS.has(f) || __pyFnCall(__pyExcHost(f.startsWith), f, "_") || seen.has(f);
            seen.add(f);
            return bad ? `_${i}` : f;
        });
    }
    for (const n of [name, ...fields]) {
        if (!pyStrIsidentifier(n)) throw new ValueError(`Type names and field names must be valid identifiers: ${pyRepr(n)}`);
        if (__NT_KEYWORDS.has(n)) throw new ValueError(`Type names and field names cannot be a keyword: ${pyRepr(n)}`);
    }
    if (!opts.rename) {
        const seen = new Set();
        for (const n of fields) {
            if (__pyFnCall(__pyExcHost(n.startsWith), n, "_")) throw new ValueError(`Field names cannot start with an underscore: ${pyRepr(n)}`);
            if (seen.has(n)) throw new ValueError(`Encountered duplicate field name: ${pyRepr(n)}`);
            seen.add(n);
        }
    }
    const dflts = opts.defaults == null ? [] : Array.from(opts.defaults);
    if (dflts.length > fields.length) throw new TypeError_("Got more default values than field names");
    const firstDefault = fields.length - dflts.length;
    // #490 S-c: construction binds through the ONE binder against the
    // CPython signature `(f1, ..., fk=d)` — positional AND keyword calls get
    // CPython's arity / missing / unexpected-keyword TypeErrors (the old
    // constructor built `P(y=5)` as [undefined, 5] and `P(1, 2, 3)` as 3
    // fields). Array species is Array, so a slice/map never re-enters here.
    const sig = "(" + (($r) => __pyFnCall(__pyExcHost($r.join), $r, ", "))(__pyFnCall(__pyExcHost(fields.map), fields, (f, i) => (i >= firstDefault ? f + "=" : f))) + ")";
    class NT extends Array {
        #pymade = __PY_STAMP_collections.fresh(this);
        static get [Symbol.species]() { return Array; }
        constructor(...args) {
            args = __pyBindSig(name, sig, args);
            for (let i = firstDefault; i < fields.length; i++) {
                if (i >= args.length || args[i] === undefined) args[i] = dflts[i - firstDefault];
            }
            // Array(n) with ONE numeric argument would make n holes — build
            // the elements explicitly instead.
            super();
            for (let i = 0; i < fields.length; i++) this.push(args[i]);
            for (let i = 0; i < fields.length; i++) {
                Object.defineProperty(this, fields[i], {
                    get: () => this[i],
                    // A.11 R20: a namedtuple field is read-only (CPython:
                    // AttributeError "can't set attribute").
                    set: (_v) => { throw new AttributeError("can't set attribute"); },
                    enumerable: false,
                });
            }
        }
        __repr__() {
            const parts = (($r) => __pyFnCall(__pyExcHost($r.join), $r, ", "))(__pyFnCall(__pyExcHost(fields.map), fields, (f, i) => `${f}=${pyRepr(this[i])}`));
            return `${name}(${parts})`;
        }
        toString() { return __pyFnCall(__pyExcHost(this.__repr__), this); }
        _asdict() {
            const obj = __pyNewDict();
            __pyFnCall(__pyExcHost(fields.forEach), fields, (f, i) => { obj[f] = this[i]; });
            return __pyDictBrandScan(obj); // U-1b: a field value may be callable
        }
        _replace(kwargs) {
            const values = [...this];
            for (const [key, value] of Object.entries(kwargs)) {
                const idx = __pyFnCall(__pyExcHost(fields.indexOf), fields, key);
                if (idx === -1) throw new ValueError(`Got unexpected field names: ['${key}']`);
                values[idx] = value;
            }
            return new NT(...values);
        }
    }
    // branded repr R1 (#490s B4): a namedtuple IS a tuple — the tuple brand
    // lives on the class PROTOTYPE (no per-instance cost; a string key, so
    // every runtime copy recognizes it, R8). The method classifier then gives
    // it tuple semantics (`p.sort()` is AttributeError, never a list sort).
    Object.defineProperty(__PY_STAMP_collections.own(NT.prototype), "__pytuple__", { value: true, enumerable: false });
    // 609c D5 (ii): a namedtuple class IS a tuple subclass -- the builtin-subclass brand (its
    // builtin behaviour is Array's; its own methods and a user subclass's count as the class's).
    Object.defineProperty(NT.prototype, "__pysub__", { value: Array, enumerable: false });
    Object.defineProperty(NT.prototype, __PY_SUBKIND, { value: "tuple", enumerable: false });
    // a namedtuple class is a class the runtime generated for the program (the attribute gate's owner test)
    Object.defineProperty(__PY_STAMP_collections.own(NT), "__pynamedtuple__", { value: true, enumerable: false });
    NT._fields = __tup([...fields]);
    NT.__match_args__ = NT._fields; // Lib/collections/__init__.py::namedtuple: `'__match_args__': field_names`
    __PY_STAMP_collections.own(NT).__name__ = name; // A.11 R20: `type(t).__name__`, error messages name the namedtuple
    // Keyword construction `P(x=1, y=2)` binds by field name through the
    // same signature (__pyKwArgs → __pyBindSig), so a missing/extra field
    // raises like CPython instead of leaving a hole.
    __PY_STAMP_collections.own(NT).__pysig__ = sig;
    NT.__pysigname__ = name;
    if (opts.module != null) NT.__module__ = opts.module;
    const fd = __pyNewDict();
    for (let i = 0; i < dflts.length; i++) fd[fields[firstDefault + i]] = dflts[i];
    NT._field_defaults = __pyDictBrandScan(fd); // U-1b
    // CPython: an instance reads its class's attributes (`P(1)._fields`); a JS static is not inherited by instances
    for (const k of ["_fields", "_field_defaults"]) {
        Object.defineProperty(NT.prototype, k, { get() { return NT[k]; }, enumerable: false, configurable: true });
    }
    return NT;
}

// #490/#513 (R1.8): stamp every export — and its exported classes' methods —
// with its binding gate: a CPython signature (keywords bind through the ONE
// binder), a keyword-consumer flag, or nothing (keywords are LOUD, #513).
// The module's OWN namespace is walked, so a new export is stamped too.
// 609c D5 (ii): Counter / defaultdict / OrderedDict ARE dict subclasses -- the builtin-subclass
// brand (their builtin behaviour is PyDict's), so a user subclass's `__len__` / `__iter__` /
// `__getitem__` … override wins, and so do their own methods.
for (const __C of [Counter, DefaultDict, OrderedDict]) {
    Object.defineProperty(__C.prototype, "__pysub__", { value: PyDict, enumerable: false });
    Object.defineProperty(__C.prototype, __PY_SUBKIND, { value: "dict", enumerable: false });
    Object.defineProperty(__C.prototype, __PY_PLAIN, { value: false }); // (not an exact dict: runtime.js `__pyDictArm`)
}

import * as __pyStdlibSelf from "./collections.js";
import { __pyStdlibStamp, __PY_SUBKIND, __PY_PLAIN } from "../runtime.js";
__pyStdlibStamp("collections", __pyStdlibSelf, {}, ["Counter", "Counter.update", "Counter.subtract", "defaultdict", "deque(maxlen)", "OrderedDict", "OrderedDict.move_to_end(last)", "OrderedDict.popitem(last)", "namedtuple(rename, defaults, module)"]);

//# sourceMappingURL=collections.js.map
