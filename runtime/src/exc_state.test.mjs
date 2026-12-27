// The handled-exception state at the host stack limit (CPython: POP_EXCEPT is an instruction, so leaving a handler
// cannot fail). The compiled handler bracket is
//     const $c = __pyX.cur, $p = $c.v; $c.v = $exc;
//     try { .. } catch ($cx) { throw __pyExcLeave($cx); } finally { $c.v = $p; }
// and this test drives exactly that text through a recursion that ends in the engine's stack overflow, inside
// handlers, three times. Two properties are checked at every level of the unwind and at its end:
//   * when an inner handler has been left, the handled exception is this level's again;
//   * after the unwind nothing is handled (`sys.exception()` is None, a bare `raise` has nothing to re-raise).
// The paired control runs the same recursion with the restore made by a CALL: where the stack is exhausted the call
// cannot be entered, the inner level's exception stays the handled one, and the level check must report it.
import { test } from "node:test";
import assert from "node:assert/strict";
import { __pyX, __pyExcEnter, __pyExcLeave, __pyRaise, __pyReraise, __pyExcCurrent, __pyExcInfo, KeyError, RuntimeError }
    from "./index.js";

// what a level sees as handled once its inner call has unwound (0 = its own exception, as CPython)
let wrongLevels = 0;

function g(n) {
    try {
        throw __pyRaise(new KeyError(n));
    } catch ($exc) {
        $exc = __pyExcEnter($exc);
        const $c = __pyX.cur, $p = $c.v; $c.v = $exc;
        try {
            try {
                g(n + 1);
            } finally {
                if ($c.v !== $exc) wrongLevels++;
            }
        } catch ($cx) { throw __pyExcLeave($cx); } finally { $c.v = $p; }
    }
}

// the control's restore: a call that needs stack (a few frames), as any restoring function does
function restore(c, p, d) {
    if (d > 0) return restore(c, p, d - 1);
    c.v = p;
}
function gCall(n) {
    try {
        throw __pyRaise(new KeyError(n));
    } catch ($exc) {
        $exc = __pyExcEnter($exc);
        const $c = __pyX.cur, $p = $c.v; $c.v = $exc;
        try {
            try {
                gCall(n + 1);
            } finally {
                if ($c.v !== $exc) wrongLevels++;
            }
        } catch ($cx) { throw __pyExcLeave($cx); } finally { restore($c, $p, 40); }
    }
}

function unwindOnce(f) {
    let overflow = null;
    try { f(0); } catch (e) { overflow = e; }
    assert.ok(overflow instanceof RangeError, "the recursion must end in the engine's stack overflow");
}

test("a deep unwind through handlers at the host stack limit leaves no handled exception", () => {
    assert.equal(__pyX.cur, __pyX.root);
    for (let attempt = 0; attempt < 3; attempt++) {
        wrongLevels = 0;
        unwindOnce(g);
        assert.equal(wrongLevels, 0, `attempt ${attempt}: a level saw another level's exception as handled`);
        assert.equal(__pyX.cur, __pyX.root);
        assert.equal(__pyX.root.v, null);
        assert.equal(__pyExcCurrent(), null);
        assert.equal(__pyExcInfo()[1], null);
        assert.ok(__pyReraise() instanceof RuntimeError);
    }
});

test("an unwind through a handler nested in an outer handler restores the outer exception", () => {
    const outer = new KeyError("outer");
    const $c = __pyX.cur, $p = $c.v; $c.v = outer;
    try {
        wrongLevels = 0;
        unwindOnce(g);
        assert.equal(wrongLevels, 0);
        assert.equal(__pyExcCurrent(), outer);
        assert.equal(__pyReraise(), outer);
    } finally { $c.v = $p; }
    assert.equal(__pyExcCurrent(), null);
});

test("negative control: a restore made by a call leaves inner exceptions handled at the stack limit", () => {
    wrongLevels = 0;
    unwindOnce(gCall);
    assert.ok(wrongLevels > 0, "the restoring call never failed: the control did not exercise the stack limit");
    // (an outer restore writes back the value its own entry saved, so the state is repaired once the unwind is
    // complete; the damage is what each level saw in between)
    __pyX.root.v = null;
});

