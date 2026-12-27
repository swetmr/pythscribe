"""Fake executables in these test files are started only through a platform-aware launcher (REVIEW A1).

A test fixture that writes an extensionless `#!` file and marks it executable starts on POSIX (execve reads the
`#!`) and NOT on Windows (CreateProcess starts a PE image or a `.cmd`/`.bat`; anything else is WinError 193), so a
row built on it tests "could not be started" on Windows instead of its own behaviour. The one launcher authority
is `tools/evidence/factory.py::launcher` (Python) and its JavaScript twin `tests/e2e/web_parity/lib.mjs::
fixtureLauncher`; both write a `.cmd` on Windows and an executable `#!/bin/sh` that execs an interpreter on POSIX.

The scan: in each file below, outside the launcher authority, no statement marks a file executable (the step that
makes an extensionless shebang file startable). A line that sets the bit for a file that is FOUND but never started
carries the marker `fixture-launcher-scan: found, never started`. Control: a planted shebang fixture is found.

JavaScript rule (round 4): Node will not spawn a `.cmd`/`.bat` without a shell on Windows (EINVAL), so a Node caller
starts a fixture through the launch description's `command`/`args` (`spawnLauncher`), never by its on-disk `.file`
and never by a `.cmd`/`.bat` name. In each JavaScript file below, no `spawn`/`spawnSync`/`execFile`/`execFileSync`/
`exec`/`execSync`/`fork` call's program is a launcher's `.file` or a `.cmd`/`.bat` literal; a deliberate control
line carries `fixture-launcher-scan: control`. Planted violations go RED.
"""
from __future__ import annotations

import re
from pathlib import Path

from _dev_tree import present

REPO = Path(__file__).resolve().parents[2]

# the test and fixture files of the WASM-admission / build-tooling package (the files that start executables)
SCANNED = present([
    "tests/pythscribe/data_engine/test_inventory_authenticity_640.py",
    "tests/pythscribe/test_wheel_m7.py",
    "tests/e2e/web_parity/lib.mjs",
    "tests/e2e/web_parity/lib.test.mjs",
    "tests/e2e/web_parity/dom_parity.mjs",
    "packages/vite-plugin-pyths/test-e2e-outputs.mjs",
    "packages/next-plugin-pyths/test-e2e-outputs.mjs",
    "packages/next-plugin-pyths/test-rewrite-imports.mjs",
    "packages/vite-plugin-pyths/test-deps-record.mjs",
    "packages/vite-plugin-pyths/test-v8-oracle.mjs",
    "plans/sweep10/deps_corpus_444.mjs",
])
# the launcher authority's own body, where the executable bit IS set (POSIX arm)
AUTHORITY = {"tests/e2e/web_parity/lib.mjs": re.compile(r"export function fixtureLauncher\(.*?\n\}\n", re.S)}
EXEMPT = "fixture-launcher-scan: found, never started"
# a statement that marks a file executable: JS `chmodSync(`/`fs.chmod(`, Python `.chmod(` / `os.chmod(` with an
# execute bit (a mode with 1, 5 or 7 in an octal digit, or a `stat.S_IX*` flag)
MARKS_EXECUTABLE = re.compile(r"chmod(?:Sync)?\s*\((?:[^()]|\([^()]*\))*?(?:0o[0-7]*[157][0-7]*|S_IX[A-Z]+|0?[0-7]*[157][0-7]{2}\b)")


# a Node spawn's PROGRAM (its first argument, one level of nested calls allowed), and what it may not be: a
# launcher's on-disk file or a batch-file name
JS_SPAWN_PROGRAM = re.compile(
    r"\b(?:spawnSync|spawn|execFileSync|execFile|execSync|exec|fork)\s*\(\s*((?:[^,()]|\([^()]*\))*)")
JS_BAD_PROGRAM = re.compile(r"\.file\b|\.(?:cmd|bat)[\"'`]")
JS_CONTROL = "fixture-launcher-scan: control"


