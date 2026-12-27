"""The operand-bit row space of `complex` `+ - * /`, and the CPython observation of a row (stdlib only).

CPython decides these in `Objects/complexobject.c`: `_Py_c_sum` / `_Py_c_diff` / `_Py_c_prod` / `_Py_c_quot` (complex
OP complex), `_Py_cr_*` (complex OP real) and `_Py_rc_*` (real OP complex), reached through `complex_add` /
`complex_sub` / `complex_mul` / `complex_div` (COMPLEX_BINOP). WHICH NaN a part answers when a NaN meets another NaN
inside a kernel (two NaN operands, or one NaN operand and a NaN the kernel made, such as `inf / inf`) is fixed by the
build's compiled operand order, so two CPython builds of one version can answer different NaN bits for one input. The
rows below are therefore observed on each supported build and committed as records
(`complex_arith_bits.records.json`); the Windows build is the release host's oracle.

  rows     per op: "cc" a.real a.imag b.real b.imag | "cr" a.real a.imag b | "rc" a b.real b.imag, every operand over
           BITS: both zeros, finite values of each magnitude class, both infinities, quiet NaNs of each sign with and
           without a payload, a signalling NaN of each sign. No NaN, one, two (distinct payloads), three and four.
  observe  the two result parts' bits, or the ZeroDivisionError text.

A library, not an entry point. From this directory, with CPython 3.14.7 on any platform:

  python -c "import complex_arith_rows as m; m.record('<out.json>')"       this build's observations, as a file
  python -c "import complex_arith_rows as m; raise SystemExit(m.check_host())"
      this build against its platform's committed record (exit 1 on any difference): how a host confirms the record
"""
import gzip
import itertools
import json
import operator
import platform
import struct
import sys

BITS = (
    "0000000000000000", "8000000000000000", "3ff0000000000000", "bff8000000000000", "0000000000000001",
    "01a56e1fc2f8f359", "fe3a8b6d7bfc0cb5", "7fefffffffffffff", "7ff0000000000000", "fff0000000000000",
    "7ff8000000000000", "fff8000000000000", "7ff800000000beef", "fff800000000beef", "7ff0000000000001",
    "fff4000000000000",
)
OPS = {"add": operator.add, "sub": operator.sub, "mul": operator.mul, "div": operator.truediv}


def f(h):
    return struct.unpack(">d", bytes.fromhex(h))[0]


def h(x):
    return struct.pack(">d", x).hex()


def is_nan(bits):
    v = int(bits, 16)
    return (v >> 52) & 0x7FF == 0x7FF and v & ((1 << 52) - 1) != 0


def rows():
    """The operand rows of ONE op (the same for every op), in the order every record uses."""
    out = [("cc", ar, ai, br, bi) for ar, ai, br, bi in itertools.product(BITS, repeat=4)]
    for ar, ai, x in itertools.product(BITS, repeat=3):
        out.append(("cr", ar, ai, x))
        out.append(("rc", x, ar, ai))
    return out


def operands(row):
    kind, v = row[0], [f(b) for b in row[1:]]
    if kind == "cc":
        return complex(v[0], v[1]), complex(v[2], v[3])
    if kind == "cr":
        return complex(v[0], v[1]), v[2]
    return v[0], complex(v[1], v[2])


def observe(op, row):
    a, b = operands(row)
    try:
        z = OPS[op](a, b)
    except ZeroDivisionError as e:
        return "ZeroDivisionError:" + str(e)
    return h(z.real) + "," + h(z.imag)


def value(obs):
    """The Python value of an observation: the complex, or the ZeroDivisionError's message as ('raise', name, text)."""
    if obs.startswith("ZeroDivisionError:"):
        return ("raise", "ZeroDivisionError", obs.split(":", 1)[1])
    re, im = obs.split(",")
    return complex(f(re), f(im))


def record(path):
    """Write this interpreter's observation of every row of every op:
    {"python", "platform", "machine", "rows": n per op, "table", "obs": {op: [index into table per row]}}."""
    table, index, obs = [], {}, {}
    rs = rows()
    for op in OPS:
        col = obs[op] = []
        for r in rs:
            o = observe(op, r)
            if o not in index:
                index[o] = len(table)
                table.append(o)
            col.append(index[o])
    doc = {"python": sys.version, "platform": sys.platform, "machine": platform.machine(), "rows": len(rs),
           "table": table, "obs": obs}
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, separators=(",", ":"))
        fh.write("\n")
    return doc


RECORDS = "complex_arith_bits.records.json.gz"
BUILD_OF_PLATFORM = {"win32": "windows", "linux": "linux"}


def load_records(path=None):
    """The committed records: {"bits", "ops", "rows", "table", "builds": {name: {"python", "platform", "machine",
    "obs": {op: [index into table per row]}}}}. Fails closed on a record that is not over THIS row space."""
    import os
    path = path or os.path.join(os.path.dirname(os.path.abspath(__file__)), RECORDS)
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        doc = json.load(fh)
    n = len(rows())
    if tuple(doc["bits"]) != BITS or list(doc["ops"]) != list(OPS) or doc["rows"] != n:
        raise ValueError(f"{path}: not a record of this row space (bits / ops / rows differ)")
    for name, b in doc["builds"].items():
        for op in OPS:
            col = b["obs"].get(op)
            if col is None or len(col) != n or not all(0 <= i < len(doc["table"]) for i in col):
                raise ValueError(f"{path}: build {name!r} op {op!r}: not one observation per row")
    return doc


def recorded(doc, build, op):
    """The recorded observations of one build for one op, one string per row."""
    t = doc["table"]
    return [t[i] for i in doc["builds"][build]["obs"][op]]


def check_host(path=None, out=print):
    """This interpreter against the committed record of its platform's build. Returns the number of differing rows
    (0 = the record is this build's), or -1 when no build is recorded for this platform."""
    doc = load_records(path)
    build = BUILD_OF_PLATFORM.get(sys.platform)
    if build not in doc["builds"]:
        out(f"complex_arith_rows: no build recorded for platform {sys.platform!r}")
        return -1
    rs, bad = rows(), 0
    for op in OPS:
        want = recorded(doc, build, op)
        diff = [(r, w, g) for r, w in zip(rs, want) for g in (observe(op, r),) if g != w]
        bad += len(diff)
        out(f"complex_arith_rows: {build} {op}: {len(rs)} rows, {len(diff)} differ from the record")
        for r, w, g in diff[:8]:
            out(f"   {r}: recorded {w}  this host {g}")
    out(f"complex_arith_rows: this host: {sys.version} [{sys.platform}]; recorded: {doc['builds'][build]['python']}")
    return bad
