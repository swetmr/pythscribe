"""pythscribe.gradio -- the Svelte adapter (plan §3/§4a): run a `@wasm` kernel's compiled
bundle in the user's browser tab inside a Gradio custom component, return the value to the
script, and fall back to Python when there is no usable artifact.

    from pythscribe.gradio import WasmFunction, dispatch, result_of

    comp = WasmFunction(label="rms_gain (@wasm)")
    btn.click(lambda xs, t: dispatch(rms_gain, parse(xs), t), [xs, t], [comp, out])
    comp.change(lambda payload: fmt(result_of(rms_gain, payload)), [comp], [out])

ONE authority decides which path runs (`dispatch`): artifact resolved at import -> the
payload carries `bundle` and `result: None` and the browser computes; otherwise the Python
wrapper runs here and the payload already carries `result` with `path: "python-fallback"`.
`result_of` is the single place a result is read back.

Trust boundary (review R1/B2, SF2, SF6): everything that comes back from the component is
CLIENT data. The server keeps, per dispatch nonce, the arguments it dispatched and the
Python-call counter at dispatch time; `result_of` uses only those (never the client's copy)
for the fallback re-run and for the `python_calls` path marker. The float itself is carried
as its IEEE-754 bit pattern (`bits`, 16 hex chars) and reconstructed here, so -0.0, inf and
nan survive the JSON hop instead of silently becoming 0 / null. The ARGUMENTS cross through the SAME
typed codec (`_encode_args`, E1 r3): the payload never carries a raw Python value.
"""
from __future__ import annotations

import collections
import itertools
import math
import re
import struct
import threading
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

from .._exc_text import exc_str as _exc_str
from ..decorators import WasmBinding, binding_of

__all__ = ["WasmFunction", "FlowGraph", "client_callback", "CallbackSpec", "bundle_url", "dispatch", "result_of",
           "deadline_result", "describe", "float_from_bits",
           "dispatch_image", "image_result_of", "wasm_url", "client_side", "ClientSide", "Arg"]

_nonce = itertools.count(1)
_registered: set[Path] = set()
_reg_lock = threading.Lock()

# nonce -> (function name, python_calls at dispatch, dispatched args); bounded so a
# long-running app cannot grow it. `_completed` records nonces whose result reached the server.
_DISPATCH_HISTORY = 1024
_dispatched: "collections.OrderedDict[int, tuple[str, int, tuple[Any, ...], int]]" = collections.OrderedDict()
_completed: set[int] = set()
_dispatch_lock = threading.Lock()

