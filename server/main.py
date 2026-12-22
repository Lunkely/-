"""FastAPI application for MERIDIAN: authoritative game API + static frontend.

All game state lives server-side in GameManager. The browser is a view/controller:
it may request actions, but every mutation is validated and applied here.
"""
from __future__ import annotations

import copy
import asyncio
import json
import logging
import os
import re
import threading
import time
from datetime import date
from typing import Any

import httpx
from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from . import construction, diplomacy, economy, events, mapdata, politics, production, scenarios, technology, units
from . import plans
from .ai import actions as ai_actions
from .ai import batch as ai_batch
from .ai import service as ai_service
from .ai.ollama import OllamaClient, OllamaError
from .config import DEFAULT_AI_SETTINGS, DIFFICULTY, MAX_ADVANCE_DAYS, ROOT
from .game import GameManager
from .lifecycle import add_journal, add_news
from .simulation import projection
from .storage import Storage
from .validation import validate_state as _validate_state
from .views import client_state, country_summary, player_view
from .world import WorldData

_log = logging.getLogger("meridian.api")

# ---------------------------------------------------------------------------
# Singletons. GameManager owns the authoritative state; Storage persists it.
# ---------------------------------------------------------------------------
storage = Storage()
world = WorldData()
game = GameManager(storage, world)
ai = OllamaClient(storage)
batch_jobs = ai_batch.BatchManager(ai, game)
_ADVANCE_REQUEST_LOCK = threading.Lock()
_ACTIVE_ADVANCE_EVENT_REQUEST_ID: str | None = None
_TURN_STAGE = ""

app = FastAPI(title="MERIDIAN", version=__version__)
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"http://(127\.0\.0\.1|localhost):\d+",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


_WARM_TASK: asyncio.Task | None = None


async def _warm_message_model() -> None:
    """Load the reply model in the background; slow cold starts never block chat."""
    global _WARM_TASK
    try:
        _WARM_TASK = asyncio.create_task(ai.preload(timeout=120.0))

        def _done(task: asyncio.Task) -> None:
            try:
                result = task.result()
                if not result.get("ok"):
                    _log.info("AI model preload skipped: %s", result.get("error"))
            except Exception as exc:  # pragma: no cover - diagnostic only
                _log.info("AI model preload failed: %s", exc)

        _WARM_TASK.add_done_callback(_done)
    except Exception as exc:  # pragma: no cover - startup must never fail the app
        _log.info("AI model preload skipped: %s", exc)


async def _shutdown_background() -> None:
    await batch_jobs.shutdown()


app.router.on_startup.append(_warm_message_model)
app.router.on_shutdown.append(_shutdown_background)

# Short-lived idempotency cache for "confirm order" double-clicks.
_ACTION_RECEIPTS: dict[str, tuple[float, dict]] = {}
_ACTION_TTL = 600.0

BUDGET_LIMITS = {
    "tax": (10.0, 70.0),
    "social": (2.0, 35.0),
    "health": (0.5, 18.0),
    "edu": (0.5, 14.0),
    "def": (0.2, 12.0),
    "infra": (0.2, 12.0),
    "science": (0.1, 6.0),
}

# Root files that the browser game legitimately needs. Anything else (server
# code, databases, docs, .git) must never be exposed over HTTP.
_ROOT_ASSETS = {
    "index.html", "atlas.bin.gz", "terrain.gz", "regions.gz", "places.json",
    "lettering.json", "ocean.webp", "relief.webp", "inter.ttf", "city6.js",
    "licenses.txt", "OFL.txt",
}


def _fail(exc: Exception, status: int = 400) -> JSONResponse:
    """Return a JSON error; log unexpected exceptions with traceback."""
    if isinstance(exc, KeyError):
        message = str(exc.args[0]) if exc.args else "Ключ не найден"
    else:
        message = str(exc) or exc.__class__.__name__
    if isinstance(exc, (ValueError, KeyError, TypeError)):
        _log.info("Запрос отклонён: %s", message)
    else:
        _log.exception("Неожиданная ошибка API: %s", exc)
    return JSONResponse({"ok": False, "error": message}, status_code=status)


async def _json_body(req: Request) -> dict:
    try:
        body = await req.json()
    except Exception as exc:
        raise ValueError("Некорректный JSON в теле запроса") from exc
    if not isinstance(body, dict):
        raise ValueError("Тело запроса должно быть JSON-объектом")
    return body


def _state(save_id: str | None = None) -> dict:
    """Read validated state; explicit save_id is read-only and does not switch games."""
    if save_id:
        st = storage.load_game(str(save_id).strip())
        if st is None:
            raise ValueError("Сохранение не найдено")
        return _validate_state(st, repair=True, context="чтение сохранения")
    return game.require_state()


def _view(save_id: str | None = None) -> dict:
    if save_id:
        st = _state(save_id)
        meta = storage.save_meta(save_id)
        snaps = storage.list_snapshots(save_id, limit=20)
        return client_state(st, str(save_id), meta, snaps)
    st = _state()
    return {**client_state(st, game.save_id, game.meta(), game.snapshots(24)), "revision": game.revision}


def _safe_view(save_id: str | None = None) -> dict | None:
    try:
        return _view(save_id)
    except (ValueError, TypeError, KeyError) as exc:
        _log.warning("Не удалось сформировать представление состояния: %s", exc)
        return None
    except Exception as exc:
        _log.exception("Ошибка представления состояния: %s", exc)
        return None


def _ai_patch(body: dict) -> dict:
    """Accept both API-style snake_case and legacy camelCase keys."""
    alias = {
        "advisorModel": "advisor_model",
        "diplomacyModel": "diplomacy_model",
        "eventsModel": "events_model",
        "aiMode": "mode",
        "numCtx": "num_ctx",
        "numPredict": "num_predict",
        "aiEnabled": "ai_enabled",
    }
    out = {}
    for k, v in body.items():
        out[alias.get(k, k)] = v
    return out


def _require_player_building(st: dict, bid: str) -> dict:
    for b in st.get("buildings", []):
        if b.get("id") == bid and b.get("country") == st["player"]:
            return b
    raise ValueError("Объект не найден")


def _economy_payload(state: dict) -> dict:
    cc = state["player"]
    cs = state["countries"][cc]
    bud = economy.daily_budget(state, cs)
    return {
        "ok": True,
        "country": cc,
        "name": cs["name"],
        "date": state["date"],
        "currency": cs.get("currency"),
        "symbol": cs.get("symbol"),
        "gdp": round(cs["gdp"], 2),
        "gdp_usd": round(cs["gdp_usd"], 2),
        "gdp_per_capita": round(cs.get("gdp_per_capita", 0), 1),
        "growth": round(cs["growth"], 2),
        "inflation": round(cs["inflation"], 2),
        "unemployment": round(cs["unemployment"], 2),
        "debt": round(cs["debt"], 2),
        "debt_pct": round(cs["debt_pct"], 1),
        "credit_rating": cs.get("credit_rating"),
        "cash": round(cs["cash"], 3),
        "tax": round(cs["tax"], 2),
        "spending": {k: round(float(v), 2) for k, v in cs.get("spending", {}).items()},
        "spending_total": round(economy.spending_total(cs), 2),
        "life": round(cs["life"], 2),
        "stability": round(cs["stability"], 2),
        "gov_support": round(cs["gov_support"], 2),
        "government": cs.get("government"),
        "parties": cs.get("parties", []),
        "politics": politics.view(cs),
        "election_day": cs.get("election_day"),
        "daily": bud,
        "annual": {k: round(v * 365, 2) if isinstance(v, (int, float)) else v for k, v in bud.items()},
        "history": (state.get("stats", {}).get("history") or [])[-120:],
        "limits": {k: list(v) for k, v in BUDGET_LIMITS.items()},
        "resources": cs.get("resources", {}),
        "resource_trade_daily": round(float(cs.get("resource_trade_daily", 0.0) or 0.0), 4),
        "resource_trade_total": round(float(cs.get("resource_trade_total", 0.0) or 0.0), 2),
        "market": state.get("market", {}),
    }


def _apply_budget(state: dict, body: dict) -> list[str]:
    cc = state["player"]
    cs = state["countries"][cc]
    changes: list[str] = []

    def set_field(field: str, value: Any, mode: str = "set") -> None:
        if field not in BUDGET_LIMITS:
            raise ValueError(f"Неизвестная статья бюджета: {field}")
        val = float(value)
        lo, hi = BUDGET_LIMITS[field]
        if field == "tax":
            cur = float(cs["tax"])
        else:
            cur = float(cs.setdefault("spending", {}).get(field, 0.0))
        new = val if mode != "delta" else cur + val
        clamped = round(max(lo, min(hi, new)), 2)
        if field == "tax":
            cs["tax"] = clamped
        else:
            cs["spending"][field] = clamped
        if abs(clamped - cur) >= 0.005:
            changes.append(f"{field} {cur:.2f}% → {clamped:.2f}%")

    if "tax" in body and not isinstance(body["tax"], dict):
        set_field("tax", body["tax"])
    if isinstance(body.get("spending"), dict):
        for k, v in body["spending"].items():
            if k in BUDGET_LIMITS and k != "tax":
                set_field(k, v)
    if body.get("field"):
        set_field(str(body["field"]), body.get("value"), str(body.get("mode") or "set"))
    for k in ("social", "health", "edu", "def", "infra", "science"):
        if k in body and not isinstance(body[k], dict):
            set_field(k, body[k])
    if changes:
        add_journal(state, "Бюджет изменён: " + ", ".join(changes))
    return changes


# ---------------------------------------------------------------------------
# Health / metadata / options
# ---------------------------------------------------------------------------
@app.get("/api/health")
def health() -> dict:
    return {
        "ok": True,
        "service": "meridian",
        "version": __version__,
        "engine": "authoritative",
        "active_game": bool(game.state()),
        "save_id": game.save_id,
    }


_COORDS: dict[str, tuple[float, float]] = {}


def _load_coords() -> dict[str, tuple[float, float]]:
    """Map country code -> (lon, lat) using the largest city in places.json."""
    if _COORDS:
        return _COORDS
    try:
        data = json.loads((ROOT / "places.json").read_text(encoding="utf-8"))
        for row in data:
            if isinstance(row, list) and len(row) >= 6 and row[5] not in _COORDS:
                _COORDS[row[5]] = (float(row[1]), float(row[2]))
    except Exception:
        pass
    return _COORDS


