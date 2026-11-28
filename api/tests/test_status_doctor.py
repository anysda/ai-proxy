"""``status`` and ``doctor`` output, including the no-secrets rule."""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from ai_proxy_api import auth, provision, status, store
from ai_proxy_api.db import Database
from ai_proxy_api.settings import InstallPaths

TOKEN_KEY = "sk-status-secret-token"


def make_install(tmp_path: Path) -> tuple[InstallPaths, str]:
    data = tmp_path / "data"
    paths = InstallPaths(
        ip="203.0.113.7",
        etc=tmp_path / "etc",
        data=data,
        opt=tmp_path / "opt",
        db=data / "panel.db",
    )
    result = provision.init(paths)
    assert result.password is not None
    database = Database(paths.db)
    with database.session() as connection:
        store.insert_token(
            connection,
            provider="anthropic",
            account_id=None,
            label="Laptop",
            prefix=auth.token_prefix(TOKEN_KEY),
            token_hash=auth.hash_token(TOKEN_KEY),
            now=auth.utc_now(),
        )
        store.upsert_account(
            connection,
            "anthropic",
            status="Connected",
            email="owner@example.com",
            plan=None,
            status_message=None,
            relay_name="claude-account.json",
            now=auth.utc_now(),
        )
    return paths, result.password


def install_fake_certificate(paths: InstallPaths) -> None:
    certificates = paths.caddy_data_dir / "certificates" / "acme" / "203.0.113.7"
    certificates.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "6",
            "-subj",
            "/CN=203.0.113.7",
            "-keyout",
            str(certificates / "test.key"),
            "-out",
            str(certificates / "203.0.113.7.crt"),
        ],
        check=True,
        capture_output=True,
    )


def secret_values(paths: InstallPaths) -> list[str]:
    values = [paths.relay_secret_file(provider).read_text().strip() for provider in ("anthropic", "openai")]
    return values


def test_status_reports_the_installation_without_secrets(tmp_path: Path) -> None:
    paths, password = make_install(tmp_path)
    lines = status.status_lines(paths, unit_active=lambda unit: unit == "ai-proxy-api")
    output = "\n".join(lines)
    assert "Address: https://203.0.113.7:8443" in output
    assert "Version: ai-proxy" in output
    assert "Tokens: anthropic 1/10, openai 0/10" in output
    assert "Accounts: anthropic=Connected, openai=none" in output
    assert "Services:" in output
    assert password not in output
    assert TOKEN_KEY not in output
    for secret in secret_values(paths):
        assert secret not in output
    with Database(paths.db).session() as connection:
        password_hash = auth.get_password_hash(connection)
    assert password_hash is not None and password_hash not in output


