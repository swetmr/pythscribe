#!/usr/bin/env python3
"""kani_gate.py -- THE authority for the Kani bounded-model-check gate of the zone classifier.

    python scripts/kani_gate.py             # the gate: the GATED harnesses on this tree, each must verify
    python scripts/kani_gate.py --controls  # its paired negative controls (see below)

The gate (ci.yml `kani` job; KANI.md says why only these five harnesses are gated):
  * every name in GATED is a `#[kani::proof]` fn of crates/pyths_expand/src/kani_proofs.rs (a renamed or deleted
    harness is RED, never "0 harnesses matched");
  * each is run alone (`cargo kani -p pyths_expand --harness kani_proofs::<h> --exact`), and is GREEN only when the run exits 0
    AND prints `VERIFICATION:- SUCCESSFUL` AND Kani's summary says exactly `1 successfully verified harnesses,
    0 failures, 1 total` -- an empty or partial run is RED;
  * `cargo kani` missing is RED (exit 2), never a skip.

The paired controls (`--controls`): a scratch copy of the three crates the harnesses build (pyths_expand,
pyths_lexer, pyths_ucd + the pinned UCD blob) under a two-crate workspace. GREEN-before: every gated harness
verifies on the unmutated copy. Then ONE planted bug per harness in the copied zones.rs (MUTANTS: each is a
property the harness exists for); the target harness must be RED for its OWN assertion message, through the same
verdict function the gate uses. Finally the verdict function itself is fed a FAILED transcript and an empty one
(both must be RED). Exit 0 iff every control held.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PROOFS = Path("crates/pyths_expand/src/kani_proofs.rs")
ZONES = Path("crates/pyths_expand/src/zones.rs")

# The gated set: the five harnesses over unconstrained `&[u8]` inputs that converge (KANI.md).
GATED = (
    "string_step_progress_and_in_bounds",
    "string_step_is_total_on_a_truncated_lead_byte",
    "clamp_changes_nothing_on_valid_utf8",
    "a_backslash_escape_never_closes_a_zone",
    "utf8_char_len_agrees_with_the_encoded_length",
)
OK_LINE = "VERIFICATION:- SUCCESSFUL"
SUMMARY_OK = "Complete - 1 successfully verified harnesses, 0 failures, 1 total."

# harness -> (old text in zones.rs, planted text, the harness's own assertion message that must be reported)
MUTANTS = {
    # the Single-quote arm loses its clamp: a 4-byte lead near the end advances past the buffer
    "string_step_progress_and_in_bounds": (
        "            (utf8_char_len(b).min(avail), next)\n",
        "            (utf8_char_len(b), next)\n",
        "in-bounds: string_step must never advance past the end of the buffer"),
    # the Triple-quote arm loses its clamp: a lone truncated lead byte reports up to 4
    "string_step_is_total_on_a_truncated_lead_byte": (
        "                (utf8_char_len(b).min(avail), Some(st))\n",
        "                (utf8_char_len(b), Some(st))\n",
        "string_step must clamp to the buffer end on a truncated lead byte"),
    # the escape arm clamps too hard: an escaped multi-byte char on valid UTF-8 changes length
    "clamp_changes_nothing_on_valid_utf8": (
        "        return ((1 + utf8_char_len(bytes[i + 1])).min(avail), Some(st));\n",
        "        return ((1 + utf8_char_len(bytes[i + 1])).min(avail).min(2), Some(st));\n",
        "the clamp must not change behaviour on valid UTF-8"),
    # an escaped double quote closes the zone
    "a_backslash_escape_never_closes_a_zone": (
        "        return ((1 + utf8_char_len(bytes[i + 1])).min(avail), Some(st));\n",
        "        return ((1 + utf8_char_len(bytes[i + 1])).min(avail), if bytes[i + 1] == b'\"' { None } else { Some(st) });\n",
        "an escape pair cannot close a protected zone"),
    # an off-by-one lead-byte boundary: 0xEF (a 3-byte lead) is classed as 4
    "utf8_char_len_agrees_with_the_encoded_length": (
        "    } else if b < 0xF0 {\n",
        "    } else if b < 0xEF {\n",
        "utf8_char_len must agree with the actual encoding on every valid lead byte"),
}


def harness_problems(tree: Path) -> list[str]:
    """Every gated name is a `#[kani::proof]` fn of the proofs file (attributes may sit between)."""
    src = (tree / PROOFS).read_text(encoding="utf-8")
    proofs = set(re.findall(r"#\[kani::proof\](?:\s*#\[[^\]]*\])*\s*fn\s+(\w+)\s*\(", src))
    return [f"gated harness {h} is not a #[kani::proof] fn of {PROOFS}" for h in GATED if h not in proofs]


def verdict(rc: int, out: str) -> tuple[bool, str]:
    """GREEN iff exit 0, the SUCCESSFUL line and the exact one-harness summary are all present."""
    if rc != 0:
        return False, f"cargo kani exited {rc}"
    if OK_LINE not in out:
        return False, f"no `{OK_LINE}` line"
    if SUMMARY_OK not in out:
        return False, f"the summary is not `{SUMMARY_OK}` (an empty or partial run)"
    return True, "verified"


def run_harness(tree: Path, h: str, target_dir: Path | None = None) -> tuple[int, str]:
    argv = ["cargo", "kani", "-p", "pyths_expand", "--harness", f"kani_proofs::{h}", "--exact"]
    if target_dir is not None:
        argv += ["--target-dir", str(target_dir)]
    r = subprocess.run(argv, cwd=str(tree), capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=3600)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def require_kani() -> str | None:
    try:
        r = subprocess.run(["cargo", "kani", "--version"], capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"cargo kani cannot run ({e})"
    if r.returncode != 0:
        return f"cargo kani is not installed (`cargo kani --version` exited {r.returncode})"
    return None


def gate(tree: Path, target_dir: Path | None = None, quiet: bool = False) -> list[str]:
    red = harness_problems(tree)
    if red:
        return red
    for h in GATED:
        rc, out = run_harness(tree, h, target_dir)
        ok, why = verdict(rc, out)
        if not quiet:
            print(f"[kani] {h}: {'VERIFIED' if ok else 'RED (' + why + ')'}", flush=True)
        if not ok:
            red.append(f"{h}: {why}\n{out[-1500:]}")
    return red


def scratch_copy(repo: Path, dst: Path) -> None:
    """The three crates the harnesses build, the pinned UCD blob, and a two-member workspace manifest."""
    for rel in ("crates/pyths_expand", "crates/pyths_lexer", "crates/pyths_ucd"):
        shutil.copytree(repo / rel, dst / rel, ignore=shutil.ignore_patterns("target", "*.snap.new"))
    (dst / "ucd").mkdir()
    shutil.copy2(repo / "ucd" / "ucd-16.0.0.bin", dst / "ucd" / "ucd-16.0.0.bin")
    shutil.copy2(repo / "Cargo.lock", dst / "Cargo.lock")
    root = (repo / "Cargo.toml").read_text(encoding="utf-8")
    m = re.search(r"members = \[[^\]]*\]", root)
    if not m:
        raise ValueError("Cargo.toml has no `members = [...]` list")
    root = root.replace(m.group(0), 'members = ["crates/pyths_expand", "crates/pyths_lexer", "crates/pyths_ucd"]')
    (dst / "Cargo.toml").write_text(root, encoding="utf-8", newline="\n")


def controls(repo: Path) -> list[str]:
    bad: list[str] = []
    # (1) the verdict function itself: a FAILED transcript and an empty one are RED, a real success GREEN
    for name, rc, out, want in (
            ("failed transcript", 0, "VERIFICATION:- FAILED\nComplete - 0 successfully verified harnesses, 1 failures, 1 total.", False),
            ("empty run", 0, "No proof harnesses (functions with #[kani::proof]) were found to verify.", False),
            ("nonzero exit", 1, f"{OK_LINE}\n{SUMMARY_OK}", False),
            ("real success", 0, f"{OK_LINE}\n{SUMMARY_OK}", True)):
        ok, _ = verdict(rc, out)
        print(f"[kani-controls] verdict on {name}: {'GREEN' if ok else 'RED'} (expected {'GREEN' if want else 'RED'})")
        if ok != want:
            bad.append(f"verdict() mis-judges a {name}")
    if set(MUTANTS) != set(GATED):
        bad.append(f"MUTANTS must plant one bug per gated harness: {sorted(set(GATED) ^ set(MUTANTS))}")
    tmp = Path(tempfile.mkdtemp(prefix="kani-controls-"))
    try:
        tree, target = tmp / "tree", tmp / "target"
        scratch_copy(repo, tree)
        # (2) a renamed gated harness is RED by the inventory check, before any solver runs
        p = tree / PROOFS
        orig_proofs = p.read_text(encoding="utf-8")
        p.write_text(orig_proofs.replace(f"fn {GATED[0]}(", f"fn {GATED[0]}_renamed("), encoding="utf-8", newline="\n")
        inv = harness_problems(tree)
        print(f"[kani-controls] renamed harness: {'RED' if inv else 'GREEN'} (expected RED)")
        if not inv:
            bad.append("a renamed gated harness was not caught by the inventory check")
        p.write_text(orig_proofs, encoding="utf-8", newline="\n")
        # (3) GREEN-before on the unmutated copy
        red = gate(tree, target, quiet=True)
        print(f"[kani-controls] green-before (unmutated copy, {len(GATED)} harnesses): {'GREEN' if not red else 'RED'}")
        if red:
            return bad + ["GREEN-before failed -- no planted RED can be attributed:\n" + "\n".join(red)]
        # (4) one planted bug per harness -> that harness RED for its own assertion
        z = tree / ZONES
        orig = z.read_text(encoding="utf-8")
        for h in GATED:
            old, new, msg = MUTANTS[h]
            if orig.count(old) != 1:
                bad.append(f"mutant for {h}: its target line moved in {ZONES} -- re-aim it")
                continue
            z.write_text(orig.replace(old, new), encoding="utf-8", newline="\n")
            rc, out = run_harness(tree, h, target)
            ok, why = verdict(rc, out)
            failed_line = "VERIFICATION:- FAILED" in out
            own = msg in out
            planted = (not ok) and failed_line and own
            print(f"[kani-controls] planted bug for {h}: {'RED' if not ok else 'GREEN'}"
                  f" (VERIFICATION:- FAILED {'yes' if failed_line else 'no'}; own assertion reported "
                  f"{'yes' if own else 'no'}) -> {'OK' if planted else 'CONTROL FAILED'}", flush=True)
            if not planted:
                bad.append(f"planted bug for {h} was not RED for its own assertion ({why}):\n{out[-1500:]}")
            z.write_text(orig, encoding="utf-8", newline="\n")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return bad


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0], allow_abbrev=False)
    ap.add_argument("--controls", action="store_true", help="run the paired negative controls instead of the gate")
    a = ap.parse_args(argv)
    missing = require_kani()
    if missing:
        print(f"KANI-GATE: RED -- {missing}; the gate is REQUIRED where it runs (never a skip)", file=sys.stderr)
        return 2
    if a.controls:
        bad = controls(REPO)
        for b in bad:
            print(f"CONTROL FAILED {b}", file=sys.stderr)
        print(f"KANI-CONTROLS: {'FAIL' if bad else 'PASS'} ({len(GATED)} planted bugs, each RED for its own harness)")
        return 1 if bad else 0
    red = gate(REPO)
    for r in red:
        print(f"RED {r}", file=sys.stderr)
    print(f"KANI-GATE: {'FAIL' if red else 'PASS'} ({len(GATED) - len(red)}/{len(GATED)} gated harnesses verified)")
    return 1 if red else 0


if __name__ == "__main__":
    sys.exit(main())
