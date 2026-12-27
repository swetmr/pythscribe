# 609c builtin subclass: merge-gate measurements

Spec `specs/15-10-26-lib-builtin-subclass/`. Main = dev main `64cbbb61` (the 609a merge plus its KG
rebuild). Host: the Windows dev box, under concurrent load from another branch's run.

## M0 baselines (no behaviour change)

### A.11 ratchet, five corpora, both paths, on main
`python tests/conformance/harness.py <corpus> --json ...` with the main binary. All five are `RATCHET: OK`.

| corpus | js | wasm | diverge |
|---|---|---|---|
| micropython (578) | match 413, refuse 145, crash 19, deviation 1 | match 4, offwasm 409, refuse 145, crash 19, deviation 1 | 0 |
| rustpython (212) | match 47, refuse 162, crash 3 | match 1, offwasm 46, refuse 162, crash 3 | 0 |
| nuitka_basics (60) | match 28, refuse 31, diverge 1 | match 2, offwasm 26, refuse 31, diverge 1 | 1 |
| p2w_golden (104) | match 102, refuse 2 | match 6, offwasm 96, refuse 2 | 0 |
| autotester (47) | RATCHET OK (47 programs) | | 0 |

### V8 (i) / (iv) emit and runtime baselines
`python scripts/subclass_baseline.py capture --bin <main pyths>` wrote
`tests/subclass_census/emit_baseline.json` (1452 sources: every repo `.ps` plus the four stdout
corpora; 1096 compile on main, 356 are refused there) and `run_baseline.json` (26 `examples/**/*.ps`
that `pyths run` completes). The M0 candidate:
`python scripts/subclass_baseline.py check --bin target/release/pyths.exe` gives
`identical=1096, registration-only=0, fact-set=0, DIFFERS=0`, and `run check: 26/26 same stdout`.

### V3 census (REPORT mode)
`python scripts/subclass_census.py check --mode report`: 2092 matches, all classified (rule-proposed):
(a) 398, (b) 1413, (c) 167, (d) 114. `selftest`: (i) an unclassified typeof and (ii) a new mark
spelling both go RED.

### V1 / V9 / C-S generators on main (`python scripts/subclass_v1_report.py --bin <main pyths>`)
231 programs, 13882 CPython rows. Main compiles 3: the plain C-S17 and the plain V9 program; the
other 228 are the `boundary:builtin-subclass` refusal. The plain V9 program matches 122 of 167 rows.
The 45 that diverge are the pre-existing I10 arm 3/4 gap (user `__hash__` / `__eq__` on plain
classes: identity keying, and unhashable `__eq__`-only classes admitted as keys). C-S17 is RED on
main (`False 2`, CPython `True 1`).

### V8 timing, A/A band (main vs main, `run.py --state aa --rounds 5`)
Every cell is within 0.84..1.14 of itself, so the noise band on this host is about +-0.15.
Worst: `t_index_str` 1.09.

## M1: structural bases (list, tuple, dict, set, frozenset, bytes, bytearray, complex)

### Corpus ratchet (five corpora, both paths)
| corpus | before (main) js | after M1 js | diverge |
|---|---|---|---|
| micropython (578) | match 413, refuse 145, crash 19 | match 424, refuse 135, crash 18 | 0 -> 0 |
| rustpython (212) | match 47, refuse 162, crash 3 | unchanged | 0 -> 0 |
| nuitka_basics (60) | match 28, refuse 31, diverge 1 | unchanged | 1 -> 1 |
| p2w_golden (104) | match 102, refuse 2 | unchanged | 0 -> 0 |
| autotester (47) | OK | OK | 0 |

Lifted (refuse -> match, both paths): mp basics/subclass_native1, subclass_native2_list, subclass_native2_tuple, subclass_native4, subclass_native_buffer, subclass_native_cmp, subclass_native_containment, subclass_native_init, subclass_native_specmeth, tuple_subclass; plus basics/self_type_check crash -> match (I4: the structural type objects answer their builtin names as unbound methods). micropython baseline recaptured; TRIAGE updated.

The rustpython must-match programs builtin_bool, builtin_round and builtin_str_subclass import testutils, which imports the unsupported module `platform`; they stay refused through the support module whatever 609c does (spec premise gap, reported).

