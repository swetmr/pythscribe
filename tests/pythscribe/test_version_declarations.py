"""`scripts/check_versions.py --all`: every declaration of the release version agrees, and its paired controls.

GREEN on the tree; each control copies the files the check reads into a temporary git tree, plants ONE drifted
declaration of a different kind, and requires RED naming that location. A control that plants nothing stays GREEN
(the drift is what turns it RED, not the copy). The declarations are enumerated structurally
(`check_versions.structural_declarations`), so the controls cover each CLASS of declaration: a lockfile entry past the
first two, every lockfile's root, a linked package's recorded version, a dependency spec inside a lockfile, an
independent package's own rule, a new published manifest, a crate outside the workspace, a local Cargo.lock entry,
a second pyproject. The fake binary is started through the platform-aware launcher (a `.py` run by
`sys.executable`; a `.cmd` on Windows), never an extensionless shebang file.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "check_versions.py"


def _load(root: Path):
    """`check_versions` of the tree at `root`, registered under its own name (its dataclass needs the module in
    sys.modules)."""
    name = f"check_versions_{abs(hash(root))}"
    spec = importlib.util.spec_from_file_location(name, root / "scripts" / "check_versions.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _vd(root: Path):
    """`check_versions` of the tree at `root` (registered under its own name: a dataclass module must be)."""
    name = f"check_versions_vd_{abs(hash(root))}"
    spec = importlib.util.spec_from_file_location(name, root / "scripts" / "check_versions.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _run(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(root / "scripts" / "check_versions.py"), "--all", *args], cwd=root,
                          capture_output=True, text=True)


def test_every_declaration_agrees_on_the_tree():
    r = _run(REPO)
    assert r.returncode == 0, r.stdout + r.stderr
    m = re.search(r"VERSION-DECLARATIONS (\d+)/(\d+) == (\S+)", r.stdout)
    assert m and m.group(1) == m.group(2) and int(m.group(2)) >= 60, r.stdout
    assert "read " in r.stdout and "pythscribe/_runtime/pyths-runtime/package.json" in r.stdout
    for rel in ("packages/vite-plugin-pyths/package-lock.json", "runtime/package-lock.json",
                "examples/clones/package-lock.json", "editors/vscode/package-lock.json", "fuzz/Cargo.toml"):
        assert f"  {rel}" in r.stdout, rel  # the classes round 1 omitted are read


def test_every_tracked_manifest_and_lockfile_is_read():
    """Completeness from the tree, not from the checker: `git ls-files` names every manifest kind the checker claims."""
    tracked = subprocess.run(["git", "ls-files"], cwd=REPO, capture_output=True, text=True, check=True).stdout.split()
    kinds = ("package.json", "package-lock.json", "Cargo.toml", "Cargo.lock", "pyproject.toml")
    want = {p for p in tracked if Path(p).name in kinds and "node_modules/" not in p}
    _, _, files = _load(REPO).declarations()
    assert want and want <= set(files), sorted(want - set(files))


@pytest.fixture
def copy(tmp_path):
    _, _, files = _load(REPO).declarations()
    for rel in [*files, "scripts/check_versions.py"]:
        dst = tmp_path / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO / rel, dst)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    return tmp_path


def _sub(p: Path, old: str, new: str, count: int = 1) -> None:
    s = p.read_text(encoding="utf-8")
    assert old in s, (p, old)
    p.write_text(s.replace(old, new, count), encoding="utf-8")


def test_control_copy_without_a_plant_is_green(copy):
    assert _run(copy).returncode == 0


def _version() -> str:
    return re.search(r'^version = "([^"]+)"', (REPO / "Cargo.toml").read_text(encoding="utf-8"), re.M).group(1)


@pytest.mark.parametrize("kind", ["vendored-runtime", "vendored-scaffolder", "pip-leads", "crate-own-version",
                                  "cargo-lock", "artifact-manifest", "dunder"])
def test_control_one_drifted_declaration_is_red(copy, kind):
    v = _version()
    bad = v + "-drift"
    if kind == "vendored-runtime":
        loc = "pythscribe/_runtime/pyths-runtime/package.json"
        _sub(copy / loc, f'"version": "{v}"', f'"version": "{bad}"')
    elif kind == "vendored-scaffolder":
        loc = "pythscribe/_web/create-pyths-app/package.json"
        _sub(copy / loc, f'"version": "{v}"', f'"version": "{bad}"')
    elif kind == "pip-leads":  # (the default mode admits a pip lead in development; --all does not)
        loc = "pyproject.toml"
        _sub(copy / loc, f'version = "{v}"', f'version = "{bad}"')
        _sub(copy / "pythscribe/__init__.py", f'__version__ = "{v}"', f'__version__ = "{bad}"')
        assert subprocess.run([sys.executable, str(copy / "scripts/check_versions.py")], cwd=copy,
                              capture_output=True).returncode == 0  # the default mode admits a pip lead
    elif kind == "crate-own-version":
        loc = "crates/pyths_cli/Cargo.toml"
        _sub(copy / loc, "version.workspace = true", f'version = "{bad}"')
    elif kind == "cargo-lock":
        loc = "Cargo.lock pyths_cli"
        _sub(copy / "Cargo.lock", f'name = "pyths_cli"\nversion = "{v}"', f'name = "pyths_cli"\nversion = "{bad}"')
    elif kind == "artifact-manifest":
        man = sorted(p for p in copy.glob("**/__pythscribe__/*/manifest.json"))[0]
        loc = man.relative_to(copy).as_posix()
        j = json.loads(man.read_text(encoding="utf-8"))
        j["compiler"]["version"] = bad
        man.write_text(json.dumps(j, indent=2), encoding="utf-8")
    else:
        loc = "pythscribe/__init__.py"
        _sub(copy / loc, f'__version__ = "{v}"', f'__version__ = "{bad}"')
    r = _run(copy)
    assert r.returncode == 1, r.stdout + r.stderr
    assert f"DRIFT {loc}" in r.stderr and bad in r.stderr, r.stderr


def _edit_json(p: Path, fn) -> None:
    j = json.loads(p.read_text(encoding="utf-8"))
    fn(j)
    p.write_text(json.dumps(j, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _set(path: list, value):
    def fn(j):
        for k in path[:-1]:
            j = j[k]
        j[path[-1]] = value
    return fn


# (kind, file, json path, the DRIFT location prefix): one per class of declaration round 1 did not read
_JSON_PLANTS = [
    ("npm-lock-third-entry", "npm/pythscribe/package-lock.json", ["packages", "node_modules/pyths-runtime", "version"],
     "npm/pythscribe/package-lock.json packages['node_modules/pyths-runtime'].version"),
    ("npm-lock-cli-entry", "npm/pythscribe/package-lock.json",
     ["packages", "node_modules/@pythscribe/cli-win32-x64", "version"],
     "npm/pythscribe/package-lock.json packages['node_modules/@pythscribe/cli-win32-x64'].version"),
    ("npm-lock-root-spec", "npm/pythscribe/package-lock.json", ["packages", "", "dependencies", "vite-plugin-pyths"],
     "npm/pythscribe/package-lock.json packages[''] dependencies.vite-plugin-pyths"),
    ("create-app-lock", "packages/create-pyths-app/package-lock.json", ["version"],
     "packages/create-pyths-app/package-lock.json version"),
    ("next-plugin-lock", "packages/next-plugin-pyths/package-lock.json", ["packages", "", "version"],
     "packages/next-plugin-pyths/package-lock.json packages[''].version"),
    ("vite-plugin-lock", "packages/vite-plugin-pyths/package-lock.json", ["version"],
     "packages/vite-plugin-pyths/package-lock.json version"),
    ("runtime-lock", "runtime/package-lock.json", ["version"], "runtime/package-lock.json version"),
    ("linked-runtime-entry", "examples/clones/package-lock.json", ["packages", "../../runtime", "version"],
     "examples/clones/package-lock.json packages['../../runtime'].version"),
    ("harness-manifest-spec", "tests/libinterop/package.json", ["dependencies", "pyths-runtime"],
     "tests/libinterop/package.json dependencies.pyths-runtime"),
    ("independent-mirror", "editors/vscode/package-lock.json", ["version"], "editors/vscode/package-lock.json version"),
]


@pytest.mark.parametrize("kind,rel,path,loc", _JSON_PLANTS, ids=[k[0] for k in _JSON_PLANTS])
def test_control_each_omitted_class_is_red(copy, kind, rel, path, loc):
    bad = "0.0.1-drift"
    _edit_json(copy / rel, _set(path, bad))
    r = _run(copy)
    assert r.returncode == 1, r.stdout + r.stderr
    assert f"DRIFT {loc} = {bad}" in r.stderr, r.stderr


def test_control_a_new_published_manifest_joins_the_set(copy):
    """Structural, not a path list: a new non-private package.json is a release declaration by existing."""
    (copy / "packages" / "new-pkg").mkdir()
    (copy / "packages/new-pkg/package.json").write_text('{"name": "new-pkg", "version": "0.0.1"}\n', encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=copy, check=True)
    r = _run(copy)
    assert r.returncode == 1 and "DRIFT packages/new-pkg/package.json version = 0.0.1" in r.stderr, r.stderr
    _sub(copy / "packages/new-pkg/package.json", '"0.0.1"', '"0.0.1", "private": true')
    assert _run(copy).returncode == 0  # a private harness is not a release declaration


def test_control_a_published_crate_outside_the_workspace_is_red(copy):
    _sub(copy / "fuzz/Cargo.toml", "publish = false", "publish = true")
    r = _run(copy)
    assert r.returncode == 1 and "DRIFT fuzz/Cargo.toml publish (outside the workspace)" in r.stderr, r.stderr


def test_control_a_second_pyproject_is_a_declaration(copy):
    rel = "pythscribe/gradio/wasm_function/pyproject.toml"
    _sub(copy / rel, 'name = "gradio_wasmfunction"', 'name = "renamed_component"')
    r = _run(copy)
    assert r.returncode == 1 and f"DRIFT {rel} version" in r.stderr, r.stderr


def test_the_writer_repairs_every_planted_lockfile_drift(copy):
    """`set_version.py` writes the set the check reads (one enumeration): a plant of every lockfile class is RED, the
    writer at the release version repairs all of them, and a second write changes nothing."""
    for _, rel, path, _ in _JSON_PLANTS:
        if rel.endswith("package-lock.json") and "vscode" not in rel:
            _edit_json(copy / rel, _set(path, "0.0.1-drift"))
    assert _run(copy).returncode == 1
    mod = _vd(copy)
    assert mod.write_lockfiles(_version(), copy)
    r = _run(copy)
    assert r.returncode == 0, r.stderr
    assert mod.write_lockfiles(_version(), copy) == []


# ---------------------------------------------------------------- the fake binary, started the platform's way
def _fake_pyths(d: Path, version: str, os_name: str = os.name) -> Path:
    """A fake `pyths` this host can start: the Python body, run by `sys.executable` (no shebang); on Windows a
    `.cmd` beside it that runs the body with this interpreter (CreateProcess cannot start an extensionless script)."""
    body = d / "pyths_fake.py"
    body.write_text(f"print('pyths {version}')\n", encoding="utf-8")
    if os_name != "nt":
        return body
    cmd = d / "pyths.cmd"
    cmd.write_text(f'@"{sys.executable}" "%~dp0pyths_fake.py" %*\r\n', encoding="utf-8", newline="")
    return cmd


def test_control_a_wrong_binary_version_is_red(copy, tmp_path_factory):
    fake = _fake_pyths(tmp_path_factory.mktemp("bin"), "0.0.1")
    r = _run(copy, "--pyths", str(fake))
    assert r.returncode == 1 and "DRIFT `pyths --version` (pyths 0.0.1) = 0.0.1" in r.stderr, r.stderr
    good = _fake_pyths(tmp_path_factory.mktemp("bin"), _version())
    assert _run(copy, "--pyths", str(good)).returncode == 0  # the same launch with the right version is GREEN


# The stand-in `cmd`: a MODEL of cmd.exe running a one-line batch file, used where no cmd.exe exists. `%~dp0` is the
# batch file's drive and directory WITH its trailing separator (`path.dirname` of the host's path module: `ntpath` for a
# Windows path, so `\` separators and spaces are handled as Windows does); `%*` is the arguments; the line is split as
# cmd hands it to CreateProcess: a double-quoted run is one token and a backslash is an ordinary character (never the
# POSIX `shlex` escape). One source: executed here for the `ntpath` rows, written to disk as the stand-in. Its limits
# (stated, not modelled): no `^` escapes, no `%VAR%` expansion, no adjacent quoted / unquoted concatenation.
_CMD_STANDIN = r"""
import os, re, subprocess, sys


