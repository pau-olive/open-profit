from __future__ import annotations

import http.client
import mimetypes
import os
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit


SITE_ROOT = Path(os.getenv("SITE_ROOT", "/site"))
BACKEND_BASE = os.getenv("KS_FRONTEND_BACKEND_URL", "http://backend:8000").rstrip("/")
LISTEN_PORT = int(os.getenv("PORT", "80"))


class FrontendHandler(SimpleHTTPRequestHandler):
    def translate_path(self, path: str) -> str:
        raw_path = urlsplit(path).path
        relative = raw_path.lstrip("/") or "index.html"
        full_path = SITE_ROOT / relative
        return str(full_path)

    def do_GET(self) -> None:
        if self.path.startswith("/api/"):
            self._proxy_request()
            return
        super().do_GET()

    def do_HEAD(self) -> None:
        if self.path.startswith("/api/"):
            self._proxy_request(send_body=False)
            return
        super().do_HEAD()

    def do_POST(self) -> None:
        self._proxy_request()

    def do_PUT(self) -> None:
        self._proxy_request()

    def do_PATCH(self) -> None:
        self._proxy_request()

    def do_DELETE(self) -> None:
        self._proxy_request()

    def do_OPTIONS(self) -> None:
        if self.path.startswith("/api/"):
            self._proxy_request(send_body=False)
            return
        self.send_response(204)
        self.end_headers()

    def end_headers(self) -> None:
        if not self.path.startswith("/api/"):
            self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
            self.send_header("Pragma", "no-cache")
            self.send_header("Expires", "0")
        super().end_headers()

    def _proxy_request(self, send_body: bool = True) -> None:
        backend = urlsplit(BACKEND_BASE)
        upstream_path = self.path[len("/api") :] or "/"
        body = self._read_request_body()

        connection_cls = http.client.HTTPSConnection if backend.scheme == "https" else http.client.HTTPConnection
        conn = connection_cls(backend.hostname, backend.port or (443 if backend.scheme == "https" else 80), timeout=120)

        headers = {key: value for key, value in self.headers.items()}
        headers["Host"] = backend.netloc
        headers["Connection"] = "close"

        try:
            conn.request(self.command, upstream_path, body=body, headers=headers)
            response = conn.getresponse()
            payload = response.read()

            self.send_response(response.status, response.reason)
            for header, value in response.getheaders():
                if header.lower() in {"connection", "transfer-encoding", "content-length", "content-encoding"}:
                    continue
                self.send_header(header, value)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()

            if send_body and self.command != "HEAD":
                self.wfile.write(payload)
        except Exception as exc:
            message = f"Proxy error: {exc}\n".encode("utf-8", errors="replace")
            self.send_response(502, "Bad Gateway")
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(message)))
            self.end_headers()
            if send_body and self.command != "HEAD":
                self.wfile.write(message)
        finally:
            conn.close()

    def _read_request_body(self) -> bytes | None:
        length = self.headers.get("Content-Length")
        if not length:
            return None
        try:
            size = int(length)
        except ValueError:
            return None
        if size <= 0:
            return None
        return self.rfile.read(size)

    def guess_type(self, path: str) -> str:
        guessed, _ = mimetypes.guess_type(path)
        return guessed or "application/octet-stream"


def main() -> None:
    os.chdir(SITE_ROOT)
    server = ThreadingHTTPServer(("0.0.0.0", LISTEN_PORT), FrontendHandler)
    print(f"Serving frontend on 0.0.0.0:{LISTEN_PORT} with backend proxy {BACKEND_BASE}")
    server.serve_forever()


if __name__ == "__main__":
    main()