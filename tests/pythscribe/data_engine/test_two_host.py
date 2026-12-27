"""The two-host engine gate (spine M5; requirements R-A3-1 / R-A3-2, validation V-A3-1 / V-A3-2).

An engine module is host-neutral: it imports nothing (R-A3-1), so the same module, given the same InBatch image,
produces the same bytes on wasmtime (the pip host) and on Chicory (a JVM host with no host functions at all). This gate
compiles a corpus of engine kernels through the SHIPPED path, captures each batch crossing the shipped host makes, and
replays it on three legs:

  * wasmtime, through the shipped `runtime._Instance` (its `_batch_alloc`, `layout.write_batch`, `status.reset_status`,
    in `call_batch`'s order); a binding check requires the shipped crossing's own result to equal the replay's;
  * the Chicory interpreter and the Chicory bytecode compiler (`chicory/TwoHost.java`, compiled from source on every
    run against jars pinned by sha256 in `scripts/pip_suite_gate.sh`).

The observation per kernel: the import section as each host parses it, the fresh-instance memory (pages + sha256) and
heap pointer, the allocation pointers, the return value, the OutRecord, the result validity / offsets / data, and
after the call the sha256 of the WHOLE linear memory, its size and every exported global. The comparator is
union-keyed: a kernel or field one leg lacks is a mismatch.

What it guards is the IMPORT rule, not "runs in the JVM": a green arm is no claim that a kernel runs in production on a
JVM. The paired controls: a kernel with a host import fails to instantiate on Chicory and is refused by
the shipped loader; a dict-literal UDF is refused at admission; a mutated kernel turns the comparison RED; the count
gate is RED below 10; the module scan excludes a tag-section / EH-opcode / importing module and the exclusion-list
assertion is RED when it changes; a missing JDK, jar or harness FAILS under PYTHSCRIBE_REQUIRE_ORACLE.
"""
from __future__ import annotations

import hashlib
import math
import os
import random
import re
import shutil
import struct
import subprocess
import sys
import textwrap
import warnings
from pathlib import Path

import pytest

from conftest import gate, gate_import

pd = gate_import("pandas")
np = gate_import("numpy")
wt = gate_import("wasmtime")

from m3_common import compiler_fault, engine_env  # noqa: E402,F401
from pythscribe import wasm  # noqa: E402

warnings.filterwarnings("ignore", category=RuntimeWarning)

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
HARNESS = HERE / "chicory" / "TwoHost.java"
GATE_SCRIPT = REPO / "scripts" / "pip_suite_gate.sh"
JARS_ENV = "PYTHSCRIBE_CHICORY_JARS"
MIN_KERNELS = 10  # R-A3-2's count gate
# the modules the scan excludes from the Chicory arm, by kernel name (main emits no Wasm EH and no import: none)
EXPECTED_EXCLUSIONS: dict[str, str] = {}
LEGS = ("interp", "compiler")
TEXT_KEYS = ("imports", "result_types", "globals", "instantiate_error", "harness_error", "trap")


# ---------------------------------------------------------------------------------------------- the kernel corpus
# Module-level defs: the engine reads and binds their source (R-A1-9). The first two are denplan evidence 4.3's.
def payoff(balance: float) -> float:
    months = 0
    b = balance * 100.0 + 1000.0
    while b > 0.0 and months < 600:
        b = b * 1.01 - 50.0
        months += 1
    return float(months)


def luhn(card: str) -> bool:
    total = 0
    n = len(card)
    for i in range(n):
        d = ord(card[n - 1 - i]) - 48
        if i % 2 == 1:
            d = d * 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def imix(x: int) -> int:
    return x % 7 - x // 1000


def dbl(x: float) -> float:
    return x * 2.0 + 0.25


def kind(x: float | None) -> int:
    return 2 if x is None else (1 if math.isnan(x) else 0)


def opt_int(x: int) -> int | None:
    return None if x < 0 else x // 2


def pos(x: float) -> bool:
    return x > 1.0


def bnot(x: bool) -> bool:
    return not x


def slen(s: str) -> int:
    return len(s)


def bang(s: str) -> str:
    return s + "!"


def div(x: int, k: int) -> float:
    return x / k


def fresh_nan(x: float) -> float:
    return x - x


def total_row(row) -> float:
    return row["a"] * 2.0 + row["b"]


def trunc(x: float) -> int:
    return int(x)


# V-A3-1's control kernel: a `math.*` call refused on the engine path by admission on the shipped compiler. Its
# `float,bool` cell has no engine op row by design (R-A3-12; pinned by engine_ops.rs
# `the_refused_operations_have_no_row`); the planted import SOURCE (`engine_math_host_import`) admits it, lowered to a
# host `math` import
def atan2_k(x: float) -> float:
    return math.atan2(x, x > 0.0)


# the mutant sources (the mutation control): one constant / one operator changed
def dbl_mut(x: float) -> float:
    return x * 2.0 + 0.5


def imix_mut(x: int) -> int:
    return x % 7 + x // 1000


def _floats(n: int, seed: int) -> list:
    rng = random.Random(seed)
    edge = [0.0, -0.0, 1.0, -1.0, 0.5, -0.5, 1.5, 1e300, -1e300, 5e-324, -5e-324, math.inf, -math.inf, math.nan,
            -math.nan, 2.0 ** 53, 2.0 ** 53 + 2, 12.25, 59.9]
    return edge + [rng.uniform(-80.0, 80.0) for _ in range(n - len(edge))]


def _ints(n: int, seed: int) -> list:
    rng = random.Random(seed)
    edge = [0, 1, -1, 2, -2, 999, 1000, -1000, 2 ** 31 - 1, -2 ** 31, 2 ** 53, 2 ** 53 + 1, 2 ** 63 - 1, -2 ** 63]
    return edge + [rng.randint(-10 ** 12, 10 ** 12) for _ in range(n - len(edge))]


def _strs(n: int, seed: int) -> list:
    rng = random.Random(seed)
    edge = ["", "0", "a", "\x00", "\U0001f600", "é", "4111111111111111", "79927398713"]
    return edge + ["".join(str(rng.randint(0, 9)) for _ in range(rng.randint(1, 19))) for _ in range(n - len(edge))]


N = 160


