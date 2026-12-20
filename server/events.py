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

CATEGORIES = ("Мир", "Экономика", "Политика", "Дипломатия", "Технологии", "Общество", "Кризис", "Экология", "Транспорт")
EVENTS_PER_ADVANCE_MIN = 8
EVENTS_PER_ADVANCE_MAX = 12
MIN_REALISM_SCORE = 55
DECISION_EFFECT_BOUNDS = {
    "growth": (-0.6, 0.6), "inflation": (-0.6, 0.6), "stability": (-2.0, 2.0),
    "life": (-0.5, 0.5), "support": (-1.5, 1.5), "unemployment": (-0.6, 0.6),
}


def advance_event_count(state: dict, days: int) -> int:
    """Choose a stable 8–12 headline count for this time-advance operation."""
    seed = int(state.get("rng_seed", 0) or 0) + int(state.get("day", 0)) + int(days)
    return EVENTS_PER_ADVANCE_MIN + seed % (
        EVENTS_PER_ADVANCE_MAX - EVENTS_PER_ADVANCE_MIN + 1
    )


def _clean_choices(raw: Any) -> list[dict]:
    if not isinstance(raw, list):
        return []
    choices: list[dict] = []
    for i, item in enumerate(raw[:3]):
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()[:90]
        if not title:
            continue
        effects: dict[str, float] = {}
        raw_effects = item.get("effects")
        if isinstance(raw_effects, dict):
            for key, (lo, hi) in DECISION_EFFECT_BOUNDS.items():
                if key in raw_effects:
                    effects[key] = _num(raw_effects[key], 0.0, lo, hi)
        choices.append({
            "id": f"choice-{i + 1}",
            "title": title,
            "description": str(item.get("description") or title).strip()[:240],
            "effects": effects,
            "relation_delta": _num(item.get("relation_delta"), 0.0, -3.0, 3.0),
            "duration": int(_num(item.get("duration"), 60.0, 14.0, 180.0)),
        })
    return choices if len(choices) >= 2 else []


def _default_choices(category: str) -> list[dict]:
    if category in ("Экономика", "Транспорт", "Технологии"):
        raw = [
            {"title": "Поддержать адресную программу", "description": "Смягчить последствия и поддержать занятость.", "effects": {"support": 0.35, "growth": 0.12, "inflation": 0.08}},
            {"title": "Ограничиться наблюдением", "description": "Не создавать новых расходов, дождаться данных.", "effects": {"stability": 0.15}},
            {"title": "Ускорить структурные реформы", "description": "Сделать ставку на долгосрочную эффективность.", "effects": {"growth": 0.22, "support": -0.15, "stability": -0.15}},
        ]
    elif category == "Дипломатия":
        raw = [
            {"title": "Предложить консультации", "description": "Снизить напряжённость через дипломатические каналы.", "effects": {"stability": 0.15}, "relation_delta": 0.8},
            {"title": "Согласовать совместную декларацию", "description": "Публично поддержать сотрудничество.", "effects": {"support": 0.2}, "relation_delta": 1.4},
            {"title": "Сохранить нейтралитет", "description": "Не менять внешнеполитический курс.", "effects": {"stability": 0.1}},
        ]
    else:
        raw = [
            {"title": "Направить профильную комиссию", "description": "Собрать данные до принятия широких мер.", "effects": {"stability": 0.25}},
            {"title": "Запустить ограниченную программу помощи", "description": "Оказать адресную поддержку затронутым группам.", "effects": {"support": 0.3, "life": 0.08, "growth": 0.08}},
            {"title": "Сосредоточиться на долгосрочной устойчивости", "description": "Направить ресурсы на профилактику подобных проблем.", "effects": {"growth": 0.12, "support": -0.1}},
        ]
    return _clean_choices(raw)


def _title_similarity(a: str, b: str) -> float:
    words_a = {w for w in a.lower().split() if len(w) > 3}
    words_b = {w for w in b.lower().split() if len(w) > 3}
    if not words_a or not words_b:
        return 0.0
    return len(words_a & words_b) / max(1, len(words_a | words_b))


def _max_importance(days: int) -> int:
    if days <= 3:
        return 2
    if days <= 14:
        return 3
    if days <= 90:
        return 4
    return 5


