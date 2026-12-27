// Spec 15-10-26-lib-bigint-completion: the runtime-level controls of the bigint authorities.
// The behavioural contract is pinned through the shipped path (tests/differential/corpus.d/
// bigint_completion.json, tests/differential/bigint/*); this file pins the V-B10 deterministic
// perf controls (T8 counts) and the I2 representation marker (V-B7).
import { test } from "node:test";
import assert from "node:assert/strict";
import { pyDiv, pyAdd, pySub, pyRepr, __pyF, __intTrueDiv, __INT_TRUEDIV_COUNT } from "./operators.js";

test("V-B10 (ii): a safe-int `/` run makes ZERO exact-division evaluations", () => {
    const before = __INT_TRUEDIV_COUNT.n;
    let f = 0;
    for (let i = 1; i < 20000; i++) f += pyDiv(i * 7919, (i % 97) + 1);
    for (let i = 1; i < 2000; i++) f += pyDiv(__pyF(i), 3) + pyDiv(i, __pyF(3)) + pyDiv(true, i);
    assert.ok(f > 0);
    assert.equal(__INT_TRUEDIV_COUNT.n - before, 0, "safe-int / took the exact authority");
    // and a BigInt operand does reach it (the counter is live, not vacuous)
    pyDiv(9007199254740993n, 3);
    pyDiv(1, 9007199254740993n);
    assert.equal(__INT_TRUEDIV_COUNT.n - before, 2);
});

test("V-B10 (ii) paired control: routing safe-int `/` through the authority makes the count non-zero", () => {
    // the mutant world: a pyDiv that sends every int pair to the authority (control (a) of V-B10)
    const mutantDiv = (a, b) => __pyF(__intTrueDiv(a, b));
    const before = __INT_TRUEDIV_COUNT.n;
    for (let i = 1; i < 100; i++) mutantDiv(i, 7);
    assert.notEqual(__INT_TRUEDIV_COUNT.n - before, 0, "the counter must see the mutant's evaluations (RED)");
});

test("I4 authority: CPython's long_true_divide on the pinned witnesses", () => {
    const r = (a, b) => { try { return pyRepr(pyDiv(a, b)); } catch (e) { return e.constructor.name + ": " + e.message; } };
    assert.equal(r(1897200288808408930378n, 261), "7.268966623787007e+18");
    assert.equal(r(60353852893480122n, 3045), "19820641344328.45");
    assert.equal(r(1, 9007199254740993n), "1.1102230246251564e-16");
    assert.equal(r(true, 9007199254740993n), "1.1102230246251564e-16");
    assert.equal(r(10n ** 400n, 10n ** 399n), "10.0");
    assert.equal(r(1, 10n ** 400n), "0.0");
    assert.equal(r(-1, 10n ** 400n), "-0.0");
    assert.equal(r(0, -(2n ** 60n)), "-0.0");
    assert.equal(r(10n ** 400n, 3), "OverflowError: integer division result too large for a float");
    assert.equal(r(10n ** 400n, 0), "ZeroDivisionError: division by zero");
    // subnormal edge: 1 / 2**1074 is the smallest subnormal; 1 / 2**1075 is a tie -> 0.0 (even)
    assert.equal(r(1, 2n ** 1074n), "5e-324");
    assert.equal(r(1, 2n ** 1075n), "0.0");
    assert.equal(r(1, 2n ** 1075n - 1n), "5e-324");
    // overflow edge: 2**1024 - 2**971 is the largest double; 2**1024 - 2**970 rounds (tie, even) to 2**1024
    assert.equal(r(2n ** 1024n - 2n ** 971n, 1), "1.7976931348623157e+308");
    assert.equal(r(2n ** 1024n - 2n ** 970n, 1), "OverflowError: integer division result too large for a float");
    // a float operand converts the int FIRST (not an I4 sink)
    assert.equal(r(9007199254740993n, __pyF(2)), "4503599627370496.0");
    assert.equal(r(10n ** 400n, 2.5), "OverflowError: int too large to convert to float");
});

test("V-B7 (I2): the representation is unchanged -- a safe result is a Number, past 2**53 a BigInt", () => {
    assert.equal(typeof pySub(pyAdd(2n ** 60n, 5), 2n ** 60n), "number");
    assert.equal(typeof pyAdd(9007199254740991, 2), "bigint");
});

test("I5 json.loads stays linear on a long digit run (no quadratic text scan; paired control: json_linear_control.py)", async () => {
    const json = await import("./stdlib/json.js");
    const run = "1".repeat(1 << 20); // ~1 MB of digits inside a string literal
    const ints = Array.from({ length: 10000 }, (_, i) => String(i)).join(", "); // makes a text token-dense
    const zeros = "0".repeat(1 << 20);
    const bs = ("\\\\".repeat(1000) + "\\\"").repeat(500); // backslash runs before escaped quotes
    const docs = [
        "[\"" + run + "\", 1]",                    // an int beside the run, no '.'/'e'
        "[\"" + run + "\", 1, \"x.e\", 2.5]",      // string-dense: the lockstep walk
        "[\"" + run + "\" , 1.0]",                 // an integer-valued float token: the patch runs
        "[\"" + run + "\", " + ints + ", \"x.e\", 2.5, 1e5]", // token-dense: the candidate scan over the run
        "[\"." + zeros + "1\", " + ints + ", 0." + zeros + "1, 2.0]", // zero runs: the `\.0+` arm gives back
        "[\"" + bs + "\", " + ints + ", 3.0]",     // the backslash-parity check, scan path
        "[\"" + bs + "\", 3.0]",                   // the same, walk path
    ];
    for (const d of docs) {
        const t0 = performance.now();
        const v = json.loads(d);
        const ms = performance.now() - t0;
        assert.ok(typeof v[0] === "string" && v[0].length > 1000);
        assert.ok(ms < 2000, `json.loads took ${ms.toFixed(0)} ms on a ${d.length}-char document`);
    }
});

test("V-B10 (ii) / (b): small-int text conversions make ZERO digit-limit evaluations", async () => {
    const { pyStr, pyRepr, __pyIntToDec, __INT_DIGIT_COUNT } = await import("./operators.js");
    const { pyFormatSpec } = await import("./runtime.js");
    const json = await import("./stdlib/json.js");
    const before = __INT_DIGIT_COUNT.n;
    let n = 0;
    for (let i = -5000; i < 5000; i++) {
        n += pyStr(i * 7919).length + pyRepr([i, -i]).length + pyFormatSpec(i, { grouping: "," }).length;
    }
    n += json.dumps([1, 2, 9007199254740991]).length + json.loads("[1, 2, 3]").length;
    assert.ok(n > 0);
    assert.equal(__INT_DIGIT_COUNT.n - before, 0, "a safe-int text conversion counted digits");
    pyStr(10n ** 20n); // a BigInt does reach the check (the counter is live)
    assert.equal(__INT_DIGIT_COUNT.n - before, 1);
});

test("V-B10 (b) paired control: counting digits on every small str(n) makes the count non-zero", async () => {
    const { __pyIntToDec, __INT_DIGIT_COUNT } = await import("./operators.js");
    // the mutant world: every small int converted as if it were a BigInt (the digit count on every str(n))
    const mutantToDec = (x) => __pyIntToDec(BigInt(x)); // skips the magnitude-first Number path
    const before = __INT_DIGIT_COUNT.n;
    for (let i = 0; i < 100; i++) mutantToDec(i);
    assert.notEqual(__INT_DIGIT_COUNT.n - before, 0, "the counter must see the mutant's evaluations (RED)");
});
