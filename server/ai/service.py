"""AI orchestration: diplomats, advisor, free actions and gamemaster events.

The LLM only proposes structured content; all state changes go through engine functions.
"""
from __future__ import annotations

import json
import random
import re
from typing import Any, AsyncIterator

from .actions import (clarify_actions, preview_actions, refine_order_rules, rule_parse,
                      sanitize_actions, find_region, find_building_type, find_country)
from .ollama import OllamaClient, OllamaCancelled, OllamaError
from ..construction import catalog as building_catalog
from .prompts import (action_messages, advisor_messages, country_snapshot, diplomat_messages,
                     event_messages, extract_json, memory_messages, refine_messages)
from .. import diplomacy, events as events_mod
from ..lifecycle import add_journal, add_news
from ..simulation import _snapshot

POSITIVE_WORDS = ("предлага", "сотруднич", "договор", "мир", "торгов", "помощ", "инвестиц", "партн", "соглашен", "дружб", "выгод")
NEGATIVE_WORDS = ("война", "санкц", "агресс", "ультиматум", "угроз", "требуем", "конфликт", "против", "отказ")


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def _clear_pending_proposals(state: dict, chat: dict, responder: str, status: str = "superseded") -> None:
    """Mark earlier unanswered proposals by this responder as superseded."""
    for m in chat.get("messages", []):
        prop = m.get("proposal")
        if prop and prop.get("proposed_by") == responder and prop.get("status") == "proposed":
            prop["status"] = status


def fallback_diplomat_reply(state: dict, chat: dict, responder: str) -> dict:
    """Deterministic diplomatic reply when the model is unavailable. Clearly marked as fallback."""
    player = state["player"]
    cs = state["countries"][responder]
    pname = state["countries"][player]["name"]
    rel = float(cs.get("relations", {}).get(player, 50.0))
    last = next((m for m in reversed(chat.get("messages", [])) if m.get("role") == "player"), None)
    text = (last or {}).get("text", "").lower()
    positives = sum(1 for w in POSITIVE_WORDS if w in text)
    negatives = sum(1 for w in NEGATIVE_WORDS if w in text)
    prior = [m.get("text","").lower() for m in chat.get("messages",[]) if m.get("role")=="player"][:-1]
    topic = next((label for part in [text,*reversed(prior[-3:])]
                  for pattern,label in [(r"нефт","нефти"),(r"газ","газа"),(r"угл","угля"),(r"стали|сталь","стали")]
                  if re.search(pattern,part)), None)
    if re.fullmatch(r"\s*(привет(?:ствую)?|здравствуй(?:те)?|добрый (день|вечер)|доброе утро|hello|hi)[ !?.]*",text):
        reply = "Здравствуйте. Что вы хотите обсудить?" if rel < 60 else "Привет! Рады вас слышать. Что обсудим сегодня?"
        if topic: reply = f"Здравствуйте! Продолжим разговор о поставках {topic}?"
        delta, relation = 0, "приветствие"
    elif re.search(r"перемири|прекращени.{0,3} огня|мирн.{0,3} переговор",text):
        reply = "На какой срок предлагаете прекратить огонь и кто будет следить за соблюдением договорённости?"
        delta, relation = 0, "переговоры о мире"
    elif re.search(r"санкци",text):
        reply = "Какие именно ограничения вы предлагаете пересмотреть и при каких условиях?"
        delta, relation = 0, "санкции"
    elif topic and (re.search(r"нефт|газ|угл|стал[ьи]|постав|цен|объ[её]м",text) or re.search(r"\d",text)):
        reply = ("Сначала нужно обсудить гарантии исполнения. " if rel<35 else "") + f"По поставкам {topic} уточните " + ("срок поставки и валюту расчётов." if re.search(r"\d",text) else "объём и предлагаемую цену.")
        delta, relation = 0, "поставки "+topic
    elif re.search(r"как дела|как вы|как у вас",text):
        reply = "Спасибо, рады продолжить разговор. Как обстоят дела у вас?" if rel>=60 else "Мы на связи. Предлагаю перейти к повестке встречи."
        delta, relation = 0, "диалог"
    elif negatives > positives:
        reply = (f"В {cs['name']} внимательно изучили ваше обращение, но тон и содержание вызывают вопросы. "
                 f"Мы готовы продолжать диалог только на условиях взаимного уважения и учёта наших интересов.")
        delta = -2.0
        relation = "напряжённость"
    elif positives > 0:
        reply = (f"В {cs['name']} с интересом восприняли инициативу {pname}. "
                 f"Наши ведомства готовы обсудить конкретные параметры сотрудничества и представить встречные предложения.")
        delta = 1.5
        relation = "интерес к диалогу"
    elif "?" in text or "?" in (last or {}).get("text", ""):
        reply = (f"Отвечая на запрос {pname}: позиция {cs['name']} остаётся последовательной. "
                 f"Мы открыты к консультациям и будем исходить из своих национальных интересов.")
        delta = 0.3
        relation = "консультации"
    else:
        reply = "Какого конкретного решения вы ждёте от нашей стороны?"
        delta = 0.0
        relation = "нейтралитет"
    memory_note = f"Контакт с {pname}: {relation} (шаблонный ответ, ИИ недоступен)"
    return {
        "reply": reply, "relation_delta": delta, "memory_note": memory_note, "proposal": None,
        "fallback": True, "model": "fallback", "thinking": "",
    }