def _corpus() -> list[tuple[str, object, object]]:
    """(name, the call through the shipped engine, the kernel function). Each call is the ONE public entry its lane
    reaches (Series.map, or DataFrame.apply(axis=1) for the K2 row kernel)."""
    E = wasm(fallback="raise")
    fl = pd.Series(_floats(N, 1))
    it = pd.Series(_ints(N, 2), dtype="int64")
    st = pd.Series(_strs(N, 3), dtype="str")
    of = pd.Series(_floats(N, 4)[:N - 3] + [None, None, 2.5], dtype="Float64")
    bo = pd.Series([bool(i % 3) for i in range(N)], dtype="bool")
    small = pd.Series([v for v in _floats(N, 5) if math.isfinite(v) and abs(v) < 1e15], dtype="float64")
    frame = pd.DataFrame({"a": _floats(N, 6), "b": _floats(N, 7)})
    return [
        ("payoff", lambda: fl.map(payoff, engine=E), payoff),
        ("luhn", lambda: st.map(luhn, engine=E), luhn),
        ("imix", lambda: it.map(imix, engine=E), imix),
        ("dbl", lambda: fl.map(dbl, engine=E), dbl),
        ("kind", lambda: of.map(kind, engine=E), kind),
        ("opt_int", lambda: it.map(opt_int, engine=E), opt_int),
        ("pos", lambda: fl.map(pos, engine=E), pos),
        ("bnot", lambda: bo.map(bnot, engine=E), bnot),
        ("slen", lambda: st.map(slen, engine=E), slen),
        ("bang", lambda: st.map(bang, engine=E), bang),
        ("div", lambda: it.map(div, engine=E, k=3), div),
        ("fresh_nan", lambda: fl.map(fresh_nan, engine=E), fresh_nan),
        ("total_row", lambda: frame.apply(total_row, axis=1, engine=E), total_row),
        ("trunc", lambda: small.map(trunc, engine=E), trunc),
    ]


# ---------------------------------------------------------------------------------------------- capture
class Crossing:
    """One batch crossing as the shipped host made it: the module bytes and the sandbox it ran in, the export, and
    THE crossing itself as `runtime._Instance.call_batch` saw it (its wire columns, constant slots and keyword
    arguments, and its `BatchResult` or the exception it raised); around it, what the shipped `run_batch` returned or
    raised, and what the public call (`Series.map` / `DataFrame.apply`) returned or raised."""

    def __init__(self, name, data, export, sandbox=None):
        self.name, self.data, self.export, self.sandbox = name, data, export, sandbox
        self.calls: list[dict] = []  # each shipped `_Instance.call_batch`: columns, args, kw, result | error
        self.result = None  # run_batch's ResultColumn
        self.chunks: list | None = None
        self.error: BaseException | None = None  # what run_batch raised
        self.outer_error: BaseException | None = None  # what the public call raised
        self.outer_ran = False

    @property
    def call(self) -> dict:
        assert len(self.calls) == 1, f"{self.name}: expected ONE shipped crossing (`call_batch`), saw {len(self.calls)}"
        return self.calls[0]

    @property
    def columns(self):
        return self.call["columns"]

    @property
    def constants(self):
        return self.call["args"]

    @property
    def n_rows(self):
        return self.call["kw"].get("n_rows")


def capture(monkeypatch, name: str, call, fn) -> Crossing:
    """Run `call` (the public entry) through the shipped engine with `run_batch` AND the crossing it makes
    (`runtime._Instance.call_batch`) recorded, outcome included; exactly one crossing is required. Nothing is
    swallowed: every exception is recorded where it was raised and judged by `shipped_binding`."""
    from pythscribe import runtime as R
    from pythscribe.data import engine as E

    real, real_cb = E.run_batch, R._Instance.call_batch
    got: list[Crossing] = []

    def recording(kernel, batch_export, columns, constants=(), **kw):
        mods = _engine_modules()
        data = mods.get(id(kernel))
        assert data is not None, f"{name}: the crossing's kernel is not one of the engine's compiled modules"
        c = Crossing(name, data, batch_export, getattr(kernel, "sandbox", None))
        got.append(c)
        try:
            c.result = real(kernel, batch_export, columns, constants, **kw)
            c.chunks = list(c.result.chunks) if c.result.chunks is not None else None  # the assembler consumes them
        except BaseException as e:
            c.error = e
            raise
        return c.result

    def crossing(self, fn_, columns, args, **kw):
        rec = {"fn": fn_, "columns": list(columns), "args": list(args), "kw": dict(kw), "result": None, "error": None}
        if got:
            got[-1].calls.append(rec)
        try:
            rec["result"] = real_cb(self, fn_, columns, args, **kw)
        except BaseException as e:
            rec["error"] = e
            raise
        return rec["result"]

    monkeypatch.setattr(E, "run_batch", recording)
    monkeypatch.setattr(R._Instance, "call_batch", crossing)
    try:
        call()
    except BaseException as e:  # recorded, judged by the binding (never "pass")
        if not isinstance(e, Exception):
            raise
        if got:
            got[-1].outer_error = e
    finally:
        monkeypatch.setattr(E, "run_batch", real)
        monkeypatch.setattr(R._Instance, "call_batch", real_cb)
    assert len(got) == 1, f"{name}: expected ONE batch crossing, saw {len(got)}"
    got[0].outer_ran = True
    return got[0]


def _udfs():
    import gc

    from pythscribe.data.engine import WasmUdf

    return [o for o in gc.get_objects() if isinstance(o, WasmUdf)]


def _engine_modules() -> dict:
    """{id(server): module bytes} of every engine module the live UDFs may run NOW, read as the engine reads one: the
    UDF's current kernel-validity record, each of its kernel keys (`_kernels.keys()`), through `_admitted` (the
    authority's `Record.verdict` under the compiler identity usable now)."""
    out = {}
    for u in _udfs():
        rec = u._current()
        for key in u._kernels.keys():
            k = u._admitted(rec, key)
            if k is not None:
                out[id(k.server)] = k.bytes
    return out


# ---------------------------------------------------------------------------------------------- the module scan
def sections(data: bytes) -> list[tuple[int, bytes]]:
    assert data[:8] == b"\0asm\x01\0\0\0", "not a wasm v1 module"
    out, i = [], 8
    while i < len(data):
        sid = data[i]
        i += 1
        size, i = _leb(data, i)
        out.append((sid, data[i:i + size]))
        i += size
    return out


def _leb(b: bytes, i: int) -> tuple[int, int]:
    r = s = 0
    while True:
        x = b[i]
        i += 1
        r |= (x & 0x7F) << s
        s += 7
        if not x & 0x80:
            return r, i


def scan(data: bytes) -> str | None:
    """Why a module is excluded from the Chicory arm, or None. The arm admits only modules with no import, no tag
    section (13) and no exception-handling instruction (the module must validate with Wasm EH disabled)."""
    ids = [sid for sid, _ in sections(data)]
    for sid, body in sections(data):
        if sid == 2 and _leb(body, 0)[0]:
            return "imports"
    if 13 in ids:
        return "tag-section"
    cfg = wt.Config()
    cfg.wasm_exceptions = False
    try:
        wt.Module(wt.Engine(cfg), data)
    except wt.WasmtimeError as e:
        return f"invalid-without-eh: {str(e).splitlines()[0]}"
    return None


