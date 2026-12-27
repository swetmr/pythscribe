// @@HEADER@@
//
// ucd.js -- the JS runtime's Unicode tables and the string operations over them (spec
// 25-09-26-lib-full-unicode-strings, requirements R-U-L1). ONE transliteration of tools/ucd/ucd_ref.py: the same blob,
// the same 3-level lookup, the same per-operation rules of requirements section 3 (CPython's implementation, not the
// Unicode Standard's wording where the two differ). Every Python-semantic site of the runtime reads Unicode data HERE
// and nowhere else (no host toLowerCase/\p{...}/normalize/trim on a non-ASCII string; validation V-U6).
//
// The ASCII fast path (R-U-L3, R-U-F4): a string that is all ASCII never decodes the tables. Each fast-path helper
// takes the STRING and runs __isAscii on it itself (R-U-W4 (d): no stored flag), and the ASCII per-cp words below are
// the first block of the same tables (the generator emits them from the blob; V-U12 asserts equality).
//
// Every declaration is at column 0: the compiler's inline `pyths run` path slices this file by column-0
// declarations and pulls dependencies by identifier (crates/pyths_codegen_js/src/emit.rs, R-U-L5).
import { __pyExcHost, __pyFnCall } from "./runtime.js"; // THE Python-call authority

export const UCD_PIN = Object.freeze(/*@UCD_PIN@*/);

// blob bytes [0, NORM offset): header + directory + PROPS + CASE + CASEFIX (base64; decoded on first non-ASCII use)
const __UCD_B64 = "/*@UCD_B64@*/";

// the PROPS word of each ASCII cp (the first block of the PROPS table)
const __UCD_ASCII = [/*@UCD_ASCII@*/];

// JS character-class SOURCES generated from PROPS (requirements 3.4e rule 2, R-U-L1 __ucdClass): exactly the cps
// with the bit, as `\u{...}` ranges usable inside `[...]` with the `u` flag.
const __UCD_CLASS_SPACE = "/*@CLASS_SPACE@*/";
const __UCD_CLASS_DECIMAL = "/*@CLASS_DECIMAL@*/";
const __UCD_CLASS_LINEBREAK = "/*@CLASS_LINEBREAK@*/";

// PROPS flag bits (tools/ucd/ucd_ref.py FLAGS, same order)
const __UB_ALPHA = 1 << 0;
const __UB_DECIMAL = 1 << 1;
const __UB_DIGIT = 1 << 2;
const __UB_NUMERIC = 1 << 3;
const __UB_SPACE = 1 << 4;
const __UB_LOWER = 1 << 5;
const __UB_UPPER = 1 << 6;
const __UB_TITLE = 1 << 7;
const __UB_CASED = 1 << 8;
const __UB_CASE_IGNORABLE = 1 << 9;
const __UB_PRINTABLE = 1 << 10;
const __UB_IDENT_START = 1 << 11;
const __UB_IDENT_CONTINUE = 1 << 12;
const __UB_LINEBREAK = 1 << 13;
const __UB_ALNUM = __UB_ALPHA | __UB_DECIMAL | __UB_DIGIT | __UB_NUMERIC;

let __ucdT = null;

function __ucdTrie(u8, off) {
    // tools/ucd/ucd_ref.py Trie: u8 s1, u8 s2, u8 wt, u8 wm, u8 wl, 3 x u8 0, u32 nt, u32 nm, u32 nl, then
    // top[nt] pad4, mid[nm] pad4, leaf[nl] pad4
    const dv = new DataView(u8.buffer, u8.byteOffset, u8.byteLength);
    const s1 = u8[off], s2 = u8[off + 1], wt = u8[off + 2], wm = u8[off + 3], wl = u8[off + 4];
    const nt = dv.getUint32(off + 8, true), nm = dv.getUint32(off + 12, true), nl = dv.getUint32(off + 16, true);
    if (nt !== 0x110000 >> (s1 + s2)) throw new Error(`ucd.js: trie at ${off}: top size ${nt}`);
    const view = (p, n, w) => w === 1 ? new Uint8Array(u8.buffer, u8.byteOffset + p, n)
        : w === 2 ? new Uint16Array(u8.buffer, u8.byteOffset + p, n) : new Uint32Array(u8.buffer, u8.byteOffset + p, n);
    let p = off + 20;
    const top = view(p, nt, wt);
    p = (p + nt * wt + 3) & ~3;
    const mid = view(p, nm, wm);
    p = (p + nm * wm + 3) & ~3;
    const leaf = view(p, nl, wl);
    p = (p + nl * wl + 3) & ~3;
    return { top, mid, leaf, s1, s2, s12: s1 + s2, m1: (1 << s1) - 1, m2: (1 << s2) - 1, end: p };
}

