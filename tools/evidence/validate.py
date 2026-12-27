"""The evidence validator: ``python -m tools.evidence.validate --profile dev|public``.

req 8.1 -- ``public`` (holds on any tree: the mirror, public CI):
  1. validate_file: every line vs schema + registry, canonical bytes, id, uniqueness,
     summary/waiver resolution (tools.evidence.core);
  2. the first-parent history walk of EVIDENCE + producers.json (append-only,
     registry immutability vs EVERY ancestor version, registry_version bump);
     refuses on a shallow repository ("history unverifiable: shallow clone");
  3. the schema freeze + the E3 fixture corpus under every schema version present;
  4. renderings two-sided (REPORT.md, TRUST.md regions) + exact-one ev: citations
     in TRUST.md and REPORT.md only; (A5) no rendered row citing an advisory record carries
     a RED cell, and (4c, D11) no rendered row shows an independence above its record's own
     (both checked independently of the renderer, each cell located by its column header and
     required to be in a closed vocabulary);
  5. identity-set byte hygiene (-text pin via git check-attr; no CR byte).
``dev`` adds (item 6): (a) the scrub-term set over records + the identity set;
(b) ancestry of every producer_version / subject_commit; (c) the harness CPython
pin == the policy pin; (d) R4-S1 pinned-git-object consistency: summary counts ==
the committed baseline at subject_commit, each harness finding's program + status ==
that baseline's, release <-> tag (the writer's own rule, core.release_of), cargo
version <-> Cargo.toml, content_sha256 <-> MANIFEST, producer_version == subject_commit;
and for a third-party record (codex x1 B1) the environment lock at producer_version: present,
its sha256 == detail.env_lock_sha256, and it pins implementation name==version (core.lock_pin_errors,
the writer's own rule).

Gate input set (closed, req 8.1): EVIDENCE + producers.json (bytes + first-parent
history), assurance/evidence*.schema.json, the fixture corpus, REPORT.md, TRUST.md,
.gitattributes via check-attr, the identity-set file bytes, git ancestry/objects of
the recorded commits, and under dev the snapshot script + the oracle policy doc.

``python -m tools.evidence.validate --successor OLD_DIR NEW_DIR`` applies the pairwise
append-only + registry rule to two explicit ``assurance/`` directories (mirror_gate pre).
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

from tools.evidence import closure, core, render, scrub as scrub_mod, v2

ORACLE_PIN_RE = re.compile(r"3\.1[0-9]\.[0-9]+")
#: req 7 status -> counts field (one authority; the harness emitter maps with the same table).
HARNESS_STATUS = {
    "match": "match", "pass": "match",
    "refuse": "refused", "compile_fail": "refused", "offwasm": "refused",
    # `deviation`: the program's output differs from CPython's in exactly the registered, documented way
    # (DEVIATIONS.json). It is still a difference from CPython, so it is counted and recorded as one.
    "diverge": "diverges_silent", "deviation": "diverges_silent",
    "crash": "diverges_loud", "exc_msg": "diverges_loud", "ps_runtime": "diverges_loud",
}
BASELINE_PRODUCERS = ("conformance-harness",)
MANIFEST = "MANIFEST.json"


def _registry_from(raw, reg_schema, label):
    reg, errs = core.load_registry_bytes(raw, reg_schema)
    return reg, [f"{label}: {e}" for e in errs]


# ---------------------------------------------------------------- item 2: history walk
def history_versions(root, env=None):
    """[(label, evidence_bytes|None, registry_bytes|None)] along first-parent history,
    oldest first, then the working tree."""
    out = core.git_text(root, "rev-list", "--first-parent", "--reverse", "HEAD", "--",
                        core.EVIDENCE, core.REGISTRY, env=env)
    versions = []
    with core.ObjectReader(root, env=env) as rd:
        for c in [x for x in out.split("\n") if x]:
            versions.append((c[:12], rd.get(f"{c}:{core.EVIDENCE}"), rd.get(f"{c}:{core.REGISTRY}")))
    wt_ev = Path(root, core.EVIDENCE)
    wt_rg = Path(root, core.REGISTRY)
    versions.append(("working tree", wt_ev.read_bytes() if wt_ev.exists() else None,
                     wt_rg.read_bytes() if wt_rg.exists() else None))
    return versions


def walk_errors(versions, reg_schema):
    """Pairwise append-only + registry_version bump; immutability vs EVERY earlier version."""
    errs = []
    prev_label, prev_ev, prev_rg, prev_reg = "(before the file existed)", None, None, None
    earlier_regs = []
    for label, ev, rg in versions:
        errs += core.evidence_prefix_errors(prev_ev, ev, prev_label, label)
        if rg is None:
            if prev_rg is not None:
                errs.append(f"producers.json present at {prev_label} but absent at {label}")
            cur_reg = None
        else:
            cur_reg, rerrs = _registry_from(rg, reg_schema, f"producers.json@{label}")
            errs += rerrs
            if cur_reg is not None:
                if prev_rg is None:
                    errs += [f"{m} (at {label})" for m in core.registry_version_errors(rg, cur_reg, None, None)]
                elif prev_reg is not None:          # an unparsable predecessor is already reported
                    errs += [f"{m} (at {label})" for m in core.registry_version_errors(rg, cur_reg, prev_rg, prev_reg)]
                for anc_label, anc in earlier_regs:
                    errs += [f"{m} (at {label})" for m in
                             core.registry_immutability_errors(cur_reg, anc, f"producers.json@{anc_label}")]
                earlier_regs.append((label, cur_reg))
        prev_label, prev_ev, prev_rg, prev_reg = label, ev, rg, cur_reg
    return sorted(set(errs), key=errs.index)


def closure_successor_errors(old_dir, new_dir):
    """INV-30 (spec 19-11-26 6.4): the closure index is a byte-prefix successor, and every content-addressed file
    of the published assurance/ (projections, envelopes) is present and byte-identical in the new one."""
    errs = []
    old_i, new_i = Path(old_dir) / "closure" / "index.jsonl", Path(new_dir) / "closure" / "index.jsonl"
    if old_i.exists():
        nb = new_i.read_bytes() if new_i.exists() else None
        if nb is None or not nb.startswith(old_i.read_bytes()):
            errs.append("[INV-30:successor] successor: closure index not a byte-prefix successor of the published one")
    for sub in ("closure/projections", "external"):
        d = Path(old_dir) / sub
        if not d.is_dir():
            continue
        for f in sorted(d.iterdir()):
            g = Path(new_dir) / sub / f.name
            if not g.is_file():
                errs.append(f"[INV-30:successor] successor: content-addressed file removed: {sub}/{f.name}")
            elif g.read_bytes() != f.read_bytes():
                errs.append(f"[INV-30:successor] successor: content-addressed file changed: {sub}/{f.name}")
    return errs


def successor_errors(old_dir, new_dir, reg_schema):
    """validate --successor: the SAME pairwise rule on two explicit assurance/ dirs (and, v2, the closure)."""
    def rd(d, name):
        p = Path(d) / name
        return p.read_bytes() if p.exists() else None
    old_ev, old_rg = rd(old_dir, "evidence.jsonl"), rd(old_dir, "producers.json")
    new_ev, new_rg = rd(new_dir, "evidence.jsonl"), rd(new_dir, "producers.json")
    versions = []
    if old_ev is not None or old_rg is not None:
        versions.append(("published", old_ev, old_rg))
    versions.append(("dev", new_ev, new_rg))
    return walk_errors(versions, reg_schema) + closure_successor_errors(old_dir, new_dir)


# ---------------------------------------------------------------- item 3: schema freeze + E3
def schema_freeze_errors(root, schemas):
    import hashlib
    errs = []
    got = hashlib.sha256(Path(root, core.SCHEMA).read_bytes()).hexdigest()
    if got != core.SCHEMA_V1_SHA256:
        errs.append(f"schema freeze: sha256({core.SCHEMA}) = {got[:16]} != the pinned v1 hash "
                    f"(a change is assurance/evidence.v2.schema.json, never an edit; E2)")
    fx = Path(root, core.FIXTURE_CORPUS)
    if not fx.exists():
        return errs + [f"E3: fixture corpus {core.FIXTURE_CORPUS} missing"]
    lines = [ln for ln in fx.read_bytes().split(b"\n") if ln]
    if not lines:
        errs.append("E3: the fixture corpus is empty")
    for i, ln in enumerate(lines, 1):
        rec = core.parse_line(ln)
        for v, s in sorted(schemas.items()):
            e = s.errors(rec)
            if e:
                errs.append(f"E3: fixture line {i} is rejected by schema v{v}: {e[0]} "
                            f"(every schema must accept every earlier record unchanged)")
    return errs


# ---------------------------------------------------------------- items 4b/4c: rendered table cells
#: The closed cell vocabularies the renderer writes (render.row_status / render.independence_cell). A cited
#: row's cell must be EXACTLY one of them: a restyled cell (``**RED**``, ``Enforced``, `` `enforced` ``,
#: ``enforced (withheld)``) is RED, never silently skipped (Fable review note 1, H4/T6).
STATUS_VOCAB = ("GREEN", "RED", "advisory")
INDEPENDENCE_VOCAB = tuple(core.INDEPENDENCE_RANK) + (core.NOT_RECORDED,)
_SEP_CELL = re.compile(r":?-+:?")


_UNESCAPED_PIPE = re.compile(r"(?<!\\)\|")
ROW_SHAPE = "row shape does not match its header"


def _cells(line):
    r"""A table row's cells, split on UNESCAPED pipes (GFM: ``\|`` is cell content). A pipe inside a code span
    still splits, as in GFM; a row whose count then differs from its header's is RED (``cited_cells``)."""
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    return [c.strip() for c in _UNESCAPED_PIPE.split(s)]


