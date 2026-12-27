"""The compiler-binary env names the tests read are the names `scripts/pip_suite_gate.sh` exports (C7 B16).

`test_609c_crossbuild.py` and `test_crm_r1_spots.py` read `PYTHSCRIBE_PYTHS_FAULTS` while the gate exports
`PYTHSCRIBE_PYTHS_TEST_FAULTS`, so the 609c controls were RED in the gate on every platform and green only in a shell
that happened to export the unread name. This boundary test closes the class: every `PYTHSCRIBE_PYTHS*` name a test
or the pip runtime references through the environment must be one the gate passes to pytest.

C7-fix r2 (Codex r1 B2): the r1 gate was ONE regex (`environ.get(` / `environ[`), so `os.getenv("X")` or
`os.environ.get ("X")` slipped through. The readers are now per language:

* Python, binding-form independent (C7-fix r3, Fable r2 BLOCKER): ANY `str` constant in a scanned `.py` file that
  IS a `PYTHSCRIBE_PYTHS*` name counts as a reference (`CONST_ARM`), whatever carries it to the env read -- a loop
  over a tuple (`for env in ("X", ...): os.environ.get(env)`), a `keys` tuple + comprehension, a cross-module
  constant (`PYTHS_ENV = "X"` imported elsewhere), a list of names, a helper taking the mapping. The structural arms
  below can no longer be the only door; over-approximating only makes the gate stricter.
* Python, an AST reader (`python_env_refs`) for names that are not a plain constant: `os.getenv` / `os.putenv` / `os.unsetenv` (also `from os import getenv`,
  `import os as o`); every `os.environ` access (`.get` / `.setdefault` / `.pop` / `[...]` / `in` / `del`), through
  `from os import environ [as e]` or a name bound to an environ-derived mapping (`e = os.environ.copy()`,
  `dict(os.environ)`, `{**os.environ}`); `monkeypatch.setenv` / `delenv`; and, form-independent, every dict-literal
  key and every keyword-argument name spelled `PYTHSCRIBE_PYTHS*` (`subprocess.run(..., env={...})`,
  `dict(os.environ, X=...)`, `env.update(X=...)`, `engine_child_env(X=...)`). A key spelled as a constant expression
  (a module constant, `"A" + "B"`, a placeholder-free f-string) is folded first. JS/shell text embedded in a Python
  string constant (a generated `.mjs` driver, a `shell=True` command) goes through those readers too.
* JS (`.js` / `.mjs` / `.cjs` / `.ts`): `process.env.X`, `process.env["X"]`, `"X" in process.env`,
  `const { X } = process.env`, `Deno.env.get("X")`, `Bun.env.X`.
* shell (`.sh` / `.bash`): `$X`, `${X}`, `${X:-d}` and the other `${X<op>...}` forms.

`SIBLING_FORMS` generates one planted source per form; each must be flagged with the stale name (the RED row) and
not flagged with an exported name (the discrimination row), and the r1 regex reader is kept as `legacy_reads` so a
control proves the generator contains forms the old reader missed (it is not a vacuous generator).
"""
from __future__ import annotations

import ast
import re
import warnings
from pathlib import Path

import pytest

import _gate_env
from _dev_tree import dev_only, present

REPO = Path(__file__).resolve().parents[2]
GATE = REPO / "scripts" / "pip_suite_gate.sh"
# A family name as code can spell it: the structural arms read it case-insensitively (on Windows `os.getenv("pyths_x")`
# IS `PYTHS_X`: `_gate_env.host_name`); whether a spelling is a family name is decided per host semantics below.
NAME = r"(?i:PYTHSCRIBE|PYTHS)_[A-Za-z0-9_]+"
NAME_RE = re.compile(rf"^{NAME}$")
# The constant arm stays exact-case: a lower-case string constant (`"pyths_runtime"`) is not an env name by itself.
UPPER_NAME_RE = re.compile(r"^(?:PYTHSCRIBE|PYTHS)_[A-Z0-9_]+$")
EXPORT = re.compile(r"""(?:^|\s)(?:export\s+)?((?:PYTHSCRIBE|PYTHS)_[A-Z0-9_]+)=""", re.M)
PY_EXT = {".py"}
JS_EXT = {".js", ".mjs", ".cjs", ".ts"}
SH_EXT = {".sh", ".bash"}

# --------------------------------------------------------------------------- JS + shell readers (text forms)
JS_FORMS = (
    re.compile(rf"""process\s*\.\s*env\s*\.\s*({NAME})\b"""),
    re.compile(rf"""process\s*\.\s*env\s*\[\s*["'`]({NAME})["'`]\s*\]"""),
    re.compile(rf"""["'`]({NAME})["'`]\s+in\s+process\s*\.\s*env\b"""),
    re.compile(rf"""Deno\s*\.\s*env\s*\.\s*(?:get|set|has|delete)\s*\(\s*["'`]({NAME})["'`]"""),
    re.compile(rf"""Bun\s*\.\s*env\s*\.\s*({NAME})\b"""),
)
JS_DESTRUCTURE = re.compile(r"""\{([^{}]*)\}\s*=\s*process\s*\.\s*env\b""")
SH_FORMS = (re.compile(rf"""\$\{{?({NAME})(?![A-Za-z0-9_])"""),)


