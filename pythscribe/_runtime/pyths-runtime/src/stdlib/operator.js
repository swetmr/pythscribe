// PythScribe standard library: operator module (#111).
// Thin first-class wrappers over the Python-semantics operator
// dispatchers, so `accumulate(xs, operator.mul)` / `sorted(pairs,
// key=operator.itemgetter(0))` work exactly like the corresponding
// infix forms.
import { __pyExcHost, __pyFnCall } from "../runtime.js"; // THE Python-call authority

import {
    pyAdd, pySub, pyMul, pyDiv, pyFloorDiv, pyMod, pyPow,
    pyEq, pyNe, pyLt, pyLe, pyGt, pyGe, pyNeg, pyPos, pyAbs, pyTuple,
} from "../operators.js";
import { __pyExcIs, pyGetItem, pyContains, __pyStamp, __pyIsKw, pyLen, __pyTypeMeth, __pyNotImplemented, __pyTypeName, TypeError as TypeError_, ValueError } from "../runtime.js";
import { __pyAsIndexInt } from "../operators.js";
import { __lincRegisterResult } from "../linc_table.js";
import { pyBool } from "../types.js";

export function add(a, b) { return pyAdd(a, b); }
export function sub(a, b) { return pySub(a, b); }
export function mul(a, b) { return pyMul(a, b); }
export function truediv(a, b) { return pyDiv(a, b); }
export function floordiv(a, b) { return pyFloorDiv(a, b); }
export function mod(a, b) { return pyMod(a, b); }
export function pow(a, b) { return pyPow(a, b); }

export function neg(a) { return pyNeg(a); }
// `+a` (PyNumber_Positive): THE unary-plus authority (`+True` is the int 1, a str raises).
export function pos(a) { return pyPos(a); }
export function abs(a) { return pyAbs(a); }

export function eq(a, b) { return pyEq(a, b); }
export function ne(a, b) { return pyNe(a, b); }
export function lt(a, b) { return pyLt(a, b); }
export function le(a, b) { return pyLe(a, b); }
export function gt(a, b) { return pyGt(a, b); }
export function ge(a, b) { return pyGe(a, b); }

export function not_(a) { return !pyBool(a); }
export function truth(a) { return pyBool(a); }

export function getitem(obj, key) { return pyGetItem(obj, key); }
export function contains(container, item) { return pyContains(container, item); }
// Modules/_operator.c::_operator_concat_impl: the first operand must be a SEQUENCE (PySequence_Check: a str / list /
// tuple / bytes-like, or an object with `__getitem__` that is not a dict); then `a + b`
export function concat(a, b) {
    const seq = typeof a === "string" || Array.isArray(a) || a instanceof Uint8Array
        || (a !== null && typeof a === "object" && !(a instanceof Map) && Object.getPrototypeOf(a) !== Object.prototype
            && a.__pyfloat__ !== true && __pyTypeMeth(a, "__getitem__") !== undefined);
    if (!seq) throw new TypeError_(`'${__pyTypeName(a)}' object can't be concatenated`);
    return pyAdd(a, b);
}

