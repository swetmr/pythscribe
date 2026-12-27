"""The binding authority of the WASM lanes (G-A1): a kernel runs only while every binding it lowers is PROVABLY the
interpreter's own implementation.

The compiler lowers some names by their spelling: a builtin (`round`, `float`, `ValueError`), `reduce`, the `math`
module and its functions and constants. CPython resolves those names at call time (`LOAD_GLOBAL`: the function's
globals, then its builtins namespace; `math.f`: an attribute read on the module), so a program can re-mean any of them.
This module decides, for the objects those lookups return NOW, whether each is the object the lowering implements.

Nothing here is a captured reference: a capture is a binding read at a time the program controls. Each object proves
itself by properties the interpreter's C structures fix and no Python code can set:

* a builtin function: its type is the C `builtin_function_or_method` type; its module (`m_self`) is a module object
  of the exact module type whose C definition (`PyModule_GetDef`) is named `builtins` (`math`, `_functools`); and the
  entry of that definition's method table with the function's name holds the function's C pointer
  (`PyCFunction_GetFunction`);
* a builtin type, singleton or exception class: it IS the object at the interpreter's exported C symbol;
* `math`: a module of the exact module type (re-read at every batch: `__class__` is assignable on modules) whose C
  definition is named `math`; a constant: a float of the C float type with the bits the lowering embeds.

Which names carry an obligation is read from C as well (the builtins definition's method table, the exported
symbols), never from the live builtins namespace, so deleting a builtin cannot remove its obligation.

The INVENTORY of what must be proven (which names a kernel reads as globals, and which `math` attributes it reads) is
decided by the compiler, not in this process: `pyths` runs CPython's symbol-table rules (`Python/symtable.c`) over the
module it parsed and records the result, with the exact source text it parsed, in every WASM module it writes (the
custom section `pyths.bindings`, `crates/pyths_codegen_wasm/src/bindings.rs`); a gate that decides before any module
exists asks the same pass (`pyths compile --target wasm --engine-bindings`). This module reads it back from the bytes
(`module_inventory`, `parse_inventory`) with exact-type C operations only (no `json`, no `_ast`, no `_symtable`):
the module must carry exactly one section of this format; the record's `digest` line must be the SHA-256 of all its
other bytes (recomputed with the C `sha256` of the `_sha2` / `_hashlib` definition, `sha256_hex`), so a record any
line of which was deleted, substituted or reordered after the compiler wrote it is refused; and its source must
equal the source the lane claims. Anything else is a refused inventory (`REFUSED`), which no binding can satisfy. A
consumer that no compile follows (the pickle gate) and that has neither a module nor a compiler answer refuses.

The digest's threat model is ACCIDENTAL: a stale cache or a stale digest after an edit, a partial or torn write
(a truncated record), a line lost, substituted, duplicated or reordered, rows recorded for another source, a module
of another compiler (another record format), honest mistakes -- each is refused. It is an unkeyed hash, not a
signature: a deliberate rewrite of a record that also recomputes the digest is NOT detected HERE; it is caught by the
one reader of module records (`data/engine.py::authenticated_module_inventory`), which requires the record to equal
the pinned compiler's inventory for the same source, evidence the module does not carry. A rewrite of the module's
code, or of this reader, is outside the contract.

The test-fault switch of the whole package (`TEST_BUILD`, which `runtime/status.py` uses) is the test-build
marker's presence, read once with the C `stat` of the `posix` / `nt` definition on a path cut from the import-time
`__file__`: nothing a program rebinds (`os.path`, `os.stat`, ...) can make a release install honour a fault.

This module's own code never resolves a name through the program's builtins namespace (which is what it checks): it
runs on a builtins dict built from C (every function of the builtins definition's method table, created afresh from
its C entry, and the exported type and exception objects), installed as this module's `__builtins__` before any
function is defined.

Trust root: the interpreter's C structures, reached through `ctypes` when this module is imported, and the `pyths`
compiler process with the module bytes pythscribe instantiates. A program that replaces `ctypes` or the import
machinery before importing pythscribe, replaces pythscribe's own code or assigns into its modules' state, loads a C
extension that forges a module definition, or deliberately rewrites a module's code (which decides what the kernel
computes whatever its inventory) is outside the contract. If the structures cannot be read, every kernel is refused (never
admitted).

CPython 3.14.7 code this follows: `Python/symtable.c` (the names a function reads as globals: ported by the compiler;
an f-string conversion or format spec reads no name, `Python/codegen.c:codegen_formatted_value`),
`Modules/posixmodule.c:os_stat_impl` (the marker), `Modules/sha2module.c` (the record's digest),
`Python/bytecodes.c`
`LOAD_GLOBAL` / `Objects/dictobject.c:_PyDict_LoadGlobal` (globals then `func_builtins`, exact dicts),
`Objects/funcobject.c:_PyFunction_FromConstructor` (`func_builtins`), `Objects/moduleobject.c:_Py_module_getattro_impl`
(a module attribute), `Python/bltinmodule.c:_PyBuiltin_Init` (`SETBUILTIN`), `Objects/exceptions.c` (`PyExc_*`),
`Objects/methodobject.c` (a builtin function's C fields).
"""
# NOTE: until `__builtins__` is replaced below, module-level code here must not name a builtin (no `object()`,
# `dict()`, `class` statement, ...): it would resolve through the program's namespace.
import ctypes as _ct
import sys as _sys

