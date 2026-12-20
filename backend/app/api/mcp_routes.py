"""API: Feste MCP-Module (Model Context Protocol, JSON-RPC 2.0) unter /api/mcp."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from app.api.core_routes import run, tenant
from app.auth.deps import CurrentUser, current_user
from app.auth.store import User
from app.core.config import get_settings
from app.services import mcp_oauth, settings_store
from app.services import mcp_server as svc

router = APIRouter(prefix="/api/mcp", tags=["mcp"])


@router.get("/status")
async def mcp_status(request: Request, _u: CurrentUser) -> Any:
    """Übersicht aller festen MCP-Module und ihres aktuellen Schaltzustands."""
    async def fn(conn: Any) -> Any:
        await settings_store.ensure_fresh(conn, get_settings().tenant_id)
        return svc.mcp_status()

    return await run(request, fn)


async def mcp_user(request: Request) -> User:
    """Wie ``CurrentUser``, aber 401 mit ``WWW-Authenticate`` (OAuth-Metadaten), damit Claude die Anmeldung starten kann."""
    try:
        return await current_user(request)
    except HTTPException as exc:
        if exc.status_code == 401:
            raise HTTPException(status_code=401, detail=exc.detail, headers={"WWW-Authenticate": mcp_oauth.www_authenticate()}) from exc
        raise


McpUser = Annotated[User, Depends(mcp_user)]


@router.post("")
async def mcp_rpc(request: Request, user: McpUser) -> Any:
    """MCP Streamable-HTTP Endpunkt (JSON-RPC 2.0). Authentifizierung per API-Schlüssel (Bearer sl_…) oder Sitzung."""
    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Ungültiges JSON-RPC-Format") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="JSON-RPC-Objekt erwartet")

    async def fn(conn: Any) -> Any:
        await settings_store.ensure_fresh(conn, get_settings().tenant_id)
        return await svc.handle_rpc(conn, tenant(), user, payload)

    reply = await run(request, fn)
    if reply is None:
        return Response(status_code=202)
    return reply
