# Folder Converter

Ein kleines Desktop-Programm zum **stapelweisen Umwandeln von Medien** (Video, Audio, Bilder)
per FFMPEG — mit ein paar praktischen Extras: Hintergrund entfernen (einfarbig **oder** per KI),
KI-Upscaling, Drag-&-Drop von Ordnern und Dateien, Presets und einem Update-Knopf.

Läuft auf **macOS** und **Windows**.

---

## Was das Programm kann

- **Umwandeln in Stapeln**: einen Ordner auswählen, Zielformat wählen, fertig.
  - Video → `webm`, `mov`, `mp4` (transparente Quellen bleiben in `webm` transparent);
    Tonspur behalten, entfernen oder als eigene Datei (`mp3`/`wav`/`opus`) abtrennen
  - Audio → `mp3`, `opus`, `wav` — normalisieren nach Spitzenpegel oder Lautheit
    (EBU R128, z. B. −16 LUFS), Stille am Anfang/Ende entfernen, Kürzen
  - Bilder → `png`, `jpg`, `webp` (Skalieren, Zuschneiden, Qualität)
- **Bilder verkleinern** — Speicherplatz sparen (WebP, AVIF oder Format behalten, drei Stufen),
  mit geschätzter Ersparnis vorab; Ergebnis als Kopie oder anstelle der Originale
