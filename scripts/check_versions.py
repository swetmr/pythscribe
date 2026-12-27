#!/usr/bin/env python3
"""Version-drift guard (run in CI + before a release tag). Two invariants:

1. The COMPILER-tracked group all equals the Cargo workspace version (the canonical committed
   source): every package.json + its @pythscribe/cli-* pins + the lockfile + the pip package's
   `pythscribe/_pin.py COMPILER_VERSION`. A stale `_pin` means the shipped pip runtime pins a
   compiler version the released `pyths` no longer reports, so compile-on-first-call silently
   falls back -- the B1 blocker. Catches a manual bump that missed a file BEFORE a release run
   wastes CI on the resulting npm EPUBLISHCONFLICT (the 0.2.1 platform-template drift).

2. The pip package's own distribution version agrees with itself: `pyproject.toml` version ==
   `pythscribe/__init__.__version__`. These MAY lead the compiler version during development
   (e.g. a `0.2.5a0` pre-release while the compiler is still 0.2.4); `set_version.py` unifies
   everything at release, and the publish workflow gates `tag == pyproject version`.

    python scripts/check_versions.py
    python scripts/check_versions.py --all [--pyths <bin>]

`--all` (release prep): EVERY declaration of the release version must be the Cargo workspace version, the pip
package's included (no lead), and the files read are listed. On top of (1) and (2) it reads: every workspace crate's
`Cargo.toml` (`version.workspace = true` or the same version), the workspace members' `Cargo.lock` entries, the two
payloads vendored into the wheel (`pythscribe/_runtime/pyths-runtime/package.json`,
`pythscribe/_web/create-pyths-app/package.json`), the compiler version every committed prebuilt artifact
(`**/__pythscribe__/*/manifest.json`) was built with, and, with `--pyths`, the `pyths --version` of a built binary.
Versioned on their own and not read: `editors/vscode` (the editor extension), `pythscribe/gradio/wasm_function`
(the custom component), `fuzz/` (unpublished), and the private test / example harness packages.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent.parent
PKG_JSON = [
    "runtime/package.json",
    "npm/pythscribe/package.json",
    "npm/@pythscribe/cli-win32-x64/package.json",
    "npm/@pythscribe/cli-linux-x64/package.json",
    "npm/@pythscribe/cli-linux-arm64/package.json",
    "npm/@pythscribe/cli-darwin-x64/package.json",
    "npm/@pythscribe/cli-darwin-arm64/package.json",
    "packages/create-pyths-app/package.json",
    "packages/next-plugin-pyths/package.json",
    "packages/vite-plugin-pyths/package.json",
]


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def _match1(rel: str, pattern: str) -> str:
    m = re.search(pattern, _read(rel), flags=re.M)
    return m.group(1) if m else "(not found)"


def main() -> int:
    cargo = re.search(r'^version = "([^"]+)"', _read("Cargo.toml"), flags=re.M)
    if not cargo:
        print("check_versions: could not find the workspace version in Cargo.toml", file=sys.stderr)
        return 1
    expected = cargo.group(1)

    # (1) the Cargo-tracked group
    seen: list[tuple[str, str]] = [("Cargo.toml", expected)]
    for rel in PKG_JSON:
        j = json.loads(_read(rel))
        seen.append((rel, j.get("version", "(missing)")))
        for k, v in (j.get("optionalDependencies") or {}).items():
            if k.startswith("@pythscribe/cli-"):
                seen.append((f"{rel} -> {k}", v))
        # the caret-pinned intra-distribution deps set_version.py keeps in lockstep (^expected)
        for section in ("dependencies", "devDependencies"):
            for k, v in (j.get(section) or {}).items():
                if k in ("pyths-runtime", "vite-plugin-pyths", "next-plugin-pyths"):
                    seen.append((f"{rel} -> {k}", v.lstrip("^")))
    lf = re.search(r'"version": "([^"]+)"', _read("npm/pythscribe/package-lock.json"))
    # #482 V4: an unparseable lockfile is DRIFT, never a silently-skipped location.
    seen.append(("npm/pythscribe/package-lock.json", lf.group(1) if lf else "(not found)"))
    seen.append(("pythscribe/_pin.py COMPILER_VERSION", _match1("pythscribe/_pin.py", r'COMPILER_VERSION = "([^"]+)"')))

    drift = [(loc, v) for loc, v in seen if v != expected]
    if drift:
        print(f"Version DRIFT -- these disagree with Cargo.toml ({expected}):", file=sys.stderr)
        for loc, v in drift:
            print(f"  {loc} = {v}", file=sys.stderr)
        print(f"\nFix with:  python scripts/set_version.py {expected}", file=sys.stderr)
        return 1

    # (2) the pip package's own distribution version agrees with itself (may lead Cargo in dev)
    pyproj = _match1("pyproject.toml", r'^version = "([^"]+)"')
    dunder = _match1("pythscribe/__init__.py", r'__version__ = "([^"]+)"')
    if pyproj != dunder:
        print(f"pip-version drift: pyproject.toml ({pyproj}) != pythscribe/__init__.__version__ ({dunder})",
              file=sys.stderr)
        print(f"\nFix with:  python scripts/set_version.py {pyproj}", file=sys.stderr)
        return 1

    print(f"OK: {len(seen)} compiler-tracked locations == {expected}; "
          f"pip package version {pyproj} (pyproject == __version__).")
    return 0


# ================================================================================================
# THE ONE enumeration of the release-version declarations, derived from the tree's structure (`--all` reads it
# through `structural_declarations`; `set_version.py` writes the lockfiles through `write_lockfiles`).
#
# Nothing here is a list of file paths. The tracked files (`git ls-files`) are read by kind:
#
# - every `package.json`: a manifest is LOCKSTEP (its `version` is the release version) unless it is `"private": true`
#   (a test / example harness, never published) or named in INDEPENDENT below (published on its own cadence, with
#   the rule stated there). The PythScribe package NAMES are the names of the lockstep manifests, so a new published
#   package joins the set by existing.
# - every dependency spec (`dependencies`, `devDependencies`, `optionalDependencies`, `peerDependencies`) in any
#   manifest or lockfile entry that names a PythScribe package: `V`, `^V` or `~V`, or a `file:` link (the link's
#   target is a manifest of its own, read as one).
# - every `package-lock.json`: its root `version` and `packages[""]` entry mirror the sibling manifest's version
#   (whatever rule that manifest follows); every other `packages{}` entry that names a PythScribe package records the
#   release version, unless it is a `"link": true` entry (a pointer to a path whose own entry is read).
# - every `Cargo.toml`: a workspace member has `version.workspace = true` or the release version; a crate outside the
#   workspace must be `publish = false` (never released); every local `[[package]]` of `Cargo.lock` (no `source`)
#   records the release version; a nested `Cargo.lock` mirrors its sibling `Cargo.toml`.
# - every `pyproject.toml`: the root one is the pip package (the release version); any other is LOCKSTEP unless named
#   in INDEPENDENT.
# - the runtime / CLI strings: `pythscribe/__init__.py __version__`, `pythscribe/_pin.py COMPILER_VERSION`, the
#   compiler stamp of every tracked prebuilt artifact (`**/__pythscribe__/*/manifest.json`), and, given a binary,
#   `pyths --version`.
#
# The release version is the Cargo workspace version (`[workspace.package] version` of the root `Cargo.toml`).

# Published on their own cadence; each is checked against its own stated rule, never the release version.
INDEPENDENT = {
    "pyths-lang": "the VS Code extension (editors/vscode): marketplace releases on its own cadence; its lockfile "
                  "mirrors its manifest",
    "gradio_wasmfunction": "the Gradio custom component (pythscribe/gradio/wasm_function): vendored into the pip "
                           "wheel, never published alone; its frontend lockfile mirrors its frontend manifest",
}
DEP_SECTIONS = ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies")
SEMVER = r"\d+\.\d+\.\d+(?:[-+][\w.]+)?"


@dataclass(frozen=True)
class Decl:
    location: str  # file plus the entry within it
    value: str     # what the file declares
    expected: str  # what the rule requires
    rule: str      # "release" | "mirror" | "spec" | "independent: ..." | "unpublished"

    @property
    def wanted(self) -> str:
        return f"{self.expected}, ^{self.expected}, ~{self.expected} or a file: link" if self.rule == "spec" else self.expected

    @property
    def ok(self) -> bool:
        if self.rule == "spec":
            return self.value.startswith("file:") or self.value in (self.expected, "^" + self.expected,
                                                                      "~" + self.expected)
        return self.value == self.expected


def tracked(root: Path) -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True, check=True).stdout
    return sorted(p for p in out.decode("utf-8").split("\0") if p and "node_modules/" not in p)


def _name(path: str) -> str:
    return PurePosixPath(path).name


def release_version(root: Path) -> str:
    m = re.search(r'^\[workspace\.package\][^\[]*?^version = "([^"]+)"', (root / "Cargo.toml").read_text(
        encoding="utf-8"), flags=re.M | re.S)
    if not m:
        raise SystemExit("check_versions: no [workspace.package] version in Cargo.toml")
    return m.group(1)


class Tree:
    """The tracked manifests of one checkout, read once."""

    def __init__(self, root: Path = ROOT):
        self.root = root
        self.files = tracked(root)
        self.read: list[str] = []
        self.version = release_version(root)
        self._json: dict[str, dict] = {}
        self.manifests = [p for p in self.files if _name(p) == "package.json"]
        self.lockfiles = [p for p in self.files if _name(p) == "package-lock.json"]
        self.names = {self.json(p).get("name") for p in self.manifests if self.manifest_rule(p) == "release"} - {None}

    def text(self, rel: str) -> str:
        if rel not in self.read:
            self.read.append(rel)
        return (self.root / rel).read_text(encoding="utf-8")

    def json(self, rel: str) -> dict:
        if rel not in self._json:
            self._json[rel] = json.loads(self.text(rel))
        return self._json[rel]

    def manifest_rule(self, rel: str) -> str:
        j = self.json(rel)
        if j.get("private") is True:
            return "private"
        if j.get("name") in INDEPENDENT:
            return "independent: " + INDEPENDENT[j["name"]]
        return "release"

    def is_ours(self, name: str | None) -> bool:
        return bool(name) and name in self.names


def _specs(tree: Tree, where: str, entry: dict) -> list[Decl]:
    out = []
    for section in DEP_SECTIONS:
        for k, v in (entry.get(section) or {}).items():
            if tree.is_ours(k):
                out.append(Decl(f"{where} {section}.{k}", v, tree.version, "spec"))
    return out


def structural_declarations(root: Path = ROOT, pyths: list[str] | None = None) -> tuple[Tree, list[Decl]]:
    tree = Tree(root)
    V = tree.version
    decls: list[Decl] = []
    # npm manifests
    for rel in tree.manifests:
        j, rule = tree.json(rel), tree.manifest_rule(rel)
        if rule == "release":
            decls.append(Decl(f"{rel} version", j.get("version", "(missing)"), V, "release"))
        elif rule.startswith("independent"):
            decls.append(Decl(f"{rel} version ({j['name']}, independent)", j.get("version", "(missing)"),
                              j.get("version", "(missing)"), rule))
        decls += _specs(tree, rel, j)
    # npm lockfiles
    for rel in tree.lockfiles:
        lock = tree.json(rel)
        sib = str(PurePosixPath(rel).parent / "package.json")
        mirror = tree.json(sib).get("version", "(no version)") if sib in tree.manifests else "(no sibling manifest)"
        decls.append(Decl(f"{rel} version", lock.get("version", "(no version)"), mirror, "mirror"))
        for key, e in (lock.get("packages") or {}).items():
            where = f"{rel} packages[{key!r}]"
            if key == "":
                decls.append(Decl(f"{where}.version", e.get("version", "(no version)"), mirror, "mirror"))
            else:
                name = e.get("name") or key.rsplit("node_modules/", 1)[-1]
                if tree.is_ours(name) and not e.get("link"):
                    decls.append(Decl(f"{where}.version", e.get("version", "(missing)"), V, "release"))
            decls += _specs(tree, where, e)
        if "dependencies" in lock:  # lockfileVersion 1: an unread tree is drift, never skipped
            decls.append(Decl(f"{rel} lockfileVersion", str(lock.get("lockfileVersion")), "3", "mirror"))
    # Cargo
    ws = tree.text("Cargo.toml")
    members = re.search(r"^members\s*=\s*\[(.*?)\]", ws, flags=re.M | re.S)
    member_dirs = set(re.findall(r'"([^"]+)"', members.group(1))) if members else set()
    local_names = []
    for rel in (p for p in tree.files if _name(p) == "Cargo.toml" and p != "Cargo.toml"):
        t = tree.text(rel)
        name = re.search(r'^name = "([^"]+)"', t, flags=re.M)
        name = name.group(1) if name else rel
        crate_dir = str(PurePosixPath(rel).parent)
        if crate_dir in member_dirs:
            local_names.append(name)
            if re.search(r"^version\.workspace = true", t, flags=re.M):
                decls.append(Decl(f"{rel} version.workspace", V, V, "release"))
            else:
                m = re.search(r'^version = "([^"]+)"', t, flags=re.M)
                decls.append(Decl(f"{rel} version", m.group(1) if m else "(missing)", V, "release"))
        else:
            unpublished = bool(re.search(r"^publish = false", t, flags=re.M))
            decls.append(Decl(f"{rel} publish (outside the workspace)", "false" if unpublished else "(published)",
                              "false", "unpublished"))
    missing = sorted(member_dirs - {str(PurePosixPath(p).parent) for p in tree.files if _name(p) == "Cargo.toml"})
    for d in missing:
        decls.append(Decl(f"Cargo.toml members {d!r}", "(no Cargo.toml)", "a crate", "release"))
    cl = tree.text("Cargo.lock")
    for block in re.split(r"^\[\[package\]\]\s*$", cl, flags=re.M)[1:]:
        if re.search(r"^source = ", block, flags=re.M):
            continue
        n = re.search(r'^name = "([^"]+)"', block, flags=re.M).group(1)
        v = re.search(r'^version = "([^"]+)"', block, flags=re.M).group(1)
        decls.append(Decl(f"Cargo.lock {n}", v, V, "release"))
    # a crate outside the workspace may lock its own dependencies: its lock mirrors the sibling manifest
    for rel in (p for p in tree.files if _name(p) == "Cargo.lock" and p != "Cargo.lock"):
        man = str(PurePosixPath(rel).with_name("Cargo.toml"))
        mv = re.search(r'^version = "([^"]+)"', tree.text(man), flags=re.M) if man in tree.files else None
        for block in re.split(r"^\[\[package\]\]\s*$", tree.text(rel), flags=re.M)[1:]:
            if not re.search(r"^source = ", block, flags=re.M):
                n = re.search(r'^name = "([^"]+)"', block, flags=re.M).group(1)
                v = re.search(r'^version = "([^"]+)"', block, flags=re.M).group(1)
                decls.append(Decl(f"{rel} {n}", v, mv.group(1) if mv else f"(no version in {man})", "mirror"))
    for n in local_names:
        if f'name = "{n}"' not in cl:
            decls.append(Decl(f"Cargo.lock {n}", "(not found)", V, "release"))
    # pyproject
    for rel in (p for p in tree.files if _name(p) == "pyproject.toml"):
        t = tree.text(rel)
        name = re.search(r'^name = "([^"]+)"', t, flags=re.M)
        v = re.search(r'^version = "([^"]+)"', t, flags=re.M)
        name, v = (name.group(1) if name else rel), (v.group(1) if v else "(missing)")
        if rel != "pyproject.toml" and name in INDEPENDENT:
            decls.append(Decl(f"{rel} version ({name}, independent)", v, v, "independent: " + INDEPENDENT[name]))
        else:
            decls.append(Decl(f"{rel} version", v, V, "release"))
    # runtime / CLI strings
    for rel, pat in (("pythscribe/__init__.py", r'^__version__ = "([^"]+)"'),
                     ("pythscribe/_pin.py", r'^COMPILER_VERSION = "([^"]+)"')):
        m = re.search(pat, tree.text(rel), flags=re.M)
        decls.append(Decl(f"{rel} {pat.split()[0].lstrip('^')}", m.group(1) if m else "(not found)", V, "release"))
    for rel in (p for p in tree.files if re.search(r"(^|/)__pythscribe__/[^/]+/manifest\.json$", p)):
        if rel.startswith(("plans/", "reviews/")):
            continue
        c = tree.json(rel).get("compiler") or {}
        decls.append(Decl(f"{rel} compiler.version", c.get("version", "(missing)"), V, "release"))
    if pyths:
        r = subprocess.run([*pyths, "--version"], capture_output=True, text=True)
        out = r.stdout.strip()
        tree.read.append(f"`{' '.join(pyths)} --version`")
        decls.append(Decl(f"`pyths --version` ({out or 'no output'})", out.split()[-1] if out else "(no output)", V,
                          "release"))
    return tree, decls


# ---------------------------------------------------------------------------------------------- the writer
def _dump(j: dict) -> str:
    return json.dumps(j, indent=2, ensure_ascii=False) + "\n"  # npm's own form (JSON.stringify(j, null, 2) + "\n")


def _set_specs(tree: Tree, entry: dict, version: str) -> None:
    for section in DEP_SECTIONS:
        for k, v in list((entry.get(section) or {}).items()):
            if tree.is_ours(k) and not v.startswith("file:"):
                entry[section][k] = ("^" if v.startswith("^") else "~" if v.startswith("~") else "") + version


def write_lockfiles(version: str, root: Path = ROOT) -> list[str]:
    """Rewrite every lockfile declaration to `version` (the lockfile root mirrors its manifest, already bumped).
    A registry entry of a PythScribe package names the new tarball; its `integrity` is dropped (it is not known
    until that version is published; npm fills it on the next install). Returns the files changed."""
    tree = Tree(root)
    tree.version = version
    changed = []
    for rel in tree.lockfiles:
        p = root / rel
        before = p.read_text(encoding="utf-8")
        lock = json.loads(before)
        sib = str(PurePosixPath(rel).parent / "package.json")
        mirror = json.loads((root / sib).read_text(encoding="utf-8")).get("version") if sib in tree.manifests else None
        if mirror and "version" in lock:
            lock["version"] = mirror
        for key, e in (lock.get("packages") or {}).items():
            if key == "":
                if mirror and "version" in e:
                    e["version"] = mirror
            else:
                name = e.get("name") or key.rsplit("node_modules/", 1)[-1]
                if tree.is_ours(name) and not e.get("link") and "version" in e:
                    old = e["version"]
                    e["version"] = version
                    if "resolved" in e and e["resolved"].startswith("http") and old != version:
                        e["resolved"] = e["resolved"].replace(f"-{old}.tgz", f"-{version}.tgz")
                        e.pop("integrity", None)
            _set_specs(tree, e, version)
        after = _dump(lock)
        if after != before:
            p.write_text(after, encoding="utf-8", newline="\n")
            changed.append(rel)
    return changed


def declarations(pyths: str | None = None) -> tuple[str, list[tuple[str, str]], list[str]]:
    """(the Cargo workspace version, every (location, declared value) that disagrees with its rule or not, the files
    read) for `--all`: the STRUCTURAL enumeration of `structural_declarations` below (every tracked manifest, lockfile entry,
    Cargo manifest and runtime / CLI string; no path list)."""
    tree, decls = structural_declarations(ROOT, _launcher(pyths) if pyths else None)
    return tree.version, [(d.location, d.value if d.ok else f"{d.value} (rule {d.rule}: expected {d.wanted})")
                          for d in decls], tree.read


def _launcher(pyths: str, os_name: str | None = None) -> list[str]:
    """The argv that runs `pyths` on this host (`os_name`: `os.name`, or the host to plan for): a `.cmd` / `.bat`
    goes through `%COMSPEC% /c` on Windows (CreateProcess runs only PE images); a `.py` through this interpreter;
    anything else (the native binary, a POSIX launcher) is run directly."""
    import os
    low = pyths.lower()
    if (os.name if os_name is None else os_name) == "nt" and low.endswith((".cmd", ".bat")):
        return [os.environ.get("COMSPEC", "cmd.exe"), "/c", pyths]
    if low.endswith(".py"):
        return [sys.executable, pyths]
    return [pyths]


def main_all(argv: list[str]) -> int:
    pyths = argv[argv.index("--pyths") + 1] if "--pyths" in argv else None
    tree, decls = structural_declarations(ROOT, _launcher(pyths) if pyths else None)
    print(f"check_versions --all: read {len(tree.read)} files (structural: every tracked package.json, "
          f"package-lock.json, Cargo.toml, Cargo.lock, pyproject.toml, runtime / CLI string, artifact manifest):")
    for f in tree.read:
        print(f"  {f}")
    print(f"PythScribe packages (the non-private, non-independent manifests): {', '.join(sorted(tree.names))}")
    for name, why in sorted(INDEPENDENT.items()):
        print(f"independent: {name}: {why}")
    drift = [d for d in decls if not d.ok]
    for d in drift:
        print(f"DRIFT {d.location} = {d.value} (rule {d.rule}: expected {d.wanted})", file=sys.stderr)
    by_rule: dict[str, int] = {}
    for d in decls:
        by_rule[d.rule.split(":")[0]] = by_rule.get(d.rule.split(":")[0], 0) + 1
    print("declarations by rule: " + ", ".join(f"{k} {v}" for k, v in sorted(by_rule.items())))
    print(f"VERSION-DECLARATIONS {len(decls) - len(drift)}/{len(decls)} == {tree.version}")
    return 1 if drift else 0


if __name__ == "__main__":
    if "--all" in sys.argv[1:]:
        raise SystemExit(main_all(sys.argv[1:]))
    raise SystemExit(main())
