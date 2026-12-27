// #490 N1/N2 class guard: a stdlib keyword consumer's DECLARED keyword list
// (`__pyStdlibStamp(..., ["name(k1, k2)"])`) must equal what the consumer
// actually reads, and every declared keyword must carry a pinned CPython row.
//
//   (1) READ-SET PROBE — each consumer is invoked with a recording (marked)
//       carrier; the property names it reads must EQUAL its declared list.
//       An implemented-but-undeclared keyword (N1: datetime.replace read
//       `tzinfo`, the list omitted it → a working call became LOUD) and a
//       declared-but-unread keyword (a silently dropped keyword) both fail.
//   (2) TABLE COUPLING — tests/differential/corpus.d/kw_decl_spots.json has
//       exactly one-or-more CPython-pinned rows per declared keyword (`kw`
//       tag `<qual>:<keyword>`), driven through the SHIPPED compile path by
//       tests/differential/run.mjs. Dropping a keyword from a list makes
//       this test RED (orphan row) AND that row RED in run.mjs (the call is
//       now NotImplementedError where CPython returns a value).
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { __pyMarkKw } from "../runtime.js";
import * as cmath from "./cmath.js";
import * as collections from "./collections.js";
import * as datetime from "./datetime.js";
import * as decimal from "./decimal.js";
import * as heapq from "./heapq.js";
import * as itertools from "./itertools.js";
import * as json from "./json.js";
import * as math from "./math.js";
import * as random from "./random.js";
import * as bisect from "./bisect.js";
import * as copy from "./copy.js";
import * as fractions from "./fractions.js";
import * as functools from "./functools.js";
import * as operator from "./operator.js";
import * as re from "./re.js";
import * as string from "./string.js";
import * as sys from "./sys.js";
import * as unicodedata from "./unicodedata.js";

const MODULES = { cmath, collections, datetime, decimal, heapq, itertools, json, math, random,
    bisect, copy, fractions, functools, operator, re, string, sys, unicodedata };
const own = (o, k) => o != null && Object.prototype.hasOwnProperty.call(o, k);

// Every stamped callable (exports + exported classes' prototype methods).
function stamped() {
    const out = new Map();
    for (const ns of Object.values(MODULES)) {
        for (const [name, v] of Object.entries(ns)) {
            if (typeof v !== "function" || name === "default") continue;
            out.set(v.__pystdlib__, v);
            if (v.prototype) {
                for (const m of Object.getOwnPropertyNames(v.prototype)) {
                    const d = Object.getOwnPropertyDescriptor(v.prototype, m);
                    if (m !== "constructor" && d && typeof d.value === "function" && own(d.value, "__pystdlib__")) {
                        out.set(d.value.__pystdlib__, d.value);
                    }
                }
            }
        }
    }
    return out;
}
// qual -> declared keyword list, for every consumer that declares one.
function declared() {
    const out = new Map();
    for (const [qual, fn] of stamped()) if (own(fn, "__pykwnames__")) out.set(qual, fn.__pykwnames__);
    return out;
}

const { datetime: DT, date, timezone } = datetime;
const drain = (it) => { if (it && typeof it.next === "function") it.next(); return it; };
// One ordinary call per consumer; `k` is the recording carrier.
const PROBES = {
    "cmath.isclose": (k) => cmath.isclose(1, 1, k),
    "math.isclose": (k) => math.isclose(1, 1, k),
    "math.prod": (k) => math.prod([2, 3], k),
    "collections.deque": (k) => collections.deque([1, 2], k),
    "collections.OrderedDict.move_to_end": (k) => new collections.OrderedDict([["a", 1], ["b", 2]]).move_to_end("a", k),
    "collections.OrderedDict.popitem": (k) => new collections.OrderedDict([["a", 1]]).popitem(k),
    "collections.namedtuple": (k) => collections.namedtuple("P", "x y", k),
    "datetime.datetime": (k) => new DT(2020, 1, 2, k),
    "datetime.datetime.astimezone": (k) => new DT(2020, 1, 2, 0, 0, 0, 0, timezone.utc).astimezone(k),
    "heapq.merge": (k) => drain(heapq.merge([1], [2], k)),
    "itertools.repeat": (k) => drain(itertools.repeat("a", k)),
    "itertools.count": (k) => drain(itertools.count(k)),
    "itertools.zip_longest": (k) => drain(itertools.zip_longest([1], [2, 3], k)),
    "itertools.accumulate": (k) => drain(itertools.accumulate([1, 2], k)),
    "itertools.product": (k) => drain(itertools.product("ab", k)),
    "itertools.groupby": (k) => drain(itertools.groupby([1, 2], k)),
    "json.dumps": (k) => json.dumps({ a: 1 }, k),
    "json.JSONEncoder": (k) => new json.JSONEncoder(k).encode({ a: 1 }),
};
const IGNORED = new Set(["then", "constructor", "toJSON", "valueOf", "toString", "length"]);

