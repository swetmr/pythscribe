"""#858, the pip host: a kernel that reads `__name__` never answers with another module's name.

In process it runs on CPython (the keyed fallback), so it reads the module's own `__name__`; a build for a browser
or for Node is refused with the compiler's key. The compiled-module rows are tests/modname/run.mjs."""
from __future__ import annotations

import subprocess
import sys

import pytest

from pythscribe import wasm

SOURCES = {
    "where": "def where(x: float) -> str:\n    return __name__\n",
    "guarded": "def guarded(x: float) -> float:\n    if __name__ == '__main__':\n        return x * 2.0\n    return x\n",
}


def where(x: float) -> str:
    return __name__


def test_in_process_it_runs_on_cpython_and_reads_this_module(allow_fallback):
    assert wasm(where)(1.5) == __name__


@pytest.mark.parametrize("name", SOURCES)
def test_a_build_is_refused_with_its_key(name, tmp_path):
    src = tmp_path / "kernels.py"
    src.write_text("from pythscribe import wasm\n\n\n@wasm\n" + SOURCES[name], encoding="utf-8")
    r = subprocess.run([sys.executable, "-m", "pythscribe.build", "--force", str(src)], capture_output=True, text=True,
                       encoding="utf-8")
    assert r.returncode != 0 and "[A.4 str-form-not-admitted]" in r.stdout + r.stderr, r.stdout + r.stderr


def test_control_the_same_kernel_without_the_read_builds(tmp_path):
    src = tmp_path / "kernels.py"
    src.write_text("from pythscribe import wasm\n\n\n@wasm\ndef guarded(x: float) -> float:\n    return x * 2.0\n",
                   encoding="utf-8")
    r = subprocess.run([sys.executable, "-m", "pythscribe.build", "--force", str(src)], capture_output=True, text=True,
                       encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr
