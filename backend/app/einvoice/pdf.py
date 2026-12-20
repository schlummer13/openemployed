"""ZUGFeRD-/Factur-X-PDF: Bildschirm-/Druckfassung (PDF/A-3b) mit eingebettetem CII-XML (EN 16931).

Ablauf: Snapshot → HTML (Jinja, Autoescape) → WeasyPrint PDF/A-3b → factur-x bettet factur-x.xml ein
(AFRelationship „Alternative“, XMP-Metadaten). Externe Ressourcen werden beim Rendern blockiert (nur data:-URIs),
damit z. B. ein SVG-Logo keine Netzwerk- oder Dateizugriffe auslösen kann.
"""

from __future__ import annotations

import base64
import datetime as dt
import re
from decimal import Decimal
from pathlib import Path
from typing import Any

import facturx
import segno.helpers
from jinja2 import Environment, FileSystemLoader, pass_context, select_autoescape

from app.core.config import get_settings
from app.domain.legal_forms import director_label

UNIT_LABELS = {"C62": "Stück", "HUR": "Std.", "MIN": "Min.", "DAY": "Tag", "WEE": "Woche", "MON": "Monat",
               "ANN": "Jahr", "LS": "Pausch.", "KMT": "km"}


def _euro(value: str | Decimal | None) -> str:
    if value is None:
        return "–"
    d = Decimal(value)
    text = f"{abs(d):,.2f}".replace(",", "\x00").replace(".", ",").replace("\x00", ".")
    return f"{'−' if d < 0 else ''}{text} €"


def _date(value: str | None) -> str:
    return dt.date.fromisoformat(value).strftime("%d.%m.%Y") if value else "–"


def _qty(value: str) -> str:
    d = Decimal(value)
    text = f"{abs(d):.4f}".rstrip("0").rstrip(".").replace(".", ",")
    return f"{'−' if d < 0 else ''}{text}"


def _rate(value: str) -> str:
    return f"{Decimal(value).normalize():f}".replace(".", ",")


def _iban(value: str) -> str:
    return " ".join(value[i:i + 4] for i in range(0, len(value), 4))


def _neg(value: str) -> str:
    return str(-Decimal(value))


_env = Environment(
    loader=FileSystemLoader(Path(__file__).parent / "templates"),
    autoescape=select_autoescape(["html"]),
    trim_blocks=True,
    lstrip_blocks=True,
)
SYMBOLS = {"EUR": "€", "USD": "$", "GBP": "£", "CHF": "CHF", "JPY": "¥"}


@pass_context
def _money(ctx: Any, value: str | Decimal | None) -> str:
    """Betrag in Rechnungswährung (Kontext ``s.currency``), sonst Euro."""
    snap = ctx.get("s") or {}
    cur = snap.get("currency", "EUR") if isinstance(snap, dict) else "EUR"
    text = _euro(value)
    return text if cur == "EUR" else text.replace(" €", f" {SYMBOLS.get(cur, cur)}")


_env.filters.update(euro=_money, eur=_euro, date=_date, qty=_qty, rate=_rate, iban=_iban, neg=_neg,
                    unit=lambda c: UNIT_LABELS.get(c, c), director_label=director_label)


_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
DESIGNS = ("klassisch", "modern", "elegant", "kompakt")


def design_css(design: str | None = None, accent: str | None = None, font: str | None = None) -> str:
    """Zusätzliches CSS für das gewählte Layout. Ohne Angaben gelten die Einstellungen der App.

    Alle Werte stammen aus festen Listen bzw. einer streng geprüften Hex-Farbe – es gelangt nie freier Text ins CSS.
    """
    s = get_settings()
    layout = design if design in DESIGNS else (s.pdf_design if s.pdf_design in DESIGNS else "klassisch")
    color = accent if accent and _HEX.match(accent) else (s.pdf_accent if _HEX.match(s.pdf_accent) else "#0f172a")
    serif = (font or s.pdf_font) == "serif" or layout == "elegant"
    family = '"DejaVu Serif", serif' if serif else '"DejaVu Sans", sans-serif'
    css = [f"body {{ font-family: {family}; }}",
           f"h1 {{ color: {color}; }}",
           f"table.lines th {{ border-bottom-color: {color}; }}",
           f".totals .grand td {{ border-top-color: {color}; color: {color}; }}",
           f"footer .cols {{ border-top-color: {color}; }}"]
    if layout == "modern":
        css += [f"table.lines th {{ background: {color}; color: #ffffff; border-bottom: none; padding: 2mm 1.5mm; }}",
                "table.lines td { padding: 2mm 1.5mm; }", "h1 { font-size: 17pt; margin-top: 8mm; }",
                f".pay {{ border: 0.8pt solid {color}; border-radius: 2.5mm; }}"]
    elif layout == "elegant":
        css += ["h1 { font-size: 13pt; font-weight: normal; letter-spacing: 0.35em; text-transform: uppercase; margin-top: 8mm; }",
                "table.lines th { font-weight: normal; letter-spacing: 0.08em; text-transform: uppercase; font-size: 7pt; "
                "border-bottom-width: 0.4pt; }",
                "table.lines td { border-bottom: 0.2pt solid #cbd5e1; padding: 2.2mm 1mm; }",
                ".totals .grand td { border-top-width: 0.4pt; font-weight: normal; }", ".pay { border-style: dotted; }"]
    elif layout == "kompakt":
        css += ["body { font-size: 8pt; line-height: 1.25; }", "h1 { font-size: 12pt; margin: 4mm 0 2mm; }",
                "table.lines td, table.lines th { padding: 0.8mm 1mm; }", ".address-row { min-height: 42mm; }",
                ".pay img { width: 22mm; height: 22mm; }"]
    return "\n".join(css)


