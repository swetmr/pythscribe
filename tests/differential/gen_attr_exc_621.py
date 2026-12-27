"""Generated differential rows: an exception raised while an attribute is looked up reaches the caller unchanged.

    python3.14 tests/differential/gen_attr_exc_621.py

writes `corpus.d/attr_exc_621.json` and its entry in `corpus.d/MANIFEST.json`.

CPython decides which operations turn a raised AttributeError into their own result:

* `Python/bltinmodule.c:builtin_getattr`: with a default, `PyObject_GetOptionalAttr` (`Objects/object.c`) clears an
  AttributeError (or a subclass: `PyErr_ExceptionMatches`) and the default is returned; without one,
  `PyObject_GetAttr`, and whatever the lookup raised propagates, the same object;
* `Python/bltinmodule.c:builtin_hasattr`: `PyObject_GetOptionalAttr`, so an AttributeError is False;
* `Objects/typeobject.c:slot_tp_getattr_hook`: an AttributeError raised by `__getattribute__` (the generic lookup,
  so a property getter or a descriptor's `__get__` too) is cleared and `__getattr__` is called;
* every other path (`o.n`, `self.n`, `str.format`'s `{0.n}`: `Objects/stringlib/unicode_format.h:getattr` ->
  `PyObject_GetAttr`) propagates the original exception; any exception other than an AttributeError propagates from
  every operation.

Axes: the receiver (an instance of a plain class, of an exception class) x the name (each host-colliding name, an
ordinary one and a class-private one) x the descriptor kind that raises (a `@property`, a
`property()` of a class-body function, `__getattr__`, `__getattribute__`, a non-data and a data descriptor's
`__get__`, a property beside a `__getattr__` that answers) x the payload (no argument, one, a number, several, an
AttributeError subclass, a KeyError) x the operation; plus a missing name read through a class object, a subclass
object, builtin types and a builtin exception class, by every operation. Observed: the value, or the exception's type, `args`, `str()`
and whether it is the very object raised (`is`).

Every row is executed here first: a program that fails in CPython is a generator bug. Rows that differ for a
reason outside this surface are pinned with `_xfail` from `generators/attr_exc_621.pins.json`.
"""
import json
import pathlib
import sys

NAMES = [("ctor", "constructor"), ("proto", "__proto__"), ("tostr", "toString"), ("valof", "valueOf"),
         ("hasown", "hasOwnProperty"), ("plain", "x"), ("priv", "__v")]

# the class statement's base: a plain class, and an exception class (whose instances the runtime keeps on a host
# error prototype chain)
RECEIVERS = [("obj", ""), ("exc", "Exception")]

PAYLOADS = [
    ("none", "AttributeError()"),
    ("one", "AttributeError('sentinel')"),
    ("num", "AttributeError(42)"),
    ("many", "AttributeError('a', 2, None)"),
    ("sub", "AE('sub')"),
    ("other", "KeyError('k')"),
]

KINDS = [
    ("prop", "    @property\n    def {n}(self):\n        return _raise()\n"),
    ("propcall", "    def _g(self):\n        return _raise()\n    {n} = property(_g)\n"),
    ("getattr", "    def __getattr__(self, name):\n        return _raise()\n"),
    ("getattribute", "    def __getattribute__(self, name):\n        return _raise()\n"),
    ("descr", "    {n} = D()\n"),
    ("ddescr", "    {n} = DD()\n"),
    ("propga", "    @property\n    def {n}(self):\n        return _raise()\n"
               "    def __getattr__(self, name):\n        return 'fallback:' + name\n"),
]

OPS = [
    ("dot", "o.{n}"),
    ("getattr", "getattr(o, '{n}')"),
    ("getattr_dflt", "getattr(o, '{n}', 'dflt')"),
    ("hasattr", "hasattr(o, '{n}')"),
    ("self", "o.read()"),
    ("format", "'{{0.{n}}}'.format(o)"),
]

