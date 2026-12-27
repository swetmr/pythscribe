"""`data.load_trips(source="tlc")` reads cached, checksum-verified monthly files, and refuses anything else.

The TLC source is not reached here: a month file in the TLC's own column spelling (`Airport_fee`, int32 ids) is
written to a temporary cache and pinned in a temporary manifest, so the loader's whole `tlc` path runs (fetch from the
cache, sha256 and row-count checks, normalisation to SCHEMA, the fixed order, `trip_id`). Paired controls: one byte
of the cached file changed, and a manifest entry left unpinned, must each raise `TripsUnavailable`.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

pa = pytest.importorskip("pyarrow")
pq = pytest.importorskip("pyarrow.parquet")

EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "dataframe-engine"


@pytest.fixture
def data_mod(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("demo_data_tlc", EXAMPLE / "data.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    syn = mod.load_trips(2500, source="synthetic", columns=list(mod.SCHEMA))
    files = []
    for k, month in enumerate(["2023-01", "2023-02"]):
        part = syn.iloc[k * 1500:(k + 1) * 1500].drop(columns=[mod.TRIP_ID]).rename(columns={"airport_fee": "Airport_fee"})
        t = pa.Table.from_pandas(part, preserve_index=False)
        t = t.set_column(t.schema.get_field_index("VendorID"), "VendorID", t["VendorID"].cast(pa.int32()))
        path = tmp_path / "cache" / f"yellow_tripdata_{month}.parquet"
        path.parent.mkdir(exist_ok=True)
        pq.write_table(t, path)
        files.append({"month": month, "url": "https://example.invalid/" + path.name,
                      "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "rows": t.num_rows})
    man = tmp_path / "manifest.json"
    man.write_text(json.dumps({"files": files}), encoding="utf-8")
    monkeypatch.setattr(mod, "MANIFEST", man)
    return mod, syn, tmp_path / "cache"


def test_tlc_path_reads_the_verified_cache_in_order(data_mod):
    mod, syn, cache = data_mod
    df = mod.load_trips(2000, source="tlc", cache_dir=cache, columns=["fare_amount", "airport_fee", "VendorID"])
    assert list(df.columns) == ["trip_id", "fare_amount", "airport_fee", "VendorID"]
    assert df["trip_id"].tolist() == list(range(2000))
    assert df["fare_amount"].tolist() == syn["fare_amount"].head(2000).tolist()  # month 1, then month 2
    assert str(df["VendorID"].dtype) == "int64"  # normalised from the file's int32
    assert df.attrs["trips_source"] == "NYC TLC Yellow Taxi trip records (2023-01 to 2023-02)"
    assert mod.tlc_pinned(2000) == (True, "")


def test_control_a_changed_byte_is_refused(data_mod):
    mod, _, cache = data_mod
    p = cache / "yellow_tripdata_2023-02.parquet"
    b = bytearray(p.read_bytes())
    b[len(b) // 2] ^= 1
    p.write_bytes(bytes(b))
    with pytest.raises(mod.TripsUnavailable, match="sha256"):
        mod.load_trips(2000, source="tlc", cache_dir=cache, columns=["fare_amount"])


def test_control_an_unpinned_month_is_refused(data_mod):
    mod, _, cache = data_mod
    man = json.loads(mod.MANIFEST.read_text(encoding="utf-8"))
    man["files"][1]["sha256"] = None
    mod.MANIFEST.write_text(json.dumps(man), encoding="utf-8")
    assert mod.tlc_pinned(2000)[0] is False
    with pytest.raises(mod.TripsUnavailable, match="no sha256"):
        mod.load_trips(2000, source="tlc", cache_dir=cache, columns=["fare_amount"])
