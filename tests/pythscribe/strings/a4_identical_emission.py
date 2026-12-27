#!/usr/bin/env python3
"""The A.4 IDENTICAL-EMISSION gate (spec 22-10-26-lib-a4-string-subset, plan A4-0 task 0.3; gate V-A4-15).

    python tests/pythscribe/strings/a4_identical_emission.py [--base-pyths BIN] [--mutant M]
    python tests/pythscribe/strings/a4_identical_emission.py --record      (re-pin the base; a reviewed change only)

R-A4-55: a module with no `str`-typed value, literal or lane emits output identical to the base compiler (no
`__strFinish`, no codec, no layout string), so JS microbench + Livermore are unaffected by construction. The NUMERIC
CORPUS is: every wasm_net module (`wasm_net.corpus()` + its determinism modules), every Livermore kernel, and the
tests/differential `.ps` programs that are pure auto-routed numeric code (>= 1 function admitted to WASM at base, no
`str` annotation, no `@wasm` decorator: under decision Q1 no string ever moves to WASM in them). Each module is
compiled with `pyths compile --target js+wasm` (cache off, the compiler's own wasm-opt OFF -- the same contract the
artifact builder uses).

ONE complete per-module EMISSION RECORD is what both sides produce and what is compared (codex r1 B1, B2):
  * the compile STATUS: the exit code and the outcome -- `compiled` (rc 0 and a non-empty `.js`), `refused` (the
    admission's own refusal, `cannot be honored`, with its reason line) or `failed` (anything else: a crash, a
    timeout, an empty emission). An expected refusal is explicit in the golden; a `failed` record is RED on its own,
    whatever the other side did, so a crash (on one side or on both) can never equal a golden;
  * EVERY file the compiler wrote into the module's output directory (the `.js` body, the `.wasm`, the `.glue.js`,
    and any other file a future CLI writes there), as suffix -> sha256; the set of suffixes is part of the record;
  * the functions the compiler reports as admitted to WASM (`WASM: f`).

The golden PINS the corpus membership (codex r1 B3): `modules` (compiled and compared) + `excluded` (the
tests/differential candidates with no admitted function at base), each with its source sha256. Before ANY compilation,
in both modes, every pinned module must be present with an unchanged source: a pinned module that left the corpus or
a pinned source that changed is RED (re-record deliberately, with the reason). A NEW unpinned module is reported in
stats["unpinned_new"] and not compared (it cannot alter a pinned module's emission).

Two modes, one comparison:
  * BASE GOLDEN (default): head's records vs the records the base compiler wrote (`a4_identical_emission_base.json`).
  * LIVE BASE (`--base-pyths BIN` / PYTHSCRIBE_A4_BASE_PYTHS): the pinned modules compiled by both compilers, records
    compared directly; each side's status is also checked against the golden's pinned outcome.
INTEGRITY: modules pinned == modules compiled on each side == modules compared, and the corpus is non-empty with
admitted WASM modules in it.

Mutants (the paired negative controls; each must turn the verdict RED with its named reason):
  always-emit-str  the codegen's `always_emit_str` test fault (A4-R: `__strFinish` and the strict codec emitted in
                   every module; compiled by the test-faults pyths, `pyths --test-fault always_emit_str`), the
                   comparison unchanged -> RED on `files[.wasm]` of every WASM module
  perturb-js       one WASM module's `.js` body gains a line, its `.wasm` / `.glue.js` unchanged -> RED on `files[.js]`
  crash-module     one module's compile is replaced by a crash (rc 101, nothing emitted) -> RED on its compile status
  drop-pinned      a pinned module (`livermore/k01_hydro`) is removed from the corpus -> RED on membership, before
                   any compilation (both modes)
  extra-module     an unpinned module is added to the corpus -> reported in unpinned_new, never compared (not RED)
Exit: 0 GREEN, 1 RED, 2 a prerequisite missing.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import tokenize
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import _a4legs as L  # noqa: E402

REPO = L.REPO
DIFF = REPO / "tests" / "differential"
WASM_NET = DIFF / "wasm_net"
GOLDEN = HERE / "a4_identical_emission_base.json"
SCHEMA = "a4-identical-emission/2"
MUTANTS = ("always-emit-str", "perturb-js", "crash-module", "drop-pinned", "extra-module")
DROP_ID = "livermore/k01_hydro"
EXTRA_ID = "wasm_net/a4_unpinned_mutant"
EXTRA_SRC = "def a4_unpinned_mutant(x: int) -> int:\n    return x + 1\n"
_WASM_LINE = re.compile(r"WASM: (\w+)")
# the admission's own refusal (`compile.rs::enforce_wasm_placement`); any other non-zero exit is a failure
ADMISSION_REFUSAL = "cannot be honored"
OUTCOMES = ("compiled", "refused", "failed")
# the fields of a record that are compared (src is pinned by the membership check, before any compilation)
COMPARED = ("rc", "outcome", "refusal", "files", "admitted")


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _wasm_net():
    """The net's own corpus. Its domain family is derived from the compiler's `pyths op-table`; the table is fetched
    HERE through the ONE capped spawner and handed to domain_gen's cache, so no uncapped child runs."""
    pyths = L.pyths_bin()
    if pyths:
        os.environ.setdefault("PYTHS_BIN", pyths)
    sys.path.insert(0, str(WASM_NET))
    import domain_gen
    import wasm_net
    key = str(wasm_net.PYTHS)
    if key not in domain_gen._TABLE:
        rc, out, err = L.run([key, "op-table"])
        if rc != 0 or not out.strip():
            raise RuntimeError(f"`{key} op-table` failed ({rc}): {err.strip()[:300]}")
        rows = [json.loads(line) for line in out.splitlines() if line.strip()]
        for row in rows:
            row["key"] = f"{row['op']}:{row['l']}:{row['r'] or '-'}"
        domain_gen._TABLE[key] = rows
    return wasm_net