def arm(modules: dict[str, bytes]) -> tuple[list[str], dict[str, str]]:
    """The Chicory arm: (the admitted kernel names, the exclusions with their reasons)."""
    admitted, excluded = [], {}
    for name, data in modules.items():
        why = scan(data)
        if why is None:
            admitted.append(name)
        else:
            excluded[name] = why
    return admitted, excluded


def check_arm(admitted: list[str], excluded: dict[str, str], expected_exclusions: dict[str, str]) -> None:
    """THE count gate and the exclusion assertion (V-A3-2)."""
    assert set(excluded) == set(expected_exclusions), (
        f"the module scan excluded {sorted(excluded)} (reasons {excluded}); expected {sorted(expected_exclusions)}")
    assert len(admitted) >= MIN_KERNELS, f"the Chicory arm runs {len(admitted)} kernels, fewer than {MIN_KERNELS}"


# ---------------------------------------------------------------------------------------------- the wasmtime leg
def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _valtype(t) -> str:
    return str(t).lower()


def _norm_value(ty: str, v) -> int:
    """A wasm value as its raw bits (an f64 as its 64 bits, never a rounded decimal)."""
    if ty == "f64":
        return struct.unpack("<q", struct.pack("<d", v))[0] if isinstance(v, float) else int(v)
    if ty == "f32":
        return struct.unpack("<i", struct.pack("<f", v))[0] if isinstance(v, float) else int(v)
    if ty == "i32":
        return int(v) & 0xFFFFFFFF
    return int(v) & 0xFFFFFFFFFFFFFFFF


def import_list(data: bytes) -> str:
    m = wt.Module(wt.Engine(), data)
    kinds = {wt.FuncType: "function", wt.GlobalType: "global", wt.MemoryType: "memory", wt.TableType: "table"}
    return ",".join(f"{i.module}.{i.name}.{kinds.get(type(i.type), type(i.type).__name__.lower())}" for i in m.imports)


def wasmtime_leg(c: Crossing) -> dict:
    """The crossing replayed on the shipped wasmtime host, in `_Instance.call_batch`'s order, observed before the
    host restores the heap pointer."""
    from pythscribe.data import layout as L
    from pythscribe.runtime import ServerKernel
    from pythscribe.runtime import status as S

    rec: dict = {"imports": import_list(c.data)}
    # the shipped loader (its import check included), in the sandbox the shipped crossing ran in
    sk = ServerKernel(c.data, name=c.name, **({"sandbox": c.sandbox} if c.sandbox is not None else {}))
    inst = sk.new_instance()
    rec["instantiated"] = "1"
    st, mem = inst.store, inst.memory
    f = inst.exports.get(c.export)
    rec["result_types"] = ",".join(_valtype(t) for t in f.type(st).results)
    rec["init_pages"] = str(mem.size(st))
    rec["init_mem_sha256"] = _sha(bytes(mem.read(st, 0, mem.data_len(st))))
    rec["init_heap_ptr"] = str(inst.heap_ptr.value(st))
    kw = c.call["kw"]
    budget = None
    if sk.sandbox.metered:  # `_Instance.call_batch`'s fuel rule
        budget = sk.sandbox.fuel if kw.get("fuel") is None else kw["fuel"]
        st.set_fuel(budget)
    size = L.batch_size(c.columns, c.constants)
    base = inst._batch_alloc(st, size)
    out = inst._batch_alloc(st, L.OUT_RECORD_SIZE)
    rec["ptrs"] = f"{base},{out}"
    image = bytes(L.write_batch(c.columns, c.constants, base=base, n_rows=c.n_rows))
    mem.write(st, image, base)
    mem.write(st, bytes(L.OUT_RECORD_SIZE), out)
    srec = S.StatusRecord(st, inst.ovf, inst.err_code, inst.err_msg, mem, c.export, inst.refuse)
    S.reset_status(srec)
    rec["pre_mem_sha256"] = _sha(bytes(mem.read(st, 0, mem.data_len(st))))
    r, trap = None, None
    try:
        r = f(st, base, out)
        rs = [r] if not isinstance(r, (list, tuple)) else list(r)
        types = [_valtype(t) for t in f.type(st).results]
        rec["ret"] = ",".join(str(_norm_value(t, v)) for t, v in zip(types, rs))
    except (wt.Trap, wt.WasmtimeError) as e:
        rec["trap"] = "1"
        trap = e
    orec = bytes(mem.read(st, out, out + L.OUT_RECORD_SIZE))
    # the replay's OUTCOME, decided by THE shipped status authority over the replay's own observation, with the
    # shipped crossing's own arguments (row base, label and rerun callables, fuel)
    refuse = S.read_refuse(srec)
    kmsg = None
    mptr, mlen = struct.unpack_from("<II", orec, L.OUT_MSG)
    if trap is None and mptr and 0 <= mlen <= 1 << 20 and mptr + mlen <= mem.data_len(st):
        kmsg = bytes(mem.read(st, mptr, mptr + mlen)).decode("utf-8", errors="replace")
    expected: BaseException | None = None
    try:
        S.read_batch_status(c.export, r, orec, trap, refuse, row_base=kw.get("row_base", 0),
                            label_of=kw.get("label_of"), rerun=kw.get("rerun"), fuel=budget, kernel_message=kmsg)
    except Exception as e:
        expected = e
    in_desc = struct.unpack_from("<II", image, L.IN_HEADER_SIZE) if c.columns else (0, 0)
    rec["outrecord"] = orec.hex()
    rec.update(_result_buffers(orec, lambda a, b: bytes(mem.read(st, a, b)), mem.data_len(st)))
    rec["post_pages"] = str(mem.size(st))
    rec["post_mem_sha256"] = _sha(bytes(mem.read(st, 0, mem.data_len(st))))
    gl = []
    for e in sk._module.exports:
        if isinstance(e.type, wt.GlobalType):
            ty = _valtype(e.type.content)
            gl.append(f"{e.name}:{_norm_value(ty, inst.exports.get(e.name).value(st))}")
    rec["globals"] = ",".join(sorted(gl))
    return {"image": image, "allocs": (size, L.OUT_RECORD_SIZE), "rec": rec, "expected": expected, "orec": orec,
            "in_desc": in_desc}


def _result_buffers(orec: bytes, read, mem_size: int) -> dict:
    """The result buffers the OutRecord's descriptor points at, by the host's rule (`_Instance.call_batch`)."""
    from pythscribe.data import layout as L

    tag, _mk, n, _nc, vptr, optr, dptr, dlen = struct.unpack_from("<8I", orec, L.OUT_RESULT)
    utf8 = tag == L.UTF8
    vlen, olen = (n + 7) // 8, 4 * (n + 1)
    if dptr + dlen > mem_size or (vptr and vptr + vlen > mem_size) or (utf8 and optr + olen > mem_size):
        return {"descriptor_error": "1"}
    return {"data": read(dptr, dptr + dlen).hex() if dlen else "",
            "validity": read(vptr, vptr + vlen).hex() if vptr else "-",
            "offsets": read(optr, optr + olen).hex() if utf8 else "-"}


