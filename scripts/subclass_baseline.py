#!/usr/bin/env python3
r"""subclass_baseline.py -- the 609c M0 BASELINES of spec 15-10-26-lib-builtin-subclass (V8 (i), (iv)).

  emit  : the emitted module JS of every repo `.ps` (git ls-files) and every external-corpus
          program (micropython / rustpython / nuitka_basics / p2w_golden), compiled with
          `pyths compile --target js --stdout`. Stored as sha256 per source (the source's own
          sha256 alongside, so a changed source is reported, never silently re-baselined).
  run   : the RUNTIME stdout of every repo example program (`examples/**/*.ps`) that `pyths run`
          completes (V8 (iv): behaviour changes such as I10's dataclass hashing are listed, not
          only emission changes).

  capture --bin MAIN          write tests/subclass_census/{emit,run}_baseline.json from MAIN
  check   --bin CANDIDATE     compare CANDIDATE to the committed baselines:
          * identical                     -- the module JS is byte-identical
          * registration-only             -- identical once the I7' registration line
                                             (`__pySubAssume(...)` and its import specifier) is
                                             removed -- the ONE admitted difference (I6)
          * i10-dataclass-hash            -- identical once the registration AND the generated
                                             dataclass `__hash__` member (609c M2, I10 arm 4) are
                                             removed -- the documented emission change
          * r1-semantic                   -- identical once the registration, the dataclass `__hash__`
                                             AND the three documented 609c r1 root fixes are reverted
                                             (each a CPython-semantics change of a lowering that was
                                             wrong for PLAIN values too): B4 a `match` literal / value
                                             pattern compares with `__pyMatchEq` (CPython `==`; was
                                             `===`: `case 2:` missed 2.0, `case 1:` missed True); B5 a
                                             protocol dunder assigned on a known class after creation
                                             goes through `__pyClassAttr` (was a raw class-object store,
                                             invisible to every implicit lookup); B6 the `.NF` fast path
                                             carries its presentation type (`pyFixed(x, N, 1)`: `INF`)
          * fact-set                      -- the module (or its marked project) SETS a build fact
                                             (a builtin subclass / dynamic base): the dispatching
                                             form is required there, so a difference is expected
          * DIFFERS                       -- RED (a no-subclass module changed)
          and for run: same stdout, or a listed I10 row (V8 (iv)), else RED.
Exit: 0 green, 1 red, 2 usage. Every subprocess is capped at 60 s; at most 4 run at once.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
EMIT = ROOT / "tests/subclass_census/emit_baseline.json"
RUN = ROOT / "tests/subclass_census/run_baseline.json"
CORPORA = ["micropython", "rustpython", "nuitka_basics", "p2w_golden"]
TIMEOUT = 60
JOBS = 4
# V8 (iv): run-baseline rows whose behaviour I10 changes on purpose (CPython's), each with the
# CPython behaviour it now matches. Empty until a milestone lists one.
I10_CHANGED: dict[str, str] = {}


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sources():
    out = []
    ls = subprocess.run(["git", "ls-files", "*.ps"], cwd=ROOT, capture_output=True, text=True).stdout
    for rel in ls.split():
        out.append(("repo", rel))
    for c in CORPORA:
        for p in sorted((ROOT / "tests/conformance" / c / "programs").rglob("*.py")):
            out.append((c, p.relative_to(ROOT).as_posix()))
    return out


def compile_js(binary: str, kind: str, rel: str, env: dict, extra=()) -> tuple[str, bytes]:
    src = ROOT / rel
    if kind == "repo":
        target = src
        tmp = None
    else:
        # corpus programs are `.py`: compile a private `.ps` copy (the harness does the same)
        tmp = tempfile.TemporaryDirectory(dir=ROOT / ".s609" if (ROOT / ".s609").exists() else None)
        target = pathlib.Path(tmp.name) / (src.stem + ".ps")
        target.write_bytes(src.read_bytes().replace(b"\r\n", b"\n"))
    try:
        r = subprocess.run([binary, "compile", str(target), "--target", "js", "--stdout", *extra],
                           capture_output=True, timeout=TIMEOUT, env=env, cwd=str(target.parent))
        if r.returncode != 0:
            return "REFUSED", b""
        return "OK", r.stdout
    except subprocess.TimeoutExpired:
        return "TIMEOUT", b""
    finally:
        if tmp is not None:
            tmp.cleanup()


REG_LINE = re.compile(rb"^[ \t]*__pySubAssume\([^\n]*\);?[ \t]*\r?\n", re.M)


def strip_registration(js: bytes) -> bytes:
    js = REG_LINE.sub(b"", js)
    # the registration's import specifier (`, __pySubAssume` / `__pySubAssume, `)
    js = re.sub(rb"\b__pySubAssume, ", b"", js)
    js = re.sub(rb", __pySubAssume\b", b"", js)
    js = re.sub(rb"import \{ __pySubAssume \} from \"[^\"]+\";\r?\n", b"", js)
    return js


# 609c I10 arm 4 (CPython's dataclass `__hash__` action table, M2): the ONE documented emission
# change of a module WITHOUT a builtin subclass -- a dataclass gains its generated `__hash__`
# member (`get __hash__() { return null; }` for eq without frozen; a field-tuple `__hash__()` for
# frozen / unsafe_hash) and, for the latter, the `pyHash` / `pyTuple` imports.
DC_NULL = re.compile(rb"^[ \t]*get __hash__\(\) \{ return null; \}\r?\n", re.M)
DC_HASH = re.compile(rb"^[ \t]*__hash__\(\) \{\r?\n[ \t]*return pyHash\(pyTuple\([^\n]*\)\);\r?\n[ \t]*\}\r?\n", re.M)


def strip_dataclass_hash(js: bytes) -> bytes:
    js = DC_NULL.sub(b"", js)
    js2 = DC_HASH.sub(b"", js)
    if js2 != js:
        body = js2.split(b"\n", 1)[1] if b"\n" in js2 else b""
        for name in (b"pyHash", b"pyTuple"):
            if not re.search(rb"\b" + name + rb"\b", body):
                js2 = re.sub(rb"\b" + name + rb", ", b"", js2, count=1)
                js2 = re.sub(rb", " + name + rb"\b", b"", js2, count=1)
    return js2


def _call_args(js: bytes, start: int):
    """The top-level comma-separated argument spans of the call whose `(` is at `start`, and the
    index just past its `)` (string literals and nested brackets respected)."""
    depth, i, args, a0 = 0, start, [], start + 1
    quote = None
    while i < len(js):
        c = js[i:i + 1]
        if quote is not None:
            if c == b"\\":
                i += 2
                continue
            if c == quote:
                quote = None
        elif c in (b'"', b"'", b"`"):
            quote = c
        elif c in (b"(", b"[", b"{"):
            depth += 1
        elif c in (b")", b"]", b"}"):
            depth -= 1
            if depth == 0:
                args.append(js[a0:i].strip())
                return args, i + 1
        elif c == b"," and depth == 1:
            args.append(js[a0:i].strip())
            a0 = i + 1
        i += 1
    return None, None


def _unimport(js: bytes, name: bytes) -> bytes:
    body = js.split(b"\n", 1)[1] if b"\n" in js else b""
    if re.search(rb"\b" + re.escape(name) + rb"\b", body):
        return js
    js = re.sub(rb"\b" + re.escape(name) + rb", ", b"", js, count=1)
    js = re.sub(rb", " + re.escape(name) + rb"\b", b"", js, count=1)
    return re.sub(rb"import \{ " + re.escape(name) + rb" \} from \"[^\"]+\";\r?\n", b"", js, count=1)


def strip_r1(js: bytes) -> bytes:
    """Revert the three documented 609c r1 lowering changes (see the module docstring)."""
    # B4: __pyMatchEq(S, V) -> S === V; r2: its inline fast-exit form
    # `(S === V || (typeof S !== "string" && typeof S !== "number" && __pyMatchEq(S, V)))` -> S === V
    js = re.sub(rb'\(([\w$]+) === ("(?:[^"\\]|\\.)*"|-?\d+) \|\| \(typeof \1 !== "string" && typeof \1 !== "number" && __pyMatchEq\(\1, \2\)\)\)',
                rb"\1 === \2", js)
    out, i = b"", 0
    while True:
        j = js.find(b"__pyMatchEq(", i)
        if j < 0:
            out += js[i:]
            break
        args, end = _call_args(js, j + len(b"__pyMatchEq"))
        if args is None or len(args) != 2:
            out += js[i:j + 1]
            i = j + 1
            continue
        out += js[i:j] + args[0] + b" === " + args[1]
        i = end
    js = _unimport(out, b"__pyMatchEq")
    # B5: __pyClassAttr(C, "__x__", V); -> C.__x__ = V;
    js = re.sub(rb'^([ \t]*)__pyClassAttr\(([\w$]+), "(__\w+__)", (.*)\);[ \t]*$', rb"\1\2.\3 = \4;", js, flags=re.M)
    js = _unimport(js, b"__pyClassAttr")
    # B6: pyFixed(X, N, 1) -> pyFixed(X, N)
    out, i = b"", 0
    while True:
        j = js.find(b"pyFixed(", i)
        if j < 0:
            out += js[i:]
            break
        args, end = _call_args(js, j + len(b"pyFixed"))
        if args is None or len(args) != 3 or args[2] != b"1":
            out += js[i:j + 1]
            i = j + 1
            continue
        out += js[i:j] + b"pyFixed(" + args[0] + b", " + args[1] + b")"
        i = end
    return out


def has_registration(js: bytes) -> bool:
    return REG_LINE.search(js) is not None


def sets_fact(binary: str, kind: str, rel: str) -> bool:
    src = ROOT / rel
    probe = [src]
    if kind == "repo":
        d = src.parent
        while True:
            if (d / "pyths.toml").is_file():
                probe.append(d)
                break
            if d == ROOT or d.parent == d:
                break
            d = d.parent
    for p in probe:
        if kind != "repo":
            with tempfile.TemporaryDirectory() as td:
                t = pathlib.Path(td) / (src.stem + ".ps")
                t.write_bytes(src.read_bytes())
                out = subprocess.run([binary, "prescan", str(t)], capture_output=True, text=True,
                                     timeout=TIMEOUT).stdout
        else:
            out = subprocess.run([binary, "prescan", str(p)], capture_output=True, text=True,
                                 timeout=TIMEOUT).stdout
        try:
            if json.loads(out.strip().splitlines()[-1])["facts"] != "none":
                return True
        except Exception:
            return True  # a prescan that does not answer is treated as fact-setting (reported)
    return False


def env_for():
    e = {**os.environ, "PYTHS_NO_CACHE": "1"}
    return e


def capture(binary: str):
    env = env_for()
    srcs = sources()
    rows = {}
    with cf.ThreadPoolExecutor(JOBS) as ex:
        futs = {ex.submit(compile_js, binary, k, r, env): (k, r) for k, r in srcs}
        for f in cf.as_completed(futs):
            k, r = futs[f]
            st, js = f.result()
            rows[r] = {"kind": k, "status": st, "js": sha(js) if st == "OK" else None,
                       "src": sha((ROOT / r).read_bytes())}
    EMIT.parent.mkdir(parents=True, exist_ok=True)
    data = {"_comment": ["609c M0 emit baseline (scripts/subclass_baseline.py capture), main binary",
                         f"command: python scripts/subclass_baseline.py capture --bin {binary}"],
            "rows": dict(sorted(rows.items()))}
    EMIT.write_text(json.dumps(data, indent=0, sort_keys=False) + "\n", encoding="utf-8", newline="\n")
    ok = sum(1 for v in rows.values() if v["status"] == "OK")
    print(f"emit baseline: {len(rows)} sources, {ok} compiled, {len(rows) - ok} refused/timeout")
    capture_run(binary)


def run_targets():
    ls = subprocess.run(["git", "ls-files", "examples/*.ps", "examples/**/*.ps"], cwd=ROOT,
                        capture_output=True, text=True).stdout
    return sorted(set(ls.split()))


def run_one(binary: str, rel: str, env: dict):
    try:
        r = subprocess.run([binary, "run", str(ROOT / rel)], capture_output=True, timeout=TIMEOUT,
                           env=env, cwd=str((ROOT / rel).parent))
        return r.returncode, r.stdout
    except subprocess.TimeoutExpired:
        return "TIMEOUT", b""


def capture_run(binary: str):
    env = env_for()
    rows = {}
    with cf.ThreadPoolExecutor(JOBS) as ex:
        futs = {ex.submit(run_one, binary, r, env): r for r in run_targets()}
        for f in cf.as_completed(futs):
            r = futs[f]
            rc, out = f.result()
            if rc == 0:
                rows[r] = {"stdout": sha(out), "head": out[:200].decode("utf-8", "replace")}
    RUN.write_text(json.dumps({"_comment": ["609c M0 runtime baseline (V8 (iv)): examples/**/*.ps that "
                                            "`pyths run` completes on main"],
                               "rows": dict(sorted(rows.items()))}, indent=0) + "\n", encoding="utf-8", newline="\n")
    print(f"run baseline: {len(rows)} runnable example programs")


def check(binary: str) -> int:
    base = json.loads(EMIT.read_text(encoding="utf-8"))["rows"]
    env = env_for()
    counts = {"identical": 0, "registration-only": 0, "i10-dataclass-hash": 0, "r1-semantic": 0, "fact-set": 0, "DIFFERS": 0, "skipped": 0,
              "source-changed": 0}
    red = []
    reg_jobs = []
    jobs = [(base[r]["kind"], r) for r in base if base[r]["status"] == "OK"]
    counts["skipped"] = len(base) - len(jobs)
    with cf.ThreadPoolExecutor(JOBS) as ex:
        futs = {ex.submit(compile_js, binary, k, r, env): (k, r) for k, r in jobs}
        for f in cf.as_completed(futs):
            k, r = futs[f]
            if not (ROOT / r).exists() or sha((ROOT / r).read_bytes()) != base[r]["src"]:
                counts["source-changed"] += 1
                continue
            st, js = f.result()
            if st == "OK" and sha(js) == base[r]["js"]:
                counts["identical"] += 1
                reg_jobs.append((k, r, js))
            elif st == "OK" and sha(strip_registration(js)) == base[r]["js"]:
                counts["registration-only"] += 1
                reg_jobs.append((k, r, js))
            elif st == "OK" and sha(strip_dataclass_hash(strip_registration(js))) == base[r]["js"]:
                counts["i10-dataclass-hash"] += 1  # the documented I10 arm-4 change (M2)
                reg_jobs.append((k, r, js))
            elif st == "OK" and sha(strip_r1(strip_dataclass_hash(strip_registration(js)))) == base[r]["js"]:
                counts["r1-semantic"] += 1  # the documented r1 root fixes (B4 / B5 / B6)
                reg_jobs.append((k, r, js))
            elif sets_fact(binary, k, r):
                counts["fact-set"] += 1
            else:
                counts["DIFFERS"] += 1
                red.append((r, st))
    print("emit check: " + ", ".join(f"{k}={v}" for k, v in counts.items()))
    for r, st in sorted(red)[:40]:
        print(f"  DIFFERS {r} ({st})")
    # V8 (i′) the STRUCTURAL check: the registration line is present iff the module emitted a
    # fact-dependent lowering -- decided independently by recompiling it with every build fact
    # true: the module JS changes (beyond the registration) exactly when it has such a lowering.
    reg_bad = []
    with cf.ThreadPoolExecutor(JOBS) as ex:
        futs = {ex.submit(compile_js, binary, k, r, env, ("--build-facts", "all")): (k, r, js) for k, r, js in reg_jobs}
        for f in cf.as_completed(futs):
            k, r, js = futs[f]
            st, js_all = f.result()
            dep = st == "OK" and strip_registration(js_all) != strip_registration(js)
            if dep != has_registration(js):
                reg_bad.append((r, "registration without a fact-dependent lowering" if not dep
                                else "a fact-dependent lowering without the registration"))
    print(f"registration check: {len(reg_jobs) - len(reg_bad)}/{len(reg_jobs)} modules agree "
          f"(line present iff the module JS changes under --build-facts all)")
    for r, why in sorted(reg_bad)[:40]:
        print(f"  REGISTRATION {r}: {why}")
    red += reg_bad
    rbase = json.loads(RUN.read_text(encoding="utf-8"))["rows"]
    rred = []
    with cf.ThreadPoolExecutor(JOBS) as ex:
        futs = {ex.submit(run_one, binary, r, env): r for r in rbase}
        for f in cf.as_completed(futs):
            r = futs[f]
            rc, out = f.result()
            if rc != 0 or sha(out) != rbase[r]["stdout"]:
                if r not in I10_CHANGED:
                    rred.append(r)
    print(f"run check: {len(rbase) - len(rred)}/{len(rbase)} same stdout; {len(rred)} changed")
    for r in rred:
        print(f"  RUN CHANGED {r}")
    return 1 if red or rred else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["capture", "check"])
    ap.add_argument("--bin", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "capture":
        capture(a.bin)
        return 0
    return check(a.bin)


if __name__ == "__main__":
    sys.exit(main())
