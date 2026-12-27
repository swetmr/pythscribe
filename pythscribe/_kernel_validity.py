"""The kernel-validity authority: when may a cached decision about a callable be used for THIS call?

pythscribe caches decisions about a user's callable: a compiled WASM kernel (an admission), a compiler's refusal, the
kernel's source text, its kind, the bytes it ships. Each is correct only for what it was decided from. CPython decides
what a call runs at definite points, and this module observes exactly those inputs, once, and keys every decision on
that one observation:

* the code and the defaults: read ONCE per call, when the frame is pushed (`Objects/call.c:_PyFunction_Vectorcall` ->
  `Python/ceval.c:_PyEval_Vector` -> `_PyEvalFramePushAndInit`, `initialize_locals`); settable by
  `Objects/funcobject.c:func_set_code` / `func_set_defaults` / `func_set_kwdefaults`;
* the closure cells' contents: read at every `LOAD_DEREF`, settable (`Objects/cellobject.c:cell_set_contents`);
* the globals and builtins namespaces: fixed per function (`__globals__` / `__builtins__` are READONLY members of
  `func_memberlist`); the bindings of the names the kernel lowers are re-checked per batch by `_binding_proof`
  (proven from C facts on a miss, compared by identity on a hit; this module wraps it and adds no binding check of its
  own);
* for a decorated kernel (a wrapper whose artefact was made from an INNER function): the wrapper's own state, the
  object that holds the inner function, and the inner function's state;
* the compiler identity and the input signature: values the consumer computes at the call and passes in.

The contract every consumer follows (the engine's `WasmUdf` on every entry, the `@wasm` wrapper's server and browser
lanes, and any transport that ships a kernel to a worker):

1. Observe ONCE per call: `obs = observe(fn, inner)`. Nothing derived for this call reads the callable again; the
   code a source text is located from is `code_of(obs)`, never `fn.__code__`.
2. Take the record for that observation: `rec = verdicts.record(obs)`. A record is valid for exactly one observation
   (identity of every element). On any difference a NEW record is installed; everything in it is derived afresh from
   its own observation, so a record can never pair one observation with another's derivation, whatever other
   threads do meanwhile.
3. Check the bindings the kernel lowers through `rec.bindings(fn, inventory)` (per batch).
4. Use a remembered decision only through `rec.verdict(key, identity_now)`; store one only through
   `rec.remember(key, identity, kind, value)`. An ADMISSION made by a compiler is usable under the same compiler, or
   when no compiler is usable now (its bytes are then the artifact); one made by no compiler (a verified artifact,
   identity None) always; a REFUSAL only under the same, usable compiler.
5. A consumer that keeps its own artefact outside a record (the `@wasm` wrapper's bound server kernel) stores the
   observation it was made for and asks `holds(obs, fn, inner)` before every use.

Linearisation: a call observes the state once and runs the decision made for that observation, which is what CPython
does when the frame is pushed at that instant; a concurrent store after the observation affects later calls only.

`fork`: this module holds no lock and no per-process resource. A record is a pure function of its observation, and a
fork child's copies of the observed objects keep their identities, so a record made before the fork is exactly as
valid in the child, and a change the child makes is seen by the child's next observation only (the parent's
records are untouched). The child therefore reuses the parent's records -- and must: a wasmtime module cannot be
compiled in a fork child of a process that compiled one (wasmtime's process-wide compile state; measured as a hang),
so re-deriving an admitted kernel there would hang where reusing it runs. The engine's per-process state (the
fallback report, its locks) is reset by the engine's own fork hook.

Nothing here resolves a name through the program's builtins namespace (the module runs on `_binding_proof`'s builtins
built from C, as `_binding_proof` itself does), and nothing calls a hook of the user's objects: every read is a C-level
member or getset of an exact function or a cell, compared by identity (`operator.is_`).
"""
import operator as _op

from . import _binding_proof as _bp

if _bp._TRUSTED is not None:
    __builtins__ = _bp._TRUSTED  # (see `_binding_proof`: names below resolve in the builtins built from C)

FUNCTION = _bp.C.function_type if _bp.C.function_type is not None else (lambda: 0).__class__
_TYPE = _bp.TYPE
_IS = _op.is_
_EMPTY_CELL = _bp.ABSENT  # an empty cell's marker (a C-unique object no program holds)

