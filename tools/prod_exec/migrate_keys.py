#!/usr/bin/env python3
"""ONE-TIME migration of a legacy-keyed prod_exec baseline to the STABLE unit keys (`regions.KEY_SCHEME`).

The legacy key was `<demangle fn>|<file>|<text hash>|<ordinal over the whole function>`; the stable key drops the
impl-block index from `<fn>` (`regions.stable_v0`) and makes the ordinal local (`regions.regions_from_export`). The
two cannot be converted by string surgery alone (the local part needs the region's position), so the migration
reads the `--report` of a prod_exec run made with the NEW code: each unit there carries both its stable key and
its `legacy` key. A pinned legacy key is matched with its impl index dropped on BOTH sides (the 2026-10-22 run
re-keyed 6849 units only by `Ms1_` -> `Ms2_`), so a baseline pinned before an impl-index shift still finds its
unit.

IDENTITY, NOT ORDINAL (codex r1 B1). The pinned keys were computed at the BASELINE's revision (`base["head"]`),
the report's at a later one, and a legacy ordinal counts identical text in source order: two identical blocks that
swapped, or one of two deleted, hand the ordinal of one to the other. A match is therefore TRANSFERRED only when the
identity is PROVEN, by one of
  body    the WHOLE lines of the function's region envelope (its first region's line .. its last region's line,
          for a real function the signature line to the closing brace) plus the non-blank line above, each
          whitespace-normalised, occur exactly once, LINE-ALIGNED, in the baseline revision's file: the function's
          text is unchanged, so its regions and their ordinals are the same (assumption: a function's region set
          is a function of its own source text and the toolchain -- `regions.export_json` skips macro expansions --
          and the baseline's `head` is the revision its unit set was computed at);
  unique  the text is the only one of its kind in the function in the report, the pinned ordinal is 0, and the
          text occurs exactly once in the baseline revision's whole file (so it was the only one then, too).
Every other match is AMBIGUOUS: the key is kept, QUARANTINED as `legacy:<key>` (a spelling no unit key has; a bare
legacy `...|0` key can coincide with a stable one) and printed, so the next ratchet reports it GONE (and the real
unit, if unevidenced, REGRESSION) -- loud, never moved onto a unit whose identity is unproven. A pinned key the
report has no unit for is quarantined the same way (a real change: GONE). Refused: a baseline already on the stable scheme,
two pinned keys collapsing onto one unit, a report of a different scheme, a report whose spans do not hash to their
keys at `--report-rev` (the wrong source revision).

    python tools/prod_exec/migrate_keys.py --report R.json [baseline.json] --reason TEXT [--dry-run] [--summary F]
        [--base-rev REV] [--report-rev REV]

`--base-rev` defaults to the baseline's `head` (the run that wrote its unit set); `--report-rev` to the report's
`head` (a prod_exec.py report), else its `source_root` directory (a replay.py report). Sources are read with
`git show REV:<file>`. `--dry-run` writes nothing but the summary; the summary also previews the next ratchet against
the report's evidence (REGRESSION / STALE / GONE), i.e. what the re-pin will show.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))
import regions as R  # noqa: E402

Source = Callable[[str], "str | None"]
LEGACY_NS = "legacy:"  # the prefix of every pinned key the migration did not transfer (never a unit key)


def strip_impl(key: str) -> str:
    """The legacy key with the impl index dropped from its function part (the matching form, both sides)."""
    fn, sep, rest = key.partition("|")
    return R.stable_v0(fn) + sep + rest


def _region_part(key: str) -> str:
    return key.split("|arm:", 1)[0]


def _group(key: str) -> str:
    """`<fn>|<file>|<h>` of a (legacy) key: the identity class an ordinal counts in."""
    return _region_part(key).rsplit("|", 1)[0]


def _count(hay: str, needle: str) -> int:
    """Occurrences of `needle` in `hay`, overlapping ones included (an UPPER bound on the regions with that text)."""
    n, i = 0, hay.find(needle)
    while i >= 0:
        n += 1
        i = hay.find(needle, i + 1)
    return n


def _norm_lines(lines: list[str]) -> list[str]:
    return [R._norm(x) for x in lines if x.strip()]


def _block(lines: list[str], ls: int, le: int) -> str:
    """WHOLE lines ls..le (1-based) plus the nearest non-blank line above, each normalised, blank lines dropped,
    framed by newlines: the function's text with its context, matched only line-aligned (`_line_count`), so a
    function's text found NESTED inside another, longer function of the old revision does not count."""
    k = ls - 2
    while k >= 0 and not lines[k].strip():
        k -= 1
    return "\n" + "\n".join(_norm_lines(lines[max(k, 0):le])) + "\n"


