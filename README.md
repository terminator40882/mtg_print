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
  und **Laserdrucker** (Folieren).
- **Druckprofile** (Drucker + Abstand + Papier + Kalibrierung + Bildqualität), in der Navbar
  per Dropdown umschaltbar.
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
| `LASER_PRINT_COLOR` | `gray` | `gray` = Laserdrucker druckt nur Schwarz/Graustufen, **kein Farbtoner** (ColorModel Grau + `print-color-mode=monochrome`, in den Druckoptionen gesperrt); `color` = Farbe erlauben |
| `WORKERS` | `0` | Gleichzeitig verarbeitete Bilder (gilt über alle Anfragen); `0` = alle CPU-Kerne, `1` = wenig RAM |
| `MEM_LIMIT` | `2g` | Höchstens so viel RAM darf der Container belegen, ohne Swap – schützt den restlichen Rechner |
| `APP_PORT` | `8087` | Port der Web-Oberfläche |
| `PRINT_MEDIA_TYPE` | `auto` | `auto` wählt Glossy II bzw. „Photographic Glossy“ aus den vom Drucker gemeldeten Typen; alternativ exakter Wert (z.B. `photographic-high-gloss`) |
| `PRINT_QUALITY` | `high` | `high` / `normal` / `draft` |
| `PRINT_INPUT_SLOT` | `auto` | Papierzufuhr, `auto` = Druckerstandard |
| `PRINTER_QUEUE` | `Canon_G650` | Name der CUPS-Queue des Inkjet |

Alle Druckoptionen lassen sich zusätzlich in der Oberfläche unter **Drucker** überschreiben
(je **Druckprofil** gespeichert); dort werden auch die tatsächlich vom Drucker gemeldeten
Papiertypen angezeigt.

## Druckprofile (Navbar und Reiter „Drucker“)

Ein **Druckprofil** bündelt alles, was festlegt, *wie* gedruckt wird:

| Feld | Werte |
|---|---|
| **Drucker** | *Normal* → **Inkjet**, *Folieren* → **Laserdrucker** |
| **Abstand** | *Nahtlos* / *Maximaler Abstand* / *Die Cutter* (siehe unten) |
| **Papier** | A4 · 9 Karten / 13×18 randlos · 4 Karten / 13×18 mit Rand · 2 Karten quer |
| **Kalibrierung** | ein Kalibrierprofil des gewählten Druckers (oder unkalibriert) |
| **Bildqualität** | **1200 DPI (Standard)** / Original (verlustfrei, große PDFs) / 600 DPI (kleinere PDFs) |
| **Druckoptionen** | CUPS-Optionen des Druckers: Papiertyp, Druckqualität, Papierzufuhr, Farbmodus und alle weiteren (★ = Empfehlung); Seitengröße nur als Rückfall, wenn der Drucker keine zum Papier passende meldet |
| **Schnitt & Ausgabe** | Schnittmarken (Länge/Stärke/Abstand, „bis zum Blattrand“ für Schneidemaschinen), Seitenbeschriftung; unter *Erweitert*: Kartengröße, Außen-Bleed, künstlicher Bleed, Raster-Versatz |

Angelegt, umbenannt, gelöscht und bearbeitet werden Druckprofile oben im Reiter *Drucker*
(„Neu“ kopiert das aktuelle Profil, jede Änderung wird sofort gespeichert). In der **Navbar**
steht nur das aktive Druckprofil als Dropdown – ein Wechsel gilt sofort für alle Projekte
(Vorschau, PDF, Druck, Probeschnitt); die Seiten werden bei geändertem Raster neu umgebrochen.
Der **Druckdialog** fragt nur noch Druckprofil, Seiten und Kopien ab; das Profil lässt sich dort
wechseln (Seitenauswahl und Kopien bleiben erhalten). Papiertyp, Qualität, Zufuhr, Farbmodus und
Kalibrierung kommen aus dem Druckprofil und werden dort nur zusammengefasst angezeigt.
Ist ein Folieren-Profil aktiv, ist die Navbar gelb unterstrichen. Stimmt mit dem Drucker etwas
nicht (offline, Queue nicht bereit, Tinte/Toner niedrig), zeigt der Reiter *Drucker* einen Punkt.

