"""Steuerauswertung: Umsatzsteuer-Voranmeldung (Soll- und Ist-Versteuerung § 20 UStG), Jahresübersicht mit EÜR/Bilanz, Steuerkalender.

Unterstützt:
- **Soll-Versteuerung (§ 16 UStG):** Ausgangsumsätze nach festgeschriebenem Voranmeldungszeitraum (``invoices.vat_period``).
- **Ist-Versteuerung (§ 20 UStG):** Ausgangsumsätze nach tatsächlichem Zahlungseingang (``payments.paid_on``),
  anteilig bei Teilzahlungen. Vorsteuer und §-13b-Reverse-Charge entstehen wie gesetzlich vorgesehen bei Leistungs-/Belegeingang.
- **Kleinunternehmerregelung (§ 19 UStG):** Keine reguläre UStVA, kein Ausweis leerer Vorsteuer-Kennzahlen (Kz 66 = 0 €),
  Überwachung der Umsatzgrenzen (25.000 € Vorjahr / 100.000 € laufendes Jahr).
- **EÜR (§ 4 Abs. 3 EStG) vs. Bilanz:** Ertragsteuerschätzung nutzt bei aktivierter EÜR den tatsächlichen Zufluss/Abfluss.
"""

from __future__ import annotations

import datetime as dt
import re
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import ROUND_DOWN, Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.money import ZERO, round_cent
from app.domain.tax_calendar import deadlines
from app.domain.tax_rates import estimate_income_taxes

_SPEC = re.compile(r"^(20\d{2})-(0[1-9]|1[0-2]|Q[1-4])$")

KZ_LABELS: dict[str, str] = {
    "41": "Innergemeinschaftliche Lieferungen an Abnehmer mit USt-IdNr.",
    "21": "Nicht steuerbare sonstige Leistungen (EU, § 18b) – Leistungsempfänger schuldet die Steuer",
    "45": "Übrige nicht steuerbare Umsätze (Leistungsort nicht im Inland)",
    "81": "Steuerpflichtige Umsätze 19 %",
    "86": "Steuerpflichtige Umsätze 7 %",
    "89": "Innergemeinschaftliche Erwerbe 19 %",
    "46": "Leistungen von EU-Unternehmern (§ 13b Abs. 1) – Bemessungsgrundlage",
    "47": "Leistungen von EU-Unternehmern (§ 13b Abs. 1) – Steuer",
    "84": "Andere Leistungen (§ 13b Abs. 2) – Bemessungsgrundlage",
    "85": "Andere Leistungen (§ 13b Abs. 2) – Steuer",
    "66": "Vorsteuer aus Rechnungen anderer Unternehmer",
    "61": "Vorsteuer aus innergemeinschaftlichem Erwerb",
    "62": "Entstandene Einfuhrumsatzsteuer",
    "67": "Vorsteuer aus Leistungen nach § 13b",
    "39": "Abzug der festgesetzten Sondervorauszahlung (Dauerfristverlängerung)",
    "83": "Verbleibende Umsatzsteuer-Vorauszahlung / Überschuss (−)",
}
FORM_RATES = {"81": Decimal("19"), "86": Decimal("7"), "89": Decimal("19")}


class PeriodSpecError(ValueError):
    pass


def months_for(spec: str) -> list[str]:
    m = _SPEC.fullmatch(spec)
    if not m:
        raise PeriodSpecError("Zeitraum im Format JJJJ-MM oder JJJJ-Q1 … JJJJ-Q4 angeben")
    year, part = m.group(1), m.group(2)
    if part.startswith("Q"):
        q = int(part[1])
        return [f"{year}-{mm:02d}" for mm in (3 * q - 2, 3 * q - 1, 3 * q)]
    return [f"{year}-{part}"]


def _period_end_date(months: list[str]) -> dt.date:
    y, m = (int(x) for x in months[-1].split("-"))
    nxt = (dt.date(y, m, 28) + dt.timedelta(days=4)).replace(day=1)
    return nxt - dt.timedelta(days=1)


def truncate_euro(value: Decimal) -> Decimal:
    return value.to_integral_value(rounding=ROUND_DOWN)


