"""Long-form narration from a terminal (ADR-026).

- ``voxforge narrate <file> --cast narrator=Name`` imports a book, casts it
  and queues the render, optionally waiting for the ``.m4b``;
- ``voxforge books ...`` lists, shows, edits and re-renders books;
- ``voxforge batch <files...> --cast narrator=Name`` does the first for many.

Voices are named as in ``voxforge voices list``, not by id. Like ``dub``,
these write to the database the worker reads, so no HTTP server is needed.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from voxforge_cli.commands._context import Context
from voxforge_cli.commands.dub import wait_for
from voxforge_cli.exit_codes import ExitCode
from voxforge_core.db.base import session_scope
from voxforge_core.db.models import VoiceProfile
from voxforge_core.jobs.kinds.narrate import enqueue_narrate
from voxforge_core.jobs.state import JobState
from voxforge_core.jobs.store import JobStore
from voxforge_core.longform.batches import batch_status, submit_batch
from voxforge_core.longform.importers import ImportRefused, import_book
from voxforge_core.longform.script import ScriptError
from voxforge_core.longform.store import (
    BookRecord,
    create_book,
    get_book,
    list_books,
    missing_cast,
    save_script,
    set_cast,
    set_last_job,
)

__all__ = ["add_parsers", "cmd_batch", "cmd_books", "cmd_narrate"]


def add_parsers(commands: Any) -> None:
    """Register ``narrate``, ``books`` and ``batch`` on the top-level parser."""
    cast_help = "speaker=Voice name; repeat for each speaker (narrator first)"
    narrate = commands.add_parser("narrate", help="turn a book into an audiobook")
    narrate.add_argument("path", help="EPUB, PDF, Markdown or a .voxscript")
    narrate.add_argument("--cast", action="append", default=[], help=cast_help)
    narrate.add_argument("--wait", action="store_true", help="wait for the .m4b")
    narrate.add_argument(
        "--no-watermark", action="store_true", help="needs --watermark-reason"
    )
    narrate.add_argument("--watermark-reason", help="why the watermark was disabled")

    books = commands.add_parser("books", help="list, show, edit and render books")
    sub = books.add_subparsers(dest="books_action", required=True)
    sub.add_parser("list", help="every book, newest first")
    for name, text in (
        ("show", "one book: chapters, speakers and cast"),
        ("script", "print the book's script"),
    ):
        sub.add_parser(name, help=text).add_argument("book_id")
    edit = sub.add_parser("edit", help="replace the script with a file's contents")
    edit.add_argument("book_id")
    edit.add_argument("script_path")
    cast = sub.add_parser("cast", help="give speakers voices")
    cast.add_argument("book_id")
    cast.add_argument("assignments", nargs="+", help=cast_help)
    render = sub.add_parser("render", help="render the book to .m4b")
    render.add_argument("book_id")
    render.add_argument("--wait", action="store_true", help="wait for the .m4b")

    batch = commands.add_parser("batch", help="narrate several books at once")
    batch.add_argument("paths", nargs="+", help="the files to narrate")
    batch.add_argument("--cast", action="append", default=[], help=cast_help)
    batch.add_argument("--label", help="a name for the batch")
    batch.add_argument("--wait", action="store_true", help="wait for every book")


def _cast(context: Context, pairs: Sequence[str]) -> dict[str, str]:
    """``speaker=Voice name`` pairs as speaker → profile id.

    Raises ``LookupError`` for an unknown voice, ``ValueError`` for a pair
    without ``=``.
    """
    cast: dict[str, str] = {}
    with session_scope(context.database()) as session:  # type: ignore[arg-type]
        for pair in pairs:
            speaker, sep, voice = pair.partition("=")
            if not sep or not speaker.strip() or not voice.strip():
                raise ValueError(f"--cast takes speaker=Voice name, not {pair!r}")
            profile = (
                session.query(VoiceProfile).filter_by(name=voice.strip()).one_or_none()
            )
            if profile is None:
                raise LookupError(
                    f"no voice profile named {voice.strip()!r}. List them with "
                    "`voxforge voices list`."
                )
            cast[speaker.strip().lower()] = profile.id
    return cast


def _describe(record: BookRecord) -> dict[str, object]:
    book = record.book
    return {
        "id": record.id,
        "title": book.title,
        "author": book.author,
        "chapters": [c.title for c in book.chapters],
        "paragraphs": book.paragraph_count,
        "speakers": book.speakers,
        "cast": record.cast,
        "missing_cast": missing_cast(book, record.cast),
        "notes": record.notes,
        "export_path": record.export_path,
    }


def _render(context: Context, book_id: str, wait: bool) -> int:
    reporter = context.reporter
    record = get_book(context.database(), book_id)  # type: ignore[arg-type]
    if record is None:
        reporter.failure(f"no book with id {book_id}", code="not_found")
        return int(ExitCode.NOT_FOUND)
    missing = missing_cast(record.book, record.cast)
    if missing:
        reporter.failure(
            f"no voice for {', '.join(missing)}. Cast them with "
            f"`voxforge books cast {book_id} {missing[0]}=<voice>`.",
            code="policy",
        )
        return int(ExitCode.POLICY)
    store = JobStore(context.database())  # type: ignore[arg-type]
    job_id = enqueue_narrate(store, book_id)
    set_last_job(context.database(), book_id, job_id)  # type: ignore[arg-type]
    data: dict[str, object] = {"book_id": book_id, "job_id": job_id}
    if not wait:
        reporter.success(
            f"Queued the render of {record.book.title!r} (job {job_id[:12]}). "
            f"Follow it with `voxforge jobs show {job_id}`.",
            data,
        )
        return int(ExitCode.OK)
    job = wait_for(store, job_id, on_stage=lambda name: reporter.note(f"… {name}"))
    if job.state is not JobState.SUCCEEDED:
        reporter.failure(
            job.error or f"the render was {job.state.value}", code="failed"
        )
        return int(ExitCode.FAILURE)
    data.update(job.result or {})
    reporter.success(
        f"Audiobook: {data.get('export_path')}\n"
        f"Download it with GET /v1/books/{book_id}/export",
        data,
    )
    return int(ExitCode.OK)


def cmd_narrate(context: Context, args: argparse.Namespace) -> int:
    """Import, cast and render one book."""
    reporter = context.reporter
    try:
        cast = _cast(context, args.cast)
        imported = import_book(Path(args.path))
        book_id = create_book(
            context.database(),  # type: ignore[arg-type]
            context.settings.data_dir,
            imported,
            Path(args.path).name,
            watermark=not args.no_watermark,
            watermark_disabled_reason=args.watermark_reason,
        )
    except LookupError as error:
        reporter.failure(str(error), code="not_found")
        return int(ExitCode.NOT_FOUND)
    except (ImportRefused, ValueError) as error:
        reporter.failure(str(error), code="policy")
        return int(ExitCode.POLICY)
    if cast:
        set_cast(context.database(), book_id, cast)  # type: ignore[arg-type]
    for note in imported.notes:
        reporter.note(f"Import: {note}")
    reporter.note(
        f"Imported {imported.book.title!r}: {len(imported.book.chapters)} "
        f"chapter(s), {imported.book.paragraph_count} paragraph(s) (book {book_id})."
    )
    return _render(context, book_id, args.wait)


def cmd_books(context: Context, args: argparse.Namespace) -> int:
    """List, show, edit, cast or render books."""
    reporter = context.reporter
    db: Any = context.database()
    if args.books_action == "list":
        rows = [_describe(record) for record in list_books(db)]
        lines = [
            f"{r['id']}  {r['title']}  {len(r['chapters'])} chapter(s)"  # type: ignore[arg-type]
            + ("  (needs a cast)" if r["missing_cast"] else "")
            for r in rows
        ]
        reporter.success("\n".join(lines) or "No books yet.", {"books": rows})
        return int(ExitCode.OK)

    if args.books_action == "render":
        return _render(context, args.book_id, args.wait)

    record = get_book(db, args.book_id)
    if record is None:
        reporter.failure(f"no book with id {args.book_id}", code="not_found")
        return int(ExitCode.NOT_FOUND)

    try:
        if args.books_action == "edit":
            text = Path(args.script_path).read_text(encoding="utf-8")
            record = save_script(db, args.book_id, text)
        elif args.books_action == "cast":
            record = set_cast(
                db, args.book_id, {**record.cast, **_cast(context, args.assignments)}
            )
    except (ScriptError, ValueError) as error:
        reporter.failure(str(error), code="policy")
        return int(ExitCode.POLICY)
    except (LookupError, FileNotFoundError) as error:
        reporter.failure(str(error), code="not_found")
        return int(ExitCode.NOT_FOUND)

    if args.books_action == "script":
        reporter.success(record.script.rstrip("\n"), {"script": record.script})
        return int(ExitCode.OK)
    found = _describe(record)
    missing = found["missing_cast"]
    reporter.success(
        f"{found['title']}: {len(found['chapters'])} chapter(s), "  # type: ignore[arg-type]
        f"{found['paragraphs']} paragraph(s); speakers "
        f"{', '.join(found['speakers'])}"  # type: ignore[arg-type]
        + (f"; no voice yet for {', '.join(missing)}" if missing else "")  # type: ignore[arg-type]
        + (f"\nAudiobook: {found['export_path']}" if found["export_path"] else ""),
        found,
    )
    return int(ExitCode.OK)


def cmd_batch(context: Context, args: argparse.Namespace) -> int:
    """Import and render several books."""
    reporter = context.reporter
    db: Any = context.database()
    store = JobStore(db)
    files: list[tuple[str, bytes | ImportRefused]] = []
    for raw in args.paths:
        path = Path(raw)
        if path.is_file():
            files.append((path.name, path.read_bytes()))
        else:
            files.append((path.name, ImportRefused(f"{raw} is not a file")))
    try:
        batch_id = submit_batch(
            db,
            store,
            context.settings.data_dir,
            files,
            cast=_cast(context, args.cast),
            label=args.label,
        )
    except LookupError as error:
        reporter.failure(str(error), code="not_found")
        return int(ExitCode.NOT_FOUND)
    except ValueError as error:
        reporter.failure(str(error), code="policy")
        return int(ExitCode.POLICY)

    status = batch_status(db, store, batch_id)
    if status is None:  # pragma: no cover - written just above
        return int(ExitCode.FAILURE)
    for item in status.items:
        if item.error:
            reporter.warn(f"{item.name}: {item.error}")
    if args.wait:
        for item in status.items:
            if item.job_id is not None:
                reporter.note(f"… {item.name}")
                wait_for(store, item.job_id, on_stage=lambda _name: None)
        status = batch_status(db, store, batch_id) or status
    items = [
        {
            "name": i.name,
            "book_id": i.book_id,
            "job_id": i.job_id,
            "state": i.state,
            "error": i.error,
        }
        for i in status.items
    ]
    lines = [f"{i['name']}: {i['state']}" for i in items]
    reporter.success(
        f"Batch {batch_id} ({status.state}, {status.progress:.0%}):\n"
        + "\n".join(lines),
        {"batch_id": batch_id, "state": status.state, "items": items},
    )
    ok = status.state != "failed"
    return int(ExitCode.OK if ok else ExitCode.FAILURE)