def expand(line, bat, args, path):
    line = line.strip()
    line = line[1:] if line.startswith("@") else line
    d = path.dirname(bat)
    dp0 = d if d.endswith(path.sep) else d + path.sep
    rest = " ".join('"' + a + '"' if " " in a else a for a in args)
    return line.replace("%~dp0", dp0).replace("%*", rest)


def tokens(line):
    return [q if q or not u else u for q, u in re.findall(r'"([^"]*)"|(\S+)', line)]


if __name__ == "__main__":
    assert sys.argv[1] == "/c", sys.argv
    bat = sys.argv[2]
    with open(bat, encoding="utf-8") as f:
        argv = tokens(expand(f.read(), bat, sys.argv[3:], os.path))
    sys.exit(subprocess.run(argv).returncode)
"""


def _standin() -> dict:
    ns: dict = {"__name__": "cmd_standin"}
    exec(_CMD_STANDIN, ns)
    return ns


_PY = r"C:\Program Files\Python314\python.exe"
# (the .cmd's full Windows path, the body path cmd.exe reaches): native separators, spaces, a drive root, a UNC share
_WIN_PATHS = [
    (r"C:\Temp\winbin0\pyths.cmd", r"C:\Temp\winbin0\pyths_fake.py"),
    (r"C:\Users\A User\Local Temp\win bin 0\pyths.cmd", r"C:\Users\A User\Local Temp\win bin 0\pyths_fake.py"),
    (r"C:\pyths.cmd", r"C:\pyths_fake.py"),
    (r"\\host\share\py ths\pyths.cmd", r"\\host\share\py ths\pyths_fake.py"),
]


@pytest.mark.parametrize("bat,body", _WIN_PATHS, ids=["plain", "spaces", "drive-root", "unc"])
def test_the_standin_expands_a_windows_path_as_cmd_does(bat, body):
    """`%~dp0` of a Windows batch path, with `ntpath` (CPython `Lib/ntpath.py:dirname`), on any host: the body path is
    the batch file's own directory, backslashes and spaces intact, the interpreter path one token. Paired control: the
    round-2 expansion (`bat.rsplit('/', 1)[0] + '/'`) on the same row yields the reviewer's broken path."""
    import ntpath
    S = _standin()
    line = f'@"{_PY}" "%~dp0pyths_fake.py" %*\r\n'
    assert S["tokens"](S["expand"](line, bat, ["--version"], ntpath)) == [_PY, body, "--version"]
    assert S["tokens"](S["expand"](line, bat, ["a b", "c"], ntpath)) == [_PY, body, "a b", "c"]
    old = line.strip().lstrip("@").replace("%~dp0", bat.rsplit("/", 1)[0] + "/").replace("%*", "--version")
    assert S["tokens"](old)[1] == bat + "/pyths_fake.py" != body  # the round-2 stand-in: the whole file name


