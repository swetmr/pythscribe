// Track-B library-interop behavioral suite — runner.
//
// Usage (from repo root):  node tests/libinterop/run.mjs
//
// Dual-track methodology at library scale: each third-party React library
// has a TSX reference component (the oracle) and a .ps twin (the system
// under test); one vitest spec drives BOTH through identical behavioral
// assertions (mount, interact via user-event, assert). Divergence between
// the two tracks = compiler finding.
//
// Covered (10 packages / 8 spec pairs): @radix-ui/react-dialog,
// @radix-ui/react-dropdown-menu, @radix-ui/react-checkbox,
// class-variance-authority + clsx + tailwind-merge (one shadcn-Button unit),
// lucide-react, react-hook-form, @tanstack/react-query, framer-motion.
//
// Prerequisites:
//   - cargo build --release -p pyths_cli   (or set PYTHS_BIN)
//   - npm install in tests/libinterop      (this runner does it on first use)

import { spawnSync } from 'node:child_process'
import { existsSync, mkdtempSync, readFileSync, readdirSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { basename, dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = dirname(fileURLToPath(import.meta.url))

if (!existsSync(join(HERE, 'node_modules'))) {
  console.log('[libinterop] node_modules missing — running npm install ...')
  const npm = process.platform === 'win32' ? 'npm.cmd' : 'npm'
  const i = spawnSync(npm, ['install', '--no-audit', '--no-fund'], {
    cwd: HERE,
    encoding: 'utf8',
    stdio: 'inherit',
    shell: process.platform === 'win32',
    timeout: 600_000,
  })
  if (i.status !== 0) {
    console.error('[libinterop] npm install failed')
    process.exit(i.status ?? 1)
  }
}

// Run vitest's JS entry via node directly — the .bin shim is a bash script
// that spawnSync cannot exec on Windows.
const VITEST_JS = resolve(HERE, 'node_modules/vitest/vitest.mjs')

// #518 (GTT3): the suite's SHAPE is pinned -- a deleted spec, a dropped track or test, a `.skip` / `.only` / `.todo`
// used to pass GREEN (vitest exits 0 on whatever ran). Read from vitest's own JSON report, never from its console
// text. Update the pins ONLY with a deliberate change to specs/ (the paired control:
// tests/pythscribe/test_gtt3_waiver_pairings.py).
const EXPECTED_SPEC_FILES = 8
const EXPECTED_TESTS = 28

const specs = readdirSync(join(HERE, 'specs')).filter((f) => f.endsWith('.behavior.test.ts')).sort()
const scratch = mkdtempSync(join(tmpdir(), 'libinterop-'))
const report = join(scratch, 'vitest.json')
let r
try {
  r = spawnSync(process.execPath, [VITEST_JS, 'run', '--config', 'vitest.config.ts',
    '--reporter=default', '--reporter=json', `--outputFile.json=${report}`], {
    cwd: HERE,
    encoding: 'utf8',
    timeout: 600_000,
    stdio: 'inherit',
    env: { ...process.env },
  })
  const problems = []
  if (specs.length !== EXPECTED_SPEC_FILES) {
    problems.push(`specs/ holds ${specs.length} *.behavior.test.ts files, run.mjs pins EXPECTED_SPEC_FILES=${EXPECTED_SPEC_FILES}`)
  }
  if (!existsSync(report)) {
    problems.push('vitest wrote no JSON report')
  } else {
    const j = JSON.parse(readFileSync(report, 'utf8'))
    const ran = (j.testResults ?? []).map((t) => basename(t.name)).sort()
    const missing = specs.filter((f) => !ran.includes(f))
    if (missing.length) problems.push(`spec files that did not run: ${missing.join(', ')}`)
    if (ran.length !== EXPECTED_SPEC_FILES) problems.push(`${ran.length} spec files ran, pinned ${EXPECTED_SPEC_FILES}`)
    if (j.numTotalTests !== EXPECTED_TESTS) problems.push(`${j.numTotalTests} tests collected, pinned EXPECTED_TESTS=${EXPECTED_TESTS}`)
    // every collected test passed: a failure, a skip, a todo or an `.only`-narrowed run all leave passed < collected
    if (j.numPassedTests !== j.numTotalTests) {
      problems.push(`${j.numPassedTests} of ${j.numTotalTests} collected tests passed ` +
        `(failed ${j.numFailedTests ?? 0}, skipped ${j.numPendingTests ?? 0}, todo ${j.numTodoTests ?? 0})`)
    }
  }
  if (problems.length) {
    console.error(`[libinterop] SUITE SHAPE RED:\n  - ${problems.join('\n  - ')}`)
    process.exit(1)
  }
} finally {
  rmSync(scratch, { recursive: true, force: true })
}
if (r.status !== 0) process.exit(r.status ?? 1)
console.log(`[libinterop] PASS ${EXPECTED_TESTS} tests / ${EXPECTED_SPEC_FILES} spec files (pinned)`)
