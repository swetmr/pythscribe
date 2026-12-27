#!/usr/bin/env python3
"""The A.4 VERSION-INTERSECTION runner (spec 22-10-26-lib-a4-string-subset, plan A4-0 task 0.2; gate V-A4-9).

    python tests/pythscribe/strings/a4_version_runner.py [--mutant version-specific-admitted] [--json FILE]

R-A4-60 / D-A6: an admitted form behaves identically on CPython 3.10, 3.11, 3.12, 3.13 and 3.14.7 (results and
exception TYPES; message texts are U-1.5's), or it is refused. Every ADMITTED witness of the A4-0 harness corpus
(the generated op calls of section 6.2's A.4 rows + the V-A4-6/8/10 SPOTs; binder refusals and MU3 arms are not
admitted, so they are skipped) plus the V-A4-11 scalar slot kernels is executed under EACH minor that
scripts/provision_oracles.py provisions (PYTHSCRIBE_ORACLE_ROOT; without a root, an interpreter at the EXACT pinned
patch found by the launcher), and every outcome must equal 3.14.7's.

A minor that is not provisioned here is a NAMED PENDING entry (never installed by this runner, never a silent skip):
the verdict is PENDING, not GREEN, and the pytest gate turns it into a failure under PYTHSCRIBE_REQUIRE_ORACLE=1 (the
pip gate provisions every minor).

Mutant `version-specific-admitted` (V-A4-9's paired control): admits `str.replace(..., count=...)` as a keyword
(3.13+) and the format `z` option (3.11+); RED on the 3.12 leg (TypeError) and the 3.10 leg (ValueError).
`--allow-unpinned-minor` (the SELFTEST of the mutant only, never the gate): when a pinned older minor is absent, an
installed interpreter of that minor at ANOTHER patch may run the mutant's legs, labelled UNPINNED in the verdict;
the forms the mutant plants differ by MINOR, not by patch.
Exit: 0 GREEN, 1 RED, 2 PENDING (a named minor or prerequisite missing).
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import _a4gen as G  # noqa: E402
import _a4legs as L  # noqa: E402
import a4_harness as H  # noqa: E402

MINORS = ("3.10", "3.11", "3.12", "3.13", "3.14")
REFERENCE = "3.14"
MUTANTS = ("version-specific-admitted",)


def _slot_spots():
    """V-A4-11's scalar slot kernels (spine V-A2-5b's structural twins) on the four slot kinds a scalar call can
    observe: a value, '', nan (float), None. pd.NA needs pandas, which the older pinned minors do not carry: it is
    the engine leg's (A4-E)."""
    n_s = ("if not s:", "    return -2", "try:", "    return len(s.strip(' '))", "except AttributeError:",
           "    return -1")
    u = ("return str(s or 'x')",)
    u2 = ("v = s or 'x'", "w = v", "return str(w)")
    out = []
    for name, body, ret in (("n_s", n_s, "int"), ("u", u, "str"), ("u2", u2, "str")):
        for tag, val in (("val", "ab "), ("empty", ""), ("nan", float("nan")), ("none", None)):
            out.append(G.Spot(f"v11_{name}_{tag}", "V-A4-11", "other", "engine_slot", (("s", "str"),), ret, body,
                              (val,)))
    return out


def _mutant_spots():
    return [G.Spot("vsa_replace_count_kw", "V-A4-9", "build", "replace", (("s", "str"),), "str",
                   ("return s.replace('a', 'b', count=1)",), ("aa",)),
            G.Spot("vsa_format_z", "V-A4-9", "convert", "format_spec", (("x", "float"),), "str",
                   ("return f'{x:z.1f}'",), (-0.0,))]


