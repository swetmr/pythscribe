// PythScribe standard library: datetime module
// Maps Python datetime classes to JavaScript Date wrappers
import { __pyExcHost, __pyFnCall } from "../runtime.js"; // THE Python-call authority

import { __pyF, pyRepr, pyStr, __norm, __isFloat, __intTrueDiv, __pyAsIndexInt } from "../operators.js"; // Option B float box; the int / float authorities
import { __pyTypeName, __pyIsKw, __pyBindSig, __pyUnbox, __pyStrData, ValueError, OverflowError, TypeError as TypeError_, NotImplementedError, Exception } from "../runtime.js"; // #467: the ONE type-name source
// A.4-U: the ONE Unicode authority (strptime classes, the isoformat separator; requirements 3.4e)
import { __ucdClass, __sreFoldClass, __isoSepIndex, __ucdDecimal, __ucdIsspace, __ucdCodePoints, __ucdFromCodePoints } from "../ucd.js";
// #490 B1: CPython's POSITIONAL-or-keyword replace() signatures. They are the
// stamped signatures (keywords bind through __pyBindSig), so
// `date(2020, 1, 1).replace(2021)` binds `year` — the old bag-only
// `replace(kw = {})` read the positional 2021 as the bag and dropped it.
// the creation stamp shared by every runtime copy (runtime.js `__pyMade`)
export const __PY_STAMP_datetime = ((k, make) => { const g = globalThis, v = g[k]; if (v !== undefined && v !== null) return v; const s = make(); try { g[k] = s; } catch { /* a global that takes no new property (non-extensible, sealed, frozen, the key read-only): this module keeps its own */ } return s; })(Symbol.for("pyths.made.stamp"), () => { // <pyths-made-stamp>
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
const _DATE_REPLACE_SIG = "(year=, month=, day=)";
const _DATETIME_REPLACE_SIG = "(year=, month=, day=, hour=, minute=, second=, microsecond=, tzinfo=)";
// An OMITTED field (undefined: unbound by the binder) keeps the current value;
// an explicit argument must be an int, as in CPython — `replace(None)` or
// `replace(month=1.5)` is a TypeError, never "unchanged" (posarg r1 codex B1).
const _keep = (v, cur) => {
    if (v === undefined) return cur;
    if (typeof v === "boolean") return Number(v);
    if (typeof v === "bigint" || (typeof v === "number" && Number.isInteger(v))) return v;
    const e = new Error(`'${__pyTypeName(v)}' object cannot be interpreted as an integer`);
    e.name = "TypeError"; throw e;
};

// ------------------------------------------------------------------ A.4-U (spec 25-09-26-lib-full-unicode-strings,
// requirements 3.4e, plan MU1 1.3b): strptime / fromisoformat, derived from CPython 3.14.7's Lib/_strptime.py and
// Modules/_datetimemodule.c. Unicode data comes from ucd.js only (generated classes; never JS \d/\s or the `i` flag).

// CPython's validation messages (check_date_args / check_time_args, 3.14.7).
function _dtDaysIn(y, m) {
    return [31, (y % 4 === 0 && (y % 100 !== 0 || y % 400 === 0)) ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1];
}
function _dtCheckDate(y, m, d) {
    if (y < 1 || y > 9999) throw new ValueError(`year must be in 1..9999, not ${y}`);
    if (m < 1 || m > 12) throw new ValueError(`month must be in 1..12, not ${m}`);
    const dim = _dtDaysIn(y, m);
    if (d < 1 || d > dim) throw new ValueError(`day ${d} must be in range 1..${dim} for month ${m} in year ${y}`);
}
function _dtCheckTime(H, M, S, us) {
    if (H < 0 || H > 23) throw new ValueError(`hour must be in 0..23, not ${H}`);
    if (M < 0 || M > 59) throw new ValueError(`minute must be in 0..59, not ${M}`);
    if (S < 0 || S > 59) throw new ValueError(`second must be in 0..59, not ${S}`);
    if (us < 0 || us > 999999) throw new ValueError(`microsecond must be in 0..999999, not ${us}`);
}
// proleptic Gregorian ordinals (CPython's _ymd2ord / _ord2ymd)
function _dtDaysBeforeYear(y) {
    const p = y - 1;
    return p * 365 + Math.floor(p / 4) - Math.floor(p / 100) + Math.floor(p / 400);
}
function _dtYmdToOrd(y, m, d) {
    let n = _dtDaysBeforeYear(y) + d;
    for (let k = 1; k < m; k++) n += _dtDaysIn(y, k);
    return n;
}
function _dtOrdToYmd(n) {
    // the inverse, by year search (ordinals of the 1..9999 range); `n` >= 1
    let y = Math.max(1, Math.floor(n / 365.2425));
    while (_dtDaysBeforeYear(y + 1) < n) y++;
    while (_dtDaysBeforeYear(y) >= n) y--;
    let r = n - _dtDaysBeforeYear(y);
    let m = 1;
    while (r > _dtDaysIn(y, m)) {
        r -= _dtDaysIn(y, m);
        m++;
    }
    return [y, m, r];
}

// re.PatternError (A.4a's class, re.js, once it exists: the regex spec's XU-1 hand-off). Until then this local class
// carries CPython's name, base (Exception) and message, so a repeated directive RAISES, never returns a value.
export class PatternError extends Exception {
    static __name__ = "PatternError";
    static { __PY_STAMP_datetime.own(this); } // the creation stamp of the class object (`type_new`)
    static __module__ = "re";
}

// _strptime.TimeRE (3.14.7) for the nine modelled directives, verbatim (requirements 3.4e table).
const _STRP_TIMERE = {
    d: "(?P<d>3[0-1]|[1-2]\\d|0[1-9]|[1-9]| [1-9])",
    f: "(?P<f>[0-9]{1,6})",
    H: "(?P<H>2[0-3]|[0-1]\\d|\\d| \\d)",
    j: "(?P<j>36[0-6]|3[0-5]\\d|[1-2]\\d\\d|0[1-9]\\d|00[1-9]|[1-9]\\d|0[1-9]|[1-9])",
    m: "(?P<m>1[0-2]|0[1-9]|[1-9])",
    M: "(?P<M>[0-5]\\d|\\d)",
    S: "(?P<S>6[0-1]|[0-5]\\d|\\d)",
    y: "(?P<y>\\d\\d)",
    Y: "(?P<Y>\\d\\d\\d\\d)",
};
// the other TimeRE keys of 3.14.7: valid directives this runtime does not model (a loud refusal, never a guess)
const _STRP_UNMODELLED = new Set(["A", "B", "G", "I", "OC", "OH", "OI", "OM", "OS", "Od", "Oe", "Om", "Op", "Ow", "Oy",
    "P", "R", "T", "U", "V", "W", "X", "Z", "a", "b", "c", "e", "k", "l", "p", "r", "u", "w", "x", "z"]);
const _STRP_SPECIAL = new Set([..."\\.^$*+?(){}[]|"]);
const _STRP_CACHE = new Map();

function _strpCompile(format) {
    const cached = _STRP_CACHE.get(format);
    if (cached) return cached;
    const SP = __ucdClass("space"), DEC = __ucdClass("decimal");
    const cps = __ucdCodePoints(format);
    let py = "";                     // CPython's pattern text (for the PatternError position)
    let js = "^";                    // the transliterated JS source (`u` flag)
    const groups = [];               // directive names in pattern order
    const seen = new Map();          // name -> group number
    const jsOf = (src) => (($r) => __pyFnCall(__pyExcHost($r.replace), $r, /\\d/g, `[${DEC}]`))(__pyFnCall(__pyExcHost(src.replace), src, /\(\?P<[A-Za-z]+>/g, "("));
    let i = 0;
    while (i < cps.length) {
        const c = cps[i];
        if (__ucdIsspace(c)) {
            while (i < cps.length && __ucdIsspace(cps[i])) i++;
            py += "\\s+";
            js += `[${SP}]+`;
            continue;
        }
        if (c === 0x27) {
            py += "['ʼ]";
            js += "['ʼ]";
            i++;
            continue;
        }
        if (c === 0x25) {
            // %[-_0^#]*[0-9]*([OE]?\\?.?)
            let k = i + 1;
            while (k < cps.length && "-_0^#".includes(String.fromCodePoint(cps[k]))) k++;
            while (k < cps.length && cps[k] >= 0x30 && cps[k] <= 0x39) k++;
            let key = "";
            if (k < cps.length && (cps[k] === 0x4F || cps[k] === 0x45)) key += String.fromCodePoint(cps[k++]);
            if (k < cps.length && __ucdIsspace(cps[k])) key += "\\s";          // CPython sees the `\s+` it inserted
            else if (k < cps.length) key += String.fromCodePoint(cps[k++]);
            if (key === "%") {
                py += "%";
                js += "%";
            } else if (Object.hasOwn(_STRP_TIMERE, key)) {
                const src = _STRP_TIMERE[key];
                if (seen.has(key)) {
                    throw new PatternError(`redefinition of group name '${key}' as group ${groups.length + 1}; was group `
                        + `${seen.get(key)} at position ${py.length + 4}`);
                }
                groups.push(key);
                seen.set(key, groups.length);
                py += src;
                js += jsOf(src);
            } else if (_STRP_UNMODELLED.has(key)) {
                throw new NotImplementedError(`strptime directive '%${key}' is not supported by PythScribe (see the coverage policy in docs/known-limitations.md); `
                    + "the modelled directives are %d %f %H %j %m %M %S %y %Y and %%");
            } else {
                const bad = key.replace("\\s", "");
                if (bad === "") throw new ValueError(`stray % in format '${format}'`);
                throw new ValueError(`'${bad.replace("\\", "")}' is a bad directive in format '${format}'`);
            }
            i = k;
            continue;
        }
        // a format literal: escaped in CPython's text; matched under sre IGNORECASE (rule 4) through its class
        const ch = String.fromCodePoint(c);
        py += _STRP_SPECIAL.has(ch) ? "\\" + ch : ch;
        js += `[${__sreFoldClass(c)}]`;
        i++;
    }
    const compiled = { re: new RegExp(js, "u"), groups };
    _STRP_CACHE.set(format, compiled);
    return compiled;
}

function _strpInt(text) {
    // CPython converts each group with int(): the ' [1-9]' / ' \d' TimeRE alternatives (a space-padded %d / %H)
    // carry a leading U+0020, which int() strips -- it is not a digit.
    let v = 0;
    for (const cp of __ucdCodePoints(text)) {
        if (cp === 0x20) continue;
        const d = cp < 0x80 ? cp - 0x30 : __ucdDecimal(cp);
        v = v * 10 + d;
    }
    return v;
}

function _strptime(dataString, format) {
    // CPython's _PyArg_BadArgument text: 1-based position, the bare type name, None spelled 'None'
    const bad = (pos, v) => new TypeError_(`strptime() argument ${pos} must be str, not ${v == null ? "None" : __pyTypeName(v)}`);
    if (typeof dataString !== "string") throw bad(1, dataString);
    if (typeof format !== "string") throw bad(2, format);
    const { re, groups } = _strpCompile(format);
    const m = __pyFnCall(__pyExcHost(re.exec), re, dataString);
    if (m === null) throw new ValueError(`time data ${pyRepr(dataString)} does not match format ${pyRepr(format)}`);
    if (m[0].length !== dataString.length) throw new ValueError(`unconverted data remains: ${dataString.slice(m[0].length)}`);
    let year = null, month = 1, day = 1, hour = 0, minute = 0, second = 0, fraction = 0, julian = null;
    __pyFnCall(__pyExcHost(groups.forEach), groups, (g, idx) => {           // rule 7: pattern (format) order; a later year directive wins
        const t = m[idx + 1];
        if (g === "y") {
            const v = _strpInt(t);
            year = v <= 68 ? v + 2000 : v + 1900;
        } else if (g === "Y") year = _strpInt(t);
        else if (g === "m") month = _strpInt(t);
        else if (g === "d") day = _strpInt(t);
        else if (g === "H") hour = _strpInt(t);
        else if (g === "M") minute = _strpInt(t);
        else if (g === "S") second = _strpInt(t);
        else if (g === "f") fraction = _strpInt(t + "0".repeat(6 - __ucdCodePoints(t).length));
        else if (g === "j") julian = _strpInt(t);
    });
    let leapFix = false;
    if (year === null) {
        if (month === 2 && day === 29) {
            year = 1904;
            leapFix = true;
        } else {
            year = 1900;
        }
    }
    if (julian === null) {
        _dtCheckDate(year, month, day);     // datetime_date(year, month, day) (the weekday computation)
    } else {
        _dtCheckDate(year, 1, 1);           // datetime_date(year, 1, 1).toordinal()
        const ord = julian - 1 + _dtYmdToOrd(year, 1, 1);
        if (ord < 1 || ord > _dtYmdToOrd(9999, 12, 31)) {
            throw new ValueError(`year must be in 1..9999, not ${ord < 1 ? 0 : 10000}`);
        }
        [year, month, day] = _dtOrdToYmd(ord);
    }
    if (leapFix) year = 1900;
    _dtCheckDate(year, month, day);
    _dtCheckTime(hour, minute, second, fraction);
    return new datetime(year, month, day, hour, minute, second, fraction);
}

// fromisoformat (requirements 3.4e last paragraph; Modules/_datetimemodule.c on an ASCII string): the EXTENDED date
// format only (the basic and week formats are the split-out grammar: refused, loudly), the time part per
// parse_isoformat_time / parse_hh_mm_ss_ff, and every field range-checked with CPython's messages. A NaN field is
// impossible by construction (each field is a parsed digit run).
function _isoBad(s) {
    return new ValueError(`Invalid isoformat string: ${pyRepr(s)}`);
}
function _isoDigits(s, i, n) {
    let v = 0;
    for (let k = 0; k < n; k++) {
        const c = __pyFnCall(__pyExcHost(s.charCodeAt), s, i + k);
        if (!(c >= 0x30 && c <= 0x39)) return -1;
        v = v * 10 + (c - 0x30);
    }
    return v;
}
function _isoDate(s, src) {                 // `s` = the date part (ASCII); null when not YYYY-MM-DD
    if (s.length !== 10 || s[4] !== "-" || s[7] !== "-") return null;
    const y = _isoDigits(s, 0, 4), m = _isoDigits(s, 5, 2), d = _isoDigits(s, 8, 2);
    if (y < 0 || m < 0 || d < 0) throw _isoBad(src);
    return [y, m, d];
}
function _isoHms(t, end) {                  // parse_hh_mm_ss_ff on t[0:end]: [H, M, S, us, rest-ok] or null
    const vals = [0, 0, 0];
    let p = 0, sep = true;
    for (let i = 0; i < 3; i++) {
        const v = _isoDigits(t, p, 2);
        if (v < 0 || p + 2 > end) return null;
        vals[i] = v;
        p += 2;
        const c = p < end ? t[p] : "";
        p++;
        if (i === 0) sep = c === ":";
        if (p > end) return [...vals, 0, c === ""];
        if (sep && c === ":") {
            if (i === 2) return null;
            continue;
        }
        if (c === "." || c === ",") {
            if (i < 2) return null;
            let us = 0, n = 0;
            while (p < end && n < 6 && __pyFnCall(__pyExcHost(t.charCodeAt), t, p) >= 0x30 && __pyFnCall(__pyExcHost(t.charCodeAt), t, p) <= 0x39) {
                us = us * 10 + (__pyFnCall(__pyExcHost(t.charCodeAt), t, p) - 0x30);
                p++;
                n++;
            }
            if (n === 0) return null;
            us *= 10 ** (6 - n);
            while (p < end && __pyFnCall(__pyExcHost(t.charCodeAt), t, p) >= 0x30 && __pyFnCall(__pyExcHost(t.charCodeAt), t, p) <= 0x39) p++;
            return [...vals, us, p === end];
        }
        if (!sep) {
            p--;
            continue;
        }
        return null;
    }
    return [...vals, 0, p >= end];
}
function _isoTime(t, src) {                 // [H, M, S, us, tzinfo|null]
    let tz = 0;
    while (tz < t.length && t[tz] !== "Z" && t[tz] !== "+" && t[tz] !== "-") tz++;
    const r = _isoHms(t, tz);
    if (r === null || !r[4]) throw _isoBad(src);
    if (tz === t.length) return [r[0], r[1], r[2], r[3], null];
    if (t[tz] === "Z") {
        if (tz + 1 !== t.length) throw _isoBad(src);
        return [r[0], r[1], r[2], r[3], timezone.utc];
    }
    const sign = t[tz] === "-" ? -1 : 1;
    const o = _isoHms(__pyFnCall(__pyExcHost(t.slice), t, tz + 1), t.length - tz - 1);
    if (o === null || !o[4]) throw _isoBad(src);
    const secs = o[0] * 3600 + o[1] * 60 + o[2];
    const off = new timedelta(0, sign * secs, sign * o[3]);
    if (secs >= 86400) {
        throw new ValueError("offset must be a timedelta strictly between -timedelta(hours=24) and timedelta(hours=24), "
            + `not ${__pyFnCall(__pyExcHost(off.__repr__), off)}`);
    }
    return [r[0], r[1], r[2], r[3], new timezone(off)];
}
function _isoCountNonAscii(s) {
    let n = 0;
    for (const cp of __ucdCodePoints(s)) if (cp >= 0x80) n++;
    return n;
}
function _dateFromIso(s) {
    if (typeof s !== "string") throw new TypeError_(`fromisoformat: argument must be str`);
    if (_isoCountNonAscii(s) > 0) throw _isoBad(s);
    const ymd = _isoDate(s, s);
    if (ymd === null) throw _isoBad(s);
    _dtCheckDate(...ymd);
    return new date(...ymd);
}
function _datetimeFromIso(s) {
    if (typeof s !== "string") throw new TypeError_(`fromisoformat: argument must be str`);
    let t = s;
    const nonAscii = _isoCountNonAscii(s);
    if (nonAscii > 0) {
        const cps = __ucdCodePoints(s);
        const sep = __isoSepIndex(s);
        // the ONE admitted non-ASCII cp: the date/time separator, with a time part after it
        if (nonAscii !== 1 || sep < 0 || sep >= cps.length - 1 || cps[sep] < 0x80) throw _isoBad(s);
        cps[sep] = 0x54;
        t = __ucdFromCodePoints(cps);
    }
    if (t.length < 7) throw _isoBad(s);
    const sep = __isoSepIndex(t);
    if (sep < 0) throw _isoBad(s);
    const ymd = _isoDate(__pyFnCall(__pyExcHost(t.slice), t, 0, sep), s);
    if (ymd === null) throw _isoBad(s);
    let H = 0, M = 0, S = 0, us = 0, tz = null;
    if (t.length > sep) [H, M, S, us, tz] = _isoTime(__pyFnCall(__pyExcHost(t.slice), t, sep + 1), s);
    let [y, m, d] = ymd;
    _dtCheckDate(y, m, d);
    // CPython 3.14 _datetimemodule.c: hour 24 is the next day's midnight when minute, second and microsecond are 0
    // (checked after the date, before the time ranges); the rolled date is range-checked again (9999-12-31T24:00).
    if (H === 24) {
        if (M !== 0 || S !== 0 || us !== 0) throw new ValueError("minute, second, and microsecond must be 0 when hour is 24");
        H = 0;
        if (++d > _dtDaysIn(y, m)) {
            d = 1;
            if (++m > 12) {
                m = 1;
                y++;
            }
        }
        _dtCheckDate(y, m, d);
    }
    _dtCheckTime(H, M, S, us);
    const out = new datetime(y, m, d, H, M, S, us);
    out.tzinfo = tz;
    return out;
}

// Modules/_datetimemodule.c: a date / time field is PyArg "i" (an int through THE __index__ authority), then
// check_date_args / check_time_args (this module's `_dtCheckDate` / `_dtCheckTime`).
function __dtInt(v) {
    const n = __pyAsIndexInt(v);
    return typeof n === "bigint" ? Number(n) : n;
}
// CPython's timedelta (Modules/_datetimemodule.c, 3.14.7): the value is a whole number of
// microseconds held as three C ints (days, seconds, microseconds; 0 <= seconds < 86400,
// 0 <= microseconds < 10**6, days carries the sign). Here it is the exact total in a BigInt
// (`_us`); the three fields are derived from it by floor divmod, as microseconds_to_delta_ex
// does, and returned as canonical ints (__norm of a BigInt: never -0). total_seconds() is
// delta_total_seconds: the exact int true division total_us / 10**6, boxed as a float.
const _TD_FACTORS = [ // delta_new's accum() order (the leftover sums in this order)
    ["microseconds", 1n], ["milliseconds", 1000n], ["seconds", 1000000n], ["minutes", 60000000n],
    ["hours", 3600000000n], ["days", 86400000000n], ["weeks", 604800000000n],
];
const _TD_DAY_US = 86400000000n;
const _TD_MAX_DAYS = 999999999n;
// PyLong_FromDouble of an integral double (modf's intpart): inf / nan raise as CPython does.
const _tdIntOfDouble = (d) => {
    if (Number.isNaN(d)) throw new ValueError("cannot convert float NaN to integer");
    if (!Number.isFinite(d)) throw new OverflowError("cannot convert float infinity to integer");
    return BigInt(d);
};
// accum(): an int component is exact; a float component adds its integral part exactly and its
// fractional part (scaled by the factor, in double arithmetic) partly to the sum and partly to
// the leftover microseconds (`left[0]`).
function _tdAccum(tag, sofar, num, factor, left) {
    const v = __pyUnbox(num); // an int / float subclass instance is its base value
    if (typeof v === "boolean") return sofar + (v ? factor : 0n);
    if (typeof v === "bigint") return sofar + v * factor;
    if (typeof v === "number" && Number.isInteger(v)) return sofar + BigInt(v) * factor; // an unboxed integer Number is an int
    if (__isFloat(v)) {
        const dnum = Number(__pyFnCall(__pyExcHost(v.valueOf), v));
        if (!Number.isFinite(dnum)) return sofar + _tdIntOfDouble(dnum) * factor;
        let intpart = Math.trunc(dnum);
        let fracpart = dnum - intpart;
        const sum = sofar + _tdIntOfDouble(intpart) * factor;
        if (fracpart === 0) return sum;
        const scaled = Number(factor) * fracpart;
        intpart = Math.trunc(scaled);
        fracpart = scaled - intpart;
        left[0] += fracpart;
        return sum + _tdIntOfDouble(intpart);
    }
    // the builtins TypeError (the `_keep` pattern above), not the runtime's TypeError_ class
    const e = new Error(`unsupported type for timedelta ${tag} component: ${__pyTypeName(num)}`);
    e.name = "TypeError"; throw e;
}
// C round() (<math.h>): half away from zero, decided on the EXACT value. `x - trunc(x)` is exact
// (no addition before the comparison: `x + 0.5` would round the predecessor of 0.5 up to 1.0).
// A zero or a value in (-0.5, 0] keeps trunc's sign, as round(-0.4) is -0.0 in C.
const _cRound = (x) => {
    const t = Math.trunc(x);
    return Math.abs(x - t) >= 0.5 ? t + Math.sign(x) : t;
};
const _bigFloorDivmod = (a, b) => {
    let q = a / b, r = a % b;
    if (r !== 0n && (r < 0n) !== (b < 0n)) { q -= 1n; r += b; }
    return [q, r];
};

const _TD_SIG = "(days=, seconds=, microseconds=, milliseconds=, minutes=, hours=, weeks=)";
export class timedelta {
    #pymade = __PY_STAMP_datetime.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)
    // #490 audit: CPython's POSITIONAL-or-keyword signature — keywords bind
    // through the stamped signature (__pyBindSig), so `timedelta(1)` is one
    // day (the old destructured-options form silently made it 0).
    constructor(days, seconds, microseconds, milliseconds, minutes, hours, weeks) {
        // A call through the module attribute (`datetime.timedelta(seconds=1)`) hands the keywords over as ONE
        // marked carrier (the import form binds them before the call): bind it through the same signature.
        if (arguments.length > 0 && __pyIsKw(arguments[arguments.length - 1])) {
            [days, seconds, microseconds, milliseconds, minutes, hours, weeks] = __pyBindSig("timedelta", _TD_SIG, arguments);
        }
        const args = [microseconds, milliseconds, seconds, minutes, hours, days, weeks];
        let x = 0n;
        const left = [0.0];
        for (let i = 0; i < 7; i++) {
            if (args[i] !== undefined) x = _tdAccum(_TD_FACTORS[i][0], x, args[i], _TD_FACTORS[i][1], left);
        }
        const leftover = left[0];
        if (leftover !== 0) {
            // delta_new: round the leftover to the nearest whole microsecond, half to even on x's parity.
            let whole = _cRound(leftover);
            if (Math.abs(whole - leftover) === 0.5) {
                const odd = (x & 1n) !== 0n ? 1 : 0;
                whole = 2.0 * _cRound((leftover + odd) * 0.5) - odd;
            }
            x += BigInt(whole);
        }
        __pyFnCall(__pyExcHost(this._setUs), this, x);
    }

    // microseconds_to_delta_ex + new_delta's range check.
    _setUs(x) {
        const [sec, us] = _bigFloorDivmod(x, 1000000n);
        const [d, s] = _bigFloorDivmod(sec, 86400n);
        // _PyLong_AsInt(days) first (a C int), then new_delta's range check.
        if (d > 2147483647n || d < -2147483648n) throw new OverflowError("Python int too large to convert to C int");
        if (d > _TD_MAX_DAYS || d < -_TD_MAX_DAYS) throw new OverflowError(`days=${d}; must have magnitude <= 999999999`);
        this._us = x;
        this._days = __norm(d); // |days| <= 999999999: a Number, never -0 (Number(0n) is +0)
        this._secs = Number(s);
        this._usecs = Number(us);
    }

    // The total in milliseconds, a double (the internal unit of the date / datetime / timezone arithmetic).
    get _ms() { return Number(this._us) / 1000; }

    get days() { return this._days; }
    get seconds() { return this._secs; }
    get microseconds() { return this._usecs; }

    // delta_total_seconds: delta_to_microseconds(self) / 10**6, an int true division (a float).
    // A safe-integer total is an exact double, so one IEEE division is already the correctly rounded quotient
    // (pyDiv's rule); a larger total takes the exact int true division authority.
    total_seconds() {
        const x = this._us;
        return __pyF(x >= -9007199254740991n && x <= 9007199254740991n ? Number(x) / 1e6 : __intTrueDiv(x, 1000000n));
    }

    toString() {
        const d = this.days;
        const s = this.seconds;
        const h = Math.floor(s / 3600);
        const m = Math.floor((s % 3600) / 60);
        const sec = s % 60;
        const time = `${h}:${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}`;
        return d ? `${d} day${Math.abs(d) !== 1 ? "s" : ""}, ${time}` : time;
    }

    // autotester module_datetime: CPython repr — keyword form listing only
    // the nonzero normalized components; all-zero is 'datetime.timedelta(0)'.
    __repr__() {
        const parts = [];
        if (this.days) parts.push(`days=${this.days}`);
        if (this.seconds) parts.push(`seconds=${this.seconds}`);
        if (this.microseconds) parts.push(`microseconds=${this.microseconds}`);
        if (parts.length === 0) return "datetime.timedelta(0)";
        return `datetime.timedelta(${parts.join(", ")})`;
    }

    __eq__(other) {
        return other instanceof timedelta && this._us === other._us;
    }

    __lt__(other) {
        if (!(other instanceof timedelta)) {
            const e = new Error("'<' not supported between instances of 'datetime.timedelta' and '" + __pyTypeName(other) + "'"); // #467
            e.name = "TypeError"; throw e;
        }
        return this._us < other._us;
    }
}

// autotester module_datetime: fixed-offset timezone (previously missing —
// `from datetime import timezone` was an ImportError-shaped failure).
export class timezone {
    #pymade = __PY_STAMP_datetime.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)
    constructor(offset, name) {
        // timezone_new's "O!|U:timezone": argument 1 a timedelta, argument 2 (when given) a str.
        const tn = (v) => (v == null ? "None" : __pyTypeName(v));
        if (!(offset instanceof timedelta)) {
            throw new TypeError_(`timezone() argument 1 must be datetime.timedelta, not ${tn(offset)}`);
        }
        if (name !== undefined && typeof name !== "string") {
            throw new TypeError_(`timezone() argument 2 must be str, not ${tn(name)}`);
        }
        // timezone.__new__ (new_timezone): the offset is strictly inside one day.
        if (offset._us <= -86400000000n || offset._us >= 86400000000n) {
            throw new ValueError("offset must be a timedelta strictly between -timedelta(hours=24) and "
                + `timedelta(hours=24), not ${__pyFnCall(__pyExcHost(offset.__repr__), offset)}`);
        }
        this._offset = offset;
        this._name = name;
    }

    utcoffset(_dt) { return this._offset; }

    // timezone_str: "UTC" for a zero offset, else "UTC" + format_utcoffset(":").
    tzname(_dt) {
        if (this._name !== undefined) return this._name;
        if (this._offset._us === 0n) return "UTC";
        return `UTC${_offsetStr(this._offset)}`;
    }

    __eq__(other) {
        return other instanceof timezone && this._offset._ms === other._offset._ms
            && this._name === other._name;
    }

    __repr__() {
        if (this === timezone.utc) return "datetime.timezone.utc";
        const off = __pyFnCall(__pyExcHost(this._offset.__repr__), this._offset);
        return this._name === undefined
            ? `datetime.timezone(${off})`
            : `datetime.timezone(${off}, '${this._name}')`;
    }

    toString() { return __pyFnCall(__pyExcHost(this.tzname), this, null); }
}
timezone.utc = new timezone(new timedelta());

export class date {

    #pymade = __PY_STAMP_datetime.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)
    constructor(year, month, day) {
        if (arguments.length > 0 && __pyIsKw(arguments[arguments.length - 1])) {
            [year, month, day] = __pyBindSig("date", "(year, month, day)", arguments);
        }
        year = __dtInt(year); month = __dtInt(month); day = __dtInt(day);
        _dtCheckDate(year, month, day);
        this.year = year;
        this.month = month;
        this.day = day;
    }

    static today() {
        const d = new Date();
        return new date(d.getFullYear(), d.getMonth() + 1, d.getDate());
    }

    // A.4-U D-S13: the extended ASCII format, field ranges checked; a cp >= 0x80 raises CPython's message (the old
    // split("-").map(Number) returned NaN fields, silently).
    static fromisoformat(s) {
        return _dateFromIso(s);
    }

    isoformat() {
        return `${String(this.year).padStart(4, "0")}-${String(this.month).padStart(2, "0")}-${String(this.day).padStart(2, "0")}`;
    }

    weekday() {
        const d = new Date(this.year, this.month - 1, this.day);
        return (d.getDay() + 6) % 7; // Python: Monday=0
    }

    isoweekday() { return __pyFnCall(__pyExcHost(this.weekday), this) + 1; }

    // date.replace(year, month, day) — positional-or-keyword (#490 B1). EVERY
    // entry (a direct positional call, a marked carrier, a pre-bound list)
    // binds through the ONE binder: arity/duplicate errors are CPython's.
    replace() {
        const [year, month, day] = __pyBindSig("replace", _DATE_REPLACE_SIG, arguments);
        return new date(_keep(year, this.year), _keep(month, this.month), _keep(day, this.day));
    }

    ctime() {
        return _ctime(this.year, this.month, this.day, 0, 0, 0);
    }

    __repr__() {
        return `datetime.date(${this.year}, ${this.month}, ${this.day})`;
    }

    __lt__(other) {
        if (!(other instanceof date)) {
            const e = new Error("'<' not supported between instances of 'datetime.date' and '" + __pyTypeName(other) + "'"); // #470: same class as #467 — computed name, never a literal "other"
            e.name = "TypeError"; throw e;
        }
        return this.year !== other.year ? this.year < other.year
            : this.month !== other.month ? this.month < other.month
            : this.day < other.day;
    }

    strftime(fmt) {
        return _strftime(fmt, null, this.year, this.month, this.day, 0, 0, 0);
    }

    __format__(fmt) {
        return _dateFormat(this, fmt, arguments.length);
    }

    __eq__(other) {
        return other instanceof date && this.year === other.year && this.month === other.month && this.day === other.day;
    }

    __sub__(other) {
        if (other instanceof date) {
            const d1 = new Date(this.year, this.month - 1, this.day);
            const d2 = new Date(other.year, other.month - 1, other.day);
            return new timedelta(0, 0, 0, d1 - d2);
        }
        if (other instanceof timedelta) {
            // CPython: date - timedelta subtracts only the normalized DAYS
            // component (`self + timedelta(-other.days)`), so
            // d + delta - delta round-trips even when delta has a time part.
            return __pyFnCall(__pyExcHost(this._addDays), this, -other.days);
        }
    }

    __add__(other) {
        if (other instanceof timedelta) {
            // CPython: only the normalized days component moves a date.
            return __pyFnCall(__pyExcHost(this._addDays), this, other.days);
        }
    }

    _addDays(n) {
        const d = new Date(this.year, this.month - 1, this.day);
        d.setDate(d.getDate() + n);
        return new date(d.getFullYear(), d.getMonth() + 1, d.getDate());
    }

    toString() { return __pyFnCall(__pyExcHost(this.isoformat), this); }
}

export class time {

    #pymade = __PY_STAMP_datetime.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)
    constructor(hour = 0, minute = 0, second = 0, microsecond = 0) {
        this.hour = hour;
        this.minute = minute;
        this.second = second;
        this.microsecond = microsecond;
    }

    isoformat() {
        let s = `${String(this.hour).padStart(2, "0")}:${String(this.minute).padStart(2, "0")}:${String(this.second).padStart(2, "0")}`;
        if (this.microsecond) s += `.${String(this.microsecond).padStart(6, "0")}`;
        return s;
    }

    __repr__() {
        const parts = [this.hour, this.minute];
        if (this.second || this.microsecond) parts.push(this.second);
        if (this.microsecond) parts.push(this.microsecond);
        return `datetime.time(${parts.join(", ")})`;
    }

    toString() { return __pyFnCall(__pyExcHost(this.isoformat), this); }
}

export class datetime {

    #pymade = __PY_STAMP_datetime.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)
    constructor(year, month, day, ...rest) {
        // Keyword args arrive as the MARKED trailing carrier (never by
        // shape), after however many positionals were given — including
        // all seven (`datetime(y, m, d, H, M, S, us, tzinfo=tz)`), which the
        // old shape-scan of the hour..microsecond slots mis-read as tzinfo.
        const kw = rest.length > 0 && __pyIsKw(rest[rest.length - 1]) ? __pyFnCall(__pyExcHost(rest.pop), rest) : null;
        let [hour = 0, minute = 0, second = 0, microsecond = 0, tzinfo] = rest;
        year = __dtInt(year); month = __dtInt(month); day = __dtInt(day);
        hour = __dtInt(hour); minute = __dtInt(minute); second = __dtInt(second); microsecond = __dtInt(microsecond);
        _dtCheckDate(year, month, day);
        _dtCheckTime(hour, minute, second, microsecond);
        if (tzinfo !== undefined && tzinfo !== null && !(tzinfo instanceof timezone)
            && !(typeof tzinfo === "object" && typeof tzinfo.utcoffset === "function")) {
            throw new TypeError_(`tzinfo argument must be None or of a tzinfo subclass, not type '${__pyTypeName(tzinfo)}'`);
        }
        this.year = year;
        this.month = month;
        this.day = day;
        this.hour = hour;
        this.minute = minute;
        this.second = second;
        this.microsecond = microsecond;
        this.tzinfo = kw && kw.tzinfo !== undefined ? kw.tzinfo : tzinfo;
        if (kw) {
            if (kw.hour !== undefined) this.hour = kw.hour;
            if (kw.minute !== undefined) this.minute = kw.minute;
            if (kw.second !== undefined) this.second = kw.second;
            if (kw.microsecond !== undefined) this.microsecond = kw.microsecond;
        }
    }

    static now(tz) {
        const d = new Date();
        if (tz === undefined || tz === null) {
            return new datetime(d.getFullYear(), d.getMonth() + 1, d.getDate(), d.getHours(), d.getMinutes(), d.getSeconds(), d.getMilliseconds() * 1000);
        }
        // Aware: current instant expressed in tz (offset minutes from UTC).
        const offMs = __pyFnCall(__pyExcHost(tz.utcoffset), tz, null)._ms;
        const t = new Date(d.getTime() + offMs);
        const out = new datetime(t.getUTCFullYear(), t.getUTCMonth() + 1, t.getUTCDate(), t.getUTCHours(), t.getUTCMinutes(), t.getUTCSeconds(), t.getUTCMilliseconds() * 1000);
        out.tzinfo = tz;
        return out;
    }

    // CPython utcnow(): NAIVE datetime carrying the current UTC time.
    static utcnow() {
        const d = new Date();
        return new datetime(d.getUTCFullYear(), d.getUTCMonth() + 1, d.getUTCDate(), d.getUTCHours(), d.getUTCMinutes(), d.getUTCSeconds(), d.getUTCMilliseconds() * 1000);
    }

    static today() { return datetime.now(); }

    // A.4-U D-S13: one non-ASCII cp admitted at the separator (requirements 3.4e); never `new Date(s)` (lenient,
    // local-time, NaN fields).
    static fromisoformat(s) {
        return _datetimeFromIso(s);
    }

    static fromtimestamp(ts) {
        const d = new Date(ts * 1000);
        return new datetime(d.getFullYear(), d.getMonth() + 1, d.getDate(), d.getHours(), d.getMinutes(), d.getSeconds(), d.getMilliseconds() * 1000);
    }

    // #253b / A.4-U (D-L5, D-S15; requirements 3.4e): CPython's _strptime for the nine modelled directives
    // (%d %f %H %j %m %M %S %y %Y, and %%): the TimeRE lists verbatim on the pinned decimal/space classes, format
    // literals under sre IGNORECASE, `match` (not full match) + "unconverted data remains", rule 7's conversions.
    static strptime(dateString, format) {
        return _strptime(dateString, format);
    }

    isoformat(sep = "T") {
        let s = `${String(this.year).padStart(4, "0")}-${String(this.month).padStart(2, "0")}-${String(this.day).padStart(2, "0")}`;
        s += `${sep}${String(this.hour).padStart(2, "0")}:${String(this.minute).padStart(2, "0")}:${String(this.second).padStart(2, "0")}`;
        if (this.microsecond) s += `.${String(this.microsecond).padStart(6, "0")}`;
        if (this.tzinfo) s += _offsetStr(__pyFnCall(__pyExcHost(this.tzinfo.utcoffset), this.tzinfo, this));
        return s;
    }

    // datetime.replace(year, month, day, hour, minute, second, microsecond,
    // tzinfo) — positional-or-keyword (#490 B1), bound like date.replace.
    // `tzinfo=None` (null) makes the result naive; an UNBOUND tzinfo
    // (undefined) keeps this one's. `fold` is not implemented: it is left out
    // of the signature, so `fold=` is a LOUD TypeError, never dropped.
    replace() {
        const [year, month, day, hour, minute, second, microsecond, tzinfo] =
            __pyBindSig("replace", _DATETIME_REPLACE_SIG, arguments);
        const out = new datetime(
            _keep(year, this.year), _keep(month, this.month), _keep(day, this.day),
            _keep(hour, this.hour), _keep(minute, this.minute), _keep(second, this.second),
            _keep(microsecond, this.microsecond),
        );
        out.tzinfo = tzinfo === undefined ? this.tzinfo : tzinfo;
        return out;
    }

    // astimezone(tz=None): convert to tz (None → the LOCAL timezone). A
    // naive datetime is assumed to be local time (CPython semantics).
    astimezone(tz) {
        if (__pyIsKw(tz)) {
            tz = tz.tz; // kwargs form: astimezone(tz=None)
        }
        // Epoch instant of this datetime.
        let epoch;
        if (this.tzinfo) {
            epoch = Date.UTC(this.year, this.month - 1, this.day, this.hour, this.minute, this.second, this.microsecond / 1000)
                - __pyFnCall(__pyExcHost(this.tzinfo.utcoffset), this.tzinfo, this)._ms;
        } else {
            epoch = new Date(this.year, this.month - 1, this.day, this.hour, this.minute, this.second, this.microsecond / 1000).getTime();
        }
        if (tz === undefined || tz === null) {
            const d = new Date(epoch);
            const out = new datetime(d.getFullYear(), d.getMonth() + 1, d.getDate(), d.getHours(), d.getMinutes(), d.getSeconds(), d.getMilliseconds() * 1000);
            out.tzinfo = new timezone(new timedelta(0, 0, 0, 0, -d.getTimezoneOffset()));
            return out;
        }
        const offMs = __pyFnCall(__pyExcHost(tz.utcoffset), tz, null)._ms;
        const t = new Date(epoch + offMs);
        const out = new datetime(t.getUTCFullYear(), t.getUTCMonth() + 1, t.getUTCDate(), t.getUTCHours(), t.getUTCMinutes(), t.getUTCSeconds(), t.getUTCMilliseconds() * 1000);
        out.tzinfo = tz;
        return out;
    }

    ctime() {
        return _ctime(this.year, this.month, this.day, this.hour, this.minute, this.second);
    }

    // tuple(d.timetuple()) → (year, mon, mday, hour, min, sec, wday, yday, isdst)
    timetuple() {
        return _timetuple(this.year, this.month, this.day, this.hour, this.minute, this.second, -1);
    }

    utctimetuple() {
        // Naive: identical fields with isdst=0; aware: convert to UTC first.
        if (this.tzinfo) {
            const epoch = Date.UTC(this.year, this.month - 1, this.day, this.hour, this.minute, this.second)
                - __pyFnCall(__pyExcHost(this.tzinfo.utcoffset), this.tzinfo, this)._ms;
            const t = new Date(epoch);
            return _timetuple(t.getUTCFullYear(), t.getUTCMonth() + 1, t.getUTCDate(), t.getUTCHours(), t.getUTCMinutes(), t.getUTCSeconds(), 0);
        }
        return _timetuple(this.year, this.month, this.day, this.hour, this.minute, this.second, 0);
    }

    __repr__() {
        const parts = [this.year, this.month, this.day, this.hour, this.minute];
        if (this.second || this.microsecond) parts.push(this.second);
        if (this.microsecond) parts.push(this.microsecond);
        let s = `datetime.datetime(${parts.join(", ")}`;
        if (this.tzinfo) s += `, tzinfo=${__pyFnCall(__pyExcHost(this.tzinfo.__repr__), this.tzinfo)}`;
        return s + ")";
    }

    __lt__(other) {
        if (!(other instanceof datetime)) {
            const e = new Error("'<' not supported between instances of 'datetime.datetime' and '" + __pyTypeName(other) + "'"); // #470: same class as #467 — computed name, never a literal "other"
            e.name = "TypeError"; throw e;
        }
        return __pyFnCall(__pyExcHost(this._cmpKey), this) < __pyFnCall(__pyExcHost(other._cmpKey), other);
    }

    _cmpKey() {
        // µs-exact (Date.UTC would truncate a fractional-ms argument).
        const offUs = this.tzinfo ? __pyFnCall(__pyExcHost(this.tzinfo.utcoffset), this.tzinfo, this)._ms * 1000 : 0;
        return Date.UTC(this.year, this.month - 1, this.day, this.hour, this.minute, this.second) * 1000
            + this.microsecond - offUs;
    }

    timestamp() {
        const d = new Date(this.year, this.month - 1, this.day, this.hour, this.minute, this.second, this.microsecond / 1000);
        // Option B: CPython datetime.timestamp() is a float — a whole-second
        // timestamp (microsecond == 0) must keep the float tag.
        return __pyF(d.getTime() / 1000);
    }

    date() { return new date(this.year, this.month, this.day); }
    time() { return new time(this.hour, this.minute, this.second, this.microsecond); }

    weekday() {
        const d = new Date(this.year, this.month - 1, this.day);
        return (d.getDay() + 6) % 7;
    }

    strftime(fmt) {
        return _strftime(fmt, this, this.year, this.month, this.day, this.hour, this.minute, this.second);
    }

    // CPython's datetime inherits date.__format__ (this class does not extend `date`, so it names the same port)
    __format__(fmt) {
        return _dateFormat(this, fmt, arguments.length);
    }

    __eq__(other) {
        return other instanceof datetime && __pyFnCall(__pyExcHost(this._cmpKey), this) === __pyFnCall(__pyExcHost(other._cmpKey), other);
    }

    // µs-exact arithmetic: the old Date-millisecond round trip truncated
    // microseconds, so d + delta - delta drifted (CPython is exact).
    _epochUs() {
        return Date.UTC(this.year, this.month - 1, this.day, this.hour, this.minute, this.second) * 1000 + this.microsecond;
    }

    static _fromEpochUs(us, tzinfo) {
        const usInSec = ((us % 1e6) + 1e6) % 1e6;
        const d = new Date((us - usInSec) / 1000);
        const out = new datetime(d.getUTCFullYear(), d.getUTCMonth() + 1, d.getUTCDate(), d.getUTCHours(), d.getUTCMinutes(), d.getUTCSeconds(), usInSec);
        out.tzinfo = tzinfo;
        return out;
    }

    __sub__(other) {
        if (other instanceof datetime) {
            return new timedelta(0, 0, __pyFnCall(__pyExcHost(this._cmpKey), this) - __pyFnCall(__pyExcHost(other._cmpKey), other));
        }
        if (other instanceof timedelta) {
            return datetime._fromEpochUs(__pyFnCall(__pyExcHost(this._epochUs), this) - Number(other._us), this.tzinfo);
        }
    }

    __add__(other) {
        if (other instanceof timedelta) {
            return datetime._fromEpochUs(__pyFnCall(__pyExcHost(this._epochUs), this) + Number(other._us), this.tzinfo);
        }
    }

    toString() { return __pyFnCall(__pyExcHost(this.isoformat), this, " "); }
}
// date_format: an empty spec is str(self), for every instance (runtime.js __pyFormatField)
date.prototype.__format__[Symbol.for("pyths.formatEmptyStr")] = true;
datetime.prototype.__format__[Symbol.for("pyths.formatEmptyStr")] = true;

// date.__format__ (Modules/_datetimemodule.c:date_format, inherited by datetime; twin Lib/_pydatetime.py): the
// argument must be a str (`PyArg_ParseTuple(args, "U:__format__")`); an empty one is str(self); any other is
// self.strftime(fmt), looked up on the instance.
function _dateFormat(self, fmt, nargs) {
    // date_format: PyArg_ParseTuple(args, "U:__format__")
    if (nargs !== 1) throw new TypeError_(`__format__() takes exactly 1 argument (${nargs} given)`);
    const f = __pyStrData(fmt);
    if (f === undefined) throw new TypeError_(`__format__() argument 1 must be str, not ${__pyTypeName(fmt)}`);
    if (f.length === 0) return pyStr(self);
    return __pyFnCall(__pyExcHost(self.strftime), self, f);
}

// CPython ctime(): 'Sat Jan  1 00:00:00 2016' — day space-padded to 2.
function _ctime(year, month, day, hour, minute, second) {
    const dayNames = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
    const monthNames = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
    const d = new Date(year, month - 1, day);
    const wd = (d.getDay() + 6) % 7;
    const t = `${String(hour).padStart(2, "0")}:${String(minute).padStart(2, "0")}:${String(second).padStart(2, "0")}`;
    return `${dayNames[wd]} ${monthNames[month - 1]} ${String(day).padStart(2, " ")} ${t} ${year}`;
}

// tuple(struct_time): (year, mon, mday, hour, min, sec, wday, yday, isdst).
function _timetuple(year, month, day, hour, minute, second, isdst) {
    const d = new Date(year, month - 1, day);
    const wday = (d.getDay() + 6) % 7;
    const yday = Math.floor((d - new Date(year, 0, 0)) / 86400000);
    const items = [year, month, day, hour, minute, second, wday, yday, isdst];
    Object.defineProperty(__PY_STAMP_datetime.own(items), "__pytuple__", { value: true, enumerable: false });
    return items;
}

// format_utcoffset (sep ":"): the sign, then HH:MM, then :SS when seconds or microseconds are non-zero, then
// .ffffff when microseconds are; every field taken exactly from the offset's whole microseconds (no rounding).
function _offsetStr(off) {
    let us = off._us;
    const sign = us < 0n ? "-" : "+";
    if (us < 0n) us = -us;
    const p2 = (n) => String(n).padStart(2, "0");
    const h = us / 3600000000n, m = (us / 60000000n) % 60n, s = (us / 1000000n) % 60n, f = us % 1000000n;
    let out = `${sign}${p2(h)}:${p2(m)}`;
    if (s !== 0n || f !== 0n) out += `:${p2(s)}`;
    if (f !== 0n) out += `.${String(f).padStart(6, "0")}`;
    return out;
}

// port: Modules/_datetimemodule.c:ymd_to_ord (days_before_year + days_before_month + day): the proleptic Gregorian
// ordinal, 0001-01-01 = 1, exact for every year (a JS `Date` maps a year 0..99 to 1900..1999).
const _SF_DBM = [0, 0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334];
function _sfOrd(y, m, d) {
    const leap = y % 4 === 0 && (y % 100 !== 0 || y % 400 === 0);
    const yy = y - 1;
    return yy * 365 + Math.floor(yy / 4) - Math.floor(yy / 100) + Math.floor(yy / 400)
        + _SF_DBM[m] + (m > 2 && leap ? 1 : 0) + d;
}
const _sfMod7 = (n) => ((n % 7) + 7) % 7;
// port: Modules/_datetimemodule.c:iso_week1_monday / date_isocalendar -> [ISO year, ISO week]
function _sfIsoWeek1Monday(y) {
    const first = _sfOrd(y, 1, 1);
    const fwd = _sfMod7(first + 6);
    return fwd > 3 ? first - fwd + 7 : first - fwd;
}
function _sfIsoCal(y, m, d) {
    const today = _sfOrd(y, m, d);
    let year = y;
    let week = Math.floor((today - _sfIsoWeek1Monday(year)) / 7);
    if (week < 0) {
        year -= 1;
        week = Math.floor((today - _sfIsoWeek1Monday(year)) / 7);
    } else if (week >= 52 && today >= _sfIsoWeek1Monday(year + 1)) {
        year += 1;
        week = 0;
    }
    return [year, week + 1];
}
// port: Modules/_datetimemodule.c:format_utcoffset(sep): "" for no offset, else sign, HH, sep, MM, then sep SS when
// seconds or microseconds are non-zero, then .ffffff when microseconds are.
function _sfOffset(off, sep) {
    if (off == null) return "";
    let us = off._us;
    const sign = us < 0n ? "-" : "+";
    if (us < 0n) us = -us;
    const p2 = (n) => String(n).padStart(2, "0");
    const h = us / 3600000000n, m = (us / 60000000n) % 60n, sec = (us / 1000000n) % 60n, f = us % 1000000n;
    let out = sign + p2(h) + sep + p2(m);
    if (sec !== 0n || f !== 0n) out += sep + p2(sec);
    if (f !== 0n) out += "." + String(f).padStart(6, "0");
    return out;
}
const _SF_DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const _SF_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
    "November", "December"];
const _SF_DAYS3 = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const _SF_MONTHS3 = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** port: Modules/_datetimemodule.c:wrap_strftime (Lib/_pydatetime.py:_wrap_strftime) -- `%f`, `%z`, `%:z`, `%Z` and
 *  the 4-digit `%Y` / `%G` below year 1000 come from the object -- followed by the C library's strftime in the C
 *  locale (glibc time/strftime_l.c) for every directive the `datetime` documentation lists, over the timetuple
 *  (`tm_wday`, `tm_yday` from ymd_to_ord). A conversion the C library does not know is copied with its `%`; a
 *  directive outside the documented table keeps that copy. `obj` is the datetime (null for a date: no
 *  microsecond, no utcoffset, no tzname). */
function _strftime(fmt, obj, year, month, day, hour, minute, second) {
    // (wrap_strftime's "U" argument: PyUnicode_Check, so a str subclass instance is its str value)
    if (typeof fmt !== "string") {
        const u = __pyUnbox(fmt);
        if (typeof u !== "string") throw new TypeError_(`strftime() argument 1 must be str, not ${__pyTypeName(fmt)}`);
        fmt = u;
    }
    const p2 = (n) => String(n).padStart(2, "0");
    const ord = _sfOrd(year, month, day);
    const wday = _sfMod7(ord + 6);              // Monday 0 (tm_wday is Sunday 0: (wday + 1) % 7)
    const wsun = (wday + 1) % 7;
    const yday = ord - _sfOrd(year, 1, 1);      // 0-based tm_yday
    const tzinfo = obj === null ? null : obj.tzinfo ?? null;
    let out = "";
    const n = fmt.length;
    // (the text between directives is copied a run at a time: wrap_strftime's scan for the next '%')
    for (let i = 0; i < n;) {
        const j = fmt.indexOf("%", i);
        if (j < 0 || j + 1 >= n) { out += i === 0 ? fmt : fmt.slice(i); break; }
        if (j > i) out += fmt.slice(i, j);
        const c = fmt[j + 1];
        i = j + 2;
        switch (c) {
            // wrap_strftime's own substitutions
            case "f": out += String(obj === null ? 0 : obj.microsecond ?? 0).padStart(6, "0"); break;
            case "z": out += tzinfo === null ? "" : _sfOffset(__pyFnCall(__pyExcHost(tzinfo.utcoffset), tzinfo, obj), ""); break;
            case ":":
                if (i < n && fmt[i] === "z") {
                    i++;
                    out += tzinfo === null ? "" : _sfOffset(__pyFnCall(__pyExcHost(tzinfo.utcoffset), tzinfo, obj), ":");
                } else out += "%:";
                break;
            case "Z": {
                const tn = tzinfo === null ? null : __pyFnCall(__pyExcHost(tzinfo.tzname), tzinfo, obj);
                out += tn == null ? "" : tn;
                break;
            }
            case "Y": out += year < 1000 ? String(year).padStart(4, "0") : String(year); break;
            case "G": { const g = _sfIsoCal(year, month, day)[0]; out += year < 1000 ? String(g).padStart(4, "0") : String(g); break; }
            // the C library, C locale
            case "a": out += _SF_DAYS3[wday]; break;
            case "A": out += _SF_DAYS[wday]; break;
            case "b": out += _SF_MONTHS3[month - 1]; break;
            case "B": out += _SF_MONTHS[month - 1]; break;
            case "c": out += _SF_DAYS3[wday] + " " + _SF_MONTHS3[month - 1] + " "
                + String(day).padStart(2, " ") + " " + p2(hour) + ":" + p2(minute) + ":" + p2(second) + " " + String(year); break;
            case "d": out += p2(day); break;
            case "H": out += p2(hour); break;
            case "I": out += p2(hour % 12 || 12); break;
            case "j": out += String(yday + 1).padStart(3, "0"); break;
            case "m": out += p2(month); break;
            case "M": out += p2(minute); break;
            case "p": out += hour < 12 ? "AM" : "PM"; break;
            case "S": out += p2(second); break;
            case "U": out += p2(Math.floor((yday - wsun + 7) / 7)); break;
            case "W": out += p2(Math.floor((yday - _sfMod7(wsun - 1) + 7) / 7)); break;
            case "u": out += String(wday + 1); break;
            case "V": out += p2(_sfIsoCal(year, month, day)[1]); break;
            case "w": out += String(wsun); break;
            case "x": out += p2(month) + "/" + p2(day) + "/" + p2(year % 100); break;
            case "X": out += p2(hour) + ":" + p2(minute) + ":" + p2(second); break;
            case "y": out += p2(year % 100); break;
            case "%": out += "%"; break;
            default: out += "%" + c;
        }
    }
    return out;
}

// #490/#513 (R1.8): stamp every export — and its exported classes' methods —
// with its binding gate: a CPython signature (keywords bind through the ONE
// binder), a keyword-consumer flag, or nothing (keywords are LOUD, #513).
// The module's OWN namespace is walked, so a new export is stamped too.
import * as __pyStdlibSelf from "./datetime.js";
import { __pyStdlibStamp } from "../runtime.js";
__pyStdlibStamp("datetime", __pyStdlibSelf, {
    "timedelta": _TD_SIG,
    "date.replace": _DATE_REPLACE_SIG,
    "datetime.replace": _DATETIME_REPLACE_SIG
}, ["datetime(hour, minute, second, microsecond, tzinfo)", "datetime.astimezone(tz)"]);

//# sourceMappingURL=datetime.js.map
