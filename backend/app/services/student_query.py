from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import asc, desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ausnahme import Ausnahme
from app.models.benachrichtigung import Benachrichtigung
from app.models.bereich import Bereich, bereich_klasse
from app.models.classreg_category import ClassregCategory
from app.models.excuse_status import ExcuseStatus
from app.models.fehlzeit import Fehlzeit
from app.models.klasse import Klasse
from app.models.klassendienst_typ import KlassendienstTyp
from app.models.klassenbuch_eintrag import KlassenbuchEintrag
from app.models.massnahme import Massnahme
from app.models.massnahmen_typ import MassnahmenTyp
from app.models.nutzer import Nutzer
from app.models.schueler import Schueler
from app.models.schueler_klasse_historie import SchuelerKlasseHistorie
from app.models.schueler_klassendienst import SchuelerKlassendienst
from app.models.schueler_zaehlerstand import SchuelerZaehlerstand
from app.models.schwellwert_regel import SchwellwertRegel
from app.models.stundenraster_periode import StundenrasterPeriode
from app.services.fehlzeit_berechnung import dauer_anzeige, fehlstunden_minuten_expr, minuten_zu_fehlstunden
from app.services.klassenbuch_kategorie_service import klassenbuch_zaehlt_bedingung

ZAEHLERSTAND_TYPEN = ("fehlzeiten", "klassenbuch")

# Trend-Anzeige (Plan 2026-10-07): kleinere Differenzen zwischen aktuellem Fenster und Vorfenster
# zaehlen als "gleich". Bewusst fest, nicht konfigurierbar.
TREND_MIN_DIFF_FEHLTAGE = 2
TREND_MIN_DIFF_FEHLSTUNDEN = 4

SORTIERBARE_FELDER = ("nachname", "klasse", "fehltage", "fehlstunden", "klassenbuch_anzahl")


