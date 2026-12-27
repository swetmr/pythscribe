# create-pyths-app

Scaffold a new PythScribe project in seconds.

## Usage

```bash
npm create pyths-app@latest my-app
cd my-app
npm install
npm run dev
```

Or with `npx`:

```bash
npx create-pyths-app my-app
```

## What you get

- A Next.js (App Router) project pre-wired with `next-plugin-pyths`.
- A server page (`app/page.ps`) and root layout (`app/layout.ps`, with its `metadata`), compiled by the plugin.
- A client island (`components/counter.ps`, `"use client"`): `npm run dev` / `npm run build` first run
  `scripts/precompile-client.mjs` (the `predev` / `prebuild` scripts), which compiles every `"use client"` `.ps`
  under `components/` to a sibling `.client.js` that the page imports. It uses the same compiler the plugin uses
  (`PYTHS_BIN` when set, so `pyths dev` / `pyths build` use the pip-installed compiler for both).
- Standard scripts: `dev`, `build`, `start`.

## Project structure

```
my-app/
├── app/
│   ├── layout.ps         # root layout + metadata (server)
│   └── page.ps           # the home page (server); imports the counter island
├── components/
│   ├── counter.ps        # "use client" island, precompiled to counter.client.js
│   └── header.ps         # a shared server component
├── scripts/
│   └── precompile-client.mjs
├── public/
├── next.config.mjs
└── package.json
```

## Next steps after scaffolding

- Read [getting-started-with-vite.md](https://github.com/your-org/pythscribe/blob/main/docs/getting-started-with-vite.md) to understand the plugin layer.
- Check `examples/` in the main repo for full app fixtures (dashboard, CRM).
- Run `pyths check **/*.ps` before committing — catches type errors at compile time.

## License

MIT.
