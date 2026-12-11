"""Async SQLite Alembic migration environment."""

import asyncio
from logging.config import fileConfig

from alembic import context
from app.core.config import get_settings
from app.core.database import Base, create_sqlite_engine

# Import all module models so Base.metadata discovers every table for migrations.
from app.modules.auth_identity import models as _auth_models  # noqa: F401
from app.modules.channels import models as _channel_models  # noqa: F401
from app.modules.cms import models as _cms_models  # noqa: F401
from app.modules.creative_studio import models as _studio_models  # noqa: F401
from app.modules.crm import models as _crm_models  # noqa: F401
from app.modules.google_workspace import models as _google_models  # noqa: F401
from app.modules.hello_guy_ai import models as _ai_models  # noqa: F401
from app.modules.pms import models as _pms_models  # noqa: F401
from app.modules.webhooks_gateway import models as _webhook_models  # noqa: F401
from app.modules.workspace_ops import models as _ops_models  # noqa: F401
from sqlalchemy.engine import Connection

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode using configured SQLite URL."""
    settings = get_settings()
    context.configure(
        url=settings.database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        render_as_batch=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    """Execute migrations synchronously inside an async connection greenlet."""
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        render_as_batch=True,
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """Run migrations against async SQLite engine with NullPool."""
    settings = get_settings()
    settings.ensure_sqlite_parent_dir()
    engine = create_sqlite_engine(
        settings.database_url,
        busy_timeout_ms=settings.sqlite_busy_timeout_ms,
        use_null_pool=True,
    )
    async with engine.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await engine.dispose()


def run_migrations_online() -> None:
    """Run migrations in 'online' async mode."""
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
