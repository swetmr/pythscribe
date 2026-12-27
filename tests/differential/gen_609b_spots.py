"""Generate corpus.d/a609b_spots.json -- CPython-pinned SPOTs for 609b (plans/PLAN_609b.md).

The lifted A.11 class `coroutine-as-value`: coroutine objects driven through the coroutine protocol.
Every row's setup drives a coroutine with `.send()` (the B4 evidence), so each row's module compiles in
protocol mode; the row is run through the SHIPPED path (`pyths compile` + node) and repr-compared with
the live CPython oracle by tests/differential/run.mjs. Every exception arm is pinned as `Type: message`
through `_k` / `_d`, so a wrong error KIND or TEXT is as RED as a wrong value; no row prints an object
address. Run with the pinned oracle:  py -3.14 tests/differential/gen_609b_spots.py
Every row is executed here first (a row that fails under CPython is a generator bug, not a pin).
"""
import json
import pathlib
import sys

K = (
    "import types\n"
    "def _k(f):\n"
    "    try:\n"
    "        return repr(f())\n"
    "    except BaseException as e:\n"
    "        return type(e).__name__ + ': ' + str(e)\n"
    "def _d(c, v=None):\n"
    "    try:\n"
    "        return 'Y ' + repr(c.send(v))\n"
    "    except StopIteration as e:\n"
    "        return 'S ' + repr(e.value)\n"
    "    except BaseException as e:\n"
    "        return type(e).__name__ + ': ' + str(e)\n"
    "class Aw:\n"
    "    def __await__(self):\n"
    "        x = yield 'a1'\n"
    "        return x\n"
)

ROWS = []


def row(rid, setup, expr):
    ROWS.append({"id": rid, "_setup": K + setup, "expr": expr})


row("b4_send_stopiteration_value", "async def f(x):\n    return x * 2\nc = f(21)\n",
    "(type(c).__name__, _d(c), _d(c), c.cr_running, c.cr_suspended, c.cr_await)")
row("b4_just_started_and_reuse", "async def f():\n    return await Aw()\nc = f()\n",
    "(_d(c, 1), _d(c), type(c.cr_await).__name__, _d(c, 'v'), _d(c), _k(lambda: c.throw(ValueError)))")
row("b4_lazy_body_and_call_time_arity", "log = []\nasync def f(a, b=2):\n    log.append(a)\n    return a + b\nc = f(1)\n",
    "(list(log), _d(c), list(log), _k(lambda: f()), _k(lambda: f(1, 2, 3)), _d(f(b=5, a=1)))")
row("b4_throw_raw_and_delegation",
    "@types.coroutine\ndef g():\n    try:\n        yield 'g'\n    except KeyError as e:\n        return 'caught ' + repr(e)\n"
    "async def f():\n    return await g()\nc = f()\nfirst = _d(c)\n",
    "(first, _k(lambda: c.throw(KeyError, 'k')), _d(c), _k(lambda: f().throw(1)))")
row("b4_close_semantics",
    "async def ign():\n    try:\n        await Aw()\n    except GeneratorExit:\n        await Aw()\n"
    "async def ret():\n    try:\n        await Aw()\n    except GeneratorExit:\n        return 9\n"
    "a = ign()\nb = ret()\nfa = _d(a)\nfb = _d(b)\n",
    "(fa, fb, _k(a.close), b.close(), _d(b), f'{ret().close()}')")
row("b4_being_awaited_and_reentry",
    "async def x():\n    await Aw()\nxb = x()\nfx = _d(xb)\nasync def w():\n    await xb\n"
    "async def me():\n    return _d(cr)\ncr = me()\n",
    "(fx, _d(w()), _d(cr))")
row("b4_pep479_and_awaitable_errors",
    "def plain():\n    yield 1\nclass R1:\n    def __await__(self):\n        return 5\n"
    "async def e1():\n    raise StopIteration(3)\nasync def e2():\n    await 1\nasync def e3():\n    await plain()\n"
    "async def e4():\n    await R1()\n",
    "(_d(e1()), _d(e2()), _d(e3()), _d(e4()))")
