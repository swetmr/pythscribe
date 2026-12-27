#!/usr/bin/env python3
"""lean_ram_gate -- the RAM budget of the Lean gate, per declaration and per process.

WHY: one `decide +kernel` over a generated table of strings took PythExpandVerify.lean from 1.8 GB to
14.6 GB and `axiomgate` to 16 GB (kernel evaluation of `String.toList` decodes UTF-8 per character with no
term sharing). Nothing failed; the build just needed a bigger machine. The owner's rule: the Lean gate must
fit a 16 GB CI runner and must never take more than twice the RAM of the v0.2.9 run.

TWO TIERS, both enforced by Lean itself during `lake build`, before any RAM is spent. Lean counts heartbeats
in small allocations, deterministically, on every OS, and the KERNEL honours the limit as well as the
elaborator:
  1. `maxHeartbeats` in verification/lakefile.toml's `leanOptions` is a backstop against an unbounded
     blow-up in ANY declaration, by any route (`decide`, `rfl`, `simp`, an instance, a compile). It has to
     admit ordinary `simp` proofs, whose allocations are mostly short-lived garbage, so it is too wide to
     hold the RAM rule itself: 300 strings in a kernel evaluation fit inside it at 4.7 GB.
  2. KERNEL_HEARTBEATS bounds each kernel evaluation (`decide +kernel`), where allocations are retained in
     the kernel's caches: a limit of 20000 stopped the blow-up at 2.9 GB. Every such site must be under
     `set_option maxHeartbeats <n> in` on its own declaration, with n <= KERNEL_HEARTBEATS, or a `leanOptions`
     entry on its target, with n <= LIBRARY_HEARTBEATS (for a file whose statement lock admits no option
     line, such as ExcPropagation.lean).

This script guards those two authorities and measures what they cannot see:
  check     (seconds, no Lean) both tiers are in force: the package budget is present and within
            CEILING_HEARTBEATS, no lakefile line re-opens it (a target's `leanOptions` only lowers it, to
            at most LIBRARY_HEARTBEATS), every kernel evaluation has its tighter limit, and a source only ever
            LOWERS the budget. Runs its own planted-mutant controls first.
  selftest  (about a minute, runs Lean) the paired negative control through the shipped path: a planted
            kernel evaluation over a table of strings, under the required limit, in a throwaway lake package
            with THIS lakefile's option line, must fail the build with a heartbeat timeout; the same fact in
            the right form must pass under the same limit; and the planted evaluation itself must pass once
            the limit is doubled, so what stopped it was the limit.
  measure   (minutes) a fresh `lake build` of a temp copy + `axiomgate`, each step's largest process and
            whole-tree peak compared with the PEAK_* budgets. This is what holds the RAM rule: a per-declaration
            budget cannot see a file whose many small declarations add up, and the package budget is only a
            backstop. It runs at release (scripts/release.sh, after the Lean gate), not per merge: it costs one
            more full build. Its paired control, the peak reader on a known allocation, runs first in the same
            run. A step that cannot run is a failure, never a skip.

Exit codes: 0 pass; 1 budget violated / control failed; 2 usage or environment error.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "comparator"))
from lean_lex import LeanLexError, code_lines  # noqa: E402  (the ONE comment/string-aware Lean view)

LAKEFILE = HERE / "lakefile.toml"
# The largest package budget this gate accepts. Raising it is a decision about the RAM rule, not a build fix.
CEILING_HEARTBEATS = 60000
# The tighter limit on a declaration that evaluates in the kernel...
KERNEL_HEARTBEATS = 10000
# ...or on a whole library that has to carry it in the lakefile: its simp proofs count too, so it needs more
# room, and that is safe only on a small file (a kernel evaluation at this limit retains up to 2.9 GB).
LIBRARY_HEARTBEATS = 20000
# 2 x the v0.2.9 peak of each step, measured 2026-10-30 (see verification/README.md, "Lean RAM budget").
PEAK_BUDGET_MB = {"build": 3800, "axiomgate": 5600}
# A build's concurrent `lean` processes add up: the CI-runner ceiling, for the whole tree at once.
TREE_BUDGET_MB = 12000
# A hung `lake` is a failed step, not a hung gate. A full build plus axiomgate takes minutes.
RUN_TIMEOUT_S = 3600
TIMEOUT_MARK = "maximum number of heartbeats"
HEARTBEATS = re.compile(r"\bmaxHeartbeats\b")
LIMIT_IN = re.compile(r"^set_option\s+maxHeartbeats\s+(\d+)\s+in\s*$")
# The flag, not the phrase: `decide` takes its config items in any order and on any line, so this runs over a
# file's blanked code as one string (`kernel_site_lines`, the ONE scanner). `-kernel` and `kernel := false` are no sites.
KERNEL_SITE = re.compile(r"\+\s*kernel\b|\bkernel\s*:=\s*true\b")
# Where a command opens: any line at column 0 (so an unlisted command kind is still seen, failing closed), or an
# indented declaration. The walk-back from a kernel site stops at the first of these.
COMMAND_START = re.compile(r"^\S|^\s+(?:@\[|private\b|protected\b|noncomputable\b|unsafe\b|partial\b|theorem\b|lemma\b|"
                           r"example\b|def\b|abbrev\b|instance\b|structure\b|class\b|inductive\b|opaque\b|axiom\b|"
                           r"macro\b|syntax\b|elab\b|notation\b|#\w)")


# ---- check: the budget exists, and nothing re-opens it -------------------------------------------------
def budget_of(text: str) -> int | None:
    """The package-level budget in lakefile text; None when absent or not a positive integer."""
    value = tomllib.loads(text).get("leanOptions", {}).get("maxHeartbeats")
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def target_limits(text: str) -> dict[str, int]:
    """Per-target budgets, over every `[[...]]` kind (`lean_exe` takes `leanOptions` as `lean_lib` does):
    {root module: heartbeats}. Values are checked by `lakefile_violations`."""
    limits = {}
    for targets in tomllib.loads(text).values():
        for target in targets if isinstance(targets, list) else ():
            value = target.get("leanOptions", {}).get("maxHeartbeats") if isinstance(target, dict) else None
            if value is not None:
                limits[target.get("root", target["name"])] = value
    return limits


def lakefile_violations(text: str, ceiling: int = CEILING_HEARTBEATS) -> list[str]:
    budget = budget_of(text)
    if budget is None:
        return ["lakefile.toml: no `leanOptions.maxHeartbeats` budget"]
    bad = []
    if budget > ceiling:
        bad.append(f"lakefile.toml: maxHeartbeats {budget} exceeds the ceiling {ceiling}")
    for name, value in target_limits(text).items():
        if not isinstance(value, int) or isinstance(value, bool) or not 0 < value <= LIBRARY_HEARTBEATS:
            bad.append(f"lakefile.toml: target {name}: maxHeartbeats {value} is not in 1..{LIBRARY_HEARTBEATS}")
    # A `leanOptions` line holding the budget and nothing else is the only place it may appear: `moreLeanArgs`
    # and a second option on the line (`synthInstance.maxHeartbeats`) re-open it unseen
    for i, line in enumerate(text.split("\n"), 1):
        s = line.split("#", 1)[0]
        if "maxHeartbeats" in s and not re.fullmatch(r"\s*leanOptions\s*=\s*\{\s*maxHeartbeats\s*=\s*\d+\s*\}\s*", s):
            bad.append(f"lakefile.toml:{i}: a heartbeat setting outside `leanOptions`: {line.strip()}")
    return bad


def kernel_site_lines(lines: list[str]) -> list[int]:
    """The line index of every kernel evaluation in a file's blanked code. ONE scanner: the gate and its count."""
    code = "\n".join(lines)
    return [code.count("\n", 0, m.start()) for m in KERNEL_SITE.finditer(code)]


