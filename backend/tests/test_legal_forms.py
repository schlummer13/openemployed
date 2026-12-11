"""Tests für alle Rechtsformen (UG, GmbH, Einzelunternehmen, Freiberufler, GbR) und Kleinunternehmerregelung (§ 19 UStG)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from app.api.core_schemas import CompanyProfileIn
from app.domain.expenses import compute_expense
from app.domain.invoice_calc import LineInput, PriceMode, calculate_invoice
from app.domain.legal_forms import (
    ALL_LEGAL_FORMS,
    KLEINUNTERNEHMER_NOTE,
    director_label,
    has_trade_tax,
    is_corporation,
    kleinunternehmer_threshold_status,
    trade_tax_allowance,
)
from app.domain.tax_calendar import deadlines
from app.domain.tax_rates import estimate_income_taxes
from app.einvoice.cii import build_cii
from app.einvoice.pdf import render_html
from app.einvoice.validate import validate_einvoice
from app.services.accounting import default_expense_lines, invoice_lines, receipt_tax_lines
from app.services.invoices import build_snapshot
from app.services.masterdata import missing_invoice_fields

D = Decimal


def _base_profile(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "valid_from": dt.date(2026, 1, 1),
        "legal_name": "Max Mustermann Beratung",
        "legal_form": "Einzelunternehmen",
        "street": "Musterstraße 1",
        "postal_code": "40212",
        "city": "Düsseldorf",
        "managing_directors": ["Max Mustermann"],
        "tax_number": "103/5734/0815",
        "iban": "DE89370400440532013000",
        "email": "max@mustermann.de",
    }
    data.update(overrides)
    return data


# ───────────────────────── Firmenprofil & Rechtsformen ─────────────────────────

@pytest.mark.parametrize("form", ALL_LEGAL_FORMS)
def test_company_profile_accepts_all_five_legal_forms(form: str) -> None:
    name = f"Muster {form}" if is_corporation(form) else "Max Mustermann"
    prof = CompanyProfileIn(**_base_profile(legal_form=form, legal_name=name))
    assert prof.legal_form == form
    assert prof.accounting_method == ("bilanz" if is_corporation(form) else "euer")


def test_corporation_requires_legal_form_in_name_and_bilanz() -> None:
    with pytest.raises(ValidationError):
        CompanyProfileIn(**_base_profile(legal_form="GmbH", legal_name="Muster Software"))
    with pytest.raises(ValidationError):
        CompanyProfileIn(**_base_profile(legal_form="GmbH", legal_name="Muster GmbH", accounting_method="euer"))


def test_non_corporation_does_not_require_register_for_invoices() -> None:
    eu = _base_profile(legal_form="Einzelunternehmen", legal_name="Max Mustermann", small_business=True)
    assert missing_invoice_fields(eu) == []
    freiberufler = _base_profile(legal_form="Freiberufler", legal_name="Dr. Anna Beispiel")
    assert missing_invoice_fields(freiberufler) == []
    gbr = _base_profile(legal_form="GbR", legal_name="Müller & Meier GbR", managing_directors=["Müller", "Meier"])
    assert missing_invoice_fields(gbr) == []
    # UG/GmbH verlangen weiterhin Handelsregister
    gmbh = _base_profile(legal_form="GmbH", legal_name="Muster GmbH")
    assert "Registergericht und Handelsregisternummer" in missing_invoice_fields(gmbh)


def test_director_labels_and_trade_tax_rules() -> None:
    assert director_label("UG (haftungsbeschränkt)") == "Geschäftsführer"
    assert director_label("GmbH") == "Geschäftsführer"
    assert director_label("Einzelunternehmen") == "Inhaber"
    assert director_label("Freiberufler") == "Inhaber"
    assert director_label("GbR") == "Gesellschafter"
    assert has_trade_tax("Freiberufler") is False
    assert has_trade_tax("Einzelunternehmen") is True
    assert trade_tax_allowance("Einzelunternehmen") == D("24500.00")
    assert trade_tax_allowance("GbR") == D("24500.00")
    assert trade_tax_allowance("GmbH") == D("0.00")


# ───────────────────────── Kleinunternehmer: Rechnung, E-Rechnung & Buchhaltung ─────────────────────────

def test_kleinunternehmer_invoice_calc_einvoice_html_and_accounting() -> None:
    totals = calculate_invoice(
        [LineInput("Beratung Webdesign", D("10"), "HUR", D("85.00"), "OUT_KLEINUNTERNEHMER")],
        PriceMode.NET,
    )
    assert totals.total_net == D("850.00")
    assert totals.total_tax == D("0.00")
    assert totals.total_gross == D("850.00")
    assert totals.tax_breakdown[0].category.value == "E"
    assert totals.tax_breakdown[0].exemption_reason == KLEINUNTERNEHMER_NOTE

    seller = {
        "legal_name": "Max Mustermann – Design",
        "legal_form": "Freiberufler",
        "small_business": True,
        "accounting_method": "euer",
        "street": "Musterweg 1",
        "postal_code": "40212",
        "city": "Düsseldorf",
        "country_code": "DE",
        "register_court": None,
        "register_number": None,
        "managing_directors": ["Max Mustermann"],
        "tax_number": "103/5734/0815",
        "vat_id": None,
        "iban": "DE89370400440532013000",
        "bic": None,
        "bank_name": "Testbank",
        "email": "max@mustermann.de",
        "phone": None,
        "website": None,
    }
    buyer = {
        "customer_id": "c1", "number": "K-10001", "type": "b2b", "name": "Kunde GmbH",
        "company_name": "Kunde GmbH", "first_name": None, "last_name": None,
        "street": "Ring 2", "postal_code": "50667", "city": "Köln", "country_code": "DE",
        "email": "kunde@example.de", "vat_id": "DE123456789", "buyer_reference": None,
    }
    row = {
        "service_date_from": dt.date(2026, 6, 1), "service_date_to": dt.date(2026, 6, 15),
        "intro_text": None, "closing_text": None, "cancellation_reason": None,
    }
    snap = build_snapshot(
        kind="invoice", issue_date=dt.date(2026, 6, 16), due_date=dt.date(2026, 6, 30),
        row=row, totals=totals, seller=seller, buyer=buyer, cancels=None,
    )
    assert KLEINUNTERNEHMER_NOTE in snap["notes"]

    # EN 16931 XSD + Schematron Validierung muss für Kleinunternehmer-Rechnung fehlerfrei bestehen!
    xml = build_cii("RE-2026-00001", snap)
    warnings = validate_einvoice(xml)
    assert warnings == [], [(w.rule_id, w.text) for w in warnings]
    assert b"Inhaber: Max Mustermann" in xml
    assert b"Gesch\xc3\xa4ftsf\xc3\xbchrer" not in xml

    # HTML/PDF-Vorlage zeigt Inhaber & § 19 Hinweis ohne USt-Spalte
    html = render_html("RE-2026-00001", snap, logo_data_uri=None)
    assert "Inhaber: Max Mustermann" in html
    assert KLEINUNTERNEHMER_NOTE in html
    assert "Summe netto" not in html

    # Buchhaltung: SKR04 → 4185, SKR03 → 8195 (ohne USt-Zeile, Soll == Haben)
    for chart, expected_rev in (("SKR04", "4185"), ("SKR03", "8195")):
        lines = invoice_lines(chart, snap)
        assert sum((ln.debit for ln in lines), D(0)) == sum((ln.credit for ln in lines), D(0)) == D("850.00")
        assert any(ln.account == expected_rev and ln.credit == D("850.00") for ln in lines)


# ───────────────────────── Kleinunternehmer: Eingangsbelege & Buchhaltung ─────────────────────────

def test_kleinunternehmer_receipt_domestic_no_input_vat() -> None:
    amt = compute_expense("IN_DE_19", D("100.00"), D("19.00"), "software", small_business=True)
    assert amt.input_tax == D("0.00")
    assert amt.expense == D("119.00")
    assert amt.deductible == D("119.00")
    assert any("§ 19 UStG" in w for w in amt.warnings)

    receipt = {
        "tax_case": "IN_DE_19", "category": "software", "net_amount": amt.net, "tax_amount": amt.tax,
        "gross_amount": amt.gross, "input_tax_amount": amt.input_tax, "rc_tax_amount": amt.rc_tax,
        "supplier_name": "SaaS GmbH",
    }
    lines = receipt_tax_lines("SKR04", receipt, default_expense_lines("SKR04", receipt))
    assert sum((ln.debit for ln in lines), D(0)) == sum((ln.credit for ln in lines), D(0)) == D("119.00")
    assert not any(ln.account == "1406" for ln in lines)


def test_kleinunternehmer_receipt_bewirtung_70_percent_of_gross() -> None:
    amt = compute_expense("IN_BEWIRTUNG", D("100.00"), D("19.00"), "hospitality", small_business=True)
    assert amt.input_tax == D("0.00")
    assert amt.expense == D("119.00")
    assert amt.deductible == D("83.30")


def test_kleinunternehmer_receipt_reverse_charge_owes_vat_without_deduction() -> None:
    amt = compute_expense("IN_13B_EU_SERVICE", D("100.00"), D("0.00"), "hosting", small_business=True)
    assert amt.rc_tax == D("19.00")
    assert amt.input_tax == D("0.00")
    assert amt.expense == D("119.00")
    assert amt.deductible == D("119.00")

    receipt = {
        "tax_case": "IN_13B_EU_SERVICE", "category": "hosting", "net_amount": amt.net, "tax_amount": amt.tax,
        "gross_amount": amt.gross, "input_tax_amount": amt.input_tax, "rc_tax_amount": amt.rc_tax,
        "supplier_name": "Cloud IE Ltd",
    }
    lines = receipt_tax_lines("SKR04", receipt, default_expense_lines("SKR04", receipt))
    assert sum((ln.debit for ln in lines), D(0)) == sum((ln.credit for ln in lines), D(0)) == D("119.00")
    # 6348 nicht abziehbare Vorsteuer im Soll, 3837 USt § 13b im Haben, 3300 Verbindlichkeiten 100 € im Haben
    assert any(ln.account == "6348" and ln.debit == D("19.00") for ln in lines)
    assert any(ln.account == "3837" and ln.credit == D("19.00") for ln in lines)
    assert any(ln.account == "3300" and ln.credit == D("100.00") for ln in lines)


# ───────────────────────── Ertragsteuern je Rechtsform ─────────────────────────

def test_income_tax_by_legal_form() -> None:
    kwargs: dict[str, Any] = {
        "year": 2026,
        "revenue": D("60000"),
        "expense": D("10000"),
        "deductible": D("10000"),
        "trade_tax_multiplier": D("440"),
    }
    ug = estimate_income_taxes(**kwargs, legal_form="UG (haftungsbeschränkt)")
    gmbh = estimate_income_taxes(**kwargs, legal_form="GmbH")
    eu = estimate_income_taxes(**kwargs, legal_form="Einzelunternehmen")
    free = estimate_income_taxes(**kwargs, legal_form="Freiberufler")
    gbr = estimate_income_taxes(**kwargs, legal_form="GbR")

    # UG & GmbH: KSt 15 % + Soli + GewSt ohne Freibetrag; UG hat 25-%-Rücklage, GmbH nicht
    assert ug.kst == D("7500.00")
    assert ug.ug_reserve > 0
    assert gmbh.kst == D("7500.00")
    assert gmbh.ug_reserve == D("0.00")

    # Freiberufler: ESt nach § 32a, KEINE Gewerbesteuer, KEINE KSt, KEINE UG-Rücklage
    assert free.tax_regime == "freelancer"
    assert free.kst == D("0.00")
    assert free.gewst == D("0.00")
    assert free.est > 0
    assert free.ug_reserve == D("0.00")

    # Einzelunternehmen: 24.500 € GewSt-Freibetrag (auf 50.000 → 25.500 € Basis) + § 35 EStG Anrechnung
    assert eu.tax_regime == "sole_trade"
    assert eu.kst == D("0.00")
    assert eu.gewst_allowance == D("24500.00")
    assert eu.gewst_base == D("25500.00")
    assert eu.gewst > 0
    assert eu.gewst_credit > 0
    # Durch § 35 EStG Anrechnung ist die reine ESt des Einzelunternehmers niedriger als beim Freiberufler,
    # die Gesamtbelastung (bei Hebesatz 440 % > 400 %) leicht höher:
    assert eu.est < free.est
    assert eu.total > free.total

    # GbR: gleicher GewSt-Freibetrag, keine KSt/UG-Rücklage
    assert gbr.tax_regime == "gbr"
    assert gbr.gewst == eu.gewst
    assert gbr.ug_reserve == D("0.00")


# ───────────────────────── Kleinunternehmer-Grenzen & Steuerkalender ─────────────────────────

def test_kleinunternehmer_thresholds_2025_rules() -> None:
    ok = kleinunternehmer_threshold_status(D("18000"), D("40000"))
    assert not ok["warning"] and not ok["exceeded"]

    warn_prev = kleinunternehmer_threshold_status(D("21000"), D("15000"))
    assert warn_prev["warning"] and not warn_prev["exceeded"]

    exc_prev = kleinunternehmer_threshold_status(D("26000"), D("10000"))
    assert exc_prev["prev_exceeded"] and exc_prev["exceeded"]

    exc_curr = kleinunternehmer_threshold_status(D("15000"), D("105000"))
    assert exc_curr["current_exceeded"] and exc_curr["exceeded"]


def test_tax_calendar_adapts_to_legal_form_and_small_business() -> None:
    d_free_ku = deadlines(2026, filing="quarterly", extension=False, legal_form="Freiberufler", small_business=True)
    kinds = {d.kind for d in d_free_ku}
    assert kinds == {"est"}  # keine UStVA, keine GewSt, keine KSt

    d_eu = deadlines(2026, filing="quarterly", extension=False, legal_form="Einzelunternehmen", small_business=False)
    assert {d.kind for d in d_eu} == {"ustva", "est", "gewst"}

    d_gmbh = deadlines(2026, filing="monthly", extension=True, legal_form="GmbH", small_business=False)
    assert {d.kind for d in d_gmbh} == {"ustva", "svz", "kst", "gewst"}


def test_ist_versteuerung_partial_payment_proration() -> None:
    from collections import defaultdict

    from app.services.tax_report import _Acc, _accumulate_breakdown

    acc: dict[str, _Acc] = defaultdict(_Acc)
    # Rechnung über 1.190 € brutto (1.000 € netto + 190 € USt), davon 50 % (595 €) bezahlt → 500 € Netto, 95 € USt
    _accumulate_breakdown(
        acc,
        breakdown=[{"rate": "19", "category": "S", "taxable_amount": "1000.00", "tax_amount": "190.00"}],
        fx=None,
        ratio=D("0.5"),
        item_id="inv-1",
        ref="RE-2026-00010",
        date_val=dt.date(2026, 4, 15),
    )
    assert acc["81"].base == D("500.00")
    assert acc["81"].tax == D("95.00")
    assert len(acc["81"].items) == 1


def test_datev_maps_eu_and_third_country_tax_cases() -> None:
    from app.services.datev import DEFAULT_TAX_KEYS, _rate_case

    assert _rate_case(D("0"), "AE") == "OUT_EU_B2B_SERVICE"
    assert _rate_case(D("0"), "K") == "OUT_EU_B2B_GOODS"
    assert _rate_case(D("0"), "O") == "OUT_DRITTLAND_SERVICE"
    assert _rate_case(D("0"), "E") == "OUT_KLEINUNTERNEHMER"
    assert _rate_case(D("19"), "S") == "OUT_DE_19"
    for case in ("OUT_EU_B2B_SERVICE", "OUT_EU_B2B_GOODS", "OUT_DRITTLAND_SERVICE", "OUT_KLEINUNTERNEHMER"):
        assert case in DEFAULT_TAX_KEYS
        assert DEFAULT_TAX_KEYS[case][0] is not None
