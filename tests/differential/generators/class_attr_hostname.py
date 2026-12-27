"""Class attributes spelled like a member that a JavaScript class constructor owns or inherits.

A compiled Python class is a JS class constructor. Its own `name`, `length` and `prototype`, the `arguments` /
`caller` accessors and the methods of `Function.prototype` / `Object.prototype` are host members, never Python
attributes. A Python class attribute of the same spelling is ordinary Python (`class C: name = "x"`), and every
store and read of it must give CPython's answer while the class keeps its own name.

The names are the string keys an introspection of a compiled class constructor finds on its own object and on its
prototype chain (`class_attr_hostname_names.mjs` prints them; `NAMES` must equal its output, checked by
`check_names()`), minus the names CPython's `type` itself defines (`__name__`, `__qualname__`, `__mro__`,
`__bases__`). Axes: every name x every way a class attribute is stored x every way it is read, plus the class's own
name and the messages that name the class. Each scenario is ONE group (a class-creation failure fails its group).
"""
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import diffkit  # noqa: E402

NAMES = (
    "length", "name", "prototype",
    "arguments", "caller", "constructor", "apply", "bind", "call", "toString",
    "__defineGetter__", "__defineSetter__", "hasOwnProperty", "__lookupGetter__", "__lookupSetter__",
    "isPrototypeOf", "propertyIsEnumerable", "valueOf", "__proto__", "toLocaleString",
)
TYPE_NAMES = ("__name__", "__qualname__", "__mro__", "__bases__")
# the CONTROL: an ordinary attribute name no JS function has. A row that differs for it too does not depend on the
# name (a pre-existing difference of the read itself).
CONTROL = "zz_plain"


def check_names(runtime_index: str) -> None:
    """`NAMES` is exactly the introspected set (string keys of a compiled class constructor's own object and of its
    prototype chain, less `TYPE_NAMES`)."""
    out = subprocess.run(["node", str(HERE / "class_attr_hostname_names.mjs"), runtime_index],
                         capture_output=True, text=True, check=True).stdout
    found = set(json.loads(out)) - set(TYPE_NAMES)
    if found != set(NAMES):
        raise diffkit.DiffkitError(f"NAMES drifted: missing {sorted(found - set(NAMES))}, "
                                   f"extra {sorted(set(NAMES) - found)}")


def _own_name_reads(c: str) -> list[tuple[str, str]]:
    """The class's own name stays right (`c` is the class expression; its `__name__` is `C`)."""
    return [
        ("dunder_name", f"{c}.__name__"),
        ("qualname", f"{c}.__qualname__"),
        ("repr_cls", f"repr({c})"),
        ("repr_inst", f"repr({c}()).split(' at ')[0]"),
        ("type_name", f"type({c}()).__name__"),
        ("missing_attr", f"{c}.zz_missing"),
        ("missing_inst_attr", f"{c}().zz_missing"),
        ("arity", f"{c}(1, 2, 3)"),
    ]


def _value_reads(c: str, n: str, expect_inst: bool = True) -> list[tuple[str, str]]:
    rows = [
        ("cls", f"{c}.{n}"),
        ("getattr", f"getattr({c}, {n!r})"),
        ("getattr_dflt", f"getattr({c}, {n!r}, 'dflt')"),
        ("hasattr", f"hasattr({c}, {n!r})"),
        ("in_vars", f"{n!r} in vars({c})"),
        ("sub", f"S.{n}"),
        ("sub_getattr", f"getattr(S, {n!r})"),
    ]
    if expect_inst:
        rows += [
            ("inst", f"{c}().{n}"),
            ("type_of_inst", f"type({c}()).{n}"),
            ("inst_getattr", f"getattr({c}(), {n!r})"),
            ("inst_hasattr", f"hasattr({c}(), {n!r})"),
            ("sub_inst", f"S().{n}"),
        ]
    return rows


