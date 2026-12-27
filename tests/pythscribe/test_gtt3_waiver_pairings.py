"""#518 / #482 tranche 3 (GTT3): paired negative controls for still-waived shipped gates.

Each control drives the gate's REAL entrypoint (the committed script, unmodified) over a planted fault and requires
the planted-reason RED, and drives the same entrypoint over the unplanted input and requires GREEN.

public-scrub-safety (scripts/make-public-snapshot.sh release; release.sh Phase 6; dev-only)
  The fixture is a throwaway git repository holding a small source tree, plus an empty mirror repository. The real
  script runs from the fixture as `make-public-snapshot.sh release <v> <mirror>`, exactly as release.sh calls it.
  The planted leaks are GENERATED from the script's own FORBIDDEN pattern: every alternative of the regex becomes a
  literal term, planted
    * in a `.txt` file, which the scrub's sed pass never rewrites -> RED ("ABORT: forbidden internal reference"),
      nothing committed, no tag;
    * in a `.py` file, which the sed pass may rewrite -> either RED as above, or GREEN with a mirror that holds no
      forbidden term (judged by an independent scan of the committed mirror tree, never by the script's own verdict);
    * under a stripped directory (plans/) -> GREEN, the file absent from the mirror (the strip set works; no false RED).
  Vacuity twin: a copy of the script with its content scan neutered ships the .txt leak GREEN, and the independent
  scan finds it -- so the control above is bound to the scan, not to an incidental failure.

The remaining GTT3 controls are below their own headers.

Every pairing has the same shape: the UNCHANGED entrypoint runs on a CLEAN fixture and must be GREEN, then each fault
is planted into a copy of that same fixture and must be RED for its pinned reason. Each observed outcome is also
emitted as a pytest property (`_record`; inert outside a `--junitxml` run). Fixture links go through ONE helper
(`_dir_link`: a symlink, else a directory junction), so every control runs on a Windows host without the symlink
privilege as well as on POSIX.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from conftest import REPO, gate

sys.path.insert(0, str(REPO / "scripts"))
import gate_registry as gr  # noqa: E402

SCRUB = REPO / "scripts" / "make-public-snapshot.sh"


def _record(record_property, gate_id: str, case: str, kind: str, expect: str, observed: str, rc: int | None,
            reason: str = "") -> None:
    """One observed control outcome, as a pytest property. `kind`: clean (expect GREEN), plant (expect RED),
    plant-alt (RED or SCRUBBED both acceptable), boundary (a declared non-RED cell, expect GREEN), invalid (a mutant
    that cannot be built), twin (a vacuity twin), verdict-mutant (a mutant of the gate's own verdict; expect KILLED).
    Called BEFORE the assertion that judges the same outcome, so a failing run is recorded too."""
    record_property("control_case", json.dumps(
        {"gate": gate_id, "case": case, "kind": kind, "expect": expect, "observed": observed, "rc": rc,
         "reason": reason[-300:], "platform": os.name}, sort_keys=True))


from _platform_links import dir_link as _dir_link  # noqa: E402 -- THE shared link helper (symlink, else junction)


# ------------------------------------------------------------------------------------------ public-scrub-safety
def _git_env(tmp: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_AUTHOR_NAME="gtt3", GIT_AUTHOR_EMAIL="gtt3@example.invalid", GIT_COMMITTER_NAME="gtt3",
               GIT_COMMITTER_EMAIL="gtt3@example.invalid", GIT_CONFIG_GLOBAL=str(tmp / "gitconfig"),
               GIT_CONFIG_NOSYSTEM="1", HOME=str(tmp))
    (tmp / "gitconfig").write_text("[init]\n\tdefaultBranch = main\n[tag]\n\tgpgSign = false\n[commit]\n\tgpgSign = false\n",
                                   encoding="utf-8")
    return env


def _git(args: list[str], cwd: Path, env: dict) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=str(cwd), env=env, capture_output=True, text=True, check=False)


def forbidden_terms(script_text: str) -> list[str]:
    """One literal per alternative of the script's FORBIDDEN regex (the scan's own authority, never a copy)."""
    m = re.search(r"^FORBIDDEN='([^']*)'$", script_text, re.M)
    assert m, "FORBIDDEN= not found in make-public-snapshot.sh -- re-aim the control"
    pattern = m.group(1)
    terms = []
    for alt in pattern.split("|"):
        lit = re.sub(r"\\(.)", r"\1", alt)          # an escaped `\.` / `\\` in the regex -> the literal character
        assert re.search(pattern, lit, re.I), (alt, lit)
        terms.append(lit)
    assert len(terms) == len(set(terms)) and len(terms) >= 5, terms
    return terms


def _forbidden_re() -> re.Pattern:
    m = re.search(r"^FORBIDDEN='([^']*)'$", SCRUB.read_text(encoding="utf-8"), re.M)
    assert m
    return re.compile(m.group(1), re.I)


RAW_PIN = "scripts/public_snapshot_raw_terms.txt"
BASE_TREE = {
    "README.md": "# fixture\nA small public project.\n",
    "src/app.py": "def main():\n    return 1\n",
    "docs/guide.txt": "plain text guide\n",
    "plans/internal.md": "internal plan\n",
    # sweep12 (#672) made the snapshot read its committed PUBLISH allow-list and raw-term pin from HEAD and abort
    # without them; the fixture carries both (its own top-level names; no file may hold a raw forbidden term)
    "scripts/public_snapshot_allow.txt": "publish README.md\npublish src\npublish docs\npublish scripts\nstrip plans\n",
    "scripts/public_snapshot_raw_terms.txt": "# the fixture pins no file\n",
}


BYTES_TOOL = "scripts/published_bytes.py"


def _scrub_fixture(tmp: Path, plant: dict[str, str]) -> tuple[Path, Path, dict]:
    env = _git_env(tmp)
    src, mirror = tmp / "src_repo", tmp / "mirror"
    # the snapshot takes its byte check, and that check the scrub it allows, from the commit it publishes
    own = {rel: (REPO / rel).read_text(encoding="utf-8") for rel in (BYTES_TOOL, SCRUB.relative_to(REPO).as_posix())}
    for rel, text in {**BASE_TREE, **own, **plant}.items():
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8", newline="\n")
    mirror.mkdir()
    for d in (src, mirror):
        assert _git(["init", "-q"], d, env).returncode == 0
    assert _git(["add", "-A"], src, env).returncode == 0
    assert _git(["commit", "-q", "-m", "fixture"], src, env).returncode == 0
    return src, mirror, env


def _run_scrub(script: Path, src: Path, mirror: Path, env: dict) -> subprocess.CompletedProcess:
    # which(): Windows' own search finds WSL's bash before the one on PATH (#602)
    # and Git for Windows' tar takes `C:\\x` for a host name, so its paths are given as /c/x
    path = lambda p: re.sub(r"^([A-Za-z]):", lambda m: "/" + m.group(1).lower(), p.as_posix())  # noqa: E731
    return subprocess.run([shutil.which("bash"), path(script), "release", "v9.9.9-gtt3", path(mirror)], cwd=str(src), env=env,
                          capture_output=True, text=True, check=False, timeout=300)


def _mirror_state(mirror: Path, env: dict) -> dict:
    head = _git(["rev-parse", "--verify", "-q", "HEAD"], mirror, env)
    tags = _git(["tag", "--list"], mirror, env).stdout.split()
    files = _git(["ls-files"], mirror, env).stdout.splitlines() if head.returncode == 0 else []
    return {"committed": head.returncode == 0, "tags": tags, "files": files}


def _committed_leaks(mirror: Path, env: dict) -> list[str]:
    """The independent judge: every committed mirror path whose NAME or CONTENT matches FORBIDDEN."""
    rx, hits = _forbidden_re(), []
    for rel in _mirror_state(mirror, env)["files"]:
        blob = _git(["show", f"HEAD:{rel}"], mirror, env).stdout
        if rx.search(rel) or rx.search(blob):
            hits.append(rel)
    return hits


def _public_tree_scrub_absent() -> bool:
    if SCRUB.is_file():
        return False
    assert gr.tree_kind(REPO) == "public" and gr.stripped(REPO, "scripts/make-public-snapshot.sh"), \
        "make-public-snapshot.sh is missing from a DEV tree"
    return True


def _scrub_clean_green(tmp: Path) -> tuple[subprocess.CompletedProcess, dict, list[str]]:
    tmp.mkdir(parents=True, exist_ok=True)
    src, mirror, env = _scrub_fixture(tmp, {})
    r = _run_scrub(SCRUB, src, mirror, env)
    return r, _mirror_state(mirror, env), _committed_leaks(mirror, env)


def _scrub_is_green(r: subprocess.CompletedProcess, st: dict, leaks: list[str]) -> bool:
    return (r.returncode == 0 and "Safety gate passed" in r.stdout and st["committed"]
            and st["tags"] == ["v9.9.9-gtt3"] and leaks == [])


def test_scrub_safety_clean_fixture_is_green_and_commits(tmp_path, record_property):
    if _public_tree_scrub_absent():     # dev-only gate: the scrub script is stripped from the public mirror (R4)
        return
    gate(bool(shutil.which("git")), "git is required")
    r, st, leaks = _scrub_clean_green(tmp_path)
    _record(record_property, "public-scrub-safety", "clean:fixture-repo", "clean", "GREEN",
            "GREEN" if _scrub_is_green(r, st, leaks) else "RED", r.returncode)
    assert r.returncode == 0 and "Safety gate passed" in r.stdout, (r.returncode, r.stdout[-1500:], r.stderr[-1500:])
    assert st["committed"] and st["tags"] == ["v9.9.9-gtt3"], st
    assert "src/app.py" in st["files"] and "plans/internal.md" not in st["files"], st["files"]
    assert leaks == []


def test_scrub_safety_every_generated_forbidden_term_planted_is_red_or_scrubbed(tmp_path, record_property):
    if _public_tree_scrub_absent():
        return
    gate(bool(shutil.which("git")), "git is required")
    r, st, leaks = _scrub_clean_green(tmp_path / "clean")      # the clean fixture every plant below is added to
    _record(record_property, "public-scrub-safety", "clean:fixture-repo(before the plants)", "clean", "GREEN",
            "GREEN" if _scrub_is_green(r, st, leaks) else "RED", r.returncode)
    assert _scrub_is_green(r, st, leaks), (r.returncode, r.stdout[-1500:], r.stderr[-1500:])
    terms = forbidden_terms(SCRUB.read_text(encoding="utf-8"))
    red_txt, py_outcomes, problems = [], {}, []
    for i, term in enumerate(terms):
        for kind, rel in (("txt", "docs/leak.txt"), ("py", "src/leak.py"), ("stripped", "plans/leak.md"),
                          ("unpinned", "docs/leak.txt")):
            case = tmp_path / f"t{i}_{kind}"
            case.mkdir()
            body = f"see {term} for details\n" if kind != "py" else f"NOTE = {term!r}\n"
            plant = {rel: body}
            if kind in ("txt", "py"):
                # sweep12 (#672): a shipped file holding a raw forbidden term aborts BEFORE the scrub unless it is on
                # the reviewed raw-term pin; the txt / py plants are pinned so they reach the sed scrub and the scan
                # this control guards; the `unpinned` plant is the raw-term gate's own RED
                plant[RAW_PIN] = f"# pinned plant\n{rel}\n"
            src, mirror, env = _scrub_fixture(case, plant)
            r = _run_scrub(SCRUB, src, mirror, env)
            st, out = _mirror_state(mirror, env), r.stdout + r.stderr
            if kind == "unpinned":
                raw_red = r.returncode != 0 and f"ABORT: raw forbidden term in '{rel}'" in out
                _record(record_property, "public-scrub-safety", f"plant:term{i}:unpinned", "plant", "RED",
                        "RED" if raw_red and not (st["committed"] or st["tags"]) else "OTHER", r.returncode)
                if not raw_red or st["committed"] or st["tags"]:
                    problems.append(f"unpinned:{term!r}: not the raw-term RED (rc={r.returncode}) {st}: {out[-400:]}")
                continue
            red = r.returncode != 0 and "ABORT: forbidden internal reference" in out
            leaked = [] if red or r.returncode != 0 else _committed_leaks(mirror, env)
            observed = ("RED" if red and not (st["committed"] or st["tags"]) else
                        "RED-but-committed" if red else
                        "OTHER" if r.returncode != 0 else
                        "LEAK" if leaked else
                        "STRIPPED" if rel not in st["files"] else "SCRUBBED")
            case_id = f"term{i}:{kind}"
            if kind == "txt":
                _record(record_property, "public-scrub-safety", f"plant:{case_id}", "plant", "RED", observed,
                        r.returncode, "ABORT: forbidden internal reference" if red else out[-200:])
            elif kind == "py":
                _record(record_property, "public-scrub-safety", f"plant:{case_id}", "plant-alt", "RED|SCRUBBED",
                        observed, r.returncode, "ABORT: forbidden internal reference" if red else "")
            else:
                _record(record_property, "public-scrub-safety", f"boundary:{case_id}", "boundary", "STRIPPED",
                        observed, r.returncode)
            if red and (st["committed"] or st["tags"]):
                problems.append(f"{kind}:{term!r}: RED but the mirror was committed/tagged {st}")
            if kind == "txt":
                if red:
                    red_txt.append(term)
                else:
                    problems.append(f"txt:{term!r}: NOT RED (rc={r.returncode}) -- an unscrubbed leak shipped: "
                                    f"{_committed_leaks(mirror, env)}")
            elif kind == "py":
                if not red:
                    if r.returncode != 0:
                        problems.append(f"py:{term!r}: failed for another reason rc={r.returncode}: {out[-600:]}")
                    elif _committed_leaks(mirror, env):
                        problems.append(f"py:{term!r}: GREEN with a forbidden term in the mirror")
                py_outcomes[term] = "RED" if red else "scrubbed"
            else:  # stripped dir: never a false RED, and the file never ships
                if r.returncode != 0 or rel in st["files"]:
                    problems.append(f"stripped:{term!r}: rc={r.returncode}, shipped={rel in st['files']}: {out[-600:]}")
    assert problems == [], "\n".join(problems)
    assert red_txt == terms, (red_txt, terms)
    # both outcomes occur: the sed pass rewrites some terms (the legacy project names) and leaves others
    assert set(py_outcomes.values()) == {"RED", "scrubbed"}, py_outcomes


def test_scrub_safety_a_published_test_that_needs_a_removed_file_stops_the_snapshot(tmp_path):
    """The snapshot script itself refuses: before a commit, by name, and also when the checker is not in the commit."""
    if _public_tree_scrub_absent():
        return
    gate(bool(shutil.which("git")), "git is required")
    checker = "scripts/published_test_reads.py"
    # the real checker, without the real tree's allowed lines (the fixture has none of those files)
    text = (REPO / checker).read_text(encoding="utf-8")
    text = text.replace("def problems(", "ALLOWED = {}\n\n\ndef problems(", 1)
    allow = BASE_TREE["scripts/public_snapshot_allow.txt"] + "publish tests\n"
    guarded = "@dev_only('plans/internal.md')\ndef test_x():\n    assert open('plans/internal.md').read()\n"
    reads = guarded.split("\n", 1)[1]
    for case, source, ship, want in (("guarded", guarded, True, "GREEN"), ("reads", reads, True, "RED"),
                                     ("no-checker", guarded, False, "RED")):
        plant = {"scripts/public_snapshot_allow.txt": allow, "tests/test_p.py": source, **({checker: text} if ship else {})}
        (tmp_path / case).mkdir()
        src, mirror, env = _scrub_fixture(tmp_path / case, plant)
        r = _run_scrub(SCRUB, src, mirror, env)
        st = _mirror_state(mirror, env)
        if want == "GREEN":
            assert r.returncode == 0 and "Published-tests gate passed" in r.stdout and st["committed"], (case, r.stdout, r.stderr)
            assert checker not in st["files"], "the checker itself is not published"
        else:
            says = ("test_p.py::test_x names ['plans/internal.md']" in r.stdout if ship else f"{checker} is missing" in r.stderr)
            assert r.returncode != 0 and says and not st["committed"], (case, r.returncode, r.stdout, r.stderr)


def test_scrub_safety_neutered_scan_ships_the_leak_and_the_judge_sees_it(tmp_path, record_property):
    """Vacuity twin: with the content scan neutered, the planted .txt leak is committed GREEN -- and the
    independent judge above reports it. The RED of the control is therefore the scan's, not an incidental one."""
    if _public_tree_scrub_absent():
        return
    gate(bool(shutil.which("git")), "git is required")
    text = SCRUB.read_text(encoding="utf-8")
    needle = 'if grep -rniE "$FORBIDDEN" "$dest" --exclude-dir=.git >/dev/null 2>&1; then'
    assert text.count(needle) == 1, "the scan line moved -- re-aim the twin"
    twin = tmp_path / "scrub_twin.sh"
    twin.write_text(text.replace(needle, "if false; then"), encoding="utf-8", newline="\n")
    (tmp_path / "clean").mkdir()
    src, mirror, env = _scrub_fixture(tmp_path / "clean", {})          # the twin on the clean fixture: GREEN, no leak
    r = _run_scrub(twin, src, mirror, env)
    st, leaks = _mirror_state(mirror, env), _committed_leaks(mirror, env)
    _record(record_property, "public-scrub-safety", "clean:fixture-repo(neutered twin)", "clean", "GREEN",
            "GREEN" if _scrub_is_green(r, st, leaks) else "RED", r.returncode)
    assert _scrub_is_green(r, st, leaks), (r.returncode, r.stdout[-1000:], r.stderr[-1000:])
    term = forbidden_terms(text)[0]
    (tmp_path / "case").mkdir()
    src, mirror, env = _scrub_fixture(tmp_path / "case", {"docs/leak.txt": f"see {term}\n",
                                                          RAW_PIN: "# pinned plant\ndocs/leak.txt\n"})
    r = _run_scrub(twin, src, mirror, env)
    leaks = _committed_leaks(mirror, env) if r.returncode == 0 else []
    _record(record_property, "public-scrub-safety", "twin:neutered-scan", "twin", "LEAK-SEEN",
            "LEAK-SEEN" if leaks == ["docs/leak.txt"] else "OTHER", r.returncode)
    assert r.returncode == 0, (r.stdout[-1000:], r.stderr[-1000:])
    assert leaks == ["docs/leak.txt"]


