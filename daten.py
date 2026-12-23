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
if os.environ.get('GOOGLE_PLACES_KEY'):  # Browser-Schlüssel, nur für die eigene Seite freigegeben
    CONFIG['google_key'] = os.environ['GOOGLE_PLACES_KEY']
if os.environ.get('SKITAG_START_NAME'):
    CONFIG['start_name'] = os.environ['SKITAG_START_NAME']
START = CONFIG['start']  # lon, lat
TAGE = 16  # heute bis +15
SNOWCARD = 'https://www.snowcard.tirol.at'
AGENT = 'Skitag-Finder/2.0 (personal desktop use)'

OSM = ROOT / 'osm.json'  # Pisten, Hütten und Lifte aus OpenStreetMap, erzeugt von osm.py

# Per Lift verbundene Einträge werden zu einem Gebiet: Name -> (Muster für die Snowcard-Namen, erwartete Anzahl).
# Zuordnung über Namen, weil die Snowcard ihre Kennnummern gelegentlich ändert.
VERBUND = {
    'SkiWelt': (r' - SkiWelt$', 6),
    'Ski Juwel': (r' - Ski Juwel', 2),
    'Mayrhofen / Tux': (r'^(Mayrhofen|Mayrhofen-Finkenberg-Rastkogel-Eggalm|Finkenberg|Finkenberger Almbahnen'
                        r'|Rastkogel|Rastkogelbahnen|Eggalm)$', 7),
    'Zillertal Arena': (r'^(Zell am Ziller|Gerlos|Königsleiten|Hochkrimml)( - Zillertal Arena)?$', 4),
    'Kitzbühel (KitzSki)': (r'^(Kitzbühel|Mittersill - Paß Thurn - Kitzbühel)$', 2),
    'Hochzillertal-Hochfügen': (r'^(Hochzillertal-Kaltenbach|Hochfügen)$', 2),
}

# Besondere Benutzungsbedingungen der Snow Card (Startseite). Ändert sich der Abschnitt, warnt die App.
SNOWCARD_NUR_FAHRT = r'^Tiroler Zugspitzbahn$'
SNOWCARD_HINWEIS = {
    r'^Ischgl': 'An Konzerttagen in Ischgl und Samnaun gilt die Snow Card nicht',
    r'^Innsbruck Nordkettenbahnen': 'Die Hungerburgbahn (Standseilbahn aus der Stadt) ist nicht in der Snow Card enthalten',
}
SNOWCARD_BEDINGUNGEN = 'baa9c492'  # Prüfsumme des Abschnitts, siehe bedingungen()


def verbund(name):
    return next((v for v, (muster, _) in VERBUND.items() if re.search(muster, name)), None)


def bedingungen(page):
    """Prüfsumme der Besonderen Benutzungsbedingungen (ohne wechselnde Termine und Preise)."""
    t = plain(page)
    m = re.search(r'Besondere Benutzungsbedingungen(.*?)Die Snow Card Tirol dient', t)
    if not m:
        return None
    kern = re.sub(r'Hinweis zum Ski-Weltcup.*', '', m[1])
    return hashlib.sha1(re.sub(r'[\d€.,()]', '', kern).encode()).hexdigest()[:8]