def fallback_advance_events(state: dict, days: int, count: int | None = None) -> list[dict]:
    """Create grounded, low-impact headlines if the local model is disabled or unavailable."""
    count = count or advance_event_count(state, days)
    player = state["player"]
    player_state = state["countries"][player]
    foreigners = sorted(
        (cc for cc in state["countries"] if cc != player),
        key=lambda cc: float(state["countries"][cc].get("gdp_usd", 0.0) or 0.0),
        reverse=True,
    )
    if not foreigners:
        foreigners = [player]
    seed = int(state.get("rng_seed", 0) or 0) + int(state.get("day", 0)) * 7919 + int(days)
    recent = {str(e.get("title", "")) for e in state.get("events", [])[:40] if isinstance(e, dict)}
    local_items = [
        ("Экономика", "Комитет обсудил меры по сдерживанию роста цен", "Экономический комитет запросил свежие данные о стоимости базовых товаров и логистике.", {"inflation": 0.04}),
        ("Политика", "Правительство готовит отчёт о региональных расходах", "Ведомства сверяют исполнение инфраструктурных и социальных программ.", {"support": 0.05}),
        ("Общество", "Профсоюзы и работодатели начали консультации", "Стороны обсуждают условия занятости и подготовку специалистов.", {"unemployment": -0.03}),
        ("Транспорт", "Регионы согласуют график ремонта магистралей", "Планирование работ может временно повлиять на перевозки и сроки поставок.", {"growth": 0.03}),
        ("Технологии", "Университеты расширяют прикладные исследования", "Исследовательские центры ищут партнёров для проектов с промышленными предприятиями.", {"growth": 0.04}),
        ("Общество", "Муниципалитеты оценивают нагрузку на городские службы", "Местные власти анализируют потребность в медицине, жилье и общественном транспорте.", {"life": 0.03}),
        ("Экономика", "Компании пересматривают планы закупок", "Предприятия уточняют объёмы заказов с учётом цен на материалы и текущего спроса.", {"growth": 0.04}),
        ("Политика", "Парламентские фракции начали консультации по бюджету", "Обсуждение затрагивает приоритеты расходов и ожидаемые доходы государства.", {"stability": 0.05}),
    ]
    international_items = [
        ("Дипломатия", "Правительство {country} предложило переговоры о торговых правилах", "Инициатива может повлиять на региональные цепочки поставок; детали соглашения ещё обсуждаются.", {"relation_all": 0.0}),
        ("Экономика", "В {country} объявили о пересмотре промышленной стратегии", "План правительства делает акцент на инвестициях, занятости и устойчивости поставок.", {"growth": -0.05}),
        ("Дипломатия", "Страны региона обсуждают совместный инфраструктурный акт", "Делегации рассматривают общие стандарты и финансирование трансграничных проектов.", {"relation_all": 0.0}),
        ("Кризис", "Переговоры между {country} и соседями осложнились", "Разногласия усилили дипломатическую активность; подтверждённых изменений границ нет.", {"stability": -0.08}),
        ("Политика", "Коалиция в {country} согласовала пакет государственных реформ", "Стороны договорились о процедуре рассмотрения, но подробности реализации ещё предстоит утвердить.", {"stability": 0.05}),
        ("Экономика", "Крупные рынки обсуждают новые правила экспорта", "Компании оценивают возможные изменения сроков поставок и издержек.", {"inflation": 0.04}),
        ("Дипломатия", "Международные посредники предложили площадку для диалога", "Несколько государств выразили готовность продолжить консультации по вопросам региональной безопасности.", {"relation_all": 0.0}),
        ("Кризис", "Рост военной напряжённости вызвал срочные консультации", "Стороны усилили контакты через дипломатические каналы; сообщения о боевых действиях не подтверждены.", {"stability": -0.05}),
    ]
    events: list[dict] = []
    local_count = min(count, max(3, round(count * 0.3)))
    scale = min(1.0, max(0.1, math.sqrt(max(1, days) / 90.0)))
    max_importance = _max_importance(days)
    for i in range(count):
        is_local = i < local_count
        if is_local:
            category, title, description, effects = local_items[(seed + i * 3) % len(local_items)]
            title = f"{player_state['name']}: {title[0].lower() + title[1:]}"
            cc = player
            importance = 1 if days <= 3 else 2
        else:
            cc = foreigners[(seed + i * 5) % len(foreigners)]
            category, title_tpl, description_tpl, effects = international_items[(seed + i * 7) % len(international_items)]
            country_name = state["countries"][cc].get("name", cc)
            title = title_tpl.format(country=country_name)
            description = description_tpl.format(country=country_name)
            importance = min(max_importance, 2 if days <= 14 else 3 + (1 if days > 90 and i % 4 == 0 else 0))
        attempts = 0
        base_title = title
        while title in recent and attempts < 8:
            attempts += 1
            if is_local:
                category, title, description, effects = local_items[(seed + i * 3 + attempts) % len(local_items)]
                title = f"{player_state['name']}: {title[0].lower() + title[1:]}"
            else:
                cc = foreigners[(seed + i * 5 + attempts) % len(foreigners)]
                category, title_tpl, description_tpl, effects = international_items[(seed + i * 7 + attempts) % len(international_items)]
                country_name = state["countries"][cc].get("name", cc)
                title = title_tpl.format(country=country_name)
                description = description_tpl.format(country=country_name)
        recent.add(title)
        effectful = i == 0 or (not is_local and days > 14 and i == local_count)
        cleaned_effects = {
            key: round(value * scale, 3)
            for key, value in effects.items()
            if value and effectful
        }
        choices = _default_choices(category) if is_local and i < min(2, local_count) else []
        events.append({
            "country": cc,
            "title": title or base_title,
            "description": description,
            "category": category,
            "importance": importance,
            "duration": max(30, min(180, int(max(30, days) * 1.5))),
            **cleaned_effects,
            "realism_score": 82,
            "realism_note": "Сформировано по текущим показателям симуляции; фактическая новость не проверялась.",
            "choices": choices,
            "_source": "auto",
        })
    return events


