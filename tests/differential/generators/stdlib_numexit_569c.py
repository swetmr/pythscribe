"""The stdlib numeric-exit generator (n569c): every number a runtime stdlib module hands to Python keeps CPython's type
and sign of zero, over every stdlib module's public API enumerated by CPython introspection (never a list of
producers), at the call shapes listed under MEMBERS below and no others.

NOT covered (no row is generated, so an exit there is not compared): a function with more than 2 required positional
parameters (`re.sub`, `re.subn`, `math.fma`, `operator.setitem`); a class method with more than 1; any keyword
argument (outside the ARMS family of the changed `random` methods and the `timedelta` rounding cells); the methods of
an object a FUNCTION returns (`re.search(...)` -> `re.Match`, `re.compile(...)` -> `re.Pattern`,
`decimal.getcontext()` -> `decimal.Context`: a result that is not a number, a short tuple / list or a stdlib iterator
yields no cell); containers of more than 4 items and nested containers.

The class: runtime code that computes a Python number in JS and returns it untyped. An integer-valued float that
leaves unboxed reads as an int (its type, repr and every int operation then disagree with CPython: `-x` of the int 0
is 0, of the float 0.0 is -0.0); an int that leaves as a JS -0 carries a sign no CPython int has. The oracle-free half
(an unboxed -0, a safe-range BigInt) is the exit gate `runtime/src/stdlib/numeric_exit.test.mjs`; this generator is
the oracle half (the type), through the shipped `pyths` lanes.

Axes (crossed in `producers()`, at generation time, in CPython 3.14.7):
  * MODULES: every `runtime/src/stdlib/*.js` module file (a directory listing): the modules the runtime ships;
  * MEMBERS: `dir()` of each module (public names): a number constant; a function, called with every argument tuple
    of arity 0..2 from ARGS; a class, constructed with every tuple of arity 0..3 (its first INSTANCES successful
    constructions), then each public attribute of the instance (a number) and each public method called with every
    tuple of arity 0..1. A cell is a producer iff CPython's result is an `int` or a `float` (exact type), or a tuple /
    list of up to 4 items of which each `int` / `float` item is a producer (`[i]`), or an iterator whose first 3 items
    are taken the same way (`list(itertools.islice(..., 3))[i]`). `random` cells are seeded in the
    expression (`random.Random(7)`, `random.seed(7)`), so the stream is CPython's on every side;
  * the ROUNDING witnesses of `delta_new`'s C `round`: the leftover microseconds at the predecessor / exact /
    successor of every half-integer k + 0.5 (k = 0..3, both parities), both signs, alone and with an accumulated
    whole microsecond (`milliseconds=0.001` and `-0.001`) and through `seconds=`;
  * OBSERVERS of each producer value `v` (one row): `type(v)`, `repr(v)`, `math.copysign(1, float(v))`, and
    `-v`, `v * -1`, `v // -1` each as (type, repr, copysign); an exception is its type name;
  * LANES: `compile` (the package runtime) and `run` (the inline runtime of `pyths run`).

Cells CPython itself cannot finish (a rejection sampler fed a NaN loops forever; `pow(3, 2**64)`) are cut by a 0.25 s
timer at generation and are not rows. APIs `pyths` refuses at COMPILE time are listed in `stdlib_numexit_569c.refused.json`
(written by `probe(<pyths>)`: a loud "not supported" error is a documented value-domain contract, not a wrong value).

  python3.14 -c "import sys; sys.path[:0] = ['tests/differential/generators', 'tests/differential']; \
      import stdlib_numexit_569c as g; g.probe('target/release/pyths')"
  python3.14 tests/differential/diffkit sweep --gen tests/differential/generators/stdlib_numexit_569c.py \\
      --main-pyths <merge-base pyths> --main-repo <merge-base tree>
"""
import itertools
import json
import math
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE.parent))

REFUSED_FILE = HERE / "stdlib_numexit_569c.refused.json"
PINS_FILE = HERE / "stdlib_numexit_569c.pins.json"

MODULES = sorted(p.stem for p in (REPO / "runtime" / "src" / "stdlib").glob("*.js") if p.stem != "index")

