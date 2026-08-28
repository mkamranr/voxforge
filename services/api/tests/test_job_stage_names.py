"""The router's stage-name table matches the real job definitions.

``STAGE_NAMES`` is a hand-maintained mirror. The backend cannot build the job
definitions -- they need engines, which belong to the worker -- but it writes a
job's stage list when the job is submitted, so it has to know the names.

Nothing previously checked the copy against the original. Rename or reorder a
stage in a definition and the API keeps writing the old list: the job runs with
stage rows that do not match what the worker executes, the timeline shows the
wrong names, and no test fails. This is the same drift ADR-010's migration test
exists to catch, one layer up.
"""

from __future__ import annotations

from typing import Any, cast

import pytest

from voxforge_api.routers.jobs import STAGE_NAMES
from voxforge_core.jobs.definitions import JobDefinition
from voxforge_core.jobs.kinds import dub, synthesize, transcribe


def _definitions() -> dict[str, JobDefinition]:
    """Every job kind's real definition.

    The services are None: a definition only closes over them, and this test
    reads stage names rather than running a stage. Constructing the real
    services would mean starting engines to check a list of strings.
    """
    nothing = cast(Any, None)
    return {
        synthesize.KIND: synthesize.definition(nothing),
        transcribe.KIND: transcribe.definition(nothing),
        dub.KIND: dub.definition(dub.DubServices(nothing, nothing, nothing)),
    }


def test_every_job_kind_is_in_the_table() -> None:
    """A kind missing here is a kind the API refuses to submit."""
    assert set(STAGE_NAMES) == set(_definitions())


@pytest.mark.parametrize("kind", sorted(_definitions()))
def test_the_names_and_their_order_match(kind: str) -> None:
    """Order matters: stages are addressed by position in the store."""
    expected = tuple(stage.name for stage in _definitions()[kind].stages)
    assert STAGE_NAMES[kind] == expected
