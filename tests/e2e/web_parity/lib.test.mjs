// Unit tests for the web-parity driver's pure helpers (node --test; no server, no browser).
// Every rule carries a planted-defect control next to it.

import { test } from "node:test";
import assert from "node:assert";
import { execFileSync, spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import {
    BUILD_METADATA, CONTROLS, STREAMED_METADATA, LOCAL_PACKAGES, PLATFORM_PACKAGE, REASONS, ROUTE_SOURCES, canonicalTree,
    counterTextInPage, domDiff, domDigest, exitCodeFor, freshnessVerdict, isHydratedInPage, localPackageJson,
    markerVerdict, normalizeAttr, oracleProgram, scrubNodeFromPath, serializeInPage, treeDiff, treeHashes,
    fixtureLauncher, spawnLauncher, wrapperModule, writeLoggingWrapper,
} from "./lib.mjs";

const el = (t, a = [], c = [], st = []) => ({ t, a, st, c });

test("every control maps to a declared RED reason, and exitCodeFor never passes vacuously", () => {
    for (const [c, r] of Object.entries(CONTROLS)) {
        assert.ok(REASONS.includes(r), c);
        assert.equal(exitCodeFor(c, r), 0);
        assert.equal(exitCodeFor(c, null), 1);  // control: a GREEN run fails the control step
        const other = REASONS.find((x) => x !== r);
        assert.equal(exitCodeFor(c, other), 1);  // control: RED for an unrelated reason fails it too
    }
    assert.equal(exitCodeFor(null, null), 0);
    assert.equal(exitCodeFor(null, "dom-mismatch"), 1);
    assert.throws(() => exitCodeFor("no-such-control", null), /unknown control/);
});

test("tree parity: identical trees compare equal; a one-byte edit, a missing and an extra file do not", () => {
    const d = mkdtempSync(join(tmpdir(), "wp-tree-"));
    try {
        for (const t of ["a", "b"]) {
            mkdirSync(join(d, t, "app"), { recursive: true });
            writeFileSync(join(d, t, "app", "page.ps"), "x = 1\n");
            writeFileSync(join(d, t, "package.json"), "{}\n");
        }
        assert.equal(treeDiff(treeHashes(join(d, "a")), treeHashes(join(d, "b"))), null);
        writeFileSync(join(d, "b", "app", "page.ps"), "x = 1\n\n");
        assert.match(treeDiff(treeHashes(join(d, "a")), treeHashes(join(d, "b"))), /differs: app\/page.ps/);
        rmSync(join(d, "b", "app", "page.ps"));
        assert.match(treeDiff(treeHashes(join(d, "a")), treeHashes(join(d, "b"))), /only in first: app\/page.ps/);
        writeFileSync(join(d, "b", "app", "page.ps"), "x = 1\n");
        writeFileSync(join(d, "b", "extra"), "");
        assert.match(treeDiff(treeHashes(join(d, "b")), treeHashes(join(d, "a"))), /only in first: extra/);
        assert.match(treeDiff(treeHashes(join(d, "a")), treeHashes(join(d, "b"))), /only in second: extra/);
    } finally {
        rmSync(d, { recursive: true, force: true });
    }
});

// ---- the normaliser: ONLY the build-metadata table, every application value verbatim -------------------
// Application values of every kind a shape-based normaliser could erase (the round-1 class: Codex's
// `<input value="123456789012">` vs `"999999999999"`), each as a pair differing only in that value.
const APP_VALUE_PAIRS = [
    ["123456789012", "999999999999"], // numeric, hex-looking
    ["deadbeefcafe1234", "deadbeefcafe9999"], // hex
    ["0a1b2c3d4e5f", "0a1b2c3d4e50"],
    ["«r1»", "«r2»"], [":R3a:", ":R3b:"], ["_R_ab_", "_R_cd_"], // React-id shaped
    ["counter", "counter2"], ["btn primary", "btn secondary"], // class names
    ["color: #0123456789ab", "color: #0123456789ac"], ["display:none", "display:block"], // inline styles
    ["/_next/docs", "/_next/blog"], // an application path under /_next that is not an asset
    ["/_next/static/x", "/_next/static/y"], // an asset-shaped value on an element/attribute the table does not name
    ["https://cdn.example/_next/static/chunks/a.js", "https://cdn.example/_next/static/chunks/b.js"], // not a local asset
    ["", "x"], ["0", "-0"],
];
const APP_TAGS = ["input", "a", "img", "div", "p", "button", "meta", "html", "body"];
const APP_ATTRS = ["value", "id", "class", "style", "data-x", "aria-label", "href", "src", "content", "title", "lang"];

/** Every generated negative-control row: [description, x, y]; each pair must go RED. */
export function negativeFamily() {
    const rows = [];
    for (const [va, vb] of APP_VALUE_PAIRS) {
        for (const tag of APP_TAGS) for (const attr of APP_ATTRS) {
            rows.push([`<${tag} ${attr}=${JSON.stringify(va)}> vs ${JSON.stringify(vb)}`, el(tag, [[attr, va]]), el(tag, [[attr, vb]])]);
        }
        // the table's own (element, attribute) pairs, with a value NOT of the emitted form
        for (const m of BUILD_METADATA) {
            if (m.form.test(va) && m.form.test(vb)) continue; // both of the emitted form: normalised by design
            rows.push([`<${m.tag} ${m.attr}=${JSON.stringify(va)}> (table pair) vs ${JSON.stringify(vb)}`,
                el(m.tag, [[m.attr, va]]), el(m.tag, [[m.attr, vb]])]);
        }
        // the same value in a text node and in a computed style
        rows.push([`text ${JSON.stringify(va)}`, el("p", [], [va || "-"]), el("p", [], [vb || "-"])]);
        rows.push([`computed style ${JSON.stringify(va)}`, el("p", [], [], [["color", va]]), el("p", [], [], [["color", vb]])]);
    }
    // a stylesheet or a script the APPLICATION adds is compared by its attributes (only Next's assets are normalised)
    rows.push(["app stylesheet", el("link", [["rel", "stylesheet"], ["href", "/styles/a.css"]]), el("link", [["rel", "stylesheet"], ["href", "/styles/b.css"]])]);
    rows.push(["app script", el("script", [["src", "/vendor/a.js"]]), el("script", [["src", "/vendor/b.js"]])]);
    rows.push(["link rel", el("link", [["rel", "stylesheet"], ["href", "/_next/static/css/a.css"]]), el("link", [["rel", "preload"], ["href", "/_next/static/css/a.css"]])]);
    rows.push(["dropped attribute", el("input", [["value", "1"], ["nonce", "a"]]), el("input", [["value", "1"]])]);
    rows.push(...crossedPairFamily());
    return rows;
}

/** Every element and every attribute the table names, and the attributes and elements a page commonly carries. */
const TABLE_TAGS = [...new Set(BUILD_METADATA.map((m) => m.tag))];
const TABLE_ATTRS = [...new Set(BUILD_METADATA.map((m) => m.attr))];
const OTHER_ATTRS = ["data-src", "data-href", "id", "title", "integrity", "as", "value", "content", "action", "poster",
    "srcset", "imagesrcset", "formaction", "ping", "xlink:href", "nonce", "crossorigin", "type", "rel", "class", "style"];
const OTHER_TAGS = ["a", "img", "iframe", "source", "video", "audio", "track", "embed", "object", "form", "input",
    "button", "area", "base", "use", "image", "meta", "div", "p", "html", "body", "head", "style", "noscript", "template"];
/** Two asset-form values of two builds (what the table normalises on its own pairs). */
const ASSET_A = ["/_next/static/chunks/a1.js", "/_next/static/css/a.css?v=1", "/_next/static/media/k.5f2a.wasm"];
const ASSET_B = ["/_next/static/chunks/b2.js", "/_next/static/css/b.css?v=2", "/_next/static/media/k.9c0d.wasm"];

/**
 * The crossed-pair negative family, generated from the table (#507 r3): an asset-form value differing between two
 * builds must stay RED on (a) every listed element with EVERY attribute not paired with it in the table (the other
 * listed attributes included: `<script href>`, `<link src>`), and (b) every listed attribute on every element not
 * paired with it (the other listed elements included). Only the table's exact pairs are normalised.
 */
export function crossedPairFamily() {
    const rows = [];
    const paired = (tag, attr) => BUILD_METADATA.some((m) => m.tag === tag && m.attr === attr);
    for (let i = 0; i < ASSET_A.length; i++) {
        const [va, vb] = [ASSET_A[i], ASSET_B[i]];
        for (const tag of TABLE_TAGS) for (const attr of [...TABLE_ATTRS, ...OTHER_ATTRS]) {
            if (paired(tag, attr)) continue;
            rows.push([`crossed: <${tag} ${attr}=${va}> vs ${vb}`, el(tag, [[attr, va]]), el(tag, [[attr, vb]])]);
        }
        for (const attr of TABLE_ATTRS) for (const tag of [...TABLE_TAGS, ...OTHER_TAGS]) {
            if (paired(tag, attr) || TABLE_TAGS.includes(tag)) continue; // listed elements: covered by (a)
            rows.push([`crossed: <${tag} ${attr}=${va}> vs ${vb}`, el(tag, [[attr, va]]), el(tag, [[attr, vb]])]);
        }
    }
    return rows;
}

test("negative-control family: a pair differing only in an application value goes RED (generated)", () => {
    const rows = negativeFamily();
    assert.ok(rows.length >= 1500, `${rows.length} rows`);
    const green = rows.filter(([, x, y]) => domDiff(x, y) === null || domDigest(x) === domDigest(y));
    assert.deepEqual(green.map(([d]) => d), []);
    // Codex's witness, verbatim
    assert.notEqual(domDiff(el("input", [["value", "123456789012"]]), el("input", [["value", "999999999999"]])), null);
});

test("crossed-pair family (#507 r3): only the table's exact (element, attribute) pairs are normalised", () => {
    const rows = crossedPairFamily();
    // every listed element x every non-paired attribute, and every listed attribute x every other element
    assert.ok(rows.length >= 3 * (TABLE_TAGS.length * (TABLE_ATTRS.length + OTHER_ATTRS.length) - BUILD_METADATA.length), `${rows.length} rows`);
    const green = rows.filter(([, x, y]) => domDiff(x, y) === null || domDigest(x) === domDigest(y));
    assert.deepEqual(green.map(([d]) => d), []);
    // Codex r2's witnesses, verbatim: `<script href>` and `<link src>` with two builds' chunk URLs
    for (const [tag, attr] of [["script", "href"], ["link", "src"]]) {
        const x = el(tag, [[attr, "/_next/static/chunks/a.js"]]);
        const y = el(tag, [[attr, "/_next/static/chunks/b.js"]]);
        assert.notEqual(domDiff(x, y), null, `<${tag} ${attr}>`);
        assert.notEqual(domDigest(x), domDigest(y), `<${tag} ${attr}>`);
    }
    // the table's own pairs ARE normalised (the family's GREEN counterpart)
    for (const m of BUILD_METADATA) {
        assert.equal(domDiff(el(m.tag, [[m.attr, ASSET_A[0]]]), el(m.tag, [[m.attr, ASSET_B[0]]])), null, `<${m.tag} ${m.attr}>`);
    }
});

test("control: round 2's crossed lists normalise the crossed pairs (the family goes RED on them)", () => {
    const r2 = { tags: ["script", "link"], attrs: ["src", "href"], form: BUILD_METADATA[0].form, to: BUILD_METADATA[0].to };
    const canon = (n) => (typeof n === "string" ? n : {
        t: n.t, c: n.c.map(canon),
        a: n.a.map(([k, v]) => (r2.tags.includes(n.t) && r2.attrs.includes(k) && r2.form.test(v) ? [k, r2.to] : [k, v])),
    });
    const erased = crossedPairFamily().filter(([, x, y]) => JSON.stringify(canon(x)) === JSON.stringify(canon(y))).map(([d]) => d);
    assert.ok(erased.some((d) => d.startsWith("crossed: <script href=")) && erased.some((d) => d.startsWith("crossed: <link src=")), erased.join("\n"));
});

test("control: round 1's shape normaliser erases application values of the generated family", () => {
    const r1 = (name, value) => (name === "nonce" ? null : [name, String(value)
        .replace(/\/_next\/[^\s"'),]+/g, "/_next/<asset>")
        .replace(/«[^»]*»|_R_[A-Za-z0-9_]*_|:R[0-9A-Za-z]+:/g, "<id>")
        .replace(/\b[0-9a-f]{12,}\b/g, "<h>")]);
    const canon = (n) => (typeof n === "string" ? n : { t: n.t, a: n.a.map(([k, v]) => r1(k, v)).filter(Boolean), c: n.c.map(canon) });
    const erased = negativeFamily().filter(([, x, y]) => JSON.stringify(canon(x)) === JSON.stringify(canon(y)));
    assert.ok(erased.length >= 300, `round 1 erased only ${erased.length} rows`);
});

test("the build-metadata table normalises exactly its emitted forms on exactly its elements", () => {
    assert.deepEqual(BUILD_METADATA.map((m) => `${m.tag} ${m.attr}`), ["script src", "link href"]);
    for (const m of BUILD_METADATA) {
        assert.ok(m.why && m.why.length > 20, "every entry states its reason");
        assert.deepEqual(Object.keys(m).sort(), ["attr", "form", "tag", "to", "why"], "one exact pair per entry");
        for (const [tag, attr] of [[m.tag, m.attr]]) {
            for (const v of ["/_next/static/chunks/app/page.js", "/_next/static/chunks/app_page_0a1b2c3d.js?v=1765200000000",
                "/_next/static/css/app/layout.css?v=1", "/_next/static/media/kern.5f2a.wasm", "/_next/static/development/_buildManifest.js"]) {
                assert.deepEqual(normalizeAttr(tag, attr, v), [attr, m.to], `${tag} ${attr} ${v}`);
            }
            // control: the same element and attribute with a value outside the form is verbatim
            for (const v of ["/_next/image?url=/a.png", "/app.css", "/_next/static/x y.js", "/_next/static/a.js?v=abc"]) {
                assert.deepEqual(normalizeAttr(tag, attr, v), [attr, v], `${tag} ${attr} ${v}`);
            }
        }
    }
    // a pair of two builds' asset URLs compares equal; nothing else does
    const a = el("head", [], [el("script", [["src", "/_next/static/chunks/a1.js"], ["async", ""]]), el("link", [["rel", "stylesheet"], ["href", "/_next/static/css/x.css?v=1"]])]);
    const b = el("head", [], [el("script", [["async", ""], ["src", "/_next/static/chunks/b2.js"]]), el("link", [["href", "/_next/static/css/y.css?v=2"], ["rel", "stylesheet"]])]);
    assert.equal(domDiff(a, b), null);
    assert.equal(domDigest(a), domDigest(b));
});

test("the one ordering entry: only Next's streamed metadata moves, only within <head>, compared verbatim", () => {
    assert.ok(STREAMED_METADATA.why.length > 20);
    const shell = [el("script", [["src", "/_next/static/chunks/a.js"], ["async", ""]]), el("style", [], ["x"]), el("meta", [["charset", "utf-8"]]),
        el("meta", [["name", "viewport"], ["content", "width=device-width"]])];
    const meta = [el("title", [], ["PythScribe App"]), el("meta", [["name", "description"], ["content", "Built with PythScribe"]]),
        el("meta", [["property", "og:title"], ["content", "T"]])];
    const head = (kids) => el("html", [], [el("head", [], kids), el("body", [], [el("p", [], ["x"])])]);
    // the witness: the streamed block before / after the shell's tail
    const early = head([shell[0], ...meta, ...shell.slice(1)]);
    const late = head([...shell, ...meta]);
    const mid = head([shell[0], shell[1], meta[0], shell[2], meta[1], meta[2], shell[3]]);
    assert.equal(domDiff(early, late), null);
    assert.equal(domDiff(mid, late), null);
    assert.equal(domDigest(early), domDigest(late));
    const red = (x, y, why) => assert.notEqual(domDiff(x, y), null, why);
    // negative controls: every value of a streamed element is still compared
    red(late, head([...shell, el("title", [], ["PythScribe App!"]), meta[1], meta[2]]), "title text");
    red(late, head([...shell, meta[0], el("meta", [["name", "description"], ["content", "Built with X"]]), meta[2]]), "description content");
    red(late, head([...shell, meta[0], meta[2]]), "a missing streamed element");
    red(late, head([...shell, ...meta, el("meta", [["name", "robots"], ["content", "noindex"]])]), "an extra streamed element");
    red(late, head([...shell, meta[1], meta[0], meta[2]]), "the streamed elements' own order");
    // negative controls: nothing else moves
    red(late, head([shell[1], shell[0], ...shell.slice(2), ...meta]), "a shell element out of order");
    red(late, head([shell[0], shell[1], shell[3], shell[2], ...meta]), "the viewport meta (shell) out of order");
    red(late, head([...shell, ...meta, el("script", [["src", "/vendor/a.js"]])]), "an app script after the metadata");
    const body = (kids) => el("html", [], [el("head", [], []), el("body", [], kids)]);
    red(body([el("title", [], ["a"]), el("p", [], ["x"])]), body([el("p", [], ["x"]), el("title", [], ["a"])]), "a <title> outside <head> keeps its place");
    red(body([el("meta", [["name", "d"]]), el("p", [], ["x"])]), body([el("p", [], ["x"]), el("meta", [["name", "d"]])]), "a <meta> outside <head>");
});

test("computed styles are compared verbatim (an application style difference is RED)", () => {
    const st = [["color", "rgb(0, 0, 0)"], ["display", "block"]];
    assert.equal(domDiff(el("p", [], ["x"], st), el("p", [], ["x"], st)), null);
    assert.match(domDiff(el("p", [], ["x"], st), el("p", [], ["x"], [["color", "rgb(0, 0, 1)"], ["display", "block"]])), /computed style/);
    assert.match(domDiff(el("p", [], ["x"], st), el("p", [], ["x"], st.slice(0, 1))), /computed style/);
});

test("domDiff reports the first real difference (text, tag, attribute, arity)", () => {
    const base = el("html", [], [el("body", [], [el("button", [], ["Increment"])])]);
    const text = el("html", [], [el("body", [], [el("button", [], ["Increment!"])])]);
    const tag = el("html", [], [el("body", [], [el("a", [], ["Increment"])])]);
    const attr = el("html", [], [el("body", [], [el("button", [["disabled", ""]], ["Increment"])])]);
    const arity = el("html", [], [el("body", [], [])]);
    assert.match(domDiff(base, text), /html\/body\[0\]\/button\[0\]\/#text\[0\]: text "Increment" != "Increment!"/);
    assert.match(domDiff(base, tag), /<button> != <a>/);
    assert.match(domDiff(base, attr), /attrs/);
    assert.match(domDiff(base, arity), /1 children != 0/);
    // a same-length text change is still a difference
    assert.match(domDiff(el("p", [], ["Count: 1"]), el("p", [], ["Count: 2"])), /text "Count: 1" != "Count: 2"/);
    assert.notEqual(domDigest(base), domDigest(text));
    assert.deepEqual(canonicalTree("t"), "t");
});

test("the in-page helpers serialize, detect hydration and read the counter (against a stand-in document)", () => {
    const text = (v) => ({ nodeType: 3, nodeValue: v });
    const node = (tagName, attrs, kids) => {
        const n = { nodeType: 1, nodeName: tagName, tagName, attributes: attrs.map(([name, value]) => ({ name, value })), childNodes: kids };
        for (const k of kids) k.parentNode = n;
        return n;
    };
    const p = { textContent: "Count: 3" };
    const button = {};
    const docEl = node("HTML", [["lang", "en"]], [
        node("HEAD", [], [node("SCRIPT", [["src", "/_next/static/chunks/a.js"]], [text("self.__next_f.push(1)")]), node("STYLE", [], [text("p{color:red}")]), node("TITLE", [], [text("  T  ")])]),
        node("BODY", [], [text("\n  "), { nodeType: 8 }, node("NEXTJS-PORTAL", [], []), node("P", [["style", "color:red"]], [text("a  b")])]),
    ]);
    const saved = [globalThis.document, globalThis.getComputedStyle];
    globalThis.document = {
        documentElement: docEl,
        querySelector: (sel) => (sel === "button" ? button : sel === ".counter p" ? p : null),
    };
    // a stand-in CSSStyleDeclaration: indexable property names + getPropertyValue
    globalThis.getComputedStyle = (n) => {
        const props = n.tagName === "P" ? ["display", "color"] : ["display"];
        const o = { length: props.length, getPropertyValue: (k) => (k === "color" ? "rgb(255, 0, 0)" : "block") };
        props.forEach((k, i) => { o[i] = k; });
        return o;
    };
    try {
        const d = [["display", "block"]];
        assert.deepEqual(serializeInPage(), el("html", [["lang", "en"]], [
            el("head", [], [el("script", [["src", "/_next/static/chunks/a.js"]], [], d), el("style", [], ["p{color:red}"], d), el("title", [], ["T"], d)], d),
            el("body", [], [el("p", [["style", "color:red"]], ["a b"], [["color", "rgb(255, 0, 0)"], ["display", "block"]])], d),
        ], d));
        assert.equal(isHydratedInPage(), false);  // control: SSR markup alone has no React keys
        button["__reactFiber$x1"] = {};
        assert.equal(isHydratedInPage(), true);
        assert.equal(counterTextInPage(), "Count: 3");
    } finally {
        [globalThis.document, globalThis.getComputedStyle] = saved;
    }
});

test("the logging wrapper logs argv and runs the target with it; the silent variant logs nothing", () => {
    const d = mkdtempSync(join(tmpdir(), "wp-wrap-"));
    try {
        // the target is a real executable on every host (this Node), told by its own argv what to print
        const target = process.execPath;
        const prog = "const a = process.argv.slice(1); process.stdout.write(`real:${a.length}:${a.join(' ')}\\n`); process.exitCode = 3;";
        const log = join(d, "it's 100% a log");  // a quote, a space and a % in the path: logged as data
        for (const silent of [false, true]) {
            writeFileSync(log, "");
            const w = writeLoggingWrapper({ launcherDir: d, name: `w${silent}`, script: join(d, `w${silent}.mjs`), log, target, silent });
            // the Node start (every platform) and, on POSIX, the file a path consumer starts: each reaches status 3
            const starts = [["node start", () => spawnLauncher(w, ["-e", prog, "compile", "/a b/page.ps"], { encoding: "utf8" })]];
            if (process.platform !== "win32") {
                starts.push(["file", () => spawnSync(w.file, ["-e", prog, "compile", "/a b/page.ps"], { encoding: "utf8", shell: false })]);  // fixture-launcher-scan: control (POSIX only)
            }
            for (const [how, start] of starts) {
                writeFileSync(log, "");
                const r = start();
                assert.equal(r.error, undefined, `${how}: ${r.error}`);
                assert.equal(r.stdout, "real:2:compile /a b/page.ps\n", how);
                assert.equal(r.status, 3, `${how}: the wrapper ends as the target did`);
                assert.equal(readFileSync(log, "utf8"), silent ? "" : `-e ${prog} compile /a b/page.ps\n`, how);
            }
        }
    } finally {
        rmSync(d, { recursive: true, force: true });
    }
});

test("the fixture launcher is platform-aware (a .cmd for Windows, an executable #!/bin/sh for POSIX)", () => {
    // a directory name with a space: launcher paths under a TEMP such as "C:\Users\A B\..." must still start (Codex r4)
    const d = mkdtempSync(join(tmpdir(), "wp launch-"));
    try {
        const script = join(d, "s.mjs");
        writeFileSync(script, "process.exit(Number(process.argv[2]));\n");
        const nt = fixtureLauncher(d, "x", script, "win32");
        assert.ok(nt.file.endsWith("x.cmd"));
        assert.equal(readFileSync(nt.file, "utf8"), `@"${process.execPath}" "${script}" %*\r\n`);
        const px = fixtureLauncher(d, "y", script, "linux");
        assert.ok(/[\\/]y$/.test(px.file) && readFileSync(px.file, "utf8").startsWith("#!/bin/sh\nexec "));
        // the Node start is the same on every platform: this Node and the script, no shell
        for (const l of [nt, px]) assert.deepEqual([l.command, [...l.args]], [process.execPath, [script]]);
        // ... so the description written for Windows starts here too, through Node (its .cmd file never runs)
        const viaNode = spawnLauncher(nt, ["7"]);
        assert.equal(viaNode.error, undefined, String(viaNode.error));
        assert.equal(viaNode.status, 7);
        const host = fixtureLauncher(d, "z", script);
        const r = spawnLauncher(host, ["5"]);
        assert.equal(r.error, undefined, String(r.error));
        assert.equal(r.status, 5, "the host's launcher reaches its intended status without a shell");
        if (process.platform === "win32") {
            // the file form, as a path consumer starts it: cmd.exe runs the batch file
            const c = spawnSync(process.env.ComSpec || "cmd.exe", ["/d", "/s", "/c", `""${host.file}" 5"`], { windowsVerbatimArguments: true });  // fixture-launcher-scan: control
            assert.equal(c.status, 5, "the .cmd reaches its intended status through cmd.exe");
            // control: Node will not start a .cmd without a shell (round 3's launch, Codex r3)
            assert.equal(spawnSync(host.file, ["5"], { shell: false }).error?.code, "EINVAL");  // fixture-launcher-scan: control
        } else {
            assert.equal(spawnSync(host.file, ["5"], { shell: false }).status, 5, "the POSIX file reaches its intended status");  // fixture-launcher-scan: control
        }
        // control: the description is not a path, so round 3's misuse fails on EVERY platform, not only Windows
        assert.throws(() => spawnSync(host, ["5"], { shell: false }), { code: "ERR_INVALID_ARG_TYPE" });  // fixture-launcher-scan: control
        assert.throws(() => spawnLauncher(host.file, ["5"]), /not a launch description/);
        // a path cmd.exe cannot quote literally is refused, never written
        for (const bad of ['a"b.mjs', "a%PATH%b.mjs", "a\nb.mjs", "a\rb.mjs"]) {
            assert.throws(() => fixtureLauncher(d, "q", join(d, bad), "win32"), /cannot quote literally/, JSON.stringify(bad));
        }
        if (process.platform === "win32") {
            // control: an extensionless shebang file is not a program Windows starts (round 2's fixture form)
            const old = join(d, "old");
            writeFileSync(old, "#!/bin/sh\nexit 0\n");
            assert.ok(spawnSync(old, [], { shell: false }).error, "Windows cannot start an extensionless shebang file");
        }
    } finally {
        rmSync(d, { recursive: true, force: true });
    }
});

test("the wrapper program forwards a signal death as a signal death", { skip: process.platform === "win32" && "no signal death on Windows" }, () => {
    const d = mkdtempSync(join(tmpdir(), "wp-sig-"));
    try {
        const w = writeLoggingWrapper({ launcherDir: d, name: "w", script: join(d, "w.mjs"), log: join(d, "log"), target: process.execPath });
        const r = spawnLauncher(w, ["-e", "process.kill(process.pid, 'SIGKILL')"], { encoding: "utf8" });
        assert.equal(r.error, undefined, String(r.error));
        assert.equal(r.signal, "SIGKILL");
        assert.ok(wrapperModule({ log: "l", target: "t", silent: true }).indexOf("appendFileSync(") < 0);
    } finally {
        rmSync(d, { recursive: true, force: true });
    }
});

test("the marker verdict needs a logged compile of every route source", () => {
    const app = "/w/run/A";
    assert.deepEqual(ROUTE_SOURCES, ["app/layout.ps", "app/page.ps", "components/counter.ps"]);
    const full = `compile ${app}/app/layout.ps --sourcemap\ncompile ${app}/app/page.ps --sourcemap\n` +
        `compile ${app}/components/counter.ps -o ${app}/components/counter.client.js --quiet\n`;
    assert.deepEqual(markerVerdict(full, app), { reason: null, missing: [] });
    assert.deepEqual(markerVerdict("", app), { reason: "marker-empty", missing: [...ROUTE_SOURCES] });
    assert.deepEqual(markerVerdict(`compile ${app}/app/page.ps\n`, app), { reason: "marker-incomplete", missing: ["app/layout.ps", "components/counter.ps"] });
    // control: the island's precompile is required (the predev step must run the pip compiler too)
    assert.deepEqual(markerVerdict(full.split("\n").slice(0, 2).join("\n"), app).missing, ["components/counter.ps"]);
    // control: another tree's compile does not count (B's page is not A's)
    assert.equal(markerVerdict(full.replaceAll("/A/", "/B/"), app).reason, "marker-incomplete");
    // control: a path that merely CONTAINS the source name does not count
    assert.equal(markerVerdict(`compile ${app}/app/page.ps.bak ${app}/app/layout.ps ${app}/components/counter.ps\n`, app).reason, "marker-incomplete");
});

test("the freshness verdict: a clean stamp whose compiler inputs equal the head's, and the head's bytes", () => {
    const C = "0123456789abcdef0123456789abcdef01234567";
    const ok = { stamp: { commit: C, dirty: false }, rev: "HEAD", sameInputs: true, wheelSha: "w", localSha: "w" };
    assert.equal(freshnessVerdict(ok), null);
    assert.equal(freshnessVerdict({ ...ok, localSha: null }), null);  // no local release build to compare
    // controls: each broken fact is RED with its own message
    assert.match(freshnessVerdict(null), /no build stamp/);
    assert.match(freshnessVerdict({ ...ok, stamp: null }), /no build stamp/);
    assert.match(freshnessVerdict({ ...ok, stamp: { commit: "unknown", dirty: false } }), /names no commit/);
    assert.match(freshnessVerdict({ ...ok, stamp: { commit: C, dirty: true } }), /dirty tree/);
    assert.match(freshnessVerdict({ ...ok, stamp: { commit: C } }), /dirty tree/);  // a missing flag is not clean
    assert.match(freshnessVerdict({ ...ok, sameInputs: false }), /inputs differ from HEAD/);
    assert.match(freshnessVerdict({ ...ok, sameInputs: null }), /cannot be compared/);
    assert.match(freshnessVerdict({ ...ok, localSha: "other" }), /not the bytes of this head/);
});

test("the local-package rewrite pins every PythScribe package, and only those", () => {
    const specs = Object.fromEntries([...LOCAL_PACKAGES, PLATFORM_PACKAGE].map((n) => [n, `file:/p/${n.replace("/", "_")}.tgz`]));
    const pkg = { name: "app", dependencies: { next: "^16.2.9", react: "^19.2.0", pythscribe: "^0.2.10", "pyths-runtime": "^0.2.10", "next-plugin-pyths": "^0.2.10" } };
    const out = localPackageJson(pkg, specs);
    assert.equal(out.dependencies.next, "^16.2.9");  // control: third-party deps untouched
    assert.equal(out.dependencies.pythscribe, specs.pythscribe);
    assert.equal(out.overrides.pythscribe, "$pythscribe");  // npm: a direct dependency's override is `$name`
    assert.equal(out.overrides["vite-plugin-pyths"], specs["vite-plugin-pyths"]);  // transitive only
    assert.equal(out.overrides[PLATFORM_PACKAGE], specs[PLATFORM_PACKAGE]);
    assert.equal(pkg.dependencies.pythscribe, "^0.2.10");  // the input is not mutated
    const { [PLATFORM_PACKAGE]: _drop, ...partial } = specs;
    assert.throws(() => localPackageJson(pkg, partial), /no local spec/);
});

test("scrubNodeFromPath removes every directory that holds node, and keeps the rest in order", () => {
    const has = (d) => d === "/opt/node/bin" || d === "/usr/local/bin";
    assert.equal(scrubNodeFromPath("/opt/node/bin:/usr/bin::/usr/local/bin:/bin", has), "/usr/bin:/bin");
    assert.equal(scrubNodeFromPath("", has), "");
});

test("the oracle program is the page's own arithmetic and f-string", (t) => {
    const py = oracleProgram();
    assert.match(py, /count \+ 1/);
    assert.match(py, /count - 1/);
    assert.match(py, /f"Count: \{count\}"/);
    let out;
    try {
        out = execFileSync(process.env.PYTHON_ORACLE || "python3", ["-c", py], { encoding: "utf8" });
    } catch {
        t.skip("no python3 for the oracle");
        return;
    }
    assert.deepEqual(JSON.parse(out), ["Count: 0", "Count: 1", "Count: 2", "Count: 1"]);
});
