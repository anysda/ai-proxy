"""Rendered Caddy, environment and relay configuration."""

from __future__ import annotations

from pathlib import Path

import yaml

from ai_proxy_api.render import render_api_env, render_browser_env, render_caddyfile, render_relay_yaml
from ai_proxy_api.settings import InstallPaths, Settings


def make_paths(tmp_path: Path, ip: str = "203.0.113.7") -> InstallPaths:
    data = tmp_path / "data"
    return InstallPaths(ip=ip, etc=tmp_path / "etc", data=data, opt=tmp_path / "opt", db=data / "panel.db")


def test_caddyfile_contains_every_required_route(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)
    caddyfile = render_caddyfile(paths)

    assert "default_sni 203.0.113.7" in caddyfile
    assert "admin off" in caddyfile
    assert "auto_https disable_redirects" in caddyfile
    assert caddyfile.count("profile shortlived") == 1
    assert "https://203.0.113.7:8443 {" in caddyfile
    assert "disable_tlsalpn_challenge" in caddyfile
    assert "https://203.0.113.7 {" not in caddyfile
    assert "port 443" not in caddyfile
    assert "/api/*" in caddyfile and "reverse_proxy 127.0.0.1:8090" in caddyfile
    assert "header_up X-Forwarded-For {http.request.remote.host}" in caddyfile
    assert "handle /anthropic {" in caddyfile and "reverse_proxy 127.0.0.1:8317" in caddyfile
    assert "handle /openai {" in caddyfile and "reverse_proxy 127.0.0.1:8318" in caddyfile
    for forbidden in (
        "handle /v1/*",
        "handle /v8/*",
        "handle /management.html",
        "handle /anthropic/v8/*",
        "handle /anthropic/management.html",
        "handle /openai/v8/*",
        "handle /openai/management.html",
    ):
        assert forbidden in caddyfile, forbidden
    assert "handle /websockify {" in caddyfile
    assert "forward_auth 127.0.0.1:8090" in caddyfile
    assert "uri /api/browser/auth" in caddyfile
    assert "header_up -Upgrade" in caddyfile
    assert "header_up -Connection" in caddyfile
    assert "reverse_proxy 127.0.0.1:8444" in caddyfile
    assert "header_up Authorization" not in caddyfile
    assert "KASMVNC" not in caddyfile
    assert "Content-Security-Policy" in caddyfile
    assert "default-src 'self'" in caddyfile
    assert "script-src 'self' 'unsafe-inline'" in caddyfile
    assert "style-src 'self' 'unsafe-inline'" in caddyfile
    assert "font-src 'self' data:" in caddyfile
    assert "base-uri 'none'" in caddyfile
    assert "form-action 'self'" in caddyfile
    assert "object-src 'none'" in caddyfile
    assert "frame-ancestors 'none'" in caddyfile
    assert "frame-src" not in caddyfile
    assert "connect-src 'self' wss://203.0.113.7:8443" in caddyfile
    assert "X-Content-Type-Options" in caddyfile
    assert "Referrer-Policy" in caddyfile


def test_caddyfile_forwards_only_the_relay_callback_paths(tmp_path: Path) -> None:
    caddyfile = render_caddyfile(make_paths(tmp_path))
    assert "http://203.0.113.7 {" in caddyfile
    assert "http://127.0.0.1:8082 {" in caddyfile
    assert "handle /codex/callback {" in caddyfile
    assert "handle /anthropic/callback {" in caddyfile
    assert caddyfile.count("reverse_proxy 127.0.0.1:8318") == 3
    assert caddyfile.count("reverse_proxy 127.0.0.1:8317") == 3
    # The proxy listener is the only other site and it has no TLS of its own.
    assert caddyfile.count("profile shortlived") == 1


def test_relay_proxies_do_not_forward_the_panel_cookie(tmp_path: Path) -> None:
    caddyfile = render_caddyfile(make_paths(tmp_path))

    # Four client endpoints plus the two loopback callback forwards.
    assert caddyfile.count("header_up -Cookie") == 6
    api_block = caddyfile.split("handle /api/*")[1].split("handle /anthropic ")[0]
    assert "header_up -Cookie" not in api_block


def test_caddyfile_caps_request_bodies_before_proxying(tmp_path: Path) -> None:
    caddyfile = render_caddyfile(make_paths(tmp_path))
    assert "request_body" in caddyfile
    assert caddyfile.count("max_size 1MB") == 1
    assert caddyfile.count("max_size 64MB") == 4


