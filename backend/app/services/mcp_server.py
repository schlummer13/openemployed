"""Feste MCP-Module (Model Context Protocol, JSON-RPC 2.0 über Streamable HTTP unter POST /api/mcp).

Statt einer eingebauten Ollama-Instanz bietet OpenEmployed feste, kuratierte MCP-Module, die die Geschäftsführung
unter *System & Integrationen → KI & MCP* einzeln im laufenden Betrieb einschalten kann (standardmäßig alle aus).

Sicherheit:
- Authentifizierung über normale OpenEmployed API-Schlüssel (``Authorization: Bearer sl_…``) oder aktive Sitzung.
- Jedes Tool prüft doppelt: (1) ist der MCP-Server & das jeweilige Modul eingeschaltet? (2) besitzt die Rolle des
  Schlüssels/Benutzers das erforderliche Bereichsrecht (RBAC)?
- GoBD-Festschreibung, Storno, Lohnfreigabe und SEPA-Überweisungen sind für MCP grundsätzlich technisch gesperrt.
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ValidationError
from sqlalchemy.ext.asyncio import AsyncConnection

from app.auth.store import User
from app.core.config import get_settings
from app.services.invoices import today_berlin

PROTOCOL_VERSION = "2025-03-26"


@dataclass(frozen=True, slots=True)
class McpModule:
    key: str
    label: str
    description: str
    sensitive: bool = False


MODULES: tuple[McpModule, ...] = (
    McpModule(
        "mcp_invoices",
        "Rechnungen, Kunden & Kalender",
        "Kundenstamm, Ausgangsrechnungen und Termine abfragen; mit Entwurfsrecht auch neue Termine und Rechnungs-Entwürfe anlegen.",
    ),
    McpModule(
        "mcp_receipts",
        "Belege & Lieferanten",
        "Eingangsbelege und Lieferanten inklusive Standardkonten abfragen; mit Entwurfsrecht auch Lieferanten und Beleg-Entwürfe anlegen.",
    ),
    McpModule(
        "mcp_accounting",
        "Buchhaltung, BWA & Bank",
        "Summen- und Saldenliste, BWA (gesamt & pro Standort), Standort-Controlling und Bankumsätze lesen; "
        "mit Entwurfsrecht auch Bankumsätze zuordnen oder ignorieren.",
    ),
    McpModule(
        "mcp_taxes",
        "Steuern, UStVA & EÜR",
        "Jahres-Steuerübersicht, EÜR, Kleinunternehmer-Grenzen (§ 19 UStG) und UStVA-Kennzahlen lesen.",
    ),
    McpModule(
        "mcp_payroll",
        "Lohn & Personal",
        "Mitarbeiterübersicht und aktuelle Sozialversicherungswerte/Krankenkassen lesen (sensible Personaldaten).",
        sensitive=True,
    ),
    McpModule(
        "mcp_handbook",
        "Handbuch & Archiv-Suche",
        "Volltextsuche im eingebauten Handbuch sowie im revisionssicheren GoBD-Dokumentenarchiv.",
    ),
)

ToolHandler = Callable[[AsyncConnection, UUID, User, dict[str, Any]], Awaitable[Any]]


@dataclass(frozen=True, slots=True)
class McpTool:
    name: str
    module: str
    area: str
    level: str  # "read" | "write"
    description: str
    input_schema: dict[str, Any]
    handler: ToolHandler
    write_draft: bool = False


# ───────────────────────── Tool-Handler ─────────────────────────


async def _list_customers(conn: AsyncConnection, tenant_id: UUID, _u: User, args: dict[str, Any]) -> Any:
    from app.services import masterdata as md

    items = await md.list_customers(conn, tenant_id, include_archived=False)
    q = str(args.get("query") or "").strip().lower()
    if q:
        items = [c for c in items if q in str(c.get("display_name") or "").lower() or q in str(c.get("number") or "").lower()]
    lim = max(1, min(int(args.get("limit") or 50), 200))
    return {"total": len(items), "customers": items[:lim]}


async def _list_invoices(conn: AsyncConnection, tenant_id: UUID, _u: User, args: dict[str, Any]) -> Any:
    from app.services import invoices as inv

    rows = await inv.list_invoices(conn, tenant_id)
    status = str(args.get("status") or "").strip()
    if status:
        rows = [r for r in rows if r.get("status") == status]
    lim = max(1, min(int(args.get("limit") or 50), 200))
    return {"total": len(rows), "invoices": rows[:lim]}


async def _list_appointments(conn: AsyncConnection, tenant_id: UUID, _u: User, args: dict[str, Any]) -> Any:
    from app.services import appointments as appt

    df = dt.date.fromisoformat(args["date_from"]) if args.get("date_from") else today_berlin() - dt.timedelta(days=7)
    d_to = dt.date.fromisoformat(args["date_to"]) if args.get("date_to") else today_berlin() + dt.timedelta(days=30)
    lim = max(1, min(int(args.get("limit") or 100), 500))
    items, total = await appt.list_appointments_page(
        conn, tenant_id, date_from=df, date_to=d_to, unbilled_only=bool(args.get("unbilled_only", False)), limit=lim
    )
    return {"total": total, "appointments": items}


async def _create_appointment(conn: AsyncConnection, tenant_id: UUID, user: User, args: dict[str, Any]) -> Any:
    from app.services import appointments as appt
    from app.services.invoices import BERLIN

    starts = dt.datetime.fromisoformat(str(args["starts_at"]))
    ends = dt.datetime.fromisoformat(str(args["ends_at"]))
    if starts.tzinfo is None:
        starts = starts.replace(tzinfo=BERLIN)
    if ends.tzinfo is None:
        ends = ends.replace(tzinfo=BERLIN)
    payload: dict[str, Any] = {
        "title": str(args["title"])[:200],
        "customer_id": UUID(str(args["customer_id"])) if args.get("customer_id") else None,
        "branch_id": UUID(str(args["branch_id"])) if args.get("branch_id") else None,
        "assignee_name": str(args["assignee_name"])[:120] if args.get("assignee_name") else None,
        "location": str(args["location"])[:200] if args.get("location") else None,
        "starts_at": starts,
        "ends_at": ends,
        "status": "scheduled",
        "color": "#2563eb",
        "notes": str(args["notes"])[:4000] if args.get("notes") else None,
        "items": [],
    }
    return await appt.save_appointment(conn, tenant_id, payload, f"mcp:{user.email}")


def _validated[M: BaseModel](model: type[M], args: dict[str, Any], what: str) -> M:
    """Prüft MCP-Argumente mit demselben Schema wie die App-API (strikt, unbekannte Felder werden abgelehnt)."""
    try:
        return model.model_validate(args)
    except ValidationError as exc:
        problems = "; ".join(f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}" for e in exc.errors())
        raise ValueError(f"Ungültige {what} – {problems}") from exc


async def _create_invoice_draft(conn: AsyncConnection, tenant_id: UUID, user: User, args: dict[str, Any]) -> Any:
    """Legt einen Rechnungs-ENTWURF an. Freigabe (Nummernvergabe, Festschreibung) ist nur in der App möglich."""
    from app.api.core_schemas import InvoiceDraftIn
    from app.services import invoices as inv

    data = _validated(InvoiceDraftIn, args, "Rechnungsdaten")
    draft = await inv.create_draft(conn, tenant_id, data, f"mcp:{user.email}")
    return {
        "invoice": draft,
        "hinweis": "Entwurf angelegt. Die Freigabe (Rechnungsnummer, GoBD-Festschreibung) erfolgt ausschließlich in der App.",
    }


async def _list_products(conn: AsyncConnection, tenant_id: UUID, user: User, args: dict[str, Any]) -> Any:
    from app.services import masterdata as md

    query = str(args.get("query") or "").strip().lower()
    rows = [md.product_out(r) for r in await md.list_products(conn, tenant_id, False)]
    if query:
        rows = [r for r in rows if query in str(r["name"]).lower() or query in str(r["sku"]).lower()]
    return rows[: max(1, min(int(args.get("limit") or 50), 200))]


async def _create_customer(conn: AsyncConnection, tenant_id: UUID, user: User, args: dict[str, Any]) -> Any:
    """Legt einen Kunden/Kontakt an. Es wird keine Willkommens-Mail versendet (das passiert nur in der App)."""
    from app.api.core_schemas import CustomerIn
    from app.services import masterdata as md

    data = _validated(CustomerIn, args, "Kundendaten")
    return md.customer_out(await md.create_customer(conn, tenant_id, data, f"mcp:{user.email}"))


async def _create_product(conn: AsyncConnection, tenant_id: UUID, user: User, args: dict[str, Any]) -> Any:
    from app.api.core_schemas import ProductIn
    from app.services import masterdata as md

    data = _validated(ProductIn, args, "Produktdaten")
    return md.product_out(await md.create_product(conn, tenant_id, data, f"mcp:{user.email}"))


async def _update_product(conn: AsyncConnection, tenant_id: UUID, user: User, args: dict[str, Any]) -> Any:
    """Ändert ein bestehendes Produkt (Preis, Name, Steuerfall …), gefunden per id oder sku. Rechnungen bleiben unberührt."""
    from app.api.core_schemas import ProductIn
    from app.services import masterdata as md

    ident = str(args.get("id") or "").strip()
    sku = str(args.get("sku") or "").strip()
    if not ident and not sku:
        raise ValueError("id oder sku des Produkts angeben")
    rows = await md.list_products(conn, tenant_id, True)
    match = next((r for r in rows if (ident and str(r["id"]) == ident) or (not ident and r["sku"] == sku)), None)
    if match is None:
        raise ValueError("Produkt nicht gefunden")
    current = {k: match[k] for k in ("sku", "name", "description", "unit_code", "price", "price_basis", "tax_case", "billing", "active")}
    current["price"] = str(current["price"])
    changes = {k: v for k, v in args.items() if k in current and k != "id" and v is not None}
    if "sku" in changes and not ident:
        changes.pop("sku")  # Artikelnummer dient hier nur zum Finden
    data = _validated(ProductIn, {**current, **changes}, "Produktdaten")
    return md.product_out(await md.update_product(conn, tenant_id, match["id"], data, f"mcp:{user.email}"))


async def _get_finance_settings(conn: AsyncConnection, tenant_id: UUID, user: User, args: dict[str, Any]) -> Any:
    from app.services import finance

    return await finance.settings(conn, tenant_id)


async def _update_finance_settings(conn: AsyncConnection, tenant_id: UUID, user: User, args: dict[str, Any]) -> Any:
    """Ändert Liquiditäts-Einstellungen (Mindestreserve, monatliche Fixkosten …); nicht genannte Werte bleiben unverändert."""
    from app.api.automation_routes import FinanceSettingsIn
    from app.services import finance

    allowed = {"min_liquidity", "monthly_fixed_costs", "offer_followup_days", "offer_auto_reminder", "welcome_mail"}
    unknown = set(args) - allowed
    if unknown or not args:
        raise ValueError("Erlaubt: " + ", ".join(sorted(allowed)))
    current = await finance.settings(conn, tenant_id)
    merged = {k: (str(v) if k in ("min_liquidity", "monthly_fixed_costs") else v) for k, v in current.items() if k in allowed}
    data = _validated(FinanceSettingsIn, {**merged, **args}, "Finanz-Einstellungen")
    if data.min_liquidity < 0 or data.monthly_fixed_costs < 0 or not 2 <= data.offer_followup_days <= 60:
        raise ValueError("Werte ungültig (Beträge nicht negativ, Nachfassen 2 bis 60 Tage)")
    return await finance.save_settings(conn, tenant_id, data.model_dump(), f"mcp:{user.email}")


async def _create_supplier(conn: AsyncConnection, tenant_id: UUID, user: User, args: dict[str, Any]) -> Any:
    from app.api.expense_routes import SupplierIn
    from app.services import receipts as rc

    data = _validated(SupplierIn, args, "Lieferantendaten")
    return rc.supplier_out(await rc.save_supplier(conn, tenant_id, data.model_dump(), f"mcp:{user.email}"))


async def _create_receipt_draft(conn: AsyncConnection, tenant_id: UUID, user: User, args: dict[str, Any]) -> Any:
    """Legt einen Eingangsbeleg als ENTWURF an. Das Buchen (Festschreibung ins Hauptbuch) bleibt der App vorbehalten."""
    from app.api.expense_routes import ReceiptIn
    from app.services import receipts as rc

    data = _validated(ReceiptIn, args, "Belegdaten")
    receipt = await rc.save_draft(conn, tenant_id, data.model_dump(), f"mcp:{user.email}")
    return {"receipt": receipt,
            "hinweis": "Beleg als Entwurf angelegt. Das Buchen erfolgt in der App unter Belege (Festschreibung ist für MCP gesperrt)."}


async def _match_bank_receipt(conn: AsyncConnection, tenant_id: UUID, user: User, args: dict[str, Any]) -> Any:
    """Ordnet eine Bank-Abbuchung einem bereits GEBUCHTEN, offenen Eingangsbeleg zu (Betrag muss exakt passen)."""
    from app.services import bank as bk

    tx_id, receipt_id = UUID(str(args["transaction_id"])), UUID(str(args["receipt_id"]))
    try:
        await bk.match_receipt(conn, tenant_id, tx_id, receipt_id, f"mcp:{user.email}")
    except bk.BankError as exc:
        raise ValueError(str(exc)) from exc
    return {"ok": True, "transaction_id": str(tx_id), "receipt_id": str(receipt_id)}


async def _ignore_bank_transaction(conn: AsyncConnection, tenant_id: UUID, user: User, args: dict[str, Any]) -> Any:
    """Markiert einen offenen Bankumsatz als „ignoriert“ (z. B. private Buchung); mit Begründung im Audit-Protokoll."""
    from app.services import bank as bk

    note = str(args.get("note") or "").strip()[:500] or None
    try:
        await bk.ignore(conn, tenant_id, UUID(str(args["transaction_id"])), note, f"mcp:{user.email}")
    except bk.BankError as exc:
        raise ValueError(str(exc)) from exc
    return {"ok": True, "transaction_id": str(args["transaction_id"])}


async def _list_receipts(conn: AsyncConnection, tenant_id: UUID, _u: User, args: dict[str, Any]) -> Any:
    from app.services import receipts as rc

    rows = await rc.list_receipts(conn, tenant_id)
    status = str(args.get("status") or "").strip()
    if status:
        rows = [r for r in rows if r.get("status") == status]
    lim = max(1, min(int(args.get("limit") or 50), 200))
    return {"total": len(rows), "receipts": rows[:lim]}


async def _list_suppliers(conn: AsyncConnection, tenant_id: UUID, _u: User, args: dict[str, Any]) -> Any:
    from app.services import receipts as rc

    rows = await rc.list_suppliers(conn, tenant_id)
    lim = max(1, min(int(args.get("limit") or 100), 300))
    return {"total": len(rows), "suppliers": rows[:lim]}


async def _get_balances(conn: AsyncConnection, tenant_id: UUID, _u: User, args: dict[str, Any]) -> Any:
    from app.services import accounting as ac

    today = today_berlin()
    start = dt.date.fromisoformat(args["start"]) if args.get("start") else today.replace(month=1, day=1)
    end = dt.date.fromisoformat(args["end"]) if args.get("end") else today
    bid = UUID(str(args["branch_id"])) if args.get("branch_id") else None
    return await ac.balances(conn, tenant_id, start, end, branch_id=bid)


async def _get_bwa(conn: AsyncConnection, tenant_id: UUID, _u: User, args: dict[str, Any]) -> Any:
    from app.services import reports

    today = today_berlin()
    month = str(args.get("month") or f"{today:%Y-%m}")
    bid = UUID(str(args["branch_id"])) if args.get("branch_id") else None
    return await reports.bwa(conn, tenant_id, month, branch_id=bid)


async def _list_bank_transactions(conn: AsyncConnection, tenant_id: UUID, _u: User, args: dict[str, Any]) -> Any:
    from app.services import bank as bk

    data = await bk.suggestions(conn, tenant_id, today_berlin())
    lim = max(1, min(int(args.get("limit") or 50), 200))
    return {"open": data["open"], "transactions": data["transactions"][:lim]}


async def _get_branch_analytics(conn: AsyncConnection, tenant_id: UUID, _u: User, args: dict[str, Any]) -> Any:
    from app.services import branches

    today = today_berlin()
    start = dt.date.fromisoformat(args["from_date"]) if args.get("from_date") else today.replace(month=1, day=1)
    end = dt.date.fromisoformat(args["to_date"]) if args.get("to_date") else today
    return await branches.analytics(conn, tenant_id, start, end)


async def _get_tax_overview(conn: AsyncConnection, tenant_id: UUID, _u: User, args: dict[str, Any]) -> Any:
    from app.services import tax_report

    year = int(args.get("year") or today_berlin().year)
    return await tax_report.year_overview(conn, tenant_id, year, trade_tax_multiplier=get_settings().trade_tax_multiplier)


async def _get_ustva(conn: AsyncConnection, tenant_id: UUID, _u: User, args: dict[str, Any]) -> Any:
    from app.services import tax_report

    today = today_berlin()
    spec = str(args.get("period") or f"{today.year}-Q{(today.month - 1) // 3 + 1}")
    return await tax_report.ustva(conn, tenant_id, spec)


async def _list_employees(conn: AsyncConnection, tenant_id: UUID, _u: User, _args: dict[str, Any]) -> Any:
    from app.services import payroll

    rows = await payroll.list_employees(conn, tenant_id)
    # Sensible Felder wie IBAN / Steuer-ID in der Übersicht kompakt halten
    safe = [
        {k: r.get(k) for k in ("id", "first_name", "last_name", "employment_type", "branch_id", "entry_date", "exit_date", "archived_at")}
        for r in rows
    ]
    return {"total": len(safe), "employees": safe}


async def _get_sv_parameters(conn: AsyncConnection, _tenant_id: UUID, _u: User, _args: dict[str, Any]) -> Any:
    from app.services import sv_parameters as svp

    return {"years": await svp.list_all(conn), "insurers_count": len(await svp.list_insurers(conn))}


async def _search_handbook(_conn: AsyncConnection, _tenant_id: UUID, _u: User, args: dict[str, Any]) -> Any:
    from app.services import help as help_docs

    q = str(args.get("query") or "").strip()
    if not q:
        return {"chapters": help_docs.toc()}
    return {"results": help_docs.search(q, limit=10)}


async def _search_archive(conn: AsyncConnection, tenant_id: UUID, _u: User, args: dict[str, Any]) -> Any:
    from app.services import archive

    q = str(args.get("query") or "").strip() or None
    lim = max(1, min(int(args.get("limit") or 30), 100))
    return await archive.search(conn, tenant_id, q=q, limit=lim)


TOOLS: tuple[McpTool, ...] = (
    McpTool(
        "list_customers", "mcp_invoices", "sales", "read",
        "Listet Kunden auf (optional gefiltert nach Name oder Kundennummer).",
        {"type": "object", "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}}},
        _list_customers,
    ),
    McpTool(
        "list_products", "mcp_invoices", "sales", "read",
        "Listet aktive Produkte und Dienstleistungen (optional gefiltert nach Name oder Artikelnummer).",
        {"type": "object", "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}}},
        _list_products,
    ),
    McpTool(
        "create_customer", "mcp_invoices", "sales", "write",
        "Legt einen Kunden bzw. Kontakt an (nur wenn Entwurfs-Schreibrecht aktiv ist; es wird keine Willkommens-Mail gesendet). "
        "customer_type: \"b2b\" (Firma, company_name Pflicht) oder \"b2c\" (Privatperson, first_name und last_name Pflicht). "
        "Pflicht außerdem: email, street, postal_code, city. Optional: phone, country_code (Standard DE), vat_id, "
        "buyer_reference, payment_terms_days, currency, einvoice_format (facturx|xrechnung), peppol_id, notes.",
        {"type": "object", "required": ["customer_type", "email", "street", "postal_code", "city"],
         "properties": {"customer_type": {"type": "string"}, "company_name": {"type": "string"}, "first_name": {"type": "string"},
                        "last_name": {"type": "string"}, "email": {"type": "string"}, "phone": {"type": "string"},
                        "street": {"type": "string"}, "postal_code": {"type": "string"}, "city": {"type": "string"},
                        "country_code": {"type": "string"}, "vat_id": {"type": "string"}, "buyer_reference": {"type": "string"},
                        "payment_terms_days": {"type": "integer"}, "currency": {"type": "string"},
                        "einvoice_format": {"type": "string"}, "peppol_id": {"type": "string"}, "notes": {"type": "string"}}},
        _create_customer,
        write_draft=True,
    ),
    McpTool(
        "create_product", "mcp_invoices", "sales", "write",
        "Legt ein Produkt oder eine Dienstleistung an (nur wenn Entwurfs-Schreibrecht aktiv ist). Pflicht: sku (Artikelnummer), "
        "name, price (Zeichenkette, z. B. \"95.00\"). Optional: description, unit_code (z. B. HUR, MON, C62), "
        "price_basis (net|gross), tax_case (z. B. OUT_DE_19, OUT_DE_7), billing (one_time|monthly|yearly|hourly), active.",
        {"type": "object", "required": ["sku", "name", "price"],
         "properties": {"sku": {"type": "string"}, "name": {"type": "string"}, "description": {"type": "string"},
                        "unit_code": {"type": "string"}, "price": {"type": "string"}, "price_basis": {"type": "string"},
                        "tax_case": {"type": "string"}, "billing": {"type": "string"}, "active": {"type": "boolean"}}},
        _create_product,
        write_draft=True,
    ),
    McpTool(
        "update_product", "mcp_invoices", "sales", "write",
        "Ändert ein bestehendes Produkt oder eine Dienstleistung (nur wenn Entwurfs-Schreibrecht aktiv ist). Das Produkt wird per id "
        "oder sku gefunden; alle übrigen Felder sind optional und ersetzen nur das Genannte: name, description, unit_code, price "
        "(Zeichenkette), price_basis, tax_case (z. B. OUT_DE_19, OUT_KLEINUNTERNEHMER), billing, active. Bereits ausgestellte Rechnungen "
        "bleiben unverändert.",
        {"type": "object",
         "properties": {"id": {"type": "string"}, "sku": {"type": "string"}, "name": {"type": "string"}, "description": {"type": "string"},
                        "unit_code": {"type": "string"}, "price": {"type": "string"}, "price_basis": {"type": "string"},
                        "tax_case": {"type": "string"}, "billing": {"type": "string"}, "active": {"type": "boolean"}}},
        _update_product,
        write_draft=True,
    ),
    McpTool(
        "list_invoices", "mcp_invoices", "invoices", "read",
        "Listet Ausgangsrechnungen auf (optional gefiltert nach status: draft/issued).",
        {"type": "object", "properties": {"status": {"type": "string"}, "limit": {"type": "integer"}}},
        _list_invoices,
    ),
    McpTool(
        "list_appointments", "mcp_invoices", "sales", "read",
        "Listet Termine im Zeitraum (ISO-Datum date_from/date_to) auf.",
        {"type": "object", "properties": {"date_from": {"type": "string"}, "date_to": {"type": "string"},
                                          "unbilled_only": {"type": "boolean"}, "limit": {"type": "integer"}}},
        _list_appointments,
    ),
    McpTool(
        "create_appointment", "mcp_invoices", "sales", "write",
        "Legt einen neuen Termin im Kalender an (nur wenn Entwurfs-Schreibrecht aktiv ist).",
        {"type": "object", "required": ["title", "starts_at", "ends_at"],
         "properties": {"title": {"type": "string"}, "starts_at": {"type": "string"}, "ends_at": {"type": "string"},
                        "customer_id": {"type": "string"}, "branch_id": {"type": "string"}, "location": {"type": "string"},
                        "notes": {"type": "string"}}},
        _create_appointment,
        write_draft=True,
    ),
    McpTool(
        "create_invoice_draft", "mcp_invoices", "invoices", "write",
        "Legt einen Rechnungs-ENTWURF an (nur wenn Entwurfs-Schreibrecht aktiv ist). Der Entwurf wird nicht freigegeben "
        "und erhält keine Rechnungsnummer; Prüfung und Freigabe erfolgen in der App. Bei Kleinunternehmerregelung "
        "(§ 19 UStG) wird der Steuerfall automatisch auf 0 % gesetzt. Beträge und Mengen als Zeichenkette (z. B. \"119.00\").",
        {"type": "object", "required": ["customer_id", "lines"],
         "properties": {
             "customer_id": {"type": "string", "description": "UUID des Kunden (siehe list_customers)"},
             "branch_id": {"type": "string"},
             "service_date_from": {"type": "string", "description": "ISO-Datum"},
             "service_date_to": {"type": "string", "description": "ISO-Datum"},
             "due_days": {"type": "integer", "description": "Zahlungsziel in Tagen (0–120), sonst Kundenstandard"},
             "intro_text": {"type": "string"}, "closing_text": {"type": "string"},
             "lines": {"type": "array", "minItems": 1, "maxItems": 500, "items": {
                 "type": "object", "required": ["description", "quantity", "unit_price"],
                 "properties": {
                     "product_id": {"type": "string"}, "description": {"type": "string"},
                     "quantity": {"type": "string"}, "unit_price": {"type": "string"},
                     "unit_code": {"type": "string", "description": "UN/ECE-Einheit, Standard C62 (Stück)"},
                     "tax_case": {"type": "string", "enum": [
                         "OUT_DE_19", "OUT_DE_7", "OUT_KLEINUNTERNEHMER",
                         "OUT_EU_B2B_SERVICE", "OUT_EU_B2B_GOODS", "OUT_DRITTLAND_SERVICE"]}}}}}},
        _create_invoice_draft,
        write_draft=True,
    ),
    McpTool(
        "create_supplier", "mcp_receipts", "receipts", "write",
        "Legt einen Lieferanten mit Kontierungsregel an (nur wenn Entwurfs-Schreibrecht aktiv ist). Pflicht: name. "
        "Optional: country_code, vat_id, default_tax_case, default_category, default_account (4-stellig), iban, bic, notes.",
        {"type": "object", "required": ["name"],
         "properties": {"name": {"type": "string"}, "country_code": {"type": "string"}, "vat_id": {"type": "string"},
                        "default_tax_case": {"type": "string"}, "default_category": {"type": "string"},
                        "default_account": {"type": "string"}, "iban": {"type": "string"}, "bic": {"type": "string"},
                        "notes": {"type": "string"}}},
        _create_supplier,
        write_draft=True,
    ),
    McpTool(
        "create_receipt_draft", "mcp_receipts", "receipts", "write",
        "Legt einen Eingangsbeleg als ENTWURF an (nur wenn Entwurfs-Schreibrecht aktiv ist); gebucht wird er in der App. "
        "Beträge als Zeichenkette (z. B. \"119.00\"). supplier_id siehe list_suppliers.",
        {"type": "object", "required": ["supplier_id", "receipt_date", "description", "category", "tax_case", "net_amount"],
         "properties": {"supplier_id": {"type": "string"}, "branch_id": {"type": "string"},
                        "receipt_date": {"type": "string", "description": "ISO-Datum"}, "service_date": {"type": "string"},
                        "invoice_number": {"type": "string"}, "description": {"type": "string"},
                        "category": {"type": "string"}, "tax_case": {"type": "string", "description": "z. B. IN_DE_19, IN_DE_7"},
                        "net_amount": {"type": "string"}, "tax_amount": {"type": "string"},
                        "paid_on": {"type": "string"}, "expense_account": {"type": "string"},
                        "remember_rule": {"type": "boolean"}}},
        _create_receipt_draft,
        write_draft=True,
    ),
    McpTool(
        "match_bank_receipt", "mcp_accounting", "accounting", "write",
        "Ordnet eine Bank-Abbuchung (transaction_id) einem gebuchten, offenen Eingangsbeleg (receipt_id) zu. Der Betrag muss "
        "exakt passen; der Beleg gilt danach als bezahlt (nur wenn Entwurfs-Schreibrecht aktiv ist).",
        {"type": "object", "required": ["transaction_id", "receipt_id"],
         "properties": {"transaction_id": {"type": "string"}, "receipt_id": {"type": "string"}}},
        _match_bank_receipt,
        write_draft=True,
    ),
    McpTool(
        "ignore_bank_transaction", "mcp_accounting", "accounting", "write",
        "Markiert einen offenen Bankumsatz als ignoriert (z. B. privat), mit Begründung im Audit-Protokoll "
        "(nur wenn Entwurfs-Schreibrecht aktiv ist).",
        {"type": "object", "required": ["transaction_id"],
         "properties": {"transaction_id": {"type": "string"}, "note": {"type": "string"}}},
        _ignore_bank_transaction,
        write_draft=True,
    ),
    McpTool(
        "list_receipts", "mcp_receipts", "receipts", "read",
        "Listet Eingangsbelege auf (optional nach status: draft/booked).",
        {"type": "object", "properties": {"status": {"type": "string"}, "limit": {"type": "integer"}}},
        _list_receipts,
    ),
    McpTool(
        "list_suppliers", "mcp_receipts", "receipts", "read",
        "Listet Lieferanten und deren Standardkonten auf.",
        {"type": "object", "properties": {"limit": {"type": "integer"}}},
        _list_suppliers,
    ),
    McpTool(
        "get_finance_settings", "mcp_accounting", "accounting", "read",
        "Liefert die Liquiditäts-Einstellungen: Mindestreserve (min_liquidity), monatliche Fixkosten, Nachfass-Tage für Angebote.",
        {"type": "object", "properties": {}},
        _get_finance_settings,
    ),
    McpTool(
        "update_finance_settings", "mcp_accounting", "accounting", "write",
        "Ändert Liquiditäts-Einstellungen (nur wenn Entwurfs-Schreibrecht aktiv ist). Nur genannte Werte werden geändert: "
        "min_liquidity (Mindestreserve in Euro, Zeichenkette, z. B. \"100.00\"), monthly_fixed_costs, offer_followup_days (2 bis 60), "
        "offer_auto_reminder, welcome_mail.",
        {"type": "object",
         "properties": {"min_liquidity": {"type": "string"}, "monthly_fixed_costs": {"type": "string"},
                        "offer_followup_days": {"type": "integer"}, "offer_auto_reminder": {"type": "boolean"},
                        "welcome_mail": {"type": "boolean"}}},
        _update_finance_settings,
        write_draft=True,
    ),
    McpTool(
        "get_balances", "mcp_accounting", "accounting", "read",
        "Liefert die Summen- und Saldenliste (SuSa) für einen Zeitraum (optional je Niederlassung).",
        {"type": "object", "properties": {"start": {"type": "string"}, "end": {"type": "string"}, "branch_id": {"type": "string"}}},
        _get_balances,
    ),
    McpTool(
        "get_bwa", "mcp_accounting", "reports", "read",
        "Liefert die BWA für einen Monat (YYYY-MM), gesamt oder pro Niederlassung.",
        {"type": "object", "properties": {"month": {"type": "string"}, "branch_id": {"type": "string"}}},
        _get_bwa,
    ),
    McpTool(
        "list_bank_transactions", "mcp_accounting", "accounting", "read",
        "Listet importierte Bankumsätze und offene Zuordnungen auf.",
        {"type": "object", "properties": {"limit": {"type": "integer"}}},
        _list_bank_transactions,
    ),
    McpTool(
        "get_branch_analytics", "mcp_accounting", "reports", "read",
        "Liefert das Standort-Controlling über alle Niederlassungen im Zeitraum.",
        {"type": "object", "properties": {"from_date": {"type": "string"}, "to_date": {"type": "string"}}},
        _get_branch_analytics,
    ),
    McpTool(
        "get_tax_overview", "mcp_taxes", "taxes", "read",
        "Liefert Steuerübersicht, EÜR, Kleinunternehmer-Grenzen (§ 19 UStG) und Ertragsteuerschätzung eines Jahres.",
        {"type": "object", "properties": {"year": {"type": "integer"}}},
        _get_tax_overview,
    ),
    McpTool(
        "get_ustva", "mcp_taxes", "taxes", "read",
        "Liefert die UStVA-Kennzahlen für einen Monat (YYYY-MM) oder ein Quartal (YYYY-Q1..Q4).",
        {"type": "object", "properties": {"period": {"type": "string"}}},
        _get_ustva,
    ),
    McpTool(
        "list_employees", "mcp_payroll", "payroll", "read",
        "Listet Mitarbeiterstammdaten (ohne Bank-/Steuer-ID) auf.",
        {"type": "object", "properties": {}},
        _list_employees,
    ),
    McpTool(
        "get_sv_parameters", "mcp_payroll", "payroll", "read",
        "Liefert die hinterlegten Sozialversicherungswerte je Jahr und die Anzahl der Krankenkassen.",
        {"type": "object", "properties": {}},
        _get_sv_parameters,
    ),
    McpTool(
        "search_handbook", "mcp_handbook", "dashboard", "read",
        "Durchsucht das eingebaute OpenEmployed-Handbuch nach einem Stichwort.",
        {"type": "object", "properties": {"query": {"type": "string"}}},
        _search_handbook,
    ),
    McpTool(
        "search_archive", "mcp_handbook", "archive", "read",
        "Durchsucht das revisionssichere GoBD-Dokumentenarchiv nach einem Suchbegriff.",
        {"type": "object", "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}}},
        _search_archive,
    ),
)

TOOLS_BY_NAME = {t.name: t for t in TOOLS}


def is_module_enabled(module_key: str) -> bool:
    s = get_settings()
    return bool(s.mcp_enabled and getattr(s, module_key, False))


def enabled_tools_for(user: User) -> list[McpTool]:
    s = get_settings()
    if not s.mcp_enabled:
        return []
    out: list[McpTool] = []
    for t in TOOLS:
        if not getattr(s, t.module, False):
            continue
        if t.write_draft and not s.mcp_allow_drafts:
            continue
        if not user.can(t.area, t.level):
            continue
        out.append(t)
    return out


def mcp_status() -> dict[str, Any]:
    s = get_settings()
    endpoint = f"{s.app_origin.rstrip('/')}/api/mcp"
    modules = []
    active_count = 0
    for m in MODULES:
        on = bool(getattr(s, m.key, False))
        if s.mcp_enabled and on:
            active_count += 1
        mod_tools = [
            {"name": t.name, "description": t.description, "write_draft": t.write_draft}
            for t in TOOLS if t.module == m.key
        ]
        modules.append({
            "key": m.key,
            "label": m.label,
            "description": m.description,
            "enabled": on,
            "active": bool(s.mcp_enabled and on),
            "sensitive": m.sensitive,
            "tools": mod_tools,
        })
    return {
        "enabled": bool(s.mcp_enabled),
        "allow_drafts": bool(s.mcp_allow_drafts),
        "endpoint": endpoint,
        "protocol_version": PROTOCOL_VERSION,
        "active_modules": active_count,
        "total_modules": len(MODULES),
        "modules": modules,
    }


def _rpc_ok(req_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _rpc_err(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


async def handle_rpc(
    conn: AsyncConnection, tenant_id: UUID, user: User, payload: dict[str, Any]
) -> dict[str, Any] | None:
    """Verarbeitet eine einzelne MCP JSON-RPC 2.0 Anfrage."""
    req_id = payload.get("id")
    method = str(payload.get("method") or "")
    params = payload.get("params") or {}
    if not isinstance(params, dict):
        return _rpc_err(req_id, -32602, "params muss ein Objekt sein")

    if method == "notifications/initialized":
        return None
    if method == "ping":
        return _rpc_ok(req_id, {})
    if method == "initialize":
        return _rpc_ok(req_id, {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "openemployed", "version": "1.0.5"},
        })

    s = get_settings()
    if not s.mcp_enabled:
        return _rpc_err(req_id, -32001, "MCP-Server ist deaktiviert (unter System & Integrationen → KI & MCP einschalten)")

    if method == "tools/list":
        return _rpc_ok(req_id, {
            "tools": [
                {"name": t.name, "description": t.description, "inputSchema": t.input_schema}
                for t in enabled_tools_for(user)
            ]
        })

    if method == "tools/call":
        name = str(params.get("name") or "")
        args = params.get("arguments") or {}
        if not isinstance(args, dict):
            return _rpc_err(req_id, -32602, "arguments muss ein Objekt sein")
        tool = TOOLS_BY_NAME.get(name)
        if tool is None:
            return _rpc_err(req_id, -32601, f"Unbekanntes MCP-Tool: {name}")
        if not getattr(s, tool.module, False):
            return _rpc_err(req_id, -32002, f"MCP-Modul '{tool.module}' ist nicht eingeschaltet")
        if tool.write_draft and not s.mcp_allow_drafts:
            return _rpc_err(req_id, -32003, "Schreibzugriff für Entwürfe über MCP ist deaktiviert")
        if not user.can(tool.area, tool.level):
            return _rpc_err(req_id, -32003, f"Keine Berechtigung ({tool.area}:{tool.level}) für dieses MCP-Tool")
        try:
            data = await tool.handler(conn, tenant_id, user, args)
            text_out = json.dumps(data, ensure_ascii=False, default=str)
            return _rpc_ok(req_id, {"content": [{"type": "text", "text": text_out}], "isError": False})
        except Exception as exc:
            return _rpc_ok(req_id, {"content": [{"type": "text", "text": f"Fehler: {exc}"}], "isError": True})

    return _rpc_err(req_id, -32601, f"Unbekannte MCP-Methode: {method}")
