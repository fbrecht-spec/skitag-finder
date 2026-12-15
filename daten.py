"""Datenabruf: Snowcard Tirol, Open-Meteo, OSRM, Nominatim. Nur Standardbibliothek.

laden() liefert einen vollständigen Stand für alle Tage, schon nach Skigebieten zusammengefasst.
"""
import datetime as dt
import hashlib
import html
import json
import os
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote, urlencode

ROOT = Path(__file__).resolve().parent
CACHE = ROOT / 'cache'
ORTE = ROOT / 'orte.json'
VERLAUF = ROOT / 'verlauf.json'
BERICHTE = ROOT / 'berichte.json'  # neuester bekannter Bericht je Gebiet
CONFIG = json.loads((ROOT / 'config.json').read_text(encoding='utf-8'))
if (ROOT / 'config.lokal.json').exists():  # persönliche Werte, nicht im Repository
    CONFIG.update(json.loads((ROOT / 'config.lokal.json').read_text(encoding='utf-8')))
if os.environ.get('SKITAG_START'):  # z. B. aus einem GitHub-Geheimnis: "lon,lat"
    CONFIG['start'] = [float(x) for x in os.environ['SKITAG_START'].split(',')]
if os.environ.get('SKITAG_START_NAME'):
    CONFIG['start_name'] = os.environ['SKITAG_START_NAME']
START = CONFIG['start']  # lon, lat
TAGE = 16  # heute bis +15
SNOWCARD = 'https://www.snowcard.tirol.at'
AGENT = 'Skitag-Finder/2.0 (personal desktop use)'

# Einträge, die zum selben Skigebiet gehören: werden zu einem Gebiet zusammengefasst
VERBUND = {
    'SkiWelt': ('58', '60', '61', '62', '63', '1834'),
    'Ski Juwel': ('2564', '2546'),
    'Mayrhofen / Tux': ('2982', '2913', '2983', '24', '2985', '25', '2984'),
    'Zillertal Arena': ('2908', '2909', '2912', '2910'),
}


class Abruf:
    """Holt Seiten mit Platten-Cache. Fällt eine Quelle aus, gilt der letzte Stand und wird gemerkt."""

    def __init__(self):
        self.alt = {}  # Quelle -> Zeitpunkt der ältesten ersatzweise benutzten Daten

    def __call__(self, url, ttl, quelle, pause=0):
        # Langlebiges (Orte, Fahrzeiten) getrennt von Kurzlebigem, damit nur Ersteres aufbewahrt werden kann
        path = CACHE / ('lang' if ttl >= 86400 else 'kurz') / hashlib.sha1(url.encode()).hexdigest()
        if path.exists() and time.time() - path.stat().st_mtime < ttl:
            return path.read_text(encoding='utf-8')
        time.sleep(pause)
        try:
            out = subprocess.run(['curl', '-sS', '--fail', '--compressed', '--connect-timeout', '6', '--max-time', '25',
                                  '-A', AGENT, url], capture_output=True, check=True).stdout.decode('utf-8', 'replace')
        except subprocess.CalledProcessError as exc:
            if not path.exists():
                raise RuntimeError(exc.stderr.decode('utf-8', 'replace').strip()) from None
            self.alt[quelle] = min(self.alt.get(quelle, time.time()), path.stat().st_mtime)
            return path.read_text(encoding='utf-8')
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f'.{threading.get_ident()}')
        tmp.write_text(out, encoding='utf-8')
        tmp.replace(path)
        return out


def plain(raw):
    return ' '.join(html.unescape(re.sub(r'<[^>]+>', ' ', raw)).split())


def number(pattern, text):
    m = re.search(pattern, text)
    return float(m[1]) if m else None


