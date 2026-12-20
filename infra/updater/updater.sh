#!/bin/sh
# Separater Self-Updater-Dienst für OpenEmployed.
# Trennt Docker-Socket-Rechte strikt vom Backend: das Backend schreibt lediglich eine Trigger-Datei in
# /update-trigger/update.request; dieser Dienst führt Backup → git pull --ff-only → Neubau → Migrationen aus.
set -eu

WORKSPACE="${UPDATER_WORKSPACE:-/workspace}"
TRIGGER_DIR="${UPDATE_TRIGGER_DIR:-/update-trigger}"
REQUEST_FILE="$TRIGGER_DIR/update.request"
STATUS_FILE="$TRIGGER_DIR/status.json"
HEARTBEAT_FILE="$TRIGGER_DIR/heartbeat"
SHA_FILE="$TRIGGER_DIR/current_sha"

git config --global --add safe.directory "$WORKSPACE" || true

# Trigger-Verzeichnis für das Backend (non-root UID 10001) schreibbar machen
mkdir -p "$TRIGGER_DIR" || true
chmod 1777 "$TRIGGER_DIR" 2>/dev/null || true

write_status() {
  state="$1"
  step="$2"
  started="$3"
  finished="$4"
  err="$5"
  log_text="$6"
  jq -n \
    --arg state "$state" \
    --arg step "$step" \
    --arg started_at "$started" \
    --arg finished_at "$finished" \
    --arg error "$err" \
    --arg log "$log_text" \
    --arg version "$(cat "$WORKSPACE/VERSION" 2>/dev/null || echo '')" \
    --arg sha "$(git -C "$WORKSPACE" rev-parse --short=12 HEAD 2>/dev/null || echo '')" \
    '{state:$state, step:$step, started_at:$started_at, finished_at:(if $finished_at=="" then null else $finished_at end), error:(if $error=="" then null else $error end), log:$log, version:$version, sha:$sha}' \
    > "$STATUS_FILE.tmp" && mv "$STATUS_FILE.tmp" "$STATUS_FILE"
}

refresh_meta() {
  date -u +%Y-%m-%dT%H:%M:%SZ > "$HEARTBEAT_FILE"
  if [ -d "$WORKSPACE/.git" ]; then
    git -C "$WORKSPACE" rev-parse --short=12 HEAD > "$SHA_FILE.tmp" 2>/dev/null && mv "$SHA_FILE.tmp" "$SHA_FILE" || true
  fi
}

run_update() {
  branch="$1"
  started="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  logf="/tmp/openemployed-update.log"
  : > "$logf"

  cd "$WORKSPACE"
  profile_args=""
  if docker compose ps --services --filter status=running 2>/dev/null | grep -Eq '^(caddy|mailpit)$'; then
    profile_args="--profile lokal"
  fi

  write_status "running" "1/4 Datensicherung vor dem Update …" "$started" "" "" ""
  if ! docker compose exec -T backup /bin/sh /backup.sh now >>"$logf" 2>&1; then
    write_status "error" "Datensicherung fehlgeschlagen – Update abgebrochen" "$started" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "Backup vor dem Update fehlgeschlagen" "$(tail -c 4000 "$logf")"
    return 1
  fi

  write_status "running" "2/4 Neue Version von GitHub ziehen (Branch $branch) …" "$started" "" "" "$(tail -c 2000 "$logf")"
  if [ ! -d "$WORKSPACE/.git" ]; then
    write_status "error" "Kein Git-Repository im Arbeitsverzeichnis gefunden" "$started" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" ".git fehlt" "$(tail -c 4000 "$logf")"
    return 1
  fi
  if ! (git fetch origin "$branch" && git pull --ff-only origin "$branch") >>"$logf" 2>&1; then
    write_status "error" "Git-Pull fehlgeschlagen (lokale Änderungen?)" "$started" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "git pull --ff-only fehlgeschlagen" "$(tail -c 4000 "$logf")"
    return 1
  fi

  write_status "running" "3/4 Container neu bauen und starten …" "$started" "" "" "$(tail -c 2000 "$logf")"
  # Updater selbst nicht mitten im eigenen Skript neu starten – alle Produktivdienste aktualisieren
  services="$(docker compose $profile_args config --services | grep -v '^updater$' | tr '\n' ' ')"
  # shellcheck disable=SC2086
  if ! docker compose $profile_args up -d --build --remove-orphans $services >>"$logf" 2>&1; then
    write_status "error" "Container-Neubau fehlgeschlagen" "$started" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "docker compose up --build fehlgeschlagen" "$(tail -c 4000 "$logf")"
    return 1
  fi

  write_status "running" "4/4 Datenbank-Migrationen ausführen …" "$started" "" "" "$(tail -c 2000 "$logf")"
  if ! docker compose exec -T backend alembic upgrade head >>"$logf" 2>&1; then
    write_status "error" "Datenbank-Migration fehlgeschlagen" "$started" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "alembic upgrade head fehlgeschlagen" "$(tail -c 4000 "$logf")"
    return 1
  fi

  refresh_meta
  write_status "ok" "Update erfolgreich abgeschlossen" "$started" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "" "$(tail -c 4000 "$logf")"
  echo "Update erfolgreich abgeschlossen: $(cat "$WORKSPACE/VERSION" 2>/dev/null || echo unbekannt)"
}

echo "OpenEmployed Updater aktiv – überwacht $TRIGGER_DIR"
while true; do
  refresh_meta
  if [ -f "$REQUEST_FILE" ]; then
    branch="$(jq -r '.branch // "main"' "$REQUEST_FILE" 2>/dev/null || echo main)"
    # Nur sichere Branch-Namen (kein führendes "-", keine Sonderzeichen) – sonst Standard-Branch
    case "$branch" in
      -*|*..*|*[!A-Za-z0-9_./-]*|"") echo "Ungültiger Branch '$branch' – verwende main"; branch=main ;;
    esac
    rm -f "$REQUEST_FILE"
    run_update "$branch" || true
  fi
  sleep 15
done
