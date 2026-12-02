from datetime import date
from io import BytesIO
from unittest.mock import AsyncMock

import pytest
from fastapi import UploadFile
from sqlalchemy import select

from app.integrations.webuntis_client import WebUntisClient, WebUntisError
from app.models.audit_log import AuditLog
from app.models.fehlzeit import Fehlzeit
from app.models.klasse import Klasse
from app.models.schueler import Schueler
from app.models.schueler_klasse_historie import SchuelerKlasseHistorie
from app.models.schuljahr import Schuljahr
from app.schemas.admin import SchuljahrNachladenOut
from app.services import schuljahr_historie_import_service, schuljahr_nachladen_service, sync_orchestrator

HEADER = "login;shortname;idnumber;lastname;firstname;email;Klasse;birthday;Austrittsdatum;Eintrittsdatum;volljaehrig"


@pytest.fixture(autouse=True)
def nachladen_mock(monkeypatch):
    """commit_import laedt danach Fehlzeiten/Klassenbuch nach (schuljahr_nachladen_service) --
    standardmaessig ohne WebUntis-Netzwerkzugriff gemockt; einzelne Tests ueberschreiben das."""

    async def _fake_aenter(self):
        return self

    async def _fake_aexit(self, *args):
        return None

    monkeypatch.setattr(WebUntisClient, "__aenter__", _fake_aenter)
    monkeypatch.setattr(WebUntisClient, "__aexit__", _fake_aexit)
    mock = AsyncMock(return_value=None)
    monkeypatch.setattr(schuljahr_historie_import_service, "nachladen_schuljahr", mock)
    return mock


def _upload(rows: list[str]) -> UploadFile:
    inhalt = ("\n".join([HEADER, *rows]) + "\n").encode("utf-8")
    return UploadFile(filename="archiv.csv", file=BytesIO(inhalt))


async def _seed_schuljahr(db_session, schuljahr_id: int = 27) -> Schuljahr:
    schuljahr = Schuljahr(id=schuljahr_id, name="2024/2025", start_datum=date(2024, 9, 9), end_datum=date(2025, 7, 30))
    db_session.add(schuljahr)
    await db_session.commit()
    return schuljahr


@pytest.mark.asyncio
async def test_preview_import_counts_known_and_new_schueler(db_session):
    schuljahr = await _seed_schuljahr(db_session)
    db_session.add(Klasse(webuntis_id=1, name="AME56", schuljahr_id=schuljahr.id))
    db_session.add(Schueler(externe_id="ext-bekannt", vorname="Alt", nachname="Bekannt"))
    await db_session.commit()

    upload = _upload(
        [
            '"a";"a";"ext-bekannt";"Bekannt";"Alt";"";"AME56";"01.01.1990";"";"17.03.2020";"ja"',
            '"b";"b";"ext-neu";"Neu";"Person";"";"AME56";"01.01.1990";"";"17.03.2020";"ja"',
        ]
    )

    preview = await schuljahr_historie_import_service.preview_import(db_session, schuljahr.id, upload)

    assert preview.zeilen_gesamt == 2
    assert preview.schueler_bekannt == 1
    assert preview.schueler_neu == 1
    assert preview.unbekannte_klassen == []
    assert preview.uebersprungene_zeilen == 0


@pytest.mark.asyncio
async def test_preview_import_reports_unknown_klasse_names(db_session, monkeypatch):
    """Ein Klassenname ohne lokale klasse-Zeile loest zunaechst den WebUntis-Nachzug aus (siehe
    test_preview_import_fetches_missing_klassen_from_webuntis) - hier liefert WebUntis dafuer
    nichts Passendes, der Name bleibt also unbekannt. WebUntisClient muss deshalb wie im
    Nachbartest gemockt werden, sonst versucht preview_import einen echten Netzwerk-Request."""
    schuljahr = await _seed_schuljahr(db_session)
    await db_session.commit()

    async def _fake_sync_klassen(client, db, schoolyear_id):
        return None

    async def _fake_aenter(self):
        return self

    async def _fake_aexit(self, *args):
        return None

    monkeypatch.setattr(schuljahr_historie_import_service, "sync_klassen", _fake_sync_klassen)
    monkeypatch.setattr(schuljahr_historie_import_service.WebUntisClient, "__aenter__", _fake_aenter)
    monkeypatch.setattr(schuljahr_historie_import_service.WebUntisClient, "__aexit__", _fake_aexit)

    upload = _upload(['"a";"a";"ext-1";"N";"V";"";"UNBEKANNT";"01.01.1990";"";"17.03.2020";"ja"'])

    preview = await schuljahr_historie_import_service.preview_import(db_session, schuljahr.id, upload)

    assert preview.unbekannte_klassen == ["UNBEKANNT"]


