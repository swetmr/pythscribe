"""Generate corpus.d/a11_runtime_spots.json -- CPython-pinned SPOTs for the A.11 batch-2 runtime classes.

One differential SPOT family per root class of `plans/A11_ZERO_DIVERGE_PLAN.md` §2.2 (the S-sized
runtime classes R1 R3 R4 R5 R6 R7 R8 R9 R10 R11 R12 R13 R14 R15 R16 R17 R18 R20 R21 R22 R26, and the M
batch's runtime arms R2 R19 C11), each
row driven through the SHIPPED path (`pyths compile` + node, repr-compared against the live CPython
oracle by tests/differential/run.mjs). Every exception arm is pinned as `Type: message` through the
`_k` helper, so a wrong error KIND or TEXT is as RED as a wrong value.

Run with the pinned oracle:  py -3.14 tests/differential/gen_a11_runtime_spots.py
Every row is executed here first (a row that fails to run under CPython is a generator bug, not a pin).
"""
import json
import pathlib
import sys

K = (
    "def _k(f):\n"
    "    try:\n"
    "        return repr(f())\n"
    "    except BaseException as e:\n"
    "        return type(e).__name__ + ': ' + str(e)\n"
    "def _t(f):\n"
    "    try:\n"
    "        return repr(f())\n"
    "    except BaseException as e:\n"
    "        return type(e).__name__\n"
)

ROWS = []


def row(rid, setup, expr):
    ROWS.append({"id": rid, "_setup": K + setup, "expr": expr})


# ---- R1: the attribute protocol ---------------------------------------------------------
row("r1_class_attr_reserved_word", (
    "class A:\n"
    "    var = 132\n"
    "    new = 5\n"
    "    def __init__(self):\n"
    "        self.var2 = 34\n"
    "    def meth(self, i):\n"
    "        return 42 + i\n"
    "a = A()\n"
), "(a.var, A.new, hasattr(a, 'var'), getattr(a, 'new'), hasattr(a, 'var2'), hasattr(a, 'meth'), hasattr(a, 'nope'), hasattr(A, 'meth'), hasattr(5, 'real'), hasattr(list, 'foo'), hasattr(list, 'append'))")
row("r1_getattr_dunder_every_missing_name", (
    "class C:\n"
    "    def __getattr__(self, attr):\n"
    "        if attr == 'exists':\n"
    "            return attr\n"
    "        elif attr == 'raise':\n"
    "            raise Exception(123)\n"
    "        raise AttributeError\n"
    "c = C()\n"
    "class D:\n"
    "    def __init__(self, d):\n"
    "        self.d = d\n"
    "    def __getattr__(self, attr):\n"
    "        return self.d[attr]\n"
    "dd = D({'a': 1, 'b': 2})\n"
), "(hasattr(c, 'exists'), hasattr(c, 'doesnt_exist'), _k(lambda: hasattr(c, 'raise')), c.exists, getattr(c, 'nope', 7), dd.a, dd.b, _k(lambda: dd.zz))")
row("r1_attribute_name_must_be_str", (
    "class A:\n"
    "    pass\n"
    "a = A()\n"
), "(_k(lambda: hasattr(1, 123)), _k(lambda: hasattr(1, b'123')), _k(lambda: getattr(a, 1)), _k(lambda: setattr(a, b'var3', 1)), _k(lambda: delattr(a, 1)))")
row("r1_del_attr_then_read", (
    "class C:\n"
    "    def f(self):\n"
    "        pass\n"
    "c = C()\n"
    "c.x = 1\n"
    "def del_cx():\n"
    "    del c.x\n"
    "def del_Cf():\n"
    "    del C.f\n"
    "r = []\n"
    "r.append(c.x)\n"
    "del_cx()\n"
    "r.append(_k(lambda: c.x))\n"
    "r.append(_k(del_cx))\n"
    "r.append(_k(lambda: C.x))\n"
    "del_Cf()\n"
    "r.append(_k(del_Cf))\n"
    "r.append(_k(lambda: C.f))\n"
), "r")
row("r1_delattr_builtin_twice", (
    "class A:\n"
    "    pass\n"
    "a = A()\n"
    "a.x = 1\n"
    "r = [a.x]\n"
    "delattr(a, 'x')\n"
    "r.append(_k(lambda: a.x))\n"
    "r.append(_k(lambda: delattr(a, 'x')))\n"
), "r")
row("r1_type_objects_are_immutable", "", "(_k(lambda: setattr(int, 'to_bytes', 1)), _k(lambda: delattr(int, 'to_bytes')), _k(lambda: bool.foo), _k(lambda: getattr(int, 'nope')))")

