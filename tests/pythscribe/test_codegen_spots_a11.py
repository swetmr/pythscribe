"""A.11 batch 3 — the S-sized codegen/lexer root classes, pinned through the SHIPPED compiler.

Plan: `plans/A11_ZERO_DIVERGE_PLAN.md` §2.1 — C2 (#535), C3/C4 (#547), C5/C9 (#545), C6/C10 (#541),
C7 (#525), C8 (#606), C12 (#548), C13 (#607), C14 (#608). One SPOT per class: a small program that
exercises the class's exact divergence, driven through `pyths run` (compile + node) and compared
LIVE against CPython 3.14's stdout — a differential, never a recorded value.

Paired control: every SPOT is RED on the pre-batch compiler (main f161643a prints the wrong value,
drops the statement, or throws) and GREEN on this branch. The r1 rows (review `reviews/
a11_batch3_r1_opus.md`: B1 instance rows in C9/C8, the C10 await/yield SPOT, the C8 with-as SPOT) are
also RED on the batch commit dab7447f. The `M-*` SPOTs pin the A.11 M batch
(C1, R25, R23, C11, R2, R19, #545): each is RED on main 2ac7924d and GREEN on fix/a11-m. Not covered: the arms
listed in `./corpus/backlog_v0.2.11.md`
(for/comprehension-target unpack arity, call-spread message text, `\\N{...}` in str literals,
method-decorator order).

Env: PYTHSCRIBE_PYTHS (the compiler; otherwise `pythscribe.build.find_pyths`), PYTHS_ORACLE_PYTHON
(the CPython 3.14 oracle; default `py -3.14` on Windows), node on PATH. PYTHSCRIBE_REQUIRE_ORACLE=1
turns a missing prerequisite into a failure (conftest.gate).
"""
from __future__ import annotations

import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import gate, gate_node
from pythscribe.build import BuildError, find_pyths

BS = chr(92)  # a literal backslash, kept out of the source text so no layer re-decodes `\\uXXXX`


def _pyths() -> Path:
    try:
        return find_pyths()
    except BuildError as e:
        gate(False, f"pyths compiler required ({e})")
        raise  # unreachable


