"""The corpus values that are decided by the host's C maths library, and what each of them is: host_libm.json.

CPython calls the platform's C library for sin, exp, pow and the like, and these libraries do not round correctly: two
hosts (another glibc, another CPU, the Windows runtime) may print neighbouring doubles for one call. host_libm.json lists
every place in a row that shows such a result, with the value printed there under each recorded library. Where the
libraries differ, run.mjs accepts exactly the listed values at that place; everything else is compared as in any row.

Which places those are is derived, not picked. Every row of the corpus that can reach such a function runs three times
under CPython: as it is, and with every result of a C library function moved to the next double up, then down. The float
literals whose text changes are the places. Results the library cannot get wrong by rounding are not moved: the exact
ones (0, 2.0 ** 3, log2(8), 4 ** 0.5, abs(3+4j), ...). Functions that do not depend on the library are not moved either:
sqrt, fmod, fma and arithmetic are exact or correctly rounded by IEEE 754; hypot, dist, fsum, sumprod, comb, a complex
number to an integer power up to 100, the text of a float and int / int are CPython's own code.

    python3.14 tests/differential/host_libm.py --check    # exit 1 when a place or a value is not as recorded
    python3.14 tests/differential/host_libm.py --write    # records this host's values: run it on each recorded library
"""
from __future__ import annotations

import ast
import builtins
import cmath
import concurrent.futures as cf
import contextlib
import importlib.util
import io
import json
import math
import operator
import os
import platform
import re
import struct
import subprocess
import sys
import types
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
RECORD = HERE / "host_libm.json"
# Derived rows that stay `_xfail`: they differ on every host, not only where the library prints another last digit.
_REFUSED = "refused at compile time (cmath.exp)"
_ERRORS = "other cells of the row differ (the text of an arity error)"
XFAIL_KEPT = {
    "j2a_r4_marg_acosh_XI": "the runtime's own value: another double than the one the recorded libraries agree on",
    **{f"j2a_r4_carg_{k}": _REFUSED for k in ("X", "XI", "SF", "bool", "XC", "c", "f")},
    **{f"j2a_r5_marg_{k}": _REFUSED for k in ("FS", "FSneg", "IS", "host_cexp_I2")},
    **{f"jsc1_r1_reach_dyncall_math_{k}": _ERRORS for k in (0, 1, 3, 5)},
    "jsc1_r1_reach_dyncall_math_4": "refused at compile time (math.perm)",
}

LIBM = ("acos acosh asin asinh atan atanh cbrt cos cosh erf erfc exp exp2 expm1 gamma lgamma log log10 log1p log2 sin "
        "sinh tan tanh atan2 pow").split()
CLIBM = "acos acosh asin asinh atan atanh cos cosh exp log log10 phase polar rect sin sinh sqrt tan tanh".split()
STDLIB = ("fractions", "random", "statistics", "colorsys")      # Python code that calls these functions itself
DUNDERS = {"__pow__", "__rpow__", "__abs__"}
# A row that names none of these cannot reach the library; one that lists a module's names may, without naming a function.
_NAMES = r"(?<![A-Za-z0-9])(?:%s)(?![A-Za-z0-9])"
REACHES = re.compile(r"[\w)\]}'\"]\s*\*\*|\d[jJ]\b|" + _NAMES % "|".join(sorted({
    *LIBM, *CLIBM, *STDLIB, "cmath", "complex", "ipow", "__r?i?pow__"} - {"sqrt"})))
LISTS = re.compile(_NAMES % "dir|vars|globals|__dict__|__import__|import_module")
MODULE = re.compile(_NAMES % "math|operator|builtins|__builtins__")


_direction = 0
_moved = 0      # results moved (or, in the first run, that would be) since the row began


def _exact_pow(x, y, r) -> bool:
    """r == x ** y in the rationals; for y = p / 2**k the 2**k-th powers are compared."""
    if not (math.isfinite(x) and math.isfinite(y)):
        return True         # nan ** 0, 1 ** nan, (-1) ** inf: 1 by the C standard
    fx, fy, fr = Fraction(x), Fraction(y), Fraction(r)
    if fx == 0 or abs(fx) == 1 or fy == 0:
        return True
    if fy.denominator > 64 or abs(fy.numerator) > 4096:
        return False
    return abs(fr) ** fy.denominator == abs(fx) ** fy.numerator


def _is_exact(name: str, a: tuple, r: float) -> bool:
    x = a[0]
    if name == "pow":
        return _exact_pow(x, a[1], r)
    if name in ("log2", "log10"):
        return r == int(r) and Fraction(2 if name == "log2" else 10) ** int(r) == Fraction(x)
    if name in ("tanh", "erf") and math.isinf(x):
        return True
    if name == "cbrt":
        return Fraction(r) ** 3 == Fraction(x)
    if name == "exp2":
        return x == int(x)
    if name == "gamma":
        return x == int(x) and x <= 23      # CPython's own table of factorials
    # every other function is irrational at every rational argument but this one
    return len(a) == 1 and x == (1 if name in ("log", "acos", "acosh") else 0)