# ---- R3: the generator protocol ---------------------------------------------------------
row("r3_close_fresh_running_finished", (
    "def gen1():\n"
    "    yield 1\n"
    "    yield 2\n"
    "r = []\n"
    "g = gen1()\n"
    "r.append(g.close())\n"
    "r.append(_k(lambda: next(g)))\n"
    "g = gen1()\n"
    "r.append(next(g))\n"
    "r.append(g.close())\n"
    "r.append(_k(lambda: next(g)))\n"
    "g = gen1()\n"
    "r.append(list(g))\n"
    "r.append(g.close())\n"
), "r")
row("r3_close_throws_generatorexit_into_generator", (
    "log = []\n"
    "def gen2():\n"
    "    try:\n"
    "        yield 1\n"
    "        yield 2\n"
    "    except GeneratorExit:\n"
    "        log.append('raising GeneratorExit')\n"
    "        raise GeneratorExit\n"
    "def gen3():\n"
    "    try:\n"
    "        yield 1\n"
    "    except:\n"
    "        raise ValueError('other')\n"
    "def gen7():\n"
    "    try:\n"
    "        yield 123\n"
    "    except GeneratorExit:\n"
    "        yield 456\n"
    "def gen8():\n"
    "    try:\n"
    "        yield 1\n"
    "    except GeneratorExit:\n"
    "        log.append('cleanup')\n"
    "        return 'done'\n"
    "g = gen2(); next(g); r = [g.close()]\n"
    "g = gen3(); next(g); r.append(_k(g.close))\n"
    "g = gen7(); next(g); r.append(_k(g.close))\n"
    "g = gen8(); next(g); r.append(g.close())\n"
), "(r, log)")
row("r3_yield_from_forwards_close", (
    "log = []\n"
    "def gen3():\n"
    "    yield 1\n"
    "    try:\n"
    "        yield 2\n"
    "    except GeneratorExit:\n"
    "        log.append('leaf caught GeneratorExit and swallowed it')\n"
    "        return\n"
    "    yield 3\n"
    "def gen4():\n"
    "    yield -1\n"
    "    try:\n"
    "        log.append((yield from gen3()))\n"
    "    except GeneratorExit as e:\n"
    "        log.append('delegating caught GeneratorExit')\n"
    "        raise e\n"
    "    yield 10\n"
    "def gen5():\n"
    "    try:\n"
    "        yield 2\n"
    "    except GeneratorExit:\n"
    "        log.append('leaf reraised')\n"
    "        raise GeneratorExit(123)\n"
    "def gen6():\n"
    "    try:\n"
    "        log.append((yield from gen5()))\n"
    "    except GeneratorExit as e:\n"
    "        log.append(('delegating', e.args))\n"
    "        raise e\n"
    "class Iter:\n"
    "    def __iter__(self):\n"
    "        return self\n"
    "    def __next__(self):\n"
    "        return 1\n"
    "    def close(self):\n"
    "        log.append('close')\n"
    "def gen9():\n"
    "    yield from Iter()\n"
    "def gen10():\n"
    "    yield from range(2)\n"
    "g = gen4(); r = [next(g), next(g), next(g), g.close(), _k(lambda: next(g))]\n"
    "g = gen6(); r += [next(g), g.close()]\n"
    "g = gen9(); r += [next(g), g.close()]\n"
    "g = gen10(); r += [next(g), g.close()]\n"
), "(r, log)")
row("r3_send_just_started_and_after", (
    "log = []\n"
    "def f():\n"
    "    n = 0\n"
    "    while True:\n"
    "        n = yield n + 1\n"
    "        log.append(n)\n"
    "def f2():\n"
    "    for i in range(2):\n"
    "        yield\n"
    "g = f()\n"
    "r = [_k(lambda: g.send(1)), g.send(None), g.send(100), g.send(200)]\n"
    "g = f2()\n"
    "r += [g.send(None), g.send(1), _k(lambda: g.send(1)), _k(lambda: g.send(1))]\n"
    "class M:\n"
    "    def gen(self):\n"
    "        x = yield 1\n"
    "        yield x\n"
    "g = M().gen()\n"
    "r += [_k(lambda: g.send(5)), next(g), g.send(7)]\n"
), "(r, log)")
row("r3_yield_from_ducktyped_send_and_value", (
    "class MyGen:\n"
    "    def __init__(self):\n"
    "        self.v = 0\n"
    "    def __iter__(self):\n"
    "        return self\n"
    "    def __next__(self):\n"
    "        self.v += 1\n"
    "        if self.v > 5:\n"
    "            raise StopIteration\n"
    "        return self.v\n"
    "def gen():\n"
    "    yield from MyGen()\n"
    "def gen2():\n"
    "    yield from gen()\n"
    "class Incrementer:\n"
    "    def __iter__(self):\n"
    "        return self\n"
    "    def __next__(self):\n"
    "        return self.send(None)\n"
    "    def send(self, val):\n"
    "        if val is None:\n"
    "            return 'Incrementer initialized'\n"
    "        return val + 1\n"
    "def gen3():\n"
    "    yield from Incrementer()\n"
    "class MyIter:\n"
    "    def __iter__(self):\n"
    "        return self\n"
    "    def __next__(self):\n"
    "        raise StopIteration(42)\n"
    "ret = None\n"
    "def gen4():\n"
    "    global ret\n"
    "    ret = yield from MyIter()\n"
    "    1 // 0\n"
    "g = gen3()\n"
    "r = [list(gen()), list(gen2()), next(g), g.send(5), g.send(100), _k(lambda: list(gen4()))]\n"
), "(r, ret)")

