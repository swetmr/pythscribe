#!/usr/bin/env python3
"""B1 bound to the SHIPPED data engine: an INT64 output-column overflow is refused at the first flagged row, never
wrapped (spine ML L.1; spec `specs/23-09-26-lib-data-engine-spine/LEAN_B1_B2.md` §1 + §3; validation V-L1).

    python verification/engine_b1_shipped_binding.py [--no-selftest]

Rows: (a) every `#guard batchIntOut <e> <rows> 0 = <outcome>` pin of `verification/JsWasmMirror.lean`, READ FROM
THE LEAN SOURCE, its count pinned (`EXPECTED_PINS`: a dropped or added pin fails loud); (b) the V-A2-8 seed rows: a
seeded generator of boundary-heavy batches over a fixed set of `WExp`-shaped kernels (`GEN_BATCHES`, `SEED`).

Legs per row (three, all equal; never model<->model):
  (1) MODEL: the pin's Lean literal (a); the Python transliteration of `batchIntOut` / `ovfW` / `evalW` below (b);
  (2) SHIPPED: the kernel compiled by the real release `pyths` engine and run through the shipped batch entry on
      wasmtime: `Series.map(f, engine=wasm)` for a one-column kernel, `DataFrame.apply(f, axis=1, engine=wasm)` for a
      two-column one. `ok` = the INT64 result column; `refused i` = `WasmOutputOverflow` (reason
      `output-int64-overflow`) naming row i;
  (3) CPYTHON: pandas `engine="python"` (`s.map(f)` / `df.apply(f, axis=1)`) for the values, and the REAL kernel
      source, AST-instrumented so that every int literal, name read and unary / binary result is checked (which
      also defeats CPython's constant folding), executed by CPython for the reference flag `ovfPy` (some
      intermediate or final value of the CPython trace leaves i64, a LITERAL-only intermediate included). The expected outcome is `refused` at the first such row, else
      `ok` with pandas' values.

Admission check (anti-vacuity a): every shipped call really ran the batch entry: exactly ONE crossing of the batch
invoker `runtime._Instance.call_batch` into a `__pyths_batch_*` export (counted at its entry, so a refused
batch counts too), `udf_for(f).
batch_crossings` grew by 1 on an `ok`, and the result column of an `ok` is `int64`. The apply lane's oracle note
(requirements D-1: pandas hands an all-`int64` row NumPy scalars, which wrap; the engine follows CPython and
refuses) is in `cpython_leg`.

Selftests (the paired negative controls, run in the same invocation; `--no-selftest` skips them for a debug run
only, and is itself RED under PYTHSCRIBE_REQUIRE_ORACLE=1, where a missing test-faults compiler is RED too): FALSE WORLD -- the `engine_ovf_ignore` compiler fault (the batch entry skips its row-boundary `__ovf` read;
test-faults `pyths` only) must turn every refused pin RED, W2/W3/W5 among them (asserted by name), each returning
EXACTLY the wrapped values (`wrapI64` of CPython's value) -- the wrap-on-store world `batchIntOut_wrapStore_fails`
refutes; PIN-DROPPED -- one `#guard batchIntOut` line removed from a copy of the Lean source must be RED on the pin
count; TRACE -- the reference oracle must give the Lean outcome on W3 and on every literal-only pin (L*), while a
final-value-only oracle and the round-1 operand-only oracle must each go RED on them (CPython leg only).

Exit: 0 GREEN, 1 RED, 2 a prerequisite is missing (named; under PYTHSCRIBE_REQUIRE_ORACLE=1 a missing prerequisite
is RED). Env: PYTHSCRIBE_PYTHS (the release compiler; default target/release/pyths), PYTHSCRIBE_PYTHS_TEST_FAULTS
or PYTHSCRIBE_TEST_FAULTS_PYTHS (the test-faults build; default target/test-faults/release/pyths). Inputs are fixed
and small (15 pins, 40 seeded batches of <= 6 rows), so nothing here grows with input.
"""
from __future__ import annotations

import argparse
import ast
import importlib.util
import os
import random
import re
import shutil
import sys
import tempfile
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LEAN = ROOT / "verification" / "JsWasmMirror.lean"

EXPECTED_PINS = 15
GEN_BATCHES = 40
SEED = 0xB1
I64_MIN, I64_MAX = -(2 ** 63), 2 ** 63 - 1
# the pins the spec names for the false world (LEAN_B1_B2.md §3: "must turn W2/W3/W5 RED")
FALSE_WORLD_REQUIRED = ("W2", "W3", "W5")
_PIN = re.compile(r"^#guard batchIntOut (?P<e>\(.*\)) (?P<rows>\[\[.*\]\]) 0 = (?P<out>\.ok \[[^\]]*\]|\.refused \d+)\s*$")


# --------------------------------------------------------------------------------------- the WExp model
def in_i64(v: int) -> bool:
    return I64_MIN <= v <= I64_MAX


def wrap_i64(n: int) -> int:
    """`PythExpandVerify.wrapI64` (`Int.bmod n (2^64)`)."""
    return ((n + 2 ** 63) % 2 ** 64) - 2 ** 63


def _tokens(s: str) -> list[str]:
    return re.findall(r'\(|\)|"[^"]*"|-?\d+|\.[a-z]+', s)