def _is_exact_complex(name: str, a: tuple, r) -> bool:
    """Is a complex function's result (or abs, phase, polar's pair) exact. A part that is 0 is not asked about."""
    z = [complex(v) for v in a]
    if not all(math.isfinite(p) for v in z for p in (v.real, v.imag)):
        return True         # CPython's own tables of special values
    x, y = Fraction(z[0].real), Fraction(z[0].imag)
    if name == "pow":
        if z[1].imag == 0 and z[1].real == int(z[1].real) and abs(z[1].real) <= 100:
            return True     # repeated multiplication (Objects/complexobject.c, c_powi)
        return z[0].imag == z[1].imag == 0 and z[0].real > 0 and _exact_pow(z[0].real, z[1].real, r.real)
    if name == "abs":
        return Fraction(r) ** 2 == x * x + y * y
    if name == "sqrt":
        u, v = Fraction(r.real), Fraction(r.imag)
        return u * u - v * v == x and 2 * u * v == y
    if name == "rect":
        return z[1] == 0
    return z[0] == (1 if name in ("log", "log10", "acos", "acosh") else 0)


def _nudge(r: float) -> float:
    global _moved
    if not math.isfinite(r) or r == 0:
        return r
    _moved += 1
    return math.nextafter(r, math.copysign(math.inf, _direction)) if _direction else r


def _move(name: str, args: tuple, r):
    """The result `r` of this function (or of `**`), moved unless it is exact."""
    if type(r) is float and not any(type(v) is complex for v in args):
        if math.isfinite(r) and r != 0 and not _is_exact(name, tuple(v if isinstance(v, (int, float)) else float(v) for v in args), r):
            return _nudge(r)
    elif name == "polar":
        return _move("abs", args, r[0]), _nudge(r[1])
    elif type(r) in (float, complex) and not _is_exact_complex(name, args, r):
        return _nudge(r) if type(r) is float else complex(_nudge(r.real), _nudge(r.imag))
    return r


def _power(a, b, *mod, of=pow):
    before, r = _moved, of(a, b, *mod)
    # an operand's own `__pow__` (Fraction) called the library: that result is moved already
    return _move("pow", (a, b), r) if _moved == before else r


def _dunder(obj, name, *args):
    if name == "__abs__":
        return builtins.abs(obj)
    before, r = _moved, getattr(obj, name)(*args)
    return _move("pow", (args[0], obj) if name == "__rpow__" else (obj, args[0]), r) if _moved == before else r


class _Stand:
    """Calls the moved function; is shown as the function it stands for."""

    def __init__(self, fn, call):
        self._fn, self._call = fn, call

    def __call__(self, *a, **k):
        return self._call(*a, **k)

    def __repr__(self):
        return repr(self._fn)

    def __getattr__(self, n):
        return getattr(self._fn, n)


class _Operators(ast.NodeTransformer):
    """`a ** b`, `a **= b` and `a.__pow__(b)` have no function to replace: they become calls."""

    @staticmethod
    def _call(at, fn, *args):
        return ast.copy_location(ast.Call(ast.Name(fn, ast.Load()), list(args), []), at)

    def visit_BinOp(self, n):
        self.generic_visit(n)
        return self._call(n, "__libm_pow__", n.left, n.right) if isinstance(n.op, ast.Pow) else n

    def visit_AugAssign(self, n):
        self.generic_visit(n)
        if not isinstance(n.op, ast.Pow):
            return n
        read = ast.parse(ast.unparse(n.target), mode="eval").body
        return ast.copy_location(ast.Assign([n.target], self._call(n, "__libm_ipow__", read, n.value)), n)

    def visit_Call(self, n):
        self.generic_visit(n)
        if isinstance(n.func, ast.Attribute) and n.func.attr in DUNDERS and not isinstance(n.func.value, ast.Call):
            return self._call(n, "__libm_dunder__", n.func.value, ast.Constant(n.func.attr), *n.args)
        return n


def _compiled(source: str, name: str):
    return compile(ast.fix_missing_locations(_Operators().visit(ast.parse(source))), name, "exec")


