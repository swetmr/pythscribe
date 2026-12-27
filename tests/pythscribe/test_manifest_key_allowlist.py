"""Spine 2.7a §1.11 (r2 B-3) + the r3 build obligation: ONE behavioural gate on the artifact manifest's key set.

Lane truth (`frozen`, `numrepr`, ...) lives in the module's `pyths.abi` `exports` row (§14a (1): "`pythscribe/build`
writes no lane field into the manifest"). This gate replaces round 2's grep with two legs:

  (a) BUILD leg   -- compile one engine kernel through `pythscribe.build` into a tmp dir; its manifest's key set
                     must be exactly `MANIFEST_KEYS` (+ the transitional `PENDING_REMOVAL`, below);
  (b) RELEASE leg -- every committed `**/__pythscribe__/**/manifest.json` (the SAME glob `pip_suite_gate.sh`
                     verifies) has a key set within the same allowance.

Paired controls: the pip fault `manifest_lane_writer` makes the writer plant `numrepr` -> (a) RED; a tmp copy of a
committed manifest with an injected lane key -> (b)'s checker RED.

PR RULE: a manifest key is added ONLY by extending `MANIFEST_KEYS` in the same PR as the writer.

TRANSITIONAL (M-A -> M-D -> M-E): #493a M2 merged to dev main (`cc28c804`) BEFORE 2.7a, so its manifest writer AND
the 21 committed manifests carried `frozen` (§1.11 shape (i)). M-A tolerated it through `PENDING_REMOVAL`, derived
from the writer by a biconditional. M-D DELETED the writer (lane truth = the `exports` row), so `PENDING_REMOVAL` is
EMPTY and the BUILD leg is strict. The committed manifests were built before M-D and are rebuilt ONCE in M-E (plan §6),
so the RELEASE leg tolerates `frozen` -- and only it -- through `STALE_COMMITTED`, again DERIVED by a biconditional: a
key is in `STALE_COMMITTED` iff some committed manifest still carries it. The day M-E's rebuild drops the last one,
`test_stale_committed_tracks_the_committed_manifests` goes RED until `STALE_COMMITTED` is emptied -- DONE by M-E (the
21 artifacts rebuilt; the release leg is strict: a bool `frozen` is RED like any lane key) (paired control: a
tmp manifest set without the key) -- the allowance cannot outlive the stale artifacts, and it never reaches a tag
(release.sh runs this file through `pip_suite_gate.sh`).
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from pythscribe.build import BuildError, build_kernel, find_pyths

from conftest import gate

ROOT = Path(__file__).resolve().parents[2]

# the CLOSED key set the build writes (`build/__init__.py` manifest literal + `manifest_sha256`): 12 + 1 = 13
MANIFEST_KEYS = frozenset({
    "schema", "function", "source_file", "source_sha256", "target", "entry", "glue", "wasm", "runtime_dir",
    "compiler", "optimizer", "files", "manifest_sha256",
})
# lane-truth keys asserted ABSENT by name (a reviewer reads the intent)
LANE_KEYS = frozenset({"frozen", "numrepr"})
# emptied by M-D, the PR that deleted the writer (strict ratchet below)
PENDING_REMOVAL: frozenset = frozenset()
# lane keys the COMMITTED (pre-M-D) manifests still carry; release leg only; emptied by M-E's rebuild (ratchet below)
STALE_COMMITTED: frozenset = frozenset()  # EMPTIED by M-E's rebuild: the release leg is strict

KERNEL = "def bump(xs: list[int]) -> int:\n    xs[0] = 9\n    return 0\n"


def manifest_key_problems(manifest: dict, tolerate: frozenset = frozenset()) -> list[str]:
    """Every way a manifest's key set violates the allowlist (empty == clean). `tolerate` = the transitional
    keys this leg allows (each only as a bool)."""
    allowed = PENDING_REMOVAL | tolerate
    keys = set(manifest)
    out = [f"unknown key {k!r}" for k in sorted(keys - MANIFEST_KEYS - allowed - LANE_KEYS)]
    out += [f"lane-truth key {k!r} in the manifest" for k in sorted((keys & LANE_KEYS) - allowed)]
    out += [f"missing key {k!r}" for k in sorted(MANIFEST_KEYS - keys)]
    for k in sorted(keys & allowed):
        if not isinstance(manifest[k], bool):
            out.append(f"transitional key {k!r} is not a bool: {manifest[k]!r}")
    return out


def committed_manifests() -> list[Path]:
    out = subprocess.run(["git", "ls-files", "**/__pythscribe__/**/manifest.json"], cwd=ROOT, capture_output=True,
                         text=True, check=True).stdout.split()
    return [ROOT / p for p in out]


def _require_compiler():
    try:
        return find_pyths()
    except BuildError as e:
        gate(False, f"shipped pyths compiler required for the manifest build leg ({e})")


def _build(tmp_path: Path):
    src = tmp_path / "bump_mod.py"
    src.write_text(f"from pythscribe import wasm\n\n@wasm\n{KERNEL}", encoding="utf-8")
    info = build_kernel(src, "bump", KERNEL, force=True, quiet=True)
    return json.loads((info.dir / "manifest.json").read_text(encoding="utf-8"))


def test_build_leg_manifest_keys_are_the_allowlist(tmp_path, monkeypatch):
    _require_compiler()
    monkeypatch.delenv("PYTHSCRIBE_TEST_FAULT", raising=False)
    manifest = _build(tmp_path)
    assert manifest_key_problems(manifest) == []  # strict: no tolerance on a FRESH build
    assert "numrepr" not in manifest and "frozen" not in manifest


def test_build_leg_control_planted_lane_writer_is_red(tmp_path, monkeypatch):
    _require_compiler()
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "manifest_lane_writer")
    manifest = _build(tmp_path)
    assert "lane-truth key 'numrepr' in the manifest" in manifest_key_problems(manifest)


def test_release_leg_every_committed_manifest_is_within_the_allowlist():
    paths = committed_manifests()
    assert len(paths) >= 21, f"the committed-manifest glob shrank to {len(paths)}"
    bad = {str(p.relative_to(ROOT)): manifest_key_problems(json.loads(p.read_text(encoding="utf-8")), STALE_COMMITTED)
           for p in paths}
    bad = {k: v for k, v in bad.items() if v}
    assert not bad, bad


@pytest.mark.parametrize("planted", [{"numrepr": None}, {"lane": "wasm"}, {"frozen": "yes"}, {"frozen": True}])
def test_release_leg_control_injected_key_is_red(tmp_path, planted):
    src = committed_manifests()[0]
    m = json.loads(src.read_text(encoding="utf-8"))
    m.update(planted)
    copy = tmp_path / "manifest.json"
    copy.write_text(json.dumps(m), encoding="utf-8")
    assert manifest_key_problems(json.loads(copy.read_text(encoding="utf-8")), STALE_COMMITTED), planted


def test_build_leg_control_a_stale_lane_key_is_red_on_a_fresh_build():
    # the release-leg tolerance never applies to the build leg: a fresh manifest carrying `frozen` is RED
    assert "lane-truth key 'frozen' in the manifest" in manifest_key_problems({**{k: None for k in MANIFEST_KEYS}, "frozen": True})


# the transitional keys the biconditional is checked over: every PENDING_REMOVAL key, plus `frozen` by name (so a
# writer that still emits `frozen` with an emptied allowance is RED too)
TRANSITIONAL_KEYS = PENDING_REMOVAL | {"frozen"}
WRITER = ROOT / "pythscribe" / "build" / "__init__.py"


def writer_writes(writer_src: str, key: str) -> bool:
    """Does the build writer's source write manifest key `key` (dict-literal or subscript-assignment form)?"""
    return f'"{key}":' in writer_src or f'manifest["{key}"] =' in writer_src


