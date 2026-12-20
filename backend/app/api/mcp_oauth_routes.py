"""API: OAuth 2.1 für den MCP-Server (Anbindung von Claude als Connector) – Details in ``app.services.mcp_oauth``."""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from app.api.core_routes import run
from app.auth.deps import current_user
from app.auth.roles import ROLE_LABELS
from app.core import tenancy
from app.core.config import get_settings
from app.services import api_keys, mcp_oauth, settings_store
from app.services.mcp_oauth import OAuthError

wellknown = APIRouter(tags=["mcp-oauth"])
router = APIRouter(prefix="/api/mcp/oauth", tags=["mcp-oauth"])

REQ_COOKIE = "oe_mcp_oauth"
NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


def _json_error(exc: OAuthError) -> JSONResponse:
    return JSONResponse({"error": exc.code, "error_description": exc.description}, status_code=exc.status, headers=NO_STORE)


def _html(content: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(content, status_code=status, headers=NO_STORE)


async def _mcp_enabled(request: Request) -> bool:
    async def fn(conn: Any) -> bool:
        await settings_store.ensure_fresh(conn, get_settings().tenant_id)
        return bool(get_settings().mcp_enabled)

    return await run(request, fn)


async def _logged_in(request: Request) -> Any | None:
    try:
        return await current_user(request)
    except HTTPException as exc:
        if exc.status_code in (401, 403):
            return None
        raise


def _with_query(url: str, extra: dict[str, str]) -> str:
    parts = urlsplit(url)
    query = parse_qsl(parts.query, keep_blank_values=True) + [(k, v) for k, v in extra.items() if v != ""]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))


def _consent_response(user: Any, params: dict[str, Any]) -> HTMLResponse:
    role = mcp_oauth.TOKEN_ROLE.get(user.role)
    if role is None:
        return _html(mcp_oauth.error_page("Deine Rolle darf keine externen Verbindungen (MCP) einrichten."), 403)
    host = urlsplit(params["redirect_uri"]).netloc
    return _html(mcp_oauth.consent_page(
        client_name=params["name"], redirect_host=host, email=user.email, role_label=ROLE_LABELS.get(role, role),
        req_token=mcp_oauth.sign_request(params), readonly=role == "advisor"))


def _login_redirect(params: dict[str, Any]) -> RedirectResponse:
    resp = RedirectResponse("/login?next=" + "%2Fapi%2Fmcp%2Foauth%2Fcontinue", status_code=302, headers=NO_STORE)
    resp.set_cookie(REQ_COOKIE, mcp_oauth.sign_request(params), max_age=mcp_oauth.REQUEST_MAX_AGE, httponly=True,
                    secure=get_settings().cookie_secure, samesite="lax", path="/api/mcp/oauth")
    return resp


# ───────────────────────── Metadaten (RFC 9728 / RFC 8414) ─────────────────────────


@wellknown.get("/.well-known/oauth-protected-resource")
@wellknown.get("/.well-known/oauth-protected-resource/api/mcp")
async def protected_resource() -> Any:
    return mcp_oauth.protected_resource_metadata()


@wellknown.get("/.well-known/oauth-authorization-server")
@wellknown.get("/.well-known/oauth-authorization-server/api/mcp")
async def authorization_server() -> Any:
    return mcp_oauth.authorization_server_metadata()


# ───────────────────────── Registrierung, Autorisierung, Token ─────────────────────────


@router.post("/register", status_code=201)
async def register(request: Request) -> Response:
    if not await _mcp_enabled(request):
        return JSONResponse({"error": "access_denied", "error_description": "MCP ist ausgeschaltet"}, status_code=403)
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError
    except ValueError:
        return JSONResponse({"error": "invalid_client_metadata", "error_description": "JSON-Objekt erwartet"}, status_code=400)
    try:
        return JSONResponse(mcp_oauth.register_client(body), status_code=201, headers=NO_STORE)
    except OAuthError as exc:
        return JSONResponse({"error": exc.code, "error_description": exc.description}, status_code=400, headers=NO_STORE)


@router.get("/authorize")
async def authorize(request: Request) -> Response:
    try:
        params = mcp_oauth.check_authorize_params(dict(request.query_params))
    except OAuthError as exc:  # nie zu einer unbestätigten redirect_uri weiterleiten
        return _html(mcp_oauth.error_page(exc.description), exc.status)
    if not await _mcp_enabled(request):
        return _html(mcp_oauth.error_page("Der MCP-Server ist ausgeschaltet (System & Integrationen → KI & MCP)."), 403)
    user = await _logged_in(request)
    if user is None:
        return _login_redirect(params)
    return _consent_response(user, params)


@router.get("/continue")
async def continue_after_login(request: Request) -> Response:
    try:
        params = mcp_oauth.load_request(request.cookies.get(REQ_COOKIE))
    except OAuthError as exc:
        return _html(mcp_oauth.error_page(exc.description), 400)
    user = await _logged_in(request)
    if user is None:
        return _login_redirect(params)
    return _consent_response(user, params)


@router.post("/consent")
async def consent(request: Request) -> Response:
    form = await request.form()
    try:
        params = mcp_oauth.load_request(str(form.get("req") or ""))
    except OAuthError as exc:
        return _html(mcp_oauth.error_page(exc.description), 400)
    user = await _logged_in(request)
    if user is None:
        return _html(mcp_oauth.error_page("Du bist nicht mehr angemeldet – bitte den Vorgang in Claude erneut starten."), 401)
    state = params["state"]
    if form.get("decision") != "allow":
        url = _with_query(params["redirect_uri"], {"error": "access_denied", "state": state})
        return _html(mcp_oauth.redirect_page(url))
    role = mcp_oauth.TOKEN_ROLE.get(user.role)
    if role is None:
        return _html(mcp_oauth.error_page("Deine Rolle darf keine externen Verbindungen (MCP) einrichten."), 403)
    code = mcp_oauth.make_code(params, user_id=str(user.id), email=user.email, role=role, tenant_id=str(tenancy.current()))
    return _html(mcp_oauth.redirect_page(_with_query(params["redirect_uri"], {"code": code, "state": state})))


@router.post("/token")
async def token(request: Request) -> Response:
    try:
        ctype = request.headers.get("content-type", "")
        if "json" in ctype:
            raw = await request.json()
            form = {str(k): str(v) for k, v in raw.items()} if isinstance(raw, dict) else {}
        else:
            form = {k: str(v) for k, v in (await request.form()).items()}
        data = mcp_oauth.redeem_code(form)
    except OAuthError as exc:
        return _json_error(exc)
    except ValueError:
        return _json_error(OAuthError("invalid_request", "Ungültige Anfrage"))
    tenancy.set_current(UUID(data["te"]))

    async def fn(conn: Any) -> dict[str, Any]:
        return await api_keys.create(conn, UUID(data["te"]), f"Claude · {data['em']}", data["ro"], mcp_oauth.TOKEN_DAYS,
                                     f"oauth:{data['em']}")

    created = await run(request, fn)
    return JSONResponse({"access_token": created["key"], "token_type": "Bearer", "expires_in": mcp_oauth.TOKEN_DAYS * 86400,
                         "scope": mcp_oauth.SCOPE}, headers=NO_STORE)
