#!/usr/bin/env python3
"""Generated rows: a module-level binding whose name is a JS global the single-file runtime reads, or a name
that runtime declares at its top level, under `pyths run`, `pyths bundle` + node and `pyths compile --target js`
+ node, against CPython (the oracle, PYTHS_ORACLE_PYTHON).

Axes:
  name    -- derived from a `pyths bundle` output by derive_names.cjs (never a hand list): the runtime's
             global references, then its top-level declarations (Python identifiers, not keywords);
  binding -- class, class(Exception), function, variable, `import m as NAME`, `for NAME in ...`, a `global NAME`
             assigned in a function, a name bound only inside a function (the control);
  use     -- the program reads its binding (call, isinstance, except NAME, type(x).__name__, repr) and does
             ordinary runtime work beside it (a dict, a sort with a key, f-strings, //, str(float),
             json.dumps, a raised and caught built-in exception);
  host    -- run, bundle, compile;
  observables -- stdout, the uncaught exception's type and message, the exit code.

Names are run in batches (one program binds a batch of names); a batch that differs from CPython is re-run
one name per program, so every row has its own verdict. A bundle carries no standard-library module (the
keyed `BUNDLE:M` refusal), so its programs import a sibling module and print no json line.

Usage: gen_rows.py --bin LABEL=PATH [--bin LABEL=PATH ...] [--fault-name NAME] --out DIR [--batch N] [--jobs N]
The first --bin is the one judged; every label gets its own verdict per row.
"""
import argparse
import concurrent.futures as cf
import json
import keyword
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
PY = os.environ.get("PYTHS_ORACLE_PYTHON", "python3.14")
# `pyths compile --target js --no-dts` keeps an incremental cache keyed by source + target + compiler version, the
# same for every binary compared here: off, so each binary compiles each case itself (#730 r2)
os.environ["PYTHS_NO_CACHE"] = "1"
TIMEOUT = 120

BINDINGS = ["class", "exc_class", "function", "variable", "import_as", "for", "global_in_function", "local_only"]
HOSTS = ["run", "bundle", "compile"]


def bind(kind, n, i, host):
    if kind == "class":
        return f"class {n}:\n    pass\n"
    if kind == "exc_class":
        return f"class {n}(Exception):\n    pass\n"
    if kind == "function":
        return f"def {n}(a):\n    return ('f', a)\n"
    if kind == "variable":
        return f"{n} = {{'k': {i}}}\n"
    if kind == "import_as":
        return f"import {'helper730' if host == 'bundle' else 'math'} as {n}\n"
    if kind == "for":
        return f"for {n} in [{i}, {i + 1}]:\n    pass\n"
    if kind == "global_in_function":
        return f"def _set{i}():\n    global {n}\n    {n} = ('g', {i})\n_set{i}()\n"
    if kind == "local_only":
        return f"def _loc{i}():\n    {n} = ('l', {i})\n    return {n}\n"
    raise ValueError(kind)


def use(kind, n, i, host):
    if kind == "class":
        body = f"_o = {n}()\nprint({i}, type(_o).__name__, isinstance(_o, {n}), repr({n}))"
    elif kind == "exc_class":
        body = (f"try:\n    raise {n}('m', {i})\nexcept {n} as _x:\n"
                f"    print({i}, type(_x).__name__, _x.args, repr(_x), isinstance(_x, {n}))")
    elif kind == "function":
        body = f"print({i}, {n}({i}), {n}.__name__, repr({n}).split(' at ')[0])"
    elif kind == "import_as":
        # a bundled sibling module's `__name__` reads None whatever its alias (a separate gap): not observed there
        body = f"print({i}, {n}.floor(2.5){'' if host == 'bundle' else f', {n}.__name__'})"
    elif kind == "local_only":
        body = f"print({i}, _loc{i}())"
    else:
        body = f"print({i}, {n})"
    ind = "\n".join("    " + l for l in body.splitlines())
    return f"try:\n{ind}\nexcept Exception as _e:\n    print({i}, 'EXC', type(_e).__name__, _e)\n"


def work(host):
    s = (
        "_d = {'b': [3, 1, 2], 'a': 1.5}\n"
        "_d['c'] = sorted(_d['b'], key=lambda v: -v)\n"
        "print(_d, sorted(_d), f\"{_d['a']:.3f}|{7 // 2}|{str(1.5)}|{-7 // 2}|{_d['c']!r}\")\n"
        "try:\n    int('zz')\nexcept ValueError as _e:\n    print('VE', _e)\n"
        "try:\n    {}['k']\nexcept KeyError as _e:\n    print('KE', repr(_e))\n"
    )
    if host != "bundle":
        s += "import json as _json\nprint(_json.dumps(_d, sort_keys=True))\n"
    return s