@app.get("/api/options")
def options() -> dict:
    return {
        "ok": True,
        "version": __version__,
        "scenarios": scenarios.all_scenarios(storage),
        "difficulties": [{"id": k, **v} for k, v in DIFFICULTY.items()],
        "rules": {
            "historical": {"label": "Историчность", "default": True, "type": "bool"},
            "aggression": {"label": "Агрессивность игрового ИИ", "default": 0.4, "type": "float", "min": 0, "max": 1},
            "events": {"label": "Частота событий", "default": 1.0, "type": "float", "min": 0, "max": 3},
            "crises": {"label": "Частота кризисов", "default": 1.0, "type": "float", "min": 0, "max": 3},
            "sim_speed": {"label": "Скорость симуляции", "default": 1.0, "type": "float", "min": 0.5, "max": 2},
            "economy_realism": {"label": "Реалистичность экономики", "default": 0.7, "type": "float", "min": 0, "max": 1},
            "alternate_history": {"label": "Альтернативная история", "default": False, "type": "bool"},
            "sandbox": {"label": "Режим песочницы", "default": False, "type": "bool"},
        },
        "ai_modes": [
            {"id": "economy", "name": "Экономный", "desc": "Минимум генераций, основная нагрузка на движок."},
            {"id": "balanced", "name": "Сбалансированный", "desc": "Оптимально для RTX 4060 Ti 16 GB."},
            {"id": "immersion", "name": "Максимальное погружение", "desc": "Подробные события и активная дипломатия."},
        ],
        "ai_defaults": DEFAULT_AI_SETTINGS,
        "map_layers": mapdata.LAYER_DEFS,
    }


@app.get("/api/countries")
async def countries(scenario: str = "") -> dict:
    from .world import FORECAST
    """Country catalog for the new-game screen, derived from the authoritative world data."""
    coords = _load_coords()
    out = {}
    for cc in world.countries:
        p = world.profile(cc)
        if scenario == "world2027":
            f = FORECAST.get(cc,{})
            if f.get("LP",0)>0:
                p.update(population=round(f["LP"]*1e6), population_year=2027)
            if f.get("NGDPD",0)>0:
                p.update(gdp_usd=f["NGDPD"], gdp_year=2027)
            p.update(gdp_per_capita=p["gdp_usd"]*1e9/max(1,p["population"]),debt_pct=f.get("GGXWDG_NGDP", p["debt_pct"]),inflation=f.get("PCPIPCH",p["inflation"]))
        lon, lat = coords.get(cc, (None, None))
        out[cc] = {
            "cc": cc,
            "name_ru": p.get("name", cc),
            "name_en": p.get("name", cc),
            "iso3": p.get("iso", ""),
            "capital_ru": p.get("capital", ""),
            "region": p.get("continent", ""),
            "population": p.get("population"),
            "population_year": p.get("population_year"),
            "gdp_bln_usd": round(p["gdp_usd"], 2) if p.get("gdp_usd") else None,
            "gdp_year": p.get("gdp_year"),
            "gdp_per_capita": round(p.get("gdp_per_capita") or 0, 1),
            "government_ru": p.get("regime", ""),
            "currency": p.get("currency", ""),
            "currency_symbol": p.get("currency_symbol", ""),
            "leader": p.get("leader", ""),
            "gov_leader": p.get("gov_leader", ""),
            "debt_pct": p.get("debt_pct"),
            "inflation": round(p.get("inflation") or 0, 1),
            "unemployment": round(p.get("unemployment") or 0, 1),
            "life": round(p.get("life") or 0, 1),
            "stability": round(p.get("stability") or 0, 1),
            "religions": p.get("religions", ""),
            "industries": p.get("industries", ""),
            "orgs": p.get("orgs", []),
            "parties": p.get("parties", []),
            "tax": p.get("tax"),
            "spending": p.get("spending"),
            "difficulty": p.get("difficulty", ""),
            "data_year": p.get("data_year"),
            "lat": lat,
            "lon": lon,
            "zoom": 5.5,
            "note": p.get("note", "Оценочные данные на основе открытых источников; год указан в исходном наборе."),
            "estimate": True,
        }
    return {"countries": out, "count": len(out)}


@app.get("/api/countries/{cc}")
def country_info(cc: str) -> Any:
    cc = cc.upper()
    if cc not in world.countries:
        return JSONResponse({"ok": False, "error": "Страна не найдена"}, status_code=404)
    p = world.country_detail(cc)
    st = game.state()
    if st and cc in st["countries"]:
        p["relation_to_player"] = (
            None if cc == st["player"] else
            round(float(st["countries"][st["player"]].get("relations", {}).get(cc, 50.0)), 1)
        )
    return {"ok": True, "country": p}


@app.get("/api/catalog")
async def catalog() -> dict:
    st = game.state()
    cc = st["player"] if st else "DE"
    return {
        "buildings": construction.catalog(),
        "production": production.catalog_view(st, cc) if st else production.catalog(),
        "resources": sorted((st.get("market", {}) or {}).keys()) if st else [],
    }


# ---------------------------------------------------------------------------
# Ollama proxy (kept compatible with the browser AI client)
# ---------------------------------------------------------------------------
@app.get("/api/ai/status")
async def ai_status() -> dict:
    st = await ai.status()
    all_models = [m["name"] if isinstance(m, dict) else m for m in st.get("models", [])]
    # Only local models may be offered: the project forbids paid/cloud APIs.
    models = [m for m in all_models if ":cloud" not in str(m).lower()]
    return {
        "ok": bool(st.get("available")),
        **st,
        "models": models,
        "models_detail": [m for m in st.get("models", [])
                          if ":cloud" not in str(m if isinstance(m, str) else m.get("name", "")).lower()],
        "hidden_cloud": len(all_models) - len(models),
        "batch": batch_jobs.status(),
    }


@app.get("/api/ollama/status")
async def ollama_status() -> dict:
    st = await ai.status()
    models = [m["name"] if isinstance(m, dict) else m for m in st.get("models", [])]
    return {
        "ok": bool(st.get("available")),
        "available": bool(st.get("available")),
        "url": st.get("url"),
        "models": models,
        "loaded": st.get("loaded", []),
        "settings": st.get("settings", DEFAULT_AI_SETTINGS),
        "stats": st.get("stats", {}),
        "queue": st.get("queue", {}),
        "busy": st.get("busy", False),
        "waiting": st.get("waiting", 0),
        "active_requests": st.get("active_requests", 0),
        "cancellable": st.get("cancellable", []),
        "batch": batch_jobs.status(),
        "default_model_present": st.get("default_model_present"),
        "endpoints": st.get("endpoints", []),
        "error": st.get("error"),
    }


@app.get("/api/ai/settings")
async def get_ai_settings() -> dict:
    return {"ok": True, "settings": ai.settings()}


@app.post("/api/ai/settings")
async def set_ai_settings(req: Request) -> dict:
    body = await req.json()
    patch = _ai_patch(body.get("settings", body) if isinstance(body, dict) else {})
    patch.pop("ok", None)
    settings = ai.update_settings(patch)
    storage.set_setting("ai", settings)
    return {"ok": True, "settings": settings}


@app.post("/api/ai/cancel")
async def ai_cancel(req: Request) -> dict:
    """Request cancellation of one in-flight/queued generation by request_id, or all."""
    try:
        body = await req.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    rid = body.get("request_id")
    if rid is not None and not isinstance(rid, str):
        return {"ok": False, "error": "request_id: ожидается строка"}
    result = ai.cancel(rid if rid else None)
    return {"ok": True, **result}


@app.get("/api/ai/queue")
def ai_queue() -> dict:
    """Lightweight generation queue status for the UI (no Ollama discovery)."""
    return {"ok": True, **ai.queue_status(), "batch": batch_jobs.status()}


@app.get("/api/ai/batch/status")
def ai_batch_status() -> dict:
    return {"ok": True, **batch_jobs.status()}


@app.post("/api/ai/batch")
async def ai_batch_start(req: Request) -> Any:
    """Start background memory summaries for countries (queue priority 6)."""
    try:
        body: dict = {}
        try:
            raw = await req.json()
            if isinstance(raw, dict):
                body = raw
        except Exception:
            pass
        job = batch_jobs.start(body.get("ccs"), body.get("limit"))
        return {"ok": True, "job": job, **batch_jobs.status()}
    except Exception as e:
        return _fail(e)


@app.post("/api/ai/batch/cancel")
async def ai_batch_cancel(req: Request) -> Any:
    try:
        body: dict = {}
        try:
            raw = await req.json()
            if isinstance(raw, dict):
                body = raw
        except Exception:
            pass
        result = batch_jobs.cancel(body.get("job_id"))
        return {"ok": True, **result, **batch_jobs.status()}
    except Exception as e:
        return _fail(e)


@app.post("/api/ai/test")
async def ai_test(req: Request) -> dict:
    body = {}
    try:
        body = await req.json()
    except Exception:
        body = {}
    model = body.get("model") or ai.role_model("dialog")
    t0 = time.time()
    try:
        res = await ai.chat(
            [{"role": "user", "content": "Ответь одним словом: ТЕСТ"}],
            model=model, priority=1, options={"num_ctx": 2048, "num_predict": 16},
            think=False, timeout=float(body.get("timeout") or ai.settings().get("timeout", 240)),
        )
        text = (res.get("content") or "").strip()
        return {
            "ok": True, "model": model, "reply": text[:200],
            "duration": round(time.time() - t0, 2),
            "url": await ai.detect_url(),
            "think": res.get("thinking") or "",
        }
    except Exception as e:
        return {"ok": False, "model": model, "error": str(e), "duration": round(time.time() - t0, 2)}


@app.get("/api/ollama/tags")
async def ollama_tags() -> JSONResponse:
    url = await ai.detect_url(force=True)
    if not url:
        return JSONResponse({"models": [], "error": "Ollama недоступен"}, status_code=503)
    try:
        async with httpx.AsyncClient(timeout=5.0, trust_env=False) as c:
            r = await c.get(url.rstrip("/") + "/api/tags")
            return JSONResponse(r.json(), status_code=r.status_code)
    except Exception as e:
        return JSONResponse({"models": [], "error": str(e)}, status_code=503)


