#!/usr/bin/env python3
"""LINC: the verdict of a sweep run (plans/PLAN_LINC.md §2.3 R1, §5.1 "exact or refused"), from DIFFKIT results files
(`diffkit run --gen tests/differential/generators/linc.py --out R.json`; each record carries the RAW observations:
`cpython`, `got` (a value / a raise / the compile failure text / the run-time refusal `("<refused>", message)`) and the
computed `pin`). Nothing here judges a value: equality is DIFFKIT's (`sweep_judge.equal`), re-used.

    py -3.14 tests/linc/verdicts.py R1.json [R2.json ...]            per-axis verdict counts; exit 1 on a third answer
    py -3.14 tests/linc/verdicts.py R*.json --write                  also write admission/linc_verdicts.json (R1's input)
    py -3.14 tests/linc/verdicts.py R*.json --manifest               also require a cell for every manifest row

Verdict of a (case, lane):
  EQUAL          the head observation equals CPython's (an admitted name, a host name, an exact presence answer)
  REFUSED        the head observation is the expected refusal, exactly (its key)
  EXACT          a complement name whose cell equals CPython although a refusal was expected (not a third answer)
  EVICT          an ADMITTED name whose cell is not equal: the name leaves the table (R1)
  THIRD-ANSWER   a complement / presence cell that is neither CPython's answer nor the refusal (RED; "ADMITTED-ONLY")
  NOT-EXECUTED   the lane did not run the cell and no refusal was declared (RED)
"""
from __future__ import annotations

import argparse
import collections
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests" / "differential"))
sys.path.insert(0, str(REPO / "tests"))
from diffkit import core  # noqa: E402

VERDICTS = REPO / "admission" / "linc_verdicts.json"
TABLE = REPO / "admission" / "inclusion.json"
MANIFEST = REPO / "tests" / "linc" / "manifest.json"
# Cells where head RAISES (loud, never a value) and CPython returns, on a name whose eviction would refuse the core
# of the language: recorded by cell id with the backlog entry that owns the port (plans/LINC_V1_status.md lists each).
# A cell where head returns a value can never be listed here (never pin a silent cell).
LOUD_BACKLOG = REPO / "admission" / "linc_loud_backlog.json"
# CORE names of the language: the contract's order for a core silent cell is PORT, never refuse (plan §5.3 item 1), and
# refusing the name would refuse nearly every program. A non-equal call cell of one of these is printed as
# `CORE PORT OWED` on every run and listed in plans/LINC_V1_status.md; it does not evict.
CORE_NO_EVICT = {"B:builtins.type": "`callable(type(f))` / `isinstance(type(f), type)` are False for the type OBJECT "
                                    "of a function (the runtime's `__PyTypeObj` is not callable); port owed in pyType"}
CALL = ("C0", "C1.", "C2.", "C3.", "CT.", "CA.", "PS.", "PB.", "PG.", "PP.type", "PA.", "PX.")  # the call cells of a callable entry (review r1 B3): they gate admission


_LOUD: dict = {}


def _loud() -> dict:
    if not _LOUD and LOUD_BACKLOG.exists():
        _LOUD.update(json.loads(LOUD_BACKLOG.read_text(encoding="utf-8"))["cells"])
    return _LOUD


