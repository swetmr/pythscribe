// #490 R2 — STRUCTURAL guard: every receiver-method forward goes through the
// ONE forwarding authority (__pyFwd) with the EXACT original argument list.
//
// The codegen lowers `x.replace(...)` / `x.zfill(...)` / `x.strip(...)` / … to
// runtime helpers (method_table.rs) even when `x` is a user class or stdlib
// object. A helper's non-str arm that calls `s.replace(oldv, newv)` directly
// silently DROPS extra positional arguments and skips keyword binding (the
// marked carrier arrives as a positional value). This file fails if:
//   R1  any runtime helper (both runtime copies) or codegen inline mirror
//       guards `typeof P.m === "function"` on its receiver parameter P and
//       then calls `P.m(` directly instead of `__pyFwd(P, "m", …)`;
//   R2  a method_table.rs ReceiverKind::Str runtime helper lacks a forward arm
//       for its own method name, or the arm runs AFTER a native `P.m(` call;
//   R3  a pyStr* forward passes anything but the exact argument list.
// Each rule ships a paired negative control (a mutated source must go RED),
// plus shipped-function SPOTs.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync, statSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import * as R from "./index.js";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..", "..");
const FWD_ARGS = "Array.prototype.slice.call(arguments, 1)";
const read = (p) => readFileSync(p, "utf8");

// Calls the RUNTIME constructs as a protocol (not a lowered user method call
// whose argument list came from the call site). Each entry carries its reason.
const ALLOW = new Map([
    ["pyStr:toString", "str() conversion protocol (no user arguments)"],
    ["pyDictKeys:keys", "list(d.keys()) protocol spread — follow-up #490-keys (user keys(self, x) arity)"],
    ["pyDictValues:values", "list(d.values()) protocol spread — follow-up #490-keys"],
    ["__insert:insert", "bisect.insort: CPython itself calls a.insert(lo, x)"],
    ["pyDict:keys", "dict(mapping) protocol: CPython calls keys() with no arguments"],
    ["load:read", "json.load(fp) protocol: CPython calls fp.read() with no arguments"],
    ["__pyMappingEntries:keys", "** / mapping protocol: CPython calls keys() with no arguments"],
    ["pyAdd:copy", "list-like `+` operator protocol (runtime-built zero-arg copy)"],
    ["__bytesRepeat:copy", "bytes `*` operator protocol (runtime-built zero-arg copy)"],
    ["pyDictGet:get", "OPEN follow-up #490-get: Map/MobX get(k) vs user get(self, k, d) needs a receiver-kind decision"],
]);

