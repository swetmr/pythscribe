#!/usr/bin/env python3
"""Generate third_party/ -- the per-target third-party licence inventory of the `pyths` compiler
binary the pip wheel bundles (spec 13-09-26, M5; requirements §5.7).

    python scripts/gen_third_party_notices.py            # (re)generate third_party/ from Cargo.lock
    python scripts/gen_third_party_notices.py --check    # RED unless a fresh generation == committed

Two INDEPENDENT sources feed it, so neither can silently drop a crate:

  * `cargo metadata --filter-platform <triple>` per release target (pythscribe/build/_native.py
    ::TRIPLE_TO_TAG, the ONE authority for the 5 targets) -> the NORMAL-dependency closure of
    `pyths_cli` minus the workspace crates = the crates linked into B_t for that target.
  * `cargo about generate --format json` (about.toml: the licence allowlist, dev/build deps
    ignored, the same 5 targets, no clearlydefined) -> the licence TEXTS, grouped by distinct text
    (an MIT text with a different copyright line is its own notice), each with its `used_by` crates.

Every crate in every target's closure MUST map to >= 1 notice text, or the generator exits RED --
a crate whose licence file cargo-about could not find is a missing notice, never a silent gap. The
output is deterministic (sorted, LF, no machine paths) so `--check` can diff it byte-for-byte:

  third_party/inventory.json          schema 1: cargo_lock_sha256 (LF-normalized), per-target crate
                                      lists with their notice files, every notice's sha256
  third_party/notices/NNN_<id>.txt    the licence texts, one file per distinct text (<id>: the licence id of a
                                      crate text, the component of a blob row; <= NOTICE_NAME_MAX chars)
  third_party/THIRD_PARTY_NOTICES.md  the human-readable inventory (crate table + every text)
  third_party/README.md               what this directory is and how it is regenerated

The directory is COMMITTED and its licence texts (never the vendored C sources) are shipped by pyproject's
`license-files` into every wheel's `.dist-info/licenses/third_party/`; scripts/verify_wheel_license.py binds it to Cargo.lock (sha) and,
with --check-closure, to the live `cargo metadata` closure. Release-time requirement: cargo-about
(`cargo install cargo-about --locked --features cli`, pinned below) + `cargo fetch` before the
`--offline` generation; regenerate whenever Cargo.lock changes (the sha gate is RED until you do).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pythscribe.build._native import TRIPLE_TO_TAG  # noqa: E402

ROOT_CRATE = "pyths_cli"
OUT_DIR = ROOT / "third_party"
ABOUT_TOML = ROOT / "about.toml"
CARGO_ABOUT_VERSION = "0.9.2"  # the pinned generator; `cargo install cargo-about@0.9.2 --locked --features cli`
SCHEMA = 1
INSTALL_HINT = f"cargo install cargo-about@{CARGO_ABOUT_VERSION} --locked --features cli   # then: cargo fetch"
NOTICE_FILE = re.compile(r"^\d{3}_[A-Za-z0-9.+-]+\.txt$")
# Windows MAX_PATH (user decision 2026-10-29, plan/v0.2.10_plan.md §9 "Shorten notice names"): every notice
# ships at <dist-info>/licenses/third_party/notices/<name>, and pip's editable/sdist build writes that tree
# under a ~190-char %TEMP% wheel-cache root, so the 50-char `902_compiler-rt-Apache-2.0-WITH-LLVM-exception.txt`
# broke `pip install -e` on a LongPathsEnabled=0 host. The name is an ID only -- `NNN_<stem>.txt`, the stem a
# component (blob rows) or the licence id (crate texts, one file per distinct text); the full licence expression
# stays INSIDE the file and in inventory.json / THIRD_PARTY_NOTICES.md. Capped by construction here, the ONE
# place a notice name is made; the packaged-path budget is tests/pythscribe/test_wheel_m5.py (path budget).
NOTICE_NAME_MAX = 32


def notice_filename(number: int, stem: str) -> str:
    """THE notice file name: `NNN_<slug(stem)>.txt`, at most NOTICE_NAME_MAX chars. The numeric prefix alone
    keeps names unique (it is the stable ordinal), so a stem too long for the cap is cut (a pure function of
    the stem: the same input always yields the same name), never the prefix."""
    if not 0 <= number <= 999:
        raise SystemExit(f"gen_third_party_notices: notice number {number} does not fit the NNN_ prefix")
    head, tail = f"{number:03d}_", ".txt"
    slug = _slug(stem)[: NOTICE_NAME_MAX - len(head) - len(tail)].rstrip("-.") or "notice"
    fname = head + slug + tail
    if not NOTICE_FILE.match(fname) or len(fname) > NOTICE_NAME_MAX:  # a SystemExit, not an assert: -O keeps it
        raise SystemExit(f"gen_third_party_notices: bad notice file name {fname!r}")
    return fname


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def cargo_lock_sha256(lock: Path = ROOT / "Cargo.lock") -> str:
    """LF-normalized: a Windows autocrlf checkout and a Linux checkout hash identically."""
    return sha256_bytes(lock.read_bytes().replace(b"\r\n", b"\n"))


def _run(cmd: list[str], *, cwd: Path = ROOT) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)


def closure_for_target(triple: str) -> list[dict]:
    """The normal-dependency closure of ROOT_CRATE for `triple`, third-party only, sorted."""
    p = _run(["cargo", "metadata", "--format-version", "1", "--locked", "--offline", "--filter-platform", triple,
              "--manifest-path", str(ROOT / "Cargo.toml")])
    if p.returncode != 0:
        raise SystemExit(f"gen_third_party_notices: cargo metadata failed for {triple}:\n{p.stderr[-2000:]}")
    md = json.loads(p.stdout)
    packages = {pk["id"]: pk for pk in md["packages"]}
    workspace = set(md["workspace_members"])
    nodes = {n["id"]: n for n in md["resolve"]["nodes"]}
    roots = [pk["id"] for pk in md["packages"] if pk["name"] == ROOT_CRATE and pk["id"] in workspace]
    if len(roots) != 1:
        raise SystemExit(f"gen_third_party_notices: expected exactly one workspace {ROOT_CRATE}, found {roots}")
    seen: set[str] = set()
    stack = [roots[0]]
    while stack:
        pid = stack.pop()
        if pid in seen:
            continue
        seen.add(pid)
        for dep in nodes[pid]["deps"]:
            if any(k["kind"] is None for k in dep["dep_kinds"]):  # normal deps only (proc-macros included)
                stack.append(dep["pkg"])
    third = [packages[pid] for pid in seen if pid not in workspace]
    out = []
    for pk in third:
        if not pk.get("license") and not pk.get("license_file"):
            raise SystemExit(f"gen_third_party_notices: {pk['name']} {pk['version']} declares no licence (neither `license` nor `license-file`)")
        out.append({"name": pk["name"], "version": pk["version"], "license": pk.get("license") or f"(license-file: {pk['license_file']})",
                    "repository": pk.get("repository") or ""})
    return sorted(out, key=lambda c: (c["name"], c["version"]))


def cargo_about_available() -> str | None:
    p = _run(["cargo", "about", "--version"])
    if p.returncode != 0:
        return None
    return p.stdout.strip() or p.stderr.strip()


def cargo_about_licenses() -> list[dict]:
    """[{id, name, text, crates: [(name, version), ...]}] from cargo-about's JSON, texts LF-normalized."""
    ver = cargo_about_available()
    if ver is None:
        raise SystemExit(f"gen_third_party_notices: cargo-about is not installed (release-time requirement):\n  {INSTALL_HINT}")
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "about.json"
        p = _run(["cargo", "about", "generate", "--format", "json", "-c", str(ABOUT_TOML), "-m",
                  str(ROOT / "crates" / ROOT_CRATE / "Cargo.toml"), "--offline", "--locked", "-o", str(out)])
        if p.returncode != 0 or not out.is_file():
            raise SystemExit(f"gen_third_party_notices: cargo about generate failed ({ver}); run `cargo fetch` first?\n{p.stderr[-3000:]}")
        j = json.loads(out.read_text(encoding="utf-8"))
    licenses = []
    for lic in j["licenses"]:
        text = lic["text"].replace("\r\n", "\n").rstrip() + "\n"
        crates = sorted({(u["crate"]["name"], u["crate"]["version"]) for u in lic["used_by"]})
        licenses.append({"id": lic["id"], "name": lic["name"], "text": text, "crates": crates})
    return licenses


