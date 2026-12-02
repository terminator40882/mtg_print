# MTG Print Studio

Web-Tool zum Erstellen, Kalibrieren und Drucken von Magic-the-Gathering-Proxy-Bögen
auf **DIN A4** (3 × 3 Karten pro Seite) – optimiert für den **Canon PIXMA G650**
mit **Photo Paper Plus Glossy II** und hoher Druckqualität.

- Karten in **Originalgröße 63 × 88 mm**, lückenlos aneinander: **8 Schnitte pro Bogen**
  (4 senkrecht, 4 waagerecht) ergeben 9 fertige Karten.
- Das Padding (Bleed) der MPC-Fill-Bilder wird zwischen den Karten exakt an der
  Schnittlinie abgeschnitten und **nur an den Außenkanten** stehen gelassen – kleine
  Ungenauigkeiten beim äußeren Schnitt erzeugen so keinen weißen Blitzer.
- Druck **treiberlos** (IPP Everywhere / AirPrint) direkt aus der Web-Oberfläche,
  Drucker-IPs kommen aus der `.env`. Zwei Drucker: **Inkjet** (Canon G650, normales Drucken)
  und **Laserdrucker** (Folieren) – umschaltbar oben in der Navbar.
- Eingebaute **Kalibrierung** (Versatz + Maßstab je Achse) mit Messseite und Probeschnitt.

## Schnellstart

```bash
cp .env.example .env        # PRINTER_IP (Inkjet) und LASER_PRINTER_IP eintragen (feste IPs im Router vergeben)
docker compose up -d --build
```

Danach **http://localhost:8087** öffnen (bzw. `http://<server-ip>:8087`).

Alle Daten (Kartenbilder, Projekte, Kalibrierung, erzeugte PDFs) liegen in `./data`.

## Aufbau

```
docker-compose.yml     # startet alles, baut ./app
.env.example           # Drucker-IP & Druckoptionen
app/
  Dockerfile           # Python + CUPS + cups-filters (PDF -> Raster für den Drucker)
  entrypoint.sh        # startet CUPS und die Web-App
  mtgprint/            # FastAPI-Backend + Web-Oberfläche (static/)
  tests/               # pytest
```

Im Container läuft ein lokales CUPS. Beim Start wird für jeden konfigurierten Drucker automatisch
eine treiberlose Queue angelegt (`lpadmin -m everywhere` gegen `ipp://<IP>:631/ipp/print`).
CUPS liest dabei alle Fähigkeiten des Druckers aus (Papiertypen, Qualität, Zufuhr).
Ist der Drucker beim Start aus, versucht die App es im Hintergrund regelmäßig erneut
(oder Button *Drucker → Queue neu einrichten*).

## Konfiguration (`.env`)

| Variable | Standard | Bedeutung |
|---|---|---|
| `PRINTER_IP` | `192.168.1.130` | IP des Inkjet (G650) |
| `PRINTER_URI` | – | optional komplette URI, überschreibt `PRINTER_IP` |
| `LASER_PRINTER_IP` | `192.168.2.51` | IP des Laserdruckers (Folieren) |
| `LASER_PRINTER_URI` | – | optional komplette URI, überschreibt `LASER_PRINTER_IP` |
| `LASER_PRINTER_QUEUE` | `Laserdrucker` | Name der CUPS-Queue des Laserdruckers |
| `LASER_PRINT_MEDIA_TYPE` / `_QUALITY` / `_INPUT_SLOT` | `auto` / `high` / `auto` | wie unten, für den Laserdrucker (`auto` = Papiertyp des Druckers bleibt) |
| `LASER_PRINT_COLOR` | `gray` | `gray` = Laserdrucker druckt nur Schwarz/Graustufen, **kein Farbtoner** (ColorModel Grau + `print-color-mode=monochrome`, im Druckdialog gesperrt); `color` = Farbe erlauben |
| `APP_PORT` | `8087` | Port der Web-Oberfläche |
| `PRINT_MEDIA_TYPE` | `auto` | `auto` wählt Glossy II bzw. „Photographic Glossy“ aus den vom Drucker gemeldeten Typen; alternativ exakter Wert (z.B. `photographic-high-gloss`) |
| `PRINT_QUALITY` | `high` | `high` / `normal` / `draft` |
| `PRINT_INPUT_SLOT` | `auto` | Papierzufuhr, `auto` = Druckerstandard |
| `PRINTER_QUEUE` | `Canon_G650` | Name der CUPS-Queue des Inkjet |

