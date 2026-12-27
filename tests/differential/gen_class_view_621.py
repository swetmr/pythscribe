"""Generated differential rows: a class-object read resolves through the RECEIVER's current MRO, whatever class of the
hierarchy was updated, and agrees with the instance lookup.

    python3.14 tests/differential/gen_class_view_621.py

writes `corpus.d/class_view_621.json` and its entry in `corpus.d/MANIFEST.json`.

CPython: `Objects/typeobject.c:_Py_type_getattro_impl` looks the name up with `_PyType_LookupRef(type, name)` over the
RECEIVER's MRO (`find_name_in_mro`) and applies the entry's descriptor with no instance and owner `type`
(`funcobject.c:cm_descr_get` binds the receiver class, `sm_descr_get` / `func_descr_get` give the function, a property
gives itself); `type_setattro` stores into (or deletes from) the type's dict and calls `type_modified`
(`PyType_Modified`), so the next lookup of the type or of any subclass walks the current MRO.

One row = one program: a hierarchy x what the root `A` defines x what the overriding class `X` defines x the update x
the class updated x the timing. The row observes, for EVERY class of the hierarchy as the receiver `R`, every access
path: `R.m`, `getattr(R, 'm')`, `R().m`, `getattr(R(), 'm')`, `callable(getattr(R, 'm'))`, `hasattr(R, 'm')`; and the
update's own outcome. A callable result is called with one argument (an unrelated instance), so a function read
through the class gets its `self` and a bound method one extra argument; the observation is what ran, bound to what,
or the exception's type.

Hierarchies (`X` is the class that overrides `A`'s `m`):
- `dia`: `A`; `B(A)`; `X(A)`; `D(B, X)`; `E(D)` (the round-10 review's diamond: `D`'s static chain is `B`'s);
- `deep`: `A`; `B(A)`; `C(B)`; `X(A)`; `Y(X)`; `D(C, Y)`; `E(D)` (a deeper diamond: two levels on each side);
- `lin`: `A`; `B(A)`; `X(B)`; `D(X)`; `E(D)` (single inheritance: the static chain IS the MRO).
`A` defines a function or a classmethod; `X` a classmethod, staticmethod, function, property (a data descriptor) or a
plain value. Updates: `T.m = 42`, `T.m = _new` (a function), `setattr(T, 'm', 42)`, `del T.m`; `T` each class of
the hierarchy but the leaf. Timing: every lookup made BEFORE the update and used after it; made DURING another
attribute read (a property getter updates, then looks up); made AFTER the update.

The `cv621w__` rows are the round-10 review's 16 variants (classmethod / staticmethod x assignment / `setattr` x
direct / deeper subclass x after / during another getter), verbatim in shape.

Every row is executed here first: a program that fails in CPython is a generator bug. Rows that differ from CPython
for a reason outside this surface are pinned with `_xfail` from `generators/class_view_621.pins.json`.
"""
import json
import pathlib
import sys

A_KINDS = {
    "function": "    def m(self, *a):\n        return ('A', 'self:' + type(self).__name__, len(a))\n",
    "classmethod": "    @classmethod\n    def m(cls, *a):\n        return ('A', 'cls:' + cls.__name__, len(a))\n",
}
X_KINDS = {
    "classmethod": "    @classmethod\n    def m(cls, *a):\n        return ('X', 'cls:' + cls.__name__, len(a))\n",
    "staticmethod": "    @staticmethod\n    def m(*a):\n        return ('X', 'static', len(a))\n",
    "function": "    def m(self, *a):\n        return ('X', 'self:' + type(self).__name__, len(a))\n",
    "property": "    @property\n    def m(self):\n        return ('X', 'prop:' + type(self).__name__)\n",
    "value": "    m = ('X', 'value')\n",
}
HIERARCHIES = {
    "dia": ("class B(A):\n    pass\nclass X(A):\n{X}class D(B, X):\n    pass\nclass E(D):\n    pass\n",
            ("A", "B", "X", "D", "E")),
    "deep": ("class B(A):\n    pass\nclass C(B):\n    pass\nclass X(A):\n{X}class Y(X):\n    pass\n"
             "class D(C, Y):\n    pass\nclass E(D):\n    pass\n", ("A", "B", "C", "X", "Y", "D", "E")),
    "lin": ("class B(A):\n    pass\nclass X(B):\n{X}class D(X):\n    pass\nclass E(D):\n    pass\n",
            ("A", "B", "X", "D", "E")),
}
UPDATES = {
    "assign_val": "{T}.m = 42",
    "assign_fn": "{T}.m = _new",
    "setattr": "setattr({T}, 'm', 42)",
    "del": "del {T}.m",
}
ACCESS = {
    "cls": "lambda: {R}.m",
    "getattr": "lambda: getattr({R}, 'm')",
    "inst": "lambda: {R}().m",
    "igetattr": "lambda: getattr({R}(), 'm')",
    "callable": "lambda: callable(getattr({R}, 'm'))",
    "hasattr": "lambda: hasattr({R}, 'm')",
}
TIMINGS = ("before", "during", "after")

