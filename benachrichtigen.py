"""python3 benachrichtigen.py site/daten.json  schickt Push-Nachrichten über ntfy.sh.

- Pulveralarm: morgen viel Neuschnee und Sonne in einem offenen Gebiet in Reichweite.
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


def faktor(datum, config):
    v, tag = config['verkehr'], dt.date.fromisoformat(datum).weekday()  # 5 = Samstag
    ferien = any(a <= datum <= b for a, b in config['ferien'])
    return max(1, v['samstag'] if tag == 5 else 1, v['sonntag'] if tag == 6 else 1, v['ferien'] if ferien else 1)


def pulver(stand, datum, regel):
    """[(Gebiet, Neuschnee cm, Sonne 0..1, Minuten)] für den Tag, beste zuerst."""
    heute = dt.date.fromisoformat(stand['heute'])
    f, out = faktor(datum, stand['config']), []
    for g in stand['gebiete']:
        r, w = g.get('bericht'), g['wetter'].get(datum)
        if not (r and w and g['einstiege']) or r.get('zu') or (g.get('snowcard') or {}).get('nur_fahrt'):
            continue
        if not r['stand'] or (heute - dt.date.fromisoformat(r['stand'])).days > 3:
            continue
        minuten = round(g['einstiege'][0]['min'] * f)
        neu = (w['neu_vorher'] or 0) + w['neu_tag']
        if minuten <= regel['max_min'] and neu >= regel['neuschnee_cm'] and w['sonne'] >= regel['sonne'] and w['regen'] < 1:
            out.append((g['name'], neu, w['sonne'], minuten))
    return sorted(out, key=lambda x: -(x[1] * x[2]))


def senden(topic, titel, text, link, tags, prio='default'):
    subprocess.run(['curl', '-sS', '--fail', '--max-time', '20', '-H', f'Title: {titel}', '-H', f'Tags: {tags}',
                    '-H', f'Priority: {prio}', '-H', f'Click: {link}', '-d', text, f'https://ntfy.sh/{topic}'],
                   check=True, capture_output=True)


def nachrichten(stand, jetzt, gesendet, seite):
    """Liste (Schlüssel, Titel, Text, Tags, Priorität) der noch nicht gesendeten Nachrichten."""
    regel = stand['config'].get('push', dict(max_min=150, neuschnee_cm=20, sonne=.6))
    out = []
    morgen = (jetzt.date() + dt.timedelta(days=1)).isoformat()
    treffer = pulver(stand, morgen, regel)
    if treffer:
        tag = dt.date.fromisoformat(morgen).strftime('%d.%m.')
        zeilen = [f'{n}: {neu:.0f} cm neu, {s * 100:.0f} % Sonne, {m} min' for n, neu, s, m in treffer[:3]]
        out.append((f'pulver-{morgen}', f'Pulveralarm für morgen, {tag}', '\n'.join(zeilen), 'snowflake,sunny', 'high'))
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
