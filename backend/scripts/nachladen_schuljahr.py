"""Einmal-Skript: Fehlzeiten und Klassenbuch fuer ein VERGANGENES Schuljahr aus WebUntis nachladen.

Hintergrund: Der regulaere Sync ueberspringt Fehlzeiten/Klassenbuch-Eintraege von Schuelern, die
zum Sync-Zeitpunkt nicht in der ASV-CSV standen (z.B. bereits ausgeschiedene Abschlussklassen).
Der rueckwirkende Schuljahr-Historie-Import legt diese Schueler spaeter an und laedt seit
2026-12-02 automatisch nach -- fuer Schuljahre, die VORHER importiert wurden, holt dieses Skript
das nach (siehe app/services/schuljahr_nachladen_service.py). Sicher wiederholbar (reiner
Upsert, loescht nichts), loest keine Eskalationspruefung/Benachrichtigungen aus. Das aktuelle
Schuljahr wird abgelehnt (das pflegt der regulaere Sync).

Nutzung (im laufenden Backend-Container, waehrend gerade kein Sync laeuft):
    python -m scripts.nachladen_schuljahr --schuljahr-name 2025/2026
    python -m scripts.nachladen_schuljahr --schuljahr-id 28
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import async_session_factory
from app.integrations.webuntis_client import WebUntisClient
from app.models.schuljahr import Schuljahr
from app.schemas.admin import SchuljahrNachladenOut
from app.services import sync_lauf_service
from app.services.schuljahr_nachladen_service import NachladenNichtMoeglichError, nachladen_schuljahr

logger = logging.getLogger(__name__)


async def finde_schuljahr_id(db: AsyncSession, schuljahr_id: int | None, schuljahr_name: str | None) -> int:
    if schuljahr_id is not None:
        return schuljahr_id
    gefunden = (await db.execute(select(Schuljahr.id).where(Schuljahr.name == schuljahr_name))).scalars().all()
    if len(gefunden) != 1:
        bekannte = (await db.execute(select(Schuljahr.name).order_by(Schuljahr.start_datum))).scalars().all()
        raise NachladenNichtMoeglichError(
            f"Schuljahr '{schuljahr_name}' nicht eindeutig gefunden (bekannt: {', '.join(bekannte)})"
        )
    return gefunden[0]


def formatiere_ergebnis(ergebnis: SchuljahrNachladenOut) -> str:
    return (
        f"Schuljahr {ergebnis.schuljahr_name} (id={ergebnis.schuljahr_id}), Zeitraum {ergebnis.von}..{ergebnis.bis}\n"
        f"  Fehlzeiten:  {ergebnis.fehlzeiten_vorher} -> {ergebnis.fehlzeiten_nachher}"
        f" (+{ergebnis.fehlzeiten_nachher - ergebnis.fehlzeiten_vorher})\n"
        f"  Klassenbuch: {ergebnis.klassenbuch_vorher} -> {ergebnis.klassenbuch_nachher}"
        f" (+{ergebnis.klassenbuch_nachher - ergebnis.klassenbuch_vorher})\n"
        f"  Unbekannte WebUntis-studentIds (uebersprungen): {ergebnis.unbekannte_schueler_ids}"
    )


async def run(schuljahr_id: int | None, schuljahr_name: str | None) -> SchuljahrNachladenOut:
    async with async_session_factory() as db:
        # Das Skript laeuft in einem eigenen Prozess -- die In-Process-Sync-Sperre des Backends
        # greift hier nicht, daher Pruefung ueber die sync_lauf-Tabelle.
        if (await sync_lauf_service.get_sync_status(db)).laeuft:
            raise NachladenNichtMoeglichError("Es laeuft gerade ein Sync -- bitte nach dessen Ende erneut starten")
        ziel_id = await finde_schuljahr_id(db, schuljahr_id, schuljahr_name)
        async with WebUntisClient(settings) as client:
            return await nachladen_schuljahr(client, db, ziel_id)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    gruppe = parser.add_mutually_exclusive_group(required=True)
    gruppe.add_argument("--schuljahr-id", type=int)
    gruppe.add_argument("--schuljahr-name", help='z.B. "2025/2026"')
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO)
    try:
        ergebnis = asyncio.run(run(args.schuljahr_id, args.schuljahr_name))
    except NachladenNichtMoeglichError as exc:
        print(f"Abgebrochen: {exc}", file=sys.stderr)
        return 2
    print(formatiere_ergebnis(ergebnis))
    return 0


if __name__ == "__main__":
    sys.exit(main())
