"""Generate (or `--check`) the `\\N{...}` name table of the lexer: `crates/pyths_lexer/src/unicode_names.txt`.

The table is the set of names CPython 3.14.7 (unidata 16.0.0) accepts in a `\\N{...}` escape
(`Objects/unicodeobject.c:_PyUnicode_DecodeUnicodeEscapeInternal2`, `case 'N'`, looking the name up with
`Modules/unicodedata.c:_getcode`, named sequences excluded), read from the oracle itself:

- a first line `families <n>`, then n lines `<PREFIX>\\t<lo>-<hi>,...`: the algorithmic families `<PREFIX>-<HEX>` (CJK unified / compatibility ideographs,
  Tangut, Khitan, Nushu, Egyptian hieroglyphs ...), each range found by asking the oracle's `unicode_escape` codec
  for EVERY code point; the `HANGUL SYLLABLE ` names are algorithmic in the lexer (`find_syllable`) and not listed;
- one line per other name and per name alias, sorted, front-coded: `chr(32 + k)` (k = the characters shared with
  the previous line's name), the rest of the name, a tab, the code point in hex.

Every listed name is checked against the oracle's codec, every code point the oracle names is listed (or covered
by a family or the Hangul block), and the alias count is checked against CPython's (477 in 16.0.0). The aliases
themselves come from NameAliases.txt (`--aliases <file>`, lines `HEX;NAME;type`); without `--aliases` the aliases
already in the committed table are reused (and re-checked).

  python3.14 crates/pyths_lexer/gen_unicode_names.py --check
  python3.14 crates/pyths_lexer/gen_unicode_names.py --aliases NameAliases.txt   # regenerate
"""
import argparse
import codecs
import re
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "crates" / "pyths_lexer" / "src" / "unicode_names.txt"
UNIDATA = "16.0.0"
ALIAS_COUNT = 477  # CPython 3.14.7 `unicodename_db.h`: aliases_end - aliases_start
HANGUL = range(0xAC00, 0xD7A4)
FAMILY_RE = re.compile(r"^(.*)-([0-9A-F]{4,6})$")
EXTRA_PREFIXES = ("TANGUT IDEOGRAPH",)  # accepted by the codec although `unicodedata.name` returns None


def decode(name):
    """The oracle's `\\N{name}`: the code point, or None when the codec refuses it."""
    try:
        v = codecs.decode(("\\N{" + name + "}").encode("ascii"), "unicode_escape")
    except UnicodeDecodeError:
        return None
    return ord(v) if len(v) == 1 else None


def families():
    prefixes = set(EXTRA_PREFIXES)
    for cp in range(0x110000):
        n = unicodedata.name(chr(cp), None)
        m = n and FAMILY_RE.match(n)
        if m and int(m.group(2), 16) == cp:
            prefixes.add(m.group(1))
    out = {}
    for p in sorted(prefixes):
        ranges, lo = [], None
        for cp in range(0x110001):
            ok = cp < 0x110000 and decode(f"{p}-{cp:X}") == cp
            if ok and lo is None:
                lo = cp
            elif not ok and lo is not None:
                ranges.append((lo, cp - 1))
                lo = None
        assert ranges, p
        out[p] = ranges
    return out


def in_family(fams, cp):
    return any(lo <= cp <= hi for rs in fams.values() for lo, hi in rs)


def read_aliases(path):
    out = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            hexcp, name, _kind = [f.strip() for f in line.split(";")]
            out.append((name, int(hexcp, 16)))
    return out


def committed_aliases(fams):
    """The aliases in the committed table: the lines whose name is not `unicodedata.name` of their code point."""
    names = parse(OUT.read_text(encoding="utf-8"))[1]
    return [(n, cp) for n, cp in names if unicodedata.name(chr(cp), None) != n]


def parse(text):
    lines = text.split("\n")
    assert lines.pop() == "", "the table ends with a line break"
    head, count = lines[0].split(" ")
    assert head == "families", lines[0]
    fams, names, prev = {}, [], ""
    for line in lines[1 : 1 + int(count)]:
        p, rs = line.split("\t")
        fams[p] = [tuple(int(x, 16) for x in r.split("-")) for r in rs.split(",")]
    for line in lines[1 + int(count) :]:
        body, hexcp = line.split("\t")
        name = prev[: ord(body[0]) - 32] + body[1:]
        names.append((name, int(hexcp, 16)))
        prev = name
    return fams, names


def render(fams, names):
    lines = [f"families {len(fams)}"] + [f"{p}\t" + ",".join(f"{lo:X}-{hi:X}" for lo, hi in rs) for p, rs in fams.items()]
    prev = ""
    for name, cp in sorted(names):
        k = 0
        while k < min(len(prev), len(name), 94) and prev[k] == name[k]:
            k += 1
        lines.append(chr(32 + k) + name[k:] + "\t" + format(cp, "X"))
        prev = name
    return "\n".join(lines) + "\n"


def build(alias_path):
    assert unicodedata.unidata_version == UNIDATA, unicodedata.unidata_version
    fams = families()
    names = []
    for cp in range(0x110000):
        n = unicodedata.name(chr(cp), None)
        if n is None or cp in HANGUL or (FAMILY_RE.match(n) and in_family(fams, cp)):
            continue
        names.append((n, cp))
    aliases = read_aliases(alias_path) if alias_path else committed_aliases(fams)
    assert len(aliases) == ALIAS_COUNT, len(aliases)
    names += aliases
    bad = [(n, cp) for n, cp in names if decode(n) != cp or decode(n.lower()) != cp]
    assert not bad, bad[:5]
    assert len({n for n, _ in names}) == len(names), "duplicate name"
    hangul_bad = [cp for cp in HANGUL if decode(unicodedata.name(chr(cp))) != cp]
    assert not hangul_bad, hangul_bad[:5]
    return render(fams, names)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--aliases")
    a = ap.parse_args()
    text = build(a.aliases)
    assert parse(text)[1] == sorted(parse(text)[1]), "front coding does not round-trip"
    if a.check:
        if OUT.read_text(encoding="utf-8") != text:
            print(f"RED: {OUT.relative_to(ROOT)} differs from the oracle's table", file=sys.stderr)
            return 1
        fams, names = parse(text)
        print(f"GREEN: {OUT.relative_to(ROOT)}: {len(names)} names (aliases {ALIAS_COUNT}), "
              f"{len(fams)} families, unidata {UNIDATA}")
        return 0
    OUT.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {OUT.relative_to(ROOT)} ({len(text.encode())} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