def cited_cells(root, rel, records, header):
    """Every table row of ``rel`` that cites a record, with the cell under the column headed ``header``.

    Yields ``(lineno, line, cell, recs, shape)``: ``recs`` the records the row cites (by ``ev:`` prefix),
    ``cell`` the row's cell in the ``header`` column, or None when the row's table has no such column. The
    column is located by its HEADER only (the row above a ``|---|`` separator line), never by matching cell
    text, so another cell that happens to equal a vocabulary word is not read. A pipe line that is not under a
    header + separator is a headerless row (cell None). ``shape`` is None, or ROW_SHAPE when a headed row's
    cell count differs from its header's: an extra or missing pipe shifts the columns, so the cell under the
    header would be another column's -- the ONE point that makes such a row RED in every reader (Fable
    review should-fix: an escaped or code-span pipe in an earlier cell made the Independence cell misread)."""
    p = Path(root) / rel
    if not p.exists():
        return
    by_hex = {r["record_id"][4:]: r for r in records}
    lines = p.read_bytes().decode("utf-8", "replace").splitlines()
    i = 0
    while i < len(lines):
        if not lines[i].lstrip().startswith("|"):
            i += 1
            continue
        j = i
        while j < len(lines) and lines[j].lstrip().startswith("|"):
            j += 1
        block = lines[i:j]
        headed = len(block) >= 2 and all(_SEP_CELL.fullmatch(c) for c in _cells(block[1]))
        head_cells = _cells(block[0])
        cols = [k for k, c in enumerate(head_cells) if c == header] if headed else []
        col = cols[0] if len(cols) == 1 else None
        for n, line in enumerate(block):
            if headed and n == 1:
                continue
            recs = [r for m in render.CITE_RE.finditer(line) for k, r in by_hex.items() if k.startswith(m.group(1))]
            if not recs:
                continue
            cells = _cells(line)
            shape = ROW_SHAPE if headed and n >= 2 and len(cells) != len(head_cells) else None
            cell = cells[col] if col is not None and n >= 2 and col < len(cells) and shape is None else None
            yield i + n + 1, line, cell, recs, shape
        i = j


