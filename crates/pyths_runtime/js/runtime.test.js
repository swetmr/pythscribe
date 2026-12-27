// Unit tests for the Python-method runtime helpers added in Step 3 of the
// codegen-only Python-ism elimination work. Run with: `node --test`.
//
// These guard runtime semantics (the codegen unit tests only check emitted
// JS strings; this file checks behavior).

import { test } from "node:test";
import { __pyMarkKw as __mk } from "../../../runtime/src/runtime.js";
import { spawnSync as spawnSyncOwn } from "node:child_process";
import assert from "node:assert/strict";

import {
    pyStrJoin,
    pyStrSplit,
    pyStrTitle,
    pyStrCapitalize,
    pyStrFormat,
    pyListRemove,
    pyListCount,
    pyListClear,
    pyIndex,
    pyPop,
    pyDictGet,
    pyDictSetdefault,
    pyEnumerate,
    __pyEffect,
    ValueError,
    KeyError,
} from "./runtime.js";

test("pyStrJoin joins iter with separator", () => {
    assert.equal(pyStrJoin(", ", ["a", "b", "c"]), "a, b, c");
    assert.equal(pyStrJoin("", ["x", "y"]), "xy");
    assert.equal(pyStrJoin("-", []), "");
});

test("pyStrSplit no-arg splits on whitespace, drops empties", () => {
    assert.deepEqual(pyStrSplit("  a  b   c "), ["a", "b", "c"]);
});

test("pyStrSplit with sep keeps empty splits", () => {
    assert.deepEqual(pyStrSplit("a,,b", ","), ["a", "", "b"]);
});

test("pyStrTitle uppercases first letter of each word", () => {
    assert.equal(pyStrTitle("hello world"), "Hello World");
    assert.equal(pyStrTitle("foo-bar"), "Foo-Bar");
});

test("pyStrCapitalize: first upper, rest lower; empty stays empty", () => {
    assert.equal(pyStrCapitalize("hELLO"), "Hello");
    assert.equal(pyStrCapitalize(""), "");
});

test("pyStrFormat handles {}, {0}, and named keys", () => {
    assert.equal(pyStrFormat("hi {}", "alice"), "hi alice");
    assert.equal(pyStrFormat("{0}+{1}={1}+{0}", "a", "b"), "a+b=b+a");
    assert.equal(pyStrFormat("hello {name}", { name: "bob" }), "hello bob");
});

test("pyListRemove deletes first occurrence", () => {
    const xs = [1, 2, 3, 2];
    pyListRemove(xs, 2);
    assert.deepEqual(xs, [1, 3, 2]);
});

test("pyListRemove raises ValueError when absent", () => {
    assert.throws(() => pyListRemove([1, 2], 99), { name: "ValueError" });
});

test("pyListCount counts occurrences", () => {
    assert.equal(pyListCount([1, 2, 1, 1], 1), 3);
    assert.equal(pyListCount([], "x"), 0);
});

test("pyListClear empties array in place", () => {
    const xs = [1, 2, 3];
    pyListClear(xs);
    assert.deepEqual(xs, []);
});

test("pyIndex finds; throws ValueError if missing", () => {
    assert.equal(pyIndex([10, 20, 30], 20), 1);
    assert.equal(pyIndex("foobar", "bar"), 3);
    assert.throws(() => pyIndex([1, 2], 99), { name: "ValueError" });
});

test("pyPop on list, no-arg, pops from end", () => {
    const xs = [1, 2, 3];
    assert.equal(pyPop(xs), 3);
    assert.deepEqual(xs, [1, 2]);
});

test("pyPop on list, with index, removes from index", () => {
    const xs = [1, 2, 3];
    assert.equal(pyPop(xs, 0), 1);
    assert.deepEqual(xs, [2, 3]);
});

test("pyPop on list, negative index, counts from end", () => {
    const xs = [1, 2, 3];
    assert.equal(pyPop(xs, -1), 3);
    assert.deepEqual(xs, [1, 2]);
});

test("pyPop on dict removes key and returns value", () => {
    const d = { a: 1, b: 2 };
    assert.equal(pyPop(d, "a"), 1);
    assert.deepEqual(d, { b: 2 });
});

test("pyPop on dict with default returns default if missing", () => {
    assert.equal(pyPop({}, "missing", 99), 99);
});

test("pyPop on dict with no default raises KeyError", () => {
    assert.throws(() => pyPop({}, "missing"), { name: "KeyError" });
});

test("pyDictGet returns value if present, else default", () => {
    assert.equal(pyDictGet({ a: 1 }, "a", 99), 1);
    assert.equal(pyDictGet({ a: 1 }, "b", 99), 99);
    // #490s r1 (ad13ed20): dict.get binds CPython's `get(key, default=None, /)`,
    // so a missing key with no default is Python None, i.e. `null`, not `undefined`.
    assert.equal(pyDictGet({ a: 1 }, "b"), null);
});

test("pyDictGet dispatches to .get() on Map/FormData/URLSearchParams (B-038)", () => {
    // Map — .get is a real method; `k in map` / `map[k]` would be wrong.
    const m = new Map([["a", 1]]);
    assert.equal(pyDictGet(m, "a", 99), 1);
    assert.equal(pyDictGet(m, "b", 99), 99);
    // URLSearchParams (FormData-shaped: .get returns null when missing).
    const p = new URLSearchParams("title=hello");
    assert.equal(pyDictGet(p, "title"), "hello");
    assert.equal(pyDictGet(p, "missing", "d"), "d");
    // A plain-object dict that happens to have a "get" key stays dict-indexed.
    assert.equal(pyDictGet({ get: 5, a: 1 }, "a"), 1);
    assert.equal(pyDictGet({ get: 5 }, "get"), 5);
});

test("pyDictGet on a None receiver raises CPython's AttributeError", () => {
    // #490s R-A (fd86d47f; plans/PLAN_490_silent.md "r1", (a): None → AttributeError): `None.get(k, d)` is an
    // AttributeError in CPython; the old "defensive" default was a silent wrong
    // value. Optional chains (`a?.get(k)`) are guarded by the codegen
    // (`__optrecv == null ? undefined : ...`) and never reach the helper with None.
    for (const recv of [null, undefined]) {
        assert.throws(() => pyDictGet(recv, "k", 0),
            (e) => e.name === "AttributeError" && e.message === "'NoneType' object has no attribute 'get'");
    }
});

test("pyDictSetdefault sets only when missing", () => {
    const d = { a: 1 };
    assert.equal(pyDictSetdefault(d, "a", 99), 1);   // existing
    assert.equal(pyDictSetdefault(d, "b", 99), 99);  // new
    assert.deepEqual(d, { a: 1, b: 99 });
});

// ============================================================
// Tests for the comprehensive method-table helpers (Phase 2).
// ============================================================

import {
    pyCount, pyClear, pyCopy, pyRemove,
    pyStrCenter, pyStrLjust, pyStrRjust, pyStrExpandtabs,
    pyStrPartition, pyStrRpartition, pyStrRsplit, pyStrSplitlines,
    pyStrSwapcase, pyStrTranslate, pyStrIsidentifier, pyStrIsprintable,
    pyStrIstitle, pyStrRindex,
    pyListSort, pyDictPopitem,
    pySetUnion, pySetIntersection, pySetDifference, pySetSymmetricDifference,
    pySetIntersectionUpdate, pySetDifferenceUpdate, pySetSymmetricDifferenceUpdate,
    pySetIsdisjoint, pySetIssubset, pySetIssuperset,
} from "./runtime.js";

test("pyCount on string counts substring occurrences", () => {
    assert.equal(pyCount("ababab", "ab"), 3);
    assert.equal(pyCount("hello", "x"), 0);
});

test("pyCount on list counts === matches", () => {
    assert.equal(pyCount([1, 2, 1, 1], 1), 3);
});

test("pyClear empties list/dict/set in place", () => {
    const xs = [1, 2]; pyClear(xs); assert.deepEqual(xs, []);
    const d = { a: 1 }; pyClear(d); assert.deepEqual(d, {});
    const s = new Set([1, 2]); pyClear(s); assert.equal(s.size, 0);
});

test("pyCopy makes shallow copies", () => {
    assert.deepEqual(pyCopy([1, 2]), [1, 2]);
    assert.deepEqual(pyCopy({ a: 1 }), { a: 1 });
    const s = new Set([1, 2]); const c = pyCopy(s); c.add(3);
    assert.equal(s.size, 2);
});

test("pyRemove removes from list or set", () => {
    const xs = [1, 2, 3]; pyRemove(xs, 2); assert.deepEqual(xs, [1, 3]);
    const s = new Set([1, 2]); pyRemove(s, 1); assert.equal(s.size, 1);
    assert.throws(() => pyRemove(new Set(), 99), { name: "KeyError" });
});

test("pyStrCenter pads both sides", () => {
    assert.equal(pyStrCenter("hi", 6), "  hi  ");
    // CPython tie-break: odd margin puts the extra pad on the LEFT
    // (left = marg/2 + (marg & width & 1)); "hi".center(5,"-") == "--hi-".
    assert.equal(pyStrCenter("hi", 5, "-"), "--hi-");
});

test("pyStrLjust / pyStrRjust pad to width", () => {
    assert.equal(pyStrLjust("hi", 5), "hi   ");
    assert.equal(pyStrRjust("hi", 5), "   hi");
    assert.equal(pyStrLjust("hi", 5, "-"), "hi---");
});

test("pyStrExpandtabs replaces tabs with spaces to next stop", () => {
    assert.equal(pyStrExpandtabs("a\tb"), "a       b");
    assert.equal(pyStrExpandtabs("a\tb", 4), "a   b");
});

test("pyStrPartition / pyStrRpartition split on first/last sep", () => {
    assert.deepEqual(pyStrPartition("a-b-c", "-"), ["a", "-", "b-c"]);
    assert.deepEqual(pyStrRpartition("a-b-c", "-"), ["a-b", "-", "c"]);
    assert.deepEqual(pyStrPartition("abc", "-"), ["abc", "", ""]);
    assert.deepEqual(pyStrRpartition("abc", "-"), ["", "", "abc"]);
});

test("pyStrSplitlines splits on universal newlines", () => {
    assert.deepEqual(pyStrSplitlines("a\nb\r\nc"), ["a", "b", "c"]);
    assert.deepEqual(pyStrSplitlines("a\nb", true), ["a\n", "b"]);
});

test("pyStrSwapcase inverts case", () => {
    assert.equal(pyStrSwapcase("AbC"), "aBc");
});

test("pyStrIsidentifier matches ASCII identifier rules", () => {
    assert.ok(pyStrIsidentifier("foo_bar"));
    assert.ok(!pyStrIsidentifier("9foo"));
    assert.ok(!pyStrIsidentifier(""));
});

test("pyStrIstitle detects title case", () => {
    assert.ok(pyStrIstitle("Hello World"));
    assert.ok(!pyStrIstitle("hello world"));
    assert.ok(!pyStrIstitle("HELLO"));
});

test("pyListSort sorts with optional key/reverse", () => {
    const xs = [3, 1, 2]; pyListSort(xs); assert.deepEqual(xs, [1, 2, 3]);
    const ys = [{ n: 3 }, { n: 1 }];
    // Keywords travel as the MARKED carrier (#483 R1.2, 58ca5006: the codegen
    // always emits `__pyMarkKw({..})`); `list.sort` is keyword-only.
    pyListSort(ys, __mk({ key: o => o.n }));
    assert.deepEqual(ys, [{ n: 1 }, { n: 3 }]);
    pyListSort(ys, __mk({ key: o => o.n, reverse: true }));
    assert.deepEqual(ys, [{ n: 3 }, { n: 1 }]);
    // An UNMARKED trailing object is a positional argument, as in CPython
    // (`[].sort(f)` is a TypeError), never sniffed as keywords by shape.
    assert.throws(() => pyListSort(ys, { key: o => o.n }), (e) => e.name === "TypeError");
});

test("pyDictPopitem removes last-inserted", () => {
    const d = { a: 1, b: 2 };
    assert.deepEqual(pyDictPopitem(d), ["b", 2]);
    assert.deepEqual(d, { a: 1 });
});

test("pySetUnion / pySetIntersection / pySetDifference / pySetSymmetricDifference", () => {
    const a = new Set([1, 2, 3]);
    const b = new Set([2, 3, 4]);
    assert.deepEqual([...pySetUnion(a, b)].sort(), [1, 2, 3, 4]);
    assert.deepEqual([...pySetIntersection(a, b)].sort(), [2, 3]);
    assert.deepEqual([...pySetDifference(a, b)].sort(), [1]);
    assert.deepEqual([...pySetSymmetricDifference(a, b)].sort(), [1, 4]);
});

test("set predicates", () => {
    const a = new Set([1, 2]);
    const b = new Set([2, 3]);
    const c = new Set([1, 2, 3]);
    assert.ok(!pySetIsdisjoint(a, b));
    assert.ok(pySetIsdisjoint(a, new Set([5])));
    assert.ok(pySetIssubset(a, c));
    assert.ok(pySetIssuperset(c, a));
});

import { pyNormalizeStyle, pyFormatSpec, pyFormatDynamic, pyUpdate } from "./runtime.js";

