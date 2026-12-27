// expect.mjs -- the SHIPPED JS runtime tables (runtime/src/ucd.js + ucd_norm.js, MU1) as an expectation stream for
// `cargo test -p pyths_ucd` (plan MU2: the crate must agree with the shipped JS runtime tables, on every code point).
//
//   node crates/pyths_ucd/tests/oracle/expect.mjs <ucd.js> <ucd_norm.js> <phase>   (binary records on stdout)
//
// Same record format and the SAME per-op input rules as expect.py (tests/oracle.rs names them). Phase "js-ctx" reads
// its corpus (a "C" record) from stdin. A disagreement between the Rust crate and these values is a defect in ONE of
// the two; the Rust test reports which by also holding the ucd_ref / CPython expectation for the same input.
import { readFileSync } from "node:fs";

const [ucdPath, normPath, phase] = process.argv.slice(2);
const toUrl = (p) => new URL("file:///" + p.replace(/\\/g, "/").replace(/^\/+/, "")).href;
const U = await import(toUrl(ucdPath));
const N = await import(toUrl(normPath));
const MAX = 0x110000;
const SIGMA = "Σ";
const chr = (cp) => String.fromCodePoint(cp);
const enc = new TextEncoder();

// relfix2 (M3): every record is encoded straight into ONE growable byte buffer as its value is computed -- no
// per-value Buffer object and no per-op array of values. The old producer held about 13.4 M small Buffers plus 12
// value arrays to write `js-lookup`'s 42 MB (a 2.2 GB heap: node's default limit on a < 16 GiB host is 2 GB, so it
// aborted). The heap need is now the output plus the input domain; tests/support/mod.rs runs this under a pinned
// --max-old-space-size, so the bound is this script's, not the host's.
const out = {
    buf: new Uint8Array(1 << 20),
    len: 0,
    room(n) {
        if (this.len + n <= this.buf.length) return;
        let cap = this.buf.length;
        while (this.len + n > cap) cap *= 2;
        const b = new Uint8Array(cap);
        b.set(this.buf.subarray(0, this.len));
        this.buf = b;
    },
    u8(x) { this.room(1); this.buf[this.len++] = x; },
    u16(x) { this.room(2); this.buf[this.len++] = x & 0xff; this.buf[this.len++] = (x >>> 8) & 0xff; },
    u32(x) { this.room(4); for (let k = 0; k < 4; k++) this.buf[this.len++] = (x >>> (8 * k)) & 0xff; },
    i32(x) { this.u32(x | 0); },
    utf8(s) {   // the u32 byte length, then the UTF-8 (a lone surrogate -> U+FFFD, as TextEncoder.encode)
        const max = 3 * s.length;
        this.room(4 + max);
        const at = this.len;
        this.len += 4;
        const { written } = enc.encodeInto(s, this.buf.subarray(this.len, this.len + max));
        this.len = at; this.u32(written); this.len += written;
    },
};
for (const c of "PYUCDX1\n") out.u8(c.charCodeAt(0));
let nops = 0;

function val(v, inp) {
    if (typeof v === "boolean") { out.u8(0x62); out.u8(v ? 1 : 0); return; }
    if (typeof v === "number") {   // an i32 (Buffer.writeInt32LE's range check, kept loud)
        if (!Number.isInteger(v) || v < -0x80000000 || v > 0x7fffffff) throw new RangeError(`not an i32: ${v}`);
        out.u8(0x69); out.i32(v); return;
    }
    if (typeof v === "string") {
        if (inp !== undefined && v === inp) { out.u8(0x78); return; }
        out.u8(0x73); out.utf8(v); return;
    }
    if (v === null) { out.u8(0x6e); return; }
    if (Array.isArray(v)) {   // a code-point list
        out.u8(0x63); out.u8(v.length & 0xff);
        for (const c of v) out.u32(c);
        return;
    }
    throw new Error(`cannot encode ${typeof v}`);
}