OLD = "pythscr" + "ipt"       # the word the scrub replaces; this file is published, so it must not hold it
# a CRLF file, one the scrub is given and leaves alone, one it rewrites (pinned), one it renames, and LF ones
MIXED = {".gitattributes": "* -text\n", "docs/data.txt": "a\r\nb\r\n", "src/plain.json": "{}\r\n", "src/lf.py": "x = 1\n",
         "src/named.py": f"# {OLD.capitalize()}\r\nx = 1\r\n", "docs/half.md": "one\r\ntwo\n",
         "pyproject.toml": 'testpaths = ["tests", "tools/compiler_kg"]\nexclude = ["a", "b"]\n',
         RAW_PIN: "# pinned\nsrc/named.py\n",
         "scripts/public_snapshot_allow.txt": BASE_TREE["scripts/public_snapshot_allow.txt"] + "publish .gitattributes\npublish pyproject.toml\n"}
CALL = 'check_published_bytes "$DEST" || exit 1\n      git commit'
AFTER_SCRUB = "  # SAFETY GATE \u2014 refuse to publish anything"


def _publish_with_autocrlf(tmp: Path, files: dict[str, str], script: str) -> tuple[subprocess.CompletedProcess, dict[str, bytes]]:
    """(the run, path -> bytes of its new commit) on a machine whose git converts line endings and whose script is `script`.
    The mirror holds an earlier release; {} means that its HEAD is still that commit and that it has no new tag (between a
    commit and its tag, release.sh --recover could not tell that there is something to undo)."""
    tmp.mkdir(parents=True)
    src, mirror, env = _scrub_fixture(tmp, files)
    assert _git(["commit", "-q", "--allow-empty", "-m", "an earlier release"], mirror, env).returncode == 0
    head = lambda: _git(["rev-parse", "HEAD"], mirror, env).stdout  # noqa: E731
    before = head()
    with open(tmp / "gitconfig", "a", encoding="utf-8") as f:
        f.write("[core]\n\tautocrlf = true\n")
    (tmp / "snapshot.sh").write_text(script, encoding="utf-8", newline="\n")
    r = _run_scrub(tmp / "snapshot.sh", src, mirror, env)
    blob = lambda rel: subprocess.run(["git", "show", f"HEAD:{rel}"], cwd=mirror, env=env, capture_output=True, check=True).stdout  # noqa: E731
    if head() == before:
        assert _mirror_state(mirror, env)["tags"] == []
        return r, {}
    return r, {rel: blob(rel) for rel in _mirror_state(mirror, env)["files"]}


