# Klassenbuch-Kategorien: festlegen, welche zählen (inkl. „ohne Kategorie")

**Ziel:** Die Schulleitung legt pro Klassenbuch-Kategorie fest, ob deren Einträge **zählen** (Klassenbuch-Zähler in Schülerliste, Übersicht, Trend, Schwellwert-/Eskalationsprüfung). Einträge **ohne Kategorie** werden nicht mehr verworfen, sondern einer von AbsenzDash angelegten Sammelkategorie „(ohne Kategorie)" zugeordnet. Nicht zählende Einträge bleiben in der Schüleransicht sichtbar.

## Anlass (Live-Befund 2026-12-02)

- `sync_klassenbuch` (`backend/app/services/webuntis_klassenbuch_sync.py`) verwirft jeden Eintrag, dessen `categoryId` keiner `classreg_category.webuntis_id` zugeordnet werden kann – auch Einträge, bei denen das Feld `categoryId` **ganz fehlt**.
- Live-Messung aktuelles Schuljahr (2026-09-14 bis 2026-12-02): `getClassregEvents` liefert 166 Einträge, davon **110 ohne `categoryId`** (alle mit Freitext, `reason` leer), 56 mit bekannter Kategorie, 0 mit unbekannter Kategorie. Zwei Drittel des Klassenbuchs fehlen also in AbsenzDash.
- Stichprobe: Ein Teil der kategorielosen Einträge sind Ankunftszeiten bzw. „pünktlich"-Vermerke. Die Schule geht das organisatorisch an (u. a. Kategorie „Lob" in WebUntis). Die Einträge sollen trotzdem sichtbar sein und – solange die Benachrichtigungs-Mails noch nicht aktiv sind (Beta) – **zunächst mitzählen**, als Signal an die Lehrkräfte, Kategorien zu pflegen.

## Ausgangslage (Code)

- `classreg_category` (`backend/app/models/classreg_category.py`): `id`, `webuntis_id` (nullable, unique), `name` (unique), `long_name`, `group_name`. Gepflegt von `sync_kategorien` (`webuntis_kategorie_sync.py`, Upsert über `webuntis_id`, löscht nie).
- `klassenbuch_eintrag.kategorie_id` ist NOT NULL (FK auf `classreg_category`).
- Klassenbuch-Zählstellen (alle zählen heute jeden Eintrag):
  1. `eskalations_pruefung.py` (~Z. 119): Zählerstand Klassenbuch für Schwellwert-Regeln,
  2. `student_query.py` (~Z. 144): Sortierung nach `klassenbuch_anzahl`,
  3. `student_query.py` (~Z. 449): Rohzahlen `klassenbuch_anzahl` der Schülerliste,
  4. `dashboard_query.py` (~Z. 207): Ø Klassenbuch-Einträge in der Übersicht,
  5. ggf. Trend-Berechnung (`load_trend_map` in `student_query.py`) – prüfen, ob Klassenbuch dort einfließt.
- Anzeige: Schüler-Detail (`student_query.py` ~Z. 558, `frontend/src/pages/StudentDetail/`), PDF-Export (`export_service.py` ~Z. 69).
- **Vorbild:** Entschuldigungsstatus mit `zaehlt_als_entschuldigt` (Modell `excuse_status`, `excuse_status_service.py`, `GET/PUT /admin/excuse-statuses`, Admin-Seite `frontend/src/pages/Admin/ExcuseStatuses.tsx`).

## Entscheidungen (mit dem Auftraggeber abgestimmt, 2026-12-03)

