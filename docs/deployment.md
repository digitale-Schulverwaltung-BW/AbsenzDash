# AbsenzDash — Deployment & lokale Entwicklung

## Backend

Siehe [backend-setup.md](backend-setup.md).

### Datenbank-Migrationen (automatisch beim Start)

Beim Start wendet das Backend ausstehende Alembic-Migrationen selbst an (`backend/app/core/migrations.py`).
Ein `alembic upgrade head` nach einem Update ist also nicht mehr nötig — `docker compose up -d --build`
genügt. Im Log steht je Migration eine Zeile `Migration angewendet: <rev> (<beschreibung>)`, danach
`Datenbank-Schema ist aktuell (Revision …)`.

- **Gleichzeitige Starts:** Ein Postgres-Advisory-Lock sorgt dafür, dass nur ein Prozess migriert.
- **Fehlgeschlagene Migration:** Der Start bricht ab (`Migration fehlgeschlagen: …` im Log). Jede Revision
  läuft in einer eigenen Transaktion: bereits erfolgreiche bleiben angewendet, die fehlerhafte wird
  zurückgerollt. Wegen `restart: unless-stopped` startet Docker den Container immer wieder neu, die
  Meldung wiederholt sich dann im Log (`docker compose logs backend`), bis die Ursache behoben ist.
- **Leere Datenbank** (Neuinstallation): alle Migrationen werden bis zum aktuellen Stand angewendet,
  auch markierte (siehe unten) — ohne Daten gibt es nichts vorzubereiten.
- **Tabellen vorhanden, aber keine Alembic-Revision:** Abbruch mit Hinweis — hier muss ein Admin den Stand
  prüfen und mit `alembic stamp <rev>` setzen.
- **Abschalten:** `AUTO_MIGRATE=false` in `backend/.env`. Dann migriert das Backend nicht und schreibt bei
  ausstehenden Migrationen nur eine `WARNING`-Zeile ins Log; angewendet wird von Hand mit
  `docker compose -f backend/docker-compose.yml run --rm backend alembic upgrade head`.

#### Migrationen mit manuellem Vorbereitungsschritt

Manche Migrationen verlangen, dass vorher jemand etwas von Hand erledigt (z.B. Daten sichern, die die
Migration verwirft). Solche Revisionen sind im Code markiert (`REQUIRES_MANUAL_STEP`) und werden **nie
ohne ausdrückliche Bestätigung** angewendet:

1. Der Start wendet alle Migrationen **bis vor** die markierte an und bricht dann ab. Im Log steht
   `Migration angehalten: Revision <rev> …`, darunter die Anleitung für den manuellen Schritt und der
   Befehl zum Weitermachen.
2. Den Schritt aus der Anleitung ausführen.
3. Bestätigen und weitermigrieren — die Revisions-ID muss ausdrücklich genannt werden:

   ```bash
   docker compose -f backend/docker-compose.yml run --rm backend alembic -x bestaetigt=<rev> upgrade head
   ```

   Stehen mehrere markierte Revisionen an, hält auch dieser Befehl an der nächsten unbestätigten an
   (dann deren Schritt erledigen und mit `-x bestaetigt=<rev1>,<rev2>` erneut aufrufen).
4. Backend wieder starten: `docker compose -f backend/docker-compose.yml up -d`.

Die Sperre sitzt in `backend/alembic/env.py` und gilt damit für **jedes** `alembic upgrade`, nicht nur
für den automatischen Start: ein gewohnheitsmäßiges `alembic upgrade head` oder `AUTO_MIGRATE=false`
umgeht sie nicht. Ein manuelles `alembic upgrade`, das auf eine unbestätigte markierte Revision trifft,
wendet gar nichts an. `downgrade`, `stamp` und `--sql` (Offline-Skript) prüft die Sperre nicht.

**Derzeit markiert:** `b8e759ca46a8` (Bundle D, siehe unten: Bereichsleiter-Zuordnungen vorher notieren).
Installationen, die diese Migration bereits haben, merken davon nichts.

Hinweis: Der unten beschriebene Fehlzeit-Reset (`TRUNCATE fehlzeit`) hing nicht an einer Migration,
sondern an Änderungen im Sync-Code; die automatische Migration kann ihn weder erkennen noch erzwingen.