@app.post("/api/ollama/chat")
async def ollama_chat(req: Request):
    """Transparent proxy to Ollama /api/chat with streaming NDJSON support."""
    body = await req.json()
    s = ai.settings()
    body.setdefault("model", s.get("model") or "qwen3.5:latest")
    body.setdefault("stream", False)
    body.setdefault("options", {})
    body["options"].setdefault("num_ctx", int(s.get("num_ctx", 16384)))
    body["options"].setdefault("temperature", float(s.get("temperature", 0.7)))
    body["options"].setdefault("num_predict", int(s.get("num_predict", 512)))
    body.setdefault("think", bool(s.get("think", False)))
    url = await ai.detect_url()
    if not url:
        return JSONResponse({"error": "Ollama недоступен", "message": {"role": "assistant", "content": ""}}, status_code=503)
    endpoint = url.rstrip("/") + "/api/chat"
    stream = bool(body.get("stream"))
    if not stream:
        try:
            async with httpx.AsyncClient(timeout=float(s.get("timeout", 240)), trust_env=False) as c:
                r = await c.post(endpoint, json=body)
                return JSONResponse(r.json(), status_code=r.status_code)
        except Exception as e:
            return JSONResponse({"error": str(e), "message": {"role": "assistant", "content": ""}}, status_code=503)

    async def gen():
        try:
            async with httpx.AsyncClient(timeout=None, trust_env=False) as c:
                async with c.stream("POST", endpoint, json=body) as r:
                    async for line in r.aiter_lines():
                        if line:
                            yield line + "\n"
        except Exception as e:
            yield json.dumps({"error": str(e), "done": True}) + "\n"

    return StreamingResponse(gen(), media_type="application/x-ndjson")


@app.post("/api/ollama/generate")
async def ollama_generate(req: Request) -> JSONResponse:
    body = await req.json()
    s = ai.settings()
    body.setdefault("model", s.get("model") or "qwen3.5:latest")
    body.setdefault("stream", False)
    url = await ai.detect_url()
    if not url:
        return JSONResponse({"error": "Ollama недоступен", "response": ""}, status_code=503)
    try:
        async with httpx.AsyncClient(timeout=float(s.get("timeout", 240)), trust_env=False) as c:
            r = await c.post(url.rstrip("/") + "/api/generate", json=body)
            return JSONResponse(r.json(), status_code=r.status_code)
    except Exception as e:
        return JSONResponse({"error": str(e), "response": ""}, status_code=503)


# ---------------------------------------------------------------------------
# Settings / memory / messages (browser-compatible)
# ---------------------------------------------------------------------------
@app.get("/api/settings")
async def get_settings() -> dict:
    out: dict[str, Any] = {}
    for key in ("ai", "game", "ui"):
        out[key] = storage.get_setting(key, {} if key != "ui" else {})
    out["ai"] = ai.settings()
    return out


@app.post("/api/settings")
async def set_settings(req: Request) -> dict:
    body = await req.json()
    for k, v in body.items():
        if k == "ai":
            ai.update_settings(_ai_patch(v))
        else:
            storage.set_setting(k, v)
    return {"ok": True, "settings": await get_settings()}


@app.get("/api/memory/{save_id}/{country}")
async def get_memory(save_id: str, country: str, limit: int = 30) -> dict:
    return {"items": storage.client_get_memory(save_id, country, limit)}


@app.post("/api/memory/{save_id}/{country}")
async def add_memory(save_id: str, country: str, req: Request) -> dict:
    body = await req.json()
    storage.client_add_memory(save_id, country, body.get("kind", "note"), str(body.get("content", "")))
    return {"ok": True}


@app.get("/api/messages/{save_id}")
async def get_messages(save_id: str, room: str = "") -> dict:
    return {"messages": storage.client_get_messages(save_id, room)}


@app.post("/api/messages/{save_id}")
async def add_message(save_id: str, req: Request) -> dict:
    body = await req.json()
    mid = storage.client_add_message({
        "save_id": save_id,
        "room": body.get("room", ""),
        "role": body.get("role", "user"),
        "country": body.get("country", ""),
        "text": body.get("text", ""),
    })
    return {"ok": True, "id": mid}


# ---------------------------------------------------------------------------
# Saves (authoritative saves + legacy browser blobs compatibility)
# ---------------------------------------------------------------------------
@app.get("/api/saves")
async def list_saves() -> dict:
    auth = game.list_saves()
    for s in auth:
        s["source"] = "authoritative"
        s["player"] = s.get("country") or s.get("player") or ""
    client = storage.client_list_saves()
    for s in client:
        s["source"] = "client"
    return {"saves": auth + client, "authoritative": auth, "client": client}


@app.get("/api/game/saves")
def game_saves() -> dict:
    auth = game.list_saves()
    for s in auth:
        s["player"] = s.get("country") or s.get("player") or ""
    return {"ok": True, "saves": auth, "active": game.save_id}


@app.post("/api/saves")
async def create_save(req: Request) -> Any:
    """Legacy client-blob endpoint: import a browser save payload {name, state, preview?}."""
    try:
        body = await _json_body(req)
    except Exception as e:
        return _fail(e)
    state = body.get("state") or {}
    # Newer clients may post an authoritative state; import it as a real save.
    if isinstance(state, dict) and "countries" in state and "player" in state:
        try:
            meta = game.import_state(state, body.get("name"))
            return {"ok": True, "id": meta["id"], "source": "authoritative"}
        except Exception as e:
            return _fail(e)
    sid = str(body.get("id") or f"import-{int(time.time() * 1000)}")
    name = body.get("name") or f"Сохранение {time.strftime('%Y-%m-%d %H:%M')}"
    preview = body.get("preview") or ""
    storage.client_save(sid, name, state, preview)
    return {"ok": True, "id": sid, "source": "client"}


@app.get("/api/saves/{save_id}")
async def get_save(save_id: str) -> Any:
    meta = storage.save_meta(save_id)
    if meta:
        try:
            st = storage.load_game(save_id)
            if st is not None:
                st = _validate_state(st, repair=True, context="чтение сохранения")
                return {"id": save_id, "name": meta.get("name", ""), "source": "authoritative",
                        "meta": meta, "state": st}
        except Exception as e:
            return _fail(e)
    data = storage.client_get_save(save_id)
    if not data:
        raise HTTPException(404, "Сохранение не найдено")
    out = dict(data)
    out["source"] = "client"
    return out


@app.delete("/api/saves/{save_id}")
async def delete_save(save_id: str) -> dict:
    if storage.save_meta(save_id):
        game.delete(save_id)
    else:
        storage.client_delete_save(save_id)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Authoritative game lifecycle
# ---------------------------------------------------------------------------
@app.get("/api/game/state")
def game_state(save_id: str | None = None) -> Any:
    try:
        return _view(save_id)
    except ValueError as e:
        return JSONResponse({"ok": False, "active": False, "error": str(e)}, status_code=404)


@app.get("/api/state")
def api_state(save_id: str | None = None) -> Any:
    return game_state(save_id)


@app.post("/api/game/new")
async def game_new(req: Request) -> Any:
    try:
        body = await _json_body(req)
        batch_jobs.cancel_all("Игра изменена")
        gm = game.new_game(
            body.get("player", "DE"),
            body.get("scenario", "world2026"),
            body.get("difficulty", "normal"),
            name=body.get("name"),
            rules=body.get("rules"),
            settings=body.get("settings"),
        )
    except Exception as e:
        return _fail(e)
    return {"ok": True, **gm, "state": _safe_view()}


@app.post("/api/game/load")
async def game_load(req: Request) -> Any:
    try:
        body = await _json_body(req)
        batch_jobs.cancel_all("Игра изменена")
        game.load(body.get("id", ""))
    except Exception as e:
        return _fail(e)
    return {"ok": True, "id": game.save_id, "state": _view()}


@app.get("/api/game/preview")
def game_preview(days: int = 30) -> Any:
    try:
        st = game.require_state()
        return {"ok": True, **projection(st, max(1, min(3650, int(days))))}
    except Exception as e:
        return _fail(e)


@app.post("/api/game/preview")
def game_preview_post(payload: dict = Body(default={})) -> Any:
    try:
        days = int(payload.get("days") or 30)
    except Exception:
        days = 30
    return game_preview(days)


@app.get("/api/game/progress")
def turn_progress():
    return {"stage": _TURN_STAGE}


@app.post("/api/game/advance")
async def game_advance(payload: dict = Body(default={})) -> Any:
    """Advance the world in a worker thread, then generate one contextual news batch."""
    global _ACTIVE_ADVANCE_EVENT_REQUEST_ID, _TURN_STAGE
    try:
        if not isinstance(payload, dict):
            raise ValueError("Тело запроса должно быть JSON-объектом")
        raw_days = payload.get("days")
        if raw_days is not None and (isinstance(raw_days, bool) or not isinstance(raw_days, int)):
            if isinstance(raw_days, float) and raw_days.is_integer():
                raw_days = int(raw_days)
            else:
                raise ValueError(f"days: ожидается целое число дней от 1 до {MAX_ADVANCE_DAYS}")
        days = int(raw_days or 0)
        target_date = payload.get("target_date")
        if target_date is not None:
            if not isinstance(target_date, str) or len(target_date.strip()) < 10:
                raise ValueError("target_date: ожидается дата в формате ГГГГ-ММ-ДД")
            target_date = target_date.strip()
            try:
                target_d = date.fromisoformat(target_date[:10])
            except Exception as exc:
                raise ValueError("Некорректная дата окончания перемотки") from exc
        if days <= 0 and target_date:
            st = game.require_state()
            from .lifecycle import _state_base
            base = _state_base(st)
            target_day = (target_d - base).days
            days = target_day - int(st["day"])
        if days <= 0 or days > MAX_ADVANCE_DAYS:
            raise ValueError(f"Период перемотки должен быть от 1 до {MAX_ADVANCE_DAYS} дней")
        if days > 0 and target_date and target_d is not None:
            st = game.require_state()
            from .lifecycle import _state_base
            base = _state_base(st)
            limit_day = (target_d - base).days - int(st["day"])
            if limit_day > MAX_ADVANCE_DAYS:
                raise ValueError(f"Период перемотки должен быть от 1 до {MAX_ADVANCE_DAYS} дней")
        stop = payload.get("stop")
        if stop is None:
            stop = []
        elif isinstance(stop, str):
            stop = [stop]
        elif not isinstance(stop, list) or any(not isinstance(s, str) for s in stop):
            raise ValueError("stop: ожидается список условий остановки (строки)")
        stop = [s.strip() for s in stop if s.strip()]
        if len(stop) > 20 or any(len(s) > 60 for s in stop):
            raise ValueError("stop: не более 20 условий длиной до 60 символов")
        raw_imp = payload.get("stop_event_importance", 4)
        if isinstance(raw_imp, bool) or not isinstance(raw_imp, int) or not (1 <= raw_imp <= 5):
            raise ValueError("stop_event_importance: целое число от 1 до 5")
        if not _ADVANCE_REQUEST_LOCK.acquire(blocking=False):
            return _fail(ValueError("Перемотка уже выполняется"), status=409)
        request_id = f"advance-events-{time.time_ns()}"
        _ACTIVE_ADVANCE_EVENT_REQUEST_ID = request_id
        _TURN_STAGE = "Снимок и расчёт по дням"
        try:
            started = time.monotonic()
            operation = payload.get("operation_id")
            if operation is not None and (not isinstance(operation, str) or not 1 <= len(operation) <= 100):
                raise ValueError("Некорректный номер хода")
            summary = await asyncio.to_thread(
                game.advance,
                days,
                stop=stop,
                target_date=target_date,
                stop_event_importance=raw_imp, operation_id=operation,
                revision=payload.get("revision"), save_id=payload.get("save_id"),
            )
            if summary.get("days", 0) > 0:
                with game.lock:
                    current = game.require_state()
                    if current.get("summary", {}).get("to_day") != summary["to_day"] or (operation and operation not in current.get("turn_ids", [])):
                        raise ValueError("Кампания изменилась")
                    revision = game.revision
                    state_copy = copy.deepcopy(current)
                summary["simulation_ms"] = round((time.monotonic()-started)*1000)
                _TURN_STAGE = "Подготовка сводки"
                model_start = time.monotonic()
                batch, generation = await ai_service.generate_advance_events(
                    ai, state_copy, int(summary["days"]), request_id=request_id)
                with game.lock:
                    st = game.require_state()
                    if current is not st or revision != game.revision:
                        raise ValueError("Кампания изменилась. Поздний ответ отброшен")
                    summary["model_ms"] = round((time.monotonic()-model_start)*1000)
                    _TURN_STAGE = "Сохранение итогов"
                    generated = []
                    for item in batch:
                        spec = {k:v for k,v in item.items() if k in (
                            "title","description","country","category","importance","realism_score","_source")}
                        cc = str(spec.pop("country", st["player"]))
                        source = str(spec.pop("_source", "ai_batch"))
                        created = events.add_event(st, cc, spec, source=source)
                        if created:
                            generated.append(created)
                    new_news = list(summary.get("new_news") or [])
                    included_ids = {n.get("id") for n in new_news if isinstance(n, dict)}
                    generated_news = [
                        n for n in st.get("news", [])
                        if isinstance(n, dict) and n.get("event_id") in {e["id"] for e in generated}
                    ]
                    new_news.extend(n for n in generated_news if n.get("id") not in included_ids)
                    summary["events"] = (list(summary.get("events") or []) + generated)[-30:]
                    summary["new_news"] = new_news[-80:]
                    summary["news_generation"] = {**generation, "count": len(generated)}
                    st_summary = st.setdefault("summary", {})
                    st_summary["simulation_ms"] = summary["simulation_ms"]
                    st_summary["model_ms"] = summary["model_ms"]
                    st_summary["events"] = summary["events"]
                    st_summary["new_news"] = summary["new_news"]
                    st_summary["news_generation"] = summary["news_generation"]
                    st_summary["operations"] = summary.get("operations", {})
                    game.commit()
        finally:
            _ACTIVE_ADVANCE_EVENT_REQUEST_ID = None
            _TURN_STAGE = ""
            _ADVANCE_REQUEST_LOCK.release()
    except Exception as e:
        return _fail(e)
    return {"ok": True, "summary": summary, "state": _view()}


