# nuitka_basics — triage of every non-match row

Corpus: Nuitka `tests/basics` @ a839ce06 (60 programs). Subject pyths 0.2.9 @ dev fix/a11-m (A.11 M batch merged with main @ 48c28a49, A.11 cheap batch); oracle CPython 3.14.7; run by `tests/conformance/harness.py nuitka_basics`. Non-match rows by status (first path): diverge 1, refuse 31. Merge note: ExtremeClosureTest is match on the M branch but refuse here -- the cheap batch's #592/#537 compile-time refusal of a `del` statement in a class body (the M branch's match is coincidental: it lowers `del b` to a JS class field and keeps the class attribute, a silent wrong value when no global `b` exists, e.g. `class Y: b = 1; del b; print(b)` prints 1 where CPython raises NameError).

Rules (enforced by the harness, not by this prose): every `diverge`/`exc_msg`/`crash`/`ps_runtime` row is named in the **Programs** cell (last cell, comma-separated, exact) of a row whose **Issue** cell carries an `#N`; a compile-time refusal (`refuse`/`compile_fail`) may instead carry a `boundary:<class>` registered in the table at the end. `offwasm` (ran correctly off WASM) needs no row. Fixing a row moves its baseline: re-capture in the same PR.

## Issues (bugs: silent-wrong and loud)

| Root class | Issue | Programs |
|---|---|---|
| JS codegen: class-body statements other than name = value are emitted inside the JS class (invalid JS) or silently dropped | #592 | AssignmentsTest, ExtremeClosureTest |
| Unsupported stdlib/unknown module imports compile clean, then fail at node load (ERR_MODULE_NOT_FOUND / missing export); should be a compile-time refusal | #536 | ExceptionRaisingTest32, InspectionTest_35, InspectionTest_36, ModuleAttributesTest, SlotsTest, ThreadedGeneratorsTest, TryExceptFramesTest |
| Codegen emits syntactically invalid JavaScript for some valid Python (SyntaxError / early ReferenceError at load) | #537 | AssignmentsTest, GeneratorExpressionsTest |
| Builtin names not bound at runtime: SystemExit, EOFError, MemoryError, GeneratorExit, OSError, __name__ ... -> ReferenceError | #538 | MainProgramsTest |
| Builtin container type identity & repr: a plain-object `{}` dict literal keyed by a non-str through a dynamic store stringifies the key (`({}, [])[0][1] = 2` prints `{'1': 2}`); with it, an unknown attribute read on a builtin type object is None (`type.__prepare__`) | #543 | ConstantsTest |

## Refusal boundary (recorded, loud, by design)

