"""Stubs and helpers shared by the dub job's tests.

Split out because the two test modules together exceed the 400-line rule, and
because the stubs are the interesting part: they record every call, so a test
can assert the expensive stage did *not* run -- which is the claim resume makes
and the one thing a passing job cannot demonstrate on its own.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from voxforge_core.asr.transcription import TranscriptionRequest, TranscriptionResult
from voxforge_core.audio.wav import AudioBuffer, read_wav, write_wav
from voxforge_core.config import Settings
from voxforge_core.jobs.definitions import JobRegistry
from voxforge_core.jobs.kinds import dub
from voxforge_core.jobs.store import JobStore
from voxforge_core.media.ffmpeg import FfmpegStopped
from voxforge_core.media.probe import (
    AudioStream,
    MediaProbe,
    VideoStream,
)
from voxforge_core.synthesis import SynthesisPlan, SynthesisRequest, SynthesisService
from voxforge_worker.loop import WorkerLoop

AUDIO = AudioStream(
    index=1, codec="aac", sample_rate_hz=48_000, channels=2, duration_s=600.0
)
VIDEO = VideoStream(index=0, codec="h264", width=1920, height=1080, duration_s=600.0)


@dataclass
class StubMedia:
    """Enough of MediaService for the job to run, and a record of every call."""

    probe_result: MediaProbe = field(
        default_factory=lambda: MediaProbe(
            duration_s=600.0, audio=(AUDIO,), video=(VIDEO,)
        )
    )
    probe_error: Exception | None = None
    probed: list[Path] = field(default_factory=list)
    demuxed: list[tuple[Path, Path]] = field(default_factory=list)
    retimed: list[tuple[Path, Path, float]] = field(default_factory=list)
    muxed: list[dict[str, object]] = field(default_factory=list)
    honour_stop: bool = False

    def probe(self, source: Path) -> MediaProbe:
        self.probed.append(source)
        if self.probe_error is not None:
            raise self.probe_error
        return self.probe_result

    def demux(
        self,
        source: Path,
        destination: Path,
        *,
        sample_rate_hz: int = 16_000,
        channels: int = 1,
    ) -> None:
        self.demuxed.append((source, destination))
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"RIFF" + b"\0" * 64)

    def retime(
        self,
        source: Path,
        destination: Path,
        *,
        speed: float,
        sample_rate_hz: int = 44_100,
    ) -> None:
        """Resample without stretching: the tests are about which calls happen.

        The output is still a real WAV at the requested rate, because stage 9
        reads it and refuses one at the wrong rate.
        """
        self.retimed.append((source, destination, speed))
        audio = read_wav(source)
        count = round(audio.frames * sample_rate_hz / audio.sample_rate)
        positions = np.linspace(0, audio.frames - 1, count)
        samples = np.interp(positions, np.arange(audio.frames), audio.samples)
        write_wav(destination, AudioBuffer(samples.astype(np.float32), sample_rate_hz))

    def mux(
        self,
        source: Path,
        voice: Path,
        destination: Path,
        *,
        has_video: bool,
        bed: Path | None = None,
        bed_level: float = 1.0,
        should_stop: Callable[[], bool] | None = None,
    ) -> None:
        """Record the mix it was asked for, and keep the voice track to inspect.

        With ``honour_stop`` set, a mux that is told to stop stops, as the
        real one does while ffmpeg runs.
        """
        if self.honour_stop and should_stop is not None and should_stop():
            raise FfmpegStopped("ffmpeg was stopped")
        self.muxed.append(
            {
                "source": source,
                "voice": voice,
                "has_video": has_video,
                "bed": bed,
                "bed_level": bed_level,
                "destination": destination,
            }
        )
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(voice.read_bytes())


@dataclass
class StubTranscription:
    """Enough of TranscriptionService for the job, and a record of the calls."""

    segments: list[dict[str, object]] = field(
        default_factory=lambda: [
            {
                "index": 0,
                "start": 0.0,
                "end": 3.0,
                "text": "The first sentence ends here. The second one starts now.",
                "words": [
                    {"text": word, "start": 0.3 * i, "end": 0.3 * (i + 1)}
                    for i, word in enumerate(
                        [
                            "The",
                            "first",
                            "sentence",
                            "ends",
                            "here.",
                            "The",
                            "second",
                            "one",
                            "starts",
                            "now.",
                        ]
                    )
                ],
            }
        ]
    )
    language: str = "en"
    calls: list[TranscriptionRequest] = field(default_factory=list)

    def transcribe(self, request: TranscriptionRequest) -> TranscriptionResult:
        self.calls.append(request)
        return TranscriptionResult(
            transcript_id=None,
            text=" ".join(str(s["text"]) for s in self.segments),
            language=self.language,
            language_probability=0.99,
            duration_seconds=3.0,
            segments=self.segments,
        )


def submit(
    store: JobStore, registry: JobRegistry, source: Path, **extra: object
) -> str:
    # One speaker unless a test says otherwise: these tests are about other
    # stages, and test_job_kinds_dub_diarize.py covers the diarizer.
    return store.create(
        dub.KIND,
        {"source_path": str(source), "target_language": "de", "speakers": 1, **extra},
        registry.specs(dub.KIND),
    )


def run(store: JobStore, registry: JobRegistry, settings: Settings) -> None:
    WorkerLoop(store, registry, settings.data_dir).run_once()


@dataclass
class StubTranslator:
    """A local MT engine that prefixes rather than translates."""

    prefix: str = "DE:"
    calls: list[tuple[str, str | None, str]] = field(default_factory=list)

    def translate(self, text: str, source: str | None, target: str) -> str:
        self.calls.append((text, source, target))
        return f"{self.prefix} {text}"


@dataclass
class Counting:
    """The real service, with a record of every line it was asked to speak."""

    inner: SynthesisService
    spoken: list[str] = field(default_factory=list)
    #: The settings each line was rendered with, in the same order.
    settings: list[dict[str, object]] = field(default_factory=list)

    def prepare(self, request: SynthesisRequest) -> SynthesisPlan:
        return self.inner.prepare(request)

    def render_one(self, plan: SynthesisPlan, text: str) -> AudioBuffer:
        self.spoken.append(text)
        self.settings.append(dict(plan.settings))
        return self.inner.render_one(plan, text)