class Abruf:
    """Holt Seiten mit Platten-Cache. Fällt eine Quelle aus, gilt der letzte Stand und wird gemerkt."""

    def __init__(self):
        self.alt = {}  # Quelle -> Zeitpunkt der ältesten ersatzweise benutzten Daten

    def __call__(self, url, ttl, quelle, pause=0, dauer=25):
        # Langlebiges (Orte, Fahrzeiten) getrennt von Kurzlebigem, damit nur Ersteres aufbewahrt werden kann
        # Wetter eigens, damit es auf GitHub zwischen den Läufen erhalten bleibt (Open-Meteo-Tageslimit)
        ordner = 'lang' if ttl >= 86400 else 'wetter' if quelle == 'Wetter' else 'kurz'
        path = CACHE / ordner / hashlib.sha1(url.encode()).hexdigest()
        if path.exists() and time.time() - path.stat().st_mtime < ttl:
            return path.read_text(encoding='utf-8')
        time.sleep(pause)
        try:
            out = subprocess.run(['curl', '-sSL', '--fail', '--compressed', '--connect-timeout', '6', '--max-time', str(dauer),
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
    namen = {v['name']: v for v in known.values()}
    for g in areas:
        if g['id'] not in known and g['name'] in namen:  # Snowcard hat die Nummer geändert
            known[g['id']] = namen[g['name']]
            ORTE.write_text(json.dumps(known, ensure_ascii=False, indent=1), encoding='utf-8')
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
        nacht = h['temperature_2m'][i - 9:i] if i >= 9 else []
        if any(len(v) < 7 or None in v for k, v in part.items() if k not in ('visibility', 'cloud_cover_low', 'snow_depth')):
            continue
        sicht = part.get('visibility') or []
        sicht = sum(x >= 3000 for x in sicht) / 7 if len(sicht) == 7 and None not in sicht else None
        sonne = min(1, sum(part['sunshine_duration']) / (7 * 3600))
        out[day] = dict(
            symbol=symbol(sonne, sum(part['rain']), sum(part['snowfall']), 1),
            stunden=[dict(h=9 + n, temp=part['temperature_2m'][n], symbol=symbol(
                part['sunshine_duration'][n] / 3600, part['rain'][n], part['snowfall'][n], .1)) for n in range(7)],
            hoehe=hoehe, tmin=min(part['temperature_2m']), tmax=max(part['temperature_2m']),
            tmittel=sum(part['temperature_2m']) / 7, boeen=max(part['wind_gusts_10m']),
            sonne=sonne,
            trocken=sum(x < 0.1 for x in part['precipitation']) / 7, regen=sum(part['rain']),
            neu_tag=sum(part['snowfall']), neu_vorher=sum(before) if before and None not in before else None,
            sicht=sicht, nacht_min=min(nacht) if nacht and None not in nacht else None,
            # Modellschnee ohne Kunstschnee: nur zur Anzeige, wenn das Gebiet keine Schneehöhe meldet
            schnee_modell=round(part['snow_depth'][3] * 100) if part.get('snow_depth') and part['snow_depth'][3] is not None else None)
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
            hourly='temperature_2m,wind_gusts_10m,precipitation,rain,snowfall,sunshine_duration,visibility,cloud_cover_low,snow_depth'), safe=',')
        # 160 Punkte über 19 Tage zählen bei Open-Meteo als etwa 320 Abrufe: alle 2 Stunden bleibt unter 10.000 am Tag
        data = json.loads(fetch(url, 2 * 3600 - 300, 'Wetter'))
        for key, j in zip(keys[n:n + 60], data if isinstance(data, list) else [data]):
            out[key] = tageswerte(j['hourly'], round(j['elevation']))
    return out


# --- Wetterkarte Österreich: Stundenwetter 10 bis 15 Uhr an festen Orten -----------------------------------
KARTE_ORTE = [('Bregenz', 9.75, 47.50), ('Bludenz', 9.82, 47.15), ('Reutte', 10.72, 47.49), ('Landeck', 10.57, 47.14),
              ('Sölden', 11.01, 46.97), ('Innsbruck', 11.39, 47.27), ('Mayrhofen', 11.86, 47.17), ('Kitzbühel', 12.39, 47.45),
              ('Lienz', 12.77, 46.83), ('Zell am See', 12.80, 47.32), ('Salzburg', 13.04, 47.80), ('Bischofshofen', 13.22, 47.42),
              ('Spittal', 13.50, 46.80), ('Tamsweg', 13.81, 47.13), ('Bad Ischl', 13.62, 47.71), ('Schladming', 13.69, 47.39),
              ('Villach', 13.85, 46.61), ('Klagenfurt', 14.31, 46.62), ('Linz', 14.29, 48.31), ('Steyr', 14.42, 48.04),
              ('Freistadt', 14.50, 48.51), ('Judenburg', 14.66, 47.17), ('Leoben', 15.09, 47.38), ('Graz', 15.44, 47.07),
              ('Zwettl', 15.17, 48.60), ('St. Pölten', 15.63, 48.20), ('Mariazell', 15.32, 47.77), ('Leibnitz', 15.54, 46.78),
              ('Wr. Neustadt', 16.24, 47.81), ('Wien', 16.37, 48.21), ('Hollabrunn', 16.08, 48.56), ('Eisenstadt', 16.52, 47.85),
              ('Oberwart', 16.20, 47.29), ('Mistelbach', 16.57, 48.57)]


