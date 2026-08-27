# Contributing

## The rules that are not negotiable

These come from the project specification and are enforced in review and in CI.

1. **Write the plan first.** Every milestone gets `docs/plans/M<n>.md` before any
   code, and it is approved before implementation starts.
2. **One milestone, one branch, one PR-sized diff.** Never mix a refactor with a
   feature. If you find something that needs refactoring, that is its own change.
3. **Every module ships its test in the same commit.** Including the trivial
   ones. There is no follow-up commit for tests.
4. **No file over 400 lines.** Enforced by `scripts/check-file-size.sh` in CI.
   Split before you add, not after you are over.
5. **Justify every dependency in the commit message** — what it replaces, its
   license, its install size.
6. **Ambiguous product decisions go in an ADR**, with options and a
   recommendation, and get asked rather than silently chosen.
7. **Keep `README.md`, `CHANGELOG.md`, and `docs/STRUCTURE.md` current** at the
   end of every milestone.
8. **Assume no GPU.** CPU is a first-class, tested path — not a fallback.
9. **Never commit** model weights, audio fixtures over 1 MB, or anything under
   `data/`.

## Every bug fix ships with the regression test

The test that would have caught it, in the same commit. A fix without one is
incomplete and will be sent back.

This is not ceremony. The M0 milestone found three real bugs this way — a
lifespan handler writing to the developer's home directory, a backend orphaned
because `uv run` made Python a grandchild, and a backend that survived its
parent because termination relied on a destructor that signals do not run. Each
now has a test that fails if it returns.

## Getting set up

```sh
bash scripts/bootstrap.sh
pnpm install
bash scripts/ci-local.sh     # should be green before you start
```

You need Node 22, Rust 1.77.2+, and [uv](https://docs.astral.sh/uv/). You do
*not* need a system Python at any particular version; uv provisions its own.

## Before you push

```sh
bash scripts/ci-local.sh
```

This runs exactly what CI runs. It reports every failing step rather than
stopping at the first.

## Style

- **Python:** ruff for both format and lint, mypy strict. Google-style
  docstrings.
- **TypeScript:** ESLint with type-aware rules, `tsc --noEmit` strict. No inline
  styles in feature components — there is a lint rule.
- **Rust:** rustfmt, and clippy with `-D warnings`. `unsafe_code` is forbidden
  in the shell crate.

Comments should explain *why*, not restate the code. A comment describing a
non-obvious constraint, a rejected alternative, or a bug that a line prevents
earns its place; one narrating the syntax does not.

## Accessibility

WCAG 2.2 AA is a requirement, not a milestone (gap G9). Full keyboard operation,
visible focus, accessible names on every control, `prefers-reduced-motion`
honoured, and no state conveyed by colour alone. axe runs in CI from M1.

## Safety

Do not build features whose primary use is evading detection or impersonating a
specific real person. Such proposals are rejected in review, with the reason
recorded. Consent records, watermarking, and provenance manifests live in the
data model and are not made optional.