from ._exc_text import exc_str as _exc_str

# `Python/bltinmodule.c:_PyBuiltin_Init`, the SETBUILTIN calls (3.14.7): each builtin object that is not a function of
# the method table, with the interpreter's exported C symbol that holds it. (`None`, `True`, `False` are keywords and
# `__debug__` is folded by the compiler: no lookup happens.)
SETBUILTIN_SYMBOLS = {
    "Ellipsis": "_Py_EllipsisObject", "NotImplemented": "_Py_NotImplementedStruct",
    "bool": "PyBool_Type", "memoryview": "PyMemoryView_Type", "bytearray": "PyByteArray_Type",
    "bytes": "PyBytes_Type", "classmethod": "PyClassMethod_Type", "complex": "PyComplex_Type", "dict": "PyDict_Type",
    "enumerate": "PyEnum_Type", "filter": "PyFilter_Type", "float": "PyFloat_Type", "frozenset": "PyFrozenSet_Type",
    "property": "PyProperty_Type", "int": "PyLong_Type", "list": "PyList_Type", "map": "PyMap_Type",
    "object": "PyBaseObject_Type", "range": "PyRange_Type", "reversed": "PyReversed_Type", "set": "PySet_Type",
    "slice": "PySlice_Type", "staticmethod": "PyStaticMethod_Type", "str": "PyUnicode_Type", "super": "PySuper_Type",
    "tuple": "PyTuple_Type", "type": "PyType_Type", "zip": "PyZip_Type",
}
# the exception classes this module's own code names (`except` / `raise`)
_OWN_EXCEPTIONS = ("BaseException", "Exception", "AttributeError", "ValueError", "TypeError", "RuntimeError",
                   "SystemError", "KeyError", "OSError", "ImportError", "UnicodeDecodeError")

# The bits of each `math` constant the lowering embeds (`crates/pyths_codegen_wasm/src/emit.rs::MATH_CONSTANTS`:
# `f64::consts::PI` / `E` / `TAU`, `f64::INFINITY`) and of `math.nan` (`Py_NAN`, which no lowering embeds: the
# compiler refuses it). Bound to the emitter and to a clean interpreter by `test_engine_shadow_sweep.py`.
CONSTANT_BITS = {"pi": 0x400921FB54442D18, "e": 0x4005BF0A8B145769, "tau": 0x401921FB54442D18,
                 "inf": 0x7FF0000000000000, "nan": 0x7FF8000000000000}

# The C module definition names: `math`, the builtins, `reduce`'s (`Modules/_functoolsmodule.c`).
MATH_DEF, BUILTINS_DEF, FUNCTOOLS_DEF = b"math", b"builtins", b"_functools"

_PTR = _ct.sizeof(_ct.c_void_p)
_API = _ct.pythonapi
_BOOT = {"error": None}


def _static_object(symbol):
    """The object an exported C symbol IS (a static type object, `_Py_EllipsisObject`)."""
    return _ct.cast(_ct.addressof(_ct.c_char.in_dll(_API, symbol)), _ct.py_object).value


