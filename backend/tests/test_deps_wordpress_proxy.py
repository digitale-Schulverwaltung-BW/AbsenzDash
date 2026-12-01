import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.api.deps import get_wordpress_proxy_nutzer
from app.core.config import settings
from app.core.database import get_db
from app.models.audit_log import AuditLog
from app.models.klasse import Klasse
from app.models.nutzer import Nutzer
from app.models.nutzer_klasse import NutzerKlasse

test_app = FastAPI()


@test_app.get("/whoami")
async def whoami(nutzer: Nutzer = Depends(get_wordpress_proxy_nutzer)):
    return {"id": nutzer.id, "rolle": nutzer.rolle}


HEADERS_BASE = {
    "X-WordPress-Secret": "test-secret",
    "X-WordPress-User": "jseyfried",
    "X-WordPress-Email": "joerg.seyfried@hhs.karlsruhe.de",
    "X-WordPress-Name": "Jörg Seyfried".encode("latin-1"),
    "X-WordPress-Role": "klassenlehrkraft",
    "X-WordPress-WebUntis-Code": "63",
}


@pytest.fixture(autouse=True)
def _set_secret(monkeypatch):
    monkeypatch.setattr(settings, "wordpress_proxy_secret", "test-secret")


@pytest.mark.asyncio
async def test_rejects_wrong_secret():
    transport = ASGITransport(app=test_app)
    headers = {**HEADERS_BASE, "X-WordPress-Secret": "wrong"}
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/whoami", headers=headers)
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_rejects_unknown_role():
    transport = ASGITransport(app=test_app)
    headers = {**HEADERS_BASE, "X-WordPress-Role": "hausmeister"}
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/whoami", headers=headers)
    assert response.status_code == 400