# which corpus kernels raise through the shipped crossing, and how: (exception class, refusal reason, global row).
# Every other kernel must NOT raise anywhere (crossing, run_batch, the public call): an unexpected exception is RED.
EXPECTED_RAISES: dict[str, tuple[str, str, int]] = {"div": ("WasmEngineRefusal", "int-truediv-inexact", 11)}


def exc_obs(e: BaseException | None):
    """An exception as an exact observation: class, message, args and every public attribute (reason, row, ...)."""
    if e is None:
        return None
    attrs = sorted((k, repr(v)) for k, v in vars(e).items() if not k.startswith("_"))
    return (type(e).__module__, type(e).__qualname__, str(e), repr(e.args), attrs)


def shipped_binding(c: Crossing, w: dict) -> None:
    """The replay IS the shipped crossing: the shipped `_Instance.call_batch` made exactly one crossing, and its WHOLE
    observable outcome equals the replay's -- on success every `BatchResult` field (result type tag, missing kind,
    length, null count, data, validity and offsets with their presence, the input descriptor), on failure the exact
    exception the shipped status authority decides for the replay's own observation (class, message, args,
    attributes). `run_batch` and the public call then carry that same outcome. Which kernels raise at all is pinned."""
    from pythscribe.data import layout as L

    rec, call = w["rec"], c.call
    exp = w["expected"]
    err = call["error"]
    pin = EXPECTED_RAISES.get(c.name)
    if pin is None:
        assert err is None, f"{c.name}: the shipped crossing raised unexpectedly: {exc_obs(err)}"
    else:
        assert err is not None, f"{c.name}: the shipped crossing did not raise; pinned {pin}"
        got = (type(err).__name__, getattr(err, "reason", None), getattr(err, "row", None))
        assert got == pin, f"{c.name}: the shipped crossing raised {got}, pinned {pin}"
    assert exc_obs(err) == exc_obs(exp), (
        f"{c.name}: outcome: the shipped crossing {'raised ' + repr(exc_obs(err)) if err else 'returned'}, but the status "
        f"authority decides {'a raise ' + repr(exc_obs(exp)) if exp else 'success'} for the replay")
    if err is not None:
        assert c.error is err, f"{c.name}: run_batch did not propagate the crossing's exception: {exc_obs(c.error)}"
        assert c.outer_error is err, f"{c.name}: the public call raised {exc_obs(c.outer_error)}, not the crossing's"
        return
    assert c.error is None and c.outer_error is None, (
        f"{c.name}: the crossing succeeded but run_batch / the public call raised: {exc_obs(c.error or c.outer_error)}")
    r = call["result"]
    tag, mk, n, nc, *_ = struct.unpack_from("<8I", w["orec"], L.OUT_RESULT)
    want = {"type_tag": tag, "missing_kind": mk, "length": n, "null_count": nc,
            "data": bytes.fromhex(rec["data"]),
            "validity": None if rec["validity"] == "-" else bytes.fromhex(rec["validity"]),
            "offsets": None if rec["offsets"] == "-" else bytes.fromhex(rec["offsets"]),
            "in_type_tag": w["in_desc"][0], "in_missing_kind": w["in_desc"][1]}
    have = {k: getattr(r, k) for k in want}
    have = {k: bytes(v) if isinstance(v, (bytearray, memoryview)) else v for k, v in have.items()}
    bad = [k for k in want if have[k] != want[k]]
    assert not bad, f"{c.name}: the shipped BatchResult differs from the replay on {bad}: " + "; ".join(
        f"{k}: shipped {str(have[k])[:60]} replay {str(want[k])[:60]}" for k in bad)
    # run_batch's assembled column is that one crossing's result
    rc = c.result
    assert rc is not None and rc.type_tag == r.type_tag and rc.length == r.length and rc.null_count == r.null_count, \
        f"{c.name}: run_batch's column metadata differs from the crossing's"
    if r.type_tag == L.UTF8:
        assert c.chunks is not None and len(c.chunks) == 1, f"{c.name}: one chunk expected"
        ch = c.chunks[0]
        assert (bytes(ch.data), ch.validity, bytes(ch.offsets)) == (r.data, r.validity, r.offsets), \
            f"{c.name}: run_batch's chunk differs from the crossing's result"
    else:
        assert bytes(rc.data) == r.data, f"{c.name}: run_batch's data differs from the crossing's result"
        assert rc.validity == (r.validity if r.null_count else None), f"{c.name}: run_batch's validity differs"


# ---------------------------------------------------------------------------------------------- the Chicory legs
def pinned_jars() -> dict[str, str]:
    """The Chicory pins, read from THE authority (`scripts/pip_suite_gate.sh`'s CHICORY_JARS table)."""
    text = GATE_SCRIPT.read_text(encoding="utf-8")
    m = re.search(r"^CHICORY_JARS=\(\n(.*?)^\)", text, re.S | re.M)
    assert m, "scripts/pip_suite_gate.sh carries no CHICORY_JARS table"
    pins = {}
    for line in m.group(1).splitlines():
        line = line.strip().strip('"')
        if not line or line.startswith("#"):
            continue
        coord, sha = line.split()
        group, artifact, version = coord.split(":")
        pins[f"{artifact}-{version}.jar"] = sha
    assert pins, "the CHICORY_JARS table is empty"
    return pins


def chicory_classpath(tmp: Path, jars_dir: str | None, javac: str | None, java: str | None) -> str:
    """The verified jars + the harness compiled from source now; every missing piece is a gate failure."""
    gate(bool(jars_dir) and Path(jars_dir).is_dir(),
         f"{JARS_ENV} (the pinned Chicory jars, provisioned by scripts/pip_suite_gate.sh) is required")
    gate(bool(java) and bool(javac), "a JDK (java + javac on PATH) is required for the Chicory leg")
    pins = pinned_jars()
    for jar, sha in pins.items():
        p = Path(jars_dir) / jar
        assert p.is_file(), f"the pinned jar {jar} is missing from {jars_dir}"
        got = hashlib.sha256(p.read_bytes()).hexdigest()
        assert got == sha, f"{jar}: sha256 {got} is not the pinned {sha}"
    cp = os.pathsep.join(str(Path(jars_dir) / j) for j in sorted(pins))
    classes = tmp / "classes"
    classes.mkdir(exist_ok=True)
    r = subprocess.run([javac, "-d", str(classes), "-cp", cp, str(HARNESS)], capture_output=True, text=True,
                       timeout=300)
    assert r.returncode == 0, f"javac failed on the harness:\n{r.stdout}\n{r.stderr}"
    return cp + os.pathsep + str(classes)