@dataclass
class _Acc:
    base: Decimal = ZERO
    tax: Decimal = ZERO
    items: list[dict[str, Any]] = field(default_factory=list)


async def _issued_invoices(conn: AsyncConnection, tenant_id: UUID, months: list[str]) -> list[dict[str, Any]]:
    result = await conn.execute(text(
        "SELECT id, number, kind, issue_date, vat_period, total_net, total_tax, total_gross, snapshot FROM invoices "
        "WHERE tenant_id = :t AND status = 'issued' AND vat_period = ANY(:m) ORDER BY number"), {"t": tenant_id, "m": months})
    return [dict(r) for r in result.mappings()]


async def _paid_invoices_cash(conn: AsyncConnection, tenant_id: UUID, months: list[str]) -> list[dict[str, Any]]:
    """Zahlungseingänge im Zeitraum für die Ist-Versteuerung (§ 20 UStG), inkl. zugehörigem Rechnungs-Snapshot."""
    start = dt.date.fromisoformat(f"{months[0]}-01")
    end = _period_end_date(months)
    result = await conn.execute(text(
        "SELECT p.id AS payment_id, p.paid_on, p.amount, p.amount_eur, "
        "i.id, i.number, i.kind, i.issue_date, i.total_gross, i.snapshot "
        "FROM payments p JOIN invoices i ON i.id = p.invoice_id "
        "WHERE p.tenant_id = :t AND p.reversed_at IS NULL AND i.status = 'issued' "
        "AND p.paid_on BETWEEN :s AND :e ORDER BY p.paid_on, i.number"),
        {"t": tenant_id, "s": start, "e": end})
    return [dict(r) for r in result.mappings()]


async def _booked_receipts(conn: AsyncConnection, tenant_id: UUID, months: list[str]) -> list[dict[str, Any]]:
    result = await conn.execute(text(
        "SELECT r.id, r.receipt_date, r.vat_period, r.description, r.tax_case, r.net_amount, r.tax_amount, r.input_tax_amount, "
        "r.rc_tax_amount, r.expense_amount, r.deductible_amount, s.name AS supplier_name FROM receipts r "
        "JOIN suppliers s ON s.id = r.supplier_id WHERE r.tenant_id = :t AND r.status = 'booked' AND r.vat_period = ANY(:m) "
        "ORDER BY r.receipt_date"), {"t": tenant_id, "m": months})
    return [dict(r) for r in result.mappings()]


def _accumulate_breakdown(
    acc: dict[str, _Acc],
    *,
    breakdown: list[dict[str, Any]],
    fx: Any,
    ratio: Decimal,
    item_id: str,
    ref: str,
    date_val: dt.date,
) -> None:
    from app.domain.international import to_eur

    for group in breakdown:
        base_eur = to_eur(group["taxable_amount"], fx) if fx else Decimal(group["taxable_amount"])
        tax_eur = to_eur(group["tax_amount"], fx) if fx else Decimal(group["tax_amount"])
        if ratio != Decimal("1"):
            base_eur = round_cent(base_eur * ratio)
            tax_eur = round_cent(tax_eur * ratio)
        rate = Decimal(group["rate"])
        if group["category"] in ("K", "AE", "O"):
            ekz = {"K": "41", "AE": "21", "O": "45"}[group["category"]]
            acc[ekz].base += base_eur
            acc[ekz].items.append({"type": "invoice", "id": item_id, "ref": ref, "date": date_val,
                                   "base": str(base_eur), "tax": "0.00"})
            continue
        kz = "81" if rate == 19 else "86" if rate == 7 else None
        if kz is None or group["category"] != "S":
            continue
        a = acc[kz]
        a.base += base_eur
        a.tax += tax_eur
        a.items.append({"type": "invoice", "id": item_id, "ref": ref, "date": date_val,
                        "base": str(base_eur), "tax": str(tax_eur)})


