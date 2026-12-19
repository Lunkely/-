# ARCHITECTURE

## Общая схема

```
Браузер (index.html + src/engine/*)
        │  fetch /api/* (JSON, NDJSON-стримы)
        ▼
FastAPI server/main.py (localhost)
        │
        ├─ GameManager (server/game.py) ── Storage (SQLite data/meridian.db)
        │        │
        │        └─ Simulation (server/simulation.py)
        │              ├─ economy.py       экономика, бюджет, рынок, выборы
        │              ├─ construction.py  строительство и эффекты
        │              ├─ production.py    производство и раскладка
        │              ├─ units.py         движение подразделений
        │              ├─ diplomacy.py     чаты, соглашения, отношения
        │              ├─ events.py        события, кризисы, новости
        │              ├─ technology.py    наука, исследования, партнёры, лицензии
        │              ├─ scenarios.py     пользовательские сценарии и валидация
        │              ├─ mapdata.py       данные 17 слоёв карты
        │              └─ lifecycle.py     даты, id, новости, журнал
        │
        └─ AI (server/ai/)
                 ├─ ollama.py    клиент Ollama, AIQueue (приоритеты 1–6), стрим, отмена, повторы
                 ├─ batch.py     фоновая пакетная генерация сводок памяти стран (приоритет 6)
                 ├─ prompts.py   промпты ролей и строгий JSON-парсер
                 ├─ actions.py   приказы: allowlist/санитизация, preview/execute по приоритету, уточнения, идеи, улучшение, пояснение, разделение, черновики
                 └─ service.py   дипломаты, советник, события, оркестрация
```

Статический фронтенд раздаётся тем же FastAPI (`/`, `/src/*`, `/photos/*`, atlas/geo-файлы). Внешних CDN и платных API нет; сервер слушает только localhost.

## Backend-модули

- `config.py` — пути (`MERIDIAN_DB`, `MERIDIAN_DATA_DIR`), `DEFAULT_AI_SETTINGS`, `FALLBACK_OLLAMA_URLS`, сложности.
- `storage.py` — SQLite (WAL): таблицы `saves`, `snapshots` (zlib-сжатые состояния), `client_saves`, `chat_store`, `memory_store`, `settings`, `service_state`; KV-хранилище (`get_kv`/`set_kv`, в т.ч. `custom_scenarios`). Атомарные сохранения/снимки, миграции, совместимость с предыдущими этапами.
- `validation.py` — проверка структуры состояния, чисел/конечности, `action_drafts`/`ai_memory`, импорта и снимков перед загрузкой.
- `world.py` — загрузка атласа (`atlas.bin.gz`, `regions`, `places`, зоны/страны/регионы), профили 257 стран, генерация стартового состояния `build_new_state`.
- `game.py` — `GameManager`: активное состояние, lock, `new/load/save/save_as/rename/delete`, снимки (владелец сохранения), откат, ветвь, журнал откатов, экспорт/импорт, `import_legacy`, отмена перемотки (`threading.Event`).
- `scenarios.py` — документированный формат `meridian-scenario` v1, шаблон `cold-peace-2030`, строгая валидация (ошибки/предупреждения), сохранение/удаление пользовательских сценариев, применение к состоянию (новые страны, регионы, отношения, организации, технологии, объекты, события, даты).
- `technology.py` — каталог 12 ветвей/48 технологий с кэшем по `(mtime, size)`, требования, стоимость/сроки, специалисты и научная инфраструктура, исследования (`start_research`/`cancel_research`/`step`), партнёры (до 2), лицензии, бонусы, ежемесячная диффузия в AI-странах.
- `mapdata.py` — страны/зоны и 17 слоёв (`political`, `regions`, `population`, `density`, `economy`, `gdp_regions`, `quality`, `industry`, `resources`, `power`, `transport`, `trade`, `relations`, `blocs`, `support`, `construction`, `ecology`) с легендами, единицами, шкалами и свесами.
- `simulation.py` — пошаговая перемотка (`advance`, до 15 000 дней) с токенами остановки (`event`, `project`, `crisis`, `election`, `budget`, `date`, `cancelled`), проекция бюджета (`projection`).
- `views.py` — компактные проекции состояния для клиента (страна игрока, регионы с центроидами, заказы, соглашения, чаты, юниты, рынок и т.д.).
- `economy.py` — повседневная экономика игрока, мировой рынок, ежемесячное развитие AI-стран, выборы, партии, кредитный рейтинг, модификаторы.
- `construction.py` — каталог 43 объектов, оценка/предпросмотр, проверка территории и места, старт/пауза/возобновление/финансирование/приоритет/апгрейд/закрытие/отмена, влияние на регионы.
- `production.py` — каталог 13 рецептов, ёмкость линий, личный состав, сталь, заказы, завершение и раскладка, развёртывание формирований.
- `units.py` — перемещение формирований по пути с учётом скорости, остановка, переименование.
- `diplomacy.py` — чаты (личные/групповые), сообщения, предложения (`validate_proposal`), соглашения (`confirm_agreement`, `terminate_agreement`, `agreements_step`), отношения и причины, досье.
- `events.py` — детерминированный пул событий, случайные события, ИИ-события с валидацией (`add_event`), модификаторы, новости.
- `lifecycle.py` — эпохи дат, форматирование, id, новости/журнал.
- `main.py` — все HTTP-маршруты, валидация запросов, NDJSON-стримы, ошибки в JSON (`{"ok": false, "error": ...}`), раздача статики.
- `ai/*` — см. `AI_SYSTEM.md`.

