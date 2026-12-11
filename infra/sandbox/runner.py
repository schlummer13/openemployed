"""Führt einen Python-Schritt aus (eigener Prozess mit Ressourcen- und Audit-Schutz). Eingabe/Ausgabe als JSON über stdin/stdout."""

import builtins
import contextlib
import io
import ipaddress
import json
import os
import resource
import socket
import sys

ALLOWED = {"requests", "urllib", "json", "math", "re", "datetime", "decimal", "statistics", "collections", "itertools", "functools", "string", "textwrap",
           "calendar", "random", "uuid", "hashlib", "base64", "zoneinfo", "unicodedata", "operator", "fractions"}
_real_import = builtins.__import__
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
_FORBIDDEN_PREFIXES = ("/proc", "/sys", "/run", "/dev", "/app")
MAX_RESULT_JSON = 200_000


def _apply_limits() -> None:
    """Ressourcenlimits direkt im Kindprozess setzen (kein unsicheres preexec_fn im Multithreading-Server)."""
    resource.setrlimit(resource.RLIMIT_CPU, (5, 5))
    resource.setrlimit(resource.RLIMIT_AS, (256 * 1024 * 1024, 256 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
    resource.setrlimit(resource.RLIMIT_NPROC, (0, 0))


def _guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
    if name.split(".")[0] not in ALLOWED:
        raise ImportError(f"Modul {name} ist im Workflow nicht erlaubt (erlaubt: {', '.join(sorted(ALLOWED))})")
    return _real_import(name, globals, locals, fromlist, level)


def _is_non_global(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return not ip.is_global


def _blocked(host: str) -> bool:
    if not host:
        return True
    try:
        ips = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            ips = [ipaddress.ip_address(i[4][0]) for i in socket.getaddrinfo(host, None)]
        except OSError:
            return True
    return not ips or any(_is_non_global(ip) for ip in ips)


def _path_str(raw: object) -> str:
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    return os.path.normpath(str(raw))


def _audit(event: str, args: tuple) -> None:
    """Nicht abschaltbarer Schutz (PEP 578): kein Zugriff auf interne Netze, /proc, Prozesse oder Dateisystem-Änderungen."""
    if event in ("socket.connect", "socket.sendto", "socket.sendmsg"):
        sock = args[0]
        address = args[1] if len(args) > 1 else None
        if event == "socket.sendmsg":
            raise PermissionError("sendmsg ist im Workflow nicht erlaubt")
        if sock.family not in (socket.AF_INET, socket.AF_INET6) or not isinstance(address, tuple) or not address or _blocked(str(address[0])):
            raise PermissionError(f"Verbindung zu {address!r} ist im Workflow nicht erlaubt (internes/nicht-öffentliches Netz)")
    elif event == "socket.bind":
        raise PermissionError("Sockets öffnen (bind) ist im Workflow nicht erlaubt")
    elif event in ("subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.fork", "pty.spawn", "ctypes.dlopen",
                   "os.kill", "os.unlink", "os.remove", "os.rmdir", "os.rename", "os.chmod", "os.chown", "os.symlink", "os.link"):
        raise PermissionError(f"{event} ist im Workflow nicht erlaubt")
    elif event == "open":
        path = _path_str(args[0]) if args else ""
        if any(path == p or path.startswith(p + "/") for p in _FORBIDDEN_PREFIXES):
            raise PermissionError("Zugriff auf Systempfade ist im Workflow nicht erlaubt")
        mode = args[1] if len(args) > 1 else None
        flags = args[2] if len(args) > 2 else 0
        if isinstance(mode, str) and any(m in mode for m in "wax+"):
            raise PermissionError("Dateien schreiben ist im Workflow nicht erlaubt")
        if isinstance(flags, int) and (flags & _WRITE_FLAGS):
            raise PermissionError("Dateien schreiben ist im Workflow nicht erlaubt")
    elif event in ("os.listdir", "os.scandir"):
        path = _path_str(args[0]) if args and args[0] is not None else ""
        if any(path == p or path.startswith(p + "/") for p in _FORBIDDEN_PREFIXES):
            raise PermissionError("Verzeichniszugriff auf Systempfade ist im Workflow nicht erlaubt")


def main() -> None:
    req = json.loads(sys.stdin.read())
    import requests  # noqa: F401 – vorab laden (Zertifikate, Module), danach greift der Schutz

    _apply_limits()
    sys.addaudithook(_audit)
    safe_builtins = {k: getattr(builtins, k) for k in dir(builtins) if k not in ("open", "exec", "eval", "compile", "input", "breakpoint",
                                                                              "exit", "quit", "help", "__import__")}
    safe_builtins["__import__"] = _guarded_import
    env = {"__builtins__": safe_builtins, "data": req.get("input", {}), "result": None}
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            exec(compile(req["code"], "<workflow>", "exec"), env)  # noqa: S102 – isolierter Prozess im Sandbox-Container
        result = env.get("result")
        encoded = json.dumps(result, default=str)
        if len(encoded) > MAX_RESULT_JSON:
            raise ValueError(f"Ergebnis zu groß (max. {MAX_RESULT_JSON} Zeichen)")
        resp = {"ok": True, "result": json.loads(encoded), "stdout": out.getvalue()[-10000:]}
    except BaseException as exc:  # noqa: BLE001
        resp = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:2000], "stdout": out.getvalue()[-10000:]}
    sys.__stdout__.write(json.dumps(resp, default=str))


if __name__ == "__main__":
    main()
