"""The user-facing message scan: no internal identifier in a string a user can see.

A user sees the text the compiler prints (diagnostics, refusal reasons, the CLI), the text the JS runtime and the
WASM glue throw, and the exception, warning and log text of the pip package. Every such text is a string literal in
the shipped sources below, so the scan lexes each source and reads EVERY string literal in shipped code (tests,
test-only modules, Python docstrings and comments excluded; a JS comment written inside a code template literal is
code, not a message, and is excluded too). A literal holding an internal identifier is a finding:

- a requirement / validation / decision code of the design documents (`R-A4-10`, `V-A4-8`, `G-A1`, `OQ-E3`, `D-11`,
  `N-4`, `TO-B6`, `D.29`) or a path into the internal record folders (`plans/...`);
- a milestone or plan-arm code (`MU3`, `A4-O`, `M6`, `E3`, `C9`) or a plan / spec / requirements section (`§6.2`,
  `plan O.5`, `A.11 C10`);
- a review-round citation (`r2-B3`, `Codex r3`) or a root-cause record (`RCA`);
- an issue-tracker number (`#609`, `pythscribe #513`, `609c`): the tracker is not public;
- a decision / review / spec-item shorthand (`D6`, `S4`, `B5c`, `V2.4`), a lettered milestone (`B-Mb1b`, `A-M3b`) or
  plan vocabulary (`spine`, `Step 9`);
- each shape by CLASS, any letter: a dotted section id (`B.15`, `C.9b`), an undotted code (`X7`, `OD5`), a plan arm
  (`A4-O`, `B12-QZ`), a bare round tag (`r3`), an issue number in words (`issue 609`). Data values of the same shape
  are excluded by shape (`F64`, `INT32`, `UTF8`, `K1`, `O2`, a `{r1}` placeholder), never per literal.

Besides the literals, the scan reads the text clap renders as `--help`: the `///` doc comments of every
`#[derive(Parser | Subcommand | Args | ValueEnum)]` item (its fields and variants, hidden ones included), and, given a
built binary, the RENDERED `--help` of the root command and of every subcommand at every depth (`rendered_help`).

The refusal KEYS stay as they are (`[A.4 str-form-not-admitted]`, `boundary:object-model-dunder`, a message's
leading `[tag]` such as `[#493b index lane]`, `dtype-not-admitted`): a key is matched by code and tests, and is stripped before the scan reads the prose. The ABI's kernel kinds `K1` /
`K2` are data values of the module format, not identifiers of the design documents.

    pytest tests/pythscribe/test_user_messages_internal_ids.py     # the gate and its controls
    python3.14 -c "import sys; sys.path.insert(0, 'tests/pythscribe'); import _user_message_scan as S; S.main([''])"
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

# The shipped sources that hold user-facing text (globs relative to the root).
RUST = ["crates/*/src/**/*.rs"]
PYTHON = ["pythscribe/**/*.py"]
JS = ["runtime/src/**/*.js", "runtime/src/**/*.mjs", "crates/*/src/**/*.js", "pythscribe/ffi/**/*.mjs",
      "pythscribe/ffi/**/*.js", "pythscribe/streamlit/**/*.mjs", "pythscribe/gradio/*.js",
      "pythscribe/gradio/wasm_function/frontend/*.mjs",
      "pythscribe/gradio/wasm_function/backend/gradio_wasmfunction/templates/component/list_buffer-*.js"]

# Test-only Rust modules (their own file, `#[cfg(test)] mod x;`) and test files.
_RS_TEST_FILE = re.compile(r"(_controls(_[a-z0-9]+)?|_tests?|^tests?)\.rs$")
_JS_TEST_FILE = re.compile(r"(\.test\.(m?js|cjs)|_test\.m?js)$")

# Data values that share the undotted-code shape (excluded by shape, never per literal): a dtype / encoding / format
# name (`F64`, `I32`, `U8`, `INT32`, `UINT8`, `UTF8`, `ELF32`, `LEB128`), the ABI's kernel kinds (`K1`, `K2`), an
# optimizer level (`O2`, `O3`).
_DATA_SHAPES = r"(?!K[12]\b|O[0-4]\b|(?:[FIU]|INT|UINT|UTF|ELF|LEB)\d+\b)"

# The internal identifiers (see the module docstring).
INTERNAL = re.compile(
    r"\b(?:R-[A-Z0-9]+-\d+[a-z]?|V-[A-Z0-9]+-\d+|(?!UTF-|ISO-|SHA-|IEEE-|CP-|CWE-|FSL-|A-Z\d)[A-Z]{1,3}-[A-Z]?\d+[a-z]?"
    r"|[A-Z]\d+-[A-Z]{1,2}|MU\d|M\d+(?:\.\d+)?|E\d{1,2}|C\d{1,2}|OD\d|RCA|r\d+-[A-Z]\d+"
    r"|(?i:codex|opus|fable|sonnet|claude) r\d+)\b|\b(?:plans|reviews|kg_consult)/"
    r"|\bplan\s+(?:[A-Z0-9]+[-.]?)+|\b(?:requirements|spec)\s*§|§\s*\d|(?<![\w/&])#\d{2,4}(?!\d)(?![0-9a-fA-F]{2})"
    # relprep0210c: each SHAPE by class, any letter (each a paired control in the test):
    r"|\b[A-Z]{1,2}\.\d+[a-z]?(?:\.\d+)*(?:\s+C\d+)?\b"            # a dotted section id: B.15, D.29, A.11 C10, C.9b
    r"|(?<![-\w])" + _DATA_SHAPES + r"[A-Z]{1,3}\d{1,2}[a-z]?\b(?!\.\d)"  # an undotted code: D6, S4, B5c, MU3, X7
    r"|(?<![{\w$])r\d+\b(?!\})"                                       # a bare round tag: r3 (not a `{r1}` placeholder)
    r"|(?i:\b(?:issue|tracker)\s+#?\d{2,4}\b)"                        # an issue number in words: issue 609
    r"|\bV\d+(?:\.\d+)+\b"                                          # a validation item: V2.4
    r"|(?<![\[\w-])[A-Z]-[A-Z][a-z]{0,2}\d+[a-z]?\d*[a-z]?(?![-\w])"  # a lettered milestone: B-Mb1b, A-M3b
    r"|(?<![{\w#\\-])[1-9]\d{2}[a-z](?![\w}])"                       # an issue number with a sub-letter: 609c, 493a
    r"|\b[Ss]pine\b|\bStep \d+\b"                                     # plan vocabulary: the spine, a plan step
)
# Refusal keys: matched by code, kept verbatim, removed before the prose is read.
KEYS = re.compile(r"\[A\.4 [a-z0-9-]+\]|\[A\.4 R-A4-\d+\]|boundary:[a-z0-9-]+"
                  r"|(?:^|(?<=[\"']))\s*\[[^\]\n]{1,48}\]")  # (a message's leading `[tag]`, also inside emitted glue)
# A JS comment inside a code template literal (emitted code), and a base64 / hex blob (embedded modules).
_JS_COMMENT_IN_LITERAL = re.compile(r"(?:^|(?<=\s))//[^\n]*|/\*.*?\*/", re.S)
_BLOB = re.compile(r"^[A-Za-z0-9+/=]{200,}$")


def rust_strings(src: str):
    """(line, text) of every string literal of a Rust source, outside comments and outside each `#[cfg(test)] mod x {
    ... }` block at column 0 (the module's test half). Line continuations (`\\` + newline + indentation) are joined
    as rustc does."""
    test_blocks = []
    for m in re.finditer(r"^#\[cfg\(test\)\]\s*\n(?:#\[[^\n]*\]\s*\n)*(?:pub(?:\([a-z]+\))?\s+)?mod\s+\w+\s*\{", src, re.M):
        depth, j = 1, m.end()
        while j < len(src) and depth:
            depth += {"{": 1, "}": -1}.get(src[j], 0); j += 1
        test_blocks.append((m.start(), j))
    n = len(src)
    i, line = 0, 1
    raw = re.compile(r'b?r(#*)"')
    char = re.compile(r"'(\\(x..|u\{[0-9a-fA-F]+\}|.)|[^\\'])'")
    while i < n:
        c = src[i]
        if test_blocks and i == test_blocks[0][0]:
            j = test_blocks.pop(0)[1]; line += src.count("\n", i, j); i = j; continue
        if c == "\n":
            line += 1; i += 1; continue
        if src.startswith("//", i):
            j = src.find("\n", i); i = n if j < 0 else j; continue
        if src.startswith("/*", i):
            depth, i = 1, i + 2
            while i < n and depth:
                if src.startswith("/*", i): depth += 1; i += 2
                elif src.startswith("*/", i): depth -= 1; i += 2
                else:
                    line += src[i] == "\n"; i += 1
            continue
        ident_before = i > 0 and (src[i - 1].isalnum() or src[i - 1] == "_")
        m = raw.match(src, i)
        if m and not ident_before:
            end = '"' + m.group(1)
            j = src.find(end, m.end())
            body = src[m.end():j]
            yield line, body
            line += body.count("\n"); i = j + len(end); continue
        if c == '"' or (src.startswith('b"', i) and not ident_before):
            start, i, buf = line, i + (1 if c == '"' else 2), []
            while i < n and src[i] != '"':
                if src[i] == "\\":
                    if src[i + 1] == "\n":
                        i += 2; line += 1
                        while i < n and src[i] in " \t\r\n":
                            line += src[i] == "\n"; i += 1
                        continue
                    buf.append(src[i:i + 2]); i += 2; continue
                line += src[i] == "\n"
                buf.append(src[i]); i += 1
            i += 1
            yield start, "".join(buf)
            continue
        if c == "'":
            m2 = char.match(src, i)
            if m2:
                i = m2.end(); continue
        i += 1


def js_strings(src: str):
    """(line, text) of every '...', "..." and template literal (its static parts) of a JS source, outside comments
    and regular-expression literals."""
    i, n, line, prev = 0, len(src), 1, ""
    regex = re.compile(r"/(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\n\[])+/[a-z]*")
    while i < n:
        c = src[i]
        if c == "\n":
            line += 1; i += 1; continue
        if src.startswith("//", i):
            j = src.find("\n", i); i = n if j < 0 else j; continue
        if src.startswith("/*", i):
            j = src.find("*/", i + 2); j = n if j < 0 else j
            line += src.count("\n", i, j); i = j + 2; continue
        if c in "'\"`":
            q, start, i, buf = c, line, i + 1, []
            while i < n and src[i] != q:
                if src[i] == "\\":
                    line += src[i + 1:i + 2] == "\n"; buf.append(src[i:i + 2]); i += 2; continue
                if q == "`" and src.startswith("${", i):
                    depth, i = 1, i + 2
                    while i < n and depth:
                        depth += {"{": 1, "}": -1}.get(src[i], 0); line += src[i] == "\n"; i += 1
                    buf.append(" "); continue
                line += src[i] == "\n"; buf.append(src[i]); i += 1
            i += 1; prev = q
            yield start, "".join(buf)
            continue
        if c == "/" and prev in tuple("(,=:[!&|?{};") + ("",) and i > 0:
            m = regex.match(src, i)
            if m:
                i = m.end(); prev = "x"; continue
        if not c.isspace():
            prev = c
        i += 1


def python_strings(src: str):
    """(line, text) of every str constant of a Python module except docstrings (f-string parts included)."""
    tree = ast.parse(src)
    docs = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            docs.add(id(node.value))  # a docstring or a bare string statement: not a message
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
            yield node.lineno, node.value


_CLAP_DERIVE = re.compile(r"^\s*#\[derive\([^)]*\b(?:Parser|Subcommand|Args|ValueEnum)\b[^)]*\)\]", re.M)


def clap_docs(src: str):
    """(line, text) of every doc comment clap renders as help: the `///` lines attached to a derive item (above it)
    and inside its body (its fields / variants), each run of consecutive lines one text."""
    lines = src.split("\n")
    spans = []
    for m in _CLAP_DERIVE.finditer(src):
        first = src.count("\n", 0, m.start())
        top = first
        while top > 0 and lines[top - 1].lstrip().startswith(("///", "#[")):
            top -= 1
        j = src.find("{", m.end())
        semi = src.find(";", m.end())
        if j < 0 or (0 <= semi < j):
            end = src.count("\n", 0, semi if semi >= 0 else len(src))
        else:
            depth, k = 1, j + 1
            while k < len(src) and depth:
                depth += {"{": 1, "}": -1}.get(src[k], 0); k += 1
            end = src.count("\n", 0, k)
        spans.append((top, end))
    seen = set()
    for top, end in spans:
        i = top
        while i <= end and i < len(lines):
            if lines[i].lstrip().startswith("///") and i not in seen:
                start, buf = i, []
                while i <= end and lines[i].lstrip().startswith("///"):
                    seen.add(i); buf.append(lines[i].lstrip()[3:].strip()); i += 1
                yield start + 1, " ".join(buf)
                continue
            i += 1


def _hidden_commands(root: Path) -> list[tuple[str, str | None]]:
    """(name, cargo feature or None) of the `hide = true` subcommands of the CLI's derive enums (clap does not list
    them under `Commands:`); a variant behind `#[cfg(feature = "x")]` exists only in a build with that feature."""
    out = []
    for p in sorted((root / "crates" / "pyths_cli" / "src").glob("**/*.rs")):
        src = p.read_text(encoding="utf-8")
        for m in re.finditer(r"((?:[ \t]*#\[[^\n]*\]\s*\n)*?)[ \t]*#\[command\(([^)]*\bhide\s*=\s*true[^)]*)\)\]\s*\n"
                             r"(?:[ \t]*#\[[^\n]*\]\s*\n)*\s*([A-Z]\w*)", src):
            name = re.search(r'name\s*=\s*"([^"]+)"', m.group(2))
            feat = re.search(r'#\[cfg\(feature\s*=\s*"([^"]+)"\)\]', m.group(1) + m.group(0))
            out.append((name.group(1) if name else re.sub(r"(?<!^)(?=[A-Z])", "-", m.group(3)).lower(),
                        feat.group(1) if feat else None))
    return out


NOT_IN_BUILD: list[tuple[str, str]] = []  # (command, feature) the last `rendered_help` could not render, with why


def rendered_help(pyths: list[str], root: Path = REPO) -> list[tuple[str, str]]:
    """(command path, rendered text) of `--help` for the root command and every subcommand at every depth: the
    listed ones (each rendered `Commands:` section) and the hidden ones (`_hidden_commands`). A subcommand whose
    help does not render is an error, never skipped -- except a hidden one behind a cargo feature this build lacks,
    recorded in NOT_IN_BUILD (its doc comment is still read by `clap_docs`)."""
    import subprocess
    NOT_IN_BUILD.clear()
    hidden = _hidden_commands(root)
    feature = {n: f for n, f in hidden}
    out, todo, done = [], [[]] + [[n] for n, _ in hidden], set()
    while todo:
        path = todo.pop(0)
        if tuple(path) in done:
            continue
        done.add(tuple(path))
        r = subprocess.run([*pyths, *path, "--help"], capture_output=True, text=True, encoding="utf-8")
        if r.returncode != 0:
            if len(path) == 1 and feature.get(path[0]) and "unrecognized subcommand" in r.stderr:
                NOT_IN_BUILD.append((path[0], feature[path[0]]))
                continue
            raise RuntimeError(f"`pyths {' '.join(path)} --help` exited {r.returncode}: {r.stderr.strip()[:200]}")
        out.append((" ".join(["pyths", *path]), r.stdout))
        sect = re.search(r"^Commands:\n((?:  .*\n?)+)", r.stdout, re.M)
        for line in (sect.group(1).splitlines() if sect else []):
            name = line.split()[0]
            if name != "help":
                todo.append([*path, name])
    return out


def scan_help(pyths: list[str], root: Path = REPO) -> list[tuple[str, int, list[str], str]]:
    """The findings of the rendered help, one per (command, line)."""
    found = []
    for cmd, text in rendered_help(pyths, root):
        for n, line in enumerate(text.splitlines(), 1):
            ids = sorted({m.group(0).strip() for m in INTERNAL.finditer(line)})
            if ids:
                found.append((f"`{cmd} --help`", n, ids, line))
    return found


def internal_ids(text: str) -> list[str]:
    """The internal identifiers in one literal's prose (keys, embedded-code comments and blobs removed)."""
    if _BLOB.match(text):
        return []
    prose = _JS_COMMENT_IN_LITERAL.sub(" ", KEYS.sub(" ", text))
    return sorted({m.group(0).strip() for m in INTERNAL.finditer(prose)})