def build_diplomat_fallback_note(state: dict, responder: str) -> None:
    pass


def apply_diplomat_result(state: dict, chat: dict, responder: str, parsed: dict | None, raw_text: str = "",
                          model: str = "fallback", fallback: bool = False, thinking: str = "") -> dict:
    """Validate a parsed LLM reply and apply its safe effects through engine functions."""
    player = state["player"]
    cs = state["countries"][responder]
    if not isinstance(parsed, dict):
        parsed = {}
    reply = str(parsed.get("reply") or raw_text or "").strip()
    if not reply:
        fb = fallback_diplomat_reply(state, chat, responder)
        parsed = {**fb, **{k: v for k, v in parsed.items() if v}}
        reply = fb["reply"]
        fallback = True
    if len(reply) > 4000:
        reply = reply[:4000]
    # Remove accidental JSON wrapper or thinking tags.
    reply = re.sub(r"(?is).*?" + "<" + "/think>", "", reply).strip()
    if reply.startswith("{") and reply.endswith("}"):
        try:
            obj = json.loads(reply)
            if isinstance(obj, dict) and obj.get("reply"):
                reply = str(obj["reply"])
        except Exception:
            pass
    relation_delta = _clamp(float(parsed.get("relation_delta") or 0.0), -5.0, 5.0)
    memory_note = str(parsed.get("memory_note") or "")[:300]
    proposal = diplomacy.validate_proposal(state, chat, responder, parsed.get("proposal"))
    if proposal is not None:
        _clear_pending_proposals(state, chat, responder)
        proposal["status"] = "proposed"
    msg = diplomacy.add_message(
        state, chat["id"], responder, reply, role="country", proposal=proposal,
        meta={"model": model, "fallback": fallback, "thinking": thinking[:4000] if thinking else ""},
    )
    # Relation: blend explicit delta with message tone, clamp per message.
    tone = 0.0
    low = reply.lower()
    if sum(1 for w in POSITIVE_WORDS if w in low) > sum(1 for w in NEGATIVE_WORDS if w in low):
        tone = 0.5
    elif sum(1 for w in NEGATIVE_WORDS if w in low) > sum(1 for w in POSITIVE_WORDS if w in low):
        tone = -0.5
    total_delta = _clamp(relation_delta + tone, -6.0, 6.0)
    if abs(total_delta) > 0.01:
        diplomacy.change_relation(state, player, responder, total_delta, "переговоры")
    if memory_note or fallback:
        mem = cs.setdefault("memory", {})
        facts = mem.setdefault("facts", [])
        facts.append({"day": state["day"], "text": memory_note or ("Автоответ без ИИ: " + reply[:120])})
        if len(facts) > 80:
            mem["facts"] = facts[-80:]
        # Keep a rolling summary of the country's diplomatic memory.
        mem["summary"] = " | ".join(f["text"] for f in mem["facts"][-6:])[:800]
    if fallback:
        msg["meta"]["notice"] = "Ответ сформирован без ИИ (Ollama недоступен) — шаблонный режим."
    return msg


