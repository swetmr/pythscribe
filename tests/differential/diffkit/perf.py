"""diffkit perf: THE perf statistic gate (W1 r4/r6, n569 r6: rounded comparisons, empty samples, hand classes).

  python3.14 tests/differential/diffkit perf SAMPLES.json

SAMPLES.json = `{"rows": [{"id": str, "ops": int >= 1, "main_ns": [number, ..], "head_ns": [number, ..]}, ..]}`:
per row, the per-sample wall time (ns) of `ops` operations on main and on head (interleaved sampling is the
measuring harness's job). Exactly those four keys: a `class` / `label` / `ceiling` key is REFUSED, because the class
is COMPUTED here, from main's measured median cost per operation, never assigned (n569 r6 classed 37 us operations
as MICRO, so a 1.15x slowdown passed):
  MICRO     main median / ops <  MICRO_BELOW_NS (1 us): ceiling 1.20 (the owner's MICRO_CEILING)
  WORKLOAD  otherwise:                                   ceiling 1.075
ratio = median(head_ns) / median(main_ns), compared with the ceiling UNROUNDED (1.07549 > 1.075 is RED; W1 r6 rounded
to 1.075 and passed). An empty sample list, a NaN / inf / non-positive / non-number sample, `ops` < 1, zero rows or a
duplicate id fail CLOSED (W1 r4: zero batches gave NaN percentages, which passed a one-sided `>` check).
`--advisory`: a row over its ceiling is still printed RED, and the exit status is 0. It relaxes that verdict only: every
fail-closed case above still raises."""
from __future__ import annotations

import json
import math
from pathlib import Path

import core as C

MICRO_BELOW_NS = 1000.0
CEILINGS = {"MICRO": 1.20, "WORKLOAD": 1.075}
ROW_KEYS = {"id", "ops", "main_ns", "head_ns"}


def _median(xs: list) -> float:
    s = sorted(xs)
    n = len(s)
    return float(s[n // 2]) if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2.0


def _sample(rid: str, name: str, xs) -> list[float]:
    if not isinstance(xs, list) or not xs:
        raise C.DiffkitError(f"perf row {rid}: {name} is EMPTY or not a list (an empty sample proves nothing)")
    for x in xs:
        if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) or x <= 0:
            raise C.DiffkitError(f"perf row {rid}: {name} holds {x!r} (every sample must be a finite positive number)")
    return [float(x) for x in xs]


def classify(main_ns: list[float], ops: int) -> str:
    """THE class: computed from main's measured median cost per operation."""
    return "MICRO" if _median(main_ns) / ops < MICRO_BELOW_NS else "WORKLOAD"


def evaluate(doc: dict) -> list[dict]:
    if not isinstance(doc, dict) or set(doc) != {"rows"} or not isinstance(doc["rows"], list):
        raise C.DiffkitError("perf: the samples document must be exactly {\"rows\": [...]}")
    if not doc["rows"]:
        raise C.DiffkitError("perf: ZERO rows (a statistic over nothing is RED)")
    out, seen = [], set()
    for r in doc["rows"]:
        if not isinstance(r, dict) or set(r) != ROW_KEYS:
            raise C.DiffkitError(f"perf: row {str(r)[:160]} must be exactly {sorted(ROW_KEYS)}: the class is computed, "
                                 f"never labelled")
        rid = r["id"]
        if rid in seen:
            raise C.DiffkitError(f"perf: duplicate row id {rid!r}")
        seen.add(rid)
        ops = r["ops"]
        if isinstance(ops, bool) or not isinstance(ops, int) or ops < 1:
            raise C.DiffkitError(f"perf row {rid}: ops={ops!r} must be an int >= 1")
        m, h = _sample(rid, "main_ns", r["main_ns"]), _sample(rid, "head_ns", r["head_ns"])
        cls = classify(m, ops)
        ratio = _median(h) / _median(m)
        if not math.isfinite(ratio):
            raise C.DiffkitError(f"perf row {rid}: a non-finite ratio {ratio!r}")
        ceiling = CEILINGS[cls]
        out.append({"id": rid, "class": cls, "main_per_op_ns": _median(m) / ops, "ratio": ratio,
                    "ceiling": ceiling, "verdict": "GREEN" if ratio <= ceiling else "RED"})
    return out


def main(args) -> int:
    res = evaluate(json.loads(Path(args.samples).read_text(encoding="utf-8")))
    for r in res:
        print(f"[diffkit perf] {r['verdict']:5s} {r['id']}: class {r['class']} (main {r['main_per_op_ns']!r} ns/op), "
              f"ratio {r['ratio']!r} vs ceiling {r['ceiling']!r}")
    bad = [r for r in res if r["verdict"] != "GREEN"]
    print(f"[diffkit perf] {len(res) - len(bad)}/{len(res)} rows within their computed class ceiling" + (" -- RED" if bad else ""))
    if bad and getattr(args, "advisory", False):
        print("[diffkit perf] ADVISORY: the RED rows above are recorded and do not stop this run (--advisory)")
        return 0
    return 1 if bad else 0