async def ustva(conn: AsyncConnection, tenant_id: UUID, spec: str) -> dict[str, Any]:
    months = months_for(spec)
    period_end = _period_end_date(months)
    settings = await company_tax_settings(conn, tenant_id, on=period_end)
    small_biz = bool(settings["small_business"])
    cash_vat = bool(settings["vat_cash_accounting"]) and not small_biz
    acc: dict[str, _Acc] = defaultdict(_Acc)

    if cash_vat:
        # Ist-Versteuerung (§ 20 UStG): Umsatzsteuer entsteht erst mit Zahlungseingang (anteilig bei Teilzahlungen)
        for p in await _paid_invoices_cash(conn, tenant_id, months):
            snap = p["snapshot"]
            gross = Decimal(p["total_gross"] or 0)
            paid = Decimal(p["amount"] or 0)
            ratio = (paid / gross) if gross else Decimal("0")
            if ratio == 0:
                continue
            _accumulate_breakdown(
                acc,
                breakdown=snap.get("tax_breakdown") or [],
                fx=snap.get("exchange_rate"),
                ratio=ratio,
                item_id=str(p["id"]),
                ref=f"{p['number']} (Zahlung)",
                date_val=p["paid_on"],
            )
    else:
        for inv in await _issued_invoices(conn, tenant_id, months):
            snap = inv["snapshot"]
            _accumulate_breakdown(
                acc,
                breakdown=snap.get("tax_breakdown") or [],
                fx=snap.get("exchange_rate"),
                ratio=Decimal("1"),
                item_id=str(inv["id"]),
                ref=str(inv["number"]),
                date_val=inv["issue_date"],
            )

    for r in await _booked_receipts(conn, tenant_id, months):
        item = {"type": "receipt", "id": str(r["id"]), "ref": f"{r['supplier_name']}: {r['description']}",
                "date": r["receipt_date"], "base": str(r["net_amount"])}
        case = r["tax_case"]
        inp_tax = Decimal(r["input_tax_amount"] or 0)
        rc_tax = Decimal(r["rc_tax_amount"] or 0)
        if case in ("IN_DE_19", "IN_DE_7", "IN_BEWIRTUNG"):
            if inp_tax != 0:
                acc["66"].tax += inp_tax
                acc["66"].items.append({**item, "tax": str(inp_tax)})
        elif case == "IN_EINFUHR":
            if inp_tax != 0:
                acc["62"].tax += inp_tax
                acc["62"].items.append({**item, "tax": str(inp_tax)})
        elif case in ("IN_13B_EU_SERVICE", "IN_13B_DRITTLAND_SERVICE"):
            base_kz, tax_kz = ("46", "47") if case == "IN_13B_EU_SERVICE" else ("84", "85")
            acc[base_kz].base += r["net_amount"]
            acc[base_kz].items.append({**item, "tax": str(rc_tax)})
            acc[tax_kz].tax += rc_tax
            if inp_tax != 0:
                acc["67"].tax += inp_tax
                acc["67"].items.append({**item, "tax": str(inp_tax)})
        elif case == "IN_IG_ERWERB":
            acc["89"].base += r["net_amount"]
            acc["89"].tax += rc_tax
            acc["89"].items.append({**item, "tax": str(rc_tax)})
            if inp_tax != 0:
                acc["61"].tax += inp_tax
                acc["61"].items.append({**item, "tax": str(inp_tax)})

    lines: list[dict[str, Any]] = []
    output_tax = ZERO
    input_tax = ZERO
    for kz in ("41", "21", "45", "81", "86", "89", "46", "47", "84", "85", "66", "61", "62", "67"):
        entry = acc.get(kz)
        if entry is None:
            continue
        line: dict[str, Any] = {"kz": kz, "label": KZ_LABELS[kz], "items": entry.items}
        if kz in FORM_RATES:
            base = truncate_euro(entry.base)
            form_tax = round_cent(base * FORM_RATES[kz] / 100)
            line.update(base=base, tax=form_tax, tax_exact=entry.tax, rounding_difference=form_tax - entry.tax)
            output_tax += form_tax
        elif kz in ("46", "84", "41", "21", "45"):
            line.update(base=truncate_euro(entry.base))
        elif kz in ("47", "85"):
            line.update(tax=entry.tax)
            output_tax += entry.tax
        else:
            line.update(tax=entry.tax)
            input_tax += entry.tax
        lines.append(line)
    payable = output_tax - input_tax
    if months[-1].endswith("-12"):
        # Dauerfristverlängerung: die gezahlte Sondervorauszahlung wird in der letzten Voranmeldung des Jahres angerechnet
        svz = await conn.scalar(text("SELECT COALESCE(sum(amount), 0) FROM tax_prepayments WHERE tenant_id = :t AND tax = 'ust_svz' "
                                     "AND year = :y AND paid_on IS NOT NULL"), {"t": tenant_id, "y": int(months[-1][:4])})
        if svz:
            lines.append({"kz": "39", "label": KZ_LABELS["39"], "tax": Decimal(svz), "items": []})
            payable -= Decimal(svz)
    lines.append({"kz": "83", "label": KZ_LABELS["83"], "tax": payable, "items": []})
    return {
        "period": spec,
        "months": months,
        "lines": lines,
        "output_tax": output_tax,
        "input_tax": input_tax,
        "payable": payable,
        "small_business": small_biz,
        "vat_cash_accounting": cash_vat,
        "small_business_note": (
            "Kleinunternehmerregelung (§ 19 UStG): Reguläre USt-Voranmeldungen entfallen; "
            "eine Meldung ist nur bei §-13b-Reverse-Charge-Belegen oder innergemeinschaftlichem Erwerb nötig."
            if small_biz else None
        ),
    }