def pending_removal_problems(pending: frozenset, writer_src: str, manifests: list[dict]) -> list[str]:
    """The allowance is derived from the writer: (k in pending) == (writer writes k), and pending <= committed keys."""
    out = []
    for k in sorted(pending | TRANSITIONAL_KEYS):
        if (k in pending) != writer_writes(writer_src, k):
            out.append(f"PENDING_REMOVAL holds {k!r} = {k in pending} but the writer writes it = "
                       f"{writer_writes(writer_src, k)}")
    present = set().union(*(set(m) for m in manifests)) if manifests else set()
    out += [f"PENDING_REMOVAL key {k!r} is in no committed manifest" for k in sorted(pending - present)]
    return out


def _committed_manifest_dicts() -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in committed_manifests()]


def test_pending_removal_tracks_the_writer():
    assert pending_removal_problems(PENDING_REMOVAL, WRITER.read_text(encoding="utf-8"),
                                    _committed_manifest_dicts()) == []


def test_pending_removal_control_a_planted_writer_is_red(tmp_path):
    # tmp tree: the writer with a `frozen` write planted back (the M2 writer M-D deleted), PENDING_REMOVAL empty
    src = WRITER.read_text(encoding="utf-8")
    assert not writer_writes(src, "frozen"), "premise: M-D deleted the `frozen` writer"
    planted = src.replace('"files": files,', '"frozen": frozen,\n        "files": files,', 1)
    assert writer_writes(planted, "frozen")
    problems = pending_removal_problems(PENDING_REMOVAL, planted, _committed_manifest_dicts())
    assert any("PENDING_REMOVAL holds 'frozen' = False but the writer writes it = True" in p for p in problems), problems


def stale_committed_problems(stale: frozenset, manifests: list[dict]) -> list[str]:
    """`k in STALE_COMMITTED` iff some committed manifest still carries `k` (the release-leg allowance is
    derived from the artifacts it excuses)."""
    present = set().union(*(set(m) for m in manifests)) if manifests else set()
    out = [f"STALE_COMMITTED key {k!r} is in no committed manifest (M-E rebuilt them: empty it)" for k in sorted(stale - present)]
    out += [f"committed manifests carry lane key {k!r} that STALE_COMMITTED does not excuse"
            for k in sorted((present & LANE_KEYS) - stale)]
    return out


def test_stale_committed_tracks_the_committed_manifests():
    assert stale_committed_problems(STALE_COMMITTED, _committed_manifest_dicts()) == []


def test_stale_committed_control_rebuilt_manifests_are_red():
    # a stale allowance that outlives the artifacts it excused is RED; a lane key in a committed manifest that
    # the (empty) allowance does not excuse is RED
    assert any("'frozen' is in no committed manifest" in p for p in stale_committed_problems(frozenset({"frozen"}), _committed_manifest_dicts()))
    stale = _committed_manifest_dicts()
    stale[0] = {**stale[0], "frozen": True}
    assert any("does not excuse" in p for p in stale_committed_problems(STALE_COMMITTED, stale))