def gebiete(fetch):
    page = fetch(SNOWCARD + '/', 86400, 'Snowcard')
    out = []
    for path, name, lat, lon in re.findall(
            r'href="(/skigebiet/[^"]+_\d+)" data-name="([^"]*)" data-lat="([\d.]*)" data-lng="([\d.]*)"', page):
        path = html.unescape(path)
        out.append(dict(id=path.rsplit('_', 1)[1], path=path, name=html.unescape(name),
                        lat=float(lat) if lat else None, lon=float(lon) if lon else None))
    if len(out) < 60:
        raise RuntimeError(f'Snowcard-Liste unvollständig ({len(out)}), Seitenaufbau geändert?')
    return out


def detail_url(g):
    return SNOWCARD + quote(g['path'], safe='/')


def parse_detail(page):
    text = plain(page)
    stamp = re.search(r'Letzte Aktualisierung: (\d\d)\.(\d\d)\., (\d\d:\d\d)', text)
    stand = None
    for year in range(dt.date.today().year, dt.date.today().year - 5, -1) if stamp else ():
        try:
            day = dt.date(year, int(stamp[2]), int(stamp[1]))
        except ValueError:  # 29. Februar
            continue
        if day <= dt.date.today():  # Angabe ohne Jahr: der jüngste mögliche Tag
            stand = day.isoformat()
            break
    status = re.search(r'Skigebiet (open|closed)\b', text)
    last = re.search(r'Letzter Schneefall (\d\d)\.(\d\d)\.(\d{4})', text)
    count = r' Insgesamt: (?:[\d.]+|–) Geöffnet: ([\d.]+)'
    total = r' Insgesamt: ([\d.]+)'
    return dict(
        stand=stand, zeit=stamp[3] if stamp else None,
        status=status[1] if status else None,
        schnee_min=number(r'Schneehöhe Min: (\d+) cm', text),
        schnee_max=number(r'Schneehöhe Min: (?:\d+ cm|–) Max: (\d+) cm', text),
        letzter_schneefall=f'{last[3]}-{last[2]}-{last[1]}' if last else None,
        lifte_offen=number(r'Skilifte' + count, text), lifte=number(r'Skilifte' + total, text),
        pisten_offen=number(r'Pisten' + count, text), pisten=number(r'Pisten' + total, text),
        km_offen=number(r'Pisten \(km\)' + count, text), km=number(r'Pisten \(km\)' + total, text),
    )


def address(fetch, g):
    m = re.search(r'Adresse:(.*?)(?:\+|\d{4} \d{4}|Email|Routenplaner)', plain(fetch(detail_url(g), 86400 * 30, 'Snowcard')))
    return m[1].strip(' ,') if m else ''


def geocode(fetch, query):
    url = 'https://nominatim.openstreetmap.org/search?' + urlencode(dict(q=query, format='json', limit=1,
                                                                         countrycodes='at'))
    # Nutzungsregel Nominatim: höchstens 1 Anfrage je Sekunde
    hits = json.loads(fetch(url, 86400 * 365, 'Ortssuche', pause=1.1))
    return (float(hits[0]['lon']), float(hits[0]['lat'])) if hits else None


def orte(fetch, areas):
    """Anfahrtsziel je Gebiet, einmalig bestimmt und in orte.json gespeichert."""
    known = json.loads(ORTE.read_text(encoding='utf-8')) if ORTE.exists() else {}
    for g in areas:
        if g['id'] in known:
            continue
        addr = address(fetch, g)
        town = re.search(r'\b(\d{4}) ([^,\d]+)', addr)
        parts = [p.strip() for p in addr.split(',') if p.strip()]
        tries = []
        if town and len(parts) > 2:
            tries.append((f'{parts[-2]}, {town[1]} {town[2].strip()}', 'Adresse'))
        if town:
            tries.append((f'{town[1]} {town[2].strip()}', 'Ortsmitte'))
        tries.append((re.sub(r' - .*|/.*', '', g['name']), 'Namenssuche'))
        for query, source in tries:
            point = geocode(fetch, query)
            if point:
                known[g['id']] = dict(name=g['name'], punkt=point, quelle=source)
                break
        print(f"Ort: {g['name']} -> {known.get(g['id'], {}).get('quelle', 'nicht gefunden')}", file=sys.stderr)
        ORTE.write_text(json.dumps(known, ensure_ascii=False, indent=1), encoding='utf-8')
    return known


