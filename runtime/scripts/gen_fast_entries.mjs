// Generate the check-once fast entries (spec 29-09-26-lib-js-branded-repr,
// R3 / J2) FROM the builtin-method authority — never hand-listed:
//   * the registered method twins (runtime.js __pyMethTwin: name, per-kind
//     ORIGINAL implementations, declared interop `foreign` shape);
//   * the __PY_SIGS rows (the positional arities a kind admits on the fast,
//     no-rebinding path; `raw` signatures get one variadic entry);
//   * __PY_RET_NONE (mutators return None).
// Writes (a) a marked block at the end of runtime/src/runtime.js and (b) the
// codegen's table crates/pyths_codegen_js/src/fast_entries.rs.
//
//   node runtime/scripts/gen_fast_entries.mjs          # write both files
//   node runtime/scripts/gen_fast_entries.mjs --check  # exit 1 when stale
//
// The structural gate (runtime/src/fast_entries.test.mjs) re-generates in
// memory and fails on any drift, and runs the fast ≡ generic differential.
import { readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const RUNTIME = path.resolve(HERE, "..", "src", "runtime.js");
const RUST = path.resolve(HERE, "..", "..", "crates", "pyths_codegen_js", "src", "fast_entries.rs");
export const BEGIN = "// ==== BEGIN GENERATED: check-once fast entries (runtime/scripts/gen_fast_entries.mjs) ====";
export const END = "// ==== END GENERATED: check-once fast entries ====";
// U-1b (spec R1′): the dict BRAND KEYS — every method name the ONE classifier
// (__pyMethKind) is consulted on = the registered method twins (each backed by
// __PY_SIGS receiver-kind rows). Spliced next to the brand helper (top of
// runtime.js, before any write can run) and into the codegen table.
export const BK_BEGIN = "// ==== BEGIN GENERATED: dict brand keys (runtime/scripts/gen_fast_entries.mjs) ====";
export const BK_END = "// ==== END GENERATED: dict brand keys ====";
const MAX_ARITY = 3; // __pyMethMissM0..3 (hand-written in runtime.js)

// The guard for one receiver kind, specialised to method `n` — the classifier
// (__pyMethKind) restated as ONE test per kind. A guard may be STRICTER than
// the classifier (a miss falls to the exact generic twin), never looser; the
// override test accepts only the runtime's OWN members (identity), so a Python
// override or a foreign subclass member always misses.
function guard(kind, n, consts, mv = `r.${n}`, args = null) {
    const ident = (P, cls) => {
        const names = cls.map((c) => {
            const id = `__FE_${c}_${n}`;
            consts.set(id, `${c}.prototype.${n}`);
            return id;
        });
        return "(" + names.map((id) => `${mv} === ${id}`).join(" || ") + ")";
    };
    switch (kind) {
        // 609c M2: a str / int subclass ARGUMENT is read by its data (THE twin, __pyStrMethArgs);
        // only once a box class exists (`__PY_BOXES`) does the entry test its arguments
        case "str": {
            if (args === null || args.length === 0) return `typeof r === "string"`;
            const test = typeof args === "string" ? `!__pyHasBox(${args})`
                : args.map((x) => `(typeof ${x} !== "object" || ${x} === null || ${x}[__PY_BOXV] === undefined)`).join(" && ");
            return `typeof r === "string" && (!__PY_BOXES || ${test})`;
        }
        // A.11 R19 r1 (B3): a range (a branded Array) is never a list receiver.
        case "list": return `Array.isArray(r) && r.__pytuple__ !== true && r[__PY_RANGE] === undefined && ${ident("Array", ["Array"])}`;
        case "tuple": return `Array.isArray(r) && r.__pytuple__ === true && ${ident("Array", ["Array"])}`;
        case "set": return `r instanceof Set && r.__pyfrozen__ !== true && ${ident("Set", ["PySet", "Set"])}`;
        case "frozenset": return `r instanceof Set && r.__pyfrozen__ === true && ${ident("Set", ["PySet", "Set"])}`;
        // U-1b: the common Python dict is UNBRANDED; the brand only matters
        // when the member is callable (a branded object is always plain: only
        // the brand helpers stamp). V5: the Map arm is tested first — one
        // `instanceof` (cheap, and false for every plain object) spares a
        // Map-backed dict the prototype read of the plain-object test; the
        // two arms are disjoint and read no member until their own test
        // passes, so the order changes no outcome and no read.
        case "dict": return `((r instanceof Map && ${ident("Map", ["PyDict", "Map"])})`
            + ` || (__pyIsPlainDict(r) && (typeof ${mv} !== "function" || r[__PYDICT] === r)))`;
        default: throw new Error(`gen_fast_entries: no guard for kind ${kind}`);
    }
}

// The miss of a twin with a declared interop shape (`foreign`), one per
// (twin, arity), out of line (V5 pass 2, check-once). Only the dict-view
// twins (get / keys / values / items) declare one and their ONLY kind is the
// dict (asserted below), so the entry's dict guard has already failed: a
// plain object here is unbranded with a callable member, i.e. "other". A
// receiver that is no compiled-class instance, no Array / Map / Set /
// Uint8Array exotic (__pyNoStore) and carries no float/complex brand is
// therefore "other" — exactly the classifier's answer — and takes the twin's
// OWN foreign shape directly: the member (read once, by the entry's miss
// tail) is handed on, and the foreign function is this twin's alone (one
// callee: V8 can inline it, so the argument array need not be materialised).
// Every other receiver takes __pyMethMissFm: the exact decision, on the SAME
// member read.
function foreignMiss(t, a, ps) {
    const kinds = Object.keys(t.impls).filter((k) => k !== "foreign");
    if (kinds.join() !== "dict") throw new Error(`gen_fast_entries: foreign twin ${t.exp} has kinds ${kinds} (the foreign miss assumes the dict guard alone)`);
    const own = `${t.exp}__f_foreign`;
    const av = `[${ps.join(", ")}]`;
    return [
        `function ${t.exp}$${a}$miss(${["r", "m", ...ps].join(", ")}) {`,
        `    if (typeof r === "object" && r !== null && !(r instanceof __PyObjectBase) && __pyNoStore(r) && r.__pyfloat__ !== true && r.__pycomplex__ !== true) return ${own}(r, m, ${av});`,
        `    return __pyMethMissFm(${t.exp}, "${t.name}", ${own}, r, ${av}, m);`,
        "}",
    ].join("\n");
}

// The plain-key arm (runtime.js `__pyDictArm` / `__pySetArm`): a str / JS number
// key on THIS copy's exact dict / set without a table is answered by the
// engine's own operation before the kind guards; only a HIT (or an add, which
// has no error) is answered here, a miss falls through unchanged (the default,
// `__missing__`, the store). Keyed by entry name; every other entry has none.
// The symbol is read only on a Map / Set receiver (the kind guard below tests the
// same class first): a plain-object dict or another receiver pays one `instanceof`.
const PLAIN_TEST = (n) => `__pyPlainK(a0) && r instanceof ${n === "__pySetArm" ? "Set" : "Map"} && ${n}(r)`;
const PLAIN_ARMS = {
    pyDictGet$1: [
        `    if (${PLAIN_TEST("__pyDictArm")}) {`,
        "        const v = __PY_MAP_GET.call(r, a0);",
        "        return v !== undefined || __PY_MAP_HAS.call(r, a0) ? v : null;",
        "    }",
    ],
    pyDictGet$2: [
        `    if (${PLAIN_TEST("__pyDictArm")}) {`,
        "        const v = __PY_MAP_GET.call(r, a0);",
        "        return v !== undefined || __PY_MAP_HAS.call(r, a0) ? v : __pyNone(a1);",
        "    }",
    ],
    pyDictSetdefault$2: [
        `    if (${PLAIN_TEST("__pyDictArm")}) {`,
        "        const v = __PY_MAP_GET.call(r, a0);",
        "        if (v !== undefined || __PY_MAP_HAS.call(r, a0)) return v;",
        "    }",
    ],
    pySetAdd$1: [`    if (${PLAIN_TEST("__pySetArm")}) { __PY_SET_ADD.call(r, a0); return null; }`],
};

// No inline forward arm: measured (V5, full microbench) — an extra arm in
// every entry stops V8 from inlining the entry at its call sites and turned
// 82/185 cells RED. Misses stay out of line in __pyMethMiss*, whose classifier
// answers "other" first through __pyIsOtherObj.
export async function generate() {
    const R = await import(pathToFileURL(RUNTIME).href + `?gen=${Date.now()}`);
    const twins = [];
    for (const [exp, v] of Object.entries(R)) {
        if (typeof v === "function" && typeof v.__pymethtwin__ === "string" && v.__pyimpls__ !== undefined) {
            twins.push({ exp, name: v.__pymethtwin__, impls: v.__pyimpls__ });
        }
    }
    twins.sort((a, b) => (a.exp < b.exp ? -1 : 1));
    const consts = new Map();
    const implConsts = [];
    const fns = [];
    const table = [];
    for (const t of twins) {
        // A.11 R19 r1: a range receiver takes the generic twin (no fast arm).
        const kinds = Object.keys(t.impls).filter((k) => k !== "foreign" && k !== "range");
        const byArity = new Map(); // arity -> [kind]
        const sigOf = new Map();
        let variadic = [];
        const rawKinds = new Set();
        for (const k of kinds) {
            const sig = R.__PY_SIGS[`${k}.${t.name}`];
            if (sig === undefined) continue; // declared interop only (list.find): generic
            const S = R.__pySigParse(sig);
            if (S.raw) {
                // A raw (unbound) signature passes its arguments verbatim:
                // the variadic entry, plus V5 pass 2 fixed-arity entries
                // 0..MAX_ARITY — the same call without the rest array and
                // re-spread of `$v`.
                variadic.push(k);
                rawKinds.add(k);
                for (let a = 0; a <= MAX_ARITY; a++) {
                    if (!byArity.has(a)) byArity.set(a, []);
                    byArity.get(a).push(k);
                }
                continue;
            }
            sigOf.set(k, S);
            // The positional counts the ONE binder accepts for a keyword-free
            // call (no TypeError): [minPos, npos] — unbounded with *args.
            const hi = S.varargs ? MAX_ARITY : S.npos - 1;
            for (let a = S.minPos - 1; a <= hi; a++) {
                if (!byArity.has(a)) byArity.set(a, []);
                byArity.get(a).push(k);
            }
        }
        if (byArity.size === 0 && variadic.length === 0) continue;
        const used = new Set([...byArity.values()].flat().concat(variadic));
        for (const k of kinds) if (used.has(k)) implConsts.push(`const ${t.exp}__f_${k} = ${t.exp}.__pyimpls__.${k};`);
        const hasForeign = t.impls.foreign !== undefined;
        if (hasForeign) implConsts.push(`const ${t.exp}__f_foreign = ${t.exp}.__pyimpls__.foreign;`);
        const retNone = R.__PY_RET_NONE.has(t.name);
        // The argument list the binder would produce for a keyword-free call
        // of arity `a` (__pyBindSig: positional slots padded to npos, then the
        // *args array, the keyword-only defaults, the **kwargs dict).
        const callArgs = (k, a) => {
            const S = sigOf.get(k);
            const ps = Array.from({ length: a }, (_, i) => `a${i}`);
            if (rawKinds.has(k)) return ["r", ...ps].join(", ");
            if (!S.varargs && !S.varkw && S.params.length === S.npos) return ["r", ...ps].join(", ");
            const slots = S.npos - 1;
            const out = ["r"];
            for (let i = 0; i < slots; i++) out.push(i < a ? `a${i}` : "undefined");
            if (S.varargs) out.push(`[${ps.slice(slots).join(", ")}]`);
            for (let i = S.npos; i < S.params.length; i++) out.push("undefined");
            if (S.varkw) out.push("__FE_EMPTY_KW");
            return out.join(", ");
        };
        const body = (k, args) => (retNone
            ? `{ ${t.exp}__f_${k}(${args}); return null; }`
            : `return ${t.exp}__f_${k}(${args});`);
        const arities = [...byArity.keys()].sort((a, b) => a - b);
        for (const a of arities) {
            if (a > MAX_ARITY) throw new Error(`gen_fast_entries: ${t.exp} arity ${a} > ${MAX_ARITY}`);
            const ps = Array.from({ length: a }, (_, i) => `a${i}`);
            const args = ["r", ...ps].join(", ");
            const lines = [`export function ${t.exp}$${a}(${args}) {`, ...(PLAIN_ARMS[`${t.exp}$${a}`] ?? [])];
            // V5 pass 2: the arms keep their OWN member reads (each read site
            // sees only its kind's receivers, so its inline cache stays
            // monomorphic; one shared up-front read measured slower on the
            // full microbench). The MISS reads the member here, at a site only
            // a missing receiver reaches, and hands it on: the miss's class
            // tests then fold on the map that read established. `?.`: None
            // has no member (the miss sends it to the exact twin).
            for (const k of byArity.get(a)) lines.push(`    if (${guard(k, t.name, consts, undefined, ps)}) ${body(k, callArgs(k, a))}`);
            lines.push(hasForeign
                ? `    return ${t.exp}$${a}$miss(${["r", `r?.${t.name}`, ...ps].join(", ")});`
                : `    return __pyMethMissM${a}(${[t.exp, `"${t.name}"`, "r", `r?.${t.name}`, ...ps].join(", ")});`);
            lines.push("}");
            fns.push(lines.join("\n"));
            if (hasForeign) fns.push(foreignMiss(t, a, ps));
        }
        if (variadic.length > 0) {
            const lines = [`export function ${t.exp}$v(r, ...a) {`];
            for (const k of variadic) {
                lines.push(`    if (${guard(k, t.name, consts, undefined, "a")}) ${retNone ? `{ ${t.exp}__f_${k}(r, ...a); return null; }` : `return ${t.exp}__f_${k}(r, ...a);`}`);
            }
            lines.push(hasForeign
                ? `    return __pyMethMissF(${t.exp}, "${t.name}", ${t.exp}__f_foreign, r, a);`
                : `    return __pyMethMissV(${t.exp}, "${t.name}", r, a);`);
            lines.push("}");
            fns.push(lines.join("\n"));
        }
        // Keyword-shaped calls (`xs.sort(key=f)`, `s.split(",", maxsplit=1)`):
        // ONE `H$K(r, np, names, ...v)` entry per twin whose kinds have a
        // keyword-addressable parameter. The codegen passes the positional
        // count and the comma-joined keyword NAMES as constants; the binding
        // PLAN (slot of every value) depends only on (signature, np, names), so
        // __pyKwFast computes it ONCE through the ONE binder and replays it —
        // an invalid shape (unexpected/duplicate keyword, missing argument)
        // has no plan and goes through __pyKwSlow = the exact generic twin.
        const kwKinds = kinds.filter((k) => {
            const sig = R.__PY_SIGS[`${k}.${t.name}`];
            if (sig === undefined) return false;
            const S = R.__pySigParse(sig);
            return !S.raw && !S.varargs && !S.varkw && [...S.kwIdx.values()].some((i) => i > 0);
        });
        if (kwKinds.length > 0) {
            const lines = [`export function ${t.exp}$K(r, np, names, ...v) {`];
            for (const k of kwKinds) {
                const plan = `__KP_${t.exp}_${k}`;
                consts.set(plan, "new Map()");
                lines.push(`    if (${guard(k, t.name, consts, undefined, "v")}) return __pyKwFast(${t.exp}, ${JSON.stringify(`${k}.${t.name}`)}, ${t.exp}__f_${k}, ${retNone}, ${plan}, r, np, names, v);`);
                if (!used.has(k)) { implConsts.push(`const ${t.exp}__f_${k} = ${t.exp}.__pyimpls__.${k};`); used.add(k); }
            }
            lines.push(`    return __pyKwSlow(${t.exp}, r, np, names, v);`);
            lines.push("}");
            fns.push(lines.join("\n"));
        }
        table.push({ exp: t.exp, arities, variadic: variadic.length > 0, kw: kwKinds.length > 0 });
    }
    for (const e of Object.keys(PLAIN_ARMS)) {
        if (!fns.some((f) => f.startsWith(`export function ${e}(`))) throw new Error(`gen_fast_entries: plain-key arm for missing entry ${e}`);
    }
    const js = [
        BEGIN,
        "// DO NOT EDIT — regenerate. Each entry: one guard per supported kind + the",
        "// ORIGINAL per-kind implementation; a miss goes to __pyMethMiss* (the",
        "// classifier-derived forward arm, else the exact generic twin).",
        ...[...consts.entries()].sort().map(([id, e]) => `const ${id} = ${e};`),
        "// The **kwargs slot of a keyword-free call (read-only: dict.update).",
        "const __FE_EMPTY_KW = Object.freeze(__pyNewDict());",
        ...implConsts,
        ...fns,
        END,
    ].join("\n");
    // The registered twins (every name __pyMethKind is called with) united
    // with the method names of the __PY_SIGS receiver-kind rows (a static
    // method such as dict.fromkeys has a row but no twin; branding for it is
    // harmless, missing a twin name would not be).
    const bkSet = new Set(R.__pyMethTwinRegistry().keys());
    for (const k of Object.keys(R.__PY_SIGS)) {
        const dot = k.indexOf(".");
        if (dot > 0) bkSet.add(k.slice(dot + 1));
    }
    const brandKeys = [...bkSet].sort();
    const bk = [
        BK_BEGIN,
        "// DO NOT EDIT — regenerate. The method names the classifier is consulted on.",
        `const __PY_BRAND_KEYS = new Set([${brandKeys.map((k) => JSON.stringify(k)).join(", ")}]);`,
        BK_END,
    ].join("\n");
    const rust = [
        "//! GENERATED by runtime/scripts/gen_fast_entries.mjs — DO NOT EDIT (regenerate).",
        "//!",
        "//! The check-once fast entries of the runtime's method twins (spec",
        "//! 29-09-26-lib-js-branded-repr, R3): `(helper, positional arities, variadic)`.",
        "//! The codegen emits `helper$k(recv, ...)` for a CANONICAL call shape (no keyword,",
        "//! no `*`/`**`) whose positional count `k` is listed, `helper$v(...)` for a",
        "//! variadic entry, and the generic twin `helper(...)` otherwise.",
        "",
        "pub static FAST_ENTRIES: &[(&str, &[u8], bool)] = &[",
        ...table.map((e) => `    ("${e.exp}", &[${e.arities.join(", ")}], ${e.variadic}),`),
        "];",
        "",
        "/// The twins with a keyword-shaped entry `helper$K(recv, np, \"k1,k2\", pos..., kwvals...)`",
        "/// (a call with plain `name=value` keywords and no `*`/`**`).",
        "pub static KW_ENTRIES: &[&str] = &[",
        ...table.filter((e) => e.kw).map((e) => `    "${e.exp}",`),
        "];",
        "",
        "/// U-1b (spec R1′): the dict BRAND KEYS — the method names the runtime's ONE",
        "/// classifier is consulted on. A plain dict literal whose string key is one of",
        "/// these tests that value once at creation (`__pyDictBrandKeys`).",
        "pub static BRAND_KEYS: &[&str] = &[",
        ...brandKeys.map((k) => `    ${JSON.stringify(k)},`),
        "];",
        "",
    ].join("\n");
    return { js, bk, rust, count: fns.length, twins: table.length };
}

export function spliceBrandKeys(src, block) {
    const i = src.indexOf(BK_BEGIN);
    const j = src.indexOf(BK_END);
    if (i < 0 || j < i) throw new Error("gen_fast_entries: runtime.js lacks the dict brand keys markers");
    return src.slice(0, i) + block + src.slice(j + BK_END.length);
}

export function spliceRuntime(src, block) {
    const i = src.indexOf(BEGIN);
    const j = src.indexOf(END);
    if (i >= 0 && j > i) return src.slice(0, i) + block + src.slice(j + END.length);
    const map = src.lastIndexOf("//# sourceMappingURL=");
    if (map < 0) throw new Error("gen_fast_entries: runtime.js has no sourceMappingURL line to anchor on");
    return src.slice(0, map) + block + "\n\n" + src.slice(map);
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) {
    const { js, bk, rust, count, twins } = await generate();
    const src = readFileSync(RUNTIME, "utf8");
    const nextSrc = spliceBrandKeys(spliceRuntime(src, js), bk);
    const curRust = (() => { try { return readFileSync(RUST, "utf8"); } catch { return ""; } })();
    if (process.argv.includes("--check")) {
        const stale = nextSrc !== src || curRust !== rust;
        console.log(stale ? "fast entries STALE — run node runtime/scripts/gen_fast_entries.mjs" : "fast entries up to date");
        process.exit(stale ? 1 : 0);
    }
    writeFileSync(RUNTIME, nextSrc, "utf8");
    writeFileSync(RUST, rust, "utf8");
    console.log(`generated ${count} fast entries for ${twins} twins`);
}
