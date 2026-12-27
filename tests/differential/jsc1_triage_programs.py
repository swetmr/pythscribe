"""jsc1 triage programs: every issue reproducer of the design notes, as data.

`python3.14 tests/differential/gen_jsc1_sweep.py --triage <pyths-binary> [<case-id> ...]` runs each program on
CPython 3.14.7 and on `pyths run --quiet` (the inline path) and prints MATCH / DIFF with both outputs quoted --
the table in the plan is this output. The programs are the witnesses the generated corpora (`corpus.d/jsc1_r*.json`)
expand into their cross products; keeping them here lets any binary (main, a branch head, the ship binary) be
re-probed with one command.
"""
import os, subprocess, sys, tempfile, textwrap, json

CASES = {}

def case(iid, name, src):
    CASES[f"{iid}:{name}"] = textwrap.dedent(src).lstrip("\n")
# ---------------- #524 property/super
case(524, "deleter_chain", '''
class C:
    def __init__(self): self._v = 1
    @property
    def v(self): return self._v
    @v.setter
    def v(self, x): self._v = x
    @v.deleter
    def v(self): print("deleted")
c = C()
print(c.v)
c.v = 5
print(c.v)
del c.v
''')
case(524, "super_proxy", '''
class A: x = 1
class B(A):
    def f(self):
        print(str(super())[:7])
        try:
            super().x = 1
            print("no error")
        except AttributeError:
            print("AttributeError on set")
B().f()
''')
case(524, "getter_only_set", '''
class R:
    @property
    def data(self): return 1
r = R()
try:
    r.data = 2
except AttributeError as e:
    print("AttributeError:", e)
''')
# ---------------- #527 str(bytes, enc)
case(527, "pos", '''
print(str(bytes([104, 105]), "utf-8"))
print(str(b"hi", "utf-8", "strict"))
print(str(bytearray(b"hi"), "ascii"))
''')
case(527, "kw", '''
print(str(b"hi", encoding="utf-8"))
print(str(b"hi", "ascii", errors="strict"))
print(str(b"hi", encoding="ascii", errors="replace"))
''')
case(527, "str_src_err", '''
try:
    str("abc", "utf-8")
except TypeError as e:
    print("TypeError:", e)
try:
    str(5, "utf-8")
except TypeError as e:
    print("TypeError:", e)
''')
case(527, "memoryview", '''
print(str(memoryview(b"hi"), "utf-8"))
''')
# ---------------- #528 generator close
case(528, "close_handler", '''
def g():
    try:
        yield 1
        yield 2
    except GeneratorExit:
        print("cleanup on close")
        raise
it = g()
print(next(it))
it.close()
print("done")
''')
case(528, "yield_from_executing", '''
def g():
    yield 1
    try:
        yield from g2
    except ValueError as e:
        print("caught", e)
def gen2():
    yield 2
    yield 3
g2 = gen2()
it = g()
print(next(it))
print(next(it))
try:
    print(next(g2))
except ValueError as e:
    print("ValueError:", e)
''')
case(528, "running_generator", '''
def g():
    try:
        yield next(it)
    except ValueError as e:
        print("ValueError:", e)
    yield 2
it = g()
print(next(it))
print(next(it))
''')
case(528, "iter1_class_iter", '''
class A:
    def __init__(self): self.i = 0
    def __iter__(self): return self
    def __next__(self):
        if self.i >= 3: raise StopIteration
        self.i += 1
        return self.i
print(list(A()))
for x in A(): print(x)
a = A()
print(next(a), next(a), next(a))
try:
    next(a)
except StopIteration:
    print("StopIteration")
print(next(iter(A()), 'dflt'))
class B:
    def __getitem__(self, i):
        if i >= 2: raise IndexError
        return i * 10
print(list(B()))
print(list(iter(B())))
''')
case(528, "iter2_noiter", '''
class C: pass
try:
    iter(C())
except TypeError as e:
    print("TypeError:", e)
try:
    for x in C(): pass
except TypeError as e:
    print("TypeError:", e)
class D:
    def __iter__(self): return 5
try:
    iter(D())
except TypeError as e:
    print("TypeError:", e)
try:
    next(5)
except TypeError as e:
    print("TypeError:", e)
''')
# ---------------- #532
case(532, "subscript_gen", '''
g = (x for x in range(3))
try:
    g[0]
except TypeError as e:
    print("TypeError:", e)
try:
    filter(None, [1])[0]
except TypeError as e:
    print("TypeError:", e)
''')
case(532, "deque_insert", '''
from collections import deque
d = deque([1, 2, 3])
d.insert(1, 9)
print(d)
d.insert(-1, 7)
print(d)
d.insert(100, 8)
print(d)
d2 = deque([1], maxlen=1)
try:
    d2.insert(0, 2)
except IndexError as e:
    print("IndexError:", e)
''')
# ---------------- #540
case(540, "class_value_call", '''
def f():
    return ValueError
try:
    raise f()
except ValueError as e:
    print(repr(e))
try:
    raise f()(1)
except ValueError as e:
    print(repr(e))
k = KeyError
print(repr(k("x")))
def mk(cls, *a):
    return cls(*a)
print(repr(mk(KeyError, "x")))
print(repr(mk(ValueError)))
''')
case(540, "namedtuple_value", '''
from collections import namedtuple
NT = namedtuple("NT", "a b")
def make(cls):
    return cls(1, 2)
print(make(NT))
print(make(NT)._asdict())
class U:
    def __init__(self, v): self.v = v
def build(c, v): return c(v)
print(build(U, 3).v)
print([c(1) for c in [U, U]][0].v)
''')
# ---------------- #541
case(541, "delattr", '''
class C:
    def __delattr__(self, n): print("delattr", n)
c = C()
del c.x
''')
case(541, "getattr_dunder", '''
class C:
    def __getattr__(self, n): return "ga:" + n
c = C()
print(c.foo)
print(getattr(c, "bar"))
class L:
    def __len__(self): return "x"
try:
    len(L())
except TypeError as e:
    print("TypeError:", e)
class N:
    def __eq__(self, o): return True
print(N() != N())
class Ct:
    def __contains__(self, x): return 1
print(3 in Ct())
class Bl:
    def __bool__(self): return 1
try:
    bool(Bl())
except TypeError as e:
    print("TypeError:", e)
''')
case(541, "inplace_ops", '''
class V:
    def __init__(self, v): self.v = v
    def __floordiv__(self, o): return V(self.v // o)
    def __matmul__(self, o): return V(self.v * o)
    def __pow__(self, o): return V(self.v ** o)
    def __repr__(self): return "V(%r)" % self.v
a = V(7); a //= 2; print(a)
b = V(3); b @= 2; print(b)
c = V(2); c **= 3; print(c)
class W:
    def __init__(self, v): self.v = v
    def __radd__(self, o): return "radd"
    def __rmul__(self, o): return "rmul"
print(1 + W(1), 2 * W(1))
''')
case(541, "exit_type", '''
class CM:
    def __enter__(self): return self
    def __exit__(self, t, v, tb):
        print(t, v, tb is None)
        return True
with CM():
    pass
with CM():
    raise ValueError("x")
print("after")
''')
case(541, "type_mro_callable", '''
class A: pass
class B(A): pass
print(type(B()) is B, B.__mro__)
print(callable(len), callable(1), callable(A), callable(A()))
class F:
    def __call__(self): return 1
print(callable(F()))
print(issubclass(B, A), issubclass(A, B), issubclass(bool, int))
try:
    issubclass(1, A)
except TypeError as e:
    print("TypeError:", e)
o = object()
print(repr(o)[:17])
s = slice(1, 5, 2)
print(s.start, s.stop, s.step, s.indices(10))
print(slice(None, None, -1).indices(5))
''')
# ---------------- #542
case(542, "bytes_methods", '''
print(b"foo".center(5))
print(b"a,b".split(b","), b"x".join([b"a", b"b"]))
print(bytearray(b"xy")[0])
try:
    bytes(10**30)
except OverflowError as e:
    print("OverflowError:", e)
except MemoryError as e:
    print("MemoryError:", e)
''')
case(542, "bytearray_add", '''
b = bytearray(b"abc")
b += b"def"
print(b)
b = b + b"g"
print(b, type(b).__name__)
b.extend(b"hi")
print(b)
b[1:2] = b"XYZ"
print(b)
b.append(65); print(b)
x = bytearray()
for i in range(20): x += b"a"
print(x)
''')
case(542, "ord_bigint", '''
try:
    ord(b"ab")
except TypeError as e:
    print("TypeError:", e)
print(ord(b"a"), ord(bytearray(b"b")))
try:
    bytes([256])
except ValueError as e:
    print("ValueError:", e)
try:
    bytearray([-1])
except ValueError as e:
    print("ValueError:", e)
try:
    bytes([10**30])
except ValueError as e:
    print("ValueError:", e)
print(b"%d %s %r" % (5, b"x", b"y"))
try:
    b"%s" % "x"
except TypeError as e:
    print("TypeError:", e)
''')
case(542, "class_store_class", '''
class A:
    b = bytes
    ba = bytearray
print(A.b(b"x"), A.ba(b"y"))
print(A().b([65]))
''')
# ---------------- #543
case(543, "repr_identity", '''
print(range(4), frozenset(), dict.fromkeys([1]))
print(type(enumerate([])) == enumerate, type(iter([])).__name__)
print({1: 2}.keys(), {1: 2}.items(), {1: 2}.values())
print(repr((x for x in [1]))[:17])
''')
case(543, "range_maxsize", '''
import sys
try:
    len(range(sys.maxsize + 1))
except OverflowError as e:
    print("OverflowError:", e)
try:
    print(len(range(0, sys.maxsize, 1)))
except OverflowError as e:
    print("OverflowError:", e)
r = range(0, 10**20, 10**19)
print(r[-1], len(r), 10**20 - 1 in r)
''')
case(543, "deque1", '''
from collections import deque
d = deque()
d.append(1); d.appendleft(2)
print(d, len(d), d[0], d[-1])
print(d.pop(), d.popleft())
try:
    d.pop()
except IndexError as e:
    print("IndexError:", e)
try:
    d.popleft()
except IndexError as e:
    print("IndexError:", e)
try:
    d[0]
except IndexError as e:
    print("IndexError:", e)
d = deque([1,2,3], 2)
print(d, d.maxlen)
d.extend([4,5]); print(d)
d.extendleft([6]); print(d)
d.rotate(1); print(d)
d.clear(); print(d, bool(d))
try:
    deque([1,2]).insert(0, 3)[1:2]
except TypeError as e:
    print("TypeError:", e)
try:
    deque([1,2])[1:2]
except TypeError as e:
    print("TypeError:", e)
''')
case(543, "dict_views", '''
d = {1: 'a', 2: 'b'}
print(d.keys() & {1}, d.keys() | {3}, d.keys() - {1}, d.items() & {(1, 'a')})
print(1 in d.keys(), ('a') in d.values(), (1, 'a') in d.items())
print(len(d.keys()), list(reversed(d.keys())))
print(d.keys() == {1, 2}, d.items() == {(1, 'a'), (2, 'b')})
try:
    hash(d.keys())
except TypeError as e:
    print("TypeError:", e)
print({d.keys()[0]} if False else "ok")
try:
    d.keys()[0]
except TypeError as e:
    print("TypeError:", e)
print(d.keys().isdisjoint({5}), d.keys().mapping is d)
''')
case(543, "reversed_edges", '''
print(list(reversed(range(3))), list(reversed([1,2])), list(reversed("ab")))
try:
    reversed({1})
except TypeError as e:
    print("TypeError:", e)
try:
    reversed(x for x in [1])
except TypeError as e:
    print("TypeError:", e)
class R:
    def __reversed__(self): return iter([9])
print(list(reversed(R())))
class S:
    def __len__(self): return 2
    def __getitem__(self, i): return i * 5
print(list(reversed(S())))
''')
# ---------------- #545
case(545, "assert_tuple", '''
try:
    assert False, (3,)
except AssertionError as e:
    print(e, e.args)
''')
case(545, "exceptpoly", '''
class Custom(Exception): pass
class Sub(Custom): pass
def f(exc):
    try:
        raise exc
    except Exception as e:
        print("Caught", type(e).__name__, "via Exception")
for exc in [ArithmeticError, ZeroDivisionError(), Sub, LookupError, KeyError("k"), Custom("c")]:
    f(exc)
try:
    raise Custom
except Custom as e:
    print(repr(e), e.args)
try:
    raise Sub("a", 2)
except (ValueError, Custom) as e:
    print(repr(e), isinstance(e, Exception), isinstance(e, BaseException))
print(issubclass(ZeroDivisionError, ArithmeticError), ZeroDivisionError.__mro__[1].__name__)
print(ArithmeticError.__name__, KeyError.__bases__[0].__name__)
''')
case(545, "try_reraise", '''
def f():
    try:
        raise ValueError("v")
    except ValueError:
        try:
            raise
        except ValueError as e2:
            print("inner", e2)
        raise
try:
    f()
except ValueError as e:
    print("outer", e)
def g():
    try:
        1/0
    except ZeroDivisionError:
        pass
    try:
        raise
    except RuntimeError as e:
        print("RuntimeError:", e)
g()
import sys
try:
    raise KeyError("k")
except KeyError:
    print(sys.exc_info()[0].__name__, sys.exc_info()[1].args)
''')
case(545, "except_class_arg", '''
def catch(exc_cls, f):
    try:
        f()
    except exc_cls as e:
        return "caught " + type(e).__name__
    return "none"
print(catch(TypeError, lambda: iter(5)))
print(catch(ZeroDivisionError, lambda: 1/0))
print(catch((KeyError, IndexError), lambda: [][0]))
print(catch(Exception, lambda: None))
''')
case(545, "raise_context", '''
try:
    try:
        raise ValueError("a")
    except ValueError:
        raise KeyError("b")
except KeyError as e:
    print(repr(e.__context__), e.__cause__, e.__suppress_context__)
try:
    try:
        raise ValueError("a")
    except ValueError as v:
        raise KeyError("b") from v
except KeyError as e:
    print(repr(e.__context__), repr(e.__cause__), e.__suppress_context__)
try:
    raise ValueError("solo")
except ValueError as e:
    print(e.__context__, e.__cause__)
''')
# ---------------- #546
case(546, "random_seed", '''
import random
random.seed(5)
print([random.randint(1, 11) for _ in range(3)])
random.seed(42)
print(random.random(), random.choice([1,2,3]))
''')
case(546, "sys_bits", '''
import sys
print(type(sys.stdout).__name__, sys.intern("ab") == "ab")
print(sys.getsizeof(1) > 0)
''')
case(546, "sys_modules_main", '''
import sys
print(__name__, '__main__' in sys.modules, sys.modules['__main__'].__name__)
''')
case(546, "string_consts", '''
import string
print(string.ascii_letters, string.digits, string.punctuation, string.hexdigits, string.octdigits, string.whitespace == ' \\t\\n\\r\\x0b\\x0c', string.printable[:10])
print(string.capwords("hello world"))
''')
case(546, "unicodedata_category", '''
import unicodedata
print(unicodedata.category("a"), unicodedata.category("1"), unicodedata.category(" "), unicodedata.category("é"), unicodedata.category("\U0001F600"))
print(unicodedata.name("a"), unicodedata.lookup("LATIN SMALL LETTER A"))
''')
case(546, "code_co_consts", '''
def f():
    return 1, "a"
print(f.__code__.co_consts)
print(f.__name__, f.__qualname__)
''')
case(546, "syntax_annotations", '''
from typing import get_type_hints
def f(a: int, b: str = "x") -> bool:
    return True
print(f.__annotations__)
print(get_type_hints(f))
''')
# ---------------- #513
case(513, "arity", '''
import operator, heapq, bisect
try:
    operator.add(1)
except TypeError as e:
    print("TypeError:", e)
try:
    print(heapq.heappush([], 1, 2))
except TypeError as e:
    print("TypeError:", e)
try:
    bisect.bisect([1], 1, 0, 1, 2)
except TypeError as e:
    print("TypeError:", e)
import re
print(re.sub('a', 'b', 'aaa', count=1))
print(re.split(',', 'a,b,c', maxsplit=1))
print(re.findall('A', 'aA', flags=re.I))
import random
random.seed(1)
print(len(random.sample([1,2,3,4], k=2)))
''')
case(513, "deque_kw", '''
from collections import deque
d = deque([1,2,3])
f = d.rotate
try:
    f(n=1)
except TypeError as e:
    print("TypeError:", e)
d = deque(maxlen=2); d.extend([1,2,3]); print(d)
from collections import defaultdict
dd = defaultdict(default_factory=list) if False else defaultdict(list)
print(dd["a"])
try:
    import itertools
    list(itertools.islice(1, 2))
except TypeError as e:
    print("TypeError:", e)
''')
case(513, "kw_invalid", '''
import math, heapq
try:
    math.floor(x=1.5)
except TypeError as e:
    print("TypeError:", e)
try:
    heapq.nlargest(1, [1], keyx=None)
except TypeError as e:
    print("TypeError:", e)
import operator
print(operator.itemgetter(1)([5, 6]), operator.attrgetter("real")(3))
''')
# ---------------- #533
case(533, "id", '''
x = [1, 2]
print(id(x) > 0, id(x) == id(x), id(x) == id([1, 2]), type(id(x)).__name__)
y = x
print(id(x) == id(y), isinstance(id(1), int))
print(id(None) == id(None), id("a") == id("a"))
''')
# ---------------- #572
case(572, "dict_callable_item", '''
def g(*a): return "g" + str(a)
d = {}
d['get'] = g
v = d.get
print(v('zz', 5))
print(getattr(d, 'get')('zz', 6))
print(list(map(d.get, ['get', 'q'])) == [g, None])
d['foo'] = g
try:
    d.foo()
except AttributeError as e:
    print("AttributeError:", e)
print(hasattr(d, 'foo'), hasattr(d, 'get'))
''')
case(572, "binder_wording", '''
try:
    [].sort(None)
except TypeError as e:
    print("TypeError:", e)
try:
    {}.update({}, {})
except TypeError as e:
    print("TypeError:", e)
xs = [3, 1]
try:
    xs.sort(1, key=None)
except TypeError as e:
    print("TypeError:", e)
''')
# ---------------- #574
case(574, "augassign_flow", '''
t = 0; t += 2.0; print((t, -t))
x = 2; x /= 1; print((x, -x))
t = 0; t += 0.0; print(('yes' if t else 'no', -t))
def h(v):
    t = 0; t += v; return -t
print(h(2.0))
s = 0; s += 0.5; s += 0.5; print(-s)
def g2(c):
    t = 0
    if c: t += 1.5
    return (t, -t)
print(g2(False), g2(True))
def tot(n):
    total = 0
    for i in range(n): total += 0.5
    return (total, -total)
print(tot(0), tot(2))
def a2(c):
    t = 0
    if c: t = t + 1.5
    return (t, -t)
print(a2(False), a2(True))
''')
# ---------------- #579
case(579, "dir_float", '''
print([n for n in dir(1.5) if not n.startswith('_')])
print([n for n in dir(float) if not n.startswith('_')])
print('toFixed' in dir(2.0), 'hex' in dir(2.0), 'hex' in dir(0.0))
''')
# ---------------- #588 (multi-module; handled separately)
# ---------------- #592
case(592, "class_body_stmts", '''
xs = [0]
class C:
    xs[0] = 5
print(xs)
class E:
    a = b = 1
print(E.a, E.b)
class F:
    print("hi")
class G:
    ys = [0]
    ys[0] = 5
print(G.ys)
class H:
    v = 1
    w = v + 1
    def m(self): return self.w
print(H.w, H().m())
''')
# ---------------- #593
case(593, "star_unpack_subscript", '''
d = {}
d[1], *rest = (1, 2, 3)
print(d[1], rest)
zs = [0, 0, 0]
zs[0], *zs[1:] = (1, 2, 3)
print(zs)
class O: pass
o = O()
o.p, *o.q = (1, 2)
print(o.p, o.q)
def gen():
    yield 'a'; yield 'b'
m = {}
m['k'], *n = gen()
print(m, n)
''')
# ---------------- #604
case(604, "builtin_exc_value", '''
e = ValueError
print(e)
def mk(cls, *a): return cls(*a)
print(repr(mk(KeyError, 'x')))
print(repr(mk(ValueError, 1, 2)))
L = [TypeError, IndexError]
print([c.__name__ for c in L])
print(repr(L[0]("t")))
''')
# ---------------- #610
case(610, "for_unpack_arity", '''
try:
    for a, b in [(1, 2, 3)]:
        print(a, b)
except ValueError as e:
    print("ValueError:", e)
try:
    print([a for a, b in [(1,)]])
except ValueError as e:
    print("ValueError:", e)
for a, b in [(1, 2)]: print(a, b)
try:
    for (a, b), c in [((1, 2, 3), 4)]: pass
except ValueError as e:
    print("ValueError:", e)
try:
    print({k: v for k, v in [(1, 2, 3)]})
except ValueError as e:
    print("ValueError:", e)
try:
    print(list(x for x, y in [[1]]))
except ValueError as e:
    print("ValueError:", e)
try:
    for a, *b in [1]: pass
except TypeError as e:
    print("TypeError:", e)
''')
# ---------------- #609 refusals
case(609, "refusals", '''
class A: x = 1
class B(A):
    def f(self):
        return super()
print(type(B().f()).__name__)
''')