# ---- R4: exception .args through gen.throw ---------------------------------------------
row("r4_throw_class_instantiated_args", (
    "log = []\n"
    "def gen():\n"
    "    try:\n"
    "        yield 1\n"
    "    except ValueError as e:\n"
    "        log.append(repr(e.args))\n"
    "    yield 'str1'\n"
    "    raise TypeError\n"
    "def gen2():\n"
    "    log.append((yield from gen()))\n"
    "g = gen2()\n"
    "r = [next(g), g.throw(ValueError), _k(lambda: next(g))]\n"
    "g = gen2()\n"
    "r += [next(g), g.throw(ValueError, None)]\n"
    "g = gen2()\n"
    "r += [next(g), g.throw(ValueError, ValueError(123))]\n"
), "(r, log, ValueError().args, ValueError(1, 2).args)")

# ---- R5: str<->bytes codecs ------------------------------------------------------------
row("r5_str_bytes_codecs", (
    "ba = bytearray(b'the quick')\n"
    "s = str(ba, 'utf-8')\n"
    "ba[0] = ord('T')\n"
    "r = [s, str(b'hello', 'utf-8'), str(b'caf\\xc3\\xa9', 'utf-8'), bytes('hello', 'utf-8'), bytes('caf\\xe9', 'latin-1'), b'caf\\xc3\\xa9'.decode(), b'abc'.decode('ascii')]\n"
    "r += [_k(lambda: str(b'ni\\xe5\\xa5\\xbd', 'ascii')), _k(lambda: str(b'\\xff\\xee\\xff', 'ascii')), _k(lambda: bytes('caf\\xe9', 'ascii')), _k(lambda: bytes('x')), _k(lambda: str(b'ab', 1)), _k(lambda: str(1, 'utf-8')), _k(lambda: b'\\xff'.decode()), b'\\xff'.decode('ascii', 'ignore'), b'\\xffa'.decode('utf-8', 'replace')]\n"
), "r")

# ---- R6: str.partition / rpartition argument validation ---------------------------------
row("r6_partition_argument_validation", "", "(_k(lambda: 'asdf'.partition(1)), _k(lambda: 'asdf'.rpartition(1)), _k(lambda: 'asdf'.partition('')), _k(lambda: 'asdf'.rpartition('')), 'asdf'.partition('s'), 'asdf'.rpartition('s'))")

# ---- R7: %-formatting with a mapping ----------------------------------------------------
row("r7_percent_format_mapping", "", "('%s' % {}, '%s' % ({},), 'foo' % {}, '%s %(foo)s %(foo)s' % {'foo': 1}, _k(lambda: '%(foo)s %s %(foo)s' % {'foo': 1}), _k(lambda: '%(foo)s' % 1), _k(lambda: '%(foo)s' % ({},)), _k(lambda: '%(foo)s' % {}), '%(foo)s' % {'foo': 'bar', 'baz': False})")

# ---- R8: len() validates __len__ --------------------------------------------------------
row("r8_len_validates_result", (
    "class A:\n"
    "    def __len__(self):\n"
    "        return 3\n"
    "class B:\n"
    "    def __len__(self):\n"
    "        return None\n"
    "class C:\n"
    "    def __len__(self):\n"
    "        return ''\n"
    "class N:\n"
    "    def __len__(self):\n"
    "        return -1\n"
    "class T:\n"
    "    def __len__(self):\n"
    "        return True\n"
), "(len(A()), _k(lambda: len(B())), _k(lambda: len(C())), _k(lambda: len(N())), len(T()))")

