#!/bin/sh
# Wiederherstellung einer Sicherung (zuerst in eine TEST-Datenbank, erst nach Prüfung produktiv!)
#   scripts/restore.sh backups/daily/openemployed_2026-11-14_0230.dump openemployed_restore_test
# Danach: Ledger-Prüfung (Hash-Kette) ausführen – nur bei „intakt“ produktiv übernehmen.
set -eu
FILE="${1:?Sicherungsdatei angeben}"
TARGET="${2:?Ziel-Datenbank angeben (z. B. openemployed_restore_test)}"
case "$TARGET" in
  *[!A-Za-z0-9_]*|"")
    echo "Ungültiger Datenbankname: $TARGET (nur Buchstaben, Ziffern, Unterstrich)" >&2
    exit 1
    ;;
esac
(cd "$(dirname "$FILE")" && sha256sum -c "$(basename "$FILE").sha256")
docker compose exec -T postgres sh -c 'createdb -U "$POSTGRES_USER" -O openemployed_migrator -- "$1"' _ "$TARGET"
docker compose exec -T postgres sh -c 'pg_restore -U "$POSTGRES_USER" -d "$1" --role=openemployed_migrator --no-owner --exit-on-error' _ "$TARGET" < "$FILE"
echo "Wiederhergestellt in $TARGET. Bitte Inhalt prüfen; produktive Übernahme siehe docs/betrieb.md."