def js_env_refs(src: str) -> list:
    out = [m.group(1) for rx in JS_FORMS for m in rx.finditer(src)]
    for m in JS_DESTRUCTURE.finditer(src):
        out += re.findall(rf"(?<![A-Za-z0-9_$])({NAME})(?![A-Za-z0-9_$])", m.group(1))
    return out


def sh_env_refs(src: str) -> list:
    return [m.group(1) for rx in SH_FORMS for m in rx.finditer(src)]


# --------------------------------------------------------------------------- the Python AST reader
ENV_FUNCS = {"getenv", "putenv", "unsetenv", "getenvb"}          # os.<f>(KEY, ...)
ENVIRON_METHODS = {"get", "setdefault", "pop", "__getitem__", "__contains__", "__delitem__", "__setitem__"}
PATCH_METHODS = {"setenv", "delenv"}                              # monkeypatch.setenv / delenv(KEY, ...)
COPIERS = {"copy"}                                                # os.environ.copy()
CONST_ARM = True                                                  # any str constant that IS a name is a reference


class _EnvReader(ast.NodeVisitor):
    """Flow-insensitive, per module: which names are bound to `os`, to `os.environ` (or a mapping derived from it),
    and to `os.getenv`-like functions; then every env access through any of them, plus the form-independent dict-key
    and keyword-name rows. Over-approximates (an alias bound anywhere in the module counts everywhere): accidental
    drift is the threat model, and an extra hit only makes the gate stricter."""

    def __init__(self, tree: ast.AST):
        self.os_names = {"os"}
        self.environ_names: set = set()
        self.func_names: set = set()
        self.consts: dict = {}
        self.refs: list = []
        self.strings: list = []
        self.env_dicts: set = set()
        self._bind(tree)

    # -- binding pass (iterated to a fixpoint so `e = env0.copy()` after `env0 = os.environ` binds)
    def _bind(self, tree):
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    if a.name == "os":
                        self.os_names.add(a.asname or "os")             # import os / import os as o
                    elif a.name.startswith("os.") and a.asname is None:
                        self.os_names.add("os")                          # import os.path binds `os`
            elif isinstance(node, ast.ImportFrom) and node.module == "os":
                for a in node.names:
                    if a.name == "environ":
                        self.environ_names.add(a.asname or a.name)
                    elif a.name in ENV_FUNCS:
                        self.func_names.add(a.asname or a.name)
        for _ in range(4):
            before = (len(self.environ_names), len(self.consts))
            for node in ast.walk(tree):
                targets, value = [], None
                if isinstance(node, ast.Assign):
                    targets, value = node.targets, node.value
                elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)) and node.value is not None:
                    targets, value = [node.target], node.value
                for t in targets:
                    if not isinstance(t, ast.Name):
                        continue
                    if self._is_environ(value):
                        self.environ_names.add(t.id)
                    s = self._const(value)
                    if s is not None:
                        self.consts[t.id] = s
            if (len(self.environ_names), len(self.consts)) == before:
                break

    def _is_os(self, n) -> bool:
        return isinstance(n, ast.Name) and n.id in self.os_names

    def _is_environ(self, n) -> bool:
        """`os.environ`, an `environ` alias, or a mapping derived from one (`.copy()`, `dict(e)`, `{**e}`)."""
        if isinstance(n, ast.Attribute) and n.attr == "environ" and self._is_os(n.value):
            return True
        if isinstance(n, ast.Name) and n.id in self.environ_names:
            return True
        if isinstance(n, ast.Call):
            f = n.func
            if isinstance(f, ast.Attribute) and f.attr in COPIERS and self._is_environ(f.value):
                return True
            if isinstance(f, ast.Name) and f.id == "dict" and n.args and self._is_environ(n.args[0]):
                return True
        if isinstance(n, ast.Dict):
            return any(k is None and self._is_environ(v) for k, v in zip(n.keys, n.values))
        return False

    def _const(self, n):
        """Fold a constant string expression (literal, module constant, `+`, placeholder-free f-string)."""
        if isinstance(n, ast.Constant) and isinstance(n.value, str):
            return n.value
        if isinstance(n, ast.Name):
            return self.consts.get(n.id)
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add):
            a, b = self._const(n.left), self._const(n.right)
            return a + b if a is not None and b is not None else None
        if isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Slice) and n.slice.step is None:
            base = self._const(n.value)
            lo, hi = n.slice.lower, n.slice.upper
            ok = all(b is None or (isinstance(b, ast.Constant) and isinstance(b.value, int)) for b in (lo, hi))
            if base is not None and ok:
                return base[(lo.value if lo else None):(hi.value if hi else None)]
            return None
        if isinstance(n, ast.JoinedStr):
            parts = [self._const(v) for v in n.values]
            return "".join(parts) if all(p is not None for p in parts) else None
        return None

    def _key(self, n, exact: bool = False):
        """A key read through an env access. `exact`: a form that need not be an env access at all (any dict key, any
        keyword name) counts only spelled upper-case; a lower-case spelling there is a plain identifier."""
        s = self._const(n)
        if s is not None and (UPPER_NAME_RE if exact else NAME_RE).match(s):
            self.refs.append(s)

    def _env_dict(self, node) -> bool:
        """A dict literal that IS a child environment: it splats an environ mapping, or it is passed as `env=`."""
        return id(node) in self.env_dicts or self._is_environ(node)

    # -- access pass
    def visit_Call(self, node: ast.Call):
        f = node.func
        first = node.args[0] if node.args else None
        if first is not None:
            if isinstance(f, ast.Attribute) and f.attr in ENV_FUNCS and self._is_os(f.value):
                self._key(first)                                    # os.getenv("X") / o.getenv("X", d)
            elif isinstance(f, ast.Name) and f.id in self.func_names:
                self._key(first)                                    # getenv("X") after `from os import getenv`
            elif isinstance(f, ast.Attribute) and f.attr in ENVIRON_METHODS and self._is_environ(f.value):
                self._key(first)                                    # os.environ.get / setdefault / pop
            elif isinstance(f, ast.Attribute) and f.attr in PATCH_METHODS:
                self._key(first)                                    # monkeypatch.setenv / delenv
        env_call = ((isinstance(f, ast.Name) and f.id == "dict" and first is not None and self._is_environ(first))
                    or (isinstance(f, ast.Attribute) and f.attr == "update" and self._is_environ(f.value)))
        for kw in node.keywords:                                    # dict(os.environ, X=..), env.update(X=..), f(X=..)
            if kw.arg is not None and (UPPER_NAME_RE if not env_call else NAME_RE).match(kw.arg):
                self.refs.append(kw.arg)
            if kw.arg == "env" and isinstance(kw.value, ast.Dict):  # subprocess.run(.., env={..}): a child env
                self.env_dicts.add(id(kw.value))
        self.generic_visit(node)

    def visit_Subscript(self, node: ast.Subscript):
        if self._is_environ(node.value):                            # os.environ["X"] (load / store / del)
            self._key(node.slice)
        self.generic_visit(node)

    def visit_Compare(self, node: ast.Compare):
        for op, right in zip(node.ops, node.comparators):           # "X" in os.environ / not in
            if isinstance(op, (ast.In, ast.NotIn)) and self._is_environ(right):
                self._key(node.left)
        self.generic_visit(node)

    def visit_Dict(self, node: ast.Dict):
        exact = not self._env_dict(node)
        for k in node.keys:                                         # env={...} / {**os.environ, "X": v} / any env dict
            if k is not None:
                self._key(k, exact)
        self.generic_visit(node)

    def visit_Constant(self, node: ast.Constant):
        if isinstance(node.value, str) and "pyths" in node.value.lower():
            self.strings.append(node.value)