def _slug(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9.+-]+", "-", s)


def build_inventory(targets: dict[str, list[dict]], licenses: list[dict], lock_sha: str, about_version: str) -> tuple[dict, dict[str, str]]:
    """(inventory.json object, {notice file name: text}); RED if any closure crate has no notice."""
    ordered = sorted(licenses, key=lambda l: (l["id"], sha256_bytes(l["text"].encode("utf-8"))))
    files: dict[str, str] = {}
    notices: dict[str, dict] = {}
    crate_notices: dict[str, list[str]] = {}
    for i, lic in enumerate(ordered, 1):
        fname = notice_filename(i, lic["id"])
        files[fname] = lic["text"]
        keys = [f"{n}@{v}" for n, v in lic["crates"]]
        notices[fname] = {"license_id": lic["id"], "license_name": lic["name"], "sha256": sha256_bytes(lic["text"].encode("utf-8")), "crates": keys}
        for k in keys:
            crate_notices.setdefault(k, []).append(fname)
    missing = []
    inv_targets: dict[str, list[dict]] = {}
    for triple, crates in targets.items():
        rows = []
        for c in crates:
            key = f"{c['name']}@{c['version']}"
            n = crate_notices.get(key, [])
            if not n:
                missing.append(f"{triple}: {key} ({c['license']})")
            rows.append({**c, "notices": n})
        inv_targets[triple] = rows
    if missing:
        raise SystemExit("gen_third_party_notices: RED -- crates linked into the binary with NO licence notice text "
                         "(cargo-about found no licence file; fix the allowlist in about.toml or add a clarification):\n  " + "\n  ".join(missing))
    inventory = {
        "schema": SCHEMA,
        "generator": "scripts/gen_third_party_notices.py",
        "cargo_about": about_version,
        "root_crate": ROOT_CRATE,
        "cargo_lock_sha256": lock_sha,
        "wheel_tags": dict(TRIPLE_TO_TAG),
        "targets": inv_targets,
        "notices": notices,
    }
    return inventory, files


