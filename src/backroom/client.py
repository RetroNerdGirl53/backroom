"""A counter on another PC. The browser stays on this machine and the shop stays on the server."""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen


class _ProxyServer(ThreadingHTTPServer):
    allow_reuse_address = True


def serve_proxy(upstream: str, host: str = "127.0.0.1", port: int = 8471) -> None:
    server = make_proxy(upstream, host, port)
    try:
        server.serve_forever()
    finally:
        server.server_close()


def make_proxy(upstream: str, host: str = "127.0.0.1", port: int = 8471) -> ThreadingHTTPServer:
    origin = upstream.rstrip("/")
    return _ProxyServer((host, port), _handler(origin))


def _allowed(path: str) -> bool:
    if path in {"/", "/index.html", "/api/status", "/api/journal", "/api/command"}:
        return True
    if not path.startswith("/static/"):
        return False
    name = path.removeprefix("/static/")
    return bool(name) and not name.startswith(".") and "/" not in name and "\\" not in name


def _handler(origin: str) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            self._forward(None)

        def do_POST(self) -> None:
            length_text = self.headers.get("Content-Length", "0") or "0"
            try:
                length = int(length_text)
            except ValueError:
                self.close_connection = True
                self._send(400, b'{"error":"Send a content length."}', "application/json")
                return
            if length < 0 or length > 100_000:
                self.close_connection = True
                message = b'{"error":"That request is too large."}' if length > 100_000 else b'{"error":"Send a content length."}'
                status = 413 if length > 100_000 else 400
                self._send(status, message, "application/json")
                return
            self._forward(self.rfile.read(length))

        def _forward(self, body: bytes | None) -> None:
            path = urlparse(self.path).path
            if not _allowed(path):
                self._send(404, b'{"error":"Not found."}', "application/json")
                return
            request = Request(origin + path, data=body, method=self.command)
            if body is not None:
                request.add_header("Content-Type", self.headers.get("Content-Type", "application/json"))
            try:
                with urlopen(request, timeout=30) as response:
                    payload = response.read()
                    status = response.status
                    content_type = response.headers.get("Content-Type", "application/octet-stream")
            except HTTPError as exc:
                payload = exc.read()
                status = exc.code
                content_type = exc.headers.get("Content-Type", "application/json")
            except URLError:
                payload = json.dumps({"error": f"Cannot reach the shop server at {origin}."}).encode("utf-8")
                status = 502
                content_type = "application/json"
            self._send(status, payload, content_type)

        def _send(self, status: int, payload: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(payload)

    return Handler
