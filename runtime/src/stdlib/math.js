// PythScribe standard library: math module
// Maps Python math functions to JavaScript Math equivalents
import { __pyExcHost, __pyFnCall } from "../runtime.js"; // THE Python-call authority

export const pi = Math.PI;
export const e = Math.E;
export const tau = Math.PI * 2;
export const inf = Infinity;
export const nan = NaN;

// CPython's math functions accept ints (any magnitude) and return floats;
// PythScribe represents large ints as BigInt, which JS Math.* rejects
// ("Cannot convert a BigInt value to a number" / "Cannot mix BigInt", #461).
// EVERY numeric boundary here routes through THE value-boundary authority
// in ../operators.js — no local coercion copies (#38 deep fix):
//   * __d (= __pyAsDouble, J2a r4) — CPython's PyFloat_AsDouble, for the
//     float-only Math.* sinks (a BigInt beyond double range raises
//     OverflowError exactly like CPython's int→float conversion);
//   * __pyF             — the single float-box rule for float RESULTS
//     (box iff integer-valued: sqrt(16) -> 4.0 keeps its float tag);
//   * pyMul/pySub/pyFloorDiv/pyAbs (+ __toBig/__norm) — exact hybrid-int
//     arithmetic for the int-valued functions (gcd/lcm/factorial/comb/
//     perm/prod), which must promote past 2**53 instead of rounding or
//     throwing on a BigInt operand.
import {
    __pyF, __toBig, __norm, __crmPow, __crm,
    pySub, pyMul, pyFloorDiv, pyAbs,
} from "../operators.js";
import { __pyBindSig, __pyIsKw, ValueError, TypeError as TypeError_, ZeroDivisionError, OverflowError, __pyTypeName, __pyUnbox, __pyAsDouble, __pyTypeSlot, __pySlotCall, pyIter, pyNext, __PY_DICTVIEW, __PY_RANGE } from "../runtime.js";
import { __pyAsIndexInt, pyFormatFloat } from "../operators.js";