def wetterkarte(fetch):
    """{orte: [[Name, lon, lat]], tage: {Datum: [[[Symbol, Temperatur] je Stunde 10 bis 15] je Ort]}}"""
    url = 'https://api.open-meteo.com/v1/forecast?' + urlencode(dict(
        latitude=','.join(str(o[2]) for o in KARTE_ORTE), longitude=','.join(str(o[1]) for o in KARTE_ORTE),
        timezone='Europe/Berlin', forecast_days=TAGE, hourly='temperature_2m,sunshine_duration,rain,snowfall'), safe=',')
    data = json.loads(fetch(url, 2 * 3600 - 300, 'Wetter'))
    tage = {}
    for n, j in enumerate(data):
        h = j['hourly']
        for i, t in enumerate(h['time']):
            if not 10 <= int(t[11:13]) <= 15 or None in (h['temperature_2m'][i], h['sunshine_duration'][i]):
                continue
            tag = tage.setdefault(t[:10], [[None] * 6 for _ in KARTE_ORTE])
            tag[n][int(t[11:13]) - 10] = [symbol(h['sunshine_duration'][i] / 3600, h['rain'][i] or 0, h['snowfall'][i] or 0, .1),
                                          round(h['temperature_2m'][i])]
    return dict(orte=[[o[0], o[1], o[2]] for o in KARTE_ORTE], tage=tage)


def saeubern(r, heute):
    """Plausibilitätsregeln für einen Snowcard-Bericht. Unklare Werte werden None, nie geschätzt."""
    r = dict(r)
    r['aktuell'] = bool(r['stand']) and (dt.date.fromisoformat(heute) - dt.date.fromisoformat(r['stand'])).days <= 3
    if not r['lifte']:
        r['lifte'] = r['lifte_offen'] = None
    if not r['km_offen'] and (r['lifte_offen'] or r['lifte_offen'] is None):
        r['km_offen'] = None  # 0 km bei laufenden oder unbekannten Liften: nicht gepflegt
    if r['km'] and r['lifte'] and r['lifte'] >= 10 and r['km'] < r['lifte'] * .5:
        r['km'] = r['km_offen'] = None  # z. B. Kitzbühel: 4,7 km bei 57 Liften, sicher falsch gemeldet
    if not r['km'] or (r['km_offen'] or 0) > r['km']:
        r['km'] = None
    if not r['schnee_max']:
        r['schnee_min'] = r['schnee_max'] = None
    # Offene Lifte zählen mehr als der Status: die Snowcard zeigt abends nach Liftschluss oft „closed“
    r['zu'] = not r['km_offen'] and (r['lifte_offen'] == 0 or (r['status'] == 'closed' and not r['lifte_offen']))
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
    bekannt = {k: v for k, v in bekannt.items() if not k.isdigit()}  # früher nach Snowcard-Nummer gespeichert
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


