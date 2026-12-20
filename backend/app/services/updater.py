"""Automatische & 1-Klick-Updates direkt über GitHub – ohne Docker-Socket im Backend.

Das Backend prüft GitHub (neuestes Release + Branch-Stand / VERSION-Datei) und schreibt bei einer
Update-Anforderung eine Trigger-Datei in das gemeinsame Volume ``/update-trigger``. Der separate
``updater``-Dienst führt dann sicher Backup → ``git pull --ff-only`` → Docker-Neubau → Alembic-Migrationen
aus und meldet Fortschritt sowie Ergebnis über ``/update-trigger/status.json`` zurück.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import re
from pathlib import Path
from typing import Any

import httpx

from app import __version__
from app.core.config import get_settings

log = logging.getLogger("openemployed.updater")

UPDATE_DIR = Path("/update-trigger")
REQUEST_FILE = "update.request"
STATUS_FILE = "status.json"
CHECK_FILE = "check_status.json"
HEARTBEAT_FILE = "heartbeat"
SHA_FILE = "current_sha"

REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
BRANCH_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]{0,79}$")  # kein führendes "-" (Git-Option)

_LAST_CHECK_MEM: dict[str, Any] | None = None


class UpdateError(ValueError):
    pass


def _parse_semver(v: str) -> tuple[int, ...]:
    nums = [int(x) for x in re.findall(r"\d+", v.lstrip("vV"))]
    return tuple(nums) if nums else (0,)


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        log.debug("Konnte %s nicht lesen", path, exc_info=True)
    return None


def _write_json(path: Path, data: dict[str, Any], *, strict: bool = False) -> None:
    try:
        if path.parent.exists():
            tmp = path.with_suffix(path.suffix + ".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(path)
    except PermissionError as exc:
        if strict:
            raise UpdateError(
                "Keine Schreibrechte im Update-Trigger (/update-trigger) – bitte den Container „updater“ neu starten"
            ) from exc
        log.debug("Konnte %s nicht schreiben (Rechte)", path, exc_info=True)
    except Exception as exc:
        if strict:
            raise UpdateError(f"Update konnte nicht angefordert werden: {exc}") from exc
        log.debug("Konnte %s nicht schreiben", path, exc_info=True)


def _current_sha(base: Path = UPDATE_DIR) -> str | None:
    p = base / SHA_FILE
    if p.is_file():
        val = p.read_text(encoding="utf-8").strip()
        if val:
            return val
    return None


def _updater_ready(base: Path = UPDATE_DIR) -> bool:
    hb = base / HEARTBEAT_FILE
    if not hb.is_file():
        return False
    try:
        age = dt.datetime.now(dt.UTC).timestamp() - hb.stat().st_mtime
        return age < 180
    except OSError:
        return False


def _validate_repo(repo: str, branch: str) -> tuple[str, str]:
    r = (repo or "schlummer13/openemployed").strip()
    b = (branch or "main").strip()
    if not REPO_RE.match(r):
        raise UpdateError("Ungültiges GitHub-Repository (Format: owner/repo)")
    if not BRANCH_RE.match(b) or ".." in b:
        raise UpdateError("Ungültiger GitHub-Branch")
    return r, b


def status(base: Path = UPDATE_DIR) -> dict[str, Any]:
    s = get_settings()
    last_check = _read_json(base / CHECK_FILE) or _LAST_CHECK_MEM
    last_run = _read_json(base / STATUS_FILE)
    cur_sha = _current_sha(base)
    requested = (base / REQUEST_FILE).is_file()
    running = bool(last_run and last_run.get("state") == "running")
    update_available = False
    if last_check:
        remote_ver = str(last_check.get("remote_version") or "")
        remote_sha = str(last_check.get("remote_sha") or "")
        ver_newer = bool(remote_ver) and _parse_semver(remote_ver) > _parse_semver(__version__)
        sha_diff = bool(cur_sha and remote_sha and not remote_sha.startswith(cur_sha) and not cur_sha.startswith(remote_sha))
        update_available = ver_newer or sha_diff
    return {
        "current_version": __version__,
        "current_sha": cur_sha,
        "repo": s.update_repo,
        "branch": s.update_branch,
        "auto_update_enabled": bool(s.auto_update_enabled),
        "updater_ready": _updater_ready(base),
        "requested": requested,
        "running": running,
        "update_available": update_available,
        "last_check": last_check,
        "last_run": last_run,
    }


async def check_github(*, repo: str | None = None, branch: str | None = None, base: Path = UPDATE_DIR) -> dict[str, Any]:
    """Prüft GitHub (neuestes Release + aktueller Branch-Commit & VERSION) außerhalb jeder DB-Transaktion."""
    global _LAST_CHECK_MEM

    s = get_settings()
    r, b = _validate_repo(repo or s.update_repo, branch or s.update_branch)
    headers = {"User-Agent": f"OpenEmployed/{__version__}", "Accept": "application/vnd.github+json"}
    release_tag: str | None = None
    release_name: str | None = None
    release_url: str | None = None
    release_notes: str | None = None
    remote_version: str | None = None
    remote_sha: str | None = None
    commit_message: str | None = None
    commit_date: str | None = None
    commit_url: str | None = None

    async with httpx.AsyncClient(timeout=12.0, follow_redirects=True, headers=headers) as client:
        # 1) Neuestes GitHub-Release (optional – existiert evtl. noch nicht)
        try:
            rel = await client.get(f"https://api.github.com/repos/{r}/releases/latest")
            if rel.status_code == 200:
                rd = rel.json()
                release_tag = str(rd.get("tag_name") or "").strip() or None
                release_name = str(rd.get("name") or release_tag or "").strip() or None
                release_url = str(rd.get("html_url") or "") or None
                release_notes = str(rd.get("body") or "")[:1500] or None
                if release_tag:
                    remote_version = release_tag.lstrip("vV")
        except httpx.HTTPError:
            log.debug("GitHub Releases-Abruf übersprungen", exc_info=True)

        # 2) Aktueller Branch-Commit auf GitHub
        try:
            cm = await client.get(f"https://api.github.com/repos/{r}/commits/{b}")
            if cm.status_code == 200:
                cd = cm.json()
                remote_sha = str(cd.get("sha") or "")[:12] or None
                cinfo = cd.get("commit") or {}
                commit_message = str(cinfo.get("message") or "").splitlines()[0][:200] or None
                commit_date = str((cinfo.get("committer") or {}).get("date") or "") or None
                commit_url = str(cd.get("html_url") or "") or None
            elif cm.status_code >= 400:
                raise UpdateError(f"GitHub-Abruf fehlgeschlagen ({cm.status_code})")
        except httpx.HTTPError as exc:
            raise UpdateError(f"GitHub nicht erreichbar: {exc}") from exc

        # 3) VERSION-Datei direkt vom Branch
        try:
            vf = await client.get(f"https://raw.githubusercontent.com/{r}/{b}/VERSION")
            if vf.status_code == 200:
                ver_txt = vf.text.strip().splitlines()[0].strip()
                if ver_txt and (remote_version is None or _parse_semver(ver_txt) >= _parse_semver(remote_version)):
                    remote_version = ver_txt
        except httpx.HTTPError:
            log.debug("VERSION-Abruf übersprungen", exc_info=True)

    cur_sha = _current_sha(base)
    ver_newer = remote_version is not None and _parse_semver(remote_version) > _parse_semver(__version__)
    sha_diff = bool(cur_sha and remote_sha and not remote_sha.startswith(cur_sha) and not cur_sha.startswith(remote_sha))
    checked: dict[str, Any] = {
        "checked_at": dt.datetime.now(dt.UTC).isoformat(),
        "repo": r,
        "branch": b,
        "remote_version": remote_version or __version__,
        "remote_sha": remote_sha,
        "commit_message": commit_message,
        "commit_date": commit_date,
        "commit_url": commit_url or f"https://github.com/{r}/commits/{b}",
        "release_tag": release_tag,
        "release_name": release_name,
        "release_url": release_url or f"https://github.com/{r}/releases",
        "release_notes": release_notes,
        "update_available": ver_newer or sha_diff,
    }
    _LAST_CHECK_MEM = checked
    _write_json(base / CHECK_FILE, checked)
    return status(base)


def request_update(
    actor: str, *, reason: str = "manual", target_sha: str | None = None, base: Path = UPDATE_DIR
) -> dict[str, Any]:
    """Löst das Update über das Trigger-Volume für den separaten Updater-Dienst aus."""
    s = get_settings()
    r, b = _validate_repo(s.update_repo, s.update_branch)
    if not base.exists():
        raise UpdateError(
            "Update-Trigger-Verzeichnis (/update-trigger) ist nicht eingebunden – bitte per Konsole „make update“ ausführen"
        )
    if not _updater_ready(base):
        raise UpdateError(
            "Der Updater-Dienst (Container „updater“) läuft aktuell nicht – bitte „docker compose up -d updater“ starten "
            "oder „make update“ auf dem Server ausführen"
        )
    last_run = _read_json(base / STATUS_FILE)
    if last_run and last_run.get("state") == "running":
        raise UpdateError("Ein Update läuft bereits – bitte kurz warten")

    req = {
        "requested_at": dt.datetime.now(dt.UTC).isoformat(),
        "requested_by": actor,
        "reason": reason,
        "repo": r,
        "branch": b,
        "target_sha": target_sha,
    }
    _write_json(base / REQUEST_FILE, req, strict=True)
    return status(base)