# #534 (requirements §4.7): the SECOND input -- the CORE-MATH blob embedded in the binary (and spliced
# into every emitted module that uses a routine). Its components come from the blob's own symbols through
# the ONE attribution authority `third_party/vendored.json` (scripts/crm/crm_notices.py), never from
# vendored.json alone: a component deleted from it leaves its blob symbols unattributed -> RED (NC-C3).
CRM_NOTICE_BASE = 900


def add_crm_blob(inv: dict, files: dict[str, str]) -> None:
    sys.path.insert(0, str(ROOT / "scripts" / "crm"))
    import crm_notices  # noqa: E402

    present = crm_notices.present_components()
    owed = {c["name"] for c in crm_notices.owed_components()}  # RED (never a skip) when an owed notice is missing
    rows = []
    for i, c in enumerate(present):  # the numbering keeps the present-component order (stable file names)
        if c["name"] not in owed:
            continue  # first-party (the shim, pyths_ucd): no third-party notice
        text = (ROOT / c["notice_files"][0]).read_text(encoding="utf-8")
        lines = crm_notices.component_copyright_lines(c) if c.get("notice_required_in_object_form") else []
        body = ("\n".join(lines) + "\n\n" if lines else "") + text
        fname = notice_filename(CRM_NOTICE_BASE + i, c["name"])  # the component id only; its licence is in the file + index
        files[fname] = body
        inv["notices"][fname] = {"license_id": c["licence"], "license_name": c["licence"],
                                 "sha256": sha256_bytes(body.encode("utf-8")), "crates": [f"blob:{c['name']}@{c['pin']}"]}
        rows.append({"component": c["name"], "licence": c["licence"], "pin": c["pin"], "upstream": c["upstream"],
                     "notice_required_in_object_form": c["notice_required_in_object_form"],
                     "copyright_lines": lines, "notice": fname, "symbols": len(c.get("symbols", []))})
    inv["vendored_blob"] = rows


