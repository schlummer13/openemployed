"""OAuth 2.1 für den MCP-Server (Claude-Connector): Metadaten, Registrierung, PKCE, Zustimmung, Token und 401-Header."""

from __future__ import annotations

import base64
import hashlib
import re
import secrets
import uuid
from collections.abc import Callable, Iterator
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from app.api import mcp_oauth_routes
from app.services import api_keys, mcp_oauth

REDIRECT = "https://claude.ai/api/mcp/auth_callback"
CREATED: list[dict[str, Any]] = []


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


@pytest.fixture(autouse=True)
def _oauth_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """MCP ist „eingeschaltet“, ohne Datenbank: Schalter, Transaktion und Schlüsselvergabe werden ersetzt."""
    async def enabled(_request: Any) -> bool:
        return True

    async def fake_run(_request: Any, fn: Callable[[Any], Any]) -> Any:
        return await fn(None)

    CREATED.clear()

    async def fake_create(_conn: Any, tenant_id: Any, name: str, role: str, days: int | None, actor: str) -> dict[str, Any]:
        CREATED.append({"tenant_id": tenant_id, "name": name, "role": role, "days": days, "actor": actor})
        return {"id": uuid.uuid4(), "key": "sl_test_" + secrets.token_urlsafe(16), "prefix": "test"}

    monkeypatch.setattr(mcp_oauth_routes, "_mcp_enabled", enabled)
    monkeypatch.setattr(mcp_oauth_routes, "run", fake_run)
    monkeypatch.setattr(api_keys, "create", fake_create)
    monkeypatch.setattr(mcp_oauth, "_used", {})
    yield



def _register(client: TestClient, uris: list[str] | None = None) -> str:
    r = client.post("/api/mcp/oauth/register", json={"redirect_uris": uris or [REDIRECT], "client_name": "Claude"})
    assert r.status_code == 201, r.text
    return str(r.json()["client_id"])


def _authorize_params(client_id: str, challenge: str, **over: str) -> dict[str, str]:
    p = {"response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT, "code_challenge": challenge,
         "code_challenge_method": "S256", "state": "xyz"}
    p.update(over)
    return p


def _consent_req(html: str) -> str:
    m = re.search(r'name="req" value="([^"]+)"', html)
    assert m, html[:300]
    return m.group(1).replace("&amp;", "&")


def test_metadata_documents_are_public_and_consistent(client: TestClient) -> None:
    res = client.get("/.well-known/oauth-protected-resource")
    assert res.status_code == 200
    assert res.json()["resource"] == "http://testserver/api/mcp"
    assert res.json()["authorization_servers"] == ["http://testserver"]
    meta = client.get("/.well-known/oauth-authorization-server").json()
    assert meta["code_challenge_methods_supported"] == ["S256"]
    assert meta["token_endpoint"] == "http://testserver/api/mcp/oauth/token"
    assert meta["registration_endpoint"].endswith("/api/mcp/oauth/register")


def test_unauthenticated_mcp_call_points_to_oauth_metadata(client: TestClient) -> None:
    res = client.post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert res.status_code == 401
    assert "resource_metadata" in res.headers["www-authenticate"]
    assert "/.well-known/oauth-protected-resource" in res.headers["www-authenticate"]


def test_registration_rejects_unsafe_redirect_uris(client: TestClient) -> None:
    for bad in (["http://evil.example/cb"], ["javascript:alert(1)"], [], ["https://a.example/cb#frag"]):
        r = client.post("/api/mcp/oauth/register", json={"redirect_uris": bad})
        assert r.status_code == 400, bad
    assert client.post("/api/mcp/oauth/register", json={"redirect_uris": ["http://localhost:6274/cb"]}).status_code == 201


def test_authorize_requires_login_and_exact_redirect_uri(client: TestClient) -> None:
    cid = _register(client)
    _, challenge = _pkce()
    res = client.get("/api/mcp/oauth/authorize", params=_authorize_params(cid, challenge), follow_redirects=False)
    assert res.status_code == 302 and res.headers["location"].startswith("/login?next=")
    # fremde redirect_uri: Fehlerseite, niemals Weiterleitung dorthin
    bad = client.get("/api/mcp/oauth/authorize", params=_authorize_params(cid, challenge, redirect_uri="https://evil.example/cb"),
                     follow_redirects=False)
    assert bad.status_code == 400 and "location" not in bad.headers
    # ohne PKCE
    no_pkce = client.get("/api/mcp/oauth/authorize", params=_authorize_params(cid, challenge, code_challenge_method="plain"),
                         follow_redirects=False)
    assert no_pkce.status_code == 400


