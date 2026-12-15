# Skitag-Finder

Bestes Skigebiet der Snow Card Tirol für einen Tag, ab München. Läuft lokal auf dem Mac oder als Seite auf GitHub Pages.

Start: Doppelklick auf `Start.command` (oder `python3 app.py`), dann http://127.0.0.1:8765/

- `daten.py`  Abruf, Zwischenspeicher, Plausibilitätsregeln, Verbünde, Schneeverlauf
- `bewertung.js`  Filter, Punkte, Profile, Begründung (läuft in der Seite, Tests: `node --test`)
- `app.py`  lokaler Server, aktualisiert alle 30 Minuten im Hintergrund
- `bauen.py`  erzeugt die Seite zum Veröffentlichen (`python3 bauen.py site`)
- `.github/workflows/`  Zeitplan: holt alle 30 Minuten Daten und veröffentlicht über GitHub Pages
- `index.html`  Oberfläche mit Panorama, Wettersymbolen und Karte (alles eingebettet, keine fremden Skripte)
- `berichte.json`  neuester bekannter Bericht je Gebiet (entsteht von selbst), ältere Werte der Snowcard ersetzen ihn nicht
- `config.json`  Verkehrszuschläge (pauschale Schätzung), bayerische Ferien bis Ostern 2027, Startort München
- `config.lokal.json`  dein echter Startort, nur lokal (steht in `.gitignore`)
- `orte.json`  je Gebiet: Anfahrtsziel `punkt` [lon, lat], Berg- und Talpunkt [lon, lat, Höhe]
- `verlauf.json`  gemeldete Schneehöhe je Tag, entsteht beim Benutzen
- `cache/`  Zwischenspeicher, darf gelöscht werden

Prüfen: `python3 app.py --check` zeigt fehlende Werte je Gebiet, `python3 -m unittest` startet die Tests.

Hintergrund zum Umbau: [PLAN.md](PLAN.md)

## Auf dem iPhone (GitHub Pages)

Einmalig einrichten, danach läuft alles von selbst:

1. Neues **öffentliches** Repository auf github.com anlegen, z. B. `skitag-finder` (Pages ist in kostenlosen Konten nur für öffentliche Repositories verfügbar).
2. Unter *Settings, Secrets and variables, Actions* zwei Secrets anlegen:
   `SKITAG_START` = `LÄNGE,BREITE` (Längengrad,Breitengrad deines Startorts, z. B. von Google Maps kopiert) und
   `SKITAG_START_NAME` = Name deines Startorts, wie er in der Seite stehen soll. Sie erscheinen nirgends im Repository.
3. Unter *Settings, Pages* bei *Source* **GitHub Actions** wählen.
4. Code hochladen (`git push`). Der erste Lauf startet von selbst, danach alle 30 Minuten.
5. Die Adresse steht unter *Actions* im Lauf „veröffentlichen“, meist `https://NAME.github.io/skitag-finder/`.
6. In Safari öffnen, *Teilen*, *Zum Home-Bildschirm*.

Hinweise: GitHub schaltet Zeitpläne in öffentlichen Repositories nach 60 Tagen ohne Aktivität ab. Dann unter *Actions* einmal wieder aktivieren.
Die Seite ist für jeden mit der Adresse erreichbar, sie enthält nur öffentliche Daten und deinen Startort-Namen, nicht die Koordinaten.
