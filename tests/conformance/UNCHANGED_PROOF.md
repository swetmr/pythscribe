# Unchanged-results proof — p2w + autotester moved onto the one harness (plan §2)

The two private runners (`p2w_golden/run_p2w_golden.py`, `autotester/run_autotester.py`) were replaced
by `tests/conformance/harness.py`. Both arms must score IDENTICALLY on the new harness.

Subject `pyths 0.2.9` (dev `f9006f0c`, binary sha256 `fa4e2c89…f467308`), oracle CPython 3.14.7.
"Before" = the old runners run from a clean detached worktree of `f9006f0c`; "after" = the harness on
this branch (with the 1 GiB spawn cap and ≤ 4 concurrent programs).

| Arm | Before (old runner) | After (harness) | Per-row diff |
|---|---|---|---|
| p2w, js | 96 match / 0 offwasm / 1 refuse / 0 crash / 7 diverge, `RATCHET: OK` | 96 / 0 / 1 / 0 / 7, `RATCHET: OK` | **0 of 104** rows differ (status per path, `--json` of both runs compared) |
| p2w, wasm | 6 / 90 / 1 / 0 / 7 | 6 / 90 / 1 / 0 / 7 | (same comparison) |
| autotester | 44/47 pass, per-check 2,306/2,363, `RATCHET: OK` (incl. 13 boundary rows) | 44/47 pass, per-check 2,306/2,363 | **0 of 47** testlets differ in (verdict, matched, total) vs the committed baseline; the 13 boundary rows are carried verbatim |

Notes:
- `p2w_golden/baseline.json` is byte-for-byte unchanged (the harness reads it as-is).
- `autotester/baseline.json` is re-captured in the harness's format (`programs` / `counts`), with the
  same per-testlet tuples; the old file's `headline` (43 / 2,303) was stale relative to its own rows
  (44 / 2,306), which is what both runners actually measure.
- The autotester phase classifier changed from a stderr regex to `pyths run`'s own phase marker
  (plan r2 B5 / r4 §9); `metaclasses` is still `compile_fail` and no status moved.
- The old runner defaulted to `python` as the oracle; on a machine where that is not 3.14 it silently
  measured a different oracle (it reported a false `docstrings` regression under 3.12). The harness
  refuses any oracle that is not CPython 3.14.
