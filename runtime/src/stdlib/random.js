// PythScribe standard library: random module
//
// 609a (lifts boundary:unseedable-random): a faithful port of CPython 3.14's
// generator — Modules/_randommodule.c (MT19937: init_genrand, init_by_array,
// genrand_uint32, random_seed, getrandbits, getstate/setstate, random() =
// genrand_res53) and Lib/random.py's `Random` (seed v1/v2 incl. SHA-512 for
// str/bytes/bytearray, _randbelow_with_getrandbits, randrange, randint,
// choice, shuffle, sample incl. counts=, choices incl. cum_weights=,
// randbytes, uniform, triangular, binomialvariate and the transcendental
// distributions). `random.seed(n)` / `random.Random(n)` therefore produce
// CPython's exact streams; the integer / selection methods are exact for
// every seed. The transcendental distributions (gauss, normalvariate,
// expovariate, ...) run CPython's algorithms over the same stream, and every
// libm call CPython makes (log, log2, exp, sin, cos, acos -- random.py's
// `_log` / `_exp` / ..., and m_lgamma / m_sinpi in binomialvariate) is THE
// correctly rounded routine (`__crm`, #534 C6 review r1 S1; a program that
// imports `random` links them, crm_deps), never the host's `Math.*`: the
// values are CPython's on a correctly rounded libm, bit for bit.
//
// THE architecture is CPython's: every module-level function is a method of
// ONE hidden `Random()` instance (`seed = _inst.seed`, ...). Unseeded
// construction / `seed()` / `seed(None)` draw 624 words of entropy
// (crypto.getRandomValues, else Math.random) — nondeterministic, as in
// CPython (os.urandom).
//
// Numeric representation: Python ints are the runtime's Number-while-safe /
// BigInt-beyond (operators.js __norm is the ONE demotion authority); floats
// leave through __pyF (an integer-valued draw keeps its float tag).
import { __pyExcHost, __pyFnCall } from "../runtime.js"; // THE Python-call authority
import { pyBool } from "../types.js";
import {
    __crm, __pyF, __norm, __pyAsIndexInt, __pyFloatPow, pyAdd, pySub, pyMul, pyDiv, pyPow, pyMod, pyFloorDiv, pyLt, pyLe, pyGt, pyGe, pyEq, pyStr,
    PyBytes,
} from "../operators.js";