def test_the_published_bytes_are_the_tested_bytes(tmp_path):
    if _public_tree_scrub_absent():
        return
    script = SCRUB.read_text(encoding="utf-8")
    assert script.count(CALL) == 1 and script.count(AFTER_SCRUB) == 1
    r, got = _publish_with_autocrlf(tmp_path / "clean", MIXED, script)
    assert r.returncode == 0 and "[published-bytes]" in r.stdout, r.stdout + r.stderr
    want = {k: v.encode() for k, v in {**BASE_TREE, **MIXED}.items() if not k.startswith(("plans/", "scripts/"))}
    want["src/named.py"] = b"# Pythscribe\r\nx = 1\r\n"          # the scrub's word, and the source's line endings
    want["pyproject.toml"] = b'testpaths = ["tests"]\nexclude = ["a", "b"]\n'
    assert got == want
    after = lambda line: script.replace(AFTER_SCRUB, f"  {line}\n{AFTER_SCRUB}")  # noqa: E731
    differs = "is not the source commit's file after the edits"
    # each way to publish other bytes: named, nothing committed; and published by the script without the check
    faults = {
        "git-converts": ({**MIXED, ".gitattributes": "# no rule\n"}, script, "docs/data.txt: its line endings were converted"),
        "sed-converts": (MIXED, after("sed -b -i 's#\\r$##' \"$dest/src/plain.json\""), "src/plain.json: its line endings were converted"),
        "another-edit": (MIXED, after("sed -b -i 's#x = 1#x = 2#' \"$dest\"/src/lf.py"), f"src/lf.py: {differs}"),
        "scrub-does-more": (MIXED, after("sed -b -i 's#x = 1#x = 2#' \"$dest\"/src/named.py"), f"src/named.py: {differs}"),
        # a file the scrub edits by name gets that edit and no other ...
        "named-file-loses-more": (MIXED, after("sed -b -i '/^exclude/d' \"$dest/pyproject.toml\""), f"pyproject.toml: {differs}"),
        # ... and gets it
        "an-edit-that-did-not-happen": (MIXED, after("git -C \"$SRC\" show HEAD:pyproject.toml > \"$dest/pyproject.toml\""),
                                        f"pyproject.toml: {differs}"),
        "a-new-file": (MIXED, after("echo x > \"$dest/docs/new.txt\""), "docs/new.txt: not a file of the source commit"),
    }
    for name, (files, edited, says) in faults.items():
        r, got = _publish_with_autocrlf(tmp_path / name, files, edited)
        assert r.returncode != 0 and says in r.stderr and got == {}, (name, r.stdout, r.stderr)
        r, got = _publish_with_autocrlf(tmp_path / f"{name}-unchecked", files, edited.replace(CALL, "git commit"))
        assert r.returncode == 0 and got, (name, r.stdout, r.stderr)


def test_a_mirror_given_by_a_relative_path_is_the_one_checked(tmp_path):
    if _public_tree_scrub_absent():
        return
    script, absolute = SCRUB.read_text(encoding="utf-8"), 'DEST="$(cd "$DEST" && pwd)"'
    assert script.count(absolute) == 1
    for name, text, ok in (("clean", script, True), ("as-given", script.replace(absolute, ":"), False)):
        (tmp_path / name).mkdir()
        src, mirror, env = _scrub_fixture(tmp_path / name, {})
        (tmp_path / name / "deep").mkdir()
        mirror = mirror.rename(tmp_path / name / "deep" / "mirror")
        (tmp_path / name / "s.sh").write_text(text, encoding="utf-8", newline="\n")
        r = _run_scrub(tmp_path / name / "s.sh", src, Path("../deep/mirror"), env)
        assert ((r.returncode == 0), _mirror_state(mirror, env)["committed"]) == (ok, ok), (name, r.stdout, r.stderr)


PUSH_BY_HAND = re.compile(r"\bgit\b[^\n]*\bpush\b|\bpush\s+(?:origin|--tags|main|v\d)", re.I)


def test_the_release_output_sends_nobody_to_push(tmp_path):
    """main and the tag are pushed by release.sh, after the CI run of the commit is green; the operator reads this output."""
    if _public_tree_scrub_absent():
        return
    script, last = SCRUB.read_text(encoding="utf-8"), '    echo "Nothing is published yet, and nothing is to be pushed by hand'
    assert script.count(last) == 1
    lines = ("", '    echo "NEXT (you): cd \"$DEST\" && git push && git push origin $VERSION"\n', '    echo "then: git -C x push origin main"\n')
    for k, line in enumerate(lines):            # the script as it is, then two ways to say it
        (tmp_path / str(k)).mkdir()
        src, mirror, env = _scrub_fixture(tmp_path / str(k), {})
        (tmp_path / str(k) / "s.sh").write_text(script.replace(last, line + last), encoding="utf-8", newline="\n")
        r = _run_scrub(tmp_path / str(k) / "s.sh", src, mirror, env)
        assert r.returncode == 0 and "scripts/release.sh goes on from here" in r.stdout, r.stdout + r.stderr
        assert bool(PUSH_BY_HAND.search(r.stdout + r.stderr)) is bool(line), r.stdout


def _published_bytes():
    sys.path.insert(0, str(REPO / "scripts"))
    import published_bytes
    return published_bytes


