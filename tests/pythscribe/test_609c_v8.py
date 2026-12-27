"""609c V8 — the representation / hot-path invariants of I6 (deterministic halves; spec
15-10-26-lib-builtin-subclass validation.md V8).

 (ii) THE count: a program with NO builtin subclass runs the perf cells' plain operations (len /
      index / append / iteration / `in` / `==` / `+` / methods on list, dict, str, int, float) with the
      shared registry's counter on; the number of subclass-branch entries (`__pySubOv` calls) is 0 --
      a plain value never reaches the subclass branch. Paired control: a runtime COPY whose `pyLen`
      calls the subclass branch first (the "is subclass" test before the representation test) counts
      > 0.
 (iv) the runtime baseline: every example program `pyths run` completes on main prints the same stdout
      (scripts/subclass_baseline.py, run by hand with the main binary; here only its committed
      baseline's presence is asserted -- the comparison is a merge-time measurement).
The byte-identity half (i) is scripts/subclass_baseline.py `check` (merge-time, main binary
required); its structural (i′) controls are in test_609c_crossbuild.py.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

from conftest import gate, gate_node
from pythscribe.build import BuildError, find_pyths

REPO = Path(__file__).resolve().parents[2]
RUNTIME = (REPO / "runtime" / "src").resolve()

CELLS = """
def cells(xs, d, s1, n, f):
    acc = 0
    for _ in range(2000):
        acc += len(xs) + xs[2] + (4 in xs) + (xs == xs) + len(xs + xs)
        xs.append(1)
        xs.pop()
        acc += sum([e for e in xs])
        acc += len(d) + d['b'] + ('b' in d) + len([k for k in d]) + (d.get('a') or 0)
        acc += len(s1) + (s1 == 'hello world') + len(s1 + s1) + ('wor' in s1) + len(s1.upper())
        acc += (n + 1) + (n == 7) + (n < 9) + (n * 3)
        acc += int(f + 1.5)
        acc += 1 if xs else 0
        acc += {s1: 1}[s1]
    return acc
print(cells([1, 2, 3, 4, 5], {'a': 1, 'b': 2}, 'hello world', 7, 2.5))
"""

PRELUDE = 'globalThis[Symbol.for("pyths.subreg")] = { bypass: null, assume: new Map(), subs: new Map(), counting: true, hits: 0 };\n'
EPILOGUE = '\nconsole.log("HITS", globalThis[Symbol.for("pyths.subreg")].hits);\n'


def _pyths() -> Path:
    try:
        return find_pyths()
    except BuildError as e:
        gate(False, f"pyths compiler required ({e})")
        raise


def _hits(tmp: Path, runtime: Path) -> tuple[int, str]:
    pyths = _pyths()
    gate_node()
    src = tmp / "cells.ps"
    src.write_text(CELLS, encoding="utf-8")
    out = tmp / "cells.js"
    r = subprocess.run([str(pyths), "compile", str(src), "-o", str(out), "--no-dts", "--target", "js"],
                       capture_output=True, text=True, env=os.environ | {"PYTHS_NO_CACHE": "1"}, timeout=60)
    assert r.returncode == 0, r.stderr
    base = runtime.as_uri()
    js = out.read_text(encoding="utf-8")
    js = js.replace('from "pyths-runtime"', f'from "{base}/index.js"')
    # #534 C6: the CR link prologue is a side-effect import (`import "pyths-runtime/crm/<f>";`);
    # normalise it to the `from` form so the rewrite below resolves it like every other subpath
    js = re.sub(r'^import "pyths-runtime/', 'import {} from "pyths-runtime/', js, flags=re.M)
    js = re.sub(r'from "pyths-runtime/([^"]+)"', lambda m: f'from "{base}/{m.group(1)}.js"', js)
    # the counter must be on before the runtime module evaluates: a tiny loader module first
    loader = tmp / "loader.mjs"
    loader.write_text(PRELUDE, encoding="utf-8")
    main = tmp / "main.mjs"
    main.write_text(f'import "{loader.as_uri()}";\nimport "{out.as_uri()}";\n' + EPILOGUE, encoding="utf-8")
    (tmp / "cells.js").write_text(js, encoding="utf-8")
    n = subprocess.run(["node", str(main)], capture_output=True, text=True, timeout=60)
    assert n.returncode == 0, n.stderr
    m = re.search(r"HITS (\d+)", n.stdout)
    assert m, n.stdout
    return int(m.group(1)), n.stdout


def test_plain_values_never_enter_the_subclass_branch(tmp_path):
    hits, out = _hits(tmp_path, RUNTIME)
    assert hits == 0, f"plain values entered the subclass branch {hits} time(s)\n{out}"


def test_control_subclass_test_before_representation_is_counted(tmp_path):
    rt = tmp_path / "rt"
    shutil.copytree(RUNTIME, rt)
    f = rt / "runtime.js"
    s = f.read_text(encoding="utf-8")
    old = "if (Array.isArray(obj)) return obj.__pysub__ === undefined ? obj.length : __pySubLen(obj, obj.length);"
    assert s.count(old) == 1
    f.write_text(s.replace(old, "if (Array.isArray(obj)) return __pySubLen(obj, obj.length);"), encoding="utf-8")
    (tmp_path / "w").mkdir()
    hits, out = _hits(tmp_path / "w", rt)
    assert hits > 0, "the mutant (subclass branch first) must be counted"


def test_runtime_baseline_is_committed():
    for f in ("emit_baseline.json", "run_baseline.json"):
        assert (REPO / "tests" / "subclass_census" / f).is_file(), f
