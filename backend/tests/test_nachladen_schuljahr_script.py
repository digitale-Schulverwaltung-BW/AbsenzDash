from datetime import date, datetime, timezone

import pytest

from app.models.schuljahr import Schuljahr
from app.models.sync_lauf import SyncLauf
from app.schemas.admin import SchuljahrNachladenOut
from app.services.schuljahr_nachladen_service import NachladenNichtMoeglichError
from scripts import nachladen_schuljahr as script


@pytest.mark.asyncio
async def test_finde_schuljahr_id_by_name_and_id(db_session):
    db_session.add(Schuljahr(id=28, name="2025/2026", start_datum=date(2025, 9, 15), end_datum=date(2026, 7, 29)))
    await db_session.commit()

    assert await script.finde_schuljahr_id(db_session, None, "2025/2026") == 28
    assert await script.finde_schuljahr_id(db_session, 5, None) == 5
    with pytest.raises(NachladenNichtMoeglichError, match="2025/2026"):
        await script.finde_schuljahr_id(db_session, None, "1999/2000")


@pytest.mark.asyncio
async def test_run_refuses_while_sync_running(db_session):
    db_session.add(SyncLauf(gestartet_am=datetime.now(timezone.utc), status="laufend", ausgeloest_von="zeitplan"))
    await db_session.commit()

    with pytest.raises(NachladenNichtMoeglichError, match="Sync"):
        await script.run(None, "2025/2026")


def test_formatiere_ergebnis_shows_counts():
    text = script.formatiere_ergebnis(
        SchuljahrNachladenOut(
            schuljahr_id=28, schuljahr_name="2025/2026", von=date(2025, 9, 15), bis=date(2026, 7, 29),
            fehlzeiten_vorher=100, fehlzeiten_nachher=180, klassenbuch_vorher=5, klassenbuch_nachher=9,
            unbekannte_schueler_ids=3,
        )
    )
    assert "100 -> 180 (+80)" in text
    assert "5 -> 9 (+4)" in text
    assert "uebersprungen): 3" in text