// the creation stamp shared by every runtime copy (runtime.js `__pyMade`)
export const __PY_STAMP_random = ((k, make) => { const g = globalThis, v = g[k]; if (v !== undefined && v !== null) return v; const s = make(); try { g[k] = s; } catch { /* a global that takes no new property (non-extensible, sealed, frozen, the key read-only): this module keeps its own */ } return s; })(Symbol.for("pyths.made.stamp"), () => { // <pyths-made-stamp>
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
const N = 624;
const M = 397;
const MATRIX_A = 0x9908b0df;
const UPPER_MASK = 0x80000000;
const LOWER_MASK = 0x7fffffff;

// ---- the MT19937 core (_randommodule.c) ------------------------------------
// The state is an Int32Array of the 624 words (bit-identical to C's uint32_t:
// every MT step is bitwise / mod 2**32; int32 words stay small integers in the
// engine). A word is read as unsigned with `>>> 0` where its VALUE matters.
function __mtInitGenrand(mt, s) {
    mt[0] = s | 0;
    for (let i = 1; i < N; i++) {
        const p = mt[i - 1] ^ (mt[i - 1] >>> 30);
        mt[i] = (Math.imul(1812433253, p) + i) | 0;
    }
}
function __mtInitByArray(mt, key) {
    __mtInitGenrand(mt, 19650218);
    let i = 1, j = 0;
    const klen = key.length;
    for (let k = N > klen ? N : klen; k > 0; k--) {
        const p = mt[i - 1] ^ (mt[i - 1] >>> 30);
        mt[i] = ((mt[i] ^ Math.imul(p, 1664525)) + key[j] + j) | 0;
        i++; j++;
        if (i >= N) { mt[0] = mt[N - 1]; i = 1; }
        if (j >= klen) j = 0;
    }
    for (let k = N - 1; k > 0; k--) {
        const p = mt[i - 1] ^ (mt[i - 1] >>> 30);
        mt[i] = ((mt[i] ^ Math.imul(p, 1566083941)) - i) | 0;
        i++;
        if (i >= N) { mt[0] = mt[N - 1]; i = 1; }
    }
    mt[0] = 0x80000000 | 0; // MSB is 1; assuring non-zero initial array
}
function __mtTwist(mt) {
    let kk = 0, y;
    for (; kk < N - M; kk++) {
        y = (mt[kk] & UPPER_MASK) | (mt[kk + 1] & LOWER_MASK);
        mt[kk] = mt[kk + M] ^ (y >>> 1) ^ (-(y & 1) & MATRIX_A);
    }
    for (; kk < N - 1; kk++) {
        y = (mt[kk] & UPPER_MASK) | (mt[kk + 1] & LOWER_MASK);
        mt[kk] = mt[kk + (M - N)] ^ (y >>> 1) ^ (-(y & 1) & MATRIX_A);
    }
    y = (mt[N - 1] & UPPER_MASK) | (mt[0] & LOWER_MASK);
    mt[N - 1] = mt[M - 1] ^ (y >>> 1) ^ (-(y & 1) & MATRIX_A);
}

// ---- Python-int helpers (exact; Number while safe) -------------------------
const __big = (x) => (typeof x === "bigint" ? x : BigInt(x));
// Python-int arithmetic is the operators.js authority (exact; BigInt past
// 2**53, demoted back while safe): no local representation decisions.
const __iadd = pyAdd, __isub = pySub, __imul = pyMul, __ifloordiv = pyFloorDiv;
/** int.bit_length() of a non-negative int: THE authority (runtime.js `__pyIntBitLength`). */
const __bitlen = (n) => __pyIntBitLength(n);
/** operator.index(x): an int (bool ⊂ int) or an `__index__` object. */
function __index(x) {
    const v = __pyAsIndexInt(x);
    return typeof v === "bigint" ? __norm(v) : v;
}
/** getrandbits' `k` (3.14: a C uint64_t): an int, never negative; a count
 *  past what an allocation can hold is MemoryError. */
function __kbits(k) {
    const n = __pyAsIndexInt(k);
    if (n < 0) throw new ValueError("Cannot convert negative int");
    if (n > 18446744073709551615n) throw new OverflowError("Python int too large for C uint64_t");
    // The engine's BigInt holds at most 2**30 bits (V8 kMaxLengthBits): a
    // longer result is a loud MemoryError (CPython allocates it).
    if (n > 1073741824) throw new MemoryError();
    return Number(n);
}
const __isInt = (v) => typeof v === "bigint" || typeof v === "boolean" || (typeof v === "number" && Number.isInteger(v));

// ---- SHA-512 (for seed(str | bytes | bytearray), version 2) ----------------
const __SHA512_K = [
    "428a2f98d728ae22", "7137449123ef65cd", "b5c0fbcfec4d3b2f", "e9b5dba58189dbbc", "3956c25bf348b538",
    "59f111f1b605d019", "923f82a4af194f9b", "ab1c5ed5da6d8118", "d807aa98a3030242", "12835b0145706fbe",
    "243185be4ee4b28c", "550c7dc3d5ffb4e2", "72be5d74f27b896f", "80deb1fe3b1696b1", "9bdc06a725c71235",
    "c19bf174cf692694", "e49b69c19ef14ad2", "efbe4786384f25e3", "0fc19dc68b8cd5b5", "240ca1cc77ac9c65",
    "2de92c6f592b0275", "4a7484aa6ea6e483", "5cb0a9dcbd41fbd4", "76f988da831153b5", "983e5152ee66dfab",
    "a831c66d2db43210", "b00327c898fb213f", "bf597fc7beef0ee4", "c6e00bf33da88fc2", "d5a79147930aa725",
    "06ca6351e003826f", "142929670a0e6e70", "27b70a8546d22ffc", "2e1b21385c26c926", "4d2c6dfc5ac42aed",
    "53380d139d95b3df", "650a73548baf63de", "766a0abb3c77b2a8", "81c2c92e47edaee6", "92722c851482353b",
    "a2bfe8a14cf10364", "a81a664bbc423001", "c24b8b70d0f89791", "c76c51a30654be30", "d192e819d6ef5218",
    "d69906245565a910", "f40e35855771202a", "106aa07032bbd1b8", "19a4c116b8d2d0c8", "1e376c085141ab53",
    "2748774cdf8eeb99", "34b0bcb5e19b48a8", "391c0cb3c5c95a63", "4ed8aa4ae3418acb", "5b9cca4f7763e373",
    "682e6ff3d6b2b8a3", "748f82ee5defb2fc", "78a5636f43172f60", "84c87814a1f0ab72", "8cc702081a6439ec",
    "90befffa23631e28", "a4506cebde82bde9", "bef9a3f7b2c67915", "c67178f2e372532b", "ca273eceea26619c",
    "d186b8c721c0c207", "eada7dd6cde0eb1e", "f57d4f7fee6ed178", "06f067aa72176fba", "0a637dc5a2c898a6",
    "113f9804bef90dae", "1b710b35131c471b", "28db77f523047d84", "32caab7b40c72493", "3c9ebe0a15c9bebc",
    "431d67c49c100d4c", "4cc5d4becb3e42b6", "597f299cfc657e2a", "5fcb6fab3ad6faec", "6c44198c4a475817",
].map((h) => BigInt("0x" + h));
const __M64 = (1n << 64n) - 1n;
function __sha512(bytes) {
    const rotr = (x, n) => ((x >> BigInt(n)) | (x << BigInt(64 - n))) & __M64;
    const h = ["6a09e667f3bcc908", "bb67ae8584caa73b", "3c6ef372fe94f82b", "a54ff53a5f1d36f1",
        "510e527fade682d1", "9b05688c2b3e6c1f", "1f83d9abfb41bd6b", "5be0cd19137e2179"].map((x) => BigInt("0x" + x));
    const len = bytes.length;
    const total = Math.ceil((len + 17) / 128) * 128;
    const msg = new Uint8Array(total);
    msg.set(bytes);
    msg[len] = 0x80;
    let bits = BigInt(len) * 8n;
    for (let i = total - 1; i >= total - 16; i--) { msg[i] = Number(bits & 0xffn); bits >>= 8n; }
    const w = new Array(80);
    for (let off = 0; off < total; off += 128) {
        for (let t = 0; t < 16; t++) {
            let v = 0n;
            for (let b = 0; b < 8; b++) v = (v << 8n) | BigInt(msg[off + t * 8 + b]);
            w[t] = v;
        }
        for (let t = 16; t < 80; t++) {
            const s0 = rotr(w[t - 15], 1) ^ rotr(w[t - 15], 8) ^ (w[t - 15] >> 7n);
            const s1 = rotr(w[t - 2], 19) ^ rotr(w[t - 2], 61) ^ (w[t - 2] >> 6n);
            w[t] = (w[t - 16] + s0 + w[t - 7] + s1) & __M64;
        }
        let [a, b, c, d, e, f, g, hh] = h;
        for (let t = 0; t < 80; t++) {
            const S1 = rotr(e, 14) ^ rotr(e, 18) ^ rotr(e, 41);
            const ch = (e & f) ^ (~e & __M64 & g);
            const t1 = (hh + S1 + ch + __SHA512_K[t] + w[t]) & __M64;
            const S0 = rotr(a, 28) ^ rotr(a, 34) ^ rotr(a, 39);
            const maj = (a & b) ^ (a & c) ^ (b & c);
            const t2 = (S0 + maj) & __M64;
            hh = g; g = f; f = e; e = (d + t1) & __M64; d = c; c = b; b = a; a = (t1 + t2) & __M64;
        }
        h[0] = (h[0] + a) & __M64; h[1] = (h[1] + b) & __M64; h[2] = (h[2] + c) & __M64; h[3] = (h[3] + d) & __M64;
        h[4] = (h[4] + e) & __M64; h[5] = (h[5] + f) & __M64; h[6] = (h[6] + g) & __M64; h[7] = (h[7] + hh) & __M64;
    }
    const out = new Uint8Array(64);
    for (let i = 0; i < 8; i++) {
        let v = h[i];
        for (let b = 7; b >= 0; b--) { out[i * 8 + b] = Number(v & 0xffn); v >>= 8n; }
    }
    return out;
}

/** CPython math.lgamma (Modules/mathmodule.c m_lgamma, Lanczos approximation). */
const __LANCZOS_N = 13;
const __lanczos_g = 6.024680040776729583740234375;
const __lanczos_num_coeffs = [
    23531376880.410759688572007674451636754734846804940,
    42919803642.649098768957899047001988850926355848959,
    35711959237.355668049440185451547166705960488635843,
    17921034426.037209699919755754458931112671403265390,
    6039542586.3520280050642916443072979210699388420708,
    1439720407.3117216736632230727949123939715485786772,
    248874557.86205415651146038641322942321632125127801,
    31426415.585400194380614231628318205362874684987640,
    2876370.6289353724412254090516208496135991145378768,
    186056.26539522349504029498971604569928220784236328,
    8071.6720023658162106380029022722506138218516325024,
    210.82427775157934587250973392071336271166969580291,
    2.5066282746310002701649081771338373386264310793408,
];
const __lanczos_den_coeffs = [
    0.0, 39916800.0, 120543840.0, 150917976.0, 105258076.0, 45995730.0,
    13339535.0, 2637558.0, 357423.0, 32670.0, 1925.0, 66.0, 1.0,
];
function __lanczosSum(x) {
    let num = 0.0, den = 0.0;
    if (x < 5.0) {
        for (let i = __LANCZOS_N; --i >= 0;) {
            num = num * x + __lanczos_num_coeffs[i];
            den = den * x + __lanczos_den_coeffs[i];
        }
    } else {
        for (let i = 0; i < __LANCZOS_N; i++) {
            num = num / x + __lanczos_num_coeffs[i];
            den = den / x + __lanczos_den_coeffs[i];
        }
    }
    return num / den;
}
// #534 C6 review r1 S1: the libm calls of CPython's random.py / mathmodule.c, correctly rounded. `_exp` is
// `math.exp`, so a finite argument that overflows is CPython's OverflowError (the arm of stdlib/math.js `exp`;
// `lognormvariate(0.0, 1000.0)` reaches it, where host `Math.exp` returned a silent inf). The log arms keep the
// raw C values (log(0) = -inf): random.py reaches them only from a 2**-53 `random() == 0.0` draw, which the
// callers below handle as before.
function __crLog(x) { return __crm("log")(x); }
function __crLog2(x) { return __crm("log2")(x); }
function __crExp(x) {
    const r = __crm("exp")(x);
    if (r === Infinity && x !== Infinity) throw new OverflowError("math range error");
    return r;
}
function __crSin(x) { return __crm("sin")(x); }
function __crCos(x) { return __crm("cos")(x); }
function __crAcos(x) { return __crm("acos")(x); }
function __mSinpi(x) {
    const y = Math.abs(x) % 2.0;
    const n = Math.round(2.0 * y); // 2y >= 0: JS round == C round here
    let r;
    if (n === 0) r = __crSin(Math.PI * y);
    else if (n === 1) r = __crCos(Math.PI * (y - 0.5));
    else if (n === 2) r = __crSin(Math.PI * (1.0 - y));
    else if (n === 3) r = -__crCos(Math.PI * (y - 1.5));
    else r = __crSin(Math.PI * (y - 2.0));
    return (x < 0 || Object.is(x, -0) ? -1.0 : 1.0) * r;
}
function __mLgamma(x) {
    if (!Number.isFinite(x)) return Number.isNaN(x) ? x : Infinity;
    if (Math.floor(x) === x && x <= 2.0) {
        if (x <= 0.0) throw new ValueError("math domain error");
        return 0.0; // lgamma(1) = lgamma(2) = 0.0
    }
    const absx = Math.abs(x);
    if (absx < 1e-20) return -__crLog(absx);
    let r = __crLog(__lanczosSum(absx)) - __lanczos_g;
    r += (absx - 0.5) * (__crLog(absx + __lanczos_g - 0.5) - 1);
    if (x < 0.0) r = 1.144729885849400174143427351353058711647 - __crLog(Math.abs(__mSinpi(absx))) - __crLog(absx) - r;
    return r;
}

// ---- the entropy source for an unseeded generator ---------------------------
function __entropyKey() {
    const key = new Uint32Array(N);
    const c = globalThis.crypto;
    if (c !== undefined && typeof c.getRandomValues === "function") {
        c.getRandomValues(key);
    } else {
        for (let i = 0; i < N; i++) key[i] = Math.floor(Math.random() * 4294967296) >>> 0;
    }
    return key;
}

// CPython computes these at import through libm; the literals are their correctly rounded values (= CPython
// 3.14.7's `random.NV_MAGICCONST` / `LOG4` / `SG_MAGICCONST`, SPOT in tests/pythscribe/test_crm_js.py). No
// routine runs at import, so `import random` stays free on a host without WebAssembly (#534 C6 r1 S1).
const NV_MAGICCONST = 1.7155277699214135; // 4 * exp(-0.5) / sqrt(2.0)
const TWOPI = 2.0 * Math.PI;
const LOG4 = 1.3862943611198906; // log(4.0)
const SG_MAGICCONST = 2.504077396776274; // 1.0 + log(4.5)

/** One keyword binder for the methods: a trailing marked carrier (or a
 *  wrong argument count) binds through THE runtime binder by signature. */
function __rb(name, sig, args, min, max) {
    const n = args.length;
    if ((n > 0 && __pyIsKw(args[n - 1])) || n < min || n > max) return __pyBindSig(name, sig, args);
    return args;
}

// Python `random.Random(x=None)` — an independent generator.
export class Random {
    #pymade = __PY_STAMP_random.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)
    // 609a r1 S7: `<random.Random object at 0x…>` (CPython's module name)
    static __module__ = "random";
    constructor(x) {
        // 609a r1 B5: Random.__init__(self, x=None) — `x` is positional-or-
        // keyword; a second positional is CPython's TypeError.
        const n = arguments.length;
        if (n > 0 && __pyIsKw(arguments[n - 1])) {
            const kw = arguments[n - 1];
            for (const k of Object.keys(kw)) {
                if (k !== "x") throw new TypeError_(`Random.__init__() got an unexpected keyword argument '${k}'`);
            }
            if (n > 1 && Object.prototype.hasOwnProperty.call(kw, "x")) {
                throw new TypeError_("Random.__init__() got multiple values for argument 'x'");
            }
            x = n > 1 ? arguments[0] : kw.x;
            if (n > 2) throw new TypeError_(`Random.__init__() takes from 1 to 2 positional arguments but ${n} were given`);
        } else if (n > 1) {
            throw new TypeError_(`Random.__init__() takes from 1 to 2 positional arguments but ${n + 1} were given`);
        }
        // the generator state is not a Python attribute of the instance (an own ENUMERABLE property is one the
        // program stored; `random.Random` instances carry a `__dict__` in CPython)
        Object.defineProperty(this, "_mt", { value: new Int32Array(N), writable: true, enumerable: false });
        Object.defineProperty(this, "_mti", { value: N, writable: true, enumerable: false });
        this.gauss_next = null;
        __pyFnCall(__pyExcHost(this.seed), this, x === undefined ? null : x);
        this.gauss_next = null;
    }

    // ---- seeding ----
    seed(a, version) {
        [a, version] = __rb("seed", "(a=None, version=2)", arguments, 0, 2);
        if (version === undefined) version = 2;
        if (a === undefined) a = null;
        const kind = __pyBytesKind(a);
        if (version === 1 && (typeof a === "string" || kind === "bytes")) {
            let cps;
            if (typeof a === "string") cps = Array.from(a, (ch) => __pyFnCall(__pyExcHost(ch.codePointAt), ch, 0));
            else cps = Array.from(a);
            let x = cps.length > 0 ? BigInt(cps[0]) << 7n : 0n;
            for (const c of cps) x = ((1000003n * x) ^ BigInt(c)) & __M64;
            x ^= BigInt(cps.length);
            a = __norm(x);
        } else if (version === 2 && (typeof a === "string" || kind !== null)) {
            const b = typeof a === "string" ? pyStrEncode(a) : a;
            const digest = __sha512(b);
            let v = 0n;
            for (const x of b) v = (v << 8n) | BigInt(x);
            for (const x of digest) v = (v << 8n) | BigInt(x);
            a = __norm(v);
        } else if (!(a === null || __isInt(a) || typeof a === "number" || (a !== null && a.__pyfloat__ === true)
            || typeof a === "string" || kind !== null)) {
            throw new TypeError_("The only supported seed types are:\nNone, int, float, str, bytes, and bytearray.");
        }
        __pyFnCall(__pyExcHost(this.__seedC), this, a);
        this.gauss_next = null;
        return null;
    }
    /** _randommodule.c random_seed: None → entropy; an int → abs(int) split
     *  into 32-bit limbs from the right; any other value → its hash() as an
     *  unsigned size_t. */
    __seedC(arg) {
        if (arg === null || arg === undefined) {
            __mtInitByArray(this._mt, __entropyKey());
            this._mti = N;
            return;
        }
        let n;
        if (__isInt(arg)) {
            n = typeof arg === "boolean" ? (arg ? 1n : 0n) : __big(arg);
            if (n < 0n) n = -n;
        } else {
            if (typeof arg === "string" || (arg !== null && __pyBytesKind(arg) === "bytes")) {
                throw new NotImplementedError(
                    "random.seed() of a str / bytes with a version other than 1 or 2 hashes it with CPython's "
                    + "PYTHONHASHSEED-dependent str hash; not supported by PythScribe");
            }
            let h = __big(pyHash(arg));
            if (h < 0n) h += 1n << 64n;
            n = h;
        }
        const key = [];
        if (n === 0n) key.push(0);
        while (n > 0n) { key.push(Number(n & 0xffffffffn)); n >>= 32n; }
        __mtInitByArray(this._mt, key);
        this._mti = N;
    }

    // ---- the raw stream ----
    /** genrand_uint32 as an int32 bit pattern (callers take `>>> s`). */
    _genrand() {
        const mt = this._mt;
        let i = this._mti;
        if (i >= N) { __mtTwist(mt); i = 0; }
        let y = mt[i];
        this._mti = i + 1;
        y ^= (y >>> 11);
        y ^= (y << 7) & 0x9d2c5680;
        y ^= (y << 15) & 0xefc60000;
        return y ^ (y >>> 18);
    }
    /** genrand_res53 as a raw Number (internal draws never see the box). */
    _random() {
        const a = __pyFnCall(__pyExcHost(this._genrand), this) >>> 5, b = __pyFnCall(__pyExcHost(this._genrand), this) >>> 6;
        return (a * 67108864.0 + b) * (1.0 / 9007199254740992.0);
    }
    random() {
        if (arguments.length !== 0) __pyBindSig("random", "()", Array.from(arguments));
        return __pyF(__pyFnCall(__pyExcHost(this._random), this));
    }
    /** getrandbits(k) as a Python int (Number while < 2**53). */
    _bits(k) {
        if (k <= 32) return k === 0 ? 0 : __pyFnCall(__pyExcHost(this._genrand), this) >>> (32 - k);
        if (k <= 53) {
            const lo = __pyFnCall(__pyExcHost(this._genrand), this) >>> 0;
            const hi = __pyFnCall(__pyExcHost(this._genrand), this) >>> (64 - k);
            return hi * 4294967296 + lo;
        }
        // 609a r1 S8: assemble the little-endian words through ONE hex parse
        // (linear); the old `v << 32n | w` loop was quadratic in k.
        const words = Math.floor((k - 1) / 32) + 1;
        const hex = new Array(words);
        let rem = k;
        for (let i = 0; i < words; i++, rem -= 32) {
            let r = __pyFnCall(__pyExcHost(this._genrand), this) >>> 0;
            if (rem < 32) r >>>= (32 - rem);
            hex[words - 1 - i] = r.toString(16).padStart(8, "0");
        }
        return __norm(BigInt("0x" + hex.join("")));
    }
    getrandbits(k) {
        [k] = __rb("getrandbits", "(k, /)", arguments, 1, 1);
        return __pyFnCall(__pyExcHost(this._bits), this, __kbits(k));
    }
    /** _randbelow_with_getrandbits: a uniform int in [0, n), n > 0. */
    _randbelow(n) {
        // the one-word arm (n < 2**32, every list index / small range): k =
        // bit_length(n) bits are the top bits of ONE draw, i.e. `>>> clz32(n)`
        // — the same words, in the same order, as the general arm below.
        if (typeof n === "number" && n < 4294967296) {
            const sh = Math.clz32(n);
            let r = __pyFnCall(__pyExcHost(this._genrand), this) >>> sh;
            while (r >= n) r = __pyFnCall(__pyExcHost(this._genrand), this) >>> sh;
            return r;
        }
        const k = __bitlen(n);
        let r = __pyFnCall(__pyExcHost(this._bits), this, k);
        while (r >= n) r = __pyFnCall(__pyExcHost(this._bits), this, k);
        return r;
    }
    randbytes(n) {
        [n] = __rb("randbytes", "(n)", arguments, 1, 1);
        const len = __kbits(__imul(__pyAsIndexInt(n), 8)) / 8;
        const k = len * 8;
        const words = len === 0 ? 0 : Math.floor((k - 1) / 32) + 1;
        const out = new PyBytes(len);
        let rem = k;
        for (let i = 0; i < words; i++, rem -= 32) {
            let r = __pyFnCall(__pyExcHost(this._genrand), this);
            if (rem < 32) r >>>= (32 - rem);
            for (let b = 0; b < 4 && i * 4 + b < len; b++) out[i * 4 + b] = (r >>> (8 * b)) & 0xff;
        }
        return out;
    }

    // ---- state ----
    getstate() {
        const st = new Array(N + 1);
        for (let i = 0; i < N; i++) st[i] = this._mt[i] >>> 0;
        st[N] = this._mti;
        return __pyMarkTuple([3, __pyMarkTuple(st), this.gauss_next]);
    }
    setstate(state) {
        [state] = __rb("setstate", "(state)", arguments, 1, 1);
        const version = pyGetItem(state, 0);
        if (version !== 3 && version !== 2) {
            throw new ValueError(`state with version ${pyStr(version)} passed to Random.setstate() of version 3`);
        }
        const items = Array.isArray(state) ? state : [...state];
        if (items.length !== 3) {
            throw new ValueError(items.length > 3 ? `too many values to unpack (expected 3, got ${items.length})`
                : `not enough values to unpack (expected 3, got ${items.length})`);
        }
        let inner = items[1];
        if (!Array.isArray(inner) || !inner.__pytuple__) throw new TypeError_("state vector must be a tuple");
        if (version === 2) {
            // tuple(x % (2 ** 32) for x in internalstate)
            // (a new tuple allocated here, filled as `Array.prototype.map` would, without its species constructor)
            const n = inner.length, t = new Array(n);
            for (let k = 0; k < n; k++) if (k in inner) t[k] = pyMod(inner[k], 4294967296);
            inner = __pyMarkTuple(t);
        }
        if (inner.length !== N + 1) throw new ValueError("state vector is the wrong size");
        const mt = new Int32Array(N);
        for (let i = 0; i < N; i++) {
            const x = inner[i];
            if (!__isInt(x)) throw new TypeError_("an integer is required");
            const v = __big(x);
            if (v < 0n) throw new OverflowError("can't convert negative value to unsigned int");
            if (v > 0xffffffffn) throw new OverflowError("Python int too large to convert to C unsigned long");
            mt[i] = Number(v) | 0;
        }
        const idx = inner[N];
        if (!__isInt(idx) || __big(idx) < 0n || __big(idx) > BigInt(N)) throw new ValueError("invalid state");
        this._mt = mt;
        this._mti = Number(idx);
        this.gauss_next = items[2] === undefined ? null : items[2];
        return null;
    }

    // ---- integers / selection (exact) ----
    randrange(start, stop, step) {
        const nargs = arguments.length;
        [start, stop, step] = __rb("randrange", "(start, stop=None, step=1)", arguments, 1, 3);
        const stepGiven = step !== undefined && !(nargs >= 3 && step === 1);
        if (stop === undefined) stop = null;
        if (step === undefined) step = 1;
        const istart = __index(start);
        if (stop === null) {
            if (stepGiven && !(typeof step === "number" && step === 1)) throw new TypeError_("Missing a non-None stop argument");
            if (istart > 0) return __pyFnCall(__pyExcHost(this._randbelow), this, istart);
            throw new ValueError("empty range for randrange()");
        }
        const istop = __index(stop);
        const width = __isub(istop, istart);
        const istep = __index(step);
        if (istep === 1) {
            if (width > 0) return __iadd(istart, __pyFnCall(__pyExcHost(this._randbelow), this, width));
            throw new ValueError(`empty range in randrange(${pyStr(start)}, ${pyStr(stop)})`);
        }
        let n;
        if (istep > 0) n = __ifloordiv(__iadd(width, __isub(istep, 1)), istep);
        else if (istep < 0) n = __ifloordiv(__iadd(width, __iadd(istep, 1)), istep);
        else throw new ValueError("zero step for randrange()");
        if (n <= 0) throw new ValueError(`empty range in randrange(${pyStr(start)}, ${pyStr(stop)}, ${pyStr(step)})`);
        return __iadd(istart, __imul(istep, __pyFnCall(__pyExcHost(this._randbelow), this, n)));
    }
    randint(a, b) {
        if (arguments.length !== 2 || __pyIsKw(b)) [a, b] = __pyBindSig("randint", "(a, b)", Array.from(arguments));
        // the Number arm: both ints are (safe) Numbers by the runtime's int
        // representation, so b - a + 1 is exact below 2**32 and a + r lies in
        // [a, b] (no promotion decision is made here).
        if (typeof a === "number" && typeof b === "number" && Number.isInteger(a) && Number.isInteger(b)) {
            const n = b - a + 1;
            if (n > 0 && n < 4294967296) return a + __pyFnCall(__pyExcHost(this._randbelow), this, n);
        }
        const ia = __index(a), ib = __index(b);
        if (ib < ia) throw new ValueError(`empty range in randint(${pyStr(ia)}, ${pyStr(ib)})`);
        return __iadd(ia, __pyFnCall(__pyExcHost(this._randbelow), this, __iadd(__isub(ib, ia), 1)));
    }
    choice(seq) {
        if (arguments.length !== 1 || __pyIsKw(seq)) [seq] = __pyBindSig("choice", "(seq)", Array.from(arguments));
        // list / tuple / range (never a dict view, which is not subscriptable)
        if (Array.isArray(seq) && seq[__PY_DICTVIEW] === undefined) {
            if (seq.length === 0) throw new IndexError("Cannot choose from an empty sequence");
            return seq[__pyFnCall(__pyExcHost(this._randbelow), this, seq.length)];
        }
        const n = pyLen(seq);
        if (!n) throw new IndexError("Cannot choose from an empty sequence");
        return pyGetItem(seq, __pyFnCall(__pyExcHost(this._randbelow), this, n));
    }
    shuffle(x) {
        if (arguments.length !== 1 || __pyIsKw(x)) [x] = __pyBindSig("shuffle", "(x)", Array.from(arguments));
        const n = Number(pyLen(x));
        if (Array.isArray(x) && !__pyImmutableSeq(x) && n < 4294967296) {
            // the one-word _randbelow(i + 1) inlined (same draws, same order)
            for (let i = n - 1; i > 0; i--) {
                const m = i + 1, sh = Math.clz32(m);
                let j = __pyFnCall(__pyExcHost(this._genrand), this) >>> sh;
                while (j >= m) j = __pyFnCall(__pyExcHost(this._genrand), this) >>> sh;
                const t = x[i]; x[i] = x[j]; x[j] = t;
            }
            return null;
        }
        for (let i = n - 1; i > 0; i--) {
            const j = __pyFnCall(__pyExcHost(this._randbelow), this, i + 1);
            const xi = pyGetItem(x, i), xj = pyGetItem(x, j);
            pySetItem(x, i, xj);
            pySetItem(x, j, xi);
        }
        return null;
    }
    sample(population, k, counts) {
        [population, k, counts] = __pyBindSig("sample", "(population, k, *, counts=None)", arguments);
        const isSeq = typeof population === "string" || population instanceof Uint8Array
            || (Array.isArray(population) && population[__PY_DICTVIEW] === undefined);
        if (!isSeq) throw new TypeError_("Population must be a sequence.  For dicts or sets, use sorted(d).");
        const n = Number(pyLen(population));
        if (counts !== undefined && counts !== null) {
            const cum = [];
            let acc;
            for (const c of pySeq(counts)) { acc = acc === undefined ? c : pyAdd(acc, c); cum.push(acc); }
            if (cum.length !== n) throw new ValueError("The number of counts does not match the population");
            const total = cum.length > 0 ? cum.pop() : 0;
            if (!__isInt(total)) throw new TypeError_("Counts must be integers");
            if (total < 0) throw new ValueError("Counts must be non-negative");
            const selections = __pyFnCall(__pyExcHost(this.sample), this, pyRange(total), __pyMarkKw({ k }));
            const pick = (s) => pyGetItem(population, __bisectRight(cum, s, 0, cum.length));
            // a list made here when `self.sample` gave a list of ours; another value's own `map` gives the result
            if (__PY_STAMP_random.has(selections)) {
                // (filled as `Array.prototype.map` would: the length read once, each present index read live; the new
                // list is allocated here, never through the species constructor of `selections`)
                const n = selections.length, out = new Array(n);
                for (let k = 0; k < n; k++) if (k in selections) out[k] = pick(selections[k]);
                return __PY_STAMP_random.fresh(out);
            }
            return __pyFnCall(__pyExcHost(selections.map), selections, pick);
        }
        k = __pyUnbox(k); // 609c r1 S2: an int subclass instance is its value (CPython's `[None] * k`)
        if (!(0 <= k && k <= n)) throw new ValueError("Sample larger than population or is negative");
        if (!__isInt(k)) throw new TypeError_(`can't multiply sequence by non-int of type '${__pyTypeName(k)}'`);
        const kk = Number(k);
        const result = new Array(kk);
        let setsize = 21;
        if (kk > 5) setsize += 4 ** Math.ceil(__crLog(kk * 3) / __crLog(4));
        if (n <= setsize) {
            const pool = (($r) => __pyFnCall(__pyExcHost($r.slice), $r))(pySeq(population));
            for (let i = 0; i < kk; i++) {
                const j = __pyFnCall(__pyExcHost(this._randbelow), this, n - i);
                result[i] = pool[j];
                pool[j] = pool[n - i - 1];
            }
        } else {
            const selected = new Set();
            for (let i = 0; i < kk; i++) {
                let j = __pyFnCall(__pyExcHost(this._randbelow), this, n);
                while (selected.has(j)) j = __pyFnCall(__pyExcHost(this._randbelow), this, n);
                selected.add(j);
                result[i] = pyGetItem(population, j);
            }
        }
        return __PY_STAMP_random.own(result);
    }
    choices(population, weights, cum_weights, k) {
        [population, weights, cum_weights, k] = __pyBindSig("choices",
            "(population, weights=None, *, cum_weights=None, k=1)", arguments);
        if (weights === undefined) weights = null;
        if (cum_weights === undefined) cum_weights = null;
        if (k === undefined) k = 1;
        const n = Number(pyLen(population));
        const reps = Math.max(0, Number(__pyAsIndexInt(k)));
        if (cum_weights === null) {
            if (weights === null) {
                const out = new Array(reps);
                for (let i = 0; i < reps; i++) out[i] = pyGetItem(population, Math.floor(__pyFnCall(__pyExcHost(this._random), this) * n));
                return __PY_STAMP_random.own(out);
            }
            try {
                cum_weights = [];
                let acc;
                for (const w of pySeq(weights)) { acc = acc === undefined ? w : pyAdd(acc, w); __pyFnCall(__pyExcHost(cum_weights.push), cum_weights, acc); }
            } catch (e) {
                if (__pyExcIs(e, TypeError_) && __isInt(weights)) {
                    throw new TypeError_(`The number of choices must be a keyword argument: k=${pyStr(weights)}`);
                }
                throw e;
            }
        } else if (weights !== null) {
            throw new TypeError_("Cannot specify both weights and cumulative weights");
        } else {
            cum_weights = pySeq(cum_weights);
        }
        if (cum_weights.length !== n) throw new ValueError("The number of weights does not match the population");
        // 609a r1 B2: `cum_weights[-1] + 0.0` through the operators authority
        // (a str weight is CPython's TypeError, never a NaN total)
        const total = __a(cum_weights[cum_weights.length - 1], F0);
        if (__le(total, F0)) throw new ValueError("Total of weights must be greater than zero");
        if (!Number.isFinite(__mf(total))) throw new ValueError("Total of weights must be finite");
        const hi = n - 1;
        const out = new Array(reps);
        for (let i = 0; i < reps; i++) {
            out[i] = pyGetItem(population, __bisectRight(cum_weights, __m(__fl(__pyFnCall(__pyExcHost(this._random), this)), total), 0, hi));
        }
        return __PY_STAMP_random.own(out);
    }

    // ---- real-valued distributions ----
    // 609a r1 B2: every expression that touches a PARAMETER evaluates through
    // the operators authority (`__a`/`__s`/`__m`/`__d`/`__pw`/`__lt`/..., a
    // plain-Number fast arm, else pyAdd/pySub/...), in CPython's evaluation
    // order: a non-number argument raises CPython's TypeError at the same point
    // of the stream (before the draw in `uniform`, after it in `triangular` /
    // `gauss` / ...), and a Fraction / Decimal / huge int gets Python's
    // arithmetic, never a `Number()` coercion (nan, and a shifted stream).
    uniform(a, b) {
        if (arguments.length !== 2 || __pyIsKw(b)) [a, b] = __pyBindSig("uniform", "(a, b)", Array.from(arguments));
        if (typeof a === "number" && typeof b === "number") return __pyF(a + (b - a) * __pyFnCall(__pyExcHost(this._random), this));
        // a + (b - a) * self.random(): the subtraction precedes the draw
        const d = __s(b, a);
        return __res(__a(a, __m(d, __fl(__pyFnCall(__pyExcHost(this._random), this)))));
    }
    triangular(low, high, mode) {
        [low, high, mode] = __rb("triangular", "(low=0.0, high=1.0, mode=None)", arguments, 0, 3);
        if (low === undefined) low = F0;
        if (high === undefined) high = F1;
        let u = __pyFnCall(__pyExcHost(this._random), this);
        let c;
        if (mode === undefined || mode === null) c = 0.5;
        else {
            try {
                c = __d(__s(mode, low), __s(high, low));
            } catch (e) {
                if (__pyExcIs(e, ZeroDivisionError)) return low;
                throw e;
            }
        }
        if (__gt(u, c)) { u = 1.0 - u; c = __s(F1, c); const t = low; low = high; high = t; }
        return __res(__a(low, __m(__s(high, low), __fl(Math.sqrt(__mf(__m(u, c)))))));
    }
    normalvariate(mu, sigma) {
        [mu, sigma] = __rb("normalvariate", "(mu=0.0, sigma=1.0)", arguments, 0, 2);
        if (mu === undefined) mu = F0;
        if (sigma === undefined) sigma = F1;
        let z;
        for (;;) {
            const u1 = __pyFnCall(__pyExcHost(this._random), this);
            const u2 = 1.0 - __pyFnCall(__pyExcHost(this._random), this);
            z = NV_MAGICCONST * (u1 - 0.5) / u2;
            const zz = z * z / 4.0;
            if (zz <= -__crLog(u2)) break;
        }
        return __res(__a(mu, __m(__fl(z), sigma)));
    }
    gauss(mu, sigma) {
        [mu, sigma] = __rb("gauss", "(mu=0.0, sigma=1.0)", arguments, 0, 2);
        if (mu === undefined) mu = F0;
        if (sigma === undefined) sigma = F1;
        let z = this.gauss_next;
        this.gauss_next = null;
        if (z === null) {
            const x2pi = __pyFnCall(__pyExcHost(this._random), this) * TWOPI;
            const g2rad = Math.sqrt(-2.0 * __crLog(1.0 - __pyFnCall(__pyExcHost(this._random), this)));
            z = __crCos(x2pi) * g2rad;
            this.gauss_next = __pyF(__crSin(x2pi) * g2rad);
        }
        return __res(__a(mu, __m(__fl(z), sigma)));
    }
    lognormvariate(mu, sigma) {
        [mu, sigma] = __rb("lognormvariate", "(mu, sigma)", arguments, 2, 2);
        return __pyF(__crExp(__mf(__pyFnCall(__pyExcHost(this.normalvariate), this, mu, sigma))));
    }
    expovariate(lambd) {
        [lambd] = __rb("expovariate", "(lambd=1.0)", arguments, 0, 1);
        if (lambd === undefined) lambd = F1;
        return __res(__d(__fl(-__crLog(1.0 - __pyFnCall(__pyExcHost(this._random), this))), lambd));
    }
    vonmisesvariate(mu, kappa) {
        [mu, kappa] = __rb("vonmisesvariate", "(mu, kappa)", arguments, 2, 2);
        if (__le(kappa, 1e-6)) return __pyF(TWOPI * __pyFnCall(__pyExcHost(this._random), this));
        const s = __d(0.5, kappa);
        const r = __a(s, __fl(Math.sqrt(__mf(__a(F1, __m(s, s))))));
        let z;
        for (;;) {
            const u1 = __pyFnCall(__pyExcHost(this._random), this);
            z = __crCos(Math.PI * u1);
            const d = __d(z, __a(r, z));
            const u2 = __pyFnCall(__pyExcHost(this._random), this);
            if (__lt(u2, __s(F1, __m(d, d))) || __le(u2, __m(__s(F1, d), __fl(__crExp(__mf(d)))))) break;
        }
        const q = __d(F1, r);
        const f = __d(__a(q, z), __a(F1, __m(q, z)));
        const u3 = __pyFnCall(__pyExcHost(this._random), this);
        const theta = u3 > 0.5 ? __modTwoPi(__a(mu, __fl(__crAcos(__mf(f))))) : __modTwoPi(__s(mu, __fl(__crAcos(__mf(f)))));
        return __res(theta);
    }
    gammavariate(alpha, beta) {
        [alpha, beta] = __rb("gammavariate", "(alpha, beta)", arguments, 2, 2);
        if (__le(alpha, F0) || __le(beta, F0)) throw new ValueError("gammavariate: alpha and beta must be > 0.0");
        if (__gt(alpha, F1)) {
            const ainv = Math.sqrt(__mf(__s(__m(F2, alpha), F1)));
            const bbb = __s(alpha, LOG4);
            const ccc = __a(alpha, ainv);
            for (;;) {
                const u1 = __pyFnCall(__pyExcHost(this._random), this);
                if (!(1e-7 < u1 && u1 < 0.9999999)) continue;
                const u2 = 1.0 - __pyFnCall(__pyExcHost(this._random), this);
                const v = __crLog(u1 / (1.0 - u1)) / ainv;
                const x = __m(alpha, __fl(__crExp(v)));
                const z = u1 * u1 * u2;
                const r = __s(__a(bbb, __m(ccc, v)), x);
                if (__ge(__s(__a(r, SG_MAGICCONST), __fl(4.5 * z)), F0) || __ge(r, __crLog(z))) return __res(__m(x, beta));
            }
        } else if (__eq(alpha, F1)) {
            return __res(__m(__fl(-__crLog(1.0 - __pyFnCall(__pyExcHost(this._random), this))), beta));
        }
        let x;
        for (;;) {
            const u = __pyFnCall(__pyExcHost(this._random), this);
            const b = __d(__a(Math.E, alpha), Math.E);
            const p = __m(b, u);
            if (__le(p, F1)) x = __pw(p, __d(F1, alpha));
            else x = __fl(-__crLog(__mf(__d(__s(b, p), alpha))));
            const u1 = __pyFnCall(__pyExcHost(this._random), this);
            if (__gt(p, F1)) {
                if (__le(u1, __pw(x, __s(alpha, F1)))) break;
            } else if (__le(u1, __crExp(-__mf(x)))) break;
        }
        return __res(__m(x, beta));
    }
    betavariate(alpha, beta) {
        [alpha, beta] = __rb("betavariate", "(alpha, beta)", arguments, 2, 2);
        const y = __pyFnCall(__pyExcHost(this.gammavariate), this, alpha, F1);
        if (pyBool(y)) return __res(__d(y, __a(y, __pyFnCall(__pyExcHost(this.gammavariate), this, beta, F1))));
        return __pyF(0.0);
    }
    paretovariate(alpha) {
        [alpha] = __rb("paretovariate", "(alpha)", arguments, 1, 1);
        const u = 1.0 - __pyFnCall(__pyExcHost(this._random), this);
        return __res(__pw(u, __d(FM1, alpha)));
    }
    weibullvariate(alpha, beta) {
        [alpha, beta] = __rb("weibullvariate", "(alpha, beta)", arguments, 2, 2);
        const u = 1.0 - __pyFnCall(__pyExcHost(this._random), this);
        return __res(__m(alpha, __pw(__fl(-__crLog(u)), __d(F1, beta))));
    }
    binomialvariate(n, p) {
        [n, p] = __rb("binomialvariate", "(n=1, p=0.5)", arguments, 0, 2);
        if (n === undefined) n = 1;
        if (p === undefined) p = 0.5;
        if (__lt(n, 0)) throw new ValueError("n must be non-negative");
        if (__le(p, F0) || __ge(p, F1)) {
            if (__eq(p, F0)) return 0;
            if (__eq(p, F1)) return n;
            throw new ValueError("p must be in the range 0.0 <= p <= 1.0");
        }
        if (__eq(n, 1)) return __lt(__pyFnCall(__pyExcHost(this._random), this), p) ? 1 : 0;
        // `n - self.binomialvariate(n, 1.0 - p)`: Python subtraction (PyNumber_Subtract), whose result
        // type follows `n` (a float `n` gives a float, `-0.0 - 0` is -0.0); never the float-context `__s`.
        if (__gt(p, 0.5)) return pySub(n, __pyFnCall(__pyExcHost(this.binomialvariate), this, n, __s(F1, p)));
        if (__lt(__m(n, p), F10)) {
            let x = 0, y = 0;
            const c = __crLog2(__mf(__s(F1, p)));
            if (!c) return x;
            for (;;) {
                const r = __pyFnCall(__pyExcHost(this._random), this);
                if (r === 0) continue; // log2(0.0) is a ValueError in CPython: retried
                y = __iadd(y, Math.floor(__crLog2(r) / c) + 1);
                if (__gt(y, n)) return x;
                x += 1;
            }
        }
        // BTRS: `assert n*p >= 10.0 and p <= 0.5` (Lib/random.py): a NaN p passes every range test above and
        // is stopped here, never an endless rejection loop.
        if (!(__ge(__m(n, p), F10) && __le(p, 0.5))) throw new AssertionError();
        const nf = __mf(n), pp = __mf(p);
        let setupComplete = false;
        const spq = Math.sqrt(nf * pp * (1.0 - pp));
        const b = 1.15 + 2.53 * spq;
        const a = -0.0873 + 0.0248 * b + 0.01 * pp;
        const c = nf * pp + 0.5;
        const vr = 0.92 - 4.2 / b;
        let alpha, lpq, m, h;
        for (;;) {
            let u = __pyFnCall(__pyExcHost(this._random), this);
            u -= 0.5;
            const us = 0.5 - Math.abs(u);
            if (us === 0) continue; // ZeroDivisionError in CPython: retried
            const k = Math.floor((2.0 * a / us + b) * u + c);
            if (k < 0 || __gt(k, n)) continue;
            let v = __pyFnCall(__pyExcHost(this._random), this);
            if (us >= 0.07 && v <= vr) return k;
            if (!setupComplete) {
                alpha = (2.83 + 5.1 / b) * spq;
                lpq = __crLog(pp / (1.0 - pp));
                m = Math.floor((nf + 1) * pp);
                h = __mLgamma(m + 1) + __mLgamma(nf - m + 1);
                setupComplete = true;
            }
            v *= alpha / (a / (us * us) + b);
            if (__crLog(v) <= h - __mLgamma(k + 1) - __mLgamma(nf - k + 1) + (k - m) * lpq) return k;
        }
    }
}

// ---- the parameter arithmetic authority (609a r1 B2) -------------------------
// Each op takes a plain-Number arm (both operands a JS number or a boxed float)
// and otherwise defers to pyAdd / pySub / pyMul / pyDiv / pyPow / pyMod / the
// comparison authority, which raise CPython's TypeError for a non-number and
// keep Python's numeric tower for Fraction / Decimal / huge ints.
// FLOAT CONTEXT ONLY: the plain-Number arm computes the C double CPython's float
// expression computes and TYPES it a Python float (`__pyF`: a double past 2**53, or a
// zero of either sign, is integer-valued and would otherwise read as an int when it
// meets a big-int / Fraction parameter in the next pyAdd / pyMul). An internal double
// that enters these helpers directly (a JS math result, `self.random()`) is typed the
// same way at the call (`__fl`). Where CPython's result type follows the operands
// (`n - k` with an int or a float `n`), call the operator authority (pySub) instead.
// The stdlib exit gate (numeric_exit.test.mjs) fails on an unboxed -0 at the call shapes it walks.
function __nv(x) {
    if (typeof x === "number") return x;
    if (x !== null && typeof x === "object" && x.__pyfloat__ === true) return __pyFnCall(__pyExcHost(x.valueOf), x);
    return undefined;
}
function __a(x, y) { const p = __nv(x), q = __nv(y); return p !== undefined && q !== undefined ? __pyF(p + q) : pyAdd(x, y); }
function __s(x, y) { const p = __nv(x), q = __nv(y); return p !== undefined && q !== undefined ? __pyF(p - q) : pySub(x, y); }
function __m(x, y) { const p = __nv(x), q = __nv(y); return p !== undefined && q !== undefined ? __pyF(p * q) : pyMul(x, y); }
function __d(x, y) { const p = __nv(x), q = __nv(y); return p !== undefined && q !== undefined && q !== 0 ? __pyF(p / q) : pyDiv(x, y); }
/** An internal C double of a float expression (a JS math result, `self.random()`): a Python float. */
function __fl(v) { return __pyF(v); }
// #pypow-specials: the plain-Number arm is CPython float_pow too (THE authority; a positive base
// never reaches the zero / negative-base arms, so only 1 ** nan / 1 ** inf and a finite overflow differ
// from the JS operator).
function __pw(x, y) { const p = __nv(x), q = __nv(y); return p !== undefined && q !== undefined && p > 0 ? __pyF(__pyFloatPow(p, q, __pwFail)) : pyPow(x, y); }
function __pwFail() { throw new OverflowError("(34, 'Result too large')"); }
// `x % TWOPI` (vonmisesvariate's `(mu +- _acos(f)) % TWOPI`): Objects/floatobject.c float_mod for the positive
// divisor TWOPI (fmod, then the divisor's sign: a negative remainder + TWOPI, a zero +0.0); an `x` that is not a
// Python float (a user class's `__add__` / `__sub__` result) takes Python's `%`.
function __modTwoPi(x) {
    const p = __nv(x);
    if (p === undefined) return pyMod(x, TWOPI);
    const v = p % TWOPI;
    return __pyF(v === 0 ? 0 : v < 0 ? v + TWOPI : v);
}
function __lt(x, y) { const p = __nv(x), q = __nv(y); return p !== undefined && q !== undefined ? p < q : pyLt(x, y); }
function __le(x, y) { const p = __nv(x), q = __nv(y); return p !== undefined && q !== undefined ? p <= q : pyLe(x, y); }
function __gt(x, y) { const p = __nv(x), q = __nv(y); return p !== undefined && q !== undefined ? p > q : pyGt(x, y); }
function __ge(x, y) { const p = __nv(x), q = __nv(y); return p !== undefined && q !== undefined ? p >= q : pyGe(x, y); }
function __eq(x, y) { const p = __nv(x), q = __nv(y); return p !== undefined && q !== undefined ? p === q : pyEq(x, y); }
/** The argument of a math-module function (`math.sqrt(x)`): a real number. */
// J2a r4: THE math-argument conversion (runtime.js __pyAsDouble, CPython's PyFloat_AsDouble -- the
// `__float__` / `__index__` slots, a float subclass's stored value, an int past the double range is
// OverflowError), with the plain Number as the fast path; no local copy of the protocol.
function __mf(x) {
    return typeof x === "number" ? x : __pyAsDouble(x);
}
// The integer-valued FLOAT constants of Lib/random.py, boxed (a Python float,
// so an error message names float); the fast arms read their Number.
const F0 = __pyF(0.0), F1 = __pyF(1.0), F2 = __pyF(2.0), F10 = __pyF(10.0), FM1 = __pyF(-1.0);
/** A distribution's result: a JS number leaves as a Python float (__pyF);
 *  anything the operators produced (a boxed float, a Fraction / Decimal arm)
 *  leaves as is. */
function __res(v) { return typeof v === "number" ? __pyF(v) : v; }

/** bisect.bisect_right over Python values (THE comparison authority). */
function __bisectRight(a, x, lo, hi) {
    while (lo < hi) {
        const mid = (lo + hi) >> 1;
        if (pyLt(x, a[mid])) hi = mid;
        else lo = mid + 1;
    }
    return lo;
}

// The module-level shared instance behind random()/seed()/randint()/...
// (CPython's hidden `_inst = Random()`, seeded from entropy).
const __inst = new Random();

// The module functions ARE the hidden instance's methods (CPython binds
// `seed = _inst.seed`, ...): each forwards its exact arguments, so keyword
// binding, defaults and errors are the method's.
export function seed() { return __inst.seed(...arguments); }
export function random() { return arguments.length === 0 ? __pyF(__inst._random()) : __inst.random(...arguments); }
export function getrandbits() { return __inst.getrandbits(...arguments); }
export function randbytes() { return __inst.randbytes(...arguments); }
export function getstate() { return __inst.getstate(...arguments); }
export function setstate() { return __inst.setstate(...arguments); }
export function randrange() { return __inst.randrange(...arguments); }
export function randint(a, b) { return arguments.length === 2 ? __inst.randint(a, b) : __inst.randint(...arguments); }
export function choice(seq) { return arguments.length === 1 ? __inst.choice(seq) : __inst.choice(...arguments); }
export function shuffle(x) { return arguments.length === 1 ? __inst.shuffle(x) : __inst.shuffle(...arguments); }
export function sample() { return __inst.sample(...arguments); }
export function choices() { return __inst.choices(...arguments); }
export function uniform(a, b) { return arguments.length === 2 ? __inst.uniform(a, b) : __inst.uniform(...arguments); }
export function triangular() { return __inst.triangular(...arguments); }
export function normalvariate() { return __inst.normalvariate(...arguments); }
export function lognormvariate() { return __inst.lognormvariate(...arguments); }
export function expovariate() { return __inst.expovariate(...arguments); }
export function vonmisesvariate() { return __inst.vonmisesvariate(...arguments); }
export function gammavariate() { return __inst.gammavariate(...arguments); }
export function gauss() { return __inst.gauss(...arguments); }
export function betavariate() { return __inst.betavariate(...arguments); }
export function binomialvariate() { return __inst.binomialvariate(...arguments); }
export function paretovariate() { return __inst.paretovariate(...arguments); }
export function weibullvariate() { return __inst.weibullvariate(...arguments); }

// #490/#513 (R1.8): stamp every export — and its exported classes' methods —
// with its CPython signature: keywords bind through the ONE binder at the
// call (a keyword-only signature hands the callee the marked carrier, which
// the method's own `__rb` / `__pyBindSig` prologue binds).
import * as __pyStdlibSelf from "./random.js";
import {
    __pyExcIs, __pyStdlibStamp, __pyBindSig, __pyIsKw, __pyMarkKw, NotImplementedError, TypeError as TypeError_, ValueError, AssertionError,
    IndexError, OverflowError, ZeroDivisionError, MemoryError, __pyImmutableSeq, __pyTypeName, __pyMarkTuple,
    __pyBytesKind, pyLen, pyGetItem, pySetItem, pySeq, pyRange, pyHash, pyStrEncode, __PY_DICTVIEW, __pyIntBitLength, __pyUnbox, __pyAsDouble } from "../runtime.js";
const __SIGS = {
    "seed": "(a=None, version=2)",
    "random": "()",
    "getrandbits": "(k, /)",
    "randbytes": "(n)",
    "getstate": "()",
    "setstate": "(state)",
    "randrange": "(start, stop=None, step=1)",
    "randint": "(a, b)",
    "choice": "(seq)",
    "shuffle": "(x)",
    "sample": "(population, k, *, counts=None)",
    "choices": "(population, weights=None, *, cum_weights=None, k=1)",
    "uniform": "(a, b)",
    "triangular": "(low=0.0, high=1.0, mode=None)",
    "normalvariate": "(mu=0.0, sigma=1.0)",
    "lognormvariate": "(mu, sigma)",
    "expovariate": "(lambd=1.0)",
    "vonmisesvariate": "(mu, kappa)",
    "gammavariate": "(alpha, beta)",
    "gauss": "(mu=0.0, sigma=1.0)",
    "betavariate": "(alpha, beta)",
    "binomialvariate": "(n=1, p=0.5)",
    "paretovariate": "(alpha)",
    "weibullvariate": "(alpha, beta)",
};
__pyStdlibStamp("random", __pyStdlibSelf, {
    ...__SIGS,
    "Random": "(x=None)",
    ...Object.fromEntries(Object.entries(__SIGS).map(([k, v]) => [`Random.${k}`, v])),
}, []);

//# sourceMappingURL=random.js.map
