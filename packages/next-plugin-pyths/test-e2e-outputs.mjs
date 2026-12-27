// End-to-end guard for security findings #2 / #6 in the Next.js loader —
// drives the REAL `pyths` compiler through the loader and asserts that nothing
// beside the user's source is created, overwritten, or deleted.
//
// Before the fix the loader let the CLI write `<stem>.js` / `.js.map` /
// `<stem>.d.ts` beside the SOURCE and then unlinked them "if they exist" in a
// `finally` block, deleting hand-written project files of the same stem (#6);
// the `.d.ps.ts` sibling was written with a bare `writeFileSync`, following
// symlinks and clobbering unmarked files (#2).
//
// Requires a `pyths` binary (repo `target/release/pyths[.exe]` or PYTHS_BIN).
//
// Run with: node --test test-e2e-outputs.mjs
import { test } from "node:test";
import assert from "node:assert";
import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { isDeepStrictEqual } from "node:util";
import pythsLoader, { raw as rawFlag, splitDirectivePrologue, wrapWithRefreshShim } from "./loader.js";
import withPyths from "./index.js";
import { GENERATED_MARKER, resolvePythsCommand } from "./pyths-safe.js";

const here = dirname(fileURLToPath(import.meta.url));
const repoRoot = resolve(here, "..", "..");

function findCompiler() {
    for (const rel of ["target/release/pyths.exe", "target/release/pyths",
                       "target/debug/pyths.exe", "target/debug/pyths"]) {
        const p = join(repoRoot, rel);
        if (existsSync(p)) return resolvePythsCommand({ pythsBin: p });
    }
    try {
        return resolvePythsCommand({});
    } catch {
        return null;
    }
}

const CMD = findCompiler();
const SOURCE = "def add(a: int, b: int) -> int:\n    return a + b\n";

function project(tag) {
    const d = mkdtempSync(join(tmpdir(), `pyths-next-e2e-${tag}-`));
    writeFileSync(join(d, "Counter.ps"), SOURCE);
    return d;
}

/** Minimal webpack-loader context, enough to drive `pythsLoader`. */
function runLoader(dir, { emitDts = true, ...extra } = {}) {
    const result = { code: null, map: null, error: null };
    const ctx = {
        mode: "production",
        hot: false,
        resourcePath: join(dir, "Counter.ps"),
        getOptions: () => ({
            pythsBin: CMD.command,
            pythsPrefixArgs: CMD.prefixArgs,
            reactRefresh: false,
            emitDts,
            ...extra,
        }),
        callback: (err, code, map) => {
            result.error = err;
            result.code = code;
            result.map = map;
        },
        emitError: (err) => { result.error = err; },
    };
    const ret = pythsLoader.call(ctx, SOURCE);
    if ((typeof ret === "string" || Buffer.isBuffer(ret)) && result.code === null) result.code = ret;
    return result;
}

test("#6 a hand-written same-stem .js / .js.map / .d.ts survives a loader run", (t) => {
    if (!CMD) { t.skip("no pyths binary available"); return; }
    const d = project("keep");
    try {
        const handJs = "export const mine = 1; // hand-written, NOT generated\n";
        const handMap = '{"version":3,"sources":["mine"],"mappings":""}';
        const handDts = "export declare const mine: number; // hand-written\n";
        writeFileSync(join(d, "Counter.js"), handJs);
        writeFileSync(join(d, "Counter.js.map"), handMap);
        writeFileSync(join(d, "Counter.d.ts"), handDts);

        for (const [target, compiled] of [["js", /function add/], ["auto", /pyths-glue/]]) {
            const r = runLoader(d, { target });
            assert.equal(r.error, null, `loader errored: ${r.error && r.error.message}`);
            assert.match(r.code, compiled, `the compile itself must still succeed (target ${target})`);
        }

        assert.equal(readFileSync(join(d, "Counter.js"), "utf-8"), handJs);
        assert.equal(readFileSync(join(d, "Counter.js.map"), "utf-8"), handMap);
        assert.equal(readFileSync(join(d, "Counter.d.ts"), "utf-8"), handDts);
    } finally {
        rmSync(d, { recursive: true, force: true });
    }
});

