// sweep18b A32 paired control for erange_canon.mjs: the canonicalization maps ONLY the oracle's own
// strerror(ERANGE) inside `(34, '...')`; a runtime-side divergence, another errno, or another text stays RED.
import test from "node:test";
import assert from "node:assert/strict";
import { canonErange, RUNTIME_ERANGE_TEXT } from "./erange_canon.mjs";

const GLIBC = "Numerical result out of range";
const oracle = `['0.0', "OverflowError: (34, '${GLIBC}')", '1.0']`;
const shipped = `['0.0', "OverflowError: (34, '${RUNTIME_ERANGE_TEXT}')", '1.0']`;

test("the glibc oracle text equals the shipped text after canonicalization", () => {
    assert.equal(canonErange(oracle, GLIBC), shipped);
});

test("CONTROL: a runtime that prints another text is still a mismatch", () => {
    const mutant = shipped.replace(RUNTIME_ERANGE_TEXT, "Result too big");
    assert.notEqual(canonErange(oracle, GLIBC), mutant);
});

test("CONTROL: without the canonicalization the glibc row is a mismatch (the RED-before)", () => {
    assert.notEqual(oracle, shipped);
});

test("CONTROL: only errno 34 with the host's own text is mapped", () => {
    const other = `"OverflowError: (33, '${GLIBC}')"`;
    assert.equal(canonErange(other, GLIBC), other);
    const free = `"OverflowError: ${GLIBC}"`;
    assert.equal(canonErange(free, GLIBC), free);
    const wrongHost = `"OverflowError: (34, 'Some other libc text')"`;
    assert.equal(canonErange(wrongHost, GLIBC), wrongHost);
});

test("a host whose strerror(ERANGE) is already the shipped text is untouched", () => {
    assert.equal(canonErange(shipped, RUNTIME_ERANGE_TEXT), shipped);
});
