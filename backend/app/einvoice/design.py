"""Design der PDF-Dokumente (Rechnung, Angebot, Mahnung): Layouts und Optionen.

Alle Werte kommen aus festen Listen oder werden streng geprüft (Hex-Farbe, begrenzter Text); es gelangt nie freier Text
ins CSS. Freitext (Fußzeilenhinweis) wird ausschließlich als Text in die Vorlage eingesetzt und dort maskiert (Autoescape).
"""

from __future__ import annotations

import re
from typing import Any

from app.core.config import get_settings

HEX = re.compile(r"^#[0-9a-fA-F]{6}$")

LAYOUTS = ("klassisch", "modern", "elegant", "kompakt", "band", "seitenleiste", "minimal")
FONTS = ("sans", "serif")
FONT_SIZES = ("klein", "normal", "gross")
LOGO_POSITIONS = ("links", "mitte", "rechts")
LOGO_SIZES = ("klein", "mittel", "gross")

# Wertebereich je Option (für Einstellungen und Vorschau); Reihenfolge = Anzeige
CHOICES: dict[str, tuple[str, ...]] = {
    "design": LAYOUTS, "font": FONTS, "font_size": FONT_SIZES, "logo_pos": LOGO_POSITIONS, "logo_size": LOGO_SIZES,
}
_BODY_PT = {"klein": 8.0, "normal": 9.0, "gross": 10.5}
_LOGO_MM = {"klein": (14, 45), "mittel": (20, 70), "gross": (30, 100)}
_HEAD_MM = {"klein": 20, "mittel": 27, "gross": 37}


