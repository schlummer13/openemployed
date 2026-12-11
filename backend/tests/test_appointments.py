"""Unit-Tests für den Terminkalender (Validierung, Summenberechnung, ICS-Export)."""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.api.appointment_routes import AppointmentIn, AppointmentItemIn
from app.services.appointments import _decorate, render_ics

D = Decimal


def test_appointment_schema_sets_berlin_tz_and_validates_items() -> None:
    a = AppointmentIn(
        title="Beratungsgespräch",
        starts_at=dt.datetime.fromisoformat("2026-12-15T10:00:00"),
        ends_at=dt.datetime.fromisoformat("2026-12-15T11:30:00"),
        items=[
            AppointmentItemIn(description="IT-Beratung", quantity=D("1.5"), unit_code="HUR", unit_price=D("100.00")),
            AppointmentItemIn(description="Kleinunternehmer-Leistung", quantity=D("1"), unit_code="LS",
                              unit_price=D("250.00"), tax_case="OUT_KLEINUNTERNEHMER"),
        ],
    )
    assert a.starts_at.tzinfo is not None
    assert len(a.items) == 2

    with pytest.raises(ValidationError):
        AppointmentIn(
            title="Bad Color",
            starts_at=dt.datetime(2026, 12, 15, 10, 0, tzinfo=dt.UTC),
            ends_at=dt.datetime(2026, 12, 15, 11, 0, tzinfo=dt.UTC),
            color="red",
        )


def test_decorate_computes_net_tax_gross_for_b2b_and_kleinunternehmer() -> None:
    base = {
        "id": uuid.uuid4(),
        "title": "Wartung",
        "customer_id": uuid.uuid4(),
        "customer_type": "b2b",
        "company_name": "Kunde GmbH",
        "first_name": None,
        "last_name": None,
    }
    res_19 = _decorate(dict(base), [
        {"description": "Wartung", "quantity": D("2"), "unit_code": "HUR", "unit_price": D("100.00"), "tax_case": "OUT_DE_19"},
    ])
    assert res_19["customer_name"] == "Kunde GmbH"
    assert (res_19["total_net"], res_19["total_tax"], res_19["total_gross"]) == (D("200.00"), D("38.00"), D("238.00"))

    res_ku = _decorate(dict(base), [
        {"description": "Wartung", "quantity": D("2"), "unit_code": "HUR", "unit_price": D("100.00"), "tax_case": "OUT_KLEINUNTERNEHMER"},
    ])
    assert (res_ku["total_net"], res_ku["total_tax"], res_ku["total_gross"]) == (D("200.00"), D("0.00"), D("200.00"))


def test_render_ics_skips_cancelled_and_includes_details() -> None:
    aid = uuid.uuid4()
    ics = render_ics([
        {
            "id": aid,
            "title": "Erstberatung",
            "status": "confirmed",
            "starts_at": dt.datetime(2026, 12, 15, 9, 0, tzinfo=dt.UTC),
            "ends_at": dt.datetime(2026, 12, 15, 10, 0, tzinfo=dt.UTC),
            "customer_name": "Max Muster",
            "assignee_name": "Anna",
            "branch_name": "Filiale Nord",
            "location": "Raum 1",
            "notes": "Unterlagen mitbringen",
            "items": [{"quantity": D("1"), "description": "Beratungspaket"}],
        },
        {
            "id": uuid.uuid4(),
            "title": "Abgesagter Termin",
            "status": "cancelled",
            "starts_at": dt.datetime(2026, 12, 16, 9, 0, tzinfo=dt.UTC),
            "ends_at": dt.datetime(2026, 12, 16, 10, 0, tzinfo=dt.UTC),
        },
    ])
    assert "BEGIN:VCALENDAR" in ics
    assert f"UID:appointment-{aid}@openemployed.local" in ics
    assert "SUMMARY:Erstberatung – Max Muster" in ics
    assert "LOCATION:Raum 1" in ics
    assert "Beratungspaket" in ics
    assert "Abgesagter Termin" not in ics


def test_appointments_rbac_is_enforced_under_sales_area() -> None:
    from app.auth.roles import allowed, area_for

    assert area_for("/api/appointments") == "sales"
    assert area_for("/api/appointments/123/bill") == "sales"
    # Mitarbeiter hat keinen Zugriff auf Vertrieb/Kalender; Steuerberater nur lesend
    assert allowed("employee", "GET", "/api/appointments") is False
    assert allowed("employee", "POST", "/api/appointments") is False
    assert allowed("advisor", "GET", "/api/appointments") is True
    assert allowed("advisor", "POST", "/api/appointments") is False
    assert allowed("advisor", "DELETE", "/api/appointments/123") is False
    # Buchhaltung & Admin dürfen Termine anlegen und abrechnen
    assert allowed("accounting", "POST", "/api/appointments") is True
    assert allowed("admin", "DELETE", "/api/appointments/123") is True