def _numeric_program(text: str) -> bool:
    """No `str` annotation and no `@wasm` decorator (token scan, never a substring match)."""
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (tokenize.TokenError, SyntaxError):
        return False
    for i, t in enumerate(toks):
        if t.type == tokenize.NAME and t.string == "wasm" and i and toks[i - 1].string == "@":
            return False
        if t.type == tokenize.NAME and t.string == "str" and i and toks[i - 1].string in (":", "->", "[", "|", ","):
            return False
    return True


def corpus() -> dict:
    """{module id: source text}: every CANDIDATE. The tests/differential programs are candidates; the base recording
    keeps those with >= 1 admitted function in `modules` and pins the rest in `excluded`."""
    out = {}
    wn = _wasm_net()
    for m in wn.corpus(None):
        out[f"wasm_net/{m.name}"] = m.source.lstrip("\n")
    for name, src in wn.DETERMINISM_MODULES.items():
        out[f"wasm_net/determinism::{name}"] = src
    for p in sorted((DIFF / "livermore").glob("*.ps")):
        out[f"livermore/{p.stem}"] = p.read_text(encoding="utf-8")
    _, listing, _ = L.run(["git", "-C", str(REPO), "ls-files", "--", "tests/differential"])
    for rel in sorted(listing.split()):
        if not rel.endswith(".ps") or "/livermore/" in rel:
            continue
        text = (REPO / rel).read_text(encoding="utf-8")
        if _numeric_program(text):
            out[f"differential/{rel[len('tests/differential/'):]}"] = text
    return out


