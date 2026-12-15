"""python3 -m unittest   (ohne Netzzugriff)"""
import copy
import datetime as dt
import json
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import app
import daten

SEITE = '''<span>Letzte Aktualisierung: {stand}, 17:03 Uhr</span>
<h6>Schneehöhe</h6> <span>Min:</span> <strong>60 cm</strong> <span>Max:</span> <strong>{max}</strong>
<h6>Schneequalität</h6> <strong>–</strong> <h6>Skigebiet</h6> <span>{status}</span>
<h6>Letzter Schneefall</h6> <strong>11.12.2026</strong>
<h6>Skilifte</h6> <span>Insgesamt:</span> <strong>9</strong> <span>Geöffnet:</span> <strong>{lifte}</strong>
<h6>Pisten</h6> <span>Insgesamt:</span> <strong>30</strong> <span>Geöffnet:</span> <strong>11</strong>
<h6>Pisten (km)</h6> <span>Insgesamt:</span> <strong>40.7</strong> <span>Geöffnet:</span> <strong>{km}</strong>'''
HEUTE = dt.date.today()


def bericht(**kw):
    werte = dict(stand=HEUTE.strftime('%d.%m.'), max='70 cm', status='open', lifte='5', km='15.27')
    return daten.saeubern(daten.parse_detail(SEITE.format(**{**werte, **kw})), HEUTE.isoformat())


class Berichte(unittest.TestCase):
    def test_felder(self):
        r = bericht()
        self.assertEqual((r['lifte_offen'], r['lifte'], r['km_offen'], r['km']), (5, 9, 15.27, 40.7))
        self.assertEqual((r['schnee_min'], r['schnee_max'], r['letzter_schneefall']), (60, 70, '2026-12-11'))
        self.assertFalse(r['zu'])

    def test_null_km_bei_offenen_liften_ist_unbekannt(self):
        r = bericht(km='0')
        self.assertIsNone(r['km_offen'])
        self.assertFalse(r['zu'])

    def test_geschlossen(self):
        self.assertTrue(bericht(lifte='0', km='0')['zu'])
        self.assertTrue(bericht(status='closed', km='0')['zu'])

    def test_widerspruch(self):
        r = bericht(status='closed')
        self.assertTrue(r['widerspruch'] and not r['zu'])

    def test_fehlende_schneehoehe(self):
        self.assertIsNone(bericht(max='–')['schnee_max'])

    def test_veraltet(self):
        self.assertFalse(bericht(stand=(HEUTE - dt.timedelta(days=9)).strftime('%d.%m.'))['aktuell'])

    def test_29_februar_und_kaputte_seite(self):
        self.assertIsNone(daten.parse_detail('<p>Wartung</p>')['stand'])
        self.assertIn(daten.parse_detail('Letzte Aktualisierung: 29.02., 10:00 Uhr')['stand'] or '', ('', '2024-02-29', '2028-02-29'))


class Neueste(unittest.TestCase):
    def test_alter_stand_ersetzt_keinen_neueren(self):
        def r(stand, zeit='08:00', lifte=1):
            return dict(stand=stand, zeit=zeit, lifte_offen=lifte)
        bekannt = dict(a=r('2026-12-14', lifte=9), b=r('2026-12-14'), c=r('2026-12-14'), d=r('2026-12-14'), weg=r('2026-12-14'))
        geholt = dict(a=r('2026-12-03'), b=r('2026-12-15', lifte=5), c=r('2026-12-14', lifte=7), d=r(None, None), neu=r('2026-12-01'))
        x = daten.neueste(bekannt, geholt)
        self.assertEqual({i: v['behalten'] for i, v in x.items()},
                         dict(a=True, b=False, c=False, d=True, weg=True, neu=False))
        self.assertEqual((x['a']['lifte_offen'], x['b']['lifte_offen'], x['c']['lifte_offen']), (9, 5, 7))


