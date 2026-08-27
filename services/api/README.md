# `voxforge-api`

FastAPI transport layer. Binds `127.0.0.1` only (spec §7); there is no `--host`
flag, and adding one is an M8 decision gated behind the share-PIN and API-key
work.

## Run

```sh
uv run voxforge-api                 # http://127.0.0.1:8756
VOXFORGE_PORT=9000 uv run voxforge-api
```

## Routes

| Route | Purpose | Milestone |
|---|---|---|
| `GET /healthz` | Liveness. Polled by the Tauri sidecar bootstrap. | M0 |

`HealthResponse` is a **compatibility contract**: an installed desktop shell
polls it during startup, so fields may be added but never removed or renamed.

## Conventions

Routers stay thin — parse, delegate to `voxforge-core`, serialise. Spec rule 4
caps every file at 400 lines; split a router before it gets there.