def test_a_scrubbed_rust_file_has_the_layout_of_rustfmt_and_no_other(tmp_path):
    """A name of another length changes where rustfmt breaks a line. Inside a string nothing is layout."""
    if _public_tree_scrub_absent():
        return
    gate(bool(shutil.which("rustfmt")), "rustfmt is required")
    pb = _published_bytes()
    pad = "a" * 76                           # with the longer word one line is 101 columns, with the shorter one 100
    line = lambda word: f'    g("{pad}", "{word}", 1);\n'  # noqa: E731
    source = {"src/a.rs": f'fn f() {{\n    g(\n        "{pad}",\n        "{OLD}",\n        1,\n    );\n}}\n',
              "src/loose.rs": f"fn  f( ) {{ {OLD}() }}\n"}         # not formatted before: only the word changes
    src, public, env = _scrub_fixture(tmp_path, source)
    good = {"src/a.rs": source["src/a.rs"].replace(OLD, "pythscribe"), "src/loose.rs": "fn  f( ) { pythscribe() }\n"}
    good["src/a.rs"] = pb._rustfmt(good["src/a.rs"].encode(), str(tmp_path)).decode()

    def verdict(files):
        for rel, body in files.items():
            (public / rel).parent.mkdir(exist_ok=True)
            (public / rel).write_text(body, encoding="utf-8", newline="\n")
        assert _git(["add", "-A"], public, env).returncode == 0
        return [p.split(":")[0] for p in pb.problems(str(src), "HEAD", str(public))]
    assert verdict(good) == []
    for rel, body in (("src/a.rs", good["src/a.rs"].replace('"pythscribe"', '"pythscribe "')),      # a space in a string
                      ("src/a.rs", good["src/a.rs"].replace("{\n    g(", "{ g(")),
                      ("src/a.rs", good["src/a.rs"].replace("1", "2")), ("src/loose.rs", "fn f() { pythscribe() }\n")):
        assert body != good[rel] and verdict({**good, rel: body}) == [rel], body


def test_the_edits_of_the_published_files(tmp_path):
    """`published` by itself: each edit, what it leaves alone, and `scrub` doing the same to a tree."""
    if _public_tree_scrub_absent():
        return
    pb, word, new = _published_bytes(), OLD.encode(), b"pythscribe"
    rules = pb.rules_of(SCRUB.read_text(encoding="utf-8"))
    ignore = b"a\r\n# Internal/meta agent docs + KG (x)\r\nX.md\r\nGRAPH_REPORT.md\r\nb\r\n"
    cases = {
        f"docs/{OLD}.md": (word + b"\r\n", "docs/pythscribe.md", new + b"\r\n"),
        f"{OLD}/a/{OLD}.bin": (word, "pythscribe/a/pythscribe.bin", word),               # content: not a listed extension
        "tests/conformance/p2w_golden/programs/x.py": (word, "tests/conformance/p2w_golden/programs/x.py", word),
        "sub/pyproject.toml": (b', "tools/compiler_kg"', "sub/pyproject.toml", b', "tools/compiler_kg"'),
        "pyproject.toml": (b'["t", "tools/compiler_kg"]', "pyproject.toml", b'["t"]'),
        ".gitignore": (ignore, ".gitignore", b"a\r\nb\r\n"),
    }
    for path, (old, to, want) in cases.items():
        assert pb.published(path, old, rules, str(tmp_path)) == (to, want), path
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_bytes(old)
    pb.scrub(tmp_path, rules)
    assert {p.relative_to(tmp_path).as_posix(): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == \
        {to: want for _, to, want in cases.values()}
    assert not (tmp_path / OLD).exists()


# ------------------------------------------------------------------------------------------ gen-third-party-notices
# scripts/gen_third_party_notices.py (release.sh Phase 1 regenerates; release.yml runs `--check`). Its old control
# plain-skipped without cargo-about, which the pip gate never provisions. Two legs here, neither ever skips:
#   * FAIL-CLOSED (runs everywhere): with cargo-about hidden, the real CLI in BOTH modes exits non-zero naming the
#     missing prerequisite, prints no OK line, and writes nothing.
#   * DRIFT (runs everywhere): every generated file of third_party/ (each notice, inventory.json,
#     THIRD_PARTY_NOTICES.md, README.md) is mutated in turn -- one byte appended, the file deleted -- plus one stale
#     extra notice; `main(["--check", "--out", <copy>])` must be RED naming exactly that file, and the unmutated copy
#     GREEN. The FRESH side is a real cargo-about generation where cargo-about exists (leg "cargo-about"); where it
#     does not (the pip gate), the committed tree stands in for it (leg "committed stand-in": the comparator is
#     real, the generator is not). Where cargo-about exists, the real CLI is also run end to end on one mutant.
#   The real-generation leg on the release host is the registry drill `gen-third-party-notices-drift` (bin tier:
#   release.sh `controls --tier all`, the run whose Phase 1 already requires cargo-about).
import importlib.util  # noqa: E402

NOTICES = REPO / "scripts" / "gen_third_party_notices.py"
THIRD_PARTY = REPO / "third_party"


def _gen():
    spec = importlib.util.spec_from_file_location("gtt3_gen_notices", NOTICES)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _copy_generated(src: Path, dst: Path, gen) -> None:
    for rel, data in gen.tree(src).items():
        p = dst / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)


