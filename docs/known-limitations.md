# Known limitations

Honest record of intentional scope boundaries and residual CPython divergences.

## Standard-library coverage policy, and where unsupported code goes

**Coverage rule.** PythScribe implements the **commonly used** surface of the standard library and builtins, not
all of it. The README lists the modules: `math`, `json`, `itertools`, `functools`, `collections`, `random`,
`datetime`, `re`, `decimal` and `fractions`. Within each module, the functions, types and methods that ordinary
programs use are implemented to the full CPython documentation spec, including all optional arguments and edge cases.
Rarely used corners (less common container types, introspection helpers, rarely called methods) are left out on
purpose. Coverage grows when real programs need it, not to reach completeness. An unsupported piece is never
emulated with a wrong value: it fails loudly, as described below.

**Where unsupported code goes depends on where it runs.**

| Code | Host | What happens to an unsupported construct |
|---|---|---|
| `@wasm` kernels in a Python process (the `pythscribe` pip package) | CPython | The kernel **falls back to regular CPython**. The Python body runs, and one `WARNING` names the kernel and the reason (`[reason=not-compilable]`, ...). `@wasm(mode="server")` / `PYTHSCRIBE_MODE=server` turns any such fallback into a `ModeError`, and refuses a call whose argument is not exactly the declared type (`WasmEngineRefusal`, `argument-not-exact`). `pythscribe.data.run_records()` lists how every call ended. See `pythscribe/README.md`, "When `@wasm` falls back to plain Python". |
| Code compiled to JavaScript: `@component`, `@psx`, plain `.ps` modules, browser / Node / edge output | **No CPython** | There is nothing to fall back to, so the construct is **refused at compile time**. The diagnostic names it, and `pyths compile` and `pyths check` both fail. This already holds for unimplemented builtins (D2) and for the A.11 boundary classes (`boundary:<class>`). |

