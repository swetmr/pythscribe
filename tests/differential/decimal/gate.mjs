// The `decimal` gate: the CPython-shipped decTest files, a seeded random differential, the hash rows, a format
// grid, the mixed-type comparisons and the default context's trapped signals, each case run by CPython 3.14.7 (`oracle.py`, live) and replayed on the SHIPPED runtime module
// (`runtime/src/stdlib/decimal.js` and its pip-vendored byte mirror), result AND signals compared. Run by
// tests/differential/run.mjs (the release gate's cpython-differential step).
//
// Fails RED on: a decTest file whose sha256 is not the pinned one, a file added or missing, a case count that is not
// the pinned one (no set can shrink), an oracle error, any case whose result or signals differ, an empty set. Its
// paired control runs in the same call: every mutant in `mutants.json` (one changed decision of the shipped port)
// is planted in a copy of the module and MUST turn at least one case RED; a mutant that survives is RED.

import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync, mkdirSync, readdirSync } from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO = path.resolve(HERE, "..", "..", "..");
const KIT = Symbol.for("pyths.decimal.testkit");

// CPython v3.14.7 Lib/test/decimaltestdata/<name>.decTest
const PINNED_SHA256 = {
    "abs.decTest": "c8a8b1c618b693f0473338ef78315f7dc3462b0c3bc33c0b6024f72d6c10c4e7",
    "add.decTest": "c807ff5789d9236766419d5da5e6e2b07229a255f3bb5746169d3e1b00ddfc6a",
    "base.decTest": "7ea4e03bc24630d2ce308498959d856506503097b8ff85294b741d38069b3309",
    "compare.decTest": "72b4a13b865a333dcf9b94a3c88d25800227d5b0afecef97980b685f9d850495",
    "copyabs.decTest": "2edfc5c30da21615a6b7163097d49301fb6ee70792d5dd74f9c5fc47d85e4dbe",
    "copynegate.decTest": "f1e732a7567e3ee4eb0b1ce4d5f99737532622e77a365e8773ae3273264868ce",
    "copysign.decTest": "dc029f6e776f414660996c23d3522deca07327e8b1d397aca00eb4b06f8fce3f",
    "divide.decTest": "489bc96d1116a30f307df03858b93b9771b444ade53cd13799995d5883f92528",
    "divideint.decTest": "a1d3de269327678d81f59ea754b48fac3f1e634d6df20db84e1bb844577868a4",
    "minus.decTest": "7bdecc7e4967dee4e1a2acfdeea55bc8515496b947a98309ba418ad8ea33ac15",
    "multiply.decTest": "c7fe6fd25c1984823d905ce7a72eb1f5a8e80c79ec324b1c51cf6bb26ee59caf",
    "plus.decTest": "8a672885b2041461f85b5cf2988c9fc09dc6868ab9df865484f9c873e4b46759",
    "quantize.decTest": "ea5946871cb24c521b7947e587a3dceef06f1a26c773a3b442dff87d99d291dc",
    "remainder.decTest": "85b3cd11411299ba5fb8c1721b77beb25ef49beba6b54061f88cf4b3101674af",
    "subtract.decTest": "2515e665e0c81f2555f9b19e72cff8e9344e7f2ba25a77d9b87a5c9f58bf0510",
};
// the cases each set must hold (the decTest cases of the ported operations, per file)
const PINNED_COUNTS = {
    dectest: { abs: 88, add: 2098, base: 1170, compare: 637, copyabs: 43, copynegate: 43, copysign: 111, divide: 629,
        divideint: 387, minus: 112, multiply: 519, plus: 121, quantize: 763, remainder: 515, subtract: 679 },
    random: 40000, hash: 20020, format: 28032, cmp: 2592, trap: 2048, fromfloat: 28, fast: 8192, expbound: 26648,
};
// the runtime's conditions -> the signal a context's flags record (libmpdec MPD_IEEE_Invalid_operation)
const SIGNAL_OF = { ConversionSyntax: "InvalidOperation", DivisionImpossible: "InvalidOperation",
    DivisionUndefined: "InvalidOperation", InvalidContext: "InvalidOperation" };

function sha256(file) {
    return createHash("sha256").update(readFileSync(file)).digest("hex");
}

