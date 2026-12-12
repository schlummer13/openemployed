#!/bin/sh
# openemployed mit einem Befehl installieren (Ubuntu/Debian-Server mit Docker; lokal genauso):
#   ./scripts/install.sh            Produktion hinter eigenem Reverse-Proxy (nginx), Ports nur auf 127.0.0.1
#   ./scripts/install.sh --lokal    Ausprobieren auf dem eigenen Rechner (Caddy, Mailpit, Entwickler-Anmeldung)
# Danach im Browser öffnen und den Einrichtungsassistenten durchlaufen (Firma, Steuern, E-Mail, Benutzer).
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
MODE="${1:-}"

need() { command -v "$1" >/dev/null 2>&1 || { echo "Fehlt: $1 – bitte installieren ($2)"; exit 1; }; }
need docker "https://docs.docker.com/engine/install/"
docker compose version >/dev/null 2>&1 || { echo "Fehlt: docker compose (Plugin)"; exit 1; }
need openssl "apt install openssl"
need python3 "apt install python3"

if [ ! -f .env ]; then
  echo "→ Erzeuge .env mit zufälligen Geheimnissen"
  ./scripts/generate-env.sh
  if [ "$MODE" = "--lokal" ]; then
    sed -i.bak -e 's/^APP_ENV=.*/APP_ENV=development/' -e 's/^DEV_LOGIN_ENABLED=.*/DEV_LOGIN_ENABLED=true/' \
      -e 's/^MAIL_AUTH_MODE=.*/MAIL_AUTH_MODE=local/' -e 's/^MAIL_MAILBOX=.*/MAIL_MAILBOX=buchhaltung@openemployed.test/' \
      -e 's/^SMTP_HOST=.*/SMTP_HOST=mailpit/' -e 's/^SMTP_PORT=.*/SMTP_PORT=1025/' \
      -e 's/^DOCUMENSO_SMTP_HOST=.*/DOCUMENSO_SMTP_HOST=mailpit/' -e 's/^DOCUMENSO_SMTP_PORT=.*/DOCUMENSO_SMTP_PORT=1025/' \
      .env && rm -f .env.bak
  else
    printf "Adresse der App (z. B. https://app.firma.de): "; read -r ORIGIN
    BASE_HOST=$(printf '%s' "$ORIGIN" | sed -e 's|^https\?://||' -e 's|^app\.||' -e 's|/$||')
    PORTAL_DEF="https://portal.${BASE_HOST}"
    SIGN_DEF="https://sign.${BASE_HOST}"
    printf "Adresse Kundenportal [%s]: " "$PORTAL_DEF"; read -r PORTAL_IN
    printf "Adresse Documenso [%s]: " "$SIGN_DEF"; read -r SIGN_IN
    PORTAL_URL="${PORTAL_IN:-$PORTAL_DEF}"
    SIGN_URL="${SIGN_IN:-$SIGN_DEF}"
    sed -i.bak \
      -e "s|^APP_ORIGIN=.*|APP_ORIGIN=${ORIGIN}|" \
      -e "s|^PORTAL_ORIGIN=.*|PORTAL_ORIGIN=${PORTAL_URL}|" \
      -e "s|^DOCUMENSO_PUBLIC_URL=.*|DOCUMENSO_PUBLIC_URL=${SIGN_URL}|" \
      -e "s|^APP_ENV=.*|APP_ENV=production|" .env && rm -f .env.bak
  fi
fi
mkdir -p secrets backups exports
set -a; . ./.env; set +a
[ -f infra/documenso/cert.p12 ] || ./infra/documenso/generate-cert.sh

echo "→ Baue und starte die Dienste (beim ersten Mal einige Minuten)"
if [ "$MODE" = "--lokal" ]; then docker compose --profile lokal up -d --build --remove-orphans
else docker compose up -d --build --remove-orphans; fi
echo "→ Datenbank-Migrationen"
docker compose exec -T backend alembic upgrade head

if [ "$MODE" = "--lokal" ]; then
  echo "Fertig: http://localhost  (Testpostfach: http://localhost:8025, Demodaten: make demo)"
else
  echo "Fertig. nginx-Vorlage: infra/nginx/openemployed.conf – danach ${APP_ORIGIN:-https://…}/einrichtung öffnen."
fi
