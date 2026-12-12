"""API: Bankumsätze und Zahlungsabgleich."""

from __future__ import annotations

import asyncio
import datetime as dt
from decimal import Decimal
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, File, HTTPException, Request, Response, UploadFile
from fastapi.encoders import jsonable_encoder
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field

from app.api.core_routes import run, tenant
from app.auth.deps import CurrentUser
from app.core.config import get_settings
from app.services import bank as bk
from app.services import open_banking as ob
from app.services import receivables as rv
from app.services.invoices import today_berlin
from app.services.ledger_client import to_ledger_payload

router = APIRouter(prefix="/api/bank", tags=["bank"])
MAX_CSV = 5 * 1024 * 1024


def _guard(fn: Any) -> Any:
    async def wrapped(conn: Any) -> Any:
        try:
            return await fn(conn)
        except bk.BankError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except rv.ReceivableStateError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except rv.ReceivableError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    return wrapped


@router.get("/transactions")
async def transactions(request: Request, _u: CurrentUser) -> Any:
    from app.services import settings_store

    async def fn(conn: Any) -> Any:
        await settings_store.ensure_fresh(conn, get_settings().tenant_id)
        return await bk.suggestions(conn, tenant(), today_berlin())

    data = await run(request, fn)
    data["fints_ready"] = bool(get_settings().fints_product_id)
    return jsonable_encoder(to_ledger_payload(data))


@router.post("/import")
async def import_csv(request: Request, user: CurrentUser, file: Annotated[UploadFile, File()]) -> Any:
    content = await file.read(MAX_CSV + 1)
    if len(content) > MAX_CSV:
        raise HTTPException(status_code=413, detail="Datei zu groß (max. 5 MB)")
    # CAMT.053 (XML), MT940 oder CSV – Format wird erkannt
    ledger = request.app.state.ledger

    async def fn(conn: Any) -> Any:
        from app.services import finance
        from app.services.bank_formats import camt_closing_balances, parse_any

        stats: dict[str, Any] = dict(await bk.store(conn, tenant(), parse_any(content, file.filename or ""), "file", user.email))
        for b in camt_closing_balances(content) if content.lstrip()[:5] in (b"<?xml", b"<Docu") else []:
            await finance.record_balance(conn, tenant(), b["balance_on"], b["amount"], "camt", user.email, b["iban"])
            stats["balance"] = str(b["amount"])
        stats["auto_matched"] = await bk.auto_match(conn, ledger, tenant(), user.email, today_berlin())
        return stats
    return await run(request, _guard(fn))


class MatchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    invoice_id: UUID


class IgnoreIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    note: str | None = Field(default=None, max_length=500)


@router.post("/transactions/{tx_id}/match")
async def match(request: Request, tx_id: UUID, data: MatchIn, user: CurrentUser) -> Any:
    ledger = request.app.state.ledger
    return jsonable_encoder(await run(request, _guard(lambda conn: bk.match(conn, ledger, tenant(), tx_id, data.invoice_id, user.email,
                                                                             today_berlin()))))


class MatchReceiptIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    receipt_id: UUID


@router.post("/transactions/{tx_id}/match-receipt", status_code=204)
async def match_receipt(request: Request, tx_id: UUID, data: MatchReceiptIn, user: CurrentUser) -> Response:
    """Abbuchung einer gebuchten Eingangsrechnung zuordnen (Beleg wird als bezahlt markiert)."""
    await run(request, _guard(lambda conn: bk.match_receipt(conn, tenant(), tx_id, data.receipt_id, user.email)))
    return Response(status_code=204)


@router.post("/transactions/{tx_id}/ignore", status_code=204)
async def ignore(request: Request, tx_id: UUID, data: IgnoreIn, user: CurrentUser) -> Response:
    await run(request, _guard(lambda conn: bk.ignore(conn, tenant(), tx_id, data.note, user.email)))
    return Response(status_code=204)


# ───────────────────────── Bankverbindungen & FinTS ─────────────────────────

class ConnectionIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    label: str = Field(min_length=1, max_length=100)
    bank_code: str = Field(pattern=r"^[0-9]{8}$")
    server_url: str = Field(pattern=r"^https://[^\s]+$", max_length=300)
    login_name: str = Field(min_length=1, max_length=100)
    iban: str = Field(pattern=r"^[A-Z]{2}[0-9]{2}[A-Z0-9 ]{10,32}$")


class FintsStartIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pin: str = Field(min_length=1, max_length=100)
    days: int = Field(default=30, ge=1, le=90)


class FintsTanIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=10, max_length=100)
    tan: str = Field(default="", max_length=50)


class SubsemblyConnectIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    label: str = Field(min_length=1, max_length=100)
    iban: str = Field(pattern=r"^[A-Z]{2}[0-9]{2}[A-Z0-9 ]{10,32}$")
    login_name: str | None = Field(default=None, max_length=120)
    token: str | None = Field(default=None, max_length=300)


@router.get("/connections")
async def list_connections(request: Request, _u: CurrentUser) -> Any:
    from sqlalchemy import text

    from app.services import fints_bank, settings_store

    async def fn(conn: Any) -> Any:
        await settings_store.ensure_fresh(conn, get_settings().tenant_id)
        rows = await conn.execute(text(
            "SELECT id, label, kind, provider, aspsp_name, aspsp_country, psu_type, bank_code, server_url, login_name, "
            "iban, consent_valid_until, last_sync_at FROM bank_connections WHERE tenant_id = :t ORDER BY label"),
            {"t": tenant()})
        return {
            "connections": [dict(r) for r in rows.mappings()],
            "expiring": await ob.expiring_consents(conn, tenant()),
        }
    data = await run(request, fn)
    return {
        "connections": jsonable_encoder(data["connections"]),
        "expiring": jsonable_encoder(data["expiring"]),
        "fints_ready": bool(get_settings().fints_product_id),
        "subsembly": fints_bank.subsembly_status(),
        "open_banking": ob.status(),
    }


@router.post("/subsembly/connect", status_code=201)
async def connect_subsembly(request: Request, data: SubsemblyConnectIn, user: CurrentUser) -> Any:
    """Verbindet ein Konto über Subsembly FINTS/Connect (BLZ 92020000, https://banksapi.io/fints)."""
    from sqlalchemy import text

    from app.services import audit, fints_bank, settings_store
    from app.services.archive_sync import encrypt

    async def fn(conn: Any) -> Any:
        await settings_store.ensure_fresh(conn, get_settings().tenant_id)
        s = get_settings()
        login = (data.login_name or s.subsembly_login or "").strip()
        token = (data.token or s.subsembly_token.get_secret_value() or "").strip()
        if not login:
            raise bk.BankError("Bitte Benutzerkennung aus dem FINTS/Connect-Portal angeben (oder in System & Integrationen speichern)")
        if not token:
            raise bk.BankError("Bitte Subsembly FINTS/Connect Token/PIN angeben (oder in System & Integrationen speichern)")
        cred_enc = encrypt({"token": token})
        iban_clean = data.iban.replace(" ", "").upper()
        cid = await conn.scalar(
            text(
                "INSERT INTO bank_connections (tenant_id, label, kind, provider, aspsp_name, aspsp_country, "
                "bank_code, server_url, login_name, iban, credentials_enc, created_by) "
                "VALUES (:t, :l, 'fints_connect', 'subsembly', 'Subsembly FINTS/Connect', 'DE', :bc, :url, :login, :iban, :cred, :by) "
                "RETURNING id"
            ),
            {
                "t": tenant(), "l": data.label, "bc": fints_bank.FINTS_CONNECT_BANK_CODE,
                "url": fints_bank.FINTS_CONNECT_SERVER_URL, "login": login, "iban": iban_clean,
                "cred": cred_enc, "by": user.email,
            },
        )
        await audit.record(
            conn, tenant_id=tenant(), actor=user.email, action="bank.subsembly_connected",
            entity_type="bank_connection", entity_id=cid, after={"label": data.label, "iban": iban_clean},
        )
        return {"id": str(cid), "label": data.label, "provider": "subsembly", "iban": iban_clean}

    return await run(request, _guard(fn))