# Python spellings of the argument catalogue (the cloud_rules edge values that are numbers, a str, None, a bool).
# 2**200: a large bigint whose float-context results are integer-valued doubles (exp(v) == 1.0 in gammavariate).
ARGS = ["0", "-0.0", "0.0", "1", "-1", "3", "2.0", "0.5", "-2.5", "0.25", "0.75", "float('nan')", "float('inf')",
        "float('-inf')", "2**64", "2**200", "True", "'a'", "'-0'", "'-0.0'", "None", "[0, -0.0, 2.5]"]
INSTANCES = 3
# Members that act on the process, not compute a value; and wall-clock / entropy readers (no reproducible value).
SKIP = {"sys.exit", "sys.stdin", "sys.stdout", "sys.stderr", "sys.set_int_max_str_digits", "sys.getrefcount",
        "sys.getsizeof", "sys.intern", "sys.settrace", "sys.setprofile", "sys.setrecursionlimit",
        "sys.setswitchinterval", "sys.audit", "sys.addaudithook", "sys.breakpointhook", "sys.displayhook",
        "sys.excepthook", "sys.unraisablehook", "sys.call_tracing", "sys.activate_stack_trampoline",
        "sys.remote_exec", "random.main", "random.SystemRandom", "random.randbytes", "datetime.datetime.now",
        "datetime.datetime.today", "datetime.datetime.utcnow", "datetime.date.today", "types.coroutine"}
NONDETERMINISTIC = ("now", "today", "utcnow", "time", "getrandbits_entropy")

SETUP = '''import math, cmath, json, random, operator, itertools, collections, fractions, decimal, unicodedata, sys
import bisect, heapq, re, copy, string, functools, types, datetime
def _c(f):
    try:
        return f()
    except Exception as e:
        return type(e).__name__
def _s(v):
    return (type(v).__name__, repr(v), math.copysign(1.0, float(v)))
def _o(v):
    return (type(v).__name__, repr(v), _c(lambda: math.copysign(1.0, float(v))), _c(lambda: _s(-v)),
            _c(lambda: _s(v * -1)), _c(lambda: _s(v // -1)))
def _ur(y, k):
    x = y
    for _ in range(32 // k + 1):
        x = y ^ (x >> k)
    return x & 0xffffffff
def _ul(y, k, m):
    x = y
    for _ in range(32 // k + 1):
        x = y ^ ((x << k) & m)
    return x & 0xffffffff
def _untemper(y):
    return _ur(_ul(_ul(_ur(y, 18), 15, 0xefc60000), 7, 0x9d2c5680), 11)
def _cr(seed, ds):
    v, st, g = random.Random(seed).getstate()
    st = list(st[:624])
    w = []
    for d in ds:
        k = int(d * 2**53)
        w.append(_untemper((k >> 26) << 5))
        w.append(_untemper((k & (2**26 - 1)) << 6))
    i = 624 - len(w)
    st[i:624] = w
    r = random.Random()
    r.setstate((v, tuple(st + [i]), g))
    return r
class _N:
    def __init__(self, v):
        self.v = v
    def __add__(self, o):
        return self.v
    def __sub__(self, o):
        return self.v
'''


class _Timeout(Exception):
    pass


def _alarm(_s, _f):
    raise _Timeout()


_NS = {}
exec(SETUP, _NS)


def _eval(expr):
    """CPython's value of `expr` (an exception instance if it raises; _Timeout if it does not finish)."""
    signal.setitimer(signal.ITIMER_REAL, 0.25)
    try:
        return eval(expr, dict(_NS))
    except _Timeout:
        return _Timeout()
    except BaseException as e:  # noqa: BLE001 -- a SystemExit / KeyboardInterrupt from a callee is a cell outcome
        return e
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)


def _is_num(v):
    return type(v) in (int, float)


def _arglists(maxn):
    for n in range(maxn + 1):
        yield from itertools.product(ARGS, repeat=n)