# the decision kinds
ADMIT, REFUSE = "admit", "refuse"
MISS = _bp.ABSENT


_STATUS: list = []  # the status module, imported once (an import statement per call costs more than the check)


def _fault() -> str:
    if not _STATUS:
        from .runtime import status as _status

        _STATUS.append(_status)
    return _STATUS[0]._fault() or ""


def _state(f) -> tuple:
    """The executable state of an exact function, read once: (the function, its code, defaults, kwdefaults, the
    number of closure cells, each cell's contents)."""
    closure = f.__closure__
    if closure is None:
        return (f, f.__code__, f.__defaults__, f.__kwdefaults__, 0)
    out = [f, f.__code__, f.__defaults__, f.__kwdefaults__, len(closure)]
    for c in closure:
        try:
            out.append(c.cell_contents)
        except ValueError:  # an empty cell
            out.append(_EMPTY_CELL)
    return tuple(out)


def observe(fn, inner=None) -> tuple:
    """THE one read of `fn`'s executable state (a flat tuple, compared element by element by identity). `inner`
    (optional) maps that observation to the object holding the inner function an artefact was made from and that
    function -- `(holder, inner_fn)` -- or None; it must derive its answer from the observation's own objects. A
    callable that is not an exact function is observed as itself (no derivation from its code is ever admitted)."""
    if _TYPE(fn) is not FUNCTION:
        return (fn,)
    s = _state(fn)
    if inner is None:
        return s
    pair = inner(s)
    if pair is None:
        return s
    holder, raw = pair
    if _TYPE(raw) is not FUNCTION:
        return s + (holder, raw)
    return s + (holder,) + _state(raw)


# e5rows M2: the marker that opens an observation's HELPER part (`observe_unit`); a C-unique object no program holds
HELPERS = object()


_NAMES: dict = {}  # id(code) -> (code, the fault it was read under, its `_global_names`): a code object is immutable


def _global_names(co) -> tuple:
    """The names `co` and every code object nested in it may read as globals (`co_names`: `LOAD_GLOBAL`'s and
    `LOAD_NAME`'s operands, attribute names too -- a superset, so the observation can only be finer), each once, in
    order -- less the names the binding proof governs (`_binding_proof.obligation`: a builtin, `math`, `reduce`,
    `Array`), whose bindings `_binding_proof` reads and re-reads itself (rule 3; one authority per binding).
    Remembered per code object (held in the entry, so its id is never reused while the entry lives)."""
    fault = _bp._fault()
    hit = _NAMES.get(id(co))
    if hit is not None and hit[0] is co and hit[1] == fault:
        return hit[2]
    out, seen, stack = [], set(), [co]
    while stack:
        c = stack.pop()
        for n in c.co_names:
            if n not in seen:
                seen.add(n)
                if _bp.obligation(n, fault) is None:
                    out.append(n)
        for k in c.co_consts:
            if _TYPE(k) is _TYPE(co):
                stack.append(k)
    names = tuple(out)
    if len(_NAMES) > 4096:
        _NAMES.clear()
    _NAMES[id(co)] = (co, fault, names)
    return names


def observe_unit(fn, inner=None) -> tuple:
    """`observe(fn, inner)`, followed -- for an exact function that is not a decorated kernel's wrapper -- by the
    HELPER part (e5rows M2; review r1 N2): `HELPERS`, the number `n` of resolved names, then the RESOLUTION -- `n`
    pairs `name, binding`: every global name the observed codes read (`_global_names`, nested code included; the
    binding proof's own names excepted), each once, with the object it is bound to in the observed `__globals__` NOW
    (`MISS` when unbound), whatever kind of object that is -- then the STATE (`_state`) of each distinct exact function so reached other than the observed
    function itself, recursively through those sharing the globals. The two parts are the two things CPython reads:
    `LOAD_GLOBAL` resolves a name at the call (`_PyDict_LoadGlobal` over `__globals__`), and the frame then runs that
    function's CURRENT code, defaults and closure (`_PyFunction_Vectorcall`). So a rebinding of any name the unit
    reads -- to another function, to a non-function, or unbinding it -- and a re-coded, re-defaulted helper are each
    a different observation, and no decision made for the old one is used (rule 2). The globals are read with
    `dict.get` on the exact dict only (no hook); a non-dict namespace gives an empty helper part (no helper is then
    compiled, and the unit refuses the call as an unknown name)."""
    s = observe(fn, inner)
    if len(s) < 5 or inner_of(s)[0] is not None:
        return s
    if _fault() == "helper_obs_dropped":  # control: the helpers are not part of the observation
        return s
    return s + _helper_part(s[0], s[1])