@pytest.mark.asyncio
async def test_creates_nutzer_on_first_proxy_request(db_session):
    transport = ASGITransport(app=test_app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/whoami", headers=HEADERS_BASE)
    assert response.status_code == 200
    body = response.json()
    assert body["rolle"] == "klassenlehrkraft"

    result = await db_session.execute(select(Nutzer).where(Nutzer.wp_user_id == "jseyfried"))
    nutzer = result.scalar_one()
    assert nutzer.webuntis_teacher_id == 63

    audit_result = await db_session.execute(select(AuditLog).where(AuditLog.resource_typ == "nutzer"))
    audit_entries = audit_result.scalars().all()
    assert len(audit_entries) == 1
    assert audit_entries[0].aktion == "wordpress_proxy_created"


@pytest.mark.asyncio
async def test_updates_existing_nutzer_on_repeat_request(db_session):
    transport = ASGITransport(app=test_app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        await client.get("/whoami", headers=HEADERS_BASE)
        headers_updated_role = {**HEADERS_BASE, "X-WordPress-Role": "bereichsleiter"}
        response = await client.get("/whoami", headers=headers_updated_role)

    assert response.status_code == 200
    assert response.json()["rolle"] == "bereichsleiter"

    result = await db_session.execute(select(Nutzer).where(Nutzer.wp_user_id == "jseyfried"))
    assert len(result.scalars().all()) == 1  # kein Duplikat


@pytest.mark.asyncio
async def test_identical_repeat_request_does_not_create_second_audit_entry(db_session):
    """M-3: ein unveraendertes Repeat-Request darf keinen zweiten AuditLog-Eintrag erzeugen."""
    transport = ASGITransport(app=test_app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        await client.get("/whoami", headers=HEADERS_BASE)
        response = await client.get("/whoami", headers=HEADERS_BASE)

    assert response.status_code == 200

    audit_result = await db_session.execute(select(AuditLog).where(AuditLog.resource_typ == "nutzer"))
    audit_entries = audit_result.scalars().all()
    assert len(audit_entries) == 1
    assert audit_entries[0].aktion == "wordpress_proxy_created"


@pytest.mark.asyncio
async def test_rejects_non_numeric_webuntis_code():
    transport = ASGITransport(app=test_app)
    headers = {**HEADERS_BASE, "X-WordPress-WebUntis-Code": "abc"}
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/whoami", headers=headers)
    assert response.status_code == 400


@pytest.mark.asyncio
async def test_decodes_utf8_name_header_without_mojibake(db_session):
    """A UTF-8-sending WordPress proxy must not corrupt umlauts in Nutzer.name.

    Starlette always decodes incoming header bytes as Latin-1. If the proxy
    actually sent UTF-8 bytes for the name, that decode alone would produce
    mojibake (e.g. "Jörg" -> "JÃ¶rg"). get_wordpress_proxy_nutzer must recover
    the original UTF-8 text before storing it.
    """
    transport = ASGITransport(app=test_app)
    headers = {**HEADERS_BASE, "X-WordPress-Name": "Jörg Müller".encode("utf-8")}
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/whoami", headers=headers)
    assert response.status_code == 200

    result = await db_session.execute(select(Nutzer).where(Nutzer.wp_user_id == "jseyfried"))
    nutzer = result.scalar_one()
    assert nutzer.name == "Jörg Müller"


async def _nutzer_klasse_rows(db_session) -> set[tuple[int, int, str]]:
    db_session.expire_all()
    result = await db_session.execute(select(NutzerKlasse))
    return {(row.nutzer_id, row.klasse_id, row.quelle) for row in result.scalars().all()}


async def _get_nutzer(db_session, wp_user_id: str) -> Nutzer:
    db_session.expire_all()
    result = await db_session.execute(select(Nutzer).where(Nutzer.wp_user_id == wp_user_id))
    return result.scalar_one()


@pytest.mark.asyncio
async def test_takes_over_teacher_id_from_stale_nutzer(db_session, schuljahr):
    """Altzeile (z.B. geloeschter WP-Account) haelt das Kuerzel noch: der neue Account
    uebernimmt es ohne Unique-Verletzung, Seed-Zeilen wandern mit, manuelle bleiben."""
    alt = Nutzer(wp_user_id="2", email="alt@b.de", name="Alt", rolle="klassenlehrkraft", webuntis_teacher_id=63)
    klasse_seed = Klasse(webuntis_id=1, name="10a", webuntis_teacher1_id=63, schuljahr_id=schuljahr.id)
    klasse_manuell = Klasse(webuntis_id=2, name="10b", schuljahr_id=schuljahr.id)
    db_session.add_all([alt, klasse_seed, klasse_manuell])
    await db_session.flush()
    db_session.add_all(
        [
            NutzerKlasse(nutzer_id=alt.id, klasse_id=klasse_seed.id, quelle="webuntis_seed"),
            NutzerKlasse(nutzer_id=alt.id, klasse_id=klasse_manuell.id, quelle="manuell"),
        ]
    )
    await db_session.commit()
    alt_id, klasse_seed_id, klasse_manuell_id = alt.id, klasse_seed.id, klasse_manuell.id

    transport = ASGITransport(app=test_app)
    headers = {**HEADERS_BASE, "X-WordPress-User": "93"}
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/whoami", headers=headers)
    assert response.status_code == 200
    neu_id = response.json()["id"]

    assert (await _get_nutzer(db_session, "2")).webuntis_teacher_id is None
    assert (await _get_nutzer(db_session, "93")).webuntis_teacher_id == 63

    rows = await _nutzer_klasse_rows(db_session)
    assert rows == {
        (alt_id, klasse_manuell_id, "manuell"),
        (neu_id, klasse_seed_id, "webuntis_seed"),
    }

    audit_result = await db_session.execute(
        select(AuditLog).where(AuditLog.aktion == "webuntis_teacher_id_uebernommen")
    )
    audit_entries = audit_result.scalars().all()
    assert len(audit_entries) == 1
    eintrag = audit_entries[0]
    assert eintrag.resource_typ == "nutzer"
    assert eintrag.resource_id == str(alt_id)
    assert eintrag.user_id == neu_id
    assert eintrag.details["webuntis_teacher_id"] == 63
    assert eintrag.details["bisheriger_nutzer_id"] == alt_id
    assert eintrag.details["bisheriger_wp_user_id"] == "2"
    assert eintrag.details["neuer_nutzer_id"] == neu_id


@pytest.mark.asyncio
async def test_takes_over_teacher_id_for_existing_nutzer(db_session, schuljahr):
    """Update-Pfad: ein bereits bestehender Nutzer bekommt ein Kuerzel, das eine Altzeile haelt."""
    alt = Nutzer(wp_user_id="2", email="alt@b.de", name="Alt", rolle="klassenlehrkraft", webuntis_teacher_id=63)
    db_session.add(alt)
    await db_session.commit()

    transport = ASGITransport(app=test_app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        ohne_code = {**HEADERS_BASE, "X-WordPress-User": "93", "X-WordPress-WebUntis-Code": ""}
        assert (await client.get("/whoami", headers=ohne_code)).status_code == 200
        response = await client.get("/whoami", headers={**HEADERS_BASE, "X-WordPress-User": "93"})
    assert response.status_code == 200

    assert (await _get_nutzer(db_session, "2")).webuntis_teacher_id is None
    assert (await _get_nutzer(db_session, "93")).webuntis_teacher_id == 63
    audit_result = await db_session.execute(
        select(AuditLog).where(AuditLog.aktion == "webuntis_teacher_id_uebernommen")
    )
    assert len(audit_result.scalars().all()) == 1


@pytest.mark.asyncio
async def test_seeds_klassen_immediately_on_first_request(db_session, schuljahr):
    klasse = Klasse(webuntis_id=1, name="10a", webuntis_teacher2_id=63, schuljahr_id=schuljahr.id)
    andere = Klasse(webuntis_id=2, name="10b", webuntis_teacher1_id=64, schuljahr_id=schuljahr.id)
    db_session.add_all([klasse, andere])
    await db_session.commit()
    klasse_id = klasse.id

    transport = ASGITransport(app=test_app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/whoami", headers=HEADERS_BASE)
    assert response.status_code == 200

    assert await _nutzer_klasse_rows(db_session) == {(response.json()["id"], klasse_id, "webuntis_seed")}


@pytest.mark.asyncio
async def test_reseeds_when_code_changes_and_keeps_manual_rows(db_session, schuljahr):
    klasse_alt = Klasse(webuntis_id=1, name="10a", webuntis_teacher1_id=63, schuljahr_id=schuljahr.id)
    klasse_neu = Klasse(webuntis_id=2, name="10b", webuntis_teacher1_id=64, schuljahr_id=schuljahr.id)
    klasse_manuell = Klasse(webuntis_id=3, name="10c", schuljahr_id=schuljahr.id)
    db_session.add_all([klasse_alt, klasse_neu, klasse_manuell])
    await db_session.commit()
    klasse_neu_id, klasse_manuell_id = klasse_neu.id, klasse_manuell.id

    transport = ASGITransport(app=test_app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/whoami", headers=HEADERS_BASE)
        nutzer_id = response.json()["id"]
        db_session.add(NutzerKlasse(nutzer_id=nutzer_id, klasse_id=klasse_manuell_id, quelle="manuell"))
        await db_session.commit()
        response = await client.get("/whoami", headers={**HEADERS_BASE, "X-WordPress-WebUntis-Code": "64"})
    assert response.status_code == 200

    assert await _nutzer_klasse_rows(db_session) == {
        (nutzer_id, klasse_neu_id, "webuntis_seed"),
        (nutzer_id, klasse_manuell_id, "manuell"),
    }


@pytest.mark.asyncio
async def test_removes_seed_rows_when_code_removed(db_session, schuljahr):
    klasse = Klasse(webuntis_id=1, name="10a", webuntis_teacher1_id=63, schuljahr_id=schuljahr.id)
    db_session.add(klasse)
    await db_session.commit()

    transport = ASGITransport(app=test_app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        await client.get("/whoami", headers=HEADERS_BASE)
        assert len(await _nutzer_klasse_rows(db_session)) == 1
        response = await client.get("/whoami", headers={**HEADERS_BASE, "X-WordPress-WebUntis-Code": ""})
    assert response.status_code == 200

    assert (await _get_nutzer(db_session, "jseyfried")).webuntis_teacher_id is None
    assert await _nutzer_klasse_rows(db_session) == set()


@pytest.mark.asyncio
async def test_unchanged_request_does_not_reseed_or_log_takeover(db_session, schuljahr, monkeypatch):
    import app.api.deps as deps_module

    klasse = Klasse(webuntis_id=1, name="10a", webuntis_teacher1_id=63, schuljahr_id=schuljahr.id)
    db_session.add(klasse)
    await db_session.commit()

    aufrufe = []
    original = deps_module.seed_nutzer_klasse_fuer_nutzer

    async def _zaehlender_seed(db, nutzer):
        aufrufe.append(nutzer.id)
        await original(db, nutzer)

    monkeypatch.setattr(deps_module, "seed_nutzer_klasse_fuer_nutzer", _zaehlender_seed)

    transport = ASGITransport(app=test_app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        await client.get("/whoami", headers=HEADERS_BASE)
        await client.get("/whoami", headers=HEADERS_BASE)
        response = await client.get("/whoami", headers=HEADERS_BASE)
    assert response.status_code == 200

    assert len(aufrufe) == 1
    assert len(await _nutzer_klasse_rows(db_session)) == 1
    audit_result = await db_session.execute(select(AuditLog))
    assert [eintrag.aktion for eintrag in audit_result.scalars().all()] == ["wordpress_proxy_created"]
