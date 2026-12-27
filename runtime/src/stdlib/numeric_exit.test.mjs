// The stdlib numeric EXIT gate: no number a runtime stdlib module hands to Python is
// representation-invalid. Under the number representation (#451 Option B) an unboxed integer-valued
// Number IS a Python int and a canonical int in the safe range is a Number, so two shapes can never
// be a Python value: an UNBOXED -0 (an int is never -0, and every integer-valued float, -0.0
// included, is a PyFloat box made by __pyF) and a BigInt in the safe range (an int the int
// authority `__norm` would have demoted). Both are decidable without an oracle, so the gate needs
// no list of producers: it INTROSPECTS every module file in this directory and every export.
//
// The call shapes it covers, exactly:
//   * a module function: POSITIONAL calls at arity 0, 1 and 2 over the catalogue below (every tuple);
//   * a class: static methods at arity 0..1; the constructor at arity 0..2 (its first four
//     successful constructions); each prototype method of those instances at arity 0..2;
//   * a non-function export: read as a value.
// What it checks: every value that reaches Python from such a call, one level deep: the return,
// each array / tuple element, the first 8 items of a returned iterator, and each public own data
// property or prototype getter of a returned object.
// What it does NOT cover (an exit there is not checked, now or when it is added):
//   * a function or method whose required positional parameters exceed that arity (every call
//     raises before the body runs: `re.sub` / `re.subn`, `math.fma`, `operator.setitem`, and the
//     class methods with two or more required parameters beyond the gate's arity);
//   * any keyword argument, including a required keyword-only parameter;
//   * the METHODS of an object a function returns (a factory-returned object: `re.Match` from
//     `re.search`, `re.Pattern` from `re.compile`, `decimal.Context` from `decimal.getcontext`):
//     only its properties and getters are read;
//   * a container nested inside a returned container, an iterator past 8 items, a value the
//     runtime hands to a user callback (`key=`, `default=`), and the fields of a raised exception.
// (Whether an integer-valued result is an int or a float is the other half of the class, decided
// only against CPython: the generated differential
// tests/differential/generators/stdlib_numexit_569c.py, with its own call-shape limits.)
//
// Paired negative controls: (1) a planted module with one raw exit of each shape must be flagged
// by the SAME walk (anti-vacuity, below); (2) the walk must reach every module file and a minimum
// number of calls (a gate that silently stopped introspecting would otherwise pass).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readdirSync, writeFileSync } from "node:fs";
import { fileURLToPath, pathToFileURL } from "node:url";
import { dirname, join } from "node:path";
import { __pyF } from "../operators.js";
import { pyBoundMethod } from "../runtime.js";

const HERE = dirname(fileURLToPath(import.meta.url));
const MAX_SAFE = 9007199254740991n;
// NUMEXIT_TRACE=<file>: the call about to run is written there first (to name a call that never returns).
const TRACE = process.env.NUMEXIT_TRACE;
const tr = (s) => { if (TRACE) writeFileSync(TRACE, s); };

// Exports that would act on the process or its streams, not compute a value (each with its reason).
const SKIP = new Set([
    "sys.exit",                 // raises SystemExit (fine) but the top-level hook may end the process
    "sys.stdin", "sys.stdout", "sys.stderr", // a call writes to the test runner's own streams
    "sys.set_int_max_str_digits", // process-global state other tests read
    "types.CoroutineType", "types.coroutine",          // wraps a callable as a coroutine function: its results are awaitables whose
                                // drained steps settle after the test (no number exit)
]);

// Calls that never return on the build under test (pre-existing hangs, CPython raises): skipped by
// argument shape, each with its reason; the backlog carries them.
const HANGS = [
    // deque(maxlen=<negative>): `while (length > maxlen) shift()` never ends (CPython: ValueError)
    (qn, a) => qn === "collections.deque" && a.length >= 2 && (typeof a[1] === "number" || typeof a[1] === "bigint" || (a[1] !== null && a[1].__pyfloat__)) && a[1] < 0,
    // math's int-only functions given a float (comb(nan, inf), factorial(inf)): a JS loop over a non-integer
    // bound never ends (CPython: TypeError "'float' object cannot be interpreted as an integer")
    (qn, a) => /^math\.(comb|perm|factorial|isqrt|gcd|lcm)$/.test(qn)
        && a.some((v) => (typeof v === "number" && !Number.isInteger(v)) || (v !== null && typeof v === "object" && v.__pyfloat__ === true)),
    // the rejection-sampling distributions given a NaN / infinite parameter loop forever in CPython too
    // (every acceptance test compares against a NaN): not a value exit
    (qn, a) => /^random\.(Random\.)?(vonmisesvariate|gammavariate|betavariate|binomialvariate)$/.test(qn)
        && a.some((v) => { const x = v !== null && typeof v === "object" && v.__pyfloat__ ? v.valueOf() : v; return typeof x === "number" && !Number.isFinite(x); }),
];
const hangs = (qn, a) => HANGS.some((h) => h(qn, a));

