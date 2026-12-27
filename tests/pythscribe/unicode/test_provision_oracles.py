"""The pinned oracles the pip gate provisions (spec 25-09-26-lib-full-unicode-strings, validation "Required oracles";
review r1 B2 + D1): the JS hosts Bun / Deno (required hosts of the SPOT / PBT / S19d rows) and CPython 3.10-3.13 + the
exact 3.14.7 (the per-minor divergence lists). scripts/provision_oracles.py is the ONE authority that pins and
provisions them; scripts/pip_suite_gate.sh (release.sh Phase 6 and the public CI alike) runs it, prepends the hosts,
exports PYTHSCRIBE_ORACLE_ROOT and `--verify`s before pytest; _oracle refuses a host or an interpreter at another
version. Every check below has its paired negative control, offline (a fake fetch serving a locally built archive; no
network in this file).
"""
from __future__ import annotations

import hashlib
import io
import re
import tarfile
import zipfile
from pathlib import Path

import pytest

import _oracle as O

JS = O.ORACLES
GATE = O.REPO / "scripts" / "pip_suite_gate.sh"
PLATFORMS = ("linux-x86_64", "linux-aarch64", "macos-x86_64", "macos-aarch64", "windows-x86_64")


def test_pins_are_the_measured_versions_with_a_checksum_per_platform():
    """The pins are the versions D-S8 was measured on, and every release platform has an asset + a sha256."""
    assert JS.PINS == {"bun": "1.3.14", "deno": "2.9.5"}
    for host in JS.PINS:
        for key in PLATFORMS:
            asset, sha = JS.ASSETS[(host, key)]
            assert asset.endswith(".zip") and re.fullmatch(r"[0-9a-f]{64}", sha), (host, key)
    assert JS.platform_key("Linux", "x86_64") == "linux-x86_64" and JS.platform_key("Darwin", "arm64") == "macos-aarch64"
    assert JS.platform_key("Windows", "AMD64") == "windows-x86_64"
    with pytest.raises(JS.ProvisionError):
        JS.platform_key("Windows", "ARM64")


def test_parse_version():
    assert JS.parse_version("bun", "1.3.14\n") == "1.3.14"
    assert JS.parse_version("deno", "deno 2.9.5 (stable, release, x86_64-pc-windows-msvc)\nv8 15.0\n") == "2.9.5"
    assert JS.parse_version("bun", "") is None and JS.parse_version("deno", "Deno 2.9.5") is None
    assert JS.parse_version("bun", "1.3.14-canary\n") is None


# ------------------------------------------------------------------ provision(): a fake release, served offline
KEY = "linux-x86_64"


def _release(tmp_path, monkeypatch, host="bun", payload=b"GOOD", sha=None):
    """Build a fake `host` archive in the real asset's layout, re-pin its sha (unless `sha` is given), and return a
    counting fetch that serves it."""
    asset, _ = JS.ASSETS[(host, KEY)]
    src = tmp_path / "release" / "r.zip"
    src.parent.mkdir(parents=True, exist_ok=True)
    member = f"{asset[:-4]}/{host}" if host == "bun" else host
    with zipfile.ZipFile(src, "w") as z:
        z.writestr("README.txt", "x")
        z.writestr(member, payload)
    monkeypatch.setitem(JS.ASSETS, (host, KEY), (asset, sha or hashlib.sha256(src.read_bytes()).hexdigest()))
    calls = []

    def fetch(url, dest):
        calls.append(url)
        Path(dest).write_bytes(src.read_bytes())
    return fetch, calls


def _version_of(host, exe):
    """The fake build reports the pinned version iff its bytes are GOOD (b'OLD' reports the previous release)."""
    data = Path(exe).read_bytes()
    return JS.PINS[host] if data == b"GOOD" else ("1.3.13" if data == b"OLD" else None)


def test_provision_publishes_then_reuses(tmp_path, monkeypatch):
    fetch, calls = _release(tmp_path, monkeypatch)
    venv = tmp_path / "venv"
    exe = JS.provision(venv, "bun", key=KEY, fetch=fetch, version_of=_version_of)
    assert exe == venv / "jshosts" / "bun" / "bun" and exe.read_bytes() == b"GOOD"
    assert calls == ["https://github.com/oven-sh/bun/releases/download/bun-v1.3.14/bun-linux-x64.zip"]
    assert JS.provision(venv, "bun", key=KEY, fetch=fetch, version_of=_version_of) == exe and len(calls) == 1
    assert sorted(p.name for p in (venv / "jshosts").iterdir()) == ["bun"], "a staging dir was left behind"