@pytest.mark.asyncio
async def test_preview_import_fetches_missing_klassen_from_webuntis(db_session, monkeypatch):
    """Fehlt eine per Klassenname referenzierte klasse-Zeile fuers gewaehlte Schuljahr komplett,
    wird sync_klassen (Plan 16) automatisch mit schoolyear_id=<gewaehltes Jahr> nachgezogen,
    bevor der endgueltige unbekannte_klassen-Abgleich passiert -- siehe Design-Dok Abschnitt 3."""
    schuljahr = await _seed_schuljahr(db_session)
    await db_session.commit()

    async def _fake_sync_klassen(client, db, schoolyear_id):
        db.add(Klasse(webuntis_id=1, name="NACHGEZOGEN", schuljahr_id=schoolyear_id))
        await db.flush()

    async def _fake_aenter(self):
        return self

    async def _fake_aexit(self, *args):
        return None

    monkeypatch.setattr(schuljahr_historie_import_service, "sync_klassen", _fake_sync_klassen)
    monkeypatch.setattr(schuljahr_historie_import_service.WebUntisClient, "__aenter__", _fake_aenter)
    monkeypatch.setattr(schuljahr_historie_import_service.WebUntisClient, "__aexit__", _fake_aexit)

    upload = _upload(['"a";"a";"ext-1";"N";"V";"";"NACHGEZOGEN";"01.01.1990";"";"17.03.2020";"ja"'])

    preview = await schuljahr_historie_import_service.preview_import(db_session, schuljahr.id, upload)

    assert preview.unbekannte_klassen == []


@pytest.mark.asyncio
async def test_preview_import_raises_404_for_unknown_schuljahr(db_session):
    from fastapi import HTTPException

    upload = _upload(['"a";"a";"ext-1";"N";"V";"";"";"01.01.1990";"";"17.03.2020";"ja"'])

    with pytest.raises(HTTPException) as exc_info:
        await schuljahr_historie_import_service.preview_import(db_session, 999999, upload)
    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
async def test_preview_import_counts_skipped_rows_with_broken_dates(db_session):
    schuljahr = await _seed_schuljahr(db_session)
    await db_session.commit()

    upload = _upload(
        [
            '"a";"a";"ext-ok";"N";"V";"";"";"01.01.1990";"";"17.03.2020";"ja"',
            '"b";"b";"ext-broken";"N";"V";"";"";"01.01.1990";"";"NICHT-EIN-DATUM";"ja"',
        ]
    )

    preview = await schuljahr_historie_import_service.preview_import(db_session, schuljahr.id, upload)

    assert preview.zeilen_gesamt == 1
    assert preview.uebersprungene_zeilen == 1


@pytest.mark.asyncio
async def test_commit_import_creates_historie_row_for_existing_schueler_without_touching_live_fields(db_session):
    schuljahr = await _seed_schuljahr(db_session)
    klasse = Klasse(webuntis_id=1, name="AME56", schuljahr_id=schuljahr.id)
    db_session.add(klasse)
    await db_session.flush()
    schueler = Schueler(
        externe_id="ext-1", vorname="Aktuell", nachname="Name", klasse_id=None, aktiv=True
    )
    db_session.add(schueler)
    await db_session.commit()

    upload = _upload(['"a";"a";"ext-1";"Archiv-Nachname";"Archiv-Vorname";"";"AME56";"01.01.1990";"";"17.03.2020";"ja"'])

    result = await schuljahr_historie_import_service.commit_import(db_session, schuljahr.id, upload, admin_nutzer_id=1)

    assert result.zeilen_verarbeitet == 1
    assert result.neu_angelegte_schueler == 0

    await db_session.refresh(schueler)
    # LIVE-Felder bleiben unangetastet -- das ist der Kern des Nicht-Ziels
    assert schueler.vorname == "Aktuell"
    assert schueler.nachname == "Name"
    assert schueler.klasse_id is None
    assert schueler.aktiv is True

    historie = (
        await db_session.execute(select(SchuelerKlasseHistorie).where(SchuelerKlasseHistorie.schueler_id == schueler.id))
    ).scalar_one()
    assert historie.schuljahr_id == schuljahr.id
    assert historie.klasse_id == klasse.id