def witnesses(mutant: str | None = None):
    c = G.build()
    rows = [r for r in c.rows if r.admitted]
    extra = _slot_spots() + (_mutant_spots() if mutant == "version-specific-admitted" else [])
    for sp in extra:
        c.kernels[sp.sid] = sp
        rows.append(G.Row(sp.sid, sp.sid, sp.family, sp.lowering, sp.args, True, spot=sp,
                          strs=tuple(x for x in sp.args if isinstance(x, str))))
    return c, rows


def unpinned_command(minor: str):
    for c in (["py", f"-{minor}"], [shutil.which(f"python{minor}") or ""]):
        if c[0] and shutil.which(c[0]):
            v = L.probe_version(c)
            if v and v.startswith(minor + "."):
                return c, v
    return None, None


def run(mutant: str | None = None, allow_unpinned: bool = False, work: Path | None = None) -> H.Verdict:
    if mutant is not None and mutant not in MUTANTS:
        raise ValueError(mutant)
    v = H.Verdict()
    corpus, rows = witnesses(mutant)
    v.stats["witness_rows"] = len(rows)
    cmds = {}
    for m in MINORS:
        cmd, why = L.minor_command(m)
        if cmd is None and allow_unpinned and m != REFERENCE:
            cmd, ver = unpinned_command(m)
            if cmd is not None:
                v.stats.setdefault("unpinned", {})[m] = f"{' '.join(cmd)} = {ver} (UNPINNED, selftest only)"
        if cmd is None:
            v.pending.append(f"CPython {m}: {why}")
            continue
        cmds[m] = cmd
    if REFERENCE not in cmds:
        return v
    own = work is None
    work = Path(tempfile.mkdtemp(prefix="a4v_")) if own else Path(work)
    try:
        outs = {m: L.run_cpython(cmd, corpus, rows, work / m.replace(".", "_"), tag=f"py{m}")
                for m, cmd in cmds.items()}
    finally:
        if own:
            shutil.rmtree(work, ignore_errors=True)
    ref = outs[REFERENCE]
    per = {}
    for m, o in outs.items():
        if len(o) != len(rows):
            v.problems.append(f"INTEGRITY: {len(rows)} witnesses loaded, {len(o)} run on CPython {m}")
            continue
        harness = [r.rid for r, x in zip(rows, o) if x[0] == "harness"]
        if harness:
            v.problems.append(f"INTEGRITY: CPython {m} could not run {len(harness)} witnesses (first {harness[0]})")
            continue
        if m == REFERENCE:
            per[m] = "reference"
            continue
        diff = [(r, a, b) for r, a, b in zip(rows, ref, o) if not H.same(a, b)]
        per[m] = f"{len(rows) - len(diff)}/{len(rows)} identical"
        for r, a, b in diff[:20]:
            v.problems.append(f"CPython {m} != {REFERENCE} on {r.rid} [{r.family}/{r.lowering}]: "
                              f"{REFERENCE}={H._short(a, 160)} {m}={H._short(b, 160)} -- a version-specific form "
                              f"must be refused (R-A4-60)")
        if len(diff) > 20:
            v.problems.append(f"CPython {m}: {len(diff) - 20} more version-specific rows")
    v.stats["minors"] = per
    return v


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--mutant", choices=MUTANTS)
    ap.add_argument("--allow-unpinned-minor", action="store_true")
    ap.add_argument("--json", type=Path)
    a = ap.parse_args(argv)
    v = run(a.mutant, a.allow_unpinned_minor)
    if a.json:
        a.json.write_text(json.dumps(v.as_json(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8",
                          newline="\n")
    for k, val in v.stats.items():
        print(f"[a4-version] {k}: {val}")
    for p in v.pending:
        print(f"[a4-version] PENDING {p}")
    for p in v.problems[:40]:
        print(f"[a4-version] RED {p}")
    print(f"[a4-version] {'GREEN' if v.green else 'RED' if v.problems else 'PENDING'}: {len(v.problems)} problem(s), "
          f"{len(v.pending)} pending minor(s)")
    return 0 if v.green else 1 if v.problems else 2


if __name__ == "__main__":
    sys.exit(main())
