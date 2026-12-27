"""The mutation sweep: a record damaged below ANY field boundary is refused by the grammar.

`sweep(record, check)` walks every node of a record's JSON tree (every object member and every list element, at
every depth) and applies, at each one, every structural mutation a dropped field, an emptied value, a truncated
record or a mistyped value can produce:

- deletion    the member is removed from its object / the element from its list;
- emptying    a non-empty string, list or object becomes `""`, `[]`, `{}`;
- truncation  a string or list loses its tail (its last item, and its second half; a string of at most 24
              characters, i.e. every kind, name and enumeration value: every proper prefix);
- type change the value is replaced by a value of each OTHER JSON type (`null`, `true`, `0`, `""`, `[]`, `{}`);
- addition    an object gains a member it does not have (`"+": 0`);
- kind change a node in a position where the grammar admits only certain kinds (a dtype, a store, an index, an
              exception graph) is replaced by a well-formed node of a kind that position does not admit: `py.none`,
              and an `unobservable` node (a refusal is valid only where a VALUE may stand).

Each mutant is handed to `check` (the validator: `d1_schema.cell_object_problems`, `manifest_problems`,
`value_problems`); a mutant the validator accepts is a SURVIVOR, and one it raises on is a CRASH (a validator
refuses a damaged record, it never fails on one). The grammar is built so that there is none: every
node has exactly its fields, every sequence its counted length, every string a fixed or prefixed length, and
`null` is valid nowhere. (A substitution of one well-formed value by another of the same shape is not a mutation
here: that is a different observation, which the byte comparison sees.)

`semantic(record, check, inverse)` is the second family: mutations INSIDE well-formed nodes, which leave the record
well-formed JSON of the right shape and change what it MEANS:

- node to py.none   every node below the root is replaced by a `py.none` node;
- node type change  ... and by a well-formed minimal node of every other scalar value kind (`SCALAR_NODES`);
- member deletion   an element of a node's list is removed TOGETHER with what counts it (every integer member of the
                    node equal to the list's length, a one-integer shape list, the matching bit of a validity
                    string), so the count stays true;
- empty name        every non-empty length-prefixed string (a class name, a field name, a type string, a text, a
                    hex leaf) becomes the empty one, `0:`;
- integer bound     every integer leaf (a member, or a sampled element of a list) becomes each value of the bound
                    catalogue (`BOUNDS`: its neighbours, -1, 0, 1 and the edges of the C int and int64 ranges) it is
                    not already: a bound, a flag word, a count no list counts, a step, an offset.

One integer position is out of the validator's reach and is not mutated by `integer bound` (`out_of_reach`): the
`fold` of a timestamp under a `zoneinfo.ZoneInfo` zone. Whether a wall time is ambiguous there is a fact of the
host's time-zone database, and the comparator is standard library only and host independent; under no zone or a
fixed offset (`datetime.timezone`) `fold` is 0, and the grammar says so.

Such a mutant may be ANOTHER VALID OBSERVATION (a list whose element is now `None`), so the verdict has four
values: `red` (the validator refuses it), `valid` (the validator accepts it, `inverse` builds the object it
describes, and that object describes itself as the mutant: a state an object has), `renormalized` (accepted and
built, but the object's own record is another one: the library normalised the description; `inverse` reports it by
raising an exception whose class is named `Renormalized`) and `impossible` (accepted, and the inverse raises: a
state no object has, which the validator admitted). The sweep's requirement is that `impossible` is 0 (a damaged
record is refused at validation, never at rebuild); the caller decides which `renormalized` cases it tolerates.

In a list of more than four JSON scalars (the hex leaves of one array) the element-level mutations are applied to
the first two, the middle and the last element; every list of nodes is walked in full.
"""
from __future__ import annotations

import hashlib
import json

import d1_schema as S

TYPE_REPS = (None, True, 0, "", [], {})


def _jtype(v) -> str:
    return "null" if v is None else type(v).__name__


