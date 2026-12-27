"""Run a built artifact under Node -- the compiled arm of the differential oracle."""
from __future__ import annotations

import json
import shutil
import struct
from pathlib import Path
from typing import Any, Sequence

from .._proc import run_text
from ..artifacts import ArtifactInfo

_RUNNER = Path(__file__).with_name("_node_runner.mjs")


class RunnerError(RuntimeError):
    pass


def float_bits(v: float) -> str:
    """Little-endian IEEE-754 hex of a Python float -- must equal the Node runner's `bits`."""
    return struct.pack("<d", float(v)).hex()


def host_module(artifact: ArtifactInfo | Path) -> Path:
    """The module the Node oracle -- a JS HOST feeding JSON Numbers -- imports: the GLUE's public
    entry (the host-float rule), never the compiled module, whose export is the exact Python
    version (B2, user decision 2026-10-09). A path to a compiled `<stem>.js` resolves to its
    sibling `<stem>.glue.js`; a path with no glue sibling (a JS-only module: no kernel, no host
    rule) is used as given."""
    if isinstance(artifact, ArtifactInfo):
        return artifact.host_entry
    p = Path(artifact)
    if p.name.endswith(".glue.js") or not p.name.endswith(".js"):
        return p
    glue = p.with_name(p.name[: -len(".js")] + ".glue.js")
    return glue if glue.is_file() else p


def run_artifact(artifact: ArtifactInfo | Path, function: str, calls: Sequence[Sequence[Any]]) -> list[dict]:
    entry = host_module(artifact)
    node = shutil.which("node")
    if not node:
        # T3 (spec 13-09-26): the Node oracle arm is opt-in verification, never the critical path --
        # a structured, typed message (no spawn traceback); `pyths build` / `@wasm` need no Node.
        raise RunnerError(
            "node is required to run the compiled artifact under the Node oracle (run_artifact), and no `node` "
            "is on PATH. `pyths build`, `@wasm` (wasmtime, in-process) and the adapters do NOT need Node; "
            "install Node (https://nodejs.org) or put it on PATH to use this verify arm."
        )
    proc = run_text(
        [node, str(_RUNNER), str(entry), function],
        input=json.dumps([list(c) for c in calls]),
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RunnerError(f"node runner failed (exit {proc.returncode}): {proc.stderr.strip()[:2000]}")
    try:
        return json.loads(proc.stdout)
    except ValueError as e:
        raise RunnerError(f"node runner emitted non-JSON: {proc.stdout[:500]!r}") from e
