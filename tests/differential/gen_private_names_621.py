"""Generate corpus.d/private_names_621.json: class-private name mangling (#621).

Inside a class body an identifier `__x` means `_Class__x` (the language reference, "Private name
mangling"). Every row is one program through the shipped compile path against the CPython oracle
(tests/differential/run.mjs). The case space is a full product:

    POSITIONS    every place an identifier can stand inside a class (attribute load / store /
                 delete / augmented assignment, class attributes, method definitions, locals,
                 global / nonlocal, parameters, lambdas, comprehensions, imports, `except ... as`,
                 `with ... as`, loop targets, walrus, match captures, nested functions and
                 classes, decorators, `__slots__`), plus the places that are NOT identifiers
                 (keyword names at a call, the string arguments of getattr / setattr / hasattr /
                 delattr, code outside the class);
  x CLASS_SHAPES a single class, a subclass that repeats the base's body, a nested class, a class
                 whose name has leading underscores, a class whose name is only underscores;
                 a class whose name is not ASCII; and class names whose NFKC normal form (the form
                 CPython's parser gives every identifier) differs from their spelling: a fullwidth
                 letter (`Ｋ` is `K`), U+FF3F FULLWIDTH LOW LINE making the name all underscores
                 (`_＿` is `__`: nothing is mangled) or giving it leading underscores (`_＿Lead` is
                 `__Lead`), and a decomposed letter (`e` + U+0301 is `é`);
  x NAME_SHAPES  `__x`, `__x_`, `__x__`, `_x`, `__`, and the non-ASCII `__éx` and `_éx` (a character of
                 more than one UTF-8 byte right after the underscores: every compile stage that indexes an
                 identifier must keep to character boundaries; `_éx` is never mangled); and spellings
                 whose normal form decides the rule: `__ｘ` (is `__x`), `_＿x` (is `__x`: private only
                 after normalisation) and `__x＿＿` (is `__x__`: never mangled).

Each row observes: the value each position produces; the exception type and message; the
instance's attribute names (`vars`, `dir`); the class's (`dir`); and `getattr` / `hasattr` by
string, on the instance and on the class, for the source spelling and for every mangled spelling a
class in the program could produce. A position marked `lean` keeps the value, exception and `vars`
observations only: its `dir` / `hasattr` view differs from CPython for an ordinary name too (a
property, a dataclass default or a slot seen from the class; a class attribute set through
`type(self)`), which is not what this corpus measures.

Not in the product, because the compiler refuses them for ANY name: an attribute as a `for` or
`with ... as` target, and `del`, an augmented assignment or `import` directly in a class body.

The `_x` column is the built-in baseline: `_x` is never mangled, so its rows show what each
position does for an ordinary name.

Run with the pinned oracle:  python3.14 tests/differential/gen_private_names_621.py
Every row is executed here first; a program that fails to run in CPython is a generator bug.
"""
import json
import pathlib
import sys
import unicodedata

HELPERS = (
    "def _show(v):\n"
    "    if v is None or isinstance(v, (bool, int, float, str, list, tuple, dict)):\n"
    "        return repr(v)\n"
    "    if callable(v):\n"
    "        return 'callable'\n"
    "    return 'obj:' + str(getattr(v, '__name__', '?'))\n"
    "def _probe(f):\n"
    "    try:\n"
    "        return _show(f())\n"
    "    except BaseException as e:\n"
    "        return type(e).__name__ + ': ' + str(e)\n"
    "def _names(it):\n"
    "    return sorted(k for k in it if ('x' in k and k != '__reduce_ex__') or k == '__')\n"
    "def _kw(f, name):\n"
    "    try:\n"
    "        return f(**{name: 6})\n"
    "    except TypeError:\n"
    "        return 'TypeError'\n"
    "class Plain:\n"
    "    pass\n"
    "class CM:\n"
    "    def __enter__(self):\n"
    "        return 7\n"
    "    def __exit__(self, *a):\n"
    "        return False\n"
)

NAME_SHAPES = [("x2", "__x"), ("x2t1", "__x_"), ("dunder", "__x__"), ("x1", "_x"), ("bare", "__"),
               ("ux2", "__éx"), ("ux1", "_éx"),
               ("fwx2", "__\uff58"), ("fwund", "_\uff3fx"), ("fwdunder", "__x\uff3f\uff3f")]


def nfkc(ident):
    """The identifier as CPython's parser names it (`_PyPegen_new_identifier`)."""
    return unicodedata.normalize("NFKC", ident)


# (id, [(header, value, method suffix)] outermost first, expression reaching the class, indent)
CLASS_SHAPES = [
    ("single", [("class K:", 41, "")], "K", 0),
    ("sub", [("class Base:", 17, "_b"), ("class K(Base):", 41, "")], "K", 0),
    ("nested", [("class K:", 41, "")], "Outer.K", 1),
    ("lead", [("class __Lead:", 41, "")], "__Lead", 0),
    ("under", [("class ___:", 41, "")], "___", 0),
    ("uni", [("class é:", 41, "")], "é", 0),
    ("fwk", [("class \uff2b:", 41, "")], "\uff2b", 0),
    ("fwunder", [("class _\uff3f:", 41, "")], "_\uff3f", 0),
    ("fwlead", [("class _\uff3fLead:", 41, "")], "_\uff3fLead", 0),
    ("decomp", [("class e\u0301:", 41, "")], "e\u0301", 0),
]
# Every class name a program can contain, stripped as the mangling rule strips it.
MANGLE_PREFIXES = ["_K", "_Base", "_Outer", "_Lead", "_In", "_In_b", "_Peek", "_é"]


def cands(n):
    """Every spelling a class of the program could give `n`: as written and with each prefix; for a
    spelling that is not its own normal form, the normal form's too (the name the compiler binds)."""
    out = [n]
    for base in dict.fromkeys([n, nfkc(n)]):
        for p in [""] + MANGLE_PREFIXES:
            if p + base not in out:
                out.append(p + base)
    return out


EACH = "each_cand"  # a call repeated for every candidate spelling, `@c@`

DESCR_PRE = (
    "CALLS = []\nVAL = 5\n"
    "def target(*a):\n    return len(a)\n"
    "lam = lambda *a: len(a) + 10\n"
    "class Holder:\n    def m(self, *a):\n        return len(a) + 20\n"
    "    @classmethod\n    def cm(cls, *a):\n        return len(a) + 30\n"
    "    @staticmethod\n    def sm(*a):\n        return len(a) + 40\n"
    "HB = Holder()\n"
    "PROPOBJ = property(lambda self: 50)\n"
    "def _obs(r, want):\n    return [r is want, r == want, _probe(lambda: r()) if callable(r) and not isinstance(r, type) else _show(r),\n"
    "            len(CALLS)]\n"
)
GETVIA = ("def get@s@(self):\n    return _obs(self.@n@, @R@) + [@CALL@]\n"
          "def via@s@(self, p):\n    return _obs(p.@n@, @R@) + [@CALLP@]\n"
          "def onk@s@(self):\n    return [type(self).@n@ is @R@, type(self).@n@ is type(self).@n@,\n"
          "            getattr(type(self).@n@, 'fset', 'none') is None]\n")

