"""R0.5 / V-K5 (c) (spec 25-09-26-lib-regex): `scripts/gen_re_engine_divergence.py` -- the `re` ENGINE divergence lists
(XU-1) for the full-Unicode spec's SEMANTICS_DIVERGENCE registry. `--check` under each pinned older minor whose list is
committed regenerates `<minor>/re.json` byte-identically with the sha of `_pin.py`; the list carries the `\\z` and `\\B`
rows; the generator refuses to run under another minor and refuses a non-3.14.7 pin interpreter.

Paired controls: C-58 (a comparator treating "either side raised" as equal -> the `\\z` row vanishes while the `\\B`
rows, a value difference, stay); C-70 (a) (the kind keyed on `type(e).__name__` -> one row per corpus case raising
`re.error` on both minors, `error` vs `PatternError`) and (b) (message-only differences written as rows).
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO / "tests" / "pythscribe" / "unicode"))
import _oracle as O  # noqa: E402

GEN = REPO / "scripts" / "gen_re_engine_divergence.py"
ROOT = REPO / "pythscribe" / "_semantics_divergence"
PIN = O.PIN
WITH_LIST = [m for m in PIN.SEMANTICS_MINORS if "re" in PIN.SEMANTICS_DIVERGENCE.get(m, {})]


def _gen():
    spec = importlib.util.spec_from_file_location("_gen_re_div", GEN)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _pin_cmd() -> str:
    return " ".join(O.oracle("3.14"))


def missing_re_lists(pin) -> list[str]:
    """The live minors (`SEMANTICS_MINORS` minus `SEMANTICS_PENDING_MINORS`) with no sha-pinned `re` list."""
    return [m for m in pin.SEMANTICS_MINORS
            if m not in pin.SEMANTICS_PENDING_MINORS and "re" not in pin.SEMANTICS_DIVERGENCE.get(m, {})]


def test_every_live_minor_has_a_re_list():
    """R0.5 (r1 S2): EVERY supported older minor carries a pinned `re` list (all four were generated under their pinned
    interpreters), so the per-minor `--check` / rows tests below are generated for each -- a `re` sha dropped from
    `_pin.py` can no longer silently drop that minor's checks."""
    assert missing_re_lists(PIN) == []
    assert WITH_LIST == list(PIN.SEMANTICS_MINORS) == ["3.10", "3.11", "3.12", "3.13"]


def test_dropped_re_pin_is_red():
    """CONTROL (r1 S2): `"re": <sha>` deleted from `SEMANTICS_DIVERGENCE["3.13"]` (a copy) -> the predicate names 3.13."""
    import copy
    import types
    div = copy.deepcopy(PIN.SEMANTICS_DIVERGENCE)
    del div["3.13"]["re"]
    fake = types.SimpleNamespace(SEMANTICS_MINORS=PIN.SEMANTICS_MINORS,
                                 SEMANTICS_PENDING_MINORS=PIN.SEMANTICS_PENDING_MINORS, SEMANTICS_DIVERGENCE=div)
    assert missing_re_lists(fake) == ["3.13"]


@pytest.mark.parametrize("minor", WITH_LIST)
def test_check_reproducible(minor):
    r = O.run_python(O.oracle(minor), [str(GEN), "--minor", minor, "--check", "--pin-python", _pin_cmd()], timeout=900)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "re divergence --check GREEN" in r.stdout


@pytest.mark.parametrize("minor", WITH_LIST)
def test_list_carries_the_z_and_B_rows_and_the_pin(minor):
    doc = json.loads((ROOT / minor / "re.json").read_text(encoding="ascii"))
    assert doc["interpreter"] == {"python": minor}
    assert doc["pin"] == {"python": PIN.SEMANTICS_PIN["python"], "sre_magic": PIN.SEMANTICS_PIN["sre_magic"]}
    keys = {(r["op"], r["pattern"], r["subject"]) for r in doc["rows"]}
    assert ("search", "a\\z", "a") in keys and ("search", "\\B", "") in keys and ("search", "(?a)\\B", "") in keys
    z = next(r for r in doc["rows"] if r["pattern"] == "a\\z")
    assert z["pin"][0] == "ok" and z["minor"][0] == "err" and z["minor"][1] in ("error", "PatternError") and z["minor"][2] == 1
    b = next(r for r in doc["rows"] if r["pattern"] == "\\B")
    assert b["pin"] == ["ok", "M(T(i:0,i:0)s:''T()D()T(T(i:0,i:0))NN)"] and b["minor"] == ["ok", "N"]
    assert hashlib.sha256((ROOT / minor / "re.json").read_bytes()).hexdigest() == PIN.SEMANTICS_DIVERGENCE[minor]["re"]
    assert doc["counts"]["rows"] == len(doc["rows"]) and doc["counts"]["message_only"] == len(doc["message_only"])


