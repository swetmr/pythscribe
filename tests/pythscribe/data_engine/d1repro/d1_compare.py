"""The reproducibility comparator: two artifacts (d1_runner.py output), byte for byte, cell by cell.

    python -c "import sys, d1_compare as C; sys.exit(C.main())" DIR_A/LABEL_A DIR_B/LABEL_B
    (each a path without the .cells / .manifest.json suffix; a library of test_d1repro.py, no `__main__` guard)

Every RULE comes from d1_policy (never from the artifacts), and every judge credits only what d1_schema calls a
COMPLETE observation (an absent field is never a default). GREEN (exit 0) only when all of these hold; otherwise
RED (exit 1), every reason listed:
- both files are readable and non-empty; both manifests are valid `manifest` nodes (d1_schema's grammar: every
  field, every pin a `pin` node whose value is written with the value grammar), their `cells_sha256` matches the
  bytes, their cell counts match the files, and their outcome census and unobservable count equal the recount
  from the cells;
- every cell on both sides, control or not, is a complete observation of one outcome (d1_schema.cell_problems);
- every pin d1_policy requires, and every pin either side records, is known to the policy, present on both sides,
  never a sentinel of an absent observation (UNPINNED / UNKNOWN / ERROR / NOT FRESH), of the SHAPE the policy
  requires of that pin (`d1_policy.pin_problems`: `None`, `""`, `{}` or `[]` is not a sha256), and recorded under
  the policy's role; `equal` and `fault` pins are equal; `seed` pins are
  explicit integers; `seed.hash_probe` is equal exactly when the seeds are; `recorded` pins are not compared;
- over the UNION of cell ids, every non-control cell is present on both sides with identical bytes, did not run
  on the CPython oracle, and holds no value the writer could not read exactly; at least one cell is compared;
- the non-determinism control: every cell of d1_policy.CONTROL_CELLS is declared by both manifests, present in both
  artifacts and EXECUTED on both sides (a missing, incomplete, skipped or erroring control is RED, never
  "caught"); its CPython-path arm holds an observed VALUE that ran on the CPython oracle on both sides; then, under DIFFERENT seeds that arm must differ
  (caught; identical means the control was not exercised), and under EQUAL seeds every control cell is identical.
Every differing, missing or extra cell is printed with the top-level fields that differ.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import d1_policy as P  # noqa: E402
import d1_schema as S  # noqa: E402

FORMAT = S.FORMAT
REQUIRED_PINS = P.REQUIRED_PINS
ARM_B = P.ARM_B


def load(stem: str):
    """(body, manifest, cells, duplicate ids, problems): an unreadable file is a problem, never an exception."""
    p = Path(stem)
    cells_path = p.with_name(p.name + ".cells")
    man_path = p.with_name(p.name + ".manifest.json")
    problems = []
    try:
        body = cells_path.read_bytes()
    except OSError as e:
        body = b""
        problems.append(f"cells file unreadable ({type(e).__name__})")
    man_raw = None
    try:
        man_raw = man_path.read_bytes()
        man = json.loads(man_raw.decode("utf-8"))
    except (OSError, ValueError, RecursionError) as e:
        man = {}
        problems.append(f"manifest unreadable ({type(e).__name__})")
    cells: dict[str, bytes] = {}
    dup = []
    for line in body.split(b"\n"):
        if not line:
            continue
        cid, _, obs = line.partition(b"\t")
        key = cid.decode("utf-8")
        if key in cells:
            dup.append(key)
        cells[key] = obs
    return body, man, cells, dup, problems, man_raw


def fields_differing(a: bytes, b: bytes) -> list[str]:
    try:
        ja, jb = json.loads(a), json.loads(b)
    except ValueError:
        return ["<unparseable>"]
    keys = sorted(set(ja) | set(jb))
    out = [k for k in keys if ja.get(k) != jb.get(k)]
    if "result" in out and isinstance(ja.get("result"), dict) and isinstance(jb.get("result"), dict):
        ra, rb = ja["result"], jb["result"]
        out = [k if k != "result" else "result." + ",".join(sorted(x for x in set(ra) | set(rb)
                                                                       if ra.get(x) != rb.get(x)))
               for k in out]
    return out


def executed(cid: str, raw: bytes | None) -> str | None:
    """None when the cell is a COMPLETE executed observation (d1_schema); otherwise why not (missing, incomplete,
    skipped, errored)."""
    probs = S.cell_problems(cid, raw)
    if probs:
        return "incomplete observation: " + "; ".join(probs[:4])
    oc = S.outcome(raw)
    return None if oc.startswith("executed") else f"not executed ({oc})"


def check_pins(pa: dict, pb: dict, red: list[str], declared: frozenset = frozenset()) -> tuple[bool, bool]:
    """`declared`: every pin name either manifest's pin list carries, valid pin node or not."""
    for name in sorted(set(REQUIRED_PINS) | set(pa) | set(pb) | set(declared)):
        role = P.role_of(name)
        if role is None:
            red.append(f"pin {name}: not in the policy (d1_policy.PIN_ROLES)")
            continue
        complete = True
        for side, pins in (("A", pa), ("B", pb)):
            p = pins.get(name)
            if p is None:
                red.append(f"pin {name}: missing or not a pin node on {side}")
                complete = False
            elif S.sentinel(p["value"]):
                red.append(f"pin {name}: {S.sentinel(p['value'])} on {side} (the observation is absent)")
            elif P.pin_problems(name, p["value"]):
                # a value without the shape the policy requires of this pin is not an observation of it
                red.append(f"{P.pin_problems(name, p['value'])[0]} on {side}")
                complete = False
            elif p["rule"] != role:
                red.append(f"pin {name}: recorded as {p['rule']!r} on {side}, the policy says {role!r}")
        if not complete:
            continue
        va, vb = pa[name]["value"], pb[name]["value"]
        if role in ("equal", "fault") and va != vb:
            red.append(f"pin {name}: {va!r} vs {vb!r}")
        elif role == "seed":
            for side, v in (("A", va), ("B", vb)):
                if v != "UNPINNED" and not (isinstance(v, str) and v.isdigit()):
                    red.append(f"pin {name}: not an explicit integer on {side}: {v!r}")
    def val(pins, n):
        p = pins.get(n)
        return p.get("value", ("ABSENT-ON", id(pins))) if type(p) is dict else ("ABSENT-ON", id(pins))
    # an absent seed or probe is never "equal" to the other side's absence (it is RED above, and unequal here)
    seeds_equal = val(pa, "seed.PYTHONHASHSEED") == val(pb, "seed.PYTHONHASHSEED")
    hp_equal = val(pa, "seed.hash_probe") == val(pb, "seed.hash_probe")
    if seeds_equal != hp_equal:
        red.append(f"pin seed.hash_probe: seeds {'equal' if seeds_equal else 'differ'} but the process hash keys "
                   f"{'are equal' if hp_equal else 'differ'} (the seed pin is not what the process ran with)")
    return seeds_equal, hp_equal