test("#6 a clean loader run leaves no transient artifacts beside the source", (t) => {
    if (!CMD) { t.skip("no pyths binary available"); return; }
    const d = project("clean");
    try {
        const r = runLoader(d);
        assert.equal(r.error, null);
        const left = readdirSync(d).sort();
        assert.deepEqual(left, ["Counter.d.ps.ts", "Counter.ps"], `left behind: ${left}`);
        assert.ok(readFileSync(join(d, "Counter.d.ps.ts"), "utf-8").includes(GENERATED_MARKER));
    } finally {
        rmSync(d, { recursive: true, force: true });
    }
});

test("#2 a hand-written .d.ps.ts is never overwritten by the loader", (t) => {
    if (!CMD) { t.skip("no pyths binary available"); return; }
    const d = project("decl");
    try {
        const hand = "export declare const mine: number; // hand-written\n";
        writeFileSync(join(d, "Counter.d.ps.ts"), hand);
        for (const [target, compiled] of [["js", /function add/], ["auto", /pyths-glue/]]) {
            const r = runLoader(d, { target });
            assert.equal(r.error, null, `the build must still succeed (target ${target})`);
            assert.match(r.code, compiled);
        }
        assert.equal(readFileSync(join(d, "Counter.d.ps.ts"), "utf-8"), hand);
    } finally {
        rmSync(d, { recursive: true, force: true });
    }
});

test("the loader still returns a usable source map", (t) => {
    if (!CMD) { t.skip("no pyths binary available"); return; }
    const d = project("map");
    try {
        const r = runLoader(d, { emitDts: false });
        assert.equal(r.error, null);
        assert.ok(r.map, "a source map must be produced");
        assert.deepEqual(r.map.sources, ["Counter.ps"]);
        assert.ok(
            Array.isArray(r.map.sourcesContent) && r.map.sourcesContent[0].includes("def add"),
        );
        assert.deepEqual(readdirSync(d), ["Counter.ps"], "emitDts:false writes nothing");
    } finally {
        rmSync(d, { recursive: true, force: true });
    }
});

// ---------------------------------------------------------------------------
// #444: the WASM sidecars of a kernel module travel through webpack / Turbopack
// ---------------------------------------------------------------------------
const WASM_MAGIC = Buffer.from([0x00, 0x61, 0x73, 0x6d]);

function compilerBytes(d) {
    const out = join(d, "ref");
    execFileSync(CMD.command, [...(CMD.prefixArgs || []), "compile", join(d, "Counter.ps"), "-o", join(out, "Counter.js"),
        "--quiet"]);
    return readFileSync(join(out, "Counter.wasm"));
}

test("#444 the module imports its glue as a module of the same file; target js does not", (t) => {
    if (!CMD) { t.skip("no pyths binary available"); return; }
    const d = project("glue-import");
    try {
        const r = runLoader(d, { emitDts: false });
        assert.equal(r.error, null);
        assert.match(r.code, /from "\.\/Counter\.ps\?pyths-glue"/);
        assert.ok(r.map, "the mapped module keeps its source map");
        const js = runLoader(d, { emitDts: false, target: "js" });  // control
        assert.doesNotMatch(js.code, /pyths-glue|glue\.js/);
        assert.match(js.code, /function add/);
        assert.deepEqual(readdirSync(d), ["Counter.ps"]);
    } finally {
        rmSync(d, { recursive: true, force: true });
    }
});