def test_generator_refuses_another_minor_and_a_wrong_pin():
    r = O.run_python(O.oracle("3.12"), [str(GEN), "--minor", "3.13"], timeout=60)
    assert r.returncode == 2 and "refuses: asked for CPython 3.13, running 3.12" in r.stderr
    r = O.run_python(O.oracle("3.14"), [str(GEN), "--minor", "3.12"], timeout=60)
    assert r.returncode == 2 and "running 3.14" in r.stderr
    # the pin interpreter must be 3.14.7 with sre MAGIC 20230612: 3.12 as the "pin" is refused
    r = O.run_python(O.oracle("3.12"), [str(GEN), "--minor", "3.12", "--pin-python", " ".join(O.oracle("3.12"))],
                     timeout=60)
    assert r.returncode == 2 and "is not CPython 3.14.7" in r.stderr


_SPAWN_CALLS = {("subprocess", a) for a in ("run", "Popen", "call", "check_call", "check_output", "getoutput",
                                             "getstatusoutput")} \
    | {("os", a) for a in ("system", "popen", "execv", "execvp", "spawnv", "spawnvp", "startfile")}


def uncapped_spawns(src: str) -> list[str]:
    """Every direct process spawn in `src` (a `subprocess.*` / `os.*` call): the generator's children must ALL go
    through `spawn.run_capped` (the 1 GiB Job Object / rlimit, the output budget, the timeout)."""
    import ast
    out = []
    for n in ast.walk(ast.parse(src)):
        f = getattr(n, "func", None)
        if isinstance(n, ast.Call) and isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) \
                and (f.value.id, f.attr) in _SPAWN_CALLS:
            out.append(f"line {n.lineno}: {f.value.id}.{f.attr}")
        if isinstance(n, (ast.Import, ast.ImportFrom)) and any(a.name == "subprocess" for a in n.names) \
                or isinstance(n, ast.ImportFrom) and n.module == "subprocess":
            out.append(f"line {n.lineno}: imports subprocess")
    return out


def test_generator_spawns_only_through_run_capped():
    """r1 S3: every child of the generator (the outcome programs AND the pin-identity probe) is capped."""
    assert uncapped_spawns(GEN.read_text(encoding="utf-8")) == []


def test_uncapped_probe_is_red():
    """CONTROL (r1 S3): the pre-fix identity probe (`subprocess.run([*cmd, "-c", ...], timeout=60)`) planted back -> the
    scan names the import and the call."""
    src = GEN.read_text(encoding="utf-8")
    planted = src.replace("import random\n", "import random\nimport subprocess\n", 1) \
        + '\n\ndef _probe(cmd):\n    return subprocess.run([*cmd, "-c", "pass"], timeout=60)\n'
    found = uncapped_spawns(planted)
    assert len(found) == 2 and found[0].endswith("imports subprocess") and found[1].endswith("subprocess.run"), found


def test_byte_flip_control_is_red(tmp_path):
    """A re-signed-less copy: one byte of 3.12/re.json flipped -> --check RED naming the file; the fail-closed lookup
    refuses the list on its sha."""
    import shutil
    root = tmp_path / "root"
    shutil.copytree(ROOT, root)
    p = root / "3.12" / "re.json"
    b = bytearray(p.read_bytes())
    b[40] ^= 0x01
    p.write_bytes(bytes(b))
    r = O.run_python(O.oracle("3.12"), [str(GEN), "--minor", "3.12", "--check", "--pin-python", _pin_cmd(),
                                        "--out-root", str(root)], timeout=900)
    assert r.returncode == 1 and "3.12" in r.stderr and "differs from the regenerated bytes" in r.stderr, r.stderr
    import pythscribe._semantics as sem
    with pytest.raises(sem.MissingDivergenceList, match="sha256"):
        sem.divergence_files("3.12", ["re"], root=root)