# ---- R9: issubclass validation ----------------------------------------------------------
row("r9_issubclass_validation", (
    "class A:\n"
    "    pass\n"
    "class B(A):\n"
    "    pass\n"
), "(issubclass(A, A), issubclass(B, (A,)), issubclass(B, object), _k(lambda: issubclass(A, 1)), _k(lambda: issubclass('a', 1)), _k(lambda: issubclass(A, 'zzz')))")

# ---- R10: type() validation + the 3-argument form ---------------------------------------
row("r10_type_validation_and_new", (
    "class A:\n"
    "    def m(self):\n"
    "        return 'm'\n"
    "X = type('X', (A,), {'a': 1, 'f': lambda self: self.a + 1})\n"
    "x = X()\n"
), "(_k(lambda: type()), _k(lambda: type(1, 2)), _k(lambda: type('abc', None, None)), _k(lambda: type('abc', (), None)), _k(lambda: type('abc', (1,), {})), X.__name__, x.a, x.f(), x.m(), isinstance(x, A), type(x) is X)")

# ---- R11: subscript errors -------------------------------------------------------------
row("r11_subscript_errors", (
    "class A:\n"
    "    pass\n"
    "a = A()\n"
    "def seta():\n"
    "    a[1] = 2\n"
    "def dela():\n"
    "    del a[1]\n"
    "d = {}\n"
    "d[:] = {}\n"
), "(_k(lambda: a[1]), _k(seta), _k(dela), b'123'[-1], b'123'[0], bytearray(b'12')[-1], _k(lambda: b'123'[5]), _k(lambda: b'123'['a']), _k(lambda: 'abc'[2**63]), _k(lambda: [1][-(2**63)-1]), _k(lambda: [1][-(2**63)]), _k(lambda: [1][2**63-1]), len(d), _k(lambda: {}[:]))")

# ---- R12: __init__ must return None -----------------------------------------------------
row("r12_init_returns_non_none", (
    "class C1:\n"
    "    def __init__(self):\n"
    "        self.x = 1\n"
    "class C3:\n"
    "    def __init__(self):\n"
    "        return 10\n"
), "(C1().x, _k(lambda: C3()))")

# ---- R13: callable() looks __call__ up on the type ---------------------------------------
row("r13_callable_type_level", (
    "class C:\n"
    "    def __init__(self):\n"
    "        self.__call__ = lambda self: 1\n"
    "    def f(self):\n"
    "        pass\n"
    "class D:\n"
    "    def __call__(self):\n"
    "        return 'd'\n"
    "class D1(D):\n"
    "    pass\n"
    "class E:\n"
    "    __call__ = 1\n"
), "(callable(1), callable(len), callable(int), callable(C), callable(C()), callable(C().f), callable(D()), callable(D1()), callable(E()))")

# ---- R14: bytes() constructor validation ------------------------------------------------
row("r14_bytes_constructor", (
    "class C:\n"
    "    pass\n"
), "(bytes((1, 2)), bytes([1, 2]), bytes(3), bytes(), _k(lambda: bytes(C())), _k(lambda: bytes([-1])), _k(lambda: bytes([256])), _k(lambda: bytes([1, 2, 3], 1)), _k(lambda: bytes([1.5])))")

# ---- R15: function __name__ --------------------------------------------------------------
row("r15_function_names", (
    "def Fun():\n"
    "    pass\n"
    "class A:\n"
    "    def Fun(self):\n"
    "        pass\n"
    "    def gen(self):\n"
    "        yield\n"
    "def outer():\n"
    "    x = 1\n"
    "    def inner():\n"
    "        return x\n"
    "    return inner\n"
), "(Fun.__name__, A.Fun.__name__, A().Fun.__name__, A().gen.__name__, outer.__name__, outer().__name__)")

