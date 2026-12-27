#!/usr/bin/env python3
"""LINC helper: after editing runtime/src by hand, refresh every edited file's DX-4 identity map and the vendored pip
payload copy (`pythscribe/_runtime/pyths-runtime/`), byte for byte. Prints what it changed.

    python scripts/linc_sync_runtime.py
"""
import json
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
from gen_linc import identity_map  # noqa: E402

RT = REPO / "runtime"
VENDORED = REPO / "pythscribe" / "_runtime" / "pyths-runtime"
import subprocess
edited = set(subprocess.run(["git", "diff", "--name-only", "HEAD", "--", "runtime"], cwd=REPO, capture_output=True,
                            text=True, check=True).stdout.split())
changed = []
for js in sorted(list((RT / "src").rglob("*.js")) + [RT / "asyncio.js"]):
    m = js.with_name(js.name + ".map")
    if not m.exists() or js.relative_to(REPO).as_posix() not in edited:
        continue  # only a file edited since HEAD gets a fresh map (main's other maps are left as committed)
    want = identity_map(js.name, js.read_text(encoding="utf-8"))
    if m.read_text(encoding="utf-8") != want:
        old = json.loads(m.read_text(encoding="utf-8"))
        if old.get("sources") != [js.name]:
            continue  # not an identity map
        m.write_text(want, encoding="utf-8", newline="\n")
        changed.append(m.relative_to(REPO).as_posix())
for src in sorted(p for p in RT.rglob("*") if p.is_file()):
    rel = src.relative_to(RT)
    if rel.parts[0] in ("scripts", "node_modules") or rel.name.endswith((".test.mjs", ".test.js")) \
            or rel.name in ("package-lock.json", "crm_lint_allowlist.json") or "fixtures" in rel.parts \
            or rel.name == "branded_repr_fixture.mjs":
        continue
    dst = VENDORED / rel
    if dst.exists() or rel.name.startswith("linc_table") or ".facade." in rel.name:
        if not dst.exists() or dst.read_bytes() != src.read_bytes():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
            changed.append(dst.relative_to(REPO).as_posix())
print("\n".join(changed) or "nothing to sync")
