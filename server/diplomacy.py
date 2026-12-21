"""Diplomatic chats, agreements and international relations."""
from __future__ import annotations

import math
import random
from typing import Any

from .lifecycle import add_journal, add_news, date_at, date_str, next_id

ALLOWED_AGREEMENTS = {
    "trade": "Торговый договор",
    "customs_union": "Таможенный союз / экономический союз",
    "non_aggression": "Пакт о ненападении",
    "science": "Научное сотрудничество",
    "infrastructure": "Инфраструктурный проект",
    "supply": "Соглашение о поставках",
    "license": "Лицензирование продукции",
    "aid": "Международная помощь",
    "guarantee": "Дипломатические гарантии",
    "transit": "Соглашение о транзите",
    "peace": "Мирный договор",
    "union": "Международное объединение",
    "other": "Иное соглашение",
}

POSITIVE_WORDS = ["предлага", "сотруднич", "договор", "мир", "торгов", "помощ", "инвестиц", "партнёр", "партнер", "соглашен", "дружб", "выгод", "развит", "научн"]
NEGATIVE_WORDS = ["война", "санкц", "агресс", "ультиматум", "угроз", "требуем", "конфликт", "против", "отказ", "враждеб"]


def _rel(state: dict, a: str, b: str) -> float:
    ca = state["countries"].get(a)
    if not ca:
        return 50.0
    return float(ca.get("relations", {}).get(b, 50.0))


def set_relation(state: dict, a: str, b: str, value: float) -> None:
    value = max(0.0, min(100.0, float(value)))
    ca, cb = state["countries"].get(a), state["countries"].get(b)
    if ca:
        ca.setdefault("relations", {})[b] = round(value, 1)
    if cb:
        cb.setdefault("relations", {})[a] = round(value, 1)


def change_relation(state: dict, a: str, b: str, delta: float, reason: str = "") -> None:
    v = _rel(state, a, b) + float(delta)
    set_relation(state, a, b, v)
    ca = state["countries"].get(a)
    if ca is not None and reason:
        mem = ca.setdefault("memory", {}).setdefault("facts", [])
        mem.append({"day": state["day"], "text": f"Отношения с {state['countries'].get(b,{}).get('name',b)}: {delta:+.0f} ({reason})"})
        if len(mem) > 80:
            ca["memory"]["facts"] = mem[-80:]


def relation_label(v: float) -> str:
    if v >= 75:
        return "Дружественное"
    if v >= 60:
        return "Тёплое"
    if v >= 45:
        return "Нейтральное"
    if v >= 30:
        return "Прохладное"
    if v >= 15:
        return "Напряжённое"
    return "Враждебное"


def relation_reasons(state: dict, a: str, b: str) -> list[str]:
    ca = state["countries"].get(a, {})
    reasons = []
    r = _rel(state, a, b)
    if {a,b} == {"RU","UA"}:
        reasons.append("Полномасштабное вторжение России в Украину в 2022 году · стартовые отношения 1/100")
    if r >= 60:
        reasons.append("Исторически добрососедские отношения и общие интересы")
    elif r <= 35:
        reasons.append("Политические разногласия и взаимное недоверие")
    else:
        reasons.append("Умеренные рабочие отношения без тесного союза")
    ags = [g for g in state.get("agreements", []) if a in g["parties"] and b in g["parties"] and g["status"] == "active"]
    if ags:
        reasons.append("Действующие соглашения: " + ", ".join(g["title"] for g in ags[:3]))
    trades = [g for g in ags if g["type"] in ("trade", "customs_union", "supply")]
    if trades:
        reasons.append("Развитые экономические связи")
    for f in reversed(ca.get("memory", {}).get("facts", [])[-5:]):
        if b in f.get("text", "") or state["countries"].get(b, {}).get("name", "???") in f.get("text", ""):
            reasons.append(f["text"])
            break
    return reasons


# ---------------------------------------------------------------------------
# Chats
# ---------------------------------------------------------------------------


