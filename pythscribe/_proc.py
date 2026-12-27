"""THE spawn of a child process whose output pythscribe reads as text.

`node`, the `pyths` compiler and `wasm-opt` write their output to a pipe as UTF-8. `subprocess.run(..., text=True)`
with no `encoding` decodes it with `locale.getencoding()` (CPython `subprocess.Popen.__init__`: a text-mode spawn with
`encoding=None` takes `_text_encoding()`), which is UTF-8 on Linux and macOS but the ANSI code page on Windows unless
Python runs in UTF-8 mode. There a non-ASCII message (a compiler error quoting the source, a kernel's exception
message read back from the Node runner) came back as the wrong text, or the pipe's reader thread raised and `stdout`
was None. Every text-mode spawn in this package goes through `run_text`, which names the writer's encoding.
"""
from __future__ import annotations

import subprocess
from typing import Any

ENCODING = "utf-8"


def run_text(argv: Any, *, errors: str = "strict", **kw: Any) -> subprocess.CompletedProcess:
    """`subprocess.run(argv, **kw)` in text mode, the child's output decoded (and `input` encoded) as UTF-8.

    `errors` is the codec's error handler: "strict" for a child whose output is UTF-8 by contract (node, `pyths`),
    "replace" where a byte that is not UTF-8 can occur and must not stop the read. `text`, `universal_newlines` and
    `encoding` are fixed here and refused as arguments."""
    for k in ("text", "universal_newlines", "encoding"):
        if k in kw:
            raise TypeError(f"run_text() fixes `{k}`; do not pass it")
    return subprocess.run(argv, text=True, encoding=ENCODING, errors=errors, **kw)