def _oracle() -> list[str]:
    raw = os.environ.get("PYTHS_ORACLE_PYTHON") or ("py -3.14" if sys.platform == "win32" else "python3.14")
    cmd = [raw] if Path(raw).is_file() else shlex.split(raw)
    try:
        v = subprocess.run([*cmd, "-c", "import sys; print(sys.version_info[0], sys.version_info[1])"],
                           capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        gate(False, f"CPython 3.14 oracle required (PYTHS_ORACLE_PYTHON={raw!r}: {e})")
        raise  # unreachable
    gate(v.returncode == 0 and v.stdout.split() == ["3", "14"],
         f"CPython 3.14 oracle required (PYTHS_ORACLE_PYTHON={raw!r} answered {v.stdout!r} {v.stderr[-200:]!r})")
    return cmd


def _run(argv: list[str], cwd: Path) -> subprocess.CompletedProcess:
    env = os.environ | {"PYTHS_NO_CACHE": "1", "PYTHONIOENCODING": "utf-8", "PYTHONHASHSEED": "0"}
    return subprocess.run(argv, cwd=str(cwd), env=env, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=180)


def _norm(s: str) -> str:
    return s.replace("\r\n", "\n")


# class -> the SPOT program (bytes: C13 needs bare-CR line endings, which text mode would rewrite).
SPOTS: dict[str, bytes] = {
    # C2 (#535): class-body expression statements run at class creation, in body order, reading the
    # class namespace (an attribute assigned above resolves to the class; before it, the enclosing one).
    "C2-class-body-expr": (
        "x = 'module x'\n"
        "class A:\n"
        "    print('body runs; x before =', x)\n"
        "    x = 1\n"
        "    print('x after =', x)\n"
        "    y = x + 1\n"
        "    '''a docstring stays inert'''\n"
        "    def m(self):\n"
        "        return self.y\n"
        "print(A.y, A().m(), x)\n"
    ).encode(),
    # C3 (#547): decorator expressions evaluate top-to-bottom BEFORE the def/class, then apply bottom-up.
    "C3-decorator-order": (
        "def d(tag):\n"
        "    print('make', tag)\n"
        "    def deco(f):\n"
        "        print('apply', tag)\n"
        "        return f\n"
        "    return deco\n"
        "@d(1)\n@d(2)\ndef f():\n    return 3\n"
        "print(f())\n"
        "@d('c1')\n@d('c2')\nclass C:\n    pass\n"
        "print(C.__name__)\n"
    ).encode(),
    # C4 (#547): a top-level comma in a replacement field is a tuple (`=` debug keeps the verbatim text).
    "C4-fstring-tuple": "x = 1\nprint(f'{x,=}', f'{x, 2}', f'{1,=}', f'{x, 2=}')\n".encode(),
    # C5 (#545): `assert t, m` raises AssertionError(m): str(e) is str(m), args is (m,).
    "C5-assert-message": (
        "try:\n    assert False, (3,)\nexcept AssertionError as e:\n    print(str(e), e.args)\n"
        "try:\n    assert False, [1, 'a']\nexcept AssertionError as e:\n    print(str(e), e.args)\n"
        "try:\n    assert [], 'empty list is falsy'\nexcept AssertionError as e:\n    print(e)\n"
        "try:\n    assert False\nexcept AssertionError as e:\n    print(repr(e), e.args)\n"
    ).encode(),
    # C6 (#541): __exit__ receives (type(exc), exc, tb) — the type is the exception CLASS. (`tb` is
    # not compared: the JS lowering passes None where CPython passes a traceback object; backlog.)
    "C6-with-exit-type": (
        "class CM:\n    def __enter__(self):\n        return self\n"
        "    def __exit__(self, t, v, tb):\n        print('exit', t, repr(v), t is type(v))\n        return True\n"
        "with CM():\n    raise ValueError('boom')\n"
        "with CM():\n    pass\n"
    ).encode(),
    # C7 (#525): mapping-pattern VALUE sub-patterns are tested, not key presence only.
    "C7-match-mapping-values": (
        "def h(cmd):\n    match cmd:\n"
        "        case {'action': 'quit'}:\n            return 'quitting'\n"
        "        case {'action': 'move', 'x': x, 'y': y}:\n            return f'moving to ({x}, {y})'\n"
        "        case {'action': action}:\n            return f'unknown action: {action}'\n"
        "        case _:\n            return 'invalid command'\n"
        "print(h({'action': 'quit'}), h({'action': 'move', 'x': 10, 'y': 20}), h({'action': 'jump'}),"
        " h({'x': 1}), h(3))\n"
    ).encode(),
    # C8 (#606): sequence-unpack arity for every assignment target shape.
    "C8-unpack-arity": (
        "def t(f):\n    try:\n        f()\n        print('ok')\n"
        "    except Exception as e:\n        print(type(e).__name__, e)\n"
        "def u1():\n    a, b, c = range(2)\n"
        "def u2():\n    a, b, c = [1, 2, 3, 4]\n"
        "def u3():\n    a, *b, c = (30,)\n"
        "def u4():\n    a, b = 5\n"
        "def u5():\n    (a, (b, c)) = [1, (2, 3, 4)]\n"
        "def u6():\n    a, b = 'abc'\n"
        "def u7():\n    a, b, *c = range(1)\n"
        "def u8():\n    [a, b] = {1: 2, 3: 4}\n    print(a, b)\n"
        "def u9():\n    a, *b, c = range(5)\n    print(a, b, c)\n    a, *b = [1, 2, 3]\n    print(a, b)\n"
        "    *a, b = (1,)\n    print(a, b)\n    (a, (b, c)), d = [1, (2, 3)], 4\n    print(a, b, c, d)\n"
        # r1-B1: a user instance (with attributes, so a wrong answer is non-empty) is NOT a dict.
        "class P:\n    def __init__(self):\n        self.a = 1\n        self.b = 2\n"
        "def u10():\n    a, b = P()\n"
        "a, b = 1, 2\n"
        "for f in (u1, u2, u3, u4, u5, u6, u7, u8, u9, u10):\n    t(f)\n"
        "a, b = b, a\n"
        "print(a, b)\n"
    ).encode(),
    # C9 (#545): star-unpack of a non-iterable in a display raises CPython's TypeError text.
    "C9-star-spread-text": (
        "a = range(3)\nc = range(8, 10)\nx = 2.0\n"
        "def t(f):\n    try:\n        print(f())\n"
        "    except Exception as e:\n        print(type(e).__name__, e)\n"
        "t(lambda: ((*a, 5, *c), [*a, 5, *c], {*a, 5}, {'k': 1, **{'j': 2}}))\n"
        "t(lambda: (*a, *x, *c))\n"
        "t(lambda: [*x])\n"
        "t(lambda: {*x})\n"
        "t(lambda: {'a': 1, **x})\n"
        # r1-B1 (review blocker): a non-iterable user INSTANCE (with attributes, so a wrong answer is a
        # non-empty list of attribute names) in every Python-iteration authority — the display spreads
        # (`__pyStarIter`), the set display / `for` / `sorted` (`pyForIter`), a comprehension (`pySeq`),
        # `zip` (`__pyElemsIter`) — raises CPython's TypeError; a plain-object dict still iterates keys.
        "class P:\n    def __init__(self):\n        self.a = 1\n        self.b = 2\n"
        "d = {'a': 1, 'b': 2}\n"
        "t(lambda: [*P()])\n"
        "t(lambda: (*P(),))\n"
        "t(lambda: {*P()})\n"
        "def f1():\n    for k in P():\n        pass\n"
        "def f2():\n    return [k for k in P()]\n"
        "def f3():\n    return list(zip(P(), [1]))\n"
        "def f4():\n    return sorted(P())\n"
        "t(f1)\nt(f2)\nt(f3)\nt(f4)\n"
        "t(lambda: ([*d], (*d,), sorted({*d}), [k for k in d], list(zip(d, [1, 2]))))\n"
    ).encode(),
    # C10 (#541): every operand of a BoolOp is truth-tested ONCE — test position (jump form) and the
    # value-position chain / mixed nesting (r1-B2: the inline temp jump form, `emit_boolop_value`).
    # The last row: a comprehension FILTER is a test position (Python truthiness; r1 adjacent).
    "C10-boolop-once": (
        "class B:\n    def __init__(self, v):\n        self.v = v\n        self.n = 0\n"
        "    def __bool__(self):\n        self.n += 1\n        assert self.n == 1, 'double __bool__'\n"
        "        return self.v\n"
        "y = (B(False) and False and True and False)\nprint(type(y).__name__)\n"
        "if (B(True) or False or True or False):\n    print('if ok')\n"
        "assert B(True) or False\n"
        "while B(False) and False:\n    pass\n"
        "if not (B(False) and B(True)):\n    print('not ok')\n"
        "assert (B(False) and False or False) == False\n"
        "print('done', (B(True) and 5) or 7, (B(False) and 5) or 7, B(True) and B(True) and 9)\n"
        "print([x for x in ([], [1], {}, {'k': 1}, 0.0, 'a') if x and x], len([x for x in ([], B(True)) if x]))\n"
        "print(len([x for x in [[], [1]] for y in [[], [2]] if x if y]))\n"
    ).encode(),
    # C10 r1-B2 (#541): an `await` / `yield` OPERAND of a value-position `and`/`or` — a thunk cannot hold
    # one (main: JS SyntaxError), the inline temp jump form can. The generator half drives `.send()` so
    # the yield inside the chain is observed; the async half runs under `asyncio.run`.
    "C10-boolop-await-yield": (
        "import asyncio\n"
        "def g():\n    x = yield 1\n    y = x and (yield 2) and [3]\n    print('y', y)\n"
        "    z = (yield 4) or (yield 5) or [6]\n    print('z', z)\n"
        "it = g()\nprint(next(it))\nprint(it.send([1]))\nprint(it.send([7]))\nprint(it.send([]))\n"
        "try:\n    it.send(None)\nexcept StopIteration:\n    print('done')\n"
        "async def fa(v):\n    return v\n"
        "async def main():\n"
        "    a = (await fa([])) and (await fa([1]))\n"
        "    b = (await fa([1])) and (await fa([2])) and (await fa({}))\n"
        "    c = (await fa([])) or (await fa({})) or (await fa([3]))\n"
        "    d = ((await fa([1])) and (await fa([]))) or (await fa('d'))\n"
        "    print(a, b, c, d)\n"
        "asyncio.run(main())\n"
    ).encode(),
    # C10 r2-B3 (#541): a RE-ENTRANT truth test — `__bool__` runs a lambda / generator expression /
    # comprehension / nested def that itself evaluates a value-position `and`/`or` — must not clobber the
    # deciding value of the chain whose `pyBool` window is open. Every FRAME owns its own temp
    # (`frame_boolop_decl`): module-level lambda (p_bo3), in-def lambda (p_bo4), module-level genexp
    # drained from `__bool__` (p_bo5), list/dict/set comprehensions (fast path and loop path, with a
    # filter), and a nested def / closure + in-def genexp + lambda-with-comprehension. RED on 350af788
    # (`0` where CPython prints `W`), GREEN on the r2 fix.
    "C10-boolop-reentrant-frames": (
        "check = lambda s: bool(s.x or s.y)\n"
        "class W:\n    def __init__(self, x, y):\n        self.x = x\n        self.y = y\n"
        "    def __bool__(self):\n        return check(self)\n"
        "    def __repr__(self):\n        return 'W'\n"
        "w = W(0, 7)\nprint(w or 5)\nprint([w] and w or 3)\n"
        "def in_def():\n    chk = lambda s: bool(s.x or s.y)\n"
        "    class V:\n        def __init__(self, x, y):\n            self.x = x\n            self.y = y\n"
        "        def __bool__(self):\n            return chk(self)\n"
        "        def __repr__(self):\n            return 'V'\n"
        "    v = V(0, 7)\n    print(v or 5)\n    print(v and 'yes' or 'no')\n"
        "in_def()\n"
        "class S:\n    def __init__(self, x, y):\n        self.x = x\n        self.y = y\n"
        "items = [S(0, 7), S(0, 8), S(0, 9), S(0, 10)]\n"
        "gen = (s.x or s.y for s in items)\n"
        "class G:\n    def __bool__(self):\n        return next(gen) > 0\n"
        "    def __repr__(self):\n        return 'G'\n"
        "g = G()\nprint(g or 5)\nprint(g and 'yes' or 'no')\n"
        "class F:\n    def __init__(self, f):\n        self.f = f\n"
        "    def __bool__(self):\n        return self.f()\n"
        "    def __repr__(self):\n        return 'F'\n"
        "f1 = F(lambda: bool([s.x or s.y for s in items][0]))\n"
        "f2 = F(lambda: bool({s.y: (s.x or s.y) for s in items}[7]))\n"
        "f3 = F(lambda: bool(sum({(s.x or s.y) for s in items})))\n"
        "f4 = F(lambda: bool([(s.x or s.y) for s in items for _ in [0]][0]))\n"
        "f5 = F(lambda: bool([(s.x or s.y) for s in items if s.y and s][0]))\n"
        "print(f1 or 5, f2 or 5, f3 or 5, f4 or 5, f5 or 5)\n"
        "def outer():\n"
        "    def inner(s):\n        return bool(s.x or s.y)\n"
        "    class N:\n        def __bool__(self):\n            return inner(items[0])\n"
        "        def __repr__(self):\n            return 'N'\n"
        "    n = N()\n"
        "    ig = (s.x or s.y for s in items)\n"
        "    class IG:\n        def __bool__(self):\n            return next(ig) > 0\n"
        "        def __repr__(self):\n            return 'IG'\n"
        "    igo = IG()\n"
        "    k = lambda s: bool([(s.x or s.y) for _ in [0]][0])\n"
        "    class K:\n        def __bool__(self):\n            return k(items[1])\n"
        "        def __repr__(self):\n            return 'K'\n"
        "    kk = K()\n"
        "    print(n or 5, igo or 5, kk or 5, (n and igo) or 6, [n] and kk or 3)\n"
        "outer()\n"
    ).encode(),
    # C8 r1-S1 (#606): the `with … as (a, b)` STORE runs under the `__exit__` protection — a wrong-arity
    # `__enter__` result calls `__exit__(ValueError, …)` and then propagates (main: no error at all;
    # dab7447f: the ValueError but no `__exit__` call). The bindings outlive the statement.
    "C8-with-as-under-exit": (
        "class CM:\n    def __init__(self, r):\n        self.r = r\n"
        "    def __enter__(self):\n        return self.r\n"
        "    def __exit__(self, t, v, tb):\n        print('exit', t.__name__ if t else None, v)\n"
        "        return False\n"
        "try:\n    with CM((1, 2, 3)) as (a, b):\n        print('body', a, b)\n"
        "except ValueError as e:\n    print('caught', e)\n"
        "with CM((1, 2)) as (a, b):\n    print('body', a, b)\n"
        "print('after', a, b)\n"
        "with CM(5) as f:\n    print('body', f)\n"
        "print('after', f)\n"
        "def g():\n    with CM([1, 2]) as (p, q):\n        print('body', p, q)\n    print('after', p, q)\n"
        "    with CM('x') as s:\n        pass\n    return s\n"
        "print(g())\n"
    ).encode(),
    # C12 (#548): a `from <stdlib> import *` name that is tag-shaped ([a-z][a-z0-9]*, the psx tag test in
    # emit.rs `is_unbound_psx_tag`) is bound. (`rect`, the SVG tag of the original witness, is a LINC eviction
    # on main -- `LINC:A:cmath.rect` -- so the admitted, equally tag-shaped `polar` / `phase` carry the SPOT.)
    "C12-star-import-tag-name": (
        "from cmath import *\n"
        "r = polar(2j)\n"
        "print(round(r[0]), round(r[1], 5), round(phase(1 + 1j), 5))\n"
    ).encode(),
    # C13 (#607): a bare CR is a line terminator (CR-only file; CR inside a triple-quoted literal).
    "C13-bare-cr-newline": b"# cr-only file\rx = 1\rif x:\r    y = x + 1\rprint(repr('''a\rb'''), x, y)\r",
    # C14 (#608): `\u`/`\U`/`\N{}` are not escapes in a bytes literal; the shared escapes still are.
    "C14-bytes-unicode-escape": (
        "print(repr(b'" + BS + "u1234'), len(b'" + BS + "u1234'), repr(b'" + BS + "U00012345'),"
        " repr(b'" + BS + "N{BULLET}'), repr(b'" + BS + "x41" + BS + "101" + BS + "n'), repr('" + BS + "u1234'))\n"
    ).encode(),
    # A.11 M batch C1 (#510): a read of a deleted / never-bound / handler-unbound local, module or
    # closure name raises CPython's UnboundLocalError / NameError (main: printed None or leaked the JS ReferenceError).
    "M-C1-unbound-name-reads": """def f():
    x = 1
    del x
    try:
        print(x)
    except UnboundLocalError as e:
        print("ULE", e)
f()
g = 5
del g
try:
    print(g)
except NameError as e:
    print("NE", e)
try:
    raise ValueError("v")
except ValueError as err:
    pass
try:
    print(err)
except NameError as e:
    print("NE2", e)
def outer():
    a = 1
    def inner():
        nonlocal a
        del a
    inner()
    try:
        return a
    except NameError as e:
        return "free " + type(e).__name__
print(outer())
def h(flag):
    if flag:
        y = 1
    return y
try:
    h(False)
except UnboundLocalError as e:
    print("ULE2", e)
""".encode(),
    # A.11 M batch R25 (#514): CPython's arity TypeErrors from ONE prologue + ONE binder; the trailing-
    # defaults count travels on every metadata writer (def, method, @dataclass constructor, lambda).
    "M-R25-user-callable-arity": """from dataclasses import dataclass
def f(x, y=2):
    return x + y
for call in (lambda: f(), lambda: f(1, 2, 3), lambda: f(1, z=3), lambda: f(y=1)):
    try:
        call()
    except TypeError as e:
        print("TE", e)
def k(a, *, b):
    return a + b
try:
    k(1, 2)
except TypeError as e:
    print("TE", e)
try:
    k(1)
except TypeError as e:
    print("TE", e)
class C:
    pass
try:
    C(1)
except TypeError as e:
    print("TE", e)
@dataclass
class A:
    n: int = 2
@dataclass
class B(A):
    p: int = 1
    q: int = 3
print(B(q=5), B(), B(7, q=0))
lam = lambda x, y=[]: (x, y)
print(lam(1), lam(x=2), lam(3, 4), lam(4, y=5))
""".encode(),
    # A.11 M batch R23 (#541): a method reached through the CLASS is a plain function; a class body
    # reads a later-bound name from the module (LOAD_NAME), never the enclosing local.
    "M-R23-class-scope": """class A:
    def method():
        return "selfless"
    def m(self, v):
        return ("m", v)
print(A.method(), A.m(A(), 1), A.m.__name__, A.m.__qualname__)
x = "global"
def outer():
    x = "local"
    class K:
        y = x
        x = "class"
        z = x
    return K.y, K.z
print(outer())
""".encode(),
    # A.11 M batch C11 (#540/#541): class-attribute callables (lambda binds self, a class constructs,
    # through ANY receiver incl. `self`), builtin exception classes as values, `raise <class value>`.
    "M-C11-class-values": """class Inner:
    def __init__(self, v):
        self.v = v
class A:
    f2 = lambda self, x: ("lam", x)
    In = Inner
    def run(self):
        return self.In(4).v, self.f2(5)
    def mk(self):
        return self.Nested(9).w
    class Nested:
        def __init__(self, w):
            self.w = w
a = A()
print(a.f2(1), a.In(2).v, a.run(), a.mk())
def get():
    return ValueError
E = get()
print(E, E("x"), repr(E("y")))
try:
    raise get()
except ValueError as e:
    print("caught", repr(e))
class MyE(Exception):
    pass
try:
    raise MyE
except MyE as e:
    print("my", type(e).__name__)
""".encode(),
    # A.11 M batch R2 (#541): `==`/`!=` call the TYPE's dunders (identity is no shortcut for `x == x`,
    # but is for container elements), NotImplemented passes to the reflected side, `in` truth-tests
    # `__contains__`, an instance attribute does not shadow the class dunder, the in-place dunders,
    # `__mro__` is a tuple.
    "M-R2-rich-comparison-protocol": """class Cud:
    def __eq__(self, other):
        print("__eq__ called")
        return True
c1 = Cud(); c2 = Cud()
c1 == c1
print(c1 != c1, c1 != c2)
print([c1] == [c1], c1 in [c1], c1 in [c2])
class E:
    def __eq__(self, o):
        return 123
print(E() == 1, 1 == E(), None == E(), [E()] == [E()])
class N:
    def __eq__(self, o):
        return NotImplemented
print(N() == N(), N() != N(), N() == 5)
class L:
    def __add__(self, o):
        return NotImplemented
class R:
    def __radd__(self, o):
        return "radd"
print(L() + R())
class S:
    def __add__(self, o):
        return "class add"
s = S()
s.__add__ = lambda o: "instance add"
print(s + 1, s.__add__(1))
class Con:
    def __contains__(self, k):
        return k
print(0 in Con(), 5 in Con(), Con().__contains__(0))
class IP:
    def __init__(self):
        self.v = 10
    def __ifloordiv__(self, o):
        self.v //= o
        return self
    def __ipow__(self, o):
        self.v **= o
        return self
ip = IP()
ip //= 3
ip **= 2
print(ip.v)
class T:
    pass
print(T.__mro__ == (T, object), type(T.__mro__).__name__, int.__mro__)
try:
    bool(NotImplemented)
except TypeError as e:
    print("TE", e)
""".encode(),
    # A.11 M batch R19 (#543): `range(...)` as a VALUE is a range (repr, type, isinstance, slicing to a
    # range, never equal to a list, immutable, no `+`/`*`), while list/tuple/sum/sorted/unpack keep working.
    "M-R19-range-object": """r = range(1, 10, 3)
print(r, type(r), type(r) is range, isinstance(r, range), isinstance(r, list), range)
print(list(r), tuple(r), len(r), 4 in r, 5 in r, r[-1], r[1:], r[::-1], sum(r), sorted(r, reverse=True))
print(r == range(1, 11, 3), r == [1, 4, 7], range(0) == range(5, 2), [1, 4, 7] == r, r != [1, 4, 7])
print(list(reversed(r)), [x * 2 for x in r], max(r), min(r), str(r), repr(range(-3)), range(2, 2))
a, *b = r
print(a, b, type(b))
try:
    r[0] = 1
except TypeError as e:
    print("TE", e)
try:
    r[10]
except IndexError as e:
    print("IE", e)
try:
    del r[0]
except TypeError as e:
    print("TE", e)
try:
    print(range(3) + [1])
except TypeError as e:
    print("TE", e)
try:
    print(range(3) * 2)
except TypeError as e:
    print("TE", e)
print(r.index(7), r.count(4))
x = list(range(5))
x.append(9)
print(x, type(x))
print(range(10**3)[::100], range(5)[-2])
print(dict.fromkeys(range(3)), set(range(3)), " ".join(map(str, range(3))))
""".encode(),
    # A.11 M batch #545: `except <class VALUE>` (a parameter, a tuple of values) matches through the
    # runtime matcher; `sys.exc_info()` / `sys.exception()` see the handled exception, also inside a
    # `finally` that runs while an exception propagates.
    "M-E545-dynamic-except-and-exc-info": """import sys
def scope(x, cls):
    try:
        x += 1
    except cls as e:
        print("caught", cls, repr(e))
    else:
        print("no exception")
scope(1, TypeError)
scope([1], TypeError)
def tup(cls):
    try:
        {}["k"]
    except (ValueError, cls) as e:
        print("tuple caught", type(e).__name__)
tup(KeyError)
tup(LookupError)
def bad(c):
    try:
        raise KeyError("q")
    except c:
        pass
try:
    bad(5)
except TypeError as e:
    print("TE", e)
print(sys.exc_info())
try:
    raise ValueError("h")
except ValueError:
    t, v, tb = sys.exc_info()
    print(t, repr(v), sys.exception() is v)
print(sys.exc_info(), sys.exception())
def fin():
    try:
        try:
            1 / 0
        finally:
            print("in finally", sys.exc_info()[0], repr(sys.exception()))
    except ZeroDivisionError:
        print("after", sys.exc_info()[:2])
fin()
print(sys.exc_info())
""".encode(),
    # A.11 M batch C11 (#540): `gen.throw(typ)` hands a `yield from` delegate's own `throw` the RAW
    # argument (a class stays a class); a non-exception `typ` is CPython's TypeError.
    "M-C11-gen-throw-raw-args": """class Iter:
    def __iter__(self):
        return self
    def __next__(self):
        return 1
    def throw(self, x):
        print('throw', x)
        return 456
def gen():
    yield from Iter()
g = gen()
next(g)
print(g.throw(123))
g = gen()
next(g)
print(g.throw(ZeroDivisionError))
def gen2():
    yield 1
g = gen2()
next(g)
try:
    g.throw(123)
except TypeError as e:
    print("TE", e)
""".encode(),
    # ---- A.11 M batch r1 (review reviews/a11_mbatch_r1_fable.md) — each RED on branch head 4b578bf6
    # (B1 regression) or on main 2ac7924d (B2/B3/K1/S1/S2/S3/S5), GREEN on the r1 fix.
    # B1 (C11 x R25): a class-body ALIAS of a compiled method (`g = f`, `__str__ = __repr__`) is the
    # same method -- bound once through an instance, the Python function `X.f` is through the class
    # (one identity), inherited through a subclass's class object, statics/classmethods untouched.
    "M-r1-B1-class-body-method-alias": """class X:
    def f(self): return "f"
    g = f
    def __repr__(self): return "X!"
    __str__ = __repr__
    def v(self, *a): return ("v", a)
    w = v
x = X()
print(x.g(), str(x), repr(x), f"{x}", x.w(1, 2), X.g(x), X.f(x))
print(X.g is X.f, X.g == X.f, x.g == x.f, X.g.__name__, X.g.__qualname__)
class P:
    def __init__(self, v): self.v = v
    def getX(self): return self.v
    def setX(self, v): self.v = v * 10
    x = property(getX, setX)
    def lt(self, o): return self.v < o.v
    __lt__ = lt
    def items(self, *a): return ("items", self.v, a)
    alias = items
    def __iter__(self):
        yield self.v
        yield self.v + 1
    each = __iter__
    @staticmethod
    def st(a): return ("st", a)
    @classmethod
    def cm(cls): return cls.__name__
class Q(P):
    def items(self, *a): return ("Q.items", a)
p = P(3)
p.x = 4
print(p.x, sorted([P(3), P(1), P(2)])[0].v, p.alias(1, 2), Q(5).alias(7), Q(5).items(1), list(p.each()))
print(P.st(1), p.st(2), Q(1).st(3), Q.st(4), P.cm(), Q.cm(), Q(1).cm())
print(P.alias(p, 9), P.alias is P.items, Q.alias is P.items, Q.alias(Q(2)))
""".encode(),
    # B2 (R23): a `global` / `nonlocal` name in a class body is NEVER a class attribute -- assign,
    # aug-assign, tuple element, del, for target, walrus, import, def and class all store through the
    # declaration (module scope; one and two enclosing functions).
    "M-r1-B2-class-body-outer-binders": """def make():
    v = 1
    a = 0
    i = -1
    class D:
        nonlocal v, a, i
        v = 2
        w = v
        a, b = 5, 6
        for i in range(2): pass
        v += 10
    return v, D.w, a, D.b, i, hasattr(D, "v"), hasattr(D, "a")
print(make())
G = 5
H = 1
class E:
    global G, H, fn, CC, ww, math
    G = 7
    H += 3
    def fn(): return "fn"
    class CC: pass
    if (ww := 9): pass
    import math
print(G, H, fn(), CC.__name__, ww, math.floor(2.5), [hasattr(E, n) for n in ("G", "H", "fn", "CC", "ww", "math")])
K = 1
class Q:
    global K
    del K
try:
    K
except NameError as e:
    print("NE", e, hasattr(Q, "K"))
def two():
    v = 1
    def mid():
        class D:
            nonlocal v
            for v in range(3): pass
            v += 100
        return v
    return mid(), v
print(two())
def late():
    def b():
        class D:
            nonlocal w
            w = 5
    w = 1
    b()
    return w
print(late())
def nested():
    class S:
        global gx
        gx = "set"
    class T:
        global CN
        class CN: pass
    return hasattr(S, "gx"), hasattr(T, "CN")
print(nested(), gx, CN.__name__)
""".encode(),
    # B3 (R19): ONE immutability authority -- every list method name is AttributeError on a range
    # (call AND value read, also through a dynamic getattr), stores / in-place ops raise, a range has
    # start/stop/step, no ordering, is not JSON, and `list(range)` stays a mutable list.
    "M-r1-B3-range-immutable": """import json
r = range(5)
for m in ["append", "extend", "insert", "pop", "remove", "clear", "sort", "reverse", "copy"]:
    try:
        getattr(r, m)
        print(m, "has")
    except AttributeError as e:
        print(m, e)
for f in (lambda: r.append(99), lambda: r.pop(), lambda: r.sort(), lambda: r.reverse()):
    try:
        f()
    except AttributeError as e:
        print("AE", e)
print(r, len(r), list(r), r[1:], r.start, r.stop, r.step, range(1, 10, 3).step, r.index(3), r.count(2))
try:
    r.start = 0
except AttributeError as e:
    print("AE", e)
for f in (lambda: range(3) < range(4), lambda: range(3) >= range(4), lambda: json.dumps(range(3))):
    try:
        print(f())
    except TypeError as e:
        print("TE", e)
x = range(3)
for op in ("iadd", "imul", "setitem", "delitem", "setslice", "delslice"):
    try:
        if op == "iadd":
            x += [1]
        elif op == "imul":
            x *= 2
        elif op == "setitem":
            x[0] = 9
        elif op == "delitem":
            del x[0]
        elif op == "setslice":
            x[0:1] = [9]
        else:
            del x[0:2]
    except TypeError as e:
        print(op, type(e).__name__)
print(x, list(x))
import random, heapq, bisect
for f in (lambda: random.shuffle(range(4)), lambda: heapq.heapify(range(3)), lambda: heapq.heappush(range(3), 1)):
    try:
        f()
    except TypeError as e:
        print("TE", e)
try:
    bisect.insort(range(3), 1)
except AttributeError as e:
    print("AE", e)
y = list(range(3))
y.append(5)
y += [6]
print(y, type(y))
ys = [10, 9, 1]
getattr(ys, "so" + "rt")()
print(ys, hasattr(range(2), "rev" + "erse"), hasattr(ys, "rev" + "erse"))
""".encode(),
    # K1: an EMPTY `{}` / `dict()` reached through ANY expression (tuple element, `return {}`,
    # `self.m = {}`, `{**{}}`, a call argument, a comprehension element) holds a non-str key as that
    # key -- the plain object stringified it (`{'1': 2}`).
    "M-r1-K1-empty-dict-nonstr-keys": """d = {}
for i in range(3):
    d[i] = i * i
print(d)
def mk():
    return {}
e = mk()
e[1] = "a"
e[(1, 2)] = "t"
e[True] = "b"
print(e, len(e))
t = ({}, [])
t[0][1] = 2
t[1].append(3)
print(t, ({}, []))
class C:
    def __init__(self):
        self.m = {}
c = C()
c.m[5] = 1
c.m["5"] = 2
print(c.m)
f = {**{}}
f[2] = 3
print(f)
g = dict()
k = 7
g[k] = 1
print(g)
h = [{} for _ in range(2)]
h[0][1] = 1
print(h)
def use(x):
    x[3] = 4
    x.setdefault(9, [])
    x.update({10: 11})
    return x
print(use({}), use(dict()))
s = {"a": 1}
s[k] = 2
print(s)
rec = {}
rec["name"] = "n"
rec["id"] = 1
print(rec, {} == dict(), {} is {})
""".encode(),
    # S1: identity first with Object.is semantics (a NaN is identical to itself); `==` stays IEEE.
    "M-r1-S1-nan-identity": """nan = float("nan")
print(nan in [nan], [nan] == [nan], [nan].count(nan), [nan].index(nan), (nan,) == (nan,))
print(nan == nan, nan != nan, nan in {nan}, {"k": nan} == {"k": nan}, [1, nan] == [1, nan])
xs = [nan]
xs.remove(nan)
print(xs)
""".encode(),
    # S2: ONE binary special-method protocol with CPython's subclass priority (a subclass overriding
    # the reflected method is tried first), the same-type rule (no reflected call), NotImplemented.
    "M-r1-S2-reflected-subclass-priority": """class A:
    def __add__(self, o): return "A.add"
    def __radd__(self, o): return "A.radd"
    def __mul__(self, o): return "A.mul"
    def __or__(self, o): return "A.or"
    def __sub__(self, o): return NotImplemented
    def __mod__(self, o): return "A.mod"
class Sub(A):
    def __radd__(self, o): return "Sub.radd"
    def __rmul__(self, o): return NotImplemented
    def __ror__(self, o): return "Sub.ror"
    def __rmod__(self, o): return "Sub.rmod"
class Same(A):
    pass
print(A() + Sub(), Sub() + A(), A() + Same(), A() * Sub(), A() | Sub(), A() % Sub(), 1 + A(), A() + 1)
class R:
    def __radd__(self, o): return "R.radd"
    def __rsub__(self, o): return "R.rsub"
try:
    R() + R()
except TypeError as e:
    print("TE", e)
print(1 + R(), A() - R())
class S(A):
    def __rsub__(self, o): return "S.rsub"
print(A() - S())
x = A()
x += Sub()
print(x)
""".encode(),
    # S3 (R25): the @dataclass generated `__init__` is arity-checked like every callee.
    "M-r1-S3-dataclass-arity": """from dataclasses import dataclass, field
@dataclass
class Pt:
    x: int
    y: int = 0
for f in (lambda: Pt(1, 2, 3), lambda: Pt(), lambda: Pt(1, z=2), lambda: Pt(1, 2, x=3), lambda: Pt(y=1)):
    try:
        print(f())
    except TypeError as e:
        print("TE", e)
print(Pt(1), Pt(1, 2), Pt(y=5, x=4))
@dataclass
class E:
    pass
try:
    E(1)
except TypeError as e:
    print("TE", e)
@dataclass
class L:
    items: list = field(default_factory=list)
    n: int = 3
print(E(), L(), L([1]), L(n=1))
try:
    L([1], 2, 3)
except TypeError as e:
    print("TE", e)
""".encode(),
    # S5 (C1 error KIND): a `global`-declared name unbound by `del` is the MODULE's -- NameError.
    "M-r1-S5-global-del-nameerror": """g = 1
def kill():
    global g
    del g
    try:
        print(g)
    except NameError as e:
        print(type(e).__name__, e)
kill()
try:
    print(g)
except NameError as e:
    print(type(e).__name__, e)
""".encode(),
    # ---- A.11 M batch r3 (review reviews/a11_mbatch_r2_recheck_fable.md) -- each RED on 771ca8ae ----
    # B-r2-1/B-r2-2: a class-body method alias IS a prototype method (same callee, `this` binding, the
    # direct call path): assigning it through a SUBCLASS defines an own attribute on the subclass only;
    # a self-using function assigned onto a class later binds `self` through every receiver.
    "M-r3-B1-alias-is-a-method": """class X:
    def __init__(self): self.v = 5
    def f(self): return "f"
    g = f
    def __repr__(self): return "X()"
    __str__ = __repr__
class Sub(X): pass
Sub.g = lambda self: "sub-g" + str(self.v)
print(Sub().g(), X().g(), Sub.g(Sub()), X.g(X()), str(Sub()))
print(X.g is X.f, Sub.g is X.g, X().g.__name__, X.g.__name__, X().g == X().f)
X.g = lambda self: "x-g" + str(self.v)
print(X().g(), Sub().g(), X().f())
class Y:
    def f(self, *a): return ("f", a)
    h = f
class SubY(Y):
    def f(self, *a): return ("subf", a)
print(SubY().h(1, 2), Y().h(3), SubY.h(SubY(), 4), SubY().f(5))
X.k = lambda self: self.v * 2
Sub.f = lambda self: "sub-f" + str(self.v)
print(X().k(), Sub().k(), Sub().f(), X().f(), X().g())
""".encode(),
    # B-r2-3: a MODULE-level class block's `global` name is the module binding for EVERY binding
    # position (for / tuple-for / with-as / except-as / match capture / aug / walrus / del / import-as /
    # tuple assign); a comprehension target binds in its own scope; plus the function-level twins
    # (global + nonlocal) of the same positions.
    "M-r3-B2-module-class-global-binders": """class CM:
    def __enter__(self): return "entered"
    def __exit__(self, *a): return False
gf = None
ga = gb = None
gw = gm = gwal = ge = cx = gi = gp = None
gv = 10
gd = 1
class A:
    global gf, ga, gb
    for gf in [1, 2]: pass
    for ga, gb in [(1, 2), (3, 4)]: pass
print("for", gf, ga, gb, hasattr(A, "gf"), hasattr(A, "ga"))
class W:
    global gw
    with CM() as gw: pass
print("with", gw, hasattr(W, "gw"))
class EX:
    global ge
    try:
        raise ValueError("v")
    except ValueError as ge:
        pass
try:
    print("except", ge)
except NameError:
    print("except NameError", hasattr(EX, "ge"))
class M:
    global gm
    match 5:
        case gm: pass
print("match", gm, hasattr(M, "gm"))
class V:
    global gv
    gv += 1
print("aug", gv, hasattr(V, "gv"))
class Wa:
    global gwal
    (gwal := 7)
print("walrus", gwal, hasattr(Wa, "gwal"))
class D:
    global gd
    del gd
try:
    print("del", gd)
except NameError:
    print("del NameError", hasattr(D, "gd"))
class I:
    global gi, gp
    import math as gi
    from math import pi as gp
print("import", gi.pi, gp, hasattr(I, "gi"), hasattr(I, "gp"))
class C:
    global cx
    ys = [cx for cx in range(3)]
print("comp", cx, C.ys, hasattr(C, "cx"))
class T:
    global gt1, gt2
    gt1, gt2 = 5, 6
print("tuple", gt1, gt2, hasattr(T, "gt1"))
class FE:
    global gfe
    for gfe in []: pass
try:
    print("for-empty", gfe)
except NameError:
    print("for-empty NameError", hasattr(FE, "gfe"))
qf = qa = qb = qw = qm = qi = qc = None
qv = 10
def outer():
    nf = na = nb = nw = nm = ni = nc = nwal = None
    nv = 10
    nd = 1
    class A2:
        nonlocal nf, na, nb, nw, nm, nv, ni, nc, nwal
        global qf, qa, qb, qw, qm, qv, qi, qc
        for nf in [1, 2]: pass
        for na, nb in [(1, 2), (3, 4)]: pass
        for qf in [1, 2]: pass
        for qa, qb in [(1, 2), (3, 4)]: pass
        with CM() as nw: pass
        with CM() as qw: pass
        match 5:
            case nm: pass
        match 6:
            case qm: pass
        nv += 1
        qv += 1
        (nwal := 8)
        import math as ni
        import math as qi
        ys = [nc for nc in range(3)]
        zs = [qc for qc in range(3)]
    class B2:
        nonlocal nd
        del nd
    try:
        print("n-del", nd)
    except NameError:
        print("n-del NameError")
    print("n", nf, na, nb, nw, nm, nv, nwal, ni.pi, nc, A2.ys, [hasattr(A2, x) for x in ("nf", "na", "nw", "nm", "nv", "ni", "nc", "nwal")])
    print("q", qf, qa, qb, qw, qm, qv, qi.pi, qc, A2.zs, [hasattr(A2, x) for x in ("qf", "qa", "qw", "qm", "qv", "qi", "qc")])
outer()
""".encode(),
    # B-r2-4: ONE plain-object-dict key authority -- a non-str key (int / bool / float / tuple / None)
    # can never be present in a str-keyed dict: every READ reports it absent (KeyError / False / the
    # default), never the stringified entry; ChainMap's probes and its implicit empty dict likewise.
    "M-r3-K1-plain-dict-nonstr-key-absent": """d = {}
d["1"] = "one"
d["True"] = "t"
d["1.0"] = "f"
d["(1,)"] = "tu"
d["None"] = "n"
d["b"] = 2
for k in (1, True, 1.0, (1,), None, 2.5):
    print(repr(k), "get", d.get(k), d.get(k, "dflt"), "in", k in d, "pop", d.pop(k, "dflt"))
    try:
        print(d[k])
    except KeyError as e:
        print("KE", e)
    try:
        del d[k]
    except KeyError as e:
        print("del KE", e)
    try:
        d.pop(k)
    except KeyError as e:
        print("pop KE", e)
print(d, len(d))
def f():
    del d[1]
    return d
try:
    print(f())
except KeyError as e:
    print("KE", e)
h = {}
h["2"] = "two"
print(h.setdefault("2", "x"), 2 in h, h.get(2, "none"), h)
from collections import ChainMap
c = ChainMap()
c[1] = 2
print(c[1], 1 in c, "1" in c, len(c))
dd = {}
dd["1"] = "a"
c2 = ChainMap(dd)
print(1 in c2, c2.get(1), "1" in c2, c2["1"])
c3 = c2.new_child()
c3[5] = 6
print(c3[5], 5 in c3, "5" in c3)
try:
    del c2[1]
except KeyError as e:
    print("cm KE")
from collections import defaultdict
pd = {1: "a"}
print(pd[True], True in pd, pd.get(True))
try:
    print(pd[False])
except KeyError as e:
    print("KE", e)
dd = defaultdict(int)
dd[True] += 1
print(dict(dd), list(dd))
class G:
    def __getitem__(self, k): return type(k).__name__
print(G()[True], G()[1])
""".encode(),
    # ---- A.11 M merge follow-up: THE receiver rule (slot 0 of every non-static method, any name) ----
    # RED on 891151f5 (the receiver was dropped only when NAMED `self`: `def m(me)` -> `C().m()` raised
    # "missing 1 required positional argument: 'me'"; `a.odd(1, k=2)` bound x=None, k=2 silently).
    "M-merge-receiver-renamed": """def show(t):
    print(t)
class A:
    tag = "A"
    def odd(me, x, k=0):
        return (type(me).__name__, x, k)
    def m(me):
        return 8
    def s_(s, *args, **kw):
        return (s.tag, args, sorted(kw.items()))
    def t_(this_, a, b=2, *, c=3):
        return (this_.tag, a, b, c)
    def gen(me, n):
        for i in range(n):
            yield (me.tag, i)
    def closure(me, k):
        def inner(j):
            return (me.tag, j, k)
        return inner(5)
    def rebind(me):
        me = 5
        return me
    @classmethod
    def c(klass, x, y=1):
        return (klass.__name__, x, y)
    @staticmethod
    def st(self, x=0):
        return ("static", self, x)
class B(A):
    tag = "B"
    def odd(me, x, k=0):
        return ("B",) + super().odd(x, k=k)
    def t_(s, a, b=2, *, c=3):
        return ("B", A.t_(s, a, b=b, c=c))
a = A()
b = B()
show(a.odd(1, k=2))
show(a.odd(x=1))
show(a.odd(1, 2))
show(a.m())
show(a.s_(1, 2, z=3))
show(a.t_(1, c=9))
show(a.t_(a=1, b=5))
show(list(a.gen(2)))
show(a.closure(7))
show(a.rebind())
show(A.c(1, y=4))
show(a.c(x=2))
show(B.c(3))
show(A.st(1, x=2))
show(a.st("s"))
show(A.odd(a, 3, k=4))
show(A.m(a))
show(b.odd(1, k=2))
show(b.t_(1, c=0))
show(B.odd(b, 5))
f = a.odd
show(f(6, k=7))
g = A.odd
show(g(b, 8))
for bad in (lambda: a.odd(), lambda: a.odd(1, 2, 3), lambda: a.m(1), lambda: a.odd(1, q=2), lambda: A.c(),
            lambda: a.t_(1, 2, 3)):
    try:
        bad()
    except TypeError as e:
        print("TypeError", e)
""".encode(),
    # ---- A.11 merge review B1: KEYWORD calls of class-body VALUE names take THE class-value routing ----
    # RED on 67937201 (the kwargs method lowering ran before the routing: `dd.In(k=2)` raised V8's
    # "dd.In is not a function", `u.Val(k=1)` the same, a class-body lambda never bound `self` -> "missing x").
    "M-merge-B1-class-value-kwargs": """class Pt:
    def __init__(self, x, y=0):
        self.x = x
        self.y = y
    def __repr__(self):
        return f"Pt({self.x}, {self.y})"
class Adder:
    def __call__(self, a, b=10):
        return a + b
class K:
    In = 7
    Val = 3
    f2 = lambda self, x, k=0: ("f2", type(self).__name__, x, k)
    Cls = Pt
    adder = Adder()
    absf = abs
    class Nest:
        def __init__(self, v, w=1):
            self.vw = (v, w)
    def use(self):
        return (self.f2(1, k=2), self.Cls(1, y=2), self.adder(1, b=2), self.Nest(5, w=6).vw)
def g(o):
    return o
def t(label, fn):
    try:
        print(label, fn())
    except AttributeError as e:
        print(label, "AttributeError", e)
    except TypeError as e:
        print(label, "TypeError", e)
dd = g({"a": 1})
u = g(K())
k = K()
t("dd.Zz", lambda: dd.Zz(k=2))
t("dd.In", lambda: dd.In(k=2))
t("dd.In pos", lambda: dd.In(2))
t("u.Val", lambda: u.Val(k=1))
t("u.Val pos", lambda: u.Val(1))
t("u.Zz", lambda: u.Zz(k=1))
t("u.f2", lambda: u.f2(1, k=2))
t("u.f2 x=", lambda: u.f2(x=3))
try:
    u.f2(1, q=2)
except TypeError as e:
    print("u.f2 bad TypeError", "q" in str(e))  # the lambda qualname text is backlog L17
t("u.Cls", lambda: u.Cls(1, y=2))
t("u.adder", lambda: u.adder(1, b=5))
t("u.Nest", lambda: u.Nest(3, w=4).vw)
t("u.absf", lambda: u.absf(x=-3))
t("k.f2", lambda: k.f2(1, k=2))
t("k.Val", lambda: k.Val(k=1))
t("k.Cls", lambda: k.Cls(x=4))
t("k.adder", lambda: k.adder(a=1, b=1))
t("k.Nest", lambda: k.Nest(v=1).vw)
t("K().f2", lambda: K().f2(1, k=2))
t("use", lambda: k.use())
lst = g([1])
t("lst.In", lambda: lst.In(k=1))
t("none.f2", lambda: g(None).f2(k=1))
""".encode(),
    # ---- A.11 M merge follow-up: a class's `__qualname__` (was the `__init__` method's) ----
    "M-merge-class-qualname": """class V:
    def __init__(self, x):
        self.x = x
    def m(self):
        return 1
    class Inner:
        def m(self):
            return 2
        class Deep:
            pass
def make():
    class Local:
        def m(self):
            return 3
    return Local
class Host:
    def build(self):
        class InMeth:
            pass
        return InMeth
print(V.__qualname__, V.__name__)
print(V.m.__qualname__, V.__init__.__qualname__)
print(V.Inner.__qualname__, V.Inner.m.__qualname__, V.Inner.Deep.__qualname__)
L = make()
print(L.__qualname__, L.m.__qualname__)
print(Host().build().__qualname__)
print(type(V(1)).__qualname__)
try:
    V()
except TypeError as e:
    print("TypeError", e)
try:
    V.Inner().m(1)
except TypeError as e:
    print("TypeError", e)
""".encode(),
}


@pytest.mark.parametrize("cls", sorted(SPOTS))
def test_spot_matches_cpython(cls: str, tmp_path: Path):
    """The SPOT compiles, runs clean under node and prints EXACTLY what CPython 3.14 prints."""
    pyths = _pyths()
    oracle = _oracle()
    gate_node()
    src = tmp_path / f"spot_{cls.replace('-', '_')}.ps"
    src.write_bytes(SPOTS[cls])
    py_src = tmp_path / f"spot_{cls.replace('-', '_')}.py"
    py_src.write_bytes(SPOTS[cls])

    py = _run([*oracle, "-X", "utf8", "-W", "ignore", str(py_src)], tmp_path)
    assert py.returncode == 0, f"oracle failed on the SPOT:\n{py.stderr}"
    assert py.stdout.strip(), "the SPOT must print something (an empty differential proves nothing)"

    r = _run([str(pyths), "run", str(src)], tmp_path)
    assert r.returncode == 0, f"the SPOT must compile and run clean:\n{r.stdout}\n{r.stderr}"
    assert _norm(r.stdout) == _norm(py.stdout), \
        f"SPOT diverges from CPython\n--- pyths ---\n{r.stdout}\n--- CPython ---\n{py.stdout}"


# ---- A.11 K1 r1: the PyDict -> JS sink is UNCHANGED for React props/style (interop control) ----
_K1_COMPONENT = """from pyths.react import component

def make():
    return {}

BASE = {"padding": "4px"}

@component
def Card(title, styles=None):
    if styles is None:
        styles = {}
    style = {}
    style["color"] = "red"
    dyn = make()
    dyn["font_size"] = "12px"
    merged = {**BASE, **styles}
    data = make()
    data["k"] = 1
    extra = make()
    extra["title"] = "t2"
    return div(style=style, title, span(style=dyn, "x"), p(style=merged, "y"), section(data_x=data, "z"),
               article(style={"margin": "1px", **dyn}, "w"), aside(**extra, "v"))
"""
_K1_DRIVE = """import * as M from "./card.mjs";
const t = M.Card({title: "T"});
const plain = (o) => o !== null && typeof o === "object" && Object.getPrototypeOf(o) === Object.prototype;
const walk = (n) => n && typeof n === "object" && n.type ? { type: n.type, props: Object.fromEntries(
    Object.entries(n.props || {}).map(([k, v]) => [k, plain(v) ? { plain: true, v } : { plain: false, v: String(v) }])),
    children: n.children.map(walk) } : n;
console.log(JSON.stringify(walk(t)));
"""
_K1_WANT = [
    ("div", {"style": {"color": "red"}}),
    ("span", {"style": {"fontSize": "12px"}}),
    ("p", {"style": {"padding": "4px"}}),
    ("section", {"data-x": {"k": 1}}),
    ("article", {"style": {"margin": "1px", "font_size": "12px"}}),  # a spread key is not camelised (as main)
    ("aside", {"title": "t2"}),
]


def test_k1_component_props_cross_as_plain_objects(tmp_path: Path):
    """K1 interop control: an empty `{}` is now a Map-backed PyDict, so every React sink (style /
    prop values, `**` spreads, style-literal spreads) must still hand React a PLAIN object with the
    same keys -- rendered through a stub `react` whose createElement records the props."""
    pyths = _pyths()
    gate_node()
    (tmp_path / "card.ps").write_text(_K1_COMPONENT, encoding="utf-8")
    r = _run([str(pyths), "compile", str(tmp_path / "card.ps"), "-o", str(tmp_path / "card.mjs"), "--no-dts"], tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    (tmp_path / "react.mjs").write_text(
        "export function createElement(type, props, ...children) { return { type, props, children }; }\n"
        "export const Fragment = 'Fragment';\n", encoding="utf-8")
    (tmp_path / "pyreact.mjs").write_text("export const component = (f) => f;\n", encoding="utf-8")
    rt = (Path(__file__).resolve().parents[2] / "runtime" / "src" / "index.js").as_uri()
    js = (tmp_path / "card.mjs").read_text(encoding="utf-8")
    js = js.replace('from "react"', f'from "{(tmp_path / "react.mjs").as_uri()}"')
    js = js.replace('from "pyths-runtime/react"', f'from "{(tmp_path / "pyreact.mjs").as_uri()}"')
    js = js.replace('from "pyths-runtime"', f'from "{rt}"')
    (tmp_path / "card.mjs").write_text(js, encoding="utf-8")
    (tmp_path / "drive.mjs").write_text(_K1_DRIVE, encoding="utf-8")
    out = _run(["node", str(tmp_path / "drive.mjs")], tmp_path)
    assert out.returncode == 0, out.stderr
    import json as _json
    tree = _json.loads(out.stdout)
    nodes = [tree] + [c for c in tree["children"] if isinstance(c, dict)]
    got = [(n["type"], {k: v for k, v in n["props"].items()}) for n in nodes]
    for (tag, want), (gtag, gprops) in zip(_K1_WANT, got, strict=True):
        assert gtag == tag
        for k, v in want.items():
            exp = {"plain": False, "v": v} if isinstance(v, str) else {"plain": True, "v": v}
            assert gprops[k] == exp, (tag, k, gprops[k])


# ---- A.11 M batch r3: the LOUD write arm of the plain-dict key authority (B-r2-4) ----
# A plain-object dict holds str keys only; a non-str key WRITE (`setdefault` included -- it must not
# pre-coerce the key) raises NotImplementedError and stores nothing. CPython would store the key, so
# this is pinned (not a CPython differential): the documented loud boundary, never a stringified key.
_K1_WRITES = """d = {}
d["a"] = 1
def put(op, k):
    try:
        op(k)
        print("stored", d)
    except NotImplementedError:
        print("NIE", d, len(d))
def sd(k):
    d.setdefault(k, "x")
def si(k):
    e = d
    e[k] = "x"
def up(k):
    d.update({k: "x"})
def upp(k):
    d.update([(k, "x")])
for key in (2, True, 1.5, (1, 2), None):
    put(sd, key)
put(si, 2)
put(up, 2)
put(upp, 2)
print(d.setdefault("a", "y"), d.setdefault("z", "w"), d)
"""
_K1_WRITES_WANT = "\n".join(["NIE {'a': 1} 1"] * 8 + ["1 w {'a': 1, 'z': 'w'}"]) + "\n"


def test_m_r3_k1_plain_dict_nonstr_writes_are_loud(tmp_path: Path):
    pyths = _pyths()
    gate_node()
    src = tmp_path / "k1w.ps"
    src.write_text(_K1_WRITES, encoding="utf-8")
    r = _run([str(pyths), "run", str(src)], tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert _norm(r.stdout) == _K1_WRITES_WANT, r.stdout


# ---- A.11 M batch r3: D9 -- NaN value-identity in containers (user decision 2026-10-17) ----
# `__pyEqBool`'s identity arm is Object.is: a JS float has no object identity, so EVERY NaN is the
# same NaN (as `is` already answers). Documented as docs/known-limitations.md D9; this pins the
# documented behaviour (it differs from CPython on purpose, so it is not a CPython differential).
_D9 = """nan = float("nan")
other = float("nan")
print(nan in [nan], other in [nan], [other] == [nan], [nan].count(other), (other,) == (nan,))
print([nan].index(other), nan is other, nan == other, nan != other)
zs = [nan]
zs.remove(other)
print("removed", zs)
"""
_D9_WANT = "True True True 1 True\n0 True False True\nremoved []\n"


def test_d9_nan_value_identity_documented(tmp_path: Path):
    doc = (Path(__file__).resolve().parents[2] / "docs" / "known-limitations.md").read_text(encoding="utf-8")
    assert "### D9 " in doc and "NaN" in doc.split("### D9 ", 1)[1].split("\n### ", 1)[0], \
        "docs/known-limitations.md must define ### D9 (NaN value-identity)"
    pyths = _pyths()
    gate_node()
    src = tmp_path / "d9.ps"
    src.write_text(_D9, encoding="utf-8")
    r = _run([str(pyths), "run", str(src)], tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert _norm(r.stdout) == _D9_WANT, r.stdout


# ---- A.11 M batch r3 (B-r2-2): the alias call keeps the METHOD fast path (structural perf guard) ----
# A class-body alias `g = f` is a prototype method, so `one.g()` is emitted as the direct call
# `one.f()` is -- never the class-attribute-value path (`__pyAttrCall`, a per-call bind, ~8x on a
# 2M-call loop in r2). A name some class ASSIGNS onto a known class later is a value slot again.
_ALIAS_SHAPE = """class V:
    def __init__(self, x): self.x = x
    def f(self): return self.x
    g = f
    def __repr__(self): return "V"
    __str__ = __repr__
def bench(n):
    one = V(1)
    s = 0
    for i in range(n):
        s += one.g() + one.f()
    return s
print(bench(3))
"""


def test_m_r3_alias_call_is_a_direct_method_call(tmp_path: Path):
    pyths = _pyths()
    src = tmp_path / "alias_shape.ps"
    src.write_text(_ALIAS_SHAPE, encoding="utf-8")
    r = _run([str(pyths), "compile", str(src), "--stdout"], tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    # Merged with main's #539 untyped-receiver guard (2026-10-17): `one` is an untyped local, so BOTH calls
    # take the guarded method call (`$cm = $cr.f,` ... `__pyApply`); the invariant is that the alias call
    # is emitted EXACTLY like the def's method call -- raw where it is raw, guarded where it is guarded.
    out = r.stdout
    raw_g, raw_f = "one.g()" in out, "one.f()" in out
    guard_g, guard_f = "$cm = $cr.g," in out, "$cm = $cr.f," in out
    assert (raw_g, guard_g) == (raw_f, guard_f) and (raw_f or guard_f), out
    assert '__pyAttrCall(one, "g"' not in r.stdout, "the alias call took the class-value slot path"
    patched = _ALIAS_SHAPE.replace("print(bench(3))", "V.g = lambda self: 7\nprint(bench(3))")
    src.write_text(patched, encoding="utf-8")
    r = _run([str(pyths), "compile", str(src), "--stdout"], tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert '__pyAttrCall(one, "g"' in r.stdout, "a name assigned onto a class later is a value slot"
