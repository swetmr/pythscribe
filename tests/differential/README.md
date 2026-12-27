# tests/differential: the CPython differential and THE shared validation toolkit

- `run.mjs` + `corpus.d/` (+ `cpython_corpus.json`): THE corpus runner and row store. Every row is compiled by
  `pyths compile`, run on the package runtime, and its `repr` compared with CPython 3.14.7's; `corpus.d/MANIFEST.json`
  is the ratchet (exact row counts, listed `_xfail` / `_skip` rows). `node run.mjs --list-rows <out.json>` writes the
  rows the ratchet validated and runs nothing (the toolkit reads the corpus only that way).
- `rewire.mjs`: THE import rewiring of a compiled program (bare `pyths-runtime` specifiers -> a tree's `runtime/`).
- `diffkit/`: THE shared validation toolkit (`plans/PLAN_DIFFKIT.md`). Validation is the compiler's own test suite:
  a branch adds a GENERATOR; it never writes its own observer, comparator, coverage gate, mutant runner or perf
  statistic. `python3.14 tests/differential/diffkit --help` lists the commands.

## The toolkit in one paragraph
Every side of every row is observed by THE exact judge (`tests/sweep_judge/`, nanprop's close-out): CPython through
`observe_call`, the JS lanes through the judge's in-program observer (node preloaded with `v8_observe.mjs`), compared
only by `sweep_judge.compare` (the observed type at every depth, IEEE bits incl. the NaN sign, full `repr` / `str`,
`==` self, hash, the missing-value kind, an exception's type, FULL message, args and cause / context). A program's OWN
stdout (what its setup or expressions print) is a judged record of its own, `<first case id>#stdout`, on every side,
as run.mjs compares a row's whole stdout. Ids are unique
at generation, in every program's output and in every results file, or the run fails closed. A main-vs-head comparison
keys on the UNION of (id, lane): a row missing on either side, an empty comparison and a changed row that is neither a
fix nor a declared intended change are RED. Every child runs under `tests/conformance/spawn.run_capped`.

**Execution is observed, never inferred (round 2).** Each case line in a program is followed by an EXECUTION MARKER
statement (`dk!<id>`); a case counts as executed on a side only when that side printed exactly one observation line
AND its marker. Every executed observation also carries `proc`: the side's PROCESS outcome (`ok`, or the exit status
and first error line, plus every error a Python side survived with exit 0: an exception in an atexit callback, a
`__del__` (also at interpreter finalization) or a thread). Round 3: those come from CPython's OWN report on stderr
(`Exception ignored ...` / `Exception in thread ...`, read on every exit status). Round 4: ONE parser
(`stderr_reports`) reads the stderr of EVERY stage of EVERY side (CPython, the wasm lane, `pyths run`, `pyths compile`,
`rewire`, node), and each report is (phase, type, message): `<header> -> <type>: <message>`, with addresses and paths
normalized; an outcome longer than its cut keeps a digest of the whole text; the observer heads install no `sys.unraisablehook` / `threading.excepthook` (a Python
hook cannot report during finalization: Codex r2 B1). A program that installs its OWN unraisable hook, or replaces
`sys.stderr`, hides its reports from that channel: outside the toolkit's threat model. So a lane that never ran the expression (a compile refusal, a crash before the case) is
NOT-EXECUTED and RED, and a run that prints its rows and then crashes or exits nonzero differs from CPython (RED); a
CPython side that is not executed or not clean is an ORACLE-ERROR (RED). **The observers run no user code**: the
CPython observer, the JS lane's in-program observer and the V8 recorder read through type-exact slots only (an
exception's text is observed only when CPython computes it with no user code; otherwise `str` is
`<__str__ not invoked>|arg types=...` on every side, and the args' full structure is the `args` field). Round 3:
numpy / pandas values are read as LIBRARY values only when their type IS one of the imported library modules' classes
(identity, never a `__module__` name: Codex r2 B2; round 4: a class that is also a value of a builtin / standard-library
module's namespace is excluded by identity, and no `__module__` read decides admission), and the V8 recorder writes its
record with its own type-exact writer (`writeRecord`; `JSON.stringify` would dispatch an inherited `toJSON`: Codex r2
B3). Round 4: EVERY way a recorded V8 value leaves the process goes through the recorder's writer: `writeValue` (the
type-exact JSON writer: own data properties of plain objects and arrays, primitives; anything else throws) and `emit` /
`emitLine` (its text through the `process.stdout.write` captured at load). The JS lane's observation line is written by
`globalThis.__sweepJudgeEmit` (never the runtime's `json.dumps` / `print`); a runner that prints recorder records
imports `emit` from `tests/sweep_judge/v8_observe.mjs` and never calls `JSON.stringify` / `console.log` on them
(`tests/sweep_judge/record_paths.mjs` checks it; the W1 runner, which takes its spec as an ES module, never references
`JSON` at all).

Lanes (each row names its own):

| lane | what runs | tree it reads |
|---|---|---|
| `compile` | `pyths compile` + node over the package runtime (what `run.mjs` runs) | `<tree>/runtime/src` |
| `run` | `pyths run` (the inline runtime, inside the binary) | the binary |
| `wasm` | CPython importing the tree's `pythscribe`, the row's kernels decorated `@wasm(fallback="raise")`; a call the decorator's own resolution record does not show on the `wasm` lane is `<not-compiled>`, never a pass | `<tree>/pythscribe` |
| `routed` | CPython importing the tree's `pythscribe`, for rows about the data engine's ROUTE to the CPython oracle (`engine=wasm` on pandas / polars under an unsupported host-library version). A case counts only if, during it, the engine admitted at least one fallback, every admitted fallback's reason is a version reason, nothing crossed into a compiled kernel and a `WasmEngineFallbackWarning` was issued; otherwise it is `<not-routed>` (RED, never a pass). The setup reads `globals().get("_DK_ROUTED", False)` to spell an engine entry beside its engine="python" twin | `<tree>/pythscribe` |

## Adding a generator
A generator is a Python module with a `cases()` function that yields `diffkit.case(...)`:

```python
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # tests/differential
import diffkit

def cases():
    for i, e in enumerate(["(2**53 * 0)", "(-(2**53) * 0)"]):
        yield diffkit.case(f"X.{i:04d}", e,                 # a UNIQUE id (checked; a duplicate fails closed)
                           setup="import math\n",           # statements run before the expression
                           lanes=("compile", "run"),        # the lanes this row runs on
                           group="X",                       # rows of one group share ONE program per lane
                           label=f"X {e}")                  # shown in reports
```

`diffkit.case` also takes:
- `pins={lane: {"reason": "...", "obs": <the exact observation>}}`: a KNOWN divergence. The lane must still produce
  EXACTLY that observation (`run` replays it value for value); a pinned lane that now equals CPython is an XPASS (RED).
  The `obs` is an EXECUTED outcome (`kind` `value` / `raise`; `proc` absent or `ok`): a pin never matches a lane that
  did not execute the case. The one exception is a declared REFUSAL, `{"kind": "<refused>", "stage": <"pyths compile" |
  "pyths run" | "node" | "rewire" | "wasm" | "cpython">, "message": <the exact first error line>}`: it matches only that
  stage failing with exactly that message (a path under the run's work, temp, tree or binary directory written
  `<path>`, as the run records it; every other character exact), counts as `refused` (never `equal`), and a run whose
  case-lanes are all refused executed nothing (RED). When every case of a program declares the same refusal on a lane,
  the program's `#stdout` record carries it too (its process outcome must be exactly that refusal). A harness kind (`<program error>`, `<missing>`, ..) is refused as
  a pin at generation.
- `wasm=("kernel", ...)`: with the `wasm` lane, the top-level functions of `setup` to decorate.

Then:

```
# head vs CPython (exit 0 iff every (case, lane) equals CPython or matches its pin exactly)
python3.14 tests/differential/diffkit run --gen tests/differential/generators/<yours>.py [--out head.json]

# main vs head vs CPython: every changed row classified FIXED / INTENDED / REGRESSION
python3.14 tests/differential/diffkit sweep --gen <yours>.py --main-pyths <main>/target/release/pyths \
    --main-repo <main tree> [--intended intended.json] [--out-dir D]
# (or: `run --out` on each tree, then `compare main.json head.json`)

# the same comparison over the whole existing corpus (the "no regression vs main" gate)
python3.14 tests/differential/diffkit sweep --corpus --main-pyths ... --main-repo ... --expect-unchanged

# whole-function V8 coverage of named runtime functions, from your rows only
#   (it exits 1 FIRST if any generated row is red, not executed, refused or an oracle error: coverage measured over
#   rows that did not execute or did not match CPython is not evidence)
python3.14 tests/differential/diffkit coverage --gen <yours>.py --targets targets.json
#   targets.json: {"targets": [{"script": "runtime/src/operators.js", "function": "pyFloorDiv"}]}
#   (exactly `script` + `function`; there is no exemption, line range or changed-lines filter)

# the mutant table: committed anchor/replacement pairs, the row ids that kill each, RED on a survivor
#   (--out T.md also writes T.table.json; it refuses to overwrite the mutants file)
python3.14 tests/differential/diffkit mutants --gen <yours>.py --mutants mutants.json --out MUTANTS_<task>.md
#   mutants.json: {"mutants": [{"id", "file" (under runtime/ or pythscribe/: the `compile`, `wasm` and `routed` lanes re-run), "anchor" (unique in the file),
#                  "replacement", "reason"}]}

# perf statistics: samples per row; the class is COMPUTED from main's median ns/op (MICRO < 1 us: 1.20, else 1.075)
python3.14 tests/differential/diffkit perf samples.json
#   samples.json: {"rows": [{"id", "ops", "main_ns": [..], "head_ns": [..]}]}  (no class / label key)

# make the rows permanent corpus rows (only rows that equal CPython on the compile lane, unpinned)
python3.14 tests/differential/diffkit commit --gen <yours>.py --name <corpus name>
```

`intended.json` is `{"intended": [{"id", "lane", "reason", "obs": <the exact head observation>}]}`; an entry that
matches no changed row is stale (RED).

### A data-engine generator: `generators/version_route_relprep3.py`
The version route of the data engine (relprep3) on the `routed` lane: every entry of `engine.FALLBACK_ORACLE` that
reads a library x the edge-value catalogue as pandas / polars data x each entry's options and the caller's exception
state x the observables (the result's exact structure, what the callback was handed, the callback's exception state).
A pandas or polars result is projected to builtin values by ONE function of the setup (`shape`), identical on both
sides, and the judge reads every element. `version_route_relprep3.mutants.json` is its committed mutant table.
The catalogue is ONE table, read by two axes (relprep4): the data families, and the ARGUMENT paths
(a positional constant, a keyword constant, both) of every spelling that takes one. No constant is spelled outside
the catalogue; each is observed by value and by identity (`is`), for a callback that logs it and one that returns it.
Since relprep5 that table is not the generator's: it is the toolkit's shared catalogue (next section), and each axis
is checked against its REQUIRED kinds.

### The shared edge-value catalogue: `diffkit/catalogue.py` (`diffkit.catalogue`)
A generator that sweeps a surface with edge values takes them from here and keeps NO value table of its own
(relprep5; four review rounds found an axis a generator's own table lacked, the last one a `bytes` subclass that the
generator's completeness check could not miss because it read the same table).

- **Cells** (`cells(provides)`, `family(name, provides)`): every value of the agents' "Edge sweep" Values list as
  name -> expression over the names `SETUP` defines (put `diffkit.catalogue.SETUP` at the top of your setup). A cell
  that needs a library (`pd.NA`, `pd.NaT`) is included only when your setup provides it (`provides=("pandas",)`).
- **Required kinds** (`KINDS`): that Values list transcribed once as (kind id, predicate over an evaluated VALUE):
  `bytes-subclass`, `float-neg-nan`, `__hash__-set-to-None`, `set-empty`, ... The manifest names no cell; which kinds
  a cell is, is computed by evaluating it (`classify`, `cells_of`).
- **`check()`**: the catalogue is complete (every required kind is the computed kind of some cell), else a
  `DiffkitError` naming the kind. **`require(carried, provides, what)`**: an axis of YOUR generator carries every cell
  your setup can spell, and so every kind; else a `DiffkitError` naming the absent cells and kinds. Call it once per
  axis (each argument path, the data axis), with the set of cell names that axis really emitted.
- A value the rules gain is added HERE (a cell, and its kind in the manifest and in `RULES_KINDS` of the controls);
  every generator then carries it or fails to generate.

`int_boundary_569.py` (below) is a verbatim port of one value domain (the 2**53 boundary) and does not use it.

### Worked example: `generators/int_boundary_569.py`
n569's P3 axis (the 2**53 boundary, `pbt_int_repr_569.py` on cloud/n569-intrepr), ported: the case strings, ids and
order are n569's verbatim; the observer, the id protocol, the main-vs-head classification and the reports are the
toolkit's. Ported against the same two builds, its classification of every case equals the original sweep's
(`plans/PLAN_DIFFKIT.md` §7 has the run).

## The toolkit's own controls
`python3.14 -m pytest -q tests/differential/diffkit/test_diffkit_controls.py`: every historical reviewer witness
(duplicate ids, a filter matching nothing, a head-keys-only comparator, `1` vs `1.0`, the judge gaps, a lossy exception,
a filtered coverage gate, a rounded perf gate, an irreproducible mutant table) replayed against the toolkit, each RED,
and each toolkit rule weakened in place makes its control fail (`test_the_controls_bind_the_toolkit`). Round 2 (Codex
r1): a pin standing for a compile refusal, a late crash on Node and on CPython, an observation that ran a user
`__str__`, and a coverage run over unclean rows are each RED (`test_r2_*`); the judge's own self-test
(`tests/sweep_judge/test_sweep_judge.py`) holds the AST whitelists of all three observers and the counting
positions / hooks axes. Round 3 (Codex r2): a shutdown-time `__del__` error, a user class spelled `numpy`, an inherited
`toJSON` and a shadowing local / coercive operator in the V8 recorder are each RED (`test_r3_*`,
`test_the_v8_recorder_*`, `test_each_v8_writer_mutant_*`, `test_the_v8_whitelist_checker_mutants_*`).
relprep5 (Codex astra r4): the shared catalogue with the cells of ANY required kind removed, an axis with any one
cell left out, and a base-coerced twin of each subclass cell are each RED (`test_relprep5_*`); the kind manifest is
pinned against a second transcription of the rules' Values list (`RULES_KINDS`).

**The V8 recorder's whitelist** (`tests/sweep_judge/observer_hooks.mjs`) resolves every identifier to its lexical
BINDING (a local spelled like a captured intrinsic is a different variable) and allows a coercive operator (unary
`+` / `-`, arithmetic, relational, string `+`, a typed-array store, a computed key, a String method's receiver) only on
provably primitive operands (a parameter after its leading `typeof` guard). **Threat model:** the controls guard
ACCIDENTAL regressions and honest mistakes in generated programs and in the observers, not a hostile maintainer: an
edit that defeats the analysis itself (a rewritten resolver, `eval`, a program that installs its own unraisable
hook or patches the toolkit) is out of scope, by design.
