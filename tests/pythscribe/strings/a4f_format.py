#!/usr/bin/env python3
"""V-A4-10 -- formatting equals CPython (spec 22-10-26-lib-a4-string-subset, plan A4-F exit; R-A4-40..R-A4-42).

    python tests/pythscribe/strings/a4f_format.py [--seed N] [--per-kernel N] [--mutant M] [--json FILE]

One run = a seeded corpus of FORMATTING kernels (every admitted presentation x precision / width / fill / align /
sign / '#' / '0' / grouping, `str()` / `repr()` / `format()` / `'..'.format()`, the numeric `!r` / `!s`, int / bool
/ None / str operands) x values (floats drawn from BIT PATTERNS: subnormals, +-0.0, +-inf, nan, powers of 2 and 10
and their neighbours, exact ties at the printed precision, the 1e16 / 1e-5 thresholds, huge and tiny exponents;
i64 edges; non-ASCII / astral strings) + the nine validation SPOTs, run on four legs:

  cpython   the pinned oracle 3.14.7 (the expectation; every SPOT's stated value is checked against it too)
  js        the JS twin (`pyths compile --target js`, the shipped runtime)
  wasmtime  the WASM kernel through the pip `@wasm` (wasmtime; it must be the SERVER lane: admitted)
  glue      the WASM kernel through the node glue (`pyths compile --target js+wasm`; one module, every kernel)

INTEGRITY first (rows loaded == run == compared on every leg; each WASM leg's positive control), then every leg ==
CPython on every row (values; exception TYPES).

Mutants (V-A4-10's paired negative controls, each a codec built with `--cfg pyths_numtext_mutant="<name>"` through the
SAME layout build, spliced with `pyths splice --crm-blob`): half-away (RED on `f'{0.125:.2f}'`), 17-digit-repr (RED on
`str(0.1)`), exp-threshold (RED on `repr(1e16)`), byte-width (RED on `f'{"é":>3}'`) -- each must turn its SPOT RED on
BOTH WASM hosts (node glue + wasmtime) while the same pipeline with the COMMITTED blob is GREEN (the sandwich).
Exit: 0 GREEN, 1 RED, 2 a prerequisite is missing (named).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import shutil
import struct
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import _a4legs as L  # noqa: E402

REPO = L.REPO
SEED = 20261029
PER_KERNEL = 24
CRM = REPO / "crates" / "pyths_codegen_wasm" / "src" / "crm"
MUTANTS = {
    "half-away": ("half_away", "spot_tie"),
    "17-digit-repr": ("seventeen_digit_repr", "spot_str01"),
    "exp-threshold": ("exp_threshold_1e21", "spot_repr1e16"),
    "byte-width": ("byte_width", "spot_width_e"),
}


@dataclass
class Kernel:
    kid: str
    params: tuple
    body: tuple
    ret: str = "str"
    helpers: tuple = ()
    spec: str | None = None


@dataclass
class Row:
    kid: str
    rid: str
    args: tuple
    expect: object = None


@dataclass
class Corpus:
    kernels: dict = field(default_factory=dict)
    rows: list = field(default_factory=list)


FLOAT_SPECS = ["", ".2f", ".0f", ".3f", ".1f", "f", "F", "e", ".2e", "E", ".0e", "g", ".3g", ".10g", "G", ".1g",
               "%", ".1%", ".0%", ",.2f", ",", "_.3f", "+.2f", " .1e", "012.3f", "*^14.2f", "é>12", "<10", "#.0f",
               "#g", ".17g", ".20f", "=+12,.1f", "010,.2f", ".4", ".12", "#.3e", "-^9.1%", "0=11_.4g"]
INT_SPECS = ["", "d", "05d", ",", "_", "x", "#x", "X", "#X", "b", "#b", "_b", "o", "#o", "+", " ", ">8", "^9",
             "*<7", "e", ".2f", "%", "=+10,", "010,", "#_x", "+08_d", ".3g"]
STR_SPECS = [">6", "*^7", ".2", "<4.1", "0>5", "é^9", "s", ">1", ".0", "𝔸<4"]


def special_floats() -> list[float]:
    xs = [0.0, -0.0, math.inf, -math.inf, math.nan, 5e-324, -5e-324, 2.2250738585072014e-308, 1.7976931348623157e308,
          0.1, 0.5, 1.5, 2.5, -2.5, 0.125, 0.375, 2.675, 1.005, 1234567.891, 9.995, 0.05, 0.25, 999999.5, 0.9999995,
          1e16, 1e15, 9999999999999998.0, 1e-5, 1e-4, 0.00009999999999999999, 1e21, 1e22, 123456789.0, -1e100, 1e300]
    for e in (-300, -20, -7, -5, -4, -1, 1, 5, 15, 16, 17, 20, 21, 22, 100):
        p = 10.0 ** e
        xs += [math.nextafter(p, math.inf), math.nextafter(p, 0.0)]
    for m in (1, 2, 3, 5):
        for k in range(1, 2 ** m, 2):
            xs.append(k / 2 ** m)
    return xs


def bit_float(r: random.Random) -> float:
    if r.random() < 0.6:
        while True:
            x = struct.unpack(">d", r.getrandbits(64).to_bytes(8, "big"))[0]
            if not math.isnan(x):
                return x
    return round(r.uniform(-1e6, 1e6), r.randint(0, 8))


INT_EDGES = [0, 1, -1, 7, -42, 255, 1000, -1000, 123456, 2 ** 31 - 1, -2 ** 31, 2 ** 53 + 1, 2 ** 63 - 1, -2 ** 63,
             10 ** 18, 0xDEADBEEF]
STRS = ["", "a", "ab", "é", "aé", "日本語", "𝔸", "a𝔸b", "\x00", "hello world", "é" * 7]


def build(seed: int = SEED, per: int = PER_KERNEL) -> Corpus:
    r = random.Random(seed)
    c = Corpus()

    def k(kid, params, *body, spec=None):
        c.kernels[kid] = Kernel(kid, tuple(params), tuple(body), spec=spec)

    floats = special_floats()
    for i, s in enumerate(FLOAT_SPECS):
        k(f"f{i}", [("x", "float")], f"return f'{{x:{s}}}'" if s else "return f'{x}'", spec=s)
    k("f_str", [("x", "float")], "return str(x)")
    k("f_repr", [("x", "float")], "return repr(x)")
    k("f_format", [("x", "float")], "return format(x, '.3e') + '|' + format(x)")
    k("f_conv", [("x", "float")], "return f'{x!r:>26}|{x!s:*<8}'")
    k("f_wrap", [("x", "float")], "return f'[{x}] {x:.1f}!'")
    for i, s in enumerate(INT_SPECS):
        k(f"i{i}", [("n", "int")], f"return f'{{n:{s}}}'" if s else "return f'{n}'", spec=s)
    k("i_str", [("n", "int")], "return str(n) + repr(n)")
    k("i_template", [("n", "int"), ("x", "float")], "return '{}:{:>5}|{!r}'.format(n, x, n)")
    k("b_all", [("flag", "bool")], "return str(flag) + f'{flag}' + f'{flag:>5}' + f'{flag:d}' + f'{flag!r}' + format(flag, '.1f')")
    k("n_all", [("n", "int")], "return str(None) + f'{None}' + f'{None!r:>6}' + str(n)")
    for i, s in enumerate(STR_SPECS):
        k(f"t{i}", [("t", "str")], f"return f'{{t:{s}}}'")
    k("t_misc", [("t", "str"), ("n", "int")], "return format(t, '>5') + '{}|{}'.format(t, n) + f'{t!s:>3}' + str(t)")
    # the nine validation SPOTs (V-A4-10)
    spots = [("spot_tie", [("x", "float")], "return f'{x:.2f}'", (0.125,), "0.12"),
             ("spot_2675", [("x", "float")], "return f'{x:.2f}'", (2.675,), "2.67"),
             ("spot_str01", [("x", "float")], "return str(x)", (0.1,), "0.1"),
             ("spot_repr1e16", [("x", "float")], "return repr(x)", (1e16,), "1e+16"),
             ("spot_repr1e5", [("x", "float")], "return repr(x)", (1e-5,), "1e-05"),
             ("spot_group", [("x", "float")], "return f'{x:,.2f}'", (1234567.891,), "1,234,567.89"),
             ("spot_pct", [("x", "float")], "return f'{x:.0%}'", (0.5,), "50%"),
             ("spot_width_e", [("t", "str")], "return f'{t:>3}'", ("é",), "  é"),
             ("spot_negzero", [("x", "float")], "return f'{x}'", (-0.0,), "-0.0")]
    for kid, params, body, args, want in spots:
        k(kid, params, body)
        c.rows.append(Row(kid, kid, args, want))
    for kid, kern in c.kernels.items():
        if kid.startswith("spot_"):
            continue
        ptypes = [t for _, t in kern.params]
        for j in range(per):
            args = []
            for t in ptypes:
                if t == "float":
                    args.append(floats[j] if j < len(floats) and r.random() < 0.6 else (r.choice(floats) if r.random() < 0.5 else bit_float(r)))
                elif t == "int":
                    args.append(r.choice(INT_EDGES) if r.random() < 0.5 else r.randint(-2 ** 63, 2 ** 63 - 1))
                elif t == "bool":
                    args.append(j % 2 == 0)
                else:
                    args.append(r.choice(STRS))
            c.rows.append(Row(kid, f"{kid}_{j}", tuple(args)))
    return c


# ------------------------------------------------------------------------------------------------ known JS divergences
# none today: main's fmtproto1 fixed the last one (an `=`-aligned grouped number whose fill is not `0`). A pin is
# STRICT: a class that stops diverging is RED until it is unpinned.
KNOWN_JS_DIVERGENCES: dict = {}


# ------------------------------------------------------------------------------------------------ the glue leg
NODE_DRIVER = r'''
const [entry, callsPath] = process.argv.slice(2);
const fs = await import("node:fs");
const { pathToFileURL } = await import("node:url");
const mod = await import(pathToFileURL(entry).href);
const calls = JSON.parse(fs.readFileSync(callsPath, "utf8"));
const S = (cps) => String.fromCodePoint(...cps);
const F = (t) => (t === "inf" ? Infinity : t === "-inf" ? -Infinity : t === "nan" ? NaN : Number(t));
const out = [];
for (const [name, rid, args] of calls) {
  const vals = args.map((a) => (a[0] === "s" ? S(a[1]) : a[0] === "i" ? BigInt(a[1]) : a[0] === "f" ? F(a[1]) : a[1]));
  try {
    const v = mod[name](...vals);
    out.push([rid, typeof v === "string" ? ["ok", ["s", Array.from(v, (c) => c.codePointAt(0))]] : ["ok", ["r", Array.from(String(v), (c) => c.codePointAt(0))]]]);
  } catch (e) { out.push([rid, ["err", (e && (e.__pyname__ || e.name)) || "Error", []]]); }
}
console.log("A4FGLUE:" + JSON.stringify(out));
'''


def module_source(corpus: Corpus, kids) -> str:
    return "".join(L.kernel_def(corpus.kernels[kid], decorate=True) + "\n" for kid in kids)


def compile_module(pyths: str, corpus: Corpus, kids, d: Path, placeholders: bool = False):
    d.mkdir(parents=True, exist_ok=True)
    ps = d / "k.ps"
    ps.write_text(module_source(corpus, kids), encoding="utf-8", newline="\n")
    env = os.environ | {"PYTHS_NO_CACHE": "1", "PYTHS_WASM_OPT": str((d / ".no-wasm-opt").resolve())}
    cmd = [pyths, "compile", str(ps), "--target", "js+wasm", "-o", str(d / "k.js"), "--no-dts", "--quiet"]
    if placeholders:
        cmd.append("--emit-placeholders")
    rc, out, err = L.run(cmd, cwd=d, env=env)
    if rc != 0 or not (d / "k.wasm").is_file():
        return f"compile rc={rc}: {L.first_error(out + err)}"
    for f in ("k.js", "k.glue.js"):
        if (d / f).is_file():
            L.rewire(d / f)
    return None


def run_node(node: str, corpus: Corpus, rows, d: Path) -> dict:
    (d / "drv.mjs").write_text(NODE_DRIVER, encoding="utf-8", newline="\n")
    calls = [[L.fn_name(r.kid), r.rid, [L._arg_record(v) for v in r.args]] for r in rows]
    (d / "calls.json").write_text(json.dumps(calls), encoding="utf-8", newline="\n")
    # the GLUE module's own entries: a float parameter takes ANY JS number as a float (the k.js re-exports are the
    # exact-float `__pyx$` entries, which reroute an integral number -- 0.0, 1e290 -- to the JS twin as an int)
    rc, out, err = L.run([node, str(d / "drv.mjs"), str(d / "k.glue.js"), str(d / "calls.json")], cwd=d)
    for ln in reversed(out.splitlines()):
        if ln.startswith("A4FGLUE:"):
            return {rid: L.decode_outcome(o) for rid, o in json.loads(ln[len("A4FGLUE:"):])}
    return {r.rid: L.harness_outcome(f"node rc={rc}: {(err or out)[-600:]}") for r in rows}


# ------------------------------------------------------------------------------------------------ raw wasmtime
WASMTIME_DRIVER = r'''
import json, sys
from wasmtime import Engine, Store, Module, Instance
data = open(sys.argv[1], "rb").read()
calls = json.loads(open(sys.argv[2], encoding="utf-8").read())
store = Store(Engine())
inst = Instance(store, Module(store.engine, data), [])
ex = inst.exports(store)
mem, hp = ex["memory"], ex["__heap_ptr"]
def arg(rec):
    tag, v = rec
    if tag == "s":  # a host str argument: a fresh [u32 len][UTF-8 bytes] record (D-A3)
        b = "".join(map(chr, v)).encode("utf-8")
        p = ex["__alloc"](store, 4 + len(b))
        mem.write(store, len(b).to_bytes(4, "little") + b, p)
        return p
    return float(v) if tag == "f" else int(v) if tag == "i" else int(bool(v)) if tag == "b" else None
out = []
for name, rid, recs in calls:
    sp = hp.value(store)
    try:
        p = ex[name](store, *[arg(r) for r in recs])
        n = int.from_bytes(bytes(mem.read(store, p, p + 4)), "little")
        t = bytes(mem.read(store, p + 4, p + 4 + n)).decode("utf-8")
        out.append([rid, ["ok", ["s", [ord(c) for c in t]]]])
    except Exception as e:
        out.append([rid, ["err", type(e).__name__, [ord(c) for c in str(e)[:200]]]])
    hp.set_value(store, sp)
print("A4FWT:" + json.dumps(out))
'''


def run_wasmtime_raw(corpus: Corpus, rows, d: Path) -> dict:
    (d / "wt.py").write_text(WASMTIME_DRIVER, encoding="utf-8", newline="\n")
    calls = [[L.fn_name(r.kid), r.rid, [L._arg_record(v) for v in r.args]] for r in rows]
    (d / "wtcalls.json").write_text(json.dumps(calls), encoding="utf-8", newline="\n")
    rc, out, err = L.run([sys.executable, str(d / "wt.py"), str(d / "k.wasm"), str(d / "wtcalls.json")], cwd=d)
    for ln in reversed(out.splitlines()):
        if ln.startswith("A4FWT:"):
            return {rid: L.decode_outcome(o) for rid, o in json.loads(ln[len("A4FWT:"):])}
    return {r.rid: L.harness_outcome(f"wasmtime rc={rc}: {(err or out)[-600:]}") for r in rows}


# ------------------------------------------------------------------------------------------------ F.3: the parse half
PARSE_DRIVER = r'''
import json, struct, sys
from wasmtime import Engine, Store, Module, Instance, Memory, MemoryType, Limits
data = open(sys.argv[1], "rb").read()
rows = json.loads(open(sys.argv[2], encoding="utf-8").read())
no_scratch = sys.argv[3] == "1"
store = Store(Engine())
mem = Memory(store, MemoryType(Limits(64, None)))
inst = Instance(store, Module(store.engine, data), [mem])
ex = inst.exports(store)
pf, pi = ex["num_parse_float"], ex["num_parse_int"]
W, OUT = 1 << 20, (1 << 20) - 64
out = []
for r in rows:
    b = r["s"].encode("ascii")
    mem.write(store, b, W)
    if r["t"] == "pf":
        st = pf(store, W, len(b), 0 if no_scratch else W + len(b) + 16, OUT)
        got = ["ok", bytes(mem.read(store, OUT, OUT + 8))[::-1].hex()] if st == 1 else ["err"]
    else:
        st = pi(store, W, len(b), r["b"], OUT)
        got = (["ok", str(struct.unpack("<q", bytes(mem.read(store, OUT, OUT + 8)))[0])] if st == 1
               else ["big"] if st == -1 else ["err"])
    out.append(got)
print("A4FPARSE:" + json.dumps(out))
'''
REFERENCE = REPO / "crates" / "pyths_numtext" / "tests" / "reference.jsonl"


def run_parse_wasm(work: Path, no_scratch: bool = False, blob: Path = CRM / "blob" / "num.wasm") -> Verdict:
    """F.3: the SHIPPED codec unit's `num_parse_float` / `num_parse_int` exports (the committed blob, on wasmtime)
    equal CPython's `float(s)` / `int(s, base)` on every ASCII-grammar row of the CPython-generated reference.
    `no_scratch` = the mutant without the PEP 515 copy space (every underscore row must go RED)."""
    v = Verdict()
    rows = [json.loads(ln) for ln in REFERENCE.read_text(encoding="ascii").splitlines()]
    rows = [r for r in rows if r["t"] in ("pf", "pi")]
    work.mkdir(parents=True, exist_ok=True)
    (work / "parse.py").write_text(PARSE_DRIVER, encoding="utf-8", newline="\n")
    (work / "rows.json").write_text(json.dumps(rows), encoding="utf-8", newline="\n")
    rc, out, err = L.run([sys.executable, str(work / "parse.py"), str(blob), str(work / "rows.json"),
                          "1" if no_scratch else "0"], cwd=work, timeout=900)
    got = None
    for ln in reversed(out.splitlines()):
        if ln.startswith("A4FPARSE:"):
            got = json.loads(ln[len("A4FPARSE:"):])
    if got is None or len(got) != len(rows):
        v.problems.append(f"INTEGRITY: the parse leg ran {None if got is None else len(got)} of {len(rows)} rows "
                          f"(rc={rc}: {(err or out)[-400:]})")
        return v
    for r, g in zip(rows, got):
        want = r["r"]
        ok = g == want
        if not ok and r["t"] == "pf" and g[0] == want[0] == "ok":
            a, b = struct.unpack(">d", bytes.fromhex(g[1]))[0], struct.unpack(">d", bytes.fromhex(want[1]))[0]
            ok = math.isnan(a) and math.isnan(b) and math.copysign(1, a) == math.copysign(1, b)
        if not ok:
            v.problems.append(f"{'float' if r['t'] == 'pf' else 'int'}({r['s']!r}"
                              f"{', ' + str(r['b']) if r['t'] == 'pi' else ''}): CPython {want} vs the codec {g}")
    v.stats.update({"parse_rows": len(rows), "float_rows": sum(r["t"] == "pf" for r in rows),
                    "int_rows": sum(r["t"] == "pi" for r in rows)})
    return v


# ------------------------------------------------------------------------------------------------ the verdict
@dataclass
class Verdict:
    problems: list = field(default_factory=list)
    pending: list = field(default_factory=list)
    stats: dict = field(default_factory=dict)

    @property
    def green(self) -> bool:
        return not self.problems and not self.pending


def same(a, b) -> bool:
    if a[0] == "err" or b[0] == "err":
        return a[0] == b[0] == "err" and a[1] == b[1]
    return a == b


def _short(x, n=200) -> str:
    s = repr(x)
    return s if len(s) <= n else s[:n] + "..."


def prerequisites(v: Verdict, legs) -> tuple:
    cmd, why = L.oracle_command()
    if cmd is None:
        v.pending.append(f"oracle: {why}")
    pyths, node = L.pyths_bin(), L.node_bin()
    if not pyths:
        v.pending.append("the `pyths` compiler (PYTHSCRIBE_PYTHS / target/release/pyths)")
    if ("glue" in legs or "js" in legs) and not node:
        v.pending.append("node on PATH")
    return cmd, pyths, node


def compare(corpus: Corpus, outs: dict, v: Verdict) -> None:
    rows = corpus.rows
    for leg, o in outs.items():
        if len(o) != len(rows):
            v.problems.append(f"INTEGRITY: {len(rows)} rows loaded, {len(o)} run on the {leg} leg")
        bad = [r.rid for r, x in zip(rows, o) if x[0] in ("harness", "refused", "compile")]
        if bad:
            i = [r.rid for r in rows].index(bad[0])
            v.problems.append(f"INTEGRITY / ADMISSION: the {leg} leg did not run {len(bad)} rows on the kernel "
                              f"(first {bad[0]}: {_short(o[i])})")
    if v.problems:
        return
    py = outs["cpython"]
    eq = {leg: 0 for leg in outs if leg != "cpython"}
    known_rows = {name: 0 for name in KNOWN_JS_DIVERGENCES}
    known_div = {name: 0 for name in KNOWN_JS_DIVERGENCES}
    for i, r in enumerate(rows):
        if r.expect is not None and py[i] != ("ok", ("s", r.expect)):
            v.problems.append(f"SPOT {r.rid}: CPython gave {py[i]!r}, validation.md states {r.expect!r}")
        known = next((n for n, pred in KNOWN_JS_DIVERGENCES.items() if pred(corpus.kernels[r.kid])), None)
        for leg in eq:
            if same(py[i], outs[leg][i]):
                eq[leg] += 1
            elif leg == "js" and known is not None:
                known_div[known] += 1
            else:
                v.problems.append(f"{leg} != CPython on {r.rid} args={_short(r.args)}: cpython={_short(py[i])} "
                                  f"{leg}={_short(outs[leg][i])}")
        if known is not None:
            known_rows[known] += 1
    if "js" in outs:
        for name, n in known_div.items():
            if known_rows[name] and n == 0:
                v.problems.append(f"JS twin XPASS: the pinned divergence `{name}` no longer diverges on any of its "
                                  f"{known_rows[name]} rows -- unpin it (KNOWN_JS_DIVERGENCES)")
    v.stats.update({"rows": len(rows), "kernels": len(corpus.kernels), "equal": eq, "js_known": known_div})


def run(seed: int = SEED, per: int = PER_KERNEL, legs=("cpython", "js", "wasmtime", "glue"),
        work: Path | None = None) -> Verdict:
    v = Verdict()
    corpus = build(seed, per)
    cmd, pyths, node = prerequisites(v, legs)
    if v.pending:
        return v
    own = work is None
    work = Path(tempfile.mkdtemp(prefix="a4f_")) if own else Path(work)
    try:
        outs = {"cpython": L.run_cpython(cmd, corpus, corpus.rows, work / "cpython")}
        if "js" in legs:
            outs["js"] = L.run_js(pyths, node, corpus, corpus.rows, work / "js")
        if "wasmtime" in legs:
            o, pc = L.run_wasmtime(corpus, corpus.rows, work / "wasmtime")
            outs["wasmtime"] = o
            recs = pc.get("records") or []
            if not recs or any(x.get("mode") != "server" for x in recs):
                v.problems.append(f"wasmtime: the positive control was not admitted ({recs})")
        if "glue" in legs:
            d = work / "glue"
            why = compile_module(pyths, corpus, list(corpus.kernels), d)
            if why:
                outs["glue"] = [("compile", why)] * len(corpus.rows)
            else:
                got = run_node(node, corpus, corpus.rows, d)
                outs["glue"] = [got.get(r.rid, L.harness_outcome("glue: row not run")) for r in corpus.rows]
        compare(corpus, outs, v)
    finally:
        if own:
            shutil.rmtree(work, ignore_errors=True)
    return v


# ------------------------------------------------------------------------------------------------ the mutant legs
def mutant_blob(cfg: str | None, out: Path) -> Path:
    """A full blob directory: the committed units, with `num.wasm` rebuilt under `--cfg pyths_numtext_mutant=cfg`
    (None = the committed num, the sandwich) at the committed layout."""
    out.mkdir(parents=True, exist_ok=True)
    for p in (CRM / "blob").glob("*"):
        shutil.copyfile(p, out / p.name)
    for n in ("layout.json", "notices.txt", "notices_num.txt"):
        shutil.copyfile(CRM / n, out / n)
    if cfg is None:
        return out
    b = out / "_build"
    rc, o, e = L.run([sys.executable, str(REPO / "scripts/crm/build_crm_blob.py"), "--out", str(b), "--units", "num",
                      "--layout-from", str(CRM / "layout.json"), f'--extra-rustflag=--cfg=pyths_numtext_mutant="{cfg}"'],
                     timeout=900)
    w = b / "blob" / "num.wasm"
    if rc != 0 or not w.is_file():
        raise RuntimeError(f"the mutant codec build failed (rc={rc}): {(e or o)[-800:]}")
    shutil.copyfile(w, out / "num.wasm")
    return out


def run_mutant(name: str, work: Path | None = None) -> Verdict:
    """The mutant's SPOT must be RED (!= CPython) on node glue AND wasmtime; the committed-blob sandwich GREEN."""
    v = Verdict()
    cfg, spot = MUTANTS[name]
    corpus = build()
    rows = [r for r in corpus.rows if r.kid.startswith("spot_")]
    corpus.rows = rows
    cmd, pyths, node = prerequisites(v, ("glue",))
    if v.pending:
        return v
    own = work is None
    work = Path(tempfile.mkdtemp(prefix="a4fm_")) if own else Path(work)
    try:
        py = dict(zip([r.rid for r in rows], L.run_cpython(cmd, corpus, rows, work / "cpython")))
        kids = [r.kid for r in rows]
        for label, blob_cfg in (("committed", None), ("mutant", cfg)):
            blob = mutant_blob(blob_cfg, work / f"blob_{label}")
            d = work / f"mod_{label}"
            why = compile_module(pyths, corpus, kids, d, placeholders=True)
            if why:
                v.problems.append(f"{label}: {why}")
                continue
            rc, o, e = L.run([pyths, "splice", "--crm-blob", str(blob), str(d / "k.wasm")], cwd=d)
            if rc != 0:
                v.problems.append(f"{label}: pyths splice --crm-blob failed: {(e or o)[-600:]}")
                continue
            hosts = {"glue": run_node(node, corpus, rows, d), "wasmtime": run_wasmtime_raw(corpus, rows, d)}
            for host, got in hosts.items():
                for r in rows:
                    ok = same(py[r.rid], got.get(r.rid, ("harness", "not run")))
                    v.stats[f"{label}/{host}/{r.rid}"] = "equal" if ok else _short(got.get(r.rid))
                    if label == "committed" and not ok:
                        v.problems.append(f"sandwich: the COMMITTED blob is not GREEN on {host} {r.rid}: "
                                          f"cpython={py[r.rid]} got={got.get(r.rid)}")
            for host in ("glue", "wasmtime"):
                if label == "mutant":
                    key = f"mutant/{host}/{spot}"
                    if v.stats.get(key, "equal") == "equal":
                        v.problems.append(f"mutant `{name}` stayed GREEN on {host} at {spot} (the control is vacuous)")
        v.stats["red_spot"] = spot
    finally:
        if own:
            shutil.rmtree(work, ignore_errors=True)
    return v


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--per-kernel", type=int, default=PER_KERNEL)
    ap.add_argument("--mutant", choices=sorted(MUTANTS))
    ap.add_argument("--legs", default="cpython,js,wasmtime,glue")
    ap.add_argument("--json", type=Path)
    a = ap.parse_args(argv)
    v = run_mutant(a.mutant) if a.mutant else run(a.seed, a.per_kernel, tuple(a.legs.split(",")))
    if a.json:
        a.json.write_text(json.dumps({"green": v.green, "problems": v.problems, "pending": v.pending,
                                      "stats": v.stats}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    for k, x in v.stats.items():
        print(f"[a4f] {k}: {x}")
    for p in v.pending:
        print(f"[a4f] PENDING {p}")
    for p in v.problems[:60]:
        print(f"[a4f] RED {p}")
    print(f"[a4f] {'GREEN' if v.green else 'PENDING' if not v.problems else 'RED'}"
          f"{' (mutant ' + a.mutant + ')' if a.mutant else ''}: {len(v.problems)} problem(s)")
    return 0 if v.green else 2 if not v.problems else 1


if __name__ == "__main__":
    sys.exit(main())