def git_source(rev: str, cwd: Path = ROOT) -> Source:
    cache: dict[str, str | None] = {}

    def read(file: str) -> str | None:
        if file not in cache:
            r = subprocess.run(["git", "show", f"{rev}:{file}"], cwd=str(cwd), capture_output=True)
            cache[file] = r.stdout.decode("utf-8") if r.returncode == 0 else None
        return cache[file]
    return read


def dir_source(root: Path) -> Source:
    def read(file: str) -> str | None:
        p = Path(root) / file
        return p.read_text(encoding="utf-8") if p.exists() else None
    return read


def proofs(units: dict, report_src: Source, base_src: Source, pinned_ords: dict[str, set[int]]) -> dict[str, str | None]:
    """{report region key: 'body' | 'unique' | None}: whether a pinned legacy key matched to that region is an
    IDENTITY (module docstring). Every region's span must hash to its key's text hash at the report's source."""
    lines: dict[str, list[str]] = {}
    old_norm: dict[str, str | None] = {}
    text: dict[str, str] = {}
    envelope: dict[tuple, list] = {}
    group_size: Counter = Counter()
    for k, u in units.items():
        if u["kind"] != "region":
            continue
        f = u["file"]
        if f not in lines:
            src = report_src(f)
            if src is None:
                raise SystemExit(f"[migrate] the report's source has no {f} (wrong --report-rev?)")
            lines[f] = src.split("\n")
        t = R._norm(R._text(lines[f], *u["span"]))
        h = k.split("|")[2]
        if hashlib.sha1(t.encode("utf-8")).hexdigest()[:12] != h:
            raise SystemExit(f"[migrate] region {k} does not hash to its key at the report's source "
                             "(wrong --report-rev / source_root?)")
        text[k] = t
        e = envelope.setdefault((u["fn"], f), list(u["span"]))
        ls, cs, le, ce = u["span"]
        if (ls, cs) < (e[0], e[1]):
            e[0], e[1] = ls, cs
        if (le, ce) > (e[2], e[3]):
            e[2], e[3] = le, ce
        group_size[strip_impl(_group(u["legacy"]))] += 1

    old_lines: dict[str, str | None] = {}

    def old(f: str) -> str | None:
        if f not in old_norm:
            s = base_src(f)
            old_norm[f] = None if s is None else R._norm(s)
            old_lines[f] = None if s is None else "\n" + "\n".join(_norm_lines(s.split("\n"))) + "\n"
        return old_norm[f]

    unchanged = {}
    for (fn, f), e in envelope.items():
        old(f)
        o = old_lines[f]
        # line-aligned: `_block` starts and ends with "\n", so a match starts at a line start and ends at a line end
        unchanged[(fn, f)] = o is not None and _count(o, _block(lines[f], e[0], e[2])) == 1
    out: dict[str, str | None] = {}
    for k, u in units.items():
        if u["kind"] != "region":
            continue
        g = strip_impl(_group(u["legacy"]))
        if unchanged[(u["fn"], u["file"])]:
            out[k] = "body"
        elif group_size[g] == 1 and pinned_ords.get(g, set()) <= {0} and (o := old(u["file"])) is not None \
                and _count(o, text[k]) == 1:
            out[k] = "unique"
        else:
            out[k] = None
    return out