# Placeholders (`@M@` in `post`: the spelling the name has inside the innermost class): @n@ the name, @N@ its normal form (for a string that must name the same attribute), @v@ the class's value, @s@ the method suffix, @C@ the class
# expression, @c@ a candidate spelling.
# (id, __init__ statements, class body, calls, options)
POSITIONS = [
    # ---- attributes -------------------------------------------------------------------------
    ("attr_store_load", ["self.@n@ = @v@"], "def get@s@(self):\n    return self.@n@\n", ["o.get@s@()"], {}),
    ("attr_other_object", [], "def put@s@(self, p):\n    p.@n@ = @v@\n    return p.@n@\n", ["o.put@s@(q)"], {}),
    ("attr_unassigned_read", [], "def get@s@(self):\n    return self.@n@\n", ["o.get@s@()"], {}),
    ("attr_del", ["self.@n@ = @v@"], "def rm@s@(self):\n    del self.@n@\n    return 'ok'\n", ["o.rm@s@()", "o.rm@s@()"], {}),
    ("attr_augassign", ["self.@n@ = @v@"],
     "def bump@s@(self):\n    self.@n@ += 1\n    self.@n@ *= 2\n    return self.@n@\n", ["o.bump@s@()"], {}),
    ("attr_chain", ["self.@n@ = @v@", "self.peer = self"],
     "def far@s@(self):\n    return self.peer.peer.@n@\n", ["o.far@s@()"], {}),
    ("attr_on_class_object", [],
     "def setc@s@(self):\n    type(self).@n@ = @v@\n    return type(self).@n@\n", ["o.setc@s@()"], {"lean": True}),
    # a store through the class's own NAME inside the class (mangled like any attribute), read back through the
    # class and through the instance
    ("attr_store_on_named_class", [],
     "def setk@s@(self):\n    @C@.@n@ = @v@\n    return [@C@.@n@, self.@n@]\n", ["o.setk@s@()"], {"lean": True}),
    ("attr_tuple_target", [],
     "def f@s@(self):\n    self.@n@, self.other@s@ = @v@, 0\n    return self.@n@\n", ["o.f@s@()"], {}),
    ("attr_in_fstring", ["self.@n@ = @v@"], "def f@s@(self):\n    return f\"<{self.@n@}>\"\n", ["o.f@s@()"], {}),
    ("attr_in_lambda", ["self.@n@ = @v@"],
     "def f@s@(self):\n    return (lambda p: p.@n@)(self)\n", ["o.f@s@()"], {}),
    ("attr_in_listcomp", ["self.@n@ = @v@"],
     "def f@s@(self):\n    return [self.@n@ + i for i in range(2)]\n", ["o.f@s@()"], {}),
    ("attr_in_nested_def", ["self.@n@ = @v@"],
     "def f@s@(self):\n    def inner(p):\n        return p.@n@\n    return inner(self)\n", ["o.f@s@()"], {}),
    ("attr_in_generator", ["self.@n@ = @v@"],
     "def gen@s@(self):\n    yield self.@n@\n    yield self.@n@ + 1\n", ["list(o.gen@s@())"], {}),
    ("attr_in_nested_statements", [],
     "def f@s@(self):\n    if True:\n        while True:\n            try:\n                self.@n@ = @v@\n"
     "            finally:\n                self.@n@ += 1\n            break\n    return self.@n@\n", ["o.f@s@()"], {}),
    ("attr_in_nested_expressions", [],
     "def f@s@(self):\n    self.@n@ = [@v@, 2, 3]\n"
     "    return (self.@n@[0] if self.@n@[1:] else -self.@n@[0], {'k': self.@n@}['k'][0], max(*self.@n@, key=lambda z: -z))\n",
     ["o.f@s@()"], {}),
    ("attr_in_assert_and_raise", ["self.@n@ = @v@"],
     "def chk@s@(self):\n    assert self.@n@ == 0, self.@n@\ndef boom@s@(self):\n    raise ValueError(self.@n@)\n",
     ["o.chk@s@()", "o.boom@s@()"], {}),
    ("attr_match_value", ["self.@n@ = @v@"],
     "def f@s@(self, val):\n    match val:\n        case self.@n@:\n            return 'hit'\n    return 'miss'\n",
     ["o.f@s@(41)", "o.f@s@(17)", "o.f@s@(0)"], {}),
    ("attr_super", [],
     "def @n@(self):\n    return @v@\ndef up@s@(self):\n    try:\n        return super().@n@()\n"
     "    except (AttributeError, TypeError):\n        return 'missing'\n", ["o.up@s@()"], {}),
    # a method read as a VALUE through `super()` (the proxy's answer is final: bound once)
    ("attr_super_value", [],
     "def @n@(self):\n    return @v@\ndef upv@s@(self):\n    try:\n        m = super().@n@\n"
     "    except (AttributeError, TypeError):\n        return 'missing'\n    return [m(), m.__name__]\n", ["o.upv@s@()"], {}),
    ("attr_subclass_reads_base", ["self.@n@ = @v@"], "def get@s@(self):\n    return self.@n@\n",
     ["Peek().peek()", "Peek().get@s@()"],
     {"post": "class Peek(@C@):\n    def peek(self):\n        return self.@n@\n"}),
    # ---- class attributes ---------------------------------------------------------------------
    ("class_attr", [], "@n@ = @v@\ndef get@s@(self):\n    return self.@n@\n", ["o.get@s@()"], {}),
    ("class_attr_read_in_body", [], "@n@ = @v@\ncopy@s@ = @n@ + 1\n", ["o.copy@s@"], {}),
    ("class_attr_annotated", [], "@n@: int = @v@\ndef get@s@(self):\n    return self.@n@\n", ["o.get@s@()"], {}),
    ("class_attr_tuple_target", [], "@n@, other@s@ = @v@, 0\ndef get@s@(self):\n    return self.@n@\n",
     ["o.get@s@()"], {}),
    ("class_attr_as_default", [], "@n@ = @v@\ndef f@s@(self, a=@n@):\n    return a\n", ["o.f@s@()"], {}),
    ("class_body_global_read", [], "seen@s@ = @n@\n", ["o.seen@s@"], {"globals": True}),
    ("slots_entry", ["self.@n@ = @v@"],
     "__slots__ = ('@N@',)\ndef get@s@(self):\n    return self.@n@\n", ["o.get@s@()", "@C@.__slots__"],
     {"no_vars": True, "lean": True}),
    ("dataclass_field", [], "@n@: int = @v@\ndef get@s@(self):\n    return self.@n@\n",
     ["o.get@s@()", "repr(o)", (EACH, "_mk('@c@', 'get@s@')")],
     {"deco": "@dataclass", "pre": "from dataclasses import dataclass\n", "lean": True,
      "post": "def _mk(name, getter):\n    try:\n        return getattr(@C@(**{name: 5}), getter)()\n"
              "    except TypeError:\n        return 'TypeError'\n"}),
    # ---- definitions --------------------------------------------------------------------------
    ("method_def", [], "def @n@(self):\n    return @v@\ndef call@s@(self):\n    return self.@n@()\n",
     ["o.call@s@()", (EACH, "getattr(@C@, '@c@').__name__"), (EACH, "getattr(@C@, '@c@').__qualname__")], {}),
    ("method_arity_message", [],
     "def @n@(self):\n    return @v@\ndef bad@s@(self):\n    return self.@n@(1)\n", ["o.bad@s@()"], {}),
    ("method_keyword_message", [],
     "def @n@(self, a):\n    return a\ndef bad@s@(self):\n    return self.@n@(zz=1)\n", ["o.bad@s@()"], {}),
    ("staticmethod_def", [],
     "@staticmethod\ndef @n@():\n    return @v@\ndef call@s@(self):\n    return self.@n@()\n", ["o.call@s@()"], {}),
    ("classmethod_def", [],
     "@classmethod\ndef @n@(cls):\n    return @v@\ndef call@s@(self):\n    return self.@n@()\n", ["o.call@s@()"], {}),
    ("property_def", [],
     "@property\ndef @n@(self):\n    return @v@\ndef get@s@(self):\n    return self.@n@\n", ["o.get@s@()"],
     {"lean": True}),
    ("property_setter", [],
     "@property\ndef @n@(self):\n    return self.held@s@\n@@n@.setter\ndef @n@(self, val):\n    self.held@s@ = val + 1\n"
     "def go@s@(self):\n    self.@n@ = @v@\n    return self.@n@\n", ["o.go@s@()"], {"lean": True}),
    ("nested_def_private_name", [],
     "def f@s@(self):\n    def @n@():\n        return @v@\n    return [@n@(), @n@.__name__]\n",
     ["o.f@s@()"], {}),
    ("method_alias", [],
     "def base@s@(self):\n    return @v@\n@n@ = base@s@\ndef call@s@(self):\n    return self.@n@()\n", ["o.call@s@()"], {}),
    ("method_decorator", [], "@reg.@n@\ndef m@s@(self):\n    return 0\n", ["o.m@s@()"], {"reg": True}),
    ("nested_class_private_name", [],
     "class @n@:\n    tag = @v@\ndef f@s@(self):\n    return self.@n@.tag\n",
     ["o.f@s@()", (EACH, "getattr(@C@, '@c@').__name__"), (EACH, "getattr(@C@, '@c@').__qualname__")], {}),
    # a nested class spelled like the class it is nested in (`class K: class K`): stored in the enclosing class
    ("nested_class_same_name", [],
     "class @K@:\n    tag = @v@\n    @n@ = @v@\n"
     "def f@s@(self):\n    return [self.@K@.tag, self.@K@.@n@, type(self).@K@.__qualname__]\n",
     ["o.f@s@()", "@C@.@K@.__qualname__", "hasattr(@C@.@K@, '@K@')", "@C@.@K@ is not @C@"], {}),
    ("nested_class_innermost", [],
     "class In@s@:\n    def put(self, p):\n        p.@n@ = @v@\n        return p.@n@\n"
     "def f@s@(self):\n    return type(self).In@s@().put(q)\n", ["o.f@s@()"], {}),
    # ---- names --------------------------------------------------------------------------------
    ("local_name", [], "def f@s@(self):\n    @n@ = @v@\n    return @n@ + 1\n", ["o.f@s@()"], {}),
    ("local_undefined", [], "def f@s@(self):\n    return @n@\n", ["o.f@s@()"], {}),
    ("local_del_then_read", [], "def f@s@(self):\n    @n@ = @v@\n    del @n@\n    return @n@\n", ["o.f@s@()"], {}),
    ("local_annotated", [], "def f@s@(self):\n    @n@: int = @v@\n    return @n@\n", ["o.f@s@()"], {}),
    ("local_augassign", [], "def f@s@(self):\n    @n@ = @v@\n    @n@ += 1\n    return @n@\n", ["o.f@s@()"], {}),
    ("global_read", [], "def rd@s@(self):\n    return @n@\n", ["o.rd@s@()"], {"globals": True}),
    ("global_write", [], "def wr@s@(self):\n    global @n@\n    @n@ = 'w@v@'\n    return @n@\n",
     ["o.wr@s@()", (EACH, "@c@")], {"globals": True}),
    ("nonlocal_write", [],
     "def f@s@(self):\n    @n@ = 1\n    def g():\n        nonlocal @n@\n        @n@ += @v@\n    g()\n    return @n@\n",
     ["o.f@s@()"], {}),
    ("closure_read", [],
     "def f@s@(self):\n    @n@ = @v@\n    def g():\n        return @n@\n    return g()\n", ["o.f@s@()"], {}),
    ("for_target", [], "def f@s@(self):\n    for @n@ in [@v@]:\n        pass\n    return @n@\n", ["o.f@s@()"], {}),
    ("with_as", [], "def f@s@(self):\n    with CM() as @n@:\n        return @n@\n", ["o.f@s@()"], {}),
    ("except_as", [],
     "def f@s@(self):\n    try:\n        raise ValueError('e@v@')\n    except ValueError as @n@:\n        return str(@n@)\n",
     ["o.f@s@()"], {}),
    ("walrus", [], "def f@s@(self):\n    return [(@n@ := @v@), @n@ + 1]\n", ["o.f@s@()"], {}),
    ("listcomp_target", [], "def f@s@(self):\n    return [@n@ * 2 for @n@ in range(3)]\n", ["o.f@s@()"], {}),
    ("dictcomp_target", [], "def f@s@(self):\n    return {@n@: @n@ * 2 for @n@ in range(2)}\n", ["o.f@s@()"], {}),
    ("genexp_target", [], "def f@s@(self):\n    return sum(@n@ for @n@ in range(4) if @n@ != 1)\n", ["o.f@s@()"], {}),
    ("match_capture", [],
     "def f@s@(self, val):\n    match val:\n        case [1, @n@]:\n            return @n@\n"
     "        case [2, *@n@]:\n            return @n@\n        case {'k': @n@}:\n            return @n@\n"
     "        case (3, 4) as @n@:\n            return @n@\n    return None\n",
     ["o.f@s@([1, 5])", "o.f@s@([2, 6, 7])", "o.f@s@({'k': 8})", "o.f@s@((3, 4))"], {}),
    ("import_alias", [], "def f@s@(self):\n    import math as @n@\n    return @n@.floor(2.5)\n", ["o.f@s@()"], {}),
    ("from_import_alias", [],
     "def f@s@(self):\n    from math import floor as @n@\n    return @n@(2.5)\n", ["o.f@s@()"], {}),
    # ---- parameters ---------------------------------------------------------------------------
    ("param_positional", [], "def f@s@(self, @n@):\n    return @n@\n",
     ["o.f@s@(5)", (EACH, "_kw(o.f@s@, '@c@')")], {}),
    ("param_default", [], "def f@s@(self, @n@=@v@):\n    return @n@\n",
     ["o.f@s@()", (EACH, "_kw(o.f@s@, '@c@')")], {}),
    ("param_kwonly", [], "def f@s@(self, *, @n@=@v@):\n    return @n@\n",
     ["o.f@s@()", (EACH, "_kw(o.f@s@, '@c@')")], {}),
    ("param_star", [], "def f@s@(self, *@n@):\n    return @n@\n", ["o.f@s@(1, 2)"], {}),
    ("param_starstar", [], "def f@s@(self, **@n@):\n    return sorted(@n@)\n", ["o.f@s@(a=1)"], {}),
    ("param_missing_message", [], "def f@s@(self, @n@):\n    return @n@\n", ["o.f@s@()"], {}),
    ("lambda_param", [], "def f@s@(self):\n    return (lambda @n@: @n@ + 1)(@v@)\n", ["o.f@s@()"], {}),
    ("lambda_param_keyword", [], "def mk@s@(self):\n    return lambda @n@=0: @n@\n",
     [(EACH, "_kw(o.mk@s@(), '@c@')")], {}),
    # ---- positions that are NOT identifiers ----------------------------------------------------
    ("call_keyword_name", [], "def f@s@(self):\n    return take(@n@=1)\n", ["o.f@s@()"],
     {"pre": "def take(**kw):\n    return sorted(kw)\n"}),
    ("call_keyword_to_private_param", [],
     "def tgt@s@(self, @n@=0):\n    return @n@\ndef f@s@(self):\n    try:\n        return self.tgt@s@(@n@=9)\n"
     "    except TypeError:\n        return 'TypeError'\n", ["o.f@s@()"], {}),
    ("setattr_string", [],
     "def f@s@(self):\n    setattr(self, '@n@', @v@)\n    return getattr(self, '@n@')\n", ["o.f@s@()"], {}),
    ("getattr_string", ["self.@n@ = @v@"],
     "def f@s@(self):\n    return [hasattr(self, '@n@'), getattr(self, '@n@', 'dflt')]\n", ["o.f@s@()"], {}),
    ("delattr_string", ["self.@n@ = @v@"],
     "def f@s@(self):\n    delattr(self, '@n@')\n    return 'ok'\n", ["o.f@s@()"], {}),
    ("outside_function_read", ["self.@n@ = @v@"], "def noop@s@(self):\n    return 0\n", ["outside(o)"],
     {"pre": "def outside(p):\n    return p.@n@\n"}),
    ("outside_function_store", [], "def noop@s@(self):\n    return 0\n", ["poke(o)"],
     {"pre": "def poke(p):\n    p.@n@ = 5\n    return p.@n@\n"}),
    # ---- definitions that bind the same name as a private one -----------------------------------
    # (each keeps its own __name__; none is refused). A module function written as every mangled
    # spelling a class of the program could produce, beside the class's private method.
    # (A plain function's `__qualname__` is not probed here: it reads None for every name.)
    ("def_beside_module_function", [],
     "def @n@(self):\n    return @v@\ndef call@s@(self):\n    return [self.@n@(), self.@n@.__name__, self.@n@.__qualname__]\n",
     ["o.call@s@()", (EACH, "[@c@(), @c@.__name__]")], {"modfuncs": True}),
    # methods written as every mangled spelling, AFTER the private one (they redefine it) ...
    ("def_then_hand_mangled_methods", [],
     "def @n@(self):\n    return @v@\n<<EACH:def @c@(self):\n    return 'h:@c@'\n>>"
     "def call@s@(self):\n    return [self.@n@(), self.@n@.__name__]\n",
     ["o.call@s@()", (EACH, "[getattr(o, '@c@')(), getattr(o, '@c@').__name__]")], {}),
    # ... and BEFORE it (the private one redefines its own spelling)
    ("hand_mangled_methods_then_def", [],
     "<<EACH:def @c@(self):\n    return 'h:@c@'\n>>def @n@(self):\n    return @v@\n"
     "def call@s@(self):\n    return [self.@n@(), self.@n@.__name__, self.@n@.__qualname__]\n",
     ["o.call@s@()", (EACH, "[getattr(o, '@c@')(), getattr(o, '@c@').__name__]")], {}),
    # two classes whose private names mangle to one spelling: `_@n@` in this class, `@n@` in a
    # class named this class's name plus `_`
    ("twin_class_same_mangled_spelling", [],
     "def _@n@(self):\n    return @v@\ndef call@s@(self):\n    return [self._@n@(), self._@n@.__name__, self._@n@.__qualname__]\n",
     ["o.call@s@()", "@T@().run()"],
     {"twin": "class @T@:\n    def @n@(self):\n        return 'twin'\n    def run(self):\n"
              "        return [self.@n@(), self.@n@.__name__, self.@n@.__qualname__]\n"}),
    # a later binding pass renames the definition (a nested scope declares its name global)
    ("nested_def_global_rebind", [],
     "def f@s@(self):\n    def @n@():\n        return @v@\n    def reset():\n        global @n@\n        @n@ = 2\n"
     "    reset()\n    return [@n@(), @n@.__name__]\n", ["o.f@s@()"], {}),
    ("nested_class_global_rebind", [],
     "def f@s@(self):\n    class @n@:\n        tag = @v@\n    def reset():\n        global @n@\n        @n@ = 2\n"
     "    reset()\n    return [@n@.tag, @n@.__name__, @n@.__qualname__]\n", ["o.f@s@()"], {}),
    # ---- what an attribute read yields (the read helper's arms) --------------------------------
    ("attr_read_property_once", [],
     "@property\ndef @n@(self):\n    CALLS.append(1)\n    return None\ndef get@s@(self):\n    return [self.@n@, len(CALLS)]\n",
     ["o.get@s@()", "len(CALLS)"], {"pre": "CALLS = []\n", "lean": True}),
    ("attr_read_property_function", [],
     "@property\ndef @n@(self):\n    CALLS.append(1)\n    return len\ndef get@s@(self):\n    f = self.@n@\n    return [f is len, len(CALLS)]\n",
     ["o.get@s@()"], {"pre": "CALLS = []\n", "lean": True}),
    ("attr_read_instance_function", ["self.@n@ = len"],
     "def get@s@(self):\n    f = self.@n@\n    return [f is len, f([1, 2])]\n", ["o.get@s@()"], {}),
    ("attr_read_method_value", [],
     "def @n@(self, a=1):\n    return a + @v@\ndef get@s@(self):\n    m = self.@n@\n    return [m(), m(2), m == self.@n@]\n",
     ["o.get@s@()"], {}),
    ("attr_read_falsy_values", ["self.@n@ = 0"],
     "def get@s@(self):\n    out = [self.@n@]\n    for v in [None, False, '', [], 0.0]:\n        self.@n@ = v\n"
     "        out.append(self.@n@)\n    return out\n", ["o.get@s@()"], {}),
    ("attr_read_getattr_fallback", [],
     "def __getattr__(self, k):\n    return 'ga:' + k\ndef get@s@(self):\n    return self.@n@\n",
     ["o.get@s@()"], {"lean": True}),
    ("attr_read_foreign_receivers", [],
     "def get@s@(self, p):\n    return p.@n@\n",
     ["o.get@s@(None)", "o.get@s@({})", "o.get@s@(5)", "o.get@s@('s')", "o.get@s@([1])", "o.get@s@(Plain())",
      "o.get@s@(@C@)"], {}),
    ("attr_read_class_object", [],
     "@n@ = @v@\ndef @n@m(self):\n    return 1\ndef get@s@(self):\n    k = type(self)\n    return [k.@n@, k.@n@m(self), k.@n@m.__name__]\n",
     ["o.get@s@()"], {"lean": True}),
    ("method_metadata_through_instance", [],
     "def @n@(self):\n    \"doc@v@\"\n    return @v@\ndef get@s@(self):\n    m = self.@n@\n"
     "    return [self.@n@.__name__, self.@n@.__qualname__, self.@n@.__doc__, m.__name__, m.__qualname__, m.__doc__,\n"
     "            type(self).@n@.__qualname__, type(self).@n@.__doc__]\n", ["o.get@s@()"], {}),
    ("attr_read_bound_function_attribute", [],
     "@n@ = helper\ndef get@s@(self):\n    m = self.@n@\n    return [m(), m.tag, self.@n@.tag]\n",
     ["o.get@s@()"], {"pre": "def helper(self):\n    return 1\nhelper.tag = 'T'\n"}),
    # a builtin classmethod / staticmethod read as a VALUE through an instance of the builtin type or of a
    # subclass (the instance-side forwarder answers the type's method, bound to the receiver's class)
    ("attr_read_builtin_class_method", ["self.@n@ = @v@"],
     "def fwd@s@(self, p):\n    f = p.fromhex\n    return [f('0x1p1') + self.@n@, type(f('0x1p1')).__name__]\n"
     "def st@s@(self, t):\n    m = t.maketrans\n    return m('a', 'b')\n"
     "def bfwd@s@(self, b):\n    f = b.fromhex\n    g = b.maketrans\n    return [f('00ff'), type(f('00')).__name__, len(g(b'a', b'b'))]\n",
     ["o.fwd@s@(FSub(1.5))", "o.fwd@s@(2.5)", "o.st@s@('x')", "o.bfwd@s@(b'x')", "o.bfwd@s@(bytearray(b'x'))",
      "o.bfwd@s@(BSub(b'x'))"],
     {"pre": "class FSub(float):\n    pass\nclass BSub(bytes):\n    pass\n"}),
    ("attr_read_data_descriptor", [],
     "@n@ = int.real\ndef get@s@(self):\n    return self.@n@\ndef via@s@(self, p):\n    return p.@n@\n",
     ["o.get@s@()", "o.via@s@(o)"], {"lean": True}),
    ("attr_aug_missing", [],
     "def bump@s@(self):\n    self.@n@ += 1\n    return self.@n@\n", ["o.bump@s@()"], {}),
    # ---- two definitions in ONE class body that bind the same name ------------------------------
    # (the private def, then a def written as every candidate spelling; each definition keeps its
    # own name in every observation made between them and after them)
    ("dup_observed_between", [],
     "def @n@(self):\n    return @v@\nbname@s@ = @n@.__name__\nbqual@s@ = @n@.__qualname__\nbalias@s@ = @n@\n"
     "def dflt@s@(self, k=@n@.__name__):\n    return k\n<<EACH:def @c@(self):\n    return 'h:@c@'\n>>",
     ["o.bname@s@", "o.bqual@s@", "@C@.balias@s@.__name__", "@C@.balias@s@.__qualname__", "o.balias@s@()",
      "o.dflt@s@()", (EACH, "[getattr(o, '@c@')(), getattr(o, '@c@').__name__, getattr(o, '@c@').__qualname__]")],
     {}),
    ("dup_hand_spellings_first", [],
     "<<EACH:def @c@(self):\n    return 'h:@c@'\n>>hname@s@ = (<<EACH:@c@.__name__, >>)\n"
     "def @n@(self):\n    return @v@\naname@s@ = @n@.__name__\n",
     ["o.hname@s@", "o.aname@s@"], {}),
    ("dup_generator", [],
     "def @n@(self):\n    yield @v@\ngname@s@ = @n@.__name__\ngkeep@s@ = @n@\n<<EACH:def @c@(self):\n    yield 'h:@c@'\n>>",
     ["o.gname@s@", "list(o.gkeep@s@())", "o.gkeep@s@.__name__",
      (EACH, "[list(getattr(o, '@c@')()), getattr(o, '@c@').__name__]")], {}),
    ("dup_static_slot", [],
     "def @n@():\n    return @v@\nsname@s@ = @n@.__name__\nskeep@s@ = @n@\n"
     "<<EACH:@staticmethod\ndef @c@():\n    return 'h:@c@'\n>>",
     ["o.sname@s@", "@C@.skeep@s@()", "@C@.skeep@s@.__name__",
      (EACH, "[getattr(@C@, '@c@')(), getattr(@C@, '@c@').__name__]")], {}),
    ("dup_arity_message", [],
     "def @n@(self, a):\n    return a\nakeep@s@ = @n@\n<<EACH:def @c@(self, a, b):\n    return a + b\n>>",
     ["o.akeep@s@()", "o.akeep@s@(1, 2, 3)", "o.akeep@s@(5)", (EACH, "getattr(o, '@c@')(1)")], {}),
    ("dup_nested_class_qualname", [],
     "def @n@(self):\n    class In:\n        pass\n    return In\nqkeep@s@ = @n@\n"
     "<<EACH:def @c@(self):\n    class In2:\n        pass\n    return In2\n>>",
     ["o.qkeep@s@().__qualname__", (EACH, "getattr(o, '@c@')().__qualname__")], {}),
    ("dup_decorator_observes", [],
     "@seen\ndef @n@(self):\n    return @v@\n<<EACH:@seen\ndef @c@(self):\n    return 'h:@c@'\n>>",
     ["SEEN", (EACH, "getattr(o, '@c@')()")],
     {"pre": "SEEN = []\ndef seen(f):\n    SEEN.append(f.__name__)\n    return f\n"}),
    # coroutine methods (a module that drives a coroutine with `.send()` compiles them to coroutine
    # objects): each async def keeps its own function and name
    ("dup_nested_class", [],
     "class @n@:\n    tag = @v@\nnname@s@ = @n@.__name__\nnqual@s@ = @n@.__qualname__\nnkeep@s@ = @n@\n"
     "<<EACH:class @c@:\n    tag = 'h:@c@'\n>>",
     ["o.nname@s@", "o.nqual@s@", "o.nkeep@s@.tag", "o.nkeep@s@.__name__",
      (EACH, "[getattr(@C@, '@c@').tag, getattr(@C@, '@c@').__name__]")], {}),
    ("dup_property_then_def", [],
     "@property\ndef @n@(self):\n    return @v@\n<<EACH:def @c@(self):\n    return 'h:@c@'\n>>",
     [(EACH, "[getattr(o, '@c@')(), getattr(o, '@c@').__name__]")], {"lean": True}),
    ("dup_def_then_property", [],
     "def @n@(self):\n    return @v@\nmkeep@s@ = @n@\n<<EACH:@property\ndef @c@(self):\n    return 'h:@c@'\n>>",
     ["o.mkeep@s@()", "o.mkeep@s@.__name__", (EACH, "getattr(o, '@c@')")], {"lean": True}),
    ("dup_classmethod", [],
     "@classmethod\ndef @n@(cls):\n    return @v@\n<<EACH:@classmethod\ndef @c@(cls):\n    return 'h:@c@'\n>>",
     [(EACH, "[getattr(@C@, '@c@')(), getattr(@C@, '@c@').__name__, getattr(o, '@c@')()]")], {}),
    # classmethods / staticmethods read as VALUES through the instance's class (in the subclass shape, a
    # base's private classmethod through the subclass object: still bound to the class it is read through)
    ("classmethod_value_through_class", [],
     "@classmethod\ndef @n@(cls):\n    return cls.__name__\n@staticmethod\ndef st@n@():\n    return @v@\n"
     "def viacls@s@(self):\n    f = type(self).@n@\n    g = type(self).st@n@\n    return [f(), type(self).@n@(), g()]\n",
     ["o.viacls@s@()"], {}),
    # a property read through its class is the property object: the same object each read, its fget / fset
    # callable with an instance
    ("property_object_through_class", [],
     "@property\ndef @n@(self):\n    return @v@\n@@n@.setter\ndef @n@(self, val):\n    self.held@s@ = val\n"
     "def onk@s@(self):\n    p = type(self).@n@\n    return [p is type(self).@n@, p.fget(self), p.fset(self, 3), self.held@s@]\n",
     ["o.onk@s@()"], {"lean": True}),
    ("dup_coroutine", [],
     "async def @n@(self):\n    return @v@\ncname@s@ = @n@.__name__\nckeep@s@ = @n@\n"
     "<<EACH:async def @c@(self):\n    return 'h:@c@'\n>>"
     # a coroutine is driven where the compiler can follow it (a call passed straight to the driver)
     "def runk@s@(self):\n    return _drive(self.ckeep@s@())\n<<EACH:def run_@c@(self):\n    return _drive(self.@c@())\n>>"
     # the coroutine object's own name (`__pyCoroDef`'s)
     "def cnk@s@(self):\n    return _cname(self.ckeep@s@())\n<<EACH:def cn_@c@(self):\n    return _cname(self.@c@())\n>>",
     ["o.cname@s@", "o.runk@s@()", "o.ckeep@s@.__name__", "o.cnk@s@()", (EACH, "getattr(o, 'run_@c@')()"),
      (EACH, "getattr(o, '@c@').__name__"), (EACH, "getattr(o, 'cn_@c@')()")],
     {"pre": "def _drive(c):\n    try:\n        c.send(None)\n    except StopIteration as e:\n        return e.value\n"
             "def _cname(c):\n    n = [c.__name__, c.__qualname__]\n    c.close()\n    return n\n"}),
] + [
    # ---- what a descriptor returns is the answer; a value stored in the class binds -------------
    # (a getter returning each kind of callable or value, through the method receiver and another
    # receiver; `_obs` observes identity, equality, a call of the value read (whose result counts the
    # arguments, so a binding shows) and the getter's call count; then the call form `x.attr()`)
    (f"descr_{kind}_{rid}", [], body.replace("@GETVIA@", GETVIA).replace("@R@", ret)
     # the call form `x.attr()` (not for a class: constructing through it is outside this corpus)
     .replace("@CALL@", "0" if ret == "Plain" else "_probe(lambda: self.@n@())")
     .replace("@CALLP@", "0" if ret == "Plain" else "_probe(lambda: p.@n@())"),
     ["o.get@s@()", "o.via@s@(o)", "o.onk@s@()"], {"pre": DESCR_PRE + pre.replace("@R@", ret), "lean": lean})
    for kind, body, pre, lean in [
        ("prop", "@property\ndef @n@(self):\n    CALLS.append(1)\n    return @R@\n@GETVIA@", "", True),
        ("propval", "def _get@s@(self):\n    CALLS.append(1)\n    return @R@\n@n@ = property(_get@s@)\n@GETVIA@", "", True),
        ("classval", "@n@ = @R@\n@GETVIA@", "", False),
    ]
    for rid, ret in [("pyfunc", "target"), ("lambda", "lam"), ("builtin", "len"), ("boundm", "HB.m"),
                     ("cls", "Plain"), ("value", "VAL"), ("unbound", "Holder.m"),
                     # results that are themselves descriptors: a builtin data descriptor, a builtin
                     # method descriptor, a builtin classmethod / staticmethod read through its type,
                     # a property object, a compiled classmethod / staticmethod read through its class
                     ("datadescr", "float.real"), ("intdescr", "int.numerator"), ("methdescr", "str.upper"),
                     ("bclassm", "float.fromhex"), ("bstatic", "str.maketrans"), ("propobj", "PROPOBJ"),
                     ("classm", "Holder.cm"), ("staticm", "Holder.sm")]
] + [
    # ---- successive definitions of ONE binding with an accessor among them ------------------------
    # (CPython makes a new object for every `def` statement and stores it, in statement order: a
    # function kept from between two definitions is that definition's, whatever the others are)
    ("seq_prop_def_keep_def", [],
     "@property\ndef @n@(self):\n    return 'p:@v@'\ndef @n@(self):\n    return @v@\nkeep@s@ = @n@\n"
     "before@s@ = @n@.__name__\n<<EACH:def @c@(self):\n    return 'h:@c@'\n>>",
     ["o.keep@s@()", "o.before@s@", "o.keep@s@.__name__", "@C@.keep@s@.__qualname__",
      (EACH, "[getattr(o, '@c@')(), getattr(o, '@c@').__name__]")], {"lean": True}),
    ("seq_def_keep_prop_each", [],
     "def @n@(self):\n    return @v@\nkeep@s@ = @n@\n<<EACH:@property\ndef @c@(self):\n    return 'h:@c@'\n>>"
     "def @n@late@s@(self):\n    return 0\n",
     ["o.keep@s@()", "o.keep@s@.__name__", (EACH, "getattr(o, '@c@')")], {"lean": True}),
    ("seq_prop_each_then_def", [],
     "<<EACH:@property\ndef @c@(self):\n    return 'h:@c@'\n>>def @n@(self):\n    return @v@\nkeep@s@ = @n@\n",
     ["o.keep@s@()", "o.keep@s@.__name__", (EACH, "_show(getattr(o, '@c@'))")], {"lean": True}),
    ("seq_prop_setter_then_def", [],
     "@property\ndef @n@(self):\n    return 'p:@v@'\n@@n@.setter\ndef @n@(self, val):\n    self.held@s@ = val\n"
     "<<EACH:def @c@(self):\n    return 'h:@c@'\n>>def put@s@(self):\n    self.@n@ = 3\n    return _show(self.@n@)\n",
     ["o.put@s@()", (EACH, "_show(getattr(o, '@c@'))")], {"lean": True}),
    ("seq_def_then_prop_setter_deleter", [],
     "def @n@(self):\n    return @v@\nkeep@s@ = @n@\n@property\ndef @n@(self):\n    return self.held@s@\n"
     "@@n@.setter\ndef @n@(self, val):\n    self.held@s@ = val * 2\n"
     "@@n@.deleter\ndef @n@(self):\n    self.held@s@ = 'deleted'\n"
     "def run@s@(self):\n    self.@n@ = @v@\n    a = self.@n@\n    del self.@n@\n    return [a, self.@n@]\n",
     ["o.keep@s@()", "o.keep@s@.__name__", "o.run@s@()"], {"lean": True}),
    ("seq_def_then_prop_deleter_setter", [],
     "def @n@(self):\n    return @v@\nkeep@s@ = @n@\n@property\ndef @n@(self):\n    return self.held@s@\n"
     "@@n@.deleter\ndef @n@(self):\n    self.held@s@ = 'deleted'\n"
     "@@n@.setter\ndef @n@(self, val):\n    self.held@s@ = val * 3\n"
     "def run@s@(self):\n    self.@n@ = @v@\n    a = self.@n@\n    del self.@n@\n    return [a, self.@n@]\n",
     ["o.keep@s@()", "o.run@s@()"], {"lean": True}),
    ("seq_def_then_prop_deleter_only", [],
     "def @n@(self):\n    return @v@\nkeep@s@ = @n@\n@property\ndef @n@(self):\n    return 'p:@v@'\n"
     "@@n@.deleter\ndef @n@(self):\n    self.gone@s@ = 'deleted'\n"
     "def run@s@(self):\n    a = self.@n@\n    del self.@n@\n    self.@n@ = 1\n    return a\n",
     ["o.keep@s@()", "o.run@s@()", "getattr(o, 'gone@s@', 'kept')"], {"lean": True}),
    ("seq_static_then_prop", [],
     "@staticmethod\ndef @n@():\n    return 's:@v@'\nskeep@s@ = @n@\n<<EACH:@property\ndef @c@(self):\n    return 'p:@c@'\n>>",
     ["@C@.skeep@s@()", (EACH, "[_show(getattr(o, '@c@', 'absent')), callable(getattr(@C@, '@c@', None))]")],
     {"lean": True}),
    ("seq_classm_then_prop", [],
     "@classmethod\ndef @n@(cls):\n    return 'c:@v@'\n<<EACH:@property\ndef @c@(self):\n    return 'p:@c@'\n>>",
     [(EACH, "[_show(getattr(o, '@c@', 'absent')), callable(getattr(@C@, '@c@', None))]")], {"lean": True}),
    # a NEW `@property` after a property with a setter / a deleter starts again: no setter, no deleter
    ("seq_prop_setter_then_prop", [],
     "@property\ndef @n@(self):\n    return 'p:@v@'\n@@n@.setter\ndef @n@(self, val):\n    self.held@s@ = val\n"
     "@property\ndef @n@(self):\n    return 'q:@v@'\ndef put@s@(self):\n    self.@n@ = 1\n    return 'stored'\n"
     "def get@s@(self):\n    return self.@n@\n",
     ["o.get@s@()", "o.put@s@()", "getattr(o, 'held@s@', 'unset')"], {"lean": True}),
    ("seq_prop_deleter_then_prop", [],
     "@property\ndef @n@(self):\n    return 'p:@v@'\n@@n@.deleter\ndef @n@(self):\n    self.gone@s@ = 1\n"
     "@property\ndef @n@(self):\n    return 'q:@v@'\ndef rm@s@(self):\n    del self.@n@\n    return 'removed'\n"
     "def get@s@(self):\n    return self.@n@\n",
     ["o.get@s@()", "o.rm@s@()", "getattr(o, 'gone@s@', 'kept')"], {"lean": True}),
    # a def that replaces a property with a deleter leaves nothing of the property: a subclass's own property
    # of that name (written as the mangled spelling, `@M@`) has no deleter
    ("seq_prop_deleter_def_then_subclass_prop", [],
     "@property\ndef @n@(self):\n    return 'p:@v@'\n@@n@.deleter\ndef @n@(self):\n    self.gone@s@ = 1\n"
     "def @n@(self):\n    return @v@\n",
     ["_probe(lambda: Peek().rm())", "getattr(o, 'gone', 'kept')"],
     {"lean": True, "post": "class Peek(@C@):\n    @property\n    def @M@(self):\n        return 'sub'\n"
                            "    def rm(self):\n        delattr(self, '@M@')\n        return 'removed'\n"}),
    ("seq_prop_then_prop", [],
     "@property\ndef @n@(self):\n    return 'p:@v@'\n<<EACH:@property\ndef @c@(self):\n    return 'h:@c@'\n>>",
     [(EACH, "getattr(o, '@c@')")], {"lean": True}),
    ("seq_prop_getter_replaced", [],
     "@property\ndef @n@(self):\n    return 'p:@v@'\n@@n@.getter\ndef @n@(self):\n    return 'g:@v@'\n"
     "def get@s@(self):\n    return self.@n@\ndef put@s@(self):\n    self.@n@ = 1\n",
     ["o.get@s@()", "o.put@s@()"], {"lean": True}),
    ("seq_static_prop_classm", [],
     "@staticmethod\ndef @n@():\n    return 's:@v@'\nskeep@s@ = @n@\n@property\ndef @n@(self):\n    return 'p:@v@'\n"
     "def mid@s@(self):\n    return self.@n@\n<<EACH:@classmethod\ndef @c@(cls):\n    return 'c:@c@'\n>>",
     ["@C@.skeep@s@()", "o.mid@s@()", (EACH, "_probe(lambda: getattr(@C@, '@c@')())")], {"lean": True}),
    ("seq_prop_then_value", [],
     "@property\ndef @n@(self):\n    return 'p:@v@'\n<<EACH:@c@ = 'v:@c@'\n>>def get@s@(self):\n    return self.@n@\n",
     ["o.get@s@()", (EACH, "getattr(o, '@c@')")], {"lean": True}),
    ("seq_value_then_prop", [],
     "<<EACH:@c@ = 'v:@c@'\n>>seen@s@ = @n@\n@property\ndef @n@(self):\n    return 'p:@v@'\n"
     "def get@s@(self):\n    return self.@n@\n",
     ["o.seen@s@", "o.get@s@()", (EACH, "getattr(o, '@c@')")], {"lean": True}),
    ("seq_prop_deleter_then_def", [],
     "@property\ndef @n@(self):\n    return 'p:@v@'\n@@n@.deleter\ndef @n@(self):\n    self.gone@s@ = 1\n"
     "def @n@(self):\n    return @v@\ndef rm@s@(self):\n    del self.@n@\n    return 'removed'\n",
     ["o.@n@late() if False else _show(getattr(o, '" + "@n@" + "', 'absent'))", "o.rm@s@()"], {"lean": True}),
    # `@n.setter` reads `n` from the class namespace built so far: a function, a staticmethod or a
    # plain value has no such attribute (the class statement raises, here inside a method)
    ("seq_setter_on_non_property", [],
     "def mk@s@(self, which):\n"
     "    if which == 0:\n        class In:\n            def @n@(self):\n                return 1\n"
     "            @@n@.setter\n            def @n@(self, val):\n                pass\n"
     "    elif which == 1:\n        class In:\n            @staticmethod\n            def @n@():\n                return 1\n"
     "            @@n@.deleter\n            def @n@(self):\n                pass\n"
     "    elif which == 2:\n        class In:\n            @n@ = @v@\n"
     "            @@n@.setter\n            def @n@(self, val):\n                pass\n"
     "    else:\n        class In:\n            @classmethod\n            def @n@(cls):\n                return 1\n"
     "            @@n@.getter\n            def @n@(self):\n                pass\n"
     "    return 'created'\n",
     ["o.mk@s@(0)", "o.mk@s@(1)", "o.mk@s@(2)", "o.mk@s@(3)"], {"lean": True}),
    # a subclass redefines the base's property / method under the same private spelling: each class
    # mangles with its own name, so neither replaces the other
    ("seq_subclass_own_accessors", [],
     "@property\ndef @n@(self):\n    return 'p@s@:@v@'\ndef @n@(self):\n    return 'm@s@:@v@'\n"
     "def mine@s@(self):\n    return self.@n@()\n",
     ["o.mine@s@()", (EACH, "_probe(lambda: getattr(o, '@c@')())")], {"lean": True}),
    # ---- a typed numeric function (a scalar kernel candidate) under every candidate spelling,
    # called through the private name inside the class; its own private-looking local is not mangled
    ("numeric_kernel_private_call", [],
     "def calc@s@(self):\n    return @n@(@v@, 1)\n", ["o.calc@s@()", (EACH, "@c@(2, 3)")],
     {"kernels": True}),
]


