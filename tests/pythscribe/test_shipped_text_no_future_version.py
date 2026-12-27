"""No shipped text names a later PythScribe version or an internal version label: a scan at the SINK.

Owner rule: nothing a user reads names a future version. The check reads what ships, not the sources that write it:

  * the release binary's bytes (`PYTHSCRIBE_PYTHS`, else `target/release/pyths`): every compiler diagnostic, the CLI's
    text, the codegen's inline runtime copies, generated `.d.ts` / code comments and the runtime it embeds;
  * every member of the runtime tarball `npm pack` makes of `runtime/` (`prepare_release_payloads.npm_pack`, the
    release step);
  * every member of the wheel `python -m build --wheel` makes of the clean tracked tree (the vendored runtime, the
    package's messages, README / METADATA, the bundled skills).

A match of any pattern in `PATTERNS` fails with the artifact, the member and the text around it. The controls plant
one label per pattern into a synthetic member, and one into a copy of each real artifact; each is RED. The forms the
patterns must not match (older and current PythScribe versions, the CPython oracle's version, third-party versions)
are pinned GREEN.
"""
from __future__ import annotations

import io
import os
import re
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

from conftest import REPO, gate

sys.path.insert(0, str(REPO / "scripts"))
import prepare_release_payloads as prep  # noqa: E402

CURRENT = "0.2.10"
# (id, regex over bytes, reason). The current release is 0.2.10; PythScribe's versions are 0.x.
PATTERNS = (
    ("P1", rb"pythscribe-v\d", "the internal future-version label"),
    ("P2", rb"\bv0\.2\.(?:1[1-9]|[2-9]\d|\d{3,})\b", "a PythScribe patch release after 0.2.10"),
    ("P3", rb"\bv0\.(?:[3-9]|[1-9]\d+)(?:\.[\dx]+)*\b", "a PythScribe minor release after 0.2"),
    ("P4", rb"\bv[1-9]\d*\.x\b", "an open major-line label (`v3.x`)"),
    ("P5", rb"(?i)\bpythscribe\s+v?(?:0\.2\.(?:1[1-9]|[2-9]\d)|0\.(?:[3-9]|[1-9]\d)|[1-9]\d*\.\d)",
     "PythScribe named with a later version, with or without `v`"),
    ("P6", rb"(?i)\bplanned\s+for\s+v?\d", "a release promise"),
)
_RX = tuple((pid, re.compile(rx)) for pid, rx, _ in PATTERNS)


def scan_bytes(artifact: str, member: str, data: bytes) -> list[tuple[str, str, str, str]]:
    hits = []
    for pid, rx in _RX:
        for m in rx.finditer(data):
            ctx = data[max(0, m.start() - 80): m.end() + 40].decode("utf-8", "replace")
            hits.append((pid, artifact, member, " ".join(ctx.split())))
    return hits


def scan_tgz(path: Path) -> tuple[int, list]:
    hits, n = [], 0
    with tarfile.open(path) as t:
        for m in t.getmembers():
            if m.isfile():
                n += 1
                hits += scan_bytes(path.name, m.name, t.extractfile(m).read())
    return n, hits


def scan_whl(path: Path) -> tuple[int, list]:
    hits, n = [], 0
    with zipfile.ZipFile(path) as z:
        for name in z.namelist():
            if not name.endswith("/"):
                n += 1
                hits += scan_bytes(path.name, name, z.read(name))
    return n, hits


def _fmt(hits) -> str:
    return "\n".join(f"{pid} {art}!{mem}: ...{ctx}..." for pid, art, mem, ctx in hits)


# --- the shipped artifacts ----------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def release_binary() -> Path:
    env = os.environ.get("PYTHSCRIBE_PYTHS")
    p = Path(env) if env else REPO / "target" / "release" / ("pyths.exe" if os.name == "nt" else "pyths")
    gate(p.is_file(), f"the release binary is not built ({p}); `cargo build --release -p pyths_cli`")
    return p


@pytest.fixture(scope="module")
def runtime_tarball(tmp_path_factory) -> Path:
    gate(bool(prep._npm()), "npm is required for `npm pack` of runtime/")
    return prep.npm_pack(prep.RUNTIME_DIR, tmp_path_factory.mktemp("rt"))


@pytest.fixture(scope="module")
def wheel(tmp_path_factory, clean_source_tree) -> Path:
    try:
        import build  # noqa: F401
    except ImportError:
        gate(False, "the `build` package is required to build the wheel (`pip install build`)")
    out = tmp_path_factory.mktemp("whl")
    p = subprocess.run([sys.executable, "-m", "build", "--wheel", "--outdir", str(out), str(clean_source_tree)],
                       capture_output=True, text=True, check=False, cwd=str(clean_source_tree))
    gate(p.returncode == 0, f"python -m build --wheel failed: {p.stderr[-2000:]}")
    [whl] = out.glob("*.whl")
    return whl


