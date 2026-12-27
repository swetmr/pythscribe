"""The `linc-table` gate (scripts/gen_linc.py --check, plans/PLAN_LINC.md §2.4) and its paired negative controls
N1-N6: each plants ONE fault in the tree, runs the gate, requires RED on the equality the fault breaks, and restores
the tree byte for byte. The gate is GREEN on the tree itself.

    py -3.14 -m pytest tests/linc/test_gen_linc.py -q          (needs target/release/pyths, node, CPython 3.14.7)
"""
from __future__ import annotations

import contextlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
GEN = REPO / "scripts" / "gen_linc.py"
TABLE = REPO / "admission" / "inclusion.json"
NAMES = REPO / "admission" / "cpython_names.json"
RT = REPO / "runtime" / "src"


def gate(*extra: str) -> tuple[int, str]:
    p = subprocess.run([sys.executable, str(GEN), "--check", *extra], capture_output=True, text=True, cwd=REPO)
    return p.returncode, p.stdout + p.stderr


def gen(*args: str) -> None:
    p = subprocess.run([sys.executable, str(GEN), *args], capture_output=True, text=True, cwd=REPO)
    assert p.returncode == 0, p.stdout + p.stderr


def twin_paths() -> list[Path]:
    sys.path.insert(0, str(REPO / "scripts"))
    import gen_linc
    names = json.loads(NAMES.read_text(encoding="utf-8"))
    table = json.loads(TABLE.read_text(encoding="utf-8"))
    return list(gen_linc.twins(names, table))


@contextlib.contextmanager
def planted(*paths: Path):
    """Restore every listed file (and every twin) byte for byte after the control."""
    keep = {p: (p.read_bytes() if p.exists() else None) for p in set(paths) | set(twin_paths()) | {TABLE, NAMES}}
    try:
        yield
    finally:
        for p, b in keep.items():
            if b is None:
                p.unlink(missing_ok=True)
            else:
                p.write_bytes(b)


def red_on(out: str, g: str) -> bool:
    return any(line.startswith(f"[gen_linc] RED {g}") for line in out.splitlines())


def test_gate_green_on_the_tree():
    rc, out = gate()
    assert rc == 0 and "linc-table: OK" in out, out


def test_n1_edited_twin_row_is_red():
    twin = REPO / "crates" / "pyths_codegen_js" / "src" / "linc_table.rs"
    with planted(twin):
        text = twin.read_text(encoding="utf-8")
        assert '"sqrt"' in text
        twin.write_text(text.replace('"sqrt"', '"sqrt_"', 1), encoding="utf-8", newline="\n")
        rc, out = gate()
        assert rc == 1 and red_on(out, "G1"), out
    assert gate()[0] == 0