// J2a r4: THE math-argument conversion -- every C-double argument of a math function is CPython's
// PyFloat_AsDouble (runtime.js __pyAsDouble: a float / int / bool, a float SUBCLASS's stored value,
// else the type's `__float__` slot, else `__index__`, else "must be real number, not T"; a str is
// never parsed, an object never NaN). The plain Number is the one-check fast path.
const __d = (x) => (typeof x === "number" ? x : __pyAsDouble(x));
// ceil/floor/trunc return INTS in CPython — a BigInt int is already its own
// ceil/floor/trunc (coercing it through Number would round past 2**53).
// J2a r4: math_ceil / math_floor / math_trunc's protocol -- an exact number rounds; any other object
// answers through its type's `__ceil__` / `__floor__` / `__trunc__` slot (the result returned as is);
// without one, ceil / floor convert through PyFloat_AsDouble and trunc is CPython's TypeError.
// math_floor / math_ceil / math_trunc build the int with PyLong_FromDouble (a C long cast): the int
// 0 for any zero, so `+ 0` turns the -0 of Math.floor(-0.0) / Math.ceil(-0.5) / Math.trunc(-0.5)
// into it (a NaN or infinity is unchanged by it).
function __mathRound(x, dunder, op) {
    if (typeof x === "bigint") return x;
    if (typeof x === "number") return __mathToInt(op(x));
    if (typeof x === "boolean") return x ? 1 : 0;
    if (x !== null && x !== undefined && x.__pyfloat__ === true) return __mathToInt(op(__pyFnCall(__pyExcHost(x.valueOf), x)));
    const m = x !== null && x !== undefined ? __pyTypeSlot(x, dunder) : undefined;
    if (m !== undefined) return __pySlotCall(x, m);
    if (dunder === "__trunc__") throw new TypeError_(`type ${__pyTypeName(x)} doesn't define __trunc__ method`);
    return __mathToInt(op(__pyAsDouble(x)));
}
// The float-to-int conversion of floor / ceil / trunc (CPython PyLong_FromDouble): a NaN or an infinity has no int.
function __mathToInt(v) {
    if (v !== v) throw new ValueError("cannot convert float NaN to integer");
    if (v === Infinity || v === -Infinity) throw new OverflowError("cannot convert float infinity to integer");
    return v + 0; // (#569: an int result is never -0)
}
export function ceil(x) { return __mathRound(x, "__ceil__", Math.ceil); }
export function floor(x) { return __mathRound(x, "__floor__", Math.floor); }
export function trunc(x) { return __mathRound(x, "__trunc__", Math.trunc); }
// #534 C6 (requirements §4.10 mechanism 5): sqrt's VALUE stays native -- IEEE-754 squareRoot is correctly
// rounded and ECMA-262 Math.sqrt returns the exact root rounded to a Number -- behind its D5b domain guard
// (CPython 3.14.7 text: "expected a nonnegative input, got <repr>"; sqrt(-0.0) is -0.0, nan passes).
export function sqrt(x) {
    if (arguments.length !== 1 || __pyIsKw(x)) __pyBindSig("math.sqrt", "O(x, /)", arguments);
    const v = __d(x);
    if (v < 0) throw new ValueError("expected a nonnegative input, got " + pyFormatFloat(v));
    return __pyF(Math.sqrt(v));
}
// #pypow-specials + #534 C6: math.pow is THE D5p guard source with math_pow's error arms ("math domain
// error" for a zero to a negative power and a negative base to a non-integer power, never complex; "math
// range error" for a finite overflow) and the correctly rounded CORE-MATH value.
export function pow(x, y) {
    if (arguments.length !== 2 || __pyIsKw(arguments[arguments.length - 1])) __pyBindSig("pow", "V(x, y, /)", arguments);
    return __pyF(__crmPow(__d(x), __d(y), "mathpow"));
}
// #534 C6 (requirements §4.10 J7): the §3.1 transcendentals are the correctly rounded CORE-MATH routines
// (__crm("<f>"), the same blob as the WASM cells; LOUD if the program does not link them), behind the
// #493a D5b guards with CPython 3.14.7's texts. The P6 functions below (expm1 log1p sinh cosh tanh asinh
// acosh atanh) stay on host Math.*: NOT correctly rounded, host-dependent (TRUST).
export function exp(x) {
    const v = __d(x);
    const r = __crm("exp")(v);
    if (r === Infinity && v !== Infinity) throw new OverflowError("math range error");
    return __pyF(r);
}
export function expm1(x) { return __pyF(Math.expm1(__d(x))); }
export function log1p(x) {
    const v = __d(x);
    // Modules/mathmodule.c: m_log1p's domain (a NaN passes)
    if (v <= -1) throw new ValueError("expected argument value > -1, got " + pyFormatFloat(v));
    return __pyF(Math.log1p(v));
}
// I7 (spec 15-10-26-lib-bigint-completion): THE log helper, CPython's `loghelper` + `m_log`
// (Modules/mathmodule.c). An int argument (bool / Number int / BigInt) is positive or
// `ValueError("expected a positive input")`; it converts to a double when it fits (PyLong_AsDouble:
// correctly rounded), and past the double range the log is taken of the EXACT int: n = m * 2**e with
// m in [0.5, 1) rounded once to 53 bits (_PyLong_Frexp), log(n) = log(m) + log(2) * e. A float
// argument is positive, NaN (-> NaN) or +inf (-> inf), else `ValueError("expected a positive input,
// got <repr>")`. Anything else is CPython's TypeError (`must be real number, not T`); an object with
// `__float__` converts through it.
// unc(2.0) of CPython's loghelper, correctly rounded: log(2) = 0x1.62e42fefa39efp-1, log10(2) = 0x1.34413509f79ffp-2.
const __LOG_BASE2 = { log: 0.6931471805599453, log2: 1, log10: 0.3010299956639812 };
function __logOf(x, fn, kind) {
    // 609c: an int / float subclass instance is its VALUE (CPython's PyLong_Check / PyFloat_Check
    // arms: the exact-int path for an int subclass, the data of a float subclass)
    x = __pyUnbox(x);
    if (typeof x === "boolean") x = x ? 1 : 0;
    const isInt = typeof x === "bigint" || (typeof x === "number" && Number.isInteger(x));
    if (isInt) {
        if (typeof x === "bigint" ? x <= 0n : x <= 0) throw new ValueError("expected a positive input");
        const d = typeof x === "bigint" ? Number(x) : x;
        if (d !== Infinity) return fn(d);
        // past the double range: the exact int's mantissa, one round-half-even with a sticky bit
        const bits = __pyFnCall(__pyExcHost(x.toString), x, 2).length; // a power-of-two base: not a digit-limited conversion
        const sh = bits - 55;
        let q = x >> BigInt(sh);
        if ((q << BigInt(sh)) !== x) q |= 1n;
        let m = Number(q) / 36028797018963968; // q / 2**55, in [0.5, 1]
        let e = bits;
        if (m === 1) { m = 0.5; e += 1; }
        return fn(m) + __LOG_BASE2[kind] * e;
    }
    const v = __d(x); // (J2a r4: PyFloat_AsDouble, the `__float__` / `__index__` slots)
    if (v > 0 || v !== v) return fn(v); // +inf -> inf, NaN -> NaN (C log semantics)
    throw new ValueError(`expected a positive input, got ${pyFormatFloat(v)}`);
}
// THE log argument guard (loghelper + the correctly rounded log), shared by the one- and two-argument forms.
const __logArg = (x) => __logOf(x, __crm("log"), "log");
// #534 C6 (requirements §4.10 mechanism 3a): math.log(x, base) is CPython 3.14.7's sequence -- loghelper(x),
// THEN loghelper(base) (so x's ValueError wins), THEN float division: a zero divisor (base == 1 exactly) is
// ZeroDivisionError("division by zero") whatever the numerator, else ONE IEEE division of the two correctly
// rounded logs (CPython's quotient, NOT a correctly rounded log_base; no base-10 / base-2 / x == 1 shortcut).
export function log(x, base) {
    const nx = __logArg(x);
    if (base === undefined) return __pyF(nx);
    const nb = __logArg(base);
    if (nb === 0) throw new ZeroDivisionError("division by zero");
    return __pyF(nx / nb);
}
export function log2(x) { return __pyF(__logOf(x, __crm("log2"), "log2")); }
export function log10(x) { return __pyF(__logOf(x, __crm("log10"), "log10")); }
// D5b: sin/cos/tan of +-inf raise; nan passes (CPython math_1: a NaN result from a non-NaN input).
const __finiteArg = (x) => {
    const v = __d(x);
    if (v === Infinity || v === -Infinity) throw new ValueError("expected a finite input, got " + pyFormatFloat(v));
    return v;
};
// D5b: asin/acos outside [-1, 1] raise (inf included); nan passes.
const __unitArg = (x) => {
    const v = __d(x);
    if (v > 1 || v < -1) throw new ValueError("expected a number in range from -1 up to 1, got " + pyFormatFloat(v));
    return v;
};
export function sin(x) { return __pyF(__crm("sin")(__finiteArg(x))); }
export function cos(x) { return __pyF(__crm("cos")(__finiteArg(x))); }
export function tan(x) { return __pyF(__crm("tan")(__finiteArg(x))); }
export function asin(x) { return __pyF(__crm("asin")(__unitArg(x))); }
export function acos(x) { return __pyF(__crm("acos")(__unitArg(x))); }
export function atan(x) { return __pyF(__crm("atan")(__d(x))); }
export function atan2(y, x) { const a = __d(y), b = __d(x); return __pyF(__crm("atan2")(a, b)); }
export function sinh(x) { return __pyF(Math.sinh(__d(x))); }
export function cosh(x) { return __pyF(Math.cosh(__d(x))); }
export function tanh(x) { return __pyF(Math.tanh(__d(x))); }
export function asinh(x) { return __pyF(Math.asinh(__d(x))); }
export function acosh(x) {
    const v = __d(x);
    // Modules/mathmodule.c: acosh's domain (a NaN passes)
    if (v < 1) throw new ValueError("expected argument value not less than 1, got " + pyFormatFloat(v));
    return __pyF(Math.acosh(v));
}
// (lincint M7, Modules/mathmodule.c::m_atanh: a NaN argument is returned as it is; the host's
// `Math.atanh(NaN)` computes `(x - x) / (x - x)`, the default NaN with the sign bit set)
export function atanh(x) {
    const v = __d(x);
    // Modules/mathmodule.c: atanh's domain, the open interval (-1, 1) (a NaN passes)
    if (v >= 1 || v <= -1) throw new ValueError("expected a number between -1 and 1, got " + pyFormatFloat(v));
    return __pyF(v !== v ? v : Math.atanh(v));
}
export function degrees(x) { return __pyF(__d(x) * (180 / Math.PI)); }
export function radians(x) { return __pyF(__d(x) * (Math.PI / 180)); }
export function abs(x) { return Math.abs(__d(x)); }
export function fabs(x) { return __pyF(Math.abs(__d(x))); }

