"""#493b Mb1a (requirements §3 D6 "`np_cells.json`: total, explicit, pinned", OB-2; validation V4 / NC33):
the pip-suite half of the ROOT authority check of the NumPy element cells.

`verification/np_cells.json` is generated from NumPy 2.5.2 by `tools/np_cells/gen-np-data.py --probe` and
read by the compiler's two-sided differential (`crates/pyths_codegen_wasm/src/numrepr_np_controls.rs`, which
also pins the row count and sha256 against the compiler's own alphabet enums). This test:
  * hard-codes the closed alphabet INDEPENDENTLY of the file and requires the file's key set to equal it;
  * pins the header's row count and sha256 AS CONSTANTS and recomputes both from the rows;
  * runs the generator's own `--check` (JSON only, no NumPy);
  * NC33 (a)/(a')/(b)/(c): a copy of the file with an absent key / an edited result / a wrong row count / a
    wrong digest is RED under the same checks.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "verification" / "np_cells.json"
GEN = REPO / "tools" / "np_cells" / "gen-np-data.py"

# the pinned header (the NC23 pattern): regenerating the file is a reviewed change of BOTH constants
PINNED_ROWS = 3102
# r1 B2 / B3 (2026-10-30): 26 rows changed against the previous digest ddd0ce5c... -- the 24
# `cmp(NpAgree(int64|float64), Np(float32))` rows are `outside-agreement` (the generator now probes the
# views' VALUES below 2^53: the weak Python scalar is cast to float32 where `np.int64` / `np.float64`
# promote to float64), and `math.floor/ceil(NpAgree(int64))` carry the value-derived
# `"guard": "agreeRefuse-2p53"` column (the rows were previously written by fiat)
PINNED_SHA256 = "6ecc4d7fcf74a2feaffcb34ac5a03a0e4e40f230b75849146b627b3f6abde405"
PINNED_NUMPY = "2.5.2"

ELEM = ["Np(uint8)", "Np(int32)", "Np(int64)", "Np(float32)", "Np(float64)", "Np(bool)",
        "NpAgree(int64)", "NpAgree(float64)", "NpAgree(bool)"]
REPRS = ELEM + ["Int", "Float", "Bool"]
BINARY = ["add", "sub", "mul", "truediv", "floordiv", "mod", "pow", "and", "or", "xor", "lshift", "rshift",
          "eq", "ne", "lt", "le", "gt", "ge"]
UNARY = ["neg", "pos", "invert", "not", "abs", "int", "float", "truth", "index"]
MATH = ["sqrt", "fabs", "floor", "ceil", "exp", "log", "log2", "log10", "sin", "cos", "tan", "asin", "acos",
        "atan", "atan2", "pow", "hypot"]
STORES = ["uint8", "int32", "int64", "float32", "float64"]


def alphabet() -> set[str]:
    keys = set()
    for op in BINARY:
        for l in REPRS:
            for r in REPRS:
                if l in ELEM or r in ELEM:
                    keys.add(f"np:{op}({l},{r})")
    for op in UNARY:
        for x in ELEM:
            keys.add(f"np:{op}({x})")
    for f in MATH:
        if f in ("atan2", "pow", "hypot"):
            for l in REPRS:
                for r in REPRS:
                    if l in ELEM or r in ELEM:
                        keys.add(f"np:math.{f}({l},{r})")
        else:
            for x in ELEM:
                keys.add(f"np:math.{f}({x})")
    for d in STORES:
        for x in REPRS:
            keys.add(f"np:store[{d}]({x})")
    return keys


def sha(rows: dict) -> str:
    return hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()


def load():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def verify(data: dict) -> list[str]:
    """Every check of the authority, as a list of problems (empty = GREEN)."""
    rows, header = data["rows"], data["header"]
    keys = alphabet()
    problems = []
    if set(rows) != keys:
        problems.append(f"key set != alphabet (missing {len(keys - set(rows))}, extra {len(set(rows) - keys)})")
    if header["rows"] != len(rows) or header["rows"] != len(keys):
        problems.append(f"header rows {header['rows']} vs {len(rows)} rows vs alphabet {len(keys)}")
    if header["sha256"] != sha(rows):
        problems.append("header sha256 != canonical rows digest")
    if header["rows"] != PINNED_ROWS or header["sha256"] != PINNED_SHA256:
        problems.append("the pinned constants differ from the header (a regeneration is a reviewed change)")
    if header["numpy"] != PINNED_NUMPY:
        problems.append(f"NumPy {header['numpy']} != pinned {PINNED_NUMPY}")
    for k, r in rows.items():
        if r["outcome"] == "refuse":
            if r.get("reason") not in ("outside-lattice", "outside-agreement", "op-shaped", "cpython-typeerror"):
                problems.append(f"{k}: unknown refuse reason {r.get('reason')!r}")
                break
        elif r["outcome"] != "value" or r.get("result") not in REPRS:
            problems.append(f"{k}: malformed row {r}")
            break
        if "guard" in r and (r["guard"] != "agreeRefuse-2p53" or not k.startswith("np:math.")):
            problems.append(f"{k}: malformed guard {r}")
            break
    # r1 B3: the guard column is exactly the two value-derived rows (the compiler's `np_math_agree_guard`)
    guarded = sorted(k for k, r in rows.items() if "guard" in r)
    if guarded != ["np:math.ceil(NpAgree(int64))", "np:math.floor(NpAgree(int64))"]:
        problems.append(f"guard column != the floor/ceil agreement rows: {guarded}")
    return problems


def test_np_cells_is_total_explicit_and_pinned():
    assert verify(load()) == []
    # an alphabet point of each class is present and explicit (never an absent key)
    rows = load()["rows"]
    assert rows["np:add(Np(uint8),Int)"] == {"outcome": "value", "result": "Np(uint8)"}
    assert rows["np:pow(Np(bool),Np(bool))"]["reason"] == "outside-lattice"
    assert rows["np:add(NpAgree(int64),Np(uint8))"]["reason"] == "outside-agreement"
    assert rows["np:pow(NpAgree(int64),Int)"]["reason"] == "op-shaped"
    assert rows["np:sub(Np(bool),Bool)"]["reason"] == "cpython-typeerror"
    assert rows["np:truediv(NpAgree(int64),Int)"] == {"outcome": "value", "result": "NpAgree(float64)"}
    assert rows["np:store[float32](NpAgree(int64))"]["reason"] == "outside-agreement"
    # r1 B2: the agreement-vs-float32 comparisons are refused (value-derived), the float64 partner is a value cell
    assert rows["np:eq(NpAgree(int64),Np(float32))"]["reason"] == "outside-agreement"
    assert rows["np:lt(Np(float32),NpAgree(float64))"]["reason"] == "outside-agreement"
    assert rows["np:eq(NpAgree(int64),Np(float64))"] == {"outcome": "value", "result": "Np(bool)"}
    # r1 B3: the floor/ceil agreement rows carry the value-derived guard
    assert rows["np:math.floor(NpAgree(int64))"]["guard"] == "agreeRefuse-2p53"
    assert "guard" not in rows["np:math.floor(Np(int64))"]


def test_generator_check_is_green():
    r = subprocess.run([sys.executable, "-I", str(GEN), "--check"], capture_output=True, text=True, cwd=str(REPO))
    assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.parametrize("arm", ["a-absent-key", "a2-edited-result", "b-row-count", "c-sha256"])
def test_nc33_mutants_are_red(arm, tmp_path):
    data = load()
    if arm == "a-absent-key":
        del data["rows"]["np:add(Np(uint8),Np(uint8))"]
        data["header"]["rows"] -= 1
        data["header"]["sha256"] = sha(data["rows"])
    elif arm == "a2-edited-result":
        data["rows"]["np:add(Np(uint8),Np(uint8))"]["result"] = "Np(int64)"
        data["header"]["sha256"] = sha(data["rows"])
    elif arm == "b-row-count":
        data["header"]["rows"] += 1
    else:
        data["header"]["sha256"] = "00" * 32
    assert verify(data), f"NC33 {arm}: the mutated authority must be RED"
    # the generator's own --check sees (a)/(b)/(c) too (the edited result is the Rust differential's RED)
    if arm != "a2-edited-result":
        p = tmp_path / "np_cells.json"
        p.write_text(json.dumps(data), encoding="utf-8")
        src = GEN.read_text(encoding="utf-8").replace('OUT = ROOT / "verification" / "np_cells.json"', f"OUT = Path({str(p)!r})")
        g = tmp_path / "gen.py"
        g.write_text(src, encoding="utf-8")
        r = subprocess.run([sys.executable, "-I", str(g), "--check"], capture_output=True, text=True, cwd=str(REPO))
        assert r.returncode != 0, f"NC33 {arm}: the generator's --check must be RED: {r.stdout}"
