"""`tests/_dev_tree.py`: a test that reads a file only the development tree has names the file, and only such a file."""
from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

import _dev_tree
from _dev_tree import ROOT, dev_only, is_dev, present

sys.path.insert(0, str(ROOT / "scripts"))
import gate_registry as gr  # noqa: E402

SUITES = ("tests",)


def named(source: str) -> list[str]:
    """The paths a module names through `@dev_only(...)`: literals, or `*NAME` of a tuple of literals it defines."""
    tree = ast.parse(source)
    tuples = {n.targets[0].id: n.value for n in tree.body if isinstance(n, ast.Assign)
              and isinstance(n.targets[0], ast.Name) and isinstance(n.value, ast.Tuple)}
    out = []
    for f in ast.walk(tree):
        for d in getattr(f, "decorator_list", ()):
            if isinstance(d, ast.Call) and getattr(d.func, "id", None) == "dev_only":
                for a in d.args:
                    out += ([ast.literal_eval(e) for e in tuples[a.value.id].elts] if isinstance(a, ast.Starred)
                            else [ast.literal_eval(a)])
    return out


def shipped(paths) -> list[str]:
    """The paths a published tree has: `dev_only` on one of them hides a test of shipped behaviour."""
    return [p for p in paths if not gr.stripped(ROOT, p)]


def test_dev_only_names_only_files_the_snapshot_strips():
    paths = [p for d in SUITES for f in sorted((ROOT / d).rglob("*.py")) if "dev_only(" in (t := f.read_text(encoding="utf-8"))
             and f.name != Path(__file__).name for p in named(t)]
    assert len(paths) >= 10, paths
    assert shipped(paths) == []


def test_control_dev_only_on_a_shipped_file_is_red():
    src = '@dev_only("tests/_dev_tree.py", "plans/x.py")\ndef test_x(): pass\n'
    assert shipped(named(src)) == ["tests/_dev_tree.py"]
    assert shipped(named('P = ("README.md",)\n' + src.replace('"plans/x.py"', "*P"))) == ["tests/_dev_tree.py", "README.md"]


def test_on_a_published_tree_the_test_goes_with_its_file(tmp_path):
    (tmp_path / "a.py").write_text("")
    f = lambda: None  # noqa: E731
    assert not is_dev(tmp_path)
    assert dev_only("a.py", root=tmp_path)(f) is f and dev_only("a.py", "b.py", root=tmp_path)(f) is None
    assert present(["a.py", "b.py"], tmp_path) == ("a.py",)


def test_on_a_published_tree_a_test_of_the_history_goes(tmp_path):
    f = lambda: None  # noqa: E731
    assert not is_dev(tmp_path)
    assert _dev_tree.dev_history(root=tmp_path)(f) is None
    assert _dev_tree.dev_history("HEAD", root=tmp_path)(f) is None


def _two_commit_repo(root: Path) -> Path:
    """A git repository with two commits, so the history tests do not depend on the checkout they run in (the published
    tree has one commit and is not the development tree)."""
    def git(*a):
        subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
                        *a], check=True, capture_output=True)
    git("init", "-q")
    for n in ("1", "2"):
        (root / "f.txt").write_text(n)
        git("add", "f.txt")
        git("commit", "-q", "-m", n)
    return root


def test_on_the_development_tree_a_test_of_the_history_stays(tmp_path, monkeypatch):
    repo = _two_commit_repo(tmp_path)
    monkeypatch.setattr(_dev_tree, "is_dev", lambda root: True)
    f = lambda: None  # noqa: E731
    assert _dev_tree.dev_history(root=repo)(f) is f
    assert _dev_tree.dev_history("HEAD", "HEAD~1", root=repo)(f) is f


def test_control_on_the_development_tree_a_missing_commit_is_an_error(tmp_path, monkeypatch):
    repo = _two_commit_repo(tmp_path)
    monkeypatch.setattr(_dev_tree, "is_dev", lambda root: True)
    with pytest.raises(LookupError, match="0123456789abcdef0123"):
        _dev_tree.dev_history("HEAD", "0123456789abcdef0123", root=repo)
    with pytest.raises(LookupError, match="HEAD~2"):
        _dev_tree.dev_history("HEAD~2", root=repo)