// #576: math.isqrt(n) — the exact floor square root of a nonnegative int
// (CPython math_isqrt). The argument goes through THE __index__ authority
// (bool/int/BigInt/__index__ objects accepted; float/str/None raise
// "'T' object cannot be interpreted as an integer"); a negative raises
// ValueError. Exact at every magnitude: the value crosses the numeric
// boundary once via __toBig, an exact BigInt Newton iteration runs, and the
// result is demoted through __norm (hybrid int) — no local representation
// decision (#38).
export function isqrt(n) {
    if (arguments.length !== 1 || __pyIsKw(n)) __pyBindSig("math.isqrt", "O(n, /)", arguments);
    const b = __toBig(__pyAsIndexInt(n));
    if (b < 0n) throw new ValueError("isqrt() argument must be nonnegative");
    if (b < 2n) return __norm(b);
    // Newton from an over-estimate 2**ceil(bits/2) >= sqrt(b): the iterates
    // decrease monotonically to floor(sqrt(b)).
    let x = 1n << BigInt(Math.ceil(__pyFnCall(__pyExcHost(b.toString), b, 2).length / 2));
    for (;;) {
        const y = (x + b / x) >> 1n;
        if (y >= x) break;
        x = y;
    }
    return __norm(x);
}

export function factorial(n) {
    if (n < 0) throw new Error("factorial() not defined for negative values");
    if (n == 0 || n == 1) return 1;
    // Exact hybrid-int product via the authority (CPython factorials are
    // exact arbitrary-precision ints; the old `result *= i` rounded past
    // 2**53).
    let result = 1;
    const count = Number(n);
    for (let i = 2; i <= count; i++) result = pyMul(result, i);
    return result;
}