### Fehlzeit-Daten manuell zurücksetzen

Gelegentlich ist es nötig, den Inhalt der `fehlzeit`-Tabelle manuell zu leeren — z.B. um nach der
Behebung eines Datenkorrektheits-Bugs im Sync (wie der Ganztages-Merge-Fix vom 2026-07-28,
siehe `docs/superpowers/specs/2026-07-28-fehltag-merge-fix-design.md`) fehlerhaft synchronisierte
Altdaten zu entfernen, bevor der nächste Sync sie korrekt neu einliest.

**2026-08-03:** Drei weitere Sync-Fixes (TECH-SPEC.md Abschnitt 1.2, Nachträge 2–4) verändern,
welche WebUntis-Zeilen überhaupt als Fehlzeit gelten bzw. wie sie zu `tag`/`stunde` gruppiert
werden — auf dem Dev-System sank die Zeilenzahl dadurch von 278.993 auf 28.979. **Vor dem
Deployment dieser Commits auf Prod muss derselbe Reset (`TRUNCATE fehlzeit` + `letzter_sync_am`
zurücksetzen, siehe unten) einmalig durchgeführt werden**, sonst bleiben die alten, stark
überzählten Fehlzeiten dort stehen und verzerren Dashboard-Kennzahlen und
Schwellwert-Eskalationen weiter.

**Wichtig:** Dabei dürfen nicht nur die `fehlzeit`-Zeilen gelöscht werden — `einstellung.letzter_sync_am`
muss im selben Zug auf `NULL` zurückgesetzt werden. Der Grund: `sync_orchestrator._fehlzeiten_zeitraum`
wählt den Start des Sync-Zeitraums als `letzter_sync_am - 1 Tag`, sofern `letzter_sync_am` gesetzt ist,
und fällt nur bei `NULL` auf `einstellung.schuljahr_start_cache` zurück. Wird also nur die Tabelle
geleert, aber `letzter_sync_am` nicht zurückgesetzt, holt der nächste Sync nur die letzten ein bis zwei
Tage aus WebUntis nach — der Rest des Schuljahres fehlt danach stillschweigend, ohne Fehlermeldung.

Beide Schritte gemeinsam ausführen:

```bash
docker exec absenzdash-db psql -U absenzdash -d absenzdash -c "TRUNCATE fehlzeit;"
docker exec absenzdash-db psql -U absenzdash -d absenzdash -c "UPDATE einstellung SET letzter_sync_am = NULL;"
```

Danach holt der nächste geplante oder manuell ausgelöste Sync (`POST /admin/sync-now`) den vollständigen
Zeitraum ab `einstellung.schuljahr_start_cache` erneut ab.

### Bundle D: Bereichsleiter-Zuordnungen nach der Migration neu erfassen

Die Bundle-D-Migration (`docs/superpowers/specs/2026-08-05-bundle-d-bereiche-entschlacken-design.md`)
leert dabei absichtlich die Tabellen `bereich`, `bereich_klasse` und `nutzer_bereich`. Die Bereiche
selbst füllen sich beim nächsten WebUntis-Sync automatisch wieder (1:1 aus den WebUntis-Abteilungen
abgeleitet, `webuntis_bereich_sync.sync_bereiche`) — die zuvor auf der WP-Backend-Seite
**Einstellungen → AbsenzDash-Bereiche** gepflegten Bereichsleiter-Zuordnungen (`nutzer_bereich`)
werden dabei jedoch **nicht** wiederhergestellt. Nach dem Deployment dieser Migration müssen alle
Bereichsleiter dort einmalig manuell neu zugewiesen werden. Die Migration ist deshalb als „manueller
Schritt“ markiert: der Backend-Start hält davor an und nennt eine SQL-Abfrage, mit der man die
bisherigen Zuordnungen vorher notiert (siehe oben, „Migrationen mit manuellem Vorbereitungsschritt“).

### Default-Schwellwert-Regeln und Maßnahmen-Katalog

Migration `ecbb0df17a38` seedet beim Migrieren (idempotent, `ON CONFLICT`/`NOT EXISTS`-
guarded) zwei produktiv benötigte Grunddaten, ohne die das Dashboard sonst dauerhaft nutzlos bliebe:

