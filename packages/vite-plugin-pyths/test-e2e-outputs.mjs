// End-to-end guard for security findings #2 / #6 — drives the REAL `pyths`
// compiler through the plugin's compile path and asserts that nothing beside
// the user's source is created, overwritten, or deleted.
//
// Before the fix this test failed on the first assertion: the CLI wrote
// `Counter.js` beside the source (refused, because a hand-written file was
// there) and the `finally` block then unlinked the developer's own
// `Counter.js`, `Counter.js.map` and `Counter.d.ts`.
//
// Requires a `pyths` binary: set PYTHS_BIN (the repo's
// `target/release/pyths[.exe]` is picked up automatically). Skips otherwise.
//
// Run with: node --test test-e2e-outputs.mjs
import { test } from "node:test";
import assert from "node:assert";
import { spawnSync } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { v8Requests as v8RequestsOfAll } from "./test-v8-oracle.mjs";
import pyths, { __compilePsFileForTests as compilePsFile } from "./index.js";
import {
    GENERATED_MARKER,
    compileModule,
    resolvePythsCommand,
    rewriteGlue,
    rewriteGlueImport,
    sidecarStem,
} from "./pyths-safe.js";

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
    const d = mkdtempSync(join(tmpdir(), `pyths-e2e-${tag}-`));
    writeFileSync(join(d, "Counter.ps"), SOURCE);
    return d;
}

test("#6 a hand-written same-stem .js / .js.map / .d.ts survives a compile", (t) => {
    if (!CMD) { t.skip("no pyths binary available"); return; }
    const d = project("keep");
    try {
        const handJs = "export const mine = 1; // hand-written, NOT generated\n";
        const handMap = '{"version":3,"sources":["mine"],"mappings":""}';
        const handDts = "export declare const mine: number; // hand-written\n";
        writeFileSync(join(d, "Counter.js"), handJs);
        writeFileSync(join(d, "Counter.js.map"), handMap);
        writeFileSync(join(d, "Counter.d.ts"), handDts);

        for (const [target, compiled] of [["js", /function add/], ["auto", /__pyx\$add/]]) {
            const { code } = compilePsFile(CMD, join(d, "Counter.ps"), { emitDts: true, target });
            assert.match(code, compiled, `the compile itself must still succeed (target ${target})`);
        }

        // The three pre-existing files must be byte-identical and still present.
        assert.equal(readFileSync(join(d, "Counter.js"), "utf-8"), handJs);
        assert.equal(readFileSync(join(d, "Counter.js.map"), "utf-8"), handMap);
        assert.equal(readFileSync(join(d, "Counter.d.ts"), "utf-8"), handDts);
    } finally {
        rmSync(d, { recursive: true, force: true });
    }
});

test("#6 a clean compile leaves no transient artifacts beside the source", (t) => {
    if (!CMD) { t.skip("no pyths binary available"); return; }
    const d = project("clean");
    try {
        compilePsFile(CMD, join(d, "Counter.ps"), { emitDts: true });
        const left = readdirSync(d).sort();
        // Only the source and the intentional declaration sibling.
        assert.deepEqual(left, ["Counter.d.ps.ts", "Counter.ps"], `left behind: ${left}`);
        assert.ok(
            readFileSync(join(d, "Counter.d.ps.ts"), "utf-8").includes(GENERATED_MARKER),
            "the emitted declaration must carry the generated marker",
        );
    } finally {
        rmSync(d, { recursive: true, force: true });
    }
});

test("#2 a hand-written .d.ps.ts is never overwritten by the declaration emit", (t) => {
    if (!CMD) { t.skip("no pyths binary available"); return; }
    const d = project("decl");
    try {
        const hand = "export declare const mine: number; // hand-written\n";
        writeFileSync(join(d, "Counter.d.ps.ts"), hand);
        for (const [target, compiled] of [["js", /function add/], ["auto", /__pyx\$add/]]) {
            const { code } = compilePsFile(CMD, join(d, "Counter.ps"), { emitDts: true, target });
            assert.match(code, compiled, `the build must still succeed (target ${target})`);
        }
        assert.equal(
            readFileSync(join(d, "Counter.d.ps.ts"), "utf-8"),
            hand,
            "the unmarked declaration must be left alone",
        );
    } finally {
        rmSync(d, { recursive: true, force: true });
    }
});

