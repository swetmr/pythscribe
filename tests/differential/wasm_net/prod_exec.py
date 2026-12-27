#!/usr/bin/env python3
"""prod_exec — the REACH run of the WASM production gate (spec 29-09-26, G1: P1/P3/P4/V7).

For every wasm_net corpus module (plus the `prod_exec_ctl` control module with one called
and one UNCALLED function) this run:

  1. compiles it with the INSTRUMENTED `pyths` (`--features prod-exec-cov`, built with
     `-C instrument-coverage`), collecting the per-function LLVM profile dumps;
  2. compiles it with the SHIPPED `pyths` and asserts STRIP-EQUALITY: the instrumented
     `.wasm` with its probes stripped (`pyths prod-exec-strip`) is BYTE-IDENTICAL to the
     shipped `.wasm` (P3) — a `cfg`-gated emission difference is RED here — and that the
     shipped `.wasm` carries no instrumentation marker (V7); both compiles are HERMETIC (the
     compiler's `wasm-opt` pass OFF, `hermetic_env`; a log that does not prove it is RED);
  3. runs every call of the module on the DIRECT lane of the instrumented module with
     per-call probe counters (`WASM_NET_PROBES=1`);
  4. derives the compiler's region set of the lowering scope (`tools/prod_exec/regions.py`)
     and computes, per region and per emitted arm, whether it has EXECUTED evidence:
       A  a probe at the region's own entry (or inside it) ran during an executed call;
       B  the region ran at compile time while emitting a function that had an executed
          call (per-function attribution; module phases need any executed call). Counted with
          ONE merge + ONE export per tier of the SELECTED per-tag profiles (`channel_b`; the
          old one-export-per-tag path took ~8.5 h and read a counter expression straddling a
          checkpoint as a positive count); the unexecuted function's exclusion is controlled
          in every run on `prod_exec_ctl` (`b_exclusion_problems`).
     Unit keys are STABLE across impl-block reordering and duplicate text elsewhere in the
     function (`regions.KEY_SCHEME`); a baseline on another scheme is RED until migrated once
     (`tools/prod_exec/migrate_keys.py --report <this run's --report>`).
  5. ratchets the UNEVIDENCED units against `prod_exec_baseline.json`: a new unevidenced
     unit is a REGRESSION; a pinned unit that became evidenced is STALE; a pinned unit
     that no longer exists is GONE; re-pinning needs `--update-baseline --reason TEXT`.

The differential itself (`wasm_net.py`) always runs on the SHIPPED build; this run is
reach only. Exit 0 = ratchet OK; 1 = findings; 2 = preconditions (never a silent pass).

Env: PYTHS_BIN (shipped), PYTHS_PROD_EXEC (instrumented), WASM_NET_SCRATCH, PYTHS_ORACLE_PYTHON
     (only for wasm_net's corpus import).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "tools" / "prod_exec"))
import engine_corpus  # noqa: E402
import regions as R  # noqa: E402
import wasm_net  # noqa: E402
from artifact_scan import wasm_findings  # noqa: E402

BASELINE = HERE / "prod_exec_baseline.json"
KEY_SCHEME = R.KEY_SCHEME
EXECUTED_KINDS = {"ok", "err", "trap", "ovf"}
_EXE = "pyths.exe" if sys.platform == "win32" else "pyths"
SHIPPED = Path(os.environ.get("PYTHS_BIN") or (ROOT / "target" / "release" / _EXE))
INSTRUMENTED = Path(os.environ.get("PYTHS_PROD_EXEC") or (ROOT / "target" / "pe-cov" / "release" / _EXE))
SCRATCH = Path(os.environ.get("WASM_NET_SCRATCH") or (HERE / ".scratch_pe"))

CONTROL_SRC = '''
def pe_called(a: int, b: int) -> int:
    return a * b + 1


def pe_uncalled(a: int, b: int) -> int:
    return a - b
'''


def control_module() -> wasm_net.Module:
    """One module with a called and an UNCALLED admitted function: a region reached only
    while emitting `pe_uncalled` must stay unevidenced (per-function attribution)."""
    return wasm_net.Module("prod_exec_ctl", "prod_exec_ctl", CONTROL_SRC, [
        # the calls are WIRE-encoded like every corpus row (`wasm_net.enc`: an int crosses as a decimal
        # string). A raw JSON number is a FLOAT on the wire, so since #493a M2 the direct lane records it
        # as a repr `boundary` and never executes it -- the control then went RED with `executed {}`.
        wasm_net.Fn("pe_called", ["int", "int"], "int", [wasm_net.enc(c) for c in ([1, 2], [3, -4], [0, 0])]),
        wasm_net.Fn("pe_uncalled", ["int", "int"], "int", []),
    ])


def run(cmd, cwd=None, env=None, timeout=900):
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, check=False)


def build_info(binary: Path) -> dict:
    r = run([str(binary), "build-info"])
    if r.returncode != 0:
        raise SystemExit(f"[prod_exec] {binary}: build-info failed: {r.stderr}")
    return json.loads(r.stdout.strip().splitlines()[-1])


# ----------------------------------------------------------------------------- wasm bits

def _uleb(b: bytes, i: int):
    r, s = 0, 0
    while True:
        x = b[i]
        i += 1
        r |= (x & 0x7F) << s
        if not x & 0x80:
            return r, i
        s += 7


def probe_map(wasm: bytes) -> tuple[int, list[tuple[str, int, int, str]]]:
    """(base, [(file, line, col, arm)]) from the `pyths.prod-exec` custom section."""
    i = 8
    while i < len(wasm):
        sid = wasm[i]
        i += 1
        size, i = _uleb(wasm, i)
        end = i + size
        if sid == 0:
            n, j = _uleb(wasm, i)
            if wasm[j:j + n] == b"pyths.prod-exec":
                d = json.loads(wasm[j + n:end].decode("utf-8"))
                return d["base"], [tuple(p) for p in d["probes"]]
        i = end
    raise ValueError("no pyths.prod-exec section")


# ----------------------------------------------------------------------------- per module

# P3 HERMETICITY. Strip-equality is a property of the EMITTER: strip(emit_pe(m)) == emit(m). `pyths
# compile` post-optimizes its .wasm with `wasm-opt` whenever one resolves (PATH or PYTHS_WASM_OPT), and an
# optimizer run over a probe-instrumented module is NOT the optimizer run over the shipped module (the
# probes are side effects it must keep, so it inlines/folds/reorders differently) -- strip() cannot undo
# that, and every optimized module went RED as "a cfg-gated emission difference" on any machine with
# binaryen on PATH (the release environment). Both compiles therefore run with the compiler's own pass
# OFF via the sanctioned sentinel (an absolute, MISSING `.no-wasm-opt` path: `resolve_program` refuses
# it and never falls back to PATH; pythscribe/build/optimizer.py::NO_WASM_OPT_NAME,
# scripts/pip_suite_gate.sh). Optimizer determinism carries the equality to the optimized artifact:
# opt(strip(emit_pe(m))) == opt(emit(m)). This is the ONE place a compile of this run gets its env, and
# the sentinel is applied LAST, so no caller env can re-open the hole; `optimizer_leak` is the paired guard.
NO_OPT_SENTINEL = ROOT / ".no-wasm-opt"
WASM_OPT_APPLIED = re.compile(r"wasm-opt -\S+: \d+ \S+ \d+ bytes")
WASM_OPT_OFF = "wasm-opt not found on PATH"


def hermetic_env() -> dict:
    return {"PYTHS_WASM_OPT": str(NO_OPT_SENTINEL)}


def optimizer_leak(log: str) -> str | None:
    """None iff the compile log PROVES the optimizer was off (the `--verbose` not-found line is present
    and no applied line is): a missing proof is RED, never a silent pass."""
    if WASM_OPT_APPLIED.search(log):
        return "wasm-opt post-optimized the module"
    if WASM_OPT_OFF not in log:
        return f"the compile log does not show the optimizer off (no {WASM_OPT_OFF!r} line)"
    return None


def compile_with(pyths: Path, src: Path, out: Path, env_extra: dict) -> tuple[bool, str]:
    if NO_OPT_SENTINEL.exists():
        raise SystemExit(f"[prod_exec] {NO_OPT_SENTINEL} exists; the optimizer-OFF sentinel must be a MISSING path")
    env = {**os.environ, "PYTHS_NO_CACHE": "1", **env_extra, **hermetic_env()}
    r = run([str(pyths), "compile", str(src), "--target", "js+wasm", "-o", str(out), "--verbose"], env=env)
    log = wasm_net.ANSI.sub("", (r.stdout or "") + (r.stderr or ""))
    return r.returncode == 0 and out.exists(), log


class ModuleResult:
    def __init__(self, mod: wasm_net.Module):
        self.mod = mod
        self.notes: list[str] = []
        self.red = False
        self.executed: dict[str, int] = defaultdict(int)      # fn -> executed calls
        self.probe_counts: dict[int, int] = defaultdict(int)  # probe ordinal -> summed count
        self.probes: list[tuple[str, int, int, str]] = []
        self.admitted: set[str] = set()
        self.wasm_emitted = False

    def fail(self, note: str) -> None:
        self.red = True
        self.notes.append(note)


def process_module(mod: wasm_net.Module, scratch: Path) -> ModuleResult:
    res = ModuleResult(mod)
    src_dir = scratch / "src"
    src_dir.mkdir(parents=True, exist_ok=True)
    src = src_dir / f"{mod.name}.ps"
    src.write_text(mod.source.lstrip("\n"), encoding="utf-8")
    spec = scratch / f"{mod.name}.spec.json"
    spec.write_text(json.dumps({"functions": {f.name: {"params": f.params, "ret": f.ret, "calls": f.calls, "alias": f.alias}
                                              for f in mod.fns}}), encoding="utf-8")
    prof = scratch / "prof" / mod.name
    prof.mkdir(parents=True, exist_ok=True)
    pe_out = scratch / "pe" / f"{mod.name}.js"
    sh_out = scratch / "ship" / f"{mod.name}.js"
    pe_out.parent.mkdir(exist_ok=True)
    sh_out.parent.mkdir(exist_ok=True)
    ok_pe, log_pe = compile_with(INSTRUMENTED, src, pe_out, {
        "PYTHS_PROD_EXEC_PROFILE_DIR": str(prof).replace("\\", "/"),
        "LLVM_PROFILE_FILE": str(prof / "99999.__tail__.profraw").replace("\\", "/"),
    })
    R.fold_profraw(prof)  # sparse per-tag profdata; the raw dumps are deleted (disk)
    ok_sh, log_sh = compile_with(SHIPPED, src, sh_out, {})
    if ok_pe != ok_sh:
        res.fail(f"compile outcome differs: instrumented={ok_pe} shipped={ok_sh}")
        return res
    adm_pe, adm_sh = wasm_net.wasm_admitted(log_pe), wasm_net.wasm_admitted(log_sh)
    if adm_pe != adm_sh:
        res.fail(f"admitted set differs: instrumented={sorted(adm_pe)} shipped={sorted(adm_sh)}")
    res.admitted = adm_sh
    if not ok_pe:
        res.notes.append("compile-fail on both builds")
        return res
    pe_wasm, sh_wasm = pe_out.with_suffix(".wasm"), sh_out.with_suffix(".wasm")
    if pe_wasm.exists() != sh_wasm.exists():
        res.fail("one build emitted a .wasm and the other did not")
        return res
    if not sh_wasm.exists():
        return res  # nothing admitted: no WASM on either build
    res.wasm_emitted = True
    # P3 hermeticity: both modules are the raw EMITTER output (see `hermetic_env`).
    for label, log in (("instrumented", log_pe), ("shipped", log_sh)):
        leak = optimizer_leak(log)
        if leak:
            res.fail(f"HERMETICITY ({label}): {leak} — strip-equality compares emitter output only")
    # V7: the shipped artifact carries no instrumentation.
    f = wasm_findings(sh_wasm.read_bytes())
    if f:
        res.fail(f"SHIPPED .wasm carries instrumentation: {f}")
    # P3 strip-equality: strip(instrumented) == shipped, byte for byte.
    stripped = scratch / "pe" / f"{mod.name}.stripped.wasm"
    r = run([str(INSTRUMENTED), "prod-exec-strip", str(pe_wasm), str(stripped)])
    if r.returncode != 0:
        res.fail(f"prod-exec-strip failed: {r.stderr.strip()[:300]}")
    elif stripped.read_bytes() != sh_wasm.read_bytes():
        res.fail(f"STRIP-EQUALITY: stripped instrumented module ({stripped.stat().st_size} B) != shipped module "
                 f"({sh_wasm.stat().st_size} B) — a cfg-gated emission difference")
    try:
        _base, res.probes = probe_map(pe_wasm.read_bytes())
    except ValueError as e:
        res.fail(str(e))
        return res
    # Reach: every call on the direct lane of the INSTRUMENTED module, per-call counters.
    direct = wasm_net.arm_json(["node", str(HERE / "run_wasm_direct.mjs"), str(pe_wasm), str(spec)],
                               cwd=str(scratch), env={**os.environ, "WASM_NET_PROBES": "1"})
    if isinstance(direct, str):
        res.fail(f"direct lane failed: {direct}")
        return res
    for fn in mod.fns:
        for outcome in direct.get(fn.name, []):
            if outcome.get("kind") in EXECUTED_KINDS:
                res.executed[fn.name] += 1
                for k, v in (outcome.get("probes") or {}).items():
                    res.probe_counts[int(k)] += v
    return res


# ----------------------------------------------------------------------------- the engine family (spine M3)
# The engine path (`--engine <spec>`: the batch entry, the Optional slot, the op-table walk) is a separate compile
# driver (`pyths_cli::commands::compile::run_engine`) that never post-optimizes, and its entry is called with a whole
# InBatch, so it has its own compile + direct lane (`run_engine_direct.py`). The same P3 / V7 / reach rules apply.
ENGINE_COMPILED = re.compile(r"Compiled engine module .* batch entry (__pyths_batch_\w+)")


def compile_engine_with(pyths: Path, src: Path, out: Path, spec: str, env_extra: dict) -> tuple[bool, str]:
    env = {**os.environ, "PYTHS_NO_CACHE": "1", **env_extra, **hermetic_env()}
    r = run([str(pyths), "compile", str(src), "--target", "wasm", "--engine", spec, "-o", str(out), "--verbose",
             "--force"], env=env)
    log = wasm_net.ANSI.sub("", (r.stdout or "") + (r.stderr or ""))
    return r.returncode == 0 and out.with_suffix(".wasm").exists(), log


def process_engine_module(mod: engine_corpus.EngineModule, scratch: Path) -> ModuleResult:
    res = ModuleResult(mod)
    src = scratch / "src" / f"{mod.name}.ps"
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_text(mod.source.lstrip("\n"), encoding="utf-8")
    prof = scratch / "prof" / mod.name
    prof.mkdir(parents=True, exist_ok=True)
    pe_out, sh_out = scratch / "pe" / f"{mod.name}.js", scratch / "ship" / f"{mod.name}.js"
    pe_out.parent.mkdir(exist_ok=True)
    sh_out.parent.mkdir(exist_ok=True)
    ok_pe, log_pe = compile_engine_with(INSTRUMENTED, src, pe_out, mod.spec, {
        "PYTHS_PROD_EXEC_PROFILE_DIR": str(prof).replace("\\", "/"),
        "LLVM_PROFILE_FILE": str(prof / "99999.__tail__.profraw").replace("\\", "/"),
    })
    if "@row:" in mod.spec:
        # spine M4: a K2 program also runs THE projection query (`--engine-project`, the runtime's one source of the
        # fields it reads) on the instrumented build, and its answer must be the spec's fields in the same order
        env = {**os.environ, "PYTHS_NO_CACHE": "1", **hermetic_env(),
               "LLVM_PROFILE_FILE": str(prof / "99998.__project__.profraw").replace("\\", "/")}
        r = run([str(INSTRUMENTED), "compile", str(src), "--target", "wasm", "--engine-project", mod.fn], env=env)
        want, rest, dec = [], mod.spec.split(":", 1)[1], json.JSONDecoder()
        while rest.startswith("row["):  # the spec's field keys, JSON-aware (a key may hold `;` or `]: `)
            key, end = dec.raw_decode(rest, 4)
            want.append(json.dumps(key, ensure_ascii=False))
            nxt = rest.find(";", end)
            rest = rest[nxt + 1:] if nxt >= 0 else ""
        try:
            got = [json.dumps(k, ensure_ascii=False) for k in json.loads(r.stdout.rstrip("\r\n").rsplit("\n", 1)[-1])["fields"]]
        except (ValueError, KeyError):
            got = None
        if r.returncode != 0 or got != want:
            res.fail(f"engine projection query: exit {r.returncode}, fields {got} != the spec's {want}: {r.stderr.strip()[-200:]}")
    R.fold_profraw(prof)
    ok_sh, log_sh = compile_engine_with(SHIPPED, src, sh_out, mod.spec, {})
    if not (ok_pe and ok_sh):
        # every engine program is written to compile: a refusal here means the program lost its arm (RED)
        res.fail(f"engine compile failed: instrumented={ok_pe} shipped={ok_sh}: {(log_sh or log_pe).strip()[-300:]}")
        return res
    res.admitted = {mod.fn}
    res.wasm_emitted = True
    for label, log in (("instrumented", log_pe), ("shipped", log_sh)):
        if WASM_OPT_APPLIED.search(log) or not ENGINE_COMPILED.search(log):
            res.fail(f"HERMETICITY ({label}): the engine compile log is not the un-optimized engine driver's")
    pe_wasm, sh_wasm = pe_out.with_suffix(".wasm"), sh_out.with_suffix(".wasm")
    f = wasm_findings(sh_wasm.read_bytes())
    if f:
        res.fail(f"SHIPPED engine .wasm carries instrumentation: {f}")
    stripped = scratch / "pe" / f"{mod.name}.stripped.wasm"
    r = run([str(INSTRUMENTED), "prod-exec-strip", str(pe_wasm), str(stripped)])
    if r.returncode != 0:
        res.fail(f"prod-exec-strip failed: {r.stderr.strip()[:300]}")
    elif stripped.read_bytes() != sh_wasm.read_bytes():
        res.fail(f"STRIP-EQUALITY: stripped instrumented engine module ({stripped.stat().st_size} B) != shipped "
                 f"({sh_wasm.stat().st_size} B)")
    try:
        _base, res.probes = probe_map(pe_wasm.read_bytes())
    except ValueError as e:
        res.fail(str(e))
        return res
    calls = scratch / f"{mod.name}.calls.json"
    calls.write_text(json.dumps({"fn": mod.fn, "calls": mod.calls}), encoding="utf-8")
    out = wasm_net.arm_json([sys.executable, str(HERE / "run_engine_direct.py"), str(pe_wasm), str(calls)],
                            cwd=str(scratch))
    if isinstance(out, str):
        res.fail(f"engine direct lane failed: {out}")
        return res
    for k, outcome in enumerate(out.get(mod.fn, [])):
        if not outcome.get("expect_ok"):
            res.fail(f"call {k}: reached {outcome.get('status')!r}, the program expects {mod.calls[k]['expect']!r} "
                     "(the call no longer exercises its arm)")
        if outcome.get("kind") in EXECUTED_KINDS:
            res.executed[mod.fn] += 1
            for kk, v in (outcome.get("probes") or {}).items():
                res.probe_counts[int(kk)] += v
    return res


def engine_modules(only: str | None) -> list:
    mods = engine_corpus.MODULES
    if only:
        mods = [m for m in mods if m.family == only or m.name == only]
    return mods


# ----------------------------------------------------------------------------- evidence

# The paired control lever of the channel-B selection (`b_selection`): `b-select-unexecuted` also merges the
# per-function profile of a function with NO executed call (what a selection bug would do). The CONTROL check on
# `prod_exec_ctl` (`b_exclusion_problems`) must then go RED: `pe_uncalled`'s units are credited.
MUTANT = os.environ.get("PROD_EXEC_MUTANT", "")
CTL = "prod_exec_ctl"
CTL_UNCALLED = "pe_uncalled"


def b_selection(results: list[ModuleResult], prof_root: Path) -> tuple[list[str], list[str], list[str]]:
    """The per-tag profiles channel B may use: (function tier, module tier, excluded). A per-function profile
    (`<fn>.profdata`) is selected iff THAT function had an executed call; a module-phase profile (`__module_pre__`,
    `__alloc__`, `__internal__`, `__module_post__`, `__tail__`, ...) iff the module had any executed call."""
    fn_sel: list[str] = []
    mod_sel: list[str] = []
    excluded: list[str] = []
    for res in results:
        d = prof_root / res.mod.name
        if not d.exists():
            continue
        any_exec = any(v > 0 for v in res.executed.values())
        fn_names = {f.name for f in res.mod.fns}
        for pd in sorted(d.glob("*.profdata")):
            tag = pd.stem
            if tag in fn_names:
                ok = res.executed.get(tag, 0) > 0 or MUTANT == "b-select-unexecuted"
                (fn_sel if ok else excluded).append(str(pd))
            else:
                (mod_sel if any_exec else excluded).append(str(pd))
    return fn_sel, mod_sel, excluded


def channel_b(results: list[ModuleResult], prof_root: Path, work: Path, pyths: str, span_index: dict,
              label: str = "b") -> tuple[dict[str, str], dict[str, int]]:
    """Channel B (per-function compile-time attribution), the FAST path: one merge + one export per tier and one
    of their union, instead of one export per tag (`regions.counts_by_tag`, ~8.5 h for the corpus; this: ~30 s).
    A unit is evidenced iff its count in the merged UNION of the selected profiles is positive AND its count in
    the merge of its own tier is positive: the conservative side of the merged and the per-tier sums (they can
    differ only when a counter expression straddles two tags, see `regions.merged_counts`). Tier: B:function if
    the function-tier merge reaches it, else B:module."""
    fn_sel, mod_sel, excluded = b_selection(results, prof_root)
    work.mkdir(parents=True, exist_ok=True)
    out = {t: work / f"{label}_{t}.profdata" for t in ("function", "module", "selected")}
    for p in out.values():
        p.unlink(missing_ok=True)
    c_fn = R.merged_counts(pyths, fn_sel, out["function"], span_index)
    c_mod = R.merged_counts(pyths, mod_sel, out["module"], span_index)
    c_sel = R.merged_counts(pyths, [str(p) for p in (out["function"], out["module"]) if p.exists()],
                            out["selected"], span_index)
    b: dict[str, str] = {}
    for k in c_sel:
        if c_fn.get(k, 0) > 0:
            b[k] = "B:function"
        elif c_mod.get(k, 0) > 0:
            b[k] = "B:module"
    return b, {"function": len(fn_sel), "module": len(mod_sel), "excluded": len(excluded)}


def b_exclusion_problems(results: list[ModuleResult], prof_root: Path, work: Path, pyths: str,
                         span_index: dict) -> list[str]:
    """The paired control of the channel-B selection, on the control module (every run, `--only` too). The
    HONEST selection of `prod_exec_ctl` is fixed by construction here (every profile but `pe_uncalled`'s); the
    units only `pe_uncalled`'s profile reaches (D) must be non-empty (else the exclusion is unobservable) and
    none of them may be in the module's channel-B evidence as computed by the real path (`channel_b`)."""
    ctl = next((r for r in results if r.mod.name == CTL), None)
    if ctl is None:
        return []
    d = prof_root / CTL
    unc = d / f"{CTL_UNCALLED}.profdata"
    if not unc.exists():
        return [f"CONTROL — no per-function profile for {CTL_UNCALLED} (channel B attribution is not per function)"]
    work.mkdir(parents=True, exist_ok=True)
    honest = [str(p) for p in sorted(d.glob("*.profdata")) if p != unc]
    c_honest = R.merged_counts(pyths, honest, work / "ctl_honest.profdata", span_index)
    c_unc = R.merged_counts(pyths, [str(unc)], work / "ctl_uncalled.profdata", span_index)
    only_unc = {k for k in c_unc if k not in c_honest}
    if not only_unc:
        return [f"CONTROL — {CTL_UNCALLED}'s profile reaches no unit the rest of {CTL} does not: the channel-B "
                "exclusion is unobservable"]
    b_ctl, _ = channel_b([ctl], prof_root, work, pyths, span_index, label="ctl_b")
    credited = sorted(only_unc & set(b_ctl))
    if credited:
        return [f"CONTROL — channel B credited {len(credited)} unit(s) only the EXCLUDED {CTL_UNCALLED} profile "
                f"reaches (the merge selection took an unexecuted function): {credited[:5]}"]
    return []


def evidence(results: list[ModuleResult], table: R.RegionTable, b: dict[str, str]):
    """Returns (units, evidenced, unmapped) where units = {key: info} over regions + arm units and
    evidenced = {key: tier}; `b` is channel B (`channel_b`)."""
    units: dict[str, dict] = {r.key: {"kind": "region", "fn": r.fn, "file": r.file, "span": r.span(), "legacy": r.legacy}
                              for r in table.regions}
    evidenced: dict[str, str] = {}
    # arm units: every (innermost region, arm, site ordinal) seen in ANY compiled module
    arm_sites: dict[tuple[str, str], set[tuple[int, int]]] = defaultdict(set)
    site_region: dict[tuple[str, int, int], R.Region | None] = {}
    for res in results:
        for file, line, col, arm in res.probes:
            key = (file, line, col)
            if key not in site_region:
                site_region[key] = table.innermost(file, line, col)
            reg = site_region[key]
            if arm != "site" and reg is not None:
                arm_sites[(reg.key, arm)].add((line, col))
    arm_unit_key: dict[tuple[str, int, int, str], str] = {}
    for (rkey, arm), sites in arm_sites.items():
        reg = table.by_key[rkey]
        for k, (line, col) in enumerate(sorted(sites)):
            # `/<n>` (stable-3): the sites of one arm kind in one region differ only by order; a site added or
            # deleted re-keys them all (loud) instead of moving a pinned key onto another site
            ukey = f"{rkey}|arm:{arm}#{k}/{len(sites)}"
            units[ukey] = {"kind": "arm", "arm": arm, "fn": reg.fn, "file": reg.file, "site": [line, col],
                           "legacy": f"{reg.legacy}|arm:{arm}#{k}"}
            arm_unit_key[(reg.file, line, col, arm)] = ukey
    unmapped: set[tuple] = set()
    # channel A
    for res in results:
        for idx, count in res.probe_counts.items():
            if count <= 0 or idx >= len(res.probes):
                continue
            file, line, col, arm = res.probes[idx]
            chain = table.enclosing(file, line, col)
            if not chain:
                unmapped.add((file, line, col))
                continue
            for reg in chain:
                evidenced.setdefault(reg.key, "A:enclosing")
            evidenced[chain[-1].key] = "A:site"
            if arm != "site":
                ukey = arm_unit_key.get((file, line, col, arm))
                if ukey:
                    evidenced[ukey] = "A:arm"
    # channel B
    for key, tier in b.items():
        if key in units and key not in evidenced:
            evidenced[key] = tier
    return units, evidenced, unmapped


def load_results(saved: Path, mods: list) -> list[ModuleResult]:
    """`--resume`: the module results of the previous run (compiled modules, probe counts, profiles stay in the
    scratch dir). A module of `mods` the saved run did not have is an error (re-run without --resume)."""
    data = json.loads(saved.read_text(encoding="utf-8"))
    missing = [m.name for m in mods if m.name not in data]
    if missing:
        raise SystemExit(f"[prod_exec] --resume: {saved} has no result for {missing[:5]} (run without --resume)")
    results = []
    for m in mods:
        r = ModuleResult(m)
        d = data[m.name]
        r.notes, r.red, r.admitted, r.wasm_emitted = d["notes"], d["red"], set(d["admitted"]), d["wasm_emitted"]
        r.executed = defaultdict(int, d["executed"])
        r.probe_counts = defaultdict(int, {int(k): v for k, v in d["probe_counts"].items()})
        r.probes = [tuple(p) for p in d["probes"]]
        results.append(r)
    return results


def check_work_dir(work: Path, inputs: list[Path], ancestors: list[Path] = ()) -> None:
    """`work` is DELETED and re-created by `analyse`: refuse it (before anything is touched) when it equals, contains
    or lies inside one of `inputs` (directories or files the run reads), or equals / contains one of `ancestors`
    (paths it may live under, e.g. the checkout an instrumented binary was built in). Paths are resolved first, so
    `..` spellings and relative paths cannot slip past. The ONE guard of every caller of `analyse` (prod_exec.py,
    `--resume`, replay.py)."""
    w = Path(work).resolve()
    for p in inputs:
        q = Path(p).resolve()
        if w == q or w.is_relative_to(q) or q.is_relative_to(w):
            raise SystemExit(f"[prod_exec] the work dir {w} overlaps the input {q} (it is deleted and re-created): "
                             "choose a work dir outside every input")
    for p in ancestors:
        q = Path(p).resolve()
        if w == q or q.is_relative_to(w):
            raise SystemExit(f"[prod_exec] the work dir {w} contains {q} (it is deleted and re-created)")


def analyse(results: list[ModuleResult], prof_root: Path, work: Path, pyths: str, source_root: Path | None = None,
            protect: list[Path] = ()):
    """The evidence stage over finished module results: the compiler-derived region set (one export of the merge
    of EVERY profile), channel A (probes) and channel B (`channel_b`), plus the channel-B exclusion control and the
    `EXCLUDED_FNS` reachability check (`regions.exclusion_problems`, on that same all-profile export).
    `source_root` (default: this checkout) holds the emitter sources of the commit the profiles were made at;
    `work` is the only directory written, and it must not overlap `prof_root`, `source_root`, `pyths` or `protect`
    (`check_work_dir`). Returns a dict (see the keys below)."""
    check_work_dir(work, [prof_root, Path(pyths), *([source_root] if source_root is not None else []), *protect],
                   ancestors=[ROOT] if source_root is None else [])
    all_raw = sorted(str(p) for p in prof_root.rglob("*.profdata"))
    if not all_raw:
        return None
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    t = [time.monotonic()]
    R.merge_profraw(all_raw, str(work / "all.profdata"))
    table, span_index = R.regions_from_export(R.export_json(pyths, str(work / "all.profdata")), source_root=source_root)
    t.append(time.monotonic())
    b, b_sizes = channel_b(results, prof_root, work, pyths, span_index)
    t.append(time.monotonic())
    units, evidenced, unmapped = evidence(results, table, b)
    control = b_exclusion_problems(results, prof_root, work, pyths, span_index)
    t.append(time.monotonic())
    return {"table": table, "span_index": span_index, "units": units, "evidenced": evidenced, "unmapped": unmapped,
            "b_sizes": b_sizes, "control": control, "exclusion": R.exclusion_problems(table),
            "timing": {"region_table_s": round(t[1] - t[0], 1), "channel_b_s": round(t[2] - t[1], 1),
                       "evidence_and_control_s": round(t[3] - t[2], 1)}}


# ----------------------------------------------------------------------------- main

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--update-baseline", action="store_true")
    ap.add_argument("--reason", help="required with --update-baseline: why each re-pinned row changes")
    ap.add_argument("--report", help="write the full evidence map here (JSON)")
    ap.add_argument("--only", help="dev aid: one family/module; the ratchet is NOT evaluated")
    ap.add_argument("--jobs", type=int, default=4, help="(unused since the merged channel-B path; kept for callers)")
    ap.add_argument("--resume", action="store_true",
                    help="dev aid: reuse the previous run's compiled modules, probe counts and profiles from the scratch dir")
    args = ap.parse_args()
    if args.update_baseline and not args.reason:
        print("[prod_exec] --update-baseline requires --reason", file=sys.stderr)
        return 2
    for b in (SHIPPED, INSTRUMENTED):
        if not b.exists():
            print(f"[prod_exec] binary missing: {b}", file=sys.stderr)
            return 2
    head = run(["git", "rev-parse", "HEAD"], cwd=str(ROOT)).stdout.strip()
    bi_s, bi_i = build_info(SHIPPED), build_info(INSTRUMENTED)
    print(f"[prod_exec] HEAD={head[:12]} shipped={bi_s} instrumented={bi_i}")
    if bi_s.get("features"):
        print(f"[prod_exec] the SHIPPED binary lists test features: {bi_s['features']}", file=sys.stderr)
        return 2
    if "prod-exec-cov" not in (bi_i.get("features") or []):
        print(f"[prod_exec] PYTHS_PROD_EXEC is not a prod-exec-cov build: {bi_i}", file=sys.stderr)
        return 2
    if bi_s["commit"] != bi_i["commit"] or not head.startswith(bi_s["commit"]):
        print(f"[prod_exec] build commits differ from HEAD: shipped={bi_s['commit']} instrumented={bi_i['commit']} head={head}",
              file=sys.stderr)
        return 2
    if not shutil.which("node"):
        print("[prod_exec] node not on PATH", file=sys.stderr)
        return 2
    if MUTANT:
        print(f"[prod_exec] PROD_EXEC_MUTANT={MUTANT} (a paired-control lever: this run must go RED)")

    # the control module rides along in every run (`--only` too: the controls runner uses it)
    only_engine = bool(args.only) and args.only.startswith("engine")
    mods = ([] if only_engine else wasm_net.corpus(args.only)) + engine_modules(args.only) + [control_module()]
    saved = SCRATCH / "results.json"
    if args.resume and saved.exists():
        results = load_results(saved, mods)
        print(f"[prod_exec] resumed {len(results)} module results from {saved}")
    else:
        if SCRATCH.exists():
            shutil.rmtree(SCRATCH)
        SCRATCH.mkdir(parents=True)
        results = [process_engine_module(m, SCRATCH) if isinstance(m, engine_corpus.EngineModule)
                   else process_module(m, SCRATCH) for m in mods]
        saved.write_text(json.dumps({r.mod.name: {
            "notes": r.notes, "red": r.red, "admitted": sorted(r.admitted), "wasm_emitted": r.wasm_emitted,
            "executed": dict(r.executed), "probe_counts": dict(r.probe_counts), "probes": r.probes,
        } for r in results}), encoding="utf-8")
    n_exec = sum(sum(r.executed.values()) for r in results)
    print(f"[prod_exec] {len(results)} modules, {sum(r.wasm_emitted for r in results)} emitted WASM, {n_exec} executed calls")
    problems: list[str] = []
    for r in results:
        for n in r.notes:
            print(f"  {'RED ' if r.red else 'note'} {r.mod.name}: {n}")
        if r.red:
            problems.append(f"{r.mod.name}: {r.notes[0]}")

    t0 = time.monotonic()
    an = analyse(results, SCRATCH / "prof", SCRATCH / "cov", str(INSTRUMENTED))
    if an is None:
        print("[prod_exec] no profile written — is PYTHS_PROD_EXEC a -C instrument-coverage build?", file=sys.stderr)
        return 2
    table, units, evidenced, unmapped = an["table"], an["units"], an["evidenced"], an["unmapped"]
    print(f"[prod_exec] evidence stage {time.monotonic() - t0:.1f}s {an['timing']} (channel B merged: {an['b_sizes']} profiles; "
          f"stable-name collisions kept on the legacy name: {len(table.collisions)})")
    unev = sorted(k for k in units if k not in evidenced)
    tiers = defaultdict(int)
    for k, t in evidenced.items():
        tiers[t] += 1
    n_regions = sum(1 for u in units.values() if u["kind"] == "region")
    n_arms = len(units) - n_regions
    print(f"[prod_exec] units: {n_regions} regions + {n_arms} emitted arms = {len(units)}; "
          f"evidenced {len(evidenced)} ({dict(sorted(tiers.items()))}); UNEVIDENCED {len(unev)}")
    per_file = defaultdict(lambda: [0, 0])
    for k, u in units.items():
        per_file[u["file"]][0] += 1
        per_file[u["file"]][1] += k not in evidenced
    for f, (n, u) in sorted(per_file.items()):
        print(f"    {f:48s} units={n:5d} unevidenced={u}")
    if unmapped:
        problems.append(f"UNMAPPED — {len(unmapped)} probe site(s) outside every region: {sorted(unmapped)[:10]}")
    # the control module: a region reached only while emitting the uncalled function
    ctl = next((r for r in results if r.mod.name == CTL), None)
    if ctl is not None:
        if ctl.executed.get("pe_called", 0) == 0 or ctl.executed.get(CTL_UNCALLED, 0) != 0:
            problems.append(f"CONTROL — prod_exec_ctl executed calls {dict(ctl.executed)} (expected pe_called>0, pe_uncalled==0)")
        problems += an["control"]
    # EXCLUDED_FNS reachability (a stale entry, or an excluded function that executed during some compile)
    problems += an["exclusion"]
    print(f"[prod_exec] EXCLUDED_FNS reachability: {len(an['exclusion'])} problem(s) over "
          f"{sum(len(v) for v in R.EXCLUDED_FNS.values())} entries")

    if args.report:
        Path(args.report).write_text(json.dumps({
            "head": head, "shipped": bi_s, "instrumented": bi_i, "scope": R.SCOPE, "excluded": R.EXCLUDED,
            "excluded_fns": R.EXCLUDED_FNS,
            "key_scheme": KEY_SCHEME,
            "units": {k: {**u, "evidence": evidenced.get(k)} for k, u in units.items()},
            "modules": {r.mod.name: {"admitted": sorted(r.admitted), "executed": dict(r.executed), "red": r.red, "notes": r.notes}
                        for r in results},
        }, indent=1), encoding="utf-8")
    if args.only:
        for p in problems:
            print(f"[prod_exec] FAIL: {p}")
        print("[prod_exec] --only: ratchet not evaluated")
        return 1 if problems else 0

    base = json.loads(BASELINE.read_text(encoding="utf-8")) if BASELINE.exists() else {"unevidenced": {}, "repins": []}
    pinned = set(base.get("unevidenced", {}))
    now = set(unev)
    regress = sorted(now - pinned)
    stale = sorted(k for k in pinned & set(units) if k not in now)
    gone = sorted(pinned - set(units))
    if args.update_baseline:
        entry = {"date": dt.date.today().isoformat(), "head": head[:12], "reason": args.reason,
                 "added": regress, "removed_stale": stale, "removed_gone": gone}
        out = {
            "_note": "WASM production gate G1 ratchet (spec 29-09-26 P1/P4/P5): every unit here is a compiler-derived "
                     "region/arm of the WASM emitter's lowering code with NO executed evidence in the wasm_net reach run. "
                     "It may only shrink; a new entry needs --update-baseline --reason. D5 (release quarantine) reads this file.",
            "key_scheme": KEY_SCHEME,
            "scope": R.SCOPE, "excluded": R.EXCLUDED, "excluded_fns": R.EXCLUDED_FNS, "head": head[:12],
            "units": {"regions": n_regions, "arms": n_arms, "evidenced": len(evidenced), "unevidenced": len(unev)},
            "unevidenced": {k: {"kind": units[k]["kind"], "fn": units[k]["fn"], "file": units[k]["file"]} for k in unev},
            "repins": base.get("repins", []) + [entry],
        }
        BASELINE.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8", newline="\n")
        print(f"[prod_exec] baseline written: {len(unev)} unevidenced units (+{len(regress)} / -{len(stale)} stale / -{len(gone)} gone)")
        return 1 if problems else 0
    if base.get("key_scheme") != KEY_SCHEME:
        problems.append(f"KEY SCHEME — the baseline is keyed '{base.get('key_scheme', 'legacy')}', this run '{KEY_SCHEME}': "
                        "migrate it first (tools/prod_exec/migrate_keys.py --report <this run's --report>)")
    if regress:
        problems.append(f"REGRESSION — {len(regress)} new UNEVIDENCED unit(s): {regress[:20]}")
    if stale:
        problems.append(f"STALE — {len(stale)} pinned unit(s) now evidenced (re-pin deliberately with --reason): {stale[:20]}")
    if gone:
        problems.append(f"GONE — {len(gone)} pinned unit(s) no longer exist (changed/deleted region; re-pin with --reason): {gone[:20]}")
    for p in problems:
        print(f"[prod_exec] FAIL: {p}")
    if not problems:
        print(f"[prod_exec] ratchet OK: {len(unev)} unevidenced units, all pinned; strip-equality held on every module")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
