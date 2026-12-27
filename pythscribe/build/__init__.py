"""`python -m pythscribe.build <module.py>` -- the explicit build step (plan §6).

For every statically-readable `@wasm` def in the module (found by parsing, NOT by
importing -- the build must not execute user code), run the pinned `pyths compile
--target js+wasm` on the extracted kernel and lay a verified artifact directory beside the
source (`artifacts.py` documents the layout). Idempotent: an artifact whose manifest
verifies against the current kernel source and compiler pin is left untouched.

Hard rules (each is a gate, not a nicety):
  * the compiler must actually emit a `.wasm` -- a JS-only result is a BUILD ERROR, never
    a silently-JS artifact (that would be the unrouted-function failure in disguise);
  * the glue's bare `pyths-runtime` IMPORT SPECIFIERS (only those) are rewritten to a
    relative runtime copy, and the copy is the transitive import closure of what the glue
    actually imports (sealed per artifact for M0 -- a shared, content-addressed runtime is
    an M1/M2 item; see review R1/N1), with LF line endings and no dangling sourcemap refs;
  * every text file is written with LF so the manifest hashes are platform-independent;
  * the reported `pyths --version` must equal the pin.
"""
from __future__ import annotations

import functools
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from .._pin import COMPILER_COMMIT, COMPILER_VERSION, MANIFEST_SCHEMA
from .._proc import run_text
from .._static import engine_signature, find_wasm_defs, kernel_source, sha256_text
from ..artifacts import (
    MANIFEST_NAME,
    ArtifactError,
    ArtifactInfo,
    artifact_dir_for,
    engine_artifact_dir_for,
    loadability_problem,
    manifest_self_hash,
    sha256_file,
    verify,
)
from .optimizer import Optimizer, compiler_pass_off_env, optimize_artifact_wasm, resolve_wasm_opt

__all__ = [
    "BuildError", "build_module", "build_kernel", "find_pyths", "bundled_pyths", "find_runtime_dir",
    "strip_trailing_sourcemap_comment", "SOURCE_INSTALL_NOTICE", "LAUNCHER_PROBE_ENV", "LAUNCHER_PROBE_REPLY",
    "artifact_is_fresh",
    "artifact_is_current",
]

PYTHS_ENV = "PYTHSCRIBE_PYTHS"
RUNTIME_ENV = "PYTHSCRIBE_RUNTIME_DIR"
_REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_DIRNAME = "pyths-runtime"
# M0.2 (spec 13-09-26): the prepared `pyths-runtime` npm payload vendored into the wheel as package
# data -- the SAME bytes as `dist/runtime-payload/` and the published tarball (raw-byte mirror gate:
# scripts/verify_runtime_mirror.py). This is what makes `pyths build` node/npm/network-free.
_VENDORED_RUNTIME = Path(__file__).resolve().parents[1] / "_runtime" / RUNTIME_DIRNAME


class BuildError(RuntimeError):
    pass


class CrmPublishGateError(BuildError):
    """#534 (r1 S3): the CORE-MATH splice (`pyths splice`) or its publish gate (`pyths splice --check`)
    refused the compiled module. Its OWN class, so compile-on-first-call reports it under its own fallback
    reason (`crm-publish-gate-red`), never as an ordinary "not WASM-eligible" kernel: the Python body that
    then runs computes `math` with the platform libm, not the correctly rounded routines."""