def test_full_flow_with_login_consent_and_token(auth_client: TestClient) -> None:
    c = auth_client
    cid = _register(c)
    verifier, challenge = _pkce()
    page = c.get("/api/mcp/oauth/authorize", params=_authorize_params(cid, challenge))
    assert page.status_code == 200 and "Zugriff erlauben" in page.text and "claude.ai" in page.text

    done = c.post("/api/mcp/oauth/consent", data={"req": _consent_req(page.text), "decision": "allow"})
    assert done.status_code == 200
    target = re.search(r'href="([^"]+)"', done.text)
    assert target
    url = target.group(1).replace("&amp;", "&")
    assert url.startswith(REDIRECT + "?")
    query = parse_qs(urlsplit(url).query)
    assert query["state"] == ["xyz"]
    code = query["code"][0]

    token_req = {"grant_type": "authorization_code", "code": code, "client_id": cid, "redirect_uri": REDIRECT,
                 "code_verifier": verifier}
    tok = c.post("/api/mcp/oauth/token", data=token_req)
    assert tok.status_code == 200, tok.text
    body = tok.json()
    assert body["access_token"].startswith("sl_") and body["token_type"] == "Bearer"
    assert body["expires_in"] == 30 * 86400
    # Geschäftsführung bekommt „Buchhaltung“, nie mehr Rechte; Schlüssel ist auf den Benutzer rückführbar
    assert CREATED[-1]["role"] == "accounting" and CREATED[-1]["days"] == 30
    assert CREATED[-1]["actor"] == "oauth:anna@beispiel.de"

    # Code ist nur einmal verwendbar
    again = c.post("/api/mcp/oauth/token", data=token_req)
    assert again.status_code == 400 and again.json()["error"] == "invalid_grant"


def test_token_rejects_wrong_verifier_client_and_redirect(auth_client: TestClient) -> None:
    c = auth_client
    cid = _register(c)
    verifier, challenge = _pkce()
    page = c.get("/api/mcp/oauth/authorize", params=_authorize_params(cid, challenge))
    done = c.post("/api/mcp/oauth/consent", data={"req": _consent_req(page.text), "decision": "allow"})
    code = parse_qs(urlsplit(re.search(r'href="([^"]+)"', done.text).group(1).replace("&amp;", "&")).query)["code"][0]  # type: ignore[union-attr]
    base = {"grant_type": "authorization_code", "code": code, "client_id": cid, "redirect_uri": REDIRECT, "code_verifier": verifier}

    for broken in ({"code_verifier": _pkce()[0]}, {"redirect_uri": "https://evil.example/cb"}, {"client_id": "anderer"},
                   {"grant_type": "password"}):
        res = c.post("/api/mcp/oauth/token", data={**base, **broken})
        assert res.status_code in (400, 401), broken
        assert "access_token" not in res.json()
    assert not CREATED  # es wurde kein Schlüssel ausgestellt


def test_deny_redirects_with_access_denied_and_issues_nothing(auth_client: TestClient) -> None:
    c = auth_client
    cid = _register(c)
    _, challenge = _pkce()
    page = c.get("/api/mcp/oauth/authorize", params=_authorize_params(cid, challenge))
    done = c.post("/api/mcp/oauth/consent", data={"req": _consent_req(page.text), "decision": "deny"})
    assert "error=access_denied" in done.text and "code=" not in done.text
    assert not CREATED


def test_consent_requires_same_origin_and_login(client: TestClient) -> None:
    cid = _register(client)
    _, challenge = _pkce()
    # Zustimmung ohne Sitzung wird abgelehnt
    res = client.post("/api/mcp/oauth/consent", data={"req": "x", "decision": "allow"})
    assert res.status_code in (400, 401)
    # fremde Herkunft: CSRF-Schutz greift (nur /register und /token sind ausgenommen)
    foreign = client.post("/api/mcp/oauth/consent", data={"req": "x", "decision": "allow"}, headers={"Origin": "https://evil.example"})
    assert foreign.status_code == 403
    assert cid and challenge


def test_roles_map_to_token_roles_without_admin_rights() -> None:
    assert mcp_oauth.TOKEN_ROLE == {"admin": "accounting", "accounting": "accounting", "advisor": "advisor"}
    assert "employee" not in mcp_oauth.TOKEN_ROLE


