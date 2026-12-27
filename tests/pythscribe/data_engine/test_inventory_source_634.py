"""#634: the binding inventory (which names a WASM kernel lowers by spelling, so which bindings must be proven to be the
interpreter's own) comes from the COMPILER, recorded in the module it writes (`pyths.bindings`), never from
interpreter metadata a Python program can rebind.

Every value the pre-#634 inventory read in-process (`_symtable`'s callable, scope constants and flag bits; `_ast`'s
node classes and their `_fields`) is mutated, one per row, in a fresh interpreter, while a program binding the
lowering fixes is replaced (`math.exp = lambda x: 5.0`; a module-level `abs`). Each row: `fallback="raise"` refuses
on the pandas and polars engine lanes, the default fallback returns CPython's value, and the scalar `@wasm` wrapper
runs the CPython body.

Paired control (RED): the same rows with the inventory routed back through the pre-#634 in-process reader
(`_old_inventory`, the reader as it was, installed over `_binding_proof.parse_inventory` / `module_inventory`):
the `_symtable` rows are then ADMITTED and the kernel computes the interpreter's `exp`, and every row's old
inventory is smaller than the clean one.

The module carries its section, the section is bound to the source, a module without one is refused: the reader's
own rows (`test_section_*`), each with the mutant that turns it RED.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from conftest import gate_import

pd = gate_import("pandas")
pl = gate_import("polars")

from m3_common import compiler_fault, engine_env, release_pyths  # noqa: E402,F401

ROOT = Path(__file__).resolve().parents[3]

KERNELS = textwrap.dedent('''
    import math
    from pythscribe import wasm


    def k(x: float) -> float:
        return math.exp(x)


    def a(x: float) -> float:
        return abs(x) + 0.5


    @wasm
    def w(x: float) -> float:
        return math.exp(x)


    abs = lambda x: 7.0  # noqa: E731 -- the module rebinding the lowering of `a` fixes
''')

# Every Python-writable value the pre-#634 inventory read (`_binding_proof._global_reads`, `_walk`, `inventory` at
# 3af5adbe), one mutation each. (`_symtable.symtable` replaced; its constants and flag bits rebound; `_ast`'s
# classes rebound; `_fields` emptied on each node class the kernels' path walks.)
MUTATIONS = {
    "symtable.USE": "import _symtable; _symtable.USE = 0",
    "symtable.SCOPE_OFF": "import _symtable; _symtable.SCOPE_OFF = 40",
    "symtable.SCOPE_MASK": "import _symtable; _symtable.SCOPE_MASK = 0",
    "symtable.GLOBAL_IMPLICIT": "import _symtable; _symtable.GLOBAL_IMPLICIT = 99",
    "symtable.GLOBAL_EXPLICIT+IMPLICIT": "import _symtable; _symtable.GLOBAL_EXPLICIT = _symtable.GLOBAL_IMPLICIT = 98",
    "symtable.TYPE_FUNCTION": "import _symtable; _symtable.TYPE_FUNCTION = 99",
    "symtable.TYPE_ANNOTATION": "import _symtable; _symtable.TYPE_ANNOTATION = _symtable.TYPE_FUNCTION",
    "symtable.symtable": ("import _symtable; _o = _symtable.symtable\n"
                          "_symtable.symtable = lambda s, f, m: _o('pass', f, m)"),
    "ast.Module._fields": "import _ast; _ast.Module._fields = ()",
    "ast.FunctionDef._fields": "import _ast; _ast.FunctionDef._fields = ()",
    "ast.Return._fields": "import _ast; _ast.Return._fields = ()",
    "ast.Call._fields": "import _ast; _ast.Call._fields = ()",
    "ast.Attribute": "import _ast; _ast.Attribute = type('Attribute', (), {})",
    "ast.Name": "import _ast; _ast.Name = type('Name', (), {})",
    "ast.AST": "import _ast; _ast.AST = type('AST', (), {})",
}
# where the value-level control can show the admission: a mutation that leaves pythscribe's own kernel location
# (`_static.locate`, `ast.walk`) working; under an `_ast` mutation the location itself refuses first
VALUE_CONTROL = tuple(m for m in MUTATIONS if m.startswith("symtable."))

# The pre-#634 reader, verbatim in behaviour (the control's inventory): reads `_symtable` / `_ast` NOW.
OLD_INVENTORY = textwrap.dedent('''
    def _old_inventory(source, fault=None):
        import _ast, _symtable
        from pythscribe import _binding_proof as bp

        def reads(table, out):
            shift, mask = _symtable.SCOPE_OFF, _symtable.SCOPE_MASK
            scopes = (_symtable.GLOBAL_IMPLICIT, _symtable.GLOBAL_EXPLICIT)
            for child in table.children:
                if child.type == _symtable.TYPE_ANNOTATION:
                    continue
                if child.type in (_symtable.TYPE_FUNCTION, _symtable.TYPE_CLASS):
                    for n, flags in child.symbols.items():
                        if (flags >> shift) & mask in scopes and flags & _symtable.USE:
                            out.add(n)
                reads(child, out)

        def walk(node):
            get = object.__getattribute__
            stack = [node]
            while stack:
                n = stack.pop()
                yield n
                for f in n._fields:
                    try:
                        v = get(n, f)
                    except AttributeError:
                        continue
                    if type(v) is list:
                        stack.extend(x for x in v if isinstance(x, _ast.AST))
                    elif isinstance(v, _ast.AST):
                        stack.append(v)

        out = set()
        reads(_symtable.symtable(source, "<kernel>", "exec"), out)
        nodes = list(walk(compile(source, "<kernel>", "exec", 0x400)))
        if any(type(n) is _ast.Name and n.id == "Array" for n in nodes):
            out.add("Array")
        names = tuple(sorted(n for n in out if bp.obligation(n) is not None))
        attrs = ()
        if "math" in names:
            attrs = tuple(sorted({n.attr for n in nodes if type(n) is _ast.Attribute
                                  and type(n.value) is _ast.Name and n.value.id == "math"}))
        return names, attrs
''')

DRIVER = textwrap.dedent('''
    import json, math, sys, warnings
    warnings.simplefilter("ignore")
    sys.path.insert(0, sys.argv[1])
    import pandas as pd, polars as pl
    from pythscribe import wasm, binding_of
    from pythscribe import _binding_proof as bp
    from pythscribe.decorators import WasmEngineRefusal, ModeError, StaticDecorationError
    import kernels_634 as m
    OLD
    KSRC = "def k(x: float) -> float:\\n    return math.exp(x)\\n"
    out = {"old_clean": _old_inventory(KSRC)}
    if CONTROL:
        bp.parse_inventory = lambda payload, source, fault=None: _old_inventory(source)
        bp.module_inventory = lambda data, source, fault=None: _old_inventory(source)
    math.exp = lambda x: 5.0
    exec(MUTATION, {})
    try:
        out["old_mutated"] = _old_inventory(KSRC)
    except Exception as e:
        out["old_mutated"] = repr(e)

    def outcome(call):
        try:
            r = call()
            return ["ok", [float(v) for v in r]] if not isinstance(r, float) else ["ok", r]
        except (WasmEngineRefusal, ModeError, StaticDecorationError) as e:
            return ["refuse", type(e).__name__, str(e)[:300]]
        except Exception as e:
            return ["raise", type(e).__name__, str(e)[:300]]

    s = pd.Series([1.5])
    strict = wasm(fallback="raise")
    out["pandas_strict"] = outcome(lambda: s.map(m.k, engine=strict).tolist())
    out["pandas_default"] = outcome(lambda: s.map(m.k, engine=wasm).tolist())
    out["pandas_abs_strict"] = outcome(lambda: s.map(m.a, engine=strict).tolist())
    out["polars_strict"] = outcome(lambda: strict(m.k)(pl.Series("x", [1.5])).to_list())
    out["wrapper"] = outcome(lambda: m.w(1.5))
    out["wrapper_mode"] = binding_of(m.w).mode
    print(json.dumps(out))
''')


def _run(tmp_path, mutation: str, control: bool) -> dict:
    (tmp_path / "kernels_634.py").write_text(KERNELS, encoding="utf-8")
    driver = DRIVER.replace("OLD\n", OLD_INVENTORY).replace("CONTROL", repr(control)).replace(
        "MUTATION", repr(MUTATIONS[mutation]))
    env = os.environ | dict(PYTHONPATH=os.pathsep.join([str(ROOT)] + sys.path))
    p = subprocess.run([sys.executable, "-c", driver, str(tmp_path)], capture_output=True, text=True, env=env,
                       timeout=600)
    assert p.returncode == 0, p.stderr[-3000:]
    return json.loads(p.stdout.strip().splitlines()[-1])


EXP = 4.4816890703380645  # the interpreter's exp(1.5): what the lowered kernel computes


@pytest.mark.parametrize("mutation", list(MUTATIONS))
def test_every_python_writable_inventory_input_leaves_the_kernel_refused(engine_env, allow_fallback, tmp_path,
                                                                        mutation):
    r = _run(tmp_path, mutation, control=False)
    for lane, name in (("pandas_strict", "math.exp"), ("polars_strict", "math.exp"), ("pandas_abs_strict", "abs")):
        assert r[lane][0] == "refuse", (lane, r)
        # the G-A1 proof names the binding; under an `_ast` mutation pythscribe's own kernel location (which reads
        # `ast` too, a loud refusal) may refuse first
        assert name in r[lane][2] or "no `def" in r[lane][2] or "not decorated in source" in r[lane][2], (lane, r)
    assert r["pandas_default"] == ["ok", [5.0]], r  # CPython's value: the program's binding
    assert r["wrapper"] == ["ok", 5.0], r  # the CPython body (the binding's first check demotes it)


@pytest.mark.parametrize("mutation", list(MUTATIONS))
def test_control_the_in_process_inventory_shrinks_under_each_mutation(engine_env, allow_fallback, tmp_path, mutation):
    """RED control: the pre-#634 reader is fooled by every row (its inventory of the witness kernel loses an
    obligation, or the reader breaks), so a regression to it is caught by the row above."""
    r = _run(tmp_path, mutation, control=True)
    clean = tuple(tuple(x) for x in r["old_clean"])
    assert clean == (("math",), ("exp",)), r
    mutated = r["old_mutated"]
    assert isinstance(mutated, str) or tuple(tuple(x) for x in mutated) != clean, (mutation, r)


@pytest.mark.parametrize("mutation", VALUE_CONTROL)
def test_control_the_in_process_inventory_admits_the_replaced_binding(engine_env, allow_fallback, tmp_path, mutation):
    """RED control at the value: with the in-process reader, each `_symtable` mutation (`USE = 0`
    among them) ADMITS the kernel, which computes the interpreter's exp (and abs) while CPython calls the program's
    bindings; the same rows above refuse."""
    r = _run(tmp_path, mutation, control=True)
    assert r["pandas_strict"] == ["ok", [EXP]], r
    assert r["pandas_abs_strict"] == ["ok", [2.0]], r


# ------------------------------------------------------------------------------------------- the section reader
def _module(tmp_path, src: str) -> bytes:
    pyths = release_pyths()
    ps = tmp_path / "k.ps"
    ps.write_text(src, encoding="utf-8", newline="\n")
    p = subprocess.run([str(pyths), "compile", str(ps), "--target", "wasm", "--engine", "k:float", "-o",
                        str(tmp_path / "k.js"), "--quiet"], capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    return (tmp_path / "k.wasm").read_bytes()


SRC = "import math\n\n\ndef k(x: float) -> float:\n    return math.exp(x) + abs(x)\n"


def test_section_the_module_carries_the_compilers_inventory(engine_env, tmp_path):
    from pythscribe import _binding_proof as bp

    data = _module(tmp_path, SRC)
    assert bp.module_inventory(data, SRC) == (("abs", "math"), ("exp",))
    query = subprocess.run([str(release_pyths()), "compile", str(tmp_path / "k.ps"), "--target", "wasm",
                            "--engine-bindings"], capture_output=True).stdout
    assert bp.custom_sections(data, bp.SECTION) == [query]  # the gate's query IS the module's section


def _refused(inv) -> bool:
    return inv[0][:1] == ("<inventory>",)


def test_section_a_module_without_or_with_two_sections_is_refused(engine_env, tmp_path):
    from pythscribe import _binding_proof as bp

    data = _module(tmp_path, SRC)
    sec = bp.custom_sections(data, bp.SECTION)[0]
    raw = bytes(data)
    at, span = 8, None
    while at < len(raw):  # the section's whole extent: id, LEB size, name, payload
        size, j = bp._leb(raw, at + 1, len(raw))
        if raw[at] == 0:
            n, k = bp._leb(raw, j, j + size)
            if raw[k:k + n] == bp.SECTION:
                span = (at, j + size)
        at = j + size
    start, end = span
    stripped = raw[:start] + raw[end:]
    assert bp.custom_sections(stripped, bp.SECTION) == []
    assert _refused(bp.module_inventory(stripped, SRC))
    doubled = raw + raw[start:end]
    assert len(bp.custom_sections(doubled, bp.SECTION)) == 2
    assert _refused(bp.module_inventory(doubled, SRC))
    assert not _refused(bp.parse_inventory(sec, SRC))


def test_section_the_inventory_is_bound_to_the_source(engine_env, tmp_path):
    from pythscribe import _binding_proof as bp

    data = _module(tmp_path, SRC)
    other = SRC.replace("abs(x)", "x")
    assert _refused(bp.module_inventory(data, other))
    assert _refused(bp.module_inventory(data, SRC + " "))


def test_control_section_source_unchecked_admits_another_sources_inventory(engine_env, tmp_path):
    """RED control: with the source comparison off (`inventory_source_unchecked`), a module compiled from other text
    lends its inventory (which lacks `abs`) to this source."""
    from pythscribe import _binding_proof as bp

    data = _module(tmp_path, SRC.replace("abs(x)", "x"))
    assert bp.module_inventory(data, SRC, "inventory_source_unchecked") == (("math",), ("exp",))


def _signed(rest: bytes, fmt: bytes = b"pyths.bindings v2") -> bytes:
    """A record in the compiler's v2 form: the format line, `digest <sha256 of every other byte>`, then `rest` (the
    digest computed here independently, with `hashlib`, so each malformed row below is refused for ITS defect, not
    for its digest)."""
    import hashlib

    return fmt + b"\ndigest " + hashlib.sha256(fmt + b"\n" + rest).hexdigest().encode() + b"\n" + rest


@pytest.mark.parametrize("bad", [
    _signed(b"nonascii 0\nsource 0\n", b"pyths.bindings v1"),  # another format
    b"pyths.bindings v2\nnonascii 0\nsource 0\n",  # no digest line
    b"pyths.bindings v2\ndigest " + b"0" * 64 + b"\nnonascii 0\nsource 0\n",  # a digest of other bytes
    b"pyths.bindings v2\ndigest " + b"A" * 64 + b"\nnonascii 0\nsource 0\n",  # not lowercase hex
    b"pyths.bindings v2\ndigest 00\nnonascii 0\nsource 0\n",  # a short digest
    _signed(b"nonascii 0\nglobal round\nglobal abs\nsource 0\n"),  # not canonical (order)
    _signed(b"nonascii 0\nglobal round\nglobal round\nsource 0\n"),  # a duplicate
    _signed(b"nonascii 0\nmath exp\nglobal math\nsource 0\n"),  # a global after an attribute
    _signed(b"nonascii 0\nglobal r d\nsource 0\n"),  # not an identifier
    _signed(b"nonascii 0\nglobal $rt:pyStr\nsource 0\n"),  # a runtime reference (never a Python name)
    _signed(b"nonascii 0\nsource 1\n"),  # the source length does not match
    _signed(b"nonascii 0\nsource 01\nx"),  # a non-canonical length
    _signed(b"nonascii 0\n"),  # truncated
    _signed(b"nonascii 1\nsource 0\n"),  # a non-ASCII identifier
    _signed(b"source 0\n"),  # no nonascii line
])
def test_section_a_malformed_record_is_refused(bad):
    from pythscribe import _binding_proof as bp

    assert _refused(bp.parse_inventory(bad, ""))


def test_section_a_non_ascii_identifier_is_refused_by_the_compilers_record(engine_env, tmp_path):
    from pythscribe import _binding_proof as bp

    src = "def k(x: float) -> float:\n    а = x\n    return а + 1.0\n"
    pyths = release_pyths()
    ps = tmp_path / "u.ps"
    ps.write_text(src, encoding="utf-8", newline="\n")
    payload = subprocess.run([str(pyths), "compile", str(ps), "--target", "wasm", "--engine-bindings"],
                             capture_output=True).stdout
    assert b"\nnonascii 1\n" in payload
    inv = bp.parse_inventory(payload, src)
    assert _refused(inv) and "outside ASCII" in inv[1][0], inv


def test_the_proof_module_reads_no_private_interpreter_module():
    """The proof module imports neither `_symtable` nor `_ast` (nor `symtable` / `ast`): its source says so, and a
    fresh interpreter that imports it has not loaded them on its behalf."""
    text = (ROOT / "pythscribe" / "_binding_proof.py").read_text(encoding="utf-8")
    import re

    assert not re.search(r"^\s*(import|from)\s+_?(symtable|ast)\b", text, re.M)
    code = ("import sys; import pythscribe._binding_proof as bp; "
            "print(sorted(m for m in ('_symtable', 'symtable') if m in sys.modules))")
    p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                       env=os.environ | dict(PYTHONPATH=str(ROOT)))
    assert p.stdout.strip() == "[]", p.stderr


# ------------------------------------------------------------------------------------- the reader's further rows
def test_section_a_module_of_another_binary_format_is_refused(engine_env, tmp_path):
    from pythscribe import _binding_proof as bp

    data = _module(tmp_path, SRC)
    assert not _refused(bp.module_inventory(data, SRC))
    assert _refused(bp.module_inventory(data[:4] + b"\x02" + data[5:], SRC))  # version 2
    assert _refused(bp.module_inventory(b"\0ASM" + data[4:], SRC))  # magic
    assert _refused(bp.module_inventory(bytearray(data), SRC))  # not an exact bytes object


def _payload(lines: str, source: str = "") -> bytes:
    return _signed(f"nonascii 0\n{lines}source {len(source.encode())}\n".encode() + source.encode())


def test_section_attributes_count_only_while_math_is_a_read():
    from pythscribe import _binding_proof as bp

    assert bp.parse_inventory(_payload("global abs\nmath exp\n"), "") == (("abs",), ())
    assert bp.parse_inventory(_payload("global abs\nglobal math\nmath exp\nmath pi\n"), "") == \
        (("abs", "math"), ("exp", "pi"))


def test_section_only_interpreter_names_are_obligations():
    from pythscribe import _binding_proof as bp

    assert bp.parse_inventory(_payload("global helper\nglobal round\nglobal zork\n"), "") == (("round",), ())
    assert bp.parse_inventory(_payload("global Array\nglobal ValueError\nglobal reduce\n"), "") == \
        (("Array", "ValueError", "reduce"), ())


def test_a_refused_inventory_is_a_refusal_naming_why():
    from pythscribe import _binding_proof as bp

    names, attrs = bp.refused("because")
    problem = bp.prove({}, {}, names, attrs)[3]
    assert problem is not None and "cannot be listed" in problem and "because" in problem


def test_the_compiler_answer_is_remembered_per_source(engine_env):
    from pythscribe import decorators as D

    a = "def k(x: float) -> float:\n    return abs(x)\n"
    b = "def k(x: float) -> float:\n    return round(x)\n"
    assert D.kernel_inventory(a) == (("abs",), ())
    assert D.kernel_inventory(b) == (("round",), ())
    assert D.kernel_inventory(a) == (("abs",), ())


PRECEDENCE = textwrap.dedent('''
    import math


    def abs(x):
        return 99.0


    def k(x: float) -> float:
        return math.fmod(x, 2.0) + abs(x)
''')


def test_a_shadow_is_refused_before_the_compilers_refusal(engine_env, tmp_path):
    """The gate decides before any module exists (the compiler's answer for the unit), so a kernel that both
    shadows a lowered name and holds an operation the compiler refuses (`math.fmod`) is refused for the shadow."""
    from conftest import import_module_from
    from pythscribe import wasm
    from pythscribe.decorators import WasmEngineRefusal

    (tmp_path / "prec634.py").write_text(PRECEDENCE, encoding="utf-8")
    m = import_module_from(tmp_path / "prec634.py")
    with pytest.raises(WasmEngineRefusal) as ei:
        pd.Series([1.5]).map(m.k, engine=wasm(fallback="raise"))
    assert "binding-check" in str(ei.value) and "abs" in str(ei.value), str(ei.value)


def test_a_module_whose_record_differs_from_the_gates_is_refused(compiler_fault, tmp_path):
    """The module that runs must carry the inventory the gate proved: under the compiler control that empties the
    module's record (the query still answers in full), the engine refuses to run it."""
    from conftest import import_module_from
    from pythscribe import wasm
    from pythscribe.decorators import WasmEngineRefusal

    compiler_fault("bindings_section_drops_globals")
    (tmp_path / "rec634.py").write_text("def k(x: float) -> float:\n    return abs(x) + 0.5\n", encoding="utf-8")
    m = import_module_from(tmp_path / "rec634.py")
    # sweep18b A23: since #640 (5e4af30e8) a module whose record the gate refuses is a binding-check REFUSAL like any
    # unproven binding (`engine.py::_bind_inventory`), no longer an internal error
    with pytest.raises(WasmEngineRefusal) as ei:
        pd.Series([1.5]).map(m.k, engine=wasm(fallback="raise"))
    assert "binding inventory" in str(ei.value) and "(binding-check)" in str(ei.value)
    assert getattr(ei.value, "reason", None) == "kernel-not-compilable", ei.value


def test_a_module_loaded_while_the_gate_had_no_inventory_is_gated_by_its_own_record(engine_env, tmp_path,
                                                                                   monkeypatch):
    """When the compiler gave the gate no answer before the module existed (`bindings_payload` -> None), the module's
    own record becomes the gate's inventory and the gate runs before the module is remembered or run."""
    from conftest import import_module_from
    from pythscribe import _binding_proof as bp
    from pythscribe import wasm
    from pythscribe.data import engine as E
    from pythscribe.decorators import WasmEngineRefusal

    src = "def abs(x):\n    return 99.0\n\n\ndef k(x: float) -> float:\n    return abs(x) + 0.5\n"
    (tmp_path / "late634.py").write_text(src, encoding="utf-8")
    m = import_module_from(tmp_path / "late634.py")
    monkeypatch.setattr(E, "bindings_payload", lambda source: None)
    monkeypatch.setattr(bp, "_PAYLOADS", {})
    monkeypatch.setattr(bp, "remember_payload", lambda source, payload: None)  # the compile's answer is lost too
    with pytest.raises(WasmEngineRefusal) as ei:
        pd.Series([1.5]).map(m.k, engine=wasm(fallback="raise"))
    assert "binding-check" in str(ei.value) and "abs" in str(ei.value), str(ei.value)


def test_an_artifact_without_the_record_is_rebuilt(engine_env, tmp_path):
    """An artifact whose module lacks the binding inventory (built before it existed) is not current: the explicit
    build and the JIT cache rebuild it instead of binding a module every lane would then refuse."""
    from pythscribe import _binding_proof as bp
    from pythscribe.build import artifact_is_current, build_kernel, resolve_wasm_opt

    src_file = tmp_path / "ab634.py"
    ksrc = "def k(x: float) -> float:\n    return abs(x) + 1.0\n"
    src_file.write_text(ksrc, encoding="utf-8")
    info = build_kernel(src_file, "k", ksrc, quiet=True)
    opt = resolve_wasm_opt()
    assert artifact_is_current(info, opt)
    data = info.wasm.read_bytes()
    at, span = 8, None
    while at < len(data):
        size, j = bp._leb(data, at + 1, len(data))
        if data[at] == 0:
            n, k = bp._leb(data, j, j + size)
            if data[k:k + n] == bp.SECTION:
                span = (at, j + size)
        at = j + size
    info.wasm.write_bytes(data[:span[0]] + data[span[1]:])
    assert not artifact_is_current(info, opt)


def test_section_the_reader_takes_exact_bytes_only(engine_env, tmp_path):
    from pythscribe import _binding_proof as bp

    data = _module(tmp_path, SRC)
    for other in (bytearray(data), memoryview(data)):
        with pytest.raises(ValueError):
            bp.custom_sections(other, bp.SECTION)


def test_the_memo_keeps_well_formed_answers_of_their_own_source_only(engine_env, monkeypatch):
    from pythscribe import _binding_proof as bp
    from pythscribe import decorators as D

    monkeypatch.setattr(bp, "_PAYLOADS", {})
    a = "def k(x: float) -> float:\n    return abs(x) + 2.0\n"
    assert D.kernel_inventory(a) == (("abs",), ())
    assert bp.known_payload(a) is not None  # the answer is remembered under its exact source
    bp.remember_payload("def j(): pass\n", b"pyths.bindings v2\nmalformed\n")
    assert bp.known_payload("def j(): pass\n") is None  # a record the reader refuses is never remembered


def test_without_a_compiler_the_inventory_is_refused(monkeypatch, tmp_path):
    from pythscribe import _binding_proof as bp
    from pythscribe import decorators as D

    monkeypatch.setattr(bp, "_PAYLOADS", {})
    monkeypatch.setenv("PYTHSCRIBE_PYTHS", str(tmp_path / "no-such-pyths"))
    inv = D.kernel_inventory("def k(x: float) -> float:\n    return abs(x) + 3.0\n")
    assert _refused(inv), inv
