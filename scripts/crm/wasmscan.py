"""#534 (CORE-MATH blob): a pure-Python reader for the MVP WebAssembly modules the blob build links.

It is the build-side analysis tool, used by `scripts/crm/build_crm_blob.py` and the C1 gates:

* the module structure (types, imports, functions, globals, exports, data segments, custom sections,
  the `name` section's function and data-segment names);
* a full MVP instruction decoder over every code body. An opcode outside the WebAssembly 1.0 (MVP)
  set, a non-MVP block type, or a non-zero reserved byte is a FEATURE VIOLATION (the
  `crm-feature-scan` gate, requirements §4.2). The decoder never skips an opcode it does not know: an
  unknown byte is a violation, so the scan cannot pass vacuously;
* the shadow-stack frame of every function (`global.get $sp; i32.const N; i32.sub`, or the
  `i32.const -N; i32.add` spelling) and the call graph, from which each entry's maximum stack need is
  the longest path (H6). A non-constant stack adjustment, or a call cycle, makes the need UNBOUNDED,
  which the build refuses.

It reads bytes only; it never runs a module. The product splicer is Rust (`wasmparser`); this file is
the build-time measurement and the feature gate, which both must work without a `pyths` binary.
"""
from __future__ import annotations

import dataclasses
import struct
from typing import Iterator

MAGIC = b"\x00asm\x01\x00\x00\x00"
SEC_NAMES = {0: "custom", 1: "type", 2: "import", 3: "function", 4: "table", 5: "memory", 6: "global",
             7: "export", 8: "start", 9: "elem", 10: "code", 11: "data", 12: "datacount"}
VALTYPES = {0x7F: "i32", 0x7E: "i64", 0x7D: "f32", 0x7C: "f64"}


class WasmError(ValueError):
    pass


def leb_u(b: bytes, i: int) -> tuple[int, int]:
    r = s = 0
    while True:
        if i >= len(b):
            raise WasmError("truncated LEB")
        x = b[i]
        i += 1
        r |= (x & 0x7F) << s
        s += 7
        if x < 0x80:
            return r, i


def leb_s(b: bytes, i: int, bits: int) -> tuple[int, int]:
    r = s = 0
    while True:
        if i >= len(b):
            raise WasmError("truncated LEB")
        x = b[i]
        i += 1
        r |= (x & 0x7F) << s
        s += 7
        if x < 0x80:
            if s < bits + 7 and (x & 0x40):
                r -= 1 << s
            return r, i


def name_at(b: bytes, i: int) -> tuple[str, int]:
    n, i = leb_u(b, i)
    return b[i:i + n].decode("utf-8"), i + n


# --- the MVP instruction set (WebAssembly 1.0) -------------------------------------------------------
# immediate kinds: "" none, "bt" block type, "idx" u32, "br_table", "call_ind" (typeidx + 0x00),
# "mem" memarg (align, offset), "mem0" one reserved 0x00 byte, "i32" s32, "i64" s64, "f32" 4 bytes,
# "f64" 8 bytes.
MVP: dict[int, tuple[str, str]] = {}


def _op(code: int, name: str, imm: str = "") -> None:
    MVP[code] = (name, imm)


for c, n in [(0x00, "unreachable"), (0x01, "nop"), (0x05, "else"), (0x0B, "end"), (0x0F, "return"),
             (0x1A, "drop"), (0x1B, "select")]:
    _op(c, n)
for c, n in [(0x02, "block"), (0x03, "loop"), (0x04, "if")]:
    _op(c, n, "bt")
for c, n in [(0x0C, "br"), (0x0D, "br_if"), (0x10, "call"), (0x20, "local.get"), (0x21, "local.set"),
             (0x22, "local.tee"), (0x23, "global.get"), (0x24, "global.set")]:
    _op(c, n, "idx")
