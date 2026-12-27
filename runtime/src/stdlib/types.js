// PythScribe standard library: types module (609b subset).
//
// `types.coroutine` (generator-based coroutines interoperating with `await`)
// and `types.CoroutineType` (the type of a coroutine object). Every other
// name of CPython's `types` stays a LOUD compile-time refusal (#536: a name a
// shipped module does not export is refused naming the module).
import { __pyExcHost, __pyFnApply, __pyFnCall } from "../runtime.js"; // THE Python-call authority

import { __pyCoroutineType, __pyStamp, TypeError as TypeError_ } from "../runtime.js";

const __isGen = (g) => g !== null && g !== undefined && typeof g.next === "function"
    && typeof g.throw === "function" && typeof g.return === "function"
    && typeof g[Symbol.iterator] === "function";
const __GeneratorFunction = Object.getPrototypeOf(function* () {});

/**
 * CPython `types.coroutine(func)` (Lib/types.py): a generator function gets
 * CO_ITERABLE_COROUTINE — every generator it makes is awaitable — and is
 * returned unchanged; a coroutine function is returned unchanged; another
 * callable is wrapped so that a generator it returns is awaitable (a
 * coroutine / anything else is returned as is).
 */
export function coroutine(func) {
    if (typeof func !== "function") throw new TypeError_("types.coroutine() expects a callable");
    if (func.__pycorofn__ !== undefined) return func; // a 609b coroutine function
    if (func.constructor !== undefined && func.constructor.name === "AsyncFunction") return func;
    if (Object.getPrototypeOf(func) === __GeneratorFunction && func.prototype) {
        func.prototype.__pyitercoro__ = true; // the CO_ITERABLE_COROUTINE flag
        return func;
    }
    const wrapped = function () {
        const r = __pyFnApply(__pyExcHost(func), this, arguments);
        if (__isGen(r) && r.__pyitercoro__ !== true) r.__pyitercoro__ = true;
        return r;
    };
    // lincint M8 (Lib/types.py::coroutine -> functools.wraps): the wrapper takes the wrapped callable's
    // PYTHON attributes; a runtime slot (`__py*`: the type-object marker of a class, a brand) describes `func`
    // itself and is never copied (the wrapper of `int` is a function, not a type)
    for (const k of Object.keys(func)) if (!__pyFnCall(__pyExcHost(k.startsWith), k, "__py")) wrapped[k] = func[k];
    Object.defineProperty(wrapped, "name", { value: func.name, configurable: true });
    wrapped.__wrapped__ = func;
    // the wrapper forwards, so it binds keywords exactly as `func` does (BG-2)
    return __pyStamp(wrapped, func);
}

/** `types.CoroutineType`: the type of a coroutine object (`type(c) is types.CoroutineType`). */
export const CoroutineType = __pyCoroutineType;

// #490/#513 (R1.8): stamp every export with its binding gate.
import * as __pyStdlibSelf from "./types.js";
import { __pyStdlibStamp } from "../runtime.js";
__pyStdlibStamp("types", __pyStdlibSelf, { coroutine: "(func)" }, []);

//# sourceMappingURL=types.js.map