Alle Druckoptionen lassen sich zusätzlich in der Oberfläche unter **Drucker** überschreiben
(je Drucker getrennt gespeichert); dort werden auch die tatsächlich vom Drucker gemeldeten
Papiertypen angezeigt.

## Navbar: Druckmodus und Abstand

**Druckmodus – Normal / Folieren:** *Normal* druckt auf dem **Inkjet**, *Folieren* auf dem
**Laserdrucker**. Der Modus bestimmt überall, welcher Drucker benutzt wird: Druckdialog,
Kalibrierseite, Probeschnitt, Reiter *Drucker* (Status, Optionen, Aufträge, Diagnose) und
Reiter *Kalibrierung*. Jeder Drucker hat **eigene Kalibrierprofile** und ein eigenes aktives
Profil – den Laserdrucker also genauso kalibrieren wie den Inkjet (im Modus *Folieren*).
Im Folieren-Modus ist der Umschalter gelb und die Navbar gelb unterstrichen.

**Abstand – Nahtlos / Maximaler Abstand / Schmal:** gilt **global für alle Projekte**
(Vorschau, PDF, Druck, Probeschnitt).

- *Nahtlos*: Karten stoßen aneinander (A4: 8 Schnitte).
- *Maximaler Abstand*: Das Blatt wird in Spalten × Zeilen **gleich große Felder** geteilt, jede
  Karte sitzt mittig in ihrem Feld – schneidet man das Blatt gleichmäßig, hat jede Karte rundum
  gleich viel Platz. A4 3 × 3: Felder 70 × 99 mm, zwischen den Karten 7 / 11 mm, zum Blattrand
  3,5 / 5,5 mm. Die Kartenzahl pro Seite bleibt gleich.
- *Schmal*: Nur **0,4 mm Bleed** pro Seite (auch an den Außenkanten), **2,4 mm** waagerecht
  (1,6 mm weiß zwischen den Bildern) und **9,6 mm** senkrecht zwischen den Karten, **3 × 3 Karten**
  auf A4. Das Raster sitzt 0,4 mm über der senkrechten Mitte (6,5 mm Rand oben, 7,3 mm unten).
  Der Bleed läuft **um die runden Kartenecken herum**: Bild samt Bleed hat abgerundete Ecken mit
  3,4 mm Radius (Kartenecke 3 mm + 0,4 mm Bleed, konzentrisch). Schnittmarken werden in diesem
  Modus nicht gedruckt (die Projekt-Einstellung bleibt für die anderen Modi erhalten).
  Der im Projekt eingestellte Außen-Bleed bleibt gespeichert und gilt in den anderen Modi wieder.

Hinweis: Bei „Maximaler Abstand“ liegen die Karten auf A4 seitlich nur 3,5 mm vom Blattrand.
Der Inkjet schafft das (3,4 mm), beim Laserdrucker (≈ 4,2 mm Rand) warnt der Editor, dass die
Karten in den nicht bedruckbaren Rand reichen.

## Farbprofile pro Drucker

Unter *Drucker → Farbprofile* (linke Spalte, unter Tinte/Toner) legst du je Drucker beliebig viele
**Farbprofile** an, z.B. „Glossy“ und „Holo-Papier“, und wählst das **aktive Profil**. Es gilt für alle
Drucke auf diesem Drucker; im Druckdialog lässt sich pro Auftrag ein anderes Profil wählen.
„Original“ (keine Anpassung) ist fest eingebaut. Gespeichert in `settings.json`
(`color_profiles`, `active_color_profile`, auch im Konfig-Export).

Regler je Profil:

