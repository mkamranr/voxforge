"""The dubbing schema: a project and its segments.

Segments are rows here rather than a JSON blob, which is the change the
Transcript model's docstring anticipated for M5. The reason is gap G1: M6's
incremental re-dub regenerates one segment by looking it up by content address,
and an address you cannot index is not an address.
"""

from __future__ import annotations

import pytest
from sqlalchemy import Engine as DbEngine
from sqlalchemy.exc import IntegrityError

from voxforge_core.db import session_scope
from voxforge_core.db.models import Dub, DubSegment


def _dub(**overrides: object) -> Dub:
    fields: dict[str, object] = {
        "source_path": "/videos/clip.mp4",
        "source_label": "clip.mp4",
        "source_language": "en",
        "target_language": "de",
        "duration_seconds": 600.0,
    }
    fields.update(overrides)
    return Dub(**fields)  # type: ignore[arg-type]


def _segment(dub_id: str, index: int = 0, **overrides: object) -> DubSegment:
    fields: dict[str, object] = {
        "dub_id": dub_id,
        "index": index,
        "start_seconds": 0.0,
        "end_seconds": 2.5,
        "source_text": "Hello there.",
        "content_address": f"addr-{index}",
    }
    fields.update(overrides)
    return DubSegment(**fields)  # type: ignore[arg-type]


class TestDub:
    def test_round_trips(self, db: DbEngine) -> None:
        with session_scope(db) as session:
            session.add(_dub())
            session.flush()

        with session_scope(db) as session:
            stored = session.query(Dub).one()
            assert stored.target_language == "de"
            assert stored.created_at is not None

    def test_separation_is_off_by_default(self, db: DbEngine) -> None:
        """ADR-019's amendment: the measured cost put it outside the default."""
        with session_scope(db) as session:
            session.add(_dub())
            session.flush()
            assert session.query(Dub).one().separate is False

    def test_the_bed_level_defaults_to_full(self, db: DbEngine) -> None:
        """Default the bed to its original level.

        Wet/dry of 1.0 is what §3 asks for when separation is on.
        """
        with session_scope(db) as session:
            session.add(_dub())
            session.flush()
            assert session.query(Dub).one().bed_level == 1.0

    @pytest.mark.parametrize("level", [-0.1, 1.1])
    def test_rejects_a_bed_level_outside_zero_to_one(
        self, db: DbEngine, level: float
    ) -> None:
        with pytest.raises(IntegrityError), session_scope(db) as session:
            session.add(_dub(bed_level=level))

    def test_rejects_a_non_positive_duration(self, db: DbEngine) -> None:
        with pytest.raises(IntegrityError), session_scope(db) as session:
            session.add(_dub(duration_seconds=0.0))


class TestDubSegment:
    def test_round_trips(self, db: DbEngine) -> None:
        with session_scope(db) as session:
            dub = _dub()
            session.add(dub)
            session.flush()
            session.add(_segment(dub.id))

        with session_scope(db) as session:
            assert session.query(DubSegment).one().source_text == "Hello there."

    def test_carries_a_speaker_defaulted_to_one(self, db: DbEngine) -> None:
        """ADR-019: present from M5 so M6's diarization migrates no projects."""
        with session_scope(db) as session:
            dub = _dub()
            session.add(dub)
            session.flush()
            session.add(_segment(dub.id))
            session.flush()
            assert session.query(DubSegment).one().speaker

    def test_is_not_marked_edited_until_someone_edits_it(self, db: DbEngine) -> None:
        with session_scope(db) as session:
            dub = _dub()
            session.add(dub)
            session.flush()
            session.add(_segment(dub.id))
            session.flush()
            assert session.query(DubSegment).one().edited is False

    def test_two_segments_cannot_share_an_index(self, db: DbEngine) -> None:
        """Keep index unique within a dub.

        Order is a segment's identity, and a duplicate makes the timeline
        ambiguous and the review UI non-deterministic.
        """
        with pytest.raises(IntegrityError), session_scope(db) as session:
            dub = _dub()
            session.add(dub)
            session.flush()
            session.add(_segment(dub.id, index=0))
            session.add(_segment(dub.id, index=0))

    def test_the_same_index_in_two_dubs_is_fine(self, db: DbEngine) -> None:
        with session_scope(db) as session:
            first, second = _dub(), _dub(target_language="fr")
            session.add_all([first, second])
            session.flush()
            session.add_all([_segment(first.id), _segment(second.id)])

        with session_scope(db) as session:
            assert session.query(DubSegment).count() == 2

    def test_rejects_an_end_before_its_start(self, db: DbEngine) -> None:
        with pytest.raises(IntegrityError), session_scope(db) as session:
            dub = _dub()
            session.add(dub)
            session.flush()
            session.add(_segment(dub.id, start_seconds=5.0, end_seconds=1.0))

    def test_deleting_a_dub_takes_its_segments(self, db: DbEngine) -> None:
        """Orphaned segments would accumulate invisibly and skew every count."""
        with session_scope(db) as session:
            dub = _dub()
            session.add(dub)
            session.flush()
            session.add(_segment(dub.id))

        with session_scope(db) as session:
            session.delete(session.query(Dub).one())

        with session_scope(db) as session:
            assert session.query(DubSegment).count() == 0
