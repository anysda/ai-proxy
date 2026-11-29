"""HTTP routes for the panel contract.

Every response is JSON (the only exception is ``GET /api/browser/auth``, which
Caddy's ``forward_auth`` consumes as a status-only probe).
"""

from __future__ import annotations

import contextlib
import ipaddress
import logging
from typing import cast
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, Field

from . import auth, oidc
from .browser import MAX_URL_LENGTH
from .db import Database
from .service import (
    LABEL_MAX_LENGTH,
    ProviderService,
    ServiceError,
    authenticate,
    change_password,
)
from .settings import Settings
from .vpn import VpnService

COOKIE_PATH = "/"
UNAUTHORIZED = "Unauthorized"
LOGGER = logging.getLogger("ai_proxy_api.routes")
PANEL_HOME = "/panel/vpn"
LOGIN_PAGE = "/panel/login"
# The panel never sends a larger password; rejecting it earlier keeps Argon2
# away from arbitrary bodies.
PASSWORD_MAX_LENGTH = 512


class LoginBody(BaseModel):
    password: str = Field(default="", max_length=PASSWORD_MAX_LENGTH)


class PasswordBody(BaseModel):
    current_password: str = Field(default="", max_length=PASSWORD_MAX_LENGTH)
    new_password: str = Field(default="", max_length=PASSWORD_MAX_LENGTH)


class TokenBody(BaseModel):
    label: str = Field(default="", max_length=LABEL_MAX_LENGTH)


class OAuthBody(BaseModel):
    state: str = Field(min_length=1, max_length=2048)


class BrowserTabBody(BaseModel):
    url: str | None = Field(default=None, max_length=MAX_URL_LENGTH)


class BrowserNavigateBody(BaseModel):
    url: str = Field(default="", max_length=MAX_URL_LENGTH)


class BrowserDocumentBody(BaseModel):
    document_id: UUID


class BrowserStopBody(BaseModel):
    generation: int | None = None


class RotateBody(BaseModel):
    label: str | None = Field(default=None, max_length=LABEL_MAX_LENGTH)


class VpnKeyBody(BaseModel):
    label: str = Field(default="", max_length=LABEL_MAX_LENGTH)


def _settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def _database(request: Request) -> Database:
    return cast(Database, request.app.state.database)


def _service(request: Request) -> ProviderService:
    return cast(ProviderService, request.app.state.service)


def _vpn(request: Request) -> VpnService:
    return cast(VpnService, request.app.state.vpn)


def _oidc(request: Request) -> oidc.OidcService:
    return cast(oidc.OidcService, request.app.state.oidc)


def _session_token(request: Request) -> str | None:
    token = request.cookies.get(auth.SESSION_COOKIE)
    return token or None


def _session_valid(request: Request) -> bool:
    token = _session_token(request)
    if token is None:
        return False
    with _database(request).session() as connection:
        return auth.session_valid(connection, token, auth.utc_now())


def require_session(request: Request) -> None:
    """Reject the request before body validation when no session cookie is valid."""
    if not _session_valid(request):
        raise ServiceError(401, "unauthorized", UNAUTHORIZED)


def _client_ip(request: Request) -> str:
    client = request.client
    peer = "127.0.0.1" if client is None else client.host
    if peer not in ("127.0.0.1", "::1"):
        return peer
    for candidate in request.headers.get("x-forwarded-for", "").split(","):
        try:
            return str(ipaddress.ip_address(candidate.strip()))
        except ValueError:
            continue
    return peer


def _set_session_cookie(response: Response, token: str, settings: Settings) -> None:
    response.set_cookie(
        key=auth.SESSION_COOKIE,
        value=token,
        max_age=int(auth.SESSION_LIFETIME.total_seconds()),
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path=COOKIE_PATH,
    )


def _json(payload: dict[str, object], status_code: int = 200) -> JSONResponse:
    return JSONResponse(payload, status_code=status_code)


# -- Authentication ----------------------------------------------------

router = APIRouter(dependencies=[Depends(require_session)])
public_router = APIRouter()