def _numeric_cells(expr):
    """The producer expressions `expr` yields in CPython: itself, or its numeric items."""
    v = _eval(expr)
    if isinstance(v, BaseException):
        return []
    if _is_num(v):
        return [expr]
    if type(v) in (tuple, list) and 0 < len(v) <= 4:
        return [f"({expr})[{i}]" for i, e in enumerate(v) if _is_num(e)]
    if hasattr(v, "__next__") and type(v).__module__ in ("itertools", "builtins", "collections", "heapq"):
        it = f"list(itertools.islice({expr}, 3))"
        items = _eval(it)
        if isinstance(items, BaseException):
            return []
        return [f"{it}[{i}]" for i, e in enumerate(items) if _is_num(e)]
    return []


def _hazard(qn, args):
    # a big-int exponent: CPython computes it (seconds, gigabytes) before any timer can fire
    return any(b in args[1:] for b in ("2**64", "2**200")) and any(k in qn for k in ("pow", "lshift", "mul", "comb", "perm", "factorial"))


def _call_expr(mod, qn, callee, args):
    a = ", ".join(args)
    if mod == "random" and qn.count(".") == 1:
        return f"(random.seed(7), {callee}({a}))[1]"
    return f"{callee}({a})"


def producers():
    signal.signal(signal.SIGALRM, _alarm)
    out = {}
    for mod in MODULES:
        try:
            m = __import__(mod)
        except ImportError:
            continue
        for name in sorted(dir(m)):
            if name.startswith("_"):
                continue
            qn = f"{mod}.{name}"
            if qn in SKIP or any(qn.endswith("." + n) for n in NONDETERMINISTIC):
                continue
            obj = getattr(m, name)
            if _is_num(obj):
                out[qn] = qn
                continue
            if not callable(obj):
                continue
            if isinstance(obj, type):
                _class_cells(mod, qn, obj, out)
                continue
            for args in _arglists(2):
                if _hazard(qn, args):
                    continue
                for cell in _numeric_cells(_call_expr(mod, qn, qn, args)):
                    out.setdefault(cell, cell)
    _rounding_cells(out)
    _arm_cells(out)
    # reproducible only: CPython must give the same observation twice (a fresh namespace each time)
    return {k: v for k, v in out.items() if repr(_eval(f"_o({v})")) == repr(_eval(f"_o({v})"))}


def _class_cells(mod, qn, cls, out):
    if qn == "random.Random":
        ctors = ["random.Random(7)"]
    else:
        ctors = []
        for args in _arglists(3):
            if len(ctors) >= INSTANCES:
                break
            e = f"{qn}({', '.join(args)})"
            v = _eval(e)
            if isinstance(v, BaseException) or repr(v) != repr(_eval(e)):
                continue
            ctors.append(e)
    for ctor in ctors:
        inst = _eval(ctor)
        for attr in sorted(dir(inst)):
            if attr.startswith("_") or f"{qn}.{attr}" in SKIP or attr in NONDETERMINISTIC:
                continue
            try:
                val = getattr(inst, attr)
            except Exception:  # noqa: BLE001
                continue
            if _is_num(val):
                out.setdefault(f"{ctor}.{attr}", f"{ctor}.{attr}")
            elif callable(val) and not isinstance(val, type):
                for args in _arglists(1):
                    e = f"{ctor}.{attr}({', '.join(args)})"
                    for cell in _numeric_cells(e):
                        out.setdefault(cell, cell)


def _rounding_cells(out):
    for k in range(4):
        h = k + 0.5
        for side, x in (("pred", math.nextafter(h, -math.inf)), ("exact", h), ("succ", math.nextafter(h, math.inf))):
            for sign in (1, -1):
                us = repr(sign * x)
                for acc, extra in (("", ""), ("ms+", ", 0.001"), ("ms-", ", -0.001")):
                    for field in ("days", "seconds", "microseconds"):
                        e = f"datetime.timedelta(0, 0, {us}{extra}).{field}"
                        out[f"round.{acc}{k}.{side}.{'+' if sign > 0 else '-'}.{field}"] = e
                s = repr(sign * x / 1e6)
                out[f"round.s.{k}.{side}.{'+' if sign > 0 else '-'}"] = f"datetime.timedelta(seconds={s}).microseconds"


