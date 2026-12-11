"""Niederlassungen (Betriebsstätten) innerhalb einer Firma: Stammdaten, Zuordnung und Auswertung pro Niederlassung.

Alle Fachbereiche (Rechnungen, Belege, Verträge, Lohn/Mitarbeiter, Projekte, Buchungsjournal) können optional einer
Niederlassung zugeordnet werden. Die Analyse vergleicht Umsatz, Ausgaben, Lohnkosten, Ergebnis, Marge, MRR,
offene Forderungen, Mitarbeiterzahl und Monatsverlauf je Niederlassung – inklusive nicht zugeordneter Zentrale-Posten.
"""

from __future__ import annotations

import datetime as dt
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.services import audit
from app.services.masterdata import ConflictError, NotFoundError

D = Decimal
ZERO = D("0.00")
CENT = D("0.01")

COLUMNS = (
    "id, code, name, street, postal_code, city, country_code, state, manager_name, email, phone, cost_center, "
    "color, is_headquarters, notes, archived_at, created_by, created_at, updated_at"
)


def _q(v: Decimal | int | float | str | None) -> Decimal:
    return D(str(v or 0)).quantize(CENT, rounding=ROUND_HALF_UP)


async def list_branches(conn: AsyncConnection, tenant_id: UUID, include_archived: bool = False) -> list[dict[str, Any]]:
    cond = "" if include_archived else "AND archived_at IS NULL "
    rows = await conn.execute(text(
        f"SELECT {COLUMNS} FROM branches WHERE tenant_id = :t {cond}"
        "ORDER BY is_headquarters DESC, archived_at NULLS FIRST, name"), {"t": tenant_id})
    return [dict(r) for r in rows.mappings()]


async def get_branch(conn: AsyncConnection, tenant_id: UUID, branch_id: UUID) -> dict[str, Any]:
    row = (await conn.execute(text(f"SELECT {COLUMNS} FROM branches WHERE tenant_id = :t AND id = :id"),
                              {"t": tenant_id, "id": branch_id})).mappings().one_or_none()
    if row is None:
        raise NotFoundError("Niederlassung nicht gefunden")
    return dict(row)


async def verify_branch(conn: AsyncConnection, tenant_id: UUID, branch_id: UUID | None) -> UUID | None:
    """Stellt sicher, dass eine übergebene branch_id zum aktuellen Mandanten gehört."""
    if branch_id is None:
        return None
    exists = await conn.scalar(text("SELECT 1 FROM branches WHERE tenant_id = :t AND id = :id"),
                               {"t": tenant_id, "id": branch_id})
    if not exists:
        raise NotFoundError("Niederlassung nicht gefunden")
    return branch_id


async def save_branch(conn: AsyncConnection, tenant_id: UUID, data: dict[str, Any], actor: str,
                      branch_id: UUID | None = None) -> dict[str, Any]:
    code = data["code"].strip().upper()
    params = {
        "t": tenant_id, "code": code, "name": data["name"].strip(), "street": data.get("street"),
        "plz": data.get("postal_code"), "city": data.get("city"),
        "cc": (data.get("country_code") or "DE").strip().upper(),
        "state": data.get("state"), "mgr": data.get("manager_name"),
        "email": data.get("email"), "phone": data.get("phone"), "ccenter": data.get("cost_center"),
        "color": data.get("color") or "#0d9488", "hq": bool(data.get("is_headquarters")),
        "notes": data.get("notes"), "a": actor, "id": branch_id,
    }
    dup = await conn.scalar(text(
        "SELECT 1 FROM branches WHERE tenant_id = :t AND upper(code) = :code AND (CAST(:id AS uuid) IS NULL OR id <> :id)"),
        {"t": tenant_id, "code": code, "id": branch_id})
    if dup:
        raise ConflictError(f"Kürzel '{code}' ist bereits vergeben")
    if params["hq"]:
        await conn.execute(text("UPDATE branches SET is_headquarters = false WHERE tenant_id = :t"), {"t": tenant_id})
    if branch_id is None:
        bid: UUID = await conn.scalar(text(
            "INSERT INTO branches (tenant_id, code, name, street, postal_code, city, country_code, state, manager_name, "
            "email, phone, cost_center, color, is_headquarters, notes, created_by) "
            "VALUES (:t, :code, :name, :street, :plz, :city, :cc, :state, :mgr, :email, :phone, :ccenter, :color, :hq, :notes, :a) "
            "RETURNING id"), params)
        await audit.record(conn, tenant_id=tenant_id, actor=actor, action="branch.created", entity_type="branch",
                           entity_id=bid, after={"code": code, "name": params["name"], "city": params["city"]})
        return await get_branch(conn, tenant_id, bid)
    await get_branch(conn, tenant_id, branch_id)
    await conn.execute(text(
        "UPDATE branches SET code = :code, name = :name, street = :street, postal_code = :plz, city = :city, "
        "country_code = :cc, state = :state, manager_name = :mgr, email = :email, phone = :phone, cost_center = :ccenter, "
        "color = :color, is_headquarters = :hq, notes = :notes, updated_at = now() "
        "WHERE tenant_id = :t AND id = :id"), params)
    await audit.record(conn, tenant_id=tenant_id, actor=actor, action="branch.updated", entity_type="branch",
                       entity_id=branch_id, after={"code": code, "name": params["name"], "city": params["city"]})
    return await get_branch(conn, tenant_id, branch_id)


