#!/usr/bin/env python3
"""Static file server + reverse proxy to FastAPI backend."""
import http.server
import os
import urllib.request
import urllib.error

PORT = int(os.getenv("PORT", "8765"))
DIR = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.getenv("BACKEND_URL", "http://127.0.0.1:8000").rstrip("/")


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=DIR, **kwargs)

    def log_message(self, fmt, *args):
        pass  # silent

    def do_GET(self):
        if self.path.startswith("/api/") or self._is_api_path():
            self._proxy()
        else:
            super().do_GET()

    def do_POST(self):
        if self.path.startswith("/api/") or self._is_api_path():
            self._proxy()
        else:
            self.send_error(405)

    def do_PATCH(self):
        if self.path.startswith("/api/") or self._is_api_path():
            self._proxy()
        else:
            self.send_error(405)

    def do_DELETE(self):
        if self.path.startswith("/api/") or self._is_api_path():
            self._proxy()
        else:
            self.send_error(405)

    def do_OPTIONS(self):
        self.send_response(200)
        self._cors_headers()
        self.end_headers()

    def _is_api_path(self):
        # Proxy anything that isn't a known static file extension
        static_exts = ('.html', '.js', '.css', '.png', '.jpg', '.svg', '.ico', '.woff', '.woff2', '.ttf')
        p = self.path.split('?')[0]
        if p == '/' or p.endswith(static_exts):
            return False
        # Proxy known API prefixes
        api_prefixes = (
            '/auth/', '/admin/', '/monitor/', '/links/', '/ejecutar',
            '/scrapers/', '/amazon-scrapers/', '/amazon_scrapers/',
            '/worker/', '/worker-portable/', '/health', '/incidencias/', '/buscador',
            '/logs', '/ia/', '/billing/', '/discount-codes',
            '/productos', '/comparaciones', '/listas/', '/analytics/',
            '/api-keys/', '/account/',
        )
        return any(p.startswith(pfx) for pfx in api_prefixes)

    def _proxy(self):
        target = BACKEND + self.path
        length = int(self.headers.get('Content-Length', 0))
        body = self.rfile.read(length) if length else None

        # Forward headers (exclude host)
        fwd_headers = {}
        for key, val in self.headers.items():
            if key.lower() not in ('host', 'connection', 'transfer-encoding'):
                fwd_headers[key] = val

        # Rutas lentas (scrape de precios, análisis) necesitan más tiempo
        _slow = ('/comprobar-precios', '/backfill', '/analysis-queue')
        _timeout = 120 if any(self.path.startswith(s) or s in self.path for s in _slow) else 30

        req = urllib.request.Request(target, data=body, headers=fwd_headers, method=self.command)
        try:
            with urllib.request.urlopen(req, timeout=_timeout) as resp:
                self.send_response(resp.status)
                self._cors_headers()
                for key, val in resp.headers.items():
                    if key.lower() not in ('transfer-encoding', 'connection'):
                        self.send_header(key, val)
                self.end_headers()
                self.wfile.write(resp.read())
        except urllib.error.HTTPError as e:
            self.send_response(e.code)
            self._cors_headers()
            for key, val in e.headers.items():
                if key.lower() not in ('transfer-encoding', 'connection'):
                    self.send_header(key, val)
            self.end_headers()
            self.wfile.write(e.read())
        except Exception as e:
            self.send_response(502)
            self._cors_headers()
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(f'{{"detail":"Proxy error: {e}"}}'.encode())

    def _cors_headers(self):
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, PATCH, DELETE, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type, Authorization')


if __name__ == '__main__':
    import socketserver
    class ThreadingServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True
    server = ThreadingServer(('0.0.0.0', PORT), Handler)
    print(f'Backend panel running on http://0.0.0.0:{PORT}  (proxy → {BACKEND})')
    server.serve_forever()
