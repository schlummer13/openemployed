"""Deutsche Rechtsformen und Kleinunternehmerregelung (§ 19 UStG).

Zentrale Regeln für alle fünf unterstützten Rechtsformen:
- ``UG (haftungsbeschränkt)``: Kapitalgesellschaft, Bilanzpflicht, KSt + Soli + GewSt (ohne Freibetrag), 25 % UG-Rücklage
- ``GmbH``: Kapitalgesellschaft, Bilanzpflicht, KSt + Soli + GewSt (ohne Freibetrag)
- ``Einzelunternehmen``: natürliche Person, EÜR oder Bilanz, ESt (§ 32a EStG) + Soli + GewSt (24.500 € Freibetrag + § 35 EStG)
- ``Freiberufler``: selbstständige Arbeit (§ 18 EStG), EÜR, ESt (§ 32a EStG) + Soli, keine Gewerbesteuer
- ``GbR``: Personengesellschaft (§ 705 BGB), EÜR oder Bilanz, GewSt (24.500 € Freibetrag), Gewinnverteilung auf Gesellschafter

Kleinunternehmerregelung (§ 19 UStG, Rechtsstand ab 01.01.2025 durch JStG 2024):
- Vorjahresumsatz ≤ 25.000 € (netto)
- Umsatz laufendes Kalenderjahr ≤ 100.000 € (harte Grenze unterjährig!)
- Keine Umsatzsteuer auf Ausgangsrechnungen, kein Vorsteuerabzug aus Eingangsrechnungen
"""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

LegalFormName = Literal[
    "UG (haftungsbeschränkt)",
    "GmbH",
    "Einzelunternehmen",
    "Freiberufler",
    "GbR",
]
AccountingMethod = Literal["bilanz", "euer"]

ALL_LEGAL_FORMS: tuple[LegalFormName, ...] = (
    "UG (haftungsbeschränkt)",
    "GmbH",
    "Einzelunternehmen",
    "Freiberufler",
    "GbR",
)
CORPORATIONS: frozenset[str] = frozenset({"UG (haftungsbeschränkt)", "GmbH"})
SOLE_PROPRIETORS: frozenset[str] = frozenset({"Einzelunternehmen", "Freiberufler"})

# Gewerbesteuer-Freibetrag für Einzelunternehmen & Personengesellschaften (§ 11 Abs. 1 Satz 3 Nr. 1 GewStG)
TRADE_TAX_ALLOWANCE = Decimal("24500.00")

# Kleinunternehmergrenzen ab 01.01.2025 (§ 19 Abs. 1 UStG i. d. F. JStG 2024)
KLEINUNTERNEHMER_PREV_YEAR_LIMIT = Decimal("25000.00")
KLEINUNTERNEHMER_CURR_YEAR_LIMIT = Decimal("100000.00")
KLEINUNTERNEHMER_WARN_RATIO = Decimal("0.80")
KLEINUNTERNEHMER_NOTE = "Kein Ausweis von Umsatzsteuer, da Kleinunternehmer gemäß § 19 UStG."


def is_corporation(legal_form: str | None) -> bool:
    """True für Kapitalgesellschaften (UG, GmbH)."""
    return (legal_form or "UG (haftungsbeschränkt)") in CORPORATIONS


def is_ug(legal_form: str | None) -> bool:
    """True nur für die UG (haftungsbeschränkt) mit gesetzlicher 25-%-Rücklage (§ 5a Abs. 3 GmbHG)."""
    return (legal_form or "UG (haftungsbeschränkt)") == "UG (haftungsbeschränkt)"


def has_trade_tax(legal_form: str | None) -> bool:
    """Freiberufler (§ 18 EStG) zahlen keine Gewerbesteuer; alle anderen Rechtsformen grundsätzlich schon."""
    return (legal_form or "UG (haftungsbeschränkt)") != "Freiberufler"


def trade_tax_allowance(legal_form: str | None) -> Decimal:
    """24.500 € Freibetrag bei Einzelunternehmen und GbR (§ 11 GewStG), 0 € bei Kapitalgesellschaften."""
    form = legal_form or "UG (haftungsbeschränkt)"
    if form in ("Einzelunternehmen", "GbR"):
        return TRADE_TAX_ALLOWANCE
    return Decimal("0.00")


def default_accounting_method(legal_form: str | None) -> AccountingMethod:
    """Kapitalgesellschaften bilanzieren immer; Einzelunternehmen, Freiberufler und GbR nutzen standardmäßig die EÜR."""
    return "bilanz" if is_corporation(legal_form) else "euer"


def director_label(legal_form: str | None) -> str:
    """Passende Bezeichnung für vertretungsberechtigte Personen auf Rechnungen, Mahnungen und Verträgen."""
    form = legal_form or "UG (haftungsbeschränkt)"
    if form in SOLE_PROPRIETORS:
        return "Inhaber"
    if form == "GbR":
        return "Gesellschafter"
    return "Geschäftsführer"


def kleinunternehmer_threshold_status(prev_year_revenue: Decimal, current_year_revenue: Decimal) -> dict[str, object]:
    """Prüft die §-19-UStG-Umsatzgrenzen (ab 2025: 25.000 € Vorjahr, 100.000 € laufendes Jahr)."""
    prev = max(prev_year_revenue, Decimal("0.00"))
    curr = max(current_year_revenue, Decimal("0.00"))
    prev_exceeded = prev > KLEINUNTERNEHMER_PREV_YEAR_LIMIT
    curr_exceeded = curr > KLEINUNTERNEHMER_CURR_YEAR_LIMIT
    prev_warning = not prev_exceeded and prev >= KLEINUNTERNEHMER_PREV_YEAR_LIMIT * KLEINUNTERNEHMER_WARN_RATIO
    curr_warning = not curr_exceeded and curr >= KLEINUNTERNEHMER_CURR_YEAR_LIMIT * KLEINUNTERNEHMER_WARN_RATIO
    exceeded = prev_exceeded or curr_exceeded
    warning = prev_warning or curr_warning
    message: str | None = None
    if curr_exceeded:
        message = (
            "Die 100.000-€-Grenze des laufenden Jahres (§ 19 Abs. 1 UStG) wurde überschritten – "
            "ab dem überschreitenden Umsatz gilt sofort die Regelbesteuerung mit Umsatzsteuer!"
        )
    elif prev_exceeded:
        message = (
            "Der Vorjahresumsatz übersteigt 25.000 € (§ 19 Abs. 1 UStG) – "
            "im laufenden Jahr ist die Kleinunternehmerregelung nicht mehr anwendbar."
        )
    elif curr_warning:
        message = "Über 80 % der laufenden Jahresgrenze (100.000 €) erreicht – Regelbesteuerung vorbereiten."
    elif prev_warning:
        message = "Über 80 % der 25.000-€-Grenze (für das Folgejahr relevant) erreicht."
    return {
        "prev_year_revenue": prev,
        "current_year_revenue": curr,
        "prev_limit": KLEINUNTERNEHMER_PREV_YEAR_LIMIT,
        "current_limit": KLEINUNTERNEHMER_CURR_YEAR_LIMIT,
        "prev_exceeded": prev_exceeded,
        "current_exceeded": curr_exceeded,
        "exceeded": exceeded,
        "warning": warning,
        "message": message,
    }