- **Default-Maßnahmen-Katalog** aus SPECS.md Abschnitt 4 (Gespräch, Elterngespräch, Nachsitzen,
  4h Nachsitzen, Schulverweis, Bußgeld, Zwangsgeld). War bereits einmal in einer früheren Migration
  (`00e96fea061a`) geseedet worden, die Zeilen wurden aber in mindestens einer Umgebung wieder gelöscht
  (z.B. durch einen DB-Reset ohne Reseed) — Alembic führt eine bereits angewendete Migration nicht erneut
  aus, daher die neue, idempotente Nachhol-Migration.
- **Je eine schulweite Schwellwert-Regel für `fehlzeiten` und `klassenbuch`**, jeweils mit drei Stufen:
  - Fehlzeiten: Stufe 1 ab 4 Fehltagen (Klassenlehrkraft), Stufe 2 ab 8 (+ Bereichsleiter), Stufe 3 ab 12
    (+ Schulleitung); zählt alle Fehltage (`fehlzeiten_filter = 'alle'`, nicht nur unentschuldigte).
  - Klassenbuch: Stufe 1 ab 3 Einträgen, Stufe 2 ab 6, Stufe 3 ab 9, gleiche Rollen-Eskalation.

  **Ohne mindestens eine Regel wird für keinen Schüler jemals ein `schueler_zaehlerstand` angelegt**
  (`pruefe_schwellwerte` in `eskalations_pruefung.py` überspringt Schüler ohne auflösbare Regel komplett) —
  Übersicht und Schüler-Detail zeigen dann bei jedem Schüler dauerhaft „–“ als Zählerstand, unabhängig
  davon, wie viele Fehlzeiten/Klassenbucheinträge tatsächlich vorliegen. Nach dem Seed-Migration-Lauf
  einmal `POST /admin/sync-now` (oder auf den nächsten geplanten Sync warten) auslösen, damit die
  Zählerstände für bereits vorhandene Altdaten nachberechnet werden.

  Diese Werte sind ein **Startpunkt**, keine endgültige Schul-Policy — sobald die Admin-Oberfläche für
  Schwellwert-Regeln gebaut ist (siehe ROADMAP.md, Punkt "Admin-Bereich"), können/sollen sie dort von der
  Schulleitung angepasst werden (`GET`/`PUT /admin/threshold-rules`, bereits seit Plan 6 vorhanden).

## WordPress-Plugin (Mini-Proxy & Shortcode)

Voraussetzung: eine laufende WordPress-Instanz mit einer `docker-compose.yml`, die Plugin-Verzeichnisse
per Volume nach `wp-content/plugins/` mountet (Beispiel, analog zu den Schwesterprojekten
AbsenzFlow/Ondisos):

```yaml
services:
  wordpress:
    volumes:
      - ../AbsenzDash/wordpress-plugin/absenzdash:/var/www/html/wp-content/plugins/absenzdash
```

Danach in WP-Admin:

1. Plugin "AbsenzDash" unter **Plugins** aktivieren.
2. Unter **Einstellungen → Permalinks** eine nicht-"Einfach"-Struktur wählen (z.B. "Beitragsname"),
   sonst funktionieren `/wp-json/...`-URLs nicht.
3. Unter **Einstellungen → AbsenzDash** die Backend-URL (z.B. `http://absenzdash-backend:8000`,
   erreichbar über das gemeinsame `absenzflow-shared`-Docker-Netzwerk) und das Shared Secret
   eintragen — das Secret muss exakt `WORDPRESS_PROXY_SECRET` aus `backend/.env` entsprechen. Der
   Button "Test-E-Mail senden" auf derselben Seite verschickt darüber eine Test-Mail an die
   Adresse des eingeloggten WP-Nutzers und prüft damit die SMTP-Konfiguration (`SMTP_*` in
   `backend/.env`), unabhängig von der eigentlichen Eskalations-Engine.
4. Rollen-Zuweisung & Bereichsdefinition konfigurieren (siehe Abschnitt unten).
5. Voraussetzung: `npm run build` in `frontend/` mindestens einmal ausgeführt haben — das Build-Ergebnis
   (`wordpress-plugin/absenzdash/assets/spa/`) ist gitignored und existiert bei einem frischen Checkout
   nicht. Danach eine Seite mit dem Shortcode `[absenzdash]` anlegen und aufrufen: das Landing-Dashboard
   mit den Kennzahlen sollte erscheinen — das bestätigt die gesamte Proxy-Kette (WP-Auth → Backend →
   SPA-Rendering).