async def diplomat_reply(ai: OllamaClient, state: dict, chat_id: str, responder: str,
                         stream: bool = False, model: str | None = None,
                         priority: int = 2, request_id: str | None = None) -> AsyncIterator[dict]:
    """Generate and apply a diplomatic reply. Yields SSE-like events."""
    chat = diplomacy.get_chat(state, chat_id)
    if responder not in chat["participants"] or responder == state["player"]:
        yield {"type": "error", "error": "Эта страна не участвует в переговорах"}
        return
    settings = ai.settings()
    fallback_allowed = True
    use_ai = bool(settings.get("ai_enabled", True))
    messages = diplomat_messages(state, chat, responder)
    chosen_model = model or ai.role_model("diplomacy")
    raw = ""
    thinking = ""
    used_fallback = False
    ai_error = None
    label = f"Дипломатия: {state['countries'][responder]['name']}"

    if use_ai and not stream:
        try:
            res = await ai.chat(messages, model=chosen_model, priority=priority,
                                request_id=request_id, label=label,
                                options={"num_predict": min(int(settings.get("num_predict", 512)), 700)})
            raw = res.get("content", "")
            thinking = res.get("thinking", "")
        except OllamaCancelled:
            yield {"type": "cancelled", "error": "Генерация отменена"}
            return
        except OllamaError as e:
            ai_error = str(e)
            used_fallback = True
        except Exception as e:  # never let AI errors break the game
            ai_error = str(e)
            used_fallback = True
    elif use_ai and stream:
        cancelled = False
        try:
            async for ev in ai.stream(messages, model=chosen_model, priority=priority,
                                      request_id=request_id, label=label,
                                      options={"num_predict": min(int(settings.get("num_predict", 512)), 700)}):
                if ev["type"] == "token":
                    raw += ev.get("content", "")
                    yield {"type": "progress", "chars": len(raw)}
                elif ev["type"] == "thinking":
                    thinking += ev.get("content", "")
                elif ev["type"] == "cancelled":
                    cancelled = True
                    break
                elif ev["type"] == "error":
                    ai_error = ev.get("error")
                    used_fallback = True
                    break
                elif ev["type"] == "done":
                    break
        except OllamaCancelled:
            cancelled = True
        except Exception as e:
            ai_error = str(e)
            used_fallback = True
        if cancelled:
            yield {"type": "cancelled", "error": "Генерация отменена"}
            return
    else:
        used_fallback = True
        ai_error = "ИИ отключён в настройках"

    parsed = extract_json(raw) if raw else None
    if not isinstance(parsed, dict) or not parsed.get("reply"):
        if raw and not isinstance(parsed, dict):
            # Model returned plain text instead of JSON: salvage it as the reply.
            plain = re.sub(r"```(?:json)?", "", raw).replace("```", "").strip()
            plain = re.sub(r"<think>.*?</think>", "", plain, flags=re.S | re.I).strip()
            if plain and len(plain) > 12 and not plain.startswith("{"):
                parsed = {"reply": plain[:3000], "relation_delta": 0}
            else:
                parsed = None
        if parsed is None and not raw:
            used_fallback = True
    if not parsed:
        used_fallback = True
        parsed = fallback_diplomat_reply(state, chat, responder)
    final = apply_diplomat_result(
        state, chat, responder, parsed, raw_text=raw, model=("fallback" if used_fallback else chosen_model),
        fallback=used_fallback, thinking=thinking,
    )
    if ai_error:
        final["meta"]["ai_error"] = ai_error[:300]
    if stream:
        # Emit the clean reply text in chunks so the client still gets a streaming feel.
        reply_text = final.get("text", "")
        step = 28
        for i in range(0, len(reply_text), step):
            yield {"type": "token", "content": reply_text[i:i + step]}
            # If wrapped in an async generator consumed tightly, small pacing is done client-side.
        yield {"type": "done", "message": final}
    else:
        yield {"type": "done", "message": final}


