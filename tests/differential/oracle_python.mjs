// THE CPython differential-oracle resolver — the ONE place every live-CPython
// lane resolves its interpreter (docs/python-oracle-policy.md).
//
// The pinned oracle is CPython 3.14.7. CI installs it via actions/setup-python
// so plain `python` on PATH *is* the oracle there. Locally, machines often
// default `python` to something else — set PYTHS_ORACLE_PYTHON to target the
// pinned interpreter explicitly:
//
//   PYTHS_ORACLE_PYTHON="py -3.14"   (Windows launcher)
//   PYTHS_ORACLE_PYTHON=python3.14   (POSIX)
//
// The value is whitespace-split into argv so launcher forms work. EVERY
// differential-oracle lane that spawns live CPython (the semantic corpus, the
// shared harness behind the fuzz/identifier generators, the i64-boundary and
// Livermore differentials, and the format-spec differential) MUST route through
// this module — benchmark reference-runners under examples/ are NOT oracle lanes
// and are out of scope. A lane
// spawning bare "python" itself silently escapes the pin (the bug this module
// removes: four independent copies, only one of which honored the env var).

import { execFileSync, spawnSync } from "node:child_process";

/** Resolve the oracle interpreter once. */
const ORACLE_ARGV = (process.env.PYTHS_ORACLE_PYTHON || "python")
    .trim()
    .split(/\s+/);

/** Executable name/path of the oracle CPython (argv[0]). Module-private: a
 *  lane that spawned it directly would escape the env pin below (#490s r5). */
const ORACLE_BIN = ORACLE_ARGV[0];

/** Leading interpreter args (e.g. `["-3.14"]` for the Windows launcher). */
const ORACLE_PRE_ARGS = ORACLE_ARGV.slice(1);

/** Human-readable form for log/skip messages. */
export const ORACLE_DISPLAY = ORACLE_ARGV.join(" ");

// THE oracle ENV authority (#490s r5). CPython randomizes str/bytes hashing per
// process, so the iteration order — and therefore the repr — of a set or a
// frozenset holding strs varies run to run (e.g. `{'c', 1, 2, 3}` vs
// `{1, 2, 3, 'c'}`). An unpinned oracle makes every such corpus row a ~1-in-N
// flake on the release cpython-differential gate. PYTHONHASHSEED=0 is the same
// pin the conformance harness uses (tests/conformance/harness.py
// ORACLE_FIXED_ENV). It is applied LAST, so neither the caller's opts.env nor
// the ambient environment can unpin it.
//
// PYTHS_ORACLE_HASHSEED overrides the seed value ONLY for the paired negative
// control (a seed that yields the other order must turn the row RED); it is
// announced on stderr so it can never pass silently on a gate run.
const HASHSEED = process.env.PYTHS_ORACLE_HASHSEED ?? "0";
if (HASHSEED !== "0") {
    process.stderr.write(`[oracle] WARNING: PYTHONHASHSEED=${HASHSEED} (control override; not the pinned 0)
`);
}
export const ORACLE_ENV_PIN = Object.freeze({ PYTHONHASHSEED: HASHSEED });

/** The env every oracle spawn runs under: ambient + the caller's extras, with
 *  the pin applied last. */
export function oracleEnv(extra = {}) {
    return { ...process.env, ...extra, ...ORACLE_ENV_PIN };
}

function withPin(opts = {}) {
    return { ...opts, env: oracleEnv(opts.env || {}) };
}

/** THE spawn helpers. Every live-CPython oracle call goes through one of these;
 *  the interpreter argv and the env pin are both applied here, and nowhere else. */
export function spawnOracle(args, opts = {}) {
    return spawnSync(ORACLE_BIN, [...ORACLE_PRE_ARGS, ...args], withPin(opts));
}

export function execOracle(args, opts = {}) {
    return execFileSync(ORACLE_BIN, [...ORACLE_PRE_ARGS, ...args], withPin(opts));
}

// THE way to run a Python PROGRAM (source text) under the oracle. Every lane that runs a corpus row's program goes
// through here, never through `spawnOracle(["-c", program])`:
//  - the program goes in on STDIN, never on the command line: Windows caps a command line at 32,767 characters and
//    a corpus program can be larger (jsc1_r3e_escape_context is 113 KB; spawning it with `-c` fails on Windows before
//    CPython starts);
//  - stdout writes "\n" on every host: Windows text-mode stdout turns print()'s "\n" into "\r\n", which no other
//    host does (it shows in the j1x_builtin_print* rows);
//  - the driver binds no name in __main__, compiles the program as "<string>" (as `-c` does) and execs it in
//    __main__'s own namespace, so sys.argv stays ["-c"]. The one observable difference from `-c` is one extra
//    frame below the program's module frame; no corpus row inspects frames;
//  - the program is read as UTF-8 bytes, whatever the host's stdin encoding.
const PROGRAM_DRIVER = "__import__('sys').stdout.reconfigure(newline='\\n');"
    + "exec(compile(__import__('sys').stdin.buffer.read().decode('utf-8'),'<string>','exec'))";
export function spawnOracleProgram(code, opts = {}) {
    return spawnOracle(["-c", PROGRAM_DRIVER], { ...opts, input: code });
}