row("b4_await_wrapper_and_types",
    "async def f():\n    return 'w'\nc = f()\nw = c.__await__()\n",
    "(type(w).__name__, iter(w) is w, _k(lambda: next(w)), _k(lambda: next(w)), _k(lambda: iter(f())),"
    " type(f()) is types.CoroutineType, types.coroutine(f) is f, _k(lambda: types.coroutine(3)))")
row("b4_async_for_and_with",
    "class AI:\n    def __init__(self):\n        self.i = 0\n    def __aiter__(self):\n        return self\n"
    "    async def __anext__(self):\n        self.i += 1\n        if self.i > 3:\n            raise StopAsyncIteration\n"
    "        return self.i\n"
    "class CM:\n    async def __aenter__(self):\n        return 'cm'\n    async def __aexit__(self, t, e, tb):\n"
    "        return t is KeyError\n"
    "async def f():\n    out = []\n    async for i in AI():\n        if i == 2:\n            continue\n        out.append(i)\n"
    "    else:\n        out.append('else')\n    async with CM() as v:\n        out.append(v)\n        raise KeyError('s')\n"
    "    return out\nasync def g():\n    async for x in 5:\n        pass\n",
    "(_d(f()), _d(g()))")
row("b4_methods_and_names",
    "class K:\n    async def m(self):\n        return 1\n    @staticmethod\n    async def s(x):\n        return x\n"
    "def outer():\n    async def inner():\n        return 2\n    return inner()\nkm = K().m()\noc = outer()\n",
    "(km.__name__, km.__qualname__, oc.__qualname__, _d(km), _d(K.s(5)), _d(oc), _d(oc))")
row("b4_await_precedence",
    "@types.coroutine\ndef three():\n    yield\n    return 3\nasync def f():\n    return await three() ** 2\n"
    "c = f()\nfirst = _d(c)\n",
    "(first, _d(c))")


row("b4_r1_async_for_targets",  # review r1 B2: two loops over one target, tuple targets, later read
    "class AIt:\n    def __init__(self, n):\n        self.i = 0\n        self.n = n\n    def __aiter__(self):\n"
    "        return self\n    async def __anext__(self):\n        if self.i >= self.n:\n"
    "            raise StopAsyncIteration\n        self.i += 1\n        return (self.i, -self.i)\n"
    "async def f():\n    out = []\n    async for x in AIt(2):\n        out.append(x)\n    async for x in AIt(1):\n"
    "        out.append(x)\n    if out:\n        async for p, q in AIt(1):\n            out.append(p)\n"
    "    async for p, q in AIt(2):\n        out.append(q)\n    return out, x, p\n",
    "(_d(f()),)")
row("b4_r1_awaitable_types_coroutine",  # review r1 B1: types.coroutine awaited under the Promise driver
    "import asyncio\n@types.coroutine\ndef tick():\n    yield\n    return 42\nclass Fut:\n    def __await__(self):\n"
    "        yield\n        return 99\nasync def m():\n    return (await tick(), await Fut())\nr = asyncio.run(m())\n",
    "(r,)")


def main():
    out = pathlib.Path(__file__).resolve().parent / "corpus.d" / "a609b_spots.json"
    bad = 0
    for r in ROWS:
        ns = {}
        try:
            exec(r["_setup"], ns)
            eval(r["expr"], ns)
        except BaseException as e:  # a row that cannot run under CPython is a generator bug
            print(f"ROW FAILS UNDER CPYTHON: {r['id']}: {type(e).__name__}: {e}", file=sys.stderr)
            bad += 1
    if bad:
        sys.exit(1)
    out.write_text(json.dumps(ROWS, indent=1, ensure_ascii=True) + "\n", encoding="utf-8", newline="\n")
    print(f"wrote {len(ROWS)} rows -> {out}")


if __name__ == "__main__":
    main()
