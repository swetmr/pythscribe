"""ORDER: which refusal a string entry reports when its data, its arguments, or both are bad
(`_gen_refusal_order.cells`: invalid bytes x chunking x the i32 cap x bad arguments x subclass receivers, on the polars,
pandas Series and frame entries).

* With good arguments, every cell is decided by the generic reader exactly as when the polars-native layout is off
  (fault `polars_utf8_generic`): the native layout decides no refusal and changes no value, for every chunking, cap
  and receiver.
* With bad arguments, every cell reports the arguments' refusal (the same as with valid data): an argument-only
  refusal precedes every data refusal, on every entry.
Paired control: the native layout refusing the cap itself (before the rows are validated) turns the first row RED.
"""
from __future__ import annotations

import inspect
import textwrap

import pytest

import _gen_refusal_order as G
from m3_common import engine_env  # noqa: F401 -- fixture

pytest.importorskip("polars")


def _args(key: str) -> str:
    return key.split("|")[4].split(":")[1]


def _valid_sibling(key: str) -> str:
    e, _, _, _, a, r = key.split("|")
    return "|".join((e, "valid", "one", "none", a, r))


def _breaches(cells: dict, generic: dict) -> list:
    bad = [k for k in cells if _args(k) == "none" and cells[k] != generic[k]]
    bad += [k for k in cells if _args(k) != "none" and cells[k] != cells[_valid_sibling(k)]]
    return bad


def _generic(monkeypatch) -> dict:
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "polars_utf8_generic")
    out = G.cells()
    monkeypatch.delenv("PYTHSCRIBE_TEST_FAULT")
    return out


@pytest.mark.timeout(900)
def test_refusal_order_of_the_string_entries(engine_env, monkeypatch):
    cells = G.cells()
    bad = _breaches(cells, _generic(monkeypatch))
    data_refused = sum(1 for k in cells if _args(k) == "none" and cells[k][0] == "raise")
    assert not bad and len(cells) >= 1500 and data_refused >= 300, (len(cells), data_refused, bad[:5])


@pytest.mark.timeout(900)
def test_control_native_cap_refusal_is_red(engine_env, monkeypatch):
    from pythscribe.data import _pandas_reader as R

    generic = _generic(monkeypatch)
    src = inspect.getsource(R._polars_utf8_chunks).replace("\r\n", "\n")
    old = "if tk is None or total + tk > I32_MAX:  # the generic read refuses it, in its own order (the chunk's cap, or\n" \
          "            return None"
    assert src.count(old) == 1
    ns: dict = {}
    exec(compile(textwrap.dedent(src.replace(old, "if tk is None or total + tk > I32_MAX:\n"
                                                  "            raise LayoutTooLarge(f'{total + tk}')")),
                 R.__file__, "exec"), R.__dict__, ns)  # noqa: S102
    monkeypatch.setattr(R, "_polars_utf8_chunks", ns["_polars_utf8_chunks"])
    assert _breaches(G.cells(), generic)  # the review witness's cells (an invalid first chunk, the total over the cap)