// The Python-value catalogue (fresh per call: a call may mutate a list it is given).
const catalogue = () => [
    0, 1, -1, 3, 2.5, -0.5, 0.25, 0.75, NaN, -NaN, Infinity, -Infinity,
    __pyF(0.0), __pyF(-0.0), __pyF(2.0), __pyF(-1.0),
    -(2n ** 64n), "a", "", null, true, false,
    [], [0, __pyF(-0.0), 2], [__pyF(-0.0)],
];

const isClass = (f) => typeof f === "function" && /^class\b/.test(Function.prototype.toString.call(f));
const isIter = (v) => v !== null && typeof v === "object" && typeof v.next === "function"
    && typeof v[Symbol.iterator] === "function" && !Array.isArray(v);

function badShape(v) {
    if (typeof v === "number" && Object.is(v, -0)) return "an unboxed -0";
    if (typeof v === "bigint" && v >= -MAX_SAFE && v <= MAX_SAFE) return `a safe-range BigInt ${v}n`;
    return null;
}

/** Every value of `v` that reaches Python, one level deep; calls `report(where, shape)`. */
function inspect(v, where, report, seen) {
    const b = badShape(v);
    if (b) { report(where, b); return; }
    if (v === null || typeof v !== "object") return;
    if (seen.has(v)) return;
    seen.add(v);
    if (Array.isArray(v)) {
        v.forEach((e, i) => { const s = badShape(e); if (s) report(`${where}[${i}]`, s); });
        return;
    }
    if (isIter(v)) {
        for (let i = 0; i < 8; i++) {
            let r;
            try { r = v.next(); } catch { return; }
            if (!r || r.done) return;
            const s = badShape(r.value);
            if (s) report(`${where} item ${i}`, s);
        }
        return;
    }
    if (v.__pyfloat__ === true) return;
    // the public attributes of a returned object (own data properties and prototype getters), each read
    // through THE attribute read compiled code emits for `obj.name` (pyBoundMethod): a runtime value class
    // that stores raw parts (PyComplex) boxes them there.
    const names = new Set(Object.keys(v).filter((k) => !k.startsWith("_")));
    let proto = Object.getPrototypeOf(v);
    for (let depth = 0; proto && proto !== Object.prototype && depth < 4; depth++, proto = Object.getPrototypeOf(proto)) {
        for (const k of Object.getOwnPropertyNames(proto)) {
            if (k.startsWith("_") || k === "constructor") continue;
            const d = Object.getOwnPropertyDescriptor(proto, k);
            if (d && typeof d.get === "function") names.add(k);
        }
    }
    for (const k of names) {
        let g;
        try { g = pyBoundMethod(v, k); } catch { continue; }
        if (typeof g === "function") continue;
        const s = badShape(g);
        if (s) report(`${where}.${k}`, s);
    }
}

const argLists = (maxArity) => {
    const out = [[]];
    const n = catalogue().length;
    for (let i = 0; i < n; i++) out.push([i]);
    if (maxArity >= 2) for (let i = 0; i < n; i++) for (let j = 0; j < n; j++) out.push([i, j]);
    return out;
};
const ARGS2 = argLists(2), ARGS1 = argLists(1);
const mk = (idx) => { const c = catalogue(); return idx.map((i) => c[i]); };
const label = (idx) => idx.map((i) => { const v = catalogue()[i]; return Array.isArray(v) ? `[${v.length}]` : (v !== null && v.__pyfloat__ ? `F(${Object.is(v.valueOf(), -0) ? "-0.0" : v.valueOf()})` : String(v)); }).join(", ");

