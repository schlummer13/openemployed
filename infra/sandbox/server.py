"""Sandbox für Python-Schritte der Workflows.

Isolation: eigener Container mit schreibgeschütztem Dateisystem, unprivilegiertem Benutzer und dediziertem Egress-Netz
(interne/nicht-öffentliche Netze blockt runner.py per PEP-578-Audit-Hook); jeder Schritt läuft in einem neuen Prozess
mit CPU-, Speicher-, Datei- und Zeitlimit. Zugriff nur mit eigenem SANDBOX_TOKEN aus dem Backend.
"""

import hmac
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN = os.environ.pop("SANDBOX_TOKEN", "")
MAX_BODY = 256 * 1024
WALL_SECONDS = 20
MAX_CONCURRENT = 2
_SEM = threading.BoundedSemaphore(MAX_CONCURRENT)


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        self._send(200, {"ok": True}) if self.path == "/health" else self._send(404, {})

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/run" or not TOKEN or not hmac.compare_digest(self.headers.get("X-Sandbox-Token", ""), TOKEN):
            return self._send(403, {"ok": False, "error": "verboten"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return self._send(400, {"ok": False, "error": "Ungültiges Content-Length"})
        if length < 0 or length > MAX_BODY:
            return self._send(413, {"ok": False, "error": "Eingabe zu groß oder ungültig"})
        body = self.rfile.read(length)
        if not _SEM.acquire(timeout=10):
            return self._send(503, {"ok": False, "error": "Sandbox ausgelastet – bitte kurz warten"})
        try:
            proc = subprocess.run([sys.executable, "-I", "/app/runner.py"], input=body, capture_output=True, timeout=WALL_SECONDS,
                                  env={}, cwd="/tmp", check=False)  # noqa: S603 – isolierter Runner setzt rlimits selbst
        except subprocess.TimeoutExpired:
            return self._send(200, {"ok": False, "error": f"Zeitlimit von {WALL_SECONDS} Sekunden überschritten"})
        finally:
            _SEM.release()
        try:
            if not proc.stdout.strip():
                raise json.JSONDecodeError("leer", "", 0)
            self._send(200, json.loads(proc.stdout.decode("utf-8", errors="replace")))
        except json.JSONDecodeError:
            msg = "CPU-Limit (5 s) oder Speicherlimit überschritten" if proc.returncode < 0 else (proc.stderr.decode(errors="replace")[-1000:] or "Fehler")
            self._send(200, {"ok": False, "error": msg})

    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write("sandbox: " + fmt % args + "\n")


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()  # noqa: S104 – nur im internen Docker-Netz
