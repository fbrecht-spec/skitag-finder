"""python3 benachrichtigen.py site/daten.json  schickt Push-Nachrichten über ntfy.sh.

Der Pulveralarm steht nur in der App (bewertung.js, pulveralarm), nicht als Push.
- Störung: eine Datenquelle fehlt oder liefert Veraltetes.
Jede Nachricht nur einmal (gesendet.json), nur zwischen 7 und 21 Uhr. Ohne NTFY_TOPIC passiert nichts.
"""
import datetime as dt
import json
import os
import subprocess
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
GESENDET = ROOT / 'gesendet.json'
STOERUNG = ('nicht verfügbar', 'nicht erreichbar', 'geändert', 'älter als 3 Tage', 'kein Snowcard-Eintrag', 'unlesbar')


def senden(topic, titel, text, link, tags, prio='default'):
    subprocess.run(['curl', '-sS', '--fail', '--max-time', '20', '-H', f'Title: {titel}', '-H', f'Tags: {tags}',
                    '-H', f'Priority: {prio}', '-H', f'Click: {link}', '-d', text, f'https://ntfy.sh/{topic}'],
                   check=True, capture_output=True)


def nachrichten(stand, jetzt, gesendet, seite):
    """Liste (Schlüssel, Titel, Text, Tags, Priorität) der noch nicht gesendeten Nachrichten."""
    out = []
    for w in stand['warnungen']:
        if any(s in w for s in STOERUNG):
            out.append((f'stoerung-{jetzt.date()}-{w[:40]}', 'Skitag-Finder: Datenproblem', w, 'warning', 'low'))
    return [n for n in out if n[0] not in gesendet]


def main():
    topic = os.environ.get('NTFY_TOPIC')
    if not topic:
        print('Kein NTFY_TOPIC gesetzt, keine Nachrichten.')
        return
    jetzt = dt.datetime.now(ZoneInfo('Europe/Berlin'))
    if not 7 <= jetzt.hour < 21:
        print('Nachtruhe, keine Nachrichten.')
        return
    stand = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
    gesendet = json.loads(GESENDET.read_text(encoding='utf-8')) if GESENDET.exists() else {}
    grenze = (jetzt.date() - dt.timedelta(days=14)).isoformat()
    gesendet = {k: v for k, v in gesendet.items() if v >= grenze}
    seite = os.environ.get('SEITE', '')
    for key, titel, text, tags, prio in nachrichten(stand, jetzt, gesendet, seite):
        try:
            senden(topic, titel, text, seite, tags, prio)
            gesendet[key] = jetzt.date().isoformat()
            print('Gesendet:', titel)
        except subprocess.CalledProcessError as exc:
            print('Senden fehlgeschlagen:', exc.stderr.decode(errors='replace'), file=sys.stderr)
    GESENDET.write_text(json.dumps(gesendet, ensure_ascii=False, indent=0), encoding='utf-8')


if __name__ == '__main__':
    main()
