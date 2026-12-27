"""#625: a WASM kernel's heap allocations, through the shipped lanes, against CPython 3.14.7.

The emitted bump allocator (`__alloc`) either hands back memory disjoint from every live allocation or fails with
CPython's `MemoryError()` before a byte is written; it never wraps its 32-bit pointer and never trusts a refused
`memory.grow`. The rows cross:

  allocation shapes   a list repeat of each element width the kernel lays out (int / float: 8 bytes, bool: 4),
                      one list over the limit, a later list over the limit after a live one, temporaries that add
                      up past the limit inside ONE call while CPython frees them
  sizes               well under, just under, and over the `@wasm` sandbox's default 256 MiB memory cap
  access paths        a direct call; the SAME instance called again after a failure
  lanes               `wasm` (pip, `@wasm(fallback="raise")`: the kernel runs compiled under the default sandbox,
                      so a request past the cap is a refused `memory.grow`), `compile` (node: the glue's exact twin
                      re-runs a call whose kernel ran out), `run` (the inline JS runtime)

Every row is a value in CPython. On the `wasm` lane a request past the sandbox cap is CPython's `MemoryError()` (empty
message): the documented loud refusal of a size the sandbox cannot hold (pinned, with the reason, in
`heap_exhaustion_625.pins.json`). The 4 GiB pointer wrap itself needs more than the toolkit's 1 GiB per-program cap; its
rows run in `tests/differential/heap_exhaustion/gen_heap_625.mjs` (the allocator at the 2**32 edge, where V8 commits
lazily) and in the heavy witness (`tests/differential/heap_exhaustion/witness_625.py`).

  python3.14 tests/differential/diffkit run --gen tests/differential/generators/heap_exhaustion_625.py
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import diffkit  # noqa: E402

PINS = HERE / "heap_exhaustion_625.pins.json"

SETUP = '''
def rep_int(n: int) -> int:
    xs = [7] * n
    return len(xs) + xs[0] + xs[n - 1]

def rep_float(n: int) -> float:
    xs = [1.5] * n
    return xs[0] + xs[n - 1] + len(xs)

def rep_bool(n: int) -> int:
    xs = [True] * n
    return len(xs) + xs[n - 1]

def two_lists(n: int, m: int) -> int:
    xs = [1] * n
    ys = [2] * m
    return len(xs) + len(ys) + xs[n - 1] + ys[m - 1]

def temps(n: int, k: int) -> int:
    xs = [7] * n
    i = 0
    t = 0
    while i < k:
        ys = [i] * n
        t += ys[n - 1]
        i += 1
    return t + xs[0] + xs[n - 1] + len(xs)
'''

KERNELS = ("rep_int", "rep_float", "rep_bool", "two_lists", "temps")

MIB = 1 << 20
# element counts per element width around the 256 MiB default sandbox cap (the module's own data sits below the heap)
SIZES_8 = [1, 1000, (64 * MIB) // 8, (255 * MIB) // 8, (256 * MIB) // 8, (300 * MIB) // 8]
SIZES_4 = [1, 1000, (64 * MIB) // 4, (255 * MIB) // 4, (256 * MIB) // 4, (300 * MIB) // 4]


def exprs():
    out = []
    for n in SIZES_8:
        out += [f"rep_int({n})", f"rep_float({n})"]
    for n in SIZES_4:
        out.append(f"rep_bool({n})")
    # a live list, then a second one that passes the cap (the first must not be overwritten)
    for n, m in [(1000, 1000), (16 * MIB, 16 * MIB), (16 * MIB, (240 * MIB) // 8), (100 * MIB // 8, 200 * MIB // 8)]:
        out.append(f"two_lists({n}, {m})")
    # temporaries: CPython frees each `ys`; the kernel's bump allocator keeps them all until the call returns
    for n, k in [(1000, 3), (4 * MIB, 3), (4 * MIB, 7), (4 * MIB, 9)]:
        out.append(f"temps({n}, {k})")
    # the same instance after every failure above: exact again
    out += ["rep_int(1000)", "two_lists(3, 4)", "temps(10, 2)"]
    return out


def small(e: str) -> bool:
    """A row the inline `run` lane can hold under the toolkit's 1 GiB per-program cap (its lists are JS arrays)."""
    import re
    return all(int(n) <= 1000 for n in re.findall(r"\d+", e))


def cases():
    pins = json.loads(PINS.read_text(encoding="utf-8")) if PINS.is_file() else {}
    for i, e in enumerate(exprs()):
        cid = f"H625.{i:03d}"
        # the big rows run on the lanes whose kernels are WASM (pip, the glue); the inline JS runtime's lists are
        # untouched by the allocator and would pass the per-program cap, so it runs the small rows
        if small(e):
            yield diffkit.case(cid, e, setup=SETUP, lanes=("compile", "run", "wasm"), group="H625s", label=e,
                               wasm=KERNELS, pins=pins.get(cid, {}))
        else:
            yield diffkit.case(cid, e, setup=SETUP, lanes=("compile", "wasm"), group="H625", label=e,
                               wasm=KERNELS, pins=pins.get(cid, {}))