test("#444 the client glue references the .wasm asset; the bytes are the compiler's", (t) => {
    if (!CMD) { t.skip("no pyths binary available"); return; }
    const d = project("glue-client");
    try {
        const glue = runLoader(d, { emitDts: false, sidecar: "glue" });
        assert.equal(glue.error, null);
        assert.match(glue.code, /\(new URL\("\.\/Counter\.ps\?pyths-wasm", import\.meta\.url\)\)\.href/);
        assert.doesNotMatch(glue.code, /\.\/Counter\.wasm/);
        assert.match(glue.code, /import\(\/\* webpackIgnore: true \*\/ \/\* turbopackIgnore: true \*\/ \/\* @vite-ignore \*\/ 'node:url'\)/);
        const wasm = runLoader(d, { emitDts: false, sidecar: "wasm" });
        assert.equal(wasm.error, null);
        assert.ok(Buffer.isBuffer(wasm.code) && wasm.code.subarray(0, 4).equals(WASM_MAGIC));
        assert.ok(wasm.code.equals(compilerBytes(d)), "the asset is the compiler's bytes");
        assert.equal(rawFlag, true, "the loader runs raw (the asset rule returns bytes)");
    } finally {
        rmSync(d, { recursive: true, force: true });
    }
});

test("#444 the server glue carries the bytes inline and runs in Node", async (t) => {
    if (!CMD) { t.skip("no pyths binary available"); return; }
    const d = project("glue-server");
    try {
        const glue = runLoader(d, { emitDts: false, sidecar: "glue", inlineWasm: true });
        assert.equal(glue.error, null);
        const m = glue.code.match(/new URL\("data:application\/wasm;base64,([A-Za-z0-9+/=]+)"\)/);
        assert.ok(m, glue.code.slice(0, 300));
        assert.ok(Buffer.from(m[1], "base64").equals(compilerBytes(d)));
        // run it: the glue's Node branch decodes the inline bytes
        mkdirSync(join(d, "node_modules"));
        symlinkSync(join(repoRoot, "runtime"), join(d, "node_modules", "pyths-runtime"));
        writeFileSync(join(d, "glue.mjs"), glue.code);
        const mod = await import(pathToFileURL(join(d, "glue.mjs")).href);
        assert.equal(mod.__pyx$add(2, 3), 5);
    } finally {
        rmSync(d, { recursive: true, force: true });
    }
});

test("#444 a module that routes nothing to WASM has no glue to give (loud)", (t) => {
    if (!CMD) { t.skip("no pyths binary available"); return; }
    const d = project("no-glue");
    try {
        const r = runLoader(d, { emitDts: false, sidecar: "glue", target: "js" });
        assert.ok(r.error && /no WASM glue/.test(r.error.message), String(r.error));
    } finally {
        rmSync(d, { recursive: true, force: true });
    }
});

test("#444 the config routes both sidecar queries on webpack (client and server) and Turbopack", (t) => {
    if (!CMD) { t.skip("no pyths binary available"); return; }
    const cfg = withPyths({}, { pythsBin: CMD.command });
    const tp = cfg.turbopack.rules["*.ps"];
    assert.ok(Array.isArray(tp) && tp.length === 4);
    const q = (s) => tp.filter((r) => JSON.stringify(r.condition, (k, v) => (v instanceof RegExp ? String(v) : v)).includes(s));
    assert.equal(q("pyths-wasm").filter((r) => r.type === "asset" && r.as === "*.wasm").length, 1);
    const glues = tp.filter((r) => r.loaders[0].options.sidecar === "glue");
    assert.deepEqual(glues.map((r) => Boolean(r.loaders[0].options.inlineWasm)).sort(), [false, true]);
    assert.equal(tp.filter((r) => !r.loaders[0].options.sidecar).length, 1);
    for (const isServer of [false, true]) {
        const rules = cfg.webpack({ resolve: { extensions: [] }, module: { rules: [] } }, { isServer }).module.rules;
        const glue = rules.find((r) => String(r.resourceQuery).includes("pyths-glue"));
        assert.equal(Boolean(glue.use[0].options.inlineWasm), isServer);
        const wasm = rules.find((r) => String(r.resourceQuery).includes("pyths-wasm"));
        assert.equal(wasm.type, "asset/resource");
        assert.match(wasm.generator.filename, /\.wasm$/);
        const main = rules.find((r) => r.resourceQuery && r.resourceQuery.not);
        assert.ok(main.resourceQuery.not[0].test("?pyths-glue") && !main.resourceQuery.not[0].test(""));
    }
    assert.throws(() => withPyths({}, { pythsBin: CMD.command, target: "wasm" }), /must be "auto" or "js"/);
});