def _scenarios(n: str):
    """(scenario id, setup, class expression, reads)."""
    cls = "C"
    plain = _value_reads(cls, n) + _own_name_reads(cls)
    yield "body", f"class C:\n    {n} = 'v'\n\n\nclass S(C):\n    pass\n", cls, plain
    yield "annotated", f"class C:\n    {n}: str = 'v'\n\n\nclass S(C):\n    pass\n", cls, plain
    yield "after", f"class C:\n    pass\n\n\nC.{n} = 'v'\n\n\nclass S(C):\n    pass\n", cls, plain
    yield "after_rebind", (f"class C:\n    {n} = 'v'\n\n\nC.{n} = 'w'\n\n\nclass S(C):\n    pass\n"), cls, plain
    yield "setattr", f"class C:\n    pass\n\n\nsetattr(C, {n!r}, 'v')\n\n\nclass S(C):\n    pass\n", cls, plain
    yield "base", (f"class B:\n    {n} = 'v'\n\n\nclass C(B):\n    pass\n\n\nclass S(C):\n    pass\n"), cls, plain
    yield "redefined", (f"class B:\n    {n} = 'b'\n\n\nclass C(B):\n    {n} = 'v'\n\n\n"
                        f"class S(C):\n    pass\n"), cls, plain + [("base_value", f"B.{n}")]
    yield "nested", (f"class O:\n    class C:\n        {n} = 'v'\n\n\nclass S(O.C):\n    pass\n"), "O.C", \
        _value_reads("O.C", n) + _own_name_reads("O.C")
    yield "instance_shadow", (f"class C:\n    {n} = 'v'\n\n    def __init__(self):\n        self.{n} = 'i'\n\n\n"
                              f"class S(C):\n    pass\n"), cls, \
        [("inst", f"C().{n}"), ("cls", f"C.{n}"), ("inst_vars", f"vars(C()).get({n!r})"),
         ("sub_inst", f"S().{n}"), ("sub", f"S.{n}")] + _own_name_reads(cls)[:5]
    yield "deleted", (f"class C:\n    {n} = 'v'\n\n\ndel C.{n}\n\n\nclass S(C):\n    pass\n"), cls, \
        [("cls", f"C.{n}"), ("hasattr", f"hasattr(C, {n!r})"), ("in_vars", f"{n!r} in vars(C)"),
         ("inst", f"C().{n}"), ("getattr_dflt", f"getattr(C, {n!r}, 'dflt')")] + _own_name_reads(cls)
    yield "method", (f"class C:\n    def {n}(self):\n        return 'm'\n\n\nclass S(C):\n    pass\n"), cls, \
        [("call_inst", f"C().{n}()"), ("callable", f"callable(C.{n})"), ("fname", f"C.{n}.__name__"),
         ("fqualname", f"C.{n}.__qualname__"), ("unbound", f"C.{n}(C())"), ("sub_call", f"S().{n}()"),
         ("hasattr", f"hasattr(C, {n!r})"), ("in_vars", f"{n!r} in vars(C)")] + _own_name_reads(cls)
    yield "property", (f"class C:\n    @property\n    def {n}(self):\n        return 'p'\n\n\n"
                       f"class S(C):\n    pass\n"), cls, \
        [("inst", f"C().{n}"), ("kind", f"type(C.{n}).__name__"), ("sub_inst", f"S().{n}"),
         ("hasattr", f"hasattr(C, {n!r})"), ("in_vars", f"{n!r} in vars(C)")] + _own_name_reads(cls)
    yield "classmethod", (f"class C:\n    @classmethod\n    def {n}(cls):\n        return cls.__name__\n\n\n"
                          f"class S(C):\n    pass\n"), cls, \
        [("call_cls", f"C.{n}()"), ("call_inst", f"C().{n}()"), ("sub_call", f"S.{n}()"),
         ("hasattr", f"hasattr(C, {n!r})"), ("in_vars", f"{n!r} in vars(C)")] + _own_name_reads(cls)
    yield "staticmethod", (f"class C:\n    @staticmethod\n    def {n}():\n        return 's'\n\n\n"
                           f"class S(C):\n    pass\n"), cls, \
        [("call_cls", f"C.{n}()"), ("call_inst", f"C().{n}()"), ("sub_call", f"S.{n}()"),
         ("hasattr", f"hasattr(C, {n!r})"), ("in_vars", f"{n!r} in vars(C)")] + _own_name_reads(cls)
    yield "dataclass", (f"from dataclasses import dataclass\n\n\n@dataclass\nclass C:\n    {n}: str = 'd'\n\n\n"
                        f"class S(C):\n    pass\n"), cls, \
        [("inst", f"C().{n}"), ("inst_kw", f"C(**{{{n!r}: 'k'}}).{n}"), ("repr_dc", "repr(C())"),
         ("cls", f"C.{n}"), ("sub_inst", f"S().{n}")] + _own_name_reads(cls)[:5]


# The declared refusals: a class-OBJECT entry named `prototype` (the JS class constructor's own `prototype` is not
# configurable) is refused at compile time with the key `CLASSNS:prototype`; `def constructor` in a class body is
# the compiler's existing refusal (the JS class `constructor` slot). The class named in the message is the one whose
# namespace would hold the entry.
_PROTO_REFUSED = {"body": "C", "annotated": "C", "after": "C", "after_rebind": "C", "setattr": "C", "base": "B",
                  "redefined": "B", "nested": "C", "instance_shadow": "C", "deleted": "C", "classmethod": "C",
                  "staticmethod": "C"}
_CTOR_REFUSED = ("method", "property", "classmethod", "staticmethod")
_CTOR_MESSAGE = ("error: `def constructor(self, ...)` collides with the JavaScript class `constructor` slot — the "
                 "emitted method would silently replace the class constructor and make the class un-instantiable. "
                 "Rename the method (Python's own constructor is `__init__`).")


def _refusal(n: str, sc: str) -> str | None:
    if n == "prototype" and sc in _PROTO_REFUSED:
        return (f"error: CLASSNS:prototype: a class attribute named 'prototype' (class '{_PROTO_REFUSED[sc]}') is "
                "not supported by pythscribe (the JavaScript class or its instances own a member of that name); rename it")
    if n == "constructor" and sc in _CTOR_REFUSED:
        return _CTOR_MESSAGE
    return None


def cases():
    for n in NAMES + (CONTROL,):
        for sc, setup, _c, reads in _scenarios(n):
            group = f"{n}.{sc}"
            msg = _refusal(n, sc)
            pins = None if msg is None else {
                lane: {"reason": "a declared compile-time refusal",
                       "obs": {"kind": "<refused>", "stage": stage, "message": msg}}
                for lane, stage in (("compile", "pyths compile"), ("run", "pyths run"))}
            for rid, expr in reads:
                yield diffkit.case(f"{n}/{sc}/{rid}", expr, setup=setup, lanes=("compile", "run"), group=group,
                                   pins=pins, label=f"{n} {sc}: {expr}")


if __name__ == "__main__":
    check_names(sys.argv[1] if len(sys.argv) > 1 else str(HERE.parents[2] / "runtime" / "src" / "index.js"))
    print(f"NAMES ok ({len(NAMES)}); {sum(1 for _ in cases())} cases")