def _no_cargo_about_env(tmp: Path) -> dict[str, str]:
    """PATH holds only `cargo` (a COPY of the real one: no link privilege needed on any host), this python and the
    platform's system directory; CARGO_HOME is empty, so cargo's subcommand lookup ($PATH, $CARGO_HOME/bin) cannot
    find `cargo-about`."""
    cargo = shutil.which("cargo")
    gate(cargo is not None, "cargo is required (the generator shells out to it)")
    b = tmp / "bin"
    b.mkdir()
    shutil.copy2(Path(cargo).resolve(), b / Path(cargo).name)   # named cargo[.exe]: a rustup proxy dispatches on it
    system = ([str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32")] if os.name == "nt"
              else ["/usr/bin", "/bin"])
    env = {k: v for k, v in os.environ.items() if k not in ("CARGO_HOME", "PATH")}
    env["PATH"] = os.pathsep.join([str(b), str(Path(sys.executable).parent), *system])
    env["CARGO_HOME"] = str(tmp / "cargo_home")
    env.setdefault("RUSTUP_HOME", str(Path.home() / ".rustup"))
    (tmp / "cargo_home").mkdir()
    return env


def test_notices_fail_closed_without_cargo_about_in_both_modes(tmp_path, record_property):
    env = _no_cargo_about_env(tmp_path)
    probe = subprocess.run(["cargo", "about", "--version"], env=env, capture_output=True, text=True, check=False)
    assert probe.returncode != 0, f"cargo-about still reachable under the hidden env: {probe.stdout}"
    for mode in (["--check"], []):
        out_dir = tmp_path / f"out{len(mode)}"
        argv = [sys.executable, str(NOTICES), *mode, "--out", str(out_dir)]
        r = subprocess.run(argv, env=env, capture_output=True, text=True, check=False, cwd=str(tmp_path), timeout=300)
        out = r.stdout + r.stderr
        closed = (r.returncode != 0 and "cargo-about is not installed" in out and ": OK" not in out
                  and "wrote " not in out and not out_dir.exists())
        _record(record_property, "gen-third-party-notices", f"plant:fail-closed:{'check' if mode else 'generate'}",
                "plant", "RED", "RED" if closed else "OTHER", r.returncode,
                "cargo-about is not installed" if closed else out[-200:])
        assert r.returncode != 0, (mode, out[-1500:])
        assert "cargo-about is not installed" in out and ": OK" not in out and "wrote " not in out, (mode, out[-1500:])
        assert not out_dir.exists(), (mode, sorted(p.name for p in out_dir.rglob("*")))


def _notices_mutants(tree: dict[str, bytes]) -> list[tuple[str, str, str]]:
    """(name, relpath, expected RED line prefix) for every generated file: byte appended / deleted; + one extra."""
    muts = []
    for rel in sorted(tree):
        muts.append((f"byte:{rel}", rel, f"differs: {rel}"))
        muts.append((f"delete:{rel}", rel, f"missing in third_party/: {rel}"))
    muts.append(("extra:notices/999_Planted.txt", "notices/999_Planted.txt", "stale extra in third_party/: notices/999_Planted.txt"))
    return muts


def _apply_notice_mutant(root: Path, name: str, rel: str) -> None:
    p = root / rel
    if name.startswith("byte:"):
        p.write_bytes(p.read_bytes() + b"\n")
    elif name.startswith("delete:"):
        p.unlink()
    else:
        p.write_bytes(b"a planted notice nobody generated\n")


def _run_check_main(gen, fresh: Path, out: Path) -> tuple[int, str]:
    import io
    from contextlib import redirect_stderr, redirect_stdout

    real_generate = gen.generate

    def replay(out_dir: Path) -> dict:            # the fresh side: the generation computed ONCE above
        _copy_generated(fresh, out_dir, gen)
        return {}
    gen.generate = replay
    buf = io.StringIO()
    try:
        with redirect_stdout(buf), redirect_stderr(buf):
            rc = gen.main(["--check", "--out", str(out)])
    finally:
        gen.generate = real_generate
    return rc, buf.getvalue()


def test_notices_check_is_red_on_every_generated_drift_and_green_unmutated(tmp_path, record_property):
    gen = _gen()
    fresh = tmp_path / "fresh" / "third_party"
    if gen.cargo_about_available() is not None:
        leg = "cargo-about"
        gen.generate(fresh)
    else:
        leg = "committed stand-in"
        _copy_generated(THIRD_PARTY, fresh, gen)
    tree = gen.tree(fresh)
    assert {"inventory.json", "THIRD_PARTY_NOTICES.md", "README.md"} <= set(tree), sorted(tree)
    n_notices = sum(1 for k in tree if k.startswith("notices/"))
    assert n_notices == len(json.loads(tree["inventory.json"])["notices"]) and n_notices > 0, n_notices
    clean = tmp_path / "clean" / "third_party"
    _copy_generated(THIRD_PARTY, clean, gen)
    rc, out = _run_check_main(gen, fresh, clean)
    _record(record_property, "gen-third-party-notices", f"clean:unmutated[{leg}]", "clean", "GREEN",
            "GREEN" if rc == 0 and "gen_third_party_notices --check: OK" in out else "RED", rc)
    assert rc == 0 and "gen_third_party_notices --check: OK" in out, (leg, out[-2000:])
    muts = _notices_mutants(tree)
    assert len(muts) == 2 * len(tree) + 1
    survivors = []
    for i, (name, rel, want) in enumerate(muts):
        case = tmp_path / f"m{i}" / "third_party"
        _copy_generated(THIRD_PARTY, case, gen)
        _apply_notice_mutant(case, name, rel)
        rc, out = _run_check_main(gen, fresh, case)
        lines = [ln.strip() for ln in out.splitlines()]
        red = rc == 1 and "gen_third_party_notices --check: RED (1):" in out and want in lines
        _record(record_property, "gen-third-party-notices", f"plant:{name}[{leg}]", "plant", "RED",
                "RED" if red else ("RED-wrong-reason" if rc == 1 else "GREEN" if rc == 0 else "OTHER"), rc,
                want if red else out[-200:])
        if not red:
            survivors.append((name, rc, out[-400:]))
    assert survivors == [], (leg, survivors)
    print(f"[gtt3] notices drift leg={leg}: {len(muts)} mutants RED, unmutated GREEN")
    if leg == "cargo-about":                       # the real CLI end to end, once each way
        r = subprocess.run([sys.executable, str(NOTICES), "--check", "--out", str(clean)], capture_output=True,
                           text=True, check=False, timeout=900)
        _record(record_property, "gen-third-party-notices", "clean:real-cli[cargo-about]", "clean", "GREEN",
                "GREEN" if r.returncode == 0 and "--check: OK" in r.stdout else "RED", r.returncode)
        assert r.returncode == 0 and "--check: OK" in r.stdout, (r.stdout[-800:], r.stderr[-800:])
        _apply_notice_mutant(clean, *muts[0][:2])
        r = subprocess.run([sys.executable, str(NOTICES), "--check", "--out", str(clean)], capture_output=True,
                           text=True, check=False, timeout=900)
        _record(record_property, "gen-third-party-notices", f"plant:real-cli:{muts[0][0]}[cargo-about]", "plant", "RED",
                "RED" if r.returncode == 1 and muts[0][2] in r.stderr else "OTHER", r.returncode, muts[0][2])
        assert r.returncode == 1 and muts[0][2] in r.stderr, (r.stdout[-800:], r.stderr[-800:])


# ------------------------------------------------------------------------------------------ libinterop-suite
# tests/libinterop/run.mjs (ci.yml): each library has a TSX reference (the oracle) and a .ps twin (the system under
# test) driven by ONE spec through both tracks. Controls, all through the REAL run.mjs on a scratch copy of the suite
# (its node_modules linked, never reinstalled):
#   * GREEN-before: the real run.mjs on the real tree prints its pinned PASS line (it installs deps on first use, as
#     in CI), and the scratch copy reproduces it.
#   * TWIN DIVERGENCE (generated): in EVERY .ps twin, one string literal that its spec asserts on (a literal of the
#     .ps file that also occurs in the spec importing it) gets a planted character -- one run, every twin at once.
#     RED, and every spec file reports a failing `[ps]` test while no `[tsx]` test fails: each twin's divergence is
#     seen, and attributed to the twin, not the oracle.
#   * SHAPE (the new pin in run.mjs): a deleted spec, a dropped `ps` track, an `it.skip`, an `it.only`, an added
#     passing test -> each RED with "SUITE SHAPE RED"; before the pin every one of them exited 0.
LIB = REPO / "tests" / "libinterop"
LIB_PASS = re.compile(r"^\[libinterop\] PASS (\d+) tests / (\d+) spec files \(pinned\)$", re.M)


def _li_run(run_mjs: Path) -> subprocess.CompletedProcess:
    from conftest import gate_node
    env = os.environ | {"PYTHS_BIN": _li_pyths(), "CI": ""}
    return subprocess.run([gate_node(), str(run_mjs)], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=env, cwd=str(run_mjs.parent), timeout=900)


def _li_pyths() -> str:
    exe = "pyths.exe" if os.name == "nt" else "pyths"
    for cand in (os.environ.get("PYTHS_BIN"), os.environ.get("PYTHSCRIBE_PYTHS"), str(REPO / "target" / "release" / exe)):
        if cand and Path(cand).is_file():
            return cand
    gate(False, f"no pyths binary (set PYTHS_BIN or build target/release/{exe})")
    raise AssertionError("unreachable")


def _li_green_real() -> str:
    r = _li_run(LIB / "run.mjs")
    m = LIB_PASS.search(r.stdout)
    assert r.returncode == 0 and m, (r.stdout[-3000:], r.stderr[-2000:])
    assert (LIB / "node_modules").is_dir()
    return m.group(0)


def _li_tree(tmp: Path) -> Path:
    d = tmp / "tests" / "libinterop"
    shutil.copytree(LIB, d, ignore=shutil.ignore_patterns("node_modules"))
    _dir_link(d / "node_modules", LIB / "node_modules")
    return d


def _li_twin_pairs(d: Path) -> list[tuple[Path, Path]]:
    pairs = []
    for spec in sorted((d / "specs").glob("*.behavior.test.ts")):
        imps = re.findall(r"from '\.\./components/([A-Za-z0-9_]+)\.ps'", spec.read_text(encoding="utf-8"))
        assert len(imps) == 1, (spec.name, imps)
        pairs.append((spec, d / "components" / f"{imps[0]}.ps"))
    return pairs


def _li_plant_divergence(spec: Path, twin: Path) -> str:
    """Plant one character into a string literal of the twin that the spec asserts on. The literal is chosen by how
    directly the spec observes it: an exact expected value (`toBe('L')`), else an exact quoted query argument
    (`'L'`: a role name, a test id), else a substring of a longer expected string (a class list) -- first in that
    order, first occurrence in the twin. (A literal the spec only spells, such as a form field name the twin uses
    internally, is not an observation: a plant there is rightly invisible to the suite.)"""
    ps, sp = twin.read_text(encoding="utf-8"), spec.read_text(encoding="utf-8")
    lits = [m for m in re.finditer(r"""(["'])([^"'\n]{3,})\1""", ps)
            if not m.group(2).startswith(("./", "../", "@", "react"))]
    tiers = (lambda lit: f"toBe('{lit}')" in sp or f'toBe("{lit}")' in sp,
             lambda lit: f"'{lit}'" in sp or f'"{lit}"' in sp,
             lambda lit: lit in sp)
    for observed in tiers:
        for m in lits:
            if observed(m.group(2)):
                twin.write_text(ps[: m.end(2)] + "§" + ps[m.end(2):], encoding="utf-8")
                return m.group(2)
    raise AssertionError(f"no spec-asserted literal found in {twin.name} -- re-aim the generator")


def _li_failures(out: str) -> list[tuple[str, str]]:
    """(spec file, test path) of every failed test in vitest's default report. The report is coloured wherever vitest
    decides it may be (a CI runner; not under an agent), so the colour codes are taken out before the lines are read."""
    out = re.sub(r"\x1b\[[0-9;]*m", "", out)
    return sorted(set(re.findall(r"FAIL\s+specs/(\S+\.behavior\.test\.ts) > (.+?)\s*$", out, re.M)))


def _li_clean_copy(tmp: Path, real: str, record_property, case: str) -> Path:
    """The clean fixture: a scratch copy of the suite; the unchanged run.mjs must print the real tree's pinned PASS line."""
    d = _li_tree(tmp)
    r = _li_run(d / "run.mjs")
    green = r.returncode == 0 and real in r.stdout
    _record(record_property, "libinterop-suite", case, "clean", "GREEN", "GREEN" if green else "RED", r.returncode,
            real if green else r.stdout[-200:])
    assert green, (real, r.stdout[-2000:], r.stderr[-2000:])
    return d


def test_libinterop_green_before_and_every_twin_divergence_is_red_on_its_ps_track(tmp_path, record_property):
    real = _li_green_real()
    d = _li_clean_copy(tmp_path, real, record_property, "clean:scratch-copy(twins)")
    pairs = _li_twin_pairs(d)
    assert len(pairs) == int(LIB_PASS.search(real).group(2)), pairs
    planted = {spec.name: _li_plant_divergence(spec, twin) for spec, twin in pairs}
    r = _li_run(d / "run.mjs")
    out = r.stdout + r.stderr
    assert r.returncode == 1 and not LIB_PASS.search(r.stdout), out[-3000:]
    fails = _li_failures(out)
    assert not [f for f in fails if "[tsx]" in f[1]], ("an ORACLE test failed under a twin-only plant", fails)
    unseen = [s for s in planted if not any(f[0] == s and "[ps]" in f[1] for f in fails)]
    tsx_failed = [f for f in fails if "[tsx]" in f[1]]
    for s in sorted(planted):
        seen = r.returncode == 1 and not LIB_PASS.search(r.stdout) and s not in unseen
        _record(record_property, "libinterop-suite", f"plant:twin-divergence:{s}", "plant", "RED",
                ("RED" if not tsx_failed else "RED-oracle-also-failed") if seen else "NOT-SEEN", r.returncode,
                f"[ps] failure in {s}" if seen else "")
    assert unseen == [], (unseen, planted, fails, out[-3000:])


def _li_shape_mutants(d: Path) -> list[tuple[str, callable]]:
    specs = sorted((d / "specs").glob("*.behavior.test.ts"))
    first = specs[0]

    def sub(old: str, new: str, count: int = 1):
        def f():
            t = first.read_text(encoding="utf-8")
            assert old in t, (first.name, old)
            first.write_text(t.replace(old, new, count), encoding="utf-8")
        return f

    def drop_ps_track():
        t = first.read_text(encoding="utf-8")
        new = re.sub(r"^\s*\['ps', \w+\],\n", "", t, count=1, flags=re.M)
        assert new != t, first.name
        first.write_text(new, encoding="utf-8")
    def add_passing_test():
        t = first.read_text(encoding="utf-8")
        first.write_text(t + "\ndescribe('gtt3 extra', () => { it('passes', () => { expect(1).toBe(1) }) })\n",
                         encoding="utf-8")
    return [("spec-deleted", lambda: specs[-1].unlink()), ("ps-track-dropped", drop_ps_track),
            ("it-skip", sub("  it(", "  it.skip(")), ("it-only", sub("  it(", "  it.only(")),
            ("passing-test-added", add_passing_test)]


def test_libinterop_suite_shape_is_pinned(tmp_path, record_property):
    real = _li_green_real()
    probe = _li_clean_copy(tmp_path / "probe", real, record_property, "clean:scratch-copy(shape)")
    names = [n for n, _ in _li_shape_mutants(probe)]
    survivors = []
    for i, name in enumerate(names):
        d = _li_tree(tmp_path / f"s{i}")
        dict(_li_shape_mutants(d))[name]()
        r = _li_run(d / "run.mjs")
        out = r.stdout + r.stderr
        red = r.returncode == 1 and "[libinterop] SUITE SHAPE RED" in out and not LIB_PASS.search(r.stdout)
        _record(record_property, "libinterop-suite", f"plant:shape:{name}", "plant", "RED",
                "RED" if red else ("GREEN" if r.returncode == 0 else "RED-wrong-reason"), r.returncode,
                "[libinterop] SUITE SHAPE RED" if red else out[-200:])
        if not red:
            survivors.append((name, r.returncode, out[-800:]))
    assert survivors == [], survivors


# ------------------------------------------------------------------------------------------ acceptor-demo
# examples/constrained-decoding/acceptor_demo.py (ci.yml): grammar/pyths.lark must ACCEPT every gradeable completion
# of the baseline-001 corpus (no false reject: a grammar reject `pyths check` accepts) and REJECT every Tier-1b
# malformed mutation. Controls through the real script on a scratch copy (script + grammar + corpus):
#   * COUNT (the new pin): an empty corpus and a corpus with one gradeable completion removed -> "CORPUS COUNT RED"
#     (before the pin, both reported a sound acceptor over less);
#   * FALSE ACCEPT (generated from the grammar): every `":" suite` of the grammar made optional (`[":"] suite`), one
#     at a time. RED ("LEAKS") is required for every header keyword that is the FIRST compound header of some
#     accepted completion -- Tier-1b's drop_colon mutates only the first header, so a colon made optional on a header
#     that is never first is invisible BY THE GATE'S DESIGN: that set is computed from the corpus with the demo's own
#     functions, asserted, and reported as the measured boundary. A mutant whose grammar no longer builds is invalid
#     (excluded, and must stay rare).
#   * FALSE REJECT (generated): every alternative of `?compound_stmt` dropped, one at a time -> RED ("FALSE rejects")
#     for every alternative the corpus uses.
ACC = REPO / "examples" / "constrained-decoding" / "acceptor_demo.py"
GRAMMAR = REPO / "grammar" / "pyths.lark"
ACC_RAW = "examples/cloudflare-bench/gen_eval/raw/baseline-001"


def _acc_tree(tmp: Path, grammar_text: str | None = None) -> Path:
    for rel in ("examples/constrained-decoding/acceptor_demo.py", "grammar/pyths.lark"):
        (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / rel, tmp / rel)
    shutil.copytree(REPO / ACC_RAW, tmp / ACC_RAW)
    if grammar_text is not None:
        (tmp / "grammar" / "pyths.lark").write_text(grammar_text, encoding="utf-8", newline="\n")
    return tmp / "examples" / "constrained-decoding" / "acceptor_demo.py"


def _acc_run(script: Path) -> tuple[int, str]:
    r = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                       env=os.environ | {"PYTHS_BIN": _li_pyths()}, timeout=1200)
    return r.returncode, r.stdout + r.stderr


