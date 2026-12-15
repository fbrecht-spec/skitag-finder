# Skitag-Finder v2: Plan

Stand 15.12.2026: umgesetzt.

Ziel: schneller, robuster, genauer in der Bewertung, bequemer in der Bedienung.
Weiterhin nur Python-Standardbibliothek und `curl`, nur lokal, keine Veröffentlichung.

## Schwächen von v1
1. **Wartezeit:** Sind die Zwischenspeicher abgelaufen (Snowcard 30 min, Wetter 60 min), wartet man auf 95 Seiten. Jedes neue Datum lädt das Wetter neu.
2. **Ausfälle:** Ist eine Quelle weg, fehlen die Werte, obwohl ältere auf der Platte liegen. Ein geändertes Seitenlayout fällt nicht auf.
3. **Ungetestete Regeln:** Plausibilitätsprüfungen und Bewertung stecken im Browser-Code.
4. **Bewertung:** Temperatur fehlt. Unbekannte Schneehöhe zählt als 0 cm und benachteiligt z. B. Kitzbühel. Im Verbund gewinnt der Einstieg mit den meisten Punkten.
5. **Wetterhöhe:** Die Snowcard-Koordinaten liegen teils am Berg, teils im Tal (SkiWelt 748 m, Hochfügen 2281 m). Der Vergleich ist dadurch schief.
6. **Anfahrt:** Kein Zuschlag für Wochenenden und Ferien.
7. **Bedienung:** Keine Wochenübersicht, keine Favoriten, kein Ausblenden.

## Aufbau
| Datei | Aufgabe |
|---|---|
| `daten.py` | Quellen abrufen, Zwischenspeicher, Plausibilitätsregeln, Verlauf |
| `bewertung.py` | Filter, Punkte, Verbünde, Begründung |
| `app.py` | Server, Aktualisierung im Hintergrund |
| `index.html` | nur Oberfläche |
| `config.json` | Startort, Verkehrszuschläge, Ferien |
| `orte.json` | Anfahrtsziele, Berg- und Talpunkte |
| `test_skitag.py` | Tests |

## Schritte
1. **Daten:** Wetter einmal für alle Tage laden, bei Ausfall alte Daten mit Altersangabe, Warnung bei geändertem Seitenlayout.
2. **Wetter am Berg:** einheitliche Höhe im Skigebiet statt zufälliger Koordinate, dazu Talwert für den Inversionshinweis.
3. **Verlauf:** Schneehöhe täglich speichern, Veränderung anzeigen.
4. **Bewertung:** Temperatur, Regen, fehlende Werte neutral mit Hinweis, Verkehrszuschlag als Schätzung, Voreinstellungen (Ausgewogen, Sonne, Pulver, Kurze Anfahrt), Begründung je Treffer.
5. **Oberfläche:** Wochenstreifen mit bestem Gebiet je Tag, kompakte Karten, Favoriten, Ausblenden, Handy-Ansicht.
6. **Prüfung:** Tests, Antwortzeiten messen, Ausfall simulieren, Browser in breiter und schmaler Ansicht.

## Nicht enthalten
Live-Verkehr (braucht API-Schlüssel), Pistenschwierigkeit (liefert die Snowcard nicht), Kartenansicht, Zugriff vom Handy (hieße, die App im Netzwerk zu öffnen).