// lincint M10, Modules/mathmodule.c::math_gcd / math_lcm / long_lcm: both fold over `*integers`, each
// argument through `__index__` (`gcd()` is 0, `lcm()` is 1, one argument is its absolute value).
function __gcd2(a, b) {
    // Authority coerce-on-mix: a BigInt operand takes the exact BigInt
    // Euclid (Math.abs / raw `%` on a BigInt throw, #461-class); the
    // all-Number path is unchanged.
    if (typeof a === "bigint" || typeof b === "bigint") {
        let x = __toBig(a), y = __toBig(b);
        if (x < 0n) x = -x;
        if (y < 0n) y = -y;
        while (y) { [x, y] = [y, x % y]; }
        return __norm(x);
    }
    a = Math.abs(a); b = Math.abs(b);
    while (b) { [a, b] = [b, a % b]; }
    return a;
}
export function gcd(...integers) {
    if (integers.length === 0) return 0;
    let res = __pyAsIndexInt(integers[0]);
    if (integers.length === 1) return pyAbs(res);
    for (let i = 1; i < integers.length; i++) res = __gcd2(res, __pyAsIndexInt(integers[i]));
    return res;
}

export function lcm(...integers) {
    if (integers.length === 0) return 1;
    let res = __pyAsIndexInt(integers[0]);
    if (integers.length === 1) return pyAbs(res);
    for (let i = 1; i < integers.length; i++) {
        const x = __pyAsIndexInt(integers[i]);
        if (res == 0) continue; // (the remaining arguments are still checked)
        // long_lcm: 0 if either is 0, else |(a // gcd(a, b)) * b| in exact int arithmetic
        res = x == 0 ? 0 : pyAbs(pyMul(pyFloorDiv(res, __gcd2(res, x)), x));
    }
    return res;
}