def test_control_on_a_simulated_windows_host(copy, tmp_path_factory, monkeypatch):
    """The Windows arm on a host without cmd.exe: the fixture is a `.cmd` (never extensionless) in a directory whose
    name has a space, the checker plans `%COMSPEC% /c <the .cmd>` for it, and running that argv through the stand-in
    `cmd` (`_CMD_STANDIN`, the host's own path module) reaches the drift diagnostic. On Windows the same checker argv
    runs through the real cmd.exe (`test_control_on_a_native_windows_host`)."""
    d = tmp_path_factory.mktemp("win bin")
    fake = _fake_pyths(d, "0.0.1", os_name="nt")
    assert " " in str(fake.parent)
    assert fake.suffix == ".cmd" and fake.read_text(encoding="utf-8").startswith(f'@"{sys.executable}"')
    cv = _load(copy)
    comspec = d / "cmd_standin.py"
    comspec.write_text(_CMD_STANDIN, encoding="utf-8")
    monkeypatch.setenv("COMSPEC", str(comspec))
    argv = cv._launcher(str(fake), "nt")
    assert argv == [str(comspec), "/c", str(fake)], argv
    assert cv._launcher(str(fake), "posix") == [str(fake)]  # (no cmd arm off Windows)
    assert cv._launcher(str(d / "pyths_fake.py"), "nt")[0] == sys.executable  # a .py: this interpreter, any host
    _, decls = _vd(copy).structural_declarations(copy, [sys.executable, *argv])  # the stand-in cmd is itself a Python file
    bad = [d for d in decls if not d.ok]
    assert [(d.location, d.value) for d in bad] == [("`pyths --version` (pyths 0.0.1)", "0.0.1")], bad


@pytest.mark.skipif(os.name != "nt", reason="needs the real cmd.exe (Windows); the simulated twin runs everywhere")
def test_control_on_a_native_windows_host(copy, tmp_path_factory):
    """Native Windows: the checker's own argv (`%COMSPEC% /c <the .cmd>`, the real cmd.exe) starts the fake from a
    directory with a space in its name; a wrong version is RED naming it, the right one GREEN."""
    for version, want in (("0.0.1", [("`pyths --version` (pyths 0.0.1)", "0.0.1")]), (_version(), [])):
        fake = _fake_pyths(tmp_path_factory.mktemp("win bin"), version)
        assert fake.suffix == ".cmd" and " " in str(fake.parent)
        argv = _load(copy)._launcher(str(fake))
        assert argv[1:] == ["/c", str(fake)] and argv[0].lower().endswith("cmd.exe"), argv
        _, decls = _vd(copy).structural_declarations(copy, argv)
        assert [(d.location, d.value) for d in decls if not d.ok] == want
