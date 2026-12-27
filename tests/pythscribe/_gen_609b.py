"""609b differential programs: coroutine objects (plans/PLAN_609b.md). CPython 3.14 is the oracle.

Every program drives coroutines through the coroutine PROTOCOL (`.send` / `.throw` / `.close`), so
its module compiles in protocol mode (boundary.rs B4 evidence). Every line prints a value or the
`Type: message` of the exception raised, so a wrong value, a wrong exception KIND and a wrong TEXT
are all line diffs. No line prints an object address (CPython's and PythScribe's differ by design).

  SPOTS                     one pinned program per behaviour (the protocol, awaitables, async
                            for / with, methods, asyncio in a protocol module, the call-time
                            TypeError)
  drive_program(seed, n)    PBT: random await trees over coroutines / `types.coroutine`
                            generators / user `__await__` objects, driven by random
                            send / throw / close schedules
"""
from __future__ import annotations

import random as _r

PRELUDE = (
    "import types\n"
    "def _k(f):\n"
    "    try:\n"
    "        return repr(f())\n"
    "    except BaseException as e:\n"
    "        return type(e).__name__ + ': ' + str(e)\n"
    "def _drive(c, v=None):\n"
    "    try:\n"
    "        return 'Y ' + repr(c.send(v))\n"
    "    except StopIteration as e:\n"
    "        return 'S ' + repr(e.value) + ' ' + repr(e.args)\n"
    "    except BaseException as e:\n"
    "        return type(e).__name__ + ': ' + str(e)\n"
    "def _throw(c, *a):\n"
    "    try:\n"
    "        return 'Y ' + repr(c.throw(*a))\n"
    "    except StopIteration as e:\n"
    "        return 'S ' + repr(e.value)\n"
    "    except BaseException as e:\n"
    "        return type(e).__name__ + ': ' + str(e)\n"
)

SPOT_PROTOCOL = PRELUDE + r'''
async def f():
    return 5
c = f()
print(type(c).__name__, type(c) is types.CoroutineType, isinstance(c, types.CoroutineType))
print(repr(c).split(' at ')[0], c.__name__, c.__qualname__)
print(c.cr_running, c.cr_await, c.cr_suspended, c.cr_origin)
print(_drive(c, 1))
print(_drive(c))
print(_drive(c))
print(_throw(c, ValueError))
print(c.close(), c.cr_suspended, c.cr_running)  # cr_frame is a LINC eviction (types.CoroutineType.cr_frame)
print(_k(lambda: iter(c)), _k(lambda: next(c)))
c2 = f()
w = c2.__await__()
print(type(w).__name__, iter(w) is w, repr(w).split(' at ')[0])
print(_k(lambda: next(w)))
print(_k(lambda: next(w)))
async def g(): return None
async def g2(): return (1, 2)
print(_drive(g()), _drive(g2()))
async def body():
    print('body ran')
    return 7
b = body()
print('created, not run')
print(_throw(b, ValueError('x')))
print(_drive(b))
b = body()
print(b.close(), _drive(b))
async def pep479():
    raise StopIteration(3)
print(_drive(pep479()))
async def sai():
    raise StopAsyncIteration
print(_drive(sai()))
async def reent():
    print(_drive(cr))
    return 'r'
cr = reent()
print(_drive(cr))
class K:
    async def m(self):
        return 1
    @classmethod
    async def cm(cls):
        return cls.__name__
    @staticmethod
    async def sm(x):
        return x * 3
km = K().m()
print(km.__name__, km.__qualname__, _drive(km), _drive(K.cm()), _drive(K().cm()), _drive(K.sm(2)))
setattr(km, '__name__', 'zz')
print(km.__name__, _k(lambda: setattr(km, '__qualname__', 5)))
def outer():
    async def inner():
        return 'in'
    return inner()
oc = outer()
print(oc.__qualname__, _drive(oc))
def dec(fn):
    print('decorating', fn.__name__)
    return fn
@dec
async def decorated(a, b=2):
    return a + b
print(_drive(decorated(1)), _drive(decorated(1, b=5)), _drive(decorated(b=1, a=3)))
print(_k(lambda: decorated()), _k(lambda: decorated(1, 2, 3)))
class Base:
    async def who(self):
        return 'base'
class Sub(Base):
    async def who(self):
        r = await super().who()
        return 'sub+' + r
print(_drive(Sub().who()))
'''