def verbund_bericht(fresh):
    """Ein Bericht für mehrere Einträge. Snowcard- und skiinfo-Berichte werden nicht vermischt: skiinfo meldet im
    Verbund meist das ganze Gebiet, die Snowcard oft nur den Ort. Die Snowcard-Summe gilt, solange sie offene
    Kilometer hat; sonst ein skiinfo-Bericht, der das ganze Gebiet abdeckt."""
    if not fresh:
        return None
    karte = [r for r in fresh if r.get('quelle') != 'skiinfo']
    info = [r for r in fresh if r.get('quelle') == 'skiinfo']
    if karte and info:
        a = _verbund_bericht(karte)
        b = max(info, key=lambda r: (r['stand'] or '', r['lifte_offen'] or 0))
        deckt = b['lifte'] and a['lifte'] and b['lifte'] >= .8 * a['lifte']
        if not a['km_offen'] and deckt and (b['stand'] or '') > (a['stand'] or ''):
            return b
        return a
    return _verbund_bericht(fresh)


def _verbund_bericht(fresh):
    """Melden alle das ganze Gebiet (gleiche Liftzahl) oder einer das Ganze, zählt der beste.
    Melden sie Teilgebiete, werden Lifte und Kilometer addiert."""
    beste = max(fresh, key=lambda r: (not r['zu'], r['km_offen'] or 0, r['lifte_offen'] or 0))
    gesamt = [r['lifte'] for r in fresh if r['lifte']]
    if len(fresh) == 1 or len(set(gesamt)) <= 1:
        return beste
    # Ein Eintrag meldet das Ganze, wenn er etwa so viele Lifte hat wie alle übrigen zusammen
    ganz = [r for r in fresh if r['lifte'] and len(gesamt) > 2 and .8 <= r['lifte'] / max(1, sum(gesamt) - r['lifte']) <= 1.25]
    if ganz:
        return max(ganz, key=lambda r: (not r['zu'], r['km_offen'] or 0, r['lifte_offen'] or 0))

    def summe(k):
        werte = [r[k] for r in fresh if r[k] is not None]
        return sum(werte) if werte else None
    return dict(beste, lifte_offen=summe('lifte_offen'), lifte=summe('lifte'), km_offen=summe('km_offen'),
                km=summe('km'), zu=all(r['zu'] for r in fresh), widerspruch=False,
                stand=min(r['stand'] for r in fresh), summe=len(fresh))


def verbund_quellen(members, karte, info):
    """Verbund: Snowcard-Orte und skiinfo-Einträge getrennt zusammenrechnen, dann die vollständigere Summe nehmen.
    Die Snowcard gewinnt, wenn sie alle Orte aktuell meldet oder mindestens 70 % der skiinfo-Lifte abdeckt."""
    a_list = [karte[g['name']] for g in members if karte.get(g['name'], {}).get('aktuell')]
    b_list = list({(r['lifte_offen'], r['lifte']): r for g in members
                   for r in [info.get(g['name'])] if r and r['aktuell'] and r['lifte']}.values())
    a = _verbund_bericht(a_list) if a_list else None
    b = _verbund_bericht(b_list) if b_list else None
    if a and (not b or len(a_list) == len(members) or (a['lifte'] or 0) >= .7 * b['lifte']):
        return a
    return b


def zusammenfassen(areas, reports, places, route, quellen=None):
    """Ein Eintrag je Skigebiet. Im Verbund zählt der vollständigste aktuelle Bericht, der nächste Einstieg zuerst."""
    buckets = {}
    for g in areas:
        buckets.setdefault(verbund(g['name']) or g['name'], []).append(g)
    out = []
    for name, members in buckets.items():
        fresh = [reports[g['name']] for g in members if reports.get(g['name']) and reports[g['name']]['aktuell']]
        best = verbund_bericht(fresh)
        if len(members) > 1 and quellen:
            best = verbund_quellen(members, *quellen) or best
        if best:
            snow = max(fresh, key=lambda r: r['schnee_max'] or 0)
            best = dict(best, schnee_min=snow['schnee_min'], schnee_max=snow['schnee_max'],
                        widerspruch=best['widerspruch'] and all(r['status'] == 'closed' for r in fresh))
        entries = sorted((dict(name=re.sub(r' - (SkiWelt|Ski Juwel.*|Zillertal Arena|Kitzbühel)$', '', g['name']),
                               url=detail_url(g), ziel=places[g['id']]['punkt'], **route[g['id']])
                          for g in members if g['id'] in places and g['id'] in route), key=lambda e: e['min'])
        place = next((places[g['id']] for g in members if 'berg' in places.get(g['id'], {})), None)
        first = members[0]
        berg = place['berg'] if place else [first['lon'], first['lat'], None] if first['lat'] is not None else None
        out.append(dict(id=name, name=name, url=detail_url(first), einstiege=entries, bericht=best,
                        mitglieder=[g['name'] for g in members], berg=berg, tal=place['tal'] if place else None))
    return out