// 609a: operator.length_hint(obj, default=0, /) — CPython PyObject_LengthHint:
// len(obj) when obj is sized (a TypeError there falls through), else
// type(obj).__length_hint__() (NotImplemented / a TypeError → default; a
// non-int → TypeError; negative → ValueError), else `default`.
export function length_hint(obj, dflt = 0) {
    // 609a r1 S2: CPython's positional-only arity texts (length_hint(obj, default=0, /))
    const n = arguments.length;
    if (n > 0 && __pyIsKw(arguments[n - 1])) throw new TypeError_("_operator.length_hint() takes no keyword arguments");
    if (n === 0) throw new TypeError_("length_hint expected at least 1 argument, got 0");
    if (n > 2) throw new TypeError_(`length_hint expected at most 2 arguments, got ${n}`);
    const d = __pyAsIndexInt(dflt);
    try {
        return pyLen(obj);
    } catch (e) {
        if (!__pyExcIs(e, TypeError_)) throw e;
    }
    const hint = __pyTypeMeth(obj, "__length_hint__");
    if (hint === undefined) return d;
    let r;
    try {
        r = __pyFnCall(__pyExcHost(hint), obj);
    } catch (e) {
        if (__pyExcIs(e, TypeError_)) return d;
        throw e;
    }
    if (r === __pyNotImplemented) return d;
    if (!(typeof r === "bigint" || typeof r === "boolean" || (typeof r === "number" && Number.isInteger(r)))) {
        throw new TypeError_(`__length_hint__ must be an integer, not ${__pyTypeName(r)}`);
    }
    const h = typeof r === "boolean" ? (r ? 1 : 0) : r;
    if (h < 0) throw new ValueError("__length_hint__() should return >= 0");
    return h;
}

/** itemgetter(k) / itemgetter(k1, k2, ...) — multi-key form returns a
 *  tuple, like CPython. */
export function itemgetter(...keys) {
    if (keys.length === 1) {
        const k = keys[0];
        return __lincRegisterResult(__pyStamp((obj) => pyGetItem(obj, k), "operator.itemgetter", "(obj, /)"), "operator", "itemgetter");
    }
    return __lincRegisterResult(__pyStamp((obj) => pyTuple(...__pyFnCall(__pyExcHost(keys.map), keys, (k) => pyGetItem(obj, k))), "operator.itemgetter", "(obj, /)"), "operator", "itemgetter");
}

/** attrgetter("name") / attrgetter("a.b") / multi-name form. */
export function attrgetter(...names) {
    // each step is a Python attribute read through THE attribute authority (never a raw JS member read)
    const get = (obj, name) => (($r) => __pyFnCall(__pyExcHost($r.reduce), $r, (o, part) => pyGetattr(o, part), obj))(__pyFnCall(__pyExcHost(name.split), name, "."));
    if (names.length === 1) {
        const n = names[0];
        return __lincRegisterResult(__pyStamp((obj) => get(obj, n), "operator.attrgetter", "(obj, /)"), "operator", "attrgetter");
    }
    return __lincRegisterResult(__pyStamp((obj) => pyTuple(...__pyFnCall(__pyExcHost(names.map), names, (n) => get(obj, n))), "operator.attrgetter", "(obj, /)"), "operator", "attrgetter");
}

// #490/#513 (R1.8): stamp every export — and its exported classes' methods —
// with its binding gate: a CPython signature (keywords bind through the ONE
// binder), a keyword-consumer flag, or nothing (keywords are LOUD, #513).
// The module's OWN namespace is walked, so a new export is stamped too.
import * as __pyStdlibSelf from "./operator.js";
import { __pyStdlibStamp, pyGetattr } from "../runtime.js";
__pyStdlibStamp("operator", __pyStdlibSelf, {
    "add": "(a, b, /)",
    "sub": "(a, b, /)",
    "mul": "(a, b, /)",
    "truediv": "(a, b, /)",
    "floordiv": "(a, b, /)",
    "mod": "(a, b, /)",
    "pow": "(a, b, /)",
    "eq": "(a, b, /)",
    "ne": "(a, b, /)",
    "lt": "(a, b, /)",
    "le": "(a, b, /)",
    "gt": "(a, b, /)",
    "ge": "(a, b, /)",
    "getitem": "(a, b, /)",
    "contains": "(a, b, /)",
    "concat": "(a, b, /)",
    "length_hint": "(obj, default=0, /)",
    "neg": "(a, /)",
    "pos": "(a, /)",
    "abs": "(a, /)",
    "not_": "(a, /)",
    "truth": "(a, /)",
    "itemgetter": "(*items)",
    "attrgetter": "(*attrs)"
}, []);

//# sourceMappingURL=operator.js.map
