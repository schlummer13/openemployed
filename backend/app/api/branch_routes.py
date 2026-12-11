"""API: Niederlassungen (Betriebsstätten) verwalten und pro Niederlassung auswerten."""

from __future__ import annotations

import datetime as dt
from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from app.api.core_routes import run, tenant
from app.api.encoding import money_json
from app.auth.deps import CurrentUser
from app.services import branches as svc
from app.services.invoices import today_berlin

router = APIRouter(prefix="/api/branches", tags=["niederlassungen"])


class BranchIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    code: str = Field(min_length=1, max_length=20, pattern=r"^[A-Za-z0-9_-]+$")
    name: str = Field(min_length=1, max_length=150)
    street: str | None = Field(default=None, max_length=200)
    postal_code: str | None = Field(default=None, max_length=20)
    city: str | None = Field(default=None, max_length=120)
    country_code: str = Field(default="DE", min_length=2, max_length=4)
    state: str | None = Field(default=None, pattern=r"^(BW|BY|BE|BB|HB|HH|HE|MV|NI|NW|RP|SL|SN|ST|SH|TH)$")
    manager_name: str | None = Field(default=None, max_length=150)
    email: str | None = Field(default=None, max_length=200)
    phone: str | None = Field(default=None, max_length=50)
    cost_center: str | None = Field(default=None, max_length=32)
    color: str = Field(default="#0d9488", pattern=r"^#[0-9a-fA-F]{6}$")
    is_headquarters: bool = False
    notes: str | None = Field(default=None, max_length=2000)


def _range(
    date_from: dt.date | None,
    date_to: dt.date | None,
    from_date: dt.date | None = None,
    to_date: dt.date | None = None,
) -> tuple[dt.date, dt.date]:
    today = today_berlin()
    start = from_date or date_from or dt.date(today.year, 1, 1)
    end = to_date or date_to or today
    if end < start:
        raise HTTPException(status_code=422, detail="Enddatum liegt vor dem Startdatum")
    return start, end


@router.get("")
async def list_branches(request: Request, _u: CurrentUser, include_archived: bool = False) -> Any:
    items = await run(request, lambda conn: svc.list_branches(conn, tenant(), include_archived))
    return money_json({"branches": items})


@router.get("/analytics")
async def branch_analytics(
    request: Request,
    _u: CurrentUser,
    date_from: dt.date | None = None,
    date_to: dt.date | None = None,
    from_date: dt.date | None = None,
    to_date: dt.date | None = None,
) -> Any:
    start, end = _range(date_from, date_to, from_date, to_date)
    return money_json(await run(request, lambda conn: svc.analytics(conn, tenant(), start, end)))


@router.get("/{branch_id}/report")
async def branch_report(
    request: Request,
    branch_id: str,
    _u: CurrentUser,
    date_from: dt.date | None = None,
    date_to: dt.date | None = None,
    from_date: dt.date | None = None,
    to_date: dt.date | None = None,
) -> Any:
    start, end = _range(date_from, date_to, from_date, to_date)
    if branch_id != "unassigned":
        try:
            UUID(branch_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Ungültige Niederlassungs-ID") from exc
    return money_json(await run(request, lambda conn: svc.branch_report(conn, tenant(), branch_id, start, end)))


@router.post("", status_code=201)
async def create_branch(request: Request, data: BranchIn, user: CurrentUser) -> Any:
    if not (user.can("admin", "write") or user.can("accounting", "write") or user.can("reports", "write")):
        raise HTTPException(status_code=403, detail="Keine Berechtigung zum Anlegen von Niederlassungen")
    return money_json(await run(request, lambda conn: svc.save_branch(conn, tenant(), data.model_dump(), user.email)))


@router.put("/{branch_id}")
async def update_branch(request: Request, branch_id: UUID, data: BranchIn, user: CurrentUser) -> Any:
    if not (user.can("admin", "write") or user.can("accounting", "write") or user.can("reports", "write")):
        raise HTTPException(status_code=403, detail="Keine Berechtigung zum Bearbeiten von Niederlassungen")
    return money_json(await run(request, lambda conn: svc.save_branch(conn, tenant(), data.model_dump(), user.email, branch_id)))


@router.delete("/{branch_id}")
@router.post("/{branch_id}/archive")
async def archive_branch(request: Request, branch_id: UUID, user: CurrentUser) -> Any:
    if not (user.can("admin", "write") or user.can("accounting", "write") or user.can("reports", "write")):
        raise HTTPException(status_code=403, detail="Keine Berechtigung")
    return money_json(await run(request, lambda conn: svc.set_archived(conn, tenant(), branch_id, True, user.email)))


@router.post("/{branch_id}/restore")
async def restore_branch(request: Request, branch_id: UUID, user: CurrentUser) -> Any:
    if not (user.can("admin", "write") or user.can("accounting", "write") or user.can("reports", "write")):
        raise HTTPException(status_code=403, detail="Keine Berechtigung")
    return money_json(await run(request, lambda conn: svc.set_archived(conn, tenant(), branch_id, False, user.email)))