def call_verdict(r: dict, key: str) -> str:
    """The verdict of one CALL cell (its value is `linc_call`'s raw outcome tuple, compared by DIFFKIT):
      EQUAL        head's outcome is CPython's (the value, the object's type name, or the exception type + message)
      REFUSED      head refused with THIS entry's key (over-refusal of a call or of the result's observation)
      REFUSED      head refused with THIS entry's key or its refused domain (over-refusal of a call / a result observation)
      VAL-SILENT   CPython RETURNS and head returns something else (a silent wrong value / type)
      VAL-LOUD     CPython RETURNS and head raises or refuses with another key
      VAL-HANG     head does not terminate (the program's time limit)
      ERR-SILENT   CPython RAISES and head returns (an out-of-domain call head accepts)
      ERR-DIFFERS  CPython raises and head raises another type / message
    Which of these EVICT the entry is the gate LEVEL (`--gate`, recorded in admission/linc_verdicts.json):
      strict   every non-equal cell (the plan's R1 as written: SILENT, WRONG-EXC, WRONG-MSG, a host error)
      value    VAL-SILENT, VAL-HANG and VAL-LOUD (every cell where CPython returns)
      silent   VAL-SILENT and VAL-HANG (a silent wrong value, a hang)        <- the level this build applies
    `--write` records the entries each level would evict (`levels`), so the owner changes level with one command."""
    w, h = r["cpython"], r["got"]
    if not core.oracle_ok(w):
        return "ORACLE-ERROR"
    # the ARITY refusal (`<key>#arity`, at compile time or at the facade) is the
    # entry's answer ONLY where CPython rejects the call with a TypeError; on a call CPython accepts, or rejects for
    # another reason, the arity record is wrong (ARITY-WRONG: RED, never an accepted over-refusal)
    ak = key + "#arity"
    if ak in (str(h.get("detail", "")) if not core.executed(h) else str(h.get("repr", ""))):
        wr = str(w.get("repr", ""))
        return "REFUSED-ARITY" if wr == "('<raise>',)" or wr.startswith("('<raise>', 'TypeError'") else "ARITY-WRONG"
    if not core.executed(h):
        d = str(h.get("detail", ""))
        if "TIMEOUT" in d:
            return "VAL-HANG"
        # a COMPILE refusal of the call form with this entry's key (`LINC:B:builtins.vars#call`) is its refusal
        return "REFUSED" if (key + ":") in d or (key + "#") in d else "NOT-EXECUTED"
    if core.same(w, h):
        return "EQUAL"
    hr, wr = str(h.get("repr", "")), str(w.get("repr", ""))
    if wr == "('<raise>',)" and hr.startswith(("('<type>'", "('<raise>'")):
        return "EQUAL" if hr == wr else "ERR-SILENT"  # (a CT cell: the C cell of the same call judges the raise)
    returns = not wr.startswith("('<raise>'")
    if hr.startswith("('<refused>'"):
        dom = key.rsplit(".", 1)[0] + ".*#"  # the owner's refused domain (`LINC:A:re.*#bytes`)
        if (key + ":") in hr or (key + "#") in hr or dom in hr:
            return "REFUSED"
        return "VAL-LOUD" if returns else "ERR-DIFFERS"
    if hr.startswith("('<raise>'") and r["id"] in _loud():
        return "KNOWN-LOUD"
    if not returns:
        return "ERR-DIFFERS" if hr.startswith("('<raise>'") else "ERR-SILENT"
    return "VAL-LOUD" if hr.startswith("('<raise>'") else "VAL-SILENT"


GATE_LEVELS = {"strict": ("VAL-SILENT", "VAL-HANG", "VAL-LOUD", "ERR-SILENT", "ERR-DIFFERS"),
               "value": ("VAL-SILENT", "VAL-HANG", "VAL-LOUD"), "silent": ("VAL-SILENT", "VAL-HANG")}


def verdict(r: dict) -> str:
    w, h, pin = r["cpython"], r["got"], r.get("pin")
    if not core.oracle_ok(w):
        return "ORACLE-ERROR"
    if pin and core.is_refusal(pin["obs"]):
        if not core.executed(h):
            return "REFUSED" if core.refusal_matches(pin["obs"], h) else "NOT-EXECUTED"
        return "EXACT" if core.same(w, h) else "THIRD-ANSWER"
    if not core.executed(h):
        return "NOT-EXECUTED"
    if core.same(w, h):
        return "EXACT" if pin else "EQUAL"
    if pin:
        return "REFUSED" if core.same(dict(pin["obs"], proc=pin["obs"].get("proc", core.PROC_OK)), h) else "THIRD-ANSWER"
    # no pin: an admitted name (R1: it leaves the table) or a host name CPython lacks (a third answer)
    return "THIRD-ANSWER" if any(t in r["id"] for t in (":host:", ":stored:", ":sub:", ":sib:")) else "EVICT"


