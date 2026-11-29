"""Opt-in Internet check: import the API-issued link with the core used by Clash Meta for Android."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import socket
import subprocess
import time
from contextlib import ExitStack
from pathlib import Path

import pytest

from .test_vpn import make_env

XRAY = os.environ.get("XRAY_BIN", "")
MIHOMO = os.environ.get("MIHOMO_BIN", "")
ARCHIVE = "https://github.com/MetaCubeX/mihomo/releases/download/v1.19.34/mihomo-linux-amd64-compatible-v1.19.34.gz"
DIGEST = "2763f5b414527f7baf6dc57e3f82f3ab561eedf34bfd7c2f2cde1f7e592efe06"


def _port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _start(stack: ExitStack, args: list[str], port: int) -> None:
    log = stack.enter_context((Path(args[-1]).parent / (Path(args[0]).name + ".log")).open("w"))
    process = stack.enter_context(subprocess.Popen(args, stdout=log, stderr=log))
    stack.callback(process.kill)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and process.poll() is None:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return
        except OSError:
            time.sleep(0.05)
    pytest.fail("VPN test process failed to listen")


def _curl(url: str, proxy: str = "") -> bytes:
    return subprocess.check_output(
        ["curl", "-q", "-fsSL", "--max-time", "90", "--noproxy", "", "--proxy", proxy, url],
    )


@pytest.mark.skipif(not (XRAY and MIHOMO), reason="requires XRAY_BIN, MIHOMO_BIN and public Internet")
def test_imported_link_routes_real_traffic(tmp_path: Path) -> None:
    generated = subprocess.check_output(
        [
            "bash",
            "-ec",
            'source "$1"; aip_reality_render_server_json',
            "bash",
            str(Path(__file__).resolve().parents[2] / "lib" / "reality.sh"),
        ],
        env={**os.environ, "AIP_XRAY_BIN": XRAY, "AIP_PORT_REALITY": "443"},
    )
    port = _port()
    env = make_env(tmp_path, server={**json.loads(generated), "port": port})
    issued = env.service.create("Android")
    # Mihomo's native subscription importer receives the exact link, not a hand-translated outbound.
    (tmp_path / "subscription").write_text(str(issued["config"]))
    server = json.loads(env.settings.reality_config_file.read_bytes())
    server["inbounds"][0]["listen"] = "127.0.0.1"
    server["log"]["loglevel"] = "info"
    env.settings.reality_config_file.write_text(json.dumps(server))
    with ExitStack() as stack:
        _start(stack, [XRAY, "run", "-c", str(env.settings.reality_config_file)], port)
        mixed_port = _port()
        profile = tmp_path / "config.yaml"
        profile.write_text(
            json.dumps(
                {
                    "mixed-port": mixed_port,
                    "bind-address": "127.0.0.1",
                    "mode": "rule",
                    "proxy-providers": {"qr": {"type": "file", "path": "./subscription"}},
                    "proxy-groups": [{"name": "VPN", "type": "select", "use": ["qr"]}],
                    "rules": ["MATCH,VPN"],
                }
            )
        )
        _start(stack, [MIHOMO, "-d", str(tmp_path), "-f", str(profile)], mixed_port)
        proxy = f"socks5h://127.0.0.1:{mixed_port}"
        endpoint = "https://api.ipify.org"
        assert ipaddress.IPv4Address(_curl(endpoint).decode()) == ipaddress.IPv4Address(_curl(endpoint, proxy).decode())
        assert b"Example Domain" in _curl("https://example.com", proxy)
        assert hashlib.sha256(_curl(ARCHIVE, proxy)).hexdigest() == DIGEST
        # The Freedom outbound must actually use Xray's IPv4 DNS, not the OS resolver.
        xray_log = (env.settings.reality_config_file.parent / (Path(XRAY).name + ".log")).read_text()
        assert any("app/dns:" in line and "api.ipify.org. TypeA" in line for line in xray_log.splitlines())
        for hostname in ("api.ipify.org", "example.com", "release-assets.githubusercontent.com"):
            assert f"proxy/vless/inbound: received request for tcp:{hostname}:443" in xray_log
