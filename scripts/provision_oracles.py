#!/usr/bin/env python3
"""provision_oracles.py -- the PINNED oracles of the pip gate that no CI image provides (spec
25-09-26-lib-full-unicode-strings, validation "Required oracles"; review r1 B2 + D1, user decision 2026-10-18
"provision them").

Two kinds, one authority:
- the JS hosts Bun 1.3.14 and Deno 2.9.5 (the versions D-S8 was measured on; the strict-xfail rows pin Bun 1.3.14's
  drift), published by their projects as zip archives;
- CPython 3.10 / 3.11 / 3.12 / 3.13 (the per-minor divergence lists, V-U18/V-U19) and the EXACT pin 3.14.7, as
  python-build-standalone `install_only` builds of ONE release (PBS_RELEASE), each checked against the release's
  published SHA256SUMS. The macOS / ubuntu CI images carry none of 3.10/3.11/3.13 and float the 3.14 patch.

scripts/pip_suite_gate.sh -- the ONE pip-gate authority, run by release.sh Phase 6 and by the public CI job alike (the
CI YAML is frozen) -- runs this on a full run (into $VENV/jshosts and $VENV/oracles), PREPENDS the hosts to PATH,
exports PYTHSCRIBE_ORACLE_ROOT=$VENV/oracles, and runs `--verify` before pytest. tests/pythscribe/unicode/_oracle.py
reads the pins from here: under PYTHSCRIBE_ORACLE_ROOT it uses ONLY the provisioned interpreters, and everywhere it
refuses an interpreter whose patch is not the pinned one.

    python scripts/provision_oracles.py --venv DIR            fetch + publish whatever is missing or at another version
    python scripts/provision_oracles.py --venv DIR --only-cpython 3.14   that one interpreter, nothing else
    python scripts/provision_oracles.py --venv DIR --verify   exit 2 unless PATH resolves the pinned hosts and every
                                                              pinned CPython is at DIR/oracles at its exact version
Exit: 0 ok; 1 a fetch / checksum / extraction / publish failed; 2 --verify found a problem (or unsupported platform).
"""
from __future__ import annotations

import argparse
import hashlib
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

PLATFORMS = ("linux-x86_64", "linux-aarch64", "macos-x86_64", "macos-aarch64", "windows-x86_64")

# ------------------------------------------------------------------ the pins
PINS = {"bun": "1.3.14", "deno": "2.9.5"}          # JS hosts (name kept: the A.4-U harness reads PINS for the hosts)

# (host, platform key) -> (release asset, its published sha256: Bun's SHASUMS256.txt, Deno's <asset>.sha256sum).
ASSETS = {
    ("bun", "linux-x86_64"): ("bun-linux-x64.zip", "951ee2aee855f08595aeec6225226a298d3fea83a3dcd6465c09cbccdf7e848f"),
    ("bun", "linux-aarch64"): ("bun-linux-aarch64.zip", "a27ffb63a8310375836e0d6f668ae17fa8d8d18b88c37c821c65331973a19a3b"),
    ("bun", "macos-x86_64"): ("bun-darwin-x64.zip", "4183df3374623e5bab315c547cfa0974533cd457d86b73b639f7a87974cd6633"),
    ("bun", "macos-aarch64"): ("bun-darwin-aarch64.zip", "d8b96221828ad6f97ac7ac0ab7e95872341af763001e8803e8267652c2652620"),
    ("bun", "windows-x86_64"): ("bun-windows-x64.zip", "0a0620930b6675d7ba440e81f4e0e00d3cfbe096c4b140d3fff02205e9e18922"),
    ("deno", "linux-x86_64"): ("deno-x86_64-unknown-linux-gnu.zip",
                               "8b010a3b1a4a0188a67cdb8a7a27348b2a501af78aec7fc74f2ace167368d530"),
    ("deno", "linux-aarch64"): ("deno-aarch64-unknown-linux-gnu.zip",
                                "6b7cae3a8fc4385a59dea3146fcb8bad7fea4230e0ad36a8c692afacbc254be0"),
    ("deno", "macos-x86_64"): ("deno-x86_64-apple-darwin.zip",
                               "c1b8b89a81e91b2a8b3f96def3195d08cfe3a105651da7908d53061f7140510d"),
    ("deno", "macos-aarch64"): ("deno-aarch64-apple-darwin.zip",
                                "b796aadd131f6930560c1ee040cf0d6f53933fbb987464e9ff46bd7ea4830615"),
    ("deno", "windows-x86_64"): ("deno-x86_64-pc-windows-msvc.zip",
                                 "171efab55ac6b9881fd53ee4c20f8bf3bb1340ffc618483746909014db12216a"),
}
URLS = {"bun": "https://github.com/oven-sh/bun/releases/download/bun-v{v}/{asset}",
        "deno": "https://github.com/denoland/deno/releases/download/v{v}/{asset}"}