def test_checksum_mutant_is_red(tmp_path, monkeypatch):
    """CONTROL (tampered / wrong archive): an archive whose sha256 is not the pinned one is refused, nothing published."""
    fetch, _ = _release(tmp_path, monkeypatch, sha="0" * 64)
    venv = tmp_path / "venv"
    with pytest.raises(JS.ProvisionError, match="sha256"):
        JS.provision(venv, "bun", key=KEY, fetch=fetch, version_of=_version_of)
    assert not (venv / "jshosts" / "bun").exists() and list((venv / "jshosts").iterdir()) == []


def test_wrong_version_build_is_red_and_a_stale_install_is_replaced(tmp_path, monkeypatch):
    """CONTROL (another build): an archive whose executable reports another version is refused before publishing; and
    an install already present at another version is REPLACED by the pinned one, never reused."""
    fetch, _ = _release(tmp_path, monkeypatch, payload=b"OLD")
    venv = tmp_path / "venv"
    with pytest.raises(JS.ProvisionError, match="1.3.13"):
        JS.provision(venv, "bun", key=KEY, fetch=fetch, version_of=_version_of)
    assert not (venv / "jshosts" / "bun").exists()
    stale = venv / "jshosts" / "bun" / "bun"
    stale.parent.mkdir(parents=True, exist_ok=True)
    stale.write_bytes(b"OLD")
    fetch, calls = _release(tmp_path, monkeypatch)
    assert JS.provision(venv, "bun", key=KEY, fetch=fetch, version_of=_version_of).read_bytes() == b"GOOD"
    assert len(calls) == 1


def test_deno_layout_is_a_root_member(tmp_path, monkeypatch):
    fetch, _ = _release(tmp_path, monkeypatch, host="deno")
    exe = JS.provision(tmp_path / "venv", "deno", key=KEY, fetch=fetch, version_of=_version_of)
    assert exe.name == "deno" and exe.read_bytes() == b"GOOD"


def _cpython_version_of(exe):
    """A fake interpreter "reports" the patch written in it (b'3.12.14'), or None when unreadable."""
    try:
        return Path(exe).read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def _fake_cpythons(root, skip=(), versions=None):
    for minor, want in JS.CPYTHON_PINS.items():
        if minor in skip:
            continue
        exe = JS.cpython_exe(root, minor, KEY)
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.write_text((versions or {}).get(minor, want), encoding="utf-8")


# ------------------------------------------------------------------ verify(): what PATH resolves
def test_verify_accepts_only_the_pinned_builds(tmp_path):
    """GREEN: PATH resolves both hosts to $VENV/jshosts at the pinned versions. CONTROLS (each RED): a host missing
    from PATH; PATH resolving an AMBIENT build first (the pinned dir not prepended); the pinned path at another
    version."""
    venv = tmp_path / "venv"
    pinned = {h: venv / "jshosts" / h / h for h in JS.PINS}
    ambient = {h: tmp_path / "ambient" / h for h in JS.PINS}
    for p in [*pinned.values(), *ambient.values()]:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"GOOD")
    _fake_cpythons(venv / "oracles")
    kw = dict(key=KEY, version_of=_version_of, cpython_version_of=_cpython_version_of)
    ok = JS.verify(venv, which=lambda h: str(pinned[h]), **kw)
    assert ok == []
    missing = JS.verify(venv, which=lambda h: None if h == "deno" else str(pinned[h]), **kw)
    assert len(missing) == 1 and "`deno` is not on PATH" in missing[0]
    amb = JS.verify(venv, which=lambda h: str(ambient[h]), **kw)
    assert len(amb) == 2 and all("not the pinned build" in p for p in amb)
    pinned["bun"].write_bytes(b"OLD")
    old = JS.verify(venv, which=lambda h: str(pinned[h]), **kw)
    assert old == [f"{pinned['bun']} reports version '1.3.13', not the pinned 1.3.14"]


