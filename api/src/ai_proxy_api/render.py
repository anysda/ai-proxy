"""Rendering of every file ``init`` writes.

Pure string builds (no file system writes, no ownership changes) so the
rendered content can be tested directly. :mod:`ai_proxy_api.provision` decides
where the content goes and which mode and owner it gets.
"""

from __future__ import annotations

from collections.abc import Sequence

import yaml

from .settings import (
    BROWSER_IDLE_SECONDS_DEFAULT,
    BROWSER_PORT_DEFAULT,
    OPENAI_CATALOG,
    PANEL_PORT,
    InstallPaths,
)

# Loopback Caddy listener for the relay OAuth callback; the remote browser is
# redirected here and only the callback paths are forwarded to the relay.
OAUTH_PROXY_PORT = 8082


def _body_limit(size: str) -> str:
    """The ``request_body`` block of one Caddy handler, indented inside it."""
    return f"\t\trequest_body {{\n\t\t\tmax_size {size}\n\t\t}}\n"


def render_caddyfile(paths: InstallPaths) -> str:
    """The Caddy configuration for the panel, both relays and the browser stream.

    One TLS site on ``PANEL_PORT`` carries the panel, the panel API, the client
    endpoints and the noVNC websocket: the stream shares the panel origin, so its
    connection uses the same Secure session cookie. TCP 443 belongs to the Xray
    Reality inbound and is never bound here.
    """
    ip = paths.ip
    # A static Nuxt build injects its bootstrap and payload inline and there is no
    # server-side nonce, so script-src needs 'unsafe-inline'. The panel never
    # renders user-supplied HTML, which keeps the practical XSS surface unchanged.
    csp = (
        "default-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'; "
        "object-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
        "font-src 'self' data:; img-src 'self' data:; "
        f"connect-src 'self' wss://{ip}:{PANEL_PORT}"
    )
    return f"""{{
\tdefault_sni {ip}
\t# Port 80 answers ACME HTTP-01 only: the panel lives on 8443 and TCP 443
\t# belongs to Reality, so an HTTP->HTTPS redirect would point at the wrong
\t# protocol.
\tauto_https disable_redirects
\t# No local process may rewrite the routing rules.
\tadmin off
}}

# Panel, panel API, client endpoints, the browser stream and static files.
https://{ip}:{PANEL_PORT} {{
\ttls {{
\t\tissuer acme {{
\t\t\tprofile shortlived
\t\t\t# TCP 443 belongs to the Reality inbound, so the IP certificate is
\t\t\t# renewed over HTTP-01 on port 80 only.
\t\t\tdisable_tlsalpn_challenge
\t\t}}
\t}}

\tlog {{
\t\toutput stdout
\t\tformat console
\t}}

\theader {{
\t\tContent-Security-Policy "{csp}"
\t\tX-Content-Type-Options "nosniff"
\t\tReferrer-Policy "no-referrer"
\t}}

\thandle /healthz {{
\t\theader Content-Type "application/json"
\t\trespond `{{"status":"ok"}}` 200
\t}}

\thandle /v1/* {{
\t\trespond "Not found" 404
\t}}
\thandle /v8/* {{
\t\trespond "Not found" 404
\t}}
\thandle /management.html {{
\t\trespond "Not found" 404
\t}}
\thandle /anthropic/v8/* {{
\t\trespond "Not found" 404
\t}}
\thandle /anthropic/management.html {{
\t\trespond "Not found" 404
\t}}
\thandle /openai/v8/* {{
\t\trespond "Not found" 404
\t}}
\thandle /openai/management.html {{
\t\trespond "Not found" 404
\t}}

\thandle /api/* {{
{_body_limit("1MB")}\t\treverse_proxy 127.0.0.1:8090 {{
\t\t\theader_up X-Forwarded-For {{http.request.remote.host}}
\t\t}}
\t}}

\t# The bare endpoint paths go to the relay so a client sees the relay's 404
\t# instead of the panel's SPA fallback page.
\thandle /anthropic {{
{_body_limit("64MB")}\t\treverse_proxy 127.0.0.1:{paths.relay_port("anthropic")} {{
\t\t\t# The relay needs the client token, never the panel session cookie.
\t\t\theader_up -Cookie
\t\t}}
\t}}
\thandle /openai {{
{_body_limit("64MB")}\t\treverse_proxy 127.0.0.1:{paths.relay_port("openai")} {{
\t\t\t# The relay needs the client token, never the panel session cookie.
\t\t\theader_up -Cookie
\t\t}}
\t}}
\thandle_path /anthropic/* {{
{_body_limit("64MB")}\t\treverse_proxy 127.0.0.1:{paths.relay_port("anthropic")} {{
\t\t\t# The relay needs the client token, never the panel session cookie.
\t\t\theader_up -Cookie
\t\t}}
\t}}
\thandle_path /openai/* {{
{_body_limit("64MB")}\t\treverse_proxy 127.0.0.1:{paths.relay_port("openai")} {{
\t\t\t# The relay needs the client token, never the panel session cookie.
\t\t\theader_up -Cookie
\t\t}}
\t}}

\t# The noVNC websocket uses the same Secure panel cookie through forward_auth.
\thandle /websockify {{
\t\tforward_auth 127.0.0.1:8090 {{
\t\t\turi /api/browser/auth
\t\t\t# The probe is plain HTTP; forwarding the upgrade headers makes
\t\t\t# uvicorn log an unsupported websocket request on every connect.
\t\t\theader_up -Upgrade
\t\t\theader_up -Connection
\t\t}}
\t\treverse_proxy 127.0.0.1:{BROWSER_PORT_DEFAULT}
\t}}

\thandle {{
\t\troot * {paths.web_dir}
\t\ttry_files {{path}} /index.html
\t\tfile_server
\t}}
}}

# Port 80 exists only for the ACME HTTP-01 challenge and for the automatic
# HTTP->HTTPS redirect to stay off: the panel lives on 8443 and TCP 443 belongs
# to Reality, so a redirect to https://<IP> would reach the wrong server.
http://{ip} {{
\trespond 404
}}

# The relay OAuth callback lands on the remote browser localhost. The browser
# cannot reach the relay ports, so its connections there are redirected to this
# loopback listener, which forwards only the callback paths.
http://127.0.0.1:{OAUTH_PROXY_PORT} {{
\t# Loopback only: the remote browser is the only client of this site.
\tbind 127.0.0.1
\thandle /codex/callback {{
\t\treverse_proxy 127.0.0.1:{paths.relay_port("openai")} {{
\t\t\t# The relay needs the client token, never the panel session cookie.
\t\t\theader_up -Cookie
\t\t}}
\t}}
\thandle /anthropic/callback {{
\t\treverse_proxy 127.0.0.1:{paths.relay_port("anthropic")} {{
\t\t\t# The relay needs the client token, never the panel session cookie.
\t\t\theader_up -Cookie
\t\t}}
\t}}
\thandle {{
\t\trespond "Not found" 404
\t}}
}}
"""


