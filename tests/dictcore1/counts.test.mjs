// dictcore1 (census M5): the deterministic COUNT test of the two cost mechanisms, and its paired controls.
//   C1  a lookup in a dict / set holding user-hashed (arm-3) keys reads the side tables (WeakMap.get) a constant
//       number of times, whatever the probe length: the table record is read once and held, and a stored object key
//       is its own original (no `__pyKeyObjs` read per probed slot). Base 36bdd5881: 14 (dict) / 15.4 (set) per op.
//   C2  iterating a live view of a plain-object dict takes the iterator's own `next()` arm: `_n` runs only at the end.
//   C3  each lookup hashes the key once (Objects/dictobject.c / setobject.c: one PyObject_Hash per operation).
// Controls (P1, P2): the mechanism removed from a copy of the runtime turns C1 / C2 RED.
import test from "node:test";
import assert from "node:assert/strict";
import { cpSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SRC = path.join(HERE, "..", "..", "runtime", "src");

class K {
    constructor(n) { this.n = n; }
    __hash__() { K.hashes++; return this.n % 4; } // long collision chains: 4 hashes for 40 keys
    __eq__(o) { return o instanceof K && o.n === this.n; }
}
K.hashes = 0;

function counts(R) {
    const ks = Array.from({ length: 40 }, (_, i) => new K(i));
    const s = new R.PySet();
    const d = new R.PyDict();
    for (const k of ks) { s.add(k); R.pySetItem(d, k, k.n); }
    const WG = WeakMap.prototype.get;
    let n = 0;
    WeakMap.prototype.get = function (k) { n++; return WG.call(this, k); };
    let setReads, dictReads, hashes;
    try {
        K.hashes = 0;
        for (const k of ks) assert.equal(R.pyContains(s, k), true);
        setReads = n; n = 0;
        for (const k of ks) assert.equal(R.pyGetItem(d, k), k.n);
        dictReads = n;
        hashes = K.hashes;
    } finally {
        WeakMap.prototype.get = WG;
    }
    // C2: a plain-object dict's values view, iterated
    // (a dict literal of str keys compiles to a stamped plain object; `d.values()` to the live view)
    const o = R.__pyNewMadeD(Object.fromEntries(Array.from({ length: 100 }, (_, i) => ["k" + i, i])));
    const it = R.pyIter(R.__pyViewLive("values", o));
    const proto = Object.getPrototypeOf(it);
    const N = proto._n;
    let ns = 0, sum = 0;
    proto._n = function () { ns++; return N.call(this); };
    try {
        for (const v of it) sum += v;
    } finally {
        proto._n = N;
    }
    assert.equal(sum, 4950);
    return { setReads: setReads / ks.length, dictReads: dictReads / ks.length, hashes: hashes / (2 * ks.length), viewN: ns };
}

async function planted(pairs) {
    const dir = mkdtempSync(path.join(os.tmpdir(), "dictcore1-plant-"));
    try {
        cpSync(SRC, dir, { recursive: true });
        const f = path.join(dir, "runtime.js");
        let text = readFileSync(f, "utf8");
        for (const [a, b] of pairs) {
            assert.equal(text.split(a).length, 2, `anchor not unique: ${a.slice(0, 60)}`);
            text = text.replace(a, b);
        }
        writeFileSync(f, text);
        return counts(await import(pathToFileURL(f).href));
    } finally {
        rmSync(dir, { recursive: true, force: true });
    }
}

const LAZY_ORIG = ['    if ((typeof st === "object" && st !== null) || typeof st === "function") return st;\n', ""];
const VIEW_NEXT = ["        if (this.kit === null && w !== null && this.d !== null", "        if (false && this.kit === null && w !== null && this.d !== null"];

test("C1-C3: side-table reads per lookup, view `_n` calls, hashes per lookup", async () => {
    const c = counts(await import(pathToFileURL(path.join(SRC, "runtime.js")).href));
    assert.deepEqual(c, { setReads: 2, dictReads: 1, hashes: 1, viewN: 1 });
});

test("P1 (control): an original read per probed slot turns C1 RED", async () => {
    const c = await planted([LAZY_ORIG]);
    assert.ok(c.setReads > 2 && c.dictReads > 1, JSON.stringify(c));
});

test("P2 (control): the view iterator's `next()` arm removed turns C2 RED", async () => {
    const c = await planted([VIEW_NEXT]);
    assert.ok(c.viewN > 1, JSON.stringify(c));
});