def _run(cmd, cwd):
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=120)
    out = p.stdout
    if p.returncode != 0:
        err = [l for l in p.stderr.strip().splitlines() if not l.startswith("    at ") and "node:internal" not in l and l.strip()]
        out += f"\n[exit {p.returncode}] " + " | ".join(err[-6:])
    return out.rstrip("\n")


def triage(pyths, only=()):
    """Run every CASES program (or the ids / issue numbers in `only`) on CPython and on `pyths run`; print the table."""
    results = {}
    only = set(only)
    with tempfile.TemporaryDirectory() as td:
        for key, src in CASES.items():
            if only and key not in only and key.split(":")[0] not in only:
                continue
            name = key.replace(":", "_")
            ps = os.path.join(td, name + ".ps")
            py = os.path.join(td, name + ".py")
            with open(ps, "w") as f: f.write(src)
            with open(py, "w") as f: f.write(src)
            cpy = _run(["python3.14", py], td)
            try:
                pys = _run([pyths, "run", "--quiet", ps], td)
            except subprocess.TimeoutExpired:
                pys = "[TIMEOUT]"
            verdict = "MATCH" if cpy == pys else "DIFF"
            results[key] = (verdict, cpy, pys)
            print(f"=== {key}: {verdict}")
            if verdict == "DIFF":
                print("--- CPython 3.14.7:")
                print(cpy)
                print("--- pyths run:")
                print(pys)
    n = sum(1 for v in results.values() if v[0] == "MATCH")
    print(f"\n{n}/{len(results)} match")
    return results
