"""A.7a B1 bench: the `@wasm` wrapper's per-call cost, isolated, interleaved A/B against a baseline ref.

Usage:  python tests/pythscribe/operability/bench_a7a_b1_wrapper.py [--base 98df95a7] [--rounds 9] [--calls 50000]

Two wrappers per variant, both with the kernel work removed from the measurement as far as possible:
  * python-fallback: `@wasm(mode="fallback")` -> wrapper -> run_python -> the (tiny) Python body;
  * wasm-lane floor: the same kernel with `binding.server` replaced by a stub whose `.call` returns at once,
    so what is timed is the wrapper + marshalling + record bookkeeping, not wasmtime.
The baseline variant is the base ref's `pythscribe/decorators.py`, loaded from `git show` into a temporary
module inside the `pythscribe` package (relative imports resolve), deleted afterwards. Rounds interleave the
variants in alternating order; the statistic is the median over rounds of the per-call microseconds.
Also printed: Python-level calls per kernel call (sys.setprofile), the count-not-time view (T8).
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from statistics import median

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))  # THIS checkout's pythscribe, never an editable install elsewhere
KERNEL = '''from pythscribe import wasm


@wasm(mode="fallback")
def price_cents(base: int, qty: int, discount_pct: int) -> int:
    gross = base * qty
    return gross - (gross * discount_pct) // 100
'''


class _Res:
    __slots__ = ("value",)

    def __init__(self, v):
        self.value = v


class StubServer:
    wasm_sha256 = "ab" * 32

    def call(self, name, types, pos, read_back=None, return_type=None, fuel=None, frozen=None):  # #493a M2 `frozen`; spine 2.7a: read_back=None
        return _Res(0)


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def build_variants(base: str, tmp: Path) -> dict:
    src = subprocess.run(["git", "show", f"{base}:pythscribe/decorators.py"], cwd=REPO, capture_output=True,
                         text=True, check=True).stdout
    import pythscribe
    assert Path(pythscribe.__file__).resolve().parent == REPO / "pythscribe", pythscribe.__file__
    base_mod_path = Path(pythscribe.__file__).parent / "_a7a_bench_base_decorators.py"
    base_mod_path.write_text(src, encoding="utf-8")
    try:
        _load("pythscribe._a7a_bench_base_decorators", base_mod_path)
    finally:
        base_mod_path.unlink()  # loaded; never left in the package
    out = {}
    import pythscribe.decorators as hd
    head_wasm = hd.wasm
    for tag, w in (("base", sys.modules["pythscribe._a7a_bench_base_decorators"].wasm), ("head", head_wasm)):
        pythscribe.wasm = hd.wasm = w  # the static check: `@wasm` must resolve to decorators.wasm
        kp = tmp / f"a7a_bench_k_{tag}.py"
        kp.write_text(KERNEL, encoding="utf-8")
        km = _load(f"a7a_bench_k_{tag}", kp)
        fb = km.price_cents
        fb(1, 2, 3)  # first call: the once-only paths (jit attempt, fallback note) are out of the timing
        # the wasm-lane floor: a second module so the fallback kernel keeps its own binding
        kp2 = tmp / f"a7a_bench_ks_{tag}.py"
        kp2.write_text(KERNEL, encoding="utf-8")
        sv = _load(f"a7a_bench_ks_{tag}", kp2).price_cents
        b = sv.__pythscribe__
        b._jit_attempted = True
        b.server, b.mode = StubServer(), "server"
        sv(1, 2, 3)
        out[(tag, "fallback")] = fb
        assert (b.__class__.__module__ == "pythscribe.decorators") == (tag == "head"), (tag, b.__class__.__module__)
        out[(tag, "wasm-floor")] = sv
    pythscribe.wasm = hd.wasm = head_wasm
    return out


def per_call_us(fn, n: int) -> float:
    t0 = time.perf_counter()
    for _ in range(n):
        fn(1250, 3, 10)
    return (time.perf_counter() - t0) / n * 1e6


def py_calls_per_call(fn, n: int = 2000) -> float:
    cnt = [0]

    def prof(frame, event, arg):
        if event == "call":
            cnt[0] += 1
    sys.setprofile(prof)
    try:
        for _ in range(n):
            fn(1250, 3, 10)
    finally:
        sys.setprofile(None)
    return cnt[0] / n


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="98df95a7")
    ap.add_argument("--rounds", type=int, default=9)
    ap.add_argument("--calls", type=int, default=50000)
    ap.add_argument("--json", type=Path, default=None)
    a = ap.parse_args(argv)
    os.environ.setdefault("PYTHSCRIBE_NO_JIT", "1")
    with tempfile.TemporaryDirectory(prefix="a7a-b1-") as td:
        sys.path.insert(0, td)
        v = build_variants(a.base, Path(td))
        samples = {k: [] for k in v}
        ratios = {"fallback": [], "wasm-floor": []}
        chunk = max(1, a.calls // 10)
        for r in range(a.rounds):
            for lane in ("fallback", "wasm-floor"):
                tb = th = 0.0
                for c in range(10):  # fine-grained ABAB interleave inside the round: drift hits both variants
                    pair = (("base", lane), ("head", lane)) if (r + c) % 2 == 0 else (("head", lane), ("base", lane))
                    for k in pair:
                        us = per_call_us(v[k], chunk)
                        if k[0] == "base":
                            tb += us
                        else:
                            th += us
                samples[("base", lane)].append(tb / 10)
                samples[("head", lane)].append(th / 10)
                ratios[lane].append(th / tb)
        res = {"base": a.base, "head": subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True,
                                                         text=True).stdout.strip(),
               "worktree_dirty": bool(subprocess.run(["git", "status", "--porcelain", "pythscribe/decorators.py"], cwd=REPO,
                                                     capture_output=True, text=True).stdout.strip()),
               "python": sys.version.split()[0], "rounds": a.rounds, "calls": a.calls, "lanes": {}}
        for lane in ("fallback", "wasm-floor"):
            sb, sh = samples[("base", lane)], samples[("head", lane)]
            res["lanes"][lane] = {"base_us_median": round(median(sb), 3), "head_us_median": round(median(sh), 3),
                                  "base_us_min": round(min(sb), 3), "head_us_min": round(min(sh), 3),
                                  "ratio_median_of_paired_rounds": round(median(ratios[lane]), 3),
                                  "ratio_of_mins": round(min(sh) / min(sb), 3),
                                  "paired_round_ratios": [round(x, 3) for x in ratios[lane]],
                                  "base_py_calls_per_call": py_calls_per_call(v[("base", lane)]),
                                  "head_py_calls_per_call": py_calls_per_call(v[("head", lane)])}
        print(json.dumps(res, indent=2))
        if a.json:
            a.json.write_text(json.dumps(res, indent=2) + "\n", encoding="utf-8")
        sys.modules.pop("pythscribe._a7a_bench_base_decorators", None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