test("emitDts:false writes no declaration at all", (t) => {
    if (!CMD) { t.skip("no pyths binary available"); return; }
    const d = project("nodts");
    try {
        compilePsFile(CMD, join(d, "Counter.ps"), { emitDts: false });
        assert.deepEqual(readdirSync(d), ["Counter.ps"]);
    } finally {
        rmSync(d, { recursive: true, force: true });
    }
});

test("source maps still resolve back to the .ps source", (t) => {
    if (!CMD) { t.skip("no pyths binary available"); return; }
    const d = project("map");
    try {
        const { map } = compilePsFile(CMD, join(d, "Counter.ps"), { emitDts: false });
        assert.ok(map, "a source map must be produced");
        assert.deepEqual(map.sources, ["Counter.ps"], "sources must name the .ps file");
        assert.ok(map.mappings.length > 0, "mappings must be non-empty");
        assert.ok(
            Array.isArray(map.sourcesContent) && map.sourcesContent[0].includes("def add"),
            "sourcesContent must inline the original .ps text",
        );
    } finally {
        rmSync(d, { recursive: true, force: true });
    }
});

// ---------------------------------------------------------------------------
// #444: the WASM sidecars of a kernel module travel through the bundler
// ---------------------------------------------------------------------------
const WASM_MAGIC = Buffer.from([0x00, 0x61, 0x73, 0x6d]);

test("#444 auto: a kernel module's glue and .wasm come back as sidecars, nothing lands beside the source", (t) => {
    if (!CMD) { t.skip("no pyths binary available"); return; }
    const d = project("sidecars");
    try {
        const { code, map, sidecars } = compilePsFile(CMD, join(d, "Counter.ps"), { emitDts: true });
        assert.ok(sidecars, "the default target routes the kernel to WASM");
        assert.equal(sidecars.stem, "Counter");
        assert.ok(sidecars.wasm.subarray(0, 4).equals(WASM_MAGIC), "the bytes are a WASM module");
        assert.match(sidecars.glue, /new URL\('\.\/Counter\.wasm', import\.meta\.url\)/);
        // the mapped .js (both plugins compile with --sourcemap) routes through the glue
        assert.match(code, /from "\.\/Counter\.glue\.js"/);
        assert.ok(map && map.sources[0] === "Counter.ps", "the module keeps its source map");
        assert.deepEqual(readdirSync(d).sort(), ["Counter.d.ps.ts", "Counter.ps"]);
    } finally {
        rmSync(d, { recursive: true, force: true });
    }
});

test("#444 control: target js emits no sidecar and the JS twin", (t) => {
    if (!CMD) { t.skip("no pyths binary available"); return; }
    const d = project("sidecars-js");
    try {
        const { code, sidecars } = compilePsFile(CMD, join(d, "Counter.ps"), { emitDts: false, target: "js" });
        assert.equal(sidecars, null);
        assert.match(code, /function add/);
        assert.doesNotMatch(code, /glue\.js/);
    } finally {
        rmSync(d, { recursive: true, force: true });
    }
});

