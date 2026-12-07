"""A worker running the real dub job, slow enough to kill inside stage 7.

Run as a subprocess by test_dub_kill_and_resume.py. The job definition, the
stages, the store and the worker loop are all real. ffmpeg, ASR and MT are
replaced by fast stand-ins, because they are not what is under test. Synthesis
is replaced by a deliberately slow one that appends every line it renders to
an fsynced log, because "no line was rendered twice" has to be counted, not
inferred from files that a redo would silently overwrite.
"""

from __future__ import annotations

import os
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from voxforge_core.asr.transcription import TranscriptionRequest, TranscriptionResult
from voxforge_core.audio.wav import AudioBuffer, read_wav, write_wav
from voxforge_core.config import Settings
from voxforge_core.db.base import Base, create_database_engine, session_scope
from voxforge_core.db.jobs import Base as JobsBase
from voxforge_core.db.models import VoiceProfile
from voxforge_core.dubbing.speakers import Turn
from voxforge_core.jobs.definitions import JobRegistry
from voxforge_core.jobs.kinds import dub
from voxforge_core.jobs.store import JobStore
from voxforge_core.media.probe import AudioStream, MediaProbe, VideoStream
from voxforge_core.synthesis import SynthesisPlan, SynthesisRequest
from voxforge_worker.loop import WorkerLoop

LINES = 6
#: Seconds per rendered line. The test waits for observed progress, so this
#: only bounds how long the kill window stays open.
LINE_SECONDS = 0.4
SPACING_S = 4.0
DURATION_S = LINES * SPACING_S


def _append(path: Path, line: str) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")
        handle.flush()
        os.fsync(handle.fileno())


class FastMedia:
    """ffmpeg's part, in numpy and file copies."""

    def probe(self, _source: Path) -> MediaProbe:
        return MediaProbe(
            duration_s=DURATION_S,
            audio=(AudioStream(1, "aac", 48_000, 2, DURATION_S),),
            video=(VideoStream(0, "h264", 640, 360, DURATION_S),),
        )

    def demux(
        self,
        _source: Path,
        destination: Path,
        *,
        sample_rate_hz: int = 16_000,
        channels: int = 1,
    ) -> None:
        write_wav(destination, AudioBuffer(np.zeros(1600, np.float32), 16_000))

    def retime(
        self,
        source: Path,
        destination: Path,
        *,
        speed: float,
        sample_rate_hz: int = 44_100,
    ) -> None:
        audio = read_wav(source)
        count = round(audio.frames * sample_rate_hz / audio.sample_rate / speed)
        positions = np.linspace(0, audio.frames - 1, count)
        samples = np.interp(positions, np.arange(audio.frames), audio.samples)
        write_wav(destination, AudioBuffer(samples.astype(np.float32), sample_rate_hz))

    def mux(
        self,
        _source: Path,
        voice: Path,
        destination: Path,
        *,
        has_video: bool,
        bed: Path | None = None,
        bed_level: float = 1.0,
    ) -> None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(voice, destination)


@dataclass
class FastTranscription:
    log: Path

    def transcribe(self, request: TranscriptionRequest) -> TranscriptionResult:
        _append(self.log, str(request.audio_path))
        segments: list[dict[str, object]] = []
        for index in range(LINES):
            start = index * SPACING_S
            words = ["Line", "number", f"{index}."]
            segments.append(
                {
                    "index": index,
                    "start": start,
                    "end": start + 1.5,
                    "text": " ".join(words),
                    "words": [
                        {
                            "text": w,
                            "start": start + 0.5 * i,
                            "end": start + 0.5 * (i + 1),
                        }
                        for i, w in enumerate(words)
                    ],
                }
            )
        return TranscriptionResult(
            transcript_id=None,
            text=" ".join(str(s["text"]) for s in segments),
            language="en",
            language_probability=0.99,
            duration_seconds=DURATION_S,
            segments=segments,
        )


class EchoTranslator:
    def translate(self, text: str, _source: str | None, _target: str) -> str:
        return text


@dataclass
class SlowSynthesis:
    """Real profile lookup, invented audio, and a log of every render."""

    settings: Settings
    log: Path

    def prepare(self, request: SynthesisRequest) -> SynthesisPlan:
        engine = create_database_engine(self.settings.database_path)
        with session_scope(engine) as session:
            profile = session.get(VoiceProfile, request.profile_id)
            if profile is None:
                raise LookupError(f"no voice profile with id {request.profile_id}")
            session.expunge(profile)
        return SynthesisPlan(
            profile=profile,
            model_path=Path("unused.onnx"),
            model_sha256="0" * 64,
            settings={},
            address="slow",
            watermark=request.watermark,
            watermark_disabled_reason=request.watermark_disabled_reason,
        )

    def render_one(self, _plan: SynthesisPlan, text: str) -> AudioBuffer:
        time.sleep(LINE_SECONDS)
        _append(self.log, text)
        noise = np.random.default_rng(len(text)).normal(0, 0.1, 22_050)
        return AudioBuffer(noise.astype(np.float32), 22_050)


class SlowDiarizer:
    """Logs each call, then sleeps as long as the test asks (M8's kill window).

    Two speakers alternate line by line, each turn covering one line's slot,
    so every turn is over the 2 s floor and both speakers survive labelling.
    """

    def __init__(self, log: Path) -> None:
        """Log to ``log``; sleep for ``VOXFORGE_DIARIZE_SLEEP`` seconds."""
        self.log = log
        self.sleep_s = float(os.environ.get("VOXFORGE_DIARIZE_SLEEP", "0"))

    def problem(self) -> str | None:
        return None

    def diarize(
        self, _audio: Path, *, duration_s: float, speakers: int | None
    ) -> list[Turn]:
        _append(self.log, f"{duration_s} {speakers}")
        time.sleep(self.sleep_s)
        return [
            Turn(i * SPACING_S, (i + 1) * SPACING_S, str(10 + i % 2))
            for i in range(LINES)
        ]


def main() -> int:
    settings = Settings(_env_file=None, data_dir=Path(os.environ["VOXFORGE_DATA_DIR"]))
    settings.ensure_data_dirs()
    engine = create_database_engine(settings.database_path)
    Base.metadata.create_all(engine)
    JobsBase.metadata.create_all(engine)

    registry = JobRegistry()
    registry.register(
        dub.definition(
            dub.DubServices(
                media=FastMedia(),  # type: ignore[arg-type]
                transcription=FastTranscription(settings.data_dir / "asr.log"),  # type: ignore[arg-type]
                db=engine,
                translator=EchoTranslator(),
                synthesis=SlowSynthesis(settings, settings.data_dir / "renders.log"),  # type: ignore[arg-type]
                diarizer=SlowDiarizer(settings.data_dir / "diarize.log"),  # type: ignore[arg-type]
            )
        )
    )
    loop = WorkerLoop(JobStore(engine), registry, settings.data_dir)
    print("ready", flush=True)
    loop.run_once()
    return 0


if __name__ == "__main__":
    sys.exit(main())