function recordReads(call) {
    const reads = new Set();
    const note = (p) => { if (typeof p === "string" && !IGNORED.has(p) && !p.startsWith("__")) reads.add(p); };
    const px = new Proxy({}, {
        get(t, p, r) { note(p); return Reflect.get(t, p, r); },
        has(t, p) { note(p); return Reflect.has(t, p); },
        getOwnPropertyDescriptor(t, p) { note(p); return Reflect.getOwnPropertyDescriptor(t, p); },
        ownKeys(t) { reads.add("<enumerates every key>"); return Reflect.ownKeys(t); },
    });
    __pyMarkKw(px);
    call(px);
    return reads;
}

test("every declared keyword consumer has a read-set probe (no unprobed list)", () => {
    const d = declared();
    // #490 B1 moved date/datetime.replace, Decimal.quantize and random.choices
    // from declared lists to bound signatures (18 declared remain).
    assert.ok(d.size >= 18, `expected the ~18 declared consumers, found ${d.size}`);
    assert.deepEqual([...d.keys()].filter((q) => !(q in PROBES)).sort(), []);
    assert.deepEqual(Object.keys(PROBES).filter((q) => !d.has(q)).sort(), []);
});

test("declared keyword list == the keywords the implementation reads", () => {
    for (const [qual, names] of declared()) {
        const reads = recordReads(PROBES[qual]);
        assert.deepEqual([...reads].sort(), [...names].sort(),
            `${qual}: declared (${names}) != read (${[...reads]})`);
    }
});

const CORPUS = path.resolve(path.dirname(fileURLToPath(import.meta.url)),
    "../../../tests/differential/corpus.d/kw_decl_spots.json");
const rows = JSON.parse(readFileSync(CORPUS, "utf8"));

test("every declared keyword has >= 1 pinned CPython row, and every row's keyword is declared", () => {
    const tags = new Set(rows.filter((r) => r.kw).map((r) => r.kw));
    const want = new Set();
    for (const [qual, names] of declared()) for (const k of names) want.add(`${qual}:${k}`);
    const sigBound = (tag) => {
        const [qual, k] = tag.split(":");
        const fn = stamped().get(qual);
        return !!fn && typeof fn.__pysig__ === "string" && !own(fn, "__pykwnames__")
            && new RegExp(`[(,]\\s*${k}\\s*=`).test(fn.__pysig__);
    };
    assert.deepEqual([...want].filter((t) => !tags.has(t)).sort(), [], "declared keyword without a pinned row");
    assert.deepEqual([...tags].filter((t) => !want.has(t) && !sigBound(t)).sort(), [],
        "pinned row for a keyword that is neither declared nor in the stamped signature");
});

// Anti-vacuity: the two checks above must go RED on the mutant the class
// is about — a list that drops a keyword the implementation reads.
test("negative control: dropping `tz` from datetime.astimezone's list goes RED", () => {
    const fn = datetime.datetime.prototype.astimezone;
    const saved = fn.__pykwnames__;
    try {
        fn.__pykwnames__ = saved.filter((k) => k !== "tz");
        const reads = recordReads(PROBES["datetime.datetime.astimezone"]);
        assert.notDeepEqual([...reads].sort(), [...fn.__pykwnames__].sort());
        const want = new Set();
        for (const [qual, names] of declared()) for (const k of names) want.add(`${qual}:${k}`);
        assert.ok(rows.some((r) => r.kw === "datetime.datetime.astimezone:tz") && !want.has("datetime.datetime.astimezone:tz"));
    } finally {
        fn.__pykwnames__ = saved;
    }
});