_op(0x0E, "br_table", "br_table")
_op(0x11, "call_indirect", "call_ind")
_LOADSTORE = ["i32.load", "i64.load", "f32.load", "f64.load", "i32.load8_s", "i32.load8_u", "i32.load16_s",
              "i32.load16_u", "i64.load8_s", "i64.load8_u", "i64.load16_s", "i64.load16_u", "i64.load32_s",
              "i64.load32_u", "i32.store", "i64.store", "f32.store", "f64.store", "i32.store8", "i32.store16",
              "i64.store8", "i64.store16", "i64.store32"]
for k, n in enumerate(_LOADSTORE):
    _op(0x28 + k, n, "mem")
_op(0x3F, "memory.size", "mem0")
_op(0x40, "memory.grow", "mem0")
_op(0x41, "i32.const", "i32")
_op(0x42, "i64.const", "i64")
_op(0x43, "f32.const", "f32")
_op(0x44, "f64.const", "f64")
_NUMERIC = """i32.eqz i32.eq i32.ne i32.lt_s i32.lt_u i32.gt_s i32.gt_u i32.le_s i32.le_u i32.ge_s i32.ge_u
i64.eqz i64.eq i64.ne i64.lt_s i64.lt_u i64.gt_s i64.gt_u i64.le_s i64.le_u i64.ge_s i64.ge_u
f32.eq f32.ne f32.lt f32.gt f32.le f32.ge f64.eq f64.ne f64.lt f64.gt f64.le f64.ge
i32.clz i32.ctz i32.popcnt i32.add i32.sub i32.mul i32.div_s i32.div_u i32.rem_s i32.rem_u i32.and i32.or
i32.xor i32.shl i32.shr_s i32.shr_u i32.rotl i32.rotr i64.clz i64.ctz i64.popcnt i64.add i64.sub i64.mul
i64.div_s i64.div_u i64.rem_s i64.rem_u i64.and i64.or i64.xor i64.shl i64.shr_s i64.shr_u i64.rotl
i64.rotr f32.abs f32.neg f32.ceil f32.floor f32.trunc f32.nearest f32.sqrt f32.add f32.sub f32.mul f32.div
f32.min f32.max f32.copysign f64.abs f64.neg f64.ceil f64.floor f64.trunc f64.nearest f64.sqrt f64.add
f64.sub f64.mul f64.div f64.min f64.max f64.copysign i32.wrap_i64 i32.trunc_f32_s i32.trunc_f32_u
i32.trunc_f64_s i32.trunc_f64_u i64.extend_i32_s i64.extend_i32_u i64.trunc_f32_s i64.trunc_f32_u
i64.trunc_f64_s i64.trunc_f64_u f32.convert_i32_s f32.convert_i32_u f32.convert_i64_s f32.convert_i64_u
f32.demote_f64 f64.convert_i32_s f64.convert_i32_u f64.convert_i64_s f64.convert_i64_u f64.promote_f32
i32.reinterpret_f32 i64.reinterpret_f64 f32.reinterpret_i32 f64.reinterpret_i64""".split()
for k, n in enumerate(_NUMERIC):
    _op(0x45 + k, n)
assert MVP[0xBF][0] == "f64.reinterpret_i64"

# Named non-MVP opcodes, for a readable violation (anything else outside MVP is "unknown opcode").
NON_MVP_NAMES = {0xC0: "i32.extend8_s (sign-ext)", 0xC1: "i32.extend16_s (sign-ext)",
                 0xC2: "i64.extend8_s (sign-ext)", 0xC3: "i64.extend16_s (sign-ext)",
                 0xC4: "i64.extend32_s (sign-ext)", 0xFC: "0xFC prefix (trunc_sat / bulk-memory)",
                 0xFD: "0xFD prefix (SIMD)", 0xFE: "0xFE prefix (threads)", 0x1C: "select t (reference-types)",
                 0x25: "table.get", 0x26: "table.set", 0xD0: "ref.null", 0xD1: "ref.is_null", 0xD2: "ref.func",
                 0x06: "try (exceptions)", 0x07: "catch", 0x08: "throw", 0x09: "rethrow", 0x12: "return_call",
                 0x13: "return_call_indirect", 0x18: "delegate", 0x19: "catch_all"}