@public_router.post("/api/login")
def login(body: LoginBody, request: Request) -> JSONResponse:
    if _oidc(request).enabled:
        raise ServiceError(403, "password_disabled", "Password sign-in is disabled by the OIDC configuration")
    settings = _settings(request)
    outcome = authenticate(
        _database(request),
        body.password,
        ip=_client_ip(request),
        user_agent=request.headers.get("user-agent", ""),
    )
    if outcome.status == "blocked":
        LOGGER.warning("panel sign-in blocked ip=%s", _client_ip(request))
        raise ServiceError(429, "too_many_attempts", "Too many attempts, try again later")
    if outcome.status == "wrong" or outcome.token is None:
        LOGGER.warning("panel sign-in rejected ip=%s", _client_ip(request))
        raise ServiceError(401, "wrong_password", "Wrong password")
    LOGGER.info("panel sign-in ok ip=%s", _client_ip(request))
    response = _json({"authenticated": True})
    _set_session_cookie(response, outcome.token, settings)
    return response


@public_router.get("/api/auth/methods")
def auth_methods(request: Request) -> JSONResponse:
    """List the sign-in methods the panel currently offers."""
    signer = _oidc(request)
    return _json({"password": not signer.enabled, "oidc": signer.enabled, "oidc_label": oidc.LABEL})


@public_router.get("/api/auth/oidc/start")
def oidc_start(request: Request) -> Response:
    signer = _oidc(request)
    if not signer.enabled:
        raise ServiceError(404, "not_found", "Not found")
    try:
        target = signer.start()
    except oidc.OidcFlowError:
        LOGGER.warning("oidc start failed ip=%s", _client_ip(request))
        return _login_redirect(oidc.SSO_FAILED)
    LOGGER.info("oidc sign-in started ip=%s", _client_ip(request))
    return RedirectResponse(target, status_code=302)


@public_router.get("/api/auth/oidc/callback")
def oidc_callback(request: Request) -> Response:
    signer = _oidc(request)
    if not signer.enabled:
        return _login_redirect(oidc.SSO_FAILED)
    try:
        token = signer.finish(
            request.query_params.get("code", ""),
            request.query_params.get("state", ""),
            ip=_client_ip(request),
            user_agent=request.headers.get("user-agent", ""),
        )
    except oidc.OidcFlowError as exc:
        LOGGER.warning("oidc callback failed code=%s ip=%s", exc.code, _client_ip(request))
        return _login_redirect(exc.code)
    LOGGER.info("oidc sign-in ok ip=%s", _client_ip(request))
    response = RedirectResponse(PANEL_HOME, status_code=302)
    _set_session_cookie(response, token, _settings(request))
    return response


def _login_redirect(error: str) -> RedirectResponse:
    return RedirectResponse(f"{LOGIN_PAGE}?error={error}", status_code=302)


@router.post("/api/logout")
def logout(request: Request) -> JSONResponse:
    LOGGER.info("panel sign-out ip=%s", _client_ip(request))
    settings = _settings(request)
    token = _session_token(request)
    if token is not None:
        with _database(request).session() as connection:
            auth.delete_session(connection, token)
    with contextlib.suppress(ServiceError):
        _service(request).browser_stop()
    response = _json({"authenticated": False})
    response.delete_cookie(
        key=auth.SESSION_COOKIE,
        path=COOKIE_PATH,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
    )
    return response


@public_router.get("/api/session")
def session(request: Request) -> JSONResponse:
    return _json({"authenticated": _session_valid(request)})


@router.post("/api/password")
def password(body: PasswordBody, request: Request) -> JSONResponse:
    if _oidc(request).enabled:
        raise ServiceError(403, "password_disabled", "Password sign-in is disabled by the OIDC configuration")
    token = _session_token(request)
    if token is None:
        raise ServiceError(401, "unauthorized", UNAUTHORIZED)
    outcome = change_password(
        _database(request),
        token,
        ip=_client_ip(request),
        current_password=body.current_password,
        new_password=body.new_password,
    )
    if outcome.status == "blocked":
        raise ServiceError(429, "too_many_attempts", "Too many attempts, try again later")
    if outcome.status == "wrong":
        raise ServiceError(401, "wrong_password", "Wrong password")
    if outcome.status != "ok":
        raise ServiceError(401, "unauthorized", UNAUTHORIZED)
    return _json({"authenticated": True})


# -- Providers ---------------------------------------------------------


@router.get("/api/providers/{provider}")
def provider_detail(provider: str, request: Request) -> JSONResponse:
    return _json(_service(request).provider_view(provider))


@router.post("/api/providers/{provider}/oauth/start")
def oauth_start(provider: str, request: Request) -> JSONResponse:
    return _json(_service(request).oauth_start(provider))


@router.post("/api/providers/{provider}/oauth/status")
def oauth_status(provider: str, body: OAuthBody, request: Request) -> JSONResponse:
    return _json(_service(request).oauth_status(provider, body.state))


