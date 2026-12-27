// #619: THE str slot of the runtime's exception classes, generated over the exported tree. CPython keeps the
// arguments at construction (Objects/exceptions.c BaseException_new / BaseException_init) and computes str(e) in the
// class's tp_str slot (BaseException_str, KeyError_str, OSError_str, SyntaxError_str) every time it is asked, from the
// current state. The runtime's host-visible `message` (what the engine's stack header and every runtime reader see)
// must be that slot too, and str() of an exception of ANOTHER runtime copy must read it exactly once.
import { test } from "node:test";
import assert from "node:assert/strict";
import * as A from "./index.js";

const B = await import(new URL("./runtime.js?copy=str-slot", import.meta.url).href);

const tree = (M) => Object.values(M).filter((c, i, all) => typeof c === "function"
    && (c === M.BaseException || c.prototype instanceof M.BaseException)
    && Object.prototype.hasOwnProperty.call(c, "__name__") && M.__pyExcByName(c.__name__) === c
    && all.indexOf(c) === i);
// argument shapes (the OSError family parses 2..5 of them; SyntaxError's 2-argument form takes a details tuple)
const SHAPES = [[], ["m"], ["m", 2], [1, "s", "f"], [2, "s", "f", null, "g"], ["m", A.pyTuple("f", 3, 1, "t")],
    // the Unicode errors' own (encoding, object, start, end, reason) / (object, start, end, reason)
    ["utf-8", "a\xe9", 1, 2, "r"], ["utf-8", new A.PyBytes([97, 255]), 1, 2, "r"], ["a\xe9", 0, 2, "r"]];
let n = 0;
const hook = () => ({ __repr__() { n++; return "P"; }, __str__() { n++; return "S"; } });

test("the host-visible message IS the str slot, from the current state, for every class and shape", () => {
    const classes = tree(A);
    assert.ok(classes.length >= 60, `the tree is enumerated (${classes.length})`);
    let rows = 0;
    for (const C of classes) {
        for (const args of SHAPES) {
            let e;
            try { e = new C(...args); } catch (_) { continue; } // a shape the class's own init rejects
            const id = `${C.__name__}(${args.length} args)`;
            assert.equal(e.message, A.pyStr(e), `${id}: message == str(e)`);
            e.args = A.pyTuple("x", "y");
            assert.equal(e.message, A.pyStr(e), `${id}: after e.args = ('x', 'y')`);
            e.args = A.pyTuple("z");
            assert.equal(e.message, A.pyStr(e), `${id}: after e.args = ('z',)`);
            rows += 3;
        }
    }
    assert.ok(rows > 900, `rows ${rows}`);
});

test("construction runs no hook; str() runs the slot's hook once (this copy and another copy's classes)", () => {
    let rows = 0;
    for (const M of [A, B]) {
        for (const C of tree(M)) {
            for (const shape of [(p) => [p], (p) => ["m", p]]) {
                const p = hook();
                n = 0;
                let e;
                try { e = new C(...shape(p)); } catch (_) { continue; }
                const id = `${M === A ? "A" : "B"}.${C.__name__}(${shape(0).length} args)`;
                assert.equal(n, 0, `${id}: construction runs no hook`);
                A.pyStr(e);
                const once = n;
                assert.ok(once <= 1, `${id}: str() runs the hook at most once (ran ${once})`);
                n = 0;
                A.pyStr(e);
                assert.equal(n, once, `${id}: every str() recomputes (CPython does)`);
                rows += 3;
            }
        }
    }
    assert.ok(rows > 300, `rows ${rows}`);
});

test("construction through Reflect.construct with a new.target that carries no __name__ keeps the JS name", () => {
    function F() {}
    const e = Reflect.construct(A.ValueError, ["m"], F);
    assert.equal(e.name, "F");
    assert.deepEqual([...e.args], ["m"]);
});

