// PythScribe standard library: fractions module
//
// fractions.Fraction, ported from CPython 3.14.7's `Lib/fractions.py` (with the methods it inherits from
// `Lib/numbers.py`: Rational.__float__, Real.__complex__ / real / imag / conjugate). Every method below transcribes
// the decision structure of the Python method its `// port:` tag names; the port table is `plans/RCA_n639.md` §5.
//
// A value is a BigInt numerator / denominator (the `_numerator` / `_denominator` slots). The `numbers` ABCs are the
// runtime's closed set of builtin types (the runtime has no `numbers` module, so no user type can register with them):
//   numbers.Rational: int (bool, int subclasses) and Fraction (and its subclasses);
//   numbers.Real:     those and float (float subclasses);
//   numbers.Complex:  those and complex (complex subclasses).
// Mixed arithmetic with a float or a complex goes through the runtime's own float / complex operators, exactly as
// `_operator_fallbacks` hands them to the `operator` functions.
//
// What is not ported is refused LOUDLY with a keyed reason (`fraction-unported: <what>`), never computed: a Rational
// whose `numerator` / `denominator` attribute (a subclass may override them) or whose `as_integer_ratio()` answers
// something other than exact ints (CPython would store that object in the slot), a `limit_denominator` bound that is
// not an int once the continued-fraction loop is needed.
import { __pyExcHost, __pyFnCall, __pyFnApply } from "../runtime.js"; // THE Python-call authority

import {
    ZeroDivisionError, ValueError, OverflowError, TypeError_, __pyTypeName, __pyFloatRatioBig, __pyUnbox, __pyNotImplemented,
    __pyMarkTuple, pyGetattr, pyHasattr, __pyCall, __pyIsClassObj, pyRound, __pyIsKw,
} from "../runtime.js";
import { __ucdClass, __ucdCodePoints, __ucdDecimal } from "../ucd.js";
import { pyBool } from "../types.js";
import {
    __pyF, __intTrueDiv, __pyIntToDec, __pyIntTextLimit, pyRepr, __norm, PyComplex, pyFloat,
    pyAdd, pySub, pyMul, pyDiv, pyFloorDiv, pyMod, pyDivmod, pyPow, pyEq, pyLt, pyLe, pyGt, pyGe, pyAbs,
    PythscribeRefused,
} from "../operators.js";