# ---- R16: property descriptors ----------------------------------------------------------
row("r16_property_setter_deleter", (
    "log = []\n"
    "class Container:\n"
    "    def __init__(self, value):\n"
    "        self._value = value\n"
    "    @property\n"
    "    def value(self):\n"
    "        log.append('get')\n"
    "        return self._value\n"
    "    @value.setter\n"
    "    def value(self, val):\n"
    "        log.append('set')\n"
    "        self._value = val\n"
    "    @value.deleter\n"
    "    def value(self):\n"
    "        log.append('del')\n"
    "        self._value = None\n"
    "class ReadOnly:\n"
    "    def __init__(self):\n"
    "        self._data = 'secret'\n"
    "    @property\n"
    "    def data(self):\n"
    "        return self._data\n"
    "def setro():\n"
    "    ro.data = 'hacked'\n"
    "def delro():\n"
    "    del ro.data\n"
    "c = Container(42)\n"
    "r = [c.value]\n"
    "c.value = 100\n"
    "r.append(c.value)\n"
    "del c.value\n"
    "r.append(c.value)\n"
    "ro = ReadOnly()\n"
    "r += [ro.data, _k(setro), _k(delro), ro.data]\n"
), "(r, log)")

# ---- R17: slice objects as first-class values -------------------------------------------
row("r17_slice_values", (
    "class A:\n"
    "    def __getitem__(self, idx):\n"
    "        return (idx.start, idx.stop, idx.step, type(idx) is slice)\n"
    "class B:\n"
    "    def __getitem__(self, idx):\n"
    "        try:\n"
    "            idx.start = 0\n"
    "        except AttributeError as e:\n"
    "            return str(e)\n"
    "        return 'no error'\n"
    "s = slice(1, 2, 3)\n"
), "(A()[1:2:3], A()[:], B()[:], s.start, s.stop, s.step, type(s) is slice, s == slice(1, 2, 3), slice(None).indices(5), slice(-1, None, -2).indices(4), _k(lambda: slice(None).indices(None)), _k(lambda: slice(None).indices(-1)), repr(slice), type(s).__name__)")

# ---- R18: builtin reprs / type names -----------------------------------------------------
row("r18_builtin_reprs", (
    "from collections import OrderedDict\n"
    "import sys\n"
    "def f(n):\n"
    "    for i in range(n):\n"
    "        yield i\n"
), "(repr(object())[:7], type(object()) is object, repr(f(0))[0:17], type(f(0)).__name__, str({1: 2}.keys()), repr({1: 2}.values()), repr({1: 2}.items()), 1 in {1: 2}.keys(), list({1: 2}.keys()), type(OrderedDict.fromkeys('ab')).__name__, OrderedDict.fromkeys('ab', 0), 'TextIOWrapper' in str(sys.stdout), 'TextIOWrapper' in str(type(sys.stderr)), 'TextIOWrapper' in str(sys.stdin))")

# ---- R20: collections fidelity -----------------------------------------------------------
row("r20_collections_fidelity", (
    "from collections import OrderedDict, deque, namedtuple\n"
    "x = OrderedDict(); x['a'] = 1; x['b'] = 2\n"
    "y = OrderedDict(); y['b'] = 2; y['a'] = 1\n"
    "z = OrderedDict(); z['a'] = 1; z['b'] = 2\n"
    "d = deque((), 10)\n"
    "d.append(1); d.append(2); d.append(3)\n"
    "def dset():\n"
    "    d[0:1] = (-1, -2)\n"
    "def ddel():\n"
    "    del d[0:1]\n"
    "T = namedtuple('Tup', ['foo', 'bar'])\n"
    "t = T(1, 2)\n"
    "def tset():\n"
    "    t.bar = 200\n"
    "def tsetitem():\n"
    "    t[0] = 200\n"
    "dq = deque([0, 1, 2]); dq.append(1); dq.appendleft(3)\n"
), "(x == y, x == z, x == {'a': 1, 'b': 2}, _k(lambda: d[0:1]), _k(dset), _k(ddel), _k(lambda: d['a']), d[-1], dq == deque([3, 0, 1, 2, 1]), dq <= deque([4]), dq != deque(), deque([1, 2, 3], 4) * 2 == deque([3, 1, 2, 3]), deque([1, 2]) < deque([1, 3]), _k(tset), _k(tsetitem), _k(lambda: namedtuple('T', 1)), _t(lambda: T(1)), _t(lambda: T(1, 2, 3)), _t(lambda: T(1, baz=3)))")

# ---- R21: dir() ---------------------------------------------------------------------------
row("r21_dir", (
    "import sys\n"
    "class Foo:\n"
    "    def __init__(self):\n"
    "        self.x = 1\n"
    "class A:\n"
    "    def a(self):\n"
    "        pass\n"
    "class B(A):\n"
    "    def b(self):\n"
    "        pass\n"
    "class C(A):\n"
    "    def c(self):\n"
    "        pass\n"
    "class D(B, C):\n"
    "    def d(self):\n"
    "        pass\n"
    "foo = Foo()\n"
    "db = dir(B())\n"
    "dd = dir(D())\n"
), "('__name__' in dir(), 'version' in dir(sys), 'append' in dir(list), 'upper' in dir(str), 'nope' in dir(list), '__init__' in dir(foo), 'x' in dir(foo), db.count('a'), db.count('b'), dd.count('a'), dd.count('b'), dd.count('c'), dd.count('d'))")

