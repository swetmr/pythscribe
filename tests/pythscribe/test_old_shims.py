"""tests/pythscribe/_old_shims.py: the frozen texts are the ones of their commits, and complete."""
from __future__ import annotations

import re
import subprocess

import pytest

import _old_shims as O
from _dev_tree import dev_history


@dev_history(*O.COMMITS.values())
@pytest.mark.parametrize("name", sorted(O.COMMITS))
def test_the_frozen_texts_are_those_of_their_commits(tmp_path, name):
    def same(got, rel):
        want = subprocess.run(["git", "-C", str(O.ROOT), "show", f"{O.COMMITS[name]}:{rel}"], capture_output=True, check=True).stdout
        return got.read_bytes().replace(b"\r\n", b"\n") == want.replace(b"\r\n", b"\n")

    shims = O.shims_at(tmp_path, name)
    assert all(same(shims[h], p.relative_to(O.ROOT).as_posix()) for h, p in O.SHIMS.items())
    files = sorted(p for p in (tmp_path / O.CHUNKS).iterdir())
    assert len(files) == 3 and all(same(p, f"{O.CHUNKS}/{p.name}") for p in files)
    for p, rel in ((shims["ffi"], O.SHIMS["ffi"].relative_to(O.ROOT).as_posix()), (shims["gradio-chunk"], f"{O.CHUNKS}/{shims['gradio-chunk'].name}")):
        p.write_bytes(p.read_bytes().replace(b"8", b"9", 1))        # control: one character changed
        assert not same(p, rel)


@pytest.mark.parametrize("name", sorted(O.COMMITS))
def test_a_frozen_chunk_has_every_module_it_imports(tmp_path, name):
    chunk = O.shims_at(tmp_path, name)["gradio-chunk"]
    wants = set(re.findall(r'(?:from|import\()\s*"\./([^"]+)"', chunk.read_text(encoding="utf-8")))
    assert wants and wants <= {p.name for p in chunk.parent.iterdir()}


def test_the_base_of_a_published_tree_is_its_own_commit():
    assert O.BASE == ("origin/main" if O.is_dev() else "HEAD")