def _acc_module():
    from conftest import gate_import
    gate_import("lark")
    os.environ.setdefault("PYTHS_BIN", _li_pyths())
    spec = importlib.util.spec_from_file_location("gtt3_acceptor_demo", ACC)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _first_header_keywords(mod) -> set[str]:
    """The header keyword Tier-1b's drop_colon actually mutates: the first `_HEADER` line ending ':' of every accepted
    completion (the demo's own corpus loader, parser and header regex)."""
    parser, out = mod.build_parser(), set()
    for c in mod.load_completions():
        if c["gradeable"] and mod.accepts(parser, c["source"]):
            for ln in c["source"].split("\n"):
                m = mod._HEADER.match(ln)
                if m and ln.rstrip().endswith(":"):
                    out.add(m.group(1))
                    break
    return out


def _colon_mutants(g: str) -> list[tuple[str, str]]:
    """(header keyword, grammar) for every `":" suite`: the keyword is the first alphabetic literal of the rule segment
    that ends at that colon (after the previous `suite`, `|` or the rule start)."""
    out = []
    for m in re.finditer(r'":" suite', g):
        seg = re.split(r"suite|\||^", g[g.rfind("\n", 0, m.start()) + 1: m.start()])[-1]
        kws = re.findall(r'"([a-z]+)"', seg)
        assert kws, seg
        out.append((kws[0], g[: m.start()] + '[":"] suite' + g[m.end():]))
    return out


def _compound_alternatives(g: str) -> tuple[re.Match, list[str]]:
    m = re.search(r"^\?compound_stmt: (.+(?:\n\s+\|.+)*)", g, re.M)
    assert m, "?compound_stmt not found -- re-aim the control"
    return m, [a.strip() for a in m.group(1).replace("\n", " ").split("|")]


def _acc_verdict(rc: int, out: str) -> str:
    if rc == 0 and "SOUND ACCEPTOR" in out and "CORPUS COUNT RED" not in out:
        return "GREEN"
    return "RED" if rc == 1 else "OTHER"


def _acc_clean(tmp: Path, record_property, case: str) -> None:
    """The clean fixture: a scratch copy of script + grammar + corpus; the unchanged demo must call it SOUND."""
    rc, out = _acc_run(_acc_tree(tmp))
    _record(record_property, "acceptor-demo", case, "clean", "GREEN", _acc_verdict(rc, out), rc)
    assert _acc_verdict(rc, out) == "GREEN", out[-2000:]


