"""V-S5 (1) and the blob-wide static lint (spec 25-09-26-lib-regex, requirements 4.2.5, 4.7.2 item 2; plan R1 exit).

* V-S5 (1), compile time: `pyths_sre` is `#![no_std]` with NO `alloc` crate -- no `extern crate alloc`, no `alloc::`
  path, no `Vec` / `String` / `Box` / `format!` / `vec!` / `.collect()` / `.to_vec()` in the library source (the
  `src/bin` harness is std tooling, outside the blob), and `cargo clippy -p pyths_sre --lib` passes with the
  `disallowed_types` / `disallowed_methods` / `disallowed_macros` lists of `crates/pyths_sre/clippy.toml`. ONE exemption:
  an item under a POSITIVE `#[cfg(feature = "fault-...")]` (or `any(` of fault features only): a control's planted
  mutant, never in a release build. `cfg(not(feature = "fault-..."))` is NOT exempt (that item ships).
* The static lint: no `static mut`, no interior-mutable `static` of any name (Atomic*, Cell, RefCell, UnsafeCell, Mutex,
  RwLock, OnceCell, OnceLock, LazyLock; the declaration is read up to its `=` / `;`, across lines), no `thread_local!`
  in `pyths_sre` and `pyths_ucd` (every crate linked into the engine blob), the same one exemption
  (`cfg(feature = "fault-...")` / `cfg(feature = "test-faults")`, positive only).

Paired controls: C-45 (`extern crate alloc` + a `Vec::push` in the code emitter, the crate's `fault-c45-alloc` with its
cfg removed in a copy -> the lint names the file:line and `extern crate alloc`; the clippy arm on the fault build names
`Vec::push` with its file:line); C-55 (a `static CACHE: AtomicU32` planted in a copy of `pyths_ucd` -> the lint names
`<file>.rs:<line>` and `AtomicU32`; the cfg-gated twin passes); r1 S1 (a static under `cfg(not(fault))`, a lowercase
static, a static whose type wraps onto the next line, an `any(` mixing a fault with `native` -> each named; the positive
fault-gated twins pass).
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO / "tests" / "pythscribe" / "unicode"))
import _oracle as O  # noqa: E402

SRE = REPO / "crates" / "pyths_sre"
UCD = REPO / "crates" / "pyths_ucd"
# The ONE exemption is a POSITIVE fault predicate: `feature = "fault-…"` / `"test-faults"`, or `any(...)` of only such
# features -- an item compiled ONLY into a fault build. `not(feature = "fault-…")` is the opposite (the item is in EVERY
# release build: the crate's real arms use it, parser.rs) and is linted like any other item (review r1 S1).
_FAULT_FEATURE = r'feature\s*=\s*"(?:fault-[a-z0-9-]+|test-faults)"'
EXEMPT_PRED = re.compile(rf"\s*(?:{_FAULT_FEATURE}|any\(\s*{_FAULT_FEATURE}(?:\s*,\s*{_FAULT_FEATURE})*\s*,?\s*\))\s*")
# `alloc::` as a path ROOT (the crate), never `crate::alloc::` / `std::alloc::` / `super::alloc::` (the engine's own
# `alloc` module and std's, reached through `::`)
ALLOC_RE = re.compile(r"\bextern\s+crate\s+alloc\b|(?<![A-Za-z0-9_:])alloc::|\bVec\s*<|\bString\b|\bBox\s*<|"
                      r"\bformat!\s*\(|\bvec!\s*\[|\.collect\s*\(|\.to_vec\s*\(|\.to_owned\s*\(|\.to_string\s*\(")
# any static identifier (not only SCREAMING_CASE), `'static` lifetimes excluded; matched over the item's whole
# declaration (a type on the next line is joined in, review r1 S1)
STATIC_RE = re.compile(r"\bstatic\s+mut\b|\bthread_local!|(?<!')\bstatic\s+(?:ref\s+)?[A-Za-z_][A-Za-z0-9_]*\s*:\s*[^=;]*\b"
                       r"(?:Atomic[A-Za-z0-9]+|Cell|RefCell|UnsafeCell|Mutex|RwLock|OnceCell|OnceLock|LazyLock)\b")
STATIC_START = re.compile(r"(?<!')\bstatic\b|\bthread_local!")


def _cfg_attr(lines: list[str], i: int) -> tuple[str, int] | None:
    """A `#[cfg(...)]` attribute starting at line `i` (possibly spanning lines): (its predicate, its last line)."""
    s = lines[i].strip()
    if not s.startswith("#[cfg("):
        return None
    text, j = s, i
    while "]" not in text and j + 1 < len(lines) and j - i < 40:
        j += 1
        text += " " + lines[j].strip()
    m = re.match(r"#\[cfg\((.*)\)\]", text[:text.index("]") + 1] if "]" in text else text)
    return (m.group(1), j) if m else None


def is_exempt_cfg(pred: str) -> bool:
    return EXEMPT_PRED.fullmatch(pred) is not None


def _exempt_spans(lines: list[str]) -> set[int]:
    """Line indices covered by the ONE exemption: the item (or `{ }` block) that follows a positive
    `#[cfg(feature = "fault-…")]` (or `any(` of fault features only)."""
    out = set()
    i = 0
    while i < len(lines):
        attr = _cfg_attr(lines, i)
        if attr is not None and is_exempt_cfg(attr[0]):
            out.update(range(i, attr[1] + 1))
            j = attr[1] + 1
            while j < len(lines) and lines[j].strip().startswith("#["):
                out.add(j)
                j += 1
            if j < len(lines):
                out.add(j)
                depth = lines[j].count("{") - lines[j].count("}")
                while depth > 0 and j + 1 < len(lines):
                    j += 1
                    out.add(j)
                    depth += lines[j].count("{") - lines[j].count("}")
            i = j + 1
        else:
            i += 1
    return out


def _lib_sources(crate: Path) -> list[Path]:
    return sorted(p for p in (crate / "src").rglob("*.rs") if "bin" not in p.relative_to(crate / "src").parts)


def _strip_comments(line: str) -> str:
    return line.split("//", 1)[0]


def alloc_lint(crate: Path) -> list[str]:
    """V-S5 (1)'s source arm over `crate`'s library sources."""
    out = []
    lib = crate / "src" / "lib.rs"
    if "#![no_std]" not in lib.read_text(encoding="utf-8"):
        out.append("src/lib.rs: missing #![no_std]")
    for p in _lib_sources(crate):
        lines = p.read_text(encoding="utf-8").splitlines()
        exempt = _exempt_spans(lines)
        for i, ln in enumerate(lines):
            if i in exempt:
                continue
            m = ALLOC_RE.search(_strip_comments(ln))
            if m:
                out.append(f"{p.relative_to(crate).as_posix()}:{i + 1}: {m.group(0).strip()}")
    return out


def static_lint(crates: list[Path]) -> list[str]:
    """The blob-wide static lint over every crate linked into the engine blob."""
    out = []
    for crate in crates:
        for p in _lib_sources(crate):
            lines = p.read_text(encoding="utf-8").splitlines()
            exempt = _exempt_spans(lines)
            for i, ln in enumerate(lines):
                if i in exempt or not STATIC_START.search(_strip_comments(ln)):
                    continue
                # the declaration up to its `=` / `;` (a type wrapped onto the following lines is part of it)
                decl, j = _strip_comments(ln), i
                while not re.search(r"[=;]", decl) and j + 1 < len(lines) and j - i < 8:
                    j += 1
                    decl += " " + _strip_comments(lines[j]).strip()
                m = STATIC_RE.search(decl)
                if m:
                    kind = re.search(r"Atomic[A-Za-z0-9]+|Cell|RefCell|UnsafeCell|Mutex|RwLock|OnceCell|OnceLock|LazyLock|"
                                     r"static mut|thread_local!", m.group(0))
                    out.append(f"{crate.name}/{p.relative_to(crate).as_posix()}:{i + 1}: {kind.group(0) if kind else m.group(0)}")
    return out


def _cargo():
    O.require_oracle(shutil.which("cargo") is not None, "cargo (the V-S5 clippy arm)")


def _clippy(features: str | None) -> subprocess.CompletedProcess:
    _cargo()
    cmd = ["cargo", "clippy", "--release", "-p", "pyths_sre", "--lib"]
    if features:
        cmd += ["--features", features]
    cmd += ["--", "-D", "clippy::disallowed_types", "-D", "clippy::disallowed_methods", "-D", "clippy::disallowed_macros"]
    return subprocess.run(cmd, cwd=REPO, capture_output=True, text=True, timeout=1800,
                          env=os.environ | {"CARGO_BUILD_JOBS": os.environ.get("CARGO_BUILD_JOBS", "4")})


def test_v_s5_source_arm_green():
    assert alloc_lint(SRE) == []
    # the native (std) feature links pyths_ucd and std for the harness only: the library never names `alloc` even there
    assert "extern crate alloc" not in [ln.strip() for ln in (SRE / "src" / "lib.rs").read_text(encoding="utf-8").splitlines()]


def test_v_s5_clippy_arm_green():
    r = _clippy(None)
    assert r.returncode == 0, r.stderr[-3000:]
    r = _clippy("native")
    assert r.returncode == 0, r.stderr[-3000:]


def test_v_s5_pyths_ucd_has_no_alloc_either():
    """Every crate linked into the engine blob: pyths_ucd is `no_std` with no `alloc` crate."""
    lib = (UCD / "src" / "lib.rs").read_text(encoding="utf-8")
    assert "#![no_std]" in lib
    for p in _lib_sources(UCD):
        for i, ln in enumerate(p.read_text(encoding="utf-8").splitlines()):
            assert "extern crate alloc" not in ln, f"{p}:{i + 1}"


def test_c45_alloc_mutant_is_red(tmp_path):
    """CONTROL C-45: the `fault-c45-alloc` mutant (an `extern crate alloc` + a `Vec::push` in the code emitter) with
    its cfg removed in a COPY -> the source lint names lib.rs's `extern crate alloc` and compiler.rs's `Vec` push; and
    the clippy arm on the real fault build names `Vec::push` with compiler.rs's line."""
    crate = tmp_path / "pyths_sre"
    shutil.copytree(SRE, crate, ignore=shutil.ignore_patterns("target", "upstream"))
    n = 0
    for p in _lib_sources(crate):
        s = p.read_text(encoding="utf-8")
        s2 = s.replace('#[cfg(feature = "fault-c45-alloc")]', "")
        n += s.count('#[cfg(feature = "fault-c45-alloc")]')
        p.write_text(s2, encoding="utf-8")
    assert n == 3, "the fault's three cfg sites (lib.rs, compiler.rs, faults.rs's name entry)"
    out = alloc_lint(crate)
    assert any(o.startswith("src/lib.rs:") and "extern crate alloc" in o for o in out), out
    assert any(o.startswith("src/compiler.rs:") and ("Vec" in o or "alloc::" in o) for o in out), out
    r = _clippy("native,fault-c45-alloc")
    assert r.returncode != 0
    assert "disallowed" in r.stderr and "Vec::push" in r.stderr and "compiler.rs" in r.stderr, r.stderr[-3000:]


