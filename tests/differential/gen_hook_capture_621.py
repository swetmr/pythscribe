"""Generated differential rows: the `__getattr__` hook object is captured ONCE, before the data descriptor runs, and
CPython's binding rule is applied to THAT object, whatever the getter does to the class meanwhile.

    python3.14 tests/differential/gen_hook_capture_621.py

writes `corpus.d/hook_capture_621.json` and its entry in `corpus.d/MANIFEST.json`.

CPython: `Objects/typeobject.c:_Py_slot_tp_getattr_hook` takes `getattr = _PyType_LookupRef(type(self),
"__getattr__")` (a strong reference to the entry the MRO yields) BEFORE `_PyObject_GenericGetAttrWithDict(self, name,
NULL, 1)` runs the property, and on a suppressed AttributeError calls `call_attribute(self, getattr, name)`: the
held object's `tp_descr_get` (`funcobject.c:func_descr_get` binds the instance, `cm_descr_get` binds `type(self)` to
the function the classmethod wrapped, `sm_descr_get` gives its function, `descrobject.c:property_descr_get` runs the
getter; a callable instance without `__get__` is called as it is), then the call with the name. A class with no hook
at the time of the read keeps `PyObject_GenericGetAttr`: a hook the getter installs is not consulted by that read.

Axes: the hook kind (a function, a classmethod, a staticmethod, a class-body lambda, a callable instance, a
`property()` hook, a descriptor object) x where the hook is defined (the class, a base) x what the getter does to the
hook (nothing, deletes it, replaces it, installs one where there was none) x where it does it (the class, the base)
x the payload of the AttributeError the getter raises (none, one argument, an AttributeError subclass) x the
operation (`o.x`, `getattr(o, "x")`, `getattr(o, "x", d)`, `hasattr(o, "x")`); and, for the one-argument payload,
the receiver's class namespace (`hc621c__` rows: the class also defines an attribute named `constructor`, the JS
interop name a class prototype carries, so a binding that reads the receiver's type through it is visible).
Observed: the value with `is`
identity (the original hook's sentinel, the replacement's, the default), the binding the hook saw (the class it
was bound to, the receiver's type, the call form), or the exception's type, `args` and whether it is the very
object raised.

Every row is executed here first: a program that fails in CPython is a generator bug. Rows that differ for a
reason outside this surface are pinned with `_xfail` from `generators/hook_capture_621.pins.json`.
"""
import json
import pathlib
import sys

# kind -> (class-body text of the hook, prelude text). Each hook answers (ORIG, <binding seen>, name).
KINDS = {
    "function": ("    def __getattr__(self, name):\n        return (ORIG, 'self:' + type(self).__name__, name)\n", ""),
    "classmethod": ("    @classmethod\n    def __getattr__(cls, name):\n        return (ORIG, 'cls:' + cls.__name__, name)\n",
                    ""),
    "staticmethod": ("    @staticmethod\n    def __getattr__(name):\n        return (ORIG, 'static', name)\n", ""),
    "lambda": ("    __getattr__ = lambda self, name: (ORIG, 'self:' + type(self).__name__, name)\n", ""),
    "callable": ("    __getattr__ = _Callable()\n",
                 "class _Callable:\n    def __call__(self, name):\n        return (ORIG, 'call', name)\n"),
    "property": ("    def _hg(self):\n        return lambda name: (ORIG, 'prop:' + type(self).__name__, name)\n"
                 "    __getattr__ = property(_hg)\n", ""),
    "descriptor": ("    __getattr__ = _Desc()\n",
                   "class _Desc:\n    def __get__(self, obj, typ=None):\n"
                   "        return lambda name: (ORIG, 'desc:' + type(obj).__name__, name)\n"),
}
MUTATIONS = ("none", "delete", "replace", "install")
WHERE = ("cls", "base")         # where the hook is defined
TARGET = ("cls", "base")        # what the getter mutates
PAYLOADS = {
    "noarg": "AttributeError()",
    "arg": "AttributeError('m')",
    "sub": "AE('s')",
}
OPS = {
    "dot": "_obs(lambda: o.x)",
    "getattr": "_obs(lambda: getattr(o, 'x'))",
    "getattr_dflt": "_obs(lambda: getattr(o, 'x', DFLT))",
    "hasattr": "_obs(lambda: hasattr(o, 'x'))",
}

