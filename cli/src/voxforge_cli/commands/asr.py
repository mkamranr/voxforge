"""Speech recognition and watermark detection."""

from __future__ import annotations

from pathlib import Path

from voxforge_cli.commands._context import Context, engine_manifest
from voxforge_cli.exit_codes import ExitCode
from voxforge_core.asr.subtitles import to_srt, to_vtt
from voxforge_core.asr.transcription import TranscriptionRequest, TranscriptionService
from voxforge_core.audio import detect as detect_watermark
from voxforge_core.audio.wav import read_wav
from voxforge_core.cleanup.rules import apply_rules
from voxforge_core.cleanup.settings import load_settings
from voxforge_core.engines.supervisor import EngineCrashError, EngineTimeoutError
from voxforge_core.models.manager import ModelManager, ModelNotInstalledError

__all__ = ["cmd_detect", "cmd_transcribe"]


def cmd_transcribe(context: Context, args: object) -> ExitCode:
    """Transcribe an audio file."""
    reporter = context.reporter
    path = Path(args.path)  # type: ignore[attr-defined]

    if not path.is_file():
        reporter.failure(f"no such file: {path}", code="not_found")
        return ExitCode.NOT_FOUND

    manifest = engine_manifest(context.repo_root, kind="asr", settings=context.settings)
    if manifest is None:
        reporter.failure(
            "no speech-recognition engine is available on this platform. "
            "Run `bash scripts/bootstrap.sh`.",
            code="no_engine",
        )
        return ExitCode.NO_ENGINE

    db = context.database()
    service = TranscriptionService(
        settings=context.settings,
        db=db,  # type: ignore[arg-type]
        models=ModelManager(context.settings.models_dir, db),  # type: ignore[arg-type]
        manifest=manifest,  # type: ignore[arg-type]
        repo_root=context.repo_root,
    )

    try:
        reporter.note(f"Transcribing {path.name}…")
        result = service.transcribe(
            TranscriptionRequest(
                audio_path=path,
                model_key=getattr(args, "model", "base"),
                language=getattr(args, "language", None),
                vad=not getattr(args, "no_vad", False),
            )
        )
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
    except (FileNotFoundError, LookupError) as error:
        reporter.failure(str(error), code="not_found")
        return ExitCode.NOT_FOUND
    finally:
        service.close()

    if not result.text:
        # Not an error: a recording with no speech has been transcribed
        # correctly, and the honest answer is that it is empty.
        reporter.success("No speech found.", {"text": "", "segments": []})
        return ExitCode.OK

    text = result.text
    segments = result.segments
    if not getattr(args, "no_cleanup", False):
        rules = load_settings(context.settings.data_dir).to_rules()
        cleaned = apply_rules(text, rules)
        if cleaned.changed:
            reporter.note(f"  cleanup: {cleaned.changes}")
            text = cleaned.text

        # Segments get the same treatment, so a subtitle file and a plain-text
        # export do not disagree about what was said. Without this, --format
        # srt silently ignored cleanup: the rules only ever touched the joined
        # string, and subtitles are rendered from the segments.
        segments = [
            {**segment, "text": apply_rules(str(segment.get("text", "")), rules).text}
            for segment in segments
        ]

    if result.suspect_segments:
        # Flagged, never silently removed. Whisper produces fluent text over
        # non-speech, and dropping those segments would take real quiet speech
        # with them -- a guess made on the user's behalf.
        reporter.warn(
            f"{len(result.suspect_segments)} segment(s) may be hallucinated "
            "(low confidence or likely silence); review them."
        )

    fmt = getattr(args, "format", "txt")
    rendered = {
        "txt": text,
        "srt": to_srt(segments),
        "vtt": to_vtt(segments),
    }.get(fmt, text)

    out = getattr(args, "out", None)
    if out:
        destination = Path(out)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(rendered + "\n", encoding="utf-8")
        reporter.note(f"Wrote {destination}")

    reporter.success(
        rendered if not out else f"Wrote {out}",
        {
            "transcript_id": result.transcript_id,
            "text": text,
            "language": result.language,
            "language_probability": round(result.language_probability, 3),
            "duration_seconds": round(result.duration_seconds, 3),
            "segments": segments,
            "suspect_segments": result.suspect_segments,
        },
    )
    return ExitCode.OK


def cmd_detect(context: Context, args: object) -> ExitCode:
    """Check whether a file carries the VoxForge watermark."""
    reporter = context.reporter
    path = Path(args.path)  # type: ignore[attr-defined]

    if not path.is_file():
        reporter.failure(f"no such file: {path}", code="not_found")
        return ExitCode.NOT_FOUND

    try:
        buffer = read_wav(path)
    except (ValueError, OSError, EOFError) as error:
        reporter.failure(f"could not read {path} as 16-bit WAV: {error}")
        return ExitCode.FAILURE

    result = detect_watermark(buffer)

    if result.inconclusive:
        verdict = "Inconclusive: too little audio to tell."
    elif result.detected:
        verdict = f"Detected ({result.scheme}), confidence {result.confidence:+.4f}."
    else:
        verdict = f"Not detected, confidence {result.confidence:+.4f}."

    reporter.success(
        verdict,
        {
            "detected": result.detected,
            "inconclusive": result.inconclusive,
            "confidence": round(result.confidence, 5),
            "threshold": result.threshold,
            "scheme": result.scheme,
            "frames_analysed": result.frames_analysed,
        },
    )
    # Exit 0 whether or not a mark was found: the command answered the
    # question successfully. A non-zero code would mean "the check failed",
    # which is a different thing from "no watermark", and scripts branch on
    # the JSON field rather than on the status.
    return ExitCode.OK
