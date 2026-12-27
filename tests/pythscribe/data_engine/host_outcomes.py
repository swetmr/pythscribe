"""THE per-host record of CPython's outcomes for the C-library-valued operations of the engine table.

CPython computes some operations by calling the platform C library: the value, or the NaN, it returns is that
library's, so CPython itself differs between hosts (the Windows UCRT's `fmod(inf, 1.0)` is `0x7ff8000000000000`,
glibc's `0xfff8000000000000`, so `inf // 1.0` and `inf % 1.0` differ; the UCRT's `fmod` keeps a signalling NaN
operand; last digits of `sin` / `tan` / `atan2` differ). The inclusion derivation (`e2_inclusion.py`) judges a key on
EVERY host it knows: this host by its measured CPython, another host by that host's RECORD, written here on that host
and committed as `engine_host_outcomes_<host>.json` (`engine_math_sweep.this_host()` naming). A cell the derivation
reads that is missing from another host's record is an error, never this host's value
(`engine_math_sweep.host_oracle_outcomes`).

The recorded operations (`RECORDED`) are taken from the engine table (`e2_inclusion.candidates()`, which reads
`pythscribe.data.engine_ops.ENGINE_OPS`): every operation is classified by the CPython 3.14.7 code that decides it,
either RECORDED (its result can come from a C library call) or NOT_RECORDED (CPython's own code, or one SSE2
instruction, the same on every x86-64 host; the two-NaN cells of `+ - * /` are the owner's documented list,
`engine_host_divergences.json`). An operation in neither table fails `generate()` and the record check, by name.

The cells: every candidate key of a recorded operation (each operand class: `int` / `float` / `bool` and the NumPy
scalars `np.int64` / `np.float64` / `np.bool_`) x the derivation's own edge catalogue (`e2_inclusion.edge_tuples`:
`FLOATS` with its NaN axis, `INTS`, `BOOLS`; every operand position over the whole catalogue, so both operand orders).
A `math.*` call converts a NumPy scalar to the same C double first (`Modules/mathmodule.c`), so a `math.*` cell is
recorded once, under its Python key (`key_of` projects it). The outcome is CPython's: the result's class and exact
value (a float by its IEEE bits), or the exception class.

    python host_outcomes.py write     # writes engine_host_outcomes_<this host>.json (an intended re-record only)
    python host_outcomes.py check     # recomputes this host's record and compares it with the committed one
"""
from __future__ import annotations

import json
import math
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
for _p in (HERE, HERE.parents[2]):  # the derivation's modules; the repository (`pythscribe.data.engine_ops`)
    if str(_p) not in sys.path:
        sys.path.append(str(_p))

