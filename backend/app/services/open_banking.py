"""Open Banking / PSD2-Anbindung für Banken ohne FinTS (z. B. N26, Revolut, Wise, Qonto, Vivid & 2.500+ EU-Banken).

Unterstützte Wege (alle parallel zu FinTS und Datei-Import nutzbar):
1. Enable Banking (https://api.enablebanking.com) – lizenzierter PSD2-AISP (XS2A / Berlin Group) mit RS256-JWT,
   kostenlosem Kontingent für den Eigenbetrieb und Abdeckung für N26, Revolut, Qonto, Vivid, Sparkassen, Volksbanken u. v. m.
2. GoCardless Bank Account Data (ehem. Nordigen) – für bestehende Konten weiter voll unterstützt.
3. Wise Direkt-API – Read-Only API-Token direkt im Wise-Geschäftskonto, ohne 90-Tage-Consent-Ablauf.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import logging
import secrets
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from uuid import UUID

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.config import get_settings
from app.services import audit
from app.services import bank as bk
from app.services.archive_sync import decrypt, encrypt
from app.services.invoices import today_berlin
from app.services.masterdata import NotFoundError

log = logging.getLogger("openemployed.open_banking")
D = Decimal

ENABLE_BANKING_API = "https://api.enablebanking.com"
GOCARDLESS_API = "https://bankaccountdata.gocardless.com/api/v2"
WISE_API = "https://api.transferwise.com"
TIMEOUT = 25.0
STATE_TTL_MINUTES = 20

# Empfohlene Banken ohne FinTS (für Schnellauswahl im Dialog)
POPULAR_NO_FINTS_BANKS: list[dict[str, str]] = [
    {"name": "N26", "country": "DE", "hint": "PSD2 (Enable Banking / GoCardless) oder CSV-Export"},
    {"name": "Revolut", "country": "DE", "hint": "PSD2 (Enable Banking / GoCardless)"},
    {"name": "Qonto", "country": "DE", "hint": "PSD2 (Enable Banking / GoCardless)"},
    {"name": "Wise", "country": "DE", "hint": "Direktes Read-Only API-Token oder PSD2"},
    {"name": "Vivid Money", "country": "DE", "hint": "PSD2 (Enable Banking / GoCardless)"},
    {"name": "Kontist", "country": "DE", "hint": "PSD2 (Enable Banking / GoCardless)"},
    {"name": "Penta / Qonto", "country": "DE", "hint": "PSD2 (Enable Banking / GoCardless)"},
    {"name": "Holvi", "country": "DE", "hint": "PSD2 (Enable Banking / GoCardless)"},
    {"name": "Finom", "country": "DE", "hint": "PSD2 (Enable Banking / GoCardless)"},
]


class OpenBankingError(bk.BankError):
    """Fehler bei der Kommunikation mit einem Open-Banking-Anbieter."""


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _load_pem(key_or_path: str) -> bytes:
    raw = key_or_path.strip()
    if not raw:
        raise OpenBankingError("Enable-Banking Private Key fehlt (ENABLE_BANKING_PRIVATE_KEY)")
    if "BEGIN" in raw:
        return raw.replace("\\n", "\n").encode("utf-8")
    p = Path(raw)
    if p.is_file():
        return p.read_bytes()
    raise OpenBankingError("Enable-Banking Private Key weder als PEM noch als gültiger Dateipfad gefunden")


def build_enable_banking_jwt(app_id: str, private_key_pem: bytes, *, now: int | None = None, ttl: int = 300) -> str:
    """Erstellt ein kurzlebiges RS256-JWT gemäß Enable-Banking-Spezifikation (kid = app_id)."""
    if not app_id.strip():
        raise OpenBankingError("ENABLE_BANKING_APP_ID fehlt")
    ts = int(now if now is not None else dt.datetime.now(dt.UTC).timestamp())
    header = {"typ": "JWT", "alg": "RS256", "kid": app_id.strip()}
    payload = {"iss": "enablebanking.com", "aud": "api.enablebanking.com", "iat": ts, "exp": ts + ttl}
    signing_input = (
        f"{_b64url(json.dumps(header, separators=(',', ':')).encode())}."
        f"{_b64url(json.dumps(payload, separators=(',', ':')).encode())}"
    ).encode("ascii")
    try:
        key = serialization.load_pem_private_key(private_key_pem, password=None)
    except Exception as exc:
        raise OpenBankingError(f"Enable-Banking Private Key ungültig: {exc}") from exc
    if not isinstance(key, rsa.RSAPrivateKey):
        raise OpenBankingError("Enable-Banking erfordert einen RSA-Privatschlüssel (RS256)")
    sig = key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
    return f"{signing_input.decode('ascii')}.{_b64url(sig)}"


def status() -> dict[str, Any]:
    """Konfigurationsstatus aller angebundenen Open-Banking-Wege."""
    s = get_settings()
    eb = bool(s.enable_banking_app_id and s.enable_banking_private_key.get_secret_value())
    gc = bool(s.gocardless_secret_id and s.gocardless_secret_key.get_secret_value())
    fints = bool(s.fints_product_id)
    default_provider = "enable_banking" if eb else ("gocardless" if gc else None)
    return {
        "enable_banking": eb,
        "gocardless": gc,
        "wise": True,  # direkt per Read-Only API-Token je Verbindung einrichtbar
        "fints": fints,
        "psd2_ready": eb or gc,
        "default_provider": default_provider,
        "popular_banks": POPULAR_NO_FINTS_BANKS,
    }


def _ext_id(*parts: Any) -> str:
    return hashlib.sha256("|".join(str(p or "") for p in parts).encode("utf-8")).hexdigest()[:40]


def _dec(val: Any) -> Decimal:
    try:
        return D(str(val)).quantize(D("0.01"))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise OpenBankingError(f"Ungültiger Betrag vom Bankanbieter: {val!r}") from exc


def _parse_iso_date(val: str | None) -> dt.date | None:
    if not val:
        return None
    try:
        return dt.date.fromisoformat(str(val)[:10])
    except ValueError:
        return None


# ───────────────────────── Transaktions-Mapping (rein, unit-testbar) ─────────────────────────


def map_enable_banking_tx(tx: dict[str, Any], account_iban: str | None, index: int = 0) -> dict[str, Any] | None:
    """Übersetzt eine Enable-Banking-Transaktion ins einheitliche Format für bank.store()."""
    if tx.get("status") not in (None, "BOOK", "Booked", "booked"):
        return None  # vorgemerkte (PDNG) Umsätze noch nicht als gebucht übernehmen
    amt_obj = tx.get("transaction_amount") or {}
    amount = _dec(amt_obj.get("amount", "0"))
    indicator = str(tx.get("credit_debit_indicator") or "").upper()
    if (indicator == "DBIT" and amount > 0) or (indicator == "CRDT" and amount < 0):
        amount = -amount
    booked = _parse_iso_date(tx.get("booking_date") or tx.get("value_date") or tx.get("transaction_date"))
    if booked is None:
        return None
    is_credit = amount > 0
    party_obj = (tx.get("debtor") if is_credit else tx.get("creditor")) or {}
    acct_obj = (tx.get("debtor_account") if is_credit else tx.get("creditor_account")) or {}
    counterparty = str(party_obj.get("name") or "").strip() or None
    counterparty_iban = str(acct_obj.get("iban") or "").replace(" ", "").upper() or None
    rem = tx.get("remittance_information")
    ref = " ".join(str(x).strip() for x in rem if x).strip() if isinstance(rem, list) else str(rem or tx.get("note") or "").strip()
    ext = (
        str(tx.get("entry_reference") or "").strip()
        or str(tx.get("transaction_id") or "").strip()
        or _ext_id("eb", account_iban, booked, amount, counterparty, ref, index)
    )
    return {
        "external_id": ext[:200],
        "booked_on": booked,
        "amount": amount,
        "counterparty": counterparty[:200] if counterparty else None,
        "counterparty_iban": counterparty_iban[:34] if counterparty_iban else None,
        "reference": ref[:500] or None,
        "account_iban": account_iban,
    }


def map_gocardless_tx(tx: dict[str, Any], account_iban: str | None, index: int = 0) -> dict[str, Any] | None:
    """Übersetzt eine GoCardless-Bank-Account-Data-Transaktion (booked) für bank.store()."""
    amt_obj = tx.get("transactionAmount") or {}
    amount = _dec(amt_obj.get("amount", "0"))
    booked = _parse_iso_date(tx.get("bookingDate") or tx.get("valueDate"))
    if booked is None:
        return None
    is_credit = amount > 0
    counterparty = str((tx.get("debtorName") if is_credit else tx.get("creditorName")) or "").strip() or None
    acct_obj = (tx.get("debtorAccount") if is_credit else tx.get("creditorAccount")) or {}
    counterparty_iban = str(acct_obj.get("iban") or "").replace(" ", "").upper() or None
    rem_arr = tx.get("remittanceInformationUnstructuredArray")
    if isinstance(rem_arr, list) and rem_arr:
        ref = " ".join(str(x).strip() for x in rem_arr if x).strip()
    else:
        ref = str(tx.get("remittanceInformationUnstructured") or tx.get("additionalInformation") or "").strip()
    ext = (
        str(tx.get("internalTransactionId") or tx.get("transactionId") or tx.get("entryReference") or "").strip()
        or _ext_id("gc", account_iban, booked, amount, counterparty, ref, index)
    )
    return {
        "external_id": ext[:200],
        "booked_on": booked,
        "amount": amount,
        "counterparty": counterparty[:200] if counterparty else None,
        "counterparty_iban": counterparty_iban[:34] if counterparty_iban else None,
        "reference": ref[:500] or None,
        "account_iban": account_iban,
    }


def map_wise_tx(tx: dict[str, Any], account_iban: str | None, index: int = 0) -> dict[str, Any] | None:
    """Übersetzt eine Wise-Statement-Transaktion ins einheitliche Format für bank.store()."""
    amt_obj = tx.get("amount") or {}
    amount = _dec(amt_obj.get("value", "0"))
    if str(tx.get("type") or "").upper() == "DEBIT" and amount > 0:
        amount = -amount
    booked = _parse_iso_date(tx.get("date"))
    if booked is None:
        return None
    details = tx.get("details") or {}
    counterparty = str(
        details.get("senderName")
        or details.get("recipient", {}).get("name")
        or details.get("merchant", {}).get("name")
        or details.get("description")
        or ""
    ).strip() or None
    counterparty_iban = str(details.get("senderAccount") or details.get("recipient", {}).get("accountNumber") or "").replace(" ", "")
    if len(counterparty_iban) < 15 or not counterparty_iban[:2].isalpha():
        counterparty_iban = ""
    ref = str(details.get("paymentReference") or details.get("description") or "").strip()
    ext = str(tx.get("referenceNumber") or "").strip() or _ext_id("wise", account_iban, booked, amount, counterparty, ref, index)
    return {
        "external_id": ext[:200],
        "booked_on": booked,
        "amount": amount,
        "counterparty": counterparty[:200] if counterparty else None,
        "counterparty_iban": counterparty_iban.upper()[:34] or None,
        "reference": ref[:500] or None,
        "account_iban": account_iban,
    }


# ───────────────────────── Enable Banking HTTP-Client ─────────────────────────


def _eb_headers() -> dict[str, str]:
    s = get_settings()
    token = build_enable_banking_jwt(s.enable_banking_app_id, _load_pem(s.enable_banking_private_key.get_secret_value()))
    return {"Authorization": f"Bearer {token}", "Accept": "application/json", "Content-Type": "application/json"}


async def _eb_list_banks(country: str = "DE", query: str | None = None) -> list[dict[str, Any]]:
    async with httpx.AsyncClient(base_url=ENABLE_BANKING_API, timeout=TIMEOUT, follow_redirects=False) as client:
        resp = await client.get("/aspsps", params={"country": country.upper()}, headers=_eb_headers())
    if resp.status_code >= 400:
        raise OpenBankingError(f"Enable Banking Bankenliste fehlgeschlagen ({resp.status_code}): {resp.text[:200]}")
    aspsps = resp.json().get("aspsps") or []
    q = (query or "").strip().lower()
    out = []
    for a in aspsps:
        name = str(a.get("name") or "")
        if q and q not in name.lower() and q not in str(a.get("bic") or "").lower():
            continue
        out.append({
            "id": name,
            "name": name,
            "country": a.get("country") or country.upper(),
            "bic": a.get("bic"),
            "logo": a.get("logo"),
            "psu_types": a.get("psu_types") or ["business", "personal"],
            "max_consent_days": int((a.get("maximum_consent_validity") or 7776000) // 86400),
            "provider": "enable_banking",
        })
    out.sort(key=lambda x: x["name"].lower())
    return out[:100]


async def _eb_start_auth(
    *, aspsp_name: str, country: str, psu_type: str, state: str, redirect_url: str, consent_days: int = 90
) -> str:
    valid_until = (dt.datetime.now(dt.UTC) + dt.timedelta(days=min(max(consent_days, 1), 180))).strftime("%Y-%m-%dT%H:%M:%SZ")
    body = {
        "access": {"valid_until": valid_until},
        "aspsp": {"name": aspsp_name, "country": country.upper()},
        "state": state,
        "redirect_url": redirect_url,
        "psu_type": psu_type,
    }
    async with httpx.AsyncClient(base_url=ENABLE_BANKING_API, timeout=TIMEOUT, follow_redirects=False) as client:
        resp = await client.post("/auth", json=body, headers=_eb_headers())
    if resp.status_code >= 400:
        raise OpenBankingError(f"Enable Banking Autorisierung fehlgeschlagen ({resp.status_code}): {resp.text[:250]}")
    url = str(resp.json().get("url") or "")
    if not url.startswith("https://"):
        raise OpenBankingError("Ungültige Weiterleitungs-URL von Enable Banking erhalten")
    return url


async def _eb_create_session(code: str) -> dict[str, Any]:
    async with httpx.AsyncClient(base_url=ENABLE_BANKING_API, timeout=TIMEOUT, follow_redirects=False) as client:
        resp = await client.post("/sessions", json={"code": code}, headers=_eb_headers())
    if resp.status_code >= 400:
        raise OpenBankingError(f"Enable Banking Session-Abruf fehlgeschlagen ({resp.status_code}): {resp.text[:250]}")
    return dict(resp.json())


async def _eb_sync_account(
    account_uid: str, account_iban: str | None, *, date_from: dt.date, date_to: dt.date
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    headers = _eb_headers()
    rows: list[dict[str, Any]] = []
    continuation: str | None = None
    async with httpx.AsyncClient(base_url=ENABLE_BANKING_API, timeout=TIMEOUT, follow_redirects=False) as client:
        for _ in range(25):  # Sicherheitslimit gegen Endlosschleifen
            params: dict[str, str] = {"date_from": date_from.isoformat(), "date_to": date_to.isoformat()}
            if continuation:
                params["continuation_key"] = continuation
            resp = await client.get(f"/accounts/{account_uid}/transactions", params=params, headers=headers)
            if resp.status_code in (401, 403):
                raise OpenBankingError("PSD2-Freigabe abgelaufen oder widerrufen – bitte Bankverbindung neu autorisieren")
            if resp.status_code >= 400:
                raise OpenBankingError(f"Enable Banking Umsatzabruf fehlgeschlagen ({resp.status_code}): {resp.text[:200]}")
            data = resp.json()
            for i, tx in enumerate(data.get("transactions") or []):
                mapped = map_enable_banking_tx(tx, account_iban, len(rows) + i)
                if mapped is not None:
                    rows.append(mapped)
            continuation = data.get("continuation_key")
            if not continuation:
                break
        balance: dict[str, Any] | None = None
        try:
            bresp = await client.get(f"/accounts/{account_uid}/balances", headers=headers)
            if bresp.status_code < 400:
                bals = bresp.json().get("balances") or []
                chosen = next((b for b in bals if b.get("balance_type") in ("CLBD", "ITBD", "XPCD")), bals[0] if bals else None)
                if chosen and chosen.get("balance_amount"):
                    amt = _dec(chosen["balance_amount"].get("amount", "0"))
                    day = _parse_iso_date(chosen.get("reference_date")) or date_to
                    balance = {"balance_on": day, "amount": amt, "iban": account_iban}
        except Exception:
            log.debug("Kontostand bei Enable Banking nicht verfügbar", exc_info=True)
    return rows, balance


# ───────────────────────── GoCardless Bank Account Data HTTP-Client ─────────────────────────


async def _gc_token() -> str:
    s = get_settings()
    if not (s.gocardless_secret_id and s.gocardless_secret_key.get_secret_value()):
        raise OpenBankingError("GoCardless-Zugangsdaten fehlen (GOCARDLESS_SECRET_ID / GOCARDLESS_SECRET_KEY)")
    async with httpx.AsyncClient(base_url=GOCARDLESS_API, timeout=TIMEOUT, follow_redirects=False) as client:
        resp = await client.post(
            "/token/new/",
            json={"secret_id": s.gocardless_secret_id, "secret_key": s.gocardless_secret_key.get_secret_value()},
        )
    if resp.status_code >= 400:
        raise OpenBankingError(f"GoCardless-Anmeldung fehlgeschlagen ({resp.status_code})")
    return str(resp.json()["access"])


async def _gc_list_banks(country: str = "DE", query: str | None = None) -> list[dict[str, Any]]:
    token = await _gc_token()
    async with httpx.AsyncClient(base_url=GOCARDLESS_API, timeout=TIMEOUT, follow_redirects=False) as client:
        resp = await client.get(
            "/institutions/", params={"country": country.lower()}, headers={"Authorization": f"Bearer {token}"}
        )
    if resp.status_code >= 400:
        raise OpenBankingError(f"GoCardless Bankenliste fehlgeschlagen ({resp.status_code})")
    q = (query or "").strip().lower()
    out = []
    for inst in resp.json() or []:
        name = str(inst.get("name") or "")
        if q and q not in name.lower() and q not in str(inst.get("bic") or "").lower():
            continue
        out.append({
            "id": str(inst.get("id") or ""),
            "name": name,
            "country": country.upper(),
            "bic": inst.get("bic"),
            "logo": inst.get("logo"),
            "psu_types": ["business", "personal"],
            "max_consent_days": int(inst.get("max_access_valid_for_days") or 90),
            "provider": "gocardless",
        })
    out.sort(key=lambda x: x["name"].lower())
    return out[:100]


async def _gc_start_auth(*, institution_id: str, state: str, redirect_url: str) -> tuple[str, str]:
    token = await _gc_token()
    sep = "&" if "?" in redirect_url else "?"
    callback = f"{redirect_url}{sep}{urlencode({'state': state})}"
    async with httpx.AsyncClient(base_url=GOCARDLESS_API, timeout=TIMEOUT, follow_redirects=False) as client:
        resp = await client.post(
            "/requisitions/",
            json={"redirect": callback, "institution_id": institution_id, "reference": state, "user_language": "DE"},
            headers={"Authorization": f"Bearer {token}"},
        )
    if resp.status_code >= 400:
        raise OpenBankingError(f"GoCardless Autorisierung fehlgeschlagen ({resp.status_code}): {resp.text[:200]}")
    data = resp.json()
    return str(data["link"]), str(data["id"])


async def _gc_fetch_requisition(requisition_id: str) -> tuple[list[dict[str, Any]], dt.datetime]:
    token = await _gc_token()
    headers = {"Authorization": f"Bearer {token}"}
    accounts: list[dict[str, Any]] = []
    async with httpx.AsyncClient(base_url=GOCARDLESS_API, timeout=TIMEOUT, follow_redirects=False) as client:
        req = await client.get(f"/requisitions/{requisition_id}/", headers=headers)
        if req.status_code >= 400:
            raise OpenBankingError(f"GoCardless Requisition nicht abrufbar ({req.status_code})")
        acc_ids = req.json().get("accounts") or []
        for aid in acc_ids:
            meta = await client.get(f"/accounts/{aid}/", headers=headers)
            m = meta.json() if meta.status_code < 400 else {}
            accounts.append({"uid": str(aid), "iban": m.get("iban"), "name": m.get("owner_name") or m.get("iban") or str(aid)})
    return accounts, dt.datetime.now(dt.UTC) + dt.timedelta(days=90)


async def _gc_sync_account(
    account_id: str, account_iban: str | None, *, date_from: dt.date, date_to: dt.date
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    token = await _gc_token()
    headers = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(base_url=GOCARDLESS_API, timeout=TIMEOUT, follow_redirects=False) as client:
        resp = await client.get(
            f"/accounts/{account_id}/transactions/",
            params={"date_from": date_from.isoformat(), "date_to": date_to.isoformat()},
            headers=headers,
        )
        if resp.status_code in (401, 403):
            raise OpenBankingError("GoCardless-Freigabe abgelaufen – bitte Bankverbindung neu autorisieren")
        if resp.status_code >= 400:
            raise OpenBankingError(f"GoCardless Umsatzabruf fehlgeschlagen ({resp.status_code})")
        booked = (resp.json().get("transactions") or {}).get("booked") or []
        rows = [m for i, tx in enumerate(booked) if (m := map_gocardless_tx(tx, account_iban, i)) is not None]
        balance: dict[str, Any] | None = None
        try:
            bresp = await client.get(f"/accounts/{account_id}/balances/", headers=headers)
            if bresp.status_code < 400:
                bals = bresp.json().get("balances") or []
                if bals and bals[0].get("balanceAmount"):
                    amt = _dec(bals[0]["balanceAmount"].get("amount", "0"))
                    day = _parse_iso_date(bals[0].get("referenceDate")) or date_to
                    balance = {"balance_on": day, "amount": amt, "iban": account_iban}
        except Exception:
            log.debug("Kontostand bei GoCardless nicht verfügbar", exc_info=True)
    return rows, balance


# ───────────────────────── Wise Direkt-API ─────────────────────────


async def connect_wise(
    conn: AsyncConnection,
    tenant_id: UUID,
    *,
    label: str,
    api_token: str,
    currency: str = "EUR",
    iban: str | None = None,
    actor: str,
) -> dict[str, Any]:
    """Verbindet ein Wise-Geschäftskonto über ein Read-Only API-Token (kein 90-Tage-Consent-Ablauf)."""
    token = api_token.strip()
    if len(token) < 12:
        raise OpenBankingError("Wise API-Token ungültig")
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    async with httpx.AsyncClient(base_url=WISE_API, timeout=TIMEOUT, follow_redirects=False) as client:
        presp = await client.get("/v2/profiles", headers=headers)
        if presp.status_code in (401, 403):
            raise OpenBankingError("Wise API-Token wurde abgelehnt – bitte Read-Only-Token prüfen")
        if presp.status_code >= 400:
            raise OpenBankingError(f"Wise-Profilabruf fehlgeschlagen ({presp.status_code})")
        profiles = presp.json() or []
        if not profiles:
            raise OpenBankingError("Kein Wise-Profil für dieses Token gefunden")
        profile = next((p for p in profiles if str(p.get("type")).upper() == "BUSINESS"), profiles[0])
        profile_id = str(profile["id"])
        bresp = await client.get(f"/v4/profiles/{profile_id}/balances", params={"types": "STANDARD"}, headers=headers)
        if bresp.status_code >= 400:
            raise OpenBankingError(f"Wise-Kontenabruf fehlgeschlagen ({bresp.status_code})")
        balances = bresp.json() or []
        bal = next((b for b in balances if str(b.get("currency", "")).upper() == currency.upper()), None)
        if bal is None:
            raise OpenBankingError(f"Kein Wise-Guthaben in Währung {currency.upper()} gefunden")
        balance_id = str(bal["id"])
        detected_iban = (iban or "").replace(" ", "").upper() or None
        if not detected_iban:
            for detail in bal.get("bankDetails") or []:
                for acc in detail.get("accountDetails") or []:
                    if str(acc.get("type", "")).upper() == "IBAN" and acc.get("value"):
                        detected_iban = str(acc["value"]).replace(" ", "").upper()
                        break

    ext_account = f"{profile_id}:{balance_id}:{currency.upper()}"
    cred_enc = encrypt({"api_token": token, "profile_id": profile_id, "balance_id": balance_id, "currency": currency.upper()})
    cid = await conn.scalar(
        text(
            "INSERT INTO bank_connections (tenant_id, label, kind, provider, aspsp_name, aspsp_country, iban, "
            "external_account_id, credentials_enc, created_by) "
            "VALUES (:t, :l, 'wise', 'wise', 'Wise', 'BE', :iban, :ext, :cred, :by) RETURNING id"
        ),
        {"t": tenant_id, "l": label[:100], "iban": detected_iban, "ext": ext_account, "cred": cred_enc, "by": actor},
    )
    await audit.record(
        conn, tenant_id=tenant_id, actor=actor, action="bank.open_banking_connected", entity_type="bank_connection",
        entity_id=cid, after={"provider": "wise", "label": label, "currency": currency.upper()},
    )
    return {"id": cid, "label": label, "provider": "wise", "iban": detected_iban}


async def _wise_sync_account(
    creds: dict[str, Any], account_iban: str | None, *, date_from: dt.date, date_to: dt.date
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    headers = {"Authorization": f"Bearer {creds['api_token']}", "Accept": "application/json"}
    profile_id = creds["profile_id"]
    balance_id = creds["balance_id"]
    currency = creds.get("currency", "EUR")
    params = {
        "currency": currency,
        "intervalStart": f"{date_from.isoformat()}T00:00:00.000Z",
        "intervalEnd": f"{date_to.isoformat()}T23:59:59.999Z",
        "type": "COMPACT",
    }
    async with httpx.AsyncClient(base_url=WISE_API, timeout=TIMEOUT, follow_redirects=False) as client:
        resp = await client.get(
            f"/v1/profiles/{profile_id}/balance-statements/{balance_id}/statement.json",
            params=params,
            headers=headers,
        )
        if resp.status_code in (401, 403):
            raise OpenBankingError("Wise API-Token ungültig oder widerrufen (Hinweis: Wise erfordert ggf. SCA/Read-Only-Freigabe)")
        if resp.status_code >= 400:
            raise OpenBankingError(f"Wise-Umsatzabruf fehlgeschlagen ({resp.status_code}): {resp.text[:200]}")
        data = resp.json()
    rows = [m for i, tx in enumerate(data.get("transactions") or []) if (m := map_wise_tx(tx, account_iban, i)) is not None]
    balance: dict[str, Any] | None = None
    end_bal = data.get("endOfStatementBalance")
    if isinstance(end_bal, dict) and end_bal.get("value") is not None:
        balance = {"balance_on": date_to, "amount": _dec(end_bal["value"]), "iban": account_iban}
    return rows, balance


# ───────────────────────── Öffentliche Service-Funktionen ─────────────────────────


async def list_banks(*, provider: str | None = None, country: str = "DE", query: str | None = None) -> list[dict[str, Any]]:
    st = status()
    prov = provider or st["default_provider"]
    if prov == "enable_banking":
        return await _eb_list_banks(country=country, query=query)
    if prov == "gocardless":
        return await _gc_list_banks(country=country, query=query)
    raise OpenBankingError(
        "Kein PSD2-Anbieter konfiguriert – bitte Enable Banking (ENABLE_BANKING_APP_ID & ENABLE_BANKING_PRIVATE_KEY) "
        "oder GoCardless in den Einstellungen hinterlegen"
    )


async def start_auth(
    conn: AsyncConnection,
    tenant_id: UUID,
    user_id: UUID,
    *,
    aspsp_name: str,
    country: str = "DE",
    psu_type: str = "business",
    provider: str | None = None,
    redirect_url: str,
) -> dict[str, Any]:
    """Startet den PSD2-OAuth-Fluss für eine Bank (z. B. N26) und speichert den CSRF-State in der Datenbank."""
    st = status()
    prov = provider or st["default_provider"]
    if prov not in ("enable_banking", "gocardless"):
        raise OpenBankingError("Kein PSD2-Anbieter (Enable Banking oder GoCardless) eingerichtet")
    await conn.execute(text("DELETE FROM open_banking_states WHERE expires_at < now()"))
    state = secrets.token_urlsafe(32)
    expires_at = dt.datetime.now(dt.UTC) + dt.timedelta(minutes=STATE_TTL_MINUTES)
    requisition_id: str | None = None
    if prov == "enable_banking":
        auth_url = await _eb_start_auth(
            aspsp_name=aspsp_name, country=country, psu_type=psu_type, state=state, redirect_url=redirect_url
        )
    else:
        auth_url, requisition_id = await _gc_start_auth(institution_id=aspsp_name, state=state, redirect_url=redirect_url)
    await conn.execute(
        text(
            "INSERT INTO open_banking_states (state, tenant_id, user_id, provider, aspsp_name, aspsp_country, psu_type, "
            "requisition_id, expires_at) VALUES (:st, :t, :u, :p, :n, :c, :psu, :req, :exp)"
        ),
        {
            "st": state, "t": tenant_id, "u": user_id, "p": prov, "n": aspsp_name[:150],
            "c": country.upper()[:4], "psu": psu_type[:20], "req": requisition_id, "exp": expires_at,
        },
    )
    return {"auth_url": auth_url, "state": state, "provider": prov}


async def finish_callback(
    conn: AsyncConnection,
    *,
    state: str,
    code: str | None,
    actor: str,
    user_id: UUID | None = None,
) -> dict[str, Any]:
    """Verarbeitet den OAuth-Callback nach erfolgreicher Bank-Freigabe und legt die Konten als Bankverbindungen an."""
    user_sql = " AND user_id = :u" if user_id is not None else ""
    params: dict[str, Any] = {"st": state}
    if user_id is not None:
        params["u"] = user_id
    rec = (
        await conn.execute(
            text(
                f"DELETE FROM open_banking_states WHERE state = :st AND expires_at > now(){user_sql} "
                "RETURNING tenant_id, user_id, provider, aspsp_name, aspsp_country, psu_type, requisition_id"
            ),
            params,
        )
    ).mappings().one_or_none()
    if rec is None:
        raise OpenBankingError("Autorisierungs-Sitzung abgelaufen oder ungültig – bitte Bankverbindung erneut starten")

    tenant_id: UUID = rec["tenant_id"]
    prov: str = rec["provider"]
    aspsp_name: str = rec["aspsp_name"]
    country: str = rec["aspsp_country"]
    psu_type: str = rec["psu_type"]

    created: list[dict[str, Any]] = []
    if prov == "enable_banking":
        if not code:
            raise OpenBankingError("Autorisierungscode von Enable Banking fehlt")
        session = await _eb_create_session(code)
        session_id = str(session.get("session_id") or "")
        valid_until_raw = (session.get("access") or {}).get("valid_until")
        valid_until = (
            dt.datetime.fromisoformat(str(valid_until_raw).replace("Z", "+00:00"))
            if valid_until_raw
            else dt.datetime.now(dt.UTC) + dt.timedelta(days=90)
        )
        accounts = session.get("accounts") or []
        if not accounts:
            raise OpenBankingError("Keine Konten in der PSD2-Freigabe enthalten")
        for acc in accounts:
            uid = str(acc.get("uid") or "")
            iban = str((acc.get("account_id") or {}).get("iban") or "").replace(" ", "").upper() or None
            acc_name = str(acc.get("name") or acc.get("product") or "").strip()
            label = f"{aspsp_name} ({acc_name})" if acc_name and acc_name.lower() != aspsp_name.lower() else aspsp_name
            cid = await _upsert_open_banking_connection(
                conn, tenant_id, label=label[:100], provider="enable_banking", aspsp_name=aspsp_name,
                country=country, psu_type=psu_type, iban=iban, external_account_id=uid,
                session_id=session_id, consent_valid_until=valid_until, actor=actor,
            )
            created.append({"id": cid, "label": label[:100], "iban": iban})
    elif prov == "gocardless":
        req_id = rec["requisition_id"]
        if not req_id:
            raise OpenBankingError("GoCardless-Requisition fehlt")
        accounts, valid_until = await _gc_fetch_requisition(req_id)
        if not accounts:
            raise OpenBankingError("Keine Konten in der GoCardless-Freigabe gefunden")
        for acc in accounts:
            iban = str(acc.get("iban") or "").replace(" ", "").upper() or None
            label = f"{aspsp_name} ({iban[-4:]})" if iban else aspsp_name
            cid = await _upsert_open_banking_connection(
                conn, tenant_id, label=label[:100], provider="gocardless", aspsp_name=aspsp_name,
                country=country, psu_type=psu_type, iban=iban, external_account_id=acc["uid"],
                session_id=req_id, consent_valid_until=valid_until, actor=actor,
            )
            created.append({"id": cid, "label": label[:100], "iban": iban})

    await audit.record(
        conn, tenant_id=tenant_id, actor=actor, action="bank.open_banking_connected", entity_type="bank",
        entity_id=None, after={"provider": prov, "aspsp": aspsp_name, "accounts": len(created)},
    )
    return {"tenant_id": tenant_id, "provider": prov, "aspsp_name": aspsp_name, "connections": created}


async def _upsert_open_banking_connection(
    conn: AsyncConnection,
    tenant_id: UUID,
    *,
    label: str,
    provider: str,
    aspsp_name: str,
    country: str,
    psu_type: str,
    iban: str | None,
    external_account_id: str,
    session_id: str,
    consent_valid_until: dt.datetime,
    actor: str,
) -> UUID:
    """Aktualisiert eine bestehende Verbindung (bei Consent-Verlängerung über IBAN) oder legt sie neu an."""
    existing_id = None
    if iban:
        existing_id = await conn.scalar(
            text("SELECT id FROM bank_connections WHERE tenant_id = :t AND kind = :k AND iban = :iban LIMIT 1"),
            {"t": tenant_id, "k": provider, "iban": iban},
        )
    if existing_id is not None:
        await conn.execute(
            text(
                "UPDATE bank_connections SET external_account_id = :ext, session_id = :sid, "
                "consent_valid_until = :exp, aspsp_name = :n, aspsp_country = :c, psu_type = :psu "
                "WHERE id = :id AND tenant_id = :t"
            ),
            {
                "ext": external_account_id, "sid": session_id, "exp": consent_valid_until,
                "n": aspsp_name, "c": country, "psu": psu_type, "id": existing_id, "t": tenant_id,
            },
        )
        return UUID(str(existing_id))
    cid = await conn.scalar(
        text(
            "INSERT INTO bank_connections (tenant_id, label, kind, provider, aspsp_name, aspsp_country, psu_type, iban, "
            "external_account_id, session_id, consent_valid_until, created_by) "
            "VALUES (:t, :l, :k, :k, :n, :c, :psu, :iban, :ext, :sid, :exp, :by) RETURNING id"
        ),
        {
            "t": tenant_id, "l": label, "k": provider, "n": aspsp_name, "c": country, "psu": psu_type,
            "iban": iban, "ext": external_account_id, "sid": session_id, "exp": consent_valid_until, "by": actor,
        },
    )
    return UUID(str(cid))


async def sync_connection(
    conn: AsyncConnection,
    ledger: Any,
    tenant_id: UUID,
    connection_id: UUID,
    actor: str,
    *,
    days: int = 90,
) -> dict[str, Any]:
    """Ruft neue Umsätze + Kontostand für eine Open-Banking-Verbindung ab und führt automatischen Zahlungsabgleich aus."""
    from app.services import finance

    rec = (
        await conn.execute(
            text(
                "SELECT id, label, kind, provider, iban, external_account_id, session_id, consent_valid_until, credentials_enc "
                "FROM bank_connections WHERE tenant_id = :t AND id = :id"
            ),
            {"t": tenant_id, "id": connection_id},
        )
    ).mappings().one_or_none()
    if rec is None:
        raise NotFoundError("Bankverbindung nicht gefunden")
    kind = str(rec["kind"])
    if kind not in ("enable_banking", "gocardless", "wise"):
        raise OpenBankingError("Diese Bankverbindung nutzt kein Open Banking (bitte FinTS-Abruf verwenden)")

    today = today_berlin()
    date_from = today - dt.timedelta(days=min(max(days, 1), 365))
    ext_id = str(rec["external_account_id"] or "")
    iban = rec["iban"]
    if kind == "enable_banking":
        rows, balance = await _eb_sync_account(ext_id, iban, date_from=date_from, date_to=today)
    elif kind == "gocardless":
        rows, balance = await _gc_sync_account(ext_id, iban, date_from=date_from, date_to=today)
    else:
        if not rec["credentials_enc"]:
            raise OpenBankingError("Wise-Zugangsdaten fehlen")
        creds = decrypt(str(rec["credentials_enc"]))
        rows, balance = await _wise_sync_account(creds, iban, date_from=date_from, date_to=today)

    stats: dict[str, Any] = dict(await bk.store(conn, tenant_id, rows, kind, actor))
    if balance is not None:
        await finance.record_balance(conn, tenant_id, balance["balance_on"], balance["amount"], kind, actor, balance["iban"])
        stats["balance"] = str(balance["amount"])
    stats["auto_matched"] = await bk.auto_match(conn, ledger, tenant_id, actor, today)
    await conn.execute(
        text("UPDATE bank_connections SET last_sync_at = now() WHERE tenant_id = :t AND id = :id"),
        {"t": tenant_id, "id": connection_id},
    )
    return {"status": "ok", "connection_id": str(connection_id), "label": rec["label"], "provider": kind} | stats


async def sync_all(conn: AsyncConnection, ledger: Any, tenant_id: UUID, actor: str, *, days: int = 30) -> dict[str, Any]:
    """Synchronisiert alle aktiven Open-Banking-Verbindungen (für den geplanten Hintergrund-Abruf)."""
    rows = (
        await conn.execute(
            text(
                "SELECT id, label FROM bank_connections WHERE tenant_id = :t "
                "AND kind IN ('enable_banking', 'gocardless', 'wise') "
                "AND (consent_valid_until IS NULL OR consent_valid_until > now()) ORDER BY label"
            ),
            {"t": tenant_id},
        )
    ).mappings().all()
    synced = 0
    new_txs = 0
    matched = 0
    errors: list[dict[str, str]] = []
    for r in rows:
        try:
            res = await sync_connection(conn, ledger, tenant_id, r["id"], actor, days=days)
            synced += 1
            new_txs += int(res.get("new") or 0)
            matched += int(res.get("auto_matched") or 0)
        except Exception as exc:
            log.warning("Open-Banking-Sync für %s fehlgeschlagen: %s", r["label"], exc)
            errors.append({"connection": str(r["label"]), "error": str(exc)})
    return {"connections": len(rows), "synced": synced, "new": new_txs, "auto_matched": matched, "errors": errors}


async def start_auth_detached(
    engine: Any,
    tenant_id: UUID,
    user_id: UUID,
    *,
    aspsp_name: str,
    country: str = "DE",
    psu_type: str = "business",
    provider: str | None = None,
    redirect_url: str,
) -> dict[str, Any]:
    """Startet PSD2-OAuth ohne offene DB-Transaktion während des externen HTTP-Aufrufs (B1)."""
    st = status()
    prov = provider or st["default_provider"]
    if prov not in ("enable_banking", "gocardless"):
        raise OpenBankingError("Kein PSD2-Anbieter (Enable Banking oder GoCardless) eingerichtet")
    state = secrets.token_urlsafe(32)
    expires_at = dt.datetime.now(dt.UTC) + dt.timedelta(minutes=STATE_TTL_MINUTES)
    requisition_id: str | None = None
    if prov == "enable_banking":
        auth_url = await _eb_start_auth(
            aspsp_name=aspsp_name, country=country, psu_type=psu_type, state=state, redirect_url=redirect_url
        )
    else:
        auth_url, requisition_id = await _gc_start_auth(institution_id=aspsp_name, state=state, redirect_url=redirect_url)
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM open_banking_states WHERE expires_at < now()"))
        await conn.execute(
            text(
                "INSERT INTO open_banking_states (state, tenant_id, user_id, provider, aspsp_name, aspsp_country, psu_type, "
                "requisition_id, expires_at) VALUES (:st, :t, :u, :p, :n, :c, :psu, :req, :exp)"
            ),
            {
                "st": state, "t": tenant_id, "u": user_id, "p": prov, "n": aspsp_name[:150],
                "c": country.upper()[:4], "psu": psu_type[:20], "req": requisition_id, "exp": expires_at,
            },
        )
    return {"auth_url": auth_url, "state": state, "provider": prov}


async def finish_callback_detached(
    engine: Any,
    *,
    state: str,
    code: str | None,
    actor: str,
    user_id: UUID | None = None,
) -> dict[str, Any]:
    """Verarbeitet den PSD2-Callback mit getrennten kurzen DB-Transaktionen (keine DB-Locks während HTTP-Calls, B1)."""
    user_sql = " AND user_id = :u" if user_id is not None else ""
    params: dict[str, Any] = {"st": state}
    if user_id is not None:
        params["u"] = user_id
    async with engine.begin() as conn:
        rec = (
            await conn.execute(
                text(
                    f"DELETE FROM open_banking_states WHERE state = :st AND expires_at > now(){user_sql} "
                    "RETURNING tenant_id, user_id, provider, aspsp_name, aspsp_country, psu_type, requisition_id"
                ),
                params,
            )
        ).mappings().one_or_none()
    if rec is None:
        raise OpenBankingError("Autorisierungs-Sitzung abgelaufen oder ungültig – bitte Bankverbindung erneut starten")

    tenant_id: UUID = rec["tenant_id"]
    prov: str = rec["provider"]
    aspsp_name: str = rec["aspsp_name"]
    country: str = rec["aspsp_country"]
    psu_type: str = rec["psu_type"]

    to_upsert: list[dict[str, Any]] = []
    if prov == "enable_banking":
        if not code:
            raise OpenBankingError("Autorisierungscode von Enable Banking fehlt")
        session = await _eb_create_session(code)
        session_id = str(session.get("session_id") or "")
        valid_until_raw = (session.get("access") or {}).get("valid_until")
        valid_until = (
            dt.datetime.fromisoformat(str(valid_until_raw).replace("Z", "+00:00"))
            if valid_until_raw
            else dt.datetime.now(dt.UTC) + dt.timedelta(days=90)
        )
        accounts = session.get("accounts") or []
        if not accounts:
            raise OpenBankingError("Keine Konten in der PSD2-Freigabe enthalten")
        for acc in accounts:
            uid = str(acc.get("uid") or "")
            iban = str((acc.get("account_id") or {}).get("iban") or "").replace(" ", "").upper() or None
            acc_name = str(acc.get("name") or acc.get("product") or "").strip()
            label = f"{aspsp_name} ({acc_name})" if acc_name and acc_name.lower() != aspsp_name.lower() else aspsp_name
            to_upsert.append({"label": label[:100], "iban": iban, "uid": uid, "sid": session_id, "exp": valid_until})
    elif prov == "gocardless":
        req_id = rec["requisition_id"]
        if not req_id:
            raise OpenBankingError("GoCardless-Requisition fehlt")
        accounts, valid_until = await _gc_fetch_requisition(req_id)
        if not accounts:
            raise OpenBankingError("Keine Konten in der GoCardless-Freigabe gefunden")
        for acc in accounts:
            iban = str(acc.get("iban") or "").replace(" ", "").upper() or None
            label = f"{aspsp_name} ({iban[-4:]})" if iban else aspsp_name
            to_upsert.append({"label": label[:100], "iban": iban, "uid": acc["uid"], "sid": req_id, "exp": valid_until})

    created: list[dict[str, Any]] = []
    async with engine.begin() as conn:
        for item in to_upsert:
            cid = await _upsert_open_banking_connection(
                conn, tenant_id, label=item["label"], provider=prov, aspsp_name=aspsp_name,
                country=country, psu_type=psu_type, iban=item["iban"], external_account_id=item["uid"],
                session_id=item["sid"], consent_valid_until=item["exp"], actor=actor,
            )
            created.append({"id": cid, "label": item["label"], "iban": item["iban"]})
        await audit.record(
            conn, tenant_id=tenant_id, actor=actor, action="bank.open_banking_connected", entity_type="bank",
            entity_id=None, after={"provider": prov, "aspsp": aspsp_name, "accounts": len(created)},
        )
    return {"tenant_id": tenant_id, "provider": prov, "aspsp_name": aspsp_name, "connections": created}


async def connect_wise_detached(
    engine: Any,
    tenant_id: UUID,
    *,
    label: str,
    api_token: str,
    currency: str = "EUR",
    iban: str | None = None,
    actor: str,
) -> dict[str, Any]:
    """Prüft Wise-API außerhalb einer DB-Transaktion und speichert die Verbindung erst danach (B1)."""
    token = api_token.strip()
    if len(token) < 12:
        raise OpenBankingError("Wise API-Token ungültig")
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    async with httpx.AsyncClient(base_url=WISE_API, timeout=TIMEOUT, follow_redirects=False) as client:
        presp = await client.get("/v2/profiles", headers=headers)
        if presp.status_code in (401, 403):
            raise OpenBankingError("Wise API-Token wurde abgelehnt – bitte Read-Only-Token prüfen")
        if presp.status_code >= 400:
            raise OpenBankingError(f"Wise-Profilabruf fehlgeschlagen ({presp.status_code})")
        profiles = presp.json() or []
        if not profiles:
            raise OpenBankingError("Kein Wise-Profil für dieses Token gefunden")
        profile = next((p for p in profiles if str(p.get("type")).upper() == "BUSINESS"), profiles[0])
        profile_id = str(profile["id"])
        bresp = await client.get(f"/v4/profiles/{profile_id}/balances", params={"types": "STANDARD"}, headers=headers)
        if bresp.status_code >= 400:
            raise OpenBankingError(f"Wise-Kontenabruf fehlgeschlagen ({bresp.status_code})")
        balances = bresp.json() or []
        bal = next((b for b in balances if str(b.get("currency", "")).upper() == currency.upper()), None)
        if bal is None:
            raise OpenBankingError(f"Kein Wise-Guthaben in Währung {currency.upper()} gefunden")
        balance_id = str(bal["id"])
        detected_iban = (iban or "").replace(" ", "").upper() or None
        if not detected_iban:
            for detail in bal.get("bankDetails") or []:
                for acc in detail.get("accountDetails") or []:
                    if str(acc.get("type", "")).upper() == "IBAN" and acc.get("value"):
                        detected_iban = str(acc["value"]).replace(" ", "").upper()
                        break

    ext_account = f"{profile_id}:{balance_id}:{currency.upper()}"
    cred_enc = encrypt({"api_token": token, "profile_id": profile_id, "balance_id": balance_id, "currency": currency.upper()})
    async with engine.begin() as conn:
        cid = await conn.scalar(
            text(
                "INSERT INTO bank_connections (tenant_id, label, kind, provider, aspsp_name, aspsp_country, iban, "
                "external_account_id, credentials_enc, created_by) "
                "VALUES (:t, :l, 'wise', 'wise', 'Wise', 'BE', :iban, :ext, :cred, :by) RETURNING id"
            ),
            {"t": tenant_id, "l": label[:100], "iban": detected_iban, "ext": ext_account, "cred": cred_enc, "by": actor},
        )
        await audit.record(
            conn, tenant_id=tenant_id, actor=actor, action="bank.open_banking_connected", entity_type="bank_connection",
            entity_id=cid, after={"provider": "wise", "label": label, "currency": currency.upper()},
        )
    return {"id": cid, "label": label, "provider": "wise", "iban": detected_iban}


async def sync_connection_detached(
    engine: Any,
    ledger: Any,
    tenant_id: UUID,
    connection_id: UUID,
    actor: str,
    *,
    days: int = 90,
) -> dict[str, Any]:
    """Synchronisiert eine Open-Banking-Verbindung ohne offene DB-Transaktion während des externen API-Abrufs (B1)."""
    from app.services import finance

    async with engine.connect() as conn:
        rec = (
            await conn.execute(
                text(
                    "SELECT id, label, kind, provider, iban, external_account_id, session_id, consent_valid_until, credentials_enc "
                    "FROM bank_connections WHERE tenant_id = :t AND id = :id"
                ),
                {"t": tenant_id, "id": connection_id},
            )
        ).mappings().one_or_none()
    if rec is None:
        raise NotFoundError("Bankverbindung nicht gefunden")
    kind = str(rec["kind"])
    if kind not in ("enable_banking", "gocardless", "wise"):
        raise OpenBankingError("Diese Bankverbindung nutzt kein Open Banking (bitte FinTS-Abruf verwenden)")

    today = today_berlin()
    date_from = today - dt.timedelta(days=min(max(days, 1), 365))
    ext_id = str(rec["external_account_id"] or "")
    iban = rec["iban"]
    if kind == "enable_banking":
        rows, balance = await _eb_sync_account(ext_id, iban, date_from=date_from, date_to=today)
    elif kind == "gocardless":
        rows, balance = await _gc_sync_account(ext_id, iban, date_from=date_from, date_to=today)
    else:
        if not rec["credentials_enc"]:
            raise OpenBankingError("Wise-Zugangsdaten fehlen")
        creds = decrypt(str(rec["credentials_enc"]))
        rows, balance = await _wise_sync_account(creds, iban, date_from=date_from, date_to=today)

    async with engine.begin() as conn:
        stats: dict[str, Any] = dict(await bk.store(conn, tenant_id, rows, kind, actor))
        if balance is not None:
            await finance.record_balance(conn, tenant_id, balance["balance_on"], balance["amount"], kind, actor, balance["iban"])
            stats["balance"] = str(balance["amount"])
        stats["auto_matched"] = await bk.auto_match(conn, ledger, tenant_id, actor, today)
        await conn.execute(
            text("UPDATE bank_connections SET last_sync_at = now() WHERE tenant_id = :t AND id = :id"),
            {"t": tenant_id, "id": connection_id},
        )
    return {"status": "ok", "connection_id": str(connection_id), "label": rec["label"], "provider": kind} | stats


async def sync_all_detached(
    engine: Any, ledger: Any, tenant_id: UUID, actor: str, *, days: int = 30
) -> dict[str, Any]:
    """Synchronisiert alle Open-Banking- und Subsembly-FINTS/Connect-Verbindungen ohne gehaltene DB-Transaktion (B1)."""
    from app.services import fints_bank

    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT id, kind FROM bank_connections "
                    "WHERE tenant_id = :t AND kind IN ('enable_banking', 'gocardless', 'wise', 'fints_connect')"
                ),
                {"t": tenant_id},
            )
        ).mappings().all()
    summary: dict[str, Any] = {"connections": len(rows), "synced": 0, "new": 0, "auto_matched": 0, "errors": []}
    for row in rows:
        cid = row["id"]
        try:
            if row["kind"] == "fints_connect":
                r = await fints_bank.sync_fints_connect_detached(engine, ledger, tenant_id, cid, actor, days=days)
            else:
                r = await sync_connection_detached(engine, ledger, tenant_id, cid, actor, days=days)
            summary["synced"] += 1
            summary["new"] += int(r.get("new", 0))
            summary["auto_matched"] += int(r.get("auto_matched", 0))
        except Exception as exc:
            summary["errors"].append({"connection_id": str(cid), "error": str(exc)})
    return summary


async def expiring_consents(conn: AsyncConnection, tenant_id: UUID, *, within_days: int = 14) -> list[dict[str, Any]]:
    """PSD2-Verbindungen, deren 90-Tage-Freigabe bald abläuft oder bereits abgelaufen ist."""
    cutoff = dt.datetime.now(dt.UTC) + dt.timedelta(days=within_days)
    rows = (
        await conn.execute(
            text(
                "SELECT id, label, kind, aspsp_name, iban, consent_valid_until FROM bank_connections "
                "WHERE tenant_id = :t AND kind IN ('enable_banking', 'gocardless') "
                "AND consent_valid_until IS NOT NULL AND consent_valid_until <= :cut ORDER BY consent_valid_until"
            ),
            {"t": tenant_id, "cut": cutoff},
        )
    ).mappings().all()
    now = dt.datetime.now(dt.UTC)
    return [
        dict(r)
        | {
            "expired": r["consent_valid_until"] <= now,
            "days_left": max(0, (r["consent_valid_until"] - now).days),
        }
        for r in rows
    ]
