"""A.11 batch 1 — the v0.2.10 boundary refusals, pinned through the SHIPPED compiler.

Plan: `plans/A11_ZERO_DIVERGE_PLAN.md` §2.3 (B1–B5) + the user's R24 decision (`random.seed` ->
`boundary:unseedable-random`). Each class is a LOUD compile-time refusal in v0.2.10 (lifted in
v0.2.11, pythscribe #609), implemented once in `crates/pyths_codegen_js/src/boundary.rs` and
surfaced at the `emit_module` seam, so every entry point refuses: these SPOTs drive BOTH
`pyths compile` (the conformance harness's stdout arms) and `pyths run` (the autotester arm, which
before this batch shipped the throwing artifact and reported a RUN-time failure).

Per class, the paired control:
  * `test_refused`  — the refused SPOT exits non-zero from the COMPILE phase (rc 1/2, no panic, no
    artifact written, never "Node.js execution failed"), and stderr names the construct, the
    registered `boundary:<class>`, the version and the lift. RED on a compiler that stops refusing
    (the pre-batch bundled binary `pythscribe/_bin/pyths.exe` makes every one of these RED);
  * `test_twin`     — the near-miss twin (the admitted neighbour the plan names: str receiver /
    Exception subclass / `super().m()` / an awaited coroutine + a `.send`-driven GENERATOR / the
    `try: enumerate` probe + `class M(map)` / unseeded `random`) still compiles, runs under node
    and prints EXACTLY what CPython 3.14 prints — a live differential, not a recorded value.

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

ISSUE = "see the coverage policy in docs/known-limitations.md"
# the issue each class's diagnostic names, when it is not the #609 lift (exception groups have no
# runtime and no planned lift: the refusal names #619 and no lift version)
CLASS_ISSUE = {"exception-group": ("exception groups have no runtime",)}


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


def _run(argv: list[str], cwd: Path, env_extra: dict | None = None) -> subprocess.CompletedProcess:
    env = os.environ | {"PYTHS_NO_CACHE": "1", "PYTHONIOENCODING": "utf-8", "PYTHONHASHSEED": "0",
           **(env_extra or {})}
    return subprocess.run(argv, cwd=str(cwd), env=env, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=180)


def _norm(s: str) -> str:
    return s.replace("\r\n", "\n")


# class -> ("refused": [(construct needle in the diagnostic, refused SPOT)], "twins": [admitted
# near-miss twin]). Review r1 (B-1 / SF1 / SF2) widened B4 and R24 to LISTS: every arm that
# slipped past the single twin/SPOT is pinned on its own.
CASES = {
    # 609a LIFTED (plans/PLAN_609a.md): the former refused SPOT is a "lifted" row now -- it must
    # compile, run and print exactly CPython's output (the paired flip of the refusal).
    "bytes-method": {
        "refused": [],
        "lifted": ['print(b"abba".partition(b"b"), bytearray(b"foo").center(6), b"a,b".split(b","))\n'],
        # the str receiver + the admitted bytes methods
        "twins": [
            'print("abba".partition("b"))\n'
            'print(b"abba".count(b"b"), b"ab".find(b"b"), b"ab".startswith(b"a"), b"ab".endswith(b"b"))\n'
            'print(b"abc".index(b"c"), b"abcb".rfind(b"b"), b"abcb".rindex(b"b"))\n',
        ],
    },
    "builtin-subclass": {
        # 609c: RETIRED (M1 lifted the structural family, M2 the primitive one; spec
        # 15-10-26-lib-builtin-subclass I9) -- the former refused SPOTs run as CPython
        "refused": [],
        "lifted": [
            "class Base1:\n    def __init__(self, *args):\n        print('Base1.__init__', args)\n"
            "class Ctuple1(Base1, tuple):\n    pass\na = Ctuple1()\nprint(len(a))\n",
            "class S(str):\n    pass\nprint(S('a') == 'a', 'a' == S('a'), type(S('a') + 'b').__name__)\n",
        ],
        # Exception subclass + a user base
        "twins": [
            "class MyExc(Exception):\n    pass\nclass Base:\n    def who(self):\n        return 'base'\n"
            "class D(Base):\n    pass\ntry:\n    raise MyExc('boom')\nexcept MyExc as e:\n    print('caught', e)\n"
            "print(D().who())\n",
        ],
    },
    "object-model-dunder": {
        "refused": [(
            "`super(...)` used as a value",
            "class A:\n    def m(self):\n        return str(super())[:7]\nclass B(A):\n    pass\nprint(B().m())\n",
        )],
        # the admitted super forms + the admitted dunders
        "twins": [
            "class A:\n    x = 1\n    def __init__(self):\n        self.y = 2\n    def m(self):\n        return 'A.m'\n"
            "    def __repr__(self):\n        return 'A()'\n    def __eq__(self, other):\n        return True\n"
            "class B(A):\n    def m(self):\n        return super().m() + '/' + super(B, self).m() + '/' + str(super().x)\n"
            "b = B()\nprint(b.m(), repr(b), b == 3, type(b).__name__)\n",
        ],
    },
    "coroutine-as-value": {
        # 609b LIFTED (plans/PLAN_609b.md): the B4 evidence is now the protocol-mode SWITCH; the
        # three former refused SPOTs are "lifted" rows (compile, run, match CPython). The class's
        # only residual refusal: an await inside a comprehension of a protocol-mode coroutine.
        "refused": [
            ("inside a comprehension",
             "async def h(x):\n    return x\nasync def g():\n    return [await h(x) for x in range(2)]\n"
             "c = g()\ntry:\n    c.send(None)\nexcept StopIteration as e:\n    print(e.value)\n"),
        ],
        "lifted": [
            # (b) a name bound from the un-awaited call, driven (mp async_def)
            "async def foo():\n    print('foo')\ncoro = foo()\ntry:\n    coro.send(None)\nexcept StopIteration:\n"
            "    print('StopIteration')\n",
            # (c) a parameter that receives it (mp async_for's `run_coro(coro0())`)
            "def run_coro(c):\n    print('== start ==')\n    try:\n        c.send(None)\n    except StopIteration:\n"
            "        print('== finish ==')\nasync def coro0():\n    print('coro0')\nrun_coro(coro0())\n",
            # (a) the call is the receiver
            "async def foo():\n    pass\ntry:\n    foo().send(None)\nexcept StopIteration:\n    print('done')\n",
        ],
        "twins": [
            # an awaited coroutine under asyncio.run + a GENERATOR driven by .send (not a coroutine)
            "import asyncio\nasync def f(x):\n    return x + 1\nasync def main():\n    print(await f(1))\n"
            "asyncio.run(main())\n"
            "def gen():\n    got = yield 1\n    print('got', got)\n    yield 2\n"
            "g = gen()\nprint(next(g))\nprint(g.send('hi'))\n",
            # review B-1 / SF2 — the arms that slipped, each in a module that calls `.send`:
            # STARRED: the websockets broadcast idiom (an AWAITED transport .send + gather(*[...]))
            "import asyncio\nclass WS:\n    def __init__(self, i):\n        self.i = i\n"
            "    async def send(self, m):\n        print('send', self.i, m)\n"
            "async def notify(ws, m):\n    await ws.send(m)\n"
            "async def main():\n    clients = [WS(1), WS(2)]\n    await asyncio.gather(*[notify(c, 'hi') for c in clients])\n"
            "asyncio.run(main())\n",
            # LIST + ASSIGNED: a SYNC channel .send + `tasks = [...]; await gather(*tasks)`
            "import asyncio\nclass Chan:\n    def send(self, m):\n        print('chan', m)\nch = Chan()\nch.send('start')\n"
            "async def fetch(i):\n    return i * 2\n"
            "async def main():\n    tasks = [fetch(i) for i in range(3)]\n    print(await asyncio.gather(*tasks))\n"
            "asyncio.run(main())\n",
            # ASYNC FOR over an async generator, with an unrelated `.send`
            "import asyncio\nclass Q:\n    def send(self, x):\n        print('q', x)\nQ().send(1)\n"
            "async def agen():\n    for i in range(3):\n        yield i\n"
            "async def main():\n    async for x in agen():\n        print(x)\nasyncio.run(main())\n",
            # ASSIGNED then AWAITED: `c = work(); print(await c)` beside a socket .send
            "import asyncio\nclass Sock:\n    def send(self, b):\n        print('sock', b)\nSock().send(b'x')\n"
            "async def work():\n    return 7\nasync def main():\n    c = work()\n    print(await c)\nasyncio.run(main())\n",
            # the fire-and-forget hook form beside a socket .send (the module doc's admitted case).
            # (`use_effect` itself is a React-hook intrinsic the compiler lowers to `useEffect`
            # even when the user defines it — a separate naming-collision find, backlog_v0.2.11 —
            # so the stub carries a neutral name; the shape under test is the lambda.)
            "class Sock:\n    def send(self, m):\n        print('sock', m)\nsock = Sock()\nsock.send('ping')\n"
            "async def load():\n    pass\ndef register_effect(f, deps):\n    print('effect registered', len(deps))\n"
            "register_effect(lambda: load(), [])\n",
        ],
    },
    "builtin-iterator-as-value": {
        "refused": [],
        "lifted": ['print(type(enumerate([])) == enumerate, isinstance(zip(), zip), type(iter([])), next(map(str, [1])))\n'],
        # calls, the MicroPython feature probe, a subclass base
        "twins": [
            "try:\n    enumerate\nexcept NameError:\n    print('SKIP')\n"
            'print(list(enumerate(["a", "b"])), list(map(str, [1, 2])), list(zip([1], [2])), list(reversed([1, 2])))\n'
            "class mymap(map):\n    pass\nprint(list(mymap(lambda x: x + 10, range(4))))\n",
        ],
    },
    "exception-group": {
        # PEP 654 has no runtime: `except*` and any read of the two unbound builtin names are refused
        "refused": [
            ("`ExceptionGroup`", "try:\n    c = ExceptionGroup\nexcept NameError:\n    c = None\nprint(c is not None)\n"),
            ("`BaseExceptionGroup`", "try:\n    c = BaseExceptionGroup\nexcept NameError:\n    c = None\nprint(c is not None)\n"),
            ("`ExceptionGroup`", "print('before')\ng = ExceptionGroup('m', [ValueError(1)])\nprint(g.exceptions)\n"),
            ("`except*`", "print('before')\ntry:\n    raise ValueError(1)\nexcept* ValueError as eg:\n    print(eg.exceptions)\n"),
            ("`BaseExceptionGroup`", "class G(BaseExceptionGroup):\n    pass\nprint(G)\n"),
        ],
        # a user binding of the name, a class of that name (each inside a function: a MODULE binding of a builtin name
        # is refused by its own key, `LINC:B`), and the plain `except` twin
        "twins": [
            "def run():\n    ExceptionGroup = ValueError\n    try:\n        raise ExceptionGroup('x')\n    except ValueError as e:\n        print('caught', e)\nrun()\n",
            "def run():\n    class BaseExceptionGroup(Exception):\n        pass\n    try:\n        raise BaseExceptionGroup('m')\n    except BaseExceptionGroup as e:\n        print(type(e).__name__, e)\nrun()\n",
            "try:\n    raise ValueError(1)\nexcept (TypeError, ValueError) as e:\n    print('plain', e)\n",
        ],
    },
    "unseedable-random": {
        "refused": [],
        # every seeding form the refusal covered (review SF1) now reproduces CPython's stream
        "lifted": [
            "import random\nrandom.seed(1234)\nprint(random.random())\n",
            "import random\nprint(random.Random(42).randint(1, 100))\n",
            "from random import *\nseed(42)\nprint(randint(1, 100))\n",
            "import random\ns = random.seed\ns(42)\nprint(random.randint(1, 100))\n",
            "import random\nr = random.Random()\nr.seed(42)\nprint(r.randint(1, 100))\n",
        ],
        "twins": [
            "import random\nx = random.random()\nprint(0 <= x < 1)\nprint(random.randint(1, 1), random.choice([7]))\n",
            # the zero-argument entropy re-seed and the unseeded constructor (nondeterministic in both)
            "import random\nrandom.seed()\nr = random.Random()\nprint(0 <= r.random() < 1, r.randint(3, 3))\n",
            # the star import without seeding
            "from random import *\nprint(randint(1, 1), choice([7]))\n",
        ],
    },
}

REFUSED = [(cls, i) for cls in sorted(CASES) for i in range(len(CASES[cls]["refused"]))]
TWINS = [(cls, i) for cls in sorted(CASES) for i in range(len(CASES[cls]["twins"]))]
LIFTED = [(cls, i) for cls in sorted(CASES) for i in range(len(CASES[cls].get("lifted", [])))]


@pytest.mark.parametrize("cls,i", REFUSED, ids=[f"{c}-{i}" for c, i in REFUSED])
def test_refused(cls: str, i: int, tmp_path: Path):
    """The refused SPOT fails in the COMPILE phase on both entry points, naming the construct."""
    pyths = _pyths()
    needle, spot = CASES[cls]["refused"][i]
    src = tmp_path / f"spot_{cls.replace('-', '_')}_{i}.ps"
    src.write_text(spot, encoding="utf-8")
    out = tmp_path / "spot.js"

    r = _run([str(pyths), "compile", str(src), "-o", str(out)], tmp_path)
    assert r.returncode in (1, 2), f"compile must refuse (rc 1/2), got {r.returncode}:\n{r.stdout}\n{r.stderr}"
    assert "panicked" not in r.stderr, r.stderr
    assert not out.exists(), "a refused program must not write an artifact"
    for want in (f"boundary:{cls}", needle, "v0.2.10", *CLASS_ISSUE.get(cls, (ISSUE,)), "error:"):
        assert want in r.stderr, f"stderr must carry {want!r}:\n{r.stderr}"

    gate_node()
    r2 = _run([str(pyths), "run", str(src)], tmp_path)
    assert r2.returncode in (1, 2), f"run must refuse in the compile phase:\n{r2.stdout}\n{r2.stderr}"
    assert f"boundary:{cls}" in r2.stderr, r2.stderr
    assert "Node.js execution failed" not in r2.stderr, \
        f"the refusal must be the COMPILE phase, never a node throw after output:\n{r2.stderr}"
    assert r2.stdout.strip() == "", f"nothing may run before a compile-time refusal: {r2.stdout!r}"


@pytest.mark.parametrize("cls,i", TWINS, ids=[f"{c}-{i}" for c, i in TWINS])
def test_twin(cls: str, i: int, tmp_path: Path):
    """The admitted near-miss twin compiles, runs and prints exactly CPython 3.14's stdout."""
    pyths = _pyths()
    oracle = _oracle()
    gate_node()
    twin = CASES[cls]["twins"][i]
    src = tmp_path / f"twin_{cls.replace('-', '_')}_{i}.ps"
    src.write_text(twin, encoding="utf-8")

    r = _run([str(pyths), "run", str(src)], tmp_path)
    assert r.returncode == 0, f"the twin must compile and run clean:\n{r.stdout}\n{r.stderr}"
    assert "boundary:" not in r.stderr, f"the twin must not be refused:\n{r.stderr}"
    py = _run([*oracle, "-X", "utf8", str(src)], tmp_path)
    assert py.returncode == 0, f"oracle failed on the twin:\n{py.stderr}"
    assert _norm(r.stdout) == _norm(py.stdout), \
        f"twin diverges from CPython\n--- pyths ---\n{r.stdout}\n--- CPython ---\n{py.stdout}"
    assert py.stdout.strip(), "the twin must print something (an empty differential proves nothing)"


