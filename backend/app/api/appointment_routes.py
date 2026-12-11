"""API: Terminkalender mit Kunden-, Produkt-/Dienstleistungszuordnung und direkter Rechnungsstellung."""

from __future__ import annotations

import datetime as dt
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.api.core_routes import run, tenant
from app.api.core_schemas import OutTaxCase, UnitCode
from app.api.encoding import money_json
from app.auth.deps import CurrentUser
from app.core.money import StrictDecimal
from app.services import appointments as svc
from app.services.masterdata import ConflictError, NotFoundError

router = APIRouter(prefix="/api/appointments", tags=["kalender"])

AppointmentStatus = Literal["scheduled", "confirmed", "completed", "cancelled"]


class AppointmentItemIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    product_id: UUID | None = None
    description: str = Field(min_length=1, max_length=1000)
    quantity: StrictDecimal = Field(gt=0)
    unit_code: UnitCode = "C62"
    unit_price: StrictDecimal = Field(ge=0)
    tax_case: OutTaxCase = "OUT_DE_19"


class AppointmentIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=200)
    customer_id: UUID | None = None
    branch_id: UUID | None = None
    assignee_name: str | None = Field(default=None, max_length=120)
    location: str | None = Field(default=None, max_length=200)
    starts_at: dt.datetime
    ends_at: dt.datetime
    status: AppointmentStatus = "scheduled"
    color: str = Field(default="#2563eb", pattern=r"^#[0-9a-fA-F]{6}$")
    notes: str | None = Field(default=None, max_length=4000)
    items: list[AppointmentItemIn] = Field(default_factory=list, max_length=200)

    @field_validator("starts_at", "ends_at")
    @classmethod
    def _ensure_tz(cls, v: dt.datetime) -> dt.datetime:
        from app.services.invoices import BERLIN

        return v if v.tzinfo is not None else v.replace(tzinfo=BERLIN)


class StatusIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: AppointmentStatus


class BatchBillIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    appointment_ids: list[UUID] = Field(min_length=1, max_length=100)


def _guard(exc: Exception) -> HTTPException:
    if isinstance(exc, NotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, ConflictError):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, svc.AppointmentValidationError):
        return HTTPException(status_code=422, detail=str(exc))
    return HTTPException(status_code=400, detail=str(exc))


@router.get("")
async def list_appointments(
    request: Request,
    _u: CurrentUser,
    date_from: dt.date | None = None,
    date_to: dt.date | None = None,
    customer_id: UUID | None = None,
    branch_id: UUID | None = None,
    status: AppointmentStatus | None = None,
    unbilled_only: bool = False,
    limit: int = 500,
    offset: int = 0,
) -> Any:
    lim = max(1, min(limit, 2000))
    off = max(0, offset)
    items, total = await run(
        request,
        lambda conn: svc.list_appointments_page(
            conn, tenant(), date_from=date_from, date_to=date_to, customer_id=customer_id,
            branch_id=branch_id, status=status, unbilled_only=unbilled_only, limit=lim, offset=off,
        ),
    )
    return money_json({"appointments": items, "total": total, "limit": lim, "offset": off, "truncated": (off + len(items)) < total})


@router.get("/export.ics")
async def export_ics(
    request: Request,
    _u: CurrentUser,
    date_from: dt.date | None = None,
    date_to: dt.date | None = None,
    branch_id: UUID | None = None,
) -> Response:
    items = await run(
        request,
        lambda conn: svc.list_appointments(
            conn, tenant(), date_from=date_from, date_to=date_to, branch_id=branch_id, limit=5000,
        ),
    )
    ics = svc.render_ics(items)
    return Response(
        content=ics.encode("utf-8"),
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="openemployed-termine.ics"'},
    )


@router.get("/{appointment_id}")
async def get_appointment(request: Request, appointment_id: UUID, _u: CurrentUser) -> Any:
    try:
        return money_json(await run(request, lambda conn: svc.get_appointment(conn, tenant(), appointment_id)))
    except Exception as exc:
        raise _guard(exc) from exc


@router.post("", status_code=201)
async def create_appointment(request: Request, data: AppointmentIn, user: CurrentUser) -> Any:
    try:
        return money_json(await run(request, lambda conn: svc.save_appointment(conn, tenant(), data.model_dump(), user.email)))
    except (NotFoundError, ConflictError, svc.AppointmentValidationError) as exc:
        raise _guard(exc) from exc


@router.put("/{appointment_id}")
async def update_appointment(request: Request, appointment_id: UUID, data: AppointmentIn, user: CurrentUser) -> Any:
    try:
        return money_json(
            await run(request, lambda conn: svc.save_appointment(conn, tenant(), data.model_dump(), user.email, appointment_id))
        )
    except (NotFoundError, ConflictError, svc.AppointmentValidationError) as exc:
        raise _guard(exc) from exc


@router.patch("/{appointment_id}/status")
async def update_status(request: Request, appointment_id: UUID, data: StatusIn, user: CurrentUser) -> Any:
    try:
        return money_json(await run(request, lambda conn: svc.set_status(conn, tenant(), appointment_id, data.status, user.email)))
    except (NotFoundError, ConflictError, svc.AppointmentValidationError) as exc:
        raise _guard(exc) from exc


@router.delete("/{appointment_id}", status_code=204)
async def delete_appointment(request: Request, appointment_id: UUID, user: CurrentUser) -> Response:
    try:
        await run(request, lambda conn: svc.delete_appointment(conn, tenant(), appointment_id, user.email))
        return Response(status_code=204)
    except (NotFoundError, ConflictError, svc.AppointmentValidationError) as exc:
        raise _guard(exc) from exc


@router.post("/{appointment_id}/bill", status_code=201)
async def bill_single(request: Request, appointment_id: UUID, user: CurrentUser) -> Any:
    if not user.can("invoices", "write"):
        raise HTTPException(status_code=403, detail="Keine Berechtigung zum Erstellen von Rechnungen")
    try:
        return money_json(await run(request, lambda conn: svc.bill_appointments(conn, tenant(), [appointment_id], user.email)))
    except (NotFoundError, ConflictError, svc.AppointmentValidationError) as exc:
        raise _guard(exc) from exc


@router.post("/bill-batch", status_code=201)
async def bill_batch(request: Request, data: BatchBillIn, user: CurrentUser) -> Any:
    if not user.can("invoices", "write"):
        raise HTTPException(status_code=403, detail="Keine Berechtigung zum Erstellen von Rechnungen")
    try:
        return money_json(
            await run(request, lambda conn: svc.bill_appointments(conn, tenant(), data.appointment_ids, user.email))
        )
    except (NotFoundError, ConflictError, svc.AppointmentValidationError) as exc:
        raise _guard(exc) from exc
