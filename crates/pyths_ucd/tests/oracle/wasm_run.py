"""V-U2's wasm leg, the WASMTIME host (plan MU2 2.3). The node host `wasm_run.mjs` is the same program.

    py -3.14 wasm_run.py <ucd.wasm> <driver.wasm> <op>:<domain> ...   (the corpus record on stdin when a domain is 2)

Instantiates the committed blob and the in-module driver on ONE imported memory (the driver imports the blob's
exports, so every value is a wasm-to-wasm call into the blob) and writes an expectation-format stream (`PYUCDX1\\n`,
the stdin `C` record if any, one `O` record per op from the driver, `E`) to stdout.
"""
import struct
import sys

import wasmtime

PAGES = 2048  # 128 MiB: the blob [0, SPLICE_END), the driver at 8 MiB, then the work areas
NAME, IN, TMP, OUT, CAP = 0x00F0_0000, 0x0100_0000, 0x0200_0000, 0x0300_0000, 0x0500_0000


def main() -> int:
    blob_path, driver_path, *specs = sys.argv[1:]
    engine = wasmtime.Engine()
    store = wasmtime.Store(engine)
    memory = wasmtime.Memory(store, wasmtime.MemoryType(wasmtime.Limits(PAGES, None)))
    linker = wasmtime.Linker(engine)
    linker.define(store, "env", "memory", memory)
    blob = linker.instantiate(store, wasmtime.Module.from_file(engine, blob_path))
    linker.define_instance(store, "ucd", blob)
    drv = linker.instantiate(store, wasmtime.Module.from_file(engine, driver_path))
    x = drv.exports(store)
    parts = [b"PYUCDX1\n"]
    if any(s.endswith(":2") for s in specs):
        stdin = sys.stdin.buffer.read()
        if stdin[:9] != b"PYUCDX1\nC":
            raise SystemExit("stdin: no corpus record")
        memory.write(store, stdin[9:], IN)
        parts.append(stdin[8:])
    for spec in specs:
        name, _, domain = spec.rpartition(":")
        nb = name.encode()
        memory.write(store, nb, NAME)
        n = x["run"](store, NAME, len(nb), int(domain), IN, TMP, OUT, CAP)
        if n < 0:
            msg = memory.read(store, x["err_ptr"](store), x["err_ptr"](store) + x["err_len"](store))
            sys.stderr.write(f"wasm_run.py: driver error: {bytes(msg).decode('latin1')}\n")
            return 3
        parts.append(bytes(memory.read(store, OUT, OUT + n)))
    parts.append(b"E" + struct.pack("<I", len(specs)))
    sys.stdout.buffer.write(b"".join(parts))
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
