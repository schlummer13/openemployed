"""ELSTER: Umsatzsteuer-Voranmeldung als Datensatz herunterladen, mit ERiC prüfen und übermitteln."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.api.core_routes import run, tenant
from app.api.encoding import money_json
from app.auth.deps import CurrentUser
from app.core.config import get_settings
from app.services import elster as svc
from app.services import settings_store

router = APIRouter(prefix="/api/elster", tags=["elster"])


class SendIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pin: SecretStr = Field(min_length=4, max_length=64)


@router.get("/status")
async def status(request: Request, _u: CurrentUser) -> Any:
    async def fn(conn: Any) -> Any:
        await settings_store.ensure_fresh(conn, get_settings().tenant_id)
        return svc.status()
    return await run(request, fn)


@router.get("/ustva/{spec}")
async def overview(request: Request, spec: str, _u: CurrentUser) -> Any:
    async def fn(conn: Any) -> Any:
        await settings_store.ensure_fresh(conn, get_settings().tenant_id)
        return {"status": svc.status(), "history": await svc.history(conn, tenant(), spec)}
    return money_json(await run(request, fn))


@router.get("/ustva/{spec}/xml", response_class=Response)
async def download_xml(request: Request, spec: str, _u: CurrentUser) -> Response:
    async def fn(conn: Any) -> Any:
        await settings_store.ensure_fresh(conn, get_settings().tenant_id)
        return await svc.build_xml(conn, tenant(), spec, test=True)
    xml, _ = await run(request, fn)
    return Response(xml, media_type="application/xml",
                    headers={"Content-Disposition": f'attachment; filename="ustva_{spec}_test.xml"', "Cache-Control": "no-store"})


@router.post("/ustva/{spec}/validate")
async def validate(request: Request, spec: str, user: CurrentUser) -> Any:
    async def fn(conn: Any) -> Any:
        await settings_store.ensure_fresh(conn, get_settings().tenant_id)
        return await svc.validate(conn, tenant(), spec, user.email)
    return money_json(await run(request, fn))


@router.post("/ustva/{spec}/send")
async def send(request: Request, spec: str, data: SendIn, user: CurrentUser) -> Any:
    ledger = request.app.state.ledger
    pin = data.pin.get_secret_value()

    async def fn(conn: Any) -> Any:
        await settings_store.ensure_fresh(conn, get_settings().tenant_id)
        return await svc.send(conn, ledger, tenant(), spec, pin, user.email)
    return money_json(await run(request, fn))
