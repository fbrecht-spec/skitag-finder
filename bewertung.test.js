// node --test   (ohne Netzzugriff)
const test = require('node:test'), assert = require('node:assert/strict');
const B = require('./bewertung.js');

const CONFIG = { start_name: 'X', verkehr: { samstag: 1.25, sonntag: 1.15, ferien: 1.2 }, ferien: [['2026-12-24', '2027-01-08']] };
const HEUTE = '2026-12-15', TAG = '2026-12-16';
const bericht = (kw = {}) => ({ lifte_offen: 5, lifte: 9, km_offen: 15.27, km: 40.7, schnee_min: 60, schnee_max: 70, zu: false, widerspruch: false, ...kw });
const wetter = (kw = {}) => ({ symbol: 'heiter', hoehe: 2000, tmin: -5, tmax: 0, tmittel: -3, boeen: 20, sonne: .5, trocken: 1, regen: 0, neu_tag: 0, neu_vorher: 5, ...kw });
const gebiet = (id, { minuten = 90, w = {}, ...b } = {}) => ({
  id, name: 'G' + id, url: '', berg: [11, 47, 2000], schnee_diff: null, wetter_tal: {},
  einstiege: [{ name: 'E', min: minuten, km: 100, ziel: [11, 47], url: '' }], bericht: bericht(b), wetter: { [TAG]: wetter(w) },
});
const liste = (gebiete, { datum = TAG, maxMin = 200, minKm = 0, gewichte = B.PROFILE.ausgewogen, aus = [], nur = [] } = {}) =>
  B.rangliste({ gebiete }, datum, gewichte, maxMin, minKm, CONFIG, aus, nur);

test('näher ist besser, Filter und Ausblenden', () => {
  const x = liste([gebiet('a', { minuten: 120 }), gebiet('b', { minuten: 70 }), gebiet('c', { minuten: 250 }),
    gebiet('d', { zu: true }), gebiet('e')], { aus: ['e'] });
  assert.deepEqual(x.treffer.map(t => t.id), ['b', 'a']);
  assert.deepEqual(x.raus.map(r => r.id), ['c', 'd', 'e']);
  assert.match(x.raus[0].grund, /zu weit/);
});

test('unbekannte Schneehöhe zählt neutral und warnt', () => {
  const t = liste([gebiet('a', { schnee_max: null })]).treffer[0];
  assert.equal(t.teile.schneehoehe, .5);
  assert.ok(t.hinweise.some(h => h.includes('Schneehöhe')));
});

test('gemerkter Bericht wird mit Datum gekennzeichnet', () => {
  const h = b => liste([gebiet('a', b)]).treffer[0].hinweise.join();
  assert.match(h({ behalten: true, stand: '2026-12-14' }), /vom 14\.12\./);
  assert.doesNotMatch(h({ behalten: false, stand: '2026-12-14' }), /vom 14/);
});

test('Wetterpunkte: Sonne gut, Sturm und Extremtemperaturen schlecht', () => {
  const w = wetter(), p = B.wetterpunkte;
  assert.ok(p({ ...w, sonne: 1 }) > p(w));
  assert.ok(p({ ...w, boeen: 80 }) < p(w));
  assert.ok(p({ ...w, tmittel: -20 }) < p(w));
  assert.ok(p({ ...w, tmittel: 8 }) < p(w));
});

test('Regen entwertet Neuschnee', () => {
  assert.equal(liste([gebiet('a', { w: { regen: 6, neu_vorher: 30 } })]).treffer[0].teile.neuschnee, 0);
});

test('alle Gewichte null ergibt 0 Punkte', () => {
  const nullen = Object.fromEntries(B.KRITERIEN.map(k => [k, 0]));
  assert.equal(liste([gebiet('a')], { gewichte: nullen }).treffer[0].punkte, 0);
});

test('Begründung lobt kein schlechtes Wetter', () => {
  const mies = { sonne: .1, trocken: 0 };
  const x = liste([gebiet('a', { w: { ...mies, sonne: .2 } }), ...'bcde'.split('').map(i => gebiet(i, { w: mies }))]);
  assert.ok(!x.treffer[0].grund.stark.includes('gutes Wetter'));
});

test('Verkehrszuschlag: Samstag, Sonntag, Ferien', () => {
  const f = d => B.verkehrsfaktor(d, CONFIG);
  assert.deepEqual(['2026-12-16', '2026-12-19', '2026-12-20', '2026-12-28', '2026-12-26'].map(f), [1, 1.25, 1.15, 1.2, 1.25]);
});

test('ohne offene Kilometer wird nach Liftzahl eingeordnet', () => {
  const x = liste([gebiet('a', { km_offen: null, lifte_offen: 8 })], { minKm: 15 });
  assert.equal(x.treffer.length, 1);
  assert.ok(x.treffer[0].hinweise.some(h => h.includes('Kilometer')));
  assert.match(liste([gebiet('a', { km_offen: null, lifte_offen: 2 })], { minKm: 15 }).raus[0].grund, /2 von 9 Liften/);
});

test('antwort: 16 Tage, Eingaben werden geprüft, Tage ohne Wetter bleiben leer', () => {
  const stand = { gebiete: [gebiet('a'), gebiet('b')], config: CONFIG, geladen: 0, warnungen: [] };
  const ein = { werte: { ...B.PROFILE.ausgewogen, max_min: 150, min_km: 15 }, datum: TAG, nur: ['b'] };
  const a = B.antwort(stand, ein, HEUTE);
  assert.equal(a.tage.length, 16);
  assert.deepEqual(a.tag.treffer.map(t => t.id), ['b']);
  assert.equal(a.tage[1].beste.length, 1);
  assert.equal(a.tage[5].beste.length, 0);
  assert.equal(B.antwort(stand, { ...ein, datum: '2020-01-01' }, HEUTE).datum, TAG);
});