def entry(cid: str) -> tuple[str, str, str, str]:
    parts = cid.split(":")
    if parts[0] in ("A", "T", "B", "K", "M", "D") and len(parts) >= 4:
        owner = parts[1]
        if parts[0] == "T" and owner.startswith("type_"):  # the generator's id spelling of an owner `type:<T>`
            owner = "type:" + owner[5:]
        return parts[0], owner, parts[2], ":".join(parts[3:])
    return "?", "?", cid, ""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("results", nargs="+")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--manifest", action="store_true")
    ap.add_argument("--fresh", action="store_true", help="with --write: do not keep the committed evictions")
    ap.add_argument("--arity-only", action="store_true",
                    help="with --write: record ONLY the arity evidence (`arity_refuse`) of these results in the committed "
                         "verdicts; evictions, levels and the run evidence stay as committed (the bootstrap of the "
                         "refused bounds from a `call` shard alone)")
    ap.add_argument("--show", type=int, default=25)
    ap.add_argument("--green-ids", default=None, metavar="OUT.json",
                    help="write the ids whose every lane in the results is CPython's answer or the pinned refusal "
                         "(the clean baseline of the mutant / coverage runs: LINC_ONLY_IDS)")
    ap.add_argument("--gate", choices=sorted(GATE_LEVELS), default="silent",
                    help="which non-equal CALL cells evict their entry (see call_verdict)")
    ap.add_argument("--evidence", default=None, help="JSON object recorded as the run's evidence (gen_linc --hashes)")
    a = ap.parse_args(argv)
    if a.green_ids:
        ok, bad = set(), set()
        for path in a.results:
            for (cid, lane), r in core.load_results(path).items():
                base = cid[: -len(core.STDOUT_SUFFIX)] if cid.endswith(core.STDOUT_SUFFIX) else cid
                pid = entry(base)[3]
                if cid.endswith(core.STDOUT_SUFFIX):
                    good = core.same(r["cpython"], r["got"]) or bool(r.get("pin"))
                elif pid.startswith(CALL):
                    # (a call cell is green when it equals CPython, or when it is PINNED to a refusal and head gives
                    # exactly that refusal: the pinned observations of a factory's result object, lincint)
                    good = (core.oracle_ok(r["cpython"]) and core.executed(r["got"])
                            and (core.same(r["cpython"], r["got"]) or (bool(r.get("pin")) and verdict(r) == "REFUSED")))
                else:
                    good = verdict(r) in ("EQUAL", "REFUSED")
                (ok if good else bad).add(base)
        ids = sorted(ok - bad)
        Path(a.green_ids).write_text(json.dumps(ids, indent=0) + "\n", encoding="utf-8", newline="\n")
        print(f"[linc] wrote {a.green_ids}: {len(ids)} green ids of {len(ok | bad)}")
        return 0
    counts = collections.Counter()
    by_axis = collections.defaultdict(collections.Counter)
    evict, third, notex, reported = {}, [], [], collections.defaultdict(collections.Counter)
    seen = set()
    callvals = collections.defaultdict(collections.Counter)
    hostsilent = collections.defaultdict(set)
    pmbad = collections.defaultdict(set)
    core_owed = {}
    arity_left = collections.Counter()
    arity_cells = collections.Counter()
    arity_refuse = {}
    arity_refuse_dyn = {}
    oracle_ar = json.loads(TABLE.read_text(encoding="utf-8")).get("arity_oracle", {})

    def arity_side(k, pid):
        """`lo` / `hi` when the call cell `pid` of entry `k` has an argument count outside CPython's bounds; with the
        prefix `dyn:` when the cell reaches the callable as a VALUE or through a `*` operand (decided at the facade),
        without it for a STATIC call (decided at compile time)."""
        rec = oracle_ar.get(k)
        if rec is None:
            return None
        if pid.startswith(("CA.dyn.", "CA.star.")):
            return ("dyn:" + pid.rsplit(".", 1)[1]) if pid.endswith((".lo", ".hi")) else None
        if pid.startswith("CA."):
            return pid.rsplit(".", 1)[1] if pid.endswith((".lo", ".hi")) else None
        n = 0 if pid in ("C0", "CT.0") else 1 if pid.startswith(("C1.", "CT.")) else 2 if pid.startswith("C2.") \
            else 3 if pid.startswith("C3.") else None
        if n is None:
            return None
        return "lo" if n < rec[0] else "hi" if rec[1] is not None and n > rec[1] else None
    n = 0
    for path in a.results:
        for (cid, lane), r in core.load_results(path).items():
            if cid.endswith(core.STDOUT_SUFFIX):
                continue
            n += 1
            v = verdict(r)
            axis, owner, name, pid = entry(cid)
            seen.add((axis, owner, name))
            if pid == "PM":
                # the method CALL of a complement name on an untyped receiver: the same inline call form as HC (the
                # open contract question): REFUSED / EXACT are the contract's answers, anything else is reported
                pv = v if v in ("REFUSED", "EXACT", "EQUAL") else ("CRASH (not executed)" if v == "NOT-EXECUTED" else "THIRD-ANSWER")
                by_axis["T (method call on an untyped receiver, reported)"][pv] += 1
                if pv not in ("REFUSED", "EXACT", "EQUAL"):
                    pmbad[owner].add(name)
                continue
            if pid.startswith("HC"):
                # the MEASUREMENT of the untyped inline call (an open contract question): reported, never gating
                hr = str(r["got"].get("repr", ""))
                # a host-only name is refused at COMPILE time with `LINC:T:-.<name>#host`
                hk = f"LINC:T:-.{name}#host"
                hv = ("REFUSED (compile, host-only name)" if not core.executed(r["got"]) and hk in str(r["got"].get("detail", ""))
                      else "EQUAL" if v in ("EQUAL", "EXACT") else "SILENT (head returns)" if hr.startswith("('<returned>'")
                      else "REFUSED" if hr.startswith("('<refused>'") else "OTHER")
                by_axis["T (untyped inline call, reported)"][hv] += 1
                if hv.startswith("SILENT"):
                    hostsilent[owner].add(name)
                continue
            if pid.startswith(CALL):
                k = f"{axis}:{owner}.{name}"
                v = call_verdict(r, f"LINC:{axis}:{owner}.{name}")
                reported[k][v] += 1
                side = arity_side(k, pid)
                if side is not None:
                    # an out-of-range COUNT (the oracle's bounds): the arity class. A silent one is the evidence that
                    # refuses the side (`--write`: `arity_refuse`); a loud one keeps the runtime's own raise
                    arity_cells[v] += 1
                    # ... and so is a refusal with ANOTHER entry's key (`vars(x, y)` refused for the `__dict__` read
                    # of `x`): the count was never decided, CPython's TypeError is not this answer
                    foreign = (v == "NOT-EXECUTED" and "error: LINC:" in str(r["got"].get("detail", ""))) or \
                        (v == "ERR-DIFFERS" and str(r["got"].get("repr", "")).startswith("('<refused>', 'LINC:"))
                    if v == "ERR-SILENT" or foreign:
                        (arity_refuse_dyn if side.startswith("dyn:") else arity_refuse).setdefault(k, set()).add(side[-2:])
                        arity_left[k] += 1
                if str(r["cpython"].get("repr", "")).startswith(("('<value", "('<object", "('<iterable>'", "('<type>'")):
                    callvals[k]["EQUAL" if v == "EQUAL" else "other"] += 1
                else:
                    callvals[k]["raise"] += 1
                by_axis[axis + " (call cells)"][v] += 1
                if v in GATE_LEVELS[a.gate]:
                    if k in CORE_NO_EVICT:
                        core_owed.setdefault(k, f"{v} {cid} [{lane}]")
                    else:
                        evict.setdefault(k + ("#call" if axis == "B" else ""), f"{v} {cid} [{lane}]")
                elif v in ("NOT-EXECUTED", "ORACLE-ERROR", "ARITY-WRONG"):
                    notex.append((cid, lane, r))
                continue
            counts[v] += 1
            by_axis[axis][v] += 1
            if v == "EVICT":
                evict.setdefault(f"{axis}:{owner}.{name}", f"{cid} [{lane}]")
            elif v == "THIRD-ANSWER":
                third.append((cid, lane, r))
            elif v in ("NOT-EXECUTED", "ORACLE-ERROR"):
                notex.append((cid, lane, r))
    print(f"[linc] {n} case-lanes over {len(a.results)} results file(s)")
    for ax in sorted(by_axis):
        print(f"[linc]   axis {ax}: " + ", ".join(f"{k}={v}" for k, v in sorted(by_axis[ax].items())))
    print("[linc] totals: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    print(f"[linc] evictions (admitted names with a non-equal cell): {len(evict)}")
    for k, why in sorted(evict.items())[: a.show]:
        print(f"[linc]   EVICT {k}  ({why})")
    for cid, lane, r in third[: a.show]:
        print(f"[linc]   THIRD-ANSWER {cid} [{lane}]: cpython={core.show(r['cpython'])[:120]} got={core.show(r['got'])[:160]}")
    for cid, lane, r in notex[: a.show]:
        print(f"[linc]   NOT-EXECUTED {cid} [{lane}]: {core.show(r['got'])[:200]}")
    if reported:
        # review r1 B3: an entry with no EQUAL returning call cell is off the table
        nocell = sorted(k for k, c in callvals.items() if not c["EQUAL"] and c["other"])
        # the catalogue gives CPython no returning call of these entries (they need an argument recipe: a class, a
        # five-argument exception): a GAP of the sweep, listed, never an admission by default and never an eviction
        gap = sorted(k for k, c in callvals.items() if not c["EQUAL"] and not c["other"])
        if gap:
            print(f"[linc]   NO CPYTHON-RETURNING CELL in the catalogue ({len(gap)} entries, B3 gap): " + " ".join(gap))
        for k in nocell:
            evict.setdefault(k + ("#call" if k.startswith("B:") else ""),
                             "no call cell where CPython returns and head is EQUAL (review r1 B3)")
        def hit(kinds):
            return sum(1 for c in reported.values() if any(c[k] for k in kinds))
        print(f"[linc] callable entries with call cells: {len(reported)}; with no EQUAL returning cell (off the "
              f"table at every level): {len(nocell)}")
        for lvl in ("strict", "value", "silent"):
            print(f"[linc]   gate level `{lvl}`{' (APPLIED)' if lvl == a.gate else ''}: {hit(GATE_LEVELS[lvl])} entries "
                  f"have an evicting cell")
        print("[linc]   cells: " + ", ".join(f"{k}={sum(c[k] for c in reported.values())}" for k in
                                             ("EQUAL", "REFUSED", "REFUSED-ARITY", "ARITY-WRONG", "VAL-SILENT", "VAL-HANG",
                                              "VAL-LOUD", "ERR-SILENT", "ERR-DIFFERS", "KNOWN-LOUD")))
        # the arity class that is NOT refused: the dynamic cells (`CA.*`: an escaped value, a `*args` call) of an entry
        # with an arity record where head still answers (a class export, a builtin name's function object)
        left = sorted(k for k, c in arity_left.items() if c)
        print("[linc]   the arity class (a count outside CPython's bounds): "
              + ", ".join(f"{k}={v}" for k, v in sorted(arity_cells.items())))
        print(f"[linc]   arity class, ERR-SILENT (CPython rejects the count, head accepts): {sum(arity_left.values())} "
              f"cells over {len(left)} entries" + (": " + " ".join(left[:40]) if left else ""))
    for o in sorted(hostsilent):
        print(f"[linc]   untyped inline call, SILENT on `{o}` ({len(hostsilent[o])}): " + " ".join(sorted(hostsilent[o])))
    for k, why in sorted(core_owed.items()):
        print(f"[linc]   CORE PORT OWED (not evicted) {k}: {why}; {CORE_NO_EVICT[k]}")
    for o in sorted(pmbad):
        print(f"[linc]   method call on an untyped receiver, NOT refused on `{o}` ({len(pmbad[o])}): " + " ".join(sorted(pmbad[o])))
    red = bool(third or notex or n == 0)
    if a.manifest:
        rows = json.loads(MANIFEST.read_text(encoding="utf-8"))["rows"]
        missing = [r for r in rows if (r[0], r[1], r[2]) not in seen and r[3] != "js-interop"]
        print(f"[linc] manifest: {len(rows)} rows, {len(missing)} without a cell")
        for r in missing[: a.show]:
            print(f"[linc]   MISSING {r}")
        red = red or bool(missing)
    if a.write:
        # an eviction is permanent until the name's cell is shown equal again: a name already off the table has only
        # refusal cells in this run, so the committed evictions are KEPT and this run's are added (`--fresh` drops them)
        old = {} if a.fresh or not VERDICTS.exists() else json.loads(VERDICTS.read_text(encoding="utf-8")).get("evict", {})
        evict = dict(old, **evict)
        def kept(field, now):
            prev = {} if a.fresh or not VERDICTS.exists() else \
                json.loads(VERDICTS.read_text(encoding="utf-8")).get(field, {})
            return {k: sorted(set(prev.get(k, ())) | now.get(k, set())) for k in sorted(set(prev) | set(now))}
        ar, ard = kept("arity_refuse", arity_refuse), kept("arity_refuse_dyn", arity_refuse_dyn)
        if a.arity_only:
            doc = json.loads(VERDICTS.read_text(encoding="utf-8"))
            doc["arity_refuse"], doc["arity_refuse_dyn"] = ar, ard
            VERDICTS.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
            print(f"[linc] wrote the arity evidence only: static {len(ar)} entries / "
                  f"{sum(len(v) for v in ar.values())} sides, dynamic {len(ard)} entries / "
                  f"{sum(len(v) for v in ard.values())} sides")
            return 0
        doc = {"evict": dict(sorted(evict.items())),
               # the sides of an entry's arity the tiers refuse (kept, like an eviction)
               # (`arity_refuse`: a STATIC call cell is silent, the compile tier's bounds; `arity_refuse_dyn`: an
               # escaped-value / star-call cell is silent, with the static sides the facade's bounds)
               "arity_refuse": ar, "arity_refuse_dyn": ard,
               "run": dict(json.loads(a.evidence) if a.evidence else {}, case_lanes=n, counts=dict(sorted(counts.items()))),
               "gate": a.gate,
               "levels": {lvl: sorted(k for k, c in reported.items() if any(c[x] for x in GATE_LEVELS[lvl]))
                          for lvl in sorted(GATE_LEVELS)},
               "reported": {k: dict(c) for k, c in sorted(reported.items())
                            if any(c[x] for x in ("VAL-SILENT", "VAL-HANG", "VAL-LOUD", "ERR-SILENT", "ERR-DIFFERS"))}}
        VERDICTS.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
        print(f"[linc] wrote {VERDICTS.relative_to(REPO).as_posix()}")
    print("[linc] verdict: " + ("RED (a third answer or a cell that did not execute)" if red else
                                "OK (every cell is CPython's answer or its refusal)"
                                + (f"; {len(evict)} admitted names owe an eviction" if evict else "")))
    return 1 if red else 0


if __name__ == "__main__":
    raise SystemExit(main())
