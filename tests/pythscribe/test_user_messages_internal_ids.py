"""No internal identifier in user-facing text (`_user_message_scan.py`), and its paired negative controls.

The check reads every string literal of the shipped compiler, runtime, WASM glue and pip-package sources; a plan /
requirement / milestone code, a review citation or an issue-tracker number in one is RED. Each control plants such
an identifier into a copy of the tree (or of one real source) and requires RED; the exclusions (tests, comments,
docstrings, keys) are pinned GREEN so a scan that ignores too much is RED too.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

import _user_message_scan as S

REPO = S.REPO


def _tree(tmp: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        p = tmp / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return tmp


def _ids(tmp: Path) -> list[tuple[str, list[str]]]:
    return [(f, ids) for f, _, ids, _ in S.scan(tmp)]


def test_shipped_messages_carry_no_internal_identifier():
    used: set = set()
    found = S.scan(REPO, used)
    assert found == [], "\n".join(f"{f}:{ln}: {ids} :: {' '.join(t.split())[:160]}" for f, ln, ids, t in found)
    assert [a for a in S.ALLOW if a not in used] == [], "a stale ALLOW entry (it matches no literal any more)"
    assert sum(1 for _ in S.sources(REPO)) > 200, "the scan read too few shipped sources"


def test_every_allow_entry_carries_a_reason():
    assert all(len(a) == 3 and len(a[2]) > 40 for a in S.ALLOW)


# --- planted controls: one per language, each RED ----------------------------------------------------------------
def test_control_python_message_with_a_requirement_code_is_red(tmp_path):
    t = _tree(tmp_path, {"pythscribe/data/x.py": 'def f():\n    raise ValueError(f"dtype {1} is not admitted (R-A2-3)")\n'})
    assert _ids(t) == [("pythscribe/data/x.py", ["R-A2-3"])]


def test_control_rust_continued_message_with_a_plan_arm_is_red(tmp_path):
    src = ('fn m() -> String {\n    format!(\n        "the str method reads the Unicode database: it is an MU3 \\\n'
           '         arm, admitted when MU3 lands (plan A4-O O.5)"\n    )\n}\n')
    t = _tree(tmp_path, {"crates/c/src/lib.rs": src})
    (f, ids), = _ids(t)
    assert f == "crates/c/src/lib.rs" and {"MU3", "plan A4-O"} <= set(ids), ids


def test_control_js_runtime_message_with_an_issue_number_is_red(tmp_path):
    t = _tree(tmp_path, {"runtime/src/x.js": 'export function f() { throw new Error("no frames (pythscribe #609)"); }\n'})
    assert _ids(t) == [("runtime/src/x.js", ["#609"])]


def test_control_shim_message_in_a_template_literal_is_red(tmp_path):
    t = _tree(tmp_path, {"pythscribe/ffi/x.mjs": "throw new TypeError(`ffi: ${fn}: refused; G3 C9`);\n"})
    assert _ids(t) == [("pythscribe/ffi/x.mjs", ["C9", "G3"])]


def test_control_the_real_mu3_refusal_restored_is_red(tmp_path):
    """The brief's witness: the str-binder refusal as it read before the rewrite, planted into a copy of the real
    source, is RED; the shipped source is GREEN."""
    rel = "crates/pyths_hir/src/wasm_analysis/str_binder.rs"
    src = (REPO / rel).read_text(encoding="utf-8")
    new = "compiled kernel does not support yet (see the coverage policy in docs/known-limitations.md)"
    assert new in src
    planted = src.replace(new, "an MU3 arm, admitted when MU3 lands (plan A4-O O.5)")
    t = _tree(tmp_path, {rel: planted})
    assert any(f == rel and "MU3" in ids for f, ids in _ids(t))
    assert _ids(_tree(tmp_path / "clean", {rel: src})) == []


@pytest.mark.parametrize("rel", ["pythscribe/data/engine.py", "runtime/src/runtime.js",
                                 "pythscribe/ffi/list_buffer.mjs", "crates/pyths_codegen_wasm/src/engine.rs"])
def test_control_planted_into_a_copy_of_each_real_source_is_red(tmp_path, rel):
    src = (REPO / rel).read_text(encoding="utf-8")
    plant = {".py": '\n_PLANT = "refused (D-11)"\n', ".js": '\nconst __plant = "refused (D-11)";\n',
             ".mjs": '\nconst __plant = "refused (D-11)";\n',
             ".rs": '\npub const PLANT: &str = "refused (D-11)";\n'}[Path(rel).suffix]
    test_half = re.search(r"^#\[cfg\(test\)\]", src, re.M) if rel.endswith(".rs") else None
    planted = src[:test_half.start()] + plant + src[test_half.start():] if test_half else src + plant
    assert _ids(_tree(tmp_path / "clean", {rel: src})) == []
    assert (rel, ["D-11"]) in _ids(_tree(tmp_path / "planted", {rel: planted}))


# --- the exclusions stay exclusions (GREEN), and a neutered scan is caught -------------------------------------------
def test_comments_docstrings_tests_and_keys_are_not_messages(tmp_path):
    t = _tree(tmp_path, {
        "pythscribe/a.py": '"""Module doc: R-A2-3, plan O.5."""\n# R-A2-3\ndef f():\n    """MU3 #609."""\n'
                           '    raise ValueError("[A.4 str-form-not-admitted] refused")\n',
        "pythscribe/tests/test_a.py": 'X = "R-A2-3"\n',
        "crates/c/src/lib.rs": '// R-A2-3\n/* MU3 */\nconst K: &str = "boundary:object-model-dunder";\n'
                               '#[cfg(test)]\nmod tests {\n    const T: &str = "R-A2-3 #609";\n}\n',
        "crates/c/src/x_controls.rs": 'const T: &str = "R-A2-3";\n',
        "runtime/src/a.js": '// #609\nconst c = "#374151";\nconst k = `// MU3 in an emitted comment\\nx`;\n',
        "runtime/src/a.test.mjs": 'const t = "R-A2-3";\n',
    })
    assert _ids(t) == []


