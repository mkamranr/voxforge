"""Speech synthesis: ``voxforge say``."""

from __future__ import annotations

import sys
from pathlib import Path

from voxforge_cli.commands._context import Context, engine_manifest
from voxforge_cli.exit_codes import ExitCode
from voxforge_core.db.base import session_scope
from voxforge_core.db.models import VoiceProfile
from voxforge_core.engines.supervisor import EngineCrashError, EngineTimeoutError
from voxforge_core.models.manager import ModelManager, ModelNotInstalledError
from voxforge_core.synthesis import (
    SynthesisRequest,
    SynthesisService,
    WatermarkRequiredError,
)

__all__ = ["cmd_say"]


def cmd_say(context: Context, args: object) -> ExitCode:
    """Synthesize text to a WAV file."""
    reporter = context.reporter
    text: str = getattr(args, "text", "") or ""

    # Reading stdin when no text is given makes the command composable:
    # `cat script.txt | voxforge say --voice narrator`.
    if not text.strip():
        if sys.stdin.isatty():
            reporter.failure("no text given, and stdin is a terminal")
            return ExitCode.USAGE
        text = sys.stdin.read()

    if not text.strip():
        reporter.failure("nothing to say")
        return ExitCode.USAGE

    db = context.database()
    with session_scope(db) as session:  # type: ignore[arg-type]
        profile = session.query(VoiceProfile).filter_by(name=args.voice).one_or_none()  # type: ignore[attr-defined]
        if profile is None:
            reporter.failure(
                f"no voice profile named {args.voice!r}. "  # type: ignore[attr-defined]
                "List them with `voxforge voices list`."
            )
            return ExitCode.NOT_FOUND
        session.expunge(profile)
        profile_id = profile.id

    manifest = engine_manifest(context.repo_root, settings=context.settings)
    if manifest is None:
        reporter.failure(
            "no TTS engine is available on this platform. "
            "Run `bash scripts/bootstrap.sh`."
        )
        return ExitCode.NO_ENGINE

    service = SynthesisService(
        settings=context.settings,
        db=db,  # type: ignore[arg-type]
        models=ModelManager(context.settings.models_dir, db),  # type: ignore[arg-type]
        manifest=manifest,  # type: ignore[arg-type]
        repo_root=context.repo_root,
    )

    try:
        reporter.note(f"Synthesizing with {profile.name}…")
        take = service.synthesize(
            SynthesisRequest(
                profile_id=profile_id,
                text=text,
                watermark=not getattr(args, "no_watermark", False),
                watermark_disabled_reason=getattr(args, "watermark_reason", None),
            )
        )
    except WatermarkRequiredError as error:
        reporter.failure(str(error), code="watermark_required")
        return ExitCode.POLICY
    except ModelNotInstalledError as error:
        reporter.failure(
            f"{error}. Install it with `voxforge models install {error.engine_id} "
            f"{error.key}`.",
            code="model_missing",
        )
        return ExitCode.MODEL_MISSING
    except (EngineCrashError, EngineTimeoutError) as error:
        reporter.failure(str(error), code="engine_failure")
        return ExitCode.ENGINE_FAILURE
    except LookupError as error:
        reporter.failure(str(error), code="not_found")
        return ExitCode.NOT_FOUND
    finally:
        service.close()

    destination = Path(args.out) if getattr(args, "out", None) else take.audio_path  # type: ignore[attr-defined]
    if destination != take.audio_path:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(take.audio_path.read_bytes())

    reporter.success(
        f"Wrote {destination} ({take.duration_seconds:.2f}s, "
        f"watermark: {take.watermark_scheme or 'DISABLED'})",
        {
            "take_id": take.take_id,
            "path": str(destination),
            "duration_seconds": round(take.duration_seconds, 3),
            "sample_rate": take.sample_rate,
            "content_hash": take.content_hash,
            "watermark_scheme": take.watermark_scheme,
        },
    )
    return ExitCode.OK