# ------------------------------------------------------------------------------------------------- emission
def compile_raw(pyths: str, mods: dict, work: Path, fault: str | None = None) -> dict:
    """{module id: {"rc", "log", "files": {suffix: bytes}}}: every file the compiler wrote into the module's own
    output directory (the input `.ps` aside), keyed by its name with the module stem removed (`.js`, `.wasm`,
    `.glue.js`, ...). Compiled with the ONE capped spawner."""
    work.mkdir(parents=True, exist_ok=True)
    items = sorted(mods.items())

    def one(it):
        i, (mid, src) = it
        d = work / f"m{i:04d}"
        d.mkdir(parents=True, exist_ok=True)
        stem = re.sub(r"\W", "_", mid.rsplit("/", 1)[-1].replace("::", "_"))
        ps = d / f"{stem}.ps"
        ps.write_text(src, encoding="utf-8", newline="\n")
        env = os.environ | {"PYTHS_NO_CACHE": "1", "PYTHS_WASM_OPT": str((d / ".no-wasm-opt").resolve())}
        try:
            pre = ["--test-fault", fault] if fault else []
            rc, out, err = L.run([pyths, *pre, "compile", str(ps), "--target", "js+wasm", "-o", str(d / f"{stem}.js"),
                                  "--no-dts", "--verbose"], cwd=d, env=env)
        except OSError as e:  # the compiler could not be spawned: a failed record, never a missing one
            rc, out, err = -1, "", f"spawn failed: {e}"
        files = {}
        for f in sorted(d.rglob("*")):
            if not f.is_file() or f == ps:
                continue
            rel = f.relative_to(d).as_posix()
            files[rel[len(stem):] if rel.startswith(stem) else f"/{rel}"] = f.read_bytes()
        shutil.rmtree(d, ignore_errors=True)
        return mid, {"rc": rc, "log": L._ANSI.sub("", out + err), "files": files}
    return dict(L.pool(one, list(enumerate(items))))


def _status(rc: int, files: dict, log: str) -> tuple[str, str | None]:
    """(outcome, refusal line)."""
    if rc == 0:
        return ("compiled", None) if files.get(".js") else ("failed", None)
    line = next((" ".join(x.split()) for x in log.splitlines() if ADMISSION_REFUSAL in x), None)
    return ("refused", line) if line else ("failed", None)


def record_of(src: str, raw: dict) -> dict:
    """The ONE complete emission record of a module (the golden stores exactly this, minus `why`)."""
    outcome, refusal = _status(raw["rc"], raw["files"], raw["log"])
    rec = {"src": _sha(src.encode("utf-8")), "rc": raw["rc"], "outcome": outcome, "refusal": refusal,
           "files": {k: _sha(v) for k, v in sorted(raw["files"].items())},
           "admitted": sorted(set(_WASM_LINE.findall(raw["log"])))}
    if outcome == "failed":
        rec["why"] = " ".join(raw["log"].split())[-300:] or "(no output)"
    return rec


def _plant(raw: dict, mutant: str | None, pinned: dict) -> dict:
    """Apply a byte / status mutant to the HEAD raw outputs (a copy; the cache is never touched)."""
    if mutant not in ("perturb-js", "crash-module"):
        return raw
    out = {mid: {**r, "files": dict(r["files"])} for mid, r in raw.items()}
    if mutant == "perturb-js":
        mid = plant_target(pinned, wasm=True)
        out[mid]["files"][".js"] = out[mid]["files"][".js"] + b"// a4 perturb-js mutant\n"
    elif mutant == "crash-module":
        mid = plant_target(pinned, wasm=False)
        out[mid] = {"rc": 101, "log": "thread 'main' panicked (a4 crash-module mutant)", "files": {}}
    return out


def plant_target(pinned: dict, wasm: bool) -> str:
    """The module a single-module mutant hits: the first pinned module with (wasm=True) / without admitted WASM.
    The no-WASM one is codex r1's B1 case: its old golden held `-` for both sidecar hashes."""
    return next(mid for mid, r in sorted(pinned.items()) if bool(r["admitted"]) == wasm)