Der Drucker des Profils bestimmt überall, welcher Drucker benutzt wird: Druckdialog,
Kalibrierseite, Probeschnitt und Reiter *Drucker* (Status, Optionen, Aufträge, Diagnose,
Kalibrierung). Jeder Drucker hat **eigene Kalibrierprofile** – den Laserdrucker also genauso
kalibrieren wie den Inkjet (mit einem Folieren-Druckprofil). Bestehende Installationen bekommen
beim ersten Start automatisch ein Druckprofil aus den bisherigen Einstellungen.

**Abstand – Nahtlos / Maximaler Abstand / Die Cutter:**

- *Nahtlos*: Karten stoßen aneinander (A4: 8 Schnitte).
- *Maximaler Abstand*: Das Blatt wird in Spalten × Zeilen **gleich große Felder** geteilt, jede
  Karte sitzt mittig in ihrem Feld – schneidet man das Blatt gleichmäßig, hat jede Karte rundum
  gleich viel Platz. A4 3 × 3: Felder 70 × 99 mm, zwischen den Karten 7 / 11 mm, zum Blattrand
  3,5 / 5,5 mm. Die Kartenzahl pro Seite bleibt gleich.
- *Die Cutter*: Nur **0,4 mm Bleed** pro Seite (auch an den Außenkanten), **2,4 mm** waagerecht
  (1,6 mm weiß zwischen den Bildern) und **9,6 mm** senkrecht zwischen den Karten, **3 × 3 Karten**
  auf A4. Das Raster sitzt 0,4 mm über der senkrechten Mitte (6,5 mm Rand oben, 7,3 mm unten).
  Der Bleed läuft **um die runden Kartenecken herum**: Bild samt Bleed hat abgerundete Ecken mit
  3,4 mm Radius (Kartenecke 3 mm + 0,4 mm Bleed, konzentrisch). Schnittmarken werden in diesem
  Modus nicht gedruckt (die Projekt-Einstellung bleibt für die anderen Modi erhalten).
  Der im Projekt eingestellte Außen-Bleed bleibt gespeichert und gilt in den anderen Modi wieder.

Hinweis: Bei „Maximaler Abstand“ liegen die Karten auf A4 seitlich nur 3,5 mm vom Blattrand.
Der Inkjet schafft das (3,4 mm), beim Laserdrucker (≈ 4,2 mm Rand) warnt der Editor, dass die
Karten in den nicht bedruckbaren Rand reichen.

## Konfiguration exportieren / als Standard hinterlegen

*Einstellungen → Konfiguration exportieren* zeigt die komplette in der Oberfläche gemachte
Konfiguration als JSON (Upload-Standard, Druckoptionen und Kalibrierprofile
beider Drucker, Druckprofile, Ansicht) – zum Kopieren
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

Beim Hochladen wählbar (Standard: **Automatisch**; MPC-Fill-Importe per XML nutzen immer MPC):

| Option | Wann |
|---|---|
| MPC-Fill / MPC (0,12″) | MPC-Fill-Downloads (beim XML-Import automatisch) |
| 1/8 Zoll (3,175 mm) | Vorlagen mit exakt 1/8″ |
| Automatisch (Standard) | Bleed wird aus dem Seitenverhältnis geschätzt – erkennt auch Bilder ohne Padding |
| Eigene Breite (mm) | beliebig |
| Kein Padding | z.B. Scryfall-Bilder – die App erzeugt dann einen künstlichen Bleed (Randpixel verlängern oder spiegeln) und füllt transparente runde Ecken mit der Randfarbe |

Die Einstellung lässt sich pro Bild nachträglich ändern (Doppelklick auf eine Karte).
Die Bibliothek warnt, wenn das Seitenverhältnis nicht zur gewählten Einstellung passt
oder die Auflösung unter 300 DPI liegt.

## Wasserzeichen im schwarzen Rand

Viele MPC-Fill-Bilder mit schwarzem Rand tragen unten rechts im Rand ein Wasserzeichen
(„mpcautofill.com“, „Playtest Card — Not For Sale“, „Not For Sale!“) oder ein Logo des
Erstellers (z.B. JohnPrime, Mitte unten), dazu Zusätze wie „• NOT FOR SALE“ in den Sammlerinfos
unten links. Die App erkennt das automatisch und **schwärzt**
diese Fläche mit der Randfarbe – für Vorschau, PDF und Druck.

