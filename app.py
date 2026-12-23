"""Skitag-Finder: kleiner Server, nur auf diesem Rechner erreichbar."""
import datetime as dt
import json
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import daten

PORT = 8765
FRISCH, NACH_AUSFALL = 1800, 300  # Sekunden bis zur nächsten Aktualisierung


class Lager:
    """Hält den letzten Stand im Speicher und erneuert ihn im Hintergrund."""

    def __init__(self, laden=daten.laden):
        self.laden, self.stand, self.lock = laden, None, threading.Lock()

    def veraltet(self):
        if self.stand is None:
            return True
        frist = NACH_AUSFALL if self.stand['warnungen'] else FRISCH
        return (time.time() - self.stand['geladen'] > frist
                or self.stand['heute'] != dt.date.today().isoformat())

    def erneuern(self):
        with self.lock:
            if not self.veraltet():
                return
            try:
                self.stand = self.laden()
            except Exception as exc:
                print(f'Aktualisierung: {type(exc).__name__}: {exc}', file=sys.stderr)
                if self.stand is None:
                    raise

    def holen(self):
        # Nur warten, wenn es gar keinen oder einen Stand von gestern gibt; sonst sofort antworten.
        if self.stand is None or self.stand['heute'] != dt.date.today().isoformat():
            self.erneuern()
        return self.stand

    def schleife(self):
        while True:
            try:
                self.erneuern()
            except Exception:
                pass  # steht schon im Protokoll, nächster Versuch in einer Minute
            time.sleep(60)


LAGER = Lager()


def veroeffentlichen(stand):
    """Der Stand samt Angaben, die die Seite zum Bewerten braucht (ohne Startkoordinaten)."""
    config = {k: daten.CONFIG[k] for k in ('start_name', 'verkehr', 'ferien', 'pulveralarm', 'google_key', 'favoriten') if k in daten.CONFIG}
    return dict(stand, config=config)


DATEIEN = {'/': ('index.html', 'text/html; charset=utf-8'), '/bewertung.js': ('bewertung.js', 'text/javascript; charset=utf-8'),
           '/apple-touch-icon.png': ('apple-touch-icon.png', 'image/png'),
           '/sw.js': ('sw.js', 'text/javascript; charset=utf-8')}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, data, content, status=200):
        self.send_response(status)
        self.send_header('Content-Type', content)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(data)

    def json(self, value, status=200):
        self.send(json.dumps(value, ensure_ascii=False).encode(), 'application/json; charset=utf-8', status)

    def do_GET(self):
        port = self.server.server_port
        if self.headers.get('Host') not in (f'127.0.0.1:{port}', f'localhost:{port}'):
            return self.send(b'Nur lokal', 'text/plain', 403)
        path = urlsplit(self.path).path
        if path in DATEIEN:
            name, art = DATEIEN[path]
            return self.send((daten.ROOT / name).read_bytes(), art)
        if path != '/daten.json':
            return self.send(b'Nicht gefunden', 'text/plain', 404)
        try:
            self.json(veroeffentlichen(LAGER.holen()))
        except Exception:
            self.json(dict(fehler='Keine Daten abrufbar. Bitte die Internetverbindung prüfen.'), 502)


def pruefen():
    """python3 app.py --check: zeigt, was die Quellen gerade liefern und was fehlt."""
    stand = daten.laden()
    print('Warnungen:', '; '.join(stand['warnungen']) or 'keine')
    for g in stand['gebiete']:
        r = g['bericht']
        fehlt = [name for name, ok in (
            ('aktueller Bericht', r), ('offene km', r and (r['km_offen'] or r['zu'])),
            ('Schneehöhe', r and (r['schnee_max'] or r['zu'])), ('Wetter', g['wetter']), ('Fahrzeit', g['einstiege'])) if not ok]
        print(f"{g['name'][:45]:45} {'zu' if r and r['zu'] else 'offen' if r else '?':6} fehlt: {', '.join(fehlt) or '-'}")


def main():
    if '--check' in sys.argv:
        return pruefen()
    address = f'http://127.0.0.1:{PORT}/'
    browser = '--no-browser' not in sys.argv
    try:
        server = ThreadingHTTPServer(('127.0.0.1', PORT), Handler)
    except OSError:
        print(f'Port {PORT} ist belegt, vermutlich läuft der Skitag-Finder schon: {address}')
        if browser:
            webbrowser.open(address)
        return
    threading.Thread(target=LAGER.schleife, daemon=True).start()
    print(f'Skitag-Finder läuft: {address}   (Beenden mit Ctrl+C)', flush=True)
    if browser:
        threading.Timer(0.3, webbrowser.open, args=(address,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()


if __name__ == '__main__':
    main()
