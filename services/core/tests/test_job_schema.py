"""Job schema invariants, enforced by the database rather than by the store.

Straight at the tables, bypassing every application code path, for the same
reason test_db_schema.py does: a rule only the service layer enforces is a rule
a future code path can forget.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

from voxforge_core.db.base import create_database_engine, session_scope
from voxforge_core.db.jobs import Base, Job, JobEvent, JobStage
from voxforge_core.jobs.state import JobState, StageState


@pytest.fixture
def engine(tmp_path: Path) -> Engine:
    created = create_database_engine(tmp_path / "jobs.db")
    Base.metadata.create_all(created)
    return created


def add_job(engine: Engine, **overrides: object) -> str:
    values: dict[str, object] = {"kind": "synthesize", "state": JobState.QUEUED.value}
    values.update(overrides)
    with session_scope(engine) as session:
        job = Job(**values)
        session.add(job)
        session.flush()
        return job.id


def test_an_unknown_state_is_rejected(engine: Engine) -> None:
    """Otherwise the enum is advice to the ORM and nothing to the database."""
    with pytest.raises(IntegrityError, match="ck_job_state"):
        add_job(engine, state="whenever")


def test_a_terminal_job_must_have_a_finish_time(engine: Engine) -> None:
    """A finished job with no finish time looks perpetually in flight.

    That surfaces as a wrong duration rather than as an error, which is why it
    is worth a constraint.
    """
    with pytest.raises(IntegrityError, match="ck_job_finished_at_matches_state"):
        add_job(engine, state=JobState.SUCCEEDED.value)


def test_a_live_job_must_not_have_one(engine: Engine) -> None:
    with pytest.raises(IntegrityError, match="ck_job_finished_at_matches_state"):
        add_job(engine, state=JobState.RUNNING.value, finished_at=datetime.now(UTC))


def test_a_sequence_number_is_never_handed_out_twice(engine: Engine) -> None:
    job_id = add_job(engine)
    with session_scope(engine) as session:
        session.add(JobEvent(job_id=job_id, seq=0, type="job.log"))
    # SQLite names the columns rather than the constraint for a UNIQUE
    # violation, so the assertion matches what it actually says.
    with (
        pytest.raises(IntegrityError, match=r"job_event\.job_id, job_event\.seq"),
        session_scope(engine) as session,
    ):
        session.add(JobEvent(job_id=job_id, seq=0, type="job.log"))


def test_two_jobs_may_each_have_their_own_sequence_zero(engine: Engine) -> None:
    """Sequence numbers are per job, so this must not collide."""
    first, second = add_job(engine), add_job(engine)
    with session_scope(engine) as session:
        session.add(JobEvent(job_id=first, seq=0, type="job.log"))
        session.add(JobEvent(job_id=second, seq=0, type="job.log"))


def test_stage_positions_are_unique_within_a_job(engine: Engine) -> None:
    """Order is data, not the order rows happen to come back in."""
    job_id = add_job(engine)
    with (
        pytest.raises(IntegrityError, match=r"job_stage\.job_id, job_stage\.position"),
        session_scope(engine) as session,
    ):
        session.add(JobStage(job_id=job_id, position=0, name="a"))
        session.add(JobStage(job_id=job_id, position=0, name="b"))


def test_a_stage_cannot_do_more_items_than_it_has(engine: Engine) -> None:
    """The likeliest way a resume goes wrong is by double-counting."""
    job_id = add_job(engine)
    with (
        pytest.raises(IntegrityError, match="ck_job_stage_items_within_total"),
        session_scope(engine) as session,
    ):
        session.add(
            JobStage(
                job_id=job_id,
                position=0,
                name="render",
                items_total=3,
                items_done=4,
            )
        )


def test_an_unbounded_stage_may_count_freely(engine: Engine) -> None:
    """items_total is often unknown until an earlier stage has run."""
    job_id = add_job(engine)
    with session_scope(engine) as session:
        session.add(JobStage(job_id=job_id, position=0, name="render", items_done=99))


def test_negative_counters_are_rejected(engine: Engine) -> None:
    job_id = add_job(engine)
    for column, constraint in (
        ("items_done", "ck_job_stage_items_done"),
        ("position", "ck_job_stage_position"),
    ):
        with (
            pytest.raises(IntegrityError, match=constraint),
            session_scope(engine) as session,
        ):
            session.add(
                JobStage(**{"job_id": job_id, "position": 0, "name": "x", column: -1})
            )


def test_deleting_a_job_takes_its_stages_and_events(engine: Engine) -> None:
    """Relies on the foreign_keys pragma actually being on (ADR-010)."""
    job_id = add_job(engine)
    with session_scope(engine) as session:
        session.add(JobStage(job_id=job_id, position=0, name="render"))
        session.add(JobEvent(job_id=job_id, seq=0, type="job.log"))

    with session_scope(engine) as session:
        session.execute(text("DELETE FROM job WHERE id = :id"), {"id": job_id})

    with session_scope(engine) as session:
        assert session.query(JobStage).count() == 0
        assert session.query(JobEvent).count() == 0


def test_an_unknown_stage_state_is_rejected(engine: Engine) -> None:
    job_id = add_job(engine)
    with (
        pytest.raises(IntegrityError, match="ck_job_stage_state"),
        session_scope(engine) as session,
    ):
        session.add(JobStage(job_id=job_id, position=0, name="x", state="maybe"))


def test_every_state_the_enum_names_is_accepted(engine: Engine) -> None:
    """The constraint is rendered from the enum; this proves they agree.

    Adding a member without a migration would otherwise fail at runtime, on
    whichever job first reached the new state.
    """
    for state in JobState:
        finished = (
            datetime.now(UTC)
            if state in {JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELLED}
            else None
        )
        add_job(engine, state=state.value, finished_at=finished)

    job_id = add_job(engine)
    with session_scope(engine) as session:
        for position, stage_state in enumerate(StageState):
            session.add(
                JobStage(
                    job_id=job_id,
                    position=position,
                    name=stage_state.value,
                    state=stage_state.value,
                )
            )


def test_timestamps_survive_a_round_trip_with_their_timezone(
    engine: Engine,
) -> None:
    """SQLite drops tzinfo; UtcDateTime puts it back.

    Not cosmetic. FastAPI serialises a naive datetime without an offset, and a
    browser parses that as *local* time -- four hours out on the machine this
    was found on, and differently wrong everywhere else. Found by reading an
    end-to-end HTTP response, because every test until now compared datetimes
    to other datetimes from the same source and so could not see it.
    """
    job_id = add_job(engine)

    with session_scope(engine) as session:
        stored = session.get(Job, job_id)
        assert stored is not None
        assert stored.created_at.tzinfo is not None
        assert stored.created_at.utcoffset() == timedelta(0)


def test_a_naive_write_is_taken_as_utc(engine: Engine) -> None:
    """Assumed, not guessed at from the local zone.

    Guessing would make the same database mean different things on two
    machines, which is the worse of the two failure modes.
    """
    naive = datetime(2026, 8, 27, 12, 0, 0)  # deliberately naive
    job_id = add_job(engine, state=JobState.QUEUED.value, created_at=naive)

    with session_scope(engine) as session:
        stored = session.get(Job, job_id)
        assert stored is not None
        assert stored.created_at == datetime(2026, 8, 27, 12, 0, 0, tzinfo=UTC)


def test_an_aware_write_is_converted_rather_than_stripped(engine: Engine) -> None:
    """A caller in another zone must not have their timestamp shifted."""
    tokyo = timezone(timedelta(hours=9))
    job_id = add_job(engine, created_at=datetime(2026, 8, 27, 21, 0, 0, tzinfo=tokyo))

    with session_scope(engine) as session:
        stored = session.get(Job, job_id)
        assert stored is not None
        assert stored.created_at == datetime(2026, 8, 27, 12, 0, 0, tzinfo=UTC)