def parse_wexp(s: str):
    """`(.mul (.var "x") (.lit (-5)))` -> ('mul', ('var', 'x'), ('lit', -5)). Exactly the six `WExp` constructors."""
    toks = _tokens(s)
    pos = 0

    def atom():
        nonlocal pos
        t = toks[pos]
        if t == "(":
            pos += 1
            if toks[pos].startswith(".") or toks[pos] == "(":
                v = expr()
            else:  # a parenthesised literal, `(-5)`
                v = int(toks[pos])
                pos += 1
            assert toks[pos] == ")", (s, pos, toks[pos])
            pos += 1
            return v
        if t.startswith('"'):
            pos += 1
            return t[1:-1]
        pos += 1
        return int(t)

    def expr():
        nonlocal pos
        if toks[pos] == "(":
            return atom()
        op = toks[pos][1:]
        pos += 1
        arity = {"lit": 1, "var": 1, "neg": 1, "add": 2, "sub": 2, "mul": 2}[op]
        return (op, *[atom() for _ in range(arity)])

    v = expr()
    assert pos == len(toks), (s, toks[pos:])
    return v


def env_get(env, s):
    for k, v in env:
        if k == s:
            return v
    return None


def eval_py(e, env):
    op = e[0]
    if op == "lit":
        return e[1]
    if op == "var":
        return env_get(env, e[1])
    a = eval_py(e[1], env)
    if op == "neg":
        return None if a is None else -a
    b = eval_py(e[2], env)
    if a is None or b is None:
        return None
    return {"add": a + b, "sub": a - b, "mul": a * b}[op]


def eval_w(e, env):
    op = e[0]
    if op == "lit":
        return wrap_i64(e[1])
    if op == "var":
        v = env_get(env, e[1])
        return None if v is None else wrap_i64(v)
    a = eval_w(e[1], env)
    if op == "neg":
        return None if a is None else wrap_i64(-a)
    b = eval_w(e[2], env)
    if a is None or b is None:
        return None
    return wrap_i64({"add": a + b, "sub": a - b, "mul": a * b}[op])


def ovf_w(e, env) -> bool:
    """`JsWasmMirror.ovfW`, transliterated."""
    op = e[0]
    if op == "lit":
        return not in_i64(e[1])
    if op == "var":
        v = env_get(env, e[1])
        return v is not None and not in_i64(v)
    if op == "neg":
        a = eval_w(e[1], env)
        return ovf_w(e[1], env) or (a is not None and not in_i64(-a))
    a, b = eval_w(e[1], env), eval_w(e[2], env)
    if ovf_w(e[1], env) or ovf_w(e[2], env):
        return True
    return a is not None and b is not None and not in_i64({"add": a + b, "sub": a - b, "mul": a * b}[op])


def batch_int_out(e, rows):
    """`JsWasmMirror.batchIntOut e rows 0`, transliterated: ('ok', col) | ('refused', i)."""
    col = []
    for i, env in enumerate(rows):
        if ovf_w(e, env):
            return ("refused", i)
        w = eval_w(e, env)
        if w is None:
            return ("refused", i)
        col.append(w)
    return ("ok", col)


def free_vars(e) -> list[str]:
    if e[0] == "lit":
        return []
    if e[0] == "var":
        return [e[1]]
    out: list[str] = []
    for sub in e[1:]:
        for v in free_vars(sub):
            if v not in out:
                out.append(v)
    return out


def py_src(e) -> str:
    op = e[0]
    if op == "lit":
        return f"({e[1]})"
    if op == "var":
        return e[1]
    if op == "neg":
        return f"(-{py_src(e[1])})"
    return f"({py_src(e[1])} {dict(add='+', sub='-', mul='*')[op]} {py_src(e[2])})"


# ------------------------------------------------------------------------------------------ the pins
def lean_pins(src: str) -> list[dict]:
    pins = []
    for line in src.splitlines():
        m = _PIN.match(line)
        if not m:
            continue
        out = m["out"]
        want = ("ok", ast.literal_eval(out[len(".ok "):])) if out.startswith(".ok") else ("refused", int(out.split()[1]))
        pins.append({"e": parse_wexp(m["e"]), "rows": [list(r) for r in ast.literal_eval(m["rows"])],
                     "want": want, "text": line.strip()})
    return pins


def name_pins(pins: list[dict]) -> None:
    """The LEAN_B1_B2.md §1.2 witness names, recognised by shape (the false-world requirement is by name)."""
    xx = ("mul", ("var", "x"), ("var", "x"))
    w3 = ("add", ("sub", xx, xx), ("lit", 1))
    for p in pins:
        e, xs = p["e"], [env_get(r, "x") for r in p["rows"]]
        p["litOps"] = "+".join(sorted({op for op in _lit_only_ops(e)}))
        p["name"] = ("W1" if e == xx and xs == [3, 3037000499] else
                     "W2" if e == xx and xs == [3, 3037000500] else
                     "W3" if e == w3 and xs == [2 ** 40] else
                     "W4" if e == xx and xs == [2 ** 32, 2 ** 33] else
                     "W5" if e == ("neg", ("var", "x")) and xs == [I64_MIN] else
                     "W6" if e[0] == "lit" or (e[0] == "add" and e[2] == ("lit", I64_MIN)) else
                     "W7" if e == ("mul", ("var", "x"), ("var", "y")) else
                     f"L{p['litOps']}" if p.get("litOps") else "?")


def _lit_only_ops(e):
    """The ops of every literal-only (no `var`) operator subterm of `e`: the LITERAL-intermediate pins (L*)."""
    if e[0] in ("lit", "var"):
        return []
    subs = [x for x in e[1:]]
    out = [o for x in subs for o in _lit_only_ops(x)]
    if not free_vars(e):
        out.append(e[0])
    return out


# The literal-only intermediate pins (Codex D2a r1 B1 and siblings) that must be `refused`: a final-value-only or
# an operand-only (TracedInt) oracle calls each of them `ok`.
LITERAL_REQUIRED = 4


