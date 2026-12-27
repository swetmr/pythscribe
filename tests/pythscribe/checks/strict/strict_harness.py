"""The independent observer of the strict-mode checks, and the rules they call.

Every check counts the runs of the rule's Python body with the interpreter's own call hook (`sys.setprofile`, on every
thread), and the crossings into the compiled module at the module boundary (`runtime._Instance`). Neither number comes
from the run records."""
from __future__ import annotations

import importlib.util
import subprocess
import sys
import textwrap
import threading
import warnings
from collections import namedtuple
from pathlib import Path

HERE = Path(__file__).resolve().parent
for _p in (HERE.parents[1] / "data_engine", HERE.parents[1]):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

RULES = textwrap.dedent('''
    from __future__ import annotations

    import math
    from decimal import Decimal

    from pythscribe import wasm


    def ship_v1(g: int) -> int:
        return 1440 if g > 20000 else 720


    def dec_rule(x: float) -> float:
        return float(Decimal(str(x)) * 2)


    def overflow(x: int) -> int:
        return x * x


    def raises_at_3(x: int) -> int:
        if x == 3:
            raise ValueError("three")
        return x * 2


    def ident_s(s: str) -> str:
        return s


    def text_rule(s: str) -> str:
        if s == "r":
            raise ValueError("r")
        return s


    def int_rule(x: int) -> int:
        if x == 3:
            raise ValueError("3")
        return x * x


    def bool_rule(x: bool) -> int:
        return 1 if x else 0


    def float_rule(x: float) -> float:
        return x + 0.5


    def row_rule(r) -> int:
        if r["x"] == 3:
            raise ValueError("3")
        return r["x"] * r["x"]


    def dec_row(r) -> float:
        return float(Decimal(str(r["x"])))


    def row_text(r) -> str:
        return r["s"]


    def row_bool(r) -> int:
        return 1 if r["x"] else 0


    def row_inverse(r) -> float:
        return 1.0 / r["x"]


    def first_two(a):
        return a[:2]


    def column_rule(c) -> int:
        return len(c)


    def add2(a: int, b: int) -> int:
        return a + b


    def repeat(s: str, n: int) -> str:
        return s * n


    def maybe_square(x: int) -> int | None:
        return None if x < 0 else x * x


    def untyped(s):
        return s


    @wasm
    def twice(x: float) -> float:
        return x * 2.0


    @wasm
    def d_int_rule(x: int) -> int:
        if x == 3:
            raise ValueError("3")
        return x * x


    @wasm
    def d_dec_rule(x: float) -> float:
        return float(Decimal(str(x)) * 2)
''')
# the same functions, strict: `mode="server"` asks for an artifact built ahead of time
STRICT_RULES = "from __future__ import annotations\n\nfrom pythscribe import wasm\n" + "".join(
    f'\n\n@wasm(mode="server")\ndef {name}{body}' for name, body in (
        ("twice", "(x: float) -> float:\n    return x * 2.0\n"),
        ("d_int_rule", "(x: int) -> int:\n    if x == 3:\n        raise ValueError(\"3\")\n    return x * x\n")))

_SEQ = [0]


def load_rules(folder: Path, text: str = RULES, build: bool = False):
    _SEQ[0] += 1
    path = folder / f"strict_rules_{_SEQ[0]}.py"
    path.write_text(text, encoding="utf-8")
    if build:
        r = subprocess.run([sys.executable, "-m", "pythscribe.build", str(path)], capture_output=True, text=True)
        assert r.returncode == 0, r.stdout + r.stderr
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[path.stem] = mod
    spec.loader.exec_module(mod)
    return mod


Seen = namedtuple("Seen", "out body crossings warned records outside", defaults=(0,))


def raw(fn):
    """The function itself, under a `@wasm`."""
    return getattr(fn, "__wrapped__", fn)


class Observer:
    """Counts while it is open: `body` runs of `fn`'s own code, `crossings` into a compiled module, and `outside`: the
    body runs that did not come through `decorators.run_body`, the one place of the package that may start one."""

    def __init__(self, fn):
        from pythscribe import decorators as D

        self.code, self.body, self.crossings, self.outside = raw(fn).__code__, 0, 0, 0
        self.sink = getattr(getattr(D, "run_body", None), "__code__", None)  # (None: a build that has no such place)
        self._lock = threading.Lock()

    def _prof(self, frame, event, arg):
        if event == "call" and frame.f_code is self.code:
            back = frame.f_back
            while back is not None and back.f_code is not self.sink:
                back = back.f_back
            with self._lock:
                self.body += 1
                self.outside += back is None

    def __enter__(self):
        from pythscribe import runtime as R

        self._real = R._Instance.call_batch, R._Instance.call

        def counting(real):
            def call(inst, *a, **kw):
                try:
                    out = real(inst, *a, **kw)
                except R.ReprMismatch:  # (raised before anything crosses)
                    raise
                except BaseException:
                    self._cross()
                    raise
                self._cross()
                return out
            return call

        R._Instance.call_batch, R._Instance.call = map(counting, self._real)
        threading.setprofile_all_threads(self._prof)
        sys.setprofile(self._prof)
        return self

    def _cross(self):
        with self._lock:
            self.crossings += 1

    def __exit__(self, *exc):
        from pythscribe import runtime as R

        sys.setprofile(None)
        threading.setprofile_all_threads(None)
        R._Instance.call_batch, R._Instance.call = self._real
        return False


def observe(fn, call) -> Seen:
    """`call()` with the records cleared before it: (outcome, body runs, crossings, warnings, records)."""
    from pythscribe import data

    run_records = getattr(data, "run_records", lambda reset=False: [])  # (an earlier build has none: compared with this one)
    run_records(reset=True)
    with warnings.catch_warnings(record=True) as w, Observer(fn) as o:
        warnings.simplefilter("always")
        try:
            out = ("ok", call())
        except Exception as e:  # noqa: BLE001 -- the outcome is the observable
            out = ("raise", type(e).__name__, getattr(e, "reason", None), str(e))
    mine = [r for r in run_records() if r["function"].endswith("." + raw(fn).__qualname__)]
    return Seen(out, o.body, o.crossings, [type(x.message).__name__ for x in w], mine, o.outside)


def rows_of(records) -> list[tuple]:
    """(entry, ended, key, calls, discarded attempts, diagnostic runs) per record."""
    return sorted((r["entry"], r["ended"], r["key"], r["calls"], r["discarded_attempts"], r["diagnostic_runs"])
                  for r in records)
