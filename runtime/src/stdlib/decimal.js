// PythScribe standard library: decimal module
//
// decimal.Decimal, ported from CPython 3.14.7. CPython runs `Modules/_decimal/_decimal.c` over libmpdec; the decision
// structure of every operation below is the one `Lib/_pydecimal.py` spells out (the function each `// port:` tag
// names), with the C module's observable choices where the two differ: the exception a trapped signal raises
// (`_decimal.c:dec_addstatus`: the first trapped signal's class, its argument the LIST of trapped conditions), the
// error texts, and the hash of a quiet NaN (`object.__hash__`). The port table is `plans/decport/PORT_TABLE.md`.
//
// A value is (sign, coefficient, exponent): `sign` 0 or 1, `int` a BigInt (a NaN's diagnostic payload, 0n for none),
// `exp` an integer, or "n" (quiet NaN), "N" (signaling NaN), "F" (infinity), as `_pydecimal._dec_from_triple`. The
// integer exponent is libmpdec's `mpd_ssize_t exp`, any value inside MPD_MIN_ETINY .. MPD_MAX_EMAX (about 2 * 10**18),
// held in ONE canonical form (`_dec`): a Number when |exp| <= 2**51 (the narrow form: a sum of two stays an exact
// double), a BigInt beyond it. The guarded fast paths take narrow exponents only; every full operation does its
// exponent arithmetic in BigInt (`_E`), so every exactly representable value goes through the exact full path.
// Every operation is exact on BigInt and then rounded ONCE to the context by `_fix`.
//
// The context is CPython's default context, fixed: prec=28, rounding=ROUND_HALF_EVEN, Emax=999999, Emin=-999999,
// capitals=1, clamp=0, traps InvalidOperation / DivisionByZero / Overflow. Flags are raised as in CPython but are not
// observable: getcontext / setcontext / localcontext / Context are not exported (the compiler refuses the names), and
// a `context=` argument other than None raises CPython's TypeError (no context object can exist).
//
// What is not ported is refused LOUDLY with a keyed reason (`decimal-unported: Decimal.<name>`): every other public
// attribute of CPython's `decimal.Decimal` (the list `_UNPORTED`, taken from `dir(decimal.Decimal)`) and the 'N' format
// type. No value is refused for its exponent: CPython's own limits (InvalidOperation) and the context decide.
//
// A.4-U (spec 25-09-26-lib-full-unicode-strings, requirements 3.4b, D-S4b/D-S14a/D-L3/D-L3g): the string
// constructor is the C _decimal's numeric_as_ascii(u, strip_ws=1, ignore_underscores=1) on the pinned tables, then
// the full mpdecimal grammar incl. the specials Infinity / NaN[payload] / sNaN[payload]; a bad literal signals
// ConversionSyntax (raised as decimal.InvalidOperation([<class 'decimal.ConversionSyntax'>])).
import { __pyExcHost, __pyFnCall } from "../runtime.js"; // THE Python-call authority

import {
    ZeroDivisionError, ValueError, OverflowError, ArithmeticError, TypeError_, __pyBindSig, __pyFloatRatioBig,
    __pyIntBitLength, __pyUnbox, __pyExcBase, __pyNotImplemented, __pyTypeName, __pySetTpName, __pyMarkTuple, pyHash,
    __pyRefusedAttr, __pyIsKw,
} from "../runtime.js";
import { __pyClassOpen, __pyClassClose } from "../classes.js";
import { __ucdCodePoints, __ucdIsspace, __ucdDecimal } from "../ucd.js";
import { __pyF, PythscribeRefused } from "../operators.js";
import { Fraction } from "./fractions.js";

