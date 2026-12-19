#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

HOST="${HOST:-127.0.0.1}"
BASE_PORT="${PORT:-3000}"
VENV=".venv"

echo "== MERIDIAN 1.0 =="
echo "Проверка Python..."
if ! command -v python3 >/dev/null 2>&1; then
  echo "Ошибка: нужен python3 (рекомендуется 3.10+)." >&2
  exit 1
fi

if [ ! -d "$VENV" ]; then
  echo "Создаю виртуальное окружение..."
  python3 -m venv "$VENV"
fi

# Установка зависимостей при первом запуске (без автоскачивания моделей Ollama).
if ! "$VENV/bin/python" -c "import fastapi,uvicorn,httpx" >/dev/null 2>&1; then
  echo "Устанавливаю зависимости (fastapi, uvicorn, httpx, python-multipart)..."
  "$VENV/bin/pip" install -r requirements.txt
fi

# Свободный порт: если базовый занят, берём следующий.
PORT=""
for offset in $(seq 0 20); do
  p=$((BASE_PORT + offset))
  if "$VENV/bin/python" - "$HOST" "$p" <<'PY'
import socket, sys
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
try:
    s.bind((sys.argv[1], int(sys.argv[2])))
except OSError:
    sys.exit(1)
finally:
    s.close()
PY
  then
    PORT="$p"
    break
  fi
done
if [ -z "$PORT" ]; then
  echo "Ошибка: не найден свободный порт рядом с ${BASE_PORT}." >&2
  exit 1
fi
if [ "$PORT" != "$BASE_PORT" ]; then
  echo "Порт ${BASE_PORT} занят — используется ${PORT}."
fi

# Локальная Ollama (необязательна; без неё работает fallback-режим).
OLLAMA_URL="${MERIDIAN_OLLAMA_URL:-${OLLAMA_URL:-}}"
if [ -z "$OLLAMA_URL" ]; then
  for u in "http://127.0.0.1:11435" "http://127.0.0.1:11434"; do
    if curl -fsS --max-time 1 "$u/api/tags" >/dev/null 2>&1; then
      OLLAMA_URL="$u"
      break
    fi
  done
fi
if [ -n "$OLLAMA_URL" ] && curl -fsS --max-time 2 "$OLLAMA_URL/api/tags" >/dev/null 2>&1; then
  export MERIDIAN_OLLAMA_URL="$OLLAMA_URL"
  MODELS=$(curl -fsS --max-time 2 "$OLLAMA_URL/api/tags" | "$VENV/bin/python" -c "import sys,json; d=json.load(sys.stdin); print(', '.join(m.get('name','') for m in d.get('models',[])[:6]))" 2>/dev/null || true)
  echo "Ollama: доступна ($OLLAMA_URL)"
  [ -n "$MODELS" ] && echo "  Модели: $MODELS"
else
  echo "Ollama: не отвечает — игра запустится в fallback-режиме (правила вместо ИИ-генерации)."
  echo "  Модели не скачиваются автоматически; при необходимости запустите Ollama и проверьте URL в меню «ИИ»."
fi

echo ""
echo "Запуск сервера MERIDIAN: http://${HOST}:${PORT}"
echo "База данных: ${MERIDIAN_DB:-data/meridian.db}"
echo "Откройте в браузере: http://${HOST}:${PORT}"
echo "(Остановка: Ctrl+C)"
echo ""

if [ "${OPEN_BROWSER:-0}" = "1" ]; then
  (sleep 1; xdg-open "http://${HOST}:${PORT}" >/dev/null 2>&1 || true) &
fi

exec "$VENV/bin/python" -m uvicorn server.main:app --host "$HOST" --port "$PORT"