// A plain function that creates one coroutine and returns another, awaited inside a handler (genobject.c gen_send_ex2:
// a coroutine's frame runs, and links its sender, at its FIRST send; nothing of it runs at its call). The stray
// coroutine runs when it is itself awaited, outside the handler, so it sees nothing handled and its raise chains to
// nothing; the returned one runs at the handler's `await`, on the handler's chain. The program below is the compiled
// shape of
//     async def side():                          async def real():                def make():
//         log.append(("side", sys.exception()))      log.append(("real", ...))        kept.append(side()); return real()
//         try: raise OSError                          return 1
//         except OSError as e: log.append(e.__context__)
//     async def outer():
//         try: raise KeyError("awaiter")
//         except KeyError: await make(); log.append("handler done")
//         await kept[0]
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const STRAY = `
import { __pyX, __pyExcRun, __pyExcDone, __pyExcEnter, __pyExcLeave, __pyExcSuspend, __pyExcResume,
    __pyExcCurrent, __pyRaise, KeyError, OSError } from ${JSON.stringify(new URL("./index.js", import.meta.url).href)};
const CTX = Symbol.for("pyths.exc.context");
const kept = [], log = [];
const name = (e) => (e === null || e === undefined ? "None" : e.constructor.name);
function side() {
    return __pyExcRun(async ($xs) => {
        try {
            log.push("side sees " + name(__pyExcCurrent()));
            try { throw __pyRaise(new OSError("side")); } catch ($exc) {
                $exc = __pyExcEnter($exc, $xs);
                const $p = $xs.v; $xs.v = $exc;
                try { log.push("side context " + name($exc[CTX])); } catch ($cx) { throw __pyExcLeave($cx, $xs); } finally { $xs.v = $p; }
            }
        } finally { __pyExcDone($xs); }
    });
}
function real() {
    return __pyExcRun(async ($xs) => { try { log.push("real sees " + name(__pyExcCurrent())); return 1; } finally { __pyExcDone($xs); } });
}
function make() { kept.push(side()); log.push("make returns"); return real(); }
function outer() {
    return __pyExcRun(async ($xs) => {
        try {
            try { throw __pyRaise(new KeyError("awaiter")); } catch ($exc) {
                $exc = __pyExcEnter($exc, $xs);
                const $p = $xs.v; $xs.v = $exc;
                try {
                    __pyExcResume($xs, await __pyExcSuspend($xs, make()));
                    log.push("handler done");
                } catch ($cx) { throw __pyExcLeave($cx, $xs); } finally { $xs.v = $p; }
            }
            __pyExcResume($xs, await __pyExcSuspend($xs, kept[0]));
        } finally { __pyExcDone($xs); }
    });
}
await outer();
console.log(JSON.stringify(log));
`;
test("a coroutine created inside an awaited call runs at its own first send, on that sender's chain", () => {
    const run = spawnSync(process.execPath, ["--input-type=module", "-e", STRAY], {
        cwd: fileURLToPath(new URL(".", import.meta.url)), encoding: "utf8",
    });
    assert.equal(run.status, 0, `the program must complete:\n${run.stdout}\n${run.stderr}`);
    // (CPython 3.14.7 on the Python program above prints the same sequence)
    assert.deepEqual(JSON.parse(run.stdout), ["make returns", "real sees KeyError", "handler done",
        "side sees None", "side context None"]);
});
// Values no Python program produces reach the state through host code: a primitive thrown by a host library, an
// exception object the host froze, an `__anext__` that returns nothing. They are delivered as they are.
import { __pyGenDef, __pyAsyncIter, OSError, pyGetattr } from "./index.js";