@router.post("/api/providers/{provider}/oauth/cancel")
def oauth_cancel(provider: str, body: OAuthBody, request: Request) -> JSONResponse:
    _service(request).oauth_cancel(provider, body.state)
    return _json({"ok": True})


@router.post("/api/providers/{provider}/account/logout")
def account_logout(provider: str, request: Request) -> JSONResponse:
    _service(request).disconnect(provider)
    return _json({"ok": True})


@router.post("/api/providers/{provider}/tokens")
def create_token(provider: str, body: TokenBody, request: Request) -> JSONResponse:
    return _json(_service(request).create_token(provider, body.label))


@router.post("/api/providers/{provider}/tokens/{token_id}/rotate")
def rotate_token(provider: str, token_id: int, request: Request, body: RotateBody | None = None) -> JSONResponse:
    label = None if body is None else body.label
    return _json(_service(request).rotate_token(provider, token_id, label))


@router.delete("/api/providers/{provider}/tokens/{token_id}")
def delete_token(provider: str, token_id: int, request: Request) -> JSONResponse:
    _service(request).delete_token(provider, token_id)
    return _json({"ok": True})


# -- VPN ---------------------------------------------------------------


@router.get("/api/vpn")
def vpn_view(request: Request) -> JSONResponse:
    return _json(_vpn(request).view())


@router.post("/api/vpn/keys")
def create_vpn_key(body: VpnKeyBody, request: Request) -> JSONResponse:
    return _json(_vpn(request).create(body.label))


@router.get("/api/vpn/keys/{key_id}")
def vpn_key_detail(key_id: int, request: Request) -> JSONResponse:
    return _json(_vpn(request).reveal(key_id))


@router.delete("/api/vpn/keys/{key_id}")
def delete_vpn_key(key_id: int, request: Request) -> JSONResponse:
    _vpn(request).delete(key_id)
    return _json({"ok": True})


# -- Browser -----------------------------------------------------------


@router.get("/api/browser")
def browser_state(request: Request) -> JSONResponse:
    return _json(_service(request).browser_state())


@router.post("/api/browser/acquire")
def browser_acquire(body: BrowserDocumentBody, request: Request) -> JSONResponse:
    return _json(_service(request).browser_acquire(str(body.document_id)))


@router.post("/api/browser/release")
def browser_release(body: BrowserDocumentBody, request: Request) -> JSONResponse:
    _service(request).browser_release(str(body.document_id))
    return _json({"ok": True})


@router.post("/api/browser/start")
def browser_start(request: Request) -> JSONResponse:
    return _json(_service(request).browser_start())


@router.post("/api/browser/stop")
def browser_stop(request: Request, body: BrowserStopBody | None = None) -> JSONResponse:
    return _json(_service(request).browser_stop(None if body is None else body.generation))


@router.post("/api/browser/heartbeat")
def browser_heartbeat(request: Request) -> JSONResponse:
    return _json(_service(request).browser_heartbeat())


@router.get("/api/browser/tabs")
def browser_tabs(request: Request) -> JSONResponse:
    return _json(_service(request).browser_tabs())


@router.post("/api/browser/tabs")
def browser_tab_create(request: Request, body: BrowserTabBody | None = None) -> JSONResponse:
    return _json(_service(request).browser_tab_create(None if body is None else body.url))


@router.post("/api/browser/tabs/{tab_id}/activate")
def browser_tab_activate(tab_id: str, request: Request) -> JSONResponse:
    return _json(_service(request).browser_tab_activate(tab_id))


@router.delete("/api/browser/tabs/{tab_id}")
def browser_tab_delete(tab_id: str, request: Request) -> JSONResponse:
    return _json(_service(request).browser_tab_close(tab_id))


@router.post("/api/browser/navigate")
def browser_navigate(body: BrowserNavigateBody, request: Request) -> JSONResponse:
    return _json(_service(request).browser_navigate(body.url))


@router.post("/api/browser/back")
def browser_back(request: Request) -> JSONResponse:
    return _json(_service(request).browser_update_page("back"))


@router.post("/api/browser/reload")
def browser_reload(request: Request) -> JSONResponse:
    return _json(_service(request).browser_update_page("reload"))


@public_router.get("/api/browser/auth")
def browser_auth(request: Request) -> Response:
    """Internal Caddy ``forward_auth`` check: 200 with a session, 401 without."""
    if not _session_valid(request):
        return Response(status_code=401)
    return Response(status_code=200)
