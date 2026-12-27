"""A dotted import inside a class: `import __p.q` imports the module `__p.q` and binds the class-private
name of its first component (`_K__p`); `import __p.q as __r` binds the private alias. Every row runs
through the shipped compile path with the module supplied by `pyths.toml` `[npm.imports]` (the way a
program reaches a module of that name) and against CPython importing a real package of that name.

Each program also defines, at module level, a decoy object under the import's first component and
under every spelling a class of the program could mangle it to, each carrying a different `answer`:
reading any of them instead of the imported module shows up as a wrong value.

  python3.14 tests/differential/private_dotted_import_621.py <pyths binary> [<pyths binary> ...]

Prints, per binary, how many rows match CPython, how many are refused at compile time because the
package name is a dunder (`__p__`: the compiler refuses an import whose head is a dunder name, in or
out of a class), and each other row that does not match. Exit status 1 when a binary has such a row.
"""
import os
import pathlib
import subprocess
import sys
import tempfile

RUNTIME = pathlib.Path(__file__).resolve().parents[2] / "runtime"
NAMES = ["__p", "__p_", "__p__", "_p", "__"]
# (id, class headers outermost first, expression reaching the class)
SHAPES = [
    ("single", ["class K:"], "K"),
    ("sub", ["class Base:", "class K(Base):"], "K"),
    ("nested", ["class Outer:", "    class K:"], "Outer.K"),
    ("lead", ["class __Lead:"], "__Lead"),
    ("under", ["class ___:"], "___"),
]
PREFIXES = ["", "_K", "_Base", "_Outer", "_Lead"]
# (id, method body; `@n@` is the package name). Each returns the imported module's `answer`.
FORMS = [
    ("plain", "import @n@.q\nreturn @n@.q.answer"),
    # (only the leaf: an intermediate package's own attributes are not loaded by the compiled
    # import, for any name)
    ("deeper", "import @n@.q.r\nreturn @n@.q.r.answer"),
    ("alias", "import @n@.q as @n@r\nreturn @n@r.answer"),
    ("twice", "import @n@.q\nimport @n@.q\nreturn @n@.q.answer"),
    ("nested_function", "def inner():\n    import @n@.q\n    return @n@.q.answer\nreturn inner()"),
    # The import's store REBINDS a name the scope already holds (CPython: an ordinary store of the
    # first component): a local or a parameter, spelled as the import spells it or as class `K`
    # mangles it by hand (`_K@n@`: the same binding inside `K`, another name elsewhere).
    ("local_then_import", "@n@ = 0\nimport @n@.q\nreturn @n@.q.answer"),
    ("handmangled_local_then_import", "_K@n@ = 0\nimport @n@.q\nreturn @n@.q.answer"),
    ("param_then_import", "import @n@.q\nreturn @n@.q.answer", "@n@=0"),
    ("handmangled_param_then_import", "import @n@.q\nreturn @n@.q.answer", "_K@n@=0"),
    ("local_then_import_nested_function",
     "def inner(@n@=1):\n    import @n@.q\n    return @n@.q.answer\nreturn inner()"),
    ("import_then_local", "import @n@.q\nv = @n@.q.answer\n@n@ = 5\nreturn (v, @n@)"),
    ("local_read_then_import", "@n@ = 3\nw = @n@\nimport @n@.q\nreturn (w, @n@.q.answer)"),
    # A head a PLAIN import already bound in the scope is an immutable ES module namespace: the
    # compiler refuses the dotted import (for any name), which the summary counts apart.
    ("plain_import_then_dotted", "import @n@\nimport @n@.q\nreturn @n@.q.answer"),
]


