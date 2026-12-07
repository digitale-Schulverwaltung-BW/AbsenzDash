import datetime
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.abteilung import Abteilung
from app.models.ausnahme import Ausnahme
from app.models.bereich import Bereich, bereich_klasse
from app.models.benachrichtigung import Benachrichtigung
from app.models.classreg_category import ClassregCategory
from app.models.excuse_status import ExcuseStatus
from app.models.fehlzeit import Fehlzeit
from app.models.klasse import Klasse
from app.models.klassenbuch_eintrag import KlassenbuchEintrag
from app.models.massnahme import Massnahme
from app.models.massnahmen_typ import MassnahmenTyp
from app.models.nutzer import Nutzer
from app.models.schueler import Schueler
from app.models.schueler_klasse_historie import SchuelerKlasseHistorie
from app.models.schueler_zaehlerstand import SchuelerZaehlerstand
from app.models.schuljahr import Schuljahr
from app.models.stundenraster_periode import StundenrasterPeriode
from app.services import student_query


@pytest.mark.asyncio
async def test_list_students_scopes_by_klasse_ids(db_session, schuljahr):
    klasse_a = Klasse(webuntis_id=1, name="10a", schuljahr_id=schuljahr.id)
    klasse_b = Klasse(webuntis_id=2, name="10b", schuljahr_id=schuljahr.id)
    db_session.add_all([klasse_a, klasse_b])
    await db_session.flush()
    schueler_a = Schueler(externe_id="ext-a", vorname="A", nachname="A", klasse_id=klasse_a.id, aktiv=True)
    schueler_b = Schueler(externe_id="ext-b", vorname="B", nachname="B", klasse_id=klasse_b.id, aktiv=True)
    db_session.add_all([schueler_a, schueler_b])
    await db_session.commit()

    items, total = await student_query.list_students(db_session, scope={klasse_a.id})
    assert total == 1
    assert [s.id for s in items] == [schueler_a.id]


@pytest.mark.asyncio
async def test_list_students_historie_mode_includes_only_students_with_historie_row(db_session):
    schuljahr = Schuljahr(id=27, name="2024/2025", start_datum=date(2024, 9, 9), end_datum=date(2025, 7, 30))
    db_session.add(schuljahr)
    await db_session.flush()
    klasse = Klasse(webuntis_id=1, name="10a", schuljahr_id=schuljahr.id)
    db_session.add(klasse)
    await db_session.flush()
    schueler_mit_historie = Schueler(externe_id="ext-mit", vorname="Mit", nachname="A", aktiv=False)
    schueler_ohne_historie = Schueler(externe_id="ext-ohne", vorname="Ohne", nachname="B", aktiv=True)
    db_session.add_all([schueler_mit_historie, schueler_ohne_historie])
    await db_session.flush()
    db_session.add(
        SchuelerKlasseHistorie(schueler_id=schueler_mit_historie.id, schuljahr_id=schuljahr.id, klasse_id=klasse.id)
    )
    await db_session.commit()

    items, total = await student_query.list_students(db_session, scope=None, historie_schuljahr_id=schuljahr.id)

    assert total == 1
    assert [s.id for s in items] == [schueler_mit_historie.id]  # inaktiv, erscheint trotzdem (Historie-Snapshot)


@pytest.mark.asyncio
async def test_list_students_historie_mode_empty_schuljahr_returns_empty(db_session, schuljahr):
    db_session.add(Schueler(externe_id="ext-1", vorname="A", nachname="A", aktiv=True))
    await db_session.commit()

    items, total = await student_query.list_students(db_session, scope=None, historie_schuljahr_id=999999)

    assert items == []
    assert total == 0


@pytest.mark.asyncio
async def test_list_students_historie_mode_filters_by_klasse_id_via_historie_not_live_klasse_id(db_session):
    schuljahr = Schuljahr(id=27, name="2024/2025", start_datum=date(2024, 9, 9), end_datum=date(2025, 7, 30))
    db_session.add(schuljahr)
    await db_session.flush()
    klasse_a = Klasse(webuntis_id=1, name="10a", schuljahr_id=schuljahr.id)
    klasse_b = Klasse(webuntis_id=2, name="10b", schuljahr_id=schuljahr.id)
    db_session.add_all([klasse_a, klasse_b])
    await db_session.flush()
    # schueler ist LIVE in klasse_b, war historisch aber in klasse_a
    schueler = Schueler(externe_id="ext-1", vorname="A", nachname="A", klasse_id=klasse_b.id, aktiv=True)
    db_session.add(schueler)
    await db_session.flush()
    db_session.add(SchuelerKlasseHistorie(schueler_id=schueler.id, schuljahr_id=schuljahr.id, klasse_id=klasse_a.id))
    await db_session.commit()

    items, total = await student_query.list_students(
        db_session, scope=None, klasse_id=klasse_a.id, historie_schuljahr_id=schuljahr.id
    )
    assert total == 1
    assert [s.id for s in items] == [schueler.id]

    items_b, total_b = await student_query.list_students(
        db_session, scope=None, klasse_id=klasse_b.id, historie_schuljahr_id=schuljahr.id
    )
    assert total_b == 0  # klasse_b ist nur die LIVE-Klasse, nicht die historische -> kein Treffer


@pytest.mark.asyncio
async def test_list_students_historie_mode_filters_by_bereich_id_via_abteilung(db_session):
    """bereich_klasse ist nicht jahresgebunden (wird von sync_bereiche bei jedem Lauf komplett
    fuer das jeweils aktuelle Schuljahr neu aufgebaut, siehe webuntis_bereich_sync.py) - im
    Historie-Modus muss die Bereich-Zuordnung deshalb wie in dashboard_query._bereich_klassen
    (Plan 18) ueber klasse.abteilung_id == bereich.abteilung_id laufen, nicht ueber
    bereich_klasse. Live-Fund 2026-09-22: /students?klasse=<historische-id>&bereich_id=<id> lieferte
    dadurch immer leer, obwohl klasse_id allein Treffer hatte."""
    schuljahr = Schuljahr(id=27, name="2024/2025", start_datum=date(2024, 9, 9), end_datum=date(2025, 7, 30))
    db_session.add(schuljahr)
    await db_session.flush()
    abteilung = Abteilung(webuntis_id=1, name="MEC")
    db_session.add(abteilung)
    await db_session.flush()
    klasse = Klasse(webuntis_id=1, name="10a", schuljahr_id=schuljahr.id, abteilung_id=abteilung.id)
    db_session.add(klasse)
    await db_session.flush()
    bereich = Bereich(name="Mechatronik", abteilung_id=abteilung.id)
    db_session.add(bereich)
    await db_session.flush()
    schueler = Schueler(externe_id="ext-1", vorname="A", nachname="A", aktiv=True)
    db_session.add(schueler)
    await db_session.flush()
    db_session.add(SchuelerKlasseHistorie(schueler_id=schueler.id, schuljahr_id=schuljahr.id, klasse_id=klasse.id))
    await db_session.commit()

    items, total = await student_query.list_students(
        db_session, scope=None, bereich_id=bereich.id, historie_schuljahr_id=schuljahr.id
    )
    assert total == 1
    assert [s.id for s in items] == [schueler.id]