def declaration_limit(lines: list[str], i: int) -> int | None:
    """The `set_option maxHeartbeats <n> in` on the command holding line index `i`, if any. It has to sit directly
    on that command: a limit on an earlier one never counts, whatever kind of command this is."""
    j = i
    while j >= 0 and not COMMAND_START.match(lines[j]):
        j -= 1
    j -= 1
    while j >= 0 and not lines[j].strip():     # a doc comment is blanked by the lexer
        j -= 1
    m = LIMIT_IN.match(lines[j]) if j >= 0 else None
    return int(m.group(1)) if m else None


def source_violations(sources: dict[str, str], limits: dict[str, int] | None = None) -> list[str]:
    """`limits`: the per-target budgets of the lakefile, by root module."""
    limits = limits or {}
    bad = []
    for name, src in sources.items():
        try:
            lines = code_lines(src)
        except LeanLexError as e:
            bad.append(f"{name}: UNLEXABLE (fail closed): {e}")
            continue
        for i, line in enumerate(lines):
            if HEARTBEATS.search(line):
                m = LIMIT_IN.match(line)
                if not m or not 0 < int(m.group(1)) <= KERNEL_HEARTBEATS:
                    bad.append(f"{name}:{i + 1}: only `set_option maxHeartbeats <n> in` on a declaration, with n in "
                               f"1..{KERNEL_HEARTBEATS}, is allowed: {line.strip()}")
        if Path(name).stem not in limits:
            for i in kernel_site_lines(lines):
                if declaration_limit(lines, i) is None:
                    bad.append(f"{name}:{i + 1}: kernel evaluation with no limit on its own declaration and no target "
                               f"limit: {lines[i].strip()}")
    return bad