function __ucdTrieGet(t, cp) {
    return t.leaf[(t.mid[(t.top[cp >> t.s12] << t.s2) | ((cp >> t.s1) & t.m2)] << t.s1) | (cp & t.m1)];
}

function __ucdB64(b64) {
    const bin = atob(b64);
    const out = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
    return out;
}

function __ucdLoad() {
    if (new Uint8Array(new Uint16Array([1]).buffer)[0] !== 1) throw new Error("ucd.js: a big-endian host is not supported");
    const u8 = __ucdB64(__UCD_B64);
    const dv = new DataView(u8.buffer);
    const magic = String.fromCharCode(...__pyFnCall(__pyExcHost(u8.subarray), u8, 0, 5));
    if (magic !== "PYUCD" || u8[6] !== 1) throw new Error("ucd.js: bad table magic / format version");
    const n = dv.getUint32(8, true);
    const dir = new Map();          // the blob directory (internal decoder state, never a Python dict)
    for (let i = 0; i < n; i++) {
        const e = 12 + 16 * i;
        let name = "";
        for (let k = 0; k < 8 && u8[e + k]; k++) name += String.fromCharCode(u8[e + k]);
        dir.set(name, [dv.getUint32(e + 8, true), dv.getUint32(e + 12, true)]);
    }
    // PROPS
    const props = __ucdTrie(u8, dir.get("PROPS")[0]);
    const np = dv.getUint32(props.end, true);
    const words = new Uint32Array(u8.buffer, props.end + 4, np);
    // CASE
    const ct = __ucdTrie(u8, dir.get("CASE")[0]);
    const nc = dv.getUint32(ct.end, true);
    const fields = new Uint32Array(u8.buffer, ct.end + 4, nc * 4);
    const pp = ct.end + 4 + nc * 16;
    const npool = dv.getUint32(pp, true);
    const pool = new Uint32Array(u8.buffer, pp + 4, npool);
    // CASEFIX
    const casefix = new Map();
    let q = dir.get("CASEFIX")[0];
    const nrows = dv.getUint32(q, true);
    q += 4;
    for (let i = 0; i < nrows; i++) {
        const cp = dv.getUint32(q, true), k = dv.getUint32(q + 4, true);
        const row = [];
        for (let j = 0; j < k; j++) row.push(dv.getUint32(q + 8 + 4 * j, true));
        casefix.set(cp, row);
        q += 8 + 4 * k;
    }
    __ucdT = { props, words, ct, fields, pool, casefix };
    return __ucdT;
}

// ------------------------------------------------------------------ the per-cp lookups
export function __ucdProps(cp) {
    if (cp < 0x80) return __UCD_ASCII[cp];
    const t = __ucdT || __ucdLoad();
    return t.words[__ucdTrieGet(t.props, cp)];
}

export function __ucdIsspace(cp) {
    return (__ucdProps(cp) & __UB_SPACE) !== 0;
}

/** Py_UNICODE_TODECIMAL: the decimal value of `cp`, or -1. */
export function __ucdDecimal(cp) {
    return ((__ucdProps(cp) >>> 14) & 0xF) - 1;
}

export function __ucdPrintable(cp) {
    return (__ucdProps(cp) & __UB_PRINTABLE) !== 0;
}

// CASE field kinds: 0 lower, 1 upper, 2 title, 3 fold
function __ucdCaseField(cp, kind) {
    const t = __ucdT || __ucdLoad();
    return t.fields[__ucdTrieGet(t.ct, cp) * 4 + kind];
}