PRELUDE = (
    "class AE(AttributeError):\n"
    "    pass\n"
    "_last = [None]\n"
    "def _raise():\n"
    "    e = {payload}\n"
    "    _last[0] = e\n"
    "    raise e\n"
    "def _show(v):\n"
    "    if v is None or isinstance(v, (bool, int, str)):\n"
    "        return repr(v)\n"
    "    return 'obj:' + type(v).__name__\n"
    "def _obs(f):\n"
    "    _last[0] = None\n"
    "    try:\n"
    "        v = f()\n"
    "    except BaseException as e:\n"
    "        return ['raise', type(e).__name__, repr(e.args), str(e), e is _last[0]]\n"
    "    return ['ok', _show(v)]\n"
)


# (a descriptor class is defined only in its own kind's program: the others must not depend on it compiling)
DESCRIPTORS = {
    "descr": "class D:\n    def __get__(self, obj, typ=None):\n        return _raise()\n",
    "ddescr": ("class DD:\n    def __get__(self, obj, typ=None):\n        return _raise()\n"
               "    def __set__(self, obj, v):\n        pass\n"),
}


def rows():
    for rid, base in RECEIVERS:
        for nid, n in NAMES:
            # (a class-private name is mangled inside the class body only; every other operation spells it mangled)
            outside = "_P" + n if n.startswith("__") and not n.endswith("__") else n
            for kid, body in KINDS:
                for pid, payload in PAYLOADS:
                    setup = PRELUDE.format(payload=payload) + DESCRIPTORS.get(kid, "") + (
                        f"class P({base}):\n"
                        + body.format(n=n) +
                        "    def read(self):\n"
                        f"        return self.{n}\n"
                        "o = P()\n"
                    )
                    for oid, op in OPS:
                        yield {"id": f"ax621__{rid}__{nid}__{kid}__{pid}__{oid}", "_setup": setup,
                               "expr": f"_obs(lambda: {op.format(n=outside)})"}


# the type-object receivers: a missing name read through a class object or a builtin type, by every operation
TYPE_RECEIVERS = [("cls", "P"), ("sub", "Q"), ("int", "int"), ("str", "str"), ("exccls", "ValueError")]
TYPE_OPS = [("dot", "{r}.nope"), ("getattr", "getattr({r}, 'nope')"), ("getattr_dflt", "getattr({r}, 'nope', 'dflt')"),
            ("hasattr", "hasattr({r}, 'nope')"), ("format", "'{{0.nope}}'.format({r})")]


def type_rows():
    setup = PRELUDE.format(payload="AttributeError()") + "class P:\n    pass\nclass Q(P):\n    pass\n"
    for rid, r in TYPE_RECEIVERS:
        for oid, op in TYPE_OPS:
            yield {"id": f"ax621__type__{rid}__missing__none__{oid}", "_setup": setup,
                   "expr": f"_obs(lambda: {op.format(r=r)})"}


def main():
    here = pathlib.Path(__file__).parent
    pins = json.loads((here / "generators" / "attr_exc_621.pins.json").read_text(encoding="utf-8"))
    reasons = pins["reasons"]
    out = []
    for row in list(rows()) + list(type_rows()):
        ns = {"__name__": "__main__"}
        exec(row["_setup"], ns)  # a CPython error here is a generator bug
        got = eval(row["expr"], ns)
        assert isinstance(got, list) and got[0] in ("ok", "raise"), row["id"]
        r = pins["rows"].get(row["id"])
        if r is not None:
            row["_xfail"] = reasons[r]
        out.append(row)
    ids = [r["id"] for r in out]
    assert len(set(ids)) == len(ids)
    stale = set(pins["rows"]) - set(ids)
    assert not stale, f"pins name rows the generator does not make: {sorted(stale)[:5]}"
    dest = here / "corpus.d" / "attr_exc_621.json"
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
