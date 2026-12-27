"""diffkit coverage: WHOLE-function V8 block coverage of NAMED runtime functions, from the generated rows ONLY.

  python3.14 tests/differential/diffkit coverage --gen G.py --targets T.json [--lanes compile,run] [--out REPORT.md]

T.json is `{"targets": [{"script": <path in the tree, or "@program">, "function": <name>}, ...]}` and NOTHING else:
an entry with any other key (an exemption, a line range, a changed-lines filter, a reason) is REFUSED (W1 r7/r8: a
gate filtered to changed lines hid an uncovered `None` arm; an allowlist exempted ranges). There is no exemption
flag and no pragma: V8 counts blocks, it never reads comments, so a planted `/* c8 ignore */` exempts nothing.
`@program` names a function of the lane's own program (the `run` lane inlines the runtime into it).

How: the generator's rows run on the named lanes with `NODE_V8_COVERAGE` set for every node child; V8's precise block
coverage (Node's own; no install) is read back. A function is matched by script (the URL ends with the tree path, or
is the lane program) and name; its blocks are its V8 ranges RELATIVE to the function start, merged over every process
(and every identical copy of the function's text): a block is covered when SOME process ran it (the innermost range
holding it has a count > 0). A target is GREEN only when the function ran and EVERY block is covered. A target never
seen is RED (never loaded or never compiled: 0 blocks observed). Exit 1 on any RED target or an empty target list, and FIRST (round 2, RCA R2-M4) exit 1 when any generated row is
red, not executed, refused or an oracle error: coverage is judged only over rows that executed and matched CPython.
"""
from __future__ import annotations

import dataclasses
import glob
import hashlib
import json
import ntpath
import os
import posixpath
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

import core as C

TARGET_KEYS = {"script", "function"}


def load_targets(path) -> list[dict]:
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(doc, dict) or set(doc) != {"targets"} or not isinstance(doc["targets"], list):
        raise C.DiffkitError(f"targets {path}: must be exactly {{\"targets\": [...]}} (no other key)")
    out = []
    for t in doc["targets"]:
        if not isinstance(t, dict) or set(t) != TARGET_KEYS or not all(isinstance(t[k], str) and t[k] for k in TARGET_KEYS):
            raise C.DiffkitError(f"targets {path}: entry {str(t)[:200]} must be exactly {{script, function}}: no "
                                 f"exemption, line range or changed-lines filter exists (W1 r7/r8)")
        out.append(t)
    if not out:
        raise C.DiffkitError(f"targets {path}: EMPTY (a coverage gate over nothing measures nothing)")
    return out


HOST_IS_WINDOWS = os.name == "nt"


def url_to_host_path(url: str, windows: bool = HOST_IS_WINDOWS) -> str | None:
    """THE reading of a `file:` URL a child reported (V8 coverage) as a path of the host it ran on; None for any other
    scheme (and, on POSIX, for a remote authority). CPython's own `urllib.request.url2pathname` rule (what
    `Path.from_uri` gives on the host), with the host as a parameter so either host's arm runs on the other:
    Windows: `file:///C:/a%20b/x.mjs` is `C:\\a b\\x.mjs`, `file://server/share/x.mjs` the UNC path
    `\\\\server\\share\\x.mjs`; escapes decode with the host's filesystem codec (UTF-8 on Windows)."""
    scheme, authority, path = urlsplit(url)[:3]
    if scheme != "file":
        return None
    local = authority in ("", "localhost")
    if windows:
        if authority[1:2] == ":":
            path = authority + path
        elif not local:
            path = "//" + authority + path
        elif path[:3] == "///":
            path = path[1:]
        else:
            if path[:1] == "/" and path[2:3] in (":", "|"):
                path = path[1:]
            if path[1:2] == "|":
                path = path[:1] + ":" + path[2:]
        path = path.replace("/", "\\")
        encoding, errors = "utf-8", "surrogatepass"
    else:
        if not local:
            return None
        encoding, errors = sys.getfilesystemencoding(), sys.getfilesystemencodeerrors()
    return unquote(path, encoding=encoding, errors=errors)


def _file_id(path: str) -> tuple | None:
    """(device, file id) of an existing file, or None (absent, or a file system with no file ids: FAT reports 0)."""
    try:
        st = os.stat(path)
    except (OSError, ValueError):
        return None
    return (st.st_dev, st.st_ino) if st.st_ino else None