@dataclasses.dataclass
class Instr:
    op: str
    code: int
    imm: object
    offset: int  # byte offset of the opcode inside the body


@dataclasses.dataclass
class Body:
    index: int  # function index (imports first)
    locals: list[tuple[int, str]]
    code: bytes  # the raw body bytes (locals + expression)
    instrs: list[Instr]
    violations: list[str]


@dataclasses.dataclass
class DataSeg:
    index: int
    mode: str  # "active" | "passive"
    memory: int
    offset: int | None  # the i32.const offset of an active segment, else None
    offset_expr_ok: bool
    data: bytes
    name: str | None = None


@dataclasses.dataclass
class Module:
    raw: bytes
    sections: list[tuple[int, str | None, bytes]]
    types: list[tuple[tuple[str, ...], tuple[str, ...]]]
    imports: list[tuple[str, str, str, object]]  # (module, field, kind, desc)
    func_types: list[int]  # type index per DEFINED function
    globals: list[dict]
    exports: list[tuple[str, str, int]]
    start: int | None
    has_table: bool
    has_elem: bool
    bodies: list[Body]
    data: list[DataSeg]
    func_names: dict[int, str]
    data_names: dict[int, str]
    violations: list[str]

    @property
    def n_func_imports(self) -> int:
        return sum(1 for _, _, k, _ in self.imports if k == "func")

    def func_type(self, findex: int) -> tuple[tuple[str, ...], tuple[str, ...]]:
        n = self.n_func_imports
        if findex < n:
            fi = [d for _, _, k, d in self.imports if k == "func"][findex]
            return self.types[fi]
        return self.types[self.func_types[findex - n]]

    def export_func(self, name: str) -> int | None:
        for n, k, i in self.exports:
            if n == name and k == "func":
                return i
        return None

    def custom(self, name: str) -> list[bytes]:
        return [body for sid, nm, body in self.sections if sid == 0 and nm == name]


def _valtype(b: bytes, i: int, where: str, viol: list[str]) -> tuple[str, int]:
    t = b[i]
    if t not in VALTYPES:
        viol.append(f"{where}: non-MVP value type 0x{t:02x}")
        return f"0x{t:02x}", i + 1
    return VALTYPES[t], i + 1


def decode_expr(b: bytes, i: int, end: int, where: str, viol: list[str]) -> tuple[list[Instr], int]:
    """Decode one expression up to its final `end` (depth 0)."""
    out: list[Instr] = []
    depth = 0
    while i < end:
        at = i
        code = b[i]
        i += 1
        if code not in MVP:
            viol.append(f"{where} @+{at}: non-MVP opcode 0x{code:02x} ({NON_MVP_NAMES.get(code, 'unknown opcode')})")
            return out, end  # cannot continue decoding past an unknown opcode
        name, kind = MVP[code]
        imm: object = None
        if kind == "bt":
            t = b[i]
            if t == 0x40:
                imm, i = None, i + 1
            elif t in VALTYPES:
                imm, i = VALTYPES[t], i + 1
            else:
                viol.append(f"{where} @+{at}: non-MVP block type 0x{t:02x} (multi-value)")
                return out, end
            depth += 1
        elif kind == "idx":
            imm, i = leb_u(b, i)
        elif kind == "br_table":
            n, i = leb_u(b, i)
            labels = []
            for _ in range(n + 1):
                x, i = leb_u(b, i)
                labels.append(x)
            imm = labels
        elif kind == "call_ind":
            ti, i = leb_u(b, i)
            if b[i] != 0x00:
                viol.append(f"{where} @+{at}: call_indirect with a non-zero table byte (reference-types)")
            imm, i = ti, i + 1
        elif kind == "mem":
            a, i = leb_u(b, i)
            o, i = leb_u(b, i)
            if a >= 64:
                viol.append(f"{where} @+{at}: memarg with a memory index flag (multi-memory)")
            imm = (a, o)
        elif kind == "mem0":
            if b[i] != 0x00:
                viol.append(f"{where} @+{at}: {name} with a non-zero memory byte (multi-memory)")
            i += 1
        elif kind == "i32":
            imm, i = leb_s(b, i, 32)
        elif kind == "i64":
            imm, i = leb_s(b, i, 64)
        elif kind == "f32":
            imm, i = b[i:i + 4], i + 4
        elif kind == "f64":
            imm, i = b[i:i + 8], i + 8
        out.append(Instr(name, code, imm, at))
        if name == "end":
            if depth == 0:
                return out, i
            depth -= 1
    viol.append(f"{where}: expression not terminated by `end`")
    return out, i


