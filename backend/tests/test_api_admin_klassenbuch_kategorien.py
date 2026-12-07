import datetime

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.core.config import settings
from app.main import app
from app.models.audit_log import AuditLog
from app.models.classreg_category import ClassregCategory
from app.models.einstellung import Einstellung
from app.models.klassenbuch_eintrag import KlassenbuchEintrag
from app.models.schueler import Schueler
from app.models.schuljahr import Schuljahr
from app.services.klassenbuch_kategorie_service import SYSTEMKATEGORIE_NAME, get_or_create_systemkategorie

HEADERS_SCHULLEITUNG = {
    "X-WordPress-Secret": "test-secret",
    "X-WordPress-User": "jseyfried",
    "X-WordPress-Email": "joerg.seyfried@hhs.karlsruhe.de",
    "X-WordPress-Name": "Joerg Seyfried",
    "X-WordPress-Role": "schulleitung",
}
HEADERS_KLASSENLEHRKRAFT = {**HEADERS_SCHULLEITUNG, "X-WordPress-Role": "klassenlehrkraft"}
HEADERS_BEREICHSLEITER = {**HEADERS_SCHULLEITUNG, "X-WordPress-Role": "bereichsleiter"}

AUDIT_AKTION = "klassenbuch_kategorien_geaendert"


@pytest.fixture(autouse=True)
def _set_secret(monkeypatch):
    monkeypatch.setattr(settings, "wordpress_proxy_secret", "test-secret")


async def _kategorien(db_session) -> tuple[ClassregCategory, ClassregCategory, ClassregCategory]:
    """Zwei WebUntis-Kategorien (absichtlich nicht alphabetisch angelegt) plus Sammelkategorie."""
    stoerung = ClassregCategory(webuntis_id=2, name="Stoerung", long_name="Unterrichtsstoerung", group_name="V")
    hausaufgaben = ClassregCategory(webuntis_id=1, name="Hausaufgaben", group_name=None, zaehlt=False)
    db_session.add_all([stoerung, hausaufgaben])
    await db_session.flush()
    system = await get_or_create_systemkategorie(db_session)
    await db_session.commit()
    return stoerung, hausaufgaben, system


async def _client_request(method: str, url: str, headers: dict, json=None):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.request(method, url, headers=headers, json=json)


@pytest.mark.asyncio
@pytest.mark.parametrize("headers", [HEADERS_KLASSENLEHRKRAFT, HEADERS_BEREICHSLEITER])
async def test_get_klassenbuch_kategorien_rejects_non_schulleitung(db_session, headers):
    response = await _client_request("GET", "/admin/klassenbuch-kategorien", headers)
    assert response.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize("headers", [HEADERS_KLASSENLEHRKRAFT, HEADERS_BEREICHSLEITER])
async def test_put_klassenbuch_kategorien_rejects_non_schulleitung(db_session, headers):
    stoerung, _, _ = await _kategorien(db_session)
    response = await _client_request(
        "PUT", "/admin/klassenbuch-kategorien", headers, json=[{"id": stoerung.id, "zaehlt": False}]
    )
    assert response.status_code == 403

    await db_session.refresh(stoerung)
    assert stoerung.zaehlt is True


@pytest.mark.asyncio
async def test_get_klassenbuch_kategorien_liefert_felder_sortierung_und_anzahl(db_session):
    stoerung, hausaufgaben, system = await _kategorien(db_session)
    db_session.add(Schuljahr(id=10, name="2025/2026", start_datum=datetime.date(2025, 9, 15),
                             end_datum=datetime.date(2026, 7, 29)))
    await db_session.flush()
    db_session.add(Einstellung(aktuelles_schuljahr_id=10))
    schueler = Schueler(externe_id="ext-1", vorname="Max", nachname="Muster")
    db_session.add(schueler)
    await db_session.flush()
    eintraege = [
        # im aktuellen Schuljahr (inkl. Randtage)
        (stoerung.id, datetime.date(2025, 9, 15)),
        (stoerung.id, datetime.date(2026, 7, 29)),
        (system.id, datetime.date(2026, 1, 10)),
        # ausserhalb des aktuellen Schuljahres
        (stoerung.id, datetime.date(2025, 9, 14)),
        (hausaufgaben.id, datetime.date(2024, 11, 3)),
    ]
    for i, (kategorie_id, datum) in enumerate(eintraege):
        db_session.add(KlassenbuchEintrag(webuntis_id=100 + i, schueler_id=schueler.id,
                                          kategorie_id=kategorie_id, datum=datum))
    await db_session.commit()

    response = await _client_request("GET", "/admin/klassenbuch-kategorien", HEADERS_SCHULLEITUNG)

    assert response.status_code == 200
    data = response.json()
    assert [k["name"] for k in data] == ["Hausaufgaben", "Stoerung", SYSTEMKATEGORIE_NAME]
    assert data[1] == {
        "id": stoerung.id,
        "name": "Stoerung",
        "long_name": "Unterrichtsstoerung",
        "group_name": "V",
        "zaehlt": True,
        "ist_systemkategorie": False,
        "anzahl_eintraege_aktuelles_schuljahr": 2,
    }
    assert data[0]["zaehlt"] is False
    assert data[0]["anzahl_eintraege_aktuelles_schuljahr"] == 0
    assert data[2]["ist_systemkategorie"] is True
    assert data[2]["anzahl_eintraege_aktuelles_schuljahr"] == 1