/** The full case mapping of ONE cp (kind 0 lower, 1 upper, 2 title, 3 fold), appended to `out` (an array of cps). */
function __ucdCaseInto(cp, kind, out) {
    if (cp < 0x80) {
        // the ASCII block of the CASE table, read through the ASCII PROPS bits (V-U12 asserts the equality)
        const w = __UCD_ASCII[cp];
        if (kind === 0 || kind === 3) out.push(w & __UB_UPPER ? cp + 0x20 : cp);
        else out.push(w & __UB_LOWER ? cp - 0x20 : cp);
        return;
    }
    const f = __ucdCaseField(cp, kind);
    if (f >>> 30 === 0) {
        out.push(cp + (f & 0x3FFFFF) - 0x200000);
        return;
    }
    const t = __ucdT;
    const off = f & 0x3FFFFF;
    const n = t.pool[off];
    for (let i = 1; i <= n; i++) out.push(t.pool[off + i]);
}

/** The FIRST cp of the full mapping, without allocating (kind 0 lower, 1 upper, 2 title). */
function __ucdSimple(cp, kind) {
    if (cp < 0x80) {
        const w = __UCD_ASCII[cp];
        return kind === 0 ? (w & __UB_UPPER ? cp + 0x20 : cp) : (w & __UB_LOWER ? cp - 0x20 : cp);
    }
    const f = __ucdCaseField(cp, kind);
    if (f >>> 30 === 0) return cp + (f & 0x3FFFFF) - 0x200000;
    return __ucdT.pool[(f & 0x3FFFFF) + 1];
}

// R-DEP-1 (the regex spec's exports): CPython's simple functions = the FIRST cp of the full mapping
export function __ucdSimpleLower(cp) { return __ucdSimple(cp, 0); }
export function __ucdSimpleUpper(cp) { return __ucdSimple(cp, 1); }
export function __ucdSimpleTitle(cp) { return __ucdSimple(cp, 2); }
/** sre's unicode_iscased (NOT the PROPS Cased bit): lower1(cp) != cp or upper1(cp) != cp. */
export function __ucdIsCased(cp) { return __ucdSimple(cp, 0) !== cp || __ucdSimple(cp, 1) !== cp; }
/** R-DEP-2: re._casefix._EXTRA_CASES of the pinned interpreter (an array of cps; empty when none). */
export function __ucdCasefix(cp) {
    const t = __ucdT || __ucdLoad();
    return __pyFnCall(__pyExcHost(t.casefix.get), t.casefix, cp) || [];
}

// ------------------------------------------------------------------ code points of a string
/** The code points of `s`; a lone surrogate is its own code point (as CPython stores it). */
function __ucdCps(s) {
    const out = [];
    for (let i = 0; i < s.length; i++) {
        const c = __pyFnCall(__pyExcHost(s.charCodeAt), s, i);
        if (c >= 0xD800 && c <= 0xDBFF && i + 1 < s.length) {
            const d = __pyFnCall(__pyExcHost(s.charCodeAt), s, i + 1);
            if (d >= 0xDC00 && d <= 0xDFFF) {
                out.push(((c - 0xD800) << 10) + (d - 0xDC00) + 0x10000);
                i++;
                continue;
            }
        }
        out.push(c);
    }
    return out;
}

function __ucdFromCps(cps) {
    let s = "";
    for (let i = 0; i < cps.length; i += 4096) s += String.fromCodePoint(...__pyFnCall(__pyExcHost(cps.slice), cps, i, i + 4096));
    return s;
}

// ------------------------------------------------------------------ the ASCII fast path (R-U-L3)
// The ASCII test is the per-call guard of every fast path, so it is tiered by length (measured, MU1 build notes):
// a branch-free OR of the units for a short string; for a longer one the host's native UTF-8 encoder, whose output is
// exactly one byte per unit iff every unit is < 0x80 (any other unit, a lone surrogate included, takes >= 2 bytes);
// past the scratch buffer a native regex scan. All three answer the same predicate.
const __UCD_ENC = typeof TextEncoder === "function" ? new TextEncoder() : null;
const __UCD_ENC_BUF = new Uint8Array(1 << 16);
const __UCD_NON_ASCII = /[^\x00-\x7f]/;
/** How many calls entered a full code-point / generic port arm that an ASCII or exact-type arm guards (T-NUM's
 * non-ASCII arm, case mapping, int text parsing, `bytes(...)`'s authority,
 * `len`'s generic tail). Read by the runtime's count tests: ASCII text and exact values never reach those arms. */