async def list_students(
    db: AsyncSession,
    scope: set[int] | None,
    klasse_id: int | None = None,
    bereich_id: int | None = None,
    typ: str | None = None,
    min_stufe: int | None = None,
    nur_auffaellige: bool = False,
    nur_aktive: bool = True,
    von: date | None = None,
    bis: date | None = None,
    sort_by: str | None = None,
    sort_dir: str = "asc",
    limit: int = 50,
    offset: int = 0,
    historie_schuljahr_id: int | None = None,
) -> tuple[list[Schueler], int]:
    """Liefert die fuer den Scope sichtbaren Schueler (gefiltert, sortiert, paginiert) sowie
    die Gesamtzahl (nach Filtern, vor Pagination). von/bis grenzen den Zeitraum fuer die
    Fehltage/Fehlstunden/Einträge-Sortierung ein (None/None = unbegrenzt).

    historie_schuljahr_id (Default None) schaltet den Historie-Modus ein (siehe
    docs/superpowers/specs/2026-09-21-schuljahr-historie-rueckwirkend-design.md): die
    Roster-Basis wird dann ein INNER JOIN auf schueler_klasse_historie fuer dieses Schuljahr
    statt einer unscoped schueler-Abfrage mit nur_aktive=False -- nur Schueler MIT Snapshot fuer
    dieses Jahr erscheinen (ein Schuljahr ganz ohne Zeilen liefert dadurch automatisch eine leere
    Liste, kein Sonderfall noetig). scope/klasse_id/bereich_id filtern in diesem Modus konsequent
    gegen schueler_klasse_historie.klasse_id statt schueler.klasse_id. Der Aufrufer (students.py)
    neutralisiert weiterhin typ/min_stufe/nur_auffaellige/nur_aktive auf None/False, wenn
    historie_schuljahr_id gesetzt ist (Zaehlerstand/Benachrichtigungs-Filter sind im Historie-
    Modus nicht aussagekraeftig, siehe Plan 16)."""
    if scope is not None and not scope:
        return [], 0
    if sort_by is not None and sort_by not in SORTIERBARE_FELDER:
        raise ValueError(f"Unbekanntes sort_by: {sort_by}")

    klasse_id_col = SchuelerKlasseHistorie.klasse_id if historie_schuljahr_id is not None else Schueler.klasse_id

    conditions = []
    if nur_aktive and historie_schuljahr_id is None:
        # Im Historie-Modus ersetzt die INNER-JOIN-Mitgliedschaft in schueler_klasse_historie
        # die aktiv-Filterung komplett (Design-Dok Abschnitt 1) -- ein Schueler, der historisch
        # eingeschrieben war, erscheint unabhaengig vom LIVE-aktiv-Status.
        conditions.append(Schueler.aktiv.is_(True))
    if scope is not None:
        conditions.append(klasse_id_col.in_(scope))
    if klasse_id is not None:
        conditions.append(klasse_id_col == klasse_id)
    if bereich_id is not None:
        if historie_schuljahr_id is None:
            bereich_klassen = select(bereich_klasse.c.klasse_id).where(bereich_klasse.c.bereich_id == bereich_id)
        else:
            # bereich_klasse ist nicht jahresgebunden -- sync_bereiche baut sie bei jedem Lauf
            # komplett fuer das jeweils aktuelle Schuljahr neu auf (webuntis_bereich_sync.py),
            # enthaelt also nie historische Klassen-IDs. Im Historie-Modus muss die
            # Bereich-Zuordnung deshalb wie in dashboard_query._bereich_klassen (Plan 18) ueber
            # klasse.abteilung_id == bereich.abteilung_id laufen. Ein Bereich ohne abteilung_id
            # (oder eine unbekannte bereich_id) liefert bewusst eine leere Teilmenge statt eines
            # IS-NULL-Vergleichs, der faelschlich alle Klassen OHNE abteilung_id treffen wuerde.
            bereich = (await db.execute(select(Bereich).where(Bereich.id == bereich_id))).scalar_one_or_none()
            if bereich is not None and bereich.abteilung_id is not None:
                bereich_klassen = select(Klasse.id).where(
                    Klasse.schuljahr_id == historie_schuljahr_id, Klasse.abteilung_id == bereich.abteilung_id
                )
            else:
                bereich_klassen = select(Klasse.id).where(Klasse.id.is_(None))
        conditions.append(klasse_id_col.in_(bereich_klassen))

    if min_stufe is not None or nur_auffaellige:
        typen = [typ] if typ is not None else list(ZAEHLERSTAND_TYPEN)
        zaehlerstand_conditions = [SchuelerZaehlerstand.typ.in_(typen)]
        if min_stufe is not None:
            zaehlerstand_conditions.append(SchuelerZaehlerstand.erreichte_stufe_nr >= min_stufe)
        else:
            zaehlerstand_conditions.append(SchuelerZaehlerstand.erreichte_stufe_nr.is_not(None))
        matching_ids = select(SchuelerZaehlerstand.schueler_id).where(*zaehlerstand_conditions)
        conditions.append(Schueler.id.in_(matching_ids))

    def _mit_historie_join(stmt):
        if historie_schuljahr_id is None:
            return stmt
        return stmt.join(
            SchuelerKlasseHistorie,
            (SchuelerKlasseHistorie.schueler_id == Schueler.id)
            & (SchuelerKlasseHistorie.schuljahr_id == historie_schuljahr_id),
        )

    count_query = _mit_historie_join(select(func.count()).select_from(Schueler))
    query = _mit_historie_join(select(Schueler))
    for condition in conditions:
        count_query = count_query.where(condition)
        query = query.where(condition)

    total = (await db.execute(count_query)).scalar_one()

    richtung = desc if sort_dir == "desc" else asc
    if sort_by is None or sort_by == "nachname":
        query = query.order_by(Schueler.nachname, Schueler.vorname, Schueler.id)
    elif sort_by == "klasse":
        query = query.outerjoin(Klasse, Klasse.id == klasse_id_col).order_by(
            richtung(Klasse.name), Schueler.nachname, Schueler.id
        )
    elif sort_by == "klassenbuch_anzahl":
        subq = (
            select(KlassenbuchEintrag.schueler_id, func.count().label("anzahl"))
            # Nur zaehlende Kategorien, konsistent mit load_schueler_rohzahlen.
            .where(*_klassenbuch_datum_filter(von, bis), klassenbuch_zaehlt_bedingung())
            .group_by(KlassenbuchEintrag.schueler_id)
            .subquery()
        )
        query = query.outerjoin(subq, subq.c.schueler_id == Schueler.id).order_by(
            richtung(func.coalesce(subq.c.anzahl, 0)), Schueler.nachname, Schueler.id
        )
    elif sort_by == "fehltage":
        subq = (
            select(Fehlzeit.schueler_id, func.count().label("anzahl"))
            .where(Fehlzeit.typ == "tag", Fehlzeit.invalid.is_(False), *_fehlzeit_datum_filter(von, bis))
            .group_by(Fehlzeit.schueler_id)
            .subquery()
        )
        query = query.outerjoin(subq, subq.c.schueler_id == Schueler.id).order_by(
            richtung(func.coalesce(subq.c.anzahl, 0)), Schueler.nachname, Schueler.id
        )
    else:  # sort_by == "fehlstunden"
        subq = (
            select(Fehlzeit.schueler_id, func.sum(fehlstunden_minuten_expr()).label("minuten"))
            .where(Fehlzeit.typ == "stunde", Fehlzeit.invalid.is_(False), *_fehlzeit_datum_filter(von, bis))
            .group_by(Fehlzeit.schueler_id)
            .subquery()
        )
        query = query.outerjoin(subq, subq.c.schueler_id == Schueler.id).order_by(
            richtung(func.coalesce(subq.c.minuten, 0)), Schueler.nachname, Schueler.id
        )

    result = await db.execute(query.offset(offset).limit(limit))
    return list(result.scalars().all()), total