def _pointer_object(symbol):
    """The object an exported `PyObject *` symbol points to (`PyExc_ValueError`)."""
    return _ct.py_object.in_dll(_API, symbol).value


def _bootstrap():
    """The builtins dict this module runs on, built from C. (Runs before `__builtins__` is replaced: it names no
    builtin; `ctypes` is the trust root.)"""
    _API.PyModule_GetDef.argtypes = [_ct.py_object]
    _API.PyModule_GetDef.restype = _ct.c_void_p
    _API.PyCFunction_NewEx.argtypes = [_ct.c_void_p, _ct.py_object, _ct.py_object]
    _API.PyCFunction_NewEx.restype = _ct.py_object
    head = (0).__class__.__mro__[-1].__basicsize__  # `PyObject_HEAD`, read from a literal
    module_type = _static_object("PyModule_Type")
    bmod = _sys.modules.get("builtins")
    if bmod.__class__ is not module_type:  # (`__class__` of an exact module: the C type slot)
        return None, "the `builtins` module is not a module object"
    d = _API.PyModule_GetDef(bmod)
    if not d or _ct.c_char_p.from_address(d + head + 3 * _PTR).value != BUILTINS_DEF:
        return None, "the `builtins` module's C definition is not `builtins`"
    trusted = {"__name__": "builtins"}
    at = _ct.c_void_p.from_address(d + head + 6 * _PTR).value  # `m_methods`
    while at:
        name = _ct.c_char_p.from_address(at).value
        if not name:
            break
        trusted[name.decode("ascii")] = _API.PyCFunction_NewEx(at, bmod, None)  # a fresh function of that C entry
        at = at + 4 * _PTR  # `sizeof(PyMethodDef)`: name, meth, flags (padded), doc
    for name in SETBUILTIN_SYMBOLS:
        trusted[name] = _static_object(SETBUILTIN_SYMBOLS[name])
    for name in _OWN_EXCEPTIONS:
        trusted[name] = _pointer_object("PyExc_" + name)
    trusted["None"], trusted["True"], trusted["False"] = None, True, False
    return trusted, None


try:
    _TRUSTED, _BOOT["error"] = _bootstrap()
except BaseException as _e:  # noqa: BLE001 -- (a builtin name here is acceptable: this arm only refuses)
    _TRUSTED, _BOOT["error"] = None, f"{type(_e).__name__}: {_exc_str(_e)}"
if _TRUSTED is not None:
    __builtins__ = _TRUSTED  # every function below resolves its builtins HERE (`_PyEval_BuiltinsFromGlobals`)


def _init():
    """Module state, built by a function (module-level code would still resolve builtins through the program's)."""

    class _State:
        error = _BOOT["error"]

    st = _State()
    st.absent = object()
    if st.error is not None:
        st.cfunction_type = st.module_type = st.float_type = st.function_type = None
        st.bytes_type = st.str_type = None
        st.builtin_functions = frozenset()
        return st
    try:
        api = _API
        api.PyCFunction_GetFunction.argtypes = [_ct.py_object]
        api.PyCFunction_GetFunction.restype = _ct.c_void_p
        st.get_def, st.get_fn = api.PyModule_GetDef, api.PyCFunction_GetFunction
        st.cfunction_type = _static_object("PyCFunction_Type")
        st.module_type = _static_object("PyModule_Type")
        st.float_type = _static_object("PyFloat_Type")
        st.function_type = _static_object("PyFunction_Type")
        st.bytes_type = _static_object("PyBytes_Type")
        st.str_type = _static_object("PyUnicode_Type")
        head = (0).__class__.__mro__[-1].__basicsize__
        st.off_name, st.off_methods = head + 3 * _PTR, head + 6 * _PTR
        st.tables = {}
        st.builtin_functions = frozenset(n for n in _TRUSTED if _TRUSTED[n].__class__ is st.cfunction_type)
    except Exception as e:  # noqa: BLE001 -- nothing can be proven
        st.error = f"{type(e).__name__}: {_exc_str(e)}"
        st.builtin_functions = frozenset()
    return st


C = _init()
ABSENT = C.absent  # a name bound nowhere / an attribute missing from the module's dict
TYPE = (0).__class__.__class__  # the C `type`: the per-call readers outside this module use it


def static_object(symbol: str):
    return _static_object(symbol)


