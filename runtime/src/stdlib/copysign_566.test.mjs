// #566 -- `math.copysign(x, y)` is |x| carrying the SIGN BIT of y (CPython / IEEE-754 copySign),
// including the sign of -0.0 and of a NaN. The table below is CPython 3.14's answer (generated with
// `py -3.14`: `math.copysign(x, y)` and its sign bit); results are compared as IEEE-754 BITS so a
// signed zero or a signed NaN is never "equal enough".
//
// Paired negative control (validation d'): the pre-#566 algorithm (copied verbatim below,
// `Math.abs(x) * Math.sign(y)`) is run over the SAME table and must DISAGREE with it on the
// signed-zero and NaN-sign rows -- a table the shipped bug passes would be vacuous.
import { test } from "node:test";
import assert from "node:assert/strict";
import { copysign } from "./math.js";
import { __pyF, __reqNum, PyFloat } from "../operators.js";

const dv = new DataView(new ArrayBuffer(8));
const bits = (v) => { dv.setFloat64(0, v); return dv.getBigUint64(0); };
const NEG_NAN = (() => { dv.setBigUint64(0, 0xfff8000000000000n); return dv.getFloat64(0); })();
const POS_NAN = (() => { dv.setBigUint64(0, 0x7ff8000000000000n); return dv.getFloat64(0); })();

// [x, y, CPython result as f64, label]
const TABLE = [
    [1.0, 0.0, 1.0, "copysign(1.0, 0.0)"],
    [1.0, -0.0, -1.0, "copysign(1.0, -0.0)"],
    [3.0, POS_NAN, 3.0, "copysign(3.0, nan)"],
    [3.0, NEG_NAN, -3.0, "copysign(3.0, -nan)"],
    [2, -3, -2.0, "copysign(2, -3)"],
    [5, 0, 5.0, "copysign(5, 0)"],
    [-2.5, Infinity, 2.5, "copysign(-2.5, inf)"],
    [Infinity, -1.0, -Infinity, "copysign(inf, -1.0)"],
    [0.0, -1.0, -0.0, "copysign(0.0, -1.0)"],
    [-0.0, 1.0, 0.0, "copysign(-0.0, 1.0)"],
    [-0.0, 0.0, 0.0, "copysign(-0.0, 0.0)"],
    [0.0, -0.0, -0.0, "copysign(0.0, -0.0)"],
    [7.5, -Infinity, -7.5, "copysign(7.5, -inf)"],
    [-4.0, NEG_NAN, -4.0, "copysign(-4.0, -nan)"],
];

const unbox = (r) => (r instanceof PyFloat ? r.valueOf() : r);

test("#566 copysign matches CPython bit-for-bit (signed zeros, infinities, NaN sign)", () => {
    for (const [x, y, want, label] of TABLE) {
        const got = unbox(copysign(x, y));
        assert.equal(bits(got), bits(want), `${label}: got ${Object.is(got, -0) ? "-0" : got}, CPython ${Object.is(want, -0) ? "-0" : want}`);
    }
});

test("#566 copysign always returns a Python float (an integer-valued result is boxed)", () => {
    for (const [x, y] of [[2, -3], [5, 0], [1.0, -0.0], [0.0, -1.0]]) {
        assert.ok(copysign(x, y) instanceof PyFloat, `copysign(${x}, ${y}) must be a boxed float`);
    }
    assert.ok(Number.isNaN(unbox(copysign(NEG_NAN, 1.0))), "a NaN magnitude stays NaN");
    // the NaN magnitude takes y's sign bit too (copysign(nan, -1.0) has the sign bit set in CPython)
    assert.equal(bits(unbox(copysign(POS_NAN, -1.0))) >> 63n, 1n);
    assert.equal(bits(unbox(copysign(NEG_NAN, 1.0))) >> 63n, 0n);
});

test("#566 negative control: the pre-fix algorithm DISAGREES with the table", () => {
    const old = (x, y) => __pyF(Math.abs(__reqNum(x)) * Math.sign(__reqNum(y)));  // verbatim pre-#566
    const wrong = TABLE.filter(([x, y, want]) => bits(unbox(old(x, y))) !== bits(want)).map((r) => r[3]);
    // every signed-zero-y and NaN-y row is a discriminating witness
    for (const must of ["copysign(1.0, 0.0)", "copysign(1.0, -0.0)", "copysign(3.0, nan)",
        "copysign(3.0, -nan)", "copysign(5, 0)", "copysign(-4.0, -nan)"]) {
        assert.ok(wrong.includes(must), `${must} must catch the pre-fix algorithm (wrong rows: ${wrong})`);
    }
});