@pytest.mark.asyncio
async def test_get_klassenbuch_kategorien_zaehlt_alles_ohne_aktuelles_schuljahr(db_session):
    stoerung, _, _ = await _kategorien(db_session)
    schueler = Schueler(externe_id="ext-1", vorname="Max", nachname="Muster")
    db_session.add(schueler)
    await db_session.flush()
    for i, datum in enumerate([datetime.date(2020, 1, 1), datetime.date(2026, 1, 1)]):
        db_session.add(KlassenbuchEintrag(webuntis_id=200 + i, schueler_id=schueler.id,
                                          kategorie_id=stoerung.id, datum=datum))
    await db_session.commit()

    response = await _client_request("GET", "/admin/klassenbuch-kategorien", HEADERS_SCHULLEITUNG)

    assert response.status_code == 200
    by_id = {k["id"]: k for k in response.json()}
    assert by_id[stoerung.id]["anzahl_eintraege_aktuelles_schuljahr"] == 2


@pytest.mark.asyncio
async def test_put_klassenbuch_kategorien_toggelt_zaehlt_und_schreibt_audit(db_session):
    stoerung, hausaufgaben, system = await _kategorien(db_session)

    payload = [
        {"id": stoerung.id, "zaehlt": False},
        {"id": hausaufgaben.id, "zaehlt": True},
    ]
    response = await _client_request("PUT", "/admin/klassenbuch-kategorien", HEADERS_SCHULLEITUNG, json=payload)

    assert response.status_code == 200
    by_id = {k["id"]: k for k in response.json()}
    assert len(by_id) == 3
    assert by_id[stoerung.id]["zaehlt"] is False
    assert by_id[hausaufgaben.id]["zaehlt"] is True
    # nicht im Payload -> unveraendert
    assert by_id[system.id]["zaehlt"] is True

    audit = (await db_session.execute(select(AuditLog).where(AuditLog.aktion == AUDIT_AKTION))).scalar_one()
    assert audit.resource_typ == "classreg_category"
    assert sorted(audit.details["aenderungen"], key=lambda a: a["id"]) == sorted(
        [
            {"id": stoerung.id, "name": "Stoerung", "alt": True, "neu": False},
            {"id": hausaufgaben.id, "name": "Hausaufgaben", "alt": False, "neu": True},
        ],
        key=lambda a: a["id"],
    )


@pytest.mark.asyncio
async def test_put_klassenbuch_kategorien_systemkategorie_umschaltbar_nur_geaenderte_im_audit(db_session):
    stoerung, _, system = await _kategorien(db_session)

    payload = [
        {"id": stoerung.id, "zaehlt": True},  # unveraendert
        {"id": system.id, "zaehlt": False},
    ]
    response = await _client_request("PUT", "/admin/klassenbuch-kategorien", HEADERS_SCHULLEITUNG, json=payload)

    assert response.status_code == 200
    audit = (await db_session.execute(select(AuditLog).where(AuditLog.aktion == AUDIT_AKTION))).scalar_one()
    assert audit.details["aenderungen"] == [
        {"id": system.id, "name": SYSTEMKATEGORIE_NAME, "alt": True, "neu": False}
    ]
    await db_session.refresh(system)
    assert system.zaehlt is False


@pytest.mark.asyncio
async def test_put_klassenbuch_kategorien_ohne_aenderung_kein_audit(db_session):
    stoerung, hausaufgaben, _ = await _kategorien(db_session)

    payload = [{"id": stoerung.id, "zaehlt": True}, {"id": hausaufgaben.id, "zaehlt": False}]
    response = await _client_request("PUT", "/admin/klassenbuch-kategorien", HEADERS_SCHULLEITUNG, json=payload)

    assert response.status_code == 200
    audits = (await db_session.execute(select(AuditLog).where(AuditLog.aktion == AUDIT_AKTION))).scalars().all()
    assert audits == []


@pytest.mark.asyncio
async def test_put_klassenbuch_kategorien_leere_liste_ok(db_session):
    await _kategorien(db_session)
    response = await _client_request("PUT", "/admin/klassenbuch-kategorien", HEADERS_SCHULLEITUNG, json=[])
    assert response.status_code == 200
    assert len(response.json()) == 3


@pytest.mark.asyncio
async def test_put_klassenbuch_kategorien_unbekannte_id_422(db_session):
    stoerung, _, _ = await _kategorien(db_session)

    payload = [{"id": stoerung.id, "zaehlt": False}, {"id": 999999, "zaehlt": False}]
    response = await _client_request("PUT", "/admin/klassenbuch-kategorien", HEADERS_SCHULLEITUNG, json=payload)

    assert response.status_code == 422
    assert "999999" in response.json()["detail"]
    await db_session.refresh(stoerung)
    assert stoerung.zaehlt is True
    audits = (await db_session.execute(select(AuditLog).where(AuditLog.aktion == AUDIT_AKTION))).scalars().all()
    assert audits == []


@pytest.mark.asyncio
async def test_put_klassenbuch_kategorien_doppelte_id_422(db_session):
    stoerung, _, _ = await _kategorien(db_session)

    payload = [{"id": stoerung.id, "zaehlt": False}, {"id": stoerung.id, "zaehlt": True}]
    response = await _client_request("PUT", "/admin/klassenbuch-kategorien", HEADERS_SCHULLEITUNG, json=payload)

    assert response.status_code == 422
    assert "Duplicate id in payload" in response.json()["detail"]
    await db_session.refresh(stoerung)
    assert stoerung.zaehlt is True


@pytest.mark.asyncio
async def test_put_klassenbuch_kategorien_name_nicht_editierbar(db_session):
    stoerung, _, _ = await _kategorien(db_session)

    payload = [{"id": stoerung.id, "zaehlt": False, "name": "Umbenannt"}]
    response = await _client_request("PUT", "/admin/klassenbuch-kategorien", HEADERS_SCHULLEITUNG, json=payload)

    assert response.status_code == 200
    await db_session.refresh(stoerung)
    assert stoerung.name == "Stoerung"
    assert stoerung.zaehlt is False
