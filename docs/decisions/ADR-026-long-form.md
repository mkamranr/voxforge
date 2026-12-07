# ADR-026 — Long-form: the book, the script dialect, and `.m4b`

- **Status:** Accepted
- **Date:** 2026-12-07
- **Milestone:** M9
- **Builds on:** [ADR-009](ADR-009-watermarking-scheme.md), [ADR-015](ADR-015-worker-process.md), [ADR-016](ADR-016-job-store.md), [ADR-021](ADR-021-ffmpeg-acquisition.md), [ADR-023](ADR-023-incremental-redub.md), [ADR-024](ADR-024-direction-notes.md)

## Context

Spec §1 names long-form narration (audiobooks, stories, podcasts) as one of
VoxForge's five jobs, and §8 asks for "EPUB/PDF/Markdown import, chapter tree,
multi-voice script format, `.m4b` export with chapter markers, batch queue".
§3 adds that the script dialect (`@narrator:`, `@alice(whisper):`) must
round-trip to and from the editor.

Everything a book needs to *sound* right already exists: M2's synthesis and
watermark, M7's content-addressed pieces and direction notes. What is new is
the shape of the project, the formats in and out, and the scale: a novel is
ten hours and three thousand paragraphs.

## Decision

### A book is its script

A `book` row holds the whole book as text in the dialect below, its cast
(speaker name → voice profile) and its metadata. Chapters and paragraphs are
parsed from the script when read. There are no chapter or paragraph tables.

Rendering finds audio by content address (ADR-023), never by row, so rows
would only duplicate the script, and an edit made as text would have to be
diffed back into them. Parsing a 300-page book takes milliseconds.

### The dialect

```
---
title: The Lighthouse
author: A. Writer
---

# Chapter One

The lamp had not been lit for thirty years.

@mara: Then who lit it last night?

@tom(whisper, slower): Nobody we would want to meet.
```

- **Front matter** between `---` lines carries `title` and `author`.
- **`# Title`** starts a chapter. Its title is read aloud by the narrator.
- **Paragraphs** are separated by blank lines. Lines inside one are joined.
- **`@name:`** at the start of a paragraph gives it to that speaker, for that
  paragraph only. A paragraph without a tag is the narrator's. Per paragraph,
  not "until the next tag", so moving or deleting one paragraph never changes
  who speaks another.
- **`@name(note):`** adds a direction note, compiled by M7's offline rules:
  `whisper`, `slower`, `a bit urgent`. Words the rules do not know are
  reported in the plan, as in dubbing.
- Names are lower-case letters, digits, `-` and `_`, up to 32 characters.
- A paragraph that starts with a literal `@`, `#`, `\` or `---` is written
  with a leading `\`.

`render(parse(text))` is canonical, and `parse(render(book)) == book` for
every book, which is tested by property.

### Import

| Format | How | Refused |
|---|---|---|
| EPUB 2 and 3 | The standard library: `zipfile`, the OPF spine, the `nav` or NCX titles, and the XHTML's block elements | DRM (`META-INF/encryption.xml` naming content) |
| PDF | `pypdf` (BSD-3-Clause, pure Python): text per page, hyphens at line ends repaired, lines repeated across most pages (running headers, page numbers) dropped. Chapters from the outline, else one chapter | No text layer: "this PDF is scanned images; VoxForge does not read text from images" |
| Markdown | Headings start chapters, `#` or `##`, whichever the file uses at the top; emphasis and links become their text; code blocks are skipped | — |
| Plain text, `.voxscript` | Parsed as the dialect | — |

A paragraph over 1,000 characters is split at sentence ends, so one
paragraph is never minutes of audio and the resume unit stays small.

### Rendering

A `narrate` job, four stages:

1. **plan**: parse, check the cast covers every speaker, compile notes, and
   compute each paragraph's speech address with the same function dubbing
   uses (`lines.speech_address_for`).
2. **render**: each paragraph not already on disk, committing after each
   (ADR-016's per-item checkpoint). Pieces live in `books/<id>/speech/`.
3. **assemble**: one 16-bit WAV per chapter, written by dubbing's timeline
   writer, so it streams to disk and watermarks each paragraph on the hop
   grid. A chapter's file is named by its own address, so an edit rewrites
   that chapter only. Each chapter is padded to a whole watermark period
   (16 hops), so the chip sequence runs unbroken across chapters.
4. **export**: ffmpeg's concat demuxer joins the chapter WAVs, `loudnorm`
   brings them to **-18 LUFS** (true peak -1.5 dB), AAC encodes at
   **64 kb/s mono**, and an `ffmetadata` file adds the chapter markers,
   title, author and cover. The `ipod` muxer writes the `.m4b`, with the
   provenance file beside it.

Pauses: 0.6 s between paragraphs, 1.2 s after a chapter's title, 2 s at the
end of a chapter. The book renders at 22,050 Hz, Piper's medium rate. A
piece at another rate is resampled by ffmpeg once, and the result is cached
by address like the piece.

### Batches

A batch is several books submitted at once: `voxforge batch a.epub b.md`
imports each, queues a `narrate` job for each, and records the job ids under
one batch id with a combined progress. Jobs still run one at a time
(ADR-015). A batch never changes the job table: it is a row listing the jobs
it made.

## Rejected

- **OCR for scanned PDFs.** Tesseract and its language data would be the
  largest dependency in the backend, for the format that imports worst. A
  scanned PDF is refused with the reason.
- **`ebooklib`.** AGPL-3.0, which VoxForge could carry, but ten times the
  code that reading a spine and a table of contents needs.
- **PyMuPDF.** Better text extraction than `pypdf`, but AGPL with a
  commercial dual licence and native wheels. `pypdf` is pure Python.
- **Chapter and paragraph tables.** See "A book is its script".
- **Sticky speaker tags** ("speaks until the next tag"). Deleting a tag
  silently re-voiced every paragraph after it.
- **Marking the whole book in one pass.** Ten hours of float samples through
  the watermark's framing is tens of gigabytes. Paragraph by paragraph on the
  hop grid gives the same mark (ADR-009's line-by-line argument).
- **Rendering chapters in parallel.** One worker, one job (ADR-015). M11's
  remote workers are where that changes.

## Costs

1. **Export re-encodes the whole book** after any edit: about a minute per
   ten hours on dev-win, measured in `benchmarks.md`. The edit itself
   re-renders one paragraph and one chapter WAV.
2. **The watermark at 64 kb/s AAC** is measured, not assumed: if it does not
   survive, the bit rate goes up and this ADR says so.
3. **PDF quality varies.** Two-column layouts and footnotes import badly. The
   script editor is the fix, and the README says EPUB imports best.
