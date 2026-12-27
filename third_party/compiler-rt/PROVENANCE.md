# compiler-rt builtins — provenance (#534, requirements §4.7)

The `__int128` helpers the CORE-MATH routines need on wasm32 (H2). Exactly the builtins the blob
link reports undefined, compiled from source with the blob recipe plus `-fno-builtin` (no prebuilt
`libclang_rt.builtins` is linked: wasi-sdk's archive is built for the `generic` CPU and would leak
non-MVP opcodes).

| item | value |
|---|---|
| upstream | https://github.com/llvm/llvm-project, `compiler-rt/lib/builtins` |
| commit | `895aa2c896ada719451be2e3673c83da8ddf1141` (the same llvm-project commit as the pinned clang) |
| licence | Apache-2.0 WITH LLVM-exception (`LICENSE.TXT`). The LLVM exception waives §4(a)/(b)/(d) for object-form embedding, so neither the blob, the `pyths` binary nor an emitted module owes a compiler-rt notice; the vendored SOURCE carries the licence text here, and `pyths licenses` lists it for transparency |
| symbols | `__multi3`, `__ashlti3`, `__lshrti3` (every other C0 candidate is unreferenced after `--gc-sections` and is not vendored) |

| file | sha256 |
|---|---|
| `LICENSE.TXT` | `1a8f1058753f1ba890de984e48f0242a3a5c29a6a8f2ed9fd813f36985387e8d` |
| `lib/builtins/multi3.c` | `b2e133764668e78119f7c76facbb11f0b4b7c0c6b279fb0b97a589da11d1d060` |
| `lib/builtins/ashlti3.c` | `39afba4710d9b24c9c27cccdc8e18a18db10ce3616dc60cdcfa494f0a49a3a60` |
| `lib/builtins/lshrti3.c` | `89da91e31e33c3c62128c32ed1c740856a413c17ac1e7cd75702da37d1cf9fa4` |
| `lib/builtins/int_lib.h` | `a5735bf1bfacecd6cf5785ed19ae62a981ff2f0923c38caa99f4af47f2be57b5` |
| `lib/builtins/int_types.h` | `198552b25faf8a75b077ea145591cd7f6762b7f2712321b18f5e38fee8cc2a1e` |
| `lib/builtins/int_util.h` | `63d06198ab720a75c20bfd84be895c2746581b129168bae6201e7384bbb0473b` |
| `lib/builtins/int_endianness.h` | `ec5175561075845b7b16a92ad5ecdfd42a284de2736dd07e4ca7011b75c37709` |
