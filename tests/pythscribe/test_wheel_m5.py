"""M5 gates (spec 13-09-26-lib-selfcontained-pip-wheel; validation §H1 + the M5 exit) -- mixed licence +
third-party notices, verified on the BUILT distribution; every gate ships its PAIRED NEGATIVE CONTROL
(the anti-vacuity paired-control convention), mutation-verified on a wheel built from this checkout.

  H1  every wheel's METADATA is `License-Expression: MIT AND LicenseRef-FSL-1.1-ALv2` and its
      .dist-info/licenses/ carries the MIT text (pythscribe/LICENSE), the FSL text (LICENSE.md), the
      vendored runtime's own MIT notice (pythscribe/_runtime/pyths-runtime/LICENSE), the per-path map
      (pythscribe/LICENSES-MAP.md) and the third-party inventory (third_party/inventory.json +
      notices/*.txt + THIRD_PARTY_NOTICES.md) for the wheel's target.
      Controls (each -> verify_wheel_license RED): remove any one required notice; remove or edit any
      third-party notice text; the FSL slot holding an MIT text (and vice versa); an empty notice;
      the expression reduced to `MIT` / absent; a legacy `License:` field or `License ::` classifier;
      a notice present but undeclared as License-File; a stale inventory (Cargo.lock sha mismatch);
      a crate row with no notice; an inventory target missing; a non-release platform tag; and the
      SELF-CONSISTENT tampering (a crate dropped from inventory.json AND its notice AND the .md) which
      only the independent `cargo metadata` closure catches -> RED under --check-closure (asserted
      GREEN without it: that is exactly why the closure check exists and is not skippable).
  H1' the verifier iterates ALL wheels: three tagged copies, only the third corrupted -> RED naming
      the third only.
  REPO the committed third_party/ is bound to THIS Cargo.lock (sha), lists every target's crates with
      notices whose bytes hash as recorded, equals the live `cargo metadata` closure per target, and
      (when cargo-about is installed) is byte-identical to a fresh generation (`--check`).
      Controls: the generator refuses a closure crate with no notice text; a Cargo.lock byte change
      -> the sha binding RED.
Builds a wheel from this checkout with `python -m build` (binary-less `py3-none-any` unless a
compiler is staged at pythscribe/_bin/ by the M1 suite, in which case host-tagged -- both are valid
inputs). Under the packaging switch (_packaging_switch.py) the wheel gates are skipped (same switch as the M1 suite).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from conftest import REPO, gate
from pythscribe.build._native import TRIPLE_TO_TAG, host_wheel_tag

SCRIPTS = REPO / "scripts"
sys.path.insert(0, str(SCRIPTS))
import gen_third_party_notices as gen  # noqa: E402
import verify_wheel_license as vl  # noqa: E402

THIRD_PARTY = REPO / "third_party"
LOCK_SHA = gen.cargo_lock_sha256()
from _packaging_switch import skip_packaging_if_requested  # noqa: E402  (#518: the ONE reader of the switch)
MIT_BYTES = (REPO / "pythscribe" / "LICENSE").read_bytes()
FSL_BYTES = (REPO / "LICENSE.md").read_bytes()


def _inventory() -> dict:
    return json.loads((THIRD_PARTY / "inventory.json").read_text(encoding="utf-8"))


def _has_cargo() -> bool:
    return subprocess.run(["cargo", "--version"], capture_output=True).returncode == 0


# ----------------------------------------------------------------------------- REPO-level gates (no build)


def test_pyproject_declares_the_mixed_expression_and_every_notice_file():
    py = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert py["license"] == vl.EXPECTED_EXPRESSION
    # third_party/: licence texts only, never the vendored C sources (user decision 2026-10-29, plan §9 "Ship
    # notices only"); test_repo_licence_tree_is_every_licence_text_and_no_vendored_source binds the globs to the tree
    assert py["license-files"] == ["pythscribe/LICENSE", "LICENSE.md", "pythscribe/_runtime/pyths-runtime/LICENSE",
                                   "pythscribe/LICENSES-MAP.md", "third_party/*.md", "third_party/*.json",
                                   "third_party/notices/*", "third_party/*/LICENSE*", "third_party/*/COPYRIGHT*",
                                   "third_party/*/PROVENANCE.md"]
    for rel in py["license-files"][:4]:
        assert (REPO / rel).is_file(), rel
    # the three fixed texts are what they claim (the same fingerprints the wheel gate applies)
    assert vl.fp_mit((REPO / "pythscribe" / "LICENSE").read_text(encoding="utf-8")) == []
    assert vl.fp_mit((REPO / "pythscribe" / "_runtime" / "pyths-runtime" / "LICENSE").read_text(encoding="utf-8")) == []
    assert vl.fp_fsl((REPO / "LICENSE.md").read_text(encoding="utf-8")) == []
    assert vl.fp_map((REPO / "pythscribe" / "LICENSES-MAP.md").read_text(encoding="utf-8")) == []
    # the fingerprints discriminate (a swapped text is not silently accepted)
    assert vl.fp_fsl(MIT_BYTES.decode()) and vl.fp_mit(FSL_BYTES.decode()) and vl.fp_map("nothing")


def test_tag_map_is_the_one_authority():
    assert vl.TAG_TO_TRIPLE == {t: tr for tr, t in TRIPLE_TO_TAG.items()} and len(vl.TAG_TO_TRIPLE) == 5
    assert vl.targets_for_tag("any") == list(TRIPLE_TO_TAG)
    assert vl.targets_for_tag("win_amd64") == ["x86_64-pc-windows-msvc"]
    assert vl.targets_for_tag("linux_armv7l") is None and vl.targets_for_tag("win_arm64") is None


def test_committed_inventory_is_bound_to_this_cargo_lock_and_complete():
    inv = _inventory()
    assert inv["schema"] == 1 and inv["root_crate"] == "pyths_cli"
    assert inv["cargo_lock_sha256"] == LOCK_SHA, "third_party/ is STALE: run scripts/gen_third_party_notices.py"
    assert inv["wheel_tags"] == TRIPLE_TO_TAG
    assert set(inv["targets"]) == set(TRIPLE_TO_TAG)
    md = (THIRD_PARTY / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    on_disk = {p.name for p in (THIRD_PARTY / "notices").iterdir()}
    assert on_disk == set(inv["notices"]) and on_disk
    for fname, n in inv["notices"].items():
        b = (THIRD_PARTY / "notices" / fname).read_bytes()
        # byte-exact on EVERY checkout: `.gitattributes` keeps third_party/** `-text` (a CRLF conversion on a
        # Windows autocrlf checkout -- the win_amd64 wheel leg -- would break every recorded sha256)
        assert b"\r" not in b, f"{fname} has CRLF line endings: .gitattributes must keep `third_party/** -text`"
        assert vl.sha256_bytes(b) == n["sha256"] and b.strip(), fname
        assert n["crates"], fname
    assert (REPO / "third_party" / "inventory.json").read_bytes().count(b"\r") == 0
    attrs = (REPO / ".gitattributes").read_text(encoding="utf-8")
    assert "third_party/** -text" in attrs, "third_party/ must be checked out byte-exact on every platform"
    for triple, rows in inv["targets"].items():
        assert rows, triple
        for r in rows:
            key = f"{r['name']}@{r['version']}"
            assert r["license"] and r["notices"], key
            for f in r["notices"]:
                assert key in inv["notices"][f]["crates"], (key, f)
            assert f"| {r['name']} | {r['version']} |" in md, key
    # the Cargo.lock binding is LF-normalized (a Windows autocrlf checkout hashes like Linux) and discriminates
    lock = (REPO / "Cargo.lock").read_bytes()
    assert vl.sha256_bytes(lock.replace(b"\r\n", b"\n")) == LOCK_SHA
    assert vl.sha256_bytes(lock.replace(b"\r\n", b"\n") + b"\n# bump") != LOCK_SHA


def test_committed_inventory_equals_the_live_cargo_metadata_closure_per_target():
    gate(_has_cargo(), "cargo is required to re-derive the dependency closure")
    inv = _inventory()
    for triple in TRIPLE_TO_TAG:
        live = {f"{c['name']}@{c['version']}" for c in gen.closure_for_target(triple)}
        have = {f"{r['name']}@{r['version']}" for r in inv["targets"][triple]}
        assert live == have, (triple, sorted(live ^ have))
        assert live, triple


def test_generator_refuses_a_closure_crate_with_no_notice_text():
    targets = {"x86_64-pc-windows-msvc": [{"name": "clap", "version": "4.5.60", "license": "MIT OR Apache-2.0", "repository": ""},
                                          {"name": "ghost", "version": "0.0.1", "license": "MIT", "repository": ""}]}
    licenses = [{"id": "MIT", "name": "MIT License", "text": "MIT License\n\nCopyright (c) x\n", "crates": [("clap", "4.5.60")]}]
    with pytest.raises(SystemExit, match=r"ghost@0.0.1"):
        gen.build_inventory(targets, licenses, LOCK_SHA, "cargo-about test")
    inv, files = gen.build_inventory({"x86_64-pc-windows-msvc": targets["x86_64-pc-windows-msvc"][:1]}, licenses, LOCK_SHA, "cargo-about test")
    assert list(files) == ["001_MIT.txt"] and inv["targets"]["x86_64-pc-windows-msvc"][0]["notices"] == ["001_MIT.txt"]
    assert inv["notices"]["001_MIT.txt"]["sha256"] == vl.sha256_bytes(files["001_MIT.txt"].encode())


def test_generator_check_reproduces_the_committed_directory_byte_for_byte():
    """Release-time gate (RELEASING.md): needs cargo-about; without it this test skips (the sha binding +
    live-closure gates above still RED on a Cargo.lock bump without regeneration)."""
    if gen.cargo_about_available() is None:
        pytest.skip(f"cargo-about not installed (release-time requirement: {gen.INSTALL_HINT})")
    assert gen.check(THIRD_PARTY) == []
    # control: a byte changed in one committed notice -> --check RED naming it
    tmp = REPO / "third_party_check_tmp"
    shutil.copytree(THIRD_PARTY, tmp, dirs_exist_ok=True)
    try:
        f = next((tmp / "notices").iterdir())
        f.write_bytes(f.read_bytes() + b"\n")
        problems = gen.check(tmp)
        assert any(p.startswith("differs: notices/") for p in problems), problems
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ----------------------------------------------------------------------------- the built wheel


@pytest.fixture(scope="module")
def wheel(tmp_path_factory) -> Path:
    skip_packaging_if_requested()
    out = tmp_path_factory.mktemp("dist")
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}  # never the repo root on the build's sys.path (setup.py docstring)
    if any((REPO / "pythscribe" / "_bin" / n).is_file() for n in ("pyths", "pyths.exe")):
        tag = host_wheel_tag()
        gate(tag is not None, "a compiler is staged but this host is not a release target")
        env["PYTHSCRIBE_WHEEL_PLATFORM"] = tag
    p = subprocess.run([sys.executable, "-m", "build", "--wheel", "--outdir", str(out), str(REPO)], capture_output=True, text=True,
                       timeout=900, cwd=str(REPO), env=env)
    gate(p.returncode == 0, f"python -m build --wheel failed: {p.stderr[-2000:]}")
    [whl] = out.glob("*.whl")
    return whl


def _dist_info(whl: Path) -> str:
    with zipfile.ZipFile(whl) as z:
        [di] = sorted({n.split("/")[0] for n in z.namelist() if n.split("/")[0].endswith(".dist-info")})
    return di


def _mutate(src: Path, dst_dir: Path, fn, *, name: str | None = None) -> Path:
    """Rewrite the wheel through fn(member, bytes) -> bytes | None (None drops the member); LF-normalizes
    METADATA so line-based edits are platform-independent (the verifier accepts both)."""
    dst_dir.mkdir(parents=True, exist_ok=True)
    dst = dst_dir / (name or src.name)
    with zipfile.ZipFile(src) as zi, zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zo:
        for info in zi.infolist():
            data = zi.read(info.filename)
            if info.filename.endswith("/METADATA"):
                data = data.replace(b"\r\n", b"\n")
            data = fn(info.filename, data)
            if data is not None:
                zo.writestr(info, data)
    return dst


def _drop(member: str):
    return lambda n, b: None if n == member else b


def _replace(member: str, new):
    return lambda n, b: (new(b) if callable(new) else new) if n == member else b


def _meta_edit(edit):
    return lambda n, b: edit(b) if n.endswith("/METADATA") else b


def _red(whl: Path, **kw) -> list[str]:
    return vl.verify_wheel(whl, cargo_lock_sha=LOCK_SHA, **kw)


def test_h1_green_on_the_built_wheel_with_the_exact_metadata_and_notice_tree(wheel, tmp_path):
    assert _red(wheel, check_closure=_has_cargo()) == []
    di = _dist_info(wheel)
    with zipfile.ZipFile(wheel) as z:
        meta = vl.parse_metadata(z.read(f"{di}/METADATA").decode("utf-8"))
        names = z.namelist()
    assert meta["License-Expression"] == ["MIT AND LicenseRef-FSL-1.1-ALv2"]
    assert "License" not in meta and not [c for c in meta.get("Classifier", []) if c.startswith("License ::")]
    L = f"{di}/licenses/"
    present = {n[len(L):] for n in names if n.startswith(L)}
    inv = _inventory()
    assert set(vl.REQUIRED_FILES) <= present
    assert {f"third_party/notices/{f}" for f in inv["notices"]} <= present
    assert set(meta["License-File"]) == present
    # the shipped texts ARE the checkout's
    with zipfile.ZipFile(wheel) as z:
        assert z.read(L + "pythscribe/LICENSE") == MIT_BYTES and z.read(L + "LICENSE.md") == FSL_BYTES
        assert z.read(L + "third_party/inventory.json") == (THIRD_PARTY / "inventory.json").read_bytes()
        assert z.read(L + "pythscribe/_runtime/pyths-runtime/LICENSE") == z.read("pythscribe/_runtime/pyths-runtime/LICENSE")
    # the CLI entry point on the dist dir
    assert vl.main(["--dist", str(wheel.parent), "--cargo-lock", str(REPO / "Cargo.lock")]) == 0


@pytest.mark.parametrize("rel", list(vl.REQUIRED_FILES) + ["third_party/notices/001_MIT.txt"])
def test_h1_control_removing_any_required_notice_is_red(wheel, tmp_path, rel):
    di = _dist_info(wheel)
    m = _mutate(wheel, tmp_path / rel.replace("/", "_"), _drop(f"{di}/licenses/{rel}"))
    problems = _red(m)
    assert problems and any(rel in p for p in problems), problems
    # the METADATA still declares it -> "declared but absent"; and the required-file check names it too
    assert any("absent" in p or "missing" in p for p in problems)


def test_h1_control_wrong_or_empty_texts_are_red(wheel, tmp_path):
    L = f"{_dist_info(wheel)}/licenses/"
    fsl_as_mit = _mutate(wheel, tmp_path / "a", _replace(L + "LICENSE.md", MIT_BYTES))
    assert any("not the FSL-1.1-ALv2 title" in p for p in _red(fsl_as_mit))
    mit_as_fsl = _mutate(wheel, tmp_path / "b", _replace(L + "pythscribe/LICENSE", FSL_BYTES))
    assert any("does not start with `MIT License`" in p for p in _red(mit_as_fsl))
    runtime_as_fsl = _mutate(wheel, tmp_path / "c", _replace(L + "pythscribe/_runtime/pyths-runtime/LICENSE", FSL_BYTES))
    r = _red(runtime_as_fsl)
    assert any("pyths-runtime/LICENSE: does not start with" in p for p in r) and any("differs from the payload copy" in p for p in r)
    empty = _mutate(wheel, tmp_path / "d", _replace(L + "third_party/notices/001_MIT.txt", b""))
    assert any("001_MIT.txt" in p for p in _red(empty))
    edited = _mutate(wheel, tmp_path / "e", _replace(L + "third_party/notices/002_MIT.txt", lambda b: b + b"\n-- appended"))
    assert any("002_MIT.txt bytes do not match the inventory sha256" in p for p in _red(edited))
    bad_map = _mutate(wheel, tmp_path / "f", _replace(L + "pythscribe/LICENSES-MAP.md", b"# map\nnothing here\n"))
    assert any("per-path map lacks" in p for p in _red(bad_map))


def test_h1_control_metadata_expression_and_declarations_are_red(wheel, tmp_path):
    mit_only = _mutate(wheel, tmp_path / "a", _meta_edit(lambda b: b.replace(b"License-Expression: MIT AND LicenseRef-FSL-1.1-ALv2", b"License-Expression: MIT")))
    assert any("License-Expression is ['MIT']" in p for p in _red(mit_only))
    none = _mutate(wheel, tmp_path / "b", _meta_edit(lambda b: b.replace(b"License-Expression: MIT AND LicenseRef-FSL-1.1-ALv2\n", b"")))
    assert any("License-Expression is []" in p for p in _red(none))
    undeclared = _mutate(wheel, tmp_path / "c", _meta_edit(lambda b: b.replace(b"License-File: LICENSE.md\n", b"")))
    assert any("licenses/LICENSE.md is present but not declared" in p for p in _red(undeclared))
    legacy = _mutate(wheel, tmp_path / "d", _meta_edit(lambda b: b.replace(b"License-Expression:", b"License: MIT\nLicense-Expression:", 1)))
    assert any("legacy `License:` field" in p for p in _red(legacy))
    classifier = _mutate(wheel, tmp_path / "e", _meta_edit(lambda b: b.replace(b"License-Expression:", b"Classifier: License :: OSI Approved :: MIT License\nLicense-Expression:", 1)))
    assert any("`License ::` classifiers" in p for p in _red(classifier))


def test_h1_control_inventory_binding_and_the_independent_closure(wheel, tmp_path):
    L = f"{_dist_info(wheel)}/licenses/"
    # stale: generated from another Cargo.lock
    assert any("STALE third-party inventory" in p for p in vl.verify_wheel(wheel, cargo_lock_sha="0" * 64))
    other_lock = tmp_path / "Cargo.lock"
    other_lock.write_bytes((REPO / "Cargo.lock").read_bytes() + b"\n# bumped\n")
    assert vl.main(["--dist", str(wheel.parent), "--cargo-lock", str(other_lock)]) == 1
    # a crate row with no notice / a target missing / a notice file the inventory does not list
    def no_notice(b):
        j = json.loads(b); j["targets"]["x86_64-pc-windows-msvc"][0]["notices"] = []; return json.dumps(j).encode()
    assert any("has NO notice text" in p for p in _red(_mutate(wheel, tmp_path / "a", _replace(L + "third_party/inventory.json", no_notice))))
    def drop_target(b):
        j = json.loads(b); del j["targets"]["aarch64-apple-darwin"]; return json.dumps(j).encode()
    assert any("no crates for target aarch64-apple-darwin" in p for p in _red(_mutate(wheel, tmp_path / "b", _replace(L + "third_party/inventory.json", drop_target))))
    # ... and for EVERY release target, whether or not it is this wheel's own: the inventory is one shared
    # artifact, so the control must fire on a host-tagged wheel (a compiler staged at pythscribe/_bin/ by the
    # M1/M4 suites) exactly as on a binary-less `any` wheel -- never tag-dependent
    for triple in TRIPLE_TO_TAG:
        def drop_one(b, t=triple):
            j = json.loads(b); del j["targets"][t]; return json.dumps(j).encode()
        problems = _red(_mutate(wheel, tmp_path / f"b_{triple}", _replace(L + "third_party/inventory.json", drop_one)))
        assert any(f"no crates for target {triple}" in p for p in problems), (vl.wheel_tag(wheel), triple, problems)
    # a foreign platform tag is not a release target. Rewrite the platform tag (the last dash-segment
    # before .whl) to a genuinely-foreign one REGARDLESS of what this wheel's own tag is -- a literal
    # `-any.whl`/`-win_amd64.whl` replace no-ops on the manylinux wheel the pip-suite gate builds
    # (pythscribe-*-manylinux_2_28_x86_64.whl), leaving a valid release tag so the control never fires.
    import re as _re
    foreign = _mutate(wheel, tmp_path / "c", lambda n, b: b,
                      name=_re.sub(r"-[^-]+\.whl$", "-linux_armv7l.whl", wheel.name))
    assert any("not a release target" in p for p in _red(foreign))
    # SELF-CONSISTENT tampering: clap_builder removed from inventory.json + the .md (its notice is shared) ->
    # GREEN without the independent source (documented) and RED with --check-closure
    def drop_crate(n, b):
        if n == L + "third_party/inventory.json":
            j = json.loads(b)
            for t in j["targets"]:
                j["targets"][t] = [r for r in j["targets"][t] if r["name"] != "clap_builder"]
            for f in j["notices"]:
                j["notices"][f]["crates"] = [c for c in j["notices"][f]["crates"] if not c.startswith("clap_builder@")]
            return json.dumps(j).encode()
        if n == L + "third_party/THIRD_PARTY_NOTICES.md":
            return b"\n".join(l for l in b.split(b"\n") if not l.startswith(b"| clap_builder |"))
        return b
    tampered = _mutate(wheel, tmp_path / "d", drop_crate)
    assert _red(tampered) == []
    gate(_has_cargo(), "cargo is required for the --check-closure control")
    problems = _red(tampered, check_closure=True)
    assert problems and all("ABSENT from the inventory: ['clap_builder@" in p for p in problems), problems
    assert _red(wheel, check_closure=True) == []


def test_h1_verifier_iterates_all_wheels_third_corrupt_is_red(wheel, tmp_path):
    L = f"{_dist_info(wheel)}/licenses/"
    dist = tmp_path / "dist"
    names = [wheel.name.replace(f"-{vl.wheel_tag(wheel)}.whl", f"-{t}.whl") for t in ("manylinux_2_28_x86_64", "macosx_11_0_arm64", "win_amd64")]
    for n in names[:2]:
        shutil.copy2(wheel, dist / n) if dist.is_dir() else (dist.mkdir(), shutil.copy2(wheel, dist / n))
    whls, problems = vl.verify_all(dist, cargo_lock_sha=LOCK_SHA)
    assert len(whls) == 2 and problems == []
    _mutate(wheel, dist, _drop(L + "LICENSE.md"), name=names[2])
    whls, problems = vl.verify_all(dist, cargo_lock_sha=LOCK_SHA)
    assert len(whls) == 3 and problems and all(p.startswith(names[2]) for p in problems), problems
    assert vl.main(["--dist", str(dist), "--cargo-lock", "none"]) == 1
    assert vl.verify_all(tmp_path / "empty", cargo_lock_sha=LOCK_SHA) == ([], [f"no wheel in {tmp_path / 'empty'}/"])


# ----------------------------------------------------------------------------- Windows MAX_PATH budget
#
# User decision 2026-10-29 (plan/v0.2.10_plan.md §9, "Shorten notice names"; LongPathsEnabled stays off): the
# 50-char `902_compiler-rt-Apache-2.0-WITH-LLVM-exception.txt` put a 263-char path into `pip install -e .` and
# broke it. Without long-path support Win32 takes a FILE path of at most 259 chars (MAX_PATH 260 incl. the NUL) and
# a DIRECTORY path of at most 247 (CreateDirectoryW keeps 12 for an 8.3 name). Every wheel member is checked under
# two documented roots:
#   BUILD    pip's editable / sdist build -- where it failed. pip 26.2 + setuptools write the wheel tree under
#            %TEMP%\pip-ephem-wheel-cache-<8>\wheels\<2>\<2>\<2>\<rest of a sha224: 50>\tmp<8>\.tmp-<8>\ ; budgeted
#            for a BUILD_USER_BUDGET-char user name (170 chars). The measured root (a 4-character user name, 157)
#            is pinned below as a SPOT. The budget is TIGHT against the generator's notice-name cap: a NOTICE_NAME_MAX-char notice
#            fits at 17 and breaks at 18 (test_build_budget_is_tight_against_the_notice_name_cap) -- after the
#            "Ship notices only" narrowing (2026-10-29) the binding member is a notice, no longer a C source.
#   INSTALL  a wheel unpacked into site-packages: a 128-char root (C:\Users\<20 chars>\AppData\Local\Programs\
#            Python\Python314\Lib\site-packages\ is 88, plus 40 for a project venv).
# The version inside `pythscribe-<ver>.dist-info` is budgeted at >= 6 chars (`0.2.10`).
WIN_FILE_MAX, WIN_DIR_MAX = 259, 247
VERSION_BUDGET = 6
BUILD_USER_BUDGET = 17
# The measuring machine's 4-character user name is written as `user`: the pin is the LENGTH, and no machine path is
# carried here.
MEASURED_BUILD_ROOT = (r"C:\Users\user\AppData\Local\Temp\pip-ephem-wheel-cache-f2fcg3uh\wheels\c6\d2\e9"
                       r"\ecce8727ff73dc8c22ae3bff42ff8f6d3842154338584023f4\tmpwddf9dz8\.tmp-64gled_0" "\\")


def _build_root(user: str) -> str:
    return (rf"C:\Users\{user}\AppData\Local\Temp\pip-ephem-wheel-cache-{'x' * 8}\wheels\ab\cd\ef\{'f' * 50}"
            rf"\tmp{'x' * 8}\.tmp-{'x' * 8}" "\\")


PATH_ROOTS = {"BUILD": _build_root("u" * BUILD_USER_BUDGET), "INSTALL": "C:\\" + "r" * 124 + "\\"}


def _path_budget_problems(members, dist_info: str, roots: dict[str, str] = PATH_ROOTS) -> list[str]:
    """RED lines: a wheel member whose file path (or parent directory) under any `roots` root exceeds Win32's
    non-long-path limits. `members` are wheel names (`/`-separated); only the dist-info carries the version."""
    pad = "v" * max(0, VERSION_BUDGET - (len(dist_info) - len("pythscribe-") - len(".dist-info")))
    P = []
    for root_name, root in roots.items():
        for m in members:
            if m.endswith("/"):
                continue
            full = root + (pad if m.startswith(dist_info + "/") else "") + m.replace("/", "\\")
            parent = full.rsplit("\\", 1)[0]
            if len(full) > WIN_FILE_MAX:
                P.append(f"{root_name}: {m} -> {len(full)}-char path (> {WIN_FILE_MAX})")
            elif len(parent) > WIN_DIR_MAX:
                P.append(f"{root_name}: {m} -> {len(parent)}-char directory (> {WIN_DIR_MAX})")
    return P


def _repo_licence_members(base: Path = REPO, patterns: list[str] | None = None) -> tuple[list[str], str]:
    """The wheel's licence tree as the checkout declares it (no build): pyproject's `license-files` globs (or
    `patterns`) under `<dist-info>/licenses/`, de-duplicated as setuptools does. (The package members -- remapped
    by `package-dir` -- are judged on the BUILT wheel.)"""
    py = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    di = f"pythscribe-{py['version']}.dist-info"
    rels = dict.fromkeys(p.relative_to(base).as_posix() for pat in (patterns or py["license-files"])
                         for p in sorted(base.glob(pat)) if p.is_file())
    return [f"{di}/licenses/{r}" for r in rels], di


def test_build_root_template_is_the_measured_pip_layout():
    assert len(_build_root("user")) == len(MEASURED_BUILD_ROOT) == 157
    assert len(PATH_ROOTS["BUILD"]) == 157 - 4 + BUILD_USER_BUDGET == 170 and len(PATH_ROOTS["INSTALL"]) == 128


def test_build_budget_is_tight_against_the_notice_name_cap():
    """Every generator-legal notice name (<= NOTICE_NAME_MAX) fits under the BUILD budget, and one more user-name
    char breaks it: the budget is the most the cap supports, not a guess (SPOT on both sides of the boundary)."""
    di = "pythscribe-0.2.10.dist-info"
    worst = [f"{di}/licenses/third_party/notices/{gen.notice_filename(906, 'n' * 64)}"]
    assert len(worst[0].rsplit("/", 1)[1]) == gen.NOTICE_NAME_MAX
    assert _path_budget_problems(worst, di) == []
    over = {"BUILD": _build_root("u" * (BUILD_USER_BUDGET + 1))}
    assert _path_budget_problems(worst, di, over) == [f"BUILD: {worst[0]} -> {WIN_FILE_MAX + 1}-char path (> {WIN_FILE_MAX})"]


def test_generator_notice_names_are_short_stable_ids():
    inv = _inventory()
    on_disk = {p.name for p in (THIRD_PARTY / "notices").iterdir()}
    assert on_disk == set(inv["notices"]) and on_disk
    assert all(len(f) <= gen.NOTICE_NAME_MAX == 32 and gen.NOTICE_FILE.match(f) for f in on_disk), sorted(on_disk, key=len)[-3:]
    # the blob rows: `9NN_<component>.txt`, the 900-based ordinals unchanged; the licence lives in the file + index
    assert {r["component"]: r["notice"] for r in inv["vendored_blob"]} == {
        "core-math": "900_core-math.txt", "musl": "901_musl.txt", "compiler-rt": "902_compiler-rt.txt",
        "rust-core": "905_rust-core.txt", "rust-compiler-builtins": "906_rust-compiler-builtins.txt"}
    assert inv["notices"]["902_compiler-rt.txt"]["license_id"] == "Apache-2.0 WITH LLVM-exception"


@settings(max_examples=400, deadline=None)
@given(st.integers(0, 999), st.text(max_size=120))
def test_pbt_the_notice_name_rule_caps_every_name(n, stem):
    f = gen.notice_filename(n, stem)
    assert len(f) <= gen.NOTICE_NAME_MAX and gen.NOTICE_FILE.match(f) and f.startswith(f"{n:03d}_")
    assert gen.notice_filename(n, stem) == f  # stable: a pure function of (ordinal, stem)


def test_control_the_pre_fix_name_rule_breaks_the_cap():
    old_blob = f"902_{gen._slug('compiler-rt')}-{gen._slug('Apache-2.0 WITH LLVM-exception')}.txt"
    assert old_blob == "902_compiler-rt-Apache-2.0-WITH-LLVM-exception.txt" and len(old_blob) > gen.NOTICE_NAME_MAX
    # the PBT's property refutes the old uncapped rule on this stem (it is the capped rule that holds it)
    stem = "rust-compiler-builtins-MIT-OR-Apache-2.0"
    assert len(f"906_{gen._slug(stem)}.txt") > gen.NOTICE_NAME_MAX
    assert gen.notice_filename(906, stem) == "906_rust-compiler-builtins-M.txt"  # cut to the cap, the ordinal kept


def test_repo_declared_licence_tree_fits_the_windows_path_budget():
    members, di = _repo_licence_members()
    assert _path_budget_problems(members, di) == []
    assert any(m.endswith("/third_party/notices/902_compiler-rt.txt") for m in members), "the lister sees the licence tree"


def test_control_a_planted_long_notice_name_in_a_tree_copy_is_red(tmp_path):
    base = tmp_path / "t"
    shutil.copytree(THIRD_PARTY, base / "third_party")
    for f in ("pythscribe/LICENSE", "LICENSE.md", "pythscribe/_runtime/pyths-runtime/LICENSE", "pythscribe/LICENSES-MAP.md"):
        (base / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / f, base / f)
    members, di = _repo_licence_members(base)
    assert len(members) == len(_repo_licence_members()[0])
    assert _path_budget_problems(members, di) == [], "sandwich step 1: the clean copy is GREEN"
    (base / "third_party/notices/902_compiler-rt-Apache-2.0-WITH-LLVM-exception.txt").write_text("x\n", encoding="utf-8")
    red = _path_budget_problems(_repo_licence_members(base)[0], di)
    assert red and all("902_compiler-rt-Apache-2.0-WITH-LLVM-exception.txt" in p for p in red), red
    assert any(p.startswith("BUILD:") for p in red) and not any(p.startswith("INSTALL:") for p in red), red


def test_built_wheel_members_fit_the_windows_path_budget(wheel):
    di = _dist_info(wheel)
    with zipfile.ZipFile(wheel) as z:
        names = z.namelist()
    assert _path_budget_problems(names, di) == []
    assert f"{di}/licenses/third_party/notices/902_compiler-rt.txt" in names, "the licence tree reached the wheel"


def test_control_a_long_notice_name_planted_in_a_wheel_copy_is_red(wheel, tmp_path):
    di = _dist_info(wheel)
    planted = f"{di}/licenses/third_party/notices/902_compiler-rt-Apache-2.0-WITH-LLVM-exception.txt"
    bad = _mutate(wheel, tmp_path / "w", lambda n, b: b)
    with zipfile.ZipFile(bad, "a") as z:
        z.writestr(planted, b"x\n")
    with zipfile.ZipFile(bad) as z:
        red = _path_budget_problems(z.namelist(), di)
    build = len(PATH_ROOTS["BUILD"])
    assert red == [f"BUILD: {planted} -> {build + VERSION_BUDGET + 31 + 70}-char path (> {WIN_FILE_MAX})"], red
    # and a member deep enough to break the directory limit alone (a short file name in a long directory): the
    # directory is 1 over WIN_DIR_MAX, the file path (dir + `\x`) still within WIN_FILE_MAX
    n = WIN_DIR_MAX + 1 - (build + VERSION_BUDGET + 31 + len("third_party/"))
    deep = f"{di}/licenses/third_party/{'d' * n}/x"
    assert _path_budget_problems([deep], di) == [f"BUILD: {deep} -> {WIN_DIR_MAX + 1}-char directory (> {WIN_DIR_MAX})"]


# ----------------------------------------------------------------------------- licence texts only, never sources
#
# User decision 2026-10-29 (plan/v0.2.10_plan.md §9, "Ship notices only"): the wheel's licence tree carries every
# licence TEXT under third_party/ (notices, inventory, THIRD_PARTY_NOTICES.md, README, vendored.json, each vendored
# component's LICENSE / COPYRIGHT / PROVENANCE) and none of the vendored C SOURCES (core-math, musl, compiler-rt),
# which stay in the repo and the sdist. The split is ONE rule, `verify_wheel_license.is_vendored_source`; the
# expectation is derived from the TREE (every file under third_party/), never from a hand list, so a new
# component's licence file that no `license-files` glob matches is RED, as is a source file that one does match.

OLD_LICENSE_FILES = ["pythscribe/LICENSE", "LICENSE.md", "pythscribe/_runtime/pyths-runtime/LICENSE",
                     "pythscribe/LICENSES-MAP.md", "third_party/**/*"]  # the pre-2026-10-29 value (shipped the C trees)


def _licence_tree_problems(base: Path = REPO, patterns: list[str] | None = None) -> list[str]:
    shipped = {m.split("/licenses/", 1)[1] for m in _repo_licence_members(base, patterns)[0]}
    tree = {p.relative_to(base).as_posix() for p in (base / "third_party").rglob("*") if p.is_file()}
    P = [f"vendored source ships: {r}" for r in sorted(shipped) if vl.is_vendored_source(r)]
    P += [f"licence text not shipped: {r}" for r in sorted(tree - shipped) if not vl.is_vendored_source(r)]
    return P


def _tree_copy(tmp_path: Path) -> Path:
    base = tmp_path / "t"
    shutil.copytree(THIRD_PARTY, base / "third_party")
    for f in ("pythscribe/LICENSE", "LICENSE.md", "pythscribe/_runtime/pyths-runtime/LICENSE", "pythscribe/LICENSES-MAP.md"):
        (base / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / f, base / f)
    return base


def test_repo_licence_tree_is_every_licence_text_and_no_vendored_source():
    assert _licence_tree_problems() == []
    tree = [p.relative_to(REPO).as_posix() for p in THIRD_PARTY.rglob("*") if p.is_file()]
    sources = [r for r in tree if vl.is_vendored_source(r)]
    # non-vacuous: the rule sees the three C trees, and the licence files of every vendored component ship
    assert {r.split("/")[1] for r in sources} == {"core-math", "musl", "compiler-rt"} and len(sources) >= 30, sources
    shipped = {m.split("/licenses/", 1)[1] for m in _repo_licence_members()[0]}
    assert {"third_party/compiler-rt/LICENSE.TXT", "third_party/musl/COPYRIGHT", "third_party/core-math/PROVENANCE.md",
            "third_party/vendored.json", "third_party/README.md"} <= shipped
    members, di = _repo_licence_members()
    assert len(members) == len(set(members))


def test_control_licence_tree_rule_is_red_on_a_planted_source_and_an_unmatched_licence_text(tmp_path):
    base = _tree_copy(tmp_path)
    assert _licence_tree_problems(base) == [], "sandwich step 1: the clean copy is GREEN"
    planted = base / "third_party/compiler-rt/lib/builtins/planted_extra.c"
    planted.write_text("int planted_extra(void) { return 0; }\n", encoding="utf-8")
    # the current globs never ship it ...
    assert _licence_tree_problems(base) == []
    assert not any(m.endswith("planted_extra.c") for m in _repo_licence_members(base)[0])
    # ... and the reverted `third_party/**/*` value ships it (and every C source) -> RED
    red = _licence_tree_problems(base, OLD_LICENSE_FILES)
    assert "vendored source ships: third_party/compiler-rt/lib/builtins/planted_extra.c" in red
    assert "vendored source ships: third_party/compiler-rt/lib/builtins/int_endianness.h" in red
    assert all(p.startswith("vendored source ships: ") for p in red), red
    planted.unlink()
    # a new component's licence text that no glob matches -> RED (the expectation comes from the tree)
    (base / "third_party/newcomp").mkdir()
    (base / "third_party/newcomp/NOTICE").write_text("x\n", encoding="utf-8")
    assert _licence_tree_problems(base) == ["licence text not shipped: third_party/newcomp/NOTICE"]


def _inventory_notice_problems(names, di: str) -> list[str]:
    """RED lines: a licence obligation of third_party/inventory.json absent from the wheel `names` -- every notice
    text, every notice a crate row (any target) or a vendored-blob row references, and each blob component's own
    notice files (third_party/vendored.json `notice_files`)."""
    inv, L, have = _inventory(), f"{di}/licenses/", set(names)
    owed = set(inv["notices"]) | {f for rows in inv["targets"].values() for r in rows for f in r["notices"]}
    owed |= {r["notice"] for r in inv["vendored_blob"]}
    P = [f"notice third_party/notices/{f} missing" for f in sorted(owed) if f"{L}third_party/notices/{f}" not in have]
    comps = {c["name"]: c for c in json.loads((THIRD_PARTY / "vendored.json").read_text(encoding="utf-8"))["components"]}
    for r in inv["vendored_blob"]:
        nfs = comps[r["component"]]["notice_files"]
        if not nfs:
            P.append(f"blob component {r['component']} has no notice file")
        P += [f"{r['component']}: {nf} missing" for nf in nfs if L + nf not in have]
    return P


def test_built_wheel_ships_every_inventory_obligation_and_no_vendored_source(wheel, tmp_path):
    di = _dist_info(wheel)
    with zipfile.ZipFile(wheel) as z:
        names = z.namelist()
        L = f"{di}/licenses/"
        for c in json.loads((THIRD_PARTY / "vendored.json").read_text(encoding="utf-8"))["components"]:
            for nf in c["notice_files"]:
                if nf.startswith("third_party/"):
                    assert z.read(L + nf) == (REPO / nf).read_bytes(), nf  # byte-exact
    assert _inventory_notice_problems(names, di) == []
    assert {r["component"] for r in _inventory()["vendored_blob"]} >= {"core-math", "musl", "compiler-rt"}
    lic = sorted(n[len(L):] for n in names if n.startswith(L) and not n.endswith("/"))
    assert not [f for f in lic if vl.is_vendored_source(f)]
    # the wheel ships exactly what the checkout declares
    assert lic == sorted(m[len(L):] for m in _repo_licence_members()[0])
    # controls: a dropped blob notice / component licence file -> RED; a planted C source -> the wheel gate RED
    for gone in ("third_party/notices/902_compiler-rt.txt", "third_party/compiler-rt/LICENSE.TXT"):
        red = _inventory_notice_problems([n for n in names if n != L + gone], di)
        assert red and all(gone in p for p in red), (gone, red)
    planted = f"{L}third_party/compiler-rt/lib/builtins/planted_extra.c"
    bad = _mutate(wheel, tmp_path / "w", lambda n, b: b)
    with zipfile.ZipFile(bad, "a") as z:
        z.writestr(planted, b"int planted_extra(void) { return 0; }\n")
    red = _red(bad)
    assert any("licenses/third_party/compiler-rt/lib/builtins/planted_extra.c is vendored SOURCE" in p for p in red), red
    assert _red(wheel) == []


@pytest.fixture(scope="module")
def sdist(clean_source_tree, tmp_path_factory) -> tuple[Path, Path]:
    """An sdist built from the TRACKED tree (conftest `clean_source_tree`, #602): a stale `*.egg-info/SOURCES.txt` in a
    dev checkout re-adds every file it lists (setuptools reads it back), which would hide a dropped MANIFEST.in line."""
    skip_packaging_if_requested()
    out = tmp_path_factory.mktemp("sdist")
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    p = subprocess.run([sys.executable, "-m", "build", "--sdist", "--outdir", str(out), str(clean_source_tree)], capture_output=True,
                       text=True, timeout=900, cwd=str(clean_source_tree), env=env)
    gate(p.returncode == 0, f"python -m build --sdist failed: {p.stderr[-2000:]}")
    [sd] = out.glob("*.tar.gz")
    return sd, clean_source_tree


def _sdist_third_party_missing(members: list[str], base: Path) -> list[str]:
    have = {m.split("/", 1)[1] for m in members if "/" in m}
    tree = sorted(p.relative_to(base).as_posix() for p in (base / "third_party").rglob("*") if p.is_file())
    return [r for r in tree if r not in have]


def test_sdist_keeps_every_third_party_file_including_the_vendored_sources(sdist):
    import tarfile

    sd, base = sdist
    with tarfile.open(sd) as t:
        members = [m.name for m in t.getmembers() if m.isfile()]
    assert _sdist_third_party_missing(members, base) == []
    assert sum(vl.is_vendored_source(r) for r in (m.split("/", 1)[1] for m in members if "/third_party/" in m)) >= 30
    # control: an sdist without one C source (MANIFEST.in's `graft third_party` dropped) -> RED naming it
    gone = [m for m in members if not m.endswith("/third_party/compiler-rt/lib/builtins/int_endianness.h")]
    assert _sdist_third_party_missing(gone, base) == ["third_party/compiler-rt/lib/builtins/int_endianness.h"]