test("#444 a rewrite needs exactly one recorded site, else the build fails loudly", (t) => {
    if (!CMD) { t.skip("no pyths binary available"); return; }
    const d = project("sites");
    try {
        const { code, deps, sidecars } = compilePsFile(CMD, join(d, "Counter.ps"), { emitDts: false });
        // control: the unmutated output has exactly one of each
        assert.match(rewriteGlueImport(code, deps, "Counter", "./Counter.ps?pyths-glue"), /"\.\/Counter\.ps\?pyths-glue"/);
        assert.match(rewriteGlue(sidecars.glue, sidecars.glueDeps, "Counter", "X_URL"), /\(X_URL\)\.href/);
        const glueDecl = deps.declarations.filter((x) => x.spec === "./Counter.glue.js");
        assert.equal(glueDecl.length, 1);
        const without = { ...deps, declarations: deps.declarations.filter((x) => x !== glueDecl[0]) };
        assert.throws(() => rewriteGlueImport(code, without, "Counter", "q"), /exactly one import of \.\/Counter\.glue\.js/);
        assert.throws(() => rewriteGlueImport(code, { ...deps, declarations: [...deps.declarations, glueDecl[0]] }, "Counter", "q"), /found 2/);
        // a record used against text it does not describe is refused before any edit
        assert.throws(() => rewriteGlueImport(" " + code, deps, "Counter", "q"), /written for a different module/);
        assert.throws(() => rewriteGlueImport(code + " ", deps, "Counter", "q"), /written for a different module/);
        assert.throws(() => rewriteGlue(" " + sidecars.glue, sidecars.glueDeps, "Counter", "X"), /written for a different glue/);
        assert.throws(() => rewriteGlue(sidecars.glue + " ", sidecars.glueDeps, "Counter", "X"), /written for a different glue/);
        assert.throws(() => rewriteGlue(sidecars.glue, { ...sidecars.glueDeps, nodeImports: [] }, "Counter", "X"), /found 0/);
    } finally {
        rmSync(d, { recursive: true, force: true });
    }
});

/** V8's module requests of `code` (null when V8 refuses to parse it): the shared oracle. */
const v8Requests = (code) => v8RequestsOfAll([code])[0];

// #444 r2 (Codex witness: `def label() -> str: return "./Label.glue.js"` broke the build): a sidecar
// name or an import-shaped line in the module's DATA, in every Python spelling that reaches the
// compiled output, x target (js, auto) x kernel (none, one). The compile must succeed, the sidecars
// exist iff a kernel is routed under auto, and the rewrite touches only the declaration.
const DATA_FORMS = {
    string: 'def label(n: int) -> str:\n    return "./Label.glue.js"\n',
    "import-line": "def label(n: int) -> str:\n    return 'import { __pyx$label as label } from \"./Label.glue.js\";'\n",
    "f-string": 'def label(n: int) -> str:\n    return f"{n}./Label.glue.js{n}./Label.wasm"\n',
    docstring: '"""import x from \'./Label.glue.js\'"""\n\ndef label(n: int) -> str:\n    """export * from "./Label.glue.js";"""\n    return "d"\n',
    comment: '# import { k } from "./Label.glue.js";\ndef label(n: int) -> str:\n    return "c"  # new URL(\'./Label.wasm\', import.meta.url)\n',
    "multi-line": 'def label(n: int) -> str:\n    return """\nimport { __pyx$label as label } from "./Label.glue.js";\nnew URL(\'./Label.wasm\', import.meta.url)\n"""\n',
    "dynamic-import": "def label(n: int) -> str:\n    return \"import('./Label.glue.js')\"\n",
    "wasm-name": 'def label(n: int) -> str:\n    return "./Label.wasm"\n',
    // the reviewer's two JavaScript witnesses, as module data
    "regex-witness": 'def label(n: int) -> str:\n    return \'if (true) /export * from ".\\\\/syntactic_boundary"/.test("");\'\n',
    "division-witness": 'def label(n: int) -> str:\n    return "const of=4; const x=of / 2;"\n',
};
const KERNEL = "\n\ndef kern(xs: list[float]) -> float:\n    s = 0.0\n    for x in xs:\n        s += x\n    return s\n";

