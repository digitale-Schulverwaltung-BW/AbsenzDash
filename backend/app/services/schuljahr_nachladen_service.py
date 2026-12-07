"""Fehlzeiten/Klassenbuch fuer ein VERGANGENES Schuljahr nachladen.

Hintergrund: sync_fehlzeiten/sync_klassenbuch loesen WebUntis-studentIds ueber
Schueler.externe_id auf und ueberspringen unbekannte IDs. Schueler, die zum Zeitpunkt des
(initialen) Syncs nicht in der ASV-CSV standen (z.B. bereits ausgeschiedene Abschlussklassen),
haben deshalb keine Fehlzeiten. Der rueckwirkende Historie-Import legt diese Schueler spaeter
an -- dieses Modul holt danach deren Fehlzeiten/Klassenbuch fuer das betreffende Schuljahr nach.

Sicher wiederholbar: beide Sync-Funktionen upserten nur und loeschen nie. Es wird bewusst KEINE
Eskalationspruefung (pruefe_schwellwerte) ausgeloest -- die betrifft nur das aktuelle Schuljahr,
das ausschliesslich der regulaere Sync pflegt (deshalb wird das aktuelle Schuljahr abgelehnt).
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.integrations.webuntis_client import WebUntisClient
from app.models.audit_log import AuditLog
from app.models.einstellung import Einstellung
from app.models.fehlzeit import Fehlzeit
from app.models.klassenbuch_eintrag import KlassenbuchEintrag
from app.models.schuljahr import Schuljahr
from app.schemas.admin import SchuljahrNachladenOut
from app.services.webuntis_fehlzeit_sync import sync_fehlzeiten
from app.services.webuntis_klassenbuch_sync import sync_klassenbuch

logger = logging.getLogger(__name__)


class NachladenNichtMoeglichError(ValueError):
    """Schuljahr unbekannt, aktuelles Schuljahr oder noch nicht begonnen."""


async def _zaehle_fehlzeiten(db: AsyncSession, von: date, bis: date) -> int:
    return (
        await db.execute(select(func.count()).select_from(Fehlzeit).where(Fehlzeit.datum.between(von, bis)))
    ).scalar_one()


async def _zaehle_klassenbuch(db: AsyncSession, von: date, bis: date) -> int:
    # Diagnose-Gesamtzahl fuer das Nachlade-Ergebnis: bewusst ALLE Eintraege, unabhaengig von
    # ClassregCategory.zaehlt.
    return (
        await db.execute(
            select(func.count()).select_from(KlassenbuchEintrag).where(KlassenbuchEintrag.datum.between(von, bis))
        )
    ).scalar_one()


async def pruefe_schuljahr(db: AsyncSession, schuljahr_id: int, heute: date | None = None) -> Schuljahr:
    """Liefert das Schuljahr oder wirft NachladenNichtMoeglichError."""
    heute = heute or datetime.now(timezone.utc).date()
    schuljahr = await db.get(Schuljahr, schuljahr_id)
    if schuljahr is None:
        raise NachladenNichtMoeglichError(f"Unbekanntes Schuljahr (id={schuljahr_id})")
    einstellung = (await db.execute(select(Einstellung))).scalars().first()
    if einstellung is not None and einstellung.aktuelles_schuljahr_id == schuljahr.id:
        raise NachladenNichtMoeglichError(
            f"Schuljahr {schuljahr.name} ist das aktuelle Schuljahr -- das pflegt der reguläre Sync"
        )
    if schuljahr.start_datum > heute:
        raise NachladenNichtMoeglichError(f"Schuljahr {schuljahr.name} hat noch nicht begonnen")
    return schuljahr


async def nachladen_schuljahr(
    client: WebUntisClient,
    db: AsyncSession,
    schuljahr_id: int,
    nutzer_id: int | None = None,
    heute: date | None = None,
) -> SchuljahrNachladenOut:
    """Laedt Fehlzeiten und Klassenbuch fuer schuljahr.start_datum..min(end_datum, heute) in EINEM
    Request je Methode -- wie der initiale regulaere Sync (_fehlzeiten_zeitraum), der ebenfalls
    ein ganzes Schuljahr ohne Stueckelung abfragt; WebUntis verlangt nur, dass der Zeitraum
    innerhalb eines Schuljahres liegt. sync_fehlzeiten und sync_klassenbuch committen jeweils
    selbst. Die Sync-Sperre muss (falls noetig) der Aufrufer halten."""
    heute = heute or datetime.now(timezone.utc).date()
    schuljahr = await pruefe_schuljahr(db, schuljahr_id, heute)
    von = schuljahr.start_datum
    bis = min(schuljahr.end_datum, heute)

    fehlzeiten_vorher = await _zaehle_fehlzeiten(db, von, bis)
    klassenbuch_vorher = await _zaehle_klassenbuch(db, von, bis)

    unbekannte_ids: set[str] = set()
    await sync_fehlzeiten(client, db, von, bis, unbekannte_ids=unbekannte_ids)
    await sync_klassenbuch(client, db, von, bis, unbekannte_ids=unbekannte_ids)

    ergebnis = SchuljahrNachladenOut(
        schuljahr_id=schuljahr.id,
        schuljahr_name=schuljahr.name,
        von=von,
        bis=bis,
        fehlzeiten_vorher=fehlzeiten_vorher,
        fehlzeiten_nachher=await _zaehle_fehlzeiten(db, von, bis),
        klassenbuch_vorher=klassenbuch_vorher,
        klassenbuch_nachher=await _zaehle_klassenbuch(db, von, bis),
        unbekannte_schueler_ids=len(unbekannte_ids),
    )

    db.add(
        AuditLog(
            user_id=nutzer_id,
            aktion="schuljahr_nachgeladen",
            resource_typ="schuljahr",
            resource_id=str(schuljahr.id),
            details=ergebnis.model_dump(mode="json"),
        )
    )
    await db.commit()
    logger.info(
        "Schuljahr %s nachgeladen (%s..%s): Fehlzeiten %s -> %s, Klassenbuch %s -> %s, "
        "%s unbekannte studentId(s) uebersprungen",
        schuljahr.name,
        von,
        bis,
        ergebnis.fehlzeiten_vorher,
        ergebnis.fehlzeiten_nachher,
        ergebnis.klassenbuch_vorher,
        ergebnis.klassenbuch_nachher,
        ergebnis.unbekannte_schueler_ids,
    )
    return ergebnis