### Rollen-Zuweisung & Bereichsdefinition

Seit Plan 11 (`docs/superpowers/plans/2026-07-29-wordpress-plugin-rollen-bereiche.md`) ersetzen zwei
dedizierte Admin-Seiten die vorherigen Profilfelder:

- **Einstellungen → AbsenzDash-Rollen**: Rolle (Klassenlehrkraft/Bereichsleiter/Schulleitung) und
  WebUntis-Kürzel je Nutzer, als Listenansicht statt Einzel-Profilbearbeitung. Die Kürzelliste wird
  live aus WebUntis geladen (`GET /admin/webuntis-teachers`) — Backend muss dafür erreichbar sein.
  Ein in VertretungsFlow hinterlegtes Kürzel wird nur vorausgewählt, wenn es eindeutig und noch frei
  ist (Details: [SL.md](SL.md), Abschnitt „Rollen-Zuweisung“).
- **Einstellungen → AbsenzDash-Bereiche**: Bereiche anlegen, Klassen zuordnen, Bereichsleiter
  zuweisen. Der Button "Aus WebUntis-Abteilungen vorbefüllen" schlägt einen Bereich pro
  WebUntis-Abteilung vor (reiner Formular-Vorschlag, keine laufende Synchronisation).

Beide Seiten sind nur für WP-Administratoren (`manage_options`) sichtbar und benötigen eine
funktionierende Backend-Verbindung (Options-Seite, siehe oben).

**Kein Self-Lockout mehr:** Der Proxy erkennt WP-Administratoren (`manage_options`) und schickt für
alle `/admin/*`-Aufrufe (Bereiche, Rollen, Schwellwert-Regeln, Maßnahmen-Katalog, Sync-Einstellungen)
immer die Rolle `schulleitung` ans Backend, unabhängig davon, was in `absenzdash_role` gespeichert
ist — auch wenn dort noch nichts oder eine andere Rolle (z. B. `bereichsleiter` zu Vorschauzwecken)
hinterlegt ist. Ein Administrator kann sich damit weder direkt nach der Installation noch durch
Selbstzuweisung einer anderen Rolle aus den AbsenzDash-Einstellungsseiten aussperren. Für alle
übrigen (nicht-`/admin/*`) Aufrufe — also den eigentlichen Dashboard-Zugriff über das Shortcode-SPA —
gilt weiterhin die tatsächlich zugewiesene `absenzdash_role`; Nutzer ohne `manage_options` benötigen
dafür nach wie vor eine echte Rollenzuweisung auf der AbsenzDash-Rollen-Seite, sonst bricht der Proxy
mit HTTP 400 ("Keine Rolle zugewiesen") ab.

## Frontend (React/TS-SPA)

Voraussetzung: Node.js ≥ 22.12 (getestet mit v26) und npm. Seit dem Vite-8-/Vitest-5-Upgrade
(Security-Fix für nanoid/react-router/vite/vitest, September 2026) ist Node 18 nicht mehr
ausreichend — `npm run build`/`npm test` benötigen mindestens Node 20.19 (Vite) bzw. 22.12 (Vitest).

**Produktions-Build** (schreibt direkt nach `wordpress-plugin/absenzdash/assets/spa/`):

```bash
cd frontend
npm install
npm run build
```

**Lokale Entwicklung mit Hot-Module-Reload** gegen die echte WordPress-Instanz (Nonce/Session/Backend-Daten
sind sonst nicht nutzbar, siehe TECH-SPEC.md §3):

1. In `wp-config.php` der WordPress-Instanz eine Konstante setzen, die auf den laufenden Vite-Dev-Server zeigt:
   ```php
   define( 'ABSENZDASH_VITE_DEV_SERVER', 'http://localhost:5173' );
   ```
2. Den Vite-Dev-Server starten: `cd frontend && npm run dev`
3. Die Seite mit dem `[absenzdash]`-Shortcode im Browser öffnen — das Plugin lädt jetzt das Vite-Dev-Server-Skript
   statt der gebauten Dateien; Änderungen am Code werden per HMR live übernommen.
