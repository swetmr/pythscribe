// Fine-grained interleaved A/B (V5 low-noise harness).
//
// Loads FOUR independent builds of p10_cells.ps into ONE node process (high
// priority): main_a, main_b, cand_a, cand_b — each compiled against its own
// runtime copy, so each has its own type feedback and JIT decisions. Every
// cell is warmed on all four (a shared runtime helper's feedback sees every
// receiver, as in the full microbench), then timed in `blocks` rounds of one
// `B`-call block per instance, the order rotated per round. Statistic = the
// Q-quantile (default p10) of the block times: preemption on a shared
// machine only ADDS time, so a low quantile is the noise-robust estimate of
// the code's own cost.
//   ratio = mean(cand_a, cand_b) / mean(main_a, main_b)
//   A/A   = the larger of |main_b/main_a - 1| and |cand_b/cand_a - 1|
//           (timing noise AND JIT-decision luck between instances)
//   RED   = ratio > 1.10 + A/A
//
//   node p10_ab.mjs main_a.mjs main_b.mjs cand_a.mjs cand_b.mjs [blocks=101] [B=2000]
//   env P10_Q (quantile, default 0.1), P10_JSON (write rows as JSON)
import os from "node:os";
import { writeFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
try { os.setPriority(os.constants.priority.PRIORITY_HIGH); } catch (e) { console.error("priority:", e.message); }
const [ma, mb, ca, cb, blocksS = "101", BS = "2000"] = process.argv.slice(2);
const TAGS = ["main_a", "main_b", "cand_a", "cand_b"];
const I = {};
for (const [t, p] of [["main_a", ma], ["main_b", mb], ["cand_a", ca], ["cand_b", cb]]) I[t] = await import(pathToFileURL(p).href);
const blocks = +blocksS, B = +BS;
const Q = +(process.env.P10_Q ?? "0.1");
const quant = (xs) => { const s = [...xs].sort((a, b) => a - b); return s[Math.floor((s.length - 1) * Q)]; };
const CELLS = I.main_a.CELLS;
for (const t of TAGS) if (I[t].CELLS.join() !== CELLS.join()) throw new Error(`cell list differs for ${t}`);
const n = CELLS.length;
const recv = {};
for (const t of TAGS) recv[t] = CELLS.map((_, k) => I[t].MKS[k]());
const bad = new Set();
for (let k = 0; k < n; k++) for (const t of TAGS) { try { I[t].FNS[k](recv[t][k], 5000); } catch (e) { bad.add(k); } }
console.log("excluded (raised on a build): " + [...bad].map((k) => CELLS[k]).join(" "));
const rows = [];
for (let k = 0; k < n; k++) {
    if (bad.has(k)) continue;
    const t = Object.fromEntries(TAGS.map((x) => [x, []]));
    for (let b = 0; b < blocks; b++) for (let j = 0; j < 4; j++) {
        const tag = TAGS[(j + b) % 4], f = I[tag].FNS[k], r = recv[tag][k];
        const t0 = performance.now(); f(r, B); t[tag].push(performance.now() - t0);
    }
    const q = Object.fromEntries(TAGS.map((x) => [x, quant(t[x])]));
    const m = (q.main_a + q.main_b) / 2, h = (q.cand_a + q.cand_b) / 2;
    const aa = Math.max(Math.abs(q.main_b / q.main_a - 1), Math.abs(q.cand_b / q.cand_a - 1));
    rows.push({ cell: CELLS[k], main_ns: m * 1e6 / B, cand_ns: h * 1e6 / B, ratio: h / m, aa,
        inst_ns: Object.fromEntries(TAGS.map((x) => [x, q[x] * 1e6 / B])) });
}
rows.sort((a, b) => b.ratio - a.ratio);
for (const x of rows) {
    x.red = x.ratio > 1.10 + x.aa;
    console.log(`${x.cell.padEnd(32)} ${x.main_ns.toFixed(1).padStart(8)}ns ${x.cand_ns.toFixed(1).padStart(8)}ns ${x.ratio.toFixed(3).padStart(7)}  ±${x.aa.toFixed(3)}${x.red ? "  RED" : ""}`);
}
const band = Math.max(...rows.map((x) => x.aa));
const med = [...rows.map((x) => x.aa)].sort((a, b) => a - b)[Math.floor(rows.length / 2)];
console.log(`cells=${rows.length} red=${rows.filter((x) => x.red).length} A/A band max=±${band.toFixed(3)} median=±${med.toFixed(3)} (q=${Q}, ${blocks} rounds x ${B} calls, 2 main + 2 cand instances)`);
if (process.env.P10_JSON) writeFileSync(process.env.P10_JSON, JSON.stringify({ rows, band, median_band: med, q: Q, blocks, B, excluded: [...bad].map((k) => CELLS[k]) }, null, 1));
