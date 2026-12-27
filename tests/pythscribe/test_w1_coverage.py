"""W1 r7, r8 (cloud_rules "Edge sweep" step 6; Codex r7 B2): every changed JS marshalling function reaches 100 % of its
V8 block ranges, WHOLE (never filtered to the changed lines), FROM THE GENERATED SWEEP ROWS ALONE (`_w1_coverage.py`; the
committed report is `plans/COVERAGE_W1.md`).

Scope (`_w1_coverage.derived_targets`, from W1's changed lines, `w1_changed_lines.json`): every shim function whose span holds a changed line,
every changed `settle_call.js` function (measured as the union of its byte-identical copies: the shim and both glues),
and every glue function a changed `bridge.rs` emitter writes. r9 (Codex r8 B3): there is NO exemption mechanism (r8's
`RATCHET` allowlist is deleted, and the dead `ndim` arm it pinned is deleted from the emitter); a planted exemption entry
leaves the gate RED.

Paired controls (each RED): a never-taken branch planted in `__pyF64ListSlow` is reported uncovered; with one generated
input class dropped the gate goes RED on the function it alone reaches: the Array lanes' catalogue-as-argument rows
(`arrayToWasm`'s `typeof arr` arm, Codex r7's `None`), the host-ABI axis (`call`'s contract refusals, `settleCall`'s
trap / refusal / overflow channels, `__pyOvfError`'s causes), r7's cross-list axis (`call`'s allocation-vs-write length
check); and r7's changed-lines filter, re-applied to the r8 measurement with the catalogue rows dropped, reports 100 %
where the whole function is not (the M-VAC fail-before).
"""
from __future__ import annotations

import json
import os
import subprocess

import pytest

from _dev_tree import dev_history
from conftest import REPO, gate, gate_import
import _w1_hosts as H
import _w1_coverage as C
import _w1_sweep as S

gate_import("wasmtime")
gate_import("numpy")

LEGS = {"shim-node", "glue-twin", "glue-edge"}


@pytest.fixture(autouse=True)
def _seed(monkeypatch):
    monkeypatch.setenv("PYTHONHASHSEED", "0")


def _misses(res) -> list[tuple[str, str, tuple]]:
    return C.verdict(res)


def _fn_misses(res, fn: str) -> list:
    return [m for m in _misses(res) if m[1] == fn]


@dev_history(C.W1_MERGE)
def test_the_record_of_the_changed_lines_is_what_git_blame_says():
    want, got = C.blame_record(REPO), json.loads(C.RECORD.read_text(encoding="utf-8"))
    assert got == want, f"the lines this gate covers have changed: write them again with `{C.RECORD_AGAIN}`"
    got[C.SHIM_REL][0][1] += " "        # control: one recorded line changed
    assert got != want


def test_control_a_missing_record_or_a_line_the_file_does_not_have_is_an_error(tmp_path, monkeypatch):
    assert all(C.changed_lines(REPO, rel, C.W1_BASE) for rel in (C.SHIM_REL, C.SETTLE_REL, C.REGISTRY_REL, C.BRIDGE_REL))
    rec = json.loads(C.RECORD.read_text(encoding="utf-8"))
    rec[C.SHIM_REL][0][1] += " // not there"
    monkeypatch.setattr(C, "RECORD", tmp_path / "record.json")
    with pytest.raises(FileNotFoundError):
        C.changed_lines(REPO, C.SHIM_REL, C.W1_BASE)
    C.RECORD.write_text(json.dumps(rec), encoding="utf-8")
    with pytest.raises(LookupError, match="write it again"):
        C.changed_lines(REPO, C.SHIM_REL, C.W1_BASE)
    C.RECORD.write_text(json.dumps({**rec, C.SHIM_REL: []}), encoding="utf-8")
    with pytest.raises(LookupError):
        C.changed_lines(REPO, C.SHIM_REL, C.W1_BASE)


