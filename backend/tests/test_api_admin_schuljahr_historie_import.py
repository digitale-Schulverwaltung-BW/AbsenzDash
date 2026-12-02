from datetime import date
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.core.config import settings
from app.integrations.webuntis_client import WebUntisClient
from app.main import app
from app.models.audit_log import AuditLog
from app.models.klasse import Klasse
from app.models.schueler import Schueler
from app.models.schueler_klasse_historie import SchuelerKlasseHistorie
from app.models.schuljahr import Schuljahr
from app.services import schuljahr_historie_import_service

HEADERS_SCHULLEITUNG = {
    "X-WordPress-Secret": "test-secret",
    "X-WordPress-User": "jseyfried",
    "X-WordPress-Email": "joerg.seyfried@hhs.karlsruhe.de",
    "X-WordPress-Name": "Joerg Seyfried",
    "X-WordPress-Role": "schulleitung",
}
HEADERS_KLASSENLEHRKRAFT = {**HEADERS_SCHULLEITUNG, "X-WordPress-Role": "klassenlehrkraft"}

HEADER = "login;shortname;idnumber;lastname;firstname;email;Klasse;birthday;Austrittsdatum;Eintrittsdatum;volljaehrig"


@pytest.fixture(autouse=True)
def _set_secret(monkeypatch):
    monkeypatch.setattr(settings, "wordpress_proxy_secret", "test-secret")


@pytest.fixture(autouse=True)
def _nachladen_ohne_webuntis(monkeypatch):
    """Der Import laedt danach Fehlzeiten/Klassenbuch nach -- hier ohne Netzwerkzugriff gemockt
    (Logik getestet in test_schuljahr_historie_import_service.py/test_schuljahr_nachladen_service.py)."""

    async def _fake_aenter(self):
        return self

    async def _fake_aexit(self, *args):
        return None

    monkeypatch.setattr(WebUntisClient, "__aenter__", _fake_aenter)
    monkeypatch.setattr(WebUntisClient, "__aexit__", _fake_aexit)
    monkeypatch.setattr(schuljahr_historie_import_service, "nachladen_schuljahr", AsyncMock(return_value=None))


def _csv_bytes(rows: list[str]) -> bytes:
    return ("\n".join([HEADER, *rows]) + "\n").encode("utf-8")


@pytest.mark.asyncio
async def test_post_preview_rejects_non_schulleitung(db_session):
    schuljahr = Schuljahr(id=27, name="2024/2025", start_datum=date(2024, 9, 9), end_datum=date(2025, 7, 30))
    db_session.add(schuljahr)
    await db_session.commit()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/admin/schuljahr-historie-import/preview",
            headers=HEADERS_KLASSENLEHRKRAFT,
            data={"schuljahr_id": str(schuljahr.id)},
            files={"file": ("archiv.csv", _csv_bytes(['"a";"a";"ext-1";"N";"V";"";"";"01.01.1990";"";"17.03.2020";"ja"']), "text/csv")},
        )
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_post_preview_returns_summary(db_session):
    schuljahr = Schuljahr(id=27, name="2024/2025", start_datum=date(2024, 9, 9), end_datum=date(2025, 7, 30))
    db_session.add(schuljahr)
    await db_session.flush()
    db_session.add(Klasse(webuntis_id=1, name="AME56", schuljahr_id=schuljahr.id))
    await db_session.commit()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/admin/schuljahr-historie-import/preview",
            headers=HEADERS_SCHULLEITUNG,
            data={"schuljahr_id": str(schuljahr.id)},
            files={
                "file": (
                    "archiv.csv",
                    _csv_bytes(['"a";"a";"ext-1";"N";"V";"";"AME56";"01.01.1990";"";"17.03.2020";"ja"']),
                    "text/csv",
                )
            },
        )

    assert response.status_code == 200
    body = response.json()
    assert body["zeilen_gesamt"] == 1
    assert body["schueler_neu"] == 1
    assert body["schueler_bekannt"] == 0
    assert body["unbekannte_klassen"] == []


@pytest.mark.asyncio
async def test_post_preview_returns_404_for_unknown_schuljahr(db_session):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/admin/schuljahr-historie-import/preview",
            headers=HEADERS_SCHULLEITUNG,
            data={"schuljahr_id": "999999"},
            files={"file": ("archiv.csv", _csv_bytes(['"a";"a";"ext-1";"N";"V";"";"";"01.01.1990";"";"17.03.2020";"ja"']), "text/csv")},
        )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_post_import_rejects_non_schulleitung(db_session):
    schuljahr = Schuljahr(id=27, name="2024/2025", start_datum=date(2024, 9, 9), end_datum=date(2025, 7, 30))
    db_session.add(schuljahr)
    await db_session.commit()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/admin/schuljahr-historie-import",
            headers=HEADERS_KLASSENLEHRKRAFT,
            data={"schuljahr_id": str(schuljahr.id)},
            files={"file": ("archiv.csv", _csv_bytes(['"a";"a";"ext-1";"N";"V";"";"";"01.01.1990";"";"17.03.2020";"ja"']), "text/csv")},
        )
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_post_import_writes_historie_and_audit_log(db_session):
    schuljahr = Schuljahr(id=27, name="2024/2025", start_datum=date(2024, 9, 9), end_datum=date(2025, 7, 30))
    db_session.add(schuljahr)
    await db_session.flush()
    db_session.add(Klasse(webuntis_id=1, name="AME56", schuljahr_id=schuljahr.id))
    await db_session.commit()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/admin/schuljahr-historie-import",
            headers=HEADERS_SCHULLEITUNG,
            data={"schuljahr_id": str(schuljahr.id)},
            files={
                "file": (
                    "archiv.csv",
                    _csv_bytes(['"a";"a";"ext-1";"N";"V";"";"AME56";"01.01.1990";"";"17.03.2020";"ja"']),
                    "text/csv",
                )
            },
        )

    assert response.status_code == 200
    body = response.json()
    assert body["zeilen_verarbeitet"] == 1
    assert body["neu_angelegte_schueler"] == 1

    schueler = (await db_session.execute(select(Schueler).where(Schueler.externe_id == "ext-1"))).scalar_one()
    historie = (
        await db_session.execute(select(SchuelerKlasseHistorie).where(SchuelerKlasseHistorie.schueler_id == schueler.id))
    ).scalar_one()
    assert historie.schuljahr_id == schuljahr.id

    audit = (
        await db_session.execute(select(AuditLog).where(AuditLog.aktion == "admin_schuljahr_historie_import"))
    ).scalar_one()
    assert audit.details["schuljahr_id"] == schuljahr.id
