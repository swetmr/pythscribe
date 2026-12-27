# #493a M2 list-marshalling microbench

Times the **shipped js+wasm glue** list boundary (`__list_to_wasm` + the #484 `__list_write_back`)
of 200k-element lists, paired and interleaved across compilers.

```bash
# a pyths built at dev main (the v0.2.9 marshallers), one before a change, and the head
python benchmarks/m2_marshal/run.py --pyths main=<main pyths.exe> \
    --pyths pre=<pre pyths.exe> --pyths head=target/release/pyths.exe --rounds 41
```

- `kernels.ps`: O(1) kernels (`rf`/`ri`/`rb` read `xs[0]`; `wf` rewrites every element), so a call
  is dominated by the boundary. Every kernel must be admitted to WASM (checked).
- The first `--pyths` is the baseline and is compiled twice (`main`, `main-AA`): the A/A row is
  the harness's own noise band.
- One sample = one call on a fresh copy of the input (copy + `gc()` untimed). Variants are
  interleaved, their order rotated per round. Return values and read-back elements feed a printed
  checksum; an untimed validation pass prints each variant's read-back reprs and value hash.
- Inputs are what compiled code passes: an integer-valued float is the runtime's boxed `PyFloat`
  (`__pyF`).
- Reported: per case, the median of the PAIRED per-round ratios vs the baseline, with the min/max
  round ratio beside it (T15).

## Result (2026-10-08, n=200000, 41 rounds, a loaded Windows dev box)

| case | main ms | pre ms | head ms | A/A median [min, max] | pre/main | head/main [min, max] | head/pre median [p10, p90] |
|---|---|---|---|---|---|---|---|
| list[float] non-integer, read-only | 8.44 | 9.56 | 8.85 | 1.013 [0.591, 2.152] | 1.136 | 1.050 [0.573, 2.299] | 0.917 [0.857, 1.016] |
| list[float] integer-valued boxed, read-only | 10.84 | 15.95 | 13.13 | 1.000 [0.928, 1.366] | 1.459 | 1.211 [0.860, 1.788] | 0.825 [0.793, 0.878] |
| list[int], read-only | 17.41 | 16.59 | 14.86 | 0.999 [0.863, 1.635] | 0.942 | 0.858 [0.605, 0.963] | 0.910 [0.810, 0.946] |
| list[bool], read-only | 2.85 | 2.83 | 1.70 | 0.995 [0.325, 1.237] | 0.996 | 0.604 [0.194, 1.159] | 0.607 [0.559, 0.680] |
| list[float] non-integer, kernel writes all | 6.12 | 7.13 | 6.40 | 1.011 [0.573, 1.497] | 1.175 | 1.051 [0.752, 1.426] | 0.906 [0.865, 0.952] |
| list[float] integer-valued boxed, kernel writes all | 11.44 | 16.52 | 16.49 | 0.999 [0.540, 1.156] | 1.442 | **1.464** [0.704, 2.711] | 1.009 [0.982, 1.092] |

`main` = dev main 82cd12bd (v0.2.9 marshallers: no guard, no re-box; it returns an integer-valued
float as an int, the E.2 bug). `pre` = feat/493a-m2 6ddc1ebf. `head` = the perf change. Validation:
`head` and `pre` read back identical reprs and values in every case.

**Summary vs main:** `head` is ABOVE main on every `list[float]` cell -- 1.05x on both non-integer
cells, 1.21x on the boxed read-only cell, 1.46x on the boxed writes-all cell -- and below main only
on `list[int]` (0.86x) and `list[bool]` (0.60x). Against `pre` it is faster everywhere except the
boxed writes-all cell (1.01x). (These are the medians in the table; the min/max bands are wide on
this loaded box.)

**Worst case (T15):** the kernel rewriting every element of an integer-valued boxed list stays at
1.46x of main. That is the cost of the E.2 contract: a fresh float box per written slot, where
main wrote a bare int. It is unchanged against `pre`.