def __getattr__(name: str) -> Any:
    """LAZY framework import (M1.5 packaging): `import pythscribe.gradio` and the pure helpers
    (dispatch / result_of / describe ...) need no Gradio at all; only touching `WasmFunction`
    imports the vendored custom component -- and therefore Gradio -- with a helpful error
    when the framework is absent. The component ships INSIDE the pythscribe wheel
    (`gradio_wasmfunction`, vendored from pythscribe/gradio/wasm_function/backend)."""
    if name == "WasmFunction":
        try:
            from gradio_wasmfunction import WasmFunction
        except ImportError as e:
            raise ImportError(
                "pythscribe.gradio.WasmFunction needs Gradio: `pip install gradio` (or `pip install pythscribe[gradio]`); "
                f"underlying error: {e}"
            ) from e
        globals()["WasmFunction"] = WasmFunction
        return WasmFunction
    if name in ("FlowGraph", "CallbackGrid"):
        # the callback-path Component subclasses live in the SAME vendored package as WasmFunction
        # (B1-residual: Gradio serves a custom component's frontend from the module that DEFINES the
        # class, so they must resolve under gradio_wasmfunction/).
        try:
            import gradio_wasmfunction as _gwf
            comp = getattr(_gwf, name)
        except (ImportError, AttributeError) as e:
            raise ImportError(
                f"pythscribe.gradio.{name} needs Gradio: `pip install gradio` (or `pip install pythscribe[gradio]`); "
                f"underlying error: {e}"
            ) from e
        globals()[name] = comp
        return comp
    if name in ("client_callback", "CallbackSpec"):
        # the pythscribe-side callback builder (needs no Gradio; may import pythscribe)
        from .callback import CallbackSpec, client_callback
        globals()["client_callback"] = client_callback
        globals()["CallbackSpec"] = CallbackSpec
        return {"client_callback": client_callback, "CallbackSpec": CallbackSpec}[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


_HEX16 = re.compile(r"[0-9a-fA-F]{16}")


def float_from_bits(bits: Any) -> float | None:
    """Reconstruct a float from its little-endian IEEE-754 hex (16 chars); None if malformed."""
    if not isinstance(bits, str) or not _HEX16.fullmatch(bits):
        return None  # (bytes.fromhex skips whitespace -> struct.error; the regex is the authority, R2/S1)
    try:
        return struct.unpack("<d", bytes.fromhex(bits))[0]
    except (ValueError, struct.error):
        return None


def _static_file_url(path: Path) -> str:
    """Register the artifact directory as a Gradio static path and return the URL Gradio's
    file route serves it under. Relative module imports (`./pyths-runtime/index.js`,
    `new URL('./x.wasm', import.meta.url)`) resolve against this URL, so the WHOLE artifact
    directory must be servable, not just the entry. The path is percent-encoded so `#`,
    `?`, `%` or spaces in a checkout path cannot break the relative resolution (R1/SF5).

    SCOPE NOTE (#506): this NON-callback bundle path serves the WHOLE artifact dir BY NECESSITY
    (a bundle's relative ES-module imports need its siblings) -- pre-existing, OUT OF SCOPE, left
    unchanged. The CALLBACK path fetches only the single `.wasm` and so registers just that FILE:
    see `gradio_wasmfunction.wasmfunction._served_wasm_url`."""
    import gradio as gr

    adir = path.parent.resolve()
    with _reg_lock:
        if adir not in _registered:
            gr.set_static_paths([adir])
            _registered.add(adir)
    return "/gradio_api/file=" + quote(path.resolve().as_posix(), safe="/:")


def bundle_url(fn: Callable[..., Any]) -> str | None:
    b = binding_of(fn)
    art = b.lowered_artifact()  # G-A1: the ONE gate of a lane that runs the lowered bytes (None -> the Python fallback)
    if art is None:
        return None
    # B2 (user decision 2026-10-09): the browser is a JS HOST -- it imports the GLUE's public entry
    # (the host-float rule), never the compiled module (whose export is the exact Python version).
    return _static_file_url(art.host_entry)


def _next_nonce() -> int:
    return next(_nonce)


def _remember(nonce: int, name: str, calls_before: int, args: tuple[Any, ...], server_before: int = 0) -> None:
    with _dispatch_lock:
        _dispatched[nonce] = (name, calls_before, args, server_before)
        while len(_dispatched) > _DISPATCH_HISTORY:
            old, _ = _dispatched.popitem(last=False)
            _completed.discard(old)


def _recall(nonce: Any, name: str) -> tuple[int, tuple[Any, ...], int] | None:
    """The (calls_before, args, server_before) dispatched under `nonce` FOR THIS FUNCTION;
    None otherwise (a nonce dispatched for another kernel must never be answered with this
    one -- R2/S4). ONE snapshot under the lock: both path markers (`python_calls`,
    `server_calls`) derive from the same entry, so an eviction between two lookups can never
    turn `server_calls` into a lifetime total (opus m1.5 r1/S3)."""
    if not isinstance(nonce, int) or isinstance(nonce, bool):
        return None
    with _dispatch_lock:
        entry = _dispatched.get(nonce)
    if entry is None or entry[0] != name:
        return None
    return entry[1], entry[2], entry[3]


def _mark_completed(nonce: Any) -> None:
    if isinstance(nonce, int) and not isinstance(nonce, bool):
        with _dispatch_lock:
            _completed.add(nonce)


def is_completed(nonce: Any) -> bool:
    with _dispatch_lock:
        return nonce in _completed


_JS_SAFE_INT = 2**53 - 1


def _check_crossable(value: Any, where: str = "args") -> None:
    """M0's crossable ARGUMENT grammar: finite floats, ints within JS Number precision,
    bools, str, None, and lists of those. Anything JSON cannot carry exactly (inf/nan, a
    2**53+ int, arbitrary objects) is refused HERE with a clear error rather than being
    mangled on the wire (plan §7: watch the BigInt/Number drift at the FFI surface).
    E1 r3: the `client_side` const grammar (a const is embedded as a JSON literal in the page and that path
    has no fallback); `dispatch` checks only the TYPES (`_check_arg_types`): its typed argument wire carries
    any float / int exactly and routes what the tab cannot take to the Python fallback."""
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{where}: non-finite float {value!r} cannot cross the JSON return path")
        return
    if isinstance(value, int):
        if abs(value) > _JS_SAFE_INT:
            raise ValueError(f"{where}: int {value!r} exceeds JS Number precision (|v| > 2**53-1)")
        return
    if isinstance(value, (list, tuple)):
        for i, v in enumerate(value):
            _check_crossable(v, f"{where}[{i}]")
        return
    raise TypeError(f"{where}: {type(value).__name__} is not a crossable argument type")


def _check_arg_types(value: Any, where: str = "args") -> None:
    """`dispatch`'s ARGUMENT grammar (E1 r3 / B2): floats, ints, bools, str, None, and lists/tuples of those; an
    arbitrary object is refused HERE (TypeError). Every float and int is carried EXACTLY by the typed argument
    wire (`_encode_args`), so a non-finite float or an int past 2**53 is not refused: `_tab_args` keeps it out of
    the tab and the Python fallback computes CPython's value."""
    if isinstance(value, (bool, float, int, str)) or value is None:
        return
    if isinstance(value, (list, tuple)):
        for i, v in enumerate(value):
            _check_arg_types(v, f"{where}[{i}]")
        return
    raise TypeError(f"{where}: {type(value).__name__} is not a crossable argument type")


# E1 (owner 2026-11-03; widens #495's float-only M0): the crossed RETURN types both adapters admit. The ONE
# authority is `_require_crossable_return`; the ONE value codec is `_encode_return` / `_decode_return` here and
# `encodeReturn` in the FFI shim (list_buffer.mjs, byte-identical in all three copies). Every path -- the
# Gradio component's glue call, the in-tab scalar client, the Streamlit component and the Python fallback --
# produces the SAME typed wire, and the server rebuilds the value from it for the DECLARED type only:
#   float          -> 16 hex chars, the IEEE-754 bits (-0.0 / inf / nan exact)
#   int            -> a signed HEX string, `0x1f` / `-0x1f` / `0x0` (E1 r3 / B2: exact at ANY size; a power-of-two
#                     base is outside `sys.int_max_str_digits`, so 10**5000 crosses where a decimal string is refused;
#                     the `0x` prefix makes a stale decimal wire malformed, never misread as hex)
#   bool           -> JSON true / false (never 0 / 1)
#   str            -> a JSON string when the str is well-formed (no surrogate code point); otherwise a JSON
#                     array of its code points (E1 r2 / B2: a lone surrogate is not valid UTF-8, which
#                     Gradio's orjson refuses; the array form is valid UTF-8 and decodes exactly)
#   None           -> JSON null
#   X | None       -> null, or the wire of X                    (X in int, float, bool, str)
#   list[X]        -> a JSON array of X's wire                  (X in int, float, bool)
# The ARGUMENTS use the same codec, keyed by the DECLARED parameter type (`_encode_args`, E1 r3): the payload's
# `args` are wires, the frontends decode them with the shim's `decodeArgs`. An argument that is not exactly its
# parameter's type (or that the tab cannot take exactly) is never sent to the tab: the Python fallback runs.
_SCALAR_RETURNS = ("float", "int", "bool", "str")
CROSSED_RETURN_TYPES = (
    "float", "int", "bool", "str", "None", "str | None", "int | None", "float | None", "bool | None",
    "list[int]", "list[float]", "list[bool]",
)
_SURROGATE = re.compile("[\ud800-\udfff]")


def _str_wire(s: str) -> str | list[int]:
    """The `str` wire (E1 r2 / B2; twin of `list_buffer.mjs::strWire`): the str itself when it is
    well-formed, else the list of its code points -- CANONICAL, so every str has exactly one wire."""
    return [ord(c) for c in s] if _SURROGATE.search(s) else s


def _str_from_wire(w: Any) -> str:
    """Inverse of `_str_wire`; ValueError on a malformed or non-canonical wire (a plain-string wire holding
    a surrogate, or a code-point wire holding none)."""
    if isinstance(w, str):
        if _SURROGATE.search(w):
            raise ValueError("str wire holds a surrogate code point (not the canonical form)")
        return w
    if not isinstance(w, list):
        raise ValueError("str wire is neither a string nor a code-point array")
    for c in w:
        if type(c) is not int or not 0 <= c <= 0x10FFFF:
            raise ValueError("str wire code point is not an int in [0, 0x10FFFF]")
    s = "".join(map(chr, w))
    if not _SURROGATE.search(s):
        raise ValueError("str code-point wire holds no surrogate (not the canonical form)")
    return s
_INT_WIRE = re.compile(r"0x(?:0|[1-9a-f][0-9a-f]*)|-0x[1-9a-f][0-9a-f]*")  # canonical: lower case, no `-0x0`


def _require_crossable_return(b: WasmBinding) -> tuple[list[str], str]:
    """ONE authority for the crossed-return contract shared by BOTH the Gradio and the Streamlit
    `dispatch` (issue #495, widened by E1). Read the kernel's signature (refusing a parameter outside
    the list-buffer FFI grammar) and refuse a return type outside `CROSSED_RETURN_TYPES`.

    Refusing HERE, before the browser-vs-fallback branch, keeps the contract path-INDEPENDENT (#495):
    a return the adapters cannot carry exactly is refused on BOTH paths, never decoded as a float /
    nan on one path while the other raises. Both adapters and `client_side` call this, so the rule
    lives in ONE place.

    NOT used by the image/Array path (`dispatch_image`) or the callback path (`client_callback`),
    which cross under their own declared contracts. Returns (param_types, return_type) for the payload."""
    from ..ffi import FfiError, signature_of

    try:
        return signature_of(b, returns=CROSSED_RETURN_TYPES)  # params: the shim's grammar; returns: E1's
    except FfiError as e:
        if "return type" not in str(e):
            raise  # a parameter / positional-only refusal keeps its own FFI message
        raise TypeError(
            f"`{b.name}`: a @wasm kernel crossed by the Gradio/Streamlit adapters must return one of "
            f"{', '.join(CROSSED_RETURN_TYPES)}; got return type {b.return_type!r}"
        ) from None


# back-compat name (#495): the authority is the same object
_require_scalar_float_return = _require_crossable_return


def _inner_type(ret: str) -> tuple[str, str]:
    """('list'|'optional'|'scalar'|'none', element-or-scalar type)."""
    if ret.startswith("list[") and ret.endswith("]"):
        return "list", ret[5:-1]
    if ret.endswith(" | None"):
        return "optional", ret[: -len(" | None")]
    if ret == "None":
        return "none", "None"
    return "scalar", ret


def _encode_scalar(t: str, v: Any, where: str) -> Any:
    if t == "float":
        if type(v) is not float:
            raise TypeError(f"{where}: expected float, got {type(v).__name__}")
        from ..build.runner import float_bits

        return float_bits(v)
    if t == "int":
        if type(v) is not int:  # exact: `True` is not an int return, `3.0` is not an int return
            raise TypeError(f"{where}: expected int, got {type(v).__name__}")
        return hex(v)  # B2: no digit limit for a power-of-two base (10**5000 included)
    if t == "bool":
        if type(v) is not bool:
            raise TypeError(f"{where}: expected bool, got {type(v).__name__}")
        return v
    if t == "str":
        if type(v) is not str:
            raise TypeError(f"{where}: expected str, got {type(v).__name__}")
        return _str_wire(v)
    raise TypeError(f"{where}: no crossed encoding for {t!r}")  # unreachable past the authority


def _encode_return(ret: str, value: Any) -> Any:
    """The Python twin of `list_buffer.mjs::encodeReturn`: the wire of a value the Python body
    returned, for the DECLARED return `ret`. A value that is not EXACTLY the declared type is
    refused (TypeError), never converted: the adapters cross the declared type only."""
    kind, t = _inner_type(ret)
    if kind == "none":
        if value is not None:
            raise TypeError(f"expected None, got {type(value).__name__}")
        return None
    if kind == "optional":
        return None if value is None else _encode_scalar(t, value, "value")
    if kind == "list":
        if type(value) is not list:
            raise TypeError(f"expected {ret}, got {type(value).__name__}")
        return [_encode_scalar(t, v, f"element [{i}]") for i, v in enumerate(value)]
    return _encode_scalar(t, value, "value")


def _decode_scalar(t: str, w: Any) -> Any:
    if t == "float":
        v = float_from_bits(w)
        if v is None:
            raise ValueError("float wire is not 16 hex chars")
        return v
    if t == "int":
        if not isinstance(w, str) or not _INT_WIRE.fullmatch(w):
            raise ValueError("int wire is not a canonical signed hex string (0x...)")
        return int(w, 16)
    if t == "bool":
        if w is not True and w is not False:
            raise ValueError("bool wire is not true/false")
        return w
    if t == "str":
        return _str_from_wire(w)
    raise ValueError(f"no crossed decoding for {t!r}")


def _decode_return(ret: str, wire: Any) -> Any:
    """Rebuild the value from its wire for the DECLARED return `ret` (server-side truth, never the
    client's claim of the type). Raises ValueError on a malformed wire (the caller then runs the
    Python fallback on the dispatched arguments)."""
    kind, t = _inner_type(ret)
    if kind == "none":
        if wire is not None:
            raise ValueError("None wire is not null")
        return None
    if kind == "optional":
        return None if wire is None else _decode_scalar(t, wire)
    if kind == "list":
        if not isinstance(wire, list):
            raise ValueError("list wire is not an array")
        return [_decode_scalar(t, w) for w in wire]
    return _decode_scalar(t, wire)


# E1 r3 (SHOULD-FIX + B2): the ARGUMENT wire. The tab receives an argument only as the typed wire of its
# DECLARED parameter type, through the same `_encode_scalar` the returns use (one codec, both directions); the
# frontends rebuild the JS value with the shim's `decodeArgs`. `_tab_args` is the ONE routing authority: it
# returns the wires, or the reason the call cannot run in the tab exactly, in which case `dispatch` runs the
# Python fallback on the server (the value CPython computes; never a refusal, never a coerced argument).
_TAB_SCALAR_PARAMS = ("int", "float", "bool", "str")
_TAB_LIST_PARAMS = {"list[int]": "int", "list[float]": "float"}


def _tab_arg(t: str, v: Any, where: str) -> Any:
    """The wire of one argument for a scalar parameter type `t`; `_NotInTab` when the tab cannot take it exactly."""
    # EXACT type only (E1 r3 sweep): an int passed for a `float` parameter is NOT converted -- CPython's body sees
    # the int (`k(x: float) -> float: return x` returns `3`, not `3.0`), the tab would see 3.0; so it runs the
    # Python fallback, like a bool for an int (main converted it silently: a pre-existing silent type change)
    if t == "float" and type(v) is float and not math.isfinite(v):
        raise _NotInTab(f"{where}: a non-finite float runs the Python fallback (the tab computes finite floats only)")
    if t == "int" and type(v) is int and abs(v) > _JS_SAFE_INT:
        raise _NotInTab(f"{where}: an int past 2**53-1 runs the Python fallback (the tab takes JS safe integers)")
    try:
        return _encode_scalar(t, v, where)
    except TypeError as e:
        raise _NotInTab(f"{where}: not exactly the declared `{t}` ({e}); the Python fallback runs it as CPython does") from None


class _NotInTab(Exception):
    pass


def _encode_args(params: list[str], args: tuple[Any, ...] | list[Any]) -> list[Any]:
    """The argument wires for the declared `params` (raises `_NotInTab` with the reason)."""
    if len(params) != len(args):
        raise _NotInTab(f"the kernel takes {len(params)} argument(s), got {len(args)}; the Python fallback reports it")
    out = []
    for i, (t, v) in enumerate(zip(params, args)):
        where = f"argument {i} ({t})"
        if t in _TAB_SCALAR_PARAMS:
            out.append(_tab_arg(t, v, where))
        elif t in _TAB_LIST_PARAMS:
            if type(v) is not list:
                raise _NotInTab(f"{where}: a {type(v).__name__} is not exactly a list; the Python fallback runs it")
            out.append([_tab_arg(_TAB_LIST_PARAMS[t], x, f"{where}[{k}]") for k, x in enumerate(v)])
        else:
            raise _NotInTab(f"{where}: no tab wire for this parameter type; the Python fallback runs it")
    return out


def _tab_args(params: list[str], args: tuple[Any, ...]) -> tuple[list[Any] | None, str | None]:
    """(the argument wires, None), or (None, the reason the call runs the Python fallback instead)."""
    try:
        return _encode_args(params, args), None
    except _NotInTab as e:
        return None, str(e)


def _json_value(v: Any) -> Any:
    """The CONVENIENCE `value` field of a payload the CLIENT receives (display only; never read back,
    never handed to the app -- `_settle` decodes the wire): JSON-exact or None. A non-finite float or
    an int a JS Number cannot hold becomes None, a lone surrogate U+FFFD (valid UTF-8 for every
    framework serializer); `wire` stays authoritative."""
    if isinstance(v, str):
        return _SURROGATE.sub("\ufffd", v)
    if isinstance(v, float):
        return v if math.isfinite(v) else None
    if isinstance(v, int) and not isinstance(v, bool):
        return v if abs(v) <= _JS_SAFE_INT else None
    if isinstance(v, list):
        return [_json_value(x) for x in v]
    return v


def _wired_result(ret: str, value: Any) -> dict[str, Any]:
    """The value fields every result carries: `wire` (authoritative), `return_type`, `bits` (the
    float's bit pattern; None for any other type) and the convenience `value`."""
    wire = _encode_return(ret, value)
    return {"value": _json_value(value), "bits": wire if ret == "float" else None, "wire": wire, "return_type": ret}


def _browser_value(b: WasmBinding, result: dict[str, Any]) -> dict[str, Any] | None:
    """The value fields of a browser-path result, rebuilt from its `wire` for the SERVER's declared
    return type (never the client's `return_type` or `value`); None when the wire is malformed (the
    caller runs the Python fallback). A float result from a pre-E1 frontend carries only `bits`,
    which IS the float wire. The ONE reader both adapters use (no second copy in pythscribe.streamlit).
    The returned `value` is the exact Python value; `bits` / `wire` are re-derived server-side."""
    ret = _require_crossable_return(b)[1]
    if "wire" in result:
        wire = result["wire"]
    elif ret == "float":
        wire = result.get("bits")
    else:
        return None
    try:
        value = _decode_return(ret, wire)
    except ValueError:
        return None
    return {**_wired_result(ret, value), "value": value}


def _settle(ret: str, r: dict[str, Any]) -> dict[str, Any]:
    """THE ONE DECODER of every result BOTH adapters hand back to the app (E1 r2 / B1): `result_of` and
    `deadline_result`, Gradio and Streamlit, on every path -- the browser value, the python-fallback echo,
    and the DIRECT fallbacks (a browser error, a malformed result, a deadline expiry, an unknown nonce).
    The app's `value` is rebuilt from the typed `wire` for the SERVER's declared return `ret`, never taken
    from the display `value` (which is None for an int past 2**53 or a non-finite float, and U+FFFD for a
    lone surrogate). A result that carries an `error` has no value (None). A result with no error and no
    decodable wire is REFUSED (RuntimeError) -- never handed to the app as None."""
    if r.get("error"):
        return {**r, "value": None}
    if "wire" not in r:
        raise RuntimeError(f"pythscribe: a {ret} result reached the app with no decodable wire (no `wire`); refused")
    try:
        value = _decode_return(ret, r["wire"])
    except ValueError as e:
        raise RuntimeError(f"pythscribe: a {ret} result reached the app with no decodable wire ({e}); refused") from None
    return {**r, "value": value}


def dispatch(fn: Callable[..., Any], *args: Any) -> dict[str, Any]:
    """Build the component value for one call. Browser path when an artifact is bound;
    otherwise the Python fallback runs HERE and the result is already in the payload."""
    b: WasmBinding = binding_of(fn)
    b.ensure_compiled()  # compile-on-first-call: no explicit build step needed to get a browser bundle (graceful: never raises)
    params, ret = _require_crossable_return(b)  # #495 / E1: the ONE shared crossed-return authority
    _check_arg_types(list(args))
    wires, refused = _tab_args(params, args)  # E1 r3: the typed argument wire, or why the tab cannot take it
    nonce = _next_nonce()
    calls_before, server_before = b.counts()  # one snapshot
    _remember(nonce, b.name, calls_before, tuple(args), server_before)
    payload: dict[str, Any] = {
        "fn": b.name,
        "args": wires,  # the typed wires (never raw values: a lone surrogate is not valid UTF-8); None -> fallback
        "param_types": params,  # the tab's `decodeArgs` key (the server keeps its own copy of the args)
        "bundle": bundle_url(fn) if wires is not None else None,
        "browser_refused": refused,
        "return_type": ret,  # the in-tab encoder's declared type (the server decodes with its OWN copy)
        "source_sha256": b.source_sha256,
        "artifact_status": b.artifact_status,
        "nonce": nonce,
        "result": None,
        "error": None,
    }
    if payload["bundle"] is None:
        payload["result"] = _python_result(fn, args, calls_before)
        _mark_completed(nonce)
    return payload


def _python_result(fn: Callable[..., Any], args: tuple[Any, ...], calls_before: int) -> dict[str, Any]:
    b = binding_of(fn)
    ret = _require_crossable_return(b)[1]
    try:
        value = b.run_python(*args)  # the PYTHON BODY, explicitly and counted (M1.5: a bare call could run the server path)
    except Exception as e:  # the user's function raised: report it, do not break the app
        return {"value": None, "bits": None, "wire": None, "return_type": ret, "path": "python-fallback",
                "python_calls": b.calls() - calls_before, "error": f"{type(e).__name__}: {_exc_str(e)}"}
    try:
        fields = _wired_result(ret, value)
    except TypeError as e:  # not EXACTLY the declared type: refused at OUR boundary (R2/N-d), never converted
        return {"value": None, "bits": None, "wire": None, "return_type": ret, "path": "python-fallback",
                "python_calls": b.calls() - calls_before,
                "error": f"TypeError: @wasm kernel `{b.name}` declares -> {ret} but its body returned "
                         f"{type(value).__name__} ({e})"}
    return {**fields, "path": "python-fallback", "python_calls": b.calls() - calls_before}


def _fallback_value(b: WasmBinding, result: dict[str, Any]) -> dict[str, Any] | None:
    """A python-fallback result echoed back by the client, with its value fields rebuilt from `wire`
    for the declared type (the JSON hop through the browser would round an int past 2**53, and the
    convenience `value` is None for nan/inf). None when the echo is malformed (the caller re-runs the
    fallback). An error result carries no value."""
    if result.get("error"):
        return {**result, "value": None}
    fields = _browser_value(b, result) if "wire" in result else None
    return None if fields is None else {**result, **fields}


def result_of(fn: Callable[..., Any], payload: dict[str, Any] | None) -> dict[str, Any] | None:
    """Read a result back from the component value. None while the browser is still
    computing. Only SERVER-side state is trusted for the fallback re-run and the path
    marker; a browser error / malformed result / unknown nonce is answered with the Python
    fallback on the dispatched arguments so the app keeps working."""
    if not payload or not isinstance(payload, dict):
        return None
    b = binding_of(fn)
    r = _result_of(fn, b, payload)
    return None if r is None else _settle(_require_crossable_return(b)[1], r)  # B1: the ONE decoder, every path


def _result_of(fn: Callable[..., Any], b: WasmBinding, payload: dict[str, Any]) -> dict[str, Any] | None:
    """`result_of`'s path selection; the caller decodes the value (`_settle`)."""
    nonce = payload.get("nonce")
    known = _recall(nonce, b.name)
    result = payload.get("result")
    if known is None:
        return {"value": None, "bits": None, "path": "unknown", "python_calls": None, "server_calls": None,
                "error": "unknown dispatch nonce for this function (stale client state); re-run"}
    calls_before, args, server_before = known
    calls_now, server_now = b.counts()  # one snapshot at result time too
    server_calls = server_now - server_before  # server-side truth since THIS dispatch
    if isinstance(result, dict) and result.get("path") == "python-fallback":
        r = _fallback_value(b, result)  # produced server-side by dispatch(); `value` rebuilt from `wire`
        if r is None:
            r = _python_result(fn, args, calls_before)
            r["browser_error"] = "malformed python-fallback echo (no valid wire)"
        _mark_completed(nonce)
        return {**r, "server_calls": server_calls}
    if isinstance(result, dict) and result.get("path") == "browser-wasm":
        fields = _browser_value(b, result)
        if fields is None:
            r = _python_result(fn, args, calls_before)
            r["browser_error"] = "malformed browser result (no valid wire for the declared return type)"
            r["server_calls"] = server_calls
            _mark_completed(nonce)
            return r
        r = {**result, **fields}  # value rebuilt from the typed wire for the DECLARED type, never the client's JSON value
        r["python_calls"] = calls_now - calls_before  # server-side truth since THIS dispatch, same snapshot as server_calls
        r["server_calls"] = server_calls
        _mark_completed(nonce)
        return r
    if payload.get("error"):
        r = _python_result(fn, args, calls_before)
        r["browser_error"] = str(payload["error"])
        r["server_calls"] = server_calls
        _mark_completed(nonce)
        return r
    return None


def deadline_result(fn: Callable[..., Any], payload: dict[str, Any] | None, wait_s: float = 20.0) -> dict[str, Any] | None:
    """Server-side deadline (R2/S8): wait up to `wait_s` for the browser to deliver the
    result for `payload`'s nonce; if nothing arrived (the component never mounted, JS off,
    the bundle threw during module evaluation) run the Python fallback on the DISPATCHED
    args and report browser_error='timeout'. Returns None when the browser already answered
    (the caller should leave the displayed result alone)."""
    if not payload or not isinstance(payload, dict):
        return None
    b = binding_of(fn)
    nonce = payload.get("nonce")
    known = _recall(nonce, b.name)
    if known is None or is_completed(nonce):
        return None
    deadline = time.monotonic() + max(0.0, wait_s)
    while time.monotonic() < deadline:
        if is_completed(nonce):
            return None
        time.sleep(0.25)
    if is_completed(nonce):
        return None
    calls_before, args, server_before = known
    server_calls = b.counts()[1] - server_before
    r = _python_result(fn, args, calls_before)
    r["browser_error"] = f"timeout: no browser result within {wait_s:g} s"
    r["server_calls"] = server_calls
    _mark_completed(nonce)
    return _settle(_require_crossable_return(b)[1], r)  # B1: the ONE decoder (never the display value)


def _display_repr(v: Any) -> str:
    """`repr(v)`, except an int whose decimal form exceeds `sys.int_max_str_digits` (CPython's own `repr` raises
    ValueError there): shown by its size, never truncated into a different-looking number."""
    try:
        return repr(v)
    except ValueError:
        if isinstance(v, int):
            return f"<int of {v.bit_length()} bits; its decimal repr exceeds sys.int_max_str_digits>"
        return f"<{type(v).__name__} holding an int whose decimal repr exceeds sys.int_max_str_digits>"


def describe(r: dict[str, Any] | None) -> str:
    if r is None:
        return "running in browser..."
    fetched = r.get("wasm_fetched")
    parts = [
        f"value={_display_repr(r.get('value'))}",
        f"bits={r.get('bits')}",
        f"path={r.get('path')}",
        f"python_calls={r.get('python_calls')}",
    ]
    if fetched is not None:
        parts.append(f"wasm_fetched={len(fetched)}")
    if r.get("server_calls") is not None:
        parts.append(f"server_calls={r['server_calls']}")
    if r.get("browser_error"):
        parts.append(f"browser_error={r['browser_error']!r}")
    if r.get("error"):
        parts.append(f"error={r['error']!r}")
    return " ".join(parts)


from .image import dispatch_image, image_result_of, wasm_url  # noqa: E402  (M1; imports the private helpers above)
from .browser import Arg, ClientSide, client_side  # noqa: E402  (fix A: the in-tab scalar client; gradio-free import)