def pointer_object(symbol: str):
    """The object an exported `PyObject *` symbol points to, or ABSENT."""
    try:
        return _pointer_object(symbol)
    except (ValueError, AttributeError):
        return ABSENT


def definition(module) -> tuple:
    """(the C definition's `m_name`, its method table name -> C function pointer) of a module object; (None, {})
    for a module with no C definition (every module written in Python)."""
    d = C.get_def(module)
    if not d:
        return None, {}
    hit = C.tables.get(d)
    if hit is None:
        name = _ct.c_char_p.from_address(d + C.off_name).value
        table = {}
        at = _ct.c_void_p.from_address(d + C.off_methods).value
        while at:
            n = _ct.c_char_p.from_address(at).value
            if not n:
                break
            table[n.decode("ascii", "replace")] = _ct.c_void_p.from_address(at + _PTR).value
            at = at + 4 * _PTR
        hit = C.tables[d] = (name, table)
    return hit


def bits(v: float) -> int:
    return _ct.c_uint64.from_buffer(_ct.c_double(v)).value


def _c_function(modname: str, defnames: tuple, entry: str):
    """A fresh C function of the method-table entry `entry` of the module `modname`, whose C definition must be named
    one of `defnames` (`PyModule_GetDef`, then `PyCFunction_NewEx` of the table entry: the builtins bootstrap's
    technique): the C function itself, whatever the program bound to the module's attribute. None when the module
    cannot be imported or is not a module object of such a definition."""
    if C.error is not None:
        return None
    m = _sys.modules.get(modname)
    if m is None:
        try:
            m = __import__(modname)  # (this module's builtins: the C `__import__`; the import machinery is trust root)
        except ImportError:
            return None
    if type(m) is not C.module_type:
        return None
    d = C.get_def(m)
    if not d or _ct.c_char_p.from_address(d + C.off_name).value not in defnames:
        return None
    at = _ct.c_void_p.from_address(d + C.off_methods).value
    want = entry.encode("ascii")
    while at:
        n = _ct.c_char_p.from_address(at).value
        if not n:
            return None
        if n == want:
            return _API.PyCFunction_NewEx(at, m, None)
        at = at + 4 * _PTR
    return None


# The test-build marker (`runtime/status.py:TEST_BUILD_MARKER`, pinned equal by the tests): a release wheel never
# carries it. Its presence is THE fault switch of the whole package (`status._TEST_BUILD` is this value).
TEST_BUILD_MARKER = "_test_faults.marker"
_ORIGIN = __file__  # set by the import machinery before this module's code runs (trust root)


def _test_build() -> bool:
    """Is the marker a regular file next to this module? Read with the C `stat` of the `posix` / `nt` definition
    (`Modules/posixmodule.c:os_stat_impl`) and `S_ISREG`, on a path cut from the import-time `__file__` with exact
    `str` methods: no `os.path` function, no `os` attribute (a program can rebind those before importing pythscribe,
    which made a release install honour a fault). False when anything cannot be read (no fault switch)."""
    try:
        if type(_ORIGIN) is not C.str_type:
            return False
        posix = _c_function("posix", (b"posix",), "stat")
        nt = None if posix is not None else _c_function("nt", (b"nt",), "stat")
        stat = posix if posix is not None else nt
        if stat is None:
            return False
        cut = _ORIGIN.rfind("/")
        if nt is not None:
            cut = max(cut, _ORIGIN.rfind("\\"))
        if cut < 0:
            return False
        mode = tuple.__getitem__(stat(_ORIGIN[:cut + 1] + TEST_BUILD_MARKER), 0)
        return type(mode) is int and (mode & 0o170000) == 0o100000
    except BaseException:  # noqa: BLE001 -- (no file, no permission, no C function): no fault switch
        return False


TEST_BUILD = _test_build()


def _fault() -> str:
    """The active test fault, or "" -- "" without reading anything else in a release build (no marker)."""
    if not TEST_BUILD:
        return ""
    from .runtime import status as _status

    return _status._fault_env() or ""