def advisory_red_errors(root, rel, records):
    """A5: an advisory record can NEVER render as RED. Checked on the rendered bytes, independently
    of the renderer (the two-sided check alone cannot catch a renderer that itself paints an advisory
    row RED, since both sides would then agree): every table row citing an advisory record must sit in
    a table with one ``Status`` column (located by header), and its Status cell must be exactly one of
    STATUS_VOCAB and not ``RED``. A missing, restyled or out-of-vocabulary cell is RED."""
    errs = []
    for i, _line, cell, recs, shape in cited_cells(root, rel, records, "Status"):
        if not any(r["class"] == "advisory" for r in recs):
            continue
        h = recs[0]["record_id"][4:4 + render.CITE_LEN]
        if shape:
            errs.append(f"{rel}:{i}: advisory record ev:{h} cited in a row whose {shape} (A5: an extra or "
                        f"missing pipe shifts the Status column, so it is never read)")
        elif cell is None:
            errs.append(f"{rel}:{i}: advisory record ev:{h} cited in a row with no Status column (A5: the "
                        f"status of every cited advisory row is checked; it cannot be located)")
        elif cell not in STATUS_VOCAB:
            errs.append(f"{rel}:{i}: advisory record ev:{h} has Status cell {cell!r}, not one of "
                        f"{list(STATUS_VOCAB)} (A5: a restyled status is never read as not-RED)")
        elif cell == "RED":
            errs.append(f"{rel}:{i}: advisory record ev:{h} rendered as RED (A5: an advisory record "
                        f"never renders RED)")
    return errs


def independence_overclaim_errors(root, rel, records):
    """D11 (review A6.4): a pass is never reported stronger than its separation. Checked on the rendered
    bytes, independently of the renderer (as A5): every table row citing a record must sit in a table with
    one ``Independence`` column (located by header), its cell must be exactly one of INDEPENDENCE_VOCAB
    (a restyled cell is RED, never skipped), and its rank must not exceed the record's own
    ``independence`` (absent, ``none`` and ``not recorded`` rank 0, so a row citing either never reads as
    independent)."""
    errs = []
    for i, _line, cell, recs, shape in cited_cells(root, rel, records, "Independence"):
        h = recs[0]["record_id"][4:4 + render.CITE_LEN]
        if shape:
            errs.append(f"{rel}:{i}: record ev:{h} cited in a row whose {shape} (D11: an extra or missing "
                        f"pipe shifts the Independence column, so it is never read)")
            continue
        if cell is None:
            errs.append(f"{rel}:{i}: record ev:{h} cited in a row with no Independence column (D11: the "
                        f"independence of every cited row is checked; it cannot be located)")
            continue
        if cell not in INDEPENDENCE_VOCAB:
            errs.append(f"{rel}:{i}: record ev:{h} has Independence cell {cell!r}, not one of "
                        f"{list(INDEPENDENCE_VOCAB)} (D11: a restyled independence is never read)")
            continue
        shown = core.INDEPENDENCE_RANK.get(cell, 0)
        for rec in recs:
            if shown > core.independence_rank(core.independence_of(rec)):
                have = core.independence_of(rec) or core.NOT_RECORDED
                errs.append(f"{rel}:{i}: record ev:{h} rendered with independence above its own "
                            f"({have}) (D11: a pass is never reported stronger than its separation)")
    return errs


# ---------------------------------------------------------------- item 5: byte hygiene
def byte_hygiene_errors(root, env=None):
    errs = []
    raw = core.git(root, "ls-files", "-z", "--", *[p.rstrip("/") for p in core.TEXT_PINNED], env=env).stdout
    files = [f.decode("utf-8") for f in raw.split(b"\0") if f]
    if not files:
        return errs
    out = core.git(root, "check-attr", "-z", "text", "--", *files, env=env).stdout.split(b"\0")
    for i in range(0, len(out) - 2, 3):
        path, _, value = out[i].decode(), out[i + 1], out[i + 2].decode()
        if value != "unset":
            src = core.git_text(root, "check-attr", "-a", "--", path, env=env)
            errs.append(f"byte hygiene: {path}: text attribute is {value!r}, not unset (the -text pin of "
                        f".gitattributes is missing or overridden; effective attributes: {src or '(none)'})")
    for f in files:
        if not f.startswith(core.IDENTITY_SET):
            continue
        p = Path(root, f)
        if p.is_file() and b"\r" in p.read_bytes():
            errs.append(f"byte hygiene: {f}: CR byte in the dev<->mirror identity set")
    return errs


# ---------------------------------------------------------------- item 6: dev checks
def oracle_policy_pin(root):
    p = Path(root, core.ORACLE_POLICY)
    if not p.exists():
        return None
    found = ORACLE_PIN_RE.findall(p.read_text(encoding="utf-8", errors="replace"))
    if not found:
        return None
    return max(found, key=lambda v: tuple(int(x) for x in v.split(".")))


def dev_errors(root, records, reg, sc, env=None):
    errs = []
    # (a) scrub over the identity set (records were checked with the scrub set in validate_bytes)
    raw = core.git(root, "ls-files", "-z", "--", *[p.rstrip("/") for p in core.IDENTITY_SET], env=env).stdout
    for f in [x.decode() for x in raw.split(b"\0") if x]:
        p = Path(root, f)
        if p.is_file():
            hit = sc.search(p.read_bytes().decode("utf-8", "replace"))
            if hit:
                errs.append(f"scrub: {f} carries a scrub term (the identity set must be scrub-free, req 8.5)")
    # (b) ancestry (N-11)
    head = core.git_text(root, "rev-parse", "HEAD", env=env)
    seen = {}
    for r in records:
        for fld, sha in (("producer_version", r["producer_version"]),
                         ("subject_commit", r["subject"]["subject_commit"])):
            if sha is None or sha in seen:
                continue
            rc = core.git(root, "merge-base", "--is-ancestor", sha, head, check=False, env=env).returncode
            seen[sha] = rc == 0
            if rc != 0:
                errs.append(f"{fld} {sha} is not an ancestor of HEAD (squash/rebase merge of an "
                            f"evidence-carrying branch? merges are --no-ff only)")
    # (c) the harness CPython pin == the policy pin (req 4.1 item 7)
    pin = oracle_policy_pin(root)
    if pin is None:
        errs.append(f"oracle policy pin: {core.ORACLE_POLICY} missing or holds no CPython version")
    else:
        for o in (reg.producers.get("conformance-harness") or {}).get("oracles", []):
            if o["name"] == "CPython" and o["version"] != pin:
                errs.append(f"oracle policy pin: conformance-harness registers CPython {o['version']} but "
                            f"{core.ORACLE_POLICY} pins {pin}")
    # (d) R4-S1 pinned-git-object consistency
    errs += consistency_errors(root, records, reg=reg, env=env)
    return errs


