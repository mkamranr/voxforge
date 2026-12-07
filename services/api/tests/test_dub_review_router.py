"""Contract tests for M7's review routes: direction, speakers, preview, staleness."""

from __future__ import annotations

import json
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine as DbEngine
from sqlalchemy import select

from voxforge_core.config import Settings
from voxforge_core.consent import ConsentClass
from voxforge_core.db.base import create_database_engine, session_scope
from voxforge_core.db.dubs import Dub, DubSegment
from voxforge_core.db.models import VoiceProfile


@pytest.fixture
def db(client: TestClient, settings: Settings) -> DbEngine:
    return create_database_engine(settings.database_path)


@pytest.fixture
def voice(db: DbEngine) -> str:
    with session_scope(db) as session:
        row = VoiceProfile(
            name="Narrator",
            engine_id="piper",
            engine_voice_id="en_US-lessac-medium",
            consent_class=ConsentClass.LICENSED,
            consent_reference="test corpus",
        )
        session.add(row)
        session.flush()
        return row.id


@pytest.fixture
def dubbed(seeded_segment: str, db: DbEngine, settings: Settings, voice: str) -> str:
    """The seeded project, as if its first dub had finished: a voice and a track."""
    track = settings.data_dir / "dubs" / seeded_segment / "voice.wav"
    track.parent.mkdir(parents=True)
    track.write_bytes(b"RIFF" + b"\0" * 4096)
    with session_scope(db) as session:
        row = session.get(Dub, seeded_segment)
        assert row is not None
        row.voice_profile_id = voice
        row.track_path = str(track)
        row.track_version = 3
    return seeded_segment