def list_chats(state: dict, cc: str | None = None) -> list[dict]:
    cc = cc or state["player"]
    out = []
    for ch in state.get("chats", []):
        if cc not in ch.get("participants", []):
            continue
        last = ch["messages"][-1] if ch.get("messages") else None
        out.append({
            "id": ch["id"],
            "kind": ch.get("kind", "bilateral"),
            "title": ch.get("title", ""),
            "participants": ch.get("participants", []),
            "created_day": ch.get("created_day", 0),
            "unread": ch.get("unread", 0),
            "pinned": ch.get("pinned", []),
            "last_message": last,
            "messages_count": len(ch.get("messages", [])),
        })
    out.sort(key=lambda c: (len(c.get("last_message") or {}) and c["last_message"].get("day", 0) or 0), reverse=True)
    return out


def get_chat(state: dict, chat_id: str) -> dict:
    for ch in state.get("chats", []):
        if ch["id"] == chat_id:
            return ch
    raise ValueError("Чат не найден")


def create_chat(state: dict, participants: list[str], title: str = "", kind: str = "auto") -> dict:
    player = state["player"]
    parts = []
    for cc in participants:
        if cc in state["countries"] and cc != player and cc not in parts:
            parts.append(cc)
    if not parts:
        raise ValueError("Выберите хотя бы одну страну-участницу")
    parts = [player] + parts
    # Avoid duplicate bilateral chat.
    if len(parts) == 2:
        for ch in state.get("chats", []):
            if set(ch["participants"]) == set(parts) and ch.get("kind") == "bilateral":
                return ch
    kind = "group" if len(parts) > 2 else "bilateral"
    if not title:
        if kind == "bilateral":
            other = parts[1]
            title = f"{state['countries'][player]['name']} — {state['countries'][other]['name']}"
        else:
            title = "Конференция: " + ", ".join(state["countries"][c]["name"] for c in parts[1:])
    chat = {
        "id": next_id(state, "chat"),
        "kind": kind,
        "title": title,
        "participants": parts,
        "created_day": state["day"],
        "messages": [],
        "pinned": [],
        "unread": 0,
    }
    state.setdefault("chats", []).append(chat)
    return chat


def ensure_bilateral(state: dict, cc: str) -> dict:
    return create_chat(state, [cc])


def add_message(state: dict, chat_id: str, sender: str, text: str, role: str = "player",
                proposal: dict | None = None, meta: dict | None = None) -> dict:
    chat = get_chat(state, chat_id)
    msg = {
        "id": next_id(state, "msg"),
        "sender": sender,
        "role": role,
        "text": text,
        "day": state["day"],
        "date_label": date_at(state, state["day"]),
        "proposal": proposal,
        "meta": meta or {},
    }
    chat["messages"].append(msg)
    if len(chat["messages"]) > 400:
        chat["messages"] = chat["messages"][-400:]
    # Sync participant memories with the recent exchange (kept small).
    for cc in chat["participants"]:
        if cc == state["player"]:
            continue
        mem = state["countries"][cc].setdefault("memory", {}).setdefault("events", [])
        mem.append({"day": state["day"], "chat": chat_id, "text": f"{state['countries'][sender]['name'] if sender in state['countries'] else sender}: {text[:260]}"})
        if len(mem) > 60:
            state["countries"][cc]["memory"]["events"] = mem[-60:]
    return msg


def post_player_message(state: dict, chat_id: str, text: str) -> dict:
    chat = get_chat(state, chat_id)
    player = state["player"]
    if player not in chat["participants"]:
        raise ValueError("Вы не участник этого чата")
    text = text.strip()
    if not text:
        raise ValueError("Пустое сообщение")
    if len(text) > 4000:
        raise ValueError("Сообщение слишком длинное")
    msg = add_message(state, chat_id, player, text, "player")
    return msg


def chats_for_country_context(state: dict, chat: dict, responder: str, limit: int = 12) -> list[dict]:
    msgs = chat.get("messages", [])
    out = []
    for m in msgs[-limit:]:
        out.append({
            "sender": m["sender"],
            "sender_name": state["countries"].get(m["sender"], {}).get("name", m["sender"]),
            "text": m["text"],
            "role": m["role"],
        })
    return out


# ---------------------------------------------------------------------------
# Proposals and agreements
# ---------------------------------------------------------------------------