# Reasoned exemptions: (file, a substring of the literal -- or `=<text>` the whole literal, or `~<regex>` a
# whole-literal match --, the reason). Each must still match a literal (a stale entry is
# a failure of the check), so the list cannot outlive the text it exempts.
ALLOW = [
    ("crates/pyths_codegen_wasm/src/bridge.rs", "(A.4: return-only)",
     "the defensive OptStr-argument arm (unreachable from source: the type is refused as an argument first) is "
     "byte-bound to verification/PythExpandVerify.lean and verification/marshalling-table.txt; it changes with a "
     "Lean rebuild"),
    ("crates/pyths_codegen_wasm/src/bridge.rs", "(array returns are #377/M6)",
     "the defensive Array/f32-return arm (unreachable from source: an array return is refused at admission) is "
     "byte-bound to verification/PythExpandVerify.lean and verification/marshalling-table.txt"),
    ("crates/pyths_codegen_wasm/src/numrepr_table.rs", "scalar numeric-repr table (GENERATED by",
     "the header of a developer table (`pyths numrepr-table`), byte-compared with verification/numrepr-table.txt; "
     "not a message"),
    ("crates/pyths_codegen_wasm/src/numrepr_table.rs", r"~^(?:[A-Z]{1,2}\d+|[A-Z]\.\d+[a-z]?)$",
     "the cell-section column of the developer numeric-repr table (`pyths numrepr-table`, `--emit-numrepr-trace`): "
     "a whole-literal data value (`A3`, `C.15`, `B.3`) the table's readers (verification/numrepr-table.txt, the "
     "trace tests) match, not prose"),
    ("crates/pyths_codegen_wasm/src/numrepr.rs", r"~^C\.\d+:[a-z-]+$",
     "the stable cell ids of the division cells (`C.4:int-truediv`): whole-literal trace / loud-row keys of the "
     "developer numeric-repr table, byte-compared with verification/numrepr-table.txt, not prose"),
    ("crates/pyths_hir/src/wasm_analysis.rs", "CPython builds its MRO by C3",
     "C3 is CPython's own name of its MRO algorithm (`mro_implementation`), not an identifier of this repository"),
    ("crates/pyths_codegen_wasm/src/numrepr_table.rs", "NC35",
     "the table-override mutant of the test-faults build (`nc35_override` is `false` in the ship build, so these "
     "texts are unreachable from the shipped compiler); its cell-section value is a data key"),
    # sweep18b A56: CPython's own attribute name `random.LOG4` (Lib/random.py) inside the GENERATED LINC name table
    # (`scripts/gen_linc.py`: CPython's `dir(random)` per axis), a data value, not prose; the whole-literal form in the
    # Rust table and the whitespace-separated name list in the JS table
    ("crates/pyths_codegen_js/src/linc_table.rs", "=LOG4",
     "CPython's attribute name random.LOG4 in the generated LINC inclusion table (gen_linc.py, CPython's dir(random)): "
     "a data value the refusal lookup matches, not prose"),
    ("runtime/src/linc_table.js", r"~^(?:[A-Za-z_][A-Za-z0-9_]* )*LOG4(?: [A-Za-z_][A-Za-z0-9_]*)*$",
     "CPython's attribute name random.LOG4 in a whitespace-separated name list of the generated LINC inclusion table "
     "(gen_linc.py, CPython's dir(random)): a data value, not prose"),
    ("crates/pyths_codegen_wasm/src/emit.rs", "A1={:?} BASE={:?}",
     "the developer agreement census of `numrepr_report` (two record formats): read only by the numeric-repr "
     "agreement tests, never printed by the CLI or the pip package"),
]