@app.post("/api/game/cancel")
async def game_cancel() -> dict:
    game.cancel_advance()
    ai_cancel = ai.cancel(_ACTIVE_ADVANCE_EVENT_REQUEST_ID) if _ACTIVE_ADVANCE_EVENT_REQUEST_ID else {}
    return {"ok": True, **({"ai_cancel": ai_cancel} if ai_cancel else {})}


@app.get("/api/game/snapshots")
async def game_snapshots(limit: int = 20) -> dict:
    return {"ok": True, "snapshots": game.snapshots(max(1, min(100, limit)))}


@app.post("/api/game/snapshot")
async def game_snapshot_create(req: Request) -> Any:
    try:
        try:
            body = await _json_body(req)
        except ValueError:
            body = {}
        game.require_state()
        label = body.get("label") or "Ручная точка сохранения"
        if not isinstance(label, str) or len(label.strip()) > 160:
            raise ValueError("label: строка до 160 символов")
        game.save(checkpoint=True, label=label.strip() or "Ручная точка сохранения")
        return {"ok": True, "snapshots": game.snapshots(30), "state": _view()}
    except Exception as e:
        return _fail(e)


@app.post("/api/game/rollback")
async def game_rollback(req: Request) -> Any:
    try:
        body = await _json_body(req)
        batch_jobs.cancel_all("Игра изменена")
        out = game.rollback(body.get("snapshot_id"), body.get("steps"), last_turn=body.get("last_turn") is True)
    except Exception as e:
        return _fail(e)
    return {"ok": True, "result": out, "state": _view()}


@app.post("/api/game/branch")
async def game_branch(req: Request) -> Any:
    try:
        body = await _json_body(req)
        batch_jobs.cancel_all("Игра изменена")
        out = game.branch(body.get("snapshot_id"), body.get("name"))
    except Exception as e:
        return _fail(e)
    return {"ok": True, "result": out, "state": _view()}


@app.post("/api/game/save")
async def game_save(req: Request) -> Any:
    try:
        body = await _json_body(req)
        checkpoint = body.get("checkpoint", False)
        if not isinstance(checkpoint, bool):
            raise ValueError("checkpoint: ожидается true или false")
        out = game.save(body.get("name"), checkpoint=checkpoint, label=body.get("label"))
    except Exception as e:
        return _fail(e)
    return {"ok": True, **out, "meta": out, "state": _view()}


@app.post("/api/game/save_as")
async def game_save_as(req: Request) -> Any:
    try:
        body = await _json_body(req)
        name = body.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Укажите название нового сохранения")
        out = game.save_as(name)
    except Exception as e:
        return _fail(e)
    return {"ok": True, **out, "meta": out, "state": _view()}


@app.post("/api/game/rename")
async def game_rename(req: Request) -> Any:
    try:
        body = await _json_body(req)
        name = body.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Пустое название")
        out = game.rename(name)
    except Exception as e:
        return _fail(e)
    return {"ok": True, **out, "meta": out, "state": _view()}


@app.post("/api/game/delete")
async def game_delete(req: Request) -> Any:
    try:
        body = await _json_body(req)
        batch_jobs.cancel_all("Игра изменена")
        game.delete(body.get("id", ""))
    except Exception as e:
        return _fail(e)
    return {"ok": True, "saves": game.list_saves(), "active": game.save_id}


@app.get("/api/game/export")
def game_export() -> Any:
    try:
        return game.export_state()
    except Exception as e:
        return _fail(e)


@app.post("/api/game/import")
async def game_import(req: Request) -> Any:
    try:
        body = await _json_body(req)
        data = body.get("state", body) if isinstance(body, dict) else body
        batch_jobs.cancel_all("Игра изменена")
        out = game.import_state(data, body.get("name") if isinstance(body, dict) else None)
    except Exception as e:
        return _fail(e)
    return {"ok": True, **out, "meta": out, "state": _view()}


@app.post("/api/game/import_legacy")
async def game_import_legacy(req: Request) -> Any:
    try:
        body = await _json_body(req)
        legacy = body.get("state", body) if "state" in body and "playerCountry" not in body else body
        name = body.get("name") if isinstance(body, dict) else None
        batch_jobs.cancel_all("Игра изменена")
        out = game.import_legacy(legacy, name or "Импорт v0.11")
    except Exception as e:
        return _fail(e)
    return {"ok": True, **out, "meta": out, "state": _view()}


# ---------------------------------------------------------------------------
# Economy and budget
# ---------------------------------------------------------------------------
@app.get("/api/economy")
def get_economy() -> Any:
    try:
        st = game.require_state()
        return _economy_payload(st)
    except Exception as e:
        return _fail(e)


def _queue_command(name, body, **params):
    with game.lock:
        st = game.require_state()
        result = plans.enqueue_command(st, name, body, params)
        game.commit()
        return {**result, "ok": True, "queued": True, "state": _view()}


@plans.command("Изменение бюджета")
def _set_budget(st, body):
    changes = _apply_budget(st, body)
    return {**_economy_payload(st), "changes": changes}


@app.post("/api/budget")
async def set_budget(req: Request) -> Any:
    try:
        body = await _json_body(req)
        return _queue_command("_set_budget", body)
    except Exception as e:
        return _fail(e)


@app.post("/api/politics/law")
async def set_political_law(req: Request) -> Any:
    body = await req.json()
    try:
        st = game.require_state()
        cs = st["countries"][st["player"]]
        law = str(body.get("law") or "")
        choice = str(body.get("choice") or "")
        politics.enact_law(cs, law, choice)
        law_name = politics.LAW_OPTIONS[law]["label"]
        choice_name = politics.LAW_OPTIONS[law]["choices"][choice]["label"]
        add_journal(st, f"Принят закон «{law_name}»: {choice_name}.")
        game.commit()
        return {**_economy_payload(st), "state": _view()}
    except Exception as e:
        return _fail(e)


@app.post("/api/politics/campaign")
async def start_campaign(req: Request) -> Any:
    try:
        body = await _json_body(req)
        st = game.require_state()
        party = str(body.get("party") or "")
        politics.campaign(st["countries"][st["player"]], party, st["day"])
        add_journal(st, f"Предвыборная кампания в поддержку партии «{party}».")
        game.commit()
        return {"ok": True, "state": _view()}
    except Exception as e:
        return _fail(e)


@app.post("/api/politics/cabinet")
async def appoint_political_minister(req: Request) -> Any:
    body = await req.json()
    try:
        st = game.require_state()
        cs = st["countries"][st["player"]]
        ministry = str(body.get("ministry") or "")
        party = str(body.get("party") or "")
        politics.appoint_minister(cs, ministry, party)
        add_journal(st, f"Министерство «{politics.MINISTRIES[ministry]}» передано партии «{party}».")
        game.commit()
        return {**_economy_payload(st), "state": _view()}
    except Exception as e:
        return _fail(e)


# ---------------------------------------------------------------------------
# Scenarios (theme 41) and map layers (theme 42)
# ---------------------------------------------------------------------------
@app.get("/api/scenarios")
def scenarios_list() -> Any:
    return {"ok": True, "format": scenarios.FORMAT, "version": scenarios.VERSION,
            "scenarios": scenarios.all_scenarios(storage)}


@app.get("/api/scenarios/template")
def scenarios_template() -> Any:
    return {"ok": True, "scenario": scenarios.template_scenario(world),
            "format": scenarios.FORMAT, "version": scenarios.VERSION}


@app.get("/api/scenarios/{sid}")
def scenarios_get(sid: str) -> Any:
    sid = str(sid).strip().lower()
    custom = scenarios.get_custom(storage, sid)
    if custom is not None:
        return {"ok": True, "scenario": custom, "custom": True}
    for meta in scenarios.builtin_meta():
        if meta["id"] == sid:
            return {"ok": True, "scenario": meta, "custom": False}
    return JSONResponse({"ok": False, "error": "Сценарий не найден"}, status_code=404)


