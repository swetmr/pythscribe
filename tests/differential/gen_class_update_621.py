"""Generated differential rows: a write or delete on a class's namespace reaches every later lookup through that class
AND every class derived from it, while a value a lookup already produced keeps the object it captured.

    python3.14 tests/differential/gen_class_update_621.py

writes `corpus.d/class_update_621.json` and its entry in `corpus.d/MANIFEST.json`.

CPython: `Objects/typeobject.c:type_setattro` stores into (or deletes from) the type's dict and calls
`type_modified` (`PyType_Modified`), which invalidates the method cache of the type and, through `tp_subclasses`,
of every subclass; the next `_PyType_LookupRef` of any of them walks the current MRO (`find_name_in_mro`). A bound
method or a classmethod binding already produced (`funcobject.c:cm_descr_get`, `func_descr_get`) holds the function
it was made from.

Axes: what the defining class `C` held (a classmethod, a function, a staticmethod) x the update (`C.m = f`,
`setattr(C, "m", f)`, `C.m = classmethod(f)`, `C.m = staticmethod(f)`, `C.m = 5` (a value whose call raises),
`del C.m`, `delattr(C, "m")`) x the class it is applied to (the defining class `C`, the inheriting class `D(C)`) x
the receiver's class (`C`, `D(C)`, the deeper `E(D)`, the second-base `F(X, C)`) x the access (`r().m()` on an
instance, `r.m()` on the class, `getattr(r(), "m")()`, `hasattr(r(), "m")`) x the timing (the lookup made BEFORE the
update and called after it; a lookup made DURING another lookup, by a property getter that updates and then looks
up; a fresh lookup AFTER the update). Observed: the value (which function ran and what it was bound to), or the
exception's type and `args`.

The `cu621s__` rows add the class SHAPE axis: the defining class an exception subclass or a dataclass, the
attribute a plain class value, through the same updates, receivers and accesses; the `cu621m__` rows store class
METADATA (`setattr(T, '__qualname__', v)`), which no instance reads; the `cu621o__` rows put a second definition of
`m` in the SECOND base (`C(X, B2)`), which a delete of `C.m` must expose; the `cu621d__` rows are a diamond whose
shared base `A` is updated while a sibling `C(A)` overrides `m`.

Every row is executed here first: a program that fails in CPython is a generator bug. Rows that differ from CPython
for a reason outside this surface are pinned with `_xfail` from `generators/class_update_621.pins.json`.
"""
import json
import pathlib
import sys

KINDS = {
    "classmethod": "    @classmethod\n    def m(cls, *a):\n        return ('old', 'cls:' + cls.__name__, len(a))\n",
    "function": "    def m(self, *a):\n        return ('old', 'self:' + type(self).__name__, len(a))\n",
    "staticmethod": "    @staticmethod\n    def m(*a):\n        return ('old', 'static', len(a))\n",
}
UPDATES = {
    "assign": "{T}.m = _new",
    "setattr": "setattr({T}, 'm', _new)",
    "assign_cm": "{T}.m = classmethod(_new)",
    "assign_sm": "{T}.m = staticmethod(_new)",
    "assign_val": "{T}.m = 5",
    "del": "del {T}.m",
    "delattr": "delattr({T}, 'm')",
}
TARGETS = ("C", "D")
RECEIVERS = ("C", "D", "E", "F")
ACCESS = {
    "inst": ("{R}()", "_call(lambda: {R}().m)"),
    "cls": ("{R}", "_call(lambda: {R}.m)"),
    "getattr": ("{R}()", "_call(lambda: getattr({R}(), 'm'))"),
    "hasattr": ("{R}()", "_obs(lambda: hasattr({R}(), 'm'))"),
}
TIMINGS = ("before", "during", "after")

PRELUDE = """\
def _show(v):
    if isinstance(v, type):
        return 'cls:' + v.__name__
    if isinstance(v, tuple):
        return [_show(x) for x in v]
    if v is None or isinstance(v, (bool, int, str)):
        return repr(v)
    return 'obj:' + type(v).__name__
def _new(*a):
    return ('new', [_show(x) for x in a])
def _obs(f):
    try:
        v = f()
    except BaseException as e:
        return ['raise', type(e).__name__, repr(e.args)]
    return ['ok', _show(v)]
def _call(get):
    try:
        f = get()
    except BaseException as e:
        return ['raise', type(e).__name__, repr(e.args)]
    return _obs(lambda: f())
class X:
    pass
"""


