"""Alembic environment.

The database URL comes from ``voxforge_core.config`` rather than from
alembic.ini, so migrations always target the file the application actually uses.
A URL duplicated in a config file is a URL that eventually points somewhere
else.
"""

from __future__ import annotations

from logging.config import fileConfig
from pathlib import Path

from alembic import context

# Imported for the side effect of registering the tables on Base.metadata.
# Every model module has to appear here: one left out is a table autogenerate
# cannot see, which it reports as a table to be *dropped*.
import voxforge_core.db.agents
import voxforge_core.db.jobs
import voxforge_core.db.models  # noqa: F401
from voxforge_core.config import get_settings
from voxforge_core.db.base import Base, create_database_engine

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _database_path() -> str:
    settings = get_settings()
    settings.ensure_data_dirs()
    return str(settings.database_path)


def run_migrations_offline() -> None:
    """Emit SQL without a live connection."""
    context.configure(
        url=f"sqlite:///{_database_path()}",
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        # SQLite cannot ALTER most things in place; batch mode rewrites the
        # table instead. Without this, the first column change fails.
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations against a live connection."""
    connectable = create_database_engine(Path(_database_path()), echo=False)

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=True,
        )
        with context.begin_transaction():
            context.run_migrations()

    connectable.dispose(close=True)


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