def test_api_env_lists_exactly_the_api_settings(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)
    values = dict(line.split("=", 1) for line in render_api_env(paths).splitlines())
    assert list(values) == [
        "AI_PROXY_IP",
        "AI_PROXY_PANEL_ORIGIN",
        "AI_PROXY_ALLOWED_HOSTS",
        "AI_PROXY_DB",
        "AI_PROXY_COOKIE_SECURE",
        "AI_PROXY_STREAM_URL",
        "AI_PROXY_CLAUDE_RELAY_URL",
        "AI_PROXY_CLAUDE_SECRET_FILE",
        "AI_PROXY_OPENAI_RELAY_URL",
        "AI_PROXY_OPENAI_SECRET_FILE",
        "AI_PROXY_BROWSER_UNIT",
        "AI_PROXY_BROWSER_PORT",
        "AI_PROXY_BROWSER_URL_FILE",
        "AI_PROXY_BROWSER_IDLE_SECONDS",
        "AI_PROXY_LOG_LEVEL",
    ]
    assert values["AI_PROXY_PANEL_ORIGIN"] == "https://203.0.113.7:8443"
    assert values["AI_PROXY_ALLOWED_HOSTS"] == "203.0.113.7,203.0.113.7:8443"
    assert values["AI_PROXY_DB"] == str(paths.db)
    assert values["AI_PROXY_STREAM_URL"] == "https://203.0.113.7:8443/websockify"
    assert values["AI_PROXY_COOKIE_SECURE"] == "1"
    assert values["AI_PROXY_BROWSER_URL_FILE"] == str(paths.data / "browser-url")
    assert paths.browser_dir not in Path(values["AI_PROXY_BROWSER_URL_FILE"]).parents
    assert "AI_PROXY_HOST" not in values and "AI_PROXY_PORT" not in values


def test_browser_env_has_no_stream_credentials(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)
    assert render_browser_env(paths) == "PANEL_ORIGIN=https://203.0.113.7:8443\n"


def test_relay_yaml_content(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)
    for provider, port, auth_dir in (("anthropic", 8317, "claude"), ("openai", 8318, "openai")):
        document = yaml.safe_load(render_relay_yaml(paths, provider, "secret-hex", ["client-key"]))
        assert document["config-version"] == 8
        assert document["server"] == {
            "host": "127.0.0.1",
            "port": port,
            "max-request-body-bytes": 67108864,
            "discovery": {"enabled": False},
            "response-compression": {"enabled": True},
        }
        assert document["management"] == {
            "allow-remote": False,
            "secret-key": "secret-hex",
            "disable-control-panel": True,
            "disable-auto-update-panel": True,
        }
        assert document["oauth"]["auth-dir"] == str(paths.data / "relay" / auth_dir / "auths")
        if provider == "openai":
            env = dict(line.split("=", 1) for line in render_api_env(paths).splitlines() if "=" in line)
            assert document["models"] == {"catalog": str(Settings.from_env(env).openai_catalog)}
        else:
            assert "models" not in document
        assert document["access"]["api-keys"] == ["client-key"]
        assert document["requests"]["proxy-url"] == ""
        assert document["observability"] == {
            "logs": {
                "debug": False,
                "logging-to-file": False,
                "request-log": False,
                "logs-max-total-size-mb": 0,
            },
            "usage": {"usage-statistics-enabled": False},
        }
        assert document["routing"] == {"session-affinity": True, "session-affinity-ttl": "1h"}
        assert document["upstream"]["claude"]["header-defaults"]["stabilize-device-profile"] is True
        assert document["upstream"]["claude"]["header-defaults"]["timezone"] == "America/New_York"
        assert document["upstream"]["codex"]["upstream-request-compression"] is True
        assert document["upstream"]["codex"]["disable-codex-cloaking"] is False


def test_default_browser_paths_and_stream_url() -> None:
    paths = InstallPaths.from_env({"AI_PROXY_IP": "203.0.113.7"})
    assert paths.browser_url_file == paths.data / "browser-url"
    assert paths.browser_action_file == paths.data / "browser-action"
    assert paths.browser_dir not in paths.browser_url_file.parents
    assert paths.reality_dir == paths.etc / "reality"
    assert paths.reality_server_file == paths.etc / "reality" / "server.json"
    settings = Settings.from_env({"AI_PROXY_IP": "203.0.113.7"})
    assert str(settings.browser_url_file) == "/var/lib/ai-proxy/browser-url"
    assert settings.browser_action_file == settings.browser_url_file.with_name("browser-action")
    assert settings.stream_url == "https://203.0.113.7:8443/websockify"
    assert settings.panel_origin == "https://203.0.113.7:8443"
    assert settings.reality_port == 443
    assert settings.reality_unit == "ai-proxy-reality"
    assert paths.panel_origin() == "https://203.0.113.7:8443"


def test_reality_dir_comes_from_the_environment(tmp_path: Path) -> None:
    env = {"AI_PROXY_IP": "203.0.113.7", "AI_PROXY_REALITY_DIR": str(tmp_path / "rr")}
    settings = Settings.from_env(env)
    assert settings.reality_dir == tmp_path / "rr"
    assert settings.reality_config_file == tmp_path / "rr" / "config.json"
    assert InstallPaths.from_env(env).reality_dir == tmp_path / "rr"
