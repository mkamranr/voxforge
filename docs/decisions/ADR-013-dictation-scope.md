# ADR-013 — Dictation is overlay-and-clipboard, not keystroke injection

- **Status:** Accepted
- **Date:** 2026-08-27
- **Milestone:** M3

## Context

Spec §1 lists "system-wide dictation" among the product's capabilities, and §8
asks M3 for a "global-shortcut dictation widget with live partials".

Read literally, "system-wide" means text appears at the cursor in whatever
application has focus. That requires synthesising keystrokes into other
processes, which on macOS needs Accessibility permission, on Windows needs
`SendInput` and often elevation for elevated targets, and on Linux depends on
the display server.

## The thing worth being careful about

Code that reads a global hotkey and then types into whatever window is focused
is, mechanically, the same code as a keylogger with the direction reversed. It
needs the same permission, it survives the same way, and a user granting
Accessibility to an audio application is granting something they probably have
not reasoned about.

Spec §6.5 says: *"Do not build features whose primary use is evading detection
or impersonating a specific real person."* Keystroke injection is not that. Its
primary use here is obvious and benign. But it is close enough to the line that
shipping it should be a decision someone argued for on its own merits, rather
than something that arrives as an implementation detail of a convenience
feature.

## Options considered

### A. Global shortcut → overlay → clipboard — *chosen*

A shortcut opens a small always-on-top window. It shows live partials while
speaking. On finish, the text goes to the clipboard.

- **For:** No Accessibility permission on any platform. No keystroke-injection
  code in the product at all, so there is nothing to misuse and nothing to
  audit. Works identically everywhere. The overlay also has somewhere to *show*
  partials, which a cursor does not.
- **Against:** One extra keystroke to paste. And it is **not** "system-wide
  dictation" as §1 words it — this ADR does not pretend otherwise.

### B. Full injection into the focused application

- **For:** The literal specification. Genuinely better ergonomics; dictation
  that requires a paste is dictation with a seam in it.
- **Against:** The permission prompt is alarming and correctly so. The
  capability is dual-use. Three platform implementations, each with its own
  failure modes, for a feature whose value over option A is one keystroke.

### C. In-app dictation only

- **Against:** Dictation exists for capturing thoughts while working somewhere
  else. Confining it to VoxForge's own text boxes removes the point.

## Decision

**Option A.** Global shortcut, overlay, clipboard. No keystroke injection ships
in M3.

## Consequences

- **§1's "system-wide dictation" is not satisfied, and the README says so** in
  the same plain terms used for the absent voice cloning. A capability list
  that quietly reinterprets its own wording is worse than one with a gap in it.
- Option B stays open. If it is built later it gets its own ADR, its own entry
  in the §6 safety review, and a permission flow that explains what is being
  granted rather than just requesting it.
- **The microphone gets a visible indicator whenever it is live**, in the
  overlay and in the main window. No rule demands this. An application that can
  open a microphone from a global hotkey should not be able to do so
  invisibly, and the indicator is the cheapest possible way to keep that true.
- Capture happens in the WebView through `getUserMedia`, so the microphone
  permission is the OS's normal prompt for it, and there is no second
  privileged path to maintain.
- Audio from dictation is transcribed and discarded. It is not written to the
  takes directory, and nothing retains it unless the user saves the transcript.