test("host values pass through the chaining authorities unchanged", async () => {
    const $c = __pyX.cur, $p = $c.v; $c.v = new KeyError("handled");
    try {
        // a thrown primitive, and a frozen error: nothing to chain on, no failure
        for (const thrown of ["a string", 7, Object.freeze(new Error("frozen"))]) {
            let caught;
            try { throw thrown; } catch ($exc) { caught = __pyExcEnter($exc); }
            assert.equal(caught, thrown);
        }
        // a primitive thrown into a generator by host code: delivered to the generator's handler as it is
        const gen = __pyGenDef(function* () { try { yield 1; } catch (e) { yield ["caught", e]; } }, "g");
        const it = gen();
        it.next();
        assert.deepEqual(it.throw("host").value, ["caught", "host"]);
        // a raise of a frozen exception object (a host library's): raised as it is, with no context written
        const frozen = Object.freeze(new OSError("frozen"));
        assert.equal(__pyRaise(frozen), frozen);
    } finally { $c.v = $p; }
    // an `__anext__` whose result is not awaitable (CPython: TypeError; here the value is delivered, a known gap)
    let n = 0;
    const it = __pyAsyncIter({ __aiter__() { return this; }, __anext__() { if (n++) throw new (class StopAsyncIteration extends Error { name = "StopAsyncIteration"; })(); return null; } });
    const seen = [];
    for await (const v of it) seen.push(v);
    assert.deepEqual(seen, [null]);
    assert.equal(__pyExcCurrent(), null);
    // a host error with no message: `args` is the empty tuple (BaseException with no arguments)
    assert.equal(pyGetattr(new TypeError(), "args").length, 0);
});

// A coroutine function the host may call directly (an engine `async function`: a server action, a component, an
// event handler) is called by Python code through its deferred twin (`__pyExcHostDef`): the call runs nothing
// (bytecodes.c RETURN_GENERATOR) and the first send runs the engine function on its sender's chain (genobject.c
// gen_send_ex2), whichever call authority made the call (`__pyExcHost` for a routed `Name` callee, `__pyCall` for a
// value, `__pyApply` for an attribute); the host's own call starts it with nothing handled. Paired with mutant
// `m6c_host_twin_runs_at_its_call` (`tests/differential/generators/exc_state.mutants.json`).
import { __pyExcTake, __pyExcHostDef, __pyExcHost, __pyCall, __pyApply, __pyExcRun, __pyExcDone, __pyExcSuspend, __pyExcResume } from "./runtime.js";

test("a host-called coroutine function runs at its first send, on that sender's chain", async () => {
    const log = [];
    async function act(tag) {
        const $xs = __pyExcTake();
        try { log.push([tag, name(__pyExcCurrent())]); return tag; } finally { __pyExcDone($xs); }
    }
    __pyExcHostDef(act);
    const name = (e) => (e === null || e === undefined ? "None" : e.constructor.name);
    // the twin's call runs nothing, through every call authority
    const made = [__pyExcHost(act)("name"), __pyCall(act, ["value"]), __pyApply(act, { act }, ["attribute"])];
    assert.deepEqual(log, []);
    assert.ok(made.every((c) => c instanceof Promise));
    // sent inside a handler: its first segment sees the handler's exception
    const outer = () => __pyExcRun(async ($xs) => {
        try {
            try { throw __pyRaise(new KeyError("awaiter")); } catch ($exc) {
                $exc = __pyExcEnter($exc, $xs);
                const $p = $xs.v; $xs.v = $exc;
                try {
                    for (const c of made) __pyExcResume($xs, await __pyExcSuspend($xs, c));
                    // the host's call (the function itself) runs at its call with nothing handled, even when a
                    // handler is running (a synchronous host callback)
                    host = act("host");
                    __pyExcResume($xs, await __pyExcSuspend($xs, host));
                } catch ($cx) { throw __pyExcLeave($cx, $xs); } finally { $xs.v = $p; }
            }
        } finally { __pyExcDone($xs); }
    });
    let host;
    await outer();
    assert.deepEqual(log, [["name", "KeyError"], ["value", "KeyError"], ["attribute", "KeyError"], ["host", "None"]]);
    assert.equal(await host, "host");
    // a first send whose engine function fails before it takes its pending activation (a binding error in its
    // prologue) leaves no pending activation behind for the next host-called entry to take (paired with mutant
    // `m6c_host_pending_slot_not_cleared`)
    async function bound(x) {
        if (arguments.length !== 1) throw new TypeError("bound() takes 1 positional argument");
        const $xs = __pyExcTake();
        try { return x; } finally { __pyExcDone($xs); }
    }
    __pyExcHostDef(bound);
    await assert.rejects(__pyExcHost(bound)(), TypeError);
    assert.equal(__pyX.hw, null, "the failed first send left its pending activation for the next entry");
    // a function that is not host-called is returned as it is
    const plain = () => 1;
    assert.equal(__pyExcHost(plain), plain);
    assert.equal(__pyX.hw, null);
});

