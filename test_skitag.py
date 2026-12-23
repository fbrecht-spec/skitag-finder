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
        self.assertTrue(bericht(status='closed', lifte='0', km='0')['zu'])

    def test_widerspruch(self):
        r = bericht(status='closed')
        self.assertTrue(r['widerspruch'] and not r['zu'])
        r = bericht(status='closed', km='0')  # Steinplatte: „closed“, aber Lifte offen, keine km gemeldet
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
    def test_nach_namen_naechster_einstieg(self):
        areas = [dict(id=i, name=n, path='/x_' + i, lat=47, lon=11) for i, n in (('2994', 'Söll - SkiWelt'), ('2993', 'Scheffau - SkiWelt'))]
        places = {i: dict(punkt=[11, 47]) for i in ('2994', '2993')}
        route = {'2994': dict(min=80, km=1), '2993': dict(min=70, km=1)}
        gleich = dict(lifte='83')
        out = daten.zusammenfassen(areas, {'Söll - SkiWelt': bericht(km='20', **gleich), 'Scheffau - SkiWelt': bericht(km='10', **gleich)}, places, route)
        self.assertEqual((len(out), out[0]['name']), (1, 'SkiWelt'))
        self.assertEqual([e['name'] for e in out[0]['einstiege']], ['Scheffau', 'Söll'])
        self.assertEqual(out[0]['bericht']['km_offen'], 20)  # beide melden das ganze Gebiet: der beste zählt

    def test_teilgebiete_werden_addiert(self):
        def r(offen, gesamt, km):
            return dict(lifte_offen=offen, lifte=gesamt, km_offen=km, km=km * 2, zu=False, widerspruch=False, stand='2026-12-20')
        x = daten.verbund_bericht([r(9, 13, 20), r(16, 20, 38), r(11, 15, 25)])
        self.assertEqual((x['lifte_offen'], x['lifte'], x['km_offen'], x['summe']), (36, 48, 83, 3))
        ganz = daten.verbund_bericht([r(3, 5, 0), r(6, 7, 0), r(26, 27, 55), r(43, 47, 93)])  # einer meldet alles
        self.assertEqual(ganz['lifte'], 47)
        zwei = daten.verbund_bericht([r(11, 12, 36), r(20, 25, 48)])
        self.assertEqual(zwei['lifte'], 37)

    def test_verbund_quellen(self):
        def r(offen, gesamt, km, stand='2026-12-22'):
            return daten.saeubern(dict(lifte_offen=offen, lifte=gesamt, km_offen=km, km=km and km * 2, status='open',
                                       stand=stand, schnee_min=None, schnee_max=None, letzter_schneefall=None), '2026-12-23')
        orte = [dict(name=n) for n in 'abc']
        karte = dict(a=r(14, 14, 31), b=r(19, 20, 44), c=r(11, 15, 25))
        info = dict(a=r(76, 81, None), b=r(76, 81, None), c=r(76, 81, None))
        self.assertEqual(daten.verbund_quellen(orte, karte, info)['lifte'], 49)  # alle Orte gemeldet: Snowcard-Summe
        self.assertEqual(daten.verbund_quellen(orte, dict(a=karte['a']), info)['lifte'], 81)  # nur ein Ort: skiinfo
        mayr = daten.verbund_bericht([r(3, 5, 0), r(7, 7, 0), r(26, 27, 56), r(8, 8, 0)])
        self.assertEqual(mayr['lifte'], 47)  # 27 Lifte sind nicht „das Ganze“, sondern ein Teil

    def test_skiinfo_ganzes_gebiet_nicht_addieren(self):
        def r(offen, gesamt, km, quelle='snowcard', stand='2026-12-22'):
            return dict(lifte_offen=offen, lifte=gesamt, km_offen=km, km=km and km * 2, zu=False, widerspruch=False,
                        stand=stand, quelle=quelle)
        teile = [r(14, 14, 31), r(19, 20, 44), r(11, 15, 25, stand='2026-12-20')]
        ganz = [r(76, 81, None, 'skiinfo', '2026-12-23'), r(76, 81, None, 'skiinfo', '2026-12-23')]
        x = daten.verbund_bericht(teile + ganz)
        self.assertEqual((x['lifte_offen'], x['lifte'], x['km_offen']), (44, 49, 100))  # Snowcard-Summe mit km
        ohne_km = [dict(t, km_offen=None) for t in teile]
        self.assertEqual(daten.verbund_bericht(ohne_km + ganz)['lifte'], 81)  # dann das ganze Gebiet von skiinfo
        self.assertEqual(daten.verbund_bericht(ganz)['lifte'], 81)

    def test_zuordnung(self):
        self.assertEqual([daten.verbund(n) for n in ('Westendorf - SkiWelt', 'Hochfügen', 'Kitzbühel', 'Sölden', 'Gerlosstein')],
                         ['SkiWelt', 'Hochzillertal-Hochfügen', 'Kitzbühel (KitzSki)', None, None])