export const __PY_PORT_ENTRIES = { n: 0 };

export function __isAscii(s) {
    const n = s.length;
    if (n < 24 || __UCD_ENC === null) {
        // (a primitive string's own intrinsic: `__pyExcHost` answers a coroutine twin only, never for charCodeAt)
        let m = 0;
        if (typeof s === "string") for (let i = 0; i < n; i++) m |= s.charCodeAt(i);
        else for (let i = 0; i < n; i++) m |= __pyFnCall(__pyExcHost(s.charCodeAt), s, i);
        return m < 0x80;
    }
    if (n * 3 <= __UCD_ENC_BUF.length) return __UCD_ENC.encodeInto(s, __UCD_ENC_BUF).written === n;
    return !__UCD_NON_ASCII.test(s);
}

/** The one allowlisted host-casing call (R-U-L3, V-U6): the host lowercases a string THIS function has just proved
 * all-ASCII (ASCII casing is identical on every engine; V-U12 checks all 128 cps). `undefined` = not ASCII. */
export function __asciiLower(s) {
    return __isAscii(s) ? __pyFnCall(__pyExcHost(s.toLowerCase), s) : undefined;
}

export function __asciiUpper(s) {
    return __isAscii(s) ? __pyFnCall(__pyExcHost(s.toUpperCase), s) : undefined;
}

// ------------------------------------------------------------------ 3.1 predicates
function __ucdAll(s, bit, empty) {
    if (s.length === 0) return empty;
    for (let i = 0; i < s.length; i++) {
        let c = __pyFnCall(__pyExcHost(s.charCodeAt), s, i);
        if (c < 0x80) {
            if (!(__UCD_ASCII[c] & bit)) return false;
            continue;
        }
        if (c >= 0xD800 && c <= 0xDBFF && i + 1 < s.length) {
            const d = __pyFnCall(__pyExcHost(s.charCodeAt), s, i + 1);
            if (d >= 0xDC00 && d <= 0xDFFF) {
                c = ((c - 0xD800) << 10) + (d - 0xDC00) + 0x10000;
                i++;
            }
        }
        if (!(__ucdProps(c) & bit)) return false;
    }
    return true;
}

export function __ucdIsalpha(s) { return __ucdAll(s, __UB_ALPHA, false); }
export function __ucdIsdecimal(s) { return __ucdAll(s, __UB_DECIMAL, false); }
export function __ucdIsdigit(s) { return __ucdAll(s, __UB_DIGIT, false); }
export function __ucdIsnumeric(s) { return __ucdAll(s, __UB_NUMERIC, false); }
/** Py_UNICODE_ISALNUM per cp: alpha OR decimal OR digit OR numeric. */
export function __ucdIsalnum(s) { return __ucdAll(s, __UB_ALNUM, false); }
export function __ucdIsspaceStr(s) { return __ucdAll(s, __UB_SPACE, false); }
/** isprintable: the empty string is True. */
export function __ucdIsprintable(s) { return __ucdAll(s, __UB_PRINTABLE, true); }

export function __ucdIsupper(s) {
    const cps = __ucdCps(s);
    if (cps.length === 1) return (__ucdProps(cps[0]) & __UB_UPPER) !== 0;
    let cased = false;
    for (const c of cps) {
        const w = __ucdProps(c);
        if (w & (__UB_LOWER | __UB_TITLE)) return false;
        if (w & __UB_UPPER) cased = true;
    }
    return cased;
}