# CPython 3.14.7: the code that decides each recorded operation's result
RECORDED = {
    "%": "Objects/floatobject.c float_rem: mod = fmod(vx, wx) (the C library); a NaN fmod returns is the result",
    "//": "Objects/floatobject.c float_floor_div -> _float_div_mod: mod = fmod(vx, wx); div = (vx - mod) / wx; "
          "floor(div): the NaN fmod creates for an infinite dividend survives",
    "**": "Objects/floatobject.c float_pow: pow(iv, iw) (the C library); Objects/longobject.c long_pow sends an int "
          "** negative int to float_pow",
    "abs": "Objects/floatobject.c float_abs: fabs (the C library)",
    "math.fabs": "Modules/mathmodule.c FUNC1(fabs, fabs) -> math_1",
    "math.sqrt": "Modules/mathmodule.c FUNC1D(sqrt, sqrt) -> math_1",
    "math.exp": "Modules/mathmodule.c FUNC1(exp, exp) -> math_1",
    "math.log": "Modules/mathmodule.c math_log -> loghelper -> m_log -> log",
    "math.log2": "Modules/mathmodule.c math_log2 -> loghelper -> m_log2 -> log2",
    "math.log10": "Modules/mathmodule.c math_log10 -> loghelper -> m_log10 -> log10",
    "math.sin": "Modules/mathmodule.c FUNC1D(sin, sin) -> math_1",
    "math.cos": "Modules/mathmodule.c FUNC1D(cos, cos) -> math_1",
    "math.tan": "Modules/mathmodule.c FUNC1D(tan, tan) -> math_1",
    "math.asin": "Modules/mathmodule.c FUNC1D(asin, asin) -> math_1",
    "math.acos": "Modules/mathmodule.c FUNC1D(acos, acos) -> math_1",
    "math.atan": "Modules/mathmodule.c FUNC1(atan, atan) -> math_1",
    "math.atan2": "Modules/mathmodule.c FUNC2(atan2, atan2) -> math_2 -> atan2",
    "math.copysign": "Modules/mathmodule.c FUNC2(copysign, copysign) -> math_2 -> copysign",
    "math.pow": "Modules/mathmodule.c math_pow_impl: pow (the C library) outside its own special cases",
}
NOT_RECORDED = {
    "+": "Objects/floatobject.c float_add: one SSE2 instruction (two NaN operands: the documented list)",
    "-": "Objects/floatobject.c float_sub: one SSE2 instruction (two NaN operands: the documented list)",
    "*": "Objects/floatobject.c float_mul: one SSE2 instruction (two NaN operands: the documented list)",
    "/": "Objects/floatobject.c float_div: one SSE2 instruction after CPython's own zero check",
    "<": "Objects/floatobject.c float_richcompare: CPython's own code",
    "<=": "Objects/floatobject.c float_richcompare: CPython's own code",
    ">": "Objects/floatobject.c float_richcompare: CPython's own code",
    ">=": "Objects/floatobject.c float_richcompare: CPython's own code",
    "==": "Objects/floatobject.c float_richcompare: CPython's own code",
    "!=": "Objects/floatobject.c float_richcompare: CPython's own code",
    "<<": "Objects/longobject.c long_lshift: integers only",
    ">>": "Objects/longobject.c long_rshift: integers only",
    "&": "Objects/longobject.c long_and / bool_and: integers only",
    "|": "Objects/longobject.c long_or / bool_or: integers only",
    "^": "Objects/longobject.c long_xor / bool_xor: integers only",
    "invert": "Objects/longobject.c long_invert: integers only",
    "neg": "Objects/floatobject.c float_neg: a sign flip in CPython's own code",
    "pos": "Objects/floatobject.c float_pos: the value itself",
    "not": "Objects/object.c PyObject_IsTrue: CPython's own code",
    "truth": "Objects/object.c PyObject_IsTrue: CPython's own code",
    "and": "Python/ceval.c: a truth test and one operand returned",
    "or": "Python/ceval.c: a truth test and one operand returned",
    "int": "Objects/longobject.c PyLong_FromDouble: exact (frexp / ldexp, C99 Annex F); a NaN or an infinity raises in "
           "CPython's own code",
    "float": "Objects/longobject.c PyLong_AsDouble: CPython's own correctly rounded conversion",
    "round": "Objects/floatobject.c float___round___impl: C round() of a finite value is exact (C99 F.10.6.6); a NaN "
             "or an infinity raises in CPython's own code",
    "math.floor": "Modules/mathmodule.c math_floor: floor() of a finite value is exact (C99 Annex F); a NaN or an "
                  "infinity raises in PyLong_FromDouble",
    "math.ceil": "Modules/mathmodule.c math_ceil: ceil() of a finite value is exact; a NaN or an infinity raises",
    "math.trunc": "Objects/floatobject.c float___trunc___impl: modf of a finite value is exact; a NaN or an infinity "
                  "raises",
    "math.isfinite": "Modules/mathmodule.c math_isfinite: the C99 classification macro",
    "math.isinf": "Modules/mathmodule.c math_isinf: the C99 classification macro",
    "min": "Python/bltinmodule.c min_max: CPython's own comparisons",
    "max": "Python/bltinmodule.c min_max: CPython's own comparisons",
    "format": "Python/dtoa.c / Python/formatter_unicode.c: CPython's own conversion",
    "repr": "Python/dtoa.c float_repr: CPython's own conversion",
}

