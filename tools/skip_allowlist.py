"""pytest plugin: the pip suite's SKIP allow-list, checked at the sink (#518).

Loaded on THE pytest line of scripts/pip_suite_gate.sh (`-p tools.skip_allowlist`). Every skip pytest reports passes
through one of two hooks, whatever produced it -- a plain `pytest.skip()`, a fixture-level skip (the SETUP report),
`skipif`, `importorskip`, a module-level / collection skip (the COLLECT report) -- so this is the one place a skip
can be judged, instead of an enumeration of the ~200 skip sites in the tests.

  PYTHSCRIBE_SKIP_ALLOWLIST=<json>   CHECK: at session end, every observed skip must be listed for this platform
                                     (node id + phase + exact reason), and every entry listed for this platform must
                                     have been observed (a stale entry is RED: the ratchet only tightens). Either
                                     failure sets the session's exit status to 1 and prints `SKIP-ALLOWLIST: RED`.
                                     A platform with no list is RED (measure it on that platform first).
  PYTHSCRIBE_SKIP_RECORD=<json>      RECORD: write the observed skips (the seeding run, and the evidence record).

An xfail is not a skip (pytest reports it as `skipped` with `wasxfail`); it is not judged here.
Allow-list format: {"platforms": {"linux": [{"nodeid", "when", "reason"}...], "windows": [...], "macos": [...]}}.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

PLATFORM_KEY = {"win32": "windows", "linux": "linux", "darwin": "macos"}
_observed: list[dict] = []


def _platform() -> str:
    return PLATFORM_KEY.get(sys.platform, sys.platform)


def _reason(report) -> str:
    lr = report.longrepr
    if isinstance(lr, tuple) and len(lr) == 3:
        r = str(lr[2])
    else:
        r = str(lr)
    return r[len("Skipped: "):] if r.startswith("Skipped: ") else r


def _record(nodeid: str, when: str, report) -> None:
    _observed.append({"nodeid": nodeid, "when": when, "reason": _reason(report)})


def pytest_runtest_logreport(report) -> None:
    if report.skipped and not hasattr(report, "wasxfail"):
        _record(report.nodeid, report.when, report)


def pytest_collectreport(report) -> None:
    if report.skipped:
        _record(report.nodeid, "collect", report)


def key(e: dict) -> tuple:
    return (e["nodeid"], e["when"], e["reason"])


def judge(observed: list[dict], allow: dict, platform: str) -> list[str]:
    """The verdict: unlisted skips and stale entries, both RED. Pure, so the controls can call it directly."""
    plats = allow.get("platforms")
    if not isinstance(plats, dict):
        return ["the allow-list has no `platforms` object"]
    if platform not in plats:
        return [f"no allow-list for platform {platform!r} (measure one FULL run there and commit it in a reviewed change)"]
    listed = {key(e) for e in plats[platform]}
    if len(listed) != len(plats[platform]):
        return [f"duplicate entries in the {platform} allow-list"]
    seen = {key(e) for e in observed}
    red = [f"unlisted skip: {n} ({w}): {r}" for n, w, r in sorted(seen - listed)]
    red += [f"stale entry (listed for {platform}, not skipped this run): {n} ({w}): {r}" for n, w, r in sorted(listed - seen)]
    return red


def pytest_sessionfinish(session, exitstatus) -> None:
    rec = os.environ.get("PYTHSCRIBE_SKIP_RECORD")
    if rec:
        Path(rec).write_text(json.dumps({"platform": _platform(), "skips": sorted(_observed, key=key)}, indent=1)
                             + "\n", encoding="utf-8")
    path = os.environ.get("PYTHSCRIBE_SKIP_ALLOWLIST")
    if not path:
        return
    try:
        allow = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        red = [f"cannot read the allow-list {path} ({e})"]
    else:
        red = judge(_observed, allow, _platform())
    tr = session.config.pluginmanager.get_plugin("terminalreporter")
    out = (lambda s: tr.write_line(s)) if tr else print
    if red:
        for r in red:
            out(f"SKIP-ALLOWLIST: RED {r}")
        out(f"SKIP-ALLOWLIST: RED ({len(red)} problem(s); observed {len(_observed)} skip(s))")
        session.exitstatus = 1
    else:
        out(f"SKIP-ALLOWLIST: OK ({len(_observed)} skip(s), each listed for {_platform()})")
