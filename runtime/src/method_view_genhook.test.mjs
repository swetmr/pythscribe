// A.11 cheap batch r1 (B1/S1 + B2): runtime-level paired controls for the two
// runtime invariants the round-1 fixes rest on. Both are SHIPPED-path SPOTs
// (the exported runtime functions the compiled code calls), each one RED when
// its guard is removed.
//
//   V1  THE method view (__pyCallMiss's class-through arm): a compiled method
//       reached through its CLASS value carries its keyword metadata with
//       `self` prepended, so __pyKwArgs binds keywords by name.
//   V2  THE loud guard on that view: a marked keyword carrier that reaches it
//       POSITIONALLY while the method has no `**kwargs` is CPython's TypeError,
//       never a silently bound parameter; a `**kwargs` method keeps it.
//   G1  THE `yield from` handoff (__pyYfSusp) is cleared on every __pyGenDef
//       wrapper ENTRY: a generator the hook never saw (an un-hooked frame
//       kind) that suspends inside `yield from` cannot make an UNRELATED
//       hooked generator's throw() take the delegating arm.
import { test } from "node:test";
import assert from "node:assert/strict";
import {
    __pyCallMiss, __pyKwArgs, __pyApply, __pyMarkKw, __pyGenDef, __pyYieldFrom, pyGenThrow, KeyError, TypeError,
} from "./runtime.js";

// A compiled class the way the codegen emits it (prototype method + metadata).
function makeClass() {
    class A {
        m(x, y = 10, k = 0) { return [this.tag, x, y, k]; }
        n(x, kw) { return [this.tag, x, kw]; }
    }
    A.__mro__ = [A];
    A.prototype.m.__pyparams__ = ["x", "y", "k"];
    A.prototype.m.__pyndef__ = 2; // the codegen's default-count stamp (M batch R25: absent = 0 defaults)
    A.prototype.n.__pyparams__ = ["x"];
    A.prototype.n.__pykw__ = true;
    const inst = new A();
    inst.tag = "inst";
    return { A, inst };
}

test("V1: a class-through method binds keywords by name (cls.m(inst, 3, k=4))", () => {
    const { A, inst } = makeClass();
    const f = __pyCallMiss(A, "m", undefined);
    assert.deepEqual(f.__pyparams__, ["self", "x", "y", "k"]);
    assert.equal(f.name, "m");
    assert.deepEqual(__pyApply(f, A, __pyKwArgs(f, [inst, 3], { k: 4 })), ["inst", 3, 10, 4]);
    assert.deepEqual(__pyApply(f, A, __pyKwArgs(f, [inst, 3], { y: 1, k: 4 })), ["inst", 3, 1, 4]);
    assert.throws(() => __pyKwArgs(f, [inst, 3], { q: 1 }), /m\(\) got an unexpected keyword argument 'q'/);
    // one view per method (the miss arm runs per call)
    assert.equal(__pyCallMiss(A, "m", undefined), f);
});

test("V2: a carrier reaching the view positionally is TypeError unless the method has **kwargs", () => {
    const { A, inst } = makeClass();
    const f = __pyCallMiss(A, "m", undefined);
    assert.throws(() => f(inst, 3, __pyMarkKw({ k: 4 })), (e) => e instanceof TypeError
        && /m\(\) got an unexpected keyword argument 'k'/.test(e.message));
    assert.throws(() => f(__pyMarkKw({ k: 4 })), TypeError);
    // an EMPTY carrier binds nothing (dropped, never bound to a parameter)
    assert.deepEqual(f(inst, 3, __pyMarkKw({})), ["inst", 3, 10, 0]);
    // a plain (unmarked) dict is a VALUE, never keywords
    assert.deepEqual(f(inst, { k: 4 }), ["inst", { k: 4 }, 10, 0]);
    // **kwargs: the carrier is the method's own channel (kept)
    const g = __pyCallMiss(A, "n", undefined);
    const bag = __pyMarkKw({ z: 2 });
    assert.deepEqual(g(inst, 1, bag), ["inst", 1, bag]);
});

