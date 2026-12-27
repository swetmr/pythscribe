"""jsc1 round 6: generated rows that observe the per-activation handled-exception state through READS -- a bare
`raise` and `sys.exception()` -- where earlier rows observed it through implicit chaining (which this target does not
do: docs/known-limitations.md), through the shipped path, against CPython 3.14.7.

  python3.14 tests/differential/diffkit run --gen tests/differential/generators/jsc1_r6.py

Families (axes from the state the runtime keeps per activation: `runtime/src/runtime.js` `__pyExcRun`,
`__pyExcYield`, `__pyExcRelink`):

  floor   a coroutine's first segment runs at its call (an unsent segment); a coroutine it creates there suspends
          (or completes) before the creator's bare `raise`; the creator is itself created inside a handler or not,
          and its bare `raise` is before or after the inner coroutine is created. CPython runs the creator when it
          is awaited, outside the handler: the bare `raise` is `RuntimeError` unless the creator handles an
          exception of its own (`errors.c _PyErr_GetTopmostException`).

Each cell is the raw value, or `Type: message` of what it raised. Lanes `compile` (package runtime) and `run`
(inlined). No row is pinned: every row equals CPython.
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import diffkit  # noqa: E402

LANES = ("compile", "run")

PROBE = ("def _probe(log):\n"
         "    try:\n"
         "        raise\n"
         "    except RuntimeError:\n"
         "        log.append('RuntimeError')\n"
         "    except BaseException as e:\n"
         "        log.append(repr(e))\n")


def floor_rows():
    out = []
    for inner_kind, inner in (("suspends", "    await asyncio.sleep(0)\n"), ("completes", "    return 1\n")):
        for creator_in_handler in (True, False):
            for own in (False, True):
                for where in ("before", "after"):
                    probe = "    _probe(log)\n"
                    body = ""
                    if own:
                        body += "    try:\n        raise KeyError('own')\n    except KeyError:\n"
                        ind = "        "
                    else:
                        ind = "    "
                    pr = ind + "_probe(log)\n"
                    mk = ind + "c = inner()\n"
                    body += (pr + mk) if where == "before" else (mk + pr)
                    body += "    await c\n" if inner_kind == "suspends" else "    c.close()\n"
                    if creator_in_handler:
                        main = ("async def main():\n    try:\n        raise ValueError('creator')\n    except ValueError:\n"
                                "        d = outer()\n    await d\n")
                    else:
                        main = "async def main():\n    d = outer()\n    await d\n"
                    setup = ("import asyncio, sys\nlog = []\n" + PROBE + "async def inner():\n" + inner
                             + "async def outer():\n" + body + main + "asyncio.run(main())\n")
                    cid = f"jsc1_r6_floor_{inner_kind}_{'h' if creator_in_handler else 'n'}_{'own' if own else 'none'}_{where}"
                    out.append((cid, setup, "log"))
    return out


def rows():
    return floor_rows()


def cases():
    for cid, setup, expr in rows():
        yield diffkit.case(cid, expr, setup=setup, lanes=LANES, group=cid, label=cid, pins={})
