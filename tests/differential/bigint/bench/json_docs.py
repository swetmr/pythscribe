"""The B1 review documents (reviews/bigint_review_r1_fable.md section 4) as ONE definition, shared by the
gated V-B10 cells (gen_bench.py emits the same expressions into microbench.ps) and by the
runtime-level paired check (json_docs_bench.mjs, which reads the texts this script writes).

    python tests/differential/bigint/bench/json_docs.py <out_dir>   # writes <name>.json per document

Each entry: name -> (Python expression building the value, correct on main?). Main's json.loads reads
an integral float token (`36.0`, `1.0`) as an int, so a document holding one was WRONG on main; every
other document was correct on main and is held to the 1.2x merge gate.
"""
import json
import pathlib
import sys

DOCS = {
    # ints + true/false: the `e` of true/false fired the old text-scan trigger (1.6-1.8x)
    "json_loads_intbool": ("[{'id': i, 'ok': i % 3 != 0, 'gone': i % 7 == 0} for i in range(5000)]", True),
    # string-heavy: 200 rows with a 4.4 KB body each, digits and '.' inside the strings (6.3x)
    "json_loads_bigstr": ("[{'id': i, 'body': 'lorem 12345.678 ipsum ' * 200} for i in range(200)]", True),
    # an API document: ints, non-integral floats, bools, null, strings; no integral float token
    "json_loads_api": ("[{'id': i, 'user': 'user%d' % i, 'email': 'u%d@example.com' % i, 'score': i + 0.5, "
                       "'ratio': i / 7 + 0.001, 'active': i % 2 == 0, 'parent': None, 'tags': ['a', 'b%d' % (i % 9)], "
                       "'created': '2026-10-%02dT12:00:00Z' % (i % 28 + 1)} for i in range(2000)]", True),
    # the same API document with ONE whole float (`36.0`, as Python's own json.dumps emits it): wrong on main
    "json_loads_api_x0": ("[{'id': i, 'user': 'user%d' % i, 'email': 'u%d@example.com' % i, "
                          "'score': 36.0 if i == 72 else i + 0.5, 'ratio': i / 7 + 0.001, 'active': i % 2 == 0, "
                          "'parent': None, 'tags': ['a', 'b%d' % (i % 9)], "
                          "'created': '2026-10-%02dT12:00:00Z' % (i % 28 + 1)} for i in range(2000)]", False),
    # an int past 2**53 in an otherwise plain document (main: double-rounded, wrong)
    "json_loads_bigint": ("[{'id': i, 'ok': True, 'big': 2**64 + i if i == 1000 else i} for i in range(5000)]", False),
}


def main():
    out = pathlib.Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    for name, (expr, _ok) in DOCS.items():
        # eval of this file's own constant expressions (the same text gen_bench.py emits into the .ps)
        (out / f"{name}.json").write_text(json.dumps(eval(expr)), encoding="utf-8")
    (out / "_correct_on_main.txt").write_text("".join(f"{n} {int(ok)}\n" for n, (_e, ok) in DOCS.items()))
    print(f"wrote {len(DOCS)} documents to {out}")


if __name__ == "__main__":
    main()
