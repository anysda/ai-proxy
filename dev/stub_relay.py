#!/usr/bin/env python3
"""Serve the CLIProxyAPI v8 management subset and /__stub__/ controls used by the local stack."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

CREDENTIALS: dict[str, dict] = {}
OAUTH: dict[str, dict] = {}
API_KEYS: list[str] = []
LOCK = threading.Lock()
SECRET = ""
PROVIDER = ""
PUBLIC_PORT = 8444


def credential_entry(name: str, provider: str, email: str, plan: str | None) -> dict:
    entry: dict = {
        "id": name,
        "name": name,
        "type": provider,
        "provider": provider,
        "status": "active",
        "status_message": "",
        "email": email,
    }
    if plan:
        entry["id_token"] = {"plan_type": plan}
    return entry


def key_etag() -> str:
    raw = json.dumps(API_KEYS, sort_keys=True).encode()
    return '"' + hashlib.sha256(raw).hexdigest() + '"'


class Handler(BaseHTTPRequestHandler):
    server_version = "CLIProxyAPI-stub/8.1.8"

    def log_message(self, fmt: str, *args: object) -> None:  # noqa: A003
        if self.path.startswith("/__stub__"):
            print(f"stub[{PROVIDER}] {fmt % args}", flush=True)

    # -- helpers ---------------------------------------------------------
    def send_json(self, code: int, payload: object, headers: dict | None = None) -> None:
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def authorized(self) -> bool:
        header = self.headers.get("Authorization", "")
        if header.startswith("Bearer "):
            return secrets.compare_digest(header[7:], SECRET)
        return False

    def body_json(self) -> object:
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        try:
            return json.loads(self.rfile.read(length))
        except json.JSONDecodeError:
            return {}

    def body(self) -> dict:
        parsed = self.body_json()
        return parsed if isinstance(parsed, dict) else {}

    # -- routing ---------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path.startswith("/__stub__"):
            return self.handle_stub_get(parsed)
        if not self.authorized():
            return self.send_json(401, {"error": "unauthorized"})
        if parsed.path == "/v8/management/credentials":
            with LOCK:
                files = list(CREDENTIALS.values())
            return self.send_json(200, {"files": files})
        if parsed.path == "/v8/management/config/access/api-keys":
            with LOCK:
                keys = list(API_KEYS)
            return self.send_json(200, keys, {"ETag": key_etag()})
        if parsed.path == "/v8/management/oauth/status":
            state = (parse_qs(parsed.query).get("state") or [""])[0]
            with LOCK:
                session = OAUTH.get(state)
            if session is None:
                return self.send_json(200, {"status": "error", "error": "unknown or expired state"})
            return self.send_json(200, {"status": session["status"], "error": session.get("error", "")})
        if parsed.path == "/v1/models":
            provider = "anthropic" if PROVIDER == "claude" else "openai"
            return self.send_json(200, {"data": [{"id": f"stub-{provider}-model"}]})
        return self.send_json(404, {"error": "not found"})

    def do_DELETE(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if not self.authorized():
            return self.send_json(401, {"error": "unauthorized"})
        if parsed.path == "/v8/management/credentials":
            name = (parse_qs(parsed.query).get("name") or [""])[0]
            with LOCK:
                existed = CREDENTIALS.pop(name, None)
            return self.send_json(200, {"status": "ok"} if existed else {"error": "not found"})
        return self.send_json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path.startswith("/__stub__"):
            return self.handle_stub_post(parsed)
        if not self.authorized():
            return self.send_json(401, {"error": "unauthorized"})
        if parsed.path == "/v8/management/oauth/auth-url":
            payload = self.body()
            query = parse_qs(parsed.query)
            is_webui = (query.get("is_webui") or ["0"])[0] in {"1", "true", "yes", "on"}
            provider = payload.get("provider") or (query.get("provider") or [""])[0]
            if not is_webui:
                return self.send_json(400, {"error": "is_webui is required for this stub"})
            state = secrets.token_urlsafe(24)
            target = payload.get("name") or payload.get("auth_index") or ""
            with LOCK:
                OAUTH[state] = {"status": "wait", "target": target, "error": ""}
            url = f"https://127.0.0.1:{PUBLIC_PORT}/stub-login?state={state}&provider={provider}"
            return self.send_json(200, {"status": "ok", "url": url, "state": state})
        return self.send_json(404, {"error": "not found"})

    def do_PATCH(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if not self.authorized():
            return self.send_json(401, {"error": "unauthorized"})
        if parsed.path == "/v8/management/config/access/api-keys":
            if_match = self.headers.get("If-Match")
            if if_match and if_match.strip() != key_etag():
                return self.send_json(412, {"error": "precondition_failed"})
            raw = self.body_json()
            if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
                return self.send_json(400, {"error": "invalid_json"})
            with LOCK:
                API_KEYS[:] = raw
            return self.send_json(200, {"status": "ok"}, {"ETag": key_etag()})
        return self.send_json(404, {"error": "not found"})

    # -- stub control ----------------------------------------------------
    def handle_stub_get(self, parsed) -> None:
        if parsed.path == "/__stub__/state":
            with LOCK:
                return self.send_json(
                    200,
                    {
                        "provider": PROVIDER,
                        "credentials": list(CREDENTIALS.values()),
                        "api_keys": API_KEYS,
                        "oauth": OAUTH,
                    },
                )
        return self.send_json(404, {"error": "not found"})

    def handle_stub_post(self, parsed) -> None:
        payload = self.body()
        if parsed.path == "/__stub__/oauth/complete":
            state = payload.get("state") or next(
                (key for key, value in OAUTH.items() if value["status"] == "wait"), ""
            )
            email = payload.get("email") or "owner@example.com"
            plan = payload.get("plan")
            provider = "claude" if PROVIDER == "claude" else "codex"
            name = f"{provider}-{re.sub(r'[^a-z0-9]+', '-', email.lower())}.json"
            with LOCK:
                session = OAUTH.get(state)
                if session is None:
                    return self.send_json(404, {"error": "unknown state"})
                session["status"] = "ok"
                CREDENTIALS[name] = credential_entry(name, provider, email, plan)
            return self.send_json(200, {"status": "ok"})
        if parsed.path == "/__stub__/oauth/fail":
            state = payload.get("state") or next(
                (key for key, value in OAUTH.items() if value["status"] == "wait"), ""
            )
            with LOCK:
                session = OAUTH.get(state)
                if session is not None:
                    session["status"] = "error"
                    session["error"] = payload.get("message") or "OAuth failed"
            return self.send_json(200, {"status": "ok"})
        if parsed.path == "/__stub__/credentials/status":
            name = payload.get("name") or ""
            with LOCK:
                entry = CREDENTIALS.get(name) or next(iter(CREDENTIALS.values()), None)
                if entry is None:
                    return self.send_json(404, {"error": "no credential"})
                entry["status"] = payload.get("status") or "active"
                entry["status_message"] = payload.get("status_message") or ""
            return self.send_json(200, {"status": "ok"})
        if parsed.path == "/__stub__/reset":
            with LOCK:
                CREDENTIALS.clear()
                OAUTH.clear()
                API_KEYS.clear()
            return self.send_json(200, {"status": "ok"})
        return self.send_json(404, {"error": "not found"})


def main() -> None:
    global SECRET, PROVIDER, PUBLIC_PORT
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--provider", choices=["claude", "codex"], required=True)
    parser.add_argument("--secret-file", required=True)
    parser.add_argument("--public-port", type=int, default=8444)
    args = parser.parse_args()
    SECRET = open(args.secret_file, encoding="utf-8").read().strip()
    PROVIDER = args.provider
    PUBLIC_PORT = args.public_port
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"stub relay {args.provider} on 127.0.0.1:{args.port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
