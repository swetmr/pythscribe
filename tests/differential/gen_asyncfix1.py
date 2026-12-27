"""Generate corpus.d/asyncfix1.json -- CPython-pinned rows for a call the emitter awaits because its callee name is
spelled like `asyncio.run`, inside a coroutine (#725).

A call through a name bound by `from asyncio import run [as x]` (or through `<ns>.run`) is lowered to an awaited call.
A coroutine whose body has no suspension point runs without its own exception-state frame, so the frame choice must
count that await wherever the name is bound, including by an import inside the coroutine's own body that never runs.
CPython 3.14.7: `Python/codegen.c` (the only suspension points are `await`, `async for`, `async with`);
`Objects/genobject.c:gen_send_ex2`; PUSH_EXC_INFO / POP_EXCEPT; `Python/errors.c:_PyErr_GetTopmostException`;
`sys.exception` / `sys.exc_info`, RERAISE (bare `raise`), `_PyErr_SetObject` (implicit `__context__`).

Axes: how the name gets bound (a function-local `from asyncio import run`, `... import run as step`,
`import asyncio`, `import asyncio as aio`, each inside an `if`, a `try` handler, a loop, a nested function and a class
body of the coroutine; a `global` of a module-level import; a parameter and a local shadowing a module-level
`from asyncio import run`) x where the call sits (in `except`, in `finally`, in an `async with` exit, after the
handler, in a nested handler) x what the name really is at run time (a plain function, a lambda, a bound method, a
coroutine function awaited explicitly) x the observer (sys.exception(), sys.exc_info(), bare `raise`, the
`__context__` of a new exception; traceback.format_exc() has no row: `import traceback` is refused at compile time).
The coroutine is awaited inside a handler of the caller (`KeyError('outer')`), so a read that loses the handler's
exception shows the caller's instead of None. Each row's value is the log of every observation in order.

Run with the pinned oracle:  python3.14 tests/differential/gen_asyncfix1.py [--all OUT.json]
Every row is executed here first (a row that fails to run is a generator bug, not a pin).
"""
import json
import pathlib
import subprocess
import sys
import textwrap

OBSERVERS = {
    "exception": "    return repr(sys.exception())\n",
    "exc_info": "    return repr(sys.exc_info()[1])\n",
    "bare_raise": (
        "    try:\n"
        "        raise\n"
        "    except BaseException as e:\n"
        "        return 'raise:' + repr(e)\n"
    ),
    "context": (
        "    try:\n"
        "        raise IndexError('new')\n"
        "    except IndexError as e:\n"
        "        return 'ctx:' + repr(e.__context__)\n"
    ),
}

# kind -> (the local name, the import statement, the call spelling with {n} for the name)
KINDS = {
    "from_run": ("run", "from asyncio import run", "{n}()"),
    "from_as": ("step", "from asyncio import run as step", "{n}()"),
    "import_asyncio": ("asyncio", "import asyncio", "{n}.run()"),
    "import_as": ("aio", "import asyncio as aio", "{n}.run()"),
}

# placement -> the lines (at the coroutine body's indent, 4) that hold the import; the import never binds the
# coroutine's own name at run time
PLACES = {
    "if": "    if {n} is None:\n        {imp}\n",
    "try": "    try:\n        pass\n    except ImportError:\n        {imp}\n",
    "loop": "    for _ in ():\n        {imp}\n",
    "nested_def": "    def _nested():\n        {imp}\n",
    "class_body": "    class _K:\n        {imp}\n",
}

# the three bindings that are not a body-local import: (name, module-level lines, coroutine prologue)
OTHER_BINDINGS = {
    "global_module": ("gstep", "from asyncio import run as gstep\n", "    global gstep\n    gstep = arg\n"),
    "param_shadow_module": ("run", "from asyncio import run\n", None),
    "local_shadow_module": ("run", "from asyncio import run\n", "    run = arg\n"),
}

# callee -> (module-level definitions of `make(spelling)`: the value passed as the argument; is it awaited)
CALLEES = {
    "function": "def target():\n    log.append('called')\n",
    "lambda": "target = lambda: log.append('called')\n",
    "method": (
        "class Obj:\n"
        "    def m(self):\n"
        "        log.append('called')\n"
        "target = Obj().m\n"
    ),
    "coroutine": "async def target():\n    log.append('called')\n",
}

# site -> the coroutine's statements after the binding, with {call} for the call and {obs} for an observation
# line; `{decl}` is the binding (an `async with` exit binds in `__aexit__`)
SITES = {
    "except": (
        "    try:\n"
        "        raise ValueError('h')\n"
        "    except ValueError:\n"
        "        {call}\n"
        "        log.append(('in', look()))\n"
        "    log.append(('out', look()))\n"
    ),
    "finally": (
        "    try:\n"
        "        try:\n"
        "            raise ValueError('h')\n"
        "        finally:\n"
        "            {call}\n"
        "            log.append(('in', look()))\n"
        "    except ValueError:\n"
        "        pass\n"
        "    log.append(('out', look()))\n"
    ),
    "after_handler": (
        "    try:\n"
        "        raise ValueError('h')\n"
        "    except ValueError:\n"
        "        log.append(('in', look()))\n"
        "    {call}\n"
        "    log.append(('out', look()))\n"
    ),
    "nested_handler": (
        "    try:\n"
        "        raise ValueError('h')\n"
        "    except ValueError:\n"
        "        try:\n"
        "            raise TypeError('n')\n"
        "        except TypeError:\n"
        "            {call}\n"
        "            log.append(('inner', look()))\n"
        "        log.append(('in', look()))\n"
        "    log.append(('out', look()))\n"
    ),
}