def routen(fetch, places):
    ids = list(places)
    points = ';'.join('{:.6f},{:.6f}'.format(*p) for p in [START] + [places[i]['punkt'] for i in ids])
    url = f'https://router.project-osrm.org/table/v1/driving/{points}?sources=0&annotations=duration,distance'
    j = json.loads(fetch(url, 86400 * 30, 'Fahrzeit'))
    return {i: dict(min=round(t / 60), km=round(d / 1000))
            for i, t, d in zip(ids, j['durations'][0][1:], j['distances'][0][1:]) if t is not None}


def symbol(sonne, regen, schnee, schwelle):
    """Wettersymbol aus Sonnenanteil (0 bis 1), Regen in mm und Schneefall in cm."""
    if max(regen, schnee) >= schwelle:
        return 'schnee' if schnee >= regen else 'regen'
    return 'sonne' if sonne >= .7 else 'heiter' if sonne >= .3 else 'wolken'


def tageswerte(h, hoehe):
    """Stundenwerte eines Punkts -> {Datum: Werte für 9 bis 16 Uhr}. Neuschnee: 72 h bis 9 Uhr."""
    start = {t[:10]: i for i, t in enumerate(h['time']) if t.endswith('T09:00')}
    out = {}
    for day, i in start.items():
        part = {k: v[i:i + 7] for k, v in h.items()}
        before = h['snowfall'][i - 72:i] if i >= 72 else []
        if any(len(v) < 7 or None in v for v in part.values()):
            continue
        sonne = min(1, sum(part['sunshine_duration']) / (7 * 3600))
        out[day] = dict(
            symbol=symbol(sonne, sum(part['rain']), sum(part['snowfall']), 1),
            stunden=[dict(h=9 + n, temp=part['temperature_2m'][n], symbol=symbol(
                part['sunshine_duration'][n] / 3600, part['rain'][n], part['snowfall'][n], .1)) for n in range(7)],
            hoehe=hoehe, tmin=min(part['temperature_2m']), tmax=max(part['temperature_2m']),
            tmittel=sum(part['temperature_2m']) / 7, boeen=max(part['wind_gusts_10m']),
            sonne=sonne,
            trocken=sum(x < 0.1 for x in part['precipitation']) / 7, regen=sum(part['rain']),
            neu_tag=sum(part['snowfall']), neu_vorher=sum(before) if before and None not in before else None)
    return out


def wetter(fetch, points):
    """points: {Schlüssel: [lon, lat, Höhe]} -> {Schlüssel: {Datum: Werte}}"""
    keys, out = list(points), {}
    for n in range(0, len(keys), 60):
        part = [points[k] for k in keys[n:n + 60]]
        url = 'https://api.open-meteo.com/v1/forecast?' + urlencode(dict(
            latitude=','.join(str(p[1]) for p in part), longitude=','.join(str(p[0]) for p in part),
            elevation=','.join(str(p[2]) if p[2] is not None else 'nan' for p in part),
            timezone='Europe/Berlin', past_days=3, forecast_days=TAGE,
            hourly='temperature_2m,wind_gusts_10m,precipitation,rain,snowfall,sunshine_duration'), safe=',')
        data = json.loads(fetch(url, 3600, 'Wetter'))
        for key, j in zip(keys[n:n + 60], data if isinstance(data, list) else [data]):
            out[key] = tageswerte(j['hourly'], round(j['elevation']))
    return out


