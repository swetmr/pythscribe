"""The REQUIRED domain of the engine's maths functions, generated from CPython, never from the operation table.

    PYTHONPATH=tests/pythscribe/data_engine python3.14 -c "import engine_math_domain as D; print(D.write())"

For every function in scope (the functions of the engine's maths section, listed here by name and arity) and every
tuple of operand classes (float, int, bool), CPython is run over the sweep's edge catalogue. The entry records the
classes of the results CPython returns and a decision:

  * `admit`: CPython returns a value of ONE class -- the engine must compile it (a table row exercised by the
    sweep), with that result class;
  * `refuse`: a declared refusal, with its reason (`DECLARED`), or a form whose result class follows the values
    (no static result type: the kernel's return annotation cannot hold it).

The coverage gate (`engine_math_sweep.coverage_gaps`) requires every `admit` entry to be a row of the table with
the same result class and to have its sweep cases, and the table's complement generator takes its "must be
refused" forms from the `refuse` entries. Removing a row from the table therefore leaves its entry required (RED),
instead of shrinking the obligation and moving the form into the refused set.
`write()` regenerates `engine_math_domain.json`; `test_engine_math_sweep.py::test_the_domain_manifest_is_cpythons`
compares the committed file with a fresh run.
"""
from __future__ import annotations

import itertools
import json
import math
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "engine_math_domain.json"

# the functions in scope, by name and arity (the issue's list; `**` is also the two-argument builtin `pow`)
FUNCTIONS = (
    ("math.sqrt", 1), ("math.fabs", 1), ("math.floor", 1), ("math.ceil", 1), ("math.trunc", 1),
    ("math.isfinite", 1), ("math.isinf", 1), ("round", 1), ("round", 2),
    ("math.exp", 1), ("math.log", 1), ("math.log2", 1), ("math.log10", 1), ("math.sin", 1), ("math.cos", 1),
    ("math.tan", 1), ("math.asin", 1), ("math.acos", 1), ("math.atan", 1),
    ("math.copysign", 2), ("math.fmod", 2), ("math.atan2", 2), ("math.pow", 2), ("math.hypot", 2),
    ("min", 2), ("max", 2), ("**", 2),
)
CLASSES = ("float", "int", "bool")

FMA = "CPython's algorithm needs a fused multiply-add, which is not linked into an engine kernel"
CODEC = "its correctly rounded decimal result needs the number-to-text codec, not linked into an engine kernel"
# #617: `math_fmod_impl` returns the host C library's `fmod` for a NaN operand (which NaN,
# and whether a signalling NaN is quietened, differ between C libraries), so no one kernel is exact on every host
HOST_FMOD = "CPython returns the host C library's `fmod` for a NaN operand, which differs between C libraries"
MIXED = "the result is one of the arguments, so its type follows the values (refused)"
BOOL2 = "a bool operand of a two-argument maths function or of `**` has no row (convert it: `int(b)`)"


def declared(op: str, classes: tuple) -> str | None:
    """The declared refusals (the contract, each with its reason)."""
    if op == "math.hypot":
        return FMA
    if op == "math.fmod":
        return HOST_FMOD
    if op == "round" and len(classes) == 2:
        return CODEC
    if op in ("min", "max") and len(set(classes)) > 1:
        return MIXED
    if len(classes) == 2 and op not in ("min", "max") and "bool" in classes:
        return BOOL2
    return None


# a form whose result class follows the values but which is admitted, with the declared in-kernel refusal of the
# rows whose CPython result is not of the row's class
COMPLEX = "a negative base to a non-integral power is a complex number: that row is refused (complex-result)"
ADMITTED_WITH_ROW_REFUSAL = {
    ("**", ("int", "int")): ("int", "a negative exponent gives a float: that row is refused (output-int64-overflow)"),
    ("**", ("float", "float")): ("float", COMPLEX),
    ("**", ("int", "float")): ("float", COMPLEX),
}