export function __ucdIslower(s) {
    const cps = __ucdCps(s);
    if (cps.length === 1) return (__ucdProps(cps[0]) & __UB_LOWER) !== 0;
    let cased = false;
    for (const c of cps) {
        const w = __ucdProps(c);
        if (w & (__UB_UPPER | __UB_TITLE)) return false;
        if (w & __UB_LOWER) cased = true;
    }
    return cased;
}

export function __ucdIstitle(s) {
    const cps = __ucdCps(s);
    if (cps.length === 1) return (__ucdProps(cps[0]) & (__UB_TITLE | __UB_UPPER)) !== 0;
    let cased = false, prev = false;
    for (const c of cps) {
        const w = __ucdProps(c);
        if (w & (__UB_UPPER | __UB_TITLE)) {
            if (prev) return false;
            prev = cased = true;
        } else if (w & __UB_LOWER) {
            if (!prev) return false;
            prev = cased = true;
        } else {
            prev = false;
        }
    }
    return cased;
}

/** PyUnicode_IsIdentifier: first cp XID_Start or `_`, the rest XID_Continue; no NFKC (requirements 3.1). */
export function __ucdIsidentifier(s) {
    const cps = __ucdCps(s);
    if (cps.length === 0) return false;
    if (!(__ucdProps(cps[0]) & __UB_IDENT_START)) return false;
    for (let i = 1; i < cps.length; i++) if (!(__ucdProps(cps[i]) & __UB_IDENT_CONTINUE)) return false;
    return true;
}

// ------------------------------------------------------------------ 3.2 casing
/** handle_capital_sigma: scan left skipping Case_Ignorable, must stop at a Cased cp; scan right skipping
 * Case_Ignorable, must reach the end or a non-Cased cp. */
function __ucdFinalSigma(cps, i) {
    let j = i - 1;
    while (j >= 0 && (__ucdProps(cps[j]) & __UB_CASE_IGNORABLE)) j--;
    let final = j >= 0 && (__ucdProps(cps[j]) & __UB_CASED) !== 0;
    if (final && i + 1 < cps.length) {
        j = i + 1;
        while (j < cps.length && (__ucdProps(cps[j]) & __UB_CASE_IGNORABLE)) j++;
        final = j === cps.length || !(__ucdProps(cps[j]) & __UB_CASED);
    }
    return final ? 0x3C2 : 0x3C3;
}

/** lower_ucs4 WITH the whole-string context (Final_Sigma for U+03A3). */
function __ucdLowerAt(cps, i, out) {
    const c = cps[i];
    if (c === 0x3A3) out.push(__ucdFinalSigma(cps, i));
    else __ucdCaseInto(c, 0, out);
}

export function __ucdLower(s) {
    const a = __asciiLower(s);
    if (a !== undefined) return a;
    __PY_PORT_ENTRIES.n++;
    const cps = __ucdCps(s);
    const out = [];
    for (let i = 0; i < cps.length; i++) __ucdLowerAt(cps, i, out);
    return __ucdFromCps(out);
}

function __ucdMap(s, kind) {
    const out = [];
    for (const c of __ucdCps(s)) __ucdCaseInto(c, kind, out);
    return __ucdFromCps(out);
}

export function __ucdUpper(s) {
    const a = __asciiUpper(s);
    if (a !== undefined) return a;
    return __ucdMap(s, 1);
}

/** casefold: the full case folding, context-free (no Final_Sigma). */
export function __ucdFold(s) {
    const a = __asciiLower(s);
    if (a !== undefined) return a;
    return __ucdMap(s, 3);
}

export function __ucdTitle(s) {
    const cps = __ucdCps(s);
    const out = [];
    let prevCased = false;
    for (let i = 0; i < cps.length; i++) {
        const c = cps[i];
        if (prevCased) __ucdLowerAt(cps, i, out);
        else __ucdCaseInto(c, 2, out);
        prevCased = (__ucdProps(c) & __UB_CASED) !== 0;
    }
    return __ucdFromCps(out);
}

