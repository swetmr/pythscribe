"""Spine 2.7a M-A: the `py -3.14` ORACLE for the Rust write-back analysis (plan §1.10, Q-4).

For every kernel it records `py = unsupported_list_use(node) is None` and
`PY = {i | names[i] in mutated_list_params(node)}` (names = posonly + positional params), computed by
the SHIPPED Python copy (`pythscribe.runtime`) on the interpreter running this module. The committed
output `tests/fixtures/spine_2_7a/list_param_oracle.json` is the input of the Rust gates
(`crates/pyths_hir/tests/list_params_2_7a.rs`: (G-a) soundness, (G-b) RS set both directions, (G-c)
RS SPOTs) — Python is the CHECK, never the authority (§1.10, S13).

Three kernel sources, one JSON:
  * `spot`: the hand-written SPOT corpus (plan §5 M-A: r17 part C + the RS SPOTs), `SPOTS` below;
  * `corpus`: every top-level `def` with a list/List/Array-annotated param in the repo's kernel sources
    (examples/, benchmarks/, tests/conformance/ files; source-literal kernels in tests/pythscribe/ and the
    spine evidence probes) — the selection is SYNTACTIC (annotation text), never a verdict;
  * `pbt`: a SEEDED grammar generator (two list params + an int) whose RS-shaped productions carry their
    own TAG (`rs1_alias`, `rs2_shadow`, `rs3_capture`) — the PBT property is keyed on the tag.

Regenerate (only on CPython 3.14, the oracle):  py -3.14 tests/pythscribe/_spine_2_7a_oracle.py --write
`test_spine_2_7a_oracle.py` regenerates in memory and asserts the committed file is current.
"""
from __future__ import annotations

import ast
import json
import random
import re
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "tests" / "fixtures" / "spine_2_7a" / "list_param_oracle.json"
sys.path.insert(0, str(ROOT))

from pythscribe.runtime import mutated_list_params, unsupported_list_use  # noqa: E402

_ANN = re.compile(r"\blist\b|\bList\b|\bArray\b", re.IGNORECASE)

# ---- the SPOT corpus (expected rows are asserted in Rust; here only the oracle columns) -------------
_R17 = {
    "alias_w": "def alias_w(out: list[int]) -> int:\n    tmp = out\n    tmp[0] = 7\n    return 0\n",
    "box_w": "def box_w(out: list[int], k: int) -> int:\n    box = [out]\n    box[0][0] = k\n    return 0\n",
    "call_w": "def helper(t: list[int]) -> int:\n    t[0] = 5\n    return 0\ndef call_w(out: list[int]) -> int:\n    helper(out)\n    return 0\n",
    "bump": "def bump(xs: list[int]) -> int:\n    xs[0] = 9\n    return 0\n",
    "bump_aug": "def bump_aug(xs: list[int]) -> int:\n    xs[0] += 9\n    return 0\n",
    "tuple_target": "def tuple_target(a: list[int], b: list[int]) -> int:\n    a[0], b[1] = 1, 2\n    return 0\n",
    "ann_only": "def ann_only(out: list[int]) -> int:\n    out[0]: int\n    return 0\n",
    "edit_distance": "def edit_distance(a: list[int], b: list[int]) -> int:\n    n = 0\n    for i in range(len(a)):\n        if a[i] != b[i]:\n            n = n + 1\n    return n\n",
    "reverse_list": "def reverse_list(src: list[int], out: list[int], n: int) -> int:\n    for i in range(n):\n        out[i] = src[n - 1 - i]\n    return n\n",
    "threshold_2d": ("def threshold_2d(img: Array[uint8, 2], out: Array[uint8, 2], h: int, w: int, thr: int) -> int:\n"
                     "    for y in range(h):\n        for x in range(w):\n            if img[y][x] >= thr:\n                out[y][x] = 255\n"
                     "            else:\n                out[y][x] = 0\n    return h * w\n"),
    "downscale_nn": ("def downscale_nn(img: Array[uint8, 2], scale: int, oh: int, ow: int, out: Array[uint8, 2]) -> int:\n"
                     "    for oy in range(oh):\n        iy = oy * scale\n        for ox in range(ow):\n            ix = ox * scale * 3\n"
                     "            o = ox * 3\n            out[oy][o] = img[iy][ix]\n            out[oy][o + 1] = img[iy][ix + 1]\n"
                     "            out[oy][o + 2] = img[iy][ix + 2]\n    return oh * ow\n"),
    # TO-3: `dot` passes both lists to a user function -> conservative [0, 1]; `dot2` reads only -> []
    "dot": ("def mul(x: list[float], y: list[float]) -> float:\n    return x[0] * y[0]\n"
            "def dot(a: list[float], b: list[float]) -> float:\n    return mul(a, b)\n"),
    "dot2": "def dot2(a: list[float], b: list[float], n: int) -> float:\n    s = 0.0\n    for i in range(n):\n        s = s + a[i] * b[i]\n    return s\n",
    # TO-5: a raising callee that writes before it raises -> both lists conservative
    "call_w_raise": ("def w(t: list[int]) -> int:\n    t[0] = 7\n    raise ValueError\n"
                     "def call_w_raise(a: list[int], b: list[int]) -> int:\n    w(a)\n    b[0] = 1\n    return 0\n"),
    "member_ok": "def member_ok(xs: list[int], v: int) -> int:\n    if v in xs:\n        return 1\n    return 0\n",
    "iter_ok": "def iter_ok(xs: list[int]) -> int:\n    s = 0\n    for v in xs:\n        s = s + v\n    return s\n",
    "list_compare": "def list_compare(a: list[int], b: list[int]) -> int:\n    if a == b:\n        a[0] = 1\n    return 0\n",
    "slice_read": "def slice_read(a: list[int]) -> int:\n    return a[0:1][0]\n",
    "append_w": "def append_w(a: list[int]) -> int:\n    a.append(1)\n    return 0\n",
    "rebind_w": "def rebind_w(a: list[int]) -> int:\n    a = [0]\n    return 0\n",
    "aug_whole": "def aug_whole(a: list[int]) -> int:\n    a += [1]\n    return 0\n",
    "iter_alias": "def iter_alias(a: list[int]) -> int:\n    for t in [a]:\n        t[0] = 1\n    return 0\n",
    "boxed_target": "def boxed_target(a: list[int]) -> int:\n    [a][0][0] = 5\n    return 0\n",
    # ---- RS SPOTs (Python escape-free, Rust refuses; DECLARED in tests/fixtures/rs_declaration.json) ----
    "alias_List_int": "def alias_List_int(xs: List[int]) -> int:\n    t = xs\n    t[0] = 7\n    return 0\n",
    "alias_bare_list": "def alias_bare_list(xs: list) -> int:\n    t = xs\n    t[0] = 7\n    return 0\n",
    "shadow_len": ("def len(xs: list[int]) -> int:\n    xs[0] = 5\n    return 0\n"
                   "def shadow_len(p: list[int]) -> int:\n    return len(p)\n"),
    "shadow_len_append": ("def len(xs: list[int]) -> int:\n    xs.append(9)\n    return 0\n"
                          "def shadow_len_append(p: list[int]) -> int:\n    return len(p)\n"),
    "shadow_len_local": "def shadow_len_local(p: list[int], len: int) -> int:\n    return len(p)\n",
    "capture_g": "def capture_g(p: list[int]) -> int:\n    def g() -> int:\n        return p[0]\n    return g()\n",
    "capture_lambda": "def capture_lambda(p: list[int]) -> int:\n    f = lambda: p[0]\n    return f()\n",
}
SPOTS = {k: (src, k) for k, src in _R17.items()}