def _allowed(rel: str, text: str) -> tuple | None:
    def hit(pat: str) -> bool:
        if pat.startswith("="):
            return pat[1:] == text
        if pat.startswith("~"):
            return re.fullmatch(pat[1:], text) is not None
        return pat in text
    return next((a for a in ALLOW if a[0] == rel and hit(a[1])), None)


def _files(root: Path, globs: list[str]):
    seen = set()
    for g in globs:
        for p in sorted(root.glob(g)):
            if p.is_file() and p not in seen and "node_modules" not in p.parts:
                seen.add(p)
                yield p


def sources(root: Path):
    """(path, lexer) of every shipped source the scan reads."""
    for p in _files(root, RUST):
        if "tests" in p.relative_to(root).parts or _RS_TEST_FILE.search(p.name):
            continue
        yield p, rust_strings
        if _CLAP_DERIVE.search(p.read_text(encoding="utf-8")):
            yield p, clap_docs
    for p in _files(root, PYTHON):
        rel = p.relative_to(root).parts
        if "tests" in rel or p.name.startswith("test_") or p.name == "conftest.py":
            continue
        yield p, python_strings
    for p in _files(root, JS):
        if _JS_TEST_FILE.search(p.name):
            continue
        yield p, js_strings


def scan(root: Path = REPO, used: set | None = None) -> list[tuple[str, int, list[str], str]]:
    """Every (file, line, identifiers, literal) finding under `root` that no ALLOW entry exempts (the entries that
    did exempt one are added to `used`)."""
    out = []
    for path, lex in sources(root):
        rel = path.relative_to(root).as_posix()
        for line, text in lex(path.read_text(encoding="utf-8")):
            ids = internal_ids(text)
            if not ids:
                continue
            a = _allowed(rel, text)
            if a is not None:
                if used is not None:
                    used.add(a)
                continue
            out.append((rel, line, ids, text))
    return out