@pytest.mark.asyncio
async def test_list_students_historie_mode_bereich_id_ignores_stale_bereich_klasse_entry(db_session):
    """bereich_klasse kann eine Zeile enthalten, die zufaellig auf dieselbe klasse_id zeigt (weil
    sie zu einem anderen, aktuellen Schuljahr gehoert) -- die historische Bereich-Filterung darf
    sich davon nicht beeinflussen lassen, nur klasse.abteilung_id zaehlt."""
    schuljahr = Schuljahr(id=27, name="2024/2025", start_datum=date(2024, 9, 9), end_datum=date(2025, 7, 30))
    db_session.add(schuljahr)
    await db_session.flush()
    andere_abteilung = Abteilung(webuntis_id=1, name="AND")
    db_session.add(andere_abteilung)
    await db_session.flush()
    klasse = Klasse(webuntis_id=1, name="10a", schuljahr_id=schuljahr.id, abteilung_id=andere_abteilung.id)
    db_session.add(klasse)
    await db_session.flush()
    bereich = Bereich(name="Mechatronik", abteilung_id=None)
    db_session.add(bereich)
    await db_session.flush()
    # Stale/irrefuehrende bereich_klasse-Zeile fuer dieselbe klasse_id, die im Historie-Modus
    # ignoriert werden muss (siehe Docstring oben).
    await db_session.execute(bereich_klasse.insert().values(bereich_id=bereich.id, klasse_id=klasse.id))
    schueler = Schueler(externe_id="ext-1", vorname="A", nachname="A", aktiv=True)
    db_session.add(schueler)
    await db_session.flush()
    db_session.add(SchuelerKlasseHistorie(schueler_id=schueler.id, schuljahr_id=schuljahr.id, klasse_id=klasse.id))
    await db_session.commit()

    items, total = await student_query.list_students(
        db_session, scope=None, bereich_id=bereich.id, historie_schuljahr_id=schuljahr.id
    )
    assert total == 0
    assert items == []


@pytest.mark.asyncio
async def test_list_students_historie_mode_scope_matches_historische_klasse_id(db_session):
    schuljahr = Schuljahr(id=27, name="2024/2025", start_datum=date(2024, 9, 9), end_datum=date(2025, 7, 30))
    db_session.add(schuljahr)
    await db_session.flush()
    klasse_im_scope = Klasse(webuntis_id=1, name="10a", schuljahr_id=schuljahr.id)
    klasse_ausserhalb = Klasse(webuntis_id=2, name="10b", schuljahr_id=schuljahr.id)
    db_session.add_all([klasse_im_scope, klasse_ausserhalb])
    await db_session.flush()
    schueler_im_scope = Schueler(externe_id="ext-1", vorname="A", nachname="A", aktiv=True)
    schueler_ausserhalb = Schueler(externe_id="ext-2", vorname="B", nachname="B", aktiv=True)
    db_session.add_all([schueler_im_scope, schueler_ausserhalb])
    await db_session.flush()
    db_session.add_all(
        [
            SchuelerKlasseHistorie(schueler_id=schueler_im_scope.id, schuljahr_id=schuljahr.id, klasse_id=klasse_im_scope.id),
            SchuelerKlasseHistorie(schueler_id=schueler_ausserhalb.id, schuljahr_id=schuljahr.id, klasse_id=klasse_ausserhalb.id),
        ]
    )
    await db_session.commit()

    items, total = await student_query.list_students(
        db_session, scope={klasse_im_scope.id}, historie_schuljahr_id=schuljahr.id
    )
    assert total == 1
    assert [s.id for s in items] == [schueler_im_scope.id]


@pytest.mark.asyncio
async def test_list_students_returns_empty_for_empty_scope(db_session):
    schueler = Schueler(externe_id="ext-1", vorname="A", nachname="A", aktiv=True)
    db_session.add(schueler)
    await db_session.commit()

    items, total = await student_query.list_students(db_session, scope=set())
    assert items == []
    assert total == 0


@pytest.mark.asyncio
async def test_list_students_filters_by_bereich_id(db_session, schuljahr):
    klasse_a = Klasse(webuntis_id=1, name="10a", schuljahr_id=schuljahr.id)
    klasse_b = Klasse(webuntis_id=2, name="10b", schuljahr_id=schuljahr.id)
    db_session.add_all([klasse_a, klasse_b])
    await db_session.flush()
    bereich = Bereich(name="Oberstufe")
    db_session.add(bereich)
    await db_session.flush()
    await db_session.execute(bereich_klasse.insert().values(bereich_id=bereich.id, klasse_id=klasse_a.id))
    schueler_a = Schueler(externe_id="ext-a", vorname="A", nachname="A", klasse_id=klasse_a.id, aktiv=True)
    schueler_b = Schueler(externe_id="ext-b", vorname="B", nachname="B", klasse_id=klasse_b.id, aktiv=True)
    db_session.add_all([schueler_a, schueler_b])
    await db_session.commit()

    items, total = await student_query.list_students(db_session, scope=None, bereich_id=bereich.id)
    assert total == 1
    assert [s.id for s in items] == [schueler_a.id]


@pytest.mark.asyncio
async def test_list_students_filters_by_min_stufe_and_typ(db_session):
    schueler_hoch = Schueler(externe_id="ext-1", vorname="A", nachname="A", aktiv=True)
    schueler_niedrig = Schueler(externe_id="ext-2", vorname="B", nachname="B", aktiv=True)
    db_session.add_all([schueler_hoch, schueler_niedrig])
    await db_session.flush()
    db_session.add_all(
        [
            SchuelerZaehlerstand(schueler_id=schueler_hoch.id, typ="fehlzeiten", aktueller_stand=8, erreichte_stufe_nr=2),
            SchuelerZaehlerstand(schueler_id=schueler_niedrig.id, typ="fehlzeiten", aktueller_stand=2, erreichte_stufe_nr=1),
        ]
    )
    await db_session.commit()

    items, total = await student_query.list_students(db_session, scope=None, typ="fehlzeiten", min_stufe=2)
    assert total == 1
    assert [s.id for s in items] == [schueler_hoch.id]


@pytest.mark.asyncio
async def test_list_students_nur_auffaellige_excludes_students_without_reached_stufe(db_session):
    schueler_auffaellig = Schueler(externe_id="ext-1", vorname="A", nachname="A", aktiv=True)
    schueler_unauffaellig = Schueler(externe_id="ext-2", vorname="B", nachname="B", aktiv=True)
    db_session.add_all([schueler_auffaellig, schueler_unauffaellig])
    await db_session.flush()
    db_session.add_all(
        [
            SchuelerZaehlerstand(schueler_id=schueler_auffaellig.id, typ="klassenbuch", aktueller_stand=5, erreichte_stufe_nr=1),
            SchuelerZaehlerstand(schueler_id=schueler_unauffaellig.id, typ="klassenbuch", aktueller_stand=1, erreichte_stufe_nr=None),
        ]
    )
    await db_session.commit()

    items, total = await student_query.list_students(db_session, scope=None, nur_auffaellige=True)
    assert total == 1
    assert [s.id for s in items] == [schueler_auffaellig.id]