test("#444 r2 a sidecar name in the module's data never forges or hides a dependency (real compiler)", (t) => {
    if (!CMD) { t.skip("no pyths binary available"); return; }
    let rows = 0;
    for (const [form, src] of Object.entries(DATA_FORMS)) for (const target of ["js", "auto"]) for (const kernel of [false, true]) {
        const d = mkdtempSync(join(tmpdir(), "pyths-e2e-data-"));
        try {
            writeFileSync(join(d, "Label.ps"), src + (kernel ? KERNEL : ""));
            const { code, deps, sidecars } = compilePsFile(CMD, join(d, "Label.ps"), { emitDts: false, target });
            const tag = `${form}/${target}/${kernel ? "kernel" : "nokernel"}`;
            assert.equal(sidecars !== null, kernel && target === "auto", tag);
            // the compiler's record is exactly what V8 sees the module request
            assert.deepEqual([...new Set(deps.declarations.map((x) => x.spec))].sort(), [...new Set(v8Requests(code))].sort(), tag);
            if (sidecars) {
                const out = rewriteGlueImport(code, deps, "Label", "./Label.ps?pyths-glue");
                const i = code.indexOf('from "./Label.glue.js";\n');
                assert.ok(i > 0, tag);
                // the only change is the declaration's specifier; the data spelling stays in the output
                assert.equal(out, code.slice(0, i) + 'from "./Label.ps?pyths-glue";\n' + code.slice(i + 'from "./Label.glue.js";\n'.length), tag);
                assert.match(rewriteGlue(sidecars.glue, sidecars.glueDeps, "Label", "X_URL"), /\(X_URL\)\.href/, tag);
                assert.deepEqual(v8Requests(out).sort(), v8Requests(code).map((x) => (x === "./Label.glue.js" ? "./Label.ps?pyths-glue" : x)).sort(), tag);
            }
            rows++;
        } finally {
            rmSync(d, { recursive: true, force: true });
        }
    }
    assert.equal(rows, Object.keys(DATA_FORMS).length * 4);
});

/**
 * A stand-in compiler (a Node program): `-o` gets `js`, and, as `--emit-deps` asks, the record of its one
 * glue declaration (`record: "none"` writes none, `"shifted"` an off-by-one span, `"foreign"` the record of
 * ANOTHER module whose glue literal sits at the same offset (every span still agrees with the file),
 * `"stale"` the record of this module before a byte outside every span changed, `"foreign-glue"` a glue
 * digest of another glue); with `both` also a glue whose three loader sites are recorded, and the bytes.
 * `--stdout` prints a plain module.
 */
function standIn(d, { both = false, record = "good", fallbackOk = false, failWithMap = false } = {}) {
    const fake = join(d, "fake-pyths.mjs");
    writeFileSync(fake, `import { writeFileSync } from "node:fs";
import { createHash } from "node:crypto";
const sha = (t) => createHash("sha256").update(t, "utf8").digest("hex");
const a = process.argv; const i = a.indexOf("-o");
if (i < 0) { process.stdout.write("export const fallback = 1;\\n"); process.exit(0); }
const out = a[i + 1];
if (${failWithMap} && a.includes("--sourcemap")) { process.stderr.write("no source maps here\\n"); process.exit(1); }
if ((${fallbackOk} || ${failWithMap}) && !a.includes("--sourcemap")) {
    writeFileSync(out, "export const fallback = 1;\\n");
    const fb = "export const fallback = 1;\\n", other = ${JSON.stringify(record)} === "good" ? fb : "export const fallback = 2;\\n";
    if (a.includes("--emit-deps")) writeFileSync(out + ".deps.json", JSON.stringify({ format: "pyths-deps/2", module: { sha256: sha(other), declarations: [] }, glue: null }));
    process.exit(0);
}
const js = 'import { k } from "./Counter.glue.js";\\nexport { k };\\n';
writeFileSync(out, js);
const lit = '"./Counter.glue.js"'; const s = js.indexOf(lit) + (${JSON.stringify(record)} === "shifted" ? 1 : 0);
let glue = null, glueText = null;
if (${both}) {
    const url = "new URL('./Counter.wasm', import.meta.url)", read = "await readFile(fileURLToPath(url))";
    const g = "const url = " + url + ";\\nconst f = await import('node:fs/promises');\\nconst u = await import('node:url');\\nconst b = " + read + ";\\n";
    writeFileSync(out.replace(/\\.js$/, ".glue.js"), g);
    glueText = g;
    writeFileSync(out.replace(/\\.js$/, ".wasm"), "x");
    const site = (t) => ({ start: g.indexOf(t), end: g.indexOf(t) + t.length });
    glue = { file: "Counter.glue.js", wasmUrl: { ...site(url), text: url }, nodeRead: { ...site(read), text: read },
        nodeImports: ["node:fs/promises", "node:url"].map((spec) => ({ spec, literal: "'" + spec + "'", ...site("'" + spec + "'") })) };
}
const R = ${JSON.stringify(record)};
// the text the record is written for: this module, or (foreign / stale) another with the literal at the same offset
const described = R === "foreign" ? js.replace("import { k } from", "const k0        =").replace("export { k };", "export {k0};")
    : R === "stale" ? js.replace("export { k };", "export { k};") : js;
if (glue) glue.sha256 = sha(R === "foreign-glue" ? glueText + "// another glue\\n" : glueText);
if (a.includes("--emit-deps") && R !== "none") writeFileSync(out + ".deps.json", JSON.stringify({ format: "pyths-deps/2",
    module: { sha256: sha(described), declarations: [{ kind: "import", spec: "./Counter.glue.js", literal: lit, start: s, end: s + lit.length }] }, glue }));
`);
    return { command: process.execPath, prefixArgs: [fake] };
}

