"""A view onto WebAssembly linear memory must not outlive a memory growth: the pip host and the data engine.

The pip host never holds a pointer, `memoryview` or ctypes buffer over linear memory past the call that made it:
every read is wasmtime-py's `Memory.read` (it re-derives the buffer pointer and the size, then copies) and every
write is `Memory.write` (the same). These rows force a growth between where a pointer is computed and where it is used,
on every boundary path, and judge the result exactly against CPython 3.14.7:

  * `ServerKernel.call` (a fresh instance per row, so every growth row grows): a small list then a list whose
    allocation grows memory then a `str` record that grows it again (the marshal), a kernel that grows memory then
    has its read-back list and its `str` result decoded (the write-back and the result), a kernel that grows memory
    before it reads its list param; each row proves it grew (`heap_bytes` past the fresh instance's);
  * the data engine (`Series.map(f, engine=wasm(fallback="raise"))` vs `Series.map(f)`): K1 kernels of every result
    decoding path (INT64, FLOAT64, BOOL, UTF8, an Optional INT64 with its validity bitmap) x row counts across the
    64 KiB page x chunk sizes (one crossing, chunks that cross the page, many small chunks), the chunk sizes ascending
    so each run grows the engine instance's memory past the previous run's.

Paired control: wasmtime's `Memory.read` replaced by a read clamped to the extent the instance had at its first read
(a view cached before the growth) turns rows of both groups RED.
"""
from __future__ import annotations

import math
import struct
import warnings

import pytest

from conftest import gate, gate_import, import_module_from

pd = gate_import("pandas")
np = gate_import("numpy")

from m3_common import engine_env  # noqa: E402,F401
from pythscribe import wasm  # noqa: E402

warnings.filterwarnings("ignore", category=RuntimeWarning)

CALL_KERNELS = '''from pythscribe import wasm


@wasm
def two(xs: list[float], ys: list[float], s: str) -> float:
    return xs[0] + ys[len(ys) - 1] + len(s)


@wasm
def mut_s(xs: list[float], n: int) -> str:
    xs[0] = 2.0
    xs[len(xs) - 1] = 3.0
    return "ab" * n


@wasm
def grow_then_sum(xs: list[float], n: int) -> float:
    t = "z" * n
    s = 0.0
    for x in xs:
        s += x
    return s + len(t)


@wasm
def isum_s(xs: list[int], s: str) -> int:
    t = 0
    for x in xs:
        t += x
    return t + len(s)


@wasm
def bcount_s(xs: list[bool], s: str) -> int:
    t = 0
    for x in xs:
        if x:
            t += 1
    return t + len(s)
'''

ENGINE_KERNELS = '''def tri(x: int) -> int:
    return x * 3 - 7


def half(x: float) -> float:
    return x * 0.5 - 0.25


def m3(x: int) -> bool:
    return x % 3 == 0


def rep(x: int) -> str:
    return "ab" * (x % 9) + "é"


def opt(x: int) -> int | None:
    return None if x % 5 == 0 else x + 1
'''

PAGE = 65536


def _bits(x: float) -> str:
    return struct.pack(">d", x).hex()


