// Bewertung: filtert die Skigebiete für einen Tag, vergibt Punkte und begründet sie.
// Läuft im Browser (window.Bewertung) und in Node (Tests). Keine Netzzugriffe.
(function (root) {
  const KRITERIEN = ['anfahrt', 'wetter', 'pisten', 'schneehoehe', 'neuschnee'];
  const PROFILE = {
    ausgewogen: { anfahrt: 6, wetter: 7, pisten: 5, schneehoehe: 2, neuschnee: 2 },
    sonne: { anfahrt: 4, wetter: 10, pisten: 4, schneehoehe: 1, neuschnee: 0 },
    pulver: { anfahrt: 3, wetter: 3, pisten: 3, schneehoehe: 4, neuschnee: 10 },
    kurz: { anfahrt: 10, wetter: 5, pisten: 4, schneehoehe: 1, neuschnee: 1 },
  };
  const KM_JE_LIFT = 2.5; // nur zum Einordnen, wenn ein Gebiet keine offenen Kilometer meldet
  const TAGE = 16; // heute bis +15
  const STARK = { anfahrt: 'kurze Anfahrt', wetter: 'gutes Wetter', pisten: 'viele offene Pisten', schneehoehe: 'hohe Schneelage', neuschnee: 'viel Neuschnee' };
  const SCHWACH = { anfahrt: 'lange Anfahrt', wetter: 'mäßiges Wetter', pisten: 'wenige offene Pisten', schneehoehe: 'wenig Schnee', neuschnee: 'kaum Neuschnee' };
  // Ab diesem Teilwert darf etwas als Stärke gelten, auch wenn alle anderen schlechter sind
  const MINDESTENS = { anfahrt: .6, wetter: .7, pisten: .6, schneehoehe: .6, neuschnee: .5 };

  const clamp = x => Math.min(1, Math.max(0, x));
  const iso = d => d.toISOString().slice(0, 10);
  const plusTage = (isoTag, n) => iso(new Date(Date.parse(isoTag + 'T12:00:00Z') + n * 864e5));

  function verkehrsfaktor(datum, config) {
    const v = config.verkehr, tag = new Date(datum + 'T12:00:00Z').getUTCDay(); // 0 = Sonntag
    const ferien = config.ferien.some(([a, b]) => a <= datum && datum <= b);
    return Math.max(1, tag === 6 ? v.samstag : 1, tag === 0 ? v.sonntag : 1, ferien ? v.ferien : 1);
  }

  function wetterpunkte(w) {
    const temp = w.tmittel;
    const angenehm = temp < -8 ? clamp((temp + 20) / 12) : clamp((8 - temp) / 8);
    const wind = 1 - clamp((w.boeen - 25) / 50);
    return .45 * w.sonne + .20 * w.trocken + .20 * wind + .15 * angenehm;
  }

  function ausschluss(g, w, minuten, groesse, maxMin, minKm) {
    const r = g.bericht;
    if (!g.einstiege.length) return 'keine Fahrzeit bekannt';
    if (!w) return 'keine Wetterdaten';
    if (!r) return 'kein aktueller Bericht';
    if (r.zu) return 'heute als geschlossen gemeldet';
    if (groesse == null) return 'keine Angaben zu offenen Liften und Pisten';
    if (minuten > maxMin) return `zu weit (${minuten} min)`;
    if (groesse < minKm) {
      if (r.km_offen) return `zu klein (${r.km_offen.toFixed(1).replace('.', ',')} km offen)`;
      return `zu klein (${Math.round(r.lifte_offen)} von ${Math.round(r.lifte)} Liften offen)`;
    }
    return null;
  }

  function begruendung(t, alle, gewichte) {
    const stark = [], schwach = [];
    if (alle.length < 4) return { stark, schwach };
    const wichtig = KRITERIEN.filter(k => gewichte[k]).sort((a, b) => gewichte[b] - gewichte[a]);
    for (const k of wichtig) {
      if (k === 'schneehoehe' && !t.bericht.schnee_max) continue;
      const werte = alle.map(x => x.teile[k]), eigen = t.teile[k];
      const besser = werte.filter(v => v > eigen).length / werte.length;
      const schlechter = werte.filter(v => v < eigen).length / werte.length;
      if (besser < .25 && eigen >= MINDESTENS[k]) stark.push(STARK[k]);
      else if (schlechter < .25 && eigen < .7) schwach.push(SCHWACH[k]);
    }
    return { stark: stark.slice(0, 3), schwach: schwach.slice(0, 2) };
  }

  function rangliste(stand, datum, gewichte, maxMin, minKm, config, aus = [], nur = []) {
    const faktor = verkehrsfaktor(datum, config), treffer = [], raus = [];
    for (const g of stand.gebiete) {
      if (aus.includes(g.id)) { raus.push({ id: g.id, name: g.name, pos: g.berg, grund: 'von dir ausgeblendet', ausgeblendet: true }); continue; }
      if (nur.length && !nur.includes(g.id)) continue;
      const w = g.wetter[datum], r = g.bericht;
      const minuten = g.einstiege.length ? Math.round(g.einstiege[0].min * faktor) : null;
      const groesse = r ? (r.km_offen || (r.lifte_offen ? r.lifte_offen * KM_JE_LIFT : null)) : null;
      const grund = ausschluss(g, w, minuten, groesse, maxMin, minKm);
      if (grund) { raus.push({ id: g.id, name: g.name, pos: g.berg, grund }); continue; }
      const neu = (w.neu_vorher || 0) + w.neu_tag;
      const teile = {
        anfahrt: 1 - clamp((minuten - 60) / 150),
        wetter: wetterpunkte(w),
        pisten: clamp(Math.sqrt(groesse / 150)),
        schneehoehe: r.schnee_max ? clamp(r.schnee_max / 120) : .5,
        neuschnee: clamp(neu / 30) * (1 - clamp(w.regen / 5)),
      };
      const hinweise = [];
      if (r.behalten) hinweise.push(`Lifte, Pisten und Schnee vom ${r.stand.slice(8)}.${r.stand.slice(5, 7)}., neuere Werte fehlen`);
      const tal = g.wetter_tal[datum];
      if (w.boeen >= 60) hinweise.push('Sturmböen: obere Lifte können stehen');
      if (w.regen >= 1) hinweise.push('Regen bis auf den Berg möglich');
      if (tal && tal.tmittel < w.tmittel) hinweise.push('Oben wärmer als im Tal: im Tal ist Nebel möglich');
      if (!r.km_offen) hinweise.push('Offene Kilometer nicht gemeldet, nach Liftzahl eingeordnet');
      if (!r.schnee_max) hinweise.push('Schneehöhe nicht gemeldet, neutral gewertet');
      if (r.widerspruch) hinweise.push('Snowcard meldet zugleich „geschlossen“, bitte prüfen');
      const summe = KRITERIEN.reduce((s, k) => s + gewichte[k], 0);
      const genau = summe ? 100 * KRITERIEN.reduce((s, k) => s + gewichte[k] * teile[k], 0) / summe : 0;
      treffer.push({ id: g.id, name: g.name, pos: g.berg, url: g.url, punkte: Math.round(genau), genau, teile, minuten,
        einstiege: g.einstiege, bericht: r, wetter: w, schnee_diff: g.schnee_diff, hinweise });
    }
    treffer.sort((a, b) => b.genau - a.genau);
    for (const t of treffer) t.grund = begruendung(t, treffer, gewichte);
    return { datum, faktor, treffer, raus };
  }

  // Rangliste für einen Tag plus die besten drei für jeden Tag der Vorschau.
  // heute: Datum des Betrachters, nicht des Datenstands; Tage ohne Wetterdaten bleiben leer.
  function antwort(stand, ein, heute) {
    const g = {}, config = stand.config;
    for (const k of KRITERIEN) g[k] = ein.werte[k];
    const tage = Array.from({ length: TAGE }, (_, n) => plusTage(heute, n));
    const datum = tage.includes(ein.datum) ? ein.datum : tage[1];
    const liste = d => rangliste(stand, d, g, ein.werte.max_min, ein.werte.min_km, config, ein.aus || [], ein.nur || []);
    const tag = liste(datum);
    return {
      heute, datum, geladen: stand.geladen, warnungen: stand.warnungen, start: config.start_name, profile: PROFILE, tag,
      tage: tage.map(d => ({ datum: d, beste: (d === datum ? tag : liste(d)).treffer.slice(0, 3).map(t => ({
        name: t.name, punkte: t.punkte, symbol: t.wetter.symbol, sonne: t.wetter.sonne, neu: t.wetter.neu_tag, regen: t.wetter.regen })) })),
    };
  }

  const api = { KRITERIEN, PROFILE, TAGE, clamp, verkehrsfaktor, wetterpunkte, rangliste, begruendung, antwort };
  if (typeof module !== 'undefined') module.exports = api; else root.Bewertung = api;
})(typeof window !== 'undefined' ? window : globalThis);
