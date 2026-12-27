// @@HEADER@@
//
// ucd_norm.js -- NORM (the canonical combining classes, the decompositions and the primary composites) and the four
// normal forms over it (spec 25-09-26-lib-full-unicode-strings, requirements 3.7, R-U-L1). ONE transliteration of
// tools/ucd/ucd_ref.py (_decompose/_nfd/_compose/normalize); Hangul syllables are algorithmic (R-U-F2). Imported only
// by stdlib/unicodedata.js, so an app that never imports `unicodedata` does not ship it. Never
// String.prototype.normalize (the host's Unicode version, D-S8; validation V-U6).
import { __pyExcHost, __pyFnCall } from "./runtime.js"; // THE Python-call authority

export const UCD_NORM_PIN = Object.freeze(/*@UCD_PIN@*/);

// the NORM sub-table bytes (its offsets are NORM-relative by format); decoded on first use
const __UCDN_B64 = "/*@NORM_B64@*/";

const __UCDN_S_BASE = 0xAC00, __UCDN_L_BASE = 0x1100, __UCDN_V_BASE = 0x1161, __UCDN_T_BASE = 0x11A7;
const __UCDN_L_COUNT = 19, __UCDN_V_COUNT = 21, __UCDN_T_COUNT = 28;
const __UCDN_N_COUNT = __UCDN_V_COUNT * __UCDN_T_COUNT;
const __UCDN_S_COUNT = __UCDN_L_COUNT * __UCDN_N_COUNT;

let __ucdnT = null;

function __ucdnTrie(u8, off) {
    const dv = new DataView(u8.buffer, u8.byteOffset, u8.byteLength);
    const s1 = u8[off], s2 = u8[off + 1], wt = u8[off + 2], wm = u8[off + 3], wl = u8[off + 4];
    const nt = dv.getUint32(off + 8, true), nm = dv.getUint32(off + 12, true), nl = dv.getUint32(off + 16, true);
    if (nt !== 0x110000 >> (s1 + s2)) throw new Error(`ucd_norm.js: trie at ${off}: top size ${nt}`);
    const view = (p, n, w) => w === 1 ? new Uint8Array(u8.buffer, u8.byteOffset + p, n)
        : w === 2 ? new Uint16Array(u8.buffer, u8.byteOffset + p, n) : new Uint32Array(u8.buffer, u8.byteOffset + p, n);
    let p = off + 20;
    const top = view(p, nt, wt);
    p = (p + nt * wt + 3) & ~3;
    const mid = view(p, nm, wm);
    p = (p + nm * wm + 3) & ~3;
    const leaf = view(p, nl, wl);
    return { top, mid, leaf, s1, s2, s12: s1 + s2, m1: (1 << s1) - 1, m2: (1 << s2) - 1 };
}

function __ucdnGet(t, cp) {
    return t.leaf[(t.mid[(t.top[cp >> t.s12] << t.s2) | ((cp >> t.s1) & t.m2)] << t.s1) | (cp & t.m1)];
}

function __ucdnLoad() {
    if (new Uint8Array(new Uint16Array([1]).buffer)[0] !== 1) throw new Error("ucd_norm.js: a big-endian host is not supported");
    const bin = atob(__UCDN_B64);
    const u8 = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) u8[i] = bin.charCodeAt(i);
    const dv = new DataView(u8.buffer);
    const offCcc = dv.getUint32(0, true), offDec = dv.getUint32(4, true);
    const offData = dv.getUint32(8, true), offComp = dv.getUint32(12, true);
    const ccc = __ucdnTrie(u8, offCcc);
    const dec = __ucdnTrie(u8, offDec);
    const nd = dv.getUint32(offData, true);
    const data = new Uint32Array(u8.buffer, offData + 4, nd);
    const nc = dv.getUint32(offComp, true);
    const comp = new Map();
    for (let i = 0; i < nc; i++) {
        const o = offComp + 4 + 12 * i;
        comp.set(dv.getUint32(o, true) * 0x110000 + dv.getUint32(o + 4, true), dv.getUint32(o + 8, true));
    }
    __ucdnT = { ccc, dec, data, comp };
    return __ucdnT;
}

/** The canonical combining class of `cp`. */
export function __ucdCcc(cp) {
    const t = __ucdnT || __ucdnLoad();
    return __ucdnGet(t.ccc, cp);
}

