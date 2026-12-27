#!/usr/bin/env python3
"""#730 round 3: code the emitter writes after a class (the class epilogue) reads no JavaScript global by a bare
name from a scope where a Python binding can have that name. One row per
  name     -- the 1308 names derived from a bundle (gen_rows.py's derivation, never a hand list);
  binding  -- how the scope around the class binds the name (BINDINGS below), or the class's own attribute /
              method of that name, or the documented class itself named so;
  member   -- the class's documented member (MEMBERS below);
  position -- where the class stands: function, nested function, method body, module level;
  host     -- run, bundle, compile (gen_rows.py's runners);
judged against CPython (PYTHS_ORACLE_PYTHON) by the row's own output line (`<i> <member> <repr>`). One program
per (binding, position, host) holds a batch of names, each (name, member) in its own scope; a batch whose FIRST
label (the judged binary) differs anywhere is re-run one name per program, so every row it reports wrong has its
own verdict on every label.

Usage: gen_rows_r3.py --bin LABEL=PATH[@FAULT] ... --out DIR [--batch N] [--jobs N] [--only a,b] [--limit N]
  [--names-from BUNDLE] [--positions p,q] [--bindings a,b] [--hosts h,k]
"""
import argparse
import concurrent.futures as cf
import json
import keyword
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import gen_rows as g  # noqa: E402

BINDINGS = ["param", "posonly", "kwonly", "star_args", "star_kwargs", "local", "nested_def", "nested_class", "for",
            "with", "except", "walrus", "comprehension", "import_as", "global", "nonlocal", "class_attr",
            "class_method", "class_named"]
MEMBERS = ["pg", "psd", "sm", "cm", "pm", "nc"]
POSITIONS = ["function", "nested", "method", "module"]
PARAM_KINDS = {"param": ("{n}", "{v}"), "posonly": ("{n}, /", "{v}"), "kwonly": ("*, {n}", "{n}={v}"),
               "star_args": ("*{n}", ""), "star_kwargs": ("**{n}", "")}
# the decorators the class body uses: a binding of one changes the decorator in CPython (and a decorator used as a
# value is the keyed refusal `LINC:B:builtins.staticmethod#value`), so a decorator name is generated only with the
# bindings that leave the class's scope alone
DECORATORS = {"property", "staticmethod", "classmethod"}
SCOPE_NEUTRAL = {"comprehension"}

PRELUDE = (
    "_P730 = print\n_R730 = repr\n_T730 = type\n_E730 = Exception\n"
    "def _V730(n):\n    return None\n"
    "class _CM730:\n    def __init__(self, v):\n        self.v = v\n    def __enter__(self):\n        return self.v\n"
    "    def __exit__(self, *a):\n        return False\n"
)


def applicable(binding, position, name):
    if position == "module" and (binding in PARAM_KINDS or binding in ("global", "nonlocal")):
        return False
    if name in DECORATORS and binding not in SCOPE_NEUTRAL:
        return False
    # `nonlocal __x` in a method: CPython mangles it to `_H__x`, which the enclosing function does not bind (a
    # SyntaxError of the whole program in CPython)
    if position == "method" and binding == "nonlocal" and name.startswith("__") and not name.endswith("__"):
        return False
    return True


def ind(text, k=1):
    return "".join(("    " * k + l) if l.strip() else l for l in text.splitlines(True))


