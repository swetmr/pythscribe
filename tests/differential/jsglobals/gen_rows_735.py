#!/usr/bin/env python3
"""#735 rows: a documented descriptor in a class body loads and behaves as in CPython, and its getter never runs at
class creation. Axes (the issue's): decorator (property, property with .setter/.deleter, functools.cached_property,
staticmethod, classmethod, plain method) x docstring (none, one line, multi-line) x getter body (reads instance
state, constant, falsy, raises, has a side effect) x inheritance (own, overridden in a subclass, inherited) x
container (plain class, @dataclass, exception class) x host (run, bundle, compile). One program per (decorator,
inheritance, container, host) holds its 15 cases, each in its own `try` and printing lines keyed by its label; a row
is one label, judged by its lines against CPython's (PYTHS_ORACLE_PYTHON). The hosts, runners and refusal keys are
gen_rows.py's.

Usage: gen_rows_735.py --bin LABEL=PATH[@FAULT] ... --out DIR [--jobs N]
"""
import argparse
import concurrent.futures as cf
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gen_rows as g  # noqa: E402

DECS = ["property", "property_setter_deleter", "cached_property", "staticmethod", "classmethod", "plain"]
DOCS = {"none": "", "one": '"""The x."""', "multi": '"""The x.\n\n    More text.\n    """'}
BODIES = ["instance", "constant", "falsy", "raises", "side_effect"]
INHERIT = ["own", "overridden", "inherited"]
CONTAINERS = ["plain", "dataclass", "exception"]


def getter(dec, doc, body, lab):
    recv = {"staticmethod": "", "classmethod": "cls"}.get(dec, "self")
    state = {"staticmethod": f"_st_{lab}[0]", "classmethod": "cls.__name__"}.get(dec, "self._v")
    expr = {"instance": f"return {state}", "constant": "return 't'", "falsy": "return 0",
            "raises": "raise KeyError('r')",
            "side_effect": f"_cnt_{lab}[0] += 1\n        return _cnt_{lab}[0]"}[body]
    deco = {"property": "@property", "property_setter_deleter": "@property",
            "cached_property": "@functools.cached_property", "staticmethod": "@staticmethod",
            "classmethod": "@classmethod", "plain": ""}[dec]
    s = (f"    {deco}\n" if deco else "") + f"    def x({recv}):\n"
    if DOCS[doc]:
        s += f"        {DOCS[doc]}\n"
    s += f"        {expr}\n"
    if dec == "property_setter_deleter":
        s += ("    @x.setter\n    def x(self, v):\n        \"\"\"Setter doc.\"\"\"\n        self._v = v\n"
              "    @x.deleter\n    def x(self):\n        \"\"\"Deleter doc.\"\"\"\n        self._v = None\n")
    return s


def case(dec, doc, body, inh, cont, lab):
    base = f"{lab}B"
    head = ""
    if cont == "dataclass":
        head = f"    @dataclass\n    class {base}:\n        _v: int = 3\n"
    elif cont == "exception":
        head = (f"    class {base}(Exception):\n        def __init__(self):\n            super().__init__('e')\n"
                f"            self._v = 3\n")
    else:
        head = f"    class {base}:\n        def __init__(self):\n            self._v = 3\n"
    def ind(t):
        return "\n".join(("    " + l) if l.strip() else l for l in t.splitlines()) + "\n"

    # own: the class itself; inherited: a subclass that adds nothing; overridden: a subclass that redefines it
    if inh == "own":
        cls = head.replace(f"class {base}", f"class {lab}", 1) + ind(getter(dec, doc, body, lab))
    else:
        cls = head + ind(getter(dec, doc, body, lab))
        cls += f"    class {lab}({base}):\n"
        cls += ind(getter(dec, doc, body, lab)) if inh == "overridden" else "        pass\n"
    call = "" if dec.startswith("property") or dec == "cached_property" else "()"
    out = (f"_cnt_{lab} = [0]\n_st_{lab} = [5]\ntry:\n{cls}"
           f"    print('{lab}', 'created', _cnt_{lab}[0], {lab}.x.__doc__ if hasattr({lab}, 'x') else '-')\n"
           f"    _o = {lab}()\n"
           f"    try:\n        print('{lab}', 'read', _o.x{call}, _cnt_{lab}[0])\n"
           f"    except Exception as _e:\n        print('{lab}', 'read-exc', type(_e).__name__, _e)\n")
    if dec in ("staticmethod", "classmethod"):
        out += (f"    try:\n        print('{lab}', 'cls', {lab}.x(), _o.x.__doc__)\n"
                f"    except Exception as _e:\n        print('{lab}', 'cls-exc', type(_e).__name__, _e)\n")
    if dec == "plain":
        out += f"    print('{lab}', 'bound', _o.x.__doc__, {lab}.x.__name__)\n"
    if dec == "property_setter_deleter":
        out += (f"    _o.x = 9\n    print('{lab}', 'set', _o._v)\n    del _o.x\n    print('{lab}', 'del', _o._v)\n")
    out += f"except Exception as _e:\n    print('{lab}', 'EXC', type(_e).__name__, _e)\n"
    return out