class Veraltet(unittest.TestCase):
    def test_warnung_erst_ab_einem_viertel(self):
        neu, alt = dict(aktuell=True), dict(aktuell=False)
        self.assertIsNone(daten.veraltet_hinweis({}))
        self.assertIsNone(daten.veraltet_hinweis({i: neu for i in range(3)} | {9: alt}))  # 1 von 4 = genau ein Viertel
        text = daten.veraltet_hinweis({i: neu for i in range(2)} | {8: alt, 9: alt})
        self.assertIn('2 von 4 Snowcard-Berichten', text)


class Verbund(unittest.TestCase):
    def test_ein_eintrag_naechster_einstieg_bester_bericht(self):
        areas = [dict(id=i, name=n, path='/x_' + i, lat=47, lon=11) for i, n in (('60', 'Söll - SkiWelt'), ('62', 'Scheffau - SkiWelt'))]
        places = {i: dict(punkt=[11, 47]) for i in ('60', '62')}
        route = {'60': dict(min=80, km=1), '62': dict(min=70, km=1)}
        out = daten.zusammenfassen(areas, {'60': bericht(km='20'), '62': bericht(km='10')}, places, route)
        self.assertEqual(len(out), 1)
        self.assertEqual([e['name'] for e in out[0]['einstiege']], ['Scheffau', 'Söll'])
        self.assertEqual(out[0]['bericht']['km_offen'], 20)


class Wetter(unittest.TestCase):
    def test_tageswerte(self):
        zeiten = [f'2026-12-{d:02}T{h:02}:00' for d in range(10, 15) for h in range(24)]
        n = len(zeiten)
        h = dict(time=zeiten, temperature_2m=[-5] * n, wind_gusts_10m=[30] * n, precipitation=[0] * n,
                 rain=[0] * n, snowfall=[0.5] * n, sunshine_duration=[1800] * n)
        out = daten.tageswerte(h, 2000)
        self.assertEqual(out['2026-12-14']['neu_vorher'], 36)
        self.assertEqual(out['2026-12-14']['sonne'], .5)
        self.assertEqual((out['2026-12-14']['symbol'], len(out['2026-12-14']['stunden'])), ('schnee', 7))
        self.assertIsNone(out['2026-12-10']['neu_vorher'])

    def test_symbole(self):
        self.assertEqual([daten.symbol(*x, 1) for x in ((1, 0, 0), (.5, 0, 0), (0, 0, 0), (0, 3, 1), (0, 1, 3))],
                         ['sonne', 'heiter', 'wolken', 'regen', 'schnee'])


class Server(unittest.TestCase):
    def stand(self):
        return dict(gebiete=[], heute=HEUTE.isoformat(), geladen=time.time(), warnungen=[])

    def test_veroeffentlichung_enthaelt_keine_startkoordinaten(self):
        text = json.dumps(app.veroeffentlichen(self.stand()))
        self.assertNotIn(str(daten.START[0]), text)
        self.assertEqual(sorted(app.veroeffentlichen(self.stand())['config']), ['ferien', 'start_name', 'verkehr'])

    def test_lager_behaelt_alten_stand_bei_ausfall(self):
        alt = dict(self.stand(), geladen=0)
        lager = app.Lager(laden=mock.Mock(side_effect=RuntimeError('offline')))
        lager.stand = copy.deepcopy(alt)
        lager.erneuern()
        self.assertEqual(lager.holen(), alt)


class Ausfall(unittest.TestCase):
    def test_alter_cache_statt_fehler(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(daten, 'CACHE', Path(tmp)):
            with mock.patch('subprocess.run', return_value=mock.Mock(stdout=b'alt')):
                self.assertEqual(daten.Abruf()('http://x', 0, 'Q'), 'alt')
            with mock.patch('subprocess.run', side_effect=subprocess.CalledProcessError(7, 'curl', stderr=b'weg')):
                f = daten.Abruf()
                self.assertEqual(f('http://x', 0, 'Q'), 'alt')
                self.assertIn('Q', f.alt)
                with self.assertRaises(RuntimeError):
                    f('http://y', 0, 'Q')


if __name__ == '__main__':
    unittest.main()