def _const_expr(b: bytes, i: int, where: str, viol: list[str]) -> tuple[list[Instr], int]:
    instrs, j = decode_expr(b, i, len(b), where, viol)
    return instrs, j


def parse(raw: bytes) -> Module:
    if raw[:8] != MAGIC:
        raise WasmError("not a WebAssembly 1.0 binary")
    viol: list[str] = []
    sections: list[tuple[int, str | None, bytes]] = []
    i = 8
    while i < len(raw):
        sid = raw[i]
        n, j = leb_u(raw, i + 1)
        body = raw[j:j + n]
        nm = None
        if sid == 0:
            nm, k = name_at(raw, j)
            body = raw[k:j + n]
        elif sid > 12:
            viol.append(f"non-MVP section id {sid}")
        sections.append((sid, nm, body))
        i = j + n
    m = Module(raw, sections, [], [], [], [], [], None, False, False, [], [], {}, {}, viol)
    for sid, nm, b in sections:
        if sid == 1:
            cnt, k = leb_u(b, 0)
            for t in range(cnt):
                if b[k] != 0x60:
                    viol.append(f"type {t}: non-function type form 0x{b[k]:02x}")
                    break
                k += 1
                np_, k = leb_u(b, k)
                ps = []
                for _ in range(np_):
                    v, k = _valtype(b, k, f"type {t}", viol)
                    ps.append(v)
                nr, k = leb_u(b, k)
                rs = []
                for _ in range(nr):
                    v, k = _valtype(b, k, f"type {t}", viol)
                    rs.append(v)
                if nr > 1:
                    viol.append(f"type {t}: {nr} results (multi-value)")
                m.types.append((tuple(ps), tuple(rs)))
        elif sid == 2:
            cnt, k = leb_u(b, 0)
            for _ in range(cnt):
                mod, k = name_at(b, k)
                fld, k = name_at(b, k)
                kind = b[k]
                k += 1
                if kind == 0:
                    ti, k = leb_u(b, k)
                    m.imports.append((mod, fld, "func", ti))
                elif kind == 1:
                    m.imports.append((mod, fld, "table", None))
                    k += 1
                    flags = b[k]
                    k += 1
                    _, k = leb_u(b, k)
                    if flags & 1:
                        _, k = leb_u(b, k)
                elif kind == 2:
                    flags = b[k]
                    k += 1
                    mn, k = leb_u(b, k)
                    mx = None
                    if flags & 1:
                        mx, k = leb_u(b, k)
                    if flags & ~1:
                        viol.append(f"import {mod}.{fld}: memory flags 0x{flags:02x} (shared / memory64)")
                    m.imports.append((mod, fld, "memory", (mn, mx)))
                elif kind == 3:
                    vt, k = _valtype(b, k, f"import {mod}.{fld}", viol)
                    mut = b[k]
                    k += 1
                    m.imports.append((mod, fld, "global", (vt, mut)))
                    if mut:
                        viol.append(f"import {mod}.{fld}: IMPORTED MUTABLE global")
                else:
                    viol.append(f"import {mod}.{fld}: unknown import kind {kind}")
                    break
        elif sid == 3:
            cnt, k = leb_u(b, 0)
            for _ in range(cnt):
                ti, k = leb_u(b, k)
                m.func_types.append(ti)
        elif sid == 4:
            m.has_table = True
        elif sid == 6:
            cnt, k = leb_u(b, 0)
            for g in range(cnt):
                vt, k = _valtype(b, k, f"global {g}", viol)
                mut = b[k]
                k += 1
                init, k = _const_expr(b, k, f"global {g} init", viol)
                m.globals.append({"type": vt, "mutable": bool(mut), "init": init})
        elif sid == 7:
            cnt, k = leb_u(b, 0)
            for _ in range(cnt):
                nm2, k = name_at(b, k)
                kind = b[k]
                k += 1
                idx, k = leb_u(b, k)
                m.exports.append((nm2, {0: "func", 1: "table", 2: "memory", 3: "global"}.get(kind, "?"), idx))
        elif sid == 8:
            m.start, _ = leb_u(b, 0)
        elif sid == 9:
            m.has_elem = True
        elif sid == 10:
            cnt, k = leb_u(b, 0)
            nimp = sum(1 for x in m.imports if x[2] == "func")
            for f in range(cnt):
                sz, k = leb_u(b, k)
                end = k + sz
                body = b[k:end]
                fv: list[str] = []
                nl, q = leb_u(body, 0)
                locs = []
                for _ in range(nl):
                    c, q = leb_u(body, q)
                    v, q = _valtype(body, q, f"func {nimp + f} locals", fv)
                    locs.append((c, v))
                instrs, _ = decode_expr(body, q, len(body), f"func {nimp + f}", fv)
                m.bodies.append(Body(nimp + f, locs, body, instrs, fv))
                viol.extend(fv)
                k = end
        elif sid == 11:
            cnt, k = leb_u(b, 0)
            for d in range(cnt):
                flag, k = leb_u(b, k)
                if flag == 0:
                    expr, k = _const_expr(b, k, f"data {d} offset", viol)
                    ok = len(expr) == 2 and expr[0].op == "i32.const" and expr[1].op == "end"
                    off = expr[0].imm if ok else None
                    n, k = leb_u(b, k)
                    m.data.append(DataSeg(d, "active", 0, off, ok, b[k:k + n]))
                    k += n
                elif flag == 1:
                    n, k = leb_u(b, k)
                    m.data.append(DataSeg(d, "passive", 0, None, False, b[k:k + n]))
                    viol.append(f"data {d}: PASSIVE segment (bulk-memory)")
                    k += n
                elif flag == 2:
                    mi, k = leb_u(b, k)
                    expr, k = _const_expr(b, k, f"data {d} offset", viol)
                    ok = len(expr) == 2 and expr[0].op == "i32.const"
                    n, k = leb_u(b, k)
                    m.data.append(DataSeg(d, "active", mi, expr[0].imm if ok else None, ok, b[k:k + n]))
                    viol.append(f"data {d}: explicit memory index (bulk-memory encoding)")
                    k += n
                else:
                    viol.append(f"data {d}: unknown segment flag {flag}")
                    break
        elif sid == 12:
            viol.append("datacount section (bulk-memory)")
        elif sid == 0 and nm == "name":
            k = 0
            while k < len(b):
                sub = b[k]
                sz, k2 = leb_u(b, k + 1)
                if sub in (1, 9):  # function names / data-segment names
                    cnt, q = leb_u(b, k2)
                    for _ in range(cnt):
                        idx, q = leb_u(b, q)
                        s, q = name_at(b, q)
                        (m.func_names if sub == 1 else m.data_names)[idx] = s
                k = k2 + sz
    for seg in m.data:
        seg.name = m.data_names.get(seg.index)
    return m