def test_static_lint_green_over_both_crates():
    assert static_lint([SRE, UCD]) == []


def test_c55_interior_mutable_static_in_pyths_ucd_is_red(tmp_path):
    """CONTROL C-55: a lazily built index cached in `static CACHE: AtomicU32` planted in a copy of pyths_ucd's sre.rs ->
    the lint names `<file>.rs:<line>` and `AtomicU32`; the same static under `#[cfg(feature = "fault-x")]` passes."""
    crate = tmp_path / "pyths_ucd"
    shutil.copytree(UCD, crate, ignore=shutil.ignore_patterns("target", "tests", "wasm"))
    p = crate / "src" / "sre.rs"
    src = p.read_text(encoding="utf-8")
    planted = src + "\nstatic CACHE: core::sync::atomic::AtomicU32 = core::sync::atomic::AtomicU32::new(0);\n"
    p.write_text(planted, encoding="utf-8")
    line = planted.count("\n")  # the planted line is the last one
    out = static_lint([crate])
    assert out == [f"pyths_ucd/src/sre.rs:{line}: AtomicU32"], out
    p.write_text(src + '\n#[cfg(feature = "fault-x")]\nstatic CACHE: core::sync::atomic::AtomicU32 = '
                       'core::sync::atomic::AtomicU32::new(0);\n', encoding="utf-8")
    assert static_lint([crate]) == []
    p.write_text(src + "\nstatic mut COUNT: u32 = 0;\n", encoding="utf-8")
    assert static_lint([crate]) == [f"pyths_ucd/src/sre.rs:{line}: static mut"]