def _oracle(node: ast.FunctionDef) -> dict:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        reason = unsupported_list_use(node)
        mutated = mutated_list_params(node)
    names = [a.arg for a in node.args.posonlyargs + node.args.args]
    return {"py": reason is None, "py_reason": reason, "PY": sorted(i for i, n in enumerate(names) if n in mutated)}


def _top_def(tree: ast.Module, fn: str) -> ast.FunctionDef:
    return [s for s in tree.body if isinstance(s, ast.FunctionDef) and s.name == fn][-1]


def _list_annotated(node: ast.FunctionDef) -> bool:
    args = node.args.posonlyargs + node.args.args + node.args.kwonlyargs
    return any(a.annotation is not None and _ANN.search(ast.unparse(a.annotation)) for a in args)


def _kernels_in(src: str):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            tree = ast.parse(src)
        except (SyntaxError, ValueError):
            return
    seen = set()
    for s in tree.body:
        if isinstance(s, ast.FunctionDef) and _list_annotated(s) and s.name not in seen:
            seen.add(s.name)
            yield tree, s.name


def _corpus() -> list[dict]:
    out = []
    file_roots = ["examples", "benchmarks", "tests/conformance"]
    for root in file_roots:
        for p in sorted((ROOT / root).rglob("*.py")):
            if "__pythscribe__" in p.parts or "node_modules" in p.parts:
                continue
            rel = p.relative_to(ROOT).as_posix()
            src = p.read_text(encoding="utf-8")
            for tree, fn in _kernels_in(src):
                out.append({"id": f"file:{rel}::{fn}", "kind": "corpus", "path": rel, "fn": fn,
                            **_oracle(_top_def(tree, fn))})
    lit_roots = ["tests/pythscribe", "specs/23-09-26-lib-data-engine-spine/evidence"]
    for root in lit_roots:
        for p in sorted((ROOT / root).rglob("*.py")):
            if p.name.startswith("_spine_2_7a_"):
                continue  # this module's own SPOT strings are the `spot` source
            rel = p.relative_to(ROOT).as_posix()
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                try:
                    tree = ast.parse(p.read_text(encoding="utf-8"))
                except SyntaxError:
                    continue
            k = 0
            for n in ast.walk(tree):
                if isinstance(n, ast.Constant) and isinstance(n.value, str) and "def " in n.value:
                    for ktree, fn in _kernels_in(n.value):
                        out.append({"id": f"lit:{rel}#{k}::{fn}", "kind": "corpus", "source": n.value, "fn": fn,
                                    **_oracle(_top_def(ktree, fn))})
                    k += 1
    # one entry per id (a literal repeated in a file keeps its first occurrence)
    uniq, ids = [], set()
    for e in out:
        if e["id"] not in ids:
            ids.add(e["id"])
            uniq.append(e)
    return uniq


