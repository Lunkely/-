"""World events: deterministic event pool, AI game-master events with validation."""
from __future__ import annotations

import math
import random
from typing import Any

from .economy import add_modifier
from .lifecycle import add_journal, add_news, date_at, date_str, next_id

# Curated event templates: (category, title, text, importance, effects)
EVENT_POOL: list[dict] = [
    {"category": "Экономика", "title": "Промышленный заказ стимулирует регионы",
     "text": "Крупные предприятия получают дополнительные заказы, растёт занятость в обрабатывающей промышленности.",
     "importance": 2, "growth": 0.25, "duration": 90},
    {"category": "Экономика", "title": "Цены на энергоносители колебания рынка",
     "text": "Мировые котировки топлива изменились на фоне новых данных о запасах.",
     "importance": 2, "growth": -0.15, "inflation": 0.3, "duration": 60},
    {"category": "Технологии", "title": "Прорыв в области материаловедения",
     "text": "Лаборатории сообщают об успешном испытании новых композитных материалов.",
     "importance": 2, "growth": 0.15, "duration": 180, "field": "growth"},
    {"category": "Общество", "title": "Волна общественных дискуссий о реформах",
     "text": "В крупных городах проходят митинги с требованиями ускорить социальные программы.",
     "importance": 2, "stability": -1.5, "duration": 45},
    {"category": "Политика", "title": "Парламент одобрил пакет инфраструктурных поправок",
     "text": "Законодатели поддержали упрощение процедур согласования для транспортных проектов.",
     "importance": 2, "growth": 0.1, "duration": 120},
    {"category": "Дипломатия", "title": "Активность международных посредников",
     "text": "Дипломаты обсуждают новые инициативы по снижению напряжённости.",
     "importance": 2, "duration": 60, "relation_all": 1.5},
    {"category": "Кризис", "title": "Финансовые рынки переживают коррекцию",
     "text": "Инвесторы сокращают рисковые позиции после публикации слабой статистики.",
     "importance": 3, "growth": -0.6, "stability": -1.0, "duration": 45},
    {"category": "Общество", "title": "Сезонная вспышка заболеваемости",
     "text": "Система здравоохранения мобилизует ресурсы для борьбы с сезонной инфекцией.",
     "importance": 2, "growth": -0.1, "life": -0.1, "duration": 30},
    {"category": "Экономика", "title": "Всплеск инвестиций в высокотехнологичный сектор",
     "text": "Венчурные фонды увеличили вложения в стартапы и научные разработки.",
     "importance": 2, "growth": 0.3, "duration": 150},
    {"category": "Экология", "title": "Климатическая конференция призывает к действиям",
     "text": "Международные организации призывают ускорить переход на чистую энергетику.",
     "importance": 2, "duration": 90},
    {"category": "Транспорт", "title": "Перебои в логистике на фоне ремонта магистралей",
     "text": "Временные ограничения движения замедляют поставки в ряде регионов.",
     "importance": 2, "growth": -0.2, "duration": 40},
    {"category": "Общество", "title": "Демографические изменения в городах",
     "text": "Внутренняя миграция усиливает нагрузку на городскую инфраструктуру.",
     "importance": 1, "duration": 120},
    {"category": "Кризис", "title": "Мировой финансовый кризис",
     "text": "Банковский сектор столкнулся с дефицитом ликвидности, кредитование экономики резко сокращается.",
     "importance": 4, "growth": -1.2, "stability": -3.0, "inflation": 0.8, "duration": 180},
    {"category": "Кризис", "title": "Крупный энергетический кризис",
     "text": "Перебои с поставками энергоносителей повышают издержки предприятий и коммунальные тарифы.",
     "importance": 4, "growth": -0.9, "inflation": 1.5, "stability": -2.0, "duration": 120},
    {"category": "Дипломатия", "title": "Резкое обострение международной обстановки",
     "text": "Дипломатические переговоры прерваны; страны пересматривают отношения и вводят взаимные ограничения.",
     "importance": 4, "stability": -2.5, "relation_all": -2.0, "duration": 120},
]

CATEGORIES = ("Мир", "Экономика", "Политика", "Дипломатия", "Технологии", "Общество", "Кризис")


def _num(value: Any, default: float, lo: float, hi: float) -> float:
    """Finite clamped float; invalid model/user values fall back to default."""
    if isinstance(value, bool):
        value = default
    try:
        num = float(value)
    except (TypeError, ValueError):
        num = default
    if not math.isfinite(num):
        num = default
    return max(lo, min(hi, num))


