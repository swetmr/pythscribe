"""diffkit commit: a generator's rows become PERMANENT regression rows of the differential corpus.

Writes `tests/differential/corpus.d/<name>.json` (each row `{id: "<name>.<case id>", _setup, expr, lanes, gen}`) and
its MANIFEST.json pin (the row count), so `run.mjs`'s ratchet holds the file from then on and `diffkit --corpus`
runs each row on the lanes it names. Only rows that EQUAL CPython can be committed this way: a pinned case keeps its
exact pin in the generator (run.mjs compares `repr` text, which cannot replay an exact judged pin), so a pinned case,
or one without the `compile` lane (the lane run.mjs runs), is refused, loudly, never dropped."""
from __future__ import annotations

import json
from pathlib import Path

import core as C

CORPUS_D = C.DIFF_DIR / "corpus.d"
MANIFEST = CORPUS_D / "MANIFEST.json"


def rows_for(name: str, cases) -> list[dict]:
    bad = [c.id for c in cases if c.pins or "compile" not in c.lanes or "wasm" in c.lanes]
    if bad:
        raise C.DiffkitError(f"commit {name}: {len(bad)} cases are pinned, lack the compile lane, or run the wasm lane "
                             f"(not a corpus.d row): {bad[:5]}")
    return [{"id": f"{name}.{c.id}", "_setup": c.setup, "expr": c.expr, "lanes": list(c.lanes), "gen": name}
            for c in cases]


def write(name: str, rows: list[dict], corpus_d: Path = CORPUS_D) -> None:
    if not rows:
        raise C.DiffkitError(f"commit {name}: zero rows")
    manifest_p = corpus_d / "MANIFEST.json"
    manifest = json.loads(manifest_p.read_text(encoding="utf-8"))
    (corpus_d / f"{name}.json").write_text(json.dumps(rows, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    manifest["corpora"][f"{name}.json"] = {"rows": len(rows), "skips": [], "xfails": []}
    manifest["corpora"] = dict(sorted(manifest["corpora"].items()))
    manifest_p.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main(args) -> int:
    name, cases = C.load_generator(args.gen)
    if not args.name.replace("_", "").isalnum():
        raise SystemExit(f"[diffkit] usage: --name {args.name!r} must be [A-Za-z0-9_]")
    rows = rows_for(args.name, cases)
    write(args.name, rows)
    print(f"[diffkit commit] corpus.d/{args.name}.json: {len(rows)} rows from {name} (MANIFEST pinned); "
          f"run.mjs and `diffkit --corpus` now run them")
    return 0
