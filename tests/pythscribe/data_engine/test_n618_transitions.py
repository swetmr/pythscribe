"""The source-location authority's refusals live exactly as long as the text they were made from: a kernel whose text
is refused -- at location (edited, moved, gone, unparsable, uncompilable) or by the consumer of a located text (a
decorator added: the compile unit refuses it) -- binds once the text is repaired, whether the repair replaces the
`linecache` entry or changes its list in place, through every consumer (pickle, copy, deepcopy, a scalar or Series
call, `s.map(engine=)`, the kind, the remote transport's driver and worker), and a text changed to another failure
reports that failure; a success is reused while the function is unchanged, and a held answer is not parsed again.
The rows are `gen_n618_transitions.py`'s, each step judged against CPython's own result.

Paired controls, each RED on the property it guards (the engine's own `PYTHSCRIBE_TEST_FAULT`s):
`located_refusal_kept` (a refusal kept for the life of the function: every repaired text stays refused),
`located_refusal_unread` (the text read again but never compared: the same), `kind_refusal_remembered` (an
undetermined kind read from a refused text remembered: a lambda's kind stays undetermined), `bind_skipped` (no
bind: a failing text gives values), `located_reread` (every reader reads again: a reused success is refused once
its text changes, and held answers are parsed again) and `remote_refusal_kept` (the remote transport keeps a binding
refusal for good: the driver ships no text after its text is repaired, a worker stays refused),
`located_lines_by_reference` (the text a refusal judged kept as `linecache`'s own list: a repair in place changes it
too, and the refusal stays) and `located_consumer_refusal_kept` (a located success reused whatever its consumer
refuses: a decorator, once seen, stays refused after it is removed).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from conftest import gate_import

gate_import("pandas")

from m3_common import engine_env  # noqa: E402,F401 -- the release compiler, a per-session engine cache
import gen_n618_transitions as G  # noqa: E402

REPO = str(Path(__file__).resolve().parents[3])


def _classes(env: dict | None = None) -> dict:
    v = G.judge(G.run(REPO, env_extra=env))
    out: dict = {}
    for rid, c in v.items():
        out.setdefault(c, []).append(rid)
    return out


def test_n618_refusal_lifecycle_transitions(engine_env):
    c = _classes()
    bad = {k: v[:5] for k, v in c.items() if k != "ok"}
    assert not bad, bad
    meta = G.metadata()
    assert len(c["ok"]) == meta["rows"] == 15426  # (a row lost from the generator is RED)
    assert meta["inplace_rows"] == 7713 and meta["consumer_refusal_rows"] == 2190


# (fault, the class of row it must turn RED, the least number of rows)
CONTROLS = [
    ("located_refusal_kept", "stuck", 2000),
    ("located_refusal_unread", "stuck", 2000),
    ("kind_refusal_remembered", "stuck", 40),
    ("bind_skipped", "admitted", 400),
    ("located_reread", "stuck", 100),
    ("remote_refusal_kept", "stuck", 100),
    ("located_lines_by_reference", "stuck", 1000),
    ("located_consumer_refusal_kept", "stuck", 500),
]


@pytest.mark.parametrize("fault,cls,least", CONTROLS, ids=[c[0] for c in CONTROLS])
def test_control_n618_transitions_are_red(engine_env, fault, cls, least):
    c = _classes({"PYTHSCRIBE_TEST_FAULT": fault})
    assert len(c.get(cls, [])) >= least, (fault, {k: len(v) for k, v in c.items()})