async def set_archived(conn: AsyncConnection, tenant_id: UUID, branch_id: UUID, archived: bool, actor: str) -> dict[str, Any]:
    await get_branch(conn, tenant_id, branch_id)
    await conn.execute(text(
        "UPDATE branches SET archived_at = CASE WHEN :ar THEN now() ELSE NULL END, updated_at = now() "
        "WHERE tenant_id = :t AND id = :id"), {"ar": archived, "t": tenant_id, "id": branch_id})
    await audit.record(conn, tenant_id=tenant_id, actor=actor, action="branch.archived" if archived else "branch.restored",
                       entity_type="branch", entity_id=branch_id)
    return await get_branch(conn, tenant_id, branch_id)


# ───────────────────────── Analyse pro Niederlassung ─────────────────────────

def _month_keys(start: dt.date, end: dt.date) -> list[str]:
    out: list[str] = []
    cur = start.replace(day=1)
    while cur <= end:
        out.append(f"{cur:%Y-%m}")
        cur = (cur + dt.timedelta(days=32)).replace(day=1)
    return out


async def analytics(conn: AsyncConnection, tenant_id: UUID, start: dt.date, end: dt.date) -> dict[str, Any]:
    """Vollständige Vergleichsanalyse aller Niederlassungen (+ nicht zugeordnete Posten) im Zeitraum."""
    branches = await list_branches(conn, tenant_id, include_archived=True)
    by_key: dict[str, dict[str, Any]] = {}

    def _slot(bid: str, *, code: str, name: str, city: str | None, color: str, is_hq: bool, archived: bool) -> dict[str, Any]:
        return {
            "id": bid, "code": code, "name": name, "city": city, "color": color, "is_headquarters": is_hq, "archived": archived,
            "revenue_net": ZERO, "revenue_gross": ZERO, "invoice_count": 0,
            "expenses_net": ZERO, "expenses_gross": ZERO, "receipt_count": 0,
            "payroll_cost": ZERO, "employee_count": 0, "active_projects": 0,
            "mrr": ZERO, "active_contracts": 0, "open_receivables": ZERO,
            "profit": ZERO, "margin_pct": ZERO, "share_revenue_pct": ZERO,
        }

    for b in branches:
        by_key[str(b["id"])] = _slot(str(b["id"]), code=b["code"], name=b["name"], city=b["city"], color=b["color"],
                                     is_hq=b["is_headquarters"], archived=b["archived_at"] is not None)
    unassigned_key = "unassigned"
    by_key[unassigned_key] = _slot(unassigned_key, code="–", name="Zentrale / Ohne Zuordnung", city=None, color="#64748b",
                                   is_hq=False, archived=False)

    inv_rows = (await conn.execute(text(
        "SELECT COALESCE(CAST(branch_id AS text), 'unassigned') AS bid, "
        "COUNT(*) AS cnt, COALESCE(SUM(total_net), 0) AS net, COALESCE(SUM(total_gross), 0) AS gross "
        "FROM invoices WHERE tenant_id = :t AND status = 'issued' AND issue_date BETWEEN :s AND :e "
        "GROUP BY COALESCE(CAST(branch_id AS text), 'unassigned')"), {"t": tenant_id, "s": start, "e": end})).mappings().all()
    for r in inv_rows:
        slot = by_key.get(r["bid"]) or by_key[unassigned_key]
        slot["revenue_net"] = _q(r["net"])
        slot["revenue_gross"] = _q(r["gross"])
        slot["invoice_count"] = int(r["cnt"])

    rc_rows = (await conn.execute(text(
        "SELECT COALESCE(CAST(branch_id AS text), 'unassigned') AS bid, "
        "COUNT(*) AS cnt, COALESCE(SUM(expense_amount), 0) AS net, COALESCE(SUM(gross_amount), 0) AS gross "
        "FROM receipts WHERE tenant_id = :t AND status = 'booked' AND receipt_date BETWEEN :s AND :e "
        "GROUP BY COALESCE(CAST(branch_id AS text), 'unassigned')"), {"t": tenant_id, "s": start, "e": end})).mappings().all()
    for r in rc_rows:
        slot = by_key.get(r["bid"]) or by_key[unassigned_key]
        slot["expenses_net"] = _q(r["net"])
        slot["expenses_gross"] = _q(r["gross"])
        slot["receipt_count"] = int(r["cnt"])

    p_start, p_end = f"{start:%Y-%m}", f"{end:%Y-%m}"
    pay_rows = (await conn.execute(text(
        "SELECT COALESCE(CAST(e.branch_id AS text), 'unassigned') AS bid, COALESCE(SUM(p.employer_cost), 0) AS cost "
        "FROM payslips p JOIN payroll_runs r ON r.id = p.run_id JOIN employees e ON e.id = p.employee_id "
        "WHERE p.tenant_id = :t AND r.period BETWEEN :ps AND :pe AND r.status = 'approved' "
        "GROUP BY COALESCE(CAST(e.branch_id AS text), 'unassigned')"), {"t": tenant_id, "ps": p_start, "pe": p_end})).mappings().all()
    for r in pay_rows:
        slot = by_key.get(r["bid"]) or by_key[unassigned_key]
        slot["payroll_cost"] = _q(r["cost"])

    emp_rows = (await conn.execute(text(
        "SELECT COALESCE(CAST(branch_id AS text), 'unassigned') AS bid, COUNT(*) AS cnt "
        "FROM employees WHERE tenant_id = :t AND archived_at IS NULL AND (exit_date IS NULL OR exit_date >= :e) "
        "GROUP BY COALESCE(CAST(branch_id AS text), 'unassigned')"), {"t": tenant_id, "e": start})).mappings().all()
    for r in emp_rows:
        slot = by_key.get(r["bid"]) or by_key[unassigned_key]
        slot["employee_count"] = int(r["cnt"])

    proj_rows = (await conn.execute(text(
        "SELECT COALESCE(CAST(branch_id AS text), 'unassigned') AS bid, COUNT(*) AS cnt "
        "FROM projects WHERE tenant_id = :t AND archived_at IS NULL "
        "GROUP BY COALESCE(CAST(branch_id AS text), 'unassigned')"), {"t": tenant_id})).mappings().all()
    for r in proj_rows:
        slot = by_key.get(r["bid"]) or by_key[unassigned_key]
        slot["active_projects"] = int(r["cnt"])

    ct_rows = (await conn.execute(text(
        "SELECT COALESCE(CAST(c.branch_id AS text), 'unassigned') AS bid, COUNT(DISTINCT c.id) AS cnt, "
        "COALESCE(SUM(CASE c.billing_interval WHEN 'monthly' THEN cl.line_sum WHEN 'quarterly' THEN cl.line_sum / 3 "
        "WHEN 'yearly' THEN cl.line_sum / 12 ELSE 0 END), 0) AS mrr "
        "FROM contracts c LEFT JOIN ("
        "  SELECT contract_id, COALESCE(SUM(quantity * unit_price), 0) AS line_sum FROM contract_lines GROUP BY contract_id"
        ") cl ON cl.contract_id = c.id "
        "WHERE c.tenant_id = :t AND c.status = 'active' "
        "GROUP BY COALESCE(CAST(c.branch_id AS text), 'unassigned')"), {"t": tenant_id})).mappings().all()
    for r in ct_rows:
        slot = by_key.get(r["bid"]) or by_key[unassigned_key]
        slot["active_contracts"] = int(r["cnt"])
        slot["mrr"] = _q(r["mrr"])

    open_rows = (await conn.execute(text(
        "SELECT COALESCE(CAST(i.branch_id AS text), 'unassigned') AS bid, "
        "COALESCE(SUM(GREATEST(i.total_gross - COALESCE(p.paid, 0), 0)), 0) AS open_amt "
        "FROM invoices i LEFT JOIN ("
        "  SELECT invoice_id, SUM(amount) AS paid FROM payments WHERE tenant_id = :t AND reversed_at IS NULL GROUP BY invoice_id"
        ") p ON p.invoice_id = i.id "
        "WHERE i.tenant_id = :t AND i.status = 'issued' AND i.kind = 'invoice' AND i.cancelled_by IS NULL "
        "GROUP BY COALESCE(CAST(i.branch_id AS text), 'unassigned')"), {"t": tenant_id})).mappings().all()
    for r in open_rows:
        slot = by_key.get(r["bid"]) or by_key[unassigned_key]
        slot["open_receivables"] = _q(r["open_amt"])

    items = [s for k, s in by_key.items() if k != unassigned_key or any(
        s[f] != 0 for f in ("revenue_net", "expenses_net", "payroll_cost", "employee_count", "active_projects", "active_contracts",
                            "open_receivables"))]
    total_rev = sum((s["revenue_net"] for s in items), start=ZERO)
    total_exp = sum((s["expenses_net"] for s in items), start=ZERO)
    total_pay = sum((s["payroll_cost"] for s in items), start=ZERO)
    total_mrr = sum((s["mrr"] for s in items), start=ZERO)
    total_open = sum((s["open_receivables"] for s in items), start=ZERO)

    for s in items:
        s["profit"] = _q(s["revenue_net"] - s["expenses_net"] - s["payroll_cost"])
        s["margin_pct"] = _q(s["profit"] / s["revenue_net"] * 100) if s["revenue_net"] > 0 else ZERO
        s["share_revenue_pct"] = _q(s["revenue_net"] / total_rev * 100) if total_rev > 0 else ZERO

    months = _month_keys(start, end)
    m_rev = (await conn.execute(text(
        "SELECT to_char(issue_date, 'YYYY-MM') AS m, COALESCE(CAST(branch_id AS text), 'unassigned') AS bid, "
        "COALESCE(SUM(total_net), 0) AS net FROM invoices WHERE tenant_id = :t AND status = 'issued' "
        "AND issue_date BETWEEN :s AND :e GROUP BY 1, 2"), {"t": tenant_id, "s": start, "e": end})).mappings().all()
    m_exp = (await conn.execute(text(
        "SELECT to_char(receipt_date, 'YYYY-MM') AS m, COALESCE(CAST(branch_id AS text), 'unassigned') AS bid, "
        "COALESCE(SUM(expense_amount), 0) AS net FROM receipts WHERE tenant_id = :t AND status = 'booked' "
        "AND receipt_date BETWEEN :s AND :e GROUP BY 1, 2"), {"t": tenant_id, "s": start, "e": end})).mappings().all()
    rev_map = {(r["m"], r["bid"]): _q(r["net"]) for r in m_rev}
    exp_map = {(r["m"], r["bid"]): _q(r["net"]) for r in m_exp}
    monthly = [{
        "month": m,
        "by_branch": {s["id"]: {"revenue": rev_map.get((m, s["id"]), ZERO), "expenses": exp_map.get((m, s["id"]), ZERO)} for s in items},
    } for m in months]

    total_profit = _q(total_rev - total_exp - total_pay)
    return {
        "from": start, "to": end,
        "branches": items,
        "monthly": monthly,
        "totals": {
            "revenue_net": total_rev, "expenses_net": total_exp, "payroll_cost": total_pay,
            "profit": total_profit,
            "margin_pct": _q(total_profit / total_rev * 100) if total_rev > 0 else ZERO,
            "mrr": total_mrr, "open_receivables": total_open,
            "employees": sum(s["employee_count"] for s in items),
            "projects": sum(s["active_projects"] for s in items),
        },
    }