@app.post("/api/scenarios/validate")
async def scenarios_validate(req: Request) -> Any:
    try:
        body = await _json_body(req)
        raw = body.get("scenario") if "scenario" in body and "format" not in body else body
        norm, errors, warnings = scenarios.validate_scenario(raw, world)
        return {"ok": not errors, "errors": errors, "warnings": warnings, "scenario": norm}
    except Exception as e:
        return _fail(e)


@app.post("/api/scenarios")
async def scenarios_save(req: Request) -> Any:
    try:
        body = await _json_body(req)
        raw = body.get("scenario") if "scenario" in body and "format" not in body else body
        norm, errors, warnings = scenarios.validate_scenario(raw, world)
        if errors:
            return JSONResponse({"ok": False, "error": "; ".join(errors[:5]), "errors": errors,
                                 "warnings": warnings}, status_code=400)
        saved = scenarios.save_custom(storage, norm)
        return {"ok": True, "id": saved["id"], "scenario": saved, "warnings": warnings,
                "scenarios": scenarios.all_scenarios(storage)}
    except Exception as e:
        return _fail(e)


@app.delete("/api/scenarios/{sid}")
def scenarios_delete(sid: str) -> Any:
    sid = str(sid).strip().lower()
    if sid in scenarios.BUILTIN_IDS:
        return JSONResponse({"ok": False, "error": "Встроенный сценарий удалить нельзя"}, status_code=400)
    if not scenarios.delete_custom(storage, sid):
        return JSONResponse({"ok": False, "error": "Сценарий не найден"}, status_code=404)
    return {"ok": True, "scenarios": scenarios.all_scenarios(storage)}


@app.get("/api/map/data")
def map_data_api() -> Any:
    try:
        st = game.require_state()
        return mapdata.build_map_data(st, world)
    except Exception as e:
        return _fail(e)


@app.get("/api/map/resources")
def map_resources_api() -> Any:
    try:
        from .basins import RESOURCE_ATLAS
        return {
            "ok": True,
            "source": RESOURCE_ATLAS["source"],
            "source_url": RESOURCE_ATLAS["source_url"],
            "release_date": RESOURCE_ATLAS["release_date"],
            "cell_size_degrees": RESOURCE_ATLAS["cell_size_degrees"],
            "coverage_note": RESOURCE_ATLAS["coverage_note"],
            "resources": [
                {key: item[key] for key in ("id", "name", "site_count", "mapped_site_count", "bands")}
                for item in RESOURCE_ATLAS["resources"]
            ],
        }
    except Exception as e:
        return _fail(e)


# ---------------------------------------------------------------------------
# Science and technology
# ---------------------------------------------------------------------------
@app.get("/api/technology")
def technology_catalog() -> Any:
    try:
        st = game.require_state()
        return technology.catalog_view(st, st["player"])
    except Exception as e:
        return _fail(e)


@app.get("/api/technology/partners/{tech_id}")
def technology_partners(tech_id: str) -> Any:
    try:
        st = game.require_state()
        if not technology.tx(tech_id):
            raise ValueError("Неизвестная технология")
        return {"ok": True, "tech": tech_id, "partners": technology.partner_candidates(st, st["player"], tech_id)}
    except Exception as e:
        return _fail(e)


@plans.command("Исследование")
def _technology_research(st, body):
    partners = body.get("partners") or []
    if isinstance(partners, str):
        partners = [partners]
    out = technology.start_research(st, st["player"], body.get("tech_id") or body.get("tech") or "",
                                    body.get("funding", 1.0), partners)
    return {**out}


@app.post("/api/technology/research")
async def technology_research(req: Request) -> Any:
    try:
        body = await _json_body(req)
        return _queue_command("_technology_research", body)
    except Exception as e:
        return _fail(e)


@plans.command("Отмена исследования")
def _technology_cancel(st, body):
    out = technology.cancel_research(st, st["player"], body.get("tech_id") or None)
    return {**out}


@app.post("/api/technology/cancel")
async def technology_cancel(req: Request) -> Any:
    try:
        body = await _json_body(req)
        return _queue_command("_technology_cancel", body)
    except Exception as e:
        return _fail(e)


@plans.command("Лицензия")
def _technology_license(st, body):
    out = technology.acquire_license(st, st["player"], body.get("tech_id") or body.get("tech") or "",
                                     body.get("seller"))
    return {**out}


@app.post("/api/technology/license")
async def technology_license(req: Request) -> Any:
    try:
        body = await _json_body(req)
        return _queue_command("_technology_license", body)
    except Exception as e:
        return _fail(e)


# ---------------------------------------------------------------------------
# Construction
# ---------------------------------------------------------------------------
@app.get("/api/construction/catalog")
def construction_catalog() -> Any:
    from .basins import LEGACY_MINERAL_BUILDINGS, MINERAL_BUILDING_TYPES, MINERAL_RESOURCES

    legacy_types = set(LEGACY_MINERAL_BUILDINGS.values())
    st = game.state()
    cc = st["player"] if st else None
    items = []
    for key, item in construction.catalog().items():
        if key in legacy_types:
            continue
        row = {"type": key, **item}
        if key in MINERAL_BUILDING_TYPES:
            row["resource_options"] = [
                {"key": resource, "name": name} for resource, name in MINERAL_RESOURCES.items()
            ]
        if st and cc:
            try:
                est = construction.estimate(st, cc, key)
                row["estimate"] = est
                row["cost_local"] = est["cost"]
                row["days_local"] = est["days"]
            except Exception:
                pass
        items.append(row)
    visible_catalog = {
        key: item for key, item in construction.catalog().items()
        if key not in legacy_types
    }
    return {"ok": True, "items": items, "catalog": visible_catalog}


@app.post("/api/construction/preview")
async def construction_preview(req: Request) -> Any:
    try:
        body = await _json_body(req)
        st = game.require_state()
        res = construction.preview(
            st, st["player"], str(body.get("building_type") or body.get("type") or ""),
            float(body.get("lon", body.get("x", 0))), float(body.get("lat", body.get("y", 0))),
            body.get("region"), body.get("resource"),
        )
        return {"ok": True, "preview": res}
    except Exception as e:
        return _fail(e)


@plans.command("Строительство")
def _construction_start(st, body):
    res = construction.start_building(
        st,
        st["player"],
        str(body.get("building_type") or body.get("type") or ""),
        float(body.get("lon", body.get("x", 0))),
        float(body.get("lat", body.get("y", 0))),
        body.get("region"),
        body.get("funding", 1.0),
        body.get("resource"),
    )
    return {"ok": True, "building": construction.building_view(st, res)}


@app.post("/api/construction/start")
@app.post("/api/build")
async def construction_start(req: Request) -> Any:
    try:
        body = await _json_body(req)
        return _queue_command("_construction_start", body)
    except Exception as e:
        return _fail(e)


@app.get("/api/construction/list")
@app.get("/api/buildings")
async def construction_list(region: str | None = None) -> dict:
    st = game.require_state()
    return {"ok": True, "buildings": construction.list_buildings(st, st["player"], region)}


@plans.command("Управление объектом")
def _construction_action(st, body, bid, action):
    b = _require_player_building(st, bid)
    if action == "pause":
        res = construction.pause_building(st, bid)
    elif action == "resume":
        res = construction.resume_building(st, bid)
    elif action == "cancel":
        res = construction.cancel_building(st, bid)
    elif action == "funding":
        res = construction.set_funding(st, bid, float(body.get("funding", body.get("value", 1.0))))
    elif action == "priority":
        res = construction.set_priority(st, bid, str(body.get("priority", "balanced")))
    elif action == "retool":
        res = construction.retool(st, b, str(body.get("type")))
    elif action == "upgrade":
        res = construction.upgrade_building(st, bid)
    elif action == "close":
        res = construction.close_building(st, bid)
    else:
        raise ValueError("Неизвестное действие с объектом")
    _ = b
    return {"ok": True, "building": construction.building_view(st, res)}


@app.post("/api/construction/{bid}/{action}")
async def construction_action(bid: str, action: str, req: Request) -> Any:
    try:
        body = await _json_body(req)
        return _queue_command("_construction_action", body, bid=bid, action=action)
    except Exception as e:
        return _fail(e)


# ---------------------------------------------------------------------------
# Production
# ---------------------------------------------------------------------------
@app.get("/api/production/catalog")
def production_catalog() -> Any:
    try:
        st = game.require_state()
        return {"ok": True, **production.catalog_view(st, st["player"])}
    except Exception as e:
        return _fail(e)


@app.get("/api/production/orders")
def production_orders() -> Any:
    try:
        st = game.require_state()
        cc = st["player"]
        orders = [production.order_view(st, o) for o in st["production"].get("orders", []) if o.get("country") == cc]
        orders.reverse()
        return {"ok": True, "orders": orders, "capacity": production.capacity(st),
                "used": production.used_lines(st, cc), "free": production.free_lines(st, cc)}
    except Exception as e:
        return _fail(e)


@plans.command("Производство")
def _production_order(st, body):
    cc = st["player"]
    recipe_raw = body.get("recipe") or body.get("item") or body.get("category")
    recipe, model_id = production.resolve_recipe(
        st, cc, body.get("recipe") or body.get("item"),
        body.get("category"), body.get("model"),
    )
    _ = recipe_raw
    res = production.create_order(st, cc, recipe, model_id, body.get("quantity", 1), body.get("factories", 1))
    return {"ok": True, "order": production.order_view(st, res)}


@app.post("/api/production/order")
@app.post("/api/production")
async def production_order(req: Request) -> Any:
    try:
        body = await _json_body(req)
        return _queue_command("_production_order", body)
    except Exception as e:
        return _fail(e)


@plans.command("Отмена заказа")
def _production_cancel(st, body):
    oid = str(body.get("order_id") or body.get("id") or "")
    order = next((o for o in st["production"].get("orders", [])
                  if o.get("id") == oid and o.get("country") == st["player"]), None)
    if not order:
        raise ValueError("Заказ не найден")
    res = production.cancel_order(st, oid)
    return {"ok": True, "order": production.order_view(st, res)}


@app.post("/api/production/cancel")
async def production_cancel(req: Request) -> Any:
    try:
        body = await _json_body(req)
        return _queue_command("_production_cancel", body)
    except Exception as e:
        return _fail(e)


@plans.command("Отмена заказа")
def _production_cancel_path(st, body, oid):
    order = next((o for o in st["production"].get("orders", [])
                  if o.get("id") == oid and o.get("country") == st["player"]), None)
    if not order:
        raise ValueError("Заказ не найден")
    res = production.cancel_order(st, oid)
    return {"ok": True, "order": production.order_view(st, res)}


