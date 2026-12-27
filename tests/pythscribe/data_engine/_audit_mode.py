"""A pytest plugin (`-p _audit_mode`): the remote transport's classes sealed in audit mode, as where the immutable-type
flag cannot be confirmed (`engine._type_flags_offset` answers None before `remote` is imported)."""
from __future__ import annotations

from pythscribe.data import engine as E

E._type_flags_offset = lambda: None


def pytest_terminal_summary(terminalreporter):
    from pythscribe.data import remote as R

    terminalreporter.write_line(f"seal: {R._SEAL_MODE}-mode")
