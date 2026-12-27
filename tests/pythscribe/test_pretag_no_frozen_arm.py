"""#493a NC-Z10 (validation V6; requirements §5 r9/r10): the release-time assertion
`no-frozen-arm` in `scripts/pretag_gate.py` — no tag with a frozen arm.

Every planted tree is driven through the REGISTERED callable via the REAL dispatch:
`pretag_gate.main([tag, "--only", "no-frozen-arm"])` with the module constant `REPO`
monkeypatched to the tree (codex r4 S4: the scan function is never called directly), and
the exit code plus the printed `[no-frozen-arm] RED|GREEN` line are asserted.

  (a) one `// FROZEN-493B` sentinel line in a `.rs` file          -> RED
  (b) only an empty `pythscribe/runtime/_frozen_marshal.py`     -> RED
  (c) only an `is_frozen(` call in a `.js` file                  -> RED
  (d) `no-frozen-arm` removed from `gates()`                      -> the registry assertion is RED
  (e) a clean tree with `@dataclass(frozen=True)` + a `frozen` comment -> GREEN (false-positive guard)
  (f) the WIRING mutant: the registry entry replaced by `lambda: []` makes tree (a) GREEN, and
      the test asserts the clean registration is RED on the same tree.

The test never asserts the real dev tree, which is RED on purpose until #493b.
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
pretag_gate = importlib.import_module("pretag_gate")

TAG = "v0.2.10"


def _tree(tmp_path: Path, files: dict[str, str]) -> Path:
    root = tmp_path / "tree"
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    (root / "crates").mkdir(exist_ok=True)
    return root


CLEAN = {
    "crates/x/src/lib.rs": "pub fn f() -> i32 { 1 }\n// a frozen word in a comment is not a frozen arm\n",
    "pythscribe/runtime/__init__.py": "from dataclasses import dataclass\n\n\n@dataclass(frozen=True)\nclass Cfg:\n    x: int = 1\n",
    "runtime/src/index.js": "export const frozen = Object.freeze({});\n",
    "verification/A.lean": "theorem t : 1 = 1 := rfl\n",
}


def _run(monkeypatch, capsys, tree: Path, only: str = "no-frozen-arm") -> tuple[int, str]:
    monkeypatch.setattr(pretag_gate, "REPO", tree)
    rc = pretag_gate.main([TAG, "--only", only])
    out = capsys.readouterr()
    return rc, out.out + out.err


def _assert_red(rc: int, text: str) -> None:
    assert rc != 0, text
    assert "[no-frozen-arm] RED" in text, text


@pytest.mark.parametrize(
    "plant, marker",
    [
        ({"crates/x/src/lib.rs": "pub fn f() -> i32 { 1 } // FROZEN-493B\n"}, "FROZEN-493B"),  # (a)
        ({"pythscribe/runtime/_frozen_marshal.py": ""}, "_frozen_marshal.py"),  # (b)
        ({"runtime/src/glue.js": "if (is_frozen(fn)) { return 1; }\n"}, "is_frozen"),  # (c)
    ],
)
def test_planted_frozen_arm_is_red(tmp_path, monkeypatch, capsys, plant, marker):
    tree = _tree(tmp_path, {**CLEAN, **plant})
    rc, text = _run(monkeypatch, capsys, tree)
    _assert_red(rc, text)
    assert marker in text, text


def test_clean_tree_is_green(tmp_path, monkeypatch, capsys):  # (e)
    tree = _tree(tmp_path, CLEAN)
    rc, text = _run(monkeypatch, capsys, tree)
    assert rc == 0, text
    assert "[no-frozen-arm] GREEN" in text, text


def test_registry_carries_the_gate(monkeypatch):  # (d)
    gates = pretag_gate.gates(TAG, post_tag=False, skip_wheel_build=True)
    assert "no-frozen-arm" in gates, sorted(gates)
    assert gates["no-frozen-arm"] is pretag_gate.gate_no_frozen_arm
    # the mutant: the entry removed -> the real dispatch refuses the name (exit 2), and a FULL
    # run no longer contains the gate, which the registry assertion above pins
    real = pretag_gate.gates

    def without(tag, *, post_tag, skip_wheel_build):
        g = real(tag, post_tag=post_tag, skip_wheel_build=skip_wheel_build)
        g.pop("no-frozen-arm")
        return g

    monkeypatch.setattr(pretag_gate, "gates", without)
    assert pretag_gate.main([TAG, "--only", "no-frozen-arm"]) == 2
    assert "no-frozen-arm" not in pretag_gate.gates(TAG, post_tag=False, skip_wheel_build=True)


def test_wiring_mutant_noop_registration_is_caught(tmp_path, monkeypatch, capsys):  # (f)
    tree = _tree(tmp_path, {**CLEAN, "crates/x/src/lib.rs": "pub fn f() -> i32 { 1 } // FROZEN-493B\n"})
    real = pretag_gate.gates

    def noop(tag, *, post_tag, skip_wheel_build):
        g = real(tag, post_tag=post_tag, skip_wheel_build=skip_wheel_build)
        g["no-frozen-arm"] = lambda: []  # a registered callable that never scans
        return g

    monkeypatch.setattr(pretag_gate, "gates", noop)
    rc, text = _run(monkeypatch, capsys, tree)
    assert rc == 0 and "[no-frozen-arm] GREEN" in text, text  # the mutant lets the planted tree through ...
    monkeypatch.setattr(pretag_gate, "gates", real)
    rc, text = _run(monkeypatch, capsys, tree)
    _assert_red(rc, text)  # ... and the clean registration is RED on the same tree
