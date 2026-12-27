# The `decimal` gate

`gate.mjs` is run by `tests/differential/run.mjs`. It replays every case that `oracle.py` runs on CPython 3.14.7's C
`decimal` on the shipped `runtime/src/stdlib/decimal.js` (and on its pip-vendored byte mirror), and compares the
result string and the signals raised:

- `dectest/*.decTest`: the General Decimal Arithmetic test files CPython ships in `Lib/test/decimaltestdata/` (tag
  v3.14.7, unmodified; sha256 in `dectest/SHA256SUMS`, pinned in `gate.mjs`). They are Copyright (c) IBM Corporation
  and are distributed with CPython under its licence (the PSF License Agreement); each file keeps its own header.
- a seeded random differential over every ported operation, all 8 rounding modes, clamp 0 and 1 and small exponent
  ranges;
- `hash()` rows, and a `format()` grid under the default context.

Every set's case count is pinned (a set cannot shrink). `mutants.json` is the gate's paired control: each entry
changes one decision of the shipped module, and the gate requires every one of them to turn at least one case RED.