def _mods_from_event(state: dict, cc: str, ev: dict, source: str) -> dict:
    """Apply event effects through engine modifiers and return the applied values."""
    applied: dict[str, Any] = {}
    duration = max(7, min(730, int(_num(ev.get("duration"), 60.0, 7.0, 730.0))))
    bounds = {
        "growth": (-2.0, 2.0), "inflation": (-2.0, 3.0), "stability": (-8.0, 8.0),
        "life": (-5.0, 5.0), "support": (-5.0, 5.0), "unemployment": (-5.0, 5.0),
    }
    for key, (lo, hi) in bounds.items():
        val = _num(ev.get(key), 0.0, lo, hi)
        if abs(val) > 1e-12:
            add_modifier(state, cc, key, val, duration, source)
            applied[key] = val
    rel_all = _num(ev.get("relation_all"), 0.0, -3.0, 3.0)
    if abs(rel_all) > 1e-12:
        cs = state["countries"].get(cc)
        if isinstance(cs, dict):
            rels = cs.get("relations")
            if not isinstance(rels, dict):
                rels = {}
                cs["relations"] = rels
            for other in list(rels.keys()):
                cur = _num(rels.get(other), 50.0, 0.0, 100.0)
                rels[other] = round(max(0.0, min(100.0, cur + rel_all)), 1)
                other_cs = state["countries"].get(other)
                if isinstance(other_cs, dict):
                    other_rels = other_cs.get("relations")
                    if not isinstance(other_rels, dict):
                        other_rels = {}
                        other_cs["relations"] = other_rels
                    other_cur = _num(other_rels.get(cc), 50.0, 0.0, 100.0)
                    other_rels[cc] = round(max(0.0, min(100.0, other_cur + rel_all)), 1)
            applied["relation_all"] = rel_all
    return applied


def add_event(state: dict, cc: str, ev: dict, source: str = "world", lat: float | None = None, lon: float | None = None) -> dict:
    """Validate and apply an event (deterministic or LLM-proposed). The engine owns mutations."""
    cs = state["countries"].get(cc)
    if not cs or not isinstance(ev, dict):
        return {}
    source = str(source or "world")[:60]
    category = ev.get("category") if ev.get("category") in CATEGORIES else "Мир"
    title = (str(ev.get("title") or "Событие в мире").strip() or "Событие в мире")[:140]
    description = str(ev.get("description") or ev.get("text") or title)[:800]
    raw_imp = ev.get("importance")
    if isinstance(raw_imp, bool) or raw_imp is None:
        raw_imp = 2
    importance = max(1, min(5, int(_num(raw_imp, 2.0, 1.0, 5.0))))
    cleaned = {
        "title": title, "description": description, "category": category, "importance": importance,
        "growth": _num(ev.get("growth"), 0.0, -2.0, 2.0),
        "inflation": _num(ev.get("inflation"), 0.0, -2.0, 3.0),
        "stability": _num(ev.get("stability"), 0.0, -8.0, 8.0),
        "life": _num(ev.get("life"), 0.0, -5.0, 5.0),
        "support": _num(ev.get("support"), 0.0, -5.0, 5.0),
        "unemployment": _num(ev.get("unemployment"), 0.0, -5.0, 5.0),
        "duration": max(7, min(365, int(_num(ev.get("duration"), 60.0, 7.0, 365.0)))),
        "relation_all": _num(ev.get("relation_all"), 0.0, -3.0, 3.0),
    }
    def _coord(value: Any, lo: float, hi: float) -> float | None:
        if value is None or isinstance(value, bool):
            return None
        try:
            num = float(value)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(num) or not (lo <= num <= hi):
            return None
        return num

    lon_raw = lon if lon is not None else ev.get("lon")
    lat_raw = lat if lat is not None else ev.get("lat")
    lon_f = _coord(lon_raw, -180.0, 180.0)
    lat_f = _coord(lat_raw, -90.0, 90.0)
    if lon_f is None or lat_f is None:
        from .lifecycle import capital_coords
        from .world import world
        lon_f, lat_f = capital_coords(world, cc)
    lon, lat = round(float(lon_f), 4), round(float(lat_f), 4)
    applied = _mods_from_event(state, cc, cleaned, f"event:{title}")
    event = {
        "id": next_id(state, "ev"),
        "day": state["day"],
        "date": date_str(state),
        "date_label": date_at(state, state["day"]),
        "country": cc,
        "source": source,
        **cleaned,
        "description": description,
        "text": description,
        "effects": applied,
        "lon": lon, "lat": lat,
    }
    state.setdefault("events", []).insert(0, event)
    if len(state["events"]) > 300:
        state["events"] = state["events"][:300]
    add_news(state, title, description, category, importance, cc, lon, lat)
    if cc == state["player"]:
        add_journal(state, f"Событие: {title}", kind="event")
    return event


def maybe_random_event(state: dict, cc: str) -> dict | None:
    """Deterministic daily chance scaled by scenario settings."""
    rules = state.get("rules", {})
    day = state["day"]
    chance = 0.018 * float(rules.get("events", 1.0))
    rng = random.Random(state["rng_seed"] + day * 15485863 + sum(ord(c) for c in cc))
    if rng.random() >= chance:
        return None
    ev = dict(rng.choice(EVENT_POOL))
    # Scale effect severity by rules and avoid repeating the latest title for this country.
    recent = {e.get("title") for e in state.get("events", [])[:12] if e.get("country") == cc}
    attempts = 0
    while ev["title"] in recent and attempts < 6:
        ev = dict(rng.choice(EVENT_POOL))
        attempts += 1
    return add_event(state, cc, ev, source="world")


def events_step(state: dict) -> list[dict]:
    """Daily event hook for the player's country and a few major powers."""
    created = []
    # Player country event chance; world powers less frequently (to avoid news flood).
    cc = state["player"]
    ev = maybe_random_event(state, cc)
    if ev:
        created.append(ev)
    day = state["day"]
    if day % 3 == 0:
        rng = random.Random(state["rng_seed"] + day * 7919)
        majors = [c for c in state["countries"] if c != cc]
        if majors:
            other = rng.choice(majors)
            ev2 = maybe_random_event(state, other)
            if ev2:
                created.append(ev2)
    return created
