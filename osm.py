"""python3 osm.py  erzeugt osm.json: Pistenanteile, Hütten und Liftzeiten je Skigebiet aus OpenStreetMap.

Einmalig oder alle paar Wochen ausführen (dauert einige Minuten). Daten © OpenStreetMap-Mitwirkende (ODbL),
Höhen von OpenTopoData (EU-DEM). Nur Gebiete der Snowcard-Liste.
"""
import collections
import json
import math
import re
import sys
from urllib.parse import urlencode

import daten

BOX = '46.6,10.0,47.75,12.95'  # Tirol samt Rand
SB = r'\bSB\b|selbstbedien|self|cafeteria|bergrestaurant|panoramarestaurant|gipfelrestaurant|imbiss|snack'
BAR = r'schirmbar|bar\b|iglu|après|apres|pub\b|disco|club'
LIFTE = 'cable_car|gondola|chair_lift|drag_lift|t-bar|j-bar|platter|rope_tow|magic_carpet|mixed_lift'
FARBE = dict(novice='blau', easy='blau', intermediate='rot', advanced='schwarz', expert='schwarz',
             freeride='route', extreme='route')
GITTER = 0.0012  # etwa 100 m


SERVER = ['https://overpass-api.de/api/interpreter?', 'https://overpass.kumi.systems/api/interpreter?',
          'https://overpass-api.de/api/interpreter?']


def overpass(fetch, query):
    for n, server in enumerate(SERVER):  # öffentliche Server sind oft überlastet
        try:
            url = server + urlencode(dict(data=f'[out:json][timeout:300];{query}'))
            return json.loads(fetch(url, 86400 * 30, 'OSM', pause=20 * n, dauer=400))['elements']
        except (RuntimeError, ValueError) as exc:
            print(f'Overpass {server}: {exc}', file=sys.stderr)
    raise RuntimeError('Overpass nicht erreichbar')


def xy(lon, lat):  # Meter, flach genähert (Tirol)
    return lon * 75300, lat * 111200


def abstand(a, b):
    return math.dist(xy(*a), xy(*b))


def laenge(pts):
    return sum(abstand(a, b) for a, b in zip(pts, pts[1:])) / 1000


def zelle(p):
    return int(p[0] / GITTER), int(p[1] / GITTER)


class Gitter:
    """Schnelle Nachbarsuche: Punkt -> Objekte in der Nähe."""

    def __init__(self):
        self.z = collections.defaultdict(list)

    def add(self, p, obj):
        self.z[zelle(p)].append((p, obj))

    def nahe(self, p, r=1):
        cx, cy = zelle(p)
        for dx in range(-r, r + 1):
            for dy in range(-r, r + 1):
                yield from self.z.get((cx + dx, cy + dy), ())


def cluster(wege):
    """Wege, die sich auf etwa 100 m nahekommen, bilden ein zusammenhängendes Skigebiet."""
    eltern = list(range(len(wege)))

    def wurzel(i):
        while eltern[i] != i:
            eltern[i] = eltern[eltern[i]]
            i = eltern[i]
        return i
    g = Gitter()
    for i, w in enumerate(wege):
        for p in w['pts'][::2] + w['pts'][-1:]:
            for q, j in g.nahe(p):
                if j != i and abstand(p, q) < 100:
                    eltern[wurzel(i)] = wurzel(j)
            g.add(p, i)
    gruppen = collections.defaultdict(list)
    for i in range(len(wege)):
        gruppen[wurzel(i)].append(wege[i])
    return list(gruppen.values())


def hoehen(fetch, punkte):
    """[(lon, lat)] -> [Höhe in m oder None], 100 Punkte je Anfrage, 1 Anfrage je Sekunde."""
    out = []
    for n in range(0, len(punkte), 100):
        teil = punkte[n:n + 100]
        url = 'https://api.opentopodata.org/v1/eudem25m?' + urlencode(
            dict(locations='|'.join(f'{lat:.5f},{lon:.5f}' for lon, lat in teil)), safe='|,')
        res = json.loads(fetch(url, 86400 * 365, 'Höhen', pause=1.1))['results']
        out += [r['elevation'] for r in res]
    return out


def hang(mitte, o, w, n, s):
    """Hangrichtung aus vier Nachbarhöhen im Abstand von 40 m -> (Richtung in Grad, Neigung in Grad)."""
    if None in (mitte, o, w, n, s):
        return None, None
    dzdx, dzdy = (o - w) / 80, (n - s) / 80
    neigung = math.degrees(math.atan(math.hypot(dzdx, dzdy)))
    richtung = (math.degrees(math.atan2(-dzdx, -dzdy)) + 360) % 360  # wohin der Hang abfällt
    return richtung, neigung