def lean_sources() -> dict[str, str]:
    files = [f for f in HERE.rglob("*.lean") if ".lake" not in f.parts]
    if not files:
        raise SystemExit(2)
    return {str(f.relative_to(HERE)): f.read_text(encoding="utf-8") for f in files}


def check_controls(lakefile: str) -> list[str]:
    """Planted mutants of the two scans: each must be RED, and the clean twins GREEN."""
    budget = budget_of(lakefile)
    fails = []
    # `count=1`: the package line only, which comes before any target. A library line left in place keeps these
    # two mutants on the package arm (rewriting both let the library arm mask the ceiling arm).
    package = re.compile(r"(?m)^(leanOptions\s*=\s*\{\s*maxHeartbeats\s*=\s*)\d+")
    mutants = {
        "budget removed": re.sub(r"(?m)^leanOptions.*\n", "", lakefile, count=1),
        "budget above the ceiling": package.sub(rf"\g<1>{CEILING_HEARTBEATS + 1}", lakefile, count=1),
        "budget zero (unlimited)": package.sub(r"\g<1>0", lakefile, count=1),
        "a second option on the budget line": re.sub(r"(?m)^(leanOptions\s*=\s*\{\s*maxHeartbeats\s*=\s*\d+)",
                                                     r"\g<1>, synthInstance.maxHeartbeats = 0", lakefile, count=1),
        "override in moreLeanArgs": lakefile + '\n[[lean_lib]]\nname = "X"\nmoreLeanArgs = ["-DmaxHeartbeats=0"]\n',
        "library limit above its tier":
            lakefile + f'\n[[lean_lib]]\nname = "X"\nleanOptions = {{ maxHeartbeats = {LIBRARY_HEARTBEATS + 1} }}\n',
        "exe limit unlimited": lakefile + '\n[[lean_exe]]\nname = "X"\nleanOptions = { maxHeartbeats = 0 }\n',
        "exe limit above its tier":
            lakefile + f'\n[[lean_exe]]\nname = "X"\nleanOptions = {{ maxHeartbeats = {LIBRARY_HEARTBEATS + 1} }}\n',
    }
    for name, text in mutants.items():
        if not lakefile_violations(text):
            fails.append(f"lakefile mutant stayed GREEN: {name}")
    if budget is None or lakefile_violations(lakefile):
        fails.append("the real lakefile is not GREEN")
    limited = "set_option maxHeartbeats 100 in\ntheorem a : True := trivial\n\n"
    src_mutants = {
        "raised in a declaration": "set_option maxHeartbeats 0 in\ntheorem t : True := trivial\n",
        "above the kernel tier": f"set_option maxHeartbeats {KERNEL_HEARTBEATS + 1} in\ntheorem t : True := trivial\n",
        "raised for the file": "set_option maxHeartbeats 999999\n",
        "raised after a comment": "/- x /- y -/ -/ set_option maxHeartbeats 0 in\ntheorem t : True := trivial\n",
        "raised inside a proof": "theorem t : True := by\n  set_option maxHeartbeats 0 in\n  trivial\n",
        "kernel site with no limit": "theorem t : True := by decide +kernel\n",
        "kernel site, a flag first": "theorem t : True := by decide +revert +kernel\n",
        "kernel site, a negated flag first": "theorem t : True := by decide -zetaReduce +kernel\n",
        "kernel site, a flag after": "theorem t : True := by decide +kernel +revert\n",
        "kernel site, flag on the next line": "theorem t : True := by\n  decide\n    +kernel\n",
        "kernel site, config form": "theorem t : True := by decide (kernel := true)\n",
        "kernel site, config form across lines": "theorem t : True := by decide (kernel :=\n  true)\n",
        "kernel site, config structure": "theorem t : True := by decide (config := { kernel := true })\n",
        "kernel site, limit on the previous declaration": limited + "theorem t : True := by decide +kernel\n",
        "kernel site in a structure, limit on the previous declaration":
            limited + "structure S where\n  p : True := by decide +kernel\n",
        "kernel site in a #check, limit on the previous declaration":
            limited + "#check (by decide +kernel : True)\n",
        "kernel site in an indented declaration, limit on the previous declaration":
            limited + "  theorem t : True := by decide +kernel\n",
        "kernel site in an unlisted command, limit on the previous declaration":
            limited + "seal t in theorem u : True := by decide +kernel\n",
        "kernel site hidden in a macro": 'macro "go" : tactic => `(tactic| decide +kernel)\n',
    }
    for name, src in src_mutants.items():
        if not source_violations({"Planted.lean": src}):
            fails.append(f"source mutant stayed GREEN: {name}")
    if not source_violations({"Planted.lean": "/- unterminated\n"}):
        fails.append("an unlexable source stayed GREEN")
    clean = {"declaration limit": "set_option maxHeartbeats 100 in\n/-- doc -/\ntheorem t : True := by\n"
                                  "  decide +kernel\n",
             "the kernel tier itself": f"set_option maxHeartbeats {KERNEL_HEARTBEATS} in\n"
                                       "theorem t : True := by decide +kernel\n",
             "an indented declaration's own limit": "set_option maxHeartbeats 100 in\n"
                                                    "  theorem t : True := by decide +kernel\n",
             "a flag on the next line, after an unrelated declaration":
                 "theorem a : True := trivial\n\nset_option maxHeartbeats 100 in\ntheorem t : True := by\n"
                 "  decide\n    +kernel\n",
             "a negated flag": "theorem t : True := by decide -kernel\n",
             "a false config": "theorem t : True := by decide (kernel := false)\n",
             "a flag in a comment": "theorem t : True := trivial -- decide +kernel\n",
             "a flag in a string": 'def s : String := "decide +kernel"\n',
             }
    for name, src in clean.items():
        if source_violations({"Planted.lean": src}):
            fails.append(f"a compliant source went RED: {name}")
    if source_violations({"Planted.lean": "theorem t : True := by decide +kernel\n"}, {"Planted": 100}):
        fails.append("a kernel site under a target limit went RED")
    for name, src in {"doc comment": "/-- `maxHeartbeats` -/\ntheorem t : True := trivial\n",
                      "line comment": "theorem t : True := trivial -- maxHeartbeats\n",
                      "string": 'def s : String := "maxHeartbeats"\n'}.items():
        if source_violations({"Planted.lean": src}):
            fails.append(f"a mention in a {name} went RED")
    return fails