def same_file(a: str, b: str, windows: bool = HOST_IS_WINDOWS, file_id=_file_id) -> bool:
    """THE "these two paths are the same file" of the gate: the same spelling (separators normalized, letter case
    KEPT), or, on this host, the same (device, file id). Case-blindness belongs to a directory, not to a host (a
    Windows directory can be case-sensitive), so `Foo.mjs` and `foo.mjs` are one file only if the file system says
    so. A modelled host (`windows` not this host) has no file system: spelling only."""
    P = ntpath if windows else posixpath
    if P.normpath(a) == P.normpath(b):
        return True
    if windows != HOST_IS_WINDOWS:
        return False
    ia = file_id(a)
    return ia is not None and ia == file_id(b)


def _matches(url_path: str, script: str, programs, windows: bool = HOST_IS_WINDOWS, same=None) -> bool:
    """`url_path`: a reported script as a host path; `script`: the target's path (`@program` for the lane program);
    `programs`: the lane programs' paths; `same`: `same_file` (a cached form of it)."""
    same = same or same_file
    if script == "@program":
        # the compile lane's rewired program (under the work root), or `pyths run`'s own temp program (the inline
        # lane writes `<tmp>/pyths-run-*/pyths_prog.mjs` for diffkit's `prog.ps`): that file name, exactly
        base = (ntpath if windows else posixpath).basename(url_path)
        return base == "pyths_prog.mjs" or any(same(url_path, p, windows) for p in programs)
    return same(url_path, script, windows)


def _innermost(ranges: list, s: int, e: int) -> int | None:
    best = None
    for r in ranges:
        if r[0] <= s and e <= r[1] and (best is None or (r[1] - r[0]) < (best[1] - best[0])):
            best = r
    return None if best is None else best[2]


def _read_exact(path) -> str:
    """A script's text exactly as node read it: UTF-8, NO newline translation. V8's offsets count every `\\r`;
    `read_text` turns `\\r\\n` into `\\n` (universal newlines, every platform) and shifts every later offset (winfix1 M2).
    Raises what `read_text(encoding="utf-8")` raises (OSError, UnicodeDecodeError)."""
    return Path(path).read_bytes().decode("utf-8")


def _u16(text: str) -> bytes:
    return text.encode("utf-16-le", "surrogatepass")


def _cut(src16: bytes, a: int, b: int) -> str:
    """V8 offsets count UTF-16 code units: the text of [a, b) of a source held as UTF-16."""
    return src16[2 * a: 2 * b].decode("utf-16-le", "surrogatepass")


