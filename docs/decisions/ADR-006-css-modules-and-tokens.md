# ADR-006 — CSS custom properties for tokens, CSS Modules for components

- **Status:** Accepted
- **Date:** 2026-08-27
- **Milestone:** M1

## Context

Spec §4 fixes part of this already: *"Tokens in CSS custom properties. Zero
inline styles in feature components — enforce with a lint rule."* The custom
properties are mandated; what is open is how component styles consume them.

Constraints that narrow the field:

- **Theming must be runtime.** Dark and light both ship, and the switch happens
  without a rebuild.
- **RTL must be structural.** Every rule uses logical properties, and that must
  be mechanically checkable.
- **The Tauri CSP disallows unsafe inline script.** A styling solution that
  injects `<style>` at runtime is friction at best.
- **Spec rule 5** requires every dependency to justify itself.

## Options considered

### A. CSS custom properties + CSS Modules — *chosen*

- **For:** Both are built into Vite; zero added dependencies. Components consume
  the mandated custom properties directly, so the token layer is the single
  source of truth with nothing mirroring it. Class scoping is structural rather
  than conventional, which is what makes the zero-inline-styles rule enforceable
  instead of aspirational. Plain CSS files are also trivially greppable, which is
  how `check-css-logical.sh` enforces RTL safety for fifteen lines of shell
  instead of a linter.
- **Against:** No type checking on class names without an extra plugin. No
  co-location of styles and markup, so a component is two files. Composition
  across modules needs explicit `composes` or shared classes.

### B. Tailwind CSS

- **For:** Fast to write, consistent by construction, excellent tree-shaking,
  large community.
- **Against:** Its theme config would become a second definition of the scale
  alongside the mandated custom properties — two sources of truth that drift,
  and the spec picked which one wins. Long utility strings in JSX also sit
  awkwardly with spec §4's intent: the prohibition on inline styles is about
  keeping visual decisions in the token system, and `className="mt-2 px-3
  text-sm"` relocates them to JSX by another route. Tailwind's logical-property
  support exists but is opt-in per utility, which makes RTL a per-call
  discipline rather than a file-level check.

### C. vanilla-extract

- **For:** Genuinely good: type-safe tokens, zero runtime, compile-time
  extraction, and a contract API that models exactly this two-layer token
  design.
- **Against:** A build-time dependency and a TypeScript authoring API for
  styles, for benefit that overlaps heavily with what custom properties already
  give us. The type safety is real but the thing it protects against — a typo in
  a token name — is caught by the contrast test and by review. Closest
  runner-up; revisit if the token surface grows unmanageable.

### D. Runtime CSS-in-JS (styled-components, Emotion)

- **Against:** Per-render cost for no benefit here, and runtime style injection
  is exactly the pattern the Tauri CSP is hostile to. Rejected.

## Decision

**CSS custom properties for tokens, CSS Modules for component styles.**

Two token layers. Primitives hold raw scales; semantic tokens map them per
theme; components reference **only** the semantic layer. A component that
reaches for `--color-blue-500` instead of `--accent` has bypassed theming, and
that is reviewable in a diff.

## Consequences

- Theme switching is redefining semantic tokens under a selector. No JavaScript
  is involved in applying a theme, so there is no flash and no hydration
  concern.
- **Colour contrast becomes testable as data.** Because tokens live in CSS with a
  predictable shape, a unit test parses them and checks every semantic
  foreground/background pair against WCAG AA in both themes. This catches pairs
  no rendered route happens to produce, which axe by construction cannot.
- `check-css-logical.sh` can enforce logical properties with a grep over
  `*.module.css`. This is deliberately narrower than stylelint: it targets the
  one rule that matters structurally, at zero dependency cost. If CSS linting
  needs grow beyond it, adopt stylelint then and delete the script.
- No class-name type safety. Accepted; the failure mode is a missing style,
  which is visible.
