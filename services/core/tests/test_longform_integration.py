"""Long-form narration end to end (ADR-026).

Two properties no unit test can show:

- a three-chapter, two-voice EPUB becomes an ``.m4b`` that a real ffprobe
  reads back with the right chapters, tags and watermark, after real AAC;
- a worker killed with ``kill -9`` mid-render, then recovered, speaks again
  at most the one paragraph it was in the middle of.

The first needs an ffmpeg with an AAC encoder, found through
``VOXFORGE_FFMPEG_DIR`` or PATH, and is skipped without one.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from dub_support import Counting, run
from longform_support import StubMedia, make_epub
from sqlalchemy import Engine as DbEngine

from voxforge_core.audio import watermark
from voxforge_core.audio.wav import read_wav
from voxforge_core.config import Settings
from voxforge_core.db import session_scope
from voxforge_core.db.models import VoiceProfile
from voxforge_core.jobs.definitions import JobRegistry
from voxforge_core.jobs.kinds import narrate
from voxforge_core.jobs.maintenance import recover_abandoned
from voxforge_core.jobs.state import JobState
from voxforge_core.jobs.store import JobStore
from voxforge_core.longform.importers import import_bytes
from voxforge_core.longform.store import create_book, get_book, save_script, set_cast
from voxforge_core.media.service import MediaService
from voxforge_core.media.tools import FfmpegUnavailable
from voxforge_core.synthesis import SynthesisService

pytestmark = pytest.mark.integration

CHILD = Path(__file__).resolve().parent / "longform_child.py"


def _media() -> MediaService | None:
    """A media service over an ffmpeg that can encode AAC, or None."""
    directory = os.environ.get("VOXFORGE_FFMPEG_DIR")
    media = MediaService(Path(directory) if directory else None)
    try:
        tools = media.tools
    except FfmpegUnavailable:
        return None
    listed = subprocess.run(  # noqa: S603
        [str(tools.ffmpeg), "-hide_banner", "-encoders"],
        capture_output=True,
        text=True,
        check=False,
    )
    return media if " aac " in listed.stdout else None


@pytest.fixture
def second_voice(db: DbEngine, profile: str) -> str:
    with session_scope(db) as session:
        original = session.get(VoiceProfile, profile)
        assert original is not None
        record = VoiceProfile(
            name="Ann",
            engine_id=original.engine_id,
            engine_voice_id=original.engine_voice_id,
            consent_class=original.consent_class,
            consent_reference="Ann's signed release, 2026-12-01",
        )
        session.add(record)
        session.flush()
        return record.id


def _registry(db: DbEngine, media: object, synthesis: object) -> JobRegistry:
    registry = JobRegistry()
    registry.register(
        narrate.definition(
            narrate.NarrateServices(
                db=db,
                media=media,  # type: ignore[arg-type]
                synthesis=synthesis,  # type: ignore[arg-type]
            )
        )
    )
    return registry


class TestRealExport:
    def test_three_chapters_two_voices(
        self,
        db: DbEngine,
        settings: Settings,
        service: SynthesisService,
        profile: str,
        second_voice: str,
    ) -> None:
        media = _media()
        if media is None:
            pytest.skip("no ffmpeg with an AAC encoder (set VOXFORGE_FFMPEG_DIR)")
        epub = make_epub(
            [
                ("one.xhtml", "<h1>The Hall</h1><p>It was dark in the hall.</p>"),
                ("two.xhtml", "<h1>The Stair</h1><p>Someone was on the stair.</p>"),
                ("three.xhtml", "<h1>The Door</h1><p>The door was open.</p>"),
            ],
            toc=[
                ("one.xhtml", "The Hall"),
                ("two.xhtml", "The Stair"),
                ("three.xhtml", "The Door"),
            ],
            title="Three Rooms",
            author="A. Writer",
        )
        book_id = create_book(
            db, settings.data_dir, import_bytes(epub, "three.epub"), "three.epub"
        )
        record = get_book(db, book_id)
        assert record is not None
        save_script(
            db,
            book_id,
            record.script.replace(
                "Someone was on the stair.", "@ann: Someone was on the stair."
            ),
        )
        set_cast(db, book_id, {"narrator": profile, "ann": second_voice})

        store = JobStore(db)
        job_id = narrate.enqueue_narrate(store, book_id)
        run(store, _registry(db, media, service), settings)
        job = store.get(job_id)
        assert job is not None and job.state is JobState.SUCCEEDED, job and job.error
        assert job.result is not None
        export = Path(str(job.result["export_path"]))
        manifest = json.loads(
            Path(str(job.result["manifest_path"])).read_text("utf-8")
        )

        probed = subprocess.run(  # noqa: S603
            [
                str(media.tools.ffprobe),
                "-v",
                "error",
                "-show_chapters",
                "-show_format",
                "-show_streams",
                "-of",
                "json",
                str(export),
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        info = json.loads(probed.stdout)
        chapters = info["chapters"]
        assert [c["tags"]["title"] for c in chapters] == [
            "The Hall",
            "The Stair",
            "The Door",
        ]
        starts = manifest["book"]["chapter_starts"]
        for chapter, start in zip(chapters, starts, strict=True):
            assert abs(float(chapter["start_time"]) - start) < 0.01
        tags = {k.lower(): v for k, v in info["format"]["tags"].items()}
        assert (tags["title"], tags["artist"]) == ("Three Rooms", "A. Writer")
        audio = [s for s in info["streams"] if s["codec_type"] == "audio"]
        assert audio[0]["codec_name"] == "aac"
        assert set(manifest["cast"]) == {"narrator", "ann"}

        decoded = settings.data_dir / "decoded.wav"
        subprocess.run(  # noqa: S603
            [
                str(media.tools.ffmpeg),
                "-v",
                "error",
                "-i",
                str(export),
                "-ac",
                "1",
                "-ar",
                "22050",
                str(decoded),
            ],
            check=True,
        )
        assert watermark.detect(read_wav(decoded)).detected


class TestKill:
    def test_a_killed_render_resumes_losing_one_paragraph_at_most(
        self,
        db: DbEngine,
        settings: Settings,
        service: SynthesisService,
        profile: str,
    ) -> None:
        paragraphs = [f"Paragraph number {n}." for n in range(1, 9)]
        script = "# One\n\n" + "\n\n".join(paragraphs) + "\n"
        book_id = create_book(
            db,
            settings.data_dir,
            import_bytes(script.encode(), "eight.voxscript"),
            "eight.voxscript",
        )
        set_cast(db, book_id, {"narrator": profile})
        store = JobStore(db)
        job_id = narrate.enqueue_narrate(store, book_id)

        before: list[str] = []
        log = settings.data_dir / "child.log"
        with (
            log.open("w") as errors,
            subprocess.Popen(  # noqa: S603
                [sys.executable, str(CHILD), str(settings.data_dir), "0.5"],
                stdout=subprocess.PIPE,
                stderr=errors,
                text=True,
                cwd=CHILD.parent,
            ) as child,
        ):
            assert child.stdout is not None
            try:
                for line in child.stdout:
                    if line.startswith("spoke "):
                        before.append(line[len("spoke ") :].strip())
                    if len(before) == 3:
                        break
            finally:
                child.kill()  # SIGKILL on POSIX, TerminateProcess on Windows
                child.wait(timeout=30)
        assert len(before) == 3, log.read_text()

        killed = store.get(job_id)
        assert killed is not None and killed.state is JobState.RUNNING
        assert recover_abandoned(db, is_alive=lambda _pid: False) == [job_id]

        counting = Counting(service)
        run(store, _registry(db, StubMedia(), counting), settings)
        job = store.get(job_id)
        assert job is not None and job.state is JobState.SUCCEEDED, job and job.error

        # The title, then eight paragraphs. Anything spoken before the kill
        # and spoken again is work lost; one paragraph at most.
        again = [text for text in counting.spoken if text in before]
        assert len(again) <= 1, (before, counting.spoken)
        assert sorted(set(before) | set(counting.spoken)) == sorted(
            ["One", *paragraphs]
        )