def _write_lf(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")


# M1.2 (spec 13-09-26): the native compiler BUNDLED into the wheel as package data at
# pythscribe/_bin/pyths[.exe] (staged from the finalized release binary B_t by the cibuildwheel
# leg; gitignored in the checkout). Resolution order below. The `pyths` console script
# (`pythscribe._launcher`) is a Python LAUNCHER that forwards to this binary -- so a PATH search
# must never hand the launcher back to itself (T1: the recursion class), which is why every PATH
# candidate goes through launcher-exclusion + native validation before it is accepted.
_BUNDLED_DIR = Path(__file__).resolve().parents[1] / "_bin"
_BINARY_NAMES = ("pyths.exe", "pyths") if os.name == "nt" else ("pyths", "pyths.exe")
# The probe protocol: `find_pyths()` runs a PATH candidate's `--version` with this variable set.
# The native compiler ignores it and prints `pyths <ver>`; ANY pythscribe launcher (this venv's
# or another's) answers `LAUNCHER_PROBE_REPLY` and exits 3 WITHOUT forwarding -- so a launcher
# can never pass the probe and the probe itself can never recurse.
LAUNCHER_PROBE_ENV = "PYTHSCRIBE_LAUNCHER_PROBE"
LAUNCHER_PROBE_REPLY = "pythscribe-launcher"
_VERSION_LINE = re.compile(r"^pyths (\d+\.\d+\.\d+\S*)\s*$")
# set by pythscribe._launcher.main() to the running launcher's own argv[0] (an extra exclusion)
_RUNNING_LAUNCHER_ARGV0: Path | None = None

SOURCE_INSTALL_NOTICE = (
    "no prebuilt compiler for this platform / source install: `pyths build` and compile-on-first-call "
    "are unavailable; prebuilt `__pythscribe__/` artifacts and the Python fallback still work "
    f"(set {PYTHS_ENV}=<path to a `cargo build --release --bin pyths` binary> to use one)"
)


def bundled_pyths() -> Path | None:
    """The in-wheel binary (absolute, normalized) or None (source install / no wheel for this platform)."""
    for name in _BINARY_NAMES:
        p = _BUNDLED_DIR / name
        if p.is_file():
            return Path(os.path.normpath(p.resolve()))
    return None


def _launcher_paths() -> list[Path]:
    """Every path the pythscribe `pyths` console script can have in THIS interpreter's environment
    (venv + base prefix scripts dirs, `pyths`, `pyths.exe`, `pyths-script.py`), plus the running
    launcher's own argv[0]. A PATH candidate that is one of these is the launcher by identity --
    rejected before anything is executed."""
    import sysconfig

    dirs: list[Path] = []
    for d in (sysconfig.get_path("scripts"), os.path.join(sys.prefix, "Scripts"), os.path.join(sys.prefix, "bin"),
              os.path.join(sys.base_prefix, "Scripts"), os.path.join(sys.base_prefix, "bin")):
        if d:
            dirs.append(Path(d))
    out: list[Path] = []
    for d in dirs:
        for name in ("pyths", "pyths.exe", "pyths-script.py", "pyths.cmd", "pyths.bat"):
            out.append(d / name)
    if _RUNNING_LAUNCHER_ARGV0 is not None:
        out.append(_RUNNING_LAUNCHER_ARGV0)
    return out


def _same(a: Path, b: Path) -> bool:
    try:
        return a.exists() and b.exists() and os.path.samefile(a, b)
    except OSError:
        return False


def _reject_launcher(cand: Path) -> str | None:
    """Why `cand` must NOT be accepted as the compiler (None == may be probed). Never executes it."""
    low = cand.name.lower()
    if low.endswith((".py", ".pyw", "-script.py", ".cmd", ".bat")):
        return "a Python/script wrapper, not the compiler"
    for lp in _launcher_paths():
        if _same(cand, lp):
            return "the pythscribe `pyths` console script (launcher) itself"
    try:
        with open(cand, "rb") as f:
            head = f.read(4)
    except OSError as e:
        return f"unreadable ({e})"
    if head[:2] == b"#!":
        return "a text shebang wrapper (the console script), not a native executable"
    from ._native import sniff_format

    if sniff_format(head) is None:
        return "not a native executable (no ELF/Mach-O/PE magic)"
    return None


def _probe_native(cand: Path) -> str | None:
    """Run `cand --version` under the probe protocol. None == accepted (prints `pyths <ver>`)."""
    env = {**os.environ, LAUNCHER_PROBE_ENV: "1"}
    try:
        out = run_text([str(cand), "--version"], capture_output=True, check=False, env=env, timeout=20)
    except (OSError, subprocess.SubprocessError) as e:
        return f"`--version` did not run ({e})"
    first = (out.stdout or "").strip().splitlines()[:1]
    if out.returncode != 0 or not first:
        if LAUNCHER_PROBE_REPLY in (out.stdout + out.stderr):
            return "a pythscribe launcher (answered the probe), not the compiler"
        return f"`--version` failed (exit {out.returncode}): {(out.stderr or out.stdout).strip()[:200]}"
    if not _VERSION_LINE.match(first[0]):
        return f"`--version` printed {first[0]!r}, not `pyths <version>`"
    return None


def _path_candidates(name: str = "pyths") -> list[Path]:
    """Every `pyths` executable on PATH, in PATH order -- absolute PATH entries only, never the cwd
    (the same discipline as the compiler's own `procutil::resolve_program`). `shutil.which` returns
    only the FIRST hit, which in a venv is the console script; we need to look past it."""
    exts = [""]
    if os.name == "nt":
        pathext = [e.lower() for e in os.environ.get("PATHEXT", ".EXE;.BAT;.CMD").split(os.pathsep) if e]
        exts = pathext + [""]
    seen: set[str] = set()
    out: list[Path] = []
    for d in os.environ.get("PATH", "").split(os.pathsep):
        if not d or not os.path.isabs(d):
            continue
        for ext in exts:
            p = Path(d) / f"{name}{ext}"
            key = os.path.normcase(os.path.normpath(str(p)))
            if key in seen:
                continue
            seen.add(key)
            if p.is_file():
                out.append(p)
    return out


def find_pyths() -> Path:
    """Resolve the compiler (plan M1.2): `PYTHSCRIBE_PYTHS` -> the BUNDLED `pythscribe/_bin/pyths[.exe]`
    -> `<repo>/target/release` (dev checkout) -> PATH, with launcher-exclusion + native validation.
    Never returns the `pyths` console script; never recurses (the probe protocol above)."""
    from ._native import NativeFormatError, host_mismatch, inspect_binary

    cand = os.environ.get(PYTHS_ENV)
    if cand:
        p = Path(cand)
        if not p.is_file():
            raise BuildError(f"{PYTHS_ENV}={cand!r} is not a file")
        for lp in _launcher_paths():
            if _same(p, lp):
                raise BuildError(f"{PYTHS_ENV}={cand!r} is the pythscribe `pyths` launcher, not the compiler (point it at a native `pyths` binary)")
        return Path(os.path.normpath(p.resolve()))
    bundled = bundled_pyths()
    if bundled is not None:
        try:
            with open(bundled, "rb") as f:
                info = inspect_binary(f.read())
        except NativeFormatError as e:
            raise BuildError(f"bundled compiler {bundled} is not a native executable ({e}); reinstall pythscribe") from None
        mismatch = host_mismatch(info)
        if mismatch:
            raise BuildError(mismatch)
        return bundled
    for name in _BINARY_NAMES:
        p = _REPO_ROOT / "target" / "release" / name
        if p.is_file():
            return p
    rejected: list[str] = []
    for c in _path_candidates():
        why = _reject_launcher(c) or _probe_native(c)
        if why is None:
            return Path(os.path.normpath(c.resolve()))
        rejected.append(f"{c}: {why}")
    detail = ("; PATH candidates rejected: " + " | ".join(rejected)) if rejected else ""
    if not _BUNDLED_DIR.is_dir():
        raise BuildError(f"pyths compiler not found -- {SOURCE_INSTALL_NOTICE}{detail}")
    raise BuildError(
        f"pyths compiler not found: the bundled binary is missing from {_BUNDLED_DIR} (damaged install? "
        f"`pip install --force-reinstall pythscribe`), no dev build at {_REPO_ROOT / 'target' / 'release'}, "
        f"and no native `pyths` on PATH; or set {PYTHS_ENV}=<path to pyths>{detail}"
    )


def find_runtime_dir(pyths: Path | None = None) -> Path:
    """The `pyths-runtime` `src/` directory the artifact's runtime closure is copied from.
    Order (plan M0.2): `PYTHSCRIBE_RUNTIME_DIR` -> the VENDORED in-package payload
    (`pythscribe/_runtime/pyths-runtime/src`, present in every wheel and in the checkout) ->
    the external dev fallback (`<repo>/runtime/src`, only when the vendored copy is absent)."""
    cand = os.environ.get(RUNTIME_ENV)
    if cand:
        p = Path(cand)
        if (p / "index.js").is_file():
            return p
        raise BuildError(f"{RUNTIME_ENV}={cand!r} has no index.js")
    vendored = _VENDORED_RUNTIME / "src"
    if (vendored / "index.js").is_file():
        return vendored
    roots = [_REPO_ROOT]
    if pyths is not None:
        parents = Path(pyths).resolve().parents
        if len(parents) > 2:
            roots.append(parents[2])  # <repo>/target/release/pyths -> <repo>
    for root in roots:
        p = root / "runtime" / "src"
        if (p / "index.js").is_file():
            return p
    raise BuildError(
        f"pyths-runtime sources not found (vendored copy {vendored} is absent); set {RUNTIME_ENV}=<path to runtime/src>"
    )


_BLOB_DIGESTS: dict[str, str] = {}


def crm_blob_digest(pyths: Path | None = None) -> str:
    """#534 (requirements §6, fable r2 S6): the digest of the CORE-MATH blob THIS compiler embeds
    (`pyths splice --blob-digest`, computed by the binary from its embedded bytes). It keys the JIT
    cache and is recorded in the manifest, so a kernel spliced under one blob is never adopted under
    another (a dev build or a pin bump inside one COMPILER_VERSION). "none" when no compiler resolves."""
    try:
        pyths = pyths or find_pyths()
    except BuildError:
        return "none"
    key = str(pyths)
    if key not in _BLOB_DIGESTS:
        out = run_text([str(pyths), "splice", "--blob-digest"], capture_output=True, check=False)
        d = out.stdout.strip()
        if out.returncode != 0 or len(d) != 64:
            raise BuildError(f"`{pyths} splice --blob-digest` failed: {out.stderr.strip() or out.stdout.strip()}")
        _BLOB_DIGESTS[key] = d
    return _BLOB_DIGESTS[key]


def _crm_fault() -> str | None:
    """The pip driver's CRM order controls (tests only; `PYTHSCRIBE_TEST_FAULT`, status.py's channel)."""
    from ..runtime import status as _status

    return _status._fault()


def pyths_version(pyths: Path) -> str:
    out = run_text([str(pyths), "--version"], capture_output=True, check=False)
    if out.returncode != 0:
        raise BuildError(f"`{pyths} --version` failed: {out.stderr.strip()}")
    # "pyths 0.2.4"
    return out.stdout.strip().split()[-1]


# Only IMPORT/EXPORT SPECIFIERS are rewritten -- `from "..."`, `import "..."`, `import("...")`
# -- never an arbitrary string literal in user code (review R1/SF13).
_RUNTIME_SPEC = re.compile(
    r"""(?P<pre>\b(?:from|import)\s*\(?\s*)(?P<q>["'])pyths-runtime(?P<sub>/[A-Za-z0-9_./-]+)?(?P=q)"""
)


def _rewrite_runtime_imports(js: str) -> str:
    def sub(m: re.Match[str]) -> str:
        q, sub_path = m.group("q"), m.group("sub")
        if not sub_path:
            target = f"./{RUNTIME_DIRNAME}/index.js"
        elif sub_path.endswith(".js") or sub_path.endswith(".mjs"):
            target = f"./{RUNTIME_DIRNAME}{sub_path}"
        else:
            target = f"./{RUNTIME_DIRNAME}{sub_path}.js"
        return f"{m.group('pre')}{q}{target}{q}"

    return _RUNTIME_SPEC.sub(sub, js)


_REL_SPEC = re.compile(r"""(?:\bfrom\s*|\bimport\s*\(?\s*)(["'])(\.{1,2}/[^"']+)\1""")
_SOURCEMAP_COMMENT_PREFIX = "//# sourceMappingURL="


def strip_trailing_sourcemap_comment(text: str, basename: str) -> str:
    """M0.4 (spec 13-09-26, blocker #5): the ARTIFACT-ONLY sourcemap strip, made sound.

    Strips the map comment IFF `text` ends LITERALLY with ``\\n//# sourceMappingURL=<basename>.map``
    followed by at most ONE terminal ``\\n`` (or is exactly that directive, for a comment-only
    file) -- for ``core.js``, ``//# sourceMappingURL=core.js.map`` -- which is the position + name
    the `runtime_maps.rs` invariant guarantees for every shipped runtime `.js`. NOTHING else is
    touched: a directive with trailing spaces, an indented one, one followed by a blank line, a
    `sourceMappingURL` line anywhere else (inside a template literal, mid-file) -- all preserved
    byte-for-byte (codex M0 SF2: no `rstrip`/`strip` slack around the match). (The old MULTILINE
    regex `^\\s*//[#@]\\s*sourceMappingURL=.*$` had no lexical context and deleted such lines inside
    string literals -- the codex reproducer, validation §C3.) Applies only to the per-artifact copy
    under `__pythscribe__/`, never to the vendored payload."""
    directive = f"{_SOURCEMAP_COMMENT_PREFIX}{basename}.map"
    if text in (directive, directive + "\n"):
        return ""
    for suffix in (f"\n{directive}\n", f"\n{directive}"):
        if text.endswith(suffix):
            return text[: len(text) - len(suffix) + 1]  # keep the newline that preceded the directive
    return text


_JS_REGEX_PREFIX_WORDS = frozenset({
    "return", "typeof", "case", "in", "of", "instanceof", "new", "delete", "void", "throw", "do", "else",
    "yield", "await",
})
_JS_REGEX_PREFIX_CHARS = frozenset("(,=:[!&|?{};+-*%<>~^")


def _js_code_view(text: str, *, keep_strings: bool) -> str:
    """Memoized front of `_js_code_view_uncached` (A.11 batch-2 r2 R2-B1): keyed on the file CONTENT,
    so a vendored runtime file is lexed once per process instead of once per scan per kernel
    (the pure-Python lexer made a cold one-kernel build ~5x slower). Content-keyed => never stale."""
    return _js_code_view_cached(text, keep_strings)


@functools.lru_cache(maxsize=256)
def _js_code_view_cached(text: str, keep_strings: bool) -> str:
    return _js_code_view_uncached(text, keep_strings=keep_strings)


def _js_code_view_uncached(text: str, *, keep_strings: bool) -> str:
    """THE lexical view every specifier scan runs over (A.11 batch-2 r1 B4). One tokenizing pass
    that blanks -- same length, newlines kept, so positions hold -- every `//` and `/* */` comment
    and every regex literal, and, when ``keep_strings`` is False, the CONTENTS of every string and
    template literal (the quotes stay, so a literal `import("x")` still reads as literal). Template
    `${...}` expressions are code and are scanned as such. The three specifier regexes (`_REL_SPEC`,
    `_ANY_SPEC` / `_NEW_URL` with strings kept; `_DYNAMIC_NONLITERAL` with strings blanked) never see
    raw text again: a comment that reads `... modules import (json.dumps ...`, a message string that
    contains `import(x)`, or a regex `/import\\(/` is prose, not a dynamic import -- the previous raw
    regex refused the regenerated vendored runtime on exactly such a comment, so every pip `@wasm`
    kernel silently fell back to Python. Rewording the comment was the site patch; this is the class."""
    out: list[str] = []
    n = len(text)

    def blank(s: str) -> str:
        return "".join("\n" if ch == "\n" else " " for ch in s)

    def scan(i: int, in_template_expr: bool) -> int:
        prev_sig = ""  # the last significant (non-blank, non-literal) code char
        word = ""  # the identifier being read (for the regex-vs-division decision)
        prev_word = ""
        depth = 0  # brace depth inside a template `${ ... }` expression
        while i < n:
            c = text[i]
            nxt = text[i + 1] if i + 1 < n else ""
            if c == "/" and nxt == "/":
                j = text.find("\n", i)
                j = n if j < 0 else j
                out.append(blank(text[i:j]))
                i = j
                continue
            if c == "/" and nxt == "*":
                j = text.find("*/", i + 2)
                j = n if j < 0 else j + 2
                out.append(blank(text[i:j]))
                i = j
                continue
            if c in "'\"":
                j = i + 1
                while j < n and text[j] != c and text[j] != "\n":
                    if text[j] == "\\":
                        j += 1
                    j += 1
                closed = j < n and text[j] == c
                j = j + 1 if closed else j
                lit = text[i:j]
                if keep_strings:
                    out.append(lit)
                else:
                    body = lit[1:-1] if closed else lit[1:]
                    out.append(c + blank(body) + (c if closed else ""))
                prev_sig, prev_word, word = c, "", ""
                i = j
                continue
            if c == "`":
                out.append("`")
                i += 1
                while i < n and text[i] != "`":
                    if text[i] == "\\" and i + 1 < n:
                        out.append(text[i : i + 2] if keep_strings else blank(text[i : i + 2]))
                        i += 2
                        continue
                    if text[i] == "$" and i + 1 < n and text[i + 1] == "{":
                        out.append("${")
                        i = scan(i + 2, True)  # stops ON the matching `}`
                        if i < n:
                            out.append("}")
                            i += 1
                        continue
                    out.append(text[i] if keep_strings else blank(text[i]))
                    i += 1
                if i < n:
                    out.append("`")
                    i += 1
                prev_sig, prev_word, word = "`", "", ""
                continue
            if c == "/":
                last_word = word or prev_word
                is_regex = prev_sig == "" or prev_sig in _JS_REGEX_PREFIX_CHARS or last_word in _JS_REGEX_PREFIX_WORDS
                if is_regex:
                    j = i + 1
                    in_class = False
                    while j < n and text[j] != "\n":
                        ch = text[j]
                        if ch == "\\":
                            j += 2
                            continue
                        if in_class:
                            if ch == "]":
                                in_class = False
                        elif ch == "[":
                            in_class = True
                        elif ch == "/":
                            break
                        j += 1
                    j = min(j + 1, n)
                    while j < n and (text[j].isalpha()):
                        j += 1  # flags
                    out.append(blank(text[i:j]))
                    prev_sig, prev_word, word = "/", "", ""
                    i = j
                    continue
            if in_template_expr:
                if c == "{":
                    depth += 1
                elif c == "}":
                    if depth == 0:
                        return i
                    depth -= 1
            out.append(c)
            if c.isalnum() or c in "_$":
                word += c
            elif c.isspace():
                if word:
                    prev_word = word
                word = ""
            else:
                prev_word = ""  # a punctuator ends the keyword's reach (`return (a)/b` divides)
                word = ""
            if not c.isspace():
                prev_sig = c
            i += 1
        return i

    scan(0, False)
    view = "".join(out)
    assert len(view) == len(text), "the lexical view must preserve length"
    return view


def _js_specifiers(regex: "re.Pattern[str]", js: str) -> list[str]:
    """Specifier matches (group 2) of ``regex`` at CODE positions only: the regex runs over the
    strings-kept view (the specifier IS a string literal), and a match is accepted only when its
    keyword starts at a position the strings-blanked view still shows as code -- a `from "./x.js"`
    spelled inside a message string or template literal is prose. Both views are the same length,
    so positions correspond."""
    kept = _js_code_view(js, keep_strings=True)
    code = _js_code_view(js, keep_strings=False)
    return [m.group(2) for m in regex.finditer(kept) if code[m.start()] == kept[m.start()]]


def _relative_specifiers(js: str) -> list[str]:
    return _js_specifiers(_REL_SPEC, js)


def _runtime_closure(runtime_src: Path, entry_specs: list[str]) -> list[Path]:
    """Transitive closure of relative imports inside the runtime, starting from the
    `./pyths-runtime/<x>` specifiers the glue/entry use. Paths are relative to runtime_src."""
    todo: list[Path] = []
    for spec in entry_specs:
        prefix = f"./{RUNTIME_DIRNAME}/"
        if spec.startswith(prefix):
            todo.append(Path(spec[len(prefix):]))
    seen: set[Path] = set()
    while todo:
        rel = todo.pop()
        rel = Path(os.path.normpath(rel.as_posix()))
        if rel in seen:
            continue
        p = runtime_src / rel
        if not p.is_file():
            raise BuildError(f"runtime import target missing: {rel.as_posix()} (under {runtime_src})")
        seen.add(rel)
        js = p.read_text(encoding="utf-8")
        for spec in _relative_specifiers(js):
            todo.append(Path(os.path.normpath((rel.parent / spec).as_posix())))
    if not seen and any(s.startswith(f"./{RUNTIME_DIRNAME}") for s in entry_specs):
        raise BuildError("the emitted glue imports from pyths-runtime but nothing resolved; refusing an empty runtime copy")
    return sorted(seen)


_ANY_SPEC = re.compile(r"""(?:\bfrom\s*|\bimport\s*\(?\s*)(["'])([^"']+)\1""")
_DYNAMIC_NONLITERAL = re.compile(r"""\bimport\s*\(\s*(?!["'])[^)\s]""")
_NEW_URL = re.compile(r"""new\s+URL\(\s*(["'])([^"']+)\1\s*,\s*import\.meta\.url""")


def _check_artifact_specifiers(adir: Path, js_files: list[Path]) -> None:
    """ONE post-condition over every shipped JS file (R2/S6): every import/export specifier
    and every `new URL(x, import.meta.url)` must be RELATIVE and resolve to a file inside the
    artifact directory; no bare `pyths-runtime` (or any other bare/npm specifier) survives;
    no non-literal dynamic import (the closure cannot follow it). This makes "every byte the
    browser loads is listed" true by construction, not by two regexes agreeing."""
    for js in js_files:
        text = js.read_text(encoding="utf-8")
        rel = js.relative_to(adir).as_posix()
        # B4: both scans run over the lexical CODE view, never raw text (comments, regex literals
        # and -- for the dynamic-import check -- string contents are blanked by _js_code_view).
        if _DYNAMIC_NONLITERAL.search(_js_code_view(text, keep_strings=False)):
            raise BuildError(f"{rel}: non-literal dynamic import() cannot be sealed into an artifact")
        specs = _js_specifiers(_ANY_SPEC, text) + _js_specifiers(_NEW_URL, text)
        for spec in specs:
            if spec.startswith("node:"):
                continue  # the glue's Node-only branch (`await import('node:fs/promises')`) is never taken in a browser
            if not (spec.startswith("./") or spec.startswith("../")):
                raise BuildError(f"{rel}: bare specifier {spec!r} would not resolve in a browser")
            target = (js.parent / spec).resolve()
            try:
                target.relative_to(adir.resolve())
            except ValueError:
                raise BuildError(f"{rel}: {spec!r} escapes the artifact directory") from None
            if not target.is_file():
                raise BuildError(f"{rel}: {spec!r} -> {target.name} is not in the artifact")


def _write_artifact_root_gitattributes(adir: Path) -> None:
    """`__pythscribe__/.gitattributes` (a sibling of the per-function dirs, OUTSIDE the hashed
    tree) so a user who commits artifacts on Windows does not get CRLF-converted checkouts
    that fail every hash (R2/S9 -- the repo's own .gitattributes fix, shipped to users)."""
    ga = adir.parent / ".gitattributes"
    want = "# pythscribe artifacts are hashed byte-for-byte: never convert line endings\n* -text\n"
    if not ga.is_file() or ga.read_text(encoding="utf-8") != want:
        _write_lf(ga, want)


def _copy_runtime(src: Path, dst: Path, entry_specs: list[str]) -> list[Path]:
    """The runtime closure the glue/entry actually import. EMPTY is legitimate (M1.5): a pure
    scalar kernel's glue needs no runtime helper at all, so no `pyths-runtime/` directory is
    written and the manifest records `runtime_dir: null`. Refused only when the glue DID
    import from pyths-runtime and nothing resolved (a rewrite/closure bug)."""
    if dst.exists():
        shutil.rmtree(dst)
    copied: list[Path] = []
    for rel in _runtime_closure(src, entry_specs):
        text = (src / rel).read_text(encoding="utf-8")
        # no dangling `//# sourceMappingURL` (R1/N3) -- the sound, last-line-only strip (M0.4)
        text = strip_trailing_sourcemap_comment(text, rel.name).rstrip("\n") + "\n"
        out = dst / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        _write_lf(out, text)
        copied.append(out)
    return copied


def artifact_is_fresh(manifest: dict, optimizer: Optimizer) -> bool:
    """FRESHNESS (never integrity -- that is `verify()`): built by the pinned compiler AND under the
    SAME ambient optimizer identity (M3). A manifest without an `optimizer` field (pre-M3) or with a
    different id (none->X, X->none, X->Y) is stale -> rebuild. Shared by the explicit build and the
    JIT cache's `_valid_at` so the two freshness checks cannot drift."""
    if manifest.get("compiler", {}).get("version") != COMPILER_VERSION:
        return False
    # #534: the CORE-MATH blob the kernel was spliced with must be THIS compiler's (a mismatch is "not
    # fresh": rebuild, never adopt). The `crm_blob_key_off` fault is the control's mutant (key removed).
    if _crm_fault() != "crm_blob_key_off" and manifest.get("compiler", {}).get("crm_blob") != crm_blob_digest():
        return False
    opt = manifest.get("optimizer")
    return isinstance(opt, dict) and opt.get("id") == optimizer.id


def artifact_is_current(info: ArtifactInfo, optimizer: Optimizer) -> bool:
    """UP TO DATE for this toolchain: `artifact_is_fresh` (pin + optimizer id) AND M2.1 loadable AND (spine
    2.7a) the module carries an `exports` table -- every module this compiler emits does, so a table-less one
    of the same pin was built before 2.7a and is rebuilt, never kept (its `Array[...]` kernels could not bind:
    `frozen-bit-missing`); and (#634) the module carries exactly one binding inventory (`pyths.bindings`), which
    every module this compiler writes does, in this record format: one built before it is rebuilt, never bound and
    then refused.
    ONE predicate for the explicit build and the JIT cache's `_valid_at`."""
    from .. import _binding_proof as _bp
    from ..runtime import abi as _abi

    if not (artifact_is_fresh(info.manifest, optimizer) and loadability_problem(info) is None):
        return False
    try:
        data = info.wasm.read_bytes()
        found = _bp.custom_sections(data, _bp.SECTION)
        return "exports" in _abi.read_abi_section(data) and len(found) == 1 \
            and found[0][:len(_bp.FORMAT) + 1] == _bp.FORMAT + b"\n"
    except (_abi.AbiMismatchError, ValueError, OSError):
        return False


def build_kernel(
    source_file: Path,
    name: str,
    ksrc: str,
    *,
    pyths: Path | None = None,
    force: bool = False,
    quiet: bool = False,
    optimizer: Optimizer | None = None,
) -> ArtifactInfo:
    source_file = Path(source_file).resolve()
    adir = artifact_dir_for(source_file, name)
    src_sha = sha256_text(ksrc)
    optimizer = optimizer or resolve_wasm_opt()  # the ambient identity: freshness input + the pass's binary

    if not force and (adir / MANIFEST_NAME).is_file():
        try:
            info = verify(adir, function=name, expected_source_sha256=src_sha)
            # up to date == M3 freshness (pin + optimizer id + source sha) AND M2.1 LOADABLE by this
            # runtime (a pre-ABI artifact of the same pin -- no `pyths.abi` section -- is rebuilt, not kept)
            # AND tabled (spine 2.7a: a pre-2.7a table-less module of the same pin is rebuilt)
            if artifact_is_current(info, optimizer):
                if not quiet:
                    print(f"pythscribe build: `{name}` up to date -> {adir}")
                return info
        except (ArtifactError, OSError):
            pass  # rebuild below

    pyths = pyths or find_pyths()
    ver = pyths_version(pyths)
    if ver != COMPILER_VERSION:
        raise BuildError(f"pyths reports version {ver!r} but pythscribe is pinned to {COMPILER_VERSION!r}")
    runtime_src = find_runtime_dir(pyths)

    if adir.exists():
        shutil.rmtree(adir)
    adir.mkdir(parents=True)
    ps = adir / f"{name}.ps"
    _write_lf(ps, ksrc)
    entry = adir / f"{name}.js"
    glue = adir / f"{name}.glue.js"
    wasm = adir / f"{name}.wasm"

    # #534 (requirements §4.2, "one finalize order, both drivers"): compile WITHOUT the splice
    # (--emit-placeholders) -> this driver's optimizer -> `pyths splice` -> `pyths splice --check` -> the
    # ABI check on the final bytes -> hashing. The `crm_splice_before_opt` fault restores the r2 order
    # (the splice inside `pyths compile`, then the optimizer): the crm-finalize-order control.
    splice_first = _crm_fault() == "crm_splice_before_opt"
    cmd = [str(pyths), "compile", str(ps), "--target", "js+wasm", "-o", str(entry), "--no-dts", "--quiet"]
    if not splice_first:
        cmd.append("--emit-placeholders")
    # M3: the compiler's OWN wasm-opt pass is off by contract (PYTHS_WASM_OPT = an absolute path that
    # does not exist -> `resolve_program` refuses it, never falls back to PATH); the pass is Python-owned below.
    proc = run_text(cmd, capture_output=True, check=False, cwd=str(adir), env=compiler_pass_off_env(adir))
    if proc.returncode != 0:
        shutil.rmtree(adir, ignore_errors=True)
        raise BuildError(f"pyths compile failed for `{name}`:\n{proc.stderr.strip() or proc.stdout.strip()}")
    for p in (entry, glue, wasm):
        if not p.is_file():
            shutil.rmtree(adir, ignore_errors=True)
            raise BuildError(
                f"`{name}`: compiler did not emit {p.name}; the kernel was NOT compiled to WASM "
                "(a JS-only result is refused -- make the function WASM-eligible: scalar return, "
                "annotated params)"
            )
    glue_js = glue.read_text(encoding="utf-8")
    if "WebAssembly.instantiate" not in glue_js:
        shutil.rmtree(adir, ignore_errors=True)
        raise BuildError(f"`{name}`: glue has no WebAssembly loader; refusing a non-WASM artifact")
    # M2.1 (spec 13-09-26 §5.6): the module the pinned compiler just emitted must carry a `pyths.abi`
    # section THIS runtime accepts (major + both layout strings). The version pin above binds the
    # release identity; this binds the LAYOUT contract -- a compiler/runtime skew within the same
    # version is a build error, never an artifact the server path later refuses.
    from ..runtime import abi as _abi

    abi_problem = _abi.module_problem(wasm.read_bytes(), name=name)
    if abi_problem is not None:
        shutil.rmtree(adir, ignore_errors=True)
        raise BuildError(f"`{name}`: the compiler's WASM ABI does not match this pythscribe runtime: {abi_problem}")
    glue_js = _rewrite_runtime_imports(glue_js)
    entry_js = _rewrite_runtime_imports(entry.read_text(encoding="utf-8"))
    _write_lf(glue, glue_js)
    _write_lf(entry, entry_js)
    try:
        copied = _copy_runtime(runtime_src, adir / RUNTIME_DIRNAME, _relative_specifiers(glue_js) + _relative_specifiers(entry_js))
        _check_artifact_specifiers(adir, [entry, glue, *copied])
    except BuildError:
        shutil.rmtree(adir, ignore_errors=True)  # never leave a half-built directory behind (M1.5: it used to, on the closure path)
        raise
    _write_artifact_root_gitattributes(adir)

    # M3 ordering (rev-4 S2): the Python-owned optimizer pass runs AFTER compile + the glue/entry
    # rewrites and BEFORE the file-hashing block, so the (possibly optimized) .wasm bytes, the
    # `optimizer` field and the manifest self-hash are written by the same final manifest step --
    # never a post-manifest mutation. Degrades (applied: false + error), never raises.
    opt_record = optimize_artifact_wasm(wasm, adir, optimizer)

    # #534: the splice is the LAST transformation (after the optimizer), then the publish gate on the
    # final bytes; a failure of either is a BuildError (never a degrade: an unspliced module must not
    # publish). Nothing mutates the .wasm after `--check`.
    def _splice(args: list[str], what: str) -> None:
        r = run_text([str(pyths), "splice", *args], capture_output=True, check=False)
        if r.returncode != 0:
            shutil.rmtree(adir, ignore_errors=True)
            raise CrmPublishGateError(f"`{name}`: {what} failed:\n{r.stderr.strip() or r.stdout.strip()}")

    if not splice_first and _crm_fault() != "crm_no_splice":
        _splice([str(wasm)], "the CORE-MATH splice (`pyths splice`)")
    _splice(["--check", str(wasm)], "the CORE-MATH publish gate (`pyths splice --check`)")
    abi_problem = _abi.module_problem(wasm.read_bytes(), name=name)
    if abi_problem is not None:
        shutil.rmtree(adir, ignore_errors=True)
        raise BuildError(f"`{name}`: the final module's WASM ABI does not match this pythscribe runtime: {abi_problem}")

    files = {
        p.relative_to(adir).as_posix(): sha256_file(p)
        for p in sorted(adir.rglob("*"))
        if p.is_file() and p.name != MANIFEST_NAME
    }
    manifest = {
        "schema": MANIFEST_SCHEMA,
        "function": name,
        "source_file": source_file.name,
        "source_sha256": src_sha,
        "target": "js+wasm",
        "entry": entry.name,
        "glue": glue.name,
        "wasm": wasm.name,
        "runtime_dir": RUNTIME_DIRNAME if copied else None,
        "compiler": {"name": "pyths", "version": ver, "commit": COMPILER_COMMIT, "crm_blob": crm_blob_digest(pyths)},
        "optimizer": opt_record.as_manifest(),
        # spine 2.7a §1.11 / §14a (1): NO lane field (`frozen`, `numrepr`, ...) -- lane truth is the module's
        # `exports` row, inside the bytes `files` hashes (tests/pythscribe/test_manifest_key_allowlist.py)
        "files": files,
    }
    from ..runtime import status as _status

    if _status._fault() == "manifest_lane_writer":
        # spine 2.7a M-A paired control of tests/pythscribe/test_manifest_key_allowlist.py: plant a
        # lane-truth key the manifest must never carry (lane truth is the module's `exports` row)
        manifest["numrepr"] = None
    manifest["manifest_sha256"] = manifest_self_hash(manifest)
    _write_lf(adir / MANIFEST_NAME, json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    info = verify(adir, function=name, expected_source_sha256=src_sha)  # self-check the thing we wrote
    if not quiet:
        opt_note = f"optimized by {opt_record.id}" if opt_record.applied else f"unoptimized: {opt_record.error or 'no wasm-opt found (install binaryen on PATH or set PYTHS_WASM_OPT)'}"
        print(f"pythscribe build: `{name}` -> {adir} ({wasm.stat().st_size} B wasm, {len(files)} files; {opt_note})")
    return info


def build_module(path: str | os.PathLike, *, force: bool = False, quiet: bool = False) -> list[ArtifactInfo]:
    source_file = Path(path).resolve()
    if not source_file.is_file():
        raise BuildError(f"no such module file: {source_file}")
    module_source = source_file.read_text(encoding="utf-8")
    defs = find_wasm_defs(module_source, str(source_file))  # raises on duplicate/shadowed names
    if not defs:
        raise BuildError(f"{source_file}: no top-level @wasm functions found")
    optimizer = resolve_wasm_opt()  # ONE ambient identity per build invocation (one probe, not one per kernel)
    out: list[ArtifactInfo] = []
    for node in defs:
        sig = engine_signature(node)  # spine M4 D-M4-6: a K2 row kernel's AOT form builds ONLY its engine module
        if sig is not None:
            out.append(build_engine_artifact(source_file, node.name, kernel_source(module_source, node), sig,
                                             force=force, quiet=quiet))
            continue
        out.append(build_kernel(source_file, node.name, kernel_source(module_source, node), force=force, quiet=quiet, optimizer=optimizer))
    return out


def build_engine_artifact(source_file: Path, name: str, ksrc: str, signature: dict, *, pyths: Path | None = None,
                          force: bool = False, quiet: bool = False) -> ArtifactInfo:
    """Spine M4 D-M4-6: the ENGINE artifact of a `@wasm(signature={"row": {col: dtype}})` row kernel --
    `__pythscribe__/<fn>.engine/` holding the kernel source and `<fn>.engine.wasm`, the K2 engine module compiled for
    the signature's PLAIN lanes in the compiler's projection order (`pyths compile --engine-project`, the ONE N-4
    authority), with a manifest (`target: "engine"`) that hashes every file and `artifacts.verify` checks. The
    signature's columns must be exactly the fields the kernel reads. The engine never optimizes (M3: the engine
    compile runs with the compiler's own wasm-opt pass off, and no Python pass), so the record is `none`."""
    from .._static import ENGINE_SIGNATURE_DTYPES
    from ..runtime import abi as _abi

    source_file = Path(source_file).resolve()
    adir = engine_artifact_dir_for(source_file, name)
    src_sha = sha256_text(ksrc)
    if not force and (adir / MANIFEST_NAME).is_file():
        try:
            info = verify(adir, function=name, expected_source_sha256=src_sha, target="engine")
            if info.manifest.get("compiler", {}).get("version") == COMPILER_VERSION and loadability_problem(info) is None:
                if not quiet:
                    print(f"pythscribe build: `{name}` engine module up to date -> {adir}")
                return info
        except (ArtifactError, OSError):
            pass  # rebuild below
    pyths = pyths or find_pyths()
    ver = pyths_version(pyths)
    if ver != COMPILER_VERSION:
        raise BuildError(f"pyths reports version {ver!r} but pythscribe is pinned to {COMPILER_VERSION!r}")
    (row_param, cols), = signature.items()
    if adir.exists():
        shutil.rmtree(adir)
    adir.mkdir(parents=True)
    ps = adir / f"{name}.ps"
    _write_lf(ps, ksrc)
    env = compiler_pass_off_env(adir)
    proc = run_text([str(pyths), "compile", str(ps), "--target", "wasm", "--engine-project", name],
                    capture_output=True, errors="replace", check=False, cwd=str(adir), env=env)
    if proc.returncode != 0:
        shutil.rmtree(adir, ignore_errors=True)
        raise BuildError(f"`{name}`: the row projection was refused:\n{proc.stderr.strip() or proc.stdout.strip()}")
    from ..data.engine import _last_line, row_attribute_collision

    proj = json.loads(_last_line(proc.stdout))
    fields = list(proj["fields"])
    if not isinstance(proj.get("attrs"), list):
        shutil.rmtree(adir, ignore_errors=True)
        raise BuildError(f"`{name}`: the compiler's projection output has no attribute-read list: {proc.stdout!r}")
    collision = row_attribute_collision(name, proj["attrs"])  # the build host's pandas decides `row.<name>` here;
    if collision is not None:  # every run re-decides it against ITS pandas (`engine.project_kernel`)
        shutil.rmtree(adir, ignore_errors=True)
        raise BuildError(f"`{name}`: the row projection was refused: {collision} [row-attribute-collision]")
    if set(map(repr, fields)) != set(map(repr, cols)) or len(fields) != len(cols):
        shutil.rmtree(adir, ignore_errors=True)
        raise BuildError(f"`{name}`: @wasm(signature=...) names the columns {sorted(map(repr, cols))} but the kernel "
                         f"reads {sorted(map(repr, fields))} (the projection); they must be the same set")
    if proj["consts"]:
        shutil.rmtree(adir, ignore_errors=True)
        raise BuildError(f"`{name}`: the AOT row form has no constant lanes ({proj['consts']} constant parameter(s))")
    params = [_abi.row_field_spelling(k, ENGINE_SIGNATURE_DTYPES[cols[k]]) for k in fields]
    wasm = adir / f"{name}.engine.wasm"
    proc = run_text([str(pyths), "compile", str(ps), "--target", "wasm", "--engine", f"{name}@row:" + ";".join(params),
                     "-o", str(adir / f"{name}.engine.js"), "--quiet"],
                    capture_output=True, errors="replace", check=False, cwd=str(adir), env=env)
    if proc.returncode != 0 or not wasm.is_file():
        shutil.rmtree(adir, ignore_errors=True)
        raise BuildError(f"pyths compile --engine failed for `{name}`:\n{proc.stderr.strip() or proc.stdout.strip()}")
    problem = _abi.module_problem(wasm.read_bytes(), name=name)
    if problem is not None:
        shutil.rmtree(adir, ignore_errors=True)
        raise BuildError(f"`{name}`: the engine module's ABI does not match this pythscribe runtime: {problem}")
    files = {p.relative_to(adir).as_posix(): sha256_file(p)
             for p in sorted(adir.rglob("*")) if p.is_file() and p.name != MANIFEST_NAME}
    manifest = {
        "schema": MANIFEST_SCHEMA,
        "function": name,
        "source_file": source_file.name,
        "source_sha256": src_sha,
        "target": "engine",
        "wasm": wasm.name,
        "compiler": {"name": "pyths", "version": ver, "commit": COMPILER_COMMIT},
        "optimizer": {"id": "none", "applied": False},
        "files": files,
    }
    manifest["manifest_sha256"] = manifest_self_hash(manifest)
    _write_lf(adir / MANIFEST_NAME, json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    info = verify(adir, function=name, expected_source_sha256=src_sha, target="engine")
    if not quiet:
        print(f"pythscribe build: `{name}` engine module -> {adir} ({wasm.stat().st_size} B, row {params})")
    return info


def main(argv: list[str] | None = None, prog: str = "python -m pythscribe.build") -> int:
    import argparse

    ap = argparse.ArgumentParser(prog=prog, description=__doc__.split("\n\n")[0])
    ap.add_argument("modules", nargs="+", help="Python source files containing @wasm functions")
    ap.add_argument("--force", action="store_true", help="rebuild even if the artifact is up to date")
    ap.add_argument("--quiet", action="store_true")
    ns = ap.parse_args(argv)
    try:
        for m in ns.modules:
            build_module(m, force=ns.force, quiet=ns.quiet)
    except BuildError as e:
        print(f"pythscribe build: ERROR: {e}", file=sys.stderr)
        return 2
    return 0
