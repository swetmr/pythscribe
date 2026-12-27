# p2w arm — triage of every diverge (and the loud crashes)

Baseline: pyths 0.2.9 @ dev 652b22f5 (post-#529), oracle CPython 3.14.7, verbatim sources. `diverge` = a stdout CPython did not
print (a bug). All 7 diverges are JS-backend semantics; the `wasm` column diverges on the same 7
programs with **0 functions admitted** (the diverging code runs in JS on the auto-route), so none
is in the WASM classes (#445/#515/#521 error propagation, #522/#523 numeric repr, admission,
boundary) nor JS arg binding (#490/#483). All are NEW root classes, one issue each:

| Root class (NEW) | Issue | Programs (js + wasm diverge) |
|---|---|---|
| LINC: a `dict_keys` view kept beyond the expression that made it refuses at run time (`LINC:T:dict_keys.*#escape`, the #543 decision; reviewed in sweep18b A25) | #543 | js_object_methods |

Loud crashes: **none** since #529 (merge c7893cfe) — it fixed the whole cluster the first baseline
recorded: `from __future__ import annotations` → import of package `--future--` (was 99/104 in the
retired `js_verbatim` column, and the reason the scored columns blanked that line — edit now removed),
Ellipsis literal (`ellipsis`), `filter(None, …)` (`builtins_map_filter_edge`/`_simple`), prefixed
`int(s, base)` (`builtins_string_conversions`), `int.to_bytes` (`bytes_methods`). Counts
js 91/1/5/7 → 96/1/0/7, wasm 6/86/5/7 → 6/91/0/7 (match/refuse/crash/diverge; before the
`offwasm` split). Since opus r2 N-a the wasm column separates `offwasm` (ran correctly, 0 functions
admitted) from `refuse` (compile refusal only): wasm 6/90/1/0/7 (match/offwasm/refuse/crash/diverge)
— the 90 routed-off rows were `refuse`; every other status is unchanged. The #529 review
follow-ups (#530 hasattr on primitives, #531 unbound builtin methods, #532 generator subscript) are
surface in no non-match p2w row.

Loud compile refusals (either column; the wasm-only `offwasm` "routed off WASM" is the by-design
auto-route and needs no row):

| Refusal | Issue | Programs (js + wasm refuse) |
|---|---|---|
| builtin `id()` not supported yet (loud compile refusal) | #533 | builtins_introspection |

Fixing any row moves its baseline status: shrink `baseline.json` in the same PR (`--capture`).

**Enforced** (`tests/conformance/harness.py p2w_golden`, S4 + r2 S-a): every non-match baseline row (diverge/crash/refuse
in any column; `offwasm` exempt) must be listed by exact name in the **Programs** cell (last cell,
comma-separated) of a table row above whose **Issue** cell carries an `#issue`; a mention in the
description or as a prefix does not count. The ratchet and `--capture` both fail otherwise (paired
controls: `--mutant untriage:<name>` and the precision control `--mutant mark:<name>` go RED).

## Refusal boundary (recorded, loud, by design)

A.11 batch 1 (2026-10-15): `class_super` left `diverge` through the compile-time refusal of `super()` used as a value (B3c); counts js 97/2/0/5, wasm 6/91/2/0/5 (match/[offwasm/]refuse/crash/diverge). The remaining 5 diverges are FIX classes (#524 ×2, #525, #527, #528).

A.11 batch 2 (2026-10-15, `fix/a11-runtime` merged with batch 1): the runtime small-fix classes closed `class_property`, `class_property_basic` (#524), `bytes_encoding` (#527) and `generator_protocol` (#528); `unpacking_advanced` (#526) was already `match` on the batch-1 baseline (stale row, dropped). Counts js 101/2/0/1, wasm 6/95/2/0/1 (match/[offwasm/]refuse/crash/diverge); the one remaining diverge is the FIX class #525 (`match_statements`).

A.11 batch 2 x batch 3 merge (2026-10-15, `main` @ 2cc38f00 merged into `fix/a11-runtime`): the codegen/lexer S classes closed `match_statements` (#525, mapping-pattern value sub-patterns, C7). Recaptured with the merged binary: counts js 102/2/0/0, wasm 6/96/2/0/0 (match/[offwasm/]refuse/crash/diverge) — 0 diverges, no match lost against either parent baseline.

| Refusal | Boundary | Programs |
|---|---|---|
| a class body defining `__new__`/`__setattr__`/`__delattr__`/`__getattribute__`/`__set_name__`/`__init_subclass__`/`__class_getitem__`/`__get__`/`__set__`/`__delete__`; a read or write of `__dict__`/`__code__`/`__defaults__`/`func_defaults`/`__kwdefaults__`/`__annotations__`/`__closure__`/`__globals__` or a store/del of `__class__`; `super(...)` used as a value (any position other than the base of `super().attr` / `super().m()`) | boundary:object-model-dunder | class_super |

## Boundary classes

| Class | Definition |
|---|---|
| boundary:object-model-dunder | a class body defining `__new__`/`__setattr__`/`__delattr__`/`__getattribute__`/`__set_name__`/`__init_subclass__`/`__class_getitem__`/`__get__`/`__set__`/`__delete__`; a read or write of `__dict__`/`__code__`/`__defaults__`/`func_defaults`/`__kwdefaults__`/`__annotations__`/`__closure__`/`__globals__` or a store/del of `__class__`; `super(...)` used as a value (any position other than the base of `super().attr` / `super().m()`) — refused at compile time, `boundary.rs` B3, v0.2.10; lifted in v0.2.11 (#609). `__mro__`/`__bases__` reads and `super().m()`/`super(C, self).m()` stay admitted (609c M2: a builtin subclass's `__new__` is admitted, I3) |
| boundary:coroutine-as-value | in a module that drives coroutines with `.send()`/`.throw()`/`.close()` (coroutine protocol mode, the B4 evidence: an un-awaited `async def` call reaching the protocol directly, through a name or through a parameter), an `await` / `async for` inside a comprehension or generator expression of a coroutine function — refused at compile time, `boundary.rs` B4 residual; the coroutine protocol itself (`send`/`throw`/`close`, `await` delegation, `types.coroutine`, `cr_*`) was LIFTED by 609b (#609) |