| Gruppe | Regler | Wirkung |
|---|---|---|
| Tiefen & Sättigung | **Tiefen** (−50 … +100 %) | nur Dunkles wird dunkler, Helles bleibt fast unverändert – z.B. Text auf Holo-/Foilpapier |
| | **Sättigung** (−100 … +100 %) | kräftigere Farben, ohne das Bild dunkler zu machen |
| Stärke | Cyan, Magenta, Gelb, Schwarz (−50 … +100 %) | einzelne Farbbestandteile, wirkt vor allem auf helle/mittlere Töne |
| Kontrast | Kontrast Farbe, Kontrast Schwarz (−100 … +100 %) | S-Kurve um 50 %: Helles heller, Dunkles dunkler |

Papierweiß und volles Schwarz bleiben immer unverändert. Die Anpassung wird beim Drucken auf die
Kartenbilder angewendet – der Drucker bekommt ein normales Farbbild (treiberlose IPP-Drucker bieten
keine Optionen für Tintenmenge/Intensität). Beim **Laserdrucker** (nur Schwarz) gibt es nur Tiefen,
Schwarz und Kontrast Schwarz.

**Live-Vorschau:** aktualisiert sich schon während des Ziehens, pixelgenau wie der Druck (gleiches
Ausgangsbild, gleiche Formel in `static/color.js`, per Test abgesichert). Farbtafel oder Karte des
Projekts, *Vorher (halten)* zeigt das Original, Doppelklick auf einen Regler setzt ihn auf 0.

### Testblatt A6 (z.B. für Holo-/Foilpapier)

*Testblatt erstellen…* druckt ein A6-Blatt (105 × 148 mm, mit Rand) – A6 gibt es **nur hier**, nicht
als Papier im Kartenlayout. Darauf:

- **Keile ohne Anpassung** für K, C, M, Y, R, G, B in 10-%-Stufen: wo verschwinden helle Töne auf dem
  Papier, wo laufen dunkle zu?
- **3 × 3 Varianten** eines Kartenausschnitts in **Originalgröße** (Textfeld, Artwork oder Mitte).
  Zwei Regler werden variiert (Standard: Zeilen A–C = Tiefen 0/40/80, Spalten 1–3 = Sättigung 0/30/60),
  alle anderen kommen aus dem gewählten Basisprofil. Jede Variante trägt einen Code wie „B2“.
- Kopfzeile mit Bezeichnung, Papiertyp, Qualität und Basisprofil.

Pro Blatt wählbar sind außerdem **Papiertyp und Qualität** des Druckers. Der Papiertyp bestimmt, wie
viel Tinte der Drucker aufträgt – der einzige echte „mehr Tinte“-Hebel ohne Canon-Treiber.

So holst du aus 4 A6-Blättern das Meiste heraus:

1. Blatt 1 grob drucken, besten Code notieren.
2. Im Dialog *Verfeinern um Variante* den Code eingeben: Mitte = Gewinner, Schritt halbiert → Blatt 2.
3. Auf Blatt 3/4 z.B. einen anderen Papiertyp gegen den bisherigen Gewinner testen.
4. *Testergebnis übernehmen* (Code eingeben) setzt die Regler, dann *Profil speichern* bzw.
   *Als neues Profil…*.

### API

```bash
curl -X POST http://localhost:8087/api/printer/color/profiles -H 'Content-Type: application/json' \
     -d '{"printer": "inkjet", "name": "Holo-Papier", "color": {"shadows": 40, "saturation": 30}}'
```

- `GET /api/printer/color?printer=inkjet` – Profile, aktives Profil, Regler-Definitionen, letzter Test
- `POST /api/printer/color/profiles`, `PUT|DELETE /api/printer/color/profiles/<id>` (`name`, `color`, `merge`)
- `POST /api/printer/color/active` `{"printer": "inkjet", "profile_id": "<id>"}`
- `POST /api/printer/color` – Werte des aktiven Profils setzen (bei „Original“ entsteht ein neues Profil)
- `POST /api/printer/color/test` – Testblatt (`card`, `crop`, `base_profile_id`, `rows`/`cols` mit
  `param`/`center`/`step`, `options`, `title`, `action`: `pdf`|`print`)