test("pyNormalizeStyle converts snake_case keys to camelCase", () => {
    assert.deepEqual(
        pyNormalizeStyle({ border_radius: "6px", padding: "8px" }),
        { borderRadius: "6px", padding: "8px" },
    );
});

test("pyNormalizeStyle preserves CSS custom props (-- prefix)", () => {
    assert.deepEqual(
        pyNormalizeStyle({ "--my-var": "red", padding: "1px" }),
        { "--my-var": "red", padding: "1px" },
    );
});

test("pyNormalizeStyle returns same ref when nothing to convert (fast path)", () => {
    const o = { padding: "1px", margin: "2px" };
    assert.equal(pyNormalizeStyle(o), o);
});

test("pyNormalizeStyle handles non-object passthrough", () => {
    assert.equal(pyNormalizeStyle(null), null);
    assert.equal(pyNormalizeStyle(undefined), undefined);
});

test("pyFormatSpec basic shapes", () => {
    assert.equal(pyFormatSpec(3.14, { precision: 2, type: "f" }), "3.14");
    assert.equal(pyFormatSpec(255, { type: "x", alt: true }), "0xff");
    assert.equal(pyFormatSpec("hi", { width: 5, align: ">", type: "s" }), "   hi");
    assert.equal(pyFormatSpec(7, { width: 4, zero: true, type: "d" }), "0007");
});

test("pyFormatDynamic parses the spec at runtime (#108)", () => {
    // Dynamic f-string specs: f"{v:{w}}" builds the spec string at
    // runtime; pyFormatDynamic parses it and delegates to pyFormatSpec.
    assert.equal(pyFormatDynamic(42, "8"), "      42");
    assert.equal(pyFormatDynamic(3.14159, ".3f"), "3.142");
    assert.equal(pyFormatDynamic(3.14159, "10.2f"), "      3.14");
    assert.equal(pyFormatDynamic("hi", "^6"), "  hi  ");
    assert.equal(pyFormatDynamic(-42, "05"), "-0042");
    assert.equal(pyFormatDynamic(255, "#x"), "0xff");
    assert.equal(pyFormatDynamic(42, ""), "42");
});

test("pyUpdate dispatches dict vs set", () => {
    const d = { a: 1 };
    pyUpdate(d, { b: 2 });
    assert.deepEqual(d, { a: 1, b: 2 });

    const s = new Set([1, 2]);
    pyUpdate(s, [3, 4]);
    assert.deepEqual([...s].sort(), [1, 2, 3, 4]);
});

// WB-6: a custom receiver with its OWN `update` must have it invoked for ANY
// arg count, including ZERO. The old loop over trailing args silently dropped
// a no-arg `obj.update()` (a user method colliding with dict.update).
test("pyUpdate forwards a no-arg call to a custom receiver's own update", () => {
    class Contents {
        constructor() { this.n = 0; }
        update(...args) { this.n += 1; this.lastArgc = args.length; }
    }
    const c = new Contents();
    pyUpdate(c);          // no-arg — must run (was dropped)
    pyUpdate(c);          // again
    assert.equal(c.n, 2);
    assert.equal(c.lastArgc, 0);
    // Single-arg custom receiver unchanged: forwarded once.
    const c2 = new Contents();
    pyUpdate(c2, { x: 1 });
    assert.equal(c2.n, 1);
    assert.equal(c2.lastArgc, 1);
});

// Sweep-A S2 finding: `enumerate(xs, start=1)` (keyword `start`) silently
// corrupted output. The codegen's universal calling convention wraps ALL
// keyword arguments into a single trailing options-object literal
// (`{start: 1}`), regardless of the callee's own parameter shape — that's
// exactly how `pySorted(iterable, { key, reverse } = {})` is designed to be
// called. `pyEnumerate`'s old signature was a *plain* `(iterable, start = 0)`
// positional parameter, so a keyword call passed the whole `{start: 1}`
// object where a bare number was expected, and `i = {start: 1}` corrupted
// every yielded index. Fixed to accept either shape: a bare number
// (positional call / `enumerate(xs, 1)`) or an options object (keyword call
// / `enumerate(xs, start=1)`).
test("pyEnumerate: bare positional start (positional-call shape)", () => {
    assert.deepEqual([...pyEnumerate(["a", "b"], 1)], [[1, "a"], [2, "b"]]); // 609a: a lazy enumerate object
});

test("pyEnumerate: default start is 0", () => {
    assert.deepEqual([...pyEnumerate(["a", "b"])], [[0, "a"], [1, "b"]]);
});

test("pyEnumerate: keyword start (options-object shape from kwarg codegen)", () => {
    assert.deepEqual([...pyEnumerate(["a", "b"], __mk({ start: 1 }))], [[1, "a"], [2, "b"]]);
});

// ---------------------------------------------------------------------------
// Sweep-A fix batch (G) — runtime-helper behavior guards.
// ---------------------------------------------------------------------------

import {
    pyChr, pyOrd, pyMin, pyMax, pyFixed, pyDelItem,
    IndexError,
} from "./runtime.js";
import { pyStr } from "./operators.js";

test("#87 pyStrTitle lowercases the rest of each word (CPython semantics)", () => {
    assert.equal(pyStrTitle("QUX"), "Qux");
    assert.equal(pyStrTitle("hELLo wORLD"), "Hello World");
    // CPython word boundary = any non-cased char: "it's" -> "It'S"
    assert.equal(pyStrTitle("it's a test"), "It'S A Test");
    assert.equal(pyStrTitle("x1y2z"), "X1Y2Z");
});

test("#92 pyStrSplit/pyStrRsplit raise ValueError on empty separator", () => {
    assert.throws(() => pyStrSplit("ab", ""), /empty separator/);
    assert.throws(() => pyStrRsplit("ab", ""), /empty separator/);
});

test("#89 pyChr/pyOrd are code-point based with CPython errors", () => {
    assert.equal(pyChr(97), "a");
    assert.equal(pyOrd("a"), 97);
    assert.equal(pyChr(128512), "\u{1F600}");
    assert.equal(pyOrd("\u{1F600}"), 128512); // astral char is ONE char
    assert.throws(() => pyChr(0x110000), /chr\(\) arg not in range\(0x110000\)/);
    assert.throws(() => pyChr(-1), /chr\(\) arg not in range\(0x110000\)/);
    assert.throws(() => pyOrd("ab"), /expected a character, but string of length 2/);
});

test("#88 pyMin/pyMax: iterable form, scalar form, key=, default=", () => {
    assert.equal(pyMin([3, 1, 2]), 1);
    assert.equal(pyMax([3, 1, 2]), 3);
    assert.equal(pyMin(3, 1, 2), 1);
    assert.equal(pyMax("hello"), "o");
    assert.equal(pyMin(["aaa", "b", "cc"], __mk({ key: (s) => s.length })), "b");
    assert.equal(pyMax(["aaa", "b", "cc"], __mk({ key: (s) => s.length })), "aaa");
    assert.equal(pyMin([], __mk({ default: 5 })), 5);
    assert.throws(() => pyMin([]), /min\(\) iterable argument is empty/);
});

test("#86 pyFixed rounds exact ties half-to-even (unlike toFixed)", () => {
    assert.equal(pyFixed(1.625, 2), "1.62");   // toFixed gives "1.63"
    assert.equal(pyFixed(2.675, 2), "2.67");   // 2.67499... — not a tie
    assert.equal(pyFixed(0.375, 2), "0.38");
    assert.equal(pyFixed(2.5, 0), "2");
    assert.equal(pyFixed(-1.625, 2), "-1.62");
    assert.equal(pyFixed(3.1, 3), "3.100");
});

test("#101 pyDelItem: list splice, dict KeyError, negative index", () => {
    const xs = [1, 2, 3];
    pyDelItem(xs, 0);
    assert.deepEqual(xs, [2, 3]);
    pyDelItem(xs, -1);
    assert.deepEqual(xs, [2]);
    assert.throws(() => pyDelItem(xs, 5), IndexError);
    const d = { a: 1, b: 2 };
    pyDelItem(d, "a");
    assert.deepEqual(d, { b: 2 });
    assert.throws(() => pyDelItem(d, "zz"), KeyError);
});

test("#97 pyStr dispatches a user toString override (renamed __str__)", () => {
    class A { toString() { return "A-str"; } }
    assert.equal(pyStr(new A()), "A-str");
    // (The full Python-repr fallback for plain dicts lives in
    // runtime/src/operators.js and is covered by the differential corpus
    // g_dunder_str_* entries; this stale test copy only guards dispatch.)
});

// ── #83: Map-backed dicts (non-string keys) ────────────────────────────────
// PyDict canonicalization + the shape-dispatched dict helpers. Mirrors
// runtime/src/runtime.js; behavior is CPython's hash-equality rules.

test("#83 PyDict: int keys round-trip with type identity", async () => {
    const { PyDict } = await import("./runtime.js");
    const d = new PyDict([[1, "a"], [2, "b"]]);
    assert.deepEqual([...d.keys()], [1, 2]);
    assert.equal(d.get(1), "a");
    assert.equal(d.has("1"), false); // '1' (str) is a DIFFERENT key than 1 (int)
});

test("#83 PyDict: CPython key folding — True/1/1.0 are one key, first key object wins", async () => {
    const { PyDict } = await import("./runtime.js");
    const d = new PyDict();
    d.set(true, "t");
    d.set(1, "one");     // same key as True; value replaced, key stays True
    d.set(1.0, "float"); // still the same key
    assert.equal(d.size, 1);
    assert.deepEqual([...d.entries()], [[true, "float"]]);
    const e = new PyDict([[1, "a"]]);
    e.set(true, "b");    // 1 first → key displays as 1
    assert.deepEqual([...e.entries()], [[1, "b"]]);
});

test("#83 PyDict: tuple keys hash by structure; keys() returns the original tuple", async () => {
    const { PyDict } = await import("./runtime.js");
    const { pyTuple } = await import("./operators.js");
    const d = new PyDict();
    d.set(pyTuple(1, "x"), 5);
    assert.equal(d.get(pyTuple(1, "x")), 5);      // different tuple object, same structure
    assert.equal(d.get(pyTuple(1.0, "x")), 5);    // 1.0 folds with 1 inside tuples too
    assert.equal(d.has(pyTuple(1, "y")), false);
    const [k] = [...d.keys()];
    assert.deepEqual(k, [1, "x"]);                 // original tuple object, not the encoding
});

test("#83 PyDict: unhashable keys raise TypeError like CPython", async () => {
    const { PyDict } = await import("./runtime.js");
    const d = new PyDict();
    assert.throws(() => d.set([1, 2], "x"), /unhashable type: 'list'/);
    assert.throws(() => d.set({}, "x"), /unhashable type: 'dict'/);
    assert.throws(() => d.set(new Set(), "x"), /unhashable type: 'set'/);
});

test("#83 PyDict: default iteration yields KEYS (Python), values()/entries() intact", async () => {
    const { PyDict } = await import("./runtime.js");
    const d = new PyDict([[1, "a"], [2, "b"]]);
    assert.deepEqual([...d], [1, 2]);
    assert.deepEqual([...d.values()], ["a", "b"]);
    assert.deepEqual([...d.entries()], [[1, "a"], [2, "b"]]);
});

test("#83 pySetItem: shape dispatch (list index semantics / Map set / plain assign / proto-safe)", async () => {
    const { pySetItem, PyDict, IndexError } = await import("./runtime.js");
    const xs = [1, 2, 3];
    pySetItem(xs, -1, 9);
    assert.deepEqual(xs, [1, 2, 9]);
    assert.throws(() => pySetItem(xs, 3, 0), IndexError); // no silent JS hole-growing
    const d = new PyDict();
    pySetItem(d, true, "t");
    assert.deepEqual([...d.entries()], [[true, "t"]]);
    const o = {};
    pySetItem(o, "k", 1);
    assert.equal(o.k, 1);
    pySetItem(o, "__proto__", 7); // must create an own key, not mutate the prototype
    assert.equal(Object.getPrototypeOf(o), Object.prototype);
    assert.equal(Object.getOwnPropertyDescriptor(o, "__proto__").value, 7);
});

test("#83 pyDictKeys/pyDictValues/pyDictItems: both shapes; items are tuples", async () => {
    const { pyDictKeys, pyDictValues, pyDictItems, PyDict, __PY_DICTVIEW } = await import("./runtime.js");
    // A.11 batch-2 r1 P1: a view carries its brand as an own SYMBOL property
    // (`__PY_DICTVIEW`), which deepEqual sees — compare the ELEMENTS (spread),
    // and pin the brand itself.
    assert.deepEqual([...pyDictKeys({ a: 1, b: 2 })], ["a", "b"]);
    assert.equal(pyDictKeys({ a: 1 })[__PY_DICTVIEW], "dict_keys");
    assert.deepEqual([...pyDictValues({ a: 1, b: 2 })], [1, 2]);
    assert.equal(pyDictValues({ a: 1 })[__PY_DICTVIEW], "dict_values");
    assert.deepEqual(Object.keys(pyDictKeys({ a: 1, b: 2 })), ["0", "1"]); // invisible to Object.keys / for-in / JSON
    assert.equal(JSON.stringify(pyDictKeys({ a: 1 })), '["a"]');
    const d = new PyDict([[1, "x"]]);
    assert.deepEqual([...pyDictKeys(d)], [1]);
    assert.deepEqual([...pyDictValues(d)], ["x"]);
    const items = pyDictItems(d);
    assert.equal(items[__PY_DICTVIEW], "dict_items");
    assert.deepEqual([...items], [[1, "x"]]);
    assert.equal(items[0].__pytuple__, true); // repr(d.items()) shows (k, v)
    assert.equal(pyDictItems({ a: 1 })[0].__pytuple__, true);
});