async def advisor_reply(ai: OllamaClient, state: dict, question: str, stream: bool = False,
                        model: str | None = None, request_id: str | None = None) -> AsyncIterator[dict]:
    """Advisor chat: isolated memory stored only in state['advisor']. Never affects the world."""
    question = question.strip()
    if not question:
        yield {"type": "error", "error": "Пустой вопрос"}
        return
    if len(question) > 3000:
        question = question[:3000]
    settings = ai.settings()
    chosen_model = model or ai.role_model("advisor")
    messages = advisor_messages(state, question)
    # Persist user's question first.
    adv = state.setdefault("advisor", {"messages": []})
    adv.setdefault("messages", []).append({"role": "user", "text": question, "day": state["day"]})
    text = ""
    meta: dict[str, Any] = {"model": chosen_model, "fallback": False}
    cancelled = False
    if settings.get("ai_enabled", True):
        try:
            if stream:
                async for ev in ai.stream(messages, model=chosen_model, priority=1,
                                          request_id=request_id, label="Советник",
                                          options={"num_predict": int(settings.get("num_predict", 512))}):
                    if ev["type"] == "token":
                        text += ev.get("content", "")
                        yield {"type": "token", "content": ev.get("content", "")}
                    elif ev["type"] == "cancelled":
                        cancelled = True
                        break
                    elif ev["type"] == "error":
                        meta["ai_error"] = ev.get("error")
                    elif ev["type"] == "done":
                        meta["eval_count"] = ev.get("eval_count")
                        break
            else:
                res = await ai.chat(messages, model=chosen_model, priority=1,
                                    request_id=request_id, label="Советник")
                text = res.get("content", "")
                meta["eval_count"] = res.get("eval_count")
        except OllamaCancelled:
            cancelled = True
        except OllamaError as e:
            meta["ai_error"] = str(e)
        except Exception as e:
            meta["ai_error"] = str(e)
    else:
        meta["ai_error"] = "ИИ отключён в настройках"
    if cancelled:
        meta["cancelled"] = True
        adv["messages"].append({"role": "assistant", "text": "Генерация отменена.",
                                "day": state["day"], "meta": meta})
        if len(adv["messages"]) > 120:
            adv["messages"] = adv["messages"][-120:]
        yield {"type": "cancelled", "error": "Генерация отменена"}
        return
    text = re.sub(r"", "", text, flags=re.S | re.I).strip()
    if not text:
        meta["fallback"] = True
        text = advisor_fallback(state, question)
    adv["messages"].append({"role": "assistant", "text": text, "day": state["day"], "meta": meta})
    if len(adv["messages"]) > 120:
        adv["messages"] = adv["messages"][-120:]
    if stream and not meta.get("ai_error"):
        yield {"type": "done", "text": text, "meta": meta}
    elif stream:
        # Was an error mid-way: deliver fallback text as tokens if nothing streamed yet.
        if meta.get("fallback"):
            for i in range(0, len(text), 40):
                yield {"type": "token", "content": text[i:i + 40]}
        yield {"type": "done", "text": text, "meta": meta}
    else:
        yield {"type": "done", "text": text, "meta": meta}


