#!/usr/bin/env python3
"""replay — re-run the prod_exec EVIDENCE stage over an existing, READ-ONLY reach-run scratch dir (dev aid; the
P1/P2 acceptance evidence of the stable-keys fix). No compile, no node, no ratchet write: it reads
`<scratch>/results.json` + `<scratch>/prof/**.profdata`, writes only under `--work`, and prints

  * the LEGACY-key ratchet against `--baseline` as is (the numbers the old code printed: REGRESSION/STALE/GONE),
  * `--report OUT`: a prod_exec-format report (stable + legacy key per unit), the input of
    `migrate_keys.py --dry-run`, which then shows the stable-key ratchet after the one-time migration,
  * `--per-tag M1,M2|all`: the OLD per-tag path (one export per selected profile) for those modules next to the
    merged fast path, and the units on which they differ (P2).

    python tools/prod_exec/replay.py --scratch DIR --pyths PE.exe --source-root SRC --filter-root BUILT_AT \\
        --work DIR [--baseline B.json] [--report OUT.json] [--per-tag all] [--jobs 4]

`--source-root`: the emitter sources at the commit the profiles were made at (`git archive <commit>`);
`--filter-root`: the checkout the instrumented binary was built in (its coverage mapping's paths).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "tests" / "differential" / "wasm_net"))
import regions as R  # noqa: E402
import prod_exec as PE  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scratch", required=True)
    ap.add_argument("--pyths", required=True)
    ap.add_argument("--source-root", required=True)
    ap.add_argument("--filter-root", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--baseline", default=str(PE.BASELINE))
    ap.add_argument("--report")
    ap.add_argument("--per-tag")
    ap.add_argument("--jobs", type=int, default=4)
    a = ap.parse_args()
    scratch, work = Path(a.scratch), Path(a.work)
    # `--work` is deleted and re-created (`prod_exec.analyse`): it must not overlap ANY input, in either direction
    # (an ancestor `--work` would delete the read-only profiles before they are merged)
    PE.check_work_dir(work, [scratch, Path(a.source_root), Path(a.pyths), Path(a.baseline)],
                      ancestors=[Path(a.filter_root)])
    R.FILTER_ROOT = Path(a.filter_root)
    saved = scratch / "results.json"
    names = set(json.loads(saved.read_text(encoding="utf-8")))
    known = PE.wasm_net.corpus(None) + PE.engine_modules(None) + [PE.control_module()]
    mods = [m for m in known if m.name in names]
    if len(mods) != len(names):
        print(f"[replay] note: {sorted(names - {m.name for m in mods})} have no corpus module here (skipped)")
    results = PE.load_results(saved, mods)
    t0 = time.monotonic()
    an = PE.analyse(results, scratch / "prof", work, a.pyths, source_root=Path(a.source_root), protect=[scratch])
    dt_s = time.monotonic() - t0
    units, evidenced = an["units"], an["evidenced"]
    unev = {k for k in units if k not in evidenced}
    tiers: dict[str, int] = {}
    for t in evidenced.values():
        tiers[t] = tiers.get(t, 0) + 1
    print(f"[replay] evidence stage {dt_s:.1f}s {an['timing']}; {len(results)} modules; channel B profiles {an['b_sizes']}; "
          f"stable-name collisions {len(an['table'].collisions)}")
    print(f"[replay] units {len(units)}; evidenced {len(evidenced)} {dict(sorted(tiers.items()))}; UNEVIDENCED {len(unev)}")
    print(f"[replay] control (channel-B exclusion): {an['control'] or 'GREEN'}")
    print(f"[replay] EXCLUDED_FNS reachability: {an['exclusion'] or 'GREEN'}")
    base = json.loads(Path(a.baseline).read_text(encoding="utf-8"))
    pinned = set(base["unevidenced"])
    lu = {units[k]["legacy"] for k in units}
    lunev = {units[k]["legacy"] for k in unev}
    print(f"[replay] LEGACY keys vs the baseline as is: REGRESSION {len(lunev - pinned)} STALE "
          f"{len((pinned & lu) - lunev)} GONE {len(pinned - lu)} (pinned {len(pinned)})")
    if a.report:
        Path(a.report).write_text(json.dumps({
            "key_scheme": PE.KEY_SCHEME, "replay_of": str(scratch),
            # the sources the units' spans and text hashes refer to (`migrate_keys.py` re-reads them)
            "source_root": str(Path(a.source_root).resolve()),
            "units": {k: {**u, "evidence": evidenced.get(k)} for k, u in units.items()},
        }), encoding="utf-8")
        print(f"[replay] report -> {a.report}")
    if a.per_tag:
        sel = results if a.per_tag == "all" else [r for r in results if r.mod.name in set(a.per_tag.split(","))]
        fn_sel, mod_sel, _ = PE.b_selection(sel, scratch / "prof")
        span_index = an["span_index"]
        t1 = time.monotonic()
        per = R.per_profile_union(a.pyths, fn_sel + mod_sel, span_index, jobs=a.jobs,
                                  progress=lambda i, n: print(f"[replay] per-tag {i}/{n} "
                                                              f"({time.monotonic() - t1:.0f}s)", flush=True))
        t_per = time.monotonic() - t1
        union = set(per)
        t2 = time.monotonic()
        b_m, _ = PE.channel_b(sel, scratch / "prof", work / "pertag", a.pyths, span_index, label="pt")
        t_m = time.monotonic() - t2
        merged = set(b_m)
        a_ev = {k for k, t in evidenced.items() if t.startswith("A")}
        union = {k for k in union if k in units}
        only_per, only_merged = sorted(union - merged - a_ev), sorted(merged - union - a_ev)
        print(f"[replay] --per-tag over {len(sel)} module(s), {len(fn_sel) + len(mod_sel)} profiles: per-tag {t_per:.0f}s, "
              f"merged {t_m:.1f}s; B units per-tag {len(union)} merged {len(merged)}; only-per-tag {len(only_per)} "
              f"only-merged {len(only_merged)}")
        out = work / "per_tag_diff.json"
        out.write_text(json.dumps({"only_per_tag": only_per, "only_merged": only_merged,
                                   "only_per_tag_units": {k: {**units.get(k, {}), "first_profile": per.get(k)}
                                                          for k in only_per}}, indent=1), encoding="utf-8")
        print(f"[replay] diff -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