// one op record: the header, then `count` values, each computed and encoded in turn (`input(i)` is the string
// input of value i for a string domain, else undefined)
function op(name, domain, count, value, input) {
    out.u8(0x4f); out.u16(name.length);
    for (const c of name) out.u8(c.charCodeAt(0));
    out.u8(domain); out.u32(count);
    for (let i = 0; i < count; i++) {
        const inp = input ? input(i) : undefined;
        val(value(i, inp), inp);
    }
    nops++;
}

const SCALAR = new Uint32Array(MAX - 0x800);   // every scalar value (no surrogates), ascending
for (let cp = 0, k = 0; cp < MAX; cp++) if (cp < 0xD800 || cp > 0xDFFF) SCALAR[k++] = cp;
const sortNum = (a) => [...a].sort((x, y) => x - y);

const STR_OPS = {
    isalpha: [(c) => c, U.__ucdIsalpha], isdecimal: [(c) => c, U.__ucdIsdecimal], isdigit: [(c) => c, U.__ucdIsdigit],
    isnumeric: [(c) => c, U.__ucdIsnumeric], isalnum: [(c) => c, U.__ucdIsalnum], isspace: [(c) => c, U.__ucdIsspaceStr],
    isupper: [(c) => c, U.__ucdIsupper], islower: [(c) => c, U.__ucdIslower], istitle: [(c) => c, U.__ucdIstitle],
    isprintable: [(c) => c, U.__ucdIsprintable], isidentifier: [(c) => c, U.__ucdIsidentifier],
    ident_continue: [(c) => "a" + c, U.__ucdIsidentifier], upper_ctx: [(c) => "A" + c, U.__ucdIsupper],
    lower_ctx: [(c) => "a" + c, U.__ucdIslower], title_ctx: [(c) => "A" + c, U.__ucdIstitle],
    strip: [(c) => c + "x" + c, U.__ucdStripSpace], lstrip: [(c) => c + "x" + c, U.__ucdLstripSpace],
    rstrip: [(c) => c + "x" + c, U.__ucdRstripSpace],
    lower: [(c) => c, U.__ucdLower], upper: [(c) => c, U.__ucdUpper], casefold: [(c) => c, U.__ucdFold],
    title: [(c) => c, U.__ucdTitle], capitalize: [(c) => c, U.__ucdCapitalize], swapcase: [(c) => c, U.__ucdSwapcase],
    cased_probe: [(c) => c + "a", U.__ucdTitle], ci_probe_A: [(c) => "A" + c + SIGMA, U.__ucdLower],
    ci_probe_0: [(c) => "0" + c + SIGMA, U.__ucdLower], sigma_right: [(c) => "A" + SIGMA + c, U.__ucdLower],
    NFC: [(c) => c, (s) => N.__ucdNormalize("NFC", s)], NFD: [(c) => c, (s) => N.__ucdNormalize("NFD", s)],
    NFKC: [(c) => c, (s) => N.__ucdNormalize("NFKC", s)], NFKD: [(c) => c, (s) => N.__ucdNormalize("NFKD", s)],
    tnum: [(c) => c, U.__ucdTransformNumeric], tnum_ws: [(c) => c + "5" + c, U.__ucdTransformNumeric],
};
const CTX_REF = {
    ...Object.fromEntries(Object.entries(STR_OPS).map(([k, v]) => [k, v[1]])),
    is_nfc: (s) => N.__ucdNormalize("NFC", s) === s, is_nfd: (s) => N.__ucdNormalize("NFD", s) === s,
    is_nfkc: (s) => N.__ucdNormalize("NFKC", s) === s, is_nfkd: (s) => N.__ucdNormalize("NFKD", s) === s,
};
const PHASES = {
    "js-predA": ["isalpha", "isdecimal", "isdigit", "isnumeric", "isalnum", "isspace"],
    "js-predB": ["isupper", "islower", "istitle", "isprintable", "isidentifier"],
    "js-predC": ["ident_continue", "upper_ctx", "lower_ctx", "title_ctx"],
    "js-caseA": ["lower", "upper", "casefold", "title", "capitalize", "swapcase"],
    "js-caseB": ["cased_probe", "ci_probe_A", "ci_probe_0", "sigma_right"],
    "js-norm": ["NFC", "NFD", "NFKC", "NFKD"],
    "js-num": ["tnum", "tnum_ws", "strip", "lstrip", "rstrip"],
};
const CTX_OPS = ["lower", "upper", "casefold", "title", "capitalize", "swapcase", "isalpha", "isalnum", "isdigit",
    "isdecimal", "isnumeric", "isspace", "isupper", "islower", "istitle", "isprintable", "isidentifier", "strip",
    "lstrip", "rstrip", "NFC", "NFD", "NFKC", "NFKD", "is_nfc", "is_nfd", "is_nfkc", "is_nfkd", "tnum"];

