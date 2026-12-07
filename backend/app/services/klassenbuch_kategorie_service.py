"""Klassenbuch-Kategorien: Sammelkategorie "(ohne Kategorie)" und gemeinsamer Zaehl-Filter.

Siehe docs/superpowers/plans/2026-12-03-klassenbuch-kategorien-zaehlen.md."""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit_log import AuditLog
from app.models.classreg_category import ClassregCategory
from app.models.einstellung import Einstellung
from app.models.klassenbuch_eintrag import KlassenbuchEintrag
from app.models.schuljahr import Schuljahr
from app.schemas.admin import KlassenbuchKategorieIn, KlassenbuchKategorieOut

SYSTEMKATEGORIE_NAME = "(ohne Kategorie)"
SYSTEMKATEGORIE_LONG_NAME = "Klassenbuch-Eintrag ohne Kategorie in WebUntis"


async def get_or_create_systemkategorie(db: AsyncSession) -> ClassregCategory:
    """Liefert die Sammelkategorie fuer Eintraege ohne categoryId. Die Migration legt sie an;
    fehlt sie trotzdem (z.B. Testschema per create_all), wird sie hier angelegt (flush, kein commit)."""
    kategorie = (
        await db.execute(select(ClassregCategory).where(ClassregCategory.ist_systemkategorie.is_(True)))
    ).scalars().first()
    if kategorie is None:
        kategorie = ClassregCategory(
            name=SYSTEMKATEGORIE_NAME,
            long_name=SYSTEMKATEGORIE_LONG_NAME,
            webuntis_id=None,
            ist_systemkategorie=True,
            zaehlt=True,
        )
        db.add(kategorie)
        await db.flush()
    return kategorie


def klassenbuch_zaehlt_bedingung() -> Any:
    """WHERE-Bedingung "Eintrag zaehlt" (Kategorie mit zaehlt=true) - gemeinsamer Baustein fuer alle
    Klassenbuch-Zaehlstellen (Zaehlerstand/Eskalation, Rohzahlen, Sortierung, Dashboard-Durchschnitt).
    Als Subquery statt Join, damit sie sich in jede bestehende .where(...) einfuegen laesst."""
    return KlassenbuchEintrag.kategorie_id.in_(
        select(ClassregCategory.id).where(ClassregCategory.zaehlt.is_(True))
    )


async def _anzahl_eintraege_aktuelles_schuljahr(db: AsyncSession) -> dict[int, int]:
    """Eintraege je Kategorie im aktuellen Schuljahr (eine gruppierte Abfrage). Ist kein aktuelles
    Schuljahr bekannt, werden alle Eintraege gezaehlt."""
    query = select(KlassenbuchEintrag.kategorie_id, func.count(KlassenbuchEintrag.id)).group_by(
        KlassenbuchEintrag.kategorie_id
    )
    einstellung = (await db.execute(select(Einstellung))).scalars().first()
    if einstellung is not None and einstellung.aktuelles_schuljahr_id is not None:
        schuljahr = await db.get(Schuljahr, einstellung.aktuelles_schuljahr_id)
        if schuljahr is not None:
            query = query.where(KlassenbuchEintrag.datum.between(schuljahr.start_datum, schuljahr.end_datum))
    return {kategorie_id: anzahl for kategorie_id, anzahl in (await db.execute(query)).all()}


async def list_kategorien(db: AsyncSession) -> list[KlassenbuchKategorieOut]:
    """Alle Kategorien fuer die Admin-Seite: WebUntis-Kategorien nach Name, Sammelkategorie zuletzt."""
    kategorien = (
        await db.execute(
            select(ClassregCategory).order_by(ClassregCategory.ist_systemkategorie, ClassregCategory.name)
        )
    ).scalars().all()
    anzahl = await _anzahl_eintraege_aktuelles_schuljahr(db)
    return [
        KlassenbuchKategorieOut(
            id=k.id,
            name=k.name,
            long_name=k.long_name,
            group_name=k.group_name,
            zaehlt=k.zaehlt,
            ist_systemkategorie=k.ist_systemkategorie,
            anzahl_eintraege_aktuelles_schuljahr=anzahl.get(k.id, 0),
        )
        for k in kategorien
    ]


async def update_zaehlt(
    db: AsyncSession, payload: list[KlassenbuchKategorieIn], nutzer_id: int
) -> list[KlassenbuchKategorieOut]:
    """Setzt `zaehlt` fuer die uebergebenen Kategorien (Teillisten erlaubt, nicht genannte bleiben
    unveraendert). Ein Audit-Log-Eintrag mit allen tatsaechlich geaenderten Kategorien (alt -> neu);
    keiner, wenn sich nichts geaendert hat."""
    gesehen: set[int] = set()
    for eintrag in payload:
        if eintrag.id in gesehen:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Duplicate id in payload: {eintrag.id}")
        gesehen.add(eintrag.id)

    bestehend = {k.id: k for k in (await db.execute(select(ClassregCategory))).scalars().all()}
    unbekannt = sorted(i for i in gesehen if i not in bestehend)
    if unbekannt:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"Unknown classreg category id: {', '.join(str(i) for i in unbekannt)}",
        )

    aenderungen: list[dict[str, Any]] = []
    for eintrag in payload:
        kategorie = bestehend[eintrag.id]
        if kategorie.zaehlt != eintrag.zaehlt:
            aenderungen.append(
                {"id": kategorie.id, "name": kategorie.name, "alt": kategorie.zaehlt, "neu": eintrag.zaehlt}
            )
            kategorie.zaehlt = eintrag.zaehlt

    if aenderungen:
        db.add(
            AuditLog(
                user_id=nutzer_id,
                aktion="klassenbuch_kategorien_geaendert",
                resource_typ="classreg_category",
                details={"aenderungen": aenderungen},
            )
        )
        await db.commit()

    return await list_kategorien(db)
