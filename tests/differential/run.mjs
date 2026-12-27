// Differential test corpus runner. For each entry in
// tests/differential/cpython_corpus.json PLUS every standing corpus in
// tests/differential/corpus.d/*.json (E7: the blindspot probe corpus and
// future class-guard corpora), runs the same expression through CPython
// and PythScribe and asserts outputs match.
//
//   1. CPython:    `python -c "<setup>; print(repr(<expr>))"`
//   2. PythScribe: emit a tiny .ps file → compile → rewrite imports
//                  to absolute file:// URLs → run via Node
//
// Run:  node tests/differential/run.mjs
//
// CI runs the same rows in parallel (shards.mjs):
//   node run.mjs --leg <k>/<legs> --records <dir>   one job: its slices side by side, one record per slice
//   node run.mjs --slice <s>/<slices> --record <f>  one slice: runs and scores its rows, writes the record
//   node run.mjs --verdict <dir> --legs <json>      scores EVERY row from the records, then the decimal gate;
//                                                   <json>: {"result", "outputs": {"leg<k>": <writer id>}}

import { execFileSync, spawnSync } from "node:child_process";
import { promises as fs, mkdirSync, rmSync, writeFileSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { ORACLE_DISPLAY, spawnOracle, spawnOracleProgram, execOracle } from "./oracle_python.mjs";
// DIFFKIT: the rewiring moved verbatim to rewire.mjs (one function for run.mjs and the toolkit's compile lane)
import { rewireImports as rewireImportsAt } from "./rewire.mjs";
import { canonErange, RUNTIME_ERANGE_TEXT } from "./erange_canon.mjs";
import { SLICES, LEGS, parsePart, inSlice, commitOf, digestOf, writeRecord, runLeg, parseLegs, readRecords, checkRecords, legTimes }
    from "./shards.mjs";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const REPO_ROOT = path.resolve(__dirname, "..", "..");
const CORPUS_PATH = path.join(__dirname, "cpython_corpus.json");
const SCRATCH = path.join(REPO_ROOT, "target", "differential");
const PYTHS_BIN = process.env.PYTHS_BIN || path.join(REPO_ROOT, "target", "release",
    process.platform === "win32" ? "pyths.exe" : "pyths");
const rewireImports = (jsSource) => rewireImportsAt(jsSource, REPO_ROOT);

mkdirSync(SCRATCH, { recursive: true });

// E7 multi-corpus loader, r2 (review blocker 4): the main corpus + every
// corpus.d arm PINNED by corpus.d/MANIFEST.json — the corpus.d RATCHET.
// NOTHING about corpus.d is best-effort: a missing directory, a missing
// manifest, a read/parse error, a corpus file absent from the manifest, a
// row-count drift, an unlisted `_skip`/`_xfail` row, or a stale listed skip
// or xfail ALL fail RED. A standing corpus committed today cannot silently
// disappear or shrink tomorrow (r1 swallowed every corpus.d read error as "no
// dir" and let arbitrary `_skip` shrink the denominator).
//
// #599: two ways to pin a known-RED row, both manifest-listed ratchet edits:
//   `_xfail: "<reason + #issue>"` (manifest `xfails`) -- the row RUNS and must
//       still MISMATCH CPython (a value difference, or a loud pyths compile /
//       node failure). A row that now MATCHES is an XPASS and fails RED: the
//       divergence went away (a fix, or a masking change), so the pin must be
//       removed deliberately. CPython itself failing on an xfail row is RED too
//       (nothing was compared). Every known divergence is pinned this way.
//   `_skip: "<reason>"` (manifest `skips`) -- the row is NOT scored. Only for a
//       row that cannot run at all; a known divergence is never a skip.
//       g1r2 (Codex r1 B3): a skip is SELF-CHECKING, re-verified every run --
//       the row's oracle side is executed, and a skip CPython runs to
//       completion is SKIP-RUNNABLE, RED: it can be compared, so it must
//       become a normal row (pythscribe matches) or an `_xfail` (it differs
//       or fails loudly). A skip whose fix landed can no longer stay hidden.
// host_libm.json: the last digit of some float literals is decided by the host's C maths library (sin, exp, pow, ...), not
// by CPython. The file lists each such place in a row with the value every recorded library prints there. A row that
// differs from CPython passes only when every difference is at a listed place where BOTH sides hold a listed value; there
// is no tolerance, and all other text is compared as in any row. Such a row is LISTED. A place where the recorded
// libraries agree accepts nothing. host_libm.py derives the places from the corpus, and its `--check` holds the file to it.
const CORPUS_D = path.join(__dirname, "corpus.d");
const MANIFEST_PATH = path.join(CORPUS_D, "MANIFEST.json");
const HOST_LIBM_PATH = path.join(__dirname, "host_libm.json");
function corpusFail(msg) {
    console.error(`[diff] corpus.d ratchet: ${msg}`);
    process.exit(1);
}
let manifest;
try {
    manifest = JSON.parse(await fs.readFile(MANIFEST_PATH, "utf8"));
} catch (e) {
    corpusFail(`cannot read ${MANIFEST_PATH} (${e.message}) — the manifest is REQUIRED`);
}
const manifestCorpora = manifest.corpora ?? corpusFail("MANIFEST.json has no `corpora` object");

// Every .json in corpus.d (other than the manifest) must be listed, and
// every listed corpus must exist — both directions of the ratchet.
const onDisk = (await fs.readdir(CORPUS_D)).filter(n => n.endsWith(".json") && n !== "MANIFEST.json");
for (const f of onDisk) {
    if (!(f in manifestCorpora)) corpusFail(`corpus.d/${f} is not listed in MANIFEST.json`);
}
for (const f of Object.keys(manifestCorpora)) {
    if (!onDisk.includes(f)) corpusFail(`MANIFEST.json lists corpus.d/${f}, which does not exist`);
}

// #518: the MAIN corpus is pinned like every corpus.d arm (rows / skips / xfails), from the manifest's `main` entry.
// It used to load with pin = null, so a dropped row was GREEN. A manifest without the pin fails closed.
const mainPin = manifest.main ?? corpusFail("MANIFEST.json has no `main` pin for cpython_corpus.json (rows / skips / xfails)");
if (!Number.isInteger(mainPin.rows) || mainPin.rows <= 0) corpusFail("MANIFEST.json `main.rows` must be a positive integer");
const corpusFiles = [["cpython_corpus.json", CORPUS_PATH, mainPin]];
for (const f of Object.keys(manifestCorpora).sort()) {
    corpusFiles.push([`corpus.d/${f}`, path.join(CORPUS_D, f), manifestCorpora[f]]);
}

const corpus = [];
const seenIds = new Set();
const perCorpus = new Map();
for (const [label, file, pin] of corpusFiles) {
    const entries = JSON.parse(await fs.readFile(file, "utf8"));
    if (!Array.isArray(entries) || entries.length === 0) {
        corpusFail(`${label} is empty or not an array`);
    }
    if (pin && entries.length !== pin.rows) {
        corpusFail(`${label} has ${entries.length} rows, MANIFEST.json pins ${pin.rows} — `
            + `update the manifest ONLY with a deliberate corpus change`);
    }
    const allowedSkips = new Set(pin?.skips ?? []);
    const allowedXfails = new Set(pin?.xfails ?? []);
    const seenSkips = new Set();
    const seenXfails = new Set();
    for (const id of allowedSkips) {
        if (allowedXfails.has(id)) corpusFail(`${label}: manifest lists ${id} as BOTH a skip and an xfail`);
    }
    for (const e of entries) {
        if (!e.id || seenIds.has(e.id)) {
            corpusFail(`missing/duplicate id ${JSON.stringify(e.id)} in ${label}`);
        }
        if ("_skip" in e && "_xfail" in e) {
            corpusFail(`${label} row ${e.id} carries both _skip and _xfail — pick one`);
        }
        if ("_skip" in e) {
            if (typeof e._skip !== "string" || !e._skip.trim()) {
                corpusFail(`${label} row ${e.id}: _skip must be a non-empty reason string`);
            }
            if (!allowedSkips.has(e.id)) {
                corpusFail(`${label} row ${e.id} carries _skip but is not in the manifest's `
                    + `skip list — a skip is a ratchet edit, not a row-local annotation`);
            }
            seenSkips.add(e.id);
        }
        if ("_xfail" in e) {
            if (typeof e._xfail !== "string" || !e._xfail.trim()) {
                corpusFail(`${label} row ${e.id}: _xfail must be a non-empty reason string`);
            }
            if (!allowedXfails.has(e.id)) {
                corpusFail(`${label} row ${e.id} carries _xfail but is not in the manifest's `
                    + `xfail list — an xfail is a ratchet edit, not a row-local annotation`);
            }
            seenXfails.add(e.id);
        }
        seenIds.add(e.id);
        e._corpus = label;
        corpus.push(e);
    }
    for (const s of allowedSkips) {
        if (!seenSkips.has(s)) {
            corpusFail(`${label}: manifest skip ${s} is stale (row missing or no longer skipped) — remove it`);
        }
    }
    for (const s of allowedXfails) {
        if (!seenXfails.has(s)) {
            corpusFail(`${label}: manifest xfail ${s} is stale (row missing or no longer _xfail) — remove it`);
        }
    }
    perCorpus.set(label, { pass: 0, fail: 0, total: entries.length });
}

const FLOAT_TOKEN = /-?(?:\d+\.\d*(?:e[+-]?\d+)?|\d+e[+-]?\d+)/g;      // host_libm.py numbers the places with the same pattern
const libraryValues = new Map();    // row id -> Map(place -> Set(the values printed there)), where the libraries differ
{
    let record = { libraries: [], rows: {} };   // no file: nothing is accepted
    try { record = JSON.parse(await fs.readFile(HOST_LIBM_PATH, "utf8")); }
    catch (e) { if (e.code !== "ENOENT") corpusFail(`cannot read ${HOST_LIBM_PATH} (${e.message})`); }
    const ids = new Map(corpus.map((e) => [e.id, e]));
    for (const [id, places] of Object.entries(record.rows)) {
        const row = ids.get(id);
        if (!row || "_skip" in row || "_xfail" in row) corpusFail(`host_libm.json: ${id} is not a row that must match CPython`);
        for (const [place, values] of Object.entries(places)) {
            if (!/^\d+$/.test(place) || values.length !== record.libraries.length
                || !values.every((v) => typeof v === "string" && v.match(FLOAT_TOKEN)?.[0] === v)) {
                corpusFail(`host_libm.json: ${id} place ${place} must hold one float literal per library`);
            }
            if (new Set(values).size > 1) {
                if (!libraryValues.has(id)) libraryValues.set(id, new Map());
                libraryValues.get(id).set(Number(place), new Set(values));
            }
        }
    }
}

// DIFFKIT: `--list-rows <out.json>` writes the rows the ratchet above just validated (every corpus, in load order,
// with `_corpus`) and exits 0 WITHOUT running anything: the toolkit (tests/differential/diffkit/) loads corpus rows
// ONLY through this, so the corpus loader and its ratchet stay one authority. Any argument not listed is refused.
let slice = null;       // --slice: { index, record, writer, commit } -- run and score this slice's rows, record what they did
let recorded = null;    // --verdict: Map(row id -> { py, ps }) -- score every row from the slices' records
let unscored = new Set();   // --verdict: rows without a usable record -- not scored, reported, and the verdict is RED
let recordsRed = false;
let legsRed = false;    // --verdict: a leg's latest attempt failed -- the rows are still scored, the verdict stays RED
{
    const argv = process.argv.slice(2);
    const form = argv.filter((_, i) => i % 2 === 0).join(" ");
    const forms = ["--list-rows", "--leg --records", "--slice --record", "--slice --record --writer", "--verdict --legs"];
    if (argv.length && (argv.length % 2 !== 0 || !forms.includes(form))) {
        console.error(`[diff] usage: node run.mjs [--list-rows <out.json> | --leg <k>/<legs> --records <dir> | `
            + `--slice <s>/<slices> --record <out.json> [--writer <id>] | --verdict <dir> --legs <json>] (got ${JSON.stringify(argv)})`);
        process.exit(2);
    }
    if (argv[0] === "--list-rows") {
        writeFileSync(argv[1], JSON.stringify({ corpora: corpusFiles.map(([label]) => label), rows: corpus }), "utf8");
        console.log(`[diff] --list-rows: ${corpus.length} validated rows across ${corpusFiles.length} corpora -> ${argv[1]}`);
        process.exit(0);
    }
    // A parallel part without an oracle is RED like a required one: it IS the gate, whatever the caller's environment says.
    if (argv.length) process.env.PYTHS_ORACLE_REQUIRED = "1";
    let legs = null;
    try {
        if (argv[0] === "--leg") process.exit(await runLeg(parsePart(argv[1], LEGS, "--leg"), argv[3], __filename));
        if (argv[0] === "--slice") {
            slice = { index: parsePart(argv[1], SLICES, "--slice"), record: argv[3], writer: argv[5] ?? null, commit: commitOf(REPO_ROOT) };
            rmSync(slice.record, { force: true });   // before anything can fail: an older record must not stand in for this run
        }
        if (argv[0] === "--verdict") legs = parseLegs(argv[3]);
    } catch (e) {
        console.error(`[diff] ${e.message}`);
        process.exit(2);
    }
    if (legs !== null) {
        const checked = checkRecords(readRecords(argv[1]), corpus,
            { commit: commitOf(REPO_ROOT), digest: digestOf(corpus), writers: legs.outputs });
        if (legs.result !== "success") {
            legsRed = true;
            console.error(`[diff] VERDICT RED: the legs ended as ${JSON.stringify(legs.result)}, not "success"`);
        }
        ({ rows: recorded, unscored } = checked);
        if (checked.problems.length) {
            // one run shows every failure: what the records do hold is scored below, and the decimal gate runs
            recordsRed = true;
            console.error(`[diff] VERDICT RED: the slices' records do not cover this tree's corpus`);
            for (const p of checked.problems) console.error(`  - ${p}`);
        }
        console.log(recordsRed ? `[diff] verdict: ${corpus.length - unscored.size} of ${corpus.length} rows scored, ${unscored.size} NOT RUN (RED)`
            : `[diff] verdict: ${corpus.length} rows, each in exactly one of ${SLICES} slices`);
        for (const line of legTimes(checked.slices)) console.log(`[diff]   ${line}`);
    }
}
// the rows this process scores: all of them, except in a slice and in a verdict that lacks some
const rowsHere = slice === null ? corpus.filter((e) => !unscored.has(e.id)) : corpus.filter((_, i) => inSlice(i, slice.index));
if (rowsHere.length !== corpus.length) {
    for (const stat of perCorpus.values()) stat.total = 0;
    for (const e of rowsHere) perCorpus.get(e._corpus).total++;
}

// The CPython differential ORACLE — resolved by the ONE shared module
// (oracle_python.mjs; policy in docs/python-oracle-policy.md). CI installs
// the pinned version via actions/setup-python so plain `python` there IS the
// oracle; locally set PYTHS_ORACLE_PYTHON (e.g. "py -3.14").
//
// E7 r3 (review blocker): this availability check runs AFTER the corpus.d
// manifest ratchet above, deliberately — the corpus STRUCTURE (manifest
// presence, exact row counts, allowed-skip sets, both-direction file
// listing) is validated on EVERY invocation, oracle or no oracle. Only the
// differential EXECUTION may skip when the oracle is absent; a structural
// drift must fail RED even on a machine with no CPython 3.14 (r2 exited 0
// here first, so a mutated manifest stayed green oracle-less).
let pythonOk = true;
try { execOracle(["-c", "print(1)"], { stdio: "pipe" }); }
catch { pythonOk = false; }

if (!pythonOk) {
    console.log(`[diff] corpus.d ratchet validated (${corpus.length} rows across ${corpusFiles.length} corpora)`);
    // #482 (fable r2 #4): on a RELEASE path the differential EXECUTION is the gate -- an absent oracle must
    // be RED, never a quiet exit 0. release.sh sets PYTHS_ORACLE_REQUIRED=1; CI provisions the oracle.
    if (process.env.PYTHS_ORACLE_REQUIRED === "1") {
        console.error(`[diff] oracle CPython (${ORACLE_DISPLAY}) not runnable and PYTHS_ORACLE_REQUIRED=1 — `
            + `the differential did NOT run; refusing a vacuous pass`);
        process.exit(1);
    }
    console.log(`[diff] oracle CPython (${ORACLE_DISPLAY}) not runnable — skipping differential EXECUTION`);
    process.exit(0);
}

// #613: THE per-program timeout. Every child the differential spawns (the oracle, `pyths compile`, node) goes through
// runPython / runPythscribe, and both pass BOUNDED, so a program that never terminates becomes a thrown
// `timed out after <N> ms` error instead of a stalled gate. Each row kind scores that error as it scores any other
// failure of that side: a `_skip` row whose oracle times out is "still cannot run" (the skip stays valid); a normal
// row is a scored FAIL; an `_xfail` row is a held (loud) divergence on the target side and an oracle failure (RED) on
// the CPython side. SIGKILL: a child that ignores SIGTERM cannot outlive the bound.
// PYTHS_DIFF_PROGRAM_TIMEOUT_MS only re-sizes the bound (the paired controls shorten it); it can never remove it.
const PROGRAM_TIMEOUT_MS = (() => {
    const raw = process.env.PYTHS_DIFF_PROGRAM_TIMEOUT_MS;
    if (raw === undefined || raw === "") return 60000;
    const n = Number(raw);
    if (!Number.isInteger(n) || n <= 0) {
        console.error(`[diff] PYTHS_DIFF_PROGRAM_TIMEOUT_MS=${JSON.stringify(raw)} is not a positive integer`);
        process.exit(1);
    }
    return n;
})();
const BOUNDED = Object.freeze({ timeout: PROGRAM_TIMEOUT_MS, killSignal: "SIGKILL" });
function throwIfTimedOut(r, who) {
    if (r.error && r.error.code === "ETIMEDOUT") {
        throw new Error(`${who} timed out after ${PROGRAM_TIMEOUT_MS} ms (#613 per-program bound)`);
    }
}

function runPython(setup, expr) {
    // Newline-separated setup; CPython accepts both ; and \n. We use \n
    // so the same string also parses in PythScribe (which doesn't have
    // ; statement separators).
    const code = `${setup ? setup + "\n" : ""}import sys\nsys.stdout.write(repr(${expr}))`;
    // PYTHONIOENCODING: piped CPython stdout defaults to the ANSI codepage on
    // Windows (cp1252), so any expected value containing an astral char (the
    // wave-15/19 lstrip/rstrip/replace astral pins) crashed CPython with
    // UnicodeEncodeError before the comparison even ran. Node reads utf8.
    const r = spawnOracleProgram(code, {
        encoding: "utf8",
        env: { ...process.env, PYTHONIOENCODING: "utf-8" },
        ...BOUNDED,
    });
    throwIfTimedOut(r, "python");
    if (r.status !== 0) throw new Error(`python failed: ${r.stderr}`);
    return canonErange(r.stdout, hostErangeText());
}

// sweep18b A32 paired control, run on every gate run before any row: the canonicalization must map only the
// oracle's own text, so a runtime printing another text still mismatches (erange_canon.test.mjs holds the full set).
{
    const glibc = "Numerical result out of range";
    const row = `["OverflowError: (34, '${glibc}')"]`;
    const shipped = row.replace(glibc, RUNTIME_ERANGE_TEXT);
    if (canonErange(row, glibc) !== shipped || canonErange(row, glibc) === row.replace(glibc, "Result too big")
        || canonErange(row.replace("(34,", "(33,"), glibc) !== row.replace("(34,", "(33,")
        || canonErange(row.replace(glibc, "Some other libc text"), glibc) !== row.replace(glibc, "Some other libc text")) {
        console.error("[diff] ERANGE canonicalization control FAILED (erange_canon.mjs maps more or less than the "
            + "oracle's own strerror(ERANGE) text)");
        process.exit(1);
    }
}

// sweep18b A32: the oracle's strerror(ERANGE), probed once from the oracle itself (see erange_canon.mjs).
let _hostErange;
function hostErangeText() {
    if (_hostErange === undefined) {
        const r = spawnOracle(["-c", "import errno, os, sys; sys.stdout.write(os.strerror(errno.ERANGE))"],
            { encoding: "utf8", env: { ...process.env, PYTHONIOENCODING: "utf-8" }, ...BOUNDED });
        throwIfTimedOut(r, "python");
        if (r.status !== 0) throw new Error(`python failed probing strerror(ERANGE): ${r.stderr}`);
        _hostErange = r.stdout;
    }
    return _hostErange;
}

// E3 r2 (codex): per-row scratch filenames must be CASE-SAFE — Windows'
// case-insensitive FS made case-only-differing row ids (pf_e/pf_E,
// pf_hex/pf_HEX) OVERWRITE each other's .ps/.js/.run.mjs artifacts, silently
// racing/losing rows. Append a short case-sensitive hash of the RAW id so
// distinct ids always map to distinct files on every FS.
function caseSafeName(id) {
    let h = 5381;
    for (let i = 0; i < id.length; i++) h = ((h * 33) ^ id.charCodeAt(i)) >>> 0;
    return `${id}_${h.toString(16).padStart(8, "0")}`;
}

function runPythscribe(id, setup, expr) {
    const psSrc = `${setup ? setup + "\n" : ""}print(repr(${expr}))\n`;
    const psPath = path.join(SCRATCH, `${caseSafeName(id)}.ps`);
    writeFileSync(psPath, psSrc, "utf8");
    const compile = spawnSync(PYTHS_BIN, ["compile", psPath], {
        encoding: "utf8",
        env: { ...process.env, PYTHS_NO_CACHE: "1" },
        ...BOUNDED,
    });
    throwIfTimedOut(compile, "pyths compile");
    if (compile.status !== 0) {
        throw new Error(`pyths compile failed: ${compile.stderr}`);
    }
    const jsPath = psPath.replace(/\.ps$/, ".js");
    // branded repr V2 (spec 29-09-26-lib-js-branded-repr): the ORACLE-DERIVED
    // brand check. In audit mode the runtime reprs an UNBRANDED plain-object
    // dict as `JSdict{…}`, so every value CPython reprs as a dict — in any row
    // of any corpus — must carry the R1 brand on the target or the row's repr
    // differs from CPython's and goes RED (a missing producer is found by the
    // rows it breaks, never by a hand-kept list).
    const rewired = "globalThis.__PYTHS_BRAND_AUDIT__ = true;" + String.fromCharCode(10) + rewireImports(readFileSync(jsPath, "utf8"));
    const mjsPath = path.join(SCRATCH, `${caseSafeName(id)}.run.mjs`);
    writeFileSync(mjsPath, rewired, "utf8");
    // Harness gap fix: an auto-routed (WASM) program emits a co-located
    // `<id>.glue.js` whose own `pyths-runtime` imports were never rewired —
    // every WASM-routed corpus entry failed with ERR_MODULE_NOT_FOUND
    // regardless of behavior. Rewire the glue in place (the entry imports
    // it relatively, so same-dir resolution still works), and point the
    // entry's `./<id>.glue.js` import at it from the `.run.mjs` name.
    const gluePath = psPath.replace(/\.ps$/, ".glue.js");
    try {
        const glue = readFileSync(gluePath, "utf8");
        writeFileSync(gluePath, rewireImports(glue), "utf8");
    } catch { /* no glue emitted — pure-JS program */ }
    const node = spawnSync("node", [mjsPath], { encoding: "utf8", ...BOUNDED });
    throwIfTimedOut(node, "node");
    if (node.status !== 0) {
        throw new Error(`node failed: ${node.stderr}`);
    }
    // print() → console.log() appends a trailing newline.
    return node.stdout.replace(/\r?\n$/, "");
}

// What one side of a row printed, or the error it failed with. Serial: run it. Slice: run it and record it. Verdict:
// the recorded one, returned or thrown as the run did (checkRecords has refused every row that lacks one: a missing
// observation thrown here would score as a failure, which holds an _xfail and validates a _skip).
const observations = new Map();
function observed(id, side, run) {
    if (recorded !== null) {
        const o = recorded.get(id)[side];
        if ("error" in o) throw new Error(o.error);
        return o.value;
    }
    if (slice === null) return run();
    if (!observations.has(id)) observations.set(id, { id });
    try {
        const value = run();
        observations.get(id)[side] = { value };
        return value;
    } catch (e) {
        observations.get(id)[side] = { error: e.message };
        throw e;
    }
}
const started = Date.now();
const secondsSoFar = () => (Date.now() - started) / 1000;

/** The host_libm.json comparison (see above): two outputs that differ, each difference two listed values of its place. */
function onlyLibraryValues(places, a, b) {
    const ta = a.match(FLOAT_TOKEN) ?? [], tb = b.match(FLOAT_TOKEN) ?? [];
    return places !== undefined && ta.length === tb.length && a.split(FLOAT_TOKEN).join("\u0000") === b.split(FLOAT_TOKEN).join("\u0000")
        && ta.every((x, i) => x === tb[i] || Boolean(places.get(i)?.has(x) && places.get(i).has(tb[i])));
}
// Paired controls for the comparison, run on every invocation: each must give its expected answer, or the gate is RED.
{
    const places = new Map([[1, new Set(["0.5984721441039564", "0.5984721441039565"])]]);
    const row = (sine, before = "8.0", after = "'a'") => `[${before}, ${sine}, ${after}]`;
    const recorded = row("0.5984721441039564");
    for (const [other, want, what] of [
        [row("0.5984721441039565"), true, "the other library's value"],
        [row("0.5984721441039566"), false, "a value no library printed, one double further"],
        [row("0.5984721441039563"), false, "the same on the other side"],
        [row("0.5984721441039565", "8.000000000000002"), false, "an exact value of the row, one double off"],
        [row("0.5984721441039565", "0.0"), false, "an exact value of the row, wrong"],
        [row("0.5984721441039565", "8.0", "'b'"), false, "other text"],
        [`[8.0, 0.5984721441039565, 'a', 0.5]`, false, "an element more"],
        [`[0.5984721441039564, 8.0, 'a']`, false, "a listed value at another place"],
    ]) {
        if (onlyLibraryValues(places, recorded, other) !== want || onlyLibraryValues(undefined, recorded, other)) {
            console.error(`[diff] host-libm comparison control failed (${what}): ${recorded} vs ${other} must be ${want}`);
            process.exit(1);
        }
    }
}

let pass = 0, fail = 0, skipped = 0;
const hostLibm = [];
let executed = 0;
// #599: xfail rows run but are scored apart from the pass/total denominator.
let xfailRun = 0, xfailHeld = 0, xpass = 0, xfailBroken = 0;
// g1r2 (Codex r1 B3): skip rows the oracle now runs to completion (RED).
let skipRunnable = 0;
const skips = [];
const xfails = [];
const failures = [];
for (const [n, entry] of rowsHere.entries()) {
    if (slice !== null && n > 0 && n % 250 === 0) {
        console.error(`[diff] slice ${slice.index}/${SLICES}: ${n} of ${rowsHere.length} rows, ${secondsSoFar().toFixed(0)} s`);
    }
    const setup = entry._setup || "";
    const expr = entry.expr;
    const stat = perCorpus.get(entry._corpus);
    // Documented exclusion (visible, never silent): a row that cannot run at
    // all may carry `_skip: "<reason + issue ref>"`. g1r2 (Codex r1 B3): the
    // claim "cannot run" is re-verified on every run -- if CPython runs the
    // row to completion it is comparable, so the skip is RED (SKIP-RUNNABLE).
    if ("_skip" in entry) {
        skipped++; stat.total--;
        let pyOut = null, pyErr = null;
        try { pyOut = observed(entry.id, "py", () => runPython(setup, expr)); }
        catch (e) { pyErr = e.message.split("\n")[0]; }
        if (pyErr !== null) {
            skips.push(`${entry.id}: ${entry._skip} (re-verified: CPython cannot run it: ${pyErr})`);
            continue;
        }
        skipRunnable++;
        let psOut = null, psErr = null;
        try { psOut = observed(entry.id, "ps", () => runPythscribe(entry.id, setup, expr)); }
        catch (e) { psErr = e.message.split("\n")[0]; }
        const to = psErr === null && psOut === pyOut
            ? "pythscribe MATCHES it: make it a normal row"
            : `pythscribe ${psErr !== null ? `fails (${psErr})` : `differs (${JSON.stringify(psOut)})`}: make it an _xfail row`;
        failures.push({ id: entry.id, why: `SKIP-RUNNABLE: a _skip row must be one that cannot run at all, but `
            + `CPython runs it to completion (${JSON.stringify(pyOut)}); ${to} and drop its MANIFEST.json \`skips\` `
            + `entry, deliberately. Skipped as: ${entry._skip}` });
        continue;
    }
    if ("_xfail" in entry) {
        // #599: a pinned known divergence RUNS and must still diverge.
        xfailRun++; stat.total--;
        let pyOut, psOut, psErr = null;
        try { pyOut = observed(entry.id, "py", () => runPython(setup, expr)); }
        catch (e) {
            xfailBroken++;
            failures.push({ id: entry.id, why: `xfail row: python: ${e.message.split("\n")[0]} — `
                + `the oracle must run for the divergence to be observed` });
            continue;
        }
        try { psOut = observed(entry.id, "ps", () => runPythscribe(entry.id, setup, expr)); }
        catch (e) { psErr = e.message.split("\n")[0]; }
        if (psErr === null && psOut === pyOut) {
            xpass++;
            failures.push({ id: entry.id, why: `XPASS: the pinned divergence now MATCHES CPython `
                + `(${JSON.stringify(pyOut)}). Its fix (or a masking change) landed: drop _xfail from the row `
                + `and the id from MANIFEST.json \`xfails\`, deliberately. Pinned as: ${entry._xfail}` });
        } else {
            xfailHeld++;
            xfails.push(`${entry.id}: ${psErr !== null ? "pythscribe failed" : "differs"} — ${entry._xfail}`);
        }
        continue;
    }
    executed++;
    let pyOut, psOut;
    try { pyOut = observed(entry.id, "py", () => runPython(setup, expr)); }
    catch (e) { failures.push({ id: entry.id, why: `python: ${e.message.split("\n")[0]}` }); fail++; stat.fail++; continue; }
    try { psOut = observed(entry.id, "ps", () => runPythscribe(entry.id, setup, expr)); }
    catch (e) { failures.push({ id: entry.id, why: `pythscribe: ${e.message}` }); fail++; stat.fail++; continue; }
    if (psOut === pyOut) { pass++; stat.pass++; }
    else if (onlyLibraryValues(libraryValues.get(entry.id), pyOut, psOut)) {
        pass++; stat.pass++;
        hostLibm.push(`${entry.id}: cpython ${JSON.stringify(pyOut)}, pythscribe ${JSON.stringify(psOut)}`);
    }
    else {
        fail++; stat.fail++;
        failures.push({ id: entry.id, expr, py: pyOut, ps: psOut });
    }
}

// Harness-integrity: every loaded row was executed and scored, run as an
// xfail and scored, or is a VISIBLE documented skip (E7 sub-part 4).
if (executed + xfailRun + skipped !== rowsHere.length || pass + fail !== executed
        || xfailHeld + xpass + xfailBroken !== xfailRun) {
    console.error(`[diff] HARNESS INTEGRITY FAILURE: loaded=${rowsHere.length} executed=${executed} `
        + `xfail=${xfailRun} skipped=${skipped} scored=${pass + fail} xfail-scored=${xfailHeld + xpass + xfailBroken}`);
    process.exit(1);
}

console.log(`[diff] corpus: ${pass} pass / ${pass + fail} total`);
for (const [label, s] of perCorpus) {
    console.log(`[diff]   ${label}: ${s.pass}/${s.total}`);
}
console.log(`[diff] xfail: ${xfailHeld} of ${xfailRun} pinned divergences still diverge`
    + (xpass ? `, ${xpass} XPASS (RED)` : "") + (xfailBroken ? `, ${xfailBroken} oracle failure(s) (RED)` : ""));
for (const s of xfails) console.log(`[diff]   xfail (pinned RED, still diverging): ${s}`);
if (hostLibm.length) {
    console.log(`[diff] host libm: ${hostLibm.length} row(s) print another recorded library's value than `
        + `this host's CPython (host_libm.json, counted as pass):`);
    for (const s of hostLibm) console.log(`[diff]   host libm: ${s}`);
}
if (skipped) {
    console.log(`[diff] skip: ${skipped - skipRunnable} of ${skipped} skips re-verified unrunnable`
        + (skipRunnable ? `, ${skipRunnable} SKIP-RUNNABLE (RED)` : ""));
}
for (const s of skips) console.log(`[diff]   skip (documented): ${s}`);
for (const f of failures) {
    if (f.why) console.log(`  - ${f.id}: ${f.why}`);
    else {
        console.log(`  - ${f.id}: ${f.expr}`);
        console.log(`      cpython:    ${JSON.stringify(f.py)}`);
        console.log(`      pythscribe: ${JSON.stringify(f.ps)}`);
        for (const [place, values] of libraryValues.get(f.id) ?? []) console.log(`      host_libm.json accepts at float ${place}: ${[...values].join(" | ")}`);
    }
}
// The `decimal` port's own gate (tests/differential/decimal/gate.mjs): the CPython-shipped decTest files, the random
// differential, the hash rows and the format grid, replayed on the SHIPPED module (both copies) against the live
// oracle, with its paired single-decision mutant control. It runs whenever the corpus runs.
// Its cases are not corpus rows, so a slice does not run it: the verdict does, once.
const { runDecimalGate } = await import("./decimal/gate.mjs");
const decimalGate = slice === null ? await runDecimalGate({ execOracle, scratch: SCRATCH })
    : { ok: true, lines: ["[decimal] not run in a slice; the verdict runs it"] };
for (const l of decimalGate.lines) console.log(l);
if (slice !== null) {
    writeRecord(slice.record, { writer: slice.writer, commit: slice.commit, digest: digestOf(corpus), slice: slice.index,
        seconds: secondsSoFar(), rows: [...observations.values()] });
    console.log(`[diff] slice ${slice.index}/${SLICES}: ${rowsHere.length} rows in ${secondsSoFar().toFixed(0)} s`);
}
// process.exit drops what a pipe has not taken yet. The run without arguments ends as it always did.
if (slice !== null || recorded !== null) await new Promise((done) => process.stdout.write("", done));
if (legsRed || recordsRed) process.exit(1);
process.exit(fail === 0 && xpass === 0 && xfailBroken === 0 && skipRunnable === 0 && decimalGate.ok ? 0 : 1);