// ------------------------------------------------------------------------------------------------ the signals
// port: _decimal.c:signal_map_template / cond_map_template (the classes and their bases, as `decimal.__dict__`)
// (every signal class gets its own `__bases__` / `__mro__` from the class authority, as a compiled class does: a
// multi-base one needs it for isinstance / except, and `type(e).__mro__` reads it from every runtime copy)
// the creation stamp shared by every runtime copy (runtime.js `__pyMade`)
export const __PY_STAMP_decimal = ((k, make) => { const g = globalThis, v = g[k]; if (v !== undefined && v !== null) return v; const s = make(); try { g[k] = s; } catch { /* a global that takes no new property (non-extensible, sealed, frozen, the key read-only): this module keeps its own */ } return s; })(Symbol.for("pyths.made.stamp"), () => { // <pyths-made-stamp>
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
function _sig(cls, name, bases) {
    __pyClassOpen(cls, bases);
    for (const [k, v] of [["__name__", name], ["__qualname__", name]]) {
        Object.defineProperty(cls, k, { value: v, writable: true, configurable: true });
    }
    _ownModule(cls);
    __pyClassClose(cls);
    return cls;
}
/** `cls.__module__` is "decimal" on `cls` itself only: a Python subclass (which inherits JS statics) reads its own
 *  module, `__main__` (an assigned one wins), as CPython gives every class its own `__module__`. */
function _ownModule(cls) {
    const slot = Symbol.for("pyths.type.module");
    Object.defineProperty(cls, "__module__", {
        get() {
            if (Object.prototype.hasOwnProperty.call(this, slot)) return this[slot];
            return this === cls ? "decimal" : "__main__";
        },
        set(v) { Object.defineProperty(this, slot, { value: v, writable: true, configurable: true }); },
        configurable: true,
    });
}
export class DecimalException extends ArithmeticError {}
_sig(DecimalException, "DecimalException", [ArithmeticError]);
export class Clamped extends DecimalException {}
_sig(Clamped, "Clamped", [DecimalException]);
export class InvalidOperation extends DecimalException {}
_sig(InvalidOperation, "InvalidOperation", [DecimalException]);
export class ConversionSyntax extends InvalidOperation {}
_sig(ConversionSyntax, "ConversionSyntax", [InvalidOperation]);
export class DivisionImpossible extends InvalidOperation {}
_sig(DivisionImpossible, "DivisionImpossible", [InvalidOperation]);
export class DivisionUndefined extends __pyExcBase(InvalidOperation, ZeroDivisionError) {}
_sig(DivisionUndefined, "DivisionUndefined", [InvalidOperation, ZeroDivisionError]);
export class InvalidContext extends InvalidOperation {}
_sig(InvalidContext, "InvalidContext", [InvalidOperation]);
export class DivisionByZero extends __pyExcBase(DecimalException, ZeroDivisionError) {}
_sig(DivisionByZero, "DivisionByZero", [DecimalException, ZeroDivisionError]);
export class Inexact extends DecimalException {}
_sig(Inexact, "Inexact", [DecimalException]);
export class Rounded extends DecimalException {}
_sig(Rounded, "Rounded", [DecimalException]);
export class Subnormal extends DecimalException {}
_sig(Subnormal, "Subnormal", [DecimalException]);
export class Overflow extends __pyExcBase(Inexact, Rounded) {}
_sig(Overflow, "Overflow", [Inexact, Rounded]);
export class Underflow extends __pyExcBase(Inexact, Rounded, Subnormal) {}
_sig(Underflow, "Underflow", [Inexact, Rounded, Subnormal]);
export class FloatOperation extends __pyExcBase(DecimalException, TypeError_) {}
_sig(FloatOperation, "FloatOperation", [DecimalException, TypeError_]);

// A status is a bit set of CONDITIONS (libmpdec's `uint32_t status`, one MPD_* bit per condition). The five
// invalid-operation conditions are one SIGNAL.
const _INVALID_CONDS = ["InvalidOperation", "ConversionSyntax", "DivisionImpossible", "DivisionUndefined", "InvalidContext"];
const _COND_CLASS = { InvalidOperation, ConversionSyntax, DivisionImpossible, DivisionUndefined, InvalidContext };
// port: _decimal.c:signal_map_template (this order decides the class raised and the list order)
const _SIGNAL_ORDER = ["InvalidOperation", "FloatOperation", "DivisionByZero", "Overflow", "Underflow", "Subnormal",
    "Inexact", "Rounded", "Clamped"];
const _SIGNAL_CLASS = { InvalidOperation, FloatOperation, DivisionByZero, Overflow, Underflow, Subnormal, Inexact,
    Rounded, Clamped };
/** The signal a condition belongs to (`_pydecimal._condition_map`, libmpdec MPD_IEEE_Invalid_operation). */
function _signalOf(cond) {
    return _INVALID_CONDS.includes(cond) ? "InvalidOperation" : cond;
}
// the conditions in bit order (libmpdec mpdecimal.h: MPD_Clamped ... MPD_Underflow), each condition's bit
const _CONDS = [..._INVALID_CONDS, ...["FloatOperation", "DivisionByZero", "Overflow", "Underflow", "Subnormal", "Inexact",
    "Rounded", "Clamped"]];
const _BIT = Object.fromEntries(_CONDS.map((c, i) => [c, 1 << i]));
/** The condition bits a set of trapped SIGNAL names traps (`_decimal.c:context_settraps`: a signal traps every
 *  condition that belongs to it). */
function _trapBits(traps) {
    let m = 0;
    for (const c of _CONDS) if (__pyFnCall(__pyExcHost(traps.has), traps, _signalOf(c))) m |= _BIT[c];
    return m;
}

// ------------------------------------------------------------------------------------------------ rounding modes
export const ROUND_DOWN = "ROUND_DOWN";
export const ROUND_HALF_UP = "ROUND_HALF_UP";
export const ROUND_HALF_EVEN = "ROUND_HALF_EVEN";
export const ROUND_CEILING = "ROUND_CEILING";
export const ROUND_FLOOR = "ROUND_FLOOR";
export const ROUND_UP = "ROUND_UP";
export const ROUND_HALF_DOWN = "ROUND_HALF_DOWN";
export const ROUND_05UP = "ROUND_05UP";
const _ROUNDINGS = [ROUND_CEILING, ROUND_FLOOR, ROUND_UP, ROUND_DOWN, ROUND_HALF_UP, ROUND_HALF_DOWN, ROUND_HALF_EVEN,
    ROUND_05UP];
// port: _decimal.c:invalid_rounding_err
const _INVALID_ROUNDING = "valid values for rounding are:\n  [ROUND_CEILING, ROUND_FLOOR, ROUND_UP, ROUND_DOWN,\n"
    + "   ROUND_HALF_UP, ROUND_HALF_DOWN, ROUND_HALF_EVEN,\n   ROUND_05UP]";
/** port: _decimal.c:getround -- a rounding argument is one of the eight strings, else TypeError. */
function _getRound(v) {
    const u = __pyUnbox(v);
    if (typeof u === "string" && _ROUNDINGS.includes(u)) return u;
    throw new TypeError_(_INVALID_ROUNDING);
}

// ------------------------------------------------------------------------------------------------ the context
// the narrow form's bound (2**51): a narrow exponent is a Number, any other integer exponent a BigInt
const _NARROW = 2251799813685248, _NARROW_B = 2251799813685248n;
/** A working context: the settings and the status an operation accumulates (libmpdec's `mpd_context_t` + status). */
class _Ctx {
    #pymade = __PY_STAMP_decimal.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)
    constructor(prec, rounding, Emax, Emin, capitals, clamp, traps) {
        this.prec = Number(prec);
        this.rounding = rounding;
        // the exponent limits exactly (BigInt: the full path's arithmetic) and as doubles (the fast paths and `_fix`'s
        // no-op test compare them with a narrow quantity, |q| <= 2**52 + prec: a double above 2**53 orders the same)
        this.precB = BigInt(prec);
        this.EmaxB = BigInt(Emax);
        this.EminB = BigInt(Emin);
        this.Emax = Number(Emax);
        this.Emin = Number(Emin);
        this.EtinyB = this.EminB - this.precB + 1n;
        this.EtopB = this.EmaxB - this.precB + 1n;
        this.etinyN = Number(this.EtinyB);
        this.etopN = Number(this.EtopB);
        // the exponent arithmetic of one full operation in ONE numeric type (the same expressions on either): `xN`, the
        // doubles, when the context's limits are narrow (|Emax|, |Emin| <= 2**51, prec <= 2**31) and so are the
        // operation's exponents (each a sum or difference of a few such quantities, below 2**53: exact); else `xB`
        const narrow = this.EmaxB <= _NARROW_B && this.EmaxB >= -_NARROW_B && this.EminB <= _NARROW_B
            && this.EminB >= -_NARROW_B && this.precB <= 2147483648n;
        this.xN = narrow ? { k: Number, one: 1, prec: this.prec, Emax: this.Emax, Etiny: this.etinyN, Etop: this.etopN } : null;
        this.xB = { k: BigInt, one: 1n, prec: this.precB, Emax: this.EmaxB, Etiny: this.EtinyB, Etop: this.EtopB };
        this.capitals = capitals;
        this.clamp = clamp;
        this.traps = traps; // Set of SIGNAL names
        this.trapBits = _trapBits(traps); // the condition bits a trapped signal covers
        this.bits = 0; // the status: the CONDITION bits raised so far
    }
    /** The status as a Set of condition names (the test harness's flags). */
    get status() { return new Set(_CONDS.filter((c) => (this.bits & _BIT[c]) !== 0)); }
    Etiny() { return this.EtinyB; } // port: _pydecimal.py:Context.Etiny (a BigInt)
    Etop() { return this.EtopB; } // port: _pydecimal.py:Context.Etop (a BigInt)

    /** port: _pydecimal.py:Context._raise_error + each condition's `handle` (the value used when not trapped).
     *  The condition is recorded; a trapped one raises at the end of the operation (`_finish`), as the C module's
     *  `dec_addstatus` does after the whole libmpdec call. */
    raise(cond, ...args) {
        this.bits |= _BIT[cond];
        switch (cond) {
            case "InvalidOperation":
                if (args.length) return _fixNan(_dec(args[0].sign, args[0].int, "n"), this);
                return _NAN;
            case "ConversionSyntax": case "DivisionImpossible": case "DivisionUndefined": case "InvalidContext":
                return _NAN;
            case "DivisionByZero":
                return _INF[args[0]];
            case "Overflow": {
                const sign = args[0];
                const r = this.rounding;
                if (r === ROUND_HALF_UP || r === ROUND_HALF_EVEN || r === ROUND_HALF_DOWN || r === ROUND_UP) return _INF[sign];
                if (sign === 0 && r === ROUND_CEILING) return _INF[sign];
                if (sign === 1 && r === ROUND_FLOOR) return _INF[sign];
                return _decE(sign, 10n ** this.precB - 1n, this.Etop());
            }
            default:
                return undefined; // Clamped, Inexact, Rounded, Subnormal, Underflow, FloatOperation: no value
        }
    }
}
const _DEFAULT_TRAPS = new Set(["InvalidOperation", "DivisionByZero", "Overflow"]);
/** A fresh working copy of CPython's default context (`_decimal.c:init_current_context` from DefaultContext). */
function _ctx() {
    return new _Ctx(28, ROUND_HALF_EVEN, 999999, -999999, 1, 0, _DEFAULT_TRAPS);
}
// THE current context (`_decimal.c:current_context`: one context object per thread, reused by every operation, its
// status cleared per operation as `dec_addstatus` reads only the operation's own `status` word). `_enter` hands it out
// with a clear status; while it is in use (an operation in progress) a nested entry gets a fresh copy, so no
// operation ever sees another's conditions.
const _CUR = _ctx();
let _curBusy = false;
// the fast paths' context: the current context's settings; its status is written, never read
const _FAST = _ctx();
function _enter() {
    if (_curBusy) return _ctx();
    _curBusy = true;
    _CUR.bits = 0;
    return _CUR;
}
/** Release the context `_enter` gave (the operation then finishes with `_finish`). */
function _leave(ctx) {
    if (ctx === _CUR) _curBusy = false;
}
/** port: _decimal.c:dec_addstatus -- if a trapped signal was raised, throw the FIRST trapped signal's class
 *  (`flags_as_exception`, signal-map order) with the list of trapped conditions (`flags_as_list`: the invalid
 *  conditions first, then the other signals) as its one argument. */
function _finish(ctx, result) {
    // `if (status & (ctx->traps|MPD_Malloc_error))`: one test; the walk below runs only for a trapped condition
    if ((ctx.bits & ctx.trapBits) === 0) return result;
    let first = null;
    const conds = [];
    for (const c of _INVALID_CONDS) {
        if ((ctx.bits & _BIT[c]) !== 0 && __pyFnCall(__pyExcHost(ctx.traps.has), ctx.traps, "InvalidOperation")) conds.push(_COND_CLASS[c]);
    }
    for (const s of _SIGNAL_ORDER) {
        const hit = s === "InvalidOperation" ? conds.length > 0 : (ctx.bits & _BIT[s]) !== 0 && __pyFnCall(__pyExcHost(ctx.traps.has), ctx.traps, s);
        if (!hit) continue;
        if (first === null) first = _SIGNAL_CLASS[s];
        if (s !== "InvalidOperation") conds.push(_SIGNAL_CLASS[s]);
    }
    throw new first(conds); // (a trapped bit is set, so the walk found its signal)
}
/** port: _decimal.c:CONTEXT_CHECK_VA -- `context=None` is the current (default) context; anything else must be a
 *  Context, and none can exist here. */
function _checkContext(context) {
    if (context !== undefined && context !== null) throw new TypeError_("optional argument must be a context");
}

function _refuse(what) {
    return new PythscribeRefused(`decimal-unported: ${what}: not supported by PythScribe's decimal module yet `
        + "(see the coverage policy in docs/known-limitations.md); it is refused rather than computed inexactly. Run this code under CPython (`@py`).");
}

// ------------------------------------------------------------------------------------------------ the value
const _RAW = Symbol("decimal.raw");
// the largest digit string the module builds from an exponent (an int(), a fixed-point format, a ratio)
const _DIGITS_BOUND = 100000000;
let _isDec, _tri;

// (a coefficient below 2**53 is counted on its exact double; 10**0 .. 10**15 are exact doubles)
const _P10_NUM = Array.from({ length: 16 }, (_, i) => 10 ** i);
function _numDigits(c) {
    if (c < 9007199254740992n) {
        const n = Number(c);
        let d = 1;
        while (d < 16 && n >= _P10_NUM[d]) d++;
        return d;
    }
    return __pyFnCall(__pyExcHost(c.toString), c).length;
}
// 10**k as a BigInt (k >= 0), the first 64 from a table
const _P10_BIG = Array.from({ length: 64 }, (_, i) => 10n ** BigInt(i));
const _pow10 = (k) => (k < 64 ? _P10_BIG[k] : 10n ** BigInt(k));

/** A Decimal from a triple (`_pydecimal._dec_from_triple`) whose exponent is already in its CANONICAL form (a Number
 *  iff |exp| <= 2**51, else a BigInt; or a special's letter): an exponent copied from a Decimal, a narrow constant, or
 *  a guarded fast path's narrow result. A computed exponent goes through `_decE`. */
function _dec(sign, int, exp) {
    return new Decimal(_RAW, sign, int, exp);
}
/** The canonical form of an integer exponent (a Number or a BigInt; anything else passes through), so a value has
 *  exactly one representation. */
function _canon(e) {
    if (typeof e === "bigint") return e <= _NARROW_B && e >= -_NARROW_B ? Number(e) : e;
    return typeof e === "number" && (e > _NARROW || e < -_NARROW) ? BigInt(e) : e;
}
/** A Decimal from a triple whose integer exponent was COMPUTED (either form): stored canonically. */
function _decE(sign, int, exp) {
    return new Decimal(_RAW, sign, int, _canon(exp));
}
/** An integer exponent as a BigInt (the full path's exponent arithmetic). */
const _E = (e) => (typeof e === "bigint" ? e : BigInt(e));
const _isSpecial = (t) => typeof t.exp === "string";
const _isNan = (t) => (t.exp === "n" ? 1 : t.exp === "N" ? 2 : 0); // port: _pydecimal.py:Decimal._isnan
const _isInf = (t) => (t.exp === "F" ? (t.sign ? -1 : 1) : 0); // port: _pydecimal.py:Decimal._isinfinity
const _truthy = (t) => _isSpecial(t) || t.int !== 0n; // port: _pydecimal.py:Decimal.__bool__
/** port: _pydecimal.py:Decimal.adjusted -- the adjusted exponent as a BigInt (a special's is 0). */
const _adjB = (t) => (_isSpecial(t) ? 0n : _E(t.exp) + BigInt(_numDigits(t.int)) - 1n);
/** A Python int from a BigInt (a Number when it is a safe integer, as every int result of the module). */
const _pyInt = (v) => (v >= -9007199254740991n && v <= 9007199254740991n ? Number(v) : v);

/** port: _decimal.c:PyDecType_FromCStringExact -- the exact conversion's exponent limits (`mpd_maxcontext`:
 *  MPD_MAX_EMAX, MPD_MIN_ETINY of the 64-bit build, `mpdecimal.h`): beyond them CPython signals InvalidOperation
 *  (Inexact / Rounded / Clamped under the max context). `e` is the parsed exponent as a BigInt. Returns the canonical
 *  exponent, or null (InvalidOperation). */
function _exactExp(int, e) {
    const MAX_EMAX = 999999999999999999n, MIN_ETINY = -1999999999999999997n;
    const adj = e + BigInt(_numDigits(int)) - 1n;
    if (int === 0n ? (e > MAX_EMAX || e < MIN_ETINY) : (adj > MAX_EMAX || e < MIN_ETINY)) return null;
    return _canon(e);
}

const _ASCII_PLAIN = /^[0-9A-Za-z.+-]*$/;
// numeric_as_ascii(u, strip_ws=1, ignore_underscores=1) (requirements 3.4b): strip `isspace` cps at both ends, delete
// EVERY `_`, keep a cp in 1..127, an interior `isspace` cp -> ' ' (which then fails the grammar), any other cp -> its
// decimal digit or failure (null).
function _decimalAscii(raw) {
    // ASCII letters, digits, '.', '+' and '-' only: no space to strip or map, no '_' to delete, every cp kept as is
    if (_ASCII_PLAIN.test(raw)) return raw;
    const cps = __ucdCodePoints(raw);
    let j = 0, k = cps.length;
    while (j < k && __ucdIsspace(cps[j])) j++;
    while (k > j && __ucdIsspace(cps[k - 1])) k--;
    let out = "";
    for (let i = j; i < k; i++) {
        const c = cps[i];
        if (c === 0x5F) continue;
        if (c > 0 && c <= 127) {
            out += String.fromCharCode(c);
            continue;
        }
        if (__ucdIsspace(c)) {
            out += " ";
            continue;
        }
        const d = __ucdDecimal(c);
        if (d < 0) return null;
        out += String.fromCharCode(0x30 + d);
    }
    return out;
}

// the mpdecimal string grammar (ASCII, case-insensitive specials): a number with at least one digit, or
// Inf[inity], or [s]NaN[payload digits]
const _DECIMAL_RE = /^([+-]?)(?:(?=[0-9]|\.[0-9])([0-9]*)(?:\.([0-9]*))?(?:[eE]([+-]?[0-9]+))?|([iI][nN][fF](?:[iI][nN][iI][tT][yY])?)|([sS]?)[nN][aA][nN]([0-9]*))$/;

/** port: libmpdec mpd_qset_string. `exact` (the default): under the max context, as `PyDecType_FromCStringExact` calls
 *  it (an exponent beyond CPython's limits is InvalidOperation); otherwise the triple as read, which the caller rounds
 *  to its context (`Context.create_decimal`: `PyDecType_FromCString`). Returns a triple, or null (ConversionSyntax /
 *  InvalidOperation recorded in `ctx`, which the caller finishes). */
function _parse(s, ctx, exact = true) {
    const m = s === null ? null : _DECIMAL_RE.exec(s);
    if (m === null) {
        __pyFnCall(__pyExcHost(ctx.raise), ctx, "ConversionSyntax");
        return null;
    }
    const sign = m[1] === "-" ? 1 : 0;
    if (m[5] !== undefined) return { sign, int: 0n, exp: "F" };
    if (m[7] !== undefined) return { sign, int: BigInt(m[7] || "0"), exp: m[6] ? "N" : "n" };
    const frac = m[3] || "";
    const int = BigInt((m[2] || "") + frac); // (the grammar requires a digit in one of the two)
    // no exponent part: the exponent is -len(frac), narrow (a string is shorter than 2**51)
    if (m[4] === undefined) return { sign, int, exp: frac.length === 0 ? 0 : -frac.length };
    // port: io.c:mpd_qset_string -- the exponent less the fraction digits, exact. (libmpdec also saturates it at the
    // mpd_ssize_t bounds and at MPD_EXP_INF, so its int64 sums cannot wrap; with an exact exponent that step changes no
    // result: every exponent it moves is beyond any context's reach, and `_fix` / `_exactExp` decide it the same way)
    const e = BigInt(m[4]) - BigInt(frac.length);
    if (!exact) return { sign, int, exp: e }; // (the caller boxes it: `_dec` stores the canonical form)
    const exp = _exactExp(int, e);
    if (exp === null) {
        __pyFnCall(__pyExcHost(ctx.raise), ctx, "InvalidOperation");
        return null;
    }
    return { sign, int, exp };
}

/** The sign bit of a double (a NaN's included). */
function _signBit(f) {
    const b = new DataView(new ArrayBuffer(8));
    b.setFloat64(0, f);
    return b.getUint8(0) >> 7;
}
/** port: _decimal.c:PyDecType_FromFloatExact (_pydecimal.py:Decimal.from_float): a NaN is NaN, an infinity
 *  is Infinity, a finite double is its exact binary expansion n * 5**k * 10**-k. */
function _fromFloatTriple(f) {
    // a NaN is always positive (decimal.py read repr(float(+-nan)), which has no sign)
    if (Number.isNaN(f)) return { sign: 0, int: 0n, exp: "n" };
    const sign = _signBit(f);
    if (!Number.isFinite(f)) return { sign, int: 0n, exp: "F" };
    const a = Math.abs(f);
    if (a === 0) return { sign, int: 0n, exp: 0 };
    const [num, den] = __pyFloatRatioBig(a); // THE float.as_integer_ratio / int.bit_length authorities (runtime.js)
    const k = __pyIntBitLength(den) - 1;
    return { sign, int: num * (5n ** BigInt(k)), exp: -k };
}
function _fromIntTriple(b) {
    return { sign: b < 0n ? 1 : 0, int: b < 0n ? -b : b, exp: 0 };
}

/** The Python kind of an operand, read ONCE: a Decimal, an int (bool and int subclasses included), a float (float
 *  subclasses and the integer-valued float box included), a complex, a Fraction, or anything else. */
function _kind(x) {
    if (__pyExcHost(_isDec)(x)) return { k: "dec", t: __pyExcHost(_tri)(x) };
    if (typeof x === "boolean") return { k: "int", v: x ? 1n : 0n };
    if (typeof x === "bigint") return { k: "int", v: x };
    if (typeof x === "number") return Number.isInteger(x) ? { k: "int", v: BigInt(x) } : { k: "float", v: x };
    if (x !== null && typeof x === "object") {
        if (x.__pyfloat__ === true) return { k: "float", v: __pyFnCall(__pyExcHost(x.valueOf), x) };
        const sk = x[__PY_SUBKIND];
        if (sk === "float") return { k: "float", v: Number(__pyUnbox(x)) };
        if (sk === "int") {
            const u = __pyUnbox(x);
            return { k: "int", v: typeof u === "boolean" ? (u ? 1n : 0n) : BigInt(u) };
        }
        if (x.__pycomplex__ === true) return { k: "complex", re: Number(x.real), im: Number(x.imag) };
        // (its parts are Python ints: read through the int arm above, whatever their representation)
        if (x instanceof Fraction) return { k: "frac", n: _kind(x.numerator).v, d: _kind(x.denominator).v };
    }
    return { k: "other" };
}
/** port: _decimal.c:convert_op (NOT_IMPL) / _pydecimal.py:_convert_other -- a Decimal or an int; else null. */
function _convertOther(x) {
    const f = _fastOperand(x); // (_kind's Decimal arm and a plain int, without the record)
    if (f !== null) return f;
    const o = _kind(x); // (a Decimal took the line above; an int subclass, a bool or a BigInt int reaches here)
    if (o.k === "int") return _fromIntTriple(o.v);
    return null;
}
/** port: _decimal.c:convert_op (TYPE_ERR) / _pydecimal.py:_convert_other(raiseit=True). */
function _convertRaise(x) {
    const t = _convertOther(x);
    if (t === null) throw new TypeError_(`conversion from ${__pyTypeName(x)} to Decimal is not supported`);
    return t;
}

// ------------------------------------------------------------------------------------------------ rounding to context
/** port: _pydecimal.py:Decimal._round_down ... _round_05up, on the coefficient `c` (of `len` digits) kept to `keep`
 *  digits: `changed` is -1 (truncate, inexact), 0 (exact) or 1 (round the kept part up), and `q` the kept part. */
function _roundDecision(mode, sign, c, len, keep) {
    const div = _pow10(len - keep);
    const r = c % div;
    const q = c / div;
    const zeros = r === 0n;
    const half = div / 2n;
    const cmpHalf = r < half ? -1 : r > half ? 1 : 0;
    const down = zeros ? 0 : -1;
    const halfUp = cmpHalf >= 0 ? 1 : zeros ? 0 : -1; // `_int[prec] in '56789'` iff r >= half
    let changed;
    switch (mode) {
        case ROUND_DOWN: changed = down; break; // port: _round_down
        case ROUND_UP: changed = -down; break; // port: _round_up
        case ROUND_HALF_UP: changed = halfUp; break; // port: _round_half_up
        case ROUND_HALF_DOWN: changed = cmpHalf === 0 ? -1 : halfUp; break; // port: _round_half_down (`_exact_half`)
        case ROUND_HALF_EVEN: // port: _round_half_even
            changed = cmpHalf === 0 && (keep === 0 || q % 2n === 0n) ? -1 : halfUp;
            break;
        case ROUND_CEILING: changed = sign ? down : -down; break; // port: _round_ceiling
        case ROUND_FLOOR: changed = !sign ? down : -down; break; // port: _round_floor
        default: { // ROUND_05UP; port: _round_05up
            const last = q % 10n;
            changed = keep && last !== 0n && last !== 5n ? down : -down;
            break;
        }
    }
    return { changed, q };
}

/** port: _pydecimal.py:Decimal._fix_nan -- the payload is cut to its last prec - clamp digits. */
function _fixNan(d, ctx) {
    const t = __pyExcHost(_tri)(d);
    const digits = __pyFnCall(__pyExcHost(t.int.toString), t.int);
    const maxLen = ctx.prec - ctx.clamp;
    if (t.int !== 0n && digits.length > maxLen) return _dec(t.sign, BigInt(__pyFnCall(__pyExcHost(digits.slice), digits, digits.length - maxLen)), t.exp);
    return d;
}

/** port: _pydecimal.py:Decimal._fix -- THE one round-to-context step (precision, Emax / Overflow, Etiny / subnormal /
 *  Underflow, clamp / Clamped). */
function _fix(d, ctx) {
    const t = __pyExcHost(_tri)(d);
    // libmpdec mpd_qfinalize's no-op: a nonzero finite value of at most prec digits with Emin <= adjusted <= Emax (and
    // no clamp, or an exponent at most Etop) is neither rounded nor flagged; every other value takes the steps below
    // (a narrow exponent: the test is exact in doubles)
    if (typeof t.exp === "number" && t.int !== 0n) {
        const len = _numDigits(t.int);
        if (len <= ctx.prec) {
            const adj = t.exp + len - 1;
            if (adj >= ctx.Emin && adj <= ctx.Emax && (ctx.clamp === 0 || t.exp <= ctx.etopN)) return d;
        }
    }
    if (_isSpecial(t)) return _isNan(t) ? _fixNan(d, ctx) : d;
    // the exponent arithmetic below in one numeric type (`_Ctx.xN` / `xB`), exact either way
    const X = ctx.xN !== null && typeof t.exp === "number" ? ctx.xN : ctx.xB;
    const exp = __pyFnCall(__pyExcHost(X.k), X, t.exp), Etiny = X.Etiny, Etop = X.Etop;
    if (t.int === 0n) {
        const expMax = ctx.clamp ? Etop : X.Emax;
        const newExp = exp < Etiny ? Etiny : exp > expMax ? expMax : exp;
        if (newExp !== exp) {
            __pyFnCall(__pyExcHost(ctx.raise), ctx, "Clamped");
            return _decE(t.sign, 0n, newExp);
        }
        return d;
    }
    const len = _numDigits(t.int);
    let expMin = __pyFnCall(__pyExcHost(X.k), X, len) + exp - X.prec;
    if (expMin > Etop) {
        const ans = __pyFnCall(__pyExcHost(ctx.raise), ctx, "Overflow", t.sign);
        __pyFnCall(__pyExcHost(ctx.raise), ctx, "Inexact");
        __pyFnCall(__pyExcHost(ctx.raise), ctx, "Rounded");
        return ans;
    }
    const subnormal = expMin < Etiny;
    if (subnormal) expMin = Etiny;
    if (exp < expMin) {
        // the digits kept: len + exp - expMin < len (a Number); below zero the coefficient is one sticky digit
        const keep = __pyFnCall(__pyExcHost(X.k), X, len) + exp - expMin;
        let digits = keep < 0 ? 0 : Number(keep);
        let c = t.int, cLen = len;
        if (keep < 0) {
            c = 1n;
            cLen = 1;
        }
        const { changed, q } = _roundDecision(ctx.rounding, t.sign, c, cLen, digits);
        let coeff = q;
        if (changed > 0) {
            coeff = q + 1n;
            if (_numDigits(coeff) > ctx.prec) {
                coeff /= 10n;
                expMin += X.one;
            }
        }
        const ans = expMin > Etop ? __pyFnCall(__pyExcHost(ctx.raise), ctx, "Overflow", t.sign) : _decE(t.sign, coeff, expMin);
        if (changed && subnormal) __pyFnCall(__pyExcHost(ctx.raise), ctx, "Underflow");
        if (subnormal) __pyFnCall(__pyExcHost(ctx.raise), ctx, "Subnormal");
        if (changed) __pyFnCall(__pyExcHost(ctx.raise), ctx, "Inexact");
        __pyFnCall(__pyExcHost(ctx.raise), ctx, "Rounded");
        if (!_truthy(__pyExcHost(_tri)(ans))) __pyFnCall(__pyExcHost(ctx.raise), ctx, "Clamped");
        return ans;
    }
    if (subnormal) __pyFnCall(__pyExcHost(ctx.raise), ctx, "Subnormal");
    if (ctx.clamp === 1 && exp > Etop) {
        __pyFnCall(__pyExcHost(ctx.raise), ctx, "Clamped");
        return _decE(t.sign, t.int * _pow10(Number(exp - Etop)), Etop); // (exp - Etop <= prec - len: expMin <= Etop)
    }
    return d;
}

/** port: _pydecimal.py:Decimal._check_nans -- a signaling NaN signals InvalidOperation (its payload kept, quiet);
 *  else the first quiet NaN is the result; else null. */
function _checkNans(a, b, ctx) {
    const an = _isNan(__pyExcHost(_tri)(a)), bn = b === undefined ? 0 : _isNan(__pyExcHost(_tri)(b));
    if (an || bn) {
        if (an === 2) return __pyFnCall(__pyExcHost(ctx.raise), ctx, "InvalidOperation", __pyExcHost(_tri)(a));
        if (bn === 2) return __pyFnCall(__pyExcHost(ctx.raise), ctx, "InvalidOperation", __pyExcHost(_tri)(b));
        return an ? _fixNan(a, ctx) : _fixNan(b, ctx);
    }
    return null;
}

/** port: _pydecimal.py:Decimal._rescale -- quiet (no flags, no context): a FINITE value (every caller passes one:
 *  `_add`'s zero arms, `_divide`, `_roundPlaces`, `_format`) to the integer exponent `exp` (in its canonical form)
 *  under `rounding`. */
function _rescale(d, exp, rounding) {
    const t = __pyExcHost(_tri)(d);
    if (t.int === 0n) return _dec(t.sign, 0n, exp);
    return _rescaleNonzero(t, _numDigits(t.int), exp, rounding);
}

/** `_rescale` of a nonzero finite triple `t` of `len` digits (the same steps, its digit count read once). */
function _rescaleNonzero(t, len, exp, rounding) {
    // t.exp - exp: exact for two narrow exponents (|difference| <= 2**52) and exact up to 2**53 otherwise; beyond that
    // only its sign is read (a left shift that large is never asked for: every caller bounds it by a digit count; a
    // right shift that large keeps one sticky digit)
    const diff = typeof t.exp === "number" && typeof exp === "number" ? t.exp - exp : Number(_E(t.exp) - _E(exp));
    if (diff >= 0) return _dec(t.sign, t.int * _pow10(diff), exp);
    let digits = len + diff, c = t.int, cLen = len;
    if (digits < 0) {
        c = 1n;
        cLen = 1;
        digits = 0;
    }
    const { changed, q } = _roundDecision(rounding, t.sign, c, cLen, digits);
    return _dec(t.sign, changed === 1 ? q + 1n : q, exp);
}

/** port: _pydecimal.py:Decimal._round -- quiet: a nonzero finite value to `places` significant digits. */
function _roundPlaces(d, places, rounding) {
    const t = __pyExcHost(_tri)(d);
    if (_isSpecial(t) || t.int === 0n) return d;
    const p = BigInt(places);
    let ans = _rescale(d, _canon(_adjB(t) + 1n - p), rounding);
    if (_adjB(__pyExcHost(_tri)(ans)) !== _adjB(t)) ans = _rescale(ans, _canon(_adjB(__pyExcHost(_tri)(ans)) + 1n - p), rounding);
    return ans;
}

// ------------------------------------------------------------------------------------------------ operations
let _NAN, _INF; // Decimal('NaN'), [Decimal('Infinity'), Decimal('-Infinity')] (made after the class)

// ---- the guarded fast paths (`_decimal.c`: one status word checked once, `dec_addstatus`; libmpdec `mpd_qfinalize`:
// no rounding step for a result of at most prec digits). Each takes two operand TRIPLES and a context, and returns the
// result Decimal when the operation is ordinary (finite operands, a result that needs no rounding to the context and
// raises no condition the context traps), or null: the caller then runs the full operation below, which recomputes
// everything. A returned result is the full operation's result, and the conditions the fast path records in
// `ctx.bits` are the full operation's (only untrapped ones: a trapped one returns null). The slots call them with
// `_FAST`, a copy of the current context's settings whose status nobody reads (no condition it can record is trapped,
// and flags are not observable: see the header); the full operations call them with their own context.

/** x + y (or x - y: `neg` = 1 negates y), port: _pydecimal.py:Decimal.__add__. Two nonzero finite operands whose
 *  exact sum is nonzero and fits the context (at most prec digits, Emin <= adjusted <= Emax, no clamp or an exponent
 *  at most Etop): the sum itself, at the smaller exponent, with no condition. It is the result of `_add`'s steps: an
 *  exact sum of at most prec digits means `_normalize` changes nothing (it fires only when the shorter operand lies
 *  wholly below the result's prec + 2 digits, and then the exact sum has more than prec digits), and `_fix` leaves
 *  such a value as it is (its no-op test). */
function _addFast(x, y, neg, ctx) {
    if (typeof x.exp !== "number" || typeof y.exp !== "number" || x.int === 0n || y.int === 0n) return null;
    const dexp = x.exp - y.exp;
    if (dexp > 40 || dexp < -40) return null;
    let p = x.sign ? -x.int : x.int, q = (y.sign ^ neg) ? -y.int : y.int, e;
    if (dexp >= 0) {
        p *= _pow10(dexp);
        e = y.exp;
    } else {
        q *= _pow10(-dexp);
        e = x.exp;
    }
    const sum = p + q;
    if (sum === 0n) return null;
    const mag = sum < 0n ? -sum : sum;
    const len = _numDigits(mag);
    const adj = e + len - 1;
    if (len <= ctx.prec && adj >= ctx.Emin && adj <= ctx.Emax && (ctx.clamp === 0 || e <= ctx.etopN)) {
        return _dec(sum < 0n ? 1 : 0, mag, e);
    }
    return null;
}
/** x * y, port: _pydecimal.py:Decimal.__mul__: two finite operands with a nonzero product that fits the context: the
 *  product at the summed exponent, with no condition (`_fix`'s no-op test). */
function _mulFast(x, y, ctx) {
    if (typeof x.exp !== "number" || typeof y.exp !== "number") return null;
    const int = x.int * y.int;
    if (int === 0n) return null;
    const len = _numDigits(int), exp = x.exp + y.exp, adj = exp + len - 1;
    if (exp > _NARROW || exp < -_NARROW) return null; // (a product exponent beyond the narrow form: the full path)
    if (len <= ctx.prec && adj >= ctx.Emin && adj <= ctx.Emax && (ctx.clamp === 0 || exp <= ctx.etopN)) {
        return _dec(x.sign ^ y.sign, int, exp);
    }
    return null;
}
/** x.quantize(y, rounding), port: _pydecimal.py:Decimal.quantize: a nonzero finite x and a finite y inside the
 *  quantize bounds, a rescaled result of at most prec digits that is neither subnormal nor out of range and that `_fix`
 *  leaves as it is: the rescaled value, recording Inexact / Rounded as quantize does (null if the context traps them). */
function _quantizeFast(x, y, rounding, ctx) {
    if (typeof x.exp !== "number" || typeof y.exp !== "number" || x.int === 0n) return null;
    if (!(ctx.etinyN <= y.exp && y.exp <= ctx.Emax)) return null;
    const xLen = _numDigits(x.int);
    const adj = x.exp + xLen - 1;
    if (adj > ctx.Emax || adj - y.exp + 1 > ctx.prec) return null;
    const ans = _rescaleNonzero(x, xLen, y.exp, rounding);
    const r = __pyExcHost(_tri)(ans);
    if (r.int === 0n) return null;
    const rLen = _numDigits(r.int), rAdj = r.exp + rLen - 1;
    if (rLen > ctx.prec || rAdj > ctx.Emax || rAdj < ctx.Emin || (ctx.clamp !== 0 && r.exp > ctx.etopN)) return null;
    let bits = 0;
    // (r and x are nonzero with one sign, r's exponent the larger: `_cmp(r, x) !== 0` is r's coefficient scaled to x's
    // exponent differing from x's; a shift beyond x's digits discarded all of them, and r is nonzero: inexact, and no
    // power of ten that large is built)
    if (r.exp > x.exp) {
        const sh = r.exp - x.exp;
        bits = (sh > xLen || r.int * _pow10(sh) !== x.int ? _BIT.Inexact : 0) | _BIT.Rounded;
    }
    if ((bits & ctx.trapBits) !== 0) return null;
    ctx.bits |= bits;
    return ans;
}
/** A fast path's operand: a Decimal's triple or a plain int's (`convert_op` for those two), else null. */
function _fastOperand(o) {
    if (__pyExcHost(_isDec)(o)) return __pyExcHost(_tri)(o);
    if (typeof o === "number" && Number.isInteger(o)) return o < 0 ? { sign: 1, int: BigInt(-o), exp: 0 } : { sign: 0, int: BigInt(o), exp: 0 };
    return null;
}

/** port: _pydecimal.py:Decimal.__add__ (with `_normalize`). */
function _add(a, b, ctx) {
    const x = __pyExcHost(_tri)(a), y = __pyExcHost(_tri)(b);
    const f = _addFast(x, y, 0, ctx);
    if (f !== null) return f;
    if (_isSpecial(x) || _isSpecial(y)) {
        const ans = _checkNans(a, b, ctx);
        if (ans !== null) return ans;
        if (_isInf(x)) {
            if (x.sign !== y.sign && _isInf(y)) return __pyFnCall(__pyExcHost(ctx.raise), ctx, "InvalidOperation");
            return a;
        }
        if (_isInf(y)) return b;
    }
    // (both finite from here: the exponent arithmetic in one numeric type, `_Ctx.xN` / `xB`, exact either way)
    const X = ctx.xN !== null && typeof x.exp === "number" && typeof y.exp === "number" ? ctx.xN : ctx.xB;
    const xe = __pyFnCall(__pyExcHost(X.k), X, x.exp), ye = __pyFnCall(__pyExcHost(X.k), X, y.exp);
    const exp = xe < ye ? xe : ye;
    const negativezero = ctx.rounding === ROUND_FLOOR && x.sign !== y.sign ? 1 : 0;
    if (x.int === 0n && y.int === 0n) return _fix(_decE(negativezero ? 1 : Math.min(x.sign, y.sign), 0n, exp), ctx);
    const max = (p, q) => (p > q ? p : q);
    if (x.int === 0n) return _fix(_rescale(b, _canon(max(exp, ye - X.prec - X.one)), ctx.rounding), ctx);
    if (y.int === 0n) return _fix(_rescale(a, _canon(max(exp, xe - X.prec - X.one)), ctx.rounding), ctx);
    let op1 = { sign: x.sign, int: x.int, exp: xe }, op2 = { sign: y.sign, int: y.int, exp: ye };
    { // port: _pydecimal.py:_normalize (the shorter operand's digits below the result's reach become one sticky digit;
        // libmpdec _mpd_qaddsub: the shift that remains is at most prec + 3 digits beyond the longer coefficient)
        const [tmp, other] = op1.exp < op2.exp ? [op2, op1] : [op1, op2];
        const e = tmp.exp + __pyFnCall(__pyExcHost(X.k), X, Math.min(-1, _numDigits(tmp.int) - ctx.prec - 2));
        if (__pyFnCall(__pyExcHost(X.k), X, _numDigits(other.int)) + other.exp - X.one < e) {
            other.int = 1n;
            other.exp = e;
        }
        tmp.int *= _pow10(Number(tmp.exp - other.exp));
        tmp.exp = other.exp;
    }
    let rsign;
    if (op1.sign !== op2.sign) {
        if (op1.int === op2.int) return _fix(_decE(negativezero, 0n, exp), ctx);
        if (op1.int < op2.int) [op1, op2] = [op2, op1];
        if (op1.sign === 1) {
            rsign = 1;
            [op1.sign, op2.sign] = [op2.sign, op1.sign];
        } else rsign = 0;
    } else if (op1.sign === 1) {
        rsign = 1;
        op1.sign = op2.sign = 0;
    } else rsign = 0;
    const rint = op2.sign === 0 ? op1.int + op2.int : op1.int - op2.int;
    return _fix(_decE(rsign, rint, op1.exp), ctx);
}

/** port: _pydecimal.py:Decimal.__sub__ -- the NaN check first, then the sum with the negated operand. */
function _sub(a, b, ctx) {
    if (_isSpecial(__pyExcHost(_tri)(a)) || _isSpecial(__pyExcHost(_tri)(b))) {
        const ans = _checkNans(a, b, ctx);
        if (ans !== null) return ans;
    }
    const y = __pyExcHost(_tri)(b);
    return _add(a, _dec(y.sign ^ 1, y.int, y.exp), ctx);
}

/** port: _pydecimal.py:Decimal.__mul__. */
function _mul(a, b, ctx) {
    const x = __pyExcHost(_tri)(a), y = __pyExcHost(_tri)(b);
    const f = _mulFast(x, y, ctx);
    if (f !== null) return f;
    const rsign = x.sign ^ y.sign;
    if (_isSpecial(x) || _isSpecial(y)) {
        const ans = _checkNans(a, b, ctx);
        if (ans !== null) return ans;
        if (_isInf(x)) return _truthy(y) ? _INF[rsign] : __pyFnCall(__pyExcHost(ctx.raise), ctx, "InvalidOperation");
        if (_isInf(y)) return _truthy(x) ? _INF[rsign] : __pyFnCall(__pyExcHost(ctx.raise), ctx, "InvalidOperation");
    }
    const rexp = _E(x.exp) + _E(y.exp); // port: mpdecimal.c:_mpd_qmul (exp = a->exp + b->exp, exact)
    if (x.int === 0n || y.int === 0n) return _fix(_decE(rsign, 0n, rexp), ctx);
    return _fix(_decE(rsign, x.int * y.int, rexp), ctx);
}

/** port: _pydecimal.py:Decimal.__truediv__. */
function _truediv(a, b, ctx) {
    const x = __pyExcHost(_tri)(a), y = __pyExcHost(_tri)(b);
    const sign = x.sign ^ y.sign;
    if (_isSpecial(x) || _isSpecial(y)) {
        const ans = _checkNans(a, b, ctx);
        if (ans !== null) return ans;
        if (_isInf(x) && _isInf(y)) return __pyFnCall(__pyExcHost(ctx.raise), ctx, "InvalidOperation");
        if (_isInf(x)) return _INF[sign];
        if (_isInf(y)) {
            __pyFnCall(__pyExcHost(ctx.raise), ctx, "Clamped");
            return _decE(sign, 0n, __pyFnCall(__pyExcHost(ctx.Etiny), ctx));
        }
    }
    if (y.int === 0n) {
        if (x.int === 0n) return __pyFnCall(__pyExcHost(ctx.raise), ctx, "DivisionUndefined");
        return __pyFnCall(__pyExcHost(ctx.raise), ctx, "DivisionByZero", sign);
    }
    // the ideal exponent (both finite here), in one numeric type (`_Ctx.xN` / `xB`), exact either way
    const X = ctx.xN !== null && typeof x.exp === "number" && typeof y.exp === "number" ? ctx.xN : ctx.xB;
    const ideal = __pyFnCall(__pyExcHost(X.k), X, x.exp) - __pyFnCall(__pyExcHost(X.k), X, y.exp);
    let exp, coeff;
    if (x.int === 0n) {
        exp = ideal;
        coeff = 0n;
    } else {
        const shift = _numDigits(y.int) - _numDigits(x.int) + ctx.prec + 1;
        exp = ideal - __pyFnCall(__pyExcHost(X.k), X, shift);
        let remainder;
        if (shift >= 0) {
            const n = x.int * _pow10(shift);
            coeff = n / y.int;
            remainder = n % y.int;
        } else {
            const dv = y.int * _pow10(-shift);
            coeff = x.int / dv;
            remainder = x.int % dv;
        }
        if (remainder !== 0n) {
            if (coeff % 5n === 0n) coeff += 1n; // not exact: a sticky digit so the final rounding is correct
        } else {
            // exact: as close to the ideal exponent as possible
            while (exp < ideal && coeff % 10n === 0n) {
                coeff /= 10n;
                exp += X.one;
            }
        }
    }
    return _fix(_decE(sign, coeff, exp), ctx);
}

/** port: _pydecimal.py:Decimal._divide -- (self // other, self % other) for finite non-NaN self and nonzero other. */
function _divide(a, b, ctx) {
    const x = __pyExcHost(_tri)(a), y = __pyExcHost(_tri)(b);
    const sign = x.sign ^ y.sign;
    const xe = _E(x.exp);
    // (the ideal exponent is one of the operands' own, canonical)
    const ideal = _isInf(y) || xe < _E(y.exp) ? x.exp : y.exp;
    const expdiff = _adjB(x) - _adjB(y);
    if (x.int === 0n || _isInf(y) || expdiff <= -2n) return [_dec(sign, 0n, 0), _rescale(a, ideal, ctx.rounding)];
    if (expdiff <= ctx.precB) {
        // (the adjusted exponents are within prec of each other: the exponent difference is bounded by the digits)
        const ye = _E(y.exp);
        let i1 = x.int, i2 = y.int;
        if (xe >= ye) i1 *= _pow10(Number(xe - ye));
        else i2 *= _pow10(Number(ye - xe));
        const q = i1 / i2, r = i1 % i2;
        if (q < _pow10(ctx.prec)) return [_dec(sign, q, 0), _dec(x.sign, r, ideal)];
    }
    const ans = __pyFnCall(__pyExcHost(ctx.raise), ctx, "DivisionImpossible");
    return [ans, ans];
}

/** port: _pydecimal.py:Decimal.__floordiv__. */
function _floordiv(a, b, ctx) {
    const x = __pyExcHost(_tri)(a), y = __pyExcHost(_tri)(b);
    const ans = _checkNans(a, b, ctx);
    if (ans !== null) return ans;
    if (_isInf(x)) return _isInf(y) ? __pyFnCall(__pyExcHost(ctx.raise), ctx, "InvalidOperation") : _INF[x.sign ^ y.sign];
    if (!_truthy(y)) return _truthy(x) ? __pyFnCall(__pyExcHost(ctx.raise), ctx, "DivisionByZero", x.sign ^ y.sign) : __pyFnCall(__pyExcHost(ctx.raise), ctx, "DivisionUndefined");
    // libmpdec mpd_qdivint rounds a finite divisor's quotient to the context; x // Inf is the exact signed zero
    return _isInf(y) ? _divide(a, b, ctx)[0] : _fix(_divide(a, b, ctx)[0], ctx);
}

/** port: _pydecimal.py:Decimal.__mod__. */
function _mod(a, b, ctx) {
    const x = __pyExcHost(_tri)(a), y = __pyExcHost(_tri)(b);
    const ans = _checkNans(a, b, ctx);
    if (ans !== null) return ans;
    if (_isInf(x)) return __pyFnCall(__pyExcHost(ctx.raise), ctx, "InvalidOperation");
    if (!_truthy(y)) return _truthy(x) ? __pyFnCall(__pyExcHost(ctx.raise), ctx, "InvalidOperation") : __pyFnCall(__pyExcHost(ctx.raise), ctx, "DivisionUndefined");
    return _fix(_divide(a, b, ctx)[1], ctx);
}

/** port: _pydecimal.py:Decimal.__divmod__. */
function _divmod(a, b, ctx) {
    const x = __pyExcHost(_tri)(a), y = __pyExcHost(_tri)(b);
    const ans = _checkNans(a, b, ctx);
    if (ans !== null) return [ans, ans];
    const sign = x.sign ^ y.sign;
    if (_isInf(x)) {
        if (_isInf(y)) {
            const r = __pyFnCall(__pyExcHost(ctx.raise), ctx, "InvalidOperation");
            return [r, r];
        }
        return [_INF[sign], __pyFnCall(__pyExcHost(ctx.raise), ctx, "InvalidOperation")];
    }
    if (!_truthy(y)) {
        if (!_truthy(x)) {
            const r = __pyFnCall(__pyExcHost(ctx.raise), ctx, "DivisionUndefined");
            return [r, r];
        }
        return [__pyFnCall(__pyExcHost(ctx.raise), ctx, "DivisionByZero", sign), __pyFnCall(__pyExcHost(ctx.raise), ctx, "InvalidOperation")];
    }
    const [q, r] = _divide(a, b, ctx);
    return [_isInf(y) ? q : _fix(q, ctx), _fix(r, ctx)]; // rounded to the context as libmpdec mpd_qdivmod does
}

/** divmod() as a Python tuple. */
function _divmodTuple(a, b, ctx) {
    const [q, r] = _divmod(a, b, ctx);
    return __pyMarkTuple([q, r]);
}

/** port: _pydecimal.py:Decimal.__neg__ / __pos__ (copy_abs for a zero unless ROUND_FLOOR, then `_fix`). */
function _unary(a, neg, ctx) {
    const x = __pyExcHost(_tri)(a);
    if (_isSpecial(x)) {
        const ans = _checkNans(a, undefined, ctx);
        if (ans !== null) return ans;
    }
    let ans;
    if (x.int === 0n && !_isSpecial(x) && ctx.rounding !== ROUND_FLOOR) ans = _dec(0, x.int, x.exp);
    else ans = neg ? _dec(x.sign ^ 1, x.int, x.exp) : _dec(x.sign, x.int, x.exp);
    return _fix(ans, ctx);
}
/** port: _pydecimal.py:Decimal.__abs__ (round=True). */
function _abs(a, ctx) {
    const x = __pyExcHost(_tri)(a);
    if (_isSpecial(x)) {
        const ans = _checkNans(a, undefined, ctx);
        if (ans !== null) return ans;
    }
    return _unary(a, x.sign === 1, ctx);
}

/** port: _pydecimal.py:Decimal.quantize. */
function _quantize(a, e, rounding, ctx) {
    const x = __pyExcHost(_tri)(a), y = __pyExcHost(_tri)(e);
    if (rounding === null || rounding === undefined) rounding = ctx.rounding;
    const f = _quantizeFast(x, y, rounding, ctx);
    if (f !== null) return f;
    if (_isSpecial(x) || _isSpecial(y)) {
        const ans = _checkNans(a, e, ctx);
        if (ans !== null) return ans;
        if (_isInf(y) || _isInf(x)) {
            if (_isInf(y) && _isInf(x)) return a;
            return __pyFnCall(__pyExcHost(ctx.raise), ctx, "InvalidOperation");
        }
    }
    // port: mpdecimal.c:mpd_qquantize (`b->exp > ctx->emax || b->exp < mpd_etiny(ctx)`), exact in BigInt
    const ye = _E(y.exp);
    if (!(__pyFnCall(__pyExcHost(ctx.Etiny), ctx) <= ye && ye <= ctx.EmaxB)) return __pyFnCall(__pyExcHost(ctx.raise), ctx, "InvalidOperation");
    if (x.int === 0n) return _fix(_dec(x.sign, 0n, y.exp), ctx);
    const xLen = _numDigits(x.int);
    const adj = _E(x.exp) + BigInt(xLen) - 1n; // _adjusted(x)
    if (adj > ctx.EmaxB) return __pyFnCall(__pyExcHost(ctx.raise), ctx, "InvalidOperation");
    if (adj - ye + 1n > ctx.precB) return __pyFnCall(__pyExcHost(ctx.raise), ctx, "InvalidOperation");
    const ans = _rescaleNonzero(x, xLen, y.exp, rounding);
    const r = __pyExcHost(_tri)(ans);
    const rLen = _numDigits(r.int), rAdj = ye + BigInt(rLen) - 1n; // _adjusted(r) (a zero's is its exponent)
    if (rAdj > ctx.EmaxB) return __pyFnCall(__pyExcHost(ctx.raise), ctx, "InvalidOperation");
    if (rLen > ctx.prec) return __pyFnCall(__pyExcHost(ctx.raise), ctx, "InvalidOperation");
    if (r.int !== 0n && rAdj < ctx.EminB) __pyFnCall(__pyExcHost(ctx.raise), ctx, "Subnormal");
    if (ye > _E(x.exp)) {
        if (_cmp(r, x) !== 0) __pyFnCall(__pyExcHost(ctx.raise), ctx, "Inexact");
        __pyFnCall(__pyExcHost(ctx.raise), ctx, "Rounded");
    }
    return _fix(ans, ctx);
}

/** port: _pydecimal.py:Decimal._cmp (two non-NaN triples): -1, 0 or 1. */
function _cmp(a, b) {
    if (_isSpecial(a) || _isSpecial(b)) {
        const ai = _isInf(a), bi = _isInf(b);
        return ai === bi ? 0 : ai < bi ? -1 : 1;
    }
    if (a.int === 0n) return b.int === 0n ? 0 : (b.sign ? 1 : -1);
    if (b.int === 0n) return a.sign ? -1 : 1;
    if (b.sign < a.sign) return -1;
    if (a.sign < b.sign) return 1;
    const s = a.sign ? -1 : 1;
    const aa = _adjB(a), ba = _adjB(b);
    if (aa === ba) {
        // (equal adjusted exponents: the exponents differ by the difference of the digit counts)
        const ae = _E(a.exp), be = _E(b.exp);
        const m = ae < be ? ae : be;
        const p = a.int * _pow10(Number(ae - m)), q = b.int * _pow10(Number(be - m));
        return p === q ? 0 : p < q ? -s : s;
    }
    return aa > ba ? s : -s;
}

/** port: _pydecimal.py:Decimal.compare (a NaN result, a signaling NaN signals). */
function _compare(a, b, ctx) {
    const x = __pyExcHost(_tri)(a), y = __pyExcHost(_tri)(b);
    if (_isSpecial(x) || (_truthy(y) && _isSpecial(y))) {
        const ans = _checkNans(a, b, ctx);
        if (ans !== null) return ans;
    }
    const c = _cmp(x, y);
    return _dec(c < 0 ? 1 : 0, BigInt(Math.abs(c)), 0);
}

/** port: _decimal.c:convert_op_cmp -- the operands of a rich comparison: a Decimal and an int as themselves, a float
 *  EXACTLY (FloatOperation is a flag for == / != and a signal for ordering), a complex with a zero imaginary part for
 *  == / != only, a Fraction n/d as (self * d, n); else null (NotImplemented). */
function _convertCmp(self, other, eq, ctx) {
    const o = _kind(other);
    const v = __pyExcHost(_tri)(self);
    switch (o.k) {
        case "dec": return [v, o.t];
        case "int": return [v, _fromIntTriple(o.v)];
        case "float":
            __pyFnCall(__pyExcHost(ctx.raise), ctx, "FloatOperation");
            return [v, _fromFloatTriple(o.v)];
        case "complex":
            if (!eq || o.im !== 0) return null;
            __pyFnCall(__pyExcHost(ctx.raise), ctx, "FloatOperation");
            return [v, _fromFloatTriple(o.re)];
        case "frac": {
            const w = _fromIntTriple(o.n);
            if (_isSpecial(v)) return [v, w];
            return [{ sign: v.sign, int: v.int * o.d, exp: v.exp }, w]; // multiply_by_denominator (exact)
        }
        default: return null;
    }
}

/** port: _decimal.c:dec_richcompare (mpd_qcmp: a NaN compares as unordered; a signaling NaN, or any NaN under an
 *  ordering operator, signals InvalidOperation). `op` is one of "eq" "ne" "lt" "le" "gt" "ge". */
function _richcmp(self, other, op) {
    const eq = op === "eq" || op === "ne";
    const ctx = _enter();
    let p;
    try {
        p = _convertCmp(self, other, eq, ctx);
        if (p !== null && (_isNan(p[0]) || _isNan(p[1])) && (_isNan(p[0]) === 2 || _isNan(p[1]) === 2 || !eq)) {
            __pyFnCall(__pyExcHost(ctx.raise), ctx, "InvalidOperation");
        }
    } finally {
        _leave(ctx);
    }
    _finish(ctx);
    if (p === null) return __pyNotImplemented;
    const [a, b] = p;
    if (_isNan(a) || _isNan(b)) return op === "ne";
    const r = _cmp(a, b);
    switch (op) {
        case "eq": return r === 0;
        case "ne": return r !== 0;
        case "le": return r <= 0;
        case "ge": return r >= 0;
        case "lt": return r === -1;
        default: return r === 1;
    }
}

// port: _decimal.c:_dec_hash (64-bit: _PyHASH_MODULUS = 2**61 - 1, the inverse of 10 modulo it, _PyHASH_INF)
const _HMOD = (1n << 61n) - 1n, _HINF = 314159;
function _modpow(b, e, m) {
    let r = 1n;
    b %= m;
    while (e > 0n) {
        if (e & 1n) r = (r * b) % m;
        b = (b * b) % m;
        e >>= 1n;
    }
    return r;
}
const _H10INV = 2075258708292324556n;
function _hash(d, nanToken) {
    const t = __pyExcHost(_tri)(d);
    if (_isSpecial(t)) {
        if (_isNan(t) === 2) throw new TypeError_("Cannot hash a signaling NaN value");
        if (_isNan(t)) return pyHash(nanToken()); // PyObject_GenericHash: the object's identity
        return t.sign ? -_HINF : _HINF;
    }
    const e = _E(t.exp);
    const eh = e >= 0n ? _modpow(10n, e, _HMOD) : _modpow(_H10INV, -e, _HMOD);
    const h = (t.int * eh) % _HMOD;
    let ans = t.sign ? -h : h;
    if (ans === -1n) ans = -2n;
    return _pyInt(ans);
}

/** port: _pydecimal.py:Decimal.__str__ (eng=False: to-scientific-string; eng=True: to-engineering-string). */
function _toString(t, eng, capitals) {
    const sign = t.sign ? "-" : "";
    if (_isSpecial(t)) {
        if (t.exp === "F") return sign + "Infinity";
        return sign + (t.exp === "n" ? "NaN" : "sNaN") + (t.int === 0n ? "" : __pyFnCall(__pyExcHost(t.int.toString), t.int));
    }
    const int = __pyFnCall(__pyExcHost(t.int.toString), t.int);
    // leftdigits in BigInt (exact for every exponent); dotplace is always small: (-6, len] or 1 or -2 .. 3
    const leftdigits = _E(t.exp) + BigInt(int.length);
    let dotplace;
    if (t.exp <= 0 && leftdigits > -6n) dotplace = Number(leftdigits);
    else if (!eng) dotplace = 1;
    else if (t.int === 0n) dotplace = Number(_pymod(leftdigits + 1n, 3n)) - 1;
    else dotplace = Number(_pymod(leftdigits - 1n, 3n)) + 1;
    let intpart, fracpart;
    if (dotplace <= 0) {
        intpart = "0";
        fracpart = "." + "0".repeat(-dotplace) + int;
    } else if (dotplace >= int.length) {
        intpart = int + "0".repeat(dotplace - int.length);
        fracpart = "";
    } else {
        intpart = __pyFnCall(__pyExcHost(int.slice), int, 0, dotplace);
        fracpart = "." + __pyFnCall(__pyExcHost(int.slice), int, dotplace);
    }
    let exp = "";
    const e = leftdigits - BigInt(dotplace);
    if (e !== 0n) exp = (capitals ? "E" : "e") + (e >= 0n ? "+" + e : "-" + -e);
    return sign + intpart + fracpart + exp;
}
const _pymod = (a, b) => ((a % b) + b) % b; // (BigInt operands)

/** port: _decimal.c:dec_as_long -- the value rounded to an integer under `rounding` (the precision is not observed). */
function _asLong(d, rounding) {
    const t = __pyExcHost(_tri)(d);
    if (_isNan(t)) throw new ValueError("cannot convert NaN to integer");
    if (_isInf(t)) throw new OverflowError("cannot convert Infinity to integer");
    if (t.int === 0n) return 0; // (a zero's integer is 0 whatever its exponent: no digits are built)
    if (t.exp > _DIGITS_BOUND) throw _refuse("an integer of more than 10**8 digits from a Decimal");
    const r = __pyExcHost(_tri)(t.exp >= 0 ? d : _rescale(d, 0, rounding));
    let v = r.int * _pow10(Number(r.exp)); // (0 .. 10**8: narrow)
    if (r.sign) v = -v;
    return _pyInt(v);
}

// ------------------------------------------------------------------------------------------------ __format__
// port: _pydecimal.py:_parse_format_specifier_regex, as a code-point parse ([[fill]align][sign][z][#][0][width]
// [,|_][.[precision][,|_]][type]); `null` when the spec does not match
function _parseSpec(spec) {
    const cps = [...spec];
    let i = 0;
    const out = { fill: null, align: null, sign: null, z: false, alt: false, zeropad: false, width: null,
        sep: null, precision: null, fracSep: null, type: null };
    const isAlign = (c) => c === "<" || c === ">" || c === "=" || c === "^";
    if (cps.length >= 2 && isAlign(cps[1])) {
        out.fill = cps[0];
        out.align = cps[1];
        i = 2;
    } else if (cps.length >= 1 && isAlign(cps[0])) {
        out.align = cps[0];
        i = 1;
    }
    if (cps[i] === "-" || cps[i] === "+" || cps[i] === " ") out.sign = cps[i++];
    if (cps[i] === "z") { out.z = true; i++; }
    if (cps[i] === "#") { out.alt = true; i++; }
    if (cps[i] === "0") { out.zeropad = true; i++; }
    // `\d` of a str pattern: any Unicode decimal digit (int() reads it)
    const isDigit = (c) => c !== undefined && __ucdDecimal(__pyFnCall(__pyExcHost(c.codePointAt), c, 0)) >= 0;
    const digit = (c) => String(__ucdDecimal(__pyFnCall(__pyExcHost(c.codePointAt), c, 0)));
    let w = "";
    while (isDigit(cps[i])) w += digit(cps[i++]);
    if (w !== "") out.width = w;
    if (cps[i] === "," || cps[i] === "_") out.sep = cps[i++];
    if (cps[i] === "." && (isDigit(cps[i + 1]) || cps[i + 1] === "," || cps[i + 1] === "_")) {
        i++;
        let p = "";
        while (isDigit(cps[i])) p += digit(cps[i++]);
        if (p !== "") out.precision = p;
        if (cps[i] === "," || cps[i] === "_") out.fracSep = cps[i++];
    }
    if (cps[i] !== undefined && "eEfFgGn%".includes(cps[i]) && cps[i].length === 1) out.type = cps[i++];
    return i === cps.length ? out : null;
}

/** port: _decimal.c:dec_format, whose spec grammar is libmpdec's with `_pydecimal.py:Decimal.__format__` behind it;
 *  every ValueError reads 'invalid format string' (`pydec_format`). The 'N' type (deprecated in CPython) is refused. */
function _format(d, specifier) {
    if (typeof specifier !== "string") throw new TypeError_("format arg must be str");
    if (specifier.length > 0 && specifier[specifier.length - 1] === "N") throw _refuse("format type 'N'");
    const bad = () => new ValueError("invalid format string");
    const m = _parseSpec(specifier);
    if (m === null) throw bad();
    // port: _pydecimal.py:_parse_format_specifier
    if (m.zeropad && (m.fill !== null || m.align !== null)) throw bad();
    if ((m.width !== null && __pyFnCall(__pyExcHost(m.width.replace), m.width, /^0+/, "").length > 8) || (m.precision !== null && __pyFnCall(__pyExcHost(m.precision.replace), m.precision, /^0+/, "").length > 8)) {
        throw _refuse("a format width or precision of 10**8 or more");
    }
    const spec = {
        fill: m.fill ?? " ", align: m.align ?? ">", sign: m.sign ?? "-", noNeg0: m.z, alt: m.alt, zeropad: m.zeropad,
        minimumwidth: m.width === null ? 0 : Number(m.width), precision: m.precision === null ? null : Number(m.precision),
        type: m.type, thousandsSep: m.sep, fracSep: m.fracSep ?? "",
    };
    if (spec.precision === 0 && (spec.type === null || "gGn".includes(spec.type))) spec.precision = 1;
    if (spec.type === "n") {
        // the C locale (no `locale.setlocale` exists here): thousands_sep '', grouping [], decimal_point '.'
        spec.type = "g";
        if (spec.thousandsSep !== null) throw bad();
        spec.thousandsSep = "";
        spec.grouping = [];
    } else {
        if (spec.thousandsSep === null) spec.thousandsSep = "";
        spec.grouping = [3, 0];
    }
    spec.decimalPoint = ".";
    let t = __pyExcHost(_tri)(d);
    const ctx = _ctx();
    if (_isSpecial(t)) { // port: _pydecimal.py:Decimal.__format__ (a special ignores the type and precision)
        const sign = _formatSign(t.sign, spec);
        let body = _toString({ sign: 0, int: t.int, exp: t.exp }, false, 1);
        if (spec.type === "%") body += "%";
        return _formatAlign(sign, body, spec);
    }
    if (spec.type === null) spec.type = ["g", "G"][ctx.capitals];
    let v = d;
    if (spec.type === "%") v = _decE(t.sign, t.int, _E(t.exp) + 2n);
    const rounding = ctx.rounding;
    const precision = spec.precision;
    // a fixed-point form keeps the integer digits (adjusted + 1, unchanged by the rescale below up to a carry): a
    // nonzero value with more of them than the bound and the carry is refused before the rescale builds them (a small
    // value's rescale keeps one sticky digit and builds nothing; the bound after it decides that side)
    if ("fF%".includes(spec.type) && t.int !== 0n && _adjB(__pyExcHost(_tri)(v)) + 1n > BigInt(_DIGITS_BOUND) + 1n) {
        throw _refuse("a fixed-point format of more than 10**8 digits");
    }
    if (precision !== null) {
        if ("eE".includes(spec.type)) v = _roundPlaces(v, precision + 1, rounding);
        else if ("fF%".includes(spec.type)) v = _rescale(v, -precision, rounding);
        else if ("gG".includes(spec.type) && _numDigits(__pyExcHost(_tri)(v).int) > precision) v = _roundPlaces(v, precision, rounding);
    }
    t = __pyExcHost(_tri)(v);
    if (t.int === 0n && t.exp > 0 && "fF%".includes(spec.type)) {
        v = _rescale(v, 0, rounding);
        t = __pyExcHost(_tri)(v);
    }
    const adjustedSign = t.int === 0n && spec.noNeg0 && t.sign ? 0 : t.sign;
    const int = __pyFnCall(__pyExcHost(t.int.toString), t.int);
    const leftdigits = _E(t.exp) + BigInt(int.length);
    if ("fF%".includes(spec.type) && (leftdigits > BigInt(_DIGITS_BOUND) || leftdigits < -BigInt(_DIGITS_BOUND))) {
        throw _refuse("a fixed-point format of more than 10**8 digits");
    }
    // dotplace is small on every arm (a fixed-point one is bounded just above)
    let dotplace;
    if ("eE".includes(spec.type)) dotplace = t.int === 0n && precision !== null ? 1 - precision : 1;
    else if ("fF%".includes(spec.type)) dotplace = Number(leftdigits);
    else dotplace = t.exp <= 0 && leftdigits > -6n ? Number(leftdigits) : 1;
    let intpart, fracpart;
    if (dotplace < 0) {
        intpart = "0";
        fracpart = "0".repeat(-dotplace) + int;
    } else if (dotplace > int.length) {
        intpart = int + "0".repeat(dotplace - int.length);
        fracpart = "";
    } else {
        intpart = __pyFnCall(__pyExcHost(int.slice), int, 0, dotplace) || "0";
        fracpart = __pyFnCall(__pyExcHost(int.slice), int, dotplace);
    }
    return _formatNumber(adjustedSign, intpart, fracpart, leftdigits - BigInt(dotplace), spec);
}
/** port: _pydecimal.py:_format_sign. */
function _formatSign(isNegative, spec) {
    if (isNegative) return "-";
    return spec.sign === " " || spec.sign === "+" ? spec.sign : "";
}
/** port: _pydecimal.py:_format_align (widths in code points). */
function _formatAlign(sign, body, spec) {
    const len = (s) => [...s].length;
    const n = spec.minimumwidth - len(sign) - len(body);
    const padding = n > 0 ? __pyFnCall(__pyExcHost(spec.fill.repeat), spec.fill, n) : "";
    switch (spec.align) {
        case "<": return sign + body + padding;
        case ">": return padding + sign + body;
        case "=": return sign + padding + body;
        default: { // "^"
            const p = [...padding], half = Math.floor(p.length / 2);
            return p.slice(0, half).join("") + sign + body + p.slice(half).join("");
        }
    }
}
/** port: _pydecimal.py:_insert_thousands_sep (with _group_lengths over [3, 0] or []). */
function _insertThousandsSep(digits, spec, minWidth) {
    const sep = spec.thousandsSep;
    const groups = [];
    if (spec.grouping.length) { // [3, 0]: groups of 3, repeated
        for (;;) {
            const l = Math.min(Math.max(digits.length, minWidth, 1), 3);
            groups.push("0".repeat(Math.max(0, l - digits.length)) + __pyFnCall(__pyExcHost(digits.slice), digits, Math.max(0, digits.length - l)));
            digits = __pyFnCall(__pyExcHost(digits.slice), digits, 0, Math.max(0, digits.length - l));
            minWidth -= l;
            if (!digits && minWidth <= 0) break;
            minWidth -= sep.length;
        }
    } else {
        const l = Math.max(digits.length, minWidth, 1);
        groups.push("0".repeat(l - digits.length) + digits);
    }
    return (($r) => __pyFnCall(__pyExcHost($r.join), $r, sep))(groups.reverse());
}
/** port: _pydecimal.py:_format_number (`exp` a BigInt). */
function _formatNumber(isNegative, intpart, fracpart, exp, spec) {
    const sign = _formatSign(isNegative, spec);
    if (fracpart && spec.fracSep) {
        const parts = [];
        for (let p = 0; p < fracpart.length; p += 3) parts.push(__pyFnCall(__pyExcHost(fracpart.slice), fracpart, p, p + 3));
        fracpart = parts.join(spec.fracSep);
    }
    if (fracpart || spec.alt) fracpart = spec.decimalPoint + fracpart;
    if (exp !== 0n || "eE".includes(spec.type)) {
        const echar = { E: "E", e: "e", G: "E", g: "e" }[spec.type];
        fracpart += echar + (exp >= 0n ? "+" + exp : "-" + -exp);
    }
    if (spec.type === "%") fracpart += "%";
    const minWidth = spec.zeropad ? spec.minimumwidth - [...fracpart].length - sign.length : 0;
    intpart = _insertThousandsSep(intpart, spec, minWidth);
    return _formatAlign(sign, intpart + fracpart, spec);
}

// ------------------------------------------------------------------------------------------------ the class
const _CTOR_SIG = "(value=, context=)";
const _QUANTIZE_SIG = "(exp, rounding=None, context=None)";
const _CTX_SIG = "(context=None)";
const _OTHER_CTX_SIG = "(other, context=None)";

/** Run `f(ctx)` in the current context and finish it (raise a trapped signal). */
function _run(f) {
    const ctx = _enter();
    let r;
    try {
        r = f(ctx);
    } finally {
        _leave(ctx);
    }
    return _finish(ctx, r);
}
/** A binary arithmetic slot: NotImplemented for an operand that is neither a Decimal nor an int (read once);
 *  `f(a, b, ctx)`, or `f(b, a, ctx)` for a reflected slot (`swap`). */
function _binop(a, b, f, swap) {
    const t = _convertOther(b);
    if (t === null) return __pyNotImplemented;
    const bd = __pyExcHost(_isDec)(b) ? b : _dec(t.sign, t.int, t.exp);
    const ctx = _enter();
    let r;
    try {
        r = swap ? f(bd, a, ctx) : f(a, bd, ctx);
    } finally {
        _leave(ctx);
    }
    return _finish(ctx, r);
}

export class Decimal {

    #pymade = __PY_STAMP_decimal.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)
    #t;

    // port: _decimal.c:dec_new -> PyDecType_FromObjectExact (Decimal(value="0", context=None))
    constructor(value, context, raw2, raw3) {
        // (a triple is never mutated once it is a Decimal's: every operation builds a new one)
        if (value === _RAW) {
            this.#t = { sign: context, int: raw2, exp: raw3 };
            return;
        }
        // one positional str (a primitive: never a keyword carrier, never a Decimal) binds `value` as is
        if (arguments.length !== 1 || typeof value !== "string") {
            [value, context] = __pyBindSig("Decimal", _CTOR_SIG, arguments);
            _checkContext(context);
            // port: _decimal.c:PyDecType_FromDecimalExact -- `type == &PyDec_Type && PyDec_CheckExact(v)`: the same
            // object
            if (new.target === Decimal && __pyExcHost(_isDec)(value) && Object.getPrototypeOf(value) === Decimal.prototype) return value;
        }
        const ctx = _enter();
        let t;
        try {
            t = _fromValue(value, ctx);
        } finally {
            _leave(ctx);
        }
        _finish(ctx);
        this.#t = { sign: t.sign, int: t.int, exp: t.exp };
    }

    static {
        _isDec = (x) => x !== null && typeof x === "object" && #t in x;
        _tri = (d) => (__pyExcHost(_isDec)(d) ? d.#t : d); // a Decimal's triple (a bare triple passes through)
    }

    // port: _decimal.c:dec_from_float (the classmethod; an int is converted exactly too)
    static from_float(f) {
        const o = _kind(f);
        let t;
        if (o.k === "int") t = _fromIntTriple(o.v);
        else if (o.k === "float") t = _fromFloatTriple(o.v);
        else throw new TypeError_("argument must be int or float");
        return this === Decimal ? _dec(t.sign, t.int, t.exp) : new this(_dec(t.sign, t.int, t.exp));
    }
    // port: _decimal.c:dec_from_number (3.14: an int, a float or a Decimal; never a str or a tuple)
    static from_number(n) {
        const o = _kind(n);
        let t;
        // port: _decimal.c:PyDecType_FromDecimalExact (via PyDecType_FromNumberExact): the same object
        if (o.k === "dec" && this === Decimal && Object.getPrototypeOf(n) === Decimal.prototype) return n;
        if (o.k === "dec") t = o.t;
        else if (o.k === "int") t = _fromIntTriple(o.v);
        else if (o.k === "float") t = _fromFloatTriple(o.v);
        else throw new TypeError_(`conversion from ${__pyTypeName(n)} to Decimal is not supported`);
        return this === Decimal ? _dec(t.sign, t.int, t.exp) : new this(_dec(t.sign, t.int, t.exp));
    }

    // ---- arithmetic (port: _decimal.c:nm_mpd_qadd ... via CONVERT_BINOP: NotImplemented for a non-int operand)
    // (each tries its guarded fast path first: `_FAST`, no status, no signal walk; `_tri(this)`, as the full path reads
    // its receiver)
    __add__(o) {
        const t = _fastOperand(o);
        return (t !== null ? _addFast(__pyExcHost(_tri)(this), t, 0, _FAST) : null) ?? _binop(this, o, _add);
    }
    __radd__(o) {
        const t = _fastOperand(o);
        return (t !== null ? _addFast(t, __pyExcHost(_tri)(this), 0, _FAST) : null) ?? _binop(this, o, _add, true);
    }
    __sub__(o) {
        const t = _fastOperand(o);
        return (t !== null ? _addFast(__pyExcHost(_tri)(this), t, 1, _FAST) : null) ?? _binop(this, o, _sub);
    }
    __rsub__(o) {
        const t = _fastOperand(o);
        return (t !== null ? _addFast(t, __pyExcHost(_tri)(this), 1, _FAST) : null) ?? _binop(this, o, _sub, true);
    }
    __mul__(o) {
        const t = _fastOperand(o);
        return (t !== null ? _mulFast(__pyExcHost(_tri)(this), t, _FAST) : null) ?? _binop(this, o, _mul);
    }
    __rmul__(o) {
        const t = _fastOperand(o);
        return (t !== null ? _mulFast(t, __pyExcHost(_tri)(this), _FAST) : null) ?? _binop(this, o, _mul, true);
    }
    __truediv__(o) { return _binop(this, o, _truediv); }
    __rtruediv__(o) { return _binop(this, o, _truediv, true); }
    __floordiv__(o) { return _binop(this, o, _floordiv); }
    __rfloordiv__(o) { return _binop(this, o, _floordiv, true); }
    __mod__(o) { return _binop(this, o, _mod); }
    __rmod__(o) { return _binop(this, o, _mod, true); }
    __divmod__(o) { return _binop(this, o, _divmodTuple); }
    __rdivmod__(o) { return _binop(this, o, _divmodTuple, true); }

    __neg__() { return _run((ctx) => _unary(this, true, ctx)); }
    __pos__() { return _run((ctx) => _unary(this, false, ctx)); }
    __abs__() { return _run((ctx) => _abs(this, ctx)); }
    __bool__() { return _truthy(this.#t); }

    // ---- comparisons
    __eq__(o) { return _richcmp(this, o, "eq"); }
    __ne__(o) { return _richcmp(this, o, "ne"); }
    __lt__(o) { return _richcmp(this, o, "lt"); }
    __le__(o) { return _richcmp(this, o, "le"); }
    __gt__(o) { return _richcmp(this, o, "gt"); }
    __ge__(o) { return _richcmp(this, o, "ge"); }
    __hash__() { return _hash(this, () => _nanToken(this)); }

    compare() {
        const [other, context] = __pyBindSig("compare", _OTHER_CTX_SIG, arguments);
        _checkContext(context);
        const b = _convertRaise(other);
        return _run((ctx) => _compare(this, _dec(b.sign, b.int, b.exp), ctx));
    }

    quantize() {
        // 1 to 3 positional arguments and no keyword carrier bind in order (the binder's own result for them); the
        // method keeps no declared parameters (its arity is read like every stamped method's)
        const n = arguments.length;
        const [exp, rounding, context] = n >= 1 && n <= 3 && !__pyIsKw(arguments[n - 1])
            ? [arguments[0], arguments[1], arguments[2]] : __pyBindSig("quantize", _QUANTIZE_SIG, arguments);
        _checkContext(context);
        const r = rounding === undefined || rounding === null ? null : _getRound(rounding);
        const e = _convertRaise(exp);
        return _quantizeFast(__pyExcHost(_tri)(this), e, r ?? _FAST.rounding, _FAST)
            ?? _run((ctx) => _quantize(this, _dec(e.sign, e.int, e.exp), r, ctx));
    }

    // port: _decimal.c:PyDec_Round -- round(d) is an int (ROUND_HALF_EVEN), round(d, n) quantizes to 1E-n
    __round__(n) {
        if (arguments.length === 0 || n === undefined || n === null) return _asLong(this, ROUND_HALF_EVEN);
        const o = _kind(n);
        if (o.k !== "int") throw new TypeError_("optional arg must be an integer");
        if (o.v > 9223372036854775807n || o.v < -9223372036854775808n) {
            throw new OverflowError("Python int too large to convert to C ssize_t");
        }
        // the target exponent -n (a C ssize_t; MPD_SSIZE_MIN maps to MAX), exact: quantize's bounds decide
        const e = o.v === -9223372036854775808n ? 9223372036854775807n : -o.v;
        return _run((ctx) => _quantize(this, _decE(0, 1n, e), null, ctx));
    }
    __floor__() { return _asLong(this, ROUND_FLOOR); } // port: _decimal.c:dec_floor
    __ceil__() { return _asLong(this, ROUND_CEILING); } // port: _decimal.c:dec_ceil
    __trunc__() { return _asLong(this, ROUND_DOWN); } // port: _decimal.c:dec_trunc
    __int__() { return _asLong(this, ROUND_DOWN); } // port: _decimal.c:dec_int (nb_int = dec_as_long ROUND_DOWN)

    // port: _decimal.c:PyDec_AsFloat -- float(str(d)); a NaN is float('nan') with its sign; a signaling NaN raises
    valueOf() {
        const t = this.#t;
        if (_isNan(t) === 2) throw new ValueError("cannot convert signaling NaN to float");
        if (_isNan(t)) return t.sign ? -NaN : NaN;
        if (_isInf(t)) return t.sign ? -Infinity : Infinity;
        return Number(_toString(t, false, 1));
    }
    __float__() { return __pyF(__pyFnCall(__pyExcHost(this.valueOf), this)); }

    // port: _decimal.c:dec_real / dec_imag / dec_conjugate
    get real() { return this; }
    get imag() { return _dec(0, 0n, 0); }
    conjugate() { return this; }

    // port: _decimal.c:dec_str / dec_repr (the current context's capitals: 1)
    toString() { return _toString(this.#t, false, 1); }
    __str__() { return __pyFnCall(__pyExcHost(this.toString), this); }
    __repr__() { return `Decimal('${__pyFnCall(__pyExcHost(this.toString), this)}')`; }
    to_eng_string() {
        const [context] = __pyBindSig("to_eng_string", _CTX_SIG, arguments);
        _checkContext(context);
        return _toString(this.#t, true, 1);
    }
    __format__(spec) { return _format(this, __pyUnbox(spec)); }

    // port: _decimal.c:dec_mpd_adjexp and the context-free predicates / quiet copies
    adjusted() { return _pyInt(_adjB(this.#t)); } // a Python int (a BigInt beyond 2**53)
    is_nan() { return _isNan(this.#t) !== 0; }
    is_qnan() { return _isNan(this.#t) === 1; }
    is_snan() { return _isNan(this.#t) === 2; }
    is_infinite() { return _isInf(this.#t) !== 0; }
    is_finite() { return !_isSpecial(this.#t); }
    is_zero() { return !_isSpecial(this.#t) && this.#t.int === 0n; }
    is_signed() { return this.#t.sign === 1; }
    is_canonical() { return true; }
    canonical() { return this; }
    radix() { return _dec(0, 10n, 0); }
    copy_abs() { return _dec(0, this.#t.int, this.#t.exp); }
    copy_negate() { return _dec(this.#t.sign ^ 1, this.#t.int, this.#t.exp); }
    copy_sign() {
        const [other, context] = __pyBindSig("copy_sign", _OTHER_CTX_SIG, arguments);
        _checkContext(context);
        const b = _convertRaise(other);
        return _dec(b.sign, this.#t.int, this.#t.exp);
    }
    // port: _pydecimal.py:Decimal.as_integer_ratio (texts: _decimal.c:dec_as_integer_ratio)
    as_integer_ratio() {
        const t = this.#t;
        if (_isNan(t)) throw new ValueError("cannot convert NaN to integer ratio");
        if (_isInf(t)) throw new OverflowError("cannot convert Infinity to integer ratio");
        const num = _pyInt;
        if (t.int === 0n) return __pyMarkTuple([0, 1]);
        // (below the bound the exponent is narrow)
        if (t.exp > _DIGITS_BOUND || t.exp < -_DIGITS_BOUND) throw _refuse("Decimal.as_integer_ratio of an exponent beyond 10**8");
        let n = t.int, d;
        if (t.exp >= 0) {
            n *= _pow10(t.exp);
            d = 1n;
        } else {
            let d5 = -t.exp;
            while (d5 > 0 && n % 5n === 0n) {
                n /= 5n;
                d5 -= 1;
            }
            let d2 = -t.exp;
            const low = n & -n;
            const shift2 = Math.min(low.toString(2).length - 1, d2);
            if (shift2) {
                n >>= BigInt(shift2);
                d2 -= shift2;
            }
            d = (5n ** BigInt(d5)) << BigInt(d2);
        }
        if (t.sign) n = -n;
        return __pyMarkTuple([num(n), num(d)]);
    }
    __copy__() { return this; }
    __deepcopy__() { return this; }
}
// dec_format with an empty spec renders what Decimal.__str__ renders (it does not call str(): a subclass overriding
// __str__ differs): the brand names that method (runtime.js __pyFormatField)
Decimal.prototype.__format__[Symbol.for("pyths.formatEmptyStr")] = Decimal.prototype.__str__;
for (const [k, v] of [["__name__", "Decimal"], ["__qualname__", "Decimal"]]) {
    Object.defineProperty(Decimal, k, { value: v, writable: true, configurable: true });
}
__pySetTpName(Decimal, "decimal.Decimal"); // port: _decimal.c:dec_spec (.name = "decimal.Decimal")
_ownModule(Decimal);
_NAN = _dec(0, 0n, "n");
_INF = [_dec(0, 0n, "F"), _dec(1, 0n, "F")];
/** port: _decimal.c:PyDecType_FromObjectExact -- the triple of a constructor argument (conditions raised in `ctx`). */
function _fromValue(value, ctx) {
    if (typeof value === "string") return __pyExcHost(_tri)(_parse(_decimalAscii(value), ctx) ?? _NAN);
    if (value === undefined) return { sign: 0, int: 0n, exp: 0 };
    if (__pyExcHost(_isDec)(value)) return __pyExcHost(_tri)(value);
    const u = __pyUnbox(value);
    const o = _kind(value);
    if (typeof u === "string") return __pyExcHost(_tri)(_parse(_decimalAscii(u), ctx) ?? _NAN);
    if (o.k === "int") return _fromIntTriple(o.v);
    if (Array.isArray(u)) return __pyExcHost(_tri)(_fromSequence(u, ctx) ?? _NAN);
    if (o.k === "float") {
        __pyFnCall(__pyExcHost(ctx.raise), ctx, "FloatOperation");
        return _fromFloatTriple(o.v);
    }
    throw new TypeError_(`conversion from ${__pyTypeName(value)} to Decimal is not supported`);
}
// a quiet NaN's hash is its identity (object.__hash__): one token per NaN object, made on its first hash
const _NAN_TOKENS = new WeakMap();
function _nanToken(d) {
    let t = _NAN_TOKENS.get(d);
    if (t === undefined) _NAN_TOKENS.set(d, (t = Object.freeze(function nan() {})));
    return t;
}
/** A parse result (a triple) or a Decimal, as a Decimal. */
function _box(r) {
    return __pyExcHost(_isDec)(r) ? r : _decE(r.sign, r.int, r.exp);
}

/** port: _decimal.c:PyDecType_FromSequenceExact / dectuple_as_str -- (sign, digits, exponent | 'F' | 'n' | 'N'). */
function _fromSequence(v, ctx) {
    if (v.length !== 3) throw new ValueError("argument must be a sequence of length 3");
    const isInt = (x) => { const k = _kind(x).k; return k === "int"; };
    const intOf = (x) => _kind(x).v;
    if (!isInt(v[0])) throw new ValueError("sign must be an integer with the value 0 or 1");
    const sign = intOf(v[0]);
    if (sign !== 0n && sign !== 1n) throw new ValueError("sign must be an integer with the value 0 or 1");
    const e = __pyUnbox(v[2]);
    let special = null, exp = 0n;
    if (typeof e === "string") {
        if (e === "F") special = "F";
        else if (e === "n") special = "n";
        else if (e === "N") special = "N";
        else throw new ValueError("string argument in the third position must be 'F', 'n' or 'N'");
    } else {
        if (!isInt(v[2])) throw new ValueError("exponent must be an integer");
        exp = intOf(v[2]);
        if (exp > 9223372036854775807n || exp < -9223372036854775808n) {
            throw new OverflowError("Python int too large to convert to C ssize_t");
        }
    }
    const digits = __pyUnbox(v[1]);
    if (!Array.isArray(digits)) throw new ValueError("coefficient must be a tuple of digits");
    let s = "";
    for (const x of digits) {
        if (!isInt(x)) throw new ValueError("coefficient must be a tuple of digits");
        const l = intOf(x);
        if (l < 0n || l > 9n) throw new ValueError("coefficient must be a tuple of digits");
        if (special !== "F") s += String(l);
    }
    const sg = sign ? "-" : "+";
    if (special === "F") return _parse(sg + "Inf", ctx);
    if (special !== null) return _parse(sg + (special === "N" ? "sNaN" : "NaN") + s, ctx);
    return _parse(sg + (s === "" ? "0" : s) + "E" + __pyFnCall(__pyExcHost(exp.toString), exp), ctx);
}

// ---- the attributes of CPython's decimal.Decimal that are NOT ported: each refuses loudly, by key
// (`dir(decimal.Decimal)` of CPython 3.14.7 minus the ported ones above and object's own slots)
const _UNPORTED = ["as_tuple", "compare_signal", "compare_total", "compare_total_mag", "exp", "fma", "is_normal",
    "is_subnormal", "ln", "log10", "logb", "logical_and", "logical_invert", "logical_or", "logical_xor", "max",
    "max_mag", "min", "min_mag", "next_minus", "next_plus", "next_toward", "normalize", "number_class",
    "remainder_near", "rotate", "same_quantum", "scaleb", "shift", "sqrt", "to_integral", "to_integral_exact",
    "to_integral_value"];
// Each is refused at its LOOKUP (`runtime.js:__pyRefusedAttr`): `x.sqrt(f())` refuses before `f` runs, as CPython
// looks the method up before it evaluates the arguments.
for (const name of _UNPORTED) __pyRefusedAttr(Decimal.prototype, name, () => _refuse(`Decimal.${name}`));
// `**` (port: _decimal.c:nm_mpd_qpow, reached through abstract.c:ternary_op): the attributes `__pow__` / `__rpow__` are
// refused at lookup like the methods above; the operator reads the TYPE SLOT below, which refuses the operands CPython
// would compute with (a Decimal, an int) and answers NotImplemented for any other (`convert_op`), so CPython's
// TypeError (or the other operand's reflected method) still decides `Decimal(2) ** 2.5`.
const _UNPORTED_SLOTS = ["__pow__", "__rpow__"];
const _POW_SLOT = {
    __pow__(o) {
        if (_convertOther(o) === null) return __pyNotImplemented;
        throw _refuse("Decimal.__pow__ (**, pow())");
    },
    __rpow__(o) {
        if (_convertOther(o) === null) return __pyNotImplemented;
        throw _refuse("Decimal.__rpow__ (**, pow())");
    },
};
for (const name of _UNPORTED_SLOTS) {
    __pyRefusedAttr(Decimal.prototype, name, () => _refuse(`Decimal.${name} (**, pow())`), _POW_SLOT[name]);
}

// The decTest / differential harness entry (tests/differential/decimal/): the module's own operations under an
// arbitrary context. Not a Python attribute (a symbol key).
Decimal[Symbol.for("pyths.decimal.testkit")] = Object.freeze({
    context(prec, rounding, Emax, Emin, capitals, clamp, traps) {
        return new _Ctx(prec, rounding, Emax, Emin, capitals, clamp, new Set(traps));
    },
    fromString(s, ctx) { return _box(_parse(_decimalAscii(s), ctx) ?? _NAN); },
    // port: _pydecimal.py:Context.create_decimal (the to-number operation of `tosci` / `toeng` / `apply`)
    createDecimal(s, ctx) {
        const cps = __ucdCodePoints(s);
        if (cps.length && (__ucdIsspace(cps[0]) || __ucdIsspace(cps[cps.length - 1]))) return __pyFnCall(__pyExcHost(ctx.raise), ctx, "ConversionSyntax");
        if (__pyFnCall(__pyExcHost(s.includes), s, "_")) return __pyFnCall(__pyExcHost(ctx.raise), ctx, "ConversionSyntax");
        const t = _parse(s, ctx, false);
        if (t === null) return _NAN;
        if (_isNan(t) && t.int !== 0n && __pyFnCall(__pyExcHost(t.int.toString), t.int).length > ctx.prec - ctx.clamp) return __pyFnCall(__pyExcHost(ctx.raise), ctx, "ConversionSyntax");
        return _fix(_box(t), ctx);
    },
    fromInt(b) { return _box(_fromIntTriple(BigInt(b))); },
    fromFloat(f) { return _box(_fromFloatTriple(f)); },
    ops: {
        add: (c, a, b) => _add(a, b, c), subtract: (c, a, b) => _sub(a, b, c),
        multiply: (c, a, b) => _mul(a, b, c), divide: (c, a, b) => _truediv(a, b, c),
        divideint: (c, a, b) => _floordiv(a, b, c), remainder: (c, a, b) => _mod(a, b, c),
        quantize: (c, a, b) => _quantize(a, b, null, c), compare: (c, a, b) => _compare(a, b, c),
        abs: (c, a) => _abs(a, c), minus: (c, a) => _unary(a, true, c), plus: (c, a) => _unary(a, false, c),
        apply: (c, a) => _fix(a, c), copyabs: (c, a) => __pyFnCall(__pyExcHost(a.copy_abs), a), copynegate: (c, a) => __pyFnCall(__pyExcHost(a.copy_negate), a),
        copysign: (c, a, b) => __pyFnCall(__pyExcHost(a.copy_sign), a, b),
        divmod: (c, a, b) => _divmod(a, b, c),
    },
    toSci: (c, a) => _toString(__pyExcHost(_tri)(a), false, c.capitals),
    toEng: (c, a) => _toString(__pyExcHost(_tri)(a), true, c.capitals),
    hash: (a) => _hash(a, () => { throw new Error("NaN hash is an identity"); }),
    format: (a, spec) => _format(a, spec),
    finish: _finish,
});

// #490/#513 (R1.8): stamp every export -- and its exported classes' methods -- with its binding gate: a CPython
// signature (keywords bind through the ONE binder), a keyword-consumer flag, or nothing (keywords are LOUD, #513).
// The module's OWN namespace is walked, so a new export is stamped too.
import * as __pyStdlibSelf from "./decimal.js";
import { __pyStdlibStamp, __PY_SUBKIND, __pyNewMade, __pyFnApply } from "../runtime.js";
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
        from_float: (impl, K) => ({ from_float(x) { return arguments.length === 1 ? __pyFnCall(impl, K, x) : __pyFnApply(impl, K, arguments); } }).from_float,
        from_number: (impl, K) => ({ from_number(x) { return arguments.length === 1 ? __pyFnCall(impl, K, x) : __pyFnApply(impl, K, arguments); } }).from_number,
    };
    for (const name of ["from_float", "from_number"]) {
        const impl = Decimal[name], make = bound[name];
        Object.defineProperty(Decimal, name, {
            // (the method is made here, so its stamp is a new value's: `__pyNewMade`, as `__pyBoundStamp` writes the
            // rest without the forget an object code has seen needs)
            get() { const m = __pyNewMade(make(impl, this)); m.__pyboundfunc__ = impl; m.__pyboundself__ = this; return m; },
            set(v) { Object.defineProperty(this, name, { value: v, writable: true, configurable: true, enumerable: false }); },
            configurable: true, enumerable: false,
        });
    }
}
__pyStdlibStamp("decimal", __pyStdlibSelf, {
    "Decimal": _CTOR_SIG, "Decimal.quantize": _QUANTIZE_SIG, "Decimal.compare": _OTHER_CTX_SIG,
    "Decimal.copy_sign": _OTHER_CTX_SIG, "Decimal.to_eng_string": _CTX_SIG,
}, []);

//# sourceMappingURL=decimal.js.map
