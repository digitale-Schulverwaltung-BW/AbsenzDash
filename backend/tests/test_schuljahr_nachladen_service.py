from datetime import date
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import func, select

from app.models.audit_log import AuditLog
from app.models.classreg_category import ClassregCategory
from app.models.einstellung import Einstellung
from app.models.fehlzeit import Fehlzeit
from app.models.klassenbuch_eintrag import KlassenbuchEintrag
from app.models.schueler import Schueler
from app.models.schueler_zaehlerstand import SchuelerZaehlerstand
from app.models.schuljahr import Schuljahr
from app.services.schuljahr_nachladen_service import NachladenNichtMoeglichError, nachladen_schuljahr

HEUTE = date(2026, 12, 2)

PERIODS = [
    # Abgaenger, der erst durch den Historie-Import angelegt wurde
    {"studentId": "ext-abgaenger", "date": 20260504, "startTime": 800, "endTime": 845,
     "subjectId": "Deutsch", "excuseStatus": "entsch.", "absenceReason": "", "absentTime": 45},
    # weiterhin unbekannt (zweimal, zaehlt einmal)
    {"studentId": "ext-unbekannt", "date": 20260505, "startTime": 800, "endTime": 845,
     "subjectId": "Deutsch", "excuseStatus": "entsch.", "absenceReason": "", "absentTime": 45},
    {"studentId": "ext-unbekannt", "date": 20260506, "startTime": 800, "endTime": 845,
     "subjectId": "Deutsch", "excuseStatus": "entsch.", "absenceReason": "", "absentTime": 45},
]

EVENTS = [
    {"eventId": 501, "studentid": "ext-abgaenger", "categoryId": 1, "date": 20260504, "text": "x"},
    {"eventId": 502, "studentid": "ext-anderer-unbekannt", "categoryId": 1, "date": 20260504, "text": "y"},
]


def _make_client():
    client = AsyncMock()

    async def _call(method, params):
        if method == "getTimetableWithAbsences":
            return PERIODS
        if method == "getSubjects":
            return [{"id": 1, "name": "D", "longName": "Deutsch"}]
        if method == "getClassregEvents":
            return EVENTS
        raise AssertionError(f"unexpected WebUntis call in test: {method}")

    client.call.side_effect = _call
    return client


async def _seed(db_session, aktuelles_schuljahr_id: int = 29) -> tuple[Schuljahr, Schueler]:
    vorjahr = Schuljahr(id=28, name="2025/2026", start_datum=date(2025, 9, 15), end_datum=date(2026, 7, 29))
    aktuell = Schuljahr(id=29, name="2026/2027", start_datum=date(2026, 9, 14), end_datum=date(2027, 7, 28))
    schueler = Schueler(externe_id="ext-abgaenger", vorname="A", nachname="B")
    db_session.add_all([vorjahr, aktuell, schueler, ClassregCategory(name="stören", webuntis_id=1)])
    await db_session.flush()
    db_session.add(Einstellung(aktuelles_schuljahr_id=aktuelles_schuljahr_id))
    await db_session.commit()
    return vorjahr, schueler


@pytest.mark.asyncio
async def test_nachladen_fetches_whole_year_and_upserts_known_students(db_session):
    vorjahr, schueler = await _seed(db_session)
    # Zeile ausserhalb des Zeitraums zaehlt nicht mit
    db_session.add(Fehlzeit(schueler_id=schueler.id, typ="stunde", datum=date(2026, 10, 1), start_zeit=800, end_zeit=845))
    await db_session.commit()
    client = _make_client()

    ergebnis = await nachladen_schuljahr(client, db_session, vorjahr.id, nutzer_id=7, heute=HEUTE)

    client.call.assert_any_await(
        "getTimetableWithAbsences", {"options": {"startDate": 20250915, "endDate": 20260729}}
    )
    client.call.assert_any_await("getClassregEvents", {"startDate": 20250915, "endDate": 20260729})
    assert (ergebnis.von, ergebnis.bis) == (date(2025, 9, 15), date(2026, 7, 29))
    assert (ergebnis.fehlzeiten_vorher, ergebnis.fehlzeiten_nachher) == (0, 1)
    assert (ergebnis.klassenbuch_vorher, ergebnis.klassenbuch_nachher) == (0, 1)
    assert ergebnis.unbekannte_schueler_ids == 2  # ext-unbekannt + ext-anderer-unbekannt

    fehlzeit = (await db_session.execute(select(Fehlzeit).where(Fehlzeit.datum == date(2026, 5, 4)))).scalar_one()
    assert fehlzeit.schueler_id == schueler.id
    assert fehlzeit.fach == "D"
    eintrag = (await db_session.execute(select(KlassenbuchEintrag))).scalar_one()
    assert eintrag.schueler_id == schueler.id

    audit = (await db_session.execute(select(AuditLog).where(AuditLog.aktion == "schuljahr_nachgeladen"))).scalar_one()
    assert audit.user_id == 7
    assert audit.resource_id == "28"
    assert audit.details["schuljahr_name"] == "2025/2026"
    assert audit.details["fehlzeiten_nachher"] == 1
    assert audit.details["unbekannte_schueler_ids"] == 2