test("#83 pyDictMerge: plain in → plain out; any Map-backed part → PyDict out; order kept", async () => {
    const { pyDictMerge, PyDict } = await import("./runtime.js");
    const plain = pyDictMerge({ a: 1 }, { b: 2 });
    assert.equal(Object.getPrototypeOf(plain), Object.prototype);
    assert.deepEqual(plain, { a: 1, b: 2 });
    const mixed = pyDictMerge({ s: 0 }, new PyDict([[1, "x"]]), { s: 9 });
    assert.ok(mixed instanceof PyDict);
    assert.deepEqual([...mixed.entries()], [["s", 9], [1, "x"]]);
});

test("#83 pyDict factory: dict() builtin — shape chosen by keys at runtime", async () => {
    const { pyDict, PyDict } = await import("./runtime.js");
    assert.deepEqual(pyDict(), {});
    const fromPairs = pyDict([[1, "a"]]);
    assert.ok(fromPairs instanceof PyDict);
    // all-string keys → plain object (the documented PyDict→JS escape hatch)
    const plain = pyDict(new PyDict([["a", 1]]));
    assert.equal(Object.getPrototypeOf(plain), Object.prototype);
    assert.deepEqual(plain, { a: 1 });
});

test("#83 pyGetItem: Map-backed dict reads + interop passthrough for non-plain objects", async () => {
    const { pyGetItem, PyDict, KeyError: KErr } = await import("./runtime.js");
    const d = new PyDict([[1, "a"]]);
    assert.equal(pyGetItem(d, 1), "a");
    assert.equal(pyGetItem(d, 1.0), "a");
    assert.throws(() => pyGetItem(d, "1"), (e) => e.name === "KeyError");
    // class instances keep native subscript semantics (no KeyError)
    class Wrapper { constructor() { this.x = 1; } }
    assert.equal(pyGetItem(new Wrapper(), "x"), 1);
    assert.equal(pyGetItem(new Wrapper(), "missing"), undefined);
});

test("#83 pyPop/pyDictSetdefault/pyDictPopitem/pyCopy/pyUpdate: Map-backed shapes", async () => {
    const { pyPop, pyDictSetdefault, pyDictPopitem, pyCopy, pyUpdate, PyDict } = await import("./runtime.js");
    const d = new PyDict([[1, "a"], [2, "b"]]);
    assert.equal(pyPop(d, 1), "a");
    assert.equal(pyPop(d, 99, "dflt"), "dflt");
    assert.equal(pyDictSetdefault(d, 3, "c"), "c");
    assert.equal(pyDictSetdefault(d, 2, "zz"), "b");
    const it = pyDictPopitem(d); // last-inserted
    assert.deepEqual(it, [3, "c"]);
    assert.equal(it.__pytuple__, true);
    const cp = pyCopy(d);
    assert.ok(cp instanceof PyDict);
    cp.set(7, "new");
    assert.equal(d.has(7), false);
    pyUpdate(d, new PyDict([[5, "e"]]), __mk({ s: 1 })); // keywords = the marked carrier (#483)
    assert.deepEqual([...d.keys()], [2, 5, "s"]);
    const plainTarget = {};
    pyUpdate(plainTarget, new PyDict([["k", "v"]]));
    assert.deepEqual(plainTarget, { k: "v" });
});

test("#83 pyEq: dict equality across shapes; key type identity respected", async () => {
    const { pyEq } = await import("./operators.js");
    const { PyDict } = await import("./runtime.js");
    assert.equal(pyEq(new PyDict([["a", 1]]), { a: 1 }), true);
    assert.equal(pyEq({ a: 1 }, new PyDict([["a", 1]])), true);
    assert.equal(pyEq(new PyDict([[1, "a"]]), { "1": "a" }), false); // int key ≠ str key
    assert.equal(pyEq(new PyDict([[1, "a"]]), new PyDict([[1.0, "a"]])), true);
});

// ── Pythonic-checks sweep: lazy pyZip + pySeq ────────────────────────

test("pythonic-checks pyZip: lazy with infinite iterators, tuple-marked rows", async () => {
    const { pyZip } = await import("./runtime.js");
    function* count() { let n = 0; while (true) yield n++; }
    const rows = [...pyZip(count(), "abc")];
    assert.equal(rows.length, 3);
    assert.deepEqual(rows[0], [0, "a"]);
    assert.equal(rows[0].__pytuple__, true);
});

test("pythonic-checks pyZip: one-shot; zip() empty; 3+ iterables", async () => {
    const { pyZip } = await import("./runtime.js");
    const z = pyZip([1, 2], "ab");
    assert.equal([...z].length, 2);
    assert.equal([...z].length, 0); // exhausted (CPython one-shot)
    assert.deepEqual([...pyZip()], []);
    assert.deepEqual([...pyZip([1], "a", [true])], [[1, "a", true]]);
});

test("pythonic-checks pyZip: strict=True raises CPython's ValueError", async () => {
    const { pyZip } = await import("./runtime.js");
    assert.deepEqual([...pyZip([1, 2], "ab", __mk({ strict: true }))], [[1, "a"], [2, "b"]]);
    assert.throws(() => [...pyZip([1, 2], [1], __mk({ strict: true }))],
        (e) => e.name === "ValueError" && e.message === "zip() argument 2 is shorter than argument 1");
    assert.throws(() => [...pyZip([1], [1, 2], __mk({ strict: true }))],
        (e) => e.name === "ValueError" && e.message === "zip() argument 2 is longer than argument 1");
    assert.throws(() => [...pyZip([1, 2], [1, 2], [1], __mk({ strict: true }))],
        (e) => e.name === "ValueError" && e.message === "zip() argument 3 is shorter than arguments 1-2");
});

test("pythonic-checks pySeq: materializes strings/generators/Maps/plain dicts", async () => {
    const { pySeq } = await import("./runtime.js");
    const arr = [1, 2];
    assert.equal(pySeq(arr), arr); // identity for arrays
    assert.deepEqual(pySeq("ab"), ["a", "b"]);
    function* g() { yield 1; yield 2; }
    assert.deepEqual(pySeq(g()), [1, 2]);
    assert.deepEqual(pySeq(new Map([["k", 1]])), ["k"]); // Python iterates dict KEYS
    assert.deepEqual(pySeq({ a: 1, b: 2 }), ["a", "b"]);
    assert.throws(() => pySeq(null), (e) => e.name === "TypeError");
});

// ═══════════════════════════════════════════════════════════════════════════
// Security regression suite — codex scan 2026-08-12 (report-2026-08-12.md).
// Reproducers: security-scan PoCs D-{7,8,11}
// ═══════════════════════════════════════════════════════════════════════════

// ── SEC-7 (CWE-1321) prototype pollution in the dict/kwargs write helpers ──
//
// `o[k] = v` with k === "__proto__" invokes the inherited
// Object.prototype.__proto__ SETTER: it reparents `o` instead of storing a
// key. Each test therefore asserts BOTH halves — the own data key exists
// (Python semantics: `"__proto__" in d` is True) and the receiver's prototype
// is unchanged (security: no inherited attacker state).

// Remote input arrives with an OWN "__proto__" data key. A `{__proto__: x}`
// object LITERAL would set the prototype instead, so build it via JSON.parse
// exactly the way a real payload does.
const attackerPayload = () => JSON.parse('{"__proto__": {"isAdmin": true}}');

function assertProtoSafe(o, key = "__proto__") {
    assert.ok(Object.prototype.hasOwnProperty.call(o, key),
        `expected an OWN "${key}" data key (Python semantics)`);
    assert.strictEqual(Object.getPrototypeOf(o), Object.prototype,
        "receiver prototype must be untouched (no pollution)");
    assert.strictEqual(o.isAdmin, undefined,
        "no attacker property may be inherited");
}

test("SEC-7 pyDictSetdefault: __proto__ is a data key, not a prototype write", () => {
    const d = {};
    const ret = pyDictSetdefault(d, "__proto__", { isAdmin: true });
    assert.deepEqual(ret, { isAdmin: true });
    assertProtoSafe(d);
    // second call must now see the key as present and NOT overwrite it
    assert.deepEqual(pyDictSetdefault(d, "__proto__", { other: 1 }), { isAdmin: true });
    // ordinary keys are unaffected
    assert.equal(pyDictSetdefault(d, "theme", "light"), "light");
    assert.equal(d.theme, "light");
});

test("SEC-7 pyUpdate: a JSON payload's __proto__ key cannot reparent the dict", async () => {
    const { pyUpdate } = await import("./runtime.js");
    const d = {};
    pyUpdate(d, attackerPayload());
    assertProtoSafe(d);
    // Map-backed source takes the other branch of pyUpdate
    const d2 = {};
    pyUpdate(d2, new Map([["__proto__", { isAdmin: true }]]));
    assertProtoSafe(d2);
    // the keyword path (`d.update(**payload)`): the marked carrier built by
    // __pyKw from a JSON payload, merged through the write authority
    const { __pyKw, PyDict } = await import("./runtime.js");
    const d4 = {};
    pyUpdate(d4, __pyKw(attackerPayload()));
    assertProtoSafe(d4);
    const d5 = new PyDict();
    pyUpdate(d5, __pyKw(attackerPayload()));
    assert.deepEqual([...d5.keys()], ["__proto__"]);
    assert.strictEqual(d5.isAdmin, undefined);
    // normal merges still behave (positional + keywords, #483 marked carrier)
    const d3 = { a: 1 };
    pyUpdate(d3, { b: 2 }, __mk({ c: 3 }));
    assert.deepEqual(d3, { a: 1, b: 2, c: 3 });
});

test("SEC-7 __pyKwArgs: **kwargs cannot reparent the options object or **rest", async () => {
    const { __pyKwArgs } = await import("./runtime.js");
    // legacy path: no __pyparams__ metadata -> trailing options object
    const opts = __pyKwArgs(undefined, [], attackerPayload());
    assertProtoSafe(opts[opts.length - 1]);
    // **rest bucket of a Python-declared function
    function f(a) {}
    f.__pyparams__ = ["a"];
    f.__pykw__ = true;
    const args = __pyKwArgs(f, [1], attackerPayload());
    assert.equal(args[0], 1);
    assertProtoSafe(args[1]);
});

test("SEC-7 pySetItem / pyDictMerge keep __proto__ as data (centralized helper)", async () => {
    const { pySetItem, pyDictMerge, __pyDictWrite } = await import("./runtime.js");
    const d = {};
    pySetItem(d, "__proto__", { isAdmin: true });
    assertProtoSafe(d);
    assertProtoSafe(pyDictMerge({}, attackerPayload()));
    // the primitive itself
    const o = {};
    __pyDictWrite(o, "__proto__", { isAdmin: true });
    assertProtoSafe(o);
    __pyDictWrite(o, "x", 1);
    assert.equal(o.x, 1);
});

test("SEC-7 Object.prototype is never globally polluted by any dict helper", async () => {
    const { pyUpdate, pyDictMerge } = await import("./runtime.js");
    pyUpdate({}, attackerPayload());
    pyDictMerge({}, attackerPayload());
    pyDictSetdefault({}, "__proto__", { isAdmin: true });
    assert.strictEqual({}.isAdmin, undefined, "Object.prototype was polluted");
});

// ── SEC-11 (CWE-400) pyRange argument guards ──────────────────────────────
//
// pyRange materializes its whole result, so argument shapes CPython rejects
// used to become unbounded work: a non-finite bound made the fill loop
// infinite (hang with NO attacker-chosen size), and an explicit zero step
// silently became 1.

test("SEC-11 pyRange rejects non-finite bounds instead of looping forever", async () => {
    const { pyRange } = await import("./runtime.js");
    const isTypeError = (e) => e.name === "TypeError"
        && e.message === "'float' object cannot be interpreted as an integer";
    assert.throws(() => pyRange(Infinity), isTypeError);
    assert.throws(() => pyRange(-Infinity), isTypeError);
    assert.throws(() => pyRange(0, Infinity), isTypeError);
    assert.throws(() => pyRange(0, 10, Infinity), isTypeError);
    assert.throws(() => pyRange(NaN), isTypeError);
    assert.throws(() => pyRange(0, NaN), isTypeError);
});

test("SEC-11 pyRange rejects an explicit zero step (was silently treated as 1)", async () => {
    const { pyRange } = await import("./runtime.js");
    assert.throws(() => pyRange(0, 10, 0),
        (e) => e.name === "ValueError" && e.message === "range() arg 3 must not be zero");
    // `no step given` must stay distinguishable from `step = 0`
    assert.equal(pyRange(0, 5, undefined).length, 5);
    assert.equal(pyRange(0, 5, null).length, 5);
});

