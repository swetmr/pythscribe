// ═══ A.11 R19 r1 (B3) — THE range immutability authority, with its paired control ═══
//
// A range is a branded JS Array (`__PY_RANGE`: the normalised bounds). Every
// Python store into a sequence asks ONE predicate (`__pyImmutableSeq`: tuple
// OR range) and the method classifier (`__pyMethKind`) gives a range its own
// kind (rows: count / index), so:
//   * EVERY list method name the method table carries (generated from
//     __PY_SIGS, never hand-listed) is CPython's AttributeError on a range,
//     through both the call twin and the value read (pyBoundMethod);
//   * item / slice assignment + deletion, `+=`, `*=`, bisect.insort,
//     heapq.*, random.shuffle raise, and the range is left untouched;
//   * `<`/`<=`/`>`/`>=` raise (CPython: a range has no ordering) and
//     json.dumps raises "Object of type range is not JSON serializable".
// Paired NEGATIVE CONTROL: the same rows run against a MUTANT runtime (a copy
// of src/ whose predicate forgets the range and whose classifier calls a range
// a list) and must go RED — a gate that stays green on the mutant is vacuous.
//
// Goldens: CPython 3.14.7 (`range(5).append` → AttributeError "'range' object
// has no attribute 'append'"; `r[0] = 1` → "'range' object does not support
// item assignment"; `range(3) < range(4)` → "'<' not supported between
// instances of 'range' and 'range'").

import { test } from "node:test";
import assert from "node:assert/strict";
import { cpSync, mkdtempSync, readFileSync, writeFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));

