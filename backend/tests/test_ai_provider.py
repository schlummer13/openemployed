"""Tests für feste MCP-Module (statt Ollama), Subsembly FINTS/Connect, Live-Einstellungen & GitHub-Self-Updater."""

from __future__ import annotations

import datetime as dt
import json
import uuid
from pathlib import Path
from typing import Any

import pytest

from app.auth.roles import BUILTIN, allowed
from app.auth.store import User
from app.core.config import get_settings
from app.services import automation, fints_bank, mcp_server, settings_store, updater


def _make_user(role: str) -> User:
    perms = tuple(sorted(BUILTIN[role].items()))
    return User(id=uuid.uuid4(), email=f"{role}@example.de", name=role, picture=None, role=role, permissions=perms)


def test_settings_store_exposes_live_fints_elster_subsembly_mcp_and_updater_fields() -> None:
    expected = {
        "fints_product_id",
        "elster_hersteller_id",
        "elster_test_mode",
        "subsembly_login",
        "subsembly_token",
        "mcp_enabled",
        "mcp_invoices",
        "mcp_receipts",
        "mcp_accounting",
        "mcp_taxes",
        "mcp_payroll",
        "mcp_handbook",
        "mcp_allow_drafts",
        "auto_update_enabled",
        "update_repo",
        "update_branch",
    }
    assert expected.issubset(settings_store.BY_KEY)
    assert "ollama_model" not in settings_store.BY_KEY
    assert settings_store.BY_KEY["ai_provider"].options == ("none", "anthropic")


def test_subsembly_fints_connect_constants_and_status() -> None:
    assert fints_bank.FINTS_CONNECT_BANK_CODE == "92020000"
    assert fints_bank.FINTS_CONNECT_SERVER_URL == "https://banksapi.io/fints"
    st = fints_bank.subsembly_status()
    assert st["bank_code"] == "92020000"
    assert st["server_url"] == "https://banksapi.io/fints"
    assert st["shop_url"] == "https://subsembly.com/shop/"


@pytest.mark.anyio
async def test_mcp_disabled_by_default_and_toggles_respect_rbac() -> None:
    s = get_settings()
    orig = {k: getattr(s, k) for k in ("mcp_enabled", "mcp_handbook", "mcp_invoices", "mcp_allow_drafts")}
    try:
        for k in orig:
            object.__setattr__(s, k, False)
        admin = _make_user("admin")
        advisor = _make_user("advisor")
        employee = _make_user("employee")

        # Initialize geht immer, tools/list lehnt ab wenn MCP aus ist
        init = await mcp_server.handle_rpc(None, uuid.uuid4(), admin, {"jsonrpc": "2.0", "id": 1, "method": "initialize"})  # type: ignore[arg-type]
        assert init is not None and init["result"]["serverInfo"]["name"] == "openemployed"

        disabled = await mcp_server.handle_rpc(None, uuid.uuid4(), admin, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})  # type: ignore[arg-type]
        assert disabled is not None and "error" in disabled

        # Jetzt MCP + Handbuch + Rechnungen einschalten (ohne Entwurfs-Schreibrecht)
        object.__setattr__(s, "mcp_enabled", True)
        object.__setattr__(s, "mcp_handbook", True)
        object.__setattr__(s, "mcp_invoices", True)

        admin_tools = {t.name for t in mcp_server.enabled_tools_for(admin)}
        assert "search_handbook" in admin_tools
        assert "list_invoices" in admin_tools
        assert "create_appointment" not in admin_tools  # mcp_allow_drafts noch aus

        # Mitarbeiter hat kein sales/invoices-Leserecht → sieht list_invoices NICHT
        emp_tools = {t.name for t in mcp_server.enabled_tools_for(employee)}
        assert "list_invoices" not in emp_tools

        # Mit Entwurfs-Schreibrecht: Admin sieht create_appointment, Steuerberater (nur lesen) nicht!
        object.__setattr__(s, "mcp_allow_drafts", True)
        assert "create_appointment" in {t.name for t in mcp_server.enabled_tools_for(admin)}
        assert "create_appointment" not in {t.name for t in mcp_server.enabled_tools_for(advisor)}

        # Echter Tool-Aufruf auf search_handbook (keine DB nötig)
        call_res = await mcp_server.handle_rpc(
            None, uuid.uuid4(), admin,  # type: ignore[arg-type]
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "search_handbook", "arguments": {"query": "GoBD"}}},
        )
        assert call_res is not None and call_res["result"]["isError"] is False
        assert allowed("advisor", "POST", "/api/mcp") is True
    finally:
        for k, v in orig.items():
            object.__setattr__(s, k, v)