def advisor_fallback(state: dict, question: str) -> str:
    from ..economy import daily_budget, spending_total
    cs = state["countries"][state["player"]]
    bud = daily_budget(state, cs)
    sym = cs.get("symbol", "")
    low = question.lower()
    lines = ["ИИ-советник сейчас недоступен, поэтому даю краткую сводку по правилам игры."]
    if any(w in low for w in ("бюджет", "налог", "деньг", "долг", "расход")):
        lines.append(
            f"Казна: {cs['cash']:.1f} {sym} млрд. Годовой баланс: {bud['balance'] * 365:+.1f} {sym} млрд "
            f"(доходы {bud['revenue'] * 365:.1f}, расходы {bud['spending'] * 365:.1f}, обслуживание долга {bud['interest'] * 365:.1f}). "
            f"Налоговая нагрузка {cs['tax']:.1f}% ВВП, расходы {spending_total(cs):.1f}% ВВП. "
            "Если расходы превышают доходы, казна пополняется за счёт роста долга."
        )
    elif any(w in low for w in ("строит", "постро", "завод", "инфраструктур", "объект")):
        lines.append(
            "Для строительства откройте регион на карте или панель «Промышленность/Строительство». "
            "Стоимость зависит от ВВП на душу населения страны, а сталь закупается на мировом рынке при нехватке склада. "
            "После запуска стройки её можно ускорить финансированием, приостановить или отменить с частичным возвратом."
        )
    elif any(w in low for w in ("арми", "войск", "производ", "танк", "заказ")):
        lines.append(
            "Военное и гражданское производство идёт по производственным линиям. "
            "Новые объекты (военные заводы, судостроительные верфи) добавляют линии, а сроки зависят от оборонных расходов. "
            "Готовая военная техника автоматически разворачивается как формирование рядом с военным заводом или столицей."
        )
    elif any(w in low for w in ("диплом", "отношен", "договор", "переговор")):
        lines.append(
            "Дипломатия ведётся в чатах с каждой страной или в групповых конференциях. "
            "Предложения ИИ и ваши инициативы превращаются в реальные соглашения: торговые, научные, о ненападении и другие. "
            "Отношения стран зависят от тона переписки, соглашений и ваших действий."
        )
    else:
        lines.append(
            f"Сейчас {state.get('date')}. {cs['name']}: ВВП {cs['gdp']:.0f} {sym} млрд, "
            f"стабильность {cs['stability']:.0f}%, поддержка правительства {cs['gov_support']:.0f}%, "
            f"инфляция {cs['inflation']:.1f}%, безработица {cs['unemployment']:.1f}%. "
            "Следите за балансом бюджета и общественным настроением; свободные приказы можно отдавать кнопкой «⚡ Действия»."
        )
    return "\n".join(lines)


ALLOWED_ACTION_KEYS = {"build", "budget", "produce", "diplomacy", "cancel_build", "none"}


def normalize_ai_actions(parsed: Any, state: dict | None = None) -> list[dict]:
    """Validate and clean the model's action array against the engine allowlist.

    Aliases (``type``/``region_name``/``category``) are mapped first, then every
    entry passes through the same ``sanitize_actions`` path as player orders, so
    the model can only ever propose structured actions with allowlisted fields.
    """
    if isinstance(parsed, dict):
        if isinstance(parsed.get("actions"), list):
            parsed = parsed["actions"]
        elif parsed.get("action"):
            parsed = [parsed]
        else:
            return []
    if not isinstance(parsed, list):
        return []
    mapped: list[dict] = []
    for raw in parsed[:10]:
        if not isinstance(raw, dict):
            continue
        kind = str(raw.get("action") or "").strip().lower()
        if kind not in ALLOWED_ACTION_KEYS:
            continue
        item: dict[str, Any] = {"action": kind, "priority": raw.get("priority")}
        if kind == "build":
            item["building_type"] = raw.get("building_type") or raw.get("type") or ""
            item["region"] = raw.get("region") or raw.get("region_name") or ""
            item["count"] = raw.get("count") or 1
        elif kind == "budget":
            item["field"] = raw.get("field")
            item["value"] = raw.get("value")
            item["mode"] = raw.get("mode")
        elif kind == "produce":
            item["recipe"] = raw.get("recipe") or raw.get("category") or ""
            item["model"] = raw.get("model") or ""
            item["quantity"] = raw.get("quantity") or 1
        elif kind == "diplomacy":
            item["country"] = raw.get("country") or ""
            item["message"] = raw.get("message") or ""
        elif kind == "cancel_build":
            item["building_id"] = raw.get("building_id") or ""
            item["query"] = raw.get("query") or ""
        elif kind == "none":
            item["reason"] = raw.get("reason") or "Действие не распознано"
        mapped.append(item)
    if not mapped:
        return []
    clean = sanitize_actions(mapped, state, limit=10, keep_invalid=False)
    out: list[dict] = []
    for a in clean:
        kind = a.get("action")
        if kind == "build" and not str(a.get("building_type") or "").strip():
            continue
        if kind == "produce" and not str(a.get("recipe") or "").strip():
            continue
        if kind == "diplomacy" and not str(a.get("country") or "").strip():
            continue
        out.append(a)
    return out

