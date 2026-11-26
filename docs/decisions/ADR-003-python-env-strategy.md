# ADR-003 — Python environment strategy: uv-provisioned, app-owned venv

- **Status:** Accepted
- **Date:** 2026-08-27
- **Milestone:** M0

## Context

VoxForge ships a Python backend to non-technical users who will never open a
terminal. Spec §4 is explicit: *"ship a managed, app-owned virtualenv created on
first launch. Never touch the system Python."* This ADR records how.

The environment measured on the development machine makes the problem concrete:

- System Python is **3.10.4**. The spec requires **3.11–3.12**. So we cannot use
  the system interpreter even if we wanted to — it is the wrong version.
- macOS ships its own Python that Apple reserves the right to change or remove.
  Installing into it is the classic way to break a user's OS tooling.
- Later milestones need per-engine dependency isolation (spec §4: each heavy
  engine runs in a subprocess with its own dependency set). Whatever we pick has
  to grow into that without rework.

## Options considered

### A. `uv`-provisioned CPython in an app-owned venv — *chosen*

`uv` downloads a standalone CPython build and creates `.venv` inside the app's
own data directory. The system interpreter is never invoked, never imported
into, never modified.

- **For:** Removes "does the user have the right Python?" from the support
  surface entirely — the answer is always yes, because we bring one.
  Resolution and install are fast enough to run during a first-launch progress
  bar. `uv.lock` gives reproducible builds across the three-OS CI matrix.
  `[tool.uv.workspace]` models the `services/*` + `cli` layout directly. Its
  per-engine venv support is the growth path for engine isolation.
- **Against:** One more tool for contributors to install. `uv` is young relative
  to pip and moves quickly, so we pin it and record the version in bootstrap
  output. Each standalone interpreter is ~50 MB on disk.

### B. System Python + venv

- **Against:** Rejected outright. The spec forbids it, and on this very machine
  it is impossible — 3.10.4 is below the floor. Would make the user's OS state a
  variable in every bug report.

### C. Conda / Micromamba

- **For:** Genuinely good at binary scientific dependencies, which is not
  nothing given ONNX Runtime and audio libraries. Handles non-Python deps
  (ffmpeg) that we will need in M5.
- **Against:** Heavy, slow to solve, and its own ecosystem with its own channel
  licensing questions. Overkill when wheels cover our dependency set. Revisit
  only if a Tier-1 engine turns out to need a non-wheel binary dependency that
  `uv` cannot supply.

### D. Freeze to a single binary (PyInstaller / Nuitka)

- **For:** Nothing to bootstrap; one artifact.
- **Against:** Fatally incompatible with the plugin SDK (G10) and one-click
  engine installs (Tier 1) — a frozen interpreter cannot install new engine
  dependencies at runtime. Also notoriously painful to codesign and notarize.
  Rejected on architecture, not on taste.

## Decision

**`uv`, provisioning CPython 3.12.x into an app-owned `.venv`.**

Root `pyproject.toml` declares a `[tool.uv.workspace]` over `services/*`, `cli`,
and `packages/plugin-sdk`. `.python-version` pins `3.12`. `uv.lock` is committed.

3.12 rather than 3.11: it is the newer of the two versions the spec allows and
has materially better subprocess and error-reporting behaviour, both of which
this architecture leans on. CI tests **both** 3.11 and 3.12 so the floor stays
real rather than aspirational.

## Consequences

- `scripts/bootstrap.sh` is the single entry point; it is idempotent and safe to
  re-run. Tauri calls the equivalent on first launch (wired in M2 — M0 keeps
  bootstrap manual).
- **The "never touch system Python" rule is a test, not a promise.** A pytest
  asserts `sys.executable` resolves inside the project venv and reports 3.12.x,
  and the M0 verification checks that `python3 --version` on the host still
  reports 3.10.4 afterwards.
- Uninstall (M10) must remove the app-owned interpreter and venv, and say so —
  spec §9 requires uninstall to report what it removed.
- `uv` itself is a prerequisite, installed via the platform package manager.
  Bootstrap detects its absence and prints the install command rather than
  silently curling a script from the internet.


---

## Amendment (M2) — Python 3.11, not 3.12

- **Date:** 2026-08-27
- **Status:** Accepted, supersedes the version choice above

The original decision picked 3.12 as "the newer of the two versions the spec
allows", on the strength of better subprocess and error-reporting behaviour.
That was a preference. It has been overruled by a hard constraint.

**Evidence.** ONNX Runtime, which [ADR-008](ADR-008-tier0-tts-engine.md) makes
the Tier-0 inference runtime, has dropped macOS `x86_64` support:

| Version | macOS x86_64 wheel | Minimum macOS | Python |
|---|---|---|---|
| 1.29 | none | — | — |
| 1.23 | yes | **13.0** | 3.10–3.13 |
| 1.16.3 | yes | 10.15 | **3.8–3.11** |

The development machine runs macOS 12.7.6, so 1.16.3 is the only version that
installs, and its wheels stop at CPython 3.11. On 3.12 there is no ONNX Runtime
for this platform at all.

**Decision.** `.python-version` moves to 3.11. Spec §4 allows 3.11–3.12, so
this stays inside the stated range.

The trade is plain: 3.12's nicer tracebacks against the Tier-0 engine being
runnable on the tier G7 exists to support. Gap G7 is a stated requirement and
the traceback quality is a convenience, so it is not a close call.

**Consequences.**

- CI continues to exercise both 3.11 and 3.12, so the ceiling stays real even
  though the floor is now the default.
- `onnxruntime` is pinned per platform: Intel macs get 1.16.3 with `numpy<2`,
  since 1.16.3 raises a `SystemError` on import against NumPy 2; every other
  platform gets a current release. Expressed with environment markers, so one
  lockfile serves all platforms.
- Intel macs on macOS 13+ are pinned to 1.16.3 too, although 1.23 would work
  for them. Environment markers cannot see the OS version, and a second
  resolution path to serve a shrinking population is not worth the complexity.
  Recorded so it is a known compromise rather than an oversight.
- Revisit when macOS 12 is no longer a target, which also unlocks Kokoro as a
  default per ADR-008.

## Amendment (M5) — the runtime moves into containers

- **Date:** 2026-11-26
- **Status:** Accepted. Superseded at runtime by [ADR-018](ADR-018-containerised-runtime.md)

VoxForge is now deployed on Docker. The interpreter that runs the backend is
the one in the api image, built from `uv.lock` with `uv sync --frozen`, and the
"managed virtualenv created on first launch" described above no longer happens
on a user's machine.

What survives is the development half. `bootstrap.sh` still provisions an
app-owned 3.11 and the engine environments, because the test suite runs on the
host: it drives engines as local subprocesses and through the gateway the
containers use. The 3.11 pin itself also survives, for the same ONNX Runtime
reason, since the images are built on `python:3.11-slim-bookworm`.
