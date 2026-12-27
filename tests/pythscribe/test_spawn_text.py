"""The package's text-mode child processes: one helper (`pythscribe/_proc.py`, UTF-8), the check at the spawn
(`_spawn_text.py`), its paired controls, and the witness through the shipped Node oracle arms.

The witness: a `@wasm` kernel raises `ValueError` with a non-ASCII message, and `run_artifact` (the compiled module
under Node) and `run_kernel` (the list-buffer shim under Node) must hand back CPython's exact message. The suite runs
in UTF-8 mode, which would read the right text through a bare `text=True` site too, so the witness runs in its own
interpreter outside UTF-8 mode (`-X utf8=0`; on POSIX the C locale with coercion off, an ASCII locale encoding), where
a bare site decodes the runner's UTF-8 with the host's code page: the wrong text (`cafÃƒÂ©`), or a dead reader thread.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

import _spawn_text as ST
import _utf8_mode
from conftest import REPO, gate, gate_node

MESSAGES = ["caf\u00e9", "caf\u00e9 \u201dx\u201d"]  # `â€` (U+201D) ends in byte 0x9D, which cp1252 leaves undefined

KERNEL = '''from pythscribe import wasm


@wasm
def k{i}(x: float) -> float:
    if x < 0.0:
        raise ValueError({msg!r})
    return x + 1.0
'''

CHILD = r'''
import json, locale, sys
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from pythscribe.build.runner import run_artifact
from pythscribe.ffi import run_kernel
arts = json.loads(sys.argv[2])
out = {"utf8_mode": sys.flags.utf8_mode, "encoding": locale.getencoding(), "rows": []}
for a in arts:
    row = {"fn": a["fn"]}
    for arm, call in (("run_artifact", lambda: run_artifact(Path(a["glue"]), a["fn"], [[1.0], [-1.0]])),
                      ("run_kernel", lambda: run_kernel(Path(a["wasm"]), a["fn"], ["float"],
                                                        [{"args": [1.0]}, {"args": [-1.0]}], return_type="float"))):
        try:
            got = call()
            row[arm] = [r.get("value") if r.get("ok") else {"error": r.get("error")} for r in got]
        except Exception as e:
            row[arm] = {"raised": type(e).__name__ + ": " + str(e)[:300]}
    out["rows"].append(row)
print(json.dumps(out, ensure_ascii=True))
'''


def _cpython_message(src: str, fn: str) -> str:
    g: dict = {}
    exec(src.replace("from pythscribe import wasm\n", "wasm = lambda f: f\n"), g)
    with pytest.raises(ValueError) as e:
        g[fn](-1.0)
    return str(e.value)


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    from pythscribe.build import BuildError, build_module

    d = tmp_path_factory.mktemp("spawn_text")
    arts = []
    for i, msg in enumerate(MESSAGES):
        src = d / f"k{i}.py"
        text = KERNEL.format(i=i, msg=msg)
        src.write_text(text, encoding="utf-8")
        try:
            [info] = build_module(src, force=True, quiet=True)
        except BuildError as e:
            gate(False, f"the @wasm build is required for the witness: {e}")
        arts.append({"fn": f"k{i}", "glue": str(info.host_entry), "wasm": str(info.wasm),
                     "want": _cpython_message(text, f"k{i}")})
    return arts


def _non_utf8_env():
    env = os.environ.copy()
    for k in ("PYTHONUTF8", "PYTHONIOENCODING", "LANG", "LC_CTYPE"):
        env.pop(k, None)
    env.update(LC_ALL="C", PYTHONCOERCECLOCALE="0")
    return env


def run_witness(built, tree: Path = REPO) -> dict:
    gate_node()
    r = subprocess.run([sys.executable, "-X", "utf8=0", "-c", CHILD, str(tree), json.dumps(built)], capture_output=True,
                       text=True, encoding="utf-8", errors="replace", env=_non_utf8_env(), timeout=600)
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_witness_the_node_oracle_arms_return_cpythons_message_outside_utf8_mode(built):
    out = run_witness(built)
    # anti-vacuity: the child decodes text in a code page that is not UTF-8
    assert out["utf8_mode"] == 0 and _utf8_mode.problem(0, out["encoding"]) is not None, out
    for a, row in zip(built, out["rows"]):
        assert a["want"] in MESSAGES
        for arm in ("run_artifact", "run_kernel"):
            got = row[arm]
            assert isinstance(got, list) and got[0] == 2.0, (arm, a["want"], got)
            err = got[1]["error"] if isinstance(got[1], dict) else None
            assert isinstance(err, str) and err.endswith("ValueError: " + a["want"]), (arm, a["want"], got)


# ---- the check at the spawn

PLANT = "import subprocess, sys\nsubprocess.run([sys.executable, '-c', 'pass'], capture_output=True, {kw})\n"


def _plant(kw: str, name: str = "_planted_spawn_site.py") -> str | None:
    """Run a spawn whose calling frame is a file of the package (compiled under that file name; nothing is written
    into the package) and return the check's refusal, or None."""
    code = compile(PLANT.format(kw=kw), str(REPO / "pythscribe" / name), "exec")
    try:
        exec(code, {})
    except ST.SpawnTextError as e:
        ST.forget(str(e))
        return str(e)
    return None


