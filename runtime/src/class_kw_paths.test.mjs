// Count controls for the class, instance and keyword-binding paths (deterministic: identities, marks, reads and
// reachability; no wall clock). Each test fails when the mechanism it names is removed.
//   K1  a keyword-only signature without `**kwargs` keeps the call's carrier as its temporary: the carrier comes
//       back as passed (marked, nothing deleted), and a call without keywords allocates nothing;
//   K1b a `**kwargs` signature still receives an unmarked dict of its own, with popped names removed;
//   K2  the class-source test of a callee (`Function.prototype.toString`) and its metadata record are read once per
//       function object, not once per keyword call;
//   C2  a store on a base reaches every subclass that copied the name, whatever the base's representation (an
//       exception class of the program carries no own `__mro__`; the builtin exception classes and `object` accept
//       a store here, so none of them is left out of the subclass registry);
//   I1  an instance of a compiled class the attribute table does not govern (a `@dataclass`) takes the own-attribute
//       read path after its first read (its prototype is stamped), and a data descriptor added to the class later
//       still wins over the own attribute;
//   K3  the binder itself rejects a keyword the signature does not name (before the callee runs), and the cached
//       metadata record is re-read when the function's parameter-name array is replaced;
//   I2  the stamp is placed only on the prototype the class itself owns (an object whose prototype merely carries
//       the class slot does not stamp the class).
import test from "node:test";
import assert from "node:assert/strict";
import v8 from "node:v8";
import vm from "node:vm";
import * as R from "./index.js";

const MARK = Symbol.for("pyths.kwargs");

test("K1: the internal carrier of a keyword-only signature is used as passed", () => {
    const carrier = R.__pyMarkKw({ c: 3 });
    const rest = [carrier];
    const kw = R.__pyTakeKwArity(rest, "f", ["a"], 1, 1, 2, false, true);
    assert.equal(kw, carrier);
    assert.equal(rest.length, 0);
    assert.equal(kw[MARK], true);
    R.__pyNoExtraKw(kw, "f", ["c"]);
    assert.equal(R.__pyKwPop(kw, "c", "f", 2), 3);
    assert.ok(Object.hasOwn(kw, "c"), "a popped name stays on the temporary (no delete)");
    // no keywords: the same shared temporary each time (no allocation per call)
    const e1 = R.__pyTakeKwArity([], "f", ["a"], 1, 1, 1, false, true);
    const e2 = R.__pyTakeKwArity([], "f", ["a"], 1, 1, 1, false, true);
    assert.equal(e1, e2);
    assert.equal(R.__pyKwPop(e1, "c", "f", 2), 2);
    assert.throws(() => R.__pyKwPop(e1, "c", "f"), /missing 1 required keyword-only argument: 'c'/);
});

test("K1b: a **kwargs signature receives its own unmarked dict", () => {
    const carrier = R.__pyMarkKw({ c: 3, z: 4 });
    const kw = R.__pyTakeKwArity([carrier], "g", ["a"], 1, 1, 2, false);
    assert.equal(kw[MARK], undefined);
    assert.equal(R.__pyKwPop(kw, "c", "g", 2), 3);
    assert.deepEqual(Object.keys(kw), ["z"]);
    const fresh1 = R.__pyTakeKwArity([], "g", ["a"], 1, 1, 1, false);
    const fresh2 = R.__pyTakeKwArity([], "g", ["a"], 1, 1, 1, false);
    assert.notEqual(fresh1, fresh2);
});

function kwOnlyFn() {
    // the shape the emitter gives `def f(a, b=1, *, c=2)`
    const f = function f(a, b = 1, ...rest) {
        const kw = R.__pyTakeKwArity(rest, "f", ["a", "b"], 1, 2, arguments.length, false, true);
        R.__pyNoExtraKw(kw, "f", ["c"]);
        const c = R.__pyKwPop(kw, "c", "f", 2);
        return a + b + c;
    };
    R.__pyOwnMade(f).__pyparams__ = ["a", "b"];
    f.__pykw__ = true;
    f.__pyndef__ = 1;
    return f;
}