def program(kind, names, host):
    out = []
    for i, n in enumerate(names):
        out.append(bind(kind, n, i, host))
    for i, n in enumerate(names):
        out.append(use(kind, n, i, host))
    out.append(work(host))
    return "".join(out)


HELPER = "def floor(x):\n    return int(x // 1)\n"

EXC_LINE = re.compile(r"^([A-Za-z_][A-Za-z0-9_.$]*): (.*)$")


def exc_of(stderr, cpython):
    lines = [l for l in stderr.splitlines() if EXC_LINE.match(l)]
    if not lines:
        return ""
    return lines[-1] if cpython else lines[0]


def run(cmd, cwd):
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=TIMEOUT)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return -9, "", "TIMEOUT"


REFUSAL = re.compile(r"((?:[A-Z0-9]+:)+[^ :]*):")


def run_host(binpath, fault, host, d):
    pre = [binpath] + (["--test-fault", fault] if fault else [])
    if host == "run":
        rc, out, err = run(pre + ["run", "p.py"], d)
        if "compile error(s)" in err or (rc != 0 and not out and "Node.js" not in err):
            return {"refused": refusal_key(err), "rc": rc, "out": out, "exc": ""}
        return {"rc": rc, "out": out, "exc": exc_of(err, False)}
    if host == "bundle":
        rc, out, err = run(pre + ["bundle", "p.py", "-o", "p.bundle.mjs"], d)
        if rc != 0:
            return {"refused": refusal_key(err), "rc": rc, "out": "", "exc": ""}
        rc, out, err = run(["node", "p.bundle.mjs"], d)
        return {"rc": rc, "out": out, "exc": exc_of(err, False)}
    rc, out, err = run(pre + ["compile", "--target", "js", "--no-dts", "p.py", "-o", "p.js"], d)
    if rc != 0:
        return {"refused": refusal_key(err), "rc": rc, "out": "", "exc": ""}
    rc, out, err = run(["node", "p.js"], d)
    return {"rc": rc, "out": out, "exc": exc_of(err, False)}


def refusal_key(err):
    clean = re.sub(r"\x1b\[[0-9;]*m", "", err)
    m = REFUSAL.search(clean)
    return m.group(1) if m else (clean.strip().splitlines() or ["?"])[-1][:120]


def oracle(d):
    rc, out, err = run([PY, "p.py"], d)
    return {"rc": rc, "out": out, "exc": exc_of(err, True)}


def same(a, b):
    return "refused" not in a and a["rc"] == b["rc"] and a["out"] == b["out"] and a["exc"] == b["exc"]


def case_dir(root, tag):
    d = root / tag
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    (d / "helper730.py").write_text(HELPER)
    nm = d / "node_modules"
    nm.mkdir()
    (nm / "pyths-runtime").symlink_to(REPO / "runtime")
    return d