_NP_CLASS = {"np.float64": "float64", "np.int64": "int64", "np.bool_": "bool_"}


def this_host() -> str:
    """The host key of the records and of the divergence list: `<os>-<machine>` (`linux-x86_64`, `windows-x86_64`,
    `darwin-arm64`)."""
    import platform

    osname = {"win32": "windows", "cygwin": "windows"}.get(sys.platform, sys.platform)
    machine = {"amd64": "x86_64", "x64": "x86_64", "aarch64": "arm64"}.get(platform.machine().lower(),
                                                                           platform.machine().lower())
    return f"{osname}-{machine}"


class MissingHostRecord(LookupError):
    """A cell the derivation reads has no row in another host's record (or that host has no record): never this
    host's value. Raised loudly; the derivation stops."""


def classification(ops) -> None:
    """Every operation of the engine table is RECORDED or NOT_RECORDED, never both: raises ValueError naming the
    others (a new table row cannot reach the derivation unclassified)."""
    ops = set(ops)
    both = set(RECORDED) & set(NOT_RECORDED)
    if both:
        raise ValueError(f"classified twice: {sorted(both)}")
    unclassified = ops - set(RECORDED) - set(NOT_RECORDED)
    if unclassified:
        raise ValueError(f"engine-table operations without a classification (RECORDED / NOT_RECORDED, with the "
                         f"CPython code that decides them): {sorted(unclassified)}")


def class_of(v) -> str:
    """The key class of an operand: `bool` / `int` / `float`, or the NumPy scalar class (`np.bool_` / `np.int64` /
    `np.float64`)."""
    t = type(v)
    if t.__module__ == "numpy":
        import numpy as np

        if isinstance(v, np.bool_):
            return "np.bool_"
        if isinstance(v, np.integer):
            return "np.int64"
        if isinstance(v, np.floating):
            return "np.float64"
        raise ValueError(f"an operand of NumPy class {t.__name__} has no key class")
    if t is bool:
        return "bool"
    if t is int:
        return "int"
    if t is float:
        return "float"
    raise ValueError(f"an operand of class {t.__name__} has no key class")


def key_of(op: str, operands) -> str:
    """The record key of a cell: its operand classes; a `math.*` cell under the Python projection (the call converts
    a NumPy scalar to the same C double)."""
    classes = [class_of(v) for v in operands]
    if op.startswith("math."):
        classes = [{"np.int64": "int", "np.float64": "float", "np.bool_": "bool"}.get(c, c) for c in classes]
    return ",".join(classes)


def _bits(v: float) -> str:
    return struct.pack(">d", float(v)).hex()


def row_of(operands) -> str:
    """The row name of a cell: each operand as a float's IEEE bits (hex), an int's decimal, a bool's 0 / 1."""
    out = []
    for v in operands:
        c = class_of(v)
        if c in ("float", "np.float64"):
            out.append(_bits(v))
        elif c in ("bool", "np.bool_"):
            out.append("1" if bool(v) else "0")
        else:
            out.append(str(int(v)))
    return ",".join(out)


def encode(outcome: tuple) -> str:
    """`("ok", value)` -> `<class>:<value>` (a float by its bits: `f` / `nf` for a NumPy float64, an int in decimal:
    `i` / `ni`, a bool `b` / `nb` 0 / 1, a complex `c:<re bits>,<im bits>`); `("raise", class, ...)` ->
    `raise:<class>`."""
    if outcome[0] == "raise":
        return f"raise:{outcome[1]}"
    if outcome[0] != "ok":
        raise ValueError(f"not an outcome: {outcome!r}")
    v = outcome[1]
    t = type(v)
    if t.__module__ == "numpy":
        import numpy as np

        if isinstance(v, np.bool_):
            return f"nb:{int(bool(v))}"
        if isinstance(v, np.integer):
            return f"ni:{int(v)}"
        if isinstance(v, np.float64):
            return f"nf:{_bits(v)}"
    elif t is bool:
        return f"b:{int(v)}"
    elif t is int:
        return f"i:{v}"
    elif t is float:
        return f"f:{_bits(v)}"
    elif t is complex:
        return f"c:{_bits(v.real)},{_bits(v.imag)}"
    raise ValueError(f"a result of class {t.__module__}.{t.__name__} has no record form: {v!r}")