def saeubern(r, heute):
    """Plausibilitätsregeln für einen Snowcard-Bericht. Unklare Werte werden None, nie geschätzt."""
    r = dict(r)
    r['aktuell'] = bool(r['stand']) and (dt.date.fromisoformat(heute) - dt.date.fromisoformat(r['stand'])).days <= 3
    if not r['lifte']:
        r['lifte'] = r['lifte_offen'] = None
    if not r['km_offen'] and (r['lifte_offen'] or r['lifte_offen'] is None):
        r['km_offen'] = None  # 0 km bei laufenden oder unbekannten Liften: nicht gepflegt
    if not r['km'] or (r['km_offen'] or 0) > r['km']:
        r['km'] = None
    if not r['schnee_max']:
        r['schnee_min'] = r['schnee_max'] = None
    r['zu'] = not r['km_offen'] and (r['lifte_offen'] == 0 or r['status'] == 'closed')
    r['widerspruch'] = r['status'] == 'closed' and not r['zu']
    return r


def neueste(bekannt, geholt):
    """Je Gebiet der neuere Bericht. Die Snowcard fällt manchmal auf einen alten Stand zurück, der zählt dann nicht."""
    def alter(r):
        return (r['stand'] or '', r['zeit'] or '')
    out = {i: dict(r, behalten=False) for i, r in geholt.items()}
    for i, r in bekannt.items():
        if i not in out or alter(out[i]) < alter(r):
            out[i] = dict(r, behalten=True)
    return out


def berichte_merken(geholt):
    bekannt = json.loads(BERICHTE.read_text(encoding='utf-8')) if BERICHTE.exists() else {}
    out = neueste(bekannt, geholt)
    tmp = BERICHTE.with_suffix('.tmp')
    tmp.write_text(json.dumps(out, ensure_ascii=False, indent=0, sort_keys=True), encoding='utf-8')
    tmp.replace(BERICHTE)
    return out


def veraltet_hinweis(reports):
    """Warnung, wenn viele Berichte älter als 3 Tage sind (sie werden nicht gewertet), sonst None."""
    alt = sum(not r['aktuell'] for r in reports.values())
    if reports and alt > len(reports) * .25:
        return f'{alt} von {len(reports)} Snowcard-Berichten sind älter als 3 Tage. Diese Gebiete werden nicht gewertet.'


def zusammenfassen(areas, reports, places, route):
    """Ein Eintrag je Skigebiet. Im Verbund zählt der vollständigste aktuelle Bericht, der nächste Einstieg zuerst."""
    group = {i: name for name, ids in VERBUND.items() for i in ids}
    buckets = {}
    for g in areas:
        buckets.setdefault(group.get(g['id'], g['name']), []).append(g)
    out = []
    for name, members in buckets.items():
        fresh = [reports[g['id']] for g in members if reports.get(g['id']) and reports[g['id']]['aktuell']]
        best = max(fresh, key=lambda r: (not r['zu'], r['km_offen'] or 0, r['lifte_offen'] or 0), default=None)
        if best:
            snow = max(fresh, key=lambda r: r['schnee_max'] or 0)
            best = dict(best, schnee_min=snow['schnee_min'], schnee_max=snow['schnee_max'],
                        widerspruch=best['widerspruch'] and all(r['status'] == 'closed' for r in fresh))
        entries = sorted((dict(name=re.sub(r' - (SkiWelt|Ski Juwel.*)$', '', g['name']), url=detail_url(g),
                               ziel=places[g['id']]['punkt'], **route[g['id']])
                          for g in members if g['id'] in places and g['id'] in route), key=lambda e: e['min'])
        place = next((places[g['id']] for g in members if 'berg' in places.get(g['id'], {})), None)
        first = members[0]
        berg = place['berg'] if place else [first['lon'], first['lat'], None] if first['lat'] is not None else None
        out.append(dict(id=first['id'], name=name, url=detail_url(first), einstiege=entries, bericht=best,
                        berg=berg, tal=place['tal'] if place else None))
    return out