def sample_snapshot() -> dict[str, Any]:
    """Beispielrechnung für die Design-Vorschau (erfundene Daten, keine Buchung, keine Nummer aus dem Nummernkreis)."""
    line = {"position": 1, "quantity": "10", "unit_code": "HUR", "unit_price_net": "95.00", "unit_price_gross": "113.05",
            "line_net": "950.00", "line_gross": "1130.50", "rate": "19"}
    return {
        "schema": 1, "kind": "invoice", "currency": "EUR", "exchange_rate": None, "tax_eur": None,
        "issue_date": "2026-01-15", "due_date": "2026-01-29", "service_period": {"from": "2026-01-01", "to": "2026-01-14"},
        "price_mode": "net", "intro_text": "vielen Dank für Ihren Auftrag. Wir berechnen Ihnen folgende Leistungen:",
        "closing_text": "Vielen Dank für die gute Zusammenarbeit.", "cancellation_reason": None,
        "seller": {"legal_name": "Muster GmbH", "street": "Beispielstraße 1", "postal_code": "40213", "city": "Düsseldorf",
                   "legal_form": "GmbH", "managing_directors": ["Max Mustermann"], "register_court": "Amtsgericht Düsseldorf",
                   "register_number": "HRB 00000", "tax_number": "103/000/00000", "vat_id": "DE000000000",
                   "bank_name": "Musterbank", "iban": "DE02120300000000202051", "bic": "BYLADEM1001",
                   "email": "rechnung@muster.example", "phone": "0211 000000", "small_business": False},
        "buyer": {"name": "Beispiel Kunde AG", "street": "Kundenweg 7", "postal_code": "50667", "city": "Köln", "number": "K-1001",
                  "buyer_reference": None, "vat_id": None, "type": "b2b"},
        "lines": [dict(line, description="Beratung und Konzeption"),
                  dict(line, position=2, description="Umsetzung und Dokumentation", quantity="4",
                       line_net="380.00", line_gross="452.20")],
        "totals": {"net": "1330.00", "gross": "1582.70", "gross_target": None, "gross_deviation": "0"},
        "tax_breakdown": [{"rate": "19", "taxable_amount": "1330.00", "tax_amount": "252.70", "category": "S"}],
        "notes": ["Dies ist eine Beispielrechnung zur Vorschau des Designs."],
    }


SCREEN_CSS = """
html { background: #e2e8f0; }
body { width: 165mm; margin: 0 auto; padding: 20mm 20mm 12mm 25mm; background: #ffffff; min-height: 297mm; }
footer { position: static; margin-top: 14mm; width: auto; }
footer .page { display: none; }
"""


def render_design_preview_html(design: str, accent: str, font: str) -> str:
    """Bildschirmfassung der Beispielrechnung (für die Live-Vorschau in der App; Seitenränder und Fußzeile nachgebildet)."""
    return render_html("VORSCHAU", sample_snapshot(), logo_data_uri=None,
                       css=design_css(design, accent, font) + SCREEN_CSS)


def render_design_preview(design: str, accent: str, font: str) -> bytes:
    """PDF der Beispielrechnung im gewählten Design (ohne Logo-Abfrage, ohne XML)."""
    from weasyprint import HTML
    from weasyprint.urls import URLFetcher

    html = render_html("VORSCHAU", sample_snapshot(), logo_data_uri=None, css=design_css(design, accent, font))
    fetcher = URLFetcher(allowed_protocols={"data"}, allow_redirects=False, fail_on_errors=False)
    pdf: bytes = HTML(string=html, url_fetcher=fetcher, base_url=None).write_pdf()
    return pdf


def girocode_data_uri(snapshot: dict[str, Any], number: str) -> str | None:
    """EPC-QR-Code (GiroCode) für SEPA-Überweisungen in EUR; nur bei positivem Betrag und vorhandener IBAN."""
    if snapshot.get("currency", "EUR") != "EUR":
        return None
    seller = snapshot["seller"]
    amount = Decimal(snapshot["totals"]["gross"])
    if not seller.get("iban") or amount <= 0 or amount > Decimal("999999999.99"):
        return None
    qr = segno.helpers.make_epc_qr(
        name=seller["legal_name"][:70], iban=seller["iban"], amount=amount, text=number[:140],
        bic=seller.get("bic") or None,
    )
    uri: str = qr.svg_data_uri(scale=4, border=0)
    return uri


