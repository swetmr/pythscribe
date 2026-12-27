"""Check every compiled kernel of the Streamlit NYC demo against its plain-Python twin, on the real data.

    python demos/streamlit_nyc_demo/check_kernels.py

1. The three browser kernels (`fare_whatif`, `sgd_fit`, `dbscan`) are compiled to WebAssembly exactly as the app
   compiles them, then called through pythscribe's FFI shim under Node (the module and the call the browser tab
   makes). Their answers (fares, hourly sums and total, SGD weights and loss, DBSCAN labels and count) are compared
   bit for bit with the same function run by plain Python on Python lists, at several settings.
2. The race functions (`fare_estimate`, `vowel_score`, `zone_key`) run through `engine=wasm(fallback="raise")` and
   plain pandas on the same trips, compared row for row.

Prints one line per check with the measured times; exits 1 if any answer differs.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import nyc_common as common  # noqa: E402
import nyc_kernels as nk  # noqa: E402
import race  # noqa: E402

WHATIF_ROWS, RACE_ROWS = 2_922_625, 100_000
FAILED: list[str] = []


def bits_equal(a, b) -> bool:
    a, b = np.asarray(a), np.asarray(b)
    if a.shape != b.shape or a.dtype.kind != b.dtype.kind:
        return False
    if a.dtype.kind == "f":
        return bool(np.array_equal(a.astype("<f8").view("<i8"), b.astype("<f8").view("<i8")))
    return bool(np.array_equal(a, b))


def report(name: str, same: bool, detail: str, *, times: tuple[float, float] | None = None, digits: int = 0):
    if same and times is not None:
        plain, candidate = times
        detail += f" -> {plain / candidate:.{digits}f}x"
    print(f"[{'SAME' if same else 'DIFFERENT'}] {name}: {detail}")
    if not same:
        FAILED.append(name)


class Shim:
    """Calls a compiled kernel through `pythscribe/ffi/list_buffer.mjs` under Node (`shim_runner.mjs`)."""

    def __init__(self, tmp: Path, wasm_paths: dict[str, str], cols: dict[str, np.ndarray]):
        self.node = shutil.which("node")
        if self.node is None:
            sys.exit("check_kernels: Node.js is required (it runs the browser's FFI shim)")
        self.wasm = wasm_paths
        self.tmp = tmp
        self.files: dict[int, tuple[np.ndarray, str]] = {}   # Hold the array so its id is not reused.
        self.trips = {"file": "trips.gz", "n": WHATIF_ROWS}
        packed = common.pack_trips(cols)
        (tmp / self.trips["file"]).write_bytes(packed)
        print(f"transport: {len(packed) / 2**20:.2f} MiB gzip trip data")

    def arr(self, a: np.ndarray) -> dict:
        key = id(a)
        if key not in self.files:
            p = self.tmp / f"in_{len(self.files)}.bin"
            np.ascontiguousarray(a, dtype="<f8").tofile(p)
            self.files[key] = (a, p.name)
        return {"f64": self.files[key][1]}

    def call(self, name: str, args: list[dict], repeats: int = 3, *, regression=None, hashes=None):
        _fn, types, ret, back = nk.BROWSER_KERNELS[name]
        out_dir = Path(tempfile.mkdtemp(dir=self.tmp))
        spec = {"fn": name, "paramTypes": types, "returnType": ret, "readBack": back, "repeats": repeats,
                "args": args, "outDir": out_dir.name}
        if name in ("fare_whatif", "sgd_fit"):
            spec.update(trips=self.trips, regression=regression, hashes=hashes)
        spec_file = out_dir / "spec.json"
        spec_file.write_text(json.dumps(spec), encoding="utf-8")
        proc = subprocess.run([self.node, str(HERE / "shim_runner.mjs"), str(common.shim_path()), self.wasm[name],
                               str(spec_file)], cwd=self.tmp, capture_output=True, text=True, timeout=600)
        r = json.loads(proc.stdout or "{}") if proc.returncode == 0 else {"ok": False, "error": proc.stderr}
        if not r.get("ok"):
            raise RuntimeError(f"{name}: the shim call failed: {r.get('error')}")
        outs = {}
        for i, o in r["outs"].items():
            dtype = "<i8" if o["type"] == "BigInt64Array" else "<f8"
            outs[int(i)] = np.fromfile(self.tmp / o["file"], dtype=dtype)
        if hashes:
            print(f"transport: {name} inputs bit-identical; Node unzip + decode {r['decodeMs']:.1f} ms")
        return r["value"], outs, r["ms"]


def timed(fn, *args):
    start = time.perf_counter()
    out = fn(*args)
    return out, time.perf_counter() - start


def digest(*arrays):
    h = hashlib.sha256()
    for values in arrays:
        h.update(np.ascontiguousarray(values, dtype="<f8").view("u1"))
    return h.hexdigest()


def check_whatif(shim: Shim, trips, cols, *, corrupt_hourly: bool):
    lists = [cols[k].tolist() for k in common.FARE_INPUTS]
    hashes = [digest(cols[k]) for k in common.FARE_INPUTS]
    published = (3.5, 0.7, 1.0, 2.5, 1.75)
    for rates in (published, (2.8, 0.55, 0.0, 4.0, 5.0), (5.95, 1.45, 4.75, 0.25, 0.0)):
        out, by_hour = [0.0] * WHATIF_ROWS, [0.0] * 24
        total, py_s = timed(nk.fare_whatif, *lists, *rates, out, by_hour)
        value, outs, ms = shim.call("fare_whatif", [{"tripColumn": i} for i in range(len(lists))]
                                    + [{"float": r} for r in rates]
                                    + [{"zeros": "float64", "n": WHATIF_ROWS}, {"zeros": "float64", "n": 24}],
                                    hashes=hashes if rates == published else None)
        if corrupt_hourly and rates == published:
            outs[12][0] += 100_000
        same = bits_equal(outs[11], out) and bits_equal(outs[12], by_hour) and float(value) == total
        report(f"fare_whatif rates={rates}", same,
               f"{WHATIF_ROWS:,} fares + 24 hourly sums + total; plain Python {py_s * 1000:.1f} ms, "
               f"compiled (shim, Node) {ms:.1f} ms", times=(py_s * 1000, ms))
        if rates == published:
            ref = trips.iloc[:WHATIF_ROWS][nk.FARE_COLUMNS].apply(nk.fare_estimate, axis=1).to_numpy()
            report("fare_whatif at the published rates == fare_estimate (plain pandas)", bits_equal(outs[11], ref),
                   f"{WHATIF_ROWS:,} fares")


def check_sgd(shim: Shim, trips):
    reg = common.regression_data(trips, WHATIF_ROWS)
    xl, yl = reg["x_train"].tolist(), reg["y_train"].tolist()
    n, d = reg["n_train"], reg["d"]
    preprocessing = {k: reg[k].tolist() for k in ("mu", "sd")}
    hashes = [digest(reg["x_train"], reg["x_test"]), digest(reg["y_train"], reg["y_test"])]
    for lr, epochs in ((0.0001, 2), (0.001, 3), (0.01, 5), (0.0001, 1)):
        w = [0.0] * (d + 1)
        loss, py_s = timed(nk.sgd_fit, xl, yl, n, d, lr, epochs, w)
        value, outs, ms = shim.call("sgd_fit", [{"tripColumn": 0, "length": n * d},
                                                {"tripColumn": 1, "length": n}, {"int": str(n)},
                                                {"int": str(d)}, {"float": lr}, {"int": str(epochs)},
                                                {"zeros": "float64", "n": d + 1}], repeats=2, regression=preprocessing,
                                   hashes=hashes if (lr, epochs) == (0.0001, 2) else None)
        same = bits_equal(outs[6], w) and float(value) == loss
        report(f"sgd_fit lr={lr} epochs={epochs}", same,
               f"all {d + 1} weights + loss {loss:.6f}; plain Python {py_s:.2f} s, compiled (shim, Node) "
               f"{ms:.1f} ms", times=(py_s * 1000, ms))


def check_dbscan(shim: Shim, trips):
    n = common.CLUSTER_ROWS
    pts = common.cluster_points(trips, n)
    px, py = pts["px"].tolist(), pts["py"].tolist()
    for eps, ms_ in ((0.10, 10), (0.05, 5), (0.25, 30)):
        labels = [0] * n
        k, py_s = timed(nk.dbscan, px, py, eps, ms_, labels, [0] * n, [0] * n)
        value, outs, ms = shim.call("dbscan", [shim.arr(pts["px"]), shim.arr(pts["py"]), {"float": eps},
                                               {"int": str(ms_)}] + [{"zeros": "int64", "n": n}] * 3)
        same = bits_equal(outs[4], np.asarray(labels, dtype=np.int64)) and int(value) == k
        lab = np.asarray(labels)
        report(f"dbscan eps={eps} min_samples={ms_}", same,
               f"{k} clusters, {(lab < 0).sum()} noise, all {n:,} labels; plain Python {py_s:.2f} s, "
               f"compiled (shim, Node) {ms:.1f} ms", times=(py_s * 1000, ms))


def check_race(trips):
    rows, tiny = trips.iloc[:RACE_ROWS], trips.iloc[:race.WARMUP_ROWS]
    for name, spec in race.FUNCTIONS.items():
        arms = spec["arms"]()
        reference, plain_s = timed(arms[0].run, rows)
        for arm in arms[1:]:
            warm = f"warm-up {timed(arm.prepare, tiny)[1]:.3f} s" if arm.prepare else "no warm-up"
            out, s = timed(arm.run, rows)
            report(f"{name}: {arm.label} vs {arms[0].label}", race.same_answers(out, reference),
                   f"{RACE_ROWS:,} rows; {warm}; plain {plain_s:.3f} s, this arm {s:.3f} s",
                   times=(plain_s, s), digits=1)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corrupt-hourly", action="store_true",
                        help="Negative control: corrupt one compiled hourly sum and expect exit 1.")
    args = parser.parse_args()
    start = time.perf_counter()
    trips, info = common.load_trips()
    if len(trips) != WHATIF_ROWS:
        sys.exit(f"Expected {WHATIF_ROWS:,} eligible trips, got {len(trips):,}")
    print(f"data: {info['file_rows']:,} trips in the file, {info['ordinary']:,} ordinary, {info['sampled']:,} "
          f"sampled ({time.perf_counter() - start:.1f} s)")
    with tempfile.TemporaryDirectory(prefix="streamlit-nyc-check-") as temp:
        tmp = Path(temp)
        built = common.build_browser_kernels(tmp)
        print("compiled: " + ", ".join(f"{k} {v['bytes']:,} bytes in {v['seconds']:.2f} s" for k, v in built.items()))
        cols = common.fare_columns(trips, WHATIF_ROWS)
        shim = Shim(tmp, {k: v["path"] for k, v in built.items()}, cols)
        check_whatif(shim, trips, cols, corrupt_hourly=args.corrupt_hourly)
        del cols
        check_sgd(shim, trips)
        check_dbscan(shim, trips)
        check_race(trips)
    print("ALL SAME" if not FAILED else f"{len(FAILED)} DIFFERENT: {FAILED}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