test("SEC-11 pyRange fails fast on a length no JS array could hold", async () => {
    const { pyRange } = await import("./runtime.js");
    assert.throws(() => pyRange(0, 1e10),
        (e) => e.name === "OverflowError" && e.message === "range() result has too many items");
});

test("SEC-11 pyRange guards do not regress ordinary ranges", async () => {
    const { pyRange } = await import("./runtime.js");
    assert.deepEqual([...pyRange(5)], [0, 1, 2, 3, 4]);
    assert.deepEqual([...pyRange(2, 7)], [2, 3, 4, 5, 6]);
    assert.deepEqual([...pyRange(0, 10, 2)], [0, 2, 4, 6, 8]);
    assert.deepEqual([...pyRange(10, 0, -2)], [10, 8, 6, 4, 2]);
    assert.deepEqual([...pyRange(0)], []);
    assert.deepEqual([...pyRange(true)], [0]); // bool ⊆ int
    assert.deepEqual([...pyRange(5, 0)], []);  // empty, not an error
});

// ── SEC-8 (CWE-116) cookie delimiter injection ────────────────────────────
//
// document.cookie is a SERIALIZED grammar: ";" separates the cookie from its
// attributes. Encoding only the value left name/path/SameSite as raw
// injection points. storage.js is imported dynamically so the document shim
// is installed first.

async function withCookieJar(fn) {
    const prev = globalThis.document;
    const jar = new Map();
    let last = "";
    globalThis.document = {
        set cookie(str) {
            last = str;
            const [head, ...attrs] = str.split(";").map((s) => s.trim());
            const eq = head.indexOf("=");
            jar.set(head.slice(0, eq), { value: head.slice(eq + 1), attrs });
        },
        get cookie() {
            return [...jar].map(([k, v]) => `${k}=${v.value}`).join("; ");
        },
    };
    try {
        const { cookies } = await import("../../../runtime/src/web/storage.js");
        return fn(cookies, jar, () => last);
    } finally {
        globalThis.document = prev;
    }
}

const isCookieValueError = (e) => e.name === "ValueError";

test("SEC-8 cookies.set rejects delimiters in the cookie NAME", async () => {
    await withCookieJar((cookies, jar) => {
        for (const bad of [
            "harmless=1; session",           // ";" -> forges a second pair
            "session=admin",                 // "=" -> retargets the cookie
            "a\r\nSet-Cookie: x=y",          // CRLF -> header splitting
            "has space",
            "",                              // empty is not a token
            "a,b", "a;b", 'a"b', "a\tb",
        ]) {
            assert.throws(() => cookies.set(bad, "v"), isCookieValueError,
                `name ${JSON.stringify(bad)} must be rejected`);
        }
        assert.equal(jar.size, 0, "no cookie may be written by a rejected call");
    });
});

test("SEC-8 cookies.set rejects delimiters in PATH and SameSite", async () => {
    await withCookieJar((cookies, jar) => {
        assert.throws(() => cookies.set("s", "v", { path: "/; Domain=evil.example" }), isCookieValueError);
        assert.throws(() => cookies.set("s", "v", { path: "/\r\nX: y" }), isCookieValueError);
        assert.throws(() => cookies.set("s", "v", { same_site: "None; Domain=evil.example" }), isCookieValueError);
        assert.throws(() => cookies.set("s", "v", { same_site: "Bogus" }), isCookieValueError);
        assert.throws(() => cookies.set("s", "v", { days: "1; Secure" }), isCookieValueError);
        assert.equal(jar.size, 0);
    });
});

test("SEC-8 cookies.delete validates the same fields as set", async () => {
    await withCookieJar((cookies, jar) => {
        assert.throws(() => cookies.delete("a; Domain=evil.example"), isCookieValueError);
        assert.throws(() => cookies.delete("s", { path: "/; Secure" }), isCookieValueError);
        assert.equal(jar.size, 0);
    });
});

test("SEC-8 cookies round-trip normally for legitimate input", async () => {
    await withCookieJar((cookies, jar, last) => {
        cookies.set("session", "abc def/=&", { days: 7, secure: true, same_site: "strict" });
        const rec = jar.get("session");
        assert.equal(rec.value, encodeURIComponent("abc def/=&"));
        assert.ok(rec.attrs.includes("path=/"));
        assert.ok(rec.attrs.includes("SameSite=Strict"), "same_site is normalized to canonical casing");
        assert.ok(rec.attrs.includes("Secure"));
        assert.ok(rec.attrs.some((a) => a.startsWith("expires=")));
        assert.equal(cookies.get("session"), "abc def/=&");
        assert.equal(cookies.has("session"), true);
        assert.equal(cookies.get("missing", "fallback"), "fallback");
        // token names with the odd-but-legal RFC 6265 punctuation still work
        cookies.set("a!#$%&'*+-.^_`|~9", "v", { path: "/sub/path" });
        assert.ok(jar.has("a!#$%&'*+-.^_`|~9"));
        assert.ok(last().includes("path=/sub/path"));
    });
});

// ── F7 (CVE-2026-15903 JS-path sibling) ────────────────────────────────────
// A `None`/invalid index must raise TypeError like CPython, not slip
// pyGetItem's type validation and silently return undefined -> None.
test("F7 pyGetItem: None/undefined index on a sequence raises TypeError", async () => {
    const { pyGetItem } = await import("./runtime.js");
    // list
    assert.throws(() => pyGetItem([10, 20, 30], null),
        (e) => e.name === "TypeError" && /list indices must be integers or slices, not NoneType/.test(e.message));
    assert.throws(() => pyGetItem([10, 20, 30], undefined),
        (e) => e.name === "TypeError" && /not NoneType/.test(e.message));
    // string
    assert.throws(() => pyGetItem("abc", null),
        (e) => e.name === "TypeError" && /string indices must be integers, not 'NoneType'/.test(e.message));
    assert.throws(() => pyGetItem("abc", undefined),
        (e) => e.name === "TypeError");
});

test("F7 pyGetItem: other non-integer index types on a sequence raise TypeError", async () => {
    const { pyGetItem } = await import("./runtime.js");
    assert.throws(() => pyGetItem([10, 20, 30], {}), (e) => e.name === "TypeError");
    assert.throws(() => pyGetItem([10, 20, 30], []), (e) => e.name === "TypeError" && /not list/.test(e.message));
    assert.throws(() => pyGetItem([10, 20, 30], Symbol("x")), (e) => e.name === "TypeError" && /not symbol/.test(e.message));
    assert.throws(() => pyGetItem("abc", {}), (e) => e.name === "TypeError");
});

test("F7 pyGetItem: valid indices and hashable dict keys are unaffected", async () => {
    const { pyGetItem } = await import("./runtime.js");
    // valid integer / negative / whole-float(B1) / string index all still work
    assert.equal(pyGetItem([10, 20, 30], 1), 20);
    assert.equal(pyGetItem([10, 20, 30], -1), 30);
    assert.equal(pyGetItem([10, 20, 30], 1.0), 20); // documented whole-float deviation B1
    assert.equal(pyGetItem("abc", 0), "a");
    // None is a legal *hashable* dict key — must stay legal (not a sequence).
    assert.equal(pyGetItem(new Map([[null, 7]]), null), 7);
});

// ── Round-2 review fixes (R1/R3/R4/R5/R7/R8 + __pyRangeArgs) ────────────────
test("R1 __pyDictWrite: a coercible key whose string form is __proto__ is data", async () => {
    const { __pyDictWrite, pyUpdate } = await import("./runtime.js");
    // A.11 K1 (r1): a plain-object dict holds str keys ONLY -- a non-str key
    // (a boxed String, an object with Symbol.toPrimitive, an int) is REFUSED
    // before any coercion (it used to be stringified: a silent wrong key), so
    // it can neither store a wrong key nor reach the __proto__ setter.
    const refused = (fn) => assert.throws(fn, (e) => e.name === "NotImplementedError");
    const o = {};
    refused(() => __pyDictWrite(o, new String("__proto__"), { isAdmin: true }));
    assert.equal(o.isAdmin, undefined, "prototype NOT reparented");
    assert.equal(Object.keys(o).length, 0, "nothing stored");
    const d = {};
    refused(() => pyUpdate(d, new Map([[new String("__proto__"), { isAdmin: true }]])));
    assert.equal(d.isAdmin, undefined);
    // the str "__proto__" key is DATA (the SEC-7 arm)
    const p = {};
    __pyDictWrite(p, "__proto__", { isAdmin: true });
    assert.ok(Object.prototype.hasOwnProperty.call(p, "__proto__"), "own data key created");
    assert.equal(p.isAdmin, undefined, "prototype NOT reparented");
    // ordinary str keys unaffected; an int key is refused (never "5")
    const e = {};
    __pyDictWrite(e, "x", 1);
    assert.equal(e.x, 1);
    refused(() => __pyDictWrite(e, 5, 2));
    assert.equal(e[5], undefined);
    let n = 0;
    const k = { [Symbol.toPrimitive]() { return ++n === 1 ? "safe" : "__proto__"; } };
    const g = {};
    refused(() => __pyDictWrite(g, k, { isAdmin: true }));
    assert.equal(g.isAdmin, undefined, "double-coerce must not reparent the prototype");
    assert.equal(n, 0, "a refused key is never coerced");
});

test("R4 pyRange: coercible non-number bounds raise TypeError", async () => {
    const { pyRange } = await import("./runtime.js");
    assert.throws(() => pyRange("Infinity"), (e) => e.name === "TypeError");
    assert.throws(() => pyRange(null), (e) => e.name === "TypeError");
    assert.throws(() => pyRange(0, "5"), (e) => e.name === "TypeError");
});

test("R3 pyRange: BigInt bounds hit the oversized-result guard", async () => {
    const { pyRange } = await import("./runtime.js");
    assert.throws(() => pyRange(10n ** 100n), (e) => e.name === "OverflowError");
    assert.deepEqual([...pyRange(3n)], [0n, 1n, 2n]); // small bigint range materializes
});

test("R5 pyRange: near-2**53 Number ranges terminate (no non-progress hang)", async () => {
    const { pyRange } = await import("./runtime.js");
    const r = pyRange(9007199254740992, 9007199254740994); // 2**53 .. 2**53+2
    assert.equal(r.length, 2);
});

test("R7 pyRange: huge finite Number bounds do not false-OverflowError", async () => {
    const { pyRange } = await import("./runtime.js");
    const r = pyRange(Math.trunc(-1e308), Math.trunc(1e308), Math.trunc(1e308));
    assert.equal(r.length, 2); // stop-start overflows to Infinity in Number, not in BigInt
});

test("R8 pyGetItem: tuple/dict index type names are correct", async () => {
    const { pyGetItem } = await import("./runtime.js");
    const tup = [1]; tup.__pytuple__ = true;
    assert.throws(() => pyGetItem(tup, null),
        (e) => e.name === "TypeError" && /tuple indices must be integers or slices, not NoneType/.test(e.message));
    assert.throws(() => pyGetItem([1], {}),
        (e) => e.name === "TypeError" && /list indices must be integers or slices, not dict/.test(e.message));
});

test("R2 __pyRangeIter: shared lazy iterator — same guards, bool/bigint/2**53-safe", async () => {
    const { __pyRangeIter } = await import("./runtime.js");
    const take = (g, k) => { const a = []; for (const x of g) { a.push(x); if (a.length >= k) break; } return a; };
    assert.throws(() => [...__pyRangeIter(1, 0, 0)], (e) => e.name === "ValueError"); // zero step
    assert.throws(() => [...__pyRangeIter(0, Infinity, 1)], (e) => e.name === "TypeError"); // non-finite
    assert.throws(() => [...__pyRangeIter(0, "5", 1)], (e) => e.name === "TypeError"); // non-number
    assert.throws(() => [...__pyRangeIter(0, 2, 0.5)], (e) => e.name === "TypeError"); // float arg
    assert.deepEqual([...__pyRangeIter(true)], [0]); // bool normalized
    // near-2**53: values must be CORRECT (not just count) — promoted to BigInt
    // so 2**53+1 is exact instead of a duplicate 2**53.
    assert.deepEqual([...__pyRangeIter(9007199254740992, 9007199254740994)].map(String),
        ["9007199254740992", "9007199254740993"]);
    // small ranges stay Number-typed
    assert.deepEqual([...__pyRangeIter(3)], [0, 1, 2]);
    // bigint bounds: no Number/BigInt mix crash
    assert.deepEqual([...__pyRangeIter(9007199254740992n, 9007199254740994n)].map(String),
        ["9007199254740992", "9007199254740993"]);
    // lazy: a 10**100 range yields without materializing
    assert.deepEqual(take(__pyRangeIter(0n, 10n ** 100n, 1n), 3).map(String), ["0", "1", "2"]);
});

test("pyRange guards do not regress ordinary ranges (post round-2)", async () => {
    const { pyRange } = await import("./runtime.js");
    assert.deepEqual([...pyRange(5)], [0, 1, 2, 3, 4]);
    assert.deepEqual([...pyRange(2, 10, 2)], [2, 4, 6, 8]);
    assert.deepEqual([...pyRange(10, 0, -1)], [10, 9, 8, 7, 6, 5, 4, 3, 2, 1]);
    assert.deepEqual([...pyRange(0, -5)], []);
    assert.throws(() => pyRange(0, 10, 0), (e) => e.name === "ValueError");
    assert.throws(() => pyRange(Infinity), (e) => e.name === "TypeError");
});