def program(name, shape, form):
    _, headers, cexpr = shape
    body = form[1].replace("@n@", name)
    lines = ["class Box:", "    pass"]
    for p in PREFIXES:
        decoy = p + name
        lines += [f"{decoy} = Box()", f"{decoy}.q = Box()", f"{decoy}.q.answer = 'decoy {decoy}'",
                  f"{decoy}.q.r = Box()", f"{decoy}.q.r.answer = 'decoy {decoy}'"]
    depth = 0
    for h in headers:
        lines.append(h)
        depth = len(h) - len(h.lstrip()) + 4
        if h is not headers[-1] and not h.startswith(" "):
            lines.append(" " * depth + "pass")
    pad = " " * depth
    params = ", " + form[2].replace("@n@", name) if len(form) > 2 else ""
    lines.append(pad + f"def f(self{params}):")
    lines += [pad + "    " + ln for ln in body.splitlines()]
    lines.append(f"print(repr({cexpr}().f()))")
    return "\n".join(lines) + "\n"


def package(root, name):
    pkg = root / name
    (pkg / "q").mkdir(parents=True, exist_ok=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "q" / "__init__.py").write_text("answer = 7\n", encoding="utf-8")
    (pkg / "q" / "r.py").write_text("answer = 8\n", encoding="utf-8")
    (root / "q.mjs").write_text("export const answer = 7;\n", encoding="utf-8")
    (root / "r.mjs").write_text("export const answer = 8;\n", encoding="utf-8")
    (root / "p.mjs").write_text("export const q = { answer: 7 };\n", encoding="utf-8")
    (root / "pyths.toml").write_text(
        f'[npm.imports]\n"{name}" = "./p.mjs"\n"{name}.q" = "./q.mjs"\n"{name}.q.r" = "./r.mjs"\n',
        encoding="utf-8")
    nm = root / "node_modules"
    nm.mkdir(exist_ok=True)
    link = nm / "pyths-runtime"
    if not link.exists():
        link.symlink_to(RUNTIME, target_is_directory=True)


def run_cpython(root, src):
    p = subprocess.run([sys.executable, str(src)], capture_output=True, text=True, cwd=root)
    return p.stdout.strip() if p.returncode == 0 else "<error> " + p.stderr.strip().splitlines()[-1]


def run_ours(binary, root, src):
    out = src.with_suffix(".mjs")
    c = subprocess.run([binary, "compile", str(src), "-o", str(out)], capture_output=True, text=True,
                       cwd=root, env={**os.environ, "NO_COLOR": "1"})
    if c.returncode != 0:
        return "<compile error> " + (c.stderr.strip() or c.stdout.strip())[-300:]
    p = subprocess.run(["node", str(out)], capture_output=True, text=True, cwd=root)
    if p.returncode != 0:
        lines = [ln for ln in p.stderr.splitlines() if "Error" in ln]
        return "<error> " + (lines[0] if lines else p.stderr.strip()[-200:])
    return p.stdout.strip()


def main():
    binaries = sys.argv[1:]
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        for name in NAMES:
            root = pathlib.Path(tmp) / f"pkg{NAMES.index(name)}"
            root.mkdir()
            package(root, name)
            for shape in SHAPES:
                for form in FORMS:
                    rid = f"{shape[0]}__{form[0]}__{name}"
                    src = root / f"{rid.replace('__', '_')}.py"
                    src.write_text(program(name, shape, form), encoding="utf-8")
                    rows.append((rid, root, src, run_cpython(root, src)))
        bad = False
        for binary in binaries:
            diff = []
            refused = 0
            plain = 0
            for rid, root, src, want in rows:
                got = run_ours(binary, root, src)
                if got == want:
                    continue
                if rid.endswith("__p__") and got.startswith("<compile error>"):
                    refused += 1
                    continue
                if "__plain_import_then_dotted__" in rid and got.startswith("<compile error>") \
                        and "immutable" in got:
                    plain += 1
                    continue
                diff.append((rid, want, got))
            match = len(rows) - len(diff) - refused - plain
            print(f"{binary}: {match} of {len(rows)} rows match CPython, {refused} refused (dunder "
                  f"package name), {plain} refused (a plain import's namespace as the head), {len(diff)} differ")
            for rid, want, got in diff:
                print(f"   {rid}: CPython {want} | ours {got}")
            bad = bad or bool(diff)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