def _sha256_function():
    """`sha256` from the C definition `_sha2` (HACL*), else `_hashlib`'s `openssl_sha256`; its hash object's type
    must be immutable (`Py_TPFLAGS_IMMUTABLETYPE`), so `hexdigest` is the C method. None when neither exists."""
    fn = _c_function("_sha2", (b"_sha2",), "sha256")
    if fn is None:
        fn = _c_function("_hashlib", (b"_hashlib",), "openssl_sha256")
    if fn is None:
        return None
    try:
        t = type(fn(b""))
        return fn if t.__flags__ & (1 << 8) else None
    except BaseException:  # noqa: BLE001
        return None


_SHA256 = [None, False]  # (the function, resolved?)


def sha256_hex(data) -> str | None:
    """The SHA-256 of `data` (exact bytes) in lowercase hex, through the authenticated C function; None when there
    is none (every record is then refused)."""
    if not _SHA256[1]:
        _SHA256[0], _SHA256[1] = _sha256_function(), True
    fn = _SHA256[0]
    if fn is None or type(data) is not C.bytes_type:
        return None
    return fn(data).hexdigest()


# ---------------------------------------------------------------------------------------------------- the inventory
def obligation(name: str, fault: str | None = None):
    """What `name` must be when the kernel reads it as a global: 'function' (a builtin function), 'object' (a builtin
    type, singleton or exception class), 'math', 'reduce', 'Array' (must stay unbound), or None (a name the
    interpreter does not provide: no lowering by spelling)."""
    if (_fault() if fault is None else fault) == f"lowered_name_dropped_{name}":  # V-A4-16 name-dropped (test-faults)
        return None
    if name in ("math", "reduce", "Array"):
        return name
    if C.error is not None:
        return "unknown"  # nothing can be read: every global name is an obligation that cannot be met
    if name in C.builtin_functions:
        return "function"
    if name in SETBUILTIN_SYMBOLS or (name[:1].isupper() and pointer_object("PyExc_" + name) is not ABSENT):
        return "object"
    return None


# The refused inventory: `(REFUSED, (why,))`. `prove` answers it with `why` (no binding can satisfy it); the name is
# not an identifier, so no kernel reads it.
REFUSED = "<inventory>"
SECTION = b"pyths.bindings"
FORMAT = b"pyths.bindings v2"


def refused(why: str) -> tuple:
    return (REFUSED,), (why,)


def _leb(data, i: int, end: int) -> tuple:
    """(an unsigned LEB128 u32 at `i`, the index after it); ValueError past `end` or over 5 bytes."""
    v, shift = 0, 0
    while True:
        if i >= end or shift > 28:
            raise ValueError("a malformed LEB128 size")
        b = data[i]
        i += 1
        v |= (b & 0x7F) << shift
        if b < 0x80:
            return v, i
        shift += 7


def custom_sections(data, name: bytes) -> list:
    """The payloads of every custom section called `name` in the WASM module `data` (exact `bytes`), in order.
    ValueError on a malformed container (`Binary format`: magic, version 1, then `id size payload` sections)."""
    if type(data) is not C.bytes_type:
        raise ValueError("the module is not a bytes object")
    end = len(data)
    if end < 8 or data[:8] != b"\0asm\x01\0\0\0":
        raise ValueError("not a WASM module (magic / version)")
    out = []
    i = 8
    while i < end:
        sid = data[i]
        size, j = _leb(data, i + 1, end)
        stop = j + size
        if stop > end:
            raise ValueError("a section overruns the module")
        if sid == 0:
            n, k = _leb(data, j, stop)
            if k + n > stop:
                raise ValueError("a custom section name overruns its section")
            if data[k:k + n] == name:
                out.append(data[k + n:stop])
        i = stop
    return out


def _ident(b) -> bool:
    """An ASCII identifier (`[A-Za-z_][A-Za-z0-9_]*`), byte-wise."""
    if not b:
        return False
    for i in range(len(b)):
        c = b[i]
        if not (c == 95 or 65 <= c <= 90 or 97 <= c <= 122 or (i and 48 <= c <= 57)):
            return False
    return True