def sub(text, n, v="", s="", C="", c=""):
    return (text.replace("@n@", n).replace("@N@", nfkc(n)).replace("@v@", str(v)).replace("@s@", s)
            .replace("@C@", C).replace("@c@", c))


def indent(text, levels):
    pad = "    " * levels
    return "".join(pad + line + "\n" for line in text.splitlines())


def expand_each(body, name):
    """`<<EACH:<text>>>` in a class body: <text> once per candidate spelling `@c@` of `name`."""
    out = ""
    while "<<EACH:" in body:
        i = body.index("<<EACH:")
        j = body.index(">>", i)
        out += body[:i] + "".join(sub(body[i + 7:j], name, c=c) for c in cands(name))
        body = body[j + 2:]
    return out + body


def build(position, shape, name):
    pid, init, body, calls, opts = position
    sid, classes, cexpr, depth = shape
    body = expand_each(body, name)
    # the innermost class's own name plus `_`: a class whose `@n@` mangles like this one's `_@n@`
    twin = classes[-1][0].split()[1].split("(")[0].rstrip(":") + "_"
    setup = HELPERS + sub(opts.get("pre", ""), name)
    if opts.get("modfuncs"):
        for c in cands(name):
            setup += f"def {c}():\n    return 'm:{c}'\n"
    if opts.get("reg"):
        # a decorator factory stored under every candidate spelling: the result names the one used
        setup += ("def _deco(tag):\n    def deco(fn):\n        return lambda self: tag\n    return deco\n"
                  "reg = Plain()\n")
        for c in cands(name):
            setup += f"setattr(reg, '{c}', _deco('{c}'))\n"
    if opts.get("kernels"):
        for i, c in enumerate(dict.fromkeys(nfkc(c) for c in cands(name))):
            setup += f"def {c}(a: int, b: int) -> int:\n    __t = a * {i + 2} + b\n    return __t\n"
    if opts.get("globals"):
        for c in cands(name):
            setup += f"{c} = 'g:{c}'\n"
    if depth:
        setup += "class Outer:\n"
    for i, (header, value, sfx) in enumerate(classes):
        if "deco" in opts:
            setup += indent(opts["deco"], depth)
        setup += indent(header, depth)
        if init:
            stmts = (["super().__init__()"] if i else []) + init
            setup += indent("def __init__(self):", depth + 1)
            setup += indent(sub("\n".join(stmts), name, value, sfx), depth + 2)
        own = header.split()[1].split("(")[0].rstrip(":")
        setup += indent(sub(body.replace("@K@", own), name, value, sfx, C=cexpr), depth + 1)
    setup += sub(expand_each(opts.get("post", "").replace("@C@", cexpr).replace("@M@", mangled(name, sid)), name),
                 name, C=cexpr)
    if "twin" in opts:
        setup += sub(opts["twin"], name).replace("@T@", twin)
    setup += f"o = {cexpr}()\nq = Plain()\n"

    probes = []
    for _, _, sfx in reversed(classes):
        for call in calls:
            if isinstance(call, tuple):
                for c in cands(name):
                    probes.append(sub(call[1], name, s=sfx, C=cexpr, c=c))
            else:
                probes.append(sub(call, name, s=sfx, C=cexpr).replace("@T@", twin).replace("@K@", twin[:-1]))
    items = [f"_probe(lambda: {p})" for p in probes]
    if not opts.get("no_vars"):
        items.append("_probe(lambda: _names(vars(o)))")
    items.append("_names(vars(q))")
    if not opts.get("lean"):
        items += ["_names(dir(o))", f"_names(dir({cexpr}))"]
        for c in cands(name):
            items.append(f"_probe(lambda: getattr(o, '{c}'))")
            items.append(f"hasattr({cexpr}, '{c}')")
    expr = "[" + ", ".join(items) + "]"
    row = {"id": f"pn621_{pid}__{sid}__{name_id(name)}", "expr": expr, "_setup": setup,
           "position": pid, "class_shape": sid, "name": name}
    reason = xfail_reason(pid, sid, name)
    if reason:
        row["_xfail"] = reason
    return row