@pytest.mark.asyncio
async def test_list_students_pagination(db_session):
    schueler_list = [
        Schueler(externe_id=f"ext-{i}", vorname="A", nachname=f"{i:02d}", aktiv=True) for i in range(5)
    ]
    db_session.add_all(schueler_list)
    await db_session.commit()

    items, total = await student_query.list_students(db_session, scope=None, limit=2, offset=1)
    assert total == 5
    assert len(items) == 2
    assert [s.nachname for s in items] == ["01", "02"]


@pytest.mark.asyncio
async def test_load_zaehlerstand_map_synthesizes_default_for_missing_typ(db_session):
    schueler = Schueler(externe_id="ext-1", vorname="A", nachname="A", aktiv=True)
    db_session.add(schueler)
    await db_session.flush()
    db_session.add(SchuelerZaehlerstand(schueler_id=schueler.id, typ="fehlzeiten", aktueller_stand=3, erreichte_stufe_nr=1))
    await db_session.commit()

    result = await student_query.load_zaehlerstand_map(db_session, [schueler.id])
    assert result[schueler.id]["fehlzeiten"] == {"aktueller_stand": 3, "erreichte_stufe_nr": 1}
    assert result[schueler.id]["klassenbuch"] == {"aktueller_stand": 0, "erreichte_stufe_nr": None}


@pytest.mark.asyncio
async def test_load_letzte_benachrichtigung_map_returns_latest_per_schueler(db_session):
    schueler = Schueler(externe_id="ext-1", vorname="A", nachname="A", aktiv=True)
    db_session.add(schueler)
    await db_session.flush()
    aelter = Benachrichtigung(
        schueler_id=schueler.id,
        stufe_nr=1,
        gesendet_am=datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc),
        empfaenger=[],
        status="gesendet",
    )
    neuer = Benachrichtigung(
        schueler_id=schueler.id,
        stufe_nr=2,
        gesendet_am=datetime.datetime(2026, 2, 1, tzinfo=datetime.timezone.utc),
        empfaenger=[],
        status="gesendet",
    )
    db_session.add_all([aelter, neuer])
    await db_session.commit()

    result = await student_query.load_letzte_benachrichtigung_map(db_session, [schueler.id])
    assert result[schueler.id].stufe_nr == 2


@pytest.mark.asyncio
async def test_load_ohne_massnahme_map_flags_missing_followup(db_session):
    schueler_ohne = Schueler(externe_id="ext-1", vorname="A", nachname="A", aktiv=True)
    schueler_mit = Schueler(externe_id="ext-2", vorname="B", nachname="B", aktiv=True)
    db_session.add_all([schueler_ohne, schueler_mit])
    await db_session.flush()
    typ = MassnahmenTyp(name="Gespräch", setzt_zaehler_zurueck=False)
    nutzer = Nutzer(wp_user_id="u1", email="a@b.de", name="A", rolle="klassenlehrkraft")
    db_session.add_all([typ, nutzer])
    await db_session.flush()
    db_session.add(
        Massnahme(
            schueler_id=schueler_mit.id,
            massnahmen_typ_id=typ.id,
            datum=datetime.date(2026, 2, 5),
            erfasst_von_nutzer_id=nutzer.id,
        )
    )
    await db_session.commit()

    benachrichtigung_zeitpunkt = datetime.datetime(2026, 2, 1, tzinfo=datetime.timezone.utc)
    letzte_benachrichtigung = {
        schueler_ohne.id: Benachrichtigung(
            schueler_id=schueler_ohne.id, stufe_nr=1, gesendet_am=benachrichtigung_zeitpunkt, empfaenger=[], status="gesendet"
        ),
        schueler_mit.id: Benachrichtigung(
            schueler_id=schueler_mit.id, stufe_nr=1, gesendet_am=benachrichtigung_zeitpunkt, empfaenger=[], status="gesendet"
        ),
    }

    result = await student_query.load_ohne_massnahme_map(
        db_session, [schueler_ohne.id, schueler_mit.id], letzte_benachrichtigung
    )
    assert result[schueler_ohne.id] is True
    assert result[schueler_mit.id] is False


@pytest.mark.asyncio
async def test_load_student_detail_aggregates_all_sublists(db_session):
    schueler = Schueler(externe_id="ext-1", vorname="A", nachname="A", aktiv=True)
    db_session.add(schueler)
    await db_session.flush()
    typ = MassnahmenTyp(name="Gespräch", setzt_zaehler_zurueck=False)
    nutzer = Nutzer(wp_user_id="u1", email="a@b.de", name="Lehrer A", rolle="klassenlehrkraft")
    db_session.add_all([typ, nutzer])
    await db_session.flush()
    db_session.add(
        Massnahme(
            schueler_id=schueler.id,
            massnahmen_typ_id=typ.id,
            datum=datetime.date(2026, 2, 5),
            erfasst_von_nutzer_id=nutzer.id,
        )
    )
    await db_session.commit()

    detail = await student_query.load_student_detail(db_session, schueler.id)
    assert detail["fehlzeiten"] == []
    assert detail["klassenbuch"] == []
    assert detail["ausnahmen"] == []
    assert detail["benachrichtigungen"] == []
    assert len(detail["massnahmen"]) == 1
    massnahme, typ_name, nutzer_name = detail["massnahmen"][0]
    assert typ_name == "Gespräch"
    assert nutzer_name == "Lehrer A"
    assert detail["zaehlerstand"]["fehlzeiten"] == {"aktueller_stand": 0, "erreichte_stufe_nr": None}


@pytest.mark.asyncio
async def test_load_student_detail_includes_active_and_revoked_ausnahmen(db_session):
    schueler = Schueler(externe_id="ext-1", vorname="A", nachname="A", aktiv=True)
    db_session.add(schueler)
    await db_session.flush()
    aktive_ausnahme = Ausnahme(schueler_id=schueler.id, kategorie="fehlzeiten", grund="Aktiv", aktiv=True)
    aufgehobene_ausnahme = Ausnahme(schueler_id=schueler.id, kategorie="klassenbuch", grund="Aufgehoben", aktiv=False)
    db_session.add_all([aktive_ausnahme, aufgehobene_ausnahme])
    await db_session.commit()

    detail = await student_query.load_student_detail(db_session, schueler.id)
    assert {(a.grund, a.aktiv) for a in detail["ausnahmen"]} == {("Aktiv", True), ("Aufgehoben", False)}


@pytest.mark.asyncio
async def test_list_students_excludes_inactive_students_by_default(db_session):
    aktiv = Schueler(externe_id="ext-1", vorname="A", nachname="A", aktiv=True)
    inaktiv = Schueler(externe_id="ext-2", vorname="B", nachname="B", aktiv=False)
    db_session.add_all([aktiv, inaktiv])
    await db_session.commit()

    items, total = await student_query.list_students(db_session, scope=None)
    assert total == 1
    assert [s.id for s in items] == [aktiv.id]

    items, total = await student_query.list_students(db_session, scope=None, nur_aktive=False)
    assert total == 2