- `GET /api/printer/color/source` / `GET /api/printer/color/preview` – Vorschaubilder
- Projekt-PDF/Druck: `"color_profile_id": "<id>"` wählt ein Profil, `"color_adjust": false` schaltet ab

Werte: `shadows`, `saturation`, `cyan`, `magenta`, `yellow`, `black`, `contrast_color`, `contrast_black`.

## Konfiguration exportieren / als Standard hinterlegen

*Einstellungen → Konfiguration exportieren* zeigt die komplette in der Oberfläche gemachte
Konfiguration als JSON (Standard-Layout, Upload-Standard, Druckoptionen und Kalibrierprofile
beider Drucker, aktive Profile, Druckmodus, Abstand-Einstellungen, Ansicht) – zum Kopieren
oder Herunterladen. Das Format entspricht `app/mtgprint/defaults.json`: Der Inhalt (ohne
`_meta`) dort eingetragen wird zum Standard einer frischen Installation bzw. füllt fehlende
Werte auf. Eine vorhandene `data/settings.json` hat immer Vorrang.

> **Wichtig:** Gedruckt wird immer auf **A4 (nicht randlos)** und **ohne Skalierung**.
> Randlosdruck vergrößert das Bild beim Canon um einige Prozent und würde die Kartengröße
> verfälschen. Der Rand des Bogens wird ohnehin abgeschnitten.

## Bleed / Padding

MPC-Fill-Bilder folgen der MakePlayingCards-Vorlage: 822 × 1122 px bei 300 DPI =
2,74″ × 3,74″ für eine 2,5″ × 3,5″-Karte → **0,12″ ≈ 3,05 mm Bleed pro Seite**
(umgangssprachlich „1/8 Zoll“ = 0,125″ = 3,175 mm). Das wird pro Achse relativ zur
Bildgröße berechnet, funktioniert also mit jeder Auflösung.

Beim Hochladen wählbar (Standard: MPC):

| Option | Wann |
|---|---|
| MPC-Fill / MPC (0,12″) | Standard für MPC-Fill-Downloads |
| 1/8 Zoll (3,175 mm) | Vorlagen mit exakt 1/8″ |
| Automatisch | Bleed wird aus dem Seitenverhältnis geschätzt |
| Eigene Breite (mm) | beliebig |
| Kein Padding | z.B. Scryfall-Bilder – die App erzeugt dann einen künstlichen Bleed (Randpixel verlängern oder spiegeln) und füllt transparente runde Ecken mit der Randfarbe |

Die Einstellung lässt sich pro Bild nachträglich ändern (Doppelklick auf eine Karte).
Die Bibliothek warnt, wenn das Seitenverhältnis nicht zur gewählten Einstellung passt
oder die Auflösung unter 300 DPI liegt.

## Wasserzeichen im schwarzen Rand

Viele MPC-Fill-Bilder mit schwarzem Rand tragen unten rechts im Rand ein Wasserzeichen
(„mpcautofill.com“, „Playtest Card — Not For Sale“, „Not For Sale!“) oder ein Logo des
Erstellers (z.B. JohnPrime, Mitte unten). Die App erkennt das automatisch und **schwärzt**
diese Fläche mit der Randfarbe – für Vorschau, PDF und Druck.

Es wird **nur das Wasserzeichen selbst** übermalt (Schrift/Logo samt schmalem Saum der
Kantenglättung), nie eine ganze Fläche – und nur, wenn es eindeutig ist:

- Unter dem Kartenrahmen liegt ein **schwarzer** Rand, der auch seitlich schwarz ist. Rund um das
  Wasserzeichen muss der Hintergrund einfarbig schwarz sein – auf dunkelblauem/-grauem Rand oder
  dunklem Bild, das bis in den Rand reicht, bleibt die Karte unverändert.
- Alles, was mit dem Rahmen verbunden ist und in den Rand ragt, bleibt: **Stärke/Widerstand-Box**,
  Loyalitäts-Schild, Holo-Stempel, Rahmenschatten.
