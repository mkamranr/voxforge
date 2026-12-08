"""Turning text into a take.

This is where spec section 6 stops being a data-model constraint and becomes a
runtime one: audio leaves this module watermarked, or with the reason it is not
recorded alongside it. There is no third path.
"""

from __future__ import annotations

import json
import tempfile
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import Engine as DbEngine
from sqlalchemy import select

from voxforge_core.addressing import content_address
from voxforge_core.audio import provenance, watermark
from voxforge_core.audio.segmentation import split_sentences
from voxforge_core.audio.wav import AudioBuffer, read_wav, write_wav
from voxforge_core.config import Settings
from voxforge_core.db.base import session_scope
from voxforge_core.db.models import Take, VoiceProfile
from voxforge_core.engines.manifest import EngineManifest
from voxforge_core.engines.protocol import Method
from voxforge_core.engines.supervisor import EngineProcess
from voxforge_core.models.catalog import find_model
from voxforge_core.models.manager import ModelManager

__all__ = [
    "SynthesisPlan",
    "SynthesisRequest",
    "SynthesisService",
    "SynthesizedTake",
    "WatermarkRequiredError",
]

APPLICATION_VERSION = "0.1.0"


class WatermarkRequiredError(RuntimeError):
    """Watermarking was skipped without a recorded reason.

    Spec section 6.2 makes watermarking the default and requires disabling it
    to be explicit and logged. This is raised rather than silently marking or
    silently not marking, because both of those turn a policy into a guess.
    """


@dataclass(frozen=True, slots=True)
class SynthesisRequest:
    """One synthesis job."""

    profile_id: str
    text: str
    #: Set to False only alongside a reason; see WatermarkRequiredError.
    watermark: bool = True
    watermark_disabled_reason: str | None = None
    #: Engine settings over the profile's own (``length_scale`` from a
    #: direction note or ``speed``); part of the content address.
    delivery: Mapping[str, float] | None = None


@dataclass(frozen=True, slots=True)
class SynthesisPlan:
    """Everything resolved before any audio is rendered.

    Extracted so the staged job (M4) and the one-shot call share exactly one
    definition of "what this request means". The alternative -- a second copy
    of the profile lookup, catalog resolution, and addressing -- is two places
    for the answer to drift, and the drift would show up as a take whose
    content address does not match how it was actually rendered.
    """

    profile: VoiceProfile
    model_path: Path
    model_sha256: str
    settings: dict[str, object]
    address: str
    watermark: bool
    watermark_disabled_reason: str | None


@dataclass(frozen=True, slots=True)
class SynthesizedTake:
    """A finished take."""

    take_id: str
    audio_path: Path
    manifest_path: Path
    duration_seconds: float
    sample_rate: int
    content_hash: str
    watermark_scheme: str | None


@dataclass(frozen=True, slots=True)
class StreamChunk:
    """One sentence's worth of audio, as it becomes available."""

    index: int
    total: int
    text: str
    audio: AudioBuffer
    #: Seconds from the start of the request to this chunk being ready.
    elapsed_seconds: float
    #: The same sentence unmarked, so a caller storing the whole as one take
    #: marks it once, in step from the first sample, rather than joining
    #: sentences each marked from their own start.
    raw: AudioBuffer | None = None


