"""The files the wheel ships from the runtime payload, as setuptools selects them.

    python pip_selection.py <repo root> <payload dir> [<setuptools dir>]
    python pip_selection.py --provision <repo root> <setuptools dir>
    python pip_selection.py --wheel <repo root> <setuptools dir> <scratch dir>

`<payload dir>` must end in `_runtime/pyths-runtime`; its grandparent is taken as the `pythscribe` package directory.
The committed `pyproject.toml` of `<repo root>` is applied to a setuptools `Distribution` (the configuration the
wheel build reads), `build_py` is finalized, and `build_py.find_data_files("pythscribe", <package dir>)` (the
selection the wheel build makes: package-data globs, implicit data files, `exclude-package-data`) lists the files.
Printed: a JSON list of the selected files under the payload, relative to it, `/`-separated, sorted.

The manifest arm of `find_data_files` (`include_package_data` over `MANIFEST.in`) needs `egg_info` to run; this
script refuses a `MANIFEST.in` line that names the payload, so that arm cannot add a payload file unseen.
Exit 2 with a message on any failure (setuptools missing, a payload path of another shape).

setuptools: the interpreter's own when it has one; else the `[build-system] requires` of the committed
`pyproject.toml`, installed by `--provision` into `<setuptools dir>` (`pip install --target`, what a PEP 517
frontend's isolated build environment holds: a stock CPython 3.12+ ships pip only, `Lib/ensurepip`), and put first on
`sys.path` by the selection. `--wheel` builds the wheel itself from a copy of the sources with that setuptools (no
index, no isolation) and prints the payload files the wheel holds, in the same form as the selection.
"""

import json
import os
import shutil
import subprocess
import sys
import zipfile

PAYLOAD = "pythscribe/_runtime/pyths-runtime/"


def has_setuptools():
    try:
        import setuptools  # noqa: F401
    except ImportError:
        return False
    return True


def provision(repo, target):
    """setuptools for this interpreter: its own, else the build requirements installed into `target` (once)."""
    if has_setuptools() or os.path.isdir(os.path.join(target, "setuptools")):
        return
    import tomllib

    with open(os.path.join(repo, "pyproject.toml"), "rb") as fh:
        reqs = tomllib.load(fh)["build-system"]["requires"]
    cmd = [sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "--no-input",
           "--target", target, *reqs]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        shutil.rmtree(target, ignore_errors=True)
        last = (r.stderr or r.stdout).strip().splitlines()[-1:] or ["no output"]
        fail(f"setuptools is not importable by {sys.executable}, and installing the build requirements failed "
             f"(`{' '.join(cmd)}`: {last[0]}); install them for this interpreter: "
             f"`{sys.executable} -m pip install {' '.join(repr(q) for q in reqs)}`")


def wheel_listing(repo, target, scratch):
    """The payload files of a wheel built from a copy of the sources (the setup files, the notices, `pythscribe/`)."""
    src = os.path.join(scratch, "src")
    for f in ("pyproject.toml", "setup.py", "MANIFEST.in", "LICENSE.md"):
        os.makedirs(src, exist_ok=True)
        shutil.copy2(os.path.join(repo, f), src)
    for d in ("third_party", "pythscribe"):
        shutil.copytree(os.path.join(repo, d), os.path.join(src, d),
                        ignore=shutil.ignore_patterns("__pycache__", "_bin", "*.pyc"))
    env = dict(os.environ)
    if os.path.isdir(os.path.join(target, "setuptools")):
        env["PYTHONPATH"] = target
    out = os.path.join(scratch, "dist")
    cmd = [sys.executable, "-m", "pip", "wheel", "--quiet", "--disable-pip-version-check", "--no-deps",
           "--no-build-isolation", "--no-index", "--wheel-dir", out, src]
    r = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if r.returncode != 0:
        fail(f"the wheel did not build (`{' '.join(cmd)}`): {(r.stderr or r.stdout)[-1500:]}")
    (whl,) = [os.path.join(out, w) for w in os.listdir(out) if w.endswith(".whl")]
    with zipfile.ZipFile(whl) as z:
        names = [n[len(PAYLOAD):] for n in z.namelist() if n.startswith(PAYLOAD) and not n.endswith("/")]
    print(json.dumps(sorted(names)))


def fail(msg):
    print(f"pip_selection.py: {msg}", file=sys.stderr)
    raise SystemExit(2)


def main():
    if sys.argv[1:2] == ["--provision"] and len(sys.argv) == 4:
        return provision(os.path.abspath(sys.argv[2]), os.path.abspath(sys.argv[3]))
    if sys.argv[1:2] == ["--wheel"] and len(sys.argv) == 5:
        return wheel_listing(*(os.path.abspath(p) for p in sys.argv[2:]))
    if len(sys.argv) not in (3, 4):
        fail("usage: pip_selection.py <repo root> <payload dir> [<setuptools dir>]")
    repo, payload = (os.path.abspath(p) for p in sys.argv[1:3])
    if len(sys.argv) == 4 and not has_setuptools():
        sys.path.insert(0, os.path.abspath(sys.argv[3]))
    norm = payload.replace(os.sep, "/")
    if not norm.endswith("/_runtime/pyths-runtime"):
        fail(f"{payload}: not a `_runtime/pyths-runtime` payload directory")
    pkg_dir = os.path.dirname(os.path.dirname(payload))
    try:
        from setuptools.command.build_py import build_py
        from setuptools.config.pyprojecttoml import apply_configuration
        from setuptools.dist import Distribution
    except ImportError as e:
        fail(f"setuptools is not importable by {sys.executable} ({e}); install `setuptools>=77` (pyproject build-system)")
    manifest = os.path.join(repo, "MANIFEST.in")
    if os.path.exists(manifest):
        for n, line in enumerate(open(manifest, encoding="utf-8"), 1):
            code = line.split("#", 1)[0]
            if "_runtime" in code:
                fail(f"MANIFEST.in:{n} names the payload ({line.strip()!r}); the manifest arm is not modelled")
    cwd = os.getcwd()
    os.chdir(repo)
    try:
        dist = apply_configuration(Distribution(), os.path.join(repo, "pyproject.toml"))
        cmd = build_py(dist)
        cmd.ensure_finalized()
        # the manifest arm, refused above for the payload: empty (`analyze_manifest` would run `egg_info`)
        cmd.manifest_files = {}
        files = list(cmd.find_data_files("pythscribe", pkg_dir))
    finally:
        os.chdir(cwd)
    out = set()
    for f in files:
        rel = os.path.relpath(os.path.abspath(os.path.join(pkg_dir, f) if not os.path.isabs(f) else f), payload)
        if rel == os.curdir or rel.startswith(os.pardir):
            continue
        out.add(rel.replace(os.sep, "/"))
    print(json.dumps(sorted(out)))


if __name__ == "__main__":
    main()
