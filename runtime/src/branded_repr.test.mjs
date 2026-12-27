// Spec 29-09-26-lib-js-branded-repr — runtime SPOT rows for the contract
// rows the CPython differential cannot express (JS-origin values):
//   B1 / V3  JS interop keeps JS semantics (module namespace, exported object
//            literal with methods, JSON data .get)
//   R6 / V2b metadata is never data (JS-side observations)
//   R7 / V2c a Python dict stays a plain JS object (React style iteration,
//            immer isDraftable, lodash isPlainObject, String(d))
//   R8 / V2c brand identity is realm-wide (two runtime copies)
//   U-1 consequence rows (spread / produce-style copies are unbranded; a
//            frozen branded dict)
// Each block carries its paired NEGATIVE CONTROL (a counterfeit that must be
// rejected), so the assertion cannot be vacuous.
import test from "node:test";
import assert from "node:assert/strict";
import * as R from "./index.js";
import * as NS from "./branded_repr_fixture.mjs";

const B = Symbol.for("pyths.dict");
const lit = (o) => R.__pyDictBrand(o); // what a compiled `{...}` literal is

test("B1/V3: a module namespace's own functions are called, not treated as dict data", () => {
    assert.deepEqual(R.pyDictKeys(NS), ["mod.keys"]);
    assert.deepEqual(R.pyDictKeys$0(NS), ["mod.keys"]);
    assert.equal(R.pyCopy$0(NS), "mod.copy");
    assert.equal(R.pyPop$1(NS, "x"), "mod.pop:x");
    assert.equal(R.pyDictGet$1(NS, "q"), "mod.get:q");
    // Paired control: the SAME shape as a BRANDED Python dict has dict semantics.
    // keys() of a dict is a dict_keys VIEW (A.11 R18), branded since A.11 batch-2
    // r1 P1 (0ae2330c) with an own ENUMERABLE `pyths.dictview` symbol, which a
    // deep-equality assertion sees; its documented contract is "compare a view's
    // ELEMENTS". So the data keys are compared as elements and the view kind is
    // pinned separately. (The interop rows above stay strict whole-value: the
    // foreign arm's materialised list is a plain, unbranded list.)
    const d = lit({ keys: NS.keys, data: 1 });
    const v = R.pyDictKeys$0(d);
    assert.deepEqual([...v], ["keys", "data"]);
    assert.equal(v[Symbol.for("pyths.dictview")], "dict_keys");
    assert.equal(R.pyRepr(v), "dict_keys(['keys', 'data'])");
});

test("V3: an exported object literal with methods is interop; JSON data is a dict", () => {
    const api = { get: (k) => `api:${k}`, items: () => "api.items" };
    assert.equal(R.pyDictGet$1(api, "a"), "api:a");
    assert.equal(R.pyDictItems$0(api), "api.items");
    const json = JSON.parse('{"get": 5, "a": 1}'); // unbranded, no function member
    assert.equal(R.pyDictGet$1(json, "a"), 1);
    assert.equal(R.pyDictGet$2(json, "zz", 7), 7);
    assert.equal(R.pyDictGet$1(json, "get"), 5);
    // Control: a branded dict with a function-valued "get" keeps DICT semantics.
    const f = () => "WRONG";
    assert.equal(R.pyDictGet$1(lit({ get: f }), "get"), f);
    assert.equal(R.pyDictGet(lit({ get: f }), "get"), f);
});

test("R6/V2b: the brand is never data and survives every mutation", () => {
    const d = lit({ a: 1, b: 2 });
    assert.deepEqual(Object.keys(d), ["a", "b"]);
    assert.deepEqual(R.__pyOwnKeys(d), ["a", "b"]);
    assert.equal(JSON.stringify(d), '{"a":1,"b":2}');
    assert.equal(R.pyLen(d), 2);
    assert.equal(R.pyRepr(d), "{'a': 1, 'b': 2}");
    assert.ok(R.pyEq(d, lit({ a: 1, b: 2 })));
    const keysIn = []; for (const k in d) keysIn.push(k);
    assert.deepEqual(keysIn, ["a", "b"]);
    assert.equal(Object.getOwnPropertySymbols({ ...d }).length, 0);
    R.pyPop$1(d, "a"); assert.ok(R.__pyIsDict(d));
    R.pyDictPopitem$0(d); assert.ok(R.__pyIsDict(d));
    R.pyUpdate$1(d, lit({ z: 1 })); assert.ok(R.__pyIsDict(d));
    R.pyClear$0(d); assert.ok(R.__pyIsDict(d));
    assert.deepEqual(Object.keys(d), []);
    // Control: an ENUMERABLE symbol brand would be data — __pyOwnKeys lists it.
    const bad = { a: 1, [B]: true };
    assert.equal(R.__pyOwnKeys(bad).length, 2);
});

