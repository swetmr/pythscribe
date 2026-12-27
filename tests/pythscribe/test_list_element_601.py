"""#601, the Python copy: `unsupported_list_use` admits a list parameter's element read only when
the element is deep-immutable (CPython hands out the element object itself:
`Objects/listobject.c::list_subscript`, `listiter_next`, `list_contains`).

The corpus is the one the Rust gate reads (`crates/pyths_hir/tests/fixtures/list_element_601.json`):
element annotations x access forms, each with the params CPython 3.14.7 mutated. Soundness: a kernel
the check admits mutates only the params `mutated_list_params` reports. The paired control plants an
element-shape authority that trusts every element and must go RED.
"""
from __future__ import annotations

import ast
import json
from pathlib import Path

import pythscribe.runtime as rt

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "crates" / "pyths_hir" / "tests" / "fixtures" / "list_element_601.json"


def _unsound(rows) -> list[str]:
    bad = []
    for r in rows:
        node = [s for s in ast.parse(r["source"]).body if isinstance(s, ast.FunctionDef)][-1]
        if rt.unsupported_list_use(node) is not None:
            continue
        names = [a.arg for a in node.args.posonlyargs + node.args.args]
        tracked = rt.mutated_list_params(node)
        covered = {i for i, n in enumerate(names) if n in tracked}
        if not set(r["cpython"]["mutated"]) <= covered:
            bad.append(r["id"])
    return bad


def _rows():
    rows = json.loads(FIXTURE.read_text(encoding="utf-8"))["rows"]
    assert len(rows) >= 1500
    return rows


def _python_domain(rows):
    """The spellings the Python check tracks (`list[` / `Array[` annotation text). The others
    (`List[...]`, `typing.List[...]`, `Optional[list[...]]`, bare `list`) are untracked there: the
    declared RS-1 strictness of the Rust walk (`rs_declaration.json`), which covers them."""
    return [r for r in rows if r["annotation"].startswith(("list[", "Array["))]


def test_list_element_python_check_is_sound():
    rows = _rows()
    dom = _python_domain(rows)
    assert len(dom) >= 1200
    assert _unsound(dom) == []


def test_list_element_python_control_trusted_elements_is_red(monkeypatch):
    monkeypatch.setattr(rt, "element_shape", lambda e, top=True: ("list", ("imm",)))
    bad = _unsound(_python_domain(_rows()))
    for want in ("nested/alias_write", "nested/for_iter_write", "nested/membership_hook", "nested/iter_sentinel"):
        assert want in bad, (want, bad[:20])


def test_list_element_python_nested_precision_rows():
    """Reads CPython proves harmless stay admitted on a nested list (the Rust gate pins the same rows)."""
    rows = {r["id"]: r for r in _rows()}
    for rid in ("nested/chain_read", "nested/len", "nested/bool", "nested/inner_slice_write",
                "nested/chain_write", "nested/chain_write_then_read", "nested/elem_index_q"):
        node = [s for s in ast.parse(rows[rid]["source"]).body if isinstance(s, ast.FunctionDef)][-1]
        assert rt.unsupported_list_use(node) is None, rid
