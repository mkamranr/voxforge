# ADR-007 — react-i18next for internationalisation

- **Status:** Accepted
- **Date:** 2026-08-27
- **Milestone:** M1

## Context

Spec §9 requires UI strings externalised **from M1**, English plus at least two
more locales, and RTL-safe layout. Retrofitting externalisation is one of the
more tedious refactors available, which is why the spec puts it here rather than
at M10.

The chosen locales are **English, Arabic, and German**, and that choice
determines the answer more than any library comparison does:

- **Arabic** has six plural categories — `zero`, `one`, `two`, `few`, `many`,
  `other`. English and German each have two. A library that handles plurals with
  a singular/plural pair is not wrong in a way English or German testing would
  ever reveal; it is wrong only in Arabic. Arabic is also RTL, and requires
  correct bidirectional text handling when Latin substrings appear inside Arabic
  strings, which is routine in a product full of filenames and codec names.
- **German** stresses length rather than grammar. Compound nouns run 30–50%
  longer than their English equivalents, and formatted numbers use different
  separators.

So the requirement is: correct CLDR plural categories, ICU-quality
interpolation, locale-aware number and date formatting, and a credible RTL story.

## Options considered

### A. react-i18next — *chosen*

- **For:** Plural selection is delegated to `Intl.PluralRules`, so Arabic's six
  categories are handled by the platform's CLDR data rather than by library
  heuristics. This is the decisive property. Mature, heavily documented, and the
  RTL patterns are well travelled. `Trans` handles strings containing markup
  without splitting them into fragments that cannot be translated coherently —
  which matters, because a sentence broken into three keys cannot be reordered
  by a translator, and RTL languages reorder.
- **Against:** ~50 KB for i18next plus the React bindings. Runtime rather than
  compile-time extraction, so a missing key degrades to a fallback at runtime
  instead of failing the build. Its configuration surface is large and most of
  it is irrelevant here.

### B. Lingui

- **For:** Compile-time extraction and macro-based authoring, so missing or
  unused messages are build-time errors. Native ICU MessageFormat. Smaller
  runtime. Better TypeScript inference on message IDs.
- **Against:** Requires a Babel or SWC macro step, which means adding a
  transform to a Vite setup that currently has none. Smaller community, and
  fewer worked examples for RTL specifically. This was close, and it is recorded
  as the runner-up rather than dismissed.

### C. A minimal in-house `t()`

- **For:** No dependency. Attractive for what looks like a lookup table.
- **Against:** Rejected precisely because of Arabic. The moment plurals are
  needed, the in-house version either reimplements CLDR plural categories or
  quietly gets Arabic wrong, and the second outcome is the likely one because
  nobody reviewing in English can see it. This is the classic case where "it is
  just a dictionary" is true until it is not.

## Decision

**react-i18next**, with `Intl.PluralRules` plural resolution and JSON catalogs
per locale.

The runtime-extraction weakness is answered with a test rather than a build
step: a unit test asserts every key present in `en` exists in `ar` and `de`, that
no catalog carries orphan keys, and that no non-English catalog silently
contains the English string as a pass-through. That recovers most of what
Lingui's compile-time extraction would have given.

## Consequences

- **Every user-visible string goes through `t()` from the first component.** A
  literal in JSX is a review failure, not a cleanup task for later.
- Catalogs are JSON under `apps/web/src/locales/<locale>/`. Flat, dot-namespaced
  keys grouped by feature.
- `dir` is set on `<html>` from the active locale. Combined with the logical
  properties required by ADR-006, RTL is a data change rather than a stylesheet
  fork.
- **Catalog completeness is a test; catalog quality is not.** Strings written
  without a native reviewer will be structurally correct and idiomatically
  uneven, particularly for terms of art — "take", "stem", "dub",
  "diarization" all have established renderings in audio work. The tests cannot
  see this. Native review is required before any release claiming support for a
  locale, and it is tracked as an open item rather than treated as done.
- Number, date, and duration formatting uses `Intl` directly, not catalog
  strings. A duration is never assembled by concatenation.
- Revisit if bundle size becomes a problem or if translators need the tooling
  that compile-time extraction enables.