def test_doctor_reports_all_checks_ok(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths, _ = make_install(tmp_path)
    install_fake_certificate(paths)
    disk = shutil.disk_usage(tmp_path)
    monkeypatch.setattr(
        status.shutil,
        "disk_usage",
        lambda _: disk._replace(free=status.MINIMUM_FREE_DISK_BYTES),
    )
    checks = status.doctor_lines(
        paths,
        unit_active=lambda unit: True,
        port_open=lambda host, port: True,
        global_ipv6=lambda: [],
    )
    assert checks
    failed = [check for check in checks if not check.ok]
    assert failed == []
    assert any("database schema up to date" in check.text for check in checks)
    assert any("certificate valid" in check.text for check in checks)
    assert any("no global IPv6 addresses" in check.text for check in checks)


def test_doctor_fails_on_a_global_ipv6_address(tmp_path: Path) -> None:
    paths, _ = make_install(tmp_path)
    checks = status.doctor_lines(
        paths,
        unit_active=lambda unit: True,
        port_open=lambda host, port: True,
        global_ipv6=lambda: ["2a01:db8::2 (net0)"],
    )
    failed = [check for check in checks if not check.ok]
    assert any("global IPv6 addresses are present" in check.text for check in failed)
    assert any("2a01:db8::2 (net0)" in check.text for check in failed)


def test_ipv6_address_file_ignores_loopback_and_link_local(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    address_file = tmp_path / "if_inet6"
    address_file.write_text(
        "00000000000000000000000000000001 01 80 10 80 lo\n"
        "fe800000000000000000000000000001 02 40 20 80 ens18\n"
        "fd000000000000000000000000000001 02 40 00 80 ens18\n"
        "2a010000000000000000000000000002 02 40 00 80 ens18\n"
    )
    monkeypatch.setattr(status, "IPV6_ADDRESS_FILE", address_file)
    paths, _ = make_install(tmp_path)
    checks = status.doctor_lines(paths, unit_active=lambda unit: True, port_open=lambda host, port: True)
    text = "\n".join(check.text for check in checks)
    assert "2a01::2 (ens18)" in text
    assert "fd00::1 (ens18)" in text
    assert "fe80" not in text
    assert "(lo)" not in text


def test_doctor_reports_failures_without_secrets(tmp_path: Path) -> None:
    paths, password = make_install(tmp_path)
    checks = status.doctor_lines(paths, unit_active=lambda unit: False, port_open=lambda host, port: False)
    text = "\n".join(check.text for check in checks)
    assert any(not check.ok for check in checks)
    assert "services not active" in text
    assert "ports not listening" in text
    assert "no certificate" in text
    assert password not in text
    assert TOKEN_KEY not in text
    for secret in secret_values(paths):
        assert secret not in text


def test_doctor_missing_database_fails(tmp_path: Path) -> None:
    paths = InstallPaths(
        ip="203.0.113.7",
        etc=tmp_path / "etc",
        data=tmp_path / "data",
        opt=tmp_path / "opt",
        db=tmp_path / "data" / "panel.db",
    )
    checks = status.doctor_lines(paths, unit_active=lambda unit: True, port_open=lambda host, port: True)
    assert any(not check.ok and "database missing" in check.text for check in checks)
    assert any(not check.ok and "password" in check.text for check in checks)


def test_doctor_accepts_oidc_without_a_panel_password(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths, _ = make_install(tmp_path)
    install_fake_certificate(paths)
    oidc_config = tmp_path / "oidc.yaml"
    oidc_config.write_text("issuer: https://id.example/application/o/ai-proxy/\n", encoding="utf-8")
    paths = replace(paths, oidc_config=oidc_config)
    disk = shutil.disk_usage(tmp_path)
    monkeypatch.setattr(
        status.shutil,
        "disk_usage",
        lambda _: disk._replace(free=status.MINIMUM_FREE_DISK_BYTES),
    )
    checks = status.doctor_lines(
        paths,
        unit_active=lambda unit: True,
        port_open=lambda host, port: True,
        global_ipv6=lambda: [],
    )
    text = "\n".join(check.text for check in checks)
    assert "password sign-in is disabled (OIDC)" in text
    assert [check for check in checks if not check.ok] == []


def reality_tree(paths: InstallPaths) -> InstallPaths:
    reality = paths.etc / "reality"
    reality.mkdir()
    document = {
        "private_key": "private",
        "public_key": "public",
        "short_id": "0123456789abcdef",
        "server_name": "www.nvidia.com",
        "dest": "www.nvidia.com:443",
        "port": 443,
    }
    (reality / "server.json").write_text(json.dumps(document), encoding="utf-8")
    (reality / "config.json").write_text("{}\n", encoding="utf-8")
    binaries = paths.opt / "bin"
    binaries.mkdir(parents=True, exist_ok=True)
    xray = binaries / "xray"
    xray.write_text("#!/bin/sh\n", encoding="utf-8")
    xray.chmod(0o755)
    return replace(paths, reality_dir=reality)


def test_status_and_doctor_report_reality(tmp_path: Path) -> None:
    paths, _ = make_install(tmp_path)
    paths = reality_tree(paths)

    lines = status.status_lines(paths, unit_active=lambda unit: True)
    text = "\n".join(lines)
    assert "VPN: 0/10 keys (VLESS Reality)" in text
    assert "ai-proxy-reality=active" in text

    checks = status.doctor_lines(paths, unit_active=lambda unit: True, port_open=lambda host, port: True)
    reality_checks = [check for check in checks if "Reality" in check.text]
    assert reality_checks and all(check.ok for check in reality_checks)
    assert any("TCP 443" in check.text for check in reality_checks)


def test_doctor_reports_missing_reality_files(tmp_path: Path) -> None:
    paths, _ = make_install(tmp_path)
    paths = replace(paths, reality_dir=paths.etc / "reality")

    checks = status.doctor_lines(paths, unit_active=lambda unit: True, port_open=lambda host, port: True)
    reality_checks = [check for check in checks if "Reality files missing" in check.text]
    assert reality_checks and not reality_checks[0].ok