SPOT_AWAITABLES = PRELUDE + r'''
class C:
    def __await__(self):
        x = yield 'y1'
        y = yield 'y2:' + str(x)
        return (x, y)
async def k3():
    r = await C()
    print('k3 got', r)
    return r
c = k3()
print(_drive(c), _drive(c, 'a'), _drive(c, 'b'))
def via_wrapper_gen():
    r = yield from k3().__await__()
    return ('gen got', r)
g = via_wrapper_gen()
print(next(g), g.send('wa'), _k(lambda: g.send('wb')))
@types.coroutine
def gen_coro(n):
    got = []
    for i in range(n):
        got.append((yield 'g%d' % i))
    return got
async def uses_gen():
    return await gen_coro(3)
c = uses_gen()
print(_drive(c), _drive(c, 1), _drive(c, 2), _drive(c, 3))
print(types.coroutine(gen_coro) is gen_coro, _k(lambda: types.coroutine(1)))
def notgen():
    return gen_coro(1)
nc = types.coroutine(notgen)
print(nc is notgen)
async def via_wrapper():
    return await nc()
c = via_wrapper()
print(_drive(c), _drive(c, 'w'))
async def af():
    return 3
print(types.coroutine(af) is af)
def plain():
    yield 1
async def bad1():
    await 1
async def bad2():
    await plain()
class R1:
    def __await__(self):
        return 5
class R2:
    def __await__(self):
        return af()
class R3:
    def __await__(self):
        return [1, 2]
async def bad3():
    await R1()
async def bad4():
    await R2()
async def bad5():
    await R3()
for b in (bad1, bad2, bad3, bad4, bad5):
    print(_drive(b()))
async def inner():
    return await C()
async def outer():
    x = inner()
    first = await x
    try:
        await x
    except RuntimeError as e:
        print('RE', e)
    return first
oo = outer()
print(_drive(oo), _drive(oo, 1), _drive(oo, 2))
async def xbf():
    await C()
xb = xbf()
print(_drive(xb))
async def being():
    await xb
print(_drive(being()))
class TW:
    def __init__(self):
        self.n = 0
    def __iter__(self):
        return self
    def __next__(self):
        self.n += 1
        if self.n > 3:
            raise StopIteration('tw-done')
        return 'tw%d' % self.n
    def send(self, v):
        print('TW.send', repr(v))
        return self.__next__()
    def throw(self, *a):
        print('TW.throw', [type(x).__name__ if isinstance(x, BaseException) else repr(x) for x in a])
        return 'thrown'
    def close(self):
        print('TW.close')
class AwTW:
    def __await__(self):
        return TW()
async def deleg():
    return await AwTW()
d = deleg()
print(_drive(d), _drive(d, 'v1'), _throw(d, KeyError), _throw(d, KeyError, 'kk'), _drive(d), _drive(d))
d = deleg()
print(_drive(d)); print(d.close())
async def nest_inner():
    try:
        r = await C()
    except KeyError as e:
        print('inner caught', repr(e))
        return 'recovered'
    return r
async def nest_outer():
    return 'outer:' + await nest_inner()
no = nest_outer()
print(_drive(no), type(no.cr_await).__name__, no.cr_await is not None)
print(_throw(no, KeyError('k1')))
async def gx():
    try:
        await C()
    except GeneratorExit:
        print('GeneratorExit seen')
        raise
g = gx()
print(_drive(g)); print(g.close())
async def ign():
    try:
        await C()
    except GeneratorExit:
        await C()
ci = ign()
print(_drive(ci), _k(ci.close))
async def closeval():
    try:
        await C()
    except GeneratorExit:
        return 9
cv = closeval()
print(_drive(cv), cv.close())
async def awaits_gen_cr():
    await gen_coro(1)
gc = awaits_gen_cr()
print(_drive(gc), type(gc.cr_await).__name__, gc.cr_running, gc.cr_suspended)
print(_throw(gc, 1), _drive(gc, 'after'))
'''