def lage_text(richtung, neigung):
    if neigung is None:
        return None
    if neigung < 5:
        return 'flache, offene Lage'
    namen = ['Nordhang', 'Nordosthang', 'Osthang', 'Südosthang', 'Südhang', 'Südwesthang', 'Westhang', 'Nordwesthang']
    return namen[round(richtung / 45) % 8]


def sonnenwert(richtung, neigung):
    if neigung is None:
        return .5
    if neigung < 5:
        return .75
    return (1 + math.cos(math.radians(richtung - 180))) / 2


def main():
    fetch = daten.Abruf()
    areas = daten.gebiete(fetch)
    orte = json.loads(daten.ORTE.read_text(encoding='utf-8'))
    anker = collections.defaultdict(list)  # Gebiet -> Berg-, Tal- und Zielpunkte
    tal = {}
    for g in areas:
        name = daten.verbund(g['name']) or g['name']
        o = orte.get(g['id']) or next((v for v in orte.values() if v['name'] == g['name']), None)
        if not o:
            continue
        for k in ('berg', 'tal', 'punkt'):
            if o.get(k):
                anker[name].append(tuple(o[k][:2]))
        if o.get('tal') and o['tal'][2]:
            tal[name] = min(tal.get(name, 9999), o['tal'][2])

    print('OpenStreetMap: Pisten und Lifte ...', file=sys.stderr)
    roh = overpass(fetch, f'(way["piste:type"="downhill"]({BOX});way["aerialway"~"^({LIFTE})$"]({BOX}););out tags geom;')
    wege = []
    for e in roh:
        if 'geometry' not in e:
            continue
        t = e.get('tags', {})
        wege.append(dict(pts=[(p['lon'], p['lat']) for p in e['geometry']], tags=t,
                         art='lift' if 'aerialway' in t else 'piste'))
    gruppen = cluster(wege)
    print(f'{len(wege)} Wege, {len(gruppen)} Zusammenhänge', file=sys.stderr)

    # Zusammenhang -> Gebiet mit dem nächsten Ankerpunkt (höchstens 1,5 km)
    # Hängen mehrere Gebiete über Skirouten zusammen (z. B. Sölden und Stubaier Gletscher), wird das Netz
    # aufgeteilt: jeder Weg gehört zum Gebiet mit dem nächsten Ankerpunkt.
    zu = collections.defaultdict(list)
    for grp in gruppen:
        if not any(w['art'] == 'lift' for w in grp):
            continue
        pts = [p for w in grp for p in w['pts'][::3]]
        nah = {name for name, aa in anker.items() if any(abstand(a, p) < 1500 for a in aa for p in pts)}
        if len(nah) == 1:
            zu[nah.pop()].extend(grp)
        elif nah:
            for w in grp:
                mitte = w['pts'][len(w['pts']) // 2]
                zu[min(nah, key=lambda n: min(abstand(a, mitte) for a in anker[n]))].append(w)

    print('OpenStreetMap: Gaststätten ...', file=sys.stderr)
    gast = overpass(fetch, f'(nwr["amenity"~"^(restaurant|cafe|bar|pub|fast_food|biergarten)$"]["name"]({BOX});'
                           f'nwr["tourism"="alpine_hut"]["name"]({BOX}););out tags center;')
    gast = [dict(p=(e['lon'], e['lat']) if 'lon' in e else (e['center']['lon'], e['center']['lat']), tags=e['tags'],
                 osm=f"https://www.openstreetmap.org/{e['type']}/{e['id']}") for e in gast if 'lon' in e or 'center' in e]

    kandidaten = []  # (Gebiet, Gaststätte, nächste Piste, nächster Lift)
    for name, ws in zu.items():
        g = Gitter()
        for w in ws:
            for p in w['pts']:
                g.add(p, w)
        for h in gast:
            nah = [(abstand(h['p'], q), w) for q, w in g.nahe(h['p'], 2)]
            if not nah:
                continue
            pisten = sorted(((d, w) for d, w in nah if w['art'] == 'piste'
                             and FARBE.get(w['tags'].get('piste:difficulty')) != 'route'), key=lambda x: x[0])
            lifte = sorted(((d, w) for d, w in nah if w['art'] == 'lift' and w['tags'].get('name')), key=lambda x: x[0])
            if pisten and pisten[0][0] <= 150 or lifte and lifte[0][0] <= 120:
                kandidaten.append((name, h, pisten[0] if pisten else None, lifte[0] if lifte else None))
    # Jede Gaststätte nur beim Gebiet mit der nächsten Piste oder dem nächsten Lift
    def naehe(k):
        return min(x[0] for x in (k[2], k[3]) if x)
    beste = {}
    for k in kandidaten:
        if k[1]['osm'] not in beste or naehe(k) < naehe(beste[k[1]['osm']]):
            beste[k[1]['osm']] = k
    kandidaten = list(beste.values())
    print(f'{len(kandidaten)} Gaststätten an Pisten oder Liften, Höhen werden geholt ...', file=sys.stderr)
    versatz = [(0, 0), (40, 0), (-40, 0), (0, 40), (0, -40)]
    punkte = [(h['p'][0] + dx / 75300, h['p'][1] + dy / 111200) for _, h, _, _ in kandidaten for dx, dy in versatz]
    z = hoehen(fetch, punkte)

    out = {}
    for name, ws in zu.items():
        km = collections.Counter()
        for w in ws:
            if w['art'] == 'piste':
                km[FARBE.get(w['tags'].get('piste:difficulty'), 'unbekannt')] += laenge(w['pts'])
        bewertet = km['blau'] + km['rot'] + km['schwarz']
        zeiten = collections.Counter(w['tags']['opening_hours'] for w in ws
                                     if w['art'] == 'lift' and w['tags'].get('opening_hours'))
        lifte = sum(w['art'] == 'lift' for w in ws)
        out[name] = dict(
            pisten=dict(blau=round(km['blau'] / bewertet, 2), rot=round(km['rot'] / bewertet, 2),
                        schwarz=round(km['schwarz'] / bewertet, 2), km_osm=round(bewertet), routen_km=round(km['route']))
            if bewertet >= 2 else None,
            liftzeiten=dict(text=zeiten.most_common(1)[0][0], anteil=round(sum(zeiten.values()) / lifte, 2))
            if zeiten and sum(zeiten.values()) >= max(2, lifte * .2) else None,
            huetten=[])

    for k, (name, h, piste, lift) in enumerate(kandidaten):
        mitte, o, w, n, s = z[k * 5:k * 5 + 5]
        if mitte is None or (tal.get(name) and mitte < tal[name] + 150):
            continue  # Gasthof im Tal
        richtung, neigung = hang(mitte, o, w, n, s)
        t = h['tags']
        an_piste = None
        if piste and piste[0] <= 150:
            pt = piste[1]['tags']
            nummer, pname = pt.get('piste:ref') or pt.get('ref'), pt.get('piste:name') or pt.get('name')
            if not nummer and pname and re.fullmatch(r'\d+[a-z]?', pname):  # Nummer im Namensfeld
                nummer, pname = pname, None
            an_piste = dict(farbe=FARBE.get(pt.get('piste:difficulty')), nummer=nummer, name=pname, meter=round(piste[0]))
        am_lift = None
        if lift and lift[0] <= 250:
            lw = lift[1]
            wo = ('Bergstation' if abstand(h['p'], lw['pts'][-1]) <= 150 else
                  'Talstation' if abstand(h['p'], lw['pts'][0]) <= 150 else 'nahe')
            am_lift = dict(name=lw['tags']['name'], wo=wo, meter=round(lift[0]))
        sonne = sonnenwert(richtung, neigung)
        # Geschmack: Sonne, direkt an der Piste, schnell und günstig mit Selbstbedienung, keine Bars
        pistennah = 1 - min(1, max(0, (an_piste or {}).get('meter', 150) - 30) / 90)
        terrasse = {'yes': True, 'no': False}.get(t.get('outdoor_seating'))
        selbst = {'yes': True, 'only': True, 'no': False}.get(t.get('self_service'))
        text = f"{t['name']} {t.get('description', '')}"
        if selbst is None and (t.get('amenity') == 'fast_food' or re.search(SB, text, re.I)):
            selbst = 'vermutet'
        bar = t.get('amenity') in ('bar', 'pub') or bool(re.search(BAR, t['name'], re.I))
        wert = .35 * sonne + .35 * pistennah + .2 * bool(selbst) + .1 * bool(terrasse) - .4 * bar
        out[name]['huetten'].append(dict(
            name=t['name'], hoehe=round(mitte), lage=lage_text(richtung, neigung), sonne=round(sonne, 2),
            piste=an_piste, lift=am_lift, terrasse=terrasse, selbstbedienung=selbst,
            art='Hütte' if t.get('tourism') == 'alpine_hut' else
            {'restaurant': 'Restaurant', 'cafe': 'Café', 'bar': 'Bar', 'pub': 'Bar', 'fast_food': 'Imbiss',
             'biergarten': 'Biergarten'}.get(t.get('amenity'), 'Gaststätte'),
            web=t.get('website') or t.get('contact:website'), osm=h['osm'],
            punkt=[round(h['p'][0], 5), round(h['p'][1], 5)], wert=round(wert, 3)))
    for v in out.values():
        einmal = {}
        for h in sorted(v['huetten'], key=lambda h: -h['wert']):
            einmal.setdefault(h['name'], h)
        v['huetten'] = list(einmal.values())[:6]
    daten.OSM.write_text(json.dumps(out, ensure_ascii=False, indent=0, sort_keys=True), encoding='utf-8')
    fehlt = sorted(set(anker) - set(out))
    print(f'{len(out)} Gebiete mit OSM-Daten, ohne: {fehlt}', file=sys.stderr)


if __name__ == '__main__':
    main()