def analyze(cov_dir: Path, targets: list[dict], repo: Path, programs: set = frozenset(),
            windows: bool = HOST_IS_WINDOWS, inline=None) -> list[dict]:
    """Per target: {script, function, variants, blocks, covered, ran, uncovered [(line, snippet)], copies, foreign,
    blockmap [(text hash, start, end, covered)], verdict}. `windows`: the host the coverage was recorded on (this host; a parameter so the controls model the other).

    A function of a tree script ships as more than one copy of the same text (the package module, the vendored
    payload, the text `pyths run` inlines into a program). An execution of ANOTHER script's function of the same name
    is credited to the target only when that function's text is byte-identical to the target's (`copies`); any other
    same-named function is counted (`foreign`) and covers nothing. A copy whose source can be read is compared
    directly. The inlined copy cannot (`pyths run` removes its program): `inline(coverage file)` materializes that
    report's program again, and the copy is credited only if the target's text occurs in it verbatim and the
    function has that text's length; with no `inline`, or a text that does not occur, nothing is credited."""
    files = sorted(glob.glob(str(Path(cov_dir) / "**" / "coverage-*.json"), recursive=True))
    if windows == HOST_IS_WINDOWS:
        target = lambda script: str((Path(repo) / script).resolve())  # noqa: E731
    else:  # a modelled host: its path algebra, no file system
        P = ntpath if windows else posixpath
        target = lambda script: P.normpath(P.join(str(repo), script))  # noqa: E731
    paths = [t["script"] if t["script"] == "@program" else target(t["script"]) for t in targets]
    progs = sorted(str(p) for p in programs)
    ids: dict = {}
    same = lambda a, b, w: same_file(a, b, w, lambda p: ids[p] if p in ids else ids.setdefault(p, _file_id(p)))  # noqa: E731
    by_name: dict = {}
    for i, t in enumerate(targets):
        by_name.setdefault(t["function"], []).append(i)
    own = {i: {} for i in range(len(targets))}     # target -> {text hash: {block pattern}} (a pattern: one execution)
    texts: dict = {}                               # (target, text hash) -> (the text as UTF-16 or None, its line)
    readable = {i: [] for i in range(len(targets))}  # a copy whose source is on disk: (text hash, pattern)
    inlined = {i: [] for i in range(len(targets))}   # a lane program's copy, source gone: (report, length, pattern)
    for f in files:
        doc = json.loads(Path(f).read_text(encoding="utf-8"))
        for sc in doc.get("result", []):
            up = url_to_host_path(sc.get("url", ""), windows)
            if up is None:
                continue
            idx = {i for i, k in enumerate(paths) if _matches(up, k, progs, windows, same)}
            is_prog = None
            src16 = False  # not read yet (None: unreadable)
            for fn in sc.get("functions", []):
                hit = by_name.get(fn.get("functionName"))
                if not hit or not fn.get("ranges"):
                    continue
                if src16 is False:
                    try:
                        src16 = _u16(_read_exact(up))
                    except (OSError, ValueError):
                        src16 = None
                r0 = fn["ranges"][0]
                fs, fe = r0["startOffset"], r0["endOffset"]
                rel = tuple((r["startOffset"] - fs, r["endOffset"] - fs, r["count"] > 0) for r in fn["ranges"])
                text = _cut(src16, fs, fe) if src16 is not None else None
                for i in hit:
                    if i in idx:
                        h = hashlib.sha1((text if text is not None else f"{up}:{fs}").encode("utf-8", "surrogatepass")).hexdigest()[:12]
                        own[i].setdefault(h, set()).add(rel)
                        if (i, h) not in texts:
                            line = _cut(src16, 0, fs).count("\n") + 1 if src16 is not None else None
                            texts[(i, h)] = (None if text is None else _u16(text), line)
                    elif paths[i] != "@program":
                        if text is not None:
                            readable[i].append((hashlib.sha1(text.encode("utf-8", "surrogatepass")).hexdigest()[:12], rel))
                        else:
                            if is_prog is None:
                                is_prog = _matches(up, "@program", progs, windows, same)
                            if is_prog:
                                inlined[i].append((f, fe - fs, rel))
    report = []
    materialized: dict = {}
    for i, t in enumerate(targets):
        variants = sorted(own[i])
        res = {"script": t["script"], "function": t["function"], "variants": len(variants), "blocks": 0,
               "covered": 0, "ran": False, "uncovered": [], "copies": 0, "foreign": 0, "blockmap": []}
        if not variants:
            res["verdict"] = "RED: never observed (not loaded, or no such function)"
            report.append(res)
            continue
        # the copies: credited to the variant whose text they are, byte for byte
        for h, rel in readable[i]:
            if h in own[i]:
                own[i][h].add(rel)
                res["copies"] += 1
            else:
                res["foreign"] += 1
        credited = set()
        for h in variants:
            t16 = texts[(i, h)][0]
            mine = [(f, rel) for f, n, rel in inlined[i] if t16 is not None and 2 * n == len(t16)]
            if not mine:
                continue
            f0 = mine[0][0]
            if inline is not None and f0 not in materialized:
                materialized[f0] = inline(f0)
            prog = materialized.get(f0)
            if prog is not None and _cut(t16, 0, len(t16) // 2) in prog:
                for f, rel in mine:
                    own[i][h].add(rel)
                    credited.add((f, rel))
        res["copies"] += len(credited)
        res["foreign"] += len({(f, rel) for f, _n, rel in inlined[i]} - credited)
        for h in variants:
            vs = own[i][h]
            t16, line0 = texts[(i, h)]
            blocks = sorted({(s, e) for rel in vs for (s, e, _c) in rel})
            res["ran"] = res["ran"] or any(rel[0][2] for rel in vs)
            for (s, e) in blocks:
                res["blocks"] += 1
                hit = any(_innermost(rel, s, e) for rel in vs)
                res["blockmap"].append((h, s, e, hit))
                if hit:
                    res["covered"] += 1
                else:
                    line = line0 + _cut(t16, 0, s).count("\n") if t16 is not None else None
                    snip = _cut(t16, s, min(e, s + 60)).replace("\n", " ") if t16 is not None else ""
                    res["uncovered"].append((line, snip))
        res["verdict"] = "GREEN" if res["ran"] and res["covered"] == res["blocks"] else \
            f"RED: {res['blocks'] - res['covered']} of {res['blocks']} blocks uncovered" + ("" if res["ran"] else " (never ran)")
        report.append(res)
    return report


INLINE_COPIER = "data:text/javascript," + quote(
    'import fs from "node:fs";fs.copyFileSync(process.argv[1],process.env.DIFFKIT_INLINE_COPY);process.exit(0)', safe="")


def inline_program(cov_file, build) -> str | None:
    """The text of the program `pyths run` inlined for the work directory that wrote coverage report `cov_file`:
    `pyths run` again on that directory's `prog.ps`, with a preload that copies the program node was started on and
    exits before it runs (nothing of the program executes: a run that fails or prints is refused). None when the
    report names no work directory, or the program cannot be produced."""
    marker = Path(cov_file).parent / C.COV_WORK_MARKER
    if not marker.is_file():
        return None
    work = Path(marker.read_text(encoding="utf-8"))
    ps, out = work / "prog.ps", work / "inline_copy.mjs"
    if not ps.is_file():
        return None
    env = dict(os.environ, PYTHS_NO_CACHE="1", DIFFKIT_INLINE_COPY=str(out), NODE_OPTIONS="--import " + INLINE_COPIER)
    env.pop("NODE_V8_COVERAGE", None)
    rc, printed, _err = C._cap(C.build_argv(build, "run", ps), env=env, cwd=work)
    if rc != 0 or (printed or "").strip():
        return None  # the program ran (it failed, or printed): the preload did not stop it -- not a materialization
    try:
        return _read_exact(out)  # the bytes node ran: compared byte for byte with the target's exact text
    except OSError:
        return None


def render(report: list[dict], header: str) -> str:
    out = [header, "", "| script | function | variants | blocks covered | verdict |", "|---|---|---|---|---|"]
    for r in report:
        out.append(f"| `{r['script']}` | `{r['function']}` | {r['variants']} | {r['covered']}/{r['blocks']} | {r['verdict']} |")
    for r in report:
        for line, snip in r["uncovered"]:
            out.append(f"- uncovered: `{r['function']}` line {line}: `{snip}`")
    # the blocks themselves (text hash, range relative to the function start, covered): what a report of ANOTHER run
    # over the same targets is combined with -- a block a run does not list has the count of the block enclosing it
    for r in report:
        if r.get("blockmap"):
            out.append(f"- blocks: `{r['function']}` " + " ".join(f"{h}:{s}-{e}:{int(c)}" for h, s, e, c in r["blockmap"]))
    credited = sum(r.get("copies", 0) for r in report)
    if credited or any(r.get("foreign") for r in report):
        out.append(f"- copies: {credited} executions of a byte-identical copy of a target's text (the vendored payload, the "
                   f"text `pyths run` inlines) are credited to their targets; "
                   f"{sum(r.get('foreign', 0) for r in report)} executions of a same-named function with another text are not")
    return "\n".join(out) + "\n"


def main(args, select, build) -> int:
    targets = load_targets(args.targets)
    source, cases = select(args)
    with tempfile.TemporaryDirectory(prefix="diffkit_cov_") as td:
        cov = Path(td) / "v8"
        cov.mkdir()
        b0 = build("head", args.pyths, args.repo, getattr(args, "pyths_launcher", None))
        b = dataclasses.replace(b0, env=b0.env + (("NODE_V8_COVERAGE", str(cov)),))
        root = Path(td) / "work"
        want, got = C.run_cases(cases, [b], root, jobs=args.jobs)
        programs = {str(p.resolve()) for p in root.rglob("*.mjs")}
        report = analyze(cov, targets, b.repo, programs, inline=lambda f: inline_program(f, b0))
    red, n = C.gate_head(C.with_stdout(cases), want, got, b.name)
    lanes = sorted({l for c in cases for l in c.lanes})
    text = render(report, f"## diffkit coverage: {source}, {len(cases)} generated cases, lanes {lanes} "
                          f"(rows vs CPython: " + ", ".join(f"{k}={v}" for k, v in n.items()) + ")")
    # R2-M4: the ROWS' verdict comes first. Coverage measured over rows that are red, did not execute, or that the
    # oracle did not run is not evidence: the command fails closed on any of them, whatever coverage says.
    rows_bad = [(c.id, lane, why) for c, lane, _w, _h, why in red]
    if rows_bad or n["refused"]:
        text += (f"\n**RED: the rows are not clean** ({len(rows_bad)} red / not-executed / oracle-error rows, "
                 f"{n['refused']} refused): coverage is not judged over them.\n"
                 + "".join(f"- `{i}` [{l}] {w}\n" for i, l, w in rows_bad[:20]))
    print(text)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    if rows_bad or n["refused"] or C.executed_lanes(n) == 0:
        print(f"[diffkit coverage] RED: the generated rows are not clean ({', '.join(f'{k}={v}' for k, v in n.items())});"
              f" coverage is not judged")
        return 1
    bad = [r for r in report if r["verdict"] != "GREEN"]
    print(f"[diffkit coverage] {len(report) - len(bad)}/{len(report)} targets whole-function covered" + (" -- RED" if bad else ""))
    return 1 if bad else 0