@pytest.mark.asyncio
async def test_list_students_klasse_id_filter_cannot_widen_scope(db_session, schuljahr):
    klasse_a = Klasse(webuntis_id=1, name="10a", schuljahr_id=schuljahr.id)
    klasse_b = Klasse(webuntis_id=2, name="10b", schuljahr_id=schuljahr.id)
    db_session.add_all([klasse_a, klasse_b])
    await db_session.flush()
    db_session.add_all(
        [
            Schueler(externe_id="ext-a", vorname="A", nachname="A", klasse_id=klasse_a.id, aktiv=True),
            Schueler(externe_id="ext-b", vorname="B", nachname="B", klasse_id=klasse_b.id, aktiv=True),
        ]
    )
    await db_session.commit()

    # scope is klasse_a only; caller asks for klasse_b anyway - must get nothing, not klasse_b's student
    items, total = await student_query.list_students(db_session, scope={klasse_a.id}, klasse_id=klasse_b.id)
    assert total == 0
    assert items == []


@pytest.mark.asyncio
async def test_list_students_sorts_by_fehlstunden_descending(db_session, schuljahr):
    klasse = Klasse(webuntis_id=1, name="10a", schuljahr_id=schuljahr.id)
    db_session.add(klasse)
    await db_session.flush()
    schueler_wenig = Schueler(externe_id="ext-wenig", vorname="Wenig", nachname="Fehlstunden", klasse_id=klasse.id, aktiv=True)
    schueler_viel = Schueler(externe_id="ext-viel", vorname="Viel", nachname="Fehlstunden", klasse_id=klasse.id, aktiv=True)
    db_session.add_all([schueler_wenig, schueler_viel])
    await db_session.flush()
    db_session.add_all(
        [
            Fehlzeit(schueler_id=schueler_wenig.id, typ="stunde", datum=date(2025, 10, 1), start_zeit=800, end_zeit=815),
            Fehlzeit(schueler_id=schueler_viel.id, typ="stunde", datum=date(2025, 10, 1), start_zeit=730, end_zeit=815),
            Fehlzeit(schueler_id=schueler_viel.id, typ="stunde", datum=date(2025, 10, 2), start_zeit=730, end_zeit=815),
        ]
    )
    await db_session.commit()

    items, _ = await student_query.list_students(
        db_session, scope=None, von=date(2025, 9, 1), bis=date(2026, 7, 30), sort_by="fehlstunden", sort_dir="desc"
    )

    assert [s.id for s in items] == [schueler_viel.id, schueler_wenig.id]


@pytest.mark.asyncio
async def test_list_students_sorts_by_fehltage_ascending(db_session):
    schueler_null = Schueler(externe_id="ext-0", vorname="Null", nachname="A", aktiv=True)
    schueler_zwei = Schueler(externe_id="ext-2", vorname="Zwei", nachname="B", aktiv=True)
    db_session.add_all([schueler_null, schueler_zwei])
    await db_session.flush()
    db_session.add_all(
        [
            Fehlzeit(schueler_id=schueler_zwei.id, typ="tag", datum=date(2025, 10, 1), start_zeit=0, end_zeit=2359),
            Fehlzeit(schueler_id=schueler_zwei.id, typ="tag", datum=date(2025, 10, 2), start_zeit=0, end_zeit=2359),
        ]
    )
    await db_session.commit()

    items, _ = await student_query.list_students(
        db_session, scope=None, von=date(2025, 9, 1), bis=date(2026, 7, 30), sort_by="fehltage", sort_dir="asc"
    )

    assert [s.id for s in items] == [schueler_null.id, schueler_zwei.id]


@pytest.mark.asyncio
async def test_list_students_default_sort_is_unchanged_name_order(db_session):
    schueler_z = Schueler(externe_id="ext-z", vorname="A", nachname="Zeta", aktiv=True)
    schueler_a = Schueler(externe_id="ext-a", vorname="A", nachname="Anton", aktiv=True)
    db_session.add_all([schueler_z, schueler_a])
    await db_session.commit()

    items, _ = await student_query.list_students(db_session, scope=None)

    assert [s.id for s in items] == [schueler_a.id, schueler_z.id]


@pytest.mark.asyncio
async def test_load_excuse_status_map_returns_rows_by_id(db_session):
    status_a = ExcuseStatus(name="E", long_name="Entschuldigt", zaehlt_als_entschuldigt=True)
    status_b = ExcuseStatus(name="U", long_name="Unentschuldigt", zaehlt_als_entschuldigt=False)
    db_session.add_all([status_a, status_b])
    await db_session.commit()

    result = await student_query.load_excuse_status_map(db_session, [status_a.id])
    assert set(result.keys()) == {status_a.id}
    assert result[status_a.id].long_name == "Entschuldigt"


@pytest.mark.asyncio
async def test_load_excuse_status_map_returns_empty_dict_for_empty_input(db_session):
    result = await student_query.load_excuse_status_map(db_session, [])
    assert result == {}


@pytest.mark.asyncio
async def test_load_classreg_category_map_returns_rows_by_id(db_session):
    kategorie = ClassregCategory(name="verspaetet", long_name="Verspätung", group_name="fehlzeiten")
    db_session.add(kategorie)
    await db_session.commit()

    result = await student_query.load_classreg_category_map(db_session, [kategorie.id])
    assert result[kategorie.id].long_name == "Verspätung"


@pytest.mark.asyncio
async def test_load_classreg_category_map_returns_empty_dict_for_empty_input(db_session):
    result = await student_query.load_classreg_category_map(db_session, [])
    assert result == {}


@pytest.mark.asyncio
async def test_load_schueler_rohzahlen_counts_within_range(db_session):
    schueler_a = Schueler(externe_id="ext-a", vorname="A", nachname="A")
    schueler_b = Schueler(externe_id="ext-b", vorname="B", nachname="B")
    kategorie = ClassregCategory(name="stören", long_name="Störung des Unterrichts", group_name="Störung")
    db_session.add_all([schueler_a, schueler_b, kategorie])
    await db_session.flush()

    db_session.add_all(
        [
            # schueler_a: 2 Fehltage, 1 Fehlstunde (730-815 = 45 Min. -> 1.00 Fehlstunde) within range,
            # 1 Fehltag outside range
            Fehlzeit(schueler_id=schueler_a.id, typ="tag", datum=date(2025, 10, 1), start_zeit=0, end_zeit=2359),
            Fehlzeit(schueler_id=schueler_a.id, typ="tag", datum=date(2025, 11, 1), start_zeit=0, end_zeit=2359),
            Fehlzeit(schueler_id=schueler_a.id, typ="stunde", datum=date(2025, 10, 5), start_zeit=730, end_zeit=815),
            Fehlzeit(schueler_id=schueler_a.id, typ="tag", datum=date(2024, 10, 1), start_zeit=0, end_zeit=2359),
            KlassenbuchEintrag(
                schueler_id=schueler_a.id, webuntis_id=1, kategorie_id=kategorie.id, datum=date(2025, 10, 2)
            ),
            # schueler_b: nothing in range
            Fehlzeit(schueler_id=schueler_b.id, typ="tag", datum=date(2024, 10, 1), start_zeit=0, end_zeit=2359),
        ]
    )
    await db_session.commit()

    result = await student_query.load_schueler_rohzahlen(
        db_session, [schueler_a.id, schueler_b.id], date(2025, 9, 15), date(2026, 7, 29)
    )

    assert result[schueler_a.id]["fehltage"] == {"gesamt": 2, "entschuldigt": 0, "unentschuldigt": 2}
    assert result[schueler_a.id]["fehlstunden"] == {
        "gesamt": Decimal("1.00"), "entschuldigt": Decimal("0.00"), "unentschuldigt": Decimal("1.00"),
    }
    assert result[schueler_a.id]["klassenbuch_anzahl"] == 1
    assert result[schueler_b.id]["fehltage"] == {"gesamt": 0, "entschuldigt": 0, "unentschuldigt": 0}
    assert result[schueler_b.id]["fehlstunden"] == {
        "gesamt": Decimal("0.00"), "entschuldigt": Decimal("0.00"), "unentschuldigt": Decimal("0.00"),
    }
    assert result[schueler_b.id]["klassenbuch_anzahl"] == 0