@app.post("/api/production/{oid}/cancel")
async def production_cancel_path(oid: str) -> Any:
    try:
        body = {}
        return _queue_command("_production_cancel_path", body, oid=oid)
    except Exception as e:
        return _fail(e)


# ---------------------------------------------------------------------------
# Units / formations
# ---------------------------------------------------------------------------
@app.get("/api/units")
def list_units() -> Any:
    try:
        st = game.require_state()
        cc = st["player"]
        us = [u for u in st.get("units", []) if u.get("country") == cc]
        return {"ok": True, "units": us, "count": len(us),
                "manpower_used": st["countries"][cc].get("manpower_used", 0.0)}
    except Exception as e:
        return _fail(e)


def _unit_ids(body: dict) -> list[str]:
    ids = body.get("unit_ids") or body.get("ids") or []
    if isinstance(ids, str):
        ids = [ids]
    if not ids and body.get("unit_id"):
        ids = [body.get("unit_id")]
    return [str(i) for i in ids]


@plans.command("Решение по региону")
def _conflict_command(st, body):
    from . import conflict
    conflict.command(st, int(body["zone"]), body["action"], str(body.get("model", "")), world)
    return {"ok": True}


@app.post("/api/conflict")
async def conflict_command(req: Request) -> Any:
    try:
        body = await _json_body(req)
        return _queue_command("_conflict_command", body)
    except Exception as e:
        return _fail(e)


@plans.command("Перемещение")
def _units_move(st, body):
    ids = _unit_ids(body)
    if not ids:
        raise ValueError("Не выбраны формирования")
    lon = body.get("lon", body.get("x"))
    lat = body.get("lat", body.get("y"))
    # Client-supplied geometry is not trusted; the server computes and validates the route.
    res = units.order_move(st, ids, lon, lat, world=world)
    if not res:
        raise ValueError("Формирования не найдены")
    return {"ok": True, "units": res}


@app.post("/api/units/move")
async def units_move(req: Request) -> Any:
    try:
        body = await _json_body(req)
        return await asyncio.to_thread(_queue_command, "_units_move", body)
    except Exception as e:
        return _fail(e)


@plans.command("Остановить формирования")
def _units_stop(st, body):
    res = units.stop_units(st, _unit_ids(body))
    return {"ok": True, "units": res}


@app.post("/api/units/stop")
async def units_stop(req: Request) -> Any:
    try:
        body = await _json_body(req)
        return _queue_command("_units_stop", body)
    except Exception as e:
        return _fail(e)


@app.post("/api/units/rename")
async def units_rename(req: Request) -> Any:
    body = await req.json()
    try:
        st = game.require_state()
        uid = str(body.get("unit_id") or body.get("id") or "")
        name = str(body.get("name") or "").strip()[:80]
        if not name:
            raise ValueError("Пустое имя формирования")
        u = next((x for x in st.get("units", [])
                  if x.get("id") == uid and x.get("country") == st["player"]), None)
        if not u:
            raise ValueError("Формирование не найдено")
        old = u.get("name")
        u["name"] = name
        add_journal(st, f"Формирование переименовано: «{old}» → «{name}»")
        game.commit()
        return {"ok": True, "unit": u, "state": _view()}
    except Exception as e:
        return _fail(e)


@plans.command("Оснащение")
def _units_equipment_add(st, body):
    unit = production.add_equipment(
        st, st["player"], str(body.get("unit_id") or body.get("id") or ""),
        str(body.get("recipe") or body.get("kind") or ""),
        str(body.get("model") or ""), body.get("quantity", 1),
    )
    return {"ok": True, "unit": unit}


@app.post("/api/units/equipment/add")
async def units_equipment_add(req: Request) -> Any:
    try:
        body = await _json_body(req)
        return _queue_command("_units_equipment_add", body)
    except Exception as e:
        return _fail(e)


@plans.command("Снятие оснащения")
def _units_equipment_remove(st, body):
    unit = production.remove_equipment(
        st, st["player"], str(body.get("unit_id") or body.get("id") or ""),
        str(body.get("recipe") or body.get("kind") or ""),
        str(body.get("model") or ""), body.get("quantity", 1),
    )
    return {"ok": True, "unit": unit}


@app.post("/api/units/equipment/remove")
async def units_equipment_remove(req: Request) -> Any:
    try:
        body = await _json_body(req)
        return _queue_command("_units_equipment_remove", body)
    except Exception as e:
        return _fail(e)


# ---------------------------------------------------------------------------
# World data (countries, regions, market)
# ---------------------------------------------------------------------------
@app.get("/api/world/countries")
def world_countries() -> dict:
    st = game.state()
    player = st["player"] if st else None
    rows = world.dossiers()
    if st and player:
        rels = st["countries"][player].get("relations", {})
        for row in rows:
            if row["cc"] == player:
                row["relation"] = None
                row["relation_label"] = "Ваша страна"
            else:
                v = float(rels.get(row["cc"], 50.0))
                row["relation"] = round(v, 1)
                row["relation_label"] = diplomacy.relation_label(v)
    return {"ok": True, "countries": rows, "count": len(rows)}


@app.get("/api/world/countries/{cc}")
def world_country(cc: str) -> Any:
    cc = cc.upper()
    if cc not in world.countries:
        return JSONResponse({"ok": False, "error": "Страна не найдена"}, status_code=404)
    st = game.state()
    if st and cc in st.get("countries", {}):
        return {"ok": True, "dossier": diplomacy.country_dossier(st, cc)}
    detail = world.country_detail(cc)
    return {"ok": True, "dossier": {"country": detail, **detail}}


@app.get("/api/world/regions/{cc}")
def world_regions(cc: str) -> Any:
    cc = cc.upper()
    st = game.state()
    if st and cc in st.get("countries", {}):
        rows = []
        for rid in st["countries"][cc].get("regions", []):
            r = st["regions"].get(rid)
            if r:
                rr = dict(r)
                rr["history"] = (rr.get("history") or [])[:12]
                rows.append(rr)
        return {"ok": True, "country": cc, "regions": rows, "count": len(rows)}
    zones = world.zones_by_cc.get(cc)
    if not zones:
        return JSONResponse({"ok": False, "error": "Регионы не найдены"}, status_code=404)
    rows = [{"id": f"{cc}-{zi}", "zone": zi, "country": cc, "name": world.zones[zi]["name"],
             "population": None, "area_km2": round(world.zones[zi]["area"]),
             "centroid": world.zones[zi]["centroid"], "score": world.zones[zi].get("score")}
            for zi in zones]
    return {"ok": True, "country": cc, "regions": rows, "count": len(rows)}


@app.get("/api/flags/{cc}/{variant}.svg")
def scenario_flag(cc: str, variant: str):
    from .flags import render
    svg = render(cc, variant)
    if not svg:
        raise HTTPException(status_code=404)
    return Response(svg, media_type="image/svg+xml", headers={"Cache-Control":"public, max-age=86400"})


@app.post("/api/world/trade")
async def set_trade(req: Request):
    import math
    try:
        body = await req.json()
        st = game.require_state()
        resource = st["countries"][st["player"]]["resources"][body["key"]]
        mode = body["mode"]
        amount = float(body.get("amount", 0))
        if mode not in ("auto","import","export","stop") or not math.isfinite(amount) or not 0 <= amount <= 1e6:
            raise ValueError("Некорректный режим или объём торговли")
        if mode in ("import","export") and amount < 0.00001:
            raise ValueError("Укажите положительный объём")
        resource["order"] = dict(mode=mode, amount=amount if mode in ("import","export") else 0)
        game.commit()
        return {"ok": True}
    except Exception as e:
        return _fail(e)


@app.get("/api/world/market")
def world_market() -> Any:
    st = game.state()
    if not st:
        rows = []
        for key, m in world.resource_cfg.get("resources", {}).items():
            rows.append({"key": key, "name": m.get("name", key), "unit": m.get("unit", "ед."),
                         "price": m.get("price", 100.0), "base_price": m.get("price", 100.0)})
        return {"ok": True, "market": rows, "resources": {}}
    cc = st["player"]
    res = st["countries"][cc].get("resources", {})
    rows = []
    for key, m in st.get("market", {}).items():
        r = res.get(key, {})
        price = float(m.get("price", 0.0))
        base = float(m.get("base_price") or price or 1.0)
        rows.append({
            "key": key, "name": m.get("name", key), "unit": m.get("unit", "ед."),
            "price": round(price, 2), "base_price": round(base, 2),
            "local_price": economy.resource_price_local(st, st["countries"][cc], key),
            "change_pct": round((price / base - 1.0) * 100.0, 2) if base else 0.0,
            "change_30d": round(float(m.get("change_30d", 0.0) or 0.0), 2),
            "supply": m.get("supply"), "demand": m.get("demand"),
            "stock": r.get("stock"), "production": r.get("production"), "consumption": r.get("consumption"),
            "import": r.get("import"), "export": r.get("export"),
            "trade_value": round(float(r.get("trade_value", 0.0) or 0.0), 3),
            "history": (m.get("history") or [])[-30:],
        })
    cs = st["countries"][cc]
    return {"ok": True, "date": st["date"], "country": cc, "market": rows, "resources": res,
            "resource_trade_daily": round(float(cs.get("resource_trade_daily", 0.0) or 0.0), 4),
            "resource_trade_total": round(float(cs.get("resource_trade_total", 0.0) or 0.0), 2),
            "trade_balance": {c: diplomacy.trade_balance(st, cc, c)
                              for c in ("US", "CN", "FR", "DE", "GB", "RU") if c in st["countries"] and c != cc}}


# ---------------------------------------------------------------------------
# Diplomacy, chats, agreements
# ---------------------------------------------------------------------------
@app.get("/api/chats")
def list_chats() -> Any:
    try:
        st = game.require_state()
        chats = diplomacy.list_chats(st, st["player"])
        return {"ok": True, "chats": chats,
                "names": {cc: cs["name"] for cc, cs in st["countries"].items()},
                "flags": {cc: cs.get("iso", cc) for cc, cs in st["countries"].items()}}
    except Exception as e:
        return _fail(e)


@app.post("/api/chats/create")
async def chat_create(req: Request) -> Any:
    body = await req.json()
    try:
        st = game.require_state()
        parts = body.get("participants") or []
        if isinstance(parts, str):
            parts = [parts]
        parts = [str(p).upper() for p in parts]
        chat = diplomacy.create_chat(st, parts, body.get("title", ""), body.get("kind", "auto"))
        game.commit()
        return {"ok": True, "chat": chat, "state": _view()}
    except Exception as e:
        return _fail(e)


