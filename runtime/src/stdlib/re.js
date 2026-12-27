// PythScribe standard library: re module
// Maps Python re functions to JavaScript RegExp
import { __pyExcHost, __pyFnCall } from "../runtime.js"; // THE Python-call authority

import { IndexError, NotImplementedError, TypeError, ValueError, OverflowError, __pyNewDict, __pyDictWrite, __pyTypeName, __pyBytesKind, __pyUnbox, __pyKeyHashAt, __pyCall, pyCallable, pyHash } from "../runtime.js";
import { pyRepr, __pyAsIndexInt } from "../operators.js";
import { PythscribeRefused } from "../refused.js";

// the creation stamp shared by every runtime copy (runtime.js `__pyMade`)
export const __PY_STAMP_re = ((k, make) => { const g = globalThis, v = g[k]; if (v !== undefined && v !== null) return v; const s = make(); try { g[k] = s; } catch { /* a global that takes no new property (non-extensible, sealed, frozen, the key read-only): this module keeps its own */ } return s; })(Symbol.for("pyths.made.stamp"), () => { // <pyths-made-stamp>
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
export const IGNORECASE = "i";
export const MULTILINE = "m";
export const DOTALL = "s";
export const GLOBAL = "g";
export const I = "i";
export const M = "m";
export const S = "s";

// Non-enumerable tuple marker (local twin of operators.js pyTuple, same
// pattern as collections.js) — subn returns a Python tuple `(result, n)`.
function __tup(items) {
    Object.defineProperty(__PY_STAMP_re.own(items), "__pytuple__", { value: true, enumerable: false });
    return items;
}

// THE flags authority of this module. CPython's flag word (Lib/re/_constants.py):
const _F_I = 2, _F_L = 4, _F_M = 8, _F_S = 16, _F_U = 32, _F_X = 64, _F_DEBUG = 128, _F_A = 256;
const _F_OF_LETTER = { i: _F_I, m: _F_M, s: _F_S };
/** The CPython flag bits of a `flags` argument: this module's own constants (the host letters `re.I` / `re.M` /
 *  `re.S` are), an int, a bool, a BigInt. Anything else is CPython's own TypeError (`flags & SRE_FLAG_LOCALE` in
 *  Lib/re/_parser.py::fix_flags is the first use of the value). */
function _flagBits(flags) {
    if (flags === undefined || flags === 0 || flags === false) return 0;
    if (typeof flags === "string" && flags.length > 0) {
        let bits = 0;
        for (const ch of flags) {
            const b = _F_OF_LETTER[ch];
            if (b === undefined) { bits = -1; break; }
            bits |= b;
        }
        if (bits !== -1) return bits;
    }
    if (flags === true) return 1;
    if (typeof flags === "number" && Number.isInteger(flags) && flags.__pyfloat__ !== true) {
        // a C int (either sign: `-2**31` is the flag word 0x80000000)
        if (flags >= -2147483648 && flags <= 2147483647) return flags | 0;
    }
    if (typeof flags === "bigint" || (typeof flags === "number" && Number.isInteger(flags) && flags.__pyfloat__ !== true)) {
        // an int outside a C int: Lib/re/_parser.py::fix_flags tests the unbounded int FIRST (LOCALE, then ASCII with
        // UNICODE), then `_sre.compile` converts the word to a C int
        const b = BigInt(flags);
        if (b & 4n) throw new ValueError("cannot use LOCALE flag with a str pattern");
        if ((b & 256n) && (b & 32n)) throw new ValueError("ASCII and UNICODE flags are incompatible");
        throw new OverflowError("Python int too large to convert to C int");
    }
    // (`_compile` looks `(type(pattern), pattern, flags)` up in its cache before anything reads the flags: an
    // unhashable flags value fails there, with the dict-key text of the TUPLE)
    try { pyHash(flags); } catch (e) {
        if (e instanceof TypeError) throw new TypeError(`cannot use 'tuple' as a dict key (unhashable type: '${__pyTypeName(flags)}')`);
        throw e;
    }
    throw new TypeError(`unsupported operand type(s) for &: '${__pyTypeName(flags)}' and 'int'`);
}
/** Lib/re/_parser.py::fix_flags for a str pattern, then the engine's flag letters. The engine honours IGNORECASE,
 *  MULTILINE and DOTALL; UNICODE is the str default; a bit CPython does not define is carried and ignored (as in
 *  CPython); VERBOSE, ASCII and DEBUG change what the pattern MEANS or prints, and this engine has no such mode:
 *  they are loud, never dropped. */
function _engineFlags(bits) {
    if (bits === 0) return "";
    if (bits & _F_L) throw new ValueError("cannot use LOCALE flag with a str pattern");
    if ((bits & _F_A) && (bits & _F_U)) throw new ValueError("ASCII and UNICODE flags are incompatible");
    if (bits & (_F_X | _F_A | _F_DEBUG)) {
        const n = bits & _F_X ? "VERBOSE" : bits & _F_A ? "ASCII" : "DEBUG";
        throw new NotImplementedError(`re: the ${n} flag is not supported by PythScribe; it runs on CPython`);
    }
    return (bits & _F_I ? "i" : "") + (bits & _F_M ? "m" : "") + (bits & _F_S ? "s" : "");
}

// Translate Python-only regex syntax to its JS equivalent:
//   (?P<name>...)  ->  (?<name>...)     named group
//   (?P=name)      ->  \k<name>         named backreference
function _translatePattern(src, multiline) {
    // lincint R3: ONE escape- and class-aware scan (the two textual replacements it replaces also rewrote
    // an ESCAPED `\(?P<`). Outside a character class:
    //   $    without MULTILINE: the end of the string, or just before a newline that ends it (CPython SRE_AT_END);
    //        the host's `$` is the end of the input only. With MULTILINE the two engines agree.
    //   \A   the start of the string;  \Z  the end of the string (the host reads them as the letters A / Z)
    //   (?P<name>...) -> (?<name>...);  (?P=name) -> \k<name>
    let out = "";
    const n = src.length;
    for (let i = 0; i < n; i++) {
        const c = src[i];
        if (c === "\\") {
            const d = src[i + 1];
            i++;
            if (d === "A") out += "(?<![\\s\\S])";
            else if (d === "Z") out += "(?![\\s\\S])";
            else out += c + (d === undefined ? "" : d);
            continue;
        }
        if (c === "[") {
            // a character class is copied whole. CPython: a `]` right after `[` or `[^` is a MEMBER (the host would
            // read `[]` as an empty class): it is written escaped. An escape inside the class is two characters.
            let j = i + 1;
            let head = "[";
            if (src[j] === "^") { head += "^"; j++; }
            if (src[j] === "]") { head += "\\]"; j++; }
            const from = j;
            while (j < n && src[j] !== "]") j += src[j] === "\\" ? 2 : 1;
            out += head + src.slice(from, j + 1);
            i = j;
            continue;
        }
        if (c === "$" && !multiline) { out += "(?=\\n?(?![\\s\\S]))"; continue; }
        if (c === "(" && src.startsWith("?P<", i + 1)) { out += "(?<"; i += 3; continue; }
        if (c === "(" && src.startsWith("?P=", i + 1)) {
            const m = /^\(\?P=([A-Za-z_][A-Za-z0-9_]*)\)/.exec(src.slice(i));
            if (m !== null) { out += "\\k<" + m[1] + ">"; i += m[0].length - 1; continue; }
        }
        out += c;
    }
    return out;
}

// #554: THE type authority of this module. Every exported function and every Pattern method routes its
// (pattern, subject) through `_checkTypes` before anything stringifies them, in CPython's order:
//   1. the PATTERN (`_checkPattern`; CPython's `_compile` looks the key `(type(pattern), pattern, flags)` up in its
//      cache first): hashing that key goes through the runtime's dict-key hash authority `__pyKeyHashAt` (b8a),
//      so an unhashable pattern (a bytearray, a list, a `class SH(str): __hash__ = None`, ...) raises
//      `cannot use 'tuple' as a dict key (unhashable type: '<T>')` and a `__hash__` raising its own TypeError
//      raises `cannot use 'tuple' as a dict key (<its message>)`, whatever the subject; any other value that is not
//      a str, a bytes, a compiled Pattern (or a host RegExp) raises `first argument must be string or compiled
//      pattern` (before: `String(None)` matched the text "null");
//   2. (sub / subn only) the REPL (`_checkRepl`, b8r3): CPython's `pattern_subx` classifies it before the subject;
//   3. the SUBJECT (`_checkSubject`, when there is one): not a str / bytes-like -> `expected string or bytes-like
//      object, got '<T>'` (before: `re.search("a", None)` returned None);
//   4. str/bytes MIXING: CPython's own TypeErrors; a bytes pattern on a bytes subject is the documented LOUD refusal
//      (NotImplementedError; regex spec requirements §4.8: the runtime bytes <-> engine boundary is unspecified until
//      the UCS1 path lands) -- except a str `repl` on it (b8r3, D-B8-re): a TypeError, see `_subImpl`.
// b8r2 BLOCKER: every kind test goes through a runtime authority -- bytes / bytearray through the ONE recognizer
// `__pyBytesKind` (duck-typed), hashability through `__pyKeyHashAt` -- so a value built by the INLINED runtime copy of
// `pyths run` classifies exactly like one built by this package copy. The old `instanceof PyByteArray` named this
// module's import, a different class binding from the inlined program's, so the bytearray arm was dead on `pyths run`.
// Returns the subject's str DATA (a `class S(str)` box unboxed), for the arms that slice / split it.
const BYTES_REFUSAL = "re: bytes patterns are not supported by PythScribe; it runs on CPython";
// #554: the bytes domain of `re` is a REFUSED DOMAIN of the inclusion table (`A:re.*#bytes`): it raises THE
// refusal (a BaseException: `except Exception` never swallows it), never NotImplementedError.
function _bytesRefusal() {
    return new PythscribeRefused("LINC:A:re.*#bytes: re with a bytes pattern or subject is not supported by pythscribe "
        + "(inclusion table; move it to @py / the server)");
}
function _isBytesLike(x) { return __pyBytesKind(x) !== null; }
function _isStr(x) { return typeof __pyUnbox(x) === "string"; }  // a str or a `class S(str)` box
function _checkPattern(pattern) {
    if (pattern instanceof Pattern || pattern instanceof RegExp) return pattern instanceof Pattern ? pattern.pattern : pattern;
    // the cache key `(type(pattern), pattern, flags)`: only the pattern element can fail to hash; a 1-tuple of it
    // fails exactly when the 3-tuple does, with the same message (CPython names the key's type: 'tuple')
    if (typeof pattern !== "string") __pyKeyHashAt(__tup([pattern]), "a dict key");
    if (!_isStr(pattern) && __pyBytesKind(pattern) !== "bytes") {
        throw new TypeError("first argument must be string or compiled pattern");
    }
    return pattern;
}
function _checkSubject(pat, string, refusal) {
    if (string !== undefined && !_isStr(string) && !_isBytesLike(string)) {
        throw new TypeError(`expected string or bytes-like object, got '${__pyTypeName(string)}'`);
    }
    if (_isBytesLike(pat)) {
        if (string !== undefined && !_isBytesLike(string)) {
            throw new TypeError("cannot use a bytes pattern on a string-like object");
        }
        throw refusal !== undefined ? refusal : _bytesRefusal();
    }
    if (string !== undefined && _isBytesLike(string)) {
        throw new TypeError("cannot use a string pattern on a bytes-like object");
    }
    return __pyUnbox(string);
}
function _checkTypes(pattern, string) {
    return _checkSubject(_checkPattern(pattern), string);
}
// b8r3: CPython's `pattern_subx` on the repl, before the subject: a callable, a str or a bytes-like is accepted; any
// other value is handed to `re._compile_template`, an `lru_cache` -- so an unhashable repl raises the hash's own
// TypeError (`unhashable type: 'list'`), and a hashable one fails decoding it as a template:
// `decoding to str: need a bytes-like object, <T> found` (before: `re.sub("a", None, "za")` gave 'znull').
// A callable is the runtime's `callable()` (`pyCallable`): an instance of a class defining `__call__` is one too
// (before: stringified); it is called through `__pyCall`, the runtime's call-through-a-value authority.
function _checkRepl(repl) {
    if (pyCallable(repl) || _isStr(repl) || _isBytesLike(repl)) return;
    pyHash(repl);
    throw new TypeError(`decoding to str: need a bytes-like object, ${__pyTypeName(repl)} found`);
}

function _toRegex(pattern, flags) { return _compiled(pattern, flags)._regex; }

// The compiled form of a pattern: `_regex` (the engine regex `_toRegex` returns) and, for Python pattern text, the
// fields `_engine` reads (`pattern`, `flags`, `_need`, `_plain`, `_k`, `_ure`), its kept choices (`_w`; `_sN` `_sR` `_sU`: the
// last subject's) and `_oneAttempt`'s `_one`. A str pattern's is
// cached by (pattern, flags), `Lib/re/__init__.py::_compile` (`_cache`, `_MAXCACHE` 512), so a module call with a str
// pattern translates and classifies it once. It is kept from its second miss (one of the last 4 missed): a pattern
// used once is built per call, as without the cache, and keeps no compiled form alive.
const _cache = new Map();
const _missed = ["", "", "", ""];
let _missAt = 0;
function _seen(p) {
    if (p === _missed[0] || p === _missed[1] || p === _missed[2] || p === _missed[3]) return true;
    _missed[_missAt] = p; _missAt = (_missAt + 1) & 3;
    return false;
}
function _compiled(pattern, flags) {
    if (pattern instanceof Pattern) {
        // Lib/re/__init__.py::_compile: a compiled pattern takes no flags
        if (_flagBits(flags) !== 0) throw new ValueError("cannot process flags argument with a compiled pattern");
        return pattern._c;
    }
    return _compiledText(pattern, flags); // (kept apart: this function stays small enough to be inlined)
}
function _compiledText(pattern, flags) {
    if (pattern instanceof RegExp) return { _regex: pattern, pattern: null, _need: false };
    const bits = _flagBits(flags), str = typeof pattern === "string";
    let byBits = str ? _cache.get(pattern) : undefined, c = byBits !== undefined ? byBits.get(bits) : undefined;
    if (c !== undefined) return c;
    // 'd' (hasIndices) so Match.start/end/span work for subgroups too.
    const src = String(pattern), fl = _engineFlags(bits) + "d";
    const need = _needU(src);
    c = { _regex: null, pattern: src, flags: bits, _need: need, _plain: false, _r: null, _rcp: false,
        _k: undefined, _ure: undefined, _w: undefined, _sN: 0, _sR: null, _sU: false, _one: undefined,
        _gr: undefined, _gu: undefined };
    try {
        c._regex = new RegExp(_translatePattern(src, (bits & _F_M) !== 0), fl);
    } catch (e) {
        // #734: a range across the BMP boundary is no range of units; the code-point engine is then the pattern's own
        const u = e instanceof SyntaxError && c._need ? (c._ure = _uRegexOf(src, bits)) : null;
        if (u === null) throw e;
        c._regex = u;
    }
    c._plain = !need && (bits & _F_I) === 0 && _listed(src, (bits & _F_M) !== 0);
    c._r = _routeOf(c, src, bits);
    if (str && _seen(pattern)) {
        if (byBits === undefined) {
            if (_cache.size >= 512) _cache.clear();
            _cache.set(pattern, byBits = new Map());
        }
        byBits.set(bits, c);
    }
    return c;
}

// #734: CPython indexes the CODE POINTS of a str (`Modules/_sre/sre.c::getstring`: one `SRE_CHAR` per code point;
// `sre_lib.h::SRE(match)` consumes one per `.` / class / literal step; `sre.c::pattern_new_match` reports code-point
// offsets). The host engine without the `u` flag reads UTF-16 units, so a character outside the BMP is two. The
// engine of a call is chosen from the PATTERN, once per compiled form (`_routeOf`), never by reading the subject: a
// pattern made only of the constructs of `_listed` keeps the regex built above on every subject (none of them takes
// a surrogate, so no step ends inside a pair but a start, which `_execCp` refuses); any other pattern `_translateU`
// ports runs on the `u` engine (one code point per step). Both report positions mapped back to code points (`_cpOf`)
// when asked. What follows `_routeOf` (`_engineOf`) is the per-subject choice kept for re.I with `\w \W \b \B` or a
// back-reference, and for a `pos` / `endpos` window.
const _WIDE = /[^\x00-\xFF]/;
// the last subject `_engine` read (a loop passes one subject many times; `_sN` counts them): has it a unit above U+00FF;
// a surrogate and a host line terminator not "\n" (`_LT`) are read when first asked
let _sS, _sN = 0, _sWide = false, _sSurr, _sLT;
const _IWORD = /\\[wWbB]/;
// host rules not SRE's (`sre_lib.h`), so base's engine: a reference to a group that may take no part (`_OPT`; GROUPREF fails) or under re.I by a character folded otherwise (`_IFOLD`;
// GROUPREF_UNI_IGNORE: lower case), a repeat of an empty first alternative (MAX_UNTIL ends at an empty pass), `.` (`^ $` under re.M) by a line terminator not "\n", a repeat in a window with a surrogate
const _BREF = /\\[1-9]|\(\?P=/, _OPT = /\)[?*+{]|\||\(\?<?!/, _REP0 = /\((?:\?:|\?P<[^>]*>)?\|[^()]*\)[*+{]/, _LT = /[\r\u2028\u2029]/;
const _K = (p, b, q = (b & _F_X) !== 0 ? p : p.replace(/\\[\s\S]|\[\^?\]?(?:\\[\s\S]|[^\]\\])*\]/g, "")) => (_BREF.test(p) ? (_OPT.test(p) ? 3 : 1) : 0) | (_REP0.test(p) ? 4 : 0) | (q.includes(".") || ((b & _F_M) !== 0 || q.includes("(?")) && /[\^$]/.test(q) ? 8 : 0) | (/\)[*+{]/.test(p) ? 16 : 0); // (`_k` of a compiled form)
const _IFOLD = /[\u00b5\u017f\u0345\u0390\u03b0\u03c2\u03d0\u03d1\u03d5\u03d6\u03f0\u03f1\u03f5\u1c80-\u1c88\u1e9b\u1fbe\u1fd3\u1fe3\ufb05\ufb06]/;
let _engU = false; // did the last `_engine` call pick the code-point engine (its offsets need `_cpOf`)
/** The engine regex of one call of compiled form `c` on subject `s` (unboxed; `t`: a window's text): `c._regex` or the `u` one. */
function _engine(c, s, t) {
    // (a route chosen from the pattern alone, `_routeOf`: nothing about the subject is read)
    const r = c._r;
    if (r != null && t === undefined) { _engU = c._rcp; return r; }
    // (the last subject again: its two common answers here, in a function small enough to be inlined)
    if (s === _sS) {
        if (!c._need && (!_sWide || _sSurr === false && c._plain)) { _engU = false; return c._regex; }
        if (c._w !== undefined && (_sSurr === true || !c._plain)) { _engU = true; return c._w; }
    }
    _engU = false;
    return _engineOf(c, s, t);
}
function _engineOf(c, s, t) {
    if (s !== _sS) { _sS = s; _sN++; _sWide = _WIDE.test(s); _sSurr = _sWide ? undefined : false; _sLT = undefined; }
    if (!c._need && (!_sWide || c._plain && !(_sSurr ??= _SURR.test(s)))) return c._regex;
    if (c._w !== undefined) { _engU = true; return c._w; }
    // (no window: the choice is the pattern's and the subject's; the last one is kept)
    if (t === undefined && c._sN === _sN) { _engU = c._sU; return c._sR; }
    const r = _engineWide(c, s, t);
    if (t === undefined) { c._sN = _sN; c._sR = r; c._sU = _engU; }
    return r;
}
function _engineWide(c, s, t) {
    const re = c._regex;
    if (c.pattern === null) return re; // (a host RegExp: its own engine)
    const src = c.pattern, bits = c.flags;
    if (_sWide && !c._need && (bits & _F_I) !== 0 && _IWORD.test(src) && !(_sSurr ??= _SURR.test(s))) {
        // (`\w \W \b \B` stay ASCII, D-B8-re: under the `u` and `i` flags the host adds U+017F and U+212A to `\w`)
        return re;
    }
    const k = c._k ??= _K(src, bits);
    if (re !== c._ure && ((k & 3) === 3 || ((k & 1) !== 0 && (bits & _F_I) !== 0 && _IFOLD.test(s)) || (k & 4) !== 0
        || ((k & 8) !== 0 && (_sLT ??= _LT.test(s))) || (t !== undefined && (k & 16) !== 0 && _SURR.test(t)))) return re;
    const u = c._ure !== undefined ? c._ure : (c._ure = _uRegexOf(src, bits));
    if (u === null) return re; // (not ported: `re` is the unit regex, `_compiled` falls back only to a ported one)
    // (no test above read the subject: every such call takes `u`)
    if ((k & 29) === 0 && !((bits & _F_I) !== 0 && _IWORD.test(src))) c._w = u;
    _engU = true;
    return u;
}
/** The engine regex of compiled form `c` on every subject (`_rcp`: its offsets are mapped to code points), or null:
 *  chosen per subject by `_engineOf`. */
function _routeOf(c, src, bits) {
    if (c._plain) { c._rcp = true; return c._regex; }
    const k = c._k ??= _K(src, bits), re = c._regex;
    // (base's engine on every subject, as `_engineWide` answers: the host's rule for these is not SRE's)
    if (re !== c._ure && ((k & 3) === 3 || (k & 4) !== 0)) return re;
    // (the host's `u` + `i` fold: `\w` takes U+017F / U+212A, a reference is folded otherwise (`_IFOLD`))
    if ((bits & _F_I) !== 0 && ((k & 1) !== 0 || !c._need && _IWORD.test(src))) return null;
    const u = c._ure !== undefined ? c._ure : (c._ure = _uRegexOf(src, bits));
    if (u === null) return re; // (not ported: base's engine, as `_engineWide`)
    c._rcp = true;
    return u;
}
/** Is pattern text `src` made only of the constructs on which main's translation (`_translatePattern`) and the host
 *  engine without the `u` flag answer as SRE does on text with no character outside the BMP, none of which takes a
 *  surrogate (`Lib/re/_parser.py::_parse`, `_escape`, `_class_escape`): characters but a surrogate, `\` + an ASCII
 *  character not a letter or digit, `\n \t \r \f \v`, `\xHH`, `\uHHHH`, `\d \s \w \b \B` (D-B8-re), `\A \Z`, `^ $`
 *  but under re.M, a class not negated of those (ranges outside D800-DFFF), groups, `(?P<n>`, `|`, look-arounds
 *  (look-behind of one width), and repeats of an item that cannot match the empty string (a repeat that can pass more
 *  than once: no capture group inside it). A pattern that can match the empty string has no lazy repeat and no empty
 *  first alternative (`sre.c` `must_advance` retries the index of an empty match for a longer one; the host steps on). */
function _listed(src, ml) {
    const n = src.length, names = new Set();
    let i = 0, lazy = false, altNul = false;
    const hex = (k, len) => {
        const h = src.slice(k, k + len);
        if (h.length !== len || !/^[0-9a-fA-F]+$/.test(h)) return -1;
        const v = parseInt(h, 16);
        return v;
    };
    // one escape at `k` (`cls`: in a class): its code (-1: a class `\d \s \w`), or null when not listed
    const esc = (k, cls) => {
        const d = src[k + 1];
        if (d === undefined) return null;
        if (d === "d" || d === "s" || d === "w") return [-1, k + 2];
        if (cls && d === "b") return [8, k + 2];
        const e = _ESC[d];
        if (e !== undefined && d !== "a") return [e, k + 2];
        if (d === "x" || d === "u") {
            const v = hex(k + 2, d === "x" ? 2 : 4);
            return v < 0 || (v >= 0xD800 && v <= 0xDFFF) ? null : [v, k + (d === "x" ? 4 : 6)];
        }
        const v = d.charCodeAt(0);
        return v < 0x80 && !/[0-9A-Za-z]/.test(d) ? [v, k + 2] : null;
    };
    const member = (k) => {
        const c = src[k];
        if (c === "\\") return esc(k, true);
        const v = src.charCodeAt(k);
        if (c === "[" || (v >= 0xD800 && v <= 0xDFFF) || ("-&~|".includes(c) && src[k + 1] === c)) return null;
        return [v, k + 1];
    };
    // an item: [nullable, holds a capture (itself or inside), a capture inside, width (-1: not one), zero-width, group]
    const item = () => {
        const c = src[i];
        if (c === "(") {
            let kind = 0, m;
            if (src[i + 1] !== "?") i++;
            else if (src.startsWith("(?:", i)) { kind = 1; i += 3; }
            else if (src.startsWith("(?=", i) || src.startsWith("(?!", i)) { kind = 2; i += 3; }
            else if (src.startsWith("(?<=", i) || src.startsWith("(?<!", i)) { kind = 3; i += 4; }
            else if ((m = /^\(\?P<([A-Za-z_][A-Za-z0-9_]*)>/.exec(src.slice(i, i + 40))) !== null && !names.has(m[1])) {
                names.add(m[1]); i += m[0].length;
            } else return null;
            const b = alt();
            if (b === null || src[i] !== ")") return null;
            i++;
            if (kind >= 2) return kind === 3 && b[3] < 0 ? null : [true, b[1], b[1], 0, true, true];
            return [b[0], kind === 0 || b[1], b[1], b[3], false, true];
        }
        if (c === "[") {
            let j = i + 1, k = 0;
            if (src[j] === "^") return null;
            for (;;) {
                if (j >= n) return null;
                if (src[j] === "]" && k > 0) break;
                const a = member(j);
                if (a === null) return null;
                j = a[1]; k++;
                if (src[j] === "-" && src[j + 1] !== "]" && j + 1 < n) {
                    const b = member(j + 1);
                    if (b === null || a[0] < 0 || b[0] < a[0] || (a[0] <= 0xDFFF && b[0] >= 0xD800)) return null;
                    j = b[1];
                }
            }
            i = j + 1;
            return [false, false, false, 1, false, false];
        }
        if (c === "\\") {
            const d = src[i + 1];
            if (d === "b" || d === "B" || d === "A" || d === "Z") { i += 2; return [true, false, false, 0, true, false]; }
            const e = esc(i, false);
            if (e === null) return null;
            i = e[1];
            return [false, false, false, 1, false, false];
        }
        if (c === "^" || c === "$") { if (ml) return null; i++; return [true, false, false, 0, true, false]; }
        const v = src.charCodeAt(i);
        if (".*+?{}[]".includes(c) || (v >= 0xD800 && v <= 0xDFFF)) return null;
        i++;
        return [false, false, false, 1, false, false];
    };
    // a sequence of items up to `|`, `)` or the end: [nullable, holds a capture, width]
    const seq = () => {
        let nul = true, cap = false, w = 0;
        while (i < n && src[i] !== "|" && src[i] !== ")") {
            const a = item();
            if (a === null) return null;
            let lo = 1, hi = 1;
            const q = src[i];
            if (q === "*" || q === "+" || q === "?") { lo = q === "+" ? 1 : 0; hi = q === "?" ? 1 : Infinity; i++; }
            else if (q === "{") {
                const m = /^\{(\d{1,4})(?:(,)(\d{0,4}))?\}/.exec(src.slice(i, i + 12));
                if (m === null) return null; // (`{,n}`, or a `{` that is no repeat)
                lo = +m[1]; hi = m[2] === undefined ? lo : m[3] === "" ? Infinity : +m[3];
                if (hi < lo) return null;
                i += m[0].length;
            }
            if (q === "*" || q === "+" || q === "?" || q === "{") {
                if (a[4] || (a[5] && (a[0] || (hi > 1 && a[2])))) return null;
                if (src[i] === "?") { i++; if (lo === 0) lazy = true; }
                if ("*+?{".includes(src[i])) return null;
            }
            nul &&= a[0] || lo === 0;
            cap ||= a[1];
            w = w < 0 || a[3] < 0 || lo !== hi ? -1 : w + a[3] * lo;
        }
        return [nul, cap, w];
    };
    const alt = () => {
        let r = null;
        for (;;) {
            const b = seq();
            if (b === null) return null;
            if (r === null) r = b;
            else { if (r[0]) altNul = true; r = [r[0] || b[0], r[1] || b[1], r[2] === b[2] ? r[2] : -1]; }
            if (src[i] !== "|") return r;
            i++;
        }
    };
    const r = alt();
    return r !== null && i === n && !(r[0] && (lazy || altNul));
}
/** A surrogate (a character outside the BMP, or a lone one) or a `\U` escape in the pattern text. */
function _needU(src) { return _WIDE.test(src) && /[\uD800-\uDFFF]/.test(src) || src.includes("\\U"); }
function _uRegexOf(src, bits) {
    const t = _translateU(src, (bits & _F_M) !== 0, (bits & _F_S) !== 0);
    if (t !== null) {
        try { return new RegExp(t, _engineFlags(bits) + "du"); } catch (e) { if (!(e instanceof SyntaxError)) throw e; }
    }
    return null; // (a form `_translateU` does not port keeps the regex built above, and its answer)
}
const _lit = (cp) => "\\u{" + cp.toString(16) + "}";
const _isOct = (c) => c !== undefined && c >= "0" && c <= "7";
const _isDig = (c) => c !== undefined && c >= "0" && c <= "9";
const _ESC = { a: 7, f: 12, n: 10, r: 13, t: 9, v: 11 };
/** One escape at `src[i] === "\\"`, `Lib/re/_parser.py::_escape` (outside a class) or `_class_escape` (inside):
 *  [the `u`-mode text, or a code point (a class member), next index], or null where it raises or is not ported. */
function _escU(src, i, inClass) {
    const d = src[i + 1];
    if (d === undefined) return null;
    if (!/[0-9A-Za-z]/.test(d)) { const cp = src.codePointAt(i + 1); return [cp, i + 1 + (cp > 0xFFFF ? 2 : 1)]; }
    if ("dDsSwW".includes(d)) return ["\\" + d, i + 2];          // CATEGORIES (IN)
    if (!inClass) {
        if (d === "b" || d === "B") return ["\\" + d, i + 2];  // CATEGORIES (AT)
        if (d === "A") return ["(?<![\\s\\S])", i + 2];
        if (d === "Z" || d === "z") return ["(?![\\s\\S])", i + 2];
    } else if (d === "b") return [8, i + 2];                    // ESCAPES: backspace in a class
    if (_ESC[d] !== undefined) return [_ESC[d], i + 2];
    if (d === "x" || d === "u" || d === "U") {
        const k = d === "x" ? 2 : d === "u" ? 4 : 8, h = src.slice(i + 2, i + 2 + k);
        if (!/^[0-9a-fA-F]*$/.test(h) || h.length !== k) return null;
        const v = parseInt(h, 16);
        return v > 0x10FFFF ? null : [v, i + 2 + k];
    }
    if (inClass || d === "0") {
        if (!_isOct(d)) return null;                            // \8 \9 in a class, \N{...}, an unknown letter
        let j = i + 2, o = d;
        while (o.length < 3 && _isOct(src[j])) o += src[j++];
        const v = parseInt(o, 8);
        return inClass && v > 0o377 ? null : [v, j];
    }
    if (_isDig(d)) {
        // octal escape *or* decimal group reference
        let j = i + 2, g = d;
        if (_isDig(src[j])) {
            g += src[j++];
            if (_isOct(g[0]) && _isOct(g[1]) && _isOct(src[j])) {
                const v = parseInt(g + src[j], 8);
                return v > 0o377 ? null : [v, j + 1];
            }
        }
        return ["(?:\\" + g + ")", j];
    }
    return null;
}
/** The `u`-mode text of a str pattern, or null: `Lib/re/_parser.py::_parse` for the forms ported here (escapes,
 *  classes and ranges, `{` repeats and literal braces, `$`, groups `(`, `(?:`, `(?P<n>`, `(?P=n)`, look-arounds). */
function _translateU(src, multiline, dotall) {
    let out = "";
    const n = src.length;
    let i = 0;
    while (i < n) {
        const c = src[i];
        if (c === "\\") {
            const r = _escU(src, i, false);
            if (r === null) return null;
            out += typeof r[0] === "number" ? _lit(r[0]) : r[0];
            i = r[1];
            continue;
        }
        if (c === "[") {
            // `_parse` "[": a `]` ends the set only once it has a member; `a-b` is a range of two literals
            let j = i + 1, body = "";
            const neg = src[j] === "^";
            if (neg) j++;
            const one = (k) => {
                if (src[k] === "\\") return _escU(src, k, true);
                const cp = src.codePointAt(k);
                return [cp, k + (cp > 0xFFFF ? 2 : 1)];
            };
            let members = 0;
            for (;;) {
                if (j >= n) return null;
                if (src[j] === "]" && members > 0) { j++; break; }
                const a = one(j);
                if (a === null) return null;
                j = a[1];
                members++;
                if (src[j] === "-") {
                    if (j + 1 >= n) return null;
                    if (src[j + 1] === "]") { body += (typeof a[0] === "number" ? _lit(a[0]) : a[0]) + _lit(0x2D); j += 2; break; }
                    const b = one(j + 1);
                    if (b === null || typeof a[0] !== "number" || typeof b[0] !== "number" || b[0] < a[0]) return null;
                    body += _lit(a[0]) + "-" + _lit(b[0]);
                    j = b[1];
                } else {
                    body += typeof a[0] === "number" ? _lit(a[0]) : a[0];
                }
            }
            out += (neg ? "[^" : "[") + body + "]";
            i = j;
            continue;
        }
        if (c === "{") {
            // `_parse` "{": `{m}`, `{m,}`, `{,n}`, `{m,n}` repeat; `{}` and any other `{` are a literal
            let j = i + 1, lo = "", hi = "";
            if (src[j] !== "}") {
                while (_isDig(src[j])) lo += src[j++];
                if (src[j] === ",") { j++; while (_isDig(src[j])) hi += src[j++]; } else hi = lo;
                if (src[j] === "}") {
                    if (src[j + 1] === "+") return null; // (possessive)
                    out += "{" + (lo === "" ? "0" : lo) + "," + hi + "}";
                    i = j + 1;
                    continue;
                }
            }
            out += "\\{";
            i++;
            continue;
        }
        if (c === "}" || c === "]") { out += "\\" + c; i++; continue; }
        if ((c === "*" || c === "+" || c === "?") && src[i + 1] === "+") return null; // (possessive)
        if (c === "$" && !multiline) { out += "(?=\\n?(?![\\s\\S]))"; i++; continue; }
        // SRE_OP_ANY (`SRE_IS_LINEBREAK`: "\n" only), SRE_AT_BEGINNING_LINE / SRE_AT_END_LINE (`sre_lib.h::SRE(at)`); the
        // host's `.` and re.M anchors also stop at "\r", U+2028 and U+2029 (the host's anchor, then that test: it runs
        // only where the anchor holds)
        if (c === "$") { out += "$(?![\\r\\u2028\\u2029])"; i++; continue; }
        if (c === "^" && multiline) { out += "^(?<![\\r\\u2028\\u2029])"; i++; continue; }
        if (c === "." && !dotall) { out += "[^\\n]"; i++; continue; }
        if (c === "(" && src[i + 1] === "?") {
            const m = /^\(\?(?::|=|!|<=|<!|P<(?=[^>]+>)|P=([^)]+)\))/.exec(src.slice(i, i + 64));
            if (m === null) return null;                     // (?#, (?>, (?(, inline flags: not ported
            if (m[1] !== undefined) { out += "\\k<" + m[1] + ">"; i += m[0].length; continue; }
            out += m[0] === "(?P<" ? "(?<" : m[0];
            i += m[0].length;
            continue;
        }
        out += c;
        i++;
    }
    return out;
}
/** The next match of global `u` regex `g` on `s` from `g.lastIndex` that starts at a code-point index: CPython tries no
 *  other start (`sre_lib.h::SRE(search)` steps one code point; `sre.c` findall / subx / split / scanner restart at
 *  `state->ptr`). The host's `u` engine can report a start between the two units of a pair (a negative look-around,
 *  `\B`, the `$` and `\Z` above): that is no match there, and the search goes on from the next unit. */
function _execCp(g, s) {
    let m = g.exec(s);
    while (m !== null && _cuts(s, m.index)) {
        g.lastIndex = m.index + 1;
        m = g.exec(s);
    }
    return m;
}
/** CPython's empty-match advance (`sre.c` `state->must_advance`): one character on; on a call whose offsets are mapped
 *  to code points (`cp`) one code point (the host moves a `lastIndex` inside a surrogate pair back to the pair's start). */
function _adv(re, s, cp) {
    const k = re.lastIndex;
    re.lastIndex = cp && (s.charCodeAt(k) & 0xFC00) === 0xD800 && (s.charCodeAt(k + 1) & 0xFC00) === 0xDC00 ? k + 2 : k + 1;
}
// the subject whose UTF-16 -> code point map is being read (a finditer loop reads one subject many times): the unit
// index of each surrogate pair's first unit before `_cpTo`
let _cpS, _cpTo = 0, _cpPairs = [];
const _PAIRS = /[\uD800-\uDBFF][\uDC00-\uDFFF]/g;
/** The code-point index of UTF-16 offset `u` (a code-point boundary) of `s`. */
function _cpOf(s, u) {
    if (s !== _cpS) { _cpS = s; _cpTo = 0; _cpPairs = []; }
    if (u > _cpTo) {
        const t = u < s.length ? s.slice(0, u) : s;
        _PAIRS.lastIndex = _cpTo;
        for (let m; (m = _PAIRS.exec(t)) !== null;) _cpPairs.push(m.index);
        _cpTo = u;
    }
    let lo = 0, hi = _cpPairs.length;
    while (lo < hi) { const mid = (lo + hi) >> 1; if (_cpPairs[mid] < u) lo = mid + 1; else hi = mid; }
    return u - lo;
}

// The pattern text a Match reports via `m.re.pattern` — the original
// string when the caller passed one, else the RegExp source.
function _patternString(pattern) {
    if (pattern instanceof Pattern) return pattern.pattern;
    return pattern instanceof RegExp ? pattern.source : String(pattern);
}

// Normalize any pattern argument to a Pattern object — what Match.re
// exposes and what compile() returns. Idempotent for Pattern inputs. `c`: the call's compiled form, when it has one.
function _toPattern(pattern, flags, c) {
    if (pattern instanceof Pattern) { _toRegex(pattern, flags); return pattern; } // (the flags check of `_compile`)
    c ??= _compiled(pattern, flags);
    return new Pattern(c._regex, _patternString(pattern), pattern instanceof RegExp ? 0 : _flagBits(flags), c);
}

export class Match {

    #pymade = __PY_STAMP_re.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)
    constructor(m, string, pos, re, endpos, cp) {
        this._match = m;
        // #734: the engine's input when its offsets are UTF-16 units of a subject that may hold a surrogate pair
        // (the `u` engine): `_span` and `endpos` report code points (sre.c pattern_new_match)
        this._cp = cp ? m.input : undefined;
        this.string = string;
        this.pos = pos || 0;
        // (sre.c pattern_new_match: state->endpos; on the `u` engine the code-point length is read when asked)
        this._endpos = endpos !== undefined ? endpos : cp ? undefined : string.length;
        // Python's m.re is the compiled pattern object; expose the lite
        // shape user code actually reads (m.re.pattern).
        this.re = re !== undefined ? re : { pattern: undefined };
    }

    get endpos() { return this._endpos ??= _cpOf(this._cp, this._cp.length); }

    // Resolve a group index or name; IndexError on nonexistent groups
    // (CPython: "no such group"); undefined result = valid-but-unmatched.
    _resolve(group) {
        if (typeof group === "string") {
            if (!this._match.groups || !(group in this._match.groups)) {
                throw new IndexError("no such group");
            }
            return this._match.groups[group];
        }
        if (group < 0 || group >= this._match.length) {
            throw new IndexError("no such group");
        }
        return this._match[group];
    }

    group(...args) {
        if (args.length === 0) return this._match[0];
        if (args.length === 1) return __pyFnCall(__pyExcHost(this._resolve), this, args[0]) ?? null;
        const t = []; // (RCA 17: a new list filled by index, never a species-sensitive method on a named array)
        for (let i = 0; i < args.length; i++) t[i] = __pyFnCall(__pyExcHost(this._resolve), this, args[i]) ?? null;
        return __tup(t);
    }

    groups(dflt) {
        const result = [];
        for (let i = 1; i < this._match.length; i++) {
            result.push(this._match[i] !== undefined ? this._match[i] : (dflt !== undefined ? dflt : null));
        }
        return __tup(result);
    }

    groupdict(dflt) {
        const result = __pyNewDict(); // branded repr R1′: a Python dict
        if (this._match.groups) {
            for (const [key, value] of Object.entries(this._match.groups)) {
                // U-1b (R1′): the caller-supplied `default` may be CALLABLE and a
                // group may carry a twin name (`(?P<get>…)`) — store through the
                // ONE write authority so such a dict is branded.
                __pyDictWrite(result, key, value !== undefined ? value : (dflt !== undefined ? dflt : null));
            }
        }
        return result;
    }

    // [start, end] for a group. Group 0 comes from the match itself;
    // subgroups use the RegExp 'd'-flag indices (always set by _toRegex).
    // Valid-but-unmatched group -> [-1, -1], like CPython's span.
    _span(group) {
        let a, b;
        if (group === 0) {
            a = this._match.index; b = a + this._match[0].length;
        } else {
            __pyFnCall(__pyExcHost(this._resolve), this, group); // IndexError on nonexistent group
            const ind = this._match.indices;
            if (!ind) return [-1, -1]; // caller-supplied RegExp without 'd'
            const sp = typeof group === "string" ? (ind.groups ? ind.groups[group] : undefined) : ind[group];
            if (sp === undefined) return [-1, -1];
            a = sp[0]; b = sp[1];
        }
        // #734: the `u` engine's offsets are UTF-16 units; CPython's are code points
        return this._cp === undefined ? [a, b] : [_cpOf(this._cp, a), _cpOf(this._cp, b)];
    }

    start(group = 0) { return __pyFnCall(__pyExcHost(this._span), this, group)[0]; }

    end(group = 0) { return __pyFnCall(__pyExcHost(this._span), this, group)[1]; }

    span(group = 0) { const sp = __pyFnCall(__pyExcHost(this._span), this, group); return __tup([sp[0], sp[1]]); }

    // CPython: repr(m) == str(m) == "<re.Match object; span=(s, e), match='...'>"
    __repr__() {
        const [s, e] = __pyFnCall(__pyExcHost(this._span), this, 0);
        return `<re.Match object; span=(${s}, ${e}), match=${pyRepr(this._match[0])}>`;
    }

    toString() { return __pyFnCall(__pyExcHost(this.__repr__), this); }
}

/** The one-attempt regex (kind 1 match, 2 fullmatch: the whole pattern, then the end of the string) of engine regex
 *  `re`, at lastIndex 0; made once per compiled form `c` and engine. */
function _oneAttempt(c, re, kind) {
    const k = (re !== c._regex ? 2 : 0) + kind - 1;
    let r = (c._one ??= [])[k];
    if (r === undefined) r = c._one[k] = new RegExp(kind === 2 ? "(?:" + re.source + ")(?![\\s\\S])" : re.source, _sticky(re.flags));
    r.lastIndex = 0;
    return r;
}
/** The engine flags of a one-attempt match at position 0: sticky, never global. */
function _sticky(flags) {
    return __pyFnCall(__pyExcHost(flags.replace), flags, /[gy]/g, "") + "y";
}

export function search(pattern, string, flags) {
    const s = _checkTypes(pattern, string);
    const c = _compiled(pattern, flags), re = _engine(c, s), cp = _engU;
    const m = __pyFnCall(__pyExcHost(re.exec), re, string);
    return m === null ? null : _searchHit(m, re, cp, s, string, pattern, flags, c);
}
function _searchHit(m, re, cp, s, string, pattern, flags, c) {
    if (cp && (s.charCodeAt(m.index) & 0xFC00) === 0xDC00) {
        const g = new RegExp(re.source, re.flags + "g"); // (`_execCp`: a start inside a pair is no start)
        g.lastIndex = m.index - 1;
        m = _execCp(g, s);
        if (!m) return null;
    }
    return new Match(m, string, 0, _toPattern(pattern, flags, c), undefined, cp);
}

export function match(pattern, string, flags) {
    const s = _checkTypes(pattern, string);
    const c = _compiled(pattern, flags), re = _engine(c, s), cp = _engU;
    // lincint R2 (CPython `Pattern.match`): ONE attempt of the whole pattern at position 0. The engine
    // anchors it (the sticky flag at lastIndex 0), never a textual `^`: that bound to the first branch of `a|b`
    // only, and matched at every line under MULTILINE.
    const m = _oneAttempt(c, re, 1).exec(s);
    return m ? new Match(m, string, 0, _toPattern(pattern, flags, c), undefined, cp) : null;
}

export function fullmatch(pattern, string, flags) {
    const s = _checkTypes(pattern, string);
    const c = _compiled(pattern, flags), re = _engine(c, s), cp = _engU;
    // lincint R2 (CPython `Pattern.fullmatch`): the whole pattern, as one group, at position 0, and no
    // character left after it (the END OF THE STRING, not a line end: `$` would stop before a line break under
    // MULTILINE, and a textual `^...$` anchored only the first and the last branch of an alternation)
    const m = _oneAttempt(c, re, 2).exec(s);
    return m ? new Match(m, string, 0, _toPattern(pattern, flags, c), undefined, cp) : null;
}

export function findall(pattern, string, flags) {
    const s = _checkTypes(pattern, string);
    const c = _compiled(pattern, flags), re = _engine(c, s), cp = _engU;
    const globalRe = _findallRe(c, re, string, s);
    const results = [];
    let m;
    while ((m = cp ? _execCp(globalRe, s) : globalRe.exec(string)) !== null) {
        results.push(_findallItem(m));
        if (m[0].length === 0) _adv(globalRe, s, cp); // zero-width: avoid infinite loop
    }
    return __PY_STAMP_re.own(results);
}
/** findall's global regex of engine regex `re` of compiled form `c`: kept on the form (`_gr` for `c._regex`, `_gu` for
 *  the `u` one) for a subject of up to 1024 units, as its loop runs no Python code on a str subject (on a longer one a
 *  regex made for the call scans faster on the host: `plans/reastral1/r5/route_cost_nc.out`); a host RegExp or a
 *  str-subclass subject gets its own. */
function _findallRe(c, re, string, s) {
    if (string !== s || c.pattern === null || s.length > 1024) {
        return new RegExp(re.source, __pyFnCall(__pyExcHost(re.flags.includes), re.flags, "g") ? re.flags : re.flags + "g");
    }
    const g = re === c._regex ? (c._gr ??= new RegExp(re.source, re.flags + "g")) : (c._gu ??= new RegExp(re.source, re.flags + "g"));
    g.lastIndex = 0;
    return g;
}
function _findallItem(m) {
    if (m.length > 2) {
        // (the groups in a new tuple allocated here: `pattern_findall` -> `PyTuple_New(groups)`)
        const gs = new Array(m.length - 1);
        for (let k = 1; k < m.length; k++) gs[k - 1] = m[k] !== undefined ? m[k] : "";
        return __tup(gs);
    }
    return m.length === 2 ? (m[1] !== undefined ? m[1] : "") : m[0];
}

export function finditer(pattern, string, flags) {
    const s = _checkTypes(pattern, string);    // eagerly, like CPython (the generator body runs on first next())
    // (the iterator object is stamped where it is made, CPython `Modules/_sre/sre.c:pattern_finditer`)
    return __PY_STAMP_re.fresh(_finditer(pattern, string, flags, s));
}

function* _finditer(pattern, string, flags, s) {
    const c = _compiled(pattern, flags), re = _engine(c, s), cp = _engU;
    const globalRe = new RegExp(re.source, __pyFnCall(__pyExcHost(re.flags.includes), re.flags, "g") ? re.flags : re.flags + "g");
    const patInfo = _toPattern(pattern, flags, c);
    let m;
    while ((m = cp ? _execCp(globalRe, s) : globalRe.exec(string)) !== null) {
        yield new Match(m, string, 0, patInfo, undefined, cp);
        if (m[0].length === 0) _adv(globalRe, s, cp);
    }
}

// #678 D: `Pattern.search/match/fullmatch/findall/finditer(string, pos, endpos)`, ported from CPython
// `Modules/_sre/sre.c`. The clinic converts `pos` then `endpos` to a `Py_ssize_t` (`_PyNumber_Index`,
// `PyLong_AsSsize_t`) before the subject is read; `state_init` clamps both to [0, len(string)] and runs the engine
// from `state->start` to `state->end` while `^` / `\A` / look-behind still see `state->beginning`. The host engine is
// given the same window: the subject cut at `endpos` (its end of input) and `lastIndex = pos` (the prefix stays
// readable). Where the host cannot give SRE's answer the call is refused with a key, never answered wrong.
function _ssize(v) {
    const n = __pyAsIndexInt(v); // (a JS number is a safe integer: a larger int is a BigInt)
    if (typeof n === "bigint" && (n > 9223372036854775807n || n < -9223372036854775808n)) {
        throw new OverflowError("Python int too large to convert to C ssize_t");
    }
    return Number(n);
}
const _SURR = /[\uD800-\uDFFF]/;
// the last subject tested (a tokenizer loop passes one subject many times): has it a surrogate / a non-ASCII unit?
let _astralStr, _astralHas = false, _wideHas = false;
/** The UTF-16 offset of code point `k` of `s` (CPython indexes code points, the host engine code units). */
function _unitAt(s, k) {
    let u = 0;
    for (; k > 0 && u < s.length; k--) u += s.charCodeAt(u) >= 0xD800 && s.charCodeAt(u) < 0xDC00 && (s.charCodeAt(u + 1) & 0xFC00) === 0xDC00 ? 2 : 1;
    return u;
}
function _window(pat, string, pos, endpos) {
    const p0 = pos === undefined ? 0 : _ssize(pos);
    const e0 = endpos === undefined ? Infinity : _ssize(endpos);
    const s = _checkTypes(pat, string);
    if (s !== _astralStr) { _astralStr = s; _astralHas = _SURR.test(s); _wideHas = /[^\x00-\x7F]/.test(s); }
    if (_wideHas && /\\[bBwWdDsS]/.test(pat.pattern)) {
        // (the host's `\b` `\w` `\d` `\s` classify ASCII, SRE's Unicode: `sre_lib.h` SRE_UNI_IS_WORD / IS_DIGIT)
        throw new PythscribeRefused("LINC:A:re.*#unicode-class-pos: re.Pattern pos/endpos with \\b \\w \\d \\s on a "
            + "non-ASCII str is not supported by pythscribe (move it to @py / the server)");
    }
    const n = _astralHas ? Array.from(s).length : s.length;
    const p = p0 < 0 ? 0 : p0 > n ? n : p0, e = e0 < 0 ? 0 : e0 > n ? n : e0;
    const pu = _astralHas ? _unitAt(s, p) : p, eu = _astralHas ? _unitAt(s, e) : e;
    return { s, p, e, pu, astral: _astralHas && _SURR.test(s.slice(0, eu)), t: eu < s.length ? s.slice(0, eu) : s };
}
/** Does `u` regex `re` match a non-empty text at unit `k` of `t` (the end is not `k`: not exactly that many code points
 *  before it)? */
function _nonEmptyAt(re, t, k) {
    const r = new RegExp("(?:" + re.source + ")(?<!(?<![\\s\\S])[\\s\\S]{" + _cpOf(t, k) + "})", _sticky(re.flags));
    r.lastIndex = k;
    return r.exec(t) !== null;
}
function _refuseAstral() {
    throw new PythscribeRefused("LINC:A:re.*#astral-pos: re.Pattern pos/endpos with a match after a character "
        + "outside the BMP is not supported by pythscribe (move it to @py / the server)");
}
function _cuts(s, u) { return (s.charCodeAt(u) & 0xFC00) === 0xDC00 && (s.charCodeAt(u - 1) & 0xFC00) === 0xD800; }
/** A host match is SRE's only when no surrogate lies before the furthest offset it reports (code points = units). */
function _exact(w, m, text) {
    if (w.astral) {
        let far = m.index + m[0].length, bad = false;
        if (m.indices) for (const sp of m.indices) if (sp !== undefined && sp[1] > far) far = sp[1];
        // (findall reports the texts only: a text holding a surrogate, or cut inside a pair, may be half a character)
        if (text) {
            for (let i = 0; i < m.length; i++) bad ||= m[i] !== undefined && _SURR.test(m[i]);
            for (const sp of m.indices) if (sp !== undefined) bad ||= _cuts(w.s, sp[0]) || _cuts(w.s, sp[1]);
        }
        else bad = _SURR.test(w.s.slice(0, far));
        if (bad) _refuseAstral();
    }
    return m;
}
/** kind 0 search, 1 match, 2 fullmatch. */
function _searchAt(pat, string, pos, endpos, kind) {
    const w = _window(pat, string, pos, endpos);
    if (w.p > w.e) {
        // sre_lib.h SRE(search): `if (ptr > end) return 0`; fullmatch needs `ptr == state->end`. SRE(match) runs the
        // pattern at a pointer past `end`: every opcode there (a literal or a class fails, AT_END fails, a repeat fails
        // its `end - ptr` check, a look-behind fails) is at most as permissive as the host's at its end of input, but
        // for a negative assertion. So a host failure there is SRE's None; a host match is refused.
        if (kind !== 1) return null;
        if (!/\(\?<?!/.test(pat.pattern)) {
            const r = new RegExp(pat._regex.source, _sticky(pat._regex.flags));
            r.lastIndex = w.pu;
            if (r.exec(w.s.slice(0, w.pu)) === null) return null;
        }
        throw new PythscribeRefused("LINC:A:re.*#pos-past-endpos: re.Pattern.match with pos > endpos is not "
            + "supported by pythscribe (move it to @py / the server)");
    }
    const re = _engine(pat._c, w.s, w.t), cp = _engU;
    const r = kind === 0 ? new RegExp(re.source, __pyFnCall(__pyExcHost(re.flags.replace), re.flags, /[gy]/g, "") + "g")
        : _oneAttempt(pat._c, re, kind);
    r.lastIndex = w.pu;
    const m = cp && kind === 0 ? _execCp(r, w.t) : r.exec(w.t);
    return m ? new Match(cp ? m : _exact(w, m, false), string, w.p, pat, w.e, cp) : null;
}
function _findallAt(pat, string, pos, endpos) {
    const w = _window(pat, string, pos, endpos);
    const results = [];
    for (const m of _finditerAt(pat, string, w, true)) results.push(_findallItem(m._match));
    return __PY_STAMP_re.own(results);
}
function* _finditerAt(pat, string, w, text) {
    if (w.p > w.e) return; // (SRE(search): `ptr > end`)
    const re = _engine(pat._c, w.s, w.t), cp = _engU;
    const g = new RegExp(re.source, __pyFnCall(__pyExcHost(re.flags.replace), re.flags, /[gy]/g, "") + "g");
    g.lastIndex = w.pu;
    let m;
    while ((m = cp ? _execCp(g, w.t) : g.exec(w.t)) !== null) {
        yield new Match(cp ? m : _exact(w, m, text), string, w.p, pat, w.e, cp);
        if (m[0].length === 0) {
            // after an empty match SRE retries the same index for a non-empty one (`sre.c` `must_advance`); the
            // host's rule steps on. Where SRE would take one, the window keeps base's refusal.
            if (cp && w.astral && _nonEmptyAt(re, w.t, m.index)) _refuseAstral();
            _adv(g, w.t, cp);
        }
    }
}

// Parse a Python replacement template (the `repl` argument of re.sub /
// re.subn) into segments, following CPython's sre_parse.parse_template:
//   \1 .. \99      numbered group backreference (at most 2 digits)
//   \0[0-7]{0,2}   octal character escape (\0 alone is NUL)
//   \[0-7]{3}      3 octal digits -> octal character escape
//   \g<name>       named group; \g<number> numbered group; \g<0> whole match
//   \\ \n \t \r \f \v \a \b   standard string escapes (\b is backspace)
//   \<ASCII letter not above>  -> "bad escape" error, like CPython
//   \<other char>  kept literally (backslash preserved)
// Previously the template was handed to JS String.replace verbatim, so
// Python backreferences came out literally ("\\3-\\2-\\1") and literal
// `$` collided with JS replacement-pattern syntax.
function _parseTemplate(repl) {
    const segs = [];
    let lit = "";
    const flushLit = () => { if (lit) { segs.push({ lit }); lit = ""; } };
    let i = 0;
    while (i < repl.length) {
        const c = repl[i];
        if (c !== "\\" || i + 1 >= repl.length) {
            lit += c;
            i++;
            continue;
        }
        const d = repl[i + 1];
        if (d >= "0" && d <= "9") {
            if (d === "0") {
                // Octal escape: \0 plus up to two more octal digits.
                let j = i + 2, oct = "0";
                while (j < repl.length && oct.length < 3 && repl[j] >= "0" && repl[j] <= "7") {
                    oct += repl[j]; j++;
                }
                lit += String.fromCharCode(parseInt(oct, 8));
                i = j;
                continue;
            }
            // Three octal digits -> octal escape; else up to 2 digits = group.
            const d2 = repl[i + 2], d3 = repl[i + 3];
            if (d >= "1" && d <= "7" &&
                d2 >= "0" && d2 <= "7" && d3 >= "0" && d3 <= "7") {
                lit += String.fromCharCode(parseInt(d + d2 + d3, 8) & 0xff);
                i += 4;
                continue;
            }
            let num = d, j = i + 2;
            if (j < repl.length && repl[j] >= "0" && repl[j] <= "9") { num += repl[j]; j++; }
            flushLit();
            segs.push({ idx: parseInt(num, 10) });
            i = j;
            continue;
        }
        if (d === "g") {
            if (repl[i + 2] !== "<") throw new Error("missing < in replacement template");
            const close = repl.indexOf(">", i + 3);
            if (close === -1) throw new Error("missing >, unterminated name in replacement template");
            const name = repl.slice(i + 3, close);
            if (name === "") throw new Error("missing group name in replacement template");
            flushLit();
            if (/^\d+$/.test(name)) segs.push({ idx: parseInt(name, 10) });
            else segs.push({ name });
            i = close + 1;
            continue;
        }
        if (d === "\\") { lit += "\\"; i += 2; continue; }
        const esc = { n: "\n", t: "\t", r: "\r", f: "\f", v: "\v", a: "\x07", b: "\b" };
        if (esc[d] !== undefined) { lit += esc[d]; i += 2; continue; }
        if (/[A-Za-z]/.test(d)) throw new Error(`bad escape \\${d} at position ${i}`);
        lit += "\\" + d;
        i += 2;
    }
    flushLit();
    return segs;
}

// Expand a parsed template against a JS RegExp match array. Unmatched
// (but valid) groups substitute the empty string, as CPython >= 3.5 does;
// references to nonexistent groups raise like CPython's re.error.
function _expandTemplate(segs, m) {
    let out = "";
    for (const s of segs) {
        if (s.lit !== undefined) {
            out += s.lit;
        } else if (s.idx !== undefined) {
            if (s.idx >= m.length) throw new Error(`invalid group reference ${s.idx}`);
            out += m[s.idx] !== undefined ? m[s.idx] : "";
        } else {
            if (!m.groups || !(s.name in m.groups)) throw new Error(`unknown group name '${s.name}'`);
            out += m.groups[s.name] !== undefined ? m.groups[s.name] : "";
        }
    }
    return out;
}

// Shared engine for sub/subn: manual global-exec loop (rather than
// String.replace) so Python template semantics, count limiting, and
// zero-width-match advancement all live on one code path.
function _subImpl(pattern, repl, string, count, flags) {
    const pat = _checkPattern(pattern);
    _checkRepl(repl);
    // b8r3 (D-B8-re): a str repl on a bytes pattern with a bytes-like subject. CPython raises TypeError
    // `sequence item <i>: expected a bytes-like object, <T> found` when the pattern MATCHES (the str piece joins the
    // bytes result) and returns the subject when it does not; telling the two apart needs the bytes engine, so this
    // raises a TypeError (the kind CPython raises on every match) carrying the refusal text, never the
    // NotImplementedError a `except TypeError` would miss.
    const refusal = _isStr(repl)
        ? new TypeError(`${BYTES_REFUSAL} (a ${__pyTypeName(repl)} repl on a bytes pattern raises TypeError there when the `
            + `pattern matches: expected a bytes-like object, ${__pyTypeName(repl)} found)`)
        : undefined;
    string = _checkSubject(pat, string, refusal);
    const c = _compiled(pattern, flags), re = _engine(c, string), cp = _engU;
    const globalRe = new RegExp(re.source, __pyFnCall(__pyExcHost(re.flags.includes), re.flags, "g") ? re.flags : re.flags + "g");
    const callable = pyCallable(repl);
    const segs = callable || _isBytesLike(repl) ? null : _parseTemplate(String(__pyUnbox(repl)));
    const patInfo = _toPattern(pattern, flags, c);
    // CPython (_sre pattern_subx) collects the PIECES -- each non-empty gap of the subject and each replacement (a
    // callable's None adds nothing) -- and str-joins them at the end, so a non-str replacement (a bytes TEMPLATE, or
    // a callable returning bytes / int / ...) fails AFTER every call, at the first bad piece's index:
    // `sequence item <i>: expected str instance, <type> found`. `bad` remembers that first piece.
    let out = "";
    let last = 0;
    let n = 0;
    let pieces = 0;
    let bad = null;
    const piece = (v) => {
        if (_isStr(v)) { out += __pyUnbox(v); }
        else if (bad === null) { bad = `sequence item ${pieces}: expected str instance, ${__pyTypeName(v)} found`; }
        pieces++;
    };
    let m;
    while ((count === 0 || n < count) && (m = cp ? _execCp(globalRe, string) : globalRe.exec(string)) !== null) {
        if (m.index > last) piece(__pyFnCall(__pyExcHost(string.slice), string, last, m.index));
        if (segs === null) {
            const r = callable ? __pyCall(repl, [new Match(m, string, 0, patInfo, undefined, cp)]) : repl;
            if (r !== null && r !== undefined) piece(r);
        } else {
            out += _expandTemplate(segs, m);
            pieces++;
        }
        last = m.index + m[0].length;
        n++;
        if (m[0].length === 0) _adv(globalRe, string, cp);
    }
    if (bad !== null) throw new TypeError(bad);
    out += __pyFnCall(__pyExcHost(string.slice), string, last);
    return [out, n];
}

export function sub(pattern, repl, string, count = 0, flags) {
    return _subImpl(pattern, repl, string, count, flags)[0];
}

export function subn(pattern, repl, string, count = 0, flags) {
    const [s, n] = _subImpl(pattern, repl, string, count, flags);
    return __tup([s, n]);
}

export function split(pattern, string, maxsplit = 0, flags) {
    string = _checkTypes(pattern, string);
    // (pattern_split: `maxsplit` is a Py_ssize_t, through THE __index__ authority)
    maxsplit = __pyAsIndexInt(maxsplit);
    if (typeof maxsplit === "bigint") maxsplit = Number(maxsplit);
    // lincint R4: `Modules/_sre/sre.c::pattern_split`. The WHOLE string is searched from the last position
    // (never a slice of it: `^`, `\b` and a lookbehind read the text before the match), the text before each match
    // is appended and then EVERY group (None when it did not take part); an empty match splits, at the two ends too.
    const r0 = _engine(_compiled(pattern, flags), string), cp = _engU;
    const re = new RegExp(r0.source, __pyFnCall(__pyExcHost(r0.flags.replace), r0.flags, /[gy]/g, "") + "g");
    const parts = [];
    let last = 0;
    let n = 0;
    let m;
    while ((maxsplit === 0 || n < maxsplit) && (m = cp ? _execCp(re, string) : re.exec(string)) !== null) {
        parts.push(__pyFnCall(__pyExcHost(string.slice), string, last, m.index));
        for (let i = 1; i < m.length; i++) parts.push(m[i] !== undefined ? m[i] : null);
        last = m.index + m[0].length;
        n++;
        if (m[0].length === 0) _adv(re, string, cp); // the module's one iteration rule for an empty match
    }
    parts.push(__pyFnCall(__pyExcHost(string.slice), string, last));
    return __PY_STAMP_re.own(parts);
}

// Python re.Pattern: what re.compile() returns and what Match.re exposes.
// Previously compile() returned a plain object that module-level functions
// did NOT accept back (re.match(re.compile(p), s) matched nothing because
// _toRegex stringified the object) — BigCodeBench/1108.
const _F_NAMES = [["re.IGNORECASE", _F_I], ["re.LOCALE", _F_L], ["re.MULTILINE", _F_M], ["re.DOTALL", _F_S],
    ["re.UNICODE", _F_U], ["re.VERBOSE", _F_X], ["re.DEBUG", _F_DEBUG], ["re.ASCII", _F_A]];
export class Pattern {
    #pymade = __PY_STAMP_re.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)
    constructor(regex, pattern, bits = 0, c = { _regex: regex, pattern: null, _need: false }) {
        // (CPython: a Pattern is made by re.compile only; the type itself refuses construction)
        if (!(regex instanceof RegExp)) throw new TypeError("cannot create 're.Pattern' instances");
        this._regex = regex;         // underlying JS RegExp
        this._c = c;                 // its compiled form (`_compiled`; `_engine` and `_oneAttempt` read it)
        this.pattern = pattern;      // original Python pattern text
        // CPython's `Pattern.flags`: the flag word after fix_flags (a str pattern always carries UNICODE)
        this.flags = bits | _F_U;
    }

    // `pos` / `endpos` (#678 D): honoured as SRE's state window (`_window`), never ignored
    search(string, pos, endpos) {
        return pos === undefined && endpos === undefined ? search(this, string) : _searchAt(this, string, pos, endpos, 0);
    }
    match(string, pos, endpos) {
        return pos === undefined && endpos === undefined ? match(this, string) : _searchAt(this, string, pos, endpos, 1);
    }
    fullmatch(string, pos, endpos) {
        return pos === undefined && endpos === undefined ? fullmatch(this, string) : _searchAt(this, string, pos, endpos, 2);
    }
    findall(string, pos, endpos) {
        return pos === undefined && endpos === undefined ? findall(this, string) : _findallAt(this, string, pos, endpos);
    }
    finditer(string, pos, endpos) {
        if (pos === undefined && endpos === undefined) return finditer(this, string);
        const w = _window(this, string, pos, endpos);
        return __PY_STAMP_re.fresh(_finditerAt(this, string, w, false));
    }
    sub(repl, string, count = 0) { return sub(this, repl, string, count); }
    subn(repl, string, count = 0) { return subn(this, repl, string, count); }
    split(string, maxsplit = 0) { return split(this, string, maxsplit); }

    // Modules/_sre/sre.c::pattern_repr: `re.compile(%.200R)` or `re.compile(%.200R, <flags>)`; UNICODE is omitted
    // for a str pattern, the named flags come in sre.c's order, what is left prints as `0x%x`
    __repr__() {
        let flags = this.flags;
        if ((flags & (_F_L | _F_U | _F_A)) === _F_U) flags &= ~_F_U;
        const items = [];
        for (const [name, bit] of _F_NAMES) {
            if (flags & bit) { items.push(name); flags &= ~bit; }
        }
        if (flags) items.push("0x" + (flags >>> 0).toString(16)); // (`%x` of the C int's bits)
        const pat = Array.from(pyRepr(this.pattern)).slice(0, 200).join("");
        return items.length > 0 ? `re.compile(${pat}, ${items.join("|")})` : `re.compile(${pat})`;
    }
    toString() { return __pyFnCall(__pyExcHost(this.__repr__), this); }
}

export function compile(pattern, flags) {
    _checkTypes(pattern, undefined);
    return _toPattern(pattern, flags);
}

// b8r3: CPython's `re.escape`: a str (a `class S(str)` box unboxed: the result is a plain str on both shipped
// paths) is escaped; a bytes-like is the documented refusal; anything else fails CPython's `str(pattern, 'latin1')`:
// `decoding to str: need a bytes-like object, <T> found`. The escaped set is CPython's `_special_chars_map`
// (`()[]{}?*+-|^$\\.&~# \t\n\r\v\f`); every one is an identity escape in the non-unicode RegExp `_toRegex` builds.
export function escape(string) {
    if (_isBytesLike(string)) throw _bytesRefusal();
    const s = __pyUnbox(string);
    if (typeof s !== "string") {
        throw new TypeError(`decoding to str: need a bytes-like object, ${__pyTypeName(string)} found`);
    }
    return s.replace(/[()[\]{}?*+\-|^$\\.&~# \t\n\r\v\f]/g, "\\$&");
}

// #490/#513 (R1.8): stamp every export — and its exported classes' methods —
// with its binding gate: a CPython signature (keywords bind through the ONE
// binder), a keyword-consumer flag, or nothing (keywords are LOUD, #513).
// The module's OWN namespace is walked, so a new export is stamped too.
import * as __pyStdlibSelf from "./re.js";
import { __pyStdlibStamp } from "../runtime.js";
__pyStdlibStamp("re", __pyStdlibSelf, {
    "sub": "(pattern, repl, string, count=0, flags=0)",
    "subn": "(pattern, repl, string, count=0, flags=0)",
    "split": "(pattern, string, maxsplit=0, flags=0)",
    "findall": "(pattern, string, flags=0)",
    "finditer": "(pattern, string, flags=0)",
    "search": "(pattern, string, flags=0)",
    "match": "(pattern, string, flags=0)",
    "fullmatch": "(pattern, string, flags=0)",
    "compile": "(pattern, flags=0)",
    "escape": "(pattern)",
    "Pattern.sub": "(repl, string, count=0)",
    "Pattern.subn": "(repl, string, count=0)",
    "Pattern.split": "(string, maxsplit=0)"
}, []);

//# sourceMappingURL=re.js.map
