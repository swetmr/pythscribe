#!/usr/bin/env python3
"""#jsrt -- the shipped-path SPOT harness for the JS backend's compiler-RESERVED user-identifier mapping
(crates/pyths_codegen_js/src/reserved.rs::sanitize_ident; the derived set reserved::compiler_reserved_names,
committed as verification/reserved-names.txt).

For every case in cases.json (generated + CPython-pinned by gen_jsrt_spots.py: the three witnesses that
found the class, one representative per reserved-name prefix family, one per user-name emission site, the
property-position GREEN pin, the module-level inline-helper binding) the program is driven through each of
its arms and its stdout compared with the pinned `py -3.14` output:

    run       `pyths run <case>.py`
    compile   `pyths compile <case>.py -o <case>.js` + node (bare `pyths-runtime` imports rewired to
              runtime/src, exactly as tests/differential/run.mjs does)
    wasm      `pyths compile --target js+wasm` + node (the JS module importing its glue)
    bundle    `pyths bundle <entry>` + node (the case's `files` map is written next to the entry)
    emit      `pyths compile` only; the case's `assert_js` substrings must occur in the emitted module
              (structural, no oracle: the unlisted-npm-package import of r2)

r2 (the r1 review's B1 / B2 / B3 / SF-1): the module INTERFACE carries the PYTHON name
(`export { pyLen$ as pyLen }`, `reserved::export_name`); the cases `site_39`..`site_43` pin a sibling's
namespace / getattr / hasattr / call reads, the named import, a helper-named WASM-routed def (glue
agreement), @component props + rest, and the npm import spelling -- each on `compile` AND `bundle`
where a sibling is involved.

INTEGRITY: every prefix family of the committed reserved set (`py`, `__py`, `Py`, `__UNBOUND`, `__reqNum`,
inline-only) has a case binding one of its names; every bound name is in the committed set; the set is
non-empty on both sides (manifest names + inline-only names).

Paired negative controls (each must turn the verdict RED):
    --mutant BIN   a test-faults pyths; every arm runs with `--test-fault js_reserved_in_user_ns` (the
                   pre-fix mapping: JS reserved words only): every REACHABLE case must then differ from
                   CPython (a wrong value or a loud failure); a reachable case that stays green is a
                   vacuous SPOT and is RED.
    --base BIN     the pre-fix compiler (fix/js-tmp-names 02c82498 or older): every reachable case must
                   differ from CPython under it.

Usage (repo root):
    python tests/differential/jsrt/jsrt_spots.py [--pyths BIN] [--mutant BIN] [--base BIN]
Env: PYTHS_BIN.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import shutil
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent.parent.parent
sys.path.insert(0, str(HERE.parent / "jstmp"))
import jstmp_spots as jt  # noqa: E402  (the arm runners: run / compile / wasm / bundle + node)

EXE = "pyths.exe" if sys.platform == "win32" else "pyths"
FAULT = "js_reserved_in_user_ns"
TABLE = ROOT / "verification" / "reserved-names.txt"
EMIT = ROOT / "crates" / "pyths_codegen_js" / "src" / "emit.rs"


def reserved_names() -> list[str]:
    return [l.strip() for l in TABLE.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")]


def manifest_names() -> set[str]:
    m = re.search(r"pub const EMITTABLE_RUNTIME_SYMBOLS: &\[&str\] = &\[(.*?)\n\];", EMIT.read_text(encoding="utf-8"), re.S)
    if not m:
        raise SystemExit(f"cannot find EMITTABLE_RUNTIME_SYMBOLS in {EMIT}")
    return set(re.findall(r'"([A-Za-z_][A-Za-z0-9_]*)"', m.group(1)))


def family_of(n: str) -> str:
    if n == "__UNBOUND":
        return "__UNBOUND"
    if n == "__reqNum":
        return "__reqNum"
    if n.startswith("__py"):
        return "__py"
    if n.startswith("py"):
        return "py"
    if n.startswith("Py"):
        return "Py"
    return "inline"


def norm(s: str) -> str:
    return s.replace("\r\n", "\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pyths", default=os.environ.get("PYTHS_BIN") or str(ROOT / "target" / "release" / EXE))
    ap.add_argument("--mutant")
    ap.add_argument("--base")
    ap.add_argument("--keep", action="store_true")
    a = ap.parse_args(argv)
    for k in ("pyths", "mutant", "base"):
        if getattr(a, k):
            setattr(a, k, str(pathlib.Path(getattr(a, k)).resolve()))
    data = json.loads((HERE / "cases.json").read_text(encoding="utf-8"))
    cases = data["cases"]
    reserved = reserved_names()
    rset = set(reserved)
    manifest = manifest_names()
    red: list[str] = []
    # integrity: the committed set is two-sided and every family has a SPOT
    if not (rset & manifest):
        red.append("INTEGRITY: no manifest name in the committed reserved set")
    if not (rset - manifest):
        red.append("INTEGRITY: no inline-only name in the committed reserved set")
    have = {family_of(n) for c in cases for n in c["names"]}
    for fam in sorted({family_of(n) for n in reserved}):
        if fam not in have:
            red.append(f"INTEGRITY: reserved-name family `{fam}` has no SPOT in cases.json")
    for c in cases:
        for n in c["names"]:
            if n not in rset:
                red.append(f"INTEGRITY: case {c['id']} binds `{n}`, which is not in {TABLE.name}")
    work = pathlib.Path(tempfile.mkdtemp(prefix="jsrt_", dir=ROOT / "target"))
    n_arm = 0
    try:
        if a.mutant:
            probe = {"family": "probe", "arms": ["run"], "src": "def g(xs):\n    return len(xs)\nprint(g([1, 2]))\n"}
            ok, out = jt.run_arm(a.mutant, "run", probe, work, True, fault_name=FAULT)
            if not ok or norm(out) != "2\n":
                red.append(f"MUTANT PROBE: `{a.mutant} --test-fault {FAULT} run` did not run a non-colliding "
                           f"program exactly ({out[-200:]!r}) -- not a usable test-faults build")
        for c in cases:
            exp = norm(c["expected"])
            case = dict(c, family=c["id"])  # the arm runner keys its scratch dir on `family`
            for arm in c["arms"]:
                ok, out = jt.run_arm(a.pyths, arm, case, work, False)
                n_arm += 1
                if not ok or norm(out) != exp:
                    red.append(f"{c['id']}[{arm}]: expected {exp!r}, got {'ERROR ' if not ok else ''}{out!r}")
            if a.mutant and c["reachable"]:
                for arm in c["arms"]:
                    ok, out = jt.run_arm(a.mutant, arm, case, work, True, fault_name=FAULT)
                    if ok and norm(out) == exp:
                        red.append(f"MUTANT {c['id']}[{arm}]: the pre-fix mapping stayed green (vacuous SPOT)")
            if a.base and c["reachable"]:
                arm0 = c["arms"][0]
                ok, out = jt.run_arm(a.base, arm0, dict(case, family=c["id"] + "_base"), work, False)
                if ok and norm(out) == exp:
                    red.append(f"BASE {c['id']}[{arm0}]: the base compiler was already CPython-exact (not a collision)")
    finally:
        if not a.keep:
            shutil.rmtree(work, ignore_errors=True)
    print(f"[jsrt] {len(cases)} cases / {len(reserved)} reserved names ({len(rset & manifest)} manifest + "
          f"{len(rset - manifest)} inline-only) / {n_arm} arms" + (" + mutant" if a.mutant else "")
          + (" + base" if a.base else ""))
    for r in red:
        print("  RED", r)
    print("[jsrt] RED" if red else "[jsrt] GREEN")
    return 1 if red else 0


if __name__ == "__main__":
    raise SystemExit(main())
