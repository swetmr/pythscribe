// Pure helpers for the web-parity DOM driver (`dom_parity.mjs`): no server, no browser.
//
// The driver scaffolds the same app three ways (A: `npm create pyths-app`, B: `pyths new`,
// C: `pyths new` on the vendored Node), installs and starts each with the pip launcher, and
// compares the post-hydration DOM of `/`. Everything here is deterministic and unit-tested
// by `lib.test.mjs`, with a planted-defect control for every rule.

import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { chmodSync, readdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { join, relative, sep } from "node:path";

/** Why a run went RED. `--expect-red <control>` maps each control to exactly one reason. */
export const REASONS = Object.freeze([
    "scaffold-mismatch",
    "install-failed",
    "server-timeout",
    "compile-red",
    "not-hydrated",
    "cpython-mismatch",
    "marker-empty",
    "marker-incomplete",
    "npm-route-used",
    "dom-mismatch",
    "compiler-not-head",
]);

/** Each control: what it plants, and the ONLY reason that counts as its RED. */
export const CONTROLS = Object.freeze({
    "scaffold-plant": "scaffold-mismatch",
    "dom-plant": "dom-mismatch",
    "npm-route": "marker-empty",
    "silent-wrapper": "marker-empty",
    "bogus-bin": "compile-red",
    "stale-compiler": "compiler-not-head",
});

/**
 * The exit code of a run. GREEN is 0 only when no control was requested. A control passes
 * (exit 0) only when the run went RED for exactly the control's reason, so a control step
 * can never pass vacuously (a GREEN run, or a RED for an unrelated reason, is a failure).
 */
export function exitCodeFor(expectRed, reason) {
    if (expectRed == null) return reason == null ? 0 : 1;
    if (!(expectRed in CONTROLS)) throw new Error(`unknown control ${JSON.stringify(expectRed)}`);
    return reason === CONTROLS[expectRed] ? 0 : 1;
}

/** sha256 of every file under `root`, keyed by POSIX relative path (the `diff -r` relation). */
export function treeHashes(root) {
    const out = {};
    const walk = (dir) => {
        for (const name of readdirSync(dir).sort()) {
            const p = join(dir, name);
            const st = statSync(p);
            if (st.isDirectory()) walk(p);
            else out[relative(root, p).split(sep).join("/")] = createHash("sha256").update(readFileSync(p)).digest("hex");
        }
    };
    walk(root);
    return out;
}

/** The first difference between two tree-hash maps, or null when byte-identical. */
export function treeDiff(a, b) {
    const keys = [...new Set([...Object.keys(a), ...Object.keys(b)])].sort();
    for (const k of keys) {
        if (!(k in a)) return `only in second: ${k}`;
        if (!(k in b)) return `only in first: ${k}`;
        if (a[k] !== b[k]) return `differs: ${k}`;
    }
    return null;
}

/**
 * Runs IN THE PAGE (passed to `page.evaluate`): the DOM as a plain tree. Every element is kept with all
 * its attributes and its COMPUTED style (`st`: every property `getComputedStyle` lists), so an application
 * style difference is seen however the CSS was delivered (a `<link>`, a `<style>`, an inline `style`).
 * Two things are not the rendered app and are left out, each for a stated reason:
 *   - the TEXT of a `<script>` (its element and attributes are kept): Next's flight payload and bootstrap,
 *     a transport of the tree the DOM itself shows, which embeds per-build module ids;
 *   - `<nextjs-portal>`: the dev overlay's shadow host (tooling UI, not the page).
 * Text nodes are whitespace-collapsed.
 */
export function serializeInPage() {
    const walk = (n) => {
        if (n.nodeType === 3) {
            if (n.parentNode && n.parentNode.nodeName === "SCRIPT") return null;
            const t = n.nodeValue.replace(/\s+/g, " ").trim();
            return t ? t : null;
        }
        if (n.nodeType !== 1 || n.tagName === "NEXTJS-PORTAL") return null;
        const a = [];
        for (const at of n.attributes) a.push([at.name, at.value]);
        const cs = getComputedStyle(n);
        const st = [];
        for (let i = 0; i < cs.length; i++) st.push([cs[i], cs.getPropertyValue(cs[i])]);
        st.sort((x, y) => (x[0] < y[0] ? -1 : x[0] > y[0] ? 1 : 0));
        const c = [];
        for (const ch of n.childNodes) {
            const r = walk(ch);
            if (r !== null) c.push(r);
        }
        return { t: n.tagName.toLowerCase(), a, st, c };
    };
    return walk(document.documentElement);
}

/**
 * Runs IN THE PAGE: true once React has hydrated the counter's button (React attaches its
 * `__reactFiber$<rand>` / `__reactProps$<rand>` keys to a node when it hydrates it; SSR
 * markup alone has neither).
 */
export function isHydratedInPage() {
    const b = document.querySelector("button");
    return !!b && Object.keys(b).some((k) => k.startsWith("__reactFiber$") || k.startsWith("__reactProps$"));
}

/** Runs IN THE PAGE: the counter's text (`p` inside `.counter`), or null. */
export function counterTextInPage() {
    const p = document.querySelector(".counter p");
    return p ? p.textContent : null;
}

/**
 * THE build-metadata table: the ONLY values the comparison normalises. Each entry is ONE exact (element,
 * attribute) pair and the exact value form the bundler or framework emits there, with the reason it differs
 * between three builds of the same app; a pair is matched as a pair (never a cross product of element and
 * attribute lists), and every other value (every other attribute of these elements, these attributes on every
 * other element) is compared verbatim. `lib.test.mjs` generates the negative controls from this table: an
 * application value of a listed pair that is not of the emitted form, every listed element with every
 * attribute not paired with it, and every listed attribute on every other element must stay distinct.
 */
const NEXT_ASSET = /^\/_next\/static\/[A-Za-z0-9_\-./%@~[\]()]+(\?v=\d+)?$/; // `/_next/static/<chunks|css|media|buildId>/<file>[?v=<ts>]`
export const BUILD_METADATA = Object.freeze([
    {
        tag: "script", attr: "src", form: NEXT_ASSET, to: "/_next/static/<asset>",
        why: "the page loads its JavaScript chunks by <script src>, and the bundler fingerprints chunk file names per build (dev adds ?v=<timestamp>)",
    },
    {
        tag: "link", attr: "href", form: NEXT_ASSET, to: "/_next/static/<asset>",
        why: "the page loads its stylesheets and preloads its chunks / fonts by <link href>, and the bundler fingerprints those file names per build (dev adds ?v=<timestamp>)",
    },
].map(Object.freeze));

/** One attribute of a `tag` element, normalised by the build-metadata table only; null never (nothing is dropped). */
export function normalizeAttr(tag, name, value) {
    const v = String(value);
    for (const m of BUILD_METADATA) {
        if (m.tag === tag && m.attr === name && m.form.test(v)) return [name, m.to];
    }
    return [name, v];
}

/**
 * THE one ordering entry (the table's counterpart for POSITION, not value): Next 16 streams a route's
 * `metadata` export into `<head>` as React hoistables (`<title>` and the `<meta name=...>` /
 * `<meta property=...>` tags it renders from that export) when the metadata resolves, so where they land
 * among the framework's own `<head>` children (its chunk scripts, its style and charset/viewport tags,
 * which are in the shell) is stream timing, not the application. Witness: two runs of one scaffold, A vs B
 * (S0), `html/head[0]/title[19]: <title> != <script>`, with the same 26 head children in both. Canonically
 * these streamed elements follow the rest of `<head>`, in their own relative order; their tags,
 * attributes and text are compared verbatim, the viewport `<meta>` (shell, not streamed) keeps its
 * place, and nothing outside `<head>` moves.
 */
export const STREAMED_METADATA = Object.freeze({
    parent: "head",
    isStreamed: (n) => typeof n !== "string" && (n.t === "title" ||
        (n.t === "meta" && n.a.some(([k, v]) => (k === "name" && v !== "viewport") || k === "property"))),
    why: "Next 16 streams the route's metadata (<title>, <meta name|property>) into <head> when it resolves; its position among the framework's head children is stream timing",
});

/** The canonical form of a serialized tree: normalised by the table, attributes sorted. Text and styles verbatim. */
export function canonicalTree(node) {
    if (typeof node === "string") return node;
    const a = node.a.map(([k, v]) => normalizeAttr(node.t, k, v));
    a.sort((x, y) => (x[0] < y[0] ? -1 : x[0] > y[0] ? 1 : 0));
    let c = node.c.map(canonicalTree);
    if (node.t === STREAMED_METADATA.parent) {
        c = [...c.filter((n) => !STREAMED_METADATA.isStreamed(n)), ...c.filter((n) => STREAMED_METADATA.isStreamed(n))];
    }
    return { t: node.t, a, st: node.st || [], c };
}

export function domDigest(tree) {
    return createHash("sha256").update(JSON.stringify(canonicalTree(tree))).digest("hex");
}

/** The path to the first difference between two serialized trees (after canonicalization), or null. */
export function domDiff(x, y, path = "html") {
    const a = canonicalTree(x);
    const b = canonicalTree(y);
    const go = (p, q, at) => {
        if (typeof p === "string" || typeof q === "string") {
            return p === q ? null : `${at}: text ${JSON.stringify(p)} != ${JSON.stringify(q)}`;
        }
        if (p.t !== q.t) return `${at}: <${p.t}> != <${q.t}>`;
        if (JSON.stringify(p.a) !== JSON.stringify(q.a)) return `${at}: attrs ${JSON.stringify(p.a)} != ${JSON.stringify(q.a)}`;
        if (JSON.stringify(p.st) !== JSON.stringify(q.st)) {
            const i = p.st.findIndex((x, k) => JSON.stringify(x) !== JSON.stringify(q.st[k]));
            return `${at}: computed style ${JSON.stringify(p.st[i] ?? null)} != ${JSON.stringify(q.st[i] ?? null)}`;
        }
        if (p.c.length !== q.c.length) return `${at}: ${p.c.length} children != ${q.c.length}`;
        for (let i = 0; i < p.c.length; i++) {
            const d = go(p.c[i], q.c[i], `${at}/${typeof p.c[i] === "string" ? "#text" : p.c[i].t}[${i}]`);
            if (d) return d;
        }
        return null;
    };
    return go(a, b, path);
}

const shq = (s) => `'${String(s).replace(/'/g, `'\\''`)}'`;

/**
 * THE launcher of every fake executable the driver and its tests start (REVIEW A1; the JavaScript twin of
 * `tools/evidence/factory.py::launcher`). Returns a launch description `{ file, command, args }` for the Node
 * module `script`, run under THIS Node:
 *  - `file`: an on-disk launcher, for consumers that start an executable BY PATH through the OS (Python's
 *    `subprocess`, which on Windows starts a batch file through `CreateProcess`; npm's `bin/` layout). Windows
 *    (`win32`): a one-line `<name>.cmd` (CreateProcess never reads a `#!` line and refuses an extensionless file
 *    with WinError 193); POSIX: an executable `#!/bin/sh` that execs Node.
 *  - `command` + `args`: how a NODE caller starts it with `shell: false` on every platform (`process.execPath`
 *    and the script). Node refuses to spawn a `.cmd`/`.bat` without a shell on Windows (EINVAL), so a Node caller
 *    never starts `file`. The description is an object, not a path: passing it to `spawnSync` as a command throws
 *    on every platform, so the Windows-only failure cannot hide on a POSIX run.
 */