# CPython: minor -> the exact patch. ONE python-build-standalone release carries all five (20260929 is the last that
# still ships 3.14.7; 20261001+ moved to 3.14.8). The 3.12 list is keyed by minor (review r1 B3), so 3.12.14 reproduces
# the list generated under 3.12.10 byte for byte.
PBS_RELEASE = "20260929"
CPYTHON_PINS = {"3.10": "3.10.21", "3.11": "3.11.16", "3.12": "3.12.14", "3.13": "3.13.15", "3.14": "3.14.7"}
PBS_TRIPLES = {"linux-x86_64": "x86_64-unknown-linux-gnu", "linux-aarch64": "aarch64-unknown-linux-gnu",
               "macos-x86_64": "x86_64-apple-darwin", "macos-aarch64": "aarch64-apple-darwin",
               "windows-x86_64": "x86_64-pc-windows-msvc"}
PBS_URL = "https://github.com/astral-sh/python-build-standalone/releases/download/{rel}/{asset}"
# (minor, platform key) -> sha256 of cpython-<pin>+<PBS_RELEASE>-<triple>-install_only.tar.gz (the release SHA256SUMS)
CPYTHON_SHA256 = {
    ("3.10", "linux-x86_64"): "b6c7d6cff8e70f143b5bbd47c2bb7ecc8353ee70ef30fe4ff79bfbe7179624f7",
    ("3.10", "linux-aarch64"): "e53c07170d2400509d3745ec16ce8c31cbf12e0bdabc14f16abe0a8637946dfb",
    ("3.10", "macos-x86_64"): "2f8b3f1f30a841ef091198225b5523793d50d3a993dd63b8423e7e2199951a37",
    ("3.10", "macos-aarch64"): "796f646044a07f05802f96e7d6493903cab8c6e7fe3936962705b3f0a9bba702",
    ("3.10", "windows-x86_64"): "806de086b36a83ad2863a9d6c2945de105f707fded114e248e8974a2dc64b7eb",
    ("3.11", "linux-x86_64"): "fbbfd0f2253996486455f44a28c09ac7e2df534b8a4835408d17c99d185b80ec",
    ("3.11", "linux-aarch64"): "2b66a4a6c4e755a5c526eaa5f98eac2f35fcc73842ef192c8297fa994dc23e21",
    ("3.11", "macos-x86_64"): "1c1b5da6c23a10cdbedcae9de1b00a340187d39605ea945390e921e2086e2e11",
    ("3.11", "macos-aarch64"): "ed30a8c85d48b8d51dd11cc9acb63ef407786fac3ff77f211dd7768a926ae73f",
    ("3.11", "windows-x86_64"): "fe8c767e9d9b19f6780b8a843fe68f6c52c4e9771b1d4db3b4af4d8883d49530",
    ("3.12", "linux-x86_64"): "06c90b93f419b63371c18f20fed0558a1a901f6518c3c24f755077e048447e7f",
    ("3.12", "linux-aarch64"): "9c797cf657f6dced51d3e74eeabd7c1ca742d5bf10f66080a290e424ced8edaf",
    ("3.12", "macos-x86_64"): "f51ec8a7fa0ede129a5e2e942a2a453ba4830adaca2289da4449390e42443292",
    ("3.12", "macos-aarch64"): "de6b8f94fa765639b423ea353ab340669704c7186f96ee3cab389dcfde770c3c",
    ("3.12", "windows-x86_64"): "28728baf30b65e263f0b25c5a85be8226e7ab0d212fbadd6a8f0f796139fa804",
    ("3.13", "linux-x86_64"): "d6b4e09474dfc219befabeae16264466f09615a991dcd080ae698833bdb3ed44",
    ("3.13", "linux-aarch64"): "8b54ea9550c52f9db265ab5680ce02429be3b4e1628f0b0dd8da2e451e403578",
    ("3.13", "macos-x86_64"): "54e9da9571fd13655096dbfbd2f18a04ff90fe0051c135cb6547d6e76c3db507",
    ("3.13", "macos-aarch64"): "003d459a75ff6949a6590812b1e02a65e849b5b2a9f47c421010138ec643a11c",
    ("3.13", "windows-x86_64"): "26877c51b0aa91066f9d76291c324c6037b2ad8c40a1f85f51801b6c9ff0789c",
    ("3.14", "linux-x86_64"): "0056208b5fdfcec939bc5b3908f5e7c89d11c6e2f1fdf02c9cc6aa98d10c5d05",
    ("3.14", "linux-aarch64"): "08a224bc0bcadfee3eab55db618343e6ba221f3595000e0894aae163648abc9d",
    ("3.14", "macos-x86_64"): "18b12f5836c6a5cee8223f1759d26bd3174c1271bb3b7882dc09e2d961f3c863",
    ("3.14", "macos-aarch64"): "0211ccf04c5e0a0feb0b9bf1148030e1f6a31b8eae624f13919a7752a4e3dc79",
    ("3.14", "windows-x86_64"): "4990c28f72e15f11331dcb0cf4fb7e187b0bb134321ade04c265372bf9096571",
}
ORACLE_ROOT_ENV = "PYTHSCRIBE_ORACLE_ROOT"