/** The pinned inputs: every pinned file present with its hash, no other file, SHA256SUMS agreeing. */
function checkFiles(red) {
    const dir = path.join(HERE, "dectest");
    const onDisk = readdirSync(dir).filter((n) => n.endsWith(".decTest")).sort();
    const pinned = Object.keys(PINNED_SHA256).sort();
    if (JSON.stringify(onDisk) !== JSON.stringify(pinned)) red(`decTest file set ${JSON.stringify(onDisk)} != pinned ${JSON.stringify(pinned)}`);
    const sums = Object.fromEntries(readFileSync(path.join(dir, "SHA256SUMS"), "utf8").trim().split("\n")
        .map((l) => l.trim().split(/\s+/)).map(([h, n]) => [n, h]));
    for (const n of pinned) {
        let h = null;
        try { h = sha256(path.join(dir, n)); } catch { /* reported below */ }
        if (h !== PINNED_SHA256[n]) red(`${n}: sha256 ${h} != pinned ${PINNED_SHA256[n]}`);
        if (sums[n] !== PINNED_SHA256[n]) red(`dectest/SHA256SUMS: ${n} ${sums[n]} != pinned`);
    }
}

function flagsOf(ctx) {
    return [...new Set([...ctx.status].map((c) => SIGNAL_OF[c] ?? c))].sort();
}
const errText = (e) => `${e?.constructor?.__name__ ?? e?.name}: ${e?.args?.[0] ?? e?.message}`;

/** A float from its `float.hex()` text (the oracle names every float operand bit-exactly). */
function fromHex(t) {
    if (t === "inf") return Infinity;
    if (t === "-inf") return -Infinity;
    if (t === "nan") return NaN;
    if (t === "-nan") { const b = new DataView(new ArrayBuffer(8)); b.setFloat64(0, NaN); b.setUint8(0, b.getUint8(0) | 0x80); return b.getFloat64(0); }
    const m = /^(-?)0x([01])(?:\.([0-9a-f]+))?p([+-]\d+)$/.exec(t);
    const frac = m[3] ?? "";
    const mant = BigInt("0x" + m[2] + frac);
    const v = Number(mant) * 2 ** (Number(m[4]) - 4 * frac.length); // exact: a 53-bit mantissa times a power of two
    return m[1] ? -v : v;
}
/** The outcome of a public call: its value text, or the signal (class and conditions) / error it raised. */
function outcome(f) {
    let r;
    try { r = f(); } catch (e) {
        const a0 = e?.args?.[0];
        if (Array.isArray(a0) && a0.every((c) => typeof c === "function")) return { err: e.constructor.__name__, conds: a0.map((c) => c.__name__) };
        return { err: e?.constructor?.__name__ ?? e?.name, msg: e?.args?.[0] ?? e?.message };
    }
    if (r !== null && typeof r === "object" && r.__repr__ !== undefined && r.constructor?.__name__ === "NotImplementedType") return { ok: "NotImplemented" };
    if (Array.isArray(r)) return { ok: r.map(String) };
    return { ok: typeof r === "boolean" ? r : String(r) };
}