def cls_text(member, k, binding, n):
    body = ""
    if binding == "class_attr":
        body += f"{n} = 1\n"
    if binding == "class_method":
        body += f"def {n}(self):\n    return 1\n"
    if member == "pg":
        body += "@property\ndef pg(self):\n    \"\"\"Dpg.\"\"\"\n    return 1\n"
    elif member == "psd":
        # (`_v` a class attribute, not set in `__init__`: the `__init__` metadata guard reads `Object.hasOwn` by
        # name, a base site listed as found, not fixed)
        body += ("_v = 2\n"
                 "@property\ndef psd(self):\n    \"\"\"Dpsd.\"\"\"\n    return self._v\n"
                 "@psd.setter\ndef psd(self, v):\n    \"\"\"Ss.\"\"\"\n    self._v = v\n"
                 "@psd.deleter\ndef psd(self):\n    \"\"\"Sd.\"\"\"\n    self._v = 0\n")
    elif member == "sm":
        body += "@staticmethod\ndef sm(a):\n    \"\"\"Dsm.\"\"\"\n    return a\n"
    elif member == "cm":
        body += "@classmethod\ndef cm(c, a):\n    \"\"\"Dcm.\"\"\"\n    return a\n"
    elif member == "pm":
        body += "def pm(self):\n    \"\"\"Dpm.\n\n    More.\n    \"\"\"\n    return 5\n"
    else:
        body += "class nc:\n    \"\"\"Dnc.\"\"\"\n    v = 6\n"
    return f"class {k}:\n" + ind(body)


def use_expr(member, k):
    return {"pg": f"({k}.pg.__doc__, {k}().pg)",
            "psd": f"({k}.psd.__doc__, _o.psd, _set(), _o._v)",
            "sm": f"({k}.sm.__doc__, {k}.sm(3), {k}().sm(4))",
            "cm": f"({k}.cm.__doc__, {k}.cm(3), {k}().cm.__doc__)",
            "pm": f"({k}.pm.__doc__, {k}().pm(), {k}().pm.__doc__)",
            "nc": f"({k}.nc.__doc__, {k}.nc.v)"}[member]


def readback(binding, n, host):
    # (`is` is not used: its lowering reads the JS global `Object` by name, a base site of the same mechanism listed
    # as found, not fixed; the rows here judge the class epilogue)
    return {"nested_def": f"{n}()", "nested_class": f"{n}.__name__", "except": f"_T730({n}).__name__",
            "import_as": f"{n}.floor(2.5)", "class_attr": "0", "class_method": "0", "class_named": "0",
            "comprehension": "0"}.get(binding, f"_R730({n})")


def block(binding, member, position, n, i, host):
    """(definition text at module level, the statements that print the row's line)"""
    tag = f"{i}_{member}"
    k = n if binding == "class_named" else f"_K{tag}"
    v = f"_V730('{n}')"
    # the statements of the scope that holds the class (binding, class, uses); the result lands in `_r`
    pre, wrap = "", None
    if binding == "local":
        pre = f"{n} = {v}\n"
    elif binding == "nested_def":
        pre = f"def {n}():\n    return 'd'\n"
    elif binding == "nested_class":
        pre = f"class {n}:\n    pass\n"
    elif binding == "for":
        wrap = f"for {n} in [{v}]:\n"
    elif binding == "with":
        wrap = f"with _CM730({v}) as {n}:\n"
    elif binding == "except":
        # (`raise ValueError(...)` by its own name: a call of an alias of a builtin class is `new`-less, a base
        # behaviour found in round 2)
        wrap = f"try:\n    raise ValueError('e')\nexcept ValueError as {n}:\n"
    elif binding == "walrus":
        pre = f"_w = ({n} := {v})\n"
    elif binding == "comprehension":
        pre = f"_c = [{n} for {n} in [{v}]]\n"
    elif binding == "import_as":
        pre = f"import {'helper730' if host == 'bundle' else 'math'} as {n}\n"
    elif binding == "global":
        pre = f"global {n}\n{n} = {v}\n"
    elif binding == "nonlocal":
        pre = f"nonlocal {n}\n{n} = {v}\n"
    psd_set = ""
    if member == "psd":
        psd_set = f"_o = {k}()\n_o.psd = 9\ndef _set():\n    del _o.psd\n    return 'del'\n"
    rb = readback(binding, n, host)
    uses = (f"try:\n" + ind(psd_set + f"_r = ({use_expr(member, k)}, {rb})\n")
            + f"except _E730 as _e:\n    _r = ('EXC', _T730(_e).__name__)\n")
    core = cls_text(member, k, binding, n) + uses
    if wrap:
        core = wrap + ind(core)
    scope = pre + core
    out = f"_P730({i}, '{member}', _R730(_r))\n"
    if position == "module":
        # the class at module level, after the module-level binding
        return scope + out
    sig, args = "", ""
    if binding in PARAM_KINDS:
        s, a = PARAM_KINDS[binding]
        sig, args = s.format(n=n), a.format(n=n, v=v)
    fn = f"_F{tag}"
    if position == "function":
        construct = f"def {fn}({sig}):\n" + ind(scope + "return _r\n")
        call = f"{fn}({args})"
    elif position == "nested":
        construct = (f"def _O{tag}():\n" + ind(f"def {fn}({sig}):\n" + ind(scope + "return _r\n")
                                                + f"return {fn}({args})\n"))
        call = f"_O{tag}()"
    else:  # method body
        msig = "_s730" + (", " + sig if sig else "")
        construct = f"class _H{tag}:\n" + ind(f"def m({msig}):\n" + ind(scope + "return _r\n"))
        call = f"_H{tag}().m({args})"
    if binding == "nonlocal":
        construct = f"def _W{tag}():\n" + ind(f"{n} = {v}\n" + construct + f"return {call}\n")
        call = f"_W{tag}()"
    return (construct + f"try:\n    _r = {call}\nexcept _E730 as _e:\n    _r = ('EXC', _T730(_e).__name__)\n" + out)


