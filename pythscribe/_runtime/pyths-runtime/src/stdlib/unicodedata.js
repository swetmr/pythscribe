// PythScribe standard library: unicodedata module (subset).
//
// A.4-U (spec 25-09-26-lib-full-unicode-strings, requirements 3.7, plan MU1 1.6): `normalize` / `is_normalized` run
// the canonical / compatibility decomposition, the canonical ordering and the canonical composition on the PINNED
// tables (ucd_norm.js, CPython 3.14.7 / Unicode 16.0.0), never the host's String.prototype.normalize (whose Unicode
// version is the engine's, D-S8). `unidata_version` is read from the pin, never hand-written (D-S7). The rest of the
// table-driven API surface (name/lookup/category/...) stays unimplemented with a loud error (see the coverage policy in docs/known-limitations.md).

import { __ucdNormalize, UCD_NORM_PIN } from "../ucd_norm.js";
import { ValueError, TypeError as TypeError_, __pyTypeName } from "../runtime.js";

const __UCD_FORMS = ["NFC", "NFD", "NFKC", "NFKD"];

function __ucdNormArgs(fn, form, s) {
    if (typeof form !== "string") throw new TypeError_(`${fn}() argument 1 must be str, not ${__pyTypeName(form)}`);
    if (typeof s !== "string") throw new TypeError_(`${fn}() argument 2 must be str, not ${__pyTypeName(s)}`);
    if (!__UCD_FORMS.includes(form)) throw new ValueError("invalid normalization form");
}

export function normalize(form, s) {
    __ucdNormArgs("normalize", form, s);
    return __ucdNormalize(form, s);
}

/** U-5: is_normalized(form, s) is normalize(form, s) == s (CPython's quick-check is a speed optimisation only). */
export function is_normalized(form, s) {
    __ucdNormArgs("is_normalized", form, s);
    return __ucdNormalize(form, s) === s;
}

// the table-driven API (name / lookup / category / ...) is NOT implemented, so it is not exported: a name off
// the inclusion table has no stand-in (its static read is a compile refusal, a dynamic read the run-time refusal
// `LINC:A:unicodedata.<name>`).
export const unidata_version = UCD_NORM_PIN.unicode;

// #490/#513 (R1.8): stamp every export — and its exported classes' methods —
// with its binding gate: a CPython signature (keywords bind through the ONE
// binder), a keyword-consumer flag, or nothing (keywords are LOUD, #513).
// The module's OWN namespace is walked, so a new export is stamped too.
import * as __pyStdlibSelf from "./unicodedata.js";
import { __pyStdlibStamp } from "../runtime.js";
__pyStdlibStamp("unicodedata", __pyStdlibSelf, {}, []);

//# sourceMappingURL=unicodedata.js.map