function functions(src) {
    const out = [];
    const re = /(?:export\s+)?function\s+(\w+)\s*\(([^)]*)\)\s*\{/g;
    let m;
    while ((m = re.exec(src)) !== null) {
        const end = src.indexOf("\n}", m.index);
        if (end < 0) continue;
        const first = m[2].split(",")[0].trim().replace(/^\.\.\./, "").replace(/\s*=.*$/, "");
        // Comments are not code: strip them so prose never counts as a call.
        const body = src.slice(m.index + m[0].length, end)
            .replace(/\/\*[\s\S]*?\*\//g, "").replace(/(^|[^:"'`\\])\/\/[^\n]*/g, "$1");
        out.push({ name: m[1], first, body });
    }
    return out;
}
const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

// The statement a guard controls: from the guard to the end of its `if`
// (a braced block, or the single statement up to `;`), or — for a ternary /
// `&&` guard — the rest of that expression statement.
function guardedSegment(body, from) {
    let i = from, depth = 0;
    for (; i < body.length; i++) {
        const c = body[i];
        if (c === "(") depth++;
        else if (c === ")") { if (depth === 0) break; depth--; }
        else if (c === ";" && depth === 0) return body.slice(from, i + 1);
    }
    let j = i + 1;
    while (j < body.length && /\s/.test(body[j])) j++;
    if (body[j] !== "{") return body.slice(from, body.indexOf(";", j) + 1);
    let d = 0, k = j;
    for (; k < body.length; k++) {
        if (body[k] === "{") d++;
        else if (body[k] === "}" && --d === 0) break;
    }
    return body.slice(from, k + 1);
}

// R1: a guarded direct call on the receiver parameter.
export function directForwards(src, label) {
    const bad = [];
    for (const f of functions(src)) {
        if (!f.first) continue;
        const guard = new RegExp(`typeof ${esc(f.first)}\\.([a-z]\\w*) === "function"`, "g");
        let g;
        while ((g = guard.exec(f.body)) !== null) {
            const meth = g[1];
            const call = new RegExp(`(?<!typeof )(?<![\\w.])${esc(f.first)}\\.${meth}\\(`);
            if (!call.test(guardedSegment(f.body, guard.lastIndex))) continue;
            // No heuristic skips: every exception is an explicit ALLOW entry.
            const key = `${f.name}:${meth}`;
            if (ALLOW.has(key)) continue;
            bad.push(`${label}:${key}`);
        }
    }
    return [...new Set(bad)];
}

// R2 + R3 over the method table.
function strHelpers(tableSrc) {
    const out = [];
    const re = /Entry::\w+\(\s*"(\w+)",\s*ReceiverKind::Str,([\s\S]*?)\),\s*\n/g;
    let m;
    while ((m = re.exec(tableSrc)) !== null) {
        const h = /"(pyStr\w+)"/.exec(m[2]);
        if (h) out.push([m[1], h[1]]);
    }
    return out;
}
const R2_EXEMPT = new Map([
    ["maketrans", "static str.maketrans — the receiver is the str type, not an instance"],
]);
// #490s r1: the forward arm now lives in ONE place — the builtin-method
// authority (__pyMethCall forwards a non-builtin receiver's own method with
// the EXACT arguments). So R2 is: every method-table Str helper is BUILT by
// that authority for its own method name (a hand-rolled helper could skip
// the forward arm or run a native call first; an authority twin cannot).
export function missingArms(runtimeSrc, tableSrc) {
    const bad = [];
    for (const [meth, helper] of strHelpers(tableSrc)) {
        if (R2_EXEMPT.has(meth)) continue;
        const built = new RegExp(`^export const ${esc(helper)} = __pyMethTwin\\("${esc(meth)}", `, "m");
        if (!built.test(runtimeSrc)) bad.push(`${helper}: not built by the method authority for .${meth}`);
    }
    // The authority's own forward arm must pass the exact argument list.
    if (!runtimeSrc.includes(`if (kind === "fwd") return __pyFwd(recv, name, Array.prototype.slice.call(args, 1));`)) {
        bad.push("__pyMethCall: no exact-args __pyFwd arm");
    }
    return bad;
}
export function truncatedForwards(runtimeSrc) {
    const bad = [];
    for (const f of functions(runtimeSrc)) {
        if (!/^pyStr/.test(f.name)) continue;
        const re = /__pyFwd\((\w+), "(\w+)", ([^;]*)\);/g;
        let m;
        while ((m = re.exec(f.body)) !== null) {
            if (m[1] === f.first && m[3] !== FWD_ARGS) bad.push(`${f.name}:${m[2]} args=${m[3]}`);
        }
    }
    return bad;
}

function jsFiles(dir) {
    const out = [];
    for (const e of readdirSync(dir)) {
        const p = path.join(dir, e);
        if (statSync(p).isDirectory()) out.push(...jsFiles(p));
        else if (/\.js$/.test(e) && !/\.test\./.test(e)) out.push(p);
    }
    return out;
}
const CANON = path.join(ROOT, "runtime", "src", "runtime.js");
const SHIM_DIR = path.join(ROOT, "crates", "pyths_runtime", "js");
const EMIT = path.join(ROOT, "crates", "pyths_codegen_js", "src", "emit.rs");
const TABLE = path.join(ROOT, "crates", "pyths_codegen_js", "src", "method_table.rs");

test("R1: no runtime helper (both copies) or inline mirror calls a receiver method directly", () => {
    const files = [...jsFiles(path.join(ROOT, "runtime", "src")), ...jsFiles(SHIM_DIR), EMIT];
    assert.ok(files.length > 20, "scan set suspiciously small");
    const bad = files.flatMap((p) => directForwards(read(p), path.relative(ROOT, p).replace(/\\/g, "/")));
    assert.deepEqual(bad, []);
});

test("second runtime copy is the single-source re-export shim (no divergent helpers)", () => {
    const shim = read(path.join(SHIM_DIR, "runtime.js"));
    assert.match(shim, /export \* from "\.\.\/\.\.\/\.\.\/runtime\/src\/runtime\.js";/);
    assert.doesNotMatch(shim, /function\s+py\w*\(/);
});

test("R2/R3: every method-table Str helper forwards its own method with the exact args", () => {
    const table = read(TABLE);
    assert.ok(strHelpers(table).length >= 40, "method-table parse found too few Str helpers");
    assert.deepEqual(missingArms(read(CANON), table), []);
    assert.deepEqual(truncatedForwards(read(CANON)), []);
});

test("negative controls: each rule goes RED on a mutated source", () => {
    const canon = read(CANON);
    const table = read(TABLE);
    // R1: the pre-fix hand-written direct call (synthetic helper).
    const helper = 'export function pyStrZfill(s, width) {\n    if (typeof s !== "string" && s != null && typeof s.zfill === "function") {\n        return s.zfill(width);\n    }\n}\n';
    assert.deepEqual(directForwards(helper, "m"), ["m:pyStrZfill:zfill"]);
    assert.deepEqual(directForwards(helper.replace("return s.zfill(width);",
        `return __pyFwd(s, "zfill", ${FWD_ARGS});`), "m"), []);
    // R1 on an inline mirror (emit.rs raw-string shape).
    const mirror = 'rt.push_str(r#"function pyDictPopitem(d, lastArg) {\n    if (d != null && typeof d.popitem === "function") {\n        return d.popitem(lastArg);\n    }\n}\n"#);';
    assert.deepEqual(directForwards(read(EMIT) + "\n" + mirror, "emit"), ["emit:pyDictPopitem:popitem"]);
    // R2: a Str helper hand-rolled instead of built by the authority.
    const built = 'export const pyStrStrip = __pyMethTwin("strip", ';
    assert.ok(canon.includes(built));
    assert.deepEqual(missingArms(canon.replace(built, "export const pyStrStrip = __handRolled(\"strip\", "), table),
        ["pyStrStrip: not built by the method authority for .strip"]);
    // R2: the authority's forward arm truncated.
    const fwdArm = `if (kind === "fwd") return __pyFwd(recv, name, Array.prototype.slice.call(args, 1));`;
    assert.deepEqual(missingArms(canon.replace(fwdArm, `if (kind === "fwd") return __pyFwd(recv, name, [args[1]]);`), table),
        ["__pyMethCall: no exact-args __pyFwd arm"]);
    // R3: a truncated argument list.
    const rep = `return __pyFwd(s, "replace", ${FWD_ARGS});`;
    assert.deepEqual(truncatedForwards(canon.replace(rep, 'return __pyFwd(s, "replace", [oldv, newv]);')),
        ["pyStrReplace:replace args=[oldv, newv]"]);
});

// SPOTs through the shipped helpers (the exact calls the codegen emits).
function userObj() {
    const o = {};
    const def = (name, params, fn) => { fn.__pyparams__ = params; o[name] = fn; };
    def("replace", ["a", "b", "c"], (a, b, c) => ["replace", a, b, c]);
    def("zfill", ["n", "extra"], (n, extra) => ["zfill", n, extra]);
    def("strip", ["a", "b"], (a, b) => ["strip", a, b]);
    def("startswith", ["x", "y"], (x, y) => ["startswith", x, y]);
    return o;
}
test("SPOT: user-method receivers keep every argument and bind keywords", () => {
    const o = userObj();
    assert.deepEqual(R.pyStrReplaceSmart(o, 1, 2, 3), ["replace", 1, 2, 3]);
    assert.deepEqual(R.pyStrReplace(o, 1, 2, 3), ["replace", 1, 2, 3]);
    assert.deepEqual(R.pyStrZfill(o, 6, 7), ["zfill", 6, 7]);
    assert.deepEqual(R.pyStrStrip(o, 8, 9), ["strip", 8, 9]);
    assert.deepEqual(R.pyStrStartswith(o, 4, 5), ["startswith", 4, 5]);
    assert.deepEqual(R.pyStrReplaceSmart(o, 1, R.__pyKw({ c: 3, b: 2 })), ["replace", 1, 2, 3]);
    assert.throws(() => R.pyStrZfill(o, 1, R.__pyKw({ bogus: 1 })), /unexpected keyword argument 'bogus'/);
    // A str receiver is untouched (native regex path stays verbatim).
    assert.equal(R.pyStrReplaceSmart("a-b", /-/g, "+"), "a+b");
    assert.equal(R.pyStrZfill("-5", 4), "-005");
});