// The rows, parameterised by the runtime module set under test. Each row
// returns null when the runtime behaves like CPython, else a failure string.
async function rows(base) {
    const R = await import(pathToFileURL(path.join(base, "runtime.js")).href);
    const O = await import(pathToFileURL(path.join(base, "operators.js")).href);
    const J = await import(pathToFileURL(path.join(base, "stdlib", "json.js")).href);
    const H = await import(pathToFileURL(path.join(base, "stdlib", "heapq.js")).href);
    const B = await import(pathToFileURL(path.join(base, "stdlib", "bisect.js")).href);
    const RND = await import(pathToFileURL(path.join(base, "stdlib", "random.js")).href);
    const out = [];
    const fresh = () => R.pyRange(5);
    const intact = (r) => O.pyRepr(r) === "range(0, 5)" && r.length === 5 && r.every((v, i) => v === i);
    const expectErr = (label, kind, msg, fn) => {
        const r = fresh();
        try {
            fn(r);
        } catch (e) {
            if (e.name !== kind) return out.push(`${label}: raised ${e.name} (${e.message}), want ${kind}`);
            if (msg !== null && String(e.message ?? e.args?.[0]) !== msg) {
                return out.push(`${label}: message ${JSON.stringify(e.message)}, want ${JSON.stringify(msg)}`);
            }
            if (!intact(r)) out.push(`${label}: raised but the range was mutated -> ${O.pyRepr(r)} ${JSON.stringify([...r])}`);
            return;
        }
        out.push(`${label}: no ${kind} (range now ${O.pyRepr(r)} ${JSON.stringify([...r])})`);
    };
    // (1) generated: every list method name with no range row.
    const listNames = Object.keys(R.__PY_SIGS).filter((k) => k.startsWith("list.")).map((k) => k.slice(5));
    const rangeNames = new Set(Object.keys(R.__PY_SIGS).filter((k) => k.startsWith("range.")).map((k) => k.slice(6)));
    const twins = R.__pyMethTwinRegistry();
    let generated = 0;
    for (const m of listNames) {
        if (rangeNames.has(m)) continue;
        generated++;
        const want = `'range' object has no attribute '${m}'`;
        expectErr(`pyBoundMethod(range, ${m})`, "AttributeError", want, (r) => R.pyBoundMethod(r, m));
        const twin = twins.get(m);
        if (twin === undefined) { out.push(`no twin registered for list.${m}`); continue; }
        expectErr(`${m}() twin on range`, "AttributeError", want, (r) => twin(r, 1));
        // the generated check-once fast entries (pyX$N) are the hot call path
        for (const [exp, fn] of Object.entries(R)) {
            if (typeof fn !== "function" || !new RegExp(`^${twin.name}\\$\\d$`).test(exp)) continue;
            const argc = Number(exp.slice(-1));
            expectErr(`${exp} on range`, "AttributeError", want, (r) => fn(r, ...Array(argc).fill(0)));
        }
    }
    if (generated < 8) out.push(`only ${generated} generated list-method rows (the table shrank?)`);
    // (2) the range's own methods + attributes still answer.
    {
        const r = R.pyRange(1, 10, 3);
        if (R.pyIndex(r, 7) !== 2 || R.pyCount(r, 4) !== 1) out.push("range.index / range.count wrong");
        const a = ["start", "stop", "step"].map((n) => R.pyBoundMethod(r, n));
        if (a.join() !== "1,10,3") out.push(`range attributes ${a}`);
    }
    // (3) stores, in-place ops, stdlib in-place algorithms.
    const ITEM = "'range' object does not support item assignment";
    const DEL = "'range' object doesn't support item deletion";
    expectErr("r[0] = 9", "TypeError", ITEM, (r) => R.pySetItem(r, 0, 9));
    expectErr("del r[0]", "TypeError", DEL, (r) => R.pyDelItem(r, 0));
    expectErr("r[1:2] = [9]", "TypeError", ITEM, (r) => R.pySetSlice(r, 1, 2, null, [9]));
    expectErr("del r[1:3]", "TypeError", DEL, (r) => R.pyDelSlice(r, 1, 3, null));
    expectErr("r += [1]", "TypeError", null, (r) => O.pyIAdd(r, [1]));
    expectErr("r *= 2", "TypeError", null, (r) => O.pyIMul(r, 2));
    expectErr("bisect.insort(r, 2)", "AttributeError", "'range' object has no attribute 'insert'", (r) => B.insort(r, 2));
    expectErr("heapq.heappush(r, 1)", "TypeError", "heappush() argument 1 must be list, not range", (r) => H.heappush(r, 1));
    expectErr("heapq.heapify(r)", "TypeError", "heapify() argument must be list, not range", (r) => H.heapify(r));
    expectErr("heapq.heappop(r)", "TypeError", "heappop() argument must be list, not range", (r) => H.heappop(r));
    expectErr("random.shuffle(r)", "TypeError", ITEM, (r) => RND.shuffle(r));
    // (4) no ordering; not JSON.
    for (const [op, fn] of [["<", O.pyLt], ["<=", O.pyLe], [">", O.pyGt], [">=", O.pyGe]]) {
        expectErr(`range ${op} range`, "TypeError", `'${op}' not supported between instances of 'range' and 'range'`,
            (r) => fn(r, R.pyRange(4)));
    }
    expectErr("json.dumps(range)", "TypeError", "Object of type range is not JSON serializable", (r) => J.dumps(r));
    // (5) a list stays a list (the guard is no blanket refusal).
    {
        const xs = [3, 1, 2];
        R.pySetItem(xs, 0, 5); O.pyIAdd(xs, [7]);
        if (JSON.stringify(xs) !== "[5,1,2,7]" || O.pyLt([1], [2]) !== true) out.push("list path broken");
    }
    return out;
}

test("B3: a range is immutable through every Python mutator (generated rows)", async () => {
    const bad = await rows(HERE);
    assert.deepEqual(bad, []);
});

test("B3 paired control: a mutant that skips the immutability authority goes RED", async () => {
    const dir = mkdtempSync(path.join(tmpdir(), "pyths-range-mutant-"));
    try {
        cpSync(HERE, dir, { recursive: true, filter: (p) => !p.endsWith(".test.mjs") });
        const rt = path.join(dir, "runtime.js");
        let src = readFileSync(rt, "utf8");
        const pred = "return a.__pytuple__ === true || a[__PY_RANGE] !== undefined;";
        const kind = 'recv[__PY_RANGE] !== undefined ? "range" : "list"'; // (`__pyMethKind`: the range kind)
        assert.ok(src.includes(pred) && src.includes(kind), "mutation anchors moved: update the control");
        src = src.replace(pred, "return a.__pytuple__ === true;").replace(kind, '"list"');
        writeFileSync(rt, src);
        const bad = await rows(dir);
        // The mutant must fail the generated mutator rows AND the stores.
        assert.ok(bad.some((b) => b.includes("append")), `mutant stayed green on append: ${bad.join("\n")}`);
        assert.ok(bad.some((b) => b.startsWith("r[0] = 9")), `mutant stayed green on item assignment: ${bad.join("\n")}`);
    } finally {
        rmSync(dir, { recursive: true, force: true });
    }
});
