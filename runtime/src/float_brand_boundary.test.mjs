// #575 (plan PLAN_wasm_gate_g3.md C3 + build obligations 1/2) — the float-box
// BRAND boundary test. Contract: a value is a Python float box iff
// `x.__pyfloat__ === true`; every float behaviour is a function of the brand
// and `valueOf()` alone. A brand-only box (what the js+wasm glue's `__f64Box`
// builds: `class __PyFloatW extends Number { get __pyfloat__() }`) must
// therefore be indistinguishable from the runtime's own `PyFloat` at EVERY
// runtime export.
//
// The surface is DERIVED, not declared: every function export of the package
// entry (runtime/src/index.js) is called at every arity position with
// `new PyFloat(v)` and with `brandOnly(v)`; value, repr and raised kind (+
// message) must agree. Exclusions live in the pinned DENY list below, each
// with a reason; there is no allow-list, so a NEW export is covered the day it
// lands. Bare-Number equivalence is deliberately NOT asserted (an unboxed
// integer Number is an int; a box is a float).
//
// Paired negative controls (anti-vacuity): (1) the comparator flags a
// dunder-keyed truth helper (the pre-#575 pyBool shape) on a brand-only box;
// (2) the four C3 helpers are in the derived surface and actually probed;
// (3) every DENY entry names a live export; (4) the surface has a floor.

import { test } from "node:test";
import assert from "node:assert/strict";
import * as RT from "./index.js";

const { PyFloat, pyRepr } = RT;

class BrandOnly extends Number { get __pyfloat__() { return true; } }
const brandOnly = (v) => new BrandOnly(v);
const pyFloatBox = (v) => new PyFloat(v);

// Build obligation 1: nan and ±inf are in the value set (a NaN box is truthy).
const VALUES = [0.0, -0.0, 1.0, 2.5, NaN, Infinity, -Infinity];
const FILLER = 1; // the int 1 in every non-probed position

// Pinned DENY list — never an allow-list. Each entry: export name -> reason.
const DENY = new Map([
    ["pyDir", "dir() of a float is unmodelled for BOTH box classes (it lists JS Number statics/"
        + "own dunders, not CPython's float attributes) — a pre-existing dir() fidelity gap, not a "
        + "float behaviour the brand decides; follow-up issue, out of #575 scope"],
]);

function ser(v, seen = new Set(), d = 0) {
    if (d > 5) return "deep";
    if (v === undefined) return "undef";
    if (v === null) return "null";
    const t = typeof v;
    if (t === "number") return "N(" + (Object.is(v, -0) ? "-0" : String(v)) + ")";
    if (t === "bigint") return "I(" + v + ")";
    if (t === "string") return JSON.stringify(v);
    if (t === "boolean") return String(v);
    if (t === "symbol") return "sym";
    if (t === "function") return "[fn " + (v.name || "") + "]";
    // A float box of EITHER class serializes identically (brand + value);
    // a bare Number does not (N(...) above), so bare-Number equivalence is
    // never what this compares.
    if (v.__pyfloat__ === true) {
        const x = v.valueOf();
        return "F(" + (Object.is(x, -0) ? "-0" : String(x)) + ")";
    }
    if (seen.has(v)) return "cycle";
    seen.add(v);
    if (Array.isArray(v)) return (v.__pytuple__ ? "tup[" : "arr[") + v.map((x) => ser(x, seen, d + 1)).join(",") + "]";
    if (v instanceof Map) return "map{" + [...v.entries()].slice(0, 20).map(([k, x]) => ser(k, seen, d + 1) + ":" + ser(x, seen, d + 1)).join(",") + "}";
    if (v instanceof Set) return "set{" + [...v].slice(0, 20).map((x) => ser(x, seen, d + 1)).join(",") + "}";
    if (v instanceof Error) return "err(" + v.name + ":" + v.message + ")";
    if (typeof v.next === "function" && typeof v[Symbol.iterator] === "function") {
        const out = [];
        try {
            for (let i = 0; i < 20; i++) { const r = v.next(); if (r.done) break; out.push(ser(r.value, seen, d + 1)); }
        } catch (e) { out.push("throw(" + (e && e.name) + ":" + (e && e.message) + ")"); }
        return "iter[" + out.join(",") + "]";
    }
    let keys = [];
    try { keys = Object.keys(v); } catch { keys = ["?"]; }
    return "obj{" + keys.slice(0, 30).map((k) => { let x; try { x = v[k]; } catch (e) { x = e; } return k + ":" + ser(x, seen, d + 1); }).join(",") + "}";
}

function reprOf(v) {
    // Object identity (the `at 0x…` address of a default repr) is not a float
    // behaviour: two distinct result objects differ there by construction.
    try { return String(pyRepr(v)).replace(/ at 0x[0-9a-f]+/g, " at 0x?"); } catch (e) { return "throw(" + (e && e.name) + ")"; }
}