def main(argv: list[str]) -> int:
    """`main(["", [root], ["--pyths", <binary>]])`: the literal + doc-comment scan of `root`, and with `--pyths` the
    rendered help of that binary (`USER-HELP-INTERNAL-IDS`); exit 1 on any finding or stale exemption."""
    args = list(argv[1:])
    pyths = None
    if "--pyths" in args:
        i = args.index("--pyths"); pyths = args[i + 1]; del args[i:i + 2]
    root = Path(args[0]).resolve() if args else REPO
    used: set = set()
    found = scan(root, used)
    for f, line, ids, text in found:
        print(f"{f}:{line}: {', '.join(ids)} :: {' '.join(text.split())[:200]}")
    stale = [a for a in ALLOW if a not in used] if root == REPO else []
    for a in stale:
        print(f"STALE ALLOW entry (matches no literal): {a[0]}: {a[1]!r}")
    n_files = len({p for p, _ in sources(root)})
    print(f"USER-MESSAGE-INTERNAL-IDS {len(found)} (in {n_files} shipped sources; {len(used)} allowed with a reason, "
          f"{len(stale)} stale)")
    help_found: list = []
    if pyths:
        pages = rendered_help([pyths], root)
        help_found = scan_help([pyths], root)
        for f, line, ids, text in help_found:
            print(f"{f}:{line}: {', '.join(ids)} :: {' '.join(text.split())[:200]}")
        print(f"USER-HELP-INTERNAL-IDS {len(help_found)} (in the rendered --help of {len(pages)} commands: "
              f"{', '.join(c for c, _ in pages)}; not in this build: "
              f"{', '.join(f'{c} (feature {f})' for c, f in NOT_IN_BUILD) or 'none'})")
    return 1 if found or stale or help_found else 0