def test_this_checkout_is_classified(monkeypatch):
    """On the real checkout, whichever kind it is, `dev_history` follows the classifier."""
    f = lambda: None  # noqa: E731
    if is_dev(ROOT):
        assert _dev_tree.dev_history("HEAD", root=ROOT)(f) is f
    else:
        assert _dev_tree.dev_history("HEAD", root=ROOT)(f) is None


def test_control_on_the_development_tree_a_missing_file_is_an_error(tmp_path, monkeypatch):
    (tmp_path / "a.py").write_text("")
    monkeypatch.setattr(_dev_tree, "is_dev", lambda root: True)
    assert present(["a.py"], tmp_path) == ("a.py",)
    for use in (lambda: present(["a.py", "b.py"], tmp_path), lambda: dev_only("b.py", root=tmp_path)):
        with pytest.raises(FileNotFoundError, match="b.py"):
            use()


# ------------------------------------------------------------- the other direction: a removed file read without a guard
CHECKER = "scripts/published_test_reads.py"      # not published: it judges the tree before publication
REMOVED = {"scripts/release.sh", "plans/x/lock.txt"}
UNGUARDED = {
    "a joined path": 'def test_x():\n    assert (REPO / "scripts/release.sh").read_text()\n',
    "a path joined from parts": 'def test_x():\n    assert (REPO / "scripts" / "release.sh").is_file()\n',
    "a module constant": 'LOCK = REPO / "plans" / "x" / "lock.txt"\n',
    "a removed directory": 'def test_x():\n    assert list((REPO / "plans" / "x").glob("*"))\n',
    "a name in a list": 'FILES = ["README.md", "scripts/release.sh"]\n',
    "a local made from the root": 'def test_x():\n    root = REPO\n    assert (root / "scripts/release.sh").read_text()\n',
    "an absence asserted beside a read": 'def test_x():\n    assert not (REPO / "plans").exists() and '
                                         '(REPO / "scripts/release.sh").read_text()\n',
    "a helper of a guarded test": 'def helper():\n    return (REPO / "scripts/release.sh").read_text()\n\n\n'
                                  '@dev_only("scripts/release.sh")\ndef test_x():\n    assert helper()\n',
}
HARMLESS = {
    "guarded": '@dev_only("scripts/release.sh")\ndef test_x():\n    assert (REPO / "scripts/release.sh").read_text()\n',
    "listed through present": 'FILES = present(["README.md", "scripts/release.sh"])\n',
    "a scratch tree": 'def test_x(tmp_path):\n    (tmp_path / "scripts/release.sh").write_text("")\n',
    "a docstring": 'def test_x():\n    "scripts/release.sh"\n',
    "its absence asserted": 'def test_x():\n    assert not (REPO / "scripts" / "release.sh").exists()\n',
    "a published file": 'def test_x():\n    assert (REPO / "scripts/gate_lib.sh").read_text()\n',
}


def _reads(tmp_path: Path, source: str, allowed: dict | None = None) -> list[str]:
    import published_test_reads as R
    (tmp_path / "tests").mkdir(exist_ok=True)
    (tmp_path / "tests/test_p.py").write_text(source, encoding="utf-8")
    return R.problems(tmp_path, {"tests/test_p.py", "scripts/gate_lib.sh", "README.md"}, REMOVED, allowed or {})


@dev_only(CHECKER)
def test_no_published_test_names_a_removed_file():
    import published_test_reads as R
    kept, removed = R.dev_split(ROOT)
    assert "scripts/release.sh" in removed and "tests/_dev_tree.py" in kept
    assert R.problems(ROOT, kept, removed) == []


@dev_only(CHECKER)
def test_control_a_published_test_that_names_a_removed_file_is_red(tmp_path):
    for what, src in UNGUARDED.items():
        assert len(_reads(tmp_path, src)) == 1, what
    for what, src in HARMLESS.items():
        assert _reads(tmp_path, src) == [], what


@dev_only(CHECKER)
def test_control_an_allowed_line_excuses_one_function_and_a_stale_one_is_red(tmp_path):
    one, other = UNGUARDED["a joined path"], UNGUARDED["a joined path"].replace("test_x", "test_y")
    line = {"tests/test_p.py::test_x": "a reason"}
    assert _reads(tmp_path, one, line) == []
    assert ["test_y" in p for p in _reads(tmp_path, one + other, line)] == [True]
    assert ["matches nothing" in p for p in _reads(tmp_path, HARMLESS["guarded"], line)] == [True]
