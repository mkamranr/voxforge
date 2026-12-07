"""The voice pool, the diarization record, and speakers derived from lines."""

from __future__ import annotations

import io
import json
import wave
from pathlib import Path

import pytest
from sqlalchemy import Engine as DbEngine

from voxforge_core.db import session_scope
from voxforge_core.db.dubs import Dub, DubSegment, DubSpeaker
from voxforge_core.db.models import ConsentClass, VoiceProfile
from voxforge_core.dubbing.speaker_store import (
    SAMPLE_MAX_S,
    assign_voice_pool,
    pool_of,
    record_diarization,
    speaker_sample,
    speaker_summaries,
)
from voxforge_core.jobs.kinds.dub.projects import DubOrder, start_dub
from voxforge_core.jobs.store import JobStore


def _voice(db: DbEngine, name: str) -> str:
    with session_scope(db) as session:
        record = VoiceProfile(
            name=name,
            engine_id="piper",
            engine_voice_id="en_US-lessac-medium",
            consent_class=ConsentClass.SYNTHETIC,
        )
        session.add(record)
        session.flush()
        return record.id


def _dub(db: DbEngine, voice: str | None = None, pool: list[str] | None = None) -> str:
    with session_scope(db) as session:
        dub = Dub(
            source_path="/videos/talk.mp4",
            source_label="talk.mp4",
            target_language="de",
            voice_profile_id=voice,
            voice_pool=json.dumps(pool) if pool else None,
        )
        session.add(dub)
        session.flush()
        return dub.id


def _rows(db: DbEngine, dub_id: str) -> dict[str, str]:
    with session_scope(db) as session:
        return {
            r.speaker: r.voice_profile_id
            for r in session.query(DubSpeaker).filter(DubSpeaker.dub_id == dub_id)
        }


class TestVoicePool:
    def test_voices_go_round_robin_by_first_appearance(self, db: DbEngine) -> None:
        a, b = _voice(db, "A"), _voice(db, "B")
        dub_id = _dub(db, voice=a, pool=[a, b])

        written = assign_voice_pool(
            db, dub_id, ["speaker-1", "speaker-2", "speaker-3", "speaker-4"]
        )

        # speaker-1 and speaker-3 get A, the dub's own voice: no row needed.
        assert written == {"speaker-2": b, "speaker-4": b}
        assert _rows(db, dub_id) == written

    def test_an_existing_choice_is_never_overwritten(self, db: DbEngine) -> None:
        a, b, c = _voice(db, "A"), _voice(db, "B"), _voice(db, "C")
        dub_id = _dub(db, voice=a, pool=[a, b])
        with session_scope(db) as session:
            session.add(
                DubSpeaker(dub_id=dub_id, speaker="speaker-2", voice_profile_id=c)
            )

        assign_voice_pool(db, dub_id, ["speaker-1", "speaker-2"])

        assert _rows(db, dub_id) == {"speaker-2": c}

    def test_no_pool_writes_nothing(self, db: DbEngine) -> None:
        dub_id = _dub(db, voice=_voice(db, "A"))
        assert assign_voice_pool(db, dub_id, ["speaker-1", "speaker-2"]) == {}

    @pytest.mark.parametrize("raw", [None, "", "not json", '{"a": 1}'])
    def test_a_junk_pool_reads_as_empty(self, raw: str | None) -> None:
        assert pool_of(raw) == []


class TestOrdering:
    def test_the_first_pool_voice_becomes_the_dubs_voice(
        self, db: DbEngine, tmp_path: Path
    ) -> None:
        a, b = _voice(db, "A"), _voice(db, "B")
        source = tmp_path / "talk.mp4"
        source.write_bytes(b"\0")

        dub_id, job_id = start_dub(
            db,
            JobStore(db),
            DubOrder(source=source, target_language="de", voice_pool=(a, b)),
        )

        with session_scope(db) as session:
            dub = session.get(Dub, dub_id)
            assert dub is not None
            assert dub.voice_profile_id == a
            assert pool_of(dub.voice_pool) == [a, b]
            assert dub.speakers_requested == "auto"
        job = JobStore(db).get(job_id)
        assert job is not None
        assert job.request["voice_profile_id"] == a

    def test_an_unknown_pool_voice_is_refused_before_anything_is_written(
        self, db: DbEngine, tmp_path: Path
    ) -> None:
        source = tmp_path / "talk.mp4"
        source.write_bytes(b"\0")
        order = DubOrder(source=source, target_language="de", voice_pool=("nope",))

        with pytest.raises(LookupError, match="nope"):
            start_dub(db, JobStore(db), order)
        with session_scope(db) as session:
            assert session.query(Dub).count() == 0

    @pytest.mark.parametrize("bad", [0, 21, "lots"])
    def test_a_malformed_count_is_refused_at_order_time(
        self, db: DbEngine, tmp_path: Path, bad: object
    ) -> None:
        source = tmp_path / "talk.mp4"
        source.write_bytes(b"\0")
        order = DubOrder(source=source, target_language="de", speakers=bad)  # type: ignore[arg-type]

        with pytest.raises(ValueError, match="speakers must be"):
            start_dub(db, JobStore(db), order)