def render_html(number: str, snapshot: dict[str, Any], *, logo_data_uri: str | None, css: str | None = None) -> str:
    credit = snapshot["kind"] == "cancellation"
    return _env.get_template("invoice.html").render(
        s=snapshot,
        number=number,
        title="Stornorechnung" if credit else "Rechnung",
        credit=credit,
        gross=snapshot["price_mode"] == "gross",
        logo=logo_data_uri,
        girocode=None if credit else girocode_data_uri(snapshot, number),
        offer=False,
        design_css=css if css is not None else design_css(),
    )


def render_offer_html(number: str, snapshot: dict[str, Any], *, logo_data_uri: str | None) -> str:
    return _env.get_template("invoice.html").render(
        s=snapshot, number=number, title="Angebot", credit=False, offer=True,
        gross=snapshot["price_mode"] == "gross", logo=logo_data_uri, girocode=None, design_css=design_css(),
    )


def render_offer_pdf(number: str, snapshot: dict[str, Any], *, logo: str | None) -> bytes:
    """Angebot als einfaches PDF (kein E-Rechnungs-XML: Angebote sind keine Rechnungen)."""
    from weasyprint import HTML
    from weasyprint.urls import URLFetcher

    fetcher = URLFetcher(allowed_protocols={"data"}, allow_redirects=False, fail_on_errors=False)
    pdf: bytes = HTML(string=render_offer_html(number, snapshot, logo_data_uri=logo), url_fetcher=fetcher,
                      base_url=None).write_pdf(pdf_variant="pdf/a-3b")
    return pdf


def logo_data_uri(content: bytes, mime_type: str) -> str:
    return f"data:{mime_type};base64,{base64.b64encode(content).decode('ascii')}"


def render_facturx_pdf(number: str, snapshot: dict[str, Any], xml: bytes, *, logo: str | None) -> bytes:
    from weasyprint import HTML  # erst hier importieren: benötigt Systembibliotheken (Pango)
    from weasyprint.urls import URLFetcher

    html = render_html(number, snapshot, logo_data_uri=logo)
    # Nur eingebettete data:-URIs zulassen – keine Netzwerk-, Datei- oder FTP-Zugriffe (SSRF-Schutz)
    fetcher = URLFetcher(allowed_protocols={"data"}, allow_redirects=False, fail_on_errors=False)
    pdf: bytes = HTML(string=html, url_fetcher=fetcher, base_url=None).write_pdf(
        pdf_variant="pdf/a-3b", uncompressed_pdf=False
    )
    title = f"{'Stornorechnung' if snapshot['kind'] == 'cancellation' else 'Rechnung'} {number}"
    result: bytes = facturx.generate_from_binary(
        pdf,
        xml,
        flavor="factur-x",
        level="en16931",
        check_xsd=True,
        pdf_metadata={
            "author": snapshot["seller"]["legal_name"],
            "keywords": "Factur-X, ZUGFeRD, Rechnung",
            "title": title,
            "subject": f"{title} an {snapshot['buyer']['name']}",
        },
        lang="de-DE",
        afrelationship="alternative",
    )
    return result


def render_dunning_html(number: str, snapshot: dict[str, Any], *, logo_data_uri: str | None) -> str:
    return _env.get_template("dunning.html").render(s=snapshot, number=number, logo=logo_data_uri,
                                                    girocode=_dunning_girocode(snapshot, number), design_css=design_css())


def _dunning_girocode(snapshot: dict[str, Any], number: str) -> str | None:
    fake = {"seller": snapshot["seller"], "totals": {"gross": snapshot["total"]}}
    return girocode_data_uri(fake, f"{snapshot['invoice']['number']} {number}")


def render_dunning_pdf(number: str, snapshot: dict[str, Any], *, logo: str | None) -> bytes:
    from weasyprint import HTML
    from weasyprint.urls import URLFetcher

    fetcher = URLFetcher(allowed_protocols={"data"}, allow_redirects=False, fail_on_errors=False)
    pdf: bytes = HTML(string=render_dunning_html(number, snapshot, logo_data_uri=logo), url_fetcher=fetcher,
                      base_url=None).write_pdf(pdf_variant="pdf/a-3b")
    return pdf


def render_plain_pdf(html: str) -> bytes:
    """Beliebiges HTML (eigene Vorlagen) als PDF – nur eingebettete data:-URIs erlaubt."""
    from weasyprint import HTML
    from weasyprint.urls import URLFetcher

    fetcher = URLFetcher(allowed_protocols={"data"}, allow_redirects=False, fail_on_errors=False)
    pdf: bytes = HTML(string=html, url_fetcher=fetcher, base_url=None).write_pdf()
    return pdf
