# ADR-030 — `.voxproj`, the portable project

- **Status:** Accepted
- **Date:** 2026-12-08
- **Milestone:** M10
- **Builds on:** [ADR-016](ADR-016-job-store.md), [ADR-023](ADR-023-incremental-redub.md), [ADR-026](ADR-026-long-form.md)

## Context

Spec §3: "A single `.voxproj` zip (manifest JSON + assets + takes) that is
portable, diffable, and version-migrated forward." VoxForge has two kinds of
project worth moving between machines: dubs (M6–M8) and books (M9). Both find
their audio by content address (ADR-023, ADR-026), so audio rendered on one
machine is valid on another with the same engine, model and settings.

A project also depends on voice profiles, and a profile carries a consent
record (spec §6.1). Moving a project means moving voices, and the consent
record has to move with them.

## Decision

### Layout

```
manifest.json          format_version, kind, app_version, project id, title,
                       lean, the voices with their consent records, and a
                       sha256 for every other entry. Written last.
project.json           the dub's segments, speakers and settings, or the
                       book's metadata and cast
script.txt             books: the script (ADR-026), as written
media/<sha256>.<ext>   source media: the dub's video, the book's cover
audio/<dir>/<address>.wav   rendered pieces, by content address, in the
                       folder the renderer looks in: speech/ and fit/ for a
                       dub, speech/ and rate/ for a book
```

*Amended in implementation:* voices are in the manifest rather than in
`voices/<id>.json`, because they are needed before anything else is read;
cloned voices' reference recordings join them when cloning exists. The
manifest has no `created_at`: a timestamp would make two exports of the same
project differ. Takes, the dub's voice track and the finished render are not
carried; the import marks the export stale and they are rebuilt from the
pieces without speaking anything again. Paths on the exporting machine are
never written.

### Diffable

The JSON files are written with sorted keys, two-space indents, a trailing
newline and lists in a stable order (segments by index, voices by id). A
book's script is a plain text file. Two exports of an unchanged project have
byte-identical `manifest.json`, `project.json` and `script.txt`, so `git diff`
or `diff -r` on unzipped copies shows only what changed. Zip timestamps are
fixed at 1980-01-01 so the archives are byte-identical too.

### Lean exports

`--lean` leaves out `audio/`. Every piece is regenerable from its address, and
an hour of rendered audio is most of an export's size. Importing a lean
project and rendering speaks everything once; importing a full one speaks
nothing.

### Forward migration

`format_version` starts at 1. `voxforge_core.projects.migrations` holds one
function per step (`v1_to_v2`, …) over the manifest and project JSON. An
import applies the chain in order. A file whose version is newer than the
app's is refused with the version it needs. Every version's first export is
frozen as a fixture, and the tests open all of them.

### Consent travels and is not upgraded

An imported voice keeps its consent class and reference exactly as recorded,
and is marked `imported_from` the file. The card shows both. A voice already
present with the same engine voice, reference hash and consent record is
reused instead of duplicated. The importer cannot change the class; editing
it afterwards is the same audited edit as for any profile. Provenance for
anything rendered with an imported voice names the import.

### Archive guards

Imports go through one shared guard, extracted from M9's EPUB importer into
`voxforge_core.archives`: no absolute paths, no `..`, no colons (a drive
letter, or an NTFS stream), no symlinks or devices, no duplicate names,
a member count limit, per-member and total size limits (larger for `.voxproj`,
which can carry a video), and a sha256 check of every member against the
manifest before anything is written. The guard is property-tested with
generated archives.

## Rejected

- **A directory format.** Not one file, which is the point.
- **Always including rendered audio.** A two-hour dub's pieces dwarf its
  source; lean exports let people send the part that cannot be regenerated.
- **Storing database rows.** The schema changes with migrations (ADR-016);
  the export format must not change with it. `project.json` is a documented
  shape, separate from the tables.
- **Upgrading or re-asking consent on import.** The importer did not witness
  the consent. Keeping the original record and marking the voice imported is
  honest about who asserted what.
- **Synthesis takes as a third kind.** A take is a single file with a
  provenance sidecar already; it needs no project.

## Costs

- An importer cannot verify a consent record, so a file can carry a false
  one. The record is shown with its origin and the voice is marked imported,
  but VoxForge cannot do more than that.
- Full exports of dubs are large: the source video is inside.
- Every format change needs a migration and a frozen fixture.