export function isclose(a, b, { rel_tol = 1e-9, abs_tol = 0.0 } = {}) {
    // Float-only comparison: coerce every form through the authority (a
    // BigInt operand made `a - b` throw "Cannot mix BigInt", #461).
    a = __d(a); b = __d(b);
    return Math.abs(a - b) <= Math.max(rel_tol * Math.max(Math.abs(a), Math.abs(b)), abs_tol);
}

// CPython converts the argument to a float first (math_isfinite/isinf/isnan take a C double): an int
// past the double range raises OverflowError "int too large to convert to float" (3.14.7,
// review r1 S3 same-class sweep; the earlier BigInt short-cut answered True/False), so every form
// goes through THE int->float authority; an int within the range is finite.
export function isfinite(x) { return Number.isFinite(__d(x)); }
export function isinf(x) { const n = __d(x); return !Number.isFinite(n) && !Number.isNaN(n); }
export function isnan(x) { return Number.isNaN(__d(x)); }

// #566: CPython `copysign(x, y)` is |x| carrying the SIGN BIT of y -- the IEEE-754 copySign,
// which sees the sign of -0.0 and of a NaN. The old `Math.abs(x) * Math.sign(y)` lost the
// magnitude whenever `Math.sign(y)` was +-0 or NaN (`copysign(1.0, -0.0)` gave -0.0, CPython
// -1.0; `copysign(3.0, nan)` gave nan, CPython 3.0). The sign bit is read from the f64 bytes
// (DataView is big-endian by default: byte 0 holds it), so no comparison can miss a signed
// zero or a NaN. The result's sign bit is SET in the bytes too (not `-mag`), so a NaN magnitude
// carries it bit-exactly (`copysign(1.0, copysign(nan, -1.0))` is -1.0, as CPython). The result is
// always a Python float: `__pyF` boxes an integer-valued one (`copysign(2, -3)` is -2.0).
const __copysignView = new DataView(new ArrayBuffer(8));

export function copysign(x, y) {
    const v = __copysignView;
    v.setFloat64(0, __d(y));
    const sign = v.getUint8(0) & 0x80;
    v.setFloat64(0, __d(x));
    v.setUint8(0, (v.getUint8(0) & 0x7f) | sign);
    return __pyF(v.getFloat64(0));
}

export function fmod(x, y) {
    const a = __d(x), b = __d(y);
    // Modules/mathmodule.c::math_fmod: fmod(x, inf) is x for a finite x; an infinite x or a zero y is a domain error
    if (b === Infinity || b === -Infinity) { if (a === a && a !== Infinity && a !== -Infinity) return __pyF(a); }
    if ((a === Infinity || a === -Infinity || b === 0) && a === a && b === b) throw new ValueError("math domain error");
    return __pyF(a % b);
}

