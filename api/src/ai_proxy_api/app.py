"""FastAPI application factory.

The HTTP layer is intentionally thin: routing, the session cookie, the
Host/Origin guard and error mapping for the panel contract live here; business
rules live in :mod:`ai_proxy_api.service`.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import RequestResponseEndpoint

from . import oidc
from .browser import BrowserError, BrowserManager, SystemctlRunner, TcpProbe
from .cdp import CdpClient
from .db import Database, SchemaError
from .entitlement import SubscriptionMonitor
from .relay import RelayClient, RelayError
from .routes import public_router, router
from .service import ProviderService, ServiceError
from .settings import Settings
from .vpn import VpnService

LOGGER = logging.getLogger("ai_proxy_api")
MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'; "
        "object-src 'none'; script-src 'self' 'unsafe-inline'; font-src 'self' data:"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


class RelayClients:
    """Reuse loopback clients and close their connection pools at shutdown."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._clients: dict[str, RelayClient] = {}
        self._lock = threading.Lock()

    def __call__(self, provider: str) -> RelayClient:
        with self._lock:
            if provider not in self._clients:
                try:
                    secret = self._settings.relay_secret_file(provider).read_text(encoding="utf-8").strip()
                except OSError as exc:
                    raise RelayError("relay management secret is unavailable") from exc
                self._clients[provider] = RelayClient(self._settings.relay_url(provider), secret)
            return self._clients[provider]

    def close(self) -> None:
        with self._lock:
            for client in self._clients.values():
                client.close()


def create_app(
    settings: Settings,
    *,
    relay_factory: Callable[[str], RelayClient] | None = None,
    browser: BrowserManager | None = None,
    oidc_service: oidc.OidcService | None = None,
    vpn_service: VpnService | None = None,
    start_watcher: bool = True,
) -> FastAPI:
    """Build the panel API application."""
    database = Database(settings.db_path)
    signer = (
        oidc_service if oidc_service is not None else oidc.OidcService(oidc.load_config(settings.oidc_config), database)
    )
    browser_manager = browser or BrowserManager(settings, SystemctlRunner(), TcpProbe(), CdpClient(settings.cdp_url))
    owned_relays: RelayClients | None
    relays: Callable[[str], RelayClient]
    if relay_factory is None:
        owned_relays = RelayClients(settings)
        relays = owned_relays
    else:
        owned_relays = None
        relays = relay_factory
    service = ProviderService(settings, database, relays, browser_manager)
    vpn = VpnService(settings, database) if vpn_service is None else vpn_service

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        # Migrations are applied by the installer; the API only verifies them.
        try:
            database.check()
        except SchemaError as exc:
            LOGGER.error("refusing to start: %s", exc)
            raise
        watcher = asyncio.create_task(browser_manager.idle_watcher()) if start_watcher else None
        stop = asyncio.Event()
        monitor = SubscriptionMonitor(database, relays, settings.openai_catalog)
        workers = (
            [asyncio.create_task(monitor.watch(provider, stop)) for provider in ("anthropic", "openai")]
            if start_watcher
            else []
        )
        try:
            yield
        finally:
            stop.set()
            await asyncio.gather(*workers)
            if watcher is not None:
                watcher.cancel()
                with suppress(asyncio.CancelledError):
                    await watcher
            if owned_relays is not None:
                owned_relays.close()
            signer.close()

    app = FastAPI(title="ai-proxy panel API", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    app.state.database = database
    app.state.service = service
    app.state.browser = browser_manager
    app.state.oidc = signer
    app.state.vpn = vpn

    @app.middleware("http")
    async def host_and_origin_guard(request: Request, call_next: RequestResponseEndpoint) -> Response:
        guarded = _guard_request(request, settings)
        response = guarded if guarded is not None else await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers[name] = value
        return response

    _install_error_handlers(app)
    app.include_router(public_router)
    app.include_router(router)
    return app


def _guard_request(request: Request, settings: Settings) -> JSONResponse | None:
    path = request.url.path
    if not path.startswith("/api/"):
        return None
    host = request.headers.get("host", "")
    if host not in settings.allowed_hosts:
        return _forbidden()
    needs_origin = request.method in MUTATING_METHODS
    if needs_origin and request.headers.get("origin") != settings.panel_origin:
        return _forbidden()
    return None


def _forbidden() -> JSONResponse:
    return JSONResponse({"error": "forbidden", "message": "Forbidden"}, status_code=403)


def _install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ServiceError)
    async def service_error_handler(_: Request, exc: ServiceError) -> JSONResponse:
        return JSONResponse({"error": exc.error, "message": exc.message}, status_code=exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(_: Request, __: RequestValidationError) -> JSONResponse:
        return JSONResponse({"error": "invalid_body", "message": "Invalid request body"}, status_code=400)

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        if exc.status_code == 404:
            return JSONResponse({"error": "not_found", "message": "Not found"}, status_code=404)
        return JSONResponse(
            {"error": "invalid_request", "message": "Request failed"},
            status_code=exc.status_code,
        )

    @app.exception_handler(BrowserError)
    async def browser_error_handler(_: Request, __: BrowserError) -> JSONResponse:
        return JSONResponse(
            {"error": "browser_failed", "message": "The browser could not be started."},
            status_code=503,
        )

    @app.exception_handler(Exception)
    async def unexpected_error_handler(_: Request, exc: Exception) -> JSONResponse:
        LOGGER.exception("unhandled error: %s", type(exc).__name__)
        return JSONResponse({"error": "internal_error", "message": "Internal error"}, status_code=500)
