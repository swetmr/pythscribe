"""relfix r4 (Codex r3 N2): the relfix line's text boundaries name their codec, and its Node boundary decodes on the
release host's terms.

The release host's default text codec is cp1252; this sandbox's is UTF-8. A boundary that leaves the codec to the
host default passed every round-1..3 run here and failed there (Codex r3 BLOCKER test_diffkit_controls.py:1476). The
gate below reads every Python file the line added or changed and fails on any boundary that does not NAME its codec
(``_host_boundaries.unnamed_codecs``); its paired negative controls show it goes RED on each form it reads.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _host_boundaries import unnamed_codecs  # noqa: E402
from _dev_tree import dev_only, present  # noqa: E402

# Every Python file the relfix line (902fda9a..) added or changed outside plans/ and kg_consult/, plus its witness.
LINE_FILES = present((
    "scripts/release_drills.py",
    "tests/assurance/_confine.py",
    "tests/assurance/_host_boundaries.py",
    "tests/assurance/test_host_boundaries.py",
    "tests/assurance/test_skeleton_closure.py",
    "tests/differential/diffkit/test_diffkit_controls.py",
    "tests/differential/pyclosure.py",
    "tests/differential/test_pyclosure.py",
    "tests/pythscribe/conftest.py",
    "tests/pythscribe/strings/test_a4f_format.py",
    "tests/pythscribe/strings/test_a4r_boundary.py",
    "tests/pythscribe/test_copy_closure.py",
    "tests/pythscribe/test_gradio_callback_shim_err.py",
    "tests/pythscribe/test_gt2_waiver_pairings.py",
    "plans/relfix_r3_witness.py",
))


@pytest.mark.parametrize("rel", LINE_FILES)
def test_every_text_boundary_of_the_line_names_its_codec(rel):
    src = (ROOT / rel).read_text(encoding="utf-8")
    assert unnamed_codecs(src, rel) == [], rel


# Every Python file of the differential toolkit, the shared sweep judge and the capped spawner, listed by glob so a
# file added later is gated from its first commit: each decodes child output (Node, `pyths`, CPython, git) that is
# UTF-8 whatever the host's code page.
TOOLKIT_GLOBS = ("tests/differential/diffkit/*.py", "tests/sweep_judge/*.py", "tests/conformance/spawn.py")
TOOLKIT_FILES = sorted({p.relative_to(ROOT).as_posix() for g in TOOLKIT_GLOBS for p in ROOT.glob(g)})


def test_the_toolkit_file_list_holds_the_toolkit():
    for rel in ("tests/differential/diffkit/core.py", "tests/differential/diffkit/coverage_gate.py",
                "tests/sweep_judge/__init__.py", "tests/sweep_judge/test_sweep_judge.py", "tests/conformance/spawn.py"):
        assert rel in TOOLKIT_FILES, rel


@pytest.mark.parametrize("rel", TOOLKIT_FILES)
def test_every_text_boundary_of_the_toolkit_names_its_codec(rel):
    assert unnamed_codecs((ROOT / rel).read_text(encoding="utf-8"), rel) == [], rel


# Negative controls: each boundary form the gate reads is RED when its codec is left to the host, GREEN when named.
RED = {
    "subprocess text=True": "import subprocess\nsubprocess.run(['node'], capture_output=True, text=True)\n",
    "subprocess universal_newlines": "import subprocess\nsubprocess.check_output(['git'], universal_newlines=True)\n",
    "Popen text=True": "import subprocess\nsubprocess.Popen(['x'], stdout=subprocess.PIPE, text=True)\n",
    "read_text()": "from pathlib import Path\nPath('a').read_text()\n",
    "write_text(s)": "from pathlib import Path\nPath('a').write_text('x')\n",
    "Path.open()": "from pathlib import Path\nPath('a').open()\n",
    "Path.open('w')": "from pathlib import Path\nPath('a').open('w')\n",
    "open(p)": "open('a')\n",
    "open(p, 'w')": "open('a', 'w')\n",
    "open(p, mode=m)": "m = 'w'\nopen('a', mode=m)\n",
}
GREEN = {
    "subprocess named": "import subprocess\nsubprocess.run(['node'], capture_output=True, text=True, encoding='utf-8')\n",
    "subprocess bytes": "import subprocess\nsubprocess.run(['node'], capture_output=True)\n",
    "read_text named": "from pathlib import Path\nPath('a').read_text(encoding='utf-8')\n",
    "read_bytes": "from pathlib import Path\nPath('a').read_bytes()\n",
    "open binary": "open('a', 'rb')\nopen('a', mode='ab')\n",
    "Path.open binary": "from pathlib import Path\nPath('a').open('rb')\nPath('a').open(mode='wb')\n",
    "os.open": "import os\nos.open('a', os.O_RDONLY)\n",
    "open named": "open('a', 'w', encoding='utf-8')\n",
}


@pytest.mark.parametrize("form", sorted(RED))
def test_the_codec_gate_is_red_on_every_form_it_reads(form):
    assert len(unnamed_codecs(RED[form])) == 1, form


@pytest.mark.parametrize("form", sorted(GREEN))
def test_the_codec_gate_is_green_on_a_named_or_binary_boundary(form):
    assert unnamed_codecs(GREEN[form]) == [], form


def test_the_codec_gate_reads_the_round3_blocker_at_its_round3_spelling():
    r3 = ('def _v8_node(code, items):\n    return subprocess.run(["node", "-e", code],\n'
          '                          input=json.dumps(items), capture_output=True, text=True, timeout=120)\n')
    assert [ln for ln, _ in unnamed_codecs("import subprocess, json\n" + r3)] == [3]


# The Node boundary itself, decoded on the release host's terms: Node writes UTF-8 whatever the code page, and the
# bytes of characters cp1252 does not map (0x81 0x8d 0x8f 0x90 0x9d as UTF-8 continuation bytes) must round-trip.
_UNMAPPED = "Ϗэѐѝсྏ‰€\U0001f40dé"


def test_node_output_is_decoded_as_utf8_whatever_the_host_codec():
    # Node builds the string itself (argv would cross the host's codec on POSIX, UTF-16 on Windows)
    cps = ",".join(str(ord(c)) for c in _UNMAPPED)
    code = f"const s = String.fromCodePoint({cps}); process.stdout.write(JSON.stringify([...s]))"
    raw = subprocess.run(["node", "-e", code], capture_output=True, timeout=60, check=True).stdout
    assert any(b in raw for b in (b"\x81", b"\x8d", b"\x8f", b"\x90", b"\x9d")), raw   # the input reaches the hazard
    with pytest.raises(UnicodeDecodeError):
        raw.decode("cp1252")                       # the round-3 decode on the release host: RED
    r = subprocess.run(["node", "-e", code], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert json.loads(r.stdout) == list(_UNMAPPED)


def test_the_line_runs_under_a_cp1252_default_where_the_host_offers_one():
    """The release host's default codec, for real where this host can build the locale (glibc ``localedef`` over the
    CP1252 charmap); a named skip otherwise. Asserts the child really decodes by default with cp1252."""
    loc = os.environ.get("RELFIX_CP1252_LOCPATH")
    if not loc or not Path(loc, "en_US.CP1252").is_dir():
        pytest.skip("no CP1252 locale built (set RELFIX_CP1252_LOCPATH to a localedef output dir holding en_US.CP1252)")
    env = dict(os.environ, LOCPATH=loc, LC_ALL="en_US.CP1252", LANG="en_US.CP1252", PYTHONUTF8="0")
    env.pop("PYTHONIOENCODING", None)
    r = subprocess.run([sys.executable, "-c", "import locale; print(locale.getpreferredencoding(False))"], env=env,
                       capture_output=True, text=True, encoding="ascii", timeout=60)
    assert r.stdout.strip().lower() == "cp1252", r.stdout + r.stderr


# relfix r4 (Codex r3 BLOCKER plans/relfix_r3_witness.py:108): a script that EXECUTES a foreign writer (the r2 witness,
# a tree under test) runs it with the confinement guard RAISING: the audit hook judges before the syscall, so an escape
# is refused, not performed. Recording with the guard off let the r2 writer's mkdir reach the release host's tree.
def _guard_off_calls(source):
    import ast
    out = []
    for n in ast.walk(ast.parse(source)):
        if isinstance(n, ast.Call) and getattr(n.func, "attr", getattr(n.func, "id", None)) == "confined":
            k = next((k.value for k in n.keywords if k.arg == "raise_on_escape"), None)
            if k is not None and not (isinstance(k, ast.Constant) and k.value is True):
                out.append(n.lineno)
    return out


@dev_only("plans/relfix_r3_witness.py")
def test_the_witness_never_runs_a_foreign_writer_with_the_guard_off():
    assert _guard_off_calls((ROOT / "plans" / "relfix_r3_witness.py").read_text(encoding="utf-8")) == []


def test_the_guard_off_scan_is_red_on_the_round3_spelling():
    assert _guard_off_calls("with _confine.confined(S, raise_on_escape=False) as ev:\n    pass\n") == [1]
    assert _guard_off_calls("flag = False\nwith confined(S, raise_on_escape=flag):\n    pass\n") == [2]
    assert _guard_off_calls("with _confine.confined(S, raise_on_escape=True):\n    pass\nwith confined(S):\n    pass\n") == []