// every runtime call authority that calls a Python value and hands the result back to Python code makes a
// host-called coroutine function's coroutine (its deferred twin), never starting the engine function at the call:
// a class attribute (`__pyClassCall` / `__pyClassCallKw`), a keyword call (`__pyCallKw`), `map` / `filter` /
// `iter(f, sentinel)` (`__pyIterFn`), `functools.partial`, `itertools.starmap`, a `defaultdict` factory. Sent inside a
// handler, each first segment sees the handler's exception (CPython: the call makes the coroutine,
// `RETURN_GENERATOR`; its first send links it to the sender, `gen_send_ex2`). Paired with mutant
// `r_class_call_raw` (a compiler mutant).
import { __pyClassCall, __pyClassCallKw } from "./classes.js";
import { partial } from "./stdlib/functools.js";
import { starmap } from "./stdlib/itertools.js";
import { defaultdict } from "./stdlib/collections.js";
import { pyMap, __pyCallKw } from "./runtime.js";

test("every runtime call authority makes a host-called function's coroutine, run at its first send", async () => {
    const log = [];
    const name = (e) => (e === null || e === undefined ? "None" : e.constructor.name);
    async function act(tag) {
        const $xs = __pyExcTake();
        try { log.push([tag, name(__pyExcCurrent())]); return tag; } finally { __pyExcDone($xs); }
    }
    act.__pyparams__ = ["tag"];
    __pyExcHostDef(act);
    async function mk() {
        const $xs = __pyExcTake();
        try { log.push(["default", name(__pyExcCurrent())]); return "default"; } finally { __pyExcDone($xs); }
    }
    __pyExcHostDef(mk);
    class Box { }
    Box.act = act;
    const made = [
        __pyClassCall(Box, "act", ["class_attribute"]),
        __pyClassCallKw(Box, "act", ["class_attribute_kw"], {}),
        __pyCallKw(act, ["keyword_call"], {}),
        [...pyMap(act, ["map"])][0],
        partial(act, "partial")(),
        [...starmap(act, [["starmap"]])][0],
        defaultdict(mk).__missing__("k"),
    ];
    assert.deepEqual(log, [], "an authority started the engine function at the call");
    const outer = () => __pyExcRun(async ($xs) => {
        try {
            try { throw __pyRaise(new KeyError("awaiter")); } catch ($exc) {
                $exc = __pyExcEnter($exc, $xs);
                const $p = $xs.v; $xs.v = $exc;
                try {
                    for (const c of made) __pyExcResume($xs, await __pyExcSuspend($xs, c));
                } catch ($cx) { throw __pyExcLeave($cx, $xs); } finally { $xs.v = $p; }
            }
        } finally { __pyExcDone($xs); }
    });
    await outer();
    assert.deepEqual(log, [["class_attribute", "KeyError"], ["class_attribute_kw", "KeyError"],
        ["keyword_call", "KeyError"], ["map", "KeyError"], ["partial", "KeyError"], ["starmap", "KeyError"],
        ["default", "KeyError"]]);
});

test("asyncio.run of a coroutine function reaches the call authority once (no self-call of the realm wrapper)", async () => {
    const aio = await import("../asyncio.js");
    // (the wrapper in asyncio.js forwards to runtime.js's authority through the realm state; a wrapper that routes
    // its own forwarding call through itself recurses without end: RangeError)
    assert.equal(await aio.run(async () => 41 + 1), 42);
});

test("the call authority keeps a raw call's failure for a value that is not a function", async () => {
    const { __pyExcHost, __pyExcNorm, AttributeError } = await import("./index.js");
    // (a routed `o.m(...)` with `m` missing, `None`, a number or a plain object: CPython raises TypeError, and so did
    // the raw call; reading `.call` off the missing value instead would be normalised to AttributeError)
    for (const v of [undefined, null, 5, {}, { call() { return "not a call" } }]) {
        let err = null;
        try { __pyExcHost(v).call({}, 1); } catch (e) { err = __pyExcNorm(e); }
        assert.ok(err instanceof TypeError && !(err instanceof AttributeError), `value ${String(v)}: ${err}`);
        err = null;
        try { __pyExcHost(v)(1); } catch (e) { err = __pyExcNorm(e); }
        assert.ok(err instanceof TypeError && !(err instanceof AttributeError), `value ${String(v)} (direct): ${err}`);
    }
});
