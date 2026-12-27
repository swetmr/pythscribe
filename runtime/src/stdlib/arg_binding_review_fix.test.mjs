// #490/#483 independent-review fixes (traces argbind_opus_review.md): paired
// controls. Each test drives the SHIPPED runtime functions (the same calls the
// codegen emits) and goes RED on the pre-fix branch HEAD:
//   B1  `f(**OrderedDict/defaultdict/Counter/PyDict)` destructured KEYS as pairs
//   B2  a decorated `__init__`/method forwarder carried no signature metadata
//   S2  namedtuple(defaults=, rename=) and unimplemented consumer keywords were
//       silently dropped
//   S4  the `**` duplicate-keyword TypeError omitted the callee name
//   #483 zip/sum/min read the keyword channel by SHAPE (a positional dict with a
//       `strict`/`start`/`key` key was taken as keywords)
import { test } from "node:test";
import assert from "node:assert/strict";
import * as R from "../index.js";
import { OrderedDict, defaultdict, Counter, namedtuple } from "./collections.js";
import { choices } from "./random.js";

const g = function (a = 0) { return a; };
g.__pyparams__ = ["a"];
const f2 = function (a, bc) { return [a, bc]; };
f2.__pyparams__ = ["a", "bc"];
// codegen: `g(**d)` -> __pyCallKw(g, [], __pyKwFor("g", d))
const kwFor = (name, ...parts) => (R.__pyKwFor ? R.__pyKwFor(name, ...parts) : R.__pyKw(...parts));

test("B1: ** over Map-backed dicts binds by entries", () => {
    const od = new OrderedDict(); od.set("a", 1);
    assert.equal(R.__pyCallKw(g, [], kwFor("g", od)), 1);
    const od2 = new OrderedDict(); od2.set("a", 1); od2.set("bc", 2);
    assert.deepEqual(R.__pyCallKw(f2, [], kwFor("f2", od2)), [1, 2]); // multi-char key
    const dd = defaultdict(() => 0); dd.set("a", 7);
    assert.equal(R.__pyCallKw(g, [], kwFor("g", dd)), 7);
    const c = new Counter(); c.set("a", 3);
    assert.equal(R.__pyCallKw(g, [], kwFor("g", c)), 3);
    const pd = new R.PyDict(); pd.set("a", 1); pd.set("bc", 2);
    assert.deepEqual(R.__pyCallKw(f2, [], kwFor("f2", pd)), [1, 2]);
    // dict-literal `{**od}` shares the authority
    assert.deepEqual([...R.pyDictMerge(od2).entries()], [["a", 1], ["bc", 2]]);
});

test("B2: decorated __init__ / method / classmethod bind keywords by the wrapper", () => {
    // def check(fn): def wrapper(self, x, y=0): return fn(self, x, y)
    const check = (fn) => { const w = function (self, x, y = 0) { return fn(self, x, y); }; w.__pyparams__ = ["self", "x", "y"]; return w; };
    class P extends R.PyObject {
        __init__(x, y = 0) { this.v = [x, y]; }
        m(x, y = 0) { return [x, y]; }
        static cm(x, y = 0) { return [this.name, x, y]; }
    }
    P.__pyparams__ = ["x", "y"];
    P.prototype.__init__.__pyparams__ = ["x", "y"];
    P.prototype.m.__pyparams__ = ["x", "y"];
    P.cm.__pyparams__ = ["x", "y"];
    P.prototype.__init__ = R.__pyDecorateMethod(check, P.prototype.__init__);
    P.prototype.m = R.__pyDecorateMethod(check, P.prototype.m);
    const ccheck = (fn) => { const w = function (cls, x, y = 0) { return fn(cls, x, y); }; w.__pyparams__ = ["cls", "x", "y"]; return w; };
    P.cm = R.__pyDecorateClassMethod(ccheck, P.cm, P);
    const Pc = R.__pyClass ? R.__pyClass(P, []) : P;
    const o = new Pc(...R.__pyKwArgs(Pc, [1], R.__pyMarkKw({ y: 3 })));
    assert.deepEqual(o.v, [1, 3]);
    assert.deepEqual(o.m(...R.__pyKwArgs(o.m, [1], R.__pyMarkKw({ y: 4 }))), [1, 4]);
    assert.deepEqual(P.cm(...R.__pyKwArgs(P.cm, [1], R.__pyMarkKw({ y: 5 }))), ["P", 1, 5]);
    // *args/**kwargs wrapper still pops the marked carrier
    const loose = (fn) => { const w = function (...a) { const k = R.__pyTakeKw(a); return fn(a[0], a[1], k.y ?? 0); }; w.__pyparams__ = []; w.__pyva__ = true; w.__pykw__ = true; return w; };
    class Q { m(x, y = 0) { return [x, y]; } }
    Q.prototype.m.__pyparams__ = ["x", "y"];
    Q.prototype.m = R.__pyDecorateMethod(loose, Q.prototype.m);
    const q = new Q();
    assert.deepEqual(q.m(...R.__pyKwArgs(q.m, [1], R.__pyMarkKw({ y: 6 }))), [1, 6]);
});

test("S2: namedtuple binds defaults/rename; unimplemented consumer keywords are LOUD", () => {
    const P = R.__pyCallKw(namedtuple, ["P", "x y"], R.__pyMarkKw({ defaults: [0] }));
    assert.deepEqual([...new P(1)], [1, 0]);
    const Q = R.__pyCallKw(namedtuple, ["Q", ["a", "def", "a"]], R.__pyMarkKw({ rename: true }));
    assert.deepEqual([...Q._fields], ["a", "_1", "_2"]);
    const K = namedtuple("K", "x y");
    assert.deepEqual([...new K(...R.__pyKwArgs(K, [], R.__pyMarkKw({ y: 2, x: 1 })))], [1, 2]);
    // 609a: `cum_weights=` is implemented (CPython's bisect over the stream); a keyword the
    // signature does not name stays LOUD.
    assert.equal(R.__pyCallKw(choices, [[1, 2]], R.__pyMarkKw({ cum_weights: [0, 2] })).length, 1);
    assert.throws(() => R.__pyCallKw(choices, [[1, 2]], R.__pyMarkKw({ nope: 1 })), (e) => e.name === "TypeError");
});

test("S4: duplicate ** keyword names the callee", () => {
    assert.throws(() => kwFor("f", { a: 1 }, { a: 2 }),
        (e) => e.name === "TypeError" && /^f\(\) got multiple values for keyword argument 'a'$/.test(e.message));
});

test("#483: zip/sum/min read keywords by MARK, not by shape", () => {
    assert.deepEqual([...R.pyZip([1], { strict: 1 })].map((r) => [...r]), [[1, "strict"]]);
    assert.throws(() => R.pySum([1], { start: 5 }), (e) => e.name === "TypeError");
    assert.equal(R.pySum([1], R.__pyMarkKw({ start: 5 })), 6);
    assert.throws(() => R.pySum([1], R.__pyMarkKw({ x: 1 })), (e) => e.name === "TypeError");
    assert.throws(() => R.pyMin({ key: 1 }, { key: 2 }), (e) => e.name === "TypeError");
    assert.throws(() => [...R.pyZip([1], R.__pyMarkKw({ foo: 1 }))], (e) => e.name === "TypeError");
});