async def load_klasse_map(db: AsyncSession, klasse_ids: list[int]) -> dict[int, Klasse]:
    if not klasse_ids:
        return {}
    result = await db.execute(select(Klasse).where(Klasse.id.in_(klasse_ids)))
    return {klasse.id: klasse for klasse in result.scalars().all()}


async def load_historische_klasse_map(
    db: AsyncSession, schueler_ids: list[int], schuljahr_id: int
) -> dict[int, Klasse | None]:
    """Klassenzugehoerigkeit je Schueler fuer ein vergangenes Schuljahr, aus
    schueler_klasse_historie statt der live schueler.klasse_id/aktuellen klasse-Tabelle
    (Historie-Modus, siehe docs/superpowers/specs/2026-09-18-schuljahr-historisierung-design.md).
    Fehlt eine Historie-Zeile (Schuljahre vor Einfuehrung dieses Features) oder ist ihr klasse_id
    NULL, liefert das Ergebnis fuer diesen Schueler None (Frontend zeigt 'unbekannt') statt eines
    Fallbacks auf die aktuelle Klasse (bewusste Nutzer-Entscheidung, Design-Dok 'Nicht-Ziele')."""
    result: dict[int, Klasse | None] = {sid: None for sid in schueler_ids}
    if not schueler_ids:
        return result

    rows = (
        await db.execute(
            select(SchuelerKlasseHistorie.schueler_id, Klasse)
            .outerjoin(Klasse, Klasse.id == SchuelerKlasseHistorie.klasse_id)
            .where(
                SchuelerKlasseHistorie.schueler_id.in_(schueler_ids),
                SchuelerKlasseHistorie.schuljahr_id == schuljahr_id,
            )
        )
    ).all()
    for schueler_id, klasse in rows:
        result[schueler_id] = klasse
    return result


async def student_hat_historie_eintrag(db: AsyncSession, schueler_id: int, schuljahr_id: int) -> bool:
    """True, wenn fuer diesen Schueler ein schueler_klasse_historie-Snapshot fuer schuljahr_id
    existiert -- AUCH wenn dessen klasse_id NULL ist (das heisst "eingeschrieben, Klasse zum
    Importzeitpunkt unbekannt", nicht "nicht eingeschrieben"). False heisst "im gewaehlten
    Schuljahr nicht eingeschrieben" -- GET /students/{id} liefert dann 404 statt eines
    Klassen-Fallbacks, siehe
    docs/superpowers/specs/2026-09-21-schuljahr-historie-rueckwirkend-design.md. Bewusst separat
    von load_historische_klasse_map, die "keine Zeile" und "Zeile mit klasse_id=NULL" fuer die
    Klassen-ANZEIGE absichtlich gleichbehandelt (beides "unbekannt")."""
    result = await db.execute(
        select(SchuelerKlasseHistorie.id).where(
            SchuelerKlasseHistorie.schueler_id == schueler_id,
            SchuelerKlasseHistorie.schuljahr_id == schuljahr_id,
        )
    )
    return result.scalar_one_or_none() is not None


async def load_regel_typ_map(db: AsyncSession, regel_ids: list[int]) -> dict[int, str]:
    """Pro regel_id der zugehoerige typ ('fehlzeiten'/'klassenbuch'), fuer die Anzeige
    im 'Benachrichtigt'-Badge (SPECS.md Abschnitt 7)."""
    if not regel_ids:
        return {}
    result = await db.execute(
        select(SchwellwertRegel.id, SchwellwertRegel.typ).where(SchwellwertRegel.id.in_(regel_ids))
    )
    return dict(result.all())


