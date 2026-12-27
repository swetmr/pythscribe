// Count controls of the json module's fast paths (deterministic counts, no wall clock).
//  - loads: every container of the parsed tree carries the creation stamp, and the parse path calls no
//    `WeakSet.prototype.delete` (the checked writer `own` forgets each object it stamps; a container the parse just
//    allocated was never seen, so the scan stamps it once with the unchecked list / dict writer).
//  - dumps: a str with no code unit to escape is never run through `String.prototype.replace`, and no container's
//    text is built with `Array.prototype.join` (the encoder appends item by item).
// Each value is CPython 3.14's (json.dumps / json.loads), so a mutant that breaks the text goes RED here too.
import { test } from "node:test";
import assert from "node:assert/strict";
import { dumps, loads } from "./json.js";

const stamp = globalThis[Symbol.for("pyths.made.stamp")];

function counting(proto, name, f) {
    const orig = proto[name];
    let n = 0;
    proto[name] = function (...a) { n++; return orig.apply(this, a); };
    try { return [f(), n]; } finally { proto[name] = orig; }
}
function containers(v, out = []) {
    if (v === null || typeof v !== "object" || !(Array.isArray(v) || Object.getPrototypeOf(v) === Object.prototype)) return out;
    out.push(v);
    if (Array.isArray(v)) for (const x of v) containers(x, out);
    else for (const k of Object.keys(v)) containers(v[k], out);
    return out;
}

// documents that keep JSON.parse's tree: no number needs the token rule; integers only; a float token that is
// integer-valued (the patch path); an unsafe integer (the patch path after the full scan)
const DOCS = [
    ['[{"id": 1, "name": "a", "tags": ["x", "y"], "sub": {"k": [[], {}]}}, {"id": 2}]', 8],
    ['{"a": [1, 2.5, null, true], "b": {"c": "d"}}', 3],
    ['{"f": [1.0, 2, {"g": 3e2}]}', 3],
    ['[9007199254740993, {"x": [1]}]', 3],
    ['[{"a": "x", "b": [true, null, 2.5]}, []]', 4], // no integer: the scan's tree is returned at once
];

test("loads stamps every parsed container once, without the checked writer", () => {
    for (const [text, n] of DOCS) {
        const [v, deletes] = counting(WeakSet.prototype, "delete", () => loads(text));
        const cs = containers(v);
        assert.equal(cs.length, n, text);
        for (const c of cs) assert.equal(stamp.has(c), true, `unstamped container in ${text}`);
        assert.equal(deletes, 0, `own() forgot ${deletes} objects in ${text}`);
    }
});

test("loads values are CPython's on the fast paths", () => {
    assert.equal(dumps(loads(DOCS[0][0])), '[{"id": 1, "name": "a", "tags": ["x", "y"], "sub": {"k": [[], {}]}}, {"id": 2}]');
    assert.equal(dumps(loads(DOCS[2][0])), '{"f": [1.0, 2, {"g": 300.0}]}');
    assert.equal(dumps(loads(DOCS[3][0])), '[9007199254740993, {"x": [1]}]');
    assert.equal(dumps(loads('{"b": 1, "1": 2}')), '{"b": 1, "1": 2}'); // document order (the rebuild path)
});

test("dumps copies a str with nothing to escape and appends each container's items", () => {
    const doc = [{ id: 1, title: "Item 1 beta", tags: ["red", "x"] }, { id: 2, title: "Item 2 alpha", tags: [] }];
    const [[out, joins], replaces] = counting(String.prototype, "replace",
        () => counting(Array.prototype, "join", () => dumps(doc)));
    assert.equal(out, '[{"id": 1, "title": "Item 1 beta", "tags": ["red", "x"]}, {"id": 2, "title": "Item 2 alpha", "tags": []}]');
    assert.equal(replaces, 0);
    assert.equal(joins, 0);
    const [ind, r2] = counting(String.prototype, "replace", () => dumps({ a: ["x", { b: "y" }] }, { indent: 2 }));
    assert.equal(ind, '{\n  "a": [\n    "x",\n    {\n      "b": "y"\n    }\n  ]\n}');
    assert.equal(r2, 0);
});

test("dumps escapes each str key once per call", () => {
    const rows = Array.from({ length: 50 }, (_, i) => ({ id: i, total: 2 * i, ok: i % 2 === 0 }));
    const [out, tests] = counting(RegExp.prototype, "test", () => dumps(rows));
    assert.equal(out.slice(0, 74), '[{"id": 0, "total": 0, "ok": true}, {"id": 1, "total": 2, "ok": false}, {"');
    assert.equal(tests, 3); // the three keys; no str value, and ints and bools are not escape-tested
    const [o2, t2] = counting(RegExp.prototype, "test", () => dumps([{ "a\n": 1 }, { "a\n": 2 }], { sort_keys: true, indent: 1 }));
    assert.equal(o2, '[\n {\n  "a\\n": 1\n },\n {\n  "a\\n": 2\n }\n]');
    assert.equal(t2, 1);
});

test("dumps escapes exactly the code units CPython escapes", () => {
    const s = 'q"\\\n\t\u0001é\u{1F600}\uD800';
    const [a, ra] = counting(String.prototype, "replace", () => dumps(s));
    assert.equal(a, '"q\\"\\\\\\n\\t\\u0001\\u00e9\\ud83d\\ude00\\ud800"');
    assert.equal(ra, 1);
    assert.equal(dumps(s, { ensure_ascii: false }), '"q\\"\\\\\\n\\t\\u0001é\u{1F600}\uD800"');
    assert.equal(dumps("é", { ensure_ascii: false }), '"é"');
    assert.equal(dumps("~ "), '"~ "');
    assert.equal(dumps("\x7f"), '"\\u007f"');
});

test("dumps finds a circular reference at any depth", () => {
    const a = [];
    a.push(a);
    assert.throws(() => dumps(a), /Circular reference detected/);
    let deep = [];
    const root = deep;
    for (let i = 0; i < 40; i++) { const n = []; deep.push(n); deep = n; }
    deep.push(root);
    assert.throws(() => dumps(root), /Circular reference detected/);
    const shared = [1];
    assert.equal(dumps([shared, shared, { k: shared }]), "[[1], [1], {\"k\": [1]}]");
});
