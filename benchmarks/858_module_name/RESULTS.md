# `__name__` reads: cost against regular JavaScript (#858)

`node benchmarks/858_module_name/run.mjs <pyths> <runtime> <main's pyths> <main's runtime> <node>[,<node>..]`

The loop compares one read with a string and counts. "Regular JavaScript" is the same loop over a module constant. The
emitted expression is taken from the compiler's own output. A/A is the same code measured twice in one process.

## One read

Windows 10 development box, 2026-12-27, **not idle** (67 to 86 percent busy with other work during these runs), so the
absolute times are too high and move with the load. Fastest of 20 loops of 3 million reads, ns:

| Node, module | regular JavaScript | A/A | emitted | A/A | emitted / regular | difference | before #858 |
|---|---|---|---|---|---|---|---|
| 20.16.0, started | 6.56 | 1.10x | 12.84 | 0.80x | 1.96x | 6.28 | 5016 |
| 20.16.0, imported | 4.74 | 0.92x | 7.50 | 1.04x | 1.58x | 2.77 | wrong name |
| 22.17.1, started | 3.89 | 1.07x | 10.99 | 1.13x | 2.83x | 7.11 | 4112 |
| 22.17.1, imported | 3.53 | 1.06x | 8.40 | 1.01x | 2.38x | 4.87 | wrong name |
| 22.24.0, started | 3.59 | 1.02x | 8.85 | 0.96x | 2.46x | 5.26 | 4243 |
| 22.24.0, imported | 3.71 | 1.00x | 9.88 | 1.02x | 2.66x | 6.16 | wrong name |

- One read is a single operation at nanosecond scale, where the bar is 10x regular JavaScript: every row is inside it, and
  so is the busiest run (11.59 ns more per read, 2.52x).
- A second full run (74 to 81 percent busy) gave 1.57x to 2.63x, with differences of 2.26 to 7.07 ns. The busiest run, of
  the 22.24.0 rows alone, gave 2.48x and 2.52x, with 9.68 and 11.59 ns.
- The plan's prototype bench measured 2.1 to 5.3 ns; these rows go above that range.
- An ordinary program reads `__name__` once per module. `pyths run`, `pyths test` and the inner modules of `pyths bundle`
  emit a constant and pay nothing.

## Workload row: one loop of 1,000,000 reads

`node benchmarks/858_module_name/workload.mjs <pyths> <runtime> <node>[,<node>..]`

A workload row is judged at 1.5x. **This one is over it: 2.30x to 2.63x**, 2.5 to 9.4 ms more per million reads. Same
box, 79 percent busy just before the run; ms per loop, median of 20 loops, then of 7 processes:

| Node | regular JavaScript | A/A | the same loop with the emitted read | A/A | ratio |
|---|---|---|---|---|---|
| 24.2.0 | 4.32 | 1.07x | 11.39 | 1.13x | **2.63x** |
| 22.24.0 | 7.20 | 1.07x | 16.56 | 1.02x | **2.30x** |
| 20.16.0 | 1.74 | 0.88x | 4.26 | 0.97x | **2.45x** |

The same loop written in Python and compiled as a whole is far slower than regular JavaScript, with or without
`__name__`. The "constant" column replaces `__name__` with a module constant:

| Node | compiled loop | A/A | against regular JavaScript | with a constant instead | compiled loop / that |
|---|---|---|---|---|---|
| 24.2.0 | 271.14 | 0.97x | 62.73x | 241.56 | 1.12x |
| 22.24.0 | 286.39 | 0.94x | 39.78x | 230.77 | 1.24x |
| 20.16.0 | 226.64 | 0.96x | 130.26x | 197.96 | 1.14x |

The loop with the constant costs about the same before #858 (22.24.0: median 272 ms before, 251 and 260 ms with this
change), so #858 did not cause that part. The step from the constant to `__name__` is 29 to 56 ns per pass. It holds
the read and a call of the general comparison, because the compiler compares `__name__` through `pyEq` and the constant
with `===`.

## 200 imported modules that each read it once

Medians of 9 processes, ms (the 22.24.0 rows are from the run of that Node alone):

| Node | tree | the first module | all 200, first read | all 200, second read |
|---|---|---|---|---|
| 20.16.0 | this change | 5.040 | 22.238 | 0.107 |
| 20.16.0 | this change (A/A) | 5.596 | 22.702 | 0.117 |
| 20.16.0 | before | 2.233 | 24.727 | 5.322 |
| 22.17.1 | this change | 2.132 | 17.770 | 0.104 |
| 22.17.1 | this change (A/A) | 2.138 | 19.071 | 0.107 |
| 22.17.1 | before | 1.567 | 36.524 | 9.100 |
| 22.24.0 | this change | 1.089 | 27.013 | 0.120 |
| 22.24.0 | this change (A/A) | 1.063 | 32.797 | 0.120 |
| 22.24.0 | before | 1.704 | 44.231 | 10.289 |

The first module pays for asking Node which file was started, once per process: 0.3 to 3.4 ms more than before on Node
20.16 and 22.17 over both full runs, and less than before on 22.24.
