# 609a perf results (merge gate: about 1.2x of dev main ab7e850c)

Host: the Windows dev box under concurrent load (A/A drift up to ~0.15 on these cells, +-0.4..0.5 on V5); all runs interleaved main / candidate / main.

## 609a cells (`python benchmarks/609a_iter/run.py --rounds 7`, N=16000)

```
enumerate_loop             main    245.04 ms  cand    264.83 ms  ratio  1.08  A/A  0.96  ok
zip_loop                   main    314.86 ms  cand    266.12 ms  ratio  0.85  A/A  0.98  ok
map_list                   main     18.35 ms  cand     14.84 ms  ratio  0.81  A/A  0.99  ok
map_sum                    main     43.80 ms  cand     47.25 ms  ratio  1.08  A/A  0.89  ok
reversed_loop              main     25.31 ms  cand     29.78 ms  ratio  1.18  A/A  0.87  ok
enumerate_comprehension    main    242.52 ms  cand    248.75 ms  ratio  1.03  A/A  0.94  ok
reversed_comprehension     main      8.01 ms  cand      8.52 ms  ratio  1.06  A/A  1.01  ok
filter_list                main     46.74 ms  cand     11.20 ms  ratio  0.24  A/A  0.95  ok
join_map_str               main     98.08 ms  cand    101.19 ms  ratio  1.03  A/A  0.91  ok
iter_next                  main     33.14 ms  cand     40.37 ms  ratio  1.22  A/A  1.08  ok
unpack_map                 main    339.05 ms  cand    372.01 ms  ratio  1.10  A/A  0.99  ok
random_random              main     91.47 ms  cand     90.96 ms  ratio  0.99  A/A  1.10  ok
random_randint             main     39.94 ms  cand     34.38 ms  ratio  0.86  A/A  1.01  ok
random_shuffle             main      5.03 ms  cand     10.43 ms  ratio  2.07  A/A  0.95  RED
plain_for                  main     13.74 ms  cand     13.34 ms  ratio  0.97  A/A  0.97  ok
plain_comprehension        main     18.31 ms  cand     17.32 ms  ratio  0.95  A/A  0.99  ok
RED cells: random_shuffle
```

**Accepted inherent: `random_shuffle` (~2.1x, ~26 ns per swapped element).** `random.shuffle` now draws CPython's exact stream: `_randbelow(i + 1)` is `getrandbits(bit_length(i + 1))` with rejection (on average ~1.4 MT19937 words per swap), where main took ONE biased `floor(random() * (i + 1))` mulberry32 draw. The algorithm is the contract (a seeded `shuffle` must permute exactly as CPython); the one-word `_randbelow` is already inlined. `random.random()` (two MT words per float) is at parity (0.99x) and `randint` faster (0.86x).

## V5 branded_repr microbench (199 cells, `benchmarks/branded_repr/run_bench.py --rounds 5`, run twice)

- run 1: median ratio 0.917, median A/A 0.921, 13 cells over the band; run 2: median ratio 0.931, median A/A 0.949, 13 cells over the band.
- **No cell is over the band in both runs** (the over-band sets are disjoint: str.removeprefix / str.isnumeric / list.insert ... in run 1, set.add ... in run 2), i.e. load noise; no 609a-touched path is among them.

## Livermore (24 kernels, JS lane, `benchmarks/609a_iter/livermore_ab.py --rounds 5`, wall time incl. node start-up)

```
TOTAL main 3887 ms  cand 4045 ms  ratio 1.041
```

The kernels use none of the changed surfaces (no iterator builtins, bytes or random); the 4% is the runtime module load (larger runtime.js / random.js) inside each process start.