SPOT_ASYNC_FOR_WITH = PRELUDE + r'''
@types.coroutine
def tick(v):
    return (yield v)
class AIter:
    def __init__(self, n):
        self.i = 0
        self.n = n
    def __aiter__(self):
        print('aiter')
        return self
    async def __anext__(self):
        self.i += 1
        if self.i > self.n:
            raise StopAsyncIteration
        got = await tick('t%d' % self.i)
        return (self.i, got)
async def loops():
    out = []
    async for i, g in AIter(3):
        out.append((i, g))
        if i == 2:
            continue
    else:
        out.append('else')
    async for x in AIter(5):
        if x[0] == 2:
            break
        out.append(x)
    else:
        out.append('no else')
    return out
c = loops()
r = _drive(c)
n = 0
while r.startswith('Y'):
    n += 1
    r = _drive(c, n)
print(r)
class SyncAnext:
    def __aiter__(self):
        return self
    def __anext__(self):
        return tick('s')
async def sa():
    async for x in SyncAnext():
        return x
c = sa()
print(_drive(c), _drive(c, 'val'))
class NoAnext:
    def __aiter__(self):
        return 3
class BadAnext:
    def __aiter__(self):
        return self
    def __anext__(self):
        return 3
async def e1():
    async for x in 5:
        pass
async def e2():
    async for x in NoAnext():
        pass
async def e3():
    async for x in BadAnext():
        pass
for e in (e1, e2, e3):
    print(_drive(e()))
class ACtx:
    def __init__(self, suppress=False):
        self.suppress = suppress
    async def __aenter__(self):
        print('enter', await tick('enter'))
        return self
    async def __aexit__(self, t, e, tb):
        print('exit', t.__name__ if t else None, e)
        await tick('exit')
        return self.suppress
async def w1():
    async with ACtx() as a:
        print('body', type(a).__name__)
        return 'ret'
async def w2():
    async with ACtx(True):
        raise KeyError('sup')
    return 'after suppress'
async def w3():
    try:
        async with ACtx():
            raise ValueError('vv')
    except ValueError as e:
        return 'caught ' + str(e)
async def w4():
    for i in range(3):
        async with ACtx():
            if i == 1:
                break
    return i
for w in (w1, w2, w3, w4):
    c = w()
    r = _drive(c)
    while r.startswith('Y'):
        print(r)
        r = _drive(c)
    print(r)
'''

SPOT_ASYNCIO = r'''
import asyncio
async def leaf(n):
    await asyncio.sleep(0.001)
    return n * 2
async def mid(n):
    a = await leaf(n)
    b = await leaf(n + 1)
    return a + b
async def boom():
    await asyncio.sleep(0)
    raise ValueError("boom")
async def agen(k):
    for i in range(k):
        await asyncio.sleep(0)
        yield i
class AI:
    def __init__(self):
        self.i = 0
    def __aiter__(self):
        return self
    async def __anext__(self):
        self.i += 1
        if self.i > 3:
            raise StopAsyncIteration
        await asyncio.sleep(0)
        return self.i
async def main():
    print(await mid(1))
    print(await asyncio.gather(mid(2), leaf(5), mid(3)))
    try:
        await boom()
    except ValueError as e:
        print("caught", e)
    out = []
    async for x in agen(3):
        out.append(x)
    async for y in AI():
        out.append(y)
    print(out)
    c = leaf(7)
    print(type(c).__name__, await c)
    try:
        await c
    except RuntimeError as e:
        print("RE", e)
    return "done"
print(asyncio.run(main()))
async def protocol_evidence():
    return 1
pe = protocol_evidence()
try:
    pe.send(None)
except StopIteration as e:
    print("evidence", e.value)
'''

