// Spec 29-09-26-lib-js-branded-repr R3 / V6 / V7 — the check-once fast
// entries are ONE authority with the generic twins:
//   S1  the generated block + the codegen table are up to date with the
//       authority (registered twins x __PY_SIGS) — regenerated in memory;
//   S2  every (helper, arity) the codegen may emit exists, and vice versa;
//   D1  fast ≡ generic: over a receiver battery x argument pool, every fast
//       entry returns the same value / raises the same exception type /
//       leaves the same receiver state as the exact generic twin (PBT-style,
//       seeded); this is the obligation "the fast guard and __pyMethKind are
//       ONE authority";
//   M1  lookup multiplicity: a property-backed member is read ONCE.
// Paired NEGATIVE CONTROLS (each must be detected by D1's comparator):
//   C1  a fast entry that guards on KIND ONLY (no override test) — the
//       user-class / interop rows diverge (V7 a);
//   C2  a forward arm that forwards a builtin bytes receiver (V7 b);
//   C3  a fast entry that accepts an impossible arity (V6).
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import * as R from "./index.js";
import * as RT from "./runtime.js";
import { generate, spliceRuntime, spliceBrandKeys } from "../scripts/gen_fast_entries.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const RUST = path.resolve(HERE, "..", "..", "crates", "pyths_codegen_js", "src", "fast_entries.rs");

test("S1: generated fast entries + codegen table are up to date with the authority", async () => {
    const { js, bk, rust } = await generate();
    const src = readFileSync(path.join(HERE, "runtime.js"), "utf8");
    assert.equal(spliceRuntime(src, js), src, "runtime.js fast-entry block is STALE — run node runtime/scripts/gen_fast_entries.mjs");
    assert.equal(spliceBrandKeys(src, bk), src, "runtime.js dict brand-keys block is STALE — run node runtime/scripts/gen_fast_entries.mjs");
    // U-1b control: dropping one brand key (e.g. a non-dict twin name) is a drift.
    assert.notEqual(spliceBrandKeys(src, bk.replace('"append", ', "")), src);
    assert.equal(readFileSync(RUST, "utf8"), rust, "fast_entries.rs is STALE — run node runtime/scripts/gen_fast_entries.mjs");
    // Control: a one-entry drift of the table is reported.
    assert.notEqual(rust.replace(/\("pyAppend", &\[1\], false\),\n/, ""), rust);
});

const table = [...readFileSync(RUST, "utf8").matchAll(/\("(\w+)", &\[([\d, ]*)\], (true|false)\)/g)]
    .map((m) => ({ h: m[1], ar: m[2] ? m[2].split(",").map((x) => Number(x.trim())) : [], v: m[3] === "true" }));

test("S2: every listed (helper, arity) is a fast-entry export and vice versa", () => {
    const listed = new Set();
    for (const { h, ar, v } of table) {
        for (const a of ar) { listed.add(`${h}$${a}`); assert.equal(typeof RT[`${h}$${a}`], "function", `${h}$${a}`); }
        if (v) { listed.add(`${h}$v`); assert.equal(typeof RT[`${h}$v`], "function", `${h}$v`); }
    }
    const exported = Object.keys(RT).filter((k) => /^py\w+\$(\d|v)$/.test(k));
    assert.deepEqual(exported.filter((k) => !listed.has(k)), []);
    assert.ok(listed.size >= 100, `only ${listed.size} fast entries`);
});

