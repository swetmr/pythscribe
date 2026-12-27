"""relfix r4 (Codex r3 N2): the TEXT BOUNDARIES of the relfix line's Python files, read from their AST.

The release host decodes with cp1252 by default (Windows 10, no UTF-8 mode); this sandbox decodes with UTF-8. Every
text boundary that leaves the codec to the host default therefore means one thing here and another there (Codex r3
BLOCKER test_diffkit_controls.py:1476: Node's UTF-8 stdout decoded as cp1252). ``unnamed_codecs(source)`` lists each
call that crosses a text boundary without naming its codec:

- ``subprocess.run/Popen/check_output/check_call/call`` with ``text=True`` or ``universal_newlines=True`` and no
  ``encoding=``;
- ``<path>.read_text()`` / ``<path>.write_text(...)`` / ``<path>.open(...)`` in text mode with no ``encoding=``;
- the builtin ``open(...)`` in text mode with no ``encoding=``.

A mode that is not a literal is reported (it cannot be read statically). Binary boundaries are not text boundaries.
Library module, stdlib only.
"""
from __future__ import annotations

import ast

_SUBPROCESS = {"run", "Popen", "check_output", "check_call", "call"}


def _kw(call, name):
    for k in call.keywords:
        if k.arg == name:
            return k.value
    return None


def _true(node):
    return isinstance(node, ast.Constant) and node.value is True


def _mode(call, pos):
    m = _kw(call, "mode")
    if m is None and len(call.args) > pos:
        m = call.args[pos]
    if m is None:
        return "r"
    return m.value if isinstance(m, ast.Constant) and isinstance(m.value, str) else None


def unnamed_codecs(source: str, filename: str = "<src>") -> list[tuple[int, str]]:
    out = []
    for n in ast.walk(ast.parse(source, filename)):
        if not isinstance(n, ast.Call) or _kw(n, "encoding") is not None:
            continue
        f = n.func
        name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else None
        base = f.value.id if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) else None
        if name in _SUBPROCESS and base == "subprocess":
            if _true(_kw(n, "text")) or _true(_kw(n, "universal_newlines")):
                out.append((n.lineno, f"subprocess.{name} decodes text with the host default codec"))
        elif isinstance(f, ast.Attribute) and name in ("read_text", "write_text"):
            out.append((n.lineno, f".{name}() uses the host default codec"))
        elif isinstance(f, ast.Attribute) and name == "open" and base not in ("os", "io", "subprocess", "tarfile", "zipfile"):
            m = _mode(n, 0)
            if m is None or "b" not in m:
                out.append((n.lineno, f".open(mode={m!r}) uses the host default codec"))
        elif isinstance(f, ast.Name) and name == "open":
            m = _mode(n, 1)
            if m is None or "b" not in m:
                out.append((n.lineno, f"open(mode={m!r}) uses the host default codec"))
    return sorted(out)