**How the compile-time rule is enforced for the stdlib** (v0.2.10, #536 / #539):
- `import X` / `from X import …` where `X` is a CPython 3.14 standard-library module (the embedded
  `sys.stdlib_module_names`) that the runtime does not ship — `pprint`, `os.path`, `collections.abc`, `types`, … —
  is refused at compile time, naming the module and the supported list. A name a supported module does not export
  (`from sys import nosuch`) and an attribute read of one (`sys.getsizeof`) are refused the same way, against the
  shim's actual export surface. A bare non-stdlib name stays an npm package / sibling module as before; a local
  module that shadows a stdlib name must use a relative import (`from .types import …`).
- A missing **method** on a receiver whose static type is a builtin kind (`d.__setitem__(k, v)`, `xs.foo()`) raises
  CPython's `AttributeError("'dict' object has no attribute '__setitem__'")` at call time — a Python exception, not
  the host's `X is not a function`. A receiver of unknown static type keeps the raw call (zero overhead); a miss there
  is still loud (a JS `TypeError`), never a silent wrong value.

**How a report about the stdlib is classified:**
- **Not a bug: a coverage request.** An unsupported module, function or method that is refused with a clear
  "not supported in PythScribe" diagnostic, or that falls back to CPython for a `@wasm` kernel, is documented scope.
  A report like this is filed as a coverage request, not as a compiler bug.
- **A bug, always.** An implemented stdlib function that returns a value different from CPython's is a silent wrong
  value, the most serious class.
- **A bug in the message, not in the coverage.** An unsupported piece that fails with a cryptic host error
  (`ReferenceError`, `X is not a function`, `ERR_MODULE_NOT_FOUND`) instead of a clear diagnostic. #536 and #539 are
  the two cases of this, and v0.2.10 fixes both.

**The same rule holds for language mechanisms.** PythScribe is JavaScript functionality written in Python, with
semantic fidelity on a working subset of Python; it does not cover the long tail. A Python feature or CPython mechanism
that has no JavaScript equivalent is outside the subset: it is refused at compile time with a named diagnostic or,
where it already fails loudly, documented in this file. It is never emulated with a wrong value. Examples:
- **CPython's recursion limit.** There is none: `sys.getrecursionlimit` and `sys.setrecursionlimit` are refused at
  compile time, and a recursion runs until the JavaScript stack is exhausted, which raises `RangeError` (see "Stack
  overflow and allocation failure raise `RangeError`" below).
- **CPython's allocation limits.** `MemoryError` is raised at the JavaScript engine's limits, not CPython's (same
  entry).
- **Identity (`is`) of equal numbers and strings**, which the Python language leaves to the implementation. Two equal
  `int`s, or two equal `str`s, are one value here, so `int("1000") is int("1000")` is `True` (CPython `False`); every
  float NaN is one value (D9); `id()` is refused (D20).

**Host JavaScript values.** These guarantees apply to Python programs and to plain host data passed in: arrays, typed
arrays, plain objects and primitives. They do not cover a JavaScript `Proxy`, a host subclass of a runtime class, an
object made by another copy of the runtime, or a class with stateful `__eq__` / `__hash__` / descriptor hooks used as
an attribute name or a dict key.

### Names outside the inclusion table (v0.2.10)

On the JavaScript backend, every module, module attribute, builtin, builtin-type attribute and standard-library base
class a program reads is checked against one inclusion table (`admission/inclusion.json`). A CPython name that is not
on it is refused with an error whose message starts with its key, `LINC:<axis>:<owner>.<name>`; it is never given a
stand-in value. A name CPython does not have keeps CPython's own error.

- **Static reads are refused at compile time:** `import X`, `from X import name`, `X.name`, a class statement whose
  base is such a class, and a builtin read as a value where only its call is supported.
- **Dynamic reads are refused at the read, at run time:** `getattr` with a computed name, `hasattr`, `dir`, `vars`,
  a base returned by a call, and three-argument `type()`. `hasattr` and `dir` give CPython's exact answer or refuse;
  they never answer from the table (`hasattr([1], "entries")` is `False`, as in CPython). `dir()` of a JavaScript host
  object is refused.
- **Names that are refused although the runtime has code for them,** because the release sweep found a value, an
  exception or a termination that differs from CPython 3.14's for some input:
  - module attributes: `cmath.acos`, `acosh`, `asin`, `asinh`, `atan`, `atanh`, `cos`, `exp`, `rect`, `sin`;
    `datetime.time` (the module attribute; `datetime.datetime(...).time()` works); `itertools.groupby`;
    `math.factorial`, `math.perm`; `random.binomialvariate`; `sys.version` (`sys.version_info` works);
  - builtins read as values (a call is supported): `bin`, `classmethod`, `hex`, `isinstance`, `issubclass`, `oct`,
    `staticmethod`, `super`;
  - standard-library classes as a base class: `collections.ChainMap`, `defaultdict`, `deque`;
    `datetime.date`, `datetime`, `time`, `timedelta`, `timezone`; `fractions.Fraction`; `random.Random`;
    `re.Match`, `re.Pattern`; `types.CoroutineType`;
  - some attributes and methods of builtin and standard-library types (for example `re.Match.expand`, and
    `__func__` / `__self__` of a bound method); the full list is the `evicted` entry of `admission/inclusion.json`.
- **A refused domain:** `re` with a `bytes` pattern or subject (`LINC:A:re.*#bytes`).

A refusal is not an ordinary exception: `except Exception` does not catch it. Code that needs a refused name runs on
CPython (`@py`, the server).

## Semantic deviations from Python (by design)

PythScribe's verified core proves that the compiler preserves Python's semantics on a wide
fragment — integers, floor-division, code-point strings, `round`, `sorted`, bitwise, and more
(see the README's "Correct-by-default semantics" table). The handful of places where PythScribe
**deliberately does not** match CPython are listed here up front, so nothing surprises you at
runtime. These are stances, not bugs.

- **Host objects are read as JavaScript objects.** An attribute read of a JavaScript host object that is not a Python value (`globalThis`, an object built by `Object.create(proto)`) is a plain JavaScript property read: an absent property is `None`, never Python's `AttributeError`.

### WASM admission for exception handlers

In CPython, an exception raised inside an `except` body carries the exception being handled as its
`__context__`. The WASM backend cannot keep that chain, so a function compiled to WASM must have
`except` bodies the compiler can prove never raise. When the proof fails:

- with an explicit `@wasm`, compilation stops with a keyed error naming the function, the line of
  the `except` clause and the reason;
- without `@wasm`, automatic routing keeps the function on the JS backend, which gives CPython's
  values and exception context.

These refusals are a documented limit of the WASM backend, not a wrong value.

| Key | Meaning |
|---|---|
| `wasm-handler-raises` | On the analysed path, an operation in the `except` body raises for every value the analysis allows: an explicit `raise`, a division whose divisor is zero, a shift by a count that is negative. |
| `wasm-handler-unproven` | The analysis cannot exclude a raise: the message names the operation (a division by zero, a negative shift count, an index out of range), or says the body contains an operation the analysis does not decide (a call, an attribute). The code may raise for some inputs, or the facts may be too imprecise to prove it safe. |
| `wasm-handler-analysis-bound` | An analysis bound was reached: a loop of known trip count longer than the exact-trip cap whose summaries did not decide it, or the function's exact-trip work budget was spent. |

What the proof covers: loops with a known trip count (`for x in range(c)`, `range(s, s + c)` and
`range(x % c)` with integer constants), and the name stores in them (every name store the WASM
backend compiles: plain, chained, augmented and annotated stores, and the `for` target, whose value on each trip is known
exactly or as an affine function of the trip number). Right-hand sides may be copies,
temporaries, integer identities (`x + 0`, `x * 1`, ...) or affine values.

Analysis bounds:

- up to 8 trips, a loop is followed trip by trip;
- longer loops use a counted summary; when it is inconclusive, a loop of at most 1,024 trips is
  replayed trip by trip (the exact-trip cap);
- exact replays share a budget of 8,192 trips per function;
- past the cap, the analysis tries the first 8 trips exactly followed by a summary, and then a
  summary over blocks of up to 8 trips. A loop that none of these decide is refused with
  `wasm-handler-analysis-bound`.

### D1 — int/float distinction (RESOLVED in v0.2.2, minimal-B float boxing)

Historical entry. Python `int` and `float` used to share a single untagged JS `number`, so a
**whole-valued float lost its `.0`** inside containers and through untyped function boundaries
(`print([1.0, 2.0])` → `[1, 2]`, `isinstance(3.0, int)` → `True`). The v0.2.2 minimal-B value
model **fixed this at the representation level**: an integer-valued float is carried as a boxed
`PyFloat` (non-integer floats stay native JS numbers, ints are untouched), so float-ness survives
every runtime channel:

```python
print([1.0, 2.0])          # PythScribe: [1.0, 2.0]    CPython: [1.0, 2.0]
print({0.0: 'x'})          # PythScribe: {0.0: 'x'}    CPython: {0.0: 'x'}
isinstance(3.0, int)       # PythScribe: False          CPython: False
```

Values and lookups were always Python-correct (`0.0 == 0` share a dict slot); the repr divergence
is what the boxing closed, at a measured ~9% tax on float-heavy arithmetic only. **Residual
boundary:** a whole-valued float produced by *native JS interop* (a JS library returning `2.0`
as a plain number, without passing through a pyths operator) is indistinguishable from an int and
still displays as `2` — see the A4/F4 entries below.

### D2 — `eval` / `exec` / `compile` — and every other unimplemented builtin — are rejected

PythScribe is an **ahead-of-time compiler**, so the dynamic-execution builtins are refused at
compile time with a clear diagnostic ("PythScribe is an ahead-of-time compiler and does not run
arbitrary Python at runtime") rather than a cryptic runtime error. Running arbitrary Python at
runtime would require shipping an interpreter to the browser/edge — the opposite of the design.

This is now a **class-wide gate** (public issue #3): a bare reference to *any* known CPython
builtin with no lowering — `open`, `input`, `hash`, `id`, `globals`, `locals`, `memoryview`,
`help`, `breakpoint`, `aiter`, `anext`, `__import__`, plus the D2 trio — fails **both**
`pyths compile` and `pyths check` with a diagnostic naming the builtin and pointing to the coverage
policy, instead of compiling to a bare JS identifier that dies with a runtime
`ReferenceError`. User bindings/imports named like a builtin shadow it and compile normally.
(`format`, `slice`, `ascii`, and 1-arg `vars` gained real implementations in the same change;
zero-arg `vars()` is `locals()` and is rejected with its own message.)

### D3 — `str.encode()`: common codecs only (E3)

`str.encode(encoding='utf-8', errors='strict')` is implemented for the COMMON codecs —
**utf-8, ascii, latin-1** (and their standard aliases) with `strict`/`ignore`/`replace`
error handling, returning real `bytes` and raising CPython's `UnicodeEncodeError`
(a `ValueError` subclass) with the exact message, including lone-surrogate rejection.
Any other codec name raises `LookupError: unknown encoding: <name>` — the full codec
registry (cp1252, utf-16, …) is deliberately out of scope.

### D3b — remaining E3 text-surface deviations (documented)

- **`'n'` presentation type formats with NO locale** — it behaves as `'d'` (int) /
  `'g'` (float) without locale-aware grouping (`locale.setlocale` is not modeled).
- **`format(x, 'c')` overflow threshold** for huge ints uses the 64-bit C-long
  boundary ("Python int too large to convert to C long"); CPython on
  32-bit-long platforms (Windows) trips the same error at 2**31. (`'%c'` is NOT
  affected — E3 r3: printf `%c` range-checks first and raises CPython's exact
  `OverflowError: %c arg not in range(0x110000)` for any out-of-range int on
  every platform, `'%c' % 2**100` included.)
- **`sum()` follows 64-bit-long CPython (Linux / macOS)** when an int in [2**31, 2**63) appears before floats:
  Windows CPython's 32-bit C `long` leaves its compensated float path there, so the last digit can differ
  (`sum([2**31 + 1, 0.1, 0.3, 0.1, 0.7, 0.7, 0.7])` is `2147483651.6` here and on Linux / macOS,
  `2147483651.5999994` on Windows).
- **Runtime objects mutated or impersonated by host JavaScript are outside the supported contract.** Host
  JavaScript can write the properties of a runtime-created value or register its own class as a float box through
  the runtime's global checker hook. Arithmetic on such an object is unspecified: `sum()`, for example, uses
  the components a `complex` was constructed with (`z.real = 10` written by the host is not seen). Host values passed
  to Python code as plain data (arrays, objects, Proxies) are supported.
- **A `complex`'s `real` / `imag` accept a write** on a complex subclass instance (`setattr(c, "real", v)`,
  `c.real = v`) and by a plain store on an exact complex; CPython raises `AttributeError`. `complex(c)` then copies
  the written value. `sum()` treats a complex whose part is not a number as a generic object: it adds it with `+` and
  never rebuilds a complex from it.
- **`print(..., file=...)`**: `sys.stdout`, `sys.stderr` and `None` write to the host's stdout / stderr; any
  other object is written through its `write` method (and `flush()` with `flush=True`), as CPython does. An
  attribute of a standard-library module cannot be assigned (`sys.stdout = w` is refused at compile time,
  `LINC:A:sys.stdout#store`), so a plain `print()` always writes to the host's stdout.
- Every Unicode property and mapping the `str` methods read (casing incl. the special
  and contextual rules, the predicates, whitespace / line breaks, decimal values,
  `repr` printability, NFC/NFD/NFKC/NFKD) comes from ONE pinned blob generated from
  CPython 3.14.7 / Unicode 16.0.0 (`scripts/gen_ucd_tables.py` -> `ucd/ucd-16.0.0.bin`
  and the generated `runtime/src/ucd.js` / `ucd_norm.js`), never from the JS host
  (A.4-U, MU1). Regenerate only on a deliberate oracle move (the generator refuses
  any other interpreter).

printf-style `%` formatting (`fmt % args`), `str.maketrans`/`str.translate` (all
three forms), and `str.format_map` are fully implemented (E3) — they are no longer
limitations.

### D4 — loop-variable closure capture is per-iteration (early-bound)

A closure that captures a loop variable sees the value **at the iteration it was created**,
because PythScribe compiles a `for`/`while` loop body with a fresh per-iteration `let` binding
(JS block scope). CPython binds the loop variable in the *enclosing function* scope, so a closure
captures the variable itself and reads its **final** value after the loop ends (late binding):

```python
fs = []
for i in range(3):
    fs.append(lambda: i)
print([f() for f in fs])   # PythScribe: [0, 1, 2]   CPython: [2, 2, 2]
```

CPython's late binding is the well-known "closures capture the variable, not the value" gotcha
(the standard CPython workaround is a default argument, `lambda i=i: i`, which PythScribe also
supports and which produces `[0, 1, 2]` on both). PythScribe's per-iteration capture is the more
intuitive result but is nonetheless a **deviation**. Making captured loop variables late-bound
would require hoisting the loop target to a single function-scoped binding and is tracked as a
**codegen follow-up**; until then this is documented, not changed.

### D5 — `random`: the seeded stream is CPython's (RESOLVED in v0.2.10, 609a); the transcendental distributions agree to 1e-9 × max(1, |x|)

`stdlib/random.js` is a port of CPython 3.14's Mersenne Twister (`_randommodule.c`: MT19937,
`init_by_array`, `genrand_res53`, `getrandbits`, `getstate`/`setstate`) and of `Lib/random.py`'s
`Random` (seed `version=1`/`2` incl. the SHA-512 of a str/bytes seed, `_randbelow` by
`getrandbits`, every selection algorithm). A seeded program draws **CPython's exact values** from
`random()`, `getrandbits()`, `randbytes()`, `randrange()`, `randint()`, `choice()`, `shuffle()`,
`sample()` (incl. `counts=`), `choices()` (incl. `cum_weights=`), `uniform()` and `triangular()`.
The remaining distributions (`binomialvariate`, `gauss`, `normalvariate`,
`lognormvariate`, `expovariate`, `vonmisesvariate`, `gammavariate`, `betavariate`,
`paretovariate`, `weibullvariate`) run CPython's algorithms over the same exact stream but through
the engine's `exp`/`log`/`cos`/`pow` (the math module's transcendental class, TRUST.md "Float
numeric fidelity"). A ULP bound does NOT hold for these values: a 1–2 ULP libm difference passes
through the distribution's own arithmetic, and the affine tail `mu + z * sigma` cancels when the
result is small next to `mu` (`gauss(1, 2)` returning 3.37e-3 is 256 ULP from CPython's value,
1.1e-16 absolute; `vonmisesvariate` amplifies near `acos(±1)`). The contract is
**|PythScribe − CPython| ≤ 1e-9 × max(1, |value|)**; the measured worst case over 84,000 draws
(seeds 7 / 42 / 1234, 14 distributions) is 512 ULP = 8.9e-16 absolute (gauss) and 2.9e-15
relative (vonmisesvariate) — a ~10^5 margin. The distribution arithmetic on the PARAMETERS is
Python's (the operators authority), so a non-number argument raises CPython's TypeError at the same
point of the stream. The one refused seed: a str/bytes seed with a `version` other than 1 or 2
(CPython hashes it with the `PYTHONHASHSEED`-dependent str hash) is a loud `NotImplementedError`.
`getrandbits(k)` / `randbytes(n)` with more than 2**30 bits is a loud `MemoryError` (the engine's
BigInt limit; CPython allocates it). Unseeded use is nondeterministic, as in CPython.

*(These are the same by-design deviations tracked in `TRUST.md` and surfaced in the differential
suites as pinned cases rather than "fixed". Related mechanics — the float tracked/untracked
boundary, division-by-zero message on whole-float variables — are detailed in the A4/F4 entries.)*

**Positive boundary correction (2026-08-16, full-surface autotester):** async/await + `asyncio`
(`asyncio.run` / `gather` / `sleep`, coroutine interleaving) is supported and
byte-matches CPython in the differential harness — any older note calling async
"out-of-fragment" or partial is obsolete. The `asyncio` module exports `run`, `gather`, `sleep`,
`ensure_future`, `wait_first` and `gather_settled`; a read of any other `asyncio` name is refused at
compile time (D29).

### D6 — default object `repr` reports the module as `__main__`

An instance of a user class with no `__repr__` renders as CPython's default fallback,
`<module.Class object at 0x…>` (previously `{}`). The `module` segment is the one
approximation: PythScribe always emits `__main__`, whereas CPython names the module the class
was *defined* in. So a class imported from another of your own modules reprs as
`<__main__.Widget object at 0x…>` rather than `<mymod.Widget object at 0x…>`. Everything else
is exact — the class name, the `str(x) == repr(x)` fallback identity, and a stable, per-object
synthetic address (distinct objects get distinct addresses). Single-module programs are fully
exact; the deviation is a **cosmetic repr-string difference only** in multi-module programs, and
never affects control flow, equality, or hashing. A faithful `__module__` would require
threading each class's defining-module name through codegen — a candidate if a workload
ever needs module-accurate default reprs.

### D7 — `import_module` is asynchronous (returns a Promise)

`import_module(spec)` (CPython's `importlib.import_module`, also usable bare as a PythScribe
builtin) lowers to native ES **dynamic** `import(spec)` so `.ps` can express code-splitting /
lazy-load. CPython's `importlib.import_module` is *synchronous* and returns the module object
directly; ES `import()` returns a **Promise**, so the PythScribe form must be `await`ed:

```python
from importlib import import_module        # or just call import_module(...) bare
m = await import_module(f"./{name}.js")     # → m = await import(`./${name}.js`)
Cls = m[name]                               # module-namespace subscript
```

Only `import_module` is provided from `importlib`; any other `from importlib import …` name is
rejected at compile time. The deviation is the **`await`** — everything else (the returned
namespace object, named-export subscript) matches Python semantics.

`import_module` takes exactly one argument (v0.2.10, #675). CPython's second argument, `package`, anchors a relative
name; the native `import()` has no such anchor, so a second argument (positional or `package=`) is a compile error:
"`import_module(...)` takes exactly one positional argument here". Pass one fully resolved specifier.

A literal specifier inside the PythScribe runtime package (`pyths-runtime/...`) must be one of the modules the package
provides. Any other name there stops the compile, also when the call is never reached at run time.

### D8 — `sys.implementation.name` is `'pythscribe'`

`sys.implementation.name` reports the implementation that is actually running — `'pythscribe'`
(compiled JS / WASM) — not `'cpython'`. A program that branches on the interpreter name
(`if sys.implementation.name == 'cpython': …`) therefore takes its non-CPython arm, exactly as it
would under MicroPython or PyPy; PythScribe does not impersonate CPython here, because code that
asks this question usually wants to know which runtime's quirks apply. The rest of
`sys.implementation` / `sys.version_info` follows the pinned CPython 3.14 oracle. The external
conformance harness scores this one line as a `deviation` (never a `match`, never silently a
`diverge`): `tests/conformance/micropython/DEVIATIONS.json` registers the exact
(program, line, CPython text, PythScribe text) triple and cites this entry.

### D9 — a float NaN has no object identity: every NaN is "the same" NaN in containers

CPython's list / tuple containment, `==`, `count`, `index` and `remove` compare each element by
**identity first, then `==`** (`PyObject_RichCompare` behind the `x is e or x == e` rule). A NaN is
never `==` to anything, so the identity arm alone decides, and CPython keeps each `float("nan")`
call a distinct object. PythScribe floats are JS numbers, which carry no object identity: the
identity arm is `Object.is`, under which **every** NaN is the same value. So a *separately created*
NaN matches:

```python
nan = float("nan")
other = float("nan")
nan in [nan]                       # True  (CPython True)  — the same object: identical everywhere
other in [nan]                     # True  (CPython False) — D9
[other] == [nan], (other,) == (nan,)   # True, True   (CPython False, False)
[nan].count(other)                 # 1     (CPython 0)
xs = [nan]; xs.remove(other)       # removes it (CPython ValueError: list.remove(x): x not in list)
```

This is the same stance `is` already takes (`nan is other` is `True` in PythScribe, `False` in
CPython): PythScribe treats all float NaNs as one object, consistently across `is`, `in`, container
`==`, `count`, `index` and `remove`. `nan == nan` / `nan != nan` themselves follow IEEE-754 exactly
as CPython does (`False` / `True`); only the container identity shortcut is affected. If you need
CPython's per-object NaN behaviour, test with `math.isnan` instead of relying on identity. Pinned by
`tests/pythscribe/test_codegen_spots_a11.py::test_d9_nan_value_identity_documented`.

The `==` a `@dataclass` generates compares its fields the same way, so two instances whose list (or tuple, or dict)
fields hold separately created NaNs are equal here: `Sample([float("nan")]) == Sample([float("nan")])` is `True`
(CPython `False`). A NaN held directly in a field follows IEEE-754, as in CPython: `P(float("nan")) == P(float("nan"))`
is `False` on both.

### D11 — JS backend math: correctly rounded where WebAssembly compiles; loud where it cannot (v0.2.10, #534 C6)

`**`, builtin `pow`, `math.pow`, `operator.pow` and `math.exp/log/log2/log10/sin/cos/tan/asin/acos/atan/atan2`
are **correctly rounded on the plain JS backend** (the same CORE-MATH routines and the same bits as the WASM
kernels), so node, Bun, Deno and browsers print the same float (`3 ** -6` is `0.0013717421124828531` on every
host; node's host `Math.pow` gives `...533`). The documented boundaries:

- **No dynamic WebAssembly → loud.** On `node --jitless`, iOS Lockdown Mode, React Native Hermes, a page whose
  CSP has neither `'wasm-unsafe-eval'` nor `'unsafe-eval'` (add `'wasm-unsafe-eval'` to `script-src` to allow
  it), and Cloudflare Workers / Vercel Edge (which forbid compiling WebAssembly from bytes), the first such call
  raises `PythscribeRefused("crm-unavailable: <f>: <host message>")`. It never falls back to `Math.*`. A program
  that uses none of these operations is unaffected.
- **Not correctly rounded (host `Math.*`, host-dependent):** `math.expm1 log1p sinh cosh tanh asinh acosh atanh`
  (they are not in WASM either), `cmath`, complex
  `**` / `abs`, and the `random` distributions (D5).
- **Complex operations and `cmath`: CPython's code, the host's maths library.** Every operation (`+ - * / **`,
  unary `-`, `abs`, `bool`, `conjugate`, `complex(a, b)`, every `cmath` function the inclusion table admits) is a port
  of CPython's own code for it (`complexobject.c`, `cmathmodule.c`), and nothing else is computed. (Ten `cmath`
  functions are refused at compile time: see "Names outside the inclusion table" above.) In what is computed, the
  exception, the NaN (sign and payload), every infinity, the sign of every part and every exactly zero part, each branch cut, each large- or small-argument
  branch and every digit that CPython gets from plain arithmetic (a quotient, a small integral power, `abs`) are
  CPython 3.14.7's for Windows. With that build's C library values in place of the host's, the runtime answers the
  release host's result bit for bit on every row checked (the one exception is the refusal below). What can differ
  is a value of the maths library itself: the ports call the host's `Math.sin`, `cos`, `atan2`, `log`, `exp`,
  `sinh`, ..., not the release host's library, and the two disagree in the last digit on a few percent of
  arguments: `cmath.sinh(2)` is `(3.626860407847019+0j)`, CPython `(3.6268604078470186+0j)`. A last digit can decide a
  later operation's branch: `complex(math.cos(64.0), math.sin(64.0)) ** complex(1, -math.inf)` raises
  `ZeroDivisionError` where CPython answers `(nan+nanj)`, because the two `sin(64.0)` values differ in the last digit
  and the base's magnitude is then not exactly one; the sign of a power that underflowed to zero is the sign
  of `cos` / `sin` of a phase whose last digit is the library's. One CPython behaviour is not reproduced: `abs(z)` of
  a `z` with a NaN part reads the C `errno` the previous library call left (CPython raises
  `OverflowError("absolute value too large")` for `abs(complex(nan, 1.0))` right after an overflowing
  `math.exp(1000)`); here it is `nan`, as in CPython when no error preceded it.
- **A negative float to a non-integer power** (`(-8.0) ** 0.5`, complex in CPython) raises
  `PythscribeRefused("complex-result")`; `math.pow` raises CPython's `ValueError`.
- **`math.log(x, base)`** is CPython's quotient of two correctly rounded logs (`log(1000, 10)` is
  `2.9999999999999996`, as in CPython), not a correctly rounded `log_base`.
- **Platform CPython is not always correctly rounded.** On the rows of the per-platform divergence list
  (`tests/pythscribe/crm/cpython_divergence/`, e.g. UCRT `0.5 ** 1075.0` → `5e-324`, `math.acos(-0.7)` →
  `2.34619382340565`; Linux x86-64 glibc 2.39 `math.exp(2.0 ** -53)` → `1.0`) PythScribe returns the correctly
  rounded value (`0.0`, `2.3461938234056494`, `1.0000000000000002`); the pip native-CPython fallback
  (`mode="python"`, OD1) returns the platform value there (U8). A list is exact for one C library build: the
  Linux list is keyed by the glibc version, so another glibc reports that no list is committed for it.
- **Cost:** a correctly rounded call is 2.7–51× a host `Math.*` call (TRUST.md), and a program that uses `**`
  ships the `pow` routine (47 KB gzip). Pinned by `tests/pythscribe/test_crm_js.py`.
- **A computed power-dunder name is loud.** The compiler links `pow` for every `**`, `pow`, `math.pow`,
  `operator.pow`, every `__pow__` / `__rpow__` / `__ipow__` attribute and every string literal spelling one of
  those names (`getattr(float, "__pow__")(2.0, 0.5)` prints `1.4142135623730951`), and for a program that names one of
  them any other way (a class that defines `__pow__`) beside an arithmetic operator. A name the program COMPUTES at
  run time (`getattr(float, "__" + "pow__")`, `"__%s__" % "pow"`) is not a reference the compiler can see: the
  call raises `PythscribeRefused("crm-unlinked: pow")` instead of returning a host value. This is the deliberate
  last resort: linking every routine on any dynamic `getattr` would ship 47 KB+ to the many programs that use
  `getattr` and no power. Spell the dunder as a literal, or use `**` / `pow`.
### D10 — coroutine objects: protocol mode is per module; what stays loud (v0.2.10, 609b)

A module that drives a coroutine with `.send()` / `.throw()` / `.close()` (an un-awaited `async def`
call reaching the protocol directly, through a name, a parameter, a tuple unpack, a `for` target over a
display of calls, an attribute, a sync function / lambda returning the call — the compiler's B4
evidence), or that uses the awaitable protocol (`types.coroutine`, a class defining `__await__`),
compiles every coroutine function to a **CPython coroutine object**: lazy until driven,
`send` / `throw` / `close` with CPython's StopIteration value and error texts (`cannot reuse already
awaited coroutine`, `coroutine is being awaited already`, `coroutine already executing`, `coroutine
ignored GeneratorExit`, PEP 479), `await` as `yield from __await__()` (coroutines, `types.coroutine`
generators, user `__await__` objects), `__await__()` / `coroutine_wrapper`, `cr_running` /
`cr_await` / `cr_suspended` / `cr_origin`, `type(c) is types.CoroutineType`; `asyncio.run` / `gather`
and a JavaScript `await` drive the same objects. Every other module keeps native JavaScript Promises
(a coroutine runs when first awaited, scheduled as a task, or taken by JavaScript code: see "Handled exceptions and
when a coroutine runs" below). The documented differences:

- **"coroutine 'f' was never awaited"** — CPython's `RuntimeWarning` is printed to **stderr** when an
  un-awaited coroutine is garbage-collected; PythScribe prints nothing (stdout is identical).
- **`cr_frame` / `cr_code`** — frame and code objects do not exist in the compiled program:
  `cr_frame` is `None` once the coroutine has finished and otherwise raises a LOUD
  `NotImplementedError`; `cr_code` always does.
- **A coroutine driven by `.send()` that awaits a JavaScript Promise** (`asyncio.sleep`, a JS async
  API) raises a LOUD `NotImplementedError` naming it — a Promise cannot be driven synchronously
  (CPython's `asyncio.sleep(0)` yields `None` there; drive such coroutines with `asyncio.run`).
- **A coroutine driven by the event loop** (`asyncio.run` / `gather` / `ensure_future` / a JavaScript
  `await`) cannot also be driven by hand: its `.send()` / `.throw()` raise a LOUD `RuntimeError` (CPython's
  `send()` returns the pending Future there).
- **A coroutine reaching `.send()` through a flow the compiler cannot follow** (a container element, an
  attribute chain it does not track) was created as an eager JavaScript async function: its `.send()` /
  `.throw()` / `.close()` raise a LOUD `AttributeError` naming the flow — bind it to a name or pass it as a
  parameter first.
- **Refused at compile time** (`boundary:coroutine-as-value`): in a protocol-mode module, an `await`
  / `async for` inside a comprehension or generator expression of a coroutine function.
- **A coroutine returned through a JavaScript Promise boundary** (`asyncio.run(f())` where `f` returns
  another coroutine object) is adopted by the Promise (JS thenable semantics) and so run; inside
  coroutine bodies (`x = await f()`) the object is returned unchanged, as in CPython.

Pinned by `tests/pythscribe/test_609b_coroutine.py` and `tests/differential/corpus.d/a609b_spots.json`.

**Handled exceptions and when a coroutine runs.** Every activation owns its handled exception as CPython's frames
do (`sys.exception()`, `sys.exc_info()`, a bare `raise`, and the implicit `__context__` a raise sets from it), in both
modes. As in CPython, calling a coroutine function runs none of its code: its body runs when something first sends
into it, on the sender's chain of handled exceptions:

- **`await` of it** (`await f(...)`, `await c` for a coroutine stored earlier, created by a plain function, a property,
  a decorator's wrapper, a callable object, ...; the `__aenter__` / `__aexit__` / `__anext__` calls of `async with` /
  `async for`): the awaiting frame sends, so the body runs at that `await`, on that frame's chain.
- **`asyncio.run` / `asyncio.gather` / `asyncio.ensure_future`:** the coroutine runs as a task, sent by the event loop,
  with no handled exception of the creating frame. Its body starts inside the entry point's call (CPython starts it
  at the loop's next step: a print between the entry point's call and the `await` of its result comes after the
  task's first segment here). (When the awaited task fails, its exception is thrown into the frames that await it,
  innermost first, as CPython's task wakeup does: each frame that is itself handling an exception becomes the
  `__context__` of what leaves the frame below it. CPython chains the exception of a future that had ALREADY failed
  before it was awaited to the awaiting frame's handled exception as well; here such a task ends the program with the
  host's unhandled rejection before the `await`.)
- **JavaScript code that takes the coroutine's result** (a host `await` / `.then()`, `Promise.all`): the body runs
  then, sent like a task.
- **Nothing:** a coroutine that nothing awaits never runs, as in CPython (which also prints `RuntimeWarning: coroutine
  'f' was never awaited` to stderr; PythScribe prints nothing). A callback that should start a coroutine without
  awaiting it (`on_click=lambda: asyncio.ensure_future(load())`) passes it to `asyncio.ensure_future`.
- **A coroutine function the host may call directly** (an `async def` the compiler keeps as an engine
  `async function`: a server action, a `@component`, a function marked `@handler`, or one of the Next.js functions
  `generate_metadata`, `generate_static_params`, `get_server_side_props`, `get_static_props` and
  `get_static_paths`; any other `async def` given to the host is covered by D79) is a coroutine function to
  Python code: Python's call of it makes the coroutine and runs nothing, and its body runs at its first send, like
  any other coroutine's, whether it is called by its name, through a parameter, a local, an attribute or a
  container element, by a plain function, a property, a decorator's wrapper or a callable object. The HOST's call
  (the framework invoking one of these functions) runs its first segment at that call, with no
  handled exception. Two calls start it at the call the same way, with no handled exception, where CPython starts it
  at its first send: a call of it as a value inside a module that defines no such function and imports nothing from
  the project (the function reached it through outside code), and a call made inside a protocol-mode coroutine
  body. A positional-argument count error of such a function is raised at its first send.
- **A generator closed by the engine** (`break` out of a `for` / `async for`, a destructuring): its `finally` runs at
  the `break`, as a return completion, where CPython throws GeneratorExit in later. In that cleanup `sys.exception()`
  shows the exception the generator was suspended under, else what the closing frame handles; an exception raised
  there is chained to neither, and a bare `raise` is `RuntimeError: No active exception to reraise` (CPython:
  GeneratorExit is the handled exception there).
- **A generator the program still holds, left early.** A loop's early exit (`break`, `return`, an exception) closes a
  generator or a coroutine wrapper (`coro.__await__()`), and so do the builtin consumers that stop early (`x in g`,
  `any(g)`, `zip(g, ...)`). CPython closes it only when nothing else refers to it (its reference count reaches zero):
  a generator the program keeps in a variable and continues later (`g = gen(); for x in g: break; next(g)`) is
  finished here, where CPython continues it. Closing at the loop exit is right whenever the loop held the last
  reference (`for x in gen(): break`, a local generator its function then drops). A generator still suspended when the
  program ends is not finalised (CPython runs its `finally` at interpreter shutdown).
- **The other iterators are never closed by a loop's exit**: `iter(list)`, dict and set views and their iterators,
  `map`, `zip`, `enumerate`, `filter`, `reversed` and the `itertools` objects keep their position when a loop over them
  is left early, as in CPython. An `itertools` object over a generator does not close that generator when the loop drops
  it (CPython does, when the `itertools` object held its last reference).

Swept by `tests/differential/generators/exc_state.py` (creation x what the coroutine does x where it is observed;
the kind of coroutine function x how it is reached x where it is sent x what runs before its first read).

### D12 — `@wasm`: a Python-number accumulator over a NumPy integer element is refused (v0.2.10, #493b)

An `Array[int32]` / `Array[uint8]` (generally: a NumPy integer or float dtype other than the int64 / float64
agreement kinds) element read as `a[i]` is a **NumPy scalar** under CPython + NumPy, and NumPy >= 2 follows
[NEP 50](https://numpy.org/neps/nep-0050-scalar-promotion.html): a Python `int` is a "weak" operand, so
`0 + np.int32(x)` is an `np.int32`, and NumPy integer arithmetic **wraps** at the dtype's range. In

```python
@wasm
def total(a: Array[int32]) -> int:
    s = 0
    for i in range(len(a)):
        s = s + a[i]        # refused: `s` holds a Python int, then a wrapping np.int32
    return s
```

the slot `s` holds a Python `int` before the loop and a wrapping NumPy scalar after the first add (CPython
returns e.g. `np.int32(-4)` for `[2**31 - 1, 2**31 - 1, -5, 3]`). The WASM fast path refuses a name/slot that
holds two number kinds (A2 / B.15; since the r2 fix the message is the binding authority's join text,
`[#493b join] local `s` is bound to a NumPy element value on one path and to a Python scalar on another ...`,
the same text for a parameter rebound to an element or a `for` target rebinding one), and the kernel stays on
the CPython path. The refusal names the fix: **convert the element where it is read**, `s = s + int(a[i])` (or
`float(a[i])` for a float accumulator) — the D.8 cell, a Python-int sum with no wrap, which compiles to WASM
and equals CPython + NumPy exactly. (If the wrapping NumPy sum is what you want, keep the accumulator a NumPy
scalar of the array's dtype from the start, e.g. `s = a[0]`: that compiles to the wrapping sum, returned as
the Python `int` of the same value per OD4(a).) This is a deliberate refusal, never a silent
wrap or a silent widening. Pinned by `tests/pythscribe/test_493b_np_accumulator_spot.py`; the image demo
kernels (`examples/wasm-use-cases/kernels.py::threshold_lum` / `sobel`) use the `int(img[...])` form.

### D13 — `@wasm` Array kernels: `numpy.ndarray` only; three agreement / index refusals (v0.2.10, #493b r1)

Three more deliberate refusals of the same family (each is CPython + NumPy's own answer through the exact fallback,
never a silent value; decided 2026-10-30):

- **Only an exact `numpy.ndarray` runs an `Array[...]` kernel on the WASM lane.** A `bytes`, `bytearray`,
  `array.array`, `memoryview` (of an ndarray too) or ctypes array argument runs the CPython body instead
  (`python_calls` +1; the fallback is logged once per binding), and is refused under `mode="server"`
  (`argument-not-exact`). Reason: the kernel computes NumPy ELEMENT
  semantics (the uint8 / int32 wrap, the float32 per-op rounding, NEP 50), which CPython applies only when `a[i]`
  is a NumPy scalar; for every other container `a[i]` is a Python `int` / `float` (`bytes([200, 100])`: `a[0] + a[1]`
  is `300`, never `44`). Pass an ndarray (`np.frombuffer(b, dtype=np.uint8)`) to get the kernel.
- **An accumulator compared against a `float32` element is refused at compile time** (`s = n; for ...: s = s + a[i];
  return s == f[0]` with `f: Array[float32]`, `s` an int or float accumulator). The two dynamic paths disagree: the
  Python scalar is cast to float32 (NEP 50), the NumPy scalar promotes to float64, so `16777217 == np.float32(16777216.0)`
  is `True` on one path and `False` on the other. The refusal names the fix: `float(s) == f[0]` (both paths a Python
  float, compared in float32) or `s == float(f[0])`. Against a `float64` element the comparison stays a value cell.
- **`math.floor(s)` / `math.ceil(s)` of an int accumulator past ±2^53 is refused at run time** (`WasmRefused`,
  `agree-refuse`): CPython floors a Python `int` exactly while `np.int64` goes through `float` and rounds, so no
  single value is right on both paths there; inside ±2^53 the result is the exact integer. `math.floor(a[i])` on an
  int64 element keeps NumPy's rounding; `int(s)` / `abs(s)` are exact everywhere.
- **A Python `bool` index on an Array is refused at compile time** (`a[True]`, `a[flag] = 7`): NumPy reads it as a
  mask (`a[True]` is a `(1, n)` view; `a[flag] = 7` writes every element). Write `a[int(flag)]` for the element.

Pinned by `tests/pythscribe/test_493b_mb1a_r1_spots.py` and `tests/pythscribe/test_493b_v4_nep50_pbt.py`.

On js+wasm, compiled code that passes a Python `int` to a `float` parameter of an Array kernel (`fk(a, 2)`, #581) gets
a loud boundary fault naming the `TypeError`, where CPython keeps the int. An Array kernel has no JS twin to reroute
to, and reading `2` as `2.0` would be a silent difference. Pass `float(n)`. Pinned by
`test_to_b4_compiled_caller_of_an_array_kernel_takes_the_exact_entry` in `tests/pythscribe/test_numeric_repr_493_m2_glue.py`.

### D14 — `type()` of a builtin callable is `function` (v0.2.10, J2a)

Every builtin callable is a JS function, so `type()` of one names `function`: a method descriptor (`bytes.hex`,
`list.append`; CPython `method_descriptor`), a slot wrapper (`float.__add__`; `wrapper_descriptor`), a builtin
classmethod or staticmethod read through its class (`float.fromhex`, `str.maketrans`; `builtin_function_or_method`),
a bound builtin method (`'a'.upper`) and a builtin function (`len`) alike. The descriptor PROTOCOL of these objects
is CPython's (`__get__`, `__objclass__`, `__self__`, identity, the receiver check and its text), and the data
descriptors (`float.real`, `range.start`) do carry CPython's `getset_descriptor` / `member_descriptor` types. Only
the type differs, and uniformly: every builtin callable shares the one `function` type, so `type(a) is type(b)` is
`True` between any two of them (CPython: `False` between, say, `bytes.hex` and `len`). A related text deviation: calling a slot wrapper on a wrong receiver (`float.__add__(5, 1)`) raises
CPython's `TypeError` with the method-descriptor wording ("doesn't apply to a 'int' object") where CPython says
"requires a 'float' object but received a 'int'". Pinned as `_xfail` rows `j2a_r5_type_*` and
`j2a_r5_slotwrap_*` in `tests/differential/corpus.d/j2a_r5.json`.

### D-B8-re — `re` on the JS path: `bytes` refused; `\d` / `\w` under `Field(pattern=)` are ASCII (v0.2.10, #554, #553)

- **What a `bytes` / `bytearray` pattern does (#554), case by case.** Each sentence is pinned by the generated rows
  of `tests/differential/corpus.d/re_bytes_554.json` (generator: `tests/pythscribe/test_b8_re_bytes_refusal.py`),
  which run through both `pyths compile` (`tests/differential/run.mjs`) and `pyths run`
  (`test_554_corpus_through_pyths_run`); row ids in brackets. `test_d_b8_re_doc_sentences_are_pinned` checks that
  every cited row exists and is judged the way its sentence says.
  - A `bytes` pattern on a `bytes` / `bytearray` subject, to any `re` function or `Pattern` method other than `sub` /
    `subn` with a `str` `repl`, is the LINC refusal `PythscribeRefused: LINC:A:re.*#bytes: re with a bytes pattern
    or subject is not supported by pythscribe (inclusion table; move it to @py / the server)` where CPython runs the
    call: loud and uncatchable (no `except` clause catches it; the program ends) [`re554_search_b_b`, `re554_findall_b_ba`,
    `re554_split_b_be`, ... (the 21 `_xfail` rows `re554_{search,match,fullmatch,findall,finditer,split,getattr_search}_b_{b,be,ba}`);
    a `bytes` or callable `repl`: `re554r3_sub_b_bytesrepl_za`, `re554r3_subn_b_callablerepl_za`]; so do
    `re.compile(b"...")` [`re554r2_compile_b`] and `re.escape` of a bytes-like [`re554r2_escape_b`,
    `re554r2_escape_ba`].
  - `re.sub` / `re.subn` with a `str` `repl` (a `class S(str)` one included) on a `bytes` pattern and a bytes-like
    subject raise a `TypeError`, not the LINC refusal: `re: bytes patterns are not supported by PythScribe;
    it runs on CPython (a str repl on a bytes pattern raises TypeError there when the pattern matches: expected a
    bytes-like object, str found)` (`S` in place of `str` for the subclass) [`re554_sub_b_b`, `re554_subn_b_ba`,
    `re554r3_sub_b_strsub_za`, `re554r3_subn_b_template_az`, ... (32 `_xfail` rows)]. When the pattern matches the
    subject, CPython raises a `TypeError` too (`sequence item <i>: expected a bytes-like object, str found`), so an
    `except TypeError` catches it on both [`re554r3_kind_sub_b_str_za`, `re554r3_kind_subn_b_strsub_ba`,
    `re554r3_kind_sub_b_template_az`, ... (the 24 normal rows `re554r3_kind_*`, which compare only the exception
    kind)]. When it does NOT match, CPython returns the subject unchanged and PythScribe still raises this TypeError
    [`re554_sub_b_be`, `re554r3_sub_b_str_nomatch`, `re554r3_subn_b_str_nomatch`]: telling the two apart needs the
    bytes engine.
  - A `bytearray` pattern raises CPython's own `TypeError: cannot use 'tuple' as a dict key (unhashable type:
    'bytearray')`, on any subject, `re.compile` included [`re554_search_ba_s`, `re554_search_ba_b`,
    `re554r2_compile_ba`, `re554r2_search_ba_subj_none`]. It is NOT the refusal.
  - A `bytes` pattern on a `str` subject raises CPython's own `TypeError: cannot use a bytes pattern on a string-like
    object` [`re554_search_b_s`, `re554_sub_b_se`]. It is NOT the refusal.

  The other type errors are CPython's too, in CPython's order (pattern, then `repl`, then subject): a `str` pattern
  on a bytes-like subject raises `cannot use a string pattern on a bytes-like object` [`re554_search_s_b`,
  `re554_compiled_search_b`]; a `bytes` template, or a `repl` callable returning a non-`str`, raises `sequence item
  <i>: expected str instance, <type> found` (`<i>` = the first non-`str` piece, `<type>` its type)
  [`re554_bytes_repl_1`, `re554r2_sub_callable_bytes_za`, `re554r2_sub_callable_int_za`,
  `re554r2_sub_callable_mix_aza`], while a callable's `None` adds nothing [`re554r2_sub_callable_none_aza`] (a callable is anything `callable()`
  accepts, an instance of a class with `__call__` included [`re554r3_sub_callrepl_instance_za`]); a `repl`
  that is neither a `str`, a bytes-like nor a callable raises `decoding to str: need a bytes-like object, <type>
  found` before the subject is looked at [`re554r3_sub_repl_none_s_za`, `re554r3_subn_repl_int_b_za`,
  `re554r3_sub_repl_tuple_s_subj_none`], or `unhashable type: '<type>'` when it is unhashable
  [`re554r3_sub_repl_list_s_za`, `re554r3_sub_repl_tuple_list_b_s`]; a subject that is neither a `str` nor a
  bytes-like raises `expected string or bytes-like object, got '<type>'` [`re554r2_search_s_subj_none`]. A pattern
  that is neither a `str` nor a `bytes` raises `first argument must be string or compiled pattern` when it is hashable
  [`re554r2_search_pat_none`, `re554r2_search_pat_int`]; an unhashable one (a list, a `class SH(str)` with
  `__hash__ = None`) raises CPython's cache-key `cannot use 'tuple' as a dict key (unhashable type: '<type>')`
  [`re554r2_search_pat_list`, `re554r3_search_pat_strsub_hash_none`], and one whose `__hash__` raises a `TypeError`
  (or returns a non-int) raises `cannot use 'tuple' as a dict key (<its message>)` [`re554r3_search_pat_hash_typeerror`,
  `re554r3_search_pat_hash_not_int`], a `TypeError` that an operation inside `__hash__` raises included
  [`re554r3_search_pat_hash_inline_typeerror`] (any other exception, a `TypeError` subclass or a user class merely named
  `TypeError` included, propagates as is [`re554r3_search_pat_hash_valueerror`,
  `re554r3_search_pat_hash_typeerror_subclass`, `re554r3_search_pat_hash_user_typeerror_class`]).
  `re.escape` escapes CPython's character set [`re554r3_escape_all`], returns a plain `str` for
  a `class S(str)` argument on both paths [`re554r3_escape_strsub`], and raises `decoding to str: need a bytes-like
  object, <type> found` for anything that is neither a `str` nor a bytes-like [`re554r3_escape_none`].
- **`Field(pattern=)` is not pydantic (#553).** The pattern is checked with the JS `RegExp` engine, so `\d` and
  `\w` are ASCII-only: `Field(pattern=r"^\d+$")` rejects `"١٢٣"` (Arabic-Indic digits) and `Field(pattern=r"^\w+$")`
  rejects `"é"`, both of which pydantic 2.14.3 accepts; the rejection is a `TypeError` (`M.s: must match pattern
  /^\d+$/`) where pydantic raises `ValidationError`. ASCII inputs agree (`"123"` accepted; `"12\n"` rejected by both).

### D-B8-ci — `--target wasm-edge` is not supported on Cloudflare Workers (v0.2.10, #571)

The `wasm-edge` loader compiles the base64-embedded module at load time (`WebAssembly.compile(<decoded bytes>)`, a
top-level `await` in the emitted file). Cloudflare Workers forbid compiling WebAssembly from bytes (they accept only a
module binding), so the Worker fails LOUDLY when the module loads, before it serves any request; it never falls back
silently and never returns a wrong value. Under `workerd` (2026-11-10) the startup error is
`Uncaught CompileError: WebAssembly.compile(): Wasm code generation disallowed by embedder`, raised at the loader's
`WebAssembly.compile` line. Until the module-binding loader lands (#571, with #557) `--target wasm-edge` is
unsupported on Workers, and `docs/ci.md` carries no Workers deployment recipe. The compiler still accepts the flag and
still writes a `wrangler.toml` and a `package.json` beside the output: that scaffold does not make the output
deployable.

### D15 — W1 — a lone surrogate in a `str` argument: carried where a twin answers, refused loudly where none does (v0.2.10)

A `@wasm` kernel's `str` crosses as UTF-8 (the A.4 strict codec, R-A4-10), and UTF-8 cannot hold a lone surrogate
(`'\ud800'`, `'\udc00'`). Where a twin answers, the value is carried and the result is CPython's: the `js+wasm` glue
re-runs the call on its JS twin, and the `@wasm` decorator re-runs the Python body (`op_str('\ud800', 1)` returns
`1`, as CPython does). Where no twin exists the call is a LOUD boundary refusal naming the parameter, never a
substituted U+FFFD: the browser shim (`list_buffer.mjs`, all three copies and the built Gradio chunk) and the
`wasm-edge` glue raise `RangeError` ("... holds a lone surrogate, which is not encodable as UTF-8; refused at the WASM
boundary (R-A4-10)"), `ServerKernel.call` raises `StrBoundaryRefused`, and the engine batch lane run with
`engine=wasm(fallback="raise")` (no fallback, by request) raises its own "row 0 is not valid UTF-8 (surrogates not
allowed ...) (N-7)". Pinned per host in
`tests/pythscribe/w1_sweep_pins.json` (`tests/pythscribe/test_w1_edge_sweep_580.py`).

### D16 — W1 — the browser shim's `list[float]` marshalling costs up to about 4 % (Windows) / 7.5 % (Linux) on marshal-heavy calls (v0.2.10)

The browser shim (`list_buffer.mjs`, all three copies and the built Gradio chunk) checks every element of a plain-Array
`list[float]` argument with the JS-host float rule (#580): a Number crosses, a float box crosses by its value, anything
else is refused loudly. Main copied the Array with V8's native `Float64Array.set`, which coerced a `true` to 1, a string
to NaN and `null` to 0 (a silent wrong value). The checked copy reads each slot once, in main's element order, and is
a JS loop, not the native copy: on a marshal-heavy call (`rms_gain([0.5] * n, 1.0)`, the shipped Gradio example) it
costs up to about 4 % of the call. Measured on Windows (Node 22.15, four paired rotated runs, A/A = two copies
of the previous shim): +1.1 .. +4.2 % at n = 1e5 against an A/A band of -0.8 .. +1.2 %, and +1.7 .. +4.0 % at n = 1e6
against -0.3 .. +2.9 %. On Linux (Node 22.23.4, twelve runs) the same paired bench measured +2.8 .. +7.4 % at n = 1e5
(median about +3.9 %, A/A -1.3 .. +1.3 %) and -1.3 .. -0.5 % at n = 1e6. The ceiling is pinned per host class: Windows
4.2 % at 1e5 and 4.0 % at 1e6, Linux 7.5 % at 1e5 and 4.0 % at 1e6. A `Float64Array` or `Float32Array` argument keeps
the native bulk copy (exact by construction) and pays nothing.

A faster variant (scan the Array for primitive Numbers, then copy with the native `Float64Array.set`) is not shipped:
it measured +37 .. +41 % (the scan is a second full pass), and it reads an accessor slot twice, so a getter returning
a number on the first read and a string on the second would be copied as a wrong value.

### D17 — W1 — a signalling NaN crosses the WASM boundary quieted (pre-existing; outside the NaN-sign contract) (v0.2.10)

A `float` (or `list[float]` element) holding a SIGNALLING NaN (exponent all ones, quiet bit clear, a non-zero payload,
e.g. bits `0x7ff4000000000001`) comes back with its quiet bit SET (`0x7ffc000000000001`) through the JS shim legs and
the glue; CPython 3.14.7 keeps every bit through `xs[i]`. The sign and the rest of the payload are kept, and a quiet NaN
with a payload (`0x7ff80000deadbeef`) crosses unchanged. IEEE-754 permits any operation to quiet a signalling NaN; the
owner's contract covers the sign of a NaN, not its quiet bit.

Whether the bit is set depends on how the JavaScript engine holds the number at that moment, so it differs between cells of
one host: a value read from an array the engine stores as raw doubles comes back quieted, the same value from an array it
stores as objects keeps every bit (two labelled cells of the sweep, `... in a double-storage array` and `... in an
object-storage array`). In Chromium it can also differ between two runs of one program on a busy machine.

The sweep pins the exact outcome of every cell in `tests/pythscribe/w1_sweep_pins.json`, by the rule in
`tests/pythscribe/_w1_sweep.py::reason` (the only difference must be the quiet bit of each signalling NaN). Under node, the
glue and the Python server the outcome must equal the pin. On the two Chromium legs (the Gradio shim copy and the built
chunk), a cell whose input holds a signalling NaN may also come back as the pinned bits with ONLY the quiet bit set
(`_w1_sweep.py::outcomes`); a different sign, exponent or other payload bit fails there too.

### D18 — W1 — host objects with conversion hooks in typed list params: refused at the boundary, never converted (deny-list; v0.2.10)

Coverage policy (REVIEW.md "Coverage policy"; the long tail is refused, never ported). A plain-Array `list[float]`
argument of a `@wasm` kernel called through the browser shim (`list_buffer.mjs`, all three copies and the built Gradio
chunk) admits exactly: a primitive JS Number (bit-exact, any value), and the runtime's own float box (`PyFloat`, an
integer-valued float such as `8.0`), read by its stored value without calling it. Booleans, strings, BigInts,
`null` / `undefined` and every other element are refused, as since #580. Refused too, and this is the deny-list entry:
any JS object carrying user conversion hooks as an element: an object with `valueOf`, `Symbol.toPrimitive` or
`toString` of its own or on its class (including `Symbol.toPrimitive = null`), a getter-bearing or `__pyfloat__`-branded
plain object, a Proxy (of anything, a float box included), a `Number` wrapper (`new Number(1.5)`) or a Number subclass
without the runtime's brand, a box with an own `__pyfloat__`. Such a value has no CPython counterpart in a `list[float]`
(a Python `list[float]` holds floats). The refusal is a `TypeError` naming the argument, the index and the element's
kind (`... param 0[3]: expected exactly a float (a number or a float box), got a Number object (not the runtime's float
box) ...`), and NO hook of the element is called, to admit it or to refuse it (the array itself is still read once per
index). Rounds 1-8 converted such an element with `Number(x)` (ECMA-262 ToPrimitive); that path is deleted. Since round
11 the float box is recognised by TRUST, never by its shape. Every box class the runtime (`PyFloat`) or a glue
(`__PyFloatW`) defines declares a private brand IN the class (`#pyFloatBrand;`), and registers its checker
(`static __pyIsBox(o) { return #pyFloatBrand in o; }`) ONCE per class, at load, in one checker registry. Separately
bundled modules share that registry through one own data property of `globalThis` under
`Symbol.for("pythscribe.float-box-checkers/2")`, created non-writable and non-configurable by the first module to
load. A checker is accepted only if its source is exactly a private-brand test of its own parameter, so a registered
checker runs no user code. The boundary admits a non-primitive element only if a registered checker says so
(`#x in o`: no trap, no property read), then reads the box's stored value. A registered box is admitted by that value
whatever hooks it carries (an own `valueOf`, a subclass override, a prototype swapped later). None is called, as
CPython reads a float subclass's stored double. Everything unregistered is refused with zero calls, whatever its
prototype claims: `new Number`, a Number subclass with the brand getter, `Object.setPrototypeOf(new Number(x),
PyFloat.prototype)`, a Number whose prototype is a Proxy, a Proxy of a box. If a page pre-defines that key with
anything but a plain registry function (an accessor, a Proxy, a bound or native function), each module keeps a
private registry. Boxes made by OTHER modules are then refused loudly, never admitted through a hook. Code that runs
before the first pythscribe module loads is the embedder and is trusted (it can already replace the intrinsics the
boundary captures at load). The per-box cost of the brand (one in-object slot; Codex's 3e6 boxed-arithmetic loop
+7.4..7.9% on Linux, Livermore within band) is an owner-accepted ceiling (2026-11-10).
A Python float-subclass instance (`class F(float)`, a plain object
holding its value) is not a Number object and is refused, as in round 9.
Pinned per kind in `tests/pythscribe/w1_sweep_pins.json` (the admit/refuse axis of `tests/pythscribe/_w1_sweep.py`). The
LROUTE single deny-list authority absorbs this entry later.

An `Array[dtype]` argument that is no buffer at all (`None`, a number, a str, a dict, a set, a tuple, a generator, a plain
list where a TypedArray is expected) is refused with CPython's KIND, `TypeError`, and a pinned message (`... Array[float64]
expects a Float64Array buffer; got null, which is not a buffer — refused, never read`): the boundary cannot know the
kernel body's own CPython message, and where CPython would return (`x[0]` of a tuple) the refusal is this documented
contract. A twin-bearing `js+wasm` glue re-runs such a call on its exact JS twin.

PINNED DEVIATION (W1 r10): a `bytes` argument. On the JS hosts `bytes` is a `Uint8Array`, an ArrayBuffer view, so it is
not "no buffer": into an `Array[uint8]` it crosses as the uint8 buffer it is; into any other dtype it is a buffer of the
WRONG dtype and keeps that refusal, a `RangeError` (`... Array[float64] expects a Float64Array buffer (dtype/width match);
got Uint8Array — refused (never read at the wrong width)`), unchanged from main. CPython itself returns there (`b"ab"[0]`
is `97`), so neither TypeError nor RangeError is CPython's kind; a TypeError would need a special case for one view type,
splitting the wrong-dtype refusal (the one the twin reroute keys on) in two. Loud, exact, pinned by
`test_bytes_argument_is_the_pinned_wrong_dtype_deviation`.

### D19 — `range` is materialised: more than 2**32-1 items is an OverflowError at construction (v0.2.10, jsc1)

A `range` on the JS target is a branded JS array built when the range is created (`for i in range(...)` loops
never build it), so a range of more than 2**32-1 items raises `OverflowError: range() result has too many items`
at `range(...)` itself, where CPython builds the range lazily and only `len()` of a range past `sys.maxsize`
raises (`OverflowError: Python int too large to convert to C ssize_t`); `range(2**32)[5]` and `7 in range(2**40)`
answer in CPython and raise here. Every range that fits is exact (BigInt bounds included). Pinned as the `_xfail`
row `jsc1_r2_range_maxsize` in `tests/differential/corpus.d/jsc1_r2.json`.

### D20 — `id()` is not supported (v0.2.10, #533)

`id` is refused at compile time (`builtin 'id' is not supported yet`), in call and in value position. Python's
identity is a property of an object in the process; the JS value representation does not carry it for immutable
values (two equal computed ints are one JS value) and gives some Python objects more than one JS object (a builtin
type reached through a class's `__mro__` and by its name), so no answer here could be relied on. Compare objects
with `is`; key a table by the object itself.

### D21 — a dict view has no `.mapping` (v0.2.10, #543)

`d.keys().mapping` (and the same attribute of `values()` / `items()` views) is a read-only `mappingproxy` in
CPython, a type the JS runtime does not provide; the read raises `AttributeError: 'dict_keys' object has no
attribute 'mapping'`.

A view is used in the expression that creates it: `for k in d.keys()`, `list(d.items())`, `set(d.keys())`,
`sorted(d.values())`, `len(d.keys())`, `'a' in d.keys()`. A loop over a view reads the dict at each step, as in
CPython: a change of the dict's size during the loop raises `RuntimeError: dictionary changed size during iteration`.
A view kept beyond that expression (stored in a name, passed to a function, or an operand of `==` or of a set
operator) is refused at run time with `LINC:T:dict_keys.*#escape` (`dict_values`, `dict_items` likewise), because
it would not follow later changes of its dict; build what you need where the view is made (`list(d.keys())`,
`set(d.keys()) | other`). A loop over a view whose dict changes its keys but not its size (a delete and an insert)
is refused with `LINC:T:dict_keys.*#mutated`, because CPython's result there depends on its hash-table layout;
iterate a copy (`list(d.keys())`).

### D22 — the name `TypeError` is bound per module (v0.2.10, jsc1, #545)

A compiled module that uses `TypeError` in an `except`, a `raise` of a class expression or a class base imports the
runtime's TypeError class; any other module's `TypeError` is the JS global `TypeError` (the runtime treats both as
Python's TypeError: `isinstance`, `issubclass`, `except TypeError`, `type(e).__mro__`, `__module__` and the
chaining attributes agree). The one observable difference is IDENTITY in a module of the second kind:
`type(TypeError()) is TypeError` and `TypeError.__mro__[0] is TypeError` are `False` there (CPython `True`). Pinned
as the `_xfail` rows `jsc1_r3_typeerror_identity`, `jsc1_r3_runtime_raised_*_identity` and `jsc1_r3_exctype_TypeError`;
backlog B-R3e (one binding for the name in every module, the inline `pyths run` runtime included).

### D23 — `bytearray += <itself>` appends instead of raising BufferError (v0.2.10, jsc1, #542)

CPython's `b += b` on a bytearray raises `BufferError: Existing exports of data: object cannot be re-sized`: the
right operand's buffer is exported while the left one resizes. The JS target has no buffer-export model, so the
in-place concatenation appends a snapshot of the operand (`b` becomes `b + b`). `b.extend(b)`, `b[0:0] = b` and
`b *= 2` match CPython. Pinned as the `_xfail` row `jsc1_r4_alias_iadd_self`; backlog B-R4a.

### D24 — an exception class with several exception bases: one constructor chain (v0.2.10, jsc1, #545)

A class with several exception bases is created as in CPython: `type.__new__`'s layout check runs on the base objects
(`TypeError: multiple bases have instance lay-out conflict` for `class X(OSError, AttributeError)`, by whatever
expression names a base), the MRO is C3's, `C.__base__` is the base whose layout wins, `except <any base>` /
`isinstance` / `issubclass` follow the MRO, and the instance is built by the layout base (`class VO(ValueError,
OSError)` is constructed as an OSError: `errno`, `strerror`). The one difference: a compiled exception class's
`__init__` is its JavaScript constructor, so `super().__init__(...)` continues along the layout base's chain only. When
two exception bases EACH define `__init__` and cooperate through `super()`, the second one's `__init__` does not run
(CPython runs both, in MRO order). Pinned as the `_xfail` row `jsc1_r3d_mro_coop_init`; backlog B-R3j.

### D25 — a str literal holding a lone surrogate is refused at compile time (v0.2.10, #603)

CPython accepts a `\uXXXX` / `\UXXXXXXXX` escape whose value is a surrogate (U+D800..U+DFFF) and stores that code point
in the str. A compiled str is a JavaScript string of UTF-16 code units, whose searching, splitting and joining work on
code units: a lone surrogate there would match half of an astral character (`'\ud800' in '\U00010000'` would be
`True`) and two of them would join into one character. So a str literal whose DECODED value holds a lone surrogate is
refused at compile time, naming the escape and its index in the literal:

```
refusal:lone-surrogate-literal: the string literal holds the lone surrogate U+D800 (escape `\ud800` at index 0 of its value); ...
```

This covers every literal CPython decodes: `'...'`, `"..."`, triple-quoted strings and docstrings, each piece of an
implicit concatenation, f-string literal parts and f-string format-spec text, at any nesting depth (an f-string
inside a replacement field, inside a tuple, list or call there, or inside a field of a format spec). Unaffected (they hold no lone surrogate):
raw literals (`r'\ud800'` is six characters), bytes literals (`\u` is not a bytes escape), an escaped backslash
(`'\\ud800'`), comments, and every other code point, including U+D7FF, U+E000 and the plane-13 code points U+DD800..
(CPython itself refuses a docstring holding a lone surrogate, with `UnicodeEncodeError`.) A lone surrogate built at run
time (`chr(0xD800)`) is not refused; it still meets the code-unit operations described above (`chr(0xD800) in
'\U00010000'` is `True`).

### D26 — `@wasm` JS calls: a view of a shared memory's buffer the boundary never saw is accepted (v0.2.10, #645)

An argument of a `@wasm` kernel's JS `call` (a 1-D `Array[...]`, a row of a 2-D one, or a value at any depth) that views
the kernel's OWN linear memory is refused with key `arg-aliases-linear-memory`, before anything is allocated, whenever
the boundary can prove the buffer is that memory's: the memory's current buffer, every buffer the boundary saw as its
current one (at `instantiate`, at the start and end of every call, at each decision), and every buffer this realm's
`memory.buffer` getter handed out, however many growths later and whatever its length (zero included). Any other
buffer, including a foreign `SharedArrayBuffer` of any size that the caller froze, sealed or made non-extensible, and
another `WebAssembly.Memory`'s buffer, is accepted and copied, as in v0.2.9.

Residual: on a SHARED memory, a `SharedArrayBuffer` the caller obtained while it was the memory's current buffer, but
never through this realm's getter and never while a call or `instantiate` saw it (through another realm's getter, or
an original getter captured before the boundary's module loaded), is accepted once it is no longer current: after a
growth the caller made outside the boundary (`memory.grow`, a direct export call that grows), and, in V8, after a
growth of ANY shared memory of the agent (V8 then hands out a new buffer object for every shared memory, of the same
length over the same storage). JavaScript relates two buffer objects over one shared block by no operation that does
not write to it, so such a buffer cannot be told from a foreign one; the kernel then reads a copy of the memory taken
at the call. A structured clone of a memory's buffer (`postMessage`, `structuredClone`) is the same case. On a
non-shared memory the same buffer is detached by the growth and refused loudly as detached.

### D27 — a dict lookup restarted by `__eq__` that clears or refills the dict (v0.2.10)

While a dict lookup compares a stored key with `__eq__`, the comparison may change the dict. CPython then decides
whether to search again by comparing the dict's keys TABLE and the slot's key object with those it saw before the
call (`Objects/dictobject.c::compare_generic`), and PythScribe makes the same decision.

When `__eq__` clears the dict and refills it, whether the new table is "the same table" depends on CPython's memory
allocator: the new table is the same only if the allocator happens to hand back the memory of the one that was freed.
That depends on the platform and on unrelated allocations, so CPython itself answers differently on different
machines. PythScribe uses one fixed rule: a table allocated at the same size as a table the dict released earlier
(by `clear()` or by growing) is the same table; a table of any other size is a new one. So a refill that brings the
dict back to the size it had when the comparison started does not search again; any other refill does.

A primitive key (an int, str or float) has no object identity (as in D9): if `__eq__` deletes such a key and inserts
a different but equal object, CPython searches again and PythScribe does not.

## Performance: not tuned in this release (v0.2.10)

This release puts Python's results first: where giving CPython's result and being fast pulled apart, CPython's result
won. Speed has not been tuned, and performance will be optimised later. Results are not affected.

Compiled code is slower than the same job written in regular JavaScript in several places, among them:

- arithmetic loops over lists of floats on the JavaScript backend (each operation goes through a helper that keeps
  Python's `int` / `float` rules);
- creating class instances, and `dict`, `list` and `set` literals;
- a number of string and container operations, which are also slower than in 0.2.9;
- `re`: a `.` in a pattern searched over text that holds a character above U+00FF takes about twice the time of the
  same JavaScript regular expression, and with `re.IGNORECASE` together with `\w`, `\b` or a back-reference each new
  subject string is read to its end before matching (microseconds for a field, milliseconds for a text of a million
  characters);
- a missing-key lookup in a `defaultdict`;
- reading `__name__` in a module compiled with `pyths compile`: a few nanoseconds more than reading a constant.

A numeric function that matters can be compiled to WebAssembly with `@wasm`; the data engine (`engine=wasm`) is not
affected by the points above.
## JavaScript backend: residual divergences recorded at release (v0.2.10)

Each of these differs from CPython 3.14 in this release; they are listed so that none is a surprise.

- **Names the runtime itself uses.** A class attribute named `prototype` or `length` stops class creation with a
  JavaScript `TypeError` (`Cannot assign to read only property`); `def constructor` in a class body is refused at
  compile time, and a class-level function named `constructor` read through an instance is the plain function, not a
  bound method. Attribute names that start with `__py` are reserved by the runtime: a program attribute of that name
  is hidden from `getattr`, `dir` and `copy`. `getattr(obj.method, "toString")` returns the JavaScript function a method object
  inherits (CPython raises `AttributeError`).
- **A function of the class used as a value inside its own class body.** A method put into a container in the class
  body (`handlers = [helper]`) or used there as a decorator (`@deco` on a later method, where `deco` is a function
  of the same class) is treated as a method of the class when it is called later: the call raises `TypeError:
  C.helper() takes 1 positional argument but 2 were given` where CPython calls the plain function. Define the helper
  at module level, or build the container after the class (`C.handlers = [C.helper]`).
- **A missing attribute that reads `None`.** An absent attribute of a dataclass instance (`P(1).y`) is `None`, not
  `AttributeError`. A builtin method's `__qualname__`
  (`{}.get.__qualname__`) is `None` (CPython `'dict.get'`).
- **`super()`.** `super().g.__name__` is `'bound g'` (CPython `'g'`), and a missing attribute of `super()` is `None`;
  `super()` used as a value is refused at compile time.
- **Calls of renamed or subclassed builtins.** `L = list; L()` raises `TypeError: L is not a constructor`;
  `L[int]` for `class L(list)` raises `TypeError: type 'L' is not subscriptable` (CPython returns a
  `types.GenericAlias`); `from dataclasses import replace` compiles, and a call of `replace` raises `ReferenceError`.
- **Errors of another kind.** `len(object())` returns `0` (CPython `TypeError`). A recursion that overflows the stack
  raises the engine's `RangeError: Maximum call stack size exceeded`, not `RecursionError`, so `except RecursionError`
  does not catch it (see "Stack overflow and allocation failure raise `RangeError`" below). A free variable read
  before its enclosing function assigns it raises `UnboundLocalError` (CPython `NameError`, with the same message
  start). `Counter.most_common(n)` with a negative `n` returns all but the last
  `-n` pairs (CPython `[]`).
- **Lists and tuples handed to or from JavaScript.** A list or tuple created by Python code is copied as CPython
  copies it (`list(x)`, `x[:]`, `x.copy()`, `sorted(x)`, ...) even if JavaScript code replaced its `constructor`
  property; a JavaScript array passed in from the host is copied with the host's own `Array` methods, so a host
  array whose `constructor` was replaced may give an object of the host's choosing.

### An attribute named `length` on a `list` or `tuple` subclass instance resizes it (v0.2.10, #655)

```python
class L(list):
    pass

o = L([1, 2, 3])
o.length = 1
print(len(o), list(o))   # CPython: 3 [1, 2, 3]   here: 1 [1]
```

An instance of a `list` or `tuple` subclass is backed by a JavaScript array, and `o.length = n` sets its length: it
truncates the sequence or pads it with `None` (`o.length = 5` gives `[1, 2, 3, None, None]`), where CPython adds an
ordinary instance attribute. This is silent. Reading `o.length` afterwards raises `AttributeError`, and
`setattr(o, "length", n)` is refused at run time (`LINC:B:builtins.setattr#call`). An attribute named after a JavaScript
array method breaks the list's own methods: after `o.push = 7`, `o.append(4)` raises a JavaScript `TypeError`. On a
`bytearray` subclass, `o.length = n` raises a JavaScript `TypeError`. Give such attributes another name.

### Writes into another module (v0.2.10, #622)

- **A module's globals are read-only from outside.** `m.X = 3` or `setattr(m, "X", 3)` on an imported module raises a
  JavaScript `TypeError: Cannot assign to read only property 'X' of object '[object Module]'` (in `pyths bundle`
  output: `Cannot set property X of #<Object> which has only a getter`). CPython rebinds the global.
- **A method replaced on a class from another module is not called.** After `from m import C` and `C.get = f` (or
  `m.C.get = f`), `C.get is f` is `True`, but `C().get()` still runs the original method; CPython runs `f`. This is
  silent.

Give the module a function that changes its own state (`def set_x(v): global X; X = v`), and override a method in a
subclass (`class D(C): def get(self): ...`) instead of patching the imported class.

### Stack overflow and allocation failure raise `RangeError` (v0.2.10, #629)

- **No recursion limit.** `sys.getrecursionlimit` and `sys.setrecursionlimit` are refused at compile time. A recursion
  runs until the JavaScript stack is exhausted, so a depth CPython stops at its default limit of 1000 can return a value
  here (a 5000-deep recursion returns on Node.js 22).
- **The overflow is a `RangeError`.** It raises `RangeError: Maximum call stack size exceeded`, not `RecursionError`:
  `except RecursionError` and `except RuntimeError` do not catch it, `except Exception` does, and
  `type(e).__name__` is `'RangeError'`.
- **Allocation limits are the engine's.** `"a" * 2**29` raises `MemoryError` (CPython builds the string). A string
  built past the engine's maximum length by `+`, `str.join` or an f-string raises `RangeError: Invalid string length`,
  which `except MemoryError` does not catch.

To bound a recursion, count its depth in the program and raise your own exception.

### `from <your module> import *`: use the relative form or name the imports (v0.2.10, #669)

A star import of one of your own modules is supported in its relative form inside a package (`from .helpers import *`).
The absolute form (`from helpers import *`) binds no names: the compiler warns, and a use of an imported name raises a
JavaScript `ReferenceError` at run time. Because the compiler cannot see which names such an import brings in, a module
that contains one and calls any of these builtins is refused at compile time (`LINC:B:builtins.<name>#star`): `abs`,
`ascii`, `bin`, `bool`, `chr`, `dict`, `float`, `format`, `frozenset`, `hash`, `hex`, `id`, `input`, `int`, `len`,
`list`, `max`, `min`, `oct`, `ord`, `repr`, `round`, `set`, `sorted`, `str`, `sum`, `tuple`.

```python
from helpers import *        # warning: binds no names
print(len([1, 2]))           # refused: LINC:B:builtins.len#star
```

Write `from helpers import width` (or the relative star import). Star imports of standard-library modules
(`from math import *`) are not affected.

### A class held in a variable or passed as an argument cannot be called (v0.2.10, #679)

```python
class A:
    def __init__(self, v):
        self.v = v


def make(cls, v):
    return cls(v)


f = A
print(f(1).v)            # CPython: 1    here: TypeError: Class constructor A cannot be invoked without 'new'
print(make(A, 2).v)      # CPython: 2    here: the same TypeError
```

Call the class by its own name (`A(1)`), or pass a function that does (`lambda v: A(v)`).
### Some standard-library functions ignore extra positional arguments (v0.2.10, #513)

Most standard-library functions check the argument count and the keyword names as CPython does, at compile time
(`LINC:A:<module>.<name>#arity`) or at the call (`TypeError: ... got an unexpected keyword argument ...`). Some still
drop extra positional arguments where CPython raises `TypeError`: `re.search("a", "xa", 0, 5)` returns a match
(CPython: `TypeError: search() takes from 2 to 3 positional arguments but 4 were given`). The same holds for
`re.match`, `re.split`, a compiled pattern's `search`, `itertools.islice`, `collections.Counter.most_common`,
`json.loads` and `functools.reduce`, among others. Pass only the arguments CPython's signature accepts.

### Host JavaScript values that imitate a runtime float (v0.2.10, #665)

Operators, `repr`, `str` and `type()` recognise a runtime float by a `__pyfloat__` property, so a host JavaScript value
can pass for one. A plain object with a `__pyfloat__` getter and a `valueOf` is used as a float (the getter and
`valueOf` run). A host subclass of the runtime's float class that overrides `valueOf` is used with that value. A
`Proxy` of a runtime float reports `type()` `float`, but arithmetic, `repr` and `str` on it raise a JavaScript
`TypeError` (`Number.prototype.valueOf requires that 'this' be a Number`). These values are outside the guarantees
(see "Host JavaScript values" in the coverage policy above); pass plain numbers.

### An attribute named `__crm` outside a class stops the compile (v0.2.10)

`obj.__crm` in a function or at module level (inside a class body Python renames it, and that form works) stops the
compile with an internal error that mentions `__crm`. The name is used by the runtime's own loader. Choose another
attribute name.

### D28 — class forms refused at compile time (v0.2.10)

These class forms have no JavaScript equivalent, or compile to a JavaScript construct that behaves differently,
so a program that uses one is refused at compile time. The diagnostic starts with the key, names the class and the
member, and says what to write instead. Each refusal is checked where the class, the store, the import or the call
is compiled, at any depth (a nested class, a class inside a function, a subclass).

| Key | Refused | Write instead |
|---|---|---|
| `class-form:del` | a class that defines or binds `__del__` (reference-count finalisation never runs in JavaScript) | a `close()` method, or a `with` block (`__enter__` / `__exit__`) |
| `class-form:dataclass-post-init` | a `@dataclass` class with a `__post_init__` method, its own or inherited from a class of the module (the generated `__init__` does not call it) | a `@classmethod` factory that computes the derived fields, or a plain class with its own `__init__` |
| `class-form:dataclass-init-false-no-default` | a `@dataclass` field declared `field(init=False)` with neither `default` nor `default_factory` (CPython leaves the attribute unset until a later store) | a `default` or a `default_factory` on the field |
| `class-form:accessor-params` | a `@property` getter, `.setter` or `.deleter` with more parameters than the property passes (getter and deleter: `self`; setter: `self, value`), including `*args`, `**kwargs` and keyword-only parameters | exactly those parameters; a method for a computation that takes arguments |
| `class-form:static-over-property` | a `@staticmethod` or `@classmethod` in a subclass that overrides a `property` of the same name on the first-base chain | another name, or a property over the property (a plain method or a class value over a property compiles) |
| `class-form:method-assign` | `C.name = f` after the class body, where `C` is a class of the module, `f` a function defined with `def` and `name` the name of a method of a builtin type (`get`, `keys`, `append`, `split`, ...) that the program calls anywhere in the module (the check goes by the method name: `C().get()` counts, and so does a `{...}.get(...)` call on a dict): the call reaches the builtin method's lowering, which does not pass the instance | the method in the class body, or a subclass that overrides it (a `lambda` stored on the class compiles; another method name, or a call through the class, `C.get(C())`, compiles) |
| `class-form:local-import-rebinds-class` | an `import` inside a function or class body that binds the name of a class the module already defined, when that name does not start with a capital letter | import under another name (`import math as m`) |
| `callable-arg:class` | a class of the module (a plain class, a `@dataclass`, an exception class; by its name, `Outer.Inner`, or a name bound once to it) as the callable of `functools.partial`, `itertools.starmap`, `collections.defaultdict` or `itertools.accumulate`; a `partial` only where every call of it passes no keyword (a keyword call constructs the class). Where the compiler cannot see the class (a parameter, a call result, a container), and for a builtin exception class, the call raises `TypeError` with the same key | `lambda *a: A(*a)` (for `defaultdict`, `lambda: A()`) |
| `callable-arg:callable-instance` | an instance whose class (or a base of the module) defines `__call__` (the call of the class, or a name bound once to it) in the same four places, under the same `partial` rule; where the compiler cannot see it, the call raises `TypeError` with the same key | `lambda *a: t(*a)` (for `defaultdict`, `lambda: t()`) |

### D29 — `asyncio`: a name the module does not export is refused at compile time (v0.2.10, #683)

A static read `asyncio.<name>` (also through `import asyncio as aio`) of a name the shipped `asyncio` module does not
export is refused at compile time with the inclusion-table key, for example
`LINC:A:asyncio.Event: ...`. The module exports `run`, `gather`, `sleep`, `ensure_future`, `wait_first` and
`gather_settled`. So `asyncio.Event()`, `asyncio.Lock()`, `asyncio.Queue()`, `asyncio.create_task(...)` and
`asyncio.__name__` are compile errors, not a JavaScript `TypeError` or a silent `None` at run time. Use
`asyncio.ensure_future` where a program would call `create_task`.

### D30 — inside `@component` / `@psx`, only element-list names are elements (v0.2.10, #697, #698)

A lower-case call inside `@component` / `@psx` lowers to an element only when its name is on the element list
(`react.rs::is_html_element`, 129 names) and the program does not bind it. Any other lower-case call of a name the
program does not bind is refused (`PSX:not-an-element`), and a list name the program binds and calls there is refused
(`PSX:element-collision`; rename it or use a Capitalized component). HTML elements not on the list (`ins`, `del`,
`data`, `search`, `font`, SVG `tspan`, ...) are refused rather than lowered; use `create_element("ins", ...)`.

### D31 — `from typing / dataclasses / asyncio / importlib import <name>`: names PythScribe does not provide are refused at compile time (v0.2.10, #697)

A from-import of a name PythScribe does not provide is refused at compile time with its table key
(`LINC:A:<module>.<name>`). For `asyncio` and `importlib` the refusal is at the import statement, whether or not the
name is used. For `typing` and `dataclasses` it is at the first place the program reads the name at run time (as a
value, as a callee, or as the class of a dataclass field); a name that is only imported, or only written in
annotations, compiles. Provided: `dataclasses` `dataclass`, `field`, `Field`;
`asyncio` the names its runtime module exports (`run`, `gather`, `sleep`, `ensure_future`, `gather_settled`,
`wait_first`); `importlib` `import_module`; `typing` its annotation forms (`Optional`, `List`, `Literal`, `Callable`,
`Any`, `Union`, ... ; erased by the compiler). Refused: `dataclasses.replace` / `asdict` / `fields` / ..., and the
typing names whose use is a value (`cast`, `TypeVar`, `Generic`, `Protocol`, `NamedTuple`, `TypedDict`, `NewType`,
`overload`, `final`, `TYPE_CHECKING`, ...). A provided typing name read as a value (`Color = Literal["r", "g"]`)
still fails at load (ReferenceError). The other table modules were already checked by their table rows, and
`__future__` by its directive table.

### D32 — `@wasm`: the text of a float `**` overflow on a host that cannot name its platform (v0.2.10, #565)

A float `**` whose result overflows raises `OverflowError(34, <text>)` in CPython, where `<text>` is the C library's
`strerror(ERANGE)` on the machine running Python: `'Numerical result out of range'` with glibc (Linux),
`'Result too large'` on Windows, macOS and the BSDs. A compiled kernel gives the same text on each host:

- the pip runtime (`ServerKernel`, `engine=wasm`) asks its own C library (`os.strerror`);
- the npm glue and the browser shims, under Node, Deno or Bun, read `process.platform`: `linux` gives glibc's text,
  every other platform gives `'Result too large'`.

A browser has no platform to read, so the shims and the Gradio / Streamlit components there use `'Result too large'`
(the Windows and macOS text). Linux with musl libc (Alpine) reports `linux` too, so a JS host there gives glibc's
text, where CPython built against musl says `'Result not representable'`.

A function that stays on the JavaScript backend (not compiled to WASM) raises `'Result too large'` on every host,
Linux Node included: the JS runtime's `float_pow` port (`runtime/src/operators.js` `__pyPowOpFail`,
`runtime/src/stdlib/random.js` `__pwFail`) does not read the platform yet.

### D33 — `@wasm`: a function that raises or handles an exception class of its own module is not compiled to WebAssembly (#585, #761, #767)

A WebAssembly function holds no Python class. A function that raises a class its module defines
(`class E(ValueError): ...`, then `raise E("m")`), names one in an `except`, or reads the name of a function that does
either (calls it, or hands it on: `fn = g`, `map(g, xs)`), is therefore not compiled to WebAssembly, and it runs where
the class is the real one:

- `--target js` and `--target js+wasm`: as JavaScript, in the same module. The other functions of the module are
  compiled as before;
- `@wasm`, `engine=wasm`, pandas and polars: on CPython.

`except E`, `isinstance`, `args`, `str`, `repr`, the class's own `__init__` and its attributes are CPython's there.

A target with no JavaScript body to run (`wasm`, `wasm-edge`, `wasi`, `deno`) leaves such a function out, and the
compiler says so by default:

    warning: function `f` is not in the deno output: [exc-user-class] `f` raises or handles `E`, a class of its own module: ...

The key is `[exc-user-class]`. It is `[exc-shadow]` instead for a function that itself names a module class called
after one of the builtin exceptions the WebAssembly error channel raises or catches (`ArithmeticError`,
`AssertionError`, `AttributeError`, `BaseException`, `Exception`, `IndexError`, `KeyError`, `LookupError`,
`OverflowError`, `RuntimeError`, `TypeError`, `ValueError`, `ZeroDivisionError`). A class named after another builtin
(`class TimeoutError(Exception)`), and every function that reaches such a class through a function it calls, gets
`[exc-user-class]`. `--quiet` turns the warning off. If no function is left to compile, `wasm-edge`, `wasi` and `deno`
fail with "requires at least one WASM-eligible function", after the warnings; `wasm` warns "No WASM-eligible functions
found". To compile the function, raise a builtin exception: a raise of a builtin exception class with a message stays
in the WebAssembly function.

An explicit `@wasm` on such a function is a warning under `--target js+wasm` (`` `@wasm` function `f` runs as
JavaScript``), and the function runs as JavaScript. On a target without a JavaScript body it stays an error
(`` `@wasm` on function `f` cannot be honored``). Only a class of the module makes it a warning: a function refused
`[exc-shadow]` for a builtin name that no class of the module binds (for example `except ArithmeticError` in a module
with no class) keeps the error, and gets no default line.

A module compiled by an earlier version may still hold such a function. It loads and behaves as it did: the pip host
with the module bound raises the module's own class and runs the Python function when the class is no longer the one
that was compiled. A host without the module (the browser and Node shims, the Gradio and Streamlit components) raises
an `Error` that carries the class's name and the names of its bases. Where the module has no fixed row for the class
(a module without the class rows, or a class the module marks as rebound), the `Error` is named `Exception` and its
text begins `Exception (custom exception, code N)`, N being the class's code (100 or more).

The pip host keeps its own data about an exception of a user class (`wasm_err_code`, the host note) outside the object
(read it with `pythscribe.runtime.status.err_code_of`); only exceptions of builtin classes carry `.wasm_err_code` and
the note.

### D34 — `pyths bundle` refuses a program that imports a standard-library module or another runtime-package module (v0.2.10, #701)

A bundle carries the PythScribe runtime but no standard-library module (`math`, `json`, `itertools`, ...) and no
other `pyths-runtime` package module. When the entry file, or any module it bundles, imports one, in any form
(`import m`, `import m as n`, `from m import a`, `from m import *`, an import inside a function), `pyths bundle`
stops with `BUNDLE:M:<module>`, naming the file and the line, and writes no file. Such a program runs with
`pyths run`, or with `pyths compile` and the `pyths-runtime` package installed.

### D35 — a class attribute named `prototype` is refused at compile time (v0.2.10, #689)

A JavaScript class owns a member named `prototype` that cannot be replaced, so a Python class cannot keep an
attribute of that name on the class object. These are refused at compile time with `CLASSNS:prototype`, naming the
class: a value assigned in the class body (`prototype = 1`), a `@classmethod` or `@staticmethod` named `prototype`,
and a store written after the class (`C.prototype = v`, `setattr(C, 'prototype', v)`). The store check goes by the
spelled name, so it also fires where `C` is a parameter or local variable spelled like a class of the module.
A method named `prototype`, an instance attribute (`self.prototype = v`) and a dataclass field of that name compile
and behave as in CPython, and so do class attributes named `name` and `length`. Rename the attribute.

### D36 — `@wasm`: two `Array` arguments that share storage are refused when the kernel writes one (v0.2.10, #709)

Each `Array` argument of a `@wasm` kernel crosses into the kernel as its own copy. When two `Array` arguments of one
call share storage and the kernel writes at least one of them, the call is refused before the kernel runs, with key
`args-share-storage`, and both arguments are left as they were. Sharing storage means: the same object; two views of
one buffer whose byte ranges overlap, whatever their element types; or, for a 2-D argument, a row of one shared with
the other. In CPython both parameters name one object, so a write through one is seen through the other; PythScribe
does not reproduce that. Pass a copy (`x.slice()` in JavaScript, `x.copy()` in NumPy) to run the call.

The refusal is a `RangeError` whose `key` is `args-share-storage` on the JavaScript glue and on `call` in
`pythscribe/ffi/list_buffer.mjs`, and `PythscribeAliasingError` (whose `key` is the same) on the Python server path.
Distinct arrays, views of one buffer whose ranges do not overlap, an empty view, and the same array passed twice to a
kernel that writes neither run as before. On `call`, the module's own `mutates` declaration decides whether the kernel
writes an argument; a `readBack` request copies an argument out and does not count as a write. A module compiled by an earlier release carries no such declaration; for it, a `readBack` request is taken as a write. A kernel calling
another kernel inside the module passes the one array itself, as CPython does.

### D37 — the runtime's own `__py…__` property names are refused at compile time (v0.2.10, #665)

The JavaScript runtime recognises its own values (a float, a complex, a tuple, a frozenset, an iterator, a type
object, ...) by a property it sets on them, and a Python attribute is a JavaScript property of the same name. So a
program cannot use these 60 names, listed in `crates/pyths_codegen_js/src/brand_names.txt`: `__pyalias__`
`__pyboundfunc__` `__pyboundself__` `__pybuiltinbase__` `__pyclassattrfn__` `__pyclsfwd__` `__pycomplex__`
`__pycoro__` `__pycorofn__` `__pydatadescr__` `__pydel__` `__pydelcount__` `__pydotted__` `__pyexc__` `__pyfloat__`
`__pyfrozen__` `__pygenfn__` `__pygenname__` `__pygenrun__` `__pygenstarted__` `__pyhostmsg__` `__pyimpls__`
`__pyiter__` `__pyitercoro__` `__pyitertype__` `__pykw__` `__pykwbind__` `__pykwnames__` `__pykwonly__` `__pykwvar__`
`__pylincname__` `__pylincowner__` `__pylincuser__` `__pymetarepr__` `__pymethdescr__` `__pymethkinds__`
`__pymethtwin__` `__pymro__` `__pynamedtuple__` `__pyndef__` `__pyobjinit__` `__pyparams__` `__pyproperty__`
`__pyprotosig__` `__pypyfn__` `__pysig__` `__pysigname__` `__pyslice__` `__pystaticmeth__` `__pystdlib__` `__pysub__`
`__pysubctor__` `__pysubkind__` `__pytableacc__` `__pytuple__` `__pytype__` `__pytypeobj__` `__pyunbound__` `__pyva__`
`__pyyf__`. Each spelling is refused at compile time with the key `brand:<name>`: a class-body assignment, a `def`
(also as a property, classmethod or staticmethod), an annotated class attribute or dataclass field, a `__slots__`
entry, `obj.<name> = v`, `obj.<name> += v`, `del obj.<name>`, a read `obj.<name>`, `setattr` / `delattr` / `getattr`
/ `hasattr` with the name as a string literal, a keyword argument `f(<name>=v)`, a key of a `**{...}` literal, and a
variable, parameter, function, class, import alias or match capture of that name. Rename the attribute (Python
reserves `__*__` names for the implementation). A name the compiler cannot see is not refused: `setattr(o, n, v)` with
`n` computed at run time stores the property, and the runtime then treats `o` as one of its own values. A host
JavaScript object carrying such a property is likewise treated as the runtime's own value.

### D38 — a generic alias subscripted with an instance that defines `__hash__` is lost as a dict or set key (v0.2.10)

A generic alias is normally subscripted with types (`list[int]`, `dict[str, User]`), and such an alias works as a dict
key or a set member as in CPython. When the argument is an *instance* of a class that defines `__hash__` (`list[t]`,
`dict[str, t]` with `t = Tag()`), the alias is stored but not found again: `alias in d`, `d.get(alias)` and
`alias in s` report it missing, where CPython finds it. Tuples and frozensets that hold such instances are found as in
CPython. Use a tuple as the key instead: `(list, t)`.

### D39 — `asyncio.run` inside a running coroutine does not raise (v0.2.10)

CPython raises `RuntimeError: asyncio.run() cannot be called from a running event loop` when `asyncio.run(...)` is
called from a coroutine that is already running. Compiled code awaits the inner coroutine and continues, so an
`except RuntimeError` around the call does not run. Call `asyncio.run` at the top level only; inside a coroutine use
`await`.

### D40 — a sort may call a user `__lt__` a different number of times (v0.2.10)

`sorted` and `list.sort` give the same result as CPython for a consistent `__lt__`, and the sort is stable. The
number of comparisons can be higher: sorting twelve objects called `__lt__` 47 times where CPython calls it 30, and
four objects 9 times against 8. `min` and `max` make the same calls as CPython. Only a `__lt__` with a side effect
(a counter, a log line) can observe the difference.

### D41 — a dict with a computed key reaches a JavaScript function as an empty object (v0.2.10)

A dict whose keys are all written as string literals (`{"id": i, "name": n}`), and a list of such dicts, is passed
to a JavaScript function as a plain object and arrives whole. A dict with a computed key does not: one built by a
comprehension (`{k: len(k) for k in keys}`), by a literal with a variable key (`{k: 1}`), or by a spread of one
(`{**d, "z": 1}`) arrives as an object with no own keys, so `JSON.stringify(d)` gives `{}`, `Object.keys(d)` gives
`[]`, and a `fetch` body or a library call receives nothing. This holds for such a dict nested inside a literal
too. Inside Python code the dict is right (`json.dumps(d)`, `len(d)`, iteration, lookups).

Pass a copy made with `dict(...)`: `JSON.stringify(dict(d))` and `Object.keys(dict(d))` give the full contents.
`json.dumps(d)` is right as well when the JavaScript side wants a string.

### D42 — on JavaScript data, `obj.items`, `obj.keys`, `obj.values`, `obj.get` read the dict method, not the field (v0.2.10)

On an object that comes from JavaScript (`JSON.parse(...)`, a `fetch` result, a store's state), an attribute read
of a field named like a dict method (`items`, `keys`, `values`, `get`, `update`, `pop`, `copy`, `clear`,
`setdefault`) returns the dict method instead of the field. `if state.items:` is then always true, and `state.items.append(x)` raises. Other field
names read as expected (`state.count`).

Read such a field with a subscript: `state["items"]`, `state["values"]["email"]`. `"items" in state` and
`len(state["items"])` behave as expected.

### D43 — a class called through another name raises `TypeError` (v0.2.10)

Calling a class by its own name works everywhere (`A()`, `B(3)`). Calling it through another binding does not:
`f = A; f()`, a registry `{"a": A, "b": B}[kind](3)`, and a parameter `def build(cls, v): return cls(v)` raise
`TypeError: Class constructor A cannot be invoked without 'new'`. Reading a class as a value for anything other
than a call (`A.__name__`, `isinstance(x, A)`, a list of classes) works.

Store a function that constructs the object instead: `{"a": lambda v: A(v), "b": lambda v: B(v)}`, or
`make = lambda *a: A(*a)`.

### D44 — a function of a class body used as a value inside that class body is given a receiver (v0.2.10)

Inside a class body, a function defined there and then used as a value before the class exists (a table
`handlers = [helper]`, or a decorator `@deco` applied to a later method of the same body) is treated as a method:
calling it raises `TypeError: C.helper() takes 1 positional argument but 2 were given`. CPython treats it as a
plain function at that point. Define the helper or the decorator at module level, above the class, and refer to it
from the class body; that form behaves as in CPython.

### D45 — a function attached to a class from outside its body is not bound as a method (v0.2.10)

Functions become methods when they are defined in the class body. A function defined at module level and attached
afterwards is not bound to the instance: `class C: v = property(g)` with a module-level `def g(self)`, and
`setattr(C, "get", seven)` with `def seven(self)`, raise `TypeError: g() missing 1 required positional argument:
'self'` when used. The assignment form `C.get = seven` is refused at compile time (`class-form:method-assign`, see
the table of class forms above) when `get` is the name of a builtin type's method. Define the method or the
property's getter inside the class body.

### D46 — `@dataclass` on a class that defines its own `__init__` fails when the module loads (v0.2.10)

A dataclass that also defines `__init__` in its body stops at load with `SyntaxError: A class may only have one
constructor`, with `@dataclass(init=False)` too; CPython keeps the `__init__` of the body. Remove the `__init__` and
let the dataclass generate it, or make the class a plain class.

### D47 — `match`: what a class pattern does differently from CPython (v0.2.10)

`case Failed(error=msg):` and `case Point(x, y):` work. Positional sub-patterns follow the class's
`__match_args__` (the generated one for a `@dataclass`), and a class without it raises `TypeError` for a
positional sub-pattern, as in CPython. Each keyword sub-pattern reads the attribute once, and a missing attribute
means the case does not match. The pattern tests the object its class name is bound to, also when the program
has given a built-in name such as `list` or `int` another value. The differences are:

- **A dotted class is refused**, `case shapes.Circle(r=x):` (`match-form:class-pattern-dotted-class`). It stops
  the compile at the `case` line. Bind the class to a plain name first (`Circle = shapes.Circle`).
- **A method read through a keyword sub-pattern is the plain function**, not a bound method:
  `case Job(run=f):` binds `f` to the function, so `f()` is called without the instance. Read the method in
  the body of the case (`subject.run`).
- **`__class__` as a keyword name is refused** at compile time (`LINC:T:userinstance.__class__`). Read it in
  the body of the case (`type(subject)`).

### D75 — a `del` statement in a `@dataclass` body stops the compile (v0.2.10)

`del name` written directly in the body of a `@dataclass` is refused, as it is in any class body: `a del
statement directly in a class body is not supported yet`. Move it after the class (`del C.name`).
An `if`, `for`, `while`, `with`, `try`, `import`, `from ... import`, `assert` or `match` statement written directly in the body of a `@dataclass` is treated as in a plain class body: it is refused with the same diagnostic when it binds a name of the class (a statement that binds nothing, or writes only names declared `global` or `nonlocal`, runs as it does in a plain class); move it into a method, or after the class.
### D49 — stores Python refuses that are accepted here: `complex.real` / `.imag`, `.length` on a list subclass (v0.2.10)

`z.real = v` and `z.imag = v` on a complex number are stored (CPython: `AttributeError: readonly attribute`).
`o.length = n` on an instance of a class that inherits from `list` resizes the list (`o.length = 1` leaves one
element), because `length` is the size of the JavaScript array underneath; CPython stores an ordinary attribute.
Do not assign to these names; use another attribute name on a list subclass.

### D50 — an attribute named `__crm` outside a class body stops the compiler (v0.2.10)

`k.__crm = 3` written outside a class body stops the compile with `internal compiler error: reached runtime code
calls __crm ...`: the name is the one the compiled module uses to link runtime routines. Inside a class body the
name is mangled, as in Python, and works. Use another attribute name.

### D52 — `pyths bundle`: a project folder named `pyths_runtime` takes the place of the runtime's modules (v0.2.10)

`pyths bundle` looks up each runtime module it needs in the project first. A project that holds a folder
`pyths_runtime/stdlib/` with a file named like a standard-library module (`math.ps`) gets that file bundled in
place of the runtime's `math`: the bundle of `import math; print(math.floor(2.5))` prints what the project's file
returns, where `pyths run` prints `2`. Do not name a project folder `pyths_runtime`. Imports of npm packages are
not carried into a bundle either; a program that needs them is built with `pyths compile` and a JavaScript bundler.

### D53 — a dataclass constructor checks each argument against the field's annotation (v0.2.10)

CPython's dataclasses do not look at the annotations when an instance is built. The constructor generated here
does, for `int`, `float`, `str`, `bool`, `list`, `dict` and a class of the module, and for the elements of
`list[T]`: a value of another type raises `TypeError: A.x: expected int, got string`. An `int` is accepted for a
`float` field. `None` is not accepted for a field annotated with one of these types, so `x: int = None` raises
when the default is used; annotate such a field `x: int | None = None` (or `Optional[int]`), or `x: Any`.

### D54 — two different NaN objects are one dict key and one set member (v0.2.10)

CPython keys a NaN by the identity of the float object, so two separately made NaNs are two keys:
`x = float('nan'); y = float('nan')` gives `len({x, y}) == 2` and `y in {x}` is `False`. Here every NaN is the
same key: `len({x, y}) == 1`, `len({x: 1, y: 2}) == 1` and `y in {x}` is `True`. The same object twice is one key in
both, and so is `math.nan` used twice. Do not use NaN as a dict key or a set member.

### D55 — a store on a frozen dataclass raises `TypeError`, and `__slots__` does not refuse other names (v0.2.10)

`p.a = 2` on an instance of a `@dataclass(frozen=True)` class is refused, and the value is unchanged, as in CPython,
but the exception is `TypeError: Cannot assign to read only property 'a' ...` where CPython raises
`dataclasses.FrozenInstanceError` (an `AttributeError`). `except Exception` catches it; `except AttributeError` and
`except FrozenInstanceError` do not.

A class with `__slots__ = ("a", "b")` accepts a store of another name (`s.c = 1`), where CPython raises
`AttributeError`. `__slots__` is accepted for compatibility and does not restrict the instance's attributes.

### D56 — a function compiled to WASM cannot share a name with the WASM glue's own top-level names (v0.2.10, #688)

The `js+wasm`, `wasm-edge`, `wasi` and `deno` targets write a glue module whose top level declares its own helpers
(`settleCall`, `PythsBoundaryFault`, `PythsHeapExhausted`, names starting with `__`, the runtime helpers the JS twin
imports) beside one `export function <name>` per function compiled to WASM. A function compiled to WASM whose name is
one of those top-level names is refused at compile time with the key `wasm-glue-name`, naming it, for example
`wasm-glue-name: `settleCall` is the name of a top-level helper the WASM glue declares`. Rename the function, or compile
with `--target js`. Names that only share a prefix with another function's name (`cel` and `cel·la`, `cel` and
`cel7`) are distinct and compile.

### D57 — WASM admission: the table of admitted forms (v0.2.10)

A function is compiled to WASM only when every form it uses (statement kind, operator, call, parameter type, ...) is
in the compiler's table of WASM-admitted forms; a form outside it gives `wasm-form-not-admitted` naming the form (the
function stays on the JS path under automatic routing; an explicit `@wasm` is refused). Every form the WASM backend
lowers is in the table. The comparison operators `==`, `!=`, `<`, `<=`, `>`, `>=`, `in`, `not in`, `is` and `is not`
are admitted as comparisons; the table has no separate binary-operator entry for them, and no program produces one.

### D58 — `asyncio.run(...)` inside a plain function gives a pending result (v0.2.10)

JavaScript cannot wait for an asynchronous result inside a function that is not `async`. `asyncio.run(coro)` at module
top level and `await coro` inside an `async def` both give the coroutine's result. Inside a plain `def`, `asyncio.run`
starts the coroutine and returns before it finishes: the value is a pending Promise, so `asyncio.run(fetch()) + 1`
raises `TypeError` and `print(asyncio.run(fetch()))` prints a Promise object where CPython prints the result. Make the
calling function `async def` and `await` the coroutine, and keep the one `asyncio.run(main())` at module top level.

### D59 — a `str` variable named `math` in a function compiled to WASM (v0.2.10)

In a function compiled to WASM, a loop variable, local or parameter named `math` that holds a `str` is read as the
`math` module when a method is called on it (`math.replace("a", "b")`), and the function is not admitted: under
automatic routing it stays on the JavaScript path and gives the right result; an explicit `@wasm` is refused with
`method 'replace' is not on the WASM numeric-kernel whitelist`. Rename the variable. A comprehension variable named
`math` is not affected, and other module names (`string`, `re`, `json`, `time`, `random`, `os`, `sys`) are not
affected.

### D60 — a `bool` compared with an `int` on the JavaScript path (v0.2.10, #728)

On the JavaScript path, `==` and `!=` between a `bool` and an `int` or `float` compare strictly in two cases, where
CPython treats `True` as `1`:

- A function with typed parameters: `def f(a: bool, b: int): return a == b` gives `f(True, 1) == False`.
- A comparison that has an attribute, an element, a call result, `str()` / `repr()` or an f-string as an operand, when
  its result is compared with a number: `(p.n == 1) == 1`, `(xs[0] == 1) == 1`, `(get() == 1) == 1` and
  `(0 < p.n < 9) == 1` are `False` where CPython gives `True`.

`&`, `|` and `^` of two bools give an int (`done & True` prints `1`, CPython prints `True`). The same function compiled
to WASM gives CPython's values in all of these.

These are CPython's on the JavaScript path: with `done = True` and `n = 1`, `done == 1`, `1 == done`, `done == n`,
`(2 > 1) == 1`, `bool(1) == 1`, `len(xs) == done` and `done != 1`; a bool against a float (`done == 1.0`); an untyped
function (`def eq(a, b): return a == b`); a value read from a dict, a list or an attribute (`d["ok"] == 1`,
`p.done == 1`); containers (`[done] == [1]`, `done in (1, 2)`, `{done} == {1}`); ordering and arithmetic (`done < 2`,
`done + done`). In the two strict cases, write `int(done) == 1`, or test the bool itself (`if done:`).

### D61 — an instance attribute on a `dict` subclass with the name of a dict operation (v0.2.10)

A class that inherits from `dict` keeps its entries in a JavaScript `Map`, and an instance attribute is stored on
that same object. An attribute whose name the `Map` or the dict already uses therefore collides with it. CPython keeps
the two apart. With `class Ledger(dict): pass` and `c = Ledger(a=1)`:

- `c.entries = [1]`, `c.has = [1]`, `c.set = [1]` or `c.delete = [1]` is stored, and a later dict operation on `c`
  then raises `TypeError` (`list(c.items())`, `c == other`, `repr(c)`, `json.dumps(c)`, `"a" in c`, `c["b"] = 2`,
  `del c["b"]`, depending on the name). When the attribute is a function, the operation calls it instead:
  `json.dumps(c)` raises `TypeError` when that function returns a value that is not iterable.
- `c.size = [1]` raises `TypeError` at the store; `c.count = [1]` and `c.index = [1]` raise `AttributeError`.
- `c.keys = [1]` (also `values`, `items`, `get`, `update`, `pop`, `copy`, `clear`) does not take effect: `c.keys`
  still gives the method.

Other attribute names behave as in CPython (`c.name`, `c.data`, `c.rows`, `c.total`, `c.label`, `c.forEach`), and so
does a `dict` subclass with no such attribute, including one nested inside the value passed to `json.dumps`. Give the
attribute another name, or keep the dict as a field of an ordinary class.

### D62 — a `@dataclass` with a keyword-only field among positional fields calls the default factories in another order (v0.2.10)

CPython's generated `__init__` fills the fields in the order the class declares them. Here the positional fields are
filled first and the fields declared `field(kw_only=True)` after them. Every field gets the value CPython gives it; the
difference shows only when two `default_factory` functions share state and one of the two fields is keyword-only:

```python
@dataclass
class D:
    a: int = field(kw_only=True, default_factory=first)
    b: int = field(default_factory=second)

D()        # CPython calls first, then second; here second, then first
```

A dataclass whose fields are all positional, or that is declared `@dataclass(kw_only=True)`, calls the factories in
declaration order as CPython does. If the order matters, declare the keyword-only fields last (the order in which
CPython already takes the arguments).

### D63 — `import pyths.dom` (no alias): a name the module does not have reads as `None` (v0.2.10)

A name a PythScribe module does not export is refused at compile time in every other spelling: `from pyths.asyncio
import nosuch`, `import pyths.asyncio as pa` then `pa.nosuch`, and `asyncio.nosuch`. The dotted form without an alias
is not checked: after `import pyths.asyncio` (or `import pyths.dom`), `pyths.asyncio.nosuch` reads as `None`, and
calling it raises `AttributeError`. The names the module does export work in this spelling too. Import the module
under an alias, or import the name itself, to get the compile-time check.

### D64 — comparing `@dataclass` instances whose field was never set gives a result instead of `AttributeError` (v0.2.10)

A subclass of a dataclass that defines its own `__init__` and does not call `super().__init__(...)` leaves the fields
without a default unset. Reading such a field, and `repr` of the instance, raise `AttributeError` as in CPython. The
generated comparisons do not: with `class S(A)` whose `__init__` sets nothing, `S() == S()` is `True`, `S() != S()` is
`False`, and `<`, `<=`, `>`, `>=` (with `order=True`) return a `bool`; CPython raises `AttributeError` for each. Call
`super().__init__(...)` in the subclass, or set every field, before the instances are compared.

### D65 — a `@dataclass` that subclasses `json.JSONEncoder` cannot be passed as `cls=` (v0.2.10)

A class that is both a `@dataclass` and a subclass of `json.JSONEncoder`, repeating the encoder's options
(`skipkeys`, `ensure_ascii`, `indent`, `default`, ...) as fields, works in CPython as `json.dumps(x, cls=Encoder)`.
Here the call raises `TypeError` (`Encoder.skipkeys: expected bool, got object`, or `fn is not a function` when the
fields are annotated `Any`). A plain subclass of `json.JSONEncoder`, with or without its own `default` method, works
as in CPython: write the encoder as a plain class.

### D66 — the host object read last stays referenced until the current job ends (v0.2.10)

When compiled code reads a field of a host JavaScript object (an object or array the runtime did not create, such
as parsed API data), the runtime remembers that object so that the next read of it is fast. The reference is
replaced by the next read of another host object and is dropped by a queued microtask. So one host object per
realm, and what it references, stays alive until the current synchronous job ends; nothing accumulates. A
`WeakRef` or `FinalizationRegistry` on that object sees it released later than it would be without the runtime.

### D67 — a WASM function whose `int(x)` of a float passes 2**63 runs again on the JS path (v0.2.10)

The WASM integer is 64-bit. `int(x)` of a float `x` at or beyond `2**63` (or below `-2**63`) is a Python int that a
64-bit integer cannot hold. CPython returns it exactly. In a `js+wasm` build, the WASM function then sets its overflow
flag, and the call runs again on its exact JS twin. The value equals CPython's, but the call costs the WASM run plus
the JS run. The Livermore kernel k14 (1-D particle-in-cell, `ix = int(xx[k]) % nd`) takes this path at its
benchmark scale: `xx` grows past `2**63` after 209 of its outer iterations. Earlier releases truncated such values
to the nearest 64-bit integer, which gave a wrong result (k14: `nan`). Keep the float in the range
`-2**63 <= x < 2**63` before `int(...)` to stay in WASM; otherwise the result is still CPython's, at the JS
path's speed.

### D68 — `re.Pattern` `pos` / `endpos`, and standard-library calls that stop with an error (v0.2.10)

**`pos` and `endpos`.** `pattern.search`, `match`, `fullmatch`, `findall` and `finditer` honour `pos` and `endpos`
passed positionally, as CPython does: `TOKEN.match(text, pos)` in a loop tokenizes. `^` and `\A` match only at the
real beginning of the text, look-behind and `\b` see the text before `pos`, and `$`, `\Z`, look-ahead and `\b` stop
at `endpos`. The calls below raise `PythscribeRefused` instead of returning a result that could be wrong:

- `\b`, `\w`, `\d` or `\s` (or their upper-case forms) in the pattern, `pos` or `endpos` given, and a non-ASCII
  character anywhere in the text (`re.*#unicode-class-pos`). These classes are ASCII-only in the JavaScript engine.
- `pos` or `endpos` given and a match that lies after a character outside the Basic Multilingual Plane, such as an
  emoji (`re.*#astral-pos`). The JavaScript engine counts such a character as two.
- `pattern.match(text, pos, endpos)` with `pos` greater than `endpos`, when the pattern could match there
  (`re.*#pos-past-endpos`).

Not refused, and different from CPython: a look-ahead that reads a character outside the Basic Multilingual Plane
beyond the end of the match counts it as two (`re.compile(r"a(?=..\Z)").match("a😀xy", 0, 2)` matches; CPython
returns `None`). The same counting applies without `pos`: `re.compile("b").search("a😀b").start()` is 3 (CPython 2),
and `re.findall(".", "a😀b")` has 4 items (CPython 3). Without `pos`, `\b`, `\w` and `\d` are ASCII-only as well
(D-B8-re).

**Calls that stop with an error where CPython returns a value.** None of these returns a wrong value.

- Keyword spellings of some parameters raise `NotImplementedError`; pass them positionally: `pos=` / `endpos=` /
  `string=` of the five `Pattern` methods, `math.isclose(a=, b=)`, `json.dumps(obj=...)`,
  `collections.namedtuple(typename=, field_names=)`.
- `bisect.bisect_left(a=..., x=...)`, `OrderedDict.setdefault(key=...)`, `OrderedDict.fromkeys(iterable=...)` and
  `datetime.replace(fold=...)` raise `TypeError`; pass the arguments positionally. `datetime(..., fold=1)` is refused.
- `Counter.update()` with no argument and `datetime.now(tz=None)` raise a JavaScript `TypeError`. Leave the call
  out, and write `datetime.now()`.
- `datetime.time` and `re.error` are refused at compile time. A pattern that does not compile raises `SyntaxError`,
  so catch it with `except Exception`.
- The message for an unknown keyword argument has no "Did you mean ...?" suggestion.

One call is accepted where CPython raises: `re.search("a", "ab", 0, 5)` ignores the extra positional arguments
(CPython: `TypeError`).

### D69 — a host `Proxy` read with `obj[key]` can see up to three more trap calls (v0.2.10)

Reading a string key from a plain JavaScript object (`row["price"]` on an object whose prototype is
`Object.prototype` and that has no `constructor` property of its own) is answered directly. The value, and the
`KeyError` for a missing key, are unchanged.

A JavaScript `Proxy` passed in as data gets the same value and sees the same kinds of trap calls as before, but for
some targets a few more of them per read:

- one more `getPrototypeOf` call when the target has a null prototype or is an instance of a class;
- one more `getPrototypeOf` and two more `getOwnPropertyDescriptor` calls (for `__pysub__` and `constructor`) when the
  target has a `constructor` property of its own.
- one more `getPrototypeOf` call per `obj[key]` when the target is a `dict` made by Python code (a `Proxy` that
  JavaScript wrapped around a dict the compiled program handed out).

A `Proxy` over a plain object sees the same number of calls as before. Getters on the object run as often as before.

The runtime tells its own `dict` and `set` objects apart by properties under symbols it owns (`__PY_PLAIN`, and
`Symbol.for("pyths.dict.lookup")` as before). Host code that defines a getter under one of these symbols on a `Map`
or `Set` and then passes that object in has the getter run on a read. Do not define properties under the runtime's
symbols.

### D70 — a parameter named like a package that the same function imports (v0.2.10)

Inside one function, the name of a package that the function imports with a dotted path means that package in the
whole function, also on a path where the import statement did not run. A parameter or a local variable of the same
name is read as the package:

```python
def probe(use_package, pyths):
    if use_package:
        import pyths.stdlib.string
    method = pyths.stdlib.upper      # read as an attribute of the package, not of the argument
    return method()
```

CPython reads `stdlib` from the object that was passed in. Here `pyths.stdlib.upper` compiles and the call fails at
run time with `TypeError: method is not a function`; `pyths.stdlib.string.upper` is refused at compile time because
the module has no such name. Give the parameter another name.

A refusal that quotes an exception raised by other code (an audit hook, a converter) uses that exception's `str()`.
If the exception's class defines `__format__`, that method is not called.

### D71 — `len()` of a JavaScript typed array costs more than `len()` of a list (v0.2.10)

`len(x)` of a typed array that JavaScript code passed in (a `Uint8Array`, a `Float64Array`) takes about four times
as long as `len()` of a list: about 55 ns against 13 ns per call in our measurement. The value is the same. A loop
that calls it on every iteration (`while i < len(x):`) can take a third longer than the same loop with the length
read once before the loop, so read the length once. `len()` of a `bytes` or a `bytearray` made by Python code is
not affected.

### D72 — `@wasm` on the Python host: a kernel call made from a finalizer while another call of the same kernel starts (v0.2.10)

If a `__del__` method calls a `@wasm` function, the garbage collector can run it while another call of the same
function is preparing its arguments. When that inner call ends in a trap (here an allocation the kernel cannot
hold), the outer call can report the inner call's error, `MemoryError`, instead of returning its own result. The
call after it is right again. Do not call a `@wasm` function from `__del__`.

### D73 — JavaScript: a class name rebound to a value that cannot be called, or read before its class statement (v0.2.10)

- After `Bad = 5`, `raise Bad("why")` raises `TypeError: Bad is not a constructor` where CPython's message is
  `'int' object is not callable`. Rebinding the name to a class or a function works as in CPython.
- A module-level name read before the module has bound it (a function called above the `class E` statement that raises
  `E`) raises `UnboundLocalError` where CPython raises `NameError`. `except NameError` catches both.

### D74 — `pyths run` and `pyths bundle`: a module-level name that is also a JavaScript global (v0.2.10)

`pyths run` and `pyths bundle` put the program and the runtime into one JavaScript file. A class, function or
variable at module level named like a JavaScript global the runtime uses (`Error`, `Object`, `Array`, `Map`, `Set`,
`Promise`, `Math`, `URL`, `Infinity`, `undefined` and the like; the common case is `class Error(Exception):`) is
written under another JavaScript name in that file (`Error$`), so the program and the runtime each keep their own
binding and the program behaves as under CPython.

The compiler checks the finished file. If a use of the original spelling is left at a place it did not rewrite, it
stops with the key `JSNAME:<name>` and names the line and the place, instead of writing a file that would fail or
use the wrong binding when loaded. Give the module-level binding another name (`class AppError(Exception):`) to
compile such a program. A program built with `pyths compile` is not affected, and neither is such a name inside a
function.

### D76 — argument checks that a lambda, a component module and a component do not make (v0.2.10)

A call binds its arguments by CPython's rules, positional-only parameters included, with these differences:

- **A lambda does not check how many positional arguments it gets.** `(lambda a: a)(1, 2)` gives `1`, and a missing
  argument is `None`; CPython raises `TypeError`. A keyword call of a lambda is checked. Use a `def` where the check
  matters.
- **A module that imports `react` or any `pyths.` module, or that defines a `@component`, `@psx` or `@handler`,**
  keeps the JavaScript calling rule for its functions, because React calls them too. A call with at least one keyword is checked as CPython checks it: surplus, unexpected, repeated and
  missing arguments, required keyword-only ones included, raise `TypeError`. A call without keywords is not checked: a
  surplus argument is dropped and a missing one is `None`.
- **A `@component` takes one props object.** Pass its arguments by keyword (`Card(title="x")`).
- **A capitalised name called inside a component makes an element**, also when it holds a class of the module or a
  builtin exception. Create such an object outside the component, or in a plain function.
- **`recv.Icon(..)` inside a component, where the first name starts with a lower-case letter** (`item.Icon(size=16)`),
  makes an element whose tag is the text `"item.Icon"`, which React refuses. Bind the component to a capitalised name
  first (`Icon = item.Icon`, then `Icon(size=16)`). `item.Icon?.(size=16)` gives `None` when the attribute holds `None`,
  and makes the same element otherwise.
- **`recv.name?.(..)` with an attribute that does not exist** is `None`, as `recv?.name` is, where CPython's read raises
  `AttributeError`. This does not hold for a name that is a method of a builtin type (`append`, `get`, `format`, ..):
  there a missing attribute raises `AttributeError`, as the call without `?.` does. An attribute that holds `None` is
  `None`, and any other value is called.
- **`xs.sort(cmp)`** sorts with `cmp` as a JavaScript comparator, and `xs.sort?.(cmp)` does the same. CPython raises
  `TypeError`; use `key=`.
- **The call without `?.` of a class or of an object with `__call__`** stops with a JavaScript error where it is read
  behind a `?.` (`a?.b.K(1)`), and a class of another module called by keyword through the module (`helper.K(v=3)`)
  gets the keywords as one argument. Import the class by name, or bind it to a name first. The calls `a?.b.K?.(1)` and
  `helper.K?.(v=3)` construct it.
- **`(await ..)` or `yield` inside the chain before the last `?.(`** (`a?.f(await x).g?.(..)`): the callee `g` has to be
  a function or a method there; a class or an object with `__call__` raises `TypeError`. Bind the object to a name first.

The text of a `TypeError` can differ in the name of the function (`function()` for `<lambda>()`, a nested function
without its `outer.<locals>.` prefix). `o.m(self=1)`, on a method whose receiver is not positional-only, reports an
unexpected keyword instead of multiple values; with `**kw` in the method's list it runs, with `self` in `kw`, where
CPython raises `TypeError`. Two spellings CPython refuses are compiled: `f(**m, *s)` and `f((a)=1)`.

A parameter list that CPython refuses (`def f(/)`, `def f(*a, /)`, two `/`, a bare `*` with no name after it, a
duplicate name) is refused at compile time with the key `[parameter-list]`, in a `def` and in a `lambda`, and a call
that gives one keyword twice (`f(a=1, a=2)`) with the key `[keyword-repeated]`. CPython reports a `SyntaxError` for the
same programs.

### D77 — a JavaScript global that takes no new property: each runtime module keeps its own creation stamp (v0.2.10)

The runtime recognises the values it made by a creation stamp that every runtime module and every compiled glue share
through one property of `globalThis`. When the global takes no new property (`Object.preventExtensions`,
`Object.seal` or `Object.freeze` of `globalThis` before the runtime loads, or a read-only property under that key),
every module still loads, and each keeps a stamp of its own. A value made by one module (a list or dict from
`json.loads`, a `datetime`, `decimal`, `fractions`, `re` or `itertools` object, a function the glue makes) is then
not recognised as the runtime's by the others. Measured over 658 cells (each value maker of the stamped modules and
the glue, under repr, str, len, iteration, indexing and slicing, mutation, equality and hash, isinstance and type,
the int/float distinction of elements, a `json.dumps` round trip, a call of a WASM kernel, and attribute reads), in
each of the three locked states against an extensible global: 621 cells give the same result, 27 fail loudly in
both (differently), and 10 answer differently without an error:

- `hasattr(v, "__class__")` is `False` for a `datetime.date`, `datetime.timedelta`, `decimal.Decimal`,
  `fractions.Fraction`, `re.Match`, `re.Pattern`, `itertools.count`, a complex from `cmath`, and a function the glue
  makes; on an extensible global it is refused (`__class__` is outside the inclusion table).
- `f.__name__` of a function the glue makes is `None`; on an extensible global it is the glue's JavaScript name.

Run such code with an extensible global, or under CPython (`@py`).

## HTML sinks — `set_html` / `dangerously_set_html` (A18)

The `pyths.dom` runtime helper `set_html(element, html)` assigns `element.innerHTML = html`
verbatim. It is a legitimate escape hatch (there is no other way to inject a block of markup),
but it is an **unescaped XSS sink**: any attacker-controlled substring in `html` executes.
The runtime performs **no implicit sanitization** — that responsibility is the caller's.

- For untrusted strings, prefer `set_text` (assigns `textContent`, always safe).
- When you must insert markup, run it through a sanitizer (DOMPurify or equivalent) first.
- `dangerously_set_html` is a **clearer-named alias** for the exact same sink, added so the
  danger is unmissable at the call site (mirrors React's `dangerouslySetInnerHTML`). `set_html`
  is retained unchanged for backward compatibility; both behave identically.

The JSX prop form `dangerously_set_inner_html={...}` (→ React's `dangerouslySetInnerHTML`) is
the React-track equivalent and carries the same caveat. See `docs/security.md` §T2.

## Default-argument evaluation in components and methods (F6)

Python evaluates a function's default arguments **once**, at definition time, so
a mutable default (`def f(xs=[])`) is shared across calls. PythScribe now
reproduces this for **plain functions** (and nested functions): each default is
hoisted to a once-evaluated `const` at the definition site and referenced from
the JS default parameter.

Two paths deliberately keep JS-native (per-invocation) default evaluation:

- **`@component` prop defaults.** A component's params compile to destructuring
  defaults on a props object (`function Card({ items = [] } = {})`). React
  re-invokes the component every render, and a default recreated per render is
  the correct, idiomatic React behavior — sharing one mutable default object
  across renders would be a bug, not fidelity. These are left as-is.
- **Class/instance methods.** Method defaults are not hoisted (there is no clean
  once-evaluated slot inside a JS `class` body). A method with a mutable default
  (`def m(self, xs=[])`) therefore gets a fresh value per call rather than a
  shared one. This is an accepted residual; hoisting method defaults to
  module scope would require restructuring method emission and is deferred.

## Float division-by-zero message on whole-valued float *variables* (F4 — RESOLVED in v0.2.2)

Historical entry: a whole-valued float held in a *variable* (`x = 2.0; x / 0`)
used to compile to the same untagged JS number as an int and report
`"division by zero"` instead of `"float division by zero"`. The v0.2.2
minimal-B float boxing (see D1) carries the float tag through variables, so
`x = 2.0; x / 0` reported `"float division by zero"` like the CPython 3.12
oracle of the time.

**3.14 postscript (oracle bump):** CPython 3.14 unified every
division/modulo `ZeroDivisionError` message to the single
`"division by zero"`, so the float/int message split this entry describes is
obsolete — both `x = 2.0; x / 0` and `1 / 0` now say `"division by zero"`,
matching the pinned 3.14.7 oracle (see `docs/python-oracle-policy.md`). The
float boxing itself is unaffected (it still drives float *display* and
result types, e.g. A4 below).

## Whole-float display through untracked channels (A4 — RESOLVED in v0.2.2 for pyths-produced values)

Historical entry: a whole-valued float reaching `print` / `str` / `repr`
through an untracked channel (an unannotated variable, a list/dict element,
an unannotated return) used to render `2`. The v0.2.2 minimal-B float boxing
(see D1) preserves float-ness through all of these — `[1.0, 2.0]`, dict
keys/values, and returns render with `.0` like CPython. Residual: a
whole-valued float entering from *native JS interop* without passing through
a pyths operator is an untagged number and still renders as an int.

## `next(gen, default)` (B-011)

The 1-arg `next(gen)` form is supported and raises `StopIteration` when
exhausted. The 2-arg `next(gen, default)` form is honored incidentally by the
runtime but remains officially unsupported and untested.

## Sweep-A residuals (differential infra)

Found by `tests/differential/gen_identifier_cases.mjs` (S1) and the S2/S3
sweeps during the pre-launch differential sweep. The Sweep-A fix batch
(G) fixed and re-enabled every Sweep-A residual (#79-#82, #84-#95) and
every Sweep-B finding (#97-#101) EXCEPT the one below; the S1 skip-list,
the S2 generator restrictions, and the README/docs exclusion lists are
empty again for the fixed set.

**dict non-string keys — FIXED (#83, 2026-07-05), narrow residual below.**
The hybrid shape-dispatch representation landed: dict literals /
comprehensions whose keys are all provably strings (string literals,
f-strings, `str(...)`) stay plain JS objects (full JS interop — React
props, JSON, spread); any other key shape compiles to a Map-backed
`PyDict` with CPython key canonicalization (`True`/`1`/`1.0` fold to one
key, first-inserted key object wins, tuples hash by structure,
lists/dicts/sets raise `TypeError: unhashable type`). All dict operations
(subscript read/write incl. augmented, `in`, `len`, `del`, iteration,
keys/values/items, get/pop/setdefault/popitem/update/clear/copy, `{**a,
**b}`, `|`, `==`, repr, `json.dumps` with CPython key coercion,
`isinstance(d, dict)`) dispatch on receiver shape at runtime.
`dict(map_backed)` with all-string keys returns a plain object — the
documented escape hatch for passing a Map-backed dict to JS APIs that
expect plain objects.

Remaining residuals (each narrow, none new — see issue #83 close-out):

- FIXED for literal keys (#106, 2026-07-10): a dict literal assigned to
  a name that is later subscript-written with a non-string LITERAL key
  (`d = {}` ... `d[1] = x`) now constructs Map-backed (compile-time
  pre-scan). Residual: the poisoning key must be a literal — a write
  through a runtime-computed non-string key (`d[k] = x` where `k`
  happens to be an int at runtime) on a plain-shaped dict still
  stringifies, because the plain shape physically can't hold it and
  computed keys are overwhelmingly strings in real code (flipping those
  would break plain-object interop). Workaround unchanged: seed with a
  non-string key or use a comprehension.
- `d.keys()`/`.values()`/`.items()` return plain arrays, not live
  dict-view objects — `print(d.keys())` shows `[1, 2]`, CPython shows
  `dict_keys([1, 2])` (pre-existing, unchanged by #83; items() pairs ARE
  tuple-marked now, so `sorted(d.items())` reprs correctly).
- Two different NaN objects are distinct CPython dict keys (identity);
  JS Map folds every NaN into one key (SameValueZero) — best-effort.
- FIXED by the v0.2.2 minimal-B float boxing (A4/D1 class): a
  whole-valued float key (`{2.0: 'x'}`) now displays as `2.0` like
  CPython.
- FIXED (#106, 2026-07-10): destructuring assignment into subscript
  targets (`d[0], x = a, b`) now evaluates the RHS into a temp and
  assigns element-wise through the shape-dispatching single-target
  path. (Star patterns keep the JS destructuring form.)

GitHub issue: https://github.com/swetmr/pythscribe/issues/83 (closed by
the fix PR); residual tracked separately.

## Pythonic-checks findings (2026-07-06 targeted sweep)

Differential sweep over collections / itertools / zip / f-strings
(+168 corpus entries, 580/580 green). Fixed in the same sweep: lazy
one-shot `zip` (infinite iterators, `strict=True`, tuple rows),
comprehensions over arbitrary iterables (strings/generators/dicts),
nested tuple for-targets (`for i, (x, y) in ...`), itertools tuple
yields + kwargs + `chain.from_iterable`, Counter/defaultdict/deque/
namedtuple/OrderedDict CPython fidelity (`__missing__` protocol,
Counter `+ - & |`, count-descending Counter repr, deque repr/methods),
format-spec `_` grouping / sign-aware zero-pad / CPython `:g`, f-string
`!r`/`!s` conversions and self-documenting `f"{x=}"`, and runtime-method
kwargs forwarding (`d.popitem(last=False)` used to silently drop the
kwarg). Deferred divergences below — each has a tracked issue.

- **Accepted residuals (documented, no issue):** `groupby` buffers each
  group eagerly (a group list stays valid after the parent iterator
  advances; CPython invalidates it) and `tee` materializes its source
  (no lazy shared buffer; infinite sources hang); `defaultdict` repr lacks the
  `<class 'int'>` factory display; Counter keys are SameValueZero (no
  CPython key canonicalization of `True`/`1` or tuple keys — plain
  `dict` non-string keys DO canonicalize via PyDict).

## Integer literal range (B11)

A **source-level integer literal** must fit in a signed 128-bit value
(`|n| ≤ 2^127 − 1`, roughly `1.7 × 10^38`). The lexer stores literals in an `i128` so anything up
to 39 digits (well past `i64`'s ~19) lexes; codegen emits a JS `BigInt` for any literal beyond
`2^53`, so large-but-in-range integers keep full precision. A literal **larger than `i128`** now
produces a dedicated diagnostic —

```
Integer literal '999…' exceeds the supported range (values must fit in 128 bits)
```

— instead of the previous misleading *"Unexpected character '999…'"*. This is a bound on integer
*literals* only; arbitrary-precision integer *arithmetic* at runtime remains a separate, tracked
scope item. Workaround for an out-of-range constant: construct it (`10 ** 40`) or pass it as a
string to `int(...)`.

## `except Exception:` / `except BaseException:` is an unconditional catch-all (B14)

`except Exception:` and `except BaseException:` compile to an **unconditional** JS `catch (e)`
(no type test), because in real Python code these two are the near-universal "catch everything"
handlers and every user-raised PythScribe exception derives from them. A practical consequence:
an internal JS error thrown from *inside* the `try` body by a **compiler defect** — a
`ReferenceError` (undeclared name) or a `TypeError` (bad property access) that PythScribe should
not have emitted — is caught by the user's `except Exception:` just like a genuine Python
exception, rather than surfacing as a crash. This can **mask a compiler bug** as an ordinary
handled exception.

This is a documented residual, not a behavior we change on release-eve: narrowing the catch to
exclude "internal-looking" JS error shapes risks altering the semantics of legitimate Python
programs that legitimately catch broadly (including code that raises the built-in-mapped
`TypeError`/`ValueError`). More specific handlers (`except ValueError:`, `except KeyError:`, …)
already compile to a guarded catch that re-throws non-matching errors, so they are unaffected.
If you are debugging a handler that seems to swallow "impossible" errors, temporarily narrow it or
add `except Exception as e: ...; raise` to see the underlying JS error. Tightening the catch-all
to re-throw obviously-internal errors is a candidate hardening item.

## Reserved-word *lowercase class* names (F1)

JS reserved words used as identifiers (`let`, `new`, `delete`, `default`, ...)
are sanitized in every binding/reference position. Since all JS reserved words
are lowercase and module-level class instantiation is chosen by capitalization
(`Foo(...)` → `new Foo(...)`), a class *named* with a lowercase reserved word is
not recognized for `new`-insertion — a pre-existing limitation of the
capitalization heuristic, independent of reserved-word handling.

## Generated-output write safety — trust model + platform residuals (v0.2.2 hardening)

The compiler/plugins refuse to overwrite files they cannot prove they created
(the `@generated` text header, the `pythscribe.generated` WASM custom
section), verify that proof on the same file descriptor they truncate, and
pre-flight the complete output graph before writing anything (see
`docs/security.md` §9). `--force` is the deliberate exception: it authorizes
overwriting a file *without* an ownership proof — that is its purpose — but
even then only the exact file the pre-flight inspected (same identity, same
bytes), never a file swapped in afterwards. Honest boundaries of that
scheme:

- **The ownership markers are accident prevention, not a security boundary.**
  A malicious process that can already write your build directory can forge
  either marker — or just write the destination directly. No marker scheme
  can defend against a same-directory writer; that is the OS/filesystem
  permission boundary's job. What the writer does guarantee, stated
  precisely: opens are no-follow on POSIX (`O_NOFOLLOW`); it never truncates
  before the identity + ownership proof passes on the writing fd; it never
  writes a destination that was not pre-flighted; and every overwrite is
  bound to the exact file (dev+inode / volume+file-index) the pre-flight
  inspected, so a different file renamed into place afterwards — even a
  marked or byte-identical one — is refused.
- **Pre-flighting the whole graph reduces, but does not eliminate, partial
  builds.** Writes are sequential: a failure in the middle of the sequence
  (disk full, a destination appearing between writes) leaves the outputs
  already written by that build in place. The guarantee is narrower — any
  refusal the pre-flight can detect aborts the build before the FIRST write,
  and a partially-written artifact is never silently trusted by the next
  run: it either still carries its leading `@generated` marker and is
  rebuilt, or it lost its ownership proof and is refused with an explicit
  error (resolved by rebuilding with `--force` or deleting the partial
  file).
- **Windows has no `O_NOFOLLOW`** — the overwrite path there relies on the
  pre-open `symlink_metadata` plus the on-fd proof; symlink creation on
  Windows is privilege-gated (admin / developer mode). Hard-link refusal IS
  enforced on Windows (`GetFileInformationByHandle`, link count must be
  exactly 1).
- **Alias detection case-folds on Windows and macOS defaults only.** A
  case-insensitive mount on Linux (or a case-sensitive APFS volume) is not
  modeled; the per-destination exclusive-create/fd checks still fail closed
  on the real collision, just later in the write sequence.
- **One-time `--force` for pre-v0.2.2 WASM:** a `.wasm` built by ≤ v0.2.1
  predates the ownership section, so its first rebuild under v0.2.2 needs
  `--force` once (the error message says exactly this); the rebuilt module
  carries the section and all later rebuilds are free.

## v0.2.4-r2 fidelity batch — honest residuals

Documented while closing the r2 review blockers (typed-variable compares,
list-vs-tuple ordering, the int()/float() numeric protocol, bytearray slice
write guards, round() ndigits validation). These are the arms deliberately
left open, each with the exact diverging case:

- (Closed by A.4-U MU1, 2026-10-18: `int(s, 0)` detects `0x`/`0o`/`0b` and rejects
  leading zeros like CPython, and `str` ordering is by CODE POINT at every site --
  `<`/`<=`/`>`/`>=`, `sorted`/`min`/`max`/`heapq`/`bisect`, `json.dumps(sort_keys=True)`
  and `dir()` -- so `'￿' < '𐀀'` is True, as in CPython.)
- **Reflected-comparison precedence uses method identity, not MRO
  position.** The r2 fix dispatches the right operand's reflected dunder
  first when `b instanceof a.constructor` with a *different* method
  implementation — CPython's subclass-override rule. A pathological
  subclass that re-assigns the parent's own function object as its override
  (`B.__gt__ = A.__gt__` — same identity) keeps left-first order here.
- **`int()`/`round()` accept a bool result from `__index__` silently.**
  CPython 3.14.7 emits a DeprecationWarning (and will reject in a later
  version); this runtime has no warning channel, so the value is accepted
  without notice (`__index__` returning True acts as 1).

## `engine=wasm`: 19 Unicode-database `str` methods run on CPython, with a warning (v0.2.10)

The data engine does not compile the `str` methods that read the Unicode database:
`isalpha`, `isdigit`, `isdecimal`, `isnumeric`, `isalnum`, `isspace`, `isupper`, `islower`, `istitle`,
`isprintable`, `isidentifier`, `lower`, `upper`, `casefold`, `title`, `capitalize`, `swapcase`, `splitlines`,
`translate` (and `strip` / `split` with no argument, which read the whitespace table). A kernel that uses one is a
compile refusal, so by default it runs on CPython: the result is exactly `engine="python"`'s, with one
`WasmEngineFallbackWarning` per (kernel, reason) naming the method (`fallback="raise"` refuses instead). The same
holds for `df.apply(..., engine=wasm)` with `axis=0` or `raw=True`. On the wrapper entries (`wasm(f)(s)`, `s.pipe`,
`map_batches(wasm(f))`) a kernel that calls the method directly on an UNANNOTATED parameter (`def f(s): return
s.upper()`) is still refused (`kernel-not-compilable`, "the kernel's kind is undetermined"); annotate the parameter
(`s: str`), use `s.map(f, engine=wasm)`, or bind the parameter first (`t = s; return t.upper()`). Where the exact
`engine="python"` result cannot be guaranteed the compile refusal stands, naming why ("fallback not provably
exact"): a SUBCLASS of `pandas.DataFrame` / `pandas.Series` (it may rebuild or finalize the result differently from
pandas' single python-engine pass; use `engine="python"`), `df.apply(..., raw=True, engine=wasm)` on a frame carrying `attrs` / `flags` (pandas re-wraps a raw engine
result without them), a raw result that does not carry the frame's own axes, or `wasm.__pandas_udf__` called
directly rather than by pandas' `DataFrame.apply` / `Series.map` (the fallback replays the user's own pandas call, and
then there is none). See `pythscribe/README.md`, "`engine=wasm`: compiled where admitted, otherwise on CPython with a
warning".

**The fallback's exactness contract (owner, 2026-11-03).** The default fallback is exact for unpatched pandas and
side-effect-free data conversion. It works by REPLAYING your pandas call on `engine="python"` after the engine refused
at compile time, so pandas reads (converts) the input a second time. Two things are outside the contract and can make
the answer differ: an extension array whose conversion (`to_numpy` / `__array__`) has a side effect, and a pandas base
method patched on the class itself (e.g. `pd.DataFrame._constructor_sliced` reassigned), which then runs once in the
replay and once in pandas' own outer step. If either applies, pass `fallback="raise"` and call `engine="python"` yourself.
Both cases are pinned as expected-fail tests (`test_e3_r3_findings.py::test_pinned_*`).

## `engine=wasm`: what the CPython fallback costs, and the fallback report (v0.2.10)

A kernel the engine refuses to compile is refused ONCE per process for a given source, argument types and compiler:
the verdict is remembered, so a repeat call asks no compiler and costs what `engine="python"` costs plus the engine's
read of the column (the read decides the data refusals, which take precedence; on 100,000 rows it is about 1.4 ms for a
`str` column and less for a numeric one). Every remembered verdict -- a refusal and a compiled kernel alike -- is
used only while it was made for what is called now: the function's code, defaults and closure cells (for a `@wasm`
kernel, those of the function it decorates), the builtins and module bindings of the names the engine lowers, the
compiler, and the argument types. Each call reads the function's state once and uses only what was decided for that
state, so a function changed by another thread during a call gives that call the result of the function before or
after the change, never a mix, and every later call the result of the function as it now is. Replacing
`f.__code__`, rebinding `abs` (in the module, in `builtins`, in the function's own builtins, or several of them at
once), naming another compiler (another `PYTHSCRIBE_PYTHS`, a replaced binary, a `pyths` placed earlier on `PATH` or
made executable there) or changing the column's dtype makes the next call decide afresh. The same holds for a `@wasm`
kernel's own lanes: once the function it decorates has another code object, other defaults or other closure contents
than the ones its kernel was compiled from, the compiled kernel no longer runs for it (in `auto` mode the Python body
runs; under an explicit `mode=` the call raises `ModeError`), including when the engine's CPython fallback calls the
decorated function. `wasm(f)` called once per ELEMENT (`s.map(wasm(f))`) remembers the refusal per argument
types too and re-checks all of this on every element; each element is still one counted call (several microseconds,
against a fraction of a microsecond for the plain function), so batch it (`s.map(f, engine=wasm)`).

Two refusals besides a compile refusal take the same default fallback: a polars `Struct` column the polars row
entry does not model (reason `binding-not-modelled`; the fallback is polars' own `map_elements`; see "`engine=wasm`:
polars row kernels" below), and a kernel that RETURNS the missing value it was
GIVEN, unchanged, where its output lane cannot hold one (reason `output-unrepresentable`; e.g. a `-> str` kernel
returning the `nan` of a `str` column, where `engine="python"` returns `['a', nan, 'b']`). Whether the value returned
is the value given is decided on the refused row only, by running the function once on that row's own value and
checking that it returns that very object (`None`, `pd.NA`; for a `NaN` -- a float column's or a `str` column's -- a
fresh copy of it, so a `NaN` constant the function returns itself, such as `math.nan`, is not taken for the value
given). Once a call falls back this way, `engine="python"`'s exact result is the answer for EVERY row of the column:
`return None` over `pd.Series([None, 1.5], dtype=object)` returns `[None, None]` (the first row was handed `None` and
returned it; the second row's `None` is CPython's own result, exactly as `engine="python"` gives it). A missing value
the kernel produces itself on a row the engine computes (no earlier row of the column fell back) still raises, as
before: `return None` from a `-> float` kernel given `1.0`, and given a `NaN` too
(the kernel was given a `NaN`, it returned `None`). So does a row of a `DataFrame.apply(axis=1)` whose missing field
pandas hands as a new scalar object on each access (a numeric row), where the identity cannot be established, and so
do the `output-unrepresentable` size limits
(a single row that does not fit the sandbox, a `str` result over 1 GiB). polars re-raises an exception from a `map_batches` UDF as a
new exception of the same class built from the message, so under `fallback="raise"` a refusal that crosses
`map_batches` keeps its type and text but not its `reason` attribute; call `wasm(f, fallback="raise")(series)`
directly to read it.

**The compiler is fixed for the life of the process once it is discovered.** The engine re-checks the compiler it
found on every call and sees the ordinary changes listed above, but detecting every replacement of the `pyths` binary
while the process runs is not part of the contract: a compiler made executable by another thread while the engine is
looking for one, and, on Windows, a compiler file rewritten in place with its size and modification time kept
(Windows reports the file's creation time as `st_ctime`, which an in-place rewrite does not change), can leave the
engine using its earlier decision. **A process that replaces the `pyths` binary must restart.** The decision kept is
a compile refusal, and a refusal is always loud, never a wrong value: under the default policy the call returns
CPython's exact result (`engine="python"`'s, with the `WasmEngineFallbackWarning`), and under `fallback="raise"` it
raises the refusal. Detecting in-process replacement is tracked as #636.

`pythscribe.data.fallback_report()` lists every call of the process that ran on CPython, one row per (function,
entry, reason) with its `calls` count (`reset=True` clears it); the warning itself is issued once per (kernel,
reason). It holds the calls that warned. A direct call of `wasm(f)` with a value that is not exactly an `int`, `float`
or `bool`, or with a keyword argument, runs on CPython with no warning by default (and is refused under
`fallback="raise"`): it is in `pythscribe.data.run_records()`, which lists every call and how it ended. The record belongs to the process: a `fork` child starts with an empty one. A `fork` child keeps the kernels
its parent compiled (they are valid for the same function there) and decides afresh on a function it changes itself.
It cannot compile a NEW kernel when its parent had compiled one before the fork: the WASM runtime's compiler state does
not survive `fork`, and the compile does not return. Use the `spawn` (or `forkserver`) start method for workers that
call kernels the parent has not run. Bound by
`tests/pythscribe/data_engine/test_e3_fallback_contract.py` and `test_e3_verdicts.py`.

## `engine=wasm`: which maths functions an engine kernel compiles (v0.2.10)

An engine kernel compiles the maths functions below. Two groups:

**Exact functions** (CPython's result is fixed by IEEE 754 or by integer arithmetic, and the compiled result is
CPython's on every observable: the value bit for bit, the sign of a zero and of a NaN included, the result type, and
the exception with its message): `math.sqrt`, `math.fabs`, `math.floor`, `math.ceil`, `math.trunc`, `math.isfinite`,
`math.isinf`, `math.isnan` (of a name or a literal), `math.copysign`, `abs`, `int`, `float`, `round(x)`,
`min` / `max` of two or more arguments of ONE type (all `float`, all `int` or all `bool`), and `int ** int`. Their
errors are CPython's: `math.sqrt(-1.0)` raises `ValueError`; `math.floor` / `math.ceil` /
`math.trunc` / `round` / `int` of a NaN raise `ValueError` and of an infinity `OverflowError`. `round(x)` rounds half
to even (`round(2.5)` is `2`); `min` / `max` return the first of equal arguments and never let a NaN win a
comparison, as in CPython (`max(0.0, nan)` is `0.0`, `max(nan, 0.0)` is `nan`). `0 ** -1` raises
`ZeroDivisionError`.

**`math.fmod` is not compiled** (refused with `engine-op-not-admitted`; the function runs on CPython, or the call
raises `WasmEngineRefusal` under `fallback="raise"`). For a NaN argument CPython returns whatever the C library's
`fmod` returns, and C libraries differ: which of two NaNs comes back, and whether a signalling NaN is quietened
(`math.fmod(0x7ff0000000000123, 1.5)` is `0x7ff8000000000123` with glibc and `0x7ff0000000000123` on Windows). No
single compiled kernel matches CPython on every machine, so the engine leaves the function to CPython. The float `%`
and `//` operators call the same `fmod` in CPython and are compiled; where their result is the C library's NaN, see
below.

**Two NaN operands of `+`, `-`, `*`, `/`: which NaN comes back is a documented host divergence** (entry
`two-nan-propagation` of the committed list `tests/pythscribe/data_engine/engine_host_divergences.json`). When BOTH
operands of a float `+`, `-`, `*` or `/` are NaN, CPython returns one of the two NaNs, and which one is decided by the
machine, not by Python: the C compiler's operand order and the CPU's NaN rule. CPython itself differs between
platforms (`nan + -nan` is `nan` on Linux and `-nan` on Windows). The compiled kernel is the same on every host and
returns the NaN of the operand listed below, its sign and payload kept. The list documents one more operation,
`math.fmod` (which NaN of two the C library's `fmod` returns); the engine does not compile `math.fmod` (above). This
covers only these operations, and only the case where both operands are NaN.

| operation | `engine=wasm` | Linux x86-64 CPython (NumPy scalars) | Windows x86-64 CPython (NumPy scalars) |
|---|---|---|---|
| `+` | first | first (second) | second (not measured) |
| `-` | first | first (first) | not measured (not measured) |
| `*` | first | first (second) | not measured (not measured) |
| `/` | first | first (first) | not measured (not measured) |
| `math.fmod` | not compiled | first (first) | second, a signalling NaN unquietened (as CPython) |

"First" and "second" are the operands as written (`a + b`). NumPy's column applies when a row kernel computes on the
NumPy scalars pandas hands it. Where a platform is not measured, either operand's NaN is expected; a result that is
not a NaN, or a NaN that is neither operand's, would be a defect on any platform.

**Everything else is not documented: it is exact, or the kernel is not compiled**, with one exception below (the NaN
of `+inf % y` and `+inf // y` in a numeric kernel or an `@wasm` function). One NaN operand (quiet or signalling,
either sign, either position), every non-NaN result, and the two-NaN result of every other operation (`//`, `%`,
`math.atan2`, `**`, `min`, `max`, `math.copysign`, ...) must be CPython's bit for bit, including the NaN's sign,
payload and quiet bit. Where the C library CPython calls decides a result and libraries differ, the engine does not
guess one platform's answer. In a kernel that builds text (`str(x)`, an f-string), such a composition is left to
CPython (routed, or `WasmEngineRefusal` under `fallback="raise"`; the inclusion list):

- **`%` and `//` with a float dividend, `%` with a float divisor.** CPython's `float_rem` and `_float_div_mod` take
  their result from the C library's `fmod`. For a NaN operand, glibc quietens a signalling NaN; the Windows C library
  returns it unchanged and, of two NaNs, the second. For an infinite dividend (`math.inf % 1.0`, `math.inf // 1.0`,
  any divisor that is not zero or NaN), `fmod` creates a NaN, and its sign is the C library's: glibc's is negative
  (`0xfff8000000000000`), the Windows C library's is the dividend's (`+inf` gives `0x7ff8000000000000`). The compiled
  remainder quietens, returns the first of two NaNs and gives the negative NaN, so it matches Linux and not Windows.
  `//` of an int by a float is compiled (an int dividend is never infinite).
- **`math.atan2` with a float operand, and `abs`, `math.fabs`, `math.sqrt`, `math.exp`, `math.sin`, `math.cos`,
  `math.tan`, `math.asin`, `math.acos`, `math.atan`, `math.copysign` of a float.** CPython returns the C library's
  result for a signalling NaN argument (and for two NaNs of `math.atan2`); these compositions are left to CPython.

`math.log`, `math.log2`, `math.log10`, `**` and `math.pow` are compiled: CPython's own code returns a NaN argument
itself. The engine's test suite judges every cell exactly against CPython on each platform: the platform it runs on
by measurement, every other platform by a record of that platform's CPython outcomes, measured there
(`tests/pythscribe/data_engine/engine_host_outcomes_<platform>.json`).

**A numeric kernel (one that builds no text) and an `@wasm` function return Linux's NaN for a signalling NaN under
`%`, and for `+inf % y` and `+inf // y`, on every platform.** They are not under the inclusion list. Their remainder
quietens a signalling NaN operand, and for an infinite dividend their `%` and `//` return the negative NaN
`0xfff8000000000000`. CPython on Linux returns the same. CPython on Windows keeps the signalling NaN, and returns
`0x7ff8000000000000` for `math.inf % y` and `math.inf // y` (`-math.inf` gives `0xfff8000000000000` on both). The
value prints as `nan` either way; the difference shows only through the sign bit: `math.copysign(1.0, x // y)` is
`-1.0` from the engine and `1.0` from CPython on Windows for `x = math.inf`. When both operands of `%` are NaN, the
engine returns the first, as CPython on Linux does; CPython on Windows returns the second: for `x = math.nan` and
`y = -math.nan`, `x % y` is `0x7ff8000000000000` from the engine and `0xfff8000000000000` from CPython on Windows.

**Compiled JavaScript returns the same NaN.** For `math.inf % y`, `math.inf // y` and `divmod(math.inf, y)`, the
JavaScript that `pyths` emits returns the negative NaN `0xfff8000000000000` on every platform, as CPython on Linux
does; CPython on Windows returns `0x7ff8000000000000`.

**Functions CPython takes from the C library**: `math.exp`, `math.log`, `math.log2`, `math.log10`, `math.sin`,
`math.cos`, `math.tan`, `math.asin`, `math.acos`, `math.atan`, `math.atan2`, `math.pow`, and `**` / `pow(x, y)` with a
float operand (`x ** 0.5`, `x ** 2` for a float `x`, `2 ** x`). The kernel computes them with correctly rounded
routines that are part of the compiled module, so:

- **The value is the correctly rounded one**: the double nearest to the exact mathematical result, the same bits on
  every machine and in every host of the engine.
- **The errors are CPython's**: `math.log(0.0)`, `math.sin(inf)`, `math.acos(2.0)` raise `ValueError`;
  `math.exp(1000.0)` and `10.0 ** 400` raise `OverflowError`; `0.0 ** -1.0` raises `ZeroDivisionError` and
  `math.pow(0.0, -1.0)` `ValueError`, each with CPython's message. Infinities, signed zeros and the special cases of
  `pow` (`1.0 ** nan` is `1.0`, `nan ** 0.0` is `1.0`) are CPython's.
- **Platform divergence in the last digit (documented, not a defect).** CPython calls the C library of the machine
  it runs on, and C libraries are not correctly rounded. For a small share of arguments the CPython on your machine
  therefore returns the neighbouring double, and `engine=wasm` and `engine="python"` then differ in the last digit of
  that row. The engine's value is the correctly rounded one in every such case we measured; which arguments are
  affected changes with the C library (glibc version, musl, macOS, Windows). Measured on Linux x86-64, glibc 2.39,
  CPython 3.14.7, 100,000 random arguments per function, each row checked against MPFR (the engine was the correctly
  rounded value on all 1,500,000 rows; CPython on all but the rows counted here):

<!-- engine-libm-rates:begin -->
| function | rows that differ from CPython | share | largest distance (doubles) |
|---|---|---|---|
| `math.exp` | 77 | 0.077% | 1 |
| `math.log` | 46 | 0.046% | 1 |
| `math.log2` | 90 | 0.090% | 1 |
| `math.log10` | 8,864 | 8.864% | 2 |
| `math.sin` | 125 | 0.125% | 1 |
| `math.cos` | 111 | 0.111% | 1 |
| `math.tan` | 195 | 0.195% | 1 |
| `math.asin` | 166 | 0.166% | 1 |
| `math.acos` | 73 | 0.073% | 1 |
| `math.atan` | 22 | 0.022% | 1 |
| `math.atan2` | 10 | 0.010% | 1 |
| `math.pow` | 84 | 0.084% | 1 |
| `x ** y` | 84 | 0.084% | 1 |
| `x ** 2` | 67 | 0.067% | 1 |
| `x ** 0.5` | 80 | 0.080% | 1 |
<!-- engine-libm-rates:end -->

  A difference of one double can become a larger one in what the kernel does next: `math.floor(math.log10(x))` or a
  comparison with a constant can go the other way on such a row. If a kernel must reproduce `engine="python"` bit
  for bit on these functions, keep it on `engine="python"`.
- **A NaN argument comes back as CPython returns it**, sign and payload included: `**` / `math.pow` follow
  CPython's own rule (`nan ** 0.0` is `1.0`, `1.0 ** nan` is `1.0`, otherwise the NaN argument itself), and the
  other functions return the NaN argument as the C library does (glibc: quietened). When BOTH arguments of
  `math.atan2` are NaN, which one comes back is the C library's choice: the engine returns glibc's (the second),
  the same on every host. This is not a documented divergence: where Windows' C library is not recorded to give the
  same NaN, a kernel that builds text leaves the call to CPython (above).
- **A float `**` whose CPython result is a complex number** (a negative base with a fractional exponent,
  `(-8.0) ** 0.5`) is refused for that row by name (`complex-result`), never returned as a float.
- **Cost.** Some of these routines cost more in WebAssembly than a C library's native ones. Measured on that
  machine, per row of `Series.map` over 1,000,000 rows: plain pandas takes 0.12 to 0.17 microseconds for each of
  these one-call kernels; the engine takes `exp` 0.05, `log2` 0.04, `asin` 0.07, `acos` 0.08, `atan` 0.04, `atan2`
  0.05 (2.1 to 3.1 times faster), `log` 0.15 (about the same), and `log10` 0.21, `sin` 0.38, `cos` 0.36, `tan` 0.46,
  `math.pow` 0.55, `x ** 1.5` 0.53, `x ** 2` 0.53 (1.5 to 4.0 times SLOWER). A kernel with one `exp` among ordinary
  arithmetic takes 0.05 against 0.20; a kernel without these functions 0.011 against 0.13. Where a kernel is
  dominated by `log10` / `sin` / `cos` / `tan` / `**`, `engine="python"` is the faster choice today. For a square,
  `x * x` is the same correctly rounded value as the engine's `x ** 2` wherever the result is finite, and costs no
  routine; `math.sqrt(x)` likewise for `x ** 0.5` of a positive `x`. A kernel that calls no such function is
  compiled exactly as before.

**`int ** int`** compiles with any int exponent. A negative exponent gives a float in CPython, which an int column
cannot hold: that row is refused by name (`output-int64-overflow`, the refusal of an int result the column cannot
represent), never wrapped. With a negative literal exponent (`x ** -2`) the kernel is refused at compile time; write
`float(x) ** -2`, which is what CPython computes.

**Refused** (`engine-op-not-admitted`; under the default the kernel then runs on CPython with a warning):

- `math.hypot` and `round(x, ndigits)`: exact in CPython, but they need routines an engine kernel does not carry yet.
- `min` / `max` of an `int` and a `float` (`min(x, 0)` with a float `x`): CPython returns one of the arguments, so
  the result's type depends on the values. Write both operands in one type (`min(x, 0.0)`).
- A `bool` operand of `**`, `math.pow` or `math.atan2`, and the three-argument `pow`.

**Notes.** The functions that return an `int` in CPython (`math.floor`, `math.ceil`, `math.trunc`, `round`, `int`)
need the kernel's return annotation to say so (`-> int`); a result outside int64, where CPython returns a big int,
is refused by name (`output-int64-overflow`), never wrapped. Only the `math.f(x)` spelling is compiled: an engine
kernel is compiled from its own source, so a `from math import f` name or a call of another module-level function is
refused; so is a kernel with a parameter or a local named `math` that reads `math.<attribute>` (CPython reads the
attribute from that value), and a module that gives its functions another builtins namespace (`__builtins__ =
{...}`, or a change to `f.__builtins__`) binding `round`, `min`, `max` (or any builtin the kernel names) to another
object. A `None` operand raises CPython's `TypeError`, except where a LATER argument of the same call (or the
exponent of `**`) can raise: CPython evaluates every argument before the call looks at the `None`, so the later
argument's exception wins, and such a kernel is refused (`binding-not-modelled`; bind that argument to a local
first). A `pd.NA` field of a row
(`df.apply(..., axis=1)`) is the `na-operation` refusal; under `Series.map` pandas hands the function a NaN for a
masked cell, and the result is the one `engine="python"` gives.

**Row kernels (`df.apply(f, axis=1)`).** Under a numeric common row dtype (`int64`, `Int64`, `float64`, `Float64`)
pandas hands the function NumPy scalars (`np.int64`, `np.float64`), not Python ones. Most operations give the same
result on both; where CPython's result follows the operand's TYPE instead, the kernel is refused
(`engine-op-not-admitted`, naming the NumPy scalar), because the compiled kernel cannot know which a row holds:
`math.floor` / `math.ceil` of an int field (`np.int64` has no `__floor__`: CPython converts it to a float first,
which is inexact above 2**53), `math.trunc` of an int field and `math.trunc` / `round` of a comparison of fields
(NumPy's scalars have no `__trunc__`, `np.bool_` no `__round__`: CPython raises `TypeError`), and `**` / `pow` over
a field (NumPy's power returns `inf` / `nan` or wraps where CPython raises), except an int to a non-negative int
literal (`row["a"] ** 2`). Convert first and the kernel compiles: `math.floor(float(row["a"]))`,
`float(row["a"]) ** 0.5`. A float field is a `float` subclass in NumPy, so `math.floor` / `round` / ... of a float
field compile. The exception messages of a row kernel are CPython's own run on the Python value of the row (so
`math.log(row["a"])` at `0` says "expected a positive input" where pandas' NumPy scalar gives "..., got 0.0").

**What the binding check proves, and what it trusts.** Every builtin, `math` function and `math` constant a kernel
lowers is proven, at each batch, to be the interpreter's own object, from C-level facts no Python code can set (the
builtin function's C method-table entry and module definition, the exported type and exception objects, the `math`
module's C definition and exact module type, a constant's bits); a rebinding of any of them is refused. The inventory
of WHAT must be proven (the names the kernel reads as globals, the `math` attributes it reads) is decided by the
compiler (CPython's `symtable.c` scope rules, ported) and recorded in the compiled module with the exact source it
was compiled from; the runtime reads it from the bytes it runs, and no value a Python program can rebind enters it.
A module whose record is missing, duplicated, malformed, edited after the compiler wrote it (its SHA-256 digest line
does not match) or made for other source text is refused, and so is pickling a UDF that neither a compiled module
nor a usable compiler can inventory (in both `fallback` modes). Listed refusal: a
kernel that spells an identifier outside ASCII is refused (`kernel-not-compilable`; CPython NFKC-normalizes such
identifiers, the compiler's record does not), so the default fallback runs CPython.

Bound by `tests/pythscribe/data_engine/test_engine_math_sweep.py`, `test_engine_math_witnesses.py` and
`test_engine_libm_rates.py`.

## `engine=wasm`: polars row kernels (v0.2.10)

`df.select(pl.struct(cols).map_batches(wasm(f)))` (and `wasm(f)(struct_series)`) runs a ROW kernel `f(row)` compiled:
polars hands `f` one `dict` per row (`map_elements`), and the engine reads the struct's fields as columns, with the
same results, result dtype and exceptions. A field reaches the kernel as polars hands it: an `Int8`..`Int64`,
`UInt8`..`UInt64` field as an `int`, `Float32` / `Float64` as a `float` (a NaN keeps its sign), `Boolean` as a
`bool`, `String` as a `str`, and a null field as `None`. The result's dtype is the one polars infers from the values
`f` returns, as without the engine (the dtype of the first non-null value, `Null` when every value is `None`, and
polars' own error for an empty or all-null input); the return annotation only decides whether the kernel compiles,
never the dtype, and a `None` the function returns under a non-optional annotation is computed without the engine
(the same result). Fields the kernel does not read are not read.

These shapes are not compiled and take the default fallback (`fallback="raise"` refuses them, reason
`binding-not-modelled`), because the `dict` polars hands the UDF behaves differently from what the kernel models:
`row.k` (a `dict` has no attribute `k`: CPython raises `AttributeError`), `row[0]` and a field the struct does not
have (`KeyError`), a field name that occurs twice, a field the kernel reads whose type is not one of those above
(`Datetime`, `Date`, `Duration`, `Decimal`, `Binary`, `List`, a nested `Struct`, `Categorical`, `Enum`, `Null`), a
struct with a null ROW (not a null field: polars skips such a row), a kernel that reads no field of its row, and a
NUL character in any name of the struct (its own name, or a field's at any depth and inside any container, a `Map`
included, read or not), which the Arrow C data interface cannot carry (the same holds for the name of a plain Series
handed to an element kernel, and for the names inside its dtype). On polars 1.x
a struct holding a `Datetime`, `Date`, `Duration`, `Time`, `Decimal`, `Categorical` or `Enum` field (read or not)
cannot be exported by polars itself, so such a call takes the same default fallback (as does a Series polars itself
cannot export handed to an element kernel: on polars 1.20, a `Categorical` or `Enum` one).

polars converts EVERY field of every row to a Python value, read by `f` or not, so what the struct holds beside the
fields the kernel reads decides whether the kernel can run in its place:

- a field that is a number, a bool, `bytes` or null, or a `List` / `Array` / nested `Struct` of those, costs nothing;
- a `String` field (also inside a `List`, an `Array` or a nested `Struct`) is checked by polars' strict UTF-8
  validation: a value that is not valid UTF-8 (only an unvalidated Arrow import builds one) takes the default
  fallback, which raises polars' own exception; invalid bytes in a null slot are refused too (polars itself converts
  those; the default fallback computes them);
- up to four top-level `Date`, `Datetime`, `Duration`, `Time` or `Decimal` fields are converted by polars' own
  conversion, in one pass over the rows, in the calling interpreter, as the last step before the kernel runs. What
  polars can convert depends on the interpreter as well as on the value: a time-zone-aware `Datetime` needs the zone
  from a zone database or the `tzdata` package (on Windows without `tzdata` polars raises `ZoneInfoNotFoundError`),
  a `Decimal` goes through a `decimal` context, a `Date` or `Datetime` must lie within the years 1 to 9999. Where the
  conversion fails, the call takes the default fallback, which raises polars' own exception. The pass costs about
  what polars itself spends converting those fields, so a call with such fields gains less than one over a struct of the read fields only;
- every other struct takes the default fallback, at the cost of the call without the engine: more than four such
  fields; a date, time or decimal inside a `List`, an `Array` or a nested `Struct`; a `Categorical`, `Enum` or `Map`
  field; a field of an extension type. Selecting only the columns the function reads
  (`pl.struct("a", "b")` rather than `pl.struct(pl.all())`) keeps the kernel compiled.

On polars 1.20 to 1.35, polars builds a `str` result that
starts with a `None` from its leading rows and first value only (fewer rows than its input; polars 1.36 builds every
row), so a kernel returning `str | None` under `skip_nulls=True` takes the default fallback there, which returns
polars' own result. The result of a compiled call is an instance of the input Series' class, as polars'
`map_elements` returns. As
for an element kernel, a `UInt64` value from 2**63 up is a loud refusal (the kernel's `int` is 64-bit). A struct
Series made of several chunks is read chunk by chunk and joined, at a per-row cost in Python for the null mask.

## `engine=wasm`: pandas 2.2.x / 3.0.x and polars >=1.20 run compiled; other versions are routed (v0.2.10)

The engine's observation contract is pinned on pandas 3.0.x and on pandas 2.2.x, the floor that PyFlink 2.3 and
Databricks Connect run on (R-A1-8); pandas 2.3.x and pandas 3.1 are not in the set. The supported
set is declared as the `pythscribe[pandas]` (`pandas>=2.2.0,!=2.3.*,<3.1`, Python >= 3.11) and `pythscribe[polars]`
(`polars>=1.20.0`) extras; a bare `pip install pandas` resolves pandas 3.1 today. On an unsupported version every entry
(`s.map(f, engine=wasm)`, `wasm(f)(s)`, `df.apply(g, engine=wasm)` on every axis / `raw`, `wasm(g)(df)`,
`map_batches(wasm(f))`) is ROUTED through the same fallback authority as a compile refusal: by default it returns
exactly `engine="python"`'s result with one `WasmEngineFallbackWarning` per (kernel, reason), e.g. reason
`unsupported-pandas-version` and the text `unsupported-pandas-version 3.1.1; supported >=2.2,<2.3 or >=3.0,<3.1`; with
`fallback="raise"` it raises `DataEngineVersionError` naming the installed version and the range. Nothing runs
compiled on an unsupported version. Bound by `tests/pythscribe/data_engine/test_relprep1_version_route.py`.

**On pandas 2.2 the entries are `wasm(f)(s)`, `s.pipe(wasm(f))` and `wasm(g)(df)`.** pandas' execution-engine
protocol (`s.map(f, engine=wasm)`, `df.apply(g, axis=1, engine=wasm)`) is pandas 3's: pandas 2.2 rejects
`Series.map(..., engine=...)` with its own `TypeError`, and its `DataFrame.apply` reads any engine other than
`"python"` as numba (an `ImportError` without numba; with numba installed, numba runs the function and the engine is
never called). The wrapper entries compute exactly `s.map(f)` / `df.apply(g, axis=1)`'s result on both majors. On
pandas 2.2 a `str` result column is `object` (what `s.map` builds there), and a pyarrow-backed string column
(`string[pyarrow]`, `string[pyarrow_numpy]`) is read through the array's own Arrow export (pandas 2.2's Series has no
`__arrow_c_stream__`). Whether a row kernel's `row.<name>` reads the column or a `Series` attribute is decided as pandas decides it, by
the INSTALLED pandas, on every call: `row.<name>` is refused (`row-attribute-collision`) exactly when the live
`pandas.Series` class (or a base class) has the attribute `<name>`, so `row.first` (and `backfill`, `bool`, `last`,
`pad`, `ravel`, `swapaxes`, `view`) is refused on pandas 2.2, where it is the bound method, and compiled as the column
on pandas 3.0, where it is the column; `row.from_arrow` is the reverse; an accessor registered at run time
(`pd.api.extensions.register_series_accessor`) is refused from then on. A prebuilt engine artifact is re-decided where
it runs: one built under one pandas whose read is an attribute under the running pandas is refused, never run. Write
`row["<name>"]` for a column of any name. **Listed refusal: a row field whose name is a descriptor defined on the
installed `pandas.Series` class (or a base class) is refused as `row-attribute-collision`, also where the descriptor
raises AttributeError and pandas falls back to the column** -- pandas' own accessors `row.list` and `row.struct` on a
non-list row, and a user-added `Series` property whose getter raises AttributeError (CPython's `slot_tp_getattr_hook`
then calls pandas' `__getattr__`, which reads the column). The engine decides by the class lookup alone and never runs
the descriptor. This is a keyed, loud refusal, never a wrong value: with `fallback="raise"` it raises
`WasmEngineRefusal` (reason `row-attribute-collision`); under the default policy the CPython fallback returns pandas'
own result (`engine="python"`'s) with one `WasmEngineFallbackWarning`. Write `row["<name>"]` to compile it. Bound by
`tests/pythscribe/data_engine/test_floor_row_attrs.py` (on both pandas majors) and by
`tests/pythscribe/data_engine/test_floor_pandas22.py` and the floor leg
(`tests/pythscribe/data_engine/test_floor_leg.py`: CPython 3.12 + pandas 2.2.3 + pyarrow 20.0.0). A row field's missing
value is what pandas hands the same UDF: the frame's common row dtype's missing value when that dtype is not `object`
(pandas 2.2's `string[pyarrow_numpy]`, named `string`, hands `nan`), the column's own otherwise; bound by
`tests/pythscribe/data_engine/test_floor_missing_kind.py` on both pandas majors.

**pyarrow 16.0 or later.** The engine reads a pyarrow-backed pandas column through `ChunkedArray.__arrow_c_stream__`,
which pyarrow 14 and 15 do not have (they export the Array capsule only). With an older pyarrow installed, every
pandas entry is routed like an unsupported pandas (reason `unsupported-pyarrow-version`: by default `engine="python"`'s
result with one warning; `fallback="raise"` raises `DataEngineVersionError`). pyarrow 26 needs NumPy 2 by itself (it
refuses to import beside NumPy 1.26; pandas then has no pyarrow); pyarrow 16 to 25 run with NumPy 1.26 and 2.x.

**On a host interpreter other than CPython 3.14.** A compiled kernel computes CPython 3.14.7's values whatever
interpreter hosts it; the `engine="python"` oracle is the host. When a kernel raises on a row, the exception (type AND
message) is the host's own: the engine re-runs the UDF on that row's observed value in the host interpreter, so a
message that changed between minors (`float division by zero` on 3.12, `division by zero` on 3.14) is the host's; if
the host does not raise there, the call raises `WasmInternalError` (never a value). Kernels that would read
version-specific tables (the Unicode database, `re`) or names a minor lacks (`math.fma` before 3.13) are not compiled
by the engine today. Measured on the corpus of 333 real-shaped UDFs: 0 value differences between CPython 3.12 and
3.14.7 over the admitted kernels.

## `engine=wasm` on PyFlink / Spark: what the shipped UDF's internal objects do not guard (v0.2.10, #638)

The PyFlink entry (`pythscribe.data.flink`, [flink.md](flink.md)) and the Spark preview ([spark.md](spark.md)) carry
a UDF to the workers inside a `Shipment`, from which each worker builds a `WorkerUdf`. Both are internal, and their
state (the callable, the options, the `decorated` flag, the entry's kind, and on a worker the name and text it
received) is immutable once built: every attribute write or delete on the objects, on their classes, and every
`__class__` assignment raises (the classes carry CPython's immutable-type flag, as built-in types do). Not guarded:
deeper patching of the library itself -- `ctypes` surgery (clearing that flag), writing to their metaclass,
`gc.get_referents`, or replacing functions in pythscribe's modules -- after which no result is promised. The flag is
set only on a release, GIL, 64-bit CPython 3.10-3.14 build, and only where every write is confirmed; elsewhere
(another interpreter or version, a debug, free-threaded or 32-bit build, no `ctypes`, or an audit hook that refuses
`ctypes` address access) the same writes are refused by an audit hook instead, which costs a Python call per audit
event while it is installed, and writing a special method (`__call__`, `__getattribute__`, ...) onto these classes
with `type.__setattr__` is not guarded. The audit hook counts only once it is seen to refuse the write it guards: at
import it is asked to refuse a `__class__` assignment of a private throwaway object (an `object.__setattr__` audit
event, which other installed hooks see once). Where neither is available -- an installed audit hook refuses
`sys.addaudithook` with an `Exception` (so nothing is added), or refuses that `object.__setattr__` event before ours
sees it -- the module imports but building a `Shipment`, new or unpickled, raises `RuntimeError`, under every
`fallback` setting. An audit hook that raises a `BaseException` other than `Exception` stops the import (the import
raises it) when it does so on `ctypes` address access, or, where the audit hook is used, on `sys.addaudithook` or on
that `object.__setattr__` event. In both modes the raw `__abstractmethods__` setter and deleter are not refused (as on
built-in types); in the audit-hook mode neither are the raw `__annotations__` setter and deleter, the raw
`__annotate__` setter (Python 3.14), nor a new non-special class attribute written with `type.__setattr__`; none of
them changes what the UDF computes. Both classes derive from `itertools.repeat` (their frozen storage), so
`isinstance(x, itertools.repeat)` is true for them; no public API returns either object.

## `engine=wasm`: the memory of a `str` result (A4-E, v0.2.10)

A `str` result over 1 GiB of UTF-8 is refused by name (`output-unrepresentable`, naming the
row that crossed). **That limit bounds the result's bytes, not the memory the call takes.**
Every row of the result is also a Python `str`, on pandas' Python and pyarrow storage alike,
and nothing bounds that per-row cost. So a result under the limit can still need far more
memory than 1 GiB when its rows are short.

Peak memory of the whole process, in GiB, at the 1 GiB limit, for a kernel that builds a new
`str` per row through `Series.map`. Figures marked (x) are extrapolated from smaller runs and
are floors on pyarrow storage; the bold figure was measured:

| Result row | No pyarrow: engine | `engine="python"` | pyarrow: engine | `engine="python"` |
|---|---|---|---|---|
| 1 byte | 45 (x) | 59 (x) | 45 (x) | 68 (x) |
| 2 bytes | 37 (x) | 54 (x) | 38 (x) | 59 (x) |
| 4 bytes | 19 (x) | 27 (x) | 20 (x) | 31 (x) |
| 8 bytes | 12 (x) | 16 (x) | 13 (x) | 18 (x) |
| 16 bytes | **6.1** | 8.2 (x) | 7.6 (x) | 10 (x) |

The engine is not always the lighter arm:

- **Lighter:** a kernel that builds a new `str` per row, on short rows: about 0.7x of
  `engine="python"` through `Series.map` and about 0.5x through `DataFrame.apply`.
- **Heavier, up to about 1.5x:** a kernel that returns an existing object, such as a
  `.strip()` that strips nothing, a constant or a label. CPython hands back the same `str`;
  the engine decodes a new one per row, because a result crosses the boundary as bytes.
- **Heavier, up to about 1.7x:** long rows, or a small column. The engine holds one wire copy
  of the input plus its sandbox, which CPython does not need.

### D78 — `__name__`: which module is `"__main__"`, and where nothing is (v0.2.10)

`__name__` is `"__main__"` in the module that was started and the module's own name in every other one, as in CPython.
`pyths run`, `pyths test`, `node app.js` and a `pyths bundle` file started with Node run the entry module's
`if __name__ == "__main__":` block. These cases differ from what you might expect:

- **A browser page, a Vite, Next or webpack page, a Cloudflare Worker.** Such a host starts no file, so every module
  has its own name and no main block runs. A `pyths bundle` file loaded by a page is such a case too: its entry module
  has its own name there, and its main block runs only when Node, Deno or Bun starts the file. (Deno 1.x gives a program
  no `process` object, so there too every module has its own name; use Deno 2.) Call the function you want to run from
  the page instead of putting the call in a main block.
- **Node before 20.16, 21.x, and 22.0 to 22.2.** These versions give a program no reliable way to find out which file
  was started. A module compiled with `pyths compile`, or the entry of a `pyths bundle` file, stops with a
  `RuntimeError` that names the Node versions it needs, when it first reads `__name__`. That holds for an imported
  module too, for example one that a test file imports under `node --test`. A program that never reads
  `__name__`, `pyths run` and `pyths test` work on every supported Node.
- **A file that was renamed after it was compiled.** The compiler writes the output's file name into the module. When
  the started file has another name, `__name__` is the module's own name and one line on stderr says so. Compile with
  `-o <name>` instead of renaming the file.
- **Several compiled modules merged into one file by another bundler, started with Node.** All of them share that
  file's address. The module whose file name equals the merged file's name is `"__main__"`; the others have their own
  names, and one line on stderr says that a module of another name was found. So the entry's main block does not run
  when the merged file has another name than the entry (`app` merged into `dist/index.js`). If the merged file is
  named like a module that the entry imports (`server.mjs` holding `cli` and `server`), that imported module is
  `"__main__"` and its main block runs, with no message. Build the file with `pyths bundle`, which knows the entry, or
  do not depend on a main block: call the entry function explicitly, at the top level of the entry module or from a
  small JavaScript file that imports it.
- **A bundler that empties `import.meta`** (esbuild's CommonJS and IIFE formats). Every module has its own name and no
  main block runs, also when Node starts the file. Build with `pyths bundle`, or call the entry function explicitly.
  The bundler's ES module format keeps `import.meta`, and then the case above applies.
- **A process manager that imports the file instead of starting it** (PM2 does). The file is an imported module there,
  so its main block does not run.
- **A module that is started and also imported by another module.** JavaScript has one instance of a module: it is
  `"__main__"` for both. CPython loads the file a second time under its own name. The exception is a preload that
  imports the file before Node starts it (`node --import ./app.js app.js`): Node 22.18 and later 22.x, and 24.2 and
  later, say that the file was imported, so it has its own name and its main block does not run.
- **A module inside a package.** Its name is the name of its file, without the package's: `pkg/tools.ps` reads `tools`,
  where CPython reads `pkg.tools`. An imported `__main__.ps` is named after the file it was compiled to
  (`-o cli.js`: `cli`), and `pkg.__main__` when that file is `__main__.js` too.

### D79 — an `async def` that the browser or React calls and drops does not run (v0.2.10)

Calling an `async def` makes a coroutine and runs nothing, as in CPython. Regular JavaScript starts an `async`
function at the call, so a browser API or React calls a callback and drops its result. Given an `async def`, such a
caller makes a coroutine that nothing runs: **the body does not run, and PythScribe prints nothing**.

**Does not run**, whether the callback is the `async def` itself (a function or a method), `lambda: load()`, a `def`
that returns `load()`, or `functools.partial(load)`:

- an event prop (`on_click=load`), a `ref`, and a callback prop that a JavaScript component calls;
- `use_effect` / `use_layout_effect`, and the clean-up function of an effect;
- `setTimeout`, `setInterval`, `queueMicrotask`, `requestAnimationFrame`, an observer's callback, the function given
  to `Promise(...)`;
- a listener in the page: `addEventListener`, `el.onclick = load`, and `add_event_listener` or `create_element` of
  `pyths.dom`. (Node's own `EventTarget` takes a listener's result, so there the body runs.)
- `route`, `not_found` and `on_navigate` of `pyths.web.router`, and `on_retry` of `retry`;
- an `async def` lifecycle method of a class component (`componentDidMount`);
- a function you export, when JavaScript code calls it without `await`.

A `def` that only calls `load()` as a statement does not run it either, here or in CPython.

**Runs, needs no change:**

- a callback whose result the caller takes: `form(action=load)`, `start_transition(load)`, the start function of
  `use_transition()`, the action of `use_action_state`, and a function given to a promise's `.then(...)`;
- an exported function that the framework or your JavaScript code awaits, such as a Next.js route handler (`GET`);
- an `async def` that is a `@component`, a server action (`"use server"`), a worker's `@handler`, or one of the
  Next.js functions `generate_metadata`, `generate_static_params`, `get_server_side_props`, `get_static_props` and
  `get_static_paths`. `@handler` also makes the function the module's default export, so do not use it on an event
  handler.

**Write instead:** pass the coroutine to `asyncio.ensure_future`, which starts it at the call.

```python
import asyncio

button(on_click=lambda: asyncio.ensure_future(load()), "Load")
button(on_click=lambda e: asyncio.ensure_future(save(e.target.value)), "Save")
setTimeout(lambda: asyncio.ensure_future(load()), 1000)

def start():
    asyncio.ensure_future(load())
use_effect(start, [])
```

A `def` that calls `asyncio.ensure_future(...)` works in every position above; give it the parameters the caller passes.
In an effect prefer it to the lambda: the lambda returns the task, and with `react.use_effect` or a renamed import
React logs that an effect must return only a clean-up function. For several steps in order, await them in one
`async def` and start that one; to start several at once, use `asyncio.gather(a(), b())`.

**A `def` or `async def` with no parameters, given to a caller that passes an argument,** raises
`TypeError: clicked() takes 0 positional arguments but 1 was given`, as a Python call would. Regular JavaScript drops
the extra argument. The browser passes the event to every listener, so `el.addEventListener("click", clicked)` needs
`def clicked(event=None):` or `def clicked(*args):`, or `lambda: clicked()` at the call. A module that imports `react`
or any `pyths.` module, or that defines a `@component`, `@psx` or `@handler`, does not make this check for its own
functions. The module that defines the function decides: `on_click=clicked` raises when `clicked` comes from a helper
module without such an import.