class _Objects:
    def __init__(self, root, env):
        self.root, self.env, self.cache, self.rd = root, env, {}, None

    def blob(self, rev, path):
        if self.rd is None:
            self.rd = core.ObjectReader(self.root, env=self.env)
        return self.rd.get(f"{rev}:{path}")

    def close(self):
        if self.rd is not None:
            self.rd.close()

    def json_at(self, rev, path):
        k = (rev, path)
        if k not in self.cache:
            raw = self.blob(rev, path)
            try:
                self.cache[k] = None if raw is None else json.loads(raw.decode("utf-8"))
            except ValueError:
                self.cache[k] = "invalid"
        return self.cache[k]

    def cargo(self, rev):
        k = (rev, "Cargo.toml")
        if k not in self.cache:
            import tomllib
            raw = self.blob(rev, "Cargo.toml")
            v = None
            if raw is not None:
                try:
                    doc = tomllib.loads(raw.decode("utf-8"))
                    v = (doc.get("workspace", {}).get("package", {}) or {}).get("version") \
                        or doc.get("package", {}).get("version")
                except (ValueError, UnicodeDecodeError):
                    v = None
            self.cache[k] = v
        return self.cache[k]

    def tag_commit(self, tag):
        r = core.git(self.root, "rev-parse", "-q", "--verify", f"refs/tags/{tag}^{{commit}}",
                     check=False, env=self.env)
        return r.stdout.decode().strip() if r.returncode == 0 else None


def baseline_tally(baseline, path):
    """req 7 mapping of a committed baseline's per-program statuses on ``path``."""
    counts = {"match": 0, "refused": 0, "diverges_silent": 0, "diverges_loud": 0, "inconclusive": 0}
    raw, bad = {}, []
    progs = baseline.get("programs") if isinstance(baseline, dict) else None
    if not isinstance(progs, dict):
        return None, None, ["baseline has no programs map"]
    n = 0
    for name, row in sorted(progs.items()):
        if not isinstance(row, dict) or path not in row:
            continue
        st = row[path]
        n += 1
        raw[st] = raw.get(st, 0) + 1
        if st not in HARNESS_STATUS:
            bad.append(f"program {name}: status {st!r} has no req 7 mapping (oracle_error is never baselined)")
            continue
        counts[HARNESS_STATUS[st]] += 1
    counts["n"] = n
    return counts, raw, bad


def finding_baseline_errors(ob, r, rid, sc, art):
    """R4-S1 (a') for one harness finding: its program and status against the baseline at subject_commit."""
    corpus, _, prog = r["subject"]["id"].partition("/")
    want_art = f"tests/conformance/{corpus}/baseline.json"
    if art != want_art:
        return [f"record {rid}: raw_ref.artifact {art!r} != {want_art!r}"]
    b = ob.json_at(sc, art)
    progs = b.get("programs") if isinstance(b, dict) else None
    if not isinstance(progs, dict):
        return [f"record {rid}: {art}@{sc[:12]} is missing, not JSON, or has no programs map"]
    row = progs.get(prog)
    path = r["path"]
    if not isinstance(row, dict) or path not in row:
        return [f"record {rid}: program {prog!r} has no {path} status in {art}@{sc[:12]} (a finding must "
                f"name a program the committed baseline holds)"]
    st = row[path]
    errs = []
    want = HARNESS_STATUS.get(st) if isinstance(st, str) else None
    got = core.VERDICT_TALLY.get((r["verdict"], r["divergence"]))
    if want is None:
        errs.append(f"record {rid}: {art}@{sc[:12]}: program {prog!r} status {st!r} has no req 7 mapping")
    elif got != want:
        errs.append(f"record {rid}: finding {r['verdict']}/{r['divergence']} for {prog!r} on {path} != its "
                    f"baseline status {st!r} ({want}) in {art}@{sc[:12]}")
    hs = (r.get("detail") or {}).get("harness_status")
    if hs != st:
        errs.append(f"record {rid}: detail.harness_status {hs!r} != the baseline status {st!r} of {prog!r} "
                    f"on {path} in {art}@{sc[:12]}")
    return errs


def consistency_errors(root, records, reg=None, env=None):
    ob = _Objects(root, env)
    try:
        return _consistency_errors(ob, records, reg)
    finally:
        ob.close()


def third_party_errors(ob, r, rid):
    """codex x1 B1 (dev, pinned git objects): the environment lock the record names, read at its
    producer_version, has the recorded sha256 and pins the recorded engine version exactly."""
    import hashlib
    d = r.get("detail") or {}
    lock, pv = d.get("env_lock"), r["producer_version"]
    b = ob.blob(pv, lock) if isinstance(lock, str) else None
    if b is None:
        return [f"record {rid}: environment lock {lock!r} is absent at producer_version {pv[:12]}"]
    errs = []
    if hashlib.sha256(b).hexdigest() != d.get("env_lock_sha256"):
        errs.append(f"record {rid}: detail.env_lock_sha256 != sha256({lock}@{pv[:12]})")
    impl = r["subject"]["implementation"]
    errs += [f"record {rid}: {lock}@{pv[:12]}: {m}" for m in core.lock_pin_errors(b, impl["name"], impl["version"])]
    return errs