test("R6: the brand test is an OWN test — Object.create(d) is not a dict", () => {
    const d = lit({ a: 1 });
    assert.equal(R.__pyIsDict(Object.create(d)), false);
    assert.equal(R.__pyIsDict(d), true);
    // Control: a value of `true` (not self) would make the inherited brand pass.
    const counterfeit = Object.create(Object.defineProperty({}, B, { value: true }));
    assert.equal(R.__pyIsDict(counterfeit), false);
});

test("R7/V2c: a branded dict is a plain JS object to React / immer / lodash", () => {
    const d = lit({ color: "red", fontSize: 3 });
    assert.equal(Object.getPrototypeOf(d), Object.prototype);
    assert.ok(d instanceof Object);
    assert.equal(String(d), "[object Object]");
    // React DOM style iteration (setValueForStyles): for-in + hasOwnProperty METHOD.
    const seen = []; for (const k in d) if (d.hasOwnProperty(k)) seen.push(k);
    assert.deepEqual(seen, ["color", "fontSize"]);
    // immer isPlainObject (isDraftable): proto is null or Object.prototype, or
    // its constructor is Object.
    const immerPlain = (v) => {
        if (!v || typeof v !== "object") return false;
        const p = Object.getPrototypeOf(v);
        if (p === null) return true;
        const C = Object.hasOwnProperty.call(p, "constructor") && p.constructor;
        return C === Object || (typeof C === "function" && Function.toString.call(C) === Function.toString.call(Object));
    };
    // lodash isPlainObject: tag is [object Object] and proto chain ends at Object.prototype.
    const lodashPlain = (v) => {
        if (Object.prototype.toString.call(v) !== "[object Object]") return false;
        const p = Object.getPrototypeOf(v);
        return p === null || Object.getPrototypeOf(p) === null;
    };
    assert.ok(immerPlain(d) && lodashPlain(d));
    // Control: a PROTOTYPE brand (the rejected r1 design) fails both.
    const protoBranded = Object.create({ [B]: true }); protoBranded.color = "red";
    assert.equal(immerPlain(protoBranded) && lodashPlain(protoBranded), false);
});

test("R8/V2c: brands are recognised across runtime copies", async () => {
    const A = await import("./runtime.js?copy=A");
    const C = await import("./runtime.js?copy=C");
    assert.notEqual(A.pyDictGet, C.pyDictGet); // genuinely two module instances
    const f = () => "WRONG";
    const d = A.__pyDictBrand({ get: f });
    assert.ok(C.__pyIsDict(d));
    assert.equal(C.pyDictGet$1(d, "get"), f);
    // namedtuple prototype brand + bytes marker cross-copy (string keys).
    const colA = await import("./stdlib/collections.js?copy=A");
    const P = colA.namedtuple("P", "x y");
    assert.throws(() => C.pyListSort$0(new P(2, 1)), (e) => e.constructor.name === "AttributeError");
    assert.equal(C.pyListReverse$0(R.pyBytearrayOf([1, 2])), null);
    // Control: a per-copy brand identity (Symbol(), not Symbol.for) is NOT recognised.
    const local = Symbol("pyths.dict");
    const fake = Object.defineProperty({ get: f }, local, { value: null });
    assert.equal(C.__pyIsDict(fake), false);
});

test("U-1 consequences: spread/produce copies are unbranded; a frozen branded dict", () => {
    const f = (k) => `called:${k}`;
    const d = lit({ get: f, a: 1 });
    const copy = { ...d }; // immer produce / Zustand set output shape
    assert.equal(R.__pyIsDict(copy), false);
    assert.equal(R.pyDictGet$1(copy, "x"), "called:x"); // documented U-1 consequence
    assert.equal(R.pyDictGet$1(d, "get"), f);
    const fz = Object.freeze(lit({ a: 1 }));
    assert.ok(R.__pyIsDict(fz));
    assert.equal(R.pyDictGet$1(fz, "a"), 1);
});