def render_api_env(paths: InstallPaths) -> str:
    """The exact environment the API unit and the installer's Python calls use."""
    ip = paths.ip
    lines = [
        f"AI_PROXY_IP={ip}",
        f"AI_PROXY_PANEL_ORIGIN=https://{ip}:{PANEL_PORT}",
        f"AI_PROXY_ALLOWED_HOSTS={ip},{ip}:{PANEL_PORT}",
        f"AI_PROXY_DB={paths.db}",
        "AI_PROXY_COOKIE_SECURE=1",
        f"AI_PROXY_STREAM_URL=https://{ip}:{PANEL_PORT}/websockify",
        f"AI_PROXY_CLAUDE_RELAY_URL=http://127.0.0.1:{paths.relay_port('anthropic')}",
        f"AI_PROXY_CLAUDE_SECRET_FILE={paths.relay_secret_file('anthropic')}",
        f"AI_PROXY_OPENAI_RELAY_URL=http://127.0.0.1:{paths.relay_port('openai')}",
        f"AI_PROXY_OPENAI_SECRET_FILE={paths.relay_secret_file('openai')}",
        "AI_PROXY_BROWSER_UNIT=ai-proxy-browser",
        f"AI_PROXY_BROWSER_PORT={BROWSER_PORT_DEFAULT}",
        f"AI_PROXY_BROWSER_URL_FILE={paths.browser_url_file}",
        f"AI_PROXY_BROWSER_IDLE_SECONDS={BROWSER_IDLE_SECONDS_DEFAULT}",
        "AI_PROXY_LOG_LEVEL=info",
    ]
    return "\n".join(lines) + "\n"


def render_browser_env(paths: InstallPaths) -> str:
    """Non-secret environment shared with the browser unit."""
    return f"PANEL_ORIGIN=https://{paths.ip}:{PANEL_PORT}\n"


def render_relay_yaml(paths: InstallPaths, provider: str, secret: str, api_keys: Sequence[str]) -> str:
    """One CLIProxyAPI configuration file (claude or codex relay)."""
    document = {
        "config-version": 8,
        "server": {
            "host": "127.0.0.1",
            "port": paths.relay_port(provider),
            "max-request-body-bytes": 67108864,
            "discovery": {"enabled": False},
            "response-compression": {"enabled": True},
        },
        "management": {
            "allow-remote": False,
            "secret-key": secret,
            "disable-control-panel": True,
            "disable-auto-update-panel": True,
        },
        "oauth": {"auth-dir": str(paths.relay_auth_dir(provider))},
        "access": {"api-keys": list(api_keys)},
        "requests": {"proxy-url": ""},
        "observability": {
            "logs": {
                "debug": False,
                "logging-to-file": False,
                "request-log": False,
                "logs-max-total-size-mb": 0,
            },
            "usage": {"usage-statistics-enabled": False},
        },
        "routing": {
            "session-affinity": True,
            "session-affinity-ttl": "1h",
        },
        "upstream": {
            "claude": {
                "header-defaults": {
                    "stabilize-device-profile": True,
                    "timezone": "America/New_York",
                    "client-request-id": "on",
                },
            },
            "codex": {
                "upstream-request-compression": True,
                "disable-codex-cloaking": False,
            },
        },
    }
    if provider == "openai":
        document["models"] = {"catalog": str(paths.data / OPENAI_CATALOG)}
    header = "# CLIProxyAPI configuration rendered by ai-proxy init.\n"
    return header + yaml.safe_dump(document, sort_keys=False, default_flow_style=False)