// ── Round-4 delta fixes ────────────────────────────────────────────────────
test("delta: no plain-dict op coerces a non-str key more than once (A.11 K1 r3: never)", async () => {
    const { pyDictGet, pyDictSetdefault, pyPop, pyContains } = await import("./runtime.js");
    const { __pyDictWrite } = await import("./runtime.js");
    // A Symbol.toPrimitive key that changes value across coercions would make a
    // probe and an access disagree if any op coerced twice.
    const makeKey = () => {
        let c = 0;
        const k = { [Symbol.toPrimitive]() { c++; return "kk"; } };
        return { k, count: () => c };
    };
    // A.11 K1 r3 (B-r2-4): THE plain-dict key authority (__pyPlainKey) never
    // coerces -- a non-str key is ABSENT on every read (the default / False)
    // and refused on the write (setdefault's insert) -- so the coerce-once
    // invariant holds with ZERO coercions, and a key whose string form names a
    // present slot ("kk") never reaches it.
    const refusedW = (fn) => assert.throws(fn, (e) => e.name === "NotImplementedError");
    for (const [name, op] of [
        ["pyDictGet", (o, k) => assert.equal(pyDictGet(o, k, null), null)],
        ["pyDictSetdefault", (o, k) => refusedW(() => pyDictSetdefault(o, k, 1))],
        ["pyPop", (o, k) => assert.equal(pyPop(o, k, null), null)],
        ["pyContains", (o, k) => assert.equal(pyContains(o, k), false)],
    ]) {
        const key = makeKey();
        const o = { kk: 5 };
        op(o, key.k);
        assert.equal(key.count(), 0, `${name} must not coerce a non-str key (got ${key.count()})`);
        assert.deepEqual(o, { kk: 5 }, `${name} must leave the dict untouched`);
    }
    // A.11 K1 (r1): the WRITE primitive refuses a non-str key before coercing it.
    const key = makeKey();
    assert.throws(() => __pyDictWrite({}, key.k, 1), (e) => e.name === "NotImplementedError");
    assert.equal(key.count(), 0, "__pyDictWrite must not coerce a refused key");
});

test("delta: setdefault with a re-coercing __proto__ key cannot pollute", async () => {
    const { pyDictSetdefault } = await import("./runtime.js");
    let n = 0;
    const k = { [Symbol.toPrimitive]() { return ++n === 1 ? "safe" : "__proto__"; } };
    const d = {};
    // A.11 K1 r3: a non-str key is refused by THE write primitive (no
    // coercion at all), so nothing is stored and nothing can be polluted.
    assert.throws(() => pyDictSetdefault(d, k, 7), (e) => e.name === "NotImplementedError");
    assert.equal(d.isAdmin, undefined, "prototype must not be reparented");
    assert.equal(n, 0, "the refused key is never coerced");
    assert.ok(!Object.prototype.hasOwnProperty.call(d, "safe"), "nothing stored under a coerced key");
    assert.ok(!Object.prototype.hasOwnProperty.call(d, "__proto__"), "no __proto__ key");
});

test("delta: tuple OUT-OF-RANGE message says 'tuple', not 'list'", async () => {
    const { pyGetItem } = await import("./runtime.js");
    const t = [10, 20, 30]; Object.defineProperty(t, "__pytuple__", { value: true });
    assert.throws(() => pyGetItem(t, 5),
        (e) => e.name === "IndexError" && e.message === "tuple index out of range");
    assert.throws(() => pyGetItem(t, 9007199254740992n), // huge bigint index
        (e) => e.name === "IndexError" && e.message === "tuple index out of range");
    // list still says "list"
    assert.throws(() => pyGetItem([1], 5),
        (e) => e.name === "IndexError" && e.message === "list index out of range");
});

test("delta: pyRange yields exact BigInt beyond 2**53 (no duplicates)", async () => {
    const { pyRange } = await import("./runtime.js");
    assert.deepEqual([...pyRange(9007199254740992, 9007199254740994)].map(String),
        ["9007199254740992", "9007199254740993"]);
    assert.deepEqual([...pyRange(3)], [0, 1, 2]); // small stays Number
});

// ── delta4 fixes ────────────────────────────────────────────────────────────
// 1) coerce-once invariant on ALL subscript paths (read/delete, not just
//    write); 2) Symbol keys preserved through __pyPropKey and dict
//    merge/update; 3) range BigInt promotion decided by INTERMEDIATE
//    arithmetic, not just endpoints.
import {
    pyGetItem as d4GetItem,
    pyDelItem as d4DelItem,
    pyDictMerge as d4DictMerge,
    pyUpdate as d4Update,
    __pyPropKey as d4PropKey,
    pyRange as d4Range,
    __pyRangeIter as d4RangeIter,
} from "./runtime.js";

/** A key whose Symbol.toPrimitive yields DIFFERENT values per coercion. */
function evilKey(first, rest) {
    let calls = 0;
    return { [Symbol.toPrimitive]() { return calls++ === 0 ? first : rest; } };
}

test("delta4: pyGetItem never coerces a non-str key (read cannot hit ANY slot; A.11 K1 r3)", () => {
    const obj = { safe: 7, other: 9 };
    assert.throws(() => d4GetItem(obj, evilKey("safe", "other")), (e) => e.name === "KeyError");
    assert.equal(d4GetItem(obj, "safe"), 7);
});

test("delta4: pyGetItem KeyError decided on the SAME coercion as the read", () => {
    // First coercion names a MISSING key: must throw KeyError, never return
    // the value of the second coercion's key.
    const obj = { present: 1 };
    assert.throws(() => d4GetItem(obj, evilKey("missing", "present")), (e) => e.name === "KeyError");
});

test("delta4: pyDelItem coerces the key exactly once (delete cannot remove the wrong key)", () => {
    // A.11 K1 r3: a non-str key is absent -- KeyError, nothing removed.
    const obj = { safe: 7, other: 9 };
    assert.throws(() => d4DelItem(obj, evilKey("safe", "other")), (e) => e.name === "KeyError");
    assert.deepEqual(Object.keys(obj), ["safe", "other"]);
    d4DelItem(obj, "safe");
    assert.deepEqual(Object.keys(obj), ["other"]);
});

test("delta4: __pyPropKey passes a Symbol.toPrimitive->Symbol through (native ToPropertyKey), not throw", () => {
    const s = Symbol("k");
    const key = { [Symbol.toPrimitive]() { return s; } };
    assert.equal(d4PropKey(key), s);
    // A.11 K1 r3: __pyPropKey is the PyDict -> JS sink coercion only; a plain
    // dict's READ never coerces a Python key -- the object key is absent, the
    // genuine Symbol key is found.
    const obj = { [s]: 42 };
    assert.throws(() => d4GetItem(obj, key), (e) => e.name === "KeyError");
    assert.equal(d4GetItem(obj, s), 42);
});

test("delta4: pyDictMerge preserves Symbol-keyed entries (Reflect-own-keys walk)", () => {
    const s = Symbol("sym");
    const merged = d4DictMerge({ a: 1 }, { [s]: 7 });
    assert.equal(merged[s], 7);
    assert.equal(merged.a, 1);
});

test("delta4: pyUpdate preserves Symbol-keyed entries on plain and Map receivers", () => {
    const s = Symbol("sym");
    const plain = { a: 1 };
    d4Update(plain, { [s]: 7 });
    assert.equal(plain[s], 7);
    const m = new Map();
    d4Update(m, { [s]: 8 });
    assert.equal(m.get(s), 8);
});

test("delta4: range with SAFE endpoints but UNSAFE interior arithmetic yields exact values", () => {
    // start/stop/last are all within ±(2**53-1), but the Number loop's
    // intermediate i*step reaches ~1.8e16 — endpoint-only promotion produced
    // 4th value 1 (should be 2) and 6th value ...665 (should be ...664).
    const start = -9007199254740991, stop = 9007199254740991, step = 3002399751580331;
    const xs = d4Range(start, stop, step);
    // exact expectations (BigInt-promoted because the span exceeds 2**53-1):
    assert.equal(BigInt(xs[3]), 2n);
    assert.equal(BigInt(xs[5]), 6004799503160664n);
    // lazy iterator agrees with the materializing pyRange
    const it = d4RangeIter(start, stop, step);
    const lazy = [];
    for (const v of it) lazy.push(v);
    assert.deepEqual(lazy.map(BigInt), xs.map(BigInt));
});

test("delta4: safe-span ranges still take the Number fast path", () => {
    const xs = d4Range(0, 5, 1);
    assert.deepEqual([...xs], [0, 1, 2, 3, 4]); // elements (the range brand is a symbol)
    assert.ok(xs.every((v) => typeof v === "number"));
    // endpoints near the safe boundary with a TINY span stay Numbers too
    const near = d4Range(9007199254740980, 9007199254740991, 3);
    assert.ok(near.every((v) => typeof v === "number"));
    assert.deepEqual([...near], [9007199254740980, 9007199254740983, 9007199254740986, 9007199254740989]);
});

// ── delta4 round-6: Symbol keys uniform across ALL dict ops ────────────────
// Round 5 fixed merge/update only; a Symbol-keyed entry (raw-JS interop —
// Python itself cannot create one) then survived the merge but was invisible
// to len/keys/values/items/bool/eq/popitem/clear/iteration/repr/dict().
// One owned-keys helper (__pyOwnKeys) is now used by every plain-object
// dict op, so the ops agree with each other.
import {
    pyLen as r6Len,
    pyDict as r6Dict,
    PyDict as R6PyDict,
    pyDictKeys as r6Keys,
    pyDictValues as r6Values,
    pyDictItems as r6Items,
    pyDictPopitem as r6Popitem,
    pyClear as r6Clear,
    pySeq as r6Seq,
    pyForIter as r6ForIter,
} from "./runtime.js";
import { pyEq as r6Eq, pyRepr as r6Repr } from "../../../runtime/src/operators.js";
import { pyBool as r6Bool } from "../../../runtime/src/types.js";

test("r6: len/bool/keys/values/items see Symbol-keyed entries", () => {
    const sym = Symbol("s");
    const d = { a: 1, [sym]: 2 };
    assert.equal(r6Len(d), 2);
    assert.equal(r6Bool({ [sym]: 1 }), true);
    assert.deepEqual([...r6Keys(d)], ["a", sym]); // spread: the view brand (P1, own symbol) is not an element
    assert.deepEqual([...r6Values(d)], [1, 2]);
    const items = r6Items(d);
    assert.deepEqual(items.map((p) => p[0]), ["a", sym]);
    assert.deepEqual(items.map((p) => p[1]), [1, 2]);
});

test("r6: iteration (pySeq/pyForIter) yields Symbol keys too", () => {
    const sym = Symbol("s");
    const d = { a: 1, [sym]: 2 };
    assert.deepEqual(r6Seq(d), ["a", sym]);
    assert.deepEqual([...r6ForIter(d)], ["a", sym]);
});

test("r6: pyEq distinguishes and matches Symbol-keyed entries", () => {
    const sym = Symbol("s");
    assert.equal(r6Eq({ a: 1, [sym]: 2 }, { a: 1, [sym]: 2 }), true);
    assert.equal(r6Eq({ a: 1, [sym]: 2 }, { a: 1 }), false);
    assert.equal(r6Eq({ a: 1 }, { a: 1, [sym]: 2 }), false);
    const other = Symbol("s"); // same description, DIFFERENT key
    assert.equal(r6Eq({ [sym]: 2 }, { [other]: 2 }), false);
});

test("r6: popitem pops a Symbol-keyed last entry; clear removes Symbol entries", () => {
    const sym = Symbol("s");
    const d = { a: 1, [sym]: 2 };
    const [k, v] = r6Popitem(d);
    assert.equal(k, sym);
    assert.equal(v, 2);
    const d2 = { a: 1, [sym]: 2 };
    r6Clear(d2);
    assert.equal(r6Len(d2), 0);
    assert.equal(d2[sym], undefined);
});

test("r6: dict()/PyDict conversion keeps Symbol entries; repr shows them", () => {
    const sym = Symbol("s");
    const src = { a: 1, [sym]: 2 };
    const viaFactory = r6Dict(src);
    // plain-object source with only string+symbol keys stays/converts with
    // both entries present, whichever backing shape the factory picks
    assert.equal(r6Len(viaFactory), 2);
    const viaCtor = new R6PyDict(src);
    assert.equal(viaCtor.size, 2);
    assert.equal(viaCtor.get(sym), 2);
    assert.ok(r6Repr(src).includes("Symbol(s): 2"));
});

// ── delta4 round-7: ** spread mapping keys must be strings ─────────────────
// CPython: f(**{1: 2}) / dict(**m) with a non-string key raises
// TypeError('keywords must be strings'). A plain-object spread silently
// DROPPED Symbol keys; a Map-backed spread let non-string keys flow into
// parameter binding with a wrong error.
import { __pyKwArgs as r7KwArgs, pyDict as r7DictF, PyDict as R7PyDict } from "./runtime.js";