### V8
- (i) byte identity: `scripts/subclass_baseline.py check`: identical 912, registration-only 183, fact-set 1, DIFFERS 0 (of 1096); runtime baseline 26/26 same stdout.
- (i') registration structural check: 1095/1095 modules carry the line iff their JS changes under `--build-facts all`.
- (ii) subclass-branch entries in the no-subclass cells: 0 (`tests/pythscribe/test_609c_v8.py`); the subclass-first mutant counts > 0.
- Timing, plain state (no subclass; `run.py --state plain --rounds 7`), worst non-advisory cell eq_str 1.18 (A/A band +-0.15):

| cell | main ms | cand ms | ratio | A/A |
|---|---|---|---|---|
| len_list | 22.72 | 22.36 | 0.98 | 0.94 |
| index_list | 23.66 | 24.27 | 1.03 | 0.94 |
| append_list | 33.37 | 36.52 | 1.09 | 1.00 |
| iter_list | 87.58 | 90.45 | 1.03 | 0.98 |
| in_list | 36.43 | 35.51 | 0.97 | 0.96 |
| eq_list | 24.90 | 26.54 | 1.07 | 1.01 |
| add_list | 53.49 | 55.92 | 1.05 | 1.03 |
| len_dict | 60.08 | 60.76 | 1.01 | 0.96 |
| get_dict | 26.04 | 30.68 | 1.18 | 1.08 |
| index_dict | 34.98 | 34.06 | 0.97 | 0.99 |
| in_dict | 37.14 | 40.31 | 1.09 | 0.99 |
| iter_dict | 59.13 | 57.27 | 0.97 | 1.04 |
| len_str | 27.55 | 26.18 | 0.95 | 0.93 |
| index_str | 31.78 | 36.44 | 1.15 | 1.04 |
| eq_str | 19.71 | 23.29 | 1.18 | 1.05 |
| add_str | 78.94 | 82.91 | 1.05 | 0.97 |
| in_str | 29.65 | 29.27 | 0.99 | 1.04 |
| upper_str | 30.48 | 30.61 | 1.00 | 0.94 |
| add_int | 27.96 | 29.97 | 1.07 | 0.97 |
| eq_int | 19.94 | 20.80 | 1.04 | 1.02 |
| lt_int | 23.41 | 24.91 | 1.06 | 0.98 |
| mul_int | 28.54 | 30.47 | 1.07 | 0.97 |
| add_float | 31.16 | 31.60 | 1.01 | 0.96 |
| bool_list | 14.61 | 15.45 | 1.06 | 1.02 |
| hash_str | 49.46 | 48.78 | 0.99 | 1.00 |

- Timing, loaded state (list/dict/tuple/set/bytes subclasses defined and used; `--state loaded`), worst non-advisory cell iter_dict 1.16; the annotated dispatching-form cells are advisory (worst t_add_list 1.83: `pyAdd` instead of the spread, about 0.12 us per call; t_len_list 1.18):

| cell | main ms | cand ms | ratio | A/A |
|---|---|---|---|---|
| len_list | 22.07 | 22.24 | 1.01 | 0.99 |
| index_list | 24.22 | 23.21 | 0.96 | 0.93 |
| append_list | 32.41 | 37.27 | 1.15 | 1.06 |
| iter_list | 88.49 | 88.93 | 1.01 | 0.96 |
| in_list | 34.52 | 32.84 | 0.95 | 0.96 |
| eq_list | 24.92 | 25.70 | 1.03 | 1.01 |
| add_list | 57.09 | 51.31 | 0.90 | 0.95 |
| len_dict | 59.71 | 60.19 | 1.01 | 1.16 |
| get_dict | 27.47 | 27.42 | 1.00 | 0.98 |
| index_dict | 36.14 | 32.38 | 0.90 | 0.89 |
| in_dict | 36.28 | 36.66 | 1.01 | 1.03 |
| iter_dict | 59.43 | 68.66 | 1.16 | 0.97 |
| len_str | 27.08 | 27.51 | 1.02 | 0.95 |
| index_str | 30.81 | 33.07 | 1.07 | 1.06 |
| eq_str | 19.39 | 21.64 | 1.12 | 1.06 |
| add_str | 72.94 | 72.22 | 0.99 | 1.10 |
| in_str | 28.27 | 29.06 | 1.03 | 1.06 |
| upper_str | 30.50 | 29.01 | 0.95 | 0.97 |
| add_int | 27.69 | 27.16 | 0.98 | 0.99 |
| eq_int | 19.58 | 19.48 | 0.99 | 1.01 |
| lt_int | 23.73 | 26.34 | 1.11 | 0.97 |
| mul_int | 26.82 | 27.22 | 1.01 | 1.02 |
| add_float | 30.14 | 33.54 | 1.11 | 1.04 |
| bool_list | 15.12 | 14.80 | 0.98 | 1.01 |
| hash_str | 49.73 | 50.66 | 1.02 | 0.98 |

- Livermore (24 kernels, JS lane, `livermore_ab.py --rounds 5`): TOTAL main 3118 ms, cand 3126 ms, ratio 1.002.

## M2: the primitive family (str, int, float) and the I10 key authority

### Corpus ratchet (five corpora, both paths; baselines recaptured where lifted)
| corpus | after M1 js | after M2 js | diverge |
|---|---|---|---|
| micropython (578) | match 424, refuse 135, crash 18 | match 426, refuse 133, crash 18 | 0 -> 0 |
| rustpython (212) | match 47, refuse 162, crash 3 | match 48, refuse 161, crash 3 | 0 -> 0 |
| nuitka_basics (60) | match 28, refuse 31, diverge 1 | match 29, refuse 30, diverge 1 | 1 -> 1 |
| p2w_golden (104) | match 102, refuse 2 | unchanged | 0 -> 0 |
| autotester (47) | OK | OK | 0 |

Lifted (refuse -> match js, refuse -> offwasm wasm): mp basics/subclass_native_str, basics/unary_op;
rp builtin_ascii (it went refuse -> diverge on the first M2 run: CPython's `ascii()` returns an all-ASCII
repr OBJECT as is, fixed in `pyAscii`); nuitka ComparisonChainsTest. All five `RATCHET: OK` after the
recapture. `boundary:builtin-subclass` is retired from every TRIAGE.md; the refusals that were recorded
only under it are re-triaged under the class that refuses them now (rp builtin_bool / builtin_list /
builtin_mappingproxy / builtin_round / builtin_set / builtin_str_subclass / stdlib_json under
unsupported-stdlib -- the `testutils` support module imports `platform`; builtin_dir under
unsupported-builtin; vm_specialization and nuitka FunctionsTest under object-model-dunder).
Spec premise gap (as in M1): rp builtin_bool, builtin_round and builtin_str_subclass cannot match while
`testutils` imports `platform`.

### V8
- (i) byte identity (`scripts/subclass_baseline.py check`): identical 686, registration-only 409,
  fact-set 1, DIFFERS 0 (of 1096; 356 refused on main); runtime baseline 26/26 same stdout.
- (i-prime) the registration structural check: 1095/1095 (the `==` / `!=` lowering now peeks both kinds
  and records the assumption only when it emits `===` / `!==`).
- (ii) zero subclass-branch entries in the no-subclass cells (`test_609c_v8.py`, its mutant RED).
- Timing, plain state (`run.py --state plain --rounds 7`): worst non-advisory cell get_dict 1.17.

| cell | main ms | cand ms | ratio | A/A |
|---|---|---|---|---|
| len_list | 17.00 | 16.99 | 1.00 | 1.01 |
| index_list | 17.74 | 20.79 | 1.17 | 1.02 |
| append_list | 25.97 | 28.27 | 1.09 | 0.99 |
| iter_list | 67.83 | 71.95 | 1.06 | 1.01 |
| in_list | 26.87 | 27.20 | 1.01 | 1.00 |
| eq_list | 20.18 | 21.02 | 1.04 | 0.98 |
| add_list | 42.66 | 40.82 | 0.96 | 1.00 |
| len_dict | 49.45 | 47.91 | 0.97 | 1.09 |
| get_dict | 21.11 | 24.79 | 1.17 | 0.99 |
| index_dict | 25.54 | 29.55 | 1.16 | 1.00 |
| in_dict | 28.50 | 30.94 | 1.09 | 1.01 |
| iter_dict | 49.07 | 42.95 | 0.88 | 0.96 |
| len_str | 23.79 | 21.68 | 0.91 | 0.84 |
| index_str | 23.91 | 26.77 | 1.12 | 1.04 |
| eq_str | 16.18 | 16.37 | 1.01 | 0.98 |
| add_str | 59.10 | 60.56 | 1.02 | 0.98 |
| in_str | 22.55 | 22.31 | 0.99 | 1.01 |
| upper_str | 23.54 | 24.11 | 1.02 | 0.99 |
| add_int | 22.53 | 22.62 | 1.00 | 0.96 |
| eq_int | 15.41 | 15.63 | 1.01 | 0.99 |
| lt_int | 18.07 | 19.82 | 1.10 | 1.00 |
| mul_int | 21.24 | 22.50 | 1.06 | 1.03 |
| add_float | 24.51 | 24.02 | 0.98 | 0.93 |
| bool_list | 12.98 | 12.12 | 0.93 | 0.89 |
| hash_str | 39.20 | 38.12 | 0.97 | 0.94 |

- Timing, loaded state (list / dict / str / int subclasses defined and used; `--state loaded --rounds 5`):
  worst non-advisory cell in_str 1.11 (every untyped cell within 0.79-1.11). Advisory (the annotated
  dispatching forms, `t_*`): worst t_add_list 1.78 (`pyAdd` instead of the spread, ~0.09 us per call),
  t_lt_int 1.32 (`pyLt` instead of `<` once an int subclass exists, ~0.02 us), t_eq_int 1.20,
  t_eq_str / t_hash_str 1.18.
- Livermore (24 kernels, JS lane, `livermore_ab.py --rounds 5`): TOTAL main 2422 ms, cand 2510 ms, ratio
  1.037; worst kernel k11_first_sum 1.15 (host under concurrent load from another branch's run).

## M3: the I8 boundaries
`tests/pythscribe/test_609c_boundaries.py`, 12 passed:
- V7(a): C-S14 `99`, C-S18 `-1.0 -1.0 2.0 2`, a list subclass overriding `__len__` / `__iter__` /
  `__getitem__` (`total` / `first` / `n` on the twin), plain int / float boxes into int / float
  kernels, on `pyths compile --target js+wasm` + node AND `pyths run`. Every row asserts a function
  WAS admitted to WASM.
- The counting box: zero coercions during admission.
- The pip predicate (`_non_exact`) answers True for every subclass instance.
- V7(b): `JSON.stringify` / `String` / `Math.floor` / `Math.max` / `Array(n)` / f-string give the base
  values on both paths.
- Paired controls RED:
  - `mark_the_box` (C-S18);
  - `admit_int_box` (the emitted glue's `__gIsInt` admits an object: C-S14);
  - `admit_list_sub` (the list guard dropped);
  - `render_as_object` (`__pyJs` without its box arm);
  - `tojson_dropped`.
- Found by V7: the js+wasm glue's JS twins were emitted under the reduced twin module's own (empty)
  facts, and a single-file build defining `class F(float)` raised `cross-build:builtin-subclass` from
  its own glue (loud). `facts_for_entry` counts the entry file in its build.

## M4: the merge-gate report (branch head before this commit: d7f83f95)

| gate | command | result |
|---|---|---|
| A.11 ratchet, five corpora, both paths | `python tests/conformance/harness.py <corpus> --json ...` | all five `RATCHET: OK` (mp 578, rp 212, nuitka 60, p2w 104, autotester 47) |
| match counts vs main (js) | | mp 413 -> 426, rp 47 -> 48, nuitka 28 -> 29, p2w 102 -> 102, autotester OK; 0 lost matches |
| diverge (mp / nk / rp / p2w / at) | | 0 / 1 / 0 / 0 / 0, unchanged from main |
| differential corpus | `node tests/differential/run.mjs` (`PYTHS_ORACLE_PYTHON="py -3.14"`) | 2555 pass / 2555 |
| codegen suite | `cargo test -p pyths_codegen_js --release --no-fail-fast` | 1113 passed, 0 failed (inline_runtime_parity included) |
| runtime | `node --test src/*.test.mjs` / `runtime.test.js` | 324 / 326 (the two known main failures: branded_repr B1/V3, fast_entries M2) / 129 / 129 |
| 609c + a11 + 609a + stale-artifact pytests | `pytest test_609c_*.py test_609a_differential.py test_a11_cheap.py test_boundary_refusals_a11.py test_spine_2_7a_rebuilt_artifacts.py` (with the test-faults binary) | 435 passed |
| census (V3) | `scripts/subclass_census.py check --mode hard --family all` | GREEN, 2473 sites classified |
| byte identity (V8 i / i' / iv) | `scripts/subclass_baseline.py check` | identical 666, registration-only 396, i10-dataclass-hash 33 (the documented I10 arm-4 dataclass `__hash__` member), fact-set 1, DIFFERS 0; registration 1095/1095; run 26/26 |
| structural gates | `gate_registry.py check`, `gen_fast_entries --check`, `check_dict_producers` | PASS, up to date, 0 violations |
| perf | `run.py --state plain/loaded`, `livermore_ab.py` | see M2 (plain worst get_dict 1.17, loaded worst in_str 1.11, Livermore 1.037) |
| `pyths_codegen_wasm` suite | `cargo test -p pyths_codegen_wasm --release` | 429 passed, 2 RED that are RED on main's bridge.rs too (backlog) |
| wasm_net (at the end, binaryen-version_123 on PATH) | `python tests/differential/wasm_net/wasm_net.py --report ...` at git=c467076b | `ratchet OK: 303 known-RED rows (baseline)` -- equal to main's 303, every arm / ovf / kind-gap count as pinned |

## r1 fix (review `reviews/609c_review_r1_fable.md`; author Opus 5.5; base 0ec71089)

Every blocker is fixed at its ONE authority; the siblings of each class are swept (the per-class
grep + KG enumeration is `specs/15-10-26-lib-builtin-subclass/KG_CONSULT_609c.md` "## r1 fix").
Oracle `py -3.14` (3.14.7). Subject binaries: r1 = `target/release/pyths.exe`; cc7d9227 = a faithful
build of the reviewed commit (its own `git archive` sources, a separate target dir); main = a build
of f614208b (the branch's merge base) with f614208b's `runtime/src`.

### The ONE authority per class

| Class | Root fix | Authority |
|---|---|---|
| B1 JS-name shield | the shield census is COMPUTED (every function-valued non-dunder name on the representation's prototype chain, 99 names), a post-creation JS-named method is shielded too, and every Python-facing read resolves the alias: the guarded call's `__pyApply` is a process-wide switch (Reflect.apply until the first shield anywhere in the process, then `__pyApplyPy`, so plain programs pay nothing), `__pySubOv` answers the Python method, and a `self.<js-name>(…)` call on a class that may be a builtin subclass takes the guarded call | `__pySubJsNamesOf` / `__pyPyMeth`; `JS_SHIELD_NAMES` pinned to the runtime census (`subclass_shield_census.rs`) |
| B2 dict_merge | CPython's rule in the `**` authority: an exact dict or a subclass not overriding `__iter__` reads its storage; else `keys()` + `__getitem__` by Python method resolution; `pyDict` and `pyUpdate.dict` route through it | `__pyMappingEntries` |
| B3 super | the MRO of a CLASS receiver is that class | `__pySuper` |
| B4 match | literal / value patterns compare with CPython `==` (`__pyMatchEq`: identity and plain-kind fast exits, then pyEq); `None`/`True`/`False` keep `is`; a string literal keeps `===` only while the str fact is false (new lowering-table row `MatchLiteralIdentity`, I7' registration). Fixes the plain arms too (`case 2:` vs `2.0`, `case 1:` vs `True`) | `emit_match_eq` / `__pyMatchEq` |
| B5 post-creation | THE installer for a protocol dunder (or a shielded JS name) assigned after creation: the prototype method slot (a Python function binds `self`), the raw class value, propagation to every derived class's flattened copy, the `__iter__`/`__next__` bridges; reached by `Known.__x__ = v` (codegen), `setattr(C, …)` and class-body values | `__pyClassProtoAssign` (+ `__pyNoteDerived`); metadata-dunder list pinned codegen↔runtime |
| B6 format | `pyFixed` gives any object whose TYPE defines `__format__` to `format(x, ".Nf")`; `.NF` carries its presentation type (`INF`/`NAN`); every `value.__format__` INSTANCE read in the format engine reads the TYPE slot; S8: `"{}".format(v)` is `format(v, "")` | `pyFixed`, `__pyTypeMeth(v, "__format__")` |
| B7 box identity | a primitive box IS a compiled instance (its type answers by dunders); the index-type name has one source | `__pyIsCompiledInstance`, `__pyIndexTypeName` |
| B8 base call | the subclassable type objects' `__repr__`/`__str__` are the unbound builtin methods (the metatype stand-ins are replaced); the base dispatch reads the STORAGE of both operands for repr / hash / comparisons / binary operators (`__pySubAsBase`; in-place mutates `self`), object's `__str__`/`__format__` for structural bases; S4 recursion gone. Found with it: a TYPE object's own attributes were read as its implicit protocol (`bool(list)` crashed on cc7d9227, `len(C)` / `iter(C)` wrong on main) -- `pyBool`/`pyLen`/`pyContains`/`__pyIterOf`/`pyFormat` answer the type's protocol; the codegen `set.__x__(a, …)` rewrite skips dunders | `__pySubBaseDispatch` + `__pySubAsBase`; `__pySubInstallUnbound` |
| B9 generic alias | subscripting a Python TYPE is `__class_getitem__`: a `__PyGenericAlias` (repr `list[int]`, `__origin__`/`__args__`, ==/hash, call, `__mro_entries__`) for list/tuple/dict/set/frozenset/type, TypeError otherwise; `class X(list[int])` resolves its base | `pyGetItem` type arm, `__pyMroEntries` (`__pySolidBase`, `__pyClass`) |
| B10 copy | CPython's copy protocol for every Python object: `__copy__`/`__deepcopy__`, then a user `__reduce_ex__`/`__reduce__` (`copy._reconstruct`), then the default reduction (`__pySubCopy` for a builtin subclass; for any other instance the class + `__dict__`, `__getstate__`/`__setstate__`); the deepcopy Map arm (backlog HIGH) is fixed with it | `copy.js` `__objCopy` |
| S1 | the representations carry the builtin classmethods (`fromkeys`, `fromhex`, `maketrans`, `from_bytes`), building `cls(...)` | `__pySubClassMethods` |
| S2 | Decimal / Fraction constructors and operand coercions, `complex()`, `random.sample` read a box as its value (Fraction's float paths now return floats) | `__pyUnbox` at each coercion |
| S3 | `print(sep=…, end=…)` accept a str box | `pyPrintKw` |
| S6 | the box dunders accept exactly CPython's operand kinds (`int.__add__(1.5)` → NotImplemented); the operators keep CPython's answer through the exact operand's method (`__pyBoxBinop`, `__pyBoxCmp`, reached only after both sides declined and only once a box class exists) | box dunders + `__pyBinDunder` / comparison tails |
| S7 | `%d` of a float subclass reaches a user `__int__`; bytes()/bytearray elements and byte/index arguments go through THE `__index__` authority | `__printfOne`, `__pyAsIndexInt` |
| S9 | the str/int/float type objects install their unbound methods at load from a static list (pinned to the box protocol); `__PY_BOXES` is a process-wide switch flipped by the first user box class (a temporary box no longer flips it) | `__pySubPrimNames`, `__pySubSwitch` |
| S10 | = B7 | `__pyIndexTypeName` |

S5 (`__slots__ = ()`) is backlog (needs the attribute-store site to raise AttributeError); S8 was
trivial and is done. Backlog rows: `./corpus/backlog_v0.2.11.md` (17 lines tagged
`feat/609c r1`, the deepcopy-Map row HIGH).

### SPOTs: RED on cc7d9227 → GREEN on r1 (`tests/pythscribe/test_609c_r1.py`)

`python .scratch_r1/red_old.py <pyths>` (`pyths run` vs `py -3.14`, whole stdout):

| SPOT | cc7d9227 | r1 | mutant (RED on r1, compile path) |
|---|---|---|---|
| b1_shield | RED (`obj.map(...).join is not a function`) | GREEN | `b1_apply_ignores_alias` |
| b2_merge | RED (2 lines) | GREEN | `b2_storage_always` |
| b3_super_new | RED (`__pySuper(...).__new__ is not a function`) | GREEN | `b3_class_receiver` |
| b4_match | RED (2 lines) | GREEN | `b4_identity` |
| b5_assign | RED (IndexError) | GREEN | `b5_installer_off` |
| b6_format | RED (4 lines) | GREEN | `b6_fixed_skips_format` |
| b7_box_identity | RED (KeyError) | GREEN | `b7_box_not_instance` |
| b8_base_call | RED (AttributeError) | GREEN | `b8_cmp_redispatch` |
| b9_generic_alias | RED (load-time descriptor TypeError) | GREEN | `b9_type_subscript` |
| b10_copy | RED (AttributeError) | GREEN | `b10_no_hooks` |
| s1_classmethods | RED | GREEN | `s1_no_classmethods` |
| s2_stdlib_boxes | RED | GREEN | (unbox sites; covered by the SPOT) |
| s367_box_dunders | RED | GREEN | `s6_no_box_binop` |
| s9_type_objects | RED | GREEN | `s9_typeobj_bool` |

`pytest test_609c_r1.py`: 14 SPOTs × both paths + 13 mutants, 27 passed.
Pins: `cargo test --test subclass_shield_census` 4 passed (shield census ⊆ codegen list + its planted
control; static primitive names = box protocol; metadata dunders codegen = runtime).

An existing control was found VACUOUS and repaired: `test_609c_differential.py`
`test_mutant_goes_red[override_test]` was RED on cc7d9227 only because of the deepcopy-of-a-Map bug
on an unrelated plain row (`deepcopy~p`, verified by running the program unmutated on cc7d9227);
after B10 it stayed GREEN. It now targets `v1_dict_len` (the override set read), and every mutant
first asserts its program is GREEN unmutated, so this shape cannot recur.

### Gates (r1 head)

| Gate | Result |
|---|---|
| 609c EXIT set + a11 + 609a + stale-artifact (`pytest test_609c_r1 test_609c_differential test_609c_census test_609c_crossbuild test_609c_boundaries test_609c_v8 test_609a_differential test_a11_cheap test_boundary_refusals_a11 test_spine_2_7a_rebuilt_artifacts`, test-faults build) | 460 passed, 2 failed → both fixed (the vacuous mutant above; `test_bound_method_store_is_the_only_nonextensible_value`: copy.js no longer calls `preventExtensions`) → rerun of the affected files 118 passed |
| bigint SPOTs / PBTs (`run_spots.py`, mutant `flip:B-S1`, `pbt_truediv/json/digits/literals/log`) | 20/20 GREEN; the mutant RED as required; every PBT rc 0 |
| `cargo test -p pyths_codegen_js --release --no-fail-fast` | 1119 passed, 0 failed (incl. `inline_runtime_parity`, the new census tests; two match emit-shape tests re-pinned to the `==` form, the V-B11 allowlist re-keyed for two edited lines) |
| `cargo test -p pyths_parser --release` | 79 passed |
| `node --test runtime/src/*.test.mjs` | 338 / 340 (the two known main failures: branded_repr B1/V3, fast_entries M2); `bytes_boundary` re-pinned (`bytes.__repr__` is the unbound method, B8) |
| `crates/pyths_runtime/js/runtime.test.js` | 129 / 129 |
| `node tests/differential/run.mjs` | 2617 / 2617 |
| `gate_registry.py check` / `gen_fast_entries --check` / `check_dict_producers` | PASS / up to date / 0 violations |
| census `subclass_census.py check --mode hard --family all` | GREEN, 2609 sites (65 new r1 sites classified); selftest RED as required |
| byte identity `subclass_baseline.py check` | identical 648, registration-only 399, i10-dataclass-hash 33, **r1-semantic 15** (the documented B4 / B5 / B6 lowering changes, reverted structurally by `strip_r1`), fact-set 1, DIFFERS 0; registration 1095/1095; run 26/26 |

### Corpus ratchet (five corpora, both paths, r1 head)

| corpus | js | diverge | ratchet |
|---|---|---|---|
| micropython (578) | match 438, refuse 121, crash 18, deviation 1 | 0 | RATCHET: OK (baseline exact) |
| rustpython (212) | match 48, refuse 161, crash 3 | 0 | OK |
| nuitka_basics (60) | match 29, refuse 30, diverge 1 | 1 | OK |
| p2w_golden (104) | match 102, refuse 2 | 0 | OK |
| autotester (47) | | 0 | OK |

0 lost matches; diverge 0 / 1 / 0 / 0 / 0 (= main).

### Perf (S11)

Host under concurrent load (other agents); the harness's single-program cells vary run to run (the
same cell read 0.98, 1.86 and 1.39 vs main in three runs), so r1 is measured against BOTH main and the
reviewed commit, and the outliers by a focused micro.

`run.py --rounds 9 --state plain` vs main f614208b: worst non-advisory cell t_in_dict 1.39 (A/A 1.03);
every other plain cell ≤ 1.18: mul_int 0.95, eq_list 1.01 (the review's two 1.31 cells), index_str
1.12, lt_int 1.17, get_dict 1.18, upper_str 1.15, add_list 1.07, t_add_int 1.14, t_lt_int 1.00. The
t_in_dict outlier is noise: a focused 15-round micro of the same loop (typed / untyped) gives main
29.18 / 28.02 ms, cc7d9227 28.57 / 27.97, r1 28.62 / 28.24 (identical emission on all three).
`--state loaded` vs main: worst non-advisory index_str 1.24 (A/A 1.05; 0.04 µs/op); typed dispatching
forms advisory (t_add_list 2.04 = `pyAdd` instead of the spread once a list subclass exists, as at M2).
`--state aa`: worst 1.13.

r1 vs cc7d9227 (does r1 ADD plain-path cost?): plain worst t_eq_list 1.32 (noise class above; untyped
eq_list 1.04), all other plain cells 0.90–1.11; loaded worst append_list 1.05.

Extra r1 cells (`.scratch_r1/perf_extra.py`, 7 rounds; the guarded method call, match, `.Nf`,
`{**d}`, `bool(obj)`, `len(dict)`, iteration): vs main 0.80–1.11, vs cc7d9227 0.83–1.29 (iter_list
1.29 vs cc7d9227 but 0.93 vs main: noise); `o.m()` (the `__pyApply` switch) 1.04 / 0.91.

Livermore (`livermore_ab.py --rounds 3`, 24 JS kernels): vs main TOTAL 1.063 (worst k09 1.25), vs
cc7d9227 TOTAL 1.009 (no r1 cost; the host-load effect is the same on both).

## r2 fix (review `reviews/609c_r2_recheck_fable.md`; author Opus 5.5; base 412c23b3; the LAST fix round)

User decision (2026-10-19): fold fix, close at r3. Each of NB1-NB6 is fixed at its ROOT, with a
mandatory sibling sweep of every operator / sink / arm of the class; the sweep (arm by arm, witness or
out-of-scope reason) and the KG consult are `specs/15-10-26-lib-builtin-subclass/KG_CONSULT_609c.md`
"## r2 fix". Oracle `py -3.14` (3.14.7). Subjects: r2 = `target/release/pyths.exe`; d3fdf343 = the r1
build (copied before any r2 edit) with d3fdf343's `runtime/src`; main = `.s609/main` (f614208b).

### The ONE root per class

| Class | Root fix | Authority |
|---|---|---|
| NB1 (silent) set / frozenset / dict operators reached a Python-level method | the operators call THE storage authority (the twins' per-kind storage implementations), never a dispatching twin; a builtin-subclass operand first takes the special-method protocol. Found by the sweep: a user `__or__` / `__ror__` … and `__le__` / `__lt__` … on a set subclass were IGNORED (the Set fast arm preceded the protocol); the in-place `&=` / `^=` reached the twins, `\|=` / `-=` iterated the operand's `__iter__`; `bytes(bytearray_subclass)` iterated `__iter__`; dict `\|=` rejected an iterable of pairs; the emit.rs inline mirror of `pyBitOr` / `pyBitAnd` / `pyBitXor` / `pySub` (frozen hand-inlined) carried the twin calls too and now calls the same authority | `__pySetOr` / `__pySetAnd` / `__pySetSub` / `__pySetXor` / `__pyDictIor` (runtime.js), `__pySetBinop` (operators.js) |
| NB1, B1 accessor arm (silent, found by the sweep) | a class attribute named like a representation STORAGE accessor (`size`, `length`, `byteLength`, `byteOffset`, `buffer`, array `length`, complex `real` / `imag`) cannot be aliased like a method (a property read cannot tell the runtime from Python): refused LOUDLY at class creation / assignment | `__pySubJsAccessorsOf` (computed from the prototype chain) |
| NB2 (silent) the `MatchLiteralIdentity` `===` row | deleted (with the fact-only licensing helper); every literal but None / True / False compares through `__pyMatchEq`; for a str / safe-range int literal on the subject temp its two fast exits are emitted inline | `emit_match_eq` / `__pyMatchEq` |
| NB3 (silent) `.Nf` numbered objects without `__format__` | `pyFixed` formats inline only an exact real number and the runtime's own real value classes (Fraction / Decimal); every other value is `format(x, ".Nf")` | `pyFixed` → `pyFormat` |
| NB4 (silent) kwargs through a user `__new__` | CPython's `type.__call__`: a builtin-subclass class takes the RAW call arguments and each callee binds them by its own signature (user `__new__`, user `__init__`, the builtin's own keyword rule); `list` / `dict` / `set` / `bytearray` type objects answer `__new__`; `bytes(source=, encoding=)` / `str(object=, encoding=)` / `complex(real=, imag=)` keywords | `__pyCalleeSig` (`__pysubctor__`) + `__pySubNew` / `__pySubCallArgs` / `__pySubHasUserInit` |
| NB5 (loud) in-place base calls recursed | THE in-place hook lookup skips the override on the object a builtin base call runs on (all 9 `__i*__` lookups); the base slots answer NotImplemented for another operand kind | `__pyIHook` (operators.js), `__pySubBaseDispatch` |
| NB6 (silent, new in d3fdf343) `complex()` ignored `__complex__` | CPython 3.14's `complex_new` argument protocol (str parse → TYPE `__complex__` → complex storage → one-arg float storage → `float(x)`; imag; a part combined only when it IS complex; keywords; arity) | `pyComplexOf` (`__pyComplexReal` / `__pyComplexImag`) |
| SF1 calling a generic alias | the alias is a JS FUNCTION calling its origin (every call shape works); `repr` / `==` / `hash` / dict key / `type()` / `__mro_entries__` through the `__pyalias__` brand | `__pyGenericAlias` |
| SF2 classmethods through an instance | the representation's classmethods get an instance forwarder; `pyDictFromkeys` forwards an instance receiver to its class's (user) `fromkeys` | `__pySubClassMethods`, `pyDictFromkeys` |

Backlog rows (`./corpus/backlog_v0.2.11.md`, tagged `feat/609c r2`): the JS-name leak on a
method-call miss (a contract question: the shipped clones call JS array methods on lists), float / bytes /
complex literal patterns (parse error), `==` trusting a str ANNOTATION, complex `__format__` with a spec,
Fraction / Decimal `__format__`, format message names, plain `xs += R()` with `__radd__`, `__toComplex`'s
shape test, the carried SF3-SF6 rows, builtin-subclass `__dict__` / `vars()`.

### SPOTs: RED on d3fdf343 → GREEN on r2 (`tests/pythscribe/test_609c_r2.py`)

`.scratch_r2/cmp.py --old` (d3fdf343 binary + runtime) vs `py -3.14`, whole stdout; GREEN on r2 on BOTH
paths (`pyths run` and compile + node):

| SPOT | d3fdf343 | r2 | mutant (RED on r2, compile path) |
|---|---|---|---|
| nb1_set_dict_operators | RED (17 lines) | GREEN | `nb1_store_is_twin`, `nb1_dict_ior_twin` |
| nb1_dunder_priority | RED (12) | GREEN | `nb1_protocol_skipped` |
| nb1_sweep | RED (16) | GREEN | (rows of the NB1 / NB5 mutants) |
| nb2_match_eq | RED (3) | GREEN | `nb2_str_identity` |
| nb3_fixed_format | RED (44) | GREEN | `nb3_fixed_coerces` |
| nb4_ctor_kwargs | RED (19) | GREEN | `nb4_kw_positional` |
| nb4_builtin_kw_rules | RED (20) | GREEN | `nb4_kw_rule_off` |
| nb5_inplace_base | RED (28; RangeError) | GREEN | `nb5_hook_reenters` |
| nb6_complex_protocol | RED (49) | GREEN | `nb6_no_complex_hook` |
| sf1_sf2_alias_classmethods | RED (28) | GREEN | `sf1_alias_object`, `sf2_no_instance_forward` |
| accessor refusal (9 cases) | silent wrong values (`len(s)` a function) | LOUD refusal | `test_r2_accessor_refusal_mutant_goes_red` |

`pytest test_609c_r2.py`: 10 SPOTs × both paths + 11 mutants + 9 refusals + 1 refusal mutant, 31 passed.
Two r1 mutants retargeted to the rewritten authorities (`b6_fixed_skips_format`, `s1_no_classmethods`);
r1 27/27. Found during the build, not by a probe: `behavioral_differential` caught
`complex(8.0, 2.0)` (the #451 float box as the imag part) — fixed, row added to the NB6 SPOT.

### Gates (r2 head)

| Gate | Result |
|---|---|
| 609c EXIT set + r1 + r2 + a11 + 609a + stale-artifact (`pytest test_609c_r2 test_609c_r1 test_609c_differential test_609c_census test_609c_crossbuild test_609c_boundaries test_609c_v8 test_609a_differential test_a11_cheap test_boundary_refusals_a11 test_spine_2_7a_rebuilt_artifacts`, test-faults build rebuilt) | 493 passed (first pass: 491 + the census needing the 2 newest sites classified → classified, 2/2) |
| `cargo test -p pyths_codegen_js --release --no-fail-fast` | 1119 passed, 0 failed (incl. `inline_runtime_parity`, `subclass_shield_census`; three pins re-pinned for the declared NB2 lowering: `test_match_case_basic`, `test_match_case_or_pattern`, `test_match_or_and_param_capture_emit_shape`) |
| `node --test runtime/src/*.test.mjs` | 338 / 340 (the same two failures as r1: branded_repr B1/V3, fast_entries M2 pass 2 — identical on the d3fdf343 tree, verified by stash) |
| `crates/pyths_runtime/js/runtime.test.js` | 129 / 129 |
| `node tests/differential/run.mjs` (`PYTHS_ORACLE_PYTHON="py -3.14"`) | 2617 / 2617 |
| `gate_registry.py check` / `gen_fast_entries --check` / `check_dict_producers` | PASS / up to date / 0 violations |
| census `subclass_census.py check --mode hard --family all` | GREEN, 2668 sites (31 new r2 sites classified, 37 machinery (c)); selftest RED as required |
| byte identity `subclass_baseline.py check` | identical 648, registration-only 394, i10-dataclass-hash 33, r1-semantic 20 (r1's 15 + the five str-literal `match` modules whose `===` row is gone, reverted structurally by `strip_r1`, which now also reverts the inline fast-exit form), fact-set 1, DIFFERS 0; registration 1095/1095; run 26/26 |
| `bash scripts/branded_gate.sh` (`PYTHS_PREFIX_BIN` = the cached ad13ed20 build) | RED at the node-suite stage on the two pre-existing failures above (identical on d3fdf343); `branded_controls.mjs` refuses on the same pre-existing B1/V3 baseline; runtime-unit 129/129 and dict-producers 0 violations GREEN |
| not run (per the brief) | wasm_net, prod_exec |

### Corpus ratchet (five corpora, both paths, r2 head)

| corpus | js | diverge | ratchet |
|---|---|---|---|
| micropython (578) | match 438, refuse 121, crash 18, deviation 1 | 0 | RATCHET: OK (baseline exact) |
| rustpython (212) | match 48, refuse 161, crash 3 | 0 | OK |
| nuitka_basics (60) | match 29, refuse 30, diverge 1 | 1 | OK |
| p2w_golden (104) | match 102, refuse 2 | 0 | OK |
| autotester (47) | pass 45, compile_fail 2 (2328 / 2363 rows) | 0 | OK |

0 lost matches; diverge 0 / 1 / 0 / 0 / 0 (= main = r1).

### Perf

Host under heavy concurrent load (Livermore A/A-style control below). In-program timer (ms, median of 7
inner rounds), outer rounds alternated across binaries.

Plain (no builtin subclass in the program; 7 outer rounds; the longer-loop cells `f3` for set / match):

| cell | main | d3fdf343 | r2 | r2/main | r2/d3f |
|---|---|---|---|---|---|
| set_or (16k × 50∪50) | 386 | 400 | 365 | 0.95 | 0.91 |
| set_and_sub_xor (12k × 3) | 659 | 609 | 626 | 0.95 | 1.03 |
| set_cmp | 24 | 25 | 23 | 0.96 | 0.92 |
| set_ior | 230 | 250 | 244 | 1.06 | 0.98 |
| dict_or_ior | 136 | 143 | 130 | 0.96 | 0.91 |
| list_iadd | 13 | 11 | 12 | 0.92 | 1.09 |
| fmt_fixed (`.2f` / `.1f`) | 193 | 204 | 202 | 1.05 | 0.99 |
| fmt_spec | 182 | 153 | 156 | 0.86 | 1.02 |
| mk_complex | 33 | 33 | 30 | 0.91 | 0.91 |
| match_str (800k) | 152 | 165 | 132 | 0.87 | 0.80 |
| match_int (800k) | 117 | 133 | 106 | 0.91 | 0.80 |
| in_dict | 53 | 64 | 54 | 1.02 | 0.84 |
| method_call | 179 | 174 | 182 | 1.02 | 1.05 |

Loaded (a list / str / set / dict subclass exists; main cannot run it): r2 / d3fdf343 = set_or 0.96,
set_and_sub_xor 0.89, match_str 1.12, match_int 0.84 (f3), set_cmp 0.86, set_ior 0.90, dict_or_ior 1.05,
fmt_fixed 0.97, mk_complex 0.81, method_call 0.95. Two r2 fixes for perf found by this measurement:
`match` (the `__pyMatchEq` call for every str literal measured 1.43x → its fast exits inline, 0.80x) and
`complex()` (the protocol on plain numbers 1.37x → a plain-number exit, 0.91x); `__pyDictIor` passes the
fast entry's shared empty keyword record.

Livermore (24 JS kernels, `livermore_ab.py --rounds 3`): r2 vs d3fdf343 TOTAL 0.942 (worst shown k21
1.11). vs main the host noise dominates: r2 1.084 / 1.089 / 0.832 in three windows, while the CONTROL
d3fdf343-vs-main in the same window read 1.266 (k20 3.36x); r2 touches no numeric hot path (the set /
dict / complex / format / match / in-place-hook arms only).

## r3 fix (review `reviews/609c_r3_check_fable.md`; the last fixes before the merge) + merges of main 709f35a3 and fee014b5

### R3-B1 (silent, new in 59e92eeb): a builtin LEFT operand's slot vs a non-subtype right's reflected method

ONE rule in operators.js — CPython's `binary_op1` / `do_richcompare`: `__pyProperSub` (builtin-aware
subtype test), `__pyLeftSlotFamily` (binary operators, in `__pyBinDunder`), `__pyLeftCmpTakes` (pyEq / pyNe /
pyLt / pyLe / pyGt / pyGe), `__reflFirst` on the same test. Sweep: `KG_CONSULT_609c.md` "## r3 fix".

| SPOT (`tests/pythscribe/test_609c_r3.py`) | 59e92eeb (both paths) | r3 (both paths) | mutant (RED on r3) |
|---|---|---|---|
| r3b1_slot_priority (82 operator / comparison rows + 5 in-place: set / frozenset / dict / list / tuple / str / numbers, the subtype controls, the numeric twins of review backlog 1) | RED (35 lines) | GREEN | `r3_binary_slot_off`, `r3_cmp_slot_off` |
| r3b1_review_repro (the reviewer's repro verbatim, sets printed sorted) | RED (6 lines) | GREEN | `r3_subtype_by_instanceof` |

`pytest test_609c_r3.py test_609c_r2.py test_609c_r1.py`: 63 passed (r3: 2 SPOTs × both paths + 3 mutants).

### P1 (perf): match cross-kind literal / subject pairs

One more sound exit, inline and in `__pyMatchEq` (a str never equals a number); semantics pinned by
`nb2_match_eq` (cross-kind rows added). In-program timer, ms median, 7 outer rounds alternated; main =
the fee014b5 build, 59e92eeb = the r2 build, r3 = the final merged build:

| cell (400k iterations) | main | 59e92eeb | r3 | r3/main | r3/59e92eeb |
|---|---|---|---|---|---|
| int subjects vs str cases | 111 | 168 | 97 | 0.87 | 0.58 |
| str subjects vs int cases | 83 | 196 | 72 | 0.87 | 0.37 |
| mixed str / int literals and subjects | 152 | 170 | 112 | 0.74 | 0.66 |
| same-kind str | 97 | 95 | 98 | 1.01 | 1.03 |
| same-kind int | 72 | 72 | 76 | 1.06 | 1.06 |

Set operators (16k / 12k loops): set_or 0.77x main / 0.94x 59e92eeb, set_and_sub_xor 0.77 / 0.97; match_str
0.96 / 1.09, match_int 0.91 / 0.89 (800k loops).

Livermore (24 JS kernels, `--rounds 3`): r3 vs 59e92eeb TOTAL 0.950 (worst k16 1.12) — no r3 cost; r3 vs
main TOTAL 1.092 (worst k09 1.52, k13 1.42), the same host-load band r1 / r2 measured (r2: d3fdf343-vs-main
read 1.266 in one window, k20 3.36x); r3 touches no numeric hot path.

### Merges

`git merge --no-ff main` twice (709f35a3, then fee014b5 when main moved on): conflicts and their
resolution in the two merge commits and KG_CONSULT "## r3 fix". Follow-ups: the boundary unit test re-based
on the two classes that still refuse; census: 54 merged-in sites classified (2743 sites, GREEN); the bigint
conversion allowlist: 8 stale rows removed; the rustpython TRIAGE rows re-attributed for main's two-sided
TRIAGE ratchet (10 programs refused by `import platform` / `unittest` / `eval` / `.__dict__`, formerly under
the lifted builtin-subclass row on main); the byte-identity baseline recaptured from the merged-main build.

### Gates (final merged tree)

| Gate | Result |
|---|---|
| 609c EXIT set + r1 + r2 + r3 + a11 + 609a + stale-artifact (test-faults rebuilt) | 500 passed |
| `cargo test -p pyths_codegen_js --release --no-fail-fast` | 1123 passed, 0 failed (after the allowlist fix: 1122 + `bigint_conversion_census` 2/2) |
| `node --test runtime/src/*.test.mjs` | 344 / 344 (the two former known failures are gone with main's fixes) |
| `crates/pyths_runtime/js/runtime.test.js` | 129 / 129 |
| `node tests/differential/run.mjs` (py -3.14) | 2728 / 2728 |
| gate_registry / gen_fast_entries --check / check_dict_producers | PASS / up to date / 0 violations (38 files) |
| census `--mode hard --family all` | GREEN, 2743 sites |
| `bash scripts/branded_gate.sh` | BRANDED-GATE: PASS, 11/11 controls RED (the ad13ed20 prefix compiler built into target-prefix/) |
| byte identity `subclass_baseline.py check` (baseline recaptured from merged main) | identical 664, registration-only 402, i10-dataclass-hash 33, r1-semantic 20, fact-set 1, DIFFERS 0; registration 1119/1119; run 26/26 |
| not run | wasm_net, prod_exec |

### Corpus ratchet (five corpora, final merged tree)

| corpus | js | diverge | ratchet |
|---|---|---|---|
| micropython (578) | match 447, refuse 112, crash 18, deviation 1 | 0 | OK (baseline exact) |
| rustpython (212) | match 48, refuse 161, crash 3 | 0 | OK (after the TRIAGE re-attribution) |
| nuitka_basics (60) | match 29, refuse 30, diverge 1 | 1 | OK |
| p2w_golden (104) | match 102, refuse 2 | 0 | OK |
| autotester (47) | | 0 | OK |

0 lost matches; diverge 0 / 0 / 1 / 0 / 0.