def _install() -> None:
    """In a worker process: from here on this interpreter's maths functions can be moved."""
    for n in LIBM:
        raw = getattr(math, n)
        setattr(math, n, _Stand(raw, lambda *a, _n=n, _raw=raw: _move(_n, a, _raw(*a))))
    for n in CLIBM:
        raw = getattr(cmath, n)
        setattr(cmath, n, _Stand(raw, lambda *a, _n=n, _raw=raw: _move(_n, tuple(map(complex, a)), _raw(*a))))
    raw_abs = abs
    builtins.abs = _Stand(raw_abs, lambda z: _move("abs", (z,), raw_abs(z)) if type(z) is complex else raw_abs(z))
    ipow = operator.ipow
    builtins.pow, operator.pow = _Stand(pow, _power), _Stand(operator.pow, _power)
    builtins.__libm_pow__, builtins.__libm_dunder__ = _power, _dunder
    builtins.__libm_ipow__ = lambda a, b: _power(a, b, of=ipow)
    for name in STDLIB:
        path = importlib.util.find_spec(name).origin
        mod = types.ModuleType(name)
        mod.__file__ = path
        sys.modules[name] = mod
        exec(_compiled(Path(path).read_text(encoding="utf-8"), path), mod.__dict__)


def _text(row: dict, direction: int) -> tuple[str, str]:
    """What the row prints with every result of the library moved in this direction, and the error that ended it."""
    global _direction
    _direction = direction
    out = io.StringIO()
    code = f"{row.get('_setup') or ''}\nimport sys\nsys.stdout.write(repr({row['expr']}))"
    try:
        with contextlib.redirect_stdout(out):
            exec(_compiled(code, "<string>"), {"__name__": "__main__", "__builtins__": builtins})
        return out.getvalue(), ""
    except BaseException as e:      # a row may raise anything, SystemExit too
        return out.getvalue(), f"{type(e).__name__}: {e}"[:120]


FLOAT = re.compile(r"-?(?:\d+\.\d*(?:e[+-]?\d+)?|\d+e[+-]?\d+)")


def _bits(t: str) -> int:
    return struct.unpack(">q", struct.pack(">d", float(t)))[0]


def _places(base: str, moved: str) -> dict[int, str] | None:
    """The float literals (their number in the text) that differ, with their value in `base`; None when anything else does,
    or when a literal differs by more than its last digit."""
    a, b = FLOAT.findall(base), FLOAT.findall(moved)
    if FLOAT.split(base) != FLOAT.split(moved):
        return None
    out = {n: x for n, (x, y) in enumerate(zip(a, b, strict=True)) if x != y}
    return None if any(abs(_bits(a[n]) - _bits(b[n])) > 1 for n in out) else out


def _judge(row: dict) -> tuple[dict[int, str], str]:
    """The places of the row that show a result of the library, and what keeps them from being decided."""
    global _moved
    _moved = 0
    base, error = _text(row, 0)
    if error and "_skip" not in row:
        return {}, f"raises here ({error}), so what it shows is not known"
    if not _moved:
        return {}, ""
    up, down = _places(base, _text(row, 1)[0]), _places(base, _text(row, -1)[0])
    if up is None or down is None:
        return {}, (f"a last digit of the library moves more than a last digit of the row: {base[:300]}; "
                    "show the result itself in the row")
    return dict(sorted((up | down).items())), ""


def _worker() -> None:
    """`--judge`: rows on stdin, one JSON line of verdict per row on the real stdout."""
    _install()
    out = os.fdopen(os.dup(1), "w", encoding="utf-8")
    for row in json.load(sys.stdin):
        print(json.dumps([row["id"], *_judge(row)]), file=out, flush=True)


def _batch(rows: list[dict]) -> list[list]:
    """The verdicts of these rows from one process; a row that ends its process is reported and the rest run in the next."""
    done: list[list] = []
    while len(done) < len(rows):
        r = subprocess.run([sys.executable, "-X", "utf8", "-W", "ignore", __file__, "--judge"], text=True, encoding="utf-8",
                           input=json.dumps(rows[len(done):]), capture_output=True)
        got = [json.loads(ln) for ln in r.stdout.splitlines() if ln.startswith("[")]
        done += got
        if len(done) < len(rows):
            done.append([rows[len(done)]["id"], {}, f"ended the process that ran it (exit {r.returncode}): {r.stderr[-200:]}"])
    return done


def derive(rows: list[dict]) -> tuple[dict[str, dict[str, str]], list[str]]:
    """{row id: {place: the value printed there on this host}}, and the problems."""
    text = lambda r: f"{r.get('_setup') or ''}\n{r['expr']}"       # noqa: E731
    rows = [r for r in rows if REACHES.search(t := text(r)) or LISTS.search(t) and MODULE.search(t)]
    # a fresh process every few rows: a row may change the interpreter it runs in
    with cf.ThreadPoolExecutor(min(os.cpu_count() or 1, 6)) as pool:
        verdicts = [v for part in pool.map(_batch, [rows[i:i + 200] for i in range(0, len(rows), 200)]) for v in part]
    shown = {i: places for i, places, _ in verdicts if places}
    print(f"[host-libm] {len(rows)} rows can reach the C maths library, {len(shown)} show a last digit of it")
    return shown, [f"{i}: {why}" for i, _, why in verdicts if why]