README = """# third_party/ -- licence notices of the bundled `pyths` compiler binary

GENERATED by `scripts/gen_third_party_notices.py` from `Cargo.lock` (via `cargo metadata` per release
target + `cargo about`, config `about.toml`). Do not edit by hand; regenerate whenever `Cargo.lock`
changes -- `inventory.json` records the (LF-normalized) sha256 of the `Cargo.lock` it was generated
from and `scripts/verify_wheel_license.py` / `tests/pythscribe/test_wheel_m5.py` are RED until the
two agree.

The licence texts of this directory ship in EVERY `pythscribe` wheel at `.dist-info/licenses/third_party/`
(pyproject `license-files`: the files below, `vendored.json` and each vendored component's LICENSE /
COPYRIGHT / PROVENANCE file). The vendored C sources (core-math, musl, compiler-rt) stay in the repository
and the sdist only; their licence texts and copyright lines are in `notices/9NN_<component>.txt`. The pip
package itself is MIT; the bundled compiler `pythscribe/_bin/pyths[.exe]` is FSL-1.1-ALv2 and statically
links the crates inventoried here under their own licences.

* `inventory.json` -- per release target, every third-party crate linked into the binary (name,
  version, declared licence expression, repository) and the notice file(s) covering it; every
  notice file's sha256.
* `notices/NNN_<licence-id>.txt` -- the licence texts, one file per DISTINCT text (an MIT text with
  its own copyright line is its own notice); `notices/9NN_<component>.txt` -- one per vendored blob
  component (its licence is named inside the file and in the tables). The names are short IDs
  (<= 32 chars) so the wheel's licence tree stays within the Windows MAX_PATH limit.
* `THIRD_PARTY_NOTICES.md` -- the same inventory rendered for humans.

Regenerate: `cargo install cargo-about@{ver} --locked --features cli && cargo fetch &&
python scripts/gen_third_party_notices.py`; check freshness without writing: `--check`.
""".replace("{ver}", CARGO_ABOUT_VERSION)


def render_markdown(inv: dict, files: dict[str, str]) -> str:
    tags = inv["wheel_tags"]
    union: dict[str, dict] = {}
    for triple, rows in inv["targets"].items():
        for r in rows:
            u = union.setdefault(f"{r['name']}@{r['version']}", {**r, "targets": []})
            u["targets"].append(tags[triple])
    lines = ["# Third-party notices -- the `pyths` compiler binary bundled in the `pythscribe` wheel", "",
             "GENERATED by `scripts/gen_third_party_notices.py`; do not edit. The crates below are statically linked",
             "into `pythscribe/_bin/pyths[.exe]` (per release target). Each is used under the licence named in its",
             "`licence` column; the corresponding texts follow. The `pythscribe` Python package is MIT; the compiler",
             "binary itself is FSL-1.1-ALv2 (`LICENSE.md`); see `pythscribe/LICENSES-MAP.md`.", "",
             f"Generated from `Cargo.lock` sha256 (LF) `{inv['cargo_lock_sha256']}` with cargo-about {inv['cargo_about']}.", "",
             "## Crates", "", "| crate | version | licence (declared) | wheels | notice file(s) |", "|---|---|---|---|---|"]
    for key in sorted(union):
        u = union[key]
        lines.append(f"| {u['name']} | {u['version']} | {u['license']} | {', '.join(sorted(u['targets']))} | {', '.join(u['notices'])} |")
    vb = inv.get("vendored_blob", [])
    if vb:
        lines += ["", "## Vendored sources compiled into the embedded WebAssembly blob (#534 CORE-MATH, MU2 `pyths_ucd`)", "",
                  "The compiler binary embeds a WebAssembly blob compiled from these sources (the Rust `core` /",
                  "`compiler_builtins` rows: the prebuilt objects of the pinned rustc that the `pyths_ucd` unit links).",
                  "It splices the CORE-MATH routines a program uses into every emitted module that uses one (that module",
                  "then carries the `pythscribe.notices` custom section with the copyright lines and MIT texts of the",
                  "components those routines are compiled from); the `pyths_ucd` unit is embedded, not spliced.", "",
                  "| component | licence | pin | notice file | notice owed in object form |", "|---|---|---|---|---|"]
        for r in vb:
            owed = "yes" if r["notice_required_in_object_form"] else "no (LLVM exception)"
            lines.append(f"| {r['component']} | {r['licence']} | {r['pin']} | {r['notice']} | {owed} |")
        for r in vb:
            if r["copyright_lines"]:
                lines += ["", f"Copyright lines of the vendored {r['component']} files (verbatim):", ""]
                lines += [f"- {ln}" for ln in r["copyright_lines"]]
    lines += ["", "## Notices", ""]
    for fname in sorted(files):
        n = inv["notices"][fname]
        lines += [f"### {fname} -- {n['license_name']} ({n['license_id']})", "",
                  "Used by: " + ", ".join(n["crates"]), "", "```text", files[fname].rstrip("\n"), "```", ""]
    return "\n".join(lines) + "\n"