export function __ucdCapitalize(s) {
    // unicode_capitalize_impl on an ASCII string: the title mapping of an ASCII cp is its uppercase, lower_ucs4 its
    // lowercase, and Final_Sigma needs a non-ASCII cp
    const a = __asciiLower(s);
    if (a !== undefined) return a.length === 0 ? "" : __asciiUpper(a.slice(0, 1)) + a.slice(1);
    __PY_PORT_ENTRIES.n++;
    const cps = __ucdCps(s);
    if (cps.length === 0) return "";
    const out = [];
    __ucdCaseInto(cps[0], 2, out);
    for (let i = 1; i < cps.length; i++) __ucdLowerAt(cps, i, out);
    return __ucdFromCps(out);
}

export function __ucdSwapcase(s) {
    const cps = __ucdCps(s);
    const out = [];
    for (let i = 0; i < cps.length; i++) {
        const c = cps[i];
        const w = __ucdProps(c);
        if (w & __UB_UPPER) __ucdLowerAt(cps, i, out);
        else if (w & __UB_LOWER) __ucdCaseInto(c, 1, out);
        else out.push(c);
    }
    return __ucdFromCps(out);
}

// ------------------------------------------------------------------ 3.3 whitespace (the PROPS space / linebreak bits)
let __UCD_RE = null;

function __ucdRe() {
    if (__UCD_RE) return __UCD_RE;
    __UCD_RE = {
        lead: new RegExp("^[" + __UCD_CLASS_SPACE + "]+", "u"),
        trail: new RegExp("[" + __UCD_CLASS_SPACE + "]+$", "u"),
        run: new RegExp("[" + __UCD_CLASS_SPACE + "]+", "gu"),
        one: new RegExp("[" + __UCD_CLASS_SPACE + "]", "u"),
    };
    return __UCD_RE;
}

/** strip() with no argument: `isspace` cps at both ends (also Decimal's numeric_as_ascii strip_ws). */
export function __ucdStripSpace(s) {
    const r = __ucdRe();
    return (($r) => __pyFnCall(__pyExcHost($r.replace), $r, r.trail, ""))(__pyFnCall(__pyExcHost(s.replace), s, r.lead, ""));
}

export function __ucdLstripSpace(s) {
    return __pyFnCall(__pyExcHost(s.replace), s, __ucdRe().lead, "");
}

export function __ucdRstripSpace(s) {
    return __pyFnCall(__pyExcHost(s.replace), s, __ucdRe().trail, "");
}

/** The isspace regexes (lead/trail/run/one), for split()'s whitespace arm. */
export function __ucdSpaceRe() {
    return __ucdRe();
}

/** Is the cp at `s[i]` a line boundary (the PROPS linebreak bit)? `s[i]` is one unit: every boundary is BMP. */
export function __ucdIsLinebreakUnit(u) {
    return u < 0x80 ? (__UCD_ASCII[u] & __UB_LINEBREAK) !== 0 : u < 0xD800 && (__ucdProps(u) & __UB_LINEBREAK) !== 0;
}

/** __ucdClass(kind): the JS character-class SOURCE (for `[...]` with the `u` flag) of "decimal", "space" or
 * "linebreak", generated from PROPS (requirements 3.4e rule 2). */
export function __ucdClass(kind) {
    if (kind === "decimal") return __UCD_CLASS_DECIMAL;
    if (kind === "space") return __UCD_CLASS_SPACE;
    if (kind === "linebreak") return __UCD_CLASS_LINEBREAK;
    throw new Error(`__ucdClass: unknown kind ${kind}`);
}

// ------------------------------------------------------------------ 3.4 numeric text
/** T-NUM (_PyUnicode_TransformDecimalAndSpaceToASCII): a cp < 127 is kept; an isspace cp becomes ' '; a decimal
 * becomes its ASCII digit; any other cp becomes '?' and the output is CUT right after it. ONE transform for int,
 * float and complex (requirements 3.4). */
export function __ucdTransformNumeric(s) {
    let ascii = true;
    for (let i = 0; i < s.length; i++) if (s.charCodeAt(i) >= 127) { ascii = false; break; } // (a primitive str)
    if (ascii) return s;
    __PY_PORT_ENTRIES.n++;
    let out = "";
    for (const c of __ucdCps(s)) {
        if (c < 127) {
            out += String.fromCharCode(c);
            continue;
        }
        const w = __ucdProps(c);
        if (w & __UB_SPACE) {
            out += " ";
            continue;
        }
        const d = ((w >>> 14) & 0xF) - 1;
        if (d < 0) {
            out += "?";
            break;
        }
        out += String.fromCharCode(0x30 + d);
    }
    return out;
}

