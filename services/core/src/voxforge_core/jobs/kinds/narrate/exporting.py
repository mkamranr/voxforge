"""Stage 4 of ``narrate``: the ``.m4b`` and its provenance (ADR-026).

The export is addressed by its chapters, metadata and cover. A render that
changed nothing reuses the file it made last time, so re-running an unchanged
book costs a plan and a few file checks, not an hour-long encode.

The provenance manifest is M2's, written for the narrator's voice, with a
``cast`` section added naming every voice in the book and its consent
record: a book spoken by four profiles has four consent records behind it.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from voxforge_core.audio import provenance, watermark
from voxforge_core.consent import ConsentClass
from voxforge_core.db.base import session_scope
from voxforge_core.db.models import VoiceProfile
from voxforge_core.jobs.definitions import JobContext
from voxforge_core.jobs.kinds.narrate.common import NarrateServices, work_dir
from voxforge_core.longform.assembly import BOOK_SAMPLE_RATE_HZ, ffmetadata
from voxforge_core.longform.book import NARRATOR
from voxforge_core.longform.store import get_book, record_export
from voxforge_core.media.audiobook import (
    AUDIOBOOK_BITRATE,
    AUDIOBOOK_LOUDNESS,
    concat_list,
)
from voxforge_core.synthesis import APPLICATION_VERSION

__all__ = ["export", "export_address", "slug"]

_SCHEME = 1


def slug(title: str) -> str:
    """A file-name-safe form of ``title``: letters, digits and dashes."""
    cleaned = re.sub(r"[^\w]+", "-", title, flags=re.UNICODE).strip("-_").lower()
    return cleaned[:60] or "book"


def _file_hash(path: str | None) -> str | None:
    if not path or not Path(path).is_file():
        return None
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def export_address(previous: Mapping[str, Any]) -> str:
    """What the ``.m4b`` depends on."""
    payload = json.dumps(
        {
            "v": _SCHEME,
            "chapters": [[c["title"], c["address"]] for c in previous["chapters"]],
            "title": previous["title"],
            "author": previous["author"],
            "cover": _file_hash(previous.get("cover_path")),
            "bitrate": AUDIOBOOK_BITRATE,
            "loudness": list(AUDIOBOOK_LOUDNESS),
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _manifest(
    services: NarrateServices, output: Path, previous: Mapping[str, Any], seconds: float
) -> Path:
    cast: dict[str, dict[str, Any]] = dict(previous["cast"])
    consents: dict[str, dict[str, Any]] = {}
    with session_scope(services.db) as session:
        for speaker, voice in cast.items():
            profile = session.get(VoiceProfile, str(voice["profile_id"]))
            if profile is None:
                raise LookupError(
                    f"the voice for {speaker} was deleted during the render, so "
                    "its consent cannot be recorded in the provenance"
                )
            consents[speaker] = {
                **voice,
                "name": profile.name,
                "consent_class": profile.consent_class.value,
                "consent_reference": profile.consent_reference,
            }
    narrator = consents[NARRATOR]
    reason = None if previous["mark"] else previous.get("watermark_disabled_reason")
    path = provenance.write_manifest(
        output,
        provenance.ProvenanceManifest(
            engine_id=str(narrator["engine_id"]),
            engine_voice_id=str(narrator["engine_voice_id"]),
            model_hash=str(narrator["model_sha256"]),
            consent_class=ConsentClass(narrator["consent_class"]),
            consent_reference=narrator["consent_reference"],
            watermark_scheme=None if reason else watermark.SCHEME,
            watermark_disabled_reason=reason,
            created_at=datetime.now(UTC),
            sample_rate=BOOK_SAMPLE_RATE_HZ,
            duration_seconds=seconds,
            application_version=APPLICATION_VERSION,
        ),
    )
    document = json.loads(path.read_text(encoding="utf-8"))
    document["cast"] = consents
    # Where each chapter starts in the file, so a player can seek to it.
    starts: list[float] = []
    elapsed = 0
    for chapter in previous["chapters"]:
        starts.append(round(elapsed / BOOK_SAMPLE_RATE_HZ, 3))
        elapsed += int(chapter["frames"])
    document["book"] = {
        "title": previous["title"],
        "author": previous["author"],
        "chapters": [c["title"] for c in previous["chapters"]],
        "chapter_starts": starts,
    }
    path.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", "utf-8")
    return path


def export(
    services: NarrateServices, context: JobContext, previous: Mapping[str, Any]
) -> dict[str, Any]:
    """Encode the ``.m4b`` unless the last export has the same address."""
    book_id = str(previous["book_id"])
    address = export_address(previous)
    frames = sum(int(c["frames"]) for c in previous["chapters"])
    seconds = frames / BOOK_SAMPLE_RATE_HZ
    record = get_book(services.db, book_id)
    if record is None:
        raise LookupError(f"book {book_id} was deleted during the render")

    folder = work_dir(context) / "export"
    destination = folder / f"{slug(str(previous['title']))}-{address[:12]}.m4b"
    reused = record.export_address == address and destination.is_file()
    if not reused:
        folder.mkdir(parents=True, exist_ok=True)
        listing = folder / ".chapters.ffconcat"
        listing.write_text(
            concat_list([Path(c["path"]) for c in previous["chapters"]]), "utf-8"
        )
        metadata = folder / ".metadata.txt"
        metadata.write_text(
            ffmetadata(
                str(previous["title"]),
                str(previous["author"]),
                [(str(c["title"]), int(c["frames"])) for c in previous["chapters"]],
            ),
            "utf-8",
        )
        cover_path = previous.get("cover_path")
        cover = Path(cover_path) if cover_path and Path(cover_path).is_file() else None
        services.media.encode_audiobook(
            listing,
            metadata,
            destination,
            cover=cover,
            should_stop=context.is_cancelled,
        )
        listing.unlink(missing_ok=True)
        metadata.unlink(missing_ok=True)
        # ffmpeg drops a cover it cannot parse and still succeeds. Say so,
        # rather than let a missing cover pass unnoticed.
        if cover is not None and not services.media.probe(destination).has_video:
            context.log(
                f"the cover {cover.name} could not be read and was left out",
                level="warning",
            )
        # Older exports of this book are superseded; keep one.
        for old in folder.glob("*.m4b*"):
            if not old.name.startswith(destination.name):
                old.unlink(missing_ok=True)

    manifest = _manifest(services, destination, previous, seconds)
    record_export(services.db, book_id, destination, address)
    context.log("reused the previous export" if reused else f"wrote {destination.name}")
    return {
        "book_id": book_id,
        "export_path": str(destination),
        "manifest_path": str(manifest),
        "duration_seconds": round(seconds, 3),
        "chapters": len(previous["chapters"]),
        "spoken": previous.get("spoken"),
        "written": previous.get("written"),
        "reused": reused,
    }