// ---- D1: fast ≡ generic ---------------------------------------------------
class PyUser { append(x) { return ["U.append", x]; } get(k) { return ["U.get", k]; } strip() { return "U.strip"; } count(x) { return ["U.count", x]; } }
PyUser.__mro__ = [PyUser];
class Bare {}
Bare.__mro__ = [Bare];
// #490s V5 perf: the method-miss helpers route a PyObject instance (a compiled
// class) past the classifier — the battery carries PyObject receivers so D1
// checks that arm against the generic twin: Python methods, a NON-callable
// attribute under a method name, and no member at all.
class PyObjU extends R.PyObject { append(x) { return ["PO.append", x]; } get(k, d) { return ["PO.get", k, d]; } keys() { return ["PO.keys"]; } strip() { return "PO.strip"; } }
R.__pyClass(PyObjU, [], "PyObjU");
class PyObjAttr extends R.PyObject { constructor() { super(); this.append = 7; this.get = "g"; this.keys = null; } }
R.__pyClass(PyObjAttr, [], "PyObjAttr");
const P = (await import("./stdlib/collections.js")).namedtuple("P", "x y");
// A float-branded JS object with NATIVE dict-view members (the WASM glue's
// brand class shape): the classifier answers "fwd" (the member's own value,
// no interop shape), which the per-twin foreign miss must not short-cut.
class FBrand { get __pyfloat__() { return true; } valueOf() { return 8; } keys() { return ["fk"].values(); } get(k) { return `fg:${k}`; } sort() { return "fs"; } }
const receivers = () => [
    ["str", "abcab"], ["list", [3, 1, 2]], ["tuple", R.pyTuple(3, 1, 2)], ["nt", new P(2, 1)],
    ["set", R.pySetOf([1, 2, 3])], ["frozenset", R.pyFrozensetOf([1, 2])], ["jsset", new Set([1, 2])],
    ["pydict", new R.PyDict([[1, "x"], [2, "y"]])], ["map", new Map([["a", 1]])],
    ["dict", R.__pyDictBrand({ a: 1, b: 2 })], ["dictfn", R.__pyDictBrand({ get: () => "F", append: () => "F", a: 1 })],
    ["json", JSON.parse('{"a": 1, "b": 2}')], ["jsonfn", { get: (k) => `jf:${k}`, keys: () => ["jk"], append: (x) => `ja:${x}` }],
    ["created", Object.create(R.__pyDictBrand({ a: 1 }))], ["user", new PyUser()], ["bare", new Bare()],
    ["pyobj", new PyObjU()], ["pyobjattr", new PyObjAttr()], ["pyobjbare", new R.PyObject()],
    ["usp", new URLSearchParams("a=1&b=2")], ["u8", new TextEncoder().encode("ab")], ["bytes", R.pyBytesOf([97, 98])],
    ["bytearray", R.pyBytearrayOf([97, 98])], ["none", null], ["num", 5],
    // V5 pass 2: the miss's no-store arm — a float/complex brand (the
    // classifier's "fwd"/"absent" arm), a branded dict holding a callable
    // under a NON-dict method name, an unbranded JS object with methods of
    // the list/set/str twins, a JS class instance (no __mro__), a function.
    ["pyfloat", R.__pyF(8)], ["complex", new R.PyComplex(1, 2)], ["fbrand", new FBrand()],
    ["dictsort", R.__pyDictBrand({ sort: () => "F", add: () => "F", upper: () => "F" })],
    ["jsonsort", { sort: () => "js", add: (x) => `ja:${x}`, upper: () => "JU", copy: () => "jc" }],
    ["jscls", new (class JsK { sort() { return "k"; } keys() { return new Set(["kk"]).values(); } get(k) { return null; } })()],
    ["fn", Object.assign(function f() {}, { add: () => "fa" })],
];
const POOL = ["a", 1, 0, -1, "b", null, [1], R.__pyDictBrand({ c: 3 }), R.pySetOf([1])];
let seed = 12345;
const rnd = (n) => { seed = (seed * 1103515245 + 12345) & 0x7fffffff; return seed % n; };
const snap = (v) => { try { return R.pyRepr(v).replace(/0x[0-9a-f]+/g, "0x?"); } catch (e) { return `<repr ${e.constructor.name}>`; } };
function outcome(fn, mk, args) {
    const r = mk();
    let v;
    try { v = `= ${snap(fn(r, ...args))}`; } catch (e) { v = `! ${e.constructor.name}`; }
    return `${v} | ${snap(r)}`;
}
function compare(fastFor, label) {
    const bad = [];
    for (const { h, ar } of table) {
        const generic = RT[h];
        for (const a of ar) {
            const fast = fastFor(h, a);
            if (typeof fast !== "function") continue;
            for (let rep = 0; rep < 3; rep++) {
                const args = Array.from({ length: a }, () => POOL[rnd(POOL.length)]);
                for (const [rn] of receivers()) {
                    const mk = () => receivers().find(([n]) => n === rn)[1];
                    const f = outcome(fast, mk, args), g = outcome(generic, mk, args);
                    if (f !== g) bad.push(`${label} ${h}$${a}(${rn}, ${args.map(snap).join(", ")}): fast ${f} vs generic ${g}`);
                }
            }
        }
    }
    return bad;
}