def _control_cells(m) -> set:
    cc = m.get("control_cells") if type(m) is dict else None
    return {S.untext(c) for c in cc if type(c) is str} if type(cc) is list else set()


def check_controls(ma: dict, mb: dict, ca: dict, cb: dict, seeds_equal: bool, red: list[str], out) -> dict:
    required = set(P.CONTROL_CELLS)
    ok = True
    for side, m in (("A", ma), ("B", mb)):
        declared = _control_cells(m)
        if declared != required:
            red.append(f"control cells: {side} declares {sorted(declared)}, the policy requires "
                       f"{sorted(required)} (missing {sorted(required - declared)})")
            ok = False
    for cid in sorted(required):
        for side, cells in (("A", ca), ("B", cb)):
            why = executed(cid, cells.get(cid))
            if why:
                red.append(f"control {cid}: {why} on {side}")
                ok = False
            elif ARM_B in cid and S.outcome(cells[cid]) != "executed:value":
                red.append(f"control {cid}: no observed CPython result on {side} ({S.outcome(cells[cid])})")
                ok = False
            elif ARM_B in cid and S.fallbacks(cells[cid]) <= 0:
                red.append(f"control {cid}: did not run on the CPython oracle on {side}")
                ok = False
    ctl = {}
    for cid in sorted(required):
        if cid in ca and cid in cb:
            ctl[cid] = "identical" if ca[cid] == cb[cid] else "differs"
            out(f"CONTROL {cid}: {ctl[cid]}")
    arm_b = [c for c in sorted(required) if ARM_B in c]
    if not ok:
        return {"control": ctl, "caught": "NOT EVALUATED (a control did not execute)", "arm_a": []}
    if seeds_equal:
        bad = [c for c, v in ctl.items() if v != "identical"]
        if bad:
            red.append(f"control: seeds equal but {len(bad)} control cell(s) differ: {bad}")
        caught = "n/a (seeds equal)"
    else:
        if any(ctl[c] == "identical" for c in arm_b):
            red.append("control: seeds differ but the CPython-path arm is identical (control not exercised)")
        caught = "caught" if all(ctl[c] == "differs" for c in arm_b) else "NOT caught"
    return {"control": ctl, "caught": caught, "arm_a": [c for c in sorted(required) if ARM_B not in c]}