PRELUDE = (
    "ORIG = object()\n"
    "NEW = object()\n"
    "DFLT = object()\n"
    "class AE(AttributeError):\n    pass\n"
    "_last = [None]\n"
    "def _show(v):\n"
    "    if v is ORIG:\n        return 'ORIG'\n"
    "    if v is NEW:\n        return 'NEW'\n"
    "    if v is DFLT:\n        return 'DFLT'\n"
    "    if isinstance(v, tuple):\n        return [_show(x) for x in v]\n"
    "    if v is None or isinstance(v, (bool, int, str)):\n        return repr(v)\n"
    "    return 'obj:' + type(v).__name__\n"
    "def _obs(f):\n"
    "    _last[0] = None\n"
    "    try:\n"
    "        v = f()\n"
    "    except BaseException as e:\n"
    "        return ['raise', type(e).__name__, repr(e.args), e is _last[0]]\n"
    "    return ['ok', _show(v)]\n"
    "def _new_hook(self, name):\n"
    "    return (NEW, 'new', name)\n"
)


def program(kind, where, mut, target, payload, ns="plain"):
    body, pre = KINDS[kind]
    hook_on_cls = where == "cls" and mut != "install"
    hook_on_base = where == "base" and mut != "install"
    out = PRELUDE + pre
    out += "class B:\n" + (body if hook_on_base else "    pass\n")
    out += "class P(B):\n" + ("    constructor = 1\n" if ns == "ctor" else "") + (body if hook_on_cls else "")
    tgt = "P" if target == "cls" else "B"
    act = {
        "none": "",
        "delete": f"        del {tgt}.__getattr__\n",
        "replace": f"        {tgt}.__getattr__ = _new_hook\n",
        "install": f"        {tgt}.__getattr__ = _new_hook\n",
    }[mut]
    out += ("    @property\n    def x(self):\n" + act
            + f"        e = {PAYLOADS[payload]}\n        _last[0] = e\n        raise e\n")
    out += "o = P()\n"
    return out


def rows():
    for kind in KINDS:
        for where in WHERE:
            for mut in MUTATIONS:
                for target in TARGET:
                    if mut == "none" and target == "base":
                        continue  # (nothing is mutated: one target is enough)
                    for payload in PAYLOADS:
                        setup = program(kind, where, mut, target, payload)
                        for op, expr in OPS.items():
                            rid = f"hc621__{kind}__{where}__{mut}__{target}__{payload}__{op}"
                            yield {"id": rid, "_setup": setup, "expr": expr}
    # the receiver's class namespace holds `constructor` (one payload: the axis is the binding, not the error)
    for kind in KINDS:
        for where in WHERE:
            for mut in MUTATIONS:
                for target in TARGET:
                    if mut == "none" and target == "base":
                        continue
                    setup = program(kind, where, mut, target, "arg", "ctor")
                    for op, expr in OPS.items():
                        yield {"id": f"hc621c__{kind}__{where}__{mut}__{target}__arg__{op}", "_setup": setup,
                               "expr": expr}


def main():
    here = pathlib.Path(__file__).parent
    pins_path = here / "generators" / "hook_capture_621.pins.json"
    pins = json.loads(pins_path.read_text(encoding="utf-8")) if pins_path.exists() else {"reasons": {}, "rows": {}}
    reasons = pins["reasons"]
    out = []
    for row in rows():
        ns = {"__name__": "__main__"}
        try:
            exec(row["_setup"], ns)  # a CPython error here is a generator bug
            got = eval(row["expr"], ns)
        except BaseException as e:  # (a `del` of a name the target class does not hold raises in the getter)
            raise AssertionError(f"{row['id']}: {e!r}") from e
        assert isinstance(got, list) and got[0] in ("ok", "raise"), row["id"]
        assert "obj:" not in repr(got), (row["id"], got)
        r = pins["rows"].get(row["id"])
        if r is not None:
            row["_xfail"] = reasons[r]
        out.append(row)
    ids = [r["id"] for r in out]
    assert len(set(ids)) == len(ids)
    stale = set(pins["rows"]) - set(ids)
    assert not stale, f"pins name rows the generator does not make: {sorted(stale)[:5]}"
    dest = here / "corpus.d" / "hook_capture_621.json"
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