def decode(s: str) -> tuple:
    """The outcome of a recorded row: `("ok", value)` of the recorded class, or `("raise", class)`."""
    tag, _, val = s.partition(":")
    if tag == "raise":
        return ("raise", val)

    def f(h: str) -> float:
        return struct.unpack(">d", bytes.fromhex(h))[0]
    if tag == "f":
        return ("ok", f(val))
    if tag == "i":
        return ("ok", int(val))
    if tag == "b":
        return ("ok", val == "1")
    if tag == "c":
        re, im = val.split(",")
        return ("ok", complex(f(re), f(im)))
    import numpy as np

    if tag == "nf":
        return ("ok", np.float64(f(val)))
    if tag == "ni":
        return ("ok", np.int64(int(val)))
    if tag == "nb":
        return ("ok", np.bool_(val == "1"))
    raise ValueError(f"not a recorded outcome: {s!r}")


def cells():
    """(op, key, operands) of every recorded cell: each recorded operation x each of its candidate keys (a `math.*`
    operation: its Python keys only) x the derivation's edge catalogue."""
    import e2_inclusion as S

    cands = S.candidates()
    classification({op for op, _, _ in cands})
    for op, key, _res in cands:
        if op not in RECORDED or (op.startswith("math.") and "np." in key):
            continue
        classes = key.split(",")
        py_classes = [S.PY_OF[c] for c in classes]
        for vals in S.edge_tuples(op, py_classes):
            yield op, key, [_as_class(c, v) for c, v in zip(classes, vals)]


def _as_class(c: str, v):
    if c.startswith("np."):
        import numpy as np

        return getattr(np, _NP_CLASS[c])(v)
    return v


def outcome(op: str, operands) -> tuple:
    """CPython's outcome of the cell here: `("ok", result)` or `("raise", exception class)` (the derivation's own
    evaluation, `e2_inclusion._apply`, warnings silenced)."""
    import e2_inclusion as S

    return S._obs(lambda: S._apply(op, list(operands)))


def generate() -> dict:
    """This host's record: {"ops": {op: {key: {row: outcome}}}} plus what it was measured with."""
    import platform

    ops: dict = {}
    n = 0
    for op, key, operands in cells():
        row = row_of(operands)
        if key_of(op, operands) != key:
            raise ValueError(f"{op} {key}: the operands {row} name the key {key_of(op, operands)}")
        ops.setdefault(op, {}).setdefault(key, {})[row] = encode(outcome(op, operands))
        n += 1
    try:
        import numpy
        np_version = numpy.__version__
    except ImportError:  # pragma: no cover -- the NumPy keys need NumPy: generate() fails before this
        np_version = None
    return {"host": this_host(), "python": sys.version, "numpy": np_version, "machine": platform.machine(),
            "about": "CPython's outcome (a result's class and exact value, or the exception class) for every cell of "
                     "the C-library-valued operations of the engine table over the inclusion derivation's edge "
                     "catalogue, measured on this host by tests/pythscribe/data_engine/host_outcomes.py (its "
                     "docstring); read by engine_math_sweep.host_oracle_outcomes where another host judges this one",
            "rows": n, "ops": ops}


def record_path(host: str) -> Path:
    return HERE / f"engine_host_outcomes_{host}.json"


