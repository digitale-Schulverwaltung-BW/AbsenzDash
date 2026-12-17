"""Tests fuer app/core/migrations.py und den Guard in alembic/env.py.

Laufen gegen eine eigene, temporaere Postgres-Datenbank (absenzdash_migtest_<zufall>), nie gegen
die gemeinsame Test-DB -- dort legt conftest das Schema per Base.metadata an, nicht per Alembic.
"""

import argparse
import asyncio
import logging
import uuid

import pytest
import pytest_asyncio
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from app.core import migrations
from app.core.config import settings
from app.core.migrations import (
    ManualStepRequired,
    MigrationError,
    alembic_config,
    find_blocking,
    manual_step,
    parse_confirmed,
    pending_revisions,
    run_startup_migrations,
)

MARKIERT = "b8e759ca46a8"
VOR_MARKIERT = "bc7ae769066b"  # down_revision von MARKIERT
VOR_VOR_MARKIERT = "c5cfcd490245"  # down_revision von VOR_MARKIERT
NACH_MARKIERT = "7a2c0d9d6057"  # erste Revision nach MARKIERT


def _script() -> ScriptDirectory:
    return ScriptDirectory.from_config(alembic_config())


HEAD = _script().get_current_head()


@pytest_asyncio.fixture
async def temp_db():
    """Leere, temporaere Datenbank; liefert (AsyncEngine, URL-String)."""
    basis_url = make_url(settings.database_url)
    db_name = f"absenzdash_migtest_{uuid.uuid4().hex[:12]}"
    url = basis_url.set(database=db_name).render_as_string(hide_password=False)

    admin_engine = create_async_engine(basis_url, isolation_level="AUTOCOMMIT")
    async with admin_engine.connect() as conn:
        await conn.execute(text(f'CREATE DATABASE "{db_name}"'))

    engine = create_async_engine(url)
    try:
        yield engine, url
    finally:
        await engine.dispose()
        async with admin_engine.connect() as conn:
            await conn.execute(text(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)'))
        await admin_engine.dispose()


async def _upgrade(url: str, target: str, bestaetigt: str | None = None) -> None:
    config = alembic_config(url)
    if bestaetigt is not None:
        # So landet `-x bestaetigt=...` von der CLI in config.cmd_opts.x
        config.cmd_opts = argparse.Namespace(x=[f"bestaetigt={bestaetigt}"])
    await asyncio.to_thread(command.upgrade, config, target)


async def _current(engine) -> str | None:
    async with engine.connect() as conn:
        existiert = (await conn.execute(text("SELECT to_regclass('public.alembic_version')"))).scalar()
        if existiert is None:
            return None
        return (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalar_one_or_none()


async def _tabellen(engine) -> set[str]:
    async with engine.connect() as conn:
        result = await conn.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))
        return {row[0] for row in result}


@pytest.fixture
def auto_migrate(monkeypatch):
    monkeypatch.setattr(settings, "auto_migrate", True)


# --- Unit-Tests ----------------------------------------------------------------------------------


def test_parse_confirmed():
    assert parse_confirmed(None) == set()
    assert parse_confirmed({}) == set()
    assert parse_confirmed({"anderes": "x"}) == set()
    assert parse_confirmed({"bestaetigt": "abc"}) == {"abc"}
    assert parse_confirmed({"bestaetigt": " abc, def ,,"}) == {"abc", "def"}
    assert parse_confirmed({"bestaetigt": ""}) == set()


def test_find_blocking_und_einzige_markierung():
    script = _script()
    alle = pending_revisions(script, None)
    assert alle[-1].revision == HEAD
    assert alle[0].down_revision is None

    markierte = [rev.revision for rev in alle if manual_step(rev) is not None]
    assert markierte == [MARKIERT]
    assert "nutzer_bereich" in manual_step(script.get_revision(MARKIERT))

    assert find_blocking(alle, set()).revision == MARKIERT
    assert find_blocking(alle, {MARKIERT}) is None
    assert find_blocking(pending_revisions(script, MARKIERT), set()) is None


def test_pending_revisions_reihenfolge():
    pending = pending_revisions(_script(), VOR_VOR_MARKIERT)
    assert [rev.revision for rev in pending[:3]] == [VOR_MARKIERT, MARKIERT, NACH_MARKIERT]
    assert pending_revisions(_script(), HEAD) == []


def test_manual_step_required_meldung():
    fehler = migrations.manual_step_required(_script().get_revision(MARKIERT))
    meldung = str(fehler)
    assert fehler.revision == MARKIERT
    assert MARKIERT in meldung
    assert f"alembic -x bestaetigt={MARKIERT} upgrade head" in meldung
    assert "docker compose -f backend/docker-compose.yml up -d" in meldung
    assert "AUTO_MIGRATE=false" in meldung


# --- Startup-Runner gegen echte Postgres-DB ------------------------------------------------------


