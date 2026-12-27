"""The dataframe demo's dependency contract, at its root.

ONE manifest per demo app (`examples/dataframe-engine/demo_deps.py`: `manifest(app)` = the app's framework + SHARED).
This file checks everything else against it, or generates it from it:

1. The contract, row by row (`contract_problems`):
   - `requirements.txt` == the manifest's non-framework specs, in order;
   - each framework's spec == its `pyproject.toml` extra, and `all` holds every framework;
   - every documented `pip install` line (README, both app docstrings, the `requirements.txt` comment) is one of the
     install lines the manifest derives, and each app's own line is in the README and in that app's docstring;
   - the third-party imports of each app's code path (AST, the whole tree, so an import inside a function counts)
     == the manifest's non-implicit modules; each implicit module (pyarrow) states why, and nothing imports it.
2. The refusal matrix, GENERATED: every app × (each package of manifest(app) missing, then all of them missing) ×
   the observables:
   - the path stops at start, before the handler;
   - exactly one message, the exact `demo_deps.refusal(app, names)`;
   - no traceback or ImportError;
   - the Gradio app imports no gradio before refusing;
   - Streamlit's page holds that one error and nothing else;
   - where the app runs as a script (Gradio; Streamlit with streamlit missing): exit status 1, the message once on
     stderr, nothing on stdout.
3. The paired controls, each RED on what it guards:
   - each manifest entry removed, one at a time (generated): the contract test goes RED;
   - an import the manifest does not declare goes RED;
   - the start-up check removed (`PYTHSCRIBE_E2_CONTROL=nocheck`): every matrix cell goes RED. On the Gradio and
     plain pyarrow cells, the r5 deep `ImportError` comes back at the handler's `pl.from_pandas` line. On the
     Streamlit pyarrow cell (the Codex r6 witness), the page dies with a `ModuleNotFoundError` traceback at
     `st.data_editor`, before any button.

A package is hidden in a child by a meta-path finder: `import` and `importlib.util.find_spec` both raise
`ModuleNotFoundError`, as they do for a package that is not installed, and polars' own lazy import of pyarrow then
sees no pyarrow.
"""
from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
import tomllib

import pytest

import _e2_frames as F
from conftest import gate, gate_import

sys.path.insert(0, str(F.EXAMPLE))
import demo_deps  # noqa: E402  (standard library only)

GRADIO_APP = F.EXAMPLE / "gradio_app" / "app.py"
STREAMLIT_APP = F.EXAMPLE / "streamlit_app" / "app.py"
APP_FILE = {"gradio": GRADIO_APP, "streamlit": STREAMLIT_APP, "plain": None}
# the code every app runs (the handler, kernels, the check, the trips loader, the join, the engine entries and what
# entries.py imports for its checks)
LOCAL = ("pipeline.py", "kernels.py", "demo_deps.py", "data.py", "align.py", "entries.py", "props.py")
LOCAL_MODULES = {"pipeline", "kernels", "demo_deps", "data", "align", "entries", "props"}
SELF = {"pythscribe"}  # the package itself: `pip install -e .` in every install line
DEEP_LINE = 'pl_phone = pl.from_pandas(df[["phone"]])'  # where the r5 handler raised (Gradio, plain)
# Streamlit without the check: the page itself fails to render, because st.data_editor needs pyarrow (as do
# streamlit's own requirements), so it raises before any button exists
ST_DEEP_LINE = 'edited = st.data_editor(pipeline.initial_table(), key="customers", hide_index=True, num_rows="fixed")'

PYTHS = os.environ.get("PYTHSCRIBE_PYTHS") or str(F.REPO / "target" / "release" / ("pyths.exe" if os.name == "nt" else "pyths"))


# ---------------------------------------------------------------- 1. the contract, row by row

def code_path(app: str) -> dict[str, str]:
    files = {n: (F.EXAMPLE / n).read_text(encoding="utf-8") for n in LOCAL}
    if APP_FILE[app]:
        files[APP_FILE[app].name] = APP_FILE[app].read_text(encoding="utf-8")
    return files


