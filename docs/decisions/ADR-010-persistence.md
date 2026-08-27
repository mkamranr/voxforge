# ADR-010 — SQLAlchemy 2.0 and Alembic

- **Status:** Accepted
- **Date:** 2026-08-27
- **Milestone:** M2

## Context

Spec §4 specifies "SQLite + Alembic, migrations from the first schema". M0
deferred it on the grounds that there was no schema and migrations for nothing
are noise. M2 introduces the first three tables, so the deferral expires.

What the storage layer has to grow into, from the later milestones:

- **M4** — a job store with SSE replay by sequence number, which means ordered
  reads and a monotonic cursor.
- **M6** — content-addressed segments with a dependency graph, so changing one
  segment regenerates it and its two crossfade neighbours. That is a join.
- **M7** — chapter trees.

## Options considered

### A. SQLAlchemy 2.0 with Alembic — *chosen*

- **For:** Alembic is what the spec names, and it is SQLAlchemy's migration
  tool. The 2.0 typed ORM works with mypy strict, which the rest of the Python
  tree already is. Relationships and eager-loading strategies matter for the M6
  segment graph, and hand-writing those joins is where a raw-SQL layer starts
  accreting its own bad ORM.
- **Against:** A large dependency and a real learning surface. Easy to write
  accidentally slow queries. Session lifetime in an async framework needs care.

### B. Raw `sqlite3` with hand-written migrations

- **For:** No dependency, complete control, obvious SQL.
- **Against:** The spec names Alembic, so migrations would have to be
  hand-rolled against that instruction. More to the point, by M6 the data is
  genuinely relational and the code that manages it converges on a worse ORM
  than the one already available.

### C. A document store, or JSON files on disk

- **Against:** The queries are joins — takes by profile, segments by
  dependency, jobs by state and sequence. Rejected on shape.

## Decision

**SQLAlchemy 2.0 typed ORM, Alembic from the first migration**, SQLite at
`~/.voxforge/voxforge.db`.

- **WAL journal mode**, so a long synthesis holding a write transaction does not
  block the UI's reads. This is the setting whose absence produces "the app
  froze" bug reports.
- **Foreign keys enforced.** SQLite disables them by default, which is a trap:
  the schema documents constraints the database then declines to apply.
- Timestamps stored as UTC, formatted at the edge.

## Consequences

- **Consent class is a non-nullable column** on `voice_profile` from the first
  migration. This is the point of doing it now rather than later: there is no
  code path that creates a profile without one, and no future migration has to
  invent a consent value for rows that predate the requirement. Spec §6 says
  consent belongs in the data model, and a nullable column is a settings panel
  wearing a schema.
- Migrations are tested by running them forward on an empty database and
  asserting the resulting schema matches the models — a drift check, so a model
  edited without a migration fails CI rather than diverging silently.
- The database lives under `~/.voxforge/`, which uninstall must remove and
  report (spec §9).
- Revisit only if SQLite itself becomes the limit, which for a local-first
  single-user application it will not.
