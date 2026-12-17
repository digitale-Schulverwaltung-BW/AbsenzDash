"""Alembic-Migrationen: automatisches Anwenden beim Backend-Start plus Schutz vor Migrationen,
die einen manuellen Vorbereitungsschritt brauchen.

Markierung: Ein Revisionsmodul unter alembic/versions/, vor dessen Anwendung ein Admin etwas von
Hand tun muss (z.B. Daten sichern, die die Migration verwirft), definiert auf Modulebene

    REQUIRES_MANUAL_STEP = \"\"\"...Anleitung...\"\"\"

Solche Revisionen werden NIE automatisch angewendet:
- `run_startup_migrations` (Backend-Start) wendet alles bis VOR die erste markierte Revision an
  und bricht dann mit `ManualStepRequired` ab (Backend startet nicht).
- Der Guard in alembic/env.py verhindert dasselbe auch bei einem manuellen `alembic upgrade`,
  solange die Revision nicht per `-x bestaetigt=<rev>` als erledigt bestaetigt wurde.

Ausnahme: frische, leere Datenbank (keine Tabellen) -- dort gibt es nichts vorzubereiten, alles
wird bis head angewendet.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Iterable

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import Script, ScriptDirectory
from alembic.util import CommandError
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import settings

logger = logging.getLogger(__name__)

BACKEND_DIR = Path(__file__).resolve().parents[2]

# Fester Schluessel fuer pg_advisory_lock: verhindert, dass zwei gleichzeitig startende
# Backend-Instanzen parallel migrieren ("AbsenzMi" als ASCII, passt in bigint).
MIGRATION_LOCK_ID = 0x416273656E7A4D69

# Schluessel fuer `-x bestaetigt=<rev>[,<rev>...]`
X_ARG_BESTAETIGT = "bestaetigt"


class MigrationError(RuntimeError, CommandError):
    """Migration konnte nicht (vollstaendig) angewendet werden.

    Erbt zusaetzlich von alembic.util.CommandError, damit die Alembic-CLI die Meldung als
    `FAILED: ...` ausgibt statt eines Tracebacks."""


class ManualStepRequired(MigrationError):
    """Eine ausstehende Revision braucht vorher einen manuellen Schritt des Admins."""

    def __init__(self, revision: str, doc: str | None, instructions: str) -> None:
        self.revision = revision
        self.doc = doc
        self.instructions = instructions
        super().__init__(self._build_message())

    def _build_message(self) -> str:
        titel = f" ({self.doc})" if self.doc else ""
        anleitung = self.instructions.strip()
        return (
            f"Migration angehalten: Revision {self.revision}{titel} braucht einen manuellen "
            f"Vorbereitungsschritt und wird daher ohne Bestaetigung nicht angewendet (weder beim "
            f"Backend-Start noch per `alembic upgrade`).\n"
            f"\n"
            f"--- Manueller Schritt ---\n"
            f"{anleitung}\n"
            f"--- Ende ---\n"
            f"\n"
            f"Danach weitermachen (mit `bestaetigt` bestaetigst du: \"Ich habe den Schritt "
            f"erledigt\"):\n"
            f"  docker compose -f backend/docker-compose.yml run --rm backend alembic "
            f"-x {X_ARG_BESTAETIGT}={self.revision} upgrade head\n"
            f"  docker compose -f backend/docker-compose.yml up -d\n"
            f"\n"
            f"Hinweis: AUTO_MIGRATE=false ist kein Weg drumherum -- dieselbe Sperre gilt auch "
            f"fuer ein manuelles `alembic upgrade`."
        )


def alembic_config(database_url: str | None = None) -> Config:
    """Alembic-Config aus backend/alembic.ini, unabhaengig vom aktuellen Arbeitsverzeichnis."""
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    if database_url is not None:
        config.attributes["database_url"] = database_url
    return config


def manual_step(script_revision: Script) -> str | None:
    """Anleitung des manuellen Schritts einer Revision, oder None wenn sie unmarkiert ist."""
    module = getattr(script_revision, "module", None)
    anleitung = getattr(module, "REQUIRES_MANUAL_STEP", None)
    if isinstance(anleitung, str) and anleitung.strip():
        return anleitung
    return None


def pending_revisions(script: ScriptDirectory, current: str | None, target: str = "head") -> list[Script]:
    """Revisionen zwischen `current` (exklusiv, None = leere DB) und `target` (inklusiv),
    in Anwendungsreihenfolge (aelteste zuerst)."""
    revisions = list(script.iterate_revisions(target, current if current is not None else "base"))
    revisions.reverse()
    return revisions


def find_blocking(pending: Iterable[Script], confirmed: set[str]) -> Script | None:
    """Erste markierte Revision aus `pending`, die nicht in `confirmed` steht."""
    for revision in pending:
        if manual_step(revision) is not None and revision.revision not in confirmed:
            return revision
    return None


def parse_confirmed(x_args: dict[str, str] | None) -> set[str]:
    """`-x bestaetigt=<rev>[,<rev>...]` (aus `context.get_x_argument(as_dictionary=True)`)
    als Menge von Revisions-IDs."""
    if not x_args:
        return set()
    roh = x_args.get(X_ARG_BESTAETIGT, "") or ""
    return {teil.strip() for teil in roh.split(",") if teil.strip()}


def manual_step_required(revision: Script) -> ManualStepRequired:
    return ManualStepRequired(revision.revision, revision.doc, manual_step(revision) or "")


def has_user_tables(sync_connection) -> bool:
    """True, wenn im Schema `public` Tabellen ausser alembic_version existieren."""
    tabellen = set(inspect(sync_connection).get_table_names(schema="public"))
    tabellen.discard("alembic_version")
    return bool(tabellen)


def _read_db_state(sync_connection) -> tuple[str | None, bool]:
    current = MigrationContext.configure(sync_connection).get_current_revision()
    return current, has_user_tables(sync_connection)


async def run_startup_migrations(engine: AsyncEngine, *, database_url: str | None = None) -> list[str]:
    """Beim Backend-Start ausstehende Migrationen anwenden (ausser AUTO_MIGRATE=false).

    Gibt die IDs der angewendeten Revisionen zurueck (aelteste zuerst). Wirft
    `ManualStepRequired`, wenn vor einer markierten Revision angehalten wurde, und
    `MigrationError` bei allen anderen Problemen -- in beiden Faellen soll der Start abbrechen.
    """
    url = database_url or engine.url.render_as_string(hide_password=False)
    config = alembic_config(url)
    script = ScriptDirectory.from_config(config)
    head = script.get_current_head()

    if not settings.auto_migrate:
        async with engine.connect() as conn:
            current, _ = await conn.run_sync(_read_db_state)
        if current != head:
            logger.warning(
                "Datenbank-Schema ist NICHT aktuell (Alembic-Revision der DB: %s, vom Code erwartet: %s) "
                "und AUTO_MIGRATE=false. `alembic upgrade head` ausfuehren, bevor produktiv genutzt "
                "wird -- Revisionen mit manuellem Vorbereitungsschritt haelt Alembic selbst an "
                "(siehe docs/deployment.md).",
                current,
                head,
            )
        return []

    lock_conn = await engine.connect()
    try:
        await lock_conn.execution_options(isolation_level="AUTOCOMMIT")
        await lock_conn.execute(text("SELECT pg_advisory_lock(:id)"), {"id": MIGRATION_LOCK_ID})
        try:
            return await _migrate_locked(lock_conn, config, script)
        finally:
            await lock_conn.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": MIGRATION_LOCK_ID})
    finally:
        await lock_conn.close()


async def _migrate_locked(conn, config: Config, script: ScriptDirectory) -> list[str]:
    try:
        current, tabellen_vorhanden = await conn.run_sync(_read_db_state)
    except Exception as exc:  # noqa: BLE001
        raise MigrationError(f"Alembic-Revision der Datenbank konnte nicht gelesen werden: {exc}") from exc

    if current is None and tabellen_vorhanden:
        raise MigrationError(
            "Die Datenbank hat Tabellen, aber keine Alembic-Revision (Tabelle alembic_version fehlt "
            "oder ist leer). Automatisches Migrieren ist hier nicht sicher. Bitte von Hand pruefen, "
            "welchem Stand das Schema entspricht, und ihn mit `alembic stamp <rev>` setzen, z.B.\n"
            "  docker compose -f backend/docker-compose.yml run --rm backend alembic stamp <rev>"
        )

    try:
        pending = pending_revisions(script, current)
    except Exception as exc:  # noqa: BLE001 - z.B. unbekannte Revision in der DB
        raise MigrationError(
            f"Ausstehende Migrationen konnten nicht bestimmt werden (Revision der DB: {current}): {exc}"
        ) from exc

    if not pending:
        logger.info("Datenbank-Schema ist aktuell (Revision %s)", current)
        return []

    frisch = current is None
    blocking = None if frisch else find_blocking(pending, confirmed=set())

    if blocking is None:
        target = "head"
        anzuwenden = pending
    else:
        target = blocking.down_revision
        if not isinstance(target, str):  # Merge-Revision -- im linearen Verlauf nicht erwartet
            target = current
        anzuwenden = pending[: pending.index(blocking)]

    angewendet: list[str] = []
    if anzuwenden:
        if frisch:
            logger.info("Leere Datenbank -- wende alle %d Migrationen an", len(anzuwenden))
        try:
            await asyncio.to_thread(command.upgrade, config, target)
        except ManualStepRequired:
            raise
        except Exception as exc:  # noqa: BLE001
            raise MigrationError(f"Migration fehlgeschlagen: {exc}") from exc
        finally:
            # Mit transaction_per_migration=True bleiben erfolgreich angewendete Revisionen auch
            # bei einem spaeteren Fehler bestehen -- tatsaechlichen Stand neu lesen.
            neu, _ = await conn.run_sync(_read_db_state)
            for revision in anzuwenden:
                angewendet.append(revision.revision)
                if revision.revision == neu:
                    break
            else:
                angewendet = []
        for revision in angewendet:
            logger.info("Migration angewendet: %s (%s)", revision, script.get_revision(revision).doc)

    if blocking is not None:
        fehler = manual_step_required(blocking)
        logger.error("%s", fehler)
        raise fehler

    logger.info("Datenbank-Schema ist aktuell (Revision %s)", angewendet[-1] if angewendet else current)
    return angewendet
