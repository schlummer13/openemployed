"""OAuth 2.1 (Authorization Code + PKCE) für den MCP-Server – damit sich Claude (claude.ai / Claude-App) als „Connector“
mit dem eigenen OpenEmployed-Konto verbinden kann, ohne dass ein API-Schlüssel kopiert werden muss.

Ablauf (RFC 9728 / RFC 8414 / RFC 7591, MCP-Autorisierung):
1. Claude ruft ``POST /api/mcp`` ohne Token auf und erhält 401 mit ``WWW-Authenticate: Bearer resource_metadata=…``.
2. Claude liest die Metadaten, registriert sich selbst (``/register``, stateless: ``client_id`` ist ein signierter Wert),
   schickt den Benutzer zu ``/authorize``. Dort meldet sich der Benutzer normal an (Google/Microsoft/OIDC/Passwort) und
   bestätigt auf einer Zustimmungsseite ausdrücklich den Zugriff.
3. Claude tauscht den kurzlebigen Code mit PKCE gegen ein Zugriffstoken (``/token``).

Das Zugriffstoken ist ein normaler OpenEmployed-API-Schlüssel (``sl_…``, nur als Hash gespeichert, in der Verwaltung sichtbar und
widerrufbar, 30 Tage gültig). Die Rechte folgen der Rolle: Geschäftsführung und Buchhaltung → Rolle „Buchhaltung“,
Steuerberater → „Steuerberater (nur lesen)“. Verwaltung, Benutzer und Einstellungen sind darüber nie möglich.

Zustandslos signiert (HMAC mit dem Sitzungsgeheimnis): client_id, Autorisierungsanfrage und Code. Offene Weiterleitungen sind
ausgeschlossen, weil ``redirect_uri`` exakt mit der Registrierung übereinstimmen muss und der Benutzer zustimmen muss.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import threading
import time
from typing import Any
from urllib.parse import urlsplit

from app.auth import signed_cookie
from app.core.config import get_settings

CLIENT_MAX_AGE = 365 * 24 * 3600
REQUEST_MAX_AGE = 15 * 60
CODE_MAX_AGE = 120
TOKEN_DAYS = 30
MAX_REDIRECT_URIS = 5
SCOPE = "mcp"

# Rolle des angemeldeten Benutzers → Rolle des Zugriffstokens (nur Rollen, die ein API-Schlüssel haben darf)
TOKEN_ROLE = {"admin": "accounting", "accounting": "accounting", "advisor": "advisor"}


class OAuthError(Exception):
    def __init__(self, code: str, description: str, status: int = 400) -> None:
        super().__init__(description)
        self.code = code
        self.description = description
        self.status = status


def _secret() -> str:
    return get_settings().session_secret.get_secret_value()


def issuer() -> str:
    return get_settings().app_origin.rstrip("/")


def mcp_url() -> str:
    return f"{issuer()}/api/mcp"


def protected_resource_metadata() -> dict[str, Any]:
    return {
        "resource": mcp_url(),
        "authorization_servers": [issuer()],
        "bearer_methods_supported": ["header"],
        "scopes_supported": [SCOPE],
        "resource_name": "OpenEmployed MCP",
    }


def authorization_server_metadata() -> dict[str, Any]:
    base = f"{issuer()}/api/mcp/oauth"
    return {
        "issuer": issuer(),
        "authorization_endpoint": f"{base}/authorize",
        "token_endpoint": f"{base}/token",
        "registration_endpoint": f"{base}/register",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none"],
        "scopes_supported": [SCOPE],
    }


def www_authenticate() -> str:
    return f'Bearer resource_metadata="{issuer()}/.well-known/oauth-protected-resource"'


# ───────────────────────── Registrierung (RFC 7591, zustandslos) ─────────────────────────


def valid_redirect_uri(uri: str) -> bool:
    """https:// (beliebiger Host) oder http:// nur für localhost/127.0.0.1 (native Clients); keine Fragmente."""
    if not isinstance(uri, str) or len(uri) > 500 or any(ord(c) < 32 for c in uri):
        return False
    parts = urlsplit(uri)
    if parts.fragment or not parts.hostname:
        return False
    if parts.scheme == "https":
        return True
    return parts.scheme == "http" and parts.hostname in ("localhost", "127.0.0.1", "[::1]", "::1")


