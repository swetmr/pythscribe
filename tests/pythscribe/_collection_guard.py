"""C-12 (spec 25-09-26-lib-regex, validation 3.1): the collection-count authority of `tests/pythscribe/regex`, asserted
from OUTSIDE that directory.

The hooks live in `tests/pythscribe/conftest.py` (imported from here), so a `conftest`-level drop of the regex directory
(`collect_ignore_glob = ["regex/*"]`, a `pytest_ignore_collect`, an `--ignore` of one of its files, a skip marker added
to its items, or a skip raised at setup) cannot take the assertion with it: the hook still runs and sees fewer (or
skipped) regex items. The expectations below are LITERALS -- they do not move with the tables they count (review r1 B1:
a floor of `len(ROWS) + 40` moved in lockstep with a deleted SPOT row and had 6 tests of slack). A change that adds or
removes a regex test updates this table in the same commit, where the reviewer sees it.

When it applies: a session whose arguments include `tests/pythscribe/regex` itself or an ancestor of it (the pip gate's
`tests/pythscribe`, a bare `pytest` through `testpaths`). A node id or a single file narrows the run on purpose and is
not checked; `--lf` / `--sw` are not checked (they drop files by design). `-k` / `-m` deselection does NOT shrink the
count: deselected items still count as collected.

Checked at collection (also under `--collect-only`): the per-file collected counts, the SPOT row count, the number of
strict-xfail SPOT rows, the number of DEFERRED groups (one test each), and that no regex item carries a skip marker.
Checked at session end under PYTHSCRIBE_REQUIRE_ORACLE=1 (the pip gate): no regex item was SKIPPED at run time (a
strict xfail is not a skip), except the rebuild tests of TOOLCHAIN_SKIPS, each by node id and only for the one reason
that the pinned blob toolchain is absent (they run on the release machine). A violation aborts collection (exit 1) or turns the session's exit status to 1.

Paired controls: `tests/pythscribe/regex/test_re_controls.py::test_c12_*` (each mutant RED; the real tree GREEN) and
`tests/pythscribe/test_toolchain_skips.py` (the TOOLCHAIN_SKIPS exception).
"""
from __future__ import annotations

import os
from collections import Counter
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
REGEX_DIR = (HERE / "regex").resolve()

# ---- the literal expectations (update in the same commit as the test change) ------------------------------------
REGEX_FILES = {
    "test_re_controls.py": 20,  # sweep18b A38: + test_c16_* (2), test_c17_* (2)
    "test_re_divergence.py": 17,
    "test_re_node_units.py": 1,
    "test_re_spots.py": 404,   # 390 SPOT rows + 12 DEFERRED groups + 2
    "test_sre_blob.py": 55,
    "test_sre_diff.py": 12,
    "test_sre_engine.py": 22,
    "test_sre_provenance.py": 6,
    "test_sre_structural.py": 7,
}
SPOT_ROWS = 390        # `test_re_spots.py::test_spot`, one per `_re_spots.ROWS` row
SPOT_XFAIL = 280       # SWEEP18B R3 A97: 284 -> 280 (4 astral rows agree; records/sweep18b/r3/a97_re_remeasure.json); SWEEP18B R2 A63: 293 -> 284 (9 agree on the merge of main 07974b6d5; records/sweep18b/r2/a63_re_remeasure.json); SWEEP18B A38: 318 -> 293 (27 agree now, 2 added; review records/sweep18b/a38_spot_review.tsv); RELPREP2: 324 -> 318 (b8a #554 fixed 6 rows); of those, strict-xfail (`_re_spots_xfail.XFAIL`, measured on today's shim)
DEFERRED_GROUPS = 12   # `test_re_spots.py::test_deferred_group`, one per `_re_spots.DEFERRED` group

# The ONLY regex tests that may skip at run time: they rebuild the engine blob, which needs the pinned wasi-sdk
# (scripts/crm/recipe.json pins one archive, for Windows). Literal node ids, and the reason must be `need_toolchain`'s:
# one of these skipped for another reason, or any other regex test skipped, is still RED. scripts/pip_shard_check.py
# reads this table (a plain literal) for the same rule over a sharded run.
TOOLCHAIN_SKIPS = (
    "tests/pythscribe/regex/test_sre_blob.py::test_blob_rederives_byte_identically",
    "tests/pythscribe/regex/test_sre_blob.py::test_c57_a_side_build_is_red",
    "tests/pythscribe/regex/test_sre_blob.py::test_no_data_section_but_rodata_on_the_linked_module",
    "tests/pythscribe/regex/test_sre_blob.py::test_stack_reserve_is_read_from_the_linked_module[sre]",
    "tests/pythscribe/regex/test_sre_blob.py::test_stack_reserve_is_read_from_the_linked_module[sre_debug]",
    "tests/pythscribe/regex/test_sre_blob.py::test_the_mutant_blobs_are_the_recipes",
    "tests/pythscribe/regex/test_sre_blob.py::test_v_s5_backstop_and_identity[sre]",
    "tests/pythscribe/regex/test_sre_blob.py::test_v_s5_backstop_and_identity[sre_debug]",
)
TOOLCHAIN_REASON = "pinned toolchain absent ("

_DESELECTED = pytest.StashKey[list]()
_REGEX_IDS = pytest.StashKey[set]()
_RUNTIME_SKIPS = pytest.StashKey[list]()


def _norm(p: Path) -> str:
    return os.path.normcase(str(p))


