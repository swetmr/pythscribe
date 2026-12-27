# V5: accepted-inherent cells and the residual list (#490s, 2026-10-09)

Measured with `run_p10.py`, the p10 harness. It runs four independent module instances in one node
process: two main instances and two candidate instances, each with its own runtime copy, so each has its
own type feedback and its own JIT decisions. Block times are interleaved, 101 rounds of 2000 calls, and
the statistic is the 10th percentile.

The A/A band is computed per cell as the larger of the main_b/main_a and cand_b/cand_a spreads. Across
cells its median is ±0.013 and its maximum ±0.32 (str.casefold), so the band captures JIT-decision luck.
Main is 98df95a7.

Result files:
- `RESULTS_p10x4_b759f5eb.txt`: before this pass.
- `RESULTS_p10x4_pass2.txt`: after this pass.
- `RESULTS_p10_pass2*.txt`: single-instance runs, including the measured-and-rejected member-first variant.

## Accepted inherent: user decision 2026-10-09, "fix avoidable, accept inherent"

The cost is the ONE plain-object test, `Object.getPrototypeOf`, per call on a plain-object dict, which
is about 20–25 ns per call. Without it, a class instance silently answered with its field names: the R1′
/ #490s-B1 silent wrong value. This is the same kind of decision as M2's accepted 1.46x re-box.

| cell | before (b759f5eb) | main ns | pass-2 ns | pass-2 ratio (band) |
|---|---|---|---|---|
| dict.copy | 1.346 | 75.5 | 101.6 | 1.346 (±0.003) |
| jsonobj.copy | 1.351 | 79.5 | 106.1 | 1.333 (±0.010) |
| dict.keys | 1.274 | 159.4 | 195.0 | 1.223 (±0.023) |
| jsonobj.keys | 1.260 | 159.1 | 194.9 | 1.225 (±0.022) |
| dict.values | 1.182 | 173.2 | 204.4 | 1.180 (±0.020) |
| jsonobj.values | 1.174 | 176.3 | 212.4 | 1.205 (±0.007) |
| dict.clear | 1.102 | 583.3 | 656.5 | 1.125 (±0.035) |
| jsonobj.clear | 1.094 | 538.7 | 596.2 | 1.107 (±0.002) |
| dict.update | 1.233 | 228.3 | 295.3 | 1.293 (±0.030) |
| jsonobj.update | 1.254 | 228.2 | 296.2 | 1.298 (±0.029) |

dict.update and jsonobj.update moved +0.06 between builds, which is outside their band. The dict-update
implementation was not touched in this pass. On top of the prototype test, its plain arm carries the same
`put`-closure overhead as pydict.update (see the residual list).

There is a second inherent per-call test, from the same R1′ contract (U-1b, "brand only when needed"):
on an UNBRANDED plain object, the guard reads the member once (`typeof r.get !== "function"`) so that it
can tell a JS-interop object's own method apart from dict data. Main also did a prototype read on get, so
for get / setdefault / popitem the residual is this member test, about 8 ns:

| cell | before | main ns | pass-2 ns | pass-2 ratio (band) |
|---|---|---|---|---|
| dict.get | 1.058 (±0.094) | 75.3 | 84.7 | 1.125 (±0.004) |
| jsonobj.get | 1.088 | 76.4 | 85.5 | 1.119 (±0.005) |
| dict.setdefault | 1.125 | 69.3 | 77.6 | 1.120 (±0.006) |
| dict.popitem | 1.069 | 1295.5 | 1456.1 | 1.124 (±0.064) |

## Residual, avoidable, NOT closed in this pass, with root cause

- **interop.get 1.44, interop.sort 1.38, interop.keys 1.37, interop.values 1.25.** Down from 1.82 /
  1.78 / 1.50 / 1.53.
  - Pass 2 removed the second prototype read, the shared classifier, the keyed member load, the
    argument array and one call level.
  - The remainder is the miss's exactness tests: the PyObject check, the Array / Map / Set /
    Uint8Array exotic checks, and, for the dict-view twins, the float/complex brand. They exist because
    a tuple's `sort`, a frozenset's `add` and a float-branded object's native `keys` must NOT be called
    directly. The D1 battery rows `tuple`, `frozenset` and `fbrand`, and controls C4 / C5, go RED
    without them.
  - These tests fold to constants only when V8 has the receiver's map, which is to say only when the
    miss is inlined after a member read. A shared entry or miss sees every receiver kind.
  - One measured variant read the member once at the TOP of each entry. It got interop.get to 0.84,
    but it regressed the per-arm cells (list.copy 1.20; `RESULTS_p10_pass2_memberfirst_variant.txt`),
    because one shared read site goes megamorphic. It was rejected.
  - The per-call-site fix is the codegen arm in `plans/PLAN_490s_user_arm.md`. It is the same design
    question, so it is extended there to JS-interop receivers.
- **user.get 1.16, user.add 1.11.** Down from 1.24 / 1.15. user.sort is 1.03 and user.reverse is 1.08.
  These belong to the codegen per-call-site arm, `plans/PLAN_490s_user_arm.md` (plan only).
- **pydict.update 1.16.** This is a Map-backed receiver, so the prototype test is not involved. The
  dict-update implementation allocates a `put` closure per call and snapshots `[...o.entries()]`.
  Main wrote through `obj.set` in place. A check-once arm would iterate a builtin-iterator Map operand
  directly, the same as the set.update fix, and would write without the closure. Not done in this pass.

## Closed in this pass (before → after, 4-instance p10)

| cell | before | after | fix |
|---|---|---|---|
| create.copy | 1.570 | 0.937 | copy.copy's plain arm calls THE plain-dict copy directly. pyCopy$0 no longer re-tests the prototype. |
| set.update | 1.122 | 0.857 | A builtin-iterator Set/PySet operand is iterated directly. Anything else is still snapshotted. |
| set.difference_update | 1.193 | 0.904 | Same as set.update. |
| str.format | 1.131 | 0.994 | Raw signatures get fixed-arity entries `$0..$3`, so there is no rest array and no re-spread. |
| create.deepcopy | 1.069 (1.129 on the prior p10) | 1.002 | `__pyDictFill` tests the realm flag before the first-key test. |
| interop.* / user.* | see above | see above | Member read once at the miss tail; per-twin foreign miss; no shared classifier for no-store receivers. |