def xfail_reason(pid, sid, name):
    """Rows that differ from CPython for a reason other than name mangling (each still runs and
    must still differ; see run.mjs). None for every other row."""
    # a `__`-prefixed name that is NOT mangled and does not end in `__`: the bare `__`, and every `__` name in a
    # class named only with underscores; its attribute read in value position is the raw JS read
    name = nfkc(name)
    # the bare `__` is a dunder as the mangling rule reads one (it ends with two underscores): never mangled,
    # and its attribute read in value position is the raw JS read, like a metadata dunder's
    raw = name == "__"
    dunder = name == "__x__"
    if pid in ("attr_unassigned_read", "attr_aug_missing", "attr_read_foreign_receivers",
               "attr_read_getattr_fallback", "attr_read_bound_function_attribute",
               "attr_read_data_descriptor") and raw:
        return ("reading a missing attribute whose name starts with two underscores and is not "
                "mangled gives None where CPython raises AttributeError")
    if pid in ("attr_aug_missing", "attr_read_bound_function_attribute") and dunder:
        return ("a missing dunder-named attribute reads None in an augmented assignment, and a bound method does "
                "not forward a dunder-named attribute to its function (any dunder name)")
    if pid == "attr_store_on_named_class" and (sid == "nested" or (raw and sid != "lead")):
        return ("a class attribute stored after class creation through an attribute expression naming the class "
                "(`Outer.K.a = v`), or under the bare `__`, is a plain property of the class object: instances do "
                "not see it (any name)")
    if pid == "attr_super_value":
        return ("a method read as a value through super() and kept in a local inside `try` fails at run time "
                "(`__pyChkLocal(...) is not a function`), and a bound method's `__name__` reads `bound <name>` "
                "(any name)")
    if pid.endswith("_classm") and pid.startswith("descr_"):
        return ("a compiled classmethod read through its class is the one unbound function: `C.cm is C.cm`, and "
                "stored in another class it is bound again like a plain function (any name)")
    if pid in ("seq_static_then_prop", "seq_classm_then_prop") and sid == "sub":
        return ("a staticmethod / classmethod of a subclass whose base has a property of the same name: the "
                "instance forwarder is assigned through the base's setter and class creation raises (any name)")
    if pid == "import_alias" and sid == "fwunder" and name == "__":
        return ("a method-local import alias spelled like a module-level class whose name is not capitalised "
                "(`class k:` ... `import math as k`, here both `__`) makes a call of the class a plain call "
                "(`k()` without `new`) (any such name)")
    if pid.startswith(("descr_prop_", "descr_propval_")) and pid.endswith(("_methdescr", "_propobj")) and not (
            pid.startswith("descr_propval_") and dunder):
        return ("a builtin method descriptor called with no argument raises another TypeError text, and a "
                "property object is a record (`'property' object is not callable`, its repr) (any name)")
    if pid.startswith("descr_classval_") and pid.endswith(("_datadescr", "_intdescr", "_staticm", "_methdescr")) and raw:
        return ("a descriptor stored in the class under a name that starts with two underscores and is not mangled "
                "is read raw through an instance, where CPython applies its `__get__`")
    if pid.startswith("descr_classval_") and pid.endswith(("_pyfunc", "_lambda", "_unbound")) and raw:
        return ("a function stored in the class under a name that starts with two underscores and is not mangled "
                "is read raw (unbound) through an instance, where CPython binds it")
    if (pid.startswith("descr_classval_") and pid.endswith(("_boundm", "_builtin", "_cls", "_bclassm", "_propobj",
                                                             "_methdescr"))
            or pid.startswith("descr_propval_")) and dunder:
        return ("a class-body value under a dunder name (a property() value included) is installed as a protocol "
                "slot, not as a class attribute (any dunder name)")
    if (pid == "property_object_through_class" or pid.startswith("descr_prop_")) and raw:
        return ("reading a name that starts with two underscores and is not mangled is the raw read, which gives None "
                "for a property read through its class (the property object in CPython)")
    if pid in ("descr_prop_unbound", "descr_propval_unbound"):
        return ("a compiled method read through its class and called with no argument runs, where CPython raises "
                "TypeError (missing self) (any name)")
    if pid == "classmethod_value_through_class":
        return ("a classmethod read as a VALUE through its own class object is unbound (`f = C.m; f()` sees "
                "cls None) (any name)")
    if pid == "local_undefined" and not mangled(name, sid).isascii():
        return "the NameError message of a non-ASCII name is the JavaScript ReferenceError text (any such name)"
    return None


