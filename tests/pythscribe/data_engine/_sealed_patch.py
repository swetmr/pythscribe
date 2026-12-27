"""Test instrumentation for the remote transport's sealed classes (`remote._seal_classes`): a class-level patch for
the duration of a `with` block. The sealed classes refuse class-level writes; a test that instruments one lifts the
seal for the block (the path the transport's contract leaves out: clearing the immutable-type flag, or writing to the
metaclass itself) and restores both."""
from __future__ import annotations

import contextlib
from typing import Any, Iterator

from pythscribe.data import remote as R

_MISSING = object()


@contextlib.contextmanager
def unsealed(cls: type) -> Iterator[None]:
    """The class without its immutable-type flag for the block, restored after it; a no-op where it has none."""
    if R._SEAL_MODE != "flag" or not cls.__flags__ & R.E._IMMUTABLETYPE:
        yield
        return
    R._set_immutable(cls, False)
    try:
        yield
    finally:
        R._set_immutable(cls, True)


@contextlib.contextmanager
def class_patch(cls: type, name: str, value: Any) -> Iterator[None]:
    meta = type(cls)
    with unsealed(meta), unsealed(cls):
        guard = type.__dict__["__dict__"].__get__(meta).get(name)
        own = type.__dict__["__dict__"].__get__(cls).get(name, _MISSING)
        if guard is not None:
            type.__delattr__(meta, name)
    try:
        with unsealed(cls):
            type.__setattr__(cls, name, value)
        try:
            yield
        finally:
            with unsealed(cls):
                if own is _MISSING:
                    type.__delattr__(cls, name)
                else:
                    type.__setattr__(cls, name, own)
    finally:
        if guard is not None:
            with unsealed(meta):
                type.__setattr__(meta, name, guard)
