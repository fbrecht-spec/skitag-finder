"""python3 bauen.py [Ordner]  erzeugt die fertige Seite (index.html, bewertung.js, daten.json, Symbol) zum Veröffentlichen."""
import json
import shutil
import sys
from pathlib import Path

import app
import daten

ziel = Path(sys.argv[1] if len(sys.argv) > 1 else 'site')
ziel.mkdir(parents=True, exist_ok=True)
stand = daten.laden()
if len(stand['gebiete']) < 60 or not any(g['wetter'] for g in stand['gebiete']):
    sys.exit('Abbruch: zu wenige Daten, die bestehende Seite bleibt unverändert.')
(ziel / 'daten.json').write_text(json.dumps(app.veroeffentlichen(stand), ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
for name, _ in app.DATEIEN.values():
    shutil.copy(daten.ROOT / name, ziel / name)
(ziel / '.nojekyll').touch()
print(f"{len(stand['gebiete'])} Gebiete, Warnungen: {stand['warnungen'] or 'keine'}")
