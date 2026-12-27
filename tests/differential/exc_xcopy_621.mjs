// The two-copy exception-matching harness (cases: exc_xcopy_621.cases.json, generated from CPython 3.14.7 by
// gen_exc_xcopy_621.py). Under `pyths run` the program inlines one runtime copy while the stdlib modules load the
// materialized package: a second, independent module graph. This harness reproduces that: copy A is the runtime
// as loaded from runtime/src, copy B the same files loaded from a separate directory (a distinct module graph,
// so every class exists twice). Each case builds its class line in the way the compiler emits a class statement
// (`class extends __pyExcBase(...)`, `__pyClassOpen` / stamps / `__pyClassClose`) in the BUILDER copy, raises an
// instance, and observes it through the OTHER (and the same) copy's matchers: `getattr` with a default and
// `hasattr` through a raising accessor, the except-clause order (`__pyExcMatch`, the emitted clause test),
// `except Exception` (`__pyExcIsBaseOnly`), isinstance / issubclass and the MRO names.
//
//     node tests/differential/exc_xcopy_621.mjs [--json <out>]
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
// (XCOPY_RUNTIME: another runtime/src tree to judge, e.g. a main or a planted-mutant checkout)
const src = path.resolve(process.env.XCOPY_RUNTIME || path.resolve(here, "../../runtime/src"));
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "pyths-xcopy-"));
fs.cpSync(src, path.join(tmp, "src"), { recursive: true, filter: (p) => !p.endsWith(".map") && !p.includes("node_modules") });
const A = await import(pathToFileURL(path.join(src, "index.js")).href);
const B = await import(pathToFileURL(path.join(tmp, "src", "index.js")).href);
if (A.ValueError === B.ValueError) throw new Error("the premise: two copies");

function build(R, specs) {
    const ns = {};
    for (const [name, bases] of specs) {
        const bs = bases.map((b) => ns[b] ?? (b === "TypeError" ? R.TypeError_ : R[b]));
        const C = { [name]: class extends R.__pyExcBase(...bs) {} }[name];
        R.__pyClassOpen(C, bs);
        C.__name__ = name;
        C.__qualname__ = name;
        R.__pyClassClose(C);
        ns[name] = C;
    }
    return ns;
}
const cls = (R, ns, n) => ns[n] ?? (n === "TypeError" ? R.TypeError_ : R[n]);
function attempt(f) {
    try { return f(); } catch (x) { return x; }
}

function observe(O, Bld, ns, c, e) {
    // a raising accessor on a plain object (the host read that `getattr` / `hasattr` run)
    const P = Object.defineProperty({}, "x", { get() { throw e; } });
    const out = {};
    const dflt = {};
    let r = attempt(() => O.pyGetattr(P, "x", dflt));
    out.getattr_dflt = r === dflt ? true : r === e ? "raise:same" : r instanceof Error ? "raise:" + O.pyType(r).__name__ : r;
    r = attempt(() => O.pyHasattr(P, "x"));
    out.hasattr = r === e ? "raise:same" : r instanceof Error && r !== true && r !== false ? "raise:" + O.pyType(r).__name__ : r;
    for (const [first, second] of [["AttributeError", "ValueError"], ["ValueError", "AttributeError"]]) {
        const C1 = cls(O, {}, first), C2 = cls(O, {}, second);
        out[`except_${first}_first`] = O.__pyExcMatch(e, C1) ? first : O.__pyExcMatch(e, C2) ? second : "other";
    }
    out.except_exception = !O.__pyExcIsBaseOnly(e);
    out.isinstance = c.probes.map((p) => O.__pyIsInstance(e, cls(O, {}, p)));
    out.issubclass = c.probes.map((p) => O.__pyIsSubclass(ns[c.raised], cls(O, {}, p)));
    out.mro_names = Array.from(O.pyGetattr(ns[c.raised], "__mro__"), (k) => k.__name__);
    return out;
}

const cases = JSON.parse(fs.readFileSync(path.join(here, "exc_xcopy_621.cases.json"), "utf8"));
const records = [];
let bad = 0;
for (const c of cases) {
    for (const [bname, Bld, oname, O] of [["B", B, "A", A], ["A", A, "A", A]]) {
        const ns = build(Bld, c.specs);
        const e = new ns[c.raised]("s");
        if (c.meta === "spoof") e.name = c.spoof;
        const got = observe(O, Bld, ns, c, e);
        for (const [op, want] of Object.entries(c.expect)) {
            const ok = JSON.stringify(got[op]) === JSON.stringify(want);
            const id = `xc621__${bname === oname ? "same" : "other"}__${c.shape}__${c.meta}__${op}`;
            records.push({ id, cpython: want, head: got[op], ok });
            if (!ok) { bad++; console.log(`DIFF ${id}: CPython ${JSON.stringify(want)} head ${JSON.stringify(got[op])}`); }
        }
    }
}
fs.rmSync(tmp, { recursive: true, force: true });
const i = process.argv.indexOf("--json");
if (i > 0) fs.writeFileSync(process.argv[i + 1], JSON.stringify(records, null, 1) + "\n");
console.log(`[xcopy] ${records.length - bad} of ${records.length} cross-copy rows match CPython`);
process.exit(bad ? 1 : 0);