# --- skiinfo.de: zweite Quelle für Lifte und Schnee, dazu Saisondauer -------------------------------------
SKIINFO = 'https://www.skiinfo.de'
MONATE = dict(Jan=1, Feb=2, Mär=3, Mar=3, Apr=4, Mai=5, Jun=6, Jul=7, Aug=8, Sep=9, Okt=10, Nov=11, Dez=12)
FUELLWORTE = {'skiwelt', 'ski', 'juwel', 'zillertal', 'arena', 'bergbahnen', 'bergbahn', 'skigebiet', 'skilifte',
              'lifte', 'im', 'in', 'i', 'tirol', 'the', 'und', 'am', 'an', 'der', 'die', 'das', 'seilbahn', 'seilbahnen'}


def woerter(name):
    return {w for w in re.findall(r'[a-zäöüß]+', name.lower()) if w not in FUELLWORTE and len(w) > 1}


def letzter_tag(tag, monat, heute):
    """Datum ohne Jahr -> jüngster möglicher Tag bis heute."""
    for jahr in (heute.year, heute.year - 1):
        try:
            d = dt.date(jahr, monat, tag)
        except ValueError:
            continue
        if d <= heute:
            return d
    return None


def skiinfo_liste(page):
    rows = []
    for href, name, cells in re.findall(r'<th[^>]*>\s*<a[^>]*href="(/tirol/[^"]+/schneehoehen-schneebericht)"[^>]*>'
                                        r'(.*?)</a>\s*</th>(.*?)</tr>', page, re.S):
        tds = [plain(x) for x in re.findall(r'<td[^>]*>(.*?)</td>', cells, re.S)]
        if len(tds) < 2:
            continue
        schnee = re.findall(r'\d+', tds[0])
        lifte = re.match(r'(\d+) / (\d+)', tds[1])
        rows.append(dict(name=plain(name), url=SKIINFO + href,
                         schnee_min=float(schnee[0]) if schnee else None, schnee_max=float(schnee[-1]) if schnee else None,
                         lifte_offen=float(lifte[1]) if lifte else None, lifte=float(lifte[2]) if lifte else None))
    return rows


def skiinfo_detail(page, heute):
    t = plain(page)
    m = re.search(r'Zuletzt aktualisiert: (\d+)\. (\w{3})', t)
    stand = letzter_tag(int(m[1]), MONATE.get(m[2]), heute) if m and MONATE.get(m[2]) else None
    saison = {}
    for key, label in (('start', 'Saisonstart'), ('ende', 'Saison bis')):
        s = re.search(r'(\d+)\. (\w{3})\w* Vsl\. ' + label, t)
        if s and MONATE.get(s[2]):
            saison[key] = (int(s[1]), MONATE[s[2]])
    if len(saison) == 2:  # Saison läuft über den Jahreswechsel
        jahr = heute.year if heute.month >= 8 else heute.year - 1
        (t1, m1), (t2, m2) = saison['start'], saison['ende']
        saison = dict(start=dt.date(jahr + (m1 < 8), m1, t1).isoformat(), ende=dt.date(jahr + (m2 < 8), m2, t2).isoformat())
        if saison['ende'] < heute.isoformat():  # Angaben der Vorsaison
            saison = None
    else:
        saison = None
    return dict(stand=stand.isoformat() if stand else None, saison=saison)


# Saisonzeiten von Hand für Gebiete ohne skiinfo-Eintrag
SAISON = json.loads((ROOT / 'saison.json').read_text(encoding='utf-8')) if (ROOT / 'saison.json').exists() else {}

