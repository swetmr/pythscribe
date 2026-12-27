"""The demo's ONE dependency manifest, and the start-up check that reads it.

Each demo app (`gradio`, `streamlit`, `plain` = `import pipeline` without a framework) needs its framework, if it has
one, plus the packages of SHARED. Everything else is derived from this file or checked against it:
- the start-up check and its refusal message: `missing(app)` and `refusal(app, names)`, where the message carries
  the app's own install line;
- the install lines in the README, the app docstrings and `requirements.txt`: `install_line(app)`. The test
  `tests/pythscribe/test_e2r7_deps.py` checks each of them, row by row, against this manifest, and also checks
  `requirements.txt`, the `pyproject.toml` extras and every import of the app's code path;
- the refusal matrix: every app × every package of `manifest(app)`.

    missing(app)        # the packages of manifest(app) that cannot be imported, in manifest order ([] if all are there)
    refusal(app, names) # the one message naming them, with the app's install line
    check(app)          # refusal(app, missing(app)) or None

The notebooks' environments are declared here too (`NOTEBOOKS`: notebook -> requirements file, Jupyter kernel, Python,
what else the machine needs); `notebook_install_line` / `notebook_kernel_line` derive the README's lines from it, and
the same test checks them, each file, and each notebook's kernelspec against it.

Standard library only, so the check runs before anything it checks is imported, frameworks included.
"""
from __future__ import annotations

import importlib.util
import os
from typing import NamedTuple


class Dep(NamedTuple):
    module: str    # the import name, which is also the distribution name for each package here
    spec: str      # the requirement line (requirements.txt, or the pyproject extra for a framework)
    implicit: str  # "" if the app's code imports it; otherwise WHY it is needed although nothing imports it
    extra: str = ""  # a framework: the pythscribe extra that installs it (`pip install -e .[<extra>]`)


SHARED = (
    Dep("pandas", "pandas>=3.0.0,<3.1", ""),
    Dep("polars", "polars>=1.20.0", ""),
    Dep("numpy", "numpy", ""),  # data.py (the trips loader) imports it
    Dep("pyarrow", "pyarrow>=13", ""),  # data.py reads the TLC Parquet files with it; polars needs it to convert
                                          # between pandas and polars, which the Clean handler does
)
FRAMEWORKS = {
    "gradio": Dep("gradio", "gradio>=6,<7", "", extra="gradio"),
    "streamlit": Dep("streamlit", "streamlit>=1.37", "", extra="streamlit"),
    "plain": None,
}
APPS = tuple(FRAMEWORKS)  # ("gradio", "streamlit", "plain")
REQUIREMENTS_TXT = "examples/dataframe-engine/requirements.txt"  # SHARED, one line each, relative to the repo root


def manifest(app: str) -> tuple[Dep, ...]:
    fw = FRAMEWORKS[app]
    return ((fw,) if fw else ()) + SHARED


def install_line(*apps: str) -> str:
    """The documented install for these apps, from the repo root: `pip install -e .[<extras>] -r <requirements>`."""
    extras = ",".join(FRAMEWORKS[a].extra for a in apps if FRAMEWORKS[a])
    return f"pip install -e .{f'[{extras}]' if extras else ''} -r {REQUIREMENTS_TXT}"


class DemoDependencyMissing(ImportError):
    """Raised by `import pipeline` when a package of manifest("plain") is missing (the no-framework path)."""


def _installed(name: str) -> bool:
    """Whether the package is installed. It is found, not imported: a framework whose own dependency is missing
    (gradio imports pandas) is still installed, and only that dependency is named."""
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def missing(app: str) -> list[str]:
    if os.environ.get("PYTHSCRIBE_E2_CONTROL", "") == "nocheck":  # the e2e paired control only: "" in a real run
        return []
    return [d.module for d in manifest(app) if not _installed(d.module)]


def refusal(app: str, names: list[str]) -> str:
    what = ", ".join(names)
    whys = [d.implicit for d in manifest(app) if d.module in names and d.implicit]
    why = f" ({'; '.join(whys)})" if whys else ""
    verb, it = ("is", "it") if len(names) == 1 else ("are", "them")
    return (f"The dataframe demo needs {what}, which {verb} not installed{why}. "
            f"Install {it} with: {install_line(app)}")


def check(app: str) -> str | None:
    m = missing(app)
    return refusal(app, m) if m else None


# ------------------------------------------------------------------------------------------- the notebooks
class Notebook(NamedTuple):
    requirements: str  # the environment's requirements file, relative to the repo root
    kernel: str        # the Jupyter kernel the notebook names (its kernelspec), installed from that environment
    python: str        # the Python the environment needs (the notebook was run on the last version named)
    needs: str         # what else the machine needs


NOTEBOOKS = {
    "data_engine.ipynb": Notebook("examples/dataframe-engine/envs/data_engine.txt", "pythscribe-data-engine",
                                  "3.11 to 3.14 (run on 3.14.7)", "the pyths compiler (bundled in a wheel)"),
    "spark_demo.ipynb": Notebook("examples/dataframe-engine/envs/spark.txt", "pythscribe-spark",
                                 "3.11 to 3.13 (run on 3.13)", "a JDK >= 17 on the PATH"),
    "spark_4_3.ipynb": Notebook("examples/dataframe-engine/envs/spark.txt", "pythscribe-spark",
                                "3.11 to 3.13 (run on 3.13)", "a JDK >= 17 on the PATH"),
    "flink_demo.ipynb": Notebook("examples/dataframe-engine/envs/flink.txt", "pythscribe-flink",
                                 "3.12 (PyFlink's floor)", "a JDK on the PATH"),
    "jit_comparison.ipynb": Notebook("examples/dataframe-engine/envs/jit.txt", "pythscribe-jit",
                                     "3.11 to 3.13 (run on 3.13)",
                                     "a second venv with envs/jit_bodo.txt for the Bodo arm (JIT_BODO_PYTHON)"),
}


def notebook_install_line(notebook: str) -> str:
    """The documented install of a notebook's environment, from the repo root, in its own venv."""
    return f"pip install -e . -r {NOTEBOOKS[notebook].requirements}"


def notebook_kernel_line(notebook: str) -> str:
    """The documented registration of that environment's Jupyter kernel (run with the venv's python)."""
    return f"python -m ipykernel install --user --name {NOTEBOOKS[notebook].kernel}"