SPOT_EDGES = r'''
import types
from dataclasses import dataclass
import functools


def _d(c, v=None):
    try:
        return 'Y ' + repr(c.send(v))
    except StopIteration as e:
        return 'S ' + repr(e.value)
    except BaseException as e:
        return type(e).__name__ + ': ' + str(e)


@dataclass
class P:
    x: int
    async def double(self):
        return self.x * 2


print(_d(P(4).double()))


def factory():
    class Inner:
        async def m(self, *args, k=1, **kw):
            return (args, k, sorted(kw.items()))
    return Inner()


print(_d(factory().m(1, 2, k=3, z=4)))
print(_d(factory().m()))


async def r(n):
    if n == 0:
        return 0
    return n + await r(n - 1)


print(_d(r(10)))


async def again():
    return 1


async def again():
    return 2


print(_d(again()))


def wrap(fn):
    @functools.wraps(fn)
    def w(*a, **k):
        print('wrapped call', fn.__name__)
        return fn(*a, **k)
    return w


@wrap
async def wrapped(a, b):
    return a * b


print(_d(wrapped(3, b=4)))


class Base:
    async def hook(self):
        return 'base'


class Derived(Base):
    pass


print(_d(Derived().hook()), _d(Base.hook(Derived())))


async def default_args(a, b=[]):
    b.append(a)
    return list(b)


print(_d(default_args(1)), _d(default_args(2)))


async def kwonly(*, x, y=5):
    return x + y


print(_d(kwonly(x=1)), _d(kwonly(x=1, y=2)))
try:
    kwonly()
except TypeError as e:
    print('TE', e)


async def uses_with():
    class CM:
        def __enter__(self):
            print('sync enter')
            return 'v'

        def __exit__(self, *a):
            print('sync exit')
    with CM() as v:
        await types.coroutine(lambda: (yield 'inside with'))()
        return v


c = uses_with()
print(_d(c), _d(c))


async def tryfin():
    try:
        await types.coroutine(lambda: (yield 'tf'))()
        return 'body'
    finally:
        print('finally runs')


c = tryfin()
print(_d(c), c.close())
c = tryfin()
print(_d(c), _d(c))


async def gen_inside():
    def g():
        yield 1
        yield 2
    return list(g())


class AG:
    def __aiter__(self):
        return self

    async def __anext__(self):
        raise StopAsyncIteration


print(_d(gen_inside()))
lam = lambda: again()
print(_d(lam()))
print(_d(P(3).double()), type(P(1).double()).__name__)
'''

SPOT_EXC_STATE = r'''
import sys
import types


def _d(c, v=None):
    try:
        return 'Y ' + repr(c.send(v))
    except StopIteration as e:
        return 'S ' + repr(e.value)
    except BaseException as e:
        return type(e).__name__ + ': ' + str(e)


@types.coroutine
def pause(tag):
    return (yield tag)


async def inner():
    try:
        await pause('inner')
    finally:
        print('inner finally')


async def outer():
    try:
        await inner()
    finally:
        print('outer finally')


c = outer()
print(_d(c))
print(c.close())


async def exc_state():
    try:
        raise KeyError('k')
    except KeyError:
        await pause('in handler')
        print('exc_info in coroutine:', sys.exc_info()[0].__name__)
    return 'ok'


c = exc_state()
print(_d(c))
print('exc_info outside:', sys.exc_info()[0])
print(_d(c))


async def thrower():
    try:
        await pause('t')
    except ValueError as e:
        print('handled', e)
        x = await pause('after handle')
        return x


c = thrower()
print(_d(c))
print(c.throw(ValueError('vv')))
print(_d(c, 'final'))


async def chain():
    try:
        await pause('c')
    except Exception as e:
        raise RuntimeError('wrapped') from e


c = chain()
print(_d(c))
try:
    c.throw(KeyError('orig'))
except RuntimeError as e:
    print('RE', e, type(e.__cause__).__name__)


async def multi():
    total = 0
    for i in range(3):
        total += await pause(i)
    return total


c = multi()
r = _d(c)
k = 10
while r.startswith('Y'):
    print(r)
    r = _d(c, k)
    k += 1
print(r)
'''