def third_party_imports(sources: dict[str, str]) -> set[str]:
    out = set()
    for src in sources.values():
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            else:
                continue
            out |= {n.split(".")[0] for n in names}
    return {n for n in out if n not in sys.stdlib_module_names and n not in LOCAL_MODULES | SELF | {"__future__"}}


def derived_install_line(man: dict, *apps: str) -> str:
    extras = ",".join(d.extra for a in apps for d in man[a] if d.extra)
    return f"pip install -e .{f'[{extras}]' if extras else ''} -r {demo_deps.REQUIREMENTS_TXT}"


def docs() -> dict[str, str]:
    return {"README.md": (F.EXAMPLE / "README.md").read_text(encoding="utf-8"),
            "gradio_app/app.py": ast.get_docstring(ast.parse(GRADIO_APP.read_text(encoding="utf-8"))),
            "streamlit_app/app.py": ast.get_docstring(ast.parse(STREAMLIT_APP.read_text(encoding="utf-8"))),
            "requirements.txt": (F.EXAMPLE / "requirements.txt").read_text(encoding="utf-8")}


def pyproject_extras() -> dict[str, list[str]]:
    return tomllib.loads((F.REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]["optional-dependencies"]


def contract_problems(man: dict, doc: dict[str, str], extras: dict[str, list[str]],
                      sources: dict[str, dict[str, str]]) -> list[str]:
    """[] iff requirements.txt, the extras, every install line and every import agree with `man` (app -> deps)."""
    probs = []
    req_rows = [l.strip() for l in doc["requirements.txt"].splitlines() if l.strip() and not l.lstrip().startswith("#")]
    for app, deps in man.items():
        shared = [d.spec for d in deps if not d.extra]
        if shared != req_rows:
            probs.append(f"{app}: requirements.txt rows {req_rows} != manifest {shared}")
        for d in deps:
            if d.extra and extras.get(d.extra) != [d.spec]:
                probs.append(f"{app}: pyproject extra [{d.extra}] = {extras.get(d.extra)} != manifest [{d.spec!r}]")
            if d.extra and d.spec not in extras.get("all", []):
                probs.append(f"{app}: pyproject extra [all] lacks {d.spec!r}")
            if d.implicit and not d.implicit.strip():
                probs.append(f"{app}: implicit {d.module} states no reason")
        imported = third_party_imports(sources[app])
        declared = {d.module for d in deps if not d.implicit}
        if imported != declared:
            probs.append(f"{app}: imports {sorted(imported)} != the manifest's imported modules {sorted(declared)}")
        for d in deps:
            if d.implicit and d.module in imported:
                probs.append(f"{app}: {d.module} is declared implicit but imported")
    allowed = {derived_install_line(man, a) for a in man} | {
        derived_install_line(man, *[a for a in man if any(d.extra for d in man[a])])} | {
        demo_deps.notebook_install_line(n) for n in demo_deps.NOTEBOOKS}
    for where, text in doc.items():
        for line in re.findall(r"pip install [^`\n]*", text):
            if line.rstrip() not in allowed:
                probs.append(f"{where}: install line {line!r} is not derived from the manifest")
    for app in man:
        want = derived_install_line(man, app)
        if want not in doc["README.md"]:
            probs.append(f"README.md: no install line for {app} ({want!r})")
        where = f"{app}_app/app.py"
        if where in doc and want not in doc[where]:
            probs.append(f"{where}: its docstring lacks its install line {want!r}")
    return probs


def real_inputs() -> tuple[dict, dict, dict, dict]:
    man = {a: demo_deps.manifest(a) for a in demo_deps.APPS}
    return man, docs(), pyproject_extras(), {a: code_path(a) for a in demo_deps.APPS}


def test_the_contract_agrees_row_by_row():
    man, doc, extras, sources = real_inputs()
    assert contract_problems(man, doc, extras, sources) == []
    assert demo_deps.APPS == ("gradio", "streamlit", "plain")
    assert [d.module for d in demo_deps.manifest("plain")] == ["pandas", "polars", "numpy", "pyarrow"]


def notebook_problems(notebooks: dict, readme: str, kernels: dict[str, str | None]) -> list[str]:
    """[] iff every notebook of the manifest exists with the kernelspec it names, its requirements file exists, and
    the README carries its install line and its kernel line; and every notebook in the folder is in the manifest."""
    probs = []
    for nb, spec in notebooks.items():
        if kernels.get(nb) != spec.kernel:
            probs.append(f"{nb}: kernelspec {kernels.get(nb)!r} != manifest {spec.kernel!r}")
        if not (F.REPO / spec.requirements).is_file():
            probs.append(f"{nb}: no requirements file {spec.requirements}")
        for line in (f"pip install -e . -r {spec.requirements}", f"python -m ipykernel install --user --name {spec.kernel}"):
            if line not in readme:
                probs.append(f"README.md: no line {line!r} for {nb}")
    for nb in kernels:
        if nb not in notebooks:
            probs.append(f"{nb}: a notebook of the folder that the manifest does not declare")
    return probs


def folder_kernels() -> dict[str, str | None]:
    return {p.name: json.loads(p.read_text(encoding="utf-8")).get("metadata", {}).get("kernelspec", {}).get("name")
            for p in sorted(F.EXAMPLE.glob("*.ipynb"))}


def test_notebook_environments_agree_with_the_manifest():
    assert demo_deps.notebook_install_line("spark_demo.ipynb") == \
        "pip install -e . -r examples/dataframe-engine/envs/spark.txt"
    assert notebook_problems(demo_deps.NOTEBOOKS, docs()["README.md"], folder_kernels()) == []


@pytest.mark.parametrize("mutation", ["kernel", "requirements", "readme-line", "undeclared-notebook"])
def test_control_a_notebook_environment_mismatch_is_red(mutation):
    notebooks, readme, kernels = dict(demo_deps.NOTEBOOKS), docs()["README.md"], folder_kernels()
    nb = "flink_demo.ipynb"
    if mutation == "kernel":
        kernels[nb] = "python3"
    elif mutation == "requirements":
        notebooks[nb] = notebooks[nb]._replace(requirements="examples/dataframe-engine/envs/missing.txt")
    elif mutation == "readme-line":
        readme = readme.replace(demo_deps.notebook_kernel_line(nb), "")
    else:
        kernels["extra_demo.ipynb"] = "pythscribe-extra"
    assert notebook_problems(notebooks, readme, kernels), f"the notebook contract stayed GREEN under {mutation}"


def test_install_lines_derive_from_the_manifest():
    assert demo_deps.install_line("gradio") == "pip install -e .[gradio] -r examples/dataframe-engine/requirements.txt"
    assert demo_deps.install_line("plain") == "pip install -e . -r examples/dataframe-engine/requirements.txt"
    man = {a: demo_deps.manifest(a) for a in demo_deps.APPS}
    for a in demo_deps.APPS:
        assert demo_deps.install_line(a) == derived_install_line(man, a)
        for d in demo_deps.manifest(a):  # each refusal names the package and carries the app's own install line
            msg = demo_deps.refusal(a, [d.module])
            assert d.module in msg and msg.endswith(demo_deps.install_line(a)) and "\n" not in msg


REMOVALS = [(a, d.module) for a in demo_deps.APPS for d in demo_deps.manifest(a)]


@pytest.mark.parametrize("app,module", REMOVALS, ids=[f"{a}-{m}" for a, m in REMOVALS])
def test_control_a_manifest_entry_removed_is_red(app, module):
    man, doc, extras, sources = real_inputs()
    man[app] = tuple(d for d in man[app] if d.module != module)
    probs = contract_problems(man, doc, extras, sources)
    assert probs, f"the contract stayed GREEN with {module} removed from {app}'s manifest"


@pytest.mark.parametrize("app", demo_deps.APPS)
def test_control_an_undeclared_import_is_red(app):
    man, doc, extras, sources = real_inputs()
    sources[app]["pipeline.py"] += "\n\ndef _later():\n    import scipy  # a new dependency, not declared\n"
    probs = contract_problems(man, doc, extras, sources)
    assert any("scipy" in p for p in probs), probs


def test_control_a_stray_install_line_is_red():
    man, doc, extras, sources = real_inputs()
    doc["README.md"] += "\nOr: `pip install -e .[gradio] polars`\n"  # the r5 line
    assert any("pip install -e .[gradio] polars" in p for p in contract_problems(man, doc, extras, sources))


# ---------------------------------------------------------------- 2. the refusal matrix, generated

# A child: hide HIDE, start the app on PATH, then press Clean on the initial table. Prints one JSON outcome:
# {"stage": "start" | "clean" | "done", "refusal": [<message>, ...] | None, "exc": [type, message, line] | None,
#  "framework_imported": bool, "page": [<element kinds>] | None, "status": str | None}.
CHILD = r"""
import json, os, sys, traceback, runpy
class _Hide:  # an uninstalled package: `import` and `find_spec` both raise ModuleNotFoundError
    def __init__(self, names): self.names = names
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in self.names:
            raise ModuleNotFoundError(f"No module named {name!r}", name=name)
        return None
hidden = set(filter(None, os.environ["E2R7_HIDE"].split(",")))
sys.meta_path.insert(0, _Hide(hidden))
path, gapp, sapp = os.environ["E2R7_PATH"], os.environ["E2R7_GRADIO"], os.environ["E2R7_STREAMLIT"]
out = {"stage": "start", "refusal": None, "exc": None, "status": None, "page": None}

def deep(e):
    tb = traceback.extract_tb(e.__traceback__)
    pl = [f for f in tb if f.filename.endswith("pipeline.py")]
    return [type(e).__name__, str(e).splitlines()[0] if str(e) else "", (pl[-1] if pl else tb[-1]).line if tb else None]

try:
    if path == "gradio" or (path == "streamlit" and "streamlit" in hidden):
        runpy.run_path(gapp if path == "gradio" else sapp, run_name="e2r7")  # the module body, all but demo.launch()
        out["stage"] = "clean"
        out["status"] = sys.modules["pipeline"].handle(sys.modules["pipeline"].initial_table())[1]
    elif path == "streamlit":
        from streamlit.testing.v1 import AppTest
        at = AppTest.from_file(sapp, default_timeout=120).run()
        def kinds(at):  # every element of the page (the leaves of the tree under main, sidebar and event)
            def leaves(n):
                kids = list(getattr(n, "children", {}).values())
                return [x for k in kids for x in leaves(k)] if kids or "Block" in type(n).__name__ else [n]
            return [type(e).__name__ for k in at._tree.children.values() for e in leaves(k)]
        if at.exception:
            ex = at.exception[0]  # raised on the first run, before any button: the app line it came from
            frames = [l for e in ex.stack_trace for l in [e.splitlines()] if l and "app.py" in l[0]]  # File..\n code
            out["exc"] = [ex.message.split(":")[0].strip(), ex.message,
                          frames[-1][1].strip() if frames and len(frames[-1]) > 1 else None]
        elif not at.button:  # refused: the page holds the error and nothing else
            out["refusal"] = [e.value for e in at.error]
            out["page"] = kinds(at)
        else:
            out["stage"] = "clean"
            at.button[0].click().run()
            if at.exception:
                ex = at.exception[0]
                line = next((l.strip() for l in ex.stack_trace if "pl.from_pandas" in l), None)
                out["exc"] = [ex.message.split(":")[0].strip() if ":" in ex.message else ex.message, ex.message, line]
            else:
                out["status"] = (list(at.info) or list(at.warning))[0].value
    else:
        import pipeline
        out["stage"] = "clean"
        out["status"] = pipeline.handle(pipeline.initial_table())[1]
    if out["refusal"] is None and out["exc"] is None:
        out["stage"] = "done"
except SystemExit as e:  # the apps' script refusal: sys.exit(<message>)
    out["refusal"] = [e.code]
except ImportError as e:
    if type(e).__name__ == "DemoDependencyMissing":
        out["refusal"] = [str(e)]
    else:
        out["exc"] = deep(e)
except Exception as e:
    out["exc"] = deep(e)
out["framework_imported"] = path == "gradio" and sys.modules.get("gradio") is not None
print("E2R7 " + json.dumps(out))
"""


def run_path(path: str, hide: tuple[str, ...], control: str = "", cache: str = "") -> dict:
    env = os.environ | {"PYTHONPATH": os.pathsep.join([str(F.REPO), str(F.EXAMPLE)]), "PYTHONUTF8": "1",
           "PYTHSCRIBE_PYTHS": PYTHS, "PYTHSCRIBE_NO_JIT": "", "PYTHSCRIBE_E2_CONTROL": control, "E2R7_HIDE": ",".join(hide),
           **({"PYTHSCRIBE_CACHE": cache} if cache else {}), "E2R7_PATH": path, "E2R7_GRADIO": str(GRADIO_APP),
           "E2R7_STREAMLIT": str(STREAMLIT_APP)}
    p = subprocess.run([sys.executable, "-c", CHILD], cwd=str(F.EXAMPLE), env=env, capture_output=True, text=True,
                       encoding="utf-8", timeout=300)
    line = next((l for l in p.stdout.splitlines() if l.startswith("E2R7 ")), None)
    assert line, f"rc={p.returncode}\n{p.stdout[-2000:]}\n{p.stderr[-4000:]}"
    return json.loads(line[5:])


def run_script(app: str, hide: tuple[str, ...], control: str = "") -> subprocess.CompletedProcess:
    """`python <app>.py` as a script (`__main__`), the packages hidden."""
    env = os.environ | {"PYTHONUTF8": "1", "PYTHONPATH": str(F.REPO), "PYTHSCRIBE_E2_CONTROL": control,
           "GRADIO_SERVER_PORT": "99999"}  # never serves: no such port, so a launch fails (the refusal comes before it)
    code = (CHILD.split("hidden = ")[0].replace("import json, os, sys, traceback, runpy", "import sys, runpy")
            + f"sys.meta_path.insert(0, _Hide({set(hide)!r}))\nrunpy.run_path({str(APP_FILE[app])!r}, run_name='__main__')\n")
    return subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, encoding="utf-8",
                          timeout=180)