def dumps(rec: dict) -> str:
    """The committed form: one row per line, sorted, so a re-record diffs by row."""
    head = {k: v for k, v in rec.items() if k != "ops"}
    lines = ["{"]
    for k in sorted(head):
        lines.append(f"{json.dumps(k)}: {json.dumps(head[k])},")
    lines.append('"ops": {')
    ops = rec["ops"]
    for i, op in enumerate(sorted(ops)):
        lines.append(f"{json.dumps(op)}: {{")
        keys = ops[op]
        for j, key in enumerate(sorted(keys)):
            lines.append(f"{json.dumps(key)}: {{")
            rows = keys[key]
            body = [f"{json.dumps(r)}: {json.dumps(rows[r])}" for r in sorted(rows)]
            lines.append(",\n".join(body))
            lines.append("}" + ("," if j < len(keys) - 1 else ""))
        lines.append("}" + ("," if i < len(ops) - 1 else ""))
    lines.append("}")
    lines.append("}")
    return "\n".join(lines) + "\n"


_CACHE: dict = {}


def load(host: str) -> dict:
    """The committed record of `host` (cached). Raises MissingHostRecord when that host has none, and ValueError when
    the record names another host or holds no row (an emptied record is never a green derivation)."""
    if host not in _CACHE:
        p = record_path(host)
        if not p.is_file():
            raise MissingHostRecord(f"no record of CPython's outcomes for {host} ({p.name}): generate it on that host "
                                    f"(host_outcomes.py write)")
        rec = json.loads(p.read_text(encoding="utf-8"))
        if rec.get("host") != host:
            raise ValueError(f"{p.name} records host {rec.get('host')!r}, not {host!r}")
        if not rec.get("ops") or not any(rows for keys in rec["ops"].values() for rows in keys.values()):
            raise ValueError(f"{p.name} holds no row: an emptied record")
        _CACHE[host] = rec
    return _CACHE[host]


def recorded_outcome(op: str, operands, host: str) -> tuple:
    """`host`'s recorded CPython outcome of the cell. MissingHostRecord when the record has no such row."""
    rec = load(host)
    key, row = key_of(op, operands), row_of(operands)
    s = rec["ops"].get(op, {}).get(key, {}).get(row)
    if s is None:
        raise MissingHostRecord(f"{host}'s record has no row {op} {key} ({row}): a cell outside the recorded "
                                f"catalogue, or a stale record (host_outcomes.py write on {host})")
    return decode(s)


def differences(committed: dict, here: dict) -> list[str]:
    """Every row whose outcome differs, or that only one record holds, named (the recompute control)."""
    out = []
    a, b = committed.get("ops", {}), here.get("ops", {})
    for op in sorted(set(a) | set(b)):
        for key in sorted(set(a.get(op, {})) | set(b.get(op, {}))):
            ra, rb = a.get(op, {}).get(key, {}), b.get(op, {}).get(key, {})
            for row in sorted(set(ra) | set(rb)):
                if ra.get(row) != rb.get(row):
                    out.append(f"{op} {key} ({row}): committed {ra.get(row)}, here {rb.get(row)}")
    if committed.get("host") != here.get("host"):
        out.append(f"host: committed {committed.get('host')}, here {here.get('host')}")
    return out


def main(argv) -> int:
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "write":
        rec = generate()
        record_path(rec["host"]).write_text(dumps(rec), encoding="utf-8", newline="\n")
        print(f"wrote {record_path(rec['host']).name}: {rec['rows']} rows, {len(rec['ops'])} operations "
              f"({sorted(rec['ops'])})")
        return 0
    if cmd == "check":
        p = record_path(this_host())
        if not p.is_file():
            print(f"RED: no committed record for {this_host()} ({p.name})")
            return 1
        committed = json.loads(p.read_text(encoding="utf-8"))
        here = generate()
        diff = differences(committed, here)
        print(f"{p.name}: {committed.get('rows')} rows committed, {here['rows']} recomputed here; "
              f"{len(diff)} differ")
        for d in diff[:40]:
            print("  " + d)
        return 1 if diff else 0
    raise SystemExit(__doc__)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