def test_changed_marshalling_functions_are_fully_covered_by_generated_rows():
    res = C.measure(REPO, str(H.pyths()), LEGS, None, C.W1_BASE)
    derived = {tuple(x) for x in res["derived"]}
    # the derivation reaches every function W1 changed (the r7 hand list and the functions r7's filter hid)
    for want in [("shim", "__pyF64ListIn"), ("shim", "__pyF64ListSlow"), ("shim", "arrayToWasm"), ("shim", "call"),
                 ("shared", "settleCall"), ("shared", "__pyOvfError"), ("shared", "__pyAlloc8"),
                 ("shared", "__pyHostIsFloat"), ("glue", "__gIsFloat"), ("glue", "__list_to_wasm"),
                 ("glue", "__array_to_wasm")]:
        assert want in derived, (want, derived)
    assert {t["function"] for t in res["targets"]} >= {n for _k, n in derived}
    # r10: a changed module top-level line is gated as itself ("lines"): every other target WHOLE
    assert all(t["mode"] == "whole" or t["mode"].startswith("lines") for t in res["targets"]), [t["mode"] for t in res["targets"]]
    # r10/r11: THE float-box checker registry helper, one text in every host: shared targets (union over the shim and
    # both glues): the rendezvous, its private registry, the registry function, the admission test; and the glue's box
    # class (its checker) and its one registration line
    # (the registry function `reg` is nested in `make`: measured as part of `make`, whole)
    assert {("shared", "__pyFloatBoxRegistry"), ("shared", "make"), ("shared", "__pyFloatBoxHas"),
            ("glue", "__PyFloatW")} <= derived, derived
    assert ("glue-lines", "__pyFloatBoxRegistry(__PyFloatW.__pyIsBox);") in derived, derived
    # r9: the admission rule and the kind namer are derived targets too (new functions on changed lines)
    assert {("shim", "__pyF64Box"), ("shim", "__pyKind")} <= derived, derived
    assert C.verdict(res) == [], C.to_md(res)
    for t in res["targets"]:
        assert t["pct"] == 100.0, t  # EVERY target whole: no exemption


def test_the_deleted_ndim_arm_was_dead_and_is_gone(tmp_path):
    """r9 (Codex r8 B3): the compiler refuses a 3-D `Array` parameter, and every emitted `__array_to_wasm` call passes the
    literal ndim 1 or 2 (asserted by the emitter), so the r1-r8 `ndim` refusal had no caller: it is deleted, never
    exempted. The compiled glue holds no such arm."""
    src = tmp_path / "f3.ps"
    src.write_text("from pythscribe import wasm\n\n@wasm\ndef f3(a: Array[float64, 3]) -> float:\n    return 1.0\n",
                   encoding="utf-8")
    r = subprocess.run([str(H.pyths()), "compile", str(src), "--target", "js+wasm", "-o", str(tmp_path / "f3.js")],
                       capture_output=True, text=True, timeout=300)
    assert r.returncode != 0 and "cannot be honored" in (r.stderr + r.stdout), r.stderr + r.stdout
    lanes = S.lanes(H.SHIM_COPIES["ffi"])
    (tmp_path / "k.ps").write_text(S.kernel_source(lanes), encoding="utf-8")
    S.compile_ps(str(H.pyths()), tmp_path / "k.ps", tmp_path / "k.js", "js+wasm")
    glue = (tmp_path / "k.glue.js").read_text(encoding="utf-8")
    import re
    calls = re.findall(r"__array_to_wasm\(([^()]*)\)", glue)
    assert calls and all(re.search(r", [12]$", c) for c in calls if not c.startswith("arr,")), calls
    assert "Array marshalling supports ndim" not in glue and "} else if (ndim === 2) {" not in glue


def test_control_a_planted_exemption_entry_leaves_the_gate_red(tmp_path, monkeypatch):
    """r9 (Codex r8 B3): the gate has no exemption mechanism. Plant one (r8's `RATCHET` entry, and an allowlist under any
    of the names a gate might read) for the exact uncovered range of a planted never-taken branch: the gate stays RED.
    And the gate's source holds no such mechanism."""
    text = H.SHIM_COPIES["ffi"].read_text(encoding="utf-8")
    old = "      v[k] = f;\n"
    assert text.count(old) == 1, "the control's anchor drifted"
    shim = tmp_path / "list_buffer.mjs"
    shim.write_text(text.replace(old, "      if (k < 0) v[0] = -1;\n" + old), encoding="utf-8", newline="\n")
    res = C.measure(REPO, str(H.pyths()), {"shim-node"}, shim, C.W1_BASE)
    miss = _fn_misses(res, "__pyF64ListSlow")
    assert miss, C.to_md(res)
    entry = {(m[1], m[2][2]) for m in miss}
    for name in ("RATCHET", "EXEMPT", "ALLOWLIST", "UNREACHABLE"):
        monkeypatch.setattr(C, name, entry, raising=False)
    assert [m for m in C.verdict(res) if m[1] == "__pyF64ListSlow"] == miss  # still RED, every range
    src = (REPO / "tests" / "pythscribe" / "_w1_coverage.py").read_text(encoding="utf-8")
    code = "\n".join(ln for ln in src.splitlines() if not ln.lstrip().startswith("#") and '"""' not in ln)
    import re as _re
    assert not _re.search(r"^(RATCHET|EXEMPT\w*|ALLOW\w*|UNREACHABLE\w*)\s*=", code, _re.M), "an exemption list is back"


