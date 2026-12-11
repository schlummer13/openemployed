"""Terminkalender: Termine mit Kunden, Dienstleistungen/Produkten und direkter Rechnungsstellung."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.api.core_schemas import InvoiceDraftIn, InvoiceLineIn
from app.core.money import ZERO
from app.domain.invoice_calc import LineInput, PriceMode, calculate_invoice
from app.services import audit
from app.services import invoices as inv
from app.services.branches import verify_branch
from app.services.masterdata import (
    ConflictError,
    NotFoundError,
    current_company_profile,
    customer_display_name,
    get_customer,
)

STATUSES = ("scheduled", "confirmed", "completed", "cancelled")

COLUMNS = (
    "a.id, a.title, a.customer_id, a.branch_id, a.assignee_name, a.location, a.starts_at, a.ends_at, "
    "a.status, a.color, a.notes, a.invoice_id, a.created_by, a.created_at, a.updated_at, "
    "c.customer_type, c.company_name, c.first_name, c.last_name, c.email AS customer_email, c.number AS customer_number, "
    "b.name AS branch_name, b.code AS branch_code, b.color AS branch_color, "
    "i.number AS invoice_number, i.status AS invoice_status"
)


class AppointmentValidationError(ValueError):
    pass


def _price_mode(customer_type: str | None) -> PriceMode:
    return PriceMode.GROSS if customer_type == "b2c" else PriceMode.NET


async def _items_for(conn: AsyncConnection, appointment_ids: list[UUID]) -> dict[UUID, list[dict[str, Any]]]:
    if not appointment_ids:
        return {}
    rows = (await conn.execute(
        text(
            "SELECT appointment_id, position, product_id, description, quantity, unit_code, unit_price, tax_case "
            "FROM appointment_items WHERE appointment_id = ANY(:ids) ORDER BY appointment_id, position"
        ),
        {"ids": appointment_ids},
    )).mappings().all()
    grouped: dict[UUID, list[dict[str, Any]]] = {aid: [] for aid in appointment_ids}
    for r in rows:
        d = dict(r)
        aid = d.pop("appointment_id")
        grouped.setdefault(aid, []).append(d)
    return grouped


def _decorate(row: dict[str, Any], items: list[dict[str, Any]]) -> dict[str, Any]:
    row["customer_name"] = customer_display_name(row) if row.get("customer_id") else None
    row["items"] = items
    mode = _price_mode(row.get("customer_type"))
    row["price_mode"] = mode.value
    if items:
        totals = calculate_invoice(
            [LineInput(x["description"], Decimal(x["quantity"]), x["unit_code"], Decimal(x["unit_price"]), x["tax_case"])
             for x in items],
            mode,
        )
        row["total_net"] = totals.total_net
        row["total_tax"] = totals.total_tax
        row["total_gross"] = totals.total_gross
    else:
        row["total_net"] = ZERO
        row["total_tax"] = ZERO
        row["total_gross"] = ZERO
    return row


async def list_appointments(
    conn: AsyncConnection,
    tenant_id: UUID,
    *,
    date_from: dt.date | None = None,
    date_to: dt.date | None = None,
    customer_id: UUID | None = None,
    branch_id: UUID | None = None,
    status: str | None = None,
    unbilled_only: bool = False,
    limit: int = 500,
    offset: int = 0,
) -> list[dict[str, Any]]:
    items, _ = await list_appointments_page(
        conn, tenant_id, date_from=date_from, date_to=date_to, customer_id=customer_id,
        branch_id=branch_id, status=status, unbilled_only=unbilled_only, limit=limit, offset=offset,
    )
    return items


async def list_appointments_page(
    conn: AsyncConnection,
    tenant_id: UUID,
    *,
    date_from: dt.date | None = None,
    date_to: dt.date | None = None,
    customer_id: UUID | None = None,
    branch_id: UUID | None = None,
    status: str | None = None,
    unbilled_only: bool = False,
    limit: int = 500,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    where = ["a.tenant_id = :t"]
    params: dict[str, Any] = {"t": tenant_id, "lim": max(1, min(limit, 5000)), "off": max(0, offset)}
    if date_from is not None:
        where.append("a.ends_at >= :df")
        params["df"] = dt.datetime.combine(date_from, dt.time.min, tzinfo=inv.BERLIN)
    if date_to is not None:
        where.append("a.starts_at <= :dt")
        params["dt"] = dt.datetime.combine(date_to, dt.time.max, tzinfo=inv.BERLIN)
    if customer_id is not None:
        where.append("a.customer_id = :cid")
        params["cid"] = customer_id
    if branch_id is not None:
        where.append("a.branch_id = :bid")
        params["bid"] = branch_id
    if status is not None:
        where.append("a.status = :st")
        params["st"] = status
    if unbilled_only:
        where.append("a.invoice_id IS NULL AND a.status <> 'cancelled'")
    where_sql = " AND ".join(where)
    total = int(await conn.scalar(text(f"SELECT COUNT(*) FROM appointments a WHERE {where_sql}"), params) or 0)
    rows = (await conn.execute(
        text(
            f"SELECT {COLUMNS} FROM appointments a "
            "LEFT JOIN customers c ON c.id = a.customer_id "
            "LEFT JOIN branches b ON b.id = a.branch_id "
            "LEFT JOIN invoices i ON i.id = a.invoice_id "
            f"WHERE {where_sql} ORDER BY a.starts_at ASC LIMIT :lim OFFSET :off"
        ),
        params,
    )).mappings().all()
    dicts = [dict(r) for r in rows]
    items_map = await _items_for(conn, [d["id"] for d in dicts])
    return [_decorate(d, items_map.get(d["id"], [])) for d in dicts], total


async def get_appointment(conn: AsyncConnection, tenant_id: UUID, appointment_id: UUID, *, lock: bool = False) -> dict[str, Any]:
    lock_sql = " FOR UPDATE OF a" if lock else ""
    row = (await conn.execute(
        text(
            f"SELECT {COLUMNS} FROM appointments a "
            "LEFT JOIN customers c ON c.id = a.customer_id "
            "LEFT JOIN branches b ON b.id = a.branch_id "
            "LEFT JOIN invoices i ON i.id = a.invoice_id "
            f"WHERE a.tenant_id = :t AND a.id = :id{lock_sql}"
        ),
        {"t": tenant_id, "id": appointment_id},
    )).mappings().one_or_none()
    if row is None:
        raise NotFoundError("Termin nicht gefunden")
    items = (await _items_for(conn, [appointment_id])).get(appointment_id, [])
    return _decorate(dict(row), items)


async def find_conflicts(
    conn: AsyncConnection,
    tenant_id: UUID,
    starts_at: dt.datetime,
    ends_at: dt.datetime,
    *,
    assignee_name: str | None = None,
    exclude_id: UUID | None = None,
) -> list[dict[str, Any]]:
    """Liefert sich überschneidende nicht-abgesagte Termine (optional eingeschränkt auf denselben Bearbeiter)."""
    where = [
        "tenant_id = :t",
        "status <> 'cancelled'",
        "starts_at < :e",
        "ends_at > :s",
    ]
    params: dict[str, Any] = {"t": tenant_id, "s": starts_at, "e": ends_at}
    if assignee_name:
        where.append("assignee_name = :a")
        params["a"] = assignee_name
    if exclude_id is not None:
        where.append("id <> :ex")
        params["ex"] = exclude_id
    rows = (await conn.execute(
        text(
            "SELECT id, title, starts_at, ends_at, assignee_name FROM appointments "
            f"WHERE {' AND '.join(where)} ORDER BY starts_at LIMIT 10"
        ),
        params,
    )).mappings().all()
    return [dict(r) for r in rows]


async def save_appointment(
    conn: AsyncConnection,
    tenant_id: UUID,
    data: dict[str, Any],
    actor: str,
    appointment_id: UUID | None = None,
) -> dict[str, Any]:
    starts_at: dt.datetime = data["starts_at"]
    ends_at: dt.datetime = data["ends_at"]
    if ends_at <= starts_at:
        raise AppointmentValidationError("Endzeitpunkt muss nach dem Startzeitpunkt liegen")

    customer = None
    if data.get("customer_id"):
        customer = await get_customer(conn, tenant_id, data["customer_id"])
        if customer["archived_at"] is not None:
            raise AppointmentValidationError("Kunde ist archiviert")
    await verify_branch(conn, tenant_id, data.get("branch_id"))

    profile = await current_company_profile(conn, tenant_id, starts_at.astimezone(inv.BERLIN).date())
    small_business = bool(profile and profile.get("small_business"))
    raw_items: list[dict[str, Any]] = list(data.get("items") or [])
    items = (
        [ln | {"tax_case": "OUT_KLEINUNTERNEHMER"} for ln in raw_items]
        if small_business
        else raw_items
    )
    if items:
        try:
            calculate_invoice(
                [LineInput(x["description"], Decimal(x["quantity"]), x["unit_code"], Decimal(x["unit_price"]), x["tax_case"])
                 for x in items],
                _price_mode(customer["customer_type"] if customer else "b2b"),
            )
        except ValueError as exc:
            raise AppointmentValidationError(str(exc)) from exc

    params = {
        "t": tenant_id,
        "title": data["title"],
        "cid": data.get("customer_id"),
        "bid": data.get("branch_id"),
        "assignee": data.get("assignee_name") or None,
        "loc": data.get("location") or None,
        "s": starts_at,
        "e": ends_at,
        "st": data.get("status", "scheduled"),
        "color": data.get("color", "#2563eb"),
        "notes": data.get("notes") or None,
        "actor": actor,
    }
    if appointment_id is None:
        appointment_id = await conn.scalar(
            text(
                "INSERT INTO appointments (tenant_id, title, customer_id, branch_id, assignee_name, location, starts_at, "
                "ends_at, status, color, notes, created_by) "
                "VALUES (:t, :title, :cid, :bid, :assignee, :loc, :s, :e, :st, :color, :notes, :actor) RETURNING id"
            ),
            params,
        )
        action = "appointment.created"
    else:
        current = await get_appointment(conn, tenant_id, appointment_id, lock=True)
        if current["invoice_id"] is not None:
            if current["customer_id"] != data.get("customer_id"):
                raise ConflictError("Bereits abgerechneter Termin: Kunde kann nicht mehr geändert werden")
            if len(items) != len(current["items"]) or any(
                (x["description"], Decimal(x["quantity"]), x["unit_code"], Decimal(x["unit_price"]), x["tax_case"])
                != (y["description"], Decimal(y["quantity"]), y["unit_code"], Decimal(y["unit_price"]), y["tax_case"])
                for x, y in zip(items, current["items"], strict=True)
            ):
                raise ConflictError("Bereits abgerechneter Termin: Leistungen/Produkte können nicht mehr geändert werden")
        await conn.execute(
            text(
                "UPDATE appointments SET title = :title, customer_id = :cid, branch_id = :bid, assignee_name = :assignee, "
                "location = :loc, starts_at = :s, ends_at = :e, status = :st, color = :color, notes = :notes, "
                "updated_at = now() WHERE tenant_id = :t AND id = :id"
            ),
            params | {"id": appointment_id},
        )
        await conn.execute(text("DELETE FROM appointment_items WHERE appointment_id = :id"), {"id": appointment_id})
        action = "appointment.updated"

    for pos, ln in enumerate(items, start=1):
        await conn.execute(
            text(
                "INSERT INTO appointment_items (appointment_id, position, product_id, description, quantity, unit_code, "
                "unit_price, tax_case) VALUES (:a, :p, :pid, :d, :q, :u, :pr, :tc)"
            ),
            {
                "a": appointment_id, "p": pos, "pid": ln.get("product_id"), "d": ln["description"],
                "q": ln["quantity"], "u": ln["unit_code"], "pr": ln["unit_price"], "tc": ln["tax_case"],
            },
        )
    await audit.record(
        conn, tenant_id=tenant_id, actor=actor, action=action, entity_type="appointment", entity_id=appointment_id,
        after={"title": data["title"], "starts_at": starts_at, "ends_at": ends_at, "items": len(items)},
    )
    saved = await get_appointment(conn, tenant_id, appointment_id)
    saved["conflicts"] = await find_conflicts(
        conn, tenant_id, starts_at, ends_at, assignee_name=saved["assignee_name"], exclude_id=appointment_id,
    )
    return saved


async def set_status(conn: AsyncConnection, tenant_id: UUID, appointment_id: UUID, status: str, actor: str) -> dict[str, Any]:
    if status not in STATUSES:
        raise AppointmentValidationError(f"Ungültiger Status: {status}")
    current = await get_appointment(conn, tenant_id, appointment_id, lock=True)
    if status == "cancelled" and current["invoice_id"] is not None:
        raise ConflictError("Bereits abgerechneter Termin kann nicht abgesagt werden – bitte zuerst Rechnung stornieren")
    await conn.execute(
        text("UPDATE appointments SET status = :st, updated_at = now() WHERE tenant_id = :t AND id = :id"),
        {"st": status, "t": tenant_id, "id": appointment_id},
    )
    await audit.record(
        conn, tenant_id=tenant_id, actor=actor, action="appointment.status_changed",
        entity_type="appointment", entity_id=appointment_id, after={"status": status},
    )
    return await get_appointment(conn, tenant_id, appointment_id)


async def delete_appointment(conn: AsyncConnection, tenant_id: UUID, appointment_id: UUID, actor: str) -> None:
    current = await get_appointment(conn, tenant_id, appointment_id, lock=True)
    if current["invoice_id"] is not None:
        raise ConflictError("Bereits abgerechneter Termin kann nicht gelöscht werden")
    await conn.execute(text("DELETE FROM appointments WHERE tenant_id = :t AND id = :id"), {"t": tenant_id, "id": appointment_id})
    await audit.record(
        conn, tenant_id=tenant_id, actor=actor, action="appointment.deleted",
        entity_type="appointment", entity_id=appointment_id, before={"title": current["title"]},
    )


async def bill_appointments(
    conn: AsyncConnection,
    tenant_id: UUID,
    appointment_ids: list[UUID],
    actor: str,
) -> dict[str, Any]:
    """Erzeugt aus einem oder mehreren Terminen desselben Kunden direkt einen Rechnungsentwurf."""
    unique_ids = list(dict.fromkeys(appointment_ids))
    if not unique_ids:
        raise AppointmentValidationError("Mindestens einen Termin auswählen")
    appts: list[dict[str, Any]] = []
    for aid in unique_ids:
        appts.append(await get_appointment(conn, tenant_id, aid, lock=True))
    appts.sort(key=lambda a: a["starts_at"])

    customer_ids = {a["customer_id"] for a in appts}
    if None in customer_ids:
        raise ConflictError("Jeder abzurechnende Termin muss einem Kunden zugeordnet sein")
    if len(customer_ids) > 1:
        raise ConflictError("Für eine Sammelrechnung müssen alle ausgewählten Termine demselben Kunden zugeordnet sein")
    customer_id: UUID = next(iter(customer_ids))

    for a in appts:
        if a["invoice_id"] is not None:
            raise ConflictError(f"Termin „{a['title']}“ wurde bereits abgerechnet")
        if a["status"] == "cancelled":
            raise ConflictError(f"Abgesagter Termin „{a['title']}“ kann nicht abgerechnet werden")

    lines: list[InvoiceLineIn] = []
    multi = len(appts) > 1
    for a in appts:
        day_label = a["starts_at"].astimezone(inv.BERLIN).strftime("%d.%m.%Y")
        for item in a["items"]:
            desc = f"{day_label} – {item['description']}" if multi else item["description"]
            lines.append(InvoiceLineIn(
                product_id=item["product_id"],
                description=desc[:1000],
                quantity=Decimal(item["quantity"]),
                unit_code=item["unit_code"],
                unit_price=Decimal(item["unit_price"]),
                tax_case=item["tax_case"],
            ))
    if not lines:
        raise ConflictError("Den ausgewählten Terminen sind noch keine Dienstleistungen oder Produkte zugeordnet")

    dates = [a["starts_at"].astimezone(inv.BERLIN).date() for a in appts]
    first_date, last_date = min(dates), max(dates)
    branch_ids = [a["branch_id"] for a in appts if a.get("branch_id")]
    branch_id = branch_ids[0] if branch_ids else None

    if len(appts) == 1:
        a0 = appts[0]
        intro = f"Abrechnung für Ihren Termin „{a0['title']}“ am {first_date:%d.%m.%Y}."
    else:
        intro = f"Abrechnung für {len(appts)} Termine im Zeitraum {first_date:%d.%m.%Y} – {last_date:%d.%m.%Y}."

    draft = InvoiceDraftIn(
        customer_id=customer_id,
        branch_id=branch_id,
        service_date_from=first_date,
        service_date_to=last_date if last_date != first_date else None,
        intro_text=intro,
        lines=lines,
    )
    invoice = await inv.create_draft(conn, tenant_id, draft, actor)
    await conn.execute(
        text(
            "UPDATE appointments SET invoice_id = :inv, "
            "status = CASE WHEN status IN ('scheduled', 'confirmed') THEN 'completed' ELSE status END, "
            "updated_at = now() WHERE tenant_id = :t AND id = ANY(:ids)"
        ),
        {"inv": invoice["id"], "t": tenant_id, "ids": unique_ids},
    )
    await audit.record(
        conn, tenant_id=tenant_id, actor=actor, action="appointment.billed",
        entity_type="invoice", entity_id=invoice["id"],
        after={"appointment_ids": [str(i) for i in unique_ids], "lines": len(lines)},
    )
    return {"invoice_id": invoice["id"], "invoice": invoice, "billed_count": len(unique_ids)}


def _ics_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def render_ics(appointments: list[dict[str, Any]], calendar_name: str = "OpenEmployed Terminkalender") -> str:
    """Erzeugt eine standardkonforme iCalendar-Datei (RFC 5545) für Apple/Google/Outlook-Kalender."""
    now_utc = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%SZ")
    out = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//OpenEmployed//Terminkalender//DE",
        "CALSCALE:GREGORIAN",
        f"X-WR-CALNAME:{_ics_escape(calendar_name)}",
    ]
    for a in appointments:
        if a["status"] == "cancelled":
            continue
        start_utc = a["starts_at"].astimezone(dt.UTC).strftime("%Y%m%dT%H%M%SZ")
        end_utc = a["ends_at"].astimezone(dt.UTC).strftime("%Y%m%dT%H%M%SZ")
        summary = f"{a['title']} – {a['customer_name']}" if a.get("customer_name") else a["title"]
        desc_parts = []
        if a.get("assignee_name"):
            desc_parts.append(f"Bearbeiter: {a['assignee_name']}")
        if a.get("branch_name"):
            desc_parts.append(f"Niederlassung: {a['branch_name']}")
        if a.get("items"):
            desc_parts.append("Leistungen: " + ", ".join(f"{x['quantity']}x {x['description']}" for x in a["items"]))
        if a.get("notes"):
            desc_parts.append(str(a["notes"]))
        out += [
            "BEGIN:VEVENT",
            f"UID:appointment-{a['id']}@openemployed.local",
            f"DTSTAMP:{now_utc}",
            f"DTSTART:{start_utc}",
            f"DTEND:{end_utc}",
            f"SUMMARY:{_ics_escape(summary)}",
            *([] if not a.get("location") else [f"LOCATION:{_ics_escape(str(a['location']))}"]),
            *([] if not desc_parts else [f"DESCRIPTION:{_ics_escape(chr(10).join(desc_parts))}"]),
            "END:VEVENT",
        ]
    out.append("END:VCALENDAR")
    return "\r\n".join(out) + "\r\n"
