#!/usr/bin/env bash
# The #730 r4 named programs (and the issue program) through every host: `run_named.sh PYTHS [FAULT]` prints one line per (program, host).
# CPython 3.14.7 is the oracle (PYTHS_ORACLE_PYTHON); `equal` means stdout, the last exception line and the exit code match.
set -u
B="$1"; F="${2:-}"; PRE=("$B"); [ -n "$F" ] && PRE+=(--test-fault "$F")
D="$(mktemp -d)"; HERE="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$D/node_modules"; ln -s "$HERE/../../../../runtime" "$D/node_modules/pyths-runtime"
for p in "$HERE"/*.py; do
  n="$(basename "$p")"; cp "$p" "$D/p.py"; cd "$D"; rm -f b.mjs c.js
  want="$(${PYTHS_ORACLE_PYTHON:-python3.14} p.py 2>&1 | grep -v '^  \|^Traceback' ; echo "rc=${PIPESTATUS[0]}")"
  r="$("${PRE[@]}" run p.py 2>/dev/null; echo "rc=$?")"
  "${PRE[@]}" bundle p.py -o b.mjs >/dev/null 2>&1; b="$(node b.mjs 2>/dev/null; echo "rc=$?")"
  "${PRE[@]}" compile --target js --no-dts p.py -o c.js >/dev/null 2>&1; c="$(node c.js 2>/dev/null; echo "rc=$?")"
  for h in run bundle compile; do
    v="$r"; [ $h = bundle ] && v="$b"; [ $h = compile ] && v="$c"
    if [ "$v" = "$want" ]; then echo "$n $h equal"; else echo "$n $h DIFFER: $(echo "$v" | tr '\n' '|' | cut -c1-110)"; fi
  done
done
rm -rf "$D"