## API (основное)

- Мир и метаданные: `GET /api/health`, `/api/options`, `/api/countries`, `/api/countries/{cc}`, `/api/catalog`, `/api/world/countries`, `/api/world/countries/{cc}`, `/api/world/regions/{cc}`, `/api/world/market`, `/api/news`, `/api/journal`, `/api/events`.
- Игра и время: `GET /api/game/state`, `POST /api/game/new`, `/api/game/load`, `/api/game/advance`, `/api/game/cancel`, `/api/game/preview`, `/api/game/snapshots`, `/api/game/snapshot`, `/api/game/rollback`, `/api/game/branch`.
- Сохранения: `GET/POST /api/game/saves`, `POST /api/game/save`, `/api/game/save_as`, `/api/game/rename`, `/api/game/delete`, `GET /api/game/export`, `POST /api/game/import`, `POST /api/game/import_legacy`; совместимые `/api/saves*`.
- Экономика: `GET /api/economy`, `POST /api/budget`.
- Строительство: `GET /api/construction/catalog`, `POST /api/construction/preview`, `POST /api/construction/start` (`/api/build`), `GET /api/construction/list`, `POST /api/construction/{id}/{pause|resume|funding|priority|cancel|upgrade|close}`.
- Производство: `GET /api/production/catalog`, `GET /api/production/orders`, `POST /api/production/order`, `POST /api/production/cancel`, `POST /api/production/{id}/cancel`.
- Армия: `GET /api/units`, `POST /api/units/move`, `/api/units/stop`, `/api/units/rename`.
- Дипломатия: `GET/POST /api/chats*`, `POST /api/chats/{id}/reply` (NDJSON), `POST /api/chats/{id}/proposal/{mid}`, `GET /api/agreements`, `POST /api/agreements/{id}/terminate`.
- Советник: `GET/DELETE /api/advisor` (+ `/api/ai/advisor`), `POST /api/advisor/ask` (NDJSON).
- Действия: `GET /api/actions/capabilities`, `POST /api/actions/parse`, `/api/actions/preview`, `/api/actions/execute`, `/api/actions/explain`, `/api/actions/refine`, `/api/actions/split`, `GET/POST /api/actions/ideas`, `GET/POST /api/action-drafts`, `DELETE /api/action-drafts/{id}`.
- ИИ: `GET /api/ai/status`, `GET/POST /api/ai/settings`, `POST /api/ai/test`, `POST /api/ai/event`, `GET /api/ai/queue`, `POST /api/ai/cancel`, `GET /api/ai/batch/status`, `POST /api/ai/batch`, `POST /api/ai/batch/cancel`, прокси `/api/ollama/*`.
- Настройки: `GET/POST /api/settings`; память/сообщения совместимости `/api/memory/*`, `/api/messages/*`.
- Сценарии (тема 41): `GET /api/scenarios`, `GET /api/scenarios/template`, `GET /api/scenarios/{sid}`, `POST /api/scenarios/validate`, `POST /api/scenarios`, `DELETE /api/scenarios/{sid}`.
- Карта (тема 42): `GET /api/map/data` — страны, зоны, 17 слоёв с легендами и полями.
- Наука и технологии (тема 20): `GET /api/technology`, `GET /api/technology/partners/{tech_id}`, `POST /api/technology/research`, `POST /api/technology/cancel`, `POST /api/technology/license`.

## Frontend

