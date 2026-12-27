"""`conftest.git_tree_at`, THE way a test unpacks a git tree, and its paired control.

The property: the ONLY child process is `git`, started from an argument list (no shell), with the ref and the paths as
given; no `tar` binary runs. A shell pipeline into `tar` fails on Windows with any ref: `cmd.exe` eats the `^` of
`<rev>^1`, Git's GNU tar refuses a drive path, System32's bsdtar reads the tape device. The recorder below sees that
on every host, so the planted old form is RED on Linux as well.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from conftest import REPO, git_tree_at

PATH = "tests/pythscribe/conftest.py"


def _legacy_pipeline(ref: str, paths, dst: Path, repo: Path = REPO) -> str | None:
    """The planted fault: the form the four test sites used (a shell pipeline into an external `tar`)."""
    dst.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(f'git -C "{repo}" archive {ref} "{paths[0]}" | tar -x -C "{dst}"', shell=True,
                       capture_output=True, text=True)
    return None if r.returncode == 0 else r.stderr


def _recorded(monkeypatch, fn, ref: str, dst: Path):
    """Every child process `fn` starts: (argv, shell), recorded where `subprocess` makes one."""
    seen = []
    real = subprocess.Popen

    class Recording(real):
        def __init__(self, args, *a, **kw):
            seen.append((args, bool(kw.get("shell"))))
            super().__init__(args, *a, **kw)

    monkeypatch.setattr(subprocess, "Popen", Recording)
    err = fn(ref, [PATH], dst)
    monkeypatch.setattr(subprocess, "Popen", real)
    return seen, err


def _violations(seen, ref: str) -> list[str]:
    bad = []
    for args, shell in seen:
        argv = [args] if isinstance(args, str) else list(args)
        if shell or isinstance(args, str):
            bad.append(f"a shell child: {args!r}")
        elif Path(str(argv[0])).stem.lower() != "git":
            bad.append(f"a child that is not git: {argv[0]!r}")
        elif ref not in argv or PATH not in argv:
            bad.append(f"git did not get the ref and the path as given: {argv!r}")
    if len(seen) != 1:
        bad.append(f"{len(seen)} children, not one")
    return bad


def _ref() -> str:
    sha = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    return f"{sha}^0"  # a caret: the form a shell takes apart (`cmd.exe`'s escape character)


def test_git_tree_at_starts_only_git_from_an_argument_list(tmp_path, monkeypatch):
    ref = _ref()
    dst = tmp_path / "a dir with spaces"
    seen, err = _recorded(monkeypatch, git_tree_at, ref, dst)
    assert err is None, err
    assert _violations(seen, ref) == [], seen
    want = subprocess.run(["git", "-C", str(REPO), "show", f"{ref}:{PATH}"], capture_output=True, check=True).stdout
    assert (dst / PATH).read_bytes() == want


def test_git_tree_at_reports_a_missing_ref_by_name(tmp_path):
    err = git_tree_at("refs/heads/no-such-branch-for-this-control", [PATH], tmp_path / "d")
    assert err is not None and "no-such-branch-for-this-control" in err, err


def test_control_the_shell_pipeline_into_tar_is_red(tmp_path, monkeypatch):
    """The paired control: the old pipeline, under the same recorder, is refused on every host (a shell child)."""
    ref = _ref()
    seen, _ = _recorded(monkeypatch, _legacy_pipeline, ref, tmp_path / "a dir with spaces")
    bad = _violations(seen, ref)
    assert any(b.startswith("a shell child") for b in bad), (seen, bad)
