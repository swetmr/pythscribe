"""The image kernels of the example notebooks, through the shipped path: read out of the notebook, compiled by `@wasm` on
the first call, and compared byte for byte with the notebook's own plain-Python twins on a small fixed image.

Control: the same kernels with the `int(...)` around each pixel load removed (NumPy `uint8` arithmetic then wraps at 256)
must differ from their twins.
"""
from __future__ import annotations

import ast
import json
import re

import numpy as np
import pytest

from conftest import REPO, gate
from pythscribe import binding_of
from pythscribe.build import BuildError, find_pyths
from pythscribe.runtime import wasmtime_available

EXAMPLES = REPO / "examples" / "wasm-use-cases"
# notebook -> (the name of its {filter: (kernel, twin)} table, the filters it must hold)
NOTEBOOKS = {
    "gradio_more_demos.ipynb": ("FILTERS", {"threshold", "sobel", "sharpen", "emboss", "dilate", "erode"}),
    "browser_wasm_demos.ipynb": ("FILT", {"threshold", "sobel"}),
}
WIDENED = re.compile(r"int\((img\[[^\]]*\]\[[^\]]*\])\)")
H, W = 14, 16
# every byte value class next to every other: random pixels, then a black / white checkerboard half
IMG = np.random.RandomState(7).randint(0, 256, size=(H, W * 3), dtype=np.uint8)
IMG[H // 2:] = np.where((np.arange(H - H // 2)[:, None] + np.arange(W * 3) // 3) % 2, 255, 0)


def _is_kernel(node: ast.stmt) -> bool:
    return isinstance(node, ast.FunctionDef) and any(isinstance(d, ast.Name) and d.id == "wasm" for d in node.decorator_list)


def kernels_source(notebook: str, table: str, *, widened: bool = True) -> str:
    """A module with the notebook's top-level functions and its filter table; `widened=False` strips the kernels' int()."""
    cells = json.loads((EXAMPLES / notebook).read_text(encoding="utf-8"))["cells"]
    out = ["from __future__ import annotations", "import numpy as np", "from pythscribe import wasm"]
    for cell in cells:
        if cell["cell_type"] != "code":
            continue
        for node in ast.parse("".join(cell["source"])).body:
            text = ast.unparse(node)
            if _is_kernel(node):
                out.append(text if widened else WIDENED.sub(r"\1", text))
            elif isinstance(node, ast.FunctionDef):
                out.append(text)
            elif isinstance(node, ast.Assign) and ast.unparse(node.targets[0]) == table:
                out.append(text)
    return "\n\n".join(out) + "\n"


def run_filters(mod, table: str) -> dict:
    """filter -> (the kernel's mode, how many output bytes differ from the twin's)."""
    out = {}
    for name, (kernel, twin) in getattr(mod, table).items():
        extra = (384,) if name == "threshold" else ()
        got, want = np.zeros_like(IMG), np.zeros_like(IMG)
        with np.errstate(over="ignore"):
            kernel(IMG, got, H, W, *extra)
            twin(IMG, want, H, W, *extra)
        out[name] = (binding_of(kernel).mode, int(np.count_nonzero(got != want)))
    return out


@pytest.fixture
def compiled(monkeypatch, jit_cache):
    """Compile-on-first-call as a user has it (the suite's default turns it off)."""
    try:
        find_pyths()
    except BuildError as e:
        gate(False, f"no pyths compiler: {e}")
    gate(wasmtime_available(), "wasmtime is required to run a compiled kernel on the server")
    monkeypatch.delenv("PYTHSCRIBE_NO_JIT", raising=False)


@pytest.mark.parametrize("notebook", list(NOTEBOOKS))
def test_image_kernels_run_compiled_and_equal_their_twins(notebook, compiled, import_source):
    table, filters = NOTEBOOKS[notebook]
    got = run_filters(import_source(kernels_source(notebook, table)), table)
    print(f"\n{notebook}: {got}")
    assert got == {name: ("server", 0) for name in filters}


@pytest.mark.parametrize("notebook", list(NOTEBOOKS))
@pytest.mark.filterwarnings("ignore:overflow encountered")
def test_control_unwidened_kernels_differ_from_their_twins(notebook, compiled, import_source):
    table, filters = NOTEBOOKS[notebook]
    got = run_filters(import_source(kernels_source(notebook, table, widened=False)), table)
    print(f"\n{notebook} without int(): {got}")
    arithmetic = filters - {"dilate", "erode"}  # these two only compare pixels, so they have nothing to widen
    assert all(got[name][1] > 0 for name in arithmetic), got