# Snowcard-Name -> skiinfo-Name, wo die Namen zu verschieden sind (von Hand geprüft, Dezember 2026)
SKIINFO_NAMEN = {
    'Bergbahnen Pillersee - Buchensteinwand - St. Ulrich': 'Buchensteinwand', 'Bergwelt Hahnenkamm': 'Reutte Hahnenkamm',
    'Elferbahnen Neustift': 'Elferlifte Neustift', 'Fendels - Ried - Prutz': 'Fendels', 'Glungezerbahn': 'Glungezer',
    'Gschwandtkopflifte': 'Seefeld - Gschwandtkopf', 'Hochalmlifte Christlum - Achenkirch': 'Achensee - Christlum',
    'Innsbruck Nordkettenbahnen': 'Innsbruck - Nordkette', 'Karwendel-Bergbahn - Pertisau': 'Achensee - Pertisau',
    'Kössen': 'Hochkössen', 'Lienz Zettersfeld': 'Lienzer Bergbahnen - Zettersfeld - Hochstein', 'Muttereralmbahn': 'Muttereralm',
    'Nesselwängle im Tannheimer Tal': 'Nesselwängle', 'Obertilliacher Bergbahnen': 'Obertilliach - Golzentipp',
    'Patscherkofelbahn': 'Innsbruck Igls - Patscherkofel', 'Rofan Seilbahn - Maurach': 'Achensee - Maurach',
    'Skigebiet Yappys Winterland Kirchdorf': 'Kirchdorf in Tirol', 'Skizentrum Sillian/ Hochpustertal': 'Sillian',
    'Spieljochbahn Fügen': 'Fügen - Spieljoch', 'Steinplatte - Winklmoosalm': 'Steinplatte Waidring', 'Venter Seilbahnen': 'Vent',
}


def skiinfo(fetch, areas, heute):
    """{Snowcard-Name: Bericht im Snowcard-Format, ergänzt um Saison}. Nur für Gebiete der Snowcard-Liste."""
    rows = skiinfo_liste(fetch(SKIINFO + '/tirol/schneehoehen-schneebericht', 1800, 'skiinfo'))
    out = {}
    nach_name = {r['name']: r for r in rows}
    for g in areas:
        if nach_name.get(SKIINFO_NAMEN.get(g['name'])):
            out[g['name']] = nach_name[SKIINFO_NAMEN[g['name']]]
            continue
        mine = woerter(g['name'])
        score = [(len(mine & woerter(r['name'])) / len(mine | woerter(r['name'])), r) for r in rows if mine]
        best = max(score, key=lambda x: x[0], default=(0, None))
        if best[0] >= .5:
            out[g['name']] = best[1]
    with ThreadPoolExecutor(4) as pool:
        details = dict(zip(out, pool.map(lambda r: safe_detail(fetch, r['url'], heute), out.values())))
    return {name: dict(r, quelle='skiinfo', zeit=None, status=None, km=None, km_offen=None, pisten=None,
                       pisten_offen=None, letzter_schneefall=None, **details[name]) for name, r in out.items()}


def safe_detail(fetch, url, heute):
    try:
        return skiinfo_detail(fetch(url, 6 * 3600, 'skiinfo', pause=.3), heute)
    except Exception:
        return dict(stand=None, saison=None)


# --- Lawinenwarndienst Tirol (avalanche.report, offene Daten) ---------------------------------------------
STUFEN = dict(low=1, moderate=2, considerable=3, high=4, very_high=5)


def im_polygon(x, y, ring):
    inside = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def region(punkt, regionen):
    for f in regionen['features']:
        if f['properties'].get('end_date'):
            continue
        geo = f['geometry']
        polys = geo['coordinates'] if geo['type'] == 'MultiPolygon' else [geo['coordinates']]
        if any(im_polygon(punkt[0], punkt[1], p[0]) for p in polys):
            return f['properties']['id']
    return None