4. Die Konstante vor jedem Produktions-Deployment wieder entfernen bzw. auskommentieren.

Ohne WordPress-Einbindung kann `npm run dev` auch standalone geöffnet werden (`http://localhost:5173`) für
schnelle UI-Iteration ohne echte Backend-Daten (siehe `frontend/index.html`).

### Bekannte Einschränkung: Deep Links auf /schueler und /schueler/:id

Die SPA nutzt `BrowserRouter` (siehe `frontend/src/main.tsx`), matcht also echte Pfade wie
`/absenzdash/schueler/7` gegen `location.pathname`. In-App-Navigation über `<Link to="/schueler/:id">`
(Schülerliste → Schüler-Detail) funktioniert problemlos, weil dabei nie ein echter Page-Load ausgelöst
wird. Ein Lesezeichen, ein Browser-Reload auf der Detailseite oder ein weitergegebener Link auf
`/schueler` bzw. `/schueler/:id` gehen dagegen direkt an WordPress — dafür existiert aktuell keine
Rewrite-Regel, die WordPress-Instanz liefert also ein 404 statt die SPA zu laden.

Noch offen, vor einer Nutzung außerhalb der In-App-Navigation zu klären: entweder eine WordPress-
Rewrite-Regel für diese SPA-internen Pfade ergänzen, oder von `BrowserRouter` auf `HashRouter`
umstellen (dann laufen alle SPA-Routen unter einem einzigen WordPress-Pfad mit `#`-Fragment, das der
Server nie sieht).

## Netzwerk

Das Backend tritt dem externen Docker-Netzwerk `absenzflow-shared` bei (siehe
`backend/docker-compose.yml`), damit der WordPress-Container es unter dem Service-/Containernamen
`absenzdash-backend` erreicht. Das Netzwerk wird von der WordPress-Staging-`docker-compose.yml`
erzeugt; falls das Backend zuerst gestartet wird, einmalig `docker network create
absenzflow-shared` ausführen.

Die Kommunikation zwischen Plugin und Backend läuft dabei weiterhin über unverschlüsseltes HTTP
(netzwerk-intern, `http://absenzdash-backend:8000` in der obigen Plugin-Konfiguration bleibt
technisch korrekt) — das ist ein bewusst akzeptiertes Risiko, kein offener Punkt; Details siehe
[ADMIN.md](ADMIN.md), Abschnitt "Netzwerk & Absicherung".

Seit der Security-Remediation ist der Backend-Port **nicht mehr** auf dem Docker-Host published
(`ports:` wurde aus `backend/docker-compose.yml` entfernt) — das Backend ist ausschließlich über das
`absenzflow-shared`-Netzwerk unter dem Service-/Containernamen `absenzdash-backend` erreichbar, ein
`curl localhost:8000` auf dem Host schlägt absichtlich fehl. Außerdem müssen die sicherheitsrelevanten
`.env`-Werte — insbesondere `WORDPRESS_PROXY_SECRET` und `POSTGRES_PASSWORD` — jetzt zwingend gesetzt
sein: Der Container startet sonst nicht mehr (Fail-Fast durch `${VAR:?...}`-Syntax in der
Compose-Datei bzw. den Pydantic-Validator in `backend/app/core/config.py`), statt stillschweigend mit
unsicheren Platzhaltern hochzufahren.

### TLS-Terminierung vor dem Backend (Produktions-Topologie)

Im Produktivbetrieb laufen WordPress und AbsenzDash-Backend auf getrennten Netzsegmenten, dazwischen
liegt eine Firewall: `intranet.hhs.karlsruhe.de` (WordPress, öffentlich) → Firewall →
`verwaltung-absenzdash.hhs.karlsruhe.de` (Backend-Segment). Diese zweite Domain löst auf eine
RFC1918-Adresse auf und ist ausschließlich vom WordPress-Webserver aus erreichbar. `absenzflow-shared`
(ein einzelnes Docker-Bridge-Netzwerk) kann diesen Host-/Segment-Sprung nicht abbilden — dafür
terminiert ein separat betriebener `nginx-proxy` auf dem Backend-Host TLS (Wildcard-Zertifikat für
`*.hhs.karlsruhe.de`) und reicht die Verbindung intern an `absenzdash-backend:8000` weiter. Das ersetzt
für diese Strecke den bislang als Accepted Risk (H-2, siehe [ADMIN.md](ADMIN.md)) dokumentierten
Klartext-HTTP-Transport durch TLS; die WordPress-Options-Seite bzw. `ABSENZDASH_BACKEND_URL` zeigt in
dieser Topologie auf `https://verwaltung-absenzdash.hhs.karlsruhe.de` statt auf den Containernamen.