@pytest.mark.asyncio
async def test_commit_import_creates_minimal_schueler_for_unknown_externe_id(db_session):
    schuljahr = await _seed_schuljahr(db_session)
    await db_session.commit()

    upload = _upload(['"a";"a";"ext-neu";"Neu";"Person";"";"";"01.01.1990";"";"17.03.2020";"ja"'])

    result = await schuljahr_historie_import_service.commit_import(db_session, schuljahr.id, upload, admin_nutzer_id=1)

    assert result.neu_angelegte_schueler == 1
    schueler = (await db_session.execute(select(Schueler).where(Schueler.externe_id == "ext-neu"))).scalar_one()
    assert schueler.vorname == "Person"
    assert schueler.nachname == "Neu"
    assert schueler.klasse_id is None
    assert schueler.aktiv is False  # Spalten-Default, nicht explizit gesetzt


@pytest.mark.asyncio
async def test_commit_import_is_idempotent_on_reimport(db_session):
    schuljahr = await _seed_schuljahr(db_session)
    klasse_alt = Klasse(webuntis_id=1, name="ALT", schuljahr_id=schuljahr.id)
    klasse_neu = Klasse(webuntis_id=2, name="NEU", schuljahr_id=schuljahr.id)
    db_session.add_all([klasse_alt, klasse_neu])
    await db_session.commit()

    await schuljahr_historie_import_service.commit_import(
        db_session, schuljahr.id, _upload(['"a";"a";"ext-1";"N";"V";"";"ALT";"01.01.1990";"";"17.03.2020";"ja"']), admin_nutzer_id=1
    )
    await schuljahr_historie_import_service.commit_import(
        db_session, schuljahr.id, _upload(['"a";"a";"ext-1";"N";"V";"";"NEU";"01.01.1990";"";"17.03.2020";"ja"']), admin_nutzer_id=1
    )

    schueler = (await db_session.execute(select(Schueler).where(Schueler.externe_id == "ext-1"))).scalar_one()
    historie_rows = (
        await db_session.execute(select(SchuelerKlasseHistorie).where(SchuelerKlasseHistorie.schueler_id == schueler.id))
    ).scalars().all()
    assert len(historie_rows) == 1  # kein Duplikat, sondern aktualisiert
    assert historie_rows[0].klasse_id == klasse_neu.id


@pytest.mark.asyncio
async def test_commit_import_writes_audit_log_with_schuljahr_and_counts(db_session):
    schuljahr = await _seed_schuljahr(db_session)
    await db_session.commit()

    await schuljahr_historie_import_service.commit_import(
        db_session,
        schuljahr.id,
        _upload(['"a";"a";"ext-1";"N";"V";"";"";"01.01.1990";"";"17.03.2020";"ja"']),
        admin_nutzer_id=42,
    )

    audit = (
        await db_session.execute(select(AuditLog).where(AuditLog.aktion == "admin_schuljahr_historie_import"))
    ).scalar_one()
    assert audit.user_id == 42
    assert audit.resource_id == str(schuljahr.id)
    assert audit.details["schuljahr_id"] == schuljahr.id
    assert audit.details["zeilen_gesamt"] == 1
    assert audit.details["neu_angelegte_schueler"] == 1


