"""#534 C6 shared lane support: compile a `.ps` program with the SHIPPED `pyths`, run it on the JS lanes, and
build the runtime copies (clean, mutated or ABLATED) each lane loads.

Lanes (validation "Lanes", JS rows):
  js-run    `pyths run` (the inline runtime + the package the binary materialises);
  js-node / js-bun / js-deno   `pyths compile --target js` + an installed copy of `runtime/` (P-N);
  js-nowasm `node --jitless` over the js-node layout (no `WebAssembly` global).
A MUTANT is applied to a scratch COPY of `runtime/` (never to a committed file): each paired control is a
sandwich in one run (clean GREEN, mutant RED).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
RUNTIME = REPO / "runtime"
PYTHS = Path(os.environ.get("PYTHSCRIBE_PYTHS") or REPO / "target" / "release" / ("pyths.exe" if os.name == "nt" else "pyths"))
ORACLE = os.environ.get("PYTHS_ORACLE_PYTHON", "py -3.14").split()

HOSTS = {
    "js-node": ["node"],
    "js-bun": ["bun"],
    "js-deno": ["deno", "run", "-A"],
    "js-nowasm": ["node", "--jitless"],
}


def have(lane: str) -> bool:
    return shutil.which(HOSTS[lane][0]) is not None


def install_runtime(dst: Path, mutate: list[tuple[str, str, str]] | None = None, ablate: bool = False) -> Path:
    """Copy the shipped runtime package to `dst/node_modules/pyths-runtime` (+ a `type: module` package.json),
    apply `mutate` = [(path under runtime/, old, new)] (each `old` must occur), and with `ablate` delete
    `src/crm/` (the crm-ablated baseline of NC-C24)."""
    pkg = dst / "node_modules" / "pyths-runtime"
    if pkg.exists():
        shutil.rmtree(pkg)
    pkg.mkdir(parents=True)
    shutil.copy2(RUNTIME / "package.json", pkg / "package.json")
    shutil.copy2(RUNTIME / "asyncio.js", pkg / "asyncio.js")
    shutil.copytree(RUNTIME / "src", pkg / "src", ignore=shutil.ignore_patterns("*.test.mjs", "*.test.js", "fixtures"))
    for rel, old, new in mutate or []:
        p = pkg / rel
        text = p.read_text(encoding="utf-8")
        assert old in text, f"mutant anchor not found in {rel}: {old[:80]!r}"
        p.write_text(text.replace(old, new, 1), encoding="utf-8", newline="\n")
    if ablate:
        shutil.rmtree(pkg / "src" / "crm")
    (dst / "package.json").write_text('{"type": "module"}\n', encoding="utf-8")
    return pkg


def pyths(*args, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([str(PYTHS), *map(str, args)], capture_output=True, text=True, cwd=cwd,
                          encoding="utf-8", errors="replace", timeout=300)


def compile_js(d: Path, name: str, src: str) -> Path:
    (d / f"{name}.ps").write_text(src, encoding="utf-8", newline="\n")
    r = pyths("compile", d / f"{name}.ps", "--target", "js", "--no-dts", "--force", "-o", d / f"{name}.js")
    assert r.returncode == 0, r.stderr
    return d / f"{name}.js"


def run_lane(lane: str, d: Path, entry: str = "main.js") -> subprocess.CompletedProcess:
    return subprocess.run([*HOSTS[lane], entry], capture_output=True, text=True, cwd=d,
                          encoding="utf-8", errors="replace", timeout=300)


def run_ps(d: Path, src: str, name: str = "main") -> subprocess.CompletedProcess:
    """The js-run lane: the shipped `pyths run`."""
    (d / f"{name}.ps").write_text(src, encoding="utf-8", newline="\n")
    return pyths("run", d / f"{name}.ps", cwd=d)


def cpython(d: Path, src: str, name: str = "oracle") -> subprocess.CompletedProcess:
    p = d / f"{name}.py"
    p.write_text(src, encoding="utf-8", newline="\n")
    return subprocess.run([*ORACLE, str(p)], capture_output=True, text=True, encoding="utf-8", timeout=300)


def outcome_program(rows: list[str], header: str = "import math\nimport operator\n") -> str:
    """A program that prints, per row expression, its epr or the
    exception class name (epr is the shortest round-trip text, so it is bit-exact for every non-NaN float and keeps\n    the sign of zero). The same text runs under CPython and on every JS lane."""
    out = [header, "def show(tag, f):", "    try:", "        r = f()",
           "        print(tag, 'V', repr(r))",
           "    except Exception as e:", "        print(tag, 'E', type(e).__name__)",
           # sweep18b A22: a refusal is a BaseException subclass (runtime.js `__PY_BASE_ONLY_NAMES`, joined by LINC
           # V1 M1 f502fb561): `except Exception` never swallows it, so a channel-R row must be caught here
           "    except BaseException as e:", "        print(tag, 'E', type(e).__name__)", ""]
    for i, e in enumerate(rows):
        out.append(f"show({i}, lambda: {e})")
    return "\n".join(out) + "\n"


def lines_by_tag(stdout: str) -> dict[str, str]:
    d = {}
    for line in stdout.splitlines():
        tag, _, rest = line.partition(" ")
        d[tag] = rest
    return d


def json_lines(stdout: str) -> list[dict]:
    return [json.loads(l) for l in stdout.splitlines() if l.startswith("{")]
