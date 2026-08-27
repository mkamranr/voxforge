"""Voice profiles and model management."""

from __future__ import annotations

import json

from voxforge_cli.commands._context import Context
from voxforge_cli.exit_codes import ExitCode
from voxforge_core.consent import ConsentClass, requires_reference
from voxforge_core.db.base import session_scope
from voxforge_core.db.models import VoiceProfile
from voxforge_core.models.catalog import CATALOG, find_model
from voxforge_core.models.manager import ModelManager

__all__ = ["cmd_models", "cmd_voices"]


def cmd_voices(context: Context, args: object) -> ExitCode:
    """List or create voice profiles."""
    reporter = context.reporter
    db = context.database()
    action = getattr(args, "voices_action", "list")

    if action == "list":
        with session_scope(db) as session:  # type: ignore[arg-type]
            rows = [
                {
                    "name": profile.name,
                    "engine": profile.engine_id,
                    "voice": profile.engine_voice_id,
                    # Shown on every listing, per spec §6.1.
                    "consent": profile.consent_class.value,
                    "reference": profile.consent_reference or "",
                }
                for profile in session.query(VoiceProfile).order_by(VoiceProfile.name)
            ]
        reporter.table(rows, ["name", "engine", "voice", "consent", "reference"])
        return ExitCode.OK

    consent = ConsentClass(args.consent)  # type: ignore[attr-defined]
    reference = (getattr(args, "consent_reference", None) or "").strip() or None

    if requires_reference(consent) and reference is None:
        reporter.failure(
            f"--consent-reference is required for {consent.value}: a claim about "
            "an external document needs to say which one",
            code="consent_reference_required",
        )
        return ExitCode.POLICY

    with session_scope(db) as session:  # type: ignore[arg-type]
        session.add(
            VoiceProfile(
                name=args.name,  # type: ignore[attr-defined]
                engine_id=args.engine,  # type: ignore[attr-defined]
                engine_voice_id=args.model,  # type: ignore[attr-defined]
                consent_class=consent,
                consent_reference=reference,
                settings_json=json.dumps({}),
            )
        )

    reporter.success(
        f"Created voice profile {args.name!r} ({consent.value}).",  # type: ignore[attr-defined]
        {"name": args.name, "consent_class": consent.value},  # type: ignore[attr-defined]
    )
    return ExitCode.OK


def cmd_models(context: Context, args: object) -> ExitCode:
    """List, install, or report on models."""
    reporter = context.reporter
    db = context.database()
    manager = ModelManager(context.settings.models_dir, db)  # type: ignore[arg-type]
    action = getattr(args, "models_action", "list")

    if action == "list":
        reporter.table(
            [
                {
                    "engine": spec.engine_id,
                    "key": spec.key,
                    "size_mb": round(spec.total_bytes / 1_000_000, 1),
                    "license": spec.license,
                    "installed": "yes" if manager.is_installed(spec) else "no",
                }
                for spec in CATALOG
            ],
            ["engine", "key", "size_mb", "license", "installed"],
        )
        return ExitCode.OK

    if action == "disk":
        usage = dict(manager.disk_usage())
        total = usage.pop("_total", 0)
        reporter.success(
            "\n".join(
                [
                    f"  {engine}: {size / 1_000_000:.1f} MB"
                    for engine, size in usage.items()
                ]
                + [f"  total: {total / 1_000_000:.1f} MB"]
            )
            or "  (nothing installed)",
            {"per_engine": usage, "total_bytes": total},
        )
        return ExitCode.OK

    spec = find_model(args.engine, args.key)  # type: ignore[attr-defined]
    if spec is None:
        reporter.failure(
            f"no model {args.engine}/{args.key} in the catalog. "  # type: ignore[attr-defined]
            "List them with `voxforge models list`.",
            code="not_found",
        )
        return ExitCode.NOT_FOUND

    # Shown before the download starts, per spec §5: the user sees the terms
    # before the bytes arrive, not after.
    reporter.note(f"{spec.display_name}")
    reporter.note(f"  licence: {spec.license}")
    reporter.note(f"  size:    {spec.total_bytes / 1_000_000:.1f} MB")

    last = [-1]

    def progress(update: object) -> None:
        fraction = getattr(update, "fraction", None)
        if fraction is None:
            return
        percent = int(fraction * 100)
        if percent != last[0] and percent % 5 == 0:
            last[0] = percent
            eta = getattr(update, "eta_seconds", None)
            suffix = f", {eta:.0f}s left" if eta else ""
            reporter.note(f"  {percent}%{suffix}")

    try:
        installed = manager.install(spec, on_progress=progress)
    except Exception as error:  # any download failure is reportable, not fatal
        reporter.failure(f"download failed: {error}", code="download_failed")
        return ExitCode.FAILURE

    reporter.success(
        f"Installed {spec.key} ({installed.size_bytes / 1_000_000:.1f} MB).",
        {"engine": spec.engine_id, "key": spec.key, "path": str(installed.directory)},
    )
    return ExitCode.OK
