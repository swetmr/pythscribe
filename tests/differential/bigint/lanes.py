"""The shipped-path lanes shared by the bigint-completion SPOT runner and PBTs.

  oracle   live CPython (PYTHS_ORACLE_PYTHON, e.g. "py -3.14") on the program
  js       `pyths run prog.ps` (the inline-runtime path)
  pkg      `pyths compile --target js` + node, the npm package runtime (runtime/src, or a mutant copy)
  jswasm   `pyths compile --target js+wasm --verbose` + node (the npm js+wasm lane, #358 twin re-run)
  pip      the program under CPython with this worktree's `pythscribe` (`wasm(f)`, the data engine)

Every process goes through tests/conformance/spawn.run_capped (1 GiB, a timeout, <= 4 at once).
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO / "tests" / "conformance"))
import spawn  # noqa: E402

EXE = "pyths.exe" if sys.platform == "win32" else "pyths"
PYTHS = Path(os.environ.get("PYTHSCRIBE_PYTHS") or (REPO / "target" / "release" / EXE))
RUNTIME_DIR = REPO / "runtime"
TIMEOUT = 60
OUT_LIMIT = 64 * 1024 * 1024

RUNNER = """\
import { pathToFileURL } from "node:url";
try {
  await import(pathToFileURL(process.argv[2]).href);
} catch (e) {
  let name = e && e.constructor && (e.constructor.__name__ || e.constructor.name);
  console.log("UNCAUGHT " + name + ": " + (e && e.message));
  process.exit(1);
}
"""


def _runtime_export(sub: str, runtime_dir: Path) -> Path:
    index = runtime_dir / "src" / "index.js"
    if not sub:
        return index
    pkg = json.loads((runtime_dir / "package.json").read_text(encoding="utf-8"))
    tgt = pkg.get("exports", {}).get("." + sub)
    if isinstance(tgt, str):
        return (runtime_dir / tgt).resolve()
    return (index.parent / (sub.lstrip("/") + ".js")).resolve()


def rewire(path: Path, runtime_dir: Path = RUNTIME_DIR) -> None:
    js = path.read_text(encoding="utf-8")
    # #534 C6: the CR link prologue is a side-effect import (`import "pyths-runtime/crm/<f>";`);
    # normalise it to the `from` form so the rewrite below resolves it like every other subpath
    js = re.sub(r'^import "pyths-runtime/', 'import {} from "pyths-runtime/', js, flags=re.M)
    js = re.sub(r'from\s+["\']pyths-runtime(/[\w/.-]+)?["\']',
                lambda m: f'from "{_runtime_export(m.group(1) or "", runtime_dir).as_uri()}"', js)
    path.write_text(js, encoding="utf-8")


def _first_error(text: str) -> str:
    line = next((l for l in text.splitlines() if "rror" in l), text.strip()[-200:])
    return re.sub(r"\x1b\[[0-9;]*m", "", line).strip()[:300]


def oracle(prog: str, work: Path, timeout: int = TIMEOUT) -> str:
    work = work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    p = work / "oracle.py"
    p.write_text(prog, encoding="utf-8", newline="\n")
    env = {**os.environ, "PYTHONHASHSEED": "0", "PYTHONIOENCODING": "utf-8"}
    rc, out, err = spawn.run_capped(spawn.oracle_argv() + ["-X", "utf8", str(p)], cwd=str(work),
                                    env=env, timeout=timeout, oracle=True, out_limit=OUT_LIMIT)
    if rc != 0:
        raise SystemExit(f"oracle failed in {work}: rc={rc}\n{err[-800:]}")
    return out.replace("\r\n", "\n")


def lane_js(prog: str, work: Path, timeout: int = TIMEOUT) -> tuple[str, list[str]]:
    work = work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    p = work / "prog.ps"
    p.write_text(prog, encoding="utf-8", newline="\n")
    rc, out, err = spawn.run_capped([str(PYTHS), "run", str(p)], cwd=str(work),
                                    env={**os.environ, "PYTHS_NO_CACHE": "1"}, timeout=timeout,
                                    out_limit=OUT_LIMIT)
    out = out.replace("\r\n", "\n")
    if rc != 0 and not out:
        return f"<rc={rc}> {_first_error(err)}\n", []
    return out, []


def _compiled(prog: str, work: Path, target: str, runtime_dir: Path, timeout: int,
              patch_glue=None) -> tuple[str, list[str]]:
    work = work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    p = work / "prog.ps"
    p.write_text(prog, encoding="utf-8", newline="\n")
    js = work / "prog.js"
    for stale in (js, js.with_suffix(".glue.js"), js.with_suffix(".wasm")):
        if stale.exists():
            stale.unlink()
    env = {**os.environ, "PYTHS_NO_CACHE": "1"}
    rc, so, se = spawn.run_capped([str(PYTHS), "compile", str(p), "--target", target, "-o", str(js),
                                   "--verbose", "--no-dts"], cwd=str(work), env=env, timeout=timeout)
    log = so + se
    admitted = sorted(set(re.findall(r"WASM: (\w+)", log)))
    if rc != 0 or not js.exists():
        return f"<compile rc={rc}> {_first_error(log)}\n", admitted
    rewire(js, runtime_dir)
    glue = js.with_suffix(".glue.js")
    if glue.exists():
        rewire(glue, runtime_dir)
        if patch_glue:
            glue.write_text(patch_glue(glue.read_text(encoding="utf-8")), encoding="utf-8")
    (work / "run.mjs").write_text(RUNNER, encoding="utf-8")
    rc, out, err = spawn.run_capped(["node", str(work / "run.mjs"), str(js)], cwd=str(work),
                                    env=env, timeout=timeout, out_limit=OUT_LIMIT)
    out = out.replace("\r\n", "\n")
    if rc != 0 and not out:
        out = f"<rc={rc}> {_first_error(err)}\n"
    return out, admitted


def lane_pkg(prog: str, work: Path, runtime_dir: Path = RUNTIME_DIR,
             timeout: int = TIMEOUT) -> tuple[str, list[str]]:
    return _compiled(prog, work, "js", runtime_dir, timeout)


def lane_jswasm(prog: str, work: Path, runtime_dir: Path = RUNTIME_DIR, timeout: int = TIMEOUT,
                patch_glue=None) -> tuple[str, list[str]]:
    return _compiled(prog, work, "js+wasm", runtime_dir, timeout, patch_glue)


def lane_pip(prog: str, work: Path, timeout: int = 2 * TIMEOUT) -> tuple[str, list[str]]:
    work = work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    p = work / "pip_prog.py"
    p.write_text(prog, encoding="utf-8", newline="\n")
    import shutil
    cache = work / "artifact_cache"  # fresh per run: the artifact cache is keyed by kernel source only
    if cache.exists():
        shutil.rmtree(cache)
    env = {**os.environ, "PYTHONPATH": str(REPO), "PYTHSCRIBE_PYTHS": str(PYTHS),
           "PYTHONIOENCODING": "utf-8", "PYTHSCRIBE_CACHE": str(cache)}
    rc, out, err = spawn.run_capped(spawn.oracle_argv() + ["-X", "utf8", str(p)], cwd=str(work),
                                    env=env, timeout=timeout, out_limit=OUT_LIMIT)
    out = out.replace("\r\n", "\n")
    if rc != 0:
        out += f"<rc={rc}> {err.strip()[-300:]}\n"
    return out, []


def mutant_runtime(dest: Path, patches: list[tuple[str, str, str]]) -> Path:
    """A copy of runtime/ under `dest` with each (relative file, old, new) patch applied EXACTLY
    once (a patch that does not apply is an error: a control that cannot bite is vacuous)."""
    import shutil
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(RUNTIME_DIR / "src", dest / "src", ignore=shutil.ignore_patterns("*.map", "*.test.mjs"))
    shutil.copy2(RUNTIME_DIR / "package.json", dest / "package.json")
    if (RUNTIME_DIR / "asyncio.js").exists():
        shutil.copy2(RUNTIME_DIR / "asyncio.js", dest / "asyncio.js")
    for rel, old, new in patches:
        f = dest / "src" / rel
        text = f.read_text(encoding="utf-8")
        if text.count(old) != 1:
            raise SystemExit(f"mutant patch does not apply exactly once to {rel}: {old[:80]!r}")
        f.write_text(text.replace(old, new), encoding="utf-8")
    return dest


def compare_lines(want: str, got: str, limit: int = 5) -> tuple[int, list[str]]:
    w, g = want.splitlines(), got.splitlines()
    bad, shown = 0, []
    for i in range(max(len(w), len(g))):
        a = w[i] if i < len(w) else "<missing>"
        b = g[i] if i < len(g) else "<missing>"
        if a != b:
            bad += 1
            if len(shown) < limit:
                shown.append(f"line {i + 1}: CPython {a[:160]!r} vs pyths {b[:160]!r}")
    return bad, shown