test("#444 a record written for other bytes is refused on every Vite path (dev / build transform, glue load, the fallback compile)", () => {
    const d = project("foreign");
    try {
        const id = join(d, "Counter.ps");
        const DIFFERENT = /dependency record was written for a different (module|glue)/;
        let rows = 0;
        for (const [record, both] of [["foreign", false], ["stale", false], ["foreign", true], ["stale", true], ["foreign-glue", true]]) {
            const tag = `${record}${both ? " (with sidecars)" : ""}`;
            // a fresh source per row: the compile memo is keyed on the source bytes
            writeFileSync(id, SOURCE + `# ${tag}\n`);
            const cmd = standIn(d, { both, record });
            assert.throws(() => compileModule(cmd, id, ["--sourcemap"]), DIFFERENT, tag);
            for (const command of ["serve", "build"]) {
                const p = pyths({ pythsBin: cmd.prefixArgs[0], emitDts: false });
                p.configResolved({ command, root: tmpdir(), base: "/", cacheDir: mkdtempSync(join(tmpdir(), "pyths-cache-")) });
                const ctx = { error: (m) => { throw new Error(m); }, emitFile: () => "REF" };
                assert.throws(() => p.transform.call(ctx, readFileSync(id, "utf-8"), id), DIFFERENT, `${tag} ${command} transform`);
                if (both) assert.throws(() => p.load.call(ctx, id + "?pyths-glue", {}), DIFFERENT, `${tag} ${command} glue load`);
                rows += both ? 2 : 1;
            }
        }
        // the fallback compile (no source map) reads its own record: a foreign one is refused there too
        writeFileSync(id, SOURCE + "# fallback\n");
        assert.throws(() => compilePsFile(standIn(d, { failWithMap: true, record: "foreign" }), id, { emitDts: false }), DIFFERENT);
        // control: the same paths accept the record written for the bytes in hand
        writeFileSync(id, SOURCE + "# control\n");
        assert.equal(compileModule(standIn(d, { both: true }), id, ["--sourcemap"]).sidecars.stem, "Counter");
        writeFileSync(id, SOURCE + "# fallback control\n");
        assert.equal(compilePsFile(standIn(d, { failWithMap: true }), id, { emitDts: false }).code, "export const fallback = 1;\n");
        assert.equal(rows, 16);
    } finally {
        rmSync(d, { recursive: true, force: true });
    }
});

test("#444 a compiler output with a half-emitted pair is refused", (t) => {
    const d = project("half");
    try {
        // a stand-in compiler: writes a .js that imports a glue it never emits
        const cmd = standIn(d);
        assert.throws(() => compileModule(cmd, join(d, "Counter.ps"), ["--sourcemap"]), /sidecars do not match/);
        // control: the complete pair, with its record, is accepted
        const r = compileModule(standIn(d, { both: true }), join(d, "Counter.ps"), ["--sourcemap", "both"]);
        assert.equal(r.sidecars.stem, "Counter");
        assert.match(rewriteGlue(r.sidecars.glue, r.sidecars.glueDeps, "Counter", "X"), /const url = \(X\)\.href;/);
    } finally {
        rmSync(d, { recursive: true, force: true });
    }
});

