"""Systemstatus für die Verwaltung: Version, Datensicherungen, Integrität – ohne Shell-Zugriff aus der App."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

from app import __version__

BACKUP_DIR = Path("/backups")
TRIGGER_DIR = Path("/backup-trigger")
HEARTBEAT_FILE = "heartbeat"


class BackupError(RuntimeError):
    pass


def _service_running(trigger_dir: Path = TRIGGER_DIR) -> bool:
    hb = trigger_dir / HEARTBEAT_FILE
    if not hb.is_file():
        return False
    try:
        age = dt.datetime.now(dt.UTC).timestamp() - hb.stat().st_mtime
        return age < 120
    except OSError:
        return False


def backups(base: Path = BACKUP_DIR, trigger_dir: Path = TRIGGER_DIR) -> dict[str, Any]:
    if not base.exists():
        return {
            "available": False,
            "service_running": False,
            "files": [],
            "last_success": None,
            "last_failure": None,
            "requested": False,
        }

    def read(name: str) -> str | None:
        f = base / name
        return f.read_text().strip() if f.exists() else None

    files = []
    for kind in ("daily", "monthly", "yearly"):
        for f in sorted((base / kind).glob("*.dump"), key=lambda p: p.stat().st_mtime, reverse=True)[:30]:
            st = f.stat()
            sha = f.with_name(f.name + ".sha256")
            files.append({"kind": kind, "name": f.name, "size": st.st_size, "created": dt.datetime.fromtimestamp(st.st_mtime, dt.UTC),
                          "verified": sha.exists()})
    requested = (trigger_dir / ".request").exists() or (base / ".request").exists()
    return {
        "available": True,
        "service_running": _service_running(trigger_dir),
        "files": sorted(files, key=lambda x: x["created"], reverse=True)[:40],
        "last_success": read("last_success"),
        "last_failure": read("last_failure"),
        "requested": requested,
    }


def request_backup(base: Path = BACKUP_DIR, trigger_dir: Path = TRIGGER_DIR) -> None:
    target = trigger_dir if trigger_dir.exists() else base
    if not target.exists():
        raise FileNotFoundError("Sicherungsverzeichnis nicht eingebunden")
    try:
        (target / ".request").write_text(dt.datetime.now(dt.UTC).isoformat(), encoding="utf-8")
    except PermissionError as exc:
        raise BackupError(
            "Keine Schreibrechte im Sicherungs-Trigger (/backup-trigger) – bitte den Container „backup“ starten oder neu starten"
        ) from exc
    except OSError as exc:
        raise BackupError(f"Sicherung konnte nicht angefordert werden: {exc}") from exc


def backup_file(name: str, base: Path = BACKUP_DIR) -> Path:
    if "/" in name or not name.endswith(".dump") or name.startswith("."):
        raise FileNotFoundError(name)
    for kind in ("daily", "monthly", "yearly"):
        p = base / kind / name
        if p.is_file():
            return p
    raise FileNotFoundError(name)


def info() -> dict[str, Any]:
    from app.core.config import get_settings

    s = get_settings()
    return {"version": __version__, "env": s.app_env, "update_command": "make update", "restore_command": "scripts/restore.sh <datei.dump>"}