@pytest.mark.parametrize("cls,i", LIFTED, ids=[f"{c}-{i}" for c, i in LIFTED])
def test_lifted(cls: str, i: int, tmp_path: Path):
    """609a: the former refused SPOT of a LIFTED class compiles, runs and prints exactly CPython's
    stdout (RED on the v0.2.10 refusing compiler, which rejects it at compile time)."""
    pyths = _pyths()
    oracle = _oracle()
    gate_node()
    src = tmp_path / f"lifted_{cls.replace('-', '_')}_{i}.ps"
    src.write_text(CASES[cls]["lifted"][i], encoding="utf-8")
    r = _run([str(pyths), "run", str(src)], tmp_path)
    assert r.returncode == 0, f"the lifted SPOT must compile and run clean:\n{r.stdout}\n{r.stderr}"
    assert "boundary:" not in r.stderr, f"a lifted class must not be refused:\n{r.stderr}"
    py = _run([*oracle, "-X", "utf8", str(src)], tmp_path)
    assert py.returncode == 0, f"oracle failed on the lifted SPOT:\n{py.stderr}"
    assert _norm(r.stdout) == _norm(py.stdout), \
        f"lifted SPOT diverges from CPython\n--- pyths ---\n{r.stdout}\n--- CPython ---\n{py.stdout}"
    assert py.stdout.strip(), "the lifted SPOT must print something"