function pluginFor(command) {
    const p = pyths({ pythsBin: CMD.command, emitDts: false });
    p.configResolved({ command, root: tmpdir(), base: "/sub/", cacheDir: mkdtempSync(join(tmpdir(), "pyths-cache-")) });
    return p;
}

test("#444 vite build: the glue is a module of the .ps and its .wasm an emitted asset with the compiler's bytes", (t) => {
    if (!CMD) { t.skip("no pyths binary available"); return; }
    const d = project("vbuild");
    try {
        const id = join(d, "Counter.ps");
        const p = pluginFor("build");
        const js = p.transform(readFileSync(id, "utf-8"), id).code;
        assert.match(js, /from "\.\/Counter\.ps\?pyths-glue"/);
        const glueId = p.resolveId("./Counter.ps?pyths-glue", id);
        assert.equal(glueId, id + "?pyths-glue");
        const emitted = [];
        const ctx = { emitFile: (f) => { emitted.push(f); return "REF7"; }, error: (m) => { throw new Error(m); } };
        const glue = p.load.call(ctx, glueId).code;
        assert.match(glue, /new URL\(import\.meta\.ROLLUP_FILE_URL_REF7\)/);
        assert.doesNotMatch(glue, /\.\/Counter\.wasm/);
        assert.equal(emitted.length, 1);
        assert.equal(emitted[0].type, "asset");
        assert.equal(emitted[0].name, "Counter.wasm");
        const { sidecars } = compilePsFile(CMD, id, { emitDts: false });
        assert.ok(Buffer.from(emitted[0].source).equals(sidecars.wasm), "the asset is the compiler's bytes");
        // a module with no kernel is untouched (no glue request)
        writeFileSync(join(d, "Ui.ps"), 'def label(n: int) -> str:\n    return f"n={n}"\n');
        assert.doesNotMatch(p.transform("", join(d, "Ui.ps")).code, /pyths-glue/);
    } finally {
        rmSync(d, { recursive: true, force: true });
    }
});

test("#444 vite dev: the .wasm is served as application/wasm under the base, SSR reads a cache file", async (t) => {
    if (!CMD) { t.skip("no pyths binary available"); return; }
    const d = project("vdev");
    try {
        const id = join(d, "Counter.ps");
        const p = pluginFor("serve");
        let mw;
        p.configureServer({ middlewares: { use: (f) => { mw = f; } } });
        const ctx = { emitFile: () => { throw new Error("no emitFile in dev"); }, error: (m) => { throw new Error(m); } };
        const glue = p.load.call(ctx, id + "?pyths-glue").code;
        const m = glue.match(/new URL\("(\/sub\/@pyths-wasm\/[0-9a-f]{16}\/Counter\.wasm)", import\.meta\.url\)/);
        assert.ok(m, glue.slice(0, 400));
        const { sidecars } = compilePsFile(CMD, id, { emitDts: false });
        const res = { headers: {}, setHeader(k, v) { this.headers[k] = v; }, end(b) { this.body = b; } };
        let passed = false;
        mw({ url: m[1] + "?t=1" }, res, () => { passed = true; });
        assert.equal(passed, false);
        assert.equal(res.headers["Content-Type"], "application/wasm");
        assert.ok(Buffer.from(res.body).equals(sidecars.wasm));
        mw({ url: "/sub/@pyths-wasm/0000000000000000/Nope.wasm" }, res, () => { passed = true; });
        assert.equal(passed, true, "an unknown module is not served");
        const ssr = p.load.call(ctx, id + "?pyths-glue", { ssr: true }).code;
        const f = ssr.match(/new URL\("(file:[^"]+)"\)/);
        assert.ok(f, ssr.slice(0, 400));
        assert.ok(readFileSync(new URL(f[1])).equals(sidecars.wasm));
        assert.deepEqual(readdirSync(d).sort(), ["Counter.d.ps.ts", "Counter.ps"].filter((n) => existsSync(join(d, n))));
    } finally {
        rmSync(d, { recursive: true, force: true });
    }
});