export function fixtureLauncher(dir, name, script, platform = process.platform) {
    for (const p of [process.execPath, script]) {
        if (/["%\r\n]/.test(p)) throw new Error(`fixtureLauncher: a path a batch file cannot quote literally: ${JSON.stringify(p)}`);
    }
    let file;
    if (platform === "win32") {
        file = join(dir, `${name}.cmd`);
        writeFileSync(file, `@"${process.execPath}" "${script}" %*\r\n`);
    } else {
        file = join(dir, name);
        writeFileSync(file, `#!/bin/sh\nexec ${shq(process.execPath)} ${shq(script)} "$@"\n`);
        chmodSync(file, 0o755);
    }
    return Object.freeze({ file, command: process.execPath, args: Object.freeze([script]) });
}

/** Start a launch description (`fixtureLauncher`) with `args`, without a shell; `spawnSync`'s result. */
export function spawnLauncher(launch, args = [], opts = {}) {
    if (!launch || typeof launch.command !== "string" || !Array.isArray(launch.args)) {
        throw new TypeError("spawnLauncher: not a launch description from fixtureLauncher");
    }
    return spawnSync(launch.command, [...launch.args, ...args], { ...opts, shell: false });
}

/**
 * The logging wrapper's program (a Node ES module): one line per invocation (its argv, space-joined) appended
 * to `log`, then the real compiler `target` run with the same argv and stdio, and this process ends as it did
 * (its exit status, or its signal re-raised). `silent` omits the logging line (the silent-wrapper control).
 */
export function wrapperModule({ log, target, silent = false }) {
    return [
        'import { appendFileSync } from "node:fs";',
        'import { spawnSync } from "node:child_process";',
        "const args = process.argv.slice(2);",
        ...(silent ? [] : [`appendFileSync(${JSON.stringify(log)}, args.join(" ") + "\\n");`]),
        `const r = spawnSync(${JSON.stringify(target)}, args, { stdio: "inherit" });`,
        'if (r.error) { process.stderr.write(`wrapper: ${r.error.message}\\n`); process.exit(127); }',
        "if (r.signal) process.kill(process.pid, r.signal);",
        "process.exit(r.status);",
    ].join("\n") + "\n";
}

/**
 * A logging wrapper around `target`, startable on `platform`: its program is written to `script` and started
 * through `fixtureLauncher` as `<launcherDir>/<name>` (`.cmd` on Windows). Returns the launch description.
 */
export function writeLoggingWrapper({ launcherDir, name, script, log, target, silent = false, platform = process.platform }) {
    writeFileSync(script, wrapperModule({ log, target, silent }));
    return fixtureLauncher(launcherDir, name, script, platform);
}

/**
 * The `.ps` files the scaffold's `/` route reaches: the root layout and the page (compiled live by the
 * loader) and the counter island (precompiled by the app's own `predev` step to `.client.js`).
 */
export const ROUTE_SOURCES = Object.freeze(["app/layout.ps", "app/page.ps", "components/counter.ps"]);

/**
 * The freshness verdict of the compiler under test (null = fresh), from `freshnessFacts`: a readable,
 * clean build stamp, whose commit has the same compiler inputs as the head under test (`sameInputs`),
 * and the same bytes as that head's own release build when there is one (`localSha`).
 */
export function freshnessVerdict(f) {
    if (!f || !f.stamp) return "the compiler reports no build stamp (`pyths build-info`)";
    if (!/^[0-9a-f]{40}$/.test(String(f.stamp.commit))) return `the compiler's build stamp names no commit (${JSON.stringify(f.stamp.commit)})`;
    if (f.stamp.dirty !== false) return `the compiler was built from a dirty tree (commit ${f.stamp.commit})`;
    if (f.sameInputs !== true) {
        return `the compiler was built from ${f.stamp.commit}, whose compiler inputs ${f.sameInputs === false ? "differ from" : "cannot be compared with"} ${f.rev}'s`;
    }
    if (f.localSha != null && f.localSha !== f.wheelSha) return "the wheel's compiler is not the bytes of this head's release build";
    return null;
}

/**
 * The marker verdict for one app: null when the log names a compile of every source (relative to
 * `appDir`); otherwise `marker-empty` (no compile logged) or `marker-incomplete`.
 */
export function markerVerdict(logText, appDir, sources = ROUTE_SOURCES) {
    const lines = String(logText || "").split("\n").filter((l) => l.trim() !== "");
    if (lines.length === 0) return { reason: "marker-empty", missing: [...sources] };
    const root = appDir.split(sep).join("/").replace(/\/$/, "");
    const missing = sources.filter((rel) => !lines.some((l) => l.split(" ").includes(`${root}/${rel}`)));
    return missing.length ? { reason: "marker-incomplete", missing } : { reason: null, missing: [] };
}

/** The local npm packages the app's dependency graph names, in install order. */
export const LOCAL_PACKAGES = Object.freeze(["pyths-runtime", "vite-plugin-pyths", "next-plugin-pyths", "pythscribe"]);
export const PLATFORM_PACKAGE = "@pythscribe/cli-linux-x64";

/**
 * The package.json of a scaffolded app with the PythScribe packages pointed at local tarballs
 * (heads not yet on the registry). Applied IDENTICALLY to A, B and C after their tree parity is
 * asserted. Direct dependencies take the `file:` spec; `overrides` pin the transitive copies
 * (a direct dependency's override must be `$<name>`, npm's rule).
 */
export function localPackageJson(pkg, specs) {
    const out = JSON.parse(JSON.stringify(pkg));
    const deps = out.dependencies || {};
    const overrides = {};
    for (const name of [...LOCAL_PACKAGES, PLATFORM_PACKAGE]) {
        if (!(name in specs)) throw new Error(`no local spec for ${name}`);
        if (name in deps) {
            deps[name] = specs[name];
            overrides[name] = `$${name}`;
        } else {
            overrides[name] = specs[name];
        }
    }
    out.dependencies = deps;
    out.overrides = overrides;
    return out;
}

/** PATH without any directory that holds a `node` executable (the C tree's node-absent state). */
export function scrubNodeFromPath(pathValue, hasNode) {
    return String(pathValue || "")
        .split(":")
        .filter((d) => d !== "" && !hasNode(d))
        .join(":");
}

/** The clicks the driver performs on the counter, and the Python the oracle evaluates for them. */
export const CLICKS = Object.freeze(["Increment", "Increment", "Decrement"]);

export function oracleProgram() {
    // The scaffold page's own expressions: `count + 1`, `count - 1`, `f"Count: {count}"`.
    return [
        "import json",
        "count = 0",
        "out = [f\"Count: {count}\"]",
        `for b in ${JSON.stringify(CLICKS)}:`,
        "    count = count + 1 if b == 'Increment' else count - 1",
        "    out.append(f\"Count: {count}\")",
        "print(json.dumps(out))",
    ].join("\n");
}
