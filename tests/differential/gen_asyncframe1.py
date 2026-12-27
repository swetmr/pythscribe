"""Generate corpus.d/asyncframe1.json -- CPython-pinned rows for the exception state an `await` exposes.

asyncframe1 runs a coroutine whose body has no suspension point on its SENDER's exception context (no frame of its
own), and starts a marked callee of `await f(x)` at once on the awaiter's chain (no coroutine object). Every
observer of the exception state must read what CPython reads. CPython 3.14.7: `Objects/genobject.c:gen_send_ex2`
links the coroutine's `gi_exc_state` in front of the sender's (`previous_item`); `Python/ceval.c` PUSH_EXC_INFO /
POP_EXCEPT; `Python/errors.c:_PyErr_GetTopmostException` (skips NULL items); `sys.exc_info` / `sys.exception`,
RERAISE (bare `raise`), `_PyErr_SetObject` (implicit `__context__`), `traceback.format_exc`.

Axes: the observer (sys.exc_info(), sys.exception(), bare `raise`, the `__context__` of a new exception;
traceback.format_exc() has no row: `import traceback` is refused at compile time on main and head alike) x where it runs (a leaf coroutine body, the same after a suspension, a callee awaited inside
`except`, a callee awaited inside `finally`, an `async with` exit, an async generator, a task created in `except` (by `asyncio.ensure_future`: the runtime has no `create_task`),
after `gather`, a plain function called from a coroutine, an awaited call whose argument builds another coroutine, an awaited plain function that builds two, a body without
suspension that builds one) x where the AWAITING frame is (inside `except`, inside a
`finally` on the exception path, neither). Each row's value is the log of every observation in order, including
one in the awaiting frame after the await returns.

Run with the pinned oracle:  python3.14 tests/differential/gen_asyncframe1.py
Every row is executed here first (a row that fails to run is a generator bug, not a pin).
"""
import json
import pathlib
import sys

OBSERVERS = {
    "exc_info": "    return repr(sys.exc_info()[1])\n",
    "exception": "    return repr(sys.exception())\n",
    "bare_raise": (
        "    try:\n"
        "        raise\n"
        "    except BaseException as e:\n"
        "        return 'raise:' + repr(e)\n"
    ),
    "context": (
        "    try:\n"
        "        raise KeyError('new')\n"
        "    except KeyError as e:\n"
        "        return 'ctx:' + repr(e.__context__)\n"
    ),
}

