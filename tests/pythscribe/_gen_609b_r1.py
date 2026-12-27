"""609b review r1 SPOTs (reviews/609b_review_r1_fable.md): one program per blocker / should-fix, each
RED on the r1 branch binary and GREEN after the fix, compared line for line with `py -3.14`.

  r1_b1_types_coroutine   B1: a `types.coroutine` generator awaited in a module WITHOUT `.send` evidence
  r1_b1_user_await        B1 twin: a user `__await__` object awaited in such a module
  r1_b1_from_types        B1: `from types import coroutine as tc`
  r1_b2_loops             B2: two `async for` loops over one target (+ tuple targets in different blocks,
                          two `async with ... as v` in different blocks)
  r1_s1_driver_parked     S1: `.send()` on a coroutine the Promise driver has parked
  r1_s2_flows             S2: under-detected flows (tuple unpack, return from a sync def, a for-target
                          over a display of calls) — protocol mode, never an eager double run
  r1_s3_rerun             S3: a second `asyncio.run(c)` on a finished coroutine
  r1_s4_noargs            S4: `send()` / `throw()` with no argument
"""

R1 = {}

R1["r1_b1_types_coroutine"] = '''import asyncio, types
@types.coroutine
def ticker():
    yield
    return 42
async def main():
    v = await ticker()
    print("v =", v)
asyncio.run(main())
'''

R1["r1_b1_user_await"] = '''import asyncio
class Fut:
    def __await__(self):
        yield
        return 99
async def main():
    v = await Fut()
    print("v =", v)
asyncio.run(main())
'''

R1["r1_b1_from_types"] = '''import asyncio
from types import coroutine as tc
@tc
def ticker():
    x = yield
    return ("tick", x)
async def main():
    print(await ticker())
asyncio.run(main())
'''

R1["r1_b2_loops"] = '''class AIt:
    def __init__(self, n):
        self.i = 0
        self.n = n
    def __aiter__(self):
        return self
    async def __anext__(self):
        if self.i >= self.n:
            raise StopAsyncIteration
        self.i += 1
        return (self.i, -self.i)
class CM:
    async def __aenter__(self):
        return "cm"
    async def __aexit__(self, *a):
        return False
async def main():
    async for x in AIt(2):
        print("a", x)
    async for x in AIt(2):
        print("b", x)
    if True:
        async for p, q in AIt(1):
            print("c", p, q)
    async for p, q in AIt(1):
        print("d", p, q)
    if True:
        async with CM() as v:
            print("w1", v)
    async with CM() as v:
        print("w2", v)
c = main()
try:
    c.send(None)
except StopIteration as e:
    print("stop", e.value)
'''

# S1 is a documented LOUD deviation (CPython's send() returns the pending Future): pinned output,
# not a CPython differential (R1_LOUD).
R1_LOUD = {}
R1_LOUD["r1_s1_driver_parked"] = '''import asyncio
async def slow():
    print("slow start")
    await asyncio.sleep(0.01)
    print("slow end")
    return "slow"
async def main():
    c = slow()
    t = asyncio.ensure_future(c)
    await asyncio.sleep(0)
    try:
        c.send(None)
        print("poke returned")
    except RuntimeError:
        print("poke raised RuntimeError")
    print("task ->", await t)
asyncio.run(main())
'''
R1_LOUD_EXPECTED = {"r1_s1_driver_parked": "slow start\npoke raised RuntimeError\nslow end\ntask -> slow\n"}

R1["r1_s2_flows"] = '''async def f(tag):
    print("side effect", tag)
    return tag
def make():
    return f("ret")
def drive(c):
    try:
        c.send(None)
    except StopIteration as e:
        print("stop", e.value)
a, b = f("a"), f("b")
drive(a)
b.close()
drive(make())
for c in [f("l1"), f("l2")]:
    drive(c)
'''

R1["r1_s3_rerun"] = '''import asyncio
async def f():
    return 1
d = f()
try:
    d.send(None)
except StopIteration as e:
    print("evidence", e.value)
c = f()
print(asyncio.run(c))
try:
    asyncio.run(c)
except RuntimeError as e:
    print("second run:", e)
'''

R1["r1_s4_noargs"] = '''async def f():
    print("body")
    return 1
c = f()
try:
    c.send()
except TypeError as e:
    print("TE", e)
try:
    c.throw()
except TypeError as e:
    print("TE", e)
c.close()
'''
