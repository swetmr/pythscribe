# autotester — triage of every non-match row

Corpus: Transcrypt autotester testlets (47, `pyths run` path). Subject pyths 0.2.9 @ dev f9006f0c; oracle CPython 3.14.7; run by `tests/conformance/harness.py autotester`. Non-match rows by status (first path): compile_fail 2 (metaclasses, proxies), diverge 0.

Rules (enforced by the harness, not by this prose): every `diverge`/`exc_msg`/`crash`/`ps_runtime` row is named in the **Programs** cell (last cell, comma-separated, exact) of a row whose **Issue** cell carries an `#N`; a compile-time refusal (`refuse`/`compile_fail`) may instead carry a `boundary:<class>` registered in the table at the end. `offwasm` (ran correctly off WASM) needs no row. Fixing a row moves its baseline: re-capture in the same PR.

## Issues (bugs: silent-wrong and loud)

| Root class | Issue | Programs |
|---|---|---|
| LINC inclusion table: a standard-library name evicted for a measured wrong cell (PLAN_LINC C-2 first, LINC_INT_status Decision 3) is refused with its `LINC:A` key (`cmath.rect`, `itertools.groupby`; reviewed in sweep18b A25) | #527 | module_cmath, module_itertools |

## Refusal boundary (recorded, loud, by design)

| Refusal | Boundary | Programs |
|---|---|---|
| a class body defining `__new__`/`__setattr__`/`__delattr__`/`__getattribute__`/`__set_name__`/`__init_subclass__`/`__class_getitem__`/`__get__`/`__set__`/`__delete__`; a read or write of `__dict__`/`__code__`/`__defaults__`/`func_defaults`/`__kwdefaults__`/`__annotations__`/`__closure__`/`__globals__` or a store/del of `__class__`; `super(...)` used as a value (any position other than the base of `super().attr` / `super().m()`) | boundary:object-model-dunder | proxies |
| the parser rejects syntax outside the admitted grammar (metaclass keyword in a class header, parenthesised with-items, t-strings, some string prefixes/escapes, annotated targets) with a diagnostic | boundary:parse | metaclasses |

Recorded limit (plan r2 B1b): the transcript scorer's `ps_runtime` does not distinguish a wrong transcript prefix before the throw; since `ps_runtime` requires an `#N`, such a row cannot be parked, and applying the stdout prefix algebra to the transcript is a follow-up.

## Boundary classes

| Class | Definition |
|---|---|
| boundary:object-model-dunder | a class body defining `__new__`/`__setattr__`/`__delattr__`/`__getattribute__`/`__set_name__`/`__init_subclass__`/`__class_getitem__`/`__get__`/`__set__`/`__delete__`; a read or write of `__dict__`/`__code__`/`__defaults__`/`func_defaults`/`__kwdefaults__`/`__annotations__`/`__closure__`/`__globals__` or a store/del of `__class__`; `super(...)` used as a value (any position other than the base of `super().attr` / `super().m()`) — refused at compile time, `boundary.rs` B3, v0.2.10; lifted in v0.2.11 (#609). `__mro__`/`__bases__` reads and `super().m()`/`super(C, self).m()` stay admitted (609c M2: a builtin subclass's `__new__` is admitted, I3) |
| boundary:coroutine-as-value | in a module that drives coroutines with `.send()`/`.throw()`/`.close()` (coroutine protocol mode, the B4 evidence: an un-awaited `async def` call reaching the protocol directly, through a name or through a parameter), an `await` / `async for` inside a comprehension or generator expression of a coroutine function — refused at compile time, `boundary.rs` B4 residual; the coroutine protocol itself (`send`/`throw`/`close`, `await` delegation, `types.coroutine`, `cr_*`) was LIFTED by 609b (#609) |
| boundary:unsupported-builtin | a builtin PythScribe refuses at compile time with `builtin 'X' is not supported yet` (locals/globals/exec/eval/compile/__import__/hash/memoryview/open); ahead-of-time compilation has no runtime namespace or evaluator |
| boundary:parse | the parser rejects syntax outside the admitted grammar (metaclass keyword in a class header, parenthesised with-items, t-strings, some string prefixes/escapes, annotated targets) with a diagnostic |
| boundary:future-feature | an unsupported `from __future__` feature (barry_as_FLUFL) is refused at compile time |
| boundary:import-collision | an import shape ES modules cannot express (two imports binding one name; a submodule import after the package is bound) is refused at compile time |