# ------------------------------------------------------------------------------------------------- the checks
def golden_problems(golden: dict) -> list[str]:
    """The golden itself is well-formed: the schema, and every pinned module a complete record of a `compiled` or an
    explicitly `refused` module (a hand-edited `failed`, a missing field or an empty `.js` is RED)."""
    probs = []
    if golden.get("schema") != SCHEMA:
        return [f"GOLDEN: schema {golden.get('schema')!r} != {SCHEMA!r} (re-record with --record)"]
    for mid, r in sorted(golden.get("modules", {}).items()):
        missing = [k for k in ("src", *COMPARED) if k not in r]
        if missing:
            probs.append(f"GOLDEN: {mid} lacks {missing}")
        elif r["outcome"] == "compiled" and (r["rc"] != 0 or ".js" not in r["files"]):
            probs.append(f"GOLDEN: {mid} pins `compiled` without rc 0 and a `.js` ({r['rc']}, {sorted(r['files'])})")
        elif r["outcome"] == "refused" and (r["rc"] == 0 or not r["refusal"]):
            probs.append(f"GOLDEN: {mid} pins `refused` without a non-zero rc and the admission's refusal line")
        elif r["outcome"] not in ("compiled", "refused"):
            probs.append(f"GOLDEN: {mid} pins outcome {r['outcome']!r} (only `compiled` / an explicit `refused`)")
    for mid, r in sorted(golden.get("excluded", {}).items()):
        if "src" not in r:
            probs.append(f"GOLDEN: excluded {mid} lacks its source sha256")
    return probs


def membership_problems(golden: dict, cands: dict) -> list[str]:
    """The live corpus == the golden's modules + excluded, every pinned source unchanged. Run BEFORE any compile."""
    probs = []
    pinned = {**golden["excluded"], **golden["modules"]}
    for mid, pin in sorted(pinned.items()):
        if mid not in cands:
            probs.append(f"MEMBERSHIP: pinned module {mid} is absent from the corpus (a shrunk corpus)")
        elif _sha(cands[mid].encode("utf-8")) != pin["src"]:
            probs.append(f"MEMBERSHIP: {mid}: its SOURCE changed since the base recording (re-record deliberately)")
    return probs


def unpinned_new(golden: dict, cands: dict) -> list[str]:
    """Modules in the corpus that the golden does not pin. NOT red: a new module cannot change the emission of a
    pinned one, and failing on additions would force a golden re-record on every branch that adds a corpus program.
    They are reported (stats) and not compared until a deliberate re-record pins them."""
    pinned = {**golden["excluded"], **golden["modules"]}
    return sorted(set(cands) - set(pinned))


def status_problems(recs: dict, pinned: dict, side: str) -> list[str]:
    """Each record's own compile status, against the golden's pinned outcome. A `failed` record is RED whatever the
    other side holds."""
    probs = []
    for mid, r in sorted(recs.items()):
        want = pinned.get(mid, {}).get("outcome", "compiled")
        if r["outcome"] == "failed":
            probs.append(f"{mid}: compile status on {side}: rc={r['rc']}, outcome failed (a crash / an empty emission "
                         f"is never an emission; the golden pins {want}): {r.get('why', '')[-160:]}")
        elif r["outcome"] != want:
            probs.append(f"{mid}: compile status on {side}: outcome {r['outcome']} (rc={r['rc']}), the golden pins "
                         f"{want}")
    return probs


def _diffs(b: dict, h: dict) -> list[str]:
    out = []
    for k in COMPARED:
        if k == "files":
            bf, hf = b.get("files", {}), h.get("files", {})
            out += [f"files[{s}]" for s in sorted(set(bf) | set(hf)) if bf.get(s) != hf.get(s)]
        elif b.get(k) != h.get(k):
            out.append(k)
    return out


def compare(base: dict, head: dict, problems: list, stats: dict) -> None:
    stats["modules_base"] = len(base)
    stats["modules_head"] = len(head)
    if not base:
        problems.append("INTEGRITY: the numeric corpus is empty")
        return
    admitted = sum(1 for r in base.values() if r["admitted"])
    stats["modules_with_wasm"] = admitted
    if admitted == 0:
        problems.append("INTEGRITY: no module of the numeric corpus is admitted to WASM at base (a vacuous corpus)")
    compared = same = 0
    for mid, b in sorted(base.items()):
        h = head.get(mid)
        if h is None:
            problems.append(f"{mid}: in the base corpus, absent from head (a shrunk corpus)")
            continue
        compared += 1
        diffs = _diffs(b, h)
        if diffs:
            problems.append(f"{mid}: emission differs from base in {diffs} (R-A4-55: identical emission)")
        else:
            same += 1
    for mid in sorted(set(head) - set(base)):
        problems.append(f"{mid}: compiled by head, absent from the base (an unpinned module)")
    stats["modules_compared"] = compared
    stats["modules_identical"] = same
    if compared != len(base):
        problems.append(f"INTEGRITY: {len(base)} base modules loaded, {compared} compared")


