"""pythscribe.runtime.abi -- the ONE runtime authority for the WASM ABI loud-fail contract
(spec 13-09-26-lib-selfcontained-pip-wheel, requirements §5.6; plan §M2.1).

A pip runtime that loads a module emitted by a DIFFERENT compiler must fail LOUD at load, never
silently misread linear memory at the wrong layout. Two layers, one authority (this module):

  Layer 1 -- the in-module `pyths.abi` custom section. The compiler (the SINGLE emitted source,
  `crates/pyths_codegen_wasm/src/abi.rs`) stamps every module with
  `{"abi": <major>, "list_layout": ..., "array_layout": ..., "compiler": ..., "history": [...]}`
  and exports the immutable i32 global `__pyths_abi`. `check_module()` reads the section with a
  dependency-free LEB128 section walk and compares the major AND BOTH layout strings -- field by
  field, none informational -- against this runtime's DECLARED MIRRORS (`SUPPORTED_ABI_MAJOR`
  here; the layout strings at their K7 homes `runtime.LAYOUT_VERSION` /
  `array_buffer.ARRAY_LAYOUT_VERSION`, byte-identical to the three `list_buffer.mjs` copies). A
  mismatch raises `AbiMismatchError` naming the FIELD and both sides, before any export is called.
  The mirrors are bound to the Rust source by the shipped-path drift gate
  `tests/pythscribe/test_abi_binding.py` (+ `abi_golden.json` pinning `ABI_HISTORY`).

  Layer 2 -- the manifest compiler range. `ACCEPTED_COMPILER_RANGE` (`_pin.py`) is the range of
  compiler versions this runtime loads (`COMPILER_VERSION` stays the exact BUILD pin);
  `artifacts.resolve()` classifies an out-of-range `manifest.compiler.version` as `unusable`.

Neither layer consults the ambient compiler / optimizer (not a freshness check; M3 separation).
"""
from __future__ import annotations

import json
import re
from typing import Any

from .._pin import ACCEPTED_COMPILER_RANGE

__all__ = [
    "ABI_SECTION_NAME",
    "ABI_GLOBAL_EXPORT",
    "SUPPORTED_ABI_MAJOR",
    "ACCEPTED_COMPILER_RANGE",
    "AbiMismatchError",
    "expected_layouts",
    "expected_contract",
    "read_abi_section",
    "find_custom_sections",
    "encode_custom_section",
    "check_abi_global_export",
    "check_module",
    "module_problem",
    "parse_version",
    "version_in_range",
    "compiler_version_problem",
    "ROW_FIELDS",
    "exports_rows",
    "exports_table",
    "descriptor_valtype",
    "return_valtypes",
    "ARROW_LAYOUT_VERSION",
    "ARROW_HISTORY",
    "parse_batch_lane",
    "parse_row_field",
    "row_field_spelling",
    "check_arrow_layout",
    "STR_LAYOUT_VERSION",
    "STR_HISTORY",
    "check_str_layout",
]

ABI_SECTION_NAME = "pyths.abi"
ABI_GLOBAL_EXPORT = "__pyths_abi"
# The ABI major this runtime speaks. Mirrors `abi.rs::PYTHS_ABI_MAJOR` (bound by the drift gate).
SUPPORTED_ABI_MAJOR = 1

# The section fields the runtime COMPARES (each independently; `compiler`/`history` are recorded
# provenance, not contract). A mutant that drops one is caught by the per-field patched-module
# controls in tests/pythscribe/test_wheel_m2.py (validation §G-ABI-1 / §G-ABI-3 (v)(vi)).
CONTRACT_FIELDS = ("abi", "list_layout", "array_layout")


class AbiMismatchError(RuntimeError):
    """The module's `pyths.abi` contract disagrees with this runtime (or is absent/unreadable).
    `field` names the first disagreeing field (`abi` | `list_layout` | `array_layout` |
    `section`); `expected` / `actual` carry both sides."""

    def __init__(self, message: str, *, field: str, expected: Any = None, actual: Any = None):
        super().__init__(message)
        self.field = field
        self.expected = expected
        self.actual = actual


def expected_layouts() -> tuple[str, str]:
    """(list_layout, array_layout) from their K7 homes (unchanged): `runtime.LAYOUT_VERSION` and
    `array_buffer.ARRAY_LAYOUT_VERSION`. Imported lazily -- `pythscribe.runtime` imports this module."""
    from . import LAYOUT_VERSION
    from .array_buffer import ARRAY_LAYOUT_VERSION

    return LAYOUT_VERSION, ARRAY_LAYOUT_VERSION


def expected_contract() -> dict[str, Any]:
    lst, arr = expected_layouts()
    return {"abi": SUPPORTED_ABI_MAJOR, "list_layout": lst, "array_layout": arr}


# ----------------------------------------------------------------------------- section walk
def _read_leb128_u32(data: bytes, pos: int) -> tuple[int, int]:
    """(value, new_pos). Raises ValueError on a truncated / oversized varuint."""
    result = 0
    shift = 0
    for i in range(5):
        if pos + i >= len(data):
            raise ValueError("truncated LEB128")
        b = data[pos + i]
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, pos + i + 1
        shift += 7
    raise ValueError("LEB128 too long for u32")


def _encode_leb128_u32(v: int) -> bytes:
    out = bytearray()
    while True:
        byte = v & 0x7F
        v >>= 7
        if v == 0:
            out.append(byte)
            return bytes(out)
        out.append(byte | 0x80)


def find_custom_sections(wasm_bytes: bytes, name: str) -> list[bytes]:
    """Payloads (after the name) of every custom section called `name`, in order. Raises
    ValueError when the bytes are not a well-formed WebAssembly section stream (bad magic,
    truncated section) -- the caller decides how to report that."""
    data = bytes(wasm_bytes)
    if len(data) < 8 or data[:4] != b"\x00asm":
        raise ValueError("not a WebAssembly module (bad magic)")
    want = name.encode("utf-8")
    found: list[bytes] = []
    i = 8
    while i < len(data):
        sid = data[i]
        i += 1
        size, i = _read_leb128_u32(data, i)
        end = i + size
        if end > len(data):
            raise ValueError(f"truncated section id={sid}")
        if sid == 0:
            name_len, p = _read_leb128_u32(data, i)
            name_end = p + name_len
            if name_end > end:
                raise ValueError("custom section name overruns the section")
            if data[p:name_end] == want:
                found.append(data[name_end:end])
        i = end
    return found


