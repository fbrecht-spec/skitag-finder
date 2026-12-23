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

  // Pisten-Mix-Filter: Anteile aus OpenStreetMap
  const MIX = {
    alle: ['Alle', () => true],
    leicht: ['Viel Blau (ab 40 %)', p => p.blau >= .4],
    sportlich: ['Sportlich (ab 55 % Rot und Schwarz)', p => p.rot + p.schwarz >= .55],
    schwarz: ['Anspruchsvoll (ab 12 % Schwarz)', p => p.schwarz >= .12],
  };
  const LAWINE = ['', 'gering', 'mäßig', 'erheblich', 'groß', 'sehr groß'];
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
    if (w.sicht == null) return .45 * w.sonne + .20 * w.trocken + .20 * wind + .15 * angenehm;
    // Sicht: Anteil der Stunden mit mindestens 3 km Sichtweite (Nebel, Wolken auf Pistenhöhe)
    return .35 * w.sonne + .15 * w.sicht + .20 * w.trocken + .18 * wind + .12 * angenehm;
  }

  // Grobe Schätzung der Schneequalität aus dem Wetter des Tages und der drei Tage davor
  function schneequalitaet(wetter, datum) {
    const w = wetter[datum];
    if (!w) return null;
    const vor = [1, 2, 3].map(n => wetter[plusTage(datum, -n)]).filter(Boolean);
    const neu = (w.neu_vorher || 0) + w.neu_tag;
    const regenVorher = vor.some(v => v.regen >= 1 || v.tmax >= 4);
    const frost = w.nacht_min != null && w.nacht_min <= -2;
    if (w.regen >= 1 || w.tmax >= 5) return { art: 'nass', text: 'Nasser, schwerer Schnee', gut: false };
    if (neu >= 10 && w.tmax <= 0) return { art: 'pulver', text: `Pulver (${Math.round(neu)} cm neu)`, gut: true };
    if (regenVorher && frost && neu < 5) return { art: 'hart', text: 'Hart bis eisig nach Tauwetter', gut: false };
    if (frost && w.tmax >= 1 && w.sonne >= .5 && neu < 5) return { art: 'firn', text: 'Firn: morgens hart, später weich', gut: true };
    return { art: 'griffig', text: 'Griffiger Pistenschnee', gut: true };
  }

  // Geschlossen nur außerhalb der Saison. Ohne bekannte Saison gilt die Meldung der Snowcard.
  function geschlossen(g, datum, favoriten = []) {
    if (favoriten.includes(g.name)) return null;  // deine Favoriten gelten immer als geöffnet
    const s = g.saison, kurz = iso => `${iso.slice(8)}.${iso.slice(5, 7)}.`;
    if (s) {
      const laeuft = g.bericht && g.bericht.lifte_offen > 0;  // offene Lifte: die Saison hat schon begonnen
      if (datum < s.start && !laeuft) return `geschlossen, Saison beginnt am ${kurz(s.start)}`;
      if (datum > s.ende) return `geschlossen, Saison endete am ${kurz(s.ende)}`;
      return null;
    }
    return g.bericht && g.bericht.zu ? 'als geschlossen gemeldet (Saisonzeiten unbekannt)' : null;
  }

  function ausschluss(g, w, minuten, groesse, maxMin, minKm, mix = 'alle', datum = null, favoriten = []) {
    const r = g.bericht;
    if (g.snowcard && g.snowcard.nur_fahrt) return 'Snow Card gilt hier nur für Berg- und Talfahrt';
    if (!g.einstiege.length) return 'keine Fahrzeit bekannt';
    if (!w) return 'keine Wetterdaten';
    if (!r) return 'kein aktueller Bericht';
    const zu = geschlossen(g, datum, favoriten);
    if (zu) return zu;
    if (groesse == null) return r.lifte_offen === 0 ? 'Snowcard meldet keine offenen Lifte' : 'keine Angaben zu offenen Liften und Pisten';
    if (minuten > maxMin) return `zu weit (${minuten} min)`;
    if (groesse < minKm) {
      if (r.km_offen) return `zu klein (${r.km_offen.toFixed(1).replace('.', ',')} km offen)`;
      return `zu klein (${Math.round(r.lifte_offen)} von ${Math.round(r.lifte)} Liften offen)`;
    }
    if (mix !== 'alle' && MIX[mix] && g.pisten && !MIX[mix][1](g.pisten)) return `Pisten-Mix passt nicht (${MIX[mix][0]})`;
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

  function rangliste(stand, datum, gewichte, maxMin, minKm, config, aus = [], nur = [], mix = 'alle') {
    const faktor = verkehrsfaktor(datum, config), treffer = [], raus = [];
    for (const g of stand.gebiete) {
      if (aus.includes(g.id)) { raus.push({ id: g.id, name: g.name, pos: g.berg, grund: 'von dir ausgeblendet', ausgeblendet: true }); continue; }
      if (nur.length && !nur.includes(g.id)) continue;
      const w = g.wetter[datum], r = g.bericht;
      const minuten = g.einstiege.length ? Math.round(g.einstiege[0].min * faktor) : null;
      const fav = (config.favoriten || []).includes(g.name);
      let groesse = r ? (r.km_offen || (r.lifte_offen ? r.lifte_offen * KM_JE_LIFT : null)) : null;
      if (fav && r && groesse == null) groesse = r.km || (r.lifte || 6) * KM_JE_LIFT;  // Favorit ohne Liftmeldung: als geöffnet angenommen
      const grund = ausschluss(g, w, minuten, groesse, maxMin, minKm, mix, datum, config.favoriten || []);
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
      if (!r.schnee_max) hinweise.push(w.schnee_modell != null ? `Schneehöhe nicht gemeldet; Wettermodell: etwa ${Math.round(w.schnee_modell)} cm ohne Kunstschnee, oft zu niedrig. Neutral gewertet` : 'Schneehöhe nicht gemeldet, neutral gewertet');
      if (fav && r.lifte_offen == null) hinweise.push('Offene Lifte nicht gemeldet, als Favorit trotzdem als geöffnet gewertet');
      if (r.widerspruch) hinweise.push('Snowcard zeigt „geschlossen“, meldet aber offene Lifte (oft nach Liftschluss), bitte prüfen');
      if (r.quelle === 'skiinfo') hinweise.push('Lifte und Schnee laut skiinfo.de, die Snowcard ist älter');
      if (r.summe) hinweise.push(`Lifte und Kilometer aus ${r.summe} Teilgebieten zusammengezählt`);
      for (const h of (g.snowcard && g.snowcard.hinweise) || []) hinweise.push(h);
      if (mix !== 'alle' && !g.pisten) hinweise.push('Pisten-Mix unbekannt, daher nicht gefiltert');
      const s = g.saison;
      if (s && datum > s.ende) hinweise.push(`Nach dem voraussichtlichen Saisonende (${s.ende.slice(8)}.${s.ende.slice(5, 7)}.)`);
      if (s && datum < s.start) hinweise.push(`Vor dem voraussichtlichen Saisonstart (${s.start.slice(8)}.${s.start.slice(5, 7)}.)`);
      const lawine = (g.lawine || {})[datum] || null;
      if (lawine >= 3) hinweise.push(`Lawinenwarnstufe ${lawine} (${LAWINE[lawine]}): Varianten und Skirouten meiden, Sperren möglich`);
      if (w.sicht != null && w.sicht < .5) hinweise.push('Oft schlechte Sicht (Nebel oder Wolken auf Pistenhöhe)');
      const summe = KRITERIEN.reduce((s, k) => s + gewichte[k], 0);
      const genau = summe ? 100 * KRITERIEN.reduce((s, k) => s + gewichte[k] * teile[k], 0) / summe : 0;
      treffer.push({ id: g.id, name: g.name, pos: g.berg, url: g.url, punkte: Math.round(genau), genau, teile, minuten,
        einstiege: g.einstiege, bericht: r, wetter: w, schnee_diff: g.schnee_diff, hinweise,
        pisten: g.pisten || null, huetten: g.huetten || [], liftzeiten: g.liftzeiten || null, saison: g.saison || null,
        lawine, qualitaet: schneequalitaet(g.wetter, datum), skiinfo: g.skiinfo || null });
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
    const liste = d => rangliste(stand, d, g, ein.werte.max_min, ein.werte.min_km, config, ein.aus || [], ein.nur || [], ein.mix || 'alle');
    const tag = liste(datum);
    return {
      heute, datum, geladen: stand.geladen, warnungen: stand.warnungen, start: config.start_name, profile: PROFILE, tag,
      tage: tage.map(d => ({ datum: d, beste: (d === datum ? tag : liste(d)).treffer.slice(0, 3).map(t => ({
        name: t.name, punkte: t.punkte, symbol: t.wetter.symbol, sonne: t.wetter.sonne, neu: t.wetter.neu_tag, regen: t.wetter.regen })) })),
    };
  }

  // Tagebuch: schlägt Gewichte vor, die zu den Tagen mit Daumen hoch passen
  function gewichtVorschlag(eintraege, gewichte) {
    const hoch = eintraege.filter(e => e.daumen > 0), runter = eintraege.filter(e => e.daumen < 0);
    if (hoch.length < 2 || runter.length < 2) return null;
    const mittel = (l, k) => l.reduce((s, e) => s + (e.teile[k] || 0), 0) / l.length;
    const neu = {};
    for (const k of KRITERIEN) neu[k] = Math.max(0, Math.min(10, Math.round(gewichte[k] + 10 * (mittel(hoch, k) - mittel(runter, k)))));
    return neu;
  }

  // Pulveralarm: viel Neuschnee und Sonne in einem offenen, aktuell gemeldeten Gebiet in Reichweite
  function pulveralarm(stand, datum, heute, maxMin) {
    const regel = { neuschnee_cm: 20, sonne: .6, ...(stand.config.pulveralarm || {}) };
    const f = verkehrsfaktor(datum, stand.config), out = [];
    for (const g of stand.gebiete) {
      const r = g.bericht, w = g.wetter[datum];
      if (!r || !w || !g.einstiege.length || geschlossen(g, datum, stand.config.favoriten || []) || (g.snowcard || {}).nur_fahrt || !r.stand) continue;
      if ((Date.parse(heute) - Date.parse(r.stand)) / 864e5 > 3) continue;
      const minuten = Math.round(g.einstiege[0].min * f), neu = (w.neu_vorher || 0) + w.neu_tag;
      if (minuten <= maxMin && neu >= regel.neuschnee_cm && w.sonne >= regel.sonne && (w.regen || 0) < 1)
        out.push({ id: g.id, name: g.name, neu, sonne: w.sonne, minuten });
    }
    return out.sort((a, b) => b.neu * b.sonne - a.neu * a.sonne);
  }

  const api = { geschlossen, pulveralarm, KRITERIEN, PROFILE, TAGE, MIX, LAWINE, clamp, verkehrsfaktor, wetterpunkte, schneequalitaet, rangliste,
    begruendung, antwort, gewichtVorschlag };
  if (typeof module !== 'undefined') module.exports = api; else root.Bewertung = api;
})(typeof window !== 'undefined' ? window : globalThis);
