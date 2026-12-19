# MERIDIAN 1.0.0-alpha

Глобальная геополитическая стратегия-песочница (ПК, браузер + локальный Python backend).
База: v0.11 (single-file `index.html` + `city6.js` worker + геоданные). Цель: играбельная v1.0 по MASTER_PROMPT.

## Запуск
`./start.sh` → http://127.0.0.1:3000 (при занятости порта — следующий свободный; `OPEN_BROWSER=1` — открыть браузер).

## Стек
- Frontend: vanilla JS (ES modules, `src/engine.js` + `src/engine/`), Canvas 2D карта (существующий рендер v0.11 сохранён).
- Backend: Python FastAPI + uvicorn (только `127.0.0.1`), пакет `server/`, SQLite `data/meridian.db` (сохранения, снимки, память, настройки).
- AI: Ollama локально (по умолчанию `http://127.0.0.1:11434` с автоопределением `11435`), модель по умолчанию `qwen3.5:latest`; fallback без модели.
- Данные: Natural Earth, GeoNames, World Bank/Eurostat, Wikimedia Commons (фото), `server/data/*.json`, `src/data/countries.json`.

## Принципы
- Карта — главный элемент, существующий визуальный стиль сохранён.
- ИИ предлагает/интерпретирует, движок считает и валидирует; модель не меняет состояние напрямую.
- Без облачных API/ключей/автозагрузки моделей. Ollama опционален (fallback-режим).
- Один GameState на сервере, изменения только через системы/валидатор; автосохранение в SQLite.
- Старые сохранения v0.11 не удаляются; поддерживается импорт из localStorage и старых клиентских записей.
- Проект не публикуется на GitHub.

## Документация
`README.md` — руководство пользователя; `ARCHITECTURE.md` — устройство; `GAME_DESIGN.md` — механики (включая сценарии, 17 режимов карты, науку и технологии); `AI_SYSTEM.md` — ИИ; `DATA_SOURCES.md` — данные; `TASKS.md`/`PROGRESS.md`/`ROADMAP.md`/`TODO_52.md` — статус; `TEST_REPORT.md` — проверки; `CHANGELOG.md`, `KNOWN_ISSUES.md`.