# The Node lines the `__name__` rows (tests/modname/run.mjs, #858) run on besides the Node on PATH, Linux only: one that
# cannot tell which module was started, one that answers through its own resolver, one with `import.meta.main`.
# (version, platform key) -> the sha256 of node-v<version>-linux-<arch>.tar.gz (nodejs.org/dist/v<version>/SHASUMS256.txt)
NODE_PINS = ("18.20.8", "20.16.0", "24.2.0")
NODE_ARCH = {"linux-x86_64": "x64", "linux-aarch64": "arm64"}
NODE_URL = "https://nodejs.org/dist/v{v}/node-v{v}-linux-{arch}.tar.gz"
NODE_SHA256 = {
    ("18.20.8", "linux-x86_64"): "27a9f3f14d5e99ad05a07ed3524ba3ee92f8ff8b6db5ff80b00f9feb5ec8097a",
    ("18.20.8", "linux-aarch64"): "2e3dfc51154e6fea9fc86a90c4ea8f3ecb8b60acaf7367c4b76691da192571c1",
    ("20.16.0", "linux-x86_64"): "b3f874ea84e440d69ed02ca92429d0eccd17737fde86db69c1c153d16ec654f2",
    ("20.16.0", "linux-aarch64"): "551588f8f5ca05c04efb53f1b2bb7d9834603327bdc82d60a944d385569866e1",
    ("24.2.0", "linux-x86_64"): "074e93576f2b0f0f689d12b5d71314c5cdc384b6efc315e264120f6a9dd348af",
    ("24.2.0", "linux-aarch64"): "e82b44212eb10ebf4de9bd945b2fcf950786117f6578581bcde0abf4d471af4a",
}


class ProvisionError(RuntimeError):
    pass


def platform_key(system: str | None = None, machine: str | None = None) -> str:
    system = (system or platform.system()).lower()
    machine = (machine or platform.machine()).lower()
    os_ = {"linux": "linux", "darwin": "macos", "windows": "windows"}.get(system)
    arch = {"x86_64": "x86_64", "amd64": "x86_64", "aarch64": "aarch64", "arm64": "aarch64"}.get(machine)
    if not os_ or not arch or (os_ == "windows" and arch != "x86_64"):
        raise ProvisionError(f"no pinned oracle build for {system}/{machine}: provision the pinned oracles yourself")
    return f"{os_}-{arch}"


def _run_version(cmd: list[str]) -> str | None:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


# ------------------------------------------------------------------ JS hosts
def exe_name(host: str, key: str) -> str:
    return host + (".exe" if key.startswith("windows") else "")


def host_dir(venv: Path, host: str) -> Path:
    return Path(venv) / "jshosts" / host


def parse_version(host: str, out: str) -> str | None:
    """`bun --version` prints `1.3.14`; `deno --version` prints `deno 2.9.5 (stable, ...)` first."""
    first = (out or "").strip().splitlines()[0].strip() if (out or "").strip() else ""
    m = re.fullmatch(r"(\d+\.\d+\.\d+)", first) if host == "bun" else re.match(r"deno (\d+\.\d+\.\d+)\b", first)
    return m.group(1) if m else None


def installed_version(host: str, exe: Path | str) -> str | None:
    out = _run_version([str(exe), "--version"])
    return parse_version(host, out) if out is not None else None