test("r7: **spread with a Symbol key raises TypeError (was: silent drop)", () => {
    const sym = Symbol("s");
    const target = (...a) => a;
    target.__pyparams__ = ["a"];
    assert.throws(() => r7KwArgs(target, [], { a: 1, [sym]: 2 }),
        (e) => e.name === "TypeError" && /keywords must be strings/.test(e.message));
});

test("r7: **spread of a Map-backed dict with a non-string key raises TypeError", () => {
    const target = (...a) => a;
    target.__pyparams__ = ["a"];
    const m = new R7PyDict();
    m.set(1, "x");
    assert.throws(() => r7KwArgs(target, [], m),
        (e) => e.name === "TypeError" && /keywords must be strings/.test(e.message));
    // string-keyed mapping still binds fine
    const ok = new R7PyDict();
    ok.set("a", 7);
    assert.deepEqual(r7KwArgs(target, [], ok), [7]);
});

test("r7: dict(**m) with a Symbol key raises TypeError; string kwargs still work", () => {
    const sym = Symbol("s");
    // (an absent positional is `undefined`; `null` is Python None, which `dict(None, a=1)` refuses first:
    // Objects/dictobject.c dict_update_arg -> PyObject_GetIter, sweep18b A16)
    assert.throws(() => r7DictF(undefined, { a: 1, [sym]: 2 }),
        (e) => e.name === "TypeError" && /keywords must be strings/.test(e.message));
    assert.throws(() => r7DictF(null, { a: 1 }),
        (e) => e.name === "TypeError" && /'NoneType' object is not iterable/.test(e.message));
    const d = r7DictF(undefined, { a: 1 });
    assert.equal(d.a ?? d.get?.("a"), 1);
});

// ── public #3: format / slice / ascii / vars builtins ───────────────────────

test("pyFormat: spec routes through the f-string engine", async () => {
    const { pyFormat } = await import("./runtime.js");
    assert.equal(pyFormat(3.14159, ".2f"), "3.14");
    assert.equal(pyFormat(255, "#06x"), "0x00ff");
    assert.equal(pyFormat("hi", ">4"), "  hi");
});

test("pyFormat: no/empty spec is str(); non-str spec raises TypeError", async () => {
    const { pyFormat } = await import("./runtime.js");
    assert.equal(pyFormat(42), "42");
    assert.equal(pyFormat(true, ""), "True");
    assert.equal(pyFormat(null), "None");
    assert.throws(() => pyFormat(1, 2), (e) => e.__name__ === "TypeError" || e.name === "TypeError" || /must be str/.test(e.message));
});

test("pySliceOf: CPython arg forms + pyGetItem dispatch", async () => {
    const { pySliceOf, pyGetItem } = await import("./runtime.js");
    assert.deepEqual(pyGetItem([1, 2, 3, 4], pySliceOf(1, 3)), [2, 3]);
    assert.equal(pyGetItem("hello", pySliceOf(3)), "hel");
    assert.deepEqual(pyGetItem([1, 2, 3, 4, 5], pySliceOf(null, null, -2)), [5, 3, 1]);
    const s = pySliceOf(1, 3);
    assert.equal(s.start, 1);
    assert.equal(s.stop, 3);
    assert.equal(s.step, null);
    assert.throws(() => pySliceOf(), /slice expected at least 1 argument/);
    assert.throws(() => pySliceOf(1, 2, 3, 4), /at most 3 arguments/);
});

test("pyGetItem: slice key on a dict is a HASHABLE key (CPython >= 3.12) — KeyError when absent", async () => {
    // A.11 R11: slices became hashable in CPython 3.12 (`{}[:]` → KeyError
    // slice(None, None, None); `d[:] = {}` stores under the slice). The pinned
    // oracle is 3.14, so the pre-3.12 `unhashable type: 'slice'` pin is retired.
    const { pySliceOf, pyGetItem } = await import("./runtime.js");
    assert.throws(() => pyGetItem({ a: 1 }, pySliceOf(1, 3)), (e) => e.name === "KeyError");
});

test("B6: slice keys hash by (start, stop, step) VALUE in dicts and sets (3.12+)", async () => {
    // A.11 batch-2 r1 B6: `d[1:2] = 5; d[1:2] = 6` is ONE key (CPython len 1,
    // d[1:2] == 6); identity-keyed slices gave len 2 and a KeyError on read.
    const { PyDict, PySet, pySliceOf, pySetSlice, pySlice, pyLen } = await import("./runtime.js");
    const d = new PyDict();
    pySetSlice(d, 1, 2, null, 5);
    pySetSlice(d, 1, 2, null, 6);
    assert.equal(pyLen(d), 1);
    assert.equal(pySlice(d, 1, 2, null), 6);
    assert.equal([...d.keys()][0].__pyslice__, true); // keys() hands back the slice object
    const s = new PySet([pySliceOf(1, 2), pySliceOf(1, 2), pySliceOf(3, 4)]);
    assert.equal(s.size, 2);
    assert.equal(s.has(pySliceOf(1, 2, null)), true);
    assert.throws(() => d.set(pySliceOf([1], 2), 0), (e) => e.name === "TypeError" && /unhashable type: 'list'/.test(e.message));
});

test("B1: __pyExcIsBaseOnly — the `except Exception` predicate", async () => {
    const { __pyExcIsBaseOnly, GeneratorExit, BaseException, Exception, KeyError, StopIteration } = await import("./runtime.js");
    class MyExit extends BaseException { }
    assert.equal(__pyExcIsBaseOnly(new GeneratorExit()), true);
    assert.equal(__pyExcIsBaseOnly(new MyExit()), true);
    assert.equal(__pyExcIsBaseOnly(new Exception("x")), false);
    assert.equal(__pyExcIsBaseOnly(new KeyError("k")), false);
    assert.equal(__pyExcIsBaseOnly(new StopIteration()), false);
    assert.equal(__pyExcIsBaseOnly(new TypeError("native")), false); // native JS errors are Exceptions
    assert.equal(__pyExcIsBaseOnly(Object.assign(new Error("tagged"), { name: "GeneratorExit" })), true); // inline name-tagged shape
    assert.equal(__pyExcIsBaseOnly(Object.assign(new Error("tagged"), { name: "KeyError" })), false);
});

test("B2/S2: __pyYieldFrom resolves the delegate through the iteration protocol, never a user `.next`", async () => {
    const { __pyYieldFrom } = await import("./runtime.js");
    const { __pyClass, PyObject } = await import("../../../runtime/src/classes.js"); // the compiled-class model (no shim here)
    class Queue extends PyObject {
        __init__(ids) { this.ids = ids; }
        __iter__() { return this.ids[Symbol.iterator](); }
        next() { return "user-next"; }
    }
    __pyClass(Queue, [PyObject]);
    const q = new Queue(); q.__init__([1, 2, 3]);
    function* deleg(x) { return yield* __pyYieldFrom(x); }
    assert.deepEqual([...deleg(q)], [1, 2, 3]);
    assert.deepEqual([...deleg([4, 5])], [4, 5]); // S2 native fast path
    assert.deepEqual([...deleg("ab")], ["a", "b"]);
    const g = deleg([1, 2]); g.next();
    assert.throws(() => g.next(7), (e) => e.name === "AttributeError" && /'list_iterator' object has no attribute 'send'/.test(e.message));
});

test("B3: __pyBytesDecode keeps every U+FEFF under utf-8; utf-8-sig strips exactly one leading BOM", async () => {
    const { __pyBytesDecode, pyBytesOf } = await import("./operators.js");
    const { pyStrEncode } = await import("./runtime.js");
    const bom = [0xef, 0xbb, 0xbf];
    assert.equal(__pyBytesDecode(pyBytesOf([0x78, ...bom, 0x79]), "utf-8"), "x﻿y");
    assert.equal(__pyBytesDecode(pyBytesOf([...bom, 0x78]), "utf-8"), "﻿x");
    assert.equal(__pyBytesDecode(pyBytesOf([...bom, 0x78, ...bom, 0x79]), "utf-8-sig"), "x﻿y");
    assert.equal(__pyBytesDecode(pyBytesOf([0x78]), "utf_8_sig"), "x");
    assert.throws(() => __pyBytesDecode(pyBytesOf([0x78]), "utf8-sig"), (e) => e.name === "LookupError");
    assert.deepEqual([...pyStrEncode("a﻿b", "utf-8-sig")], [...bom, 0x61, ...bom, 0x62]);
});

test("pyAscii: repr with non-ASCII escaped (CPython forms)", async () => {
    const { pyAscii } = await import("./runtime.js");
    assert.equal(pyAscii("café"), String.raw`'caf\xe9'`);
    assert.equal(pyAscii("héllo — 𝄞"), String.raw`'h\xe9llo \u` + String.raw`2014 \U0001d11e'`);
    assert.equal(pyAscii([1, "ü"]), String.raw`[1, '\xfc']`);
    assert.equal(pyAscii(42), "42");
});

test("pyVars: instance __dict__; non-instances raise TypeError", async () => {
    const { pyVars } = await import("./runtime.js");
    class P {}
    const p = new P();
    p.x = 1;
    p.y = "a";
    assert.deepEqual(pyVars(p), { x: 1, y: "a" });
    for (const bad of [{}, [1], 5, "s", null, new Map(), new Set()]) {
        assert.throws(() => pyVars(bad), /vars\(\) argument must have __dict__/);
    }
});

// WF-1: __pyEffect makes a use_effect callback's return safe as a React
// cleanup. React invokes a non-undefined, non-function return → crash; the
// wrapper coerces null/None/any-non-function to undefined and passes a real
// cleanup function through untouched.
test("__pyEffect coerces null/None return to undefined", () => {
    assert.equal(__pyEffect(() => null)(), undefined);
    assert.equal(__pyEffect(() => undefined)(), undefined);
    assert.equal(__pyEffect(() => {})(), undefined);
});

test("__pyEffect coerces non-function return to undefined", () => {
    assert.equal(__pyEffect(() => 5)(), undefined);
    assert.equal(__pyEffect(() => "x")(), undefined);
    assert.equal(__pyEffect(() => ({}))(), undefined);
});

test("__pyEffect passes a real cleanup function through and keeps it callable", () => {
    let ran = false;
    const cleanup = __pyEffect(() => () => { ran = true; })();
    assert.equal(typeof cleanup, "function");
    cleanup();
    assert.equal(ran, true);
});

// The creation stamp is written once (CPython `_PyObject_Init`): `own()` of a value that already carries the stamp
// (a PyDict stamped by its constructor, a class object stamped by `__pyClassOpen`, a keyword carrier) adds nothing
// and throws nothing. A second private-field add would throw a TypeError that `own()` caught, ~3 us per call. The
// count is every exception thrown while the operations run, caught ones included (the inspector's pause on all
// exceptions), in a child process per runtime so the control can install a different stamp before the runtime loads.
// The operations are the code the compiler emits for `{**a}`, `dict(src)`, `dict(src, q=1)`, keyword calls into
// `*, c` and `**kw`, tuple builds and a class statement.
const OWN_STAMPED_CHILD = String.raw`
import { Session } from "node:inspector";
import { readFileSync } from "node:fs";
const [rtUrl, oldOwn] = JSON.parse(process.argv[1]);
if (oldOwn) { // the control: the stamp block of this runtime, with own() as the line given
    const src = readFileSync(new URL("./runtime.js", rtUrl), "utf8");
    // the block is the stamp's maker, an arrow function the install calls once
    const block = src.match(/\(\) => \{ \/\/ <pyths-made-stamp>[\s\S]*?\}\); \/\/ <\/pyths-made-stamp>/)[0];
    const own = block.match(/ {8}own\(o\) \{[^\n]*\n/)[0];
    globalThis[Symbol.for("pyths.made.stamp")] = (0, eval)("(" + block.replace(own, oldOwn + "\n").replace(/\); \/\/ <\/pyths-made-stamp>$/, "") + ")()");
}
const R = await import(rtUrl); // the package entry the compiled module imports
const f = function f(a, b = 1, ...$pykwrest) {
    const $kw = R.__pyTakeKwArity($pykwrest, "f", ["a", "b"], 1, 2, arguments.length, false);
    R.__pyNoExtraKw($kw, "f", ["c"]);
    return R.pyAdd(R.pyAdd(a, b), R.__pyKwPop($kw, "c", "f", 2));
};
R.__pyOwnMade(f).__pyparams__ = ["a", "b"]; f.__pykw__ = true; f.__pyndef__ = 1; f.__pykwonly__ = ["c"];
const h = function h(x, ...$pykwrest) { return R.pyAdd(x, R.pyLen(R.__pyTakeKwArity($pykwrest, "h", ["x"], 1, 1, arguments.length, false))); };
R.__pyOwnMade(h).__pyparams__ = ["x"]; h.__pykw__ = true; h.__pykwvar__ = true;
const a = new R.PyDict([["x", 1], [2, "y"]]);
const ops = {
    "{**a}": () => R.pyDictMerge(a, R.__pyNewMadeD({ z: 3 })),
    "dict(src)": () => R.pyDict(a),
    "dict(src, q=1)": () => R.pyDict(a, R.__pyMarkKw({ q: 1 })),
    "f(i, c=3)": () => R.__pyCallKw(f, [1], { c: 3 }),
    "h(i, b=2, c=3) into **kw": () => R.__pyCallKw(h, [1], { b: 2, c: 3 }),
    "tuple([s, 1])": () => R.pyTupleOf(R.__pyNewMadeL([5, 1])),
    "(1, len(a))": () => R.pyTuple(1, R.pyLen(a)),
    "class K: pass": () => {
        const K = { K: class extends R.PyObject {} }.K;
        R.__pyClassOpen(K, []);
        R.__pyOwnMade(K).__name__ = "K";
        K.__qualname__ = "K";
        R.__pyClassClose(K);
        return K;
    },
};
for (const op of Object.values(ops)) op(); // first calls (lazy initialisation) are not counted
const s = new Session();
s.connect();
let n = 0;
s.on("Debugger.paused", () => { n++; s.post("Debugger.resume"); });
s.post("Debugger.enable");
const out = {};
for (const [name, op] of Object.entries(ops)) {
    n = 0;
    s.post("Debugger.setPauseOnExceptions", { state: "all" });
    for (let i = 0; i < 10; i++) op();
    s.post("Debugger.setPauseOnExceptions", { state: "none" });
    out[name] = n;
}
console.log(JSON.stringify(out));
`;
const OWN_MAIN_LINE = "        own(o) { try { if (Array.isArray(o)) new A(o); else new S(o); } catch { } return o; },";
function ownStampedThrows(oldOwn) {
    const rtUrl = new URL("../../../runtime/src/index.js", import.meta.url).href;
    const r = spawnSyncOwn(process.execPath, ["--input-type=module", "-e", OWN_STAMPED_CHILD, JSON.stringify([rtUrl, oldOwn])],
        { encoding: "utf8" });
    assert.equal(r.status, 0, r.stderr);
    return JSON.parse(r.stdout.trim().split("\n").pop());
}