PRELUDE = """\
def _show(v):
    if isinstance(v, type):
        return 'cls:' + v.__name__
    if isinstance(v, (tuple, list)):
        return [_show(x) for x in v]
    if v is None or isinstance(v, (bool, int, str)):
        return repr(v)
    return 'obj:' + type(v).__name__
def _new(*a):
    return ('new', [_show(x) for x in a])
class _Z:
    pass
_z = _Z()
def _val(v):
    if isinstance(v, property):
        return ['property']
    if callable(v) and not isinstance(v, type):
        try:
            return ['call', _show(v(_z))]
        except BaseException as e:
            return ['call-raise', type(e).__name__]
    return ['val', _show(v)]
def _hold(get):
    try:
        v = get()
    except BaseException as e:
        n = type(e).__name__
        return lambda: ['raise', n]
    return lambda: _val(v)
def _obs(f):
    try:
        f()
    except BaseException as e:
        return ['raise', type(e).__name__]
    return ['ok']
"""


def program(hier, akind, xkind, update, target, timing):
    body, classes = HIERARCHIES[hier]
    s = PRELUDE + "class A:\n" + A_KINDS[akind] + body.format(X=X_KINDS[xkind])
    s += f"def _upd():\n    {UPDATES[update].format(T=target)}\n"
    gets = ", ".join(ACCESS[a].format(R=r) for r in classes for a in ACCESS)
    s += f"_G = [{gets}]\n"
    if timing == "before":
        s += "_H = [_hold(g) for g in _G]\n_u = _obs(_upd)\n"
        return s, "[_u, [h() for h in _H]]"
    if timing == "during":
        s += ("class _Probe:\n    @property\n    def p(self):\n        u = _obs(_upd)\n"
              "        return [u, [_hold(g)() for g in _G]]\n")
        return s, "_Probe().p"
    s += "_u = _obs(_upd)\n"
    return s, "[_u, [_hold(g)() for g in _G]]"


def matrix_rows():
    for hier, (_body, classes) in HIERARCHIES.items():
        for akind in A_KINDS:
            for xkind in X_KINDS:
                for update in UPDATES:
                    for target in classes[:-1]:
                        for timing in TIMINGS:
                            src, expr = program(hier, akind, xkind, update, target, timing)
                            yield {"id": f"cv621__{hier}__{akind}__{xkind}__{update}__{target}__{timing}",
                                   "_setup": src, "expr": expr}


# the round-10 review's variants: `A.m` a function, `X(A)` a classmethod / staticmethod returning 7, `D(B, X)`, `E(D)`;
# `A.m = 42` by assignment or `setattr`; then (after, or inside another getter) `callable(getattr(R, 'm'))`, `R.m()`,
# `getattr(R, 'm')()`
W_KINDS = {"classmethod": "    @classmethod\n    def m(cls):\n        return 7\n",
           "staticmethod": "    @staticmethod\n    def m():\n        return 7\n"}
W_UPD = {"assign": "A.m = 42", "setattr": "setattr(A, 'm', 42)"}


def witness_rows():
    for k, kb in W_KINDS.items():
        for u, ub in W_UPD.items():
            for r in ("D", "E"):
                for t in ("after", "during"):
                    s = ("class A:\n    def m(self):\n        return 7\nclass B(A):\n    pass\nclass X(A):\n" + kb
                         + "class D(B, X):\n    pass\nclass E(D):\n    pass\n")
                    obs = f"(callable(getattr({r}, 'm')), {r}.m(), getattr({r}, 'm')())"
                    if t == "after":
                        s += ub + "\n"
                        expr = obs
                    else:
                        s += f"class P:\n    @property\n    def p(self):\n        {ub}\n        return {obs}\n"
                        expr = "P().p"
                    yield {"id": f"cv621w__{k}__{u}__{r}__{t}", "_setup": s, "expr": expr}


def rows():
    yield from witness_rows()
    yield from matrix_rows()


def main():
    here = pathlib.Path(__file__).resolve().parent
    pins_path = here / "generators" / "class_view_621.pins.json"
    pins = json.loads(pins_path.read_text(encoding="utf-8")) if pins_path.exists() else {"reasons": {}, "rows": {}}
    reasons = pins["reasons"]
    out = []
    for row in rows():
        ns = {"__name__": "__main__"}
        try:
            exec(row["_setup"], ns)  # a CPython error here is a generator bug
            eval(row["expr"], ns)
        except BaseException as e:
            raise AssertionError(f"{row['id']}: {e!r}") from e
        r = pins["rows"].get(row["id"])
        if r is not None:
            row["_xfail"] = reasons[r]
        out.append(row)
    ids = [r["id"] for r in out]
    assert len(set(ids)) == len(ids)
    stale = set(pins["rows"]) - set(ids)
    assert not stale, f"pins name rows the generator does not make: {sorted(stale)[:5]}"
    dest = here / "corpus.d" / "class_view_621.json"
    dest.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    xfails = [r["id"] for r in out if "_xfail" in r]
    manifest_path = dest.with_name("MANIFEST.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["corpora"][dest.name] = {"rows": len(out), "skips": [], "xfails": xfails}
    manifest_path.write_text(json.dumps(manifest, indent=1, ensure_ascii=False) + "\n", encoding="utf-8",
                             newline="\n")
    print(f"{len(out)} rows, {len(xfails)} xfail -> {dest} (python {sys.version.split()[0]})")


if __name__ == "__main__":
    main()
