"""The FFI shim as it was earlier: what the shim tests judge today's shim, or their own judge, against.

`BASE` is what a change is compared with. In development that is `origin/main`. On a published tree `origin/main` is the
release before this one, whose shim refuses none of what these tests want refused, or a branch that the checkout does not
have; there the base is the tree's own commit, as it is in development once the change is merged. The rows then have
CPython and the pinned refusals as their judges; "nothing got worse than main" is decided in development only.

`BEFORE_E29D`, `BEFORE_N645`, `N645_ROUND1` are texts with a known fault, on which a judge must go RED. A published tree has
no commit to read them from, so they are files, in fixtures/old_shims/ (`component/`: what the built Gradio chunks import). They are
texts, not modules of the tree, so each carries `.txt` after its name: every check that reads the tree's modules leaves them
out by its own rule, and `shims_at` writes them under their names. In development test_old_shims.py compares them with their commits.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from _dev_tree import is_dev
from conftest import gate, git_tree_at
from test_e29d_growth import CHUNK_DIR, ROOT, SHIMS

BASE = "origin/main" if is_dev() else "HEAD"
FILES = Path(__file__).resolve().parent / "fixtures" / "old_shims"
BEFORE_E29D, BEFORE_N645, N645_ROUND1 = "before_e29d", "before_n645", "n645_round1"
COMMITS = {BEFORE_E29D: "23e663d9c^1", BEFORE_N645: "de1d1cdd5^1", N645_ROUND1: "00893c0bf"}
CHUNKS = CHUNK_DIR.relative_to(ROOT).as_posix()


def ffi_shim(ref: str, out: Path) -> Path:
    """The shim every Python host ships, as `ref` (a git revision or a name of COMMITS) has it, written to `out`."""
    return _host_shim(ref, "ffi", out)


def _host_shim(ref: str, host: str, out: Path) -> Path:
    if ref in COMMITS:      # one text in the three hosts
        shutil.copyfile(FILES / ref / "list_buffer.mjs.txt", out)
        return out
    rel = SHIMS[host].relative_to(ROOT).as_posix()
    r = subprocess.run(["git", "-C", str(ROOT), "show", f"{ref}:{rel}"], capture_output=True, text=True, encoding="utf-8")
    gate(r.returncode == 0, f"{ref}'s {host} shim: {r.stderr[-200:]}")
    out.write_text(r.stdout, encoding="utf-8")
    return out


def shims_at(d: Path, ref: str) -> dict[str, Path]:
    """Every host's shim as `ref` has it, under `d`: the three copies and the built Gradio chunk beside what it imports."""
    out = {host: _host_shim(ref, host, d / f"main_{host}.mjs") for host in SHIMS}
    at = d / CHUNKS
    if ref in COMMITS:
        at.mkdir(parents=True)
        for f in [*(FILES / "component").iterdir(), *(FILES / ref).glob("list_buffer-*.js.txt")]:
            shutil.copyfile(f, at / f.stem)
    else:
        err = git_tree_at(ref, [CHUNKS], d, ROOT)
        gate(err is None, f"{ref}'s built chunk: {err}")
    found = sorted(at.glob("list_buffer-*.js"))
    gate(len(found) == 1, f"{ref}'s built chunk: {found}")
    return {**out, "gradio-chunk": found[0]}