# ------------------------------------------------------------------ _oracle.host_cmd's own check
def test_oracle_refuses_a_host_at_another_version(tmp_path, monkeypatch):
    """CONTROL: the harness's required-host predicate names an absent host and a Bun at another version (a host the
    strict-xfail rows were not measured on); the pinned version passes."""
    fake = str(tmp_path / "bun-old")
    monkeypatch.setattr(JS, "installed_version", lambda host, exe: "1.3.13" if exe == fake else JS.PINS[host])
    O.host_version.cache_clear()
    try:
        assert "not the pinned 1.3.14" in O.host_problem("bun", fake)
        assert O.host_problem("bun", str(tmp_path / "bun-new")) is None
        assert "not on PATH" in O.host_problem("deno", None)
        assert O.host_problem("node", str(tmp_path / "node")) is None      # node is not version-pinned here
    finally:
        O.host_version.cache_clear()


# ------------------------------------------------------------------ the pip gate runs it (the ONE authority)
def wiring_problems(text: str) -> list[str]:
    """pip_suite_gate.sh must (1) provision in the full-run path, (2) prepend both hosts to PATH and (3) --verify them
    BEFORE the pytest gate line, outside any FAST-only branch."""
    probs = []
    lines = text.splitlines()
    try:
        fast_else = next(i for i, ln in enumerate(lines) if ln.startswith("else") and i > 0
                         and any("PIP_GATE_FAST" in x for x in lines[max(0, i - 6):i]))
        fast_fi = next(i for i in range(fast_else, len(lines)) if lines[i] == "fi")
    except StopIteration:
        return ["the FAST/full branch of the gate was not found"]
    prov = [i for i, ln in enumerate(lines) if '"$VPY" scripts/provision_oracles.py' in ln and "--verify" not in ln
            and not ln.lstrip().startswith("#")]
    if not any(fast_else < i < fast_fi for i in prov):
        probs.append("provision_oracles.py is not run in the full-run branch")
    pytest_line = next((i for i, ln in enumerate(lines) if ln.startswith("gate pip-suite-pytest")), None)
    if pytest_line is None:
        return probs + ["the `gate pip-suite-pytest` line was not found"]
    ver = [i for i, ln in enumerate(lines) if '"$VPY" scripts/provision_oracles.py' in ln and "--verify" in ln
           and not ln.lstrip().startswith("#")]
    if not any(fast_fi < i < pytest_line for i in ver):
        probs.append("provision_oracles.py --verify does not run (in both modes) before the pytest gate line")
    pre = [i for i, ln in enumerate(lines) if re.search(r'for _host in bun deno; do export PATH=.*jshosts', ln)]
    if not any(fast_fi < i < min(ver or [pytest_line]) for i in pre):
        probs.append("the pinned hosts are not prepended to PATH before --verify")
    exp = [i for i, ln in enumerate(lines) if re.match(r'export PYTHSCRIBE_ORACLE_ROOT=.*\$VENV/oracles', ln)]
    if not any(fast_fi < i < min(ver or [pytest_line]) for i in exp):
        probs.append("PYTHSCRIBE_ORACLE_ROOT=$VENV/oracles is not exported (in both modes) before --verify")
    return probs


def test_pip_gate_provisions_and_verifies_the_hosts():
    assert wiring_problems(GATE.read_text(encoding="utf-8")) == []


@pytest.mark.parametrize("drop", ["provision", "verify", "prepend", "export"])
def test_pip_gate_wiring_mutants_are_red(drop):
    """CONTROL (the B2 regression): a gate copy that no longer provisions, no longer verifies, or no longer prepends the
    pinned hosts, or no longer exports the CPython oracle root, is RED (the r1 tree had none of them)."""
    text = GATE.read_text(encoding="utf-8")
    pat = {"provision": r'^  "\$VPY" scripts/provision_oracles\.py --venv [^\n]*\n',
           "verify": r'^"\$VPY" scripts/provision_oracles\.py [^\n]*--verify[^\n]*\n(?:  \|\|[^\n]*\n)?',
           "prepend": r'^for _host in bun deno;[^\n]*\n',
           "export": r'^export PYTHSCRIBE_ORACLE_ROOT=[^\n]*\n'}[drop]
    mutant, n = re.subn(pat, "", text, flags=re.M)
    assert n == 1, f"mutant site for {drop} not found"
    assert wiring_problems(mutant), drop