def test_a_neutered_pattern_lets_the_plant_through(tmp_path, monkeypatch):
    """Vacuity twin: with the identifier pattern neutered the planted control turns GREEN, so the control is bound
    to the pattern, not to an incidental failure."""
    t = _tree(tmp_path, {"pythscribe/data/x.py": 'raise ValueError("dtype is not admitted (R-A2-3)")\n'})
    assert _ids(t)
    monkeypatch.setattr(S, "INTERNAL", re.compile(r"(?!x)x"))
    assert _ids(t) == []


def test_a_stale_allow_entry_is_red(monkeypatch, capsys):
    monkeypatch.setattr(S, "ALLOW", [*S.ALLOW, ("runtime/src/runtime.js", "no such literal text", "a reason " * 6)])
    assert S.main(["scan"]) == 1
    assert "STALE ALLOW entry" in capsys.readouterr().out


def test_the_cli_exit_status_follows_the_findings(tmp_path):
    clean = _tree(tmp_path / "c", {"pythscribe/x.py": 'X = "plain text"\n'})
    dirty = _tree(tmp_path / "d", {"pythscribe/x.py": 'X = "plain text (R-A2-3)"\n'})
    assert S.main(["scan", str(clean)]) == 0 and S.main(["scan", str(dirty)]) == 1
    shutil.rmtree(tmp_path)


# --- relprep0210b: the reviewer's shapes, the help clap renders, and rendered diagnostics ---------------------------
import os  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402

from conftest import gate  # noqa: E402

# (a planted literal, the identifiers the scan must name): one row per shape the round-1 pattern missed
_SHAPES = [
    ("float32 `//` is NumPy's step-rounding sequence (D6), deferred to B-Mb1b (crm-pending)", ["B-Mb1b", "D6"]),
    ("print the AST-node -> A3 cell-id map (V2.4)", ["A3", "V2.4"]),
    ("#493a A-M3b: print the table", ["#493", "A-M3b"]),
    ("build facts (609c D5): subclass-possible", ["609c", "D5"]),
    ("Manage the cache (Step 9)", ["Step 9"]),
    ("B.15 / fable r3 S1: the callee would apply", ["B.15", "S1", "fable r3"]),
    ("blob unit: S4 invariant: a start function", ["S4"]),
    ("only scalars cross (bool is refused, B5c)", ["B5c"]),
    ("carries no table (built before spine 2.7a)", ["spine"]),
]


@pytest.mark.parametrize("text,ids", _SHAPES, ids=[i[1][0] for i in _SHAPES])
def test_control_each_reviewer_shape_is_red(tmp_path, text, ids):
    t = _tree(tmp_path, {"crates/c/src/lib.rs": f'pub fn m() -> String {{ format!("{text}") }}\n'})
    assert _ids(t) == [("crates/c/src/lib.rs", ids)]