SPOTS = {
    "spot_protocol": SPOT_PROTOCOL,
    "spot_awaitables": SPOT_AWAITABLES,
    "spot_async_for_with": SPOT_ASYNC_FOR_WITH,
    "spot_asyncio": SPOT_ASYNCIO,
    "spot_edges": SPOT_EDGES,
    "spot_exc_state": SPOT_EXC_STATE,
}


# ---- PBT: random await trees + random drive schedules --------------------------------------------
def drive_program(seed: int, n_trees: int) -> str:
    """`n_trees` random coroutine trees, each driven by a random send/throw/close schedule."""
    g = _r.Random(seed)
    out = [PRELUDE, r'''
@types.coroutine
def yy(tag, n):
    got = []
    for i in range(n):
        try:
            got.append((yield '%s.%d' % (tag, i)))
        except KeyError as e:
            got.append('K' + str(e))
    return got
class Aw:
    def __init__(self, tag, n):
        self.tag = tag
        self.n = n
    def __await__(self):
        r = []
        for i in range(self.n):
            r.append((yield '%s~%d' % (self.tag, i)))
        return r
def _sh(c):
    a = c.cr_await
    return '%s/%s/%s' % (type(a).__name__ if a is not None else '-', c.cr_running, c.cr_suspended)
''']
    for t in range(n_trees):
        depth = g.randint(1, 4)
        names = [f"t{t}c{i}" for i in range(depth)]
        for i, nm in enumerate(names):
            lines = [f"async def {nm}(a):", f"    acc = [a]"]
            for s in range(g.randint(1, 4)):
                kind = g.random()
                if i + 1 < depth and kind < 0.35:
                    expr = f"await {names[i + 1]}(a + {s})"
                elif kind < 0.6:
                    expr = f"await yy('{nm}y{s}', {g.randint(0, 3)})"
                elif kind < 0.8:
                    expr = f"await Aw('{nm}w{s}', {g.randint(0, 2)})"
                else:
                    expr = None
                if expr is None:
                    lines.append(f"    if a == {g.randint(0, 3)}:")
                    lines.append(f"        raise ValueError('{nm}.{s}')")
                elif g.random() < 0.4:
                    exc = g.choice(["ValueError", "KeyError", "Exception"])
                    lines.append("    try:")
                    lines.append(f"        acc.append({expr})")
                    lines.append(f"    except {exc} as e:")
                    lines.append(f"        acc.append('caught ' + type(e).__name__)")
                else:
                    lines.append(f"    acc.append({expr})")
            lines.append("    return acc")
            out.append("\n".join(lines) + "\n")
        arg = g.randint(0, 3)
        out.append(f"c = {names[0]}({arg})\nprint('tree {t}', _sh(c))\n")
        for step in range(g.randint(2, 12)):
            r = g.random()
            if r < 0.6:
                v = g.choice(["None", "1", "'s'", "(2, 3)", "None"])
                out.append(f"print({step}, _drive(c, {v}), _sh(c))\n")
            elif r < 0.85:
                a = g.choice(["KeyError", "KeyError('kx')", "ValueError", "ValueError, 'vv'",
                              "TypeError('tt')", "1"])
                out.append(f"print({step}, 'T', _throw(c, {a}), _sh(c))\n")
            else:
                out.append(f"print({step}, 'C', _k(c.close), _sh(c))\n")
    return "".join(out)
