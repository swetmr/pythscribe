"""THE host authority of the complex generators: every row is judged against the RELEASE host's CPython.

Which NaN a complex `+ - * /` answers when two NaNs meet inside a kernel is fixed by a CPython build's compiled
operand order (`complex_arith_rows.py`), so the oracle a generator runs against on one host can answer other NaN bits
than the release host's build (CPython 3.14.7 for Windows x86-64) for the same row. `<generator>.host.json` records
every such row with BOTH builds' answers: {"builds": {name: its `sys.version`}, "rows": {case id: {"windows": obs,
"linux": obs}}}, each obs the two result parts' bits (`complex_arith_rows.value` turns it back into the complex).

`Host(path, setup, exprs).pins(id, lanes)` is the one decision, made from the ORACLE interpreter's own answer (the
command every diffkit oracle run uses, `PYTHS_ORACLE_PYTHON`), never from a host's name: the recorded rows'
expressions are evaluated once by that interpreter, as one oracle program.
  the row is not recorded            no pin: the builds agree, the live oracle is the release host's answer
  the oracle answers the row as the
  Windows record does                 no pin (the release host itself, or a build that orders the kernel alike)
  it answers differently              every lane is pinned to the WINDOWS record's observation

So on every host the runtime must answer the release host's bits; the pin is the host's divergence, never the
runtime's.
"""
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import diffkit  # noqa: E402
import sweep_judge as J  # noqa: E402 -- THE shared exact judge (diffkit put `tests/` on the path)

C = sys.modules["core"]  # diffkit's core, as the package loaded it: THE oracle runner (`run_side`)
MARK = "host|"
import complex_arith_rows as R  # noqa: E402

REASON = ("host oracle: this host's CPython build answers other NaN bits for this row than the release host's build "
          "(CPython 3.14.7 for Windows x86-64); both answers are recorded, the runtime must answer the release host's")


def load(path):
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    rows = doc["rows"]
    if set(doc["builds"]) != {"windows", "linux"} or not all(set(r) == {"windows", "linux"} for r in rows.values()):
        raise diffkit.DiffkitError(f"{path}: every recorded row carries exactly the windows and the linux answer")
    if any(r["windows"] == r["linux"] for r in rows.values()):
        raise diffkit.DiffkitError(f"{path}: a recorded row on which the two builds agree is not a divergence")
    return rows


class Host:
    def __init__(self, path, setup, exprs):
        """`exprs`: {case id: the case's expression}, covering every recorded id (a recorded id the generator no
        longer yields fails closed: the record is stale)."""
        self.rows = load(path)
        gone = sorted(set(self.rows) - set(exprs))
        if gone:
            raise diffkit.DiffkitError(f"{path}: {len(gone)} recorded rows are not cases of the generator (first: {gone[0]})")
        self.answers = self._oracle(setup, {cid: exprs[cid] for cid in self.rows})

    @staticmethod
    def _oracle(setup, exprs):
        """{case id: the oracle interpreter's answer as result-part bits, or 'other'} (one oracle program)."""
        if not exprs:
            return {}
        lines = [setup, "import struct as _host_struct\n", "def _host_bits(v):\n"
                 "    if type(v) is not complex:\n        return 'other'\n"
                 "    return _host_struct.pack('>d', v.real).hex() + ',' + _host_struct.pack('>d', v.imag).hex()\n"]
        lines += [f"print({MARK + cid!r} + '\\t' + _host_bits({expr}), flush=True)\n" for cid, expr in exprs.items()]
        with tempfile.TemporaryDirectory() as td:
            out, err = C.run_side("".join(lines), C.CPYTHON, None, Path(td))
        if err is not None:
            raise diffkit.DiffkitError(f"the host-oracle program failed: {err}")
        got = dict(l[len(MARK):].split("\t", 1) for l in out.splitlines() if l.startswith(MARK))
        if set(got) != set(exprs):
            raise diffkit.DiffkitError(f"the host-oracle program answered {len(got)} of {len(exprs)} recorded rows")
        return got

    def pins(self, cid, lanes):
        rec = self.rows.get(cid)
        if rec is None or self.answers[cid] == rec["windows"]:
            return {}
        want = J.observe_call(lambda: R.value(rec["windows"]), refs=[])
        return {lane: diffkit.Pin(REASON, want) for lane in lanes}