async def test_leere_db_wird_bis_head_migriert(temp_db, auto_migrate):
    engine, url = temp_db

    angewendet = await run_startup_migrations(engine, database_url=url)

    assert await _current(engine) == HEAD
    # Frische DB: die markierte Revision wird ohne Halt mit angewendet
    assert MARKIERT in angewendet
    assert angewendet == [rev.revision for rev in pending_revisions(_script(), None)]


async def test_nichts_ausstehend(temp_db, auto_migrate, caplog):
    engine, url = temp_db
    await _upgrade(url, "head")
    tabellen_vorher = await _tabellen(engine)

    with caplog.at_level(logging.INFO, logger="app.core.migrations"):
        angewendet = await run_startup_migrations(engine, database_url=url)

    assert angewendet == []
    assert await _current(engine) == HEAD
    assert await _tabellen(engine) == tabellen_vorher
    assert f"Datenbank-Schema ist aktuell (Revision {HEAD})" in caplog.text


async def test_normal_ausstehende_migrationen(temp_db, auto_migrate):
    engine, url = temp_db
    await _upgrade(url, NACH_MARKIERT)
    assert await _current(engine) == NACH_MARKIERT

    angewendet = await run_startup_migrations(engine, database_url=url)

    assert await _current(engine) == HEAD
    assert angewendet == [rev.revision for rev in pending_revisions(_script(), NACH_MARKIERT)]


async def test_halt_vor_markierter_revision(temp_db, auto_migrate, caplog):
    engine, url = temp_db
    await _upgrade(url, VOR_VOR_MARKIERT)

    with caplog.at_level(logging.INFO, logger="app.core.migrations"):
        with pytest.raises(ManualStepRequired) as exc_info:
            await run_startup_migrations(engine, database_url=url)

    assert exc_info.value.revision == MARKIERT
    assert f"-x bestaetigt={MARKIERT}" in str(exc_info.value)
    assert await _current(engine) == VOR_MARKIERT
    assert f"Migration angewendet: {VOR_MARKIERT}" in caplog.text
    assert any(r.levelno == logging.ERROR and MARKIERT in r.getMessage() for r in caplog.records)

    # Zweiter Start: steht direkt davor -- wendet nichts an, haelt erneut
    with pytest.raises(ManualStepRequired):
        await run_startup_migrations(engine, database_url=url)
    assert await _current(engine) == VOR_MARKIERT


async def test_cli_guard_ohne_und_mit_bestaetigung(temp_db):
    engine, url = temp_db
    await _upgrade(url, VOR_MARKIERT)

    with pytest.raises(ManualStepRequired) as exc_info:
        await _upgrade(url, "head")
    assert exc_info.value.revision == MARKIERT
    assert await _current(engine) == VOR_MARKIERT

    # Bestaetigung einer anderen Revision hilft nicht
    with pytest.raises(ManualStepRequired):
        await _upgrade(url, "head", bestaetigt="deadbeef")
    assert await _current(engine) == VOR_MARKIERT

    await _upgrade(url, "head", bestaetigt=MARKIERT)
    assert await _current(engine) == HEAD


async def test_cli_guard_greift_nicht_bei_downgrade_und_stamp(temp_db):
    engine, url = temp_db
    await _upgrade(url, "head")

    await asyncio.to_thread(command.downgrade, alembic_config(url), VOR_MARKIERT)
    assert await _current(engine) == VOR_MARKIERT

    await asyncio.to_thread(command.stamp, alembic_config(url), NACH_MARKIERT)
    assert await _current(engine) == NACH_MARKIERT


async def test_auto_migrate_false_wendet_nichts_an(temp_db, monkeypatch, caplog):
    engine, url = temp_db
    monkeypatch.setattr(settings, "auto_migrate", False)

    with caplog.at_level(logging.WARNING, logger="app.core.migrations"):
        angewendet = await run_startup_migrations(engine, database_url=url)

    assert angewendet == []
    assert await _current(engine) is None
    assert await _tabellen(engine) == set()
    assert "NICHT aktuell" in caplog.text


async def test_fehlgeschlagene_migration(temp_db, auto_migrate, monkeypatch):
    engine, url = temp_db

    def _kaputt(config, target):
        raise RuntimeError("kaputt")

    monkeypatch.setattr(migrations.command, "upgrade", _kaputt)

    with pytest.raises(MigrationError, match="Migration fehlgeschlagen: kaputt"):
        await run_startup_migrations(engine, database_url=url)


async def test_tabellen_ohne_alembic_revision(temp_db, auto_migrate):
    engine, url = temp_db
    async with engine.begin() as conn:
        await conn.execute(text("CREATE TABLE fremd (id INTEGER PRIMARY KEY)"))

    with pytest.raises(MigrationError, match="alembic stamp"):
        await run_startup_migrations(engine, database_url=url)
    assert await _current(engine) is None