class TestDirection:
    def test_a_note_is_compiled_and_shown_with_what_applied(
        self, client: TestClient, seeded_segment: str
    ) -> None:
        response = client.patch(
            f"/v1/dubs/{seeded_segment}/segments/0",
            json={"direction": "a bit slower, sarcastic"},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["direction"] == "a bit slower, sarcastic"
        compiled = body["direction_compiled"]
        assert compiled["compiler"] == "rules"
        assert compiled["applied"] == ["a bit slower"]
        assert compiled["ignored"] == ["sarcastic"]
        assert compiled["length_scale"] == pytest.approx(1.075)

    def test_an_empty_note_clears_it(
        self, client: TestClient, seeded_segment: str
    ) -> None:
        url = f"/v1/dubs/{seeded_segment}/segments/0"
        client.patch(url, json={"direction": "slower"})
        body = client.patch(url, json={"direction": ""}).json()
        assert body["direction"] is None
        assert body["direction_compiled"] is None

    def test_an_edit_with_nothing_in_it_is_refused(
        self, client: TestClient, seeded_segment: str
    ) -> None:
        response = client.patch(f"/v1/dubs/{seeded_segment}/segments/0", json={})
        assert response.status_code == 422


class TestRedubQueueing:
    def test_before_the_first_dub_finishes_nothing_is_queued(
        self, client: TestClient, seeded_segment: str
    ) -> None:
        body = client.patch(
            f"/v1/dubs/{seeded_segment}/segments/0", json={"adapted_text": "Neu."}
        ).json()
        assert body["redub_job_id"] is None

    def test_after_it_an_edit_queues_one_redub_and_joins_it(
        self, client: TestClient, dubbed: str
    ) -> None:
        url = f"/v1/dubs/{dubbed}/segments/0"
        first = client.patch(url, json={"adapted_text": "Neu."}).json()
        second = client.patch(url, json={"direction": "calm"}).json()

        assert first["redub_job_id"] is not None
        assert second["redub_job_id"] == first["redub_job_id"]
        job = client.get(f"/v1/jobs/{first['redub_job_id']}").json()
        assert job["kind"] == "redub"
        project = client.get(f"/v1/dubs/{dubbed}").json()
        assert project["redub_pending"] is True
        assert project["track_version"] == 3


class TestSpeakers:
    def test_a_line_can_be_relabelled(self, client: TestClient, dubbed: str) -> None:
        client.patch(f"/v1/dubs/{dubbed}/segments/0", json={"speaker": "narrator"})
        speakers = client.get(f"/v1/dubs/{dubbed}").json()["speakers"]
        assert speakers == [
            {
                "speaker": "narrator",
                "voice_profile_id": None,
                "line_count": 1,
                "speech_seconds": 2.5,
                "sample_start_seconds": 0.0,
                "sample_end_seconds": 2.5,
            }
        ]

    def test_a_speaker_gets_a_voice_and_a_redub(
        self, client: TestClient, dubbed: str, voice: str
    ) -> None:
        response = client.put(
            f"/v1/dubs/{dubbed}/speakers/speaker-1", json={"voice_profile_id": voice}
        )
        assert response.status_code == 202, response.text
        assert response.json()["redub_job_id"]
        speakers = client.get(f"/v1/dubs/{dubbed}").json()["speakers"]
        assert speakers[0]["voice_profile_id"] == voice

        client.put(
            f"/v1/dubs/{dubbed}/speakers/speaker-1", json={"voice_profile_id": None}
        )
        speakers = client.get(f"/v1/dubs/{dubbed}").json()["speakers"]
        assert speakers[0]["voice_profile_id"] is None

    def test_an_unknown_voice_is_404(self, client: TestClient, dubbed: str) -> None:
        response = client.put(
            f"/v1/dubs/{dubbed}/speakers/speaker-1", json={"voice_profile_id": "nope"}
        )
        assert response.status_code == 404


class TestPreview:
    def test_no_track_yet_is_404(self, client: TestClient, seeded_segment: str) -> None:
        assert client.get(f"/v1/dubs/{seeded_segment}/preview").status_code == 404

    def test_serves_the_track_with_its_version(
        self, client: TestClient, dubbed: str
    ) -> None:
        response = client.get(f"/v1/dubs/{dubbed}/preview")
        assert response.status_code == 200
        assert response.headers["x-track-version"] == "3"
        assert response.headers["content-type"] == "audio/wav"

    def test_answers_a_range_request(self, client: TestClient, dubbed: str) -> None:
        response = client.get(
            f"/v1/dubs/{dubbed}/preview", headers={"Range": "bytes=0-3"}
        )
        assert response.status_code == 206
        assert response.content == b"RIFF"

    def test_never_serves_outside_the_dubs_folder(
        self, client: TestClient, dubbed: str, db: DbEngine, tmp_path: Path
    ) -> None:
        elsewhere = tmp_path / "secret.wav"
        elsewhere.write_bytes(b"RIFF")
        with session_scope(db) as session:
            row = session.get(Dub, dubbed)
            assert row is not None
            row.track_path = str(elsewhere)
        assert client.get(f"/v1/dubs/{dubbed}/preview").status_code == 404


def test_a_stale_download_says_so(
    client: TestClient, dubbed: str, db: DbEngine, settings: Settings
) -> None:
    output = settings.exports_dir / dubbed / "clip.de.mp4"
    output.parent.mkdir(parents=True)
    output.write_bytes(b"ftyp")
    with session_scope(db) as session:
        row = session.get(Dub, dubbed)
        assert row is not None
        row.output_path = str(output)
        row.export_stale = True

    response = client.get(f"/v1/dubs/{dubbed}/output")

    assert response.status_code == 200
    assert response.headers["x-export-stale"] == "true"
    assert client.get(f"/v1/dubs/{dubbed}").json()["export_stale"] is True


class TestSpeakerMerge:
    """M8: one person found as two, fixed in one request."""

    @pytest.fixture
    def two_speakers(self, dubbed: str, db: DbEngine) -> str:
        with session_scope(db) as session:
            first = session.scalar(
                select(DubSegment).where(DubSegment.dub_id == dubbed)
            )
            assert first is not None
            session.add(
                DubSegment(
                    dub_id=dubbed,
                    index=1,
                    start_seconds=first.end_seconds,
                    end_seconds=first.end_seconds + 4.0,
                    source_text="And then a second voice.",
                    content_address="1" * 64,
                    speaker="speaker-2",
                )
            )
        return dubbed

    def test_speakers_come_with_speech_time_and_a_sample(
        self, client: TestClient, two_speakers: str
    ) -> None:
        speakers = client.get(f"/v1/dubs/{two_speakers}").json()["speakers"]
        assert [s["speaker"] for s in speakers] == ["speaker-1", "speaker-2"]
        second = speakers[1]
        assert second["speech_seconds"] == pytest.approx(4.0)
        assert second["sample_end_seconds"] - second["sample_start_seconds"] == (
            pytest.approx(4.0)
        )

    def test_a_merge_relabels_and_queues_a_redub(
        self, client: TestClient, two_speakers: str
    ) -> None:
        response = client.post(
            f"/v1/dubs/{two_speakers}/speakers/speaker-2/merge",
            json={"into": "speaker-1"},
        )
        assert response.status_code == 202, response.text
        assert response.json()["lines_moved"] == 1
        assert response.json()["redub_job_id"] is not None
        speakers = client.get(f"/v1/dubs/{two_speakers}").json()["speakers"]
        assert [(s["speaker"], s["line_count"]) for s in speakers] == [("speaker-1", 2)]

    def test_merging_into_themselves_is_422(
        self, client: TestClient, two_speakers: str
    ) -> None:
        response = client.post(
            f"/v1/dubs/{two_speakers}/speakers/speaker-2/merge",
            json={"into": "speaker-2"},
        )
        assert response.status_code == 422

    def test_merging_a_speaker_with_no_lines_is_404(
        self, client: TestClient, two_speakers: str
    ) -> None:
        response = client.post(
            f"/v1/dubs/{two_speakers}/speakers/speaker-7/merge",
            json={"into": "speaker-1"},
        )
        assert response.status_code == 404


class TestSpeakerSample:
    """M8: hear who a speaker is, from the original audio."""

    def test_serves_the_longest_line_as_wav(
        self, client: TestClient, dubbed: str, db: DbEngine, tmp_path: Path
    ) -> None:
        audio = tmp_path / "audio.wav"
        with wave.open(str(audio), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(16_000)
            handle.writeframes(b"\0\0" * 16_000 * 10)
        with session_scope(db) as session:
            row = session.get(Dub, dubbed)
            assert row is not None
            row.diarization = json.dumps({"audio_path": str(audio)})

        response = client.get(f"/v1/dubs/{dubbed}/speakers/speaker-1/sample")

        assert response.status_code == 200, response.text
        assert response.headers["content-type"] == "audio/wav"
        assert response.content[:4] == b"RIFF"

    def test_without_recorded_audio_it_is_404(
        self, client: TestClient, dubbed: str
    ) -> None:
        response = client.get(f"/v1/dubs/{dubbed}/speakers/speaker-1/sample")
        assert response.status_code == 404
        assert "no longer available" in response.json()["detail"]
