"""609c V5 / V5x — the ONE static-lowering rule (I7), the cross-build net (I7′), the build (D5)
and the incremental cache key, through the SHIPPED CLI (spec 15-10-26-lib-builtin-subclass).

A "prebuilt" module is compiled ALONE (`pyths compile lib.ps`, no project): its build has no list
subclass, so it keeps the `len(xs: list)` -> `xs.length` lowering and REGISTERS "assumes no
subclass of list" at load. Rows:
  (i)    prebuilt loaded, then `class L(list)` with `__len__` -> `cross-build:builtin-subclass`
  (ii)   the subclass created in an EARLIER-evaluated module, then the prebuilt -> the error
  (iii)  a dynamic `import()` of the prebuilt after the subclass -> the error
  (iv)   a prebuilt with no fact-dependent lowering -> no registration line, no error
  (v)    a subclass of ANOTHER base -> no error
  (vi)   the prebuilt loaded through one runtime copy, the subclass created through another
         (two module instances of the runtime) -> the error (ONE process-wide registry)
  (vii)  cache: compiled + cached with the fact false, then the project gains `class L(list)` ->
         the cached JS is not served; the module re-emits the dispatching form -> 7
  (viii) ONE project (pyths.toml): `class L(list)` in a.ps, `len(xs: list)` in b.ps -> no error, 7
  (ix)   a module defining `class X(React.Component)`-style host base sets no fact
Paired controls (TEST BUILDS, `--features pyths_cli/test-faults`, `pyths --test-fault NAME`):
  (d) js_609c_no_registration     -> (i) prints the C-S12 value 1 (RED for the net)
  (g) js_609c_cache_no_facts      -> (vii) serves the stale `xs.length` JS: 1
  (h) js_609c_per_module_facts    -> (viii) raises the cross-build error
  (i) js_609c_host_base_is_builtin -> (ix) the host-base module's sibling changes emission
  (a) js_609c_unkey_len_length    -> a subclass-in-build row emits `.length`: 1
  (V8 i') js_609c_registration_always -> a module with no fact-dependent lowering registers
Env: PYTHSCRIBE_PYTHS (the release compiler), PYTHSCRIBE_PYTHS_TEST_FAULTS (a test-faults build; the
control rows are skipped -- never silently passed -- without it, unless PYTHSCRIBE_REQUIRE_ORACLE=1).
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

from conftest import gate, gate_node
from pythscribe.build import BuildError, find_pyths

REPO = Path(__file__).resolve().parents[2]
RUNTIME = (REPO / "runtime" / "src").resolve()

LIB = "def ln(xs: list) -> int:\n    return len(xs)\n"
SUB = "class L(list):\n    def __len__(self):\n        return 7\n"


def _pyths() -> Path:
    try:
        return find_pyths()
    except BuildError as e:
        gate(False, f"pyths compiler required ({e})")
        raise


def _faults() -> Path | None:
    # the name scripts/pip_suite_gate.sh exports (C7 B16: this read PYTHSCRIBE_PYTHS_FAULTS, which the gate never sets)
    p = os.environ.get("PYTHSCRIBE_PYTHS_TEST_FAULTS") or str(
        REPO / "target" / "test-faults" / "release" / ("pyths.exe" if os.name == "nt" else "pyths"))
    if Path(p).is_file():
        return Path(p)
    gate(False, f"a test-faults pyths build (PYTHSCRIBE_PYTHS_TEST_FAULTS) is required for the paired controls: {p}")
    return None


def _run(argv, cwd, env=None):
    e = os.environ | {"PYTHS_NO_CACHE": "1", **(env or {})}
    return subprocess.run([str(a) for a in argv], cwd=str(cwd), env=e, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=60)


def _rewire(js: Path, runtime: Path = RUNTIME) -> None:
    base = runtime.as_uri()
    t = js.read_text(encoding="utf-8")
    t = t.replace('from "pyths-runtime"', f'from "{base}/index.js"')
    # #534 C6: the CR link prologue is a side-effect import (`import "pyths-runtime/crm/<f>";`);
    # normalise it to the `from` form so the rewrite below resolves it like every other subpath
    t = re.sub(r'^import "pyths-runtime/', 'import {} from "pyths-runtime/', t, flags=re.M)
    t = re.sub(r'from "pyths-runtime/([^"]+)"', lambda m: f'from "{base}/{m.group(1)}.js"', t)
    js.write_text(t, encoding="utf-8")


def _compile(pyths, src: Path, *extra, fault: str | None = None, env=None):
    out = src.with_suffix(".js")
    argv = [pyths, *(["--test-fault", fault] if fault else []), "compile", src, "-o", out, "--no-dts",
            "--target", "js", *extra]
    r = _run(argv, src.parent, env)
    assert r.returncode == 0, f"compile {src.name} failed:\n{r.stdout}\n{r.stderr}"
    _rewire(out)
    return out


def _node(entry: Path):
    return _run(["node", entry], entry.parent)


def _prebuilt(tmp: Path, pyths, fault=None, src=LIB):
    d = tmp / "prebuilt"
    d.mkdir()
    (d / "lib.ps").write_text(src, encoding="utf-8")
    return _compile(pyths, d / "lib.ps", fault=fault)


def test_prebuilt_registers_and_keeps_its_lowering(tmp_path):
    pyths = _pyths()
    js = _prebuilt(tmp_path, pyths).read_text(encoding="utf-8")
    assert "xs.length" in js, js
    assert '__pySubAssume(import.meta.url, ["list"]);' in js, js


def test_row_i_prebuilt_then_subclass_is_loud(tmp_path):
    pyths = _pyths()
    gate_node()
    lib = _prebuilt(tmp_path, pyths)
    main = tmp_path / "main.mjs"
    main.write_text(f'import {{ ln }} from "{lib.as_uri()}";\n'
                    f'import * as R from "{(RUNTIME / "index.js").as_uri()}";\n'
                    'class L extends R.__pySolidBase(R.__pyTypeList) { __len__() { return 7; } }\n'
                    'R.__pyClass(L, [R.__pyTypeList]); L.__name__ = "L";\n'
                    'console.log(ln(new L([1])));\n', encoding="utf-8")
    r = _node(main)
    assert r.returncode != 0 and "cross-build:builtin-subclass" in r.stderr, r.stdout + r.stderr
    assert "recompile lib.js in the same build" in r.stderr, r.stderr


def test_row_ii_subclass_first_then_prebuilt_is_loud(tmp_path):
    pyths = _pyths()
    gate_node()
    lib = _prebuilt(tmp_path, pyths)
    a = tmp_path / "a.ps"
    a.write_text(SUB, encoding="utf-8")
    ajs = _compile(pyths, a)
    main = tmp_path / "main.mjs"
    # ESM evaluation order: a (the subclass) BEFORE the prebuilt
    main.write_text(f'import {{ L }} from "{ajs.as_uri()}";\nimport {{ ln }} from "{lib.as_uri()}";\n'
                    'console.log(ln(new L([1])));\n', encoding="utf-8")
    r = _node(main)
    assert r.returncode != 0 and "cross-build:builtin-subclass" in r.stderr, r.stdout + r.stderr


def test_row_iii_dynamic_import_after_subclass_is_loud(tmp_path):
    pyths = _pyths()
    gate_node()
    lib = _prebuilt(tmp_path, pyths)
    a = tmp_path / "a.ps"
    a.write_text(SUB, encoding="utf-8")
    ajs = _compile(pyths, a)
    main = tmp_path / "main.mjs"
    main.write_text(f'import {{ L }} from "{ajs.as_uri()}";\nnew L([1]);\n'
                    f'const m = await import("{lib.as_uri()}");\nconsole.log(m.ln(new L([1])));\n',
                    encoding="utf-8")
    r = _node(main)
    assert r.returncode != 0 and "cross-build:builtin-subclass" in r.stderr, r.stdout + r.stderr


def test_row_iv_no_fact_dependent_lowering_no_registration(tmp_path):
    pyths = _pyths()
    gate_node()
    lib = _prebuilt(tmp_path, pyths, src="def ln(xs):\n    return len(xs)\n")
    assert "__pySubAssume" not in lib.read_text(encoding="utf-8")
    a = tmp_path / "a.ps"
    a.write_text(SUB, encoding="utf-8")
    ajs = _compile(pyths, a)
    main = tmp_path / "main.mjs"
    main.write_text(f'import {{ ln }} from "{lib.as_uri()}";\nimport {{ L }} from "{ajs.as_uri()}";\n'
                    'console.log(ln(new L([1])));\n', encoding="utf-8")
    r = _node(main)
    assert r.returncode == 0 and r.stdout.strip() == "7", r.stdout + r.stderr


def test_row_v_subclass_of_another_base_no_error(tmp_path):
    pyths = _pyths()
    gate_node()
    lib = _prebuilt(tmp_path, pyths)
    main = tmp_path / "main.mjs"
    main.write_text(f'import {{ ln }} from "{lib.as_uri()}";\n'
                    f'import * as R from "{(RUNTIME / "index.js").as_uri()}";\n'
                    'class D extends R.__pySolidBase(R.__pyTypeDict) {}\n'
                    'R.__pyClass(D, [R.__pyTypeDict]); D.__name__ = "D";\n'
                    'console.log(ln([1, 2]));\n', encoding="utf-8")
    r = _node(main)
    assert r.returncode == 0 and r.stdout.strip() == "2", r.stdout + r.stderr


def test_row_vi_two_runtime_copies_share_one_registry(tmp_path):
    pyths = _pyths()
    gate_node()
    import shutil
    copy2 = tmp_path / "copy2"
    shutil.copytree(RUNTIME, copy2 / "src")
    lib = _prebuilt(tmp_path, pyths)  # imports runtime copy 1
    main = tmp_path / "main.mjs"
    main.write_text(f'import {{ ln }} from "{lib.as_uri()}";\n'
                    f'import * as R2 from "{(copy2 / "src" / "index.js").as_uri()}";\n'
                    'class L extends R2.__pySolidBase(R2.__pyTypeList) { __len__() { return 7; } }\n'
                    'R2.__pyClass(L, [R2.__pyTypeList]);\n', encoding="utf-8")
    r = _node(main)
    assert r.returncode != 0 and "cross-build:builtin-subclass" in r.stderr, r.stdout + r.stderr


def _project(tmp: Path) -> Path:
    d = tmp / "proj"
    d.mkdir()
    (d / "pyths.toml").write_text("", encoding="utf-8")
    (d / "a.ps").write_text(SUB, encoding="utf-8")
    (d / "b.ps").write_text(LIB + "from .a import L\nprint(ln(L([1])))\n", encoding="utf-8")
    return d


def _fix_sibling_imports(js: Path) -> None:
    """`from .a import L` compiles to `from "./a"` (a bundler resolves it); point node at a.js."""
    t = js.read_text(encoding="utf-8")
    js.write_text(re.sub(r'from "\./([A-Za-z_]\w*)"', r'from "./\1.js"', t), encoding="utf-8")


def test_row_viii_one_project_no_error(tmp_path):
    pyths = _pyths()
    gate_node()
    d = _project(tmp_path)
    _compile(pyths, d / "a.ps")
    bjs = _compile(pyths, d / "b.ps")
    t = bjs.read_text(encoding="utf-8")
    assert "xs.length" not in t and "__pySubAssume" not in t, t
    _fix_sibling_imports(bjs)
    r = _node(bjs)
    assert r.returncode == 0 and r.stdout.strip() == "7", r.stdout + r.stderr


def test_row_vii_cache_never_serves_across_facts(tmp_path):
    pyths = _pyths()
    gate_node()
    d = tmp_path / "proj"
    d.mkdir()
    (d / "pyths.toml").write_text("", encoding="utf-8")
    (d / "b.ps").write_text(LIB, encoding="utf-8")
    env = {"PYTHS_NO_CACHE": ""}
    del_env = {k: v for k, v in os.environ.items() if k != "PYTHS_NO_CACHE"}
    r1 = subprocess.run([str(pyths), "compile", str(d / "b.ps"), "-o", str(d / "b.js"), "--no-dts", "--target", "js"],
                        cwd=str(d), env=del_env, capture_output=True, text=True, timeout=60)
    assert r1.returncode == 0, r1.stderr
    assert "xs.length" in (d / "b.js").read_text(encoding="utf-8")
    (d / "a.ps").write_text(SUB, encoding="utf-8")  # the project gains a list subclass
    r2 = subprocess.run([str(pyths), "compile", str(d / "b.ps"), "-o", str(d / "b.js"), "--no-dts", "--target", "js"],
                        cwd=str(d), env=del_env, capture_output=True, text=True, timeout=60)
    assert r2.returncode == 0, r2.stderr
    t = (d / "b.js").read_text(encoding="utf-8")
    assert "xs.length" not in t and "pyLen(xs)" in t, t


def test_row_ix_host_base_sets_no_fact(tmp_path):
    pyths = _pyths()
    d = tmp_path / "proj"
    d.mkdir()
    (d / "pyths.toml").write_text("", encoding="utf-8")
    (d / "host.ps").write_text("from react import Component\nclass X(Component):\n    pass\n", encoding="utf-8")
    (d / "b.ps").write_text(LIB, encoding="utf-8")
    t = _compile(pyths, d / "b.ps").read_text(encoding="utf-8")
    assert "xs.length" in t, t


# ---- paired negative controls (test-faults build) ------------------------------------------
def test_control_d_no_registration_goes_silent(tmp_path):
    fb = _faults()
    if fb is None:
        pytest.skip("no test-faults build")
    gate_node()
    lib = _prebuilt(tmp_path, fb, fault="js_609c_no_registration")
    main = tmp_path / "main.mjs"
    main.write_text(f'import {{ ln }} from "{lib.as_uri()}";\n'
                    f'import * as R from "{(RUNTIME / "index.js").as_uri()}";\n'
                    'class L extends R.__pySolidBase(R.__pyTypeList) { __len__() { return 7; } }\n'
                    'R.__pyClass(L, [R.__pyTypeList]);\nconsole.log(ln(new L([1])));\n', encoding="utf-8")
    r = _node(main)
    assert r.returncode == 0 and r.stdout.strip() == "1", "control (d) must reproduce the silent C-S12 value"


def test_control_h_per_module_facts_raises(tmp_path):
    fb = _faults()
    if fb is None:
        pytest.skip("no test-faults build")
    gate_node()
    d = _project(tmp_path)
    _compile(fb, d / "a.ps", fault="js_609c_per_module_facts")
    bjs = _compile(fb, d / "b.ps", fault="js_609c_per_module_facts")
    assert "xs.length" in bjs.read_text(encoding="utf-8")
    _fix_sibling_imports(bjs)
    r = _node(bjs)
    assert r.returncode != 0 and "cross-build:builtin-subclass" in r.stderr, r.stdout + r.stderr


def test_control_g_cache_without_facts_serves_stale(tmp_path):
    fb = _faults()
    if fb is None:
        pytest.skip("no test-faults build")
    d = tmp_path / "proj"
    d.mkdir()
    (d / "pyths.toml").write_text("", encoding="utf-8")
    (d / "b.ps").write_text(LIB, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k != "PYTHS_NO_CACHE"}
    argv = [str(fb), "--test-fault", "js_609c_cache_no_facts", "compile", str(d / "b.ps"), "-o", str(d / "b.js"),
            "--no-dts", "--target", "js"]
    assert subprocess.run(argv, cwd=str(d), env=env, capture_output=True, timeout=60).returncode == 0
    (d / "a.ps").write_text(SUB, encoding="utf-8")
    assert subprocess.run(argv, cwd=str(d), env=env, capture_output=True, timeout=60).returncode == 0
    assert "xs.length" in (d / "b.js").read_text(encoding="utf-8"), "control (g): the stale JS must be served"


def test_control_i_host_base_as_builtin_changes_siblings(tmp_path):
    fb = _faults()
    if fb is None:
        pytest.skip("no test-faults build")
    d = tmp_path / "proj"
    d.mkdir()
    (d / "pyths.toml").write_text("", encoding="utf-8")
    (d / "host.ps").write_text("from react import Component\nclass X(Component):\n    pass\n", encoding="utf-8")
    (d / "b.ps").write_text(LIB, encoding="utf-8")
    t = _compile(fb, d / "b.ps", fault="js_609c_host_base_is_builtin").read_text(encoding="utf-8")
    assert "xs.length" not in t, "control (i): a host base counted as builtin flips the sibling's facts"


def test_control_a_unkeyed_row_emits_native(tmp_path):
    fb = _faults()
    if fb is None:
        pytest.skip("no test-faults build")
    gate_node()
    src = tmp_path / "m.ps"
    src.write_text(SUB + LIB + "print(ln(L([1])))\n", encoding="utf-8")
    good = _node(_compile(_pyths(), src))
    assert good.stdout.strip() == "7", good.stdout + good.stderr
    bad = _node(_compile(fb, src, fault="js_609c_unkey_len_length"))
    assert bad.stdout.strip() == "1", "control (a): an un-keyed LenLength row must give the C-S12 value"


def test_control_registration_always_is_detected(tmp_path):
    fb = _faults()
    if fb is None:
        pytest.skip("no test-faults build")
    src = tmp_path / "plain.ps"
    src.write_text("def ln(xs):\n    return len(xs)\n", encoding="utf-8")
    good = _compile(_pyths(), src).read_text(encoding="utf-8")
    bad = _compile(fb, src, fault="js_609c_registration_always").read_text(encoding="utf-8")
    assert "__pySubAssume" not in good and "__pySubAssume" in bad