# ------------------------------------------------------------------ CPython: provision_cpython / verify / _oracle
def test_cpython_pins_are_one_release_with_a_checksum_per_platform():
    """Every supported minor + the pin 3.14.7, one python-build-standalone release, a published sha256 for each of the
    five release platforms; the 3.14 pin IS the semantics pin."""
    assert set(JS.CPYTHON_PINS) == set(O.PIN.SEMANTICS_MINORS) | {"3.14"}
    assert JS.CPYTHON_PINS["3.14"] == O.PIN.SEMANTICS_PIN["python"] == "3.14.7"
    assert all(v.startswith(m + ".") for m, v in JS.CPYTHON_PINS.items())
    for minor in JS.CPYTHON_PINS:
        for key in PLATFORMS:
            assert re.fullmatch(r"[0-9a-f]{64}", JS.CPYTHON_SHA256[(minor, key)]), (minor, key)
    assert JS.cpython_asset("3.14", "linux-x86_64") == "cpython-3.14.7+20260929-x86_64-unknown-linux-gnu-install_only.tar.gz"


def _pbs_release(tmp_path, monkeypatch, minor="3.12", reported=None, sha=None):
    """A fake install_only archive in the real layout (`python/bin/python3`), re-pinned (unless `sha` is given)."""
    asset = JS.cpython_asset(minor, KEY)
    src = tmp_path / "pbs" / "r.tgz"          # short: Windows caps a path at 260 characters
    src.parent.mkdir(parents=True, exist_ok=True)
    data = (reported or JS.CPYTHON_PINS[minor]).encode()
    with tarfile.open(src, "w:gz") as t:
        for name, payload in (("python/bin/python3", data), ("python/lib/marker", b"x")):
            ti = tarfile.TarInfo(name)
            ti.size, ti.mode = len(payload), 0o755
            t.addfile(ti, io.BytesIO(payload))
    monkeypatch.setitem(JS.CPYTHON_SHA256, (minor, KEY), sha or hashlib.sha256(src.read_bytes()).hexdigest())
    calls = []

    def fetch(url, dest):
        calls.append(url)
        Path(dest).write_bytes(src.read_bytes())
    return fetch, calls


def test_provision_cpython_publishes_then_reuses(tmp_path, monkeypatch):
    fetch, calls = _pbs_release(tmp_path, monkeypatch)
    venv = tmp_path / "venv"
    exe = JS.provision_cpython(venv, "3.12", key=KEY, fetch=fetch, version_of=_cpython_version_of)
    assert exe == venv / "oracles" / "cpython-3.12" / "bin" / "python3" and _cpython_version_of(exe) == "3.12.14"
    assert calls == ["https://github.com/astral-sh/python-build-standalone/releases/download/20260929/"
                     "cpython-3.12.14+20260929-x86_64-unknown-linux-gnu-install_only.tar.gz"]
    assert JS.provision_cpython(venv, "3.12", key=KEY, fetch=fetch, version_of=_cpython_version_of) == exe
    assert len(calls) == 1
    assert sorted(p.name for p in (venv / "oracles").iterdir()) == ["cpython-3.12"], "a staging dir was left behind"


def test_only_cpython_fetches_that_one_and_nothing_else(tmp_path, monkeypatch):
    fetched = []
    monkeypatch.setattr(JS, "platform_key", lambda: KEY)
    monkeypatch.setattr(JS, "provision", lambda venv, host, **kw: fetched.append(host))
    monkeypatch.setattr(JS, "provision_cpython", lambda venv, minor, **kw: fetched.append(minor))
    assert JS.main(["--venv", str(tmp_path), "--only-cpython", "3.14"]) == 0 and fetched == ["3.14"]
    fetched.clear()
    assert JS.main(["--venv", str(tmp_path)]) == 0 and fetched == [*JS.PINS, *JS.CPYTHON_PINS]


def test_cpython_checksum_mutant_is_red(tmp_path, monkeypatch):
    """CONTROL (bad checksum): an archive whose sha256 is not the release's is refused, nothing published."""
    fetch, _ = _pbs_release(tmp_path, monkeypatch, sha="0" * 64)
    venv = tmp_path / "venv"
    with pytest.raises(JS.ProvisionError, match="sha256"):
        JS.provision_cpython(venv, "3.12", key=KEY, fetch=fetch, version_of=_cpython_version_of)
    assert list((venv / "oracles").iterdir()) == []