def compare(stem_a: str, stem_b: str, out=print) -> dict:
    red: list[str] = []
    valid: dict[str, set] = {}
    ba, ma, ca, da, la, ra = load(stem_a)
    bb, mb, cb, db, lb, rb = load(stem_b)
    for side, body, m, cells, dup, lp, mraw in (("A", ba, ma, ca, da, la, ra), ("B", bb, mb, cb, db, lb, rb)):
        mp = S.manifest_problems(m, mraw) if mraw is not None else []
        red += [f"{side}: {x}" for x in lp + mp[:6]]
        if not cells:
            red.append(f"{side}: the artifact holds no cell (empty record)")
        if type(m) is not dict:
            continue
        if m.get("cells_sha256") != hashlib.sha256(body).hexdigest():
            red.append(f"{side}: cells_sha256 does not match the artifact bytes")
        if m.get("cells") != len(cells):
            red.append(f"{side}: manifest counts {m.get('cells')} cells, the artifact has {len(cells)}")
        if dup:
            red.append(f"{side}: duplicate cell ids {dup[:5]}")
        # every cell, control or not, is a complete observation before anything is credited (d1_schema)
        bad = {cid: p for cid, raw in cells.items() if (p := S.cell_problems(cid, raw))}
        valid[side] = {cid for cid in cells if cid not in bad}
        if bad:
            first = next(iter(sorted(bad)))
            red.append(f"{side}: {len(bad)} cell(s) are incomplete observations, e.g. {first}: {bad[first][:3]}")
        # the manifest's own counts are judged against the cells, never trusted
        census: dict = {}
        for cid in valid[side]:
            k = S.census_key(cells[cid])
            census[k] = census.get(k, 0) + 1
        want = [[S.text(k), census[k]] for k in sorted(census)]
        if not bad and m.get("outcomes") != want:
            red.append(f"{side}: manifest outcomes {m.get('outcomes')!r:.200} differ from the cells' census {census}")
        n_unobs = sum(1 for cid in valid[side] if S.cell_unobservable(cells[cid]))
        if not bad and m.get("unobservable_cells") != n_unobs:
            red.append(f"{side}: manifest counts {m.get('unobservable_cells')} unobservable cell(s), the cells hold {n_unobs}")
    ma, mb = (ma if type(ma) is dict else {}), (mb if type(mb) is dict else {})
    pa, pb = S.pins_of(ma), S.pins_of(mb)
    seeds_equal, _ = check_pins(pa, pb, red, frozenset(S.pin_names(ma)) | frozenset(S.pin_names(mb)))
    # the cells: union-keyed; the control cells are judged by their own rules below
    ctl_ids = set(P.CONTROL_CELLS) | _control_cells(ma) | _control_cells(mb)
    ids = sorted(set(ca) | set(cb))
    n_cmp = n_same = 0
    diffs = []
    for cid in ids:
        if cid in ctl_ids:
            continue
        n_cmp += 1
        if cid not in ca:
            diffs.append((cid, "missing on A"))
        elif cid not in cb:
            diffs.append((cid, "missing on B"))
        elif ca[cid] != cb[cid]:
            diffs.append((cid, "differs: " + ",".join(fields_differing(ca[cid], cb[cid]))))
        else:
            n_same += 1
    for side, cells in (("A", ca), ("B", cb)):
        # a non-control cell that ran on the CPython oracle is not an engine observation (the runner observes
        # fallback="raise"; a fallback there means the authority was bypassed)
        fell = [cid for cid in sorted(valid.get(side, ())) if cid not in ctl_ids and S.fallbacks(cells[cid])]
        if fell:
            red.append(f"{side}: {len(fell)} non-control cell(s) ran on the CPython oracle: {fell[:5]}")
        # a value the writer could not read exactly makes the cell's bytes a lower bound of what differs
        lossy = [cid for cid in sorted(valid.get(side, ())) if S.cell_unobservable(cells[cid])]
        if lossy:
            red.append(f"{side}: {len(lossy)} cell(s) hold values the writer cannot observe exactly: {lossy[:5]}")
    for cid, why in diffs:
        out(f"DIFF {cid}: {why}")
    if diffs:
        red.append(f"{len(diffs)} of {n_cmp} cells differ")
    if n_cmp == 0:
        red.append("no cell compared (empty artifact)")
    c = check_controls(ma, mb, ca, cb, seeds_equal, red, out)
    refused = []
    for cid in c["arm_a"]:
        if executed(cid, ca.get(cid)) is None and S.outcome(ca[cid]) == "executed:raise":
            if S.raise_type(ca[cid]) == "pythscribe.decorators.WasmEngineRefusal":
                refused.append(cid)
    result = {"verdict": "RED" if red else "IDENTICAL", "compared": n_cmp, "identical": n_same,
              "differing": len(diffs), "seeds_equal": seeds_equal, "control_arm_b": c["caught"],
              "control_engine_refused": len(refused), "control_engine_arms": len(c["arm_a"]), "red": red,
              "control": c["control"]}
    for r in red:
        out(f"RED {r}")
    out(f"D1COMPARE: {result['verdict']} | non-control cells identical {n_same}/{n_cmp} | control CPython arm "
        f"{c['caught']} | control engine arms refused {len(refused)}/{len(c['arm_a'])} | seeds "
        f"{(pa.get('seed.PYTHONHASHSEED') or {}).get('value')} vs {(pb.get('seed.PYTHONHASHSEED') or {}).get('value')}")
    return result


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    return 0 if compare(argv[0], argv[1])["verdict"] == "IDENTICAL" else 1
