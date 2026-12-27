// The differential corpus in parallel slices (run.mjs `--leg`, `--slice`, `--verdict`; the CI jobs
// `differential-rows` and `differential-verdict` of .github/workflows/ci.yml).
//
// A slice RUNS its rows and records what each side printed (or how it failed). The verdict SCORES every row of the
// corpus from those records with run.mjs's one scoring loop, so it reports what the serial run reports. Nothing a
// slice says about its own coverage is trusted: the verdict compares the records with the corpus in its own tree.

import { execFileSync, spawn } from "node:child_process";
import { createHash, randomUUID } from "node:crypto";
import { appendFileSync, mkdirSync, readFileSync, readdirSync, renameSync, rmSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";

/** CI jobs: the `leg` matrix and the job outputs of ci.yml list exactly 0 .. LEGS-1 (tests/pythscribe/test_differential_shards.py). */
export const LEGS = 4;
/** run.mjs processes side by side in one job (a hosted Linux runner has 4 CPUs). */
export const LANES = 4;
export const SLICES = LEGS * LANES;

/** THE selection: the row at `index` of the validated corpus (load order) belongs to exactly one slice. */
export const inSlice = (index, slice) => index % SLICES === slice;

/** `<k>/<n>`, k in 0 .. n-1, and n the count this tree is cut into; anything else throws. */
export function parsePart(text, count, what) {
    const m = /^(\d+)\/(\d+)$/.exec(text ?? "");
    if (!m) throw new Error(`${what} must be <k>/<n>, got ${JSON.stringify(text)}`);
    const k = Number(m[1]), n = Number(m[2]);
    if (n !== count) {
        throw new Error(`${what} ${text}: the caller counts ${n}, tests/differential/shards.mjs counts ${count}; `
            + `change LEGS and the workflow matrix together`);
    }
    if (k >= n) throw new Error(`${what} ${text}: out of range`);
    return k;
}

/** The commit a record belongs to: the checked-out HEAD, read from git, never from the environment. */
export function commitOf(root) {
    return execFileSync("git", ["rev-parse", "--verify", "HEAD"], { cwd: root, encoding: "utf8" }).trim();
}

/** Digest of the corpus the ratchet validated: every row in load order, with its file. */
export const digestOf = (corpus) => createHash("sha256").update(JSON.stringify(corpus)).digest("hex");

export const recordName = (slice) => `slice-${slice}.json`;

/** Written once, after the last row, by rename: a slice that died leaves no record. */
export function writeRecord(file, record) {
    mkdirSync(path.dirname(path.resolve(file)), { recursive: true });
    writeFileSync(`${file}.partial`, JSON.stringify(record), "utf8");
    renameSync(`${file}.partial`, file);
}

/**
 * One CI job: this leg's slices as separate run.mjs processes. Resolves to the exit code: 0 only if every one is 0.
 * Each run of a leg stamps its records with a fresh writer id and hands that id to the caller (the job output `leg<k>`
 * in CI, a log line everywhere). The verdict reads a leg's records only if they carry the id its LATEST attempt handed
 * over, so a record of an earlier attempt, of another run or of a directory used before can never stand in for it.
 */
export async function runLeg(leg, outDir, runMjs) {
    const slices = Array.from({ length: LANES }, (_, lane) => leg * LANES + lane);
    const writer = randomUUID();
    console.log(`[diff] leg ${leg}/${LEGS}: slices ${slices.join(", ")} of ${SLICES}, ${os.availableParallelism()} CPUs, writer ${writer}`);
    for (const s of slices) rmSync(path.join(outDir, recordName(s)), { force: true });
    const codes = await Promise.all(slices.map((s) => new Promise((resolve) => {
        const child = spawn(process.execPath, [runMjs, "--slice", `${s}/${SLICES}`, "--record", path.join(outDir, recordName(s)),
            "--writer", writer], { stdio: ["ignore", "pipe", "inherit"] });   // progress on stderr, each report in one piece
        const chunks = [];
        child.stdout.on("data", (c) => chunks.push(c));
        child.on("error", (e) => { console.error(`[diff] slice ${s}: ${e.message}`); resolve(1); });
        child.on("close", (code, signal) => {
            console.log(`[diff] ---- slice ${s}/${SLICES}: exit ${code ?? signal} ----`);
            process.stdout.write(Buffer.concat(chunks));
            resolve(code ?? 1);
        });
    })));
    if (process.env.GITHUB_OUTPUT) appendFileSync(process.env.GITHUB_OUTPUT, `leg${leg}=${writer}\n`, "utf8");
    await new Promise((done) => process.stdout.write("", done));   // the caller exits at once: flush the reports first
    return codes.every((c) => c === 0) ? 0 : 1;
}

/** `--legs`: how the legs ended and which writer id each handed over (CI passes its `needs.<legs job>` object). */
export function parseLegs(text) {
    let legs;
    try { legs = JSON.parse(text); } catch (e) { throw new Error(`--legs is not JSON: ${e.message}`); }
    if (typeof legs?.result !== "string" || legs.outputs === null || typeof legs.outputs !== "object") {
        throw new Error(`--legs must be {"result": ..., "outputs": {"leg<k>": <writer id>}}`);
    }
    return legs;
}

/** Every record file under `dir`: [{ file, record }] or [{ file, error }]. No directory: no records. */
export function readRecords(dir) {
    let names;
    try { names = readdirSync(dir, { recursive: true }); } catch { return []; }
    return names.map(String).filter((n) => n.endsWith(".json")).sort().map((file) => {
        try { return { file, record: JSON.parse(readFileSync(path.join(dir, file), "utf8")) }; }
        catch (e) { return { file, error: e.message }; }
    });
}

/** Two identities agree only if both are there: an absent one vouches for nothing, and two absent ones are "equal" in JS. */
const agree = (a, b) => typeof a === "string" && a !== "" && a === b;
const some = (ids) => ids.slice(0, 5).map((i) => JSON.stringify(i)).join(", ") + (ids.length > 5 ? ", ..." : "");
/** Exactly one of a printed value and an error text. */
const isObservation = (o) => o !== null && typeof o === "object" && Object.keys(o).length === 1
    && (typeof o.value === "string" || typeof o.error === "string");
/** What the scoring loop reads of every row kind: the oracle's side, and the target's wherever the oracle ran. */
const isComplete = (row) => isObservation(row.py) && ("error" in row.py || isObservation(row.ps));

/**
 * The records against the corpus of THIS tree. Returns { problems, rows: Map(id -> { py, ps }), unscored: Set(id),
 * slices: [timing] }. Any problem makes the verdict RED. `unscored` are the rows a problem leaves without an observation
 * to score: absent, from a record that is not this run's, or seen twice. Every other row is still scored and reported.
 * Every check has a fault that only it reports (the MUTANTS of tests/pythscribe/test_differential_shards.py).
 */
export function checkRecords(records, corpus, { commit, digest, writers }) {
    const problems = [];
    const unscored = new Set();
    const rows = new Map();
    const times = new Map();     // row id -> how often the records hold it
    const bySlice = new Map();
    const awaited = new Set(Array.from({ length: SLICES }, (_, s) => s));
    const indexOf = new Map(corpus.map((e, i) => [e.id, i]));
    const refuse = (problem, ids = []) => { problems.push(problem); for (const i of ids) if (indexOf.has(i)) unscored.add(i); };
    for (const { file, record, error } of records) {
        if (error !== undefined || record === null || typeof record !== "object" || !Array.isArray(record.rows)
                || !record.rows.every((r) => r !== null && typeof r === "object")) {
            refuse(`${file}: not a slice record (${error ?? "no list of rows"})`);
            continue;
        }
        const s = record.slice, all = record.rows.map((r) => r.id);
        if (!awaited.delete(s)) refuse(`${file}: slice ${s} is not awaited (read already, or not one of the ${SLICES})`, all);
        if (!agree(record.commit, commit)) refuse(`${file}: from commit ${record.commit}, this tree is ${commit}`, all);
        if (!agree(record.digest, digest)) refuse(`${file}: its corpus is not this tree's corpus`, all);
        const writer = writers[`leg${Math.floor(s / LANES)}`];
        if (!agree(record.writer, writer)) {
            refuse(`${file}: written by ${record.writer}, the leg's latest attempt is ${writer ?? "unknown"}`, all);
        }
        if (!bySlice.has(s)) bySlice.set(s, { slice: s, rows: record.rows.length, seconds: record.seconds });
        const foreign = [], partial = [];
        for (const row of record.rows) {
            times.set(row.id, (times.get(row.id) ?? 0) + 1);
            if (!indexOf.has(row.id) || !inSlice(indexOf.get(row.id), s)) foreign.push(row.id);
            if (!isComplete(row)) partial.push(row.id);
            rows.set(row.id, row);
        }
        if (foreign.length) refuse(`${file}: ${foreign.length} row(s) that are not slice ${s}'s: ${some(foreign)}`, foreign);
        if (partial.length) refuse(`${file}: ${partial.length} row(s) without a full observation: ${some(partial)}`, partial);
    }
    const none = corpus.filter((e) => !times.has(e.id)).map((e) => e.id);
    if (none.length) refuse(`${none.length} of ${corpus.length} rows ran in no slice: ${some(none)}`, none);
    if (awaited.size) refuse(`no record of slice(s) ${[...awaited].join(", ")} of ${SLICES}`);
    const twice = [...times].filter(([, n]) => n > 1).map(([id]) => id);
    if (twice.length) refuse(`${twice.length} row(s) ran more than once: ${some(twice)}`, twice);
    return { problems, rows, unscored, slices: [...bySlice.values()] };
}

/** One line per leg: rows, the longest slice, rows per minute (the figure LEGS is chosen from). */
export function legTimes(slices) {
    return Array.from({ length: LEGS }, (_, leg) => {
        const own = slices.filter((s) => Math.floor(s.slice / LANES) === leg);
        if (own.length === 0) return `leg ${leg}: no record`;
        const n = own.reduce((a, s) => a + s.rows, 0);
        const longest = Math.max(...own.map((s) => s.seconds));
        return `leg ${leg}: ${n} rows in ${longest.toFixed(0)} s (${(n * 60 / Math.max(longest, 1)).toFixed(0)} rows/min)`;
    });
}