async def load_excuse_status_map(db: AsyncSession, excuse_status_ids: list[int]) -> dict[int, ExcuseStatus]:
    """Pro excuse_status_id die zugehoerige Stammdaten-Zeile, fuer die Klartext-Anzeige
    im PDF-Export (Fehlzeit.excuse_status_id ist sonst nirgends aufgeloest)."""
    if not excuse_status_ids:
        return {}
    result = await db.execute(select(ExcuseStatus).where(ExcuseStatus.id.in_(excuse_status_ids)))
    return {status.id: status for status in result.scalars().all()}


async def load_classreg_category_map(db: AsyncSession, kategorie_ids: list[int]) -> dict[int, ClassregCategory]:
    """Pro kategorie_id die zugehoerige Stammdaten-Zeile, fuer die Klartext-Anzeige
    im PDF-Export (KlassenbuchEintrag.kategorie_id ist sonst nirgends aufgeloest)."""
    if not kategorie_ids:
        return {}
    result = await db.execute(select(ClassregCategory).where(ClassregCategory.id.in_(kategorie_ids)))
    return {kategorie.id: kategorie for kategorie in result.scalars().all()}


async def load_stundenraster_by_wochentag(db: AsyncSession) -> dict[int, list[StundenrasterPeriode]]:
    """Alle Stundenraster-Perioden, gruppiert nach ISO-Wochentag (1=Montag...7=Sonntag) -
    fuer fehlzeit_berechnung.dauer_anzeige, siehe load_student_detail."""
    result = await db.execute(select(StundenrasterPeriode))
    perioden_by_wochentag: dict[int, list[StundenrasterPeriode]] = {}
    for periode in result.scalars().all():
        perioden_by_wochentag.setdefault(periode.wochentag, []).append(periode)
    return perioden_by_wochentag


async def load_all_excuse_statuses(db: AsyncSession) -> list[ExcuseStatus]:
    """Alle Entschuldigungsstatus-Stammdaten (auch inaktive, da historische
    Fehlzeiten auf einen inzwischen deaktivierten Status verweisen koennen)."""
    result = await db.execute(select(ExcuseStatus).order_by(ExcuseStatus.name))
    return list(result.scalars().all())


async def load_all_classreg_categories(db: AsyncSession) -> list[ClassregCategory]:
    """Alle Klassenbuch-Kategorie-Stammdaten."""
    result = await db.execute(select(ClassregCategory).order_by(ClassregCategory.name))
    return list(result.scalars().all())


async def load_zaehlerstand_map(db: AsyncSession, schueler_ids: list[int]) -> dict[int, dict[str, dict[str, Any]]]:
    """Pro schueler_id ein dict {typ: {aktueller_stand, erreichte_stufe_nr}}, mit
    {aktueller_stand: 0, erreichte_stufe_nr: None} synthetisiert fuer fehlende Typen."""
    result: dict[int, dict[str, dict[str, Any]]] = {
        schueler_id: {typ: {"aktueller_stand": 0, "erreichte_stufe_nr": None} for typ in ZAEHLERSTAND_TYPEN}
        for schueler_id in schueler_ids
    }
    if not schueler_ids:
        return result

    rows = (
        await db.execute(select(SchuelerZaehlerstand).where(SchuelerZaehlerstand.schueler_id.in_(schueler_ids)))
    ).scalars().all()
    for row in rows:
        result[row.schueler_id][row.typ] = {
            "aktueller_stand": row.aktueller_stand,
            "erreichte_stufe_nr": row.erreichte_stufe_nr,
        }
    return result


async def load_letzte_benachrichtigung_map(db: AsyncSession, schueler_ids: list[int]) -> dict[int, Benachrichtigung]:
    """Pro schueler_id die zeitlich juengste Benachrichtigung (falls vorhanden)."""
    if not schueler_ids:
        return {}
    result = await db.execute(
        select(Benachrichtigung)
        .where(Benachrichtigung.schueler_id.in_(schueler_ids))
        .order_by(Benachrichtigung.schueler_id, Benachrichtigung.gesendet_am.desc())
    )
    letzte: dict[int, Benachrichtigung] = {}
    for row in result.scalars().all():
        letzte.setdefault(row.schueler_id, row)
    return letzte


