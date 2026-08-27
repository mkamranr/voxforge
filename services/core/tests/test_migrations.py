"""Migrations produce the schema the models describe.

ADR-010 promised this test. Without it, a model can be edited without a
migration and the two drift apart silently: the test suite passes, because it
builds its tables from the models, while every real installation is running the
old schema. The failure surfaces in production as a missing column.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.command import upgrade
from alembic.config import Config
from alembic.migration import MigrationContext

from voxforge_core.config import get_settings
from voxforge_core.db import Base, create_database_engine

REPO_ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def alembic_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Config:
    monkeypatch.setenv("VOXFORGE_DATA_DIR", str(tmp_path))
    # env.py resolves the database path through get_settings(), which is
    # lru_cached. Without clearing it, the migration runs against whatever
    # directory some earlier test cached -- and this test then inspects an
    # empty database and reports drift that does not exist.
    get_settings.cache_clear()
    config = Config(str(REPO_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(REPO_ROOT / "services/core/alembic"))
    return config


def test_migrations_run_forward_on_an_empty_database(
    alembic_config: Config, tmp_path: Path
) -> None:
    upgrade(alembic_config, "head")
    assert (tmp_path / "voxforge.db").is_file()


def test_the_migrated_schema_matches_the_models(
    alembic_config: Config, tmp_path: Path
) -> None:
    """The drift check.

    Runs the migrations, then asks Alembic what it *would* generate against the
    result. An empty answer means the migrations and the models agree. A
    non-empty one is printed in full, because "they differ" is not actionable
    and "the take table is missing column X" is.
    """
    upgrade(alembic_config, "head")

    engine = create_database_engine(tmp_path / "voxforge.db")
    with engine.connect() as connection:
        context = MigrationContext.configure(
            connection, opts={"compare_type": True, "compare_server_default": True}
        )
        differences = compare_metadata(context, Base.metadata)

    # alembic_version is Alembic's own bookkeeping and is not in our metadata.
    relevant = [
        difference
        for difference in differences
        if "alembic_version" not in str(difference)
    ]

    assert relevant == [], (
        "migrations and models have drifted. Run:\n"
        "  uv run alembic revision --autogenerate -m '<what changed>'\n\n"
        f"differences:\n{chr(10).join(str(d) for d in relevant)}"
    )


def test_there_is_exactly_one_migration_head(alembic_config: Config) -> None:
    """Two heads mean two branches nobody merged.

    Cheap to check now, confusing to diagnose later when `upgrade head` fails
    on a machine that has one branch applied and not the other.
    """
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(alembic_config)
    heads = script.get_heads()
    assert len(heads) == 1, f"expected one head, found {heads}"


def test_every_migration_is_reachable_from_base(alembic_config: Config) -> None:
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(alembic_config)
    revisions = list(script.walk_revisions())
    assert revisions, "no migrations found"
    # walk_revisions traverses from head to base; a gap raises rather than
    # returning a short list, so reaching base at all is the assertion.
    assert revisions[-1].down_revision is None