def generate(out_dir: Path) -> dict:
    lock_sha = cargo_lock_sha256()
    about_version = cargo_about_available()
    if about_version is None:
        raise SystemExit(f"gen_third_party_notices: cargo-about is not installed (release-time requirement):\n  {INSTALL_HINT}")
    targets = {triple: closure_for_target(triple) for triple in TRIPLE_TO_TAG}
    inv, files = build_inventory(targets, cargo_about_licenses(), lock_sha, about_version)
    add_crm_blob(inv, files)
    # #534: third_party/ also holds the VENDORED blob sources (core-math/, musl/, compiler-rt/,
    # vendored.json); only the GENERATED paths are replaced, never the whole directory.
    out_dir.mkdir(parents=True, exist_ok=True)
    if (out_dir / "notices").exists():
        shutil.rmtree(out_dir / "notices")
    (out_dir / "notices").mkdir(parents=True)
    for fname, text in files.items():
        (out_dir / "notices" / fname).write_bytes(text.encode("utf-8"))
    (out_dir / "inventory.json").write_bytes((json.dumps(inv, indent=2, sort_keys=False) + "\n").encode("utf-8"))
    (out_dir / "THIRD_PARTY_NOTICES.md").write_bytes(render_markdown(inv, files).encode("utf-8"))
    (out_dir / "README.md").write_bytes(README.encode("utf-8"))
    return inv


GENERATED_FILES = ("inventory.json", "THIRD_PARTY_NOTICES.md", "README.md")


def tree(d: Path) -> dict[str, bytes]:
    """The GENERATED part of `d` only (#534: the vendored blob sources live beside it)."""
    out = {f: (d / f).read_bytes() for f in GENERATED_FILES if (d / f).is_file()}
    if (d / "notices").is_dir():
        out.update({p.relative_to(d).as_posix(): p.read_bytes() for p in sorted((d / "notices").rglob("*")) if p.is_file()})
    return out


def check(out_dir: Path) -> list[str]:
    """RED lines: a fresh generation differs from the committed directory."""
    with tempfile.TemporaryDirectory() as td:
        fresh = Path(td) / "third_party"
        generate(fresh)
        want, have = tree(fresh), tree(out_dir) if out_dir.is_dir() else {}
    problems = [f"missing in {out_dir.name}/: {k}" for k in want if k not in have]
    problems += [f"stale extra in {out_dir.name}/: {k}" for k in have if k not in want]
    problems += [f"differs: {k}" for k in want if k in have and want[k] != have[k]]
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", default=str(OUT_DIR), help="output directory (default: third_party/)")
    ap.add_argument("--check", action="store_true", help="regenerate to a temp dir and diff against --out; RED on any difference")
    ns = ap.parse_args(argv)
    out = Path(ns.out)
    if ns.check:
        problems = check(out)
        if problems:
            print(f"gen_third_party_notices --check: RED ({len(problems)}):", file=sys.stderr)
            for p in problems:
                print(f"  {p}", file=sys.stderr)
            return 1
        print(f"gen_third_party_notices --check: OK -> {out} is a fresh generation of Cargo.lock {cargo_lock_sha256()[:12]}")
        return 0
    inv = generate(out)
    n_crates = {t: len(rows) for t, rows in inv["targets"].items()}
    print(f"gen_third_party_notices: wrote {out} -> {len(inv['notices'])} notice texts; crates per target {n_crates}; "
          f"Cargo.lock {inv['cargo_lock_sha256'][:12]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