- `index.html` — сохранённая разметка/стили карты v0.11, canvas-рендер атласа, инлайн-мост `window.M` (`s`, `dat`, `zones`, `view`, `camera`, `toast`, `catalog`, `makeFreshState` и др.). Инлайн-симуляция не используется; карта только отображает состояние движка.
- `src/engine.js` — точка входа: CSS современного интерфейса, boot (health → state/меню), `refreshUI`, диспетчер панелей, переопределения глобальных функций (`refresh`, `panel`, `dateAt`, `locate`, `dossier`, `economy`, `politics`, `industry`, `factory`, `market`, `journal`, `calendar`, `missions`, `armyMenu`, `unitPanel`, `advisorPanel`, `actionsPanel`, `openMenu` и др.), обработчики карты (выбор страны, размещение объекта, выбор региона/юнита, ПКМ-маршрут), `window.MERIDIAN` для отладки/тестов.
- `src/engine/store.js` — `ui`-хранилище, `adoptState`, маппинг состояния в инлайн-структуры (`syncInline`), даты сценариев, масштаб интерфейса.
- `src/engine/api.js` — fetch-обёртки, NDJSON-потоки (`postStream`), DOM-хелперы (`el` с поддержкой `dataset`/`style`/`html`, `box`, `sectionTitle`, `esc`, `fmt`).
- `src/engine/menu.js` — главное меню (включая вкладку «Сценарии»), выбор страны (список/поиск/континент/карта), настройка сценария/сложности/правил, применение пользовательских стран/флагов/цветов, старт игры.
- `src/engine/menu_extra.js` — вкладки сохранений (список, загрузка, переименование, удаление, экспорт/импорт, v0.11), ИИ (статус, модели, тест, настройки), настроек интерфейса/карты, справки.
- `src/engine/scenarios_ui.js` — вкладка «Сценарии»: список встроенных/пользовательских сценариев, форма, JSON-редактор, шаблон с документацией, проверка, сохранение, экспорт/импорт файла, удаление, запуск.
- `src/engine/maplayers.js` — 17 слоёв карты: загрузка `/api/map/data`, переключатель `#mapLayerSelect`, компактная легенда `#mapLayerLegend`, заливки через `window.M.layerOverlay` в canvas-рендере, обновление по `meridian:state`.
- `src/engine/panels/*.js` — панели: дипломатия/чаты/соглашения/советник/действия (`diplomacy.js`), страны/новости/журнал/сводка (`countries.js`), экономика/политика (`economy.js`), строительство/производство (`industry.js`), армия/юниты (`army.js`), время/итоги/откат/ветвь (`time.js`), наука и технологии (`technology.js`), общие элементы (`base.js`).
- `src/main.js`, `src/ai/*`, `src/systems/world.js` — совместимые модули предыдущего этапа.

## Данные и целостность

- Единственный источник истины — состояние в `GameManager` (в памяти + SQLite). Клиент не хранит игровое состояние (только пользовательские настройки интерфейса в `localStorage.meridian_ui_settings`).
- Любое изменение проходит через функции движка; ошибки валидации возвращаются как `{"ok": false, "error": "..."}` с HTTP 200/400 и не меняют состояние.
- Мутации сохраняются (автосохранение) после успешных действий; перед перемоткой создаётся снимок для отката.
- Долгая перемотка выполняется в threadpool (sync-обработчик), поэтому `/api/game/cancel` может прервать её из другого потока; отмена останавливает цикл на ближайшем дне и сохраняет достигнутый прогресс.

## Тесты

- `tests/conftest.py` — изолированная временная БД, отключённый Ollama, `TestClient`.
- `tests/test_backend.py` — 12 интеграционных тестов (мир/сценарии/каталог, экономика/бюджет, строительство, производство/юниты, дипломатия/соглашения, советник, действия/идемпотентность, перемотка/откат/ветвь/отмена, сохранения/импорт/legacy, рынок/новости/ошибки).
- `tests/test_hardening.py` — 7 тестов надёжности (валидация параметров/импорта/снимков, владелец снимков, повреждённые сохранения, очистка снимков, кэш каталога технологий).
- `tests/test_scenarios_tech.py` — 5 тестов тем 41/42/20 (валидация/CRUD сценариев, запуск кастомного сценария с новым государством/событием/картой, исследования с партнёром и завершением, лицензии/финансирование, 17 слоёв карты).
- `tests/ui_smoke.cjs` + `tests/run_ui_tests.sh` — 22-шаговый Playwright-сценарий на временном сервере со свободным портом.