async def company_tax_settings(conn: AsyncConnection, tenant_id: UUID, *, on: dt.date | None = None) -> dict[str, Any]:
    """Rechtsform- und Steuereinstellungen des Mandanten zum Stichtag ``on`` (Standard: jüngstes Profil)."""
    if on is not None:
        row = (await conn.execute(
            text(
                "SELECT legal_form, small_business, accounting_method, vat_cash_accounting "
                "FROM company_profiles WHERE tenant_id = :t AND valid_from <= :on ORDER BY valid_from DESC LIMIT 1"
            ),
            {"t": tenant_id, "on": on},
        )).mappings().one_or_none()
        if row is None:
            # Rückfall auf das älteste bekannte Profil, falls Stichtag vor dem ersten valid_from liegt
            row = (await conn.execute(
                text(
                    "SELECT legal_form, small_business, accounting_method, vat_cash_accounting "
                    "FROM company_profiles WHERE tenant_id = :t ORDER BY valid_from ASC LIMIT 1"
                ),
                {"t": tenant_id},
            )).mappings().one_or_none()
    else:
        row = (await conn.execute(
            text(
                "SELECT legal_form, small_business, accounting_method, vat_cash_accounting "
                "FROM company_profiles WHERE tenant_id = :t ORDER BY valid_from DESC LIMIT 1"
            ),
            {"t": tenant_id},
        )).mappings().one_or_none()
    if row is None:
        return {
            "legal_form": "UG (haftungsbeschränkt)",
            "small_business": False,
            "accounting_method": "bilanz",
            "vat_cash_accounting": False,
        }
    return {
        "legal_form": str(row["legal_form"]),
        "small_business": bool(row["small_business"]),
        "accounting_method": str(row["accounting_method"] or "bilanz"),
        "vat_cash_accounting": bool(row["vat_cash_accounting"]),
    }


async def _euer_summary(conn: AsyncConnection, tenant_id: UUID, year: int) -> dict[str, Decimal]:
    """Einnahmen-Überschuss-Rechnung (§ 4 Abs. 3 EStG) nach Zufluss-/Abflussprinzip (Zahlungsdatum)."""
    start, end = dt.date(year, 1, 1), dt.date(year, 12, 31)
    cash_in = Decimal(await conn.scalar(
        text(
            "SELECT COALESCE(SUM(COALESCE(p.amount_eur, p.amount)), 0) FROM payments p "
            "WHERE p.tenant_id = :t AND p.reversed_at IS NULL AND p.paid_on BETWEEN :s AND :e"
        ),
        {"t": tenant_id, "s": start, "e": end},
    ))
    rc_row = (await conn.execute(
        text(
            "SELECT COALESCE(SUM(expense_amount), 0) AS exp, COALESCE(SUM(deductible_amount), 0) AS ded "
            "FROM receipts WHERE tenant_id = :t AND status = 'booked' AND paid_on BETWEEN :s AND :e"
        ),
        {"t": tenant_id, "s": start, "e": end},
    )).mappings().one()
    cash_out = Decimal(rc_row["exp"])
    cash_out_deductible = Decimal(rc_row["ded"])
    return {
        "cash_in": cash_in,
        "cash_out": cash_out,
        "cash_out_deductible": cash_out_deductible,
        "profit": cash_in - cash_out,
    }