# The ARMS of the changed `random` methods that the introspected cells cannot reach, each derived from the condition
# the code (CPython's and ours) reads: keyword and full-arity calls (the signature), the argument-error arms, a seed
# axis for the rejection loops, and CRAFTED generator states (`_cr(seed, draws)`: `setstate` with the untempered words
# whose next `random()` is exactly each draw) for the probability-2**-53 / 1e-7 retry arms (`random() == 0.0`,
# `== 0.5`, outside (1e-7, 0.9999999)). An exception is a row too (its type and message).
_SEEDS = range(16)
_V = ["0", "-0.0", "1", "2.5", "2**64"]


def _arm_cells(out):
    def add(name, e):
        out[f"arm.{name}"] = e
    R = "random.Random(7)"
    # choices: weights / cum_weights / k by keyword and position, each error arm
    for i, (w, label) in enumerate([("[1, 2, 3]", "int"), ("[0.5, 0.25, 0.25]", "float"), ("[2**64, 1, 1]", "big"),
                                    ("[0.0, -0.0, 1.0]", "zeros")]):
        for j in range(3):
            add(f"choices.w.{label}.{j}", f"{R}.choices([0.0, -0.0, 2**64], weights={w}, k=3)[{j}]")
            add(f"choices.pos.{label}.{j}", f"{R}.choices([0.0, -0.0, 2**64], {w}, k=3)[{j}]")
            add(f"choices.cw.{label}.{j}", f"{R}.choices([0.0, -0.0, 2**64], cum_weights=list(itertools.accumulate({w})), k=3)[{j}]")
            add(f"choices.mod.{label}.{j}", f"(random.seed(7), random.choices([0.0, -0.0, 2**64], {w}, k=3))[1][{j}]")
    add("choices.k_positional", f"{R}.choices([1, 2, 3], 2)")
    add("choices.str_weights", f"{R}.choices([1, 2], 'ab')")
    add("choices.mixed_weights", f"{R}.choices([1, 2], [1, 'a'])")
    add("choices.both", f"{R}.choices([1, 2], [1, 2], cum_weights=[1, 3])")
    add("choices.mismatch", f"{R}.choices([1, 2], cum_weights=[1])")
    for w in ("[0, 0]", "[0.0, -0.0]", "[-1, 1]", "[1, float('inf')]", "[1, float('nan')]"):
        add(f"choices.total.{w}", f"{R}.choices([1, 2], {w})")
    # uniform: keyword binding (the instance method and the module function), the arity error
    for a in _V:
        for b in _V:
            add(f"uniform.kw.{a}.{b}", f"{R}.uniform(a={a}, b={b})")
            add(f"uniform.modkw.{a}.{b}", f"(random.seed(7), random.uniform(b={b}, a={a}))[1]")
    add("uniform.arity", f"{R}.uniform(1)")
    add("uniform.modarity", "(random.seed(7), random.uniform(1))[1]")
    # triangular: the full signature (low, high, mode), mode None, low == high (ZeroDivisionError -> low)
    for lo in _V:
        for hi in _V:
            for mo in _V + ["None"]:
                add(f"tri.{lo}.{hi}.{mo}", f"{R}.triangular({lo}, {hi}, {mo})")
    add("tri.strmode", f"{R}.triangular(0, 1, 'a')")
    # the rejection loops: a seed axis
    for sd in _SEEDS:
        for mu in ("0", "-0.0", "1.0"):
            for kappa in ("0.5", "4.0", "2**64"):
                add(f"vonmises.{sd}.{mu}.{kappa}", f"random.Random({sd}).vonmisesvariate({mu}, {kappa})")
        for alpha in ("0.25", "0.5", "0.75", "2.0"):
            add(f"gamma.{sd}.{alpha}", f"random.Random({sd}).gammavariate({alpha}, 1.0)")
        add(f"beta.{sd}", f"random.Random({sd}).betavariate(1e-05, 1.0)")
        for n, pr in (("100", "0.3"), ("100", "0.7"), ("2**64", "0.25"), ("50", "0.45")):
            add(f"binom.{sd}.{n}.{pr}", f"random.Random({sd}).binomialvariate({n}, {pr})")
    # vonmises: mu a user class whose + / - give a non-float, a zero, a negative (Python's % / float_mod arms)
    for v in ("fractions.Fraction(1, 3)", "0.0", "-0.0", "-1.0", "7.0"):
        for sd in range(4):
            add(f"vonmises.cls.{sd}.{v}", f"random.Random({sd}).vonmisesvariate(_N({v}), 4.0)")
    # gammavariate / binomialvariate argument errors
    for a, b in (("0", "1"), ("1", "0"), ("-1", "1"), ("1", "-0.0")):
        add(f"gamma.err.{a}.{b}", f"{R}.gammavariate({a}, {b})")
    for n, pr in (("-1", "0.5"), ("5", "1.5"), ("5", "-0.5"), ("5", "float('nan')"), ("5", "1e-20")):
        add(f"binom.arg.{n}.{pr}", f"{R}.binomialvariate({n}, {pr})")
    # crafted states: the retry arms
    for sd in range(4):
        for d in ("5e-08", "0.99999995"):
            add(f"gamma.cr.{sd}.{d}", f"_cr({sd}, [{d}]).gammavariate(2.0, 1.0)")
        for alpha in ("0.25", "0.5"):
            add(f"gamma.cr0.{sd}.{alpha}", f"_cr({sd}, [0.0]).gammavariate({alpha}, 1.0)")
        add(f"binom.cr0.{sd}", f"_cr({sd}, [0.0]).binomialvariate(5, 0.3)")
        # BTRS: random() == 0.0 makes `us` zero (CPython's ZeroDivisionError retry); a draw near 0 sends k below 0
        add(f"binom.crbt0.{sd}", f"_cr({sd}, [0.0]).binomialvariate(100, 0.3)")
        add(f"binom.crbtk.{sd}", f"_cr({sd}, [1e-09]).binomialvariate(100, 0.3)")