def test_cpython_wrong_version_mutant_is_red_and_a_stale_one_is_replaced(tmp_path, monkeypatch):
    """CONTROL (wrong version): an archive whose interpreter reports another patch is refused before publishing; an
    install already present at another patch is REPLACED, never reused."""
    fetch, _ = _pbs_release(tmp_path, monkeypatch, reported="3.12.10")
    venv = tmp_path / "venv"
    with pytest.raises(JS.ProvisionError, match="'3.12.10', not the pinned 3.12.14"):
        JS.provision_cpython(venv, "3.12", key=KEY, fetch=fetch, version_of=_cpython_version_of)
    assert list((venv / "oracles").iterdir()) == []
    _fake_cpythons(venv / "oracles", versions={"3.12": "3.12.10"})
    fetch, calls = _pbs_release(tmp_path, monkeypatch)
    exe = JS.provision_cpython(venv, "3.12", key=KEY, fetch=fetch, version_of=_cpython_version_of)
    assert _cpython_version_of(exe) == "3.12.14" and len(calls) == 1


def test_verify_refuses_a_missing_or_wrong_cpython(tmp_path):
    """CONTROLS (missing interpreter; wrong version) on --verify's CPython leg; GREEN with all five at their pins."""
    venv = tmp_path / "venv"
    hosts = {h: venv / "jshosts" / h / h for h in JS.PINS}
    for p in hosts.values():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"GOOD")
    kw = dict(key=KEY, which=lambda h: str(hosts[h]), version_of=_version_of, cpython_version_of=_cpython_version_of)
    _fake_cpythons(venv / "oracles", skip=("3.10",), versions={"3.13": "3.13.14"})
    probs = JS.verify(venv, **kw)
    assert len(probs) == 2
    assert probs[0].startswith("CPython 3.10.21 is missing")
    assert "reports CPython '3.13.14', not the pinned 3.13.15" in probs[1]
    _fake_cpythons(venv / "oracles")
    assert JS.verify(venv, **kw) == []


def test_oracle_refuses_an_unpinned_interpreter(tmp_path, monkeypatch):
    """CONTROL (_oracle): under PYTHSCRIBE_ORACLE_ROOT only the provisioned interpreter is a candidate, and an
    interpreter at another patch is refused (the pre-D1 rule -- "any patch of an older minor" -- accepted it)."""
    root = tmp_path / "oracles"
    monkeypatch.setenv(JS.ORACLE_ROOT_ENV, str(root))
    cand = O.interpreter_candidates("3.12")
    assert cand == [(str(JS.cpython_exe(root, "3.12")),)]
    probes = {"3.12.14": "3.12.14", "3.12.10": "3.12.10"}
    for got, expect_ok in (("3.12.14", True), ("3.12.10", False), (None, False)):
        monkeypatch.setattr(O, "_probe", lambda c, got=got: probes.get(got))
        assert (O.find_interpreter("3.12") is not None) == expect_ok, got
    monkeypatch.setattr(O, "_probe", lambda c: "3.12.14")
    assert O.find_interpreter("3.9") is None, "a minor with no pin has no oracle"


def staging_overhead(root: Path, dest: Path) -> int:
    """How many characters the staged archive path adds to the oracle root."""
    return len(str(dest)) - len(str(root))


def test_staged_archive_path_is_short(tmp_path, monkeypatch):
    """Windows caps a path at 260 characters: the staged archive must not carry the 70-character asset name (it
    crossed the cap under pytest's basetemp: `[Errno 2] No such file or directory`). CONTROL: the asset-named form
    (the pre-fix staging) is over the bound."""
    fetch, _ = _pbs_release(tmp_path, monkeypatch)
    seen = []

    def spy(url, dest):
        seen.append(Path(dest))
        fetch(url, dest)
    venv = tmp_path / "venv"
    JS.provision_cpython(venv, "3.12", key=KEY, fetch=spy, version_of=_cpython_version_of)
    root = venv / "oracles"
    assert staging_overhead(root, seen[0]) <= 24, seen[0]
    asset_named = seen[0].parent / JS.cpython_asset("3.12", KEY)
    assert staging_overhead(root, asset_named) > 24


# ------------------------------------------------------------------ review r2 SF-1: transport retries, never sha retries
def _flaky(fetch, failures):
    """A fetch that raises `failures` times (a transient reset), then serves."""
    calls = []

    def f(url, dest):
        calls.append(url)
        if len(calls) <= failures:
            raise ConnectionResetError("transient reset")
        fetch(url, dest)
    return f, calls