def parse_inventory(payload, source, fault: str | None = None) -> tuple:
    """The inventory `(obligation names, math attributes)` of a `pyths.bindings` payload (exact `bytes`, the
    canonical form `crates/pyths_codegen_wasm/src/bindings.rs::payload` writes) that is the COMPILER's record (its
    `digest` line is the SHA-256 of every other byte of it, recomputed here with the authenticated C function, so a
    line deleted, substituted or reordered after the compiler wrote it is refused, with the same source or not) and
    whose recorded source is exactly `source` (an exact `str`); else a refused inventory naming why. The names are
    filtered by `obligation` (C tables); the attributes count only when `math` is a read."""
    if type(payload) is not C.bytes_type or type(source) is not C.str_type:
        return refused("the binding inventory is not a bytes record of a str source")
    fault = _fault() if fault is None else fault
    if fault == "inventory_source_unchecked":  # control: the recorded source is not compared
        source = None
    at = 0
    end = len(payload)
    lines = []
    body = -1  # where the record's lines after `digest` start (the digest covers the format line and these)
    while True:
        nl = payload.find(b"\n", at)
        if nl < 0:
            return refused("the binding inventory record is truncated")
        line = payload[at:nl]
        at = nl + 1
        if len(lines) == 1:
            body = at
        if line[:7] == b"source " and len(lines) >= 2:
            break
        lines.append(line)
    digits = line[7:]
    if not digits or not digits.isdigit() or (digits[:1] == b"0" and len(digits) > 1):
        return refused("the binding inventory record's source length is malformed")
    if int(digits) != end - at:
        return refused("the binding inventory record's source length does not match")
    if len(lines) < 3 or lines[0] != FORMAT:
        return refused(f"the binding inventory record is not `{FORMAT.decode('ascii')}` (a module written by another "
                       "compiler version; rebuild it)")
    want = lines[1][7:]
    if lines[1][:7] != b"digest " or len(want) != 64 or not _hex(want):
        return refused("the binding inventory record is malformed (digest)")
    got = sha256_hex(payload[:len(FORMAT) + 1] + payload[body:])
    if got is None:
        return refused("no C SHA-256 can be read in this interpreter (`_sha2` / `_hashlib`), so the binding inventory "
                       "record cannot be checked")
    if got.encode("ascii") != want and fault != "inventory_digest_unchecked":
        return refused("the binding inventory record is not the one the compiler wrote (its digest does not match its "
                       "lines and source)")
    if lines[2] == b"nonascii 1":
        return refused("the kernel spells an identifier outside ASCII, which CPython NFKC-normalizes and the "
                       "compiler's inventory does not, so its bindings cannot be inventoried")
    if lines[2] != b"nonascii 0":
        return refused("the binding inventory record is malformed (nonascii)")
    globals_, attrs = [], []
    for line in lines[3:]:
        if line[:7] == b"global " and not attrs:
            v, dest = line[7:], globals_
        elif line[:5] == b"math ":
            v, dest = line[5:], attrs
        else:
            return refused("the binding inventory record is malformed (an unknown line)")
        if not _ident(v) or (dest and dest[-1] >= v):
            return refused("the binding inventory record is malformed (a name not in canonical order)")
        dest.append(v)
    if source is not None and payload[at:] != source.encode("utf-8", "surrogatepass"):
        return refused("the binding inventory was recorded for another source than the kernel's (the module was not "
                       "compiled from this function's text)")
    names = tuple(n for n in (g.decode("ascii") for g in globals_) if obligation(n, fault) is not None)
    if "math" not in names:
        return names, ()
    return names, tuple(a.decode("ascii") for a in attrs)


def _hex(b) -> bool:
    """Lowercase hex digits only, byte-wise."""
    for i in range(len(b)):
        c = b[i]
        if not (48 <= c <= 57 or 97 <= c <= 102):
            return False
    return True


# The compiler's `pyths.bindings` payload per exact source text (the compiler is fixed for the life of the process):
# a lane that asks again reads it here, through this module's builtins, without re-running the query machinery.
_PAYLOADS: dict = {}


def known_payload(source):
    """The remembered compiler payload of `source` (an exact `str`), or None."""
    return _PAYLOADS.get(source) if type(source) is C.str_type else None


def remember_payload(source, payload) -> None:
    """Remember the compiler's payload of `source` when it is a well-formed record OF that source."""
    if type(source) is C.str_type and type(payload) is C.bytes_type \
            and parse_inventory(payload, source, "")[0][:1] != (REFUSED,):
        _PAYLOADS[source] = payload


