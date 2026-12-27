"""Every number in CHANGELOG.md's release section is derived from the source it names, and its paired controls.

The section is the one headed by the release version (the Cargo workspace version). Each numeric token in it must be
one the DERIVED table produces from a committed source; a typed number no source produces is RED, and so is a derived
number the section no longer states where the table says it must.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


def _release() -> str:
    return re.search(r'^version = "([^"]+)"', (REPO / "Cargo.toml").read_text(encoding="utf-8"), re.M).group(1)


def _section(text: str, version: str) -> str:
    m = re.search(rf"^## {re.escape(version)}\b.*?(?=^## |\Z)", text, re.M | re.S)
    assert m, f"CHANGELOG.md has no `## {version}` section"
    return m.group(0)


def derived() -> dict[str, str]:
    """number text -> the source it comes from (a number listed here must appear in the section)."""
    v = _release()
    binder = (REPO / "crates/pyths_hir/src/wasm_analysis/str_binder.rs").read_text(encoding="utf-8")
    body = re.search(r"pub const MU3_METHODS: &\[&str\] = &\[(.*?)\];", binder, re.S).group(1)
    n_ucd = len(re.findall(r'"[a-z]+"', body))
    from pythscribe.data.engine import supported_text
    # No future version is derived: the release notes state what this release does (owner, 2026-12-02), so a
    # typed later version is RED like any other underived number.
    out = {v: "Cargo.toml [workspace.package] version",
           str(n_ucd): "len(MU3_METHODS), crates/pyths_hir/src/wasm_analysis/str_binder.rs"}
    for lib in ("pandas", "polars"):
        for num in re.findall(r"\d+\.\d+", supported_text(lib)):
            out[num] = f"pythscribe.data.engine.supported_text({lib!r})"
    return out


def problems(section: str, table: dict[str, str]) -> list[str]:
    # a number: digits with dots, optionally after `v` (`v0.2.11`) or before `x` / `%` (`7.3x`); not part of an
    # identifier, a path, an anchor or a longer token
    stated = re.findall(r"(?:(?<=\bv)|(?<![\w.#/-]))(\d+(?:\.\d+)*)(?=x\b|%|[^\w.]|\.(?:\s|$)|$)", section)
    bad = [f"{n!r} is not derived from any source" for n in stated if n not in table]
    missing = [f"{n!r} ({src}) is not stated" for n, src in table.items() if n not in stated]
    return bad + missing


def test_every_changelog_number_is_derived():
    section = _section((REPO / "CHANGELOG.md").read_text(encoding="utf-8"), _release())
    assert problems(section, derived()) == []
    v = _release()
    assert supported_text_in(section, "pandas") and supported_text_in(section, "polars"), v


def supported_text_in(section: str, lib: str) -> bool:
    from pythscribe.data.engine import supported_text
    return f"`{supported_text(lib)}`" in section


def test_control_a_typed_number_is_red():
    section = _section((REPO / "CHANGELOG.md").read_text(encoding="utf-8"), _release())
    assert any("'7.3' is not derived" in p for p in problems(section + "\n- up to 7.3x faster\n", derived()))


def test_control_a_stale_count_is_red():
    section = _section((REPO / "CHANGELOG.md").read_text(encoding="utf-8"), _release())
    table = derived()
    n = next(k for k, s in table.items() if s.startswith("len(MU3_METHODS)"))
    stale = section.replace(f"the {n} Unicode-database", f"the {int(n) + 1} Unicode-database")
    assert stale != section
    ps = problems(stale, table)
    assert any(f"'{int(n) + 1}' is not derived" in p for p in ps) and any(f"'{n}'" in p and "not stated" in p for p in ps)


def test_control_a_wrong_supported_range_is_red():
    section = _section((REPO / "CHANGELOG.md").read_text(encoding="utf-8"), _release())
    from pythscribe.data.engine import supported_text
    bent = section.replace(supported_text("pandas"), supported_text("pandas").replace("3.1", "3.2"))
    assert bent != section and not supported_text_in(bent, "pandas")