def test_n2_table_row_the_runtime_lacks_is_red():
    with planted():
        t = json.loads(TABLE.read_text(encoding="utf-8"))
        assert "fma" not in t["A"]["math"]
        t["A"]["math"] = sorted(t["A"]["math"] + ["fma"])  # a CPython name the shim does not implement
        TABLE.write_text(json.dumps(t, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
        gen("--twins")
        rc, out = gate()
        assert rc == 1 and red_on(out, "G2"), out
        assert not red_on(out, "G1"), out  # the twins agree with the (faulty) table: only the runtime equality is RED
    assert gate()[0] == 0


def test_n3_hand_added_facade_export_is_red():
    facade = RT / "stdlib" / "math.facade.js"
    with planted(facade):
        text = facade.read_text(encoding="utf-8")
        facade.write_text(text.replace("__lincRegisterModule(", "export const abs = __impl.abs;\n__lincRegisterModule(", 1),
                          encoding="utf-8", newline="\n")
        rc, out = gate()
        assert rc == 1 and red_on(out, "G3: facade math"), out
    assert gate()[0] == 0


def test_n3b_reopened_host_fallthrough_is_red():
    rt = RT / "runtime.js"
    with planted(rt):
        text = rt.read_text(encoding="utf-8")
        # (the gate of `pyBoundMethod`, the dynamic read; the private-spelling read has the same line)
        anchor = ("    // THE admission decision of a dynamic read, before any lookup arm (host pre-arms included).\n"
                  "    const g = __lincGate(obj, name, strict);\n")
        assert text.count(anchor) == 1
        rt.write_text(text.replace(anchor, "    const g = __LINC_GO; // FAULT: the gate is skipped\n"), encoding="utf-8",
                      newline="\n")
        rc, out = gate()
        assert rc == 1 and red_on(out, "G3: owner list: host members reachable"), out
    assert gate()[0] == 0


def test_n4_admitting_a_host_name_is_red():
    with planted():
        t = json.loads(TABLE.read_text(encoding="utf-8"))
        t["A"]["math"] = sorted(t["A"]["math"] + ["abs"])  # the shim exports it; CPython's math has no `abs`
        TABLE.write_text(json.dumps(t, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
        gen("--twins")
        rc, out = gate()
        assert rc == 1 and red_on(out, "G4: A:math"), out
    assert gate()[0] == 0


def test_n5_stale_evidence_is_red():
    rt = RT / "runtime.js"
    with planted(rt):
        cur = json.loads(subprocess.run([sys.executable, str(GEN), "--hashes"], capture_output=True, text=True,
                                        cwd=REPO).stdout)
        t = json.loads(TABLE.read_text(encoding="utf-8"))
        t["evidence"] = dict(t.get("evidence") or {}, **cur)
        TABLE.write_text(json.dumps(t, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
        rc, out = gate("--evidence")
        assert not red_on(out, "G5"), out  # the evidence names the current runtime + binary
        text = rt.read_text(encoding="utf-8")
        anchor = "function __lincAbsent(obj, owner, name, strict) {\n"
        assert text.count(anchor) == 1
        rt.write_text(text.replace(anchor, anchor + "    void 0; // FAULT: a changed function body, no re-run\n"),
                      encoding="utf-8", newline="\n")
        rc, out = gate("--evidence")
        assert rc == 1 and red_on(out, "G5: evidence runtime_sha256"), out


def test_n6_deleted_cpython_name_is_red():
    with planted():
        n = json.loads(NAMES.read_text(encoding="utf-8"))
        assert "getsizeof" in n["modules"]["sys"]["dir"]
        n["modules"]["sys"]["dir"].remove("getsizeof")
        NAMES.write_text(json.dumps(n, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
        rc, out = gate()
        assert rc == 1 and red_on(out, "G6 sys.dir"), out
    assert gate()[0] == 0


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))


# ---- `--no-oracle`: G1-G4 alone, the form release.sh's fast path runs on a host where the names were not recorded
def test_no_oracle_is_green_on_the_tree_and_says_what_it_left_out():
    rc, out = gate("--no-oracle")
    assert rc == 0 and "linc-table: OK" in out and "NOT RUN: G6 oracle, G5 evidence" in out, out


def test_no_oracle_still_reds_edited_probe_sources():
    with planted():
        n = json.loads(NAMES.read_text(encoding="utf-8"))
        n["user_src"] = n["user_src"] + "x = 1\n"
        NAMES.write_text(json.dumps(n, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
        rc, out = gate("--no-oracle")
        assert rc == 1 and red_on(out, "G6: the committed probe sources"), out
    assert gate("--no-oracle")[0] == 0


def test_no_oracle_is_refused_outside_the_check():
    p = subprocess.run([sys.executable, str(GEN), "--hashes", "--no-oracle"], capture_output=True, text=True, cwd=REPO)
    assert p.returncode == 2 and "--no-oracle goes with --check alone" in p.stderr, p.stdout + p.stderr


def test_no_oracle_still_reds_an_edited_twin_row():
    twin = REPO / "crates" / "pyths_codegen_js" / "src" / "linc_table.rs"
    with planted(twin):
        text = twin.read_text(encoding="utf-8")
        twin.write_text(text.replace('"sqrt"', '"sqrt_"', 1), encoding="utf-8", newline="\n")
        rc, out = gate("--no-oracle")
        assert rc == 1 and red_on(out, "G1"), out
    assert gate("--no-oracle")[0] == 0


def test_no_oracle_still_reds_a_table_row_the_runtime_lacks():
    with planted():
        t = json.loads(TABLE.read_text(encoding="utf-8"))
        t["A"]["math"] = sorted(t["A"]["math"] + ["fma"])
        TABLE.write_text(json.dumps(t, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
        gen("--twins")
        rc, out = gate("--no-oracle")
        assert rc == 1 and red_on(out, "G2"), out
    assert gate("--no-oracle")[0] == 0


def test_no_oracle_does_not_combine_with_the_evidence_check():
    rc, out = gate("--no-oracle", "--evidence")
    assert rc == 2 and "--no-oracle goes with --check alone" in out, out
