import datetime
import logging
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import func, select

from app.models.classreg_category import ClassregCategory
from app.models.klassenbuch_eintrag import KlassenbuchEintrag
from app.models.schueler import Schueler
from app.services.klassenbuch_kategorie_service import get_or_create_systemkategorie
from app.services.webuntis_klassenbuch_sync import sync_klassenbuch


@pytest.mark.asyncio
async def test_sync_klassenbuch_creates_entry(db_session):
    schueler = Schueler(externe_id="ext-1", vorname="A", nachname="B")
    kategorie = ClassregCategory(name="stören", webuntis_id=1)
    db_session.add_all([schueler, kategorie])
    await db_session.commit()

    client = AsyncMock()
    client.call.return_value = [
        {
            "eventId": 19245, "studentid": "ext-1", "subject": "D", "categoryId": 1, "date": 20260623,
            "text": "Hat gestört", "lessonId": 152327,
            "createTeacher": {"id": 51, "name": "X"}, "updateTeacher": {"id": 51, "name": "X"},
        }
    ]

    await sync_klassenbuch(client, db_session, datetime.date(2026, 6, 1), datetime.date(2026, 6, 30))

    result = await db_session.execute(select(KlassenbuchEintrag).where(KlassenbuchEintrag.webuntis_id == 19245))
    eintrag = result.scalar_one()
    assert eintrag.schueler_id == schueler.id
    assert eintrag.kategorie_id == kategorie.id
    assert eintrag.text == "Hat gestört"
    assert eintrag.erstellt_von_teacher_id == 51
    client.call.assert_awaited_once_with("getClassregEvents", {"startDate": 20260601, "endDate": 20260630})


@pytest.mark.asyncio
async def test_sync_klassenbuch_skips_unknown_externe_id(db_session):
    kategorie = ClassregCategory(name="stören", webuntis_id=1)
    db_session.add(kategorie)
    await db_session.commit()

    client = AsyncMock()
    client.call.return_value = [
        {"eventId": 1, "studentid": "unbekannt", "subject": "D", "categoryId": 1, "date": 20260623, "text": ""}
    ]

    await sync_klassenbuch(client, db_session, datetime.date(2026, 6, 1), datetime.date(2026, 6, 30))

    result = await db_session.execute(select(KlassenbuchEintrag))
    assert result.scalars().all() == []


@pytest.mark.asyncio
async def test_sync_klassenbuch_skips_unknown_kategorie(db_session):
    schueler = Schueler(externe_id="ext-1", vorname="A", nachname="B")
    db_session.add(schueler)
    await db_session.commit()

    client = AsyncMock()
    client.call.return_value = [
        {"eventId": 1, "studentid": "ext-1", "subject": "D", "categoryId": 999, "date": 20260623, "text": ""}
    ]

    await sync_klassenbuch(client, db_session, datetime.date(2026, 6, 1), datetime.date(2026, 6, 30))

    result = await db_session.execute(select(KlassenbuchEintrag))
    assert result.scalars().all() == []


@pytest.mark.asyncio
@pytest.mark.parametrize("ohne_kategorie_row", [{}, {"categoryId": None}], ids=["schluessel_fehlt", "none"])
async def test_sync_klassenbuch_uebernimmt_eintrag_ohne_category_id_in_systemkategorie(db_session, ohne_kategorie_row):
    schueler = Schueler(externe_id="ext-1", vorname="A", nachname="B")
    kategorie = ClassregCategory(name="stören", webuntis_id=1)
    db_session.add_all([schueler, kategorie])
    await db_session.commit()

    client = AsyncMock()
    client.call.return_value = [
        {"eventId": 1, "studentid": "ext-1", "subject": "D", "date": 20260623, "text": "kam 8:15", **ohne_kategorie_row},
        {"eventId": 2, "studentid": "ext-1", "subject": "D", "date": 20260624, "text": "", **ohne_kategorie_row},
    ]

    await sync_klassenbuch(client, db_session, datetime.date(2026, 6, 1), datetime.date(2026, 6, 30))

    systemkategorien = (
        await db_session.execute(select(ClassregCategory).where(ClassregCategory.ist_systemkategorie.is_(True)))
    ).scalars().all()
    assert len(systemkategorien) == 1
    assert systemkategorien[0].name == "(ohne Kategorie)"
    assert systemkategorien[0].webuntis_id is None
    assert systemkategorien[0].zaehlt is True
    rows = (await db_session.execute(select(KlassenbuchEintrag).order_by(KlassenbuchEintrag.webuntis_id))).scalars().all()
    assert [(r.webuntis_id, r.kategorie_id, r.text) for r in rows] == [
        (1, systemkategorien[0].id, "kam 8:15"),
        (2, systemkategorien[0].id, None),
    ]


