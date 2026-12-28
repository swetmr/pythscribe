# Timing records: the published 0.2.10 package on one cloud VM

These are the timing records of [`data_engine.ipynb`](../../data_engine.ipynb), run with `pythscribe` 0.2.10 installed
from PyPI (`pip install pythscribe==0.2.10` plus [`envs/data_engine.txt`](../../envs/data_engine.txt)).

- **Machine:** a Google Compute Engine c3-highmem-8 VM (8 vCPUs, Intel Xeon Platinum 8481C, 62 GB RAM, Ubuntu 24.04),
  otherwise idle, one run at a time.
- **Date:** 2026-12-28.
- **Data:** the seeded synthetic stand-in for the NYC taxi trips (`DEMO_TRIPS_SOURCE=synthetic`).
- **Checks:** both runs passed all 227 checks of the notebook, including `engine=wasm` equal to `engine="python"` on
  every row.

| file | Python | rows | runs per cell |
|---|---|---|---|
| `data_engine_timing_py312.jsonl` | 3.12.3 | 10 million, pandas and polars | 5 |
| `data_engine_timing_100m_py312.jsonl` | 3.12.3 | 100 million, polars | 3 |
| `data_engine_timing_py314.jsonl` | 3.14.10 | 10 million, pandas and polars | 5 |
| `data_engine_timing_100m_py314.jsonl` | 3.14.10 | 100 million, polars | 3 |

Both environments had pandas 3.0.6, polars 2.2.0, pyarrow 27.0.0 and NumPy 2.5.5.

## Medians at 10 million rows (seconds)

| function | Python | pandas, plain Python | pandas, `engine=wasm` | polars, plain Python | polars, `engine=wasm` |
|---|---|---|---|---|---|
| `tip_pct` | 3.12 | 40.70 | 0.270 | 3.18 | 0.355 |
| `tip_pct` | 3.14 | 37.22 | 0.282 | 3.53 | 0.365 |
| `trip_minutes` | 3.12 | 57.10 | 0.305 | 3.79 | 0.408 |
| `trip_minutes` | 3.14 | 52.87 | 0.320 | 3.97 | 0.422 |
| `fare_months` | 3.12 | 17.10 | 1.348 | 16.81 | 1.404 |
| `fare_months` | 3.14 | 16.83 | 1.330 | 16.37 | 1.378 |
| `clean_phone_s` | 3.12 | 18.80 | 9.14 | 17.64 | 9.45 |
| `clean_phone_s` | 3.14 | 16.52 | 8.97 | 15.95 | 9.39 |

The two Python versions differ by up to 12% in a cell. The largest differences are in plain Python's time.

One cell of the 100-million-row records is not explained: plain Python's `fare_months` on polars took 294 s on
Python 3.12 and 161 s on Python 3.14, while `engine=wasm` took 14 s on both.

## Reproduce

```bash
# from examples/dataframe-engine
pip install pythscribe==0.2.10 -r envs/data_engine.txt
python -m ipykernel install --user --name pythscribe-data-engine
DEMO_TRIPS_SOURCE=synthetic DEMO_RECORDS_DIR=my_records jupyter nbconvert --to notebook --execute \
  --ExecutePreprocessor.timeout=10800 --ExecutePreprocessor.kernel_name=pythscribe-data-engine data_engine.ipynb
```

The run took 68 minutes (Python 3.14) and 84 minutes (Python 3.12) on this machine. The committed
`data_engine.ipynb` and the records in the folder above are an earlier run on a different machine (4 CPUs,
Python 3.14.7, pythscribe 0.2.9).
