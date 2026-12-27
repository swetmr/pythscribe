#!/usr/bin/env bash
# What the tests start besides cargo, node and CPython, at the versions the repository pins. Every CI job that runs the
# workspace tests or the WASM net calls this (.github/workflows/ci.yml; tests/pythscribe/test_ci_jobs.py holds them to it):
#
#   wasmtime (Python)   crates/pyths_ucd/tests/oracle/wasm_run.py; the WASM net's pip arm
#   binaryen wasm-opt   crates/pyths_codegen_wasm/tests/crm_test.rs and `pyths compile`, through PYTHS_WASM_OPT
#
# The tests have no skip switch: without a tool they fail. Needs `python` (the pinned CPython) on PATH.
set -euo pipefail
cd "$(dirname "$0")/.."

wasmtime="$(grep -E '^wasmtime==[0-9.]+$' tests/pythscribe/data_engine/floor_requirements.txt)" \
  || { echo "ci-test-tools: no exact wasmtime pin in floor_requirements.txt" >&2; exit 1; }
binaryen="$(sed -nE 's/^BINARYEN_VERSION=.*:-(version_[0-9]+)\}"$/\1/p' scripts/pip_suite_gate.sh)"
[ -n "$binaryen" ] || { echo "ci-test-tools: no binaryen pin in scripts/pip_suite_gate.sh" >&2; exit 1; }

case "$RUNNER_OS-$RUNNER_ARCH" in
  Linux-X64)   build=x86_64-linux;   exe=wasm-opt ;;
  macOS-ARM64) build=arm64-macos;    exe=wasm-opt ;;
  Windows-X64) build=x86_64-windows; exe=wasm-opt.exe ;;
  *) echo "ci-test-tools: no binaryen build named for $RUNNER_OS-$RUNNER_ARCH" >&2; exit 1 ;;
esac

python -m pip install "$wasmtime"
curl -fsSL --retry 3 -o "$RUNNER_TEMP/binaryen.tar.gz" \
  "https://github.com/WebAssembly/binaryen/releases/download/$binaryen/binaryen-$binaryen-$build.tar.gz"
( cd "$RUNNER_TEMP" && tar -xzf binaryen.tar.gz && rm binaryen.tar.gz )
opt="$RUNNER_TEMP/binaryen-$binaryen/bin/$exe"
"$opt" --version
echo "PYTHS_WASM_OPT=$opt" >> "$GITHUB_ENV"
