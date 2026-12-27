"""A stdlib interpreter of exactly the JSON Schema (draft 2020-12) keywords the v1
evidence schema and the producer-registry schema use.

It REFUSES to load a schema that uses any other keyword, so a future keyword fails
closed instead of being silently ignored (req 8.1). Semantics follow the draft
2020-12 specification as ``jsonschema.Draft202012Validator`` with a
``FormatChecker`` implements them (validation P6 is the parity differential):

* ``integer`` is any number with a zero fractional part (``104.0`` is an integer
  here, exactly as in jsonschema); the "no floats anywhere" rule of the record is
  a ``core`` check, not a schema keyword.
* booleans are never numbers, and ``const``/``enum``/``uniqueItems`` use JSON
  equality (``true != 1``, ``1 == 1.0``).
* ``pattern`` is an unanchored ``re.search`` (so every schema pattern is anchored).
* ``format: date`` is enforced, not an annotation: ``[0-9]{4}-[0-9]{2}-[0-9]{2}``
  (full match) and ``datetime.date.fromisoformat`` must both accept it.
"""
from __future__ import annotations

import datetime
import re

#: Validation keywords this interpreter implements.
KEYWORDS = frozenset({
    "type", "enum", "const", "required", "properties", "additionalProperties",
    "propertyNames", "pattern", "minimum", "maximum", "minLength", "maxLength",
    "items", "uniqueItems", "if", "then", "else", "allOf", "$ref", "$defs", "format",
})
#: Pure annotations: allowed, never evaluated.
ANNOTATIONS = frozenset({"$schema", "$id", "title", "description", "$comment"})
#: The only ``format`` value supported.
FORMATS = frozenset({"date"})

_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_TYPES = ("null", "boolean", "object", "array", "number", "integer", "string")


class SchemaError(ValueError):
    """The schema uses a keyword (or a form of one) this interpreter does not implement."""


def _json_type_ok(value, t):
    if t == "null":
        return value is None
    if t == "boolean":
        return isinstance(value, bool)
    if t == "object":
        return isinstance(value, dict)
    if t == "array":
        return isinstance(value, list)
    if t == "string":
        return isinstance(value, str)
    if isinstance(value, bool):
        return False
    if t == "number":
        return isinstance(value, (int, float))
    if t == "integer":
        if isinstance(value, int):
            return True
        return isinstance(value, float) and value.is_integer()
    return False


