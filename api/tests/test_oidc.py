"""Authentik OIDC: configuration, login gate, callback exchange and installer contract."""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import NamedTuple
from urllib.parse import parse_qs, parse_qsl, urlsplit

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ai_proxy_api import auth, oidc, provision
from ai_proxy_api.__main__ import main
from ai_proxy_api.app import create_app
from ai_proxy_api.db import Database
from ai_proxy_api.settings import InstallPaths, Settings

from .conftest import (
    API_BASE_URL,
    ORIGIN,
    TEST_PASSWORD,
    FakeBrowser,
    FakeRelay,
    FakeSystemctl,
    make_settings,
    set_panel_password,
)

ISSUER = "https://authentik.example/application/o/ai-proxy/"
AUTHORIZATION_ENDPOINT = "https://authentik.example/application/o/authorize/"
TOKEN_ENDPOINT = "https://authentik.example/application/o/token/"
USERINFO_ENDPOINT = "https://authentik.example/application/o/userinfo/"
REDIRECT_URL = "https://203.0.113.7/api/auth/oidc/callback"
ALLOWED_SUB = "owner-sub-1"
DISCOVERY = {
    "issuer": ISSUER,
    "authorization_endpoint": AUTHORIZATION_ENDPOINT,
    "token_endpoint": TOKEN_ENDPOINT,
    "userinfo_endpoint": USERINFO_ENDPOINT,
}
OIDC_YAML = f"""issuer: {ISSUER}
client_id: ai-proxy
client_secret: client-secret-value
redirect_url: {REDIRECT_URL}
allowed_subs:
  - {ALLOWED_SUB}
"""


