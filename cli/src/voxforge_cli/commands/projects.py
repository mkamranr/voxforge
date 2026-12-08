"""``voxforge project export|import`` (ADR-030)."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from voxforge_cli.commands._context import Context
from voxforge_cli.exit_codes import ExitCode
from voxforge_core.db.base import create_database_engine
from voxforge_core.db.models import Base
from voxforge_core.projects import (
    ProjectRefused,
    export_project,
    import_limits,
    import_project,
)

__all__ = ["add_parsers", "cmd_project"]


def add_parsers(commands: Any) -> None:
    """Register ``project`` on the top-level parser."""
    project = commands.add_parser("project", help="move dubs and books as .voxproj")
    actions = project.add_subparsers(dest="project_action", required=True)
    export = actions.add_parser("export", help="write a dub or book to a file")
    export.add_argument("kind", choices=["dub", "book"])
    export.add_argument("id")
    export.add_argument("file", type=Path)
    export.add_argument(
        "--lean",
        action="store_true",
        help="leave rendered audio out; it is re-rendered on the other side",
    )
    opened = actions.add_parser("import", help="open a .voxproj here")
    opened.add_argument("file", type=Path)


def cmd_project(context: Context, args: argparse.Namespace) -> int:
    """Export or import."""
    reporter = context.reporter
    settings = context.settings
    db = create_database_engine(settings.database_path)
    Base.metadata.create_all(db)
    try:
        if args.project_action == "export":
            target = args.file
            if target.suffix != ".voxproj":
                target = target.with_name(target.name + ".voxproj")
            result = export_project(
                db, settings.data_dir, args.kind, args.id, target, lean=args.lean
            )
            if result.source_missing:
                reporter.warn("the source video is missing; the project carries none")
            reporter.success(
                f"wrote {result.path} ({result.size_bytes / 1e6:.1f} MB, "
                f"{result.audio_files} rendered pieces, {result.voices} voices)",
                {
                    "path": str(result.path),
                    "bytes": result.size_bytes,
                    "audio_files": result.audio_files,
                },
            )
            return int(ExitCode.OK)
        opened = import_project(
            db, settings.data_dir, args.file, import_limits(settings)
        )
        reporter.success(
            f"opened {opened.kind} {opened.project_id}: "
            f"{opened.voices_created} voices added, {opened.voices_reused} reused, "
            f"{opened.audio_files} rendered pieces",
            {
                "kind": opened.kind,
                "id": opened.project_id,
                "voices_created": opened.voices_created,
                "voices_reused": opened.voices_reused,
            },
        )
        return int(ExitCode.OK)
    except LookupError as error:
        reporter.failure(str(error), code="not_found")
        return int(ExitCode.NOT_FOUND)
    except ProjectRefused as error:
        reporter.failure(str(error), code="refused")
        return int(ExitCode.FAILURE)
    except FileNotFoundError as error:
        reporter.failure(f"no file {error.filename}", code="not_found")
        return int(ExitCode.NOT_FOUND)
    finally:
        db.dispose()
