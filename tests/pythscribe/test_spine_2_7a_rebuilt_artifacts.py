"""Spine 2.7a M-E (`plans/PLAN_spine_2_7a.md` §5 M-E): every COMMITTED artifact was rebuilt by the 2.7a compiler.

For each committed `**/__pythscribe__/**/manifest.json`: `artifacts.verify` passes (integrity), the module carries
an `exports` table with the kernel's row (it is TABLED), and the row SATISFIES the soundness implications against
the `py -3.14` Python check (never "equals an expectation"): (G-a) `not py => mutates_reason set` and
`mutates >= PY`; (G-b) `py and narrowed => mutates == PY`. Paired control: a forged narrowed row
(`mutates = []`, no reason) on a mutating kernel is RED on the same checker.

A later emitter / runtime change (e.g. the bigint or 609a branches) re-emits these bytes: re-run
`python -m pythscribe.build --force` on the six example modules before the tag. The STALE-ARTIFACT gate is
`test_every_committed_artifact_is_byte_identical_to_a_fresh_compile` below (each committed `.wasm` == a fresh
compile of its own `.ps` by the current compiler; paired control: a one-byte-stale module is RED). The freeze
gate cannot see this: it compiles BASE and HEAD from source and never reads the committed bytes.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from conftest import REPO, gate, oracle_314
from pythscribe.artifacts import verify
from pythscribe.runtime import abi

ORACLE_PROG = r"""
import ast, json, sys
sys.path.insert(0, sys.argv[1])
from pythscribe.runtime import mutated_list_params, unsupported_list_use
out = {}
for path, fn in json.loads(sys.argv[2]):
    tree = ast.parse(open(path, encoding="utf-8").read())
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == fn)
    names = [a.arg for a in node.args.args]
    out[path] = {"py": unsupported_list_use(node) is None,
                 "PY": sorted(i for i, n in enumerate(names) if n in mutated_list_params(node))}
print(json.dumps(out))
"""


def _manifests() -> list[Path]:
    out = subprocess.run(["git", "ls-files", "**/__pythscribe__/**/manifest.json"], cwd=REPO, capture_output=True,
                         text=True, check=True, timeout=60).stdout.split()
    return [REPO / p for p in out]


def _oracle(pairs: list[tuple[str, str]]) -> dict:
    r = subprocess.run([*oracle_314(), "-c", ORACLE_PROG, str(REPO), json.dumps(pairs)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def row_problems(row: dict | None, py: bool, PY: list[int]) -> list[str]:
    if row is None:
        return ["no exports row (TABLE-LESS or missing)"]
    bad = []
    reason = row["mutates_reason"]
    if not py and reason is None:
        bad.append("(G-a) Python refuses but the row narrows")
    if not set(row["mutates"]) >= set(PY):
        bad.append(f"(G-a) mutates {row['mutates']} does not cover PY {PY}")
    if py and reason is None and row["mutates"] != PY:
        bad.append(f"(G-b) py and narrowed but mutates {row['mutates']} != PY {PY}")
    return bad


@pytest.fixture(scope="module")
def committed():
    rows = []
    for m in _manifests():
        man = json.loads(m.read_text(encoding="utf-8"))
        adir = m.parent
        info = verify(adir, function=man["function"], expected_source_sha256=man["source_sha256"])
        table = abi.exports_table(abi.read_abi_section(info.wasm.read_bytes()))
        rows.append((adir, man["function"], (table or {}).get(man["function"]), table is not None))
    oracle = _oracle([(str(adir / f"{fn}.ps"), fn) for adir, fn, _, _ in rows])
    return rows, oracle


def test_every_committed_artifact_verifies_is_tabled_and_its_row_satisfies_g(committed):
    rows, oracle = committed
    assert len(rows) >= 21
    bad = []
    for adir, fn, row, tabled in rows:
        o = oracle[str(adir / f"{fn}.ps")]
        bad += [f"{adir.relative_to(REPO)}: {p}" for p in (row_problems(row, o["py"], o["PY"]) if tabled else ["TABLE-LESS"])]
    assert not bad, "\n".join(bad)


def test_control_a_forged_narrowed_row_is_red(committed):
    rows, oracle = committed
    hit = next((r, oracle[str(r[0] / f"{r[1]}.ps")]) for r in rows if r[2] and r[2]["mutates"])
    (adir, fn, row, _), o = hit
    forged = {**row, "mutates": [], "mutates_reason": None}
    assert row_problems(forged, o["py"], o["PY"]), (fn, o)


def fresh_wasm(adir: Path, fn: str, work: Path, pyths: Path) -> bytes:
    """The bytes the CURRENT compiler emits for a committed artifact's own `.ps` (the build's own command:
    `--target js+wasm`, the compiler's wasm-opt pass off, exactly as `pythscribe.build.build_kernel` runs it)."""
    from pythscribe.build.optimizer import compiler_pass_off_env

    work.mkdir(parents=True, exist_ok=True)
    ps = work / f"{fn}.ps"
    ps.write_bytes((adir / f"{fn}.ps").read_bytes())
    r = subprocess.run([str(pyths), "compile", str(ps), "--target", "js+wasm", "-o", str(work / f"{fn}.js"), "--no-dts",
                        "--quiet"], capture_output=True, text=True, cwd=str(work), env=compiler_pass_off_env(work), timeout=60)
    assert r.returncode == 0, r.stderr
    return (work / f"{fn}.wasm").read_bytes()


def stale_problems(committed_bytes: bytes, fresh_bytes: bytes, where: str) -> list[str]:
    return [] if committed_bytes == fresh_bytes else [f"{where}: committed .wasm != a fresh compile of its .ps (stale: rebuild)"]


def test_every_committed_artifact_is_byte_identical_to_a_fresh_compile(committed, tmp_path):
    """The STALE-ARTIFACT gate: an emitter / ABI change after M-E (bigint, 609a, ...) that is not followed by the
    rebuild goes RED here (the freeze gate compiles each side from source and cannot see committed bytes)."""
    from pythscribe.build import BuildError, find_pyths
    try:
        pyths = find_pyths()
    except BuildError as e:
        gate(False, str(e))
    rows, _ = committed
    bad, compared = [], 0
    for i, (adir, fn, _row, _t) in enumerate(rows):
        man = json.loads((adir / "manifest.json").read_text(encoding="utf-8"))
        if (man.get("optimizer") or {}).get("applied"):
            continue  # an optimized artifact is compared by the optimizer tests, not byte-for-byte here
        bad += stale_problems((adir / f"{fn}.wasm").read_bytes(), fresh_wasm(adir, fn, tmp_path / str(i), pyths),
                              str(adir.relative_to(REPO)))
        compared += 1
    assert compared >= 21, f"only {compared} committed artifacts compared (anti-vacuity floor)"
    assert not bad, "\n".join(bad)


def test_control_a_stale_artifact_is_red(committed, tmp_path):
    from pythscribe.build import find_pyths
    adir, fn, _row, _t = committed[0][0]
    fresh = fresh_wasm(adir, fn, tmp_path, find_pyths())
    stale = bytearray(fresh)
    stale[-1] ^= 0xFF  # one byte of an older emission
    assert stale_problems(bytes(stale), fresh, fn) and not stale_problems(fresh, fresh, fn)