async def year_overview(conn: AsyncConnection, tenant_id: UUID, year: int, *, trade_tax_multiplier: int,
                        is_ug: bool | None = None, legal_form: str | None = None) -> dict[str, Any]:
    from app.domain.legal_forms import is_ug as _is_ug_form
    from app.domain.legal_forms import kleinunternehmer_threshold_status

    cfg = await company_tax_settings(conn, tenant_id, on=dt.date(year, 12, 31))
    form = legal_form or cfg["legal_form"]
    if legal_form is None and is_ug is not None and cfg["legal_form"] == "UG (haftungsbeschränkt)" and not is_ug:
        form = "GmbH"
    ug_flag = _is_ug_form(form) if is_ug is None else is_ug

    months = [f"{year}-{m:02d}" for m in range(1, 13)]
    per_month: dict[str, dict[str, Decimal]] = {
        m: {"revenue": ZERO, "output_tax": ZERO, "expense": ZERO, "deductible": ZERO, "input_tax": ZERO, "rc_tax": ZERO}
        for m in months
    }
    # Schlanke SQL-Aggregation ohne Laden von snapshot-JSONBs (B3)
    inv_rows = (await conn.execute(text(
        "SELECT vat_period, COALESCE(SUM(total_net), 0) AS rev, COALESCE(SUM(total_tax), 0) AS tax "
        "FROM invoices WHERE tenant_id = :t AND status = 'issued' AND vat_period = ANY(:m) GROUP BY vat_period"),
        {"t": tenant_id, "m": months})).mappings().all()
    for r in inv_rows:
        row = per_month[r["vat_period"]]
        row["revenue"] += Decimal(r["rev"])
        row["output_tax"] += Decimal(r["tax"])

    rc_rows = (await conn.execute(text(
        "SELECT vat_period, COALESCE(SUM(expense_amount), 0) AS exp, COALESCE(SUM(deductible_amount), 0) AS ded, "
        "COALESCE(SUM(input_tax_amount), 0) AS inp, COALESCE(SUM(rc_tax_amount), 0) AS rc "
        "FROM receipts WHERE tenant_id = :t AND status = 'booked' AND vat_period = ANY(:m) GROUP BY vat_period"),
        {"t": tenant_id, "m": months})).mappings().all()
    for r in rc_rows:
        row = per_month[r["vat_period"]]
        row["expense"] += Decimal(r["exp"])
        row["deductible"] += Decimal(r["ded"])
        row["input_tax"] += Decimal(r["inp"])
        row["rc_tax"] += Decimal(r["rc"])

    table = []
    totals = dict.fromkeys(("revenue", "output_tax", "expense", "deductible", "input_tax", "rc_tax"), ZERO)
    for m in months:
        row = per_month[m]
        for k, v in row.items():
            totals[k] += v
        table.append({"month": m, **row, "profit": row["revenue"] - row["expense"],
                      "vat_payable": row["output_tax"] + row["rc_tax"] - row["input_tax"]})

    euer = await _euer_summary(conn, tenant_id, year)
    is_euer = cfg["accounting_method"] == "euer"
    tax_lcf, commercial_lcf = await loss_carryforwards(
        conn, tenant_id, year, trade_tax_multiplier=trade_tax_multiplier, is_ug=ug_flag, legal_form=form,
        accounting_method=cfg["accounting_method"],
    )
    # K3: Bei aktivierter EÜR (§ 4 Abs. 3 EStG) richtet sich die Ertragsteuerschätzung nach Zufluss/Abfluss
    est_rev = euer["cash_in"] if is_euer else totals["revenue"]
    est_exp = euer["cash_out"] if is_euer else totals["expense"]
    est_ded = euer["cash_out_deductible"] if is_euer else totals["deductible"]
    estimate = estimate_income_taxes(
        year=year, revenue=est_rev, expense=est_exp,
        deductible=est_ded, trade_tax_multiplier=Decimal(trade_tax_multiplier),
        is_ug=ug_flag, legal_form=form, tax_loss_carryforward=tax_lcf, commercial_loss_carryforward=commercial_lcf,
    )
    vat_payable = totals["output_tax"] + totals["rc_tax"] - totals["input_tax"]
    prev_rev, _, _ = await _year_base(conn, tenant_id, year - 1)
    ku_status = kleinunternehmer_threshold_status(prev_rev, totals["revenue"])
    return {
        "year": year,
        "legal_form": form,
        "small_business": cfg["small_business"],
        "accounting_method": cfg["accounting_method"],
        "vat_cash_accounting": cfg["vat_cash_accounting"],
        "kleinunternehmer": ku_status,
        "euer": euer,
        "months": table,
        "totals": {**totals, "profit": totals["revenue"] - totals["expense"], "vat_payable": vat_payable},
        "income_tax": {
            "profit_before_tax": estimate.profit_before_tax, "taxable_income": estimate.taxable_income,
            "kst_rate": estimate.kst_rate, "kst": estimate.kst, "est": estimate.est,
            "solz": estimate.solz, "gewst_base": estimate.gewst_base, "gewst": estimate.gewst,
            "gewst_credit": estimate.gewst_credit, "gewst_allowance": estimate.gewst_allowance,
            "tax_regime": estimate.tax_regime, "tax_basis": "euer" if is_euer else "bilanz",
            "total": estimate.total, "profit_after_tax": estimate.profit_after_tax,
            "ug_reserve": estimate.ug_reserve, "trade_tax_multiplier": trade_tax_multiplier,
            "tax_loss_carryforward": tax_lcf, "tax_loss_used": estimate.tax_loss_used,
            "commercial_loss_carryforward": commercial_lcf, "commercial_loss_used": estimate.commercial_loss_used,
        },
        "reserve_total": estimate.total + max(vat_payable, ZERO),
    }


