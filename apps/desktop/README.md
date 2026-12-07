# `voxforge-desktop`

The Tauri v2 shell. Owns the window and the dictation shortcut, and makes sure
the backend is reachable.

## Run

```sh
pnpm tauri dev      # builds the shell and starts Vite; starts the stack if it is down
```

Since M5 the backend is a Docker compose stack
([ADR-018](../../docs/decisions/ADR-018-containerised-runtime.md)). On launch
the shell:

1. checks `http://127.0.0.1:<port>/healthz`, and does nothing more if it
   answers;
2. otherwise finds a compose file — `VOXFORGE_COMPOSE_FILE`, else the
   repository's `compose.yaml`;
3. checks `docker info`, so "Docker is not installed" and "Docker is not
   running" are reported as themselves rather than as a compose error;
4. runs `docker compose --file <file> --project-name voxforge up --detach` on a
   background thread, because a first run builds images and takes minutes.

The UI asks the shell where that got to (`backend_startup`) and shows the
reason in the status panel while the backend is unreachable.

## Lifetime

The shell no longer owns a Python process, so there is nothing for it to
orphan. The stack outlives the window by default, because the CLI and a browser
may be using it too. `VOXFORGE_STOP_ON_QUIT=1` stops a stack this shell started
when the main window closes. It runs `compose stop`, never `down -v`, so data is
never at risk from closing a window.

The parent-death pipe the shell used to hold now lives one level down, between
the backend and its worker inside the api container. Engines die with the
connection that spawned them (see `services/engines/gateway`).

## Layout

| File | Purpose |
|---|---|
| `src-tauri/src/main.rs` | Binary entry point |
| `src-tauri/src/lib.rs` | Builder, commands, window lifecycle, startup thread |
| `src-tauri/src/backend.rs` | Port, health probe, compose file lookup, startup state |
| `src-tauri/src/docker.rs` | The docker invocations, as argv vectors |

## Known limits

- **A packaged build needs a checkout** (or `VOXFORGE_COMPOSE_FILE`) until M10
  publishes images: compose builds them from the repository's sources.
- **The Rust changes in M5 were written without a Rust toolchain** on the
  development machine. CI's `desktop` job (`cargo fmt`, `clippy -D warnings`,
  `cargo test`) is their first compile.

## Toolchain note

`rust-toolchain.toml` pins 1.97.1, but that file is a rustup feature — a
Homebrew-installed toolchain ignores it, so on such a machine the pin is
advisory. rustup becomes required at M12 for universal and cross builds.

Icons are placeholders generated from `icons/source.png`. Regenerate with
`pnpm tauri icon apps/desktop/src-tauri/icons/source.png -o apps/desktop/src-tauri/icons`.
