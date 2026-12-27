"""The control registry's Lean leg (e11ctl3): re-runs EXACTLY the registered controls the Lean leg owns
(`control_ids(REGISTRY, LEAN)`: V-L3, V-L4) in one capped pytest child through the registry's own `run_controls` /
`judge`, as `test_every_registered_control_is_red_under_its_mutation` does for the pip leg. Mandatory here: a missing
Lean FAILS (`lean_ready`), and so does each control in the child.

The registry module is loaded by path as a module object (its test functions are not collected here).
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import lean_commands as LC
import test_e11_lean
from test_e11_lean import lean_ready


def _registry():
    path = LC.REPO / "tests" / "pythscribe" / "data_engine" / "test_controls_registry.py"
    spec = importlib.util.spec_from_file_location("controls_registry_for_the_lean_leg", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # registered before it runs: its dataclasses resolve their module through sys.modules
    spec.loader.exec_module(mod)
    return mod


REG = _registry()


def here(controls: list[str], module=test_e11_lean) -> list[str]:
    """Without the controls that read the specs: a published tree does not have those tests (`dev_only` makes the name
    None there). A name the module does not have at all stays, and the child is red on it."""
    return [c for c in controls if getattr(module, c.rpartition("::")[2], module) is not None]


def test_every_lean_leg_control_is_red_under_its_mutation(tmp_path: Path):
    lean_ready()
    controls = REG.control_ids(REG.REGISTRY, REG.LEAN)
    assert len(controls) == REG.PINNED["lean_controls"] and controls, controls
    assert REG.check_legs(REG.REGISTRY, REG.PINNED) == []
    controls = here(controls)
    rc, log, outcomes = REG.run_controls(controls, tmp_path)
    errs = REG.judge(controls, outcomes)
    red = [c for c in controls if not REG.judge([c], outcomes)]
    rows = [r for r, x in REG.REGISTRY.items() if x.state == REG.LIVE and x.leg == REG.LEAN]
    rows_red = [r for r in rows if not REG.judge(here(list(REG.REGISTRY[r].controls)), outcomes)]
    print(f"[M6 registry] lean leg: controls red-under-mutation: {len(red)}/{len(controls)} ({len(outcomes)} cases); "
          f"lean-leg V-rows with every control red: {len(rows_red)}/{len(rows)} ({', '.join(rows)})")
    assert errs == [], "\n".join(errs) + "\n--- child log tail ---\n" + log[-4000:]
    assert rc == 0, log[-4000:]
