"""Subscription lifecycle with a simulated clock and a loopback mock relay only."""

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from ai_proxy_api import auth, entitlement, store
from ai_proxy_api.db import Database
from ai_proxy_api.entitlement import SubscriptionMonitor
from ai_proxy_api.provider_usage import Usage, Window, parse_usage
from ai_proxy_api.relay import RelayError

from .test_relay import make_client


def test_passive_quota_windows() -> None:
    observed = "2026-08-20T10:00:00Z"
    usage = parse_usage(
        "claude",
        {
            "observed_at": observed,
            "signals": {
                "Anthropic-Ratelimit-Unified-5h-Utilization": "0",
                "anthropic-ratelimit-unified-7d-utilization": "0.53",
                "anthropic-ratelimit-unified-7d-reset": "1787695200",
            },
        },
    )
    assert usage == Usage(Window(100, None), Window(47, "2026-08-25T22:00:00Z"), observed)
    assert parse_usage(
        "codex",
        {
            "observed_at": observed,
            "signals": {
                "X-Codex-Primary-Window-Minutes": "10080",
                "X-Codex-Primary-Used-Percent": "100",
                "X-Codex-Primary-Reset-After-Seconds": "120",
                "X-Codex-Secondary-Window-Minutes": "300",
                "X-Codex-Secondary-Used-Percent": "nan",
                "X-Codex-Secondary-Reset-At": "tomorrow",
            },
        },
    ) == Usage(Window(), Window(0, "2026-08-20T10:02:00Z"), observed)
    assert parse_usage("codex", {"signals": {"X-Codex-Primary-Used-Percent": "50"}}) == Usage()


def test_anthropic_profile_refresh_and_transient_failures(database: Database, tmp_path: Path) -> None:
    with database.session() as connection:
        store.upsert_account(
            connection,
            "anthropic",
            status="Connected",
            email=None,
            plan="claude_pro",
            status_message=None,
            relay_name="owner.json",
            now=auth.utc_now(),
        )
    calls = []

    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/credentials"):
            return httpx.Response(
                200, json={"files": [{"provider": "claude", "name": "owner.json", "auth_index": "i"}]}
            )
        if path.endswith("/requests/api-call"):
            call = json.loads(request.content)
            assert call["method"] == "GET" and call["url"] == "https://api.anthropic.com/api/oauth/profile"
            calls.append("profile")
            if len(calls) == 1:
                return httpx.Response(200, json={"status_code": 429, "body": "private"})
            return httpx.Response(
                200,
                json={"status_code": 200, "body": json.dumps({"organization": {"organization_type": "claude_max"}})},
            )
        calls.append(path)
        return httpx.Response(200, json={"ok": True})

    with make_client(handle) as relay:
        monitor = SubscriptionMonitor(database, lambda _: relay, tmp_path / "unused")
        with pytest.raises(RelayError, match="metadata unavailable"):
            monitor.reconcile("anthropic")
        with database.session() as connection:
            assert store.get_account(connection, "anthropic").plan == "claude_pro"
        monitor.reconcile("anthropic")
        monitor.reconcile("anthropic")
        assert calls == [
            "profile",
            "profile",
            "/v8/management/credentials/refresh",
            "/v8/management/models/refresh",
            "profile",
        ]
        with database.session() as connection:
            assert store.get_account(connection, "anthropic").plan == "claude_max"


def test_monitor_reconciles_upgrade_without_panel_activity(database: Database, tmp_path: Path, monkeypatch) -> None:
    catalog = tmp_path / "catalog.json"
    with database.session() as connection:
        store.upsert_account(
            connection,
            "openai",
            status="Connected",
            email=None,
            plan="free",
            status_message=None,
            relay_name="owner.json",
            now=auth.utc_now(),
        )
    ticks = 0
    jwt_plan = "free"
    routed = []
    refreshes = []
    stop = asyncio.Event()

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal jwt_plan
        plan = "free" if ticks == 0 else "pro"
        path = request.url.path
        if path.endswith("/credentials"):
            return httpx.Response(
                200,
                json={
                    "files": [
                        {
                            "name": "owner.json",
                            "provider": "codex",
                            "auth_index": "idx",
                            "id_token": {"plan_type": jwt_plan, "chatgpt_account_id": "owner"},
                        }
                    ]
                },
            )
        if path.endswith("/credentials/refresh"):
            assert json.loads(request.content) == {"name": "owner.json", "auth_index": "idx"}
            jwt_plan = plan
            refreshes.append(plan)
            return httpx.Response(200, json={"ok": True})
        if path.endswith("/models/refresh"):
            routed.append([m["id"] for m in json.loads(catalog.read_text())[f"codex-{jwt_plan}"]])
            return httpx.Response(200, json={"ok": True})
        assert path.endswith("/requests/api-call")
        call = json.loads(request.content)
        assert call["method"] == "GET" and call["auth_index"] == "idx"
        assert call["header"]["Authorization"] == "Bearer $TOKEN$" and call["header"]["ChatGPT-Account-Id"] == "owner"
        if call["url"].endswith("/wham/usage"):
            data = {"plan_type": plan}
        else:
            assert "/codex/models?" in call["url"]
            models = [{"slug": "base", "visibility": "list"}, {"slug": "hidden", "visibility": "hide"}]
            if plan == "pro":
                models.append({"slug": "fresh-provider-model", "visibility": "list"})
            data = {"models": models}
        return httpx.Response(200, json={"status_code": 200, "body": json.dumps(data)})

    async def advance(wait, *, timeout):
        nonlocal ticks
        wait.close()
        assert timeout <= 300
        ticks += 1
        if ticks == 3:
            stop.set()
        raise TimeoutError

    monkeypatch.setattr(entitlement.asyncio, "wait_for", advance)
    with make_client(handle) as relay:
        monitor = SubscriptionMonitor(database, lambda _: relay, catalog)
        asyncio.run(monitor.watch("openai", stop))
        assert routed == [["base"], ["base", "fresh-provider-model"]]
        assert refreshes == ["pro"]
        with database.session() as connection:
            assert store.get_account(connection, "openai").plan == "pro"
        old = catalog.read_bytes()

        def unavailable():
            raise RelayError("unavailable")

        monkeypatch.setattr(relay, "refresh_models", unavailable)
        with pytest.raises(RelayError):
            monitor._publish(relay, b"{}")
        assert catalog.read_bytes() == old
