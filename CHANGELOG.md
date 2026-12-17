# Changelog

Alle für Betrieb und Administration relevanten Änderungen an AbsenzDash. Versionen nach
[Semantic Versioning](https://semver.org/lang/de/); bis 1.0 sind auch in Minor-Versionen
inkompatible Änderungen möglich — sie stehen dann hier unter „Upgrade-Hinweise“.

Die Versionsnummer steht an drei Stellen und wird bei jedem Release gemeinsam angehoben:
`wordpress-plugin/absenzdash/absenzdash.php` (Plugin-Header und `ABSENZDASH_VERSION`),
`frontend/package.json` (+ `package-lock.json`) und `backend/app/main.py` (`FastAPI(version=…)`).

## [0.9.0] — 2026-12-17

Erstes Release. Vorabversion vor 1.0.

### Funktionsumfang

- **WebUntis-Sync:** Ein zentraler Service-Account holt Fehlzeiten, Klassenbucheinträge, Klassen,
  Abteilungen, Schuljahre und Klassendienste (Entschuldigungs-/Attestpflicht) in einstellbarem
  Intervall. Der Sync läuft im Hintergrund, kann im Dashboard manuell angestoßen werden und
  protokolliert jeden Lauf (Status, Phase, bereinigte Fehlermeldung).
- **Schüler-Stammdaten aus ASV-BW:** Import eines CSV-Exports (Spaltennamen konfigurierbar),
  Archivierung jeder importierten Datei, Klassenzugehörigkeit je Schuljahr.
- **Dashboard im Intranet-WordPress:** Einbindung per Shortcode `[absenzdash]`; Anmeldung und
  Rollen (Klassenlehrkraft, Bereichsleitung, Schulleitung) kommen aus WordPress, Bereiche 1:1 aus
  den WebUntis-Abteilungen. Übersicht mit Vergleichen je Bereich/Klasse, Schülerliste mit Filtern,
  Ampel-Badges und Trendpfeilen, Schüler-Detail mit Fehlzeiten, Klassenbuch, Maßnahmen, Ausnahmen
  und Benachrichtigungen; Schuljahr-Auswahl inkl. rückwirkendem Import vergangener Schuljahre.
- **Mehrstufige Eskalation:** Schwellwert-Regeln schulweit, je Abteilung oder je Klasse, mit
  E-Mail-Benachrichtigung der zuständigen Rollen bei jeder neu erreichten Stufe (anpassbare
  Mailvorlage). Maßnahmen (Gespräch, Nachsitzen, §90-Verfahren, Bußgeld …) setzen Zähler zurück,
  Ausnahmen (z. B. ärztliches Attest) schließen Schüler befristet oder dauerhaft aus.
- **Admin-Bereich für die Schulleitung:** Sync-Einstellungen, Entschuldigungsstatus,
  Maßnahmen-Katalog, Schwellwert-Regeln (mit Hinweis auf Klassen ohne Regel), welche
  Klassenbuch-Kategorien mitzählen (inkl. Einträgen ohne Kategorie), Klassendienste.
- **PDF-Export** der Schüler-Historie für offizielle Meldungen, mit Eintrag im Audit-Log.
- **Sicherheit:** Backend nur im Intranet, Zugriff ausschließlich über den WordPress-Proxy mit
  starkem Shared Secret (schwache Secrets werden beim Start abgelehnt), Audit-Log für Exporte und
  Kürzel-Übernahmen.

### Betrieb

- **Datenbank-Migrationen laufen beim Backend-Start automatisch.** Ein Postgres-Advisory-Lock
  verhindert parallele Migrationen, eine fehlgeschlagene Migration bricht den Start ab.
- **Halt vor Migrationen mit manuellem Vorbereitungsschritt:** Solche Migrationen sind im Code
  markiert. Der Start wendet alles bis davor an und bricht dann mit einer Anleitung im Log ab
  (`Migration angehalten: Revision …`). Nach dem Schritt bestätigt der Admin ausdrücklich mit
  `alembic -x bestaetigt=<rev> upgrade head`. Die Sperre gilt auch für ein manuelles
  `alembic upgrade`. Abschalten der Automatik mit `AUTO_MIGRATE=false` (dann nur Warnung im Log).
  Details: [docs/deployment.md](docs/deployment.md#datenbank-migrationen-automatisch-beim-start).

### Upgrade-Hinweise

- Bestehende Installationen (vor 0.9.0 ohne Versionsnummer): Code aktualisieren, Backend mit
  `docker compose -f backend/docker-compose.yml up -d --build` neu bauen — ein separates
  `alembic upgrade head` ist nicht mehr nötig. Danach im Log prüfen, dass
  `Datenbank-Schema ist aktuell` erscheint.
- Das Frontend-Bundle ist nicht im Repository: nach jedem Update `npm run build` in `frontend/`
  ausführen, sonst bleibt die Shortcode-Seite bei „Lade AbsenzDash…“ stehen.
- Installationsanleitung: [docs/ADMIN.md](docs/ADMIN.md), [docs/backend-setup.md](docs/backend-setup.md),
  [docs/deployment.md](docs/deployment.md).