def _absolute(binary: str) -> str:
    p = Path(binary)
    return str(p.resolve()) if p.is_file() else (shutil.which(binary) or binary)


def load_golden() -> dict:
    return json.loads(GOLDEN.read_text(encoding="utf-8"))


def _raw(pyths: str, mods: dict, work: Path, cache: dict | None, fault: str | None = None) -> dict:
    key = (str(pyths), tuple(sorted(mods)), fault)
    if cache is not None and key in cache:
        return cache[key]
    raw = compile_raw(pyths, mods, work, fault)
    if cache is not None:
        cache[key] = raw
    return raw


def run(mutant: str | None = None, base_pyths: str | None = None, work: Path | None = None,
        cache: dict | None = None) -> tuple[list, list, dict]:
    """(problems, pending, stats). `cache` (a dict) memoizes the raw compiler outputs per (compiler, module set), so
    the byte / status mutants re-judge the SAME compilation (a mutant is applied to a copy, after compiling)."""
    if mutant is not None and mutant not in MUTANTS:
        raise ValueError(mutant)
    problems, pending, stats = [], [], {}
    pyths = L.pyths_bin()
    if not pyths:
        pending.append("the `pyths` compiler (PYTHSCRIBE_PYTHS / target/release/pyths)")
        return problems, pending, stats
    base_pyths = base_pyths or os.environ.get("PYTHSCRIBE_A4_BASE_PYTHS") or None
    # each compile runs with its module directory as cwd: a relative compiler path is resolved here, once
    pyths = _absolute(pyths)
    base_pyths = _absolute(base_pyths) if base_pyths else None
    golden = load_golden()
    stats["mode"] = (f"live base {base_pyths}" if base_pyths else
                     f"base golden {golden.get('base_commit')} ({golden.get('pyths_version')})")
    stats["modules_compiled_base"] = stats["modules_compiled_head"] = 0
    problems += golden_problems(golden)
    if problems:
        return problems, pending, stats
    # MEMBERSHIP first, in both modes, before either compilation (codex r1 B3)
    cands = corpus()
    if mutant == "drop-pinned":
        assert DROP_ID in cands and DROP_ID in golden["modules"], DROP_ID
        del cands[DROP_ID]
    if mutant == "extra-module":
        cands[EXTRA_ID] = EXTRA_SRC
    stats["modules_pinned"] = len(golden["modules"])
    stats["candidates_excluded"] = len(golden["excluded"])
    problems += membership_problems(golden, cands)
    stats["unpinned_new"] = unpinned_new(golden, cands)
    if problems:
        return problems, pending, stats
    pinned = golden["modules"]
    mods = {mid: cands[mid] for mid in pinned}
    own = work is None
    work = Path(tempfile.mkdtemp(prefix="a4e_")) if own else Path(work)
    try:
        if mutant == "always-emit-str":
            # A4-R: the plant is the CODEGEN's test fault (the shipped release pyths has no `--test-fault`)
            tf = L.tf_pyths_bin()
            if tf is None:
                pending.append("the test-faults pyths (PYTHSCRIBE_PYTHS_TEST_FAULTS) for the `always_emit_str` codegen fault")
                return problems, pending, stats
            head_raw = _raw(_absolute(tf), mods, work / "head_tf", cache, fault="always_emit_str")
        else:
            head_raw = _plant(_raw(pyths, mods, work / "head", cache), mutant, pinned)
        head = {mid: record_of(mods[mid], r) for mid, r in head_raw.items()}
        stats["modules_compiled_head"] = len(head)
        if base_pyths:
            base = {mid: record_of(mods[mid], r) for mid, r in _raw(base_pyths, mods, work / "base", cache).items()}
            stats["modules_compiled_base"] = len(base)
            problems += status_problems(base, pinned, "base")
        else:
            base = pinned
        problems += status_problems(head, pinned, "head")
        compare(base, head, problems, stats)
        if len(head) != len(pinned):
            problems.append(f"INTEGRITY: {len(pinned)} modules pinned, {len(head)} compiled by head")
    finally:
        if own:
            shutil.rmtree(work, ignore_errors=True)
    return problems, pending, stats