def module_inventory(data, source, fault: str | None = None) -> tuple:
    """The inventory a compiled WASM module carries (`parse_inventory` of its ONE `pyths.bindings` section), else a
    refused inventory: no section (a module this compiler did not write, or one written before the section existed),
    two sections, or a malformed container."""
    fault = _fault() if fault is None else fault
    try:
        found = custom_sections(data, SECTION)
    except ValueError as e:
        return refused(f"the module's binding inventory cannot be read ({e})")
    if len(found) != 1:
        return refused("the module carries no binding inventory (`pyths.bindings`), so the bindings its kernel "
                       "lowers cannot be listed; rebuild it with this compiler" if not found else
                       "the module carries more than one binding inventory (`pyths.bindings`)")
    return parse_inventory(found[0], source, fault)


# ----------------------------------------------------------------------------------------------------- the proofs
def _function_problem(v, defname: bytes, name: str, fault: str | None = None):
    """None when `v` is the C function `name` of the C module definition `defname`, else why not. (Its module object
    need not be the one the kernel names: every module object of that definition runs the same C function.)"""
    if type(v) is not C.cfunction_type:
        return f"a `{type(v).__name__}`, not a builtin C function"
    if (_fault() if fault is None else fault) == "proof_def_unchecked":  # the control: any builtin C function passes
        return None
    m = v.__self__  # `meth_get__self__`: the C field `m_self` (no setter)
    if type(m) is not C.module_type:
        return "a builtin method of a non-module object"
    got, table = definition(m)
    if got != defname:
        return f"a C function of the module definition `{(got or b'?').decode('ascii', 'replace')}`"
    entry = table.get(name)
    if entry is None or entry != C.get_fn(v):
        return f"the C function `{v.__name__}`, not `{name}`"
    return None


def _module_problem(m, fault: str | None = None):
    fault = _fault() if fault is None else fault
    if type(m) is not C.module_type and fault != "proof_module_type_unchecked":
        return (f"an object of type `{type(m).__name__}`, not the module type (an attribute read on it can run other "
                "code than the module's dict lookup)")
    try:
        got = definition(m)[0]
    except Exception:  # noqa: BLE001 -- not a module object at all
        got = None
    if got != MATH_DEF and fault != "proof_def_unchecked":
        what = "no C module definition" if got is None else f"the C module definition `{got.decode('ascii', 'replace')}`"
        return f"not the interpreter's `math` module ({what})"
    return None


def _live_problem(label: str, v):
    """The test-faults control `proof_live_reference`: a comparison with the LIVE namespaces."""
    import builtins
    import math

    if label.startswith("math."):
        return None if v is getattr(math, label[5:], ABSENT) else "not the live math attribute"
    if label == "math":
        return None if v is math else "not the live math module"
    return None if v is getattr(builtins, label, ABSENT) else "not the live builtin"


def _object_problem(name: str, v):
    sym = SETBUILTIN_SYMBOLS.get(name)
    want = static_object(sym) if sym else pointer_object("PyExc_" + name)
    return None if v is want and want is not ABSENT else f"a `{type(v).__name__}` that is not the interpreter's own `{name}`"


def _where(name: str, g: dict) -> str:
    return (f"the module rebinds `{name}`" if name in g
            else f"the function's builtins namespace (`__builtins__`) binds `{name}` to another object")


def prove_function(fn, names: tuple, attrs: tuple) -> tuple:
    """`prove` on a Python function's OWN namespaces (its `__globals__` and `__builtins__`, read here, through this
    module's builtins): `(globals, builtins, name entries, module entries, attribute entries, problem)`."""
    if C.error is not None:
        return ({}, {}) + prove({}, {}, names, attrs)
    if type(fn) is not C.function_type:
        return {}, {}, (), (), (), f"`{fn!r}` is not a Python function, so its bindings cannot be read"
    g, b = fn.__globals__, fn.__builtins__
    return (g, b) + prove(g, b, names, attrs)