def pin_problems(src: str) -> tuple[list[dict], list[str]]:
    pins = lean_pins(src)
    probs = []
    if len(pins) != EXPECTED_PINS:
        probs.append(f"pin count: read {len(pins)} `#guard batchIntOut` pins from {LEAN.name}, expected "
                     f"EXPECTED_PINS={EXPECTED_PINS} (a dropped / added pin must be a reviewed change)")
    for p in pins:  # the Lean literal must be the model's own value (a typo in a pin is a statement bug)
        got = batch_int_out(p["e"], p["rows"])
        if got != p["want"]:
            probs.append(f"pin {p['text']!r}: the transliterated model gives {got}, the Lean literal {p['want']}")
    name_pins(pins)
    return pins, probs


# ------------------------------------------------------------------------------------- the seed rows
GEN_KERNELS = [
    ("mul", ("var", "x"), ("var", "x")),
    ("neg", ("var", "x")),
    ("add", ("var", "x"), ("var", "y")),
    ("sub", ("var", "x"), ("var", "y")),
    ("mul", ("var", "x"), ("var", "y")),
    ("add", ("sub", ("mul", ("var", "x"), ("var", "x")), ("mul", ("var", "x"), ("var", "x"))), ("lit", 1)),
    ("sub", ("mul", ("lit", 3), ("var", "x")), ("lit", 7)),
]


def gen_rows(seed: int = SEED, n: int = GEN_BATCHES) -> list[dict]:
    rnd = random.Random(seed)
    edges = [0, 1, -1, 2, 3, 2 ** 31, -(2 ** 31), 2 ** 32, 3037000499, 3037000500, -3037000500, 2 ** 40,
             2 ** 62, -(2 ** 62), I64_MAX, I64_MIN, I64_MAX - 1, I64_MIN + 1, 3074457345618258602]

    def val():
        return rnd.choice(edges) if rnd.random() < 0.6 else rnd.randint(I64_MIN, I64_MAX) >> rnd.randint(0, 62)

    out = []
    for _ in range(n):
        e = rnd.choice(GEN_KERNELS)
        vs = free_vars(e)
        rows = [[(v, val()) for v in vs] for _ in range(rnd.randint(1, 6))]
        out.append({"e": e, "rows": rows, "want": batch_int_out(e, rows), "name": "gen", "text": f"gen {e} {rows}"})
    return out


# ---------------------------------------------------------------------------------------- the legs
class _ExcursionProbe(ast.NodeTransformer):
    """Rewrites a kernel's OWN source so that EVERY int-valued expression node -- each literal, each name read,
    each unary / binary result -- passes through `__b1_chk__` before it is used (the `ovfPy` reference: some
    intermediate or final value of the CPython trace leaves i64). Wrapping a constant in a call also stops
    CPython's compile-time constant folding, so a LITERAL-only intermediate (`(9223372036854775807+1)-...`) is
    evaluated and seen like any other (Codex D2a r1 B1). A negated integer literal (`-5`, `-9223372036854775808`)
    is ONE literal, as `WExp.lit` and the pyths front end read it (Python's tokenizer has no negative literals)."""

    def _wrap(self, node: ast.expr) -> ast.expr:
        return ast.copy_location(ast.Call(ast.Name("__b1_chk__", ast.Load()), [node], []), node)

    def visit_Constant(self, node):
        return self._wrap(node) if type(node.value) is int else node

    def visit_Name(self, node):
        return self._wrap(node) if isinstance(node.ctx, ast.Load) and node.id != "__b1_chk__" else node

    def visit_UnaryOp(self, node):
        if isinstance(node.op, ast.USub) and isinstance(node.operand, ast.Constant) and type(node.operand.value) is int:
            return self._wrap(ast.copy_location(ast.Constant(-node.operand.value), node))
        self.generic_visit(node)
        return self._wrap(node)

    def visit_BinOp(self, node):
        self.generic_visit(node)
        return self._wrap(node)

    def visit_Subscript(self, node):  # `row['x']`: the value read is checked (the str key is no int literal)
        self.generic_visit(node)
        return self._wrap(node)


class _OperandOnlyInt(int):
    """MUTANT oracle (the round-1 `TracedInt`, kept only as the paired control of the fix): it sees an excursion
    only where a traced operand meets an operator, so CPython's constant folding hides a literal-only one."""
    hit = False

    @classmethod
    def _mk(cls, v: int) -> "_OperandOnlyInt":
        if not in_i64(v):
            cls.hit = True
        return cls(v)

    def __add__(self, o): return _OperandOnlyInt._mk(int(self) + int(o))
    def __radd__(self, o): return _OperandOnlyInt._mk(int(o) + int(self))
    def __sub__(self, o): return _OperandOnlyInt._mk(int(self) - int(o))
    def __rsub__(self, o): return _OperandOnlyInt._mk(int(o) - int(self))
    def __mul__(self, o): return _OperandOnlyInt._mk(int(self) * int(o))
    def __rmul__(self, o): return _OperandOnlyInt._mk(int(o) * int(self))
    def __neg__(self): return _OperandOnlyInt._mk(-int(self))


def _mutant_oracle(fn, mode: str):
    """The two wrong reference oracles the selftest must catch: `operand-only` (round 1) and `final-only`."""
    def run(*a):
        if mode == "final-only":
            v = fn(*a)
            return v, not in_i64(int(v))
        _OperandOnlyInt.hit = False
        wrapped = [(_OperandOnlyInt(x) if type(x) is int else {k: _OperandOnlyInt(w) for k, w in x.items()}) for x in a]
        v = int(fn(*wrapped))
        return v, _OperandOnlyInt.hit or not in_i64(v)
    return run