def validate_proposal(state: dict, chat: dict, proposer: str, proposal: Any) -> dict | None:
    if not isinstance(proposal, dict):
        return None
    ptype = str(proposal.get("type") or "other").strip().lower()
    if ptype not in ALLOWED_AGREEMENTS:
        ptype = "other"
    title = str(proposal.get("title") or ALLOWED_AGREEMENTS[ptype]).strip()[:120]
    duration = int(float(proposal.get("duration_days") or 0))
    duration = max(0, min(365 * 20, duration))
    value = max(0.0, min(1e7, float(proposal.get("value") or 0)))
    terms = proposal.get("terms") or []
    if isinstance(terms, str):
        terms = [terms]
    terms = [str(t)[:200] for t in terms][:8]
    effects = proposal.get("effects") if isinstance(proposal.get("effects"), dict) else {}
    cleaned_effects = {}
    for k in ("growth", "trade", "science", "relation", "resource", "amount_per_day", "cost_per_day"):
        if k in effects:
            try:
                cleaned_effects[k] = effects[k] if isinstance(effects[k], str) else float(effects[k])
            except Exception:
                pass
    return {
        "type": ptype,
        "title": title,
        "description": str(proposal.get("description") or "")[:600],
        "terms": terms,
        "duration_days": duration,
        "value": value,
        "effects": cleaned_effects,
        "proposed_by": proposer,
        "status": "proposed",
    }


def confirm_agreement(state: dict, chat_id: str, message_id: str, accept: bool = True) -> dict | None:
    chat = get_chat(state, chat_id)
    msg = next((m for m in chat["messages"] if m["id"] == message_id), None)
    if not msg or not msg.get("proposal"):
        raise ValueError("Предложение не найдено")
    prop = msg["proposal"]
    if prop.get("status") != "proposed":
        raise ValueError("Предложение уже обработано")
    player = state["player"]
    if not accept:
        prop["status"] = "declined"
        for cc in chat["participants"]:
            if cc != player:
                change_relation(state, player, cc, -1.0, "отказ от предложения")
        add_journal(state, f"Предложение отклонено: {prop.get('title')}")
        return None
    # Only the player or a participant other than the proposer can accept; frontend calls as player.
    if prop.get("proposed_by") == player:
        # Player's own proposal is accepted by the foreign partner only after AI agreement.
        pass
    parties = [c for c in chat["participants"] if c in state["countries"]]
    return _sign(state, parties, prop)


def _sign(state, parties, prop):
    player = state["player"] if state["player"] in parties else parties[0]
    ptype = prop["type"]
    effect_growth = float(prop.get("effects", {}).get("growth", 0.0))
    effect_trade = float(prop.get("effects", {}).get("trade", 0.0))
    effect_rel = float(prop.get("effects", {}).get("relation", 0.0))
    # Base effects by type so the game stays balanced even if the model omits fields.
    if ptype == "trade":
        effect_growth += 0.08
        effect_rel += 4.0
    elif ptype == "customs_union":
        effect_growth += 0.18
        effect_rel += 6.0
    elif ptype in ("science",):
        effect_growth += 0.03
        effect_rel += 3.0
    elif ptype in ("non_aggression", "peace"):
        effect_rel += 8.0
    elif ptype == "guarantee":
        effect_rel += 5.0
    elif ptype == "transit":
        effect_rel += 3.0
    elif ptype == "union":
        effect_growth += 0.25
        effect_rel += 8.0
    elif ptype in ("infrastructure", "supply", "aid", "license", "other"):
        effect_rel += 2.0
    duration = int(prop.get("duration_days") or 0)
    agreement = {
        "id": next_id(state, "ag"),
        "type": ptype,
        "type_label": ALLOWED_AGREEMENTS.get(ptype, ALLOWED_AGREEMENTS["other"]),
        "title": prop.get("title") or ALLOWED_AGREEMENTS.get(ptype, "Соглашение"),
        "description": prop.get("description", ""),
        "parties": parties,
        "terms": prop.get("terms", []),
        "effects": {**prop.get("effects", {}), "growth": round(effect_growth, 3), "trade": round(effect_trade, 3), "relation": round(effect_rel, 2)},
        "value": prop.get("value", 0.0),
        "signed_day": state["day"],
        "start_day": state["day"],
        "end_day": state["day"] + duration if duration else 0,
        "status": "active",
        "history": [{"day": state["day"], "text": "Подписано"}],
    }
    state["agreements"].append(agreement)
    prop["status"] = "accepted"
    prop["agreement_id"] = agreement["id"]
    for i, a in enumerate(parties):
        for b in parties[i + 1:]:
            change_relation(state, a, b, effect_rel, f"соглашение «{agreement['title']}»")
    cs = state["countries"][player]
    cs.setdefault("agreements", []).append(agreement["id"])
    for p in parties:
        state["countries"][p].setdefault("agreements", [])
        if agreement["id"] not in state["countries"][p]["agreements"]:
            state["countries"][p]["agreements"].append(agreement["id"])
    add_journal(state, f"Заключено соглашение: {agreement['title']} · участники: " + ", ".join(state["countries"][c]["name"] for c in parties))
    add_news(state, f"Подписано соглашение: {agreement['title']}",
             f"Участники: " + ", ".join(state["countries"][c]["name"] for c in parties) + ".",
             "Дипломатия", 3, player)
    return agreement