Dazu tritt das Backend zusätzlich dem externen Docker-Netzwerk `absenzdash-proxy` bei (siehe
`backend/docker-compose.yml`) — getrennt von `absenzflow-shared`, weil letzteres vom
Schwesterprojekt verwaltet wird. Einmalig auf dem Backend-Host anlegen, falls noch nicht vorhanden:

```bash
docker network create absenzdash-proxy
```

Der `nginx-proxy`-Dienst (eigenes, nicht in diesem Repo verwaltetes Compose-Projekt) muss demselben
Netzwerk beitreten und im vHost auf den tatsächlichen Containernamen/Port zeigen:

```yaml
services:
  nginx:
    networks:
      - proxy-net
      - absenzdash-proxy

networks:
  absenzdash-proxy:
    external: true
```

```nginx
server {
    listen 443 ssl;
    server_name verwaltung-absenzdash.hhs.karlsruhe.de;

    include /etc/nginx/conf.d/ssl_params.conf;

    # 127.0.0.11 ist Docker's eingebauter DNS-Server, in jedem Container auf einem
    # user-defined Netzwerk erreichbar. Ohne diese resolver+$variable-Kombination
    # loest nginx den Hostnamen nur EINMAL beim Start auf ("proxy_pass http://absenzdash-backend:8000"
    # mit festem Hostnamen) - ist die Docker-DNS-Aufloesung in diesem Moment noch nicht bereit
    # (z.B. direkt nach dem Erstellen des Netzwerks/Containers), scheitert der Start komplett
    # ("host not found in upstream"), obwohl ein spaeterer "nginx -t" klaglos durchlaeuft.
    # Mit der Variable wird pro Request neu aufgeloest - robust gegen Start-Reihenfolge und
    # gegen IP-Wechsel bei einem Neustart des Backend-Containers.
    resolver 127.0.0.11 valid=10s;

    location / {
        set $backend_upstream absenzdash-backend:8000;
        proxy_pass http://$backend_upstream;

        proxy_set_header Host              $host;
        proxy_set_header X-Real-IP         $remote_addr;
        proxy_set_header X-Forwarded-For   $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

Empfehlenswert als zusätzliche Tiefenverteidigung (das Backend authentifiziert Aufrufer nur über ein
statisches Shared Secret, siehe `backend/app/api/deps.py`): im nginx-vHost per `allow`/`deny` nur die
IP des WordPress-Hosts zulassen, statt sich allein auf Firewall und private DNS-Auflösung zu verlassen.

**Troubleshooting: `docker compose up -d` reicht nach einer Config-Änderung oft nicht.** Sowohl bei
`backend/docker-compose.yml` (neues Netzwerk) als auch bei der nginx-vHost-Datei (bind-gemountet) hat
sich gezeigt: Compose erkennt reine *Inhaltsänderungen* an bind-gemounteten Dateien nicht als Grund
für eine Neuerstellung — nur Änderungen an der Service-Definition selbst (Image, Netzwerke,
Volumes-Liste, Umgebungsvariablen in der Compose-Datei) lösen das aus. Ein bereits laufender
Container bekommt eine geänderte `.conf`/`.env`-Datei über den Bind-Mount zwar sofort zu sehen, liest
sie aber nicht automatisch neu ein — `nginx -t`/`nginx -T` täuschen hier, da sie bei jedem Aufruf einen
neuen, temporären Prozess starten, der frisch von der Platte liest, während der eigentlich laufende
Master-Prozess weiter mit dem alten Stand arbeitet. Nach jeder Config-Änderung im laufenden Betrieb
sicherheitshalber explizit erzwingen:

```bash
docker compose up -d --force-recreate
```

(bei nginx alternativ ein gezieltes `docker exec nginx-proxy nginx -s reload`, sobald sichergestellt
ist, dass die neue Config auch tatsächlich fehlerfrei ist).
