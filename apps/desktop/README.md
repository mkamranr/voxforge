# `voxforge-desktop`

The Tauri v2 shell. Owns the window, spawns the backend, and shuts it down.

## Run

```sh
pnpm tauri dev      # builds the shell, starts Vite, spawns the backend
```

The shell only self-starts a backend in debug builds. If one is already running
on the configured port, the UI's health poll finds it either way.

## Not orphaning the backend

Spec §9 requires that closing the window leaves no orphaned Python process.
Two mechanisms, because one is not enough:

1. `BackendProcess::drop` kills the child on the clean shutdown and panic paths.
2. The child holds the read end of a pipe whose write end lives exactly as long
   as this process. However this process dies — including `kill -9`, which runs
   no destructor — the kernel closes that pipe, and the backend exits on EOF
   (`voxforge_api.parent_watch`).

The second is the actual guarantee. The first is just faster.

For the same reason the backend is launched as `.venv/bin/voxforge-api`
directly rather than through `uv run`: `uv run` execs Python as *its* child, so
killing `uv` would leave Python running.

**Known limit:** shutdown kills our direct child only. From M2, when engines run
in their own subprocesses, this needs to become a process-group kill.

## Layout

| File | Purpose |
|---|---|
| `src-tauri/src/main.rs` | Binary entry point |
| `src-tauri/src/lib.rs` | Builder, commands, window lifecycle |
| `src-tauri/src/backend.rs` | Child process supervision, port resolution |

## Toolchain note

`rust-toolchain.toml` pins 1.97.1, but that file is a rustup feature — a
Homebrew-installed toolchain ignores it, so on such a machine the pin is
advisory. rustup becomes required at M10 for universal and cross builds.

Icons are placeholders generated from `icons/source.png`. Regenerate with
`pnpm tauri icon apps/desktop/src-tauri/icons/source.png -o apps/desktop/src-tauri/icons`.