def cmd_check() -> int:
    text = LAKEFILE.read_text(encoding="utf-8")
    fails = check_controls(text)
    if fails:
        print("PAIRED CONTROL FAILED:\n  " + "\n  ".join(fails), file=sys.stderr)
        return 1
    bad = lakefile_violations(text) + source_violations(lean_sources(), target_limits(text))
    if bad:
        print("lean-ram-gate: RED\n  " + "\n  ".join(bad), file=sys.stderr)
        return 1
    sources = lean_sources()
    sites = sum(len(kernel_site_lines(code_lines(src))) for src in sources.values())
    print(f"lean-ram-gate check: package budget {budget_of(text)} (ceiling {CEILING_HEARTBEATS}); "
          f"{sites} kernel evaluation(s), each under a declaration limit <= {KERNEL_HEARTBEATS} or a target "
          f"limit <= {LIBRARY_HEARTBEATS}; {len(sources)} .lean files")
    return 0


# ---- selftest: the budget really stops a kernel evaluation, through `lake build` -----------------------
def plants(entries: int) -> dict[str, str]:
    """Planted modules. `entries` sets the kernel's work. At the default 150 strings the plant stops at the
    kernel limit and finishes once it has a little more room (measured 2026-10-30: fails at 11000 heartbeats,
    passes at 13000), and a completed run peaks at about 2.6 GB. So the world where the limit does nothing
    stays cheap, and that world is the RED below; `kernel_room` is that same world on purpose."""
    names = [f"name_{i:05d}_abcdefghijklmnop" for i in range(entries)]
    pred = ("def okChar (c : Char) : Bool := c.isAlphanum || c == '_'\n"
            "def okChars (l : List Char) : Bool := !l.isEmpty && l.all okChar\n")
    strs = "set_option maxRecDepth 100000 in\ndef table : List String := [" + ", ".join(
        f'"{n}"' for n in names) + "]\n"
    chars = "set_option maxRecDepth 100000 in\ndef table : List (List Char) := [" + ", ".join(
        "[" + ",".join(f"'{c}'" for c in n) + "]" for n in names) + "]\n"
    limit = f"set_option maxHeartbeats {KERNEL_HEARTBEATS} in\n"
    room = f"set_option maxHeartbeats {KERNEL_HEARTBEATS * 2} in\n"
    fact = "theorem planted : table.all (fun s => okChars s.toList) = true := by\n"
    return {
        "right_form": chars + pred + limit + "theorem planted : table.all okChars = true := by\n  decide +kernel\n",
        "kernel": strs + pred + limit + fact + "  decide +kernel\n",
        "kernel_room": strs + pred + room + fact + "  decide +kernel\n",
        "elaborator": strs + pred + "set_option maxRecDepth 100000 in\n" + fact + "  decide\n",
    }


