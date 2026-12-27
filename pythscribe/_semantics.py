"""The ONE lookup of the per-CPython-minor divergence lists (spec 25-09-26-lib-full-unicode-strings, requirements
R-U-S4 last row, R-U-S6; plan MU0 0.6).

`artifacts._semantics_gate` (plan MU3 3.5) binds a kernel under the `python="3.14"` opt-in only when every
dependency the kernel records has a committed list for the interpreter's minor. This function is that condition, and
it FAILS CLOSED: a dependency with no list (a minor whose interpreter was never installed, a `re` list the regex
spec has not generated yet, an unknown minor) raises `MissingDivergenceList`; it never returns "no differences"
(validation V-U18's missing-list-as-empty control). A list whose bytes do not match its pinned sha256 is refused too.
Nothing imports this module before MU3; its data directory joins the wheel with that first reader.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from ._pin import SEMANTICS_DEPS, SEMANTICS_DIVERGENCE

DIVERGENCE_ROOT = Path(__file__).resolve().parent / "_semantics_divergence"


class MissingDivergenceList(LookupError):
    """No committed, sha-matching divergence list for (minor, dependency): the opt-in cannot be honoured."""


def covered() -> dict:
    """{minor: [dependencies with a pinned list]} -- what an opt-in can be honoured for today."""
    return {m: sorted(d) for m, d in sorted(SEMANTICS_DIVERGENCE.items())}


def divergence_files(minor: str, deps, root: Path | None = None) -> dict:
    """{dependency: path of its list for `minor`} for every dependency in `deps`, or MissingDivergenceList naming the
    minor, the missing dependencies and what the opt-in covers."""
    root = DIVERGENCE_ROOT if root is None else root
    out, missing = {}, []
    for dep in sorted(deps):
        if dep not in SEMANTICS_DEPS:
            raise MissingDivergenceList(f"{dep!r} is not a registered semantics dependency ({sorted(SEMANTICS_DEPS)})")
        sha = SEMANTICS_DIVERGENCE.get(minor, {}).get(dep)
        path = root / minor / f"{dep}.json"
        if sha is None or not path.is_file():
            missing.append(dep)
            continue
        got = hashlib.sha256(path.read_bytes()).hexdigest()
        if got != sha:
            raise MissingDivergenceList(f"{path.name} for CPython {minor}: sha256 {got} != the pinned {sha}")
        out[dep] = path
    if missing:
        raise MissingDivergenceList(f"no divergence list for CPython {minor}: {missing}; the opt-in covers "
                                    f"{covered()}")
    return out