// ---------------------------------------------------------------------------
// (3) POSITIONAL READ-SET PROBE (#490 B1). A consumer that reads only a
// keyword bag (`replace(kw = {})`, `quantize(exp, { rounding })`) takes a
// POSITIONAL argument as the bag and silently drops it:
// `date(2020, 1, 1).replace(2021)` was 2020-01-01. For every declared consumer
// and every consumer B1 converted to a bound signature, each CPython
// POSITIONAL-OR-KEYWORD parameter it implements must be readable
// positionally: through the SHIPPED call helpers, f(..., v) == f(..., p=v),
// and both differ from the call that omits it (so the probe value is live).
// The classification (exempt / probed) is DERIVED from the CPython signature.
import { __pyKwArgs, __pyCallKw, __pyFwd, __pyStamp } from "../runtime.js";

// CPython 3.14 signatures (inspect.signature; `repeat`/`deque` from the docs).
const CPY = {
    "cmath.isclose": "(a, b, *, rel_tol=1e-09, abs_tol=0.0)",
    "math.isclose": "(a, b, *, rel_tol=1e-09, abs_tol=0.0)",
    "math.prod": "(iterable, /, *, start=1)",
    "collections.deque": "(iterable=(), maxlen=None)",
    "collections.OrderedDict.move_to_end": "(key, last=True)",
    "collections.OrderedDict.popitem": "(last=True)",
    "collections.namedtuple": "(typename, field_names, *, rename=False, defaults=None, module=None)",
    "datetime.datetime": "(year, month, day, hour=0, minute=0, second=0, microsecond=0, tzinfo=None, *, fold=0)",
    "datetime.datetime.astimezone": "(tz=None)",
    "heapq.merge": "(*iterables, key=None, reverse=False)",
    "itertools.repeat": "(object, times=None)",
    "itertools.count": "(start=0, step=1)",
    "itertools.zip_longest": "(*iterables, fillvalue=None)",
    "itertools.accumulate": "(iterable, func=None, *, initial=None)",
    "itertools.product": "(*iterables, repeat=1)",
    "itertools.groupby": "(iterable, key=None)",
    "json.dumps": "(obj, *, skipkeys=False, ensure_ascii=True, check_circular=True, allow_nan=True, cls=None, indent=None, separators=None, default=None, sort_keys=False, **kw)",
    "json.JSONEncoder": "(*, skipkeys=False, ensure_ascii=True, check_circular=True, allow_nan=True, sort_keys=False, indent=None, separators=None, default=None)",
    // B1 conversions: now bound through their stamped signature.
    "datetime.date.replace": "(year, month, day)",
    "datetime.datetime.replace": "(year, month, day, hour, minute, second, microsecond, tzinfo, *, fold=0)",
    "decimal.Decimal.quantize": "(exp, rounding=None, context=None)",
    "random.choices": "(population, weights=None, *, cum_weights=None, k=1)",
};
const CONVERTED = ["datetime.date.replace", "datetime.datetime.replace", "decimal.Decimal.quantize", "random.choices"];

// Positional parameters (po + pok, in order) and the pok subset.
function positional(sig) {
    const body = sig.replace(/^[OVC]?\(/, "").replace(/\)$/, "").split(",").map((t) => t.trim()).filter(Boolean);
    const names = [], pokNames = [];
    const slash = body.indexOf("/");
    for (let i = 0; i < body.length; i++) {
        const t = body[i];
        if (t === "/") continue;
        if (t.startsWith("*")) break;
        const nm = t.split("=")[0].trim();
        names.push(nm);
        if (i > slash) pokNames.push(nm);
    }
    return { names, pok: pokNames };
}
// qual -> the pok parameters that must be positionally readable.
function atRisk() {
    const out = new Map();
    for (const [qual, kws] of declared()) out.set(qual, positional(CPY[qual] ?? "()").pok.filter((p) => kws.includes(p)));
    for (const qual of CONVERTED) out.set(qual, positional(CPY[qual]).pok);
    return out;
}

