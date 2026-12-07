"""Klassenbuch-Kategorien: Sammelkategorie "(ohne Kategorie)" und gemeinsamer Zaehl-Filter.

Siehe docs/superpowers/plans/2026-12-03-klassenbuch-kategorien-zaehlen.md."""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.classreg_category import ClassregCategory
from app.models.klassenbuch_eintrag import KlassenbuchEintrag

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