// lincint M6, Modules/mathmodule.c::math_hypot_impl / vector_norm, ported: scale by the largest exponent,
// sum the squares in doubled precision (`dl_mul`, `dl_fast_sum`), then one differential correction of the square
// root. (`Math.hypot` is a different algorithm and differs from CPython in the last place.)
function __dlMulLo(x, y, z) {
    // the exact error of the product z = fl(x * y) (CPython: `fma(x, y, -z)`), by Dekker's splitting (5.12): the
    // same value where nothing underflows, and the operands here are scaled into [0, 1)
    const gx = x * 134217729.0, xh = gx - (gx - x), xl = x - xh;
    const gy = y * 134217729.0, yh = gy - (gy - y), yl = y - yh;
    return ((xh * yh - z) + xh * yl + xl * yh) + xl * yl;
}
const __F64 = new Float64Array(1), __U32 = new Uint32Array(__F64.buffer);
const __LE = (() => { __F64[0] = 1; return __U32[1] !== 0; })();
/** frexp's exponent of a positive finite double (x = m * 2**e, 0.5 <= m < 1). */
function __frexpE(x) {
    let adj = 0;
    if (x < 2.2250738585072014e-308) { x *= 18014398509481984.0; adj = -54; } // (a subnormal: scale by 2**54, exact)
    __F64[0] = x;
    return ((__U32[__LE ? 1 : 0] >>> 20) & 0x7ff) - 1022 + adj;
}
function __vectorNorm(vec, max, foundNan) {
    const n = vec.length;
    if (max === Infinity) return max;
    if (foundNan) return NaN;
    if (max === 0.0 || n <= 1) return max;
    const maxE = __frexpE(max);
    if (maxE < -1023) {
        // (ldexp(1.0, -max_e) would overflow: convert the subnormals to normals first)
        const DBL_MIN = 2.2250738585072014e-308;
        return DBL_MIN * __vectorNorm(__pyFnCall(__pyExcHost(vec.map), vec, (v) => v / DBL_MIN), max / DBL_MIN, foundNan);
    }
    const scale = Math.pow(2, -maxE);
    let csum = 1.0, frac1 = 0.0, frac2 = 0.0;
    for (let i = 0; i < n; i++) {
        const x = vec[i] * scale;       // lossless scaling
        const hi = x * x;               // lossless squaring (hi + lo)
        const lo = __dlMulLo(x, x, hi);
        const t = csum + hi;            // lossless addition (dl_fast_sum)
        frac2 += (csum - t) + hi;
        csum = t;
        frac1 += lo;
    }
    let h = Math.sqrt(csum - 1.0 + (frac1 + frac2));
    const hi = -h * h;
    const lo = __dlMulLo(-h, h, hi);
    const t = csum + hi;
    frac2 += (csum - t) + hi;
    csum = t;
    frac1 += lo;
    const x = csum - 1.0 + (frac1 + frac2);
    h += x / (2.0 * h);                 // differential correction
    return h / scale;
}
/** libm `hypot(x, y)` for the complex functions (cmath.js): the same doubled-precision routine. */
export function __hypot2(x, y) {
    x = Math.abs(x); y = Math.abs(y);
    if (x === Infinity || y === Infinity) return Infinity; // (C99: an infinity wins over a NaN)
    return __vectorNorm([x, y], x > y ? x : y, x !== x || y !== y);
}
export function hypot(...args) {
    let max = 0.0, foundNan = false;
    const vec = new Array(args.length);
    for (let i = 0; i < args.length; i++) {
        const x = Math.abs(__d(args[i]));
        vec[i] = x;
        if (x !== x) foundNan = true;
        if (x > max) max = x;
    }
    return __pyF(__vectorNorm(vec, max, foundNan));
}

export function comb(n, k) {
    // Exact hybrid-int binomial via the authority: multiply-then-divide in
    // exact int arithmetic (each partial product is divisible), promoting
    // past 2**53 instead of rounding a float accumulator (BigInt n/k also
    // just work now).
    // Modules/mathmodule.c::math_comb_impl: both arguments through THE __index__ authority, then the domain
    n = __pyAsIndexInt(n);
    k = __pyAsIndexInt(k);
    if (n < 0) throw new ValueError("n must be a non-negative integer");
    if (k < 0) throw new ValueError("k must be a non-negative integer");
    if (k > n) return 0;
    if (k == 0 || k == n) return 1;
    const kk = Number(pySub(n, k) < k ? pySub(n, k) : k);
    let result = 1;
    for (let i = 0; i < kk; i++) {
        result = pyFloorDiv(pyMul(result, pySub(n, i)), i + 1);
    }
    return result;
}

export function perm(n, k) {
    // Exact hybrid-int falling factorial via the authority (same class as
    // comb: the old `result *= i` rounded past 2**53 and threw on BigInt).
    if (k === undefined) k = n;
    if (k < 0 || k > n) return 0;
    const kk = Number(k);
    let result = 1;
    for (let i = 0; i < kk; i++) result = pyMul(result, pySub(n, i));
    return result;
}

export function prod(iterable, { start = 1 } = {}) {
    // CPython: int result for all-int inputs (EXACT, arbitrary precision);
    // float if any float participated. pyMul is the authority for both —
    // it promotes int products past 2**53 and carries the float tag.
    let result = start;
    for (const x of iterable) result = pyMul(result, x);
    return result;
}

