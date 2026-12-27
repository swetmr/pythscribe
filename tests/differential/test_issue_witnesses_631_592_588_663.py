"""The issue witnesses of #631, #592, #588 and #663, each run through the shipped CLI and CPython 3.14.7.

  PYTHS_BIN=target/release/pyths python3.14 -m pytest tests/differential/test_issue_witnesses_631_592_588_663.py
  python3.14 -c "import sys; sys.path.insert(0, 'tests/differential'); import test_issue_witnesses_631_592_588_663 as w;
                 sys.exit(w.main(['--pyths', 'target/release/pyths', '--json', 'OUT']))"      # the table

Every program quoted in the four issues (and each form of a multi-form block on its own) is one row. A row is
  equal    the build's stdout equals CPython's and both exit 0, or both raise the same exception class;
  refused  the build refuses it at compile time with a keyed message (`error: <key>: ...`, nothing ran);
  loud     the build fails at load / run time without printing a wrong value;
  silent   anything else (a wrong value).
The contract per row (`want`):
  "equal"   CPython-equal (#592, #588);
  "loud"    only the issue's verbatim #592 block, whose undefined `o` is a host ReferenceError (see the row);
  "refused" a keyed compile-time refusal (#631: a builtin the runtime has no class for, read through a name
            CPython's symbol table resolves to the builtin; #663: `pyths.<module>` spellings of a member whose
            bare `<module>` spelling is refused, so the alias stays refused).
`main` returns 0 iff every row meets its contract.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

ORACLE = "python3.14"

W631_READ = """def unused():
    global ExceptionGroup

try:
    c = ExceptionGroup
except NameError:
    c = None

print(c is not None)
"""

W631_READ_BASE = W631_READ.replace("ExceptionGroup", "BaseExceptionGroup")

W631_CONSTRUCT = """def unused():
    global ExceptionGroup
g = ExceptionGroup("m", [ValueError(1)])
"""

W592_BLOCK = """xs = [0]
class C:
    xs[0] = 5
class D:
    o.p = 1
class E:
    a = b = 1
class F:
    print("hi")
"""

W592_BLOCK_DEFINED = """class O:
    pass
o = O()
""" + W592_BLOCK + """print(xs, o.p, E.a, E.b)
"""

W592_SUBSCRIPT = """xs = [0]
class C:
    xs[0] = 5
print(xs)
"""

W592_ATTR = """class O:
    pass
o = O()
class D:
    o.p = 1
print(o.p)
"""

W592_CHAINED = """class E:
    a = b = 1
print(E.a, E.b)
"""

W592_EXPR = """class F:
    print("hi")
print("after")
"""

W592_CLASS_ATTR_RECEIVER = """class C:
    ys = [0]
    ys[0] = 5
print(C.ys)
"""

W592_ANN_ONLY = """xs = [0]
class C:
    xs[0]: int
print(xs)
"""

W592_ANN_NOTE = """log = []
def note(tag, v):
    log.append(tag)
    return v
xs = [0]
class C:
    xs[note('i', 0)]: int