def terminate_agreement(state: dict, agreement_id: str, reason: str = "расторгнуто по инициативе игрока") -> dict:
    ag = next((a for a in state["agreements"] if a["id"] == agreement_id), None)
    if not ag or ag["status"] != "active":
        raise ValueError("Соглашение не найдено или не действует")
    player = state["player"]
    if player not in ag["parties"]:
        raise ValueError("Только участник может расторгнуть соглашение")
    ag["status"] = "terminated"
    ag["ended_day"] = state["day"]
    ag["history"].append({"day": state["day"], "text": "Расторгнуто: " + reason})
    for p in ag["parties"]:
        if p != player:
            change_relation(state, player, p, -6.0, f"расторжение «{ag['title']}»")
    add_journal(state, f"Соглашение расторгнуто: {ag['title']}")
    add_news(state, f"Расторгнуто соглашение «{ag['title']}»", "Партнёры получили официальное уведомление.", "Дипломатия", 2, player)
    return ag


def agreements_step(state: dict) -> list[dict]:
    """Daily processing of active agreements. Returns events about violations/expiry."""
    events = []
    day = state["day"]
    for cs in state["countries"].values():
        cs["agreement_growth"] = 0.0
        cs["agreement_trade"] = 0.0
    for ag in state["agreements"]:
        if ag["status"] != "active":
            continue
        if ag.get("end_day") and day >= ag["end_day"]:
            ag["status"] = "expired"
            ag["history"].append({"day": day, "text": "Срок действия истёк"})
            add_news(state, f"Истёк срок соглашения «{ag['title']}»",
                     "Стороны могут заключить новый договор.", "Дипломатия", 2, state["player"])
            events.append({"type": "agreement_expired", "agreement": ag["id"]})
            continue
        parties = [p for p in ag["parties"] if p in state["countries"]]
        if not parties:
            continue
        eff = ag.get("effects", {})
        growth = float(eff.get("growth", 0.0))
        trade = float(eff.get("trade", 0.0))
        for p in parties:
            cs = state["countries"][p]
            cs["agreement_growth"] = float(cs.get("agreement_growth", 0.0)) + growth
            cs["agreement_trade"] = float(cs.get("agreement_trade", 0.0)) + trade
        # Supply agreements: resource transfer between first two parties.
        if ag["type"] == "supply" and len(parties) >= 2:
            effects = ag.get("effects", {})
            res = effects.get("resource")
            amount = float(effects.get("amount_per_day", 0.0) or 0.0)
            if res and amount > 0:
                seller, buyer = parties[0], parties[1]
                # Determine direction: player proposed may be buyer or seller; simple check stock.
                src = state["countries"][seller].setdefault("resources", {}).get(res)
                if src and float(src.get("stock", 0.0)) >= amount:
                    src["stock"] = round(float(src["stock"]) - amount, 4)
                    dst = state["countries"][buyer].setdefault("resources", {}).get(res)
                    if dst:
                        dst["stock"] = round(float(dst.get("stock", 0.0)) + amount, 4)
                else:
                    ag["status"] = "violated"
                    ag["history"].append({"day": day, "text": "Обязательство по поставке не выполнено"})
                    for a in parties:
                        for b in parties:
                            if a != b:
                                change_relation(state, a, b, -5.0, "нарушение договора")
                    events.append({"type": "agreement_violated", "agreement": ag["id"]})
        # Aid: daily payments.
        if ag["type"] == "aid" and len(parties) >= 2:
            payer, receiver = parties[0], parties[1]
            amount = float(ag.get("effects", {}).get("amount_per_day", 0.0) or 0.0)
            if amount > 0:
                cp = state["countries"][payer]
                cr = state["countries"][receiver]
                if cp["cash"] >= amount:
                    cp["cash"] -= amount
                    cr["cash"] += amount
                else:
                    cp["cash"] -= amount
                    cp["debt"] += amount
        if ag.get("end_day") and ag["end_day"] - day == 30:
            add_news(state, f"Соглашение «{ag['title']}» истекает через месяц",
                     "Сторонам стоит обсудить продление.", "Дипломатия", 1, state["player"])
    return events


