"""What each MCP tool does, over the same services as the routes (ADR-028).

Plain synchronous functions taking the app's resources, so the server can
run them in a worker thread and the tests can call them directly. A refusal
raises :class:`ToolRefusal`, which the server returns as a tool error the
agent can read.
"""

from __future__ import annotations

import base64
import tempfile
from pathlib import Path
from typing import Final

from sqlalchemy import select

from voxforge_api.dependencies import AppResources
from voxforge_api.openai_compat.errors import OpenAIError
from voxforge_api.openai_compat.speech import (
    delivery_for,
    list_profiles,
    resolve_voice,
)
from voxforge_api.version import __version__
from voxforge_core import agents
from voxforge_core.asr.transcription import TranscriptionRequest
from voxforge_core.consent import ConsentClass, requires_reference
from voxforge_core.db.base import session_scope
from voxforge_core.db.models import ModelInstall
from voxforge_core.jobs.kinds.dub.projects import DubOrder, start_dub
from voxforge_core.synthesis import SynthesisRequest

__all__ = [
    "MAX_SPEECH_CHARACTERS",
    "ToolRefusal",
    "check_health",
    "clone_voice",
    "dub_video",
    "job_status",
    "list_voices",
    "synthesize",
    "transcribe",
]

MAX_SPEECH_CHARACTERS: Final = 4096
#: Base64 audio handed to ``transcribe``. A path is the way for long files.
MAX_INLINE_AUDIO_BYTES: Final = 32 * 1024 * 1024


class ToolRefusal(Exception):
    """A tool call that cannot be done, and why, in words for the agent."""


def _refusal(error: OpenAIError) -> ToolRefusal:
    return ToolRefusal(error.message)


def synthesize(
    resources: AppResources,
    agent: str | None,
    text: str,
    voice: str | None,
    instructions: str | None,
) -> tuple[bytes, str, str]:
    """Speak ``text``: the WAV bytes, the take id and the voice's name.

    With no ``voice``, the voice bound to ``agent``. An unbound agent is told
    how to bind one; it is never given a default.
    """
    if not text.strip():
        raise ToolRefusal("text is empty")
    if len(text) > MAX_SPEECH_CHARACTERS:
        raise ToolRefusal(f"text is longer than {MAX_SPEECH_CHARACTERS} characters")
    if voice is None:
        bound = agents.bound_profile(resources.db, agent) if agent else None
        if bound is None:
            who = f"agent {agent!r}" if agent else "this client, which sent no name,"
            raise ToolRefusal(
                f"{who} has no voice bound and none was given. Pass voice, or bind "
                f"one: voxforge agents bind {agent or '<name>'} <voice>, or "
                "Settings > Agents. list_voices shows the voices."
            )
        voice = bound
    try:
        choice = resolve_voice(resources.db, voice, resources.settings.voice_aliases)
        delivery = delivery_for(choice, speed=1.0, instructions=instructions)
    except OpenAIError as error:
        raise _refusal(error) from error
    service = resources.synthesis
    if service is None:
        raise ToolRefusal("no TTS engine is available; run scripts/bootstrap.sh")
    try:
        take = service.synthesize(
            SynthesisRequest(profile_id=choice.profile_id, text=text, delivery=delivery)
        )
    except LookupError as error:
        raise ToolRefusal(str(error)) from error
    return take.audio_path.read_bytes(), take.take_id, choice.name


def clone_voice(
    resources: AppResources,
    reference_path: str,
    name: str,
    consent_class: str,
    consent_reference: str | None,
) -> dict[str, object]:
    """Check a cloning request as the app would, then say whether it can run.

    The consent rules are applied first and in full, so an agent learns what
    is missing even before an engine that clones is installed.
    """
    try:
        consent = ConsentClass(consent_class)
    except ValueError as error:
        allowed = ", ".join(member.value for member in ConsentClass)
        raise ToolRefusal(f"consent_class must be one of: {allowed}") from error
    if requires_reference(consent) and not (consent_reference or "").strip():
        raise ToolRefusal(
            f"consent_class {consent.value} needs consent_reference: where the "
            "consent or licence is recorded"
        )
    if not name.strip():
        raise ToolRefusal("name is empty")
    if not Path(reference_path).is_file():
        raise ToolRefusal(f"no file at {reference_path}")
    installed = [
        m for m in resources.registry.all() if m.supports.cloning and m.runs_here()
    ]
    if not installed:
        raise ToolRefusal(
            "no installed engine clones voices. The Tier-0 engine speaks its "
            "catalog voices only; cloning arrives with the Tier-1 engines. "
            "list_voices shows the voices there are."
        )
    raise ToolRefusal(  # pragma: no cover - no cloning engine exists yet
        "cloning engines are not wired to MCP in this version"
    )


