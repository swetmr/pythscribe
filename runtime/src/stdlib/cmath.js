// PythScribe standard library: cmath module.
//
// A port of CPython 3.14's Modules/cmathmodule.c, function for function: every non-finite argument is answered by
// the function's 7 x 7 special-value table (C99 Annex G), every finite one by the module's overflow-safe formula,
// and each function reports C's `errno` as CPython does (EDOM: ValueError("math domain error"), ERANGE:
// OverflowError("math range error")). Every function accepts a complex or a real argument (PyComplex_AsCComplex)
// and returns a complex, except phase() / polar() (floats) and the predicates.
//
// A NaN is never made by a JS expression here: the tables' NaN is Py_NAN (`__cPyNaN`), a negated part flips the
// sign bit of a NaN too (`__xNeg`), and the three places an argument's NaN can reach a result (atan2 in phase() /
// polar(), the quotient of log(z, base), log10's division) use the complex kernels' NaN operations (operators.js).

import {
    PyComplex, __pyComplexFromNumber, __pyF, __xNeg, __xDiv, __cPyNaN, __cSign0, __mAtan2, __cAbs, __cAbsOver,
    __cQuotOrNull, __cHypot,
} from "../operators.js";

// the creation stamp shared by every runtime copy (runtime.js `__pyMade`)
export const __PY_STAMP_cmath = ((k, make) => { const g = globalThis, v = g[k]; if (v !== undefined && v !== null) return v; const s = make(); try { g[k] = s; } catch { /* a global that takes no new property (non-extensible, sealed, frozen, the key read-only): this module keeps its own */ } return s; })(Symbol.for("pyths.made.stamp"), () => { // <pyths-made-stamp>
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
export const pi = Math.PI;
export const e = Math.E;
export const tau = Math.PI * 2;
export const inf = Infinity;
export const nan = __cPyNaN; // fabs(Py_NAN)
export const infj = new PyComplex(0, Infinity);
export const nanj = new PyComplex(0, __cPyNaN);

function __c(z) {
    if (z instanceof PyComplex) return z;
    // Cross-copy interop: `pyths run` inlines its own PyComplex for the
    // program; its values carry the cross-copy complex BRAND (J2a r5: the brand,
    // never the (real, imag) shape -- a user object with numeric `real` / `imag`
    // goes through the protocol: `cmath.phase(P())` is "must be real number, not P").
    if (z !== null && typeof z === "object" && z.__pycomplex__ === true) {
        return new PyComplex(z.real, z.imag);
    }
    if (typeof z === "number") return new PyComplex(z, 0);
    // J2a r4: THE complex-argument conversion (operators.js __pyComplexFromNumber, CPython's
    // PyComplex_AsCComplex for the "D" format: `__complex__`, then PyFloat_AsDouble -- `__float__` /
    // `__index__`, a BigInt past the double range is OverflowError, a str is "must be real number")
    return __pyComplexFromNumber(z);
}

// ── C's errno, as the functions below set it (cmathmodule.c: "errno = 0 if no floating-point exception is
// associated with the result; EDOM if C99 Annex G recommends divide-by-zero or invalid; ERANGE for overflow") ──
const EDOM = 1, ERANGE = 2;
let __errno = 0;
/** port: the Py_complex_protected return converter / cmathmodule.c:math_error. */
function __ret(r) {
    if (__errno === EDOM) throw new ValueError("math domain error");
    if (__errno === ERANGE) throw new OverflowError("math range error");
    return r;
}

const INF = Infinity, N = __cPyNaN, P = Math.PI, P14 = 0.25 * Math.PI, P12 = 0.5 * Math.PI, P34 = 0.75 * Math.PI;
const U = undefined; // (cmathmodule.c's "unlikely value": a cell no special argument reaches)
const DBL_MAX = Number.MAX_VALUE, DBL_MIN = 2.2250738585072014e-308, DBL_MANT_DIG = 53;
const CM_LARGE_DOUBLE = DBL_MAX / 4, CM_SQRT_LARGE_DOUBLE = Math.sqrt(CM_LARGE_DOUBLE);
const CM_LOG_LARGE_DOUBLE = 708.3964185322641; // log(CM_LARGE_DOUBLE)
const CM_SQRT_DBL_MIN = Math.sqrt(DBL_MIN);
const CM_SCALE_UP = 2 * Math.floor(DBL_MANT_DIG / 2) + 1, CM_SCALE_DOWN = -(CM_SCALE_UP + 1) / 2;
const __fin = (x) => x - x === 0;
const __inf = (x) => x === Infinity || x === -Infinity;
const __ldexp = (x, n) => x * 2 ** n; // (every use here is exact: a subnormal scaled up, a normal root scaled down)

/** port: cmathmodule.c:special_type (ST_NINF 0, ST_NEG 1, ST_NZERO 2, ST_PZERO 3, ST_POS 4, ST_PINF 5, ST_NAN 6). */
function __st(d) {
    if (__fin(d)) {
        if (d !== 0) return d > 0 ? 4 : 1;
        return 1 / d > 0 ? 3 : 2;
    }
    if (d !== d) return 6;
    return d > 0 ? 5 : 0;
}
/** port: SPECIAL_VALUE's table read (the caller has tested `!isfinite(z.real) || !isfinite(z.imag)`). */
function __special(table, x, y) {
    const cell = table[__st(x)][__st(y)];
    return new PyComplex(cell[0], cell[1]);
}

const ACOS = [
    [[P34, INF], [P, INF], [P, INF], [P, -INF], [P, -INF], [P34, -INF], [N, INF]],
    [[P12, INF], U, U, U, U, [P12, -INF], [N, N]],
    [[P12, INF], U, [P12, 0], [P12, -0], U, [P12, -INF], [P12, N]],
    [[P12, INF], U, [P12, 0], [P12, -0], U, [P12, -INF], [P12, N]],
    [[P12, INF], U, U, U, U, [P12, -INF], [N, N]],
    [[P14, INF], [0, INF], [0, INF], [0, -INF], [0, -INF], [P14, -INF], [N, INF]],
    [[N, INF], [N, N], [N, N], [N, N], [N, N], [N, -INF], [N, N]],
];
// port: cmathmodule.c:cmath_acos_impl
function __acos(x, y) {
    if (!__fin(x) || !__fin(y)) { __errno = 0; return __special(ACOS, x, y); }
    let re, im;
    if (Math.abs(x) > CM_LARGE_DOUBLE || Math.abs(y) > CM_LARGE_DOUBLE) {
        // avoid unnecessary overflow for large arguments
        re = Math.atan2(Math.abs(y), x);
        im = -__cSign0(Math.log(__cHypot(x / 2, y / 2)) + Math.LN2 * 2, y);
    } else {
        const s1 = __sqrt(1 - x, -y), s2 = __sqrt(1 + x, y);
        re = 2 * Math.atan2(s1.real, s2.real);
        im = Math.asinh(s2.real * s1.imag - s2.imag * s1.real);
    }
    __errno = 0;
    return new PyComplex(re, im);
}

const ACOSH = [
    [[INF, -P34], [INF, -P], [INF, -P], [INF, P], [INF, P], [INF, P34], [INF, N]],
    [[INF, -P12], U, U, U, U, [INF, P12], [N, N]],
    [[INF, -P12], U, [0, -P12], [0, P12], U, [INF, P12], [N, P12]],
    [[INF, -P12], U, [0, -P12], [0, P12], U, [INF, P12], [N, P12]],
    [[INF, -P12], U, U, U, U, [INF, P12], [N, N]],
    [[INF, -P14], [INF, -0], [INF, -0], [INF, 0], [INF, 0], [INF, P14], [INF, N]],
    [[INF, N], [N, N], [N, N], [N, N], [N, N], [INF, N], [N, N]],
];
// port: cmathmodule.c:cmath_acosh_impl
function __acosh(x, y) {
    if (!__fin(x) || !__fin(y)) { __errno = 0; return __special(ACOSH, x, y); }
    let re, im;
    if (Math.abs(x) > CM_LARGE_DOUBLE || Math.abs(y) > CM_LARGE_DOUBLE) {
        re = Math.log(__cHypot(x / 2, y / 2)) + Math.LN2 * 2;
        im = Math.atan2(y, x);
    } else {
        const s1 = __sqrt(x - 1, y), s2 = __sqrt(x + 1, y);
        re = Math.asinh(s1.real * s2.real + s1.imag * s2.imag);
        im = 2 * Math.atan2(s1.imag, s2.real);
    }
    __errno = 0;
    return new PyComplex(re, im);
}

const ASINH = [
    [[-INF, -P14], [-INF, -0], [-INF, -0], [-INF, 0], [-INF, 0], [-INF, P14], [-INF, N]],
    [[-INF, -P12], U, U, U, U, [-INF, P12], [N, N]],
    [[-INF, -P12], U, [-0, -0], [-0, 0], U, [-INF, P12], [N, N]],
    [[INF, -P12], U, [0, -0], [0, 0], U, [INF, P12], [N, N]],
    [[INF, -P12], U, U, U, U, [INF, P12], [N, N]],
    [[INF, -P14], [INF, -0], [INF, -0], [INF, 0], [INF, 0], [INF, P14], [INF, N]],
    [[INF, N], [N, N], [N, -0], [N, 0], [N, N], [INF, N], [N, N]],
];
// port: cmathmodule.c:cmath_asinh_impl
function __asinh(x, y) {
    if (!__fin(x) || !__fin(y)) { __errno = 0; return __special(ASINH, x, y); }
    let re, im;
    if (Math.abs(x) > CM_LARGE_DOUBLE || Math.abs(y) > CM_LARGE_DOUBLE) {
        if (y >= 0) re = __cSign0(Math.log(__cHypot(x / 2, y / 2)) + Math.LN2 * 2, x);
        else re = -__cSign0(Math.log(__cHypot(x / 2, y / 2)) + Math.LN2 * 2, -x);
        im = Math.atan2(y, Math.abs(x));
    } else {
        const s1 = __sqrt(1 + y, -x), s2 = __sqrt(1 - y, x);
        re = Math.asinh(s1.real * s2.imag - s2.real * s1.imag);
        im = Math.atan2(y, s1.real * s2.real - s1.imag * s2.imag);
    }
    __errno = 0;
    return new PyComplex(re, im);
}

const ATANH = [
    [[-0, -P12], [-0, -P12], [-0, -P12], [-0, P12], [-0, P12], [-0, P12], [-0, N]],
    [[-0, -P12], U, U, U, U, [-0, P12], [N, N]],
    [[-0, -P12], U, [-0, -0], [-0, 0], U, [-0, P12], [-0, N]],
    [[0, -P12], U, [0, -0], [0, 0], U, [0, P12], [0, N]],
    [[0, -P12], U, U, U, U, [0, P12], [N, N]],
    [[0, -P12], [0, -P12], [0, -P12], [0, P12], [0, P12], [0, P12], [0, N]],
    [[0, -P12], [N, N], [N, N], [N, N], [N, N], [0, P12], [N, N]],
];
// port: cmathmodule.c:cmath_atanh_impl
function __atanh(x, y) {
    if (!__fin(x) || !__fin(y)) { __errno = 0; return __special(ATANH, x, y); }
    // Reduce to the case where z.real >= 0, using atanh(z) = -atanh(-z).
    if (x < 0) {
        const r = __atanh(-x, -y);
        return new PyComplex(-r.real, -r.imag);
    }
    const ay = Math.abs(y);
    let re, im;
    if (x > CM_SQRT_LARGE_DOUBLE || ay > CM_SQRT_LARGE_DOUBLE) {
        // if abs(z) is large then atanh(z) ~ 1/z +/- i*pi/2 (+/- depending on the sign of z.imag)
        const h = __cHypot(x / 2, y / 2); // safe from overflow
        re = x / 4 / h / h;
        im = __cSign0(Math.PI / 2, y);
        __errno = 0;
    } else if (x === 1 && ay < CM_SQRT_DBL_MIN) {
        // C99 standard says: atanh(1+/-0.) should be inf +/- 0i
        if (ay === 0) {
            re = INF;
            im = y;
            __errno = EDOM;
        } else {
            re = -Math.log(Math.sqrt(ay) / Math.sqrt(__cHypot(ay, 2)));
            im = __cSign0(Math.atan2(2, -ay) / 2, y);
            __errno = 0;
        }
    } else {
        re = Math.log1p(4 * x / ((1 - x) * (1 - x) + ay * ay)) / 4;
        im = -Math.atan2(-2 * y, (1 - x) * (1 + x) - ay * ay) / 2;
        __errno = 0;
    }
    return new PyComplex(re, im);
}

const COSH = [
    [[INF, N], U, [INF, 0], [INF, -0], U, [INF, N], [INF, N]],
    [[N, N], U, U, U, U, [N, N], [N, N]],
    [[N, 0], U, [1, 0], [1, -0], U, [N, 0], [N, 0]],
    [[N, 0], U, [1, -0], [1, 0], U, [N, 0], [N, 0]],
    [[N, N], U, U, U, U, [N, N], [N, N]],
    [[INF, N], U, [INF, -0], [INF, 0], U, [INF, N], [INF, N]],
    [[N, N], [N, N], [N, 0], [N, 0], [N, N], [N, N], [N, N]],
];
// port: cmathmodule.c:cmath_cosh_impl
function __cosh(x, y) {
    // special treatment for cosh(+/-inf + iy) if y is not a NaN
    if (!__fin(x) || !__fin(y)) {
        let r;
        if (__inf(x) && __fin(y) && y !== 0) {
            if (x > 0) r = new PyComplex(__cSign0(INF, Math.cos(y)), __cSign0(INF, Math.sin(y)));
            else r = new PyComplex(__cSign0(INF, Math.cos(y)), -__cSign0(INF, Math.sin(y)));
        } else {
            r = __special(COSH, x, y);
        }
        // need to set errno = EDOM if y is +/- infinity and x is not a NaN
        __errno = __inf(y) && x === x ? EDOM : 0;
        return r;
    }
    let re, im;
    if (Math.abs(x) > CM_LOG_LARGE_DOUBLE) {
        // deal correctly with cases where cosh(z.real) overflows but cosh(z) does not
        const xm1 = x - __cSign0(1, x);
        re = Math.cos(y) * Math.cosh(xm1) * Math.E;
        im = Math.sin(y) * Math.sinh(xm1) * Math.E;
    } else {
        re = Math.cos(y) * Math.cosh(x);
        im = Math.sin(y) * Math.sinh(x);
    }
    // detect overflow, and set errno accordingly
    __errno = __inf(re) || __inf(im) ? ERANGE : 0;
    return new PyComplex(re, im);
}

const EXP = [
    [[0, 0], U, [0, -0], [0, 0], U, [0, 0], [0, 0]],
    [[N, N], U, U, U, U, [N, N], [N, N]],
    [[N, N], U, [1, -0], [1, 0], U, [N, N], [N, N]],
    [[N, N], U, [1, -0], [1, 0], U, [N, N], [N, N]],
    [[N, N], U, U, U, U, [N, N], [N, N]],
    [[INF, N], U, [INF, -0], [INF, 0], U, [INF, N], [INF, N]],
    [[N, N], [N, N], [N, -0], [N, 0], [N, N], [N, N], [N, N]],
];
// port: cmathmodule.c:cmath_exp_impl
function __exp(x, y) {
    if (!__fin(x) || !__fin(y)) {
        let r;
        if (__inf(x) && __fin(y) && y !== 0) {
            if (x > 0) r = new PyComplex(__cSign0(INF, Math.cos(y)), __cSign0(INF, Math.sin(y)));
            else r = new PyComplex(__cSign0(0, Math.cos(y)), __cSign0(0, Math.sin(y)));
        } else {
            r = __special(EXP, x, y);
        }
        // need to set errno = EDOM if y is +/- infinity and x is not a NaN and not -infinity
        __errno = __inf(y) && (__fin(x) || (__inf(x) && x > 0)) ? EDOM : 0;
        return r;
    }
    let l, re, im;
    if (x > CM_LOG_LARGE_DOUBLE) {
        l = Math.exp(x - 1);
        re = l * Math.cos(y) * Math.E;
        im = l * Math.sin(y) * Math.E;
    } else {
        l = Math.exp(x);
        re = l * Math.cos(y);
        im = l * Math.sin(y);
    }
    // detect overflow, and set errno accordingly
    __errno = __inf(re) || __inf(im) ? ERANGE : 0;
    return new PyComplex(re, im);
}

const LOG = [
    [[INF, -P34], [INF, -P], [INF, -P], [INF, P], [INF, P], [INF, P34], [INF, N]],
    [[INF, -P12], U, U, U, U, [INF, P12], [N, N]],
    [[INF, -P12], U, [-INF, -P], [-INF, P], U, [INF, P12], [N, N]],
    [[INF, -P12], U, [-INF, -0], [-INF, 0], U, [INF, P12], [N, N]],
    [[INF, -P12], U, U, U, U, [INF, P12], [N, N]],
    [[INF, -P14], [INF, -0], [INF, -0], [INF, 0], [INF, 0], [INF, P14], [INF, N]],
    [[INF, N], [N, N], [N, N], [N, N], [N, N], [INF, N], [N, N]],
];
// port: cmathmodule.c:c_log
function __clog(x, y) {
    if (!__fin(x) || !__fin(y)) { __errno = 0; return __special(LOG, x, y); }
    const ax = Math.abs(x), ay = Math.abs(y);
    let re;
    if (ax > CM_LARGE_DOUBLE || ay > CM_LARGE_DOUBLE) {
        re = Math.log(__cHypot(ax / 2, ay / 2)) + Math.LN2;
    } else if (ax < DBL_MIN && ay < DBL_MIN) {
        if (ax > 0 || ay > 0) {
            // catch cases where hypot(ax, ay) is subnormal
            re = Math.log(__cHypot(__ldexp(ax, DBL_MANT_DIG), __ldexp(ay, DBL_MANT_DIG))) - DBL_MANT_DIG * Math.LN2;
        } else {
            // log(+/-0. +/- 0i)
            __errno = EDOM;
            return new PyComplex(-INF, Math.atan2(y, x));
        }
    } else {
        const h = __cHypot(ax, ay);
        if (0.71 <= h && h <= 1.73) {
            const am = ax > ay ? ax : ay; // max(ax, ay)
            const an = ax > ay ? ay : ax; // min(ax, ay)
            re = Math.log1p((am - 1) * (am + 1) + an * an) / 2;
        } else {
            re = Math.log(h);
        }
    }
    __errno = 0;
    return new PyComplex(re, Math.atan2(y, x));
}

const SINH = [
    [[INF, N], U, [-INF, -0], [-INF, 0], U, [INF, N], [INF, N]],
    [[N, N], U, U, U, U, [N, N], [N, N]],
    [[0, N], U, [-0, -0], [-0, 0], U, [0, N], [0, N]],
    [[0, N], U, [0, -0], [0, 0], U, [0, N], [0, N]],
    [[N, N], U, U, U, U, [N, N], [N, N]],
    [[INF, N], U, [INF, -0], [INF, 0], U, [INF, N], [INF, N]],
    [[N, N], [N, N], [N, -0], [N, 0], [N, N], [N, N], [N, N]],
];
// port: cmathmodule.c:cmath_sinh_impl
function __sinh(x, y) {
    // special treatment for sinh(+/-inf + iy) if y is finite and nonzero
    if (!__fin(x) || !__fin(y)) {
        let r;
        if (__inf(x) && __fin(y) && y !== 0) {
            if (x > 0) r = new PyComplex(__cSign0(INF, Math.cos(y)), __cSign0(INF, Math.sin(y)));
            else r = new PyComplex(-__cSign0(INF, Math.cos(y)), __cSign0(INF, Math.sin(y)));
        } else {
            r = __special(SINH, x, y);
        }
        // need to set errno = EDOM if y is +/- infinity and x is not a NaN
        __errno = __inf(y) && x === x ? EDOM : 0;
        return r;
    }
    let re, im;
    if (Math.abs(x) > CM_LOG_LARGE_DOUBLE) {
        const xm1 = x - __cSign0(1, x);
        re = Math.cos(y) * Math.sinh(xm1) * Math.E;
        im = Math.sin(y) * Math.cosh(xm1) * Math.E;
    } else {
        re = Math.cos(y) * Math.sinh(x);
        im = Math.sin(y) * Math.cosh(x);
    }
    // detect overflow, and set errno accordingly
    __errno = __inf(re) || __inf(im) ? ERANGE : 0;
    return new PyComplex(re, im);
}

const SQRT = [
    [[INF, -INF], [0, -INF], [0, -INF], [0, INF], [0, INF], [INF, INF], [N, INF]],
    [[INF, -INF], U, U, U, U, [INF, INF], [N, N]],
    [[INF, -INF], U, [0, -0], [0, 0], U, [INF, INF], [N, N]],
    [[INF, -INF], U, [0, -0], [0, 0], U, [INF, INF], [N, N]],
    [[INF, -INF], U, U, U, U, [INF, INF], [N, N]],
    [[INF, -INF], [INF, -0], [INF, -0], [INF, 0], [INF, 0], [INF, INF], [INF, N]],
    [[INF, -INF], [N, N], [N, N], [N, N], [N, N], [INF, INF], [N, N]],
];
// port: cmathmodule.c:cmath_sqrt_impl (errno is left as it was on the zero arm, as in C)
function __sqrt(x, y) {
    if (!__fin(x) || !__fin(y)) { __errno = 0; return __special(SQRT, x, y); }
    if (x === 0 && y === 0) return new PyComplex(0, y);
    let ax = Math.abs(x), s;
    const ay = Math.abs(y);
    if (ax < DBL_MIN && ay < DBL_MIN) {
        // here we catch cases where hypot(ax, ay) is subnormal
        ax = __ldexp(ax, CM_SCALE_UP);
        s = __ldexp(Math.sqrt(ax + __cHypot(ax, __ldexp(ay, CM_SCALE_UP))), CM_SCALE_DOWN);
    } else {
        ax /= 8;
        s = 2 * Math.sqrt(ax + __cHypot(ax, ay / 8));
    }
    const d = ay / (2 * s);
    __errno = 0;
    return x >= 0 ? new PyComplex(s, __cSign0(d, y)) : new PyComplex(d, __cSign0(s, y));
}

const TANH = [
    [[-1, 0], U, [-1, -0], [-1, 0], U, [-1, 0], [-1, 0]],
    [[N, N], U, U, U, U, [N, N], [N, N]],
    [[-0, N], U, [-0, -0], [-0, 0], U, [-0, N], [-0, N]],
    [[0, N], U, [0, -0], [0, 0], U, [0, N], [0, N]],
    [[N, N], U, U, U, U, [N, N], [N, N]],
    [[1, 0], U, [1, -0], [1, 0], U, [1, 0], [1, 0]],
    [[N, N], [N, N], [N, -0], [N, 0], [N, N], [N, N], [N, N]],
];
// port: cmathmodule.c:cmath_tanh_impl
function __tanh(x, y) {
    // special treatment for tanh(+/-inf + iy) if y is finite and nonzero
    if (!__fin(x) || !__fin(y)) {
        let r;
        if (__inf(x) && __fin(y) && y !== 0) {
            r = new PyComplex(x > 0 ? 1 : -1, __cSign0(0, 2 * Math.sin(y) * Math.cos(y)));
        } else {
            r = __special(TANH, x, y);
        }
        // need to set errno = EDOM if z.imag is +/-infinity and z.real is finite
        __errno = __inf(y) && __fin(x) ? EDOM : 0;
        return r;
    }
    let re, im;
    // danger of overflow in 2.*z.imag !
    if (Math.abs(x) > CM_LOG_LARGE_DOUBLE) {
        re = __cSign0(1, x);
        im = 4 * Math.sin(y) * Math.cos(y) * Math.exp(-2 * Math.abs(x));
    } else {
        const tx = Math.tanh(x), ty = Math.tan(y), cx = 1 / Math.cosh(x), txty = tx * ty, denom = 1 + txty * txty;
        re = tx * (1 + ty * ty) / denom;
        im = ((ty / denom) * cx) * cx;
    }
    __errno = 0;
    return new PyComplex(re, im);
}

/** The exported form of a `Py_complex -> Py_complex_protected` function (errno = 0, the function, math_error). */
function __call(impl, z) {
    z = __c(z);
    __errno = 0;
    return __ret(impl(Number(z.real), Number(z.imag)));
}
/** cmath_asin / atan / sin / tan: f(z) = -i g(iz): `s = g(-z.imag, z.real); r.real = s.imag; r.imag = -s.real`. */
function __rotated(impl, z) {
    z = __c(z);
    __errno = 0;
    const s = impl(-Number(z.imag), Number(z.real));
    return __ret(new PyComplex(s.imag, __xNeg(s.real)));
}
// port: cmathmodule.c:cmath_cos_impl (cos(z) = cosh(iz))
function __cos(x, y) { return __cosh(-y, x); }
// port: cmathmodule.c:cmath_log10_impl
function __log10(x, y) {
    const r = __clog(x, y);
    return new PyComplex(__xDiv(r.real, Math.LN10), __xDiv(r.imag, Math.LN10));
}

const __finC = (z) => z.real - z.real + (z.imag - z.imag) === 0;
// port: cmathmodule.c:cmath_<f>: the argument converted once, errno cleared, cmath_<f>_impl, math_error
export function acos(z) { return __call(__acos, z); }
export function acosh(z) { return __call(__acosh, z); }
export function asinh(z) { return __call(__asinh, z); }
export function atanh(z) { return __call(__atanh, z); }
export function cosh(z) { return __call(__cosh, z); }
export function exp(z) { return __call(__exp, z); }
export function sinh(z) { return __call(__sinh, z); }
export function sqrt(z) { return __call(__sqrt, z); }
export function tanh(z) { return __call(__tanh, z); }
export function cos(z) { return __call(__cos, z); }
export function log10(z) { return __call(__log10, z); }
export function asin(z) { return __rotated(__asinh, z); }
export function atan(z) { return __rotated(__atanh, z); }
export function sin(z) { return __rotated(__sinh, z); }
export function tan(z) { return __rotated(__tanh, z); }

// port: cmathmodule.c:cmath_log_impl (errno is the LAST c_log's, then the quotient's: `log(0, 2)` is not an error)
export function log(z, base) {
    // the argument clinic converts each argument once, in order, before cmath_log_impl runs
    z = __c(z);
    return __logPort(z, base === undefined ? undefined : __c(base));
}
// port: cmathmodule.c:cmath_log_impl, for the two converted arguments
function __logPort(z, b) {
    __errno = 0;
    let r = __clog(Number(z.real), Number(z.imag));
    if (b !== undefined) {
        const y = __clog(Number(b.real), Number(b.imag));
        const q = __cQuotOrNull(r.real, r.imag, y.real, y.imag);
        if (q === null) __errno = EDOM; // (a zero divisor: `log(z, 1)`)
        else r = q;
    }
    return __ret(r);
}

// port: cmathmodule.c:cmath_phase_impl
export function phase(z) {
    z = __c(z);
    if (__finC(z)) return __pyF(Math.atan2(z.imag, z.real));
    return __pyF(__mAtan2(Number(z.imag), Number(z.real))); // (a Python float: `phase(2.0)` is 0.0)
}

// port: cmathmodule.c:cmath_polar_impl (`phi = atan2(z.imag, z.real); r = _Py_c_abs(z)`, which sets ERANGE on
// overflow)
export function polar(z) {
    z = __c(z);
    const re = Number(z.real), im = Number(z.imag), phi = __mAtan2(im, re), r = __cAbs(re, im);
    if (__cAbsOver(r, re, im)) throw new OverflowError("math range error");
    const out = [__pyF(r), __pyF(phi)];
    Object.defineProperty(__PY_STAMP_cmath.own(out), "__pytuple__", { value: true, enumerable: false });
    return out;
}

const RECT = [
    [[INF, N], U, [-INF, 0], [-INF, -0], U, [INF, N], [INF, N]],
    [[N, N], U, U, U, U, [N, N], [N, N]],
    [[0, 0], U, [-0, 0], [-0, -0], U, [0, 0], [0, 0]],
    [[0, 0], U, [0, -0], [0, 0], U, [0, 0], [0, 0]],
    [[N, N], U, U, U, U, [N, N], [N, N]],
    [[INF, N], U, [INF, -0], [INF, 0], U, [INF, N], [INF, N]],
    [[N, N], [N, N], [N, 0], [N, 0], [N, N], [N, N], [N, N]],
];
// port: cmathmodule.c:cmath_rect_impl (both arguments are C doubles: PyFloat_AsDouble)
export function rect(r, phi) {
    r = __pyAsDouble(r);
    phi = __pyAsDouble(phi);
    // check once: finite arguments take the long-standing `r * cos(phi)`, `r * sin(phi)`
    if (__fin(r) && __fin(phi)) return new PyComplex(r * Math.cos(phi), r * Math.sin(phi));
    let z;
    if (!__fin(r) || !__fin(phi)) {
        // if r is +/-infinity and phi is finite but nonzero then the result is (+-INF +-INF i), with the signs of
        // cos(phi) and sin(phi)
        if (__inf(r) && __fin(phi) && phi !== 0) {
            if (r > 0) z = new PyComplex(__cSign0(INF, Math.cos(phi)), __cSign0(INF, Math.sin(phi)));
            else z = new PyComplex(-__cSign0(INF, Math.cos(phi)), -__cSign0(INF, Math.sin(phi)));
        } else {
            z = __special(RECT, r, phi);
        }
        // need to set errno = EDOM if r is a nonzero number and phi is infinite
        __errno = r !== 0 && r === r && __inf(phi) ? EDOM : 0;
    } else if (phi === 0) {
        z = new PyComplex(r, r * phi);
        __errno = 0;
    } else {
        z = new PyComplex(r * Math.cos(phi), r * Math.sin(phi));
        __errno = 0;
    }
    return __ret(z);
}

// port: cmathmodule.c:cmath_isclose_impl
export function isclose(a, b, kw = {}) {
    a = __c(a); b = __c(b);
    const relTol = kw.rel_tol !== undefined ? __pyAsDouble(kw.rel_tol) : 1e-9;
    const absTol = kw.abs_tol !== undefined ? __pyAsDouble(kw.abs_tol) : 0.0;
    if (relTol < 0 || absTol < 0) throw new ValueError("tolerances must be non-negative");
    const ar = Number(a.real), ai = Number(a.imag), br = Number(b.real), bi = Number(b.imag);
    // short circuit exact equality -- needed to catch two infinities of the same sign
    if (ar === br && ai === bi) return true;
    // two infinities of opposite sign, or one infinity and one finite number
    if (__inf(ar) || __inf(ai) || __inf(br) || __inf(bi)) return false;
    // the "weak" test: diff = _Py_c_abs(_Py_c_diff(a, b))
    const diff = __cAbs(ar - br, ai - bi);
    return diff <= relTol * __cAbs(br, bi) || diff <= relTol * __cAbs(ar, ai) || diff <= absTol;
}
// port: cmathmodule.c:cmath_isnan_impl / cmath_isinf_impl / cmath_isfinite_impl
export function isnan(z) {
    z = __c(z);
    if (__finC(z)) return Number.isNaN(z.real) || Number.isNaN(z.imag);
    return Number.isNaN(Number(z.real)) || Number.isNaN(Number(z.imag));
}
export function isinf(z) {
    z = __c(z);
    if (__finC(z)) return !Number.isFinite(z.real) || !Number.isFinite(z.imag);
    return __inf(Number(z.real)) || __inf(Number(z.imag));
}
export function isfinite(z) {
    z = __c(z);
    if (__finC(z)) return Number.isFinite(z.real) && Number.isFinite(z.imag);
    return __fin(Number(z.real)) && __fin(Number(z.imag));
}

// #490/#513 (R1.8): stamp every export — and its exported classes' methods —
// with its binding gate: a CPython signature (keywords bind through the ONE
// binder), a keyword-consumer flag, or nothing (keywords are LOUD, #513).
// The module's OWN namespace is walked, so a new export is stamped too.
import * as __pyStdlibSelf from "./cmath.js";
import { __pyStdlibStamp, __pyAsDouble, ValueError, OverflowError } from "../runtime.js";
__pyStdlibStamp("cmath", __pyStdlibSelf, {}, ["isclose(rel_tol, abs_tol)"]);

//# sourceMappingURL=cmath.js.map
