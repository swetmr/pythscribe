// #444: a compiled module's dependency facts come from the compiler's own record of the declarations
// it wrote (`pyths compile --emit-deps` -> `<stem>.js.deps.json`), never from reading the JavaScript.
//
// Rows:
//  - the record reader refuses every record that does not describe its file (format, span, literal,
//    order, glue presence, glue sites);
//  - the reviewer's two witnesses (a regular expression after `if (...)` that spells an export-from
//    beside an existing sibling; a division after the contextual keyword `of`): the plugin neither
//    rewrites nor throws, and V8 agrees the module requests nothing it did not declare;
//  - a GENERATED family of regex / division / ASI / template / comment ambiguities around
//    import-looking text, interleaved with real declarations at known spans (the generator is the
//    emitter here: it writes each declaration and records its span, as the compiler does). Every row
//    is checked against V8's own module parser (`test-v8-oracle.mjs`: `vm.SourceTextModule`'s static
//    requests, read through whichever accessor this Node has, in a child Node with
//    --experimental-vm-modules) and against the declared set, before and after the rewrite, and
//    every byte outside the declared literals is unchanged;
//  - the no-reading scan: no plugin function on the dependency path reads compiled text except at a
//    recorded span (planted reader: RED).
//
// Imported by both packages' test-safe-api.mjs (so both CI steps run it); runs standalone too.
import { test } from "node:test";
import assert from "node:assert";
import { spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { createHash } from "node:crypto";
import { v8ModuleRequests, v8Requests, v8RequestsOf } from "./test-v8-oracle.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const packagesDir = resolve(here, "..");
const COPIES = ["vite-plugin-pyths", "next-plugin-pyths"].map((p) => join(packagesDir, p, "pyths-safe.js"));
const safes = await Promise.all(COPIES.map(async (p) => [p, await import(pathToFileURL(p).href)]));
const loader = await import(pathToFileURL(join(packagesDir, "next-plugin-pyths", "loader.js")).href);

// ---- building a module the way the compiler does: text, and the record of what was declared -----------
/** SHA-256 of a text's UTF-8 bytes (the test's own, independent of the plugin's `textDigest`). */
export const sha256 = (text) => createHash("sha256").update(text, "utf8").digest("hex");
export const FORMAT = "pyths-deps/2";

/** The record the compiler writes for `code` (and `glueText`, with a glue record `glue`). */
export function recordJson(code, declarations, glue = null, glueText = null) {
    return JSON.stringify({
        format: FORMAT,
        module: { sha256: sha256(code), declarations },
        glue: glue === null ? null : { ...glue, sha256: sha256(glueText) },
    });
}

/** A module under construction: `decl` writes a declaration and records its literal's span. */
function builder() {
    let code = "";
    const declarations = [];
    return {
        text(t) { code += t; },
        decl(kind, head, spec, tail = ";\n", literal = JSON.stringify(spec)) {
            code += head;
            declarations.push({ kind, spec, literal, start: code.length, end: code.length + literal.length });
            code += literal + tail;
        },
        done() { return { code, json: recordJson(code, declarations) }; },
    };
}

const sortedSet = (xs) => [...new Set(xs)].sort();

// ---- the generated ambiguity family ------------------------------------------------------------------
// Each NOISE row is valid module code whose meaning turns on the regex/division goal (ECMA-262 §12), ASI,
// templates or comments, and which SPELLS a dependency in data. None of them declares one.
export const WITNESS_REGEX = 'if (true) /export * from ".\\/syntactic_boundary"/.test("");\n';
export const WITNESS_DIVISION = "const of=4; const x=of / 2;\n";
const NOISE = [
    WITNESS_REGEX,
    WITNESS_DIVISION,
    'while (false) /import y from "\\.\\/z"/g.exec("");\n',
    'for (;false;) /export { a } from "\\.\\/w"/;\n',
    'with0: { } /import "\\.\\/blk"/.test("");\n',
    "{}\n/import x from \"\\.\\/after_block\"/.source;\n",
    "const async = 6; const q1 = async / 2 / 3;\n",
    "const get = 8, set = 2; const q2 = get / set /* import \"./c1\" */ / 1;\n",
    "const from = 9; const q3 = from / 3;\n",
    "const as = 4; const q4 = as\n/ 2 // import x from \"./c2\"\n;\n",
    "const o1 = ({}) / 2;\n",
    "let i1 = 1; const q5 = i1++ / 2 / 1;\n",
    "const q6 = (1) / 2 / (3);\n",
    "const re1 = /\\/\\/ import \"\\.\\/c3\"/;\n",
    "const re2 = /[/]export * from \"\\.\\/c4\"[/]/;\n",
    "const re3 = /`${import \"\\.\\/c5\"}`/;\n",
    "function rf() { return /export * from \"\\.\\/c6\"/; }\n",
    "const af = () => /import \"\\.\\/c7\"/;\n",
    "const ty = typeof /import \"\\.\\/c8\"/;\n",
    "const t1 = `${\"}\"} import y from \"./t1\" ${`/`} ${/\\//.source}`;\n",
    "const t2 = `\nimport z from \"./t2\";\nexport * from './t3';\n`;\n",
    "const s1 = 'import \"./s1\"', s2 = \"export * from './s2'\";\n",
    "// import x from \"./k1\"\n",
    "/* export * from \"./k2\"; import \"./k3\" */\n",
    "/*\nimport y from \"./k4\";\n*/\n",
    "const u1 = \"é😀\" + `\u2028`; // non-ASCII before a declaration: spans are UTF-16 code units\n",
    "const im = import.meta.url; const dyn = () => import(\"./dynamic_is_not_a_declaration\");\n",
    "const obj1 = { import: \"./o1\", from: \"./o2\" };\n",
    "label1: /import \"\\.\\/lbl\"/;\n",
];
// declaration forms the compiler emits (ECMA-262 §16.2.2 / §16.2.3)
const DECLS = [
    ["import", "import { a as a_0 } from ", "./dep_a"],
    ["import", "export * from ", "./dep_b"],
    ["import", "import * as ns_0 from ", "./dep_c"],
    ["import", "export { q as q_0 } from ", "./dep_d"],
    ["import-bare", "import ", "./dep_e"],
    ["import", "import { pyStr } from ", "pyths-runtime"],
];

function rng(seed) {
    let s = seed >>> 0;
    return () => ((s = (Math.imul(s, 1664525) + 1013904223) >>> 0) / 2 ** 32);
}

/** The family: each noise row alone, then before and after every declaration form, then random mixes. */
export function ambiguityFamily(n = 400) {
    const out = [];
    const make = (parts) => {
        const b = builder();
        const specs = [];
        const used = new Set();
        for (const p of parts) {
            if (typeof p === "string") b.text(p);
            else if (!used.has(p[2])) {
                used.add(p[2]);
                b.decl(p[0], p[1], p[2]);
                specs.push(p[2]);
            }
        }
        return { ...b.done(), specs };
    };
    for (const z of NOISE) {
        out.push(make([z]));
        for (const d of DECLS) {
            out.push(make([z, d]));
            out.push(make([d, z]));
        }
    }
    const r = rng(4443);
    while (out.length < n) {
        const parts = [];
        const k = 3 + Math.floor(r() * 8);
        for (let i = 0; i < k; i++) parts.push(r() < 0.35 ? DECLS[Math.floor(r() * DECLS.length)] : NOISE[Math.floor(r() * NOISE.length)]);
        // a noise row binds names: keep each at most once so the module stays valid
        const seen = new Set();
        out.push(make(parts.filter((p) => typeof p !== "string" || (!seen.has(p) && seen.add(p)))));
    }
    return out;
}

test("the V8 oracle reads whichever accessor this Node has, and never calls an unreadable answer unparsable", () => {
    assert.deepEqual(v8ModuleRequests({ moduleRequests: [{ specifier: "a", attributes: {} }] }), ["a"]);
    assert.deepEqual(v8ModuleRequests({ dependencySpecifiers: ["b"] }), ["b"]);  // Node 22.15.0's only accessor
    assert.deepEqual(v8ModuleRequests({ moduleRequests: [{ specifier: "a" }], dependencySpecifiers: ["b"] }), ["a"]);
    assert.throws(() => v8ModuleRequests({}), /neither SourceTextModule#moduleRequests nor #dependencySpecifiers/);
    const vmThrowing = (e) => ({ SourceTextModule: function () { throw e; } });
    assert.equal(v8RequestsOf(vmThrowing(new SyntaxError("x")), ""), null, "V8 refused the text");
    assert.throws(() => v8RequestsOf(vmThrowing(new TypeError("y")), ""), /y/, "an oracle failure is not a verdict");
    assert.throws(() => v8RequestsOf({ SourceTextModule: function () { return {}; } }, ""), /neither/);
    // the real child, on this Node: the two Codex r3 rows (valid JS; one request) are verdicts, not "unparsable"
    assert.deepEqual(v8Requests(["const of=4; const x=of / 2;\n", 'import x from "x";\n', "import x from\n"]), [[], ["x"], null]);
    // a child that cannot read the answer fails loudly instead of answering
    assert.throws(() => v8Requests(["x"], join(tmpdir(), "no-such-node")), /child Node failed/);
    // ... and so does a child that starts but exits non-zero (its stderr is the reason)
    // (POSIX: /bin/false starts and exits 1; Windows has no such program at a fixed path)
    if (process.platform !== "win32") assert.throws(() => v8Requests(["x"], "/bin/false"), /child Node failed \(status 1\)/);
    // control: round 3's expression (moduleRequests only, one catch for everything) calls valid JS unparsable on a
    // Node whose module has only dependencySpecifiers (22.15.0)
    const r3 = (m) => { try { return m.moduleRequests.map((r) => r.specifier); } catch { return null; } };
    assert.equal(r3({ dependencySpecifiers: [] }), null);
});

const FAMILY = ambiguityFamily();
const V8 = v8Requests(FAMILY.map((m) => m.code));

test("every generated module parses, and V8's module requests are exactly the declared set", () => {
    assert.ok(FAMILY.length >= 400, String(FAMILY.length));
    FAMILY.forEach((m, i) => {
        assert.notEqual(V8[i], null, `V8 refuses generated row ${i}:\n${m.code}`);
        assert.deepEqual(sortedSet(V8[i]), sortedSet(m.specs), m.code);
    });
});

/** Everything outside the declared literals, in order (what a rewrite must leave byte-identical). */
function outside(code, decls) {
    const parts = [];
    let at = 0;
    for (const d of decls) {
        parts.push(code.slice(at, d.start));
        at = d.end;
    }
    parts.push(code.slice(at));
    return parts;
}

for (const [path, safe] of safes) {
    const which = path.includes("vite") ? "vite copy" : "next copy";

    test(`${which}: on every generated row the rewrite edits exactly the declared literals, and V8 agrees`, () => {
        const outs = [];
        for (const m of FAMILY) {
            const deps = safe.readDepsRecord(m.json, m.code);
            assert.deepEqual(sortedSet(deps.declarations.map((d) => d.spec)), sortedSet(m.specs));
            const out = safe.rewriteDeclarationSpecifiers(m.code, deps, (s) => (s.startsWith("./") ? `${s}.ps` : null), { bare: true });
            outs.push(out);
            // the bytes outside the declarations are the module's own
            const after = JSON.parse(m.json).module.declarations;
            let shift = 0;
            const moved = after.map((d) => {
                const lit = d.spec.startsWith("./") ? JSON.stringify(`${d.spec}.ps`) : d.literal;
                const r = { start: d.start + shift, end: d.start + shift + lit.length };
                shift += lit.length - d.literal.length;
                return r;
            });
            assert.deepEqual(outside(out, moved), outside(m.code, after), m.code);
        }
        const v8 = v8Requests(outs);
        FAMILY.forEach((m, i) => {
            assert.deepEqual(sortedSet(v8[i]), sortedSet(m.specs.map((s) => (s.startsWith("./") ? `${s}.ps` : s))), outs[i]);
        });
    });

    test(`${which}: the two witnesses are neither rewritten nor refused`, () => {
        const dir = mkdtempSync(join(tmpdir(), "pyths-witness-"));
        try {
            writeFileSync(join(dir, "syntactic_boundary.ps"), "");
            const importer = join(dir, "page.ps");
            for (const code of [WITNESS_REGEX, WITNESS_DIVISION, WITNESS_REGEX + WITNESS_DIVISION]) {
                const deps = safe.readDepsRecord(recordJson(code, []), code);
                assert.equal(loader.rewritePsImports(code, importer, deps), code);
                assert.equal(safe.importsGlue(deps, "page"), false);
            }
            // beside a real declaration of the same sibling: only the declaration moves
            const b = builder();
            b.text(WITNESS_REGEX);
            b.decl("import", "export * from ", "./syntactic_boundary");
            b.text(WITNESS_DIVISION);
            const m = b.done();
            const out = loader.rewritePsImports(m.code, importer, safe.readDepsRecord(m.json, m.code));
            assert.equal(out, m.code.replace('from "./syntactic_boundary";', 'from "./syntactic_boundary.ps";'));
            assert.ok(out.startsWith(WITNESS_REGEX) && out.endsWith(WITNESS_DIVISION));
            assert.deepEqual(v8Requests([out])[0], ["./syntactic_boundary.ps"]);
        } finally {
            rmSync(dir, { recursive: true, force: true });
        }
    });

    test(`${which}: a record that does not describe its file is refused`, () => {
        const b = builder();
        b.text("const é = 1;\n");
        b.decl("import", "import { a } from ", "./dep_a");
        b.decl("import-bare", "import ", "./dep_e");
        const m = b.done();
        const rec = JSON.parse(m.json);
        const variant = (f) => { const r = structuredClone(rec); f(r); return JSON.stringify(r); };
        const bad = [
            ["not JSON", "{", /is not JSON/],
            ["format", variant((r) => { r.format = "pyths-deps/0"; }), /has format/],
            ["the unbound round-3 format", variant((r) => { r.format = "pyths-deps/1"; delete r.module.sha256; }), /has format "pyths-deps\/1"/],
            ["no digest", variant((r) => { delete r.module.sha256; }), /names no sha256 of the module/],
            ["a digest that is not hex", variant((r) => { r.module.sha256 = r.module.sha256.toUpperCase(); }), /names no sha256 of the module/],
            ["another module's digest", variant((r) => { r.module.sha256 = sha256(m.code + " "); }), /written for a different module/],
            ["no module", variant((r) => { delete r.module; }), /describes no module/],
            ["no declarations", variant((r) => { delete r.module.declarations; }), /lists no module declarations/],
            ["kind", variant((r) => { r.module.declarations[0].kind = "export"; }), /of kind/],
            ["span off by one", variant((r) => { r.module.declarations[0].start++; r.module.declarations[0].end++; }), /does not match/],
            ["span past the end", variant((r) => { r.module.declarations[1].end = 1e9; }), /no valid span/],
            ["negative span", variant((r) => { r.module.declarations[0].start = -1; }), /no valid span/],
            ["literal spells another spec", variant((r) => { r.module.declarations[0].spec = "./dep_x"; }), /does not spell/],
            ["unordered", variant((r) => { r.module.declarations.reverse(); }), /overlapping or unordered/],
            ["glue it did not emit", variant((r) => { r.glue = { file: "m.glue.js" }; }), /did not emit/],
        ];
        for (const [what, json, re] of bad) assert.throws(() => safe.readDepsRecord(json, m.code), re, what);
        // `"./a\\b"` spells `./a\b` (one backslash); a record claiming the raw body `./a\\b` is refused, as is
        // a single-quoted literal whose body needs escaping to mean its spec
        for (const [lit, spec] of [['"./a\\\\b"', "./a\\\\b"], ["'./it\\'s'", "./it\\'s"], ["'./a\\nb'", "./a\\nb"], ['"./a\\qb"', "./aqb"]]) {
            const code = `import x from ${lit};\n`;
            const declarations = [{ kind: "import", spec, literal: lit, start: 14, end: 14 + lit.length }];
            assert.throws(() => safe.readDepsRecord(recordJson(code, declarations), code),
                /does not spell/, lit);
        }
        assert.throws(() => safe.readDepsRecord(m.json, m.code, "glue text"), /emitted one/);
        // the file changed after the record was written: a byte inserted before the first declaration
        assert.throws(() => safe.readDepsRecord(m.json, " " + m.code), /written for a different module/);
        assert.equal(safe.readDepsRecord(m.json, m.code).declarations.length, 2);
    });

    test(`${which}: a literal that needs escaping is checked through JSON, and replaced in a safe quote`, () => {
        const b = builder();
        b.decl("import", "import x from ", "./it's");
        b.decl("import", "import y from ", "./a\\b", ";\n", JSON.stringify("./a\\b"));
        b.decl("import", "import z from ", "./plain", ";\n", "'./plain'");
        const m = b.done();
        const deps = safe.readDepsRecord(m.json, m.code);
        const out = safe.rewriteDeclarationSpecifiers(m.code, deps, (s) => `${s}.ps`);
        assert.equal(out, `import x from "./it's.ps";\nimport y from "./a\\\\b.ps";\nimport z from './plain.ps';\n`);
        assert.deepEqual(v8Requests([out])[0], ["./it's.ps", "./a\\b.ps", "./plain.ps"]);
    });

    test(`${which}: only from-declarations are offered to the resolver unless bare ones are asked for`, () => {
        const b = builder();
        b.decl("import-bare", "import ", "./side");
        b.decl("import", "import x from ", "./a");
        const m = b.done();
        const deps = safe.readDepsRecord(m.json, m.code);
        const seen = [];
        safe.rewriteDeclarationSpecifiers(m.code, deps, (s) => (seen.push(s), null));
        assert.deepEqual(seen, ["./a"]);
        assert.equal(safe.rewriteDeclarationSpecifiers(m.code, deps, (s) => `${s}.js`),
            'import "./side";\nimport x from "./a.js";\n');
    });

    test(`${which}: the glue import is rewritten exactly once, with the others in the same pass`, () => {
        const b = builder();
        b.text("const s = 'import { k } from \"./Label.glue.js\"';\n");
        b.decl("import", "import { pyStr } from ", "pyths-runtime");
        b.decl("import", "export * from ", "./sib");
        b.decl("import", "import { __pyx$k as k } from ", "./Label.glue.js");
        const m = b.done();
        const deps = safe.readDepsRecord(m.json, m.code);
        assert.equal(safe.importsGlue(deps, "Label"), true);
        assert.equal(safe.importsGlue(deps, "Other"), false);
        const out = safe.rewriteGlueImport(m.code, deps, "Label", "./Label.ps?pyths-glue", (s) => (s === "./sib" ? "./sib.ps" : null));
        assert.deepEqual(v8Requests([out])[0], ["pyths-runtime", "./sib.ps", "./Label.ps?pyths-glue"]);
        assert.ok(out.startsWith("const s = 'import { k } from \"./Label.glue.js\"';\n"), out);
        assert.throws(() => safe.rewriteGlueImport(m.code, deps, "Other", "x"), /found 0/);
        // a bare (side-effect) declaration beside the glue is never offered to the resolver
        const b2 = builder();
        b2.decl("import-bare", "import ", "./side");
        b2.decl("import", "import { __pyx$k as k } from ", "./Label.glue.js");
        const m2 = b2.done();
        const seen = [];
        const out2 = safe.rewriteGlueImport(m2.code, safe.readDepsRecord(m2.json, m2.code), "Label", "./Label.ps?pyths-glue", (s) => (seen.push(s), `${s}.ps`));
        assert.deepEqual(seen, []);
        assert.ok(out2.startsWith('import "./side";\n'), out2);
    });

    test(`${which}: the glue's three loader sites are rewritten from the record, each exactly once`, () => {
        const pre = "// new URL('./Label.wasm', import.meta.url) in a comment\nconst note = \"await readFile(fileURLToPath(url))\";\n";
        const url = "new URL('./Label.wasm', import.meta.url)";
        let glue = pre + `const url = ${url};\n`;
        const wasmUrl = { start: glue.indexOf(url, pre.length), text: url };
        wasmUrl.end = wasmUrl.start + url.length;
        const nodeImports = [];
        for (const spec of ["node:fs/promises", "node:url"]) {
            glue += "const m = await import(";
            nodeImports.push({ spec, literal: `'${spec}'`, start: glue.length, end: glue.length + spec.length + 2 });
            glue += `'${spec}');\n`;
        }
        glue += "const bytes = ";
        const read = "await readFile(fileURLToPath(url))";
        const nodeRead = { start: glue.length, end: glue.length + read.length, text: read };
        glue += read + ";\n";
        const code = 'import { __pyx$k as k } from "./Label.glue.js";\n';
        const json = recordJson(code, [{ kind: "import", spec: "./Label.glue.js", literal: '"./Label.glue.js"', start: 29, end: 46 }],
            { file: "Label.glue.js", wasmUrl, nodeImports, nodeRead }, glue);
        const deps = safe.readDepsRecord(json, code, glue);
        const out = safe.rewriteGlue(glue, deps.glue, "Label", "X");
        assert.ok(out.startsWith(pre), "the comment and the string that spell the sites are data");
        assert.ok(out.includes("const url = (X).href;\n"), out);
        assert.equal(out.split("/* webpackIgnore: true */").length - 1, 2);
        assert.ok(out.includes("const bytes = (String(url).startsWith(\"data:\")"), out);
        // a record for another stem, or with a site missing or doubled, is refused
        assert.throws(() => safe.rewriteGlue(glue, deps.glue, "Other", "X"), /names the glue/);
        assert.throws(() => safe.rewriteGlue(glue, { ...deps.glue, nodeImports: nodeImports.slice(1) }, "Label", "X"), /found 0/);
        assert.throws(() => safe.rewriteGlue(glue, { ...deps.glue, nodeImports: [...nodeImports, nodeImports[0]] }, "Label", "X"), /found 2/);
        assert.throws(() => safe.readDepsRecord(json, code, " " + glue), /written for a different glue/);
        // each glue site is checked on its own: one site off by one code unit, the others true
        const off = (f, text = glue) => { const r = JSON.parse(json); f(r.glue); r.glue.sha256 = sha256(text); return JSON.stringify(r); };
        assert.throws(() => safe.readDepsRecord(off((g) => { g.wasmUrl.start++; g.wasmUrl.end++; }), code, glue), /the glue's module URL/);
        assert.throws(() => safe.readDepsRecord(off((g) => { g.nodeRead.start--; g.nodeRead.end--; }), code, glue), /the glue's Node read/);
        assert.throws(() => safe.readDepsRecord(off((g) => { g.nodeImports[1].start++; g.nodeImports[1].end++; }), code, glue), /import\("node:url"\)/);
        assert.throws(() => safe.readDepsRecord(off((g) => { g.nodeImports[0].spec = "node:fs"; }), code, glue), /does not spell/);
        // an inverted span is no span, even where its (empty) text would compare equal
        assert.throws(() => safe.readDepsRecord(off((g) => { g.nodeRead = { start: 5, end: 3, text: "" }; }), code, glue), /no valid span for the glue's Node read/);
        // a record whose sites point at OTHER expressions (each true at its span) is refused by the rewrite
        const decoyUrl = "new URL('./Other.wasm', import.meta.url)", decoyRead = "await readFile(other)";
        const g2 = glue + `const d1 = ${decoyUrl};\nconst d2 = ${decoyRead};\n`;
        const site = (t) => ({ start: g2.lastIndexOf(t), end: g2.lastIndexOf(t) + t.length, text: t });
        const deps2 = safe.readDepsRecord(off((g) => { g.wasmUrl = site(decoyUrl); }, g2), code, g2);
        assert.throws(() => safe.rewriteGlue(g2, deps2.glue, "Label", "X"), /records the module URL/);
        const deps3 = safe.readDepsRecord(off((g) => { g.nodeRead = site(decoyRead); }, g2), code, g2);
        assert.throws(() => safe.rewriteGlue(g2, deps3.glue, "Label", "X"), /records the Node read/);
        // a record OBJECT handed straight to a rewrite (never through readDepsRecord): the digest is true, one site
        // is off by one code unit; each rewrite re-checks every site it edits against the text in hand
        const shift = (s) => ({ ...s, start: s.start + 1, end: s.end + 1 });
        const atSite = /does not match the compiled output at a recorded site/;
        assert.throws(() => safe.rewriteGlue(glue, { ...deps.glue, wasmUrl: shift(deps.glue.wasmUrl) }, "Label", "X"), atSite);
        assert.throws(() => safe.rewriteGlue(glue, { ...deps.glue, nodeRead: shift(deps.glue.nodeRead) }, "Label", "X"), atSite);
        assert.throws(() => safe.rewriteGlue(glue, { ...deps.glue, nodeImports: [shift(nodeImports[0]), nodeImports[1]] }, "Label", "X"), atSite);
        const handMade = { ...deps, declarations: deps.declarations.map(shift) };
        assert.throws(() => safe.rewriteDeclarationSpecifiers(code, handMade, () => "./Label.glue.js?x", { bare: true }), atSite);
        // a hand-made record naming one declaration twice (each site true): the sink refuses overlapping edits
        const twice = { ...deps, declarations: [deps.declarations[0], deps.declarations[0]] };
        assert.throws(() => safe.rewriteDeclarationSpecifiers(code, twice, () => "./x", { bare: true }), /asks for overlapping rewrites/);
        // a glue record whose Node imports are no list is refused by name (digest true, other sites true)
        assert.throws(() => safe.readDepsRecord(off((g) => { g.nodeImports = {}; }), code, glue), /lists no glue Node imports/);
        // control: the same objects unshifted are accepted by the same rewrites
        assert.ok(safe.rewriteGlue(glue, { ...deps.glue }, "Label", "X").includes("(X).href"));
        assert.ok(safe.rewriteDeclarationSpecifiers(code, { ...deps }, () => "./Label.glue.js?x", { bare: true }).includes('"./Label.glue.js?x"'));
    });
}

// ---- the stale / foreign family: a record handed bytes it was not written for -------------------------------
// Codex r3's witness: the record of `import { x } from "./syntactic_boundary";` handed
// `const value     = "./syntactic_boundary";` (the same literal at the same offset).
export const FOREIGN_WITNESS = {
    mine: 'import { x } from "./syntactic_boundary";\n',
    foreign: 'const value     = "./syntactic_boundary";\n',
};

/** A glue with its three recorded sites (written the way the compiler records them); `pre` is free text. */
function glueFixture(stem, pre = "") {
    const url = `new URL('./${stem}.wasm', import.meta.url)`;
    let glue = pre + `const url = ${url};\n`;
    const wasmUrl = { start: glue.indexOf(url, pre.length), end: glue.indexOf(url, pre.length) + url.length, text: url };
    const nodeImports = [];
    for (const spec of ["node:fs/promises", "node:url"]) {
        glue += "const m = await import(";
        nodeImports.push({ spec, literal: `'${spec}'`, start: glue.length, end: glue.length + spec.length + 2 });
        glue += `'${spec}');\n`;
    }
    glue += "const bytes = ";
    const read = "await readFile(fileURLToPath(url))";
    const nodeRead = { start: glue.length, end: glue.length + read.length, text: read };
    glue += read + ";\n";
    return { glue, sites: { file: `${stem}.glue.js`, wasmUrl, nodeImports, nodeRead } };
}

/**
 * The generated family of (record, bytes) pairs where the bytes are NOT what the record was written for, each
 * `{ what, json, code, glue, recCode, recGlue }` (`recCode`/`recGlue`: the bytes the record describes). Axes:
 * the same literals at the same offsets with every other byte changed (Codex's witness and every generated
 * module), a byte appended / prepended, one byte changed outside every span, another generated module, the glue
 * swapped for another module's glue whose sites sit at the same offsets, the glue with a byte appended, and a
 * glue record naming another glue's digest.
 */
export function staleFamily(family = FAMILY) {
    const out = [];
    const push = (what, recCode, code, recGlue = null, glue = null, sites = null) => {
        const decls = JSON.parse(family.find((m) => m.code === recCode)?.json ?? recordJson(recCode, [])).module.declarations;
        out.push({ what, json: recordJson(recCode, decls, sites, recGlue), code, glue, recCode, recGlue });
    };
    // Codex's witness, as the compiler would record it
    {
        const b = builder();
        b.decl("import", "import { x } from ", "./syntactic_boundary");
        const m = b.done();
        assert.equal(m.code, FOREIGN_WITNESS.mine);
        family = [...family, m];
        push("witness: the same literal at the same offset in another module", m.code, FOREIGN_WITNESS.foreign);
    }
    family.forEach((m, i) => {
        const decls = JSON.parse(m.json).module.declarations;
        // every byte outside the recorded spans changed (newlines kept), every literal at its offset
        let same = "";
        let at = 0;
        for (const d of decls) {
            same += m.code.slice(at, d.start).replace(/[^\n]/g, (c) => (c === " " ? "_" : " ")) + m.code.slice(d.start, d.end);
            at = d.end;
        }
        same += m.code.slice(at).replace(/[^\n]/g, (c) => (c === " " ? "_" : " "));
        push(`row ${i}: the same spans, every other byte changed`, m.code, same);
        push(`row ${i}: a byte appended`, m.code, m.code + "\n");
        push(`row ${i}: a byte prepended`, m.code, " " + m.code);
        const free = [...Array(m.code.length).keys()].filter((k) => !decls.some((d) => k >= d.start && k < d.end) && m.code[k] !== "\n");
        if (free.length) {
            const k = free[Math.floor(free.length / 2)];
            push(`row ${i}: one byte changed outside every span`, m.code, m.code.slice(0, k) + (m.code[k] === ";" ? "," : ";") + m.code.slice(k + 1));
        }
        const other = family[(i + 1) % family.length];
        if (other.code !== m.code) push(`row ${i}: the record of another module`, m.code, other.code);
    });
    // the glue axes, on a module that imports its glue
    const b = builder();
    b.decl("import", "import { __pyx$k as k } from ", "./Label.glue.js");
    const mod = b.done().code;
    const mine = glueFixture("Label", "// glue of Label.ps\n");
    const theirs = glueFixture("Label", "// glue of Other.ps\n");
    assert.deepEqual(theirs.sites, mine.sites, "the other glue's sites sit at the same offsets");
    out.push({ what: "glue: swapped for another module's glue (sites at the same offsets)",
        json: recordJson(mod, JSON.parse(b.done().json).module.declarations, mine.sites, mine.glue), code: mod, glue: theirs.glue, recCode: mod, recGlue: mine.glue });
    out.push({ what: "glue: a byte appended",
        json: recordJson(mod, JSON.parse(b.done().json).module.declarations, mine.sites, mine.glue), code: mod, glue: mine.glue + "\n", recCode: mod, recGlue: mine.glue });
    out.push({ what: "glue: the record names another glue's digest",
        json: recordJson(mod, JSON.parse(b.done().json).module.declarations, mine.sites, theirs.glue), code: mod, glue: mine.glue, recCode: mod, recGlue: theirs.glue });
    return out;
}

/**
 * The family's rows `safe` did NOT refuse, each tried at every entry: the record reader handed the foreign bytes,
 * and each rewrite handed a record read against its own bytes plus the foreign bytes to edit.
 */
export function unrefused(safe, ld, rows) {
    const miss = [];
    const refuses = (f) => { try { f(); return false; } catch (e) { return /dependency record was written for a different (module|glue)/.test(e.message); } };
    const importer = join(tmpdir(), "page.ps");
    for (const r of rows) {
        const entries = { readDepsRecord: () => safe.readDepsRecord(r.json, r.code, r.glue) };
        const own = safe.readDepsRecord(r.json, r.recCode, r.recGlue);
        if (r.code !== r.recCode) {
            entries.rewriteDeclarationSpecifiers = () => safe.rewriteDeclarationSpecifiers(r.code, own, (sp) => `${sp}.ps`, { bare: true });
            entries.rewritePsImports = () => safe.rewriteDeclarationSpecifiers(r.code, own, ld.psSpecifierResolver(importer));
            if (own.declarations.some((d) => d.spec === "./Label.glue.js")) {
                entries.rewriteGlueImport = () => safe.rewriteGlueImport(r.code, own, "Label", "./Label.ps?pyths-glue");
            }
        }
        if (r.glue !== r.recGlue) entries.rewriteGlue = () => safe.rewriteGlue(r.glue, own.glue, "Label", "X");
        for (const [entry, f] of Object.entries(entries)) if (!refuses(f)) miss.push(`${r.what} [${entry}]`);
    }
    return miss;
}

const STALE = staleFamily();

for (const [path, safe] of safes) {
    const which = path.includes("vite") ? "vite copy" : "next copy";
    test(`${which}: a record handed bytes it was not written for is refused at every entry (generated family)`, () => {
        assert.ok(STALE.length >= 1800, String(STALE.length));
        assert.deepEqual(unrefused(safe, loader, STALE), []);
        // Codex's witness through the loader's own entry: refused, and the application string is untouched
        const w = STALE[0];
        assert.throws(() => loader.rewritePsImports(w.code, join(tmpdir(), "page.ps"), safe.readDepsRecord(w.json, w.recCode)),
            /written for a different module/);
        // no text at all is refused by name, at the reader and at each rewrite (never a host TypeError)
        const own = safe.readDepsRecord(w.json, w.recCode);
        for (const missing of [null, undefined, 7]) {
            assert.throws(() => safe.readDepsRecord(w.json, missing), /was handed no module text/);
            assert.throws(() => safe.rewriteDeclarationSpecifiers(missing, own, () => null), /was handed no module text/);
        }
        const g = STALE.find((r) => r.what.startsWith("glue: a byte appended"));
        const gOwn = safe.readDepsRecord(g.json, g.recCode, g.recGlue);
        assert.throws(() => safe.rewriteGlue(undefined, gOwn.glue, "Label", "X"), /was handed no glue text/);
        // control: each row's record IS accepted by the bytes it was written for
        for (const r of STALE) assert.ok(safe.readDepsRecord(r.json, r.recCode, r.recGlue), r.what);
    });
}

test("control: readers without the binding check accept the stale family (Codex's witness is rewritten again)", async () => {
    const dir = mkdtempSync(join(tmpdir(), "pyths-nobind-"));
    try {
        const src = readFileSync(COPIES[0], "utf8");
        const body = "function recordedFor(text, digest, what) {\n";
        assert.equal(src.split(body).length, 2, "the one binding authority");
        const mutant = join(dir, "pyths-safe.js");
        writeFileSync(mutant, src.replace(body, body + "    return;\n"));
        const unbound = await import(pathToFileURL(mutant).href);
        const miss = unrefused(unbound, loader, STALE);
        assert.ok(miss.length >= STALE.length, `${miss.length} of ${STALE.length}`);
        assert.ok(miss.includes("witness: the same literal at the same offset in another module [readDepsRecord]"));
        const w = STALE[0];
        writeFileSync(join(dir, "syntactic_boundary.ps"), "");
        const deps = unbound.readDepsRecord(w.json, w.code);
        assert.equal(unbound.rewriteDeclarationSpecifiers(w.code, deps, loader.psSpecifierResolver(join(dir, "page.ps"))),
            'const value     = "./syntactic_boundary.ps";\n', "round 3's silent rewrite of the application string");
    } finally {
        rmSync(dir, { recursive: true, force: true });
    }
});

test("rewritePsImportsInFile reads the record beside the file, checks it, and removes it", () => {
    const dir = mkdtempSync(join(tmpdir(), "pyths-infile-"));
    try {
        mkdirSync(join(dir, "c"));
        writeFileSync(join(dir, "c", "Sib.ps"), "");
        const b = builder();
        b.text(WITNESS_REGEX);
        b.decl("import", "import { s } from ", "./Sib");
        const m = b.done();
        const js = join(dir, "c", "Island.client.js");
        writeFileSync(js, m.code);
        writeFileSync(js + ".deps.json", m.json);
        const out = loader.rewritePsImportsInFile(js, join(dir, "c", "Island.ps"));
        assert.equal(readFileSync(js, "utf8"), out);
        assert.ok(out.includes('from "./Sib.ps"') && out.startsWith(WITNESS_REGEX), out);
        assert.throws(() => readFileSync(js + ".deps.json"), /ENOENT/);
        assert.throws(() => loader.rewritePsImportsInFile(js, join(dir, "c", "Island.ps")), /no dependency record/);
        // the precompile path (scaffold, precompile-client): a record of other bytes is refused before the write
        const foreign = m.code.replace(WITNESS_REGEX, WITNESS_REGEX.replace(/\(true\)/, "(1===1)".slice(0, 6)));
        writeFileSync(js, foreign);
        writeFileSync(js + ".deps.json", m.json);
        assert.throws(() => loader.rewritePsImportsInFile(js, join(dir, "c", "Island.ps")), /written for a different module/);
        assert.equal(readFileSync(js, "utf8"), foreign, "the file is not edited");
        assert.equal(readFileSync(js + ".deps.json", "utf8"), m.json, "the record is kept for the error");
        writeFileSync(js + ".deps.json", JSON.stringify({ ...JSON.parse(m.json), glue: { file: "../../etc/x.glue.js", sha256: sha256("") } }));
        assert.throws(() => loader.rewritePsImportsInFile(js, join(dir, "c", "Island.ps")), /not a file beside the module/);
    } finally {
        rmSync(dir, { recursive: true, force: true });
    }
});

// ---- the no-reading scan ---------------------------------------------------------------------------
// The functions on the dependency path, by their exact source text (V8's Function.prototype.toString).
// In them, every string-reading call (match/test/search/split/indexOf/includes/startsWith/endsWith/
// replace/char access) must be on this list, each with the reason it does not read compiled code. A
// slice at a recorded span is how the record is checked and is not on the list.
const TEXT_READS = /\.(?:matchAll|match|test|search|split|indexOf|lastIndexOf|includes|startsWith|endsWith|replaceAll|replace|charAt|charCodeAt|codePointAt|at)\(|\bnew RegExp\b|\bRegExp\(/g;
export const ALLOWED_READS = [
    // literalSpells / literalLike: the recorded literal and the specifier VALUE, never the module
    "literal.endsWith(q)",
    "/[\\\\'\"\\n\\r\\u2028\\u2029]/.test(spec)",
    "/^[^\\\\\\n\\r\\u2028\\u2029'\"]*$/.test(value)",
    // isRefusedOutput: an error message
    "/dependency record|sidecars do not match|exactly one/.test(",
    // psSpecifierResolver: a DECLARED specifier (from the record)
    "spec.startsWith(\".\")",
    "/\\.[a-zA-Z0-9]+$/.test(spec)",
    // rewritePsImportsInFile: the glue FILE NAME the record names
    "/^[A-Za-z0-9_][A-Za-z0-9_.-]*\\.glue\\.js$/.test(",
    // rewriteGlue: whether a string the plugin itself wrote is a data URL (emitted code, not read)
    "String(url).startsWith(\"data:\")",
    "String(url).indexOf(\",\")",
];

export function dependencyPathFunctions(safe, ld) {
    return {
        readDepsRecord: safe.readDepsRecord, importsGlue: safe.importsGlue,
        rewriteDeclarationSpecifiers: safe.rewriteDeclarationSpecifiers, rewriteGlueImport: safe.rewriteGlueImport,
        rewriteGlue: safe.rewriteGlue, compileModule: safe.compileModule, isRefusedOutput: safe.isRefusedOutput,
        rewritePsImports: ld.rewritePsImports, psSpecifierResolver: ld.psSpecifierResolver,
        rewritePsImportsInFile: ld.rewritePsImportsInFile,
    };
}

/** The string-reading call sites of a function's source that no allowed entry covers. */
export function unexplainedReads(src) {
    const out = [];
    for (const line of src.split("\n")) {
        const hits = line.match(TEXT_READS) || [];
        let rest = line;
        for (const ok of ALLOWED_READS) rest = rest.split(ok).join("");
        const left = rest.match(TEXT_READS) || [];
        if (hits.length && left.length) out.push(line.trim());
    }
    return out;
}

test("no-reading scan: the dependency path reads compiled text only at recorded spans", () => {
    for (const [path, safe] of safes) {
        for (const [name, fn] of Object.entries(dependencyPathFunctions(safe, loader))) {
            assert.equal(typeof fn, "function", `${name} is exported`);
            assert.deepEqual(unexplainedReads(fn.toString()), [], `${path} ${name}`);
        }
        // the helpers they call, by name, from the module source
        const text = readFileSync(path, "utf8");
        for (const helper of ["literalSpells", "checkSite", "applyEdits", "literalLike", "at", "exactlyOne", "depsError"]) {
            const at = text.indexOf(`function ${helper}(`);
            assert.ok(at >= 0, helper);
            const body = text.slice(at, text.indexOf("\n}\n", at) + 2);
            assert.deepEqual(unexplainedReads(body), [], `${path} ${helper}`);
        }
        // the sink: every edit goes through applyEdits, which checks the binding before it writes a byte, and every
        // caller hands it the record's digest (the check at the sink holds even for a caller that skipped its own)
        const sink = text.slice(text.indexOf("function applyEdits("), text.indexOf("\n}\n", text.indexOf("function applyEdits(")));
        assert.match(sink, /^function applyEdits\(text, digest, what, edits\) \{\n    recordedFor\(text, digest, what\);\n/, `${path} applyEdits`);
        assert.deepEqual(text.match(/applyEdits\([^)]*\)/g).slice(1).sort(),
            ['applyEdits(code, deps.sha256, "module", edits)', 'applyEdits(glue, glueDeps.sha256, "glue", edits)'], `${path} applyEdits callers`);
        assert.equal(text.split("out += ").length - 1, 1, "one writer of edited text: applyEdits");
        // nothing of the lexer survives anywhere in the plugin sources
        for (const gone of ["scanModule", "moduleDeclarations", "tokenRuns", "cookString", "lexError", "REGEX_AFTER_NAME", "PUNCTUATORS"]) {
            assert.ok(!text.includes(gone), `${path} still mentions ${gone}`);
        }
    }
    assert.equal(readFileSync(COPIES[0], "utf8"), readFileSync(COPIES[1], "utf8"), "the two plugin copies are byte-identical");
});

test("control: a planted reader of compiled text on the dependency path is found", () => {
    const planted = [
        (code) => /from "\.\/x"/.test(code),
        (code) => code.match(/import\s+["']/g),
        (code) => code.indexOf("glue.js"),
        (code) => code.split("\n").filter((l) => l.startsWith("import")),
        (code) => new RegExp("from").exec(code),
    ];
    for (const f of planted) assert.notDeepEqual(unexplainedReads(f.toString()), [], f.toString());
});