| Refusal | Boundary | Programs |
|---|---|---|
| a class body defining `__new__`/`__setattr__`/`__delattr__`/`__getattribute__`/`__set_name__`/`__init_subclass__`/`__class_getitem__`/`__get__`/`__set__`/`__delete__`; a read or write of `__dict__`/`__code__`/`__defaults__`/`func_defaults`/`__kwdefaults__`/`__annotations__`/`__closure__`/`__globals__` or a store/del of `__class__`; `super(...)` used as a value (any position other than the base of `super().attr` / `super().m()`) | boundary:object-model-dunder | BuiltinSuperTest, ClassesTest, DefaultParametersTest, FunctionObjectsTest, FunctionsTest, FunctionsTest32, InspectionTest, OrderChecksTest, TrickAssignmentsTest32 |
| an unsupported `from __future__` feature (barry_as_FLUFL) is refused at compile time | boundary:future-feature | FutureTest32 |
| an import shape ES modules cannot express (two imports binding one name | boundary:import-collision | BuiltinOverload |
| the parser rejects syntax outside the admitted grammar (metaclass keyword in a class header, parenthesised with-items, t-strings, some string prefixes/escapes, annotated targets) with a diagnostic | boundary:parse | ClassesTest32, WithStatementsTest |
| a builtin PythScribe refuses at compile time with `builtin 'X' is not supported yet` (locals/globals/exec/eval/compile/__import__/memoryview/open) | boundary:unsupported-builtin | BuiltinSuperTest, BuiltinsTest, ClassesTest, ClassesTest34, GlobalStatementTest, ImportingTest, ListContractionsTest, OrderChecksTest, YieldFromTest33 |
| an `import`/`from … import` of a CPython 3.14 standard-library module the runtime does not ship (the embedded `sys.stdlib_module_names`), or an interpreter-provided dunder module (`__main__`, the frozen `__hello__`), and a name or attribute a shipped module does not export (`from sys import nosuch`, `sys._getframe`) — refused at compile time naming the module (a coverage request, pythscribe-v3.x; #536 made it a compile-time refusal instead of ERR_MODULE_NOT_FOUND at load) | boundary:unsupported-stdlib | ExceptionRaisingTest32, GeneratorExpressionsTest, InspectionTest_35, InspectionTest_36, MainProgramsTest, ModuleAttributesTest, SlotsTest, ThreadedGeneratorsTest, TryExceptFramesTest |
| a str literal whose decoded value holds a lone surrogate (`\uD800`..`\uDFFF` by escape) is refused at compile time, naming the escape (`refusal:lone-surrogate-literal`, #603; docs/known-limitations.md D25) | boundary:lone-surrogate-literal | UnicodeTest |

## Boundary classes

| Class | Definition |
|---|---|
| boundary:object-model-dunder | a class body defining `__new__`/`__setattr__`/`__delattr__`/`__getattribute__`/`__set_name__`/`__init_subclass__`/`__class_getitem__`/`__get__`/`__set__`/`__delete__`; a read or write of `__dict__`/`__code__`/`__defaults__`/`func_defaults`/`__kwdefaults__`/`__annotations__`/`__closure__`/`__globals__` or a store/del of `__class__`; `super(...)` used as a value (any position other than the base of `super().attr` / `super().m()`) — refused at compile time, `boundary.rs` B3, v0.2.10; lifted in v0.2.11 (#609). `__mro__`/`__bases__` reads and `super().m()`/`super(C, self).m()` stay admitted (609c M2: a builtin subclass's `__new__` is admitted, I3) |
| boundary:coroutine-as-value | in a module that drives coroutines with `.send()`/`.throw()`/`.close()` (coroutine protocol mode, the B4 evidence: an un-awaited `async def` call reaching the protocol directly, through a name or through a parameter), an `await` / `async for` inside a comprehension or generator expression of a coroutine function — refused at compile time, `boundary.rs` B4 residual; the coroutine protocol itself (`send`/`throw`/`close`, `await` delegation, `types.coroutine`, `cr_*`) was LIFTED by 609b (#609) |
| boundary:unsupported-builtin | a builtin PythScribe refuses at compile time with `builtin 'X' is not supported yet` (locals/globals/exec/eval/compile/__import__/memoryview/open); ahead-of-time compilation has no runtime namespace or evaluator |
| boundary:parse | the parser rejects syntax outside the admitted grammar (metaclass keyword in a class header, parenthesised with-items, t-strings, some string prefixes/escapes, annotated targets) with a diagnostic |
| boundary:future-feature | an unsupported `from __future__` feature (barry_as_FLUFL) is refused at compile time |
| boundary:import-collision | an import shape ES modules cannot express (two imports binding one name; a submodule import after the package is bound) is refused at compile time |
| boundary:unsupported-stdlib | an `import`/`from … import` of a CPython 3.14 standard-library module the runtime does not ship (the embedded `sys.stdlib_module_names`), or an interpreter-provided dunder module (`__main__`, the frozen `__hello__`), and a name or attribute a shipped module does not export (`from sys import nosuch`, `sys._getframe`) — refused at compile time naming the module (a coverage request, pythscribe-v3.x; #536 made it a compile-time refusal instead of ERR_MODULE_NOT_FOUND at load) |
| boundary:lone-surrogate-literal | a str literal whose decoded value holds a lone surrogate is refused at compile time (`refusal:lone-surrogate-literal`, #603): a compiled str is UTF-16 code units, whose search / split / join cannot keep a lone surrogate apart from an astral character (docs/known-limitations.md D25) |
