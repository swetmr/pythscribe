"""The Spark and Flink releases the `pythscribe.data.spark` and `pythscribe.data.flink` adapters are tested on.

This is the one list: the documentation (docs/spark.md, docs/flink.md) and the demos' requirement files
(examples/dataframe-engine/envs/spark.txt, flink.txt) name these versions, and a test checks that every Spark or Flink
version they name is one of them. An adapter on another version runs as on a tested one; its `host_record()` says
"version not in the tested list".
"""
from __future__ import annotations

TESTED = {"pyspark": ("4.0.5", "4.3.0"), "apache-flink": ("2.3.1", "2.4.0")}
NOT_TESTED = "version not in the tested list"


def record(dist: str, version: str | None) -> dict:
    """What an adapter ran on: the host distribution, its installed version, and whether that version is tested."""
    tested = TESTED[dist]
    ok = version in tested
    return {"host": dist, "version": version, "tested": ok, "tested_versions": list(tested),
            "note": None if ok else NOT_TESTED}
