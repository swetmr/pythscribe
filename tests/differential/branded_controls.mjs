// Paired NEGATIVE CONTROLS for spec 29-09-26-lib-js-branded-repr (validation.md
// V1–V5): each control applies ONE mutation to a scratch COPY of the runtime
// (or uses the pre-fix compiler) and runs the gate that must catch it; the
// control PASSES only when that gate goes RED. The repo tree is never touched.
//
//   node tests/differential/branded_controls.mjs            # correctness controls
//   node tests/differential/branded_controls.mjs --perf \
//        --main-bin <pyths@main> --main-runtime <dir>       # + V5 perf controls
//   env: PYTHS_BIN (default target/release/pyths.exe), PYTHS_PREFIX_BIN (the
//        pre-R4 compiler for the V4 control; unset = locate/build it from
//        BRANDED_PREFIX_REV, default ad13ed20 -- see prefixBin()), PYTHS_ORACLE_PYTHON
import { spawnSync } from "node:child_process";
import { cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, writeFileSync, rmSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { spawnOracleProgram } from "./oracle_python.mjs";
import { localModuleClosure } from "./rewire.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..", "..");
const PYTHS = process.env.PYTHS_BIN || path.join(ROOT, "target", "release", process.platform === "win32" ? "pyths.exe" : "pyths");
const SPOTS = JSON.parse(readFileSync(path.join(HERE, "corpus.d", "branded_spots.json"), "utf8"));

// Every scratch dir this script creates is registered here and removed on exit
// (normal end, process.exit, or a thrown error) -- #490s r5 temp-leak fix.
const TEMPS = [];
function scratch(prefix) {
    const d = mkdtempSync(path.join(os.tmpdir(), prefix));
    TEMPS.push(d);
    return d;
}
process.on("exit", () => {
    for (const d of TEMPS) { try { rmSync(d, { recursive: true, force: true }); } catch { /* best effort */ } }
});

// #490s r5 (H4): a control is RED only when the gate it drives OBSERVES a
// different VALUE. A compile failure, a node crash or an oracle failure is a
// HARNESS error: it says nothing about the property, so it fails the whole
// gate -- never counts as "the row differs" (otherwise PYTHS_PREFIX_BIN=/nonexistent
// or a syntax-breaking mutation would make a control "RED as required" forever).
class HarnessError extends Error {}

function runtimeCopy(mutations) {
    const dir = scratch("brandctl_");
    cpSync(path.join(ROOT, "runtime"), path.join(dir, "runtime"), { recursive: true, filter: (s) => !s.includes("node_modules") });
    for (const [file, from, to] of mutations) {
        const p = path.join(dir, "runtime", file);
        const src = readFileSync(p, "utf8");
        const out = from instanceof RegExp ? src.replace(from, to) : src.split(from).join(to);
        if (out === src) throw new Error(`control mutation did not apply: ${file}: ${from}`);
        writeFileSync(p, out);
    }
    return path.join(dir, "runtime");
}