test("G1: a stale yield-from handoff from an un-hooked generator never reaches another generator", () => {
    // an UN-hooked generator function (no __pyGenDef) delegating with yield from
    const unhooked = function* (it) { return yield* __pyYieldFrom(it); };
    const deleg = __pyGenDef(function* () { yield 10; yield 20; }, "deleg");
    const unrelated = __pyGenDef(function* () {
        try { yield "u1"; } catch (e) { if (e instanceof KeyError) { yield "unrelated caught"; return; } throw e; }
    }, "unrelated");
    const g = unhooked(deleg());
    assert.equal(g.next().value, 10);              // publishes its adapter; nobody consumes it
    const u = unrelated();
    assert.equal(u.next().value, "u1");
    assert.equal(pyGenThrow(u, new KeyError("k")), "unrelated caught");
});

// ── merge of the M batch with the cheap batch (2026-10-17) ─────────────────
// U1/U2  THE method view is ONE authority: the class-object slot `A.m` (M
//        batch classes.js __pyMethodSlot, incl. a class-body alias `g = m`)
//        and the class-through call-miss arm both resolve to __pyUnboundFwd,
//        built through __pyMethodView -- so the slot view carries the loud
//        positional-carrier guard and the kw metadata, with ONE identity.
//        RED if the slot is built by a guard-less copy (U1) or if the two
//        fronts keep separate caches (U2).
// G2     the sys.exc_info-tracking generator wrapper (__pyGenDef tracksExc,
//        M batch) also records the `yield from` handoff (cheap batch #528):
//        an object delegate's own throw() receives the RAW class. RED if the
//        tracksExc resume path drops the handoff (the delegate then gets an
//        instance).
import { __pyClass, __pyClassAttr } from "./classes.js";
import { __pyUnboundFwd } from "./runtime.js";

function makeCompiled() {
    class A {
        m(x, y = 10, k = 0) { return [this.tag, x, y, k]; }
    }
    __pyClass(A, []);
    A.__name__ = "A";
    A.prototype.m.__pyparams__ = ["x", "y", "k"];
    A.prototype.m.__pyndef__ = 2;
    __pyClassAttr(A, "g", A.prototype.m);
    const inst = new A();
    inst.tag = "inst";
    return { A, inst };
}

test("U1: the class-object slot view is THE method view (kw metadata + loud guard)", () => {
    const { A, inst } = makeCompiled();
    const f = A.m;
    assert.deepEqual(f.__pyparams__, ["self", "x", "y", "k"]);
    assert.equal(f.__qualname__, "A.m");
    assert.deepEqual(__pyApply(f, A, __pyKwArgs(f, [inst, 3], { k: 4 })), ["inst", 3, 10, 4]);
    assert.throws(() => f(inst, 3, __pyMarkKw({ k: 4 })), (e) => e instanceof TypeError
        && /m\(\) got an unexpected keyword argument 'k'/.test(e.message));
    assert.throws(() => A.g(inst, __pyMarkKw({ k: 4 })), TypeError);
});

test("U2: one identity across the slot, the alias and the call-miss authority", () => {
    const { A } = makeCompiled();
    assert.equal(A.m, A.m);
    assert.equal(A.g, A.m);
    assert.equal(__pyUnboundFwd(A, "m", A.prototype.m), A.m);
    // a class value whose name has no slot (an un-__pyClass'd class) takes the
    // call-miss arm -- the same cached builder, the same identity per method
    class B { m(x) { return x; } }
    B.__mro__ = [B];
    B.prototype.m.__pyparams__ = ["x"];
    assert.equal(__pyCallMiss(B, "m", undefined), __pyUnboundFwd(B, "m", B.prototype.m));
});

test("G2: the tracksExc generator wrapper records the yield-from handoff (raw throw args)", () => {
    let seen = null;
    const d = {
        __iter__() { return this; },
        __next__() { return 1; },
        throw(...a) { seen = a; return "d-threw"; },
    };
    const outer = __pyGenDef(function* () { return yield* __pyYieldFrom(d); }, "outer", true);
    const o = outer();
    assert.equal(o.next().value, 1);
    assert.equal(pyGenThrow(o, KeyError), "d-threw");
    assert.equal(seen.length, 1);
    assert.equal(seen[0], KeyError);
});