/** Drive the loader over `file` with the compiler `cmd`; `{ ret, code, error }`. */
function loadWith(cmd, file, extra = {}) {
    const result = { code: null, error: null };
    const ctx = {
        mode: "production", hot: false, resourcePath: file,
        getOptions: () => ({ pythsBin: cmd.command, pythsPrefixArgs: cmd.prefixArgs || [], reactRefresh: false, emitDts: false, ...extra }),
        callback: (err, code) => { result.error = err; result.code = code; },
        emitError: (err) => { result.error = err; },
    };
    result.ret = pythsLoader.call(ctx, "");
    return result;
}

/**
 * A stand-in compiler whose record (`--emit-deps`) is written for OTHER bytes than it writes: `foreign` (another
 * module whose glue literal sits at the same offset, so every span still agrees), `stale` (this module before a
 * byte outside every span changed), `foreign-glue` (the glue's digest is another glue's), `good` (the control).
 * `both` also writes a glue and the bytes; `failWithMap` fails the source-map compile so the loader takes its
 * fallback compile, whose plain module's record is foreign unless `good`.
 */
function foreignStandIn(d, { record, both = false, failWithMap = false }) {
    const fake = join(d, `fake-${record}-${both}-${failWithMap}.mjs`);
    writeFileSync(fake, `import { writeFileSync } from "node:fs";
import { createHash } from "node:crypto";
const sha = (t) => createHash("sha256").update(t, "utf8").digest("hex");
const R = ${JSON.stringify(record)};
const a = process.argv; const out = a[a.indexOf("-o") + 1];
if (${failWithMap} && a.includes("--sourcemap")) process.exit(1);
if (${failWithMap}) {
    const fb = "export const fallback = 1;\\n";
    writeFileSync(out, fb);
    writeFileSync(out + ".deps.json", JSON.stringify({ format: "pyths-deps/2",
        module: { sha256: sha(R === "good" ? fb : "export const fallback = 2;\\n"), declarations: [] }, glue: null }));
    process.exit(0);
}
const js = ${both} ? 'import { k } from "./Counter.glue.js";\\nexport { k };\\n' : 'import { k } from "./Sib";\\nexport { k };\\n';
const lit = js.slice(js.indexOf('"'), js.indexOf('"', js.indexOf('"') + 1) + 1);
writeFileSync(out, js);
const described = R === "foreign" ? js.replace("import { k } from", "const k0        =") : R === "stale" ? js.replace("export { k };", "export { k};") : js;
let glue = null;
if (${both}) {
    const url = "new URL('./Counter.wasm', import.meta.url)", read = "await readFile(fileURLToPath(url))";
    const g = "const url = " + url + ";\\nconst f = await import('node:fs/promises');\\nconst u = await import('node:url');\\nconst b = " + read + ";\\n";
    writeFileSync(out.replace(/\\.js$/, ".glue.js"), g);
    writeFileSync(out.replace(/\\.js$/, ".wasm"), "x");
    const site = (t) => ({ start: g.indexOf(t), end: g.indexOf(t) + t.length });
    glue = { file: "Counter.glue.js", sha256: sha(R === "foreign-glue" ? g + "// another glue\\n" : g), wasmUrl: { ...site(url), text: url },
        nodeRead: { ...site(read), text: read },
        nodeImports: ["node:fs/promises", "node:url"].map((spec) => ({ spec, literal: "'" + spec + "'", ...site("'" + spec + "'") })) };
}
writeFileSync(out + ".deps.json", JSON.stringify({ format: "pyths-deps/2", module: { sha256: sha(described),
    declarations: [{ kind: "import", spec: JSON.parse(lit), literal: lit, start: js.indexOf(lit), end: js.indexOf(lit) + lit.length }] }, glue }));
`);
    return { command: process.execPath, prefixArgs: [fake] };
}