def prepare_advance_batch(state: dict, raw_events: Any, days: int, count: int | None = None) -> tuple[list[dict], dict]:
    """Score, constrain and fill a model-generated batch without trusting model output."""
    count = count or advance_event_count(state, days)
    if isinstance(raw_events, dict):
        raw_events = raw_events.get("events")
    if not isinstance(raw_events, list):
        raw_events = []
    player = state["player"]
    allowed = set(state.get("countries", {}))
    recent = [str(e.get("title", "")) for e in state.get("events", [])[:40] if isinstance(e, dict)]
    seen: set[str] = set()
    accepted: list[dict] = []
    impactful = 0
    max_importance = _max_importance(days)
    effect_scale = min(1.0, max(0.12, math.sqrt(max(1, days) / 90.0)))
    rejected = 0

    for item in raw_events:
        if len(accepted) >= count:
            break
        if not isinstance(item, dict):
            rejected += 1
            continue
        cc = str(item.get("country") or "").upper()
        title = str(item.get("title") or "").strip()[:140]
        description = str(item.get("description") or item.get("text") or "").strip()[:800]
        if cc not in allowed or not title or len(description) < 24:
            rejected += 1
            continue
        score = int(_num(item.get("realism_score", item.get("plausibility_score")), 0.0, 0.0, 100.0))
        if any(_title_similarity(title, old) >= 0.65 for old in recent + list(seen)):
            score -= 30
        if len(title) < 12:
            score -= 10
        if score < MIN_REALISM_SCORE:
            rejected += 1
            continue
        seen.add(title)
        recent.append(title)
        importance = int(_num(item.get("importance"), 1.0, 1.0, float(max_importance)))
        if cc != player:
            floor = 2 if days <= 14 else (4 if days > 90 else 3)
            importance = max(importance, min(max_importance, floor))
        effects: dict[str, float] = {}
        if importance >= 2 and impactful < 3 and isinstance(item.get("effects"), dict):
            bounds = {
                "growth": (-2.0, 2.0), "inflation": (-2.0, 3.0), "stability": (-8.0, 8.0),
                "life": (-5.0, 5.0), "support": (-5.0, 5.0), "unemployment": (-5.0, 5.0),
            }
            for key, (lo, hi) in bounds.items():
                if key in item["effects"]:
                    value = _num(item["effects"][key], 0.0, lo, hi) * effect_scale
                    if abs(value) > 0.001:
                        effects[key] = round(value, 3)
            if effects:
                impactful += 1
        category = item.get("category") if item.get("category") in CATEGORIES else "Мир"
        choices = _clean_choices(item.get("choices")) if cc == player else []
        accepted.append({
            "country": cc,
            "title": title,
            "description": description,
            "category": category,
            "importance": importance,
            "duration": int(_num(item.get("duration"), min(180, max(30, days)), 7.0, 365.0)),
            **effects,
            "realism_score": score,
            "realism_note": str(item.get("realism_note") or "")[:240],
            "choices": choices,
            "_source": "ai_batch",
        })

    min_player_events = min(3, max(2, count // 4))
    player_events = sum(1 for e in accepted if e["country"] == player)
    fallback = fallback_advance_events(state, days, count)
    fallback_local = [e for e in fallback if e["country"] == player]
    fallback_foreign = [e for e in fallback if e["country"] != player]
    while len(accepted) < count:
        local_needed = player_events < min_player_events
        pool = fallback_local if local_needed else fallback_foreign + fallback_local
        candidate = next((e for e in pool if e["title"] not in seen), None)
        if candidate is None:
            candidate = fallback[(len(accepted) + rejected) % len(fallback)]
        accepted.append(candidate)
        seen.add(candidate["title"])
        if candidate["country"] == player:
            player_events += 1

    if player_events < min_player_events:
        for i, candidate in enumerate(fallback_local):
            if player_events >= min_player_events:
                break
            replace_at = next((j for j in range(len(accepted) - 1, -1, -1)
                               if accepted[j]["country"] != player), None)
            if replace_at is None:
                break
            accepted[replace_at] = candidate
            player_events += 1
    if not any(e.get("choices") for e in accepted if e["country"] == player):
        local = next((e for e in accepted if e["country"] == player), None)
        if local:
            local["choices"] = _default_choices(local["category"])

    model_count = sum(e.get("_source") == "ai_batch" for e in accepted)
    return accepted[:count], {
        "target": count,
        "accepted_by_model": model_count,
        "rejected": rejected,
        "minimum_realism_score": MIN_REALISM_SCORE,
        "source": "ai" if any(e.get("_source") == "ai_batch" for e in accepted) else "curated",
    }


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
    choices = _clean_choices(ev.get("choices"))
    realism_score = None
    if ev.get("realism_score") is not None or ev.get("plausibility_score") is not None:
        realism_score = int(_num(ev.get("realism_score", ev.get("plausibility_score")), 0.0, 0.0, 100.0))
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
        "choices": choices,
        "decision_status": "pending" if choices else "none",
    }
    if realism_score is not None:
        event["realism_score"] = realism_score
        event["realism_note"] = str(ev.get("realism_note") or "")[:240]
    state.setdefault("events", []).insert(0, event)
    if len(state["events"]) > 300:
        state["events"] = state["events"][:300]
    news = add_news(state, title, description, category, importance, cc, lon, lat)
    news["event_id"] = event["id"]
    if realism_score is not None:
        news["realism_score"] = realism_score
    news["has_choices"] = bool(choices)
    if cc == state["player"]:
        add_journal(state, f"Событие: {title}", kind="event")
    return event


def resolve_event_decision(state: dict, event_id: str, *, choice_id: str | None = None,
                           custom_text: str | None = None, custom_result: dict | None = None) -> dict:
    """Apply a bounded player response to an event and persist its resolution."""
    event = next((e for e in state.get("events", []) if isinstance(e, dict) and e.get("id") == event_id), None)
    if not event:
        raise ValueError("Событие не найдено")
    if event.get("decision_status") != "pending":
        raise ValueError("По этому событию уже принято решение или оно не требует решения")
    option = next((c for c in event.get("choices", []) if c.get("id") == choice_id), None) if choice_id else None
    if custom_text is not None:
        if not isinstance(custom_text, str) or not custom_text.strip() or len(custom_text.strip()) > 1000:
            raise ValueError("Собственный вариант: введите текст длиной от 1 до 1000 символов")
        if not isinstance(custom_result, dict):
            raise ValueError("Не удалось оценить собственный вариант решения")
        title = "Собственный вариант"
        description = custom_text.strip()
        effects_input = custom_result.get("effects")
        relation_input = custom_result.get("relation_delta")
        assessment = int(_num(custom_result.get("assessment_score"), 0.0, 0.0, 100.0))
        assessment_note = str(custom_result.get("assessment") or "")[:300]
        if assessment < 35:
            raise ValueError("Вариант слишком неправдоподобен или не относится к событию")
        if assessment < 55:
            effects_input = {}
            relation_input = 0
    else:
        if option is None:
            raise ValueError("Выберите один из вариантов решения")
        title = option["title"]
        description = option.get("description", title)
        effects_input = option.get("effects", {})
        relation_input = option.get("relation_delta", 0.0)
        assessment = None
        assessment_note = ""

    effects: dict[str, float] = {}
    if isinstance(effects_input, dict):
        for key, (lo, hi) in DECISION_EFFECT_BOUNDS.items():
            if key in effects_input:
                val = _num(effects_input[key], 0.0, lo, hi)
                if abs(val) > 0.001:
                    effects[key] = val
    duration = int(_num(option.get("duration") if option else 60, 60.0, 14.0, 180.0))
    player = state["player"]
    if effects:
        _mods_from_event(
            state, player,
            {**effects, "duration": duration},
            f"decision:{event.get('title', 'событие')}",
        )
    relation_delta = _num(relation_input, 0.0, -3.0, 3.0)
    target = event.get("country")
    if target in state.get("countries", {}) and target != player and abs(relation_delta) > 0.001:
        from .diplomacy import change_relation
        change_relation(state, player, target, relation_delta, f"реакция на событие «{event['title']}»")

    decision = {
        "kind": "custom" if custom_text is not None else "choice",
        "title": title[:90],
        "text": description[:1000],
        "day": state["day"],
        "effects": effects,
        "relation_delta": relation_delta,
    }
    if assessment is not None:
        decision["assessment_score"] = assessment
        decision["assessment"] = assessment_note
    event["decision"] = decision
    event["decision_status"] = "resolved"
    add_journal(state, f"Решение по событию «{event['title']}»: {title}", kind="decision")
    return decision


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