def _consistency_errors(ob, records, reg=None):
    errs = []
    for r in records:
        s = r["subject"]
        if s["implementation"]["name"] != "pythscribe":
            p = ((reg.producers.get(r["producer"]) or {}).get("paths", {}).get(r["path"]) or {}) if reg else {}
            if p.get("subject_binding") == "third-party":
                errs += third_party_errors(ob, r, r["record_id"][4:16])
            continue
        rid = r["record_id"][4:16]
        sc = s["subject_commit"]
        # (e) v0.2.10 policy: subject = producer = HEAD at write time
        if r["producer_version"] != sc:
            errs.append(f"record {rid}: producer_version != subject_commit (req 4.1 item 6)")
        # (c) cargo version <-> Cargo.toml at subject_commit
        cv = ob.cargo(sc)
        if cv is None:
            errs.append(f"record {rid}: no readable Cargo.toml version at subject_commit {sc[:12]}")
        elif core.cargo_part(s["implementation"]["version"]) != cv:
            errs.append(f"record {rid}: implementation.version {s['implementation']['version']!r} does not "
                        f"match Cargo.toml {cv!r} at {sc[:12]}")
        # (b) release <-> tag, by the WRITER's own rule (core.release_of; r1 S-2): only the tag
        # v<Cargo.toml version at subject_commit> makes a record a release record
        if cv is not None:
            want_rel = core.release_of(cv, sc, ob.tag_commit)
            if s["release"] != want_rel:
                if s["release"] is None:
                    errs.append(f"record {rid}: subject_commit {sc[:12]} is the commit of tag v{cv} but "
                                f"release is null")
                else:
                    tc = ob.tag_commit(f"v{s['release']}")
                    if tc is None:
                        errs.append(f"record {rid}: release {s['release']} but tag v{s['release']} is absent "
                                    f"in this clone (fetch the v* tags)")
                    elif tc != sc:
                        errs.append(f"record {rid}: release {s['release']} but tag v{s['release']} is "
                                    f"{tc[:12]}, not subject_commit {sc[:12]}")
                    else:
                        errs.append(f"record {rid}: release {s['release']} but Cargo.toml at {sc[:12]} "
                                    f"says {cv!r}")
        art = r["raw_ref"]["artifact"]
        # (a') each harness FINDING names a program the committed baseline holds on its path, with the
        # verdict/divergence its baseline status maps to (req 7) and that status as detail.harness_status
        # (r1 S-4: matching the summary counts alone let a forged finding name the wrong program)
        if r["record_kind"] == "finding" and r["producer"] in BASELINE_PRODUCERS:
            errs += finding_baseline_errors(ob, r, rid, sc, art)
        # (a) harness summary counts == the committed baseline at subject_commit
        if r["record_kind"] == "summary" and r["producer"] in BASELINE_PRODUCERS:
            want_art = f"tests/conformance/{s['id']}/baseline.json"
            if art != want_art:
                errs.append(f"record {rid}: raw_ref.artifact {art!r} != {want_art!r}")
            else:
                b = ob.json_at(sc, art)
                if not isinstance(b, dict):
                    errs.append(f"record {rid}: {art}@{sc[:12]} is missing or not JSON")
                else:
                    counts, rawc, bad = baseline_tally(b, r["path"])
                    errs += [f"record {rid}: {art}@{sc[:12]}: {m}" for m in bad]
                    if counts is not None:
                        for k in ("n", "match", "refused", "diverges_silent", "diverges_loud", "inconclusive"):
                            if r["counts"][k] != counts[k]:
                                errs.append(f"record {rid}: counts differ from {art}@{sc[:12]}: "
                                            f"{k} {r['counts'][k]} != {counts[k]}")
                        dsc = (r.get("detail") or {}).get("status_counts")
                        if isinstance(dsc, dict):
                            a = {k: v for k, v in dsc.items() if v}
                            if a != {k: v for k, v in rawc.items() if v}:
                                errs.append(f"record {rid}: detail.status_counts differ from {art}@{sc[:12]}")
        # (d) content_sha256 <-> MANIFEST at subject_commit
        if r["record_kind"] == "finding" and s["kind"] in ("program", "udf"):
            corpus_dir = art.rsplit("/", 1)[0] if "/" in art else ""
            man = ob.json_at(sc, f"{corpus_dir}/{MANIFEST}")
            prog = s["id"].split("/", 1)[1] if "/" in s["id"] else s["id"]
            if not isinstance(man, dict) or not isinstance(man.get("programs"), dict):
                errs.append(f"record {rid}: no {MANIFEST} with programs at {corpus_dir}@{sc[:12]}")
            else:
                keys = [k for k in man["programs"] if os.path.splitext(k)[0] == prog]
                if len(keys) != 1:
                    errs.append(f"record {rid}: {prog!r} has {len(keys)} {MANIFEST} entries at {sc[:12]}")
                elif man["programs"][keys[0]] != s.get("content_sha256"):
                    errs.append(f"record {rid}: content_sha256 != {MANIFEST} entry for {prog!r} at {sc[:12]}")
    return errs


# ---------------------------------------------------------------- v2 driver (spec 19-11-26)
def _code_of_v1(m):
    if "byte-prefix" in m or "present->absent" in m or "lines removed" in m:
        return "INV-13:history"
    if "immutable" in m or "did not increase" in m:
        return "IMM:registry-changed"
    if m.startswith("schema freeze"):
        return "INV-13:schema-pin"
    if m.startswith("E3"):
        return "INV-13:fixture"
    if "is not an ancestor of HEAD" in m:
        return "ANC:ancestry"
    if m.startswith("assurance/REPORT.md") or m.startswith("TRUST.md") or "rendered" in m:
        return "INV-8:rendering-differs"
    return "V1:rule"


def v2_history_errors(root, env=None):
    """dev: the closure index is append-only along first-parent history, and every registered version of
    policies.json / assumptions.json is immutable with a strictly increasing top-level version (6.3)."""
    rep = []
    files = (closure.INDEX, v2.POLICIES, v2.ASSUMPTIONS)
    out = core.git_text(root, "rev-list", "--first-parent", "--reverse", "HEAD", "--", *files, env=env)
    prev = {f: None for f in files}
    with core.ObjectReader(root, env=env) as rd:
        commits = [c for c in out.split("\n") if c]
        for label, getb in [(c[:12], lambda f, c=c: rd.get(f"{c}:{f}")) for c in commits] + [
                ("working tree", lambda f: Path(root, f).read_bytes() if Path(root, f).exists() else None)]:
            for f in files:
                b = getb(f)
                old = prev[f]
                if f == closure.INDEX:
                    if old is not None and (b is None or not b.startswith(old)):
                        rep.append(("INV-13:history", f"{f}: {label} is not a byte-prefix successor (append-only)"))
                elif old is not None and b is not None and b != old:
                    try:
                        o, n = v2.load_json_bytes(old), v2.load_json_bytes(b)
                    except ValueError:
                        o = n = None
                    if o is not None and n is not None:
                        vk = "policies_version" if f == v2.POLICIES else "assumptions_version"
                        if not (isinstance(n.get(vk), int) and isinstance(o.get(vk), int) and n[vk] > o[vk]):
                            rep.append(("IMM:registry-changed", f"{f} changed at {label} but {vk} did not increase"))
                        def versioned(d, sec):
                                """(ident, versions) pairs; lookups are keyed producer/path -> service -> version."""
                                for ident, vers in (d.get(sec) or {}).items():
                                    if sec == "lookups" and isinstance(vers, dict):
                                        for svc, vv in vers.items():
                                            yield f"{ident}/{svc}", vv
                                    else:
                                        yield ident, vers
                        nflat = {sec: dict(versioned(n, sec)) for sec in n if isinstance(n.get(sec), dict)}
                        for sec, ov in o.items():
                            if isinstance(ov, dict):
                                for ident, vers in versioned(o, sec):
                                    if not isinstance(vers, dict):
                                        continue
                                    for ver, body in vers.items():
                                        nv = (nflat.get(sec) or {}).get(ident)
                                        nb = nv.get(ver) if isinstance(nv, dict) else None
                                        if nb != body:
                                            rep.append(("IMM:registry-changed", f"{f}: registered version changed "
                                                        f"{sec}/{ident}@{ver} at {label}"))
                elif old is not None and b is None:
                    rep.append(("IMM:registry-changed", f"{f} deleted at {label}"))
                if b is not None:
                    prev[f] = b
    return rep