test("own() of a value stamped already throws nothing: {**a}, dict(src), keyword calls, tuples, class creation", () => {
    const counts = ownStampedThrows(null);
    assert.equal(Object.keys(counts).length, 8);
    for (const [op, n] of Object.entries(counts)) assert.equal(n, 0, `${op}: ${n} exceptions thrown in 10 calls`);
});

test("own() stamped-value count (control): own() writing without the brand test throws on the stamped paths", () => {
    const counts = ownStampedThrows(OWN_MAIN_LINE);
    for (const op of ["{**a}", "dict(src)", "f(i, c=3)", "h(i, b=2, c=3) into **kw", "class K: pass"]) {
        assert.ok(counts[op] >= 10, `${op}: ${counts[op]} exceptions; the control must see one per call at least`);
    }
});

// `hasattr` / `getattr` with a default (Objects/object.c PyObject_GetOptionalAttr): a missing attribute is answered
// without creating the AttributeError the lookup would discard. Every runtime AttributeError reads its class's
// `__name__` once when it is constructed, so a counting accessor there counts the constructions.
test("hasattr / getattr with a default construct no AttributeError for a miss", async () => {
    const R = await import("../../../runtime/src/index.js");
    const P = { P: class extends R.PyObject { __init__() { this.a = 1; } } }.P;
    R.__pyClassOpen(P, []);
    R.__pyOwnMade(P).__name__ = "P";
    R.__pyClassClose(P);
    const receivers = [new P(), R.__pyNewMadeL([1]), "s", 5, null, P];
    const own = Object.getOwnPropertyDescriptor(R.AttributeError, "__name__");
    let built = 0;
    Object.defineProperty(R.AttributeError, "__name__", {
        configurable: true, get() { built++; return own.value; },
    });
    try {
        for (const o of receivers) {
            for (let i = 0; i < 100; i++) {
                assert.equal(R.pyHasattr(o, "no_such_name"), false);
                assert.equal(R.pyGetattr(o, "no_such_name", 7), 7);
            }
        }
        const missesBuilt = built;
        // the counter sees a construction (the control: the same probe without a default raises one)
        assert.throws(() => R.pyGetattr(receivers[0], "no_such_name"), R.AttributeError);
        assert.equal(built > missesBuilt, true);
        assert.equal(missesBuilt, 0);
    } finally {
        Object.defineProperty(R.AttributeError, "__name__", own);
    }
});

// ---- the ownership authority's memory of unstamped objects (`__pyMade`, the stamp block's `unseen` set) ----
import { __pyMade as __made, pyGetItem as __getItem } from "./runtime.js";
import { __lincRegisterModule as __regModule } from "../../../runtime/src/linc_table.js";
import { spawnSync as __spawn } from "node:child_process";

// Every writer that can stamp a value code has already seen: the authority answered "not made" before the stamp
// (twice, so the answer came from its memory the second time) and answers "made" from then on.
test("hostread1: a value stamped after the authority saw it answers made (own, inst, mark, module registry)", () => {
    const ST = globalThis[Symbol.for("pyths.made.stamp")];
    class Host { constructor() { this.a = 1; } }
    const values = () => [
        ["plain object", { a: 1 }], ["array", [1, 2]], ["null-prototype object", Object.create(null)],
        ["frozen object", Object.freeze({ a: 1 })], ["Proxy", new Proxy({ a: 1 }, {})], ["host class instance", new Host()],
    ];
    const writers = {
        own: (o) => ST.own(o),
        inst: (o) => ST.inst(o),
        mark: (o) => ST.mark(o),
        "module registry": (o) => __regModule(o, "hostread1_probe", {}),
    };
    for (const [w, stamp] of Object.entries(writers)) {
        for (const [name, o] of values()) {
            if (w === "inst" && Array.isArray(o)) continue; // (the instance family is never written on an array)
            assert.equal(__made(o), false, `${w} / ${name}: before`);
            assert.equal(__made(o), false, `${w} / ${name}: before, asked again`);
            stamp(o);
            // (`mark` writes the object family's brand, which an array's arm does not read: "not made", as on main)
            assert.equal(__made(o), !(w === "mark" && Array.isArray(o)), `${w} / ${name}: after the stamp`);
        }
    }
    // the same writers on an object the set remembers and the slot does not (asked about among others until sampled)
    for (const [w, stamp] of Object.entries(writers)) {
        for (const [name, o] of values()) {
            if (w === "inst" && Array.isArray(o)) continue;
            for (let k = 0; k < 200 && !ST.unseen.has(o); k++) { __made(o); __made({ other: k }); }
            assert.equal(ST.unseen.has(o), true, `${w} / ${name}: sampled into the set`);
            __made({ last: 1 });
            assert.notEqual(ST.memo.last, o, `${w} / ${name}: not the remembered object`);
            assert.equal(__made(o), false, `${w} / ${name}: before, from the set`);
            __made({ last: 2 });
            stamp(o);
            assert.equal(__made(o), !(w === "mark" && Array.isArray(o)), `${w} / ${name}: after the stamp (set)`);
        }
    }
    // and on the remembered object itself (asked about last)
    for (const [w, stamp] of Object.entries(writers)) {
        for (const [name, o] of values()) {
            if (w === "inst" && Array.isArray(o)) continue;
            assert.equal(__made(o), false);
            assert.equal(ST.memo.last, o, `${w} / ${name}: remembered`);
            stamp(o);
            assert.equal(__made(o), !(w === "mark" && Array.isArray(o)), `${w} / ${name}: after the stamp (remembered)`);
        }
    }
    // the spare set: a Proxy of an array marked once carries the object brand, which the array arm does not read
    // (main answers "not made"); marked again, the second write throws and the spare set records it
    const p = new Proxy([1], {});
    assert.equal(__made(p), false);
    ST.mark(p);
    assert.equal(__made(p), false, "spare row: after the first mark, as main");
    ST.mark(p);
    assert.equal(__made(p), true, "spare row: after the second mark");
});

// The count of brand checks the authority runs: a counting stamp block is installed before the runtime loads (the
// runtime takes the block already on `globalThis`), and each read path asks about the same host objects again: the
// same object asked again runs none; objects re-read pass after pass run none once the passes have sampled them into
// the set; fresh objects read once go into the set at about one in eight (no insertion paid on every first sight).
// Two object kinds: a null-prototype object is read through the authority (the counts below); an object of prototype
// Object.prototype whose `constructor` is Object is answered by pyGetItem's plain-object arm, whose answer does not
// depend on the stamp (a stamped and an unstamped one read the same), so it asks the authority nothing.
for (const [kind, mk, want] of [
    ["null prototype", "Object.assign(Object.create(null), { price: p })", { same: 0, alternating: 0, "1000 distinct": 0, "fresh read twice": 1000, "fresh sampled": true }],
    ["Object.prototype", "({ price: p })", { same: 0, alternating: 0, "1000 distinct": 0, "fresh read twice": 0, "fresh sampled": false }],
]) test(`hostread1: a host object read again runs no brand check after its first read (${kind})`, () => {
    const src = `
        import { readFileSync } from "node:fs";
        const t = readFileSync(new URL("../../../runtime/src/refused.js", import.meta.url), "utf8");
        const tag = "pyths-made" + "-stamp"; // (spelled apart: this file carries no stamp block)
        const i = t.indexOf("() => { // <" + tag + ">"), j = t.indexOf("}); // </" + tag + ">"); // the stamp's maker
        const real = new Function("return (" + t.slice(i, j) + "})()")();
        let n = 0;
        globalThis[Symbol.for("pyths.made.stamp")] = Object.freeze({ ...real, has: (o) => { n++; return real.has(o); } });
        const R = await import(new URL("./runtime.js", import.meta.url).href);
        const mk = (p) => ${mk};
        const one = mk(1), two = mk(2), many = Array.from({ length: 1000 }, (_, k) => mk(k));
        const out = {};
        for (const [row, seq] of [["same", [one, one, one, one]], ["alternating", [one, two, one, two]], ["1000 distinct", many]]) {
            for (let r = 0; r < 150; r++) for (const o of seq) R.pyGetItem(o, "price");
            n = 0;
            for (let r = 0; r < 3; r++) for (const o of seq) R.pyGetItem(o, "price");
            out[row] = n;
        }
        // fresh objects read twice in a row: the second read is answered by the remembered object (no brand check)
        const pairs = Array.from({ length: 1000 }, (_, k) => mk(k));
        R.pyGetItem(mk(-1), "price");
        n = 0;
        for (const o of pairs) { R.pyGetItem(o, "price"); R.pyGetItem(o, "price"); }
        out["fresh read twice"] = n;
        const fresh = Array.from({ length: 8000 }, (_, k) => mk(k));
        for (const o of fresh) R.pyGetItem(o, "price");
        const inSet = fresh.filter((o) => real.unseen.has(o)).length;
        out["fresh sampled"] = inSet >= 500 && inSet <= 1500;
        console.log(JSON.stringify(out));`;
    const r = __spawn(process.execPath, ["--input-type=module", "-e", src], { cwd: new URL(".", import.meta.url), encoding: "utf8" });
    assert.equal(r.status, 0, r.stderr);
    const n = JSON.parse(r.stdout.trim().split("\n").pop());
    assert.deepEqual(n, want);
    // the reads still answer as host reads
    assert.equal(__getItem({ price: 7 }, "price"), 7);
});

// The memory of unstamped objects keeps none of them alive: an object the program drops after the authority saw it
// (read through the host path, so it is in the set) is collected.
test("hostread1: an object the authority saw is collected once the program drops it", () => {
    const src = `
        const R = await import(new URL("./runtime.js", import.meta.url).href);
        let o = { price: 1 }, a = [1, 2], p = new Proxy({ price: 1 }, {});
        for (let k = 0; k < 3; k++) { R.pyGetItem(o, "price"); R.pyGetItem(a, 0); R.pyGetItem(p, "price"); }
        // (each one asked about among others until the set holds it; in a function of its own, so no register of this
        // frame, suspended at the await below, keeps the last one)
        const sample = (xs) => {
            const ST = globalThis[Symbol.for("pyths.made.stamp")];
            for (const x of xs) for (let k = 0; k < 400 && !ST.unseen.has(x); k++) { R.__pyMade(x); R.__pyMade({ other: k }); }
            return xs.every((x) => ST.unseen.has(x));
        };
        if (!sample([o, a, p])) throw new Error("not sampled into the set");
        const refs = [new WeakRef(o), new WeakRef(a), new WeakRef(p)];
        o = a = p = null;
        R.pyGetItem({ price: 2 }, "price"); // (nothing else of the program holds them)
        let q = { price: 3 };
        R.pyGetItem(q, "price"); R.pyGetItem(q, "price"); // (the object the authority asked about last)
        refs.push(new WeakRef(q));
        q = null;
        await new Promise((r) => setTimeout(r, 0));
        globalThis.gc(); globalThis.gc();
        console.log(JSON.stringify(refs.map((r) => r.deref() === undefined)));`;
    const r = __spawn(process.execPath, ["--expose-gc", "--input-type=module", "-e", src], { cwd: new URL(".", import.meta.url), encoding: "utf8" });
    assert.equal(r.status, 0, r.stderr);
    assert.deepEqual(JSON.parse(r.stdout.trim().split("\n").pop()), [true, true, true, true]);
});

// The creation-stamp authority recognises every float box by the box class's own brand: a box carries no stamp
// write, and the answer is the one a stamped box had (true for every runtime box, false for a Proxy or an imitator).
import { __pyMade } from "./runtime.js";
import { __pyF, PyFloat, pyFloat, pyAdd, pySub, pyNeg, pyAbs } from "./operators.js";
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

