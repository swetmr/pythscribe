"""V-U2, the JS leg (spec 25-09-26-lib-full-unicode-strings, plan MU1 1.1): the SHIPPED runtime/src/ucd.js +
ucd_norm.js decoder, swept over all 0x110000 code points on node, Bun and Deno, equals live CPython 3.14.7 for every
single-cp operation the tables back. Plus the generator binding (the committed JS files are exactly `emit_js` of the
committed blob) and the ASCII block (V-U12: the 128 ASCII PROPS words in ucd.js equal the decoded table).

Paired controls (data-level, the MU0 V-U2 kinds): ucd.js re-emitted from a MUTATED blob -- ascii-only (every PROPS
entry >= 0x80 the all-zero word), flag-swap (the lower/upper bits exchanged), decimal-offset (every decimal value + 1)
-- each RED on its named witness through the same sweep.
"""
from __future__ import annotations

import importlib.util
import json
import struct

import pytest

import _oracle as O

REPO = O.REPO
SWEEP = REPO / "tests" / "pythscribe" / "unicode" / "js_decoder_sweep.mjs"
UCD_JS = REPO / "runtime" / "src" / "ucd.js"
NORM_JS = REPO / "runtime" / "src" / "ucd_norm.js"
GEN = REPO / "scripts" / "gen_ucd_tables.py"

CPY_SIDE = r'''
import json, sys, unicodedata, _sre
MAX = 0x110000
phase = sys.argv[1]
def ranges(pred):
    out, start = [], -1
    for cp in range(MAX):
        if pred(cp):
            if start < 0: start = cp
        elif start >= 0:
            out.append([start, cp - 1]); start = -1
    if start >= 0: out.append([start, MAX - 1])
    return out
out = {}
if phase == "props":
    for name in ("isalpha", "isdecimal", "isdigit", "isnumeric", "isalnum", "isspace", "isupper", "islower",
                 "istitle", "isprintable", "isidentifier"):
        f = getattr(str, name)
        out[name] = ranges(lambda cp: f(chr(cp)))
    out["linebreak"] = ranges(lambda cp: cp < 0x10000 and len(("a" + chr(cp) + "b").splitlines()) == 2)
    out["decimal"] = {str(cp): unicodedata.decimal(chr(cp)) for cp in range(MAX) if unicodedata.decimal(chr(cp), -1) >= 0}
    out["sre_tolower"] = {str(cp): v for cp in range(MAX) if (v := _sre.unicode_tolower(cp)) != cp}
    out["upper_first"] = {str(cp): v for cp in range(MAX) if (v := ord(chr(cp).upper()[0])) != cp}
    out["title_first"] = {str(cp): v for cp in range(MAX) if (v := ord(chr(cp).title()[0])) != cp}
    out["sre_iscased"] = ranges(lambda cp: bool(_sre.unicode_iscased(cp)))
    out["class_space"] = out["isspace"]
    out["class_decimal"] = out["isdecimal"]
    out["class_linebreak"] = out["linebreak"]
    tn = {}
    for cp in range(0x7F, MAX):
        w = chr(cp)
        if w.isspace(): tn[str(cp)] = " "
        elif unicodedata.decimal(w, -1) >= 0: tn[str(cp)] = chr(0x30 + unicodedata.decimal(w))
    out["transform_numeric"] = tn
else:
    for name in ("lower", "upper", "casefold", "title", "capitalize", "swapcase"):
        f = getattr(str, name)
        out[name] = {str(cp): [ord(c) for c in r] for cp in range(MAX) if (r := f(chr(cp))) != chr(cp)}
    for form in ("NFC", "NFD", "NFKC", "NFKD"):
        out[form] = {str(cp): [ord(c) for c in r] for cp in range(MAX)
                     if (r := unicodedata.normalize(form, chr(cp))) != chr(cp)}
    out["ccc"] = {str(cp): c for cp in range(MAX) if (c := unicodedata.combining(chr(cp)))}
sys.stdout.write(json.dumps(out))
'''


def _cpython(phase):
    r = O.run_python(O.oracle("3.14"), ["-c", CPY_SIDE, phase], timeout=O.CHILD_TIMEOUT)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout)


_CPY = {}


def cpython(phase):
    if phase not in _CPY:
        _CPY[phase] = _cpython(phase)
    return _CPY[phase]


def js_sweep(host, phase, ucd_js=UCD_JS, norm_js=NORM_JS):
    import subprocess
    r = subprocess.run([*O.host_cmd(host), str(SWEEP), str(ucd_js), str(norm_js), phase], capture_output=True,
                       text=True, encoding="utf-8", errors="surrogatepass", timeout=O.CHILD_TIMEOUT)
    assert r.returncode == 0, (host, r.stderr[-2000:])
    return json.loads(r.stdout.strip().splitlines()[-1])


def mismatches(js, cpy) -> dict:
    """{op: (n differing entries, first few)} over every op the CPython side computed."""
    bad = {}
    for op, want in cpy.items():
        got = js.get(op)
        if got == want:
            continue
        if isinstance(want, dict):
            keys = sorted(set(want) ^ set(got or {}) | {k for k in want if (got or {}).get(k) != want[k]},
                          key=int)
            bad[op] = (len(keys), [(k, want.get(k), (got or {}).get(k)) for k in keys[:4]])
        else:
            bad[op] = ("ranges differ", (want[:3], (got or [])[:3]))
    return bad


