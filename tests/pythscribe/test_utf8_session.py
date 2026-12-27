"""The pip suite's text-mode precondition (`_utf8_mode.py`, `conftest.utf8_session_problem`) and its paired control.

A top-level session started outside UTF-8 mode on a host whose locale encoding is not UTF-8 stops at its start with
the precondition's message (pytest's usage-error exit); with `-X utf8` the same session runs. The child sessions
below are made non-UTF-8 on every host: `-X utf8=0`, and on POSIX the C locale with PEP 538's coercion off
(`PYTHONCOERCECLOCALE=0`, so the locale encoding is ASCII); Windows ignores `LC_ALL` and keeps its ANSI code page.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

import _utf8_mode
from conftest import utf8_session_problem

HERE = Path(__file__).resolve()


def _env(nested: bool = False):
    env = os.environ.copy()
    for k in ("PYTEST_CURRENT_TEST", "PYTHONUTF8", "PYTHONIOENCODING", "LANG", "LC_CTYPE"):
        env.pop(k, None)
    env.update(LC_ALL="C", PYTHONCOERCECLOCALE="0")
    if nested:
        env["PYTEST_CURRENT_TEST"] = f"{HERE.name}::parent (call)"
    return env


def _session(mode: str, nested: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-X", mode, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider",
                           str(HERE)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                          env=_env(nested), cwd=str(HERE.parents[2]), timeout=300)


def test_the_child_sessions_are_outside_utf8_on_this_host():
    """Anti-vacuity: the environment the controls use really decodes text in a non-UTF-8 code page here."""
    r = subprocess.run([sys.executable, "-X", "utf8=0", "-c",
                        "import locale, sys; print(locale.getencoding(), sys.flags.utf8_mode)"],
                       capture_output=True, text=True, env=_env(), timeout=60)
    enc, mode = r.stdout.split()
    assert mode == "0" and _utf8_mode.problem(0, enc) is not None, r.stdout


def test_control_a_session_without_utf8_mode_stops_at_its_start():
    r = _session("utf8=0")
    out = r.stdout + r.stderr
    assert r.returncode == pytest.ExitCode.USAGE_ERROR and "PIP-SUITE PRECONDITION" in out and "-X utf8" in out, \
        (r.returncode, out[-3000:])
    assert "collected" not in r.stdout, out[-3000:]


def test_the_same_session_in_utf8_mode_runs():
    r = _session("utf8")
    assert r.returncode == 0, (r.returncode, (r.stdout + r.stderr)[-3000:])


def test_a_session_a_test_starts_runs_in_the_mode_it_is_given():
    r = _session("utf8=0", nested=True)
    assert r.returncode == 0, (r.returncode, (r.stdout + r.stderr)[-3000:])


@pytest.mark.parametrize("mode,enc,nested,red", [
    (0, "cp1252", False, True), (0, "ANSI_X3.4-1968", False, True), (1, "cp1252", False, False),
    (0, "UTF-8", False, False), (0, "utf8", False, False), (0, "cp1252", True, False),
])
def test_the_precondition_decides_on_the_mode_and_the_locale_encoding(mode, enc, nested, red):
    env = {"PYTEST_CURRENT_TEST": "x (call)"} if nested else {}
    assert (utf8_session_problem(env, mode, enc) is not None) is red