@pytest.mark.asyncio
async def test_nachladen_is_idempotent(db_session):
    vorjahr, _ = await _seed(db_session)

    await nachladen_schuljahr(_make_client(), db_session, vorjahr.id, heute=HEUTE)
    zweites = await nachladen_schuljahr(_make_client(), db_session, vorjahr.id, heute=HEUTE)

    assert (zweites.fehlzeiten_vorher, zweites.fehlzeiten_nachher) == (1, 1)
    assert (zweites.klassenbuch_vorher, zweites.klassenbuch_nachher) == (1, 1)
    assert (await db_session.execute(select(func.count()).select_from(Fehlzeit))).scalar_one() == 1
    assert (await db_session.execute(select(func.count()).select_from(KlassenbuchEintrag))).scalar_one() == 1


@pytest.mark.asyncio
async def test_nachladen_caps_bis_at_today(db_session):
    vorjahr, _ = await _seed(db_session)
    client = _make_client()

    ergebnis = await nachladen_schuljahr(client, db_session, vorjahr.id, heute=date(2026, 6, 1))

    assert ergebnis.bis == date(2026, 6, 1)
    client.call.assert_any_await("getClassregEvents", {"startDate": 20250915, "endDate": 20260601})


@pytest.mark.asyncio
async def test_nachladen_refuses_current_schuljahr(db_session):
    await _seed(db_session, aktuelles_schuljahr_id=28)
    client = _make_client()

    with pytest.raises(NachladenNichtMoeglichError, match="aktuelle Schuljahr"):
        await nachladen_schuljahr(client, db_session, 28, heute=HEUTE)
    client.call.assert_not_awaited()


@pytest.mark.asyncio
async def test_nachladen_refuses_unknown_and_future_schuljahr(db_session):
    await _seed(db_session, aktuelles_schuljahr_id=28)
    client = _make_client()

    with pytest.raises(NachladenNichtMoeglichError, match="Unbekanntes Schuljahr"):
        await nachladen_schuljahr(client, db_session, 999, heute=HEUTE)
    with pytest.raises(NachladenNichtMoeglichError, match="noch nicht begonnen"):
        await nachladen_schuljahr(client, db_session, 29, heute=date(2026, 9, 1))
    client.call.assert_not_awaited()


@pytest.mark.asyncio
async def test_nachladen_does_not_touch_schueler_zaehlerstand(db_session):
    vorjahr, schueler = await _seed(db_session)
    db_session.add(
        SchuelerZaehlerstand(schueler_id=schueler.id, typ="fehlzeiten", aktueller_stand=Decimal("3"), erreichte_stufe_nr=1)
    )
    await db_session.commit()

    await nachladen_schuljahr(_make_client(), db_session, vorjahr.id, heute=HEUTE)

    zaehlerstaende = (await db_session.execute(select(SchuelerZaehlerstand))).scalars().all()
    assert len(zaehlerstaende) == 1
    await db_session.refresh(zaehlerstaende[0])
    assert zaehlerstaende[0].aktueller_stand == Decimal("3")
    assert zaehlerstaende[0].erreichte_stufe_nr == 1