@pytest.mark.asyncio
async def test_load_schueler_rohzahlen_splits_by_excuse_status(db_session):
    schueler = Schueler(externe_id="ext-a", vorname="A", nachname="A")
    entschuldigt = ExcuseStatus(name="entsch.", zaehlt_als_entschuldigt=True)
    nicht_entschuldigt = ExcuseStatus(name="nicht entsch.", zaehlt_als_entschuldigt=False)
    db_session.add_all([schueler, entschuldigt, nicht_entschuldigt])
    await db_session.flush()
    db_session.add_all(
        [
            Fehlzeit(
                schueler_id=schueler.id, typ="tag", datum=date(2025, 10, 1), start_zeit=0, end_zeit=2359,
                excuse_status_id=entschuldigt.id,
            ),
            Fehlzeit(
                schueler_id=schueler.id, typ="tag", datum=date(2025, 10, 2), start_zeit=0, end_zeit=2359,
                excuse_status_id=nicht_entschuldigt.id,
            ),
            # kein excuse_status_id gesetzt -> zaehlt als unentschuldigt
            Fehlzeit(schueler_id=schueler.id, typ="tag", datum=date(2025, 10, 3), start_zeit=0, end_zeit=2359),
        ]
    )
    await db_session.commit()

    result = await student_query.load_schueler_rohzahlen(db_session, [schueler.id], date(2025, 9, 15), date(2026, 7, 29))

    assert result[schueler.id]["fehltage"] == {"gesamt": 3, "entschuldigt": 1, "unentschuldigt": 2}


@pytest.mark.asyncio
async def test_load_schueler_rohzahlen_fehlstunden_gesamt_rounds_combined_minutes_once(db_session):
    """Regression: 'gesamt' muss aus der Summe der Roh-Minuten beider Buckets EINMAL gerundet
    werden, nicht aus der Summe zweier bereits (je fuer sich) gerundeter Bucket-Werte. 25 Min.
    entschuldigt + 25 Min. unentschuldigt = 50 Min. gesamt -> round(50/45, 2) = 1.11. Die alte,
    fehlerhafte Implementierung haette stattdessen round(25/45,2) + round(25/45,2) = 0.56 + 0.56
    = 1.12 geliefert - ein 0.01-Diskrepanz gegenueber eskalations_pruefung.py/dashboard_query.py,
    die beide einmalig ueber die Gesamt-Minuten runden."""
    schueler = Schueler(externe_id="ext-a", vorname="A", nachname="A")
    entschuldigt = ExcuseStatus(name="entsch.", zaehlt_als_entschuldigt=True)
    nicht_entschuldigt = ExcuseStatus(name="nicht entsch.", zaehlt_als_entschuldigt=False)
    db_session.add_all([schueler, entschuldigt, nicht_entschuldigt])
    await db_session.flush()
    db_session.add_all(
        [
            # 800-825 = 25 Minuten, entschuldigt
            Fehlzeit(
                schueler_id=schueler.id, typ="stunde", datum=date(2025, 10, 1), start_zeit=800, end_zeit=825,
                excuse_status_id=entschuldigt.id,
            ),
            # 900-925 = 25 Minuten, unentschuldigt
            Fehlzeit(
                schueler_id=schueler.id, typ="stunde", datum=date(2025, 10, 2), start_zeit=900, end_zeit=925,
                excuse_status_id=nicht_entschuldigt.id,
            ),
        ]
    )
    await db_session.commit()

    result = await student_query.load_schueler_rohzahlen(db_session, [schueler.id], date(2025, 9, 15), date(2026, 7, 29))

    assert result[schueler.id]["fehlstunden"] == {
        "gesamt": Decimal("1.11"), "entschuldigt": Decimal("0.56"), "unentschuldigt": Decimal("0.56"),
    }


@pytest.mark.asyncio
async def test_load_schueler_rohzahlen_without_date_range_counts_all_time(db_session):
    schueler = Schueler(externe_id="ext-a", vorname="A", nachname="A")
    db_session.add(schueler)
    await db_session.flush()
    db_session.add_all(
        [
            Fehlzeit(schueler_id=schueler.id, typ="tag", datum=date(2020, 1, 1), start_zeit=0, end_zeit=2359),
            Fehlzeit(schueler_id=schueler.id, typ="tag", datum=date(2026, 1, 1), start_zeit=0, end_zeit=2359),
        ]
    )
    await db_session.commit()

    result = await student_query.load_schueler_rohzahlen(db_session, [schueler.id], None, None)

    assert result[schueler.id]["fehltage"]["gesamt"] == 2


@pytest.mark.asyncio
async def test_load_student_detail_filters_by_range_except_massnahmen(db_session):
    schueler = Schueler(externe_id="ext-1", vorname="A", nachname="B")
    typ = MassnahmenTyp(name="Nachsitzen", setzt_zaehler_zurueck=False)
    nutzer = Nutzer(wp_user_id="u1", email="a@b.de", name="A", rolle="klassenlehrkraft")
    kategorie = ClassregCategory(name="stören", long_name="Störung des Unterrichts", group_name="Störung")
    db_session.add_all([schueler, typ, nutzer, kategorie])
    await db_session.flush()

    db_session.add_all(
        [
            Fehlzeit(schueler_id=schueler.id, typ="tag", datum=date(2025, 10, 1), start_zeit=0, end_zeit=2359),
            Fehlzeit(schueler_id=schueler.id, typ="tag", datum=date(2024, 10, 1), start_zeit=0, end_zeit=2359),
            KlassenbuchEintrag(schueler_id=schueler.id, webuntis_id=1, kategorie_id=kategorie.id, datum=date(2025, 11, 1)),
            KlassenbuchEintrag(schueler_id=schueler.id, webuntis_id=2, kategorie_id=kategorie.id, datum=date(2024, 11, 1)),
            Benachrichtigung(
                schueler_id=schueler.id, stufe_nr=1, gesendet_am=datetime.datetime(2025, 12, 1, tzinfo=datetime.timezone.utc),
                empfaenger=[], status="gesendet",
            ),
            Benachrichtigung(
                schueler_id=schueler.id, stufe_nr=1, gesendet_am=datetime.datetime(2024, 12, 1, tzinfo=datetime.timezone.utc),
                empfaenger=[], status="gesendet",
            ),
            Ausnahme(schueler_id=schueler.id, kategorie="fehlzeiten", grund="im Bereich", gueltig_bis=None),
            Massnahme(schueler_id=schueler.id, massnahmen_typ_id=typ.id, datum=date(2024, 6, 1), erfasst_von_nutzer_id=nutzer.id),
        ]
    )
    await db_session.commit()

    # bis liegt bewusst weit in der Zukunft (statt am "Ende des Schuljahres 2025/2026"), damit der
    # Test unabhaengig vom tatsaechlichen Testlaufdatum ist: Ausnahme.created_at wird beim Insert
    # auf "jetzt" gesetzt, und die Ausnahme soll trotzdem als ueberlappend gelten (unbefristet).
    detail = await student_query.load_student_detail(
        db_session, schueler.id, von=date(2025, 9, 15), bis=date(2099, 12, 31), ist_historie=True
    )

    assert [f.datum for f in detail["fehlzeiten"]] == [date(2025, 10, 1)]
    assert [k.datum for k in detail["klassenbuch"]] == [date(2025, 11, 1)]
    assert len(detail["benachrichtigungen"]) == 1
    assert len(detail["ausnahmen"]) == 1  # unbefristet, created vor dem Zeitraum, gilt trotzdem als ueberlappend
    assert len(detail["massnahmen"]) == 1  # Massnahmen NIE gefiltert, auch die von 2024 bleibt sichtbar
    assert detail["zaehlerstand"] == {}