def build_plant(source: str, option_line: str, root: Path) -> tuple[int, str]:
    """`lake build` one planted module in a throwaway package carrying the lakefile's budget line, in the
    same bounded runner as `measure`, so a failed control cannot leave a `lean` behind."""
    pkg = root / "pkg"
    if pkg.exists():
        shutil.rmtree(pkg)
    pkg.mkdir()
    shutil.copy(HERE / "lean-toolchain", pkg / "lean-toolchain")
    (pkg / "lakefile.toml").write_text(
        f'name = "plant"\ndefaultTargets = ["Planted"]\n{option_line}\n\n[[lean_lib]]\nname = "Planted"\n',
        encoding="utf-8", newline="\n")
    (pkg / "Planted.lean").write_text(source, encoding="utf-8", newline="\n")
    log = root / "plant.log"
    rc = run_peak(["lake", "build"], pkg, log, TREE_BUDGET_MB)[0]
    return rc, log.read_text(encoding="utf-8", errors="replace")


def peak_control(root: Path) -> str:
    """`measure`'s pair: the reader sees a known allocation, and the comparison goes RED over each budget."""
    child = "n = 300 * 2 ** 20; b = bytearray(n); b[::4096] = bytes([1]) * len(range(0, n, 4096))"
    rc, proc_mb, tree_mb = run_peak([sys.executable, "-c", child], root, root / "peak.log", TREE_BUDGET_MB)
    if rc != 0 or proc_mb < 250 or tree_mb < 250:
        return f"the peak reader missed a 300 MB allocation: rc={rc} process={proc_mb} MB tree={tree_mb} MB"
    t0 = time.time()
    rc = run_peak([sys.executable, "-c", "import time; time.sleep(30)"], root, root / "hung.log", TREE_BUDGET_MB, 1)[0]
    if rc == 0 or time.time() - t0 > 15:
        return f"a hung step was not stopped at its timeout: rc={rc} after {time.time() - t0:.0f} s"
    if peak_violations("build", 0, 0, 0):
        return "a clean step went RED"
    if not peak_violations("build", 1, 0, 0):
        return "a failed step stayed GREEN"
    if not peak_violations("build", 0, PEAK_BUDGET_MB["build"] + 1, 0):
        return "a process over its budget stayed GREEN"
    if not peak_violations("axiomgate", 0, 0, TREE_BUDGET_MB + 1):
        return "a tree over its budget stayed GREEN"
    print(f"control GREEN: the peak reader saw {proc_mb} MB of a 300 MB child; a hung step stops at its timeout; "
          "over-budget peaks go RED")
    return ""