# where -> the definitions of `site(x)`, the coroutine the awaiting frame awaits (`await site(1)`)
WHERES = {
    "body": (
        "async def site(x):\n"
        "    log.append(('body', look()))\n"
    ),
    "body_after_sleep": (
        "async def site(x):\n"
        "    await asyncio.sleep(0)\n"
        "    log.append(('after_sleep', look()))\n"
    ),
    "callee_in_except": (
        "async def leaf(x):\n"
        "    log.append(('leaf', look()))\n"
        "async def site(x):\n"
        "    try:\n"
        "        raise KeyError('mid')\n"
        "    except KeyError:\n"
        "        await leaf(x)\n"
        "        log.append(('mid', look()))\n"
        "    log.append(('mid_out', look()))\n"
    ),
    "callee_in_finally": (
        "async def leaf(x):\n"
        "    log.append(('leaf', look()))\n"
        "async def site(x):\n"
        "    try:\n"
        "        try:\n"
        "            raise KeyError('mid')\n"
        "        finally:\n"
        "            await leaf(x)\n"
        "            log.append(('mid', look()))\n"
        "    except KeyError:\n"
        "        pass\n"
        "    log.append(('mid_out', look()))\n"
    ),
    "async_with_exit": (
        "class CM:\n"
        "    async def __aenter__(self):\n"
        "        log.append(('enter', look()))\n"
        "        return self\n"
        "    async def __aexit__(self, t, v, tb):\n"
        "        log.append(('exit', look()))\n"
        "        return True\n"
        "async def site(x):\n"
        "    async with CM():\n"
        "        raise KeyError('mid')\n"
        "    async with CM():\n"
        "        pass\n"
        "    log.append(('mid_out', look()))\n"
    ),
    "async_gen": (
        "async def agen(x):\n"
        "    log.append(('gen0', look()))\n"
        "    yield 1\n"
        "    try:\n"
        "        raise KeyError('gen')\n"
        "    except KeyError:\n"
        "        yield 2\n"
        "        log.append(('gen2', look()))\n"
        "    log.append(('gen3', look()))\n"
        "async def site(x):\n"
        "    async for v in agen(x):\n"
        "        log.append(('loop', v, look()))\n"
    ),
    "task_in_except": (
        "async def leaf(x):\n"
        "    log.append(('task', look()))\n"
        "async def site(x):\n"
        "    try:\n"
        "        raise KeyError('mid')\n"
        "    except KeyError:\n"
        "        t = asyncio.ensure_future(leaf(x))\n"
        "        await t\n"
        "        log.append(('mid', look()))\n"
    ),
    "after_gather": (
        "async def leaf(x):\n"
        "    log.append(('g', x, look()))\n"
        "    return x\n"
        "async def site(x):\n"
        "    r = await asyncio.gather(leaf(1), leaf(2))\n"
        "    log.append(('after', r, look()))\n"
    ),
    # an argument of the awaited call runs program code that builds (does not await) another coroutine
    "callee_args_run_code": (
        "async def other(x):\n"
        "    log.append(('other', look()))\n"
        "def make(x):\n"
        "    pending.append(other(x))\n"
        "    return x\n"
        "async def leaf(x):\n"
        "    log.append(('leaf', look()))\n"
        "async def site(x):\n"
        "    await leaf(make(x))\n"
        "    log.append(('between', look()))\n"
        "    await pending.pop()\n"
    ),
    # the awaited callee is a plain function that builds two coroutines and returns the second
    "await_sync_wrapper": (
        "async def other(x):\n"
        "    log.append(('other', look()))\n"
        "async def leaf(x):\n"
        "    log.append(('leaf', look()))\n"
        "def wrap(x):\n"
        "    pending.append(other(x))\n"
        "    log.append(('wrap', look()))\n"
        "    return leaf(x)\n"
        "async def site(x):\n"
        "    await wrap(x)\n"
        "    await pending.pop()\n"
    ),
    # a body without a suspension point builds (does not await) another coroutine
    "one_segment_creates": (
        "async def other(x):\n"
        "    log.append(('other', look()))\n"
        "async def leaf(x):\n"
        "    pending.append(other(x))\n"
        "    log.append(('leaf', look()))\n"
        "async def site(x):\n"
        "    await leaf(x)\n"
        "    await pending.pop()\n"
    ),
    "plain_fn": (
        "def plain(x):\n"
        "    log.append(('plain', look()))\n"
        "async def site(x):\n"
        "    plain(x)\n"
    ),
}

# position of the awaiting frame -> `top()`
POSITIONS = {
    "except": (
        "async def top():\n"
        "    try:\n"
        "        raise ValueError('outer')\n"
        "    except ValueError:\n"
        "        await site(1)\n"
        "        log.append(('top', look()))\n"
        "    log.append(('top_out', look()))\n"
    ),
    "finally": (
        "async def top():\n"
        "    try:\n"
        "        try:\n"
        "            raise ValueError('outer')\n"
        "        finally:\n"
        "            await site(1)\n"
        "            log.append(('top', look()))\n"
        "    except ValueError:\n"
        "        pass\n"
        "    log.append(('top_out', look()))\n"
    ),
    "neither": (
        "async def top():\n"
        "    await site(1)\n"
        "    log.append(('top', look()))\n"
    ),
}


