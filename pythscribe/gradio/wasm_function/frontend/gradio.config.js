// spine M1 (V-F4, r9 SF1): the built `list_buffer-*.js` chunk must be a RENAME-ONLY image of
// frontend/list_buffer.mjs, so the settleCall identity lint compares it modulo identifier renaming
// with NO reference transform. `@gradio/preview` 0.17.0 hard-codes `build.minify: true` and forwards
// only `build.target` from this file, so this plugin (a) turns the bundle-wide minifier OFF through
// its `config` hook (a plugin's returned partial config is merged OVER the caller's) and (b)
// re-applies the SAME toolchain minifier (Rolldown's Oxc `minify`, compress + mangle) to every
// output chunk EXCEPT the list_buffer one, so the base bundle and the lazy flow island keep their
// size budgets (tests/pythscribe/test_gradio_flowgraph_bundle.py) while the shim chunk stays
// minify-free.
import { minify } from "rolldown/experimental";

const listBufferMinifyFree = {
  name: "pythscribe-list-buffer-minify-free",
  config() {
    return { build: { minify: false } };
  },
  async generateBundle(_opts, bundle) {
    for (const [fileName, out] of Object.entries(bundle)) {
      if (out.type !== "chunk" || /^list_buffer-/.test(fileName)) continue;
      const r = await minify(fileName, out.code, { compress: true, mangle: true });
      out.code = r.code;
    }
  },
};

export default {
  plugins: [listBufferMinifyFree],
  svelte: {
    preprocess: [],
  },
  build: {
    target: "modules",
    minify: false,
  },
};
