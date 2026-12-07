# AbsenzDash für Administratoren

Diese Anleitung richtet sich an IT-erfahrene Administratoren, die AbsenzDash technisch betreiben (Deployment, Server-Konfiguration, WebUntis-/SMTP-Anbindung, Troubleshooting). Für die fachliche Konfiguration (Schwellwerte, Maßnahmen-Katalog, Rollen-Zuweisung, Bereichsdefinition) siehe [SL.md](SL.md) — diese Aufgaben liegen bei der Schulleitung, nicht bei der IT.

## Architekturüberblick

- **Frontend:** React/TypeScript-SPA, ausgeliefert als WordPress-Plugin (`wordpress-plugin/absenzdash/`), per Shortcode `[absenzdash]` in eine bestehende WP-Seite eingebunden.
- **Backend:** eigenständiger FastAPI-Server im Schul-Intranet (`backend/`), **ohne** Internet-Zugriff erreichbar.
- **Datenbank:** PostgreSQL.
- **Auth:** läuft vollständig über WordPress (lokal oder LDAP/AD); das Backend selbst hat keine eigene Nutzerverwaltung. WordPress und Backend kommunizieren über ein gemeinsames Secret (`WORDPRESS_PROXY_SECRET`).
- **WebUntis-Anbindung:** ein zentraler WebUntis-Service-Account, periodischer Sync-Job im Backend (APScheduler).
- **Referenzarchitektur:** analog zum Schwesterprojekt [VertretungsFlow](https://github.com/digitale-Schulverwaltung-BW/VertretungsFlow) (gleiche Schule).

Details zu Datenmodell und API-Vertrag: [TECH-SPEC.md](../TECH-SPEC.md). Fachlicher Gesamtüberblick: [SPECS.md](../SPECS.md).

## Setup & Deployment

Die vollständige technische Anleitung (Backend per Docker Compose, Datenbank-Migrationen, WordPress-Plugin-Einbindung, Frontend-Build, Netzwerk-Konfiguration) steht in:

- [backend-setup.md](backend-setup.md) — Backend-Voraussetzungen, Setup, Tests, Migrationen, Aktueller Stand
- [deployment.md](deployment.md) — Deployment/lokale Entwicklung für Backend, WordPress-Plugin und Frontend, inkl. Netzwerk-Konfiguration (`absenzflow-shared`-Docker-Netzwerk)
- [ci-cd-setup.md](ci-cd-setup.md) — Test-Pipeline (GitLab CI/CD)

Kurzfassung des Ablaufs bei einer Neuinstallation:

1. Backend: `.env` aus `.env.example` befüllen (siehe unten), `docker compose up -d --build`, dann `alembic upgrade head`.
2. WordPress: Plugin-Verzeichnis mounten, Plugin aktivieren, Permalink-Struktur auf nicht-"Einfach" stellen.
3. Backend-URL und Shared Secret im WP-Backend eintragen (siehe unten).
4. Rollen-Zuweisung & Bereichsdefinition — organisatorisch, wird von der Schulleitung gepflegt (siehe [SL.md](SL.md)), technische Voraussetzung ist nur eine funktionierende Backend-Verbindung.
5. Frontend bauen (`npm run build` in `frontend/`), Shortcode-Seite anlegen, aufrufen und prüfen, dass das Dashboard erscheint.

## WordPress-Plugin-Verbindung

![Backend-URL und Shared Secret](Screenshots/06-1-Backend-WP-AbsenzDash.png)

Unter **Einstellungen → AbsenzDash** im WP-Backend:

- **Backend-URL** — z.B. `http://absenzdash-backend:8000`, erreichbar über das gemeinsame Docker-Netzwerk `absenzflow-shared`.
- **Shared Secret** — muss exakt `WORDPRESS_PROXY_SECRET` aus `backend/.env` entsprechen. Ohne korrektes Secret schlägt jede Anfrage vom Plugin ans Backend fehl.
- **Test-E-Mail senden** — verschickt eine Test-Mail an die Adresse des eingeloggten WP-Nutzers und prüft damit direkt die SMTP-Konfiguration (`SMTP_*` in `backend/.env`), unabhängig von der eigentlichen Eskalations-Engine. Guter erster Schritt bei Problemen mit E-Mail-Benachrichtigungen.

**Kein Self-Lockout:** WP-Administratoren (`manage_options`) werden vom Proxy für alle `/admin/*`-Aufrufe automatisch als `schulleitung` erkannt, unabhängig von der tatsächlich zugewiesenen AbsenzDash-Rolle. Für den eigentlichen Dashboard-Zugriff (Shortcode-SPA) ist dagegen immer eine echte Rollenzuweisung nötig (siehe [SL.md](SL.md)) — ohne sie liefert der Proxy HTTP 400 ("Keine Rolle zugewiesen").

## WebUntis-Sync — technische Seite

Der Sync-Ablauf (Klassen/Kategorien → ASV-BW-CSV-Import → Fehlzeiten/Klassenbuch, orchestriert in `app/services/sync_orchestrator.py`) läuft automatisch nach dem in den Sync-Einstellungen konfigurierten Intervall (siehe [SL.md](SL.md) für die fachliche Konfigurationsoberfläche). Als IT-Administrator verantworten Sie die zugrundeliegende Infrastruktur:

- **WebUntis-Zugangsdaten:** `WEBUNTIS_SERVER`/`_SCHOOL`/`_USERNAME`/`_PASSWORD` in `backend/.env`.
- **ASV-BW-CSV-Import:** `ASV_CSV_PATH` muss auf ein live gemountetes Verzeichnis zeigen, in das ein externes System die aktuelle Export-Datei unter festem Dateinamen ablegt. Spaltennamen sind über `ASV_CSV_COLUMN_*`-Env-Vars anpassbar, falls sie von der Referenzschule abweichen. Unveränderte Dateien (per mtime-Vergleich) werden übersprungen.
- **ASV-Import unabhängig von WebUntis:** Der ASV-CSV-Import (und damit die Pflege von `schueler.aktiv` anhand von Ein-/Austrittsdatum) läuft in jedem Sync-Lauf **auch dann**, wenn ein vorheriger WebUntis-Schritt fehlschlägt (Login/Verbindung, Klassen-Sync o.ä.) — der Lauf gilt danach weiterhin als fehlgeschlagen und wird wie oben wiederholt. Ein WebUntis-Ausfall lässt ausgeschiedene Schüler also nicht mehr im aktuellen Schuljahr stehen. Im Log erscheint dazu die Zeile `WebUntis-Teil des Sync-Laufs fehlgeschlagen ... ASV-CSV-Import läuft trotzdem weiter`.
- **Aus der ASV-CSV verschwundene Schüler:** Ein bereits bekannter Schüler, dessen `externe_id` in der aktuellen ASV-Export-Datei gar nicht mehr vorkommt (z.B. in ASV-BW in eine organisatorische "Papierkorb"-Klasse verschoben, ohne Austrittsdatum, und danach nicht mehr exportiert), wird beim nächsten Import automatisch auf `aktiv = false` gesetzt (Log: `nicht mehr in der Datei enthalten, als inaktiv markiert`). Klasse und Name bleiben als letzter bekannter Stand erhalten; erscheint der Schüler später wieder in der Datei, wird `aktiv` regulär neu aus Ein-/Austrittsdatum berechnet. Zeilen, die nur wegen eines fehlerhaften Datums übersprungen werden, zählen dabei weiterhin als "in der Datei enthalten".
- **Retry-Verhalten:** schlägt ein Sync-Lauf fehl (WebUntis nicht erreichbar, CSV nicht lesbar), wird er bis zu `WEBUNTIS_SYNC_RETRY_MAX_ATTEMPTS`-mal (Default 4) im Abstand von `WEBUNTIS_SYNC_RETRY_DELAY_MINUTES` (Default 30) erneut versucht, bevor er endgültig abbricht und geloggt wird.
- **Manueller Einzel-Sync (läuft im Hintergrund):** `POST /admin/sync-now` (bzw. der Button "Sync jetzt ausführen" im Dashboard, siehe [SL.md](SL.md)) startet **einen** Sync-Versuch im Backend-Prozess (ohne den obigen Retry-Loop) und antwortet sofort mit `202 {"status": "gestartet", "lauf_id": …}`; läuft schon ein Sync (zeitgesteuert oder manuell), antwortet er mit `409`. Fortschritt und Ergebnis stehen in der Tabelle `sync_lauf` und werden in der Oberfläche über `GET /admin/sync-status` angezeigt („Sync läuft seit hh:mm (Phase: …)“, danach „Letzter Sync-Lauf: ok/Fehler/abgebrochen“; bei einem Fehler steht nur eine gekürzte, bereinigte Meldung dort, die Details im Server-Log). Auch zeitgesteuerte Läufe erscheinen im Verlauf (letzte 200 Einträge werden behalten; jeder Retry-Versuch ist ein eigener Eintrag).
  - **Proxy-Timeouts spielen für den Sync keine Rolle mehr** (WordPress-Proxy 120 s, nginx-Standard 60 s): der Request ist sofort beendet, der Sync läuft unabhängig davon weiter. Das gilt auch für große Schulen und den ersten Klassendienst-Import.
  - **Backend-Neustart:** Ein Neustart (Deploy, Absturz) beendet einen laufenden Sync. Beim Start werden alle Läufe, die noch als `laufend` gespeichert sind, auf `abgebrochen` gesetzt; Läufe, die länger als 6 Stunden `laufend` sind, zeigt die Statusabfrage ebenfalls als `abgebrochen`. Der nächste geplante Lauf holt auf, oder der Sync wird erneut manuell gestartet.
  - **Ein-Prozess-Annahme:** Sperre („es läuft nur ein Sync“) und Hintergrund-Task sind prozesslokal; der Backend-Container startet uvicorn ohne `--workers`. Bei mehreren Worker-Prozessen bräuchte es zusätzlich eine Sperre in der Datenbank (z.B. Advisory Lock), sonst könnten Läufe parallel starten.
  - **Migration:** Das Feature bringt eine neue Alembic-Migration (Tabelle `sync_lauf`) mit; sie ist im üblichen `alembic upgrade head` enthalten.

## Fehlzeiten/Klassenbuch eines vergangenen Schuljahres nachladen

**Warum Lücken entstehen:** Der Sync ordnet Fehlzeiten und Klassenbucheinträge über die WebUntis-`studentId` (= `schueler.externe_id`) zu. Einträge von Schülern, die zum Sync-Zeitpunkt in AbsenzDash noch unbekannt sind, werden übersprungen (Log: `Fehlzeiten-Sync: unbekannte externe_id=…, uebersprungen` bzw. `Klassenbuch-Sync: …`). Typischer Fall: der initiale Sync holte das ganze laufende Schuljahr, aber bereits ausgeschiedene Schüler (z. B. Abschlussklassen nach der Prüfung) standen nicht mehr in der ASV-CSV. Legt der rückwirkende **Schuljahr-Import** (Admin → Schuljahr-Import, siehe [SL.md](SL.md)) diese Schüler später an, hatten sie bisher trotzdem 0 Fehlzeiten, denn der reguläre Sync holt nur das aktuelle Schuljahr und nur ab dem letzten Lauf.

**Automatisch beim Schuljahr-Import:** Seit 2026-12-02 lädt der (bestätigte) Schuljahr-Import danach automatisch Fehlzeiten und Klassenbuch des gewählten Schuljahres nach (Zeitraum Schuljahresbeginn bis Schuljahresende bzw. heute, je ein WebUntis-Request wie beim initialen Sync). Das Ergebnis erscheint unter „Ergebnis“ (Fehlzeiten/Klassenbuch vorher → nachher im Zeitraum, Anzahl weiterhin unbekannter Schüler-IDs). Schlägt das Nachladen fehl (WebUntis nicht erreichbar o. ä.) oder läuft gerade ein Sync, bleibt der Import trotzdem gespeichert; es erscheint „Fehlzeiten/Klassenbuch nicht nachgeladen: …“ — dann das Skript unten ausführen. Für das aktuelle Schuljahr wird nicht nachgeladen (das macht der reguläre Sync).

**Für bereits importierte Schuljahre (z. B. 2025/26) einmalig per Skript**, während gerade kein Sync läuft (das Skript bricht sonst ab):

```bash
docker exec absenzdash-backend python -m scripts.nachladen_schuljahr --schuljahr-name 2025/2026
# alternativ über die ID (SELECT id, name FROM schuljahr;)
docker exec absenzdash-backend python -m scripts.nachladen_schuljahr --schuljahr-id 28
```

Ausgabe: Zeitraum, Fehlzeiten und Klassenbucheinträge vorher → nachher (Zeilen aller Schüler im Zeitraum) und die Anzahl der WebUntis-`studentId`s, die weiterhin keinem Schüler zugeordnet werden konnten (keine Schülerdaten). Jeder Lauf schreibt einen `audit_log`-Eintrag mit `aktion = 'schuljahr_nachgeladen'`.

- **Gefahrlos wiederholbar:** Fehlzeiten und Klassenbucheinträge werden nur ergänzt bzw. aktualisiert (Upsert), nie gelöscht — ein zweiter Lauf ändert nichts. Bereits vorhandene Zeilen, die WebUntis inzwischen nicht mehr liefert, bleiben stehen.
- **Keine Eskalationen:** Es wird keine Schwellwert-/Eskalationsprüfung ausgelöst, `schueler_zaehlerstand` und Benachrichtigungen bleiben unberührt (sie betreffen nur das aktuelle Schuljahr). Das aktuelle Schuljahr lehnt das Skript ab.
- **Ergebnis prüfen:** Bleibt „nachher“ gleich „vorher“ und ist die Zahl unbekannter IDs hoch, liefert WebUntis die Daten offenbar nicht (mehr) passend — z. B. für inaktive/archivierte Schüler oder ein abgeschlossenes Schuljahr — bzw. die Schüler fehlen weiterhin in AbsenzDash (zuerst Schuljahr-Import mit der Archiv-CSV ausführen). Details im Log des Laufs (eine Warnzeile je übersprungenem Eintrag eines unbekannten Schülers; zu Klassenbucheinträgen ohne bzw. mit unbekannter Kategorie nur eine Zusammenfassungszeile, siehe nächster Abschnitt).

## Klassenbuch-Kategorien und Einträge ohne Kategorie

Fachliche Pflege durch die Schulleitung (Admin → **Klassenbuch-Kategorien**, siehe [SL.md](SL.md)); Plan: `docs/superpowers/plans/2026-12-03-klassenbuch-kategorien-zaehlen.md`, Datenmodell und API: [TECH-SPEC.md](../TECH-SPEC.md).

- **`zaehlt` je Kategorie:** `classreg_category.zaehlt` (Default `true`, auch für neu aus WebUntis übernommene Kategorien) entscheidet, ob Einträge der Kategorie in Schülerliste, Übersicht und Schwellwert-/Eskalationsprüfung zählen. Schüler-Detail und PDF-Export zeigen alle Einträge, nicht zählende markiert mit „zählt nicht“. Änderungen über `PUT /admin/klassenbuch-kategorien` schreiben einen `audit_log`-Eintrag mit `aktion = 'klassenbuch_kategorien_geaendert'` (alt → neu je Kategorie).
- **Systemkategorie „(ohne Kategorie)“:** WebUntis liefert Klassenbucheinträge auch ganz ohne `categoryId` (live 2026-12-02: 110 von 166 Einträgen im laufenden Schuljahr). Früher hat der Sync diese Einträge stillschweigend verworfen; seit der Umstellung (Plan vom 2026-12-03) ordnet er sie der Sammelkategorie „(ohne Kategorie)“ zu (`ist_systemkategorie = true`, `webuntis_id = NULL`). Sie wird von der Migration `8ac96a584652` angelegt (zählt anfangs mit), vom Kategorien-Sync nie verändert oder gelöscht und lässt sich in AbsenzDash nur über „Zählt mit“ steuern.
- **Log-Zusammenfassung:** Statt einer Warnung je Eintrag schreibt jeder Klassenbuch-Sync (auch das Nachlade-Skript) höchstens eine Zeile `Klassenbuch-Sync: N Eintraege ohne Kategorie uebernommen, M mit unbekannter categoryId uebersprungen`. `N > 0` ist normal (Lehrkräfte haben ohne Kategorie erfasst).
- **`M > 0` (unbekannte `categoryId`) ist ein Fehlerhinweis:** Der Eintrag verweist auf eine Kategorie, die `classreg_category` nicht kennt — der Kategorien-Sync (`getClassregCategories`, läuft zu Beginn jedes Sync-Laufs) hat sie also nicht übernommen. Diese Einträge werden weiterhin übersprungen. Abhilfe: Log des Sync-Laufs auf Fehler im Kategorien-Sync prüfen, einen Sync erneut ausführen; bleibt `M > 0`, liefert WebUntis die Kategorie nicht über `getClassregCategories` (Kategorienliste mit der Recherche-Sonde, siehe unten, prüfen).

### Nachlauf nach dem Deployment (einmalig, Produktion)

Die Migration `8ac96a584652` ist im üblichen `alembic upgrade head` nach dem Update enthalten (siehe „Monitoring & Troubleshooting“ → Migrationen). Danach fehlen die bisher verworfenen kategorielosen Einträge aber noch in der Datenbank, denn der reguläre Sync holt nur ab dem letzten Lauf. Einmalig nachholen, **während gerade kein Sync läuft**:

1. **Aktuelles Schuljahr:** Sync-Zeitraum zurücksetzen, dann einen Sync auslösen („Sync jetzt ausführen“ im Dashboard bzw. `POST /admin/sync-now`, oder den nächsten geplanten Lauf abwarten):
   ```bash
   docker exec absenzdash-db psql -U absenzdash -d absenzdash -c "UPDATE einstellung SET letzter_sync_am = NULL;"
   ```
   Der Sync holt dann Fehlzeiten und Klassenbuch ab Schuljahresbeginn (`einstellung.schuljahr_start_cache`) neu und übernimmt die kategorielosen Einträge. Das ist ein reiner Upsert, es wird nichts gelöscht. **Anders als beim Fehlzeit-Reset in [deployment.md](deployment.md) hier nichts leeren** (kein `TRUNCATE`) — nur `letzter_sync_am` zurücksetzen.
2. **Vorjahr** (bereits importiertes Schuljahr 2025/26):
   ```bash
   docker exec absenzdash-backend python -m scripts.nachladen_schuljahr --schuljahr-name 2025/2026
   ```
   (Verhalten und Ausgabe siehe Abschnitt „Fehlzeiten/Klassenbuch eines vergangenen Schuljahres nachladen“.)

**Folge:** Die Klassenbuch-Zahlen vieler Schüler steigen danach deutlich (bisher war nur rund ein Drittel der Einträge erfasst), die Klassenbuch-Eskalationsstufen springen entsprechend. Der Nachlauf ist kein initialer Import: neu erreichte Stufen lösen beim Sync im aktuellen Schuljahr regulär Benachrichtigungen aus, sofern der E-Mail-Versand eingerichtet ist. Deshalb vorher mit der Schulleitung die Kategorie-Einstellungen abstimmen (siehe [SL.md](SL.md), „Checkliste vor Aktivierung der Benachrichtigungs-Mails“).

## Klassendienste aus WebUntis (Entschuldigungs-/Attestpflicht)

Schreibgeschützte Anzeige, ohne Einfluss auf Zähler, Eskalation oder Benachrichtigungen (API-Vertrag: TECH-SPEC.md Abschnitt 3a, Plan: `docs/superpowers/plans/2026-10-08-klassendienste-anzeige.md`). Pflege durch die Schulleitung im Dashboard (Admin → **Klassendienste**, siehe auch [SL.md](SL.md)); Bedeutung der Badges für Lehrkräfte: [KL.md](KL.md).

**Einrichtung Schritt für Schritt (Schulleitung, Admin → Klassendienste):**

1. Admin → Reiter **Klassendienste** öffnen. Ohne konfigurierten, aktiven Dienst ist das Feature aus (kein Seeding, keine Aufrufe an den internen Dienst).
2. **Dienst aus WebUntis wählen** (Dropdown, Vorschlagsliste per `getStudentDutyOptions`) oder **Dienst hinzufügen (manuell)** und die **Dienst-ID** von Hand eintragen. Die IDs sind schuleigene WebUntis-Stammdaten (an der Schule bisher: 26 Entschuldigungspflicht, 27 Pflicht zur Vorlage ärztl. Atteste; weitere: 1 Klassenordner, 2 Klassensprecher, 3 Klassensprecher Stv.). Die Auswahl füllt Dienst-ID, Bezeichnung und einen **Kürzel-Vorschlag** (erster Buchstabe der Bezeichnung in Großbuchstaben, z. B. „E“ bzw. „P“; änderbar, z. B. zu „A“ für Attestpflicht).
3. **Kürzel** (höchstens 10 Zeichen) wird als Badge in der Schülerliste gezeigt, die optionale **Erklärung** (höchstens 300 Zeichen) als Hover-Text. Bezeichnung höchstens 100 Zeichen.
4. **Speichern.** Fehler (doppelte Dienst-ID, ungültige Eingaben) zeigt die Seite an; die Eingaben werden zusätzlich vor dem Speichern im Browser geprüft.
5. Die Daten erscheinen nach dem nächsten Klassendienst-Import (siehe Tages-Takt). Zum Prüfen sofort: „Sync jetzt ausführen“ (Admin → Sync-Einstellungen), sofern die 24-Stunden-Frist abgelaufen ist.

- **Ist die Vorschlagsliste leer?** Dann zeigt die Seite den Hinweis von `GET /admin/klassendienst-typen/webuntis-optionen` (der Aufruf liefert nie einen Fehler, sondern eine leere Liste mit Hinweistext, z. B. bei 403, unbekannter Antwortform oder Netzwerkproblem). Dienste lassen sich dann von Hand eintragen. Die Antwortform von `getStudentDutyOptions` ist noch nicht auf der echten Instanz bestätigt; die Sonde (siehe unten) gibt ihre Struktur aus.
- **Tages-Takt:** Der Import läuft im normalen Sync, aber höchstens einmal in 24 Stunden (`einstellung.klassendienste_letzter_sync_am`). Änderungen an den Diensten wirken beim nächsten Sync nach Ablauf dieser Frist. Ein Fehler beim Klassendienst-Import bricht den normalen Sync nie ab; er wird beim nächsten Sync erneut versucht.
- **Verhalten bei Fehlern:** Schlägt eine Klasse fehl, bleiben ihre bisherigen Daten unverändert (Warnung im Log). Nach 5 Klassenfehlern in Folge bricht der Import ab (Zeitstempel bleibt leer, Wiederholung beim nächsten Sync). Das Dashboard zeigt dann einfach den zuletzt importierten Stand.
- **Interner Dienst:** `jsonStudentDutyService` ist ein interner, nicht offiziell dokumentierter WebUntis-Dienst (Zugriff mit Service-Account-Session plus CSRF-Token aus `index.do`) und kann sich bei WebUntis-Updates ändern. Der Import ist deshalb isoliert; bei dauerhaften Fehlern im Log nach den Meldungen des Klassendienst-Imports suchen und die Sonde laufen lassen.
- **Nicht zuordenbare Schüler:** Die Zuordnung läuft nur über `getStudents[].key` = `Schueler.externe_id`. Fehlt der `key` oder gibt es den Schüler nicht in der Datenbank, wird er übersprungen. Im Backend-Log steht pro Klasse und Dienst eine Warnung der Form „N Schueler in Klasse X (Dienst Y) nicht zuordenbar und uebersprungen“, nur mit Anzahl und Klasse, ohne Namen. Es gibt bewusst keinen Namens-Fallback (eine falsch zugeordnete Pflicht wäre fachlich schlimmer als eine fehlende).
- **Dienst entfernen oder ausblenden:** Ein aus der Liste entfernter Dienst wird beim Speichern gelöscht, seine importierten Zeiträume verschwinden mit (die Seite fragt vorher nach). Zum vorübergehenden Ausblenden **Aktiv** abschalten: der Dienst bleibt erhalten, wird aber nicht mehr angezeigt und nicht mehr importiert.
- **Datenschutz:** Gespeichert werden nur Zuordnung, Dienst und Zeitraum; Schüler-Namen aus WebUntis werden weder gespeichert noch geloggt, ebenso wenig Token, Cookies oder CSRF-Werte.

## E-Mail-Versand

- Pflichtangaben in `backend/.env`: `SMTP_HOST`, `SMTP_FROM_ADDRESS`, `DASHBOARD_BASE_URL` (Backend startet ohne diese nicht). Optional: `SMTP_PORT` (Default 587), `SMTP_USER`/`SMTP_PASSWORD`, `SMTP_USE_STARTTLS` (Default `true`; bei einem internen, unauthentifizierten Relay `false` setzen und `SMTP_USER` leer lassen).
- **Bekannte Einschränkung:** Schlägt der SMTP-Versand fehl, wird das im Benachrichtigungs-Log als `status="fehler"` vermerkt, aber **nicht automatisch erneut versucht** — betroffene Fälle sind im Dashboard sichtbar (siehe [KL.md](KL.md), Abschnitt "Benachrichtigungen") und müssen bei Bedarf manuell nachverfolgt werden.
- **Vor dem Aktivieren der Benachrichtigungs-Mails** (echte SMTP-Werte in `backend/.env`) mit der Schulleitung die Checkliste in [SL.md](SL.md) („Checkliste vor Aktivierung der Benachrichtigungs-Mails“) durchgehen — insbesondere die **Klassenbuch-Kategorien** (Admin → Klassenbuch-Kategorien): zählt „(ohne Kategorie)“ oder eine Kategorie wie „Lob“ noch mit, lösen solche Einträge Eskalationen und Mails aus.
- Mailinhalt anpassen: `backend/app/templates/email_benachrichtigung.txt.default` ist die versionierte Default-Vorlage; für schulspezifische Anpassungen `backend/app/templates/email_benachrichtigung.txt` anlegen (nicht versioniert, wirkt ohne Neustart).

## Monitoring & Troubleshooting

- **Health-Check:** `GET /health` am Backend.
- **Migrationen:** nach jedem Update `docker compose run --rm backend alembic upgrade head` ausführen (siehe [backend-setup.md](backend-setup.md)). Das Backend prüft beim Start selbst, ob die DB auf der vom Code erwarteten Alembic-Revision steht, und schreibt bei Abweichung eine `WARNING`-Zeile ins Log (`app/core/migration_check.py`) — wendet die Migration aber bewusst **nicht automatisch** an, da manche Migrationen einen manuellen Vorbereitungsschritt brauchen (z.B. der `TRUNCATE fehlzeit`-Reset, siehe [deployment.md](deployment.md)), der dabei sonst unbemerkt übergangen würde.
- **Tests:** `docker compose run --rm backend pytest` (Backend), siehe [ci-cd-setup.md](ci-cd-setup.md) für die CI-Pipeline und häufige lokale Fehlerquellen (z.B. "database connection refused").
- **Veraltete Eskalationsstufe im Dashboard (Klasse ohne Regel):** `pruefe_schwellwerte` überspringt Schüler mit aktiver Ausnahme oder ohne auflösbare Regel (z.B. Fehlzeiten-Regel nur für eine Abteilung gesetzt). Früher blieb dabei der gespeicherte `schueler_zaehlerstand` (Stufe/Stand, z.B. aus dem Vorjahr) unverändert stehen; jetzt wird ein bestehender Zählerstand auf `erreichte_stufe_nr = NULL`, `aktueller_stand = 0` zurückgesetzt (ohne Benachrichtigung, ohne neue Zeile anzulegen). Pro Lauf, Klasse und Typ ohne Regel schreibt das Backend außerdem eine Log-Warnung ("Keine Regel fuer Klasse <id>, Typ <typ> aufloesbar - N Schueler ..."). Die Admin-Seite Schwellwert-Regeln zeigt dieselbe Lücke als Warnung (`GET /admin/threshold-rules/coverage`, siehe [SL.md](SL.md)).
- **Jede Klasse doppelt in den Bereichs-Vergleichen (Reparatur-Skript `scripts.repair_stale_klassen`):** Symptom nach dem Schuljahreswechsel von Plan 16 (Klassen-Historisierung): im Dashboard erscheint jede Klasse zweimal, außerdem verteilen sich Schüler auf "Geister"-Klassen. Ursache: die Migration `935e452806fd` hat beim Anlegen von `klasse.schuljahr_id` alle bestehenden Klassen dem damaligen aktuellen Schuljahr zugeordnet — das war bereits das neue Jahr, die Zeilen waren aber die Klassen des Vorjahres. WebUntis vergibt pro Schuljahr neue Klassen-IDs, der Sync legt die neuen Klassen an und löscht nie etwas, die alten Zeilen blieben als Geister im aktuellen Schuljahr stehen. Das Skript führt jede Geister-Klasse (Klasse des aktuellen Schuljahres, deren `webuntis_id` `getKlassen` für dieses Jahr nicht mehr liefert) in die gleichnamige Zeile des Vorjahres (gleiche `webuntis_id`) zusammen: `schueler.klasse_id` und `schueler_klasse_historie` werden dorthin umgehängt (Historie-Zeilen des aktuellen Schuljahres werden `NULL`, bis der nächste ASV-Import sie für aktive Schüler neu füllt), `nutzer_klasse`/`bereich_klasse` der Geister-Klasse entfallen (manuelle `nutzer_klasse`-Zuordnungen auf Geister-Klassen also ebenfalls — der Bericht weist sie aus, WebUntis-seeded Zuordnungen legt der Sync für die echten Klassen neu an). Anschließend wird `bereich_klasse` neu aufgebaut und der ASV-mtime zurückgesetzt. Geister-Klassen ohne Vorjahres-Zeile oder mit Verweis aus einer klassenbezogenen Schwellwert-Regel bleiben unangetastet und werden im Bericht zur manuellen Bearbeitung aufgelistet. Läuft ein zweites Mal ohne Wirkung (idempotent); bei leerer `getKlassen`-Antwort oder fehlendem aktuellen Schuljahr bricht es ohne Änderung ab. Empfohlener Ablauf, **während gerade kein Sync läuft**:
  1. Backup: `docker exec absenzdash-db pg_dump -U absenzdash absenzdash > absenzdash-vor-klassen-reparatur.sql`.
  2. Trockenlauf (Standard, ändert nichts): `docker compose -f backend/docker-compose.yml exec backend python -m scripts.repair_stale_klassen` — Bericht prüfen (eine Zeile `id / name / webuntis_id -> Ziel-id` je Geister-Klasse mit Zähler der betroffenen Datensätze, plus Liste der nicht auflösbaren/durch Regeln blockierten Klassen; keine Schülerdaten).
  3. Anwenden (eine Transaktion): `docker compose -f backend/docker-compose.yml exec backend python -m scripts.repair_stale_klassen --apply`.
  4. "Sync jetzt ausführen" im Dashboard (oder den nächsten geplanten Sync abwarten), damit der ASV-CSV-Import die aktiven Schüler wieder den richtigen Klassen des neuen Schuljahres zuordnet.
- **Klassenlehrkraft sieht keine Klassen:** Zuerst auf der WordPress-Rollen-Seite des Plugins prüfen, ob für den Account das richtige WebUntis-Kürzel hinterlegt ist. Das Backend übernimmt Kürzel und Rolle bei jedem Request aus WordPress und ordnet die Klassen (WebUntis `teacher1`/`teacher2`) sofort neu zu — ein Sync ist dafür nicht nötig; Änderungen der Klassenlehrkraft-Zuordnung *in WebUntis* kommen dagegen erst mit dem nächsten Sync. Wandert ein Kürzel auf einen anderen WP-Account (Account gelöscht und neu angelegt, Zweit-Account), überträgt das Backend es beim nächsten Request dieses Accounts automatisch (WordPress ist führend, der letzte Request gewinnt): die alte Backend-Nutzerzeile verliert Kürzel und WebUntis-Klassenzuordnungen (manuelle Zuordnungen bleiben), im `audit_log` steht ein Eintrag mit `aktion = 'webuntis_teacher_id_uebernommen'`. Die Rollen-Seite in WordPress erkennt solche Konflikte nicht, da sie nur Duplikate unter bestehenden WP-Benutzern prüft. Lässt sich ein Kürzel auf der Rollen-Seite nicht speichern („Doppeltes WebUntis-Kürzel bei: … — nicht gespeichert.“), ist dasselbe Kürzel bei mehreren Nutzern ausgewählt; die bisher gespeicherten Werte bleiben dann unverändert. Häufige Ursache ist der automatisch vorausgewählte VertretungsFlow-Vorschlag (WP-User-Meta `vertretungsflow_webuntis_code`) eines Nutzers ohne eigenes AbsenzDash-Kürzel: Die Seite wählt einen Vorschlag nur noch vor, wenn das Kürzel keinem anderen Nutzer gespeichert ist und nur einem Nutzer vorgeschlagen wird (sonst Hinweis „Vorschlag … nicht übernommen“ neben der Auswahl), und nimmt einen vorausgewählten Vorschlag sofort zurück, sobald dasselbe Kürzel bei einem anderen Nutzer von Hand gewählt wird (Hinweis „Vorschlag … zurückgenommen“); bleibt trotzdem ein Konflikt, markiert die Meldung den betroffenen Nutzer mit „(Vorschlag aus VertretungsFlow)“. Trägt ein Account in VertretungsFlow ein falsches Kürzel (z. B. Testaccount mit dem Kürzel einer echten Lehrkraft), auf der Rollen-Seite „(keins)“ wählen oder das Kürzel in VertretungsFlow korrigieren. Backend-Nutzerzeilen gelöschter WP-Accounts bleiben in der DB stehen (harmlos). Diagnose:
  ```bash
  docker exec absenzdash-db psql -U absenzdash -d absenzdash -c "SELECT id, email, wp_user_id, rolle, webuntis_teacher_id FROM nutzer ORDER BY webuntis_teacher_id NULLS LAST, email;"
  docker exec absenzdash-db psql -U absenzdash -d absenzdash -c "SELECT zeitpunkt, resource_id, details FROM audit_log WHERE aktion = 'webuntis_teacher_id_uebernommen' ORDER BY zeitpunkt DESC LIMIT 20;"
  ```
  `wp_user_id` ist die numerische WordPress-Benutzer-ID (siehe `wp-admin/user-edit.php?user_id=…`), nicht der Login-Name.
- **PDF-Export-Abhängigkeit:** WeasyPrint benötigt Pango/Cairo/GDK-Pixbuf, bereits im mitgelieferten `Dockerfile` installiert — nach einem Image-Rebuild ist nichts weiter zu tun.
- **Deep Links auf `/schueler` und `/schueler/:id`:** funktionieren nur bei In-App-Navigation. Ein direkter Aufruf, Reload oder weitergegebener Link auf diese Pfade liefert aktuell ein WordPress-404, da keine passende Rewrite-Regel existiert (siehe [deployment.md](deployment.md)).

## Recherche-Sonde: Klassendienste und Ferien (`probe_webuntis_klassendienste`)

Rein **lesendes** Diagnose-Skript, das auf der echten Schul-Instanz klärt, ob WebUntis Klassendienste (Klassensprecher, Entschuldigungspflicht, Attestpflicht) und Ferien/Feiertage (`getHolidays`) per API liefert. Es nutzt nur JSON-RPC-Methoden `get*` und HTTP-GET, plus POST ausschließlich als JSON-RPC-Transport gegen den internen Dienst `jsonrpc_web/jsonStudentDutyService` mit Methoden, die mit `get`, `list` oder `find` beginnen (und `system.listMethods`). Kein DB-Zugriff (außer dem optionalen, rein lesenden `--mit-db`, siehe unten), keine Schreibzugriffe. Die REST-Pfade unter `/WebUntis/api/` und die Methodennamen des Duty-Dienstes sind **geraten** bzw. inoffiziell; die Ausgabe kennzeichnet das.

```bash
# Alle Sonden (Standard)
docker exec -it absenzdash-backend python -m scripts.probe_webuntis_klassendienste

# Zusätzlich vollständige, maskierte Ausgabe in eine Datei
docker exec -it absenzdash-backend python -m scripts.probe_webuntis_klassendienste --json /tmp/probe.json

# Gezielt nur einen Aufruf gegen den Duty-Dienst (Methode/Params aus dem Browser)
docker exec -it absenzdash-backend python -m scripts.probe_webuntis_klassendienste \
  --rpc-method getStudentDuties --rpc-params '{}' \
  --rpc-path jsonrpc_web/jsonStudentDutyService
```

- `--rpc-method` muss mit `get`, `list` oder `find` beginnen, sonst bricht das Skript mit Fehlermeldung ab. `--rpc-path` muss unter `/WebUntis/` liegen (Default `jsonrpc_web/jsonStudentDutyService`). `--rpc-params` ist JSON (Objekt oder Array).
- **Methodennamen und Params aus dem Browser holen:** in WebUntis die Seite mit den Klassendiensten öffnen, Entwicklertools (F12) → Netzwerk → Request an `jsonStudentDutyService` anklicken → Reiter „Nutzlast"/„Request" → nur den **Request-Body** kopieren (`method` und `params`). Keine Cookies, Header oder Tokens kopieren oder weitergeben.
- **Erweiterte Diagnose (Standardlauf):** Zusätzlich zu den Sonden oben prüft das Skript, warum der Dienst `getStudentDutySchedulerData [klasseId, dutyId]` (Klassendienste, Wochenmatrix mit `relations`) mit der Service-Account-Session HTTP 403 liefert:
  1. **`token/new`:** `GET /WebUntis/api/token/new` mit Cookie-Auth. Ausgabe: Status, Content-Type, Länge, Fehlerklasse (`jwt`, `kein_jwt`, `redirect`, `login_html`, `http_auth`, `http_fehler`, `leer`, `netzwerkfehler`), ob JWT-Form, bei JWT nur die **Claim-Namen** und die Restgültigkeit in Minuten. Die REST-Sonden laufen jetzt in drei Varianten: nur Cookie, nur Bearer (ohne Cookie, wie bisher) und **Bearer + Cookie**.
  2. **Cookie-Namen:** nach dem Login die Namen aller Cookies im Client-Jar, plus ob `Tenant-Id` und `schoolname` vorhanden sind. Fehlt `schoolname`, setzt die Sonde ihn selbst (`"_"` + Base64 des Schulnamens); `Tenant-Id` wird nur gesetzt, wenn sie aus einer Antwort oder einem JWT-Claim ableitbar ist. Der Befund kennzeichnet das als „selbst gesetzt“ bzw. „abgeleitet“.
  3. **CSRF-Quellensuche:** GET (Redirects werden nicht gefolgt, Ausgabe Status + Ziel-Host/Pfad) auf `/WebUntis/embedded.do?showSidebar=true`, `/WebUntis/index.do`, `/WebUntis/` sowie die GERATENEN Pfade `/WebUntis/api/csrf` und `/WebUntis/api/token/csrf`. Gesucht wird nach `csrf`/`xsrf` in Body, Headern und Set-Cookie-Namen. Pro Fund: Fundort-Art (`meta[name=…]`, `input[name=…]`, `Skriptvariable …`, `JSON-Key …`, `Header …`, `Cookie …`), Länge und Form (z. B. „url-safe base64, 96 Zeichen“).
  4. **Duty-Matrix:** `getStudentDutySchedulerData` mit `Content-Type: application/json`, `X-Requested-With`, `Origin`, `Referer` in den Kombinationen (a) nur Cookies, (b) + `X-CSRF-TOKEN`, (c) + `Authorization: Bearer <JWT>`, (d) beides, (e) JWT als `X-CSRF-TOKEN` (reine **Hypothese**), (e+) JWT als `X-CSRF-TOKEN` zusätzlich zu Bearer. Kombinationen ohne die nötige Zutat (kein CSRF-Token gefunden, kein JWT) werden übersprungen. Pro Kombination: Status, Content-Type, Einordnung; bei 403/Login-HTML zusätzlich der auf 200 Zeichen gekürzte Body (ohne Tags), der auf die Ursache (CSRF vs. Rechte) hindeuten kann.
  5. **Strukturbericht bei Erfolg:** liefert eine Kombination ein `result`, gibt die Sonde nur die Struktur aus: `klasseName`, `dutyName`, Anzahl `columns`/`rows`, je Zeile (nur als laufende Nummer „Schueler N“) Anzahl `relations`/`absences` mit erster/letzter Wochen-ID, `dutyOptions` (id=Bezeichnung), Anzahl `klasseOptions`/`studentOptions` und ob `canWrite` vorkommt. Schülernamen und `studentDTO` werden nie ausgegeben, auch nicht per `--json`.
- **Aufruf der Duty-Diagnose:** `--klasse-id` (Default: erste Klasse aus `getKlassen`) und `--duty-id` (Default 26 = Entschuldigungspflicht; mehrfach angebbar, z. B. 27 = Pflicht zur Vorlage ärztl. Atteste):

  ```bash
  docker exec -it absenzdash-backend python -m scripts.probe_webuntis_klassendienste \
    --klasse-id 3821 --duty-id 26 --duty-id 27
  ```

  `--rpc-method` bleibt unverändert (generischer Einzelaufruf, Whitelist get/list/find).
- **ID-Abgleich (Matrix-Schüler ↔ `Schueler`):** Die Duty-Matrix liefert numerische WebUntis-Schüler-IDs (`studentDTO.id`), `Schueler.externe_id` ist dagegen die UUID aus dem Fehlzeiten-Sync/ASV-Import. Die Sonde sucht eine belastbare Brücke (alles weiterhin rein lesend, keine Namen und keine `externe_id`s in der Ausgabe):
  1. **`getStudents`** (`jsonrpc.do`): Anzahl Einträge, Menge der Keys und pro Key eine Formklassifikation über alle Einträge (numerisch, UUID, Datum, kurzer String, Freitext, Anteil befüllt); UUID-förmige Keys werden als Kandidat für `externe_id` markiert. Beispiel-Eintrag maskiert (Namen 2 Zeichen + „…“, UUIDs 4 Zeichen, Datumswerte als `<Datum>`). Ist der Aufruf nicht erlaubt/vorhanden, wird die Fehlerklasse berichtet (`Methode nicht vorhanden`, `keine Berechtigung`, `nicht authentifiziert`) und als **GERATEN** markiert `getStudents` mit `schoolyearId` versucht.
  2. **Abgleich mit der Matrix** (`--abgleich-klasse-id INT`, mehrfach; Default: die Klasse von `--klasse-id`; Dienst 26, Kombination b, die schon geholte Matrix wird wiederverwendet): wie viele `studentDTO.id` als Wert welches `getStudents`-Keys vorkommen, und wie viele Matrix-Schüler über (Vorname, Nachname) bzw. `displayName` eindeutig / mehrdeutig / nicht in `getStudents` gefunden werden (nur Zahlen).
  3. **`--mit-db`** (optional): liest ausschließlich `SELECT externe_id, vorname, nachname, klasse_id FROM schueler` über die vorhandene Session-Factory (kein Schreibzugriff, kein commit) und meldet in Zahlen: Trefferquote je `getStudents`-Key gegen `Schueler.externe_id`, Abbildung der Matrix-Schüler über numerische ID → `getStudents` → UUID-Key auf `Schueler`, und als Fallback den Namensabgleich (casefold, Umlaute/ß/Bindestriche/Leerzeichen tolerant; eindeutig / mehrdeutig / keiner). Ohne `--mit-db` gibt es keinen DB-Zugriff. Der Lauf braucht im Container die normale `DATABASE_URL`.
  4. **`dutyOptions` finden:** bei jedem erfolgreichen Duty-Aufruf werden zusätzlich die Top-Level-Keys von `result` ausgegeben. Läuft Kombination b erfolgreich, probiert die Sonde zusätzlich die **GERATENEN** Parametervarianten `[klasseId]`, `[klasseId, null]`, `[klasseId, 0]` (lesend) und meldet je Variante Status, Einordnung, Top-Level-Keys und, falls vorhanden, `dutyOptions` (id=Bezeichnung). Kein Fund ist ein gültiges Ergebnis.
  5. **Befund-Zeilen (a)–(e):** (a) `getStudents` ✔/✖ und UUID-Key (Name); (b) Matrix-ID in `getStudents`: n/m; (c) Abbildung auf `Schueler` (nur mit `--mit-db`): über UUID n/m, über Namen eindeutig n/m; (d) `dutyOptions` gefunden ja/nein; (e) Schlussfolgerung in einem Satz, z. B. „Schlüssel `<key>` aus getStudents entspricht Schueler.externe_id → Zuordnung über numerische ID möglich“ oder „keine ID-Brücke gefunden → nur Namensabgleich (n mehrdeutig)“.

  ```bash
  docker exec -it absenzdash-backend python -m scripts.probe_webuntis_klassendienste \
    --klasse-id 3836 --duty-id 26 --abgleich-klasse-id 3836 --mit-db
  ```

- **Token-/CSRF-/Cookie-Werte werden nie ausgegeben** (weder im Text noch in `--json`); nur Namen, Längen und Formen. Trotzdem die Ausgabe vor dem Weitergeben kurz durchsehen.
- **Befund lesen:** Zeilen `token/new: ✔/✖ (JWT: …)`, `Cookies: Tenant-Id …, schoolname …`, `CSRF-Quelle gefunden: ja (Fundort)/nein`, `Duty-Kombinationen ohne HTTP 403: …` und eine Schlussfolgerung. Beispiele: „Kombination (b) liefert Daten → CSRF-Token genügt“ (dann kann das Token aus der gefundenen Quelle geholt werden); „403 unabhängig von Token/CSRF → vermutlich Rechte-Problem des Service-Accounts“ (dann braucht der Service-Account in WebUntis das Recht, Klassendienste einzusehen, oder der Import muss über einen anderen Weg erfolgen).
- **Ausgabe:** lesbarer Text; Namensfelder (`name`, `longName`, `firstName`, `lastName`, `teacher*`, `student*`, `email`, `phone` u. ä.) sind auf 2 Zeichen + „…" maskiert, IDs, Datumsfelder, Kürzel und Keys bleiben lesbar; Listen sind auf 3 Beispiele gekürzt. Bei Ferien-, Klassen- und Kategorielisten bleiben `name`/`longName` lesbar (Bezeichnungen, keine Personen). Am Ende steht ein „Befund" (✔/✖ je Sonde, Klassendienst-Indizien mit Fundort, Erreichbarkeit des `jsonrpc_web`-Dienstes: HTTP 401/403, Redirect auf Login-HTML oder JSON-RPC-Fehler).
- **Dienst-Liste (`getStudentDutyOptions`):** Der Standardlauf ruft zusätzlich `getStudentDutyOptions` (`params: []`, lesend, mit CSRF-Token) auf und gibt nur die Struktur aus: Top-Level-Typ bzw. Keys, Länge der Liste und die ersten 3 Einträge mit `id`/`label` im Klartext (Dienstbezeichnungen sind keine personenbezogenen Daten). Damit lässt sich die Antwortform für die Vorschlagsliste bestätigen.
- **Was tun mit dem Ergebnis:** die maskierte Ausgabe vor dem Weitergeben kurz durchsehen und dann in den Chat einfügen; daraus wird entschieden, ob und wie Klassendienste und Ferien in AbsenzDash übernommen werden.

## Netzwerk & Absicherung

### Accepted Risk: Klartext-HTTP zwischen Plugin und Backend (Audit-Finding H-2)

**Status (2026-09-14): akzeptiertes Risiko, kein offenes TODO.** Die Kommunikation zwischen dem
WordPress-Plugin und dem Backend läuft aktuell unverschlüsselt über HTTP — sowohl innerhalb des
Docker-Netzwerks `absenzflow-shared` als auch, je nach Aufstellung, über das Schul-Intranet zwischen
den zwei vorgelagerten Firewalls. Dies ist eine bewusste Entscheidung und keine offene Baustelle.

- **Begründung:** Der Aufwand für eine TLS-Terminierung (Reverse-Proxy-Sidecar, Zertifikatsverwaltung
  und -erneuerung, zusätzlicher Betriebsaufwand) steht im aktuellen Deployment-Kontext in keinem
  angemessenen Verhältnis zu den bereits vorhandenen kompensierenden Kontrollen.
- **Kompensierende Kontrollen:**
  - Zwei vorgelagerte Firewalls zwischen dem Backend und dem übrigen Netzwerk.
  - Seit dem H-4-Fix (siehe [deployment.md](deployment.md), Abschnitt "Netzwerk") ist der
    Backend-Port nicht mehr auf dem Docker-Host published — kein direkter Host-Zugriff von außen.
  - Kein Internet-Zugriff auf das Backend (siehe Abschnitt "Datenschutz & Betrieb" unten).
- **Trigger für Neubewertung:** Diese Einschätzung muss neu geprüft werden, sobald sich die
  Netzwerktopologie ändert — z.B. bei einem Umzug auf Cloud-Hosting, einem Multi-Tenant-Docker-Host
  (auf dem `absenzflow-shared` nicht mehr ausschließlich von vertrauenswürdigen Containern genutzt
  wird) oder einer sonstigen Aufweichung der beiden vorgelagerten Firewalls.
- Details siehe `Audit.md`, Finding H-2.
- **Update (2026-09-17):** Für die Produktions-Topologie (WordPress- und Backend-Host durch eine
  Firewall getrennt) terminiert seit diesem Datum ein `nginx-proxy` auf dem Backend-Host TLS für genau
  diesen Intranet-Hop (siehe [deployment.md](deployment.md), Abschnitt "TLS-Terminierung vor dem
  Backend") — der zuvor hier beschriebene Klartext-Transport über das Schul-Intranet entfällt damit für
  diese Aufstellung. Die formale Neubewertung/Teilschließung dieses Findings (Audit.md) steht noch aus
  und obliegt der Projektleitung.

### Secret-Rotation: `WORDPRESS_PROXY_SECRET`

Bei Verdacht auf Kompromittierung oder routinemäßig:

1. Neues Secret generieren: `openssl rand -hex 32`.
2. In `backend/.env` bei `WORDPRESS_PROXY_SECRET` eintragen.
3. Backend neu starten: `docker compose restart backend`.
4. Neues Secret im WP-Backend eintragen — entweder unter **Einstellungen → AbsenzDash** im
   Secret-Feld, oder (bevorzugt, seit der WordPress-Plugin-Härtung) über die versionierbare
   `wp-config.php`-Konstante `ABSENZDASH_SHARED_SECRET` (siehe unten).

Zwischen dem Backend-Neustart (Schritt 3) und der Aktualisierung auf der WP-Seite (Schritt 4) ist ein
kurzer Zeitraum mit fehlschlagenden Proxy-Requests normal, da beide Seiten für diesen Moment
unterschiedliche Secrets verwenden.

### Passwort-Rotation: `POSTGRES_PASSWORD`

`POSTGRES_PASSWORD` in `backend/.env` zu ändern reicht **allein nicht aus**: Das offizielle
Postgres-Image liest diese Variable nur beim allerersten Init eines leeren Datenverzeichnisses
(Docker-Volume). Bei einem bereits initialisierten Volume — also im Regelbetrieb praktisch immer —
muss das Passwort zusätzlich direkt in der laufenden Datenbank geändert werden:

1. Neues Passwort festlegen (z.B. wieder mit `openssl rand -hex 32`).
2. Passwort in der laufenden Datenbank setzen:
   ```bash
   docker exec -it absenzdash-db psql -U absenzdash -d absenzdash -c "ALTER USER absenzdash WITH PASSWORD '...'"
   ```
3. `POSTGRES_PASSWORD` **und** `DATABASE_URL` in `backend/.env` auf denselben neuen Wert
   aktualisieren — beide Werte müssen übereinstimmen. Ein Auseinanderlaufen der beiden ist in der
   Praxis eine häufige Fehlerquelle.
4. Backend neu starten: `docker compose restart backend`.

Wird nur `POSTGRES_PASSWORD` (oder nur `DATABASE_URL`) geändert, aber nicht Schritt 2 durchgeführt
bzw. beide Werte nicht synchron gehalten, startet das Backend nach dem Neustart wegen
Passwort-Mismatch nicht mehr.

### Netzwerk-Isolation von `absenzflow-shared` (Audit-Finding M-1)

Das externe Docker-Netzwerk `absenzflow-shared` sollte ausschließlich den WordPress-Container und
`absenzdash-backend` enthalten. Jeder weitere Container in diesem Netzwerk kann potenziell den
Backend-Port erreichen und — sofern er das `WORDPRESS_PROXY_SECRET` kennt oder errät — die
Rollen-/Auth-Header fälschen.

Dieses Netzwerk wird von einem separaten Projekt/Repo verwaltet (nicht Teil von AbsenzDash) — die
vollständige Kontrolle darüber liegt damit teilweise außerhalb dieses Repos. Die Betreiber des
Netzwerks sollten diesen Umstand kennen und `absenzflow-shared` entsprechend schlank halten. Details
siehe `Audit.md`, Finding M-1.

### Konfiguration per `wp-config.php`-Konstanten

Seit der WordPress-Plugin-Härtung lassen sich Backend-URL und Shared Secret alternativ zur
Eingabe über **Einstellungen → AbsenzDash** als Konstanten in `wp-config.php` setzen — das ist die
bevorzugte, versionierbare Konfigurationsmethode gegenüber der Eingabe in der WP-Datenbank
(analog zum bereits in [deployment.md](deployment.md) dokumentierten `ABSENZDASH_VITE_DEV_SERVER`-Muster
für die Frontend-Entwicklung):

```php
define( 'ABSENZDASH_BACKEND_URL', 'http://absenzdash-backend:8000' );
define( 'ABSENZDASH_SHARED_SECRET', 'DAS-ECHTE-SECRET-HIER' );
```

Ist eine der Konstanten gesetzt, wird auf der Einstellungsseite ein Hinweistext beim jeweiligen Feld
angezeigt, dass die Konstante aktuell greift. Das Feld selbst bleibt bewusst editierbar (kein
`readonly`/`disabled`) — ein Speichern der Einstellungsseite darf die DB-Option nicht versehentlich
leeren, da sie beim späteren Entfernen der Konstante wieder als Fallback dient. Solange die Konstante
gesetzt ist, hat sie in jedem Fall Vorrang vor dem gespeicherten Wert.

## Datenschutz & Betrieb

- Kein Internet-Zugriff auf das Backend — Kommunikation ausschließlich innerhalb des Schul-Intranets
  (siehe auch Abschnitt "Netzwerk & Absicherung" oben zum Accepted Risk bei unverschlüsseltem HTTP).
- Aufbewahrung der Daten mindestens bis Schuljahresende bzw. bis Schulabschluss des Schülers; danach Löschung/Archivierung möglich.
- Jede Änderung an Maßnahmen und Ausnahmen sowie jeder PDF-Export wird im Audit-Log protokolliert.
- Die Einführung der automatisierten Verarbeitung sollte organisatorisch (nicht technisch) in das Verfahrensverzeichnis der Schule (Art. 30 DSGVO) aufgenommen werden — Zuständigkeit liegt bei der Schulleitung (siehe [SL.md](SL.md)).