test("#444 a record written for other bytes is refused on every Next path (webpack / Turbopack loader: module, glue, fallback)", () => {
    const d = project("foreign");
    try {
        const file = join(d, "Counter.ps");
        writeFileSync(join(d, "Sib.ps"), "");
        const DIFFERENT = /dependency record was written for a different (module|glue)/;
        let rows = 0;
        let n = 0;
        // a fresh source per load: the compile memo is keyed on the source bytes
        const load = (cmd, extra) => { writeFileSync(file, SOURCE + `# ${n++}\n`); return loadWith(cmd, file, extra); };
        for (const [record, both] of [["foreign", false], ["stale", false], ["foreign", true], ["stale", true], ["foreign-glue", true]]) {
            const cmd = foreignStandIn(d, { record, both });
            for (const mode of [{}, { reactRefresh: true }]) {  // production / dev (the Refresh shim)
                const r = load(cmd, mode);
                assert.equal(r.code, null, `${record} ${both}: nothing is returned`);
                assert.equal(r.ret, "");
                assert.match(String(r.error && r.error.message), DIFFERENT, `${record} ${both} module`);
                rows++;
            }
            if (both) {
                for (const inlineWasm of [false, true]) {  // client / server glue (webpack and Turbopack rules)
                    const g = load(cmd, { sidecar: "glue", inlineWasm });
                    assert.equal(g.ret, "");
                    assert.match(String(g.error && g.error.message), DIFFERENT, `${record} glue inlineWasm=${inlineWasm}`);
                    rows++;
                }
            }
        }
        // the fallback compile (taken when the source-map compile fails) reads its own record the same way
        const f = load(foreignStandIn(d, { record: "foreign", failWithMap: true }), {});
        assert.equal(f.ret, "");
        assert.match(String(f.error && f.error.message), DIFFERENT, "fallback");
        // controls: the record written for the bytes in hand is accepted on each path
        const ok = load(foreignStandIn(d, { record: "good" }), {});
        assert.equal(ok.error, null, String(ok.error));
        assert.match(ok.code, /from "\.\/Sib\.ps"/);
        const okGlue = load(foreignStandIn(d, { record: "good", both: true }), { sidecar: "glue" });
        assert.match(okGlue.ret, /\(new URL\("\.\/Counter\.ps\?pyths-wasm", import\.meta\.url\)\)\.href/);
        assert.equal(load(foreignStandIn(d, { record: "good", failWithMap: true }), {}).ret, "export const fallback = 1;\n");
        assert.equal(rows, 16);
    } finally {
        rmSync(d, { recursive: true, force: true });
    }
});