test("the stamp authority recognises a float box from every path, and nothing that only looks like one", () => {
    const stamp = globalThis[Symbol.for("pyths.made.stamp")];
    class HostSub extends PyFloat {}
    const boxes = [__pyF(2), __pyF(-0), new PyFloat(3), pyFloat("4"), pyAdd(__pyF(1), __pyF(2)), pySub(__pyF(3), 1),
        pyNeg(__pyF(2)), pyAbs(__pyF(-2)), __pyF(2).__neg__(), new HostSub(5), Object.freeze(__pyF(6))];
    for (const b of boxes) {
        assert.equal(stamp.has(b), true);
        assert.equal(__pyMade(b), true);
    }
    let traps = 0;
    const handler = { get: (t, k) => { traps++; return Reflect.get(t, k); }, getPrototypeOf: (t) => { traps++; return Reflect.getPrototypeOf(t); } };
    const others = [new Proxy(__pyF(2), handler), Object.setPrototypeOf(new Number(2), PyFloat.prototype),
        Object.create(PyFloat.prototype), structuredClone(__pyF(2)), new Number(2), { __pyfloat__: true }];
    for (const o of others) {
        assert.equal(stamp.has(o), false);
        assert.equal(__pyMade(o), false);
    }
    assert.equal(traps, 0);
});

test("a float result writes no creation stamp (count of stamp writes per boxed result is 0)", () => {
    const rt = fileURLToPath(new URL("../../../runtime/src/runtime.js", import.meta.url));
    const ops = new URL("../../../runtime/src/operators.js", import.meta.url).href;
    // the stamp's maker, `() => { // <pyths-made-stamp> ... }`, called once: the stamp object
    const block = "(" + /(\(\) => \{ \/\/ <pyths-made-stamp>[\s\S]*?\})\); \/\/ <\/pyths-made-stamp>/.exec(readFileSync(rt, "utf8"))[1] + ")()";
    // a child process installs a counting copy of the shared stamp before the runtime loads (the runtime adopts it)
    const code = `
        const real = (0, eval)(${JSON.stringify(block)});
        let n = 0;
        const counted = (f) => (o) => { n++; return f(o); };
        globalThis[Symbol.for("pyths.made.stamp")] = Object.freeze({ ...real, fresh: counted(real.fresh),
            own: counted(real.own), mark: counted(real.mark), list: counted(real.list), dict: counted(real.dict),
            inst: counted(real.inst), newInst: counted(real.newInst) });
        const H = await import(${JSON.stringify(ops)});
        const before = n;
        let made = 0;
        for (let k = 0; k < 1000; k++) {
            const r = [H.__pyF(k), new H.PyFloat(k), H.pyAdd(H.__pyF(k), H.__pyF(1)), H.pyNeg(H.__pyF(k))];
            for (const b of r) if (real.has(b)) made++;
        }
        console.log(JSON.stringify({ writes: n - before, made }));`;
    const r = spawnSync(process.execPath, ["--input-type=module", "-e", code], { encoding: "utf8" });
    assert.equal(r.status, 0, r.stderr);
    assert.deepEqual(JSON.parse(r.stdout), { writes: 0, made: 4000 });
});

// ── Comparison without the general dispatch: exact numbers in `<` `<=` `>` `>=`, one three-way compare per sort pair.
// The counters are deterministic: `Set[Symbol.hasInstance]` runs for every `x instanceof Set` the general comparison
// evaluates (its first test), and `String.prototype.charCodeAt` for every unit a code-point comparison reads.
import { pyLt as __cmpLt, pyLe as __cmpLe, pyGt as __cmpGt, pyGe as __cmpGe, __pyF as __cmpF } from "./operators.js";
import { pySorted as __cmpSorted, pyListSort as __cmpListSort } from "./runtime.js";

function __cmpSetChecks(f) {
    let n = 0;
    Object.defineProperty(Set, Symbol.hasInstance, {
        value(o) { n++; return Function.prototype[Symbol.hasInstance].call(this, o); }, configurable: true,
    });
    try { f(); } finally { delete Set[Symbol.hasInstance]; }
    return n;
}

test("test_cmp_exact_numbers_skip_the_general_comparison", () => {
    const box = __cmpF(2);
    assert.equal(__cmpSetChecks(() => {
        assert.equal(__cmpLt(1, 2), true);
        assert.equal(__cmpGe(2n ** 60n, 0.5), true);
        assert.equal(__cmpLe(true, 1), true);
        assert.equal(__cmpGt(0.5, box), false);
        assert.equal(__cmpLt(box, 3), true);
        assert.equal(__cmpLt(2 ** 53, 2n ** 53n + 1n), true);
        assert.equal(__cmpLt(NaN, 1), false);
        assert.equal(__cmpLe(-0, 0), true);
    }), 0);
    // the counter sees the general comparison (a list pair takes it)
    assert.ok(__cmpSetChecks(() => __cmpLt([1], [2])) > 0);
});

test("test_cmp_sort_of_numbers_skips_the_general_comparison", () => {
    const xs = () => [3, 1, 2, 0.5, __cmpF(2), 2n, true, -0];
    let out;
    assert.equal(__cmpSetChecks(() => { out = __cmpSorted(xs()); }), 0);
    assert.deepEqual(out.map(Number), [-0, 0.5, 1, 1, 2, 2, 2, 3]);
    assert.equal(__cmpSetChecks(() => __cmpListSort(xs())), 0);
    assert.equal(__cmpSetChecks(() => __cmpSorted(xs(), { reverse: true })), 0);
});

test("test_cmp_sort_of_strings_scans_each_pair_once", () => {
    const words = ["b", "a", "d", "c", "f", "e"];
    let pairs = 0;
    [...words].sort((a, b) => { pairs++; return a < b ? -1 : a > b ? 1 : 0; });
    const cca = String.prototype.charCodeAt;
    let units = 0;
    String.prototype.charCodeAt = function (i) { units++; return cca.call(this, i); };
    let out;
    try { out = __cmpSorted(words); } finally { String.prototype.charCodeAt = cca; }
    assert.deepEqual([...out], ["a", "b", "c", "d", "e", "f"]);
    // one code-point comparison per pair: two units scanned and two decided, on one-unit strings
    assert.equal(units, 4 * pairs);
});

test("test_cmp_float_box_test_reads_no_property", () => {
    const box = __cmpF(2);
    let reads = 0;
    Object.defineProperty(box, "__pyfloat__", { get() { reads++; return true; }, configurable: true });
    assert.equal(__cmpLt(0.5, box), true);
    assert.equal(__cmpGe(box, 1), true);
    assert.equal(reads, 0);
});

// ASCII text and exact values take the arm CPython takes first (`PyUnicode_IS_ASCII` in unicode_lower_impl and split,
// an exact int in bytes_new_impl, `sq_length` in builtin_len, PyLong_FromString on ASCII digits): none of these calls
// enters a full code-point / generic port arm (the runtime's port-entry count), and non-ASCII text still does.
import { __PY_PORT_ENTRIES as __portEntries } from "../../../runtime/src/ucd.js";
import {
    pyInt as __int, pyBytesOf as __bytesOf, pyBytearrayOf as __bytearrayOf,
} from "../../../runtime/src/operators.js";
import {
    pyLen as __len, pyStrLower$0 as __lower0, pyStrCapitalize$0 as __cap0,
} from "../../../runtime/src/runtime.js";

const __asciiTexts = () => {
    const out = ["", "a", "  Word5 Alpha-3  beta GAMMA 17  ", "x".repeat(10000), " \t\n\x0b\x0c\r\x1c\x1d\x1e\x1f ab "];
    for (let c = 0; c < 128; c++) out.push(`a${String.fromCharCode(c)}b ${String.fromCharCode(c)}`);
    return out;
};
const __countOf = (f) => { const before = __portEntries.n; f(); return __portEntries.n - before; };

test("port entries: ASCII text never enters the code-point arms of lower and capitalize", () => {
    const xs = __asciiTexts();
    assert.equal(__countOf(() => { for (const s of xs) { __lower0(s); __cap0(s); } }), 0);
    // (live: one non-ASCII unit takes each arm)
    for (const s of ["\u00c9", "a\u3000b", "\u0130x", "\ud83d\ude00 a"]) {
        assert.equal(__countOf(() => __lower0(s)), 1, `lower ${JSON.stringify(s)}`);
        assert.equal(__countOf(() => __cap0(s)), 1, `capitalize ${JSON.stringify(s)}`);
    }
});

test("port entries: int() of a short ASCII decimal literal parses without the text port", () => {
    const ok = ["0", "7", "-0", "+12", " 12 ", "\t-7\n", "\x0b8\x0c", "\r9\r", "00012", "9".repeat(15), "-" + "9".repeat(15)];
    const bad = ["abc", "Word5", "1a", "a1", "+-1", "1.5", "12a", "z\x1c", "0x1f", "1e3"];
    assert.equal(__countOf(() => { for (const s of ok) __int(s); }), 0);
    assert.equal(__countOf(() => { for (const s of bad) assert.throws(() => __int(s), /invalid literal for int\(\) with base 10/); }), 0);
    assert.deepEqual(ok.map((s) => __int(s)), [0, 7, 0, 12, 12, -7, 8, 9, 12, 999999999999999, -999999999999999]);
    assert.equal(Object.is(__int("-0"), -0), false);
    // (live: underscores, a 16th digit, Unicode digits and whitespace, a base, inf/nan, whitespace around a float)
    for (const s of ["1_000", "9".repeat(16), "\u0661", "\u00a012", "12 \u3000"]) assert.ok(__countOf(() => __int(s)) > 0, s);
    assert.ok(__countOf(() => __int("ff", 16)) > 0);
    assert.equal(__int("12 \u3000"), 12);
    // (bounded: text longer than 24 units takes the port whatever it holds, so the arm reads at most 24 units)
    assert.equal(__int(" ".repeat(19) + "12345"), 12345);
    for (const s of [" ".repeat(20) + "12345", "12345" + " ".repeat(20), " ".repeat(64000) + "7", "x".repeat(25)]) {
        assert.equal(__countOf(() => { try { __int(s); } catch { /* */ } }), 1, `${s.length} units`);
    }
    assert.equal(__countOf(() => __int(" ".repeat(19) + "12345")), 0);
});

test("port entries: bytes(n) of an exact int and len() of an exact bytes take no generic arm", () => {
    const b = __bytesOf(3), ba = __bytearrayOf(2);
    assert.equal(__countOf(() => { for (let i = 0; i < 1000; i++) { __bytesOf(i & 7); __len(b); __len(ba); } }), 0);
    assert.equal(__len(b), 3);
    assert.equal(__len(ba), 2);
    assert.equal(__bytesOf(5).length, 5);
    // (live: a bool, an int past the safe range, a negative count, a float and a str still reach the authority)
    for (const v of [true, [1, 2]]) assert.equal(__countOf(() => __bytesOf(v)), 1);
    for (const v of [-1, 3.5]) assert.equal(__countOf(() => assert.throws(() => __bytesOf(v))), 1);
    assert.equal(__countOf(() => __len({ length: 4 })), 1);
});

// len() of a typed array a host passes answers what the generic protocol answers (its own `length` / `__len__` /
// iterator reads, in that order), and reads `length` as often as that protocol does; the runtime's own bytes takes the
// exact arm only for the compiled-instance question, so its own reads are the same.
test("port entries: len() of a host or decorated typed array answers the generic protocol, with its reads", () => {
    const u = () => Uint8Array.of(65, 66);
    const own = (o, k, d) => Object.defineProperty(o, k, { configurable: true, ...d });
    assert.equal(__len(u()), 2);
    assert.equal(__len(own(u(), "length", { value: null })), 2);
    assert.equal(__len(own(u(), "__len__", { value: () => 5 })), 5);
    const t = own(own(u(), "__len__", { value: () => 2 }), "length", { get() { throw new Error("length read"); } });
    assert.equal(__len(t), 2);
    let reads = 0;
    assert.equal(__len(own(u(), "length", { get() { reads++; return 9; } })), 9);
    assert.equal(reads, 2);
    for (const mk of [() => __bytesOf(2), () => __bytearrayOf(2)]) {
        assert.equal(__len(own(mk(), "__len__", { value: () => 5 })), 5);
        assert.equal(__len(own(mk(), "length", { value: 7 })), 7);
        assert.throws(() => __len(own(own(mk(), "next", { value: () => 0 }), Symbol.iterator, { value: () => 0 })), /has no len\(\)/);
        reads = 0;
        assert.equal(__len(own(mk(), "length", { get() { reads++; return 9; } })), 9);
        assert.equal(reads, 2);
    }
    // (a Proxy of the runtime's bytes runs the generic protocol's traps, never the exact arm)
    let traps = 0;
    const p = new Proxy(__bytesOf(3), { get(o, k) { traps++; return Reflect.get(o, k); }, getPrototypeOf(o) { traps++; return Reflect.getPrototypeOf(o); } });
    assert.equal(__countOf(() => assert.equal(__len(p), 3)), 1);
    assert.ok(traps > 0);
});