/** Replay every case of the oracle document on the module `mod`; returns the tallies and the first failures. */
function replay(mod, doc, aux) {
    const kit = mod.Decimal[KIT];
    const tally = { dectest: {}, random: { cases: 0, pass: 0 }, hash: { cases: 0, pass: 0 }, format: { cases: 0, pass: 0 } };
    const fails = [];
    const note = (row, got) => { if (fails.length < 20) fails.push({ id: row.id, set: row.set, op: row.op, operands: row.operands ?? [row.v, row.spec], cpython: row.cpython ?? row.hash ?? row.ok ?? `${row.err}: ${row.msg}`, cpython_flags: row.cpython_flags, got }); };
    const runCase = (row) => {
        const d = row.ctx;
        const ctx = kit.context(d.prec, d.rounding, d.Emax, d.Emin, 1, d.clamp, []);
        const vals = row.operands.map((v) => (row.op === "tosci" || row.op === "toeng" ? kit.createDecimal(v, ctx) : kit.fromString(v, ctx)));
        let res;
        if (row.op === "tosci") res = kit.toSci(ctx, vals[0]);
        else if (row.op === "toeng") res = kit.toEng(ctx, vals[0]);
        else {
            const r = kit.ops[row.op](ctx, ...vals);
            res = Array.isArray(r) ? r.map((x) => kit.toSci(ctx, x)) : kit.toSci(ctx, r);
        }
        return { res, flags: flagsOf(ctx) };
    };
    for (const row of [...doc.dectest, ...doc.random]) {
        const t = row.set === "dectest" ? (tally.dectest[row.file] ??= { cases: 0, pass: 0 }) : tally.random;
        t.cases++;
        let got;
        try { got = runCase(row); } catch (e) { got = { error: errText(e) }; }
        if (JSON.stringify(got.res) === JSON.stringify(row.cpython) && JSON.stringify(got.flags) === JSON.stringify(row.cpython_flags)) t.pass++;
        else note(row, got);
    }
    const hctx = kit.context(28, "ROUND_HALF_EVEN", 999999, -999999, 1, 0, []);
    for (const row of doc.hash) {
        tally.hash.cases++;
        let got;
        try { got = String(kit.hash(kit.fromString(row.v, hctx))); } catch (e) { got = errText(e); }
        if (got === row.hash) tally.hash.pass++; else note(row, got);
    }
    for (const row of doc.format) {
        tally.format.cases++;
        let got;
        try { got = { ok: kit.format(new mod.Decimal(row.v), row.spec) }; } catch (e) { got = { err: e?.constructor?.__name__ ?? e?.name, msg: e?.args?.[0] ?? e?.message }; }
        const want = "ok" in row ? { ok: row.ok } : { err: row.err, msg: row.msg };
        if (JSON.stringify(got) === JSON.stringify(want)) tally.format.pass++; else note(row, got);
    }
    tally.cmp = { cases: 0, pass: 0 };
    for (const row of doc.cmp) {
        tally.cmp.cases++;
        const o = row.kind === "float" ? aux.pyF(fromHex(row.other)) : row.kind === "int" ? BigInt(row.other)
            : row.kind === "frac" ? new aux.Fraction(...row.other.split("/").map(BigInt)) : aux.pyComplex(Number(row.other), 0);
        const ov = row.kind === "int" && o >= -9007199254740991n && o <= 9007199254740991n ? Number(o) : o; // the int model
        const d = new mod.Decimal(row.d);
        const got = outcome(() => d[`__${row.op}__`](ov));
        const want = Object.fromEntries(Object.entries(row).filter(([k]) => ["ok", "err", "msg", "conds"].includes(k)));
        if (JSON.stringify(got) === JSON.stringify(want)) tally.cmp.pass++; else note(row, got);
    }
    tally.trap = { cases: 0, pass: 0 };
    for (const row of doc.trap) {
        tally.trap.cases++;
        const x = new mod.Decimal(row.a), y = new mod.Decimal(row.b);
        const got = outcome(() => (row.op === "quantize" ? x.quantize(y) : x[`__${row.op}__`](y)));
        const want = Object.fromEntries(Object.entries(row).filter(([k]) => ["ok", "err", "msg", "conds"].includes(k)));
        if (JSON.stringify(got) === JSON.stringify(want)) tally.trap.pass++; else note(row, got);
    }
    tally.fromfloat = { cases: 0, pass: 0 };
    for (const row of doc.fromfloat) {
        tally.fromfloat.cases++;
        const f = aux.pyF(fromHex(row.f));
        const got = outcome(() => (row.how === "ctor" ? new mod.Decimal(f) : mod.Decimal.from_float(f)));
        const want = Object.fromEntries(Object.entries(row).filter(([k]) => ["ok", "err", "msg", "conds"].includes(k)));
        if (JSON.stringify(got) === JSON.stringify(want)) tally.fromfloat.pass++; else note(row, got);
    }
    // the fast-path edges: each case under its own context and TRAPS, finished as an operation of the module is
    tally.fast = { cases: 0, pass: 0 };
    for (const row of doc.fast) {
        tally.fast.cases++;
        const d = row.ctx;
        const ctx = kit.context(d.prec, d.rounding, d.Emax, d.Emin, 1, d.clamp, d.traps);
        let got;
        try {
            const vals = row.operands.map((v) => kit.fromString(v, ctx));
            const r = kit.finish(ctx, kit.ops[row.op](ctx, ...vals));
            got = { ok: kit.toSci(ctx, r), flags: flagsOf(ctx) };
        } catch (e) {
            const a0 = e?.args?.[0];
            got = Array.isArray(a0) && a0.every((c) => typeof c === "function") ? { err: e.constructor.__name__, conds: a0.map((c) => c.__name__) }
                : { error: errText(e) };
        }
        const want = "ok" in row ? { ok: row.ok, flags: row.flags } : { err: row.err, conds: row.conds };
        if (JSON.stringify(got) === JSON.stringify(want)) tally.fast.pass++; else note(row, got);
    }
    // the exponent boundaries (2**31 .. MPD_MIN_ETINY): each case under its own context (limits as strings) and traps,
    // a create_decimal for tosci / toeng, as the fast set is replayed
    tally.expbound = { cases: 0, pass: 0 };
    for (const row of doc.expbound) {
        tally.expbound.cases++;
        const d = row.ctx;
        const ctx = kit.context(d.prec, d.rounding, d.Emax, d.Emin, d.capitals ?? 1, d.clamp, d.traps);
        let got;
        try {
            const vals = row.operands.map((v) => (row.op === "tosci" || row.op === "toeng" ? kit.createDecimal(v, ctx) : kit.fromString(v, ctx)));
            const r = kit.finish(ctx, kit.ops[row.op] ? kit.ops[row.op](ctx, ...vals) : vals[0]);
            const res = row.op === "divmod" ? r.map((x) => kit.toSci(ctx, x))
                : row.op === "toeng" ? kit.toEng(ctx, r) : kit.toSci(ctx, r);
            got = { ok: res, flags: flagsOf(ctx) };
        } catch (e) {
            const a0 = e?.args?.[0];
            got = Array.isArray(a0) && a0.every((c) => typeof c === "function") ? { err: e.constructor.__name__, conds: a0.map((c) => c.__name__) }
                : { error: errText(e) };
        }
        const want = "ok" in row ? { ok: row.ok, flags: row.flags } : { err: row.err, conds: row.conds };
        if (JSON.stringify(got) === JSON.stringify(want)) tally.expbound.pass++; else note(row, got);
    }
    let cases = 0, pass = 0;
    for (const t of [...Object.values(tally.dectest), tally.random, tally.hash, tally.format, tally.cmp, tally.trap, tally.fromfloat, tally.fast, tally.expbound]) { cases += t.cases; pass += t.pass; }
    return { tally, cases, pass, fails };
}