@pytest.mark.asyncio
async def test_commit_import_triggers_nachladen_and_returns_counts(db_session, nachladen_mock):
    schuljahr = await _seed_schuljahr(db_session)
    nachladen_mock.return_value = SchuljahrNachladenOut(
        schuljahr_id=schuljahr.id, schuljahr_name=schuljahr.name, von=schuljahr.start_datum,
        bis=schuljahr.end_datum, fehlzeiten_vorher=1, fehlzeiten_nachher=5, klassenbuch_vorher=0,
        klassenbuch_nachher=2, unbekannte_schueler_ids=3,
    )

    result = await schuljahr_historie_import_service.commit_import(
        db_session, schuljahr.id, _upload(['"a";"a";"ext-1";"N";"V";"";"";"01.01.1990";"";"17.03.2020";"ja"']), admin_nutzer_id=42
    )

    nachladen_mock.assert_awaited_once()
    args, kwargs = nachladen_mock.await_args
    assert args[2] == schuljahr.id
    assert kwargs["nutzer_id"] == 42
    assert result.nachladen.fehlzeiten_nachher == 5
    assert result.nachladen_fehler is None


@pytest.mark.asyncio
async def test_commit_import_stays_committed_when_nachladen_fails(db_session, nachladen_mock):
    schuljahr = await _seed_schuljahr(db_session)
    nachladen_mock.side_effect = WebUntisError("getTimetableWithAbsences fehlgeschlagen")

    result = await schuljahr_historie_import_service.commit_import(
        db_session, schuljahr.id, _upload(['"a";"a";"ext-1";"N";"V";"";"";"01.01.1990";"";"17.03.2020";"ja"']), admin_nutzer_id=1
    )

    assert result.zeilen_verarbeitet == 1
    assert result.nachladen is None
    assert result.nachladen_fehler.startswith("WebUntisError")
    schueler = (await db_session.execute(select(Schueler).where(Schueler.externe_id == "ext-1"))).scalar_one()
    assert (
        await db_session.execute(select(SchuelerKlasseHistorie).where(SchuelerKlasseHistorie.schueler_id == schueler.id))
    ).scalar_one().schuljahr_id == schuljahr.id
    assert (
        await db_session.execute(select(AuditLog).where(AuditLog.aktion == "admin_schuljahr_historie_import"))
    ).scalar_one() is not None


@pytest.mark.asyncio
async def test_commit_import_skips_nachladen_while_sync_running(db_session, nachladen_mock):
    schuljahr = await _seed_schuljahr(db_session)

    async with sync_orchestrator.exklusive_sync_sperre():
        result = await schuljahr_historie_import_service.commit_import(
            db_session, schuljahr.id, _upload(['"a";"a";"ext-1";"N";"V";"";"";"01.01.1990";"";"17.03.2020";"ja"']), admin_nutzer_id=1
        )

    nachladen_mock.assert_not_awaited()
    assert result.zeilen_verarbeitet == 1
    assert "Sync-Lauf aktiv" in result.nachladen_fehler


@pytest.mark.asyncio
async def test_commit_import_loads_fehlzeiten_for_newly_created_schueler(db_session, monkeypatch):
    """Ende-zu-Ende mit dem echten Nachladen: der durch den Import neu angelegte Abgaenger bekommt
    seine Fehlzeiten aus dem (vergangenen) Schuljahr."""
    schuljahr = await _seed_schuljahr(db_session)
    monkeypatch.setattr(
        schuljahr_historie_import_service, "nachladen_schuljahr", schuljahr_nachladen_service.nachladen_schuljahr
    )
    aufrufe = []

    async def _fake_call(self, method, params):
        aufrufe.append((method, params))
        if method == "getTimetableWithAbsences":
            return [
                {"studentId": "ext-1", "date": 20250505, "startTime": 800, "endTime": 845,
                 "subjectId": "Deutsch", "excuseStatus": "entsch.", "absenceReason": "", "absentTime": 45}
            ]
        return []

    monkeypatch.setattr(WebUntisClient, "call", _fake_call)

    result = await schuljahr_historie_import_service.commit_import(
        db_session, schuljahr.id, _upload(['"a";"a";"ext-1";"N";"V";"";"";"01.01.1990";"";"17.03.2020";"ja"']), admin_nutzer_id=1
    )

    assert ("getTimetableWithAbsences", {"options": {"startDate": 20240909, "endDate": 20250730}}) in aufrufe
    assert result.nachladen.fehlzeiten_nachher == 1
    schueler = (await db_session.execute(select(Schueler).where(Schueler.externe_id == "ext-1"))).scalar_one()
    fehlzeit = (await db_session.execute(select(Fehlzeit))).scalar_one()
    assert fehlzeit.schueler_id == schueler.id