def _arg_path(config, arg: str) -> Path | None:
    if "::" in arg:
        return None  # a node id narrows the run on purpose
    p = Path(arg)
    bases = [None] if p.is_absolute() else [Path(config.invocation_params.dir), Path(config.rootpath)]
    for b in bases:
        q = p if b is None else b / p
        if q.exists():
            return q.resolve()
    return None


def in_scope(config) -> bool:
    """True when the session's arguments cover the whole regex directory."""
    if config.getoption("lf", False) or config.getoption("stepwise", False):
        return False
    target = _norm(REGEX_DIR)
    for arg in config.args:
        q = _arg_path(config, str(arg))
        if q is not None and (_norm(q) == target or any(_norm(q) == _norm(a) for a in REGEX_DIR.parents)):
            return True
    return False


def _regex_rel(item) -> str | None:
    p = Path(str(item.path)).resolve()
    if _norm(REGEX_DIR) not in (_norm(a) for a in p.parents):
        return None
    return p.relative_to(REGEX_DIR).as_posix()


def problems(items) -> list[str]:
    """Every C-12 finding over the collected `items` (deselected ones included)."""
    per_file: Counter = Counter()
    spots = xfail = deferred = 0
    skip_marked = []
    for it in items:
        rel = _regex_rel(it)
        if rel is None:
            continue
        per_file[rel] += 1
        name = getattr(it, "originalname", None) or it.name
        if rel == "test_re_spots.py" and name == "test_spot":
            spots += 1
            xfail += it.get_closest_marker("xfail") is not None
        if rel == "test_re_spots.py" and name == "test_deferred_group":
            deferred += 1
        if it.get_closest_marker("skip") is not None or it.get_closest_marker("skipif") is not None:
            skip_marked.append(it.nodeid)

    def cmp(what: str, n: int, m: int) -> list[str]:
        return [] if n == m else [f"{what}: collected {n} {'<' if n < m else '>'} expected {m}"]

    out = cmp("tests/pythscribe/regex", sum(per_file.values()), sum(REGEX_FILES.values()))
    for f in sorted(set(REGEX_FILES) | set(per_file)):
        out += cmp(f"tests/pythscribe/regex/{f}", per_file.get(f, 0), REGEX_FILES.get(f, 0))
    out += cmp("SPOT rows (test_spot)", spots, SPOT_ROWS)
    out += cmp("strict-xfail SPOT rows", xfail, SPOT_XFAIL)
    out += cmp("DEFERRED groups (test_deferred_group)", deferred, DEFERRED_GROUPS)
    out += [f"{n}: carries a skip marker (the regex gates never skip)" for n in skip_marked]
    return out


# ---- the hooks (re-exported by tests/pythscribe/conftest.py) ----------------------------------------------------
def pytest_deselected(items) -> None:
    items = list(items)
    if items:
        items[0].config.stash.setdefault(_DESELECTED, []).extend(items)


def pytest_collection_finish(session) -> None:
    config = session.config
    if not in_scope(config):
        return
    items = list(session.items) + list(config.stash.get(_DESELECTED, []))
    config.stash[_REGEX_IDS] = {it.nodeid for it in session.items if _regex_rel(it) is not None}
    config.stash[_RUNTIME_SKIPS] = []
    found = problems(items)
    if found:
        pytest.exit("C-12 regex collection-count assertion (tests/pythscribe/_collection_guard.py):\n  "
                    + "\n  ".join(found), returncode=int(pytest.ExitCode.TESTS_FAILED))


def runtime_skip_ok(nodeid: str, reason: str) -> bool:
    """May this regex item skip at run time? Only a listed one, and only because the pinned toolchain is absent."""
    return nodeid in TOOLCHAIN_SKIPS and reason.startswith(TOOLCHAIN_REASON)


def _skip_reason(report) -> str:
    lr = report.longrepr
    r = str(lr[2]) if isinstance(lr, tuple) and len(lr) == 3 else str(lr)
    return r.removeprefix("Skipped: ")


def pytest_runtest_logreport(report) -> None:
    # the stash is reached through the session-wide plugin manager's config, recorded at collection
    cfg = _CONFIG.get("config")
    if cfg is None or _REGEX_IDS not in cfg.stash:
        return
    if (report.skipped and not hasattr(report, "wasxfail") and report.nodeid in cfg.stash[_REGEX_IDS]
            and not runtime_skip_ok(report.nodeid, _skip_reason(report))):
        cfg.stash[_RUNTIME_SKIPS].append(report.nodeid)


_CONFIG: dict = {}


def pytest_sessionstart(session) -> None:
    _CONFIG["config"] = session.config


def pytest_sessionfinish(session, exitstatus) -> None:
    config = session.config
    skips = config.stash.get(_RUNTIME_SKIPS, [])
    require = os.environ.get("PYTHSCRIBE_REQUIRE_ORACLE", "").strip() not in ("", "0", "false", "no")
    if not (require and skips):
        return
    tr = config.pluginmanager.get_plugin("terminalreporter")
    msg = (f"C-12: {len(skips)} tests/pythscribe/regex test(s) SKIPPED under PYTHSCRIBE_REQUIRE_ORACLE=1 "
           f"(the regex gates never skip): " + ", ".join(skips[:5]) + (" ..." if len(skips) > 5 else ""))
    if tr is not None:
        tr.write_line(msg, red=True)
    else:
        print(msg)
    if session.exitstatus == 0:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
