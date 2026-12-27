"""A.11 batch-2 r1 B4 -- the artifact sealer's specifier scans run over a LEXICAL view of the JS.

The reviewed branch regenerated the vendored runtime mirror; its `runtime.js` carries the comment
`// runtime its stdlib modules import (json.dumps must see ...`, which the raw-text regex
`_DYNAMIC_NONLITERAL` read as a non-literal dynamic import. `_check_artifact_specifiers` then refused
EVERY artifact that copied the runtime, so every pip `@wasm` kernel reported `fallback: auto: no usable
artifact (absent)` and ran as Python (69 failures on the data-surface pytest set vs 0 on main). The
root fix is ONE lexical view (`_js_code_view`) that blanks comments, regex literals and -- for the
dynamic-import check -- string contents, used by all three specifier scans (`_relative_specifiers`,
`_ANY_SPEC`/`_NEW_URL`, `_DYNAMIC_NONLITERAL`).

SPOTs: prose forms of `import(` pass; the CURRENT vendored runtime seals (the gate the review asked for:
a mirror regeneration can no longer switch WASM routing off while the byte-mirror gates stay GREEN).
Paired controls (RED): a real non-literal `import(x)` -- bare, in an expression, inside a template
`${}` -- is still refused, and a vendored tree with one injected into runtime.js is refused.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from conftest import REPO
from pythscribe.build import (
    BuildError,
    _check_artifact_specifiers,
    _js_code_view,
    _relative_specifiers,
)

VENDORED = REPO / "pythscribe" / "_runtime" / "pyths-runtime"

PROSE_IMPORTS = (
    '// runtime its stdlib modules import (json.dumps must see the order a dict\n'
    '/* a block comment: await import(x) is not code either */\n'
    'const msg = "import(x) is refused";\n'
    "const msg2 = 'use import (thing) here';\n"
    'const tpl = `template says import(x) and from "./ghost.js" ${lib.a} done`;\n'
    'const re = /import\\(/;\n'
    'const q = total / count / 2;\n'
    'export function f(s) { return /["\']/.test(s) ? 1 : 0; }\n'
)


def _artifact(tmp_path: Path, entry_text: str) -> tuple[Path, list[Path]]:
    adir = tmp_path / "__pythscribe__" / "k"
    adir.mkdir(parents=True)
    lib = adir / "lib.js"
    lib.write_text("export const a = 1;\n", encoding="utf-8")
    entry = adir / "entry.js"
    entry.write_text('import * as lib from "./lib.js";\n' + entry_text, encoding="utf-8")
    return adir, [entry, lib]


def test_b4_spot_prose_import_forms_seal(tmp_path):
    """Comment / string / template / regex spellings of `import(` are not dynamic imports."""
    adir, files = _artifact(tmp_path, PROSE_IMPORTS)
    _check_artifact_specifiers(adir, files)  # passes


@pytest.mark.parametrize("real", [
    "const m = await import(mod);\n",
    "x = import(mod + '.js');\n",
    "const u = `${import(x)}`;\n",  # a template `${}` expression IS code
    "export async function load(n) { return import(`./${n}.js`); }\n",  # non-literal (template) specifier
])
def test_b4_control_real_nonliteral_dynamic_import_is_refused(tmp_path, real):
    adir, files = _artifact(tmp_path, PROSE_IMPORTS + real)
    with pytest.raises(BuildError, match=r"non-literal dynamic import\(\) cannot be sealed"):
        _check_artifact_specifiers(adir, files)


def test_b4_spot_literal_dynamic_import_and_node_specifier_still_pass(tmp_path):
    adir, files = _artifact(tmp_path, 'const fs = await import("node:fs/promises");\nconst l = await import("./lib.js");\n')
    _check_artifact_specifiers(adir, files)


def test_b4_spot_relative_specifiers_ignore_prose():
    js = (
        '// import x from "./ghost.js"\n'
        '/* from "./ghost2.js" */\n'
        'const s = "from \\"./ghost3.js\\"";\n'
        'import y from "./real.js";\n'
        'export { z } from "../up/real2.js";\n'
    )
    assert _relative_specifiers(js) == ["./real.js", "../up/real2.js"]


def test_b4_lexical_view_preserves_length_and_positions():
    for text in (PROSE_IMPORTS, 'a = "x\\"y" + `t ${ "q" } u` + /[/]/g;\n// tail'):
        for keep in (True, False):
            view = _js_code_view(text, keep_strings=keep)
            assert len(view) == len(text)
            assert view.count("\n") == text.count("\n")


def _all_js(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*.js"))


def test_b4_gate_the_current_vendored_runtime_seals():
    """THE gate the review asked for: the vendored mirror as committed passes the sealer, file by
    file, so a regeneration that carries a prose `import (` can never silently disable WASM routing
    again (before this round the only path that exercised it was the pip data-surface tests)."""
    files = _all_js(VENDORED)
    assert len(files) >= 10, files
    _check_artifact_specifiers(VENDORED, files)


def test_b4_control_vendored_runtime_with_an_injected_dynamic_import_is_refused(tmp_path):
    broken = tmp_path / "pyths-runtime"
    shutil.copytree(VENDORED, broken)
    rt = broken / "src" / "runtime.js"
    rt.write_text(rt.read_text(encoding="utf-8") + "\nexport const __leak = () => import(globalThis.__m);\n", encoding="utf-8")
    with pytest.raises(BuildError, match=r"src/runtime\.js: non-literal dynamic import\(\)"):
        _check_artifact_specifiers(broken, _all_js(broken))