def refusal_problems(app: str, out: dict, missing: list[str]) -> list[str]:
    """[] iff the path refused at start, exactly once, with the one message naming `missing`."""
    want = demo_deps.refusal(app, missing)
    probs = []
    if out["stage"] != "start":
        probs.append(f"reached stage {out['stage']!r}, want a refusal at start")
    if out["refusal"] != [want]:
        probs.append(f"refusal {out['refusal']!r}, want exactly [{want!r}]")
    if out["exc"] is not None:
        probs.append(f"raised {out['exc']!r}")
    if out.get("framework_imported"):
        probs.append("the framework was imported before the refusal")
    if out.get("page") not in (None, ["Error"]):
        probs.append(f"the page holds more than the one error: {out['page']}")
    return probs


def script_problems(app: str, p: subprocess.CompletedProcess, missing: list[str]) -> list[str]:
    want = demo_deps.refusal(app, missing) + "\n"
    probs = []
    if p.returncode != 1:
        probs.append(f"exit status {p.returncode}, want 1")
    if p.stderr != want:
        probs.append(f"stderr {p.stderr[-1500:]!r}, want exactly {want!r}")
    if p.stdout:
        probs.append(f"stdout {p.stdout[-500:]!r}")
    return probs


def cells() -> list[tuple[str, tuple[str, ...]]]:
    out = []
    for app in demo_deps.APPS:
        mods = tuple(d.module for d in demo_deps.manifest(app))
        out += [(app, (m,)) for m in mods] + [(app, mods)]
    return out