def excursion_traced(fn):
    """`fn`'s source, instrumented by `_ExcursionProbe`, compiled and returned as a function over the same globals.
    Calling it returns `(value, excursion)`: `excursion` is True iff some checked value left i64."""
    import inspect
    import textwrap

    tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
    fdef = tree.body[0]
    assert isinstance(fdef, ast.FunctionDef), fdef
    fdef.decorator_list = []
    fdef.args.args = [ast.arg(a.arg) for a in fdef.args.args]  # annotations are not evaluated
    fdef.returns = None
    tree = ast.fix_missing_locations(_ExcursionProbe().visit(tree))
    state = {"hit": False}

    def chk(v):
        if type(v) is int and not in_i64(v):
            state["hit"] = True
        return v

    ns = dict(fn.__globals__)
    ns["__b1_chk__"] = chk
    exec(compile(tree, f"<b1-traced {fn.__name__}>", "exec"), ns)
    traced = ns[fdef.name]

    def run(*a):
        state["hit"] = False
        v = traced(*a)
        chk(v)
        return v, state["hit"]

    return run


def kernel_module(cases: list[dict], work: Path, tag: str):
    """One module of plain module-level kernels (the engine reads and binds their source, R-A1-9)."""
    lines = ['"""engine_b1_shipped_binding kernels (generated)."""', ""]
    for i, c in enumerate(cases):
        vs = free_vars(c["e"]) or ["x"]
        body = py_src(c["e"])
        if len(vs) == 1:
            lines += [f"def k{i}({vs[0]}: int) -> int:", f"    return {body}", ""]
        else:
            lines += [f"def k{i}(row) -> int:"] + [f"    {v} = row[{v!r}]" for v in vs] + [f"    return {body}", ""]
        c["fn"], c["vars"] = f"k{i}", vs
    work.mkdir(parents=True, exist_ok=True)
    path = work / f"b1k_{tag}.py"
    path.write_text("\n".join(lines), encoding="utf-8")
    spec = importlib.util.spec_from_file_location(f"b1k_{tag}", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _frame(c):
    import pandas as pd

    cols = {v: [env_get(r, v) if env_get(r, v) is not None else 0 for r in c["rows"]] for v in c["vars"]}
    if len(c["vars"]) == 1:
        return pd.Series(cols[c["vars"][0]], dtype="int64")
    return pd.DataFrame({v: pd.Series(cols[v], dtype="int64") for v in c["vars"]})


def cpython_leg(c, fn, oracle: str = "ast") -> tuple:
    """pandas `engine="python"` values + the traced CPython flag, combined into the B1 outcome.

    `Series.map` hands the kernel Python ints, so pandas' value IS CPython's on every row. `DataFrame.apply(axis=1)`
    over an all-`int64` frame hands it NumPy `int64` scalars (requirements D-1, common row dtype `C = int64`), which
    WRAP where CPython's int does not; D-1 decides that the engine follows CPython there and refuses the overflow
    (a documented value-domain contract). So pandas' value is compared on every row whose CPython trace stays in
    i64, and the reference for an excursion row is the CPython-int trace of the same source."""
    obj = _frame(c)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # numpy's scalar-overflow warning on the D-1 apply rows
        vals = (obj.map(fn) if len(c["vars"]) == 1 else obj.apply(fn, axis=1)).tolist()
    run = excursion_traced(fn) if oracle == "ast" else _mutant_oracle(fn, oracle)
    for i, r in enumerate(c["rows"]):
        args = {v: (env_get(r, v) if env_get(r, v) is not None else 0) for v in c["vars"]}
        traced, hit = run(args[c["vars"][0]]) if len(c["vars"]) == 1 else run(args)
        if hit:
            if len(c["vars"]) == 1 and traced != vals[i]:
                raise AssertionError(f"traced CPython {traced} != pandas Series.map {vals[i]} at row {i}")
            return ("refused", i)
        if traced != vals[i]:
            raise AssertionError(f"traced CPython {traced} != pandas engine=python {vals[i]} at row {i}")
    return ("ok", [int(v) for v in vals])


def shipped_leg(c, fn) -> tuple:
    """The real engine through the shipped adapter. Admission (anti-vacuity a): the call crossed into wasm through
    THE batch invoker (`pythscribe.runtime._Instance.call_batch`, the one caller of a `__pyths_batch_*` export)
    exactly once -- counted at its entry, so a refused batch (whose status read raises inside it) counts too -- and,
    for an `ok`, the WasmUdf counter the adapter keeps (`udf_for(f).batch_crossings`) agrees."""
    from pythscribe import runtime as R
    from pythscribe import wasm
    from pythscribe.data import engine as E
    from pythscribe.decorators import WasmOutputOverflow

    obj = _frame(c)
    u = E.udf_for(fn)
    before = u.batch_crossings
    seen: list[str] = []
    real = R._Instance.call_batch

    def counting(self, fn_name, *a, **kw):
        seen.append(fn_name)
        return real(self, fn_name, *a, **kw)

    R._Instance.call_batch = counting
    try:
        got = obj.map(fn, engine=wasm) if len(c["vars"]) == 1 else obj.apply(fn, axis=1, engine=wasm)
        out = ("ok", [int(v) for v in got.tolist()])
        if str(got.dtype) != "int64":
            raise AssertionError(f"an ok INT64 column came back as {got.dtype}")
        if u.batch_crossings - before != 1:
            raise AssertionError(f"admission: udf_for(f).batch_crossings grew by {u.batch_crossings - before}, not 1")
    except WasmOutputOverflow as ex:
        if getattr(ex, "reason", None) != "output-int64-overflow":
            raise AssertionError(f"WasmOutputOverflow with reason {getattr(ex, 'reason', None)!r}") from ex
        out = ("refused", ex.row)
    finally:
        R._Instance.call_batch = real
    if len(seen) != 1 or not seen[0].startswith("__pyths_batch_"):
        raise AssertionError(f"admission: {len(seen)} batch-entry crossings ({seen}), expected exactly 1")
    return out


def _forget_udfs() -> None:
    from pythscribe.data import engine as E

    with E._UDFS_LOCK:
        E._UDFS.clear()


def run_world(cases: list[dict], work: Path, tag: str, pyths: str, fault: str | None) -> list[dict]:
    """Compile + run every case through the shipped engine (one world: the release compiler, or the test-faults
    compiler with one compiler fault), and the CPython leg on the same function objects."""
    cache = work / f"cache_{tag}"
    cache.mkdir(parents=True)
    env_keep = {k: os.environ.get(k) for k in ("PYTHSCRIBE_PYTHS", "PYTHSCRIBE_CACHE", "PYTHSCRIBE_TEST_COMPILER_FAULT",
                                               "PYTHSCRIBE_NO_JIT", "PYTHSCRIBE_TEST_FAULT")}
    os.environ["PYTHSCRIBE_PYTHS"] = pyths
    os.environ["PYTHSCRIBE_CACHE"] = str(cache)
    os.environ.pop("PYTHSCRIBE_NO_JIT", None)
    os.environ.pop("PYTHSCRIBE_TEST_FAULT", None)
    if fault:
        os.environ["PYTHSCRIBE_TEST_COMPILER_FAULT"] = fault
    else:
        os.environ.pop("PYTHSCRIBE_TEST_COMPILER_FAULT", None)
    _forget_udfs()
    try:
        mod = kernel_module(cases, work, tag)
        res = []
        for c in cases:
            fn = getattr(mod, c["fn"])
            try:
                ship = shipped_leg(c, fn)
            except Exception as ex:  # noqa: BLE001 -- a refusal / crash is a RED row, named
                ship = ("error", f"{type(ex).__name__}: {ex}")
            try:
                py = cpython_leg(c, fn)
            except Exception as ex:  # noqa: BLE001
                py = ("error", f"{type(ex).__name__}: {ex}")
            res.append({**c, "ship": ship, "py": py})
        return res
    finally:
        _forget_udfs()
        for k, v in env_keep.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def verdict(res: list[dict]) -> list[str]:
    bad = []
    for r in res:
        if not (r["want"] == r["ship"] == r["py"]):
            bad.append(f"[{r['name']}] {r['text']}\n    model={r['want']} shipped={r['ship']} cpython={r['py']}")
    return bad


# ----------------------------------------------------------------------------------- prerequisites
def _exe(p: Path) -> Path:
    return p.with_suffix(".exe") if os.name == "nt" else p


def release_pyths() -> Path | None:
    env = os.environ.get("PYTHSCRIBE_PYTHS")
    p = Path(env) if env else _exe(ROOT / "target" / "release" / "pyths")
    return p if p.is_file() else None


def faults_pyths() -> Path | None:
    for k in ("PYTHSCRIBE_PYTHS_TEST_FAULTS", "PYTHSCRIBE_TEST_FAULTS_PYTHS"):
        if os.environ.get(k) and Path(os.environ[k]).is_file():
            return Path(os.environ[k])
    p = _exe(ROOT / "target" / "test-faults" / "release" / "pyths")
    return p if p.is_file() else None


def prerequisites() -> list[str]:
    miss = []
    try:
        import pandas as pd
    except ImportError:
        return ["pandas is not importable"]
    if sys.version_info[:2] != (3, 14):  # the oracle IS the invoking interpreter (docs/python-oracle-policy.md)
        miss.append(f"the CPython 3.14 oracle (docs/python-oracle-policy.md pins 3.14.7; this leg runs on the invoking "
                    f"interpreter, found {sys.version.split()[0]})")
    if not (pd.__version__.startswith("3.0.")):
        miss.append(f"pandas 3.0.x is required for the engine leg (found {pd.__version__})")
    if release_pyths() is None:
        miss.append("a release `pyths` (PYTHSCRIBE_PYTHS or target/release/pyths)")
    return miss


# ---------------------------------------------------------------------------------------- selftests
def selftests(pins: list[dict], tf: Path | None, work: Path) -> list[str]:
    """Each control must go RED; returns the controls that did NOT (each one a finding)."""
    fails = []
    # PIN-DROPPED: one pin line removed from a copy of the Lean source
    src = LEAN.read_text(encoding="utf-8")
    first = next(line for line in src.splitlines() if _PIN.match(line))
    _, probs = pin_problems(src.replace(first + "\n", "", 1))
    if not any(p.startswith("pin count") for p in probs):
        fails.append("pin-dropped control: removing a `#guard batchIntOut` line was not RED on the pin count")
    # TRACE: the reference oracle sees every intermediate excursion. Run on the CPython leg alone (no compiler):
    # the AST oracle must give the Lean outcome on W3 and on every literal-only pin (L*), and each wrong oracle must
    # go RED -- `final-only` on W3 (and the L* pins), `operand-only` (the round-1 TracedInt, Codex D2a r1 B1) on the
    # >= LITERAL_REQUIRED literal-only pins, whose excursion CPython's constant folding hides from a traced operand
    w3 = [p for p in pins if p["name"] == "W3"]
    lit = [p for p in pins if p["name"].startswith("L") and p["want"][0] == "refused" and p["want"][1] == 0]
    if not w3 or eval_py(w3[0]["e"], w3[0]["rows"][0]) != 1:
        fails.append("trace control: the W3 pin is missing or its final value is not 1")
    if len(lit) < LITERAL_REQUIRED:
        fails.append(f"trace control: {len(lit)} literal-only refused pins, LITERAL_REQUIRED={LITERAL_REQUIRED}")
    trace_cases = [dict(p) for p in w3 + lit]
    mod = kernel_module(trace_cases, work, "trace")
    reds = {"final-only": 0, "operand-only": 0}
    for c in trace_cases:
        fn = getattr(mod, c["fn"])
        if cpython_leg(c, fn) != c["want"]:
            fails.append(f"trace control: the AST oracle gives {cpython_leg(c, fn)} on [{c['name']}], the pin {c['want']}")
        for mode in reds:
            if cpython_leg(c, fn, mode) != c["want"]:
                reds[mode] += 1
            elif mode == "final-only" or c["name"].startswith("L"):
                fails.append(f"trace control: the {mode} oracle stayed GREEN on [{c['name']}] {c['text']}")
    print(f"[selftest] trace: AST oracle == Lean on {len(trace_cases)} pins (W3 + {len(lit)} literal-only); wrong "
          f"oracles RED on: final-only {reds['final-only']}/{len(trace_cases)}, operand-only {reds['operand-only']}/"
          f"{len(trace_cases)} (operand-only sees W3 through its traced operand)")
    # FALSE WORLD: the compiler fault that skips the row-boundary `__ovf` read
    if tf is None:
        fails.append("false-world control: no test-faults `pyths` (PYTHSCRIBE_PYTHS_TEST_FAULTS or "
                     "target/test-faults/release/pyths) -- a missing control is RED, never a skip")
        return fails
    refused = [dict(p) for p in pins if p["want"][0] == "refused"]
    res = run_world(refused, work, "ovf_ignore", str(tf), "engine_ovf_ignore")
    red, n_red = set(), 0
    for r in res:
        wrapped = ("ok", [wrap_i64(eval_py(r["e"], env)) for env in r["rows"]])
        if r["ship"] == r["want"]:
            fails.append(f"false-world control: [{r['name']}] stayed GREEN under engine_ovf_ignore ({r['ship']})")
        elif r["ship"] != wrapped:
            fails.append(f"false-world control: [{r['name']}] went RED but not with the wrapped values "
                         f"(got {r['ship']}, wrap-on-store gives {wrapped})")
        else:
            red.add(r["name"])
            n_red += 1
    for w in FALSE_WORLD_REQUIRED:
        if w not in red:
            fails.append(f"false-world control: {w} did not go RED with the wrapped values")
    print(f"[selftest] false world engine_ovf_ignore: {n_red}/{len(refused)} refused pins RED with the wrapped "
          f"values ({', '.join(sorted(red))})")
    return fails


# ------------------------------------------------------------------- the reach rows (outside `WExp`, #617)
# The int-producing float conversions an engine kernel admits are outside `WExp` and outside the theorem, but their
# out-of-range rows go through the SAME row-boundary `__ovf` read `batchIntOut` models. These rows bind that
# disposition to what ships: per kernel x column x entry, the shipped outcome == the B1 rule over CPython's own
# per-row results (the first row whose result leaves i64 is refused, else the column), and under the
# `engine_ovf_ignore` false world every refused row goes RED.
REACH_KERNELS = [("round", "round(x)"), ("floor", "math.floor(x)"), ("ceil", "math.ceil(x)"),
                 ("trunc", "math.trunc(x)"), ("int", "int(x)")]
REACH_COLUMNS = [
    [2.5, -0.5, 9223372036854774784.0, -9223372036854775808.0, -2.5],
    [1.5, 9223372036854775808.0, 3.0],
    [-9223372036854777856.0, 0.0],
    [1e19],
    [-0.0, 4503599627370495.5, -4503599627370495.5, 9007199254740993.0],
]


def reach_cases() -> list[dict]:
    out = []
    for name, body in REACH_KERNELS:
        for j, col in enumerate(REACH_COLUMNS):
            for entry in ("map", "apply"):
                vals = []
                for x in col:
                    v = eval(body, {"math": __import__("math"), "round": round, "int": int}, {"x": x})  # noqa: S307
                    vals.append(v)
                first = next((i for i, v in enumerate(vals) if not (I64_MIN <= v <= I64_MAX)), None)
                want = ("ok", vals) if first is None else ("refused", first)
                out.append({"name": f"reach-{name}-{j}-{entry}", "body": body, "col": col, "entry": entry,
                            "want": want, "text": f"{body} over {col} ({entry})"})
    return out


# e2build2 M-H: the batch entry's string-machinery arm (`engine.rs::batch_entry`, `has_str = plan.str_machinery()`)
# is reached by a NUMERIC signature whose body builds text (E2.2a). Such a kernel is outside `WExp` and outside the
# theorem; its INT64 output still crosses the same row-boundary `__ovf` read. These rows bind that disposition: an
# int64 column through `Series.map(engine=wasm)` (K1; the row entry refuses an int field's arithmetic in a text
# kernel, plans/RCA_e2build2.md M-E), the B1 rule over CPython's own trace of the kernel's INT intermediates (the
# first row where one leaves i64 is refused, else CPython's values), and the `engine_ovf_ignore` false world.
#
# e2build3 M-I: a text kernel's int `+ - *` and unary `-` are not on the text scope's inclusion list (the int64 lane
# refuses where CPython grows), so those four bodies are ROUTED at admission: no batch crossing, the default policy's
# result is pandas' (`routed`). The arm stays reached by text kernels whose int operations are on the list (`%`,
# `&`, `|`, `^`, which never leave i64): the B1 rule over CPython is CPython's values on every row.
TEXT_REACH_KERNELS = [
    ("len_str_mul", "len(str(x * x))", lambda x: [x * x], True),
    ("len_fstr_add", 'len(f"{x + x}")', lambda x: [x + x], True),
    ("len_str_neg_sub", "len(str(-x - 1))", lambda x: [-x, -x - 1], True),
    ("text_then_mul", "len(str(x)) * x", lambda x: [len(str(x)) * x], True),
    ("len_str_mod", "len(str(x % 1000))", lambda x: [x % 1000], False),
    ("text_or", "len(str(x)) | x", lambda x: [len(str(x)) | x], False),
    ("text_and_xor", "(x & 255) ^ len(str(x))", lambda x: [(x & 255) ^ len(str(x))], False),
]
TEXT_REACH_COLUMNS = [
    [3, 2 ** 31, -7],
    [2 ** 40, 1],
    [2 ** 62, 5],
    [-(2 ** 63), 0],
    [2 ** 63 - 1],
    [2 ** 59, -(2 ** 59)],
]


def text_reach_cases() -> list[dict]:
    out = []
    for name, body, inter, routed in TEXT_REACH_KERNELS:
        for j, col in enumerate(TEXT_REACH_COLUMNS):
            vals = [eval(body, {}, {"x": x}) for x in col]  # noqa: S307 -- the kernel's own text, on CPython
            first = next((i for i, x in enumerate(col)
                          if not all(I64_MIN <= v <= I64_MAX for v in inter(x) + [vals[i]])), None)
            want = ("routed", vals) if routed else ("ok", vals) if first is None else ("refused", first)
            out.append({"name": f"text-reach-{name}-{j}", "body": body, "col": col, "entry": "map", "sig": "int",
                        "dtype": "int64", "want": want, "text": f"{body} over {col} (map, int64)"})
    return out


def reach_world(cases: list[dict], work: Path, tag: str, pyths: str, fault: str | None) -> list[dict]:
    import pandas as pd
    from pythscribe import runtime as R
    from pythscribe import wasm
    from pythscribe.decorators import WasmOutputOverflow

    lines = ['"""engine_b1_shipped_binding reach kernels (generated)."""', "import math", ""]
    for i, c in enumerate(cases):
        if c["entry"] == "map":
            lines += [f"def r{i}(x: {c.get('sig', 'float')}) -> int:", f"    return {c['body']}", ""]
        else:
            lines += [f"def r{i}(row) -> int:", "    x = row['x']", f"    return {c['body']}", ""]
    work.mkdir(parents=True, exist_ok=True)
    path = work / f"b1r_{tag}.py"
    path.write_text("\n".join(lines), encoding="utf-8")
    spec = importlib.util.spec_from_file_location(f"b1r_{tag}", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    keep = {k: os.environ.get(k) for k in ("PYTHSCRIBE_PYTHS", "PYTHSCRIBE_CACHE", "PYTHSCRIBE_TEST_COMPILER_FAULT",
                                           "PYTHSCRIBE_NO_JIT", "PYTHSCRIBE_TEST_FAULT")}
    cache = work / f"rcache_{tag}"
    cache.mkdir(parents=True, exist_ok=True)
    os.environ.update(PYTHSCRIBE_PYTHS=pyths, PYTHSCRIBE_CACHE=str(cache))
    for k in ("PYTHSCRIBE_NO_JIT", "PYTHSCRIBE_TEST_FAULT", "PYTHSCRIBE_TEST_COMPILER_FAULT"):
        os.environ.pop(k, None)
    if fault:
        os.environ["PYTHSCRIBE_TEST_COMPILER_FAULT"] = fault
    _forget_udfs()
    res = []
    try:
        for i, c in enumerate(cases):
            fn = getattr(mod, f"r{i}")
            obj = (pd.Series(c["col"], dtype=c.get("dtype", "float64")) if c["entry"] == "map"
                   else pd.DataFrame({"x": pd.Series(c["col"], dtype="float64"),
                                      "y": pd.Series([0.0] * len(c["col"]), dtype="float64")}))
            # leg C: pandas `engine="python"` on the same object (its raise is CPython's own: no row leaves i64 in
            # Python, so a refused case's pandas run returns the big int)
            py_vals = (obj.map(fn) if c["entry"] == "map" else obj.apply(fn, axis=1)).tolist()
            seen: list[str] = []
            real = R._Instance.call_batch

            def counting(self, fn_name, *a, _seen=seen, _real=real, **kw):
                _seen.append(fn_name)
                return _real(self, fn_name, *a, **kw)

            R._Instance.call_batch = counting
            try:
                got = obj.map(fn, engine=wasm) if c["entry"] == "map" else obj.apply(fn, axis=1, engine=wasm)
                ship = ("ok", [int(v) for v in got.tolist()])
            except WasmOutputOverflow as ex:
                ship = ("refused", ex.row) if getattr(ex, "reason", None) == "output-int64-overflow" else \
                    ("error", f"reason {getattr(ex, 'reason', None)}")
            except Exception as ex:  # noqa: BLE001 -- a RED row, named
                ship = ("error", f"{type(ex).__name__}: {ex}")
            finally:
                R._Instance.call_batch = real
            if c["want"][0] == "routed":  # refused at admission: no crossing, the default result is pandas'
                ship = ("routed", ship[1]) if ship[0] == "ok" and not seen else \
                    ("error", f"routed row: {ship} with {len(seen)} batch-entry crossings")
            elif not (len(seen) == 1 and seen[0].startswith("__pyths_batch_")):
                ship = ("error", f"admission: {len(seen)} batch-entry crossings")
            res.append({**c, "ship": ship, "py": [int(v) for v in py_vals]})
    finally:
        _forget_udfs()
        for k, v in keep.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    return res


def reach_verdict(res: list[dict]) -> list[str]:
    bad = []
    for r in res:
        cp = r["want"][1] if r["want"][0] in ("ok", "routed") else None
        if r["ship"] != r["want"] or (cp is not None and cp != r["py"]):
            bad.append(f"[{r['name']}] {r['text']}: B1 rule over CPython={r['want']} shipped={r['ship']} "
                       f"pandas={r['py']}")
    return bad


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--no-selftest", action="store_true", help="debug only: skip the paired negative controls")
    a = ap.parse_args(argv)
    require = os.environ.get("PYTHSCRIBE_REQUIRE_ORACLE") == "1"

    pins, probs = pin_problems(LEAN.read_text(encoding="utf-8"))
    if require and a.no_selftest:  # Codex D2a r1 B2: the required gate can never skip its own negative controls
        probs.append("--no-selftest under PYTHSCRIBE_REQUIRE_ORACLE=1: the false-world self-test is mandatory")
    for p in probs:
        print(f"[pins] RED {p}")
    miss = prerequisites()
    if require and faults_pyths() is None:  # the false world's compiler is a REQUIRED prerequisite there
        miss.append("the test-faults `pyths` (PYTHSCRIBE_PYTHS_TEST_FAULTS or target/test-faults/release/pyths): "
                    "the false-world self-test is mandatory under PYTHSCRIBE_REQUIRE_ORACLE=1")
    if miss:
        for m in miss:
            print(f"[prereq] MISSING {m}")
        if require:
            print("ENGINE-B1-BINDING: RED (a required prerequisite is missing)")
        return 1 if (require or probs) else 2
    gen = gen_rows()
    work = Path(tempfile.mkdtemp(prefix="b1bind_"))
    try:
        res = run_world([dict(p) for p in pins] + gen, work, "release", str(release_pyths()), None)
        bad = verdict(res)
        n_pin = sum(1 for r in res if r["name"] != "gen")
        n_ok = sum(1 for r in res if r["want"][0] == "ok")
        print(f"[rows] {len(res)} rows ({n_pin} Lean pins + {len(res) - n_pin} seeded batches; {n_ok} ok, "
              f"{len(res) - n_ok} refused): model == shipped == CPython on {len(res) - len(bad)}/{len(res)}")
        for b in bad:
            print(f"[rows] RED {b}")
        reach = reach_world(reach_cases(), work, "reach", str(release_pyths()), None)
        rbad = reach_verdict(reach)
        n_ref = sum(1 for r in reach if r["want"][0] == "refused")
        print(f"[reach] {len(reach)} rows of the float conversions outside WExp ({n_ref} refused): B1 rule over "
              f"CPython == shipped on {len(reach) - len(rbad)}/{len(reach)}")
        for b in rbad:
            print(f"[reach] RED {b}")
        treach = reach_world(text_reach_cases(), work, "text_reach", str(release_pyths()), None)
        tbad = reach_verdict(treach)
        n_tref = sum(1 for r in treach if r["want"][0] == "refused")
        n_trt = sum(1 for r in treach if r["want"][0] == "routed")
        print(f"[reach] {len(treach)} rows of the text-building numeric signatures outside WExp ({n_tref} refused, "
              f"{n_trt} routed at admission): "
              f"B1 rule over CPython == shipped on {len(treach) - len(tbad)}/{len(treach)}")
        for b in tbad:
            print(f"[reach] RED {b}")
        bad = bad + rbad + tbad
        fails = [] if a.no_selftest else selftests(pins, faults_pyths(), work)
        if not a.no_selftest and faults_pyths() is not None:
            refused = [c for c in reach_cases() + text_reach_cases() if c["want"][0] == "refused"]
            fw = reach_world(refused, work, "reach_ovf_ignore", str(faults_pyths()), "engine_ovf_ignore")
            green = [r["name"] for r in fw if r["ship"] == r["want"]]
            print(f"[selftest] reach false world engine_ovf_ignore: {len(fw) - len(green)}/{len(fw)} refused reach "
                  f"rows RED")
            if green:
                fails.append(f"reach false world: {len(green)} refused reach rows stayed GREEN under "
                             f"engine_ovf_ignore ({green[:3]})")
            # e2build3: the routed text rows' control -- with the inclusion list not read, they cross the batch entry
            routed = [c for c in text_reach_cases() if c["want"][0] == "routed"]
            fw = reach_world(routed, work, "text_routed_open", str(faults_pyths()), "engine_inclusion_open")
            green = [r["name"] for r in fw if r["ship"] == r["want"]]
            print(f"[selftest] routed text rows under engine_inclusion_open: {len(fw) - len(green)}/{len(fw)} RED")
            if green:
                fails.append(f"routed text rows stayed GREEN with the inclusion list not read ({green[:3]})")
        for f in fails:
            print(f"[selftest] RED {f}")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if probs or bad or fails:
        print("ENGINE-B1-BINDING: RED")
        return 1
    print(f"[oracle] CPython {sys.version.split()[0]}, pandas {__import__('pandas').__version__}")
    print(f"ENGINE-B1-BINDING: GREEN ({len(pins)} pins, {len(gen)} seeded batches"
          f"{'' if a.no_selftest else ', every control RED'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