def test_acceptor_demo_green_before_and_corpus_count_is_pinned(tmp_path, record_property):
    _acc_module()
    rc, out = _acc_run(ACC)
    _record(record_property, "acceptor-demo", "clean:real-tree", "clean", "GREEN", _acc_verdict(rc, out), rc)
    assert rc == 0 and "SOUND ACCEPTOR" in out and "CORPUS COUNT RED" not in out, out[-2000:]
    _acc_clean(tmp_path / "green", record_property, "clean:scratch-copy(count)")
    # empty corpus
    s = _acc_tree(tmp_path / "empty")
    raw = tmp_path / "empty" / ACC_RAW
    for f in raw.iterdir():
        f.unlink()
    rc, out = _acc_run(s)
    red = rc == 1 and "CORPUS COUNT RED" in out and "SOUND ACCEPTOR" not in out
    _record(record_property, "acceptor-demo", "plant:count:empty-corpus", "plant", "RED",
            "RED" if red else _acc_verdict(rc, out), rc, "CORPUS COUNT RED" if red else out[-200:])
    assert red, out[-2000:]
    # one gradeable completion removed
    s = _acc_tree(tmp_path / "shrunk")
    mod = _acc_module()
    victim = next(c["name"] for c in mod.load_completions() if c["gradeable"])
    (tmp_path / "shrunk" / ACC_RAW / victim).unlink()
    rc, out = _acc_run(s)
    red = rc == 1 and "CORPUS COUNT RED" in out and "gradeable 484 != pinned 485" in out
    _record(record_property, "acceptor-demo", "plant:count:one-gradeable-removed", "plant", "RED",
            "RED" if red else _acc_verdict(rc, out), rc, "gradeable 484 != pinned 485" if red else out[-200:])
    assert red, out[-2000:]


def test_acceptor_demo_generated_grammar_mutants_are_red_or_the_measured_boundary(tmp_path, record_property):
    mod = _acc_module()
    _acc_clean(tmp_path / "clean", record_property, "clean:scratch-copy(grammar)")
    first = _first_header_keywords(mod)
    g = GRAMMAR.read_text(encoding="utf-8")
    colon = _colon_mutants(g)
    assert len(colon) >= 10, colon
    killed, boundary, invalid, survivors = set(), set(), [], []
    for i, (kw, text) in enumerate(colon):
        rc, out = _acc_run(_acc_tree(tmp_path / f"c{i}", text))
        case = f"colon-optional:{kw}#{i}"
        if "GrammarError" in out or ("Traceback" in out and "lark" in out):
            invalid.append(kw)
            _record(record_property, "acceptor-demo", f"invalid:{case}", "invalid", "INVALID", "INVALID", rc)
        elif rc == 1 and ("LEAKS (grammar accepted a malformed mutation)" in out or "FALSE rejects" in out):
            killed.add(kw)
            _record(record_property, "acceptor-demo", f"plant:{case}", "plant" if kw in first else "plant-alt",
                    "RED" if kw in first else "RED|GREEN", "RED", rc, "LEAKS" if "LEAKS" in out else "FALSE rejects")
        elif rc == 0 and kw not in first:
            boundary.add(kw)
            _record(record_property, "acceptor-demo", f"boundary:{case}", "boundary", "GREEN", "GREEN", rc,
                    "never a first compound header in the corpus")
        else:
            survivors.append((kw, rc, out[-600:]))
            _record(record_property, "acceptor-demo", f"plant:{case}", "plant", "RED", _acc_verdict(rc, out), rc)
    assert survivors == [], survivors
    assert first & {kw for kw, _ in colon} <= killed, (first, killed)
    assert len(invalid) <= 2, invalid
    m, alts = _compound_alternatives(g)
    used_missing = []
    for i, alt in enumerate(alts):
        kept = [a for a in alts if a != alt]
        text = g[: m.start(1)] + " | ".join(kept) + g[m.end(1):]
        rc, out = _acc_run(_acc_tree(tmp_path / f"a{i}", text))
        red = rc == 1 and re.search(r"FALSE rejects of valid code \(real grammar gaps\): [1-9]", out)
        _record(record_property, "acceptor-demo", f"{'plant' if red or rc != 0 else 'boundary'}:alternative-dropped:{alt}",
                "plant" if red or rc != 0 else "boundary", "RED" if red or rc != 0 else "GREEN",
                "RED" if red else _acc_verdict(rc, out), rc,
                "FALSE rejects" if red else "never reached by the corpus" if rc == 0 else out[-200:])
        if not red:
            used_missing.append((alt, rc, out[-400:]))
    # every compound alternative the corpus reaches is load-bearing; the ones it never reaches are named
    unreached = {a for a, rc, _ in used_missing if rc == 0}
    assert all(rc == 0 for _, rc, _ in used_missing), used_missing
    assert len(unreached) < len(alts) and {"funcdef", "if_stmt", "for_stmt"}.isdisjoint(unreached), unreached
    print(f"[gtt3] acceptor: colon mutants killed {sorted(killed)}; boundary (never a first header) {sorted(boundary)}; "
          f"invalid {invalid}; compound alternatives never reached by the corpus {sorted(unreached)}")


# ------------------------------------------------------------------------------------------ test-readme
# scripts/test-readme.mjs (ci.yml): every executable README / docs block compiles (and named README programs run).
# The pairing, all through the UNCHANGED script on a scratch copy (script + the three judged docs; runtime/ linked):
#   * CLEAN fixture: the real docs, with each known pre-existing doc defect repaired IN THE COPY (README_DOC_REPAIRS:
#     a line the compiler rightly refuses is removed, so its block is still judged and the judged count is the real
#     tree's). The script must exit 0 with fail 0 and its GREEN line. A repair whose line is gone from the real docs
#     is a no-op, so the fixture becomes the real docs once the doc is fixed.
#   * PLANTED, into copies of that clean fixture: a failing block appended to EACH judged doc -> exit 1, fail 1,
#     named `FAIL <doc>:<line> [python]`; every executable fence relabelled `text` -> "JUDGED-COUNT RED: 0".
#   * VERDICT MUTANTS of the script itself, each of which the pairing must kill: the final verdict made unconditional
#     (`if (true)`: the clean fixture goes RED) or vacuous (`if (false)`: a planted block stays GREEN), and the judged
#     floor zeroed (the relabelled fixture stays GREEN).
README_DOCS = ("README.md", "docs/language-reference.md", "docs/multi-file-apps.md")
SUMMARY = re.compile(r"^pass: (\d+)  fail: (\d+)  excluded: (\d+)  skipped: (\d+)$", re.M)
README_GREEN = "S4 README/docs verbatim suite: GREEN"
# (doc, the exact line removed in the clean fixture, why the real docs fail there)
README_DOC_REPAIRS = (
    ("docs/language-reference.md", 'from os import path               # → import { path } from "os";',
     "`os` is refused at compile time; the doc's import example predates the refusal"),
)
README_VERDICT_MUTANTS = (
    # (name, anchor, replacement, the fixture it runs on, the outcome that KILLS it)
    ("verdict-always-red", "if (failures.length) {", "if (true) {", "clean", "not GREEN"),
    ("verdict-never-red", "if (failures.length) {", "if (false) {", "plant:README.md", "not RED"),
    ("judged-floor-zero", "const MIN_JUDGED = 100;", "const MIN_JUDGED = 0;", "relabelled", "not RED"),
)


def _rd_tree(tmp: Path, script_text: str | None = None) -> Path:
    """A scratch copy of the gate: the unchanged script (or a verdict mutant of it) + the CLEAN docs fixture."""
    for rel in ("scripts/test-readme.mjs", *README_DOCS):
        (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / rel, tmp / rel)
    for doc, line, _why in README_DOC_REPAIRS:
        p = tmp / doc
        lines = p.read_text(encoding="utf-8").split("\n")
        hits = [i for i, ln in enumerate(lines) if ln.strip() == line]
        assert len(hits) <= 1, (doc, line, hits)
        p.write_text("\n".join(ln for i, ln in enumerate(lines) if i not in hits), encoding="utf-8")
    if script_text is not None:
        (tmp / "scripts" / "test-readme.mjs").write_text(script_text, encoding="utf-8")
    # the script links <root>/runtime into its workspace as `pyths-runtime` (README `node x.js` steps import it)
    _dir_link(tmp / "runtime", REPO / "runtime")
    return tmp / "scripts" / "test-readme.mjs"