CELLS = cells()
IDS = [f"{a}-without-{'+'.join(h)}" for a, h in CELLS]
SCRIPT_CELLS = [(a, h) for a, h in CELLS if a == "gradio" or (a == "streamlit" and "streamlit" in h)]
SCRIPT_IDS = [f"{a}-without-{'+'.join(h)}" for a, h in SCRIPT_CELLS]


@pytest.fixture(autouse=True, scope="module")
def _need_stack():
    for m in ("pandas", "polars", "pyarrow", "gradio", "streamlit"):
        gate_import(m)


def test_the_matrix_is_the_full_cross_product():
    """3 apps: gradio and streamlit 5 packages each, plain 4; each alone, plus all at once: 6 + 6 + 5 = 17 cells."""
    assert len(CELLS) == sum(len(demo_deps.manifest(a)) + 1 for a in demo_deps.APPS) == 17
    assert ("streamlit", ("pyarrow",)) in CELLS and ("streamlit", ("pandas",)) in CELLS  # the Codex r6 witnesses
    assert len(SCRIPT_CELLS) == 6 + 2


@pytest.mark.parametrize("app", demo_deps.APPS)
def test_with_every_package_clean_runs(app, tmp_path):
    """The positive: no refusal, and Clean runs on the engine (batch crossings, no CPython fallback)."""
    gate(os.path.isfile(PYTHS), "a release `pyths` (target/release) is required: the engine compiles the kernels")
    out = run_path(app, (), cache=str(tmp_path / "cache"))
    assert out["stage"] == "done" and out["refusal"] is None and out["exc"] is None, out
    assert out["status"].startswith("engine=wasm ran every step (clean_phone_s: 2 batch crossing(s), 20 rows, "
                                    "order_total: 1 batch crossing(s), 10 rows)"), out