class TestSummaries:
    def test_speech_time_and_the_longest_line_per_speaker(self, db: DbEngine) -> None:
        a, b = _voice(db, "A"), _voice(db, "B")
        dub_id = _dub(db, voice=a)
        lines = [
            (0, 0.0, 2.0, "speaker-1"),
            (1, 2.0, 7.0, "speaker-2"),
            (2, 7.0, 10.0, "speaker-1"),
            (3, 10.0, 11.0, "speaker-2"),
        ]
        with session_scope(db) as session:
            for index, start, end, speaker in lines:
                session.add(
                    DubSegment(
                        dub_id=dub_id,
                        index=index,
                        start_seconds=start,
                        end_seconds=end,
                        source_text=f"line {index}",
                        content_address=f"{index:064d}",
                        speaker=speaker,
                    )
                )
            session.add(
                DubSpeaker(dub_id=dub_id, speaker="speaker-2", voice_profile_id=b)
            )

        got = speaker_summaries(db, dub_id)

        assert [(s.speaker, s.lines, s.speech_s) for s in got] == [
            ("speaker-1", 2, 5.0),
            ("speaker-2", 2, 6.0),
        ]
        assert (got[0].sample_start_s, got[0].sample_end_s) == (7.0, 10.0)
        assert (got[1].sample_start_s, got[1].sample_end_s) == (2.0, 7.0)
        # None is the dub's own voice, as M7's API has always reported it.
        assert [s.voice_profile_id for s in got] == [None, b]

    def test_a_voiced_speaker_with_no_lines_is_listed_last(self, db: DbEngine) -> None:
        b = _voice(db, "B")
        dub_id = _dub(db, voice=_voice(db, "A"))
        with session_scope(db) as session:
            session.add(
                DubSpeaker(dub_id=dub_id, speaker="speaker-9", voice_profile_id=b)
            )

        got = speaker_summaries(db, dub_id)

        assert [(s.speaker, s.lines, s.sample_start_s) for s in got] == [
            ("speaker-9", 0, None)
        ]

    def test_an_unknown_dub_is_a_lookup_error(self, db: DbEngine) -> None:
        with pytest.raises(LookupError):
            speaker_summaries(db, "missing")


def test_the_diarization_record_is_json_on_the_dub(db: DbEngine) -> None:
    dub_id = _dub(db)
    record_diarization(db, dub_id, {"found": 3, "model": "m"})
    with session_scope(db) as session:
        dub = session.get(Dub, dub_id)
        assert dub is not None
        assert json.loads(dub.diarization or "") == {"found": 3, "model": "m"}


class TestSample:
    def _audio(self, path: Path, seconds: float) -> Path:
        # Each second holds its own constant value, so a slice says where it
        # came from.
        rate = 16_000
        frames = b"".join(
            int(second * 1000).to_bytes(2, "little", signed=True) * rate
            for second in range(int(seconds))
        )
        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(rate)
            handle.writeframes(frames)
        return path

    def _project(self, db: DbEngine, audio: Path | None, length_s: float) -> str:
        dub_id = _dub(db)
        with session_scope(db) as session:
            dub = session.get(Dub, dub_id)
            assert dub is not None
            if audio is not None:
                dub.diarization = json.dumps({"audio_path": str(audio)})
            session.add(
                DubSegment(
                    dub_id=dub_id,
                    index=0,
                    start_seconds=3.0,
                    end_seconds=3.0 + length_s,
                    source_text="hello",
                    content_address="0" * 64,
                    speaker="speaker-1",
                )
            )
        return dub_id

    def _read(self, body: bytes) -> tuple[int, bytes]:
        with wave.open(io.BytesIO(body), "rb") as handle:
            return handle.getnframes(), handle.readframes(1)

    def test_the_longest_line_is_cut_from_the_analysed_audio(
        self, db: DbEngine, tmp_path: Path
    ) -> None:
        dub_id = self._project(db, self._audio(tmp_path / "a.wav", 20), 2.0)

        frames, first = self._read(speaker_sample(db, dub_id, "speaker-1"))

        assert frames == 2 * 16_000
        assert first == (3000).to_bytes(2, "little", signed=True)

    def test_a_long_line_is_capped(self, db: DbEngine, tmp_path: Path) -> None:
        dub_id = self._project(db, self._audio(tmp_path / "a.wav", 20), 15.0)
        frames, _ = self._read(speaker_sample(db, dub_id, "speaker-1"))
        assert frames == int(SAMPLE_MAX_S * 16_000)

    def test_missing_audio_says_so(self, db: DbEngine, tmp_path: Path) -> None:
        dub_id = self._project(db, tmp_path / "gone.wav", 2.0)
        with pytest.raises(LookupError, match="no longer available"):
            speaker_sample(db, dub_id, "speaker-1")

    def test_an_unknown_speaker_says_so(self, db: DbEngine, tmp_path: Path) -> None:
        dub_id = self._project(db, self._audio(tmp_path / "a.wav", 20), 2.0)
        with pytest.raises(LookupError, match="speaker-4"):
            speaker_sample(db, dub_id, "speaker-4")