async def load_ohne_massnahme_map(
    db: AsyncSession, schueler_ids: list[int], letzte_benachrichtigung: dict[int, Benachrichtigung]
) -> dict[int, bool]:
    """True, wenn eine letzte Benachrichtigung existiert und seitdem keine Massnahme erfasst wurde."""
    if not schueler_ids:
        return {}
    result = await db.execute(
        select(Massnahme.schueler_id, func.max(Massnahme.datum))
        .where(Massnahme.schueler_id.in_(schueler_ids))
        .group_by(Massnahme.schueler_id)
    )
    letzte_massnahme_datum: dict[int, date] = dict(result.all())

    ohne_massnahme: dict[int, bool] = {}
    for schueler_id in schueler_ids:
        benachrichtigung = letzte_benachrichtigung.get(schueler_id)
        if benachrichtigung is None:
            ohne_massnahme[schueler_id] = False
            continue
        massnahme_datum = letzte_massnahme_datum.get(schueler_id)
        ohne_massnahme[schueler_id] = (
            massnahme_datum is None or massnahme_datum < benachrichtigung.gesendet_am.date()
        )
    return ohne_massnahme


async def load_overview_extras(db: AsyncSession, schueler_ids: list[int]) -> dict[int, dict[str, Any]]:
    """Buendelt die Batch-Queries oben zu einem dict pro schueler_id fuer die Uebersicht."""
    zaehlerstand_map = await load_zaehlerstand_map(db, schueler_ids)
    letzte_benachrichtigung_map = await load_letzte_benachrichtigung_map(db, schueler_ids)
    ohne_massnahme_map = await load_ohne_massnahme_map(db, schueler_ids, letzte_benachrichtigung_map)
    return {
        schueler_id: {
            "zaehlerstand": zaehlerstand_map[schueler_id],
            "letzte_benachrichtigung": letzte_benachrichtigung_map.get(schueler_id),
            "ohne_massnahme_seit_benachrichtigung": ohne_massnahme_map.get(schueler_id, False),
        }
        for schueler_id in schueler_ids
    }


def _fehlzeit_datum_filter(von: date | None, bis: date | None) -> list[Any]:
    filters: list[Any] = []
    if von is not None:
        filters.append(Fehlzeit.datum >= von)
    if bis is not None:
        filters.append(Fehlzeit.datum <= bis)
    return filters


def _klassenbuch_datum_filter(von: date | None, bis: date | None) -> list[Any]:
    filters: list[Any] = []
    if von is not None:
        filters.append(KlassenbuchEintrag.datum >= von)
    if bis is not None:
        filters.append(KlassenbuchEintrag.datum <= bis)
    return filters


def _leerer_fehltage_split() -> dict[str, int]:
    return {"gesamt": 0, "entschuldigt": 0, "unentschuldigt": 0}


def _leerer_fehlstunden_split() -> dict[str, Decimal]:
    return {"gesamt": Decimal("0.00"), "entschuldigt": Decimal("0.00"), "unentschuldigt": Decimal("0.00")}


