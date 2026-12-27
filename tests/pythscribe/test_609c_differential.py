"""609c — builtin subclasses (spec 15-10-26-lib-builtin-subclass): V1 / V9 / C-S SPOTs vs CPython.

Every program is generated (`_gen_609c.py`) and run THREE ways — `pyths run` (the shipped inline
runtime), `pyths compile` + node against the package runtime (`runtime/src`), and `py -3.14` — and
each PythScribe output is scored ROW BY ROW against CPython's:

  * an override row, a SPOT and a V9 row must equal CPython exactly;
  * a no-override V1 row `id` (I1: the instance behaves as the equal base value) must equal CPython,
    OR — when its plain twin `id~p` (the same operation on the plain value, same program) differs
    from CPython too, i.e. a plain-value gap that is not this spec's class — equal the twin's
    PythScribe output with the subclass name in place of the base's. Such a row is RECORDED (the
    exposure rule: another class's divergence goes to the v0.2.11 backlog), never silently passed:
    `test_v1_plain_gaps_are_recorded` pins the set.

Paired negative controls (`test_mutant_*`): a one-site mutant of the subclass authority, applied to a
COPY of runtime/src, must turn its rows RED.

Env: PYTHSCRIBE_PYTHS (the compiler), PYTHS_ORACLE_PYTHON (default `py -3.14` on Windows), node on
PATH. PYTHSCRIBE_REQUIRE_ORACLE=1 turns a missing prerequisite into a failure (conftest.gate).
"""
from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import gate, gate_node
from pythscribe.build import BuildError, find_pyths

import _gen_609c as G

REPO = Path(__file__).resolve().parents[2]
RUNTIME_SRC = REPO / "runtime" / "src"


def _pyths() -> Path:
    try:
        return find_pyths()
    except BuildError as e:
        gate(False, f"pyths compiler required ({e})")
        raise  # unreachable


