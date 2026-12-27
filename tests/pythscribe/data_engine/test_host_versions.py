"""The Spark and Flink versions are named once (`pythscribe.data._hosts.TESTED`) and every document that names one
agrees with it: docs/spark.md, docs/flink.md, the demos' requirement files (examples/dataframe-engine/envs/spark.txt,
flink.txt) and the demos' README.

A version claim is a host name (PySpark / pyspark / Spark, PyFlink / apache-flink / Flink) followed by a release number
with at least a major and a minor part (`4.3`, `4.3.0`, `==2.4.*`, `>=4.0.5`); it must be a tested release or the
`major.minor` prefix of one. A major alone (`PySpark 4`) names the family, not a release. Every tested release must be
named in its adapter's documentation.

Paired controls (each RED): a docs line naming a release the matrix did not run (`PySpark 4.2.1`), a requirement
line pinning one (`apache-flink==2.2.*`), and a tested release dropped from the docs.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from pythscribe.data import _hosts

REPO = Path(__file__).resolve().parents[3]
DOCS = {"pyspark": ["docs/spark.md", "examples/dataframe-engine/envs/spark.txt"],
        "apache-flink": ["docs/flink.md", "examples/dataframe-engine/envs/flink.txt"]}
SHARED = ["examples/dataframe-engine/README.md"]
_NAMES = {"pyspark": r"(?:PySpark|pyspark|Spark)", "apache-flink": r"(?:PyFlink|pyflink|apache-flink|Flink)"}
_REL = r"v?\d+\.\d+(?:\.\d+)?"
# a host name, then a release, then any further releases of the same list ("4.0.5 and 4.3.0", "2.3.1, 2.4.0")
_CLAIM = (r"{name}(?:[ \t]+|[ \t]*(?:==|>=|<=|~=|!=|<|>)[ \t]*)(" + _REL + r"(?:(?:[ \t]*,[ \t]*|[ \t]+(?:and|or)[ \t]+)"
          + _REL + r")*)")


def claims(dist: str, text: str) -> list[tuple[int, str]]:
    """(line, release) for every release of `dist` the text names."""
    pat = re.compile(_CLAIM.format(name=_NAMES[dist]))
    return [(i, v.lstrip("v")) for i, line in enumerate(text.splitlines(), 1) for m in pat.finditer(line)
            for v in re.findall(_REL, m.group(1))]


def untested(dist: str, text: str) -> list[tuple[int, str]]:
    """The claims that are neither a tested release nor the `major.minor` of one."""
    ok = set(_hosts.TESTED[dist]) | {".".join(v.split(".")[:2]) for v in _hosts.TESTED[dist]}
    return [(i, v) for i, v in claims(dist, text) if v not in ok]


def missing(dist: str, text: str) -> list[str]:
    """The tested releases the text does not name in full."""
    named = {v for _, v in claims(dist, text)}
    return [v for v in _hosts.TESTED[dist] if v not in named]


def _text(paths: list[str]) -> str:
    return "\n".join((REPO / p).read_text(encoding="utf-8") for p in paths)


@pytest.mark.parametrize("dist", sorted(DOCS))
def test_docs_name_only_tested_host_versions(dist):
    for p in DOCS[dist] + SHARED:
        bad = untested(dist, (REPO / p).read_text(encoding="utf-8"))
        assert not bad, f"{p} names {dist} releases the matrix did not run: {bad} (tested: {_hosts.TESTED[dist]})"


@pytest.mark.parametrize("dist", sorted(DOCS))
def test_docs_name_every_tested_host_version(dist):
    assert not missing(dist, _text(DOCS[dist][:1])), (DOCS[dist][0], missing(dist, _text(DOCS[dist][:1])))


def test_the_record_says_whether_a_version_is_tested():
    v = _hosts.TESTED["pyspark"][-1]
    assert _hosts.record("pyspark", v) == {"host": "pyspark", "version": v, "tested": True,
                                            "tested_versions": list(_hosts.TESTED["pyspark"]), "note": None}
    r = _hosts.record("apache-flink", "2.2.2")
    assert r["tested"] is False and r["note"] == _hosts.NOT_TESTED == "version not in the tested list"


# ---- paired controls: each mutation of the documents must turn the check RED
def test_control_docs_line_naming_an_untested_release_is_red():
    text = (REPO / "docs/spark.md").read_text(encoding="utf-8") + "\nTested on PySpark 4.2.1 as well.\n"
    assert untested("pyspark", text) == [(text.count("\n"), "4.2.1")]


def test_control_requirement_pinning_an_untested_release_is_red():
    text = (REPO / "examples/dataframe-engine/envs/flink.txt").read_text(encoding="utf-8") + "apache-flink==2.2.*\n"
    assert [v for _, v in untested("apache-flink", text)] == ["2.2"]


def test_control_tested_release_dropped_from_the_docs_is_red():
    v = _hosts.TESTED["apache-flink"][0]
    text = (REPO / "docs/flink.md").read_text(encoding="utf-8").replace(v, "x.y.z")
    assert missing("apache-flink", text) == [v]
