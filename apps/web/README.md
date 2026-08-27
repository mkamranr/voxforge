# `@voxforge/web`

The React UI. Runs inside the Tauri WebView in production and in a browser
against the Vite dev server during development.

## Run

```sh
uv run voxforge-api      # terminal 1 -- backend on 127.0.0.1:8756
pnpm dev                 # terminal 2 -- UI on http://localhost:5173
```

Vite proxies `/healthz` to the backend, so the browser makes a same-origin
request. That matches the packaged app, where the UI is served from the Tauri
bundle and there is no cross-origin request at all.

## Checks

```sh
pnpm typecheck   # tsc --noEmit, strict
pnpm lint        # eslint, type-aware rules
pnpm test        # vitest
```

## Conventions

- **TypeScript strict from commit one.** Spec §4 is explicit that starting in JS
  and migrating was a costly detour in the reference product.
- **No inline styles in feature components** (spec §4). Enforced by a
  `no-restricted-syntax` rule in `eslint.config.js`.
- **Accessibility is not a later pass** (gap G9). Every control needs an
  accessible name, state must not be conveyed by colour alone, and
  `prefers-reduced-motion` is honoured in `src/index.css`. axe runs in CI from
  M1, when there are routes worth auditing.

## Milestone state

M0 is one status route proving the stack is wired end to end. The design system
— tokens plus ~15 primitives — is M1 and lands before any feature UI.