FORBIDDEN_CUSTOM = ("producers", "target_features")
# MU2 2.3 r1 S2 (guideline C5, no toolchain residue in published bytes): DWARF is never shipped in a blob module
FORBIDDEN_CUSTOM_PREFIXES = (".debug_",)


def feature_scan(raw: bytes) -> list[str]:
    """The `crm-feature-scan` predicate (requirements §4.2): [] iff the module is MVP-only, has no
    imported or exported mutable global, no table / element / start, no `call_indirect`, no
    `producers` / `target_features` custom section, and no `.debug_*` (DWARF) custom section."""
    try:
        m = parse(raw)
    except WasmError as e:
        return [f"unparseable: {e}"]
    v = list(m.violations)
    for sid, nm, _ in m.sections:
        if sid == 0 and nm in FORBIDDEN_CUSTOM:
            v.append(f"custom section `{nm}` present")
        elif sid == 0 and nm.startswith(FORBIDDEN_CUSTOM_PREFIXES):
            v.append(f"custom section `{nm}` present (DWARF debug info: toolchain residue)")
    for n, k, idx in m.exports:
        if k == "global" and m.globals and idx < len(m.globals) and m.globals[idx]["mutable"]:
            v.append(f"export `{n}`: EXPORTED mutable global")
    if m.has_table:
        v.append("table section present (S4 refuses tables)")
    if m.has_elem:
        v.append("element section present")
    if m.start is not None:
        v.append("start function present")
    for body in m.bodies:
        for ins in body.instrs:
            if ins.op == "call_indirect":
                v.append(f"func {body.index}: call_indirect (S4 refuses it)")
    return v