# ------------------------------------------------------------------ CPython
def cpython_asset(minor: str, key: str) -> str:
    return f"cpython-{CPYTHON_PINS[minor]}+{PBS_RELEASE}-{PBS_TRIPLES[key]}-install_only.tar.gz"


def cpython_dir(root: Path, minor: str) -> Path:
    """Where the pinned CPython `minor` lives under an oracle root ($VENV/oracles)."""
    return Path(root) / f"cpython-{minor}"


def cpython_exe(root: Path, minor: str, key: str | None = None) -> Path:
    key = key or platform_key()
    d = cpython_dir(root, minor)
    return d / "python.exe" if key.startswith("windows") else d / "bin" / "python3"


def cpython_version(exe: Path | str) -> str | None:
    out = _run_version([str(exe), "-I", "-c", "import platform; print(platform.python_version())"])
    return out.strip() if out else None


# ------------------------------------------------------------------ the one fetch / verify / publish path
def _urlfetch(url: str, dest: Path) -> None:
    with urllib.request.urlopen(url, timeout=60) as resp, open(dest, "wb") as f:
        shutil.copyfileobj(resp, f)


FETCH_ATTEMPTS = 3            # review r2 SF-1: the precedent is provision_binaryen's `curl --retry 3`
FETCH_BACKOFF = (2.0, 5.0)    # seconds slept before the 2nd and the 3rd attempt
_sleep = time.sleep           # (a seam: the controls replace it so they never wait)


def _fetch_verified(url: str, sha: str, dest: Path, fetch) -> None:
    """Fetch `url` into `dest` and check its sha256. `dest` is a SHORT fixed name in the stage (never the asset name):
    a Windows path is capped at 260 characters, and a long venv path + a 70-character asset name crossed it.

    Only the TRANSPORT is retried (FETCH_ATTEMPTS, with FETCH_BACKOFF): one transient 5xx / reset on a 7-download gate
    must not turn the whole pip gate RED with the tree correct. The sha256 check is unconditional and is NEVER retried:
    bytes that do not match the pin are refused at once, whatever a later attempt would serve."""
    print(f"[oracles] fetching {url}")
    last = None
    for attempt in range(FETCH_ATTEMPTS):
        if attempt:
            print(f"[oracles] retrying ({attempt + 1}/{FETCH_ATTEMPTS}) after: {last}")
            _sleep(FETCH_BACKOFF[min(attempt, len(FETCH_BACKOFF)) - 1])
        try:
            dest.unlink(missing_ok=True)
            fetch(url, dest)
            break
        except Exception as e:     # noqa: BLE001 -- any transport failure; loud once the attempts are spent
            last = e
    else:
        raise ProvisionError(f"fetching {url} failed after {FETCH_ATTEMPTS} attempts: {last}")
    got = hashlib.sha256(dest.read_bytes()).hexdigest()
    if got != sha:
        raise ProvisionError(f"{url.rsplit('/', 1)[-1]}: sha256 {got} != the pinned {sha}")


WIN_PATH_LIMIT = 259           # MAX_PATH (260) minus the terminating NUL


def path_budget_problem(longest_member: int, stage_x: Path, final: Path, key: str) -> str | None:
    """(review r2 SF-2) On Windows, the longest archive member must fit under BOTH places it lands: the stage
    (<stage>/x/python/...) and the published dir (<root>/cpython-<minor>/...). None = it fits (or not Windows)."""
    if not key.startswith("windows"):
        return None
    staged = len(str(stage_x)) + 1 + longest_member
    published = len(str(final)) + longest_member - len("python")
    worst = max(staged, published)
    if worst <= WIN_PATH_LIMIT:
        return None
    return (f"the extracted tree would need a {worst}-character path (> {WIN_PATH_LIMIT}, the Windows limit): the venv "
            f"path is too long by {worst - WIN_PATH_LIMIT} characters -- use a shorter PIP_GATE_VENV / --venv")


def _publish(staged: Path, final: Path, stage: Path) -> None:
    """Publish `staged` as `final` with one rename; a stale / incomplete `final` is set aside into the stage first (and
    deleted with it)."""
    if final.exists():
        final.rename(stage / "replaced")
    staged.rename(final)