def v2_dev_errors(root, records, ck, reg, env=None):
    """The dev-only v2 checks (6.3 rows with public = no)."""
    out = []
    entries, _ = closure.parse_index(closure.read_index(root))
    for m in closure.git_errors(root, entries, env=env):
        out.append(("INV-21:closure-git", m))
    head = core.git_text(root, "rev-parse", "HEAD", env=env)
    seen, anc, pdirs = {}, {}, {}
    rd = core.ObjectReader(root, env=env)
    for r in records:
        if r.get("record_kind") == "migration":
            c = (r.get("operation") or {}).get("commit")
            if isinstance(c, str) and c not in seen:
                seen[c] = core.git(root, "merge-base", "--is-ancestor", c, head, check=False, env=env).returncode == 0
                if not seen[c]:
                    out.append(("INV-20:ancestry", f"migration operation commit {c[:12]} is not an ancestor of HEAD"))
        if r.get("schema_version") != 2:
            continue
        e = ck.eff(r)
        for x in r.get("establishing") or []:
            if not isinstance(x, dict) or not isinstance(x.get("ref"), dict):
                continue
            if x.get("form") == "reproducer":
                res, inp = x["ref"].get("result") or {}, x["ref"].get("input") or {}
                c = res.get("commit")
                cdir = (res.get("artifact") or "").rsplit("/", 1)[0]
                if not isinstance(c, str):
                    continue
                if (c, cdir) not in pdirs:
                    cfg = rd.get(f"{c}:{cdir}/corpus.json")
                    try:
                        pdirs[(c, cdir)] = (json.loads(cfg).get("programs_dir") or "") if cfg else ""
                    except ValueError:
                        pdirs[(c, cdir)] = ""
                b = rd.get(f"{c}:" + "/".join(y for y in (cdir, pdirs[(c, cdir)], inp.get("path", "")) if y))
                if b is None or closure.sha256(b.replace(b"\r\n", b"\n")) != inp.get("sha256"):
                    out.append(("INV-19:input-bytes", f"{r['record_id'][4:16]}: reproducer input bytes at "
                                f"{c[:12]} do not hash to the pin"))
                if c not in anc:
                    anc[c] = core.git(root, "merge-base", "--is-ancestor", c, head, check=False, env=env).returncode == 0
                if not anc[c]:
                    out.append(("ANC:ancestry", f"{r['record_id'][4:16]}: reproducer commit is not an ancestor"))
            elif x.get("form") == "complete_path":
                for st in x["ref"].get("steps") or []:
                    loc = (st or {}).get("location") or {}
                    b = rd.get(f"{e.get('producer_version')}:{loc.get('path', '')}")
                    if b is None or closure.sha256(b) != loc.get("sha256"):
                        out.append(("INV-19:input-bytes", f"{r['record_id'][4:16]}: step location bytes differ "
                                    f"from the pin (dev)"))
    rd.close()
    return out


def v2_transaction_errors(root, ck, env=None):
    """INV-30 under dev: the pending-delta rule and the published tree, whatever else the ledger reports."""
    out = []
    head = core.git_text(root, "rev-parse", "HEAD", env=env)
    d = closure.Delta(root, env)
    if not d.empty():
        out.append(("INV-30:not-published", "evidence output not published (the pending delta is not empty)"))
        mode, pending, derived = closure.pending_derivation(root, ck, d, env=env)   # the writer's derivation
        if mode != "merge":                                # a merge in progress is judged by merge mode
            for m in closure.delta_errors(root, mode, pending, derived, head, env=env, delta=d):
                out.append(("INV-30:pending-delta", m))
    for m in closure.head_closed_errors(root, env=env):
        out.append(("INV-30:not-published", m))
    return out