def write_case(d: Path, cid: str, module: bytes, mode: str, *, export: str = "", image: bytes = b"",
               allocs: tuple = ()) -> Path:
    from pythscribe.data import layout as L

    (d / f"{cid}.wasm").write_bytes(module)
    lines = [f"id={cid}", f"module={d / (cid + '.wasm')}", f"mode={mode}"]
    if mode == "batch":
        (d / f"{cid}.in").write_bytes(image)
        lines += [f"export={export}", f"inbatch={d / (cid + '.in')}", f"allocs={','.join(map(str, allocs))}",
                  f"outrecord_size={L.OUT_RECORD_SIZE}", f"out_result={L.OUT_RESULT}", f"utf8_tag={L.UTF8}",
                  "status_globals=__ovf,__err_code,__err_msg,__refuse"]
    p = d / f"{cid}.case"
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


def run_chicory(cp: str, java: str, leg: str, cases: list[Path]) -> dict[str, dict]:
    r = subprocess.run([java, "-cp", cp, "TwoHost", leg, *map(str, cases)], capture_output=True, text=True,
                       timeout=1800)
    assert r.returncode == 0, f"the Chicory harness ({leg}) failed:\n{r.stdout[-4000:]}\n{r.stderr[-4000:]}"
    out = {}
    for line in r.stdout.splitlines():
        if not line.startswith("id="):
            continue
        rec = dict(kv.split("=", 1) for kv in line.split("\t"))
        for k in TEXT_KEYS:
            if k in rec:
                rec[k] = bytes.fromhex(rec[k]).decode("utf-8")
        out[rec.pop("id")] = rec
    return out


# The engine observations the harness reports (TwoHost.java): which machine Instance.getMachine() returned, the loader
# that defined its class, and how many instructions the interpreter's ExecutionListener saw. Never the argv leg.
INTERP_MACHINE = "com.dylibso.chicory.runtime.InterpreterMachine"
COMPILER_LOADER = "com.dylibso.chicory.compiler.internal.WasmClassLoader"
ENGINE_KEYS = ("requested", "machine", "machine_loader", "interp_steps")


def observed_engine(rec: dict) -> str:
    """THE authority for which Chicory engine executed a record: `interp` when the instance's machine is the
    interpreter and the interpreter executed instructions; `compiler` when the machine's class was defined by Chicory's
    compiler (Wasm compiled to JVM bytecode) and the interpreter executed NONE (a compiled machine that falls back to its
    interpreter for any function is not the compiler leg); anything else names what was seen."""
    machine, loader, steps = rec.get("machine", "?"), rec.get("machine_loader", "?"), rec.get("interp_steps", "?")
    n = int(steps) if steps.isdigit() else -1
    if machine == INTERP_MACHINE and n > 0:
        return "interp"
    if loader == COMPILER_LOADER and "InterpreterMachine" not in machine and n == 0:
        return "compiler"
    return f"unknown:{machine}:{loader}:{steps}"


def chicory_norm(rec: dict) -> dict:
    """The Chicory record in the wasmtime leg's terms: raw values masked by their declared type (the engine
    observations are the leg's identity, judged by `observed_engine`, not a cross-host field)."""
    rec = dict(rec)
    for k in ENGINE_KEYS:
        rec.pop(k, None)
    if "result_types" in rec:
        rec["result_types"] = ",".join(t.strip().lower() for t in rec["result_types"].strip("[]").split(",") if t.strip())
    if "ret" in rec and "result_types" in rec:
        types = rec["result_types"].split(",") if rec["result_types"] else []
        rec["ret"] = ",".join(str(_norm_value(t, int(v))) for t, v in zip(types, rec["ret"].split(",")))
    if "trap" in rec:
        rec["trap"] = "1"  # the message is the host's; that it trapped is the observation
    if "globals" in rec:
        parts = []
        for g in filter(None, rec["globals"].split(",")):
            name, ty, v = g.split(":")
            parts.append(f"{name}:{_norm_value(ty.lower(), int(v))}")
        rec["globals"] = ",".join(sorted(parts))
    return rec


def compare(ref: dict[str, dict], other: dict[str, dict]) -> list[str]:
    """Union-keyed: every kernel and every field of either side, equal or a named mismatch."""
    bad = []
    for kid in sorted(set(ref) | set(other)):
        if kid not in ref or kid not in other:
            bad.append(f"{kid}: present on one host only")
            continue
        a, b = ref[kid], other[kid]
        for k in sorted(set(a) | set(b)):
            if a.get(k) != b.get(k):
                bad.append(f"{kid}.{k}: wasmtime={str(a.get(k))[:80]!r} chicory={str(b.get(k))[:80]!r}")
    return bad


