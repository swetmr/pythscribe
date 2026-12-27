// Spec 29-09-26-lib-js-branded-repr R1′ / V2′ — the dict-producer STRUCTURAL
// GATE (runtime/scripts/check_dict_producers.mjs): every runtime producer of a
// plain-object dict that stores natively reaches a brand-authority sink, or is
// allowlisted with a reason. Paired NEGATIVE CONTROLS (each must go RED):
//   P-a  the r4 regression re-applied: re.Match.groupdict stores natively;
//   P-b  an unrecognized `__pyNewDict()` form (fail-closed allocator rule);
//   P-c  a stale allowlist entry;
//   P-d..P-g (#490s r5) a dotted-member target, a non-empty / multi-line literal,
//        a Reflect.set store, and a store through an alias of the producer.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { auditDictProducers, auditSource, ALLOWLIST } from "../scripts/check_dict_producers.mjs";
import * as R from "./runtime.js";
import * as re from "./stdlib/re.js";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const RE_SRC = readFileSync(path.join(HERE, "stdlib", "re.js"), "utf8");
const ROUTED = "__pyDictWrite(result, key, value !== undefined ? value : (dflt !== undefined ? dflt : null));";
const NATIVE = "result[key] = value !== undefined ? value : (dflt !== undefined ? dflt : null);";

test("G1: every runtime dict producer reaches a brand-authority sink (or is allowlisted)", () => {
    const { bad, files } = auditDictProducers();
    assert.deepEqual(bad, []);
    assert.ok(files >= 30, `only ${files} runtime files audited`);
});

test("P-a (control): re-applying the groupdict native store turns the gate RED", () => {
    assert.ok(RE_SRC.includes(ROUTED), "groupdict no longer routes through __pyDictWrite — update the control");
    const reverted = RE_SRC.replace(ROUTED, NATIVE);
    const { bad } = auditSource("runtime/src/stdlib/re.js", reverted);
    assert.equal(bad.length, 1, bad.join("\n"));
    assert.match(bad[0], /re\.js:\d+: dict producer `result` in groupdict\(\)/);
    assert.deepEqual(auditSource("runtime/src/stdlib/re.js", RE_SRC).bad, []);
});

test("P-b (control): an unrecognized __pyNewDict() producer form is RED (fail-closed)", () => {
    const src = "export function f(xs) {\n    return xs.map(() => __pyNewDict());\n}\n";
    assert.match(auditSource("x.js", src).bad.join("\n"), /unrecognized __pyNewDict\(\) producer form/);
    const ok = "export function f(k, v) {\n    const d = __pyNewDict();\n    __pyDictWrite(d, k, v);\n    return d;\n}\n";
    assert.deepEqual(auditSource("x.js", ok).bad, []);
    const scan = "export function f(k, v) {\n    const d = __pyNewDict();\n    d[k] = v;\n    return __pyDictBrandScan(d);\n}\n";
    assert.deepEqual(auditSource("x.js", scan).bad, []);
});

test("P-c (control): a stale allowlist entry is RED", () => {
    const { bad } = auditDictProducers(undefined, { ...ALLOWLIST, "runtime/src/nope.js::f::d": "stale" });
    assert.deepEqual(bad, ["stale allowlist entry (no such producer): runtime/src/nope.js::f::d"]);
});

test("V2′ SPOT (runtime): groupdict(callable default) under a twin-named group is a branded dict", () => {
    const g = () => "g-called";
    const m = re.match("(?P<get>a)?(?P<keys>b)?c", "c");
    const d = m.groupdict(g);
    assert.equal(R.__pyIsDict(d), true);
    assert.equal(R.pyDictGet(d, "zz", 5), 5);
    // U-1b: brand only when needed — no callable stored, no brand.
    assert.equal(R.__pyIsDict(m.groupdict()), false);
    // jsc1 R1 (#572): a callable default under ANY group name brands (the dict's keys are data)
    assert.equal(R.__pyIsDict(re.match("(?P<x>a)?b", "b").groupdict(g)), true);
});

// #490s r5 (fable r2 should-fix c): the allocation/store forms the gate used to
// miss. Each P-control is a minimal producer that stores natively with no sink
// and MUST go RED; its twin ending in __pyDictBrandScan MUST stay GREEN (so the
// control is not just an over-broad matcher).
const RED_FORMS = {
    "P-d dotted member target": "export function f(o, k, v) {\n    o.cache = __pyNewDict();\n    o.cache[k] = v;\n    return o.cache;\n}\n",
    "P-e non-empty literal": "export function f(k, v) {\n    const d = { a: 1 };\n    d[k] = v;\n    return d;\n}\n",
    "P-e multi-line literal": "export function f(k, v) {\n    const d = {\n        a: 1,\n    };\n    d[k] = v;\n    return d;\n}\n",
    "P-f Reflect.set store": "export function f(k, v) {\n    const d = __pyNewDict();\n    Reflect.set(d, k, v);\n    return d;\n}\n",
    "P-g alias of a producer": "export function f(k, v) {\n    const r = __pyNewDict();\n    const o = r;\n    o[k] = v;\n    return r;\n}\n",
};
for (const [name, src] of Object.entries(RED_FORMS)) {
    test(`${name} (control): a native store with no sink is RED; the branded twin is GREEN`, () => {
        const { bad } = auditSource("x.js", src);
        assert.equal(bad.length, 1, `stayed GREEN:\n${src}`);
        assert.match(bad[0], /stores natively with no brand-authority sink/);
        const twin = src.replace(/\n    return ([\w.]+);\n\}\n$/, "\n    return __pyDictBrandScan($1);\n}\n");
        assert.notEqual(twin, src, "twin rewrite did not apply");
        assert.deepEqual(auditSource("x.js", twin).bad, [], `branded twin went RED:\n${twin}`);
    });
}
