# Transcrypt `__pragma__` audit (v0.2.10 plan §3 A.11a; plans/PLAN_generic_corpus.md §1)

**Question.** The 47 ported Transcrypt testlets still carry Transcrypt `__pragma__` directives. If
PythScribe honoured one (raw JS via `js`, JS operators via `noopov`, …) differently from the shim's
no-op, a testlet would run a *different program* on each side, and a pass could certify agreement with
Transcrypt-style semantics instead of Python. This audit records every occurrence, what PythScribe
actually does with it (probed on the shipped binary), and the exclusion decision.

## Result

- **Exclusion list: ∅.** Pinned in `corpus.json` `excluded_testlets` (`{}`) and reviewed with this file.
- **PythScribe gives `__pragma__` no meaning.** `grep -i pragma crates/ runtime/src` finds only
  `emit.rs` `emit_class_body` dropping bare class-body expression statements (pinned by
  `integration_test.rs::test_class_body_expression_statements_dropped`) and `emit.rs:3127`
  (sourceMappingURL slicing, unrelated). There is no parser or resolver special case and no name mangling.
- **Both sides run the identical source.** `autotester_shim.py` (sha-pinned in MANIFEST `pinned`) is
  prepended to BOTH the CPython and the PythScribe input and defines `def __pragma__(*args): return None`.

## PythScribe's handling, per scope — probed (`pragma_probe.py`, shipped `pyths run` vs CPython 3.14.7)

Every kind the testlets use (`opov noopov kwargs nokwargs jsiter nojsiter iconv tconv docat gsend endif
ecom noecom skip noskip js`; `js` as `('js', '{}', 'console.log("RAWJS")')`):