def agreements_for(state: dict, cc: str) -> list[dict]:
    out = []
    for ag in state.get("agreements", []):
        if cc in ag.get("parties", []):
            out.append(ag)
    return out


def trade_balance(state: dict, cc: str, other: str) -> dict:
    """Approximate bilateral trade balance from relative GDP and agreements."""
    a = state["countries"].get(cc, {})
    b = state["countries"].get(other, {})
    if not a or not b:
        return {"export": 0.0, "import": 0.0, "balance": 0.0}
    base = math.sqrt(max(1.0, a.get("gdp_usd", 1.0)) * max(1.0, b.get("gdp_usd", 1.0))) * 0.004
    rel = _rel(state, cc, other) / 100.0
    trade_mult = 1.0
    for ag in state.get("agreements", []):
        if ag["status"] == "active" and cc in ag["parties"] and other in ag["parties"]:
            if ag["type"] in ("trade", "customs_union", "union"):
                trade_mult += 0.25
    export = round(base * trade_mult * (0.5 + rel * 0.5), 2)
    import_ = round(base * trade_mult * (0.5 + (1.0 - rel) * 0.4), 2)
    return {"export": export, "import": import_, "balance": round(export - import_, 2)}


def country_dossier(state: dict, cc: str) -> dict:
    player = state["player"]
    cs = state["countries"].get(cc)
    if not cs:
        return {}
    from .world import world

    detail = world.country_detail(cc)
    detail.update({
        "flag": cs.get("flag"), "regime": cs.get("regime"), "name": cs.get("name"),
        "population_year": cs.get("population_year"), "gdp_year": cs.get("gdp_year"),
        "gdp_per_capita": cs.get("gdp_per_capita"),
        "government": cs.get("government"),
        "gov_support": round(cs.get("gov_support", 0), 1),
        "stability": round(cs.get("stability", 0), 1),
        "life": round(cs.get("life", 0), 1),
        "gdp_usd": round(cs.get("gdp_usd", 0), 2),
        "gdp_local": round(cs.get("gdp", 0), 2),
        "symbol": cs.get("symbol", "$"),
        "currency": cs.get("currency", "USD"),
        "population": round(cs.get("population", 0)),
        "unemployment": round(cs.get("unemployment", 0), 1),
        "inflation": round(cs.get("inflation", 0), 1),
        "parties": cs.get("parties", []),
        "relations": cs.get("relations", {}),
        "relation_to_player": _rel(state, cc, player) if cc != player else None,
        "relation_label": relation_label(_rel(state, cc, player)) if cc != player else None,
        "relation_reasons": relation_reasons(state, cc, player) if cc != player else [],
        "agreements": [a for a in state.get("agreements", []) if a["status"] == "active" and cc in a["parties"]],
        "last_news": [n for n in state.get("news", []) if n.get("country") == cc][:6],
        "trade_balance": trade_balance(state, player, cc) if cc != player else None,
        "player_region": False,
    })
    return detail


