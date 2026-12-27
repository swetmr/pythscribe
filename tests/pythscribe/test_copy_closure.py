"""relfix r2: the conftest copiers (copy_js_closure, copy_py_closure) that the single-module shim/generator copies use
(test_gradio_callback_shim_err.py, test_a4r_boundary.py, test_a4f_format.py; Codex r1 SHOULD-FIX RCA:98). Each copies
its entry's DERIVED closure at the entry-relative layout: a grown entry's helper reaches the copy, a mutant text
replaces the entry only, and a member outside the entry's directory is refused by name (never left out)."""
from __future__ import annotations

import locale
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import copy_js_closure, copy_py_closure, gate_node


def _js_tree(tmp_path, entry_text):
    root = tmp_path / "src"
    (root / "ffi").mkdir(parents=True)
    (root / "ffi" / "shim.mjs").write_text(entry_text, encoding="utf-8")
    (root / "ffi" / "helper.mjs").write_text("export const h = 41;\n", encoding="utf-8")
    (root / "up.mjs").write_text("export const u = 1;\n", encoding="utf-8")
    return root


def test_copy_js_closure_carries_the_grown_entry_and_the_copy_runs(tmp_path):
    root = _js_tree(tmp_path, 'import { h } from "./helper.mjs";\nexport const v = h + 1;\n')
    dest = tmp_path / "copy"
    e = copy_js_closure(root / "ffi" / "shim.mjs", dest, root=root)
    assert sorted(p.name for p in dest.iterdir()) == ["helper.mjs", "shim.mjs"]
    r = subprocess.run([gate_node(), "--input-type=module", "-e", f"import {{ v }} from {e.as_uri()!r}; console.log(v);"],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0 and r.stdout.strip() == "42", r.stdout + r.stderr


def test_copy_js_closure_mutant_text_replaces_the_entry_only(tmp_path):
    root = _js_tree(tmp_path, 'import { h } from "./helper.mjs";\nexport const v = h + 1;\n')
    dest = tmp_path / "copy"
    copy_js_closure(root / "ffi" / "shim.mjs", dest, 'import { h } from "./helper.mjs";\nexport const v = h - 1;\n', root=root)
    assert "h - 1" in (dest / "shim.mjs").read_text(encoding="utf-8")
    assert (dest / "helper.mjs").read_text(encoding="utf-8") == "export const h = 41;\n"


def test_copy_js_closure_refuses_a_member_outside_the_entry_directory(tmp_path):
    root = _js_tree(tmp_path, 'import { u } from "../up.mjs";\nexport const v = u;\n')
    with pytest.raises(AssertionError, match="outside"):
        copy_js_closure(root / "ffi" / "shim.mjs", tmp_path / "copy", root=root)


def test_copy_py_closure_carries_the_grown_entry_and_the_copy_runs(tmp_path):
    root = tmp_path / "src"
    (root / "gen").mkdir(parents=True)
    (root / "gen" / "g.py").write_text("import sys\nfrom pathlib import Path\nsys.path.insert(0, str(Path(__file__).resolve().parent))\n"
                                       "import _helper\nprint(_helper.H)\n", encoding="utf-8")
    (root / "gen" / "_helper.py").write_text("H = 42\n", encoding="utf-8")
    dest = tmp_path / "copy"
    e = copy_py_closure(root / "gen" / "g.py", dest, isolated=True, root=root)
    assert sorted(p.name for p in dest.iterdir()) == ["_helper.py", "g.py"]
    r = subprocess.run([sys.executable, "-I", str(e)], capture_output=True, text=True, encoding=locale.getpreferredencoding(False), timeout=60)
    assert r.returncode == 0 and r.stdout.strip() == "42", r.stdout + r.stderr


def test_copy_py_closure_refuses_a_member_outside_the_entry_directory(tmp_path):
    root = tmp_path / "src"
    (root / "gen").mkdir(parents=True)
    (root / "lib").mkdir()
    (root / "gen" / "g.py").write_text("import sys\nfrom pathlib import Path\nsys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))\n"
                                       "import dep\n", encoding="utf-8")
    (root / "lib" / "dep.py").write_text("D = 1\n", encoding="utf-8")
    with pytest.raises(AssertionError, match="outside"):
        copy_py_closure(root / "gen" / "g.py", tmp_path / "copy", root=root)