def test_a_transient_fetch_failure_is_retried(tmp_path, monkeypatch):
    """One reset, then the bytes: provisioning succeeds on the 2nd attempt (r2 SF-1: before, one reset = RED gate)."""
    monkeypatch.setattr(JS, "_sleep", lambda s: None)
    fetch, _ = _pbs_release(tmp_path, monkeypatch)
    flaky, calls = _flaky(fetch, 1)
    exe = JS.provision_cpython(tmp_path / "venv", "3.12", key=KEY, fetch=flaky, version_of=_cpython_version_of)
    assert _cpython_version_of(exe) == "3.12.14" and len(calls) == 2


def test_retries_are_bounded_and_loud(tmp_path, monkeypatch):
    """CONTROL (unbounded / silent retry): a transport that never recovers fails after exactly FETCH_ATTEMPTS calls,
    loudly, with nothing published."""
    slept = []
    monkeypatch.setattr(JS, "_sleep", slept.append)
    fetch, _ = _pbs_release(tmp_path, monkeypatch)
    flaky, calls = _flaky(fetch, 99)
    venv = tmp_path / "venv"
    with pytest.raises(JS.ProvisionError, match=f"after {JS.FETCH_ATTEMPTS} attempts: transient reset"):
        JS.provision_cpython(venv, "3.12", key=KEY, fetch=flaky, version_of=_cpython_version_of)
    assert len(calls) == JS.FETCH_ATTEMPTS == 3 and slept == list(JS.FETCH_BACKOFF)
    assert list((venv / "oracles").iterdir()) == []


def test_a_checksum_mismatch_is_never_retried(tmp_path, monkeypatch):
    """CONTROL (retry-on-mismatch): bytes that do not match the pin are refused on the FIRST attempt -- a fetch that
    would serve the right bytes on a 2nd call is never asked again (the sha check stays unconditional)."""
    monkeypatch.setattr(JS, "_sleep", lambda s: None)
    good, _ = _pbs_release(tmp_path, monkeypatch)
    calls = []

    def bad_then_good(url, dest):
        calls.append(url)
        if len(calls) == 1:
            Path(dest).write_bytes(b"not the pinned archive")
        else:
            good(url, dest)
    with pytest.raises(JS.ProvisionError, match="sha256"):
        JS.provision_cpython(tmp_path / "venv", "3.12", key=KEY, fetch=bad_then_good, version_of=_cpython_version_of)
    assert len(calls) == 1


# ------------------------------------------------------------------ review r2 SF-2: the extracted tree's path budget
WIN = "windows-x86_64"


def _win_release(tmp_path, monkeypatch, member_len):
    """A fake Windows install_only archive (`python/python.exe`) with one member `member_len` characters long."""
    asset = JS.cpython_asset("3.12", WIN)
    src = tmp_path / "pbs" / "w.tgz"
    src.parent.mkdir(parents=True, exist_ok=True)
    long_name = "python/Lib/" + "a" * (member_len - len("python/Lib/"))
    with tarfile.open(src, "w:gz") as t:
        for name, payload in (("python/python.exe", b"3.12.14"), (long_name, b"x")):
            ti = tarfile.TarInfo(name)
            ti.size, ti.mode = len(payload), 0o755
            t.addfile(ti, io.BytesIO(payload))
    monkeypatch.setitem(JS.CPYTHON_SHA256, ("3.12", WIN), hashlib.sha256(src.read_bytes()).hexdigest())
    return lambda url, dest: Path(dest).write_bytes(src.read_bytes()), asset


def test_a_tree_over_the_windows_path_limit_is_refused_up_front(tmp_path, monkeypatch):
    """A member that cannot fit under the venv on Windows is refused BEFORE extraction with a message naming the
    overrun (r2 SF-2: before, tarfile raised a bare OSError traceback deep in extractall)."""
    venv = tmp_path / "venv"
    budget = JS.WIN_PATH_LIMIT - len(str(venv / "oracles" / ".sXXXXXXXX" / "x")) - 1
    fetch, _ = _win_release(tmp_path, monkeypatch, budget + 10)
    with pytest.raises(JS.ProvisionError, match=r"too long by \d+ characters -- use a shorter PIP_GATE_VENV"):
        JS.provision_cpython(venv, "3.12", key=WIN, fetch=fetch, version_of=_cpython_version_of)
    assert [p.name for p in (venv / "oracles").iterdir()] == []


