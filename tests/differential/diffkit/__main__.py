"""diffkit: THE shared validation toolkit (PLAN_DIFFKIT.md). Branches add GENERATORS; everything else is here.

  python3.14 tests/differential/diffkit run      (--gen G.py | --corpus) [--pyths P --repo R] [--only RE] [--out F]
      head vs CPython: exit 0 iff every (case, lane) EXECUTED on both sides (its execution marker printed, its
      process clean) and equals CPython or is pinned with exactly its observation (or failed with exactly a
      declared refusal's stage and message)
  python3.14 tests/differential/diffkit sweep    (--gen G.py | --corpus) --main-pyths P --main-repo R
                                                 [--pyths P --repo R] [--only RE] [--intended F] [--expect-unchanged]
                                                 [--out-dir D]
      main vs head vs CPython: writes main.json / head.json, then `compare`s them
  python3.14 tests/differential/diffkit compare  MAIN.json HEAD.json [--intended F] [--expect-unchanged]
      keyed on the UNION of (id, lane); MISSING / REGRESSION / ORACLE-DIFFERS / an empty union are RED
  python3.14 tests/differential/diffkit commit   --gen G.py --name NAME     generated rows -> corpus.d/NAME.json
  python3.14 tests/differential/diffkit coverage --gen G.py --targets T.json [--lanes compile,run] [--pyths --repo]
      exit 1 first if ANY row is red / not executed / an oracle error (coverage over such rows proves nothing),
      then exit 1 on any target not whole-function covered
  python3.14 tests/differential/diffkit mutants  --gen G.py --mutants M.json [--pyths --repo] [--out F]
  python3.14 tests/differential/diffkit perf     SAMPLES.json [--advisory]
Every command that runs a build takes `--pyths-launcher ARG` (repeatable; `sweep` also `--main-pyths-launcher`): the
argv that executes a `pyths` the host cannot run by itself. Without it a native binary runs directly, a `.js`
launcher (the npm package's `bin/pyths.js`) through Node, an npm shim (`.cmd` / `.bat` / `.ps1`) as the `bin/pyths.js`
beside it, and a `#!` script through the interpreter its #! line names.
Every RED path exits 1; a usage error exits 2.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core as C  # noqa: E402


_select = C.select_cases  # the case selection and the build resolution live in core (one authority)
_build = C.make_build


def _lane_counts(cases):
    out = {}
    for c in cases:
        for l in c.lanes:
            out[l] = out.get(l, 0) + 1
    return out


def cmd_run(args) -> int:
    source, cases = _select(args)
    head = _build(args.build_name, args.pyths, args.repo, args.pyths_launcher)
    print(f"[diffkit] {source}: {len(cases)} cases (unique ids), {len(C.groups_of(cases))} programs per lane; "
          f"lanes {_lane_counts(cases)}; build {head.name} = {head.pyths}")
    with tempfile.TemporaryDirectory(prefix="diffkit_") as td:
        want, got = C.run_cases(cases, [head], Path(td), jobs=args.jobs)
    if args.out:
        C.write_results(Path(args.out), C.results_doc(C.with_stdout(cases), head, want, got, source))
    red, n = C.gate_head(C.with_stdout(cases), want, got, head.name)
    # R2-M1: the executed count comes from the markers (the generated cases only, not the #stdout records), never
    # from the lanes a case names
    executed = C.executed_lanes(C.gate_head(cases, want, got, head.name)[1])
    print(f"[diffkit] {source} vs CPython: executed {executed} case-lanes (of {sum(len(c.lanes) for c in cases)} "
          f"named); " + ", ".join(f"{k}={v}" for k, v in n.items()))
    for c, lane, w, h, why in red[: args.show]:
        print(f"  RED [{c.id}] [{lane}] {why}\n      label   {c.label[:200]}\n      cpython {C.show(w)}\n      {lane:7s} {C.show(h)}")
    if len(red) > args.show:
        print(f"  ... {len(red) - args.show} more RED rows")
    if executed == 0:
        print("[diffkit] RED: zero case-lanes executed")
        return 1
    return 1 if red else 0


def cmd_sweep(args) -> int:
    source, cases = _select(args)
    head = _build("head", args.pyths, args.repo, args.pyths_launcher)
    main = _build("main", args.main_pyths, args.main_repo, args.main_pyths_launcher)
    print(f"[diffkit sweep] {source}: {len(cases)} cases, lanes {_lane_counts(cases)}; main {main.pyths}; head {head.pyths}")
    out_dir = Path(args.out_dir or tempfile.mkdtemp(prefix="diffkit_sweep_"))
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="diffkit_") as td:
        want, got = C.run_cases(cases, [main, head], Path(td), jobs=args.jobs)
    for b in (main, head):
        C.write_results(out_dir / f"{b.name}.json", C.results_doc(C.with_stdout(cases), b, want, got, source))
    print(f"[diffkit sweep] wrote {out_dir / 'main.json'} and {out_dir / 'head.json'}")
    return _compare(out_dir / "main.json", out_dir / "head.json", args)


def _compare(main_p, head_p, args) -> int:
    main, head = C.load_results(main_p), C.load_results(head_p)
    rows, counts = C.compare_results(main, head, C.load_intended(args.intended))
    lanes = sorted({k[1] for k, *_ in rows})
    changed = sum(counts[k] for k in C.CHANGED_KINDS)
    print(f"[diffkit compare] keys={len(rows)} (union of main {len(main)} and head {len(head)}); lanes {lanes}; "
          + ", ".join(f"{k}={v}" for k, v in counts.items()) + f"; changed {changed}")
    for lane in lanes:
        print(f"[diffkit compare]   lane {lane}: " + ", ".join(
            f"{k}={sum(1 for (kk, kind, *_r) in rows if kk[1] == lane and kind == k)}" for k in C.KINDS))
    shown = 0
    for k, kind, w, m, h, label in rows:
        if kind in ("same-ok", "PRE-EXISTING"):
            continue
        if shown < args.show:
            print(f"  {kind} [{k[0]}] [{k[1]}] {label[:160]}\n      cpython {C.show(w)}\n      main    {C.show(m)}\n      head    {C.show(h)}")
            if kind == "REGRESSION":
                for path in C.lost_observations(w, m, h)[:8]:
                    print(f"      LOST at {'/'.join(map(str, path))}: cpython and main {json.dumps(C.leaf_at(w, path))[:160]}"
                          f" | head {json.dumps(C.leaf_at(h, path))[:160]}")
        shown += 1
    why = C.compare_verdict(counts, len(rows), args.expect_unchanged)
    print("[diffkit compare] " + ("GREEN" if not why else "RED: " + "; ".join(why)))
    return 1 if why else 0


def cmd_compare(args) -> int:
    return _compare(args.main, args.head, args)


def cmd_commit(args) -> int:
    import commit as M
    return M.main(args)


def cmd_coverage(args) -> int:
    import coverage_gate as M
    return M.main(args, _select, _build)


def cmd_mutants(args) -> int:
    import mutants as M
    return M.main(args, _select, _build)


def cmd_perf(args) -> int:
    import perf as M
    return M.main(args)


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="diffkit", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def sel(p, lanes=True):
        p.add_argument("--gen")
        p.add_argument("--corpus", action="store_true")
        p.add_argument("--only")
        if lanes:
            p.add_argument("--lanes")
        p.add_argument("--jobs", type=int, default=C.JOBS)
        p.add_argument("--show", type=int, default=40)

    def head(p, prefix=""):
        p.add_argument(f"--{prefix}pyths", required=bool(prefix))
        p.add_argument(f"--{prefix}pyths-launcher", action="append", metavar="ARG",
                       help="an argv element that executes the build's pyths (repeatable, in order; e.g. `node` for "
                            "the npm launcher `bin/pyths.js`); default: run it as the host runs that file")
        if not prefix:
            p.add_argument("--repo", default=str(C.REPO))

    p = sub.add_parser("run")
    sel(p)
    head(p)
    p.add_argument("--build-name", default="head")
    p.add_argument("--out")
    p.set_defaults(fn=cmd_run)

    p = sub.add_parser("sweep")
    sel(p)
    head(p)
    head(p, "main-")
    p.add_argument("--main-repo", required=True)
    p.add_argument("--out-dir")
    p.add_argument("--intended")
    p.add_argument("--expect-unchanged", action="store_true")
    p.set_defaults(fn=cmd_sweep)

    p = sub.add_parser("compare")
    p.add_argument("main")
    p.add_argument("head")
    p.add_argument("--intended")
    p.add_argument("--expect-unchanged", action="store_true")
    p.add_argument("--show", type=int, default=40)
    p.set_defaults(fn=cmd_compare)

    p = sub.add_parser("commit")
    p.add_argument("--gen", required=True)
    p.add_argument("--name", required=True)
    p.set_defaults(fn=cmd_commit, corpus=False, only=None, lanes=None)

    p = sub.add_parser("coverage")
    sel(p)
    head(p)
    p.add_argument("--targets", required=True)
    p.add_argument("--out")
    p.set_defaults(fn=cmd_coverage)

    p = sub.add_parser("mutants")
    sel(p)
    head(p)
    p.add_argument("--mutants", required=True)
    p.add_argument("--out")
    p.set_defaults(fn=cmd_mutants)

    p = sub.add_parser("perf")
    p.add_argument("samples")
    p.add_argument("--advisory", action="store_true", help="print the RED rows and exit 0 (a bad sample still fails)")
    p.set_defaults(fn=cmd_perf)
    return ap


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