def encode_custom_section(name: str, payload: bytes) -> bytes:
    """One encoded custom section (id 0 + size + name + payload) -- the inverse of the walk.
    Used by the test fixtures (a hand-built module needs a valid section to reach the sandbox
    check) and by the M3 optimizer pass to re-append a stripped section into its candidate."""
    n = name.encode("utf-8")
    body = _encode_leb128_u32(len(n)) + n + bytes(payload)
    return b"\x00" + _encode_leb128_u32(len(body)) + body


# ----------------------------------------------------------------- export/global walk (B7)
# The `pyths.abi` section is provenance the caller can forge without touching the module body;
# the exported immutable i32 global `__pyths_abi` (emit.rs) is the load-bearing half -- a module
# that misreads memory at the wrong layout also carries the wrong global. `check_module` requires
# BOTH: a matching section AND exactly one DEFINED, immutable i32 `__pyths_abi` export whose
# constant value == the runtime major. All of this is a dependency-free byte walk that runs BEFORE
# wasmtime compiles/instantiates anything (ServerKernel), so a stripped/mutated global fails LOUD.
#
# WASM section ids: 2=import 6=global 7=export. valtype i32=0x7F. globaltype mut: 0x00=const 0x01=var.
# exportdesc kind: 0x00=func 0x01=table 0x02=mem 0x03=global.

_VALTYPE_I32 = 0x7F
_MUT_CONST = 0x00
_EXPORT_KIND_GLOBAL = 0x03

# B7 (codex pass-3): the WASM binary-format section id -> (name, canonical rank). Every NON-custom
# section (id != 0) may appear AT MOST ONCE and the non-custom sequence must be strictly increasing by
# rank (the spec's canonical order: type, import, function, table, memory, global, export, start,
# element, datacount, code, data). Custom sections (id 0) may appear anywhere and are exempt. A module
# with a duplicate/mis-ordered/invalid-id non-custom section is malformed -- before this, a last-write-
# wins parse could smuggle a second `__pyths_abi` past a duplicate global/export section, and duplicate
# type/function/start/code sections passed check_module (wasmtime rejected them only on later compile).
_SECTION_INFO: dict[int, tuple[str, int]] = {
    1: ("type", 0), 2: ("import", 1), 3: ("function", 2), 4: ("table", 3), 5: ("memory", 4),
    6: ("global", 5), 7: ("export", 6), 8: ("start", 7), 9: ("element", 8), 12: ("datacount", 9),
    10: ("code", 10), 11: ("data", 11),
}


def _section_structure_problem(sid: int, seen: dict[int, int], last_rank: int) -> tuple[str | None, int]:
    """B7: validate one NON-custom section id against the sections already seen. Returns (error or None,
    new last_rank). The caller has already excluded custom sections (id 0)."""
    if sid not in _SECTION_INFO:
        return f"module carries a section with invalid id {sid} (not a WASM binary-format section id 0-12)", last_rank
    name, rank = _SECTION_INFO[sid]
    seen[sid] = seen.get(sid, 0) + 1
    if seen[sid] > 1:
        return f"module carries {seen[sid]} sections with id {sid} (duplicate {name} section; malformed)", last_rank
    if rank <= last_rank:
        return f"module `{name}` section (id {sid}) is out of canonical order (a section of rank {rank} follows rank {last_rank}); malformed", last_rank
    return None, rank