Es wird **nur das Wasserzeichen selbst** übermalt (Schrift/Logo samt schmalem Saum der
Kantenglättung), nie eine ganze Fläche – und nur, wenn es eindeutig ist:

- Unter dem Kartenrahmen liegt ein **schwarzer** Rand, der auch seitlich schwarz ist. Rund um das
  Wasserzeichen muss der Hintergrund einfarbig schwarz sein – auf dunkelblauem/-grauem Rand oder
  dunklem Bild, das bis in den Rand reicht, bleibt die Karte unverändert.
- Alles, was mit dem Rahmen verbunden ist und in den Rand ragt, bleibt: **Stärke/Widerstand-Box**,
  Loyalitäts-Schild, Holo-Stempel, Rahmenschatten.
- Als Wasserzeichen gilt nur **graue/weiße Schrift in einer Zeile** oder ein kleines
  **Ersteller-Logo** rechts der Sammlerinfos (z.B. Kreis mit Initialen, Teufel). Farbige Symbole
  (z.B. P/T-Icons) und höhere Elemente (Set-Symbol, Loyalitäts-Schild) bleiben stehen.
- Unter dem Fund muss leerer Rand liegen; ein fast schwarzes Gemälde, das bis in den Rand reicht,
  bleibt unverändert.

### Zusätze in den Sammlerinfos unten links

Im Block mit Set, Nummer und Künstler bleibt nur, was zur Karte gehört.

**Obere Zeile:** Es bleiben nur die **Sammlernummer** und der **Seltenheitsbuchstabe**. Alles andere
in dieser Zeile wird geschwärzt.

| Obere Zeile | bleibt | wird geschwärzt |
|---|---|---|
| „2021 PROXY“ | 2021 | PROXY |
| „C 0129 Esax's Proxy“ | C 0129 | Esax's Proxy |
| „M 0696 PROXY \| Not for Sale“ | M 0696 | PROXY \| Not for Sale |
| „004/010 P Judge“ | 004/010 P | Judge |
| „2026 U 40K Not For Sale“ | 2026 U | 40K Not For Sale |
| „2021 Custom Proxy NOT FOR SALE“ | 2021 | Custom Proxy NOT FOR SALE |
| „WillieTanner Proxy • NOT FOR SALE“ | – | die ganze Zeile |

**Dritte Zeile:** Eine eigene Zeile unter Set und Künstler (z.B. „NOT FOR SALE“) wird entfernt.

Es bleibt:

- die zweite Zeile mit Set, Sprache und Künstler;
- einzeilige Blöcke („MTG Proxy - Not for resale • EN ✑ …“), damit kein Loch mitten in der Zeile
  entsteht;
- alles, was nicht auf einfarbig schwarzem Rand steht.

**Ausnahmen in der oberen Zeile:**

- Steht dort der Künstler („✑ ERIC BLAIR“), ist es keine Nummernzeile. Dann wird nur der hintere Teil
  nach einem Trenner wie „•“ oder „|“ entfernt.
- Dasselbe gilt, wenn die Zeile deutlich über dem Block steht. Das ist z.B. das Ende des Flavor-Texts
  einer dunklen Karte.

Die App liest keine Schrift. Für die obere Zeile vergleicht sie jedes Zeichen mit Vorlagen von Ziffern
und Buchstaben aus freien Schriften (`mtgprint/glyphs.npz`, erzeugt mit `tools/make_glyphs.py`).

- Ein Wort aus Ziffern und „/“ gilt als Nummer. Dazu zählen auch weit gesperrte Teile wie „01 29“.
- Ein einzelner Großbuchstabe direkt neben der Nummer gilt als Seltenheit.
- Zeichen, die wie Ziffern aussehen („O“, „I“), zählen am Zeilenanfang und neben einer Nummer zur
  Nummer. Im Zweifel bleibt also eher etwas stehen.
- Ungewöhnliche Schriften können trotzdem danebenliegen. Eine „Ø24“ mit durchgestrichener Null gilt
  z.B. als Text. Dann hilft *Nicht verändern* an der Karte.

Geprüft an mehreren hundert MPC-Fill-Bildern verschiedener Ersteller (Kreaturen, Planeswalker, Spontanzauber …).

