"""relfix r2: tests/differential/pyclosure.py, THE Python import closure of a copied entry, is a whitelist with a
refusal. Each form below is a generated two-or-three-module tree; a READ form must derive exactly the expected set,
a REFUSED form must raise ClosureError naming its reason, never return a smaller set. The reviewer's witness (Codex r1
SHOULD-FIX plans/relfix_H5_PROPOSED.md:73: the entry's sys.path insertion inherited by a helper) is a READ row. Each
derived copy is also RUN from a scratch tree holding only the derived set, so an under-read is an ImportError there.
"""
from __future__ import annotations

import importlib.util
import locale
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.append(str(REPO / "tests"))  # this suite runs without the pip suite's conftest
from _dev_tree import present  # noqa: E402


def _load():
    spec = importlib.util.spec_from_file_location("pyclosure_under_test", HERE / "pyclosure.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


P = _load()

INS = 'import sys\nfrom pathlib import Path\nROOT = Path(__file__).resolve().parents[1]\nsys.path.insert(0, str(ROOT / "lib"))\n'
# form -> (files {rel: text}, entry, expected closure)
READ_FORMS = {
    "inherited sys.path, one helper down (Codex r1 witness)": (
        {"app/main.py": INS + "import helper\nprint(helper.V)\n", "app/helper.py": "from dep import V\n",
         "lib/dep.py": "V = 1\n"}, "app/main.py", ["app/helper.py", "app/main.py", "lib/dep.py"]),
    "inserted in a helper, used by the entry after it (fixpoint)": (
        {"app/main.py": "import setup_path\nimport dep\nprint(dep.V)\n",
         "app/setup_path.py": INS, "lib/dep.py": "V = 1\n"}, "app/main.py", ["app/main.py", "app/setup_path.py", "lib/dep.py"]),
    "sibling": ({"app/main.py": "import sib\nprint(sib.V)\n", "app/sib.py": "V = 1\n"}, "app/main.py",
                ["app/main.py", "app/sib.py"]),
    "package and submodule": (
        {"app/main.py": "from pkg.sub import V\nprint(V)\n", "app/pkg/__init__.py": "", "app/pkg/sub.py": "from . import util\nV = util.U\n",
         "app/pkg/util.py": "U = 1\n"}, "app/main.py", ["app/main.py", "app/pkg/__init__.py", "app/pkg/sub.py", "app/pkg/util.py"]),
    "relative parent import": (
        {"app/main.py": "import pkg.a.b as m\nprint(m.V)\n", "app/pkg/__init__.py": "", "app/pkg/a/__init__.py": "",
         "app/pkg/a/b.py": "from ..c import V\n", "app/pkg/c.py": "V = 1\n"}, "app/main.py",
        ["app/main.py", "app/pkg/__init__.py", "app/pkg/a/__init__.py", "app/pkg/a/b.py", "app/pkg/c.py"]),
    "importlib literal": ({"app/main.py": "import importlib\nm = importlib.import_module('sib')\nprint(m.V)\n",
                           "app/sib.py": "V = 1\n"}, "app/main.py", ["app/main.py", "app/sib.py"]),
    "__import__ literal": ({"app/main.py": "m = __import__('sib')\nprint(m.V)\n", "app/sib.py": "V = 1\n"},
                           "app/main.py", ["app/main.py", "app/sib.py"]),
    "append + os.path": ({"app/main.py": "import os, sys\nsys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'lib'))\nimport dep\nprint(dep.V)\n",
                          "lib/dep.py": "V = 1\n"}, "app/main.py", ["app/main.py", "lib/dep.py"]),
    "stdlib and installed only": ({"app/main.py": "import json, os.path\nfrom collections import OrderedDict\nimport pytest\nprint(1)\n"},
                                  "app/main.py", ["app/main.py"]),
    "optional import (try/except ImportError)": (
        {"app/main.py": "try:\n    import not_installed_anywhere_x\nexcept ImportError:\n    pass\nprint(1)\n"},
        "app/main.py", ["app/main.py"]),
    "nested function import": ({"app/main.py": "def f():\n    import sib\n    return sib.V\nprint(f())\n", "app/sib.py": "V = 1\n"},
                               "app/main.py", ["app/main.py", "app/sib.py"]),
    "import in a try whose handlers are not ImportError": (
        {"app/main.py": "try:\n    import sib\nexcept ValueError:\n    pass\nexcept KeyError:\n    pass\nprint(sib.V)\n",
         "app/sib.py": "V = 1\n"}, "app/main.py", ["app/main.py", "app/sib.py"]),
    "a read-only sys.path call": ({"app/main.py": "import sys\nprint(len(sys.path) >= 0, sys.path.count('x'))\n"},
                                  "app/main.py", ["app/main.py"]),
    "an entry without a .py suffix": ({"app/tool": "import sib\nprint(sib.V)\n", "app/sib.py": "V = 1\n"}, "app/tool",
                                      ["app/sib.py", "app/tool"]),
    # relfix r3 (N1): a loader resolved through the module's own import bindings, not by its callee's spelling
    "an aliased loader called with a literal": ({"app/main.py": "from importlib import import_module as load\nm = load('sib')\nprint(m.V)\n",
                                                 "app/sib.py": "V = 1\n"}, "app/main.py", ["app/main.py", "app/sib.py"]),
    "a module alias of importlib": ({"app/main.py": "import importlib as il\nm = il.import_module('sib')\nprint(m.V)\n",
                                     "app/sib.py": "V = 1\n"}, "app/main.py", ["app/main.py", "app/sib.py"]),
    "builtins.__import__": ({"app/main.py": "import builtins\nm = builtins.__import__('sib')\nprint(m.V)\n",
                             "app/sib.py": "V = 1\n"}, "app/main.py", ["app/main.py", "app/sib.py"]),
    "from-import of a name that is not a module": (
        {"app/main.py": "from sib import V, W\nprint(V, W)\n", "app/sib.py": "V = W = 1\n"}, "app/main.py",
        ["app/main.py", "app/sib.py"]),
}
REFUSED_FORMS = {
    "unresolved name, not stdlib/installed": ({"app/main.py": "import helper_that_moved\n"}, "resolves to no file"),
    "a helper's import that resolves nowhere": (
        {"app/main.py": "import helper\n", "app/helper.py": "import oracle_gone\n"}, "resolves to no file"),
    "in-repo module reachable only via the host's sys.path": (
        {"app/main.py": "import tests.differential.pyclosure\n"}, "resolves to no file"),
    "importlib non-literal": ({"app/main.py": "import importlib\nn = 'sib'\nimportlib.import_module(n)\n"}, "non-literal"),
    "__import__ non-literal": ({"app/main.py": "n = 'x'\n__import__(n)\n"}, "non-literal"),
    "sys.path.extend": ({"app/main.py": "import sys\nsys.path.extend(['lib'])\n"}, "sys.path.extend"),
    "sys.path assignment": ({"app/main.py": "import sys\nsys.path = ['lib'] + sys.path\n"}, "assignment to sys.path"),
    "sys.path slice assignment": ({"app/main.py": "import sys\nsys.path[:0] = ['lib']\n"}, "assignment to sys.path"),
    "sys.path +=": ({"app/main.py": "import sys\nsys.path += ['lib']\n"}, "assignment to sys.path"),
    "unevaluable sys.path entry": ({"app/main.py": "import os, sys\nsys.path.insert(0, os.environ['X'])\n"}, "cannot evaluate"),
    "syntax error": ({"app/main.py": "import (\n"}, "does not parse"),
    "relative import leaving the repo": ({"app/main.py": "from ... import x\n"}, "leaves the repository"),
    "unresolved import in a try that does not catch ImportError": (
        {"app/main.py": "try:\n    import helper_that_moved\nexcept (ValueError, KeyError):\n    pass\n"}, "resolves to no file"),
    "a loader bound to a new name (Codex r2 class)": ({"app/main.py": "import importlib\nim = importlib.import_module\nim('sib')\n",
                                                       "app/sib.py": "V = 1\n"}, "outside a call"),
    "a loader passed as a value": ({"app/main.py": "import importlib\nlist(map(importlib.import_module, ['sib']))\n"}, "outside a call"),
    "an aliased loader with a non-literal": ({"app/main.py": "from importlib import import_module as load\nn = 'sib'\nload(n)\n"}, "non-literal"),
    "a loader reached through an attribute": ({"app/main.py": "import importlib\nimportlib.import_module.__call__('sib')\n"}, "outside a call"),
    "an aliased loader with a relative literal": ({"app/main.py": "from importlib import import_module as load\nload('.sib')\n"}, "names a relative module"),
    "an import_module method of another object, non-literal": ({"app/main.py": "n = 'sib'\nobj.import_module(n)\n"}, "non-literal"),
    "runpy.run_path": ({"app/main.py": "import runpy\nrunpy.run_path('sib.py')\n", "app/sib.py": "V = 1\n"}, "loads a file"),
    "spec_from_file_location": ({"app/main.py": "import importlib.util as u\nu.spec_from_file_location('m', 'sib.py')\n"}, "loads a file"),
    "from runpy import run_module": ({"app/main.py": "from runpy import run_module\nrun_module('sib')\n"}, "loads a file"),
    "importlib with a relative literal": ({"app/main.py": "import importlib\nimportlib.import_module('.sib')\n",
                                           "app/sib.py": "V = 1\n"}, "names a relative module"),
}


def _tree(tmp_path, files):
    root = tmp_path / "src"
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    return root


@pytest.mark.parametrize("form", sorted(READ_FORMS))
def test_pyclosure_reads_every_whitelisted_form_and_the_copy_runs(tmp_path, form):
    files, entry, want = READ_FORMS[form]
    root = _tree(tmp_path, files)
    got = P.closure(root, entry)
    assert got == want, got
    cp = tmp_path / "copy"
    for rel in got:
        (cp / rel).parent.mkdir(parents=True, exist_ok=True)
        (cp / rel).write_bytes((root / rel).read_bytes())
    r = subprocess.run([sys.executable, "-S", str(cp / entry)] if "installed" not in form else [sys.executable, str(cp / entry)],  # noqa: E501
                       capture_output=True, text=True, encoding=locale.getpreferredencoding(False), timeout=60, cwd=tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.parametrize("form", sorted(REFUSED_FORMS))
def test_pyclosure_refuses_every_other_form_by_name(tmp_path, form):
    files, why = REFUSED_FORMS[form]
    root = _tree(tmp_path, files) if "host's sys.path" not in form else None
    if root is None:     # a scratch tree INSIDE the repo would resolve; a tree outside it must not borrow the repo's
        root = _tree(tmp_path, files)
    with pytest.raises(P.ClosureError, match=why):
        P.closure(root, "app/main.py")


def test_pyclosure_refuses_an_entry_that_is_not_a_file(tmp_path):
    with pytest.raises(P.ClosureError, match="is not a file"):
        P.closure(tmp_path, "app/absent.py")


def test_pyclosure_isolated_entry_has_no_script_directory_on_its_path(tmp_path):
    """`python -I` does not put the script's directory on sys.path: a sibling import is then unresolved -- refused,
    as the real interpreter would fail it."""
    root = _tree(tmp_path, {"app/main.py": "import sib\n", "app/sib.py": "V = 1\n"})
    assert P.closure(root, "app/main.py") == ["app/main.py", "app/sib.py"]
    with pytest.raises(P.ClosureError, match="resolves to no file"):
        P.closure(root, "app/main.py", isolated=True)


def test_pyclosure_of_the_drill_entries_is_their_real_import_set():
    """The entries the gate-registry drills copy (H5 Round 2) and test_a4f_format.py copies: today's sets."""
    want = {
        "verification/message_shipped_binding.py": ["tests/differential/oracle_python.py", "verification/message_shipped_binding.py"],
        "scripts/check_versions.py": ["scripts/check_versions.py"],
        "scripts/guard_tag_version.py": ["scripts/guard_tag_version.py"],
        "tools/compiler_kg/drift_check.py": ["tools/compiler_kg/drift_check.py", "tools/compiler_kg/temporal_kg.py"],
        **{f"verification/gen-{n}-data.py": [f"verification/gen-{n}-data.py"] for n in ("dict", "kwarg", "tiera", "hook", "idiom", "message")},
    }
    drift = "tools/compiler_kg/drift_check.py"
    if not present((drift,)):      # the published tree has no such tool; the development tree must
        del want[drift]
    for entry, w in want.items():
        assert P.closure(REPO, entry) == w, entry
    assert P.closure(REPO, "crates/pyths_numtext/tests/gen_reference.py", isolated=True) == [
        "crates/pyths_numtext/tests/gen_reference.py"]


def test_pyclosure_carries_a_helper_extracted_from_gen_reference(tmp_path):
    """Dependency-growth control of test_a4f_format.py's copy (Codex r1 SHOULD-FIX RCA:98): a sibling helper extracted
    from gen_reference.py (it runs `-I`, so the refactor also inserts its own directory) is in the derived copy, and
    the copy runs from a scratch tree holding only that set."""
    rel = "crates/pyths_numtext/tests/gen_reference.py"
    src = (REPO / rel).read_text(encoding="utf-8")
    root = tmp_path / "src"
    (root / rel).parent.mkdir(parents=True)
    grown = src.replace("import sys\n", "import sys\nsys.path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parent))\n"
                        "import _gen_helper  # noqa: E402  (the extracted helper)\n", 1)
    assert grown != src
    (root / rel).write_text(grown, encoding="utf-8")
    (root / rel).with_name("_gen_helper.py").write_text("HELPER = 1\n", encoding="utf-8")
    got = P.closure(root, rel, isolated=True)
    assert got == ["crates/pyths_numtext/tests/_gen_helper.py", rel], got
    # the pre-r2 copy (the entry alone) misses it: the scratch run dies, which is the failure the derivation prevents
    alone = tmp_path / "alone"
    alone.mkdir()
    (alone / "gen_reference.py").write_text(grown, encoding="utf-8")
    r = subprocess.run([sys.executable, "-I", str(alone / "gen_reference.py"), "--help"], capture_output=True, text=True, encoding=locale.getpreferredencoding(False), timeout=60)
    assert "No module named '_gen_helper'" in r.stderr, r.stderr


def test_pyclosure_host_lookup_failure_is_not_an_installed_module(monkeypatch, tmp_path):
    """A host lookup that raises (find_spec's ValueError/ImportError) is NOT evidence of an installed module."""
    def boom(name):
        raise ValueError(name)
    monkeypatch.setattr(P.importlib.util, "find_spec", boom)
    assert P._host_module_outside("surely_not_stdlib_x", tmp_path) is False
    assert P._host_module_outside("__main__", tmp_path) is True and P._host_module_outside("json", tmp_path) is True
