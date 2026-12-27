// PythScribe runtime: THE synchronous loader of embedded WebAssembly modules (#534 C6, requirements §4.10
// mechanism 2; generalised in place for the regex spec, §2 R-DEP-4). Hand-written, not generated.
//
// Contract (binding for every consumer: the correctly rounded routines `crm/<f>.js`, the regex engine):
//   * synchronous and LAZY: nothing is compiled or instantiated until a consumer's first call; no top-level
//     await (an importer of this file never waits, and Node's `require(esm)` accepts it);
//   * the module must import NOTHING and export EXACTLY `exportSet`, else it is refused, never instantiated;
//   * on ANY failure (no `WebAssembly`, a CSP / embedder refusal to compile, a wrong import or export set) the
//     result is the cached FAILURE VALUE: a frozen null-prototype object whose every `exportSet` name maps to
//     ONE thrower raising `PythscribeRefused("<reason>: <name>: <host message>")`. It has the same shape as a
//     success, so a consumer that indexes the result gets the thrower either way; building it touches no
//     memory, global or instance (there is none), so a consumer whose first touch is a CALL refuses before
//     any memory or global access;
//   * never a host fallback: no path returns or wraps a `Math.*` function (lint `crm-js-host-math`);
//   * `__wasmReload(name)` re-instantiates from the CACHED `WebAssembly.Module`, never a recompile.
import { PythscribeRefused } from "../refused.js";

const __loaded = new Map(); // name -> { module: WebAssembly.Module | null, exports, reason, exportSet }
const __compiles = new Map(); // name -> WebAssembly.Module constructions (a test hook)

function __bytes(b64) {
    const bin = atob(b64);
    const u = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i);
    return u;
}

function __failure(name, reason, message, exportSet) {
    const text = reason + ": " + name + ": " + message;
    const thrower = function () { throw new PythscribeRefused(text); };
    const o = Object.create(null);
    for (const k of exportSet) o[k] = thrower;
    return Object.freeze(o);
}

// The host's own words for a failure (a thrown non-Error is named, never stringified).
function __hostMessage(e) {
    return e !== null && typeof e === "object" && typeof e.message === "string" ? e.message : "a non-Error value was thrown";
}

function __instantiate(m) {
    return new WebAssembly.Instance(m, {}).exports;
}

/** Load (once) the embedded module `name` from base64 `b64`; its exports, or the exports-shaped failure value. */
export function __wasmLoadSync(name, b64, exportSet, reason) {
    const c = __loaded.get(name);
    if (c !== undefined) return c.exports;
    let rec;
    try {
        if (typeof WebAssembly !== "object" || WebAssembly === null) {
            throw new Error("WebAssembly is not available on this host");
        }
        const m = new WebAssembly.Module(__bytes(b64));
        __compiles.set(name, (__compiles.get(name) || 0) + 1);
        const imports = WebAssembly.Module.imports(m);
        if (imports.length !== 0) {
            throw new Error("the module imports " + imports.map((i) => i.module + "." + i.name).join(", ")
                + "; an embedded module must import nothing");
        }
        const have = WebAssembly.Module.exports(m).map((e) => e.name).sort();
        const want = [...exportSet].sort();
        if (have.length !== want.length || have.some((n, i) => n !== want[i])) {
            throw new Error("the module exports [" + have.join(", ") + "], expected exactly [" + want.join(", ") + "]");
        }
        rec = { module: m, exports: __instantiate(m), reason, exportSet };
    } catch (e) {
        const msg = __hostMessage(e);
        rec = { module: null, exports: __failure(name, reason, msg, exportSet), reason, exportSet };
    }
    __loaded.set(name, rec);
    return rec.exports;
}

/** Re-instantiate `name` from its cached compiled module (a fresh instance, e.g. after a trap). */
export function __wasmReload(name) {
    const c = __loaded.get(name);
    if (c === undefined) {
        throw new PythscribeRefused("wasm-unloaded: " + name + ": __wasmReload before the first load");
    }
    if (c.module === null) return c.exports;
    try {
        c.exports = __instantiate(c.module);
    } catch (e) {
        const msg = __hostMessage(e);
        c.module = null;
        c.exports = __failure(name, c.reason, msg, c.exportSet);
    }
    return c.exports;
}

/** Test hook: the number of `WebAssembly.Module` compilations per loaded name (a copy, name -> count). */
export function __wasmLoadCounts() {
    return new Map(__compiles);
}

/** The correctly rounded routine `name`'s raw entry `__crm_<name>`: ONE function on success and on failure. */
export function __crmLoad(name, b64) {
    return __wasmLoadSync(name, b64, ["__crm_" + name], "crm-unavailable")["__crm_" + name];
}

//# sourceMappingURL=_load.js.map
