// #490/#513 R1.8 + BG-2 (codex r5 closing review): structural guard for the
// stdlib binding gate. Every stdlib export (and exported class method) is
// stamped by __pyStdlibStamp, and every callable a stdlib FACTORY returns is
// stamped at creation (or carries the wrapped callable's gate when it
// forwards). Negative controls: dropping a module's __pyStdlibStamp call, or
// returning a bare closure from itemgetter/attrgetter/cmp_to_key/lru_cache/
// wraps, turns the matching assertion RED.
import { test } from "node:test";
import assert from "node:assert/strict";
import { __pyMarkKw, __pyCallKw, __pyKwArgs, __pyIsKw, __pyTakeKw, __pyBindSig } from "../runtime.js";

const MODS = ["bisect", "cmath", "collections", "copy", "datetime", "decimal", "fractions",
    "functools", "heapq", "itertools", "json", "math", "operator", "random", "re", "string",
    "sys", "types", "unicodedata"];

test("every stdlib export carries its binding gate (__pystdlib__)", async () => {
    for (const m of MODS) {
        const ns = await import(`./${m}.js`);
        for (const [k, v] of Object.entries(ns)) {
            if (typeof v !== "function") continue;
            assert.ok(v.__pystdlib__, `${m}.${k} is not stamped`);
        }
    }
});

test("BG-2: callables RETURNED by stdlib factories are stamped at creation", async () => {
    const op = await import("./operator.js");
    const ft = await import("./functools.js");
    const returned = {
        "itemgetter(k)": op.itemgetter("x"),
        "itemgetter(k1,k2)": op.itemgetter(0, 1),
        "attrgetter(n)": op.attrgetter("a"),
        "attrgetter(n1,n2)": op.attrgetter("a", "b"),
        "cmp_to_key(f)": ft.cmp_to_key((a, b) => a - b),
        "lru_cache()": ft.lru_cache(),
        "wraps(f)": ft.wraps(() => 1),
    };
    for (const [k, f] of Object.entries(returned)) {
        assert.ok(f.__pystdlib__ && f.__pysig__, `${k} returned an unstamped callable`);
    }
    // forwarding boundary (#490s R-C): the cache wrapper CONSUMES the marked
    // keyword carrier (so the cache key carries CPython's keyword mark) and
    // re-binds it against the wrapped callable on a miss — it binds (and
    // raises) exactly as the wrapped callable does, below.
    assert.equal(ft.lru_cache()(op.truth).__pykwbind__, true);
    assert.equal(ft.lru_cache()(op.truth).__wrapped__, op.truth);
    assert.throws(() => __pyCallKw(op.itemgetter("x"), [], { x: 2 }),
        /itemgetter\(\) takes no keyword arguments/);
    assert.throws(() => __pyCallKw(ft.lru_cache()(op.truth), [], { a: false }),
        /truth\(\) takes no keyword arguments/);
});

test("R1: a keyword carrier is recognized by its mark only; **kwargs dicts are unmarked", () => {
    assert.equal(__pyIsKw({ sep: "," }), false);
    const bag = __pyMarkKw({ sep: "," });
    assert.equal(__pyIsKw(bag), true);
    const args = [1, bag];
    const kw = __pyTakeKw(args);
    assert.equal(__pyIsKw(kw), false, "TO2: the user-visible **kwargs dict must not keep the mark");
});

test("binder: CPython arity/keyword rules", () => {
    assert.throws(() => __pyBindSig("f", "(a, /)", [1, __pyMarkKw({ a: 1 })]), /takes no keyword arguments/);
    assert.throws(() => __pyBindSig("f", "(a, b=0)", [1, 2, 3]), /at most 2 arguments/);
    assert.throws(() => __pyBindSig("f", "(a, b=0)", [1, __pyMarkKw({ a: 2 })]), /given by name/);
    assert.deepEqual([...__pyBindSig("f", "(a, b=0, c=0)", [1, __pyMarkKw({ c: 3 })])], [1, undefined, 3]);
    assert.deepEqual(__pyKwArgs(Object.assign(() => 0, { __pysig__: "(a, b=0)" }), [1], { b: 2 }), [1, 2]);
});