# relprep0210c: every identifier SHAPE by class (any letter), each with its plain-words twin (GREEN): the pair binds
# the row to the identifier, not to the rest of the text.
_SHAPE_CLASSES = [
    # (shape, a planted literal, the identifiers the scan must name, the same text in plain words)
    ("dotted section id", "B.15: under NEP 50 the scalar is weak", ["B.15"], "under NEP 50 the scalar is weak"),
    ("dotted, other letters", "per K.3 and C.9b the cell refuses", ["C.9b", "K.3"], "the cell refuses"),
    ("dotted, two letters", "see OD.5 for the rule", ["OD.5"], "see the rule"),
    ("dotted, nested", "the X.2.1 cell", ["X.2.1"], "the cell"),
    ("undotted, any letter", "refused (X7, R3, Q12b)", ["Q12b", "R3", "X7"], "refused"),
    ("undotted, two/three letters", "the OD5 channel and the MU3 arm", ["MU3", "OD5"], "the channel and the arm"),
    ("plan arm", "planned for A4-O and B12-QZ", ["A4-O", "B12-QZ"], "planned for a later release"),
    ("round tag, bare", "fixed in r3 S1", ["S1", "r3"], "fixed"),
    ("round tag, model", "after the Fable r3 and codex r12 reviews", ["Fable r3", "codex r12"], "after review"),
    ("issue number", "tracked as #609 (issue 512, 493b)", ["#609", "493b", "issue 512"], "tracked"),
    ("milestone", "Spine M3: the projection lands in B-Mb1b", ["B-Mb1b", "M3", "Spine"], "the projection lands later"),
    ("plan step / section", "(Step 9, plan O.5, spec §2)", ["Step 9", "plan O.5", "spec §"], "(later)"),
]


@pytest.mark.parametrize("shape,text,ids,plain", _SHAPE_CLASSES, ids=[r[0] for r in _SHAPE_CLASSES])
def test_control_each_identifier_shape_is_red_and_its_plain_twin_green(tmp_path, shape, text, ids, plain):
    for lang, rel, body in (("rs", "crates/c/src/lib.rs", 'pub fn m() -> String {{ format!("{}") }}\n'),
                            ("py", "pythscribe/x.py", 'def f():\n    raise ValueError("{}")\n'),
                            ("js", "runtime/src/x.js", 'export function f() {{ throw new Error("{}"); }}\n')):
        assert _ids(_tree(tmp_path / lang / "red", {rel: body.format(text)})) == [(rel, ids)], (shape, lang)
        assert _ids(_tree(tmp_path / lang / "green", {rel: body.format(plain)})) == [], (shape, lang, plain)


def test_the_witness_refusal_restored_into_its_real_source_is_red(tmp_path):
    """Blocker 2's diagnostic witness (`numrepr_np.rs`, the float32 `//` / `%` refusal), as it read at round 1,
    planted into a copy of the real source: RED; the shipped source: GREEN."""
    rel = "crates/pyths_codegen_wasm/src/numrepr_np.rs"
    src = (REPO / rel).read_text(encoding="utf-8")
    new = "step-rounding sequence, which a compiled \\\n             kernel does not support yet (crm-pending)"
    assert new in src
    planted = src.replace(new, "step-rounding sequence (D6), deferred to \\\n             B-Mb1b (crm-pending)")
    assert (rel, ["B-Mb1b", "D6"]) in _ids(_tree(tmp_path / "p", {rel: planted}))
    assert _ids(_tree(tmp_path / "c", {rel: src})) == []


# shapes that are NOT internal identifiers (data values, flags, hex, escapes, regex classes): pinned GREEN
_NOT_IDS = ["kernel kind K1 / K2", "wasm-opt -O2 -O3", "{:016x}", "\\u{200a}\\u{202f}", "OUT_[A-Z0-9_]+",
            "UTF-8 and ISO-8859-1", "settleCall step 0", "a u8 / f32 / F64 lane", "SHA-256", "the 2D shape",
            # relprep0210c: data values of the widened shapes (dtype / encoding names, optimizer levels, a format
            # placeholder, a regex class, version and float literals)
            "INT8 INT16 INT32 INT64 UINT8", "UTF8 / ELF32 / LEB128", "I32 U8 F32", "level O2 / O3 / -O2",
            "{r1} required", "[A-Z0-9_]+", "Python 3.14.7, v0.2.10, 1.5e3", "e.g. a[i]", "K1 kernel"]


@pytest.mark.parametrize("text", _NOT_IDS)
def test_data_values_flags_and_escapes_are_not_identifiers(tmp_path, text):
    t = _tree(tmp_path, {"crates/c/src/lib.rs": f'pub const X: &str = "{text}";\n'})
    assert _ids(t) == [], text