def _same(a, b) -> bool:
    if type(a) is not type(b):
        return False
    if isinstance(a, float):
        return _bits(a) == _bits(b)
    if isinstance(a, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    if isinstance(a, tuple):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    return a == b


def _oracle(src: str) -> dict:
    ns: dict = {}
    exec(compile(src.replace("from pythscribe import wasm", "def wasm(f):\n    return f"), "<e29d>", "exec"), ns)  # noqa: S102
    return ns


def call_rows() -> list[tuple]:
    """(kernel, param types, args, read-back, return type, grows): `grows` = the row must grow a fresh instance."""
    rows = []
    for ny in (1, PAGE // 8 - 1, PAGE // 8, PAGE // 8 + 1, 1 << 17):
        for ns in (0, PAGE - 4, 1 << 18):
            xs, ys = [1.25, -0.0], [0.5] * max(ny - 1, 0) + [7.0]
            rows.append(("two", ["list[float]", "list[float]", "str"], [xs, ys, "q" * ns], [], "float",
                         ny >= 1 << 17 or ns >= 1 << 18))
    for n in (3, PAGE // 2 - 2, 1 << 17, 1 << 20):
        for m in (1, 5, PAGE // 8 + 1):
            rows.append(("mut_s", ["list[float]", "int"], [[1.0] * m, n], [0], "str", n >= 1 << 17))
    for n in (1, PAGE, 1 << 22):
        for m in (1, 1000, PAGE // 8 + 3):
            rows.append(("grow_then_sum", ["list[float]", "int"], [[0.25] * m, n], [], "float", n >= 1 << 22))
    for m in (1, PAGE // 8 - 1, PAGE // 8 + 1, 1 << 17):
        for ns in (0, 1 << 18):
            rows.append(("isum_s", ["list[int]", "str"], [[(k * 7919) % 2 ** 40 - 2 ** 39 for k in range(m)], "é" * ns],
                         [], "int", m >= 1 << 17 or ns >= 1 << 18))
    for m in (1, PAGE // 4 - 1, PAGE // 4 + 1, 1 << 18):
        for ns in (0, 1 << 18):
            rows.append(("bcount_s", ["list[bool]", "str"], [[k % 3 == 0 for k in range(m)], "x" * ns], [], "int",
                         m >= 1 << 18 or ns >= 1 << 18))
    return rows


@pytest.fixture(scope="module")
def call_kernels(tmp_path_factory):
    from m3_common import release_pyths
    p = release_pyths()
    gate(p is not None, "a release `pyths` (target/release) is required")
    import os
    os.environ.setdefault("PYTHSCRIBE_PYTHS", str(p))
    from pythscribe.build import build_module
    d = tmp_path_factory.mktemp("e29d_call")
    src = d / "k.py"
    src.write_text(CALL_KERNELS, encoding="utf-8")
    build_module(src, force=True, quiet=True)
    return d / "__pythscribe__"


def run_call_rows(art) -> dict:
    from pythscribe.runtime import ServerKernel
    ns = _oracle(CALL_KERNELS)
    res = {"rows": 0, "correct": 0, "wrong": [], "grew": 0}
    for fn, types, args, rb, rt, grows in call_rows():
        res["rows"] += 1
        k = ServerKernel.from_wasm(art / fn / f"{fn}.wasm", name=fn)  # a fresh instance: its memory is the module's initial
        mine = [list(a) if isinstance(a, list) else a for a in args]
        theirs = [list(a) if isinstance(a, list) else a for a in args]
        try:
            # the fresh instance's extent: the same kernel on one-element lists, an empty str, n = 0 (grows nothing)
            small = [[a[0]] if isinstance(a, list) else ("" if isinstance(a, str) else 0) for a in args]
            base = k.call(fn, types, small, read_back=rb, return_type=rt, fuel=None).heap_bytes
            r = k.call(fn, types, mine, read_back=rb, return_type=rt, fuel=None)
            got = ("ok", r.value, [mine[i] for i in rb])
            grew = r.heap_bytes > base
        except Exception as e:  # noqa: BLE001 -- judged: CPython raises nothing on these rows
            got, grew = ("raise", type(e).__name__, str(e)[:120]), False
        want = ("ok", ns[fn](*theirs), [theirs[i] for i in rb])
        ok = _same(got, want) and (grew or not grows)
        res["grew"] += grew
        if ok:
            res["correct"] += 1
        else:
            res["wrong"].append((fn, [len(a) if isinstance(a, (list, str)) else a for a in args], grows, grew,
                                 str(got)[:160]))
    return res


def test_call_rows_equal_cpython_under_forced_growth(call_kernels):
    r = run_call_rows(call_kernels)
    print(f"E29D-PIP-CALL rows={r['rows']} correct={r['correct']} wrong={len(r['wrong'])} grew={r['grew']}")
    assert not r["wrong"], r["wrong"][:5]
    assert r["grew"] >= sum(1 for row in call_rows() if row[-1]) > 0


# ------------------------------------------------------------------------------------------------ the data engine
ENGINE_LENS = (1, PAGE // 8 - 1, PAGE // 8 + 1, 3 * PAGE // 8 + 5)
ENGINE_CHUNKS = (7, 4096, PAGE // 8, 1 << 20)  # ascending: each run's chunks are larger than the previous run's


@pytest.fixture
def engine_kernels(engine_env, tmp_path):
    p = tmp_path / "e29d_engine_kernels.py"
    p.write_text(ENGINE_KERNELS, encoding="utf-8")
    return import_module_from(p)


def _series(fn: str, n: int):
    if fn == "half":
        vals = [((k * 2654435761) % 1000003) / 7.0 - 50000.0 for k in range(n)]
        if n > 2:
            vals[1], vals[2] = -0.0, float("nan")
        return pd.Series(vals, dtype="float64")
    return pd.Series([(k * 2654435761) % 1000003 - 500000 for k in range(n)], dtype="int64")


def _same_series(got, want) -> bool:
    if got.dtype != want.dtype or len(got) != len(want) or list(got.index) != list(want.index):
        return False
    for a, b in zip(got.tolist(), want.tolist()):
        if isinstance(b, float) and isinstance(a, float):
            if _bits(a) != _bits(b) and not (math.isnan(a) and math.isnan(b) and _bits(a) == _bits(b)):
                return False
        elif type(a) is not type(b) or (a != b and not (b is None and a is None)):
            if not (pd.isna(a) and pd.isna(b) and type(a) is type(b)):
                return False
    return True


def run_engine_rows(mod, monkeypatch) -> dict:
    res = {"rows": 0, "correct": 0, "wrong": []}
    for chunk in ENGINE_CHUNKS:
        monkeypatch.setenv("PYTHSCRIBE_ENGINE_CHUNK_ROWS", str(chunk))
        for fn in ("tri", "half", "m3", "rep", "opt"):
            f = getattr(mod, fn)
            for n in ENGINE_LENS:
                if chunk == 7 and n > PAGE // 8 + 1:
                    continue  # 7-row chunks of the longest column: covered by the 8193-row run, 3x the crossings
                s = _series(fn, n)
                res["rows"] += 1
                want = s.map(f)
                try:
                    got = s.map(f, engine=wasm(fallback="raise"))
                    ok = _same_series(got, want)
                    note = None if ok else (got.tolist()[:3], want.tolist()[:3])
                except Exception as e:  # noqa: BLE001 -- judged: CPython raises nothing here
                    ok, note = False, f"{type(e).__name__}: {str(e)[:120]}"
                if ok:
                    res["correct"] += 1
                else:
                    res["wrong"].append((fn, n, chunk, note))
    return res


def test_engine_rows_equal_cpython_across_chunks_and_pages(engine_kernels, monkeypatch):
    r = run_engine_rows(engine_kernels, monkeypatch)
    print(f"E29D-ENGINE rows={r['rows']} correct={r['correct']} wrong={len(r['wrong'])}")
    assert not r["wrong"], r["wrong"][:5]
    assert r["rows"] == len(ENGINE_CHUNKS) * 5 * len(ENGINE_LENS) - 5 * 1


# ------------------------------------------------------------------------------------------------ the paired control
def _stale_extent_read(monkeypatch):
    """A view cached before the growth: every read is clamped to the extent the instance had when it was first read."""
    import wasmtime
    orig = wasmtime.Memory.read
    seen: dict = {}

    def read(self, store, start=0, stop=None):
        key = (id(store), id(self))
        n0 = seen.setdefault(key, self.data_len(store))
        stop = n0 if stop is None else min(stop, n0)
        return orig(self, store, min(start, n0), stop)

    monkeypatch.setattr(wasmtime.Memory, "read", read)


def test_control_cached_extent_turns_call_rows_red(call_kernels, monkeypatch):
    _stale_extent_read(monkeypatch)
    r = run_call_rows(call_kernels)
    print(f"E29D-PIP-CALL-CONTROL rows={r['rows']} red={len(r['wrong'])}")
    assert r["wrong"], "the cached-extent control must turn a growth row RED"


def test_control_cached_extent_turns_engine_rows_red(engine_kernels, monkeypatch):
    _stale_extent_read(monkeypatch)
    r = run_engine_rows(engine_kernels, monkeypatch)
    print(f"E29D-ENGINE-CONTROL rows={r['rows']} red={len(r['wrong'])}")
    assert r["wrong"], "the cached-extent control must turn an engine row RED"