test("#444 the fallback compile never masks a refused output, and never uses a module without its record", () => {
    const d = project("mask");
    try {
        // a stand-in compiler: `-o` gets a .js importing a glue that is not emitted (recorded as `--emit-deps`
        // asks, unless PYTHS_FAKE_NO_RECORD); --stdout would print a plain module
        const fake = join(d, "fake-pyths.mjs");
        writeFileSync(fake, `import { writeFileSync } from "node:fs";
import { createHash } from "node:crypto";
const sha = (t) => createHash("sha256").update(t, "utf8").digest("hex");
const a = process.argv; const i = a.indexOf("-o");
if (i < 0) { process.stdout.write("export const fallback = 1;\\n"); process.exit(0); }
if (process.env.PYTHS_FAKE_FAIL_ALWAYS) { process.stderr.write("cannot compile\\n"); process.exit(1); }
if (process.env.PYTHS_FAKE_FAIL_WITH_MAP && a.includes("--sourcemap")) process.exit(1);
if ((process.env.PYTHS_FAKE_FALLBACK_OK || process.env.PYTHS_FAKE_FAIL_WITH_MAP) && !a.includes("--sourcemap")) {
    writeFileSync(a[i + 1], "export const fallback = 1;\\n");
    writeFileSync(a[i + 1] + ".deps.json", JSON.stringify({ format: "pyths-deps/2", module: { sha256: sha("export const fallback = 1;\\n"), declarations: [] }, glue: null }));
    process.exit(0);
}
const js = 'import { k } from "./Counter.glue.js";\\nexport { k };\\n', lit = '"./Counter.glue.js"';
writeFileSync(a[i + 1], js);
if (a.includes("--emit-deps") && !process.env.PYTHS_FAKE_NO_RECORD) writeFileSync(a[i + 1] + ".deps.json", JSON.stringify({ format: "pyths-deps/2",
    module: { sha256: sha(js), declarations: [{ kind: "import", spec: "./Counter.glue.js", literal: lit, start: js.indexOf(lit), end: js.indexOf(lit) + lit.length }] }, glue: null }));
`);
        const cmd = { command: process.execPath, prefixArgs: [fake] };
        const r = loadWith(cmd, join(d, "Counter.ps"));
        assert.equal(r.ret, "");
        assert.equal(r.code, null);
        assert.match(String(r.error && r.error.message), /sidecars do not match/);
        for (const [env, want] of [["PYTHS_FAKE_FAIL_WITH_MAP", null], ["PYTHS_FAKE_FALLBACK_OK", /sidecars do not match/]]) {
            process.env[env] = "1";
            try {
                const f = loadWith(cmd, join(d, "Counter.ps"));
                if (want === null) {  // control: a failed compile falls back to the plain private compile
                    assert.equal(f.error, null, String(f.error));
                    assert.equal(f.ret, "export const fallback = 1;\n");
                } else {  // a refused output is never retried
                    assert.equal(f.ret, "");
                    assert.match(String(f.error && f.error.message), want);
                }
            } finally {
                delete process.env[env];
            }
        }
        process.env.PYTHS_FAKE_FAIL_ALWAYS = "1";
        writeFileSync(join(d, "Counter.ps"), SOURCE + "# another source: not the memoized compile above\n");
        try {  // both compiles fail: the first failure is reported, nothing is returned
            const f = loadWith(cmd, join(d, "Counter.ps"));
            assert.equal(f.ret, "");
            assert.match(String(f.error && f.error.message), /PythScribe compilation failed .*\n.*cannot compile/s);
        } finally {
            delete process.env.PYTHS_FAKE_FAIL_ALWAYS;
        }
        process.env.PYTHS_FAKE_NO_RECORD = "1";
        try {
            const n = loadWith(cmd, join(d, "Counter.ps"));
            assert.equal(n.ret, "");
            assert.equal(n.code, null, "the --stdout text is never used");
            assert.match(String(n.error && n.error.message), /dependency record was not written/);
        } finally {
            delete process.env.PYTHS_FAKE_NO_RECORD;
        }
    } finally {
        rmSync(d, { recursive: true, force: true });
    }
});

test("#444 the loader moves only the recorded declaration beside import-looking data (real compiler)", (t) => {
    if (!CMD) { t.skip("no pyths binary available"); return; }
    const d = mkdtempSync(join(tmpdir(), "pyths-next-e2e-rel-"));
    try {
        writeFileSync(join(d, "syntactic_boundary.ps"), "thing = 1\n");
        const witness = 'if (true) /export * from \\".\\\\/syntactic_boundary\\"/.test(\\"\\"); const of=4; const x=of / 2;';
        writeFileSync(join(d, "Lbl.ps"), "from .syntactic_boundary import thing\n\n" +
            `def label() -> str:\n    return "${witness}"\n\n` +
            "def kern(a: int, b: int) -> int:\n    return a * b + 1\n");
        for (const target of ["auto", "js"]) {
            const r = loadWith(CMD, join(d, "Lbl.ps"), target === "js" ? { target } : {});
            assert.equal(r.error, null, String(r.error));
            assert.equal(r.code.split('from "./syntactic_boundary.ps"').length - 1, 1, r.code);
            assert.ok(r.code.includes("/export * from"), "the data spelling is kept");
            assert.equal(r.code.split("syntactic_boundary.ps").length - 1, 1, "only the declaration names the sibling");
            assert.equal(r.code.includes("?pyths-glue"), target === "auto", target);
        }
    } finally {
        rmSync(d, { recursive: true, force: true });
    }
});

