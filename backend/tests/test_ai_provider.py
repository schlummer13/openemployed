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