def call_text(spelling, callee):
    return ("await " if callee == "coroutine" else "") + spelling


def arg_value(kind_call, callee):
    """The argument the coroutine receives: the callee itself for `name()`, an object whose `run` is it for
    `name.run()`."""
    if kind_call.endswith(".run()"):
        return "NS()"
    return "target"


NS_DEF = "class NS:\n    def __init__(self):\n        self.run = target\n"


def bindings():
    """name -> (local name, module-level lines, the coroutine's binding lines given its parameter, call spelling)."""
    out = {}
    for kind, (n, imp, call) in KINDS.items():
        for place, tmpl in PLACES.items():
            out[f"{kind}__{place}"] = (n, "", tmpl.format(n=n, imp=imp), call.format(n=n))
    for b, (n, mod, pro) in OTHER_BINDINGS.items():
        out[b] = (n, mod, pro, f"{n}()")
    return out


def row_source(binding, site, callee, observer):
    n, mod, bind, spelling = bindings()[binding]
    call = call_text(spelling, callee)
    # the coroutine's parameter: the bound name itself, or `arg` when the binding assigns from it
    param = "arg" if bind is not None and bind.startswith("    global") or binding == "local_shadow_module" else n
    bind = bind or ""
    if site == "awith_exit":
        # the call sits in an `async with` exit: `__aexit__` is the coroutine that holds the binding
        aexit_bind = textwrap.indent(bind, "    ")
        body = (
            "class CM:\n"
            "    def __init__(self, a):\n"
            "        self.a = a\n"
            "    async def __aenter__(self):\n"
            "        return self\n"
            f"    async def __aexit__(self, et, ev, tb):\n"
            f"        {param} = self.a\n"
            f"{aexit_bind}"
            f"        {call}\n"
            "        log.append(('exit', look()))\n"
            "        return True\n"
            f"async def probe({param}):\n"
            f"    async with CM({param}):\n"
            "        raise ValueError('h')\n"
            "    log.append(('out', look()))\n"
        )
    else:
        body = f"async def probe({param}):\n" + bind + SITES[site].format(call=call)
    arg = arg_value(spelling, callee)
    return (
        "import asyncio\n"
        "import sys\n"
        + mod
        + "log = []\n"
        "def look():\n"
        + OBSERVERS[observer]
        + CALLEES[callee]
        + (NS_DEF if arg == "NS()" else "")
        + body
        + "async def main():\n"
        "    try:\n"
        "        raise KeyError('outer')\n"
        "    except KeyError:\n"
        "        try:\n"
        f"            await probe({arg})\n"
        "        except BaseException as e:\n"
        "            log.append(('err', type(e).__name__))\n"
        "        log.append(('main', look()))\n"
        "asyncio.run(main())\n"
    )


ISSUE = (
    "import asyncio\n"
    "import sys\n"
    "out = []\n"
    "async def probe(step):\n"
    "    if step is None:\n"
    "        from asyncio import run as step\n"
    "    try:\n"
    "        raise ValueError()\n"
    "    except ValueError:\n"
    "        step()\n"
    "        out.append(sys.exception() is not None)\n"
    "asyncio.run(probe(lambda: None))\n"
)


def rows():
    out = [{"id": "af725_issue", "_setup": ISSUE, "expr": "out"}]
    for b in bindings():
        for site in [*SITES, "awith_exit"]:
            for callee in CALLEES:
                for obs in OBSERVERS:
                    out.append({
                        "id": f"af725__{b}__{site}__{callee}__{obs}",
                        "_setup": row_source(b, site, callee, obs),
                        "expr": "log",
                    })
    return out


def main():
    rs = rows()
    for r in rs:
        p = subprocess.run([sys.executable, "-c", r["_setup"] + f"\nprint(repr({r['expr']}))"],
                           capture_output=True, text=True, timeout=60)
        if p.returncode:
            raise SystemExit(f"{r['id']}: does not run on CPython:\n{p.stderr}")
    # an `import` directly in a class body is a compile-time refusal (on every revision): those rows are not
    # corpus rows; `--all OUT` writes every row (the class-body ones included) for a run outside the corpus
    if "--all" in sys.argv:
        out = pathlib.Path(sys.argv[sys.argv.index("--all") + 1])
        out.write_text(json.dumps(rs, indent=1) + "\n")
        print(f"wrote {len(rs)} rows -> {out}")
    kept = [r for r in rs if "__class_body__" not in r["id"]]
    dst = pathlib.Path(__file__).parent / "corpus.d" / "asyncfix1.json"
    dst.write_text(json.dumps(kept, indent=1) + "\n")
    print(f"wrote {len(kept)} rows -> {dst} ({len(rs) - len(kept)} class-body rows left out: compile-time refusal)")


if __name__ == "__main__":
    main()
