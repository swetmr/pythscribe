# Attribution — vendored p2w golden programs

The 104 programs in `programs/` are the **golden programs of p2w** (a Python→WASM-GC compiler by
Stefane Fermigier / Abilian, also the author of the Prescrypt Python→JS transpiler), licensed
under the **MIT License** — the verbatim upstream text is in [`LICENSE`](./LICENSE).

- **Upstream repository**: https://github.com/abilian/p2w
- **Pinned commit**: `8f178e7d37149772e07e20db0cff9a74b668d117` (2026-05-18)
- **Upstream path**: `programs/internal/*.py` (README: "Golden Programs … 104 test programs")
- **Modification**: NONE. Every file is content-identical (LF-normalised) to upstream at the pinned commit
  (LF-normalized sha256 of each program and of `LICENSE` pinned in `MANIFEST.json`; the runner
  goes RED on any drift; paired controls `--mutant tamper:<name>` / `tamper:LICENSE` /
  `shrink:<name>` prove it).
- `p2w_upstream_status.json`: p2w's own `WORKING_PROGRAMS` list at the pinned commit
  (`tests/b_integration/test_programs.py`) — metadata only, never scored.

## Use: an external differential arm (v0.2.10 plan A.10)

The programs are used **as test programs only**, run through PythScribe (JS backend and the
`js+wasm` auto-routing path) as a **PythScribe-vs-CPython differential — CPython 3.14 is the
oracle**. p2w commits no expected outputs (its own harness compares against live CPython);
`expected/*.out` is our CPython 3.14.7 capture (`--write-expected`), kept as the SECONDARY record
— a live-oracle ≠ expected case is reported as `oracle_drift`, never scored. p2w's generated code
is never used, consulted as an oracle, or linked (the plan's "p2w as reference, not as backend").

Every arm (CPython, `js`, `wasm`) runs the untouched vendored file — there is no harness-side edit.
(Before #529 the scored columns blanked the `from __future__ import annotations` line and a separate
`js_verbatim` column ran the untouched file; after #529 the two were identical on all 104 programs
and the edit was retired.) Run by `tests/conformance/harness.py p2w_golden`.

Test data only: not shipped in the wheel/npm packages, so it is outside the binary-crate
inventory `scripts/gen_third_party_notices.py` generates; attribution lives here, beside the
files, following `tests/conformance/autotester/ATTRIBUTION.md`.
