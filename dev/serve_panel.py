#!/usr/bin/env python3
"""Same-origin static server for the generated panel plus an /api reverse proxy.

Used by dev/run_local.sh so the browser sees one origin (http://127.0.0.1:4901)
exactly like behind Caddy. Not part of the product.
"""

from __future__ import annotations

import argparse
import http.client
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

PANEL_DIR = Path(".")
API_PORT = 8090


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: object) -> None:  # noqa: A003
        if not self.path.startswith("/_nuxt"):
            print(f"panel {fmt % args}", flush=True)

    def proxy(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None
        conn = http.client.HTTPConnection("127.0.0.1", API_PORT, timeout=30)
        headers = {key: value for key, value in self.headers.items() if key.lower() != "host"}
        headers["Host"] = "127.0.0.1:4901"
        conn.request(self.command, self.path, body=body, headers=headers)
        response = conn.getresponse()
        payload = response.read()
        self.send_response(response.status)
        for name, value in response.getheaders():
            if name.lower() in {"content-length", "transfer-encoding", "connection"}:
                continue
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def serve_file(self) -> None:
        path = urlparse(self.path).path
        candidate = (PANEL_DIR / path.lstrip("/")).resolve()
        if PANEL_DIR not in candidate.parents and candidate != PANEL_DIR:
            self.send_error(403)
            return
        if candidate.is_dir():
            candidate = candidate / "index.html"
        if not candidate.is_file():
            candidate = PANEL_DIR / "index.html"
        if not candidate.is_file():
            self.send_error(404)
            return
        data = candidate.read_bytes()
        types = {
            ".html": "text/html; charset=utf-8",
            ".js": "text/javascript",
            ".mjs": "text/javascript",
            ".css": "text/css",
            ".json": "application/json",
            ".svg": "image/svg+xml",
            ".png": "image/png",
            ".ico": "image/x-icon",
            ".woff2": "font/woff2",
        }
        self.send_response(200)
        self.send_header("Content-Type", types.get(candidate.suffix, "application/octet-stream"))
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        if self.path.startswith("/api/"):
            self.proxy()
        else:
            self.serve_file()

    def do_POST(self) -> None:  # noqa: N802
        self.proxy()

    def do_DELETE(self) -> None:  # noqa: N802
        self.proxy()

    def do_PUT(self) -> None:  # noqa: N802
        self.proxy()


def main() -> None:
    global PANEL_DIR, API_PORT
    parser = argparse.ArgumentParser()
    parser.add_argument("--panel-dir", required=True)
    parser.add_argument("--api-port", type=int, default=8090)
    parser.add_argument("--port", type=int, default=4901)
    args = parser.parse_args()
    PANEL_DIR = Path(args.panel_dir).resolve()
    API_PORT = args.api_port
    if not (PANEL_DIR / "index.html").is_file():
        raise SystemExit(f"panel bundle not found in {PANEL_DIR}; run pnpm generate first")
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"panel on http://127.0.0.1:{args.port}/ serving {PANEL_DIR}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
