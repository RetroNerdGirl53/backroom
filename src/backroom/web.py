"""HTTP counter. Binds to localhost and serves the blue browse screen."""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from backroom.service import Counter

STATIC = Path(__file__).resolve().parent / "static"
TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
}


def serve(counter: Counter, host: str = "127.0.0.1", port: int = 8471) -> None:
    server = make_server(counter, host, port)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        counter.close()


class _Server(ThreadingHTTPServer):
    allow_reuse_address = True


def make_server(counter: Counter, host: str = "127.0.0.1", port: int = 8471) -> ThreadingHTTPServer:
    return _Server((host, port), _handler(counter))


def _handler(counter: Counter) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            path = urlparse(self.path).path
            if path == "/api/status":
                self._json(200, counter.status())
                return
            if path == "/api/journal":
                self._json(200, {"journal": counter.journal.recent()})
                return
            if path in {"/", "/index.html"}:
                self._file(STATIC / "index.html")
                return
            if path.startswith("/static/"):
                name = path.removeprefix("/static/")
                if name.startswith(".") or "/" in name or "\\" in name:
                    self._json(404, {"error": "Not found."})
                    return
                self._file(STATIC / name)
                return
            self._json(404, {"error": "Not found."})

        def do_POST(self) -> None:
            path = urlparse(self.path).path
            if path != "/api/command":
                self._json(404, {"error": "Not found."})
                return
            length_text = self.headers.get("Content-Length", "0") or "0"
            try:
                length = int(length_text)
            except ValueError:
                self.close_connection = True
                self._json(400, {"error": "Send a content length."})
                return
            if length < 0:
                self.close_connection = True
                self._json(400, {"error": "Send a content length."})
                return
            if length > 100_000:
                self.close_connection = True
                self._json(413, {"error": "That request is too large."})
                return
            try:
                body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._json(400, {"error": "Send JSON."})
                return
            if not isinstance(body, dict):
                self._json(400, {"error": "Send a JSON object."})
                return
            text = body.get("text", "")
            if not isinstance(text, str):
                text = str(text)
            try:
                page = int(body.get("page", 0))
            except (TypeError, ValueError):
                page = 0
            try:
                payload = counter.command(text, page)
            except Exception as exc:  # noqa: BLE001 - the counter must answer with a sentence
                self._json(500, {"error": f"Backroom hit a problem: {exc}"})
                return
            self._json(200, payload)

        def _file(self, path: Path) -> None:
            if not path.is_file():
                self._json(404, {"error": "Not found."})
                return
            data = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", TYPES.get(path.suffix, "application/octet-stream"))
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _json(self, status: int, payload: dict[str, object]) -> None:
            data = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

    return Handler
