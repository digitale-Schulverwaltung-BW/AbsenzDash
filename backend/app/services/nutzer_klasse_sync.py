from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.klasse import Klasse
from app.models.nutzer import Nutzer
from app.models.nutzer_klasse import NutzerKlasse


def _seed_zuordnungen(
    db: AsyncSession, klassen: Iterable[Klasse], nutzer_by_teacher_id: dict[int, Nutzer]
) -> None:
    """Legt fuer jede Klasse je zugeordnetem Nutzer (teacher1/teacher2) eine 'webuntis_seed'-Zeile an.

    Gemeinsame Matching-Logik fuer den globalen und den nutzerbezogenen Seed.
    Beide Slots, die auf denselben Nutzer aufloesen, ergeben nur eine Zeile.
    """
    for klasse in klassen:
        nutzer_ids: set[int] = set()
        for teacher_id in (klasse.webuntis_teacher1_id, klasse.webuntis_teacher2_id):
            if teacher_id is None:
                continue
            nutzer = nutzer_by_teacher_id.get(teacher_id)
            if nutzer is None:
                continue
            nutzer_ids.add(nutzer.id)
        for nutzer_id in nutzer_ids:
            db.add(NutzerKlasse(nutzer_id=nutzer_id, klasse_id=klasse.id, quelle="webuntis_seed"))


async def seed_nutzer_klasse_from_webuntis(db: AsyncSession) -> None:
    """Setzt alle 'webuntis_seed'-Zuordnungen aus Klasse.webuntis_teacher1_id/2 neu auf.

    Manuell gepflegte Zuordnungen (quelle='manuell') bleiben unangetastet
    (TECH-SPEC.md Abschnitt 2.1).
    """
    await db.execute(delete(NutzerKlasse).where(NutzerKlasse.quelle == "webuntis_seed"))

    klassen = (await db.execute(select(Klasse))).scalars().all()
    nutzer_result = await db.execute(select(Nutzer).where(Nutzer.webuntis_teacher_id.is_not(None)))
    nutzer_by_teacher_id = {nutzer.webuntis_teacher_id: nutzer for nutzer in nutzer_result.scalars()}

    _seed_zuordnungen(db, klassen, nutzer_by_teacher_id)

    await db.commit()


async def seed_nutzer_klasse_fuer_nutzer(db: AsyncSession, nutzer: Nutzer) -> None:
    """Baut die 'webuntis_seed'-Zuordnungen eines einzelnen Nutzers sofort neu auf.

    Fuer den Fall, dass sich nutzer.webuntis_teacher_id ausserhalb des
    Klassen-Syncs aendert (WordPress-Proxy-Request mit neuem/entferntem
    Kuerzel) - sonst saehe die Lehrkraft ihre Klassen erst nach dem naechsten
    Sync. Gleiche Matching-Logik wie seed_nutzer_klasse_from_webuntis (alle
    Klassen, teacher1 oder teacher2). Ohne webuntis_teacher_id werden nur die
    alten Seed-Zeilen entfernt. Manuelle Zuordnungen bleiben unangetastet.
    Committet nicht - das uebernimmt der Aufrufer; nutzer.id muss gesetzt sein
    (ggf. vorher flushen).
    """
    await db.execute(
        delete(NutzerKlasse).where(
            NutzerKlasse.nutzer_id == nutzer.id,
            NutzerKlasse.quelle == "webuntis_seed",
        )
    )
    teacher_id = nutzer.webuntis_teacher_id
    if teacher_id is None:
        return

    klassen = (
        await db.execute(
            select(Klasse).where(
                or_(Klasse.webuntis_teacher1_id == teacher_id, Klasse.webuntis_teacher2_id == teacher_id)
            )
        )
    ).scalars().all()
    _seed_zuordnungen(db, klassen, {teacher_id: nutzer})
    await db.flush()