def _helper_part(f, code) -> tuple:
    g = f.__globals__
    if _TYPE(g) is not dict:
        return (HELPERS, 0)
    names: list = []
    states: list = []
    read = set()
    seen = [f]
    todo = [code]
    fault = _fault()
    while todo:
        co = todo.pop(0)
        for name in _global_names(co):
            if name in read:
                continue
            read.add(name)
            v = g.get(name, MISS)
            known = _TYPE(v) is FUNCTION and any(map(_IS, seen, [v] * len(seen)))
            if fault != "helper_resolution_dropped" or (_TYPE(v) is FUNCTION and not known):
                names.append(name)  # (control: as round 1 -- only a function not yet seen, never the kernel's name)
                names.append(v)
            if _TYPE(v) is not FUNCTION or known:
                continue
            seen.append(v)
            st = _state(v)
            states.extend(st)
            if v.__globals__ is g:
                todo.append(st[1])
    return (HELPERS, len(names) // 2) + tuple(names) + tuple(states)


def _helper_at(obs: tuple):
    i = next((k for k, x in enumerate(obs) if x is HELPERS), None)
    return None if i is None else i + 1


def resolution_of(obs: tuple) -> dict:
    """The RESOLUTION of an observation made by `observe_unit`: {global name the unit's codes read: the object it was
    bound to in the observed globals (`MISS`: unbound)}; empty without a helper part."""
    i = _helper_at(obs)
    if i is None:
        return {}
    n = obs[i]
    return {obs[i + 1 + 2 * j]: obs[i + 2 + 2 * j] for j in range(n)}


def helpers_of(obs: tuple) -> list:
    """The function STATES of an observation's helper part (`observe_unit`), in observation order: each distinct
    exact function the unit's names resolved to, other than the observed function itself."""
    i = _helper_at(obs)
    if i is None:
        return []
    out = []
    i += 1 + 2 * obs[i]
    while i < len(obs):
        n = 5 + obs[i + 4]
        out.append(obs[i:i + n])
        i += n
    return out


def same(a: tuple, b: tuple, fault: str | None = None) -> bool:
    """Are two observations of the same state (every element identical)?"""
    if (_fault() if fault is None else fault) == "validity_code_only":  # control: the code object alone
        return len(a) > 1 and len(b) > 1 and a[1] is b[1]
    return len(a) == len(b) and all(map(_IS, a, b))


def holds(obs, fn, inner=None) -> bool:
    """Is `fn`'s state NOW the observed one? (For a consumer that keeps its own artefact: rule 5.)"""
    if obs is None:
        return False
    fault = _fault()
    if fault == "validity_never_checked":  # control: the artefact is used whatever the state
        return True
    return same(obs, observe(fn, inner), fault)


def code_of(obs: tuple):
    """The code object of the observed function (None for a callable that is not a function)."""
    return obs[1] if len(obs) > 1 else None


def cells_of(obs: tuple) -> tuple:
    """The observed closure cells' contents."""
    return obs[5:5 + obs[4]] if len(obs) > 4 else ()


def inner_of(obs: tuple) -> tuple:
    """(holder, the inner function's observed state) of an observation made with `inner`, or (None, ())."""
    if len(obs) <= 4:
        return None, ()
    n = 5 + obs[4]
    if len(obs) <= n or obs[n] is HELPERS:
        return None, ()
    return obs[n], obs[n + 1:]


def _same_unit(a: tuple, b: tuple) -> bool:
    """Are two proof units the same: the same functions (identity) with equal inventories, in order?"""
    return len(a) == len(b) and all(x[0] is y[0] and x[1] == y[1] for x, y in zip(a, b))


class Record:
    """Everything decided for ONE observation: the consumer's own `payload` (made by the
    store's factory from the observation), the binding proof state, and the remembered decisions."""

    __slots__ = ("obs", "payload", "proof", "entries")

    def __init__(self, obs: tuple, payload):
        self.obs = obs
        self.payload = payload
        self.proof = None  # (the `_binding_proof` snapshots, their verdict, the unit proved), published by ONE store
        self.entries: dict = {}

    def bindings(self, unit: tuple, prove=None, verdict=None):
        """The refusal text when a binding the compile unit lowers is not proven to be the interpreter's own NOW
        (None: every one is). `unit` is one `(function, inventory)` pair per function of the compile unit: the
        function whose OWN namespaces that function's names resolve in (CPython: `LOAD_GLOBAL` reads the running
        frame's globals and `f_builtins`, the called function's `func_builtins`, which need not be another unit
        function's) and the inventory proven for it (the compiler's, #634). A hit re-reads every object the last
        proof read (`_binding_proof.stale`, per pair); a miss proves every pair afresh. `prove(fn, inventory)` /
        `verdict(fn, inventory, snap)` let a consumer route the proof through its own wrapper of `_binding_proof`
        (the `@wasm` lanes' `prove_bindings` / `module_shadow_problem`, so every lane takes one verdict); by default
        `_binding_proof.prove_function` and its own problem. The first pair's problem is reported first."""
        unit = tuple(p for p in unit if p[1][0])
        if not unit:
            return None
        st = self.proof  # read ONCE: the snapshots, their verdict and the unit they proved are one object
        # a proof holds for the unit it was made for only (each function AND the inventory proved for it): a refused
        # inventory reads no binding (its snapshot is never stale), so without the inventories in the key a refusal for
        # want of a compiler would outlive the compiler's return, and a proof of a smaller inventory would answer a
        # larger one
        if st is not None and (_same_unit(st[2], unit) or _fault() == "validity_proof_any_inventory") \
                and (not any(map(_bp.stale, st[0])) or _fault() == "validity_proof_reused"):  # (controls)
            return st[1]
        snaps = []
        problem = None
        for fn, inventory in unit:
            snap = prove(fn, inventory) if prove is not None else _bp.prove_function(fn, inventory[0], inventory[1])
            snaps.append(snap)
            if problem is None:
                problem = verdict(fn, inventory, snap) if verdict is not None else snap[5]
        self.proof = (tuple(snaps), problem, unit)
        return problem

    def verdict(self, key, identity_now):
        """The remembered decision for `key` if it may be used under `identity_now` (the compiler identity this call
        would use, None = no usable compiler), else MISS. The rule is the module's rule 4."""
        hit = self.entries.get(key)
        if hit is None:
            return MISS
        ident, kind, value = hit
        if ident is None:  # made by no compiler (a verified artifact; a decision read from the text alone)
            return value
        if ident == identity_now:  # (the same, usable compiler: `ident` is not None here)
            return value
        if kind == ADMIT and identity_now is None:  # the shipped-bytes rule: the bound bytes are the artifact
            return value
        if _fault() == "validity_identity_ignored":  # control: a decision outlives the compiler that made it
            return value
        return MISS

    def remember(self, key, identity, kind: str, value) -> None:
        self.entries[key] = (identity, kind, value)

    def forget(self, key) -> None:
        self.entries.pop(key, None)


class Verdicts:
    """The per-callable store: one record slot, replaced by ONE store when an observation differs. `make(obs)` builds
    a record's payload."""

    __slots__ = ("_slot", "_make")

    def __init__(self, make):
        self._slot = [None]
        self._make = make

    def record(self, obs: tuple) -> Record:
        r = self._slot[0]  # read ONCE
        fault = _fault()
        if r is not None and same(r.obs, obs, fault):
            return r
        if r is not None and fault == "validity_token_ignored":  # control: the record is never replaced
            return r
        nr = Record(obs, self._make(obs))
        self._slot[0] = nr
        return nr

    def peek(self):
        """The installed record (or None), without observing: for inspection only, never for a decision."""
        return self._slot[0]
