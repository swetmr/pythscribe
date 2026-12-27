# RustPython `extra_tests/snippets` — third-party test programs (MIT)

Source: https://github.com/RustPython/RustPython, `extra_tests/snippets/*.py`, pinned at commit
`afad92bf1b78e33c53b9018fef31233cefcb5225`. Copyright (c) 2026 RustPython Team; MIT licence,
`LICENSE` verbatim at the pin. `testutils.py` is the snippets' own support module, vendored verbatim
(sha256-pinned) and compiled alongside every program with the same target.

**Use: self-checking programs.** Each snippet asserts its own results, so it passes under CPython by
construction; a subject `AssertionError` is scored `diverge` (the self-check caught a wrong value),
any other throw after a correct stdout prefix `crash`. Snippets that fail under CPython 3.14.7 itself
are dropped at vendor time and recorded (`MANIFEST.json` `excluded`: `oracle_fails`,
`oracle_pre_execution`, `oracle_timeout`; plus two timing-dependent snippets that failed under CPython
under parallel load, `oracle_nondeterministic`). 231 candidates → 212 vendored.
Run by `tests/conformance/harness.py rustpython`; triage in `TRIAGE.md`.
