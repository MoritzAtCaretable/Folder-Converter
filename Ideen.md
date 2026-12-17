# Folder Converter — Ideen für weitere Funktionen

Stand: Analyse nach dem Redesign. Aufwand grob geschätzt (S = Stunden, M = ein Tag, L = mehrere Tage).

## Umgesetzt

- **Trimmen mit Vorschau** — Videos und Audios aus der Auswahl untereinander laden
  (Videovorschau, Filmstreifen, Wellenform), per Griffen oder Zeitfeldern zuschneiden, einzeln
  oder alle auf einmal speichern. „Für alle" schneidet bei jeder Datei gleich viel vom Anfang und
  vom Ende ab. Ausgabe in `trim - converted/`, Originale bleiben unverändert.
- **Lautheit nach EBU R128** — zweistufig mit `loudnorm` (messen, dann linear auf Ziel-LUFS),
  True Peak einstellbar; als Alternative zur Spitzenpegel-Normalisierung.
- **Stille am Anfang/Ende entfernen** — per `silencedetect` vermessen und exakt geschnitten,
  mit Schwelle und Rand; Pausen in der Mitte bleiben.
- **Ton entfernen / abtrennen** bei Videos — Video ohne Ton, auf Wunsch der Ton als eigene
  Datei (mp3/wav/opus) mit gleichem Namen daneben.
- **Mehrere Dateien gleichzeitig** — einstellbar (Automatisch, 1–4); jede Datei schreibt ihren
  Protokoll-Block am Stück, Abbrechen stoppt alle laufenden Prozesse.
- **„Ausgabeordner öffnen“** im Protokoll — merkt sich den letzten Lauf auch über einen Neustart.
- **Suche und Sortierung** in der Dateiliste, dazu eine Größen-Spalte.
- **Einzelne Dateien per Drag & Drop** — bilden eine Liste mit gemeinsamem Basisordner.
- **Bilder verkleinern** — drei Stufen, WebP/AVIF/Format behalten/kleinste Datei, längste Seite
  begrenzen, Metadaten entfernen; geschätzte Ersparnis vorab, Ergebnis als Kopie oder anstelle
  der Originale (die in den Papierkorb wandern).

## Schneller und angenehmer arbeiten

| Idee | Nutzen | Aufwand |
|---|---|---|
| **Fortschritt innerhalb einer Datei** (`ffmpeg -progress`) mit Restzeit | Bei langen Videos sieht man heute nur „1/1“ — wirkt wie eingefroren | S |
| **Hardware-Kodierung** auf dem Mac (VideoToolbox) als Option | H.264/HEVC-Videos mehrfach schneller | S |
| **Fehlgeschlagene erneut versuchen** — nur die Dateien mit ✗ neu starten | Weniger Suchen im Protokoll | S |
| **Vorhandene Ergebnisse überspringen** statt `name01` anzulegen | Abgebrochene Stapel einfach fortsetzen | S |
| **Dauer/Auflösung** als Spalten (Größe gibt es schon), nach dem Lauf „vorher → nachher“ | Sieht sofort, was die Konvertierung spart | M |
| **Doppelklick im Protokoll** öffnet die erzeugte Datei | Ergebnis sofort prüfen | S |
| **Eigener Ausgabeordner** und Namensschema (Präfix/Suffix, Nummerierung) | Ergebnisse direkt dort, wo sie gebraucht werden | M |

## Video

| Idee | Nutzen | Aufwand |
|---|---|---|
| **Standbild exportieren** (Frame an Position X oder das Vorschaubild) | Thumbnails für Kurse/Apps | S |
| **GIF-Export** mit Palette, FPS und Breite | Kurze Animationen für Präsentationen | S |
| **FPS ändern, Ziel-Dateigröße** (z. B. „unter 20 MB“ per Zwei-Pass) | Upload-Limits einhalten | M |
| **Drehen/Spiegeln**, Seitenverhältnis-Zuschnitt (9:16, 1:1) | Hochkant-Videos für Social/App | S |
| **Ein-/Ausblenden** (Fade) für Video und Ton | Saubere Clip-Übergänge | S |
| **Clips zusammenfügen** (mehrere Dateien in Listenreihenfolge) | Passt gut zur neuen Trimm-Ansicht | M |
| **Mehrere Bereiche pro Datei** im Trimmer (Teile ausschneiden) und Zoom in die Zeitleiste | Präzise Schnitte bei langen Aufnahmen | M |

## Audio

| Idee | Nutzen | Aufwand |
|---|---|---|
| **Ein-/Ausblenden** in Sekunden | Kein Knacken am Schnitt | S |
| **Kanäle trennen/zusammenführen**, Mono-Mixdown | Aufnahmen mit Stereomikro bereinigen | S |
| **Pausen in der Mitte kürzen** (auf max. X s) | Sprachaufnahmen straffen | S |

## Bild

| Idee | Nutzen | Aufwand |
|---|---|---|
| **Vorher/Nachher-Vorschau** für Hintergrundentfernung und Farbschlüssel | Einstellungen testen, bevor der Stapel läuft | M |
| **Hintergrundfarbe beim JPG-Export** (Transparenz → Weiß/eigene Farbe) | Transparenz geht heute einfach verloren (oft schwarzer Rand/Hintergrund) | S |
| **Weitere Formate**: HEIC (iPhone) und AVIF als Quelle lesen | iPhone-Fotos direkt verarbeiten | M |
| **Drehen/Spiegeln, Rand/Leinwand, Wasserzeichen** | Häufige Kleinanpassungen | M |
| **Vorher/Nachher-Vergleich** beim Verkleinern (Ausschnitt in Originalgröße) | Stufe sicher wählen | M |

## Organisation und Qualität

| Idee | Nutzen | Aufwand |
|---|---|---|
| **Presets exportieren/importieren** (Datei fürs Team) | Alle arbeiten mit denselben Rezepten | S |
| **Hell/Dunkel-Umschaltung** wie in Content Image Automation | Einheitlich mit den anderen Apps | S |
| **Automatische Tests** (Befehlsbau, Engine-Lauf mit Mini-Dateien) im Repo | Updates sicher ausliefern | M |
| **Hinweis auf fehlende Encoder** der installierten FFmpeg-Version (z. B. libvorbis, libwebp fehlen bei Homebrew) | Verständliche Meldung statt FFmpeg-Fehler | S |