1. **Global pro Kategorie**, nicht pro Schwellwert-Regel. Ein Feld `zaehlt` an `classreg_category`; alle Zählstellen beachten es einheitlich.
2. **Sammelkategorie „(ohne Kategorie)"** mit `webuntis_id = NULL`, von AbsenzDash angelegt (Migration), vom Kategorien-Sync nie verändert oder gelöscht. Der Klassenbuch-Sync ordnet ihr jeden Eintrag **ohne** `categoryId` zu. Einträge mit `categoryId`, die unbekannt ist, werden weiterhin übersprungen (Warnung), da das auf einen fehlenden Kategorien-Sync hindeutet.
3. **Startwerte:** Alle Kategorien `zaehlt = true` (heutiges Verhalten bleibt), **auch „(ohne Kategorie)"** (Beta, Benachrichtigungs-Mails noch nicht aktiv). Die Schulleitung kann einzelne Kategorien (z. B. „Lob") später abwählen.
4. Nicht zählende Einträge werden in Schüler-Detail und PDF-Export **weiter angezeigt**, mit dezenter Kennzeichnung „zählt nicht".
5. Neue WebUntis-Kategorien, die der Sync künftig anlegt, starten mit `zaehlt = true` (Server-Default).

## Datenmodell

Alembic-Migration:

- `classreg_category.zaehlt` (Boolean, NOT NULL, `server_default true`).
- `classreg_category.ist_systemkategorie` (Boolean, NOT NULL, `server_default false`) – markiert die Sammelkategorie, damit Sync und Admin-Oberfläche sie eindeutig erkennen (nicht über `webuntis_id IS NULL` oder den Namen raten).
- Datenmigration: genau eine Zeile `name = '(ohne Kategorie)'`, `long_name = 'Klassenbuch-Eintrag ohne Kategorie in WebUntis'`, `webuntis_id = NULL`, `ist_systemkategorie = true`, `zaehlt = true` anlegen (idempotent: nur, wenn noch keine Systemkategorie existiert). Downgrade: Zeile nur löschen, wenn keine `klassenbuch_eintrag`-Zeilen darauf verweisen, sonst Einträge vorher löschen (Downgrade-Verhalten im Plan-Review bestätigen; Einträge sind aus WebUntis wiederherstellbar).

## Phase 1 – Backend: Sync und Zählung

