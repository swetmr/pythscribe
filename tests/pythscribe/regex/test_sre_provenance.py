"""V-S6, the R1 arms (spec 25-09-26-lib-regex, requirements 4.5a): `crates/pyths_sre/UPSTREAM.toml`'s sha256s equal
the vendored `upstream/` files and, for the five `Lib/re` files, the oracle interpreter's own copies; `NOTICE` carries
the WHOLE licence stack of the pinned LICENSE verbatim (PSF v2, BeOpen with its retention clause, CNRI with its
copyright notice, CWI), the PSF and CNRI copyright lines, the Secret Labs line, the sre.c header's Secret Labs / CNRI
sentence verbatim (user decision 2026-10-29: covered by CPython's PSF licence stack; UPSTREAM.toml records the
escalation as resolved) and the change summary; the SPDX id
`Python-2.0.1` is the one id everywhere (UPSTREAM.toml, NOTICE, Cargo.toml). The R3/R4 arms (engine.js header,
runtime/NOTICE-sre, the wheel mirror, the kernel section) land with their milestones.

Paired controls: C-47 (a) one byte of `upstream/sre_lib.h` changed -> names `sre_lib.h` and both sha256s; C-47 (d) the
CNRI copyright line dropped from NOTICE -> names NOTICE and the missing line; the sre.c sentence's "For any other use"
line dropped from NOTICE (or the status flipped back to pending) -> named.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import sys
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO / "tests" / "pythscribe" / "unicode"))
import _oracle as O  # noqa: E402

CRATE = REPO / "crates" / "pyths_sre"
LIB_RE = ("__init__.py", "_parser.py", "_compiler.py", "_constants.py", "_casefix.py")
SPDX = "Python-2.0.1"
PSF_LINE = "Copyright (c) 2001 Python Software Foundation; All Rights Reserved"
CNRI_LINE = "Copyright (c) 1995-2001 Corporation for National Research Initiatives; All Rights Reserved"
SECRET_LABS = "Copyright (c) 1997-2001 by Secret Labs AB."
SECTIONS = ("PYTHON SOFTWARE FOUNDATION LICENSE VERSION 2", "BEOPEN.COM LICENSE AGREEMENT FOR PYTHON 2.0",
            "CNRI LICENSE AGREEMENT FOR PYTHON 1.6.1", "CWI LICENSE AGREEMENT FOR PYTHON 0.9.0 THROUGH 1.2")
BEOPEN_RETAINED = "BeOpen Python License is retained in the Software, alone or in any derivative version"


def sha256(p: Path) -> str:
    """The sha256 of the LF-normalised content: the tag's bytes. The python.org Windows installer ships Lib/re with CRLF
    (the spec's recorded values, kept as `sha256_crlf`), python-build-standalone (the provisioned oracle) with LF; the
    content is the same file either way."""
    return hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def oracle_lib_re() -> Path:
    cmd = O.oracle("3.14")
    r = O.run_python(cmd, ["-c", "import re, os; print(os.path.dirname(re.__file__))"])
    assert r.returncode == 0, r.stderr
    return Path(r.stdout.strip())


def sre_c_sentence(crate: Path) -> list[str]:
    """The sre.c header's Secret Labs paragraph (copyright line through "other compatibility work."), comment markers
    stripped, one entry per line (blank lines kept): what NOTICE must carry verbatim."""
    text = (crate / "upstream" / "sre.c").read_text(encoding="utf-8", errors="replace")[:4000]
    lines = [re.sub(r"^\s*\*\s?", "", ln).strip() for ln in text.splitlines()]
    a = next(i for i, ln in enumerate(lines) if ln.startswith("Copyright (c) 1997-2001 by Secret Labs AB"))
    b = next(i for i, ln in enumerate(lines) if i > a and ln.endswith("other compatibility work."))
    return lines[a:b + 1]


def problems(crate: Path, lib_re: Path | None) -> list[str]:
    """Every V-S6 R1 finding over the crate directory `crate` (a copy, for the controls)."""
    out = []
    pins = tomllib.loads((crate / "UPSTREAM.toml").read_text(encoding="utf-8"))
    if pins["upstream"].get("spdx") != SPDX:
        out.append(f"UPSTREAM.toml spdx {pins['upstream'].get('spdx')!r} != {SPDX!r}")
    if pins["upstream"].get("tag") != "v3.14.7":
        out.append("UPSTREAM.toml tag != v3.14.7")
    for name, entry in pins["files"].items():
        p = crate / "upstream" / name
        if not p.is_file():
            out.append(f"upstream/{name} is missing")
            continue
        got = sha256(p)
        if got != entry["sha256"]:
            out.append(f"upstream/{name}: sha256 {got} != pinned {entry['sha256']}")
        if lib_re is not None and name in LIB_RE:
            og = sha256(lib_re / name)
            if og != entry["sha256"]:
                out.append(f"the oracle's Lib/re/{name}: sha256 {og} != pinned {entry['sha256']}")
    for name in LIB_RE + ("sre.c", "sre_lib.h", "sre_constants.h", "sre_targets.h", "LICENSE"):
        if name not in pins["files"]:
            out.append(f"UPSTREAM.toml pins no {name}")
    notice = (crate / "NOTICE").read_text(encoding="utf-8")
    license_text = (crate / "upstream" / "LICENSE").read_text(encoding="utf-8")
    if license_text not in notice:
        out.append("NOTICE does not carry the pinned LICENSE text verbatim")
    for s in SECTIONS:
        if s not in notice:
            out.append(f"NOTICE: missing stack section {s!r}")
    if BEOPEN_RETAINED not in " ".join(notice.split()):
        out.append("NOTICE: missing the BeOpen retention clause")
    for line in (PSF_LINE, CNRI_LINE, SECRET_LABS):
        # the header carries each line verbatim on ONE line (the LICENSE body wraps the CNRI notice)
        if not any(line in ln for ln in notice.splitlines()):
            out.append(f"NOTICE: missing the line {line!r}")
    if f"SPDX-License-Identifier: MIT AND {SPDX}" not in notice:
        out.append(f"NOTICE: missing `SPDX-License-Identifier: MIT AND {SPDX}`")
    if "Summary of changes" not in notice:
        out.append("NOTICE: missing the summary of changes (PSF clause 3)")
    # the user decision of 2026-10-29: NOTICE carries the sre.c header's Secret Labs / CNRI sentence VERBATIM (bound to
    # the vendored header, line by line), and UPSTREAM.toml records the escalation as resolved with that reference
    want = sre_c_sentence(crate)
    have = [ln.strip() for ln in notice.splitlines()]
    if not any(have[k:k + len(want)] == want for k in range(len(have))):
        out.append("NOTICE: missing the sre.c Secret Labs / CNRI sentence verbatim")
    up = pins["upstream"]
    if up.get("sre_c_secret_labs_status") != "resolved" or "2026-10-29" not in up.get("sre_c_secret_labs_decision", ""):
        out.append("UPSTREAM.toml: the sre.c Secret Labs sentence is not recorded as resolved (user decision 2026-10-29)")
    cargo = tomllib.loads((crate / "Cargo.toml").read_text(encoding="utf-8"))
    if cargo["package"].get("license") != f"MIT AND {SPDX}":
        out.append(f"Cargo.toml license {cargo['package'].get('license')!r} != 'MIT AND {SPDX}'")
    return out


def test_v_s6_hash_and_text_arms_green():
    assert problems(CRATE, oracle_lib_re()) == []


def test_v_s6_pins_match_the_spec_values():
    """requirements 4.5a's five Lib/re sha256s (pinned 2026-09-25 from the local python.org 3.14.7, CRLF bytes) are
    the committed `sha256_crlf` values; `sha256` (LF content) is what the vendored copy and any 3.14.7 oracle hash to."""
    pins = tomllib.loads((CRATE / "UPSTREAM.toml").read_text(encoding="utf-8"))["files"]
    assert pins["_parser.py"]["sha256_crlf"] == "015f98b5d25dccd79209deecd4499648b37e8d4d6bde8dadc9a9e613cb7cc5bf"
    assert pins["_compiler.py"]["sha256_crlf"] == "2adaca25db0cfe86285f30b4575677b6fca46bada911c29e29801414c6148289"
    assert pins["_constants.py"]["sha256_crlf"] == "4e6db98c59fec998d4145747536b3447c01d36e6f6e6bed18eb32682d81b3cf2"
    assert pins["_casefix.py"]["sha256_crlf"] == "b0dee234e5f8096fc9c1b035ec52d0b1b50cc1f3aea20b360b8be902e53ac752"
    assert pins["__init__.py"]["sha256_crlf"] == "5e285750c13fdf690a100379ec133d2038bb0f6c6e1b51206caf94e41288440b"
    for name in LIB_RE:
        lf = CRATE / "upstream" / name
        assert b"\r\n" not in lf.read_bytes(), f"{name} is vendored as LF"
        assert hashlib.sha256(lf.read_bytes()).hexdigest() == pins[name]["sha256"]


def _copy_crate(tmp_path: Path) -> Path:
    dst = tmp_path / "pyths_sre"
    shutil.copytree(CRATE, dst, ignore=shutil.ignore_patterns("target"))
    return dst


def test_c47a_one_byte_of_sre_lib_h_is_red(tmp_path):
    """CONTROL C-47 (a): one byte of `upstream/sre_lib.h` changed -> V-S6 names `sre_lib.h` and both sha256s."""
    crate = _copy_crate(tmp_path)
    p = crate / "upstream" / "sre_lib.h"
    b = bytearray(p.read_bytes())
    b[100] ^= 0x01
    p.write_bytes(bytes(b))
    pinned = tomllib.loads((crate / "UPSTREAM.toml").read_text(encoding="utf-8"))["files"]["sre_lib.h"]["sha256"]
    out = problems(crate, None)
    assert out == [f"upstream/sre_lib.h: sha256 {sha256(p)} != pinned {pinned}"], out


def test_c47d_cnri_line_dropped_from_notice_is_red(tmp_path):
    """CONTROL C-47 (d): the CNRI copyright line dropped from NOTICE's header -> names NOTICE and the missing line
    (the LICENSE body wraps that notice over two lines, so only the header carries it whole)."""
    crate = _copy_crate(tmp_path)
    n = crate / "NOTICE"
    text = n.read_text(encoding="utf-8")
    lines = [ln for ln in text.splitlines(keepends=True) if CNRI_LINE not in ln]
    assert len(lines) == len(text.splitlines()) - 1
    n.write_text("".join(lines), encoding="utf-8")
    out = problems(crate, None)
    assert out == [f"NOTICE: missing the line {CNRI_LINE!r}"], out


def test_sre_c_secret_labs_sentence_is_recorded_and_resolved():
    """requirements 4.5a: the sre.c header's "For any other use, please contact Secret Labs AB" sentence, read at the
    pinned tag, is recorded (UPSTREAM.toml), and the escalation is RESOLVED by the user decision of 2026-10-29 (plan
    v0.2.10 section 9: covered by CPython's PSF licence stack; NOTICE carries it verbatim -- checked in `problems`)."""
    header = (CRATE / "upstream" / "sre.c").read_text(encoding="utf-8", errors="replace")[:3000]
    pins = tomllib.loads((CRATE / "UPSTREAM.toml").read_text(encoding="utf-8"))["upstream"]
    assert ("For any other use, please contact Secret Labs" in " ".join(header.split())) == pins["sre_c_secret_labs_sentence"]
    assert pins["sre_c_secret_labs_status"] == "resolved" and "v0.2.10_plan.md section 9" in pins["sre_c_secret_labs_decision"]
    assert sre_c_sentence(CRATE)[2:5] == ["This version of the SRE library can be redistributed under CNRI's",
                                         "Python 1.6 license.  For any other use, please contact Secret Labs",
                                         "AB (info@pythonware.com)."]
    assert os.path.isfile(CRATE / "imports.txt")


def test_sre_c_sentence_dropped_from_notice_is_red(tmp_path):
    """CONTROL (the 2026-10-29 decision's NOTICE arm): the "For any other use" line dropped from NOTICE's verbatim
    copy -> V-S6 names the missing sentence; the status flipped back to pending -> V-S6 names UPSTREAM.toml."""
    crate = _copy_crate(tmp_path)
    n = crate / "NOTICE"
    text = n.read_text(encoding="utf-8")
    lines = [ln for ln in text.splitlines(keepends=True) if "For any other use, please contact Secret Labs" not in ln]
    assert len(lines) == len(text.splitlines()) - 1
    n.write_text("".join(lines), encoding="utf-8")
    assert problems(crate, None) == ["NOTICE: missing the sre.c Secret Labs / CNRI sentence verbatim"]
    n.write_text(text, encoding="utf-8")
    u = crate / "UPSTREAM.toml"
    u.write_text(u.read_text(encoding="utf-8").replace('sre_c_secret_labs_status = "resolved"',
                                                      'sre_c_secret_labs_status = "pending"'), encoding="utf-8")
    assert problems(crate, None) == ["UPSTREAM.toml: the sre.c Secret Labs sentence is not recorded as resolved "
                                     "(user decision 2026-10-29)"]
