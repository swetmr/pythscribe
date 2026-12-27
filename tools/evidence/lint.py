"""ADVISORY no-second-writer report (req 8.2, r4 R3-B1). NO GATE RUNS OR IMPORTS THIS.

    python -m tools.evidence.lint [--base <rev>]

Prints ``path:line: text`` for every line that mentions the record file, then a count.
Exit status: 0 whatever it finds; 2 on a usage error only. A hit is a review item for
the pre-PR reviewer (and the pre-push hook prints the report for the pushed range),
never a verdict: the validator is what guarantees the v1 properties.

Scan: with ``--base``, the lines added since ``git merge-base <base> HEAD``; without,
every tracked file git does not treat as binary (``git grep -I``), no extension filter.
Excluded: ``tools/evidence/**`` and ``tests/assurance/**`` (the writer and its tests).
Hits inside a fenced block of an executed Markdown file are prefixed ``EXECUTED:``.

Cannot see (stated): a path taken from ``tools.evidence.core`` or built from
fragments, writers inside ``tools/evidence/``, binary-looking files.
"""
from __future__ import annotations

import re
import sys

from tools.evidence import core

PATTERN = r"evidence\.jsonl|assurance[\\/]|[\"']assurance[\"']"
EXCLUDE = ("tools/evidence/", "tests/assurance/")
EXECUTED_MARKDOWN = ("README.md",)


def _fenced_lines(text):
    inside, out = False, set()
    for i, ln in enumerate(text.split("\n"), 1):
        if ln.lstrip().startswith("```"):
            inside = not inside
            continue
        if inside:
            out.add(i)
    return out


def scan_all(root):
    r = core.git(root, "grep", "-I", "-n", "-i", "-E", PATTERN, check=False)
    hits = []
    for ln in r.stdout.decode("utf-8", "replace").splitlines():
        path, _, rest = ln.partition(":")
        lineno, _, text = rest.partition(":")
        if path.startswith(EXCLUDE):
            continue
        hits.append((path, int(lineno) if lineno.isdigit() else 0, text))
    return hits


def scan_added(root, base):
    mb = core.git(root, "merge-base", base, "HEAD", check=False)
    if mb.returncode != 0:
        raise ValueError(f"no merge-base with {base!r}")
    rng = mb.stdout.decode().strip()
    diff = core.git(root, "diff", "-U0", "--no-color", rng, "HEAD").stdout.decode("utf-8", "replace")
    rx = re.compile(PATTERN, re.I)
    hits, path, lineno = [], None, 0
    for ln in diff.splitlines():
        if ln.startswith("+++ "):
            path = ln[6:] if ln.startswith("+++ b/") else None
        elif ln.startswith("@@"):
            m = re.search(r"\+(\d+)", ln)
            lineno = int(m.group(1)) if m else 0
        elif ln.startswith("+") and path:
            if not path.startswith(EXCLUDE) and rx.search(ln[1:]):
                hits.append((path, lineno, ln[1:]))
            lineno += 1
    return hits


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv not in ([],) and not (len(argv) == 2 and argv[0] == "--base"):
        print("usage: python -m tools.evidence.lint [--base <rev>]", file=sys.stderr)
        return 2
    root = core.git_text(".", "rev-parse", "--show-toplevel")
    try:
        hits = scan_added(root, argv[1]) if argv else scan_all(root)
    except (ValueError, core.GitError) as e:
        print(f"evidence-lint: usage: {e}", file=sys.stderr)
        return 2
    fenced = {}
    for path, lineno, text in hits:
        prefix = ""
        if path in EXECUTED_MARKDOWN:
            if path not in fenced:
                try:
                    fenced[path] = _fenced_lines(open(f"{root}/{path}", encoding="utf-8").read())
                except OSError:
                    fenced[path] = set()
            if lineno in fenced[path]:
                prefix = "EXECUTED: "
        print(f"{prefix}{path}:{lineno}: {text.strip()}")
    print(f"evidence-lint (advisory, not a gate): {len(hits)} line(s) mention the record file")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