def design_opts(overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """Wirksame Optionen: gespeicherte Einstellungen, überschrieben von (geprüften) Angaben der Vorschau."""
    s = get_settings()
    o = overrides or {}

    def pick(key: str, saved: str) -> str:
        value = o.get(key)
        allowed = CHOICES[key]
        if value in allowed:
            return str(value)
        return saved if saved in allowed else allowed[0]

    def flag(key: str, saved: bool) -> bool:
        value = o.get(key)
        return value if isinstance(value, bool) else saved

    accent = o.get("accent")
    if not (isinstance(accent, str) and HEX.match(accent)):
        accent = s.pdf_accent if HEX.match(s.pdf_accent) else "#0f172a"
    note = o.get("footer_note")
    if not isinstance(note, str):
        note = s.pdf_footer_note
    return {
        "design": pick("design", s.pdf_design), "accent": accent, "font": pick("font", s.pdf_font),
        "font_size": pick("font_size", s.pdf_font_size), "logo_pos": pick("logo_pos", s.pdf_logo_position),
        "logo_size": pick("logo_size", s.pdf_logo_size), "zebra": flag("zebra", s.pdf_zebra),
        "pay_box": flag("pay_box", s.pdf_pay_box), "girocode": flag("girocode", s.pdf_girocode),
        "footer_note": " ".join(note.split())[:300],
    }


def _tint(color: str, amount: float) -> str:
    """Mischt die Farbe mit Weiß (amount = Farbanteil 0…1) – für zarte Flächen ohne Transparenz."""
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    mix = [round(255 - (255 - c) * amount) for c in (r, g, b)]
    return "#" + "".join(f"{c:02x}" for c in mix)


def design_css(opts: dict[str, Any]) -> str:
    layout, color = opts["design"], opts["accent"]
    soft, softer = _tint(color, 0.12), _tint(color, 0.06)
    serif = opts["font"] == "serif" or layout == "elegant"
    family = '"DejaVu Serif", serif' if serif else '"DejaVu Sans", sans-serif'
    pt = _BODY_PT[opts["font_size"]]
    if layout == "kompakt":
        pt = min(pt, 8.0)
    logo_h, logo_w = _LOGO_MM[opts["logo_size"]]
    justify = {"links": "flex-start", "mitte": "center", "rechts": "flex-end"}[opts["logo_pos"]]
    css = [
        f"body {{ font-family: {family}; font-size: {pt}pt; }}",
        f".head {{ justify-content: {justify}; height: {_HEAD_MM[opts['logo_size']]}mm; }}",
        f".logo img {{ max-height: {logo_h}mm; max-width: {logo_w}mm; }}",
        f"h1 {{ color: {color}; }}",
        f"table.lines th {{ border-bottom-color: {color}; }}",
        f".totals .grand td {{ border-top-color: {color}; color: {color}; }}",
        f"footer .cols {{ border-top-color: {color}; }}",
        "footer .note { margin-top: 1.5mm; }",
    ]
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
        css += ["h1 { font-size: 12pt; margin: 4mm 0 2mm; }",
                "table.lines td, table.lines th { padding: 0.8mm 1mm; }", ".address-row { min-height: 42mm; }",
                ".pay img { width: 22mm; height: 22mm; }", "body { line-height: 1.25; }"]
    elif layout == "band":
        # Farbiges Kopfband über die volle Seitenbreite; das Logo sitzt auf einer weißen Fläche
        css += [f".head {{ background: {color}; margin: -20mm -20mm 8mm -25mm; padding: 0 20mm 0 25mm; align-items: center; }}",
                ".logo { background: #ffffff; padding: 2mm 3mm; border-radius: 1.5mm; }",
                f".logo strong {{ color: {color}; }}",
                f"table.lines th {{ background: {soft}; border-bottom: 0.8pt solid {color}; }}",
                f".totals .grand td {{ background: {soft}; border-top: none; padding: 2mm 1.5mm; }}",
                "h1 { font-size: 16pt; }"]
    elif layout == "seitenleiste":
        # Farbiger Streifen am linken Rand, Überschrift in Versalien, Summenblock als Fläche
        css += [f"body {{ border-left: 1.6mm solid {color}; padding-left: 5mm; margin-left: -6.6mm; }}",
                "h1 { font-size: 13pt; text-transform: uppercase; letter-spacing: 0.12em; }",
                "table.lines th { border-bottom: none; text-transform: uppercase; font-size: 7pt; letter-spacing: 0.06em; }",
                f"table.lines th {{ border-top: 0.8pt solid {color}; }}",
                f".totals {{ background: {softer}; padding: 2mm; }}",
                f".pay {{ border: none; border-left: 1.2mm solid {color}; border-radius: 0; background: {softer}; }}"]
    elif layout == "minimal":
        css += ["h1 { font-size: 12pt; font-weight: normal; }", "table.lines th { border-bottom: 0.4pt solid #0f172a; font-weight: normal; "
                "font-size: 7.5pt; }", "table.lines td { border-bottom: none; padding: 1.8mm 1mm; }",
                ".totals .grand td { border-top: 0.4pt solid #0f172a; }", ".pay { border: none; padding: 0; }",
                "footer .cols { border-top: none; }", ".seller-short { border-bottom: none; }"]
    if opts["zebra"]:
        css.append(f"table.lines tbody tr:nth-child(even) td {{ background: {softer}; }}")
    return "\n".join(css)


# Bildschirmfassung für die Live-Vorschau im Browser (Seitenränder und Fußzeile nachgebildet)
SCREEN_CSS = """
html { background: #e2e8f0; }
body { width: 165mm; margin: 0 auto; padding: 20mm 20mm 12mm 25mm; background: #ffffff; min-height: 297mm;
       display: flex; flex-direction: column; }
/* Im PDF steht die Fußzeile im Seitenrand unten; in der Bildschirmfassung wandert sie ans Ende der Seite */
footer { position: static; order: 99; margin-top: auto; padding-top: 14mm; width: auto; }
footer .page { display: none; }
"""


def sample_snapshot() -> dict[str, Any]:
    """Beispielrechnung für die Design-Vorschau (erfundene Daten; keine Buchung, keine Nummer aus dem Nummernkreis)."""
    line = {"position": 1, "quantity": "10", "unit_code": "HUR", "unit_price_net": "95.00", "unit_price_gross": "113.05",
            "line_net": "950.00", "line_gross": "1130.50", "rate": "19"}
    return {
        "schema": 1, "kind": "invoice", "currency": "EUR", "exchange_rate": None, "tax_eur": None,
        "issue_date": "2026-01-15", "due_date": "2026-01-29", "service_period": {"from": "2026-01-01", "to": "2026-01-14"},
        "price_mode": "net", "intro_text": "vielen Dank für Ihren Auftrag. Wir berechnen Ihnen folgende Leistungen:",
        "closing_text": "Vielen Dank für die gute Zusammenarbeit.", "cancellation_reason": None,
        "seller": sample_seller(),
        "buyer": {"name": "Beispiel Kunde AG", "street": "Kundenweg 7", "postal_code": "50667", "city": "Köln", "number": "K-1001",
                  "buyer_reference": None, "vat_id": None, "type": "b2b"},
        "lines": [dict(line, description="Beratung und Konzeption"),
                  dict(line, position=2, description="Umsetzung und Dokumentation", quantity="4",
                       line_net="380.00", line_gross="452.20")],
        "totals": {"net": "1330.00", "gross": "1582.70", "gross_target": None, "gross_deviation": "0"},
        "tax_breakdown": [{"rate": "19", "taxable_amount": "1330.00", "tax_amount": "252.70", "category": "S"}],
        "notes": ["Dies ist eine Beispielrechnung zur Vorschau des Designs."],
    }


def sample_seller() -> dict[str, Any]:
    return {"legal_name": "Muster GmbH", "street": "Beispielstraße 1", "postal_code": "40213", "city": "Düsseldorf",
            "legal_form": "GmbH", "managing_directors": ["Max Mustermann"], "register_court": "Amtsgericht Düsseldorf",
            "register_number": "HRB 00000", "tax_number": "103/000/00000", "vat_id": "DE000000000",
            "bank_name": "Musterbank", "iban": "DE02120300000000202051", "bic": "BYLADEM1001",
            "email": "rechnung@muster.example", "phone": "0211 000000", "small_business": False}