@app.get("/api/chats/{chat_id}")
async def chat_get(chat_id: str) -> Any:
    try:
        st = game.require_state()
        chat = diplomacy.get_chat(st, chat_id)
        if st["player"] not in chat.get("participants", []):
            raise ValueError("Нет доступа к этому чату")
        out = copy.deepcopy(chat)
        out["participant_names"] = {cc: st["countries"][cc]["name"] for cc in chat["participants"] if cc in st["countries"]}
        return {"ok": True, "chat": out}
    except Exception as e:
        return _fail(e)


@app.post("/api/chats/{chat_id}/message")
async def chat_message(chat_id: str, req: Request) -> Any:
    body = await req.json()
    try:
        st = game.require_state()
        res = diplomacy.post_player_message(st, chat_id, str(body.get("text", "")))
        game.commit()
        return {"ok": True, "message": res, "state": _view()}
    except Exception as e:
        return _fail(e)


@app.post("/api/chats/{chat_id}/reply")
async def chat_reply(chat_id: str, req: Request):
    """Generate a country reply from the local model; streams NDJSON events."""
    body = await req.json()
    responder = str(body.get("responder") or "").upper()

    async def gen():
        try:
            st = game.require_state()
            chat = diplomacy.get_chat(st, chat_id)
            nonlocal responder
            if not responder:
                others = [c for c in chat["participants"] if c != st["player"]]
                responder = others[0] if others else ""
            if not responder:
                yield json.dumps({"type": "error", "error": "Нет страны-собеседника"}, ensure_ascii=False) + "\n"
                return
            req_id = body.get("request_id")
            if req_id is not None and not isinstance(req_id, str):
                req_id = None
            async for ev in ai_service.diplomat_reply(ai, st, chat_id, responder,
                                                       stream=bool(body.get("stream", False)),
                                                       model=body.get("model"),
                                                       priority=int(body.get("priority", 2)),
                                                       request_id=req_id):
                yield json.dumps(ev, ensure_ascii=False) + "\n"
            with game.lock:
                game.commit()
        except Exception as e:
            yield json.dumps({"type": "error", "error": str(e)}, ensure_ascii=False) + "\n"

    return StreamingResponse(gen(), media_type="application/x-ndjson")


@plans.command("Ответ партнёру")
def _chat_proposal(st, body, chat_id, message_id):
    chat = diplomacy.get_chat(st, chat_id)
    if st["player"] not in chat.get("participants", []):
        raise ValueError("Нет доступа к этому чату")
    msg = next((m for m in chat.get("messages", []) if m.get("id") == message_id), None)
    if not msg or not msg.get("proposal"):
        raise ValueError("Предложение не найдено")
    prop = msg["proposal"]
    if prop.get("status") != "proposed":
        raise ValueError("Предложение уже обработано")
    accept = bool(body.get("accept", True))
    if accept and prop.get("proposed_by") == st["player"]:
        raise ValueError("Ваше предложение должно быть принято партнёром после его ответа")
    agreement = diplomacy.confirm_agreement(st, chat_id, message_id, accept=accept)
    return {"ok": True, "accepted": accept, "agreement": agreement}


@app.post("/api/chats/{chat_id}/proposal/{message_id}")
async def chat_proposal(chat_id: str, message_id: str, req: Request) -> Any:
    try:
        body = await _json_body(req)
        return _queue_command("_chat_proposal", body, chat_id=chat_id, message_id=message_id)
    except Exception as e:
        return _fail(e)


@app.get("/api/agreements")
def list_agreements(status: str | None = None) -> Any:
    try:
        st = game.require_state()
        cc = st["player"]
        items = [a for a in st.get("agreements", []) if cc in a.get("parties", [])]
        if status:
            items = [a for a in items if a.get("status") == status]
        items.sort(key=lambda a: (a.get("status") != "active", -a.get("signed_day", 0)))
        return {"ok": True, "agreements": items,
                "names": {c: st["countries"][c]["name"] for c in st["countries"]}}
    except Exception as e:
        return _fail(e)


@plans.command("Расторжение договора")
def _agreement_terminate(st, body, agreement_id):
    ag = diplomacy.terminate_agreement(st, agreement_id, str(body.get("reason") or "расторгнуто по инициативе игрока"))
    return {"ok": True, "agreement": ag}


@app.post("/api/agreements/{agreement_id}/terminate")
async def agreement_terminate(agreement_id: str, req: Request) -> Any:
    try:
        body = await _json_body(req)
        return _queue_command("_agreement_terminate", body, agreement_id=agreement_id)
    except Exception as e:
        return _fail(e)


# ---------------------------------------------------------------------------
# Advisor (isolated memory) and AI game-master events
# ---------------------------------------------------------------------------
@app.get("/api/advisor")
@app.get("/api/ai/advisor")
def get_advisor() -> Any:
    try:
        st = game.require_state()
        return {"ok": True, "advisor": st.get("advisor", {"messages": []}), "isolated": True}
    except Exception as e:
        return _fail(e)


@app.delete("/api/advisor")
@app.delete("/api/ai/advisor")
async def clear_advisor() -> Any:
    try:
        st = game.require_state()
        st["advisor"] = {"messages": []}
        game.commit()
        return {"ok": True, "advisor": st["advisor"]}
    except Exception as e:
        return _fail(e)


def _advisor_pair(messages, body):
    index = body.get("index")
    if (type(index) is not int or not 0 <= index < len(messages)
            or messages[index]["role"] != "user" or messages[index]["text"] != body.get("original")):
        raise ValueError("Переписка изменилась. Откройте советника заново.")
    end = index + 1
    if end < len(messages) and messages[end]["role"] == "assistant":
        end += 1
    return index, end


@app.post("/api/advisor/message")
async def remove_advisor_question(req: Request):
    body = await req.json()
    try:
        with game.lock:
            messages = game.require_state()["advisor"]["messages"]
            start, end = _advisor_pair(messages, body)
            del messages[start:end]
            game.commit()
        return {"ok": True}
    except Exception as e:
        return _fail(e)


async def _advisor_stream(body: dict):
    async def gen():
        try:
            st = game.require_state()
            question = str(body.get("question") or "")
            if not question.strip():
                yield json.dumps({"type": "error", "error": "Пустой вопрос"}, ensure_ascii=False) + "\n"
                return
            req_id = body.get("request_id")
            if req_id is not None and not isinstance(req_id, str):
                req_id = None
            # Keep the conversation unchanged until the reply is complete.
            history = list(st.get("advisor", {}).get("messages", []))
            start = end = len(history)
            if body.get("mode") in ("retry", "edit"):
                start, end = _advisor_pair(history, body)
                if body["mode"] == "retry":
                    question = history[start]["text"]
            draft = {**st, "advisor": {"messages": history[:start]}}
            async for ev in ai_service.advisor_reply(ai, draft, question,
                                                     stream=bool(body.get("stream", False)),
                                                     model=body.get("model"),
                                                     request_id=req_id):
                if ev["type"] in ("done", "cancelled"):
                    with game.lock:
                        if game.require_state() is not st or st.get("advisor", {}).get("messages", []) != history:
                            raise ValueError("Игра или переписка изменилась. Повторите запрос.")
                        pair = draft["advisor"]["messages"][-2:]
                        st["advisor"] = {"messages": (history[:start] + pair + history[end:])[-120:]}
                        game.commit()
                yield json.dumps(ev, ensure_ascii=False) + "\n"
        except Exception as e:
            yield json.dumps({"type": "error", "error": str(e)}, ensure_ascii=False) + "\n"

    return StreamingResponse(gen(), media_type="application/x-ndjson")


@app.post("/api/ai/advisor")
async def advisor(req: Request):
    return await _advisor_stream(await req.json())


@app.post("/api/advisor/ask")
async def advisor_ask(req: Request):
    return await _advisor_stream(await req.json())


@app.post("/api/ai/event")
async def ai_event(req: Request) -> Any:
    body = await req.json()
    try:
        st = game.require_state()
        req_id = body.get("request_id")
        if req_id is not None and not isinstance(req_id, str):
            req_id = None
        try:
            prio = int(body.get("priority", 4))
        except Exception:
            prio = 4
        if prio not in (4, 5):
            prio = 4
        ev = await ai_service.generate_ai_event(ai, st, body.get("cc"),
                                                priority=prio,
                                                request_id=req_id)
        if ev:
            # generate_ai_event already validated and applied the event via engine.
            game.commit()
            return {"ok": True, "event": ev, "state": _view()}
        return {"ok": False, "error": "Модель не предложила событие"}
    except Exception as e:
        return _fail(e)


@plans.command("Решение по событию")
def _decision(st, body, event_id):
    return {"decision": events.resolve_event_decision(st, event_id, **body)}


def _queue_decision(event_id, **body):
    if any(item["action"].get("params", {}).get("event_id") == event_id for item in game.require_state().get("plans", [])):
        raise ValueError("Ответ уже в очереди")
    return _queue_command("_decision", body, event_id=event_id)


@app.post("/api/events/{event_id}/decision")
async def event_decision(event_id: str, req: Request) -> Any:
    try:
        body = await _json_body(req)
        choice_id = body.get("choice_id")
        custom_text = body.get("custom_text")
        if choice_id is not None and not isinstance(choice_id, str):
            raise ValueError("choice_id: ожидается строка")
        if custom_text is not None and not isinstance(custom_text, str):
            raise ValueError("custom_text: ожидается строка")
        if bool(choice_id) == bool(custom_text):
            raise ValueError("Укажите один вариант: choice_id или custom_text")
        if custom_text is None:
            with game.lock:
                st = game.require_state()
                return _queue_decision(event_id, choice_id=choice_id)

        with game.lock:
            st = game.require_state()
            event = next((e for e in st.get("events", []) if e.get("id") == event_id), None)
            if not event:
                raise ValueError("Событие не найдено")
            if event.get("decision_status") != "pending":
                raise ValueError("По этому событию уже принято решение или оно не требует решения")
            state_copy = copy.deepcopy(st)
            event_copy = copy.deepcopy(event)
            expected_revision = game.revision
            expected_day = int(st["day"])
            expected_save = game.save_id
        request_id = body.get("request_id")
        if request_id is not None and not isinstance(request_id, str):
            raise ValueError("request_id: ожидается строка")
        result = await ai_service.evaluate_custom_event_response(
            ai, state_copy, event_copy, custom_text.strip(), request_id=request_id)
        with game.lock:
            st = game.require_state()
            if game.revision != expected_revision or game.save_id != expected_save or int(st["day"]) != expected_day:
                raise ValueError("Игра изменилась во время оценки ответа. Повторите решение.")
            return _queue_decision(event_id, custom_text=custom_text, custom_result=result)
    except Exception as e:
        return _fail(e)