def register_client(body: dict[str, Any]) -> dict[str, Any]:
    uris = body.get("redirect_uris")
    if not isinstance(uris, list) or not uris or len(uris) > MAX_REDIRECT_URIS or not all(valid_redirect_uri(u) for u in uris):
        raise OAuthError("invalid_redirect_uri", "redirect_uris fehlt oder enthält ungültige Adressen (https erforderlich)")
    name = str(body.get("client_name") or "MCP-Client")[:80]
    client_id = signed_cookie.sign({"t": "client", "u": uris, "n": name}, _secret(), max_age_seconds=CLIENT_MAX_AGE)
    return {
        "client_id": client_id,
        "client_name": name,
        "redirect_uris": uris,
        "grant_types": ["authorization_code"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
        "scope": SCOPE,
    }


def load_client(client_id: str | None) -> dict[str, Any]:
    data = signed_cookie.verify(client_id, _secret())
    if not data or data.get("t") != "client":
        raise OAuthError("invalid_client", "Unbekannter oder abgelaufener Client – bitte neu verbinden", 401)
    return data


# ───────────────────────── Autorisierung ─────────────────────────


def check_authorize_params(q: dict[str, str]) -> dict[str, Any]:
    """Prüft die Anfrage und liefert die gesicherten Werte (client, redirect_uri, state, challenge)."""
    client = load_client(q.get("client_id"))
    redirect_uri = q.get("redirect_uri") or ""
    if redirect_uri not in client["u"]:
        raise OAuthError("invalid_request", "redirect_uri stimmt nicht mit der Registrierung überein")
    if q.get("response_type") != "code":
        raise OAuthError("unsupported_response_type", "Nur response_type=code wird unterstützt")
    challenge = q.get("code_challenge") or ""
    if q.get("code_challenge_method") != "S256" or not (43 <= len(challenge) <= 128):
        raise OAuthError("invalid_request", "PKCE (code_challenge_method=S256) ist erforderlich")
    return {"client_id": q["client_id"], "name": client["n"], "redirect_uri": redirect_uri,
            "state": (q.get("state") or "")[:500], "challenge": challenge}


def sign_request(params: dict[str, Any]) -> str:
    return signed_cookie.sign({"t": "req", **params}, _secret(), max_age_seconds=REQUEST_MAX_AGE)


def load_request(token: str | None) -> dict[str, Any]:
    data = signed_cookie.verify(token, _secret())
    if not data or data.get("t") != "req":
        raise OAuthError("invalid_request", "Die Anfrage ist abgelaufen – bitte den Vorgang in Claude erneut starten")
    return data


def make_code(params: dict[str, Any], *, user_id: str, email: str, role: str, tenant_id: str) -> str:
    return signed_cookie.sign(
        {"t": "code", "cid": params["client_id"], "ru": params["redirect_uri"], "ch": params["challenge"],
         "uid": user_id, "em": email, "ro": role, "te": tenant_id, "n": time.time_ns()},
        _secret(), max_age_seconds=CODE_MAX_AGE)


_used: dict[str, float] = {}
_used_lock = threading.Lock()


def _consume_once(code: str) -> bool:
    """Best-Effort-Einmalverwendung (pro Prozess); zusätzlich schützt PKCE und die kurze Gültigkeit."""
    key = hashlib.sha256(code.encode()).hexdigest()
    now = time.time()
    with _used_lock:
        for k in [k for k, exp in _used.items() if exp < now]:
            del _used[k]
        if key in _used:
            return False
        _used[key] = now + CODE_MAX_AGE + 5
    return True


def pkce_ok(verifier: str, challenge: str) -> bool:
    digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii", "ignore")).digest()).rstrip(b"=").decode()
    return hmac.compare_digest(digest, challenge)


def redeem_code(form: dict[str, str]) -> dict[str, Any]:
    if form.get("grant_type") != "authorization_code":
        raise OAuthError("unsupported_grant_type", "Nur grant_type=authorization_code wird unterstützt")
    code = form.get("code") or ""
    data = signed_cookie.verify(code, _secret())
    if not data or data.get("t") != "code":
        raise OAuthError("invalid_grant", "Code ungültig oder abgelaufen")
    if data["cid"] != form.get("client_id") or data["ru"] != form.get("redirect_uri"):
        raise OAuthError("invalid_grant", "client_id oder redirect_uri passen nicht zum Code")
    verifier = form.get("code_verifier") or ""
    if not (43 <= len(verifier) <= 128) or not pkce_ok(verifier, data["ch"]):
        raise OAuthError("invalid_grant", "PKCE-Prüfung fehlgeschlagen")
    if not _consume_once(code):
        raise OAuthError("invalid_grant", "Code wurde bereits verwendet")
    return data


# ───────────────────────── Zustimmungsseite ─────────────────────────

_PAGE = """<!doctype html><html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title><style>
body{{font:16px/1.5 system-ui,sans-serif;background:#f1f5f9;color:#0f172a;display:grid;place-items:center;min-height:100vh;margin:0}}
main{{background:#fff;border-radius:16px;box-shadow:0 8px 30px rgba(15,23,42,.12);padding:28px;max-width:440px;width:calc(100% - 32px)}}
h1{{font-size:20px;margin:0 0 12px}}li{{margin:4px 0}}.muted{{color:#64748b;font-size:14px}}
.row{{display:flex;gap:10px;margin-top:20px}}
button{{flex:1;padding:11px;border-radius:10px;border:1px solid #cbd5e1;background:#fff;font:inherit;cursor:pointer}}
button.ok{{background:#0d6662;color:#fff;border-color:#0d6662}}code{{background:#f1f5f9;padding:1px 5px;border-radius:5px}}
</style></head><body><main>{body}</main></body></html>"""


def page(title: str, body: str) -> str:
    return _PAGE.format(title=html.escape(title), body=body)


def consent_page(*, client_name: str, redirect_host: str, email: str, role_label: str, req_token: str, readonly: bool) -> str:
    what = ("Daten lesen (Rechnungen, Belege, Buchhaltung, Steuern, Termine)" if readonly else
            "Daten lesen und – soweit in den Einstellungen freigegeben – Entwürfe anlegen (Rechnungen, Belege, Termine)")
    body = f"""<h1>Zugriff erlauben?</h1>
<p><b>{html.escape(client_name)}</b> möchte sich mit deinem OpenEmployed-Konto <b>{html.escape(email)}</b> verbinden.</p>
<ul><li>Rolle: <b>{html.escape(role_label)}</b></li><li>Erlaubt: {html.escape(what)}</li>
<li>Nicht möglich: Benutzer, Einstellungen, Festschreibung, Storno, Lohnfreigabe, SEPA-Zahlungen</li></ul>
<p class="muted">Nach der Bestätigung wirst du zu <code>{html.escape(redirect_host)}</code> weitergeleitet. Nur zustimmen, wenn du den
Vorgang selbst in Claude gestartet hast. Der Zugriff gilt {TOKEN_DAYS} Tage und lässt sich jederzeit unter
<i>System &amp; Integrationen → API-Schlüssel</i> widerrufen.</p>
<form method="post" action="/api/mcp/oauth/consent">
<input type="hidden" name="req" value="{html.escape(req_token)}">
<div class="row"><button name="decision" value="deny" type="submit">Ablehnen</button>
<button class="ok" name="decision" value="allow" type="submit">Erlauben</button></div></form>"""
    return page("Zugriff erlauben", body)


def redirect_page(url: str) -> str:
    """Weiterleitung per Seite statt 303: die CSP der App (form-action 'self') würde ein Formular-Redirect zu Claude blockieren."""
    safe = html.escape(url, quote=True)
    body = (f'<h1>Weiter zu Claude …</h1>'
            f'<p class="muted">Falls nichts passiert: <a href="{safe}">hier klicken</a>.</p>'
            f'<meta http-equiv="refresh" content="0;url={safe}">')
    return page("Weiterleitung", body)


def error_page(message: str) -> str:
    return page("Fehler", f"<h1>Verbindung nicht möglich</h1><p>{html.escape(message)}</p>")