def rows():
    for o, obody in OBSERVERS.items():
        for w, wdefs in WHERES.items():
            for p, top in POSITIONS.items():
                setup = (
                    "import asyncio\nimport sys\n"
                    "log = []\npending = []\n"
                    "def look():\n" + obody + wdefs + top +
                    "asyncio.run(top())\n"
                )
                yield {"id": f"af1_{o}_{w}_{p}", "_setup": setup, "expr": "log"}


# ---------------------------------------------------------------------------------------------------------------
# corpus.d/asyncframe2.json: a coroutine or callback STARTED while another coroutine's handler is active.
# CPython: every coroutine owns its exception item (`Objects/genobject.c:gen_send_ex2` links `gi_exc_state` in front of
# the sender's chain for the duration of each send), so a coroutine a task's step enters (the loop sends: the thread's
# base item) starts with nothing of its creator's, while one sent by the creator itself (`await`, `async for`) sees
# the creator's handled exception behind its own empty item. Axes:
#   launcher  how the coroutine that starts the other is shaped: no suspension point of its own (`noawait`; the
#             `await` / `async for` starts give it one), one suspension point after the start (`await_after`), one
#             before it (`await_before`)
#   entry     how the launcher itself is entered: a task (`ensure_future`), a direct `await`, a direct `await` from
#             inside the awaiting frame's own `except`
#   site      where the start sits: inside `except`, inside `finally` with an exception in flight, inside a sync `with`
#             exit, inside an `async with` exit, in a plain function called from the handler, in a plain function
#             (called outside any handler) whose OWN handler starts it
#   how       ensure_future, gather, a direct `await`, an async generator advanced (`async for` + `break`: `__anext__`
#             and `anext` are refused on main and head alike); a plain function cannot `await`, so the sync sites take
#             the first two only. A scheduled loop callback has no admitted spelling (`get_running_loop` / `call_soon`
#             / `create_task` are compile-time refusals, `add_done_callback` an AttributeError on main and head alike).
#   observer  OBSERVERS above (`traceback.format_exc`: `import traceback` is refused at compile time)
#   when      the started coroutine observes at its first step (`now`), or after one `await asyncio.sleep(0)`, when the
#             creator's handler has ended (`later`)
# Each row's value is every observation (each tagged by where it was made): the started coroutine's, the launcher's own
# state after the start, the awaiting frame's after it returns, and main's at the end, sorted by tag (a task's first
# step runs when the task is made on main, before its creator continues: the order of the log is the scheduling, not
# the exception state, and is not what these rows judge).
LAUNCHERS = ("noawait", "await_after", "await_before")
ENTRIES = {
    "task": "    await asyncio.ensure_future(launch('L'))\n",
    "await": "    await launch('L')\n",
    "await_in_except": (
        "    try:\n"
        "        raise KeyError('M')\n"
        "    except KeyError:\n"
        "        await launch('L')\n"
        "        log.append(('main_h', look()))\n"
    ),
}
HOWS = {
    "ensure_future": ("jobs.append(asyncio.ensure_future(obs(tag)))", False),
    "gather": ("jobs.append(asyncio.gather(obs(tag)))", False),
    "await": ("await obs(tag)", True),
    "agen": ("async for _ in agen(tag):\n{i}    break", True),
}
# site -> (the launcher's body with `{S}` where the start goes (indented 4 * depth), the helper definitions, sync?)
SITES = {
    "except": ("    try:\n        raise ValueError('L')\n    except ValueError:\n        {S}\n", "", False),
    "finally": (
        "    try:\n        try:\n            raise ValueError('L')\n        finally:\n            {S}\n"
        "    except ValueError:\n        pass\n",
        "",
        False,
    ),
    "with_exit": (
        "    with CM(tag):\n        raise ValueError('L')\n",
        "class CM:\n    def __init__(self, tag):\n        self.tag = tag\n    def __enter__(self):\n        return self\n"
        "    def __exit__(self, t, v, tb):\n        tag = self.tag\n        {S}\n        return True\n",
        True,
    ),
    "awith_exit": (
        "    async with ACM(tag):\n        raise ValueError('L')\n",
        "class ACM:\n    def __init__(self, tag):\n        self.tag = tag\n    async def __aenter__(self):\n        return self\n"
        "    async def __aexit__(self, t, v, tb):\n        tag = self.tag\n        {S}\n        return True\n",
        False,
    ),
    "fn_from_handler": (
        "    try:\n        raise ValueError('L')\n    except ValueError:\n        helper(tag)\n",
        "def helper(tag):\n    {S}\n",
        True,
    ),
    "fn_own_handler": (
        "    helper(tag)\n",
        "def helper(tag):\n    try:\n        raise ValueError('H')\n    except ValueError:\n        {S}\n",
        True,
    ),
}


