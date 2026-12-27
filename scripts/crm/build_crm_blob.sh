#!/usr/bin/env bash
# #534 C1: the blob rebuild entrypoint (requirements §4.8). The build itself is
# scripts/crm/build_crm_blob.py (the ONE layout build, two passes; flags from scripts/crm/recipe.json);
# this wrapper keeps the spec's name for release scripts and docs.
# Usage: build_crm_blob.sh [--check | --out DIR ...]
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec "${PYTHON:-python}" "$here/build_crm_blob.py" "$@"