- Pro Karte umschaltbar (Doppelklick → *Wasserzeichen*: „Automatisch erkennen und schwärzen“ /
  „Nicht verändern“); dort ist die geschwärzte Fläche rot markiert.
- In der Bibliothek zeigt „Wasserzeichen geschwärzt“, wo etwas erkannt wurde; für mehrere
  Karten auf einmal gibt es in der Leiste *Wasserzeichen … Setzen*.
- Standard für neue Uploads: Upload-Dialog bzw. *Einstellungen → Upload*.

## Symbol unten rechts (pro Projekt)

Unten rechts im Kartenrand kann ein **kleines Symbol** stehen, z.B. dort, wo ein Wasserzeichen
geschwärzt wurde. Gewählt wird es **pro Projekt** rechts im Reiter *Layout* (Panel *Symbol unten
rechts*): **Nichts**, **Goblin** (klassischer Goblinkopf), **Totenkopf** oder **Izzet** (Flamme). Es gilt für Vorschau, PDF
und Druck dieses Projekts. Die Vorschau blendet das Symbol nur ein – die Vorschaubilder der
Bibliothek bleiben ohne Symbol, ein Wechsel geht deshalb sofort.

**Standard ist „Nichts“:** Neue Projekte starten immer ohne Symbol, „Duplizieren“ übernimmt das
Symbol des Originals. Projekte aus älteren Versionen bekommen einmalig das bisher global
eingestellte Symbol (Goblin, wenn eins aktiv war, sonst Nichts).

![Kartenausschnitt unten rechts: vorher / nachher](docs/symbol-goblin-ausschnitt.png)

**Fester Platz:** rechtsbündig **3,2 mm** vor der rechten Schnittkante (bündig unter dem rechten
Rahmenrand), **0,7 mm** über der unteren Schnittkante, **1,8 mm** hoch, mit 0,25 mm Abstand
ringsum. Ausgemessen an 41 echten MPC-Fill-Bildern verschiedener Ersteller: Stärke/Widerstand-Box
und Loyalitäts-Schild enden bei üblichen Rahmen ≥ 2,8 mm über der Kante. Ein dort erkanntes
Wasserzeichen wird vorher geschwärzt. Die Form ist als Vektor hinterlegt und wird in der Auflösung
des Kartenbildes gerastert.

Je nach Hintergrund an dieser Stelle (geprüft in fester Auflösung, damit Vorschau und Druck gleich
entscheiden):

| Hintergrund | Symbol |
|---|---|
| **Gleichmäßig** – schwarz, weiß, farbig oder ein feines Muster (Punkte, Raster, Schraffur; z.B. White-Border-Printings, Old-School-Karten schwarz auf weiß) | eine Farbe mit maximalem Kontrast: **hellgrau-weiß** auf dunklem, **schwarz** auf hellem Grund |
| **Senkrechte Farbkante über die ganze Höhe** (z.B. links schwarzer Rand, rechts weiß) | **zweigeteilt**: jede Hälfte hell bzw. schwarz passend zu ihrem Grund – nur diese zwei Farben, harte Trennung ohne Verlauf |
| **Platz belegt** (Stärke/Widerstand-Box, Loyalitätszähler, Schrift) | rückt auf derselben Höhe **nach links oder rechts** – die kürzere Strecke – und hält dann mindestens eine **halbe Symbolbreite Abstand** zu dem Element (auch zu einer Farbkante, die es nicht teilt); nie in die abgerundete Ecke, höchstens bis zur Kartenmitte |
| **Unruhig** auf dem ganzen Streifen (Bild, Verlauf, zu viele Farben) | **weiß auf einer kleinen schwarzen Ellipse**, an der Stelle, an der es am wenigsten Kanten (Schrift, Rahmen) verdeckt. Die Ellipse ist die kleinste, die das Symbol umschließt, und hat zu den äußersten Punkten (beim Goblin Ohrspitzen und Kinn) überall denselben Abstand (0,25 mm) |

- Im Bild-Dialog (Doppelklick auf eine Karte) ist das Symbol grün markiert, wenn das Projekt eins hat.
- Weitere Motive (36 Goblin-Designs in 9 Stilen, Drache, Flamme, Krone) liegen weiterhin
  in `app/mtgprint/symbols.py` bzw. `app/mtgprint/symbol_designs/`, sind aber nicht auswählbar.
  Freischalten: Schlüssel in `symbols.SELECTABLE` ergänzen. Vorschau und Prüfung eines Design-Stils:
  `python tools/render_symbol_designs.py mtgprint/symbol_designs/style_<name>.py vorschau.png` (im Ordner `app/`).

