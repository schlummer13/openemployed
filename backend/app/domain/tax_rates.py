"""Ertragsteuersätze je Jahr und Rechtsform (docs/konzept/01 §4).

Unterstützte Rechtsformen:
- **UG (haftungsbeschränkt) / GmbH:** Körperschaftsteuer (15 %; geplante Senkung ab 2028) + Soli 5,5 % +
  Gewerbesteuer (Messzahl 3,5 % × Hebesatz, kein Freibetrag); bei UG zusätzlich 25 % gesetzliche Rücklage.
- **Einzelunternehmen:** Einkommensteuer nach § 32a EStG (Grundtarif, Näherung ohne weitere Einkünfte/Sonderausgaben) +
  Soli (mit Freigrenze) + Gewerbesteuer mit 24.500 € Freibetrag (§ 11 GewStG) und Anrechnung nach § 35 EStG
  (Faktor 4,0 × Messbetrag, begrenzt auf tatsächliche GewSt und anteilige ESt).
- **Freiberufler (§ 18 EStG):** Einkommensteuer nach § 32a EStG + Soli, **keine Gewerbesteuer**.
- **GbR:** Gewerbesteuer auf Gesellschaftsebene mit 24.500 € Freibetrag (gewerbliche GbR), keine KSt;
  ESt-Schätzung (inkl. § 35 EStG) als Orientierungswert auf Ebene der Gesellschafter (Verteilung nach Anteilen).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal

from app.core.money import ZERO, round_cent
from app.domain.legal_forms import has_trade_tax, is_corporation, trade_tax_allowance
from app.domain.legal_forms import is_ug as _is_ug_form
from app.domain.payroll import income_tax as est_tariff
from app.domain.payroll import solidarity as est_solidarity

KST_BY_YEAR = {2028: Decimal("14"), 2029: Decimal("13"), 2030: Decimal("12"), 2031: Decimal("11")}
SOLZ_RATE = Decimal("5.5")
GEWST_MESSZAHL = Decimal("3.5")
GEWST_EST_CREDIT_FACTOR = Decimal("4.0")  # § 35 Abs. 1 Satz 1 Nr. 1 EStG (4,0-facher Messbetrag)
UG_RESERVE_RATE = Decimal("25")


def kst_rate(year: int) -> Decimal:
    if year >= 2032:
        return Decimal("10")
    return KST_BY_YEAR.get(year, Decimal("15"))


@dataclass(frozen=True, slots=True)
class IncomeTaxEstimate:
    profit_before_tax: Decimal          # handelsrechtlich bzw. EÜR-Gewinn: Erlöse − Aufwand
    taxable_income: Decimal             # steuerlich: Erlöse − abziehbarer Aufwand − Verlustvortrag
    kst_rate: Decimal
    kst: Decimal
    solz: Decimal
    gewst_base: Decimal
    gewst: Decimal
    total: Decimal
    profit_after_tax: Decimal
    ug_reserve: Decimal                 # gesetzliche Rücklage (nur UG), keine Steuer
    tax_loss_used: Decimal = ZERO       # verrechneter steuerlicher Verlustvortrag (§ 10d EStG, § 10a GewStG)
    commercial_loss_used: Decimal = ZERO  # mit dem Jahresüberschuss verrechneter Verlustvortrag (§ 5a Abs. 3 GmbHG)
    est: Decimal = ZERO                 # Einkommensteuer nach § 35-Anrechnung (Einzelunternehmen / Freiberufler / GbR)
    gewst_credit: Decimal = ZERO        # Gewerbesteuer-Anrechnung nach § 35 EStG
    gewst_allowance: Decimal = ZERO     # GewSt-Freibetrag (24.500 € bei Einzelunternehmen / GbR)
    tax_regime: str = "corp"            # "corp" | "sole_trade" | "freelancer" | "gbr"


def estimate_income_taxes(*, year: int, revenue: Decimal, expense: Decimal, deductible: Decimal,
                          trade_tax_multiplier: Decimal, is_ug: bool = True, tax_loss_carryforward: Decimal = ZERO,
                          commercial_loss_carryforward: Decimal = ZERO,
                          legal_form: str | None = None) -> IncomeTaxEstimate:
    """Ertragsteuern (und ggf. UG-Rücklage) eines Jahres abhängig von der Rechtsform.

    Wird ``legal_form`` nicht übergeben, bleibt das Verhalten vollständig abwärtskompatibel zu ``is_ug``
    (``UG (haftungsbeschränkt)`` vs. ``GmbH``).
    """
    form = legal_form or ("UG (haftungsbeschränkt)" if is_ug else "GmbH")
    corp = is_corporation(form)
    ug_flag = _is_ug_form(form)

    profit = revenue - expense
    raw_taxable = revenue - deductible
    tax_used = ZERO
    gewst_used = ZERO
    if raw_taxable > 0 and tax_loss_carryforward > 0:
        limit = Decimal("1000000")
        # § 10d Abs. 2 EStG: 70 % befristet für VZ 2024–2027, ab 2028 wieder 60 %
        loss_pct = Decimal("0.70") if 2024 <= year <= 2027 else Decimal("0.60")
        tax_used = min(tax_loss_carryforward, raw_taxable if raw_taxable <= limit else limit + (raw_taxable - limit) * loss_pct)
        gewst_used = min(tax_loss_carryforward, raw_taxable if raw_taxable <= limit else limit + (raw_taxable - limit) * Decimal("0.60"))
    taxable = raw_taxable - tax_used

    rate = kst_rate(year) if corp else ZERO
    allowance = trade_tax_allowance(form)
    kst = est = solz = gewst = gewst_base = gewst_credit = ZERO

    if corp:
        regime = "corp"
        if taxable > 0:
            kst = round_cent(taxable * rate / 100)
            solz = round_cent(kst * SOLZ_RATE / 100)
            gewst_base = ((raw_taxable - gewst_used) / 100).to_integral_value(rounding=ROUND_DOWN) * 100
            gewst = round_cent(gewst_base * GEWST_MESSZAHL / 100 * trade_tax_multiplier / 100)
        total = kst + solz + gewst
    else:
        regime = "freelancer" if form == "Freiberufler" else ("gbr" if form == "GbR" else "sole_trade")
        if taxable > 0:
            est_raw = est_tariff(taxable)
            if has_trade_tax(form):
                gewst_raw = max(raw_taxable - gewst_used - allowance, ZERO)
                gewst_base = (gewst_raw / 100).to_integral_value(rounding=ROUND_DOWN) * 100
                messbetrag = gewst_base * GEWST_MESSZAHL / 100
                gewst = round_cent(messbetrag * trade_tax_multiplier / 100)
                # § 35 EStG: Ermäßigung der Einkommensteuer um das 4,0-fache des GewSt-Messbetrags (max. tatsächliche GewSt & ESt)
                gewst_credit = min(round_cent(messbetrag * GEWST_EST_CREDIT_FACTOR), gewst, est_raw)
            est = max(est_raw - gewst_credit, ZERO)
            solz = est_solidarity(est, 1)
        total = est + solz + gewst

    after = profit - total
    commercial_used = min(commercial_loss_carryforward, after) if corp and after > 0 else ZERO
    reserve_base = after - commercial_used
    reserve = round_cent(reserve_base * UG_RESERVE_RATE / 100) if ug_flag and reserve_base > 0 else ZERO
    return IncomeTaxEstimate(
        profit_before_tax=profit, taxable_income=taxable, kst_rate=rate, kst=kst, solz=solz,
        gewst_base=gewst_base, gewst=gewst, total=total, profit_after_tax=after, ug_reserve=reserve,
        tax_loss_used=tax_used, commercial_loss_used=commercial_used, est=est, gewst_credit=gewst_credit,
        gewst_allowance=allowance, tax_regime=regime,
    )