test("K2: the class-source test and the metadata record are read once per function", () => {
    const f = kwOnlyFn();
    let kwonlyReads = 0;
    Object.defineProperty(f, "__pykwonly__", { get() { kwonlyReads++; return ["c"]; }, configurable: true });
    const toString = Function.prototype.toString;
    let srcReads = 0;
    Function.prototype.toString = function () { if (this === f) srcReads++; return toString.call(this); };
    try {
        let s = 0;
        for (let i = 0; i < 50; i++) s += R.__pyCallKw(f, [i], { c: 3 });
        assert.equal(s, 50 * 49 / 2 + 50 * 4);
        assert.ok(srcReads <= 2, `class-source reads over 50 calls: ${srcReads}`); // (a constant per function; one per call before)
        assert.ok(kwonlyReads <= 2, `metadata reads over 50 calls: ${kwonlyReads}`);
        assert.throws(() => R.__pyCallKw(f, [1], { zz: 3 }), /f\(\) got an unexpected keyword argument 'zz'/);
    } finally {
        Function.prototype.toString = toString;
    }
});

test("C2: a store on a base reaches a subclass that copied the name, whatever the base's kind", () => {
    // C(P, M): the name M defines is copied into C (M is not on C's prototype chain); a store on P must replace it
    const bases = [
        ["exception class of the program", () => { const P = { P: class extends R.Exception { m() { return "old"; } } }.P; R.__pyOwnMade(P).__name__ = "P"; return P; }],
        ["builtin exception class", () => R.ValueError],
        ["plain class", () => { const P = { P: class extends R.PyObject {} }.P; R.__pyClassOpen(P, []); R.__pyOwnMade(P).__name__ = "P"; R.__pyClassClose(P); return P; }],
    ];
    for (const [label, make] of bases) {
        const P = make();
        const M = { M: class extends R.PyObject { m() { return "mix"; } } }.M;
        R.__pyClassOpen(M, []); R.__pyOwnMade(M).__name__ = "M"; R.__pyClassClose(M);
        const C = { C: class extends R.__pyExcBase(P, M) {} }.C;
        R.__pyClassOpen(C, [P, M]); R.__pyOwnMade(C).__name__ = "C"; R.__pyClassClose(C);
        const before = new C().m();
        assert.equal(before, P === R.ValueError || label === "plain class" ? "mix" : "old", `${label}: before`);
        const fresh = function () { return "new"; };
        R.__pyOwnMade(fresh).__pyparams__ = ["self"];
        R.__pyClassAttr(P, "m", fresh);
        assert.equal(new C().m(), "new", `${label}: the subclass reads the stored value`);
        if (P === R.ValueError) R.pyDelattr(P, "m");
    }
});

test("I1: a dataclass-shaped instance takes the own-attribute read path; a later data descriptor wins", () => {
    class Item {
        constructor(price, qty) { R.__pyNewInst(this); this.price = price; this.qty = qty; }
    }
    R.__pyOwnMade(Item).__name__ = "Item";
    R.__pyProtoClass(Item);
    const it = new Item(2, 3);
    assert.equal(R.pyBoundMethod(it, "price"), 2);
    assert.equal(Object.getOwnPropertyDescriptor(Item.prototype, "__pylincuser__")?.value, Item.prototype);
    assert.equal(R.pyBoundMethod(it, "qty"), 3);
    R.__pyClassAttr(Item, "price", R.pyProperty((self) => 99));
    assert.equal(R.pyBoundMethod(it, "price"), 99);
});

test("K3: the binder rejects an unnamed keyword itself; a replaced parameter list is re-read", () => {
    let entered = 0;
    const f = function f(a, ...rest) { entered++; return a; }; // no prologue check: only the binder can refuse
    R.__pyOwnMade(f).__pyparams__ = ["a"];
    f.__pykw__ = true;
    f.__pykwonly__ = ["c"];
    assert.equal(R.__pyCallKw(f, [1], { c: 2 }), 1);
    assert.throws(() => R.__pyCallKw(f, [1], { zz: 3 }), /f\(\) got an unexpected keyword argument 'zz'/);
    assert.equal(entered, 1);
    // the record cached by the first call follows a replaced parameter-name array
    f.__pyparams__ = ["a", "zz"];
    assert.equal(R.__pyCallKw(f, [1], { zz: 3 }), 1);
    assert.equal(entered, 2);
});

test("I2: only the class's own prototype is stamped", () => {
    class Item { constructor(p) { R.__pyNewInst(this); this.p = p; } }
    R.__pyOwnMade(Item).__name__ = "Item";
    R.__pyProtoClass(Item);
    const proto = Object.create(Item.prototype);
    const slot = Object.getOwnPropertySymbols(Item.prototype).find((s) => Item.prototype[s] === Item);
    assert.ok(slot !== undefined);
    Object.defineProperty(proto, slot, { value: Item });
    const odd = Object.create(proto);
    R.__pyNewInst(odd);
    odd.p = 5;
    assert.equal(R.pyBoundMethod(odd, "p"), 5);
    assert.equal(Object.hasOwn(Item.prototype, "__pylincuser__"), false);
});