# ------------------------------------------------------------------ the comparator controls (run under py -3.12)
MUTANT_DRIVER = r'''
import importlib.util, json, sys
spec = importlib.util.spec_from_file_location("g", sys.argv[1]); g = importlib.util.module_from_spec(spec); spec.loader.exec_module(g)
pin_cmd = sys.argv[2].split()
mode = sys.argv[3]
cases = g.corpus()
if mode == "c58":
    # CONTROL C-58: "either side raised" counts as equal
    def differs(pin, minor):
        if pin[0] == "err" or minor[0] == "err":
            return False
        return pin[1] != minor[1]
    doc = g.generate("3.12", pin_cmd, cases, differs_fn=differs)
elif mode == "c70a":
    # CONTROL C-70 (a): the kind keyed on type(e).__name__ (no contract)
    def differs(pin, minor):
        if pin[0] != minor[0]:
            return True
        if pin[0] == "ok":
            return pin[1] != minor[1]
        return pin[1] != minor[1] or pin[2] != minor[2]
    doc = g.generate("3.12", pin_cmd, cases, differs_fn=differs)
    pin = g.run_outcomes(pin_cmd, cases); here = g.run_outcomes([sys.executable], cases)
    doc["both_raise_error"] = sum(1 for a, b in zip(pin, here) if a[0] == "err" and b[0] == "err"
                                  and g.contract(a[1]) == g.contract(b[1]) and a[1] != b[1] and a[2] == b[2])
elif mode == "c70b":
    # CONTROL C-70 (b): message-only differences written as rows (the fixture pair: same kind + position, texts x vs y)
    fixture = [("search", "(", "", "a", None)]
    pin = g.run_outcomes(pin_cmd, fixture); here = g.run_outcomes([sys.executable], fixture)
    a, b = pin[0], here[0]
    assert a[0] == b[0] == "err" and g.contract(a[1]) == g.contract(b[1]) and a[2] == b[2], (a, b)
    a2, b2 = list(a), list(b); a2[3], b2[3] = "'x'", "'y'"
    real = {"rows": g.differs(a2, b2), "message_only": g.message_only(a2, b2)}
    mutant_rows = g.differs(a2, b2) or g.message_only(a2, b2)
    doc = {"real": real, "mutant_writes_as_row": mutant_rows}
else:
    doc = g.generate("3.12", pin_cmd, cases)
print(json.dumps(doc, ensure_ascii=True))
'''


def _mutant(mode: str) -> dict:
    r = O.run_python(O.oracle("3.12"), ["-c", MUTANT_DRIVER, str(GEN), _pin_cmd(), mode], timeout=900)
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.splitlines()[-1])


def test_c58_either_side_raised_as_equal_is_red():
    """CONTROL C-58: the shortcut comparator drops the `\\z` row (3.12 raises, the pin returns) while the `\\B` rows
    (both return, different value) stay -- the control isolates the exception arm."""
    real = _mutant("real")
    mut = _mutant("c58")
    keys_real = {(r["op"], r["pattern"], r["subject"]) for r in real["rows"]}
    keys_mut = {(r["op"], r["pattern"], r["subject"]) for r in mut["rows"]}
    assert ("search", "a\\z", "a") in keys_real and ("search", "a\\z", "a") not in keys_mut
    assert ("search", "\\B", "") in keys_mut and ("search", "(?a)\\B", "") in keys_mut
    assert len(mut["rows"]) < len(real["rows"])


def test_c70a_kind_keyed_on_class_name_is_red():
    """CONTROL C-70 (a): keyed on the class name, every corpus case raising re.error on both minors (`error` on 3.12,
    `PatternError` on 3.14) becomes a row; the count equals the number of such cases, computed from the same run."""
    real = _mutant("real")
    mut = _mutant("c70a")
    assert mut["both_raise_error"] > 10
    assert len(mut["rows"]) == len(real["rows"]) + mut["both_raise_error"]


def test_c70b_message_only_written_as_rows_is_red():
    """CONTROL C-70 (b): the fixture pair (same kind contract and position, texts x vs y) is `message_only` for the real
    comparator and never a row; a comparator that writes it as a row is the mutant."""
    d = _mutant("c70b")
    assert d["real"] == {"rows": False, "message_only": True}
    assert d["mutant_writes_as_row"] is True