# ---- the seeded PBT grammar -----------------------------------------------------------------------
_SAFE = [
    "x = {A}[i]", "{A}[i] = x", "{A}[i] += 1", "{A}[0]: int = x", "x = len({A})", "x = abs({A}[0])",
    "x = sum({A})", "x = max({A})", "if x in {A}:\n        x = x + 1", "for v in {A}:\n        x = x + v",
    "for i in range(n):\n        {A}[i] = {B}[i]", "{A}[0], {B}[1] = 1, 2", "x = {A}[{A}[0]]",
    "while x > n:\n        x = x - 1", "if {A}[0] > 0:\n        {B}[0] = 1\n    else:\n        x = 2",
]
_ESCAPE = [  # Python refuses these (and so must Rust: (G-a))
    "t = {A}\n    t[0] = 1", "box = [{A}]\n    box[0][0] = 1", "helper({A})", "{A}.append(1)",
    "x = {A}[0:1][0]", "{A} = [0]", "{A} += [1]", "if {A} == {B}:\n        x = 1", "for t in [{A}]:\n        x = 1",
    "[{A}][0][0] = 1", "del {A}[0]",
]


def _pbt(n: int = 400, seed: int = 20261009) -> list[dict]:
    rng = random.Random(seed)
    out = []
    for k in range(n):
        names = ["a", "b"]
        tag = rng.choice([None, None, None, "escape", "rs1_alias", "rs2_shadow", "rs3_capture"])
        anns = ["list[int]", "list[int]"]
        prelude = "def helper(t: list[int]) -> int:\n    t[0] = 5\n    return 0\n"
        body = ["x = 0", "i = 0"]
        for _ in range(rng.randint(1, 5)):
            a, b = rng.sample(names, 2)
            body.append(rng.choice(_SAFE).format(A=a, B=b))
        if tag == "escape":
            a, b = rng.sample(names, 2)
            body.insert(rng.randint(2, len(body)), rng.choice(_ESCAPE).format(A=a, B=b))
        elif tag == "rs1_alias":  # the aliased param is spelled `List[int]`: Python's text test misses it
            j = rng.randrange(2)
            anns[j] = "List[int]"
            body.insert(rng.randint(2, len(body)), f"t = {names[j]}\n    t[0] = 1")
        elif tag == "rs2_shadow":  # a user `len` mutates its argument; the kernel calls `len(p)`
            prelude += "def len(xs: list[int]) -> int:\n    xs[0] = 9\n    return 0\n"
            body.insert(rng.randint(2, len(body)), f"x = len({rng.choice(names)})")
        elif tag == "rs3_capture":
            body.insert(rng.randint(2, len(body)), f"def g() -> int:\n        return {rng.choice(names)}[0]\n    x = g()")
        if tag == "escape":
            pass
        params = ", ".join(f"{nm}: {an}" for nm, an in zip(names, anns)) + ", n: int"
        src = prelude + f"def k{k}({params}) -> int:\n" + "".join(f"    {s}\n" for s in body) + "    return x\n"
        tree = ast.parse(src)
        out.append({"id": f"pbt:{k}", "kind": "pbt", "tag": tag, "source": src, "fn": f"k{k}",
                    **_oracle(_top_def(tree, f"k{k}"))})
    return out


def build() -> dict:
    spots = []
    for k, (src, fn) in SPOTS.items():
        tree = ast.parse(src)
        spots.append({"id": f"spot:{k}", "kind": "spot", "source": src, "fn": fn, **_oracle(_top_def(tree, fn))})
    return {
        "oracle": f"CPython {sys.version_info.major}.{sys.version_info.minor}",
        "generator": "tests/pythscribe/_spine_2_7a_oracle.py",
        "kernels": spots + _corpus() + _pbt(),
    }


def render(doc: dict) -> str:
    return json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    if sys.version_info[:2] != (3, 14):
        sys.exit("the 2.7a oracle is CPython 3.14 only (Q-4): run with `py -3.14`")
    doc = build()
    if "--write" in sys.argv:
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(render(doc), encoding="utf-8", newline="\n")
    ks = doc["kernels"]
    print(f"{len(ks)} kernels: spot={sum(k['kind'] == 'spot' for k in ks)} corpus={sum(k['kind'] == 'corpus' for k in ks)} "
          f"pbt={sum(k['kind'] == 'pbt' for k in ks)}; py-true={sum(k['py'] for k in ks)}")