## Bedienung – die wichtigsten Abläufe

**Deck drucken (MPC-Fill):** Bilder (Dateien, Ordner oder ZIP) einfach ins Browserfenster
ziehen → „MPC-Fill“ gewählt lassen → „Direkt ins Projekt einfügen“ → **Drucken**.
Dateien, die weder Bild, ZIP noch XML sind, werden mit einem Hinweis übersprungen.

**MPC-Fill-Bestellung laden (XML):** Die MPC-Fill-**XML** ins Fenster ziehen – allein oder
zusammen mit Bildern/ZIP (oder *Schnell-Aktionen → MPC-Fill XML importieren…* und die Dateien
wählen) – das genügt:

- Ein Fortschrittsfenster sperrt die Oberfläche, bis das neue Projekt offen ist. Es zeigt die
  Phasen *Bilder werden hochgeladen* (nur mit mitgezogenen Bildern; Balken nach übertragenen
  Bytes, gestreift solange der Server aufbereitet) → *Kartenbilder werden geladen* (Bilder x / y,
  je Karte „Lädt von Google Drive“ / „Bereitet auf“, Zähler geladen / aus der Bibliothek /
  fehlgeschlagen) → *Projekt wird angelegt / geöffnet*.
- *Abbrechen* geht in jeder Phase: Es entsteht kein Projekt, aber alle bis dahin geladenen
  Bilder bleiben in der Bibliothek gespeichert (jedes Bild wird sofort gesichert; laufende
  Downloads bzw. ein schon übertragenes Paket werden noch fertig gespeichert).
- Geladen werden alle **Vorderseiten** und die **eigenen Rückseiten doppelseitiger Karten** – die
  Standard-Rückseite (Cardback und andere normale Kartenrücken, Suche `b:…`) nicht – und immer im **MPC-Fill-Format**
  (Padding „MPC“), auch Bilder aus der Bibliothek, die dazu gehören.
- Bilder, die schon in der Bibliothek liegen (Drive-ID oder Name im Dateinamen), werden
  übernommen; alle anderen lädt der Server von Google Drive (4 gleichzeitig, mit Wiederholung).
- Danach entsteht ein **neues Projekt** mit dem Namen der XML-Datei (ohne „.xml“), die Karten in
  Reihenfolge und Anzahl der Bestellung, **doppelseitige Karten zuerst**. Es wird gleich geöffnet.
- Karten, die nicht geladen werden konnten, werden mit Grund aufgelistet.
- Bei *Abbrechen* entsteht kein Projekt; schon geladene Bilder bleiben in der Bibliothek.
- Voraussetzung: Der Server hat Internetzugang zu Google Drive.

Werden Bilder und XML zusammen gezogen, werden erst die Bilder hochgeladen (ohne eigenen
Upload-Dialog) und danach wie oben die Karten in ein neues Projekt gesetzt – die
hochgeladenen Bilder werden dabei übernommen statt neu geladen.

**Doppelseitige Karten:** Über den Bögen schaltet *Vorderseiten / Rückseiten* die Ansicht um.

- *Rückseiten* zeigt dieselben Blätter, jede Karte bleibt an ihrer Stelle. Zu sehen sind nur eigene
  Rückseiten; Karten mit Standard-Rückseite bleiben leer (nur der Name der Vorderseite steht da).
- Der Knopf *Doppelseitige nach vorne* (nur in dieser Ansicht) setzt alle Karten mit eigener Rückseite
  auf die ersten Seiten und schließt Lücken. Beim XML-Import passiert das automatisch.
- Rückseite von Hand setzen: in der Ansicht *Rückseiten* einen Slot markieren und links die Karte
  anklicken (oder auf den Slot ziehen). Entf bzw. *Rückseite entfernen* stellt die Standard-Rückseite
  wieder her. Die Rückseite bleibt beim Verschieben, Kopieren und Sortieren bei ihrer Karte.
