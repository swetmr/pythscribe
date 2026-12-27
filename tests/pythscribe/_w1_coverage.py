"""W1 r7 (orchestrator option (b), cloud_rules "Edge sweep" step 6): MEASURED branch coverage of the changed JS
marshalling functions, from the GENERATED sweep rows alone.

    python3.14 -c "import sys; sys.path.insert(0, 'tests/pythscribe'); import _w1_coverage as c; raise SystemExit(c.main())" \
        --tree <repo> --pyths <bin> [--legs shim-node,glue-twin,glue-edge] [--shim <mjs>] [--base <git rev>] [--md <out.md>]

(a helper module with no __main__ guard: its runner is tests/pythscribe/test_w1_coverage.py)

How: the sweep's JS legs run their node driver as a child process; with `NODE_V8_COVERAGE=<dir>` set, node writes V8's
BLOCK coverage of every script it ran (`result[].functions[].ranges`: nested `{startOffset, endOffset, count}`, the
innermost range that holds an offset gives its count). The runs are merged per offset (counts summed over processes).
A BRANCH is a V8 block range: an `if` / `else` arm, a `return` and the code after it, a loop body, the right operand of
`||` / `&&`, a `?:` arm. A function is 100 % covered when no source offset inside it (code, not whitespace or a
comment) has a merged count of 0. Nothing is installed (Node's built-in coverage).

Scope (r8, Codex r7 B2: WHOLE functions, never filtered to the changed lines): the targets are DERIVED from
`git diff <base>` (`derived_targets`): every function of the shim (`pythscribe/ffi/list_buffer.mjs`) whose span holds a
changed line; every function of `crates/pyths_codegen_wasm/src/settle_call.js` (THE settle text every host embeds)
whose span holds a changed line; and every glue function that holds a line a changed `bridge.rs` emitter writes (the
emitted `push_str` text located in the compiled glue). Each is gated on EVERY branch. A settle_call.js function is one
text in every host (`scripts/sync_settle_call.py --check`; asserted here per function): its coverage is the UNION over
the copies the sweep runs (the shim and the two glues), each copy's text checked identical first. A target that is not
found in the source is an error, never a silent pass.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import _w1_sweep as S  # noqa: E402

SETTLE_REL = "crates/pyths_codegen_wasm/src/settle_call.js"
# W1 r10: THE float-box registry helper, like settle_call.js ONE text in every host (both runtime copies, the three
# shims, every f64 glue; `test_w1_box_registry.py` pins the identity): its functions are SHARED targets, measured as the
# union over the copies the sweep runs (the shim and the two glues). Which copy defines the slot and which copy's
# `__pyHas` the consumers call depends on the load order (`_w1_sweep.registry_rows`), never on the copy.
REGISTRY_REL = "crates/pyths_codegen_wasm/src/float_box_registry.js"
BRIDGE_REL = "crates/pyths_codegen_wasm/src/bridge.rs"
_FN_DECL = re.compile(r"(?:^|\n)(?:export )?(?:async )?function (\w+)\(|\n\s*const (\w+) = \(|(?:^|\n)(?:export )?class (\w+)[ {]")


# W1 r9 (Codex r8 B3): there is NO exemption mechanism. r8's per-range `RATCHET` allowlist let the glue's
# `__array_to_wasm` PASS at 92.87 % (the M-VAC mechanism plans/RCA_W1.md section 7 option (c) had rejected). An
# unreachable arm is DELETED (the dead ndim arm is gone from bridge.rs), and a reachable one is reached by a generated
# row. `verdict()` reads nothing but the measurement.


def declared(src: str) -> list[str]:
    return sorted({a or b or c for a, b, c in _FN_DECL.findall(src)})


def enclosing(src: str, line_nos: set[int]) -> list[str]:
    """The functions of `src` whose span holds one of the 1-based lines (nested functions too: each is a function)."""
    out = []
    for name in declared(src):
        try:
            a, b = function_span(src, name)
        except RuntimeError:
            continue  # declared twice (a shadowed helper): never a W1 target
        la, lb = src.count("\n", 0, a) + 1, src.count("\n", 0, b) + 1
        if any(la <= ln <= lb for ln in line_nos):
            out.append(name)
    return out


def emitted_changes(tree: Path, base: str) -> list[str]:
    """The JS text the changed lines of bridge.rs emit (`out.push_str("...")` string literals, unescaped, stripped)."""
    bridge = (tree / BRIDGE_REL).read_text(encoding="utf-8")
    if base == W1_BASE:  # sweep18b A56: W1's surviving bridge.rs lines, as `+` lines
        blines = bridge.split("\n")
        diff_lines = ["+" + blines[n - 1] for n in sorted(recorded_lines(tree, BRIDGE_REL))]
    else:
        r = subprocess.run(["git", "-C", str(tree), "diff", "-U0", base, "--", BRIDGE_REL], capture_output=True, text=True,
                           check=True)
        diff_lines = r.stdout.splitlines()
    out = []
    for ln in diff_lines:
        if ln.startswith("+") and not ln.startswith("+++"):
            for lit in re.findall(r'push_str\("((?:[^"\\]|\\.)*)"\)', ln):
                out.append(rust_unescape(lit).strip())
            # W1 r10: `push_str(CONST)` of an `include_str!` constant emits that FILE: each of its code lines is emitted
            # text (the float-box registry block), located in the glue like a literal
            for const in re.findall(r"push_str\(([A-Z][A-Z0-9_]*)\)", ln):
                m = re.search(rf'const {const}: &str = include_str!\("([^"]+)"\);', bridge)
                # W1 r11: or a string-literal constant (`FLOAT_BOX_CLASS_JS`, the glue's box class and its registration)
                lm = re.search(rf'const {const}: &str = "((?:[^"\\]|\\.)*)";', bridge)
                if m:
                    body = (tree / BRIDGE_REL).parent.joinpath(m.group(1)).read_text(encoding="utf-8")
                elif lm:
                    body = rust_unescape(lm.group(1))
                else:
                    raise RuntimeError(f"W1 coverage: bridge.rs pushes {const}, which is no include_str! or literal constant")
                # r11: a multi-line constant's lines are located INSIDE its own text in the glue (its first line onward),
                # never at the first occurrence anywhere (`return false;` is in other glue functions too)
                code = [x.strip() for x in body.splitlines() if x.strip() and not x.strip().startswith("//")]
                out += [(x, body.splitlines()[0].strip()) for x in code]
    return [x for x in out if x and (x[0] if isinstance(x, tuple) else x)]


_RUST_ESC = re.compile(r"\\(u\{([0-9a-fA-F]{1,6})\}|[nrt0\\'\"])")


def rust_unescape(lit: str) -> str:
    """A Rust string literal's text (r9: the emitter writes `\\u{2014}`, which Python's `unicode_escape` cannot read)."""
    simple = {"n": "\n", "r": "\r", "t": "\t", "0": "\0", "\\": "\\", "'": "'", '"': '"'}
    return _RUST_ESC.sub(lambda m: chr(int(m.group(2), 16)) if m.group(2) else simple[m.group(1)], lit)


def derived_targets(tree: Path, base: str, glue_src: str) -> list[tuple[str, str]]:
    """(kind, name): "shim" (the ffi shim's own function), "shared" (a settle_call.js function, in every host), "glue"
    (a glue function a changed emitter writes). Derived from `git diff <base>`, never listed by hand."""
    shim = (tree / SHIM_REL).read_text(encoding="utf-8")
    settle = (tree / SETTLE_REL).read_text(encoding="utf-8")
    shared = enclosing(settle, changed_lines(tree, SETTLE_REL, base))
    registry = (tree / REGISTRY_REL).read_text(encoding="utf-8")
    shared += [n for n in enclosing(registry, changed_lines(tree, REGISTRY_REL, base)) if n not in shared]
    out = [("shared", n) for n in shared]
    shim_changed = changed_lines(tree, SHIM_REL, base)
    out += [("shim", n) for n in enclosing(shim, shim_changed) if n not in shared]
    # W1 r10: a changed line at the module TOP LEVEL (in no function: `const __pyFloatBoxHas = ...`) is gated too, as
    # the line itself (`report(..., mode="lines")`): r9 and before skipped such lines silently
    lines = shim.split("\n")
    for ln in sorted(shim_changed):
        text = lines[ln - 1].strip() if 0 < ln <= len(lines) else ""
        if text and not text.startswith(("//", "/*", "*")) and not enclosing(shim, {ln}) and not re.fullmatch(r"[\s{}();,]*", text) \
                and shim.count(text) == 1 and ("shim-lines", text) not in out:
            out.append(("shim-lines", text))
    for text in emitted_changes(tree, base):
        anchor = None
        if isinstance(text, tuple):  # r11: (line, the first line of the constant it belongs to)
            text, anchor = text
        if re.fullmatch(r"[\s{}();]*(else)?[\s{}();]*", text):
            # r9: a bare brace line (`} else {`, the deleted ndim arm's seam) locates nothing (it occurs in many glue
            # functions); the changed lines around it (the same hunk) locate its function
            continue
        start = glue_src.find(anchor) if anchor else 0
        at = glue_src.find(text, max(start, 0))
        if at < 0:
            raise RuntimeError(f"W1 coverage: the changed bridge.rs text {text!r} is not in the compiled glue")
        names = enclosing(glue_src, {glue_src.count("\n", 0, at) + 1})
        if not names:
            # W1 r10: emitted module top-level code (the registry's `const __pyFloatBoxHas = ...`): gated as the line
            out += [("glue-lines", text)] if ("glue-lines", text) not in out else []
            continue
        out += [("glue", n) for n in names if ("glue", n) not in out and n not in shared]
    if not out:
        raise RuntimeError("W1 coverage: no changed function derived (an empty target set is a vacuous gate)")
    return out


SHIM_REL = "pythscribe/ffi/list_buffer.mjs"


# ------------------------------------------------------------------------------------------------ the source scan
def _skip_str(src: str, i: int) -> int:
    q = src[i]
    i += 1
    while i < len(src):
        c = src[i]
        if c == "\\":
            i += 2
            continue
        if c == q:
            return i + 1
        if q == "`" and src.startswith("${", i):
            i = _match(src, i + 1) + 1
            continue
        i += 1
    raise ValueError("unterminated string")


def _match(src: str, i: int) -> int:
    """The offset of the brace that closes the one at `i` (strings, template literals and comments skipped; the
    target functions hold no regex literal with a brace, checked by the caller's span sanity check)."""
    assert src[i] == "{"
    depth = 0
    while i < len(src):
        c = src[i]
        if c in "\"'`":
            i = _skip_str(src, i)
            continue
        if src.startswith("//", i):
            i = src.index("\n", i)
            continue
        if src.startswith("/*", i):
            i = src.index("*/", i) + 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise ValueError("unbalanced braces")


_DECL = {
    "function": r"(?:^|\n)(?:export )?function {name}\(",
    "arrow": r"(?:^|\n)\s*const {name} = \(",
    # W1 r10: a CLASS declaration is a target too (the glue's box class `__PyFloatW`, emitted by a changed line): its
    # span is its whole body (every method in it is gated)
    "class": r"(?:^|\n)(?:export )?class {name}[ {{]",
}


def function_span(src: str, name: str) -> tuple[int, int]:
    """[start, end) of the ONE declaration of `name` (a function declaration, or a `const name = (...) =>` arrow)."""
    hits = [m for kind in _DECL.values() for m in re.finditer(kind.format(name=re.escape(name)), src)]
    if len(hits) != 1:
        raise RuntimeError(f"W1 coverage: {len(hits)} declarations of {name!r} (expected exactly one)")
    m = hits[0]
    start = m.start() + (1 if src[m.start()] == "\n" else 0)
    if src[start:].lstrip().startswith(("class ", "export class ")):
        k = src.index("{", m.end() - 1)
        return start, _match(src, k) + 1
    j = src.index(")", m.end())
    k = j + 1
    while src[k] in " =>\t":
        k += 1
    if src[k] != "{":  # a concise arrow body: up to the end of the statement
        return start, src.index(";\n", k) + 1
    return start, _match(src, k) + 1


def code_offsets(src: str, a: int, b: int) -> list[int]:
    """The offsets in [a, b) that are CODE: not whitespace, not inside a comment."""
    out, i = [], a
    while i < b:
        if src.startswith("//", i):
            i = src.index("\n", i)
            continue
        if src.startswith("/*", i):
            i = src.index("*/", i) + 2
            continue
        if not src[i].isspace():
            out.append(i)
        i += 1
    return out


# ------------------------------------------------------------------------------------------------ V8 coverage
def merged_counts(cov_dir: Path, match) -> dict[str, list[int]]:
    """{script url: per-offset merged count} for every script whose url satisfies `match(url)`. Each process's
    function ranges are applied outermost-first (V8 orders them so), so the innermost range sets an offset's count;
    the per-process arrays are then SUMMED."""
    out: dict[str, list[int]] = {}
    for f in sorted(cov_dir.glob("coverage-*.json")):
        for script in json.loads(f.read_text(encoding="utf-8"))["result"]:
            url = script["url"]
            if not match(url):
                continue
            ranges = [r for fn in script["functions"] for r in fn["ranges"]]
            if not ranges:
                continue
            size = max(r["endOffset"] for r in ranges)
            local = [-1] * size
            # outermost first: a wider range is applied before the ranges nested in it
            for r in sorted(ranges, key=lambda r: (r["startOffset"], -r["endOffset"])):
                for o in range(r["startOffset"], r["endOffset"]):
                    local[o] = r["count"]
            acc = out.setdefault(url, [0] * size)
            if len(acc) < size:
                acc.extend([0] * (size - len(acc)))
            for o, c in enumerate(local):
                if c > 0:
                    acc[o] += c
    return out


# After W1 merged into main (841b7b662) "changed against origin/main" derives nothing, so the base is W1 ITSELF: the lines
# of the current files that `git blame` attributes to a commit of the W1 merge (its first parent .. the merge); a line a
# later feature rewrote belongs to that feature. A published tree has no such history, so the lines are committed, in
# RECORD, and both trees read them there; in development test_w1_coverage.py compares the record with `git blame`.
# `W1_BASE` names that base; any other base is a `git diff`.
W1_MERGE = "841b7b662"
W1_BASE = f"w1:{W1_MERGE}"
RECORD = Path(__file__).resolve().parent / "w1_changed_lines.json"
RECORD_AGAIN = ("python -c \"import sys; sys.path.insert(0, 'tests/pythscribe'); import _w1_coverage as c; "
                "c.main(['--record'])\"")


def _w1_commits(tree: Path) -> set[str]:
    r = subprocess.run(["git", "-C", str(tree), "rev-list", f"{W1_MERGE}^1..{W1_MERGE}"], capture_output=True, text=True,
                       check=True)
    out = set(r.stdout.split())
    assert len(out) > 1, "the W1 merge's own commits"
    return out


def blamed_lines(tree: Path, rel: str, commits: set[str]) -> set[int]:
    """The 1-based line numbers of the WORKING copy of `rel` whose last change is one of `commits`."""
    r = subprocess.run(["git", "-C", str(tree), "blame", "--porcelain", "--", rel], capture_output=True, text=True,
                       check=True)
    out: set[int] = set()
    for m in re.finditer(r"^([0-9a-f]{40}) \d+ (\d+)(?: \d+)?$", r.stdout, flags=re.M):
        if m.group(1) in commits:
            out.add(int(m.group(2)))
    return out


def blame_record(tree: Path) -> dict[str, list]:
    """What RECORD holds, from the development history: file -> [[n, text], ...], the n-th line with that text."""
    commits, out = _w1_commits(tree), {}
    for rel in (SHIM_REL, SETTLE_REL, REGISTRY_REL, BRIDGE_REL):
        lines = (tree / rel).read_text(encoding="utf-8").split("\n")
        out[rel] = [[lines[:n].count(lines[n - 1]), lines[n - 1]] for n in sorted(blamed_lines(tree, rel, commits))]
    return out


def recorded_lines(tree: Path, rel: str) -> set[int]:
    """The 1-based numbers of `rel`'s recorded lines; a missing record, or a recorded line the file has no more, is an error."""
    at: dict[str, list[int]] = {}
    for n, text in enumerate((tree / rel).read_text(encoding="utf-8").split("\n"), 1):
        at.setdefault(text, []).append(n)
    want = json.loads(RECORD.read_text(encoding="utf-8"))[rel]
    gone = [text for k, text in want if len(at.get(text, [])) < k]
    if gone or not want:
        raise LookupError(f"{rel} does not have {len(gone)} of the {len(want)} lines {RECORD.name} names, first {gone[:1]}: "
                          f"write it again in development with `{RECORD_AGAIN}`")
    return {at[text][k - 1] for k, text in want}


def changed_lines(tree: Path, rel: str, base: str) -> set[int]:
    """The 1-based line numbers of `rel` that differ from `base` (`git diff -U0`), on the head side."""
    if base == W1_BASE:
        return recorded_lines(tree, rel)
    r = subprocess.run(["git", "-C", str(tree), "diff", "-U0", base, "--", rel], capture_output=True, text=True, check=True)
    out: set[int] = set()
    for m in re.finditer(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", r.stdout, flags=re.M):
        s, n = int(m.group(1)), int(m.group(2) or 1)
        out.update(range(s, s + n))
    return out


def segments(src: str, offs: list[int]) -> list[tuple[int, int, str]]:
    """Group uncovered offsets into (first line, last line, text) runs."""
    out, run = [], []
    for o in offs:
        if run and src[run[-1] + 1:o].strip() != "":  # a covered code char lies between: a new run
            out.append(run)
            run = []
        run.append(o)
    if run:
        out.append(run)
    res = []
    for r in out:
        a, b = r[0], r[-1] + 1
        la, lb = src.count("\n", 0, a) + 1, src.count("\n", 0, b) + 1
        res.append((la, lb, " ".join(src[a:b].split())[:160]))
    return res


def report(src: str, counts: list[int], name: str, mode: str = "whole", changed: set[int] | None = None) -> dict:
    if mode == "lines":  # every line holding `name` (a call text), whole
        starts = [m.start() for m in re.finditer(re.escape(name), src)]
        if not starts:
            raise RuntimeError(f"W1 coverage: no line holds {name!r}")
        segs, offs_all = [], []
        if len(counts) < len(src):
            counts = counts + [0] * (len(src) - len(counts))
        for s in starts:
            a = src.rindex("\n", 0, s) + 1
            b = src.index("\n", s)
            offs = code_offsets(src, a, b)
            offs_all += offs
            segs += segments(src, [o for o in offs if counts[o] <= 0])
        hit = sum(1 for o in offs_all if counts[o] > 0)
        return {"function": name.strip(), "mode": f"lines ({len(starts)} sites)", "lines": [0, 0],
                "scope_lines": len(starts), "code_chars": len(offs_all), "covered_chars": hit,
                "pct": round(100.0 * hit / len(offs_all), 2), "uncovered": segs, "gated_misses": segs}
    a, b = function_span(src, name)
    offs = code_offsets(src, a, b)
    if len(counts) < b:
        counts = counts + [0] * (b - len(counts))
    zero = [o for o in offs if counts[o] <= 0]
    segs = segments(src, zero)
    line_a, line_b = src.count("\n", 0, a) + 1, src.count("\n", 0, b) + 1
    if mode in ("whole", "info"):
        gated = segs if mode == "whole" else []
        scope = list(range(line_a, line_b + 1))
    else:
        if changed is None:
            raise RuntimeError(f"W1 coverage: {name} is gated on its changed lines, but no --base was given")
        scope = sorted(ln for ln in changed if line_a <= ln <= line_b)
        gated = [s for s in segs if any(s[0] <= ln <= s[1] for ln in scope)]
    in_scope = [o for o in offs if (src.count("\n", 0, o) + 1) in set(scope)]
    hit = sum(1 for o in in_scope if counts[o] > 0)
    return {"function": name, "mode": mode, "lines": [line_a, line_b], "scope_lines": len(scope),
            "code_chars": len(in_scope), "covered_chars": hit,
            "pct": round(100.0 * hit / len(in_scope), 2) if in_scope else None,
            "uncovered": segs, "gated_misses": gated}


def _union(reps: list[tuple[str, str, list[int], str]], name: str, source: str = "settle_call.js") -> dict:
    """ONE shared function measured in several copies (script label, source, counts): every copy's function text must
    be identical (else an error); an offset is covered when ANY copy covered it."""
    texts, spans = set(), []
    for _lab, src, _c, _u in reps:
        a, b = function_span(src, name)
        texts.add(src[a:b])
        spans.append((a, b))
    if len(texts) != 1:
        raise RuntimeError(f"W1 coverage: the shared {name} differs between the copies {[r[0] for r in reps]}")
    src0, (a0, b0) = reps[0][1], spans[0]
    merged = [0] * len(src0)
    for (lab, src, c, _u), (a, b) in zip(reps, spans):
        c = c + [0] * max(0, b - len(c))
        for o in range(a, b):
            if c[o] > 0:
                merged[a0 + o - a] += c[o]
    r = report(src0, merged, name)
    r["script"] = f"shared ({source}) in " + ", ".join(lab for lab, *_ in reps)
    return r


def require_lf(name: str, text: str) -> None:
    """Every JS text the gate measures is LF: the shim and the glues are compared function by function and indexed by
    V8 offsets, so a CRLF copy (a text-mode write on Windows) is refused here by name, at the one place they are read."""
    if "\r" in text:
        raise RuntimeError(f"W1 coverage: {name} holds CR line endings; every JS file the W1 harness writes is LF "
                           f"(write_text(..., newline='\\n') or bytes), and so is every JS source the compiler embeds "
                           f"(a checkout with core.autocrlf=true makes them CRLF)")


def measure(tree: Path, pyths: str, legs: set[str], shim: Path | None, base: str | None) -> dict:
    """Run the sweep's JS legs under NODE_V8_COVERAGE and report each derived target, WHOLE."""
    if not base:
        raise RuntimeError("W1 coverage: the targets are derived from `git diff <base>`; give --base")
    require_lf(str(shim or tree / SHIM_REL), (shim or tree / SHIM_REL).read_bytes().decode("utf-8"))
    with tempfile.TemporaryDirectory(prefix="w1cov") as d:
        d = Path(d)
        cov = d / "cov"
        cov.mkdir()
        os.environ["NODE_V8_COVERAGE"] = str(cov)
        try:
            work = d / "work"
            work.mkdir()
            rows = S.sweep(tree.resolve(), pyths, shim, legs, work)
            if "shim-node" in legs:
                # nanprop r10 (on a merged tree): the targets are derived from `git diff <base>`, so they include the
                # argument record's functions (`isArgRecord` / `callRecord` / `snapshotArgs` / `decodeArgs`, nanprop
                # r6 / r7), whose generated rows are nanprop's record-ABI axis (`test_shim_record_abi.py`): run them on
                # the same shim under the same coverage, and require them exact
                import test_shim_record_abi as R
                bad = R.generated_rows((shim or tree / SHIM_REL).resolve(), work / "record_abi")
                if bad:
                    raise RuntimeError(f"W1 coverage: the record-ABI rows are not exact: {bad[:5]}")
            glue_srcs = {p.as_uri(): (("glue-edge" if "/edge/" in p.as_uri() else "glue-twin"), p.read_bytes().decode("utf-8"))  # exact: V8 offsets count \r (winfix1 M2)
                         for p in (work / "k.glue.js", work / "edge" / "k.js") if p.is_file()}
        finally:
            del os.environ["NODE_V8_COVERAGE"]
        shim_path = (shim or tree / SHIM_REL).resolve()
        shim_url = shim_path.as_uri()
        counts = merged_counts(cov, lambda u: u == shim_url or u in glue_srcs)
    shim_src = shim_path.read_bytes().decode("utf-8")  # exact, no newline translation: indexed by V8 offsets (winfix1 M2)
    for url, (_lab, src) in glue_srcs.items():
        require_lf(url, src)
    glues = {lab: (url, src) for url, (lab, src) in glue_srcs.items() if lab in legs}
    any_glue = next(iter(glue_srcs.values()))[1] if glue_srcs else ""
    targets = derived_targets(tree, base, any_glue)
    out = {"rows": len(rows), "legs": sorted(legs), "targets": [], "derived": targets}
    copies = []
    if "shim-node" in legs:
        if shim_url not in counts:
            raise RuntimeError("W1 coverage: node wrote no coverage for the shim (was the shim-node leg run?)")
        copies.append((SHIM_REL, shim_src, counts[shim_url]))
    for lab, (url, src) in sorted(glues.items()):
        if url not in counts:
            raise RuntimeError(f"W1 coverage: node wrote no coverage for the {lab} glue")
        copies.append((f"{lab} glue (k.ps compiled)", src, counts[url]))
    for kind, name in targets:
        if kind == "shim" and "shim-node" in legs:
            r = report(shim_src, counts[shim_url], name)
            r["script"] = SHIM_REL
            out["targets"].append(r)
        elif kind == "shim-lines" and "shim-node" in legs:
            r = report(shim_src, counts[shim_url], name, mode="lines")
            r["script"] = SHIM_REL
            out["targets"].append(r)
        elif kind in ("glue", "glue-lines"):
            for lab, src, c in copies:
                if lab != SHIM_REL:
                    r = report(src, c, name, mode="lines" if kind == "glue-lines" else "whole")
                    r["script"] = lab
                    out["targets"].append(r)
        elif kind == "shared" and copies:
            reg = name in declared((tree / REGISTRY_REL).read_text(encoding="utf-8"))
            out["targets"].append(_union([(lab, src, c, None) for lab, src, c in copies], name,
                                         "float_box_registry.js" if reg else "settle_call.js"))
    return out


def to_md(res: dict) -> str:
    lines = ["| script | function | scope | code chars covered | uncovered ranges (gated) |", "|---|---|---|---|---|"]
    for t in res["targets"]:
        g = "; ".join(f"L{a}-{b}: `{txt}`" for a, b, txt in t["gated_misses"]) or "none"
        if t["mode"] == "info":
            g = "(reported, not gated) " + ("; ".join(f"L{a}-{b}: `{txt}`" for a, b, txt in t["uncovered"]) or "none")
        where = f" (L{t['lines'][0]}-{t['lines'][1]})" if t["lines"][0] else ""
        lines.append(f"| {t['script']} | `{t['function']}`{where} | {t['mode']}"
                     f" ({t['scope_lines']} lines) | {t['covered_chars']}/{t['code_chars']} ({t['pct']} %) | {g} |")
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    if (sys.argv[1:] if argv is None else argv) == ["--record"]:
        RECORD.write_text("{" + ",".join(
            f"\n{json.dumps(rel)}: [\n" + ",\n".join(json.dumps(x, ensure_ascii=False) for x in rows) + "\n]"
            for rel, rows in blame_record(Path(__file__).resolve().parents[2]).items()) + "\n}\n", encoding="utf-8", newline="\n")
        return 0
    ap = argparse.ArgumentParser()
    ap.add_argument("--tree", required=True, type=Path)
    ap.add_argument("--pyths", required=True)
    ap.add_argument("--legs", default="shim-node,glue-twin,glue-edge")
    ap.add_argument("--shim", type=Path, default=None)
    ap.add_argument("--base", default=None, help="the git rev W1's changed lines are taken against (origin/main)")
    ap.add_argument("--json", type=Path, default=None)
    a = ap.parse_args(sys.argv[1:] if argv is None else argv)
    if os.environ.get("PYTHONHASHSEED") != "0":
        print("W1 coverage: run with PYTHONHASHSEED=0", file=sys.stderr)
        return 2
    res = measure(a.tree, a.pyths, set(a.legs.split(",")), a.shim, a.base)
    if a.json:
        a.json.write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(to_md(res))
    misses = verdict(res)
    for s, f, m in misses:
        print(f"UNCOVERED {s} {f} L{m[0]}-{m[1]}: {m[2]}")
    print(f"rows {res['rows']}; coverage: {'PASS' if not misses else 'FAIL'} ({len(misses)} uncovered range(s); "
          "no exemption mechanism)")
    return 1 if misses else 0


def verdict(res: dict) -> list:
    """The misses: EVERY uncovered range of every target, whole function. No range is exempt, pinned or filtered (r9:
    the r8 `RATCHET` allowlist is deleted); the only input is the measurement."""
    return [(t["script"], t["function"], tuple(m)) for t in res["targets"] for m in t["gated_misses"]]