def schneeverlauf(resorts, heute):
    """Merkt sich die gemeldete Schneehöhe je Tag und ergänzt die Änderung zum letzten früheren Tag (max. 3 Tage)."""
    log = json.loads(VERLAUF.read_text(encoding='utf-8')) if VERLAUF.exists() else {}
    log[heute] = {g['id']: g['bericht']['schnee_max'] for g in resorts
                  if g['bericht'] and g['bericht']['schnee_max'] and not g['bericht'].get('behalten')}
    earlier = [d for d in sorted(log) if d < heute and (dt.date.fromisoformat(heute) - dt.date.fromisoformat(d)).days <= 3]
    for g in resorts:
        old = log[earlier[-1]].get(g['id']) if earlier else None
        now = log[heute].get(g['id'])
        g['schnee_diff'] = dict(cm=now - old, seit=earlier[-1]) if old and now else None
    tmp = VERLAUF.with_suffix('.tmp')
    tmp.write_text(json.dumps(log, indent=0), encoding='utf-8')
    tmp.replace(VERLAUF)


def laden():
    """Vollständiger Stand. Wirft nur, wenn nicht einmal die Gebietsliste verfügbar ist."""
    fetch, warn, heute = Abruf(), [], dt.date.today().isoformat()

    def safe(label, fn):
        try:
            return fn()
        except Exception as exc:
            print(f'{label}: {type(exc).__name__}: {exc}', file=sys.stderr)
            warn.append(label)
            return {}

    areas = gebiete(fetch)
    with ThreadPoolExecutor(8) as pool:
        places = safe('Anfahrtsziele', lambda: orte(fetch, areas))
        route = pool.submit(safe, 'Fahrzeiten', lambda: routen(fetch, places))
        raw = list(pool.map(lambda g: safe('Bericht ' + g['name'], lambda: parse_detail(
            fetch(detail_url(g), 1800, 'Snowcard'))), areas))
    if sum(not r or r['stand'] is None or r['lifte'] is None for r in raw) > len(raw) * .25:
        warn.append('Viele Snowcard-Berichte sind unlesbar, vermutlich wurde die Seite umgebaut')
    for g, r in zip(areas, raw):
        if r and g['id'] == '2911':  # Gerlosstein zeigt die Zahlen der ganzen Zillertal Arena
            r.update(lifte_offen=None, lifte=None, km_offen=None, km=None)
    geholt = {g['id']: r for g, r in zip(areas, raw) if r}
    roh = safe('Gemerkte Berichte', lambda: berichte_merken(geholt)) or geholt
    reports = {g['id']: saeubern(roh[g['id']], heute) for g in areas if g['id'] in roh}
    behalten = sum(r['aktuell'] and r.get('behalten', False) for r in reports.values())
    if behalten > len(reports) * .1:
        warn.append(f'Die Snowcard zeigt gerade ältere Werte als zuvor. Für {behalten} Einträge gilt der letzte neuere Bericht.')
    if veraltet_hinweis(reports):
        warn.append(veraltet_hinweis(reports))
    resorts = zusammenfassen(areas, reports, places, route.result())
    points = {(g['id'], k): g[k] for g in resorts for k in ('berg', 'tal') if g[k]}
    weather = safe('Wetter', lambda: wetter(fetch, points))
    for g in resorts:
        g['wetter'] = weather.get((g['id'], 'berg'), {})
        g['wetter_tal'] = weather.get((g['id'], 'tal'), {})
    safe('Schneeverlauf', lambda: schneeverlauf(resorts, heute))
    for source, stamp in fetch.alt.items():
        warn.append(f'{source} nicht erreichbar, Stand von {dt.datetime.fromtimestamp(stamp):%d.%m. %H:%M} Uhr')
    return dict(heute=heute, geladen=time.time(), warnungen=warn, gebiete=resorts)
