// V-U2, the JS leg (spec 25-09-26-lib-full-unicode-strings): the shipped runtime/src/ucd.js + ucd_norm.js decoder
// over ALL 0x110000 code points, one process. Prints ONE JSON line: per single-cp operation, the cps where the result
// differs from the "neutral" answer (predicates: the cps where it is True, as ranges; maps: cp -> result where the
// result != chr(cp); decimal: cp -> value). The Python side computes the same from live CPython 3.14.7 and compares.
//
//   node js_decoder_sweep.mjs <ucd.js path> <ucd_norm.js path> <phase>
// phase: "props" (predicates, decimal, simple/sre) or "maps" (casing + normal forms); each fits the 60 s child cap.
const [ucdPath, normPath, phase] = process.argv.slice(2);
const toUrl = (p) => (p.startsWith("file:") ? p : new URL("file:///" + p.replace(/\\/g, "/").replace(/^\/+/, "")).href);
const U = await import(toUrl(ucdPath));
const N = await import(toUrl(normPath));
const MAX = 0x110000;
const chr = (cp) => String.fromCodePoint(cp);

function ranges(pred) {
    const out = [];
    let start = -1;
    for (let cp = 0; cp < MAX; cp++) {
        if (pred(cp)) {
            if (start < 0) start = cp;
        } else if (start >= 0) {
            out.push([start, cp - 1]);
            start = -1;
        }
    }
    if (start >= 0) out.push([start, MAX - 1]);
    return out;
}

const out = {};
if (phase === "props") {
    const preds = {
        isalpha: U.__ucdIsalpha, isdecimal: U.__ucdIsdecimal, isdigit: U.__ucdIsdigit, isnumeric: U.__ucdIsnumeric,
        isalnum: U.__ucdIsalnum, isspace: U.__ucdIsspaceStr, isupper: U.__ucdIsupper, islower: U.__ucdIslower,
        istitle: U.__ucdIstitle, isprintable: U.__ucdIsprintable, isidentifier: U.__ucdIsidentifier,
    };
    for (const [name, f] of Object.entries(preds)) out[name] = ranges((cp) => f(chr(cp)));
    out.linebreak = ranges((cp) => cp < 0x10000 && U.__ucdIsLinebreakUnit(cp));
    const dec = {};
    for (let cp = 0; cp < MAX; cp++) {
        const d = U.__ucdDecimal(cp);
        if (d >= 0) dec[cp] = d;
    }
    out.decimal = dec;
    const simple = { sre_tolower: U.__ucdSimpleLower, upper_first: U.__ucdSimpleUpper, title_first: U.__ucdSimpleTitle };
    for (const [name, f] of Object.entries(simple)) {
        const m = {};
        for (let cp = 0; cp < MAX; cp++) {
            const v = f(cp);
            if (v !== cp) m[cp] = v;
        }
        out[name] = m;
    }
    out.sre_iscased = ranges((cp) => U.__ucdIsCased(cp));
    // the generated JS class sources (strip/split/strptime use them): the cps each class admits
    const cls = (src) => {
        const re = new RegExp("^[" + src + "]$", "u");
        return ranges((cp) => re.test(chr(cp)));
    };
    out.class_space = cls(U.__ucdClass("space"));
    out.class_decimal = cls(U.__ucdClass("decimal"));
    out.class_linebreak = cls(U.__ucdClass("linebreak"));
    out.transform_numeric = {};
    for (let cp = 0x7F; cp < MAX; cp++) {
        const t = U.__ucdTransformNumeric(chr(cp));
        if (t !== "?") out.transform_numeric[cp] = t;
    }
} else if (phase === "maps") {
    const maps = {
        lower: U.__ucdLower, upper: U.__ucdUpper, casefold: U.__ucdFold, title: U.__ucdTitle,
        capitalize: U.__ucdCapitalize, swapcase: U.__ucdSwapcase,
        NFC: (s) => N.__ucdNormalize("NFC", s), NFD: (s) => N.__ucdNormalize("NFD", s),
        NFKC: (s) => N.__ucdNormalize("NFKC", s), NFKD: (s) => N.__ucdNormalize("NFKD", s),
    };
    for (const [name, f] of Object.entries(maps)) {
        const m = {};
        for (let cp = 0; cp < MAX; cp++) {
            const s = chr(cp);
            const r = f(s);
            if (r !== s) m[cp] = Array.from(r, (c) => c.codePointAt(0));
        }
        out[name] = m;
    }
    const ccc = {};
    for (let cp = 0; cp < MAX; cp++) {
        const c = N.__ucdCcc(cp);
        if (c) ccc[cp] = c;
    }
    out.ccc = ccc;
} else {
    throw new Error(`unknown phase ${phase}`);
}
process.stdout.write(JSON.stringify(out) + "\n");
