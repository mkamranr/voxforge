# ADR-005 — A gallery route inside the app, not Storybook

- **Status:** Accepted
- **Date:** 2026-08-27
- **Milestone:** M1

## Context

Spec §8 requires "the 15 primitives with a Storybook-style gallery route".
Something must render every primitive in every state so the design system can be
reviewed, and so gap G9's axe audit has a surface to run against.

The phrasing is "Storybook-**style** gallery **route**", which reads as a
description of the artifact rather than a nomination of the tool. This ADR
settles which.

## Options considered

### A. A `/gallery` route inside the application — *chosen*

An ordinary React route rendering each primitive across its states.

- **For:** One Vite build. The axe audit then runs against the exact bundle
  users receive, not a parallel build with its own CSS pipeline, its own
  bundler settings, and its own opportunity to diverge. The gallery is a real
  route, so Playwright audits it with the same harness, the same theme toggle,
  and the same `dir` switching as every other route — no second integration.
  No dependency: Storybook and its addons are several hundred megabytes and a
  second config surface to keep in step with `vite.config.ts` and
  `tsconfig.json`.
- **Against:** No controls panel for poking at props interactively, no addon
  ecosystem, no visual-regression tooling out of the box, and no MDX
  documentation format. Contributors who know Storybook will find it unfamiliar.

### B. Storybook

- **For:** The category standard. Controls, a11y addon, interaction tests,
  Chromatic for visual regression, and documentation colocated with stories.
  Component isolation genuinely helps when a component misbehaves only in
  context.
- **Against:** A second build of the same code, which is precisely the thing
  that makes an audit less trustworthy — passing in Storybook is not passing in
  the app. Storybook 8 with the a11y addon and its Vite builder is a large
  dependency tree to justify under spec rule 5 for a fifteen-component library.
  It also becomes a second place where theme and locale providers must be wired,
  and therefore a second place they can be wired differently.

### C. Both

Rejected without much deliberation: two surfaces to keep in sync, and the audit
question ("which one is authoritative?") gets worse rather than better.

## Decision

**A gallery route at `/gallery`.**

The deciding factor is the audit. Gap G9 requires axe in CI on every route, and
an audit is only worth what its fidelity to the shipped artifact is worth. A
route audits the real bundle; a Storybook build audits a build that resembles it.

The route is included in production builds but is not linked from navigation. An
audited artifact identical to the shipped one is worth more than hiding a URL,
and a design-system reference is not harmful to expose.

## Consequences

- Visual regression, if it becomes a need, arrives as a Playwright screenshot
  suite against `/gallery` — not by adopting Storybook later. Note that this is
  the natural extension point rather than a gap.
- There is no controls panel. Each primitive's gallery section must therefore
  render its states *explicitly and exhaustively*, which is a small discipline
  cost and a real benefit: the states are enumerated in code and reviewable in a
  diff, rather than discovered by fiddling with knobs.
- Contributors expecting Storybook need to be told. Documented in
  `apps/web/README.md`.
- Revisit if the primitive count grows past roughly fifty, or if designers who
  do not run the app need to review components independently.