async def load_schueler_rohzahlen(
    db: AsyncSession, schueler_ids: list[int], von: date | None, bis: date | None
) -> dict[int, dict[str, Any]]:
    """Fehltage/Fehlstunden (je als {gesamt, entschuldigt, unentschuldigt}) plus
    klassenbuch_anzahl fuer den angegebenen Zeitraum. von=None/bis=None heisst
    unbegrenzt (all-time) - genutzt sowohl im Historie-Modus (vergangenes Schuljahr)
    als auch im Normalmodus (aktuelles Schuljahr, oder all-time falls noch keines
    konfiguriert ist). Entschuldigt/unentschuldigt-Split: Zeilen ohne excuse_status_id
    zaehlen als unentschuldigt (sicherer Default, konsistent mit der Eskalations-Engine,
    siehe eskalations_pruefung.py). Rundung: Fehlstunden werden erst am Ende aus den
    aufsummierten Roh-Minuten gerundet (einmal fuer gesamt, einmal je fuer entschuldigt/
    unentschuldigt) - nicht aus der Summe zweier bereits gerundeter Werte. Dadurch stimmt
    "gesamt" mit dem ueberein, was eskalations_pruefung.py/dashboard_query.py fuer denselben
    Zeitraum berechnen (einmalige Rundung der Gesamt-Minuten); "entschuldigt + unentschuldigt"
    kann davon aufgrund unabhaengiger Rundung der beiden Teilwerte um 0.01 abweichen."""
    ergebnis: dict[int, dict[str, Any]] = {
        sid: {
            "fehltage": _leerer_fehltage_split(),
            "fehlstunden": _leerer_fehlstunden_split(),
            "klassenbuch_anzahl": 0,
        }
        for sid in schueler_ids
    }
    if not schueler_ids:
        return ergebnis

    fehlstunden_minuten: dict[int, dict[str, int]] = {
        sid: {"gesamt": 0, "entschuldigt": 0, "unentschuldigt": 0} for sid in schueler_ids
    }

    entschuldigt_expr = func.coalesce(ExcuseStatus.zaehlt_als_entschuldigt, False).label("entschuldigt")
    fehlzeit_result = await db.execute(
        select(
            Fehlzeit.schueler_id,
            Fehlzeit.typ,
            entschuldigt_expr,
            func.count().label("anzahl"),
            func.sum(fehlstunden_minuten_expr()).label("minuten"),
        )
        .outerjoin(ExcuseStatus, Fehlzeit.excuse_status_id == ExcuseStatus.id)
        .where(
            Fehlzeit.schueler_id.in_(schueler_ids),
            Fehlzeit.invalid.is_(False),
            *_fehlzeit_datum_filter(von, bis),
        )
        .group_by(Fehlzeit.schueler_id, Fehlzeit.typ, entschuldigt_expr)
    )
    for schueler_id, typ, entschuldigt, anzahl, minuten in fehlzeit_result.all():
        split_key = "entschuldigt" if entschuldigt else "unentschuldigt"
        if typ == "tag":
            ergebnis[schueler_id]["fehltage"]["gesamt"] += anzahl
            ergebnis[schueler_id]["fehltage"][split_key] += anzahl
        elif typ == "stunde":
            fehlstunden_minuten[schueler_id]["gesamt"] += minuten
            fehlstunden_minuten[schueler_id][split_key] += minuten

    for schueler_id, minuten_split in fehlstunden_minuten.items():
        ergebnis[schueler_id]["fehlstunden"] = {
            "gesamt": minuten_zu_fehlstunden(minuten_split["gesamt"]),
            "entschuldigt": minuten_zu_fehlstunden(minuten_split["entschuldigt"]),
            "unentschuldigt": minuten_zu_fehlstunden(minuten_split["unentschuldigt"]),
        }

    klassenbuch_result = await db.execute(
        select(KlassenbuchEintrag.schueler_id, func.count())
        .where(
            KlassenbuchEintrag.schueler_id.in_(schueler_ids),
            *_klassenbuch_datum_filter(von, bis),
            # Nur zaehlende Kategorien (ClassregCategory.zaehlt).
            klassenbuch_zaehlt_bedingung(),
        )
        .group_by(KlassenbuchEintrag.schueler_id)
    )
    for schueler_id, anzahl in klassenbuch_result.all():
        ergebnis[schueler_id]["klassenbuch_anzahl"] = anzahl

    return ergebnis


def _trend_richtung(aktuell: int | Decimal, vorher: int | Decimal, min_diff: int, fair: bool) -> str | None:
    if not fair:
        return None
    differenz = aktuell - vorher
    if differenz >= min_diff:
        return "steigend"
    if differenz <= -min_diff:
        return "fallend"
    return "gleich"


async def load_trend_map(
    db: AsyncSession,
    schueler_ids: list[int],
    heute: date,
    tage: int,
    schuljahr_start: date | None,
) -> dict[int, dict[str, Any]]:
    """Trend je Schueler: aktuelles Fenster [heute-tage+1, heute] gegen Vorfenster
    [heute-2*tage+1, heute-tage]. Gezaehlt wie in load_schueler_rohzahlen (invalid=false;
    Fehltage = typ 'tag', Fehlstunden = Summe der Minuten ueber typ 'stunde', gerundet via
    minuten_zu_fehlstunden), alle Fehlzeiten unabhaengig vom Entschuldigungsstatus. Keine
    Ferien-/Feiertags-Normierung. Liegt das Vorfenster (teilweise) vor schuljahr_start, ist
    kein fairer Vergleich moeglich: richtung=None (Zahlen werden trotzdem geliefert).
    Ergebnis: {schueler_id: {"fehltage": {aktuell, vorher, richtung}, "fehlstunden": {...}}}.
    heute wird als Parameter durchgereicht (keine Zeitabhaengigkeit in der Logik)."""
    if not schueler_ids:
        return {}

    aktuell_start = heute - timedelta(days=tage - 1)
    vorher_start = heute - timedelta(days=2 * tage - 1)
    vorher_ende = heute - timedelta(days=tage)
    fair = schuljahr_start is None or vorher_start >= schuljahr_start

    im_aktuell = (Fehlzeit.datum >= aktuell_start) & (Fehlzeit.datum <= heute)
    im_vorher = (Fehlzeit.datum >= vorher_start) & (Fehlzeit.datum <= vorher_ende)
    minuten = fehlstunden_minuten_expr()

    rows = await db.execute(
        select(
            Fehlzeit.schueler_id,
            func.count().filter(Fehlzeit.typ == "tag", im_aktuell),
            func.count().filter(Fehlzeit.typ == "tag", im_vorher),
            func.coalesce(func.sum(minuten).filter(Fehlzeit.typ == "stunde", im_aktuell), 0),
            func.coalesce(func.sum(minuten).filter(Fehlzeit.typ == "stunde", im_vorher), 0),
        )
        .where(
            Fehlzeit.schueler_id.in_(schueler_ids),
            Fehlzeit.invalid.is_(False),
            Fehlzeit.datum >= vorher_start,
            Fehlzeit.datum <= heute,
        )
        .group_by(Fehlzeit.schueler_id)
    )
    roh = {row[0]: row[1:] for row in rows.all()}

    ergebnis: dict[int, dict[str, Any]] = {}
    for sid in schueler_ids:
        tage_aktuell, tage_vorher, min_aktuell, min_vorher = roh.get(sid, (0, 0, 0, 0))
        std_aktuell = minuten_zu_fehlstunden(min_aktuell)
        std_vorher = minuten_zu_fehlstunden(min_vorher)
        ergebnis[sid] = {
            "fehltage": {
                "aktuell": tage_aktuell,
                "vorher": tage_vorher,
                "richtung": _trend_richtung(tage_aktuell, tage_vorher, TREND_MIN_DIFF_FEHLTAGE, fair),
            },
            "fehlstunden": {
                "aktuell": std_aktuell,
                "vorher": std_vorher,
                "richtung": _trend_richtung(std_aktuell, std_vorher, TREND_MIN_DIFF_FEHLSTUNDEN, fair),
            },
        }
    return ergebnis