def python_env_refs(src: str) -> list:
    """Every PYTHSCRIBE_* / PYTHS_* env name a Python source references (AST forms + embedded JS/shell text)."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)            # a scanned file's invalid escape is not ours
        tree = ast.parse(src)
    r = _EnvReader(tree)
    r.visit(tree)
    out = list(r.refs)
    if CONST_ARM:                                                   # the binding form no longer matters
        out += [s for s in r.strings if UPPER_NAME_RE.match(s)]
    for s in r.strings:                                            # a generated .mjs driver / a shell=True command
        out += js_env_refs(s) + sh_env_refs(s)
    return out


def env_refs(path: str, src: str) -> list:
    ext = Path(path).suffix
    if ext in PY_EXT:
        return python_env_refs(src)
    if ext in JS_EXT:
        return js_env_refs(src)
    if ext in SH_EXT:
        return sh_env_refs(src)
    return []


# --------------------------------------------------------------------------- the gate
def gate_exports(text: str) -> set:
    """Every family name the gate script exports (`X=` / `export X=`)."""
    return set(EXPORT.findall(text))


def off_list(name: str, allowed, nt: bool = False) -> bool:
    """A spelling is OFF-LIST when the host names it as a family name (`_gate_env.host_name`: upper-cased under nt
    semantics) that the list does not hold. Under POSIX `pyths_x` is another variable, outside the family."""
    n = _gate_env.host_name(name, nt)
    return _gate_env.in_family(n) and n not in allowed


def off_list_reads(files: dict, allowed, nt: bool = False) -> list:
    """(path, name as spelled) for every family environment reference that is off the list under the given host
    semantics."""
    return sorted({(p, n) for p, src in files.items() for n in env_refs(p, src) if off_list(n, allowed, nt)})


def _tree_sources() -> dict:
    out = {}
    for root in (REPO / "tests", REPO / "pythscribe"):
        for f in root.rglob("*"):
            if f.suffix in PY_EXT | JS_EXT | SH_EXT and "node_modules" not in f.parts and f.is_file():
                out[str(f.relative_to(REPO))] = f.read_text(encoding="utf-8", errors="replace")
    return out


# The r1 reader, kept ONLY as the generator's discrimination control (never used by the gate).
_LEGACY = re.compile(rf"""environ(?:\.get\(|\[)\s*["']({NAME})["']""")


def legacy_reads(path: str, src: str) -> list:
    return _LEGACY.findall(src)


# --------------------------------------------------------------------------- the generated sibling forms
STALE = "PYTHSCRIB" + "E_PYTHS_FAULTS"  # spelled split (no piece IS a name) so this file is not a planted read
STALES = (STALE, "PYTHSCRIB" + "E_REVIEW_OFFLIST", "PYTH" + "S_REVIEW_OFFLIST")   # off-list, one per family
GOOD = "PYTHSCRIBE_PYTHS"
# (form id, file suffix, template with {N} for the env name). One row per sibling form the gate must catch.
SIBLING_FORMS = (
    # Python: os.getenv family
    ("py-getenv", ".py", 'import os\np = os.getenv("{N}")\n'),
    ("py-getenv-default", ".py", 'import os\np = os.getenv("{N}", "d")\n'),
    ("py-getenv-from-import", ".py", 'from os import getenv\np = getenv("{N}")\n'),
    ("py-getenv-from-import-as", ".py", 'from os import getenv as ge\np = ge("{N}")\n'),
    ("py-putenv", ".py", 'import os\nos.putenv("{N}", "x")\n'),
    ("py-unsetenv", ".py", 'import os\nos.unsetenv("{N}")\n'),
    # Python: os.environ access forms
    ("py-environ-get", ".py", 'import os\np = os.environ.get("{N}")\n'),
    ("py-environ-get-space", ".py", 'import os\np = os.environ.get ("{N}")\n'),
    ("py-environ-get-newline", ".py", 'import os\np = os.environ.get(\n    "{N}",\n)\n'),
    ("py-environ-get-single-quote", ".py", "import os\np = os.environ.get('{N}')\n"),
    ("py-environ-subscript", ".py", 'import os\np = os.environ["{N}"]\n'),
    ("py-environ-subscript-space", ".py", 'import os\np = os.environ [ "{N}" ]\n'),
    ("py-environ-store", ".py", 'import os\nos.environ["{N}"] = "x"\n'),
    ("py-environ-del", ".py", 'import os\ndel os.environ["{N}"]\n'),
    ("py-environ-in", ".py", 'import os\np = "{N}" in os.environ\n'),
    ("py-environ-not-in", ".py", 'import os\np = "{N}" not in os.environ\n'),
    ("py-environ-setdefault", ".py", 'import os\nos.environ.setdefault("{N}", "x")\n'),
    ("py-environ-pop", ".py", 'import os\nos.environ.pop("{N}", None)\n'),
    ("py-from-os-import-environ", ".py", 'from os import environ\np = environ.get("{N}")\n'),
    ("py-from-os-import-environ-as", ".py", 'from os import environ as E\np = E["{N}"]\n'),
    ("py-import-os-as", ".py", 'import os as o\np = o.environ.get("{N}")\n'),
    ("py-import-os-as-getenv", ".py", 'import os as o\np = o.getenv("{N}")\n'),
    ("py-environ-alias", ".py", 'import os\ne = os.environ\np = e.get("{N}")\n'),
    ("py-environ-copy", ".py", 'import os\ne = os.environ.copy()\ne["{N}"] = "x"\n'),
    ("py-environ-dict-copy", ".py", 'import os\ne = dict(os.environ)\np = e.get("{N}")\n'),
    ("py-environ-splat-copy", ".py", 'import os\ne = {{**os.environ}}\np = "{N}" in e\n'),
    # Python: name constants and folded expressions as the key
    ("py-key-module-constant", ".py", 'import os\nK = "{N}"\np = os.environ.get(K)\n'),
    ("py-key-concat", ".py", 'import os\np = os.getenv("{N}"[:16] + "{N}"[16:])\n'),
    ("py-key-fstring", ".py", 'import os\np = os.environ[f"{N}"]\n'),
    # Python: child-environment dicts and keyword names (subprocess env=, dict(os.environ, X=), helpers)
    ("py-subprocess-env-dict", ".py", 'import os, subprocess\nsubprocess.run(["x"], env={{**os.environ, "{N}": "p"}})\n'),
    ("py-subprocess-env-plain-dict", ".py", 'import subprocess\nsubprocess.run(["x"], env={{"{N}": "p"}})\n'),
    ("py-env-dict-variable", ".py", 'import subprocess\nenv = {{"{N}": "p"}}\nsubprocess.run(["x"], env=env)\n'),
    ("py-dict-environ-keyword", ".py", 'import os\nenv = dict(os.environ, {N}="p")\n'),
    ("py-env-update-keyword", ".py", 'import os\nenv = os.environ.copy()\nenv.update({N}="p")\n'),
    ("py-helper-keyword", ".py", 'env = engine_child_env({N}="p")\n'),
    ("py-monkeypatch-setenv", ".py", 'def test_x(monkeypatch):\n    monkeypatch.setenv("{N}", "p")\n'),
    ("py-monkeypatch-delenv", ".py", 'def test_x(monkeypatch):\n    monkeypatch.delenv("{N}", raising=False)\n'),
    # Python: the name reaches the env read through a variable (caught only by CONST_ARM; Fable r2 BLOCKER)
    ("py-loop-over-tuple", ".py", 'import os\nfor env in ("{N}", "PYTHS_BIN"):\n    v = os.environ.get(env)\n'),
    ("py-keys-tuple-comprehension", ".py",
     'import os\nkeys = ("PYTHSCRIBE_CACHE", "{N}")\nold = {{k: os.environ.get(k) for k in keys}}\n'),
    ("py-cross-module-constant", ".py", '"""helpers: imported as `from helpers import FAULTS_ENV`."""\nFAULTS_ENV = "{N}"\n'),
    ("py-loop-over-list-store", ".py", 'import os\nfor k in ["{N}"]:\n    os.environ[k] = "x"\n'),
    ("py-helper-takes-mapping", ".py", 'import os\ndef pick(env):\n    return env.get("{N}")\np = pick(os.environ)\n'),
    # Python: JS / shell embedded in a string constant
    ("py-embedded-js", ".py", 'DRV = "const p = process.env.{N};"\n'),
    ("py-embedded-shell", ".py", 'import subprocess\nsubprocess.run("echo ${N}", shell=True)\n'),
    # JS
    ("js-dot", ".mjs", "const p = process.env.{N};\n"),
    ("js-dot-space", ".js", "const p = process.env .{N};\n"),
    ("js-bracket-double", ".mjs", 'const p = process.env["{N}"];\n'),
    ("js-bracket-single", ".js", "const p = process.env['{N}'];\n"),
    ("js-bracket-backtick", ".mjs", "const p = process.env[`{N}`];\n"),
    ("js-in", ".mjs", 'const p = "{N}" in process.env;\n'),
    ("js-destructure", ".mjs", "const {{ HOME, {N} }} = process.env;\n"),
    ("js-deno", ".ts", 'const p = Deno.env.get("{N}");\n'),
    ("js-bun", ".ts", "const p = Bun.env.{N};\n"),
    ("js-cjs", ".cjs", "module.exports = process.env.{N};\n"),
    # shell
    ("sh-dollar", ".sh", 'echo "$' + "{N}" + '"\n'),
    ("sh-brace", ".sh", 'echo "${{{N}}}"\n'),
    ("sh-brace-default", ".sh", 'p="${{{N}:-x}}"\n'),
    ("sh-brace-unset-default", ".bash", 'p="${{{N}-x}}"\n'),
    ("sh-brace-required", ".sh", ': "${{{N}:?unset}}"\n'),
)


def _planted(form, name: str) -> tuple:
    fid, ext, tpl = form
    return f"tests/planted_{fid.replace('-', '_')}{ext}", tpl.format(N=name)


def _allowed() -> frozenset:
    return _gate_env.allowlist()


# --------------------------------------------------------------------------- the boundary gate
@pytest.mark.parametrize("nt", [False, True], ids=["posix", "nt"])
def test_gate_env_names_every_env_reference_is_on_the_list(nt):
    """Every PYTHSCRIBE_* / PYTHS_* name the tests and the pip package reference through the environment is on the
    committed list, as POSIX and as Windows name it."""
    allowed = _allowed()
    assert {"PYTHSCRIBE_PYTHS", "PYTHSCRIBE_PYTHS_TEST_FAULTS", "PYTHS_BIN"} <= allowed, allowed
    files = _tree_sources()
    n_refs = sum(len(env_refs(p, s)) for p, s in files.items())
    assert n_refs >= 10, f"the scan found {n_refs} references: the readers are vacuous"
    assert off_list_reads(files, allowed, nt) == []


@pytest.mark.parametrize("stale", STALES, ids=["pythscribe-pyths", "pythscribe", "pyths"])
@pytest.mark.parametrize("form", SIBLING_FORMS, ids=[f[0] for f in SIBLING_FORMS])
def test_gate_env_names_sibling_form_is_flagged(form, stale):
    """RED row: the form planted with an off-list name of either family is flagged; discrimination row: with a
    listed name it is not (so the reader is not flagging the form regardless of the name)."""
    allowed = _allowed()
    assert GOOD in allowed and stale not in allowed
    path, src = _planted(form, stale)
    assert off_list_reads({path: src}, allowed) == [(path, stale)], (form[0], src)
    path, src = _planted(form, GOOD)
    assert off_list_reads({path: src}, allowed) == [], (form[0], src)
    assert GOOD in env_refs(path, src), (form[0], "the listed-name twin is not even read", src)


def test_gate_env_names_control_planted_into_the_real_tree_turns_the_gate_red():
    """End to end: the real tree plus every planted stale form yields exactly the planted findings (the full-tree
    gate would be RED on each, and nothing from the real tree is masked or added)."""
    exported = _allowed()
    files = _tree_sources()
    planted = dict(_planted(f, STALE) for f in SIBLING_FORMS)
    assert not set(planted) & set(files)
    got = off_list_reads({**files, **planted}, exported)
    assert got == sorted((p, STALE) for p in planted)


def test_gate_env_names_control_the_generator_is_not_vacuous_against_the_r1_reader():
    """The generator discriminates readers: the r1 regex reader misses the forms Codex r1 found (`os.getenv`,
    `os.environ.get (`), so a gate reverted to it would fail the sibling-form rows above."""
    missed = [f[0] for f in SIBLING_FORMS if STALE not in legacy_reads(*_planted(f, STALE))]
    assert {"py-getenv", "py-getenv-default", "py-environ-get-space", "py-subprocess-env-dict",
            "js-dot", "sh-brace"} <= set(missed), missed
    assert len(missed) >= len(SIBLING_FORMS) // 2, missed


def test_gate_env_names_control_a_stale_export_list_is_flagged():
    """The other side of the boundary: if the gate stopped exporting the test-faults name, the real tree's reads of
    it are flagged."""
    exported = _allowed() - {"PYTHSCRIBE_PYTHS_TEST_FAULTS"}
    got = off_list_reads(_tree_sources(), exported)
    assert got and {n for _, n in got} == {"PYTHSCRIBE_PYTHS_TEST_FAULTS"}, got


# Reader mutants: each drops one recognition arm; the sibling-form rows it guards must go RED under it.
READER_MUTANTS = (
    ("no-os-env-funcs", "ENV_FUNCS", set(), "py-getenv"),
    ("no-environ-methods", "ENVIRON_METHODS", set(), "py-environ-get-space"),
    ("no-patch-methods", "PATCH_METHODS", set(), "py-monkeypatch-setenv"),
    ("no-copiers", "COPIERS", set(), "py-environ-copy"),
    ("no-js-forms", "JS_FORMS", (), "js-dot"),
    ("no-sh-forms", "SH_FORMS", (), "sh-brace-default"),
)


@pytest.mark.parametrize("mutant", READER_MUTANTS, ids=[m[0] for m in READER_MUTANTS])
def test_gate_env_names_control_reader_mutant_misses_its_form(monkeypatch, mutant):
    _, attr, value, form_id = mutant
    form = next(f for f in SIBLING_FORMS if f[0] == form_id)
    path, src = _planted(form, STALE)
    assert off_list_reads({path: src}, _allowed()) == [(path, STALE)]       # the shipped reader: flagged
    monkeypatch.setitem(globals(), "CONST_ARM", False)   # isolate the structural arm (CONST_ARM covers literals too)
    assert off_list_reads({path: src}, _allowed()) == [(path, STALE)], ("the structural arm alone", form_id)
    monkeypatch.setitem(globals(), attr, value)
    assert off_list_reads({path: src}, _allowed()) == [], (attr, form_id)   # the mutant: missed (row RED)


def test_gate_env_names_control_dict_key_arm_removed_misses_the_env_dict(monkeypatch):
    form = next(f for f in SIBLING_FORMS if f[0] == "py-subprocess-env-plain-dict")
    path, src = _planted(form, STALE)
    assert off_list_reads({path: src}, _allowed()) == [(path, STALE)]
    monkeypatch.setitem(globals(), "CONST_ARM", False)
    assert off_list_reads({path: src}, _allowed()) == [(path, STALE)]
    monkeypatch.setattr(_EnvReader, "visit_Dict", lambda self, node: self.generic_visit(node))
    assert off_list_reads({path: src}, _allowed()) == []


THROUGH_A_VARIABLE = ("py-loop-over-tuple", "py-keys-tuple-comprehension", "py-cross-module-constant",
                      "py-loop-over-list-store", "py-helper-takes-mapping")


@pytest.mark.parametrize("form_id", THROUGH_A_VARIABLE)
def test_gate_env_names_control_constant_arm_mutant_misses_the_variable_forms(monkeypatch, form_id):
    """Reader mutant for the root fix: a reader that ignores the collected constants (the r2 reader) misses every
    name-through-a-variable form, so each of these rows goes RED under it."""
    form = next(f for f in SIBLING_FORMS if f[0] == form_id)
    path, src = _planted(form, STALE)
    assert off_list_reads({path: src}, _allowed()) == [(path, STALE)]       # the shipped reader: flagged
    monkeypatch.setitem(globals(), "CONST_ARM", False)
    assert off_list_reads({path: src}, _allowed()) == [], form_id           # the mutant: missed (row RED)


def test_gate_env_names_control_constant_arm_does_not_make_the_gate_vacuous():
    """Counting every name constant must not turn into "mentioned somewhere, so fine": the allowed set comes only
    from the committed list, so a stale name whose ONLY mention in the whole tree is one bare constant (no env call in
    sight) is still RED, alone and planted into the real tree; and the real tree stays clean under the wider arm."""
    exported = _allowed()
    assert exported == _gate_env.allowlist(_gate_env.ALLOWLIST.read_text(encoding="utf-8"))
    lone = "PYTHSCRIB" + "E_PYTHS_NOWHERE"           # split: no piece IS a name (this file is scanned too)
    files = _tree_sources()
    assert not any(lone in s for s in files.values()) and lone not in exported      # nobody mentions it anywhere
    planted = {"tests/planted_lone_constant.py": f'X = "{lone}"\n'}
    assert off_list_reads(planted, exported) == [("tests/planted_lone_constant.py", lone)]
    assert off_list_reads({**files, **planted}, exported) == [("tests/planted_lone_constant.py", lone)]
    assert off_list_reads(files, exported) == []


# --------------------------------------------------------------------------- the committed list is exact (sweep14e)
CI_WORKFLOWS = REPO / ".github" / "workflows"
# modules outside the scanned trees that a test imports and runs in its own (checked) environment
KG_TOOLS = ("tools/compiler_kg/drift_check.py", "tools/compiler_kg/temporal_kg.py")
IMPORTED = present(("scripts/gate_registry.py", *KG_TOOLS, "scripts/verify_embedded_runtime.py", "examples/wasm-use-cases/features_lib.py",
                    "examples/gradio-image-preprocess/app.py"))
CRM_RECIPE = REPO / "scripts" / "crm" / "recipe.json"
RECIPE_ENV = re.compile(r'"env":\s*"((?:PYTHSCRIBE|PYTHS)_[A-Z0-9_]+)"')
WORD = re.compile(r"(?<![A-Za-z0-9_])((?:PYTHSCRIBE|PYTHS)_[A-Z0-9_]+)(?![A-Za-z0-9_])")
RS_LITERAL = re.compile(r'"((?:PYTHSCRIBE|PYTHS)_[A-Z0-9_]+)"')


def _sources(root: Path, exts) -> dict:
    out = {}
    for f in root.rglob("*"):
        if f.suffix in exts and f.is_file() and not {"node_modules", "target"} & set(f.parts):
            out[str(f.relative_to(REPO))] = f.read_text(encoding="utf-8", errors="replace")
    return out


def name_users(tree: dict | None = None) -> dict:
    """name -> the files that use it, from every user of the family: the tests and the pip package (the readers
    above), the gate script (its exports and `$X` reads), the CI workflows (any mention: `env:` keys, `${{ env.X }}`,
    shell), the compiler crates (a Rust string literal: `env::var("X")`, `.env("X", ..)`, `option_env!("X")`) and the
    JS runtime (the JS readers); the IMPORTED modules (the Python readers); and the crm recipe (its `"env"` values: the names `scripts/crm`, imported by the crm
    tests, reads through a computed key)."""
    users: dict = {}

    def add(path, names):
        for n in names:
            users.setdefault(n, set()).add(path)

    for p, s in (_tree_sources() if tree is None else tree).items():
        add(p, env_refs(p, s))
    gate = GATE.read_text(encoding="utf-8")
    add("scripts/pip_suite_gate.sh", gate_exports(gate) | set(sh_env_refs(gate)))
    add("scripts/crm/recipe.json", RECIPE_ENV.findall(CRM_RECIPE.read_text(encoding="utf-8")))
    for p in IMPORTED:
        add(p, env_refs(p, (REPO / p).read_text(encoding="utf-8")))
    for p, s in _sources(CI_WORKFLOWS, {".yml", ".yaml"}).items():
        add(p, WORD.findall(s))
    for p, s in _sources(REPO / "crates", {".rs"}).items():
        add(p, RS_LITERAL.findall(s))
    for p, s in {**_sources(REPO / "runtime", JS_EXT), **_sources(REPO / "crates", JS_EXT)}.items():
        add(p, js_env_refs(s))
    return users


def list_findings(allowed, users: dict) -> dict:
    """The list against its users: `missing` (a used family name not listed), `stale` (a listed name nobody uses),
    `gate` (the gate's compiler-binary exports differ from the list's `PYTHSCRIBE_PYTHS*` entries)."""
    used = {n for n in users if _gate_env.in_family(n)}
    gate = gate_exports(GATE.read_text(encoding="utf-8"))
    pyths = {n for n in gate if n.startswith("PYTHSCRIBE_PYTHS")}
    return {
        "missing": sorted(n for n in used if n not in allowed and n.isupper()),
        "stale": sorted(set(allowed) - used),
        "gate": sorted(pyths ^ {n for n in allowed if n.startswith("PYTHSCRIBE_PYTHS")}),
    }


@pytest.fixture(scope="module")
def users():
    return name_users()


# a listed name may have its only user among the files the published tree lacks
@dev_only(*KG_TOOLS)
def test_gate_env_names_the_list_is_exactly_the_names_in_use(users):
    """Single source: every family name in use anywhere is listed, every listed name is in use, and the gate script
    exports exactly the list's compiler-binary names (C7 B16)."""
    assert list_findings(_allowed(), users) == {"missing": [], "stale": [], "gate": []}
    assert len(_allowed()) >= 50 and len(users) >= len(_allowed())


@dev_only(*KG_TOOLS)
def test_gate_env_names_control_dropping_any_list_entry_is_red(users):
    """Each entry removed from the list, one at a time, turns the gate RED (reported missing): no entry is dead
    weight that a reader would not notice."""
    allowed = _allowed()
    for name in sorted(allowed):
        f = list_findings(allowed - {name}, users)
        assert name in f["missing"], (name, f)
    with pytest.raises(_gate_env.GateEnvNameError):
        _gate_env.allowlist("# only comments\n")
    with pytest.raises(_gate_env.GateEnvNameError):
        _gate_env.allowlist("pyths_lower_case\n")


@dev_only(*KG_TOOLS)
def test_gate_env_names_control_a_stale_list_entry_is_red(users):
    """The other direction: a listed name nobody uses is RED, and so is a gate export the list lacks."""
    extra = "PYTH" + "S_NOBODY_USES_THIS"
    assert list_findings(_allowed() | {extra}, users)["stale"] == [extra]
    pyths = "PYTHSCRIB" + "E_PYTHS_TEST_FAULTS"
    assert list_findings(_allowed() - {pyths}, users)["gate"] == [pyths]


def test_gate_env_names_control_an_unlisted_user_is_red(users):
    """A family name used only by CI, only by a crate or only by the runtime is still a user of the list."""
    planted = {
        ".github/workflows/planted.yml": "env:\n  " + "PYTH" + "S_CI_ONLY" + ": 1\n",
        "crates/planted/src/lib.rs": 'fn f() { std::env::var("' + "PYTH" + 'S_CRATE_ONLY").ok(); }\n',
        "runtime/src/planted.js": "export const p = process.env." + "PYTHSCRIB" + "E_RUNTIME_ONLY;\n",
    }
    got = dict(users)
    for p, s in planted.items():
        names = WORD.findall(s) if p.endswith(".yml") else RS_LITERAL.findall(s) if p.endswith(".rs") \
            else js_env_refs(s)
        for n in names:
            got.setdefault(n, set()).add(p)
    assert list_findings(_allowed(), got)["missing"] == sorted(
        ["PYTH" + "S_CI_ONLY", "PYTH" + "S_CRATE_ONLY", "PYTHSCRIB" + "E_RUNTIME_ONLY"])


# --------------------------------------------------------------------------- host name semantics (sweep14e)
# An off-list name spelled lower-case and mixed-case (built at run time: the scan of this file must not see them).
LOWER = ("pythscrib" + "e_review_offlist", "Pyth" + "s_Review_Offlist")
CASE_FORMS = ("py-getenv", "py-environ-get", "py-environ-subscript", "py-subprocess-env-plain-dict",
              "py-dict-environ-keyword", "py-monkeypatch-setenv", "js-dot", "js-bracket-double", "sh-brace")


@pytest.mark.parametrize("name", LOWER, ids=["lower", "mixed"])
@pytest.mark.parametrize("form_id", CASE_FORMS)
def test_gate_env_names_case_folded_name_is_red_on_windows_semantics(form_id, name):
    """On Windows the host upper-cases the name (`Lib/os.py:_create_environ_mapping`, nt `encodekey`), so the
    lower-case / mixed-case spelling IS the off-list family name: RED. On POSIX it is another variable, outside the
    family: not flagged. A listed name spelled lower-case is the listed name on Windows: not flagged."""
    form = next(f for f in SIBLING_FORMS if f[0] == form_id)
    path, src = _planted(form, name)
    assert off_list_reads({path: src}, _allowed(), nt=True) == [(path, name)], (form_id, src)
    assert off_list_reads({path: src}, _allowed(), nt=False) == [], (form_id, src)
    path, src = _planted(form, GOOD.lower())
    assert off_list_reads({path: src}, _allowed(), nt=True) == [], (form_id, src)


def test_gate_env_names_control_no_host_normalization_misses_the_case_forms(monkeypatch):
    """Mutant: a gate that compares names as spelled (no nt upper-casing) misses the lower-case form: row RED."""
    path, src = _planted(next(f for f in SIBLING_FORMS if f[0] == "py-getenv"), LOWER[0])
    assert off_list_reads({path: src}, _allowed(), nt=True) == [(path, LOWER[0])]
    monkeypatch.setattr(_gate_env, "host_name", lambda key, nt=None: key)
    assert off_list_reads({path: src}, _allowed(), nt=True) == []