async def _year_base(conn: AsyncConnection, tenant_id: UUID, year: int) -> tuple[Decimal, Decimal, Decimal]:
    """Schlanke Jahres-Aggregation per SQL ohne snapshot-JSONB."""
    prefix = f"{year}-%"
    revenue = Decimal(await conn.scalar(text(
        "SELECT COALESCE(SUM(total_net), 0) FROM invoices WHERE tenant_id = :t AND status = 'issued' AND vat_period LIKE :p"),
        {"t": tenant_id, "p": prefix}))
    rc = (await conn.execute(text(
        "SELECT COALESCE(SUM(expense_amount), 0) AS exp, COALESCE(SUM(deductible_amount), 0) AS ded "
        "FROM receipts WHERE tenant_id = :t AND status = 'booked' AND vat_period LIKE :p"),
        {"t": tenant_id, "p": prefix})).mappings().one()
    return revenue, Decimal(rc["exp"]), Decimal(rc["ded"])


async def loss_carryforwards(conn: AsyncConnection, tenant_id: UUID, year: int, *, trade_tax_multiplier: int,
                             is_ug: bool = True, legal_form: str | None = None,
                             accounting_method: str = "bilanz") -> tuple[Decimal, Decimal]:
    """Verlustvorträge zum Beginn von ``year`` aus allen Vorjahren (2 aggregierte SQL-Abfragen statt N×Jahre).

    ⚠️ Näherung ohne Eröffnungsbilanz: Verluste aus der Zeit vor OpenEmployed bitte mit dem Steuerberater abgleichen.
    """
    if accounting_method == "euer":
        rev_rows = (await conn.execute(text(
            "SELECT EXTRACT(YEAR FROM paid_on)::int AS y, COALESCE(SUM(COALESCE(amount_eur, amount)), 0) AS rev "
            "FROM payments WHERE tenant_id = :t AND reversed_at IS NULL AND paid_on < :cut GROUP BY 1"),
            {"t": tenant_id, "cut": dt.date(year, 1, 1)})).mappings().all()
        exp_rows = (await conn.execute(text(
            "SELECT EXTRACT(YEAR FROM paid_on)::int AS y, COALESCE(SUM(expense_amount), 0) AS exp, "
            "COALESCE(SUM(deductible_amount), 0) AS ded "
            "FROM receipts WHERE tenant_id = :t AND status = 'booked' AND paid_on < :cut GROUP BY 1"),
            {"t": tenant_id, "cut": dt.date(year, 1, 1)})).mappings().all()
    else:
        rev_rows = (await conn.execute(text(
            "SELECT LEFT(vat_period, 4)::int AS y, COALESCE(SUM(total_net), 0) AS rev "
            "FROM invoices WHERE tenant_id = :t AND status = 'issued' AND vat_period IS NOT NULL AND LEFT(vat_period, 4)::int < :y "
            "GROUP BY 1"), {"t": tenant_id, "y": year})).mappings().all()
        exp_rows = (await conn.execute(text(
            "SELECT LEFT(vat_period, 4)::int AS y, COALESCE(SUM(expense_amount), 0) AS exp, "
            "COALESCE(SUM(deductible_amount), 0) AS ded "
            "FROM receipts WHERE tenant_id = :t AND status = 'booked' AND vat_period IS NOT NULL AND LEFT(vat_period, 4)::int < :y "
            "GROUP BY 1"), {"t": tenant_id, "y": year})).mappings().all()

    rev_by_year = {int(r["y"]): Decimal(r["rev"]) for r in rev_rows if r["y"] is not None}
    exp_by_year = {int(r["y"]): (Decimal(r["exp"]), Decimal(r["ded"])) for r in exp_rows if r["y"] is not None}
    years = sorted(set(rev_by_year) | set(exp_by_year))
    if not years:
        return ZERO, ZERO
    tax_lcf = commercial_lcf = ZERO
    for y in range(years[0], year):
        revenue = rev_by_year.get(y, ZERO)
        expense, deductible = exp_by_year.get(y, (ZERO, ZERO))
        est = estimate_income_taxes(year=y, revenue=revenue, expense=expense, deductible=deductible,
                                    trade_tax_multiplier=Decimal(trade_tax_multiplier), is_ug=is_ug,
                                    legal_form=legal_form,
                                    tax_loss_carryforward=tax_lcf, commercial_loss_carryforward=commercial_lcf)
        raw_taxable = revenue - deductible
        tax_lcf = tax_lcf + (-raw_taxable) if raw_taxable < 0 else tax_lcf - est.tax_loss_used
        commercial_lcf = commercial_lcf + (-est.profit_after_tax) if est.profit_after_tax < 0 \
            else commercial_lcf - est.commercial_loss_used
    return tax_lcf, commercial_lcf


