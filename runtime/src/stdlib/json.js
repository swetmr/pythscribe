// PythScribe standard library: json module
import { __pyExcHost, __pyFnCall } from "../runtime.js"; // THE Python-call authority

import { pyFormatFloat, __pyIntFromDec, __pyIntToDec, __pyF, __pyBytesDecode, pyTuple } from "../operators.js";
import { AttributeError, TypeError as TypeError_, UnicodeDecodeError, ValueError, __pyBytesKind, __pyOwnKeys, __pyDictWrite, __pyNewDict, __pyTypeName, __PY_RANGE, __pySubOv, __pyUnbox, pyStrMod } from "../runtime.js";
import { __pyStrKeyCmp } from "../ucd.js";

// CPython json key coercion: int/float/bool/None keys serialize as their
// Python string forms (`{1: 'a'}` → `{"1": "a"}`, True → "true",
// None → "null"); anything else raises TypeError. Applies to Map-backed
// dicts (#83) — plain-object dicts already hold string keys.
// the creation stamp shared by every runtime copy (runtime.js `__pyMade`)
export const __PY_STAMP_json = ((k, make) => { const g = globalThis, v = g[k]; if (v !== undefined && v !== null) return v; const s = make(); try { g[k] = s; } catch { /* a global that takes no new property (non-extensible, sealed, frozen, the key read-only): this module keeps its own */ } return s; })(Symbol.for("pyths.made.stamp"), () => { // <pyths-made-stamp>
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
function __jsonKey(k) {
    if (typeof k === "string") return k;
    k = __pyUnbox(k); // 609c M2: a str / int / float subclass key is its base value
    if (typeof k === "string") return k;
    if (typeof k === "boolean") return k ? "true" : "false";
    if (typeof k === "bigint") return __pyIntToDec(k); // I6: THE int->text authority
    // Option B: a boxed (integer-valued) float key serializes with its
    // float repr — CPython json.dumps({8.0: 'a'}) → '{"8.0": "a"}'.
    if (k != null && k.__pyfloat__ === true) return __jsonFloat(__pyFnCall(__pyExcHost(k.valueOf), k));
    if (typeof k === "number") {
        if (Number.isInteger(k) && Math.abs(k) <= Number.MAX_SAFE_INTEGER) return String(k);
        return __jsonFloat(k);
    }
    if (k === null || k === undefined) return "null";
    const name = Array.isArray(k) ? "tuple" : (k instanceof Map ? "dict" : (k instanceof Set ? "set" : typeof k));
    throw __PY_STAMP_json.fresh(new TypeError(`keys must be str, int, float, bool or None, not ${name}`));
}

/**
 * #299: json.JSONEncoder - subclassable with an overridable `default(obj)`
 * (BigCodeBench/464 shape: `class MyEncoder(json.JSONEncoder)` consumed by
 * `json.dumps(x, cls=MyEncoder)`). The base default() raises TypeError like
 * CPython; encode() serializes with this encoder. Minimal faithful subset -
 * the constructor accepts CPython's keyword options object and honors
 * `default=` / `indent=` / `sort_keys=` / `separators=` / `ensure_ascii=`.
 */
export class JSONEncoder {
    #pymade = __PY_STAMP_json.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)
    constructor(kw) {
        if (kw != null && typeof kw === "object") {
            if (typeof kw.default === "function") this.default = kw.default;
            if (kw.indent !== undefined) this.indent = kw.indent;
            if (kw.sort_keys !== undefined) this.sort_keys = kw.sort_keys;
            if (kw.ensure_ascii !== undefined) this.ensure_ascii = kw.ensure_ascii;
            if (kw.separators !== undefined) this.separators = kw.separators;
        }
    }
    default(o) {
        // A.11 R19 r1: THE value-model type name (a range is an Array).
        const name = Array.isArray(o) ? __pyTypeName(o)
            : o === null || o === undefined ? "NoneType"
            : (o.constructor && (o.constructor.__name__ ?? o.constructor.name)) || typeof o;
        throw new TypeError_(`Object of type ${name} is not JSON serializable`);
    }
    encode(o) {
        return __dumps(o, { indent: this.indent, sort_keys: this.sort_keys ?? false,
            separators: this.separators, ensure_ascii: this.ensure_ascii ?? true }, this);
    }
}

// #490 N2: CPython's json encoder, ported (json/encoder.py
// _make_iterencode — the pure-Python reference the C accelerator mirrors),
// replacing JSON.stringify so EVERY declared keyword is honoured exactly:
// ensure_ascii (default True → \uXXXX, surrogate pairs for non-BMP),
// indent (None / int / str, incl. indent=0), separators (any (item, key)
// pair), sort_keys, default/cls. Never a silent fallback to other output.
// D-S10 (A.4-U requirements 3.10): __jsonStr is THE json string escaper; JSON.stringify is never applied to a str
// value, so ensure_ascii=False keeps a lone surrogate raw.
const __JSON_SHORT = { '"': '\\"', "\\": "\\\\", "\n": "\\n", "\r": "\\r", "\t": "\\t", "\b": "\\b", "\f": "\\f" };
// the same two sets, unanchored and non-global (no lastIndex state): does any code unit need an escape?
const __JSON_ESC_ASCII = /[\\"]|[^\x20-\x7e]/;
const __JSON_ESC = /[\x00-\x1f\\"]/;
// ESCAPE_ASCII = [\\"]|[^\ -~]  /  ESCAPE = [\x00-\x1f\\"\b\f\n\r\t]. The
// regexes run per UTF-16 code unit, so an astral char escapes as its
// surrogate pair — exactly CPython's py_encode_basestring_ascii.
function __jsonStr(s, ensureAscii) {
    // Modules/_json.c ascii_escape_unicode / escape_unicode size the output first: a str with no code unit to escape
    // is its own text between quotes
    if (!(ensureAscii ? __JSON_ESC_ASCII : __JSON_ESC).test(s)) return '"' + s + '"';
    const re = ensureAscii ? /[\\"]|[^\x20-\x7e]/g : /[\x00-\x1f\\"]/g;
    return '"' + __pyFnCall(__pyExcHost(s.replace), s, re, (c) => __JSON_SHORT[c] ?? "\\u" + (($r) => __pyFnCall(__pyExcHost($r.padStart), $r, 4, "0"))((($r) => __pyFnCall(__pyExcHost($r.toString), $r, 16))(__pyFnCall(__pyExcHost(c.charCodeAt), c, 0)))) + '"';
}
// floatstr(): NaN/Infinity/-Infinity (allow_nan=True), else float.__repr__.
function __jsonFloat(x) {
    if (x !== x) return "NaN";
    if (x === Infinity) return "Infinity";
    if (x === -Infinity) return "-Infinity";
    return pyFormatFloat(x);
}
// A Python scalar → its JSON text, or undefined when `v` is a container /
// needs default(). Order mirrors CPython: str, None, True/False, int, float.
function __jsonScalar(v, ensureAscii) {
    if (typeof v === "string") return __jsonStr(v, ensureAscii);
    v = __pyUnbox(v); // 609c M2: a str / int / float subclass instance encodes as its base value
    if (typeof v === "string") return __jsonStr(v, ensureAscii);
    if (v === null || v === undefined) return "null";
    if (typeof v === "boolean") return v ? "true" : "false";
    if (typeof v === "bigint") return __pyIntToDec(v); // I6: THE int->text authority
    if (v.__pyfloat__ === true) return __jsonFloat(__pyFnCall(__pyExcHost(v.valueOf), v));
    if (typeof v === "number") {
        // An unboxed integer-valued Number IS a Python int (Option B).
        return Number.isInteger(v) ? (Object.is(v, -0) ? "0" : __pyIntToDec(v)) : __jsonFloat(v);
    }
    return undefined;
}
// Python ordering for sort_keys: str by CODE POINT (not UTF-16 unit),
// numbers numerically; mixed kinds raise TypeError like CPython's sort.
function __jsonKeyCmp(a, b) {
    const kind = (k) => (typeof k === "string" ? "s" : (k === null || k === undefined ? "n" : "#"));
    const ka = kind(a), kb = kind(b);
    if (ka !== kb || ka === "n") {
        throw new TypeError_("'<' not supported between dict keys of different types");
    }
    // D-S11 (A.4-U requirements 3.5): str keys order through the ONE code-point comparator.
    if (ka === "s") return __pyStrKeyCmp(a, b);
    const num = (k) => (typeof k === "bigint" ? k : (typeof k === "boolean" ? Number(k) : Number(__pyFnCall(__pyExcHost(k.valueOf), k))));
    const x = num(a), y = num(b);
    return x < y ? -1 : (x > y ? 1 : 0);
}
// indent: None → compact; a str is used verbatim; an int n → n spaces
// (n <= 0 → "" — still newline-separated, CPython indent=0). Anything else
// is CPython's `' ' * indent` TypeError.
function __jsonIndent(indent) {
    if (indent === undefined || indent === null) return null;
    if (typeof indent === "string") return indent;
    if (typeof indent === "boolean") return indent ? " " : "";
    if (typeof indent === "bigint") return " ".repeat(Math.max(0, Number(indent)));
    if (typeof indent === "number" && Number.isInteger(indent)) return " ".repeat(Math.max(0, indent));
    throw new TypeError_("can't multiply sequence by non-int of type 'float'");
}
// separators: any 2-item (item_separator, key_separator) pair of str —
// CPython unpacks it (ValueError on the wrong arity) and the encoder
// requires str (TypeError). Default depends on indent, as in CPython.
function __jsonSeps(separators, ind) {
    if (separators === undefined || separators === null) return ind === null ? [", ", ": "] : [",", ": "];
    const s = typeof separators === "string" || Array.isArray(separators) ? Array.from(separators) : null;
    if (s === null) throw new TypeError_("cannot unpack non-iterable separators object");
    if (s.length !== 2) {
        throw new ValueError(s.length > 2 ? "too many values to unpack (expected 2)"
            : `not enough values to unpack (expected 2, got ${s.length})`);
    }
    for (const x of s) {
        if (typeof x !== "string") throw new TypeError_("make_encoder() argument 7 must be str");
    }
    return s;
}

function __dumps(obj, { indent, sort_keys = false, separators, ensure_ascii = true } = {}, enc) {
    const ind = __jsonIndent(indent);
    const [itemSep, keySep] = __jsonSeps(separators, ind);
    const ascii = !!ensure_ascii;
    // check_circular=True: the containers being encoded (Modules/_json.c `markers`, keyed by identity). Containers
    // nest, so they enter and leave in stack order; a short stack is searched by identity, a deep one (past 32 open
    // containers) moves into a Set
    const open = [];
    let markers = null;
    const enter = (o) => {
        if (markers === null) {
            for (let i = 0; i < open.length; i++) if (open[i] === o) throw new ValueError("Circular reference detected");
            open.push(o);
            if (open.length > 32) markers = new Set(open);
            return;
        }
        if (markers.has(o)) throw new ValueError("Circular reference detected");
        markers.add(o);
    };
    const leave = (o) => { if (markers === null) open.pop(); else markers.delete(o); };
    // Modules/_json.c get_item_separator / write_newline_indent (`indent_cache`): per indent level, the newline and
    // indent that open a container's first item and close it, and the separator between its items
    const nls = [], seps = [];
    // a str key's text and the key separator, per call (one ensure_ascii, one key_separator): a primitive str is
    // escaped by the same pure function every time, so the 1000 dicts of a record list escape each key once; a str
    // subclass key (a box) is never cached; at most 4096 keys, dropped when the call returns
    const keyText = new Map();
    const nl = (level) => nls[level] ?? (nls[level] = "\n" + __pyFnCall(__pyExcHost(ind.repeat), ind, level));
    const sepAt = (level) => seps[level] ?? (seps[level] = itemSep + nl(level));
    // encoder_listencode_obj: the text of one value, written in the C encoder's order (one writer: each container's
    // text is appended item by item, never collected into a part array first)
    const encode = (o, level) => {
        const sc = __jsonScalar(o, ascii);
        if (sc !== undefined) return sc;
        if (Array.isArray(o) && o[__PY_RANGE] === undefined) { // list / tuple (A.11 R19 r1: never a range)
            // 609c: a NON-exact list / tuple is encoded through iteration (CPython's
            // PySequence_Fast keeps only the exact types' storage): an `__iter__` override
            if (o.__pysub__ !== undefined && __pySubOv(o, "__iter__") !== undefined) o = [...o];
            if (o.length === 0) return "[]";
            enter(o);
            // encoder_listencode_list
            const sep = ind === null ? itemSep : sepAt(level + 1);
            let s = ind === null ? "[" : "[" + nl(level + 1);
            for (let i = 0; i < o.length; i++) {
                if (i) s += sep;
                s += encode(o[i], level + 1);
            }
            leave(o);
            return ind === null ? s + "]" : s + nl(level) + "]";
        }
        let keys = null, vals = null;
        if (o instanceof Map) {
            keys = []; vals = [];
            for (const e of o.entries()) { keys.push(e[0]); vals.push(e[1]); } // PyDict's default iterator yields KEYS
        } else if (typeof o === "object") {
            const p = Object.getPrototypeOf(o);
            // #490s R-D: the ONE plain-dict enumerator — Python insertion
            // order even for array-index keys ("1" enumerated first by JS).
            if (p === Object.prototype || p === null) {
                const ks = __pyOwnKeys(o);
                keys = []; vals = [];
                for (let j = 0; j < ks.length; j++) {
                    const k = ks[j];
                    if (typeof k === "string") { keys.push(k); vals.push(o[k]); }
                }
            }
        }
        if (keys !== null) { // dict: the keys and their values are read before the first value is encoded
            if (keys.length === 0) return "{}";
            enter(o);
            if (sort_keys) { // encoder_listencode_dict: PyMapping_Items + PyList_Sort
                const items = keys.map((k, j) => [k, vals[j]]);
                __pyFnCall(__pyExcHost(items.sort), items, (x, y) => __jsonKeyCmp(x[0], y[0]));
                for (let j = 0; j < items.length; j++) { keys[j] = items[j][0]; vals[j] = items[j][1]; }
            }
            // encoder_listencode_dict / encoder_encode_key_value: the key's text, the key separator, the value's text
            const sep = ind === null ? itemSep : sepAt(level + 1);
            let s = ind === null ? "{" : "{" + nl(level + 1);
            for (let j = 0; j < keys.length; j++) {
                if (j) s += sep;
                const k = keys[j];
                let kt = typeof k === "string" ? keyText.get(k) : undefined;
                if (kt === undefined) {
                    kt = __jsonStr(__jsonKey(k), ascii) + keySep;
                    if (typeof k === "string" && keyText.size < 4096) keyText.set(k, kt);
                }
                s += kt + encode(vals[j], level + 1);
            }
            leave(o);
            return ind === null ? s + "}" : s + nl(level) + "}";
        }
        // #299: not natively serializable → the encoder's default() hook;
        // its result is encoded in turn (still under the circular check).
        enter(o);
        const out = encode((($r) => __pyFnCall(__pyExcHost($r.default), $r, o))(enc || __JSON_BASE), level);
        leave(o);
        return out;
    };
    return encode(obj, 0);
}

const __JSON_BASE = new JSONEncoder();

export function dumps(obj, kw = {}) {
    const { cls, default: dflt } = kw;
    let enc = null;
    // #299: `cls=` names an encoder class - instantiate it and use its
    // default() for non-serializable objects (CPython semantics). A bare
    // `default=` callable wraps into a base encoder the way CPython's
    // dumps(default=fn) does.
    if (cls != null) enc = new cls(dflt !== undefined ? { default: dflt } : undefined);
    else if (typeof dflt === "function") enc = new JSONEncoder({ default: dflt });
    return __dumps(obj, kw, enc);
}

// I5 (spec 15-10-26-lib-bigint-completion): THE number-token rule, by the token's TEXT, as
// CPython's decoder decides: an integer token is `int(token)` (exact under the I2 representation,
// CPython's ValueError past the digit limit: the text->int authority, ONE limit cell); any other
// number token is `float(token)`, boxed by __pyF when integer-valued (`1.0`, `1e16`, `-0.0`), so it
// never reads back as an int (I1). JSON.parse cannot tell `1.0` from `1`, and is exact for an integer
// token only while the value is a safe integer, so the parsed value decides first (one walk, no
// text work on the common path): a document needs the rule only when it holds an unsafe or
// non-finite number, or an integer-valued number in a text that holds an integer-valued FLOAT token.
// Such a document keeps JSON.parse's structure and has just those number tokens PATCHED in place
// (__jsonPatch); the document-order parser (__jsonOrdered) is the fallback when the text and the
// parsed value disagree in shape or key order (a duplicate key, an array-index key, an escaped key).
//
// Linear time, always (review r1 B1, and the ffd5130a fix: an unanchored digit regex over the raw
// text backtracked quadratically on a long digit run inside a string, so json.loads of untrusted
// input hung). The one regex here is a candidate filter, /\.0+(?![0-9])|[eE][0-9+-]/: its first arm
// starts only at a '.' and its `0+` can give back only the zero run after that '.', and its second
// arm is two fixed code units, so each code unit is examined O(1) times. A float token is
// integer-valued only if its fraction is all zeros (`36.0`) or it has an exponent (`1e5`, `1.5E+3`),
// so a text with no candidate holds no integer-valued float token (`true`/`false`/`null` and plain
// decimals such as `2.5` never match). String literals are skipped NATIVELY (indexOf of the next
// quote plus a backslash-parity check), never by a per-code-unit loop. Paired controls:
// tests/differential/bigint/json_linear_control.py (a backtracking-scan mutant goes RED) and the
// json_loads_* V-B10 cells (bench/json_docs.py; each within 1.2x of main).
const __JSON_CANDIDATE_ANY = /\.0+(?![0-9])|[eE][0-9+-]/;
const __JSON_CANDIDATE = /\.0+(?![0-9])|[eE][0-9+-]/g;
// The index just past the closing quote of the string literal opened at q (the text is
// JSON.parse-validated, so it is terminated). A quote closes the literal iff an EVEN number of
// backslashes precedes it; each backslash run is counted once (it ends at its own quote).
function __jsonStrEnd(text, q) {
    let j = q;
    for (;;) {
        j = text.indexOf('"', j + 1);
        let k = j - 1;
        while (text.charCodeAt(k) === 92) k--;
        if ((j - 1 - k) % 2 === 0) return j + 1;
    }
}
function __jsonNumUnit(d) { // a number token's code units: digits - + . e E
    return (d >= 48 && d <= 57) || d === 45 || d === 43 || d === 46 || d === 101 || d === 69;
}
function __jsonHasIntegralFloatToken(text) {
    // a float token holds '.', 'e' or 'E': three single-code-unit native searches clear an int-only
    // text without the (slower) regex pass; otherwise one native regex pass finds no candidate
    if (text.indexOf(".") < 0 && text.indexOf("e") < 0 && text.indexOf("E") < 0) return false;
    if (!__JSON_CANDIDATE_ANY.test(text)) return false;
    const re = __JSON_CANDIDATE;
    const n = text.length;
    let i = 0; // outside every string literal; every literal that opens before i is skipped
    re.lastIndex = 0;
    let m;
    while ((m = re.exec(text)) !== null) {
        const p = m.index;
        if (p < i) { re.lastIndex = i; continue; }
        for (;;) { // skip each string literal that opens before the candidate
            const q = text.indexOf('"', i);
            if (q < 0 || q > p) break;
            i = __jsonStrEnd(text, q);
        }
        if (i > p) { re.lastIndex = i; continue; } // the candidate is inside a string literal
        let t = p; // else it is inside a number token: the token's bounds
        while (t > i && __jsonNumUnit(text.charCodeAt(t - 1))) t--;
        let e = p;
        while (e < n && __jsonNumUnit(text.charCodeAt(e))) e++;
        if (Number.isInteger(Number(text.slice(t, e)))) return true;
        i = e;
        re.lastIndex = e;
    }
    return false;
}
// The string-dense check: one pass over the (validated) text that skips each string literal
// natively and inspects only number tokens; a number token is a float token iff it holds '.', 'e'
// or 'E'. Each code unit outside a string is examined O(1) times.
function __jsonTokenScan(text) {
    const n = text.length;
    let i = 0;
    while (i < n) {
        const c = text.charCodeAt(i);
        if (c === 34) { i = __jsonStrEnd(text, i); continue; }
        if (c === 45 || (c >= 48 && c <= 57)) {
            const t = i;
            let isFloat = false;
            let d;
            i++;
            while (i < n && __jsonNumUnit(d = text.charCodeAt(i))) {
                if (d === 46 || d === 101 || d === 69) isFloat = true;
                i++;
            }
            if (isFloat && Number.isInteger(Number(text.slice(t, i)))) return true;
            continue;
        }
        i++;
    }
    return false;
}
// Patch the rule's tokens onto JSON.parse's value v0, walking the text and the value in lockstep
// (document order). Returns the patched value, or undefined when they disagree: an object whose
// member keys in text order are not exactly Object.keys (a duplicate key, an array-index key, a
// key spelled with an escape), or any shape mismatch. Before a disagreement only the parsed tree
// is touched, and the caller then discards it. Each code unit is examined O(1) times.
function __jsonPatch(text, v0) {
    const n = text.length;
    let i = 0;
    let ok = true;
    const ws = () => {
        let c;
        while (i < n && ((c = text.charCodeAt(i)) === 32 || c === 9 || c === 10 || c === 13)) i++;
    };
    const val = (v) => {
        ws();
        const c = text.charCodeAt(i);
        if (c === 123) { // {
            if (typeof v !== "object" || v === null || Array.isArray(v)) { ok = false; return v; }
            i++;
            ws();
            if (text.charCodeAt(i) === 125) { i++; return v; }
            let more = true; // the text holds another member
            for (const key in v) { // the parsed keys, in enumeration order
                if (!more) { ok = false; return v; }
                ws();
                const L = key.length;
                if (!text.startsWith(key, i + 1) || text.charCodeAt(i + 1 + L) !== 34) { ok = false; return v; }
                i += L + 2;
                ws();
                i++; // ':'
                const x = v[key];
                const y = val(x);
                if (!ok) return v;
                if (!Object.is(y, x)) { // an own data property in place (never the `__proto__` setter); Object.is: the int 0 replacing -0
                    Object.defineProperty(v, key, { value: y, writable: true, enumerable: true, configurable: true });
                }
                ws();
                more = text.charCodeAt(i++) === 44;
            }
            if (more) ok = false; // more members than keys: a duplicate key
            return v;
        }
        if (c === 91) { // [
            if (!Array.isArray(v)) { ok = false; return v; }
            i++;
            ws();
            if (text.charCodeAt(i) === 93) { i++; return v; }
            let k = 0;
            for (;;) {
                if (k >= v.length) { ok = false; return v; }
                const x = v[k];
                const y = val(x);
                if (!ok) return v;
                if (!Object.is(y, x)) v[k] = y; // Object.is: the int 0 replacing -0
                k++;
                ws();
                if (text.charCodeAt(i++) === 44) continue;
                if (k !== v.length) ok = false;
                return v;
            }
        }
        if (c === 34) { // a string literal
            if (typeof v !== "string") ok = false;
            i = __jsonStrEnd(text, i);
            return v;
        }
        const t = i; // a number token, or true/false/null
        let isFloat = false;
        let d;
        while (i < n && (d = text.charCodeAt(i)) !== 44 && d !== 93 && d !== 125 && d !== 32 && d !== 9
            && d !== 10 && d !== 13) {
            if (d === 46 || d === 101 || d === 69) isFloat = true;
            i++;
        }
        if (typeof v !== "number") return v;
        if (!(v <= 9007199254740991 && v >= -9007199254740991) || (isFloat && Number.isInteger(v)) || (v === 0 && 1 / v < 0)) {
            return __jsonScalarToken(text.slice(t, i)); // I5: THE number-token rule
        }
        return v;
    };
    const r = val(v0);
    return ok ? r : undefined;
}
const __JSON_INT_TOKEN = /^-?(?:0|[1-9]\d*)$/;
function __jsonScalarToken(tok) {
    // `+ 0`: the int token `-0` is the int 0 (_match_number_unicode -> PyLong_FromString), never -0
    if (__JSON_INT_TOKEN.test(tok)) return tok.length > 15 ? __pyIntFromDec(tok) : Number(tok) + 0;
    if (tok === "true") return true;
    if (tok === "false") return false;
    if (tok === "null") return null;
    return __pyF(Number(tok)); // a float token (JSON's number grammar is a JS numeric literal)
}
// One walk over the parsed value, no per-element call, returning bits: 1 = an integer-valued number
// (it needs the rule iff the text holds an integer-valued float token); 2 = an unsafe or non-finite
// number (always needs the rule; the walk stops there, so bit 4 is then unknown); 4 = an object
// whose FIRST key is an array index (#490s R-D: JS enumerates array-index keys first, so the first
// key is the only one to test). A number needs bit 2 when it is NaN, infinite, -0 (only its token
// tells the int 0 `-0` from the float `-0.0`) or past
// +-(2**53 - 1): JSON.parse is exact for an integer token only within that bound (the
// token-exactness bound, not a representation decision: the value keeps operators.js's
// representation either way; a double past it is always integer-valued). The walk also counts the
// container members it visits (__jsonMembers): the density measure that picks loads's cheaper
// exact check.
// The walk visits every container of JSON.parse's tree (it does not stop at a bit-2 number; the bits it returns are
// the same), and gives each its creation stamp there: every container below the root was allocated by the parse
// (`Modules/_json.c:_parse_object_unicode` / `_parse_array_unicode` -> `PyDict_New` / `PyList_New`; `_PyObject_Init`
// types an object once, in its allocator), so no code has seen it: the unchecked writers of the list and dict
// families stamp it (the families `has` tests first for an array and for an object).
let __jsonMembers = 0;
function __jsonNumScan(v) {
    if (typeof v === "number") {
        if (!(v <= 9007199254740991 && v >= -9007199254740991) || (v === 0 && 1 / v < 0)) return 2;
        return Number.isInteger(v) ? 1 : 0;
    }
    if (typeof v !== "object" || v === null) return 0;
    const r = __jsonScanStamp(v);
    return r & 2 ? 2 : r;
}
function __jsonScanStamp(v) {
    let r = 0;
    if (Array.isArray(v)) {
        __PY_STAMP_json.list(v);
        __jsonMembers += v.length;
        for (let i = 0; i < v.length; i++) {
            const x = v[i];
            if (typeof x === "number") {
                if (!(x <= 9007199254740991 && x >= -9007199254740991) || (x === 0 && 1 / x < 0)) r |= 2;
                else if ((r & 1) === 0 && Number.isInteger(x)) r |= 1;
            } else if (typeof x === "object" && x !== null) {
                r |= __jsonScanStamp(x);
            }
        }
        return r;
    }
    __PY_STAMP_json.dict(v);
    let first = true;
    let c = 0;
    for (const key in v) {
        if (first) {
            first = false;
            if (__jsonIsIndexKey(key)) r |= 4;
        }
        const x = v[key];
        c++;
        if (typeof x === "number") {
            if (!(x <= 9007199254740991 && x >= -9007199254740991) || (x === 0 && 1 / x < 0)) r |= 2;
            else if ((r & 1) === 0 && Number.isInteger(x)) r |= 1;
        } else if (typeof x === "object" && x !== null) {
            r |= __jsonScanStamp(x);
        }
    }
    __jsonMembers += c;
    return r;
}
// ── json.JSONDecodeError and THE parse-failure authority ─────────────────────────────────────────
// CPython's json.decoder.JSONDecodeError: a ValueError subclass carrying msg / doc / pos / lineno /
// colno, str(e) = "<msg>: line L column C (char P)". `pos` is a CODE-POINT index into `doc` (a str's
// index); lineno/colno follow decoder.py: lineno = doc.count('\n', 0, pos) + 1, colno = pos -
// doc.rfind('\n', 0, pos).
export class JSONDecodeError extends ValueError {
    static __name__ = "JSONDecodeError";
    static { __PY_STAMP_json.own(this); } // the creation stamp of the class object (`type_new`)
    constructor(msg, doc, pos) {
        // decoder.py reads doc.count / doc.rfind: a non-str doc is CPython's AttributeError there
        if (typeof doc !== "string") throw new AttributeError(`'${__pyTypeName(doc)}' object has no attribute 'count'`);
        const d = doc;
        const p = Number(pos);
        const u = __jsonCpToUnit(d, p);
        let lineno = 1;
        for (let k = __pyFnCall(__pyExcHost(d.indexOf), d, "\n"); k >= 0 && k < u; k = __pyFnCall(__pyExcHost(d.indexOf), d, "\n", k + 1)) lineno++;
        const nl = u > 0 ? __pyFnCall(__pyExcHost(d.lastIndexOf), d, "\n", u - 1) : -1;
        const colno = p - (nl < 0 ? -1 : __jsonUnitToCp(d, nl));
        // Lib/json/decoder.py JSONDecodeError.__init__: `'%s: line %d column %d (char %d)' % (msg, lineno, colno, pos)`
        // (THE `%` operator of str: `%s` is str(msg), `%d` the int of each number)
        super(pyStrMod("%s: line %d column %d (char %d)", pyTuple(msg, lineno, colno, pos)));
        this.msg = msg;
        this.doc = doc;
        this.pos = pos;
        this.lineno = lineno;
        this.colno = colno;
    }
}
// UTF-16 index <-> code-point index (a well-formed surrogate pair is ONE code point, as in a str).
function __jsonUnitToCp(s, u) {
    let cp = u;
    for (let k = 0; k + 1 < u; k++) {
        const c = __pyFnCall(__pyExcHost(s.charCodeAt), s, k);
        if (c >= 0xD800 && c <= 0xDBFF) {
            const d = __pyFnCall(__pyExcHost(s.charCodeAt), s, k + 1);
            if (d >= 0xDC00 && d <= 0xDFFF) { cp--; k++; }
        }
    }
    return cp;
}
function __jsonCpToUnit(s, cp) {
    let u = 0;
    let i = 0;
    for (; i < cp && u < s.length; i++) {
        const c = __pyFnCall(__pyExcHost(s.charCodeAt), s, u);
        const d = __pyFnCall(__pyExcHost(s.charCodeAt), s, u + 1);
        u += (c >= 0xD800 && c <= 0xDBFF && d >= 0xDC00 && d <= 0xDFFF) ? 2 : 1;
    }
    return u + (cp - i); // a pos past the end stays past it
}
// The CPython 3.14 decoder (_json.c's scanner + decoder.py's decode / loads), as a VALIDATOR: the
// FIRST fault of the text, [msg, UTF-16 index], or null when CPython accepts the text. It runs only
// after JSON.parse refused the text (the valid-document path never reaches it). Messages and
// positions are CPython's, derived from the text itself (never from the host's error message, whose
// format differs across engines). Linear time and constant stack: one forward pass, an explicit
// container stack instead of recursion, no regex. Documented limit: CPython's recursion bound on
// deep nesting (RecursionError) is not modelled.
function __jsonDigit(c) { return c >= 48 && c <= 57; }
function __jsonHex(c) { return (c >= 48 && c <= 57) || (c >= 65 && c <= 70) || (c >= 97 && c <= 102); }
function __jsonFault(s) {
    const n = s.length;
    if (n > 0 && __pyFnCall(__pyExcHost(s.charCodeAt), s, 0) === 0xFEFF) return ["Unexpected UTF-8 BOM (decode using utf-8-sig)", 0];
    let fault = null;
    const fail = (msg, at) => { fault = [msg, at]; return -1; };
    const ws = (i) => {
        let c;
        while (i < n && ((c = __pyFnCall(__pyExcHost(s.charCodeAt), s, i)) === 32 || c === 9 || c === 10 || c === 13)) i++;
        return i;
    };
    // scanstring_unicode: `end` is just past the opening quote; the index past the closing quote
    const str = (end) => {
        const begin = end - 1;
        for (;;) {
            let next = end;
            let c = 0;
            for (; next < n; next++) {
                c = __pyFnCall(__pyExcHost(s.charCodeAt), s, next);
                if (c === 34 || c === 92) break;
                if (c <= 0x1f) return fail("Invalid control character at", next);
            }
            if (c !== 34 && c !== 92) return fail("Unterminated string starting at", begin);
            next++;
            if (c === 34) return next;
            if (next === n) return fail("Unterminated string starting at", begin);
            c = __pyFnCall(__pyExcHost(s.charCodeAt), s, next);
            if (c !== 117) { // a one-character escape
                end = next + 1;
                if (!(c === 34 || c === 92 || c === 47 || c === 98 || c === 102 || c === 110 || c === 114
                    || c === 116)) return fail("Invalid \\escape", end - 2);
                continue;
            }
            next++; // \uXXXX
            end = next + 4;
            if (end > n) return fail("Invalid \\uXXXX escape", next - 1);
            let cu = 0;
            for (; next < end; next++) {
                const d = __pyFnCall(__pyExcHost(s.charCodeAt), s, next);
                if (!__jsonHex(d)) return fail("Invalid \\uXXXX escape", end - 5);
                cu = (cu << 4) | (d <= 57 ? d - 48 : (d | 32) - 87);
            }
            if (cu >= 0xD800 && cu <= 0xDBFF && end + 6 < n && __pyFnCall(__pyExcHost(s.charCodeAt), s, next++) === 92
                && __pyFnCall(__pyExcHost(s.charCodeAt), s, next++) === 117) { // a surrogate pair's second half
                end += 6;
                for (; next < end; next++) {
                    if (!__jsonHex(__pyFnCall(__pyExcHost(s.charCodeAt), s, next))) return fail("Invalid \\uXXXX escape", end - 5);
                }
            }
        }
    };
    // an object member's key and ':' (the caller skipped the whitespace before it); the index of its value
    const key = (i) => {
        if (i >= n || __pyFnCall(__pyExcHost(s.charCodeAt), s, i) !== 34) return fail("Expecting property name enclosed in double quotes", i);
        i = str(i + 1);
        if (i < 0) return -1;
        i = ws(i);
        if (i >= n || __pyFnCall(__pyExcHost(s.charCodeAt), s, i) !== 58) return fail("Expecting ':' delimiter", i);
        return ws(i + 1);
    };
    // _match_number_unicode: the index past the number token at i, or -1 (no number: StopIteration)
    const num = (i) => {
        const last = n - 1;
        if (__pyFnCall(__pyExcHost(s.charCodeAt), s, i) === 45) {
            i++;
            if (i > last) return -1;
        }
        const c = __pyFnCall(__pyExcHost(s.charCodeAt), s, i);
        if (c >= 49 && c <= 57) {
            i++;
            while (i <= last && __jsonDigit(__pyFnCall(__pyExcHost(s.charCodeAt), s, i))) i++;
        } else if (c === 48) {
            i++;
        } else {
            return -1;
        }
        if (i < last && __pyFnCall(__pyExcHost(s.charCodeAt), s, i) === 46 && __jsonDigit(__pyFnCall(__pyExcHost(s.charCodeAt), s, i + 1))) {
            i += 2;
            while (i <= last && __jsonDigit(__pyFnCall(__pyExcHost(s.charCodeAt), s, i))) i++;
        }
        if (i < last && (__pyFnCall(__pyExcHost(s.charCodeAt), s, i) === 101 || __pyFnCall(__pyExcHost(s.charCodeAt), s, i) === 69)) {
            const e0 = i;
            i++;
            if (i < last && (__pyFnCall(__pyExcHost(s.charCodeAt), s, i) === 45 || __pyFnCall(__pyExcHost(s.charCodeAt), s, i) === 43)) i++;
            while (i <= last && __jsonDigit(__pyFnCall(__pyExcHost(s.charCodeAt), s, i))) i++;
            if (!__jsonDigit(__pyFnCall(__pyExcHost(s.charCodeAt), s, i - 1))) i = e0;
        }
        return i;
    };
    const stack = []; // the open containers: 123 '{' / 91 '['
    let i = ws(0);
    for (;;) {
        // a value at i (whitespace already skipped)
        if (i >= n) return ["Expecting value", i];
        const c = __pyFnCall(__pyExcHost(s.charCodeAt), s, i);
        if (c === 34) {
            i = str(i + 1);
            if (i < 0) return fault;
        } else if (c === 123) {
            i = ws(i + 1);
            if (i < n && __pyFnCall(__pyExcHost(s.charCodeAt), s, i) === 125) {
                i++;
            } else {
                stack.push(123);
                i = key(i);
                if (i < 0) return fault;
                continue;
            }
        } else if (c === 91) {
            i = ws(i + 1);
            if (i < n && __pyFnCall(__pyExcHost(s.charCodeAt), s, i) === 93) {
                i++;
            } else {
                stack.push(91);
                continue;
            }
        } else if (c === 110 && __pyFnCall(__pyExcHost(s.startsWith), s, "null", i)) i += 4;
        else if (c === 116 && __pyFnCall(__pyExcHost(s.startsWith), s, "true", i)) i += 4;
        else if (c === 102 && __pyFnCall(__pyExcHost(s.startsWith), s, "false", i)) i += 5;
        else if (c === 78 && __pyFnCall(__pyExcHost(s.startsWith), s, "NaN", i)) i += 3;
        else if (c === 73 && __pyFnCall(__pyExcHost(s.startsWith), s, "Infinity", i)) i += 8;
        else if (c === 45 && __pyFnCall(__pyExcHost(s.startsWith), s, "-Infinity", i)) i += 9;
        else {
            const e = num(i);
            if (e < 0) return ["Expecting value", i];
            i = e;
        }
        // a value ended at i: close the containers it completes, then expect the next value
        for (;;) {
            if (stack.length === 0) {
                i = ws(i);
                return i === n ? null : ["Extra data", i];
            }
            i = ws(i);
            const obj = stack[stack.length - 1] === 123;
            const close = obj ? 125 : 93;
            if (i < n && __pyFnCall(__pyExcHost(s.charCodeAt), s, i) === close) {
                i++;
                stack.pop();
                continue;
            }
            if (i >= n || __pyFnCall(__pyExcHost(s.charCodeAt), s, i) !== 44) return ["Expecting ',' delimiter", i];
            const comma = i;
            i = ws(i + 1);
            if (i < n && __pyFnCall(__pyExcHost(s.charCodeAt), s, i) === close) {
                return [`Illegal trailing comma before end of ${obj ? "object" : "array"}`, comma];
            }
            if (obj) {
                i = key(i);
                if (i < 0) return fault;
            }
            break;
        }
    }
}
// json.loads' argument rule (CPython json/__init__.py): a str is the document; bytes / bytearray are
// decoded with detect_encoding's codec and 'surrogatepass'; anything else is CPython's TypeError.
// Never JSON.parse's ToString coercion (`loads(123)` -> 123, `loads(None)` -> None, `loads(["[1]"])`).
function __jsonArgText(s) {
    const kind = __pyBytesKind(s);
    if (kind === null) {
        throw new TypeError_(`the JSON object must be str, bytes or bytearray, not ${__pyTypeName(s)}`);
    }
    const enc = __jsonDetectEncoding(s);
    if (enc === "utf-8" || enc === "utf-8-sig") return __pyBytesDecode(s, enc, "surrogatepass");
    return __jsonDecodeWide(s, enc);
}
// json.detect_encoding, verbatim
function __jsonDetectEncoding(b) {
    const n = b.length;
    const at = (...xs) => n >= xs.length && __pyFnCall(__pyExcHost(xs.every), xs, (x, i) => b[i] === x);
    if (at(0x00, 0x00, 0xfe, 0xff) || at(0xff, 0xfe, 0x00, 0x00)) return "utf-32";
    if (at(0xfe, 0xff) || at(0xff, 0xfe)) return "utf-16";
    if (at(0xef, 0xbb, 0xbf)) return "utf-8-sig";
    if (n >= 4) {
        if (!b[0]) return b[1] ? "utf-16-be" : "utf-32-be";
        if (!b[1]) return b[2] || b[3] ? "utf-16-le" : "utf-32-le";
    } else if (n === 2) {
        if (!b[0]) return "utf-16-be";
        if (!b[1]) return "utf-16-le";
    }
    return "utf-8";
}
// utf-16 / utf-32 under 'surrogatepass' (every surrogate passes): the codec errors left are a truncated
// tail and (utf-32) a code point past 0x10FFFF, with CPython's messages; a BOM form picks the
// endianness from its BOM, drops it, and reports as the resolved codec (`'utf-16-le' codec ...`).
function __jsonDecodeWide(b, enc) {
    const w = __pyFnCall(__pyExcHost(enc.startsWith), enc, "utf-32") ? 4 : 2;
    let i = 0;
    let le;
    if (enc === "utf-16" || enc === "utf-32") {
        le = b[0] === 0xff;
        i = w;
    } else {
        le = __pyFnCall(__pyExcHost(enc.endsWith), enc, "-le");
    }
    const codec = `utf-${w * 8}-${le ? "le" : "be"}`;
    const n = b.length;
    const fault = (p, e, why) => {
        return new UnicodeDecodeError(codec, b, p, e, why);
    };
    let out = "";
    for (; i + w <= n; i += w) {
        let cp = 0;
        for (let k = 0; k < w; k++) cp = cp * 256 + b[le ? i + w - 1 - k : i + k];
        if (cp > 0x10ffff) throw fault(i, i + w, "code point not in range(0x110000)");
        out += String.fromCodePoint(cp);
    }
    if (i < n) throw fault(i, n, "truncated data");
    return out;
}
// THE parse-failure authority of every parse entry (loads, and load through it; the bigint
// document-order / token-patch paths only ever see text JSON.parse accepted): JSON.parse refused
// `s`. A CPython fault is CPython's JSONDecodeError; a text CPython ACCEPTS that the host refused
// holds the NaN / Infinity / -Infinity constants (CPython's only extension over RFC 8259), which the
// document-order parser reads as floats. Anything else (a non-str argument) keeps the host error.
function __jsonParseFailed(s, err) {
    const f = __jsonFault(s);
    if (f !== null) throw new JSONDecodeError(f[0], s, __jsonUnitToCp(s, f[1]));
    if (!(err instanceof SyntaxError)) throw err;
    return __jsonOrdered(s);
}
// The value `loads` returns was allocated by the parse (`Modules/_json.c:scan_once_unicode` -> `PyList_New` /
// `PyDict_New` for every array / object): each container is stamped before the program can observe it.
function __jsonStampTree(v) {
    if (v === null || typeof v !== "object") return v;
    __PY_STAMP_json.own(v);
    if (Array.isArray(v)) { for (let i = 0; i < v.length; i++) __jsonStampTree(v[i]); }
    else if (!(v instanceof Map)) { for (const k of Object.keys(v)) __jsonStampTree(v[k]); }
    else { for (const x of v.values()) __jsonStampTree(x); }
    return v;
}
export function loads(s) {
    // U-1b (spec R1′): JSON cannot hold a callable, so a parsed object never
    // needs the dict brand — JSON.parse's plain objects ARE Python dicts
    // (exempt producer, recorded in the spec).
    if (typeof s !== "string") s = __jsonArgText(s); // CPython's argument rule (never JSON.parse's coercion)
    let v;
    try {
        v = JSON.parse(s);
    } catch (err) {
        return __jsonStampTree(__jsonParseFailed(s, err));
    }
    __jsonMembers = 0;
    const scan = __jsonNumScan(v);
    // #490s R-D: JSON.parse builds plain objects that enumerate ARRAY-INDEX
    // keys ("0", "1", …) FIRST; CPython keeps document order. When any object
    // in the result holds such a key, rebuild the value in document order
    // through the order-recording write primitive (the text is already
    // validated by JSON.parse, so the rebuild never sees malformed input); the
    // rebuild applies the I5 number-token rule too.
    // (every container of `v` is stamped by the scan; the patch below replaces numbers only, with ints and float
    // boxes the float constructor stamps)
    if (scan === 0) return v;
    const text = String(s);
    if (scan & 4) return __jsonStampTree(__jsonOrdered(text));
    // I5: the number-token rule (see above). Two exact, linear checks; the cheaper one for this
    // document runs. A token-dense text takes the candidate scan (one native regex pass, about
    // 1 ns per code unit); a string-dense one (more than 128 code units per member, e.g. text
    // bodies) takes the token scan, which skips each string literal natively, so its cost is per
    // token, never per code unit of a string.
    if (scan === 1) {
        const dense = text.length > 128 * __jsonMembers;
        if (!(dense ? __jsonTokenScan(text) : __jsonHasIntegralFloatToken(text))) return v;
    }
    const r = __jsonPatch(text, v);
    if (r === undefined) return __jsonStampTree(__jsonOrdered(text)); // a duplicate / escaped key: document order
    // bit 4 is unknown after an early bit-2 stop: the R-D test on the patched value
    if ((scan & 2) && typeof r === "object" && r !== null && __jsonHasIndexKey(r)) return __jsonStampTree(__jsonOrdered(text));
    return r;
}
function __jsonIsIndexKey(k) {
    const n = k.length;
    if (n === 0 || n > 10) return false;
    const c0 = __pyFnCall(__pyExcHost(k.charCodeAt), k, 0);
    if (c0 < 48 || c0 > 57) return false;
    if (c0 === 48) return n === 1;
    for (let i = 1; i < n; i++) {
        const c = __pyFnCall(__pyExcHost(k.charCodeAt), k, i);
        if (c < 48 || c > 57) return false;
    }
    return Number(k) < 4294967295;
}
function __jsonHasIndexKey(v) {
    if (Array.isArray(v)) {
        for (let i = 0; i < v.length; i++) {
            const x = v[i];
            if (typeof x === "object" && x !== null && __jsonHasIndexKey(x)) return true;
        }
        return false;
    }
    let first = true;
    for (const k in v) {
        if (first) {
            first = false;
            if (__jsonIsIndexKey(k)) return true;
        }
        const x = v[k];
        if (typeof x === "object" && x !== null && __jsonHasIndexKey(x)) return true;
    }
    return false;
}
function __jsonOrdered(text) {
    // The document-order parser (the text is already validated by JSON.parse). Shared by the two
    // triggers that need the token text: #490s R-D (an object holding an array-index key) and I5 (the
    // number-token rule). Every object is written through the order-recording dict write authority.
    let i = 0;
    const n = text.length;
    const ws = () => {
        let c;
        while (i < n && ((c = __pyFnCall(__pyExcHost(text.charCodeAt), text, i)) === 32 || c === 9 || c === 10 || c === 13)) i++;
    };
    const str = () => {
        let j = i + 1;
        let esc = false;
        let c;
        while ((c = __pyFnCall(__pyExcHost(text.charCodeAt), text, j)) !== 34) {
            if (c === 92) { esc = true; j += 2; } else j += 1;
        }
        const r = esc ? JSON.parse(__pyFnCall(__pyExcHost(text.slice), text, i, j + 1)) : __pyFnCall(__pyExcHost(text.slice), text, i + 1, j);
        i = j + 1;
        return r;
    };
    const val = () => {
        ws();
        const c = __pyFnCall(__pyExcHost(text.charCodeAt), text, i);
        if (c === 123) { // {
            i++;
            ws();
            const o = __pyNewDict();
            if (__pyFnCall(__pyExcHost(text.charCodeAt), text, i) === 125) { i++; return o; }
            for (;;) {
                ws();
                const k = str();
                ws();
                i++; // ':'
                __pyDictWrite(o, k, val()); // duplicate key: last value, first position (CPython)
                ws();
                if (__pyFnCall(__pyExcHost(text.charCodeAt), text, i++) === 44) continue;
                return o;
            }
        }
        if (c === 91) { // [
            i++;
            const a = [];
            ws();
            if (__pyFnCall(__pyExcHost(text.charCodeAt), text, i) === 93) { i++; return a; }
            for (;;) {
                a.push(val());
                ws();
                if (__pyFnCall(__pyExcHost(text.charCodeAt), text, i++) === 44) continue;
                return a;
            }
        }
        if (c === 34) return str();
        let j = i;
        let d;
        while (j < n && (d = __pyFnCall(__pyExcHost(text.charCodeAt), text, j)) !== 44 && d !== 93 && d !== 125 && d !== 32 && d !== 9
            && d !== 10 && d !== 13) j++;
        const r = __jsonScalarToken(__pyFnCall(__pyExcHost(text.slice), text, i, j)); // I5: THE number-token rule
        i = j;
        return r;
    };
    return val();
}

export function dump(obj, file) {
    throw new Error("json.dump() requires file I/O — use json.dumps() in browser");
}

export function load(file) {
    // CPython: `loads(fp.read())` -- the one parse entry, so a fault is the same JSONDecodeError
    if (file != null && typeof file.read === "function") return loads(__pyFnCall(__pyExcHost(file.read), file));
    throw new AttributeError(`'${__pyTypeName(file)}' object has no attribute 'read'`);
}

// #490/#513 (R1.8): stamp every export — and its exported classes' methods —
// with its binding gate: a CPython signature (keywords bind through the ONE
// binder), a keyword-consumer flag, or nothing (keywords are LOUD, #513).
// The module's OWN namespace is walked, so a new export is stamped too.
import * as __pyStdlibSelf from "./json.js";
import { __pyStdlibStamp } from "../runtime.js";
__pyStdlibStamp("json", __pyStdlibSelf, {}, ["dumps(cls, default, indent, sort_keys, separators, ensure_ascii)", "dump", "JSONEncoder(default, indent, sort_keys, separators, ensure_ascii)"]);

//# sourceMappingURL=json.js.map