def mangled(name, sid):
    """The spelling `name` has inside the innermost class of class shape `sid` (CPython's `_Py_Mangle`)."""
    cls = {"single": "K", "sub": "K", "nested": "K", "lead": "__Lead", "under": "___", "uni": "é",
           "fwk": "K", "fwunder": "__", "fwlead": "__Lead", "decomp": "é"}[sid]
    name = nfkc(name)
    stripped = cls.lstrip("_")
    if not name.startswith("__") or name.endswith("__") or not stripped:
        return name
    return "_" + stripped + name


def name_id(name):
    return dict((n, i) for i, n in NAME_SHAPES)[name]


# The shapes whose spelling is not its NFKC normal form. The rule that reads them is applied by ONE
# function to every identifier (the lexer's normalisation, then the pre-pass's `mangle`), so these
# shapes are crossed with one position per identifier KIND the pre-pass rewrites and per reader of
# its result (NFKC_POSITIONS), and in full with each other; every other shape is crossed with
# every position.
NFKC_CLASS_SHAPES = {"fwk", "fwunder", "fwlead", "decomp"}
NFKC_NAME_SHAPES = {"fwx2", "fwund", "fwdunder"}
NFKC_POSITIONS = {
    # attribute load / store / delete / augmented assignment, through the receiver and another object
    "attr_store_load", "attr_other_object", "attr_unassigned_read", "attr_del", "attr_augassign",
    "attr_in_listcomp", "attr_in_nested_def", "attr_subclass_reads_base",
    # class-body names, definitions and their metadata
    "class_attr", "class_attr_read_in_body", "slots_entry", "method_def", "method_arity_message",
    "staticmethod_def", "classmethod_def", "property_setter", "nested_class_private_name",
    "nested_class_innermost", "method_metadata_through_instance",
    # locals, global / nonlocal, parameters, binding statements
    "local_name", "local_undefined", "global_write", "nonlocal_write", "listcomp_target", "except_as",
    "match_capture", "import_alias", "param_kwonly", "param_missing_message", "call_keyword_name",
    # the positions that are NOT identifiers, and code outside the class
    "setattr_string", "getattr_string", "delattr_string", "outside_function_read",
    # successive definitions of one binding, descriptor results, the numeric kernel
    "dup_observed_between", "dup_coroutine", "seq_prop_def_keep_def", "seq_def_then_prop_setter_deleter",
    "seq_static_prop_classm", "seq_static_then_prop", "seq_setter_on_non_property", "descr_prop_pyfunc", "descr_prop_datadescr",
    "descr_classval_pyfunc", "numeric_kernel_private_call",
}