@pytest.mark.parametrize("app,hide", CELLS, ids=IDS)
def test_matrix_the_path_refuses_once_at_start(app, hide):
    out = run_path(app, hide)
    assert refusal_problems(app, out, list(hide)) == [], out


@pytest.mark.parametrize("app,hide", SCRIPT_CELLS, ids=SCRIPT_IDS)
def test_matrix_the_script_exits_1_with_the_one_message(app, hide):
    p = run_script(app, hide)
    assert script_problems(app, p, list(hide)) == [], (p.returncode, p.stdout[-1000:], p.stderr[-2000:])


# ---------------------------------------------------------------- 3. the control: the start-up check removed

@pytest.mark.parametrize("app,hide", CELLS, ids=IDS)
def test_control_without_the_check_every_cell_is_red(app, hide):
    out = run_path(app, hide, control="nocheck")
    assert out["refusal"] is None and out["exc"] is not None, out
    assert refusal_problems(app, out, list(hide)), "the checker stayed GREEN without the start-up check"
    if hide == ("pyarrow",) and app != "streamlit":  # the r5 failure, back: the handler's deep ImportError
        assert out["stage"] == "clean", out
        assert out["exc"][0] == "ImportError" and "pyarrow is required" in out["exc"][1], out
        assert out["exc"][2] == DEEP_LINE, out
    if hide == ("pyarrow",) and app == "streamlit":  # the Codex r6 witness: the page dies in a traceback at render
        assert out["stage"] == "start", out
        assert out["exc"][1] == "No module named 'pyarrow'" and out["exc"][2] == ST_DEEP_LINE, out


@pytest.mark.parametrize("app,hide", SCRIPT_CELLS, ids=SCRIPT_IDS)
def test_control_without_the_check_the_script_is_red(app, hide):
    p = run_script(app, hide, control="nocheck")
    assert script_problems(app, p, list(hide)), (p.returncode, p.stderr[-2000:])