def test_path_budget_controls():
    """CONTROLS: the budget is Windows-only (a Linux key never refuses), a tree that fits is accepted, and the
    published dir counts as well as the stage."""
    root = Path("C:/v/oracles")
    stage_x, final = root / ".s12345678" / "x", root / "cpython-3.12"
    fits = JS.WIN_PATH_LIMIT - len(str(stage_x)) - 1
    assert JS.path_budget_problem(fits, stage_x, final, WIN) is None
    assert "too long by 1 characters" in JS.path_budget_problem(fits + 1, stage_x, final, WIN)
    assert JS.path_budget_problem(fits + 500, stage_x, final, "linux-x86_64") is None
    deep_final = Path("C:/" + "d" * 200) / "cpython-3.12"
    assert JS.path_budget_problem(60, stage_x, deep_final, WIN)          # only the published dir is over


# ------------------------------------------------------------------ review r2 BL-1: an interpreter without filter="data"
def test_an_interpreter_without_the_data_filter_gets_a_message(tmp_path, monkeypatch):
    """A Python whose tarfile lacks `data_filter` (< 3.12 without the backport) is refused with a message naming its
    version and the fix, before any download (r2 BL-1: before, a TypeError traceback from extractall). CONTROL: with
    the filter present the same call provisions."""
    fetch, calls = _pbs_release(tmp_path, monkeypatch)
    monkeypatch.delattr(tarfile, "data_filter")
    with pytest.raises(JS.ProvisionError, match=r"needs a Python whose tarfile has filter='data'.*py -3\.14"):
        JS.provision_cpython(tmp_path / "venv", "3.12", key=KEY, fetch=fetch, version_of=_cpython_version_of)
    assert calls == []
    monkeypatch.undo()
    fetch, calls = _pbs_release(tmp_path, monkeypatch)
    assert JS.provision_cpython(tmp_path / "venv", "3.12", key=KEY, fetch=fetch, version_of=_cpython_version_of)


# ------------------------------------------------------------------ the older Nodes of tests/modname/run.mjs (#858)
def _node_release(tmp_path, monkeypatch, version="20.16.0", *, sha=None, reported=None):
    """A fake nodejs.org archive whose `bin/node` holds the version it reports."""
    src = tmp_path / "nd" / "n.tgz"
    src.parent.mkdir(parents=True, exist_ok=True)
    data = (reported or version).encode()
    with tarfile.open(src, "w:gz") as t:
        ti = tarfile.TarInfo(f"node-v{version}-linux-x64/bin/node")
        ti.size, ti.mode = len(data), 0o755
        t.addfile(ti, io.BytesIO(data))
    monkeypatch.setitem(JS.NODE_SHA256, (version, KEY), sha or hashlib.sha256(src.read_bytes()).hexdigest())
    calls = []

    def fetch(url, dest):
        calls.append(url)
        Path(dest).write_bytes(src.read_bytes())
    return fetch, calls


def _node_version_of(exe):
    return Path(exe).read_text()


def test_provision_node_publishes_then_reuses(tmp_path, monkeypatch):
    fetch, calls = _node_release(tmp_path, monkeypatch)
    venv = tmp_path / "venv"
    exe = JS.provision_node(venv, "20.16.0", key=KEY, fetch=fetch, version_of=_node_version_of)
    assert exe == venv / "nodes" / "node-20.16.0" / "node" and exe.read_text() == "20.16.0"
    assert calls == ["https://nodejs.org/dist/v20.16.0/node-v20.16.0-linux-x64.tar.gz"]
    assert JS.provision_node(venv, "20.16.0", key=KEY, fetch=fetch, version_of=_node_version_of) == exe
    assert len(calls) == 1 and [p.name for p in (venv / "nodes").iterdir()] == ["node-20.16.0"]
    assert set(JS.NODE_SHA256) == {(v, k) for v in JS.NODE_PINS for k in JS.NODE_ARCH}


def test_node_checksum_and_wrong_version_mutants_are_red(tmp_path, monkeypatch):
    """CONTROLS: an archive with another sha256, and one whose node reports another version: refused, nothing published."""
    venv = tmp_path / "venv"
    for kw, why in (({"sha": "0" * 64}, "sha256"), ({"reported": "20.15.1"}, "reports '20.15.1'")):
        fetch, _ = _node_release(tmp_path, monkeypatch, **kw)
        with pytest.raises(JS.ProvisionError, match=why):
            JS.provision_node(venv, "20.16.0", key=KEY, fetch=fetch, version_of=_node_version_of)
        assert list((venv / "nodes").iterdir()) == []