def stack_frames(m: Module, sp_global: int = 0) -> tuple[dict[int, int], dict[int, set[int]], list[str]]:
    """Per defined function: its constant shadow-stack frame (bytes), its direct callees, and any
    UNBOUNDED adjustment found (a non-constant `global.get $sp … i32.sub`)."""
    frames: dict[int, int] = {}
    calls: dict[int, set[int]] = {}
    problems: list[str] = []
    for body in m.bodies:
        fr = 0
        cs: set[int] = set()
        ins = body.instrs
        for k, x in enumerate(ins):
            if x.op == "call":
                cs.add(x.imm)  # type: ignore[arg-type]
            if x.op == "global.get" and x.imm == sp_global:
                nxt = ins[k + 1] if k + 1 < len(ins) else None
                nxt2 = ins[k + 2] if k + 2 < len(ins) else None
                if nxt is not None and nxt.op == "i32.const" and nxt2 is not None and nxt2.op in ("i32.sub", "i32.add"):
                    amount = nxt.imm if nxt2.op == "i32.sub" else -nxt.imm  # type: ignore[operator]
                    if amount > 0:
                        fr = max(fr, amount)
                elif nxt is not None and nxt.op in ("local.tee", "local.set", "global.set", "end", "return",
                                                     "i32.store", "drop"):
                    pass  # a save / restore of the pointer, not an adjustment
                elif nxt is not None and nxt.op in ("local.get",) and nxt2 is not None and nxt2.op == "i32.sub":
                    problems.append(f"func {body.index} ({m.func_names.get(body.index, '?')}): "
                                    "a NON-CONSTANT stack adjustment (alloca/VLA) -- the need is unbounded")
        frames[body.index] = fr
        calls[body.index] = cs
    return frames, calls, problems


def max_need(m: Module, entry: int, sp_global: int = 0) -> int:
    """H6: the maximum shadow-stack bytes live under `entry` (longest call path, frames summed)."""
    frames, calls, problems = stack_frames(m, sp_global)
    if problems:
        raise WasmError("; ".join(problems))
    memo: dict[int, int] = {}

    def depth(f: int, stack: tuple[int, ...]) -> int:
        if f in stack:
            raise WasmError(f"call cycle through func {f} ({m.func_names.get(f, '?')}): the need is unbounded")
        if f in memo:
            return memo[f]
        d = frames.get(f, 0) + max([depth(c, stack + (f,)) for c in calls.get(f, ()) if c in frames] or [0])
        memo[f] = d
        return d

    return depth(entry, ())