def program(dec, inh, cont, host):
    s = ""
    if cont == "dataclass":
        s += "from dataclasses import dataclass\n"
    if dec == "cached_property":
        s += "import functools\n"
    labels = []
    for doc in DOCS:
        for body in BODIES:
            lab = f"K_{doc}_{body}"
            labels.append((lab, doc, body))
            s += case(dec, doc, body, inh, cont, lab)
    return s, labels


def lines_of(out, lab):
    return [l for l in out.splitlines() if l.split(" ", 1)[0] == lab]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bin", action="append", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--jobs", type=int, default=4)
    a = ap.parse_args()
    bins = {}
    for b in a.bin:
        lab, rest = b.split("=", 1)
        path, _, fault = rest.partition("@")
        bins[lab] = (path, fault or None)
    labels = list(bins)
    root = Path(a.out).resolve()
    root.mkdir(parents=True, exist_ok=True)
    jobs = [(d, i, c, h) for d in DECS for i in INHERIT for c in CONTAINERS for h in g.HOSTS]

    def do(job):
        dec, inh, cont, host = job
        tag = f"{dec}-{inh}-{cont}-{host}"
        d = g.case_dir(root, tag)
        src, labs = program(dec, inh, cont, host)
        (d / "p.py").write_text(src)
        ref = g.oracle(d)
        res = {lab: g.run_host(p, f, host, d) for lab, (p, f) in bins.items()}
        rows = {}
        for lab, doc, body in labs:
            want = lines_of(ref["out"], lab)
            vs = {}
            for b in labels:
                r = res[b]
                if "refused" in r:
                    vs[b] = "refused:" + r["refused"]
                elif lines_of(r["out"], lab) == want and want:
                    vs[b] = "equal"
                else:
                    vs[b] = "differ"
            rows[(dec, doc, body, inh, cont, host)] = (vs, want, {b: lines_of(res[b]["out"], lab) or res[b] for b in labels})
        if all(v == "equal" for vs, _, _ in rows.values() for v in vs.values()):
            shutil.rmtree(d, ignore_errors=True)
        return rows

    rows = {}
    with cf.ThreadPoolExecutor(a.jobs) as ex:
        for r in ex.map(do, jobs):
            rows.update(r)
    with open(root / "rows.jsonl", "w") as f:
        for k, (vs, want, got) in sorted(rows.items()):
            f.write(json.dumps({"case": k, **vs, "cpython": want,
                                **{b + "_got": got[b] for b in labels if vs[b] != "equal"}}) + "\n")
    print(f"rows: {len(rows)} ({len(DECS)} decorators x {len(DOCS)} docstrings x {len(BODIES)} bodies x "
          f"{len(INHERIT)} inheritance x {len(CONTAINERS)} containers x {len(g.HOSTS)} hosts)")
    for b in labels:
        tally = {}
        for vs, _, _ in rows.values():
            tally[vs[b]] = tally.get(vs[b], 0) + 1
        print(f"  {b}: " + ", ".join(f"{k} {v}" for k, v in sorted(tally.items())))
    if len(labels) >= 2:
        a0, a1 = labels[0], labels[1]
        changed = sorted(k for k, (vs, _, _) in rows.items() if vs[a1] == "equal" and vs[a0] != "equal")
        fixed = [k for k, (vs, _, _) in rows.items() if vs[a1] != "equal" and vs[a0] == "equal"]
        print(f"  rows equal on {a1} that are not equal on {a0}: {len(changed)}")
        print(f"  rows not equal on {a1} that are equal on {a0}: {len(fixed)}")
        for k in changed[:20]:
            print("    changed:", k)
    for b in labels:
        by = {}
        for k, (vs, _, _) in rows.items():
            if vs[b] == "differ":
                by.setdefault((k[0], k[4], k[5]), []).append(k)
        for key, ks in sorted(by.items()):
            print(f"  {b} differ {key[0]}/{key[1]}/{key[2]}: {len(ks)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