// ------------------------------------------------------------------------------------------------ helpers
// the creation stamp shared by every runtime copy (runtime.js `__pyMade`)
export const __PY_STAMP_fractions = ((k, make) => { const g = globalThis, v = g[k]; if (v !== undefined && v !== null) return v; const s = make(); try { g[k] = s; } catch { /* a global that takes no new property (non-extensible, sealed, frozen, the key read-only): this module keeps its own */ } return s; })(Symbol.for("pyths.made.stamp"), () => { // <pyths-made-stamp>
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
const _RAW = Symbol("fractions.raw"); // the internal constructor channel (`_from_coprime_ints`)
let _N, _D; // a Fraction's numerator / denominator storage (bound in the class's static block)

function _refuse(what) {
    return new PythscribeRefused(`fraction-unported: ${what}: not supported by PythScribe's fractions module yet `
        + "(see the coverage policy in docs/known-limitations.md); it is refused rather than computed inexactly. Run this code under CPython (`@py`).");
}

function _bigGcd(a, b) {
    if (a < 0n) a = -a;
    if (b < 0n) b = -b;
    while (b) [a, b] = [b, a % b];
    return a;
}
// Python's floor division / modulo of two BigInts (BigInt `/` truncates toward zero, `%` takes the dividend's sign)
function _fdiv(a, b) {
    const q = a / b;
    return (a % b !== 0n && (a < 0n) !== (b < 0n)) ? q - 1n : q;
}
function _fmod(a, b) {
    const r = a % b;
    return (r !== 0n && (r < 0n) !== (b < 0n)) ? r + b : r;
}
const _abs = (a) => (a < 0n ? -a : a);
const _int = (b) => __norm(b); // a BigInt as the runtime's Python int
const _dec = (b) => __pyIntToDec(_int(b)); // str() of an int: THE I6 authority (CPython's digit limit applies)

// The kind of an operand, as `isinstance` against the types / ABCs `Lib/fractions.py` tests:
//   "int"   isinstance(x, int): an int, a bool, an int-subclass instance (its storage); `exact` for `type(x) is int`
//   "frac"  isinstance(x, Fraction)
//   "float" isinstance(x, float): a float, the float box, a float-subclass instance
//   "cplx"  isinstance(x, complex)
//   "other" anything else
function _kind(x) {
    const t = typeof x;
    if (t === "number") return Number.isInteger(x) ? { k: "int", v: BigInt(x), exact: true } : { k: "float" };
    if (t === "bigint") return { k: "int", v: x, exact: true };
    if (t === "boolean") return { k: "int", v: x ? 1n : 0n, exact: false };
    if (x === null || t !== "object") return { k: "other" };
    if (x instanceof Fraction) return { k: "frac" };
    if (x.__pyfloat__ === true) return { k: "float" };
    if (x.__pycomplex__ === true) return { k: "cplx" };
    const sk = x[__PY_SUBKIND];
    if (sk === "int") {
        const v = __pyUnbox(x);
        return { k: "int", v: typeof v === "bigint" ? v : BigInt(v), exact: false, sub: true }; // (an int's storage: a Number or a BigInt)
    }
    if (sk === "float") return { k: "float" };
    return { k: "other" };
}
const _isRational = (o) => o.k === "int" || o.k === "frac";

/** `(x.numerator, x.denominator)` of a Rational `x` with kind `o`, as BigInts: an int / bool and an exact Fraction by
 *  their storage; a SUBCLASS instance (of int or of Fraction) through its `numerator` / `denominator` ATTRIBUTES, as
 *  CPython reads them (a subclass may override them), each of which must be an exact int. */
function _ratio(x, o) {
    if (o.k === "int" && !o.sub) return [o.v, 1n];
    if (o.k === "frac" && Object.getPrototypeOf(x) === Fraction.prototype) return [_N(x), _D(x)];
    return [_exactInt(pyGetattr(x, "numerator")), _exactInt(pyGetattr(x, "denominator"))];
}
function _exactInt(v) {
    if (typeof v === "bigint") return v;
    if (typeof v === "number" && Number.isInteger(v)) return BigInt(v);
    throw _refuse("a numerator / denominator attribute that is not an exact int");
}

/** A float operand's exact `as_integer_ratio()` (a float subclass's own method, if it overrides it, is called). */
// port: floatobject.c:float_as_integer_ratio (OverflowError for an infinity, ValueError for a NaN)
function _floatRatio(x) {
    const v = typeof x === "number" ? x : x.__pyfloat__ === true ? __pyFnCall(__pyExcHost(x.valueOf), x) : undefined;
    if (v === undefined) return _callRatio(x);
    if (v !== v) throw new ValueError("cannot convert NaN to integer ratio");
    if (v === Infinity || v === -Infinity) throw new OverflowError("cannot convert Infinity to integer ratio");
    return __pyFloatRatioBig(v);
}
/** `x.as_integer_ratio()` through the attribute protocol; the pair must be two exact ints. */
function _callRatio(x) {
    const r = __pyCall(pyGetattr(x, "as_integer_ratio"), []);
    const items = [...r];
    if (items.length !== 2) {
        throw new ValueError(items.length > 2 ? `too many values to unpack (expected 2, got ${items.length})`
            : `not enough values to unpack (expected 2, got ${items.length})`);
    }
    return items.map((v) => {
        if (typeof v === "bigint") return v;
        if (typeof v === "number" && Number.isInteger(v)) return BigInt(v);
        throw _refuse("an as_integer_ratio() answering a value that is not an exact int");
    });
}
/** `isinstance(x, type)`: a class object or a builtin type singleton. */
const _isType = (x) => typeof x === "function" && (x.__pytype__ === true || __pyIsClassObj(x));
/** `isinstance(x, float) or (not isinstance(x, type) and hasattr(x, 'as_integer_ratio'))` */
const _hasRatio = (x, o) => o.k === "float" || (!_isType(x) && x !== null && x !== undefined && pyHasattr(x, "as_integer_ratio") === true);

/** `isinstance(dec, decimal.Decimal)` without importing decimal.js (decimal.js imports this module): the runtime's
 *  Decimal class (named `Decimal`, a runtime class -- no compiled-class `__mro__` -- with Decimal's `quantize`)
 *  anywhere in the value's class chain. */
function _isDecimal(x) {
    if (x === null || typeof x !== "object") return false;
    for (let p = Object.getPrototypeOf(x); p !== null; p = Object.getPrototypeOf(p)) {
        const C = p.constructor;
        if (typeof C === "function" && C.name === "Decimal" && !Object.prototype.hasOwnProperty.call(C, "__mro__")
            && typeof p.quantize === "function") return true;
    }
    return false;
}

// ------------------------------------------------------------------------------------------------ argument binding
// port: ceval.c:initialize_locals for the Python `def`s of Lib/fractions.py: `params` lists the positional parameters
// AFTER the receiver as [name, default] (a default of `_REQ` is required), `po` the count of positional-only ones;
// `args` is the call's arguments (a trailing marked keyword carrier included). The order of the checks and the texts
// are CPython's: an unexpected / positional-only / repeated keyword, then too many positional arguments, then the
// missing ones; the receiver is counted in every count, as CPython counts `self` / `cls`.
const _REQ = Symbol("fractions.required");
// (every Fraction method has at most ONE required parameter, so CPython's list of several missing names never arises)
function _argList(names) {
    return `1 required positional argument: '${names[0]}'`;
}
function _bind(qual, params, args, po = 0) {
    let n = args.length;
    let bag = null;
    if (n > 0 && __pyIsKw(args[n - 1])) { bag = args[n - 1]; n--; }
    const out = new Array(params.length);
    const np = Math.min(n, params.length);
    for (let i = 0; i < np; i++) out[i] = args[i];
    if (bag !== null) {
        const poPassed = [];
        for (const k of Object.keys(bag)) {
            const idx = params.findIndex((p) => p[0] === k);
            if (idx < 0 || idx < po) {
                if (idx >= 0) { poPassed.push(k); continue; }
                throw new TypeError_(`${qual}() got an unexpected keyword argument '${k}'`);
            }
            if (idx < np) throw new TypeError_(`${qual}() got multiple values for argument '${k}'`);
            out[idx] = bag[k];
        }
        if (poPassed.length > 0) {
            throw new TypeError_(`${qual}() got some positional-only arguments passed as keyword arguments: '${poPassed.join(", ")}'`);
        }
    }
    const req = 1 + params.filter((p) => p[1] === _REQ).length, tot = 1 + params.length;
    if (n > params.length) {
        const takes = req === tot ? `${tot} positional argument${tot === 1 ? "" : "s"}` : `from ${req} to ${tot} positional arguments`;
        throw new TypeError_(`${qual}() takes ${takes} but ${n + 1} were given`); // (the receiver counts: never 1)
    }
    const missing = [];
    for (let i = 0; i < params.length; i++) {
        if (!(i in out) || out[i] === undefined) {
            if (params[i][1] === _REQ) missing.push(params[i][0]);
            else out[i] = params[i][1];
        }
    }
    if (missing.length > 0) throw new TypeError_(`${qual}() missing ${_argList(missing)}`);
    return out;
}

// ------------------------------------------------------------------------------------------------ hashing
// port: fractions.py:_hash_algorithm (sys.hash_info: modulus 2**61 - 1, inf 314159)
const _PyHASH_MODULUS = (1n << 61n) - 1n;
const _PyHASH_INF = 314159n;
function _modInverse(a, m) { // pow(a, -1, m) for gcd(a, m) == 1
    let [r0, r1, s0, s1] = [a, m, 1n, 0n];
    while (r1 !== 0n) {
        const q = r0 / r1;
        [r0, r1] = [r1, r0 - q * r1];
        [s0, s1] = [s1, s0 - q * s1];
    }
    return _fmod(s0, m);
}
const _hashCache = new Map(); // lru_cache(maxsize=1 << 14): unobservable (numerator -> denominator -> hash)
let _hashCacheSize = 0;
function _hashAlgorithm(numerator, denominator) {
    const row = _hashCache.get(numerator);
    const hit = row === undefined ? undefined : __pyFnCall(__pyExcHost(row.get), row, denominator);
    if (hit !== undefined) return hit;
    let hash_;
    // pow(denominator, -1, P) raises ValueError exactly when P divides the denominator (P is prime)
    if (_fmod(denominator, _PyHASH_MODULUS) === 0n) {
        hash_ = _PyHASH_INF;
    } else {
        const dinv = _modInverse(_fmod(denominator, _PyHASH_MODULUS), _PyHASH_MODULUS);
        hash_ = ((_abs(numerator) % _PyHASH_MODULUS) * dinv) % _PyHASH_MODULUS; // hash(hash(abs(n)) * dinv)
    }
    let result = numerator >= 0n ? hash_ : -hash_;
    if (result === -1n) result = -2n;
    const r = _int(result);
    if (_hashCacheSize >= (1 << 14)) { _hashCache.clear(); _hashCacheSize = 0; }
    let r2 = _hashCache.get(numerator);
    if (r2 === undefined) _hashCache.set(numerator, r2 = new Map());
    __pyFnCall(__pyExcHost(r2.set), r2, denominator, r);
    _hashCacheSize++;
    return r;
}

// ------------------------------------------------------------------------------------------------ the string form
// A.4-U (spec 25-09-26-lib-full-unicode-strings, requirements 3.4c; D-S4c/D-L3/D-L3g): Lib/fractions.py's
// _RATIONAL_FORMAT, compiled once from the PINNED `isspace` / `isdecimal` classes (ucd.js __ucdClass; never JS
// \s/\d, which admit U+FEFF / miss \x1c and are ASCII-only), `u` flag, the same alternation order (both engines
// backtrack with ordered alternation), anchored at both ends (CPython's \A ... \z); IGNORECASE only touches `E`.
// Each captured group goes through int() (the decimal table); the message quotes repr(s).
let _RATIONAL_RE = null;
function _rationalRe() {
    if (_RATIONAL_RE) return _RATIONAL_RE;
    const S = `[${__ucdClass("space")}]`, D = `[${__ucdClass("decimal")}]`;
    const G = `${D}+(?:_${D}+)*`;
    _RATIONAL_RE = new RegExp(`^${S}*([-+]?)(?=${D}|\\.${D})(${D}*|${G})`
        + `(?:(?:${S}*/${S}*(${G}))?|(?:\\.(${D}*|${G}))?(?:[eE]([-+]?${G}))?)${S}*$`, "u");
    return _RATIONAL_RE;
}
// int() of a captured group: its cps' decimal values (ASCII or not), `_` dropped; I6's digit limit per group
function _groupInt(g) {
    let digits = "";
    for (const cp of __ucdCodePoints(g)) {
        if (cp === 0x5F) continue;
        digits += String.fromCharCode(0x30 + (cp < 0x80 ? cp - 0x30 : __ucdDecimal(cp)));
    }
    __pyIntTextLimit(digits.length);
    return BigInt(digits === "" ? "0" : digits);
}
// port: fractions.py:Fraction.__new__ (the str branch); answers the UNNORMALISED pair
function _fractionFromString(raw) {
    const m = (($r) => __pyFnCall(__pyExcHost($r.exec), $r, raw))(_rationalRe());
    if (m === null) throw new ValueError(`Invalid literal for Fraction: ${pyRepr(raw)}`);
    let numerator = _groupInt(m[2] || "0");
    let denominator;
    if (m[3]) {
        denominator = _groupInt(m[3]);
    } else {
        denominator = 1n;
        if (m[4]) {
            const n = (($r) => __pyFnCall(__pyExcHost($r.filter), $r, (c) => c !== 0x5F))(__ucdCodePoints(m[4])).length;
            const scale = 10n ** BigInt(n);
            numerator = numerator * scale + _groupInt(m[4]);
            denominator *= scale;
        }
        if (m[5]) {
            const neg = m[5][0] === "-";
            const e = _groupInt(neg || m[5][0] === "+" ? __pyFnCall(__pyExcHost(m[5].slice), m[5], 1) : m[5]);
            if (!neg) numerator *= 10n ** e;
            else denominator *= 10n ** e;
        }
    }
    if (m[1] === "-") numerator = -numerator;
    return [numerator, denominator];
}

// ------------------------------------------------------------------------------------------------ formatting
// port: fractions.py:_round_to_exponent
function _roundToExponent(n, d, exponent, noNegZero = false) {
    if (exponent >= 0) d *= 10n ** BigInt(exponent);
    else n *= 10n ** BigInt(-exponent);
    let q = _fdiv(n + (d >> 1n), d);
    const r = _fmod(n + (d >> 1n), d);
    if (r === 0n && (d & 1n) === 0n) q &= -2n;
    const sign = noNegZero ? q < 0n : n < 0n;
    return [sign, _abs(q)];
}
// port: fractions.py:_round_to_figures
function _roundToFigures(n, d, figures) {
    if (n === 0n) return [false, 0n, 1 - figures];
    const strN = _dec(_abs(n)), strD = _dec(d); // str(abs(n)), str(d): THE int -> text authority (the digit limit)
    const m = strN.length - strD.length + (strD <= strN ? 1 : 0);
    let exponent = m - figures;
    const [sign, sig] = _roundToExponent(n, d, exponent);
    let significand = sig;
    if (_dec(significand).length === figures + 1) {
        significand /= 10n;
        exponent += 1;
    }
    return [sign, significand, exponent];
}
// port: fractions.py:_GENERAL_FORMAT_SPECIFICATION_MATCHER (re.DOTALL | re.VERBOSE, fullmatch)
const _GENERAL_SPEC = /^(?:([\s\S])?([<>=^]))?([-+ ]?)(#)?(0|[1-9][0-9]*)?([,_])?$/u;
// port: fractions.py:_FLOAT_FORMAT_SPECIFICATION_MATCHER
const _FLOAT_SPEC = /^(?:([\s\S])?([<>=^]))?([-+ ]?)(z)?(#)?(0(?=[0-9]))?([0-9]+)?([,_])?(?:\.(?=[,_0-9])([0-9]+)?([,_])?)?([eEfFgG%])$/u;

const _cpLen = (s) => __ucdCodePoints(s).length;
const _repeat = (fill, k) => (k > 0 ? __pyFnCall(__pyExcHost(fill.repeat), fill, k) : "");
function _group3(digits, sep) { // f"{x:{sep}}" of a non-negative int's digit string
    if (!sep) return digits;
    const first = 1 + (digits.length - 1) % 3;
    let out = __pyFnCall(__pyExcHost(digits.slice), digits, 0, first);
    for (let i = first; i < digits.length; i += 3) out += sep + __pyFnCall(__pyExcHost(digits.slice), digits, i, i + 3);
    return out;
}
function _pad(fill, align, minimumwidth, sign, body) {
    const padding = _repeat(fill, minimumwidth - _cpLen(sign) - _cpLen(body));
    if (align === ">") return padding + sign + body;
    if (align === "<") return sign + body + padding;
    if (align === "^") {
        const cps = __ucdCodePoints(padding);
        const half = Math.floor(cps.length / 2);
        return String.fromCodePoint(...__pyFnCall(__pyExcHost(cps.slice), cps, 0, half)) + sign + body + String.fromCodePoint(...__pyFnCall(__pyExcHost(cps.slice), cps, half));
    }
    return sign + padding + body; // "="
}

// ------------------------------------------------------------------------------------------------ the class

/** port: fractions.py:Fraction._from_coprime_ints -- `super(Fraction, cls).__new__(cls)` with the slots set
 *  (no normalisation, no `__init__`). */
function _fromCoprime(cls, n, d) {
    return cls === Fraction ? new Fraction(_RAW, n, d) : Reflect.construct(Fraction, [_RAW, n, d], cls);
}
/** CPython's `type.__call__` runs the class's `__init__` after `__new__`: the first `__init__` a compiled subclass
 *  of Fraction defines (Fraction itself has none: `object.__init__`). */
function _runInit(self, cls, args) {
    for (let p = cls.prototype; p !== null && p !== Fraction.prototype; p = Object.getPrototypeOf(p)) {
        if (Object.prototype.hasOwnProperty.call(p, "__init__")) {
            const r = __pyFnApply(__pyExcHost(p.__init__), self, args);
            if (r !== undefined && r !== null) throw new TypeError_(`__init__() should return None, not '${__pyTypeName(r)}'`);
            return;
        }
    }
}

export class Fraction {

    #pymade = __PY_STAMP_fractions.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)
    #n;
    #d;

    // port: fractions.py:Fraction.__new__ (numerator=0, denominator=None)
    constructor(numerator, denominator, raw2) {
        if (numerator === _RAW) {
            this.#n = denominator;
            this.#d = raw2;
            return;
        }
        const args = arguments;
        [numerator, denominator] = _bind("Fraction.__new__", [["numerator", 0], ["denominator", null]], args);
        let n, d;
        if (denominator === undefined || denominator === null) {
            const o = _kind(numerator);
            if (o.k === "int" && o.exact) { // type(numerator) is int
                this.#n = o.v;
                this.#d = 1n;
                if (new.target !== Fraction) _runInit(this, new.target, args);
                return;
            } else if (_isRational(o)) { // isinstance(numerator, numbers.Rational)
                [this.#n, this.#d] = _ratio(numerator, o);
                if (new.target !== Fraction) _runInit(this, new.target, args);
                return;
            } else if (_hasRatio(numerator, o)) { // exact conversion (float, Decimal, any as_integer_ratio)
                [this.#n, this.#d] = o.k === "float" ? _floatRatio(numerator) : _callRatio(numerator);
                if (new.target !== Fraction) _runInit(this, new.target, args);
                return;
            } else if (typeof __pyUnbox(numerator) === "string") {
                [n, d] = _fractionFromString(__pyUnbox(numerator));
            } else {
                throw new TypeError_("argument should be a string or a Rational instance or have the as_integer_ratio() method");
            }
        } else {
            const on = _kind(numerator), od = _kind(denominator);
            if (on.k === "int" && on.exact && od.k === "int" && od.exact) { // the *very* normal case
                n = on.v;
                d = od.v;
            } else if (_isRational(on) && _isRational(od)) {
                const [nn, nd] = _ratio(numerator, on);
                const [dn, dd] = _ratio(denominator, od);
                n = nn * dd;
                d = dn * nd;
            } else {
                throw new TypeError_("both arguments should be Rational instances");
            }
        }
        if (d === 0n) throw new ZeroDivisionError(`Fraction(${__pyIntToDec(_int(n))}, 0)`);
        let g = _bigGcd(n, d);
        if (d < 0n) g = -g;
        this.#n = n / g;
        this.#d = d / g;
        if (new.target !== Fraction) _runInit(this, new.target, args);
    }

    // (the storage, for this module's own reads: private, never a Python attribute)
    static {
        _N = (f) => f.#n;
        _D = (f) => f.#d;
    }

    // port: fractions.py:Fraction.from_number (classmethod)
    static from_number(number) {
        [number] = _bind("Fraction.from_number", [["number", _REQ]], arguments);
        const cls = this;
        const o = _kind(number);
        if (o.k === "int" && o.exact) return _fromCoprime(cls, o.v, 1n);
        if (_isRational(o)) return _fromCoprime(cls, ..._ratio(number, o));
        if (_hasRatio(number, o)) return _fromCoprime(cls, ...(o.k === "float" ? _floatRatio(number) : _callRatio(number)));
        throw new TypeError_("argument should be a Rational instance or have the as_integer_ratio() method");
    }
    // port: fractions.py:Fraction.from_float (classmethod)
    static from_float(f) {
        [f] = _bind("Fraction.from_float", [["f", _REQ]], arguments);
        const cls = this;
        const o = _kind(f);
        if (o.k === "int") return new cls(f); // isinstance(f, numbers.Integral): cls(f)
        if (o.k !== "float") {
            throw new TypeError_(`${cls.__name__}.from_float() only takes floats, not ${pyRepr(f)} (${__pyTypeName(f)})`);
        }
        return _fromCoprime(cls, ..._floatRatio(f));
    }
    // port: fractions.py:Fraction.from_decimal (classmethod)
    static from_decimal(dec) {
        [dec] = _bind("Fraction.from_decimal", [["dec", _REQ]], arguments);
        const cls = this;
        const o = _kind(dec);
        if (o.k === "int") return _fromCoprime(cls, o.v, 1n); // Decimal(int(dec)).as_integer_ratio() == (int(dec), 1)
        if (!_isDecimal(dec)) {
            throw new TypeError_(`${cls.__name__}.from_decimal() only takes Decimals, not ${pyRepr(dec)} (${__pyTypeName(dec)})`);
        }
        return _fromCoprime(cls, ..._callRatio(dec));
    }
    // (a classmethod read through an instance: `x.from_float(f)` is `type(x).from_float(f)`)
    from_number(...a) { return (($r) => __pyFnCall(__pyExcHost($r.from_number), $r, ...a))(Object.getPrototypeOf(this).constructor); }
    from_float(...a) { return (($r) => __pyFnCall(__pyExcHost($r.from_float), $r, ...a))(Object.getPrototypeOf(this).constructor); }
    from_decimal(...a) { return (($r) => __pyFnCall(__pyExcHost($r.from_decimal), $r, ...a))(Object.getPrototypeOf(this).constructor); }

    // port: fractions.py:Fraction.is_integer
    is_integer() { _bind("Fraction.is_integer", [], arguments); return this.#d === 1n; }
    // port: fractions.py:Fraction.as_integer_ratio
    as_integer_ratio() { _bind("Fraction.as_integer_ratio", [], arguments); return __pyMarkTuple([_int(this.#n), _int(this.#d)]); }

    // port: fractions.py:Fraction.limit_denominator
    limit_denominator(max_denominator) {
        [max_denominator] = _bind("Fraction.limit_denominator", [["max_denominator", 1000000]], arguments);
        if (pyBool(pyLt(max_denominator, 1))) throw new ValueError("max_denominator should be at least 1");
        if (pyBool(pyLe(_int(this.#d), max_denominator))) return new Fraction(this);
        // (past this point CPython's loop runs on the bound's own arithmetic; an int bound is ported)
        const om = _kind(max_denominator);
        if (om.k !== "int") throw _refuse("Fraction.limit_denominator with a max_denominator that is not an int");
        const M = om.v;
        let [p0, q0, p1, q1] = [0n, 1n, 1n, 0n];
        let n = this.#n, d = this.#d;
        for (;;) {
            const a = _fdiv(n, d);
            const q2 = q0 + a * q1;
            if (q2 > M) break;
            [p0, q0, p1, q1] = [p1, q1, p0 + a * p1, q2];
            [n, d] = [d, n - a * d];
        }
        const k = _fdiv(M - q0, q1);
        if (2n * d * (q0 + k * q1) <= this.#d) return _fromCoprime(Fraction, p1, q1);
        return _fromCoprime(Fraction, p0 + k * p1, q0 + k * q1);
    }

    // port: fractions.py:Fraction.numerator / denominator (properties)
    get numerator() { return _int(this.#n); }
    get denominator() { return _int(this.#d); }
    // the slots themselves (`_numerator` / `_denominator` are readable attributes in CPython)
    get _numerator() { return _int(this.#n); }
    get _denominator() { return _int(this.#d); }

    // port: fractions.py:Fraction.__repr__ ('%s(%s, %s)' % (self.__class__.__name__, ...))
    __repr__() {
        const C = Object.getPrototypeOf(this).constructor;
        return `${C.__name__}(${__pyIntToDec(_int(this.#n))}, ${__pyIntToDec(_int(this.#d))})`;
    }
    // port: fractions.py:Fraction.__str__
    __str__() {
        return this.#d === 1n ? __pyIntToDec(_int(this.#n)) : `${__pyIntToDec(_int(this.#n))}/${__pyIntToDec(_int(this.#d))}`;
    }
    // (the JS host's string conversion of a Fraction is its Python str(): `String(f)`, a template literal)
    toString() { return __pyFnCall(__pyExcHost(this.__str__), this); }

    // port: fractions.py:Fraction._format_general
    _format_general(m) {
        const fill = m[1] ?? " ", align = m[2] ?? ">";
        const posSign = m[3] === "-" ? "" : m[3];
        const alternate = m[4] !== undefined;
        const minimumwidth = Number(m[5] ?? "0");
        const sep = m[6] ?? "";
        const n = this.#n, d = this.#d;
        const body = d > 1n || alternate ? `${_group3(_dec(_abs(n)), sep)}/${_group3(_dec(d), sep)}` : _group3(_dec(_abs(n)), sep);
        const sign = n < 0n ? "-" : posSign;
        return _pad(fill, align, minimumwidth, sign, body);
    }
    // port: fractions.py:Fraction._format_float_style
    _format_float_style(m) {
        const fill = m[1] ?? " ", align = m[2] ?? ">";
        const posSign = m[3] === "-" ? "" : m[3];
        const noNegZero = m[4] !== undefined;
        const alternate = m[5] !== undefined;
        let zeropad = m[6] !== undefined;
        const minimumwidth = Number(m[7] ?? "0");
        const sep = m[8];
        const precision = Number(m[9] ?? "6");
        const fracSep = m[10] ?? "";
        const type = m[11];
        const trimZeros = "gG".includes(type) && !alternate;
        const trimPoint = !alternate;
        const expInd = "EFG".includes(type) ? "E" : "e";
        if (align === "=" && fill === "0") zeropad = true;
        let negative, significand, exponent, scientific, pointPos, figures;
        if ("fF%".includes(type)) {
            exponent = -precision;
            if (type === "%") exponent -= 2;
            [negative, significand] = _roundToExponent(this.#n, this.#d, exponent, noNegZero);
            scientific = false;
            pointPos = precision;
        } else {
            figures = "gG".includes(type) ? Math.max(precision, 1) : precision + 1;
            [negative, significand, exponent] = _roundToFigures(this.#n, this.#d, figures);
            scientific = "eE".includes(type) || exponent > 0 || exponent + figures <= -4;
            pointPos = scientific ? figures - 1 : -exponent;
        }
        let suffix;
        if (type === "%") suffix = "%";
        else if (scientific) {
            const e = exponent + pointPos;
            suffix = `${expInd}${e < 0 ? "-" : "+"}${(($r) => __pyFnCall(__pyExcHost($r.padStart), $r, 2, "0"))(__pyIntToDec(Math.abs(e)))}`;
        } else suffix = "";
        const digits = (($r) => __pyFnCall(__pyExcHost($r.padStart), $r, pointPos + 1, "0"))(_dec(significand));
        const sign = negative ? "-" : posSign;
        let leading = __pyFnCall(__pyExcHost(digits.slice), digits, 0, digits.length - pointPos);
        let fracPart = __pyFnCall(__pyExcHost(digits.slice), digits, digits.length - pointPos);
        if (trimZeros) fracPart = __pyFnCall(__pyExcHost(fracPart.replace), fracPart, /0+$/, "");
        const separator = trimPoint && !fracPart ? "" : ".";
        if (fracSep) {
            const parts = [];
            for (let pos = 0; pos < fracPart.length; pos += 3) parts.push(__pyFnCall(__pyExcHost(fracPart.slice), fracPart, pos, pos + 3));
            fracPart = parts.join(fracSep);
        }
        const trailing = separator + fracPart + suffix;
        if (zeropad) {
            const minLeading = minimumwidth - _cpLen(sign) - _cpLen(trailing);
            const width = sep ? Math.floor(3 * minLeading / 4) + 1 : minLeading;
            if (leading.length < width) leading = __pyFnCall(__pyExcHost(leading.padStart), leading, width, "0");
        }
        if (sep) {
            const first = 1 + (leading.length - 1) % 3;
            let out = __pyFnCall(__pyExcHost(leading.slice), leading, 0, first);
            for (let pos = first; pos < leading.length; pos += 3) out += sep + __pyFnCall(__pyExcHost(leading.slice), leading, pos, pos + 3);
            leading = out;
        }
        return _pad(fill, align, minimumwidth, sign, leading + trailing);
    }
    // port: fractions.py:Fraction.__format__
    __format__(format_spec) {
        [format_spec] = _bind("Fraction.__format__", [["format_spec", _REQ]], arguments, 1);
        const spec = __pyUnbox(format_spec);
        if (typeof spec !== "string") throw new TypeError_(`expected string or bytes-like object, got '${__pyTypeName(format_spec)}'`);
        let m = _GENERAL_SPEC.exec(spec);
        if (m !== null) return __pyFnCall(__pyExcHost(this._format_general), this, m);
        m = _FLOAT_SPEC.exec(spec);
        if (m !== null && (m[2] === undefined || m[6] === undefined)) return __pyFnCall(__pyExcHost(this._format_float_style), this, m);
        const C = Object.getPrototypeOf(this).constructor;
        throw new ValueError(`Invalid format specifier ${pyRepr(spec)} for object of type ${pyRepr(C.__name__)}`);
    }

    // ---- arithmetic: fractions.py:_operator_fallbacks(monomorphic, fallback, handle_complex)
    __add__(b) { return _forward(this, b, _add, pyAdd, true); }
    __radd__(a) { return _reverse(this, a, _add, pyAdd, true); }
    __sub__(b) { return _forward(this, b, _sub, pySub, true); }
    __rsub__(a) { return _reverse(this, a, _sub, pySub, true); }
    __mul__(b) { return _forward(this, b, _mul, pyMul, true); }
    __rmul__(a) { return _reverse(this, a, _mul, pyMul, true); }
    __truediv__(b) { return _forward(this, b, _div, pyDiv, true); }
    __rtruediv__(a) { return _reverse(this, a, _div, pyDiv, true); }
    __floordiv__(b) { return _forward(this, b, _floordiv, pyFloorDiv, false); }
    __rfloordiv__(a) { return _reverse(this, a, _floordiv, pyFloorDiv, false); }
    __divmod__(b) { return _forward(this, b, _divmod, pyDivmod, false); }
    __rdivmod__(a) { return _reverse(this, a, _divmod, pyDivmod, false); }
    __mod__(b) { return _forward(this, b, _mod, pyMod, false); }
    __rmod__(a) { return _reverse(this, a, _mod, pyMod, false); }

    // port: fractions.py:Fraction.__pow__ (a ** b, modulo=None)
    __pow__(b, modulo) {
        [b, modulo] = _bind("Fraction.__pow__", [["b", _REQ], ["modulo", null]], arguments);
        if (modulo !== undefined && modulo !== null) return __pyNotImplemented;
        const o = _kind(b);
        if (_isRational(o)) {
            const [bn, bd] = _ratio(b, o);
            if (bd === 1n) {
                const power = bn;
                if (power >= 0n) return _fromCoprime(Fraction, this.#n ** power, this.#d ** power);
                if (this.#n > 0n) return _fromCoprime(Fraction, this.#d ** -power, this.#n ** -power);
                if (this.#n === 0n) throw new ZeroDivisionError(`Fraction(${__pyIntToDec(_int(this.#d ** -power))}, 0)`);
                return _fromCoprime(Fraction, (-this.#d) ** -power, (-this.#n) ** -power);
            }
            return pyPow(pyFloat(this), pyFloat(b)); // a fractional power: float(a) ** float(b)
        }
        if (o.k === "float" || o.k === "cplx") return pyPow(pyFloat(this), b);
        return __pyNotImplemented;
    }
    // port: fractions.py:Fraction.__rpow__ (b ** a with b = self)
    __rpow__(a, modulo) {
        [a, modulo] = _bind("Fraction.__rpow__", [["a", _REQ], ["modulo", null]], arguments);
        if (modulo !== undefined && modulo !== null) return __pyNotImplemented;
        if (this.#d === 1n && this.#n >= 0n) return pyPow(a, _int(this.#n)); // an int base stays an int
        const o = _kind(a);
        if (_isRational(o)) {
            const [an, ad] = _ratio(a, o);
            return pyPow(new Fraction(_int(an), _int(ad)), this);
        }
        if (this.#d === 1n) return pyPow(a, _int(this.#n));
        return pyPow(a, pyFloat(this));
    }

    // port: fractions.py:Fraction.__pos__ / __neg__ / __abs__ (a Fraction, never the subclass)
    __pos__() { return _fromCoprime(Fraction, this.#n, this.#d); }
    __neg__() { return _fromCoprime(Fraction, -this.#n, this.#d); }
    __abs__() { return _fromCoprime(Fraction, _abs(this.#n), this.#d); }
    // port: fractions.py:Fraction.__int__ / __trunc__ (toward zero) / __floor__ / __ceil__
    __int__() { return _int(this.#n < 0n ? -_fdiv(-this.#n, this.#d) : _fdiv(this.#n, this.#d)); }
    __trunc__() { return __pyFnCall(__pyExcHost(this.__int__), this); }
    __floor__() { return _int(_fdiv(this.#n, this.#d)); }
    __ceil__() { return _int(-_fdiv(-this.#n, this.#d)); }
    // port: fractions.py:Fraction.__round__ (half to even)
    __round__(ndigits) {
        [ndigits] = _bind("Fraction.__round__", [["ndigits", null]], arguments);
        if (ndigits === undefined || ndigits === null) {
            const d = this.#d;
            const floor = _fdiv(this.#n, d), remainder = _fmod(this.#n, d);
            if (remainder * 2n < d) return _int(floor);
            if (remainder * 2n > d) return _int(floor + 1n);
            return _int(_fmod(floor, 2n) === 0n ? floor : floor + 1n);
        }
        const shift = pyPow(10, pyAbs(ndigits));
        if (pyGt(ndigits, 0) === true) return new Fraction(pyRound(pyMul(this, shift)), shift);
        return new Fraction(pyMul(pyRound(pyDiv(this, shift)), shift));
    }

    // port: fractions.py:Fraction.__hash__
    __hash__() { return _hashAlgorithm(this.#n, this.#d); }

    // port: fractions.py:Fraction.__eq__
    __eq__(b) {
        let o = _kind(b);
        if (o.k === "int" && o.exact) return this.#n === o.v && this.#d === 1n; // type(b) is int
        if (_isRational(o)) {
            const [bn, bd] = _ratio(b, o);
            return this.#n === bn && this.#d === bd;
        }
        if (o.k === "cplx" && Number(b.imag) === 0) { // isinstance(b, numbers.Complex) and b.imag == 0: b = b.real
            b = pyGetattr(b, "real");
            o = _kind(b);
        }
        if (o.k === "float") {
            const f = typeof b === "number" ? b : Number(__pyFnCall(__pyExcHost(b.valueOf), b));
            if (!Number.isFinite(f)) return 0 === f; // nan / inf: 0.0 == b
            return pyEq(this, __pyFnCall(__pyExcHost(Fraction.from_float), Object.getPrototypeOf(this).constructor, b));
        }
        return __pyNotImplemented;
    }
    // port: fractions.py:Fraction._richcmp
    _richcmp(other, op) {
        const o = _kind(other);
        if (_isRational(o)) {
            const [on, od] = _ratio(other, o);
            return op(_int(this.#n * od), _int(this.#d * on));
        }
        if (o.k === "float") {
            const f = typeof other === "number" ? other : Number(__pyFnCall(__pyExcHost(other.valueOf), other));
            if (!Number.isFinite(f)) return op(__pyF(0), other);
            return op(this, __pyFnCall(__pyExcHost(Fraction.from_float), Object.getPrototypeOf(this).constructor, other));
        }
        return __pyNotImplemented;
    }
    __lt__(b) { return __pyFnCall(__pyExcHost(this._richcmp), this, b, pyLt); }
    __gt__(b) { return __pyFnCall(__pyExcHost(this._richcmp), this, b, pyGt); }
    __le__(b) { return __pyFnCall(__pyExcHost(this._richcmp), this, b, pyLe); }
    __ge__(b) { return __pyFnCall(__pyExcHost(this._richcmp), this, b, pyGe); }
    // port: fractions.py:Fraction.__bool__
    __bool__() { return this.#n !== 0n; }

    // port: fractions.py:Fraction.__reduce__ ((self.__class__, (self._numerator, self._denominator)))
    __reduce__() {
        return __pyMarkTuple([Object.getPrototypeOf(this).constructor, __pyMarkTuple([_int(this.#n), _int(this.#d)])]);
    }
    // port: fractions.py:Fraction.__copy__ / __deepcopy__
    __copy__() {
        const C = Object.getPrototypeOf(this).constructor;
        return C === Fraction ? this : new C(_int(this.#n), _int(this.#d));
    }
    __deepcopy__(memo) {
        _bind("Fraction.__deepcopy__", [["memo", _REQ]], arguments);
        const C = Object.getPrototypeOf(this).constructor;
        return C === Fraction ? this : new C(_int(this.#n), _int(this.#d));
    }

    // port: numbers.py:Rational.__float__ (int(self.numerator) / int(self.denominator): THE int true division)
    __float__() {
        const [n, d] = _ratio(this, { k: "frac" });
        return __pyF(__intTrueDiv(_int(n), _int(d)));
    }
    // port: numbers.py:Real.__complex__ (complex(float(self)))
    __complex__() { return new PyComplex(Number((($r) => __pyFnCall(__pyExcHost($r.valueOf), $r))(pyFloat(this))), 0); }
    // port: numbers.py:Real.real / imag / conjugate
    get real() { return __pyFnCall(__pyExcHost(this.__pos__), this); }
    get imag() { return 0; }
    conjugate() { _bind("Real.conjugate", [], arguments); return __pyFnCall(__pyExcHost(this.__pos__), this); }

    /** The JS coercion (`Number(f)`, a mixed `<` in host code): float(self), saturating to +-inf where float()
     *  raises OverflowError. Not a Python protocol: every Python path above dispatches `__float__`. */
    valueOf() {
        try {
            return Number(__intTrueDiv(_int(this.#n), _int(this.#d)));
        } catch (_e) { // (the only error of an int true division by a nonzero denominator: OverflowError)
            return this.#n < 0n ? -Infinity : Infinity;
        }
    }
}
// fractions.py _format_general with an empty spec renders what Fraction.__str__ renders (it does not call str(): a
// subclass overriding __str__ differs): the brand names that method (runtime.js __pyFormatField)
Fraction.prototype.__format__[Symbol.for("pyths.formatEmptyStr")] = Fraction.prototype.__str__;
for (const [k, v] of [["__name__", "Fraction"], ["__qualname__", "Fraction"]]) {
    Object.defineProperty(Fraction, k, { value: v, writable: true, configurable: true });
}
// `Fraction.__module__` is "fractions" on Fraction itself only: a Python subclass reads its own module
{
    const slot = Symbol.for("pyths.type.module");
    Object.defineProperty(Fraction, "__module__", {
        get() {
            if (Object.prototype.hasOwnProperty.call(this, slot)) return this[slot];
            return this === Fraction ? "fractions" : "__main__";
        },
        set(v) { Object.defineProperty(this, slot, { value: v, writable: true, configurable: true }); },
        configurable: true,
    });
}

// ---- the monomorphic operators (fractions.py: Knuth, TAOCP, Volume 2, 4.5.1); a, b are Fractions
// port: fractions.py:Fraction._add
function _add(a, b) {
    const na = _N(a), da = _D(a), nb = _N(b), db = _D(b);
    const g = _bigGcd(da, db);
    if (g === 1n) return _fromCoprime(Fraction, na * db + da * nb, da * db);
    const s = da / g;
    const t = na * (db / g) + nb * s;
    const g2 = _bigGcd(t, g);
    if (g2 === 1n) return _fromCoprime(Fraction, t, s * db);
    return _fromCoprime(Fraction, t / g2, s * (db / g2));
}
// port: fractions.py:Fraction._sub
function _sub(a, b) {
    const na = _N(a), da = _D(a), nb = _N(b), db = _D(b);
    const g = _bigGcd(da, db);
    if (g === 1n) return _fromCoprime(Fraction, na * db - da * nb, da * db);
    const s = da / g;
    const t = na * (db / g) - nb * s;
    const g2 = _bigGcd(t, g);
    if (g2 === 1n) return _fromCoprime(Fraction, t, s * db);
    return _fromCoprime(Fraction, t / g2, s * (db / g2));
}
// port: fractions.py:Fraction._mul
function _mul(a, b) {
    let na = _N(a), da = _D(a), nb = _N(b), db = _D(b);
    const g1 = _bigGcd(na, db);
    if (g1 > 1n) { na /= g1; db /= g1; }
    const g2 = _bigGcd(nb, da);
    if (g2 > 1n) { nb /= g2; da /= g2; }
    return _fromCoprime(Fraction, na * nb, db * da);
}
// port: fractions.py:Fraction._div
function _div(a, b) {
    let nb = _N(b), db = _D(b);
    if (nb === 0n) throw new ZeroDivisionError(`Fraction(${__pyIntToDec(_int(db))}, 0)`);
    let na = _N(a), da = _D(a);
    const g1 = _bigGcd(na, nb);
    if (g1 > 1n) { na /= g1; nb /= g1; }
    const g2 = _bigGcd(db, da);
    if (g2 > 1n) { da /= g2; db /= g2; }
    let n = na * db, d = nb * da;
    if (d < 0n) { n = -n; d = -d; }
    return _fromCoprime(Fraction, n, d);
}
// port: fractions.py:Fraction._floordiv ((a.numerator * b.denominator) // (a.denominator * b.numerator): int //)
function _floordiv(a, b) {
    const [na, da] = _ratio(a, { k: "frac" }), [nb, db] = _ratio(b, { k: "frac" });
    return pyFloorDiv(_int(na * db), _int(da * nb));
}
// port: fractions.py:Fraction._divmod
function _divmod(a, b) {
    const [na, da] = _ratio(a, { k: "frac" }), [nb, db] = _ratio(b, { k: "frac" });
    const [div, nMod] = pyDivmod(_int(na * db), _int(da * nb));
    return __pyMarkTuple([div, new Fraction(nMod, _int(da * db))]);
}
// port: fractions.py:Fraction._mod
function _mod(a, b) {
    const [na, da] = _ratio(a, { k: "frac" }), [nb, db] = _ratio(b, { k: "frac" });
    return new Fraction(pyMod(_int(na * db), _int(nb * da)), _int(da * db));
}
// port: fractions.py:_operator_fallbacks.forward
function _forward(a, b, mono, fallback, handleComplex) {
    const o = _kind(b);
    if (o.k === "frac") return mono(a, b);
    if (o.k === "int") return mono(a, new Fraction(b));
    if (o.k === "float") return fallback(pyFloat(a), b);
    if (handleComplex && o.k === "cplx") return fallback(pyFloat(a), b);
    return __pyNotImplemented;
}
// port: fractions.py:_operator_fallbacks.reverse (b is self, a the left operand)
function _reverse(b, a, mono, fallback, handleComplex) {
    const o = _kind(a);
    if (_isRational(o)) return mono(new Fraction(a), b);
    if (o.k === "float") return fallback(pyFloat(a), pyFloat(b));
    // complex(a) of a complex operand: its value (the storage; a complex subclass converts the same way)
    if (handleComplex && o.k === "cplx") return fallback(new PyComplex(Number(a.real), Number(a.imag)), pyFloat(b));
    return __pyNotImplemented;
}

// #490/#513 (R1.8): stamp every export — and its exported classes' methods — with its binding gate: a CPython
// signature (keywords bind through the ONE binder), a keyword-consumer flag, or nothing (keywords are LOUD, #513).
// The module's OWN namespace is walked, so a new export is stamped too.
import * as __pyStdlibSelf from "./fractions.js";
import { __pyStdlibStamp, __PY_SUBKIND, __pyNewMade } from "../runtime.js";
// sweep18b A30: the classmethods read as CPython's classmethod.__get__ (Objects/funcobject.c:cm_descr_get ->
// PyMethod_New): every read through the class, or a class inheriting it, is a FRESH method bound to that class
// (`C.m is C.m` is False; `==` / hash by (__func__, __self__), meth_richcompare, as runtime.js __pyCmValue binds the
// builtin types'); the call runs the static unchanged with that class as `this`. Replaceable by assignment. (Block
// scope: the module declares no new top-level name.)
{
    // (each name's method is a literal of that name: its `name` is CPython's `__name__` without a per-read
    // defineProperty, which made a read several times dearer than the call it served; each classmethod takes one
    // argument, passed on without a rest array, any other count as it came)
    const bound = {
        from_number: (impl, K) => ({ from_number(x) { return arguments.length === 1 ? __pyFnCall(impl, K, x) : __pyFnApply(impl, K, arguments); } }).from_number,
        from_float: (impl, K) => ({ from_float(x) { return arguments.length === 1 ? __pyFnCall(impl, K, x) : __pyFnApply(impl, K, arguments); } }).from_float,
        from_decimal: (impl, K) => ({ from_decimal(x) { return arguments.length === 1 ? __pyFnCall(impl, K, x) : __pyFnApply(impl, K, arguments); } }).from_decimal,
    };
    for (const name of ["from_number", "from_float", "from_decimal"]) {
        const impl = Fraction[name], make = bound[name];
        Object.defineProperty(Fraction, name, {
            // (the method is made here, so its stamp is a new value's: `__pyNewMade`, as `__pyBoundStamp` writes the
            // rest without the forget an object code has seen needs)
            get() { const m = __pyNewMade(make(impl, this)); m.__pyboundfunc__ = impl; m.__pyboundself__ = this; return m; },
            set(v) { Object.defineProperty(this, name, { value: v, writable: true, configurable: true, enumerable: false }); },
            configurable: true, enumerable: false,
        });
    }
}
// (every method of the class that takes arguments binds them itself, CPython's `def` texts: a keyword CONSUMER)
__pyStdlibStamp("fractions", __pyStdlibSelf, {}, [
    "Fraction", "Fraction.limit_denominator", "Fraction.__round__", "Fraction.__format__", "Fraction.__pow__",
    "Fraction.__rpow__", "Fraction.__deepcopy__", "Fraction.from_number", "Fraction.from_float", "Fraction.from_decimal",
    "Fraction.is_integer", "Fraction.as_integer_ratio", "Fraction.conjugate",
]);

//# sourceMappingURL=fractions.js.map