def run_v2(root, profile, env=None):
    """(Reporter, records): the v2 validator. ``public`` makes no git call and reads only shipped files."""
    rep = v2.Reporter()
    if profile == "dev":
        try:
            shallow, _ = core.shallow_state(root, env=env)
        except core.GitError as e:
            rep.add("V1:rule", f"history unverifiable: {e}")
            return rep, []
        if shallow:
            rep.add("V1:rule", "history unverifiable: shallow clone (the gate deepens with git fetch --unshallow; "
                    "it never passes on missing history)")
            return rep, []
    try:
        schemas = core.schema_versions(root)
        reg_schema = core.load_schema_file(root / core.REGISTRY_SCHEMA)
        reg = core.load_registry(root)
    except (core.RegistryError, OSError, ValueError) as e:
        for m in str(e).split("; "):
            rep.add("INV-22:ceiling" if "exceeds MAX" in m else
                    "INV-22:oracle-not-allowed" if ("not allowed for" in m or "reserved to" in m or
                                                    "is not a " in m and "oracle" in m) else "V1:rule",
                    f"schema/registry: {m}")
        return rep, []
    for m in v2.check_table_errors(root):
        rep.add("INV-28:check-table", m)
    for m in v2.relation_errors(root):
        rep.add("INV-22:relation-fixture", m)
    for m in v2.schema_statement_errors(core.read_json_file(root / v2.SCHEMA_V2)):
        rep.add("INV-9:statement-map", m)
    sc = None
    try:
        sc = scrub_mod.load(root) if profile == "dev" else None
    except scrub_mod.ScrubError as e:
        rep.add("V1:rule", str(e))
    ev = root / core.EVIDENCE
    data = ev.read_bytes() if ev.exists() else b""
    lrep, records, ck = v2.validate_ledger(root, profile, data, reg, schemas, sc, env)
    rep.items += lrep.items
    for m in schema_freeze_errors(root, schemas):
        rep.add(_code_of_v1(m), m)
    if not lrep.items:
        rep.items += v2_render_errors(root, records, reg, ck)
    if profile == "dev":
        versions = history_versions(root, env=env)
        for m in walk_errors(versions, reg_schema):
            rep.add(_code_of_v1(m), m)
        for c, m in v2_history_errors(root, env=env):
            rep.add(c, m)
        for m in byte_hygiene_errors(root, env=env):
            rep.add("V1:rule", m)
        if sc is not None and not lrep.items:
            for m in dev_errors(root, [r for r in records if "producer" in r], reg, sc, env=env):
                rep.add(_code_of_v1(m), m)
            for c, m in v2_dev_errors(root, records, ck, reg, env=env):
                rep.add(c, m)
        for c, m in v2_transaction_errors(root, ck, env=env):
            rep.add(c, m)
    else:
        for f in [p for p in core.IDENTITY_SET if (root / p).is_file()]:
            if b"\r" in (root / f).read_bytes():
                rep.add("V1:rule", f"byte hygiene: {f}: CR byte in the dev<->mirror identity set")
    return rep, records


V2_REQUIRED_COLS = ("Observation", "Analysis", "Scope", "Severity", "Guarantee", "Unknowns", "Record")
VIEW_CLEAN_RE = re.compile(r"^View: no finding within this scope", re.M)


def v2_render_errors(root, records, reg, ck):
    """R1-R5 (INV-8, INV-9, INV-15, INV-20): the renderings two-sided (the renderer's bytes) AND the cells checked
    independently of the renderer, located by header, against the validator's own levels and unknowns."""
    out = []
    by_hex = {r["record_id"][4:]: r for r in records}
    mig_of = {r["migrates"]: r for r in records if r.get("record_kind") == "migration"}
    for rel in (core.REPORT, core.TRUST):
        p = root / rel
        if rel == core.TRUST and not p.exists():
            continue
        for m in render.check_file_v2(root, rel, records, reg, ck, closure.use_git(root, ck.profile)):
            out.append(("INV-8:rendering-differs", m))
        if not p.exists():
            continue
        text = render.current_text(root, rel, closure.use_git(root, ck.profile), ck.env)
        lines = text.splitlines()
        rows_info = []
        i = 0
        while i < len(lines):
            if not lines[i].lstrip().startswith("|"):
                i += 1
                continue
            j = i
            while j < len(lines) and lines[j].lstrip().startswith("|"):
                j += 1
            block = lines[i:j]
            head = _cells(block[0])
            headed = len(block) >= 2 and all(_SEP_CELL.fullmatch(c) for c in _cells(block[1]))
            cites = any(render.CITE_RE.search(ln) for ln in block[2:])
            if headed and cites:
                for col in V2_REQUIRED_COLS:
                    if head.count(col) != 1:
                        out.append(("INV-9:column-missing", f"{rel}:{i + 1}: required column {col!r} missing or "
                                    f"repeated (the four statement kinds are kept in separate columns)"))
            col = {h: k for k, h in enumerate(head)} if headed else {}
            for n, ln in enumerate(block[2:] if headed else [], start=i + 3):
                hexes = [m.group(1) for m in render.CITE_RE.finditer(ln)]
                recs = [r for h in hexes for k, r in by_hex.items() if k.startswith(h)]
                if not recs:
                    continue
                cells = _cells(ln)
                if len(cells) != len(head):
                    out.append(("INV-9:cell-kind", f"{rel}:{n}: {ROW_SHAPE}"))
                    continue
                v1r = next((r for r in recs if r.get("schema_version") == 1), None)
                m = mig_of.get(v1r["record_id"]) if v1r else next((r for r in recs if r.get("schema_version") == 2), None)
                if m is None:
                    continue
                kind = m.get("evidence_kind")
                lvl = ck.level.get(m["record_id"], "advisory")
                rows_info.append(lvl == "info" and kind != "UNKNOWN")
                sev = cells[col["Severity"]] if "Severity" in col else None
                if sev is not None:
                    if sev not in render.SEVERITY_VOCAB:
                        out.append(("INV-8:vocabulary", f"{rel}:{n}: severity cell {sev!r} outside the closed "
                                    f"vocabulary {list(render.SEVERITY_VOCAB)}"))
                    elif kind == "UNKNOWN" and sev != "unresolved":
                        out.append(("INV-15:unknown-clean", f"{rel}:{n}: an UNKNOWN-kind record rendered {sev!r}"))
                    elif sev != render.severity_cell(kind, lvl):
                        out.append(("INV-8:vocabulary", f"{rel}:{n}: severity cell {sev!r} is not the record's "
                                    f"aggregated level {lvl}"))
                    eff = v1r or m
                    if eff.get("class") == "advisory" and sev == "RED":
                        out.append(("INV-5:advisory-red", f"{rel}:{n}: an advisory record rendered RED"))
                if "Unknowns" in col:
                    want = ", ".join(sorted(ck.unk.get(m["record_id"], set())))
                    if cells[col["Unknowns"]] != render.cell(want):
                        out.append(("INV-8:unknowns-cell", f"{rel}:{n}: unknowns cell is not the record's unknowns "
                                    f"(the union over every counted child)"))
                if "Guarantee" in col:
                    g = cells[col["Guarantee"]]
                    want = render.cell(render._guarantee_cell(m.get("guarantee")))
                    if g != want:
                        out.append(("INV-9:guarantee-cell", f"{rel}:{n}: guarantee cell is not empty or the record's "
                                    f"registered property"))
                if "Analysis" in col and cells[col["Analysis"]] in render.SEVERITY_VOCAB:
                    out.append(("INV-9:cell-kind", f"{rel}:{n}: a severity word under the Analysis header"))
                if v1r is not None and "Producer" in col and cells[col["Producer"]] != v1r["producer"]:
                    out.append(("INV-20:rendered-identity", f"{rel}:{n}: rendered identity differs from the migrated "
                                f"v1 record's"))
                if v1r is not None and "Build" in col and \
                        cells[col["Build"]] != v1r["subject"]["implementation"]["version"]:
                    out.append(("INV-20:rendered-identity", f"{rel}:{n}: rendered build differs from the migrated "
                                f"v1 record's"))
            i = j
        if VIEW_CLEAN_RE.search(text) and not all(rows_info):
            out.append(("INV-8:view-clean", f"{rel}: the view states no finding within this scope with a row that is "
                        f"not info"))
        for m in independence_overclaim_errors(root, rel, records):
            out.append(("INV-9:cell-kind", m))
    return out