// ── U-1b (spec R1′): the brand only where it disambiguates ────────────────
// The CPython differential cannot express JS-origin receivers or the
// setattr()/vars() producers; these SPOT rows pin them, each with a paired
// counterfeit / negative arm.
test("U-1b R1′: creation never brands; the ONE write authority brands a callable under a brand key", () => {
    const f = () => "f-called";
    const d = R.__pyNewDict();
    assert.equal(R.__pyIsDict(d), false); // creation alone never brands
    R.pySetItem(d, "get", 1);              // a brand key, not callable
    assert.equal(R.__pyIsDict(d), false);
    // jsc1 R1 (#572): a callable under ANY string key brands (a dict's attribute namespace is its
    // methods: `d['x'] = f; d.x` is AttributeError, `hasattr(d, 'x')` False, as CPython)
    R.pySetItem(d, "x", f);
    assert.equal(R.__pyIsDict(d), true);
    R.pySetItem(d, "get", f);              // callable under a brand key
    assert.ok(R.__pyIsDict(d));
    assert.equal(R.pyDictGet$2(d, "zz", 5), 5); // dict.get, never f
    // Negative arm: the same write on an un-routed path leaves it unbranded,
    // and the classifier then calls the member (what the brand prevents).
    const raw = {};
    raw.get = f;
    assert.equal(R.__pyIsDict(raw), false);
    assert.equal(R.pyDictGet$2(raw, "zz", 5), "f-called");
});

test("U-1b R1′: brand keys are every classifier name — {'append': f}.append(1) stays AttributeError", () => {
    const f = () => "f-called";
    const d = R.__pyNewDict();
    R.pySetItem(d, "append", f);
    assert.ok(R.__pyIsDict(d));
    assert.throws(() => R.pyAppend$1(d, 1), (e) => e.name === "AttributeError");
    // Negative arm: an unbranded JS object with an `append` method is interop.
    assert.equal(R.pyAppend$1({ append: f }, 1), "f-called");
});

test("U-1b R1′: kind is stable across a Python write (JS method reassigned stays interop)", () => {
    const g = () => "g";
    const js = { get() { return "js-get"; } };      // a JS object with a method
    R.pySetItem(js, "get", g);
    assert.equal(R.__pyIsDict(js), false);
    assert.equal(R.pyDictGet$1(js, "x"), "g");      // still interop
    // The flagged consequence: JSON data (dict-classified) given a callable
    // under 'get' by Python becomes a branded dict.
    const j = JSON.parse('{"a": 1}');
    R.pySetItem(j, "get", g);
    assert.ok(R.__pyIsDict(j));
    assert.equal(R.pyDictGet$2(j, "a", 0), 1);
    // A class instance is never branded (not a plain object).
    class C { }
    const c = new C();
    R.pySetItem(c, "get", g);
    assert.equal(R.__pyIsDict(c), false);
});

test("U-1b R1′: setattr(), vars(), the **kwargs carrier, copies, deepcopy", async () => {
    const g = () => "g";
    const d = R.__pyNewDict();
    R.pySetattr(d, "keys", g);
    assert.ok(R.__pyIsDict(d));
    class O { constructor() { this.update = g; this.n = 1; } }
    const v = R.pyVars(new O());
    assert.ok(R.__pyIsDict(v));
    const plainVars = R.pyVars(new (class { constructor() { this.n = 1; } })());
    assert.equal(R.__pyIsDict(plainVars), false);
    const kw = R.__pyTakeKw([R.__pyMarkKw({ get: g })]);
    assert.ok(R.__pyIsDict(kw));
    assert.equal(R.__pyIsDict(R.__pyTakeKw([R.__pyMarkKw({ a: 1 })])), false);
    // A copy keeps its source's kind.
    assert.ok(R.__pyIsDict(R.pyCopy$0(d)));
    assert.equal(R.__pyIsDict(R.pyCopy$0({ a: 1 })), false);
    const C = await import("./stdlib/copy.js");
    assert.ok(R.__pyIsDict(C.deepcopy({ x: d })["x"]));
    assert.ok(R.__pyIsDict(C.deepcopy({ get: g })));       // a callable lands under a brand key
    assert.equal(R.__pyIsDict(C.deepcopy({ a: { b: 1 } })), false);
    // Negative arm: a counterfeit (an inherited brand) is not a dict.
    assert.equal(R.__pyIsDict(Object.create(d)), false);
});

test("U-1b V5: a frozenset carries its brand on the class prototype (no per-instance stamp)", () => {
    const fs = R.pyFrozensetOf([1, 2, 3]);
    assert.equal(fs.__pyfrozen__, true);
    assert.equal(Object.getOwnPropertyNames(fs).includes("__pyfrozen__"), false);
    const u = R.pySetUnion$1(fs, new R.PySet([4]));
    assert.equal(u.__pyfrozen__, true);
    assert.equal(R.pySetIntersection$1(fs, new R.PySet([2])).__pyfrozen__, true);
    assert.equal(R.pySetUnion$1(new R.PySet([1]), fs).__pyfrozen__, undefined); // set | frozenset is a set
});