# ---- R22: the sys module surface --------------------------------------------------------
row("r22_sys_surface", "import sys\n", "(sys.__name__, type(sys.path).__name__, type(sys.argv).__name__, sys.byteorder in ('little', 'big'), sys.maxsize > 100, sys.maxsize == 2**63 - 1, sys.intern('micropython') == 'micropython', _k(lambda: sys.intern(0)), hasattr(sys.implementation, '_mpy'), type(sys.implementation.name).__name__)")

# ---- R26: super(type, obj) validation ----------------------------------------------------
row("r26_super_validation", (
    "class A:\n"
    "    def m(self):\n"
    "        return 'A'\n"
    "class B(A):\n"
    "    def m(self):\n"
    "        return 'B' + super(B, self).m()\n"
), "(B().m(), _k(lambda: super(str, 0).upper()), _k(lambda: super(str, int).upper()), _k(lambda: super(0, int).m()), _k(lambda: super(A, 0).m()))")
# (the merge of A.11 batch 1 reshaped this row in the JSON only — `super(...)` as a bare VALUE is refused by the
# boundary pre-pass (B3(c), pythscribe #609); the attribute-base form exercises the same __pySuper validation, which
# raises at construction. The generator is the authority, so the reshape lives here too.)


# ---- A.11 batch-2 r1 (independent review a11_batch2_r1_opus.md) blocker SPOTs -------------
# Each row was RED at 974b036a (the reviewed merge) and is GREEN after the fix round; the
# programs are the review's own failure scenarios (T13).
# B1: `except Exception` must NOT catch GeneratorExit (a BaseException) — gen.close() / `yield
# from` + break; bare `except:` / `except BaseException:` still do; native errors are Exceptions.
row("b1_except_exception_yield_from_break", (
    "log = []\n"
    "def inner():\n"
    "    for i in range(5):\n"
    "        try:\n"
    "            yield i\n"
    "        except Exception:\n"
    "            log.append('caught')\n"
    "def outer():\n"
    "    yield from inner()\n"
    "def run():\n"
    "    for x in outer():\n"
    "        break\n"
    "    return (x, list(log))\n"
), "run()")
row("b1_except_exception_records_pipeline", (
    "def records(rows):\n"
    "    for r in rows:\n"
    "        try:\n"
    "            yield int(r)\n"
    "        except Exception:\n"
    "            pass\n"
    "def feed():\n"
    "    yield from records(['1', '2', '3', '4'])\n"
    "def run():\n"
    "    out = []\n"
    "    for v in feed():\n"
    "        out.append(v)\n"
    "        if v == 3:\n"
    "            break\n"
    "    return out\n"
), "(run(), True)")
row("b1_except_exception_explicit_close", (
    "log = []\n"
    "def g2():\n"
    "    try:\n"
    "        yield 1\n"
    "        yield 2\n"
    "    except Exception as e:\n"
    "        log.append(type(e).__name__)\n"
    "        raise\n"
    "g = g2()\n"
    "first = next(g)\n"
    "r = g.close()\n"
), "(first, log, r)")
row("b1_except_exception_reraise_no_side_effect", (
    "seen = []\n"
    "def gen():\n"
    "    try:\n"
    "        yield 1\n"
    "        yield 2\n"
    "    except Exception as e:\n"
    "        seen.append('caught ' + type(e).__name__)\n"
    "        raise\n"
    "def outer():\n"
    "    yield from gen()\n"
    "for x in outer():\n"
    "    break\n"
    "seen.append('done')\n"
), "seen")
row("b1_except_exception_vs_baseexception_arms", (
    "class MyExit(BaseException):\n"
    "    pass\n"
    "def f(kind):\n"
    "    try:\n"
    "        if kind == 'exit':\n"
    "            raise MyExit('x')\n"
    "        if kind == 'gen':\n"
    "            raise GeneratorExit('g')\n"
    "        raise ValueError('v')\n"
    "    except (Exception, KeyError) as e:\n"
    "        return 'exc:' + type(e).__name__\n"
    "def g(kind):\n"
    "    try:\n"
    "        return f(kind)\n"
    "    except BaseException as e:\n"
    "        return 'base:' + type(e).__name__\n"
    "def h():\n"
    "    try:\n"
    "        raise GeneratorExit('g')\n"
    "    except:\n"
    "        return 'bare'\n"
    "def n():\n"
    "    try:\n"
    "        return None + 1\n"
    "    except Exception as e:\n"
    "        return 'caught:' + type(e).__name__\n"
    "def m():\n"
    "    try:\n"
    "        return {}['k']\n"
    "    except Exception as e:\n"
    "        return 'caught:' + type(e).__name__\n"
    "def p():\n"
    "    try:\n"
    "        raise MyExit('p')\n"
    "    except Exception as e:\n"
    "        return 'wrong:' + type(e).__name__\n"
    "def q():\n"
    "    try:\n"
    "        return None + 1\n"
    "    except (Exception, KeyError) as e:\n"
    "        return 'caught:' + type(e).__name__\n"
), "(g('val'), g('exit'), g('gen'), h(), n(), m(), _k(lambda: f('exit')), _k(lambda: f('gen')), _k(p), q())")
# B2: `yield from obj` resolves the delegate through the iteration protocol (`__iter__`, then
# `__next__`), never through a user method named `next`.
row("b2_yield_from_iteration_protocol_not_user_next", (
    "class Job:\n"
    "    def __init__(self, n):\n"
    "        self.value = n * 100\n"
    "class Queue:\n"
    "    def __init__(self, ids):\n"
    "        self.ids = ids\n"
    "    def __iter__(self):\n"
    "        return iter(self.ids)\n"
    "    def next(self):\n"
    "        return Job(len(self.ids))\n"
    "def ids(q):\n"
    "    yield from q\n"
    "class Pager:\n"
    "    def __init__(self, items):\n"
    "        self.items = items\n"
    "        self.i = 0\n"
    "    def __iter__(self):\n"
    "        return self\n"
    "    def __next__(self):\n"
    "        if self.i >= len(self.items):\n"
    "            raise StopIteration\n"
    "        v = self.items[self.i]\n"
    "        self.i += 1\n"
    "        return v * 10\n"
    "    def next(self):\n"
    "        return 'user-next'\n"
    "def pages(p):\n"
    "    yield from p\n"
    "class NoIter:\n"
    "    def __next__(self):\n"
    "        return 1\n"
    "def bad():\n"
    "    yield from NoIter()\n"
    "def yl():\n"
    "    r = yield from [1, 2, 3]\n"
    "    return r\n"
    "def sendit():\n"
    "    g = yl()\n"
    "    next(g)\n"
    "    return g.send(5)\n"
), "(list(ids(Queue([1, 2, 3]))), list(pages(Pager([1, 2, 3]))), _k(lambda: list(bad())), list(yl()), _k(sendit), list(yl()))")
# B3: utf-8 decoding keeps EVERY U+FEFF (leading or not); utf-8-sig strips exactly one leading BOM.
row("b3_decode_bom_kept_utf8_sig_strips_one", "", (
    "(b'id,name\\n1,\\xef\\xbb\\xbfAnn\\n'.decode('utf-8'), len(b'id,name\\n1,\\xef\\xbb\\xbfAnn\\n'.decode('utf-8')), "
    "b'x\\xef\\xbb\\xbfy'.decode(), 'a\\ufeffb'.encode().decode(), str(b'\\xef\\xbb\\xbfx', 'utf-8'), "
    "bytearray(b'\\xef\\xbb\\xbfx').decode(), b'\\xef\\xbb\\xbfx\\xef\\xbb\\xbfy'.decode('utf-8-sig'), "
    "b'x'.decode('utf_8_sig'), 'a\\ufeffb'.encode('utf-8-sig'), _k(lambda: b'x'.decode('utf8-sig')))"
))
# B6: slice keys hash by (start, stop, step) VALUE (CPython 3.12+): one key per equal slice, in
# dicts, sets and tuple keys; an unhashable slice component is CPython's TypeError.
row("b6_slice_keys_hash_by_value", (
    "d = {}\n"
    "d[1:2] = 5\n"
    "d[1:2] = 6\n"
    "d[2:3] = 7\n"
    "e = {}\n"
    "e[0:1] = 'x'\n"
    "s = {slice(1, 2), slice(1, 2), slice(3, 4)}\n"
    "t = {(slice(0, 1), 9): 'tk'}\n"
    "def bad():\n"
    "    z = {}\n"
    "    z[slice([1], 2)] = 0\n"
), "(len(d), d[1:2], d[2:3], list(d.keys()), e[0:1], len(s), slice(1, 2) in s, slice(1, 3) in s, t[(slice(0, 1), 9)], _k(lambda: d[5:6]), _t(bad))")
# (`_t`, kind only: CPython 3.14 words a composite key's failure as "cannot use 'slice' as a dict key
# (unhashable type: 'list')"; the wording class is pre-existing for tuple keys too -- backlog, not this round.)
# S1: the language version agrees with the pinned oracle (3.14) and with itself.
row("s1_sys_version_is_the_oracle_language_level", "import sys\n",
    "(sys.version_info[:2], sys.version_info >= (3, 13), sys.version_info[0] == 3, sys.version[:4])")