def prove(g, b, names: tuple, attrs: tuple) -> tuple:
    """Read the bindings the kernel lowers ONCE and prove them: `(name entries, module entries, attribute entries,
    problem)`. The entries are what the per-call readers re-read and compare by identity (`stale`); the problem is
    computed from exactly those objects (None: every binding is the interpreter's own)."""
    if C.error is not None:
        return (), (), (), (f"the interpreter's builtins and math definitions cannot be read ({C.error}), so no "
                            "binding the WASM kernel lowers can be proven")
    if type(g) is not dict or type(b) is not dict:
        which = "globals" if type(g) is not dict else "builtins namespace (`__builtins__`)"
        bad = g if type(g) is not dict else b
        return (), (), (), (f"the function's {which} is a `{type(bad).__name__}`, not a dict (CPython's name lookup "
                            "then runs its methods), so the bindings the WASM kernel lowers cannot be proven")
    if names[:1] == (REFUSED,):
        return (), (), (), (f"the bindings the WASM kernel lowers cannot be listed: {attrs[0] if attrs else '?'}")
    fault = _fault()  # read ONCE per proof
    live = fault == "proof_live_reference"
    entries = []
    for n in names:
        v = g.get(n, ABSENT)
        if v is ABSENT:
            v = b.get(n, ABSENT)
        entries.append((n, v))
    mods: list = []
    aentries: list = []
    problem = None
    for n, v in entries:
        kind = obligation(n, fault)
        if kind == "Array":
            if v is not ABSENT:
                problem = problem or ("the module binds `Array` (the WASM kernel reads `Array[...]` as a typed-buffer "
                                      "parameter contract; keep `Array` unbound with `from __future__ import "
                                      "annotations`)")
            continue
        if v is ABSENT:
            if fault != "proof_absent_admitted" and not live:
                problem = problem or (f"`{n}` is bound neither by the module nor by the function's builtins namespace "
                                      "(CPython raises NameError; the WASM kernel would compute)"
                                      if n != "math" else "the module does not bind `math` to the math module")
            continue
        if live:
            why = _live_problem(n, v)
        elif kind == "function":
            why = _function_problem(v, BUILTINS_DEF, n, fault)
        elif kind == "reduce":
            why = _function_problem(v, FUNCTOOLS_DEF, "reduce", fault)
        elif kind == "math":
            why = _module_problem(v, fault)
        else:
            why = _object_problem(n, v)
        if n == "math" and fault != "proof_module_type_unchecked":
            mods.append((v, type(v)))  # re-read per call: a module's `__class__` is assignable, both ways
        if n == "math" and why is None:
            d = v.__dict__  # the exact module type's `__dict__` member (`md_dict`, no setter)
            for a in attrs:
                av = d.get(a, ABSENT)
                aentries.append((d, a, av))
                problem = problem or _attr_problem(v, a, av, live, fault)
            continue
        if why is not None:
            problem = problem or (f"{_where(n, g)} ({why})" if n != "math"
                                  else f"the module's `math` is {why}" if n in g
                                  else f"the builtins namespace's `math` is {why}")
    return tuple(entries), tuple(mods), tuple(aentries), problem


def _attr_problem(m, a: str, v, live: bool, fault: str):
    label = f"math.{a}"
    if v is ABSENT:
        if fault == "proof_absent_admitted" or live:
            return None
        return (f"`{label}` is missing from the math module (CPython raises AttributeError, or calls the module's "
                "`__getattr__`), which the WASM kernel does not")
    if live:
        why = _live_problem(label, v)
    elif a in CONSTANT_BITS:
        if type(v) is not C.float_type:
            why = f"a `{type(v).__name__}`, not a float"
        elif fault != "proof_constant_shape_only" and bits(v) != CONSTANT_BITS[a]:
            why = f"the value {v!r}, not the one the WASM kernel embeds"
        else:
            why = None
    else:
        why = _function_problem(v, MATH_DEF, a, fault)
    if why is None:
        return None
    return f"`{label}` is not the math module's own `{a}` ({why}), which is what the WASM kernel lowers"


def stale(snap: tuple) -> bool:
    """Has any object the last proof read changed? (`snap`: `prove_function`'s tuple.) THE per-call reader; the
    `@wasm` wrapper inlines the same loops (no extra frame on its fast path), with `TYPE` for `type`."""
    g, b = snap[0], snap[1]
    for n, v in snap[2]:
        r = g.get(n, ABSENT)
        if r is ABSENT:
            r = b.get(n, ABSENT)
        if r is not v:
            return True
    for m, t in snap[3]:
        if type(m) is not t:
            return True
    for d, a, v in snap[4]:
        if d.get(a, ABSENT) is not v:
            return True
    return False
