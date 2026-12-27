#!/usr/bin/env node
// Web-parity DOM + compiler-provenance E2E (load-isolated: its own nightly job, never the merge gate).
//
//   node tests/e2e/web_parity/dom_parity.mjs --wheel dist_whl/pythscribe-*.whl --work /tmp/wp \
//        [--packages local|registry] [--expect-red <control>] [--report out.json]
//
// A  `npm create pyths-app` (the scaffolder packed from this checkout)
// B  `pyths new` (base wheel, system Node)
// C  `pyths new` (wheel + nodejs-wheel-binaries, every PATH dir holding `node` removed)
// must scaffold byte-identical trees; then each is installed with `pyths install`, started with
// `pyths dev`, and the post-hydration DOM of `/` (before and after a fixed click sequence) must
// be identical across A/B/C. The compiler `pyths dev` hands the plugin is a logging wrapper
// around the wheel's own bundled binary (entered through PYTHSCRIBE_PYTHS -> find_pyths ->
// PYTHS_BIN), so its log proves the pip compiler compiled every `.ps` the route reaches. In
// `--packages local` mode the npm platform binary is staged behind a second wrapper whose log
// must stay empty (the npm fallback never ran).
//
// The app is the scaffold exactly as generated: a server page and layout compiled live by the loader,
// and a `"use client"` island (`components/counter.ps`) the app's own `predev` step precompiles to
// `.client.js` with the compiler `pyths dev` exports (PYTHS_BIN), so all three route sources go through
// the marker. Freshness: the wheel's compiler must carry a clean build stamp (`pyths build-info`) whose
// commit has the same compiler inputs as `--repo`'s HEAD, and, when `--repo` has a release build, the
// same bytes.
//
// Controls (`--expect-red`, exit 0 only on a RED with the control's own reason):
//   scaffold-plant  one byte appended to B's app/page.ps before the tree diff   -> scaffold-mismatch
//   dom-plant       C's page text changed after the tree diff                    -> dom-mismatch
//   npm-route       servers started with `pyths npm run dev` (no PYTHS_BIN)       -> marker-empty
//   silent-wrapper  the pip wrapper execs without logging                        -> marker-empty
//   bogus-bin       PYTHSCRIBE_PYTHS and PYTHS_BIN name a missing file           -> compile-red
//   stale-compiler  the freshness check compares with an older head (--stale-rev) -> compiler-not-head

