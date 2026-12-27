"""The pip suite's text-mode precondition: Python's UTF-8 mode on a host whose locale encoding is not UTF-8.

`node`, the `pyths` compiler and the suite's own child processes write UTF-8. A text-mode read with no `encoding`
decodes with `locale.getencoding()` (CPython `io.text_encoding(None)` is "locale"; `subprocess` takes
`_text_encoding()`), which is the ANSI code page on Windows unless Python runs in UTF-8 mode (PEP 540: `-X utf8`).
There a byte that code page leaves undefined kills the pipe's reader thread (the caller then sees `stdout=None`) and
any other non-ASCII byte decodes to the wrong text. So the suite's entrypoints start Python with `-X utf8`, and a
session (or a harness driver) started without it on such a host stops at once, naming the switch, instead of failing
tens of tests later with `NoneType` errors.

On a host whose locale encoding is UTF-8 (Linux, macOS) the mode changes no decoding and is not required.
"""
from __future__ import annotations

import codecs
import locale
import sys

SWITCH = "-X utf8"


def problem(utf8_mode: int | None = None, encoding: str | None = None) -> str | None:
    """None when text reads decode UTF-8; otherwise the precondition failure, naming the switch."""
    utf8_mode = sys.flags.utf8_mode if utf8_mode is None else utf8_mode
    encoding = locale.getencoding() if encoding is None else encoding
    if utf8_mode:
        return None
    try:
        if codecs.lookup(encoding).name == "utf-8":
            return None
    except LookupError:
        pass
    return (f"Python is not in UTF-8 mode and this host's locale encoding is {encoding!r}: the output of node, pyths "
            f"and the suite's child processes (UTF-8) would be decoded as {encoding!r}. Start Python with "
            f"`{SWITCH}` (python {SWITCH} -m pytest ...).")