def transcribe(
    resources: AppResources,
    path: str | None,
    audio_base64: str | None,
    filename: str | None,
    language: str | None,
) -> dict[str, object]:
    """Text, segments and the transcript id, from a host path or inline audio."""
    if (path is None) == (audio_base64 is None):
        raise ToolRefusal("give exactly one of path and audio_base64")
    service = resources.transcription
    if service is None:
        raise ToolRefusal("no speech-recognition engine is available")
    scratch_root = resources.settings.scratch_dir
    scratch_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="voxforge-mcp-", dir=scratch_root
    ) as scratch:
        if audio_base64 is not None:
            try:
                data = base64.b64decode(audio_base64, validate=True)
            except ValueError as error:
                raise ToolRefusal("audio_base64 is not valid base64") from error
            if len(data) > MAX_INLINE_AUDIO_BYTES:
                raise ToolRefusal("audio_base64 is too large; pass a path instead")
            suffix = Path(filename or "audio.wav").suffix[:16] or ".wav"
            source = Path(scratch) / f"inline{suffix}"
            source.write_bytes(data)
        else:
            source = Path(path or "")
            if not source.is_file():
                raise ToolRefusal(f"no file at {path}")
        try:
            result = service.transcribe(
                TranscriptionRequest(
                    audio_path=source,
                    language=language,
                    label=filename or source.name,
                )
            )
        except LookupError as error:
            raise ToolRefusal(str(error)) from error
    return {
        "transcript_id": result.transcript_id,
        "text": result.text.strip(),
        "language": result.language,
        "duration_seconds": result.duration_seconds,
        "segments": [
            {"start": s.get("start"), "end": s.get("end"), "text": s.get("text")}
            for s in result.segments
        ],
    }


def dub_video(
    resources: AppResources,
    path: str,
    target_language: str,
    voices: list[str],
) -> dict[str, object]:
    """Queue a dub and return at once with the job to poll."""
    profile_ids: list[str] = []
    for voice in voices:
        try:
            choice = resolve_voice(
                resources.db, voice, resources.settings.voice_aliases, param="voices"
            )
        except OpenAIError as error:
            raise _refusal(error) from error
        profile_ids.append(choice.profile_id)
    jobs = resources.jobs
    if jobs is None:  # pragma: no cover - wiring
        raise ToolRefusal("the job store is not running")
    order = DubOrder(
        source=Path(path),
        target_language=target_language,
        voice_profile_id=profile_ids[0] if profile_ids else None,
        voice_pool=tuple(profile_ids),
    )
    try:
        dub_id, job_id = start_dub(resources.db, jobs, order)
    except (FileNotFoundError, LookupError, ValueError) as error:
        raise ToolRefusal(str(error)) from error
    return {
        "dub_id": dub_id,
        "job_id": job_id,
        "next": "call job_status with job_id until state is succeeded or failed",
    }


def job_status(resources: AppResources, job_id: str) -> dict[str, object]:
    """A job's state, its current stage and, when done, its result."""
    jobs = resources.jobs
    job = jobs.get(job_id) if jobs is not None else None
    if job is None:
        raise ToolRefusal(f"no job {job_id}")
    current = next(
        (stage for stage in job.stages if stage.state.value == "running"), None
    )
    return {
        "job_id": job.id,
        "kind": job.kind,
        "state": job.state.value,
        "progress": job.progress,
        "stage": current.name if current else None,
        "error": job.error,
        "result": job.result,
    }


def list_voices(resources: AppResources, agent: str | None) -> dict[str, object]:
    """Every profile, its consent class, and the agents bound to it."""
    bound: dict[str, list[str]] = {}
    for known in agents.list_agents(resources.db):
        if known.profile_id:
            bound.setdefault(known.profile_id, []).append(known.client_name)
    mine = agents.bound_profile(resources.db, agent) if agent else None
    return {
        "you": agent,
        "your_voice": mine,
        "voices": [
            {
                "id": profile.id,
                "name": profile.name,
                "engine": profile.engine_id,
                "consent_class": profile.consent_class.value,
                "bound_to": bound.get(profile.id, []),
            }
            for profile in list_profiles(resources.db)
        ],
    }


def _installed_models(resources: AppResources) -> list[str]:
    with session_scope(resources.db) as session:
        return sorted(
            f"{record.engine_id}/{record.model_key}"
            for record in session.scalars(select(ModelInstall))
        )


def check_health(resources: AppResources) -> dict[str, object]:
    """What is running: engines, models and the worker."""
    worker = resources.worker
    return {
        "status": "ok",
        "version": __version__,
        "speech": resources.synthesis is not None,
        "transcription": resources.transcription is not None,
        "engines": sorted(
            f"{manifest.id} ({manifest.kind})"
            for manifest in resources.registry.all()
            if manifest.runs_here()
        ),
        "models_installed": _installed_models(resources),
        "worker": "managed and running"
        if worker is not None and worker.running
        else ("managed, not running" if worker is not None else "not managed here"),
    }