def record() -> int:
    pyths = L.pyths_bin()
    if not pyths:
        print("a4_identical_emission: no pyths", file=sys.stderr)
        return 2
    pyths = _absolute(pyths)
    cands = corpus()
    work = Path(tempfile.mkdtemp(prefix="a4e_rec_"))
    try:
        recs = {mid: record_of(cands[mid], r) for mid, r in compile_raw(pyths, cands, work).items()}
    finally:
        shutil.rmtree(work, ignore_errors=True)
    keep = {k: v for k, v in recs.items() if not k.startswith("differential/") or v["admitted"]}
    failed = sorted(k for k, v in keep.items() if v["outcome"] == "failed")
    if failed:  # a crash is never pinned: an expected refusal is the admission's, recorded as `refused`
        for k in failed:
            print(f"a4_identical_emission: {k}: rc={keep[k]['rc']} failed: {keep[k]['why']}", file=sys.stderr)
        print(f"a4_identical_emission: NOT recorded ({len(failed)} module(s) failed to compile)", file=sys.stderr)
        return 1
    excluded = {k: {"src": v["src"], "rc": v["rc"], "outcome": v["outcome"],
                    "why": "no function admitted to WASM at base"}
                for k, v in sorted(recs.items()) if k not in keep}
    ver = L.run([pyths, "--version"])[1].strip()
    head = L.run(["git", "-C", str(REPO), "rev-parse", "--short=8", "HEAD"])[1].strip()
    base = L.run(["git", "-C", str(REPO), "merge-base", "HEAD", "main"])[1].strip()[:8]
    doc = {"schema": SCHEMA, "base_commit": base or head, "recorded_at": head,
           "pyths_version": ver,
           "note": "recorded by the BASE compiler (the merge-base's crates: A4-0 changes no product code); a "
                   "re-record is a reviewed change with its reason. r2 (codex r1 B1-B3): each module is ONE complete "
                   "record (rc + outcome + every emitted file + the admitted functions); `excluded` pins the "
                   "tests/differential candidates without WASM so the whole membership is fixed",
           "modules": dict(sorted(keep.items())), "excluded": excluded}
    GOLDEN.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"a4_identical_emission: recorded {len(keep)} modules ({sum(1 for v in keep.values() if v['admitted'])} "
          f"with WASM, {sum(1 for v in keep.values() if v['outcome'] == 'refused')} refused) + {len(excluded)} "
          f"excluded candidates from {ver} at {head} (base {base})")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--mutant", choices=MUTANTS)
    ap.add_argument("--base-pyths")
    ap.add_argument("--record", action="store_true")
    a = ap.parse_args(argv)
    if a.record:
        return record()
    problems, pending, stats = run(a.mutant, a.base_pyths)
    for k, v in stats.items():
        print(f"[a4-emission] {k}: {v}")
    for p in pending:
        print(f"[a4-emission] PENDING {p}")
    for p in problems[:40]:
        print(f"[a4-emission] RED {p}")
    if len(problems) > 40:
        print(f"[a4-emission] RED ... {len(problems) - 40} more")
    green = not problems and not pending
    print(f"[a4-emission] {'GREEN' if green else 'RED' if problems else 'PENDING'}: {len(problems)} problem(s)")
    return 0 if green else 1 if problems else 2


if __name__ == "__main__":
    sys.exit(main())
