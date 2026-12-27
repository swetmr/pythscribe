"""609b — the lifted A.11 class `coroutine-as-value`: coroutine objects, differential against CPython 3.14.

Plan: `plans/PLAN_609b.md`. A module with coroutine-protocol evidence (boundary.rs B4 — THE switch)
compiles every coroutine function to a CPython coroutine object (runtime.js `PyCoroutine`, THE
authority, built on the 609a generator machinery). Every program here drives coroutines with
`.send` / `.throw` / `.close` and is run THREE ways — `pyths run` (the shipped inline runtime),
`pyths compile` + node against the package runtime (`runtime/src`), and `py -3.14` — and both
PythScribe outputs must equal CPython's line for line (the SPOTs of `_gen_609b.SPOTS`, and the PBT
family `drive_program`: random await trees over coroutines / `types.coroutine` generators / user
`__await__` objects under random send / throw / close schedules).

Paired negative controls (anti-vacuity):
  * each runtime authority has a one-site MUTANT applied to a COPY of `runtime/src`; the same
    differential must then DIFFER from CPython (`test_mutant_runtime_goes_red`);
  * the protocol switch: the evidence line flips the emission from the JS `async function` to the
    coroutine form, and back when it is removed (`test_protocol_switch_is_the_evidence`);
  * the residual refusal is a loud compile-time error naming the construct, and its admitted twin
    compiles (`test_residual_refusal_and_twin`).

Env: PYTHSCRIBE_PYTHS (the compiler; otherwise `pythscribe.build.find_pyths`), PYTHS_ORACLE_PYTHON
(default `py -3.14` on Windows), node on PATH. PYTHSCRIBE_REQUIRE_ORACLE=1 turns a missing
prerequisite into a failure (conftest.gate).
"""
from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import gate, gate_node
from pythscribe.build import BuildError, find_pyths

import _gen_609b as G
import _gen_609b_r1 as R1

REPO = Path(__file__).resolve().parents[2]
RUNTIME_ROOT = REPO / "runtime"


def _pyths() -> Path:
    try:
        return find_pyths()
    except BuildError as e:
        gate(False, f"pyths compiler required ({e})")
        raise  # unreachable


