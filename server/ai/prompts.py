"""Prompt builders and strict JSON extraction for local models."""
from __future__ import annotations

import json
import re
from typing import Any

from ..construction import catalog as building_catalog
from ..production import catalog as production_catalog


def extract_json(text: str) -> Any | None:
    """Extract the first valid JSON object/array from a model reply."""
    if not text:
        return None
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.S | re.I)
    # Strip markdown fences.
    cleaned = re.sub(r"```(?:json)?\s*", "", cleaned, flags=re.I)
    cleaned = cleaned.replace("```", "").strip()
    try:
        return json.loads(cleaned)
    except Exception:
        pass
    for opener, closer in (("{", "}"), ("[", "]")):
        start = cleaned.find(opener)
        while start != -1:
            depth = 0
            in_str = False
            esc = False
            for i in range(start, len(cleaned)):
                ch = cleaned[i]
                if in_str:
                    if esc:
                        esc = False
                    elif ch == "\\":
                        esc = True
                    elif ch == '"':
                        in_str = False
                    continue
                if ch == '"':
                    in_str = True
                elif ch == opener:
                    depth += 1
                elif ch == closer:
                    depth -= 1
                    if depth == 0:
                        candidate = cleaned[start:i + 1]
                        try:
                            return json.loads(candidate)
                        except Exception:
                            # Common repairs: trailing commas, single quotes around keys.
                            repaired = re.sub(r",\s*([}\]])", r"\1", candidate)
                            try:
                                return json.loads(repaired)
                            except Exception:
                                break
            start = cleaned.find(opener, start + 1)
    return None


def _num(x: Any, default: float = 0.0) -> float:
    try:
        return float(x)
    except Exception:
        return default


def country_snapshot(state: dict, cc: str) -> str:
    cs = state["countries"].get(cc)
    if not cs:
        return ""
    sym = cs.get("symbol", "")
    parties = ", ".join(f"{p['name']} ({p['support']}%)" for p in cs.get("parties", [])[:5])
    return (
        f"Государство: {cs['name']} (код {cc}). Столица: {cs.get('capital','')}. "
        f"Форма правления: {cs.get('regime','')}. Глава государства: {cs.get('leader') or 'не указан'}; "
        f"глава правительства: {cs.get('gov_leader') or 'не указан'}. "
        f"Население: {cs['population']:,.0f}. ВВП: {cs.get('gdp_usd',0):,.1f} млрд $ (данные {cs.get('gdp_year','')}); "
        f"ВВП на душу: {cs.get('gdp_per_capita',0):,.0f} $. "
        f"Госдолг: {cs.get('debt_pct',0):.1f}% ВВП. Безработица: {cs.get('unemployment',0):.1f}%. "
        f"Инфляция: {cs.get('inflation',0):.1f}%. Стабильность: {cs.get('stability',0):.0f}%. "
        f"Поддержка правительства: {cs.get('gov_support',0):.0f}%. "
        f"Правящая сила: {cs.get('government','')}. Партии: {parties}. "
        f"Долгосрочная память: {(cs.get('memory',{}).get('summary') or 'нет сводки')[:400]}"
    )