def test_control_a_crlf_shim_is_refused_by_name(tmp_path):
    """The gate's LF rule (`require_lf`, checked where the shim and glues are read): a CRLF copy of the shim, as a
    text-mode write on Windows makes it, is refused by name before any leg runs; never measured or compared."""
    text = H.SHIM_COPIES["ffi"].read_text(encoding="utf-8")
    shim = tmp_path / "list_buffer.mjs"
    shim.write_bytes(text.replace("\n", "\r\n").encode("utf-8"))
    with pytest.raises(RuntimeError, match="holds CR line endings"):
        C.measure(REPO, str(H.pyths()), {"shim-node"}, shim, C.W1_BASE)


def test_control_a_crlf_glue_is_refused_by_name(monkeypatch):
    """The glue arm of the LF rule: a CRLF compiled glue in the sweep's work folder (as a text-mode rewrite makes it) is
    refused by name before any of its offsets is used."""
    def fake_sweep(tree, pyths, shim, legs, work):
        (work / "k.glue.js").write_bytes(b"export function f(x) {\r\n  return x;\r\n}\r\n")
        return []

    monkeypatch.setattr(S, "sweep", fake_sweep)
    with pytest.raises(RuntimeError, match="holds CR line endings"):
        C.measure(REPO, str(H.pyths()), {"glue-twin"}, None, C.W1_BASE)


def test_control_a_never_taken_branch_is_reported_uncovered(tmp_path):
    """A branch no row can reach (`k < 0`), planted on an existing line of the slow path (the derived target set stays
    the same): the measurement names it, in `__pyF64ListSlow`."""
    text = H.SHIM_COPIES["ffi"].read_text(encoding="utf-8")
    old = "      v[k] = f;\n"
    assert text.count(old) == 1, "the control's anchor drifted"
    shim = tmp_path / "list_buffer.mjs"
    shim.write_text(text.replace(old, "      if (k < 0) v[0] = -1;\n" + old), encoding="utf-8", newline="\n")
    res = C.measure(REPO, str(H.pyths()), {"shim-node"}, shim, C.W1_BASE)
    miss = _fn_misses(res, "__pyF64ListSlow")
    assert miss and any("v[0] = -1" in m[2][2] for m in miss), C.to_md(res)


def _drop_arg_rows(monkeypatch):
    real = S.cases

    def cases(lane, fn, pt, js):
        # r9: the class that reaches the non-buffer refusal: every value passed AS the array that is no buffer (the
        # `arg:` rows and the plain-list row)
        return [c for c in real(lane, fn, pt, js) if not c[0].startswith("arg:") and c[0] != "plain-list"]
    monkeypatch.setattr(S, "cases", cases)


def test_control_without_the_catalogue_as_array_argument_the_typeof_arm_is_uncovered(monkeypatch):
    """Codex r7 B2's witness, fail-before: without the `arg:` rows (the full catalogue AS the array argument: `None`)
    `arrayToWasm`'s non-buffer refusal (r9: CPython's kind, a TypeError) is uncovered, and the gate is RED."""
    _drop_arg_rows(monkeypatch)
    res = C.measure(REPO, str(H.pyths()), {"shim-node"}, None, C.W1_BASE)
    miss = _fn_misses(res, "arrayToWasm")
    assert miss and any("which is not a buffer" in m[2][2] for m in miss), C.to_md(res)


def test_control_r7_changed_lines_filter_hides_the_miss(tmp_path):
    """The M-VAC fail-before: r7's report kept a miss only when it touched a changed line. A never-taken arm planted IN
    PLACE on an UNCHANGED line of a changed function (`call`'s `const f = ex[fn];`, identical on main): the whole-function
    gate is RED, and r7's filter, applied to the same measurement, sees nothing."""
    text = H.SHIM_COPIES["ffi"].read_text(encoding="utf-8")
    old = "  const f = ex[fn];\n"
    assert text.count(old) == 1, "the control's anchor drifted"
    la = text[:text.index(old)].count("\n") + 1
    changed = C.changed_lines(REPO, C.SHIM_REL, C.W1_BASE)
    assert la not in changed, "the anchor line must be unchanged against main"
    shim = tmp_path / "list_buffer.mjs"
    shim.write_text(text.replace(old, '  const f = fn === "\\u0000" ? null : ex[fn];\n'), encoding="utf-8", newline="\n")
    res = C.measure(REPO, str(H.pyths()), {"shim-node"}, shim, C.W1_BASE)
    t = next(t for t in res["targets"] if t["function"] == "call")
    assert t["pct"] < 100.0 and any(m[0] == la for m in t["gated_misses"]), t["gated_misses"]
    assert any(m[1] == "call" for m in C.verdict(res))  # the whole-function gate: RED
    filtered = [m for m in t["gated_misses"] if any(m[0] <= ln <= m[1] for ln in changed)]
    assert filtered == [], filtered  # what r7's gate saw: nothing