// Run SPOT rows through `pyths compile` + the given runtime copy in audit mode;
// returns the ids whose VALUE differs from CPython. Every row must compile and
// run on both sides -- anything else throws HarnessError (never a RED).
function spotFailures(rt, ids, bin = PYTHS) {
    const rows = SPOTS.filter((x) => ids.includes(x.id));
    if (rows.length !== ids.length) throw new HarnessError(`unknown SPOT id(s): ${ids.filter((i) => !rows.some((r) => r.id === i)).join(", ")}`);
    const work = scratch("brandrow_");
    const u = (f) => pathToFileURL(path.join(rt, "src", f)).href;
    const failed = [];
    try {
        for (const r of rows) {
            const o = spawnOracleProgram(`${r._setup}\nimport sys\nsys.stdout.write(repr(${r.expr}))`,
                { encoding: "utf8", env: { ...process.env, PYTHONIOENCODING: "utf-8" } });
            if (o.status !== 0) throw new HarnessError(`${r.id}: oracle failed (exit ${o.status}): ${(o.stderr || o.error?.message || "").slice(0, 300)}`);
            const ps = path.join(work, `${r.id}.ps`);
            writeFileSync(ps, `${r._setup}\nprint(repr(${r.expr}))\n`);
            const c = spawnSync(bin, ["compile", ps], { encoding: "utf8", env: { ...process.env, PYTHS_NO_CACHE: "1" } });
            if (c.status !== 0) throw new HarnessError(`${r.id}: COMPILE FAIL under ${bin} (exit ${c.status}): ${(c.stderr || c.error?.message || "").slice(0, 300)}`);
            const js = "globalThis.__PYTHS_BRAND_AUDIT__ = true;\n" + readFileSync(ps.replace(/\.ps$/, ".js"), "utf8")
                .replace(/from\s+["']pyths-runtime\/stdlib\/(\w+)["']/g, (_m, m) => `from "${u(`stdlib/${m}.js`)}"`)
                .replace(/(import\s+|from\s+)["']pyths-runtime\/(crm\/[a-z0-9_]+|crm_link|refused)["']/g, (_m, kw, sub) => `${kw}"${u(`${sub}.js`)}"`) // #534 C6
                .replace(/from\s+["']pyths-runtime(\/react)?["']/g, `from "${u("index.js")}"`);
            const m = ps.replace(/\.ps$/, ".run.mjs");
            writeFileSync(m, js);
            const n = spawnSync("node", [m], { encoding: "utf8" });
            if (n.status !== 0) throw new HarnessError(`${r.id}: NODE FAIL (exit ${n.status}): ${(n.stderr || "").slice(0, 300)}`);
            if (n.stdout.replace(/\r?\n$/, "") !== o.stdout) failed.push(r.id);
        }
    } finally {
        rmSync(work, { recursive: true, force: true });
    }
    return failed;
}
function nodeTestFails(rt, file) {
    const r = spawnSync("node", ["--test", path.join(rt, "src", file)], { encoding: "utf8" });
    // #490s r5 (H4): RED means test ASSERTIONS failed while the suite loaded and
    // ran (some subtests pass). A suite that cannot load (a syntax-breaking
    // mutation) is a harness error, not a RED.
    const pass = +(/^# pass (\d+)/m.exec(r.stdout)?.[1] ?? 0), fail = +(/^# fail (\d+)/m.exec(r.stdout)?.[1] ?? 0);
    if (r.status !== 0 && pass === 0) throw new HarnessError(`${file}: suite did not load/run under the mutated runtime (exit ${r.status}, 0 passing)`);
    return r.status !== 0 && fail > 0;
}

const results = [];
function control(id, desc, fn) {
    let red;
    try { red = fn(); } catch (e) {
        results.push({ id, desc, ok: false, why: `${e instanceof HarnessError ? "HARNESS ERROR (not a RED)" : "error"}: ${e.message}` });
        return;
    }
    results.push({ id, desc, ok: red === true, why: red === true ? "gate RED as required" : `gate stayed GREEN (${red})` });
}

// ---- preconditions (anti-vacuity) ------------------------------------------
// A control "passes" when its gate goes RED, and a missing compiler or a broken
// baseline makes every SPOT row differ (COMPILE FAIL / NODE FAIL). So the
// compiler must exist and the UNMUTATED runtime must be GREEN on every gate a
// control uses; otherwise this script is RED before any control runs.
if (!existsSync(PYTHS)) { console.error(`[controls] compiler not found: PYTHS_BIN=${PYTHS}`); process.exit(2); }
{
    const ids = ["br_b4_namedtuple", "br_v2p_callable_producers", "br_v2b_not_data", "br_v2b_partial_delete", "br_b2_annotated"];
    const rt = path.join(ROOT, "runtime");
    const f = spotFailures(rt, ids);
    const gate = spawnSync("node", [path.join(rt, "scripts", "check_dict_producers.mjs"), ROOT], { encoding: "utf8" });
    const unit = spawnSync("node", ["--test", path.join(ROOT, "crates", "pyths_runtime", "js", "runtime.test.js")], { encoding: "utf8" });
    const bad = [...f, ...(gate.status !== 0 ? ["check_dict_producers.mjs"] : []),
        ...(nodeTestFails(rt, "branded_repr.test.mjs") ? ["branded_repr.test.mjs"] : []),
        ...(unit.status !== 0 ? ["runtime.test.js"] : [])];
    if (bad.length) {
        console.error(`[controls] baseline RED on the UNMUTATED tree: ${bad.join(", ")} -- every control would pass vacuously`);
        process.exit(1);
    }
    console.log(`[controls] baseline GREEN on the unmutated tree (${ids.length} SPOT rows, structural gate, 2 node suites)`);
}
// The V4 control's pre-R4 compiler: PYTHS_PREFIX_BIN, else a cached build stamped
// with its revision, else BUILT from BRANDED_PREFIX_REV (default ad13ed20, the r1
// method-authority commit before R4 "no annotation trust") in a throwaway
// worktree. No skip: a missing revision or a failed build makes V4 RED.
function prefixBin() {
    if (process.env.PYTHS_PREFIX_BIN) return process.env.PYTHS_PREFIX_BIN;
    const rev = process.env.BRANDED_PREFIX_REV || "ad13ed20";
    const git = (args, opts = {}) => spawnSync("git", args, { cwd: ROOT, encoding: "utf8", ...opts });
    const sha = (git(["rev-parse", "--verify", "--quiet", `${rev}^{commit}`]).stdout || "").trim();
    if (!sha) throw new Error(`V4 prefix revision ${rev} is not in this repository (set PYTHS_PREFIX_BIN)`);
    const target = path.join(ROOT, "target-prefix");
    const bin = path.join(target, "release", process.platform === "win32" ? "pyths.exe" : "pyths");
    const stamp = path.join(target, "PREFIX_REV");
    if (existsSync(bin) && existsSync(stamp) && readFileSync(stamp, "utf8").trim() === sha) return bin;
    const wt = path.join(scratch("brandpfx_"), "wt");
    if (git(["worktree", "add", "--detach", "--quiet", wt, sha]).status !== 0) throw new Error(`git worktree add ${rev} failed`);
    try {
        console.log(`[controls] V4: building the pre-R4 compiler at ${rev} into ${target}`);
        const b = spawnSync("cargo", ["build", "--release", "--quiet", "-p", "pyths_cli"],
            { cwd: wt, stdio: ["ignore", "inherit", "inherit"], env: { ...process.env, CARGO_TARGET_DIR: target } });
        if (b.status !== 0 || !existsSync(bin)) throw new Error(`pre-R4 compiler build at ${rev} failed (exit ${b.status})`);
        writeFileSync(stamp, sha + "\n");
    } finally {
        git(["worktree", "remove", "--force", wt]);
    }
    return bin;
}

control("V1", "drop the namedtuple prototype brand → B4 rows RED", () => {
    const rt = runtimeCopy([["src/stdlib/collections.js", 'Object.defineProperty(__PY_STAMP_collections.own(NT.prototype), "__pytuple__", { value: true, enumerable: false });', ""]]);
    const f = spotFailures(rt, ["br_b4_namedtuple"]);
    return f.includes("br_b4_namedtuple") || f.join(",");
});
// U-1b (spec R1′, validation V2′): the brand is set by the ONE write authority
// and the brand-helper family — each control disables one of them.
control("V2p-a", "the write authority stops branding (an un-routed d['get'] = f) → V2′ rows RED", () => {
    const rt = runtimeCopy([["src/runtime.js", '    if (typeof v === "function") __pyDictBrandFor(o, pk);\n', ""]]);
    const f = spotFailures(rt, ["br_v2p_callable_producers"]);
    return f.includes("br_v2p_callable_producers") || f.join(",");
});
// (jsc1 R1, #572: a callable stored under ANY key brands -- __pyDictBrandFor -- so the brand-key list alone no
// longer decides a write; the control narrows the write rule itself back to the dict.* names)
control("V2p-b", "the write rule brands only under dict.* names → the twin-name witness ({'append': f}) RED", () => {
    const rt = runtimeCopy([["src/runtime.js", /const __PY_BRAND_KEYS = new Set\(\[[^\]]*\]\);/,
        'const __PY_BRAND_KEYS = new Set(["clear", "copy", "fromkeys", "get", "items", "keys", "pop", "popitem", "setdefault", "update", "values"]);'],
        ["src/runtime.js", "    if (typeof o[pk] === \"function\") return;\n    __pyDictBrand(o);\n",
            "    if (typeof o[pk] === \"function\") return;\n    if (!__PY_BRAND_KEYS.has(pk)) return;\n    __pyDictBrand(o);\n"]]);
    const f = spotFailures(rt, ["br_v2p_callable_producers"]);
    return f.includes("br_v2p_callable_producers") || f.join(",");
});
control("V2p-c", "the bulk-producer scan is a no-op (comprehension / computed-key literal) → V2′ rows RED", () => {
    const rt = runtimeCopy([["src/runtime.js", "export function __pyDictBrandScan(o) {\n", "export function __pyDictBrandScan(o) {\n    return o;\n"]]);
    const f = spotFailures(rt, ["br_v2p_callable_producers"]);
    return f.includes("br_v2p_callable_producers") || f.join(",");
});
// r4 (fable review): a stdlib producer that stores a caller-supplied value
// natively (re groupdict(default)) — the dict-producer structural gate AND the
// V2′ groupdict witnesses must both go RED.
control("V2p-d", "groupdict stores natively again (the r4 regression) → structural gate + V2′ rows RED", () => {
    const rt = runtimeCopy([["src/stdlib/re.js",
        "__pyDictWrite(result, key, value !== undefined ? value : (dflt !== undefined ? dflt : null));",
        "result[key] = value !== undefined ? value : (dflt !== undefined ? dflt : null);"]]);
    const gate = spawnSync("node", [path.join(rt, "scripts", "check_dict_producers.mjs"), path.dirname(rt)], { encoding: "utf8" });
    const f = spotFailures(rt, ["br_v2p_callable_producers"]);
    return (gate.status === 1 && /groupdict\(\)/.test(gate.stderr) && f.includes("br_v2p_callable_producers"))
        || `gate exit ${gate.status}; spot fails [${f.join(",")}]`;
});
// r5: configurable too, so a later `delete` of the symbol does not CRASH the row (a crash is a harness
// error, not a RED) -- the control observes the enumerable brand by VALUE.
control("V2b-a", "an ENUMERABLE brand → len/keys rows RED", () => {
    const rt = runtimeCopy([["src/runtime.js", "Object.defineProperty(o, __PYDICT, { value: o });", "Object.defineProperty(o, __PYDICT, { value: o, enumerable: true, configurable: true });"]]);
    const f = spotFailures(rt, ["br_v2b_not_data"]);
    return f.includes("br_v2b_not_data") || f.join(",");
});
// U-1b: a cleared dict holds no callable, so it needs no brand (R1′ deletion
// rule) — the observable survival property is a PARTIAL deletion.
control("V2b-b", "pop() deletes the brand → the partial-deletion rows RED", () => {
    const rt = runtimeCopy([
        ["src/runtime.js", "Object.defineProperty(o, __PYDICT, { value: o });", "Object.defineProperty(o, __PYDICT, { value: o, configurable: true });"],
        ["src/runtime.js", "    dict(obj, k, dflt) {\n", "    dict(obj, k, dflt) {\n        if (obj && typeof obj === \"object\") for (const s of Object.getOwnPropertySymbols(obj)) delete obj[s];\n"],
    ]);
    const f = spotFailures(rt, ["br_v2b_partial_delete"]);
    return f.includes("br_v2b_partial_delete") || f.join(",");
});
control("V3", "classify unbranded plain objects as dict → interop rows RED", () => {
    const rt = runtimeCopy([
        ["src/runtime.js", '        if (typeof recv[name] === "function") return "other";\n        return __PY_SIGS["dict." + name]', '        return __PY_SIGS["dict." + name]'],
        ["src/runtime.js", /\(typeof r\.\w+ !== "function" \|\| /g, "(true || "],
    ]);
    return nodeTestFails(rt, "branded_repr.test.mjs") || "branded_repr.test.mjs stayed green";
});
// The runtime helper unit suite (runtime.test.js) as wired into scripts/branded_gate.sh:
// its SEC-7 keyword-path rows must catch a raw (non-write-authority) store.
control("V-UNIT", "update() keywords stored raw (SEC-7 on the keyword path) → runtime.test.js RED", () => {
    const rt = runtimeCopy([["src/runtime.js", "        for (const k of Object.keys(kw)) put(k, kw[k]);",
        "        for (const k of Object.keys(kw)) { if (obj instanceof Map) obj.set(k, kw[k]); else obj[k] = kw[k]; }"]]);
    const js = path.join(path.dirname(rt), "crates", "pyths_runtime", "js");
    cpSync(path.join(ROOT, "crates", "pyths_runtime", "js"), js, { recursive: true });
    const r = spawnSync("node", ["--test", path.join(js, "runtime.test.js")], { encoding: "utf8" });
    return (r.status !== 0 && /not ok \d+ - SEC-7 pyUpdate/.test(r.stdout)) || `runtime.test.js exit ${r.status}`;
});
// #660 fbox1: a float box is stamped by its class's brand, so its classification and its zero stamp writes
// are each held by a runtime.test.js row.
function unitRow(mutations, row) {
    const rt = runtimeCopy(mutations);
    const js = path.join(path.dirname(rt), "crates", "pyths_runtime", "js");
    cpSync(path.join(ROOT, "crates", "pyths_runtime", "js"), js, { recursive: true });
    const r = spawnSync("node", ["--test", path.join(js, "runtime.test.js")], { encoding: "utf8" });
    return (r.status !== 0 && row.test(r.stdout)) || `runtime.test.js exit ${r.status}`;
}
control("V-FBOX1-CLASS", "no float box brand given to the stamp → runtime.test.js float-box classification RED", () =>
    unitRow([["src/operators.js", "__PY_STAMP_operators.float(PyFloat.__pyIsBox);\n", ""]],
        /not ok \d+ - the stamp authority recognises a float box/));
control("V-FBOX1-COUNT", "the float-box stamp write put back → runtime.test.js stamp-write count RED", () =>
    unitRow([["src/operators.js", "export class PyFloat extends Number {\n",
        "export class PyFloat extends Number {\n    #pymade = __PY_STAMP_operators.fresh(this);\n"]],
        /not ok \d+ - a float result writes no creation stamp/));
// #490s r5 (H4): the pre-R4 compiler must be a WORKING compiler that differs only
// on the annotation arm -- a GREEN baseline row under it is required, so a
// missing/broken PYTHS_PREFIX_BIN is a harness error, not a vacuous RED.
const V4_BASELINE = "br_b5_fromkeys";
control("V4", "re-enable the annotation input (pre-R4 compiler) → B2 rows RED", () => {
    const bin = prefixBin();
    if (!existsSync(bin)) throw new HarnessError(`V4 pre-R4 compiler not found: ${bin}`);
    console.log(`[controls] V4 uses the pre-R4 compiler ${bin}`);
    const f = spotFailures(path.join(ROOT, "runtime"), [V4_BASELINE, "br_b2_annotated"], bin);
    if (f.includes(V4_BASELINE)) throw new HarnessError(`V4 baseline row ${V4_BASELINE} is not GREEN under the pre-R4 compiler -- not a working stand-in`);
    return f.includes("br_b2_annotated") || f.join(",");
});

// #490s r5 B1: the oracle PYTHONHASHSEED=0 pin (oracle_python.mjs ORACLE_ENV_PIN) is
// LOAD-BEARING. The SHIPPED differential (a byte-identical copy of run.mjs + its
// module closure + the runtime, fed ONLY the str-set row below through its own loader) is
// GREEN under the default pin and RED under PYTHS_ORACLE_HASHSEED=3, where CPython
// orders the set {'c', 1, 2, 3} vs the target's {1, 2, 3, 'c'}. Anything other
// than that exact value mismatch (a compile/node/python failure, an absent oracle,
// a wrong count) is a HarnessError, never a RED.
const SEED_ROW = "mt_annot_dict_update";
function seededDifferential(seed) {
    const dir = scratch("brandseed_");
    const diff = path.join(dir, "tests", "differential");
    mkdirSync(path.join(diff, "corpus.d"), { recursive: true });
    // relfix: the copy carries run.mjs's whole in-repo module closure (rewire.mjs's ONE derivation), never a hand
    // list -- the list ["run.mjs", "oracle_python.mjs"] lost `./rewire.mjs` when DIFFKIT added that import, and this
    // control died with ERR_MODULE_NOT_FOUND (a HarnessError) on every run since 83d55db7.
    for (const rel of localModuleClosure(path.join(HERE, "run.mjs"), ROOT)) {
        mkdirSync(path.dirname(path.join(dir, rel)), { recursive: true });
        cpSync(path.join(ROOT, rel), path.join(dir, rel));
    }
    // sweep18b A16: run.mjs runs the decimal port's gate whenever the corpus runs (`decimal/gate.mjs`, in the module
    // closure above); its INPUTS (the decTest files, the mutant table, the oracle script) are data, not modules, so
    // they are copied with it -- without them the copy dies at `scandir .../decimal/dectest` (a HarnessError).
    cpSync(path.join(HERE, "decimal"), path.join(diff, "decimal"), { recursive: true });
    cpSync(path.join(ROOT, "runtime"), path.join(dir, "runtime"), { recursive: true, filter: (s) => !s.includes("node_modules") });
    const row = JSON.parse(readFileSync(path.join(HERE, "corpus.d", "method_twin_matrix.json"), "utf8")).find((r) => r.id === SEED_ROW);
    if (!row || row._skip) throw new HarnessError(`${SEED_ROW} is missing (or skipped) in corpus.d/method_twin_matrix.json`);
    writeFileSync(path.join(diff, "cpython_corpus.json"), JSON.stringify([row]));
    writeFileSync(path.join(diff, "corpus.d", "MANIFEST.json"), JSON.stringify({ main: { rows: 1, skips: [], xfails: [] }, corpora: {} }));
    const env = { ...process.env, PYTHS_BIN: PYTHS, PYTHS_ORACLE_REQUIRED: "1" };
    delete env.PYTHS_ORACLE_HASHSEED;
    if (seed !== null) env.PYTHS_ORACLE_HASHSEED = seed;
    const r = spawnSync("node", [path.join(diff, "run.mjs")], { encoding: "utf8", env });
    const out = r.stdout || "";
    if (r.status === 0 && out.includes("[diff] corpus: 1 pass / 1 total")) return "GREEN";
    const mismatch = r.status === 1 && out.includes("[diff] corpus: 0 pass / 1 total")
        && out.includes(`  - ${SEED_ROW}: ${row.expr}`)
        && /^ {6}cpython: {4}".*\{'c', 1, 2, 3\}/m.test(out) && /^ {6}pythscribe: ".*\{1, 2, 3, 'c'\}/m.test(out);
    if (mismatch) return "RED";
    throw new HarnessError(`seed ${seed ?? "<pinned>"}: not a GREEN run nor the ${SEED_ROW} set-order mismatch (exit ${r.status}): `
        + `${(out + (r.stderr || "")).slice(-600)}`);
}
control("V-HASHSEED", `un-pin the oracle (PYTHS_ORACLE_HASHSEED=3) → the shipped differential names ${SEED_ROW} RED`, () => {
    const pinned = seededDifferential(null);
    if (pinned !== "GREEN") throw new HarnessError(`${SEED_ROW} is not GREEN under the pinned seed (${pinned})`);
    return seededDifferential("3") === "RED";
});

// ---- V5 perf controls (each must make run_bench.py exit RED) -------------
const args = process.argv.slice(2);
if (args.includes("--perf")) {
    const get = (k) => args[args.indexOf(k) + 1];
    const bench = (rt) => spawnSync("python", [path.join(ROOT, "benchmarks", "branded_repr", "run_bench.py"),
        "--main-bin", get("--main-bin"), "--main-runtime", get("--main-runtime"), "--cand-bin", PYTHS,
        "--cand-runtime", rt, "--rounds", "3"], { encoding: "utf8", stdio: ["ignore", "pipe", "inherit"] });
    // #490s r5 N1: run_bench.py also exits 1 via sys.exit("<msg>") on a compile/run failure. RED is ONLY its
    // verdict line with red>0 AND exit 1; any other non-zero exit is a harness error.
    const benchRed = (r) => {
        const m = /^cells=(\d+) red=(\d+) /m.exec(r.stdout || "");
        if (r.status === 1 && m && +m[2] > 0) return true;
        if (r.status === 0 && m) return `run_bench GREEN: ${m[0]}`;
        throw new HarnessError(`run_bench.py crashed (exit ${r.status}, no verdict line): ${(r.stdout || "").slice(-400)}`);
    };
    control("V5-a", "route every fast entry through the generic twin → V5 RED", () => {
        const rt = runtimeCopy([["src/runtime.js", /export function (py\w+)\$(\d)\(([^)]*)\) \{\n/g, "export function $1$$$2($3) {\n    return $1($3);\n"]]);
        return benchRed(bench(rt));
    });
    control("V5-b", "remove the forward arm (__pyMethMiss*) → forward-arm cells RED", () => {
        const rt = runtimeCopy([
            ["src/runtime.js", "    const k = __pyMethKind(r, name);\n    return k === \"other\" || k === \"fwd\" ? k : null;", "    return null;"],
        ]);
        return benchRed(bench(rt));
    });
    control("V5-c", "brand at creation again (U-1b reverted in the runtime allocators) → creation/copy cells RED", () => {
        const rt = runtimeCopy([
            ["src/runtime.js", "export function __pyNewDict() {\n    return {};\n}", "export function __pyNewDict() {\n    return __pyDictBrand({});\n}"],
            ["src/runtime.js", "    const out = { ...d };\n", "    const out = __pyDictBrand({ ...d });\n"],
        ]);
        return benchRed(bench(rt));
    });
}

for (const r of results) console.log(`${r.ok ? "RED-as-required" : "CONTROL FAILED "} ${r.id}: ${r.desc} — ${r.why}`);
const bad = results.filter((r) => !r.ok);
console.log(`[controls] ${results.length - bad.length}/${results.length} controls went RED`);
process.exit(bad.length ? 1 : 0);
