"""Spine 2.7a §1.4: `Type::canonical_spelling()` is BOUND to the pip descriptor parser through ONE committed table,
`tests/fixtures/spine_2_7a/canonical_spellings.json`. The Rust test asserts annotation -> canonical; this test asserts
that the pip parser (`ELEM_BYTES`, `SCALAR_PARAMS`, `SCALAR_RETURNS`, `array_param_spec`) classifies every canonical
spelling into the row's declared lane -- so every spelling an `exports` row can carry is one the pip runtime parses
(or refuses at CALL, `unmarshalable`, never at construction -- should-fix 3). Paired control: the alias spellings
(`List[int]`, `void`, ...) are NOT classified as the lane their canonical form is (the parser is discriminating).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from pythscribe.runtime import ELEM_BYTES, SCALAR_PARAMS, SCALAR_RETURNS, array_param_spec

TABLE = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "spine_2_7a" / "canonical_spellings.json"
DOC = json.loads(TABLE.read_text(encoding="utf-8"))


def lane(spelling: str) -> str:
    """The pip descriptor parser's classification of one spelling."""
    if spelling in SCALAR_PARAMS:
        assert spelling in SCALAR_RETURNS
        return "scalar"
    if spelling in SCALAR_RETURNS:
        return "return_only"
    if spelling in ELEM_BYTES:
        return "list"
    if array_param_spec(spelling) is not None:
        return "array"
    return "unmarshalable"


@pytest.mark.parametrize("row", DOC["rows"], ids=lambda r: r["annotation"])
def test_pip_parser_classifies_every_canonical_spelling(row):
    assert lane(row["canonical"]) == row["lane"]


def test_alias_forms_are_never_echoed():
    canon = {r["canonical"] for r in DOC["rows"]}
    for alias in DOC["alias_forms_never_echoed"]:
        assert alias not in canon, alias


def test_control_alias_spellings_are_not_their_canonical_lane():
    # if the pip parser accepted the alias forms, the Rust spelling would not be load-bearing
    assert lane("List[int]") == "unmarshalable"
    assert lane("void") == "unmarshalable"
    assert lane("Optional[int]") == "unmarshalable"
    assert lane("list[int]") == "list"
