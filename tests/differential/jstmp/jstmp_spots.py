#!/usr/bin/env python3
"""#jstmp -- the shipped-path SPOT harness for the JS backend's compiler-temporary namespace.

For every case in cases.json (one per family of crates/pyths_codegen_js/src/js_temps.rs::
JS_TEMP_FAMILIES; generated + CPython-pinned by gen_jstmp_spots.py) the program is driven through
each of its arms and its stdout compared with the pinned `py -3.14` output:

    run       `pyths run <case>.py`
    compile   `pyths compile <case>.py -o <case>.js` + node (bare `pyths-runtime` imports rewired to
              runtime/src, exactly as tests/differential/run.mjs does)
    wasm      `pyths compile --target js+wasm` + node (the JS module importing its glue)
    bundle    `pyths bundle <entry>` + node (the case's `files` map is written next to the entry)
    emit      `pyths compile` only; the case's `assert_js` substrings must occur in the emitted
              module (a structural pin with no CPython oracle; #jsrt r2, used by the jsrt harness)

A case's `files` (sibling `.ps` modules) are compiled beside the entry on the compile / wasm arms
and the entry's bare specifiers are rewired to them, so a multi-module case runs on every arm.

INTEGRITY: every registered family has a case (a new family without a SPOT is RED), and the case
count equals the registry size.

Paired negative controls (each must turn the verdict RED):
    --mutant BIN   a test-faults pyths; every arm runs with `--test-fault js_temps_in_user_ns` (every
                   family spelled back as `__<family><suffix>`): every REACHABLE case must then differ
                   from CPython (a wrong value or a loud failure); a reachable case that stays green
                   is a vacuous SPOT and is RED.
    --base BIN     the pre-fix compiler: each case's `old` spelling must occur in the JS it emits (the
                   SPOT really collides with what the base minted), and reachable cases must differ.

`--report` prints one named line per arm (`[jstmp] case <family>[<arm>]: ok|RED`, and with `--mutant`
`[jstmp] mutant <family>[<arm>]: diverges|stays green` per reachable case and `[jstmp] mutant probe: ok|RED`),
so a reader can require each SPOT by name instead of counting.

Usage (repo root):
    python tests/differential/jstmp/jstmp_spots.py [--pyths BIN] [--mutant BIN] [--base BIN] [--report]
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
sys.path.insert(0, str(ROOT / "tests" / "conformance"))
import spawn  # noqa: E402  (THE capped spawner)
EXE = "pyths.exe" if sys.platform == "win32" else "pyths"
RUNTIME = ROOT / "runtime"
REGISTRY = ROOT / "crates" / "pyths_codegen_js" / "src" / "js_temps.rs"


def registry_families() -> list[str]:
    text = REGISTRY.read_text(encoding="utf-8")
    m = re.search(r"pub const JS_TEMP_FAMILIES: &\[&str\] = &\[(.*?)\n\];", text, re.S)
    if not m:
        raise SystemExit(f"cannot find JS_TEMP_FAMILIES in {REGISTRY}")
    body = "\n".join(l.split("//")[0] for l in m.group(1).splitlines())
    return re.findall(r'"([^"]+)"', body)


def rewire(js: str) -> str:
    idx = (RUNTIME / "src" / "index.js").as_uri()
    aio = (RUNTIME / "asyncio.js").as_uri()
    js = re.sub(r"""from\s+["']pyths-runtime/asyncio["']""", f'from "{aio}"', js)
    js = re.sub(r"""from\s+["']pyths-runtime/react["']""", f'from "{idx}"', js)
    js = re.sub(r"""from\s+["']pyths-runtime/stdlib/([a-zA-Z0-9_]+)["']""",
                lambda m: f'from "{(RUNTIME / "src" / "stdlib" / (m.group(1) + ".js")).as_uri()}"', js)
    # #534 C6: the link prologue and the never-inline runtime modules
    js = re.sub(r"""(import\s+|from\s+)["']pyths-runtime/(crm/[a-z0-9_]+|crm_link|refused)["']""",
                lambda m: f'{m.group(1)}"{(RUNTIME / "src" / (m.group(2) + ".js")).as_uri()}"', js)
    js = re.sub(r"""from\s+["']pyths-runtime["']""", f'from "{idx}"', js)
    return js


def sh(cmd, cwd=None, timeout=120, env=None):
    """Every process goes through THE capped spawner (1 GiB, a timeout; one process at a time)."""
    return spawn.run_capped([str(c) for c in cmd], cwd=str(cwd) if cwd else None, env=env,
                            timeout=timeout)


def write_case(case: dict, d: pathlib.Path) -> pathlib.Path:
    """Write the case program (+ its sibling modules) into `d`; return the entry path. A bundle
    case is a `.ps` project (the bundler's entry contract); every other case is a `.py` program."""
    src = d / ("case.ps" if "bundle" in case["arms"] else "case.py")
    src.write_text(case["src"], encoding="utf-8")
    for rel, text in case.get("files", {}).items():
        (d / rel).write_text(text, encoding="utf-8")
    return src


def run_arm(pyths: str, arm: str, case: dict, work: pathlib.Path, fault: bool,
            fault_name: str = "js_temps_in_user_ns") -> tuple[bool, str]:
    """(ok, stdout-or-error). `ok` False = a loud failure (compile / node error). `fault_name` is the
    test fault the mutant arm activates (the #jsrt harness reuses these runners with its own fault)."""
    pre = [pyths] + (["--test-fault", fault_name] if fault else [])
    d = work / f"{case['family']}_{arm}{'_m' if fault else ''}"
    d.mkdir(parents=True, exist_ok=True)
    src = write_case(case, d)
    env = {**os.environ, "PYTHS_NO_CACHE": "1"}
    if arm == "run":
        rc, out, err = sh(pre + ["run", str(src)], cwd=d, env=env)
        return (rc == 0, out if rc == 0 else err[-400:])
    if arm in ("compile", "wasm", "emit"):
        target = ["--target", "js+wasm"] if arm == "wasm" else []
        rc, out, err = sh(pre + ["compile", str(src), "-o", str(d / "case.js")] + target, cwd=d, env=env)
        if rc != 0:
            return (False, "compile: " + (err or out)[-400:])
        js = (d / "case.js").read_text(encoding="utf-8")
        if arm == "emit":
            # #jsrt r2: a STRUCTURAL arm (no CPython oracle -- e.g. an npm package import): every
            # pinned substring of `assert_js` must occur in the emitted module; `expected` is "".
            missing = [s for s in case["assert_js"] if s not in js]
            return (not missing, "" if not missing else "emit: missing " + repr(missing))
        # #jsrt r2: the case's sibling `.ps` modules are compiled beside the entry and the entry's
        # bare specifiers rewired to them (`from "helper"` -> `from "./helper.mjs"`), so a
        # multi-module case runs through `pyths compile` + node exactly like the bundle arm does
        for rel in case.get("files", {}):
            stem = pathlib.Path(rel).stem
            rc, out, err = sh(pre + ["compile", str(d / rel), "-o", str(d / f"{stem}.js")], cwd=d, env=env)
            if rc != 0:
                return (False, f"compile {rel}: " + (err or out)[-400:])
            (d / f"{stem}.mjs").write_text(rewire((d / f"{stem}.js").read_text(encoding="utf-8")),
                                           encoding="utf-8")
            js = re.sub(r'from\s+"(?:\./)?' + re.escape(stem) + r'(?:\.js)?"', f'from "./{stem}.mjs"', js)
        # the run.mjs recipe: the entry is rewired into `case.run.mjs`; a co-located glue is
        # rewired in place (the entry imports it relatively)
        (d / "case.run.mjs").write_text(rewire(js), encoding="utf-8")
        glue = d / "case.glue.js"
        if arm == "wasm" and not glue.exists():
            return (False, "the js+wasm arm emitted no glue (no function admitted to WASM)")
        if glue.exists():
            glue.write_text(rewire(glue.read_text(encoding="utf-8")), encoding="utf-8")
        rc, out, err = sh(["node", str(d / "case.run.mjs")], cwd=d)
        return (rc == 0, out if rc == 0 else err[-400:])
    if arm == "bundle":
        rc, out, err = sh(pre + ["bundle", str(src), "-o", str(d / "bundle.mjs")], cwd=d, env=env)
        if rc != 0:
            return (False, "bundle: " + (err or out)[-400:])
        b = d / "bundle.mjs"
        b.write_text(rewire(b.read_text(encoding="utf-8")), encoding="utf-8")
        rc, out, err = sh(["node", str(b)], cwd=d)
        return (rc == 0, out if rc == 0 else err[-400:])
    raise SystemExit(f"unknown arm {arm}")


def norm(s: str) -> str:
    return s.replace("\r\n", "\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pyths", default=os.environ.get("PYTHS_BIN") or str(ROOT / "target" / "release" / EXE))
    ap.add_argument("--mutant")
    ap.add_argument("--base")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--report", action="store_true")
    a = ap.parse_args(argv)
    report = (lambda line: print(f"[jstmp] {line}", flush=True)) if a.report else (lambda line: None)
    for k in ("pyths", "mutant", "base"):
        if getattr(a, k):
            setattr(a, k, str(pathlib.Path(getattr(a, k)).resolve()))
    data = json.loads((HERE / "cases.json").read_text(encoding="utf-8"))
    cases = data["cases"]
    fams = registry_families()
    red: list[str] = []
    have = {c["family"] for c in cases}
    for f in fams:
        if f not in have:
            red.append(f"INTEGRITY: family `{f}` has no SPOT in cases.json")
    for f in have - set(fams):
        red.append(f"INTEGRITY: case family `{f}` is not registered in JS_TEMP_FAMILIES")
    work = pathlib.Path(tempfile.mkdtemp(prefix="jstmp_", dir=ROOT / "target"))
    n_arm = 0
    try:
        if a.mutant:
            # the mutant must be a REAL test-faults build that accepts the fault and still runs a
            # non-colliding program exactly -- otherwise every case "diverges" vacuously (a binary
            # without `--test-fault`, a crash on every program)
            probe = {"family": "probe", "arms": ["run"], "src": "t = 0\nfor i in range(3):\n    t += i\nprint(t)\n"}
            ok, out = run_arm(a.mutant, "run", probe, work, True)
            if not ok or norm(out) != "3\n":
                red.append(f"MUTANT PROBE: `{a.mutant} --test-fault js_temps_in_user_ns run` did not run a "
                           f"non-colliding program exactly ({out[-200:]!r}) -- not a usable test-faults build")
            report(f"mutant probe: {'ok' if ok and norm(out) == '3' + chr(10) else 'RED'}")
        for c in cases:
            exp = norm(c["expected"])
            for arm in c["arms"]:
                ok, out = run_arm(a.pyths, arm, c, work, False)
                n_arm += 1
                if not ok or norm(out) != exp:
                    red.append(f"{c['family']}[{arm}]: expected {exp!r}, got {'ERROR ' if not ok else ''}{out!r}")
                report(f"case {c['family']}[{arm}]: {'ok' if ok and norm(out) == exp else 'RED'}")
            if a.mutant and c["reachable"]:
                for arm in c["arms"]:
                    ok, out = run_arm(a.mutant, arm, c, work, True)
                    if ok and norm(out) == exp:
                        red.append(f"MUTANT {c['family']}[{arm}]: the pre-fix spelling stayed green (vacuous SPOT)")
                    report(f"mutant {c['family']}[{arm}]: {'stays green' if ok and norm(out) == exp else 'diverges'}")
            # `pre_fix` = what the BASE compiler did with this SPOT: "collides" (it minted `old` and
            # the program goes wrong -- the bug class), or "safe" (the family was already outside
            # the user namespace before #jstmp: the `fresh_temp` families and the `$`-infix ones;
            # the SPOT is then a regression guard, and only the mutant can turn it RED).
            if a.base and c["pre_fix"] == "collides":
                d = work / f"{c['family']}_base"
                d.mkdir(parents=True, exist_ok=True)
                src = write_case(c, d)
                arm0 = c["arms"][0]
                tgt = ["--target", "js+wasm"] if arm0 == "wasm" else []
                if arm0 == "bundle":
                    sh([a.base, "bundle", str(src), "-o", str(d / "case.js")], cwd=d)
                else:
                    sh([a.base, "compile", str(src), "-o", str(d / "case.js")] + tgt, cwd=d)
                js = (d / "case.js").read_text(encoding="utf-8") if (d / "case.js").exists() else ""
                if not re.search(r"(?<![A-Za-z0-9_$])" + re.escape(c["old"]) + r"(?![A-Za-z0-9_$])", js):
                    red.append(f"BASE {c['family']}: the base JS never mints `{c['old']}` (the SPOT misses the old temp)")
                if c["reachable"]:
                    ok, out = run_arm(a.base, arm0, c, work, False)
                    if ok and norm(out) == exp:
                        red.append(f"BASE {c['family']}[{arm0}]: the base compiler was already CPython-exact (not a collision)")
    finally:
        if not a.keep:
            shutil.rmtree(work, ignore_errors=True)
    print(f"[jstmp] {len(cases)} cases / {len(fams)} families / {n_arm} arms"
          + (" + mutant" if a.mutant else "") + (" + base" if a.base else ""))
    for r in red:
        print("  RED", r)
    print("[jstmp] RED" if red else "[jstmp] GREEN")
    return 1 if red else 0


if __name__ == "__main__":
    raise SystemExit(main())