def test_github_updater_trigger_and_daily_job(tmp_path: Path) -> None:
    assert "github_update" in automation.BY_KEY
    assert automation.BY_KEY["github_update"].schedule == "daily@3"

    # Ohne Heartbeat muss request_update ablehnen
    with pytest.raises(updater.UpdateError):
        updater.request_update("admin@test.de", base=tmp_path)

    # Mit frischem Heartbeat schreibt request_update eine gültige Trigger-Datei
    (tmp_path / updater.HEARTBEAT_FILE).write_text(dt.datetime.now(dt.UTC).isoformat(), encoding="utf-8")
    (tmp_path / updater.SHA_FILE).write_text("abc123456789", encoding="utf-8")
    st = updater.request_update("admin@test.de", reason="manual", base=tmp_path)
    assert st["updater_ready"] is True
    assert st["requested"] is True
    req_data: dict[str, Any] = json.loads((tmp_path / updater.REQUEST_FILE).read_text(encoding="utf-8"))
    assert req_data["requested_by"] == "admin@test.de"
    assert req_data["branch"] == get_settings().update_branch


def test_backup_trigger_heartbeat_and_permission_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services import system

    backups_dir = tmp_path / "backups"
    trigger_dir = tmp_path / "trigger"
    backups_dir.mkdir()
    trigger_dir.mkdir()

    st = system.backups(base=backups_dir, trigger_dir=trigger_dir)
    assert st["available"] is True
    assert st["service_running"] is False
    assert st["requested"] is False

    (trigger_dir / system.HEARTBEAT_FILE).write_text(dt.datetime.now(dt.UTC).isoformat(), encoding="utf-8")
    system.request_backup(base=backups_dir, trigger_dir=trigger_dir)
    st2 = system.backups(base=backups_dir, trigger_dir=trigger_dir)
    assert st2["service_running"] is True
    assert st2["requested"] is True

    # Simulierte fehlende Schreibrechte → klare BackupError statt 500
    def deny(*_a: Any, **_kw: Any) -> int:
        raise PermissionError("read-only")

    monkeypatch.setattr(Path, "write_text", deny)
    with pytest.raises(system.BackupError):
        system.request_backup(base=backups_dir, trigger_dir=trigger_dir)


async def test_mcp_create_invoice_draft_is_gated_and_validated(monkeypatch: pytest.MonkeyPatch) -> None:
    """create_invoice_draft braucht Modul + Entwurfsrecht + sales/invoices-Schreibrecht, validiert streng und gibt nie frei."""
    from app.services import invoices as inv

    s = get_settings()
    orig = {k: getattr(s, k) for k in ("mcp_enabled", "mcp_invoices", "mcp_allow_drafts")}
    admin = _make_user("admin")
    advisor = _make_user("advisor")
    captured: dict[str, Any] = {}

    async def fake_create_draft(conn: Any, tenant_id: Any, data: Any, actor: str) -> dict[str, Any]:
        captured["data"], captured["actor"] = data, actor
        return {"id": str(uuid.uuid4()), "status": "draft", "number": None}

    monkeypatch.setattr(inv, "create_draft", fake_create_draft)
    try:
        object.__setattr__(s, "mcp_enabled", True)
        object.__setattr__(s, "mcp_invoices", True)
        object.__setattr__(s, "mcp_allow_drafts", False)
        assert "create_invoice_draft" not in {t.name for t in mcp_server.enabled_tools_for(admin)}

        object.__setattr__(s, "mcp_allow_drafts", True)
        assert "create_invoice_draft" in {t.name for t in mcp_server.enabled_tools_for(admin)}
        assert "create_invoice_draft" not in {t.name for t in mcp_server.enabled_tools_for(advisor)}

        def call(arguments: dict[str, Any]) -> Any:
            return mcp_server.handle_rpc(
                None, uuid.uuid4(), admin,  # type: ignore[arg-type]
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                 "params": {"name": "create_invoice_draft", "arguments": arguments}},
            )

        ok = await call({"customer_id": str(uuid.uuid4()),
                         "lines": [{"description": "Beratung", "quantity": "2", "unit_price": "100.00"}]})
        assert ok is not None and ok["result"]["isError"] is False
        assert captured["actor"] == f"mcp:{admin.email}"
        assert captured["data"].lines[0].tax_case == "OUT_DE_19"
        assert "Freigabe" in ok["result"]["content"][0]["text"]

        captured.clear()
        bad_calls: list[dict[str, Any]] = [{"lines": []},                                                    # Kunde fehlt, keine Positionen
                    {"customer_id": "kein-uuid", "lines": [{"description": "x", "quantity": "1", "unit_price": "1"}]},
                    {"customer_id": str(uuid.uuid4()), "status": "issued",           # unbekanntes Feld (extra=forbid)
                     "lines": [{"description": "x", "quantity": "1", "unit_price": "1"}]}]
        for bad in bad_calls:
            res = await call(bad)
            assert res is not None and res["result"]["isError"] is True
        assert not captured  # fehlerhafte Aufrufe erreichen den Service nicht
    finally:
        for k, v in orig.items():
            object.__setattr__(s, k, v)