def recursive_reserve(m: Module, entry: int, depth: int, sp_global: int = 0) -> dict:
    """The stack reserve of an entry whose call graph has BOUNDED recursion (requirements 4.2.5, the regex engine's
    parser and compiler: every recursive function takes the ONE depth counter, `depth` = SRE_MAX_DEPTH):

        reserve = depth x C_max + M

    `C_max` = the largest per-level cost over the recursion cycles reachable from `entry`, taken as the sum of the frames
    of the strongly connected component (an upper bound on every simple cycle through it). `M` = the longest path over
    the condensation, each component counted once. It is an upper bound because the depth counter is shared: the levels
    of two nested cycles sum to at most `depth`. A non-constant stack adjustment stays a refusal, as in `max_need`.

    `tail` = the most one level of any cycle can need, with everything it calls below it: what a recursive entry's stack
    check must leave room for. Read a module with LLVM's frames: `wasm-opt` inlines, and a body with two adjustments reads
    here as their max."""
    frames, calls, problems = stack_frames(m, sp_global)
    if problems:
        raise WasmError("; ".join(problems))
    # Tarjan, iterative: the engine's call graph is deep enough to matter for a recursive walk
    index: dict[int, int] = {}
    low: dict[int, int] = {}
    on: set[int] = set()
    stack: list[int] = []
    comp: dict[int, int] = {}
    comps: list[list[int]] = []
    todo = [(entry, iter(sorted(c for c in calls.get(entry, ()) if c in frames)))]
    index[entry] = low[entry] = 0
    stack.append(entry)
    on.add(entry)
    n = 1
    while todo:
        f, it = todo[-1]
        for c in it:
            if c not in index:
                index[c] = low[c] = n
                n += 1
                stack.append(c)
                on.add(c)
                todo.append((c, iter(sorted(x for x in calls.get(c, ()) if x in frames))))
                break
            if c in on:
                low[f] = min(low[f], index[c])
        else:
            todo.pop()
            if todo:
                low[todo[-1][0]] = min(low[todo[-1][0]], low[f])
            if low[f] == index[f]:
                members = []
                while True:
                    x = stack.pop()
                    on.discard(x)
                    comp[x] = len(comps)
                    members.append(x)
                    if x == f:
                        break
                comps.append(members)
    cost = [sum(frames.get(x, 0) for x in c) for c in comps]
    cyclic = [len(c) > 1 or c[0] in calls.get(c[0], ()) for c in comps]
    c_max = max((cost[i] for i in range(len(comps)) if cyclic[i]), default=0)
    best: dict[int, int] = {}  # Tarjan emits a component after every component it reaches
    for i, c in enumerate(comps):
        succ = {comp[y] for x in c for y in calls.get(x, ()) if y in comp and comp[y] != i}
        best[i] = cost[i] + max((best[s] for s in succ), default=0)
    longest = best[comp[entry]]
    worst = sorted(((cost[i], [m.func_names.get(x, str(x)) for x in comps[i]]) for i in range(len(comps)) if cyclic[i]),
                   key=lambda t: -t[0])[:4]
    tail = max((best[i] for i in range(len(comps)) if cyclic[i]), default=0)
    return {"C_max": c_max, "M": longest, "tail": tail, "depth": depth, "reserve": depth * c_max + longest, "cycles": worst}


def reachable(m: Module, entry: int) -> list[int]:
    _, calls, _ = stack_frames(m)
    seen: list[int] = []
    todo = [entry]
    while todo:
        f = todo.pop()
        if f in seen:
            continue
        seen.append(f)
        todo.extend(sorted(calls.get(f, ())))
    return sorted(seen)


def iter_store_consts(body: Body) -> Iterator[tuple[int, int]]:
    """(address, store offset) for every `i32.const A` immediately followed by a store (a constant-address
    store)."""
    for k in range(len(body.instrs) - 1):
        a, b2 = body.instrs[k], body.instrs[k + 1]
        if a.op == "i32.const" and b2.op.endswith(("store", "store8", "store16", "store32")):
            yield a.imm, b2.imm[1]  # type: ignore[index,misc]


def f64_bits(x: float) -> int:
    return struct.unpack("<Q", struct.pack("<d", x))[0]