test("D1: every fast entry ≡ the exact generic twin over the receiver battery", () => {
    const bad = compare((h, a) => RT[`${h}$${a}`], "fast");
    assert.deepEqual(bad.slice(0, 20), []);
});

test("C1 (V7a control): a kind-only guard (no override test) is caught by D1", () => {
    const kindOnly = (h, a) => (h === "pyAppend" && a === 1
        ? (r, x) => (Array.isArray(r) || typeof r === "object" ? (Array.prototype.push.call(r, x), null) : RT.pyAppend(r, x))
        : undefined);
    assert.ok(compare(kindOnly, "ctl").length > 0, "D1 failed to detect a kind-only fast guard");
});

test("C2 (V7b control): forwarding a builtin bytes receiver is caught by D1", () => {
    const fwdBytes = (h, a) => (h === "pyListReverse" && a === 0
        ? (r) => (r instanceof Uint8Array ? r.reverse() : RT.pyListReverse$0(r))
        : undefined);
    assert.ok(compare(fwdBytes, "ctl").some((m) => /\((u8|bytes|bytearray)/.test(m)), "D1 failed to detect a bytes forward");
});

test("C3 (V6 control): a fast entry accepting an impossible arity is caught", () => {
    // `xs.append(1, 2)` must raise TypeError through the generic binder.
    const loose = (r, x) => { r.push(x); return null; };
    const g = outcome(RT.pyAppend, () => [1], [1, 2]);
    const f = outcome(loose, () => [1], [1, 2]);
    assert.notEqual(f, g);
    assert.match(g, /TypeError/);
});

test("M1: a property-backed member is read once on the forward arm", () => {
    let reads = 0;
    class Pr { get get() { reads++; return (k) => `prop:${k}`; } }
    Pr.__mro__ = [Pr];
    assert.equal(RT.pyDictGet$1(new Pr(), "a"), "prop:a");
    assert.equal(reads, 1);
    reads = 0;
    class Pa { get append() { reads++; return (x) => `pa:${x}`; } }
    Pa.__mro__ = [Pa];
    assert.equal(RT.pyAppend$1(new Pa(), 1), "pa:1");
    assert.equal(reads, 1);
    // #490s V5: the PyObject check-once arm reads the member once too.
    reads = 0;
    class Po extends R.PyObject { get append() { reads++; return (x) => `po:${x}`; } get get() { reads++; return (k) => `pg:${k}`; } }
    assert.equal(RT.pyAppend$1(new Po(), 1), "po:1");
    assert.equal(RT.pyDictGet$1(new Po(), "a"), "pg:a");
    assert.equal(reads, 2);
});

// #490s V5 perf SPOTs: list.remove's typed fast compare (an identical element
// matches; a non-identical str/number of the needle's type never does; every
// other pair is pyEq) keeps CPython's first-equal-element semantics.
test("R1: list.remove fast compare keeps value equality (bool≡int, boxed float, __eq__)", () => {
    const xs = [3, true, 1];
    RT.pyRemove$1(xs, 1); // True == 1 is the FIRST equal element
    assert.deepEqual(xs, [3, 1]);
    const f = R.pyFloat(1);
    const ys = ["1", f, 1];
    RT.pyRemove$1(ys, 1); // the boxed 1.0 equals 1; the str "1" does not
    assert.equal(ys.length, 2); assert.equal(ys[0], "1"); assert.equal(ys[1], 1);
    class Eq { __eq__(o) { return o === "x"; } }
    const e = new Eq();
    const zs = ["a", e, "x"];
    RT.pyRemove$1(zs, "x"); // an object's __eq__ is consulted for a str needle
    assert.deepEqual(zs, ["a", "x"]);
    assert.throws(() => RT.pyRemove$1([NaN, "1", 2], 1), R.ValueError);
    const ws = [[1, 2], R.pyTuple(1, 2)];
    RT.pyRemove$1(ws, R.pyTuple(1, 2)); // a list never equals a tuple
    assert.equal(ws.length, 1); assert.ok(Array.isArray(ws[0]) && ws[0].__pytuple__ !== true);
});

// ---- K1: keyword-shaped entries ≡ the generic twin with a marked carrier ----
// Every `H$K` export (KW_ENTRIES), every receiver of the battery, a pool of
// keyword shapes — valid, unexpected, positional/keyword conflict, missing —
// so a replayed plan that diverges from the ONE binder is caught.
const KW_TABLE = [...readFileSync(RUST, "utf8").split("pub static KW_ENTRIES")[1].split("];")[0].matchAll(/"(\w+)"/g)].map((m) => m[1]);
const KW_SHAPES = [
    [[], ["key"]], [[], ["reverse"]], [[], ["key", "reverse"]], [[], ["bogus"]],
    [["a"], ["maxsplit"]], [[","], ["maxsplit"]], [[], ["sep", "maxsplit"]], [[","], ["sep"]],
    [[], ["keepends"]], [[], ["tabsize"]], [[], ["encoding"]], [["x"], ["count"]], [["a", "b"], ["count"]],
    [[], ["old", "new"]], [[1, 2, 3], ["key"]],
];
function kwOutcome(call, mk) {
    const r = mk();
    let v;
    try { v = `= ${snap(call(r))}`; } catch (e) { v = `! ${e.constructor.name}: ${e.message}`; }
    return `${v} | ${snap(r)}`;
}
test("K1: every keyword-shaped entry ≡ the generic twin (values, errors, receiver state)", () => {
    assert.ok(KW_TABLE.length >= 5, `only ${KW_TABLE.length} keyword entries`);
    const bad = [];
    const vals = [(x) => -x, true, 1, ",", 4, "utf-8", "b"];
    for (const h of KW_TABLE) {
        assert.equal(typeof RT[`${h}$K`], "function", `${h}$K`);
        for (const [pos, names] of KW_SHAPES) {
            const kv = names.map((_, i) => vals[(i + names.length) % vals.length]);
            for (const [rn] of receivers()) {
                const mk = () => receivers().find(([n]) => n === rn)[1];
                for (let rep = 0; rep < 2; rep++) { // rep 1 replays the cached plan
                    const f = kwOutcome((r) => RT[`${h}$K`](r, pos.length, names.join(","), ...pos, ...kv), mk);
                    const bag = {};
                    names.forEach((k, i) => { bag[k] = kv[i]; });
                    const g = kwOutcome((r) => RT[h](r, ...pos, R.__pyMarkKw(bag)), mk);
                    if (f !== g) bad.push(`${h}$K(${rn}; ${pos.map(snap)}; ${names}) rep${rep}: fast ${f} vs generic ${g}`);
                }
            }
        }
    }
    assert.deepEqual(bad.slice(0, 20), []);
});

test("K2 (control): a plan that drops the hole of an unbound slot is caught by K1's comparison", () => {
    // int(base=16): the unbound `x` slot must stay a HOLE (CPython's
    // "missing string argument"); a packed replay would read it as present.
    const b = RT.__pyBindSig("int", RT.__PY_SIGS.int, [R.__pyMarkKw({ base: 16 })]);
    assert.equal(0 in b, false);
    const packed = [...b];
    assert.equal(0 in packed, true); // the wrong method K1 would expose
});

// ---- V5 pass 2 (check-once miss arms) --------------------------------------
// The member-first miss (__pyMethMissM*) decides a no-store object without the
// classifier: a branded dict -> the exact twin; else call the member iff it
// is callable. Paired control: dropping the brand test calls a branded
// dict's callable value (`{"sort": f}.sort()` must raise AttributeError).
test("C4 (pass-2 control): a miss that ignores the dict brand is caught by D1", () => {
    const noBrand = (h, a) => (h === "pyListSort" && a === 0
        ? (r) => (r !== null && typeof r === "object" && !Array.isArray(r) && typeof r.sort === "function" ? r.sort() : RT.pyListSort$0(r))
        : undefined);
    assert.ok(compare(noBrand, "ctl").some((m) => /\(dictsort/.test(m)), "D1 failed to detect a brand-blind miss");
});
// Paired control for the per-twin foreign miss: taking the foreign shape for
// a float/complex brand (classifier "fwd": the member is applied, no shape)
// or for a builtin exotic is detected.
test("C5 (pass-2 control): a foreign miss that skips the exotic test is caught by D1", () => {
    const noExotic = (h, a) => (h === "pyDictKeys" && a === 0
        ? (r) => (r !== null && typeof r === "object" && typeof r.keys === "function" && !(r instanceof R.PyObject) ? [...r.keys()] : RT.pyDictKeys$0(r))
        : undefined);
    assert.ok(compare(noExotic, "ctl").some((m) => /\((list|tuple|set|frozenset|jsset)/.test(m)), "D1 failed to detect an exotic-blind foreign miss");
});
test("M2 (pass 2): the member is read ONCE on every arm of the member-first entries", () => {
    let reads = 0;
    class Js { get sort() { reads++; return () => "js-sort"; } get keys() { reads++; return () => ["k"].values(); } get upper() { reads++; return 5; } }
    assert.equal(RT.pyListSort$0(new Js()), "js-sort");
    assert.equal(reads, 1);
    reads = 0;
    assert.deepEqual(RT.pyDictKeys$0(new Js()), ["k"]); // interop shape: materialised
    assert.equal(reads, 1);
    reads = 0;
    assert.throws(() => RT.pyStrUpper$0(new Js()), R.AttributeError); // non-callable -> the twin
    assert.ok(reads <= 2, `non-callable member read ${reads}x (entry + the twin's own lookup at most)`);
    // A plain-dict receiver's member is a data key: read once by the guard
    // (keys() lists the keys and reads no value).
    reads = 0;
    const d = {};
    Object.defineProperty(d, "keys", { get() { reads++; return 1; }, enumerable: true, configurable: true });
    // keys() of a dict is a dict_keys view carrying the own enumerable
    // `pyths.dictview` symbol brand (A.11 batch-2 r1 P1, 0ae2330c; contract:
    // compare a view's ELEMENTS), so the elements are compared and the kind pinned.
    const v = RT.pyDictKeys$0(d);
    assert.deepEqual([...v], ["keys"]);
    assert.equal(v[Symbol.for("pyths.dictview")], "dict_keys");
    assert.equal(reads, 1);
});
test("U1 (pass 2): in-place set updates iterate a builtin Set operand directly, snapshot anything else", () => {
    const s = R.pySetOf([1, 2, 3]);
    assert.equal(RT.pyUpdate$1(s, s), null);
    assert.equal(R.pyRepr(s), "{1, 2, 3}");
    assert.equal(RT.pySetDifferenceUpdate$1(s, s), null);
    assert.equal(R.pyRepr(s), "set()");
    // A Set subclass with its OWN iterator may run user code: it is
    // snapshotted, so the receiver does not mutate while it iterates.
    const recv = R.pySetOf([0]);
    const seen = [];
    class Obs extends R.PySet { *[Symbol.iterator]() { for (const v of super.values()) { seen.push(recv.size); yield v; } } }
    RT.pyUpdate$1(recv, new Obs([7, 8, 9]));
    assert.deepEqual(seen, [1, 1, 1]);
    assert.equal(R.pyRepr(recv), "{0, 7, 8, 9}");
    // Control (the wrong method): iterating the user iterator LIVE lets the
    // receiver grow under it — the observation the snapshot rules out.
    const recv2 = R.pySetOf([0]);
    seen.length = 0;
    const o2 = new (class extends R.PySet { *[Symbol.iterator]() { for (const v of super.values()) { seen.push(recv2.size); yield v; } } })([7, 8, 9]);
    for (const v of o2) recv2.add(v);
    assert.notDeepEqual(seen, [1, 1, 1]);
    // A frozenset / generator / list operand.
    const t = R.pySetOf([1]);
    RT.pyUpdate$2(t, R.pyFrozensetOf([2]), [3]);
    RT.pySetDifferenceUpdate$1(t, (function* () { yield 1; })());
    assert.equal(R.pyRepr(t), "{2, 3}");
});
test("CP1 (pass 2): copy.copy's direct plain arm = the twin's plain arm", async () => {
    const { copy } = await import("./stdlib/copy.js");
    const j = JSON.parse('{"b": 1, "a": 2}');
    const c = copy(j);
    assert.notEqual(c, j);
    assert.equal(R.pyRepr(c), "{'b': 1, 'a': 2}");
    // A JS-interop plain object's own copy() is called (the twin's miss).
    assert.equal(copy({ copy: () => "own", x: 1 }), "own");
    // A branded Python dict holding a callable under "copy" is a dict.
    const f = () => 1;
    const bd = R.__pyDictBrand({ copy: f, k: 2 });
    const bc = copy(bd);
    assert.notEqual(bc, bd);
    assert.equal(bc.copy, f);
    assert.equal(R.__pyIsDict(bc), true);
    for (const x of [j, { copy: () => "own" }, bd]) assert.equal(R.pyRepr(copy(x)), R.pyRepr(RT.pyCopy$0(x)));
});