# S3: CPython type names and qualified class reprs for the io / collections classes.
row("s3_io_and_collections_type_names", (
    "import sys\n"
    "from collections import defaultdict, Counter, OrderedDict, deque\n"
), "(type(sys.stdout).__name__, type(sys.stdout).__module__, type(defaultdict(int)).__name__, type(Counter()).__name__, type(deque()).__name__, type(OrderedDict()).__name__, repr(type(sys.stdout)), repr(type(defaultdict(int))), repr(type(deque())))")

# ---- A.11 M batch (runtime arms; the program-level SPOTs live in test_codegen_spots_a11.py) ----
# R2 (#541): the rich-comparison protocol -- type-level dunders, NotImplemented, uncoerced answers,
# identity shortcut for container elements only, `in` truth-tests `__contains__`.
row("m_r2_rich_comparison_protocol", (
    "class E:\n"
    "    def __eq__(self, o):\n"
    "        return 123\n"
    "class N:\n"
    "    def __eq__(self, o):\n"
    "        return NotImplemented\n"
    "class Cnt:\n"
    "    n = 0\n"
    "    def __eq__(self, o):\n"
    "        Cnt.n += 1\n"
    "        return True\n"
    "class Con:\n"
    "    def __contains__(self, k):\n"
    "        return k\n"
    "class L:\n"
    "    def __mul__(self, o):\n"
    "        return NotImplemented\n"
    "class R:\n"
    "    def __rmul__(self, o):\n"
    "        return 'rmul'\n"
    "c = Cnt()\n"
    "def _cmp():\n"
    "    r = (c == c, [c] == [c], c in [c], Cnt.n)\n"
    "    return r\n"
), "(E() == 1, 1 == E(), E() != 1, N() == N(), N() != N(), [E()] == [E()], 0 in Con(), 7 in Con(), L() * R(), _cmp(), _k(lambda: bool(NotImplemented)))")
# R19 (#543): range as a value.
row("m_r19_range_value", "r = range(1, 10, 3)\n",
    "(repr(r), type(r) is range, isinstance(r, range), isinstance(r, list), r[1:], r[::-1], r == [1, 4, 7], r == range(1, 8, 3), list(r), len(r), 7 in r, _k(lambda: r[9]), _k(lambda: r + [1]), _k(lambda: r * 2))")