/** Walk one module namespace; returns {calls, findings}. */
function walkModule(name, ns) {
    const findings = [];
    let calls = 0;
    const report = (where, shape) => findings.push(`${where}: ${shape}`);
    for (const key of Object.keys(ns)) {
        const qn = `${name}.${key}`;
        if (SKIP.has(qn)) continue;
        const ex = ns[key];
        if (typeof ex !== "function") { calls++; inspect(ex, qn, report, new Set()); continue; }
        if (isClass(ex)) {
            // static members
            for (const sk of Object.getOwnPropertyNames(ex)) {
                if (sk.startsWith("_") || ["length", "name", "prototype"].includes(sk)) continue;
                const d = Object.getOwnPropertyDescriptor(ex, sk);
                if (d && "value" in d && typeof d.value === "function") {
                    for (const idx of ARGS1) {
                        calls++; tr(`${qn}.${sk}(${label(idx)})`);
                        let r; try { r = d.value.apply(ex, mk(idx)); } catch { continue; }
                        inspect(r, `${qn}.${sk}(${label(idx)})`, report, new Set());
                    }
                } else if (d && "value" in d) inspect(d.value, `${qn}.${sk}`, report, new Set());
            }
            // instances: the first few distinct successful constructions
            const instances = [];
            for (const idx of ARGS2) {
                if (instances.length >= 4) break;
                calls++; tr(`${qn}(${label(idx)})`);
                if (hangs(qn, mk(idx))) continue;
                let inst; try { inst = new ex(...mk(idx)); } catch { continue; }
                instances.push([inst, `${qn}(${label(idx)})`]);
                inspect(inst, `${qn}(${label(idx)})`, report, new Set());
            }
            const methods = new Set();
            for (let p = ex.prototype; p && p !== Object.prototype; p = Object.getPrototypeOf(p)) {
                for (const k of Object.getOwnPropertyNames(p)) {
                    if (k === "constructor" || (k.startsWith("_") && !/^__\w+__$/.test(k))) continue;
                    const d = Object.getOwnPropertyDescriptor(p, k);
                    if (d && typeof d.value === "function") methods.add(k);
                }
            }
            for (const [inst, il] of instances) {
                for (const m of methods) {
                    if (/^__(init|del|setattr__|delattr|setitem|delitem|iadd|isub|imul|ior|iand)__?$/.test(m)) continue;
                    for (const idx of ARGS2) {
                        if (hangs(`${qn}.${m}`, mk(idx))) continue;
                        calls++; tr(`${il}.${m}(${label(idx)})`);
                        let r; try { r = inst[m](...mk(idx)); } catch { continue; }
                        inspect(r, `${il}.${m}(${label(idx)})`, report, new Set());
                    }
                }
            }
            continue;
        }
        for (const idx of ARGS2) {
            calls++; tr(`${qn}(${label(idx)})`);
            if (hangs(qn, mk(idx))) continue;
            let r; try { r = ex(...mk(idx)); } catch { continue; }
            inspect(r, `${qn}(${label(idx)})`, report, new Set());
        }
    }
    return { calls, findings };
}

// Link EVERY correctly rounded routine first (a compiled program links the ones it reaches; unlinked,
// math / cmath / random refuse loudly and the walk would see only refusals: a vacuous pass).
const CRM_DIR = join(HERE, "..", "crm");
const CRM_FILES = readdirSync(CRM_DIR).filter((f) => f.endsWith(".js") && !f.startsWith("_")).sort();
for (const f of CRM_FILES) await import(pathToFileURL(join(CRM_DIR, f)).href);

const MODULE_FILES = readdirSync(HERE).filter((f) => f.endsWith(".js") && f !== "index.js").sort();

test("the exit gate reaches every stdlib module file", async () => {
    // The correctly rounded routines are linked (a refusal here means the walk would be vacuous for math).
    assert.ok(CRM_FILES.length >= 12, `only ${CRM_FILES.length} crm routines linked`);
    const math = await import(pathToFileURL(join(HERE, "math.js")).href);
    assert.equal(Number(math.log2(8)), 3);
    // Paired control (2): an emptied or renamed directory must not pass by walking nothing.
    assert.ok(MODULE_FILES.length >= 19, `only ${MODULE_FILES.length} module files found`);
    for (const m of ["datetime.js", "random.js", "math.js", "collections.js", "itertools.js", "fractions.js"]) {
        assert.ok(MODULE_FILES.includes(m), `${m} not walked`);
    }
});

test("no stdlib exit hands Python an unboxed -0 or a non-canonical BigInt", async () => {
    const all = [];
    let total = 0;
    for (const f of MODULE_FILES) {
        const ns = await import(pathToFileURL(join(HERE, f)).href);
        // a module facade (`<m>.facade.js`: the exports a compiled program imports) is walked as its Python module `<m>`,
        // so the SKIP / HANGS rows (keyed by Python name) decide its calls as they decide the module's
        const m = f.replace(/(\.facade)?\.js$/, "");
        const { calls, findings } = walkModule(m, ns);
        assert.ok(calls > 0 || Object.keys(ns).every((k) => SKIP.has(`${m}.${k}`)), `${f}: no export walked`);
        total += calls;
        all.push(...findings);
    }
    assert.ok(total >= 20000, `only ${total} calls made`);
    assert.deepEqual(all, [], `${all.length} representation-invalid exits:\n${all.slice(0, 40).join("\n")}`);
});

test("negative control: a planted raw exit of each shape is flagged by the same walk", () => {
    // Paired control (1): the shapes the representation forbids, planted at each kind of exit.
    class Planted {
        constructor() { this.count = -0; }
        get days() { return 0 * -5; }
        total() { return 3n - 3n; }
        *items() { yield 1; yield -0; }
    }
    const ns = {
        sub(a) { return a === 0 ? -0 : 1; },         // a function's return
        pair() { return [1, Math.trunc(-0.5)]; },     // an element of a returned tuple
        Planted,
    };
    const { findings } = walkModule("planted", ns);
    const text = findings.join("\n");
    for (const w of ["planted.sub(0)", "planted.pair()[1]", ".count", ".days", ".total()", ".items() item 1"]) {
        assert.ok(text.includes(w), `planted exit ${w} not flagged:\n${text}`);
    }
    // ...and a valid module is not flagged (the shapes, not every zero).
    const ok = walkModule("valid", { f() { return [0, __pyF(-0.0), 2n ** 64n]; } });
    assert.deepEqual(ok.findings, []);
});