- `sync_klassenbuch`: Fehlt `categoryId` (Schlüssel nicht vorhanden oder `None`), wird die Systemkategorie verwendet. Bestehendes Verhalten für unbekannte `categoryId`s bleibt. Die Warnung je Eintrag wird durch **eine Zusammenfassung pro Aufruf** ersetzt („Klassenbuch-Sync: N Einträge ohne Kategorie übernommen, M mit unbekannter categoryId übersprungen"), damit Logs und das Nachlade-Skript nicht mit Einzelzeilen geflutet werden.
- `sync_kategorien`: darf die Systemkategorie nie anfassen (sie hat keine `webuntis_id`; explizit über `ist_systemkategorie` ausschließen und testen). Neue Kategorien bekommen `zaehlt` per Default.
- Einen gemeinsamen Filter-Baustein einführen (z. B. `zaehlende_klassenbuch_eintraege()` / Join-Bedingung auf `ClassregCategory.zaehlt.is_(True)`) und an **allen** oben genannten Zählstellen verwenden. Stellen per `grep -rn KlassenbuchEintrag backend/app` vollständig erfassen; jede Stelle entweder auf „nur zählende" umstellen (Zähler, Durchschnitte, Sortierung, Trend, Eskalation) oder bewusst „alle" lassen (Anzeige, Export) – im Code kommentieren.
- Schüler-Detail-API (`KlassenbuchEintragOut`): Feld `zaehlt: bool` ergänzen (aus der Kategorie).
- Tests: Sync übernimmt Einträge ohne `categoryId` (Schlüssel fehlt und `None`) in die Systemkategorie; unbekannte `categoryId` weiterhin übersprungen; Kategorien-Sync lässt Systemkategorie unverändert; jede Zählstelle ignoriert Einträge nicht zählender Kategorien (Eskalation, Rohzahlen, Sortierung, Dashboard-Ø, ggf. Trend); Detail liefert alle Einträge inkl. `zaehlt`; Migration legt die Systemkategorie genau einmal an.

## Phase 2 – Backend: Admin-API

- `GET /admin/klassenbuch-kategorien` (nur `schulleitung`): Liste `{id, name, long_name, group_name, zaehlt, ist_systemkategorie, anzahl_eintraege_aktuelles_schuljahr}` – die Anzahl hilft bei der Entscheidung (z. B. „(ohne Kategorie)": 110).
- `PUT /admin/klassenbuch-kategorien` (nur `schulleitung`): setzt ausschließlich `zaehlt` je `id` (Name usw. kommen aus WebUntis und sind nicht editierbar). Unbekannte IDs → 422. Audit-Log-Eintrag mit den geänderten Kategorien (alt → neu).
- Änderungen wirken auf Anzeige und Übersicht sofort, auf Zählerstände/Eskalationsstufen ab dem nächsten Sync-Lauf (wie bei Schwellwert-Regeln, siehe `docs/SL.md`). Im API-Ergebnis bzw. der Oberfläche darauf hinweisen.
- Tests: Rollen (Klassenlehrkraft/Bereichsleiter → 403), Validierung, Audit-Log, Anzahl je Kategorie.

## Phase 3 – Frontend

- Neue Admin-Seite **„Klassenbuch-Kategorien"** (Navigation analog `ExcuseStatuses.tsx`/`KlassendienstTypen.tsx`): Tabelle mit Name, Langname, Gruppe, Anzahl Einträge im aktuellen Schuljahr, Checkbox „zählt mit"; Systemkategorie hervorgehoben (kursiv o. ä.) mit Erklärung („Einträge, die in WebUntis ohne Kategorie erfasst wurden"). Speichern-Button, Hinweis „Zählerstände werden beim nächsten Sync neu berechnet – über ‚Sync jetzt ausführen' sofort".
- Schüler-Detail (Klassenbuch-Abschnitt) und ggf. PDF-Export: nicht zählende Einträge dezent markieren („zählt nicht").
- Hooks/Typen in `frontend/src/api/` analog bestehender Admin-Hooks.
- Tests: Laden, Umschalten + Speichern, Fehleranzeige, Markierung im Schüler-Detail.

## Phase 4 – Nachlauf, Doku, Roadmap

- **Nachlauf in Produktion** (in `docs/ADMIN.md` beschreiben, nicht automatisieren):
  - Aktuelles Schuljahr: `einstellung.letzter_sync_am` auf `NULL` setzen und Sync auslösen → der Sync holt den Zeitraum ab Schuljahresbeginn neu und übernimmt die bisher verworfenen Einträge (Upsert, löscht nichts; vgl. `docs/deployment.md`).
  - Vorjahr: `python -m scripts.nachladen_schuljahr --schuljahr-name 2025/2026`.
- `docs/SL.md`: neuer Abschnitt „Klassenbuch-Kategorien" (was „zählt mit" bewirkt, Sammelkategorie, Empfehlung an Lehrkräfte: Einträge immer mit Kategorie erfassen; „Lob" o. ä. nicht zählen lassen; Wirkung erst ab nächstem Sync). `docs/KL.md`: Markierung „zählt nicht" im Schüler-Detail, Hinweis zu „(ohne Kategorie)". `docs/ADMIN.md`: Nachlauf, Systemkategorie, Log-Zusammenfassung. `TECH-SPEC.md`: Datenmodell (`zaehlt`, `ist_systemkategorie`), neue Endpunkte, geändertes Sync-Verhalten (Korrektur zu Abschnitt 1.2/1.3).
- `ROADMAP.md`: Plan eintragen.

## Risiken und Nicht-Ziele

- **Sprung der Zähler:** Nach dem Nachlauf steigen Klassenbuch-Zahlen vieler Schüler deutlich (bisher ~1/3 erfasst). Eskalationsstufen springen entsprechend; Mails gehen in der Beta nicht raus. Vor Aktivierung der Benachrichtigungs-Mails die Kategorie-Einstellungen bewusst prüfen (in `docs/SL.md`/`docs/ADMIN.md` als Checklistenpunkt aufnehmen).
- Keine Konfiguration pro Schwellwert-Regel oder Abteilung (bewusst; ggf. späterer Plan).
- Keine automatische Kategorisierung über Freitext-Stichworte.
- Keine Bearbeitung von Kategorienamen in AbsenzDash (Quelle bleibt WebUntis).