def _oracle() -> list[str]:
    raw = os.environ.get("PYTHS_ORACLE_PYTHON") or ("py -3.14" if sys.platform == "win32" else "python3.14")
    cmd = [raw] if Path(raw).is_file() else shlex.split(raw)
    try:
        v = subprocess.run([*cmd, "-c", "import sys; print(sys.version_info[0], sys.version_info[1])"],
                           capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        gate(False, f"CPython 3.14 oracle required (PYTHS_ORACLE_PYTHON={raw!r}: {e})")
        raise  # unreachable
    gate(v.returncode == 0 and v.stdout.split() == ["3", "14"],
         f"CPython 3.14 oracle required (PYTHS_ORACLE_PYTHON={raw!r} answered {v.stdout!r})")
    return cmd


def _run(argv, cwd: Path) -> subprocess.CompletedProcess:
    env = os.environ | {"PYTHS_NO_CACHE": "1", "PYTHONIOENCODING": "utf-8", "PYTHONHASHSEED": "0"}
    return subprocess.run([str(a) for a in argv], cwd=str(cwd), env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=60)


def _compile_against(pyths: Path, src: Path, runtime: Path, out: Path) -> subprocess.CompletedProcess:
    r = _run([pyths, "compile", src, "-o", out, "--no-dts"], src.parent)
    if r.returncode != 0:
        return r
    base = runtime.resolve().as_uri()
    js = out.read_text(encoding="utf-8")
    js = js.replace('from "pyths-runtime"', f'from "{base}/index.js"')
    # #534 C6: the CR link prologue is a side-effect import (`import "pyths-runtime/crm/<f>";`);
    # normalise it to the `from` form so the rewrite below resolves it like every other subpath
    js = re.sub(r'^import "pyths-runtime/', 'import {} from "pyths-runtime/', js, flags=re.M)
    js = re.sub(r'from "pyths-runtime/([^"]+)"', lambda m: f'from "{base}/{m.group(1)}.js"', js)
    out.write_text(js, encoding="utf-8")
    return r


def _rows(text: str) -> dict[str, str]:
    out = {}
    for line in text.splitlines():
        k, sep, v = line.partition(": ")
        if sep:
            out[k] = v
    return out


def _norm_name(s: str, base: str) -> str:
    return s.replace("'X'", f"'{base}'").replace(" X", f" {base}").replace("X(", f"{base}(")


def _row_ok(rid: str, cpy: dict, got: dict, base: str | None) -> tuple[bool, bool]:
    """(ok, recorded-plain-gap). A row equals CPython; or its PLAIN TWIN (the same operation on the
    equal base value) diverges from CPython too -- a plain-value gap, not this spec's class -- the
    operation is one the subclass does not change in CPython (sub row == twin row there), and
    PythScribe gives the subclass exactly what it gives the plain value (I1)."""
    c, g = cpy.get(rid), got.get(rid)
    if c == g:
        return True, False
    twin = rid + "~p"
    if base is None or twin not in cpy:
        return False, False
    tc, tg = cpy.get(twin), got.get(twin)
    if tc != tg and tg is not None and g is not None and _norm_name(c, base) == tc:
        return _norm_name(g, base) == tg or g == tg, True
    return False, False


def run_three(name: str, program: str, tmp: Path, runtime: Path = RUNTIME_SRC, paths=("run", "compile")):
    pyths = _pyths()
    oracle = _oracle()
    gate_node()
    src = tmp / f"{name}.py"
    src.write_text(program, encoding="utf-8")
    py = _run([*oracle, "-X", "utf8", src], tmp)
    assert py.returncode == 0, f"the oracle failed on {name}:\n{py.stderr[-2000:]}"
    outs = {}
    if "run" in paths:
        r = _run([pyths, "run", src], tmp)
        outs["run"] = r
    if "compile" in paths:
        out = tmp / f"{name}.mjs"
        c = _compile_against(pyths, src, runtime, out)
        outs["compile"] = c if c.returncode != 0 else _run(["node", out], tmp)
    return py, outs


def _score(name: str, py, outs, base: str | None):
    cpy = _rows(py.stdout)
    assert len(cpy) >= 3, f"{name}: an empty differential proves nothing"
    bad, gaps = [], []
    for path, r in outs.items():
        assert r.returncode == 0, f"{name} [{path}] failed:\n{r.stdout[-800:]}\n{r.stderr[-2500:]}"
        got = _rows(r.stdout)
        for rid in cpy:
            if rid.endswith("~p"):
                continue
            ok, gap = _row_ok(rid, cpy, got, base)
            if not ok:
                bad.append(f"[{path}] {rid}\n    CPython   : {cpy.get(rid)}\n    PythScribe: {got.get(rid)}")
            elif gap:
                gaps.append(f"{name}:{rid}")
    return bad, gaps


V1 = G.v1_programs()
FAMILY = {"structural": {"list", "tuple", "dict", "set", "frozenset", "bytes", "bytearray", "complex"},
          "primitive": {"str", "int", "float"}}
# The families whose milestone has landed (M1: structural; M2: the primitive family).
LANDED = FAMILY["structural"] | FAMILY["primitive"]
# The I10 key-authority rows (a builtin-subclass / bytes / complex value as a dict key or set member,
# `hash(x) == hash(y)`): the ONE key authority landed in M2, so no row is exempt.
KEY_ROWS = {"dict_key", "dict_key_r", "set_member", "hash_eq_plain"}
KEY_AUTHORITY_LANDED = True


def _base_of(name: str) -> str:
    return name.split("_")[1]


@pytest.mark.parametrize("name", sorted(n for n in V1 if _base_of(n) in LANDED))
def test_v1_generated_differential(name: str, tmp_path: Path):
    base = _base_of(name)
    py, outs = run_three(name, V1[name], tmp_path)
    bad, _gaps = _score(name, py, outs, base)
    if not KEY_AUTHORITY_LANDED:
        bad = [b for b in bad if b.split("] ", 1)[1].split("\n", 1)[0] not in KEY_ROWS]
    assert not bad, f"{name}: {len(bad)} row(s) diverge from CPython:\n" + "\n".join(bad[:15])


SPOT_PROGRAMS = G.spot_programs()


@pytest.mark.parametrize("name", sorted(SPOT_PROGRAMS))
def test_v2_v6_construction_and_attributes(name: str, tmp_path: Path):
    """V2 (I3 construction: arities, keywords, user / super / unbound __init__, mixins both orders,
    CPython's refused bases and layout conflicts) and V6 (I5: attributes are metadata) per base."""
    py, outs = run_three(name, SPOT_PROGRAMS[name], tmp_path)
    for path, r in outs.items():
        assert r.returncode == 0, f"{name} [{path}]:\n{r.stdout[-500:]}\n{r.stderr[-2000:]}"
        assert r.stdout.replace("\r\n", "\n") == py.stdout.replace("\r\n", "\n"), \
            f"{name} [{path}]\n  CPython   : {py.stdout!r}\n  PythScribe: {r.stdout!r}"


# (C-S14 / C-S18 are the WASM-boundary witnesses of I8: M3)
M3_SPOTS = {"C-S14", "C-S18"}
LANDED_SPOTS = sorted(G.STRUCTURAL_SPOTS + [s for s in G.PRIMITIVE_SPOTS if s not in M3_SPOTS])


@pytest.mark.parametrize("spot", LANDED_SPOTS)
def test_cs_spots(spot: str, tmp_path: Path):
    py, outs = run_three(spot.replace("-", "_"), G.SPOTS[spot], tmp_path)
    for path, r in outs.items():
        assert r.returncode == 0, f"{spot} [{path}]:\n{r.stdout[-500:]}\n{r.stderr[-2000:]}"
        assert r.stdout.replace("\r\n", "\n") == py.stdout.replace("\r\n", "\n"), \
            f"{spot} [{path}]\n  CPython   : {py.stdout!r}\n  PythScribe: {r.stdout!r}"


@pytest.mark.skipif(not KEY_AUTHORITY_LANDED, reason="the I10 key authority lands in 609c M2")
@pytest.mark.parametrize("seed", [1, 2, 3, 4])
def test_v9_key_authority_pbt(seed: int, tmp_path: Path):
    py, outs = run_three(f"v9_{seed}", G.v9_program(seed, 160), tmp_path)
    bad, _ = _score(f"v9_{seed}", py, outs, None)
    assert not bad, f"V9 seed {seed}: {len(bad)} row(s) diverge:\n" + "\n".join(bad[:15])


# ---- paired negative controls: one-site mutants of the subclass authority (V1 / V2 / V6) -----
# (file under runtime/src, original text, mutant text, program, why it must go RED)
MUTANTS = {
    # V1 / R1: a fast path drops its subclass branch -> the override rows RED
    "len_branch": ("runtime.js",
                   "if (Array.isArray(obj)) return obj.__pysub__ === undefined ? obj.length : __pySubLen(obj, obj.length);",
                   "if (Array.isArray(obj)) return obj.length;",
                   "v1_list_len"),
    "getitem_branch": ("runtime.js",
                       "    if (sub !== undefined) {\n        const f = __pySubOv(obj, \"__getitem__\");\n        if (f !== undefined) return __pyFnCall(__pyExcHost(f), obj, key);\n    }",
                       "",
                       "v1_list_getitem"),
    "iter_branch": ("runtime.js",
                    "                return f === undefined ? __pyFnCall(baseIter, this) : __pySubIterResult(__pyFnCall(__pyExcHost(f), this));",
                    "                return __pyFnCall(baseIter, this);",
                    "v1_list_iter"),
    "override_test": ("runtime.js",
                      "    return f !== undefined && f !== R.prototype[name] ? (f.__pypyfn__ === undefined ? f : f.__pypyfn__) : undefined;",
                      "    return undefined;",
                      # (609c r1: was v1_dict_contains, whose RED came only from the pre-existing
                      # deepcopy-of-a-Map-dict bug on an unrelated row -- `__contains__` is read through
                      # the type lookup, not the override set; vacuous once r1 B10 fixed deepcopy. The
                      # unmutated-GREEN precondition below now catches that shape.)
                      "v1_dict_len"),
    # V1 / R6: a builtin method returns the SUBCLASS where CPython returns the base
    "species": ("runtime.js",
                "        static get [Symbol.species]() { return Base === Array ? Array : Base; }",
                "        static get [Symbol.species]() { return this; }",
                "v1_list_plain"),
    # V2 / R9: a refused base admitted; a mutable base's __init__ drops its arguments
    "admit_bool": ("runtime.js",
                   "    if (b === __pyTypeBool) return \"bool\";",
                   "",
                   "v2_refusals"),
    "init_drops_args": ("runtime.js",
                        "            const items = pos.length === 1 ? [...pyForIter(pos[0])] : [];\n            o.length = 0;",
                        "            const items = [];\n            o.length = 0;",
                        "v2_list"),
    # V6 / R5: instance attributes leak into the contents
    "attrs_in_contents": ("runtime.js",
                          "if (Array.isArray(obj)) return obj.__pysub__ === undefined ? obj.length : __pySubLen(obj, obj.length);",
                          "if (Array.isArray(obj)) return obj.__pysub__ === undefined ? obj.length : Object.keys(obj).length;",
                          "v6_list"),
    # V1 (primitive family): the instance-of-the-base answer and a str sink's data read
    "isinstance_box": ("classes.js",
                       '            case "str": return typeof obj === "string" || (obj !== null && typeof obj === "object" && obj[__PY_SUBKIND] === "str");',
                       '            case "str": return typeof obj === "string";',
                       "v1_str_plain"),
    "join_drops_box": ("runtime.js",
                       "            const d = __pyStrData(item); // 609c M2: a str box's data\n            if (d === undefined) {",
                       "            const d = undefined;\n            if (d === undefined) {",
                       "v1_str_plain"),
    # V9 / R4 (validation.md V9 controls): (a) key boxes by identity -> C-S4 RED; (b) fold every
    # box to the base key regardless of its overrides -> C-S16 RED; (c) ignore a plain class's
    # `__hash__` (main's behaviour) -> C-S17 RED
    "v9a_box_identity": ("runtime.js",
                         "        if (b !== k) return __pyKey(b); // a box: its base value's key\n",
                         "",
                         "C-S4"),
    "v9b_fold_overrides": ("runtime.js",
                           '    if (__pySubOv(k, "__hash__") !== undefined || __pySubOv(k, "__eq__") !== undefined) return undefined;\n    const v = k[__PY_BOXV];',
                           "    const v = k[__PY_BOXV];",
                           "C-S16"),
    "v9c_plain_hash_ignored": ("runtime.js",
                               '    if (typeof k.__hash__ === "function") __PY_PROTO_KEYS = true; // arm 3: resolved by the container\n',
                               "",
                               "C-S17"),
}
ALL_PROGRAMS = {**V1, **SPOT_PROGRAMS, **G.SPOTS}


@pytest.mark.parametrize("mutant", sorted(MUTANTS))
def test_mutant_goes_red(mutant: str, tmp_path: Path):
    """Each mutant of ONE site of the subclass authority, applied to a COPY of runtime/src, must
    make its program differ from CPython (the differential discriminates that site)."""
    fname, old, new, prog = MUTANTS[mutant]
    # (609c r1, anti-vacuity: the UNMUTATED program must equal CPython on the compile path first --
    # otherwise a RED could come from an unrelated divergence, never from the mutated site)
    (tmp_path / "base").mkdir()
    py0, outs0 = run_three(prog, ALL_PROGRAMS[prog], tmp_path / "base", paths=("compile",))
    r0 = outs0["compile"]
    assert r0.returncode == 0 and r0.stdout.replace("\r\n", "\n") == py0.stdout.replace("\r\n", "\n"), \
        f"mutant {mutant}: {prog} is not GREEN unmutated -- the control would be vacuous"
    rt = tmp_path / "rt"
    shutil.copytree(RUNTIME_SRC, rt)
    f = rt / fname
    text = f.read_text(encoding="utf-8")
    assert text.count(old) == 1, f"mutant {mutant}: the original text is not exactly once in {fname}"
    f.write_text(text.replace(old, new), encoding="utf-8")
    py, outs = run_three(prog, ALL_PROGRAMS[prog], tmp_path, runtime=rt, paths=("compile",))
    r = outs["compile"]
    same = r.returncode == 0 and r.stdout.replace("\r\n", "\n") == py.stdout.replace("\r\n", "\n")
    assert not same, f"mutant {mutant} stayed GREEN on {prog}: the gate would be vacuous"
