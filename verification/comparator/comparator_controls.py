#!/usr/bin/env python3
"""comparator_controls.py -- the paired negative controls of the comparator's LAYER 2 (run_comparator.sh).

    LEAN4EXPORT_BIN=... NANODA_BIN=... python comparator/comparator_controls.py     (from verification/)

Layer 2 claims: the exported PythExpandVerify environment re-type-checks in an INDEPENDENT kernel (nanoda_bin) with
the axioms pinned. Each control runs the REAL run_comparator.sh from a scratch copy of verification/comparator/ and
requires the verdict its property implies:

  green-before       unmutated copy, the real exporter + kernel            -> exit 0, "OK: independent kernel accepted"
  unset-binaries     LEAN4EXPORT_BIN / NANODA_BIN unset (each, and both)   -> exit 3 "layer 2 is REQUIRED" (never SKIP)
  tampered-export    one exported theorem's proof term replaced by another
                     theorem's (the exporter wrapped, the export bytes
                     changed in flight)                                    -> RED from nanoda, no "OK:" line
  narrowed-footprint `propext` dropped from the copy's permitted_axioms    -> RED from nanoda, no "OK:" line
  vacuity twin       the copy's `"$NANODA_BIN" "$CFG"` line neutered       -> the tampered export goes GREEN, which
                                                                              proves the RED above came from the kernel

Layer 1 (lake build + the two axiom-footprint gates) is the comparator's other half and has its own paired controls
(`whole_tree_axiom_gate.py selftest`); here it is replaced by a PATH shim that records it was called, so each control
costs one export + one kernel run. `lake env <exporter>` still runs the real lake in the real verification/ tree.
Exit 0 iff every control held.
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
VERIF = HERE.parent
OK_LINE = "OK: independent kernel accepted the export within the pinned axiom footprint."
REQUIRED_LINE = "layer 2 is REQUIRED"
NANODA_LINE = '"$NANODA_BIN" "$CFG"'
# nanoda reports a rejected declaration by panicking with the reason; each planted RED is pinned to ITS reason
KERNEL_DEFEQ = "assertion failed: self.def_eq("                  # a proof term whose type is not the claim's
KERNEL_PROPEXT = "depends on propext which was not found"         # an axiom outside the permitted footprint

TAMPER = r'''
import json, sys
lines = sys.stdin.read().splitlines()
thms = [i for i, l in enumerate(lines) if l.startswith('{"thm":')]
if len(thms) < 2:
    sys.exit("tamper: fewer than two theorems in the export")
# the LAST theorem gets the proof term of the nearest earlier theorem whose TYPE differs
last = json.loads(lines[thms[-1]])
for j in reversed(thms[:-1]):
    other = json.loads(lines[j])
    if other["thm"]["type"] != last["thm"]["type"] and other["thm"]["value"] != last["thm"]["value"]:
        last["thm"]["value"] = other["thm"]["value"]
        lines[thms[-1]] = json.dumps(last, separators=(",", ":"))
        sys.stderr.write(f"tamper: theorem name#{last['thm']['name']} now carries the proof of name#{other['thm']['name']}\n")
        break
else:
    sys.exit("tamper: no donor theorem with a different type")
sys.stdout.write("\n".join(lines) + "\n")
'''


def _exe(p: Path, body: str) -> None:
    p.write_text(body, encoding="utf-8", newline="\n")
    p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def build_scratch(tmp: Path) -> tuple[Path, Path]:
    """tmp/verification/comparator/{run_comparator.sh, nanoda-config.json} + a shim dir for layer 1."""
    comp = tmp / "verification" / "comparator"
    comp.mkdir(parents=True)
    for f in ("run_comparator.sh", "nanoda-config.json"):
        shutil.copy2(HERE / f, comp / f)
    shims = tmp / "shims"
    shims.mkdir()
    real_lake = shutil.which("lake")
    if not real_lake:
        raise SystemExit("comparator_controls: lake is REQUIRED (the exporter runs inside `lake env`)")
    py = sys.executable
    # layer 1 is shimmed (its own controls: whole_tree_axiom_gate.py selftest); `lake env` is the real one, run in the
    # real verification/ tree so the exporter reads the built .olean files
    _exe(shims / "lake", f'#!/usr/bin/env bash\nif [ "${{1:-}}" = env ]; then cd "{VERIF}" && exec "{real_lake}" "$@"; fi\n'
                         f'echo "[shim] layer-1 lake $*"\n')
    _exe(shims / "python", f'#!/usr/bin/env bash\nif [ "${{1:-}}" = - ]; then exec "{py}" "$@"; fi\n'
                           f'echo "[shim] layer-1 python $*"\n')
    return comp, shims


def run(comp: Path, shims: Path, env_over: dict) -> tuple[int, str]:
    env = {k: v for k, v in os.environ.items() if k not in ("LEAN4EXPORT_BIN", "NANODA_BIN")}
    env["PATH"] = f"{shims}{os.pathsep}{env['PATH']}"
    env.update({k: v for k, v in env_over.items() if v is not None})
    r = subprocess.run(["bash", str(comp / "run_comparator.sh")], cwd=str(comp), env=env, capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=7200)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def main() -> int:
    exporter, kernel = os.environ.get("LEAN4EXPORT_BIN", ""), os.environ.get("NANODA_BIN", "")
    if not (exporter and kernel and os.access(exporter, os.X_OK) and os.access(kernel, os.X_OK)):
        print("COMPARATOR-CONTROLS: RED -- LEAN4EXPORT_BIN and NANODA_BIN must name the built binaries "
              "(the controls need the real exporter and kernel; never a skip)", file=sys.stderr)
        return 2
    bad: list[str] = []
    tmp = Path(tempfile.mkdtemp(prefix="comparator-controls-"))
    try:
        comp, shims = build_scratch(tmp)
        both = {"LEAN4EXPORT_BIN": exporter, "NANODA_BIN": kernel}

        def expect(name: str, rc: int, out: str, *, green: bool, need: tuple = (), forbid: tuple = ()) -> None:
            ok = (rc == 0) == green and all(n in out for n in need) and not any(f in out for f in forbid)
            why = next((ln.strip() for ln in out.splitlines() if any(n in ln for n in need)), "") if need else ""
            print(f"[comparator-controls] {name}: rc={rc} {'GREEN' if rc == 0 else 'RED'} "
                  f"(expected {'GREEN' if green else 'RED'}) -> {'OK' if ok else 'CONTROL FAILED'}"
                  + (f" [{why}]" if why else ""), flush=True)
            if not ok:
                bad.append(f"{name}: rc={rc}\n{out[-2000:]}")

        rc, out = run(comp, shims, both)
        expect("green-before", rc, out, green=True, need=(OK_LINE, "[shim] layer-1 lake build"))
        if rc != 0:
            print("COMPARATOR-CONTROLS: FAIL (green-before RED: no planted RED can be attributed)", file=sys.stderr)
            print(out[-3000:], file=sys.stderr)
            return 1
        for name, over in (("unset LEAN4EXPORT_BIN", {"NANODA_BIN": kernel}),
                           ("unset NANODA_BIN", {"LEAN4EXPORT_BIN": exporter}),
                           ("unset both", {})):
            rc, out = run(comp, shims, over)
            expect(name, rc, out, green=False, need=(REQUIRED_LINE,), forbid=(OK_LINE, "SKIP"))
            if rc != 3:
                bad.append(f"{name}: exit {rc}, expected the REQUIRED exit 3")
        # the exporter, wrapped: the real export, one theorem's proof swapped in flight
        (tmp / "tamper.py").write_text(TAMPER, encoding="utf-8")
        wrapped = tmp / "lean4export_tampered"
        _exe(wrapped, f'#!/usr/bin/env bash\nset -o pipefail\n"{exporter}" "$@" | "{sys.executable}" "{tmp / "tamper.py"}"\n')
        tampered = {"LEAN4EXPORT_BIN": str(wrapped), "NANODA_BIN": kernel}
        rc, out = run(comp, shims, tampered)
        expect("tampered export (a theorem carries another theorem's proof)", rc, out, green=False,
               need=("tamper: theorem name#", KERNEL_DEFEQ), forbid=(OK_LINE,))
        # the pinned footprint narrowed: our theorems use propext, so the kernel must refuse them
        cfgp = comp / "nanoda-config.json"
        orig_cfg = cfgp.read_text(encoding="utf-8")
        cfg = json.loads(orig_cfg)
        if "propext" not in cfg.get("permitted_axioms", []):
            bad.append("nanoda-config.json no longer permits propext -- re-aim the narrowed-footprint control")
        cfg["permitted_axioms"] = [a for a in cfg["permitted_axioms"] if a != "propext"]
        cfgp.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        rc, out = run(comp, shims, both)
        expect("narrowed footprint (propext not permitted)", rc, out, green=False, need=(KERNEL_PROPEXT,),
               forbid=(OK_LINE,))
        cfgp.write_text(orig_cfg, encoding="utf-8")
        # vacuity twin: with the kernel call neutered, the tampered export must go GREEN (the RED was the kernel's)
        sh = comp / "run_comparator.sh"
        orig_sh = sh.read_text(encoding="utf-8")
        if orig_sh.count(NANODA_LINE) != 1:
            bad.append(f"run_comparator.sh no longer has exactly one `{NANODA_LINE}` line -- re-aim the twin")
        else:
            sh.write_text(orig_sh.replace(NANODA_LINE, "true # TWIN: kernel call neutered"), encoding="utf-8", newline="\n")
            rc, out = run(comp, shims, tampered)
            expect("vacuity twin (kernel call neutered; tampered export)", rc, out, green=True, need=(OK_LINE,))
            sh.write_text(orig_sh, encoding="utf-8", newline="\n")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    for b in bad:
        print(f"CONTROL FAILED {b}", file=sys.stderr)
    print(f"COMPARATOR-CONTROLS: {'FAIL' if bad else 'PASS'}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
