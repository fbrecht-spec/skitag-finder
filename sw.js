// Offline-Modus: Seite aus dem Speicher, Daten zuerst aus dem Netz und sonst der letzte Stand
const NAME = 'skitag-v1';
const SEITE = ['./', 'index.html', 'bewertung.js', 'apple-touch-icon.png'];
self.addEventListener('install', e => e.waitUntil(caches.open(NAME).then(c => c.addAll(SEITE)).then(() => self.skipWaiting())));
self.addEventListener('activate', e => e.waitUntil(caches.keys()
  .then(keys => Promise.all(keys.filter(k => k !== NAME).map(k => caches.delete(k)))).then(() => self.clients.claim())));
self.addEventListener('fetch', e => {
  const url = new URL(e.request.url);
  if (e.request.method !== 'GET' || url.origin !== location.origin) return;
  // Netz zuerst, damit neue Versionen sofort ankommen; ohne Netz der gespeicherte Stand
  e.respondWith(fetch(e.request).then(res => {
    if (res.ok) { const kopie = res.clone(); caches.open(NAME).then(c => c.put(url.pathname.endsWith('daten.json') ? 'daten.json' : e.request, kopie)); }
    return res;
  }).catch(() => caches.match(url.pathname.endsWith('daten.json') ? 'daten.json' : e.request).then(r => r || caches.match('index.html'))));
});