def program(binding, position, host, names):
    parts = [PRELUDE]
    keys = []
    for i, n in names:
        for m in MEMBERS:
            parts.append(block(binding, m, position, n, i, host))
            keys.append((i, m))
    return "".join(parts), keys


def line_of(out, i, m):
    want = f"{i} {m} "
    return [l for l in out.splitlines() if l.startswith(want)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bin", action="append", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--batch", type=int, default=60)
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--only", default="")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--names-from")
    ap.add_argument("--positions", default=",".join(POSITIONS))
    ap.add_argument("--bindings", default=",".join(BINDINGS))
    ap.add_argument("--hosts", default=",".join(g.HOSTS))
    a = ap.parse_args()
    bins = {}
    for b in a.bin:
        lab, rest = b.split("=", 1)
        path, _, fault = rest.partition("@")
        bins[lab] = (path, fault or None)
    labels = list(bins)
    root = Path(a.out).resolve()
    root.mkdir(parents=True, exist_ok=True)

    # the name axis: gen_rows.py's derivation from a bundle
    if a.names_from:
        bundle = Path(a.names_from)
    else:
        d = g.case_dir(root, "names")
        (d / "p.py").write_text(g.program("variable", ["x"], "bundle"))
        rc, _, err = g.run([bins[labels[0]][0], "bundle", "p.py", "-o", "p.bundle.mjs"], d)
        assert rc == 0, err
        bundle = d / "p.bundle.mjs"
    r = subprocess.run(["node", "--expose-internals", str(HERE / "derive_names.cjs"), str(bundle)],
                       capture_output=True, text=True, check=True)
    derived = json.loads(r.stdout)

    def spellable(n):
        return n.isidentifier() and n.isascii() and not keyword.iskeyword(n)

    globals_ = [n for n in derived["globals"] if spellable(n)]
    top = [n for n in derived["toplevel"] if spellable(n) and n not in globals_]
    names = globals_ + sorted(top)
    print(f"names: {len(globals_)} + {len(top)} = {len(names)} (derived from the bundle)")
    if a.limit:
        names = names[: a.limit]
    if a.only:
        keep = set(a.only.split(","))
        names = [n for n in names if n in keep]
    indexed = list(enumerate(names))

    combos = [(b, p, h) for b in a.bindings.split(",") for p in a.positions.split(",") for h in a.hosts.split(",")]
    jobs = []
    for b, p, h in combos:
        ns = [(i, n) for i, n in indexed if applicable(b, p, n)]
        for k in range(0, len(ns), a.batch):
            jobs.append((b, p, h, ns[k:k + a.batch], f"{b}-{p}-{h}-{k}"))

    def judge(b, p, h, ns, tag):
        d = g.case_dir(root, tag)
        src, keys = program(b, p, h, ns)
        (d / "p.py").write_text(src)
        ref = g.oracle(d)
        res = {lab: g.run_host(path, f, h, d) for lab, (path, f) in bins.items()}
        rows = {}
        for i, m in keys:
            want = line_of(ref["out"], i, m)
            vs, got = {}, {}
            for lab in labels:
                o = res[lab]
                if "refused" in o:
                    vs[lab] = "refused:" + o["refused"]
                    got[lab] = o["refused"]
                else:
                    gl = line_of(o["out"], i, m)
                    vs[lab] = "equal" if (gl == want and len(want) == 1) else "differ"
                    got[lab] = gl or (o["exc"] or f"rc={o['rc']}")
            rows[(names[i], i, b, m, p, h)] = (vs, want, got)
        whole_ok = all(res[labels[0]].get(x) == ref.get(x) for x in ("rc", "exc"))
        return rows, whole_ok, d

    def do(job):
        b, p, h, ns, tag = job
        rows, ok, d = judge(b, p, h, ns, tag)
        first_bad = (not ok) or any(vs[labels[0]] != "equal" for vs, _, _ in rows.values())
        if not first_bad or len(ns) == 1:
            if all(v == "equal" for vs, _, _ in rows.values() for v in vs.values()):
                shutil.rmtree(d, ignore_errors=True)
            return rows
        shutil.rmtree(d, ignore_errors=True)
        out = {}
        for j, (i, n) in enumerate(ns):
            r1, _, d1 = judge(b, p, h, [(i, n)], f"{tag}-{j}")
            out.update(r1)
            if all(v == "equal" for vs, _, _ in r1.values() for v in vs.values()):
                shutil.rmtree(d1, ignore_errors=True)
        return out

    rows = {}
    with cf.ThreadPoolExecutor(a.jobs) as ex:
        for r in ex.map(do, jobs):
            rows.update(r)

    with open(root / "rows.jsonl", "w") as f:
        for key, (vs, want, got) in sorted(rows.items(), key=lambda kv: kv[0][1:]):
            f.write(json.dumps({"row": key, **vs, "cpython": want,
                                **{lab + "_got": got[lab] for lab in labels if vs[lab] != "equal"}}) + "\n")
    print(f"rows: {len(rows)} ({len(names)} names x {len(a.bindings.split(','))} bindings x {len(MEMBERS)} members x "
          f"{len(a.positions.split(','))} positions x {len(a.hosts.split(','))} hosts, inapplicable cells left out)")
    for lab in labels:
        tally = {}
        for vs, _, _ in rows.values():
            tally[vs[lab]] = tally.get(vs[lab], 0) + 1
        print(f"  {lab}: " + ", ".join(f"{k} {v}" for k, v in sorted(tally.items())))
    if len(labels) >= 2:
        a0, a1 = labels[0], labels[1]
        changed = sorted(k for k, (vs, _, _) in rows.items() if vs[a1] == "equal" and vs[a0] != "equal")
        fixed = [k for k, (vs, _, _) in rows.items() if vs[a1] != "equal" and vs[a0] == "equal"]
        print(f"  rows equal on {a1} that are not equal on {a0}: {len(changed)}")
        print(f"  rows not equal on {a1} that are equal on {a0}: {len(fixed)}")
        for k in changed[:30]:
            print("    changed:", k)
    for lab in labels:
        by = {}
        for k, (vs, _, _) in rows.items():
            if vs[lab] != "equal":
                by.setdefault((k[2], k[3], k[4], k[5]), []).append(k[0])
        for key, ns in sorted(by.items()):
            print(f"  {lab} not equal {'/'.join(key)}: {len(ns)}: {' '.join(ns[:10])}{' ...' if len(ns) > 10 else ''}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