class SynthesisService:
    """Orchestrates engine, watermark, storage, and bookkeeping."""

    def __init__(
        self,
        *,
        settings: Settings,
        db: DbEngine,
        models: ModelManager,
        manifest: EngineManifest,
        repo_root: Path,
    ) -> None:
        """Wire the collaborators. The engine process is started lazily."""
        self.settings = settings
        self.db = db
        self.models = models
        self.manifest = manifest
        self.repo_root = repo_root
        self._process: EngineProcess | None = None

    # -- engine ---------------------------------------------------------------

    def _engine(self) -> EngineProcess:
        if self._process is None:
            self._process = EngineProcess(self.manifest, repo_root=self.repo_root)
        if not self._process.running:
            self._process.start()
        return self._process

    def close(self) -> None:
        """Stop the engine, if one was started."""
        if self._process is not None:
            self._process.stop()
            self._process = None

    # -- reading the profile --------------------------------------------------

    def _load_profile(self, profile_id: str) -> VoiceProfile:
        with session_scope(self.db) as session:
            profile = session.get(VoiceProfile, profile_id)
            if profile is None:
                raise LookupError(f"no voice profile with id {profile_id}")
            session.expunge(profile)
            return profile

    # -- synthesis ------------------------------------------------------------

    def prepare(self, request: SynthesisRequest) -> SynthesisPlan:
        """Validate the request and resolve everything it names.

        No audio is rendered here, and nothing is written. Every reason this
        request cannot succeed is discovered now rather than after a model load
        and a synthesis -- which for a long text is minutes of work thrown away
        to reach an error that was knowable at the start.
        """
        if not request.text.strip():
            raise ValueError("cannot synthesize empty text")

        if (
            not request.watermark
            and not (request.watermark_disabled_reason or "").strip()
        ):
            raise WatermarkRequiredError(
                "watermarking can only be disabled with an explicit reason "
                "(spec §6.2); refusing to produce unmarked audio silently"
            )

        profile = self._load_profile(request.profile_id)
        spec = find_model(profile.engine_id, profile.engine_voice_id)
        if spec is None:
            raise LookupError(
                f"voice {profile.engine_voice_id} is not in the catalog for "
                f"engine {profile.engine_id}"
            )
        installed = self.models.require(spec)

        settings_dict = {
            **json.loads(profile.settings_json or "{}"),
            **(request.delivery or {}),
        }
        return SynthesisPlan(
            profile=profile,
            model_path=installed.primary_path,
            model_sha256=spec.primary_file.sha256,
            settings=settings_dict,
            address=content_address(
                text=request.text,
                engine_id=profile.engine_id,
                engine_voice_id=profile.engine_voice_id,
                settings=settings_dict,
            ),
            watermark=request.watermark,
            watermark_disabled_reason=request.watermark_disabled_reason,
        )

    def render_one(self, plan: SynthesisPlan, text: str) -> AudioBuffer:
        """Render one piece of text with this plan's model and settings.

        Public because the staged job calls it per sentence, which is what
        makes per-item checkpointing possible: the loop belongs to the caller,
        so the caller can record where it got to.
        """
        return self._render(plan.model_path, text, plan.settings)

    def synthesize(self, request: SynthesisRequest) -> SynthesizedTake:
        """Render text to a watermarked take, recorded in the database."""
        plan = self.prepare(request)
        raw = self.render_one(plan, request.text)
        return self.store(plan, raw, request.text)

    def store(
        self, plan: SynthesisPlan, raw: AudioBuffer, text: str
    ) -> SynthesizedTake:
        """Watermark, write, and record a finished buffer as a take.

        The single place spec §6.2 is enforced at rest: audio leaves here
        marked, or with the reason it is not recorded beside it, and the
        database constraint refuses anything else. Sharing this between the
        one-shot path and the staged job is the point -- a second copy would be
        a second place for that guarantee to be forgotten.
        """
        profile = plan.profile
        address = plan.address
        request = SynthesisRequest(
            profile_id=profile.id,
            text=text,
            watermark=plan.watermark,
            watermark_disabled_reason=plan.watermark_disabled_reason,
        )

        if request.watermark:
            final = watermark.embed(raw)
            scheme: str | None = watermark.SCHEME
            disabled_reason: str | None = None
        else:
            final = raw
            scheme = None
            disabled_reason = request.watermark_disabled_reason

        take_id = address[:16] + datetime.now(UTC).strftime("%H%M%S%f")[:16]
        audio_path = self.settings.takes_dir / f"{take_id}.wav"
        write_wav(audio_path, final)

        manifest_path = provenance.write_manifest(
            audio_path,
            provenance.ProvenanceManifest(
                engine_id=profile.engine_id,
                engine_voice_id=profile.engine_voice_id,
                model_hash=plan.model_sha256,
                consent_class=profile.consent_class,
                consent_reference=profile.consent_reference,
                watermark_scheme=scheme,
                watermark_disabled_reason=disabled_reason,
                created_at=datetime.now(UTC),
                sample_rate=final.sample_rate,
                duration_seconds=final.duration_seconds,
                application_version=APPLICATION_VERSION,
            ),
        )

        with session_scope(self.db) as session:
            session.add(
                Take(
                    id=take_id,
                    profile_id=profile.id,
                    text=request.text,
                    engine_id=profile.engine_id,
                    engine_voice_id=profile.engine_voice_id,
                    params_hash=address,
                    audio_path=str(audio_path),
                    duration_seconds=final.duration_seconds,
                    sample_rate=final.sample_rate,
                    watermark_scheme=scheme,
                    watermark_disabled_reason=disabled_reason,
                )
            )

        return SynthesizedTake(
            take_id=take_id,
            audio_path=audio_path,
            manifest_path=manifest_path,
            duration_seconds=final.duration_seconds,
            sample_rate=final.sample_rate,
            content_hash=address,
            watermark_scheme=scheme,
        )

    def stream(self, request: SynthesisRequest) -> Iterator[StreamChunk]:
        """Yield audio a sentence at a time.

        Each chunk is watermarked individually rather than the concatenation
        being marked at the end. That costs a little detection strength on very
        short sentences, and it means a listener who stops halfway still
        received marked audio -- which is the point of marking by default.
        """
        import time

        started = time.monotonic()
        sentences = split_sentences(request.text)
        if not sentences:
            return

        plan = self.prepare(request)
        for index, sentence in enumerate(sentences):
            raw = self._render(plan.model_path, sentence, plan.settings)
            audio = watermark.embed(raw) if request.watermark else raw
            yield StreamChunk(
                index=index,
                total=len(sentences),
                text=sentence,
                audio=audio,
                elapsed_seconds=time.monotonic() - started,
                raw=raw,
            )

    def _render(
        self, model_path: Path, text: str, settings: dict[str, object]
    ) -> AudioBuffer:
        """Ask the engine for audio, via a temporary file side channel."""
        engine = self._engine()
        engine.call(Method.LOAD, {"model_path": str(model_path)})

        # On the data volume, not in /tmp: the engine may be in another
        # container (ADR-018). See ``Settings.scratch_dir``.
        self.settings.scratch_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(
            prefix="voxforge-synth-", dir=self.settings.scratch_dir
        ) as scratch:
            output = Path(scratch) / "out.wav"
            response = engine.call(
                Method.SYNTHESIZE,
                {
                    "text": text,
                    "output_path": str(output),
                    "length_scale": settings.get("length_scale"),
                    "noise_scale": settings.get("noise_scale"),
                    "noise_w": settings.get("noise_w"),
                },
            )
            if response.failed:
                raise RuntimeError(
                    f"{self.manifest.id} could not synthesize: "
                    f"{response.error_code}: {response.error_message}"
                )
            return read_wav(output)

    # -- reading takes --------------------------------------------------------

    def takes_for(self, profile_id: str, *, limit: int = 50) -> list[Take]:
        """Most recent takes first."""
        with session_scope(self.db) as session:
            rows = list(
                session.scalars(
                    select(Take)
                    .where(Take.profile_id == profile_id)
                    .order_by(Take.created_at.desc())
                    .limit(limit)
                )
            )
            for row in rows:
                session.expunge(row)
            return rows
