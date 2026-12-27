"""W1 r11 (Codex r10 B1; plans/RCA_W1.md section 10): THE float-box PRODUCER inventory, found by SCANNING the tree.

r10 changed the admission rule (a boundary admits a non-primitive float only by a registered class checker) but
enumerated the producers by a HAND list (the two runtime copies and bridge.rs), so the committed generated artifacts
(`examples/*/__pythscribe__/**`, the demo, the Cloudflare worker) kept building unregistered boxes and the public shim
refused them. Here a producer is found by its TEXT, in every tracked text file (JS sources, and the JS that `.rs` / `.py`
files carry in string literals): a class that extends `Number`, or a class that defines the `__pyfloat__` brand. A
producer is REGISTERED when its body declares the private brand and the exactly-shaped checker
(`#pyFloatBrand;` and `static __pyIsBox(o) { return #pyFloatBrand in o; }`) and the same file registers that checker
(`__pyFloatBoxRegistry(<Class>.__pyIsBox)`).

`EXEMPT` lists the files whose producers are TEST look-alikes, each with its reason: they are the refused kinds (or a
harness's own decoder fixture) and must stay unregistered. Each exemption must still hold a producer and must not be a
shipped path, so the list cannot rot into a shelter.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
EXTS = (".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".svelte", ".html", ".rs", ".py")
SKIP = {"tests/pythscribe/w1_sweep_pins.json"}
BRAND_DECL = "#pyFloatBrand;"
CHECKER = "static __pyIsBox(o) { return #pyFloatBrand in o; }"
# a class head: `class [Name] [extends Base] {`
HEAD = re.compile(r"\bclass(?:\s+([A-Za-z_$][\w$]*))?(?:\s+extends\s+([A-Za-z_$][\w$.]*))?\s*\{")
BRANDED = re.compile(r"(?:get\s+__pyfloat__\s*\(|\b__pyfloat__\s*\(\s*\)\s*\{|\b__pyfloat__\s*[:=]\s*true)")

# path -> reason (test look-alikes: deliberately UNREGISTERED, each a refused kind or a harness decoder fixture)
EXEMPT = {
    "runtime/src/float_brand_boundary.test.mjs": "the #575 look-alike `BrandOnly` (a brand getter, no registration): the refused kind",
    "runtime/src/fast_entries.test.mjs": "`FBrand`, a plain branded object fed to the fast entries' typeof dispatch (never a float box)",
    "crates/pyths_codegen_js/tests/inline_runtime_parity.rs": "`__BrandOnly`, the inline mirror's look-alike: the refused kind",
    "tests/differential/wasm_net/run_module.mjs": "`HarnessFloat`, the wasm_net harness's float ARGUMENT marker for the glue's own structural classifier (never sent to a shim)",
    "tests/sweep_judge/v8_observe.mjs": "`SweepFloatBox`, the judge's decoder self-test fixture (never sent to a shim)",
    # MERGE_DIFFKIT: DIFFKIT's recorder hook axis landed after W1 r11's inventory; its classes are observer inputs
    "tests/sweep_judge/v8_hook_axis.mjs": "`Lying`, `Branded`, `LookAlike`: the V8 recorder's hook-axis inputs (DIFFKIT r2; the recorder must call none of their hooks), never sent to a shim",
    "tests/pythscribe/_w1_runner_js.py": "the sweep runner's REFUSED kinds (`__W1NSub`, `numsub-brand`, `numsub-data-brand`); its admitted box is the emitted class, registered",
    "tests/pythscribe/test_w1_box_registry.py": "the producer test's planted unregistered producers and look-alikes",
    "tests/pythscribe/test_w1_box_producers.py": "this inventory's planted unregistered producers (the RED controls)",
    "plans/fbox1/bench_stamp.mjs": "the float-box stamp microbench: it rebuilds past class shapes from text to time them (never sent to a shim)",
    "plans/fbox1/controls.py": "the float-box stamp's mutants: anchor and replacement strings of the runtime's own class head",
    "tests/differential/branded_controls.mjs": "the float-box stamp controls: anchor and replacement strings of the runtime's own class head",
    "tests/pythscribe/test_float_brand_glue_575.py": "a TEXT pin of the emitted class head (an assertion string, no class)",
}
SHIPPED = ("pythscribe/", "runtime/src/operators", "crates/pyths_runtime/js/", "crates/pyths_codegen_wasm/src/", "examples/",
           "demos/", "npm/")


def tracked() -> list[str]:
    r = subprocess.run(["git", "-C", str(REPO), "ls-files", "-z"], capture_output=True, check=True)
    return sorted(p for p in r.stdout.decode().split("\0") if p.endswith(EXTS) and p not in SKIP and (REPO / p).is_file())


def _body(text: str, open_at: int) -> str:
    """The class body from its `{` to the matching `}` (brace depth; good for the one-line emitted classes and the
    runtime's class, which hold no unbalanced brace in a string)."""
    depth = 0
    for i in range(open_at, len(text)):
        c = text[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return text[open_at:i + 1]
    return text[open_at:]


def producers(text: str) -> list[dict]:
    """Every float-box producer class in `text`: (name, base, registered, line)."""
    out = []
    for m in HEAD.finditer(text):
        name, base = m.group(1), m.group(2)
        body = _body(text, m.end() - 1)
        if base != "Number" and not BRANDED.search(body.split("{", 1)[1] if "{" in body else body):
            continue
        # a branded class nested deeper is found by its own head; only this class's own members decide here
        reg = (BRAND_DECL in body and CHECKER in body and name is not None
               and f"__pyFloatBoxRegistry({name}.__pyIsBox)" in text[m.end():])
        out.append({"name": name or "<anonymous>", "base": base, "registered": reg,
                    "line": text.count("\n", 0, m.start()) + 1})
    return out


def inventory(files: list[str] | None = None, read=None) -> dict[str, list[dict]]:
    """path -> its producers (only files that hold one)."""
    read = read or (lambda p: (REPO / p).read_text(encoding="utf-8", errors="replace"))
    out = {}
    for p in files if files is not None else tracked():
        t = read(p)
        if "class" not in t or ("Number" not in t and "__pyfloat__" not in t):
            continue
        ps = producers(t)
        if ps:
            out[p] = ps
    return out


def unregistered(inv: dict[str, list[dict]]) -> list[str]:
    """Every producer outside EXEMPT that is not registered: `path:line Name`."""
    return [f"{p}:{x['line']} {x['name']}" for p, xs in sorted(inv.items()) if p not in EXEMPT
            for x in xs if not x["registered"]]