const { OrderedDict } = collections;
const { Decimal } = decimal;
const mk = (kw) => (kw ? __pyMarkKw({ ...kw }) : null);
const viaFn = (fn) => (p, kw) => (kw ? __pyCallKw(fn, p, mk(kw)) : fn(...p));
const viaNew = (C) => (p, kw) => (kw ? new C(...__pyKwArgs(C, p, mk(kw))) : new C(...p));
const viaM = (recv, name) => (p, kw) => __pyFwd(recv(), name, kw ? [...p, mk(kw)] : p);
const take = (it, n = 6) => { const o = []; for (const x of it) { o.push(x); if (o.length >= n) break; } return o; };
const iso = (v) => v.isoformat();
// qual -> { args: a live value per positional parameter, call, norm }
const POS = {
    "collections.deque": { args: [[1, 2, 3], 2], call: viaFn(collections.deque), norm: (v) => [...v] },
    "collections.OrderedDict.move_to_end": { args: ["a", false],
        call: (p, kw) => { const od = new OrderedDict([["a", 1], ["b", 2]]); __pyFwd(od, "move_to_end", kw ? [...p, mk(kw)] : p); return [...od.keys()]; } },
    "collections.OrderedDict.popitem": { args: [false], call: viaM(() => new OrderedDict([["a", 1], ["b", 2]]), "popitem") },
    "datetime.datetime": { args: [2020, 1, 2, 3, 4, 5, 6, timezone.utc], call: viaNew(DT), norm: iso },
    "datetime.datetime.astimezone": { args: [new timezone(new datetime.timedelta(0, 11 * 3600 + 17 * 60))],
        call: viaM(() => new DT(2020, 1, 2, 3, 4, 5, 0, timezone.utc), "astimezone"), norm: iso },
    "itertools.repeat": { args: ["a", 2], call: viaFn(itertools.repeat), norm: (v) => take(v) },
    "itertools.count": { args: [5, 2], call: viaFn(itertools.count), norm: (v) => take(v, 3) },
    "itertools.accumulate": { args: [[1, 2, 3], (a, b) => a * b], call: viaFn(itertools.accumulate), norm: (v) => take(v) },
    "itertools.groupby": { args: [[1, 3, 2, 4], (x) => x % 2], call: viaFn(itertools.groupby), norm: (v) => take(v).map((g) => g[0]) },
    "datetime.date.replace": { args: [2021, 3, 4], call: viaM(() => new date(2020, 1, 1), "replace"), norm: iso },
    "datetime.datetime.replace": { args: [2021, 2, 3, 4, 5, 6, 7, timezone.utc],
        call: viaM(() => new DT(2020, 1, 1, 9, 9, 9), "replace"), norm: iso },
    // context: the only implemented value is None (== the default), so the
    // live probe value is a non-None context, which must be LOUD either way.
    "decimal.Decimal.quantize": { args: [new Decimal("0.1"), decimal.ROUND_DOWN, { ctx: 1 }],
        call: viaM(() => new Decimal("1.29"), "quantize"), norm: (v) => String(v) },
    "random.choices": { args: [["x", "y", "z", "w"], [0, 0, 1, 0]],
        call: (p, kw) => { random.seed(7); return viaFn(random.choices)(p, kw); } },
};
const outcome = (f, norm) => {
    try { const v = f(); return JSON.stringify(norm ? norm(v) : v); } catch (e) { return `raise:${e.name}`; }
};
// Failures (empty = every at-risk parameter of `qual` is positionally readable).
function positionalFailures(qual, params) {
    const pr = POS[qual];
    const names = positional(CPY[qual]).names;
    const bad = [];
    for (const p of params) {
        const i = names.indexOf(p);
        const pos = outcome(() => pr.call(pr.args.slice(0, i + 1), null), pr.norm);
        const kw = outcome(() => pr.call(pr.args.slice(0, i), { [p]: pr.args[i] }), pr.norm);
        const dflt = outcome(() => pr.call(pr.args.slice(0, i), null), pr.norm);
        if (pos !== kw) bad.push(`${qual}:${p} positional ${pos} != keyword ${kw}`);
        if (pos === dflt) bad.push(`${qual}:${p} positional ${pos} == omitted (value dropped, or a dead probe)`);
    }
    return bad;
}

