#!/usr/bin/env bash
# Starts an isolated MERIDIAN backend on a free local port, runs tests/ui_smoke.cjs, then stops it.
set -euo pipefail
cd "$(dirname "$0")/.."

VENV=".venv"
PORT="${UI_TEST_PORT:-}"
if [ -z "$PORT" ]; then
  PORT=$("$VENV/bin/python" - <<'PY'
import socket
s = socket.socket()
s.bind(("127.0.0.1", 0))
print(s.getsockname()[1])
s.close()
PY
)
fi

if [ ! -d "$VENV" ]; then
  echo "Нет виртуального окружения .venv — запустите ./start.sh или создайте его." >&2
  exit 1
fi
if ! command -v node >/dev/null 2>&1; then
  echo "Не найден node (нужен для Playwright UI-теста)." >&2
  exit 1
fi
if [ ! -d node_modules/playwright-core ]; then
  echo "Не найден playwright-core в node_modules (npm install)." >&2
  exit 1
fi

TMP_DIR=$(mktemp -d "${TMPDIR:-/tmp}/meridian_ui_test.XXXXXX")
export MERIDIAN_DB="$TMP_DIR/ui-test.db"
export MERIDIAN_DATA_DIR="$TMP_DIR/data"
export MERIDIAN_OLLAMA_URL="http://127.0.0.1:9"
export MERIDIAN_URL="http://127.0.0.1:$PORT"

"$VENV/bin/python" -m uvicorn server.main:app --host 127.0.0.1 --port "$PORT" >"$TMP_DIR/server.log" 2>&1 &
SRV_PID=$!
cleanup() {
  kill "$SRV_PID" >/dev/null 2>&1 || true
  wait "$SRV_PID" >/dev/null 2>&1 || true
  rm -rf "$TMP_DIR"
}
trap cleanup EXIT

for _ in $(seq 1 50); do
  if curl -fsS --noproxy '*' "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1; then
    break
  fi
  sleep 0.2
done
if ! curl -fsS --noproxy '*' "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1; then
  echo "Сервер не поднялся:" >&2
  cat "$TMP_DIR/server.log" >&2
  exit 1
fi

node tests/ui_smoke.cjs "$MERIDIAN_URL"