- **Drucken** und PDF in dieser Ansicht geben nur die Rückseiten aus, **links ↔ rechts gespiegelt**,
  oben/unten gleich, ohne Schnittmarken und Beschriftung. Blätter ohne eigene Rückseite werden
  übersprungen; der Dialog nennt die betroffenen Blätter.
- **Versatz → mm** (nur in dieser Ansicht) schiebt alle Rückseiten im PDF und beim Drucken nach rechts, in
  0,1-mm-Schritten (Standard **0,6 mm**, negativ = nach links). Gemeint ist rechts auf der bedruckten
  Rückseite. Der Wert wird im aktiven Druckprofil gespeichert; die Ansicht selbst verschiebt sich nicht.

Ablauf: Vorderseiten drucken → Blätter wie eine Buchseite um die lange Kante wenden (oben bleibt
oben) → wieder einlegen → auf *Rückseiten* schalten und drucken. Wie herum das Papier in den Drucker
gehört, vorher einmal mit einem Normalpapier-Blatt testen.

**Neueste Karten zuerst:** Die Kartenliste links im Layout und die Kartenbibliothek zeigen die
zuletzt hinzugefügten Bilder oben links.

**Jede Karte nur einmal:** Ein Bild, das schon in der Bibliothek liegt, wird nicht noch einmal
gespeichert – auch wenn die Datei anders heißt oder andere Metadaten hat, solange die Pixel
gleich sind (bitgleich). Der Upload meldet es als „bereits vorhanden“, der Dateiname der Kopie
bleibt als Alias für den MPC-Fill-Import erhalten. Ältere Bibliotheken werden beim ersten Laden
einmalig bereinigt: Duplikate werden zusammengeführt, Projekte zeigen danach auf die verbleibende Karte.

**Layout anpassen:** Karten links anklicken setzt sie in den markierten Slot (die Markierung
springt weiter → sehr schnelles Befüllen). Drag & Drop zwischen Slots tauscht, mit **Alt**
wird kopiert, Slot auf die Kartenliste ziehen entfernt ihn. Seiten lassen sich verschieben,
duplizieren, leeren, löschen. *Lücken schließen*, *Nach Name sortieren* (mit Rückfrage),
*Seite füllen*, Undo/Redo (Strg+Z / Strg+Y), Tastatursteuerung (Pfeile, Entf, Strg+D, Strg+C/V).

**Drucken mit Strg+P:** Öffnet in jedem Reiter den Druckdialog der App statt den des Browsers (in der Ansicht
*Rückseiten* den für die Rückseiten).

**Leere Seiten:** Seiten ohne Karte kommen weder ins PDF noch in den Druck. Wer sie
braucht, setzt im Druckdialog das Häkchen *Leere Seiten mit ausgeben*; es gilt nur für diesen Auftrag.

**Karte in den Bögen finden (Strg+F):** Im Layout öffnet Strg+F eine Suchleiste über den Seiten.
Treffer werden markiert, alles andere abgeblendet; Enter / Umschalt+Enter springt zum
nächsten / vorherigen Treffer, Esc schließt. In der Kartenbibliothek springt Strg+F ins Suchfeld.

**Nur relevante Einstellungen:** Alles, was festlegt, wie gedruckt wird (Papier, Raster, Abstand,
Bildqualität, Druckoptionen, Schnittmarken, Kartengröße, Bleed, Versatz), steht im Druckprofil; pro Projekt wird
nur noch das Symbol unten rechts gewählt. Selten gebrauchte Optionen liegen eingeklappt unter
*Erweitert* bzw. *Weitere Optionen*; der Zustand wird gemerkt. Marken-Details erscheinen nur,
wenn Schnittmarken gedruckt werden.

**Einzelne Karten nachdrucken:** Neues Projekt oder „Duplizieren“, nur die benötigten Slots
belegen, beim Drucken „Aktuelle Seite“ oder eine Seitenauswahl wie `1-3,5` eintippen (wählt die
Option „Auswahl“ automatisch).

**Pro Projekt:** Seiten und Karten sowie das Symbol unten rechts (Nichts / Goblin / Totenkopf / Izzet). Alle übrigen
Layoutwerte kommen aus dem aktiven Druckprofil (Reiter *Drucker*) und gelten für alle Projekte.
Bestehende Installationen übernehmen sie einmalig aus dem zuletzt geöffneten Projekt.