def _oracle() -> list[str]:
    raw = os.environ.get("PYTHS_ORACLE_PYTHON") or ("py -3.14" if sys.platform == "win32" else "python3.14")
    cmd = [raw] if Path(raw).is_file() else shlex.split(raw)
    try:
        v = subprocess.run([*cmd, "-c", "import sys; print(sys.version_info[0], sys.version_info[1])"],
                           capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        gate(False, f"CPython 3.14 oracle required (PYTHS_ORACLE_PYTHON={raw!r}: {e})")
        raise  # unreachable
    gate(v.returncode == 0 and v.stdout.split() == ["3", "14"],
         f"CPython 3.14 oracle required (PYTHS_ORACLE_PYTHON={raw!r} answered {v.stdout!r})")
    return cmd


def _run(argv, cwd: Path) -> subprocess.CompletedProcess:
    env = os.environ | {"PYTHS_NO_CACHE": "1", "PYTHONIOENCODING": "utf-8", "PYTHONHASHSEED": "0"}
    return subprocess.run([str(a) for a in argv], cwd=str(cwd), env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=180)


def _compile_against(pyths: Path, src: Path, runtime_root: Path, out: Path) -> str:
    """`pyths compile` + rewrite the runtime specifiers onto `runtime_root` (a `runtime/` tree:
    `src/` + the root `asyncio.js`). Returns the emitted JS (before the rewrite)."""
    r = _run([pyths, "compile", src, "-o", out], src.parent)
    assert r.returncode == 0, f"compile failed:\n{r.stdout}\n{r.stderr}"
    emitted = out.read_text(encoding="utf-8")
    src_uri = (runtime_root / "src").resolve().as_uri()
    js = emitted.replace('from "pyths-runtime/asyncio"', f'from "{runtime_root.resolve().as_uri()}/asyncio.js"')
    js = js.replace('from "pyths-runtime"', f'from "{src_uri}/index.js"')
    # #534 C6: the CR link prologue is a side-effect import (`import "pyths-runtime/crm/<f>";`);
    # normalise it to the `from` form so the rewrite below resolves it like every other subpath
    js = re.sub(r'^import "pyths-runtime/', 'import {} from "pyths-runtime/', js, flags=re.M)
    js = re.sub(r'from "pyths-runtime/([^"]+)"', lambda m: f'from "{src_uri}/{m.group(1)}.js"', js)
    out.write_text(js, encoding="utf-8")
    return emitted


def _diffs(cpy: str, got: str) -> list[str]:
    a, b = cpy.splitlines(), got.splitlines()
    out = []
    for i in range(max(len(a), len(b))):
        x = a[i] if i < len(a) else "<missing>"
        y = b[i] if i < len(b) else "<missing>"
        if x != y:
            out.append(f"line {i + 1}\n  CPython   : {x[:300]}\n  PythScribe: {y[:300]}")
    return out


PROGRAMS = {
    **G.SPOTS,
    **{f"drive_{s}": G.drive_program(s, 40) for s in (1, 2, 3, 4, 5, 6)},
    # 609b review r1 (reviews/609b_review_r1_fable.md): B1 / B2 / S2 / S3 / S4 SPOTs
    **R1.R1,
}
# r1 S1: a documented LOUD deviation, pinned (not a CPython differential)
LOUD = {name: (R1.R1_LOUD[name], R1.R1_LOUD_EXPECTED[name]) for name in R1.R1_LOUD}


@pytest.mark.parametrize("name", sorted(PROGRAMS))
def test_shipped_paths_match_cpython(name: str, tmp_path: Path):
    """`pyths run` (inline runtime) AND `pyths compile` + node (package runtime) == CPython 3.14."""
    pyths = _pyths()
    oracle = _oracle()
    gate_node()
    src = tmp_path / f"{name}.py"
    src.write_text(PROGRAMS[name], encoding="utf-8")
    py = _run([*oracle, "-X", "utf8", src], tmp_path)
    assert py.returncode == 0, f"the oracle failed on the program:\n{py.stderr[-2000:]}"
    # the r1 SPOTs are short pinned witnesses (one behaviour each); never empty
    assert len(py.stdout.splitlines()) >= (1 if name.startswith("r1_") else 8), "an empty differential proves nothing"

    run = _run([pyths, "run", src], tmp_path)
    assert run.returncode == 0, f"pyths run failed:\n{run.stdout[-1500:]}\n{run.stderr[-3000:]}"
    d = _diffs(py.stdout, run.stdout)
    assert not d, f"`pyths run` diverges from CPython at {len(d)} line(s):\n" + "\n".join(d[:12])

    out = tmp_path / f"{name}.mjs"
    emitted = _compile_against(pyths, src, RUNTIME_ROOT, out)
    assert "__pyCoroDef" in emitted, "the program must compile in coroutine protocol mode"
    node = _run(["node", out], tmp_path)
    assert node.returncode == 0, f"compiled program failed under node:\n{node.stderr[-3000:]}"
    d = _diffs(py.stdout, node.stdout)
    assert not d, f"`pyths compile` diverges from CPython at {len(d)} line(s):\n" + "\n".join(d[:12])


# (file under runtime/, original text, mutant text, program) — each mutant breaks ONE authority.
MUTANTS = {
    "reuse_check": ("src/runtime.js",
                    '        if (st === __PY_CO_DONE) throw new RuntimeError("cannot reuse already awaited coroutine");\n',
                    "", "spot_protocol"),
    "just_started_check": ("src/runtime.js",
                           "        if (kind === 0 && st === __PY_CO_CREATED && a !== null && a !== undefined) {",
                           "        if (false) {", "spot_protocol"),
    "already_executing": ("src/runtime.js",
                          '        if (st === __PY_CO_RUNNING) throw new ValueError("coroutine already executing");\n'
                          '        if (st === __PY_CO_DONE) throw',
                          "        if (st === __PY_CO_DONE) throw", "spot_protocol"),
    "throw_raw_args": ("src/runtime.js",
                       "(st === __PY_CO_SUSPENDED ? __pyGenThrowPayload(this._g, a, b, c) : __pyThrowExc(a, b, c))",
                       "__pyThrowExc(a, b, c)", "spot_awaitables"),
    "close_kind_text": ("src/runtime.js", 'v = __pyGenCloseCore(this._g, "coroutine");',
                        'v = __pyGenCloseCore(this._g, "generator");', "spot_awaitables"),
    "being_awaited": ("src/runtime.js",
                      "    if (co !== undefined && co === x && (co._st === __PY_CO_SUSPENDED || co._drv)) {",
                      "    if (false) {", "spot_awaitables"),
    "pep479": ("src/runtime.js", "            if (__pyIsStopIter(e)) {\n                const re = new RuntimeError(\"coroutine raised StopIteration\");",
               "            if (false) {\n                const re = new RuntimeError(\"coroutine raised StopIteration\");",
               "spot_protocol"),
    "cr_await": ("src/runtime.js", "        return ad.src !== undefined ? ad.src : ad.inner;", "        return null;",
                 "spot_awaitables"),
    "types_coroutine_flag": ("src/stdlib/types.js", "        func.prototype.__pyitercoro__ = true; // the CO_ITERABLE_COROUTINE flag\n",
                             "", "spot_awaitables"),
    "anext_end": ("src/runtime.js", "        if (__pyIsStopAsync(e)) return __pyAnext.END;", "", "spot_async_for_with"),
    "promise_driver_value": ("src/runtime.js",
                             "            if (r.done) { resolve(r.value === undefined ? null : r.value); return; }",
                             "            if (r.done) { resolve(null); return; }", "spot_asyncio"),
    "coroutine_type": ("src/runtime.js",
                       "    if (v.__pycoro__ !== undefined) return v.__pycoro__ === v ? __pyCoroutineType : __pyTypeOf(v);",
                       "", "spot_protocol"),
    # ---- review r1 ----
    "r1_s1_driver_parked": ("src/runtime.js", "    if (co._drv && co._st !== __PY_CO_DONE) {", "    if (false) {",
                            "r1_s1_driver_parked"),
    "r1_s3_done_before_drv": ("src/runtime.js",
                              '            if (this._st === __PY_CO_DONE) { bad(new RuntimeError("cannot reuse already awaited coroutine")); return; }\n',
                              "", "r1_s3_rerun"),
    "r1_s4_send_arity": ("src/runtime.js", "        if (arguments.length !== 1) {\n            throw new TypeError_(`coroutine.send()",
                         "        if (false) {\n            throw new TypeError_(`coroutine.send()", "r1_s4_noargs"),
    "drive_delegation": ("src/runtime.js",
                         "        return this._suspended(__pyFnCall(__pyExcHost(this.inner._step), this.inner, 0, v === undefined ? null : v));",
                         "        return this._suspended(__pyFnCall(__pyExcHost(this.inner._step), this.inner, 0, null));", "drive_1"),
    "await_wrapper_next": ("src/runtime.js",
                           "    next(v) { return __pyFnCall(__pyExcHost(this._c._step), this._c, 0, v === undefined ? null : v); }",
                           "    next(v) { return __pyFnCall(__pyExcHost(this._c._step), this._c, 0, null); }", "spot_awaitables"),
}


@pytest.mark.parametrize("mutant", sorted(MUTANTS))
def test_mutant_runtime_goes_red(mutant: str, tmp_path: Path):
    """The paired negative control: a one-site mutant of a coroutine authority makes the SAME
    differential diverge from CPython (the program discriminates the authority)."""
    pyths = _pyths()
    oracle = _oracle()
    gate_node()
    rel, old, new, prog = MUTANTS[mutant]
    rt = tmp_path / "rt"
    shutil.copytree(RUNTIME_ROOT / "src", rt / "src",
                    ignore=shutil.ignore_patterns("*.test.mjs", "*.map", "fixtures"))
    shutil.copy(RUNTIME_ROOT / "asyncio.js", rt / "asyncio.js")
    target = rt / rel
    text = target.read_text(encoding="utf-8")
    assert text.count(old) == 1, f"mutant anchor drifted in runtime/{rel}: {old!r}"
    target.write_text(text.replace(old, new), encoding="utf-8")

    src = tmp_path / f"{prog}.py"
    src.write_text(LOUD[prog][0] if prog in LOUD else PROGRAMS[prog], encoding="utf-8")
    py = _run([*oracle, "-X", "utf8", src], tmp_path)
    assert py.returncode == 0, py.stderr[-1500:]
    expected = LOUD[prog][1] if prog in LOUD else py.stdout
    out = tmp_path / f"{prog}.mjs"
    _compile_against(pyths, src, rt, out)
    node = _run(["node", out], tmp_path)
    d = _diffs(expected, node.stdout) if node.returncode == 0 else ["the mutant crashed"]
    assert d, f"mutant {mutant} left the differential GREEN — the control is vacuous"


ASYNC_BODY = (
    "import asyncio\n"
    "async def leaf(n):\n    await asyncio.sleep(0)\n    return n + 1\n"
    "async def main():\n    return await leaf(1)\n"
    "print(asyncio.run(main()))\n"
)
EVIDENCE = ("async def ev(n):\n    return n\nc = ev(5)\ntry:\n    c.send(None)\n"
            "except StopIteration as e:\n    print('value', e.value)\n")


def test_protocol_switch_is_the_evidence(tmp_path: Path):
    """THE switch (boundary.rs B4): without coroutine-protocol evidence an `async def` stays a JS
    `async function` (the unchanged await path); the evidence line flips the SAME module to the
    coroutine form; both match CPython."""
    pyths = _pyths()
    oracle = _oracle()
    gate_node()
    for label, src_text, protocol in (("plain", ASYNC_BODY, False), ("evidence", ASYNC_BODY + EVIDENCE, True)):
        src = tmp_path / f"{label}.py"
        src.write_text(src_text, encoding="utf-8")
        out = tmp_path / f"{label}.mjs"
        emitted = _compile_against(pyths, src, RUNTIME_ROOT, out)
        assert ("__pyCoroDef" in emitted) is protocol, f"{label}: protocol mode must be {protocol}"
        # the JS form: since excm46 an `async def` is `function leaf(...)` whose body is an `async` arrow run by
        # `__pyExcRun` (the exception-context frame); the coroutine form is the generator `function* leaf`
        js_form = "export function leaf(" in emitted and "__pyExcRun(async" in emitted
        assert js_form is (not protocol), f"{label}: the JS form must be {not protocol}"
        assert ("export function* leaf(" in emitted) is protocol, f"{label}: the generator form must be {protocol}"
        py = _run([*oracle, "-X", "utf8", src], tmp_path)
        node = _run(["node", out], tmp_path)
        assert node.returncode == 0, node.stderr[-2000:]
        assert not _diffs(py.stdout, node.stdout), (label, py.stdout, node.stdout)


def test_residual_refusal_and_twin(tmp_path: Path):
    """In protocol mode an `await` inside a comprehension of a coroutine function is a LOUD
    compile-time refusal naming the construct; the same body in a module without evidence compiles
    (the JS form handles it) and matches CPython."""
    pyths = _pyths()
    oracle = _oracle()
    gate_node()
    body = ("import asyncio\nasync def h(x):\n    return x * 10\n"
            "async def g():\n    return [await h(x) for x in range(3)]\n")
    refused = tmp_path / "refused.py"
    refused.write_text(body + "c = g()\ntry:\n    c.send(None)\nexcept StopIteration as e:\n    print(e.value)\n",
                       encoding="utf-8")
    r = _run([pyths, "compile", refused, "-o", tmp_path / "refused.mjs"], tmp_path)
    assert r.returncode != 0, "the residual construct must be refused"
    err = r.stdout + r.stderr
    assert "boundary:coroutine-as-value" in err and "inside a comprehension" in err and "see the coverage policy in docs/known-limitations.md" in err, err
    assert "panicked" not in err
    twin = tmp_path / "twin.py"
    twin.write_text(body + "print(asyncio.run(g()))\n", encoding="utf-8")
    out = tmp_path / "twin.mjs"
    _compile_against(pyths, twin, RUNTIME_ROOT, out)
    py = _run([*oracle, "-X", "utf8", twin], tmp_path)
    node = _run(["node", out], tmp_path)
    assert node.returncode == 0 and not _diffs(py.stdout, node.stdout), (py.stdout, node.stdout, node.stderr[-800:])


def test_send_driven_promise_is_loud(tmp_path: Path):
    """A coroutine driven by `.send()` that awaits a JavaScript Promise (asyncio / a JS async API)
    cannot be driven synchronously: a LOUD NotImplementedError naming the construct, never the
    Promise handed back as a value."""
    pyths = _pyths()
    gate_node()
    src = tmp_path / "p.py"
    src.write_text("import asyncio\nasync def f():\n    await asyncio.sleep(0)\nc = f()\nc.send(None)\n",
                   encoding="utf-8")
    run = _run([pyths, "run", src], tmp_path)
    assert run.returncode != 0
    assert "NotImplementedError" in run.stderr and "JavaScript Promise" in run.stderr, run.stderr[-1500:]


@pytest.mark.parametrize("name", sorted(LOUD))
def test_r1_loud_deviation_pinned(name: str, tmp_path: Path):
    """609b r1 S1: a Python `.send()` on a coroutine the Promise driver owns raises RuntimeError (loud,
    naming the construct) and the driver still finishes the coroutine — both shipped paths, pinned."""
    pyths = _pyths()
    gate_node()
    src_text, expected = LOUD[name]
    src = tmp_path / f"{name}.py"
    src.write_text(src_text, encoding="utf-8")
    run = _run([pyths, "run", src], tmp_path)
    assert run.returncode == 0 and run.stdout == expected, (run.stdout, run.stderr[-1500:])
    out = tmp_path / f"{name}.mjs"
    _compile_against(pyths, src, RUNTIME_ROOT, out)
    node = _run(["node", out], tmp_path)
    assert node.returncode == 0 and node.stdout == expected, (node.stdout, node.stderr[-1500:])


def test_r1_undetected_flow_is_loud_and_names_it(tmp_path: Path):
    """609b r1 S2: a coroutine driven through a flow the compiler cannot follow (a container element)
    stays the eager JS form; its `.send()` is a LOUD AttributeError that names the construct."""
    pyths = _pyths()
    gate_node()
    src = tmp_path / "flow.py"
    src.write_text("async def f():\n    return 1\ncs = [f()]\ncs[0].send(None)\n", encoding="utf-8")
    run = _run([pyths, "run", src], tmp_path)
    assert run.returncode != 0
    assert "AttributeError" in run.stderr and "a flow the compiler cannot follow" in run.stderr, run.stderr[-1500:]