def judge(root, bins, kind, host, names, tag):
    d = case_dir(root, tag)
    (d / "p.py").write_text(program(kind, names, host))
    ref = oracle(d)
    res = {lab: run_host(p, f, host, d) for lab, (p, f) in bins.items()}
    return ref, res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bin", action="append", required=True, help="LABEL=PATH[@FAULT]")
    ap.add_argument("--out", required=True)
    ap.add_argument("--batch", type=int, default=60)
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--only", default="", help="comma-separated names: re-run just these rows")
    ap.add_argument("--limit", type=int, default=0, help="first N names only (a smoke run)")
    ap.add_argument("--names-from", help="a bundle to derive the names from (default: bundle one with the first bin)")
    a = ap.parse_args()
    bins = {}
    for b in a.bin:
        lab, rest = b.split("=", 1)
        path, _, fault = rest.partition("@")
        bins[lab] = (path, fault or None)
    labels = list(bins)
    root = Path(a.out).resolve()
    root.mkdir(parents=True, exist_ok=True)

    # the name axis, from a bundle
    first_path = bins[labels[0]][0]
    if a.names_from:
        bundle = Path(a.names_from)
    else:
        d = case_dir(root, "names")
        (d / "p.py").write_text(program("variable", ["x"], "bundle"))
        rc, _, err = run([first_path, "bundle", "p.py", "-o", "p.bundle.mjs"], d)
        assert rc == 0, err
        bundle = d / "p.bundle.mjs"
    r = subprocess.run(["node", "--expose-internals", str(HERE / "derive_names.cjs"), str(bundle)],
                       capture_output=True, text=True, check=True)
    derived = json.loads(r.stdout)

    def spellable(n):
        return n.isidentifier() and n.isascii() and not keyword.iskeyword(n)

    globals_ = [n for n in derived["globals"] if spellable(n)]
    top = [n for n in derived["toplevel"] if spellable(n) and n not in globals_]
    # the Python builtins first (they are not in the reserved set): the batches that can differ come first
    import builtins
    top.sort(key=lambda n: (n not in dir(builtins), n))
    print(f"names: {len(globals_)} runtime global references (derived from the bundle, "
          f"{derived['runtime_bytes']} bytes of runtime text) + {len(top)} runtime top-level names "
          f"= {len(globals_) + len(top)}")
    print("globals:", " ".join(globals_))
    table = set(l for l in (REPO / "crates/pyths_codegen_js/src/inline_runtime_globals.txt").read_text().splitlines()
                if l and not l.startswith("#"))
    print("globals not in the emitter's table:", [n for n in globals_ if n not in table])
    names = globals_ + top
    if a.limit:
        names = names[: a.limit]
    if a.only:
        keep = set(a.only.split(","))
        names = [n for n in names if n in keep]

    jobs = []
    for kind in BINDINGS:
        for host in HOSTS:
            for k in range(0, len(names), a.batch):
                jobs.append((kind, host, names[k:k + a.batch], f"{kind}-{host}-{k}"))

    rows = {}  # (name, kind, host) -> {label: verdict}

    def verdict(ref, out):
        if "refused" in out:
            return "refused:" + out["refused"]
        return "equal" if same(out, ref) else "differ"

    def do(job):
        kind, host, batch, tag = job
        ref, res = judge(root, bins, kind, host, batch, tag)
        result = {}
        vs = {lab: verdict(ref, res[lab]) for lab in labels}
        if all(v == "equal" for v in vs.values()) or len(batch) == 1:
            for n in batch:
                result[(n, kind, host)] = (vs, ref, res)
            shutil.rmtree(root / tag, ignore_errors=True)
            return result
        for j, n in enumerate(batch):
            r1, s1 = judge(root, bins, kind, host, [n], f"{tag}-{j}")
            v1 = {lab: verdict(r1, s1[lab]) for lab in labels}
            result[(n, kind, host)] = (v1, r1, s1)
            if all(v == "equal" for v in v1.values()):
                shutil.rmtree(root / f"{tag}-{j}", ignore_errors=True)
        return result

    with cf.ThreadPoolExecutor(a.jobs) as ex:
        for res in ex.map(do, jobs):
            rows.update(res)

    lines = []
    for (n, kind, host), (vs, ref, res) in sorted(rows.items(), key=lambda kv: (kv[0][1], kv[0][2], kv[0][0])):
        lines.append(json.dumps({"name": n, "binding": kind, "host": host, **vs,
                                 "cpython_rc": ref["rc"], "cpython_exc": ref["exc"],
                                 **({lab + "_detail": res[lab] for lab in labels if vs[lab] != "equal"})}))
    (root / "rows.jsonl").write_text("\n".join(lines) + "\n")
    print(f"rows: {len(rows)} ({len(names)} names x {len(BINDINGS)} bindings x {len(HOSTS)} hosts)")
    for lab in labels:
        tally = {}
        for vs, _, _ in rows.values():
            key = vs[lab].split(":")[0] + (":" + vs[lab].split(":", 1)[1] if vs[lab].startswith("refused") else "")
            tally[key] = tally.get(key, 0) + 1
        print(f"  {lab}: " + ", ".join(f"{k} {v}" for k, v in sorted(tally.items())))
    if len(labels) >= 2:
        a0, a1 = labels[0], labels[1]
        changed = [k for k, (vs, _, _) in rows.items() if vs[a1] == "equal" and vs[a0] != "equal"]
        fixed = [k for k, (vs, _, _) in rows.items() if vs[a1] != "equal" and vs[a0] == "equal"]
        print(f"  rows equal on {a1} that are not equal on {a0}: {len(changed)}")
        print(f"  rows not equal on {a1} that are equal on {a0}: {len(fixed)}")
        for k in sorted(changed)[:20]:
            print("    changed:", k)
    for lab in labels:
        bad = sorted(k for k, (vs, _, _) in rows.items() if vs[lab] == "differ")
        by = {}
        for n, kind, host in bad:
            by.setdefault((kind, host), []).append(n)
        for (kind, host), ns in sorted(by.items()):
            print(f"  {lab} differ {kind}/{host}: {len(ns)}: {' '.join(ns[:12])}{' ...' if len(ns) > 12 else ''}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