def setup(kind, update, target, recv, access, timing):
    upd = UPDATES[update].format(T=target)
    s = PRELUDE
    s += "class C:\n" + KINDS[kind]
    s += "class D(C):\n    pass\n"
    s += "class E(D):\n    pass\n"
    s += "class F(X, C):\n    pass\n"
    # the update's own outcome is observed too (`del D.m` on a class that only inherits `m` raises)
    s += f"def _upd():\n    {upd}\n"
    get = ACCESS[access][1].format(R=recv)
    if timing == "before":
        # the lookup is made first (a bound method / the class attribute), the update runs, then the held value runs
        if access == "hasattr":
            s += f"_b = {get}\n_u = _obs(_upd)\n"
            return s, "[_u, _b]"
        s += ("def _held(get):\n    try:\n        f = get()\n    except BaseException as e:\n"
              "        return lambda: ['raise', type(e).__name__, repr(e.args)]\n"
              "    return lambda: _obs(lambda: f())\n")
        held = get.replace("_call(lambda: ", "_held(lambda: ", 1)
        s += f"_h = {held}\n_u = _obs(_upd)\n"
        return s, "[_u, _h()]"
    if timing == "during":
        # a property getter updates the class, then makes a fresh lookup inside the outer attribute read
        s += ("class _Probe:\n    @property\n    def p(self):\n"
              f"        u = _obs(_upd)\n        return [u, {get}]\n")
        return s, "_Probe().p"
    s += "_u = _obs(_upd)\n"
    return s, f"[_u, {get}]"


# the class SHAPE axis (`cu621s__` rows): the defining class is an exception subclass or a dataclass (classes the
# runtime builds differently from a plain class), the attribute a plain class value; `setattr` must store exactly as
# the statement does, through every receiver
SHAPES = {
    "exc": ("class C(ValueError):\n    v = 'old'\n", ""),
    "dataclass": ("@dataclass\nclass C:\n    a: int = 0\n    v = 'old'\n", "from dataclasses import dataclass\n"),
}
SHAPE_UPDATES = {
    "assign": "{T}.v = 'new'",
    "setattr": "setattr({T}, 'v', 'new')",
    "del": "del {T}.v",
    "delattr": "delattr({T}, 'v')",
}
SHAPE_ACCESS = {
    "inst": "_obs(lambda: {R}().v)",
    "cls": "_obs(lambda: {R}.v)",
    "getattr": "_obs(lambda: getattr({R}(), 'v', 'dflt'))",
    "hasattr": "_obs(lambda: hasattr({R}(), 'v'))",
}


def shape_rows():
    for shape, (body, imp) in SHAPES.items():
        for update, u in SHAPE_UPDATES.items():
            for target in TARGETS:
                for recv in ("C", "D", "E"):
                    for access, a in SHAPE_ACCESS.items():
                        src = imp + PRELUDE + body + "class D(C):\n    pass\nclass E(D):\n    pass\n"
                        src += f"def _upd():\n    {u.format(T=target)}\n_u = _obs(_upd)\n"
                        yield {"id": f"cu621s__{shape}__{update}__{target}__{recv}__{access}", "_setup": src,
                               "expr": f"[_u, {a.format(R=recv)}]"}


# the class METADATA axis (`cu621m__` rows): `setattr(T, "__qualname__", v)` is a store into the type's own slot
# (typeobject.c `type_set_qualname`), never a class attribute an instance reads
META_ACCESS = {
    "inst": "_obs(lambda: {R}().__qualname__)",
    "cls": "_obs(lambda: {R}.__qualname__)",
    "hasattr": "_obs(lambda: hasattr({R}(), '__qualname__'))",
}


def meta_rows():
    for target in TARGETS:
        for recv in ("C", "D", "E"):
            for access, a in META_ACCESS.items():
                src = PRELUDE + "class C:\n    pass\nclass D(C):\n    pass\nclass E(D):\n    pass\n"
                src += f"def _upd():\n    setattr({target}, '__qualname__', 'Q')\n_u = _obs(_upd)\n"
                yield {"id": f"cu621m__qualname__{target}__{recv}__{access}", "_setup": src,
                       "expr": f"[_u, {a.format(R=recv)}]"}