def library() -> str:
    """The C maths library of this process, as host_libm.json names it."""
    if sys.platform == "win32":
        return "ucrt " + ".".join(map(str, sys.getwindowsversion().platform_version)) + f" {platform.machine()}"
    return " ".join([*platform.libc_ver(), platform.machine()]) if sys.platform == "linux" else platform.platform()


def _write(shown: dict, libraries: list[str], rows: dict, here: str) -> None:
    """This host's column, for exactly the derived places; a value nobody recorded yet is null (and `--check` is red)."""
    names = libraries if here in libraries else [*libraries, here]
    old = {(i, n): dict(zip(libraries, values)) for i, places in rows.items() for n, values in places.items()}
    new = {i: {n: [v if name == here else old.get((i, n), {}).get(name) for name in names] for n, v in places.items()}
           for i, places in sorted(shown.items())}
    lines = ",\n".join(f"  {json.dumps(i)}: {json.dumps(places)}" for i, places in new.items())
    RECORD.write_text(f'{{\n "libraries": {json.dumps(names)},\n "rows": {{\n{lines}\n }}\n}}\n', encoding="utf-8", newline="\n")


def main(mode: str) -> int:
    corpora = [HERE / "cpython_corpus.json", *sorted(p for p in (HERE / "corpus.d").glob("*.json") if p.name != "MANIFEST.json")]
    corpus = [r for p in corpora for r in json.loads(p.read_text(encoding="utf-8"))]
    shown, problems = derive(corpus)
    kept = {r["id"] for r in corpus if "_xfail" in r} & set(shown)
    problems += [f"{i}: `_xfail`, and it shows a last digit of the library: a host may make it pass. Make it a normal row "
                 "if that digit is all that differs, else list it in XFAIL_KEPT" for i in sorted(kept - set(XFAIL_KEPT))]
    problems += [f"{i}: in XFAIL_KEPT, and not such a row any more" for i in sorted(set(XFAIL_KEPT) - kept)]
    shown = {i: places for i, places in shown.items() if i not in kept}
    here = library()
    record = json.loads(RECORD.read_text(encoding="utf-8")) if RECORD.is_file() else {"libraries": [], "rows": {}}
    if mode == "--write":
        _write(shown, record["libraries"], record["rows"], here)
        record = json.loads(RECORD.read_text(encoding="utf-8"))
    names, rows = record["libraries"], record["rows"]
    problems += [f"{i}: shows a last digit of the library and is not recorded" for i in sorted(shown.keys() - rows.keys())]
    problems += [f"{i}: recorded, and shows no last digit of the library" for i in sorted(rows.keys() - shown.keys())]
    for i in sorted(shown.keys() & rows.keys()):
        if list(shown[i]) != list(rows[i]):
            problems.append(f"{i}: recorded at the places {', '.join(rows[i])}, the library shows at {', '.join(shown[i])}")
            continue
        for n, values in rows[i].items():
            if len(values) != len(names) or None in values:
                problems.append(f"{i}: place {n} has no value of {' / '.join(m for m, v in zip(names, [*values, *[None] * len(names)]) if v is None)}")
            elif here in names and values[names.index(here)] != shown[i][n]:
                problems.append(f"{i}: prints {shown[i][n]} at place {n} here, the record of {here} says {values[names.index(here)]}")
    for p in problems:
        print(f"[host-libm] RED: {p}")
    if problems and mode == "--check":
        print("[host-libm] python3.14 tests/differential/host_libm.py --write records this host's values")
    if here not in names:
        print(f"[host-libm] {here} is not a recorded library: the places are checked, the values are not")
    places = [values for r in rows.values() for values in r.values()]
    print(f"[host-libm] {len(rows)} rows recorded under {len(names)} libraries, {len(places)} places; the libraries differ at "
          f"{sum(len(set(v)) > 1 for v in places)} of them, in {sum(any(len(set(v)) > 1 for v in r.values()) for r in rows.values())} rows; "
          f"{len(kept)} rows stay `_xfail`")
    return 1 if problems else 0


if __name__ == "__main__":
    if sys.argv[1:] == ["--judge"]:
        sys.exit(_worker())
    if sys.version_info[:2] != (3, 14) or sys.argv[1:] not in (["--check"], ["--write"]):
        sys.exit("usage: python3.14 tests/differential/host_libm.py --check | --write")
    sys.exit(main(sys.argv[1]))