_CLAP = '''use clap::{Parser, Subcommand};

/// The CLI (a root doc comment clap renders)
#[derive(Parser)]
struct Cli {
    /// Spine M3: compile the ENGINE module of one K1 kernel
    #[arg(long)]
    engine: Option<String>,
    #[command(subcommand)]
    command: Commands,
}

#[derive(Subcommand)]
enum Commands {
    /// Manage the cache (Step 9).
    Cache,
    /// #534 (hidden): the splice step
    #[command(hide = true)]
    Splice,
}

/// #634 a plain function's doc: a code comment, not help
fn helper() {}
'''


def test_control_clap_doc_comments_are_help_text(tmp_path):
    """The help clap renders from `///` comments of a derive item (its fields and variants, hidden ones included)
    is user text; a doc comment on a plain function is not."""
    t = _tree(tmp_path, {"crates/pyths_cli/src/main.rs": _CLAP})
    found = {ln: ids for f, ln, ids, _ in S.scan(t)}
    assert found == {6: ["M3", "Spine"], 15: ["Step 9"], 17: ["#534"]}, found


def _fake_cli(d: Path, pages: dict[str, str]) -> list[str]:
    """A fake `pyths` started the platform's way (`sys.executable` + a `.py`): prints pages[<args>] for
    `<args> --help`, exit 2 on an unknown command."""
    body = d / "fake_pyths.py"
    body.write_text("import json, sys\n"
                    f"PAGES = json.loads({json.dumps(json.dumps(pages))})\n"
                    "key = ' '.join(a for a in sys.argv[1:] if a != '--help')\n"
                    "if key not in PAGES:\n"
                    "    print(f\"error: unrecognized subcommand '{key}'\", file=sys.stderr); sys.exit(2)\n"
                    "print(PAGES[key])\n", encoding="utf-8")
    return [sys.executable, str(body)]


import json  # noqa: E402


def test_control_rendered_help_walks_every_command_and_is_red(tmp_path):
    src = '#[derive(Subcommand)]\nenum C {\n    #[command(hide = true, name = "secret")]\n    Secret,\n}\n'
    root = _tree(tmp_path / "t", {"crates/pyths_cli/src/main.rs": src})
    pages = {"": "Usage: pyths <COMMAND>\n\nCommands:\n  cache  Manage the cache (Step 9)\n  help   Print help\n",
             "cache": "Usage: pyths cache <COMMAND>\n\nCommands:\n  clear  #634: clear it\n",
             "cache clear": "Clear the cache",
             "secret": "Spine M4: print the projection"}
    argv = _fake_cli(tmp_path, pages)
    rendered = [c for c, _ in S.rendered_help(argv, root)]
    assert rendered == ["pyths", "pyths secret", "pyths cache", "pyths cache clear"], rendered
    found = {(c, tuple(ids)) for c, _, ids, _ in S.scan_help(argv, root)}
    assert found == {("`pyths --help`", ("Step 9",)), ("`pyths cache --help`", ("#634",)),
                     ("`pyths secret --help`", ("M4", "Spine"))}, found
    clean = _fake_cli(tmp_path / "c" if (tmp_path / "c").mkdir() is None else tmp_path,
                      {k: "plain text" if k == "secret" else v.replace("(Step 9)", "").replace("#634: ", "")
                       for k, v in pages.items()})
    assert S.scan_help(clean, root) == []
    broken = _fake_cli(tmp_path / "b" if (tmp_path / "b").mkdir() is None else tmp_path,
                       {k: v for k, v in pages.items() if k != "secret"})
    with pytest.raises(RuntimeError, match="secret"):  # a hidden command whose help does not render is an error
        S.rendered_help(broken, root)


def _ship_pyths() -> Path | None:
    env = os.environ.get("PYTHSCRIBE_PYTHS")
    if env:
        return Path(env)
    for name in ("pyths.exe", "pyths"):
        p = REPO / "target" / "release" / name
        if p.is_file():
            return p
    return None


def test_the_rendered_help_of_every_command_carries_no_internal_identifier():
    pyths = _ship_pyths()
    gate(pyths is not None, "the built compiler is required (PYTHSCRIBE_PYTHS or target/release/pyths)")
    pages = S.rendered_help([str(pyths)])
    names = {c for c, _ in pages}
    hidden = {f"pyths {n}" for n, feat in S._hidden_commands(REPO) if feat is None}
    assert {"pyths", "pyths compile", "pyths cache clear"} | hidden <= names, sorted(names)
    found = S.scan_help([str(pyths)])
    assert found == [], "\n".join(f"{c}:{ln}: {ids} :: {t.strip()[:160]}" for c, ln, ids, t in found)