// Next's own Turbopack check on a loader item (`next/dist/build/swc/index.js`): the item must equal its JSON round-trip.
const turbopackSerializable = (item) => isDeepStrictEqual(item, JSON.parse(JSON.stringify(item)));

test("every Turbopack loader item survives Next's serializability check, with and without options", (t) => {
    if (!CMD) { t.skip("no pyths binary available"); return; }
    // control: the check is RED on an option left undefined (the shape the default config used to carry)
    assert.equal(turbopackSerializable({ loader: "x", options: { emitDts: undefined } }), false);
    for (const opts of [{}, { emitDts: false }, { emitDts: true }, { target: "js" }]) {
        const cfg = withPyths({}, { pythsBin: CMD.command, ...opts });
        for (const glob of ["*.ps", "*.psc"]) {
            for (const rule of cfg.turbopack.rules[glob]) {
                for (const item of rule.loaders) {
                    assert.ok(turbopackSerializable(item), `${glob} ${JSON.stringify(opts)}: ${JSON.stringify(item.options)}`);
                }
            }
        }
        const main = cfg.turbopack.rules["*.ps"].find((r) => !r.loaders[0].options.sidecar).loaders[0].options;
        assert.equal(main.emitDts, opts.emitDts ?? true);  // the loader's own default, made explicit
    }
});

test("the dev Refresh shim keeps a client module's directive prologue first", () => {
    const keepsUseClient = (code) => splitDirectivePrologue(code)[0].includes('"use client"');
    const compiled = '"use client";\nimport { x } from "pyths-runtime";\nexport function Home() { return x; }\n';
    // control: the prelude placed above the directive (the old order) loses it
    assert.equal(keepsUseClient("/*pyths-refresh-prelude*/\nimport R from \"r\";\n" + compiled), false);
    const wrapped = wrapWithRefreshShim(compiled, "/app/page.ps");
    assert.ok(keepsUseClient(wrapped), wrapped.slice(0, 120));
    assert.ok(wrapped.includes("/*pyths-refresh-prelude*/") && wrapped.includes("export function Home()"));
    assert.equal(wrapWithRefreshShim(wrapped, "/app/page.ps"), wrapped);  // idempotent
    assert.equal(wrapped.split('"use client"').length, 2);  // the directive is moved, not copied
    // several directives, single quotes, no semicolon; and a module with none is wrapped as before
    const multi = "'use client'\n\"use strict\";\nconst a = 1;\n";
    assert.deepEqual(splitDirectivePrologue(multi), ["'use client'\n\"use strict\";\n", "const a = 1;\n"]);
    assert.deepEqual(splitDirectivePrologue("'use client';\nconst a = 1;\n"), ["'use client';\n", "const a = 1;\n"]);
    assert.ok(wrapWithRefreshShim("const a = 1;\n", "/x.ps").startsWith("/*pyths-refresh-prelude*/"));
    // a string that is not a whole statement is not a directive
    assert.deepEqual(splitDirectivePrologue('"use client" + x;\n'), ["", '"use client" + x;\n']);
});

test("the shim keeps the directive after the compiler's leading @generated comment", () => {
    const compiled = "// @generated by PythScribe -- do not edit\n\"use client\";\nimport { x } from \"pyths-runtime\";\n";
    const [head, body] = splitDirectivePrologue(compiled);
    assert.equal(head, "// @generated by PythScribe -- do not edit\n\"use client\";\n");
    assert.ok(body.startsWith("import { x }"));
    const wrapped = wrapWithRefreshShim(compiled, "/app/page.ps");
    assert.ok(wrapped.startsWith("// @generated by PythScribe -- do not edit\n\"use client\";"), wrapped.slice(0, 120));
    // a comment-only head is not a prologue: nothing moves
    assert.deepEqual(splitDirectivePrologue("// c\nconst a = 1;\n"), ["", "// c\nconst a = 1;\n"]);
});