@pytest.mark.asyncio
async def test_load_student_detail_computes_dauer_anzeige_for_fehlzeiten(db_session):
    schueler = Schueler(externe_id="ext-1", vorname="A", nachname="B")
    db_session.add(schueler)
    await db_session.flush()
    db_session.add_all(
        [
            Fehlzeit(schueler_id=schueler.id, typ="tag", datum=date(2026, 2, 2), start_zeit=0, end_zeit=2359),
            Fehlzeit(schueler_id=schueler.id, typ="stunde", datum=date(2026, 2, 2), start_zeit=730, end_zeit=745),
        ]
    )
    await db_session.commit()

    detail = await student_query.load_student_detail(db_session, schueler.id)

    by_typ = {f.typ: f for f in detail["fehlzeiten"]}
    assert by_typ["tag"].dauer_anzeige == "ganztägig"
    assert by_typ["stunde"].dauer_anzeige == "15 Minuten (7:30–7:45)"


@pytest.mark.asyncio
async def test_load_student_detail_uses_stundenraster_when_available(db_session):
    schueler = Schueler(externe_id="ext-1", vorname="A", nachname="B")
    db_session.add(schueler)
    await db_session.flush()
    db_session.add(Fehlzeit(schueler_id=schueler.id, typ="stunde", datum=date(2026, 2, 2), start_zeit=730, end_zeit=745))
    db_session.add(StundenrasterPeriode(wochentag=1, stunde_nr=1, start_zeit=730, end_zeit=815))
    await db_session.commit()

    detail = await student_query.load_student_detail(db_session, schueler.id)

    assert detail["fehlzeiten"][0].dauer_anzeige == "15 Minuten (Stunde 1)"


@pytest.mark.asyncio
async def test_load_historische_klasse_map_reads_from_historie_not_live_klasse_id(db_session, schuljahr):
    schuljahr_alt = Schuljahr(id=27, name="2024/2025", start_datum=date(2024, 9, 9), end_datum=date(2025, 7, 30))
    db_session.add(schuljahr_alt)
    await db_session.flush()
    klasse_alt = Klasse(webuntis_id=1, name="10a", schuljahr_id=schuljahr_alt.id)
    klasse_neu = Klasse(webuntis_id=1, name="10b", schuljahr_id=schuljahr.id)
    db_session.add_all([klasse_alt, klasse_neu])
    await db_session.flush()
    schueler = Schueler(externe_id="ext-1", vorname="A", nachname="B", klasse_id=klasse_neu.id)
    schueler_ohne_snapshot = Schueler(externe_id="ext-2", vorname="C", nachname="D", klasse_id=klasse_neu.id)
    db_session.add_all([schueler, schueler_ohne_snapshot])
    await db_session.flush()
    db_session.add(SchuelerKlasseHistorie(schueler_id=schueler.id, schuljahr_id=schuljahr_alt.id, klasse_id=klasse_alt.id))
    await db_session.commit()

    result = await student_query.load_historische_klasse_map(
        db_session, [schueler.id, schueler_ohne_snapshot.id], schuljahr_alt.id
    )

    assert result[schueler.id].name == "10a"  # aus der Historie, NICHT die live klasse_neu
    assert result[schueler_ohne_snapshot.id] is None  # keine Historie-Zeile -> unbekannt


@pytest.mark.asyncio
async def test_load_historische_klasse_map_none_when_historie_klasse_id_is_null(db_session, schuljahr):
    schueler = Schueler(externe_id="ext-1", vorname="A", nachname="B")
    db_session.add(schueler)
    await db_session.flush()
    db_session.add(SchuelerKlasseHistorie(schueler_id=schueler.id, schuljahr_id=schuljahr.id, klasse_id=None))
    await db_session.commit()

    result = await student_query.load_historische_klasse_map(db_session, [schueler.id], schuljahr.id)

    assert result[schueler.id] is None


@pytest.mark.asyncio
async def test_student_hat_historie_eintrag_true_when_row_exists_even_with_null_klasse(db_session, schuljahr):
    schueler = Schueler(externe_id="ext-1", vorname="A", nachname="A", aktiv=True)
    db_session.add(schueler)
    await db_session.flush()
    db_session.add(SchuelerKlasseHistorie(schueler_id=schueler.id, schuljahr_id=schuljahr.id, klasse_id=None))
    await db_session.commit()

    assert await student_query.student_hat_historie_eintrag(db_session, schueler.id, schuljahr.id) is True


@pytest.mark.asyncio
async def test_student_hat_historie_eintrag_false_when_no_row(db_session, schuljahr):
    schueler = Schueler(externe_id="ext-1", vorname="A", nachname="A", aktiv=True)
    db_session.add(schueler)
    await db_session.commit()

    assert await student_query.student_hat_historie_eintrag(db_session, schueler.id, schuljahr.id) is False


@pytest.mark.asyncio
async def test_student_hat_historie_eintrag_false_for_other_schuljahr(db_session):
    schuljahr_a = Schuljahr(id=27, name="2024/2025", start_datum=date(2024, 9, 9), end_datum=date(2025, 7, 30))
    schuljahr_b = Schuljahr(id=28, name="2025/2026", start_datum=date(2025, 9, 15), end_datum=date(2026, 7, 29))
    db_session.add_all([schuljahr_a, schuljahr_b])
    await db_session.flush()
    schueler = Schueler(externe_id="ext-1", vorname="A", nachname="A", aktiv=True)
    db_session.add(schueler)
    await db_session.flush()
    db_session.add(SchuelerKlasseHistorie(schueler_id=schueler.id, schuljahr_id=schuljahr_a.id, klasse_id=None))
    await db_session.commit()

    assert await student_query.student_hat_historie_eintrag(db_session, schueler.id, schuljahr_b.id) is False