- **Hintergrund entfernen** (nur Bilder, für `png`/`webp`):
  - **Color-Key** – entfernt eine bestimmte Farbe (Pipette „From image" holt sie direkt aus dem Bild)
  - **KI (automatisch)** – erkennt das Motiv und schneidet den Rest frei; optional mit Alpha-Matting für feine Kanten
- **Upscaling** (nur Bilder) per **Real-ESRGAN** – 2×/3×/4×, Modus für Fotos oder Illustrationen
- **Trimmen** (Video und Audio) mit Vorschau: Videobild, Filmstreifen und Wellenform; zuschneiden
  per Griffen oder Zeitfeldern, einzeln oder alle auf einmal
- **Drag-&-Drop**: einen Ordner oder einzelne Dateien irgendwo aufs Fenster ziehen
- **Mehrere Dateien gleichzeitig** — schneller bei großen Stapeln (einstellbar unten rechts)
- **Suche und Sortierung** in der Dateiliste, **„Ausgabeordner öffnen“** im Protokoll
- **Presets** für wiederkehrende Einstellungen
- **Doppelklick** auf eine Datei in der Liste öffnet sie in der Standard-App (Vorschau/QuickTime/VLC)
- **Update suchen**-Knopf: holt die neueste Version und startet neu

Die Oberfläche ist im Caretable-Design gebaut und läuft in einem nativen Fenster
(WKWebView auf macOS, WebView2 auf Windows) — kein Browser nötig.

---

## Installation

> Python, FFMPEG und Git müssen **nicht** vorab installiert sein — der Installer kümmert sich
> bei Bedarf selbst darum.

Es gibt zwei Wege, das Projekt zu holen. **Weg A (per Git)** wird empfohlen, weil der
Update-Knopf danach direkt funktioniert. **Weg B (ZIP)** geht auch — der Installer richtet die
Git-Verbindung dann nachträglich ein, damit der Update-Knopf trotzdem läuft.

### macOS

**Weg A – per Git (empfohlen):**
```
git clone https://github.com/MoritzAtCaretable/Folder-Converter.git
cd Folder-Converter
bash install.sh
```

**Weg B – per ZIP:** Auf GitHub „Code → Download ZIP", entpacken, dann im Terminal in den
Ordner wechseln und den Installer starten:
```
cd /Pfad/zum/entpackten/Ordner
bash install.sh
```

Der Installer installiert bei Bedarf Homebrew, Python, FFMPEG und Git, richtet die
Python-Pakete ein und erzeugt am Ende **`Folder Converter.app`** im Ordner.

### Windows

**Weg A – per Git (empfohlen):**
```
git clone https://github.com/MoritzAtCaretable/Folder-Converter.git
cd Folder-Converter
install.bat
```

**Weg B – per ZIP:** ZIP herunterladen, entpacken, in den Ordner wechseln und `install.bat`
per Doppelklick starten.

Der Installer installiert bei Bedarf Python, Git und FFMPEG (über winget), richtet die
Python-Pakete ein und erzeugt am Ende **`Folder Converter.lnk`** im Ordner.

> Hinweis Windows: Falls Python gerade erst frisch installiert wurde, das Fenster einmal
> schließen, neu öffnen und `install.bat` erneut starten (damit Windows Python im Pfad findet).

---

## Starten

Nach der Installation liegt im Ordner eine Startdatei:

- **macOS:** `Folder Converter.app` — Doppelklick startet die App (ohne Terminal).
  Du kannst sie auf den Schreibtisch ziehen oder per Rechtsklick → **„Alias erzeugen"**
  eine Verknüpfung dorthin legen.
- **Windows:** `Folder Converter.lnk` — Doppelklick startet die App.
  Bei Bedarf auf den Desktop kopieren.

Alternativ direkt im Terminal (im Projektordner):
```
.venv/bin/python Converter.py          # macOS
.venv\Scripts\python Converter.py      # Windows
```

---

## Aktualisieren

Rechts oben im Programm gibt es den Knopf **Update suchen**. Ein Klick prüft, ob es eine neuere
Version gibt; nach einer Bestätigung wird sie geholt und das Programm startet automatisch neu.
Voraussetzung ist, dass das Projekt per Git verbunden ist — das ist nach `install.sh`/`install.bat`
automatisch der Fall (auch bei ZIP-Download).

> Hinweis zum Umstieg auf die neue Oberfläche: Ältere Installationen laufen noch ohne das Paket
> `pywebview`. Nach dem Update fragt die App deshalb einmalig, ob der Installer laufen soll — er
> richtet alles in `.venv/` ein. Danach die App einfach wieder öffnen.

---

## Kurzanleitung zur Bedienung

1. **Ordner wählen** — auf das Fenster ziehen oder „Ordner wählen“ / „Durchsuchen…“.
   Statt eines Ordners gehen auch **einzelne Dateien** (oder mehrere Ordner): Sie bilden eine
   Liste, sind gleich ausgewählt, und weitere abgelegte Dateien kommen hinzu (✕ leert die
   Liste). Die Ausgabe landet im gemeinsamen Elternordner der Dateien.
2. **Zielformat** unter „Konvertieren nach“ auswählen. Je nach Format erscheinen passende
   Optionen (Video, Audio, Bild).
3. Dateien in der Liste **anhaken**: Klick schaltet um, Shift-Klick hakt einen Bereich an,
   Ziehen über mehrere Zeilen hakt alle an (am Rand scrollt die Liste mit). Das Kästchen in
   der Kopfzeile wählt alle; die Filter darüber zeigen nur ein Format. Das **Suchfeld**
   (⌘F) filtert nach Name und Ordner, **Sortieren** ordnet nach Name, Größe, Datum oder
   Format.
4. **Konvertierung starten** unten rechts (■ daneben bricht nach Rückfrage ab). Das Ergebnis
   landet in einem Unterordner `<Format> - converted` — vorhandene Dateien werden nie
   überschrieben. **Ausgabeordner öffnen** im Protokoll zeigt das Ergebnis des letzten Laufs
   im Finder (auch nach einem Neustart).

**Gleichzeitig** (unten rechts) legt fest, wie viele Dateien parallel verarbeitet werden.
„Automatisch“ nimmt bei Videos 2 (die Video-Encoder nutzen schon mehrere Kerne), sonst bis zu 4.
KI-Freistellung und Upscaling laufen trotzdem nacheinander, weil sie die KI-Engine bzw. die
Grafikkarte voll auslasten. Das gilt auch fürs Trimmen.

Die Griffe unter Dateiliste und Protokoll ändern per Ziehen die Höhe, ein Doppelklick setzt
sie zurück.

**Audio-Optionen im Detail**

- **Normalisieren → Spitzenpegel** bringt den lautesten Moment auf den Zielpegel (z. B. 0 dB).
- **Normalisieren → Lautheit (EBU R128)** misst die empfundene Lautheit und bringt jede Datei
  genau auf den Zielwert (Rundfunk −23, Web/Sprache −16, Streaming −14 LUFS); **True Peak**
  begrenzt dabei die Spitzen. Die Abtastrate bleibt erhalten.
- **Stille am Anfang/Ende entfernen** schneidet alles unter der **Schwelle** (Standard −50 dB)
  vorn und hinten weg; **Rand behalten** lässt ein kleines Stück Stille stehen, damit der Ton
  nicht abrupt beginnt. Pausen mitten in der Datei bleiben erhalten. Funktioniert zusammen
  mit „Kürzen“ (erst kürzen, dann Stille entfernen).

**Tonspur bei Videos**: *Entfernen* speichert das Video ohne Ton. *Abtrennen* speichert das
Video ohne Ton und den Ton als eigene Datei mit gleichem Namen daneben (z. B. `clip.webm` +
`clip.mp3`); Normalisieren, Bitrate, Samplerate und Kanäle gelten für diese Tondatei.

### Bilder verkleinern

Unter „Konvertieren nach“ → **Bilder verkleinern**. Nur die ausgewählten Bilder werden
bearbeitet, andere Dateien übersprungen.

- **Stufe**: *Verlustfrei* (Pixel bleiben exakt gleich — z. B. PNG-Fotos als verlustfreies WebP,
  JPGs ohne Neukodierung enger gepackt), *Ausgewogen* (kaum sichtbarer Unterschied, meist
  80–97 % kleiner) oder *Stark* (kleinste Dateien, bei genauem Hinsehen sichtbar).
- **Format**: *WebP* (empfohlen, kann Transparenz, überall lesbar), *AVIF* (noch kleiner, ältere
  Programme zeigen es nicht an), *Format behalten* (JPG bleibt JPG, PNG wird auf bis zu 256
  Farben reduziert) oder *Kleinste Datei wählen* (probiert alle und nimmt je Bild die kleinste).
- **Längste Seite höchstens** verkleinert große Fotos (nur verkleinern, nie vergrößern).
- **Metadaten entfernen** löscht Kamera-, GPS- und Aufnahmedaten; Farbprofil und Drehung bleiben.
- **Geschätzte Ersparnis**: Die App verkleinert bis zu 12 der ausgewählten Bilder probeweise
  und rechnet das Ergebnis auf alle hoch.
- Wird ein Bild nicht kleiner (oder ist es animiert), bleibt das Original unverändert.
- Standardmäßig landen die Ergebnisse in `verkleinert - converted`. Mit **Originale ersetzen**
  (mit Rückfrage) treten sie an die Stelle der Originale; die Originale kommen in den
  Papierkorb, das Dateidatum bleibt erhalten, die Endung kann sich ändern (z. B. `.png` → `.webp`).

### Trimmen

1. Videos und/oder Audios in der Liste anhaken, dann **Trimmen** (rechts über der Liste).
2. Alle ausgewählten Dateien erscheinen untereinander — Videos mit Vorschau und Filmstreifen,
   Audios mit Wellenform. Den Bereich mit den blauen Griffen ziehen (oder ganz verschieben) oder
   **Start**/**Ende** eintippen (`12,5`, `1:02,5` oder `1:02:03`). ▶ spielt die Auswahl ab.
3. **Für alle Dateien**: Sekunden „Vom Anfang“ und „Vom Ende“ eintragen → **Auf alle anwenden**
   schneidet bei jeder Datei gleich viel ab.
4. **Trimmen** an einer Datei speichert nur diese, **Alle trimmen** unten rechts alle gekürzten.
   Ergebnis im Unterordner `trim - converted` im gleichen Format; die Originale bleiben
   unverändert.

Standardmäßig wird bildgenau geschnitten und neu kodiert (hohe Qualität). **Ohne Neukodierung**
ist viel schneller, schneidet Videos aber nur auf Keyframes genau. Formate, die das Fenster nicht
selbst abspielen kann (z. B. MKV, AVI, WMA), bekommen automatisch eine Vorschau-Kopie.

Beim ersten Einsatz der **KI-Hintergrundentfernung** lädt das Programm einmalig ein
Modell (~170 MB, Fortschritt sichtbar). Das **Upscaling** braucht das mitgelieferte
Real-ESRGAN (siehe unten).

---

## Real-ESRGAN (fürs Upscaling)

Das Upscaling nutzt das Programm `realesrgan-ncnn-vulkan`, das im Ordner **mitgeliefert** wird:

```
realesrgan/
  macos/     → realesrgan-ncnn-vulkan   + models/
  windows/   → realesrgan-ncnn-vulkan.exe + models/
```

Die App findet es automatisch (der Unterordner passend zum Betriebssystem). Ausführrechte und
die macOS-Quarantäne setzt sie beim ersten Upscaling selbst — es ist nichts von Hand zu tun.

---

## Problemlösung

- **„Real-ESRGAN nicht gefunden"** → Der `realesrgan/`-Ordner fehlt oder liegt falsch. Er muss neben
  `Converter.py` liegen, mit `realesrgan/macos/realesrgan-ncnn-vulkan` (bzw. `windows/…exe`) und
  dem `models/`-Ordner direkt daneben.
- **KI-Hintergrund: „No onnxruntime backend found"** → Die KI-Engine fehlt. Einfach den Installer
  erneut ausführen — er installiert `rembg[cpu]` isoliert ins `.venv/` des Ordners. (Manuell im
  Ordner: `.venv/bin/python -m pip install "rembg[cpu]"`, Anführungszeichen wichtig.)
- **Update-Knopf sagt „noch nicht mit Git verbunden"** → Einmal den Installer laufen lassen; er
  stellt die Git-Verbindung her.
- **App startet nicht / fragt nach dem Installer** → `pywebview` fehlt in der Python-Umgebung.
  Installer erneut ausführen (`bash install.sh` bzw. `install.bat`).
- **FFMPEG nicht gefunden** (roter Punkt oben rechts) → `brew install ffmpeg` (macOS) bzw.
  FFMPEG über winget (Windows); der Installer macht das normalerweise automatisch.

---

## Was landet im Repository?

Ins Git gehören: `Converter.py` (Start), `converter_core.py` (Konvertier-Logik),
`webui_api.py` (Brücke zur Oberfläche), `media_preview.py` (Vorschau fürs Trimmen),
`image_shrink.py` (Bilder verkleinern), der Ordner
`webui/` (HTML/CSS/JS, Schriften, Icon),
`requirements.txt`, die Icons, `install.sh`/`install.bat`, `README.md` und der
`realesrgan/`-Ordner. **Nicht** ins Git gehören die maschinenspezifischen Startdateien
(`Folder Converter.app`, `*.lnk`) und Caches — die stehen bereits in der `.gitignore` und werden
lokal vom Installer erzeugt.