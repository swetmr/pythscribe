"""sweep18 (#543 follow-up, plans/RCA_sweep18.md A3): the unbound `dict.keys(x)` / `dict.values(x)` /
`dict.items(x)` iterated in place is CPython's own view (`Objects/dictobject.c` `_PyDictView_New`, `dictiter_new`):
the dict's storage, no override of the receiver's class, no key hashed, the descriptor's receiver check
(`Objects/descrobject.c` `descr_check`) and the size check during iteration. Every other use of the unbound call
(kept, copied, `len`, `in`) is still refused at run time.

Paired controls: the compiler fault `view_live_of_off` (the unbound call emitted as before: refused, so the
differential below is RED), unit-tested in `view_escape.rs` (`control_view_live_of_off_is_red`); the runtime mutant
(the receiver check dropped) is `test_the_receiver_check_mutant_is_red` here.
"""
from __future__ import annotations

import os
import shutil
import subprocess

from test_a11_cheap import _assert_same_stdout, _cpython, _norm, _pyths, _refused, _run, _run_ps, _write  # noqa: F401
from conftest import REPO, gate_node

PROGRAM = r'''
class K:
    def __init__(self, v):
        self.v = v
    def __hash__(self):
        print("HOOK hash")
        return hash(self.v)
    def __eq__(self, o):
        print("HOOK eq")
        return isinstance(o, K) and o.v == self.v
    def __repr__(self):
        return f"K({self.v})"

class D(dict):
    def items(self):
        print("HOOK items")
        return []
    def keys(self):
        print("HOOK keys")
        return []
    def values(self):
        print("HOOK values")
        return []
    def __iter__(self):
        print("HOOK iter")
        return iter([])
    def __getitem__(self, k):
        print("HOOK getitem")
        return 0

d = D()
dict.__setitem__(d, K(1), 1.5)
dict.__setitem__(d, K(2), 2.5)
print("built")
for p in dict.items(d):
    print("item", p)
for k in dict.keys(d):
    print("key", k)
for v in dict.values(d):
    print("value", v)
print([v for k, v in dict.items(d)])
print(sum(dict.values(d)))
plain = {"a": 1, "b": 2}
print(sorted(k for k in dict.keys(plain)))
for bad in ([1], "s", 3):
    try:
        for p in dict.items(bad):
            pass
    except TypeError as e:
        print("TypeError", e)
try:
    m = {1: 1, 2: 2}
    for k in dict.keys(m):
        m[k + 10] = 0
except RuntimeError as e:
    print("RuntimeError", e)
'''


def test_unbound_dict_view_iterated_in_place_equals_cpython(tmp_path):
    _assert_same_stdout(tmp_path, PROGRAM)


def test_unbound_dict_view_kept_is_still_refused(tmp_path):
    r = _run_ps(tmp_path, "d = {1: 2}\nv = dict.items(d)\nprint(list(v))\n")
    assert r.returncode != 0 and "LINC:T:dict_items.*#escape" in (r.stdout + r.stderr), r.stdout + r.stderr


def _run_on_runtime(tmp_path, prog: str, runtime_src) -> str:
    """`prog` compiled by the shipped compiler, its runtime import rewired (tests/differential/rewire.mjs, the
    differential's own path) to `<root>/runtime/src` of a scratch root holding `runtime_src`, run by node."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    root = tmp_path / "root"
    shutil.copytree(runtime_src, root / "runtime" / "src")
    p = _write(tmp_path, "m.py", prog)
    js = tmp_path / "m.js"
    r = _run([str(_pyths()), "compile", "--target", "js", str(p), "-o", str(js), "--no-dts"], tmp_path)
    assert r.returncode == 0, r.stderr[-800:]
    out = tmp_path / "m.mjs"
    r = _run([gate_node(), str(REPO / "tests" / "differential" / "rewire.mjs"), str(js), str(out), str(root)], tmp_path)
    assert r.returncode == 0, r.stderr[-800:]
    return _run([gate_node(), str(out)], tmp_path).stdout


MUTANT_PROG = ("for bad in ([1],):\n    try:\n        for p in dict.items(bad):\n            print('iterated', p)\n"
               "    except TypeError as e:\n        print('TypeError', e)\n")
WANT = "TypeError descriptor 'items' for 'dict' objects doesn't apply to a 'list' object"


def test_the_receiver_check_mutant_is_red(tmp_path):
    """The runtime mutant: `__pyViewLiveOf` without its receiver check. A non-dict receiver is then iterated as a view
    (no TypeError). Green-before on the unmutated runtime through the same path, which is CPython's text."""
    py = _cpython(tmp_path, MUTANT_PROG)
    assert _norm(py.stdout).strip() == WANT, py.stdout
    good = _run_on_runtime(tmp_path / "good", MUTANT_PROG, REPO / "runtime" / "src")
    assert good.strip() == WANT, good
    src = (REPO / "runtime" / "src" / "runtime.js").read_text(encoding="utf-8")
    anchor = '    if (!__pySubIsKind("dict", d)) return __pyBaseCall("dict", name, d, []);\n'
    assert src.count(anchor) == 1, "re-aim the mutant"
    mut = tmp_path / "mut_src"
    shutil.copytree(REPO / "runtime" / "src", mut)
    (mut / "runtime.js").write_text(src.replace(anchor, ""), encoding="utf-8")
    bad = _run_on_runtime(tmp_path / "mut", MUTANT_PROG, mut)
    assert WANT not in bad, f"mutant SURVIVED: {bad}"