async def load_student_detail(
    db: AsyncSession,
    schueler_id: int,
    von: date | None = None,
    bis: date | None = None,
    ist_historie: bool = False,
) -> dict[str, Any]:
    """Laedt alle Unterlisten fuer die Detailansicht eines Schuelers.

    von/bis grenzen fehlzeiten/klassenbuch/ausnahmen/benachrichtigungen auf einen Zeitraum ein
    (z.B. das aktuelle oder ein vergangenes Schuljahr) -- ohne beide (Default) bleiben sie
    unveraendert, alle Zeilen. massnahmen bleibt davon unabhaengig immer ungefiltert (SPECS.md:
    Massnahmen sollen unabhaengig vom betrachteten Schuljahr sichtbar bleiben).

    ist_historie steuert getrennt davon, ob zaehlerstand befuellt wird: er bezieht sich nur auf
    das aktuelle Schuljahr (siehe eskalations_pruefung.pruefe_schwellwerte) und ist daher fuer
    ein vergangenes Schuljahr nicht aussagekraeftig -- dann leeres dict. Bewusst kein Ableiten
    aus "von/bis gesetzt?": seit dem Fix fuer den Live-Fund 2026-09-18 (Detail-Ansicht zeigte im
    Normalmodus schuljahresuebergreifend alle Fehlzeiten statt nur die des aktuellen Schuljahres,
    siehe get_student_detail) sind von/bis auch im Normalmodus gesetzt (Grenzen des aktuellen
    Schuljahres), zaehlerstand soll dort aber weiterhin befuellt werden.
    """
    fehlzeiten_query = select(Fehlzeit).where(Fehlzeit.schueler_id == schueler_id)
    # Anzeige: bewusst ALLE Eintraege, auch nicht zaehlender Kategorien (mit zaehlt-Kennzeichnung).
    klassenbuch_query = (
        select(KlassenbuchEintrag, ClassregCategory.zaehlt)
        .join(ClassregCategory, ClassregCategory.id == KlassenbuchEintrag.kategorie_id)
        .where(KlassenbuchEintrag.schueler_id == schueler_id)
    )
    # Liefert alle Ausnahmen (aktiv und aufgehoben) fuer die Detailansicht - das Design (siehe
    # docs/superpowers/specs/2026-07-28-schuelerliste-detail-design.md Abschnitt 5, Punkt 5) will
    # eine "Liste aller Eintraege" inkl. aktiv-Status, nicht nur die aktiven.
    ausnahmen_query = select(Ausnahme).where(Ausnahme.schueler_id == schueler_id)
    benachrichtigungen_query = select(Benachrichtigung).where(Benachrichtigung.schueler_id == schueler_id)

    if von is not None and bis is not None:
        fehlzeiten_query = fehlzeiten_query.where(Fehlzeit.datum.between(von, bis))
        klassenbuch_query = klassenbuch_query.where(KlassenbuchEintrag.datum.between(von, bis))
        # Ausnahme hat keine gueltig_von-Spalte (nur gueltig_bis, nullable, plus created_at aus
        # TimestampMixin) - created_at's Datum dient als praktischer Start der Gueltigkeit.
        ausnahmen_query = ausnahmen_query.where(
            func.date(Ausnahme.created_at) <= bis, or_(Ausnahme.gueltig_bis.is_(None), Ausnahme.gueltig_bis >= von)
        )
        benachrichtigungen_query = benachrichtigungen_query.where(
            func.date(Benachrichtigung.gesendet_am).between(von, bis)
        )

    fehlzeiten = (await db.execute(fehlzeiten_query.order_by(Fehlzeit.datum.desc()))).scalars().all()
    perioden_by_wochentag = await load_stundenraster_by_wochentag(db)
    for f in fehlzeiten:
        f.dauer_anzeige = dauer_anzeige(f, perioden_by_wochentag)
    klassenbuch = []
    for eintrag, zaehlt in (await db.execute(klassenbuch_query.order_by(KlassenbuchEintrag.datum.desc()))).all():
        # Transientes Attribut (wie Fehlzeit.dauer_anzeige) fuer KlassenbuchEintragOut.zaehlt.
        eintrag.zaehlt = zaehlt
        klassenbuch.append(eintrag)
    ausnahmen = (await db.execute(ausnahmen_query)).scalars().all()
    benachrichtigungen = (
        (await db.execute(benachrichtigungen_query.order_by(Benachrichtigung.gesendet_am.desc()))).scalars().all()
    )

    massnahmen_rows = (
        await db.execute(
            select(Massnahme, MassnahmenTyp.name, Nutzer.name)
            .join(MassnahmenTyp, MassnahmenTyp.id == Massnahme.massnahmen_typ_id)
            .join(Nutzer, Nutzer.id == Massnahme.erfasst_von_nutzer_id)
            .where(Massnahme.schueler_id == schueler_id)
            .order_by(Massnahme.datum.desc())
        )
    ).all()

    zaehlerstand: dict[str, Any] = {}
    if not ist_historie:
        zaehlerstand = (await load_zaehlerstand_map(db, [schueler_id]))[schueler_id]

    rohzahlen = (await load_schueler_rohzahlen(db, [schueler_id], von, bis))[schueler_id]

    return {
        "fehlzeiten": list(fehlzeiten),
        "klassenbuch": list(klassenbuch),
        "massnahmen": list(massnahmen_rows),
        "ausnahmen": list(ausnahmen),
        "benachrichtigungen": list(benachrichtigungen),
        "zaehlerstand": zaehlerstand,
        "fehltage": rohzahlen["fehltage"],
        "fehlstunden": rohzahlen["fehlstunden"],
        "klassenbuch_anzahl": rohzahlen["klassenbuch_anzahl"],
    }