def in_product(position, shape, name_id_):
    if shape[0] in NFKC_CLASS_SHAPES or name_id_ in NFKC_NAME_SHAPES:
        return position[0] in NFKC_POSITIONS
    return True


def main():
    assert NFKC_POSITIONS <= {p[0] for p in POSITIONS}, NFKC_POSITIONS - {p[0] for p in POSITIONS}
    out = []
    for position in POSITIONS:
        for shape in CLASS_SHAPES:
            for nid, name in NAME_SHAPES:
                if not in_product(position, shape, nid):
                    continue
                row = build(position, shape, name)
                ns = {}
                exec(row["_setup"], ns)  # a CPython error here is a generator bug
                eval(row["expr"], ns)
                out.append(row)
    ids = [r["id"] for r in out]
    assert len(set(ids)) == len(ids)
    dest = pathlib.Path(__file__).with_name("corpus.d") / "private_names_621.json"
    dest.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    xfails = [r["id"] for r in out if "_xfail" in r]
    # the ratchet: this corpus's row count and pinned rows in corpus.d/MANIFEST.json
    manifest_path = dest.with_name("MANIFEST.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["corpora"][dest.name] = {"rows": len(out), "skips": [], "xfails": xfails}
    manifest_path.write_text(json.dumps(manifest, indent=1, ensure_ascii=False) + "\n", encoding="utf-8",
                             newline="\n")
    plain = sum(1 for s in CLASS_SHAPES if s[0] not in NFKC_CLASS_SHAPES) \
        * sum(1 for n in NAME_SHAPES if n[0] not in NFKC_NAME_SHAPES)
    print(f"{len(xfails)} xfail rows (written to corpus.d/MANIFEST.json)")
    print(f"{len(out)} rows = {len(POSITIONS)} positions x {plain} shape pairs + {len(NFKC_POSITIONS)} positions x "
          f"{len(CLASS_SHAPES) * len(NAME_SHAPES) - plain} normal-form shape pairs -> {dest} "
          f"(python {sys.version.split()[0]})")


if __name__ == "__main__":
    main()