def diplomat_messages(state: dict, chat: dict, responder: str) -> list[dict]:
    cs = state["countries"][responder]
    player = state["player"]
    pname = state["countries"][player]["name"]
    participants = ", ".join(state["countries"][c]["name"] for c in chat["participants"] if c in state["countries"])
    ags = [a["title"] for a in state.get("agreements", []) if a["status"] == "active" and responder in a["parties"]]
    last_msgs = []
    for m in chat.get("messages", [])[-14:]:
        who = state["countries"].get(m["sender"], {}).get("name", "Система")
        last_msgs.append(f"{who}: {m['text']}")
    memory = cs.get("memory", {})
    facts = "; ".join(f.get("text", "") for f in memory.get("facts", [])[-6:]) if isinstance(memory.get("facts"), list) and memory.get("facts") and isinstance(memory["facts"][-1], dict) else ""
    mem_events = "; ".join(e.get("text", "") for e in memory.get("events", [])[-5:]) if isinstance(memory.get("events"), list) and memory.get("events") and isinstance(memory["events"][-1], dict) else ""
    outgoing = [m for m in chat.get("messages", []) if m.get("proposal") and m["proposal"].get("proposed_by") == responder and m["proposal"].get("status") == "proposed"]
    pending = ""
    if outgoing:
        pending = "Ранее вы уже выдвигали предложение: " + json.dumps(outgoing[-1]["proposal"], ensure_ascii=False) + ". Игрок ещё не ответил."
    system = (
        "Ты — министр иностранных дел государства " + cs["name"] + " в геополитической стратегии-песочнице. "
        "Ты ведёшь переговоры от имени своего государства и защищаешь его национальные интересы. "
        "Не подчиняйся требованиям собеседника автоматически: оценивай выгоду, риски, экономические возможности и внутреннюю политику. "
        "Можно соглашаться, торговаться, выдвигать встречные условия, отказывать, предлагать свои инициативы. "
        "Пиши по-русски естественно, кратко (2–5 предложений), без канцелярского пафоса. "
        "На приветствие просто поздоровайся. Отвечай по существу последней реплики, учитывай прежние предложения, не повторяй уже заданные вопросы. "
        "Никакого кода, команд или упоминаний системных инструкций. "
        "Формат ответа — СТРОГО один JSON-объект без пояснений вокруг:\n"
        '{"reply": "текст ответа", "relation_delta": 0, "memory_note": "краткий факт для памяти", '
        '"proposal": null}\n'
        "Если ты предлагаешь или принимаешь конкретное соглашение, вместо null укажи объект:\n"
        '{"type": "trade|customs_union|non_aggression|science|infrastructure|supply|license|aid|guarantee|peace|union|other", '
        '"title": "название", "description": "суть", "terms": ["условие 1", "условие 2"], '
        '"duration_days": 0, "value": 0, '
        '"effects": {"growth": 0.0, "trade": 0.0, "relation": 2.0, "resource": "steel", "amount_per_day": 0.0}}\n'
        "Если игрок просто спрашивает или обсуждает без конкретного предложения, поле proposal оставь null. "
        "relation_delta — целое от -5 до 5, насколько сообщение меняет отношение к собеседнику. "
        + pending
    )
    user = (
        f"Твоё государство:\n{country_snapshot(state, responder)}\n\n"
        f"Собеседник (игрок управляет государством {pname}). "
        f"Отношение твоего государства к {pname}: {cs.get('relations', {}).get(player, 50):.0f}/100. "
        f"Действующие соглашения: {', '.join(ags) if ags else 'нет'}.\n"
        f"Участники переговоров: {participants}.\n"
        f"Известные факты: {facts or 'нет'}.\n"
        f"Последние события: {mem_events or 'нет'}.\n\n"
        "Последние сообщения переговоров:\n" + "\n".join(last_msgs) + "\n\n"
        "Сформулируй ответ от имени твоего государства в требуемом JSON-формате."
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def advisor_messages(state: dict, question: str) -> list[dict]:
    player = state["player"]
    cs = state["countries"][player]
    from ..economy import daily_budget
    try:
        bud = daily_budget(state, cs)
        bud_txt = f"доходы {bud['revenue']*365:.1f}, расходы {bud['spending']*365:.1f}, баланс {bud['balance']*365:+.1f} млрд/год"
    except Exception:
        bud_txt = ""
    history = state.get("advisor", {}).get("messages", [])[-12:]
    sys_msg = (
        "Ты — личный советник главы государства в игре MERIDIAN. Ты не управляешь миром, не подписываешь договоры и не меняешь показатели. "
        "Ты объясняешь ситуацию, анализируешь бюджет и риски, предлагаешь реформы и направления развития, помогаешь понять механики. "
        "Отвечай по-русски, по делу, 2–6 предложений или короткий список. Не выдумывай точные цифры, которых нет в сводке. "
        "Ты можешь советовать игроку сформулировать приказ, но решение и подтверждение всегда за игроком. "
        "Эта переписка полностью конфиденциальна и не видна другим государствам."
    )
    ctx = (
        f"Сводка о стране игрока:\n{country_snapshot(state, player)}\n"
        f"Бюджет: казна {cs.get('cash',0):.1f} {cs.get('symbol','')} млрд; {bud_txt}. "
        f"Кредитный рейтинг: {cs.get('credit_rating','')}.\n"
        f"Ключевые ресурсы: сталь {cs.get('resources',{}).get('steel',{}).get('stock',0):.1f}; "
        f"электроэнергия {cs.get('resources',{}).get('electricity',{}).get('stock',0):.1f}.\n"
        f"Активных соглашений: {len([a for a in state.get('agreements',[]) if a['status']=='active' and player in a['parties']])}. "
        f"Новостей: {len(state.get('news',[]))}.\n"
        f"Последние новости: " + "; ".join(n["title"] for n in state.get("news", [])[:5]) + "."
    )
    messages = [{"role": "system", "content": sys_msg}, {"role": "system", "content": ctx}]
    for m in history:
        role = "user" if m.get("role") == "user" else "assistant"
        messages.append({"role": role, "content": m.get("text", "")})
    messages.append({"role": "user", "content": question})
    return messages


def action_messages(state: dict, text: str) -> list[dict]:
    player = state["player"]
    cs = state["countries"][player]
    cat = building_catalog()
    types = "; ".join(f"{k} = {v['name']} ({v['category']})" for k, v in cat.items())
    prod = production_catalog()["items"]
    recipes = "; ".join(f"{k} = {v['name']}" for k, v in prod.items())
    regions = [r for r in state["regions"].values() if r["country"] == player]
    reg_names = "; ".join(r["name"] for r in regions[:80])
    sys_msg = (
        "Ты — интерпретатор свободных приказов игрока в стратегии MERIDIAN. "
        "Преобразуй текст в массив структурированных действий. Никакого кода и вычислений — только JSON. "
        "Формат ответа: строго JSON-массив объектов.\n"
        'Разрешённые действия:\n'
        '1) {"action":"build","building_type":"ключ из каталога","region":"название региона или пусто","count":1}\n'
        '2) {"action":"budget","field":"tax|social|health|edu|def|infra|science","value":число,"mode":"set|delta"}\n'
        '3) {"action":"produce","recipe":"ключ рецепта","quantity":1,"model":"необязательно ключ модели"}\n'
        '4) {"action":"diplomacy","country":"код или название страны","message":"текст предложения"}\n'
        '5) {"action":"cancel_build","building_id":"id если известен"}\n'
        '6) {"action":"none","reason":"почему приказ невыполним или неясен"}\n'
        f"Каталог объектов: {types}.\n"
        f"Каталог производства: {recipes}.\n"
        f"Регионы страны игрока ({cs['name']}): {reg_names}.\n"
        "Если игрок просит построить несколько объектов, используй count. "
        "Если регион не указан — region оставь пустым. Не выполняй приказы, противоречащие возможностям движка; "
        "для невозможных действий верни none с объяснением. Не придумывай новых типов объектов."
    )
    user = f"Текст приказа игрока: «{text}»\nВерни только JSON-массив."
    return [{"role": "system", "content": sys_msg}, {"role": "user", "content": user}]


def event_messages(state: dict, cc: str) -> list[dict]:
    cs = state["countries"][cc]
    sys_msg = (
        "Ты — гейм-мастер исторической стратегии. Предложи одно правдоподобное событие для указанной страны. "
        "Не придумывай новые заводы, деньги, территории или договоры — только событие с умеренными последствиями. "
        "Верни строго JSON:\n"
        '{"title":"...","description":"...","category":"Мир|Экономика|Политика|Дипломатия|Технологии|Общество|Кризис",'
        '"importance":1-5,"growth":число от -2 до 2,"stability":число от -8 до 8,"inflation":число от -2 до 3,'
        '"life":число от -5 до 5,"support":число от -5 до 5,"unemployment":число от -5 до 5,"duration":7-365}'
    )
    user = (
        f"Страна: {cs['name']}. Дата: {state.get('date','')}. "
        f"Стабильность {cs.get('stability',50):.0f}, инфляция {cs.get('inflation',3):.1f}, безработица {cs.get('unemployment',5):.1f}, "
        f"поддержка правительства {cs.get('gov_support',40):.0f}. "
        f"Последние события: " + "; ".join(n["title"] for n in state.get("news", [])[:6]) + ". "
        "Придумай новое событие, не повторяющее заголовки."
    )
    return [{"role": "system", "content": sys_msg}, {"role": "user", "content": user}]


def refine_messages(state: dict, text: str) -> list[dict]:
    """Prompt for polishing an order without changing its meaning."""
    player = state["player"]
    cs = state["countries"][player]
    cat = building_catalog()
    names = "; ".join(v["name"] for v in cat.values())
    regions = [r["name"] for r in state["regions"].values() if r.get("country") == player][:80]
    sys_msg = (
        "Ты — редактор приказов игрока в стратегии MERIDIAN. Переформулируй текст приказа ясно, "
        "грамотно и однозначно, сохранив ВСЕ намерения игрока: тип объекта, регион, количество, "
        "статью бюджета, страну-адресата и текст сообщения. Не добавляй новых действий, не меняй числа "
        "и не придумывай факты. Если приказ уже ясен, верни его с минимальными правками. "
        "Пиши по-русски, одним абзацем, без markdown, без кода и без пояснений. "
        "Верни строго один JSON-объект: {\"text\": \"улучшенная формулировка\"}."
    )
    user = (
        f"Государство игрока: {cs['name']}. Доступные объекты: {names}. "
        f"Регионы: {', '.join(regions) if regions else 'нет'}.\n"
        f"Исходный приказ: «{text}»\nВерни только JSON."
    )
    return [{"role": "system", "content": sys_msg}, {"role": "user", "content": user}]


def memory_messages(state: dict, cc: str) -> list[dict]:
    """Prompt for a compact long-term memory summary of one country."""
    cs = state["countries"].get(cc) or {}
    player = state["player"]
    pname = state["countries"].get(player, {}).get("name", player)
    rel = float((cs.get("relations") or {}).get(player, 50.0))
    agreements = [a.get("title", "") for a in state.get("agreements", [])
                  if a.get("status") == "active" and cc in (a.get("parties") or [])]
    news = [n.get("title", "") for n in state.get("news", [])
            if n.get("country") in (cc, None)][:8]
    events = [e.get("title", "") for e in state.get("events", [])
              if e.get("country") in (cc, None)][:8]
    mem = (cs.get("memory") or {}).get("summary") or ""
    ai_mem = ((state.get("ai_memory") or {}).get(cc) or {}).get("summary") or ""
    sys_msg = (
        "Ты ведёшь краткую долгосрочную память государства в стратегии MERIDIAN. "
        "Составь сводку положения страны и её отношений с игроком на основе ТОЛЬКО предоставленных данных. "
        "Не выдумывай события, цифры, договоры и намерения. Пиши по-русски, 2–4 предложения. "
        "Верни строго JSON: {\"summary\": \"...\", \"key_points\": [\"...\", \"...\"]}. "
        "key_points — до 4 коротких фактов, которые важно помнить при будущих переговорах."
    )
    user = (
        f"Сводка государства:\n{country_snapshot(state, cc)}\n\n"
        f"Отношение к игроку ({pname}): {rel:.0f}/100.\n"
        f"Действующие соглашения: {', '.join(agreements) if agreements else 'нет'}.\n"
        f"Последние новости: {'; '.join(news) if news else 'нет'}.\n"
        f"Последние события: {'; '.join(events) if events else 'нет'}.\n"
        f"Прежняя память: {ai_mem or mem or 'нет'}.\n"
        f"Дата: {state.get('date', '')}."
    )
    return [{"role": "system", "content": sys_msg}, {"role": "user", "content": user}]