def migration_report(records, ck):
    """The migration report (plan group 2 exit): kinds, levels and reproducers of the migration records."""
    mig = [r for r in records if r.get("record_kind") == "migration"]
    if not mig:
        return None
    kinds = {}
    for r in mig:
        kinds[r["evidence_kind"]] = kinds.get(r["evidence_kind"], 0) + 1
    lv = {}
    for r in mig:
        lv[r["severity"]["level"]] = lv.get(r["severity"]["level"], 0) + 1
    rp = sum(1 for r in mig for x in r["establishing"] if x.get("form") == "reproducer")
    ks = " ".join(f"{k} {kinds.get(k, 0)}" for k in ("DIFFERENTIAL_TEST", "UNKNOWN"))
    ls = " ".join(f"{k} {lv.get(k, 0)}" for k in ("RED", "advisory", "info"))
    return f"migration report: kind {ks}; {ls}; reproducer {rp}"


def ok_line_v2(records, profile):
    n1 = sum(1 for r in records if r.get("schema_version") == 1)
    nm = sum(1 for r in records if r.get("record_kind") == "migration")
    n2 = len(records) - n1
    tail = ("closure checked against git" if profile == "dev" else
            "closure re-derived from shipped projections; dev-only checks not run: " + ", ".join(v2.dev_only_checks()))
    return f"OK ({len(records)} records: {n1} v1, {n2} v2 incl. {nm} migration; profile {profile}; {tail})"


# ---------------------------------------------------------------- driver
def run(root, profile, env=None):
    """Return (errors, n_records, n_versions)."""
    root = Path(root)
    if v2.cutover(root):
        rep, records = run_v2(root, profile, env)
        return rep.lines(), len(records), 0
    try:
        shallow, _ = core.shallow_state(root, env=env)
    except core.GitError as e:
        return [f"history unverifiable: {e}"], 0, 0
    if shallow:
        return ["history unverifiable: shallow clone (the gate deepens with git fetch --unshallow; "
                "it never passes on missing history)"], 0, 0
    errs = []
    try:
        schemas = core.schema_versions(root)
        reg_schema = core.load_schema_file(root / core.REGISTRY_SCHEMA)
        reg = core.load_registry(root)
    except (core.RegistryError, OSError, ValueError) as e:
        return [f"schema/registry: {e}"], 0, 0
    sc = None
    if profile == "dev":
        try:
            sc = scrub_mod.load(root)
        except scrub_mod.ScrubError as e:
            errs.append(str(e))
    ev = root / core.EVIDENCE
    data = ev.read_bytes() if ev.exists() else b""
    verrs, records = core.validate_bytes(data, reg, schemas, sc)
    errs += verrs
    versions = history_versions(root, env=env)
    errs += walk_errors(versions, reg_schema)
    errs += schema_freeze_errors(root, schemas)
    if not verrs:
        git = closure.use_git(root, profile)
        errs += render.check_file(root, core.REPORT, records, reg, git=git)
        errs += advisory_red_errors(root, core.REPORT, records)
        errs += independence_overclaim_errors(root, core.REPORT, records)
        if (root / core.TRUST).exists():
            errs += render.check_file(root, core.TRUST, records, reg, git=git)
            errs += advisory_red_errors(root, core.TRUST, records)
            errs += independence_overclaim_errors(root, core.TRUST, records)
    errs += byte_hygiene_errors(root, env=env)
    if profile == "dev" and sc is not None and not verrs:
        errs += dev_errors(root, records, reg, sc, env=env)
    return errs, len(records), len(versions)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) == 3 and argv[0] == "--successor":
        reg_schema = core.load_schema_file(Path.cwd() / core.REGISTRY_SCHEMA)
        errs = successor_errors(argv[1], argv[2], reg_schema)
        for e in errs:
            print(f"evidence-validate: RED: {e}", file=sys.stderr)
        if not errs:
            print("evidence-validate: successor OK (published evidence is a byte-prefix; registry immutable)")
        return 1 if errs else 0
    if len(argv) != 2 or argv[0] != "--profile" or argv[1] not in ("dev", "public"):
        print("usage: python -m tools.evidence.validate --profile dev|public | --successor OLD NEW",
              file=sys.stderr)
        return 2
    if v2.cutover(Path.cwd()):
        rep, records = run_v2(Path.cwd(), argv[1])
        for e in rep.lines():
            print(f"evidence-validate: RED: {e}", file=sys.stderr)
        if rep.items:
            return 1
        line = ok_line_v2(records, argv[1])
        if argv[1] == "public":
            miss = v2.public_line_errors(Path.cwd(), line)
            if miss:
                for m in miss:
                    print(f"evidence-validate: RED: [INV-28:public-line] {m}", file=sys.stderr)
                return 1
        print(f"evidence-validate: {line}")
        mr = migration_report(records, None)
        if mr:
            print(f"evidence-validate: {mr}")
        return 0
    errs, n, nv = run(Path.cwd(), argv[1])
    for e in errs:
        print(f"evidence-validate: RED: {e}", file=sys.stderr)
    if errs:
        return 1
    print(f"evidence-validate: OK ({n} records, {nv} history versions, profile {argv[1]})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