print(log, xs)
"""

W588_FILES = {
    "pkg/__init__.py": "",
    "pkg/mm.py": "TABLE = [1, 2]\n",
    "pkg/n.py": "from .mm import TABLE\n",
    "pkg/p.py": "from .n import TABLE\nprint(TABLE)\n",
}

ROWS = [
    # (id, want, files or single source, entry module for a package)
    ("631_global_decl_read_ExceptionGroup", "refused", W631_READ, None),
    ("631_global_decl_read_BaseExceptionGroup", "refused", W631_READ_BASE, None),
    ("631_global_decl_construct", "refused", W631_CONSTRUCT, None),
    # The issue's block verbatim: `o` is never defined, so CPython raises NameError at `class D`. Uncaught, the
    # build reports the host's ReferenceError for an undefined name, exactly as it does for `o.p = 1` at module
    # level (main too): nothing wrong is printed, so this row's contract is `loud`. The next row defines `o`.
    ("592_issue_block_verbatim", "loud", W592_BLOCK, None),
    ("592_issue_block_o_defined", "equal", W592_BLOCK_DEFINED, None),
    ("592_subscript_target", "equal", W592_SUBSCRIPT, None),
    ("592_attribute_target", "equal", W592_ATTR, None),
    ("592_chained_target", "equal", W592_CHAINED, None),
    ("592_bare_expression", "equal", W592_EXPR, None),
    ("592_class_attr_receiver", "equal", W592_CLASS_ATTR_RECEIVER, None),
    ("592_annotation_only_subscript", "equal", W592_ANN_ONLY, None),
    ("592_annotation_only_evaluates_target", "equal", W592_ANN_NOTE, None),
    ("588_three_module_chain", "equal", W588_FILES, "pkg.p"),
    ("663_from_pyths_math_import_factorial", "refused", "from pyths.math import factorial\nprint(factorial(5))\n", None),
    ("663_from_pyths_datetime_import_time", "refused", "from pyths.datetime import time\nprint(time(1, 2))\n", None),
    ("663_import_pyths_math_as", "refused", "import pyths.math as y\nprint(y.factorial(5))\n", None),
    ("663_from_pyths_import_math", "refused", "from pyths import math\nprint(math.factorial(5))\n", None),
    ("663_import_pyths_math", "refused", "import pyths.math\nprint(pyths.math.factorial(5))\n", None),
]

KEYED = re.compile(r"^error: ([A-Za-z]+:[A-Za-z0-9_.:\-]+)", re.M)
EXC = re.compile(r"^([A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception|Group|Exit|Interrupt|Warning))\b", re.M)


def run(argv, cwd):
    p = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=300)
    return p.returncode, p.stdout, p.stderr


def exc_class(stderr):
    names = EXC.findall(stderr)
    return names[-1].rsplit(".", 1)[-1] if names else None


def observe(pyths, files, entry, root):
    """(cpython, build) observations: dicts of rc / stdout / stderr; cpython is None when it cannot run it."""
    root.mkdir(parents=True)
    if isinstance(files, str):
        files = {"prog.py": files}
    for rel, src in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(src, encoding="utf-8")
    if entry:
        py = run([ORACLE, "-E", "-s", "-m", entry], root)
        out = root / "_bundle.mjs"
        b = run([pyths, "bundle", entry.replace(".", "/") + ".py", "-o", str(out)], root)
        ours = run(["node", str(out)], root) if b[0] == 0 else b
    else:
        py = run([ORACLE, "-E", "-s", "prog.py"], root)
        ours = run([pyths, "run", "prog.py"], root)
    return py, ours


def classify(py, ours):
    rc, out, err = ours
    if rc != 0:
        m = KEYED.search(err) or KEYED.search(out)
        if m and "not run" in (err + out) or m and "compile error" in (err + out):
            return "refused", m.group(1)
    if py is not None:
        prc, pout, perr = py
        if out == pout and (rc == 0) == (prc == 0) and (prc == 0 or exc_class(err) == exc_class(perr)):
            return "equal", None
    if rc != 0 and (py is None or out == py[1][: len(out)]):
        return "loud", None
    return "silent", None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--pyths", required=True)
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    pyths = str(Path(a.pyths).resolve())
    tmp = Path(tempfile.mkdtemp(prefix="issue_witnesses_"))
    recs, bad = [], 0
    try:
        for rid, want, files, entry in ROWS:
            py, ours = observe(pyths, files, entry, tmp / rid)
            if rid.startswith("663_"):
                py = None  # CPython has no `pyths` package: the contract is the refusal
            got, key = classify(py, ours)
            ok = got == want
            bad += not ok
            recs.append({"id": rid, "want": want, "got": got, "key": key, "ok": ok,
                         "cpython_stdout": None if py is None else py[1], "stdout": ours[1],
                         "rc": ours[0]})
            print(f"{'PASS' if ok else 'FAIL'} {rid}: want {want}, got {got}" + (f" ({key})" if key else ""))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    n = len(recs)
    eq = sum(r["got"] == "equal" for r in recs)
    rf = sum(r["got"] == "refused" for r in recs)
    ld = sum(r["got"] == "loud" for r in recs)
    print(f"witnesses {n - bad}/{n} (equal {eq}, refused {rf}, loud {ld})")
    if a.json:
        Path(a.json).write_text(json.dumps(recs, indent=1), encoding="utf-8")
    return 1 if bad else 0


def test_issue_witnesses():
    repo = Path(__file__).resolve().parents[2]
    assert main(["--pyths", os.environ.get("PYTHS_BIN", str(repo / "target" / "release" / "pyths"))]) == 0
