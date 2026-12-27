"""R0.3 (spec 25-09-26-lib-regex): `runtime/src/stdlib/re.test.mjs` is run by nothing today (KG_CONSULT_regex.md); this
runs it under `node --test` from the pip suite, so the (R3-rewritten) node unit files are a gate from R0 on.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE.parent))
import conftest  # noqa: E402

NODE_UNITS = [REPO / "runtime" / "src" / "stdlib" / "re.test.mjs"]


def test_re_node_unit_files_pass():
    node = conftest.gate_node()
    for f in NODE_UNITS:
        assert f.is_file(), f
        r = subprocess.run([node, "--test", str(f)], capture_output=True, text=True, timeout=300, cwd=REPO)
        out = r.stdout + r.stderr
        m_pass = re.search(r"^# pass (\d+)$", out, re.M)
        m_fail = re.search(r"^# fail (\d+)$", out, re.M)
        assert r.returncode == 0 and m_pass and m_fail, out[-3000:]
        assert int(m_pass.group(1)) >= 1 and int(m_fail.group(1)) == 0, out[-3000:]