async def test_mcp_accounting_write_tools_are_gated_and_validated(monkeypatch: pytest.MonkeyPatch) -> None:
    """Lieferant, Beleg-Entwurf und Bank-Zuordnung: nur mit Modul + Entwurfsrecht + Schreibrecht; Festschreibung bleibt gesperrt."""
    from app.services import bank as bk
    from app.services import receipts as rc

    s = get_settings()
    keys = ("mcp_enabled", "mcp_receipts", "mcp_accounting", "mcp_allow_drafts")
    orig = {k: getattr(s, k) for k in keys}
    admin = _make_user("admin")
    advisor = _make_user("advisor")
    calls: dict[str, Any] = {}

    async def fake_save_draft(conn: Any, tenant_id: Any, data: dict[str, Any], actor: str, receipt_id: Any = None) -> dict[str, Any]:
        calls["receipt"] = (data, actor)
        return {"id": str(uuid.uuid4()), "status": "draft"}

    async def fake_match(conn: Any, tenant_id: Any, tx_id: Any, receipt_id: Any, actor: str) -> None:
        calls["match"] = (tx_id, receipt_id, actor)

    async def fake_ignore(conn: Any, tenant_id: Any, tx_id: Any, note: Any, actor: str) -> None:
        calls["ignore"] = (tx_id, note, actor)

    monkeypatch.setattr(rc, "save_draft", fake_save_draft)
    monkeypatch.setattr(bk, "match_receipt", fake_match)
    monkeypatch.setattr(bk, "ignore", fake_ignore)
    write_tools = {"create_supplier", "create_receipt_draft", "match_bank_receipt", "ignore_bank_transaction"}
    try:
        for k in ("mcp_enabled", "mcp_receipts", "mcp_accounting"):
            object.__setattr__(s, k, True)
        object.__setattr__(s, "mcp_allow_drafts", False)
        assert not write_tools & {t.name for t in mcp_server.enabled_tools_for(admin)}

        object.__setattr__(s, "mcp_allow_drafts", True)
        assert write_tools <= {t.name for t in mcp_server.enabled_tools_for(admin)}
        assert not write_tools & {t.name for t in mcp_server.enabled_tools_for(advisor)}
        # nie vorhanden: Buchen/Festschreiben/Storno/Lohn/SEPA
        assert not {"book_receipt", "reverse_receipt", "issue_invoice", "cancel_invoice"} & {t.name for t in mcp_server.TOOLS}

        def call(name: str, arguments: dict[str, Any]) -> Any:
            return mcp_server.handle_rpc(
                None, uuid.uuid4(), admin,  # type: ignore[arg-type]
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}})

        supplier = str(uuid.uuid4())
        ok = await call("create_receipt_draft", {"supplier_id": supplier, "receipt_date": "2026-01-15", "description": "Bürobedarf",
                                                 "category": "office", "tax_case": "IN_DE_19", "net_amount": "100.00",
                                                 "tax_amount": "19.00"})
        assert ok is not None and ok["result"]["isError"] is False
        assert calls["receipt"][1] == f"mcp:{admin.email}" and "Festschreibung" in ok["result"]["content"][0]["text"]

        bad = await call("create_receipt_draft", {"supplier_id": supplier, "net_amount": "1", "status": "booked"})
        assert bad is not None and bad["result"]["isError"] is True

        tx, rid = str(uuid.uuid4()), str(uuid.uuid4())
        assert (await call("match_bank_receipt", {"transaction_id": tx, "receipt_id": rid}))["result"]["isError"] is False  # type: ignore[index]
        assert calls["match"][2] == f"mcp:{admin.email}"
        assert (await call("ignore_bank_transaction", {"transaction_id": tx, "note": "privat"}))["result"]["isError"] is False  # type: ignore[index]
        assert calls["ignore"][1] == "privat"
        invalid = await call("match_bank_receipt", {"transaction_id": "kein-uuid", "receipt_id": rid})
        assert invalid is not None and invalid["result"]["isError"] is True
    finally:
        for k, v in orig.items():
            object.__setattr__(s, k, v)


