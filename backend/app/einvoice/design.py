"""Design der PDF-Dokumente (Rechnung, Angebot, Mahnung): Layouts und Optionen.

Alle Werte kommen aus festen Listen oder werden streng geprüft (Hex-Farbe, begrenzter Text); es gelangt nie freier Text
ins CSS. Freitext (Fußzeilenhinweis) wird ausschließlich als Text in die Vorlage eingesetzt und dort maskiert (Autoescape).
"""

# ruff: noqa: E501  (CSS-Zeilen sind bewusst lang)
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


def _luminance(color: str) -> float:
    def lin(v: int) -> float:
        x = v / 255
        return x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4

    r, g, b = (lin(int(color[i:i + 2], 16)) for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(a: str, b: str) -> float:
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _ink(color: str) -> str:
    """Akzentfarbe, die auf Weiß lesbar bleibt (helle Akzente werden für Text abgedunkelt)."""
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    for keep in (1.0, 0.8, 0.65, 0.5, 0.38, 0.28):
        cand = "#" + "".join(f"{round(c * keep):02x}" for c in (r, g, b))
        if _contrast(cand, "#ffffff") >= 4.5:
            return cand
    return "#0f172a"


def _on(color: str) -> str:
    """Schriftfarbe auf einer Fläche in Akzentfarbe (weiß oder dunkel, je nach Kontrast)."""
    return "#ffffff" if _contrast(color, "#ffffff") >= _contrast(color, "#0f172a") else "#0f172a"


SANS = '"Inter", "Helvetica Neue", "Liberation Sans", Arial, "DejaVu Sans", sans-serif'
SERIF = '"Georgia", "Liberation Serif", "Times New Roman", "DejaVu Serif", serif'


def design_css(opts: dict[str, Any]) -> str:
    layout, c = opts["design"], opts["accent"]
    ink, on = _ink(c), _on(c)
    soft, softer = _tint(c, 0.12), _tint(c, 0.055)
    serif = opts["font"] == "serif" or layout == "elegant"
    pt = _BODY_PT[opts["font_size"]]
    if layout == "kompakt":
        pt = min(pt, 8.0)
    logo_h, logo_w = _LOGO_MM[opts["logo_size"]]
    justify = {"links": "flex-start", "mitte": "center", "rechts": "flex-end"}[opts["logo_pos"]]
    hair, text, mute = "#e2e8f0", "#1e293b", "#64748b"
    css = [
        # Grundlage: ruhige Typografie, viel Luft, feine Linien
        f"body {{ font-family: {SERIF if serif else SANS}; font-size: {pt}pt; color: {text}; line-height: 1.5; }}",
        f".head {{ justify-content: {justify}; height: {_HEAD_MM[opts['logo_size']]}mm; }}",
        f".logo img {{ max-height: {logo_h}mm; max-width: {logo_w}mm; }}",
        f".logo strong {{ white-space: nowrap; font-size: 15pt; letter-spacing: -0.01em; color: {ink}; }}",
        f".seller-short {{ font-size: 6.6pt; color: {mute}; border-bottom: 0.4pt solid #cbd5e1; padding-bottom: 1mm; }}",
        ".address { width: 80mm; padding-top: 2mm; line-height: 1.45; }",
        ".meta { width: 76mm; }",
        f".meta td {{ padding: 1.1mm 0; border-bottom: 0.3pt solid {hair}; font-size: {pt - 0.6}pt; }}",
        ".meta tr:last-child td { border-bottom: none; }",
        f".meta td:first-child {{ color: {mute}; padding-right: 3mm; }}",
        ".meta td:last-child { font-weight: 500; color: #0f172a; white-space: nowrap; }",
        "h1 { font-size: 21pt; font-weight: 700; color: #0f172a; letter-spacing: -0.015em; line-height: 1.15; margin: 9mm 0 4mm; }",
        f"h1::before {{ content: ''; display: block; width: 11mm; height: 1.1mm; background: {c}; margin-bottom: 3.5mm; border-radius: 1mm; }}",
        "p { margin: 0 0 3mm; color: #334155; }",
        ".muted { color: " + mute + "; }",
        "table.lines { margin-top: 5mm; }",
        f"table.lines th {{ font-size: 6.6pt; font-weight: 600; letter-spacing: 0.09em; text-transform: uppercase; color: {mute}; "
        f"border-bottom: 0.9pt solid {ink}; padding: 2mm 1.5mm; }}",
        f"table.lines td {{ border-bottom: 0.3pt solid {hair}; padding: 3mm 1.5mm; }}",
        "table.lines td:nth-child(2) { font-weight: 500; color: #0f172a; }",
        "table.lines td:first-child, table.lines th:first-child { padding-left: 0; width: 9mm; }",
        "table.lines td:last-child, table.lines th:last-child { padding-right: 0; }",
        ".num, .totals td:last-child, table.claim td:last-child { font-variant-numeric: tabular-nums; }",
        ".totals { width: 84mm; margin: 5mm 0 0 auto; border-collapse: collapse; }",
        ".totals td { padding: 1.3mm 0; }",
        f".totals .grand td {{ border-top: 1pt solid {ink}; font-size: {pt + 2}pt; font-weight: 700; color: #0f172a; padding: 3mm 0 0; }}",
        ".notes { margin-top: 6mm; } .notes p { font-size: " + str(pt - 0.7) + "pt; margin: 1.5mm 0; }",
        f".pay {{ background: {softer}; border: none; border-left: 1.2mm solid {c}; border-radius: 0 2mm 2mm 0; padding: 4.5mm 5mm; "
        "margin-top: 9mm; gap: 6mm; line-height: 1.55; }",
        ".pay img { width: 27mm; height: 27mm; }",
        f"table.claim {{ width: 100%; margin-top: 5mm; }} table.claim td {{ padding: 2.2mm 0; border-bottom: 0.3pt solid {hair}; }}",
        f"table.claim tr.total td {{ border-top: 1pt solid {ink}; border-bottom: none; font-size: {pt + 2}pt; padding-top: 3mm; }}",
        f"footer {{ font-size: 6.6pt; color: {mute}; line-height: 1.5; }}",
        f"footer .cols {{ border-top: 0.5pt solid {c}; padding-top: 2.8mm; gap: 6mm; }}",
        f"footer .lbl {{ display: block; font-size: 5.6pt; font-weight: 600; letter-spacing: 0.12em; text-transform: uppercase; "
        f"color: {ink}; margin-bottom: 0.9mm; }}",
        "footer .cols div { flex: 1; } footer .cols div:nth-child(3) { flex: 1.5; }",
        "footer .note { margin-top: 2mm; font-style: italic; }",
        "footer .page { color: #94a3b8; margin-top: 2mm; }",
    ]
    if layout == "modern":
        css += [f"table.lines thead tr {{ background: {c}; }} table.lines th {{ color: {on}; border-bottom: none; padding: 2.6mm 2mm; }}",
                "table.lines th:first-child { padding-left: 2mm; } table.lines td:first-child { padding-left: 2mm; }",
                "table.lines th:last-child, table.lines td:last-child { padding-right: 2mm; }",
                f".totals .grand {{ background: {c}; }} .totals .grand td {{ color: {on}; border-top: none; padding: 3.2mm 3.5mm; }}",
                f"table.claim tr.total {{ background: {c}; }} table.claim tr.total td {{ color: {on}; border-top: none; padding: 3.2mm 3.5mm; }}",
                f".pay {{ border: 0.8pt solid {c}; border-radius: 2.5mm; background: #ffffff; }}",
                "h1::before { display: none; } h1 { margin-top: 8mm; }"]
    elif layout == "elegant":
        css += ["h1 { font-size: 12.5pt; font-weight: 400; letter-spacing: 0.38em; text-transform: uppercase; text-align: center; "
                "border-top: 0.4pt solid #94a3b8; border-bottom: 0.4pt solid #94a3b8; padding: 3.2mm 0; margin: 9mm 0 6mm; }",
                "h1::before { display: none; }",
                "table.lines th { font-weight: 400; letter-spacing: 0.14em; border-bottom: 0.4pt solid #0f172a; }",
                "table.lines td { border-bottom: 0.2pt solid #cbd5e1; }", "table.lines td:nth-child(2) { font-weight: 400; }",
                ".totals .grand td { border-top: 0.4pt solid #0f172a; border-bottom: 0.4pt solid #0f172a; padding: 2.4mm 0; font-weight: 400; "
                "letter-spacing: 0.04em; }",
                ".pay { background: transparent; border: 0.4pt solid #94a3b8; border-radius: 0; }",
                "footer .lbl { font-weight: 400; letter-spacing: 0.2em; }", "footer .cols { border-top-width: 0.4pt; }"]
    elif layout == "kompakt":
        css += ["body { line-height: 1.32; }", "h1 { font-size: 13pt; margin: 5mm 0 2mm; } h1::before { display: none; }",
                "table.lines { margin-top: 2mm; } table.lines td { padding: 1.3mm 1.5mm; } table.lines th { padding: 1.4mm 1.5mm; }",
                f"table.lines thead tr {{ background: {soft}; }} table.lines th {{ border-bottom: none; }}", ".address-row { min-height: 40mm; }",
                ".totals td { padding: 0.8mm 0; } .totals .grand td { padding-top: 1.8mm; font-size: 10pt; }",
                ".pay { margin-top: 5mm; padding: 3mm 4mm; } .pay img { width: 21mm; height: 21mm; }"]
    elif layout == "band":
        # Farbiges Kopfband über die volle Seitenbreite; das Logo sitzt auf einer weißen Fläche
        css += [f".head {{ background: {c}; margin: -20mm -20mm 8mm -25mm; padding: 0 20mm 0 25mm; align-items: center; }}",
                ".logo { background: #ffffff; padding: 2.2mm 4mm; border-radius: 1.8mm; }",
                f"table.lines thead tr {{ background: {soft}; }} table.lines th {{ color: {ink}; border-bottom: none; padding: 2.4mm 2mm; }}",
                "table.lines th:first-child, table.lines td:first-child { padding-left: 2mm; }",
                "table.lines th:last-child, table.lines td:last-child { padding-right: 2mm; }",
                f".totals .grand {{ background: {c}; }} .totals .grand td {{ color: {on}; border-top: none; padding: 3.2mm 3.5mm; }}",
                f"table.claim tr.total {{ background: {c}; }} table.claim tr.total td {{ color: {on}; border-top: none; padding: 3.2mm 3.5mm; }}",
                "h1::before { display: none; } h1 { margin-top: 6mm; }"]
    elif layout == "seitenleiste":
        # Farbstreifen über die volle Seitenhöhe am linken Rand; Überschrift in Versalien, Summenblock als Fläche
        # position: fixed wiederholt den Streifen auf jeder PDF-Seite; am Bildschirm sitzt er einfach am Rand der Seite
        css += [f"body::before {{ content: ''; position: fixed; left: -25mm; top: -20mm; width: 7mm; height: 297mm; background: {c}; }}",
                "@media screen { body { position: relative; } body::before { position: absolute; left: 0; top: 0; height: 100%; } }",
                "h1 { font-size: 14pt; text-transform: uppercase; letter-spacing: 0.16em; font-weight: 600; }",
                "table.lines th { border-bottom: none; border-top: 0.9pt solid " + ink + "; padding-top: 2.4mm; }",
                f".totals {{ background: {softer}; padding: 3mm 4mm; border-radius: 0 2mm 2mm 0; }}",
                ".totals .grand td { border-top: 0.6pt solid " + ink + "; }"]
    elif layout == "minimal":
        css += ["h1 { font-size: 14pt; font-weight: 400; letter-spacing: 0; margin: 10mm 0 5mm; } h1::before { display: none; }",
                "table.lines th { border-bottom: 0.4pt solid #0f172a; font-weight: 500; letter-spacing: 0.06em; }",
                "table.lines td { border-bottom: none; padding: 2.4mm 1.5mm; }", "table.lines td:nth-child(2) { font-weight: 400; }",
                ".totals .grand td { border-top: 0.4pt solid #0f172a; font-weight: 600; font-size: " + str(pt + 1) + "pt; }",
                ".pay { background: transparent; border: none; padding: 0; margin-top: 8mm; }",
                "footer .cols { border-top: 0.3pt solid #cbd5e1; }", ".meta td { border-bottom: none; }",
                ".seller-short { border-bottom: none; }"]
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