def test_control_without_the_host_abi_axis_call_and_settlecall_are_uncovered(monkeypatch):
    """Without the host-ABI rows, `call`'s contract refusals, `settleCall`'s trap / refusal channel and
    `__pyOvfError`'s unknown-cause arm are uncovered: each named, the gate RED."""
    monkeypatch.setattr(S, "abi_rows", lambda *a, **k: [])
    res = C.measure(REPO, str(H.pyths()), LEGS, None, C.W1_BASE)
    texts = {m[1]: [] for m in _misses(res)}
    for m in _misses(res):
        texts[m[1]].append(m[2][2])
    assert any("wasm exports no function named" in x for x in texts.get("call", [])), C.to_md(res)
    assert any("WebAssembly.RuntimeError" in x or "__refuse" in x for x in texts.get("settleCall", [])), C.to_md(res)
    assert any("unknown cause code" in x for x in texts.get("__pyOvfError", [])), C.to_md(res)


# (r7's control "without the cross-list axis `call`'s length check is uncovered" is gone with its subject: since the
# ordered marshal, a list resized by an EARLIER argument is seen, as CPython sees it, and the check lives in `__pyListTurn`.
# Its live row and its cut-control: `test_w1_edge_sweep_580.py` `test_a_length_moved_while_marshalling_is_refused` /
# `test_control_length_check_cut_goes_red`; its coverage: `test_e29d8_infra.py`.)


def test_control_a_shared_function_that_differs_between_copies_is_an_error():
    """The union over copies is admitted only for ONE text: a copy whose settleCall differs is refused."""
    src = H.SHIM_COPIES["ffi"].read_text(encoding="utf-8")
    other = src.replace("  if (ex.__ovf) ex.__ovf.value = 0;\n", "  if (ex.__ovf) ex.__ovf.value = 0; // drift\n", 1)
    assert other != src
    with pytest.raises(RuntimeError, match="differs between the copies"):
        C._union([("a", src, [1] * len(src), None), ("b", other, [1] * len(other), None)], "settleCall")


def test_the_element_kinds_are_derived_from_the_slow_path(tmp_path):
    """The slow path's statements and the admission rule's tests are parsed from the shim (`slow_branches`,
    `admission_branches`); a shim that does anything else is refused (never a silently stale kind axis). Every kind and
    switch appears in the generated labels, and every admission test names kinds that reach it."""
    assert S.slow_branches(H.SHIM_COPIES["ffi"]) and S.admission_branches(H.SHIM_COPIES["ffi"])
    kinds = {k for k, _ok in S.ADM_KINDS}
    for _test, ks in S.ADMISSION:
        assert all(k in kinds or k.startswith("cat:") for k in ks), ks
    labels = set(lab for lab, _a in S.slow_cases("list[float]", "at_list_float"))
    n = 2 * S.BLOCK + 1
    for kl, _enc, br in S.slow_kinds():
        for s in (0, S.BLOCK - 1, S.BLOCK, 2 * S.BLOCK):
            assert f"slow{n}@{s}:{kl}(-0.0)" in labels, (kl, s)
        if br == "admit":
            assert f"slow{n}:{kl}@0,get-chg(0.5)@1" in labels and f"slow{n}:{kl}@{S.BLOCK},throw-read@{n - 1}" in labels
    assert S.slow_cases("list[int]", "at_list_int") == [] and S.slow_cases("list[float]", "sum_list_float") == []
    text = H.SHIM_COPIES["ffi"].read_text(encoding="utf-8")
    old = '    if (typeof x === "number") v[k] = x;\n'
    assert text.count(old) == 1
    p = tmp_path / "probe.mjs"
    p.write_text(text.replace(old, old + "    else if (typeof x === \"bigint\") v[k] = Number(x);\n"), encoding="utf-8", newline="\n")
    with pytest.raises(RuntimeError, match="re-derive the element kinds"):
        S.slow_branches(p)
    old = '  if (!__pyFloatBoxHas(x)) return undefined;\n'
    assert text.count(old) == 1
    p.write_text(text.replace(old, old + '  if (Object.getPrototypeOf(x) === null) return undefined;\n'), encoding="utf-8", newline="\n")
    with pytest.raises(RuntimeError, match="re-derive the admission kinds"):
        S.admission_branches(p)
    assert os.environ.get("PYTHONHASHSEED") == "0"
