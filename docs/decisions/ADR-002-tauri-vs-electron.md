# ADR-002 — Desktop shell: Tauri v2 over Electron

- **Status:** Accepted
- **Date:** 2026-08-27
- **Milestone:** M0

## Context

VoxForge is a desktop application that must ship a web UI, integrate with the OS
(tray, global shortcut for dictation, auto-update), and manage a Python backend
as a child process. Spec §4 nominates Tauri v2; this ADR records why, and what
it costs, so the choice is defensible rather than inherited.

Relevant constraints:

- Users download this over consumer internet. Install size is a real adoption
  cost, not a vanity metric.
- Spec §9 requires **app interactive in under 3 s** and **runs in 8 GB RAM**
  with Tier-0 engines. The engines are the memory budget; the shell must not
  compete with them.
- The heavy lifting happens in Python subprocesses, so the shell's own runtime
  performance is close to irrelevant. What matters is footprint and OS
  integration quality.

## Options considered

### A. Tauri v2 (Rust) — *chosen*

Uses the OS WebView (WKWebView on macOS, WebView2 on Windows, WebKitGTK on
Linux) instead of bundling a browser.

- **For:** Installers in the ~10 MB range against Electron's ~100 MB+; idle RSS
  typically a fraction of Electron's, which matters directly against the 8 GB
  budget. Sidecar process management, tray, global shortcut, and signed
  auto-update are first-class in v2. Rust gives a memory-safe host for the
  subprocess supervision in spec §7 (argv arrays, never shell interpolation).
- **Against:** **WebView fragmentation is the real cost.** The UI runs on three
  different engines at three different versions, and the floor is whatever the
  user's OS ships. Linux WebKitGTK is the weakest and least consistent.
  Debugging is worse than Chrome DevTools. Contributors need a Rust toolchain
  even to touch the shell.

### B. Electron

Bundles Chromium.

- **For:** One engine, one version, everywhere — the single biggest reason teams
  pick it. Best-in-class tooling and the deepest ecosystem for desktop concerns.
  Contributors need only Node.
- **Against:** ~100 MB+ per install and a persistently larger memory floor, paid
  by every user forever, for a UI that is mostly panels and a waveform. Chromium
  also becomes our security surface to patch.

### C. Native UI per platform (SwiftUI / WinUI / GTK)

- **For:** Best possible integration and footprint.
- **Against:** Three UIs to build and maintain. Directly contradicts the review
  UI, timeline, and prosody editor in spec §3 shipping on any sane schedule.
  Not seriously considered.

## Decision

**Tauri v2.**

The deciding factor is not binary size in the abstract — it is that spec §9's
8 GB memory budget is spent on ML models, and Electron's baseline is a permanent
tax against it for a shell whose job is to host panels and supervise a
subprocess.

## Consequences

- **The WebView floor becomes a tested constraint, not an assumption.** CI builds
  on `macos-13`, `macos-14`, `ubuntu-22.04`, and `windows-latest` from M0 so
  divergence surfaces immediately rather than at release.
- The dev machine (macOS 12.7.6, WebKit 17.6) is a useful low-water mark for
  macOS. Linux WebKitGTK on `ubuntu-22.04` is the genuine floor and the most
  likely source of UI bugs; M1's design system is built against it, not against
  whatever Chrome renders.
- Contributors need Rust. Documented in `CONTRIBUTING.md`.
- Auto-update signing (spec §7) uses Tauri's updater with a signing key that is
  never committed. Deferred to M10.
- Revisit only if WebView divergence starts costing more engineering time than
  the ~90 MB and the memory headroom are worth. Record the evidence if so.

## Amendment — the macOS runners

- **Date:** 2026-12-08
- **Status:** Accepted, updates the first consequence above

GitHub retired the `macos-13` and `macos-14` runners; jobs on them waited in
the queue until they were cancelled. CI builds on `macos-15-intel` (x86_64)
and `macos-15` (arm64) instead. The pair still covers both architectures, so
the Intel path that gap G7 requires stays tested; the macOS floor it proves
moves from 13 to 15. The development machine's macOS 12.7.6 is still the
low-water mark measured by hand.