- Als Wasserzeichen gilt nur **graue/weiße Schrift in einer Zeile** (oder ein kleines Logo genau
  in der Mitte). Farbige Symbole (z.B. P/T-Icons), höhere Elemente (Set-Symbol, Loyalitäts-Schild)
  und die Sammlerinfos links (Set, Nummer, Sprache, Künstler) bleiben stehen.

Geprüft an über 400 MPC-Fill-Bildern verschiedener Ersteller (Kreaturen, Planeswalker, Spontanzauber …).

- Pro Karte umschaltbar (Doppelklick → *Wasserzeichen*: „Automatisch erkennen und schwärzen“ /
  „Nicht verändern“); dort ist die geschwärzte Fläche rot markiert.
- In der Bibliothek zeigt „Wasserzeichen geschwärzt“, wo etwas erkannt wurde; für mehrere
  Karten auf einmal gibt es in der Leiste *Wasserzeichen … Setzen*.
- Standard für neue Uploads: Upload-Dialog bzw. *Einstellungen → Upload*.

## Bedienung – die wichtigsten Abläufe

**Deck drucken (MPC-Fill):** Bilder (Dateien, Ordner oder ZIP) einfach ins Browserfenster
ziehen → „MPC-Fill“ gewählt lassen → „Direkt ins Projekt einfügen“ → **Drucken**.
Optional die MPC-Fill-**XML** importieren (*Schnell-Aktionen*): Reihenfolge und Anzahl
werden übernommen, Bilder werden über die Drive-ID im Dateinamen bzw. den Namen
zugeordnet; fehlende Bilder können auf Wunsch direkt von Google Drive geladen werden.

**Layout anpassen:** Karten links anklicken setzt sie in den markierten Slot (die Markierung
springt weiter → sehr schnelles Befüllen). Drag & Drop zwischen Slots tauscht, mit **Alt**
wird kopiert, Slot auf die Kartenliste ziehen entfernt ihn. Seiten lassen sich verschieben,
duplizieren, leeren, löschen. *Lücken schließen*, *Nach Name sortieren*, *Seite füllen*,
Undo/Redo (Strg+Z / Strg+Y), Tastatursteuerung (Pfeile, Entf, Strg+D, Strg+C/V).

**Einzelne Karten nachdrucken:** Neues Projekt oder „Duplizieren“, nur die benötigten Slots
belegen, beim Drucken „Aktuelle Seite“ oder eine Seitenauswahl wie `1-3,5` angeben.

**Layout-Optionen pro Projekt:** Kartengröße, Spalten/Zeilen, Abstand zwischen Karten
(0 = 8 Schnitte; > 0 = Sicherheitsabstand mit Bleed gefüllt), Außen-Bleed, Raster-Versatz,
Schnittmarken (Länge/Stärke/Abstand, „bis zum Blattrand“ für Schneidemaschinen),
Seitenbeschriftung, Bildqualität.

## 13 × 18 cm Fotopapier

13 × 18 cm entspricht 5 × 7″ (127 × 178 mm). Im Layout-Panel gibt es dafür Voreinstellungen:

| Voreinstellung | Karten | Hinweise |
|---|---|---|
| **13×18 randlos** | 4 (2 × 2, hochkant) | Nur 0,5 mm Papier pro Seite übrig – der Bleed läuft über die Blattkante. Schnittmarken sitzen als kurze weiße/schwarze Striche direkt am Blattrand; meist reichen die 2 Schnitte in der Mitte plus Kanten nachschneiden. |
| **13×18 mit Rand** | 2 (quer, 90° gedreht) | Funktioniert ohne Randlosdruck, Karten liegen sicher im bedruckbaren Bereich. |

Die passende Seitengröße (`5x7` bzw. `5x7.Borderless`) wird automatisch aus den Fähigkeiten des
Druckers gewählt. Meldet der Drucker keine randlose Variante, bricht die App mit einer klaren
Meldung ab, statt still mit Rand zu drucken (dann würden die Außenkarten abgeschnitten).

