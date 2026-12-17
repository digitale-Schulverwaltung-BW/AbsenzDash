import asyncio
from logging.config import fileConfig

from alembic import context
from alembic.runtime.migration import RevisionStep
from sqlalchemy import pool
from sqlalchemy.ext.asyncio import async_engine_from_config

import app.models  # noqa: F401  ensures all models are registered on Base.metadata
from app.core.config import settings
from app.core.migrations import find_blocking, has_user_tables, manual_step_required, parse_confirmed
from app.models.base import Base

config = context.config
# run_startup_migrations (Backend-Start) und Tests geben die Ziel-DB explizit mit, die CLI nimmt
# DATABASE_URL aus den Settings. "%" verdoppeln, da ConfigParser interpoliert.
database_url = config.attributes.get("database_url") or settings.database_url
config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))

# Logging nur bei CLI-Aufruf aus alembic.ini konfigurieren -- im laufenden Backend wuerde
# fileConfig die Logger der App deaktivieren (disable_existing_loggers).
if config.config_file_name is not None and not config.attributes.get("database_url"):
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    # Kein Guard fuer manuelle Schritte: --sql erzeugt nur ein Skript, das ein Admin selbst
    # prueft und ausfuehrt.
    url = config.get_main_option("sqlalchemy.url")
    context.configure(url=url, target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def _guard_manual_steps(connection) -> None:
    """Bricht ab, bevor irgendetwas angewendet wird, wenn ein Upgrade eine Revision mit
    REQUIRES_MANUAL_STEP enthaelt, die nicht per `-x bestaetigt=<rev>` bestaetigt ist.

    Die Schritte werden mit derselben Funktion berechnet, die run_migrations() gleich ausfuehrt
    (upgrade/downgrade/stamp liefern unterschiedliche Step-Typen) -- so greift der Guard nur fuer
    echte Upgrade-Schritte, nicht fuer downgrade oder stamp."""
    migration_context = context.get_context()
    heads = migration_context.get_current_heads()
    if not heads and not has_user_tables(connection):
        return  # frische, leere DB: nichts vorzubereiten
    migrations_fn = getattr(migration_context, "_migrations_fn", None)
    if migrations_fn is None:
        return
    upgrade_revisionen = [
        step.revision
        for step in migrations_fn(heads, migration_context)
        if isinstance(step, RevisionStep) and step.is_upgrade
    ]
    blocking = find_blocking(upgrade_revisionen, parse_confirmed(context.get_x_argument(as_dictionary=True)))
    if blocking is not None:
        raise manual_step_required(blocking)


def do_run_migrations(connection) -> None:
    # transaction_per_migration: jede Revision in eigener Transaktion -- bricht eine spaetere
    # Revision ab, bleiben die vorherigen angewendet (und alembic_version passt dazu).
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        transaction_per_migration=True,
    )
    _guard_manual_steps(connection)
    if connection.in_transaction():
        # Guard-Abfragen haben per Autobegin eine Transaktion geoeffnet -- schliessen, damit
        # Alembic seine Transaktionen pro Migration sauber selbst steuert.
        connection.commit()
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