def catalogue() -> dict:
    sys.path.insert(0, str(HERE))
    import engine_math_sweep as S

    return {"float": S.LIBM_FLOATS, "int": S.INTS, "bool": S.BOOLS, "exponents": S.POW_EXPONENTS}


def call(op: str, xs: tuple):
    if op == "**":
        return xs[0] ** xs[1]
    if op in ("round", "min", "max"):
        return {"round": round, "min": min, "max": max}[op](*xs)
    return getattr(math, op.split(".")[1])(*xs)


def outcome(op: str, xs: tuple) -> tuple:
    import warnings

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            r = call(op, xs)
    except Exception as e:  # noqa: BLE001
        return ("raise", type(e).__name__)
    if isinstance(r, bool) or type(r).__name__ == "bool":
        return ("bool", bool(r))
    if isinstance(r, complex):
        return ("complex",)
    try:
        import numpy as np

        if isinstance(r, np.integer):
            r = int(r)
        elif isinstance(r, np.floating):
            r = float(r)
    except ImportError:  # pragma: no cover
        pass
    if isinstance(r, int):
        return ("int", r) if -(2 ** 63) <= r < 2 ** 63 else ("int-out-of-range",)
    return ("float", struct.pack("<d", r).hex())


def numpy_dependent(op: str, grids: list) -> bool:
    """Does CPython's outcome change when every int / float operand is the NumPy scalar a numeric row dtype hands a
    row kernel (`np.int64` / `np.float64`; a bool field is never one: a bool column makes the row `object`)? A NumPy
    int that wraps where the Python int leaves int64 is not a change (the engine refuses that row loudly), nor is a
    message: the outcome is compared by class and value."""
    import numpy as np

    def np_of(v):
        return v if isinstance(v, bool) else (np.int64(v) if isinstance(v, int) else np.float64(v))

    for xs in itertools.product(*grids):
        p, r = outcome(op, xs), outcome(op, tuple(np_of(v) for v in xs))
        if p != r and not (p == ("int-out-of-range",) and r[0] == "int"):
            return True
    return False


def entry(op: str, classes: tuple, cat: dict) -> dict:
    grids = [cat[c] for c in classes]
    if op == "**" and classes == ("int", "int"):
        grids = [cat["int"], cat["exponents"]]  # a huge exponent is a huge int: the closed exponent list
    if op == "round" and len(classes) == 2 and classes[1] == "int":
        grids = [grids[0], [0, 1, 2, -1]]
    results, raised = set(), set()
    for xs in itertools.product(*grids):
        try:
            results.add(type(call(op, xs)).__name__)
        except (ValueError, OverflowError, ZeroDivisionError, TypeError) as e:
            raised.add(type(e).__name__)
    e = {"op": op, "classes": list(classes), "results": sorted(results), "raises": sorted(raised),
         "numpy_dependent": numpy_dependent(op, grids)}
    why = declared(op, classes)
    special = ADMITTED_WITH_ROW_REFUSAL.get((op, classes))
    if why is not None:
        e.update(decision="refuse", reason=why)
    elif special is not None:
        e.update(decision="admit", result=special[0], row_refusal=special[1])
    elif len(results) == 1:
        e.update(decision="admit", result=next(iter(results)))
    else:
        e.update(decision="refuse", reason=f"CPython's result class follows the values ({sorted(results)})")
    return e


def generate() -> list:
    cat = catalogue()
    return [entry(op, cls, cat) for op, n in FUNCTIONS for cls in itertools.product(CLASSES, repeat=n)]


def load() -> list:
    return json.loads(OUT.read_text(encoding="utf-8"))["entries"]


def write() -> int:
    """Regenerate `engine_math_domain.json` from CPython (the test compares the committed file with `generate()`)."""
    fresh = {"generator": "tests/pythscribe/data_engine/engine_math_domain.py",
             "python": sys.version.split()[0], "entries": generate()}
    OUT.write_text(json.dumps(fresh, indent=1) + "\n", encoding="utf-8")
    return len(fresh["entries"])