/** A copy of the shipped module with ONE planted change, its imports bound to the real runtime tree. */
function plantMutant(src, m, dir, i) {
    if (src.split(m.anchor).length !== 2) throw new Error(`mutant ${m.id}: anchor not found exactly once in decimal.js`);
    const stdlib = pathToFileURL(path.join(REPO, "runtime", "src", "stdlib") + path.sep).href;
    const root = pathToFileURL(path.join(REPO, "runtime", "src") + path.sep).href;
    let out = src.replace(m.anchor, m.replacement);
    out = out.replace(/from "\.\.\/([^"]+)"/g, (_, p) => `from "${root}${p}"`)
        .replace(/from "\.\/(fractions\.js)"/g, (_, p) => `from "${stdlib}${p}"`);
    const file = path.join(dir, `m${i}_${m.id}`, "decimal.js");
    mkdirSync(path.dirname(file), { recursive: true });
    writeFileSync(file, out);
    return file;
}

// The SHIPPED module, both copies, each with its own Fraction and complex classes (the module recognises a Fraction by
// identity). Literal specifiers (relative to this file), so the module-closure reader (tests/differential/rewire.mjs
// localModuleClosure) reads every module this gate loads in-process.
const canonicalCopy = async () => ({
    decimal: await import("../../../runtime/src/stdlib/decimal.js"),
    fractions: await import("../../../runtime/src/stdlib/fractions.js"),
    operators: await import("../../../runtime/src/operators.js"),
});
const vendoredCopy = async () => ({
    decimal: await import("../../../pythscribe/_runtime/pyths-runtime/src/stdlib/decimal.js"),
    fractions: await import("../../../pythscribe/_runtime/pyths-runtime/src/stdlib/fractions.js"),
    operators: await import("../../../pythscribe/_runtime/pyths-runtime/src/operators.js"),
});
// a Python float in the runtime's value model: an integer-valued one (0.0, -0.0, 2.0**53) is boxed (`__pyF`)
export const auxOf = (copy) => ({ Fraction: copy.fractions.Fraction, pyComplex: copy.operators.pyComplex, pyF: copy.operators.__pyF });
export { replay, canonicalCopy };

