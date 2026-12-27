"""609c perf gate driver (spec 15-10-26-lib-builtin-subclass V8, the per-refactor merge gate).

Cells: len / index / append / iteration / `in` / `==` / `+` / method calls on PLAIN list, dict, str,
int, float values, each in a function whose parameters are UNANNOTATED (the runtime protocol path
every value takes) and, for the annotated twins (`t_*`), the static lowering the lowering table keys
on the build fact.

Two states, both compiled by the candidate, both timed against main's no-subclass build:
  plain    the program defines NO builtin subclass (I6: byte-identical emission, today's paths);
  loaded   the SAME cells in a program that ALSO defines and uses list/dict/str/int subclasses
           (the build facts are true, the runtime holds subclass instances): the gate's
           "subclass-loaded plain cells <= ~1.2x main". The annotated `t_*` cells there take the
           dispatching form (pyLen instead of .length): ADVISORY, the absolute cost is reported.

main / cand / main2 are run INTERLEAVED for --rounds rounds; the A/A ratio main2/main is the noise
band. A non-advisory cell is RED when ratio > 1.2 + |aa - 1|.

  python benchmarks/609c_subclass/run.py --main-bin <pyths @ main> --main-runtime <main runtime/src> \
      [--cand-bin target/release/pyths] [--cand-runtime runtime/src] [--rounds 5] [--state plain|loaded|aa]
"""
import argparse
import json
import os
import pathlib
import re
import statistics
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[1]
THRESHOLD = 1.2
N = 200000

CELLS = [
    # (name, params, body expression accumulated into s, setup args)
    ("len_list", "xs", "len(xs)", "[1, 2, 3, 4, 5]"),
    ("index_list", "xs", "xs[2]", "[1, 2, 3, 4, 5]"),
    ("append_list", "xs", "xs.append(1) or xs.pop()", "[1, 2, 3, 4, 5]"),
    ("iter_list", "xs", "sum([e for e in xs])", "[1, 2, 3, 4, 5]"),
    ("in_list", "xs", "4 in xs", "[1, 2, 3, 4, 5]"),
    ("eq_list", "xs", "xs == xs", "[1, 2, 3, 4, 5]"),
    ("add_list", "xs", "len(xs + xs)", "[1, 2, 3, 4, 5]"),
    ("len_dict", "d", "len(d)", "{'a': 1, 'b': 2}"),
    ("get_dict", "d", "d.get('a')", "{'a': 1, 'b': 2}"),
    ("index_dict", "d", "d['b']", "{'a': 1, 'b': 2}"),
    ("in_dict", "d", "'b' in d", "{'a': 1, 'b': 2}"),
    ("iter_dict", "d", "len([k for k in d])", "{'a': 1, 'b': 2}"),
    ("len_str", "s1", "len(s1)", "'hello world'"),
    ("index_str", "s1", "s1[3]", "'hello world'"),
    ("eq_str", "s1", "s1 == 'hello world'", "'hello world'"),
    ("add_str", "s1", "len(s1 + s1)", "'hello world'"),
    ("in_str", "s1", "'wor' in s1", "'hello world'"),
    ("upper_str", "s1", "s1.upper()", "'hello world'"),
    ("add_int", "n", "n + 1", "7"),
    ("eq_int", "n", "n == 7", "7"),
    ("lt_int", "n", "n < 9", "7"),
    ("mul_int", "n", "n * 3", "7"),
    ("add_float", "f", "f + 1.5", "2.5"),
    ("bool_list", "xs", "1 if xs else 0", "[1, 2, 3, 4, 5]"),
    ("hash_str", "s1", "{s1: 1}[s1]", "'hello world'"),
]
ANN = {"xs": "list", "d": "dict", "s1": "str", "n": "int", "f": "float"}

def subclass_defs(bases: list[str]) -> str:
    """The loaded state: one subclass per base, instantiated and used once (the build facts for
    those bases are true; the runtime holds subclass instances)."""
    out, uses = [], []
    for i, b in enumerate(bases):
        out.append(f"class _Sub{i}({b}):\n    pass\n")
        arg = {"list": "[1]", "tuple": "(1,)", "dict": "{'a': 1}", "set": "{1}", "str": "'x'", "int": "3",
               "float": "2.5", "bytes": "b'x'"}.get(b, "")
        uses.append(f"_Sub{i}({arg})")
    out.append("_held = [" + ", ".join(uses) + "]\n_sink = len(_held)\n")
    return "\n".join(out)


SUB_BASES = ["list", "dict", "str", "int"]


