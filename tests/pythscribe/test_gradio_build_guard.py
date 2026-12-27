"""The Gradio component build refuses to write into a different checkout (2026-09-24 incidents).

Paired controls:
- the decision: a foreign install location is refused and the build never starts, while this tree's own
  location (or no install) is allowed, so the guard is conditional, not a blanket refusal;
- the PROBE: a fake package placed on PYTHONPATH must be found at its exact root and make main() refuse
  through the real probe, so a broken probe (wrong module name, wrong parents[] index, silent '') goes RED;
- the interpreter hand-off: the build argv carries `--python-path` = the probed interpreter, so gradio's
  examine step cannot pick a different python from PATH;
- cwd exclusion: a package importable only via the caller's cwd is NOT seen by the probe (examine.py never
  sees it either).
"""
from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("gradio_component_build", ROOT / "scripts" / "gradio_component_build.py")
gcb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gcb)

PY = gcb.resolve_python(sys.executable)


def _fake_component(tmp_path: Path) -> Path:
    comp = tmp_path / "other-checkout" / "wasm_function"
    pkg = comp / "backend" / "gradio_wasmfunction"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    return comp


def _env_with(path: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(path)
    return env


def test_foreign_install_is_refused(tmp_path):
    other = tmp_path / "pythscribe" / "pythscribe" / "gradio" / "wasm_function"
    msg = gcb.foreign_install_error(other)
    assert msg is not None and "refusing to build" in msg and str(other) in msg


def test_this_tree_and_no_install_are_allowed():
    assert gcb.foreign_install_error(gcb.COMPONENT) is None
    assert gcb.foreign_install_error(None) is None


def test_probe_finds_a_fake_install_at_its_exact_root(tmp_path):
    comp = _fake_component(tmp_path)
    found = gcb.installed_component_root(PY, env=_env_with(comp / "backend"))
    assert found is not None and found.resolve() == comp.resolve()


def test_main_refuses_through_the_real_probe(tmp_path, monkeypatch):
    comp = _fake_component(tmp_path)
    ran = []
    real_run = gcb.subprocess.run

    def spy(argv, *a, **k):
        if "cc" in argv:  # the build step must never start
            ran.append(argv)
            return None
        return real_run(argv, *a, **k)

    monkeypatch.setattr(gcb.subprocess, "run", spy)
    assert gcb.main(["--python", str(PY)], env=_env_with(comp / "backend")) == 2
    assert ran == []


def test_probe_ignores_the_callers_cwd(tmp_path, monkeypatch):
    comp = _fake_component(tmp_path)
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    monkeypatch.chdir(comp / "backend")  # importable only via cwd
    found = gcb.installed_component_root(PY, env=env)
    assert found is None or found.resolve() != comp.resolve()


def test_build_argv_pins_the_probed_interpreter():
    argv = gcb.build_argv(PY)
    assert argv[0] == str(PY)
    assert "--python-path" in argv and argv[argv.index("--python-path") + 1] == str(PY)