def test_release_binary_names_no_future_version(release_binary):
    data = release_binary.read_bytes()
    assert len(data) > 1_000_000, "the release binary is too small to be the shipped compiler"
    assert b"is not supported in PythScribe v" + CURRENT.encode() in data, "the binary carries no boundary refusal text"
    hits = scan_bytes(release_binary.name, "-", data)
    assert hits == [], _fmt(hits)


def test_runtime_package_names_no_future_version(runtime_tarball):
    n, hits = scan_tgz(runtime_tarball)
    assert n > 50, f"the runtime tarball holds only {n} files"
    assert hits == [], _fmt(hits)


def test_python_package_names_no_future_version(wheel):
    n, hits = scan_whl(wheel)
    assert n > 100, f"the wheel holds only {n} files"
    assert hits == [], _fmt(hits)


# --- paired controls ----------------------------------------------------------------------------------------------
PLANTED = {
    "P1": b"(not supported yet, pythscribe-v3.x)",
    "P2": b"(pandas 3.1 support is v0.2.11)",
    "P3": b"not in this release (v0.3)",
    "P4": b"widening it is the v3.x path",
    "P5": b"arrives in PythScribe 0.3",
    "P6": b"(boundary:x; planned for 1.0)",
}
GREEN = (
    b"is not supported in PythScribe v0.2.10 (boundary:x; see the coverage policy in docs/known-limitations.md)",
    b"// F5 (v0.2.4): same int-or-None", b"Objects/dictobject.c (v3.14.7)", b"musl, v1.2.5",
    b"Apache License v2.0", b"futures-util-0.3.31/src/lib.rs", b"pyths-0.2.5-array-v2",
    b"could change in a future version", b"PythScribe 0.2.10",
)


def test_every_pattern_has_a_reason_and_a_planted_label():
    assert [p for p, _, _ in PATTERNS] == list(PLANTED)
    assert all(len(reason) > 10 for _, _, reason in PATTERNS)


@pytest.mark.parametrize("pid", list(PLANTED))
def test_control_each_planted_label_is_red_by_its_own_pattern(pid):
    hits = scan_bytes("synthetic", "m", b"text before " + PLANTED[pid] + b" text after")
    assert pid in {h[0] for h in hits}, hits


@pytest.mark.parametrize("text", GREEN)
def test_control_current_past_and_third_party_versions_stay_green(text):
    assert scan_bytes("synthetic", "m", text) == []


def test_control_label_planted_in_a_copy_of_the_runtime_tarball_is_red(runtime_tarball, tmp_path):
    member = "package/src/stdlib/decimal.js"
    planted = tmp_path / runtime_tarball.name
    with tarfile.open(runtime_tarball) as src, tarfile.open(planted, "w:gz") as dst:
        names = [m.name for m in src.getmembers()]
        assert member in names
        for m in src.getmembers():
            data = src.extractfile(m).read() if m.isfile() else None
            if m.name == member:
                data += b"\n// (not supported yet, pythscribe-v3.x)\n"
                m.size = len(data)
            dst.addfile(m, io.BytesIO(data) if data is not None else None)
    _, hits = scan_tgz(planted)
    assert [(h[0], h[2]) for h in hits] == [("P1", member), ("P4", member)], _fmt(hits)


def test_control_label_planted_in_a_copy_of_the_wheel_is_red(wheel, tmp_path):
    member = "pythscribe/_launcher.py"
    planted = tmp_path / wheel.name
    with zipfile.ZipFile(wheel) as src, zipfile.ZipFile(planted, "w") as dst:
        assert member in src.namelist()
        for name in src.namelist():
            data = src.read(name)
            if name == member:
                data = data.replace(b'"not in this release"', b'"not in this release (v0.3)"', 1)
                assert b"(v0.3)" in data
            dst.writestr(name, data)
    _, hits = scan_whl(planted)
    assert [(h[0], h[2]) for h in hits] == [("P3", member)], _fmt(hits)


def test_control_label_planted_in_a_copy_of_the_release_binary_is_red(release_binary):
    data = release_binary.read_bytes()
    needle = b"see the coverage policy in docs/known-limitations.md"
    assert needle in data
    planted = data.replace(needle, b"planned for v0.2.11", 1)
    pids = sorted(h[0] for h in scan_bytes("pyths", "-", planted))
    assert pids == ["P2", "P6"], pids
