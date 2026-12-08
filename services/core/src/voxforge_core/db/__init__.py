"""Persistence layer. See docs/decisions/ADR-010-persistence.md."""

from voxforge_core.db.agents import AgentBinding
from voxforge_core.db.base import Base, create_database_engine, session_scope
from voxforge_core.db.books import Batch, BookProject
from voxforge_core.db.dubs import Dub, DubSegment, DubSpeaker
from voxforge_core.db.jobs import Job, JobEvent, JobStage
from voxforge_core.db.models import ModelInstall, Take, Transcript, VoiceProfile

__all__ = [
    "AgentBinding",
    "Base",
    "Batch",
    "BookProject",
    "Dub",
    "DubSegment",
    "DubSpeaker",
    "Job",
    "JobEvent",
    "JobStage",
    "ModelInstall",
    "Take",
    "Transcript",
    "VoiceProfile",
    "create_database_engine",
    "session_scope",
]
