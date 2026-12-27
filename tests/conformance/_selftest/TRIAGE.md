# _selftest — triage of every non-match row

Corpus: the harness's own self-test fixture (5 programs; not an external corpus). Subject pyths 0.2.9 @ dev f9006f0c; oracle CPython 3.14.7; run by `tests/conformance/harness.py _selftest`. Non-match rows by status (first path): none (raise_context matches since excm46's exception context).

Rules (enforced by the harness, not by this prose): every `diverge`/`exc_msg`/`crash`/`ps_runtime` row is named in the **Programs** cell (last cell, comma-separated, exact) of a row whose **Issue** cell carries an `#N`; a compile-time refusal (`refuse`/`compile_fail`) may instead carry a `boundary:<class>` registered in the table at the end. `offwasm` (ran correctly off WASM) needs no row. Fixing a row moves its baseline: re-capture in the same PR.

## Issues (bugs: silent-wrong and loud)

| Root class | Issue | Programs |
|---|---|---|

## Boundary classes

| Class | Definition |
|---|---|
| boundary:unsupported-builtin | a builtin PythScribe refuses at compile time with `builtin 'X' is not supported yet` (locals/globals/exec/eval/compile/__import__/hash/memoryview/open); ahead-of-time compilation has no runtime namespace or evaluator |
| boundary:parse | the parser rejects syntax outside the admitted grammar (metaclass keyword in a class header, parenthesised with-items, t-strings, some string prefixes/escapes, annotated targets) with a diagnostic |
| boundary:future-feature | an unsupported `from __future__` feature (barry_as_FLUFL) is refused at compile time |
| boundary:import-collision | an import shape ES modules cannot express (two imports binding one name; a submodule import after the package is bound) is refused at compile time |