**Wichtig bei randlos:** Canon-Drucker vergrößern beim Randlosdruck oft minimal (Überdruck
über die Kante). Deshalb für „13×18 randlos“ ein **eigenes Kalibrierprofil** anlegen: Im Reiter
Kalibrierung Papier „13×18 randlos“ wählen, Kalibrierseite drucken (Messlinien 15 mm vom Rand),
messen, übernehmen. Der Maßstab-Ausgleich korrigiert die Vergrößerung. Beim Drucken wird das
zum Papier passende Profil automatisch vorgewählt.

## Kalibrierung (Reiter „Kalibrierung“)

Jeder Drucker druckt etwas versetzt und minimal skaliert. So gleichst du das aus:

1. **Neues Profil** anlegen (z.B. „Glossy II“) – verschiedene Papiere können sich unterschiedlich verhalten.
2. **Kalibrierseite drucken** (gleiches Papier!).
3. Mit einem Stahllineal von der **linken** Papierkante zur Mitte der Linien **A** und **B**,
   von der **oberen** Kante zu **C** und **D** messen und eintragen → *Berechnen* → *Übernehmen*.
   Die App berechnet Versatz und Maßstab je Achse und korrigiert ab dann jede Seite.
4. Erneut drucken und messen verfeinert das Ergebnis (die Messung wird mit der aktiven
   Korrektur verrechnet). Feinjustage per ±-Buttons ist ebenfalls möglich.
5. **Rand prüfen:** Die Messlinien und die vier Skalen „Rand (mm)“ (je eine pro Kante, Striche
   im 1-mm-Abstand ab Blattkante) laufen bis an den Papierrand. Wo sie auf dem Ausdruck enden,
   beginnt der nicht bedruckbare Rand des Druckers – so sieht man je Kante, wie nah er an den
   Rand druckt (für Inkjet und Laserdrucker getrennt).
6. **Probeschnitt** drucken: farbige 63 × 88-mm-Felder mit Schnittmarken und einem
   Innenrahmen 3 mm vom Rand. Nach 8 Schnitten muss jede Karte exakt so groß wie eine
   echte Karte sein, der Innenrahmen überall 3 mm Abstand haben und kein Streifen der
   Nachbarfarbe sichtbar sein.

## Entwicklung

```bash
cd app
pip install -r requirements.txt pytest httpx pymupdf
DATA_DIR=./data-dev uvicorn mtgprint.main:app --reload --port 8087
python -m pytest -q
```

Ohne Docker funktioniert alles außer dem Drucken (dafür braucht es CUPS).

## Fehlersuche

- **„Queue konnte nicht angelegt werden“** – Drucker an? IP korrekt? Im G650-Menü muss
  das WLAN/LAN aktiv sein; IPP läuft auf Port 631. Test aus dem Container:
  `docker compose exec mtg-print sh -c 'ipptool -tv ipp://$PRINTER_IP/ipp/print get-printer-attributes.test'`
  (Laserdrucker: `$LASER_PRINTER_IP`). Unterstützt der Laserdrucker kein IPP Everywhere/AirPrint
  unter `/ipp/print`, die passende URI über `LASER_PRINTER_URI` setzen.
- **Karten zu groß/klein** – Kalibrierung durchführen; sicherstellen, dass nicht randlos gedruckt wird.
- **Seite nur teilweise gedruckt (bricht mitten auf dem Blatt ab):** Das PDF ist dann
  vollständig, aber die Übertragung zum Drucker ist abgerissen. Unter *Drucker →
  Druckaufträge* zeigt jeder Auftrag seinen echten Status (z.B. „fehlgeschlagen“,
  „abgebrochen“) samt Meldung des Druckers; *Diagnose-Bericht anzeigen* sammelt Status,
  Optionen, Jobs und CUPS-Log zum Kopieren. Für mehr Details `CUPS_LOG_LEVEL=debug` in
  der `.env` setzen und `docker compose up -d` ausführen.
- **Logs:** `docker compose logs -f`, CUPS-Log: `docker compose exec mtg-print cat /var/log/cups/error_log`
