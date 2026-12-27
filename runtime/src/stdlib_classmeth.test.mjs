// sweep18b A30: the standard-library classmethods `Decimal.from_float` / `from_number` and `Fraction.from_number` /
// `from_float` / `from_decimal` as CPython's classmethod.__get__ (Objects/funcobject.c:cm_descr_get -> PyMethod_New):
// every read through the class is a FRESH bound method (`D.from_float is D.from_float` is False), equal to every
// other read (meth_richcompare: the same __func__ and __self__), bound to the class it was read through.
import { test } from "node:test";
import assert from "node:assert/strict";
import * as R from "./index.js";
import * as decimal from "./stdlib/decimal.facade.js";
import * as fractions from "./stdlib/fractions.facade.js";

const ROWS = [[decimal.Decimal, ["from_float", "from_number"]],
    [fractions.Fraction, ["from_number", "from_float", "from_decimal"]]];

test("a read is a fresh bound method, equal to every other read", () => {
    for (const [C, names] of ROWS) {
        for (const n of names) {
            const a = C[n], b = C[n];
            assert.notEqual(a, b, `${C.__name__}.${n}: a fresh object per read`);
            assert.equal(R.pyEq(a, b), true, `${C.__name__}.${n}: equal reads`);
        }
    }
});

test("a stored read still builds through its class", () => {
    const f = decimal.Decimal.from_float;
    assert.equal(R.pyStr(f(0.25)), "0.25");
    const g = fractions.Fraction.from_decimal;
    assert.equal(R.pyStr(g(new decimal.Decimal("1.5"))), "3/2");
    assert.equal(R.pyStr(fractions.Fraction.from_float(0.5)), "1/2");
});
