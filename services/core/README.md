# `voxforge-core`

Transport-independent primitives: configuration, path safety, and (from M4) the
job store and pipeline orchestrator.

This package depends on nothing else in the monorepo. Everything else may depend
on it. If you find yourself importing `voxforge_api` from here, the logic is in
the wrong package.

## Modules

| Module | Purpose | Milestone |
|---|---|---|
| `config` | `VOXFORGE_*` settings; loopback host is fixed, not configurable | M0 |
| `paths` | `safe_join` traversal guard required by spec §7 | M0 |

## Tests

```sh
uv run pytest services/core/tests
```

`paths` is a pure module and is covered adversarially per spec §10 — traversal
strings, Unicode normalisation tricks, Windows reserved names, and symlink
escapes.