def _rd_run(script: Path) -> tuple[int, str]:
    from conftest import gate_node
    r = subprocess.run([gate_node(), str(script)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                       env=os.environ | {"PYTHS_BIN": _li_pyths()}, cwd=str(script.parents[1]), timeout=900)
    return r.returncode, r.stdout + r.stderr


def _rd_verdict(rc: int, out: str) -> str:
    m = SUMMARY.search(out)
    if rc == 0 and m and int(m.group(2)) == 0 and README_GREEN in out:
        return "GREEN"
    return "RED" if rc == 1 else "OTHER"


def _rd_plant_block(root: Path, doc: str) -> None:
    p = root / doc
    p.write_text(p.read_text(encoding="utf-8") + "\n```python\ndef gtt3_planted(:\n    pass\n```\n", encoding="utf-8")


def _rd_relabel(root: Path) -> None:
    for doc in README_DOCS:
        p = root / doc
        p.write_text(re.sub(r"^(\s*)```(python|ps|bash)\s*$", r"\1```text", p.read_text(encoding="utf-8"), flags=re.M),
                     encoding="utf-8")


def _rd_fixture(tmp: Path, which: str, script_text: str | None = None) -> Path:
    s = _rd_tree(tmp, script_text)
    if which.startswith("plant:"):
        _rd_plant_block(tmp, which.split(":", 1)[1])
    elif which == "relabelled":
        _rd_relabel(tmp)
    else:
        assert which == "clean", which
    return s


def _rd_clean(tmp: Path, record_property, case: str) -> tuple[int, int]:
    rc, out = _rd_run(_rd_fixture(tmp, "clean"))
    m = SUMMARY.search(out)
    _record(record_property, "test-readme", case, "clean", "GREEN", _rd_verdict(rc, out), rc,
            m.group(0) if m else out[-200:])
    assert _rd_verdict(rc, out) == "GREEN", out[-2500:]
    return int(m.group(1)), int(m.group(2))


def test_readme_clean_fixture_is_green_and_each_planted_failing_block_is_red_and_named(tmp_path, record_property):
    passed, failed = _rd_clean(tmp_path / "clean", record_property, "clean:docs-fixture")
    assert failed == 0 and passed >= 100, (passed, failed)
    for i, doc in enumerate(README_DOCS):
        rc, out = _rd_run(_rd_fixture(tmp_path / f"plant{i}", f"plant:{doc}"))
        m = SUMMARY.search(out)
        named = re.search(rf"^  FAIL {re.escape(doc)}:\d+ \[python\]", out, re.M)
        red = rc == 1 and m is not None and (int(m.group(1)), int(m.group(2))) == (passed, 1) and named is not None
        _record(record_property, "test-readme", f"plant:failing-block:{doc}", "plant", "RED",
                "RED" if red else _rd_verdict(rc, out), rc, named.group(0).strip() if red else out[-200:])
        assert red, (doc, out[-1500:])


def test_readme_judged_count_floor_is_red_when_executable_fences_are_relabelled(tmp_path, record_property):
    _rd_clean(tmp_path / "clean", record_property, "clean:docs-fixture(floor)")
    rc, out = _rd_run(_rd_fixture(tmp_path / "relabelled", "relabelled"))
    red = rc == 1 and "JUDGED-COUNT RED: 0 blocks/steps judged" in out and README_GREEN not in out
    _record(record_property, "test-readme", "plant:fences-relabelled-text", "plant", "RED",
            "RED" if red else _rd_verdict(rc, out), rc, "JUDGED-COUNT RED: 0" if red else out[-200:])
    assert red, out[-1500:]


@pytest.mark.parametrize("name,anchor,replacement,fixture,kill", README_VERDICT_MUTANTS,
                         ids=[m[0] for m in README_VERDICT_MUTANTS])
def test_readme_pairing_kills_each_verdict_mutant_of_the_script(tmp_path, record_property, name, anchor, replacement,
                                                                fixture, kill):
    """The pairing above, run against a mutant of test-readme.mjs's own verdict: the expectation it breaks (clean GREEN
    or planted RED) is the kill. `verdict-always-red` is the mutant a delta-only pairing (planted = baseline + 1 against an
    arbitrary baseline) cannot see: only a clean fixture that must be GREEN catches it."""
    text = (REPO / "scripts" / "test-readme.mjs").read_text(encoding="utf-8")
    assert text.count(anchor) == 1, f"{name}: the anchor moved -- re-aim the mutant"
    _rd_clean(tmp_path / "clean", record_property, f"clean:docs-fixture(for {name})")
    if fixture != "clean":      # the unmutated script is RED on this fixture: a mutant that is not RED there is killed
        rc0, out0 = _rd_run(_rd_fixture(tmp_path / "unmutated", fixture))
        _record(record_property, "test-readme", f"plant:{fixture}(unmutated script, for {name})", "plant", "RED",
                _rd_verdict(rc0, out0), rc0)
        assert _rd_verdict(rc0, out0) == "RED", (name, out0[-1500:])
    rc, out = _rd_run(_rd_fixture(tmp_path / "mutant", fixture, text.replace(anchor, replacement)))
    v = _rd_verdict(rc, out)
    killed = v != "GREEN" if kill == "not GREEN" else v != "RED"
    _record(record_property, "test-readme", f"verdict-mutant:{name}", "verdict-mutant", "KILLED",
            "KILLED" if killed else "SURVIVED", rc, f"on the {fixture} fixture the mutant is {v}")
    assert killed, (name, v, out[-1500:])


# ------------------------------------------------------------------------------------------ the proposed registry
# scripts/gate_registry.py is H5-protected: the GTT3 rows (six waivers dropped, their controls registered, the
# `gen-third-party-notices-drift` bin-tier drill, WAIVER_CEILING 18 -> 12) are committed as
# plans/gtt3_gate_registry.patch. Until the owner applies it, it is applied to a temp copy here and its `check` must
# add no problem to this tree's own (GREEN when the tree is) with a TIGHT ceiling; once applied, the real file is
# checked instead.
GTT3_PATCH = REPO / "plans" / "gtt3_gate_registry.patch"
GTT3_PAIRED = ("public-scrub-safety", "gen-third-party-notices", "wheel-m1-spots", "libinterop-suite", "acceptor-demo",
               "test-readme")


def _gtt3_registry():
    import types
    real = REPO / "scripts" / "gate_registry.py"
    text = real.read_text(encoding="utf-8")
    if "gen-third-party-notices-drift" not in text:
        if not GTT3_PATCH.is_file():          # the public tree: plans/ is stripped, and so is the unapplied proposal
            assert gr.tree_kind(REPO) == "public"
            return None
        tmp = Path(tempfile.mkdtemp(prefix="gtt3-registry-"))
        (tmp / "scripts").mkdir()
        shutil.copy2(real, tmp / "scripts" / "gate_registry.py")
        r = subprocess.run(["git", "apply", str(GTT3_PATCH)], cwd=str(tmp), capture_output=True, text=True)
        assert r.returncode == 0, f"plans/gtt3_gate_registry.patch no longer applies:\n{r.stderr}"
        text = (tmp / "scripts" / "gate_registry.py").read_text(encoding="utf-8")
        shutil.rmtree(tmp, ignore_errors=True)
    m = types.ModuleType("gtt3_gate_registry_proposed")
    m.__file__ = str(real)
    sys.modules[m.__name__] = m
    exec(compile(text, str(real), "exec"), m.__dict__)
    return m


def test_gtt3_proposed_registry_adds_no_problem_with_a_tight_ceiling_and_each_row_paired():
    """The proposal is judged against the SAME tree unpatched: it must add no problem (on a GREEN tree: `check` GREEN;
    on a tree already RED for an unrelated row, exactly the same problems), with a tight ceiling and every GTT3 row
    paired. test_gate_registry.py::test_real_tree_registry_is_green judges the tree itself."""
    m = _gtt3_registry()
    if m is None:
        return
    base = gr.check(REPO, gr.tree_kind(REPO))
    got = m.check(REPO, gr.tree_kind(REPO))
    assert [p for p in got if p not in base] == [], "the GTT3 proposal adds registry problems"
    assert not [p for p in got if "CEILING" in p or any(gid in p for gid in GTT3_PAIRED)], got
    # tight, and never above GTT3's 12 (the proposal is applied on main; GTT4 / sweep17 ratcheted it down since)
    assert m.WAIVER_CEILING == sum(1 for g in m.GATES if g["waiver"] or g.get("unwired")) <= 12
    for gid in GTT3_PAIRED:
        row = next(g for g in m.GATES if g["id"] == gid)
        assert row["controls"] and not row["waiver"], gid
    d = m.DRILLS["gen-third-party-notices-drift"]
    assert d.tier == "bin" and "differs: notices/" in d.expect
    # the ratchet still bites: re-waiving one GTT3 row without raising the ceiling is RED
    import copy
    gates = copy.deepcopy(m.GATES)
    row = next(g for g in gates if g["id"] == "wheel-m1-spots")
    row["controls"], row["waiver"] = [], {"reason": "x", "followup": "y"}
    assert any(f"EXCEEDS the ratchet WAIVER_CEILING={m.WAIVER_CEILING}" in p for p in m.check(REPO, gr.tree_kind(REPO), gates=gates))
