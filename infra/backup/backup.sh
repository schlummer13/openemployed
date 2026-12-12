#!/bin/sh
# Tägliche Datensicherung (GoBD: Aufbewahrung 8/10 Jahre; Datensicherung ist Teil der Verfahrensdokumentation).
# - pg_dump im Custom-Format für openemployed (inkl. Ledger-Schema) und Documenso
# - Prüfung jeder Sicherung mit pg_restore --list, SHA-256-Prüfsumme
# - Aufbewahrung: 30 tägliche, 12 monatliche (1. des Monats), 10 jährliche (1. Januar)
# - Eine Kopie außer Haus (z. B. externer SFTP-/RSync-Speicher) richtet ihr zusätzlich ein (docs/betrieb.md).
set -eu
BACKUP_DIR=/backups
TRIGGER_DIR="${BACKUP_TRIGGER_DIR:-/backup-trigger}"
HOUR="${BACKUP_HOUR:-2}"
export PGPASSWORD="$POSTGRES_PASSWORD"

# Trigger-Verzeichnis für das Backend (non-root UID 10001) schreibbar machen
mkdir -p "$TRIGGER_DIR" || true
chmod 1777 "$TRIGGER_DIR" 2>/dev/null || true

touch_heartbeat() {
  date -u +%Y-%m-%dT%H:%M:%SZ > "$TRIGGER_DIR/heartbeat.tmp" 2>/dev/null \
    && chmod 644 "$TRIGGER_DIR/heartbeat.tmp" 2>/dev/null \
    && mv "$TRIGGER_DIR/heartbeat.tmp" "$TRIGGER_DIR/heartbeat" 2>/dev/null || true
}

db_exists() {
  [ "$(psql -h postgres -U "$POSTGRES_USER" -d postgres -Atqc "SELECT 1 FROM pg_database WHERE datname = '$1'" 2>/dev/null || echo "")" = "1" ]
}

run_backup() {
  ts=$(date +%Y-%m-%d_%H%M)
  day=$(date +%d); month=$(date +%m)
  mkdir -p "$BACKUP_DIR/daily" "$BACKUP_DIR/monthly" "$BACKUP_DIR/yearly" || return 1
  dbs="openemployed"
  if db_exists documenso; then
    dbs="$dbs documenso"
  else
    echo "HINWEIS: Datenbank documenso existiert nicht – übersprungen" >&2
  fi
  for db in $dbs; do
    file="$BACKUP_DIR/daily/${db}_${ts}.dump"
    rm -f "$file.part"
    if ! pg_dump -h postgres -U "$POSTGRES_USER" -d "$db" -Fc -Z 6 -f "$file.part"; then
      rm -f "$file.part"
      echo "FEHLER: pg_dump für $db fehlgeschlagen" >&2
      return 1
    fi
    if ! pg_restore --list "$file.part" > /dev/null; then
      rm -f "$file.part"
      echo "FEHLER: pg_restore-Prüfung für $db fehlgeschlagen" >&2
      return 1
    fi
    mv "$file.part" "$file" || return 1
    (cd "$(dirname "$file")" && sha256sum "$(basename "$file")" > "$(basename "$file").sha256") || return 1
    if [ "$day" = "01" ]; then cp "$file" "$file.sha256" "$BACKUP_DIR/monthly/" || return 1; fi
    if [ "$day" = "01" ] && [ "$month" = "01" ]; then cp "$file" "$file.sha256" "$BACKUP_DIR/yearly/" || return 1; fi
  done
  # Rotation (nur selbst erzeugte Dateien; 2 Dateien pro Sicherung: openemployed + documenso)
  ls -1t "$BACKUP_DIR"/daily/*.dump 2>/dev/null | awk 'NR>60' | while read -r f; do rm -f "$f" "$f.sha256"; done
  ls -1t "$BACKUP_DIR"/monthly/*.dump 2>/dev/null | awk 'NR>24' | while read -r f; do rm -f "$f" "$f.sha256"; done
  ls -1t "$BACKUP_DIR"/yearly/*.dump 2>/dev/null | awk 'NR>20' | while read -r f; do rm -f "$f" "$f.sha256"; done
  date -u +%Y-%m-%dT%H:%M:%SZ > "$BACKUP_DIR/last_success" || return 1
  echo "Sicherung $ts erfolgreich"
}

if [ "${1:-}" = "now" ]; then
  run_backup
  exit $?
fi

echo "Datensicherung aktiv – täglich um ${HOUR}:30 Uhr"
last=""
failed_day=""
while true; do
  touch_heartbeat
  today=$(date +%Y-%m-%d)
  if [ "$(date +%H)" -ge "$HOUR" ] && [ "$(date +%M)" -ge 30 ] && [ "$last" != "$today" ] && [ "$failed_day" != "$today" ]; then
    if run_backup; then
      last="$today"
    else
      failed_day="$today"
      echo "FEHLER: geplante Sicherung fehlgeschlagen" >&2
      date -u +%Y-%m-%dT%H:%M:%SZ > "$BACKUP_DIR/last_failure" || true
    fi
  fi
  # Sicherung auf Anforderung aus der App (Einstellungen → System → „Jetzt sichern“)
  req=""
  if [ -f "$TRIGGER_DIR/.request" ]; then
    req="$TRIGGER_DIR/.request"
  elif [ -f "$BACKUP_DIR/.request" ]; then
    req="$BACKUP_DIR/.request"
  fi
  if [ -n "$req" ]; then
    rm -f "$req"
    if ! run_backup; then
      echo "FEHLER: angeforderte Sicherung fehlgeschlagen" >&2
      date -u +%Y-%m-%dT%H:%M:%SZ > "$BACKUP_DIR/last_failure" || true
    fi
  fi
  sleep 10
done