def provision(venv: Path, host: str, *, key: str | None = None, fetch=_urlfetch, version_of=installed_version) -> Path:
    """Publish the pinned JS `host` into $VENV/jshosts/<host>/ (reused when already there at the pinned version) and
    return its executable. The archive must match its pinned sha256, and the extracted executable must report the pinned
    version BEFORE it is published; a stale install (another version) is replaced, never reused."""
    key = key or platform_key()
    want = PINS[host]
    final = host_dir(venv, host)
    exe = final / exe_name(host, key)
    if exe.is_file() and version_of(host, exe) == want:
        print(f"[oracles] reusing pinned {host} {want} at {exe}")
        return exe
    asset, sha = ASSETS[(host, key)]
    final.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".s", dir=final.parent))
    try:
        archive = stage / "a.zip"
        _fetch_verified(URLS[host].format(v=want, asset=asset), sha, archive, fetch)
        name = exe_name(host, key)
        with zipfile.ZipFile(archive) as z:
            members = [m for m in z.namelist() if m.rsplit("/", 1)[-1] == name]
            if len(members) != 1:
                raise ProvisionError(f"{asset}: expected exactly one `{name}`, found {members}")
            out = stage / host
            out.mkdir()
            (out / name).write_bytes(z.read(members[0]))
        staged = out / name
        staged.chmod(staged.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        v = version_of(host, staged)
        if v != want:
            raise ProvisionError(f"{asset}: the extracted {name} reports version {v!r}, not the pinned {want}")
        _publish(out, final, stage)
        print(f"[oracles] published {host} {want} into {final}")
        return exe
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def require_safe_extraction() -> None:
    """(review r2 BL-1) The archives are extracted with tarfile's `filter="data"` (no absolute / escaping members),
    which needs CPython >= 3.12 or the 3.10.12 / 3.11.4 backports. An older interpreter gets this message, never a
    TypeError traceback from inside extractall."""
    if not hasattr(tarfile, "data_filter"):
        raise ProvisionError(f"this script needs a Python whose tarfile has filter='data' (CPython >= 3.12, or "
                             f">= 3.10.12 / 3.11.4); it is running under {sys.version.split()[0]} -- run it with "
                             f"`py -3.14` (the pip gate runs it with the venv's interpreter)")


def provision_cpython(venv: Path, minor: str, *, key: str | None = None, fetch=_urlfetch,
                      version_of=cpython_version) -> Path:
    """Publish the pinned CPython `minor` into $VENV/oracles/cpython-<minor>/ (reused when already there at the pinned
    patch) and return its interpreter. Same rules as `provision`: sha256 first, the extracted interpreter must report
    the pinned patch before it is published, a stale one is replaced."""
    key = key or platform_key()
    want = CPYTHON_PINS[minor]
    root = Path(venv) / "oracles"
    final = cpython_dir(root, minor)
    exe = cpython_exe(root, minor, key)
    if exe.is_file() and version_of(exe) == want:
        print(f"[oracles] reusing pinned CPython {want} at {exe}")
        return exe
    asset = cpython_asset(minor, key)
    require_safe_extraction()
    root.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".s", dir=root))
    try:
        archive = stage / "a.tgz"
        _fetch_verified(PBS_URL.format(rel=PBS_RELEASE, asset=asset), CPYTHON_SHA256[(minor, key)], archive, fetch)
        x = stage / "x"
        with tarfile.open(archive) as t:
            longest = max((len(m.name) for m in t.getmembers()), default=0)
            why = path_budget_problem(longest, x, final, key)
            if why:
                raise ProvisionError(f"{asset}: {why}")
            try:
                t.extractall(x, filter="data")
            except OSError as e:     # any other filesystem refusal: one loud provisioning failure, not a traceback
                raise ProvisionError(f"{asset}: extracting into {x} failed: {e}") from None
        archive.unlink()
        top = x / "python"
        if not top.is_dir():
            raise ProvisionError(f"{asset}: no top-level `python/` directory (found {sorted(p.name for p in x.iterdir())})")
        staged_exe = (top / "python.exe") if key.startswith("windows") else (top / "bin" / "python3")
        if not staged_exe.is_file():
            raise ProvisionError(f"{asset}: no interpreter at {staged_exe.relative_to(x)}")
        v = version_of(staged_exe)
        if v != want:
            raise ProvisionError(f"{asset}: the extracted interpreter reports {v!r}, not the pinned {want}")
        _publish(top, final, stage)
        print(f"[oracles] published CPython {want} into {final}")
        return exe
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def node_version(exe: Path | str) -> str | None:
    out = _run_version([str(exe), "--version"])
    return out.strip().removeprefix("v") if out else None