# ---------------------------------------------------------------------------
# News, journal, events
# ---------------------------------------------------------------------------
@app.get("/api/news")
def get_news(category: str | None = None, q: str | None = None, limit: int = 120) -> Any:
    try:
        st = game.require_state()
        items = st.get("news", [])
        if category and category not in ("all", "Все"):
            items = [n for n in items if n.get("category") == category]
        if q:
            ql = q.lower().strip()
            items = [n for n in items if ql in (n.get("title", "") + " " + n.get("text", "")).lower()]
        return {"ok": True, "news": items[: max(1, min(400, limit))], "total": len(items)}
    except Exception as e:
        return _fail(e)


@app.get("/api/journal")
def get_journal(kind: str | None = None, q: str | None = None, limit: int = 150) -> Any:
    try:
        st = game.require_state()
        items = st.get("journal", [])
        if kind and kind not in ("all",):
            items = [j for j in items if j.get("kind") == kind]
        if q:
            ql = q.lower().strip()
            items = [j for j in items if ql in str(j.get("text", "")).lower()]
        return {"ok": True, "journal": items[: max(1, min(400, limit))], "total": len(items)}
    except Exception as e:
        return _fail(e)


@app.get("/api/events")
def get_events(limit: int = 80) -> Any:
    try:
        st = game.require_state()
        return {"ok": True, "events": st.get("events", [])[: max(1, min(300, limit))]}
    except Exception as e:
        return _fail(e)


# ---------------------------------------------------------------------------
# Authoritative validated free-form actions
# ---------------------------------------------------------------------------
@app.get("/api/actions/capabilities")
def action_capabilities() -> Any:
    try:
        st = game.require_state()
        return {"ok": True, **ai_actions.list_action_capabilities(st)}
    except Exception as e:
        return _fail(e)


@app.post("/api/actions/parse")
async def action_parse(req: Request) -> Any:
    """Text -> structured actions (rules + optional local model). Dry-run only."""
    body = await req.json()
    try:
        st = game.require_state()
        use_ai = body.get("use_ai", True)
        req_id = body.get("request_id")
        if req_id is not None and not isinstance(req_id, str):
            req_id = None
        text = str(body.get("text", ""))[:1500]
        if len(set(text.lower().strip())) < 3 or not any(c.isalpha() for c in text):
            raise ValueError("Уточните, что вы хотите изменить и где")
        if use_ai and re.search(r"независим|выдели.*республик", text, re.I) and body.get("region_ids") and ai.settings().get("ai_enabled"):
            revision = game.revision
            proposal = await ai_service.map_proposal(ai, st, text, body["region_ids"], req_id)
            if revision != game.revision:
                raise ValueError("Кампания изменилась. Повторите разбор")
            if proposal:
                return {"ok": True, "actions":[proposal], "preview":plans.preview(st,[proposal]), "parser":"ai", "revision":revision}
        special = plans.parse(text, body)
        if special:
            return {"ok": True, "actions": [special], "preview": plans.preview(st, [special]), "source": "rules", "revision": game.revision}
        revision = game.revision
        text, due = plans.constraints(st, text)
        selected = body.get("region_ids") or []
        if selected and ai_actions.find_building_type(text) and re.search(r"\b(здесь|в этих|в отмеченных|в выбранных)\b", text, re.I):
            if len(selected) != len(set(selected)) or ("трёх" in text and len(selected)!=3):
                raise ValueError("Проверьте число отмеченных регионов")
            batch = [dict(action="build", building_type=ai_actions.find_building_type(text), region=rid, count=1) for rid in selected]
            if any(rid not in st["regions"] for rid in selected):
                raise ValueError("Указан неизвестный регион")
            return {"ok": True, "actions": batch, "preview": plans.preview(st,batch), "parser":"rules", "revision": revision}
        result = await ai_service.parse_order(ai, st, text,
                                              use_ai=bool(use_ai), request_id=req_id)
        if revision != game.revision:
            raise ValueError("Кампания изменилась. Повторите разбор")
        if due > st["day"]+1:
            from .lifecycle import date_at
            result["notice"] = "Исполнение не раньше " + date_at(st, due)
        return {"ok": True, **result, "revision": revision}
    except Exception as e:
        return _fail(e)


@app.get("/api/actions/ideas")
def action_ideas(limit: int = 6) -> Any:
    try:
        st = game.require_state()
        return {"ok": True, "ideas": ai_actions.rule_ideas(st, limit)}
    except Exception as e:
        return _fail(e)


@app.post("/api/actions/ideas")
async def action_ideas_post(req: Request) -> Any:
    try:
        body: Any = {}
        try:
            body = await req.json()
        except Exception:
            pass
        if not isinstance(body, dict):
            body = {}
        st = game.require_state()
        return {"ok": True, "ideas": ai_actions.rule_ideas(st, body.get("limit", 6))}
    except Exception as e:
        return _fail(e)


@app.post("/api/actions/refine")
async def action_refine(req: Request) -> Any:
    """Improve wording of an order (never mutates state)."""
    try:
        body = await _json_body(req)
        st = game.require_state()
        req_id = body.get("request_id")
        if req_id is not None and not isinstance(req_id, str):
            req_id = None
        res = await ai_service.refine_order(ai, st, str(body.get("text", "")),
                                            use_ai=bool(body.get("use_ai", True)),
                                            request_id=req_id)
        return {"ok": True, **res}
    except Exception as e:
        return _fail(e)


@app.post("/api/actions/explain")
async def action_explain(req: Request) -> Any:
    """Estimate cost, timelines, consequences and alternatives."""
    try:
        body = await _json_body(req)
        st = game.require_state()
        actions = req_json_actions(body)
        if not actions and str(body.get("text") or "").strip():
            actions = ai_actions.rule_parse(st, str(body.get("text"))[:1500])
        if not actions:
            raise ValueError("Нет действий для объяснения")
        return {"ok": True, **ai_actions.explain_actions(st, actions)}
    except Exception as e:
        return _fail(e)


@app.post("/api/actions/split")
async def action_split(req: Request) -> Any:
    """Split a compound or multi-unit order into elementary actions."""
    try:
        body = await _json_body(req)
        st = game.require_state()
        actions = req_json_actions(body)
        if not actions and str(body.get("text") or "").strip():
            actions = ai_actions.rule_parse(st, str(body.get("text"))[:1500])
        if not actions:
            raise ValueError("Нет действий для разделения")
        out = ai_actions.split_actions(st, actions)
        pieces = out["actions"]
        return {
            "ok": True, **out,
            "preview": ai_actions.preview_actions(st, pieces),
            "text": ai_actions.format_actions(st, pieces),
        }
    except Exception as e:
        return _fail(e)


@app.get("/api/action-drafts")
def action_drafts_list() -> Any:
    try:
        st = game.require_state()
        return {"ok": True, "drafts": ai_actions.list_drafts(st)}
    except Exception as e:
        return _fail(e)


@app.post("/api/action-drafts")
async def action_drafts_save(req: Request) -> Any:
    """Create or update a draft order stored inside GameState."""
    try:
        body = await _json_body(req)
        with game.lock:
            st = game.require_state()
            draft = ai_actions.save_draft(st, body)
            game.commit()
            return {"ok": True, "draft": draft, "drafts": ai_actions.list_drafts(st),
                    "state": _view()}
    except Exception as e:
        return _fail(e)


@app.delete("/api/action-drafts/{draft_id}")
async def action_drafts_delete(draft_id: str) -> Any:
    try:
        with game.lock:
            st = game.require_state()
            removed = ai_actions.delete_draft(st, draft_id)
            game.commit()
            return {"ok": True, "removed": removed, "drafts": ai_actions.list_drafts(st),
                    "state": _view()}
    except Exception as e:
        return _fail(e)


def req_json_actions(body: dict) -> list[dict]:
    a = body.get("actions", [])
    return a if isinstance(a, list) else []


@app.post("/api/actions/preview")
async def action_preview(req: Request) -> Any:
    try:
        st = game.require_state()
        return {"ok": True, "preview": plans.preview(st, req_json_actions(await req.json()))}
    except Exception as e:
        return _fail(e)


@app.post("/api/plans/{identifier}")
def plan_change(identifier: str, body: dict = Body(...)) -> Any:
    try:
        with game.lock:
            if game.revision != body.get("revision"):
                raise ValueError("Обновите очередь решений")
            plans.change(game.require_state(), identifier, body.get("mode"))
            game.commit()
            return {"ok": True, "state": _view()}
    except ValueError as exc:
        return _fail(exc)


@app.post("/api/actions/execute")
async def action_execute(req: Request) -> Any:
    """Проверить и подтвердить пакет без исполнения на паузе."""
    body = await req.json()
    token = str(body.get("request_id") or body.get("idempotency_key") or "")
    now = time.time()
    if token:
        token = (game.revision, token)
        for k in [k for k, v in _ACTION_RECEIPTS.items() if now - v[0] > _ACTION_TTL]:
            _ACTION_RECEIPTS.pop(k, None)
        if token in _ACTION_RECEIPTS:
            cached = dict(_ACTION_RECEIPTS[token][1])
            cached["state"] = _view()
            cached["duplicate"] = True
            return cached
    try:
        with game.lock:
            st = game.require_state()
            actions = req_json_actions(body)
            if not actions:
                raise ValueError("Нет действий для выполнения")
            # Reject re-running a stale preview from a different game/day.
            if body.get("day") is not None and int(body.get("day")) != int(st["day"]):
                raise ValueError("Состояние игры изменилось — обновите предпросмотр приказа")
            if body.get("revision") and body["revision"] != game.revision:
                raise ValueError("Состояние изменилось. Повторите разбор")
            preview = plans.enqueue(st, actions, str(body.get("text", "")), body.get("replace_id"))
            game.commit()
            out = {"ok": True, "results": [], "preview": preview, "state": _view()}
        if token:
            _ACTION_RECEIPTS[token] = (now, {k:v for k,v in out.items() if k != "state"})
        return out
    except Exception as e:
        return _fail(e)


# ---------------------------------------------------------------------------
# Static frontend — allowlist only, mounted last
# ---------------------------------------------------------------------------
@app.get("/")
def root() -> FileResponse:
    return FileResponse(ROOT / "index.html")


@app.get("/favicon.ico")
def favicon() -> Response:
    return Response(status_code=204)


for _dir_name in ("photos", "src"):
    _dir = ROOT / _dir_name
    if _dir.is_dir():
        app.mount(f"/{_dir_name}", StaticFiles(directory=str(_dir), html=False), name=_dir_name)


@app.get("/{filename}")
def root_asset(filename: str) -> Response:
    if filename in _ROOT_ASSETS and (ROOT / filename).is_file():
        return FileResponse(ROOT / filename)
    raise HTTPException(404, "Not found")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PORT", "3000")))