// One planted mutant replayed on the oracle document in its OWN node process (`node --input-type=module -e`, argv:
// <gate.mjs URL> <planted decimal.js> <oracle_doc.json>); prints one JSON line {cases, pass}. Inline, not a file: it
// is part of this gate, not a separate entrypoint. The planted file's imports are the canonical runtime's absolute
// file URLs, so the aux classes are the same module instances it uses.
const REPLAY_SRC = `
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
const [gateUrl, planted, docFile] = process.argv.slice(1);
const { replay, auxOf, canonicalCopy } = await import(gateUrl);
const doc = JSON.parse(readFileSync(docFile, "utf8"));
const mod = await import(pathToFileURL(planted).href);
const r = replay(mod, doc, auxOf(await canonicalCopy()));
console.log(JSON.stringify({ cases: r.cases, pass: r.pass }));
`;

/**
 * Run the gate. `execOracle(args, opts)` is the oracle resolver's spawn (tests/differential/oracle_python.mjs).
 * Returns { ok, lines }: `ok` false on any RED condition, `lines` the report.
 */
export async function runDecimalGate({ execOracle, scratch }) {
    const lines = [];
    let ok = true;
    const red = (msg) => { ok = false; lines.push(`[decimal] RED: ${msg}`); };
    checkFiles(red);
    let doc;
    const oracle = (extra) => execOracle(["-I", path.join(HERE, "oracle.py"), ...extra], { maxBuffer: 1 << 28, stdio: ["ignore", "pipe", "pipe"] });
    // why the oracle ended: the last line it wrote (`Command failed: ...` names only the command)
    const reason = (e) => String(e.stderr ?? "").trim().split("\n").pop() || String(e.message).split("\n")[0];
    let wire;
    try {
        wire = Buffer.from(oracle([]));
    } catch (e) {
        red(`the CPython oracle did not run: ${reason(e)}`);
        return { ok, lines };
    }
    // the wire is ASCII by construction (oracle.py:encode), so no host stdio encoding can change it
    const nonAscii = wire.findIndex((b) => b > 0x7f);
    if (nonAscii >= 0) red(`the oracle's output is not ASCII (byte ${nonAscii}): its bytes depend on the host's stdio encoding`);
    doc = JSON.parse(wire.toString("latin1"));
    // the Windows-pipe control: the same oracle with stdout re-wrapped in cp1252 (a `python -I` pipe's encoding on a
    // Windows host) must give the SAME bytes; its paired fault (the raw, non-ASCII wire) must fail there. Vacuous
    // unless the document holds non-ASCII text, so that is required too.
    const strings = (v, f) => { if (typeof v === "string") f(v); else if (v && typeof v === "object") for (const x of Object.values(v)) strings(x, f); };
    let wide = 0;
    strings(doc, (t) => { for (const ch of t) if (ch.codePointAt(0) > 0x7f) wide++; });
    if (wide === 0) red("the pipe control is vacuous: the oracle document holds no non-ASCII text");
    let cp;
    try { cp = Buffer.from(oracle(["--stdout-encoding", "cp1252"])); } catch (e) { red(`the oracle under a cp1252 stdout failed: ${reason(e)}`); }
    if (cp !== undefined && !cp.equals(wire)) red("the oracle under a cp1252 stdout wrote different bytes than the native run");
    let faultFailed = false;
    try { oracle(["--stdout-encoding", "cp1252", "--fault-non-ascii"]); } catch { faultFailed = true; }
    if (!faultFailed) red("pipe control SURVIVED: the raw non-ASCII wire crossed a cp1252 stdout (the control cannot see the property)");
    lines.push(`[decimal] wire: ${wire.length} ASCII bytes (${wide} non-ASCII code points escaped); cp1252 pipe `
        + `${cp !== undefined && cp.equals(wire) ? "byte-identical" : "DIFFERENT"}; control (raw wire under cp1252) ${faultFailed ? "RED as required" : "SURVIVED"}`);
    // the pinned case counts (no set may shrink or grow unnoticed) and no oracle error
    const per = {};
    for (const r of doc.dectest) {
        per[r.file] = (per[r.file] ?? 0) + 1;
        if (r.cpython_error !== undefined) red(`oracle error on ${r.file}/${r.id}: ${r.cpython_error}`);
    }
    if (JSON.stringify(Object.entries(per).sort()) !== JSON.stringify(Object.entries(PINNED_COUNTS.dectest).sort())) {
        red(`decTest case counts ${JSON.stringify(per)} != pinned ${JSON.stringify(PINNED_COUNTS.dectest)}`);
    }
    for (const k of ["random", "hash", "format", "cmp", "trap", "fromfloat", "fast", "expbound"]) {
        if ((doc[k] ?? []).length !== PINNED_COUNTS[k]) red(`${k}: ${(doc[k] ?? []).length} cases != pinned ${PINNED_COUNTS[k]}`);
    }
    const agree = doc.dectest.filter((r) => JSON.stringify(r.cpython) === JSON.stringify(r.expected)
        && JSON.stringify(r.cpython_flags) === JSON.stringify(r.expected_flags)).length;
    lines.push(`[decimal] oracle: CPython == the decTest files' own results on ${agree}/${doc.dectest.length} cases`);

    // the SHIPPED module, both copies (the canonical file and the pip-vendored mirror), each with its own aux classes
    for (const [rel, load] of [["runtime/src/stdlib/decimal.js", canonicalCopy],
                               ["pythscribe/_runtime/pyths-runtime/src/stdlib/decimal.js", vendoredCopy]]) {
        const copy = await load();
        const mod = copy.decimal;
        const r = replay(mod, doc, auxOf(copy));
        const files = Object.entries(r.tally.dectest).map(([f, t]) => `${f} ${t.pass}/${t.cases}`).join(", ");
        lines.push(`[decimal] ${rel}: ${r.pass}/${r.cases} -- decTest: ${files}; random ${r.tally.random.pass}/${r.tally.random.cases}; `
            + `hash ${r.tally.hash.pass}/${r.tally.hash.cases}; format ${r.tally.format.pass}/${r.tally.format.cases}; `
            + `cmp ${r.tally.cmp.pass}/${r.tally.cmp.cases}; trap ${r.tally.trap.pass}/${r.tally.trap.cases}; `
            + `fromfloat ${r.tally.fromfloat.pass}/${r.tally.fromfloat.cases}; fast ${r.tally.fast.pass}/${r.tally.fast.cases}; expbound ${r.tally.expbound.pass}/${r.tally.expbound.cases}`);
        if (r.cases === 0) red(`${rel}: no case ran`);
        if (r.pass !== r.cases) {
            red(`${rel}: ${r.cases - r.pass} case(s) differ from CPython`);
            for (const f of r.fails) lines.push(`[decimal]   ${JSON.stringify(f)}`);
        }
    }

    // the paired control: each single-decision mutant of the shipped port must turn the gate RED
    const mutants = JSON.parse(readFileSync(path.join(HERE, "mutants.json"), "utf8")).mutants;
    if (!Array.isArray(mutants) || mutants.length === 0) red("mutants.json lists no mutant (the control would be vacuous)");
    const src = readFileSync(path.join(REPO, "runtime", "src", "stdlib", "decimal.js"), "utf8");
    const dir = path.join(scratch, "decimal_mutants", String(process.pid));
    mkdirSync(dir, { recursive: true });
    const docFile = path.join(dir, "oracle_doc.json");
    writeFileSync(docFile, JSON.stringify(doc));
    let killed = 0;
    for (const [i, m] of (mutants ?? []).entries()) {
        let r;
        try {
            // a planted mutant is a scratch file outside the repo: it is replayed in its own node process
            // (REPLAY_SRC), so no mutant shares module state with this process and no computed specifier is
            // loaded here (the module-closure reader refuses one)
            const file = plantMutant(src, m, dir, i);
            const out = execFileSync(process.execPath,
                ["--input-type=module", "-e", REPLAY_SRC, import.meta.url, file, docFile],
                { encoding: "utf8", maxBuffer: 1 << 26, stdio: ["ignore", "pipe", "pipe"] });
            r = JSON.parse(out.trim().split("\n").pop());
        } catch (e) {
            red(`mutant ${m.id}: could not be planted or loaded (${String(e.message).split("\n")[0]})`);
            continue;
        }
        const n = r.cases - r.pass;
        if (n > 0) killed++;
        else red(`mutant ${m.id} SURVIVED: every case still equals CPython (${m.reason})`);
        lines.push(`[decimal]   mutant ${m.id}: ${n} case(s) RED (${m.reason})`);
    }
    lines.push(`[decimal] control: ${killed}/${(mutants ?? []).length} mutants of the shipped port turn the gate RED`);
    return { ok, lines };
}