def _replacements(v) -> list[tuple[str, object]]:
    out = []
    t = type(v)
    if t in (str, list, dict) and len(v):
        out.append(("emptying", t()))
    if t is str and 2 <= len(v) <= 24:  # a short string (a kind, a name, a count prefix): every proper prefix
        out += [("truncation", v[:i]) for i in range(1, len(v))]
    elif t in (str, list) and len(v) >= 2:
        out.append(("truncation", v[:-1]))
        if len(v) // 2 not in (0, len(v) - 1):
            out.append(("truncation", v[:len(v) // 2]))
    out += [("type change", r) for r in TYPE_REPS if _jtype(r) != _jtype(v)]
    return out


def _children(v):
    if type(v) is dict:
        return [(k, v[k]) for k in sorted(v)]
    if type(v) is list:
        idx = range(len(v))
        if len(v) > 4 and all(type(x) not in (dict, list) for x in v):
            idx = sorted({0, 1, len(v) // 2, len(v) - 1})
        return [(i, v[i]) for i in idx]
    return []


def sweep(root, check, max_survivors: int = 20, every: int = 1) -> dict:
    """{mutations, red, by_op, survivors, crashed}: every structural mutation of `root`, each restored after its
    check. `check(root)` returns the validator's problems for the (mutated) record. `every` > 1 judges every
    `every`-th mutation only (a deterministic sample, for a check that costs a whole comparison)."""
    out = {"mutations": 0, "red": 0, "by_op": {}, "survivors": [], "crashed": []}
    seen = [0]

    def judge(op, path, record=None):
        seen[0] += 1
        if seen[0] % every:
            return
        out["mutations"] += 1
        row = out["by_op"].setdefault(op, [0, 0])
        row[0] += 1
        where = f"{op} at {'.'.join(map(str, path)) or '<root>'}"
        try:
            refused = bool(check(root if record is None else record[0]))
        except Exception as e:  # a validator must REFUSE a damaged record, never raise on it
            if len(out["crashed"]) < max_survivors:
                out["crashed"].append(f"{where}: the validator raised {type(e).__name__}: {e}"[:200])
            return
        if refused:
            out["red"] += 1
            row[1] += 1
        elif len(out["survivors"]) < max_survivors:
            out["survivors"].append(where)

    def visit(parent, key, v, path):
        if type(v) is dict:
            v["+"] = 0
            judge("addition", path)
            del v["+"]
        if parent is not None:
            # deletion
            if type(parent) is dict:
                del parent[key]
                judge("deletion", path)
                parent[key] = v
            else:
                del parent[key]
                judge("deletion", path)
                parent.insert(key, v)
            for op, new in _replacements(v):
                parent[key] = new
                judge(op, path)
            parent[key] = v
        if type(v) is dict and v.get("k") in S.GRAMMAR:
            for f, spec in S.GRAMMAR[v["k"]][0].items():  # the positions typed by the grammar itself
                if type(spec) is not S.Node or not spec.kinds or f not in v:
                    continue
                for other in ({"k": "py.none"}, {"k": "unobservable", "type": "1:x"}):
                    if other["k"] not in spec.kinds:
                        old, v[f] = v[f], other
                        judge("kind change", path + (f,))
                        v[f] = old
        for k, c in _children(v):
            visit(v, k, c, path + (k,))

    visit(None, None, root, ())
    for op, new in _replacements(root):  # the record itself emptied, truncated or mistyped
        judge(op, (), [new])
    return out


SCALAR_NODES = ({"k": "py.none"}, {"k": "py.bool", "v": False}, {"k": "py.int", "v": 0},
                {"k": "py.float", "bits": "0" * 16}, {"k": "py.str", "s": "0:"}, {"k": "py.bytes", "h": "0:"},
                {"k": "py.list", "n": 0, "items": []}, {"k": "py.tuple", "n": 0, "items": []},
                {"k": "py.dict", "n": 0, "items": []})
SEMANTIC_OPS = ("node to py.none", "node type change", "member deletion", "empty name", "integer bound")
BOUNDS = (-1, 0, 1, 2 ** 31 - 1, 2 ** 31, -2 ** 31 - 1, 2 ** 63 - 1, 2 ** 63, -2 ** 63, -2 ** 63 - 1)


def _bounds(v: int) -> list[int]:
    return sorted(set(BOUNDS) | {v - 1, v + 1} - {v})


def out_of_reach(parent, key) -> bool:
    """An integer position the validator cannot judge from the record alone (see the module docstring)."""
    return type(parent) is dict and parent.get("k") == "pd.timestamp" and key == "fold" \
        and parent["tz"].get("k") == "py.reduced" and S.untext(parent["tz"]["type"]) == "zoneinfo.ZoneInfo"


def _is_node(v) -> bool:
    return type(v) is dict and v.get("k") in S.GRAMMAR


def _counted_deletions(node: dict):
    """(member, index, apply, restore) for every sampled element of every list member of `node` that some other
    member counts: an integer member equal to the list's length, a one-integer shape list, a bit string with one
    bit per element, or a VALIDITY string whose `1` bits are the elements (an Arrow array holds the valid slots
    only: the element's bit goes, and the integer that counts the bits goes down)."""
    for f in sorted(node):
        lst = node[f]
        if type(lst) is not list or not lst:
            continue
        n = len(lst)
        strs = [g for g in node if type(node[g]) is str and node[g] and set(node[g]) <= {"0", "1"}]
        bits = [g for g in strs if len(node[g]) == n]
        ones = [g for g in strs if len(node[g]) != n and node[g].count("1") == n]
        ints = [g for g in node if type(node[g]) is int and (node[g] == n or any(node[g] == len(node[b]) for b in ones))]
        shapes = [g for g in node if g != f and type(node[g]) is list and len(node[g]) == 1 and type(node[g][0]) is int
                  and node[g][0] == n]
        if not (ints or shapes or bits or ones):
            continue  # (nothing counts it: its plain deletion is the structural sweep's)
        for i, _ in _children(lst):
            def apply(f=f, i=i, ints=ints, shapes=shapes, bits=bits, ones=ones):
                saved = (node[f][i], {g: node[g] for g in bits + ones})
                del node[f][i]
                for g in ints:
                    node[g] -= 1
                for g in shapes:
                    node[g][0] -= 1
                for g in bits:
                    node[g] = node[g][:i] + node[g][i + 1:]
                for g in ones:
                    at = [k for k, c in enumerate(node[g]) if c == "1"][i]
                    node[g] = node[g][:at] + node[g][at + 1:]
                return saved

            def restore(saved, f=f, i=i, ints=ints, shapes=shapes):
                node[f].insert(i, saved[0])
                for g in ints:
                    node[g] += 1
                for g in shapes:
                    node[g][0] += 1
                node.update(saved[1])
            yield f, i, apply, restore


def semantic(root, check, inverse, max_listed: int = 20) -> dict:
    """{generated, red, valid, impossible, by_op: {op: [generated, red, valid, impossible]}, impossible_cases,
    crashed}: every semantic mutation of `root` (see the module docstring), each restored after its verdict.
    `check(root)` -> the validator's problems; `inverse(root)` builds what an ACCEPTED record describes (raises
    when no object has that description)."""
    out = {"generated": 0, "red": 0, "valid": 0, "impossible": 0, "renormalized": 0,
           "by_op": {op: [0, 0, 0, 0, 0] for op in SEMANTIC_OPS}, "impossible_cases": [], "renormalized_cases": [],
           "crashed": []}

    def judge(op, path):
        where = f"{op} at {'.'.join(map(str, path))}"
        out["generated"] += 1
        row = out["by_op"][op]
        row[0] += 1
        try:
            refused = bool(check(root))
        except Exception as e:
            if len(out["crashed"]) < max_listed:
                out["crashed"].append(f"{where}: the validator raised {type(e).__name__}: {e}"[:200])
            return
        if refused:
            out["red"] += 1
            row[1] += 1
            return
        try:
            inverse(root)
        except (KeyboardInterrupt, SystemExit):
            raise
        except BaseException as e:  # (polars reports some refusals as a panic, a BaseException)
            kind, col = ("renormalized", 4) if type(e).__name__ == "Renormalized" else ("impossible", 3)
            out[kind] += 1
            row[col] += 1
            if len(out[kind + "_cases"]) < max_listed:
                out[kind + "_cases"].append(f"{where}: accepted, and the inverse raised {type(e).__name__}: {e}"[:260])
            return
        out["valid"] += 1
        row[2] += 1

    def visit(parent, key, v, path):
        if parent is not None and _is_node(v):
            for new in SCALAR_NODES:
                if new["k"] != v["k"]:
                    parent[key] = dict(new)
                    judge("node to py.none" if new["k"] == "py.none" else "node type change", path)
            parent[key] = v
        if parent is not None and type(v) is str and key != "k":
            m = S._LP.match(v)
            if m is not None and int(m.group(1)) > 0 and len(v) > m.end():
                parent[key] = "0:"
                judge("empty name", path)
                parent[key] = v
        if parent is not None and type(v) is int and type(v) is not bool and not out_of_reach(parent, key):
            for b in _bounds(v):
                parent[key] = b
                judge("integer bound", path)
            parent[key] = v
        if _is_node(v):
            for f, i, apply, restore in _counted_deletions(v):
                saved = apply()
                judge("member deletion", path + (f, i))
                restore(saved)
        for k, c in _children(v):
            visit(v, k, c, path + (k,))

    visit(None, None, root, ())
    return out


def run_semantic(records, inverse, max_listed: int = 60) -> dict:
    """`records`: iterable of (label, object, check). One semantic sweep per RECORD (not per shape: whether a
    library accepts a description depends on the values in it, a unit, a class, a size, so two records of one
    shape are two cases; a byte-identical record is swept once). Returns the totals, `by_op` ([generated, red,
    valid, impossible, renormalized] per operator), and `cases`: one row per swept record."""
    out = {"records": 0, "shapes": 0, "generated": 0, "red": 0, "valid": 0, "impossible": 0, "renormalized": 0,
           "by_op": {op: [0, 0, 0, 0, 0] for op in SEMANTIC_OPS}, "impossible_cases": [], "renormalized_cases": [],
           "crashed": [], "invalid": [], "cases": []}
    seen: set = set()
    for label, obj, check in records:
        out["records"] += 1
        text = S.dump(obj)
        key = hashlib.sha256(text.encode()).hexdigest()
        if key in seen:
            continue
        seen.add(key)
        # A PRIVATE copy, as a reader of the artifact has it: a record fresh from the writer shares sub-nodes with
        # the writer's dtype cache and between its own positions, and a mutation in place would change the cache
        # the inverse's re-observation reads (the mutant would then "round-trip" to itself).
        obj = json.loads(text)
        if check(obj):
            out["invalid"].append(f"{label}: {check(obj)[:2]}")
            continue
        try:
            inverse(obj)
        except Exception as e:
            out["invalid"].append(f"{label}: the unmutated record has no inverse: {type(e).__name__}: {e}"[:200])
            continue
        out["shapes"] += 1
        r = semantic(obj, check, inverse)
        for k in ("generated", "red", "valid", "impossible", "renormalized"):
            out[k] += r[k]
        for op, row in r["by_op"].items():
            for i in range(5):
                out["by_op"][op][i] += row[i]
        out["cases"].append({"label": label, "shape": key, "generated": r["generated"], "red": r["red"],
                             "valid": r["valid"], "impossible": r["impossible"], "renormalized": r["renormalized"],
                             "by_op": r["by_op"]})
        for kind in ("impossible_cases", "renormalized_cases"):
            if len(out[kind]) < max_listed:
                out[kind] += [f"{label}: {x}" for x in r[kind]]
        if len(out["crashed"]) < 40:
            out["crashed"] += [f"{label}: {x}" for x in r["crashed"]]
    return out


def transplants(root, check, per_leaf: int = 3) -> dict:
    """A robustness pass, not a RED sweep: every string / integer leaf is replaced, in turn, by up to `per_leaf`
    OTHER leaves of the same JSON type taken from the same record (a well-formed value in the wrong place: a list
    size, a count, a node number, a format string, a hex leaf of another width). Such a record may be a valid
    different observation, so nothing requires it RED; the requirement is that the validator DECIDES every one
    and never raises. Returns {transplants, refused, accepted, crashed}; this is what drives the cross-field
    checks (a size against its child, a reference against its graph, a format against its children)."""
    pool: dict = {str: [], int: []}

    def collect(v):
        if type(v) in (str, int):
            if v not in pool[type(v)]:
                pool[type(v)].append(v)
        for _, c in _children(v):
            collect(c)
    collect(root)
    out = {"transplants": 0, "refused": 0, "accepted": 0, "crashed": []}

    def visit(v, path):
        for k, c in _children(v):
            if type(c) in (str, int) and k != "k":
                others = [x for x in pool[type(c)] if x != c]
                step = max(1, len(others) // per_leaf)
                for new in others[::step][:per_leaf]:
                    v[k] = new
                    out["transplants"] += 1
                    try:
                        out["refused" if check(root) else "accepted"] += 1
                    except Exception as e:
                        if len(out["crashed"]) < 20:
                            out["crashed"].append(f"{'.'.join(map(str, path + (k,)))} <- {new!r:.30}: "
                                                  f"{type(e).__name__}: {e}"[:200])
                v[k] = c
            else:
                visit(c, path + (k,))
    visit(root, ())
    return out


def shape(o):
    """The record with every leaf replaced by its JSON type: two records of one shape get the same mutations."""
    t = type(o)
    if t is dict:
        return {k: (o[k] if k == "k" else shape(o[k])) for k in o}
    if t is list:
        return [shape(x) for x in o]
    return _jtype(o)


def shape_key(o) -> str:
    return hashlib.sha256(S.dump(shape(o)).encode()).hexdigest()


def run(records) -> dict:
    """`records`: iterable of (label, object, check). One sweep per distinct (shape, kind of check) of record.
    Returns {records, shapes, mutations, red, by_op, survivors, crashed, invalid, transplants..., cases (one row
    per swept shape)}; a record its
    own validator refuses BEFORE any mutation is reported (`invalid`), and so is a mutant or a transplant the
    validator raises on (`crashed`)."""
    out = {"records": 0, "shapes": 0, "mutations": 0, "red": 0, "by_op": {}, "survivors": [], "invalid": [],
           "crashed": [], "transplants": 0, "transplants_refused": 0, "transplants_accepted": 0, "cases": []}
    seen: set = set()
    for label, obj, check in records:
        out["records"] += 1
        key = shape_key(obj)
        if key in seen:
            continue
        seen.add(key)
        if check(obj):
            out["invalid"].append(f"{label}: {check(obj)[:2]}")
            continue
        out["shapes"] += 1
        r = sweep(obj, check)
        out["mutations"] += r["mutations"]
        out["red"] += r["red"]
        for op, (n, red) in r["by_op"].items():
            row = out["by_op"].setdefault(op, [0, 0])
            row[0] += n
            row[1] += red
        if len(out["survivors"]) < 40:
            out["survivors"] += [f"{label}: {s}" for s in r["survivors"]]
        t = transplants(obj, check)
        out["cases"].append({"label": label, "shape": key, "mutations": r["mutations"], "red": r["red"],
                             "by_op": r["by_op"], "survivors": len(r["survivors"]), "crashed": len(r["crashed"]),
                             "transplants": t["transplants"], "transplants_refused": t["refused"],
                             "transplants_accepted": t["accepted"], "transplants_crashed": len(t["crashed"])})
        out["transplants"] += t["transplants"]
        out["transplants_refused"] += t["refused"]
        out["transplants_accepted"] += t["accepted"]
        if len(out["crashed"]) < 40:
            out["crashed"] += [f"{label}: {s}" for s in r["crashed"] + t["crashed"]]
    return out