# the SECOND-BASE winner axis (`cu621o__` rows): `C(X, B2)` defines `m` and so does its second base `B2`; once `C`'s
# entry is deleted, `find_name_in_mro` finds `B2.m` (the JS prototype chain follows the first base `X` only, so only a
# re-resolution of `C` itself exposes it)
OVERRIDE_ACCESS = {
    "inst": "_call(lambda: {R}().m)",
    "getattr": "_call(lambda: getattr({R}(), 'm'))",
    "hasattr": "_obs(lambda: hasattr({R}(), 'm'))",
    "cls": "_call(lambda: {R}.m)",
}
OVERRIDE_UPDATES = ("assign", "setattr", "del", "delattr")


def override_rows():
    for kind in KINDS:
        for update in OVERRIDE_UPDATES:
            for target in TARGETS:
                for recv in ("C", "D", "E"):
                    for access, a in OVERRIDE_ACCESS.items():
                        src = PRELUDE + ("class B2:\n    def m(self, *a):\n"
                                         "        return ('b2', 'self:' + type(self).__name__, len(a))\n")
                        src += "class C(X, B2):\n" + KINDS[kind] + "class D(C):\n    pass\nclass E(D):\n    pass\n"
                        src += f"def _upd():\n    {UPDATES[update].format(T=target)}\n_u = _obs(_upd)\n"
                        yield {"id": f"cu621o__{kind}__{update}__{target}__{recv}__{access}", "_setup": src,
                               "expr": f"[_u, {a.format(R=recv)}]"}


# the DIAMOND axis (`cu621d__` rows): `A` defines `m`, `B(A)` only inherits it (a flattened copy), `C(A)` overrides it,
# `D(B, C)`: the MRO D, B, C, A resolves `m` to `C`'s; an update of `A` must leave `D` with `C.m` (a base's COPY is no
# definition: `find_name_in_mro` reads each class's own dict)
DIAMOND_ACCESS = {
    "inst": "_call(lambda: {R}().m)",
    "getattr": "_call(lambda: getattr({R}(), 'm'))",
    "hasattr": "_obs(lambda: hasattr({R}(), 'm'))",
}


def diamond_rows():
    for kind in KINDS:
        for update in OVERRIDE_UPDATES:
            for recv in ("B", "C", "D"):
                for access, a in DIAMOND_ACCESS.items():
                    src = PRELUDE + "class A:\n" + KINDS[kind] + "class B(A):\n    pass\n"
                    src += ("class C(A):\n    def m(self, *a):\n        return ('c', 'self:' + type(self).__name__, len(a))\n"
                            "class D(B, C):\n    pass\n")
                    src += f"def _upd():\n    {UPDATES[update].format(T='A')}\n_u = _obs(_upd)\n"
                    yield {"id": f"cu621d__{kind}__{update}__A__{recv}__{access}", "_setup": src,
                           "expr": f"[_u, {a.format(R=recv)}]"}


def rows():
    yield from diamond_rows()
    yield from override_rows()
    yield from meta_rows()
    yield from shape_rows()
    for kind in KINDS:
        for update in UPDATES:
            for target in TARGETS:
                for recv in RECEIVERS:
                    for access in ACCESS:
                        for timing in TIMINGS:
                            src, expr = setup(kind, update, target, recv, access, timing)
                            rid = f"cu621__{kind}__{update}__{target}__{recv}__{access}__{timing}"
                            yield {"id": rid, "_setup": src, "expr": expr}


def main():
    here = pathlib.Path(__file__).resolve().parent
    pins_path = here / "generators" / "class_update_621.pins.json"
    pins = json.loads(pins_path.read_text(encoding="utf-8")) if pins_path.exists() else {"reasons": {}, "rows": {}}
    reasons = pins["reasons"]
    out = []
    for row in rows():
        ns = {"__name__": "__main__"}
        try:
            exec(row["_setup"], ns)  # a CPython error here is a generator bug
            got = eval(row["expr"], ns)
        except BaseException as e:
            raise AssertionError(f"{row['id']}: {e!r}") from e
        assert isinstance(got, list) and len(got) == 2, row["id"]
        r = pins["rows"].get(row["id"])
        if r is not None:
            row["_xfail"] = reasons[r]
        out.append(row)
    ids = [r["id"] for r in out]
    assert len(set(ids)) == len(ids)
    stale = set(pins["rows"]) - set(ids)
    assert not stale, f"pins name rows the generator does not make: {sorted(stale)[:5]}"
    dest = here / "corpus.d" / "class_update_621.json"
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