async def active_months(conn: AsyncConnection, tenant_id: UUID) -> set[str]:
    """Monate mit festgeschriebenen Rechnungen oder gebuchten Belegen."""
    result = await conn.execute(text(
        "SELECT vat_period FROM invoices WHERE tenant_id = :t AND status = 'issued' "
        "UNION SELECT vat_period FROM receipts WHERE tenant_id = :t AND status = 'booked'"), {"t": tenant_id})
    return {str(r[0]) for r in result if r[0]}


def calendar(year: int, *, filing: str, extension: bool, locked: set[str], active: set[str],
             today: dt.date, legal_form: str = "UG (haftungsbeschränkt)", small_business: bool = False) -> list[dict[str, Any]]:
    first_active = min(active) if active else None
    out = []
    for d in deadlines(year, filing=filing, extension=extension, legal_form=legal_form, small_business=small_business):  # type: ignore[arg-type]
        done = False
        is_active = False
        due_relevant = False
        if d.kind == "ustva" and d.period:
            months = months_for(d.period)
            done = all(m in locked for m in months)
            is_active = any(m in active for m in months)
            # Pflicht zur Abgabe ab dem ersten Monat mit Umsätzen/Belegen (auch Nullmeldungen danach)
            due_relevant = first_active is not None and months[-1] >= first_active
        out.append({"due": d.due, "kind": d.kind, "label": d.label, "period": d.period, "done": done,
                    "active": is_active, "overdue": d.kind == "ustva" and due_relevant and not done and d.due < today})
    return out