test("#444 a source name outside [A-Za-z0-9_-] compiles under a sanitized stem", (t) => {
    if (!CMD) { t.skip("no pyths binary available"); return; }
    assert.equal(sidecarStem("/p/my k.e$.ps"), "my_k_e_");
    assert.equal(sidecarStem("C:\\p\\Kern.psc"), "Kern");
    const d = mkdtempSync(join(tmpdir(), "pyths-e2e-name-"));
    try {
        const id = join(d, "my k'.ps");
        writeFileSync(id, SOURCE);
        const { code, sidecars } = compilePsFile(CMD, id, { emitDts: false });
        assert.equal(sidecars.stem, "my_k_");
        assert.match(code, /from "\.\/my_k_\.glue\.js"/);
        assert.match(sidecars.glue, /new URL\('\.\/my_k_\.wasm', import\.meta\.url\)/);
    } finally {
        rmSync(d, { recursive: true, force: true });
    }
});

test("#444 the fallback compile never masks a refused output, and never reads a module without its record", (t) => {
    const d = project("mask");
    try {
        // `-o` gets a .js importing a glue that is not emitted; --stdout would print a plain module
        assert.throws(() => compilePsFile(standIn(d), join(d, "Counter.ps"), { emitDts: false }), /sidecars do not match/);
        // a record whose span is off by one is refused, not retried
        assert.throws(() => compilePsFile(standIn(d, { both: true, record: "shifted" }), join(d, "Counter.ps"), { emitDts: false }),
            /does not match the compiled output/);
        // control: a compile that FAILS with the source map falls back to the plain private compile
        assert.equal(compilePsFile(standIn(d, { failWithMap: true }), join(d, "Counter.ps"), { emitDts: false }).code, "export const fallback = 1;\n");
        // ...but an output the plugin REFUSES is never retried, even when the plain compile would pass
        assert.throws(() => compilePsFile(standIn(d, { fallbackOk: true }), join(d, "Counter.ps"), { emitDts: false }), /sidecars do not match/);
        assert.throws(() => compilePsFile(standIn(d, { both: true, record: "shifted", fallbackOk: true }), join(d, "Counter.ps"), { emitDts: false }),
            /does not match the compiled output/);
        // a compiler that writes no record: refused on both compiles (no --stdout text is ever used)
        assert.throws(() => compilePsFile(standIn(d, { record: "none" }), join(d, "Counter.ps"), { emitDts: false }),
            /dependency record was not written/);
    } finally {
        rmSync(d, { recursive: true, force: true });
    }
});

test("#444 a relative import beside import-looking data: the record is V8's requests, the rewrite moves only it", (t) => {
    if (!CMD) { t.skip("no pyths binary available"); return; }
    const d = mkdtempSync(join(tmpdir(), "pyths-e2e-rel-"));
    try {
        writeFileSync(join(d, "syntactic_boundary.ps"), "thing = 1\n");
        writeFileSync(join(d, "Lbl.ps"), "from .syntactic_boundary import thing\nimport json\n\n" +
            "def kern(a: int, b: int) -> int:\n    return a * b + 1\n\n" +
            "def label() -> str:\n    return 'if (true) /export * from \"./x\"/.test(\"\"); import y from \"./z\";'\n");
        for (const target of ["auto", "js"]) {
            const { code, deps, sidecars } = compilePsFile(CMD, join(d, "Lbl.ps"), { emitDts: false, target });
            const v8 = v8Requests(code);
            assert.deepEqual([...deps.declarations.map((x) => x.spec)].sort(), [...v8].sort(), target);
            assert.ok(v8.includes("./syntactic_boundary") && !v8.includes("./z") && !v8.includes("./x"), JSON.stringify(v8));
            assert.equal(sidecars !== null, target === "auto");
        }
    } finally {
        rmSync(d, { recursive: true, force: true });
    }
});