async def parse_order(ai: OllamaClient, state: dict, text: str, use_ai: bool = True,
                      request_id: str | None = None) -> dict:
    """Interpret a free-form order. Returns {'actions', 'preview', 'parser', 'notice'}."""
    text = (text or "").strip()
    if not text:
        raise ValueError("Пустой текст приказа")
    if len(text) > 1500:
        text = text[:1500]
    actions: list[dict] = []
    parser = "rules"
    notice = None
    cancelled = False
    rules = rule_parse(state, text)
    rules_meaningful = [a for a in rules if a.get("action") != "none"]
    settings = ai.settings()
    if use_ai and settings.get("ai_enabled", True):
        try:
            res = await ai.chat(action_messages(state, text), model=ai.role_model("diplomacy"), priority=3,
                                request_id=request_id, label="Разбор приказа",
                                options={"temperature": 0.2, "num_predict": 400})
            parsed = extract_json(res.get("content", ""))
            ai_actions = normalize_ai_actions(parsed, state)
            if ai_actions:
                actions = ai_actions
                parser = "ai"
            else:
                notice = "ИИ не вернул распознаваемых действий — использован разбор по правилам."
        except OllamaCancelled:
            cancelled = True
            notice = "Генерация ИИ отменена — использован разбор по правилам."
        except OllamaError as e:
            notice = f"ИИ недоступен ({str(e)[:120]}), использован разбор по правилам."
        except Exception as e:
            notice = f"Ошибка ИИ-разбора ({str(e)[:100]}), использован разбор по правилам."
    if not actions:
        actions = rules if rules_meaningful else rules
    preview = preview_actions(state, actions)
    clarification = clarify_actions(state, text, actions, preview, parser=parser)
    return {"actions": actions, "preview": preview, "parser": parser, "notice": notice,
            "text": text, "cancelled": cancelled, **clarification}


async def refine_order(ai: OllamaClient, state: dict, text: str, use_ai: bool = True,
                       request_id: str | None = None) -> dict:
    """Improve the wording of an order. Never mutates the game state."""
    text = (text or "").strip()
    if not text:
        raise ValueError("Пустой текст приказа")
    if len(text) > 1500:
        text = text[:1500]
    rules = refine_order_rules(state, text)
    settings = ai.settings()
    if not use_ai or not settings.get("ai_enabled", True):
        return {**rules, "notice": None if use_ai else "ИИ отключён — использованы правила."}
    try:
        res = await ai.chat(refine_messages(state, text), model=ai.role_model("diplomacy"),
                            priority=3, request_id=request_id, label="Улучшение формулировки",
                            options={"temperature": 0.25, "num_predict": 300})
        parsed = extract_json(res.get("content", ""))
        cand = ""
        if isinstance(parsed, dict):
            cand = str(parsed.get("text") or parsed.get("order") or "")
        elif isinstance(parsed, str):
            cand = parsed
        cand = re.sub(r"\s+", " ", cand).strip()
        low = cand.lower()
        if (cand and len(cand) <= 1500 and "<script" not in low
                and "javascript:" not in low and "\x00" not in cand):
            actions = [a for a in rule_parse(state, cand) if a.get("action") != "none"]
            return {"text": cand, "changed": cand != text, "parser": "ai",
                    "actions": actions, "notice": None}
        return {**rules, "notice": "Модель вернула непригодную формулировку — использованы правила."}
    except OllamaCancelled:
        return {**rules, "cancelled": True, "notice": "Генерация отменена — использованы правила."}
    except OllamaError as e:
        return {**rules, "notice": f"ИИ недоступен ({str(e)[:120]}), использованы правила."}
    except Exception as e:
        return {**rules, "notice": f"Ошибка ИИ ({str(e)[:100]}), использованы правила."}


async def generate_ai_event(ai: OllamaClient, state: dict, cc: str | None = None,
                            priority: int = 4, request_id: str | None = None) -> dict | None:
    cc = cc or state["player"]
    if cc not in state["countries"]:
        raise ValueError("Неизвестная страна")
    res = await ai.chat(event_messages(state, cc), model=ai.role_model("events"), priority=priority,
                        request_id=request_id, label="Критическое событие",
                        options={"temperature": 0.85, "num_predict": 350})
    parsed = extract_json(res.get("content", ""))
    if not isinstance(parsed, dict) or not parsed.get("title"):
        return None
    ev = events_mod.add_event(state, cc, parsed, source="ai")
    if ev:
        add_journal(state, f"ИИ-мастер: {ev['title']}", kind="event")
    return ev