class Quellen(unittest.TestCase):
    def test_skiinfo(self):
        page = ('<tr><th scope="row"><a href="/tirol/axamer-lizum/schneehoehen-schneebericht">Axamer - Lizum</a></th>'
                '<td>70-80 cm</td><td>5<!-- --> / <span>9</span></td><td>11 / 24</td></tr>')
        self.assertEqual(daten.skiinfo_liste(page)[0] | {}, dict(name='Axamer - Lizum', url='https://www.skiinfo.de/tirol/axamer-lizum/schneehoehen-schneebericht',
                         schnee_min=70.0, schnee_max=80.0, lifte_offen=5.0, lifte=9.0))
        d = daten.skiinfo_detail('» 26. Nov Vsl. Saisonstart: 12. Apr Vsl. Saison bis: x Zuletzt aktualisiert: 19. Dez.', dt.date(2026, 12, 20))
        self.assertEqual(d, dict(stand='2026-12-19', saison=dict(start='2026-11-26', ende='2027-04-12')))
        self.assertEqual(daten.skiinfo_detail('2. Jan Vsl. Saisonstart: 14. Mär Vsl. Saison bis:', dt.date(2026, 12, 20))['saison'],
                         dict(start='2027-01-02', ende='2027-03-14'))

    def test_neuerer_bericht_gewinnt(self):
        sc, si = dict(stand='2026-12-18', lifte=9), dict(stand='2026-12-20', lifte=9)
        self.assertIs(daten.bericht_waehlen(sc, si), si)
        self.assertIs(daten.bericht_waehlen(si, dict(si)), si)  # gleicher Tag: Snowcard
        self.assertIs(daten.bericht_waehlen(None, si), si)

    def test_lawinenstufe_nach_hoehe(self):
        r = [dict(mainValue='considerable', elevation=dict(upperBound='1800')), dict(mainValue='high', elevation=dict(lowerBound='1800'))]
        self.assertEqual((daten.stufe_bei(r, 1500), daten.stufe_bei(r, 2200)), (3, 4))
        self.assertEqual(daten.stufe_bei([dict(mainValue='low', elevation=dict(lowerBound='treeline'))], 2000), 1)
        quadrat = [[0, 0], [1, 0], [1, 1], [0, 1]]
        self.assertEqual((daten.im_polygon(.5, .5, quadrat), daten.im_polygon(2, .5, quadrat)), (True, False))

    def test_snowcard_bedingungen(self):
        text = 'Besondere Benutzungsbedingungen Die Hungerburgbahn ist nicht gültig. Hinweis zum Ski-Weltcup 34 € Die Snow Card Tirol dient'
        self.assertEqual(daten.bedingungen(text), daten.bedingungen(text.replace('34', '40')))  # Preise ändern nichts
        self.assertNotEqual(daten.bedingungen(text), daten.bedingungen(text.replace('Hungerburgbahn', 'Nordkette')))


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
        self.assertEqual(sorted(app.veroeffentlichen(self.stand())['config']), ['favoriten', 'ferien', 'pulveralarm', 'start_name', 'verkehr'])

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