/** [compat, cps] or null (a Hangul syllable is algorithmic and gives null here). */
export function __ucdDecomposition(cp) {
    const t = __ucdnT || __ucdnLoad();
    const v = __ucdnGet(t.dec, cp);
    if (!v) return null;
    const h = t.data[v - 1];
    const n = h >>> 1;
    return [(h & 1) === 1, Array.from(__pyFnCall(__pyExcHost(t.data.subarray), t.data, v, v + n))];
}

function __ucdnDecompose(cp, compat, out) {
    if (cp >= __UCDN_S_BASE && cp < __UCDN_S_BASE + __UCDN_S_COUNT) {
        const si = cp - __UCDN_S_BASE;
        __pyFnCall(__pyExcHost(out.push), out, __UCDN_L_BASE + Math.floor(si / __UCDN_N_COUNT));
        __pyFnCall(__pyExcHost(out.push), out, __UCDN_V_BASE + Math.floor((si % __UCDN_N_COUNT) / __UCDN_T_COUNT));
        const tt = si % __UCDN_T_COUNT;
        if (tt) __pyFnCall(__pyExcHost(out.push), out, __UCDN_T_BASE + tt);
        return;
    }
    const d = __ucdDecomposition(cp);
    if (d === null || (d[0] && !compat)) {
        __pyFnCall(__pyExcHost(out.push), out, cp);
        return;
    }
    for (const x of d[1]) __ucdnDecompose(x, compat, out);
}

function __ucdnCps(s) {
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

function __ucdnNfd(s, compat) {
    const out = [];
    for (const c of __ucdnCps(s)) __ucdnDecompose(c, compat, out);
    // canonical ordering: a STABLE sort of every run of non-starters by ccc
    let i = 0;
    const n = out.length;
    while (i < n) {
        if (__ucdCcc(out[i]) === 0) {
            i++;
            continue;
        }
        let j = i;
        while (j < n && __ucdCcc(out[j]) !== 0) j++;
        if (j - i > 1) {
            const run = out.slice(i, j).map((c, k) => [__ucdCcc(c), k, c]);
            run.sort((x, y) => x[0] - y[0] || x[1] - y[1]);
            for (let k = 0; k < run.length; k++) out[i + k] = run[k][2];
        }
        i = j;
    }
    return out;
}

function __ucdnComposePair(a, b) {
    if (a >= __UCDN_L_BASE && a < __UCDN_L_BASE + __UCDN_L_COUNT && b >= __UCDN_V_BASE && b < __UCDN_V_BASE + __UCDN_V_COUNT) {
        return __UCDN_S_BASE + ((a - __UCDN_L_BASE) * __UCDN_V_COUNT + (b - __UCDN_V_BASE)) * __UCDN_T_COUNT;
    }
    if (a >= __UCDN_S_BASE && a < __UCDN_S_BASE + __UCDN_S_COUNT && (a - __UCDN_S_BASE) % __UCDN_T_COUNT === 0
        && b > __UCDN_T_BASE && b < __UCDN_T_BASE + __UCDN_T_COUNT) {
        return a + (b - __UCDN_T_BASE);
    }
    const t = __ucdnT || __ucdnLoad();
    const c = __pyFnCall(__pyExcHost(t.comp.get), t.comp, a * 0x110000 + b);
    return c === undefined ? null : c;
}

function __ucdnCompose(cps) {
    const out = [];
    let si = -1;
    let lastCc = 0;
    for (const c of cps) {
        const cc = __ucdCcc(c);
        if (si >= 0 && (out.length - 1 === si || (lastCc !== 0 && lastCc < cc))) {
            const comp = __ucdnComposePair(out[si], c);
            if (comp !== null) {
                out[si] = comp;
                continue;
            }
        }
        if (cc === 0) si = out.length;
        lastCc = cc;
        out.push(c);
    }
    return out;
}

/** unicodedata.normalize(form, s) on the pinned tables (the caller has validated `form` and `s`). */
export function __ucdNormalize(form, s) {
    let ascii = true;
    for (let i = 0; i < s.length; i++) if (__pyFnCall(__pyExcHost(s.charCodeAt), s, i) >= 0x80) { ascii = false; break; }
    if (ascii) return s;                          // every ASCII cp is ccc 0 with no decomposition, in every form
    const compat = form === "NFKC" || form === "NFKD";
    let cps = __ucdnNfd(s, compat);
    if (form === "NFC" || form === "NFKC") cps = __ucdnCompose(cps);
    let out = "";
    for (let i = 0; i < cps.length; i += 4096) out += String.fromCodePoint(...__pyFnCall(__pyExcHost(cps.slice), cps, i, i + 4096));
    return out;
}

//# sourceMappingURL=ucd_norm.js.map
