#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_DIR="$ROOT_DIR/backend"
FRONTEND_DIR="$ROOT_DIR/frontend"
PYTHON_BIN="$BACKEND_DIR/.venv/bin/python"
UVICORN_BIN="$BACKEND_DIR/.venv/bin/uvicorn"
SMOKE_PORT="${SMOKE_PORT:-8000}"
BASE_URL="http://127.0.0.1:${SMOKE_PORT}"

if [[ ! -x "$PYTHON_BIN" || ! -x "$UVICORN_BIN" ]]; then
  echo "Backend venv fehlt. Bitte zuerst im backend ausfuehren:"
  echo "  python -m venv .venv && source .venv/bin/activate && pip install -e ."
  exit 1
fi

if ! command -v curl >/dev/null 2>&1; then
  echo "curl ist nicht installiert."
  exit 1
fi

if ! command -v npm >/dev/null 2>&1; then
  echo "npm ist nicht installiert."
  exit 1
fi

TMP_DIR="$(mktemp -d)"
SERVER_PID=""

cleanup() {
  if [[ -n "$SERVER_PID" ]] && kill -0 "$SERVER_PID" >/dev/null 2>&1; then
    kill "$SERVER_PID" >/dev/null 2>&1 || true
    wait "$SERVER_PID" 2>/dev/null || true
  fi
  rm -rf "$TMP_DIR"
}

trap cleanup EXIT

export AW_ANALYTICS_DB="$TMP_DIR/analytics.duckdb"
export AW_CLASSIFICATION_RULES="${AW_CLASSIFICATION_RULES:-$BACKEND_DIR/app/classification_rules.json}"
export AW_TIMEZONE="${AW_TIMEZONE:-Europe/Berlin}"
export AW_REFRESH_INTERVAL_SECONDS="1"
export AW_LLM_ENABLED="false"
export AW_API_KEY="${AW_API_KEY:-smoke-test-key}"

if [[ "${USE_REAL_DB:-0}" == "1" ]]; then
  if [[ -z "${AW_SOURCE_DB:-}" ]]; then
    echo "USE_REAL_DB=1 gesetzt, aber AW_SOURCE_DB fehlt."
    exit 1
  fi
else
  export AW_SOURCE_DB="$TMP_DIR/events.sqlite3"
  "$PYTHON_BIN" - "$AW_SOURCE_DB" <<'PY'
import sqlite3
import sys

path = sys.argv[1]
conn = sqlite3.connect(path)
conn.execute(
    """
    CREATE TABLE IF NOT EXISTS events (
      id INTEGER PRIMARY KEY,
      bucket TEXT NOT NULL,
      source TEXT,
      start_ts TEXT,
      end_ts TEXT,
      last_seen_ts TEXT,
      data_json TEXT
    )
    """
)
conn.commit()
conn.close()
PY
fi

echo "[1/4] Backend Syntax-Check"
(
  cd "$BACKEND_DIR"
  "$PYTHON_BIN" -m compileall app >/dev/null
)

echo "[2/4] Backend starten (${BASE_URL})"
(
  cd "$BACKEND_DIR"
  "$UVICORN_BIN" app.main:app --host 127.0.0.1 --port "$SMOKE_PORT" >"$TMP_DIR/backend.log" 2>&1 &
  SERVER_PID=$!
  echo "$SERVER_PID" >"$TMP_DIR/server.pid"
)
SERVER_PID="$(cat "$TMP_DIR/server.pid")"

echo "[3/4] API Smoke-Tests"
ready="0"
for _ in $(seq 1 40); do
  if curl -fsS "$BASE_URL/api/health" >/dev/null 2>&1; then
    ready="1"
    break
  fi
  sleep 0.25
done

if [[ "$ready" != "1" ]]; then
  echo "Backend wurde nicht rechtzeitig bereit. Log: $TMP_DIR/backend.log"
  tail -n 80 "$TMP_DIR/backend.log" || true
  exit 1
fi

curl -fsS "$BASE_URL/api/meta" >/dev/null

read -r FROM_ISO TO_ISO < <(
  "$PYTHON_BIN" - <<'PY'
from datetime import datetime, timedelta, timezone

to_ts = datetime.now(timezone.utc)
from_ts = to_ts - timedelta(hours=24)
print(from_ts.strftime("%Y-%m-%dT%H:%M:%SZ"), to_ts.strftime("%Y-%m-%dT%H:%M:%SZ"))
PY
)

curl -fsS "$BASE_URL/api/summary?from=${FROM_ISO}&to=${TO_ISO}&step_seconds=60" >/dev/null
curl -fsS "$BASE_URL/api/timeline?from=${FROM_ISO}&to=${TO_ISO}&step_seconds=60" >/dev/null

status_no_key="$(curl -s -o /dev/null -w "%{http_code}" -X POST "$BASE_URL/api/admin/refresh")"
if [[ "$status_no_key" != "401" ]]; then
  echo "Erwartet 401 ohne API-Key auf /api/admin/refresh, erhalten: $status_no_key"
  exit 1
fi

status_with_key="$(curl -s -o /dev/null -w "%{http_code}" -X POST "$BASE_URL/api/admin/refresh" -H "X-API-Key: $AW_API_KEY")"
if [[ "$status_with_key" != "200" ]]; then
  echo "Erwartet 200 mit API-Key auf /api/admin/refresh, erhalten: $status_with_key"
  exit 1
fi

status_llm="$(curl -s -o /dev/null -w "%{http_code}" -X POST "$BASE_URL/api/llm/classify-pending" -H "X-API-Key: $AW_API_KEY" -H "Content-Type: application/json" -d '{"limit":5}')"
if [[ "$status_llm" != "200" ]]; then
  echo "Erwartet 200 auf /api/llm/classify-pending, erhalten: $status_llm"
  exit 1
fi

echo "[4/4] Frontend Build-Test"
(
  cd "$FRONTEND_DIR"
  npm run build >/dev/null
)

echo ""
echo "OK: Smoke-Test erfolgreich"
echo "- Backend erreichbar"
echo "- Kernendpunkte antworten"
echo "- API-Key Schutz fuer Schreibendpunkte funktioniert"
echo "- Frontend Build erfolgreich"
