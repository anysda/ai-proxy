"""VPN keys: UUID allocation, the Xray config, vless links and the API contract."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ai_proxy_api import vpn
from ai_proxy_api.app import create_app
from ai_proxy_api.db import Database
from ai_proxy_api.service import ServiceError
from ai_proxy_api.settings import Settings
from ai_proxy_api.vpn import VpnService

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

SERVER_PRIVATE_KEY = "uJWKSwykSE5bjPpg05G4CQl_sTQVyBx3NPk5wYiqpnY"
SERVER_PUBLIC_KEY = "tJY12Yg3GY1bg5QKmGwVYIJ2ra-NYwYtqToWiVpmURA"
SHORT_ID = "0123456789abcdef"
SERVER: dict[str, object] = {
    "private_key": SERVER_PRIVATE_KEY,
    "public_key": SERVER_PUBLIC_KEY,
    "short_id": SHORT_ID,
    "server_name": "www.nvidia.com",
    "dest": "www.nvidia.com:443",
    "port": 443,
}


@dataclass
class Env:
    settings: Settings
    database: Database
    systemctl: FakeSystemctl
    service: VpnService


def make_env(tmp_path: Path, *, server: dict[str, object] | None = SERVER) -> Env:
    reality = tmp_path / "reality"
    reality.mkdir(parents=True, exist_ok=True)
    if server is not None:
        (reality / "server.json").write_text(json.dumps(server), encoding="utf-8")
    settings = replace(
        make_settings(tmp_path),
        reality_dir=reality,
        reality_unit="ai-proxy-reality",
        oidc_config=tmp_path / "oidc.yaml",
    )
    database = Database(settings.db_path)
    database.migrate()
    systemctl = FakeSystemctl()
    return Env(settings, database, systemctl, VpnService(settings, database, systemctl=systemctl))


def xray_config(env: Env) -> dict[str, object]:
    document = json.loads((env.settings.reality_config_file).read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


def client_ids(env: Env) -> list[str]:
    inbound = xray_config(env)["inbounds"][0]
    assert isinstance(inbound, dict)
    clients = inbound["settings"]["clients"]
    assert isinstance(clients, list)
    return [str(client["id"]) for client in clients]


def test_create_returns_a_vless_link_and_writes_the_client(tmp_path: Path) -> None:
    env = make_env(tmp_path)

    result = env.service.create("Laptop")

    key = result["key"]
    link = result["config"]
    assert isinstance(key, dict) and isinstance(link, str)
    assert set(key) == {"id", "label", "created_at", "rotated_at"}
    assert (key["label"], key["rotated_at"]) == ("Laptop", None)
    written_ids = client_ids(env)
    assert len(written_ids) == 1
    assert link.startswith(f"vless://{written_ids[0]}@{env.settings.ip}:443?")
    for part in (
        "encryption=none",
        "security=reality",
        "sni=www.nvidia.com",
        "fp=chrome",
        f"pbk={SERVER_PUBLIC_KEY}",
        f"sid={SHORT_ID}",
        "type=tcp",
    ):
        assert part in link, part
    assert link.endswith("#ai-proxy")
    assert SERVER_PRIVATE_KEY not in link

    inbound = xray_config(env)["inbounds"][0]
    assert isinstance(inbound, dict)
    assert (inbound["port"], inbound["protocol"]) == (443, "vless")
    assert inbound["settings"]["decryption"] == "none"
    reality = inbound["streamSettings"]["realitySettings"]
    assert reality == {
        "show": False,
        "dest": "www.nvidia.com:443",
        "xver": 0,
        "serverNames": ["www.nvidia.com"],
        "privateKey": SERVER_PRIVATE_KEY,
        "shortIds": [SHORT_ID],
    }
    assert ("restart", "ai-proxy-reality") in env.systemctl.actions


def test_list_exposes_no_secret_material(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    created = env.service.create("Laptop")
    key = created["key"]
    assert isinstance(key, dict)
    config = xray_config(env)
    inbound = config["inbounds"][0]
    assert isinstance(inbound, dict)
    written_id = inbound["settings"]["clients"][0]["id"]
    assert isinstance(written_id, str)

    view = env.service.view()

    assert view["endpoint"] == f"{env.settings.ip}:443"
    keys = view["keys"]
    assert isinstance(keys, list) and len(keys) == 1
    assert set(keys[0]) == {"id", "label", "created_at", "rotated_at"}
    text = json.dumps(view)
    for secret in (written_id, SERVER_PRIVATE_KEY, SERVER_PUBLIC_KEY, SHORT_ID):
        assert secret not in text


def test_ten_keys_reach_the_limit(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    ids = []
    for number in range(10):
        created = env.service.create(f"Key {number}")
        key = created["key"]
        assert isinstance(key, dict)
        ids.append(key["id"])
    assert len(set(ids)) == 10
    assert len(set(client_ids(env))) == 10

    with pytest.raises(ServiceError) as error:
        env.service.create("Key 11")
    assert (error.value.status_code, error.value.error) == (409, "limit_reached")
    assert len(env.service.view()["keys"]) == 10


def test_invalid_labels_are_rejected(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    for label in ("", " leading", "bad/name", "x" * 41):
        with pytest.raises(ServiceError) as error:
            env.service.create(label)
        assert (error.value.status_code, error.value.error) == (400, "invalid_name")
    assert env.service.view()["keys"] == []


def test_delete_removes_the_row_and_the_client(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    first = env.service.create("Laptop")["key"]
    second = env.service.create("Phone")["key"]
    assert isinstance(first, dict) and isinstance(second, dict)
    first_id, second_id = client_ids(env)

    env.service.delete(int(first["id"]))

    keys = env.service.view()["keys"]
    assert isinstance(keys, list)
    assert [item["label"] for item in keys] == ["Phone"]
    assert client_ids(env) == [second_id]
    assert first_id != second_id
    with pytest.raises(ServiceError) as error:
        env.service.reveal(int(first["id"]))
    assert error.value.status_code == 404


def test_reveal_returns_the_same_link(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    created = env.service.create("Laptop")
    key = created["key"]
    assert isinstance(key, dict)

    result = env.service.reveal(int(key["id"]))

    assert result["key"] == created["key"]
    assert result["config"] == created["config"]


def test_missing_server_parameters_answer_503(tmp_path: Path) -> None:
    env = make_env(tmp_path, server=None)

    assert env.service.view()["keys"] == []
    with pytest.raises(ServiceError) as error:
        env.service.create("Laptop")
    assert (error.value.status_code, error.value.error) == (503, "vpn_unavailable")
    assert env.service.view()["keys"] == []
    assert not env.settings.reality_config_file.exists()


@pytest.mark.parametrize(
    "document",
    [
        {"port": 443},
        {**SERVER, "short_id": "not-hex"},
        {**SERVER, "port": 0},
        {**SERVER, "server_name": ""},
    ],
)
def test_invalid_server_parameters_answer_503(tmp_path: Path, document: dict[str, object]) -> None:
    env = make_env(tmp_path, server=document)

    with pytest.raises(ServiceError) as error:
        env.service.create("Laptop")

    assert (error.value.status_code, error.value.error) == (503, "vpn_unavailable")
    assert env.service.view()["keys"] == []


def test_failed_restart_rolls_the_row_back(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    env.systemctl.fail = True

    with pytest.raises(ServiceError) as error:
        env.service.create("Laptop")

    assert (error.value.status_code, error.value.error) == (503, "vpn_unavailable")
    assert env.service.view()["keys"] == []
    assert not env.settings.reality_config_file.exists()


def test_key_change_keeps_the_installed_config_mode(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    config = env.settings.reality_config_file
    config.write_text("{}\n", encoding="utf-8")
    config.chmod(0o640)

    env.service.create("Laptop")

    # The API unit has no CAP_CHOWN: it must rewrite in place, keeping the
    # root:aip-reality ownership that lets the unprivileged Xray process read it.
    assert config.stat().st_mode & 0o777 == 0o640


def test_key_changes_are_logged_without_secrets(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    env = make_env(tmp_path)
    with caplog.at_level("INFO", logger="ai_proxy_api.vpn"):
        created = env.service.create("Laptop")
        key = created["key"]
        assert isinstance(key, dict)
        created_id = client_ids(env)[0]
        env.service.delete(int(key["id"]))

    assert "1" in caplog.text
    for secret in (created_id, SERVER_PRIVATE_KEY, SERVER_PUBLIC_KEY):
        assert secret not in caplog.text


def test_render_xray_config_is_deterministic() -> None:
    server = vpn.parse_server_document(SERVER)

    first = vpn.render_xray_config(server, ["one", "two"])
    second = vpn.render_xray_config(server, ["one", "two"])

    assert first == second
    document = json.loads(first)
    assert document["inbounds"][0]["settings"]["clients"] == [{"id": "one"}, {"id": "two"}]
    assert document["dns"]["queryStrategy"] == "UseIPv4"
    assert document["outbounds"][0]["settings"]["targetStrategy"] == "ForceIPv4"


def test_render_vless_link_carries_the_server_parameters() -> None:
    server = vpn.parse_server_document(SERVER)

    link = vpn.render_vless_link(server, "203.0.113.7", "0b2f4d0e-0000-4000-8000-000000000001")

    assert link == (
        "vless://0b2f4d0e-0000-4000-8000-000000000001@203.0.113.7:443?"
        "encryption=none&security=reality&sni=www.nvidia.com"
        f"&fp=chrome&pbk={SERVER_PUBLIC_KEY}&sid={SHORT_ID}&support-x25519mlkem768=1&type=tcp#ai-proxy"
    )


def test_parse_rejects_a_document_without_the_private_key() -> None:
    with pytest.raises(vpn.VpnError):
        vpn.parse_server_document({"public_key": SERVER_PUBLIC_KEY})


@pytest.fixture
def vpn_client(tmp_path: Path) -> Iterator[TestClient]:
    env = make_env(tmp_path)
    app = create_app(
        env.settings,
        relay_factory=lambda provider: FakeRelay(),  # type: ignore[return-value]
        browser=FakeBrowser(),  # type: ignore[arg-type]
        vpn_service=env.service,
        start_watcher=False,
    )
    with TestClient(app, base_url=API_BASE_URL) as client:
        client.headers["Origin"] = ORIGIN
        set_panel_password(env.database)
        assert client.post("/api/login", json={"password": TEST_PASSWORD}).status_code == 200
        yield client


def test_vpn_requires_a_session(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    app = create_app(
        env.settings,
        relay_factory=lambda provider: FakeRelay(),  # type: ignore[return-value]
        browser=FakeBrowser(),  # type: ignore[arg-type]
        vpn_service=env.service,
        start_watcher=False,
    )
    with TestClient(app, base_url=API_BASE_URL) as client:
        client.headers["Origin"] = ORIGIN
        assert client.get("/api/vpn").status_code == 401
        assert client.post("/api/vpn/keys", json={"label": "Laptop"}).status_code == 401


def test_vpn_endpoints_follow_the_panel_contract(vpn_client: TestClient) -> None:
    label = "Сімейний  Ключ.Ёж-1"
    created = vpn_client.post("/api/vpn/keys", json={"label": label})
    assert created.status_code == 200
    body = created.json()
    assert set(body) == {"key", "config"}
    key = body["key"]
    assert set(key) == {"id", "label", "created_at", "rotated_at"}
    assert key["label"] == label
    assert body["config"].startswith("vless://")
    assert body["config"].endswith("#ai-proxy")

    listing = vpn_client.get("/api/vpn")
    assert listing.status_code == 200
    assert listing.json() == {"endpoint": "127.0.0.1:443", "keys": [key]}

    detail = vpn_client.get(f"/api/vpn/keys/{key['id']}")
    assert detail.status_code == 200
    assert detail.json() == body

    removed_rotation = vpn_client.post(f"/api/vpn/keys/{key['id']}/rotate")
    assert removed_rotation.status_code == 404

    deleted = vpn_client.delete(f"/api/vpn/keys/{key['id']}")
    assert deleted.status_code == 200
    assert deleted.json() == {"ok": True}
    assert vpn_client.get("/api/vpn").json()["keys"] == []
    assert vpn_client.get(f"/api/vpn/keys/{key['id']}").status_code == 404


def test_vpn_endpoints_report_contract_errors(vpn_client: TestClient) -> None:
    invalid = vpn_client.post("/api/vpn/keys", json={"label": ""})
    assert invalid.status_code == 400
    assert invalid.json()["error"] == "invalid_name"

    for number in range(10):
        assert vpn_client.post("/api/vpn/keys", json={"label": f"Key {number}"}).status_code == 200
    limit = vpn_client.post("/api/vpn/keys", json={"label": "Key 11"})
    assert limit.status_code == 409
    assert limit.json()["error"] == "limit_reached"

    assert vpn_client.delete("/api/vpn/keys/999").status_code == 404


def test_vpn_endpoint_answers_503_without_server_parameters(tmp_path: Path) -> None:
    env = make_env(tmp_path, server=None)
    app = create_app(
        env.settings,
        relay_factory=lambda provider: FakeRelay(),  # type: ignore[return-value]
        browser=FakeBrowser(),  # type: ignore[arg-type]
        vpn_service=env.service,
        start_watcher=False,
    )
    with TestClient(app, base_url=API_BASE_URL) as client:
        client.headers["Origin"] = ORIGIN
        set_panel_password(env.database)
        assert client.post("/api/login", json={"password": TEST_PASSWORD}).status_code == 200
        response = client.post("/api/vpn/keys", json={"label": "Laptop"})
        assert response.status_code == 503
        assert response.json()["error"] == "vpn_unavailable"
