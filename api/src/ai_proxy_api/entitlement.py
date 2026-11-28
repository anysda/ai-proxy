"""Reconcile the single owner's subscriptions without issuing inference requests."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sqlite3
from collections.abc import Callable
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from . import store
from .db import Database
from .relay import RelayClient, RelayError, relay_provider

LOGGER = logging.getLogger(__name__)
INTERVAL_SECONDS = 120


def routing_catalog(payload: dict[str, Any]) -> bytes:
    models = payload.get("models")
    if not isinstance(models, list) or not models:
        raise RelayError("missing account catalog")
    routes: dict[str, dict[str, object]] = {}
    for model in models:
        if not isinstance(model, dict) or not isinstance(model.get("visibility"), str):
            raise RelayError("invalid account catalog entry")
        if model["visibility"] != "list":
            continue
        slug = model.get("slug")
        if not isinstance(slug, str) or not slug.strip() or slug != slug.strip() or slug in routes:
            raise RelayError("invalid account model id")
        route: dict[str, object] = {"id": slug, "object": "model", "type": "codex", "owned_by": "openai"}
        if isinstance(model.get("display_name"), str):
            route["display_name"] = model["display_name"]
        if type(model.get("context_window")) is int and model["context_window"] > 0:
            route["context_length"] = model["context_window"]
        levels = model.get("supported_reasoning_levels")
        if isinstance(levels, list):
            efforts = [v["effort"] for v in levels if isinstance(v, dict) and isinstance(v.get("effort"), str)]
            if efforts:
                route["thinking"] = {"levels": efforts}
        routes[slug] = route
    if not routes:
        raise RelayError("empty visible account catalog")
    # CLIProxyAPI selects one of these four registry sections using its own JWT.
    # This isolated relay has exactly one owner: all sections describe *that*
    # account's actual visible routes. No plan claim is synthesized or edited.
    return json.dumps({f"codex-{tier}": list(routes.values()) for tier in ("free", "plus", "team", "pro")}).encode()


class SubscriptionMonitor:
    def __init__(self, database: Database, relay_factory: Callable[[str], RelayClient], catalog: Path) -> None:
        self.database = database
        self.relays = relay_factory
        self.catalog = catalog
        self.published: bytes | None = None

    def reconcile(self, provider: str) -> None:
        with self.database.session() as connection:
            account = store.get_account(connection, provider)
        if account is None or account.relay_name is None or account.oauth_state:
            return
        relay = self.relays(provider)
        credentials = [c for c in relay.list_credentials() if c.provider == relay_provider(provider)]
        if len(credentials) != 1:
            return
        credential = credentials[0]
        if credential.name != account.relay_name or credential.requires_sign_in or not credential.auth_index:
            return
        metadata = relay.entitlement(credential)
        if provider == "anthropic":
            org = metadata.get("organization")
            plan = org.get("organization_type") if isinstance(org, dict) else None
            previous = account.plan
        else:
            plan = metadata.get("plan_type")
            previous = credential.plan
        if not isinstance(plan, str) or not plan.strip():
            raise RelayError("upstream plan unavailable")
        if plan != previous:
            relay.refresh_credential(credential)
            if provider == "anthropic":
                relay.refresh_models()
        if provider == "openai":
            content = routing_catalog(relay.entitlement(credential, models=True))
            if self.published != content:
                self._publish(relay, content)
        if account.plan != plan:
            with self.database.session() as connection:
                connection.execute(
                    "UPDATE account SET plan=? WHERE id=? AND relay_name=?", (plan, account.id, credential.name)
                )

    def _publish(self, relay: RelayClient, content: bytes) -> None:
        # Parent is the installer-created root-owned 0750 root:relay directory.
        # Keep credential, key and panel files outside the publication path.
        previous = self.catalog.read_bytes() if self.catalog.exists() else None
        self._replace(content)
        try:
            relay.refresh_models()
        except RelayError:
            if previous is not None:
                self._replace(previous)
            else:
                self.catalog.unlink(missing_ok=True)
            self.published = None
            raise
        self.published = content

    def _replace(self, content: bytes) -> None:
        with NamedTemporaryFile(dir=self.catalog.parent, delete=False) as temporary:
            path = Path(temporary.name)
            try:
                temporary.write(content)
                temporary.flush()
                os.fchmod(temporary.fileno(), 0o644)
                os.replace(path, self.catalog)
            finally:
                path.unlink(missing_ok=True)

    async def watch(self, provider: str, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                await asyncio.to_thread(self.reconcile, provider)
            except (RelayError, OSError, sqlite3.Error) as exc:
                # Upstream errors can contain credentials or account details.
                LOGGER.warning("subscription check failed: %s (%s)", provider, type(exc).__name__)
            try:
                await asyncio.wait_for(stop.wait(), timeout=INTERVAL_SECONDS)
            except TimeoutError:
                continue
