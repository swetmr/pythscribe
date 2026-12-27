"""The Gradio wire tests serialize with the module Gradio itself calls (`_gradio_serializer.serializer_of`), never a
package name assumed to be installed. Paired controls: the resolver follows what the response class calls (a planted
class calling the stdlib `json` resolves to `json`), and refuses to guess when the class calls no serializer."""
from __future__ import annotations

import json
import types

from _gradio_serializer import serializer_of
from conftest import gradio_serializer


def _routes(render) -> types.SimpleNamespace:
    return types.SimpleNamespace(ORJSONResponse=type("ORJSONResponse", (), {"_render": staticmethod(render)}))


def test_gradio_serializer_is_the_one_gradio_calls():
    import gradio.routes

    mod = gradio_serializer()
    assert mod is serializer_of(gradio.routes)
    code = gradio.routes.ORJSONResponse._render.__code__
    assert mod.__name__ in code.co_names  # the module named in Gradio's own render code, by identity
    # the properties the wire tests rely on hold for that module
    for bad in ("\ud800", {"k": "\udfff"}):
        try:
            mod.dumps(bad)
        except TypeError:
            pass
        else:
            raise AssertionError(f"{mod.__name__}.dumps accepted a lone surrogate")
    try:
        mod.loads(b'"\\ud800"')
    except ValueError:
        pass
    else:
        raise AssertionError(f"{mod.__name__}.loads accepted a lone surrogate")


def test_control_resolver_follows_the_render_code():
    def render(content):
        return json.dumps(content).encode()

    assert serializer_of(_routes(render)) is json


def test_control_resolver_refuses_to_guess():
    def render(content):
        return str(content).encode()

    assert serializer_of(_routes(render)) is None
    assert serializer_of(types.SimpleNamespace()) is None