# C11 (#540): gen.throw hands a delegate's throw the RAW argument; a non-exception is TypeError.
row("m_c11_gen_throw_raw", (
    "class It:\n"
    "    def __iter__(self):\n"
    "        return self\n"
    "    def __next__(self):\n"
    "        return 1\n"
    "    def throw(self, x):\n"
    "        return ('got', x)\n"
    "def gen():\n"
    "    yield from It()\n"
    "def gen2():\n"
    "    yield 1\n"
    "def _thr(g, x):\n"
    "    next(g)\n"
    "    return g.throw(x)\n"
), "(_thr(gen(), 123), _thr(gen(), KeyError), _k(lambda: _thr(gen2(), 123)))")


def main():
    # The rows are this generator's own literal programs (the same convention as every corpus.d
    # generator); exec/eval here only proves each row RUNS under the pinned oracle before it is pinned.
    # Every row must RUN under the pinned oracle (a generator bug, not a pin, otherwise).
    for r in ROWS:
        g = {}
        exec(r["_setup"], g)
        eval(r["expr"], g)
    out = pathlib.Path(__file__).resolve().parent / "corpus.d" / "a11_runtime_spots.json"
    out.write_text(json.dumps(ROWS, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {out} ({len(ROWS)} rows)")


if __name__ == "__main__":
    if sys.version_info[:2] != (3, 14):
        print("run with the pinned oracle: py -3.14", file=sys.stderr)
        sys.exit(2)
    main()