# ---------------------------------------------------------------------------------------------- fixtures
@pytest.fixture(scope="module")
def chicory(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("chicory")
    java, javac = shutil.which("java"), shutil.which("javac")
    cp = chicory_classpath(tmp, os.environ.get(JARS_ENV), javac, java)
    return {"cp": cp, "java": java, "tmp": tmp}


@pytest.fixture
def corpus(monkeypatch, engine_env):
    crossings = {}
    for name, call, fn in _corpus():
        crossings[name] = capture(monkeypatch, name, call, fn)
    return crossings


def _replay_all(chicory, crossings: dict[str, Crossing], names, sub: str, swap: dict[str, bytes] | None = None):
    """wasmtime records for `names`, and the Chicory legs over the SAME images (`swap` replaces a module's bytes
    on the Chicory side only: the mutation control)."""
    d = chicory["tmp"] / sub
    d.mkdir(exist_ok=True)
    ref, cases = {}, []
    for name in names:
        c = crossings[name]
        w = wasmtime_leg(c)
        shipped_binding(c, w)
        ref[name] = w["rec"]
        mod = (swap or {}).get(name, c.data)
        cases.append(write_case(d, name, mod, "batch", export=c.export, image=w["image"], allocs=w["allocs"]))
    raw = {leg: run_chicory(chicory["cp"], chicory["java"], leg, cases) for leg in LEGS}
    legs = {leg: {k: chicory_norm(v) for k, v in recs.items()} for leg, recs in raw.items()}
    # the engine each record was OBSERVED to execute on (never the requested leg), for the executed-case markers
    observed = {leg: {k: observed_engine(v) for k, v in recs.items()} for leg, recs in raw.items()}
    return ref, legs, observed


# ---------------------------------------------------------------------------------------------- the gate
MARKERS_ENV = "PYTHSCRIBE_TWO_HOST_MARKERS"  # set by scripts/pip_suite_gate.sh, which pins the required inventory
POSITIVE = "test_two_host_kernels_byte_identical_on_wasmtime_and_chicory"


def write_markers(lines: list[str]) -> None:
    path = os.environ.get(MARKERS_ENV)
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("".join(line + "\n" for line in lines))


def test_two_host_kernels_byte_identical_on_wasmtime_and_chicory(chicory, corpus):
    modules = {n: c.data for n, c in corpus.items()}
    admitted, excluded = arm(modules)
    check_arm(admitted, excluded, EXPECTED_EXCLUSIONS)
    for n in admitted:
        assert import_list(modules[n]) == "", f"{n}: an engine module imports {import_list(modules[n])}"
    ref, legs, observed = _replay_all(chicory, corpus, admitted, "arm")
    report = []
    for leg, recs in legs.items():
        wrong = {k: e for k, e in sorted(observed[leg].items()) if e != leg}
        assert not wrong, f"the Chicory {leg} leg did not execute on the {leg} engine: {wrong}"
        bad = compare(ref, recs)
        report.append(f"{leg}: {len(admitted) - len({b.split('.')[0].split(':')[0] for b in bad})}/{len(admitted)}")
        assert not bad, f"wasmtime vs Chicory {leg}: {len(bad)} mismatches:\n" + "\n".join(bad[:40])
    errs = sorted(n for n in admitted if corpus[n].error is not None)
    # executed-case markers (the suite entrypoint checks them against ITS pinned inventory): one per kernel per leg,
    # from records a leg actually returned and that compared equal, then the completion marker after the last check
    lines = [f"case\twasmtime\t{k}" for k in sorted(ref)]
    for leg, recs in legs.items():
        lines += [f"case\tchicory-{observed[leg][k]}\t{k}" for k in sorted(recs) if k in ref]
    write_markers(lines + [f"complete\t{POSITIVE}"])
    print(f"\nTWO-HOST: {len(admitted)}/{len(admitted)} kernels byte-identical on wasmtime, Chicory interp and "
          f"Chicory compiler ({', '.join(report)}); engines observed "
          f"{ {leg: sorted(set(observed[leg].values())) for leg in legs} }; kernels {sorted(admitted)}; raising batches {errs}; "
          f"exclusions {excluded}; columns per crossing "
          f"{ {n: (len(corpus[n].columns), len(corpus[n].constants)) for n in sorted(admitted)} }")


# ---------------------------------------------------------------------------------------------- controls
def _binaryen(tool: str) -> str:
    p = shutil.which(tool)
    gate(p is not None, f"binaryen `{tool}` is required to build the host-import control")
    return p


def with_import(data: bytes, tmp: Path, tag: str, add: bool) -> bytes:
    """`data` disassembled and reassembled by binaryen, with `env.py_callback` imported when `add` (the paired
    module without it goes through the same round trip)."""
    src, wat, out = tmp / f"{tag}.wasm", tmp / f"{tag}.wat", tmp / f"{tag}.out.wasm"
    src.write_bytes(data)
    subprocess.run([_binaryen("wasm-dis"), str(src), "-o", str(wat)], check=True, capture_output=True, timeout=120)
    text = wat.read_text(encoding="utf-8")
    if add:
        head = text.index("(module") + len("(module")
        text = text[:head] + '\n (import "env" "py_callback" (func $py_callback (param i32) (result i32)))' + text[head:]
    wat.write_text(text, encoding="utf-8")
    subprocess.run([_binaryen("wasm-as"), "-all", str(wat), "-o", str(out)], check=True, capture_output=True,
                   timeout=120)
    # binaryen re-emits the code but not the compiler's custom sections (`pyths.abi`, `exports`, ...): carry the
    # original's over, in order, in place of whatever custom sections binaryen wrote
    body = [(sid, b) for sid, b in sections(out.read_bytes()) if sid != 0]
    custom = [(sid, b) for sid, b in sections(data) if sid == 0]
    return b"\0asm\x01\0\0\0" + b"".join(bytes([sid]) + _uleb(len(b)) + b for sid, b in body + custom)


def _uleb(n: int) -> bytes:
    out = bytearray()
    while True:
        x, n = n & 0x7F, n >> 7
        out.append(x | (0x80 if n else 0))
        if not n:
            return bytes(out)


def test_two_host_control_host_import_fails_to_instantiate_on_chicory(chicory, corpus):
    """V-A3-2's negative control: the import rule is what the gate guards. A corpus kernel given ONE host import
    (`env.py_callback`) fails to instantiate on Chicory, is refused by the shipped loader, and leaves the arm; the
    same module through the same binaryen round trip WITHOUT the import is byte-identical on every leg."""
    from pythscribe.runtime import SandboxViolation, ServerKernel

    tmp = chicory["tmp"] / "import"
    tmp.mkdir(exist_ok=True)
    c = corpus["dbl"]
    plain = with_import(c.data, tmp, "plain", add=False)
    host = with_import(c.data, tmp, "host", add=True)
    assert import_list(plain) == "" and import_list(host) == "env.py_callback.function"
    # the module is valid: wasmtime instantiates it when a host defines the import
    eng = wt.Engine()
    store = wt.Store(eng)
    linker = wt.Linker(eng)
    linker.define_func("env", "py_callback", wt.FuncType([wt.ValType.i32()], [wt.ValType.i32()]), lambda x: x)
    linker.instantiate(store, wt.Module(eng, host))
    # ...the shipped loader refuses it
    with pytest.raises(SandboxViolation, match=r"env\.py_callback"):
        ServerKernel(host, name="dbl+import")
    # ...the scan takes it out of the arm
    assert scan(host) == "imports" and scan(plain) is None
    # ...and Chicory cannot instantiate it, on both legs, while the paired module runs and matches
    cases = [write_case(tmp, "host", host, "instantiate"), write_case(tmp, "plain", plain, "instantiate")]
    for leg in LEGS:
        got = run_chicory(chicory["cp"], chicory["java"], leg, cases)
        assert "instantiated" not in got["host"] and "py_callback" in got["host"].get("instantiate_error", ""), (
            leg, got["host"])
        assert got["host"]["imports"] == "env.py_callback.function", got["host"]
        assert got["plain"].get("instantiated") == "1" and got["plain"]["imports"] == "", got["plain"]
    swapped = Crossing("dbl", plain, c.export, c.sandbox)
    swapped.calls, swapped.result, swapped.chunks = c.calls, c.result, c.chunks
    swapped.error, swapped.outer_error = c.error, c.outer_error
    ref, legs, _ = _replay_all(chicory, {"dbl": swapped}, ["dbl"], "import-plain")
    for leg, recs in legs.items():
        assert compare(ref, recs) == [], leg
    # the comparator sees the import section: the importing module's record differs on `imports`
    hrec = {"dbl": dict(ref["dbl"], imports=import_list(host))}
    assert any(b.startswith("dbl.imports") for b in compare(ref, hrec))


def dict_kernel(x: int) -> int:
    d = {"a": x}
    return d["a"]


def test_two_host_control_dict_kernel_refused_at_admission(engine_env):
    """V-A3-1: a UDF that needs the `__dict` host imports never reaches a module: refused at engine admission,
    naming the construct."""
    from pythscribe.decorators import WasmEngineRefusal

    with pytest.raises(WasmEngineRefusal, match=r"dict literals are not supported.*\[kernel-not-compilable\]"):
        pd.Series([1, 2, 3]).map(dict_kernel, engine=wasm(fallback="raise"))


def test_two_host_control_mutated_kernel_is_red(chicory, corpus, monkeypatch, engine_env):
    """A mutated kernel run on Chicory against the original's wasmtime record: the comparison is RED, on the
    result bytes, on every leg."""
    swap = {}
    for name, mut, src in (("dbl", dbl_mut, "fl"), ("imix", imix_mut, "it")):
        s = pd.Series(_floats(N, 1)) if src == "fl" else pd.Series(_ints(N, 2), dtype="int64")
        m = capture(monkeypatch, name + "_mut", lambda: s.map(mut, engine=wasm(fallback="raise")), mut)
        swap[name] = m.data
    ref, legs, _ = _replay_all(chicory, corpus, ["dbl", "imix"], "mutant", swap=swap)
    for leg, recs in legs.items():
        bad = compare(ref, recs)
        for name in ("dbl", "imix"):
            assert any(b.startswith(f"{name}.data") for b in bad), (leg, name, bad)
            assert any(b.startswith(f"{name}.post_mem_sha256") for b in bad), (leg, name, bad)


def test_two_host_control_count_gate_and_scan_exclusions_are_red(corpus):
    """The count gate is RED below 10 kernels (an empty arm included); a module with a tag section, an EH
    instruction or an import leaves the arm by the scan, and the exclusion assertion is RED when it changes."""
    modules = {n: c.data for n, c in corpus.items()}
    admitted, excluded = arm(modules)
    check_arm(admitted, excluded, EXPECTED_EXCLUSIONS)
    assert MIN_KERNELS == 10, "R-A3-2's count gate is 10 kernels"  # pinned here, not derived from the gate
    with pytest.raises(AssertionError, match="fewer than"):
        check_arm(admitted[:9], excluded, EXPECTED_EXCLUSIONS)
    with pytest.raises(AssertionError, match="fewer than"):
        check_arm([], excluded, EXPECTED_EXCLUSIONS)
    # a tag section (id 13: an empty one, appended) is excluded by the scan
    tagged = modules["dbl"] + bytes([13, 1, 0])
    assert scan(tagged) == "tag-section"
    # an exception-handling instruction without a tag section
    eh = wt.wat2wasm("(module (func (block (try_table (catch_all 0) nop))))")
    assert scan(bytes(eh)).startswith("invalid-without-eh"), scan(bytes(eh))
    # an import
    imp = wt.wat2wasm('(module (import "env" "py_callback" (func)))')
    assert scan(bytes(imp)) == "imports"
    mixed = dict(modules, dbl=tagged)
    a2, e2 = arm(mixed)
    assert e2 == {"dbl": "tag-section"} and "dbl" not in a2
    with pytest.raises(AssertionError, match="module scan excluded"):
        check_arm(a2, e2, EXPECTED_EXCLUSIONS)


def test_two_host_control_comparator_is_union_keyed():
    """A leg that drops a kernel or a field, or reports an extra one, is a mismatch, never equal by absence."""
    ref = {"k": {"data": "00", "ret": "0"}, "j": {"data": "01"}}
    assert compare(ref, {"k": {"data": "00", "ret": "0"}, "j": {"data": "01"}}) == []
    assert compare(ref, {"k": {"data": "00", "ret": "0"}}) == ["j: present on one host only"]
    assert compare(ref, {"k": {"data": "00"}, "j": {"data": "01"}})[0].startswith("k.ret")
    assert compare(ref, {"k": {"data": "00", "ret": "0", "x": "1"}, "j": {"data": "01"}})[0].startswith("k.x")
    assert compare(ref, {}) and compare({}, ref)


_SKIP_PROBE = textwrap.dedent("""
    import shutil, sys
    print("PROBE-RESOLVES java=%s javac=%s" % (shutil.which("java"), shutil.which("javac")), flush=True)
    sys.path[:0] = [{here!r}, {tests!r}]
    import pytest
    sys.exit(pytest.main(["-q", "-p", "no:cacheprovider", {node!r}]))
""")


@pytest.mark.parametrize("break_it", ["no-jars-env", "wrong-sha", "no-javac"])
def test_two_host_control_missing_chicory_fails_under_require_oracle(break_it, tmp_path, chicory):
    """The Chicory leg is a REQUIRED oracle: with the jars unset, a jar swapped, or no javac on PATH, the gate FAILS
    under PYTHSCRIBE_REQUIRE_ORACLE=1 (it never skips and never passes)."""
    env = os.environ | dict(PYTHSCRIBE_REQUIRE_ORACLE="1")
    if break_it == "no-jars-env":
        env.pop(JARS_ENV, None)
    elif break_it == "wrong-sha":
        bad = tmp_path / "jars"
        shutil.copytree(os.environ[JARS_ENV], bad)
        # a VALID jar (one harmless entry added): javac and java accept it, so only the sha256 pin can refuse it
        import zipfile

        p = bad / sorted(pinned_jars())[0]
        planted = tmp_path / "planted.jar"
        with zipfile.ZipFile(p) as zin, zipfile.ZipFile(planted, "w") as zout:
            for item in zin.infolist():
                zout.writestr(item, zin.read(item.filename))
            zout.writestr("PLANTED.txt", "not the pinned jar")
        shutil.copyfile(planted, p)
        env[JARS_ENV] = str(bad)
    else:
        # no JDK at all, with no OS privilege: every PATH directory in which `shutil.which` (PATHEXT-aware, so
        # `java.exe` / `javac.exe` on Windows) resolves `java` or `javac` is dropped; the child reports what IT
        # resolves before the gate is judged
        env["PATH"] = os.pathsep.join(p for p in env.get("PATH", "").split(os.pathsep)
                                      if p and shutil.which("java", path=p) is None
                                      and shutil.which("javac", path=p) is None)
    probe = tmp_path / "probe.py"
    probe.write_text(_SKIP_PROBE.format(here=str(HERE), tests=str(HERE.parent), node=f"{__file__}::test_two_host_chicory_fixture_probe"),
                     encoding="utf-8")
    r = subprocess.run([sys.executable, str(probe)], capture_output=True, text=True, env=env, timeout=600, cwd=str(HERE.parent))
    out = r.stdout + r.stderr
    if break_it == "no-javac":  # judge only a child that really resolves no JDK
        assert "PROBE-RESOLVES java=None javac=None" in out, out[:2000]
    assert r.returncode != 0 and ("1 error" in out or "1 failed" in out) and "skipped" not in out, out[-3000:]
    why = {"no-jars-env": JARS_ENV, "wrong-sha": "is not the pinned", "no-javac": "a JDK"}[break_it]
    assert why in out, f"the gate failed, but not on {why!r}:\n{out[-3000:]}"


def test_two_host_chicory_fixture_probe(chicory):
    """The fixture alone (the skip control's subprocess target): provisioned jars + a compiled harness."""
    assert (chicory["tmp"] / "classes" / "TwoHost.class").is_file()


# ---------------------------------------------------------------------------------------------- shipped-crossing faults
def _planted(kind: str, real):
    """A fault planted INSIDE the shipped crossing (`runtime._Instance.call_batch`)."""
    import dataclasses

    from pythscribe.data._batch import declared_result_tag

    def f(self, fn, columns, args, **kw):
        if kind == "raise-before-call":
            raise RuntimeError("planted")
        if kind == "refusal-message-changed":
            try:
                return real(self, fn, columns, args, **kw)
            except Exception as e:
                e.args = (str(e) + " [planted]",) + tuple(e.args[1:])
                raise
        if kind == "refusal-swallowed":
            try:
                return real(self, fn, columns, args, **kw)
            except Exception:
                from pythscribe.runtime import BatchResult

                n = kw["n_rows"]
                return BatchResult(declared_result_tag(self.kernel, fn), 0, n, 0, bytes(8 * n), None)
        r = real(self, fn, columns, args, **kw)
        change = {"data-byte-flipped": lambda: {"data": bytes([r.data[0] ^ 1]) + r.data[1:]},
                  "validity-dropped": lambda: {"validity": None},
                  "null-count-off": lambda: {"null_count": r.null_count + 1},
                  "missing-kind-changed": lambda: {"missing_kind": r.missing_kind ^ 1},
                  "length-off": lambda: {"length": r.length - 1},
                  "offsets-changed": lambda: {"offsets": r.offsets[:-1] + bytes([r.offsets[-1] ^ 1])},
                  "input-descriptor-changed": lambda: {"in_type_tag": r.in_type_tag ^ 1}}[kind]()
        return dataclasses.replace(r, **change)

    return f


# (fault, kernel, what the binding must name)
SHIPPED_FAULTS = [
    ("raise-before-call", "dbl", r"raised unexpectedly: .*RuntimeError.*planted"),
    ("data-byte-flipped", "dbl", r"differs from the replay on \['data'\]"),
    ("validity-dropped", "opt_int", r"differs from the replay on \['validity'\]"),
    ("null-count-off", "opt_int", r"differs from the replay on \['null_count'\]"),
    ("missing-kind-changed", "kind", r"differs from the replay on \['missing_kind'\]"),
    ("length-off", "dbl", r"differs from the replay on \['length'\]"),
    ("offsets-changed", "bang", r"run_batch / the public call raised|differs from the replay on \['offsets'\]"),
    ("input-descriptor-changed", "dbl", r"differs from the replay on \['in_type_tag'\]"),
    ("refusal-message-changed", "div", r"outcome: the shipped crossing raised .*\[planted\]"),
    ("refusal-swallowed", "div", r"did not raise; pinned"),
]


def test_two_host_control_shipped_crossing_faults_are_red(monkeypatch, engine_env):
    """The binding sees the shipped crossing's WHOLE outcome: each fault planted inside `_Instance.call_batch` (an
    exception before the call, a result field changed, the refusal's message changed or swallowed) is RED, and the
    same kernel without the fault binds (the paired positive)."""
    from pythscribe import runtime as R

    calls = {n: c for n, c, _fn in _corpus()}
    fns = {n: fn for n, _c, fn in _corpus()}
    for name in sorted({k for _f, k, _m in SHIPPED_FAULTS}):
        c = capture(monkeypatch, name, calls[name], fns[name])
        shipped_binding(c, wasmtime_leg(c))  # unfaulted: binds
    real = R._Instance.call_batch
    for fault, name, want in SHIPPED_FAULTS:
        monkeypatch.setattr(R._Instance, "call_batch", _planted(fault, real))
        try:
            c = capture(monkeypatch, name, calls[name], fns[name])
        finally:
            monkeypatch.setattr(R._Instance, "call_batch", real)
        with pytest.raises(AssertionError, match=want):
            shipped_binding(c, wasmtime_leg(c))


# ---------------------------------------------------------------------------------------------- V-A3-1
def test_two_host_control_import_rule_authority_off_fails_on_chicory(chicory, monkeypatch, engine_env,
                                                                      compiler_fault):
    """V-A3-1: the import rule's compile-time authority (`check_engine_module`) planted OFF, observed on Chicory.
    The shipped compiler refuses the `math.atan2(float, bool)` kernel at admission (no engine op row). With the
    planted import SOURCE (`engine_math_host_import`: admission lets `math.atan2` through, the lowering emits a host
    `math` import) the compile is refused BY THE AUTHORITY (`engine-import-not-admitted`, naming `math.atan2`): it is
    the one barrier left.
    With the authority also off, the compile is ADMITTED and runs on wasmtime (whose pip host grants `math.*`); its
    module imports `math.atan2`, the scan takes it out of the arm (the exclusion assertion is RED), and it fails to
    instantiate on both Chicory legs."""
    from pythscribe.decorators import WasmEngineRefusal

    s = pd.Series(_floats(N, 1), dtype="float64")
    run = lambda: s.map(atan2_k, engine=wasm(fallback="raise"))  # noqa: E731
    with pytest.raises(WasmEngineRefusal, match=r"`math\.atan2\(float,bool\)` has no row in the engine operation "
                                                r"table.*refused on the engine path.*\[engine-op-not-admitted\]"):
        run()
    compiler_fault("engine_math_host_import")
    with pytest.raises(WasmEngineRefusal, match=r"imports nothing.*math\.atan2.*\[engine-import-not-admitted\]"):
        run()
    compiler_fault("engine_math_host_import+engine_import_rule_off")
    bad = capture(monkeypatch, "atan2_k", run, atan2_k)
    assert bad.error is None and bad.outer_error is None, exc_obs(bad.error or bad.outer_error)
    assert import_list(bad.data) == "math.atan2.function", import_list(bad.data)
    assert scan(bad.data) == "imports"
    a, e = arm({"atan2_k": bad.data})
    with pytest.raises(AssertionError, match="module scan excluded"):
        check_arm(a, e, EXPECTED_EXCLUSIONS)
    tmp = chicory["tmp"] / "a31"
    tmp.mkdir(exist_ok=True)
    case = write_case(tmp, "atan2_k", bad.data, "instantiate")
    for leg in LEGS:
        got = run_chicory(chicory["cp"], chicory["java"], leg, [case])["atan2_k"]
        assert "instantiated" not in got and "math.atan2" in got.get("instantiate_error", ""), (leg, got)
        assert got["imports"] == "math.atan2.function", (leg, got)