@pytest.mark.parametrize("host", O.HOSTS)
@pytest.mark.parametrize("phase", ["props", "maps"])
def test_js_decoder_equals_cpython_on_every_code_point(host, phase):
    bad = mismatches(js_sweep(host, phase), cpython(phase))
    assert bad == {}, bad


def _gen():
    spec = importlib.util.spec_from_file_location("_gen_ucd_tables_js", GEN)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_committed_js_is_the_emitter_of_the_committed_blob():
    """The generated files are byte-equal to emit_js(committed blob, UCD_PIN): a hand edit of ucd.js, or a template
    edit without --emit-js, is RED here (and in `gen_ucd_tables.py --check`)."""
    g = _gen()
    blob = (REPO / "ucd" / "ucd-16.0.0.bin").read_bytes()
    want = g.emit_js(blob, O.PIN.UCD_PIN)
    for name, data in want.items():
        have = (REPO / "runtime" / "src" / name).read_bytes().replace(b"\r\n", b"\n")
        assert have == data, f"runtime/src/{name} != emit_js(committed blob): re-run `py -3.14 {GEN.name} --emit-js`"
    assert want["ucd.js"].startswith(b"// GENERATED by scripts/gen_ucd_tables.py")
    assert json.dumps(O.PIN.UCD_PIN, sort_keys=True).encode() in want["ucd.js"]


def test_ascii_words_equal_the_decoded_table():
    """V-U12 (the table half): the 128 ASCII PROPS words ucd.js carries are the decoded PROPS table's."""
    u = O.ucd_ref.default()
    text = UCD_JS.read_text(encoding="utf-8")
    start = text.index("const __UCD_ASCII = [") + len("const __UCD_ASCII = [")
    words = [int(x) for x in text[start:text.index("]", start)].split(",")]
    assert words == [u.props(cp) for cp in range(0x80)]


# ------------------------------------------------------------------ paired controls: ucd.js from a mutated blob
def _mutant_blob(kind) -> bytes:
    u = O.ucd_ref.default()
    blob = bytearray(u.blob)
    o, _ = u.directory["PROPS"]
    p = o + u.props_trie.nbytes
    nrec = struct.unpack_from("<I", blob, p)[0]
    words = list(struct.unpack_from(f"<{nrec}I", blob, p + 4))
    if kind == "flag-swap":
        lo, up = O.ucd_ref.BIT["lower"], O.ucd_ref.BIT["upper"]
        words = [(w & ~(lo | up)) | (up if w & lo else 0) | (lo if w & up else 0) for w in words]
    elif kind == "decimal-offset":
        m = 0xF << O.ucd_ref.DEC_SHIFT
        words = [(w & ~m) | ((((w >> 14) & 0xF) + 1) << 14) if (w >> 14) & 0xF else w for w in words]
    elif kind == "ascii-only":
        # every record zeroed; the ASCII block (__UCD_ASCII) is put back from the REAL table by the caller, so the
        # mutant is exactly "every entry >= 0x80 is the all-zero word" (the JS decoder reads ASCII from that block)
        words = [0] * nrec
    else:
        raise ValueError(kind)
    struct.pack_into(f"<{nrec}I", blob, p + 4, *words)
    return bytes(blob)


@pytest.mark.parametrize("kind,op,witness,why", [
    ("ascii-only", "isalpha", 0xE9, "'é'.isalpha() True in CPython, False on the mutant"),
    ("flag-swap", "islower", 0x41, "'A'.islower() False in CPython, True on the mutant"),
    ("decimal-offset", "decimal", 0x661, "'١' has decimal 1 in CPython, 2 on the mutant"),
])
def test_mutant_tables_are_red(tmp_path, kind, op, witness, why):
    g = _gen()
    files = g.emit_js(_mutant_blob(kind), O.PIN.UCD_PIN)
    if kind == "ascii-only":
        real = ", ".join(str(O.ucd_ref.default().props(cp)) for cp in range(0x80)).encode()
        a = files["ucd.js"].index(b"const __UCD_ASCII = [") + len(b"const __UCD_ASCII = [")
        files["ucd.js"] = files["ucd.js"][:a] + real + files["ucd.js"][files["ucd.js"].index(b"]", a):]
    (tmp_path / "ucd.js").write_bytes(files["ucd.js"])
    (tmp_path / "ucd_norm.js").write_bytes(files["ucd_norm.js"])
    # the tables import the call authority from `./runtime.js`: the mutant copies take the real one
    (tmp_path / "runtime.js").write_text(
        f"export {{ __pyExcHost, __pyFnCall }} from {(REPO / 'runtime/src/runtime.js').as_uri()!r};\n", encoding="utf-8")
    js = js_sweep("node", "props", tmp_path / "ucd.js", tmp_path / "ucd_norm.js")
    bad = mismatches(js, cpython("props"))
    assert op in bad, (kind, why, sorted(bad))
    if op == "decimal":
        assert js["decimal"][str(witness)] == 2 and cpython("props")["decimal"][str(witness)] == 1
    else:
        inside = any(lo <= witness <= hi for lo, hi in js[op])
        assert inside != any(lo <= witness <= hi for lo, hi in cpython("props")[op]), why