class FakeIdp:
    """A local stand-in for the provider endpoints behind an httpx mock transport."""

    def __init__(
        self,
        *,
        sub: str = ALLOWED_SUB,
        discovery_status: int = 200,
        token_status: int = 200,
        userinfo_status: int = 200,
    ) -> None:
        self.sub = sub
        self.discovery_status = discovery_status
        self.token_status = token_status
        self.userinfo_status = userinfo_status
        self.token_requests: list[dict[str, str]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/.well-known/openid-configuration"):
            return httpx.Response(self.discovery_status, json=DISCOVERY)
        if request.url.path == "/application/o/token/":
            self.token_requests.append(dict(parse_qsl(request.content.decode("utf-8"))))
            return httpx.Response(self.token_status, json={"access_token": "access-token"})
        if request.url.path == "/application/o/userinfo/":
            if request.headers.get("authorization") != "Bearer access-token":
                return httpx.Response(401, json={})
            return httpx.Response(self.userinfo_status, json={"sub": self.sub})
        return httpx.Response(404, json={})


class Harness(NamedTuple):
    app: FastAPI
    database: Database
    service: oidc.OidcService
    idp: FakeIdp
    settings: Settings


def write_config(tmp_path: Path, content: str = OIDC_YAML) -> Path:
    path = tmp_path / "oidc.yaml"
    path.write_text(content, encoding="utf-8")
    return path


def build(
    tmp_path: Path, *, content: str = OIDC_YAML, idp: FakeIdp | None = None, cookie_secure: bool = False
) -> Harness:
    settings = make_settings(tmp_path, cookie_secure=cookie_secure)
    settings = replace(settings, oidc_config=write_config(tmp_path, content))
    database = Database(settings.db_path)
    database.migrate()
    fake = idp or FakeIdp()
    service = oidc.OidcService(
        oidc.load_config(settings.oidc_config),
        database,
        http=httpx.Client(transport=httpx.MockTransport(fake.handler)),
    )
    app = create_app(
        settings,
        relay_factory=lambda provider: FakeRelay(),  # type: ignore[return-value]
        browser=FakeBrowser(),  # type: ignore[arg-type]
        oidc_service=service,
        start_watcher=False,
    )
    return Harness(app=app, database=database, service=service, idp=fake, settings=settings)


def client_for(harness: Harness) -> TestClient:
    client = TestClient(harness.app, base_url=API_BASE_URL)
    client.headers["Origin"] = ORIGIN
    return client


def start_state(client: TestClient) -> str:
    response = client.get("/api/auth/oidc/start", follow_redirects=False)
    assert response.status_code == 302
    return parse_qs(urlsplit(response.headers["location"]).query)["state"][0]


def callback(client: TestClient, state: str, *, code: str = "code-1") -> httpx.Response:
    return client.get(
        "/api/auth/oidc/callback",
        params={"code": code, "state": state},
        follow_redirects=False,
    )


def count_states(database: Database) -> int:
    with database.session() as connection:
        row = connection.execute("SELECT COUNT(*) AS total FROM oidc_login_state").fetchone()
    assert row is not None
    return int(row["total"])


def test_without_the_oidc_file_the_password_flow_is_unchanged(client: TestClient, database: Database) -> None:
    assert client.get("/api/auth/methods").json() == {"password": True, "oidc": False, "oidc_label": "OIDC"}
    set_panel_password(database)
    assert client.post("/api/login", json={"password": TEST_PASSWORD}).status_code == 200
    assert client.get("/api/auth/oidc/start", follow_redirects=False).status_code == 404


def test_oidc_disables_the_password_login(tmp_path: Path) -> None:
    harness = build(tmp_path)
    with client_for(harness) as client:
        set_panel_password(harness.database)
        assert client.get("/api/auth/methods").json() == {"password": False, "oidc": True, "oidc_label": "OIDC"}
        response = client.post("/api/login", json={"password": TEST_PASSWORD})
    assert response.status_code == 403
    assert response.json() == {
        "error": "password_disabled",
        "message": "Password sign-in is disabled by the OIDC configuration",
    }


def test_oidc_disables_the_password_change(tmp_path: Path) -> None:
    harness = build(tmp_path)
    with client_for(harness) as client:
        assert callback(client, start_state(client)).headers["location"] == "/panel/vpn"
        response = client.post(
            "/api/password",
            json={"current_password": TEST_PASSWORD, "new_password": "NewPassword12345"},
        )
    assert response.status_code == 403
    assert response.json()["error"] == "password_disabled"


def test_start_registers_a_hashed_single_use_state(tmp_path: Path) -> None:
    harness = build(tmp_path)
    with client_for(harness) as client:
        response = client.get("/api/auth/oidc/start", follow_redirects=False)
        assert response.status_code == 302
        location = urlsplit(response.headers["location"])
        assert f"{location.scheme}://{location.netloc}{location.path}" == AUTHORIZATION_ENDPOINT
        params = parse_qs(location.query)
        assert params["response_type"] == ["code"]
        assert params["scope"] == ["openid profile email"]
        assert params["client_id"] == ["ai-proxy"]
        assert params["redirect_uri"] == [REDIRECT_URL]
        raw_state = params["state"][0]
        with harness.database.session() as connection:
            hashes = [str(row["state_hash"]) for row in connection.execute("SELECT state_hash FROM oidc_login_state")]
    assert hashes == [auth.hash_token(raw_state)]
    assert raw_state not in hashes


def test_callback_with_an_allowed_sub_opens_a_session(tmp_path: Path) -> None:
    harness = build(tmp_path)
    with client_for(harness) as client:
        state = start_state(client)
        response = callback(client, state)
        assert response.status_code == 302
        assert response.headers["location"] == "/panel/vpn"
        cookie = response.headers["set-cookie"]
        assert f"{auth.SESSION_COOKIE}=" in cookie
        assert "HttpOnly" in cookie
        assert "SameSite=lax" in cookie
        assert "Path=/" in cookie
        assert client.get("/api/session").json() == {"authenticated": True}
        assert count_states(harness.database) == 0
    assert harness.idp.token_requests == [
        {
            "grant_type": "authorization_code",
            "code": "code-1",
            "redirect_uri": REDIRECT_URL,
            "client_id": "ai-proxy",
            "client_secret": "client-secret-value",
        }
    ]


def test_callback_cookie_is_secure_when_configured(tmp_path: Path) -> None:
    harness = build(tmp_path, cookie_secure=True)
    with client_for(harness) as client:
        response = callback(client, start_state(client))
    assert response.status_code == 302
    assert "Secure" in response.headers["set-cookie"]


def test_callback_rejects_a_sub_outside_the_allow_list(tmp_path: Path) -> None:
    harness = build(tmp_path, idp=FakeIdp(sub="stranger-sub"))
    with client_for(harness) as client:
        response = callback(client, start_state(client))
        assert response.headers["location"] == "/panel/login?error=sso_not_allowed"
        assert response.headers.get("set-cookie") is None
        assert client.get("/api/session").json() == {"authenticated": False}


def test_a_state_is_single_use(tmp_path: Path) -> None:
    harness = build(tmp_path)
    with client_for(harness) as client:
        state = start_state(client)
        assert callback(client, state).headers["location"] == "/panel/vpn"
        replay = callback(client, state)
    assert replay.headers["location"] == "/panel/login?error=sso_failed"


def test_an_expired_state_is_rejected(tmp_path: Path) -> None:
    harness = build(tmp_path)
    with client_for(harness) as client:
        url = harness.service.start(now=auth.utc_now() - oidc.LOGIN_STATE_TTL - timedelta(seconds=1))
        state = parse_qs(urlsplit(url).query)["state"][0]
        response = callback(client, state)
    assert response.headers["location"] == "/panel/login?error=sso_failed"


@pytest.mark.parametrize(
    "query",
    [{}, {"state": "unknown-state"}, {"code": "code-1", "state": "unknown-state"}],
)
def test_callback_without_a_registered_state_fails(tmp_path: Path, query: dict[str, str]) -> None:
    harness = build(tmp_path)
    with client_for(harness) as client:
        response = client.get("/api/auth/oidc/callback", params=query, follow_redirects=False)
    assert response.headers["location"] == "/panel/login?error=sso_failed"
    assert count_states(harness.database) == 0


def test_discovery_failure_redirects_to_the_login_error(tmp_path: Path) -> None:
    harness = build(tmp_path, idp=FakeIdp(discovery_status=500))
    with client_for(harness) as client:
        response = client.get("/api/auth/oidc/start", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == "/panel/login?error=sso_failed"


def test_token_exchange_failure_redirects_to_the_login_error(tmp_path: Path) -> None:
    harness = build(tmp_path, idp=FakeIdp(token_status=500))
    with client_for(harness) as client:
        response = callback(client, start_state(client))
    assert response.headers["location"] == "/panel/login?error=sso_failed"


@pytest.mark.parametrize(
    "content",
    [
        "",
        OIDC_YAML.replace(f"issuer: {ISSUER}\n", ""),
        OIDC_YAML.replace(f"redirect_url: {REDIRECT_URL}\n", ""),
        OIDC_YAML.replace("issuer: https://", "issuer: http://"),
        OIDC_YAML.replace(f"  - {ALLOWED_SUB}\n", ""),
        OIDC_YAML.replace(f"  - {ALLOWED_SUB}\n", "  -\n"),
        "issuer: [not a mapping\n",
    ],
)
def test_a_broken_config_refuses_to_start(tmp_path: Path, content: str) -> None:
    settings = replace(make_settings(tmp_path), oidc_config=write_config(tmp_path, content))
    with pytest.raises(oidc.OidcConfigError):
        create_app(settings, relay_factory=lambda provider: FakeRelay(), browser=FakeBrowser(), start_watcher=False)  # type: ignore[arg-type,return-value]


def make_paths(tmp_path: Path, *, oidc_config: Path) -> InstallPaths:
    data = tmp_path / "data"
    return InstallPaths(
        ip="203.0.113.7",
        etc=tmp_path / "etc",
        data=data,
        opt=tmp_path / "opt",
        db=data / "panel.db",
        oidc_config=oidc_config,
    )


def test_init_generates_no_panel_password_in_oidc_mode(tmp_path: Path) -> None:
    config = write_config(tmp_path)
    paths = make_paths(tmp_path, oidc_config=config)

    result = provision.init(paths)

    assert result.password is None
    with Database(paths.db).session() as connection:
        assert auth.get_password_hash(connection) is None


def test_reset_password_refuses_in_oidc_mode(tmp_path: Path) -> None:
    config = write_config(tmp_path)
    paths = make_paths(tmp_path, oidc_config=config)
    provision.init(paths)
    systemctl = FakeSystemctl()

    with pytest.raises(provision.ProvisionError, match="OIDC"):
        provision.reset_password(paths, systemctl=systemctl)

    assert systemctl.actions == []


def test_cli_init_prints_no_password_in_oidc_mode(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    etc = tmp_path / "etc"
    monkeypatch.setenv("AI_PROXY_IP", "203.0.113.7")
    monkeypatch.setenv("AI_PROXY_ETC", str(etc))
    monkeypatch.setenv("AI_PROXY_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("AI_PROXY_OPT", str(tmp_path / "opt"))
    monkeypatch.setenv("AI_PROXY_DB", str(tmp_path / "data" / "panel.db"))
    etc.mkdir(parents=True)
    (etc / "oidc.yaml").write_text(OIDC_YAML, encoding="utf-8")

    assert main(["init"]) == 0

    captured = capsys.readouterr()
    assert "PASSWORD" not in captured.out
    assert "PASSWORD" not in captured.err
    with sqlite3.connect(tmp_path / "data" / "panel.db") as connection:
        row = connection.execute("SELECT COUNT(*) FROM auth").fetchone()
    assert row is not None and row[0] == 0
