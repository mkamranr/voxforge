"""Row lookups shared by the job store and the stage writer.

Small enough to be tempting to duplicate, which is exactly why they are here:
two copies of "raise if missing" drift into one copy that returns None, and the
caller that forgets to check gets an AttributeError instead of a name.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from voxforge_core.db.jobs import Job, JobStage

__all__ = ["UnknownJob", "UnknownStage", "job_row", "stage_row", "stage_rows"]


class UnknownJob(LookupError):
    """No job with that id."""


class UnknownStage(LookupError):
    """No stage at that position in that job."""


def job_row(session: Session, job_id: str) -> Job:
    """The job, or raise :class:`UnknownJob`."""
    row = session.get(Job, job_id)
    if row is None:
        raise UnknownJob(job_id)
    return row


def stage_row(session: Session, job_id: str, position: int) -> JobStage:
    """One stage by position, or raise :class:`UnknownStage`."""
    row = session.scalar(
        select(JobStage).where(JobStage.job_id == job_id, JobStage.position == position)
    )
    if row is None:
        raise UnknownStage(f"{job_id}[{position}]")
    return row


def stage_rows(session: Session, job_id: str) -> list[JobStage]:
    """Every stage of a job, in order."""
    return list(
        session.scalars(
            select(JobStage)
            .where(JobStage.job_id == job_id)
            .order_by(JobStage.position)
        )
    )