def test_design_preview_uses_company_data_and_validates(auth_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.api import core_routes
    from app.einvoice import pdf as pdf_module

    seen: dict[str, Any] = {}

    async def fake_company(_request: Any, sample: bool) -> tuple[Any, Any]:
        seen["sample"] = sample
        if sample:
            return None, None
        return ({**__import__("app.einvoice.design", fromlist=["x"]).sample_seller(), "legal_name": "Echte Firma GmbH", "iban": "DE89370400440532013000"},
                "data:image/png;base64,LOGO")

    def fake_pdf(opts: dict[str, Any], *, seller: Any = None, logo: Any = None) -> bytes:
        return bytes(b"%PDF-vorschau " + opts["design"].encode() + (b" " + seller["legal_name"].encode() if seller else b""))

    monkeypatch.setattr(core_routes, "_preview_company", fake_company)
    monkeypatch.setattr(pdf_module, "render_design_preview", fake_pdf)

    res = auth_client.get("/api/company-profile/design-preview-html", params={"design": "band", "accent": "#1d4ed8", "zebra": "true"})
    assert res.status_code == 200
    html = res.json()["html"]
    assert "Echte Firma GmbH" in html and "DE89 3704 0044 0532 0130 00" in html and "data:image/png;base64,LOGO" in html
    assert "margin: -20mm -20mm 8mm -25mm" in html and "nth-child(even)" in html and "position: static" in html and seen["sample"] is False

    thumb = auth_client.get("/api/company-profile/design-preview-html", params={"design": "minimal", "sample": "true"}).json()["html"]
    assert "Muster GmbH" in thumb and "LOGO" not in thumb and seen["sample"] is True

    pdf = auth_client.get("/api/company-profile/design-preview", params={"design": "modern"})
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf" and pdf.content.endswith(b"Echte Firma GmbH")
    for bad in ({"design": "bunt"}, {"accent": "rot"}, {"font": "comic"}, {"logo_pos": "oben"}, {"font_size": "riesig"}):
        assert auth_client.get("/api/company-profile/design-preview-html", params=bad).status_code == 422, bad


async def test_mcp_update_product_changes_only_given_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    """update_product findet per sku, ersetzt nur genannte Felder und lässt alles andere unverändert."""
    import uuid
    from decimal import Decimal

    from app.services import masterdata as md
    from app.services import mcp_server

    pid = uuid.uuid4()
    row = {"id": pid, "sku": "NH-PY-01", "name": "Nachhilfe Python", "description": None, "unit_code": "HUR", "price": Decimal("15.0000"),
           "price_basis": "net", "tax_case": "OUT_DE_19", "billing": "hourly", "active": True}
    saved: dict[str, object] = {}

    async def fake_list(_conn: object, _tenant: object, _inactive: bool) -> list[dict[str, object]]:
        return [row]

    async def fake_update(_conn: object, _tenant: object, product_id: object, data: object, actor: str) -> dict[str, object]:
        saved.update(id=product_id, data=data.model_dump(), actor=actor)  # type: ignore[attr-defined]
        return {**row, "price": Decimal("20.0000")}

    monkeypatch.setattr(md, "list_products", fake_list)
    monkeypatch.setattr(md, "update_product", fake_update)
    user = type("U", (), {"email": "admin@test.de"})()
    out = await mcp_server._update_product(None, uuid.uuid4(), user, {"sku": "NH-PY-01", "price": "20.00"})  # type: ignore[arg-type]
    assert saved["id"] == pid and saved["actor"] == "mcp:admin@test.de"
    assert saved["data"]["price"] == Decimal("20.00") and saved["data"]["name"] == "Nachhilfe Python"  # type: ignore[index]
    assert out["price"] == Decimal("20.0000")
    with pytest.raises(ValueError, match="nicht gefunden"):
        await mcp_server._update_product(None, uuid.uuid4(), user, {"sku": "GIBT-ES-NICHT", "price": "1"})  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="id oder sku"):
        await mcp_server._update_product(None, uuid.uuid4(), user, {"price": "1"})  # type: ignore[arg-type]


async def test_mcp_update_finance_settings_merges_and_validates(monkeypatch: pytest.MonkeyPatch) -> None:
    import uuid
    from decimal import Decimal

    from app.services import finance, mcp_server

    state = {"min_liquidity": Decimal("5000.00"), "monthly_fixed_costs": Decimal("0.00"), "offer_followup_days": 7,
             "offer_auto_reminder": False, "welcome_mail": True}
    saved: dict[str, object] = {}

    async def fake_settings(_c: object, _t: object) -> dict[str, object]:
        return dict(state)

    async def fake_save(_c: object, _t: object, data: dict[str, object], actor: str) -> dict[str, object]:
        saved.update(data=data, actor=actor)
        return data

    monkeypatch.setattr(finance, "settings", fake_settings)
    monkeypatch.setattr(finance, "save_settings", fake_save)
    user = type("U", (), {"email": "admin@test.de"})()
    await mcp_server._update_finance_settings(None, uuid.uuid4(), user, {"min_liquidity": "100.00"})  # type: ignore[arg-type]
    data = saved["data"]
    assert data["min_liquidity"] == Decimal("100.00") and data["offer_followup_days"] == 7 and data["welcome_mail"] is True  # type: ignore[index]
    assert saved["actor"] == "mcp:admin@test.de"
    for bad in ({"min_liquidity": "-1"}, {"offer_followup_days": 1}, {"unbekannt": 1}, {}):
        with pytest.raises(ValueError):
            await mcp_server._update_finance_settings(None, uuid.uuid4(), user, bad)  # type: ignore[arg-type]
