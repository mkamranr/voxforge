"""``.voxproj``: dubs and books as one portable, diffable file (ADR-030)."""

from voxforge_core.archives import Limits
from voxforge_core.config import Settings
from voxforge_core.projects.exporting import ExportResult, Kind, export_project
from voxforge_core.projects.format import FORMAT_VERSION
from voxforge_core.projects.importing import (
    ImportResult,
    ProjectRefused,
    import_project,
)
from voxforge_core.projects.migrations import NewerFormat

__all__ = [
    "FORMAT_VERSION",
    "ExportResult",
    "ImportResult",
    "Kind",
    "NewerFormat",
    "ProjectRefused",
    "export_project",
    "import_limits",
    "import_project",
]


def import_limits(settings: Settings) -> Limits:
    """How large a project may be: one upload per member, twice that in all."""
    biggest = settings.max_upload_bytes
    return Limits(members=200_000, member_bytes=biggest, total_bytes=2 * biggest)