@pytest.mark.asyncio
async def test_sync_klassenbuch_nutzt_vorhandene_systemkategorie(db_session):
    schueler = Schueler(externe_id="ext-1", vorname="A", nachname="B")
    system = await get_or_create_systemkategorie(db_session)
    db_session.add(schueler)
    await db_session.commit()

    client = AsyncMock()
    client.call.return_value = [{"eventId": 1, "studentid": "ext-1", "subject": "D", "date": 20260623, "text": ""}]

    await sync_klassenbuch(client, db_session, datetime.date(2026, 6, 1), datetime.date(2026, 6, 30))
    await sync_klassenbuch(client, db_session, datetime.date(2026, 6, 1), datetime.date(2026, 6, 30))

    assert (await db_session.execute(select(func.count()).select_from(ClassregCategory))).scalar_one() == 1
    eintrag = (await db_session.execute(select(KlassenbuchEintrag))).scalar_one()
    assert eintrag.kategorie_id == system.id


@pytest.mark.asyncio
async def test_sync_klassenbuch_upsert_wechselt_von_systemkategorie_zu_echter_kategorie(db_session):
    schueler = Schueler(externe_id="ext-1", vorname="A", nachname="B")
    kategorie = ClassregCategory(name="stören", webuntis_id=1)
    db_session.add_all([schueler, kategorie])
    await db_session.commit()

    client = AsyncMock()
    client.call.return_value = [{"eventId": 1, "studentid": "ext-1", "subject": "D", "date": 20260623, "text": ""}]
    await sync_klassenbuch(client, db_session, datetime.date(2026, 6, 1), datetime.date(2026, 6, 30))

    client.call.return_value = [
        {"eventId": 1, "studentid": "ext-1", "subject": "D", "categoryId": 1, "date": 20260623, "text": ""}
    ]
    await sync_klassenbuch(client, db_session, datetime.date(2026, 6, 1), datetime.date(2026, 6, 30))

    eintrag = (await db_session.execute(select(KlassenbuchEintrag))).scalar_one()
    assert eintrag.kategorie_id == kategorie.id


@pytest.mark.asyncio
async def test_sync_klassenbuch_loggt_zusammenfassung_statt_einzelwarnungen(db_session, caplog):
    schueler = Schueler(externe_id="ext-1", vorname="A", nachname="B")
    db_session.add(schueler)
    await db_session.commit()

    client = AsyncMock()
    client.call.return_value = [
        {"eventId": 1, "studentid": "ext-1", "subject": "D", "date": 20260623, "text": ""},
        {"eventId": 2, "studentid": "ext-1", "subject": "D", "categoryId": None, "date": 20260623, "text": ""},
        {"eventId": 3, "studentid": "ext-1", "subject": "D", "categoryId": 999, "date": 20260623, "text": ""},
    ]

    with caplog.at_level(logging.WARNING, logger="app.services.webuntis_klassenbuch_sync"):
        await sync_klassenbuch(client, db_session, datetime.date(2026, 6, 1), datetime.date(2026, 6, 30))

    meldungen = [r.getMessage() for r in caplog.records if r.name == "app.services.webuntis_klassenbuch_sync"]
    assert meldungen == [
        "Klassenbuch-Sync: 2 Eintraege ohne Kategorie uebernommen, 1 mit unbekannter categoryId uebersprungen"
    ]
    assert (await db_session.execute(select(func.count()).select_from(KlassenbuchEintrag))).scalar_one() == 2


@pytest.mark.asyncio
async def test_sync_klassenbuch_ohne_kategorielose_eintraege_legt_keine_systemkategorie_an(db_session):
    schueler = Schueler(externe_id="ext-1", vorname="A", nachname="B")
    kategorie = ClassregCategory(name="stören", webuntis_id=1)
    db_session.add_all([schueler, kategorie])
    await db_session.commit()

    client = AsyncMock()
    client.call.return_value = [
        {"eventId": 1, "studentid": "ext-1", "subject": "D", "categoryId": 1, "date": 20260623, "text": ""}
    ]

    await sync_klassenbuch(client, db_session, datetime.date(2026, 6, 1), datetime.date(2026, 6, 30))

    assert (
        await db_session.execute(select(ClassregCategory).where(ClassregCategory.ist_systemkategorie.is_(True)))
    ).scalar_one_or_none() is None


@pytest.mark.asyncio
async def test_sync_klassenbuch_upserts_existing_entry(db_session):
    schueler = Schueler(externe_id="ext-1", vorname="A", nachname="B")
    kategorie = ClassregCategory(name="stören", webuntis_id=1)
    db_session.add_all([schueler, kategorie])
    await db_session.commit()

    existing = KlassenbuchEintrag(
        webuntis_id=1, schueler_id=schueler.id, kategorie_id=kategorie.id,
        datum=datetime.date(2026, 6, 23), text="alt",
    )
    db_session.add(existing)
    await db_session.commit()

    client = AsyncMock()
    client.call.return_value = [
        {"eventId": 1, "studentid": "ext-1", "subject": "D", "categoryId": 1, "date": 20260623, "text": "neu"}
    ]

    await sync_klassenbuch(client, db_session, datetime.date(2026, 6, 1), datetime.date(2026, 6, 30))

    result = await db_session.execute(select(KlassenbuchEintrag))
    rows = result.scalars().all()
    assert len(rows) == 1
    assert rows[0].text == "neu"