async def branch_report(conn: AsyncConnection, tenant_id: UUID, branch_id: str, start: dt.date, end: dt.date) -> dict[str, Any]:
    """Detailanalyse einer einzelnen Niederlassung (oder 'unassigned' für nicht zugeordnete Posten) ohne Voll-Scan aller Standorte."""
    p_start, p_end = f"{start:%Y-%m}", f"{end:%Y-%m}"
    if branch_id == "unassigned":
        branch: dict[str, Any] = {"id": "unassigned", "code": "–", "name": "Zentrale / Ohne Zuordnung", "city": None,
                                  "color": "#64748b", "is_headquarters": False}
        cond_i, cond_r, cond_e, cond_c, cond_p = (
            "i.branch_id IS NULL", "r.branch_id IS NULL", "e.branch_id IS NULL", "c.branch_id IS NULL", "p.branch_id IS NULL"
        )
        params: dict[str, Any] = {"t": tenant_id, "s": start, "e": end, "ps": p_start, "pe": p_end}
    else:
        bid = UUID(branch_id)
        branch = await get_branch(conn, tenant_id, bid)
        cond_i, cond_r, cond_e, cond_c, cond_p = (
            "i.branch_id = :b", "r.branch_id = :b", "e.branch_id = :b", "c.branch_id = :b", "p.branch_id = :b"
        )
        params = {"t": tenant_id, "s": start, "e": end, "ps": p_start, "pe": p_end, "b": bid}

    top_customers = [dict(r) for r in (await conn.execute(text(
        "SELECT COALESCE(c.company_name, trim(coalesce(c.first_name,'') || ' ' || coalesce(c.last_name,''))) AS name, "
        f"COUNT(*) AS count, COALESCE(SUM(i.total_net), 0) AS revenue_net FROM invoices i JOIN customers c ON c.id = i.customer_id "
        f"WHERE i.tenant_id = :t AND i.status = 'issued' AND i.issue_date BETWEEN :s AND :e AND {cond_i} "
        "GROUP BY 1 ORDER BY revenue_net DESC LIMIT 10"), params)).mappings()]

    by_category = [dict(r) for r in (await conn.execute(text(
        f"SELECT r.category, COUNT(*) AS count, COALESCE(SUM(r.expense_amount), 0) AS amount "
        f"FROM receipts r WHERE r.tenant_id = :t AND r.status = 'booked' AND r.receipt_date BETWEEN :s AND :e AND {cond_r} "
        "GROUP BY r.category ORDER BY amount DESC"), params)).mappings()]

    employees = [dict(r) for r in (await conn.execute(text(
        f"SELECT e.id, e.first_name || ' ' || e.last_name AS name, e.employment_type AS kind, e.gross_month, "
        f"(e.archived_at IS NULL) AS active "
        f"FROM employees e WHERE e.tenant_id = :t AND {cond_e} ORDER BY (e.archived_at IS NULL) DESC, e.last_name"), params)).mappings()]

    contracts = [dict(r) for r in (await conn.execute(text(
        f"SELECT c.id, c.number, c.title, COALESCE(cl.line_sum, 0) AS amount_net, c.billing_interval, c.status "
        f"FROM contracts c LEFT JOIN ("
        f"  SELECT contract_id, COALESCE(SUM(quantity * unit_price), 0) AS line_sum FROM contract_lines GROUP BY contract_id"
        f") cl ON cl.contract_id = c.id "
        f"WHERE c.tenant_id = :t AND c.status = 'active' AND {cond_c} ORDER BY amount_net DESC LIMIT 20"),
        params)).mappings()]

    # Kennzahlen gezielt für diese eine Niederlassung berechnen (kein vollständiger analytics()-Scan)
    rev_row = (await conn.execute(text(
        f"SELECT COALESCE(SUM(i.total_net), 0) AS net, COALESCE(SUM(i.total_gross), 0) AS gross, COUNT(*) AS cnt "
        f"FROM invoices i WHERE i.tenant_id = :t AND i.status = 'issued' AND i.issue_date BETWEEN :s AND :e AND {cond_i}"),
        params)).mappings().one()
    total_company_rev = _q(await conn.scalar(text(
        "SELECT COALESCE(SUM(total_net), 0) FROM invoices WHERE tenant_id = :t AND status = 'issued' AND issue_date BETWEEN :s AND :e"),
        {"t": tenant_id, "s": start, "e": end}))
    exp_row = (await conn.execute(text(
        f"SELECT COALESCE(SUM(r.expense_amount), 0) AS net, COUNT(*) AS cnt "
        f"FROM receipts r WHERE r.tenant_id = :t AND r.status = 'booked' AND r.receipt_date BETWEEN :s AND :e AND {cond_r}"),
        params)).mappings().one()
    pay_cost = _q(await conn.scalar(text(
        f"SELECT COALESCE(SUM(p.employer_cost), 0) FROM payslips p "
        f"JOIN payroll_runs r ON r.id = p.run_id JOIN employees e ON e.id = p.employee_id "
        f"WHERE p.tenant_id = :t AND r.period BETWEEN :ps AND :pe AND r.status = 'approved' AND {cond_e}"), params))
    emp_count = int(await conn.scalar(text(
        f"SELECT COUNT(*) FROM employees e WHERE e.tenant_id = :t AND e.archived_at IS NULL "
        f"AND (e.exit_date IS NULL OR e.exit_date >= :s) AND {cond_e}"), params) or 0)
    proj_count = int(await conn.scalar(text(
        f"SELECT COUNT(*) FROM projects p WHERE p.tenant_id = :t AND p.archived_at IS NULL AND {cond_p}"), params) or 0)
    ct_row = (await conn.execute(text(
        f"SELECT COUNT(DISTINCT c.id) AS cnt, "
        f"COALESCE(SUM(CASE c.billing_interval WHEN 'monthly' THEN cl.line_sum WHEN 'quarterly' THEN cl.line_sum / 3 "
        f"WHEN 'yearly' THEN cl.line_sum / 12 ELSE 0 END), 0) AS mrr "
        f"FROM contracts c LEFT JOIN ("
        f"  SELECT contract_id, COALESCE(SUM(quantity * unit_price), 0) AS line_sum FROM contract_lines GROUP BY contract_id"
        f") cl ON cl.contract_id = c.id "
        f"WHERE c.tenant_id = :t AND c.status = 'active' AND {cond_c}"), params)).mappings().one()
    open_rec = _q(await conn.scalar(text(
        f"SELECT COALESCE(SUM(GREATEST(i.total_gross - COALESCE(p.paid, 0), 0)), 0) "
        f"FROM invoices i LEFT JOIN ("
        f"  SELECT invoice_id, SUM(amount) AS paid FROM payments WHERE tenant_id = :t AND reversed_at IS NULL GROUP BY invoice_id"
        f") p ON p.invoice_id = i.id "
        f"WHERE i.tenant_id = :t AND i.status = 'issued' AND i.kind = 'invoice' AND i.cancelled_by IS NULL AND {cond_i}"), params))

    revenue_net = _q(rev_row["net"])
    expenses_net = _q(exp_row["net"])
    profit = _q(revenue_net - expenses_net - pay_cost)
    own: dict[str, Any] = {
        "id": branch_id,
        "code": branch.get("code"),
        "name": branch.get("name"),
        "city": branch.get("city"),
        "color": branch.get("color") or "#64748b",
        "is_headquarters": bool(branch.get("is_headquarters")),
        "revenue_net": revenue_net,
        "revenue_gross": _q(rev_row["gross"]),
        "invoice_count": int(rev_row["cnt"]),
        "expenses_net": expenses_net,
        "receipt_count": int(exp_row["cnt"]),
        "payroll_cost": pay_cost,
        "employee_count": emp_count,
        "active_projects": proj_count,
        "active_contracts": int(ct_row["cnt"]),
        "mrr": _q(ct_row["mrr"]),
        "open_receivables": open_rec,
        "profit": profit,
        "margin_pct": _q(profit / revenue_net * 100) if revenue_net > 0 else ZERO,
        "share_revenue_pct": _q(revenue_net / total_company_rev * 100) if total_company_rev > 0 else ZERO,
    }

    months = _month_keys(start, end)
    m_rev = {
        r["m"]: _q(r["net"])
        for r in (await conn.execute(text(
            f"SELECT to_char(i.issue_date, 'YYYY-MM') AS m, COALESCE(SUM(i.total_net), 0) AS net "
            f"FROM invoices i WHERE i.tenant_id = :t AND i.status = 'issued' AND i.issue_date BETWEEN :s AND :e AND {cond_i} "
            "GROUP BY 1"), params)).mappings()
    }
    m_exp = {
        r["m"]: _q(r["net"])
        for r in (await conn.execute(text(
            f"SELECT to_char(r.receipt_date, 'YYYY-MM') AS m, COALESCE(SUM(r.expense_amount), 0) AS net "
            f"FROM receipts r WHERE r.tenant_id = :t AND r.status = 'booked' AND r.receipt_date BETWEEN :s AND :e AND {cond_r} "
            "GROUP BY 1"), params)).mappings()
    }
    monthly = [{"month": m, "revenue": m_rev.get(m, ZERO), "expenses": m_exp.get(m, ZERO)} for m in months]
    return {
        "branch": branch, "from": start, "to": end, "summary": own, "monthly": monthly,
        "top_customers": top_customers, "expenses_by_category": by_category, "employees": employees, "contracts": contracts,
    }
