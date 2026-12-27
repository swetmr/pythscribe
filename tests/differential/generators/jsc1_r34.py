"""jsc1 R3 / R4 on the DIFFKIT generator interface (tests/differential/README.md "Adding a generator").

The case space is the jsc1 generator's (`tests/differential/gen_jsc1_sweep.py`: `gen_r3` / `gen_r4` and the axes
they call, generated from CPython introspection and the CPython v3.14.7 branch tables), so the committed corpora
`corpus.d/jsc1_r3.json` / `jsc1_r4.json` and these cases are ONE space: every corpus row is a case here, with the same
id, setup and expression. (Round 4: the round-3 refusal generator is deleted with the boundary rule it declared; a
class with several exception bases is a generated row, `r3d_mro_*`.)

Lanes: `compile` (the package runtime) and `run` (the inline runtime). Everything else (the observer, the execution
marker, main vs head keyed on the union of ids, coverage, mutants) is the toolkit's:

  python3.14 tests/differential/diffkit run   --gen tests/differential/generators/jsc1_r34.py
  python3.14 tests/differential/diffkit sweep --gen tests/differential/generators/jsc1_r34.py \\
      --main-pyths <main pyths> --main-repo <main tree>

PINS: a case where the build under test is KNOWN to differ from CPython carries the exact observation, with a reason,
in `jsc1_r34.pins.json` (`_xfail` corpus rows: every one has an entry, for both lanes; `diffkit run` replays it value
for value, and a pinned lane that now equals CPython is an XPASS, RED). `write_pins(<head results.json>)` rewrites the
file from a head run, for exactly the `_xfail` rows, and fails on anything else. This module is a generator only: it
has no command line (round 5: the branch adds no entrypoint; `scripts/gate_registry.py` R3).
"""
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import diffkit  # noqa: E402
import gen_jsc1_sweep as G  # noqa: E402

PINS = HERE / "jsc1_r34.pins.json"
# JSC1_R34_BOOTSTRAP=1: the `_xfail` rows run UNPINNED (each is then RED where it differs), to record the head
# observations `--write-pins` reads; never a gate run.
BOOTSTRAP = __import__("os").environ.get("JSC1_R34_BOOTSTRAP") == "1"
LANES = ("compile", "run")
# Rows the shipped path gets RIGHT (they pass run.mjs) but the toolkit's JS-lane observer cannot spell: pinned with the
# toolkit reason, so they turn XPASS (RED) the day the toolkit is fixed. Reported to DIFFKIT.
TOOLKIT_PINS = {
    "jsc1_r4_mod_forms_ids": "toolkit: diffkit core.JS_TYPE_NAMES has no `bytearray`, so the JS lane spells a bytearray "
                             "value's type by the fallback `builtins.bytearray|name=bytearray` (CPython lane: "
                             "`builtins.bytearray`); `type(Y) is bytearray` is True on both shipped paths",
}

def corpus_rows():
    G.ROWS.clear()
    G.NOTES.clear()
    G.gen_r3()
    G.gen_r4()
    return G.ROWS["jsc1_r3.json"] + G.ROWS["jsc1_r4.json"]


def _group(setup: str) -> str:
    return "s" + hashlib.sha256(setup.encode("utf-8")).hexdigest()[:12]


def cases():
    pins = json.loads(PINS.read_text(encoding="utf-8")) if PINS.is_file() and not BOOTSTRAP else {}
    for r in corpus_rows():
        if "_skip" in r:
            continue
        cid = r["id"]
        p = pins.get(cid, {})
        why = r.get("_xfail") or TOOLKIT_PINS.get(cid)
        if why is not None and set(p) != set(LANES) and not BOOTSTRAP:
            raise diffkit.DiffkitError(f"{cid}: an `_xfail` / toolkit row needs an exact pin on every lane ({PINS.name})")
        if why is None and p:
            raise diffkit.DiffkitError(f"{cid}: a pin on a row that is neither `_xfail` nor a toolkit pin ({PINS.name})")
        yield diffkit.case(cid, r["expr"], setup=r["_setup"], lanes=LANES, group=_group(r["_setup"]),
                           label=f"{cid}", pins={lane: {"reason": why, "obs": p[lane]} for lane in p})


def write_pins(results_path: str) -> int:
    """Rewrite PINS from a head results file: exactly the `_xfail` rows, each lane's executed observation."""
    import core as _core  # the toolkit module (diffkit/__init__ puts it on sys.path)
    recs = _core.load_results(results_path)  # {(id, lane): record}; fails closed on a foreign file
    xf = {r["id"] for r in corpus_rows() if "_xfail" in r} | set(TOOLKIT_PINS)
    # rows absent from this results file keep their committed pin (a partial `--only` run updates only its rows)
    old = json.loads(PINS.read_text(encoding="utf-8")) if PINS.is_file() else {}
    out = {}
    for cid in sorted(xf):
        for lane in LANES:
            o = recs.get((cid, lane), {}).get("got") or old.get(cid, {}).get(lane)
            if o is None:
                print(f"write-pins: no head observation for {cid} on {lane}", file=sys.stderr)
                return 1
            out.setdefault(cid, {})[lane] = o
    PINS.write_text(json.dumps(out, indent=1, sort_keys=True, ensure_ascii=True) + "\n", encoding="utf-8")
    print(f"write-pins: {len(out)} pinned rows -> {PINS}")
    return 0
