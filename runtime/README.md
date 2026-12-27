# pyths-runtime

The runtime library for [PythScribe](https://github.com/swetmr/pythscribe) — small JavaScript shims that back the Python builtins, standard library, and web APIs that PythScribe-compiled code calls.

Required when your `.ps` or `.psc` source uses:

- **Builtins** that lower to runtime helpers (`len`, `range`, `enumerate`, `zip`, `sum`, `all`, `any`, etc.)
- **Standard-library modules** (`math`, `json`, `itertools`, `functools`, `collections`, `random`, `datetime`, `re`)
- **Web modules** (`pyths.dom`, `pyths.web.fetch`, `pyths.web.storage`, `pyths.web.router`)
- **React helpers** (`pyths.react.createElement`, hook re-exports)

## Install

```bash
npm install pyths-runtime
```

## Bundle size

~1 KB gzipped for typical apps that link no correctly rounded routine, after tree-shaking. The runtime is structured as one module per Python module (`pyths-runtime/stdlib/math` vs `/stdlib/json` etc.) so unused stdlib doesn't ship.

**Exact math is loaded only by programs that use it.** `**`, `pow()`, `math.pow` and the eleven `math` transcendentals (`exp log log2 log10 sin cos tan asin acos atan atan2`) are correctly rounded: a compiled module that can reach one imports its routine module `pyths-runtime/crm/<f>` (the CORE-MATH routine as an embedded WebAssembly module, compiled on the first call by `crm/_load.js`) as its first import. A program that uses none of them loads none of these files on any delivery path (bundled or unbundled). Per routine, as shipped (base64 JS): `pow` 120 KB raw / 47 KB gzip, `exp` 14 KB raw / 8 KB gzip, all twelve 499 KB raw / 241 KB gzip (each module carries its own tables), plus the loader `crm/_load.js` (5 KB raw / 2 KB gzip) once; the installed package grows by these files once. A correctly rounded call costs 2.7–51× a host `Math.*` call depending on the host and the routine (see TRUST.md); on a host that cannot compile WebAssembly (`node --jitless`, a CSP without `'wasm-unsafe-eval'` / `'unsafe-eval'`, Workers/Edge) the first such call raises `PythscribeRefused("crm-unavailable: ...")` instead of returning a host value.

## How PythScribe references it

The compiler emits `import { ... } from "pyths-runtime/stdlib/<module>"` for stdlib uses and `import { ... } from "pyths-runtime/<web>/<api>"` for web-platform wrappers. As long as `pyths-runtime` is installed in your project, the imports resolve through the bundler the same way any npm dep would.

See [the main PythScribe repo](https://github.com/swetmr/pythscribe) for the compiler, plugins, and getting-started guides.

## License

MIT.