# a name bound to a launcher (`const w = writeLoggingWrapper(...)`, `let host = fixtureLauncher(...)`): spawning the
# name itself is round 3's launch (the value was a `.cmd` path on Windows)
JS_LAUNCHER_BINDING = re.compile(r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:fixtureLauncher|writeLoggingWrapper)\s*\(")


def js_violations(rel: str, text: str) -> list[str]:
    if not rel.endswith((".mjs", ".js")):
        return []
    bound = set(JS_LAUNCHER_BINDING.findall(text))

    def bad(program: str) -> bool:
        return bool(JS_BAD_PROGRAM.search(program)) or program.strip() in bound

    return [f"{rel}:{n}: {line.strip()}" for n, line in enumerate(text.splitlines(), 1)
            if JS_CONTROL not in line and any(bad(m.group(1)) for m in JS_SPAWN_PROGRAM.finditer(line))]


def violations(rel: str, text: str) -> list[str]:
    auth = AUTHORITY.get(rel)
    if auth is not None:
        text = auth.sub("", text)
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        if MARKS_EXECUTABLE.search(line) and EXEMPT not in line:
            out.append(f"{rel}:{n}: {line.strip()}")
    return out


def test_no_extensionless_shebang_fixture_outside_the_launcher():
    found = []
    for rel in SCANNED:
        p = REPO / rel
        assert p.is_file(), rel
        found += violations(rel, p.read_text(encoding="utf-8"))
    assert found == [], "\n".join(found)


def test_no_node_spawn_of_a_launcher_file_or_batch_name():
    found = []
    for rel in SCANNED:
        found += js_violations(rel, (REPO / rel).read_text(encoding="utf-8"))
    assert found == [], "\n".join(found)


def test_control_a_planted_node_spawn_of_a_launcher_file_is_found():
    """Round 3's launch (Codex r3: the `.cmd` path spawned with shell:false) and its sibling forms go RED."""
    rel = "tests/e2e/web_parity/lib.test.mjs"
    text = (REPO / rel).read_text(encoding="utf-8")
    for plant in [
        '        const r = spawnSync(w.file, ["-e", prog], { encoding: "utf8", shell: false });\n',
        '        execFileSync(launch.file, ["5"]);\n',
        '        spawn("C:/x/pyths.cmd", []);\n',
        "        const r = execFile(`${dir}/w.bat`, []);\n",
        '        spawnSync(join(d, "pyths.cmd"), ["5"]);\n',
    ]:
        assert js_violations(rel, text + plant), plant
    # round 3's own file (the launcher's value spawned directly) is found
    r3 = ("const w = writeLoggingWrapper({ launcherDir: d });\n"
          "const r = spawnSync(w, [\"-e\", prog], { encoding: \"utf8\", shell: false });\n"
          "const host = fixtureLauncher(d, \"z\", script);\nspawnSync(host, [\"5\"], { shell: false });\n")
    assert len(js_violations(rel, r3)) == 2
    # the Node start through the description, and an exempt control line, are not violations
    assert js_violations(rel, "spawnLauncher(w, ['5']);\nspawnSync(w.command, [...w.args]);\n") == []
    assert js_violations(rel, f"spawnSync(host.file, []);  // {JS_CONTROL}\n") == []


def test_the_launcher_authorities_exist_and_are_platform_aware():
    lib = (REPO / "tests/e2e/web_parity/lib.mjs").read_text(encoding="utf-8")
    body = AUTHORITY["tests/e2e/web_parity/lib.mjs"].search(lib)
    assert body and 'platform === "win32"' in body.group(0) and ".cmd" in body.group(0)
    factory = (REPO / "tools/evidence/factory.py").read_text(encoding="utf-8")
    assert 'exe = d / f"{name}.cmd"' in factory and "def launcher(" in factory


def test_control_a_planted_shebang_fixture_is_found():
    """Each planted form of round 2's fixture goes RED in each language; the authority's body is the only exemption,
    and an exempt line must carry the marker."""
    plants = {
        "tests/pythscribe/data_engine/test_inventory_authenticity_640.py": [
            '    exe.write_text("#!/bin/sh\\nexit 1\\n")\n    exe.chmod(0o755)\n',
            "    os.chmod(exe, stat.S_IXUSR | 0o600)\n",
            "    exe.chmod(0o700)\n",
        ],
        "tests/e2e/web_parity/lib.test.mjs": [
            '        writeFileSync(t, "#!/bin/sh\\nexit 0\\n");\n        chmodSync(t, 0o755);\n',
            "        fs.chmodSync(join(d, \"real\"), 0o775);\n",
        ],
        "tests/e2e/web_parity/lib.mjs": ["export function other() {\n    chmodSync(x, 0o755);\n}\n"],
    }
    for rel, forms in plants.items():
        text = (REPO / rel).read_text(encoding="utf-8")
        for plant in forms:
            assert violations(rel, text + "\n" + plant), (rel, plant)
    # a non-executable mode is not a launcher step
    assert violations("x.py", "p.chmod(0o644)\n") == []
    assert violations("x.py", f"p.chmod(0o755)  # {EXEMPT}\n") == []