def cmd_selftest(entries: int) -> int:
    text = LAKEFILE.read_text(encoding="utf-8")
    line = next((ln for ln in text.split("\n") if ln.startswith("leanOptions")), None)
    if line is None:
        print("PAIRED CONTROL FAILED: no package `leanOptions` line in lakefile.toml", file=sys.stderr)
        return 1
    planted = plants(entries)
    with tempfile.TemporaryDirectory(prefix="lean_ram_gate_", ignore_cleanup_errors=True) as d:
        root = Path(d)
        fail = peak_control(root)
        if fail:
            print(f"PAIRED CONTROL FAILED: {fail}", file=sys.stderr)
            return 1
        rc, out = build_plant(planted["right_form"], line, root)
        if rc != 0:
            print(f"PAIRED CONTROL FAILED: the right-form twin did not build (rc={rc}):\n{out[-800:]}", file=sys.stderr)
            return 1
        print(f"control GREEN: the same {entries} entries as `List Char`, `decide +kernel`, build under the same limit")
        for route in ("kernel", "elaborator"):
            t0 = time.time()
            rc, out = build_plant(planted[route], line, root)
            mark = next((ln.strip() for ln in out.splitlines() if TIMEOUT_MARK in ln), "")
            if rc == 0 or not mark:
                print(f"PAIRED CONTROL FAILED: the planted {route} evaluation was not stopped by the budget "
                      f"(rc={rc}):\n{out[-800:]}", file=sys.stderr)
                return 1
            print(f"control RED ({time.time() - t0:.0f} s): {route} route over {entries} strings: {mark[:150]}")
        # The mark alone cannot name the cause. On ANY kernel failure `decide +kernel` re-runs the evaluation through
        # the elaborator's `whnf` for its diagnostic, and THAT prints the mark, so a kernel stop for deep recursion
        # would read the same. Deep recursion does not depend on the limit, so the same plant has to pass once the
        # limit is doubled: then the fact is true and the limit was what stopped it.
        rc, out = build_plant(planted["kernel_room"], line, root)
        if rc != 0:
            print(f"PAIRED CONTROL FAILED: the planted kernel evaluation still fails at twice the limit, so the limit "
                  f"is not what stops it (rc={rc}):\n{out[-800:]}", file=sys.stderr)
            return 1
        print(f"control GREEN: the same kernel evaluation builds at {KERNEL_HEARTBEATS * 2} heartbeats, "
              "so the limit is what stopped it")
    print("lean-ram-gate selftest: PASS")
    return 0