# --- load_trend_map (Trend-Anzeige, Plan 2026-10-07) -------------------------------------------
# Festes "heute"; tage=7 -> aktuelles Fenster 2026-10-01..2026-10-07, Vorfenster 2026-09-24..2026-09-30.

TREND_HEUTE = date(2026, 10, 7)
TREND_SCHULJAHR_START = date(2026, 8, 31)


async def _trend_schueler(db_session) -> Schueler:
    schueler = Schueler(externe_id="ext-trend", vorname="T", nachname="T")
    db_session.add(schueler)
    await db_session.flush()
    return schueler


def _tage(schueler_id: int, datum: date, anzahl: int, invalid: bool = False) -> list[Fehlzeit]:
    """anzahl Ganztags-Fehlzeiten an aufeinanderfolgenden Tagen ab datum (uq_fehlzeit_identity)."""
    return [
        Fehlzeit(
            schueler_id=schueler_id, typ="tag", datum=datum + datetime.timedelta(days=i),
            start_zeit=0, end_zeit=2359, invalid=invalid,
        )
        for i in range(anzahl)
    ]


def _stunden(schueler_id: int, datum: date, anzahl: int) -> list[Fehlzeit]:
    """anzahl Einzelstunden a 45 Min. (= je 1.00 Fehlstunde) am selben Tag, versetzt (730-815, 830-915, ...)."""
    return [
        Fehlzeit(
            schueler_id=schueler_id, typ="stunde", datum=datum,
            start_zeit=730 + 100 * i, end_zeit=815 + 100 * i,
        )
        for i in range(anzahl)
    ]


async def _trend(db_session, schueler_id, tage=7, schuljahr_start=TREND_SCHULJAHR_START, heute=TREND_HEUTE):
    result = await student_query.load_trend_map(db_session, [schueler_id], heute, tage, schuljahr_start)
    return result[schueler_id]


def test_trend_konstanten():
    assert student_query.TREND_MIN_DIFF_FEHLTAGE == 2
    assert student_query.TREND_MIN_DIFF_FEHLSTUNDEN == 4


@pytest.mark.asyncio
async def test_load_trend_map_empty_input(db_session):
    assert await student_query.load_trend_map(db_session, [], TREND_HEUTE, 7, TREND_SCHULJAHR_START) == {}


@pytest.mark.asyncio
async def test_load_trend_map_leere_fenster_sind_gleich(db_session):
    schueler = await _trend_schueler(db_session)
    await db_session.commit()
    trend = await _trend(db_session, schueler.id)
    assert trend["fehltage"] == {"aktuell": 0, "vorher": 0, "richtung": "gleich"}
    assert trend["fehlstunden"] == {"aktuell": Decimal("0.00"), "vorher": Decimal("0.00"), "richtung": "gleich"}


@pytest.mark.asyncio
async def test_load_trend_map_fehltage_steigend_gleich_fallend(db_session):
    schueler = await _trend_schueler(db_session)
    db_session.add_all(_tage(schueler.id, date(2026, 10, 3), 3) + _tage(schueler.id, date(2026, 9, 28), 1))
    await db_session.commit()
    assert (await _trend(db_session, schueler.id))["fehltage"] == {"aktuell": 3, "vorher": 1, "richtung": "steigend"}

    db_session.add_all(_tage(schueler.id, date(2026, 9, 29), 1))  # vorher 2 -> diff 1 = gleich
    await db_session.commit()
    assert (await _trend(db_session, schueler.id))["fehltage"] == {"aktuell": 3, "vorher": 2, "richtung": "gleich"}

    db_session.add_all(_tage(schueler.id, date(2026, 9, 25), 2))  # vorher 4 -> diff -1 = gleich
    db_session.add_all(_tage(schueler.id, date(2026, 9, 30), 1))  # vorher 5 -> diff -2 = fallend
    await db_session.commit()
    assert (await _trend(db_session, schueler.id))["fehltage"] == {"aktuell": 3, "vorher": 5, "richtung": "fallend"}


@pytest.mark.asyncio
async def test_load_trend_map_fehltage_genau_an_mindestdifferenz(db_session):
    schueler = await _trend_schueler(db_session)
    # vorher 2, aktuell 3 -> diff +1 (darunter) -> gleich; aktuell 4 -> diff +2 (darauf) -> steigend
    db_session.add_all(_tage(schueler.id, date(2026, 9, 28), 2) + _tage(schueler.id, date(2026, 10, 3), 3))
    await db_session.commit()
    assert (await _trend(db_session, schueler.id))["fehltage"]["richtung"] == "gleich"
    db_session.add_all(_tage(schueler.id, date(2026, 10, 6), 1))
    await db_session.commit()
    assert (await _trend(db_session, schueler.id))["fehltage"]["richtung"] == "steigend"


@pytest.mark.asyncio
async def test_load_trend_map_fehlstunden_genau_an_mindestdifferenz(db_session):
    schueler = await _trend_schueler(db_session)
    db_session.add_all(_stunden(schueler.id, date(2026, 10, 3), 3))
    await db_session.commit()
    trend = (await _trend(db_session, schueler.id))["fehlstunden"]
    assert trend == {"aktuell": Decimal("3.00"), "vorher": Decimal("0.00"), "richtung": "gleich"}  # diff 3 < 4
    db_session.add_all(_stunden(schueler.id, date(2026, 10, 4), 1))
    await db_session.commit()
    assert (await _trend(db_session, schueler.id))["fehlstunden"]["richtung"] == "steigend"  # diff 4 = Schwelle


@pytest.mark.asyncio
async def test_load_trend_map_fehlstunden_fallend_und_getrennt_von_fehltagen(db_session):
    schueler = await _trend_schueler(db_session)
    db_session.add_all(_stunden(schueler.id, date(2026, 9, 25), 5) + _tage(schueler.id, date(2026, 10, 2), 1))
    await db_session.commit()
    trend = await _trend(db_session, schueler.id)
    assert trend["fehlstunden"] == {"aktuell": Decimal("0.00"), "vorher": Decimal("5.00"), "richtung": "fallend"}
    assert trend["fehltage"] == {"aktuell": 1, "vorher": 0, "richtung": "gleich"}  # Stunden zaehlen nicht als Tage


@pytest.mark.asyncio
async def test_load_trend_map_ignoriert_invalid_und_zaehlt_alle_excuse_status(db_session):
    schueler = await _trend_schueler(db_session)
    status = ExcuseStatus(id=1, name="entsch", long_name="entschuldigt", zaehlt_als_entschuldigt=True)
    db_session.add(status)
    await db_session.flush()
    db_session.add_all(
        _tage(schueler.id, date(2026, 10, 1), 5, invalid=True)
        + _tage(schueler.id, date(2026, 10, 6), 1)
        + [
            Fehlzeit(
                schueler_id=schueler.id, typ="tag", datum=date(2026, 10, 7), start_zeit=0, end_zeit=2359,
                excuse_status_id=status.id,
            )
        ]
    )
    await db_session.commit()
    assert (await _trend(db_session, schueler.id))["fehltage"] == {"aktuell": 2, "vorher": 0, "richtung": "steigend"}


