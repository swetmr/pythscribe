#!/usr/bin/env python3
"""#534 C1: the ONE layout build of the spliced-blob mechanism (requirements §4.8, §2 XS-3 A1).

    python scripts/crm/build_crm_blob.py            # build every unit, write the committed outputs
    python scripts/crm/build_crm_blob.py --check    # rebuild in a temp dir; RED unless byte-identical
    python scripts/crm/build_crm_blob.py --out DIR  # build into DIR (the NC sandwiches use this)

Every flag comes from `scripts/crm/recipe.json` (the ONE recipe authority). The toolchain is the
sha256-pinned wasi-sdk-34 (`PYTHS_CRM_WASI_SDK`, else the per-user default); its `clang --version`
line must equal the recipe's pin or the build ERRORS (a different LLVM is never "close enough").
No prebuilt archive is linked: every symbol comes from VENDORED SOURCE compiled with the same flags.

`--check` (and so `test_crm_blob_reproducible.py` and `pretag_gate.py`'s `crm-blob-reproducible`) also needs binaryen
123: the regex units' output is `wasm-opt`'s, and the recipe pins its version line. It is found through `PYTHS_WASM_OPT`,
`~/tools/binaryen-version_123`, then PATH; none of them, or another version, is RED, never a skip. `pip_suite_gate.sh`
provisions it for its own venv; a developer running `--check` by hand installs it or sets the variable.

The build is a two-pass FIXPOINT (XS-3 A1):

  pass 1  link every unit at a provisional layout; measure its stack need (H6: the longest call
          path of constant frames from each entry) and its data size;
  layout  STACK_TOP = align16(max(CRM_need, UCD_need, SRE_reserve, NUM_need) + margin); the consumer ranges
          CRM -> UCD -> SRE -> NUM are laid out from STACK_TOP in recipe order, each unit at an aligned base;
  pass 2  relink every unit at its final base (`--global-base`, `-z stack-size=STACK_TOP`,
          `--stack-first`, imported memory) and re-measure; a need or data size that moved between
          the passes is a hard error naming the unit.

Outputs (committed; `--check` regenerates them all and byte-compares):

  crates/pyths_codegen_wasm/src/crm/blob/<unit>.wasm   one S4 module per unit (name section kept)
  crates/pyths_codegen_wasm/src/crm/blob/SHA256SUMS
  crates/pyths_codegen_wasm/src/crm/layout.json        the ONE layout map (CRM / UCD / SRE / NUM ranges)
  third_party/vendored.json `symbols`                  the attribution of every blob function symbol

A consumer of the same mechanism (the full-Unicode spec's `pyths_ucd` blob, MU2 2.3; the regex
spec's `pyths_sre`; the A.4 string-subset spec's `pyths_numtext`, A4-F) plugs in as a recipe UNIT with `consumer:
"UCD"` / `"SRE"` / `"NUM"`: its need and data size then feed the same STACK_TOP and its range is placed after the
earlier consumers', in the same commit.

A `kind: "rust"` unit (MU2 2.3: `ucd`, the `pyths_ucd` helpers) differs ONLY in how its archive is
made: the pinned rustc (`rust_toolchain`: version line, LLVM line and the sha256 of the target's
`core` / `compiler_builtins` rlibs, all checked, or the build ERRORS) compiles the unit's library
crate to an rlib and its ABI root to a fat-LTO `staticlib`, with the recipe's `rustflags` (the same
MVP feature set as `cflags`) and every source directory remapped to its repo-relative POSIX path (no
checkout path reaches the bytes). The archive is then linked by the SAME `link_unit` (wasm-ld, the
same `ldflags`, stack, base and imported memory), measured by the same `measure`, laid out by the same
`compute_layout`, and checked by the same `--check`. Its entries are `<symbol_prefix><name>` exports
of `type: "i32"`, each signature checked against its recipe arity.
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

# PYTHS_CRM_ROOT: a test-only override (the registry no-op controls run the gate over a corrupted COPY of the tree)
ROOT = Path(os.environ.get("PYTHS_CRM_ROOT") or Path(__file__).resolve().parents[2])
sys.path.insert(0, str(Path(__file__).resolve().parent))
import wasmscan  # noqa: E402

RECIPE_PATH = ROOT / "scripts" / "crm" / "recipe.json"
CRM_DIR = ROOT / "crates" / "pyths_codegen_wasm" / "src" / "crm"
BLOB_DIR = CRM_DIR / "blob"
LAYOUT_PATH = CRM_DIR / "layout.json"
VENDORED_PATH = ROOT / "third_party" / "vendored.json"
PROVISIONAL_BASE = 65536  # pass 1 links every unit here (16-aligned like every final base)
PROVISIONAL_STACK = 65536


class BuildError(SystemExit):
    def __init__(self, msg: str):
        super().__init__(f"build_crm_blob: {msg}")


def load_recipe(path: Path = RECIPE_PATH) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def consumer_units(recipe: dict, consumer: str) -> list[dict]:
    """The recipe units of ONE consumer, in recipe order. The CORE-MATH routines are consumer `"CRM"` (every one a
    `kind: "c"` unit with `sources`); a gate about the C math routines (the fenv reader derivation) iterates these,
    never every unit: the map also holds the UCD unit (MU2 2.3, `kind: "rust"`), which has no C sources."""
    return [u for u in recipe["units"] if u["consumer"] == consumer]


def align(x: int, a: int) -> int:
    return (x + a - 1) // a * a


def toolchain_root(recipe: dict) -> Path:
    tc = recipe["toolchain"]
    env = os.environ.get(tc["env"])
    if env:
        root = Path(env)
    elif os.name == "nt":
        root = Path(os.path.expanduser(tc["default_root_windows"]))
    else:
        raise BuildError(f"set {tc['env']} to the pinned {tc['name']} root (no default off Windows)")
    return root


def tool(root: Path, name: str) -> str:
    exe = root / "bin" / (name + (".exe" if os.name == "nt" else ""))
    if not exe.is_file():
        raise BuildError(f"the pinned toolchain has no {name} at {exe} (R-e: the gate is RED, never skipped)")
    return str(exe)


def check_toolchain(recipe: dict) -> Path:
    root = toolchain_root(recipe)
    clang = tool(root, "clang")
    first = subprocess.run([clang, "--version"], capture_output=True, text=True).stdout.splitlines()[:1]
    want = recipe["toolchain"]["clang_version_line"]
    if first != [want]:
        raise BuildError(f"toolchain pin mismatch: `{clang} --version` says {first!r}, the recipe pins {want!r}")
    for t in recipe["toolchain"]["tools"]:
        tool(root, t)
    return root


def rustc_argv(recipe: dict) -> list[str]:
    """The pinned rustc (`rust_toolchain.env`, else the recipe default on PATH), CHECKED: its version and LLVM
    lines must equal the pin, its sysroot must hold the pinned target, and the target's `core` /
    `compiler_builtins` rlibs (LTO'd / linked into the blob) must hash to the pinned sha256. Any difference
    ERRORS (a different Rust is never "close enough")."""
    rt = recipe["rust_toolchain"]
    exe = os.environ.get(rt["env"]) or shutil.which(rt["default"])
    if not exe:
        raise BuildError(f"no rustc ({rt['env']} unset and `{rt['default']}` not on PATH): the gate is RED, never skipped")
    p = subprocess.run([exe, "-vV"], capture_output=True, text=True)
    lines = p.stdout.splitlines()
    if not lines or lines[0] != rt["version_line"]:
        raise BuildError(f"rust toolchain pin mismatch: `{exe} -vV` says {lines[:1]!r}, the recipe pins {rt['version_line']!r}")
    llvm = [ln for ln in lines if ln.startswith("LLVM version:")]
    if llvm != [f"LLVM version: {rt['llvm_version']}"]:
        raise BuildError(f"rust toolchain pin mismatch: {llvm!r}, the recipe pins LLVM {rt['llvm_version']}")
    sysroot = subprocess.run([exe, "--print", "sysroot"], capture_output=True, text=True).stdout.strip()
    lib = Path(sysroot) / "lib" / "rustlib" / rt["target"] / "lib"
    for f, want in sorted(rt["target_rlib_sha256"].items()):
        q = lib / f
        if not q.is_file():
            raise BuildError(f"the pinned rust target {rt['target']} has no {f} at {lib} (install the pinned target)")
        got = hashlib.sha256(q.read_bytes()).hexdigest()
        if got != want:
            raise BuildError(f"rust toolchain pin mismatch: {f} sha256 {got} != pinned {want}")
    return [exe]


def run(cmd: list[str], log: list[str], *, cwd: Path = ROOT) -> subprocess.CompletedProcess:
    p = subprocess.run(cmd, capture_output=True, text=True, cwd=str(cwd))
    rel = [c.replace(str(ROOT).replace("\\", "/"), "$ROOT").replace(str(ROOT), "$ROOT") for c in cmd]
    log.append("$ " + " ".join(rel))
    if p.stdout.strip():
        log.append(p.stdout.rstrip())
    if p.stderr.strip():
        log.append(p.stderr.rstrip())
    return p


class Knobs:
    """The build-defined negative controls' mutations (never set by the product build)."""

    def __init__(self, a: argparse.Namespace | None = None):
        a = a or argparse.Namespace()
        self.extra_cflags: list[str] = list(getattr(a, "extra_cflag", None) or [])
        self.drop_cflags: list[str] = list(getattr(a, "drop_cflag", None) or [])
        self.defines: list[str] = list(getattr(a, "shim_define", None) or [])
        self.src_override: dict[str, str] = {}
        for s in getattr(a, "src_override", None) or []:
            k, v = s.split("=", 1)
            self.src_override[k.replace("\\", "/")] = v
        self.fma: str = getattr(a, "fma", None) or "musl"
        self.need_bump: str | None = getattr(a, "test_need_bump", None)
        self.extra_helpers: list[str] = list(getattr(a, "extra_helper", None) or [])
        self.extra_rustflags: list[str] = list(getattr(a, "extra_rustflag", None) or [])
        self.drop_rustflags: list[str] = list(getattr(a, "drop_rustflag", None) or [])
        self.keep_debug: bool = bool(getattr(a, "keep_debug", False))  # the S2 control: skip the DWARF strip

    @property
    def is_product(self) -> bool:
        return not (self.extra_cflags or self.drop_cflags or self.defines or self.src_override
                    or self.fma != "musl" or self.need_bump or self.extra_helpers
                    or self.extra_rustflags or self.drop_rustflags or self.keep_debug)


def cflags(recipe: dict, knobs: Knobs, *, helper: bool, lto: bool = False) -> list[str]:
    f = list(recipe["cflags"]) + list(recipe["sanitizer_cflags"])
    if helper:
        f += recipe["helper_cflags"]
    if lto:
        f += recipe["lto_cflags"]
    f += ["-I" + str(ROOT / recipe["shim_include"])]
    f += ["-D" + d for d in knobs.defines]
    f = [x for x in f if x not in knobs.drop_cflags]
    return f + knobs.extra_cflags


def compile_tu(root: Path, recipe: dict, knobs: Knobs, src_rel: str, out: Path, *, helper: bool,
               lto: bool = False, include: list[str] = (), log: list[str]) -> None:
    src = knobs.src_override.get(src_rel, str(ROOT / src_rel))
    inc = ["-I" + str(ROOT / i) for i in include] + ["-I" + str(Path(src).parent)]
    if src_rel in knobs.src_override:
        inc.append("-I" + str((ROOT / src_rel).parent))  # a mutant copy still sees its sibling headers
    p = run([tool(root, "clang"), *cflags(recipe, knobs, helper=helper, lto=lto), *inc, "-c", src, "-o", str(out)], log)
    if p.returncode != 0:
        raise BuildError(f"compile failed: {src_rel}\n{p.stderr[-3000:]}")


def defined_symbols(root: Path, obj: Path) -> set[str]:
    p = subprocess.run([tool(root, "llvm-nm"), "--defined-only", "--format=just-symbols", str(obj)],
                       capture_output=True, text=True)
    return {s.strip() for s in p.stdout.splitlines() if s.strip()}


def rustflags(recipe: dict, knobs: Knobs, srcs: list[str], u: dict | None = None) -> list[str]:
    # the unit's own flags come after the recipe's (rustc: the last `-C` wins) and before a control's
    base = [*recipe["rustflags"], *(u or {}).get("rustflags", [])]
    f = [x for x in base if x not in knobs.drop_rustflags] + knobs.extra_rustflags
    for s in srcs:  # every source directory -> its repo-relative POSIX path (path-independent bytes)
        d = (ROOT / s).parent
        f.append(f"--remap-path-prefix={d.as_posix()}={Path(s).parent.as_posix()}/")
    return f


def build_rust_unit(recipe: dict, knobs: Knobs, u: dict, out: Path, log: list[str]) -> Path:
    """A `kind: "rust"` unit's archive: the library crate (rlib), then the ABI root (`staticlib`, fat LTO)."""
    rustc = rustc_argv(recipe)
    out.mkdir(parents=True, exist_ok=True)
    lib, abi = u["crate"], u["root"]
    flags = rustflags(recipe, knobs, [lib["src"], abi["src"]], u)
    p = run([*rustc, "--crate-name", lib["name"], "--crate-type", "rlib", *flags, *recipe["rust_rlib_flags"],
             (ROOT / lib["src"]).as_posix(), "--out-dir", str(out)], log)
    if p.returncode != 0:
        raise BuildError(f"rustc failed: {lib['src']}\n{p.stderr[-3000:]}")
    rlib = out / f"lib{lib['name']}.rlib"
    p = run([*rustc, "--crate-name", abi["name"], "--crate-type", "staticlib", *flags, *recipe["rust_lto_flags"],
             "--extern", f"{lib['name']}={rlib}", (ROOT / abi["src"]).as_posix(), "--out-dir", str(out)], log)
    if p.returncode != 0:
        raise BuildError(f"rustc failed: {abi['src']}\n{p.stderr[-3000:]}")
    return out / f"lib{abi['name']}.a"


def build_objects(root: Path, recipe: dict, knobs: Knobs, units: list[dict], work: Path, log: list[str]) -> dict:
    obj = work / "obj"
    obj.mkdir(parents=True, exist_ok=True)
    helpers = []
    for h in recipe["helpers"]:
        src = h["src"]
        o = obj / ("h_" + Path(src).stem + ".o")
        if Path(src).name == "fma.c" and knobs.fma != "musl":
            alt = work / f"fma_{knobs.fma}.c"
            body = {"naive": "return a*b+c;", "drop": "(void)c; return a*b;"}[knobs.fma]
            alt.write_text(f"double fma(double a, double b, double c) {{ {body} }}\n", encoding="utf-8")
            knobs.src_override[src] = str(alt)
        compile_tu(root, recipe, knobs, src, o, helper=True, include=h.get("include", []), log=log)
        helpers.append((o, h["component"]))
    for k, src in enumerate(knobs.extra_helpers):  # NC-C16's planted flag-dependent routine, etc.
        o = obj / f"x_{k}.o"
        compile_tu(root, recipe, knobs, src, o, helper=False, log=log)
        helpers.append((o, "planted"))
    archive = obj / "librt.a"
    if archive.exists():
        archive.unlink()
    p = run([tool(root, "llvm-ar"), "crsD", str(archive), *[str(o) for o, _ in helpers]], log)
    if p.returncode != 0:
        raise BuildError("llvm-ar failed")
    unit_objs = {}
    for u in units:
        if u.get("kind", "c") == "rust":
            unit_objs[u["name"]] = [build_rust_unit(recipe, knobs, u, obj / ("rust_" + u["name"]), log)]
            continue
        if u.get("kind", "c") != "c":
            raise BuildError(f"unit {u['name']}: unknown unit kind {u.get('kind')!r} ('c' or 'rust')")
        objs = []
        for src in u["sources"]:
            o = obj / (u["name"] + "_" + Path(src).stem + ".o")
            compile_tu(root, recipe, knobs, src, o, helper=False, lto=bool(u.get("lto")), log=log)
            objs.append(o)
        unit_objs[u["name"]] = objs
    helper_syms: dict[str, str] = {}
    for o, comp in helpers:
        for s in defined_symbols(root, o):
            helper_syms[s] = comp
    return {"archive": archive, "units": unit_objs, "helper_syms": helper_syms}


def entry_symbol(name: str, u: dict | None = None) -> str:
    """The export symbol of entry `name`: `cr_<name>` (a CORE-MATH routine) or the unit's `symbol_prefix`."""
    return (u or {}).get("symbol_prefix", "cr_") + name


def entry_type(u: dict) -> str:
    return u.get("type") or ("f32" if u.get("f32") else "f64")


def link_unit(root: Path, recipe: dict, u: dict, objs: dict, base: int, stack_top: int, out: Path,
              log: list[str], knobs: Knobs | None = None) -> bytes:
    raw = out.with_suffix(".raw.wasm")
    cmd = [tool(root, "wasm-ld"), *recipe["ldflags"], "-z", f"stack-size={stack_top}", f"--global-base={base}"]
    cmd += [f"--export={entry_symbol(e, u)}" for e in u["entries"]]
    if u.get("imports_file"):
        # requirements 4.4: the EXACT undefined list (any other undefined symbol stays a link error); the file names
        # `module.symbol`, wasm-ld takes bare symbols
        names = [ln.strip().split(".", 1)[1] for ln in (ROOT / u["imports_file"]).read_text(encoding="utf-8").splitlines()
                 if ln.strip() and not ln.startswith("#")]
        und = out.with_suffix(".undefined.txt")
        und.write_text("\n".join(names) + "\n", encoding="utf-8")
        cmd.append(f"--allow-undefined-file={und}")
    cmd += [str(o) for o in objs["units"][u["name"]]]
    if u.get("kind", "c") == "c":  # a Rust unit calls nothing outside its crate (#534 A2): no C helper archive
        cmd.append(str(objs["archive"]))
    cmd += ["-o", str(raw)]
    p = run(cmd, log)
    if p.returncode != 0:
        raise BuildError(f"link failed: unit {u['name']}\n{p.stderr[-3000:]}")
    if "__ubsan" in p.stderr:
        raise BuildError(f"unit {u['name']}: the link names a __ubsan_* symbol (crm-cast-trap (c))")
    p = run([tool(root, "llvm-objcopy"), *strip_args(recipe, knobs), str(raw), str(out)], log)
    if p.returncode != 0:
        raise BuildError(f"objcopy failed: unit {u['name']}")
    if u.get("keep_prestrip"):
        shutil.copyfile(raw, out.with_suffix(".prestrip.wasm"))
    raw.unlink()
    return out.read_bytes()


def strip_args(recipe: dict, knobs: Knobs | None = None) -> list[str]:
    strip = []
    for s in recipe["strip_sections"]:
        strip += [f"--remove-section={s}"]
    # MU2 2.3 r1 S2: every `.debug_*` custom section goes too (the prebuilt Rust `core` / `compiler_builtins` rlibs
    # carry DWARF that `-Cdebuginfo=0` does not govern). A no-op on a unit without DWARF; deterministic either way.
    # `measure`'s feature scan refuses any `.debug_*` section left in a product build.
    if recipe["strip_debug"] and not (knobs and knobs.keep_debug):
        strip.append("--strip-debug")
    return strip


def wasm_opt_exe(recipe: dict) -> str:
    """The pinned binaryen `wasm-opt`: the first of `$PYTHS_WASM_OPT`, the per-user default, PATH whose `--version` line
    equals the recipe's pin. None of them is RED, never a skip and never another version: the optimizer's output is
    committed, so a different binaryen is a different blob."""
    pin = recipe["wasm_opt"]
    tried: list[str] = []
    exe_name = "wasm-opt" + (".exe" if os.name == "nt" else "")
    for c in (os.environ.get(pin["env"]), str(Path(os.path.expanduser(pin["default_root"])) / "bin" / exe_name),
              shutil.which("wasm-opt")):
        if not c or not Path(c).is_file():
            continue
        line = subprocess.run([c, "--version"], capture_output=True, text=True).stdout.strip()
        if line == pin["version_line"]:
            return c
        tried.append(f"{c}: {line!r}")
    raise BuildError(f"no wasm-opt matches the recipe's pin {pin['version_line']!r} (R-e: the gate is RED, never skipped); "
                     f"tried {tried or 'nothing'}; set {pin['env']}")


def optimize_unit(recipe: dict, linked: Path, out: Path, log: list[str]) -> bytes:
    """The linked, stripped module -> the module that ships: the pinned `wasm-opt` with the recipe's flags, deterministic
    and test-time only (the output is committed and sha-pinned). Without `-g` it drops the `name` section, so the ledger,
    the attribution and the stack reserve are all read from the LINKED module, where each function has one LLVM frame.
    (binaryen's inliner leaves two adjustments in one body, which `stack_frames` would read as their max; the reserve
    still bounds the final module because the optimizer preserves every `__stack_pointer` write.)"""
    p = run([wasm_opt_exe(recipe), *recipe["wasm_opt"]["flags"], str(linked), "-o", str(out)], log)
    if p.returncode != 0:
        raise BuildError(f"wasm-opt failed: {linked.name}\n{p.stderr[-3000:]}")
    return out.read_bytes()


def check_final(u: dict, final: bytes, linked: bytes, strict: bool = True) -> None:
    """The optimized module keeps everything the ledger says about the linked one: S4-clean, not hollow, the same exports
    and imports, the same stack global and byte-identical data. A mutant build (a control) keeps its bytes."""
    if not strict:
        return
    viol = wasmscan.feature_scan(final)
    if viol:
        raise BuildError(f"unit {u['name']}: feature scan RED after wasm-opt: {viol[:5]}")
    a, b = wasmscan.parse(linked), wasmscan.parse(final)
    code_bytes = sum(len(x.code) for x in b.bodies)
    if code_bytes < u.get("min_code_bytes", 0):
        raise BuildError(f"unit {u['name']}: only {code_bytes} code bytes after wasm-opt, the recipe's floor is "
                         f"{u['min_code_bytes']}: the link is hollow")
    if sorted(n for n, _, _ in a.exports) != sorted(n for n, _, _ in b.exports):
        raise BuildError(f"unit {u['name']}: wasm-opt changed the export set")
    if sorted((m, f) for m, f, _, _ in a.imports) != sorted((m, f) for m, f, _, _ in b.imports):
        raise BuildError(f"unit {u['name']}: wasm-opt changed the import set")
    if [(g["type"], g["mutable"], g["init"][0].imm) for g in a.globals] != \
            [(g["type"], g["mutable"], g["init"][0].imm) for g in b.globals]:
        raise BuildError(f"unit {u['name']}: wasm-opt changed the stack global")
    if [(s.offset, s.data) for s in a.data if s.mode == "active"] != \
            [(s.offset, s.data) for s in b.data if s.mode == "active"]:
        raise BuildError(f"unit {u['name']}: wasm-opt changed the data segments (the map's ranges are read from them)")


def measure(u: dict, wasm: bytes, strict: bool = True) -> dict:
    """strict (every product build): a feature-scan violation is a build error. A mutant build (an NC
    sandwich) keeps the bytes so the gate under test can see them."""
    m = wasmscan.parse(wasm)
    viol = wasmscan.feature_scan(wasm)
    if viol and strict:
        raise BuildError(f"unit {u['name']}: feature scan RED: {viol[:5]}")
    code_bytes = sum(len(b.code) for b in m.bodies)
    if strict and code_bytes < u.get("min_code_bytes", 0):
        # a hollow link passes every other check: the regex engine once optimised down to 583 bytes (reads through a
        # null-derived pointer are unreachable to LLVM), and an S4-clean module with no engine in it is the failure
        raise BuildError(f"unit {u['name']}: only {code_bytes} code bytes, the recipe's floor is {u['min_code_bytes']}: "
                         "the link is hollow")
    sp = [i for i, g in enumerate(m.globals) if g["mutable"]]
    if len(m.globals) > 1 or (m.globals and len(sp) != 1):
        raise BuildError(f"unit {u['name']}: expected at most ONE (mutable) global __stack_pointer, found {m.globals}")
    needs = {}
    reserve: dict = {}
    for e, arity in u["entries"].items():
        fi = m.export_func(entry_symbol(e, u))
        if fi is None:
            raise BuildError(f"unit {u['name']}: no export {entry_symbol(e, u)}")
        if entry_type(u) == "i32" and m.func_type(fi) != (("i32",) * arity, ("i32",)):
            raise BuildError(f"unit {u['name']}: export {entry_symbol(e, u)} has signature {m.func_type(fi)}, "
                             f"the recipe says i32^{arity} -> i32")
        if u.get("recursion_depth"):
            # bounded recursion (requirements 4.2.5): the reserve, never the refused call cycle
            r = wasmscan.recursive_reserve(m, fi, u["recursion_depth"])
            needs[e] = r["reserve"]
            if r["reserve"] > reserve.get("reserve", -1):
                reserve = r
        else:
            needs[e] = wasmscan.max_need(m, fi) if m.globals else 0
    segs = [s for s in m.data if s.mode == "active"]
    if any(not s.offset_expr_ok for s in segs):
        raise BuildError(f"unit {u['name']}: a data segment offset is not an i32.const")
    lo = min((s.offset for s in segs), default=None)
    hi = max((s.offset + len(s.data) for s in segs), default=None)
    return {"needs": needs, "need": max(needs.values()), "lo": lo, "hi": hi,
            "size": (hi - lo) if segs else 0, "segments": [(s.offset, len(s.data), s.name) for s in segs],
            "reserve": reserve}


def compute_layout(recipe: dict, units: list[dict], meas1: dict, consumer_needs: dict) -> dict:
    margin = recipe["stack_margin"]
    al = recipe["data_align"]
    needs = {"CRM_need": 0, "UCD_need": 0, "SRE_reserve": 0, "NUM_need": 0}
    key = {"CRM": "CRM_need", "UCD": "UCD_need", "SRE": "SRE_reserve", "NUM": "NUM_need"}
    for u in units:
        k = key[u["consumer"]]
        needs[k] = max(needs[k], meas1[u["name"]]["need"])
    for k, v in consumer_needs.items():  # a consumer reserve that is not a linked need (SRE_reserve)
        needs[k] = max(needs[k], v)
    stack_top = align(max(needs.values()) + margin, 16)
    cursor = stack_top
    ranges = {}
    bases = {}
    for c in recipe["consumers"]:
        start = cursor
        segs = []
        for u in units:
            if u["consumer"] != c:
                continue
            base = align(cursor, al)
            m1 = meas1[u["name"]]
            # pass-1 data starts at PROVISIONAL_BASE; keep the same intra-unit offset
            off = (m1["lo"] - PROVISIONAL_BASE) if m1["lo"] is not None else 0
            bases[u["name"]] = base
            if m1["size"]:
                segs.append({"unit": u["name"], "start": base + off, "end": base + off + m1["size"]})
                cursor = base + off + m1["size"]
            else:
                cursor = base
        ranges[c] = {"start": start, "end": cursor, "read_only": True, "segments": segs}
    return {"stack_top": stack_top, "needs": needs, "margin": margin, "ranges": ranges, "bases": bases,
            "splice_end": cursor}


def attribute_rust(u: dict, wasm: bytes, objs: dict, root: Path) -> dict[str, str]:
    """A Rust unit's function symbols (the name section's demangled names): its own crates by their crate path
    (`u["attribution"]`: [crate or module path, component] pairs, first match wins, matched as `crate::` or the
    `_$LT$crate..` impl spelling; the
    ABI root's `symbol_prefix` exports belong to the first pair's component); a bare C-ABI name by the archive
    member that defines it (`u["member_attribution"]`, e.g. a `compiler_builtins-*` member). Anything else is
    UNATTRIBUTED (NC-C4)."""
    m = wasmscan.parse(wasm)
    (archive,) = objs["units"][u["name"]]
    p = subprocess.run([tool(root, "llvm-nm"), "--defined-only", "-A", "--format=just-symbols", str(archive)],
                       capture_output=True, text=True)
    member_of: dict[str, str] = {}
    for ln in p.stdout.splitlines():
        head, _, sym = ln.rpartition(": ")
        if sym:
            member_of.setdefault(sym.strip(), head.split(":")[-1])
    out = {}
    for _idx, name in sorted(m.func_names.items()):
        if _idx < m.n_func_imports:
            continue  # an import of the unit (`imports_file`), resolved at link time: attributed to its own unit
        base = re.sub(r"( \(\.\d+\)|\.\d+)$", "", name)
        comp = None
        for crate, c in u["attribution"]:
            # a crate or a module path (`pyths_numtext::flt2dec`: Rust core's vendored flt2dec, A4-F); an impl's
            # symbol spells the path with `..`
            dotted = crate.replace("::", "..")
            if base.startswith(crate + "::") or base.startswith("_$LT$" + dotted + "..") \
                    or f"$u20$as$u20${dotted}.." in base:
                comp = c
                break
        pre = u["symbol_prefix"]
        if comp is None and base.startswith(pre) and base[len(pre):] in u["entries"]:
            comp = u["attribution"][0][1]
        if comp is None and "::" not in base:
            for prefix, c in u.get("member_attribution", {}).items():
                if member_of.get(base, "").startswith(prefix):
                    comp = c
        if comp is None:
            raise BuildError(f"unit {u['name']}: function symbol `{name}` is UNATTRIBUTED (NC-C4)")
        out[name] = comp
    return out


def attribute(u: dict, wasm: bytes, objs: dict, root: Path, comp_of_src: dict[str, str]) -> dict[str, str]:
    if u.get("kind", "c") == "rust":
        return attribute_rust(u, wasm, objs, root)
    m = wasmscan.parse(wasm)
    unit_syms: dict[str, str] = {}
    for src, o in zip(u["sources"], objs["units"][u["name"]]):
        for s in defined_symbols(root, o):
            unit_syms[s] = comp_of_src[src]
    out = {}
    for _idx, name in sorted(m.func_names.items()):
        base = re.sub(r"\.\d+$", "", name)
        comp = objs["helper_syms"].get(name) or unit_syms.get(name) or unit_syms.get(base)
        if comp is None:
            raise BuildError(f"unit {u['name']}: function symbol `{name}` is UNATTRIBUTED (NC-C4)")
        out[name] = comp
    return out


def build(out_dir: Path, *, knobs: Knobs | None = None, only_units: list[str] | None = None,
          layout_from: Path | None = None, recipe_path: Path = RECIPE_PATH) -> dict:
    """Build into out_dir/{blob/*.wasm, blob/SHA256SUMS, layout.json, symbols.json, build.log}."""
    knobs = knobs or Knobs()
    recipe = load_recipe(recipe_path)
    root = check_toolchain(recipe)
    units = [u for u in recipe["units"] if not only_units or u["name"] in only_units]
    if only_units and len(units) != len(only_units):
        raise BuildError(f"unknown unit(s) in {only_units}")
    out_dir = Path(out_dir)
    (out_dir / "blob").mkdir(parents=True, exist_ok=True)
    log: list[str] = []
    with tempfile.TemporaryDirectory(prefix="crm-build-", dir=str(out_dir)) as td:
        work = Path(td)
        objs = build_objects(root, recipe, knobs, units, work, log)
        vendored = json.loads(VENDORED_PATH.read_text(encoding="utf-8")) if VENDORED_PATH.is_file() else None
        comp_of_src = {}
        for c in (vendored or {}).get("components", []):
            for f in c.get("files", []):
                comp_of_src[f["path"]] = c["name"]
        for u in units:
            for s in u.get("sources", []):
                comp_of_src.setdefault(s, "core-math")
        if layout_from is not None:
            fixed = json.loads(Path(layout_from).read_text(encoding="utf-8"))
            lay = {"stack_top": fixed["STACK_TOP"], "bases": {n: x["base"] for n, x in fixed["units"].items()}}
            meas2, wasms = {}, {}
            for u in units:
                w = link_unit(root, recipe, u, objs, lay["bases"][u["name"]], lay["stack_top"],
                              work / f"{u['name']}.wasm", log, knobs)
                wasms[u["name"]] = w
                meas2[u["name"]] = measure(u, w, knobs.is_product)
            layout = None
        else:
            meas1 = {}
            for u in units:
                w = link_unit(root, recipe, u, objs, PROVISIONAL_BASE, PROVISIONAL_STACK, work / f"p1_{u['name']}.wasm", log,
                              knobs)
                meas1[u["name"]] = measure(u, w, knobs.is_product)
            lay = compute_layout(recipe, units, meas1, {})
            meas2, wasms = {}, {}
            for u in units:
                w = link_unit(root, recipe, u, objs, lay["bases"][u["name"]], lay["stack_top"], work / f"{u['name']}.wasm", log,
                              knobs)
                wasms[u["name"]] = w
                m2 = measure(u, w, knobs.is_product)
                if knobs.need_bump == u["name"]:
                    m2 = dict(m2, need=m2["need"] + 16)  # the fixpoint arm's test-only hook (NC-C27)
                for k in ("need", "size"):
                    if m2[k] != meas1[u["name"]][k]:
                        raise BuildError(f"need changed between passes: {u['name']} ({k} {meas1[u['name']][k]} -> {m2[k]})")
                meas2[u["name"]] = m2
            layout = render_layout(recipe, units, lay, meas2)
        sums = []
        symbols: dict[str, dict[str, str]] = {}
        for u in units:
            w = wasms[u["name"]]
            (out_dir / "blob" / f"{u['name']}.wasm").write_bytes(w)
            sums.append(f"{hashlib.sha256(w).hexdigest()}  {u['name']}.wasm")
            symbols[u["name"]] = attribute(u, w, objs, root, comp_of_src)
        (out_dir / "blob" / "SHA256SUMS").write_bytes(("\n".join(sorted(sums, key=lambda s: s.split()[1])) + "\n").encode())
        if layout is not None:
            (out_dir / "layout.json").write_bytes((json.dumps(layout, indent=1, sort_keys=False) + "\n").encode())
        (out_dir / "symbols.json").write_bytes((json.dumps(symbols, indent=1, sort_keys=True) + "\n").encode())
        (out_dir / "build.log").write_text("\n".join(log) + "\n", encoding="utf-8")
        return {"measure": meas2, "symbols": symbols}


def build_detached(recipe: dict, knobs: Knobs, out_dir: Path, only: list[str] | None = None) -> dict:
    """The `detached_units`: the same compile, link, measure and attribution as a map unit, in the standalone shape of
    requirements 4.7.7 L7 (stack first, stack size = the measured need + margin, data at the aligned top of the stack),
    a two-pass fixpoint like the map's, then the pinned `wasm-opt` over the linked module (requirements 5, remedy (c)).
    Written to `<out_dir>/detached/<name>/`: `<name>.wasm`, `SHA256SUMS`, `reserve.json`, and the pre-strip artifact of
    the SAME invocation (V-S5), which is never committed."""
    root = check_toolchain(recipe)
    res = {}
    for u in recipe.get("detached_units", []):
        if only is not None and u["name"] not in only:
            continue
        d = Path(out_dir) / "detached" / u["name"]
        d.mkdir(parents=True, exist_ok=True)
        log: list[str] = []
        with tempfile.TemporaryDirectory(prefix="crm-detached-", dir=str(out_dir)) as td:
            work = Path(td)
            objs = build_objects(root, recipe, knobs, [u], work, log)
            link_unit(root, recipe, u, objs, PROVISIONAL_BASE, PROVISIONAL_STACK, work / "p1.wasm", log, knobs)
            m1 = measure(u, (work / "p1.wasm").read_bytes(), knobs.is_product)
            top = align(m1["need"] + recipe["stack_margin"], 16)
            base = align(top, recipe["data_align"])
            w = link_unit(root, recipe, u, objs, base, top, work / "p2.wasm", log, knobs)
            m2 = measure(u, w, knobs.is_product)
            if (m2["need"], m2["size"]) != (m1["need"], m1["size"]):
                raise BuildError(f"need changed between passes: {u['name']} ({m1['need']}, {m1['size']}) -> "
                                 f"({m2['need']}, {m2['size']})")
            attribute(u, w, objs, root, {})
            final = optimize_unit(recipe, work / "p2.wasm", work / "final.wasm", log)
            check_final(u, final, w, knobs.is_product)
            (d / f"{u['name']}.wasm").write_bytes(final)
            shutil.copyfile(work / "p2.prestrip.wasm", d / f"{u['name']}.prestrip.wasm")
            sha = hashlib.sha256(final).hexdigest()
            (d / "SHA256SUMS").write_bytes(f"{sha}  {u['name']}.wasm\n".encode())
            rec = {"about": "GENERATED by scripts/crm/build_crm_blob.py: the unit's measured stack reserve (requirements "
                            "4.2.5). `reserve` = depth x C_max + M, read from the linked blob.",
                   "stack_top": top, "base": base, "need": m2["need"], "data_bytes": m2["size"],
                   **{k: m2["reserve"][k] for k in ("C_max", "M", "tail", "depth", "reserve")},
                   "cycles": [[c, n[:3]] for c, n in m2["reserve"]["cycles"]]}
            (d / "reserve.json").write_bytes((json.dumps(rec, indent=1) + "\n").encode())
        res[u["name"]] = d
    return res


def detached_compare(recipe: dict, fresh: dict) -> list[str]:
    problems = []
    for u in recipe.get("detached_units", []):
        for f in (f"{u['name']}.wasm", "SHA256SUMS", "reserve.json"):
            a, b = ROOT / u["out_dir"] / f, Path(fresh[u["name"]]) / f
            if not a.is_file():
                problems.append(f"{u['out_dir']}/{f}: built but not committed")
            elif a.read_bytes() != b.read_bytes():
                problems.append(f"{u['out_dir']}/{f}: committed bytes differ from the rebuild")
    return problems


def render_layout(recipe: dict, units: list[dict], lay: dict, meas: dict) -> dict:
    out_units = {}
    for u in units:
        m = meas[u["name"]]
        out_units[u["name"]] = {
            "consumer": u["consumer"],
            "file": f"{u['name']}.wasm",
            "base": lay["bases"][u["name"]],
            "data": {"start": m["lo"], "end": m["hi"]} if m["size"] else None,
            "need": m["need"],
            **({"reserve": {k: m["reserve"][k] for k in ("C_max", "M", "depth")}} if m.get("reserve") else {}),
            "entries": {e: {"symbol": entry_symbol(e, u), "arity": a, "type": entry_type(u),
                            "need": m["needs"][e]} for e, a in u["entries"].items()},
        }
    r = lay["ranges"]
    return {
        "schema": 1,
        "about": "GENERATED by scripts/crm/build_crm_blob.py (#534 C1, requirements §2 XS-3): the ONE layout map of every spliced consumer. Do not edit; crm-blob-reproducible regenerates it.",
        "toolchain": recipe["toolchain"]["clang_version_line"],
        "STACK_LO": 0,
        "STACK_TOP": lay["stack_top"],
        "margin": lay["margin"],
        "needs": lay["needs"],
        "ranges": {c: r[c] for c in recipe["consumers"]},
        "CRM_END": r["CRM"]["end"],
        "UCD_END": r["UCD"]["end"],
        "SRE_END": r["SRE"]["end"],
        "NUM_END": r["NUM"]["end"],
        "SPLICE_END": lay["splice_end"],
        "units": out_units,
    }


def tree_bytes(d: Path) -> dict[str, bytes]:
    out = {}
    for p in sorted((d / "blob").glob("*")):
        if p.name == "SHA256SUMS" or p.suffix == ".wasm":
            out["blob/" + p.name] = p.read_bytes()
    if (d / "layout.json").is_file():
        out["layout.json"] = (d / "layout.json").read_bytes()
    return out


def committed_tree() -> dict[str, bytes]:
    out = {}
    for p in sorted(BLOB_DIR.glob("*")):
        if p.name in ("SHA256SUMS",) or p.suffix == ".wasm":
            out["blob/" + p.name] = p.read_bytes()
    out["layout.json"] = LAYOUT_PATH.read_bytes()
    return out


def update_vendored_symbols(symbols: dict[str, dict[str, str]]) -> None:
    v = json.loads(VENDORED_PATH.read_text(encoding="utf-8"))
    per_comp: dict[str, set[str]] = {}
    for _unit, m in symbols.items():
        for s, c in m.items():
            per_comp.setdefault(c, set()).add(s)
    for c in v["components"]:
        if c.get("kind") == "blob-source":
            c["symbols"] = sorted(per_comp.pop(c["name"], set()))
    if per_comp:
        raise BuildError(f"symbols of components absent from vendored.json: {sorted(per_comp)}")
    VENDORED_PATH.write_bytes((json.dumps(v, indent=1) + "\n").encode())


def compare(fresh_dir: Path, symbols: dict | None = None) -> list[str]:
    """The crm-blob-reproducible predicate: a fresh build directory vs the COMMITTED blob, SHA256SUMS
    and layout.json (byte-for-byte), plus vendored.json's symbol lists vs the rebuild's attribution."""
    fresh = tree_bytes(Path(fresh_dir))
    problems = []
    com = committed_tree()
    for k in sorted(set(fresh) | set(com)):
        if k not in com:
            problems.append(f"{k}: built but not committed")
        elif k not in fresh:
            problems.append(f"{k}: committed but not built")
        elif fresh[k] != com[k]:
            problems.append(f"{k}: committed bytes differ from the rebuild "
                            f"(sha {hashlib.sha256(com[k]).hexdigest()[:16]} vs {hashlib.sha256(fresh[k]).hexdigest()[:16]})")
    if symbols is not None:
        v = json.loads(VENDORED_PATH.read_text(encoding="utf-8"))
        want: dict[str, set[str]] = {}
        for m in symbols.values():
            for s_, c in m.items():
                want.setdefault(c, set()).add(s_)
        for c in v["components"]:
            if c.get("kind") == "blob-source" and sorted(want.get(c["name"], set())) != c.get("symbols", []):
                problems.append(f"vendored.json: component {c['name']} `symbols` is stale against the rebuild")
    return problems


def build_fault_blobs(recipe: dict, out_dir: Path | None = None) -> Path:
    """The recipe's `fault_blobs` (M-2 / M-3): one `<fault>.wasm` per fault, built by `build_detached` with the fault's
    feature, plus `SHA256SUMS`, into `out_dir` (default: the committed directory)."""
    spec = recipe["fault_blobs"]
    dest = Path(out_dir) if out_dir else ROOT / spec["out_dir"]
    dest.mkdir(parents=True, exist_ok=True)
    sums = []
    for fault in spec["faults"]:
        with tempfile.TemporaryDirectory(prefix="crm-fault-") as td:
            knobs = Knobs(argparse.Namespace(extra_rustflag=[f'--cfg=feature="fault-{fault}"']))
            built = build_detached(recipe, knobs, Path(td), [spec["unit"]])
            w = (Path(built[spec["unit"]]) / f"{spec['unit']}.wasm").read_bytes()
        (dest / f"{fault}.wasm").write_bytes(w)
        sums.append(f"{hashlib.sha256(w).hexdigest()}  {fault}.wasm")
    (dest / "SHA256SUMS").write_bytes(("\n".join(sorted(sums, key=lambda s: s.split()[1])) + "\n").encode())
    return dest


def check() -> list[str]:
    with tempfile.TemporaryDirectory(prefix="crm-check-") as td:
        res = build(Path(td))
        recipe = load_recipe()
        return compare(Path(td), res["symbols"]) + detached_compare(recipe, build_detached(recipe, Knobs(), Path(td)))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--units")
    ap.add_argument("--layout-from", type=Path, help="link the units at an existing layout.json's bases (subset builds)")
    ap.add_argument("--extra-cflag", action="append")
    ap.add_argument("--drop-cflag", action="append")
    ap.add_argument("--shim-define", action="append")
    ap.add_argument("--src-override", action="append", help="REL=PATH: compile PATH in place of the vendored REL")
    ap.add_argument("--extra-helper", action="append")
    ap.add_argument("--fma", choices=["musl", "naive", "drop"])
    ap.add_argument("--test-need-bump")
    ap.add_argument("--extra-rustflag", action="append")
    ap.add_argument("--drop-rustflag", action="append")
    ap.add_argument("--keep-debug", action="store_true", help="NC only: skip the DWARF strip (the product build refuses it)")
    ap.add_argument("--detached", action="store_true", help="build only the recipe's detached_units")
    ap.add_argument("--fault-blobs", action="store_true", help="rebuild the recipe's fault_blobs (the committed mutants)")
    ap.add_argument("--fault", help="a `fault-<name>` feature of the unit's crate (a mutant blob; needs --out)")
    a = ap.parse_args(argv)
    if a.check:
        problems = check()
        if problems:
            print(f"crm-blob-reproducible: RED ({len(problems)}):", file=sys.stderr)
            for p in problems:
                print("  " + p, file=sys.stderr)
            return 1
        print("crm-blob-reproducible: OK -- the rebuild is byte-identical to the committed blobs, SHA256SUMS and layout.json")
        return 0
    if a.fault_blobs:
        print(f"build_crm_blob: wrote {build_fault_blobs(load_recipe(), a.out)}")
        return 0
    if a.fault:
        a.extra_rustflag = (a.extra_rustflag or []) + [f'--cfg=feature="fault-{a.fault}"']
    knobs = Knobs(a)
    units = a.units.split(",") if a.units else None
    if a.detached:
        # the detached units alone; with --fault a mutant blob for a control (M-2 / M-3, `crates/pyths_sre/faults/`)
        out = a.out or Path(tempfile.mkdtemp(prefix="crm-detached-"))
        recipe = load_recipe()
        built = build_detached(recipe, knobs, out, units)
        if a.out is None:
            for u in recipe["detached_units"]:
                d = ROOT / u["out_dir"]
                d.mkdir(parents=True, exist_ok=True)
                for f in (f"{u['name']}.wasm", "SHA256SUMS", "reserve.json"):
                    shutil.copyfile(Path(built[u["name"]]) / f, d / f)
            shutil.rmtree(out)
        return 0
    if a.out:
        build(a.out, knobs=knobs, only_units=units, layout_from=a.layout_from)
        return 0
    if not knobs.is_product or units:
        raise BuildError("mutation knobs / --units need --out (the committed blob is only ever the product build)")
    with tempfile.TemporaryDirectory(prefix="crm-build-") as td:
        res = build(Path(td))
        BLOB_DIR.mkdir(parents=True, exist_ok=True)
        for p in BLOB_DIR.glob("*.wasm"):
            p.unlink()
        for p in (Path(td) / "blob").glob("*"):
            shutil.copyfile(p, BLOB_DIR / p.name)
        shutil.copyfile(Path(td) / "layout.json", LAYOUT_PATH)
        update_vendored_symbols(res["symbols"])
    print(f"build_crm_blob: wrote {BLOB_DIR.relative_to(ROOT)} + {LAYOUT_PATH.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