def json_equal(a, b):
    """JSON equality: booleans are not numbers; 1 == 1.0; deep for arrays/objects."""
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(json_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(json_equal(a[k], b[k]) for k in a)
    if type(a) is not type(b):
        return False
    return a == b


def date_ok(s):
    """The strict ``format: date`` rule (full match of the ASCII shape AND fromisoformat)."""
    if not isinstance(s, str) or not _DATE_RE.fullmatch(s):
        return False
    try:
        datetime.date.fromisoformat(s)
    except ValueError:
        return False
    return True


def _check_schema(node, path="#"):
    """Refuse any keyword outside KEYWORDS | ANNOTATIONS (recursively)."""
    if isinstance(node, bool):
        return
    if not isinstance(node, dict):
        raise SchemaError(f"{path}: a schema must be an object or a boolean")
    for k, v in node.items():
        if k in ANNOTATIONS:
            continue
        if k not in KEYWORDS:
            raise SchemaError(f"{path}: unsupported keyword {k!r} (schema_subset refuses it; fail closed)")
        if k in ("properties", "$defs"):
            if not isinstance(v, dict):
                raise SchemaError(f"{path}/{k}: must be an object")
            for name, sub in v.items():
                _check_schema(sub, f"{path}/{k}/{name}")
        elif k in ("additionalProperties", "propertyNames", "items", "if", "then", "else"):
            _check_schema(v, f"{path}/{k}")
        elif k == "allOf":
            if not isinstance(v, list) or not v:
                raise SchemaError(f"{path}/allOf: must be a non-empty array")
            for i, sub in enumerate(v):
                _check_schema(sub, f"{path}/allOf/{i}")
        elif k == "type":
            ts = v if isinstance(v, list) else [v]
            if not ts or any(t not in _TYPES for t in ts):
                raise SchemaError(f"{path}/type: unsupported type {v!r}")
        elif k == "format":
            if v not in FORMATS:
                raise SchemaError(f"{path}/format: unsupported format {v!r}")
        elif k == "$ref":
            if not isinstance(v, str) or not v.startswith("#/$defs/"):
                raise SchemaError(f"{path}/$ref: only local '#/$defs/<name>' references are supported")
        elif k == "pattern":
            re.compile(v)
        elif k == "required":
            if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                raise SchemaError(f"{path}/required: must be an array of strings")
        elif k == "enum":
            if not isinstance(v, list):
                raise SchemaError(f"{path}/enum: must be an array")


class Schema:
    """A loaded, keyword-checked schema. ``errors(instance)`` returns a list of messages."""

    def __init__(self, doc):
        _check_schema(doc)
        self.doc = doc
        self.defs = doc.get("$defs", {}) if isinstance(doc, dict) else {}
        for name in self._refs(doc):
            if name not in self.defs:
                raise SchemaError(f"$ref to undefined '#/$defs/{name}'")

    def _refs(self, node):
        out = []
        if isinstance(node, dict):
            for k, v in node.items():
                if k == "$ref":
                    out.append(v[len("#/$defs/"):])
                else:
                    out.extend(self._refs(v))
        elif isinstance(node, list):
            for v in node:
                out.extend(self._refs(v))
        return out

    def is_valid(self, instance):
        return not self.errors(instance, first_only=True)

    def errors(self, instance, first_only=False):
        out = []
        self._validate(self.doc, instance, "$", out, first_only)
        return out

    def _validate(self, s, x, where, out, first_only):
        if first_only and out:
            return
        if s is True:
            return
        if s is False:
            out.append(f"{where}: not allowed here")
            return
        if "$ref" in s:
            self._validate(self.defs[s["$ref"][len("#/$defs/"):]], x, where, out, first_only)
        if "type" in s:
            ts = s["type"] if isinstance(s["type"], list) else [s["type"]]
            if not any(_json_type_ok(x, t) for t in ts):
                out.append(f"{where}: expected type {'/'.join(ts)}, got {type(x).__name__}")
                return
        if "const" in s and not json_equal(x, s["const"]):
            out.append(f"{where}: must equal {s['const']!r}")
        if "enum" in s and not any(json_equal(x, e) for e in s["enum"]):
            out.append(f"{where}: {x!r} is not one of {s['enum']!r}")
        if isinstance(x, str):
            if "pattern" in s and not re.search(s["pattern"], x):
                out.append(f"{where}: {x!r} does not match {s['pattern']!r}")
            if "minLength" in s and len(x) < s["minLength"]:
                out.append(f"{where}: shorter than {s['minLength']}")
            if "maxLength" in s and len(x) > s["maxLength"]:
                out.append(f"{where}: longer than {s['maxLength']}")
            if s.get("format") == "date" and not date_ok(x):
                out.append(f"{where}: {x!r} is not a valid full-date")
        if isinstance(x, (int, float)) and not isinstance(x, bool):
            if "minimum" in s and x < s["minimum"]:
                out.append(f"{where}: {x!r} < minimum {s['minimum']!r}")
            if "maximum" in s and x > s["maximum"]:
                out.append(f"{where}: {x!r} > maximum {s['maximum']!r}")
        if isinstance(x, dict):
            for r in s.get("required", ()):
                if r not in x:
                    out.append(f"{where}: missing required field {r!r}")
            props = s.get("properties", {})
            for k, v in x.items():
                if "propertyNames" in s:
                    self._validate(s["propertyNames"], k, f"{where}[key {k!r}]", out, first_only)
                if k in props:
                    self._validate(props[k], v, f"{where}.{k}", out, first_only)
                elif "additionalProperties" in s:
                    self._validate(s["additionalProperties"], v, f"{where}.{k}", out, first_only)
        if isinstance(x, list):
            if "items" in s:
                for i, v in enumerate(x):
                    self._validate(s["items"], v, f"{where}[{i}]", out, first_only)
            if s.get("uniqueItems"):
                for i in range(len(x)):
                    for j in range(i + 1, len(x)):
                        if json_equal(x[i], x[j]):
                            out.append(f"{where}: duplicate items at {i} and {j}")
        for i, sub in enumerate(s.get("allOf", ())):
            self._validate(sub, x, where, out, first_only)
        if "if" in s:
            probe = []
            self._validate(s["if"], x, where, probe, True)
            branch = s.get("then") if not probe else s.get("else")
            if branch is not None:
                self._validate(branch, x, where, out, first_only)


def load(doc):
    """Load a schema document (already parsed JSON). Raises SchemaError on any unsupported keyword."""
    return Schema(doc)
