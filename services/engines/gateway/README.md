# `voxforge-engine-gateway`

One engine process per network connection
([ADR-018](../../../docs/decisions/ADR-018-containerised-runtime.md)). This is
the entrypoint of every engine image.

```sh
python -m voxforge_engine_gateway --module voxforge_engine_piper   # serve on :7700
python -m voxforge_engine_gateway --check                          # health probe
```

The module defaults to `VOXFORGE_ENGINE_MODULE`, and the port to
`VOXFORGE_GATEWAY_PORT` (7700).

## What it does

For each accepted connection it spawns the engine module, exactly as the host
supervisor would, and pipes the socket to the engine's stdin and stdout. The
engine protocol (`voxforge_core.engines.protocol`) is unchanged. On top of it,
the gateway adds a few control lines. Each starts with an ASCII control
character, which no JSON line can start with:

| Prefix | Direction | Meaning |
|---|---|---|
| `\x1e` | gateway → client | one line of the engine's stderr |
| `\x1f` | gateway → client | the engine exited; its return code follows. Always the last line |
| `\x18` | client → gateway | kill the engine now |
| `\x05health` | client → gateway, first line only | answer `\x05ok` without spawning an engine |

The client side is `voxforge_core.engines.remote.RemoteProcess`. A test
compares the two copies of these constants.

## Lifetime

The connection *is* the engine's lifetime. When the client goes away, the
engine's stdin is closed, and after a grace period the engine is killed. That
is M0's parent-death pipe carried across a socket. Two sessions at a time by
default: the backend and its worker each hold one (ADR-015).

## Why stdlib only

It is copied into every engine image. A dependency here would become a
dependency of every engine, which is exactly what ADR-011 keeps apart.
