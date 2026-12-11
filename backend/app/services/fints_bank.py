"""Onlinebanking über FinTS/HBCI (PIN/TAN) – für Banken ohne eigene API.

Die PIN wird bei jedem Abruf eingegeben und nur für die Dauer eines TAN-Dialogs (max. 5 Minuten) im Arbeitsspeicher
gehalten – nie gespeichert oder protokolliert. Unterstützt werden App-Freigabe (decoupled, z. B. pushTAN) und
manuelle TAN-Eingabe. Für den Produktivbetrieb verlangt die Kreditwirtschaft eine registrierte FinTS-Produkt-ID.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.services.archive_sync import decrypt, encrypt
from app.services.bank import BankError
from app.services.bank_formats import _from_mt940

TTL_SECONDS = 300


@dataclass
class _Pending:
    params: dict[str, Any]
    client_data: bytes
    dialog_data: bytes
    tan_data: bytes
    stage: str            # "init" (Anmeldung) oder "transactions"
    expires: float = field(default_factory=lambda: time.monotonic() + TTL_SECONDS)


_PENDING: dict[str, _Pending] = {}


def _default_factory(params: dict[str, Any], from_data: bytes | None = None) -> Any:
    from fints.client import FinTS3PinTanClient

    return FinTS3PinTanClient(params["bank_code"], params["login"], params["pin"], params["server_url"],
                              product_id=params["product_id"], from_data=from_data)


ClientFactory = Callable[..., Any]


def _purge() -> None:
    now = time.monotonic()
    for k in [k for k, v in _PENDING.items() if v.expires < now]:
        _PENDING.pop(k, None)


def _choose_tan(client: Any) -> None:
    if not client.get_current_tan_mechanism():
        client.fetch_tan_mechanisms()
        mechs = [m for m in client.get_tan_mechanisms() if m != "999"]
        if mechs:
            client.set_tan_mechanism(mechs[0])
    if client.is_tan_media_required() and not client.selected_tan_medium:
        media = client.get_tan_media()
        if media and media[1]:
            client.set_tan_medium(media[1][0])


def _challenge(res: Any) -> dict[str, Any]:
    return {"challenge": getattr(res, "challenge", None) or "Bitte Auftrag freigeben", "decoupled": bool(getattr(res, "decoupled", False)),
            "challenge_html": getattr(res, "challenge_html", None)}


def _fetch(client: Any, params: dict[str, Any]) -> Any:
    accounts = client.get_sepa_accounts()
    if hasattr(accounts, "challenge"):
        return accounts
    account = next((a for a in accounts if a.iban.replace(" ", "") == params["iban"].replace(" ", "")), None)
    if account is None:
        raise BankError("Konto mit dieser IBAN wurde in der Bankverbindung nicht gefunden")
    return client.get_transactions(account, params["start"], params["end"])


def _rows(result: Any, iban: str) -> list[dict[str, Any]]:
    return [_from_mt940(t.data, iban, i) for i, t in enumerate(result or [])]


def start(params: dict[str, Any], factory: ClientFactory = _default_factory) -> dict[str, Any]:
    """Startet den Abruf. Ergebnis: ``{"status": "ok", "rows": [...]}`` oder ``{"status": "tan", "token": …, …}``."""
    from fints.client import NeedTANResponse

    _purge()
    if not params.get("product_id"):
        raise BankError("FinTS-Produkt-ID fehlt (FINTS_PRODUCT_ID) – bei der Deutschen Kreditwirtschaft registrieren")
    client = factory(params)
    _choose_tan(client)
    try:
        with client:
            init = getattr(client, "init_tan_response", None)
            res = init if isinstance(init, NeedTANResponse) else _fetch(client, params)
            stage = "init" if isinstance(init, NeedTANResponse) else "transactions"
            if isinstance(res, NeedTANResponse):
                token = secrets.token_urlsafe(24)
                _PENDING[token] = _Pending(params, client.deconstruct(including_private=True), client.pause_dialog(), res.get_data(), stage)
                return {"status": "tan", "token": token} | _challenge(res)
            return {"status": "ok", "rows": _rows(res, params["iban"])}
    except BankError:
        raise
    except Exception as exc:
        raise BankError(f"Bankverbindung fehlgeschlagen: {exc}") from exc


def proceed(token: str, tan: str, factory: ClientFactory = _default_factory) -> dict[str, Any]:
    from fints.client import NeedTANResponse

    _purge()
    pending = _PENDING.pop(token, None)
    if pending is None:
        raise BankError("TAN-Dialog abgelaufen – bitte den Abruf neu starten")
    client = factory(pending.params, from_data=pending.client_data)
    try:
        with client.resume_dialog(pending.dialog_data):
            res = client.send_tan(NeedTANResponse.from_data(pending.tan_data), tan)
            if pending.stage == "init" and not isinstance(res, NeedTANResponse):
                res = _fetch(client, pending.params)
            if isinstance(res, NeedTANResponse):
                new = secrets.token_urlsafe(24)
                _PENDING[new] = _Pending(pending.params, client.deconstruct(including_private=True), client.pause_dialog(), res.get_data(),
                                         "transactions")
                return {"status": "tan", "token": new} | _challenge(res)
            return {"status": "ok", "rows": _rows(res, pending.params["iban"])}
    except BankError:
        raise
    except Exception as exc:
        raise BankError(f"TAN-Freigabe fehlgeschlagen: {exc}") from exc


def _serialize_pending(p: _Pending) -> str:
    params = dict(p.params)
    for k in ("start", "end"):
        if isinstance(params.get(k), dt.date):
            params[k] = params[k].isoformat()
    payload = {
        "params": json.dumps(params),
        "client_data": base64.b64encode(p.client_data).decode("ascii"),
        "dialog_data": base64.b64encode(p.dialog_data).decode("ascii"),
        "tan_data": base64.b64encode(p.tan_data).decode("ascii"),
        "stage": p.stage,
    }
    return encrypt(payload)


def _deserialize_pending(enc: str) -> _Pending:
    raw = decrypt(enc)
    params = dict(json.loads(raw["params"]))
    for k in ("start", "end"):
        if isinstance(params.get(k), str):
            params[k] = dt.date.fromisoformat(params[k])
    return _Pending(
        params=params,
        client_data=base64.b64decode(raw["client_data"]),
        dialog_data=base64.b64decode(raw["dialog_data"]),
        tan_data=base64.b64decode(raw["tan_data"]),
        stage=str(raw["stage"]),
    )


async def store_pending_db(
    conn: AsyncConnection, *, token: str, tenant_id: UUID, user_id: UUID, connection_id: UUID
) -> None:
    """Verschiebt einen laufenden TAN-Dialog verschlüsselt in PostgreSQL (damit Multi-Worker funktioniert)."""
    pending = _PENDING.pop(token, None)
    if pending is None:
        return
    await conn.execute(text("DELETE FROM fints_pending_dialogs WHERE expires_at < now()"))
    exp = dt.datetime.now(dt.UTC) + dt.timedelta(seconds=TTL_SECONDS)
    await conn.execute(
        text(
            "INSERT INTO fints_pending_dialogs (token, tenant_id, user_id, connection_id, payload_enc, expires_at) "
            "VALUES (:tok, :t, :u, :cid, :enc, :exp)"
        ),
        {"tok": token, "t": tenant_id, "u": user_id, "cid": connection_id, "enc": _serialize_pending(pending), "exp": exp},
    )


async def pop_pending_db(
    conn: AsyncConnection, *, token: str, tenant_id: UUID, user_id: UUID
) -> UUID | None:
    """Lädt einen verschlüsselten TAN-Dialog aus PostgreSQL in den Prozess-Speicher und gibt die connection_id zurück."""
    row = (
        await conn.execute(
            text(
                "DELETE FROM fints_pending_dialogs WHERE token = :tok AND tenant_id = :t AND user_id = :u "
                "AND expires_at > now() RETURNING connection_id, payload_enc"
            ),
            {"tok": token, "t": tenant_id, "u": user_id},
        )
    ).mappings().one_or_none()
    if row is None:
        return None
    _PENDING[token] = _deserialize_pending(str(row["payload_enc"]))
    return UUID(str(row["connection_id"]))


def default_range(today: dt.date, days: int = 30) -> tuple[dt.date, dt.date]:
    return today - dt.timedelta(days=days), today