test("every declared/converted consumer is classified from its CPython signature", () => {
    const risk = atRisk();
    assert.deepEqual([...risk.keys()].filter((q) => !(q in CPY)).sort(), [], "consumer without a CPython signature");
    const probed = [...risk].filter(([, ps]) => ps.length > 0).map(([q]) => q).sort();
    assert.deepEqual(probed.filter((q) => !(q in POS)), [], "positional-or-keyword consumer without a positional probe");
    assert.deepEqual(Object.keys(POS).filter((q) => !probed.includes(q)).sort(), [], "stale positional probe");
    // exempt = every implemented keyword is keyword-only in CPython
    const exempt = [...risk].filter(([, ps]) => ps.length === 0).map(([q]) => q).sort();
    assert.deepEqual(exempt, ["cmath.isclose", "collections.namedtuple", "heapq.merge", "itertools.product",
        "itertools.zip_longest", "json.JSONEncoder", "json.dumps", "math.isclose", "math.prod"]);
});

test("converted consumers carry CPython's positional order in their stamped signature", () => {
    for (const qual of CONVERTED) {
        const fn = stamped().get(qual);
        assert.ok(fn && typeof fn.__pysig__ === "string" && !own(fn, "__pykwnames__"), `${qual} is not signature-bound`);
        assert.deepEqual(positional(fn.__pysig__).names, positional(CPY[qual]).names, qual);
    }
});

test("every positional-or-keyword parameter is readable positionally (shipped call helpers)", () => {
    const bad = [];
    for (const [qual, ps] of atRisk()) if (ps.length) bad.push(...positionalFailures(qual, ps));
    assert.deepEqual(bad, []);
});

test("every positional-or-keyword parameter has a CPython-pinned positional row in posarg_spots.json", () => {
    const posRows = JSON.parse(readFileSync(path.join(path.dirname(CORPUS), "posarg_spots.json"), "utf8"));
    const tags = new Set(posRows.filter((r) => r.pos).map((r) => r.pos));
    const want = [];
    for (const [qual, ps] of atRisk()) for (const p of ps) want.push(`${qual}:${p}`);
    assert.deepEqual(want.filter((t) => !tags.has(t)).sort(), [], "positional-or-keyword parameter without a pinned row");
    assert.deepEqual([...tags].filter((t) => !want.includes(t)).sort(), [], "row for a parameter that is not positional-or-keyword");
});

// Anti-vacuity: reverting a converted consumer to its pre-fix bag-only form
// (stamped as the old declared consumer) must turn the positional probe RED.
function withMutant(proto, name, qual, kwnames, mutant, body) {
    const saved = Object.getOwnPropertyDescriptor(proto, name);
    __pyStamp(mutant, qual, true);
    mutant.__pykwnames__ = kwnames;
    Object.defineProperty(proto, name, { ...saved, value: mutant });
    try { body(); } finally { Object.defineProperty(proto, name, saved); }
}
test("negative control: date.replace reverted to bag-only goes RED", () => {
    withMutant(date.prototype, "replace", "datetime.date.replace", ["year", "month", "day"],
        function replace(kw = {}) { return new date(kw.year ?? this.year, kw.month ?? this.month, kw.day ?? this.day); },
        () => {
            const bad = positionalFailures("datetime.date.replace", ["year", "month", "day"]);
            for (const p of ["year", "month", "day"]) {
                assert.ok(bad.some((b) => b.startsWith(`datetime.date.replace:${p} `)), bad.join("\n"));
            }
        });
});
test("negative control: Decimal.quantize reverted to a `{ rounding }` bag goes RED", () => {
    const real = Decimal.prototype.quantize;
    withMutant(Decimal.prototype, "quantize", "decimal.Decimal.quantize", ["rounding"],
        function quantize(exp, opts = {}) { return real.call(this, exp, opts.rounding ?? null); },
        () => {
            const bad = positionalFailures("decimal.Decimal.quantize", ["rounding"]);
            assert.ok(bad.some((b) => b.startsWith("decimal.Decimal.quantize:rounding")), bad.join("\n"));
        });
});
