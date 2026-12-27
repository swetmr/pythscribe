"""The W1 runner's Chromium leg: the ONE mapping pair between a file's path and the URL the loopback server serves it
at (`_w1_runner_js.url_map_text()`, the block the runner itself runs), and its paired control.

The property, under BOTH hosts' path rules on any host (`node:url`'s `{windows: true|false}` option): a served URL
path is a URL path (it starts with `/`, and `base + served` parses to a URL whose path is exactly it), and the server's
inverse gives back the same file path. A path pasted onto the base URL (the form the leg had) breaks on a Windows
drive path: `http://127.0.0.1:PORTC:\\...` is no URL, so the planted form is RED on Linux as well.
"""
from __future__ import annotations

import json
import subprocess

from _w1_runner_js import url_map_text
from conftest import gate_node

PATHS = [
    ("C:\\Users\\a b\\AppData\\Local\\Temp\\w1\\list_buffer.mjs", True),
    ("C:\\Users\\caf\u00e9\\k#1%.wasm", True),
    ("/home/a b/tmp/w1/list_buffer.mjs", False),
    ("/tmp/caf\u00e9/k#1%.wasm", False),
]

CHECK = r'''
import { pathToFileURL, fileURLToPath } from "node:url";
%s
const base = "http://127.0.0.1:41234";
const bad = [];
for (const [p, windows] of %s) {
  const o = { windows };
  let served, back, url;
  try { served = __w1served(p, o); } catch (e) { bad.push([p, "out threw " + e.message]); continue; }
  if (typeof served !== "string" || !served.startsWith("/")) { bad.push([p, "not a URL path: " + served]); continue; }
  try { url = new URL(base + served); } catch (e) { bad.push([p, "base + served is no URL: " + base + served]); continue; }
  if (url.origin !== base || url.pathname !== served) { bad.push([p, "the URL's path is not the served path: " + url.href]); continue; }
  try { back = __w1local(url.pathname, o); } catch (e) { bad.push([p, "back threw " + e.message]); continue; }
  if (back !== p) bad.push([p, "round trip gave " + back]);
}
process.stdout.write(JSON.stringify(bad));
'''

# the planted fault: the form the leg had (the path pasted onto the base URL; the URL path read back as the path)
CONCAT = '''const __w1served = (p, o) => p;
const __w1local = (u, o) => decodeURIComponent(u);
'''


def _violations(map_js: str) -> list:
    src = CHECK % (map_js, json.dumps([[p, w] for p, w in PATHS]))
    r = subprocess.run([gate_node(), "--input-type=module", "-e", src], capture_output=True, text=True, encoding="utf-8",
                       timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_the_runner_maps_paths_and_served_urls_both_ways_on_both_hosts():
    assert _violations(url_map_text()) == []


def test_control_a_path_pasted_onto_the_base_url_is_red():
    bad = _violations(CONCAT)
    assert any(p.startswith("C:\\") for p, _ in bad), bad
