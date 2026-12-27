"""The demo folder's helpers: `machine.py` (platform-aware readings), `align.py` (rows joined by id), `props.py`
(each property recorded with a control that must fail). Each check has its paired negative control."""
from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import pytest

pd = pytest.importorskip("pandas")
EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "dataframe-engine"


def load(name: str):
    spec = importlib.util.spec_from_file_location(f"demo_{name}", EXAMPLE / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ------------------------------------------------------------------------------------------------- machine.py
# `machine.py` chooses its branch by `sys.platform` ("win32": the Win32 API through ctypes; otherwise the POSIX calls),
# so every test below FORCES the branch it is about, on whatever host it runs, and makes the APIs that branch reads
# present (fakes with known values) or absent. The real host's own branch is tested where it runs.
GB = 2**30
RSS_KB, PAGE, PAGES = 2_000_000, 4096, 4_000_000  # the fake POSIX readings
PEAK_B, PHYS_B = 3 * GB, 16 * GB  # the fake Win32 readings


def _posix_present(mp, m, platform: str):
    import types

    fake = types.SimpleNamespace(RUSAGE_SELF=0, getrusage=lambda who: types.SimpleNamespace(ru_maxrss=RSS_KB))
    mp.setattr(m.sys, "platform", platform)
    mp.setitem(sys.modules, "resource", fake)
    mp.setattr(m.os, "sysconf", lambda name: {"SC_PAGE_SIZE": PAGE, "SC_PHYS_PAGES": PAGES}[name], raising=False)


def _posix_absent(mp, m, platform: str):
    mp.setattr(m.sys, "platform", platform)
    mp.setitem(sys.modules, "resource", None)  # `import resource` -> ImportError, as on Windows
    mp.delattr(m.os, "sysconf", raising=False)


class _FakeWinDLL:
    """`ctypes.WinDLL(name)` with the three calls machine.py makes, filling the structures it passes."""

    def __init__(self, name: str, ok: bool = True):
        self.name, self.ok = name, ok

    def __getattr__(self, fn):
        if fn == "GetCurrentProcess":
            f = lambda: 1  # noqa: E731
        elif fn == "GetProcessMemoryInfo":
            def f(handle, ref, cb):
                ref._obj.PeakWorkingSetSize = PEAK_B
                return int(self.ok)
        elif fn == "GlobalMemoryStatusEx":
            def f(ref):
                ref._obj.ullTotalPhys = PHYS_B
                return int(self.ok)
        else:
            raise AttributeError(fn)
        setattr(self, fn, f)
        return f


def _win32_present(mp, m, ok: bool = True):
    import ctypes

    mp.setattr(m.sys, "platform", "win32")
    mp.setattr(ctypes, "WinDLL", lambda name: _FakeWinDLL(name, ok), raising=False)
    mp.setattr(ctypes, "get_last_error", lambda: 5, raising=False)
    # the Win32 branch reads neither: they are removed, so a branch that fell through to them would fail here
    mp.setitem(sys.modules, "resource", None)
    mp.delattr(m.os, "sysconf", raising=False)


def _win32_absent(mp, m):
    import ctypes

    mp.setattr(m.sys, "platform", "win32")
    mp.delattr(ctypes, "WinDLL", raising=False)  # what a host without the Win32 API has (Lib/ctypes: nt only)


def _readings(m):
    return m.ram_gb(), m.peak_rss_gb()


def check_posix_reads(m, platform: str) -> bool:
    with pytest.MonkeyPatch.context() as mp:
        _posix_present(mp, m, platform)
        (ram, why), (peak, pwhy) = _readings(m)
    want_peak = RSS_KB / GB if platform == "darwin" else RSS_KB * 1024 / GB  # bytes on macOS, KiB on Linux
    return why is None and pwhy is None and ram == PAGE * PAGES / GB and peak == want_peak


def check_posix_unavailable(m) -> bool:
    with pytest.MonkeyPatch.context() as mp:
        _posix_absent(mp, m, "linux")
        (ram, why), (peak, pwhy) = _readings(m)
        rec, desc = m.as_record(), m.describe()
    return (ram is None and peak is None and why.startswith("unavailable on linux")
            and pwhy.startswith("unavailable on linux") and rec["ram_gb"] is None and "unavailable" in desc)


def check_win32_reads(m) -> bool:
    with pytest.MonkeyPatch.context() as mp:
        _win32_present(mp, m)
        (ram, why), (peak, pwhy) = _readings(m)
    return why is None and pwhy is None and ram == PHYS_B / GB and peak == PEAK_B / GB


def check_win32_unavailable(m) -> bool:
    with pytest.MonkeyPatch.context() as mp:
        _win32_absent(mp, m)
        (ram, why), (peak, pwhy) = _readings(m)
    ok = ram is None and peak is None and why.startswith("unavailable on win32") and pwhy.startswith("unavailable on win32")
    with pytest.MonkeyPatch.context() as mp:  # the API present but failing (a FALSE return): unavailable, not a crash
        _win32_present(mp, m, ok=False)
        (ram, why), (peak, pwhy) = _readings(m)
    return ok and ram is None and peak is None and "unavailable on win32" in why and "unavailable on win32" in pwhy


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_machine_posix_branch_reads_resource_and_sysconf(platform):
    assert check_posix_reads(load("machine"), platform)


def test_machine_posix_branch_unavailable_without_resource_and_sysconf():
    """The POSIX branch forced, its calls removed (a POSIX host without them): every reading says why."""
    assert check_posix_unavailable(load("machine"))


def test_machine_win32_branch_reads_the_win32_api():
    """The Win32 branch forced on any host, the Win32 calls faked with known structures."""
    assert check_win32_reads(load("machine"))


def test_machine_win32_branch_unavailable_without_the_win32_api():
    """The Win32 branch forced with `ctypes.WinDLL` removed (or failing), on any host, Windows included."""
    assert check_win32_unavailable(load("machine"))


def test_machine_reads_this_host():
    """The host's own branch, not forced: a real reading on Linux, macOS and Windows."""
    m = load("machine")
    (ram, why), (peak, pwhy) = _readings(m)
    if sys.platform.startswith("linux") or sys.platform in ("darwin", "win32"):
        assert ram and ram > 0.5 and why is None and peak and peak > 0.01 and pwhy is None


# each mutant of machine.py must turn at least one of the checks above RED (the checks see the branch they claim)
MACHINE_MUTANTS = {
    "the branch selector inverted": ('if sys.platform == "win32":', 'if sys.platform != "win32":'),
    "the Win32 peak never read": ("return _windows_peak() / GB, None", 'return None, "unavailable on win32 (mutant)"'),
    "the Win32 RAM never read": ("return _windows_ram() / GB, None", 'return None, "unavailable on win32 (mutant)"'),
    "the macOS unit dropped": ('peak / GB if sys.platform == "darwin" else peak * 1024 / GB', "peak * 1024 / GB"),
    "a missing call not caught": ("except (ImportError, AttributeError, OSError, ValueError) as e:",
                                  "except (ImportError, OSError, ValueError) as e:"),
    "a failed Win32 call not refused": ("if not psapi.GetProcessMemoryInfo(", "if False and psapi.GetProcessMemoryInfo("),
}
CHECKS = {"posix linux": lambda m: check_posix_reads(m, "linux"), "posix darwin": lambda m: check_posix_reads(m, "darwin"),
          "posix unavailable": check_posix_unavailable, "win32 reads": check_win32_reads,
          "win32 unavailable": check_win32_unavailable}


def _mutant(old: str, new: str):
    import types

    src = (EXAMPLE / "machine.py").read_text(encoding="utf-8")
    assert src.count(old) >= 1, old
    mod = types.ModuleType("demo_machine_mutant")
    exec(compile(src.replace(old, new), "machine_mutant.py", "exec"), mod.__dict__)
    return mod


@pytest.mark.parametrize("mutant", sorted(MACHINE_MUTANTS))
def test_machine_mutants_are_caught(mutant):
    m = _mutant(*MACHINE_MUTANTS[mutant])
    red = []
    for name, chk in CHECKS.items():
        try:
            if not chk(m):
                red.append(name)
        except Exception:  # noqa: BLE001 -- a check that crashes on the mutant is RED too
            red.append(name)
    print(f"[mutant] {mutant}: RED in {red}")
    assert red, f"no check sees the mutant {mutant!r}"


def test_machine_unmutated_passes_every_check():
    m = load("machine")
    assert all(chk(m) for chk in CHECKS.values())


# ------------------------------------------------------------------------------------------------- align.py
def kernel(row):
    return row["a"] * 10.0 + row["b"]


def frames():
    inputs = pd.DataFrame({"trip_id": [10, 11, 12, 13, 14], "a": [1.0, 2.0, 3.0, 4.0, 5.0],
                           "b": [0.5, -0.0, 7.0, 1.0, 2.0]})
    res = pd.DataFrame({"trip_id": inputs["trip_id"], "k": [kernel(r) for r in inputs.to_dict("records")]})
    return inputs, res.iloc[[3, 0, 4, 2, 1]]  # an engine's order


def test_align_attach_by_id_belongs_and_positional_does_not():
    a = load("align")
    inputs, res = frames()
    ok, bad = a.belongs(a.attach(inputs, res), kernel, ["a", "b"], "k")
    assert ok and bad == []
    ok, bad = a.belongs(a.positional(inputs, res), kernel, ["a", "b"], "k")  # control: RED
    assert not ok and bad
    ctl = a.permutation_control(inputs, res, kernel, ["a", "b"], "k")
    assert ctl["by_id_holds"] and not ctl["positional_holds"] and ctl["positional_rows_differ"] == 5


def test_align_refuses_a_missing_or_repeated_id():
    a = load("align")
    inputs, res = frames()
    with pytest.raises(a.AlignmentError):
        a.attach(inputs, res.iloc[1:])
    with pytest.raises(a.AlignmentError):
        a.attach(inputs, pd.concat([res, res.iloc[:1]]))


def test_align_compares_float_bits():
    a = load("align")
    assert a.same_cell(0.0, 0.0) and not a.same_cell(-0.0, 0.0) and a.same_cell(float("nan"), None)
    assert not a.same_cell("x", None) and a.same_cell(None, None)


# ------------------------------------------------------------------------------------------------- props.py
def test_props_records_and_refuses_a_failed_property_or_a_green_control(tmp_path):
    p = load("props")
    r = p.Recorder("t.ipynb", tmp_path / "p.jsonl")
    r.record("twin_equals_python", "pandas", holds=True, observed={}, control="c", control_holds=False,
             control_observed={})
    with pytest.raises(p.PropertyFailed):
        r.record("raise_refuses", "pandas", holds=False, observed={}, control="c", control_holds=False,
                 control_observed={})
    with pytest.raises(p.PropertyFailed):  # a control that stays GREEN proves nothing
        r.record("raise_refuses", "polars", holds=True, observed={}, control="c", control_holds=True,
                 control_observed={})
    assert len((tmp_path / "p.jsonl").read_text(encoding="utf-8").splitlines()) == 3