def migrate(base: dict, report: dict, report_src: Source, base_src: Source) -> tuple[dict, dict]:
    if base.get("key_scheme") == R.KEY_SCHEME:
        raise SystemExit(f"[migrate] the baseline is already keyed '{R.KEY_SCHEME}': nothing to migrate")
    if report.get("key_scheme") != R.KEY_SCHEME:
        raise SystemExit(f"[migrate] the report is keyed {report.get('key_scheme')!r}, not '{R.KEY_SCHEME}' "
                         "(make it with the new prod_exec.py --report)")
    units = report["units"]
    by_legacy: dict[str, str] = {}
    collided: set[str] = set()
    for k, u in units.items():
        lk = u.get("legacy")
        if not lk:
            raise SystemExit(f"[migrate] report unit without a legacy key: {k}")
        m = strip_impl(lk)
        if m in by_legacy and by_legacy[m] != k:
            collided.add(m)
        by_legacy[m] = k
    pinned_ords: dict[str, set[int]] = defaultdict(set)
    for key in base["unevidenced"]:
        pinned_ords[strip_impl(_group(key))].add(int(_region_part(key).rsplit("|", 1)[1]))
    proof = proofs(units, report_src, base_src, pinned_ords)
    new: dict[str, dict] = {}
    kinds: Counter = Counter()
    proved: Counter = Counter()
    unmapped: list[str] = []
    ambiguous: list[str] = []
    for key, u in base["unevidenced"].items():
        m = strip_impl(key)
        nk = by_legacy.get(m)
        why = None if nk is None or m in collided else proof.get(_region_part(nk))
        if nk is not None and why:
            fn_changed = key.partition("|")[0] != units[nk]["fn"]
            local_changed = _region_part(key).rsplit("|", 1)[-1] != _region_part(nk).rsplit("|", 1)[-1]
            kinds[("impl" if fn_changed else "") + ("+" if fn_changed and local_changed else "")
                  + ("local" if local_changed else "") or "same"] += 1
            proved[why] += 1
            u = {**u, "fn": units[nk]["fn"]}
        else:
            (unmapped if nk is None else ambiguous).append(key)
            # QUARANTINED in a namespace no stable key can spell: a legacy `<fn>|<file>|<h>|0` IS a valid stable key
            # (a text unique in an impl-free function), so "left as is" could silently land on the very unit whose
            # identity was refused (a deleted twin's survivor). `legacy:` makes it GONE in the next ratchet, always.
            nk = LEGACY_NS + key
        if nk in new:
            raise SystemExit(f"[migrate] two pinned units collapse onto {nk}")
        new[nk] = u
    out = {**base, "key_scheme": R.KEY_SCHEME, "unevidenced": dict(sorted(new.items()))}
    # the preview of the next ratchet against the report's evidence
    unev = {k for k, u in units.items() if not u.get("evidence")}
    pinned = set(new)
    preview = {"regression": len(unev - pinned), "stale": len(pinned & set(units) - unev),
               "gone": len(pinned - set(units)), "unevidenced_now": len(unev)}
    legacy_unev = {strip_impl(u["legacy"]) for k, u in units.items() if not u.get("evidence")}
    legacy_units = {strip_impl(u["legacy"]) for u in units.values()}
    raw_pinned = set(base["unevidenced"])
    legacy_preview = {"regression": len({u["legacy"] for k, u in units.items() if not u.get("evidence")} - raw_pinned),
                      "stale": len({k for k in raw_pinned if k in {u["legacy"] for u in units.values()}}
                                   - {u["legacy"] for u in units.values() if not u.get("evidence")}),
                      "gone": len(raw_pinned - {u["legacy"] for u in units.values()}),
                      "gone_after_impl_strip_only": len({strip_impl(k) for k in raw_pinned} - legacy_units),
                      "regression_after_impl_strip_only": len(legacy_unev - {strip_impl(k) for k in raw_pinned})}
    summary = {"pinned": len(base["unevidenced"]), "renamed": sum(v for k, v in kinds.items() if k != "same"),
               "transferred": sum(proved.values()), "proof_kinds": dict(proved),
               "rename_kinds": dict(kinds), "unmapped_left_as_is": len(unmapped),
               "ambiguous_left_as_is": len(ambiguous), "stable_name_collisions": len(collided),
               "unmapped_sample": unmapped[:10], "ambiguous_keys": sorted(ambiguous),
               "next_ratchet_preview_stable": preview, "same_report_legacy_keys": legacy_preview}
    return out, summary


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path", nargs="?", default=str(ROOT / "tests" / "differential" / "wasm_net" / "prod_exec_baseline.json"))
    ap.add_argument("--report", required=True, help="a prod_exec.py --report made with the stable-key code")
    ap.add_argument("--reason", required=True)
    ap.add_argument("--base-rev", help="the revision the baseline's unit set was computed at (default: its `head`)")
    ap.add_argument("--report-rev", help="the revision of the report's sources (default: its `head` / `source_root`)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--summary", help="also write the summary JSON here")
    a = ap.parse_args()
    p = Path(a.path)
    base = json.loads(p.read_text(encoding="utf-8"))
    report = json.loads(Path(a.report).read_text(encoding="utf-8"))
    base_rev = a.base_rev or base.get("head")
    if not base_rev:
        raise SystemExit("[migrate] the baseline has no `head`: pass --base-rev")
    if a.report_rev or report.get("head"):
        report_src, report_from = git_source(a.report_rev or report["head"]), f"rev {a.report_rev or report['head']}"
    elif report.get("source_root"):
        report_src, report_from = dir_source(Path(report["source_root"])), f"dir {report['source_root']}"
    else:
        raise SystemExit("[migrate] the report has neither `head` nor `source_root`: pass --report-rev")
    print(f"[migrate] baseline revision {base_rev}; report sources: {report_from}")
    out, summary = migrate(base, report, report_src, git_source(base_rev))
    summary["base_rev"], summary["report_sources"] = base_rev, report_from
    for k in summary["ambiguous_keys"]:
        print(f"[migrate] AMBIGUOUS (identity unproven; kept as {LEGACY_NS}<key> -> the next ratchet reports it GONE): {k}")
    text = json.dumps(summary, indent=1)
    print(text)
    if a.summary:
        Path(a.summary).write_text(text + "\n", encoding="utf-8", newline="\n")
    if a.dry_run:
        print("[migrate] --dry-run: baseline NOT written")
        return 0
    head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, cwd=str(ROOT)).stdout.strip()
    out["repins"] = base.get("repins", []) + [{
        "date": dt.date.today().isoformat(), "head": head[:12], "reason": a.reason, "added": [], "removed_stale": [],
        "removed_gone": [], "rekeyed": summary["renamed"], "rekey_kinds": summary["rename_kinds"],
        "transferred": summary["transferred"], "proof_kinds": summary["proof_kinds"],
        "unmapped_left_as_is": summary["unmapped_left_as_is"],
        "ambiguous_left_as_is": summary["ambiguous_left_as_is"], "base_rev": base_rev, "key_scheme": R.KEY_SCHEME}]
    p.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"[migrate] {summary['transferred']} pinned keys transferred ({summary['renamed']} re-keyed), "
          f"{summary['ambiguous_left_as_is']} AMBIGUOUS + {summary['unmapped_left_as_is']} unmapped left as is "
          f"({len(out['unevidenced'])} units, 0 added, 0 removed); key_scheme={R.KEY_SCHEME}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