const isClass = (f) => /^class[\s{]/.test(Function.prototype.toString.call(f));

// One call -> a comparable outcome string (value, repr, raised kind+message,
// and anything written to stdout).
async function outcome(fn, args) {
    const writes = [];
    const ow = process.stdout.write;
    process.stdout.write = (s) => { writes.push(String(s)); return true; };
    let res;
    try {
        let r = isClass(fn) ? new fn(...args) : fn(...args);
        if (r != null && typeof r.then === "function") {
            r = await Promise.race([r, new Promise((_, rej) => setTimeout(() => rej(Object.assign(new Error("pending"), { name: "Timeout" })), 50))]);
        }
        res = "ok:" + ser(r) + " repr:" + reprOf(r);
    } catch (e) {
        res = "throw:" + ((e && e.name) || "Error") + ":" + (e && e.message);
    } finally {
        process.stdout.write = ow;
    }
    return res + (writes.length ? " out:" + JSON.stringify(writes.join("")) : "");
}

function argsFor(n, pos, x) {
    const a = new Array(n).fill(FILLER);
    a[pos] = x;
    return a;
}

// Compare `fn` under the two box constructors; returns the divergences.
async function divergences(name, fn) {
    const out = [];
    const n = Math.max(fn.length, 1);
    for (let pos = 0; pos < n; pos++) {
        for (const v of VALUES) {
            const a = await outcome(fn, argsFor(n, pos, pyFloatBox(v)));
            const b = await outcome(fn, argsFor(n, pos, brandOnly(v)));
            if (a !== b) out.push(`${name}(arity ${n}, pos ${pos}, v=${Object.is(v, -0) ? "-0" : v}): PyFloat -> ${a} | brandOnly -> ${b}`);
        }
    }
    return out;
}

const SURFACE = Object.entries(RT).filter(([, f]) => typeof f === "function");

test("#575 boundary: every runtime export treats a brand-only float box exactly like PyFloat", async () => {
    const bad = [];
    let probed = 0;
    for (const [name, fn] of SURFACE) {
        if (DENY.has(name)) continue;
        probed++;
        bad.push(...await divergences(name, fn));
    }
    assert.ok(probed >= 400, `derived surface collapsed to ${probed} exports (index.js import broken?)`);
    assert.deepEqual(bad, [], `brand-only box diverges from PyFloat at ${bad.length} call(s):\n` + bad.slice(0, 40).join("\n"));
});

test("#575 control: the comparator goes RED on the pre-#575 dunder-keyed pyBool shape", async () => {
    // The old pyBool's object arm: dunder dispatch, else truthy.
    const dunderBool = (x) => (typeof x.__bool__ === "function" ? x.__bool__() : true);
    const d = await divergences("dunderBool", dunderBool);
    assert.ok(d.some((s) => s.includes("v=0)")) && d.some((s) => s.includes("v=-0)")),
        "the boundary comparator failed to discriminate a dunder-keyed truth helper:\n" + d.join("\n"));
    // Same for a dunder-keyed negation (the pre-#575 pyNeg shape: int -5 for box(5)).
    const dunderNeg = (x) => (typeof x.__neg__ === "function" ? x.__neg__() : -x);
    assert.ok((await divergences("dunderNeg", dunderNeg)).length > 0);
});

test("#575 control: the C3 helpers are in the derived surface, probed, and brand-correct", () => {
    for (const h of ["pyBool", "pyNeg", "pyPos", "pyAbs"]) {
        assert.ok(SURFACE.some(([n]) => n === h), `${h} missing from the derived export surface`);
        assert.ok(!DENY.has(h), `${h} must never be deny-listed`);
    }
    // Absolute (not just parity) pins for the #575 witnesses on a brand-only box.
    assert.equal(RT.pyBool(brandOnly(0)), false);
    assert.equal(RT.pyBool(brandOnly(-0)), false);
    assert.equal(RT.pyBool(brandOnly(NaN)), true);
    assert.equal(RT.pyRepr(RT.pyNeg(brandOnly(5))), "-5.0");
    assert.equal(RT.pyRepr(RT.pyNeg(brandOnly(0))), "-0.0");
    assert.equal(RT.pyRepr(RT.pyPos(brandOnly(5))), "5.0");
    assert.equal(RT.pyRepr(RT.pyAbs(brandOnly(-0))), "0.0");
    assert.equal(RT.pyRepr(RT.pyAbs(brandOnly(-3))), "3.0");
});

test("#575 control: every DENY entry names a live export (no stale exclusions)", () => {
    for (const name of DENY.keys()) {
        assert.equal(typeof RT[name], "function", `DENY entry ${name} is not a function export of index.js`);
    }
});
