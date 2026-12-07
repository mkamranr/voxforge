"""Books in the database (ADR-026)."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import Engine as DbEngine

from voxforge_core.config import Settings
from voxforge_core.longform.book import Paragraph, make_book
from voxforge_core.longform.importers import Imported
from voxforge_core.longform.script import ScriptError
from voxforge_core.longform.store import (
    create_book,
    delete_book,
    get_book,
    list_books,
    missing_cast,
    record_export,
    save_script,
    set_cast,
)

BOOK = make_book("Tales", "Bo", [("One", [Paragraph("Hi."), Paragraph("Yo.", "ann")])])


def _create(db: DbEngine, settings: Settings, **kwargs: object) -> str:
    imported = Imported(BOOK, "epub", b"\x89PNG", ".png", ["skipped 1 page(s)"])
    return create_book(db, settings.data_dir, imported, "tales.epub", **kwargs)  # type: ignore[arg-type]


def test_create_and_read(db: DbEngine, settings: Settings) -> None:
    book_id = _create(db, settings)
    record = get_book(db, book_id)
    assert record is not None
    assert record.book == BOOK
    assert (record.source_kind, record.source_label) == ("epub", "tales.epub")
    assert record.notes == ["skipped 1 page(s)"]
    assert record.cover_path is not None
    assert Path(record.cover_path).read_bytes() == b"\x89PNG"
    assert record.watermark is True
    assert [b.id for b in list_books(db)] == [book_id]
    assert get_book(db, "missing") is None


def test_watermark_off_needs_a_reason(db: DbEngine, settings: Settings) -> None:
    with pytest.raises(ValueError, match="explicit reason"):
        _create(db, settings, watermark=False)
    book_id = _create(db, settings, watermark=False, watermark_disabled_reason="  QA  ")
    record = get_book(db, book_id)
    assert record is not None
    assert (record.watermark, record.watermark_disabled_reason) == (False, "QA")


def test_save_script_is_canonical_and_refuses_bad_scripts(
    db: DbEngine, settings: Settings
) -> None:
    book_id = _create(db, settings)
    saved = save_script(
        db, book_id, "---\ntitle: New\n---\n\n# C\n\nline one\nline two\n"
    )
    assert saved.book.title == "New"
    assert "line one line two" in saved.script
    with pytest.raises(ScriptError):
        save_script(db, book_id, "@ broken")
    record = get_book(db, book_id)
    assert record is not None and record.book.title == "New"
    with pytest.raises(LookupError):
        save_script(db, "missing", "x")


def test_cast(db: DbEngine, settings: Settings, profile: str) -> None:
    book_id = _create(db, settings)
    record = set_cast(db, book_id, {" Narrator ": profile})
    assert record.cast == {"narrator": profile}
    assert missing_cast(record.book, record.cast) == ["ann"]
    with pytest.raises(ValueError, match="not a speaker name"):
        set_cast(db, book_id, {"bad name": profile})
    with pytest.raises(ValueError, match="no voice profile"):
        set_cast(db, book_id, {"ann": "nope"})
    with pytest.raises(LookupError):
        set_cast(db, "missing", {})


def test_record_export_and_delete(db: DbEngine, settings: Settings) -> None:
    book_id = _create(db, settings)
    folder = settings.data_dir / "books" / book_id
    record_export(db, book_id, folder / "x.m4b", "abc")
    record = get_book(db, book_id)
    assert record is not None and record.export_address == "abc"
    assert folder.is_dir()
    assert delete_book(db, settings.data_dir, book_id) is True
    assert not folder.exists()
    assert delete_book(db, settings.data_dir, book_id) is False