@router.post("/connections", status_code=201)
async def add_connection(request: Request, data: ConnectionIn, user: CurrentUser) -> Any:
    from sqlalchemy import text

    from app.services.masterdata import ConflictError
    from app.services.webhooks import check_target

    try:
        await check_target(data.server_url)
    except (ValueError, ConflictError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    async def fn(conn: Any) -> Any:
        return await conn.scalar(text(
            "INSERT INTO bank_connections (tenant_id, label, kind, provider, bank_code, server_url, login_name, iban, created_by) "
            "VALUES (:t, :l, 'fints', 'fints', :b, :s, :u, :i, :a) RETURNING id"),
            {"t": tenant(), "l": data.label, "b": data.bank_code, "s": data.server_url, "u": data.login_name,
             "i": data.iban.replace(" ", ""), "a": user.email})
    return {"id": str(await run(request, fn))}


@router.delete("/connections/{connection_id}", status_code=204)
async def delete_connection(request: Request, connection_id: UUID, _u: CurrentUser) -> Response:
    from sqlalchemy import text

    await run(request, lambda conn: conn.execute(text("DELETE FROM bank_connections WHERE tenant_id = :t AND id = :id"),
                                                 {"t": tenant(), "id": connection_id}))
    return Response(status_code=204)


async def _store_fints(request: Request, result: dict[str, Any], connection_id: UUID | None, actor: str) -> Any:
    if result["status"] != "ok":
        return {k: v for k, v in result.items() if k != "rows"}
    ledger = request.app.state.ledger

    async def fn(conn: Any) -> Any:
        from sqlalchemy import text

        stats = await bk.store(conn, tenant(), result["rows"], "fints", actor)
        stats["auto_matched"] = await bk.auto_match(conn, ledger, tenant(), actor, today_berlin())
        if connection_id:
            await conn.execute(
                text("UPDATE bank_connections SET last_sync_at = now() WHERE tenant_id = :t AND id = :id"),
                {"t": tenant(), "id": connection_id},
            )
        return {"status": "ok"} | stats
    return await run(request, _guard(fn))


@router.post("/connections/{connection_id}/fints")
async def fints_start(request: Request, connection_id: UUID, data: FintsStartIn, user: CurrentUser) -> Any:
    from sqlalchemy import text

    from app.services import fints_bank
    from app.services.masterdata import ConflictError
    from app.services.webhooks import check_target

    row = await run(request, lambda conn: conn.execute(text(
        "SELECT bank_code, server_url, login_name, iban FROM bank_connections WHERE tenant_id = :t AND id = :id AND kind = 'fints'"),
        {"t": tenant(), "id": connection_id}))
    rec = row.mappings().one_or_none()
    if rec is None:
        raise HTTPException(status_code=404, detail="Bankverbindung nicht gefunden")
    try:
        await check_target(str(rec["server_url"] or ""))
    except (ValueError, ConflictError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    start, end = fints_bank.default_range(today_berlin(), data.days)
    params = {"bank_code": rec["bank_code"], "server_url": rec["server_url"], "login": rec["login_name"], "iban": rec["iban"],
              "pin": data.pin, "product_id": get_settings().fints_product_id, "start": start, "end": end}
    try:
        result = await asyncio.to_thread(fints_bank.start, params)
    except bk.BankError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if result["status"] == "tan":
        await run(request, lambda conn: fints_bank.store_pending_db(
            conn, token=result["token"], tenant_id=tenant(), user_id=user.id, connection_id=connection_id))
    return await _store_fints(request, result, connection_id, user.email)


@router.post("/fints/tan")
async def fints_tan(request: Request, data: FintsTanIn, user: CurrentUser) -> Any:
    from app.services import fints_bank

    connection_id = await run(request, lambda conn: fints_bank.pop_pending_db(
        conn, token=data.token, tenant_id=tenant(), user_id=user.id))
    if connection_id is None:
        raise HTTPException(status_code=410, detail="TAN-Dialog abgelaufen oder ungültig – bitte Abruf neu starten")
    try:
        result = await asyncio.to_thread(fints_bank.proceed, data.token, data.tan)
    except bk.BankError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if result["status"] == "tan":
        await run(request, lambda conn: fints_bank.store_pending_db(
            conn, token=result["token"], tenant_id=tenant(), user_id=user.id, connection_id=connection_id))
    return await _store_fints(request, result, connection_id, user.email)


# ───────────────────────── Open Banking / PSD2 (N26, Revolut, Wise, …) ─────────────────────────


class OpenBankingConnectIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    aspsp_name: str = Field(min_length=1, max_length=150)
    country: str = Field(default="DE", pattern=r"^[A-Za-z]{2}$")
    psu_type: str = Field(default="business", pattern=r"^(business|personal)$")
    provider: str | None = Field(default=None, pattern=r"^(enable_banking|gocardless)$")


class WiseConnectIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    label: str = Field(default="Wise Geschäftskonto", min_length=1, max_length=100)
    api_token: str = Field(min_length=12, max_length=256)
    currency: str = Field(default="EUR", pattern=r"^[A-Za-z]{3}$")
    iban: str | None = Field(default=None, max_length=42)


class SyncIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    days: int = Field(default=90, ge=1, le=365)


@router.get("/open-banking/status")
async def open_banking_status(_u: CurrentUser) -> Any:
    return ob.status()


@router.get("/open-banking/banks")
async def open_banking_banks(
    _u: CurrentUser, country: str = "DE", q: str | None = None, provider: str | None = None
) -> Any:
    try:
        banks = await ob.list_banks(provider=provider, country=country, query=q)
    except ob.OpenBankingError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"banks": banks, "country": country.upper()}


@router.post("/open-banking/connect")
async def open_banking_connect(request: Request, data: OpenBankingConnectIn, user: CurrentUser) -> Any:
    redirect_url = f"{get_settings().app_origin.rstrip('/')}/api/bank/open-banking/callback"
    try:
        return await ob.start_auth_detached(
            request.app.state.engine, tenant(), user.id, aspsp_name=data.aspsp_name, country=data.country,
            psu_type=data.psu_type, provider=data.provider, redirect_url=redirect_url,
        )
    except bk.BankError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/open-banking/callback")
async def open_banking_callback(
    request: Request,
    user: CurrentUser,
    state: str = "",
    code: str | None = None,
    error: str | None = None,
    error_description: str | None = None,
) -> RedirectResponse:
    from urllib.parse import quote

    origin = get_settings().app_origin.rstrip("/")
    if not user.can("accounting", "write"):
        return RedirectResponse(f"{origin}/buchhaltung?tab=bank&ob_error=Keine+Schreibberechtigung+f%C3%BCr+Buchhaltung", status_code=303)
    if error:
        msg = quote(error_description or error)
        return RedirectResponse(f"{origin}/buchhaltung?tab=bank&ob_error={msg}", status_code=303)
    if not state:
        return RedirectResponse(f"{origin}/buchhaltung?tab=bank&ob_error=Fehlender+Statusparameter", status_code=303)
    try:
        res = await ob.finish_callback_detached(
            request.app.state.engine, state=state, code=code, actor=user.email, user_id=user.id,
        )
        count = len(res.get("connections") or [])
        return RedirectResponse(f"{origin}/buchhaltung?tab=bank&connected={count}", status_code=303)
    except Exception as exc:
        return RedirectResponse(f"{origin}/buchhaltung?tab=bank&ob_error={quote(str(exc)[:180])}", status_code=303)


@router.post("/open-banking/wise", status_code=201)
async def open_banking_wise(request: Request, data: WiseConnectIn, user: CurrentUser) -> Any:
    try:
        res = await ob.connect_wise_detached(
            request.app.state.engine, tenant(), label=data.label, api_token=data.api_token,
            currency=data.currency, iban=data.iban, actor=user.email,
        )
    except bk.BankError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return jsonable_encoder(res)


@router.post("/connections/{connection_id}/sync")
async def sync_open_banking(request: Request, connection_id: UUID, user: CurrentUser, data: SyncIn | None = None) -> Any:
    from sqlalchemy import text

    from app.services import fints_bank, settings_store
    from app.services.masterdata import NotFoundError

    ledger = request.app.state.ledger
    days = data.days if data else 90

    async def _kind(conn: Any) -> str | None:
        await settings_store.ensure_fresh(conn, get_settings().tenant_id)
        val = await conn.scalar(
            text("SELECT kind FROM bank_connections WHERE tenant_id = :t AND id = :id"),
            {"t": tenant(), "id": connection_id},
        )
        return str(val) if val is not None else None

    kind = await run(request, _kind)
    if kind is None:
        raise HTTPException(status_code=404, detail="Bankverbindung nicht gefunden")
    try:
        if kind == "fints_connect":
            res = await fints_bank.sync_fints_connect_detached(
                request.app.state.engine, ledger, tenant(), connection_id, user.email, days=days,
            )
        else:
            res = await ob.sync_connection_detached(
                request.app.state.engine, ledger, tenant(), connection_id, user.email, days=days,
            )
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except bk.BankError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return jsonable_encoder(res)



class BalanceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    balance_on: dt.date
    amount: Decimal


@router.post("/balance", status_code=204)
async def add_balance(request: Request, data: BalanceIn, user: CurrentUser) -> Response:
    from app.services import finance

    if data.balance_on > today_berlin():
        raise HTTPException(status_code=422, detail="Datum liegt in der Zukunft")
    await run(request, lambda conn: finance.record_balance(conn, tenant(), data.balance_on, data.amount.quantize(Decimal("0.01")),
                                                           "manual", user.email))
    return Response(status_code=204)