def incoming_step(state: dict) -> dict | None:
    """One opportunity per fortnight. Existing bilateral chats own the proposals."""
    day, player = state["day"], state["player"]
    if day < 14 or day % 14:
        return None
    home = state["countries"][player]
    history = state.setdefault("incoming_history", {})
    enemies = {b["country"] for b in state.get("conflicts", {}).values()}
    pending = {m["sender"] for ch in state.get("chats", []) for m in ch["messages"]
               if (m.get("proposal") or {}).get("status") == "proposed"}
    candidates = []
    for cc, other in state["countries"].items():
        if cc == player or len(cc) != 2 or cc in pending or day - history.get(cc, -365) < 84:
            continue
        score = _rel(state, player, cc)
        if cc in enemies:
            kind = "warning"
        elif score < 50:
            continue
        elif home.get("technology", {}).get("projects") and score >= 65:
            kind = "science"
        elif home.get("cash", 0) < 0 and score >= 70:
            kind = "aid"
        elif score >= 70 and state.get("conflicts"):
            kind = "guarantee"
        elif any(b.get("status") == "building" for b in state.get("buildings", [])):
            kind = "infrastructure"
        else:
            kind = "trade"
        if day - history.get("kind:"+kind, -365) < 28:
            continue
        if any(a["status"] == "active" and a["type"] == kind and {cc, player} <= set(a["parties"])
               for a in state.get("agreements", [])):
            continue
        weight = 1 + math.sqrt(max(0, other.get("gdp_usd", 0)) / 100)
        interest = 10000 if kind == "warning" else weight * score
        candidates.append((interest, cc, kind))
    if not candidates:
        return None
    _, cc, kind = max(candidates)
    terms = {
        "trade": ("Предлагаем открыть взаимный доступ к рынкам на год.", {"trade": .12}),
        "science": ("Предлагаем объединить исследовательские программы на год.", {"science": .2}),
        "infrastructure": ("Видим, что у вас идёт строительство. Предлагаем совместный проект.", {"growth": .04}),
        "aid": ("Готовы поддержать восстановление вашей экономики.", {"growth": .08}),
        "guarantee": ("Предлагаем дипломатические гарантии на время кризиса.", {}),
        "warning": ("Требуем прекратить боевые действия. Готовы обсуждать урегулирование.", {}),
    }
    message, effects = terms[kind]
    chat = ensure_bilateral(state, cc)
    proposal = None if kind == "warning" else validate_proposal(state, chat, cc, {
        "type": kind, "duration_days": 365, "effects": effects, "description": message})
    result = add_message(state, chat["id"], cc, message, "ai", proposal, {"initiative": True})
    chat["unread"] = chat.get("unread", 0) + 1
    history.update({cc: day, "kind:"+kind: day})
    add_news(state, state["countries"][cc]["name"] + " · " + ALLOWED_AGREEMENTS.get(kind, "Предупреждение"),
             message, "Дипломатия", 3, cc)
    return result


def foreign_step(state):
    """Каждый месяц одна пара рассматривает договор, ответ через неделю."""
    day = state["day"]
    countries = state["countries"]
    pending = state.get("foreign_offer")
    if pending and day >= pending["due"]:
        sender, partner = pending["parties"]
        del state["foreign_offer"]
        if partner in countries and sender in countries and _rel(state, sender, partner) >= 50 and countries[partner]["stability"] >= 40:
            _sign(state, [sender, partner], pending["proposal"])
    if day % 30 or state.get("foreign_offer"):
        return
    eligible = [cc for cc,c in countries.items() if cc != state["player"] and c["stability"]>=40 and c.get("regions")]
    if len(eligible)<2:
        return
    rng = random.Random(state["rng_seed"] + day)
    sender = rng.choice(eligible)
    cs = countries[sender]
    busy = {p for ag in state["agreements"] if sender in ag["parties"] and
            (ag["status"]=="active" or day-ag["signed_day"]<365) for p in ag["parties"]}
    candidates = [cc for cc in eligible if cc not in busy and cc!=sender and _rel(state,sender,cc)>=45]
    if not candidates:
        return
    def balance(c):
        fuel = c.get("resources", {}).get("oil", {})
        return fuel.get("production",0)-fuel.get("consumption",0)
    shortage = balance(cs)<0
    partner = max(candidates, key=lambda cc:_rel(state,sender,cc)+(10 if shortage and balance(countries[cc])>0 else 0))
    kind = "trade" if shortage or cs["growth"]<1 else "science"
    state["foreign_offer"] = dict(parties=[sender,partner], due=day+7,
        proposal=dict(type=kind,title=ALLOWED_AGREEMENTS[kind],duration_days=180))