def test_control_a_bare_text_spawn_in_the_package_is_refused():
    why = _plant("text=True")
    assert why is not None and "pythscribe/_planted_spawn_site.py" in why, why


@pytest.mark.parametrize("kw", ["universal_newlines=True", "encoding='utf-8'", "errors='replace'",
                                "text=True, encoding='cp1252'"])
def test_control_every_text_mode_spelling_outside_the_helper_is_refused(kw):
    assert _plant(kw) is not None, kw


def test_a_bytes_spawn_in_the_package_is_admitted():
    assert _plant("check=False") is None


def test_the_helper_with_utf8_is_admitted_and_a_helper_without_it_is_refused(monkeypatch):
    assert _plant("text=True, encoding='utf-8'", name="_proc.py") is None
    for enc in (None, "cp1252", "locale"):
        why = ST.verdict(True, enc, ST._norm(str(REPO / "pythscribe" / "_proc.py")))
        assert why is not None and "not UTF-8" in why, (enc, why)


def test_control_the_helper_with_another_codec_is_red(monkeypatch):
    import pythscribe._proc as P

    monkeypatch.setattr(P, "ENCODING", "cp1252")
    with pytest.raises(ST.SpawnTextError) as e:
        P.run_text([sys.executable, "-c", "pass"], capture_output=True)
    ST.forget(str(e.value))
    assert "cp1252" in str(e.value)


def test_test_code_is_not_the_package():
    assert ST.verdict(True, None, ST._norm(__file__)) is None


def test_every_package_site_spawns_through_the_helper_when_exercised(built):
    """The package's sites, run in this process under the check: each spawn's calling frame is the helper (a bare
    site raises here and turns the session RED)."""
    from pythscribe import _launcher, _web
    from pythscribe.build import _probe_native, crm_blob_digest, find_pyths, pyths_version
    from pythscribe.build.optimizer import _probe_version, resolve_wasm_opt

    seen = []
    real = ST.verdict

    def spy(text_mode, encoding, caller, roots=None):
        if text_mode and caller is not None and any(caller.startswith(r) for r in ST.product_roots()):
            seen.append(Path(caller).name)
        return real(text_mode, encoding, caller, roots)

    ST.verdict = spy
    try:
        pyths = find_pyths()
        pyths_version(pyths)
        assert _probe_native(pyths) is None
        crm_blob_digest(pyths)
        assert _web._probe_node_version(Path(gate_node())) is not None
        opt = resolve_wasm_opt()
        if opt.available:
            _probe_version(opt.path)
        assert _launcher._help(pyths, ["--help"]) == 0
    finally:
        ST.verdict = real
    assert seen and set(seen) == {"_proc.py"}, seen
    assert ST.violations() == []


def test_the_helper_adds_no_measurable_cost_per_spawn():
    """The helper is one call and a keyword check in front of `subprocess.run`: measured with the spawn itself
    replaced by a no-op, its added time per call is far below one microsecond's scale of a process start."""
    import pythscribe._proc as P

    real = P.subprocess.run
    P.subprocess.run = lambda *a, **k: None
    try:
        n = 20000
        t0 = time.perf_counter()
        for _ in range(n):
            P.run_text(["x"], capture_output=True)
        helper = (time.perf_counter() - t0) / n
        t0 = time.perf_counter()
        for _ in range(n):
            P.subprocess.run(["x"], text=True, encoding="utf-8", errors="strict", capture_output=True)
        direct = (time.perf_counter() - t0) / n
    finally:
        P.subprocess.run = real
    print(f"run_text {helper * 1e9:.0f} ns/call, direct {direct * 1e9:.0f} ns/call, added {(helper - direct) * 1e9:.0f} ns")
    assert helper - direct < 20e-6
