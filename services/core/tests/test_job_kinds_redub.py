"""The ``redub`` job: an edit rebuilds its line and nothing else (ADR-023)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from redub_support import DURATION_S, Project, dubbed_project
from sqlalchemy import Engine as DbEngine

from voxforge_core.audio import watermark
from voxforge_core.audio.wav import read_wav
from voxforge_core.config import Settings
from voxforge_core.db import session_scope
from voxforge_core.db.dubs import DubSpeaker
from voxforge_core.db.models import VoiceProfile
from voxforge_core.dubbing.timeline import Line, layout, write_timeline
from voxforge_core.jobs.kinds.dub.queueing import (
    EXPORT_KIND,
    REDUB_KIND,
    REDUB_STAGES,
    enqueue_export,
    enqueue_redub,
)
from voxforge_core.jobs.kinds.dub.review import merge_speaker
from voxforge_core.jobs.records import StageSpec
from voxforge_core.jobs.state import JobState
from voxforge_core.media.ffmpeg import DUB_SAMPLE_RATE_HZ
from voxforge_core.synthesis import SynthesisService
from voxforge_worker.loop import WorkerLoop


@pytest.fixture
def project(
    db: DbEngine,
    settings: Settings,
    service: SynthesisService,
    tmp_path: Path,
    profile: str,
) -> Project:
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"\0" * 2048)
    return dubbed_project(db, settings, service, source, profile)


def _redub(project: Project) -> dict[str, object]:
    enqueue_redub(project.store, project.dub_id)
    ran = project.drain()
    (redub,) = [job for job in ran if job.kind == REDUB_KIND]
    assert redub.state is JobState.SUCCEEDED, redub.error
    assert redub.result is not None
    return dict(redub.result)


def _fresh_build_matches(project: Project, tmp_path: Path) -> None:
    """The patched track is byte-identical to building it from scratch."""
    lines = [
        Line(
            s.index,
            Path(str(s.fitted_path)),
            s.start_seconds,
            int(s.placed_frames or 0),
        )
        for s in project.segments()
        if s.fitted_path
    ]
    slots = layout(lines, DUB_SAMPLE_RATE_HZ)
    assert {s.line.index: s.frame for s in slots} == {
        s.index: s.placed_frame for s in project.segments() if s.fitted_path
    }
    fresh = tmp_path / "fresh.wav"
    write_timeline(
        fresh, slots, total_s=DURATION_S, sample_rate=DUB_SAMPLE_RATE_HZ, mark=True
    )
    track = Path(str(project.dub().track_path))
    assert track.read_bytes() == fresh.read_bytes()


def test_an_edit_respeaks_one_line_and_patches_the_track(
    project: Project, tmp_path: Path
) -> None:
    project.edit(1, adapted_text="A much shorter line.")

    result = _redub(project)

    assert project.synthesis.spoken == ["A much shorter line."]
    assert result["refitted"] == [1]
    assert 1 in result["rewritten"]  # type: ignore[operator]
    assert result["full"] is False
    assert project.dub().track_version == 2
    _fresh_build_matches(project, tmp_path)
    assert watermark.detect(read_wav(Path(str(project.dub().track_path)))).detected


def test_a_redub_never_demuxes_transcribes_or_translates_unchanged_lines(
    project: Project,
) -> None:
    project.edit(0, adapted_text="Changed.")

    _redub(project)

    assert project.media.demuxed == []
    assert project.transcription.calls == []
    assert project.translator.calls == []


def test_nothing_changed_means_nothing_rebuilt(project: Project) -> None:
    result = _redub(project)

    assert project.synthesis.spoken == []
    assert result["refitted"] == []
    assert result["rewritten"] == []


def test_the_export_follows_and_the_download_is_current_again(
    project: Project,
) -> None:
    project.edit(0, adapted_text="Changed.")
    enqueue_redub(project.store, project.dub_id)

    ran = project.drain()

    assert [job.kind for job in ran] == [REDUB_KIND, EXPORT_KIND]
    export = ran[1]
    assert export.state is JobState.SUCCEEDED, export.error
    assert export.result is not None
    assert export.result["superseded"] is False
    output = Path(str(export.result["output_path"]))
    assert output.read_bytes() == Path(str(project.dub().track_path)).read_bytes()
    assert project.dub().export_stale is False
    manifest = json.loads(Path(str(export.result["manifest_path"])).read_text("utf-8"))
    assert manifest["watermark"]["present"] is True


def loop_once(project: Project) -> None:
    WorkerLoop(project.store, project.registry, project.settings.data_dir).run_once()


def test_until_then_the_download_is_marked_stale(project: Project) -> None:
    project.edit(0, adapted_text="Changed.")
    enqueue_redub(project.store, project.dub_id)
    loop_once(project)

    assert project.dub().export_stale is True


class TestCoalescing:
    def test_two_edits_before_it_starts_make_one_redub(self, project: Project) -> None:
        project.edit(0, adapted_text="First edit.")
        first = enqueue_redub(project.store, project.dub_id)
        project.edit(1, adapted_text="Second edit.")
        second = enqueue_redub(project.store, project.dub_id)

        assert first == second
        project.drain()
        assert sorted(project.synthesis.spoken) == ["First edit.", "Second edit."]

    def test_a_queued_export_gives_way_to_a_redub(self, project: Project) -> None:
        export = enqueue_export(project.store, project.dub_id)

        enqueue_redub(project.store, project.dub_id)

        job = project.store.get(export)
        assert job is not None
        assert job.state is JobState.CANCELLED

    def test_a_running_export_gives_way_too(self, project: Project) -> None:
        project.media.honour_stop = True
        export = enqueue_export(project.store, project.dub_id)
        # A re-dub queued behind it, as if the edit arrived once it had
        # started: created directly, since enqueue_redub would cancel it.
        project.store.create(
            REDUB_KIND,
            {"dub_id": project.dub_id},
            [StageSpec(name) for name in REDUB_STAGES],
        )

        loop_once(project)

        job = project.store.get(export)
        assert job is not None
        assert job.state is JobState.SUCCEEDED, job.error
        assert job.result is not None
        assert job.result["superseded"] is True
        assert project.media.muxed == []


def test_a_new_voice_for_one_speaker_respeaks_only_their_lines(
    project: Project, db: DbEngine, tmp_path: Path
) -> None:
    project.edit(1, speaker="speaker-2")
    first = _redub(project)
    assert first["refitted"] == []  # a label alone changes no audio

    with session_scope(db) as session:
        original = session.get(VoiceProfile, project.dub().voice_profile_id)
        assert original is not None
        other = VoiceProfile(
            name="Second",
            engine_id=original.engine_id,
            engine_voice_id=original.engine_voice_id,
            consent_class=original.consent_class,
            consent_reference=original.consent_reference,
            settings_json=json.dumps({"length_scale": 1.3}),
        )
        session.add(other)
        session.flush()
        session.add(
            DubSpeaker(
                dub_id=project.dub_id, speaker="speaker-2", voice_profile_id=other.id
            )
        )

    result = _redub(project)

    assert result["refitted"] == [1]
    assert len(project.synthesis.spoken) == 1
    _fresh_build_matches(project, tmp_path)


def test_an_interrupted_patch_is_finished_by_the_next_redub(
    project: Project, tmp_path: Path
) -> None:
    track = Path(str(project.dub().track_path))
    segment = project.segments()[0]
    region = (segment.placed_frame, segment.placed_frames)
    # What a killed patch leaves: its marker, and garbage in the region.
    marker = track.with_name(f"{track.name}.patching")
    marker.write_text(
        json.dumps({"rewrite": [0], "regions": {"0": list(region)}}), encoding="utf-8"
    )
    with track.open("r+b") as handle:
        handle.seek(44 + int(region[0] or 0) * 2)
        handle.write(b"\x7f" * 2000)

    result = _redub(project)

    assert 0 in result["rewritten"]  # type: ignore[operator]
    assert not marker.exists()
    _fresh_build_matches(project, tmp_path)


def test_a_project_with_no_track_is_rebuilt_in_full(
    project: Project, tmp_path: Path
) -> None:
    Path(str(project.dub().track_path)).unlink()

    result = _redub(project)

    assert result["full"] is True
    _fresh_build_matches(project, tmp_path)


def test_merging_speakers_respeaks_only_the_lines_whose_voice_changes(
    project: Project, db: DbEngine, tmp_path: Path
) -> None:
    # The fixture has two lines. Line 1 becomes a speaker-3 with a voice of
    # their own; merging them into speaker-1 gives it the dub's voice back.
    project.edit(1, speaker="speaker-3")
    with session_scope(db) as session:
        original = session.get(VoiceProfile, project.dub().voice_profile_id)
        assert original is not None
        other = VoiceProfile(
            name="Third",
            engine_id=original.engine_id,
            engine_voice_id=original.engine_voice_id,
            consent_class=original.consent_class,
            consent_reference=original.consent_reference,
            settings_json=json.dumps({"length_scale": 1.3}),
        )
        session.add(other)
        session.flush()
        session.add(
            DubSpeaker(
                dub_id=project.dub_id, speaker="speaker-3", voice_profile_id=other.id
            )
        )
    _redub(project)
    spoken_before = len(project.synthesis.spoken)

    moved = merge_speaker(db, project.dub_id, "speaker-3", "speaker-1")
    result = _redub(project)

    assert moved == 1
    assert result["refitted"] == [1]
    # Back in the dub's voice, the line's speech address is the one the first
    # dub built, so its audio is reused rather than spoken again (ADR-023).
    assert len(project.synthesis.spoken) == spoken_before
    assert [s.speaker for s in project.segments()] == ["speaker-1", "speaker-1"]
    with session_scope(db) as session:
        assert session.get(DubSpeaker, (project.dub_id, "speaker-3")) is None
    _fresh_build_matches(project, tmp_path)


def test_a_merge_into_themselves_or_a_stranger_is_refused(
    project: Project, db: DbEngine
) -> None:
    with pytest.raises(ValueError):
        merge_speaker(db, project.dub_id, "speaker-1", "speaker-1")
    with pytest.raises(LookupError, match="speaker-9"):
        merge_speaker(db, project.dub_id, "speaker-1", "speaker-9")