/** The longest run of decimal cps starting at UTF-16 index `i`: { end (the index after the run), digits (the ASCII
 * digit string of their values), n (the number of cps) }. Format width/precision, field names, Fraction. */
export function __ucdDecimalRun(s, i) {
    let digits = "";
    let j = i, n = 0;
    while (j < s.length) {
        let c = __pyFnCall(__pyExcHost(s.charCodeAt), s, j), w = 1;
        if (c >= 0xD800 && c <= 0xDBFF && j + 1 < s.length) {
            const d = __pyFnCall(__pyExcHost(s.charCodeAt), s, j + 1);
            if (d >= 0xDC00 && d <= 0xDFFF) {
                c = ((c - 0xD800) << 10) + (d - 0xDC00) + 0x10000;
                w = 2;
            }
        }
        const v = __ucdDecimal(c);
        if (v < 0) break;
        digits += String.fromCharCode(0x30 + v);
        j += w;
        n++;
    }
    return { end: j, digits, n };
}

/** The first `n` CODE POINTS of `s` (CPython's %.NR counts code points; String.prototype.slice counts units and can
 * split a pair, D-S14b). */
export function __cpSlice(s, n) {
    let i = 0, k = 0;
    while (i < s.length && k < n) {
        const c = __pyFnCall(__pyExcHost(s.charCodeAt), s, i);
        if (c >= 0xD800 && c <= 0xDBFF && i + 1 < s.length) {
            const d = __pyFnCall(__pyExcHost(s.charCodeAt), s, i + 1);
            if (d >= 0xDC00 && d <= 0xDFFF) i++;
        }
        i++;
        k++;
    }
    return __pyFnCall(__pyExcHost(s.slice), s, 0, i);
}

// ------------------------------------------------------------------ 3.5 code-point order (the ONE comparator)
/** __ucdCmp(a, b): -1, 0 or 1 in Python code-point order, a lone surrogate being its own cp (requirements 3.5:
 * the back-up comparator). Walk to the first differing unit i; when both units there are below U+D800 neither is a
 * surrogate (so no pair is split and each unit is its own cp) and the unit order IS the cp order -- the common case,
 * which costs one scan of the shared prefix and no regex. Otherwise steps 2-4 of section 3.5. */
export function __ucdCmp(a, b) {
    if (a === b) return 0;
    const n = Math.min(a.length, b.length);
    let i = 0;
    while (i < n && a.charCodeAt(i) === b.charCodeAt(i)) i++; // (a primitive string's units: the scan calls no Python code)
    // 3 (early). A unit prefix: the shorter is smaller -- also after any step-2 back-up, which can only move both
    // differing cps to a shared high surrogate whose shorter side is the lone one (cp < 0x10000 <= the pair's).
    if (i === n) return a.length < b.length ? -1 : 1;
    const x = a.charCodeAt(i), y = b.charCodeAt(i);
    if (x < 0xD800 && y < 0xD800) return x < y ? -1 : 1;
    // 2. back up across a split pair
    if (i > 0) {
        const h = __pyFnCall(__pyExcHost(a.charCodeAt), a, i - 1);
        if (h >= 0xD800 && h <= 0xDBFF && ((x >= 0xDC00 && x <= 0xDFFF) || (y >= 0xDC00 && y <= 0xDFFF))) i--;
    }
    // 4. decode one cp on each side at i
    const cpa = __ucdCpAt(a, i), cpb = __ucdCpAt(b, i);
    return cpa < cpb ? -1 : cpa > cpb ? 1 : 0;
}

function __ucdCpAt(s, i) {
    const c = __pyFnCall(__pyExcHost(s.charCodeAt), s, i);
    if (c >= 0xD800 && c <= 0xDBFF && i + 1 < s.length) {
        const d = __pyFnCall(__pyExcHost(s.charCodeAt), s, i + 1);
        if (d >= 0xDC00 && d <= 0xDFFF) return ((c - 0xD800) << 10) + (d - 0xDC00) + 0x10000;
    }
    return c;
}