function readCorpus(buf) {
    // stdin = b"PYUCDX1\n" b"C" u32 n, n x (u32 len, utf-8)
    let p = 8;
    if (buf.toString("latin1", 0, 8) !== "PYUCDX1\n" || buf[p] !== 0x43) throw new Error("js-ctx: no corpus on stdin");
    p++;
    const n = buf.readUInt32LE(p); p += 4;
    const out = [];
    const dec = new TextDecoder("utf-8", { fatal: true });
    for (let i = 0; i < n; i++) {
        const len = buf.readUInt32LE(p); p += 4;
        out.push(dec.decode(buf.subarray(p, p + len))); p += len;
    }
    return out;
}

// a lookup op over every code point 0..0x10FFFF (domain 0)
const cpOp = (name, f) => op(name, 0, MAX, (cp) => f(cp));
if (phase === "js-lookup") {
    cpOp("props_word", (cp) => U.__ucdProps(cp));
    cpOp("decimal", (cp) => U.__ucdDecimal(cp));
    cpOp("ccc", (cp) => N.__ucdCcc(cp));
    cpOp("decomp", (cp) => {
        const d = N.__ucdDecomposition(cp);
        return d === null ? null : [d[0] ? 1 : 0, ...d[1]];
    });
    cpOp("lower_first", (cp) => U.__ucdSimpleLower(cp));
    cpOp("upper_first", (cp) => U.__ucdSimpleUpper(cp));
    cpOp("is_cased", (cp) => U.__ucdIsCased(cp));
    cpOp("casefix", (cp) => sortNum(U.__ucdCasefix(cp)));
    cpOp("is_space", (cp) => U.__ucdIsspace(cp));
    cpOp("is_linebreak", (cp) => cp < 0x10000 && U.__ucdIsLinebreakUnit(cp));
    cpOp("is_decimal", (cp) => U.__ucdIsdecimal(chr(cp)));
    cpOp("is_alnum", (cp) => U.__ucdIsalnum(chr(cp)));
} else if (phase in PHASES) {
    for (const name of PHASES[phase]) {
        const [build, f] = STR_OPS[name];
        op(name, 1, SCALAR.length, (_, s) => f(s), (i) => build(chr(SCALAR[i])));
    }
} else if (phase === "js-ctx") {
    const corpus = readCorpus(readFileSync(0));
    out.u8(0x43); out.u32(corpus.length);   // the corpus record, so the stream is self-describing like expect.py's
    for (const c of corpus) out.utf8(c);
    for (const name of CTX_OPS) op(name, 2, corpus.length, (_, s) => CTX_REF[name](s), (i) => corpus[i]);
} else {
    process.stderr.write(`unknown phase ${phase}\n`);
    process.exit(2);
}
out.u8(0x45); out.u32(nops);
process.stdout.write(out.buf.subarray(0, out.len));