test("the key-hash wrap (dict_unhashable_type): only an exact TypeError, its str formatted once", () => {
    let calls = 0;
    class U { __str__() { calls++; return "unhashable type: 'U'"; } }
    U.__name__ = "U"; U.__qualname__ = "U";
    class Sub extends A.TypeError {}
    const key = (err) => { class K { __hash__() { throw err(); } } K.__name__ = "K"; K.__qualname__ = "K"; return new K(); };
    for (const [what, f] of [["dict key", (k) => new A.PyDict().set(k, 1)], ["set element", (k) => new A.PySet().add(k)]]) {
        // the runtime's own unhashable error, raised while computing the key: wrapped
        let got;
        try { f([1]); } catch (e) { got = e; }
        assert.ok(got instanceof A.TypeError && got.message === `cannot use 'list' as a ${what} (unhashable type: 'list')`, what);
        // any other error raised while computing the key propagates as it is (raised by the hash; raised while the
        // key's representation is probed)
        try { f(A.pyTuple(key(() => new A.ValueError("v")))); got = undefined; } catch (e) { got = e; }
        assert.ok(got instanceof A.ValueError, `${what}: a ValueError propagates`);
        const probe = (err) => Object.defineProperty({}, "__pysub__", { get() { throw err(); } });
        try { f(probe(() => new A.ValueError("probe"))); got = undefined; } catch (e) { got = e; }
        assert.ok(got instanceof A.ValueError && got.message === "probe", `${what}: a probe's ValueError propagates`);
        // an exact TypeError raised while the key is computed: wrapped, its str formatted ONCE
        calls = 0;
        try { f(probe(() => new A.TypeError(new U()))); got = undefined; } catch (e) { got = e; }
        const n1 = calls;
        assert.equal(n1, 1, `${what}: the exact TypeError's str runs once`);
        assert.ok(got instanceof A.TypeError && got.message === `cannot use 'dict' as a ${what} (unhashable type: 'U')`,
            `${what}: wrapped`);
        // a TypeError subclass: propagates unread
        calls = 0;
        try { f(probe(() => new Sub(new U()))); got = undefined; } catch (e) { got = e; }
        const n2 = calls;
        assert.equal(n2, 0, `${what}: a TypeError subclass is not read`);
        assert.ok(got instanceof Sub, `${what}: the subclass propagates`);
    }
    // re's pattern-cache key (the hashing site): an exact TypeError is wrapped, its str formatted ONCE; a subclass
    // propagates unread
    let got;
    calls = 0;
    try { A.__pyKeyHashAt(key(() => new A.TypeError(new U())), "a dict key"); } catch (e) { got = e; }
    const n1 = calls;
    assert.equal(n1, 1, "the exact TypeError's str runs once");
    assert.ok(got instanceof A.TypeError && got.message === "cannot use 'K' as a dict key (unhashable type: 'U')");
    calls = 0;
    try { A.__pyKeyHashAt(key(() => new Sub(new U())), "a dict key"); } catch (e) { got = e; }
    const n2 = calls;
    assert.equal(n2, 0, "a TypeError subclass is not read");
    assert.ok(got instanceof Sub);
});

test("str() of a host error whose message is null is the empty string", () => {
    const e = new Error("x");
    e.message = null;
    assert.equal(A.pyStr(e), "");
    assert.equal(A.pyStr(new Error("y")), "y");
});

test("str() of an object whose own toString overrides Object's (the codegen's renamed __str__) calls it", () => {
    class T { toString() { return "t!"; } }
    assert.equal(A.pyStr(new T()), "t!");
});

test("guards of the str slot path: a non-runtime receiver, an absent __str__ lookup, a foreign non-error", () => {
    assert.equal(A.__pyExcStr(new A.ValueError("x")), "x");
    assert.equal(A.__pyExcStr(new Error("x")), undefined);
    // jsc1's `__str__` slot method applied to a host error (a flattened copy on a non-exception class)
    assert.equal(A.BaseException.prototype.__str__.call(new Error("h")), "h");
    // a subclass that hides the type's `__str__`: str() still reads the class's tp_str slot
    class NoStr extends A.ValueError {}
    NoStr.prototype.__str__ = undefined;
    assert.equal(A.pyStr(new NoStr("q")), "q");
    assert.equal(A.__pyExcForeignIs(5, A.ValueError), false);
    const odd = new Error("z");
    odd.name = "NoSuchError";
    assert.equal(A.__pyExcForeignIs(odd, A.ValueError), false);
    // "n" of an index within the safe range carried as a BigInt
    const u = new A.UnicodeEncodeError("u", "ab", 1n, 2n, "r");
    assert.equal(u.start, 1);
    assert.equal(A.pyStr(u), "'u' codec can't encode character '\\x62' in position 1: r");
});

test("str()'s decode form through a binder hole: `errors` alone defaults the encoding; a 3-argument Python call", () => {
    assert.equal(A.pyStr(new A.PyBytes([97, 98]), undefined, "strict"), "ab");
    assert.throws(() => A.pyStr(1, 2, 3), (e) => e instanceof A.TypeError);
});
