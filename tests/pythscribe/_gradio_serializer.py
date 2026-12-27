"""The JSON module Gradio serializes component values with, read off Gradio itself (no pytest dependency, so the
subprocess sweeps can use it too). `gradio.routes.ORJSONResponse._render` called orjson in earlier Gradio 6.x
releases and calls its fork meteorjson since; whichever module that function calls `dumps` on is the answer."""
from __future__ import annotations

import types


def serializer_called_by(fn) -> types.ModuleType | None:
    """The module a serializer function calls into (a module global named in its code with `dumps` and `loads`)."""
    fn = getattr(fn, "__func__", fn)
    code, glb = getattr(fn, "__code__", None), getattr(fn, "__globals__", None) or {}
    if code is None:
        return None
    for name in code.co_names:
        mod = glb.get(name)
        if isinstance(mod, types.ModuleType) and callable(getattr(mod, "dumps", None)) \
                and callable(getattr(mod, "loads", None)):
            return mod
    return None


def serializer_of(routes) -> types.ModuleType | None:
    """`routes` is the imported `gradio.routes` module (or a stand-in): the module its ORJSONResponse renders with."""
    resp = getattr(routes, "ORJSONResponse", None)
    return serializer_called_by(getattr(resp, "_render", None) or getattr(resp, "render", None))