def _read_sleb128(data: bytes, pos: int) -> tuple[int, int]:
    """(value, new_pos) for a signed LEB128 (the i32/i64.const operand). Raises ValueError."""
    result = 0
    shift = 0
    while True:
        if pos >= len(data):
            raise ValueError("truncated SLEB128")
        b = data[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        shift += 7
        if not (b & 0x80):
            if b & 0x40 and shift < 64:
                result |= -(1 << shift)
            return result, pos
        if shift > 70:
            raise ValueError("SLEB128 too long")


def _read_name_at(data: bytes, pos: int) -> tuple[bytes, int]:
    n, pos = _read_leb128_u32(data, pos)
    end = pos + n
    if end > len(data):
        raise ValueError("name overruns module")
    return data[pos:end], end


def _iter_sections(data: bytes):
    """Yield (section_id, payload_start, payload_end) over a well-formed module (same container
    checks as `find_custom_sections`). Raises ValueError on a malformed container. B7: the binary
    version word (bytes 4..8) must be exactly 1 -- a module stamped with another WASM version is not
    one this walk can read, and is refused (never parsed at a guessed layout)."""
    if len(data) < 8 or data[:4] != b"\x00asm":
        raise ValueError("not a WebAssembly module (bad magic)")
    if data[4:8] != b"\x01\x00\x00\x00":
        raise ValueError(f"unsupported WebAssembly version {int.from_bytes(data[4:8], 'little')} (expected 1)")
    i = 8
    while i < len(data):
        sid = data[i]
        i += 1
        size, i = _read_leb128_u32(data, i)
        end = i + size
        if end > len(data):
            raise ValueError(f"truncated section id={sid}")
        yield sid, i, end
        i = end


def _skip_limits(data: bytes, i: int) -> int:
    flags = data[i]
    i += 1
    _, i = _read_leb128_u32(data, i)  # min
    if flags & 0x01:
        _, i = _read_leb128_u32(data, i)  # max
    return i


def _count_imported_globals(data: bytes, ps: int, end: int) -> int:
    """Imported globals occupy the low global-index space; the export index is offset by them."""
    n, i = _read_leb128_u32(data, ps)
    count = 0
    for _ in range(n):
        _, i = _read_name_at(data, i)  # module
        _, i = _read_name_at(data, i)  # field
        if i >= end:
            raise ValueError("import overruns section")
        kind = data[i]
        i += 1
        if kind == 0x00:  # func: typeidx
            _, i = _read_leb128_u32(data, i)
        elif kind == 0x01:  # table: reftype + limits
            i += 1
            i = _skip_limits(data, i)
        elif kind == 0x02:  # mem: limits
            i = _skip_limits(data, i)
        elif kind == 0x03:  # global: valtype + mut
            i += 2
            count += 1
        else:
            raise ValueError(f"unknown import kind 0x{kind:02x}")
        if i > end:
            raise ValueError("import overruns section")
    if i != end:
        raise ValueError(f"import section has {end - i} trailing byte(s) after its declared entries (malformed)")
    return count


def _read_const_expr(data: bytes, pos: int) -> tuple[int | None, int]:
    """Read one constant expression up to and including its 0x0B end. Returns (int value for an
    i32/i64.const, else None, new_pos). Raises ValueError on an unsupported opcode / truncation."""
    value: int | None = None
    while True:
        if pos >= len(data):
            raise ValueError("truncated const expr")
        op = data[pos]
        pos += 1
        if op == 0x0B:  # end
            return value, pos
        if op in (0x41, 0x42):  # i32.const / i64.const
            value, pos = _read_sleb128(data, pos)
        elif op == 0x43:  # f32.const
            pos += 4
            value = None
        elif op == 0x44:  # f64.const
            pos += 8
            value = None
        elif op == 0x23:  # global.get
            _, pos = _read_leb128_u32(data, pos)
            value = None
        elif op == 0xD0:  # ref.null
            pos += 1
            value = None
        elif op == 0xD2:  # ref.func
            _, pos = _read_leb128_u32(data, pos)
            value = None
        else:
            raise ValueError(f"unsupported const-expr opcode 0x{op:02x}")
        if pos > len(data):
            raise ValueError("const expr overruns module")


def _parse_defined_globals(data: bytes, ps: int, end: int) -> list[tuple[int, int, int | None]]:
    """[(valtype, mut, const_value_or_None)] for each DEFINED global, in index order."""
    n, i = _read_leb128_u32(data, ps)
    out: list[tuple[int, int, int | None]] = []
    for _ in range(n):
        if i + 2 > end:
            raise ValueError("global type overruns section")
        valtype = data[i]
        mut = data[i + 1]
        i += 2
        value, i = _read_const_expr(data, i)
        if i > end:
            raise ValueError("global overruns section")
        out.append((valtype, mut, value))
    if i != end:
        raise ValueError(f"global section has {end - i} trailing byte(s) after its declared entries (malformed)")
    return out


def _parse_exports(data: bytes, ps: int, end: int) -> list[tuple[bytes, int, int]]:
    """[(name, kind, index)] for each export."""
    n, i = _read_leb128_u32(data, ps)
    out: list[tuple[bytes, int, int]] = []
    for _ in range(n):
        name, i = _read_name_at(data, i)
        if i >= end:
            raise ValueError("export overruns section")
        kind = data[i]
        i += 1
        idx, i = _read_leb128_u32(data, i)
        if i > end:
            raise ValueError("export overruns section")
        out.append((name, kind, idx))
    if i != end:
        raise ValueError(f"export section has {end - i} trailing byte(s) after its declared entries (malformed)")
    return out


def check_abi_global_export(wasm_bytes: bytes, *, name: str = "<wasm>", major: int = SUPPORTED_ABI_MAJOR) -> int:
    """B7: require exactly ONE defined, immutable, i32 `__pyths_abi` export whose constant value
    equals `major`. Returns that value. Raises AbiMismatchError(field='abi_global') naming the
    violation (missing / duplicated / wrong-kind / imported-not-defined / wrong-type / mutable /
    wrong-value), or ValueError for a malformed module container (the caller lets wasmtime diagnose
    garbage bytes). Runs BEFORE compilation/instantiation."""
    imported_globals = 0
    defined_globals: list[tuple[int, int, int | None]] = []
    exports: list[tuple[bytes, int, int]] = []
    seen: dict[int, int] = {}
    last_rank = -1
    for sid, ps, end in _iter_sections(wasm_bytes):
        # B7 (codex pass-3): full structural validation of the section stream -- EVERY non-custom
        # section id valid, unique, and in canonical order (not just import/global/export). A duplicate
        # global/export could smuggle a second `__pyths_abi` past a last-write-wins parse; a duplicate
        # type/function/start/code (or a mis-ordered / invalid-id section) is malformed and refused here,
        # BEFORE wasmtime ever compiles it -- check_module no longer accepts bytes wasmtime later rejects.
        if sid != 0:
            problem, last_rank = _section_structure_problem(sid, seen, last_rank)
            if problem:
                raise ValueError(problem)
        if sid == 2:
            imported_globals = _count_imported_globals(wasm_bytes, ps, end)
        elif sid == 6:
            defined_globals = _parse_defined_globals(wasm_bytes, ps, end)
        elif sid == 7:
            exports = _parse_exports(wasm_bytes, ps, end)
    want = ABI_GLOBAL_EXPORT.encode("utf-8")
    hits = [(kind, idx) for (nm, kind, idx) in exports if nm == want]
    if not hits:
        raise AbiMismatchError(
            f"{name}: module exports no immutable i32 `{ABI_GLOBAL_EXPORT}` global -- the ABI-major "
            "export the runtime binds is absent (stripped by a transform, or never emitted); refused "
            "(never silently). Rebuild the artifact with the pinned compiler",
            field="abi_global", expected=major, actual=None,
        )
    if len(hits) > 1:
        raise AbiMismatchError(
            f"{name}: module carries {len(hits)} `{ABI_GLOBAL_EXPORT}` exports (ambiguous; expected exactly one)",
            field="abi_global", expected=1, actual=len(hits),
        )
    kind, gidx = hits[0]
    if kind != _EXPORT_KIND_GLOBAL:
        raise AbiMismatchError(
            f"{name}: `{ABI_GLOBAL_EXPORT}` is exported with kind {kind} (expected a global, kind {_EXPORT_KIND_GLOBAL})",
            field="abi_global", expected=_EXPORT_KIND_GLOBAL, actual=kind,
        )
    if gidx < imported_globals:
        raise AbiMismatchError(
            f"{name}: `{ABI_GLOBAL_EXPORT}` names an IMPORTED global (index {gidx} < {imported_globals}), "
            "not a defined one -- an importer could supply any value; refused",
            field="abi_global", expected="defined", actual="imported",
        )
    local = gidx - imported_globals
    if local >= len(defined_globals):
        raise ValueError(f"`{ABI_GLOBAL_EXPORT}` export references global {gidx} but only {len(defined_globals)} are defined")
    valtype, mut, value = defined_globals[local]
    if valtype != _VALTYPE_I32:
        raise AbiMismatchError(
            f"{name}: `{ABI_GLOBAL_EXPORT}` global has valtype 0x{valtype:02x}, not i32 (0x{_VALTYPE_I32:02x})",
            field="abi_global", expected="i32", actual=f"0x{valtype:02x}",
        )
    if mut != _MUT_CONST:
        raise AbiMismatchError(
            f"{name}: `{ABI_GLOBAL_EXPORT}` global is mutable -- the ABI major must be immutable (a mutable "
            "global could be rewritten after the check); refused",
            field="abi_global", expected="immutable", actual="mutable",
        )
    if value != major:
        raise AbiMismatchError(
            f"{name}: `{ABI_GLOBAL_EXPORT}` global value is {value!r}, not the runtime ABI major {major!r} -- "
            "the module was emitted by a compiler with a different ABI; rebuild the artifact",
            field="abi_global", expected=major, actual=value,
        )
    return value


class _DuplicateKey(ValueError):
    def __init__(self, key: str):
        super().__init__(key)
        self.key = key


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """`object_pairs_hook`: the parser's COMPLETE view of one JSON object (every pair, in order); a repeated key is
    refused (the JS readers' scanner `__pyJsonDupKey` is its twin)."""
    from .status import _fault

    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out and _fault() != "abi_dup_keys_ignored":  # (control: the round-1 lossy parse)
            raise _DuplicateKey(k)
        out[k] = v
    return out


def read_abi_section(wasm_bytes: bytes) -> dict[str, Any]:
    """The parsed `pyths.abi` contract. Raises AbiMismatchError(field='section') when the module
    carries no such section, more than one (ambiguous -- a forged append), a non-JSON payload, or
    a payload missing a contract field; raises ValueError for a malformed module container."""
    secs = find_custom_sections(wasm_bytes, ABI_SECTION_NAME)
    if not secs:
        raise AbiMismatchError(
            f"module carries no `{ABI_SECTION_NAME}` custom section: it was not emitted by a pyths "
            f"compiler this runtime can load (accepted ABI major {SUPPORTED_ABI_MAJOR}, compiler range "
            f"{ACCEPTED_COMPILER_RANGE}); rebuild the artifact (`pyths build --force <module.py>`)",
            field="section", expected=SUPPORTED_ABI_MAJOR, actual=None,
        )
    if len(secs) > 1:
        raise AbiMismatchError(
            f"module carries {len(secs)} `{ABI_SECTION_NAME}` sections (ambiguous; expected exactly one)",
            field="section", expected=1, actual=len(secs),
        )
    try:
        # #585 round 2: duplicate-key detection on EVERY object of the section, before any field is read --
        # `json.loads` keeps the LAST value of a repeated key (`Lib/json/decoder.py:JSONObject` builds a dict from
        # the pairs), so a validator after it would judge an object the parser already rewrote
        got = json.loads(secs[0].decode("utf-8"), object_pairs_hook=_no_duplicate_keys)
    except _DuplicateKey as e:
        raise AbiMismatchError(f"`{ABI_SECTION_NAME}` section repeats the key {e.key!r} in one object (ambiguous; "
                               "refused before any field is read)", field="section", actual=e.key) from None
    except (UnicodeDecodeError, ValueError) as e:
        raise AbiMismatchError(f"`{ABI_SECTION_NAME}` section is not valid JSON ({e})", field="section") from e
    if not isinstance(got, dict):
        raise AbiMismatchError(f"`{ABI_SECTION_NAME}` section is not a JSON object", field="section")
    for f in CONTRACT_FIELDS:
        if f not in got:
            raise AbiMismatchError(f"`{ABI_SECTION_NAME}` section lacks the `{f}` field", field="section", expected=f)
    return got


def check_module(wasm_bytes: bytes, *, name: str = "<wasm>") -> dict[str, Any]:
    """Layer 1: compare the module's section against this runtime -- major AND both layout
    strings, each independently. Returns the parsed section; raises AbiMismatchError naming the
    first mismatching FIELD and both sides. Raises ValueError for a malformed module container
    (the caller lets wasmtime diagnose garbage bytes first)."""
    got = read_abi_section(wasm_bytes)
    want = expected_contract()
    # NOTE: three explicit, independent comparisons -- NOT a dict equality -- so each field has its
    # own absent-comparison mutant (validation §G-ABI-3 (v)/(vi)) and its own patched-module control.
    # B7: strict integer typing FIRST -- JSON `true`/`1.0` must NOT compare equal to the int major
    # (`True == 1` / `1.0 == 1` are Python-true). `type(x) is int` rejects bool (its type is bool)
    # and float; only a genuine int reaches the value comparison.
    if type(got["abi"]) is not int:
        raise AbiMismatchError(
            f"{name}: `{ABI_SECTION_NAME}` `abi` (major) is {got['abi']!r} ({type(got['abi']).__name__}), "
            f"not an integer -- refused (a boolean/float must not masquerade as the ABI major)",
            field="abi", expected=want["abi"], actual=got["abi"],
        )
    if got["abi"] != want["abi"]:
        raise AbiMismatchError(
            f"{name}: WASM ABI mismatch on `abi` (major): module={got['abi']!r} runtime={want['abi']!r} -- "
            "the module was emitted by a compiler with a different ABI; rebuild the artifact with the pinned compiler",
            field="abi", expected=want["abi"], actual=got["abi"],
        )
    if got["list_layout"] != want["list_layout"]:
        raise AbiMismatchError(
            f"{name}: WASM ABI mismatch on `list_layout`: module={got['list_layout']!r} runtime={want['list_layout']!r} -- "
            "a list buffer would be read at the wrong layout; refused (never silently)",
            field="list_layout", expected=want["list_layout"], actual=got["list_layout"],
        )
    if got["array_layout"] != want["array_layout"]:
        raise AbiMismatchError(
            f"{name}: WASM ABI mismatch on `array_layout`: module={got['array_layout']!r} runtime={want['array_layout']!r} -- "
            "a typed-array header would be read at the wrong layout; refused (never silently)",
            field="array_layout", expected=want["array_layout"], actual=got["array_layout"],
        )
    # B7: the section is provenance; the exported immutable i32 `__pyths_abi` global is the
    # load-bearing half. Require exactly one defined immutable i32 export == the major, BEFORE any
    # compilation/instantiation. A module with a matching section but a missing / mutable / wrong-kind
    # / wrong-value global fails LOUD here (never silently misreads at a foreign layout).
    check_abi_global_export(wasm_bytes, name=name, major=want["abi"])
    return got


# ------------------------------------------------- the batch layout field (spine M3.2, `plans/PLAN_spine_M3.md` §1.2)
# The `pyths-0.2.10-arrow-batch-v1` label (mirrors `abi.rs::ARROW_LAYOUT_VERSION` and `data/layout.py`, bound by
# tests/pythscribe/data_engine/test_m3_abi.py) and its OWN ledger (`abi.rs::ARROW_HISTORY`; `ABI_HISTORY` untouched).
ARROW_LAYOUT_VERSION = "pyths-0.2.10-arrow-batch-v1"
ARROW_HISTORY = ((1, "pyths-0.2.10-arrow-batch-v1"),)
BATCH_PREFIX = "__pyths_batch_"


def check_arrow_layout(section: dict[str, Any], export_names, *, name: str = "<wasm>") -> None:
    """`arrow_layout` is REQUIRED iff the module exports a `__pyths_batch_*` entry (additive: a 0.2.9 / scalar
    module without it still loads). A batch module missing or mismatching it, or a non-batch module carrying
    it, is refused `AbiMismatchError(field="arrow_layout")` before any call. Not in `CONTRACT_FIELDS`."""
    batch = sorted(n for n in export_names if n.startswith(BATCH_PREFIX))
    got = section.get("arrow_layout")
    if batch:
        if got != ARROW_LAYOUT_VERSION:
            raise AbiMismatchError(
                f"{name}: the module exports batch entr{'ies' if len(batch) > 1 else 'y'} {batch} but its "
                f"`{ABI_SECTION_NAME}` `arrow_layout` is {got!r}, not this runtime's {ARROW_LAYOUT_VERSION!r} -- a batch "
                "would be read at the wrong layout; refused (never silently)",
                field="arrow_layout", expected=ARROW_LAYOUT_VERSION, actual=got)
    elif "arrow_layout" in section:
        raise AbiMismatchError(f"{name}: `{ABI_SECTION_NAME}` declares `arrow_layout` {got!r} but the module exports no "
                               "`__pyths_batch_*` entry (the field is required iff one exists); refused",
                               field="arrow_layout", expected=None, actual=got)


# ------------------------------------------------- the str layout field (A.4, spec 22-10-26-lib-a4-string-subset, R-A4-13)
# The `pyths-0.2.10-str-v1` label (the 16-byte in-kernel view header + the `[u32 len][bytes]` scalar record, D-A3;
# mirrors `abi.rs::STR_LAYOUT_VERSION`) and its OWN ledger (`abi.rs::STR_HISTORY`; `ABI_HISTORY` untouched, the
# `arrow_layout` precedent: a major bump would change every numeric module's bytes, R-A4-55).
STR_LAYOUT_VERSION = "pyths-0.2.10-str-v1"
STR_HISTORY = ((1, "pyths-0.2.10-str-v1"),)
_STR_RETURNS = ("str", "str | None")


def _row_has_str(row: dict) -> bool:
    if row.get("kind") == "batch":
        # A.4 A4-E (R-A4-13): a batch row that reads or returns a `utf8` LANE (`str`, `str | None`, `str | nan`,
        # `str | NA`; a K2 field `row[<key>]: <str lane>`) -- the `abi.rs::ExportRow::has_str` twin
        def is_str(p: Any) -> bool:
            f = parse_row_field(p)
            lane = f[1] if f is not None else parse_batch_lane(p)
            return lane is not None and lane[0] == "str"

        return any(is_str(p) for p in row.get("params", ())) or is_str(row.get("returns"))
    return any(p == "str" for p in row.get("params", ())) or row.get("returns") in _STR_RETURNS


def check_str_layout(section: dict[str, Any], rows, *, name: str = "<wasm>") -> None:
    """`str_layout` is REQUIRED iff an export row has a `str` param or a `str` / `str | None` return (a numeric
    module never carries it: identical emission). A str module missing or mismatching it, or a module carrying it
    with no str row, is refused `AbiMismatchError(field="str_layout")` before any call. Not in `CONTRACT_FIELDS`."""
    from . import status as _status

    if _status._fault() == "str_layout_skip":
        return  # mutant (V-A4-5 host-skips-str-field, pip)
    stringy = sorted(r["name"] for r in (rows or ()) if isinstance(r, dict) and _row_has_str(r))
    got = section.get("str_layout")
    if stringy:
        if got != STR_LAYOUT_VERSION:
            raise AbiMismatchError(
                f"{name}: the export(s) {stringy} take or return a `str` but the module's `{ABI_SECTION_NAME}` "
                f"`str_layout` is {got!r}, not this runtime's {STR_LAYOUT_VERSION!r} -- a str would be read at the wrong "
                "layout; refused (never silently)", field="str_layout", expected=STR_LAYOUT_VERSION, actual=got)
    elif "str_layout" in section:
        raise AbiMismatchError(f"{name}: `{ABI_SECTION_NAME}` declares `str_layout` {got!r} but no export takes or "
                               "returns a `str` (the field is required iff one does); refused",
                               field="str_layout", expected=None, actual=got)


_BATCH_SCALARS = ("int", "float", "bool", "str")


def parse_batch_lane(s: Any) -> tuple[str, str] | None:
    """The ONE Python parser of a batch lane spelling (`abi.rs` twin: `engine::Lane::parse`): `T`, `T | None`,
    `T | NA` with T int / float / bool / str, and `str | nan` (A.4 A4-E: a str lane whose missing object is the
    float nan) -> (T, "" | "None" | "NA" | "nan"); anything else -> None."""
    if not isinstance(s, str):
        return None
    parts = [x.strip() for x in s.split("|")]
    if parts[0] not in _BATCH_SCALARS or len(parts) > 2:
        return None
    if len(parts) == 2 and not (parts[1] in ("None", "NA") or (parts[1] == "nan" and parts[0] == "str")):
        return None
    return parts[0], (parts[1] if len(parts) == 2 else "")


def parse_row_field(s: Any) -> tuple[Any, tuple[str, str]] | None:
    """The ONE Python parser of a K2 row-field spelling (`abi.rs` twin: `engine::Field::parse`, spine M4):
    `row[<key>]: <lane>` with the key a JSON string or a decimal int, in CANONICAL spelling (the module re-spells
    what the host asked for, and the two are compared) -> (key, lane); anything else -> None."""
    import json

    if not isinstance(s, str) or not s.startswith("row["):
        return None
    try:
        key, end = json.JSONDecoder().raw_decode(s, 4)
    except ValueError:
        return None
    if type(key) not in (str, int) or not s.startswith("]: ", end):
        return None
    lane = parse_batch_lane(s[end + 3:])
    if lane is None or row_field_spelling(key, lane) != s:
        return None
    return key, lane


def row_field_spelling(key: Any, lane: tuple[str, str] | str) -> str:
    """`row[<key>]: <lane>` in the canonical spelling `parse_row_field` / `engine::Field::spelling` agree on (the key
    through `json.dumps(ensure_ascii=False)`, the same bytes `abi.rs::json_string` writes)."""
    import json

    text = lane if isinstance(lane, str) else (lane[0] + (f" | {lane[1]}" if lane[1] else ""))
    return f"row[{json.dumps(key, ensure_ascii=False)}]: {text}"


def batch_row_problem(row: dict) -> str | None:
    """The rule of a `kind: batch` row (M3 replaced 2.7a's fail-closed arm; M4 adds K2): an entry named
    `__pyths_batch_*`; K1: the column lane (any slot) then plain constants; K2: the projected fields
    `row[<key>]: <lane>` (any slot, distinct keys) then plain constants; a return lane with at most a `None` slot,
    nothing written back (R-A2-12), never frozen (IC-4)."""
    if not row["name"].startswith(BATCH_PREFIX):
        return f"a `kind: batch` row is named `{row['name']}`, not `{BATCH_PREFIX}*`"
    if row["kernel"] not in ("K1", "K2"):
        return f"`kernel` {row['kernel']!r} is not a batch kernel kind (K1, K2)"
    params = list(row["params"])
    if row["kernel"] == "K2":
        nf = 0
        while nf < len(params) and params[nf].startswith("row["):
            nf += 1
        fields = [parse_row_field(x) for x in params[:nf]]
        consts = [parse_batch_lane(x) for x in params[nf:]]
        if any(x is None for x in fields) or len({repr(k) + type(k).__name__ for k, _ in fields}) != nf \
                or any(x is None or x[1] for x in consts):
            return (f"`params` {row['params']} is not a K2 batch signature (the fields `row[<key>]: <lane>`, distinct "
                    "keys, then plain constants)")
    else:
        lanes = [parse_batch_lane(x) for x in params]
        if not lanes or any(x is None for x in lanes) or any(x[1] for x in lanes[1:]):
            return f"`params` {row['params']} is not a K1 batch signature (the column lane, then plain constants)"
    ret = parse_batch_lane(row["returns"])
    if ret is None or ret[1] in ("NA", "nan"):
        return f"`returns` {row['returns']!r} is not a K1 return lane"
    if row["mutates"] or row["mutates_reason"] is not None or row["frozen"]:
        return "a batch entry writes nothing back and is never frozen"
    return None


# ----------------------------------------------------------- the `exports` table (spine 2.7a §1.5/§1.8)
# The compiler writes ONE row per compiled function export into the section the manifest's sha256 covers
# (`crates/pyths_codegen_wasm/src/abi.rs::ExportRow`); every host derives its lane facts -- the write-back set,
# the descriptors -- from that row, never from a caller's model. `exports_rows` is the ONE
# Python reader: pure, no wasmtime, shape + the §1.3 invariants + the constant-`false` `frozen` column (TO-B6), refused
# `AbiMismatchError(field="exports")` BEFORE any call. A section without `exports` is a pre-2.7a (v0.2.9)
# module: `None` (the caller keeps the v0.2.9 contract), unless it carries a field only a tabled module may.
ROW_FIELDS = ("name", "kind", "kernel", "params", "returns", "mutates", "mutates_reason", "frozen", "numrepr")
ROW_KINDS = frozenset({"scalar", "batch"})
ROW_KERNELS = frozenset({"K1", "K2"})
# a table-less module carrying one of these is refused: they exist only beside a table (M3/M4 fields)
_TABLED_ONLY_FIELDS = ("arrow_layout", "str_layout")


def _row_problem(i: int, row: Any, seen: set) -> str | None:
    if not isinstance(row, dict):
        return f"row {i} is not a JSON object"
    if set(row) != set(ROW_FIELDS):
        return f"row {i} has fields {sorted(row)}, expected exactly {list(ROW_FIELDS)}"
    name = row["name"]
    if not isinstance(name, str) or not name:
        return f"row {i}: `name` must be a non-empty string, got {name!r}"
    if name in seen:
        return f"row {i}: duplicate row for export `{name}`"
    seen.add(name)
    if row["kind"] not in ROW_KINDS:
        return f"row `{name}`: unknown `kind` {row['kind']!r}"
    if row["kernel"] not in ROW_KERNELS:
        return f"row `{name}`: unknown `kernel` {row['kernel']!r}"
    params = row["params"]
    if not isinstance(params, list) or not all(isinstance(p, str) and p for p in params):
        return f"row `{name}`: `params` must be a list of descriptor strings, got {params!r}"
    if not isinstance(row["returns"], str) or not row["returns"]:
        return f"row `{name}`: `returns` must be a descriptor string, got {row['returns']!r}"
    mutates = row["mutates"]
    if not isinstance(mutates, list) or not all(type(m) is int for m in mutates):
        return f"row `{name}`: `mutates` must be a list of ints, got {mutates!r}"
    if any(b <= a for a, b in zip(mutates, mutates[1:])):
        return f"row `{name}`: `mutates` {mutates} is not sorted strictly ascending"
    reason = row["mutates_reason"]
    if reason is not None and not isinstance(reason, str):
        return f"row `{name}`: `mutates_reason` must be a string or null, got {reason!r}"
    if not isinstance(row["frozen"], bool):
        return f"row `{name}`: `frozen` must be a bool, got {row['frozen']!r}"
    # §1.3, by SPELLING: the row's own list/Array indices bound `mutates`; a reasoned (escaping) row is
    # conservative = every one of them. A narrowed-but-reasoned row is an EDITED section, never trusted.
    tracked = [k for k, p in enumerate(params) if p.startswith(("list[", "Array["))]
    if not set(mutates) <= set(tracked):
        return f"row `{name}`: `mutates` {mutates} names a non-list/Array param (list/Array indices: {tracked})"
    if reason is not None and mutates != tracked:
        return (f"row `{name}`: `mutates_reason` is set ({reason!r}) but `mutates` {mutates} is not every "
                f"list/Array param {tracked} (an escaping row is conservative)")
    # #493b Mb1a (TO-B6 / NC-B56, G-B1): the `frozen` column is a constant `False`; a row claiming otherwise is
    # refused (the "row without `numrepr`" half is deferred to #493a M4, Q-1 = b)
    from . import frozen_bit_problem  # lazy: `pythscribe.runtime` imports this module

    fp = frozen_bit_problem(params, row["frozen"])
    if fp is not None:
        return f"row `{name}`: {fp}"
    return None


def exports_rows(section: dict[str, Any]) -> list[dict] | None:
    """The validated `exports` rows of a parsed `pyths.abi` section, or None for a table-less (v0.2.9)
    module. Raises AbiMismatchError(field="exports") naming the first violation."""
    if "exports" not in section:
        for f in _TABLED_ONLY_FIELDS:
            if f in section:
                raise AbiMismatchError(f"`{ABI_SECTION_NAME}` carries `{f}` but no `exports` table (a table-less "
                                       "module may not declare a tabled-only field); refused", field="exports", actual=f)
        return None
    rows = section["exports"]
    if not isinstance(rows, list):
        raise AbiMismatchError(f"`{ABI_SECTION_NAME}` `exports` is not a list", field="exports", actual=type(rows).__name__)
    seen: set = set()
    for i, row in enumerate(rows):
        problem = _row_problem(i, row, seen)
        if problem is not None:
            raise AbiMismatchError(f"`{ABI_SECTION_NAME}` `exports`: {problem}; refused before any call", field="exports",
                                   actual=row if isinstance(row, dict) else None)
    return rows


def exports_table(section: dict[str, Any]) -> dict[str, dict] | None:
    """`exports_rows` keyed by export name (None = table-less)."""
    rows = exports_rows(section)
    return None if rows is None else {r["name"]: r for r in rows}


def exceptions_rows(section: dict[str, Any], live: set[int] | None = None) -> dict[int, tuple[str, tuple[str, ...]]]:
    """#585: the module's custom exception classes, `{code: (name, mro_names)}`, from the section's `exceptions`
    field (written by `crates/pyths_codegen_wasm/src/abi.rs::exception_rows`; ABSENT = none). Validated as a whole
    before any call: present means a non-empty list (`null` is refused, as by every JS reader); codes >= 100 and
    unique, `mro[0] == name`, names unique. A row is ITSELF (identity by structure, never a name lookup): its parent
    is the OTHER row whose whole MRO is this row's `mro[1:]`, else the builtin the status decode knows
    (`status.ERROR_TYPES`) whose CPython `__mro__` names are `mro[1:]`
    (`Objects/typeobject.c:mro_implementation`, single base). A row whose MRO equals a builtin's own `__mro__`
    names is refused: names alone cannot tell it from that builtin. A violation is
    `AbiMismatchError(field="exceptions")`: a malformed table is refused, never decoded."""
    from . import status as _status

    if "exceptions" not in section:
        return {}
    raw = section["exceptions"]

    def bad(why: str, actual: Any = None) -> AbiMismatchError:
        return AbiMismatchError(f"`{ABI_SECTION_NAME}` `exceptions`: {why}; refused before any call", field="exceptions",
                                actual=actual)

    if not isinstance(raw, list) or not raw:
        raise bad("not a non-empty list", type(raw).__name__)
    out: dict[int, tuple[str, tuple[str, ...]]] = {}
    names: set[str] = set()
    for i, row in enumerate(raw):
        if not isinstance(row, dict) or set(row) not in ({"code", "name", "mro"}, {"code", "name", "mro", "live"}):
            raise bad(f"row {i} is not exactly {{code, name, mro[, live]}}", row if isinstance(row, dict) else None)
        if "live" in row and row["live"] is not True:
            raise bad(f"row {i}: live {row['live']!r} is not true (a closed row carries no `live` key)", row["live"])
        code, name, mro = row["code"], row["name"], row["mro"]
        if type(code) is float and code.is_integer():
            code = int(code)  # JSON has one number type: `100.0` IS 100 (as every JS reader parses it)
        if type(code) is not int or code < 100 or code in out:
            raise bad(f"row {i}: code {code!r} is not a fresh int >= 100", code)
        if not isinstance(name, str) or not name.isidentifier() or name in names:
            raise bad(f"row {i}: name {name!r} is not a fresh identifier", name)
        if not isinstance(mro, list) or len(mro) < 2 or not all(isinstance(n, str) for n in mro) or mro[0] != name:
            raise bad(f"row {i}: mro {mro!r} does not start with its own name", mro)
        out[code] = (name, tuple(mro))
        names.add(name)
        if "live" in row and live is not None:
            live.add(code)
    builtin_mro = {n: tuple(c.__name__ for c in t.__mro__) for n, t in _status.ERROR_TYPES.items()}
    row_mros = {mro for _n, mro in out.values()}
    if _status._fault() == "abi_exc_parent_by_name":  # control: the round-1 reader (a parent found by NAME)
        by_name = {n: m for n, m in out.values()}
        for code, (name, mro) in out.items():
            base = by_name.get(mro[1]) or builtin_mro.get(mro[1])
            if base != mro[1:]:
                raise bad(f"`{name}`'s mro {list(mro)} disagrees with its base `{mro[1]}`", list(mro))
        return out
    for code, (name, mro) in out.items():
        if builtin_mro.get(name) == mro:
            raise bad(f"`{name}`'s mro {list(mro)} is a builtin's own (ambiguous identity)", list(mro))
        tail = mro[1:]
        if tail in row_mros or builtin_mro.get(tail[0]) == tail:
            continue
        raise bad(f"`{name}`'s mro {list(mro)} is neither another row's nor a known builtin's CPython __mro__",
                  list(mro))
    return out


def exception_uses(section: dict[str, Any], rows: dict[int, tuple[str, tuple[str, ...]]],
                   exports: dict[str, dict] | None) -> dict[str, tuple[int, ...]]:
    """#585 round 6 (R6-4), round 7 (R7-1): `{export: (code, ...)}` from the section's `exception_uses` field (written
    by `crates/pyths_codegen_wasm/src/abi.rs::with_exception_uses`; ABSENT = none): for an export whose reachable code
    names a user class in a raise or a handler, those codes. The bound pip host reads the module's note region
    (`__exc_notes`) after a call of exactly these exports, and checks the rows the run logged. Validated as a whole: a non-empty object, each key an export of the
    `exports` table, each value a non-empty strictly increasing list of codes the `exceptions` rows carry. A violation
    is `AbiMismatchError(field="exception_uses")`."""
    if "exception_uses" not in section:
        return {}
    raw = section["exception_uses"]

    def bad(why: str, actual: Any = None) -> AbiMismatchError:
        return AbiMismatchError(f"`{ABI_SECTION_NAME}` `exception_uses`: {why}; refused before any call",
                                field="exception_uses", actual=actual)

    if not isinstance(raw, dict) or not raw:
        raise bad("not a non-empty object", type(raw).__name__)
    names = set(exports) if exports is not None else set()
    out: dict[str, tuple[int, ...]] = {}
    for k, v in raw.items():
        if k not in names:
            raise bad(f"{k!r} is not an export of the module", k)
        if not isinstance(v, list) or not v:
            raise bad(f"{k!r}: not a non-empty list of codes", v)
        codes = []
        for c in v:
            if type(c) is float and c.is_integer():
                c = int(c)
            if type(c) is not int or c not in rows or (codes and c <= codes[-1]):
                raise bad(f"{k!r}: {c!r} is not an increasing code of the `exceptions` rows", v)
            codes.append(c)
        out[k] = tuple(codes)
    return out


# The ONE descriptor -> WASM valtype map (a copy of `crates/pyths_codegen_wasm/src/types.rs::to_wasm_type` /
# `return_to_wasm`, bound per descriptor to the compiled `FuncType` by
# tests/pythscribe/test_spine_2_7a_readers.py, validation V-GW-3 (ii) "valtype-map binding legs"). Every pointer
# lane (list, Array, str, ...) is an i32. None = a spelling this map does not know (the export's call is refused
# as an unsupported descriptor; construction never refuses on a spelling, plan §1.5).
_SCALAR_VALTYPE = {"int": "i64", "float": "f64", "bool": "i32", "str": "i32"}
_POINTER_PREFIXES = ("list[", "Array[", "set[", "dict[", "tuple[")


def descriptor_valtype(t: str) -> str | None:
    from . import status as _status

    if _status._fault() == "valtype_map_unbound" and t == "bool":
        return "i64"  # spine 2.7a mutant (n): the map edited away from the codegen
    if t in _SCALAR_VALTYPE:
        return _SCALAR_VALTYPE[t]
    if t.startswith(_POINTER_PREFIXES):
        return "i32"
    return None


def return_valtypes(t: str) -> list[str] | None:
    if t == "None":
        return []
    if t == "str | None":
        return ["i32"]  # A.4 R-A4-7: the address 0 or a fresh record (a return-only descriptor)
    v = descriptor_valtype(t)
    return None if v is None else [v]


def module_problem(wasm_bytes: bytes, *, name: str = "<wasm>") -> str | None:
    """`check_module` as a predicate: None when the module is loadable, else the reason."""
    try:
        check_module(wasm_bytes, name=name)
    except (AbiMismatchError, ValueError) as e:
        return str(e)
    return None


# ----------------------------------------------------------------------------- Layer 2: range
_VERSION = re.compile(r"^\s*v?(\d+)(?:\.(\d+))?(?:\.(\d+))?")
_CLAUSE = re.compile(r"^\s*(>=|<=|==|>|<|!=)\s*v?(\d+(?:\.\d+){0,2})\s*$")


def parse_version(s: Any) -> tuple[int, int, int] | None:
    """`"0.2.4"` -> (0, 2, 4); a pre-release tag (`0.2.5a0`) keeps its numeric prefix. Non-string /
    unparsable -> None (an out-of-range answer, never a guess)."""
    if not isinstance(s, str):
        return None
    m = _VERSION.match(s)
    if not m:
        return None
    return tuple(int(x or 0) for x in m.groups())  # type: ignore[return-value]


def version_in_range(version: Any, spec: str = ACCEPTED_COMPILER_RANGE) -> bool:
    """Dependency-free PEP-440-style range check for the clauses `_pin.py` uses (`>=`, `<`, and the
    other comparison operators), comma-separated. An unparsable version is OUT of range."""
    v = parse_version(version)
    if v is None:
        return False
    for raw in spec.split(","):
        m = _CLAUSE.match(raw)
        if not m:
            raise ValueError(f"unsupported range clause {raw!r} in {spec!r}")
        op, bound = m.group(1), parse_version(m.group(2))
        assert bound is not None
        ok = {
            ">=": v >= bound, "<=": v <= bound, "==": v == bound, "!=": v != bound, ">": v > bound, "<": v < bound,
        }[op]
        if not ok:
            return False
    return True


def compiler_version_problem(version: Any) -> str | None:
    """Layer 2 predicate for `artifacts.resolve()`: None when `manifest.compiler.version` is within
    `ACCEPTED_COMPILER_RANGE`, else a message naming the version and the range."""
    if version_in_range(version):
        return None
    return (
        f"artifact was built by pyths {version!r}, outside the compiler range this pythscribe runtime "
        f"loads ({ACCEPTED_COMPILER_RANGE}); rebuild it with the pinned compiler (`pyths build --force <module.py>`)"
    )