_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_KEY_ANYWHERE = re.compile(r"\[[^\]\n]{1,64}\]")


def rendered_ids(text: str) -> list[str]:
    """The internal identifiers of one rendered diagnostic (colour codes and bracketed refusal keys removed)."""
    return S.internal_ids(_KEY_ANYWHERE.sub(" ", _ANSI.sub("", text)))


_WITNESS = ("from __future__ import annotations\nimport math\nfrom pythscribe import wasm\n\n@wasm\n"
            "def f(a: Array[float32, 1]) -> float:\n    return a[0] {op} a[1]\n")


@pytest.mark.parametrize("op", ["//", "%"])
def test_the_witness_kernels_rendered_diagnostic_is_clean(tmp_path, op):
    """Blocker 2's kernels compiled by the ship binary: the diagnostic a user reads names the refusal in plain
    terms (its key unchanged); the same judge is RED on the round-1 text (the judge's paired control)."""
    pyths = _ship_pyths()
    gate(pyths is not None, "the built compiler is required (PYTHSCRIBE_PYTHS or target/release/pyths)")
    k = tmp_path / "k.py"
    k.write_text(_WITNESS.format(op=op), encoding="utf-8")
    r = subprocess.run([str(pyths), "compile", "--target", "wasm", str(k), "-o", str(tmp_path / "k.out")],
                       capture_output=True, text=True, encoding="utf-8")
    text = r.stdout + r.stderr
    key = "np:floordiv" if op == "//" else "np:mod"
    assert f"[#493b element cell {key}(Np(float32),Np(float32))]" in text and "(crm-pending)" in text, text
    assert rendered_ids(text) == [], text
    old = text.replace("step-rounding sequence, which a compiled kernel does not support yet",
                       "step-rounding sequence (D6), deferred to B-Mb1b")
    assert old != text and rendered_ids(old) == ["B-Mb1b", "D6"]


_ACC = ("from __future__ import annotations\nfrom pythscribe import wasm\n\n@wasm\n"
        "def acc(a: Array[{dt}]) -> int:\n    s = 0\n    for i in range(len(a)):\n        s = s + a[i]\n    return s\n")


@pytest.mark.parametrize("dt", ["int32", "uint8"])
def test_the_accumulator_witness_rendered_refusal_is_clean(tmp_path, dt):
    """Round 2's witness (`Array[int32]` accumulator and its `uint8` sibling) compiled by the ship binary: the
    rendered refusal keeps its key (`[#493b join]`, matched by code) and names the fix in plain words, with no design
    section id; the same judge is RED on the round-2 text (its paired control)."""
    pyths = _ship_pyths()
    gate(pyths is not None, "the built compiler is required (PYTHSCRIBE_PYTHS or target/release/pyths)")
    k = tmp_path / "acc.py"
    k.write_text(_ACC.format(dt=dt), encoding="utf-8")
    r = subprocess.run([str(pyths), "compile", "--target", "wasm", str(k), "-o", str(tmp_path / "acc.out")],
                       capture_output=True, text=True, encoding="utf-8")
    text = r.stdout + r.stderr
    assert "[#493b join] local `s`" in text and "s = s + int(a[i])" in text and "NEP 50" in text, text
    assert rendered_ids(text) == [], text
    old = text.replace("another assignment). Under NEP 50", "another assignment). B.15: under NEP 50")
    assert old != text and rendered_ids(old) == ["B.15"]


@pytest.mark.parametrize("rel,new,old,ident", [
    ("crates/pyths_codegen_wasm/src/emit.rs", "or another assignment). Under \\\n         NEP 50",
     "or another assignment). B.15: \\\n         under NEP 50", "B.15"),
    ("crates/pyths_codegen_wasm/src/numrepr.rs", '"CPython keeps the NumPy scalar', '"B.15: CPython keeps the NumPy scalar',
     "B.15"),
    ("crates/pyths_codegen_wasm/src/numrepr_table.rs", '"builtin `{b}` is admitted', '"C.16 builtin `{b}` is admitted',
     "C.16"),
])
def test_the_round2_residual_restored_into_its_real_source_is_red(tmp_path, rel, new, old, ident):
    """Each residual this round rewrote, restored into a copy of its real source: RED naming it; the shipped source:
    GREEN."""
    src = (REPO / rel).read_text(encoding="utf-8")
    assert src.count(new) == 1, new
    assert any(f == rel and ident in ids for f, ids in _ids(_tree(tmp_path / "p", {rel: src.replace(new, old)})))
    assert [x for x in _ids(_tree(tmp_path / "c", {rel: src})) if x[0] == rel] == []