## 13 × 18 cm Fotopapier

13 × 18 cm entspricht 5 × 7″ (127 × 178 mm). Im Druckprofil (Feld *Papier*) gibt es dafür:

| Papier | Karten | Hinweise |
|---|---|---|
| **13×18 randlos** | 4 (2 × 2, hochkant) | Nur 0,5 mm Papier pro Seite übrig – der Bleed läuft über die Blattkante. Schnittmarken sitzen als kurze weiße/schwarze Striche direkt am Blattrand; meist reichen die 2 Schnitte in der Mitte plus Kanten nachschneiden. |
| **13×18 mit Rand** | 2 (quer, 90° gedreht) | Funktioniert ohne Randlosdruck, Karten liegen sicher im bedruckbaren Bereich. |

Die passende Seitengröße (`5x7` bzw. `5x7.Borderless`) wird automatisch aus den Fähigkeiten des
Druckers gewählt. Meldet der Drucker keine randlose Variante, bricht die App mit einer klaren
Meldung ab, statt still mit Rand zu drucken (dann würden die Außenkarten abgeschnitten).

**Wichtig bei randlos:** Canon-Drucker vergrößern beim Randlosdruck oft minimal (Überdruck
über die Kante). Deshalb für „13×18 randlos“ ein **eigenes Kalibrierprofil** anlegen: Im Reiter
*Drucker* unter Kalibrierung Papier „13×18 randlos“ wählen, Kalibrierseite drucken (Messlinien
15 mm vom Rand), messen, übernehmen. Der Maßstab-Ausgleich korrigiert die Vergrößerung. Am
besten ein eigenes Druckprofil „13×18 randlos“ mit diesem Kalibrierprofil anlegen.

## Kalibrierung (Reiter „Drucker“)

Jeder Drucker druckt etwas versetzt und minimal skaliert. So gleichst du das aus (Abschnitt
*Kalibrierung* unten im Reiter *Drucker*, für den Drucker des aktiven Druckprofils):

1. **Neues Profil** anlegen (z.B. „Glossy II“) – verschiedene Papiere können sich unterschiedlich verhalten.
2. **Kalibrierseite drucken** (gleiches Papier!).
3. Mit einem Stahllineal von der **linken** Papierkante zur Mitte der Linien **A** und **B**,
   von der **oberen** Kante zu **C** und **D** messen und eintragen → *Berechnen* → *Übernehmen*.
   Die App berechnet Versatz und Maßstab je Achse und korrigiert ab dann jede Seite.
   Neue bzw. übernommene Profile werden automatisch im aktiven Druckprofil verwendet; sonst
   *Für dieses Druckprofil verwenden* oder oben im Druckprofil auswählen.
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
- **„Karten werden nach Update neu analysiert“** – nach manchen Updates prüft die App alle vorhandenen
  Karten neu. Das läuft im Hintergrund, ein Bild nach dem anderen (etwa 1–2 s je Karte); die
  Oberfläche bleibt benutzbar. Der Stand wird alle 10 Karten gespeichert, Neuladen oder Neustart
  fängt nicht von vorne an.
  Ein neues Symbol allein löst das nicht aus: Sein Platz wird aus dem eines schon geprüften, breiteren Symbols
  übernommen. Nur Karten, auf denen dieses ausweicht, zweigeteilt ist oder auf der Ellipse steht, werden neu geprüft.
- **Karten zu groß/klein** – Kalibrierung durchführen; sicherstellen, dass nicht randlos gedruckt wird.
- **Seite nur teilweise gedruckt (bricht mitten auf dem Blatt ab):** Das PDF ist dann
  vollständig, aber die Übertragung zum Drucker ist abgerissen. Unter *Drucker →
  Druckaufträge* zeigt jeder Auftrag seinen echten Status (z.B. „fehlgeschlagen“,
  „abgebrochen“) samt Meldung des Druckers; *Diagnose-Bericht anzeigen* sammelt Status,
  Optionen, Jobs und CUPS-Log zum Kopieren. Für mehr Details `CUPS_LOG_LEVEL=debug` in
  der `.env` setzen und `docker compose up -d` ausführen.
- **Logs:** `docker compose logs -f`, CUPS-Log: `docker compose exec mtg-print cat /var/log/cups/error_log`