S1_SHAPES = [
    # (planted text after the source, the planted static's line offset from the source's end)
    ('\n#[cfg(not(feature = "fault-x"))]\nstatic CACHE: core::sync::atomic::AtomicU32 = '
     'core::sync::atomic::AtomicU32::new(0);\n', 3),
    ("\nstatic cache: core::sync::atomic::AtomicU32 = core::sync::atomic::AtomicU32::new(0);\n", 2),
    ("\nstatic CACHE:\n    core::sync::atomic::AtomicU32 = core::sync::atomic::AtomicU32::new(0);\n", 2),
    ('\n#[cfg(any(feature = "fault-x", feature = "native"))]\nstatic CACHE: core::sync::atomic::AtomicU32 = '
     'core::sync::atomic::AtomicU32::new(0);\n', 3),
]


def test_s1_release_shapes_of_a_static_are_red(tmp_path):
    """CONTROL (review r1 S1): the three shapes the old lint passed -- a static under `cfg(not(feature = "fault-…"))`
    (compiled into EVERY release build), a lowercase static name, a static whose type wraps onto the next line -- and
    an `any(` mixing a fault with a real feature, each planted in a copy of pyths_ucd, are named with file:line; the
    positive fault-gated twins (single and multi-line `any(`) still pass."""
    crate = tmp_path / "pyths_ucd"
    shutil.copytree(UCD, crate, ignore=shutil.ignore_patterns("target", "tests", "wasm"))
    p = crate / "src" / "sre.rs"
    src = p.read_text(encoding="utf-8")
    base = src.count("\n")
    for planted, off in S1_SHAPES:
        p.write_text(src + planted, encoding="utf-8")
        assert static_lint([crate]) == [f"pyths_ucd/src/sre.rs:{base + off}: AtomicU32"], planted
    for twin in ('\n#[cfg(feature = "fault-x")]\nstatic cache:\n    core::sync::atomic::AtomicU32 = '
                 'core::sync::atomic::AtomicU32::new(0);\n',
                 '\n#[cfg(any(\n    feature = "fault-x",\n    feature = "test-faults"\n))]\nstatic CACHE: '
                 'core::sync::atomic::AtomicU32 = core::sync::atomic::AtomicU32::new(0);\n'):
        p.write_text(src + twin, encoding="utf-8")
        assert static_lint([crate]) == [], twin
    # the alloc arm shares the exemption: `not(fault)` around a Vec in a copy of pyths_sre is named too
    sre = tmp_path / "pyths_sre"
    shutil.copytree(SRE, sre, ignore=shutil.ignore_patterns("target", "upstream"))
    q = sre / "src" / "ucd.rs"
    qs = q.read_text(encoding="utf-8")
    q.write_text(qs + '\n#[cfg(not(feature = "fault-x"))]\npub fn f() -> Vec<u8> { todo!() }\n', encoding="utf-8")
    assert alloc_lint(sre) == [f"src/ucd.rs:{qs.count(chr(10)) + 3}: Vec<"], alloc_lint(sre)