def provision_node(venv: Path, version: str, *, key: str | None = None, fetch=_urlfetch, version_of=node_version) -> Path:
    """Publish the pinned Node `version` (its executable alone) into $VENV/nodes/node-<version>/ and return it. Same
    rules as `provision`: sha256 first, and the executable must report the pinned version before it is published."""
    key = key or platform_key()
    final = Path(venv) / "nodes" / f"node-{version}"
    exe = final / "node"
    if exe.is_file() and version_of(exe) == version:
        print(f"[oracles] reusing pinned Node {version} at {exe}")
        return exe
    final.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".s", dir=final.parent))
    try:
        archive, arch = stage / "a.tgz", NODE_ARCH[key]
        _fetch_verified(NODE_URL.format(v=version, arch=arch), NODE_SHA256[(version, key)], archive, fetch)
        out = stage / "node"
        out.mkdir()
        with tarfile.open(archive) as t:
            (out / "node").write_bytes(t.extractfile(f"node-v{version}-linux-{arch}/bin/node").read())
        (out / "node").chmod(0o755)
        v = version_of(out / "node")
        if v != version:
            raise ProvisionError(f"node-v{version}: the extracted node reports {v!r}")
        _publish(out, final, stage)
        print(f"[oracles] published Node {version} into {final}")
        return exe
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def verify(venv: Path, *, key: str | None = None, which=shutil.which, version_of=installed_version,
           cpython_version_of=cpython_version, oracle_root: Path | None = None) -> list[str]:
    """The problems with the provisioned oracles ([] = ok): each JS host PATH resolves must BE $VENV/jshosts/<host>/<exe>
    at the pinned version, and each pinned CPython must be at <oracle_root, default $VENV/oracles>/cpython-<minor> at
    its exact pinned patch."""
    key = key or platform_key()
    probs = []
    for host, want in PINS.items():
        exe = host_dir(venv, host) / exe_name(host, key)
        found = which(host)
        if not found:
            probs.append(f"`{host}` is not on PATH (expected the pinned {want} at {exe})")
            continue
        if os.path.normcase(os.path.realpath(found)) != os.path.normcase(os.path.realpath(exe)):
            probs.append(f"PATH resolves `{host}` to {found}, not the pinned build {exe} (prepend {exe.parent})")
            continue
        v = version_of(host, found)
        if v != want:
            probs.append(f"{found} reports version {v!r}, not the pinned {want}")
    root = Path(oracle_root) if oracle_root else Path(venv) / "oracles"
    for minor, want in CPYTHON_PINS.items():
        exe = cpython_exe(root, minor, key)
        if not exe.is_file():
            probs.append(f"CPython {want} is missing (expected at {exe})")
            continue
        v = cpython_version_of(exe)
        if v != want:
            probs.append(f"{exe} reports CPython {v!r}, not the pinned {want}")
    return probs


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--venv", type=Path, required=True)
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--nodes", type=Path, metavar="FILE",
                    help="Linux: provision NODE_PINS only and write their executables, comma-separated, into FILE")
    ap.add_argument("--only-cpython", choices=sorted(CPYTHON_PINS), metavar="MINOR",
                    help="fetch this one CPython and nothing else (public CI's base interpreter of the pip gate)")
    a = ap.parse_args(argv)
    try:
        key = platform_key()
    except ProvisionError as e:
        print(f"provision_oracles.py: {e}", file=sys.stderr)
        return 2
    if a.nodes:
        try:
            a.nodes.write_text(",".join(str(provision_node(a.venv, v, key=key).resolve()) for v in NODE_PINS))
        except (ProvisionError, KeyError) as e:
            print(f"provision_oracles.py --nodes: {e!r}", file=sys.stderr)
            return 1
        return 0
    if a.verify:
        root = os.environ.get(ORACLE_ROOT_ENV)
        probs = verify(a.venv, key=key, oracle_root=Path(root) if root else None)
        if probs:
            print("provision_oracles.py --verify RED:\n  " + "\n  ".join(probs), file=sys.stderr)
            return 2
        print("[oracles] pinned " + ", ".join(f"{h} {v}" for h, v in PINS.items()) + ", CPython "
              + ", ".join(CPYTHON_PINS.values()) + " resolve from " + str(a.venv))
        return 0
    try:
        if a.only_cpython:
            provision_cpython(a.venv, a.only_cpython, key=key)
            return 0
        for host in PINS:
            provision(a.venv, host, key=key)
        for minor in CPYTHON_PINS:
            provision_cpython(a.venv, minor, key=key)
    except ProvisionError as e:
        print(f"provision_oracles.py: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