# ---- measure: the real peak of a fresh build and of the kernel replay ----------------------------------
def run_peak(cmd: list[str], cwd: Path, log: Path, cap_mb: int,
             timeout_s: int = RUN_TIMEOUT_S) -> tuple[int, int, int]:
    """(returncode, largest single process in MB, whole tree peak in MB). A step past `timeout_s` is killed,
    whole tree, and returns non-zero.

    Windows: a Job Object with a hard commit cap (nothing outlives it). POSIX: no cap, and the kernel's own
    record of the largest child (`ru_maxrss`), the same figure for the tree since rusage has no sum."""
    with log.open("wb") as out:
        if os.name == "nt":
            return _run_peak_windows(cmd, cwd, out, cap_mb, timeout_s)
        import resource
        import signal
        p = subprocess.Popen(cmd, cwd=cwd, stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            rc = p.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            rc = p.wait()
        peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss // 1024
        return rc, peak, peak


def _run_peak_windows(cmd, cwd, out, cap_mb, timeout_s):
    import ctypes
    from ctypes import wintypes as w

    class Basic(ctypes.Structure):
        _fields_ = [("a", ctypes.c_longlong), ("b", ctypes.c_longlong), ("LimitFlags", w.DWORD),
                    ("c", ctypes.c_size_t), ("d", ctypes.c_size_t), ("e", w.DWORD), ("f", ctypes.c_size_t),
                    ("g", w.DWORD), ("h", w.DWORD)]

    class Extended(ctypes.Structure):
        _fields_ = [("Basic", Basic), ("Io", ctypes.c_ulonglong * 6), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = w.HANDLE
    k.CreateJobObjectW.argtypes = [w.LPVOID, w.LPCWSTR]
    k.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    k.QueryInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, w.LPVOID]
    k.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    k.TerminateJobObject.argtypes = [w.HANDLE, w.UINT]
    k.CloseHandle.argtypes = [w.HANDLE]
    job = k.CreateJobObjectW(None, None)
    info = Extended()
    info.Basic.LimitFlags = 0x200 | 0x2000       # JOB_MEMORY | KILL_ON_JOB_CLOSE
    info.JobMemoryLimit = cap_mb * 2 ** 20
    if not job or not k.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
        raise SystemExit(2)
    p = subprocess.Popen(cmd, cwd=cwd, stdout=out, stderr=subprocess.STDOUT)
    if not k.AssignProcessToJobObject(job, int(p._handle)):
        p.kill()
        raise SystemExit(2)
    try:
        rc = p.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        k.TerminateJobObject(job, 1)
        rc = p.wait()
    q = Extended()
    k.QueryInformationJobObject(job, 9, ctypes.byref(q), ctypes.sizeof(q), None)
    k.CloseHandle(job)
    return rc, q.PeakProcessMemoryUsed // 2 ** 20, q.PeakJobMemoryUsed // 2 ** 20


def cmd_measure() -> int:
    bad = []
    with tempfile.TemporaryDirectory(prefix="lean_ram_measure_", ignore_cleanup_errors=True) as d:
        fail = peak_control(Path(d))
        if fail:
            print(f"PAIRED CONTROL FAILED (peak reader): {fail}", file=sys.stderr)
            return 1
        tree = Path(d) / "verification"
        shutil.copytree(HERE, tree, ignore=shutil.ignore_patterns(".lake", "__pycache__"))
        steps = [("build", ["lake", "build"])]
        for name, cmd in steps:
            bad += _measure_step(name, cmd, tree)
        lean_dir = tree / ".lake" / "build" / "lib" / "lean"
        mods = sorted(p.stem for p in lean_dir.glob("*.olean") if p.stem != "AxiomGate")
        gate_exe = str(tree / ".lake" / "build" / "bin" / "axiomgate")
        if mods:
            bad += _measure_step("axiomgate", ["lake", "env", gate_exe] + mods, tree)
        else:
            bad.append("axiomgate: the build left no modules to replay, so nothing was measured")
    if bad:
        print("lean-ram-gate: RED\n  " + "\n  ".join(bad), file=sys.stderr)
        return 1
    print("lean-ram-gate measure: PASS")
    return 0


def _measure_step(name: str, cmd: list[str], tree: Path) -> list[str]:
    log = tree / f"ram_{name}.log"
    t0 = time.time()
    rc, proc_mb, tree_mb = run_peak(cmd, tree, log, TREE_BUDGET_MB)
    print(f"{name}: rc={rc} largest-process={proc_mb} MB (budget {PEAK_BUDGET_MB[name]}) "
          f"tree={tree_mb} MB (budget {TREE_BUDGET_MB}) {time.time() - t0:.0f} s")
    bad = peak_violations(name, rc, proc_mb, tree_mb)
    if bad:
        print(log.read_text(encoding="utf-8", errors="replace")[-400:], file=sys.stderr)
    return bad


def peak_violations(name: str, rc: int, proc_mb: int, tree_mb: int) -> list[str]:
    bad = []
    if rc != 0:
        bad.append(f"{name}: exit {rc} (a failed step, the {RUN_TIMEOUT_S} s timeout, or, on Windows, the "
                   f"{TREE_BUDGET_MB} MB whole-tree cap)")
    if proc_mb > PEAK_BUDGET_MB[name]:
        bad.append(f"{name}: largest process {proc_mb} MB > budget {PEAK_BUDGET_MB[name]} MB")
    if tree_mb > TREE_BUDGET_MB:
        bad.append(f"{name}: whole tree {tree_mb} MB > budget {TREE_BUDGET_MB} MB")
    return bad


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=("check", "selftest", "measure"))
    ap.add_argument("--entries", type=int, default=150, help="selftest: size of the planted table")
    a = ap.parse_args()
    if a.command == "check":
        return cmd_check()
    if shutil.which("lake") is None:      # a step that cannot run is a failure, never a skip
        print(f"lean-ram-gate: {a.command} cannot run: `lake` is not on PATH", file=sys.stderr)
        return 2
    if a.command == "selftest":
        return cmd_selftest(a.entries)
    return cmd_measure()


if __name__ == "__main__":
    raise SystemExit(main())