| Scope | CPython | PythScribe (pyths 0.2.9 @ f9006f0c) | Verdict |
|---|---|---|---|
| module level, user-bound recording `__pragma__` | records all 16 calls | records all 16 calls, **identical stdout**; the raw-JS string is never executed | CPython-faithful (an ordinary call) |
| function level, same | same | identical stdout, no raw JS | CPython-faithful |
| class body, same | records all 16 calls | **records none** (`[]`, rc 0): the class-body expression statement is dropped | **divergence: the class-body-drop root class** (filed as #535; no autotester testlet exhibits it; cited in `nuitka_basics/TRIAGE.md` for ExtremeClosureTest + LateClosureAssignmentTest); independent of pragmas |
| module level, UNBOUND | rc 1 `NameError: name '__pragma__' is not defined` | rc 1, `ReferenceError` naming `__pragma__`, no stdout | loud on both sides |
| class body, UNBOUND | rc 1 `NameError` | **rc 0, prints `after`** (statement dropped) | silent — same root class. **Caveat:** "unbound → loud" holds at module/function level ONLY |

**Paired negative control** (the honouring-compiler simulation: `pragma_probe.probe(honour=True)` and
the pytest SPOT): the emitted `__pragma__("js", "{}", …)` call is replaced by its raw JS before node
runs. Stdout then prints `RAWJS` and **stops matching CPython**, so the SPOT goes RED. A future compiler
change that starts honouring `js` is caught by the SPOT rather than silently absorbed.

**Handling, made explicit:** `__pragma__` is an ordinary Python identifier. User-bound, it is an
ordinary call (CPython semantics); unbound at module/function level, it is a loud runtime error. It is
never a compile-time switch and never raw-JS injection. A compile-time no-op would itself diverge from
CPython (NameError), and a compile refusal would break the shim, so "plain identifier" is the only
CPython-faithful choice. The class-body caveat above is the class-body-drop bug, filed separately; it is
not a pragma semantic.

## Why no testlet is excluded (the decision rule)

EXCLUDE a testlet iff a pragma it carries can make the program the subject runs differ from the program
CPython runs. Both sides execute the same text with `__pragma__` bound to the same Python no-op, and
pyths has no pragma lowering, so no kind can switch semantics:

| Kind(s) | Transcrypt meaning | Why it cannot change the subject's program |
|---|---|---|
| `opov`/`noopov` | operator overloading on/off (JS `+` vs `__add__` dispatch) | a call to the no-op; pyths always lowers operators to Python dispatch |
| `kwargs`/`nokwargs` | keyword-argument support on/off | no-op; pyths always binds keywords |
| `jsiter`/`nojsiter` | JS-style `for…in` over object keys | no-op; pyths always iterates Python-style |
| `iconv`, `tconv` | implicit / truthiness conversion | no-op; pyths always applies Python truthiness |
| `docat` | keep docstrings as `__doc__` | no-op |
| `gsend` | generator `send` support | no-op |
| `endif` | end of Transcrypt conditional compilation | no-op (an orphan in the port) |
| `ecom`/`noecom`, `#?`, `'''?` blocks | executable comments | `#?` lines are comments and `'''?` blocks are string statements on BOTH sides; the harness `honour:` control proves a subject that honoured them would go RED |
| `skip`/`noskip`, `#__: skip` | skip code under Transcrypt | comment-form only in the port, so comments on both sides |
| `js` | insert raw JavaScript | a no-op call (the raw string is data); the SPOT control proves raw-JS injection would go RED |

Class-body occurrences (8 calls in 3 testlets: `arguments` class C, `method_and_class_decorators`
adecorator + MyClass, `operator_overloading` Functor) are dropped by pyths. They are calls to the no-op,
so they are effect-free on both sides: neutral here, and listed per row below.

## Guards (each with a paired RED control in `tests/pythscribe/test_conformance_harness.py`)

- **G-inv**: the harness recomputes this inventory (an AST walk for live calls by scope, plus a
  `tokenize` walk for comment forms) over the same bytes it hashes and feeds, and compares it to the
  pinned `pragma_inventory.json`. Control `--mutant pragma:<t>` → `PRAGMA inventory drift: <t>`.
  Detection is redundant with the sha pin; the value is the reviewed, machine-derived artifact this file
  is built from.
- **G-shim**: the shim is sha-pinned. Control `--mutant tamper:autotester_shim` → RED.
- **G-honour**: `--mutant honour:<t>` feeds the SUBJECT only (after the pin; the one deliberate post-pin
  subject-only edit) the testlet with `ecom` honoured → the differential goes RED.
- **G-spot**: the probe above, with its honouring-compiler control.

## Occurrences (machine-derived from `pragma_inventory.json`: 22 testlets, 53 rows)

`Check lines in region` counts the `autoTester.check(` calls between an opening kind and its closing
counterpart (region kinds only). A region's checks are exactly the ones a pragma-honouring compiler
could change — and none does, per the rule above.

| Testlet | Kind | Scope | Occurrences | Check lines in region |
|---|---|---|---|---|
| arguments | `kwargs` | live_class_body | 1 | 10 |
| arguments | `nokwargs` | live_class_body | 1 | - |
| arguments | `kwargs` | live_module | 1 | 10 |
| byte_arrays | `noopov` | comment | 2 | - |
| byte_arrays | `opov` | comment | 2 | 0 |
| callable_test | `noopov` | live_function | 1 | - |
| callable_test | `opov` | live_function | 1 | 0 |
| complex_numbers | `noopov` | live_function | 1 | - |
| complex_numbers | `opov` | live_function | 1 | 4 |
| data_classes | `opov` | comment | 1 | 17 |
| decorators | `kwargs` | live_function | 5 | 8 |
| decorators | `nokwargs` | live_function | 5 | - |
| decorators | `noopov` | live_function | 2 | - |
| decorators | `opov` | live_function | 2 | 2 |
| dict_comprehensions | `iconv` | live_module | 1 | - |
| dictionaries | `noopov` | live_function | 1 | - |
| dictionaries | `opov` | live_function | 1 | 2 |
| dictionaries | `iconv` | live_module | 1 | - |
| docstrings | `docat` | live_module | 1 | - |
| executable_comments | `ecom` | comment | 1 | 8 |
| executable_comments | `noecom` | comment | 1 | - |
| executable_comments | `noskip` | comment | 2 | - |
| executable_comments | `skip` | comment | 2 | 2 |
| executable_comments | `'''?` | ecom_block | 4 | - |
| executable_comments | `#?` | ecom_line | 4 | - |
| executable_comments | `ecom` | live_function | 1 | 8 |
| executable_comments | `noecom` | live_function | 1 | - |
| executable_comments | `#__: skip` | skip_comment | 2 | - |
| extended_slices | `opov` | live_function | 1 | 0 |
| general_functions | `endif` | live_function | 1 | - |
| indices_and_slices | `noopov` | live_function | 1 | - |
| indices_and_slices | `opov` | live_function | 1 | 6 |
| iterators_and_generators | `gsend` | live_function | 1 | - |
| metaclasses | `jsiter` | live_function | 1 | 0 |
| metaclasses | `nojsiter` | live_function | 1 | - |
| method_and_class_decorators | `kwargs` | live_class_body | 1 | 0 |
| method_and_class_decorators | `nokwargs` | live_class_body | 1 | - |
| method_and_class_decorators | `noopov` | live_class_body | 1 | - |
| method_and_class_decorators | `opov` | live_class_body | 1 | 0 |
| method_and_class_decorators | `kwargs` | live_function | 1 | 0 |
| method_and_class_decorators | `nokwargs` | live_function | 1 | - |
| module_cmath | `opov` | live_module | 1 | 24 |
| module_collections | `jsiter` | comment | 1 | 0 |
| module_collections | `nojsiter` | comment | 1 | - |
| module_datetime | `opov` | comment | 1 | 54 |
| operator_overloading | `kwargs` | live_class_body | 1 | 0 |
| operator_overloading | `nokwargs` | live_class_body | 1 | - |
| operator_overloading | `noopov` | live_function | 4 | - |
| operator_overloading | `opov` | live_function | 4 | 27 |
| operator_overloading | `kwargs` | live_module | 1 | 0 |
| operator_overloading | `nokwargs` | live_module | 1 | - |
| proxies | `js` | live_function | 1 | - |
| truthyness | `tconv` | live_module | 1 | - |
