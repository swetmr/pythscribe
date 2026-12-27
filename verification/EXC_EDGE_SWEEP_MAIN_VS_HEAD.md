# Exception edge sweep: main vs head classification (C4 round 3, 2026-11-05)

Generator: `verification/exc_propagation_edge_sweep.py` (a leg of every full `exc_propagation_shipped_binding.py` run).
Oracle: CPython 3.14.7 (`py -3.14 -I -X utf8`), running the same generated source with `wasm` as the identity.
Binary: `pyths` release build of this branch (`cargo build --release -p pyths_cli`, worktree target).

## Main vs head

| | main `d9a2a51a` | head `cloud/c4-exc10` |
|---|---|---|
| compiler + runtime sources | identical: `git diff --quiet d9a2a51a HEAD -- crates runtime pythscribe Cargo.toml Cargo.lock` exit 0 | |
| tree the sweep ran in | `git archive d9a2a51a` (verification, runtime, pythscribe, the two crates' sources) + this generator | this worktree |
| cells / rows | 4320 / 7740 | 4320 / 7740 |
| ok / known-red / fail / stale | 6339 / 1401 / 0 / 0 | 6339 / 1401 / 0 / 0 |

`exc_propagation_edge_sweep.py --compare main.json head.json`:
`MAIN-VS-HEAD unchanged=7740 fixed=0 intended=0 REGRESSION=0 new=0 dropped=0`.
No row changed: there are no fixed, intended or REGRESSION rows to classify. This branch changes no compiler or runtime
file, so the sweep cannot move on it. Its job is the ratchet: a later compiler change that moves a row shows here.

**Round 4 (2026-11-05, Fable C4 r3 fixes).** The generator now compares the `raise ... from` path's cause
(`type(e.__cause__).__name__` and `repr(e.__cause__)`) in the catching probe, at `pyths run` and on the server, and adds
the in-run `stale-pin` control. Re-run in a `git archive 0d473986` tree (origin/main; `git diff d9a2a51a 0d473986 -- crates
runtime pythscribe Cargo.toml Cargo.lock` is empty) and at head, the same release binary and generator:
`SWEEP cells=4320 rows=7740 ok=6339 known-red=1401 fail=0 stale=0` on both;
`MAIN-VS-HEAD unchanged=7740 fixed=0 intended=0 REGRESSION=0 new=0 dropped=0`.
The cause equals CPython's (`ValueError|ValueError('c')`) on all 720 compared `from` rows (240 catching glue + 480
`pyths run`; 0 server rows: `raise ... from` is not WASM-admitted, so every `from` cell takes the JS route). 104 pins of
`from` rows were re-recorded: each is the SAME pre-existing divergence with the correct cause appended (60 S1, 44 S3;
84 `pyths run`, 20 glue), identical on main. No new divergence.

The existing binding rows (`exc_propagation_shipped_binding.py`, main's script in the main tree versus head's) are compared
in the round-3 report. Head's direct rows add `raise K("")` (and pin its pre-existing glue message `Name: `, class S5 below).

## The 1401 KNOWN-RED rows: five pre-existing defect classes

Every pinned row falls into one of these classes (no unclassified row). All are on main. The pins hide nothing NEW:
S2 IS the existing M16 / #585 KNOWN-RED on H1's server arm (today's server names a user class as a generic `Exception`;
the binding already pins `esc-user` / `esc-two` for it). S1, S3, S4 and S5 are payload/format rows outside the model,
which binds the escaping CLASS and not the payload (and S3's inline `pyths run` host is not a `HostArm`). For every
builtin class at the glue and the server, the escaping class equals CPython's on all rows (0 mismatches).

| Class | Rows | Hosts | What differs (CPython 3.14.7 vs shipped) | Severity |
|---|---|---|---|---|
| S1 | 654 | every route | A source escape `"\ud800"` (a lone surrogate) is compiled as the 6-character text `\ud800`. `str(e)` reads `\ud800` where CPython has the one code unit. | silent wrong value (lexer/codegen string escapes; not exception-specific) |
| S2 | 243 | server | A user exception class raised in a WASM kernel surfaces as a generic `Exception("fN: custom exception (WASM error code 1xx) ...")`. CPython raises `U_K`, an instance of `K`. | the existing #585 contract (Lean M16 `serverTodayW`) |
| S3 | 264 | `pyths run` | A caught `TypeError` (and a user subclass of it) has `isinstance(e, Exception) == False` and `e.args is None`, and `None` leaks as JS `null`: `TypeError(None)` reads `str(e) == 'null'` and `repr(e) == "TypeError('null')"` (CPython: `'None'`, `TypeError(None)`). The `js+wasm` glue's JS route is correct on the same cells. | silent wrong value (the inline runtime maps TypeError to the native JS TypeError) |
| S4 | 162 | glue (WASM route), server | `raise K(42)` drops the argument (`K()`, glue `K`). `raise K("a", 1)` keeps only the first (`K('a')`, glue `K: a`). | silent wrong payload (the WASM raise keeps only a str literal argument) |
| S5 | 78 | glue (WASM route) | The bridge writes `${name}: ${raw}`. So `K("")` reads `K: ` where CPython's line is `K`, and `KeyError("m")` reads `KeyError: m` where CPython has `KeyError: 'm'`. Also covers KeyError non-BMP / NUL / combining. | message format (the pre-existing binding pin, now across the catalogue) |

The glue has two conventions, one per route. Each is bound to its own CPython twin:
- a WASM-routed raise is the bridge's `Error(name)`, whose `message` is CPython's exception line;
- a JS-routed raise is the runtime's exception object, whose `message` is `str(e)`.

So a function's `e.message` changes form when its admission changes. That is recorded as an open contract question, not
decided here.

## Paired controls (in-run, every full sweep)

- `empty-msg-bare`: the r2 generator defect replanted, with the shipped `K("")` cells generated as bare `K`. Result:
  `129/129 required rows RED, 140/158 in all`. The 18 that stay green are JS-route escaping rows, where `str(e)` is `""`
  either way.
- `observable-dropped`: `args` deleted from the expected side. Result: `1509/1509 args-comparing rows RED`.
- `row-dropped`: one class removed. Result: `coverage: 216 generated cell(s) missing`.
- `stale-pin` (round 4): one GREEN row per observed host planted into the pins, plus a pin naming no generated row, through
  the run's own verdict. Result: `3/3 planted GREEN pins STALE` + the unobserved pin FAIL.
- the cause check (round 4): the `from` rows must carry CPython's cause in their expected value. Result: `720 from rows`.