const __FSUM_END = Object.freeze({}); // fsum's private end-of-iteration sentinel
export function fsum(iterable) {
    // #551: a port of CPython's math_fsum (Shewchuk's msum: exact partials,
    // correctly rounded result) with its non-finite rules — a naive running
    // sum gave fsum([0.1]*10) == 0.9999999999999999 and
    // fsum([1e100, 1e-100, -1e100]) == 0.0. fsum ALWAYS returns a float.
    // r2: the input is pulled through THE iterator protocol by hand (PyIter_Next):
    // an error (an intermediate overflow, a bad item) leaves the iterator
    // OPEN — a JS `for…of` would call the generator's `return()` on the way out,
    // which CPython never does (`next(g)` after the OverflowError still yields).
    // Each item converts through THE PyFloat_AsDouble port (`__pyAsDouble`:
    // `__float__`, then `__index__`; a non-number is TypeError, never NaN).
    // A plain list / tuple (no subclass `__iter__`, not a range / dict view) is walked by index with
    // the LIVE length each step -- exactly list_iterator (an item's `__float__` that mutates the list
    // is seen), without a per-item protocol call.
    const plain = Array.isArray(iterable) && iterable.__pysub__ === undefined && iterable[__PY_DICTVIEW] === undefined
        && iterable[__PY_RANGE] === undefined;
    const it = plain ? null : pyIter(iterable), END = __FSUM_END;
    const p = [];
    let specialSum = 0.0, infSum = 0.0, lo = 0.0;
    for (let k = 0; ; k++) {
        let item;
        if (plain) { if (k >= iterable.length) break; item = iterable[k]; }
        else { item = pyNext(it, END); if (item === END) break; }
        let x = __pyAsDouble(item);
        const xsave = x;
        let i = 0;
        for (let j = 0; j < p.length; j++) {   // for y in partials
            let y = p[j];
            if (Math.abs(x) < Math.abs(y)) { const t = x; x = y; y = t; }
            const hi = x + y;
            lo = y - (hi - x);
            if (lo !== 0.0) p[i++] = lo;
            x = hi;
        }
        p.length = i;                          // ps[i:] = [x]
        if (x !== 0.0) {                       // (NaN !== 0 too)
            if (!Number.isFinite(x)) {
                // a non-finite x is an intermediate overflow, or a nan/inf summand
                if (Number.isFinite(xsave)) throw new OverflowError("intermediate overflow in fsum");
                if (xsave === Infinity || xsave === -Infinity) infSum += xsave;
                specialSum += xsave;
                p.length = 0;                  // reset partials
            } else {
                p.push(x);
            }
        }
    }
    if (specialSum !== 0.0) {                  // (a NaN specialSum too)
        if (Number.isNaN(infSum)) throw new ValueError("-inf + inf in fsum");
        return __pyF(specialSum);
    }
    let n = p.length, hi = 0.0;
    if (n > 0) {
        hi = p[--n];
        // sum_exact(ps, hi) from the top; stop when the sum becomes inexact
        while (n > 0) {
            const x = hi, y = p[--n];
            hi = x + y;
            lo = y - (hi - x);
            if (lo !== 0.0) break;
        }
        // make half-even rounding work across multiple partials
        if (n > 0 && ((lo < 0.0 && p[n - 1] < 0.0) || (lo > 0.0 && p[n - 1] > 0.0))) {
            const y = lo * 2.0, x = hi + y;
            if (y === x - hi) hi = x;
        }
    }
    return __pyF(hi);
}

// #490/#513 (R1.8): stamp every export — and its exported classes' methods —
// with its binding gate: a CPython signature (keywords bind through the ONE
// binder), a keyword-consumer flag, or nothing (keywords are LOUD, #513).
// The module's OWN namespace is walked, so a new export is stamped too.
import * as __pyStdlibSelf from "./math.js";
import { __pyStdlibStamp } from "../runtime.js";
__pyStdlibStamp("math", __pyStdlibSelf, {
    "sqrt": "O(x, /)",
    "isqrt": "O(n, /)",
    "pow": "V(x, y, /)"
}, ["isclose(rel_tol, abs_tol)", "prod(start)"]);

//# sourceMappingURL=math.js.map