@pytest.mark.asyncio
async def test_load_trend_map_fenstergrenzen(db_session):
    schueler = await _trend_schueler(db_session)
    db_session.add_all(
        _tage(schueler.id, date(2026, 10, 7), 1)  # heute -> aktuell
        + _tage(schueler.id, date(2026, 10, 1), 1)  # heute-6 -> aktuell
        + _tage(schueler.id, date(2026, 9, 30), 1)  # heute-7 -> vorher
        + _tage(schueler.id, date(2026, 9, 24), 1)  # heute-13 -> vorher
        + _tage(schueler.id, date(2026, 9, 20), 4)  # bis heute-14 -> ausserhalb
        + _tage(schueler.id, date(2026, 10, 8), 4)  # Zukunft -> ausserhalb
    )
    await db_session.commit()
    assert (await _trend(db_session, schueler.id))["fehltage"] == {"aktuell": 2, "vorher": 2, "richtung": "gleich"}


@pytest.mark.asyncio
async def test_load_trend_map_vorfenster_vor_schuljahresbeginn_keine_richtung(db_session):
    schueler = await _trend_schueler(db_session)
    db_session.add_all(_tage(schueler.id, date(2026, 10, 3), 5))
    await db_session.commit()
    # Vorfenster beginnt am 2026-09-24; Schuljahresbeginn 2026-09-25 -> Vorfenster teilweise davor
    trend = await _trend(db_session, schueler.id, schuljahr_start=date(2026, 9, 25))
    assert trend["fehltage"] == {"aktuell": 5, "vorher": 0, "richtung": None}
    assert trend["fehlstunden"]["richtung"] is None
    # Schuljahresbeginn genau am Vorfenster-Start -> fairer Vergleich moeglich
    trend = await _trend(db_session, schueler.id, schuljahr_start=date(2026, 9, 24))
    assert trend["fehltage"]["richtung"] == "steigend"


@pytest.mark.asyncio
async def test_load_trend_map_ohne_schuljahr_start_wird_berechnet(db_session):
    schueler = await _trend_schueler(db_session)
    db_session.add_all(_tage(schueler.id, date(2026, 10, 3), 5))
    await db_session.commit()
    assert (await _trend(db_session, schueler.id, schuljahr_start=None))["fehltage"]["richtung"] == "steigend"


@pytest.mark.asyncio
async def test_load_trend_map_tage_14_und_mehrere_schueler(db_session):
    a = await _trend_schueler(db_session)
    b = Schueler(externe_id="ext-trend-b", vorname="B", nachname="B")
    db_session.add(b)
    await db_session.flush()
    # tage=14: aktuell 2026-09-24..10-07, vorher 2026-09-10..09-23
    db_session.add_all(_tage(a.id, date(2026, 9, 24), 3) + _tage(b.id, date(2026, 9, 10), 3))
    await db_session.commit()
    result = await student_query.load_trend_map(db_session, [a.id, b.id], TREND_HEUTE, 14, TREND_SCHULJAHR_START)
    assert result[a.id]["fehltage"] == {"aktuell": 3, "vorher": 0, "richtung": "steigend"}
    assert result[b.id]["fehltage"] == {"aktuell": 0, "vorher": 3, "richtung": "fallend"}


# --- Klassenbuch-Kategorien: nur zaehlende Kategorien zaehlen, Anzeige zeigt alle ---


async def _kategorien_zaehlend_und_lob(db_session) -> tuple[ClassregCategory, ClassregCategory]:
    zaehlend = ClassregCategory(name="stören", webuntis_id=1)
    lob = ClassregCategory(name="Lob", webuntis_id=2, zaehlt=False)
    db_session.add_all([zaehlend, lob])
    await db_session.flush()
    return zaehlend, lob


@pytest.mark.asyncio
async def test_load_schueler_rohzahlen_ignoriert_nicht_zaehlende_kategorien(db_session):
    schueler = Schueler(externe_id="ext-a", vorname="A", nachname="A")
    db_session.add(schueler)
    zaehlend, lob = await _kategorien_zaehlend_und_lob(db_session)
    db_session.add_all(
        [
            KlassenbuchEintrag(schueler_id=schueler.id, webuntis_id=1, kategorie_id=zaehlend.id, datum=date(2025, 10, 1)),
            KlassenbuchEintrag(schueler_id=schueler.id, webuntis_id=2, kategorie_id=lob.id, datum=date(2025, 10, 2)),
            KlassenbuchEintrag(schueler_id=schueler.id, webuntis_id=3, kategorie_id=lob.id, datum=date(2025, 10, 3)),
        ]
    )
    await db_session.commit()

    result = await student_query.load_schueler_rohzahlen(db_session, [schueler.id], date(2025, 9, 15), date(2026, 7, 29))

    assert result[schueler.id]["klassenbuch_anzahl"] == 1


@pytest.mark.asyncio
async def test_list_students_sort_klassenbuch_anzahl_ignoriert_nicht_zaehlende_kategorien(db_session):
    # schueler_lob hat 3 Eintraege, aber alle in einer nicht zaehlenden Kategorie -> zaehlt als 0.
    schueler_lob = Schueler(externe_id="ext-l", vorname="L", nachname="A", aktiv=True)
    schueler_eins = Schueler(externe_id="ext-1", vorname="E", nachname="B", aktiv=True)
    db_session.add_all([schueler_lob, schueler_eins])
    zaehlend, lob = await _kategorien_zaehlend_und_lob(db_session)
    db_session.add_all(
        [
            KlassenbuchEintrag(schueler_id=schueler_lob.id, webuntis_id=i, kategorie_id=lob.id, datum=date(2025, 10, i))
            for i in range(1, 4)
        ]
        + [KlassenbuchEintrag(schueler_id=schueler_eins.id, webuntis_id=10, kategorie_id=zaehlend.id, datum=date(2025, 10, 5))]
    )
    await db_session.commit()

    items, _ = await student_query.list_students(
        db_session, scope=None, von=date(2025, 9, 1), bis=date(2026, 7, 30), sort_by="klassenbuch_anzahl", sort_dir="desc"
    )

    assert [s.id for s in items] == [schueler_eins.id, schueler_lob.id]


@pytest.mark.asyncio
async def test_load_student_detail_liefert_alle_klassenbuch_eintraege_mit_zaehlt(db_session):
    schueler = Schueler(externe_id="ext-1", vorname="A", nachname="B")
    db_session.add(schueler)
    zaehlend, lob = await _kategorien_zaehlend_und_lob(db_session)
    db_session.add_all(
        [
            KlassenbuchEintrag(schueler_id=schueler.id, webuntis_id=1, kategorie_id=zaehlend.id, datum=date(2025, 10, 1)),
            KlassenbuchEintrag(schueler_id=schueler.id, webuntis_id=2, kategorie_id=lob.id, datum=date(2025, 10, 2)),
        ]
    )
    await db_session.commit()

    detail = await student_query.load_student_detail(
        db_session, schueler.id, von=date(2025, 9, 15), bis=date(2026, 7, 29), ist_historie=True
    )

    assert [(k.datum, k.zaehlt) for k in detail["klassenbuch"]] == [(date(2025, 10, 2), False), (date(2025, 10, 1), True)]
    assert detail["klassenbuch_anzahl"] == 1
