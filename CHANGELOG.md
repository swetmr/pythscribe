# Changelog

## Unreleased

- **A function that raises or handles an exception class of its own module is not compiled to WebAssembly.** It runs
  as JavaScript (`js`, `js+wasm`) or on CPython (`@wasm`, `engine=wasm`, pandas, polars), where the class is the real
  one. In a WebAssembly function such a raise could reach the caller as another class: on a host that does not hold the
  module, as an `Error` that only carried the class's name, or as a `NameError` from the JavaScript fallback. A target
  without a JavaScript body (`wasm`, `wasm-edge`, `wasi`, `deno`) leaves the function out and the compiler names it, by
  default, with the key `[exc-user-class]`, or `[exc-shadow]` for a class named after one of thirteen builtin
  exceptions (`ArithmeticError`, `AssertionError`, `AttributeError`, `BaseException`, `Exception`, `IndexError`,
  `KeyError`, `LookupError`, `OverflowError`, `RuntimeError`, `TypeError`, `ValueError`, `ZeroDivisionError`); a class
  named after any other builtin exception gets `[exc-user-class]`, and a class named `ExceptionGroup` or
  `BaseExceptionGroup` is refused with its whole module. Such a target used to export the function, and its caller got
  that `Error`. An explicit `@wasm` on such a function is a
  warning under `js+wasm`, where the function runs as JavaScript, and stays an error on a target without a JavaScript
  body. A raise of a builtin exception class stays in the WebAssembly function
  ([known-limitations](docs/known-limitations.md), "a function that raises or handles an exception class of its own
  module").
- An exception message that begins with U+FEFF keeps it on every host; the JavaScript hosts used to drop it.
- JavaScript backend: calling an exception class after `del` of its name raises `NameError`, as in CPython; it used to
  be a `TypeError`.
- The Gradio component is rebuilt from its source, and now refuses, as the other hosts do, two arguments that
  share storage when the function writes one of them.
- **`__name__` is `"__main__"` only in the module that was started.** On Windows, a program started through a short
  (8.3) path, a junction, or a folder whose name contains `#`, `%`, `~`, `[`, `]` or `^` did not run its
  `if __name__ == "__main__":` block, and on every system a program started through a symbolic link did not. In a
  browser page, a Vite, Next or webpack build and a Cloudflare Worker, every imported module ran its main block; now
  each module has its own name there and no main block runs. In a `pyths bundle` file, only the entry module is
  `"__main__"`. A compiled program that reads `__name__` needs Node 20.16 or a later 20.x, or Node 22.3 or later, and
  stops with a message on an older one; `pyths run` and `pyths test` are not affected. Reading `__name__` in a loop is
  also much faster ([known-limitations](docs/known-limitations.md), "which module is `"__main__"`").
- Two source files with the same text no longer share one entry of the compile cache, so each output has its own
  module's name.

## 0.2.10

The data-engine release: `engine=wasm` compiles more of the code people write in pandas, polars, Spark and Flink
UDFs, and whatever it does not compile still runs, on CPython, with a warning.

### Data engine (`engine=wasm`)

- **String kernels.** `str` operations in an engine kernel compile into the engine module itself (one copy of the
  string machinery per module), including text-building kernels (concatenation, f-strings, `join`, slicing, the
  non-Unicode-database `str` methods).
- **`int(s)` / `float(s)` in kernels.** Parsing a `str` column with `int()` / `float()` compiles, with CPython's
  accepted spellings and its `ValueError` text.
- **`math` in kernels.** The `math` functions listed in [known-limitations](docs/known-limitations.md) ("which maths
  functions an engine kernel compiles") compile in an engine kernel.
- **polars row kernels.** `pl_df.select(pl.struct(cols).map_batches(wasm(g)))` runs a row kernel over several polars
  columns.
- **Faster string columns.** Arrow-backed pandas string columns and polars string columns cross into the kernel in
  bulk, each column read once.
- **The fallback contract.** A kernel the engine does not compile runs on CPython by default, with one
  `WasmEngineFallbackWarning` per kernel and reason; the result is exactly `engine="python"`'s. Pass
  `fallback="raise"` to make a refusal fatal. The refusal is remembered, so a repeat call costs what
  `engine="python"` costs ([known-limitations](docs/known-limitations.md), "what the CPython fallback costs").
- **One module, two hosts.** An engine module imports nothing from its host, and the test suite runs the same modules
  on wasmtime and on a JVM WebAssembly runtime.
- **Spark (PREVIEW).** `pythscribe.data.spark` runs an engine kernel inside a PySpark job (`pandas_udf`,
  `map_in_arrow`). It is a preview: its API may change ([docs/spark.md](docs/spark.md)).
- **Flink (numeric only).** `pythscribe.data.flink` runs the body of a numeric PyFlink Python UDF as a compiled
  kernel; a non-numeric column runs on CPython ([docs/flink.md](docs/flink.md)).

### Python semantics on the JavaScript backend

- **Unsupported names are refused, never approximated.** A standard-library name, a builtin, a builtin type's
  attribute or a standard-library base class that PythScribe does not reproduce exactly is refused with a keyed error
  (`LINC:<axis>:<owner>.<name>`): at compile time for a static read (`math.factorial`, `from itertools import
  groupby`, `class D(collections.defaultdict)`, `isinstance` read as a value), and at the read itself for a dynamic
  one (`getattr` with a computed name, `hasattr`, `dir`, `vars`). Some of these names used to compile and could give
  a value different from CPython's; the list is in [known-limitations](docs/known-limitations.md) ("Names outside the
  inclusion table").
- **Class-private names are mangled per class, as in CPython.** `self.__x` in class `A` is `_A__x`, so a subclass's
  own `__x` no longer collides with its base's, and `B._A__x` reads the base's attribute.
- **Exception context and handled exceptions.** An exception raised while another is being handled carries it as
  `__context__` (the traceback shows "During handling of the above exception"). Every call keeps its own handled
  exception for `sys.exception()`, `sys.exc_info()` and a bare `raise`.
- **Coroutines start when they are first awaited.** Calling a coroutine function runs none of its body until the
  coroutine is awaited, scheduled as a task, or taken by JavaScript code, as in CPython.
- **Dicts and sets decide like CPython's.** A lookup whose key comparison (`__eq__`) changes the dict or set
  searches again, or not, as CPython's does (the cases that depend on CPython's memory allocator are in
  [known-limitations](docs/known-limitations.md), "a dict lookup restarted by `__eq__`"), and a dict whose size changes while a loop iterates over it or over one
  of its views raises `RuntimeError: dictionary changed size during iteration`.
- **A dict view is used where it is made.** Iterating `d.keys()` / `d.values()` / `d.items()` reads the dict at each
  step. A view kept beyond the expression that created it (`v = d.keys()`, `d.keys() | other`) is refused with a keyed
  error instead of returning a stale copy: consume it where it is made (`list(d.keys())`, `set(d.keys()) | other`).
- **`decimal` is CPython's `decimal`.** On the JavaScript backend, the `decimal` operations PythScribe provides are
  ports of CPython's code: values, rounding, signals, contexts and exponent limits match CPython's.
- **Positional-only parameters are positional only.** `def f(a, /)` called as `f(a="x")` raises CPython's `TypeError`,
  and with `**kw` the keyword goes into `kw`; it used to bind the parameter. This holds for functions, methods,
  constructors, lambdas (which now accept `/`) and functions compiled to WebAssembly. A parameter list or a repeated
  keyword that CPython refuses is refused at compile time.
- **`callee?.(args)` tests its callee.** The callee is evaluated once, `None` gives `None` with no argument evaluated,
  and any other value is called as `callee(args)` calls it: a class constructs, an object with `__call__` runs it, and
  a component inside a component makes its element. Some callees used to be called without the test, or to stop with a
  JavaScript error. Still different from CPython: an attribute that does not exist is `None` too (a method name of a
  builtin type raises `AttributeError`); a callee behind `await` or `yield` in a chain has to be a function; and the
  same class or object called without `?.`, behind a `?.` in its chain or by keyword through its module, stops or gets
  the wrong arguments ([known-limitations](docs/known-limitations.md), D76).
- **A module that imports React checks its keyword calls.** A keyword-only parameter or `**kwargs` is bound by name, and
  a keyword call without a required keyword-only argument raises CPython's `TypeError`. A call without keywords is still
  not checked there, a lambda does not count its positional arguments, a `@component` takes one props object, and some
  `TypeError` texts name the function differently (D76).
- **`@wasm` and exception handlers.** A function compiled to WebAssembly must have `except` bodies that the compiler
  can prove never raise: an explicit `@wasm` on one that may raise is a keyed compile error, and automatic routing
  keeps it on the JavaScript backend ([known-limitations](docs/known-limitations.md), "WASM admission for exception
  handlers").
- **`@wasm` JavaScript calls:** an argument that views the kernel's own WebAssembly memory is refused with
  `arg-aliases-linear-memory` before anything is allocated.

### Fixes

- A `str` literal holding a lone surrogate (`'\ud800'`) is refused at compile time, with a keyed error; it used to
  compile to its escape text.
- A kernel defined in a notebook cell that also imports a module is no longer refused as "not the live function".
- A class whose body raises, or a class or function whose decorator raises, is left unbound, as in CPython; it used to
  stay bound half-built.
- The WebAssembly heap pointer no longer wraps when a module's memory grows to the end of its address space: memory
  growth is classified, and an allocation that cannot be served is a loud error.
- The data engine's Arrow C-data release callback can no longer deadlock.
- The proof that a compiled kernel sees the bindings it was compiled against reads its inventory from a source
  Python code cannot alter, and every consumer refuses when that source is unavailable.
- **Dataclasses.** The generated `__eq__` compares list, dict and nested-dataclass fields by value. The constructor
  no longer reads a single dict argument as keywords, honours `kw_only` and `init=False`, and a subclass's
  `super().__init__(...)` passes its arguments on.
- **`match`.** Positional sub-patterns of a class pattern follow `__match_args__`; float and complex literal patterns
  compile; a name bound by a capture can be the class of a later class pattern.
- **Strings.** Every string prefix CPython accepts compiles (`rf`, `fr`, `F`, `u`, `rb`, ...), and f-string
  replacement fields follow CPython's tokenizer.
- **Formatting.** `f'{obj}'`, `format()` and `str.format` call a user class's `__format__`; a `date` or `datetime`
  accepts a strftime spec there; `strftime` formats `%y %f %U %W %u %G %V %z %Z %c %x %X`, which used to be copied
  into the result unchanged.
- **`re` on text with emoji.** A match position, a span, `.`, a character class and a group count a character
  outside the Basic Multilingual Plane as one character, as in CPython; positions after an emoji used to be off by
  one for each.
- A statement written directly in a `@dataclass` body (`if`, `for`, `with`, `try`, `import`, ...) is treated as in
  any class body, which refuses it at compile time when it binds a name of the class; it used to be dropped without
  a diagnostic.
- A class, or an instance with `__call__`, passed as the callable of `functools.partial`, `itertools.starmap`,
  `itertools.accumulate` or as a `defaultdict` factory is refused with a keyed error, at compile time where the
  compiler can see it; it used to stop at run time with a JavaScript error. Wrap it in a `lambda`.
- `isinstance` tells a `set` from a `frozenset`.
- A truth test, an ordering or `==` on a name is specialised only when every binding that reaches it has the proved
  kind (an accumulator that becomes a float, a `global` / `nonlocal` writer).
- A `@property` with a docstring no longer stops the module at load.
- `pyths run` / `pyths bundle`: a module-level name that is also a JavaScript global (`class Error(Exception)`) no
  longer stops the program at load.
- Builtin exception classes used as values are the classes the runtime raises.
- JS backend: class-body and call evaluation order follow CPython, plus a batch of runtime and codegen fidelity
  fixes.
- WebAssembly boundary: a NaN keeps its sign across the boundary, and a value whose representation does not match
  the parameter (a `bool` for an `int`, a float box, a host object with conversion hooks) is refused, never coerced.
- Error and warning text no longer cites internal design or tracker identifiers; the refusal keys are unchanged
  (the module-binding refusal's marker is now `binding-check`).

### Limits, stated plainly

- **Regular expressions and the 19 Unicode-database `str` methods** (`isalpha` ... `translate`, and `strip` / `split`
  with no argument) are not compiled by the data engine in 0.2.10: a kernel that uses them runs on CPython with a
  warning. The count is the compiler's method list
  (`MU3_METHODS`, `crates/pyths_hir/src/wasm_analysis/str_binder.rs`).
- **Speed has not been tuned.** This release puts Python's results first. Some operations on the JavaScript backend
  are slower than the same job in regular JavaScript, and some are slower than in the previous release. Performance
  will be optimised later ([known-limitations](docs/known-limitations.md), "Performance").
- **Spark is a PREVIEW**; **Flink is numeric-only**.
- The engine runs compiled on pandas `>=2.2,<2.3 or >=3.0,<3.1` and polars `>=1.20`; any other version is routed
  to CPython with a warning (the ranges are `pythscribe.data.engine.supported_text`).
- Prebuilt `@wasm` artifacts from an earlier version carry no binding inventory and are refused with "rebuild it with
  this compiler": run `python -m pythscribe.build <module.py>`.
- `--target wasm-edge` is not supported on Cloudflare Workers ([docs/ci.md](docs/ci.md)).
- The full list of deviations is [docs/known-limitations.md](docs/known-limitations.md).

Every number in this section is derived by `tests/pythscribe/test_changelog_numbers.py` from the source it names.