/** The `.sort` comparator of Python string keys (json.dumps sort_keys, dir()): code-point order through the ONE
 * comparator (pyLt's string arm IS __ucdCmp; R-U-L7). */
export function __pyStrKeyCmp(a, b) {
    return __ucdCmp(a, b);
}

// ------------------------------------------------------------------ 3.4e strptime / fromisoformat helpers
/** The JS class SOURCE of every cp a format literal `cp` matches under sre IGNORECASE (requirements 3.4e rule 4):
 * an uncased literal matches itself only; a cased one matches every d with lower1(d) in {lower1(c)} U
 * EXTRA[lower1(c)]. Built from CASE + CASEFIX (exhaustive over d on first use per literal; cached). */
const __UCD_FOLD_CACHE = new Map();
let __UCD_LOWER1_INV = null;

/** lower1 -> every OTHER d with that simple lowercase (d with lower1(d) != d only; built once, by one scan of the
 * code space, on the first cased format literal). */
function __ucdLower1Inverse() {
    if (__UCD_LOWER1_INV) return __UCD_LOWER1_INV;
    const inv = new Map();
    for (let d = 0; d < 0x110000; d++) {
        const lo = __ucdSimple(d, 0);
        if (lo === d) continue;
        const row = inv.get(lo);
        if (row) __pyFnCall(__pyExcHost(row.push), row, d);
        else inv.set(lo, [d]);
    }
    __UCD_LOWER1_INV = inv;
    return inv;
}

/** Every d with lower1(d) === w. */
function __ucdLower1Class(w, inv, into) {
    if (__ucdSimple(w, 0) === w) into.add(w);
    for (const d of __pyFnCall(__pyExcHost(inv.get), inv, w) || []) into.add(d);
}

export function __sreFoldClass(cp) {
    let cls = __UCD_FOLD_CACHE.get(cp);
    if (cls !== undefined) return cls;
    const esc = (c) => "\\u{" + __pyFnCall(__pyExcHost(c.toString), c, 16) + "}";
    if (!__ucdIsCased(cp)) {
        cls = esc(cp);
    } else {
        const lo = __ucdSimple(cp, 0);
        const inv = __ucdLower1Inverse();
        const members = new Set();
        __ucdLower1Class(lo, inv, members);
        for (const e of __ucdCasefix(lo)) __ucdLower1Class(e, inv, members);
        cls = (($r) => __pyFnCall(__pyExcHost($r.join), $r, ""))((($r) => __pyFnCall(__pyExcHost($r.map), $r, esc))([...members].sort((x, y) => x - y)));
    }
    __UCD_FOLD_CACHE.set(cp, cls);
    return cls;
}

/** _find_isoformat_datetime_separator, on code points: the index (in CODE POINTS) of the date/time separator. */
export function __isoSepIndex(s) {
    const cps = __ucdCps(s);
    const len = cps.length;
    const isDigit = (c) => c >= 0x30 && c <= 0x39;
    const DATE_SEP = 0x2D, WEEK = 0x57;
    if (len === 7) return 7;
    if (cps[4] === DATE_SEP) {
        if (cps[5] === WEEK) {
            if (len < 8) return -1;
            if (len > 8 && cps[8] === DATE_SEP) {
                if (len === 9) return -1;
                if (len > 10 && isDigit(cps[10])) return 8;
                return 10;
            }
            return 8;
        }
        return 10;
    }
    if (cps[4] === WEEK) {
        let idx = 7;
        while (idx < len && isDigit(cps[idx])) idx++;
        if (idx < 9) return idx;
        if (idx % 2 === 0) return 7;
        return 8;
    }
    return 8;
}

/** The code points of `s` (exported for the parsers that scan by cp). */
export function __ucdCodePoints(s) {
    return __ucdCps(s);
}

export function __ucdFromCodePoints(cps) {
    return __ucdFromCps(cps);
}

//# sourceMappingURL=ucd.js.map