def _callee(expr):
    """The `module.member` a producer expression reaches first (the name a compile-time refusal is about)."""
    for pre in ("list(itertools.islice(", "(random.seed(7), ", "("):
        while expr.startswith(pre):
            expr = expr[len(pre):]
    return ".".join(expr.split("(")[0].split(".")[:2])


def cases():
    import diffkit  # noqa: PLC0415 -- the probe mode runs without the harness
    refused = json.loads(REFUSED_FILE.read_text(encoding="utf-8")) if REFUSED_FILE.is_file() else {}
    pins = json.loads(PINS_FILE.read_text(encoding="utf-8")) if PINS_FILE.is_file() else {}
    lanes = ("compile", "run")
    for pid, expr in sorted(producers().items()):
        if _callee(expr) in refused:
            continue
        group = "NX." + ".".join(pid.replace("(random.seed(7), ", "").split("(")[0].split(".")[:2])
        cid = f"NX.{pid}"
        yield diffkit.case(cid, f"_o({expr})", setup=SETUP, lanes=lanes, group=group[:60], label=expr,
                           pins=pins.get(cid, {}))


def probe(pyths):
    """Write REFUSED_FILE: every `module.member` callee `pyths` refuses at compile time, with its first error line."""
    callees = sorted({_callee(e) for e in producers().values()})
    refused = {}
    with tempfile.TemporaryDirectory() as td:
        for c in callees:
            src = Path(td) / "p.py"
            mod = c.split(".")[0]
            src.write_text(f"import {mod}\nx = {c}\n", encoding="utf-8")
            r = subprocess.run([pyths, "compile", str(src), "-o", str(Path(td) / "p.js")], capture_output=True,
                               text=True, timeout=60)
            if r.returncode != 0:
                lines = [ln for ln in (r.stderr + r.stdout).splitlines() if ln.strip()]
                refused[c] = lines[0][:200] if lines else f"rc={r.returncode}"
    REFUSED_FILE.write_text(json.dumps(refused, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"[probe] {len(callees)} callees, {len(refused)} refused at compile time -> {REFUSED_FILE.name}")

