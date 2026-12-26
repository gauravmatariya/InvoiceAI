"""Alembic migration environment configured from InvoiceAI Settings."""

from __future__ import annotations

from logging.config import fileConfig

from sqlalchemy import engine_from_config, pool

from alembic import context
from backend.app import models  # noqa: F401 - register ORM metadata
from backend.app.config import get_settings
from backend.app.db import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def get_url() -> str:
    settings = get_settings()
    raw_direct = (settings.direct_database_url or settings.postgres_url_non_pooling or "").strip()
    if raw_direct:
        if raw_direct.startswith("postgres://"):
            return raw_direct.replace("postgres://", "postgresql+psycopg://", 1)
        if raw_direct.startswith("postgresql://") and "+psycopg" not in raw_direct:
            return raw_direct.replace("postgresql://", "postgresql+psycopg://", 1)
        return raw_direct
    return settings.effective_database_url


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url") or get_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    cfg_section = config.get_section(config.config_ini_section, {})
    override_url = config.get_main_option("sqlalchemy.url")
    # If invoked with default placeholder sqlite url in alembic.ini and env sets DATABASE_URL, prefer env
    env_url = get_url()
    if not override_url or override_url == "sqlite:///./invoiceai_dev.db":
        cfg_section["sqlalchemy.url"] = env_url

    connectable = engine_from_config(
        cfg_section,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
