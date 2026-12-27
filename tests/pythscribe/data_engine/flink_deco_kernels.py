"""Kernels written with the PyFlink entry's PUBLIC decorator syntax (`@flink.udf(...)`), for the local Flink job
(`flink_job.py transport`). Importing this module needs PyFlink."""
from __future__ import annotations

from pyflink.table import DataTypes

from pythscribe.data import flink


@flink.udf(result_type=DataTypes.DOUBLE(), func_type="pandas", fallback="raise")
def payoff_v(x: float) -> float:
    return (x - 1.0) * (x - 1.0) * 0.5 - 0.25 * x


@flink.udf(result_type=DataTypes.DOUBLE(), fallback="raise")
def payoff_s(x: float) -> float:
    return (x - 1.0) * (x - 1.0) * 0.5 - 0.25 * x


@flink.udf(result_type=DataTypes.BIGINT(), func_type="pandas", fallback="raise")
def bump_v(x: int) -> int:
    return x * 3 - 1


@flink.udf(result_type=DataTypes.BIGINT(), fallback="raise")
def bump_s(x: int) -> int:
    return x * 3 - 1


def payoff_plain(x: float) -> float:
    return (x - 1.0) * (x - 1.0) * 0.5 - 0.25 * x


def bump_plain(x: int) -> int:
    return x * 3 - 1


# (decorated UDF, plain function, column) for the job
CELLS = [("payoff_v", payoff_v, payoff_plain, "f64", "pandas", "DOUBLE"),
         ("payoff_s", payoff_s, payoff_plain, "f64", "general", "DOUBLE"),
         ("bump_v", bump_v, bump_plain, "i32", "pandas", "BIGINT"),
         ("bump_s", bump_s, bump_plain, "i32", "general", "BIGINT")]
