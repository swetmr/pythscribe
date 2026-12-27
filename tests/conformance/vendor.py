#!/usr/bin/env python3
r"""Vendor an external corpus at its pinned upstream commit (v0.2.10 plan §3 A.11).

  python tests/conformance/vendor.py <corpus> --checkout <dir>   # <dir> = upstream checkout @ pin
  python tests/conformance/vendor.py <corpus> --pin-only         # re-pin our own ported files

Reads `tests/conformance/<corpus>/corpus.json` "vendor":
  repo, commit          the upstream pin; the checkout's HEAD must equal it (else refuse)
  include               globs relative to the checkout (e.g. "tests/basics/*.py")
  strip                 prefix removed to form the path under programs/
  exclude               {regex over the upstream path: reason} — selection rule, recorded
  pinned                {local file under the corpus dir: upstream "path" or "commit:path"} —
                        LICENSE / NOTICE / support modules, copied verbatim + sha256-pinned
  support_modules       support idents (file stems among `pinned`) available to every program
  oracle_rc0            true: a program CPython exits non-zero on is EXCLUDED (RustPython,
                        MicroPython); false: an uncaught exception is scored (Nuitka `exc_message`)
Every candidate runs under CPython 3.14 TWICE (PYTHONHASHSEED=0, the support modules alongside);
EXCLUDED (not vendored, recorded in MANIFEST "excluded" with the reason): CPython fails (or, with
oracle_rc0 false, fails with no scoreable exception / an Import/Syntax/SystemExit error), prints
only `SKIP`, differs between the two runs, or times out. The gate never re-runs this selection —
it enforces the MANIFEST. Upstream expected-output files (.exp/.out) are never vendored or read.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import harness as H  # noqa: E402
import normalise as N  # noqa: E402

_UNSCOREABLE_EXC = ("ImportError", "ModuleNotFoundError", "SyntaxError", "IndentationError",
                    "TabError", "SystemExit")


def lf(b: bytes) -> bytes:
    return b.replace(b"\r\n", b"\n")


def fetch(repo: str, commit: str, spec: str, checkout: Path | None) -> bytes:
    c, _, path = spec.rpartition(":") if ":" in spec else ("", "", spec)
    c = c or commit
    if checkout is not None and c == commit and (checkout / path).exists():
        return (checkout / path).read_bytes()
    owner_repo = repo.rstrip("/").removeprefix("https://github.com/")
    url = f"https://raw.githubusercontent.com/{owner_repo}/{c}/{path}"
    with urllib.request.urlopen(url, timeout=60) as r:  # noqa: S310 - pinned https upstream
        return r.read()


def oracle_twice(name: str, src: bytes, support: dict[str, bytes], timeout: int):
    with tempfile.TemporaryDirectory(prefix="vendor_") as d:
        d = Path(d)
        for ident, b in support.items():
            (d / f"{ident}.py").write_bytes(lf(b))
        f = d / f"{Path(name).name}.py"
        f.write_bytes(lf(src))
        env = {**os.environ, "PYTHONHASHSEED": "0", "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
        runs = [H.run([*H.ORACLE, "-X", "utf8", str(f)], cwd=str(d), env=env, timeout=timeout)
                for _ in range(2)]
    return runs


def decide(runs, rc0: bool) -> dict | None:
    """None (vendor it) or an exclusion {"code": <harness.EXCLUSION_CODES>, "evidence": {...}}."""
    (rc, out, err), (rc2, out2, err2) = runs
    last = (err.strip().splitlines() or [""])[-1][:200]
    ev = {"rc": [rc, rc2], "stdout_sha256": [hashlib.sha256(N.addr(out).encode()).hexdigest()[:16],
                                             hashlib.sha256(N.addr(out2).encode()).hexdigest()[:16]],
          "stderr_last": last}
    if rc == H.RESOURCE_RC or rc2 == H.RESOURCE_RC:  # CPython itself exceeds the 1 GiB cap
        return {"code": "oracle_resource_limit", "evidence": {**ev, "limit_bytes": H.spawn.MEM_LIMIT}}
    if rc == H.OUTPUT_RC or rc2 == H.OUTPUT_RC:  # CPython prints more than the capture budget
        return {"code": "oracle_output_limit", "evidence": {**ev, "limit_bytes": H.spawn.OUT_LIMIT}}
    if rc == H.TIMEOUT_RC or rc2 == H.TIMEOUT_RC:
        return {"code": "oracle_timeout", "evidence": ev}
    if (rc, N.addr(out)) != (rc2, N.addr(out2)):
        return {"code": "oracle_nondeterministic", "evidence": ev}
    if rc != 0:
        chain = N.cpython_chain(err)
        if chain is None:  # a compile-time SyntaxError prints no Traceback header: pre-execution
            pre = last.split(":", 1)[0] in _UNSCOREABLE_EXC
            return {"code": "oracle_pre_execution" if pre else "oracle_exit_no_traceback", "evidence": ev}
        if chain[-1].split(":", 1)[0] in _UNSCOREABLE_EXC or chain[0].split(":", 1)[0] in _UNSCOREABLE_EXC:
            return {"code": "oracle_pre_execution", "evidence": ev}
        if rc0:
            return {"code": "oracle_fails", "evidence": ev}
    if out.strip() == "SKIP":
        return {"code": "skip_probe", "evidence": ev}
    return None


def nontraceback_stderr(err: str) -> bool:
    """CPython wrote to stderr outside an uncaught-exception traceback (the S4c limit: such text is
    not compared by the harness; recorded per program in MANIFEST `oracle_stderr_nontraceback`)."""
    lines = [l for l in (err or "").replace("\r\n", "\n").split("\n") if l.strip()]
    if "Traceback (most recent call last):" in lines:
        lines = lines[:lines.index("Traceback (most recent call last):")]
    return bool(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("corpus")
    ap.add_argument("--checkout", type=Path, default=None)
    ap.add_argument("--pin-only", action="store_true")
    ap.add_argument("--verify", action="store_true", help="re-derive + diff; write nothing")
    args = ap.parse_args()
    cdir = HERE / args.corpus
    cfg = json.loads((cdir / "corpus.json").read_text(encoding="utf-8"))
    v = cfg["vendor"]
    prog_dir = cdir / cfg.get("programs_dir", "programs")
    mpath = cdir / "MANIFEST.json"

    if args.pin_only:  # our own ported files (e.g. the autotester): re-pin what is on disk
        m = json.loads(mpath.read_text(encoding="utf-8")) if mpath.exists() else {}
        files = sorted({p for g in cfg["globs"] for p in prog_dir.glob(g) if p.is_file()})
        m["programs"] = {p.relative_to(prog_dir).as_posix():
                         hashlib.sha256(lf(p.read_bytes())).hexdigest() for p in files}
        m["pinned"] = {rel: hashlib.sha256(lf((cdir / rel).read_bytes())).hexdigest()
                       for rel in v.get("pinned", {})}
        m["upstream"] = {k: v[k] for k in ("repo", "commit", "path", "license") if k in v}
        mpath.write_text(json.dumps(m, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"pinned {len(files)} programs + {len(m['pinned'])} extras -> {mpath}")
        return 0

    co = args.checkout
    if co is None:
        sys.exit("--checkout <upstream checkout at the pinned commit> is required")
    head = subprocess.run(["git", "-C", str(co), "rev-parse", "HEAD"], capture_output=True,
                          text=True, check=True).stdout.strip()
    if head != v["commit"]:
        sys.exit(f"checkout HEAD {head} != pinned commit {v['commit']}; refusing")

    pinned_bytes = {rel: fetch(v["repo"], v["commit"], spec, co) for rel, spec in v["pinned"].items()}
    support = {Path(rel).stem: b for rel, b in pinned_bytes.items()
               if Path(rel).stem in cfg.get("support_modules", [])}
    cands = sorted({p for g in v["include"] for p in co.glob(g) if p.is_file()})
    excluded: dict[str, dict] = {}
    keep: list[tuple[str, bytes]] = []
    todo = []
    for p in cands:
        up = p.relative_to(co).as_posix()
        rel = up.removeprefix(v["strip"])
        rule = next(((rx, r) for rx, r in v.get("exclude", {}).items() if re.search(rx, up)), None)
        if rule:
            excluded[rel] = {"code": "selection_rule", "evidence": {"rule": rule[0], "reason": rule[1]}}
            continue
        raw = p.read_bytes()
        try:
            raw.decode("utf-8")
        except UnicodeDecodeError as exc:  # N2: never vendor a program that is not strict UTF-8
            excluded[rel] = {"code": "not_utf8", "evidence": {"error": str(exc)[:160]}}
            continue
        todo.append((rel, raw))
    timeout = int(cfg.get("timeout", 90))

    def judge(t):  # r1 B1: keep the verdict + rcs, never both runs' full outputs per candidate
        runs = oracle_twice(t[0][:-3], t[1], support, timeout)
        return (t, decide(runs, bool(v.get("oracle_rc0"))), (runs[0][0], runs[1][0]),
                nontraceback_stderr(runs[0][2]))

    with ThreadPoolExecutor(H.spawn.jobs()) as ex:  # <= 4 programs at once
        results = list(ex.map(judge, todo))
    stderr_noted: list[str] = []
    nd_rules = v.get("nondeterministic", {})
    for (rel, b), reason, rcs, noted in results:
        up = v["strip"] + rel
        nd = next(((rx, r) for rx, r in nd_rules.items() if re.search(rx, up)), None)
        if nd and reason is None:  # r4 SF-4: the double run is RE-DERIVED here, then the observed
            # under-load failure is recorded alongside it (never retried in-gate)
            reason = {"code": "oracle_nondeterministic",
                      "evidence": {"rule": nd[0], "observed": nd[1],
                                   "sequential_vendor_runs_rc": list(rcs)}}
        if reason:
            excluded[rel] = reason
        else:
            keep.append((rel, b))
            if noted:
                stderr_noted.append(rel)

    m = {"upstream": {k: v[k] for k in ("repo", "commit", "path", "license") if k in v},
         "note": "sha256 of each LF-normalised file as fetched from upstream at the pinned commit; "
                 "the harness verifies every vendored program is UNMODIFIED; upstream_selected = "
                 "the include-glob count at the pin == len(programs) + len(excluded)",
         "upstream_selected": len(cands),
         "pinned": {rel: hashlib.sha256(lf(b)).hexdigest() for rel, b in pinned_bytes.items()},
         "pinned_provenance": v["pinned"],
         "programs": {rel: hashlib.sha256(lf(b)).hexdigest() for rel, b in sorted(keep)},
         "excluded": dict(sorted(excluded.items())),
         "oracle_stderr_nontraceback": sorted(stderr_noted)}
    if args.verify:  # re-derive from the pin and diff against the committed MANIFEST (review step)
        old = json.loads(mpath.read_text(encoding="utf-8"))
        diffs = [k for k in ("upstream_selected", "pinned", "programs") if old.get(k) != m[k]]
        oc = {k: (x or {}).get("code") for k, x in old.get("excluded", {}).items()}
        nc = {k: x["code"] for k, x in m["excluded"].items()}
        if oc != nc:
            diffs.append(f"excluded {sorted(set(oc.items()) ^ set(nc.items()))[:6]}")
        print(f"{args.corpus}: verify {'OK' if not diffs else 'DIFFERS: ' + ', '.join(map(str, diffs))}")
        return 1 if diffs else 0
    if prog_dir.exists():
        shutil.rmtree(prog_dir)
    for rel, b in keep:
        dst = prog_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(lf(b))
    for rel, b in pinned_bytes.items():
        (cdir / rel).parent.mkdir(parents=True, exist_ok=True)
        (cdir / rel).write_bytes(lf(b))
    mpath.write_text(json.dumps(m, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    cfg["expected_count"] = len(keep)
    (cdir / "corpus.json").write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n",
                                      encoding="utf-8")
    print(f"{args.corpus}: {len(cands)} candidates -> {len(keep)} vendored, {len(excluded)} excluded "
          f"({dict(sorted(__import__('collections').Counter(x['code'] for x in excluded.values()).items()))})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
