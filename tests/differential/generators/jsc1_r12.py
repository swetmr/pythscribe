"""jsc1 R1 / R2 on the DIFFKIT generator interface (tests/differential/README.md "Adding a generator").

The case space is the jsc1 generator's (`tests/differential/gen_jsc1_sweep.py`: `gen_r1` / `gen_r2` and the axes they
call, generated from CPython introspection and the runtime's own tables), so the committed corpora
`corpus.d/jsc1_r1.json` / `jsc1_r2.json` and these cases are ONE space: every corpus row is a case here, with the same
id, setup and expression. It is the sibling of `jsc1_r34.py` (same lanes, same pin rule: an `_xfail` row carries the
exact observation of each lane in `jsc1_r12.pins.json`, replayed value for value; a pinned lane that now equals
CPython is an XPASS, RED). `generators/jsc1.py` yields both modules' cases as one generator.

  python3.14 tests/differential/diffkit run --gen tests/differential/generators/jsc1_r12.py

This module is a generator only: it has no command line.
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import diffkit  # noqa: E402
import gen_jsc1_sweep as G  # noqa: E402
import jsc1_r34 as _base  # noqa: E402  (the lanes, the grouping and the bootstrap switch are that module's)

PINS = HERE / "jsc1_r12.pins.json"
LANES = _base.LANES
# Rows the shipped path gets RIGHT (they pass run.mjs) but whose toolkit observation differs through a gap that is
# main's too: pinned with that reason, so they turn XPASS (RED) the day the gap closes.
TOOLKIT_PINS = {
    "jsc1_r1_classrepr": "pre-existing on main: the toolkit observes a class object by `type(cls).__module__` / "
                         "`__qualname__`, which read None for the metatype of a compiled class (the row's own cells -- "
                         "the reprs and `__mro__` -- equal CPython's, and it passes run.mjs)",
}
# ... and the catalogue rows of the same kind (data: `jsc1_r12.known.json` "toolkit"; see gen_jsc1_sweep.CAT_PRE)
_KNOWN = HERE / "jsc1_r12.known.json"
if _KNOWN.is_file():
    for _cid in json.loads(_KNOWN.read_text(encoding="utf-8")).get("toolkit", []):
        TOOLKIT_PINS[_cid] = ("pre-existing on main (the same observation there): the toolkit's typed observation of this "
                              "catalogue row differs from CPython's while its printed value does not (it passes run.mjs)")


def corpus_rows():
    G.ROWS.clear()
    G.NOTES.clear()
    G.gen_r1()
    G.gen_r2()
    return G.ROWS["jsc1_r1.json"] + G.ROWS["jsc1_r2.json"]


SAME = {"same_as": LANES[0]}  # in the pins file: this lane's observation is exactly the first lane's (stored once)


def load_pins():
    pins = json.loads(PINS.read_text(encoding="utf-8")) if PINS.is_file() else {}
    for p in pins.values():
        for lane in list(p):
            if p[lane] == SAME:
                p[lane] = p[LANES[0]]
    return pins


def cases():
    pins = load_pins() if not _base.BOOTSTRAP else {}
    for r in corpus_rows():
        if "_skip" in r:
            continue
        cid = r["id"]
        p = pins.get(cid, {})
        why = r.get("_xfail") or TOOLKIT_PINS.get(cid)
        if why is not None and set(p) != set(LANES) and not _base.BOOTSTRAP:
            raise diffkit.DiffkitError(f"{cid}: an `_xfail` / toolkit row needs an exact pin on every lane ({PINS.name})")
        if why is None and p:
            raise diffkit.DiffkitError(f"{cid}: a pin on a row that is neither `_xfail` nor a toolkit pin ({PINS.name})")
        yield diffkit.case(cid, r["expr"], setup=r["_setup"], lanes=LANES, group=_base._group(r["_setup"]),
                           label=f"{cid}", pins={lane: {"reason": why, "obs": p[lane]} for lane in p})


def write_pins(results_path: str) -> int:
    """Rewrite PINS from a head results file: exactly the `_xfail` rows, each lane's executed observation (or, for
    a lane that refused the program, that refusal's stage and message)."""
    import core as _core  # the toolkit module (diffkit/__init__ puts it on sys.path)
    recs = _core.load_results(results_path)
    xf = {r["id"] for r in corpus_rows() if "_xfail" in r} | set(TOOLKIT_PINS)
    old = load_pins()
    out = {}
    for cid in sorted(xf):
        for lane in LANES:
            o = recs.get((cid, lane), {}).get("got") or old.get(cid, {}).get(lane)
            if o is None:
                print(f"write-pins: no head observation for {cid} on {lane}", file=sys.stderr)
                return 1
            if not _core.executed(o) and not _core.is_refusal(o):
                # a lane that refused the program (a compile refusal): the pin declares exactly that refusal
                f = _core.failure_of(o)
                if f is None:
                    print(f"write-pins: {cid} on {lane} neither executed nor failed at a stage: {o}", file=sys.stderr)
                    return 1
                o = {"kind": _core.REFUSED, "stage": f[0], "message": f[1]}
            out.setdefault(cid, {})[lane] = o
    for p in out.values():  # a lane whose observation equals the first lane's is stored as a reference to it
        for lane in LANES[1:]:
            if p[lane] == p[LANES[0]]:
                p[lane] = dict(SAME)
    PINS.write_text(json.dumps(out, indent=1, sort_keys=True, ensure_ascii=True) + "\n", encoding="utf-8")
    print(f"write-pins: {len(out)} pinned rows -> {PINS}")
    return 0