async def load_klassendienste_map(
    db: AsyncSession, schueler_ids: list[int], heute: date, nur_heute_aktiv: bool
) -> dict[int, list[dict[str, Any]]]:
    """Klassendienste (aus WebUntis importiert, schreibgeschuetzt) fuer alle uebergebenen Schueler in
    EINER Abfrage (kein N+1). Nur aktive Typen. `nur_heute_aktiv=True` (Uebersicht): nur Zeitraeume,
    die heute gelten; False (Detail): auch zukuenftige und beendete. Sortiert nach von, Kuerzel."""
    ergebnis: dict[int, list[dict[str, Any]]] = {schueler_id: [] for schueler_id in schueler_ids}
    if not schueler_ids:
        return ergebnis
    stmt = (
        select(SchuelerKlassendienst, KlassendienstTyp)
        .join(KlassendienstTyp, KlassendienstTyp.id == SchuelerKlassendienst.klassendienst_typ_id)
        .where(SchuelerKlassendienst.schueler_id.in_(schueler_ids), KlassendienstTyp.aktiv.is_(True))
        .order_by(SchuelerKlassendienst.von, KlassendienstTyp.kuerzel, KlassendienstTyp.id)
    )
    if nur_heute_aktiv:
        stmt = stmt.where(SchuelerKlassendienst.von <= heute, SchuelerKlassendienst.bis >= heute)
    for zeile, typ in (await db.execute(stmt)).all():
        ergebnis[zeile.schueler_id].append(
            {
                "typ_id": typ.id,
                "kuerzel": typ.kuerzel,
                "bezeichnung": typ.bezeichnung,
                "beschreibung": typ.beschreibung,
                "von": zeile.von,
                "bis": zeile.bis,
                "aktiv_heute": zeile.von <= heute <= zeile.bis,
            }
        )
    return ergebnis
