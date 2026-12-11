"""Lohnbuchhaltung: Mitarbeiter, Lohnläufe, Abrechnungen (PDF), Zahlungen und Lohnsteuer-Anmeldung."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, File, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.api.core_routes import run, tenant
from app.api.encoding import money_json
from app.auth.deps import CurrentUser
from app.core.config import get_settings
from app.domain.lohnsteuer import available_years as pap_available_years
from app.services import payroll as svc
from app.services import sv_parameters as svp
from app.services.invoices import today_berlin

router = APIRouter(prefix="/api/payroll", tags=["payroll"])
PERIOD = r"^[0-9]{4}-(0[1-9]|1[0-2])$"
STATES = ("BW", "BY", "BE", "BB", "HB", "HH", "HE", "MV", "NI", "NW", "RP", "SL", "SN", "ST", "SH", "TH")


def _money(v: Decimal | None) -> Decimal | None:
    if v is not None and (v < 0 or v != v.quantize(Decimal("0.01"))):
        raise ValueError("Betrag positiv mit höchstens 2 Nachkommastellen")
    return v


class EmployeeIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    email: str | None = Field(default=None, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    phone: str | None = Field(default=None, max_length=50)
    birth_date: dt.date | None = None
    street: str | None = Field(default=None, max_length=200)
    postal_code: str | None = Field(default=None, max_length=10)
    city: str | None = Field(default=None, max_length=100)
    position: str | None = Field(default=None, max_length=100)
    entry_date: dt.date
    exit_date: dt.date | None = None
    employment_type: Literal["regular", "minijob", "werkstudent"] = "regular"
    salary_type: Literal["monthly", "hourly"] = "monthly"
    gross_month: Decimal | None = None
    hourly_rate: Decimal | None = None
    weekly_hours: Decimal | None = Field(default=None, ge=0, le=60)
    salaries_per_year: int = Field(default=12, ge=12, le=14)
    vacation_days: int | None = Field(default=None, ge=0, le=60)
    tax_id: str | None = Field(default=None, pattern=r"^[0-9]{11}$")
    tax_class: int = Field(default=1, ge=1, le=6)
    child_allowances: Decimal = Field(default=Decimal(0), ge=0, le=10)
    church_tax: bool = False
    church_denomination: Literal["ev", "rk", "other"] = "ev"
    state: Literal[STATES] = "NW"  # type: ignore[valid-type]
    social_security_number: str | None = Field(default=None, pattern=r"^[0-9]{2}[0-9]{6}[A-Z][0-9]{3}$")
    health_insurance: Literal["gkv", "pkv"] = "gkv"
    health_insurer: str | None = Field(default=None, max_length=100)
    kv_additional_rate: Decimal | None = Field(default=None, ge=0, le=10)
    pkv_premium: Decimal = Decimal(0)
    children_under_25: int = Field(default=0, ge=0, le=20)
    rv_exempt: bool = False
    iban: str | None = Field(default=None, max_length=42)
    account_holder: str | None = Field(default=None, max_length=70)
    portal_enabled: bool = False
    notes: str | None = Field(default=None, max_length=2000)
    work_days: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4], min_length=1, max_length=7)
    vacation_carryover: Decimal = Field(default=Decimal(0), ge=0, le=60)
    time_account_start: dt.date | None = None
    overtime_rule: Literal["account", "payout", "included"] = "account"
    overtime_cap_hours: Decimal | None = Field(default=None, ge=0, le=1000)
    tax_factor: Decimal | None = Field(default=None, gt=0, lt=1)
    tax_allowance_month: Decimal = Field(default=Decimal(0), ge=0, le=100_000)
    tax_addition_month: Decimal = Field(default=Decimal(0), ge=0, le=100_000)
    activity_key: str | None = Field(default=None, pattern=r"^[0-9]{9}$")
    nationality: str = Field(default="DE", min_length=2, max_length=3)
    birth_name: str | None = Field(default=None, max_length=100)
    birth_place: str | None = Field(default=None, max_length=100)
    car_list_price: Decimal | None = Field(default=None, ge=0, le=1_000_000)
    car_distance_km: Decimal | None = Field(default=None, ge=0, le=500)
    car_kind: Literal["combustion", "hybrid", "electric"] | None = None
    car_copayment: Decimal = Field(default=Decimal(0), ge=0, le=10_000)
    branch_id: UUID | None = None

    @field_validator("work_days")
    @classmethod
    def _days(cls, v: list[int]) -> list[int]:
        if any(d < 0 or d > 6 for d in v):
            raise ValueError("Wochentage 0 (Mo) bis 6 (So)")
        return sorted(set(v))

    @field_validator("gross_month", "hourly_rate", "pkv_premium")
    @classmethod
    def _m(cls, v: Decimal | None) -> Decimal | None:
        return _money(v)

    @field_validator("iban")
    @classmethod
    def _iban(cls, v: str | None) -> str | None:
        if not v:
            return None
        from app.api.core_schemas import iban_valid

        iban = v.replace(" ", "").upper()
        if not iban_valid(iban):
            raise ValueError("IBAN ungültig (Prüfziffer)")
        return iban

    @field_validator("social_security_number", mode="before")
    @classmethod
    def _ssn(cls, v: str | None) -> str | None:
        return v.replace(" ", "").upper() if v else None


@router.get("/employees")
async def employees(request: Request, _u: CurrentUser, archived: bool = False) -> Any:
    async def fn(conn: Any) -> Any:
        p = await svp.get_for_year(conn, today_berlin().year)
        return {"employees": await svc.list_employees(conn, tenant(), archived=archived),
                "limits": {"minijob": p.minijob_limit, "midijob": p.midijob_upper, "minimum_wage": p.minimum_wage,
                           "year": p.year, "bbg_rv_month": p.bbg_rv_month, "bbg_kv_month": p.bbg_kv_month,
                           "kv_additional_rate": p.kv_additional_rate}}
    return money_json(await run(request, fn))


@router.post("/employees", status_code=201)
async def create_employee(request: Request, data: EmployeeIn, user: CurrentUser) -> Any:
    eid, hints = await run(request, lambda conn: svc.save_employee(conn, tenant(), data.model_dump(), user.email))
    return {"id": str(eid), "hints": hints}


@router.put("/employees/{employee_id}")
async def update_employee(request: Request, employee_id: UUID, data: EmployeeIn, user: CurrentUser) -> Any:
    _, hints = await run(request, lambda conn: svc.save_employee(conn, tenant(), data.model_dump(), user.email, employee_id))
    return {"hints": hints}


@router.delete("/employees/{employee_id}", status_code=204)
async def archive_employee(request: Request, employee_id: UUID, user: CurrentUser) -> None:
    await run(request, lambda conn: svc.archive_employee(conn, tenant(), employee_id, user.email))


@router.get("/employees/{employee_id}/preview")
async def preview(request: Request, employee_id: UUID, _u: CurrentUser) -> Any:
    """Probeabrechnung für den aktuellen Monat (ohne Speicherung)."""
    period = f"{today_berlin():%Y-%m}"

    async def fn(conn: Any) -> Any:
        slips = [s for s in await svc.calculate(conn, tenant(), period) if s["employee_id"] == employee_id]
        return slips[0] if slips else None
    return money_json(await run(request, fn))


@router.get("/runs")
async def runs(request: Request, _u: CurrentUser) -> Any:
    return money_json(await run(request, lambda conn: svc.list_runs(conn, tenant())))


@router.get("/runs/{period}")
async def get_run(request: Request, period: str, _u: CurrentUser) -> Any:
    svc.period_bounds(period)

    async def fn(conn: Any) -> Any:
        r = await svc.get_run(conn, tenant(), period)
        if r is None:
            return {"period": period, "status": "none", "payslips": await svc.calculate(conn, tenant(), period), "preview": True}
        return r
    out = await run(request, fn)
    if out.get("preview"):
        out["totals"] = svc.totals(out["payslips"])
    return money_json(out)


class RunIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    hours: dict[UUID, Decimal] | None = None

    @field_validator("hours")
    @classmethod
    def _hours(cls, v: dict[UUID, Decimal] | None) -> dict[UUID, Decimal] | None:
        if v and any(h < 0 or h > 400 for h in v.values()):
            raise ValueError("Stunden zwischen 0 und 400")
        return v


@router.post("/runs/{period}")
async def save_run(request: Request, period: str, data: RunIn, user: CurrentUser) -> Any:
    svc.period_bounds(period)
    return money_json(await run(request, lambda conn: svc.save_run(conn, tenant(), period, user.email, data.hours)))


@router.delete("/runs/{period}", status_code=204)
async def delete_run(request: Request, period: str, user: CurrentUser) -> None:
    await run(request, lambda conn: svc.delete_run(conn, tenant(), period, user.email))


@router.post("/runs/{period}/approve")
async def approve(request: Request, period: str, user: CurrentUser) -> Any:
    ledger = request.app.state.ledger
    return money_json(await run(request, lambda conn: svc.approve_run(conn, ledger, tenant(), period, user.email)))


class PaidIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    what: Literal["salaries", "taxes", "sv"]
    paid_on: dt.date


@router.post("/runs/{period}/paid")
async def paid(request: Request, period: str, data: PaidIn, user: CurrentUser) -> Any:
    ledger = request.app.state.ledger
    return money_json(await run(request, lambda conn: svc.mark_paid(conn, ledger, tenant(), period, data.what, data.paid_on,
                                                                     user.email)))


@router.get("/payslips/{payslip_id}/pdf")
async def payslip_pdf(request: Request, payslip_id: UUID, _u: CurrentUser) -> Response:
    async def fn(conn: Any) -> Any:
        slip = await svc.get_payslip(conn, tenant(), payslip_id)
        return slip, await svc.payslip_pdf(conn, tenant(), slip)
    slip, pdf = await run(request, fn)
    from app.api.encoding import safe_filename

    name = safe_filename(f"Entgeltabrechnung_{slip['period']}_{slip['name'].replace(' ', '_')}.pdf")
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{name}"',
                                                                 "Cache-Control": "no-store"})


@router.get("/runs/{period}/lsta")
async def lsta(request: Request, period: str, _u: CurrentUser) -> Any:
    from app.services import elster

    async def fn(conn: Any) -> Any:
        r = await svc.get_run(conn, tenant(), period)
        return {"values": svc.lsta_values(r) if r and r["status"] == "approved" else None, "status": elster.status(),
                "history": await elster.history(conn, tenant(), period, kind="lsta")}
    return money_json(await run(request, fn))


@router.get("/runs/{period}/lsta.xml")
async def lsta_download(request: Request, period: str, _u: CurrentUser) -> Response:
    xml, _ = await run(request, lambda conn: svc.lsta_xml(conn, tenant(), period, test=True))
    return Response(xml, media_type="application/xml",
                    headers={"Content-Disposition": f'attachment; filename="LStA_{period}_Test.xml"'})


@router.post("/runs/{period}/lsta/validate")
async def lsta_validate(request: Request, period: str, user: CurrentUser) -> Any:
    return await run(request, lambda conn: svc.lsta_validate(conn, tenant(), period, user.email))


class PinIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pin: str = Field(min_length=4, max_length=64)


@router.post("/runs/{period}/lsta/send")
async def lsta_send(request: Request, period: str, data: PinIn, user: CurrentUser) -> Any:
    return await run(request, lambda conn: svc.lsta_send(conn, tenant(), period, data.pin, user.email))


# ───────────────────────── Sozialversicherungswerte & Krankenkassen ─────────────────────────


class SvSyncIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    url: str | None = Field(default=None, max_length=500)


class SvYearIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    bbg_rv_month: Decimal
    bbg_kv_month: Decimal
    rv_rate: Decimal
    av_rate: Decimal
    kv_rate: Decimal
    kv_additional_rate: Decimal
    pv_rate: Decimal
    pv_childless_surcharge: Decimal = Decimal("0.600")
    pv_child_reduction: Decimal = Decimal("0.250")
    pv_saxony_extra_employee: Decimal = Decimal("0.500")
    u1_rate: Decimal = Decimal("0.000")
    u2_rate: Decimal = Decimal("0.220")
    insolvency_levy: Decimal = Decimal("0.150")
    minijob_limit: Decimal
    midijob_upper: Decimal = Decimal("2000.00")
    midijob_factor: Decimal | None = None
    minimum_wage: Decimal
    basic_allowance: Decimal
    solz_threshold_single: Decimal = Decimal("20350.00")


@router.get("/sv-parameters")
async def get_sv_parameters(request: Request, _u: CurrentUser) -> Any:
    today = today_berlin()

    async def fn(conn: Any) -> Any:
        return {
            "years": await svp.list_all(conn),
            "current_year": today.year,
            "upcoming": await svp.upcoming_year_status(conn, today),
            "sv_values_url": get_settings().sv_values_url,
            "pap_years": pap_available_years(),
            "insurers_count": len(await svp.list_insurers(conn)),
        }
    return money_json(await run(request, fn))


@router.post("/sv-parameters/sync")
async def sync_sv_parameters(request: Request, user: CurrentUser, data: SvSyncIn | None = None) -> Any:
    if not user.can("admin", "write"):
        raise HTTPException(status_code=403, detail="Nur die Geschäftsführung (Admin) darf globale SV-Werte aktualisieren")
    url = data.url if data and data.url else None
    try:
        res = await svp.sync_from_sources_detached(
            request.app.state.engine, actor=user.email, tenant_id=tenant(), custom_url=url,
        )
    except svp.SvParameterError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return money_json(res)


@router.post("/sv-parameters/upload-xml")
async def upload_sv_xml(request: Request, user: CurrentUser, file: Annotated[UploadFile, File()]) -> Any:
    if not user.can("admin", "write"):
        raise HTTPException(status_code=403, detail="Nur die Geschäftsführung (Admin) darf globale SV-Werte importieren")
    content = await file.read(svp.MAX_FEED_BYTES + 1)
    if len(content) > svp.MAX_FEED_BYTES:
        raise HTTPException(status_code=413, detail="Datei zu groß (max. 10 MB)")

    async def fn(conn: Any) -> Any:
        try:
            return await svp.import_bytes(conn, content, actor=user.email, tenant_id=tenant(), source="upload")
        except svp.SvParameterError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    return money_json(await run(request, fn))


@router.put("/sv-parameters/{year}")
async def update_sv_year(request: Request, year: int, data: SvYearIn, user: CurrentUser) -> Any:
    if not user.can("admin", "write"):
        raise HTTPException(status_code=403, detail="Nur die Geschäftsführung (Admin) darf globale SV-Werte bearbeiten")

    async def fn(conn: Any) -> Any:
        try:
            return await svp.save_year(conn, year, data.model_dump(), actor=user.email, tenant_id=tenant(), source="manual")
        except svp.SvParameterError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    return money_json(await run(request, fn))


@router.get("/insurers")
async def list_insurers(request: Request, _u: CurrentUser, q: str | None = None) -> Any:
    return money_json({"insurers": await run(request, lambda conn: svp.list_insurers(conn, q))})