def program(loaded: bool, annotated: bool) -> str:
    out = [f"N = {N}"]
    if loaded:
        out.append(subclass_defs(SUB_BASES))
    for name, p, body, arg in CELLS:
        sig = f"{p}: {ANN[p]}" if annotated else p
        out.append(f"def c_{name}({sig}):\n    s = 0\n    for _ in range(N):\n        s += 1 if ({body}) else 0\n    return s\n")
    out.append("def _time(f, a):\n    f(a)\n    t0 = performance.now()\n    f(a)\n    return performance.now() - t0\n")
    pre = "t_" if annotated else ""
    for name, p, body, arg in CELLS:
        out.append(f"print('CELL {pre}{name}', round(_time(c_{name}, {arg}), 3))")
    return "\n".join(out) + "\n"


def build(pyths, runtime, work, tag, src_text):
    d = pathlib.Path(work) / tag
    d.mkdir(parents=True, exist_ok=True)
    src = d / "bench.ps"
    src.write_text(src_text, encoding="utf-8", newline="\n")
    out = d / "bench.mjs"
    r = subprocess.run([str(pathlib.Path(pyths).resolve()), "compile", str(src), "--target", "js", "-o", str(out), "--no-dts"],
                       capture_output=True, text=True, env=dict(os.environ, PYTHS_NO_CACHE="1"), timeout=60)
    if r.returncode != 0:
        sys.exit(f"{tag}: compile failed\n{r.stdout}\n{r.stderr}")
    base = pathlib.Path(runtime).resolve().as_uri()
    js = out.read_text(encoding="utf-8")
    js = js.replace('from "pyths-runtime"', f'from "{base}/index.js"')
    js = re.sub(r'from "pyths-runtime/([^"]+)"', lambda m: f'from "{base}/{m.group(1)}.js"', js)
    out.write_text(js, encoding="utf-8", newline="\n")
    return out


def run_once(mjs):
    r = subprocess.run(["node", str(mjs)], capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        sys.exit(f"run failed: {mjs}\n{r.stderr[-2000:]}")
    cells = {}
    for line in r.stdout.splitlines():
        if line.startswith("CELL "):
            _, name, ms = line.split()
            cells[name] = float(ms)
    return cells


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--main-bin", required=True)
    ap.add_argument("--main-runtime", required=True)
    ap.add_argument("--cand-bin", default=str(REPO / "target" / "release" / ("pyths.exe" if os.name == "nt" else "pyths")))
    ap.add_argument("--cand-runtime", default=str(REPO / "runtime" / "src"))
    ap.add_argument("--rounds", type=int, default=5)
    ap.add_argument("--state", choices=["plain", "loaded", "aa"], default="plain")
    ap.add_argument("--out", default=None)
    ap.add_argument("--subclasses", default=",".join(SUB_BASES),
                    help="the bases the loaded state subclasses (comma list)")
    a = ap.parse_args()
    SUB_BASES[:] = [b for b in a.subclasses.split(",") if b]
    scratch = REPO / ".s609"
    with tempfile.TemporaryDirectory(dir=str(scratch) if scratch.is_dir() else None) as work:
        mains = [build(a.main_bin, a.main_runtime, work, f"main_{an}", program(False, an)) for an in (False, True)]
        if a.state == "aa":
            cands = [build(a.main_bin, a.main_runtime, work, f"cand_{an}", program(False, an)) for an in (False, True)]
        else:
            loaded = a.state == "loaded"
            cands = [build(a.cand_bin, a.cand_runtime, work, f"cand_{an}", program(loaded, an)) for an in (False, True)]
        runs = {"main": [], "cand": [], "main2": []}
        for i in range(a.rounds):
            order = [("main", mains), ("cand", cands), ("main2", mains)]
            order = order[i % 3:] + order[:i % 3]
            for tag, ms in order:
                merged = {}
                for mjs in ms:
                    merged.update(run_once(mjs))
                runs[tag].append(merged)
    res, red = {}, []
    for name in runs["main"][0]:
        mm = statistics.median(r[name] for r in runs["main"])
        cc = statistics.median(r[name] for r in runs["cand"])
        m2 = statistics.median(r[name] for r in runs["main2"])
        ratio, aa = cc / mm, m2 / mm
        advisory = a.state == "loaded" and name.startswith("t_")
        flag = "advisory" if advisory else ("RED" if ratio > THRESHOLD + abs(aa - 1) else "ok")
        if flag == "RED":
            red.append(name)
        res[name] = {"main_ms": round(mm, 3), "cand_ms": round(cc, 3), "ratio": round(ratio, 3), "aa": round(aa, 3), "flag": flag}
        print(f"{name:18s} main {mm:8.2f} ms  cand {cc:8.2f} ms  ratio {ratio:5.2f}  A/A {aa:5.2f}  {flag}")
    worst = max((v["ratio"], k) for k, v in res.items() if v["flag"] != "advisory")
    print(f"worst non-advisory cell: {worst[1]} {worst[0]:.2f}")
    if a.out:
        pathlib.Path(a.out).write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8", newline="\n")
    if red:
        print("RED cells:", ", ".join(red))
        sys.exit(1)
    print(f"609c perf gate ({a.state}): GREEN")


if __name__ == "__main__":
    main()