def _indent_of(text):
    line = text[: text.index("{S}")].rsplit("\n", 1)[-1]
    return line


# the review's witness, as written (its `print(...)` collected in `out`: the row's value is what it printed)
FINDING = (
    "import asyncio\nimport sys\n\nout = []\njobs = []\n\n"
    "async def observer():\n    out.append(\"clean\" if sys.exception() is None else \"leaked\")\n\n"
    "async def launch():\n    try:\n        raise ValueError()\n    except ValueError:\n"
    "        jobs.append(asyncio.ensure_future(observer()))\n\n"
    "async def main():\n    await asyncio.ensure_future(launch())\n    await jobs[0]\n\n"
    "asyncio.run(main())\n"
)


def rows2():
    yield {"id": "af2_finding", "_setup": FINDING, "expr": "out"}
    for site, (body, helpers, sync) in SITES.items():
        for how, (start, needs_async) in HOWS.items():
            if sync and needs_async:
                continue
            for launcher in LAUNCHERS:
                for entry, entry_code in ENTRIES.items():
                    for o, obody in OBSERVERS.items():
                        for when in ("now", "later"):
                            pause = "    await asyncio.sleep(0)\n" if when == "later" else ""
                            obs = "async def obs(tag):\n" + pause + "    log.append((tag, look()))\n"
                            gen = "async def agen(tag):\n" + pause + "    log.append((tag, look()))\n    yield 1\n"
                            host = body if "{S}" in body else helpers
                            ind = _indent_of(host)
                            st = start.replace("{i}", ind)
                            b = body.replace("{S}", st)
                            h = helpers.replace("{S}", st)
                            pre = "    await asyncio.sleep(0)\n" if launcher == "await_before" else ""
                            post = "    await asyncio.sleep(0)\n" if launcher == "await_after" else ""
                            launch = (
                                "async def launch(tag):\n" + pre + b
                                + "    log.append((tag + ':after', look()))\n" + post
                            )
                            main_fn = (
                                "async def main():\n" + entry_code
                                + "    while jobs:\n        await jobs.pop(0)\n"
                                + "    log.append(('main', look()))\n"
                            )
                            setup = (
                                "import asyncio\nimport sys\n"
                                "log = []\njobs = []\n"
                                "def look():\n" + obody + obs + gen + h + launch + main_fn
                                + "asyncio.run(main())\n"
                            )
                            rid = f"af2_{site}_{how}_{launcher}_{entry}_{o}_{when}"
                            yield {"id": rid, "_setup": setup, "expr": "sorted(log)"}


def _write(name, gen):
    out = []
    for r in gen():
        ns = {}
        exec(r["_setup"], ns)  # noqa: S102 -- generator self-check: every row runs on this oracle
        repr(eval(r["expr"], ns))  # noqa: S307
        out.append(r)
    dst = pathlib.Path(__file__).resolve().parent / "corpus.d" / name
    dst.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {len(out)} rows -> {dst}", file=sys.stderr)


def main():
    _write("asyncframe1.json", rows)
    _write("asyncframe2.json", rows2)


if __name__ == "__main__":
    main()
