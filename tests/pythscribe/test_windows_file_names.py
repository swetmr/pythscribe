"""Every tracked path checks out on Windows (the release host), and the check's paired controls.

A path component is invalid on Windows when it holds `< > : " \\ | ? *` or a control character, ends in a space or a
dot, or is a reserved device name (`CON`, `PRN`, `AUX`, `NUL`, `COM0-9`, `LPT0-9`, with or without an extension).
Two paths that differ only in letter case collide on a case-insensitive file system. A path longer than 200
characters leaves too little of MAX_PATH (260) for the checkout's own directory.
"""
from __future__ import annotations

import re
import subprocess
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
_BAD_CHAR = re.compile(r'[<>:"\\|?*\x00-\x1f]')
_RESERVED = re.compile(r"^(CON|PRN|AUX|NUL|COM[0-9\u00b9\u00b2\u00b3]|LPT[0-9\u00b9\u00b2\u00b3])(\..*)?$", re.I)
MAX_LEN = 200


def problems(paths: list[str]) -> list[str]:
    out = []
    for p in paths:
        for part in p.split("/"):
            if _BAD_CHAR.search(part):
                out.append(f"{p}: {part!r} holds a character Windows forbids")
            elif part.endswith((" ", ".")):
                out.append(f"{p}: {part!r} ends in a space or a dot")
            elif _RESERVED.match(part):
                out.append(f"{p}: {part!r} is a reserved device name")
        if len(p) > MAX_LEN:
            out.append(f"{p}: {len(p)} characters (> {MAX_LEN})")
    folded = defaultdict(list)
    for p in paths:
        folded[p.casefold()].append(p)
    out += [f"case collision: {v}" for v in folded.values() if len(v) > 1]
    return out


def tracked() -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, capture_output=True, text=True, check=True).stdout
    return [p for p in out.split("\0") if p]


def test_every_tracked_path_is_valid_on_windows():
    paths = tracked()
    assert len(paths) > 1000
    assert problems(paths) == []


def test_controls_each_invalid_form_is_red():
    for bad in ["a/b:c.txt", "a/trailing /x", "a/dot./x", "a/NUL", "tests/nul.txt", "a/com1.log", "a/q?.md",
                "a/star*.json", "x" * (MAX_LEN + 1)]:
        assert problems(["ok/file.txt", bad]), bad
    assert problems(["docs/Readme.md", "docs/README.md"]) == ["case collision: ['docs/Readme.md', 'docs/README.md']"]
    assert problems(["docs/console.md", "a/nul_device.txt", "a/b.c/d"]) == []