def test_pdf_design_css_is_safe_and_varies_by_layout() -> None:
    """Das gewählte Layout verändert die Vorlage; freie Eingaben gelangen nie ins CSS."""
    from app.einvoice import pdf as pdf_module

    modern = pdf_module.design_css("modern", "#1d4ed8", "sans")
    assert "#1d4ed8" in modern and "background: #1d4ed8" in modern
    assert "DejaVu Serif" in pdf_module.design_css("elegant", "#000000", "sans")
    assert "font-size: 8pt" in pdf_module.design_css("kompakt", None, None)
    evil = pdf_module.design_css("klassisch", "red; } body { display:none", "evil")
    assert "display:none" not in evil and "evil" not in evil

    html = pdf_module.render_html("VORSCHAU", pdf_module.sample_snapshot(), logo_data_uri=None,
                                  css=pdf_module.design_css("modern", "#1d4ed8", "serif"))
    assert "Muster GmbH" in html and "1.582,70" in html and "background: #1d4ed8" in html


async def test_mcp_customer_and_product_creation_is_gated_and_validated(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services import masterdata as md

    s = get_settings()
    orig = {k: getattr(s, k) for k in ("mcp_enabled", "mcp_invoices", "mcp_allow_drafts")}
    admin, advisor = _make_user("admin"), _make_user("advisor")
    seen: dict[str, Any] = {}

    async def fake_customer(conn: Any, tenant_id: Any, data: Any, actor: str) -> dict[str, Any]:
        seen["customer"] = (data.company_name, actor)
        return {"id": uuid.uuid4()}

    async def fake_product(conn: Any, tenant_id: Any, data: Any, actor: str) -> dict[str, Any]:
        seen["product"] = (data.sku, str(data.price), actor)
        return {"id": uuid.uuid4()}

    monkeypatch.setattr(md, "create_customer", fake_customer)
    monkeypatch.setattr(md, "create_product", fake_product)
    monkeypatch.setattr(md, "customer_out", lambda r: {"id": str(r["id"])})
    monkeypatch.setattr(md, "product_out", lambda r: {"id": str(r["id"])})
    names = {"create_customer", "create_product"}
    try:
        for k in ("mcp_enabled", "mcp_invoices"):
            object.__setattr__(s, k, True)
        object.__setattr__(s, "mcp_allow_drafts", False)
        assert not names & {t.name for t in mcp_server.enabled_tools_for(admin)}
        object.__setattr__(s, "mcp_allow_drafts", True)
        assert names <= {t.name for t in mcp_server.enabled_tools_for(admin)}
        assert not names & {t.name for t in mcp_server.enabled_tools_for(advisor)}

        def call(name: str, arguments: dict[str, Any]) -> Any:
            return mcp_server.handle_rpc(
                None, uuid.uuid4(), admin,  # type: ignore[arg-type]
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}})

        ok = await call("create_customer", {"customer_type": "b2b", "company_name": "Beispiel AG", "email": "info@beispiel.example",
                                            "street": "Weg 1", "postal_code": "50667", "city": "Köln"})
        assert ok["result"]["isError"] is False and seen["customer"] == ("Beispiel AG", f"mcp:{admin.email}")
        bad = await call("create_customer", {"customer_type": "b2b", "email": "kaputt", "street": "x", "postal_code": "1", "city": "y"})
        assert bad["result"]["isError"] is True
        prod = await call("create_product", {"sku": "BERATUNG-1", "name": "Beratung", "price": "95.00", "unit_code": "HUR"})
        assert prod["result"]["isError"] is False and seen["product"][0] == "BERATUNG-1" and seen["product"][2] == f"mcp:{admin.email}"
        assert (await call("create_product", {"sku": "bad sku!", "name": "x", "price": "1"}))["result"]["isError"] is True
        assert (await call("create_product", {"sku": "A", "name": "x", "price": "-5"}))["result"]["isError"] is True
    finally:
        for k, v in orig.items():
            object.__setattr__(s, k, v)