import { execFileSync, spawn, spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { appendFileSync, copyFileSync, existsSync, mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { createServer } from "node:net";
import { basename, dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import {
    CLICKS, CONTROLS, PLATFORM_PACKAGE, ROUTE_SOURCES, canonicalTree, counterTextInPage, domDiff,
    domDigest, exitCodeFor, freshnessVerdict, isHydratedInPage, localPackageJson, markerVerdict, oracleProgram,
    scrubNodeFromPath, serializeInPage, treeDiff, treeHashes, writeLoggingWrapper,
} from "./lib.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));

function parseArgs(argv) {
    const o = { app: "scaffold", packages: "local", python: "python3", oracle: "python3", repo: resolve(HERE, "..", "..", ".."), timeout: 240, staleRev: "226784b48" };
    for (let i = 0; i < argv.length; i++) {
        const k = argv[i];
        const v = () => {
            if (i + 1 >= argv.length) throw new Error(`${k} needs a value`);
            return argv[++i];
        };
        if (k === "--wheel") o.wheel = resolve(v());
        else if (k === "--work") o.work = resolve(v());
        else if (k === "--repo") o.repo = resolve(v());
        else if (k === "--packages") o.packages = v();
        else if (k === "--app") o.app = v();
        else if (k === "--expect-red") o.expectRed = v();
        else if (k === "--report") o.report = resolve(v());
        else if (k === "--python") o.python = v();
        else if (k === "--oracle-python") o.oracle = v();
        else if (k === "--scaffolder-tgz") o.scaffolderTgz = resolve(v());
        else if (k === "--timeout") o.timeout = Number(v());
        else if (k === "--stale-rev") o.staleRev = v();
        else throw new Error(`unknown argument ${k}`);
    }
    if (!o.wheel || !o.work) throw new Error("--wheel and --work are required");
    if (!["local", "registry"].includes(o.packages)) throw new Error("--packages must be local or registry");
    if (o.app !== "scaffold") throw new Error("--app must be scaffold (the scaffold is the island pattern)");
    if (o.expectRed != null && !(o.expectRed in CONTROLS)) {
        throw new Error(`--expect-red must be one of ${Object.keys(CONTROLS).join(", ")}`);
    }
    return o;
}

class Red extends Error {
    constructor(reason, detail) {
        super(`${reason}: ${detail}`);
        this.reason = reason;
    }
}

const log = (...a) => console.log("[web-parity]", ...a);

function run(cmd, args, opts = {}) {
    const r = spawnSync(cmd, args, { encoding: "utf8", maxBuffer: 64 << 20, ...opts });
    if (r.error) throw r.error;
    return r;
}

function must(cmd, args, opts = {}, reason = "install-failed") {
    const r = run(cmd, args, opts);
    if (r.status !== 0) {
        throw new Red(reason, `${basename(cmd)} ${args.join(" ")} exited ${r.status}\n${(r.stdout || "").slice(-2000)}\n${(r.stderr || "").slice(-4000)}`);
    }
    return r;
}

const sha256 = (p) => createHash("sha256").update(readFileSync(p)).digest("hex");
const hasNode = (d) => existsSync(join(d, "node"));

function loadPlaywright(repo) {
    const tries = [join(repo, "tests", "e2e", "package.json"), join(HERE, "package.json")];
    for (const t of tries) {
        try {
            return createRequire(t)("playwright");
        } catch { /* next */ }
    }
    return createRequire(import.meta.url)("playwright");
}

function freePort() {
    return new Promise((res, rej) => {
        const s = createServer();
        s.unref();
        s.on("error", rej);
        s.listen(0, "127.0.0.1", () => {
            const { port } = s.address();
            s.close(() => res(port));
        });
    });
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** venv with the wheel installed (C adds the vendored Node). Reused across runs of one job. */
function venv(o, dir, withNode) {
    const stamp = join(dir, ".wheel-sha256");
    const want = sha256(o.wheel) + (withNode ? "+node" : "");
    if (existsSync(stamp) && readFileSync(stamp, "utf8") === want) return dir;
    rmSync(dir, { recursive: true, force: true });
    must(o.python, ["-m", "venv", dir]);
    must(join(dir, "bin", "pip"), ["install", "-q", "--no-index", "--no-deps", o.wheel]);
    if (withNode) must(join(dir, "bin", "pip"), ["install", "-q", "nodejs-wheel-binaries"]);
    writeFileSync(stamp, want);
    return dir;
}

/** The wheel's own bundled compiler, as that venv resolves it (env override removed). */
function bundledBinary(venvDir) {
    const env = { ...process.env };
    delete env.PYTHSCRIBE_PYTHS;
    const r = must(join(venvDir, "bin", "python"), ["-I", "-c", "from pythscribe.build import bundled_pyths; print(bundled_pyths() or '')"], { env });
    const p = r.stdout.trim();
    if (!p || !existsSync(p)) throw new Red("install-failed", `the wheel in ${venvDir} carries no bundled compiler`);
    return p;
}

/** `npm pack` into a fresh directory; the one tarball it holds (prepack scripts may print to stdout). */
function npmPack(dir, out) {
    rmSync(out, { recursive: true, force: true });
    mkdirSync(out, { recursive: true });
    must("npm", ["pack", "--pack-destination", out], { cwd: dir });
    const tgz = readdirSync(out).filter((f) => f.endsWith(".tgz"));
    if (tgz.length !== 1) throw new Red("install-failed", `npm pack in ${dir} left ${tgz.length} tarballs`);
    return join(out, tgz[0]);
}

function packLocal(o, out) {
    mkdirSync(out, { recursive: true });
    const dirs = {
        "pyths-runtime": join(o.repo, "runtime"),
        "vite-plugin-pyths": join(o.repo, "packages", "vite-plugin-pyths"),
        "next-plugin-pyths": join(o.repo, "packages", "next-plugin-pyths"),
        pythscribe: join(o.repo, "npm", "pythscribe"),
    };
    const specs = {};
    for (const [name, dir] of Object.entries(dirs)) {
        specs[name] = `file:${npmPack(dir, join(out, name))}`;
    }
    return specs;
}

/** The npm platform package, staged locally with a logging wrapper as its binary. */
function stagePlatformPackage(o, out, target, npmLog) {
    const src = join(o.repo, "npm", PLATFORM_PACKAGE);
    const dst = join(out, "cli-linux-x64");
    rmSync(dst, { recursive: true, force: true });
    mkdirSync(join(dst, "bin"), { recursive: true });
    copyFileSync(join(src, "package.json"), join(dst, "package.json"));
    if (existsSync(join(src, "LICENSE.md"))) copyFileSync(join(src, "LICENSE.md"), join(dst, "LICENSE.md"));
    // the package's binary is `bin/pyths` (this package's layout); the wrapper's program stays outside the package
    writeLoggingWrapper({ launcherDir: join(dst, "bin"), name: "pyths", script: join(out, "npm-wrapper.mjs"), log: npmLog, target });
    return `file:${dst}`;
}

/**
 * The freshness facts of the compiler under test: its build stamp (`pyths build-info`), whether that
 * commit's compiler inputs equal `rev`'s (the stamp's own input set), and the sha256 of `--repo`'s
 * release build when there is one.
 */
function freshnessFacts(o, bin, rev) {
    const r = run(bin, ["build-info"]);
    let stamp = null;
    try { stamp = JSON.parse(r.stdout.trim().split("\n").pop()); } catch { /* unreadable: the verdict says so */ }
    let sameInputs = null;
    if (stamp && /^[0-9a-f]{40}$/.test(stamp.commit || "")) {
        const d = run("git", ["-C", o.repo, "diff", "--quiet", stamp.commit, rev, "--", ...STAMP_INPUTS]);
        sameInputs = d.status === 0 ? true : d.status === 1 ? false : null;
    }
    const local = join(o.repo, "target", "release", "pyths");
    return { stamp, rev, sameInputs, wheelSha: sha256(bin), localSha: existsSync(local) ? sha256(local) : null };
}
// the paths whose change re-stamps a build (crates/pyths_cli/build_stamp.rs: `dirty`)
const STAMP_INPUTS = ["crates", "runtime", ".cargo", "Cargo.toml", "Cargo.lock"];

function scaffold(o, root, venvB, venvC, scrubbedPath) {
    rmSync(root, { recursive: true, force: true });
    for (const d of ["A", "B", "C", "tmpA", "tmpB", "tmpC"]) mkdirSync(join(root, d), { recursive: true });
    let tgz = o.scaffolderTgz;
    if (!tgz) {
        tgz = npmPack(join(o.repo, "packages", "create-pyths-app"), join(o.work, "scaffolder"));
    }
    must("npx", ["-y", `--package=${tgz}`, "create-pyths-app", "app"], { cwd: join(root, "tmpA") }, "scaffold-mismatch");
    must(join(venvB, "bin", "pyths"), ["new", "app"], { cwd: join(root, "tmpB") }, "scaffold-mismatch");
    must(join(venvC, "bin", "pyths"), ["new", "app"], { cwd: join(root, "tmpC"), env: { ...process.env, PATH: scrubbedPath } }, "scaffold-mismatch");
    const apps = {};
    for (const t of ["A", "B", "C"]) {
        rmSync(join(root, t), { recursive: true, force: true });
        execFileSync("mv", [join(root, `tmp${t}`, "app"), join(root, t)]);
        apps[t] = join(root, t);
    }
    return apps;
}

async function startAndProbe(o, t, appDir, venvDir, env, mode, pw, logs, refS0 = null) {
    const port = await freePort();
    const serverLog = join(logs, `${t}.server.log`);
    writeFileSync(serverLog, "");
    const args = mode === "npm-route" ? ["npm", "run", "dev"] : ["dev"];
    const child = spawn(join(venvDir, "bin", "pyths"), args, {
        cwd: appDir,
        env: { ...env, PORT: String(port), NEXT_TELEMETRY_DISABLED: "1" },
        detached: true,
        stdio: ["ignore", "pipe", "pipe"],
    });
    const sink = (b) => appendFileSync(serverLog, b);
    child.stdout.on("data", sink);
    child.stderr.on("data", sink);
    let exited = null;
    child.on("exit", (code) => { exited = code; });
    const url = `http://localhost:${port}/`;  // the dev server serves its HMR/dev resources to localhost only
    const stop = async () => {
        try { process.kill(-child.pid, "SIGTERM"); } catch { /* gone */ }
        for (let i = 0; i < 40 && exited === null; i++) await sleep(250);
        try { process.kill(-child.pid, "SIGKILL"); } catch { /* gone */ }
    };
    try {
        const deadline = Date.now() + o.timeout * 1000;
        let status = null;
        while (Date.now() < deadline) {
            if (exited !== null) break;
            try {
                const r = await fetch(url, { signal: AbortSignal.timeout(120000) });
                status = r.status;
                await r.text();
                break;
            } catch { await sleep(1000); }
        }
        const tail = () => readFileSync(serverLog, "utf8").slice(-3000);
        if (status === null) {
            if (exited !== null) throw new Red("compile-red", `${t}: the dev server exited ${exited}\n${tail()}`);
            throw new Red("server-timeout", `${t}: no response from ${url} in ${o.timeout}s\n${tail()}`);
        }
        if (status !== 200) throw new Red("compile-red", `${t}: GET / -> ${status}\n${tail()}`);
        const browser = await pw.chromium.launch();
        try {
            const page = await browser.newPage();
            await page.goto(url, { waitUntil: "load", timeout: o.timeout * 1000 });
            try {
                await page.waitForFunction(isHydratedInPage, null, { timeout: 120000 });
            } catch {
                throw new Red("not-hydrated", `${t}: the counter button never hydrated\n${tail()}`);
            }
            const s0 = await page.evaluate(serializeInPage);
            if (refS0) {
                // compared before any click: a divergent tree may not even have the buttons to click
                const d = domDiff(refS0, s0);
                if (d) {
                    // both canonical trees beside the server logs, so a mismatch can be read, not guessed
                    writeFileSync(join(logs, `S0.A-vs-${t}.json`), JSON.stringify({ A: canonicalTree(refS0), [t]: canonicalTree(s0) }, null, 1) + "\n");
                    throw new Red("dom-mismatch", `A vs ${t} (S0): ${d}`);
                }
            }
            const counts = [await page.evaluate(counterTextInPage)];
            for (const b of CLICKS) {
                const before = counts[counts.length - 1];
                try {
                    await page.getByRole("button", { name: b, exact: true }).click({ timeout: 15000 });
                } catch {
                    throw new Red("dom-mismatch", `${t}: the page has no "${b}" button to click`);
                }
                await page.waitForFunction((prev) => {
                    const p = document.querySelector(".counter p");
                    return !!p && p.textContent !== prev;
                }, before, { timeout: 30000 }).catch(() => {});
                counts.push(await page.evaluate(counterTextInPage));
            }
            const s1 = await page.evaluate(serializeInPage);
            const title = await page.title();
            const description = await page.evaluate(() => document.querySelector('meta[name="description"]')?.content ?? null);
            return { s0, s1, counts, title, description, port };
        } finally {
            await browser.close();
        }
    } finally {
        await stop();
    }
}

async function main() {
    // The job's runner is Linux (the staged npm platform package is `cli-linux-x64`, the venvs' scripts are in
    // `bin/`); on another host the driver refuses loudly instead of staging a package that host cannot run.
    if (process.platform !== "linux") throw new Error(`dom_parity runs on Linux only (this host: ${process.platform})`);
    const o = parseArgs(process.argv.slice(2));
    const t0 = Date.now();
    const control = o.expectRed ?? null;
    mkdirSync(o.work, { recursive: true });
    const root = join(o.work, "run");
    const logs = join(o.work, "logs");
    rmSync(logs, { recursive: true, force: true });
    mkdirSync(logs, { recursive: true });
    const report = { control, app: o.app, packages: o.packages, rows: [], reason: null, detail: null };
    try {
        const scrubbedPath = scrubNodeFromPath(process.env.PATH, hasNode);
        if (run("sh", ["-c", "command -v node"], { env: { ...process.env, PATH: scrubbedPath } }).status === 0) {
            throw new Error("precondition: node is still on the scrubbed PATH");
        }
        log("venvs");
        const venvB = venv(o, join(o.work, "venvB"), false);
        const venvC = venv(o, join(o.work, "venvC"), true);
        const pipBin = bundledBinary(venvB);
        if (sha256(bundledBinary(venvC)) !== sha256(pipBin)) throw new Red("install-failed", "venv B and C carry different compilers");
        report.pipBinarySha256 = sha256(pipBin);
        const fresh = freshnessFacts(o, pipBin, control === "stale-compiler" ? o.staleRev : "HEAD");
        const fv = freshnessVerdict(fresh);
        report.freshness = { ...fresh, verdict: fv };
        report.rows.push({ id: "compiler.fresh", value: fv === null, why: fv });
        if (fv) throw new Red("compiler-not-head", fv);

        log("scaffold A/B/C");
        const apps = scaffold(o, root, venvB, venvC, scrubbedPath);
        if (control === "scaffold-plant") appendFileSync(join(apps.B, "app", "page.ps"), "\n");
        const hA = treeHashes(apps.A);
        for (const t of ["B", "C"]) {
            const d = treeDiff(hA, treeHashes(apps[t]));
            report.rows.push({ id: `scaffold.A==${t}`, value: d === null });
            if (d) throw new Red("scaffold-mismatch", `A vs ${t}: ${d}`);
        }
        if (control === "dom-plant") {
            const p = join(apps.C, "components", "counter.ps");
            const src = readFileSync(p, "utf8");
            if (!src.includes('"Increment")')) throw new Error(`dom-plant: no Increment label in ${p}`);
            writeFileSync(p, src.replace('"Increment")', '"Increment!")'));
        }

        const npmLog = join(logs, "npm.log");
        writeFileSync(npmLog, "");
        if (o.packages === "local") {
            log("local packages");
            const specs = packLocal(o, join(o.work, "pkgs"));
            specs[PLATFORM_PACKAGE] = stagePlatformPackage(o, join(o.work, "pkgs"), pipBin, npmLog);
            for (const t of ["A", "B", "C"]) {
                const pj = join(apps[t], "package.json");
                writeFileSync(pj, JSON.stringify(localPackageJson(JSON.parse(readFileSync(pj, "utf8")), specs), null, 2) + "\n");
            }
        }

        const oracle = JSON.parse(must(o.oracle, ["-c", oracleProgram()]).stdout);
        const pw = loadPlaywright(o.repo);
        const results = {};
        for (const t of ["A", "B", "C"]) {
            const venvDir = t === "C" ? venvC : venvB;
            const env = { ...process.env };
            delete env.PYTHS_BIN;
            delete env.PYTHS_DEV_BIN;
            if (t === "C") env.PATH = scrubbedPath;
            log(`install ${t}`);
            must(join(venvDir, "bin", "pyths"), ["install", "--no-audit", "--no-fund"], { cwd: apps[t], env });
            const pipLog = join(logs, `${t}.pip.log`);
            writeFileSync(pipLog, "");
            const wrapper = writeLoggingWrapper({
                launcherDir: o.work, name: `pip-wrapper-${t}`, script: join(o.work, `pip-wrapper-${t}.mjs`),
                log: pipLog, target: pipBin, silent: control === "silent-wrapper",
            });
            if (control === "bogus-bin") {
                env.PYTHSCRIBE_PYTHS = join(o.work, "no-such-dir", "pyths");
                env.PYTHS_BIN = env.PYTHSCRIBE_PYTHS;
            } else {
                env.PYTHSCRIBE_PYTHS = wrapper.file;  // started by Python's subprocess, by path
            }
            log(`start ${t}`);
            const r = await startAndProbe(o, t, apps[t], venvDir, env, control === "npm-route" ? "npm-route" : "dev", pw, logs, results.A?.s0 ?? null);
            results[t] = r;
            const s0 = domDigest(r.s0);
            const s1 = domDigest(r.s1);
            report.rows.push(
                { id: `${t}.title`, value: r.title },
                { id: `${t}.description`, value: r.description },
                { id: `${t}.dom.S0`, value: s0 },
                { id: `${t}.dom.S1`, value: s1 },
            );
            r.counts.forEach((c, i) => report.rows.push({ id: `${t}.counter.${i}`, value: c, cpython: oracle[i], equal: c === oracle[i] }));
            const bad = r.counts.findIndex((c, i) => c !== oracle[i]);
            const mv = markerVerdict(readFileSync(pipLog, "utf8"), apps[t], ROUTE_SOURCES);
            report.rows.push({ id: `${t}.marker`, value: mv.reason ?? "ok", missing: mv.missing });
            if (mv.reason) throw new Red(mv.reason, `${t}: the pip compiler did not compile ${mv.missing.join(", ")}`);
            if (bad >= 0) throw new Red("cpython-mismatch", `${t}: counter[${bad}] ${JSON.stringify(r.counts[bad])} != CPython ${JSON.stringify(oracle[bad])}`);
        }
        const npmLines = readFileSync(npmLog, "utf8").trim();
        report.rows.push({ id: "npm-route.unused", value: npmLines === "" });
        if (npmLines) throw new Red("npm-route-used", `the npm platform binary compiled:\n${npmLines.slice(0, 2000)}`);
        for (const t of ["B", "C"]) {
            for (const s of ["s0", "s1"]) {
                const d = domDiff(results.A[s], results[t][s]);
                report.rows.push({ id: `dom.A==${t}.${s.toUpperCase()}`, value: d === null });
                if (d) throw new Red("dom-mismatch", `A vs ${t} (${s.toUpperCase()}): ${d}`);
            }
        }
        report.canonicalS0 = canonicalTree(results.A.s0);
        log("GREEN: A == B == C (scaffold, post-hydration DOM before/after clicks); the pip compiler compiled every route source");
    } catch (e) {
        if (!(e instanceof Red)) throw e;
        report.reason = e.reason;
        report.detail = e.message;
        log(`RED (${e.reason}): ${e.message}`);
    } finally {
        report.wallSeconds = (Date.now() - t0) / 1000;
        if (o.report) writeFileSync(o.report, JSON.stringify(report, null, 2) + "\n");
    }
    const code = exitCodeFor(control, report.reason);
    if (control) log(code === 0 ? `control ${control}: RED as required (${report.reason})` : `control ${control}: did NOT go RED with ${CONTROLS[control]} (got ${report.reason ?? "GREEN"})`);
    process.exitCode = code;
}

main().catch((e) => {
    console.error(e && e.stack ? e.stack : e);
    process.exitCode = 2;
});