def stufe_bei(ratings, hoehe):
    def grenze(v):
        return 1800 if v == 'treeline' else float(v)
    werte = []
    for r in ratings:
        e = r.get('elevation') or {}
        lo = grenze(e['lowerBound']) if 'lowerBound' in e else -1
        hi = grenze(e['upperBound']) if 'upperBound' in e else 9999
        if lo <= (hoehe or 2000) <= hi and r['mainValue'] in STUFEN:
            werte.append(STUFEN[r['mainValue']])
    return max(werte, default=None)


def lawinen(fetch, resorts, heute):
    """{Gebiet: {Datum: Warnstufe 1 bis 5 in Höhe des Bergpunkts}} für heute und, ab etwa 17 Uhr, morgen."""
    regionen = json.loads(fetch('https://regions.avalanches.org/micro-regions/AT-07_micro-regions.geojson.json',
                                86400 * 30, 'Lawinen'))
    tage = {}
    morgen = (dt.date.fromisoformat(heute) + dt.timedelta(days=1)).isoformat()
    for d in (heute, morgen):
        try:
            j = json.loads(fetch(f'https://static.avalanche.report/bulletins/{d}/{d}_AT-07_de_CAAMLv6.json', 1800, 'Lawinen'))
        except Exception:
            continue  # Lagebericht für morgen erscheint erst am Nachmittag
        for b in j.get('bulletins', []):
            tag = b['validTime']['endTime'][:10]
            for r in b['regions']:
                tage.setdefault(tag, {})[r['regionID']] = b['dangerRatings']
    out = {}
    for g in resorts:
        if not g['berg']:
            continue
        rid = region(g['berg'], regionen)
        werte = {tag: stufe_bei(reg[rid], g['berg'][2]) for tag, reg in tage.items() if rid in reg}
        out[g['id']] = {t: w for t, w in werte.items() if w}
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


def bericht_waehlen(snowcard, zweit):
    """Der neuere von Snowcard- und skiinfo-Bericht; bei gleichem Tag die Snowcard (sie meldet offene Kilometer)."""
    if not snowcard:
        return zweit
    if zweit and zweit['stand'] and zweit['lifte'] and (snowcard['stand'] or '') < zweit['stand']:
        return zweit
    return snowcard


