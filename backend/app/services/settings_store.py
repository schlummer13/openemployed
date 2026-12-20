"""Einstellungen in der App statt nur in der .env: Werte aus der Datenbank überschreiben die Vorgaben der Umgebung.

Geheimnisse (Passwörter, Client-Secrets) liegen verschlüsselt (Fernet, Schlüssel abgeleitet aus SESSION_SECRET) in der
Datenbank und werden nie an den Browser zurückgegeben. Jede Änderung wird vor dem Speichern gegen die Konfigurationsregeln
geprüft (z. B. Testmodus in Produktion verboten) und im Audit-Log protokolliert.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from pydantic import SecretStr, ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.config import Settings, get_settings
from app.services import audit
from app.services.masterdata import ConflictError

log = logging.getLogger("openemployed.settings")


@dataclass(frozen=True, slots=True)
class Field:
    key: str
    group: str
    label: str
    kind: str = "text"            # text | secret | bool | int | select
    options: tuple[str, ...] = ()
    hint: str = ""


FIELDS: tuple[Field, ...] = (
    # E-Mail
    Field("mail_provider", "mail", "Anbieter", "select", ("google", "microsoft", "ionos", "strato", "netcup", "hetzner", "allinkl",
                                                          "mailbox_org", "posteo", "gmx", "webde", "telekom", "icloud", "fastmail", "zoho",
                                                          "smtp")),
    Field("mail_auth_mode", "mail", "Anmeldung am Postfach", "select",
          ("app_password", "oauth_client", "service_account", "relay", "local"),
          hint="relay = SMTP-Relay ohne Passwort (Server-IP in der Google-Admin-Konsole freigegeben) – nur Versand, kein Belegeingang"),
    Field("mail_mailbox", "mail", "Absender-Postfach", hint="z. B. rechnungen@firma.de"),
    Field("mail_from_name", "mail", "Absendername"),
    Field("mail_username", "mail", "Anmeldename", hint="leer = Postfach-Adresse"),
    Field("mail_app_password", "mail", "Passwort / App-Passwort", "secret"),
    Field("ms_tenant_id", "mail", "Microsoft: Verzeichnis-ID"),
    Field("ms_client_id", "mail", "Microsoft: Anwendungs-ID"),
    Field("ms_client_secret", "mail", "Microsoft: geheimer Clientschlüssel", "secret"),
    Field("smtp_host", "mail", "SMTP-Server", hint="leer = Voreinstellung des Anbieters"),
    Field("smtp_port", "mail", "SMTP-Port", "int"),
    Field("smtp_security", "mail", "Verschlüsselung", "select", ("auto", "starttls", "ssl")),
    Field("imap_host", "mail", "IMAP-Server"),
    Field("imap_port", "mail", "IMAP-Port", "int"),
    Field("mail_imap_mailbox", "mail", "Belegpostfach", hint="leer = Absender-Postfach"),
    Field("mail_imap_folder", "mail", "IMAP-Ordner für Belege"),
    # Design der PDF-Dokumente
    Field("pdf_design", "design", "Layout", "select", ("klassisch", "modern", "elegant", "kompakt", "band", "seitenleiste", "minimal"),
          hint="Die Layouts unterscheiden sich in Kopfbereich, Tabelle, Summen und Zahlungskasten – siehe Vorschau"),
    Field("pdf_accent", "design", "Akzentfarbe", hint="Hex-Wert, z. B. #1d4ed8 (Überschriften, Linien, Tabellenkopf, Kopfband)"),
    Field("pdf_font", "design", "Schrift", "select", ("sans", "serif"), hint="sans = Grotesk, serif = Serifen"),
    Field("pdf_font_size", "design", "Schriftgröße", "select", ("klein", "normal", "gross")),
    Field("pdf_logo_position", "design", "Logo-Position", "select", ("links", "mitte", "rechts")),
    Field("pdf_logo_size", "design", "Logo-Größe", "select", ("klein", "mittel", "gross")),
    Field("pdf_zebra", "design", "Tabellenzeilen abwechselnd hinterlegen", "bool"),
    Field("pdf_pay_box", "design", "Zahlungshinweis anzeigen", "bool", hint="Kasten mit Bankverbindung und Verwendungszweck"),
    Field("pdf_girocode", "design", "QR-Code (GiroCode) anzeigen", "bool", hint="Zum Bezahlen mit der Banking-App; nur in EUR-Rechnungen"),
    Field("pdf_footer_note", "design", "Zusatztext in der Fußzeile", hint="z. B. Hinweis zu Zahlungsbedingungen (max. 300 Zeichen)"),
    # Anmeldung
    Field("auth_allowed_domain", "login", "Erlaubte Domain", hint="nur Konten dieser Domain (z. B. firma.de)"),
    Field("auth_default_role", "login", "Rolle neuer SSO-Benutzer", "select", ("admin", "accounting", "advisor", "employee", "none"),
          hint="none = nur eingeladene Benutzer"),
    Field("auth_password_enabled", "login", "Anmeldung mit E-Mail und Passwort", "bool"),
    Field("auth_require_2fa", "login", "Zwei-Faktor-Code für Passwort-Anmeldung erzwingen", "bool"),
    Field("auth_microsoft_tenant", "login", "Microsoft Entra: Verzeichnis-ID", hint="oder „organizations“"),
    Field("auth_microsoft_client_id", "login", "Microsoft Entra: Anwendungs-ID"),
    Field("auth_microsoft_client_secret", "login", "Microsoft Entra: Clientschlüssel", "secret"),
    Field("auth_oidc_label", "login", "OIDC: Beschriftung", hint="z. B. „Mit Keycloak anmelden“"),
    Field("auth_oidc_discovery_url", "login", "OIDC: Discovery-URL", hint="https://…/.well-known/openid-configuration"),
    Field("auth_oidc_client_id", "login", "OIDC: Client-ID"),
    Field("auth_oidc_client_secret", "login", "OIDC: Client-Secret", "secret"),
    # Steuern und Buchhaltung
    Field("company_state", "tax", "Bundesland (Finanzamt)", "select", ("BW", "BY", "BE", "BB", "HB", "HH", "HE", "MV", "NI", "NW", "RP",
                                                                        "SL", "SN", "ST", "SH", "TH")),
    Field("vat_filing", "tax", "Umsatzsteuer-Voranmeldung", "select", ("monthly", "quarterly")),
    Field("trade_tax_multiplier", "tax", "Gewerbesteuer-Hebesatz (%)", "int"),
    Field("elster_test_mode", "tax", "ELSTER-Testmodus", "bool",
          hint="aktiv = Testübertragungen ohne echte Meldung ans Finanzamt"),
    Field("elster_hersteller_id", "tax", "ELSTER-Hersteller-ID",
          hint="5-stellige Hersteller-ID aus dem ELSTER-Entwicklerbereich – sofort im laufenden Betrieb aktiv"),
    # E-Rechnung
    Field("peppol_ap_url", "einvoice", "Peppol-Access-Point: API-URL", hint="vom Dienstleister, https://…"),
    Field("peppol_ap_token", "einvoice", "Peppol-Access-Point: Zugangsschlüssel", "secret"),
    Field("peppol_sender_id", "einvoice", "Eigene Peppol-ID", hint="z. B. 9930:DE123456789 (USt-IdNr.)"),
    # Qualifizierte Signatur
    Field("qes_provider", "signature", "Anbieter für qualifizierte Signatur (QES)", "select", ("none", "skribble"),
          hint="none = Schriftform-Verträge ausdrucken oder per E-Mail senden"),
    Field("qes_api_user", "signature", "API-Benutzer"),
    Field("qes_api_key", "signature", "API-Schlüssel", "secret"),
    Field("qes_base_url", "signature", "API-Adresse", hint="leer = Standard des Anbieters (Skribble: https://api.skribble.com/v2)"),
    # KI & MCP-Server (feste MCP-Module einzeln zuschaltbar – kein Ollama)
    Field("mcp_enabled", "ai", "MCP-Server aktivieren (/api/mcp)", "bool",
          hint="Stellt aktivierte MCP-Module per JSON-RPC 2.0 für KI-Clients (Claude, Cursor, Antigravity, n8n) bereit"),
    Field("mcp_invoices", "ai", "MCP: Rechnungen, Kunden & Kalender", "bool",
          hint="Kunden, Rechnungen und Termine abfragen (optional Rechnungsentwürfe)"),
    Field("mcp_receipts", "ai", "MCP: Belege & Lieferanten", "bool",
          hint="Eingangsbelege und Lieferanten abfragen (optional Belegentwürfe)"),
    Field("mcp_accounting", "ai", "MCP: Buchhaltung, BWA & Bank", "bool",
          hint="Summen-/Saldenliste, BWA, Standort-Auswertung und Bankumsätze lesen"),
    Field("mcp_taxes", "ai", "MCP: Steuern, UStVA & EÜR", "bool",
          hint="Steuerübersicht, UStVA-Kennzahlen, EÜR und Steuerkalender lesen"),
    Field("mcp_payroll", "ai", "MCP: Lohn & Personal (sensibel)", "bool",
          hint="Mitarbeiterübersicht und SV-Parameter lesen – nur bei Bedarf einschalten"),
    Field("mcp_handbook", "ai", "MCP: Handbuch & Archiv-Suche", "bool",
          hint="Volltextsuche im Handbuch und im GoBD-Dokumentenarchiv"),
    Field("mcp_allow_drafts", "ai", "MCP: Entwürfe anlegen erlauben", "bool",
          hint="Erlaubt Entwürfe, Kunden, Produkte und Bank-Zuordnungen – Festschreibung, Storno, Lohn & SEPA bleiben gesperrt"),
    Field("ai_provider", "ai", "Optionale Cloud-KI (Belegerkennung)", "select", ("none", "anthropic"),
          hint="none = aus (empfohlen); anthropic = optionale Claude-API für PDF-Auslesung"),
    Field("anthropic_api_key", "ai", "Anthropic API-Schlüssel (optional)", "secret",
          hint="Nur nötig, wenn Cloud-KI auf „anthropic“ gestellt ist"),
    # Banking: Subsembly FINTS/Connect + FinTS-Produkt-ID + Open Banking / PSD2
    Field("fints_product_id", "bank", "FinTS-Produkt-ID",
          hint="Registrierte Produkt-ID der Deutschen Kreditwirtschaft – sofort im laufenden Betrieb aktiv"),
    Field("subsembly_login", "bank", "Subsembly FINTS/Connect: Benutzerkennung",
          hint="Zugangsname aus dem FINTS/Connect-Portal (BLZ 92020000 & https://banksapi.io/fints sind fest hinterlegt)"),
    Field("subsembly_token", "bank", "Subsembly FINTS/Connect: Token / PIN", "secret",
          hint="Token aus subsembly.com/shop bzw. Zugangs-PIN aus dem FINTS/Connect-Dashboard"),
    Field("openbanking_provider", "bank", "Open-Banking-Anbieter (PSD2, optional)", "select", ("enable_banking", "gocardless", "none"),
          hint="Zusätzliche direkte PSD2-Anbindung über Enable Banking oder GoCardless"),
    Field("enable_banking_app_id", "bank", "Enable Banking: Application-ID (UUID)", hint="aus dem Enable-Banking-Kontrollpanel"),
    Field("enable_banking_private_key", "bank", "Enable Banking: Privater RSA-Schlüssel (PEM)", "secret",
          hint="PEM-Inhalt (-----BEGIN PRIVATE KEY----- …)"),
    Field("gocardless_secret_id", "bank", "GoCardless: Secret-ID"),
    Field("gocardless_secret_key", "bank", "GoCardless: Secret-Key", "secret"),
    # Sozialversicherungswerte (automatischer Abruf)
    Field("sv_values_url", "payroll", "SV-Werte Quelle (HTTPS-URL)",
          hint="optional: eigener JSON-Feed oder ITSG/GKV-AG Stammdatendatei-XML"),
    # GitHub Self-Updater (auch direkt unter Version & Sicherung steuerbar)
    Field("auto_update_enabled", "updates", "Tägliches automatisches Update von GitHub", "bool",
          hint="Prüft täglich auf neue Versionen und führt nach vorheriger Sicherung automatisch ein Update durch"),
    Field("update_repo", "updates", "GitHub-Repository (owner/repo)",
          hint="Standard: schlummer13/openemployed"),
    Field("update_branch", "updates", "GitHub-Branch",
          hint="Standard: main"),
)
BY_KEY = {f.key: f for f in FIELDS}
_ENV_DEFAULTS: dict[str, Any] = {}
_LAST_APPLIED_TS: Any = None


async def ensure_fresh(conn: AsyncConnection, tenant_id: UUID) -> bool:
    """Lädt Einstellungen aus der DB nach, falls ein anderer Worker sie aktualisiert hat."""
    global _LAST_APPLIED_TS
    try:
        latest = await conn.scalar(text("SELECT max(updated_at) FROM app_settings WHERE tenant_id = :t"), {"t": tenant_id})
        if latest != _LAST_APPLIED_TS:
            _apply(await _load(conn, tenant_id))
            _LAST_APPLIED_TS = latest
            return True
    except Exception:
        log.debug("Einstellungs-Refresh übersprungen", exc_info=True)
    return False


def _fernet() -> Any:
    from cryptography.fernet import Fernet

    key = hashlib.sha256(b"openemployed-settings:" + get_settings().session_secret.get_secret_value().encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def _apply(overrides: dict[str, Any]) -> None:
    """Überträgt Werte auf das (zwischengespeicherte) Settings-Objekt; Umgebungswerte bleiben als Rückfall erhalten."""
    s = get_settings()
    for key in BY_KEY:
        if key not in _ENV_DEFAULTS:
            _ENV_DEFAULTS[key] = getattr(s, key)
    for key, field in BY_KEY.items():
        value = overrides.get(key, _ENV_DEFAULTS[key])
        if field.kind == "secret" and not isinstance(value, SecretStr):
            value = SecretStr(str(value or ""))
        object.__setattr__(s, key, value)


async def _load(conn: AsyncConnection, tenant_id: UUID) -> dict[str, Any]:
    rows = await conn.execute(text("SELECT key, value, secret FROM app_settings WHERE tenant_id = :t"), {"t": tenant_id})
    out: dict[str, Any] = {}
    f = None
    for r in rows:
        if r.key not in BY_KEY:
            continue
        if r.secret is not None:
            f = f or _fernet()
            try:
                out[r.key] = SecretStr(f.decrypt(r.secret.encode()).decode())
            except Exception:  # Schlüssel geändert (SESSION_SECRET neu) – Geheimnis neu eingeben
                log.warning("Einstellung %s konnte nicht entschlüsselt werden", r.key)
        else:
            out[r.key] = r.value
    return out


async def load_into_settings(engine: AsyncEngine, tenant_id: UUID) -> None:
    try:
        async with engine.connect() as conn:
            _apply(await _load(conn, tenant_id))
    except Exception:  # Tabelle fehlt (Migration läuft noch) – Umgebungswerte gelten
        log.info("App-Einstellungen nicht geladen – es gelten die Werte der Umgebung")


def _public(value: Any, field: Field) -> Any:
    if field.kind == "secret":
        return bool(value.get_secret_value() if isinstance(value, SecretStr) else value)
    return value


async def overview(conn: AsyncConnection, tenant_id: UUID) -> dict[str, Any]:
    await ensure_fresh(conn, tenant_id)
    stored = await _load(conn, tenant_id)
    s = get_settings()
    return {"fields": [{"key": f.key, "group": f.group, "label": f.label, "kind": f.kind, "options": list(f.options), "hint": f.hint,
                        "value": _public(getattr(s, f.key), f), "source": "app" if f.key in stored else "env"} for f in FIELDS]}


def _coerce(field: Field, value: Any) -> Any:
    if value is None:
        return None
    if field.kind == "bool":
        return bool(value)
    if field.kind == "int":
        return int(value) if str(value).strip() else 0
    if field.kind == "select" and str(value) not in field.options:
        raise ConflictError(f"{field.label}: ungültiger Wert")
    return str(value).strip()


async def save(conn: AsyncConnection, tenant_id: UUID, changes: dict[str, Any], actor: str) -> dict[str, Any]:
    """``changes``: Schlüssel → neuer Wert; ``None`` = auf den Wert der Umgebung zurücksetzen. Leere Geheimnisse bleiben unverändert."""
    unknown = set(changes) - set(BY_KEY)
    if unknown:
        raise ConflictError(f"Unbekannte Einstellung: {', '.join(sorted(unknown))}")
    stored = await _load(conn, tenant_id)
    merged = dict(stored)
    for key, raw in changes.items():
        field = BY_KEY[key]
        if raw is None:
            merged.pop(key, None)
        elif field.kind == "secret":
            if str(raw):
                merged[key] = SecretStr(str(raw))
        else:
            merged[key] = _coerce(field, raw)
    # Gesamtkonfiguration prüfen, bevor etwas gespeichert wird
    s = get_settings()
    candidate = {k: getattr(s, k) for k in Settings.model_fields}
    candidate.update({k: _ENV_DEFAULTS.get(k, candidate[k]) for k in BY_KEY})
    candidate.update(merged)
    try:
        Settings(**candidate, _env_file=None)
    except ValidationError as exc:
        raise ConflictError("; ".join(e["msg"].removeprefix("Value error, ") for e in exc.errors()[:3])) from exc
    f = _fernet()
    for key in changes:
        field = BY_KEY[key]
        if key not in merged:
            await conn.execute(text("DELETE FROM app_settings WHERE tenant_id = :t AND key = :k"), {"t": tenant_id, "k": key})
            continue
        value = merged[key]
        secret = f.encrypt(value.get_secret_value().encode()).decode() if field.kind == "secret" else None
        await conn.execute(text(
            "INSERT INTO app_settings (tenant_id, key, value, secret, updated_by) VALUES (:t, :k, CAST(:v AS jsonb), :s, :a) "
            "ON CONFLICT (tenant_id, key) DO UPDATE SET value = EXCLUDED.value, secret = EXCLUDED.secret, updated_by = :a, updated_at = "
            "now()"),
            {"t": tenant_id, "k": key, "v": None if secret else json.dumps(value), "s": secret, "a": actor})
    await audit.record(conn, tenant_id=tenant_id, actor=actor, action="settings.updated", entity_type="settings", entity_id=tenant_id,
                       after={k: ("***" if BY_KEY[k].kind == "secret" else merged.get(k)) for k in changes})
    _apply(merged)
    return await overview(conn, tenant_id)