def laden():
    """Vollständiger Stand. Wirft nur, wenn nicht einmal die Gebietsliste verfügbar ist."""
    fetch, warn, heute = Abruf(), [], dt.date.today().isoformat()

    def safe(label, fn):
        try:
            return fn()
        except Exception as exc:
            print(f'{label}: {type(exc).__name__}: {exc}', file=sys.stderr)
            warn.append(label + ' nicht verfügbar')
            return {}

    startseite = fetch(SNOWCARD + '/', 86400, 'Snowcard')
    areas = gebiete(fetch)
    if bedingungen(startseite) != SNOWCARD_BEDINGUNGEN:
        warn.append('Die Snow Card hat ihre besonderen Benutzungsbedingungen geändert. Bitte auf snowcard.tirol.at prüfen.')
    with ThreadPoolExecutor(8) as pool:
        places = safe('Anfahrtsziele', lambda: orte(fetch, areas))
        route = pool.submit(safe, 'Fahrzeiten', lambda: routen(fetch, places))
        zweit = pool.submit(safe, 'skiinfo', lambda: skiinfo(fetch, areas, dt.date.fromisoformat(heute)))
        raw = list(pool.map(lambda g: safe('Bericht ' + g['name'], lambda: parse_detail(
            fetch(detail_url(g), 1800, 'Snowcard'))), areas))
        zweit = zweit.result()
    if sum(not r or r['stand'] is None or r['lifte'] is None for r in raw) > len(raw) * .25:
        warn.append('Viele Snowcard-Berichte sind unlesbar, vermutlich wurde die Seite umgebaut')
    for g, r in zip(areas, raw):
        if r and g['name'] == 'Gerlosstein':  # zeigt die Zahlen der ganzen Zillertal Arena
            r.update(lifte_offen=None, lifte=None, km_offen=None, km=None)
    geholt = {}
    for g, r in zip(areas, raw):
        z = zweit.get(g['name'])
        z = {k: v for k, v in z.items() if k not in ('name', 'url', 'saison')} if z else None
        wahl = bericht_waehlen(dict(r, quelle='snowcard') if r else None, z)
        if wahl:
            geholt[g['name']] = wahl
    roh = safe('Gemerkte Berichte', lambda: berichte_merken(geholt)) or geholt
    reports = {g['name']: saeubern(roh[g['name']], heute) for g in areas if g['name'] in roh}
    if veraltet_hinweis(reports):
        warn.append(veraltet_hinweis(reports))
    behalten = sum(r['aktuell'] and r.get('behalten', False) for r in reports.values())
    if behalten > len(reports) * .1:
        warn.append(f'Die Quellen zeigen gerade ältere Werte als zuvor. Für {behalten} Einträge gilt der letzte neuere Bericht.')
    karte_roh = {g['name']: saeubern(dict(r, quelle='snowcard'), heute) for g, r in zip(areas, raw) if r and r['stand']}
    info_roh = {n: saeubern(dict({k: v for k, v in z.items() if k not in ('name', 'url', 'saison')}, quelle='skiinfo'), heute)
                for n, z in zweit.items() if z and z.get('stand')}
    resorts = zusammenfassen(areas, reports, places, route.result(), (karte_roh, info_roh))
    for v, (muster, anzahl) in VERBUND.items():
        n = sum(bool(re.search(muster, g['name'])) for g in areas)
        if n == 0:  # die Snowcard-Liste schwankt, einzelne fehlende Einträge sind normal
            warn.append(f'Verbund {v}: kein Snowcard-Eintrag gefunden, Namen geändert?')
        elif n < anzahl:
            print(f'Verbund {v}: {n} von {anzahl} Einträgen', file=sys.stderr)
    osm = json.loads(OSM.read_text(encoding='utf-8')) if OSM.exists() else {}
    for g in resorts:
        g['snowcard'] = dict(
            nur_fahrt=bool(re.search(SNOWCARD_NUR_FAHRT, g['name'])),
            hinweise=[h for m, h in SNOWCARD_HINWEIS.items() if any(re.search(m, x) for x in g['mitglieder'])])
        g['saison'] = next((dict(zweit[x]['saison'], quelle='skiinfo.de') for x in g['mitglieder'] if zweit.get(x, {}).get('saison')), None)
        if not g['saison'] and isinstance(SAISON.get(g['name']), dict) and SAISON[g['name']]['ende'] >= heute:
            g['saison'] = SAISON[g['name']]
        g['skiinfo'] = next((dict(url=zweit[x]['url']) for x in g['mitglieder'] if x in zweit), None)
        o = osm.get(g['name'], {})
        g['pisten'], g['huetten'], g['liftzeiten'] = o.get('pisten'), o.get('huetten', []), o.get('liftzeiten')
    points = {(g['id'], k): g[k] for g in resorts for k in ('berg', 'tal') if g[k]}
    weather = safe('Wetter', lambda: wetter(fetch, points))
    lawine = safe('Lawinenlagebericht', lambda: lawinen(fetch, resorts, heute))
    for g in resorts:
        g['wetter'] = weather.get((g['id'], 'berg'), {})
        g['wetter_tal'] = weather.get((g['id'], 'tal'), {})
        g['lawine'] = lawine.get(g['id'], {})
    safe('Schneeverlauf', lambda: schneeverlauf(resorts, heute))
    for source, stamp in fetch.alt.items():
        warn.append(f'{source} nicht erreichbar, Stand von {dt.datetime.fromtimestamp(stamp):%d.%m. %H:%M} Uhr')
    karte = safe('Wetterkarte', lambda: wetterkarte(fetch)) or None
    return dict(heute=heute, geladen=time.time(), warnungen=warn, gebiete=resorts, karte=karte)
