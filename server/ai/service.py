"""AI orchestration: diplomats, advisor, free actions and gamemaster events.

The LLM only proposes structured content; all state changes go through engine functions.
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import re
from typing import Any, AsyncIterator

from .actions import (ACTION_FIELDS, ALLOWED_ACTION_KEYS, clarify_actions, preview_actions, refine_order_rules, rule_parse,
                      sanitize_actions, find_region, find_building_type, find_country)
from .ollama import QUICK_OPTIONS, OllamaClient, OllamaCancelled, OllamaError
from ..construction import catalog as building_catalog
from .prompts import (action_messages, advisor_messages, country_interests, country_snapshot,
                     diplomat_messages, advance_event_messages, event_messages,
                     event_response_messages, extract_json, memory_messages, refine_messages)
from .. import diplomacy, events as events_mod
from ..config import ADVISOR_BUDGET_SECONDS, MESSAGE_BUDGET_SECONDS, MESSAGE_MODEL_TIMEOUT_SECONDS
from ..lifecycle import add_journal, add_news
from ..simulation import _snapshot

_log = logging.getLogger("meridian.ai")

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
    """Fast, deterministic reply that still sounds like the responding country.

    This is the safety net for the 10-second budget: it uses the same national
    priorities as the model prompt, reacts to the topic and the relation score,
    and is generated in microseconds.
    """
    player = state["player"]
    cs = state["countries"][responder]
    pname = state["countries"][player]["name"]
    rel = _clamp(float((cs.get("relations") or {}).get(player, 50.0)), 0.0, 100.0)
    name = str(cs.get("name") or responder)
    government = str(cs.get("government") or "")
    leader = str(cs.get("leader") or cs.get("gov_leader") or "")
    identity = f"{name} (правительство: {government})" if government else name
    interests = country_interests(state, responder, player)

    last = next((m for m in reversed(chat.get("messages", [])) if m.get("role") == "player"), None)
    text = str((last or {}).get("text", "")).lower()
    positives = sum(1 for w in POSITIVE_WORDS if w in text)
    negatives = sum(1 for w in NEGATIVE_WORDS if w in text)
    prior = [m.get("text", "").lower() for m in chat.get("messages", []) if m.get("role") == "player"][:-1]
    topic = next((label for part in [text, *reversed(prior[-3:])]
                  for pattern, label in [(r"нефт", "нефти"), (r"газ", "газа"), (r"угл", "угля"),
                                         (r"стали|сталь", "стали")]
                  if re.search(pattern, part)), None)

    if re.fullmatch(r"\s*(привет(?:ствую)?|здравствуй(?:те)?|добрый (день|вечер)|доброе утро|hello|hi)[ !?.]*", text):
        if rel < 60:
            reply = f"Здравствуйте. Говорит {identity}. Что вы хотите обсудить?"
        else:
            reply = f"Привет! {name} на связи. Что обсудим сегодня?"
        if topic:
            reply += f" Продолжим разговор о поставках {topic}?"
        delta, relation = 0, "приветствие"
    elif re.search(r"перемири|прекращени.{0,3} огня|мирн.{0,3} переговор", text):
        reply = (f"{name} рассмотрит прекращение огня при взаимных гарантиях. "
                 "На какой срок вы его предлагаете и кто будет следить за соблюдением договорённости?")
        delta, relation = 0, "переговоры о мире"
    elif re.search(r"санкци", text):
        reply = (f"{name} не применяет ограничения автоматически: для нас важны {interests}. "
                 "Какие именно меры вы предлагаете пересмотреть и при каких условиях?")
        delta, relation = 0, "санкции"
    elif topic and (re.search(r"нефт|газ|угл|стал[ьи]|постав|цен|объ[её]м", text) or re.search(r"\d", text)):
        detail = "срок поставки и валюту расчётов" if re.search(r"\d", text) else "объём и предлагаемую цену"
        reply = (f"По поставкам {topic} {name} исходит из приоритета «{interests}». "
                 f"Уточните {detail}.")
        delta, relation = 0, "поставки " + topic
    elif re.search(r"как дела|как вы|как у вас", text):
        reply = (f"У {name} дела идут своим чередом: в фокусе {interests}. "
                 "Как обстоят дела у вас?" if rel >= 60 else
                 f"{identity} на связи. Предлагаю перейти к повестке: {interests}.")
        delta, relation = 0, "диалог"
    elif negatives > positives:
        reply = (f"В {name} внимательно изучили обращение {pname}, но тон вызывает вопросы. "
                 f"Мы продолжим диалог только с учётом {interests} и взаимного уважения.")
        delta, relation = -2.0, "напряжённость"
    elif positives > 0:
        reply = (f"{name} с интересом восприняла инициативу {pname}. "
                 f"Обсудим конкретные параметры, исходя из приоритета «{interests}»"
                 + (f" и позиции {leader}." if leader else "."))
        delta, relation = 1.5, "интерес к диалогу"
    elif "?" in text or "?" in str((last or {}).get("text", "")):
        reply = (f"Позиция {name}: мы будем исходить из «{interests}» и текущих отношений с {pname}. "
                 "Какое конкретное решение вы предлагаете?")
        delta, relation = 0.3, "консультации"
    else:
        reply = (f"{identity} ждёт конкретного предложения от {pname}. "
                 f"Наш приоритет — {interests}. Что именно вы хотите обсудить?")
        delta, relation = 0.0, "нейтралитет"
    memory_note = f"Контакт с {pname}: {relation}; приоритет «{interests}» (быстрый ответ без модели)"
    return {
        "reply": reply, "relation_delta": delta, "memory_note": memory_note, "proposal": None,
        "fallback": True, "model": "fallback", "thinking": "",
    }


def build_diplomat_fallback_note(state: dict, responder: str) -> None:
    pass


def _salvage_reply_json(raw: str) -> dict | None:
    """Recover a complete reply from JSON cut off by the token limit.

    A truncated object is still useful: the ``reply`` field usually arrives
    first and is fully formed.  Dropping it would force a template answer even
    though the model did produce a valid, country-specific message.
    """
    if not raw or not raw.lstrip().startswith("{"):
        return None
    m = re.search(r'"reply"\s*:\s*"((?:\\.|[^"\\])*)"', raw)
    if not m:
        return None
    try:
        text = json.loads('"' + m.group(1) + '"')
    except Exception:
        return None
    if not text or not text.strip():
        return None
    out: dict = {"reply": text[:3000], "relation_delta": 0, "proposal": None}
    m_rel = re.search(r'"relation_delta"\s*:\s*(-?\d+)', raw)
    if m_rel:
        out["relation_delta"] = int(m_rel.group(1))
    m_note = re.search(r'"memory_note"\s*:\s*"((?:\\.|[^"\\])*)"', raw)
    if m_note:
        try:
            out["memory_note"] = json.loads('"' + m_note.group(1) + '"')[:300]
        except Exception:
            pass
    return out


def apply_diplomat_result(state: dict, chat: dict, responder: str, parsed: dict | None, raw_text: str = "",
                          model: str = "fallback", fallback: bool = False, thinking: str = "") -> dict:
    """Validate a parsed LLM reply and apply its safe effects through engine functions."""
    player = state["player"]
    cs = state["countries"][responder]
    if not isinstance(parsed, dict):
        parsed = {}
    reply = str(parsed.get("reply") or raw_text or "").strip()
    if reply.startswith(("{", "[", "```")) or ("<think>" in reply and "</think>" not in reply):
        reply = ""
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
    memory_note = str(parsed.get("memory_note") or "")[:300]
    proposal = diplomacy.validate_proposal(state, chat, responder, parsed.get("proposal"))
    if proposal is not None:
        _clear_pending_proposals(state, chat, responder)
        proposal["status"] = "proposed"
    msg = diplomacy.add_message(
        state, chat["id"], responder, reply, role="country", proposal=proposal,
        meta={"model": model, "fallback": fallback},
    )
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

    # A single deadline covers endpoint discovery, queue wait and generation.
    # Whatever happens, the player sees a complete reply in under 10 seconds.
    cancelled = False
    quick_options = {
        "num_ctx": QUICK_OPTIONS["num_ctx"],
        "num_predict": max(200, min(int(settings.get("num_predict", 512)), 260)),
    }
    try:
        async with asyncio.timeout(MESSAGE_BUDGET_SECONDS):
            if use_ai and not stream:
                try:
                    res = await ai.chat(
                        messages, model=chosen_model, priority=priority,
                        request_id=request_id, label=label, options=quick_options,
                        think=False, timeout=MESSAGE_MODEL_TIMEOUT_SECONDS, retries=0,
                    )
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
                try:
                    async for ev in ai.stream(
                        messages, model=chosen_model, priority=priority,
                        request_id=request_id, label=label, options=quick_options,
                        think=False, timeout=MESSAGE_MODEL_TIMEOUT_SECONDS, retries=0,
                    ):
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
            else:
                used_fallback = True
                ai_error = "ИИ отключён в настройках"
    except TimeoutError:
        # Discard a half-generated JSON reply: the deterministic fallback is
        # both faster and guaranteed to be well-formed.
        raw, thinking = "", ""
        used_fallback = True
        ai_error = f"Модель не ответила за {MESSAGE_BUDGET_SECONDS:g} с"
    if cancelled:
        yield {"type": "cancelled", "error": "Генерация отменена"}
        return

    parsed = extract_json(raw) if raw else None
    if not isinstance(parsed, dict) or not parsed.get("reply"):
        salvaged = _salvage_reply_json(raw)
        if salvaged:
            parsed = salvaged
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
    if ai_error and "не ответила" in ai_error:
        final["meta"]["timeout"] = True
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
    budget = min(ADVISOR_BUDGET_SECONDS, float(settings.get("timeout") or 60))
    messages = advisor_messages(state, question)
    # Persist user's question first.
    adv = state.setdefault("advisor", {"messages": []})
    adv.setdefault("messages", []).append({"role": "user", "text": question, "day": state["day"]})
    text = ""
    meta: dict[str, Any] = {"model": chosen_model, "fallback": False}
    cancelled = False
    timed_out = False
    quick_options = {
        "num_ctx": QUICK_OPTIONS["num_ctx"],
        "num_predict": max(200, min(int(settings.get("num_predict", 512)), 260)),
    }
    try:
        async with asyncio.timeout(budget):
            if settings.get("ai_enabled", True):
                try:
                    if stream:
                        async for ev in ai.stream(
                            messages, model=chosen_model, priority=1,
                            request_id=request_id, label="Советник", options=quick_options,
                            think=False, timeout=budget, retries=0,
                        ):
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
                        res = await ai.chat(
                            messages, model=chosen_model, priority=1,
                            request_id=request_id, label="Советник", options=quick_options,
                            think=False, timeout=budget, retries=0,
                        )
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
    except TimeoutError:
        timed_out = True
        text = ""
        meta["ai_error"] = f"Модель не ответила за {budget:g} с"
    if cancelled:
        meta["cancelled"] = True
        adv["messages"].append({"role": "assistant", "text": "Генерация отменена.",
                                "day": state["day"], "meta": meta})
        if len(adv["messages"]) > 120:
            adv["messages"] = adv["messages"][-120:]
        yield {"type": "cancelled", "error": "Генерация отменена"}
        return
    if timed_out:
        meta["timeout"] = True
    text = re.sub(r"", "", text, flags=re.S | re.I).strip()
    if not text or meta.get("ai_error"):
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
    sym = cs.get("currency","USD")
    low = question.lower()
    lines = ["Сводка игрового движка."]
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
            f"Ваши национальные приоритеты: {country_interests(state, state['player'])}. "
            "Следите за балансом бюджета и общественным настроением; свободные приказы можно отдавать кнопкой «⚡ Действия»."
        )
    return "\n".join(lines)





def normalize_ai_actions(parsed: Any, state: dict | None = None, *, original: str = "") -> list[dict]:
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
        if kind in ("initiative", "invite", "campaign", "civic"):
            item.update({field: raw.get(field) for field in ACTION_FIELDS[kind]})
            if original and len(parsed) == 1 and kind == "initiative":
                item["topic"] = original
        elif kind == "build":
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
            item["reason"] = raw.get("reason") or "Уточните цель"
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


def _order_schema() -> dict:
    variants = []
    for kind, fields in ACTION_FIELDS.items():
        if kind == "none":
            continue
        properties = {"action": {"type": "string", "enum": [kind]}}
        for key in sorted(fields):
            properties[key] = {"type": "number" if key in ("count", "quantity", "value") else "string"}
        if kind == "initiative":
            properties["category"]["enum"] = ["Общество", "Политика", "Транспорт", "Экономика", "Технологии", "Экология", "Мир"]
        variants.append({"type": "object", "properties": properties, "additionalProperties": False,
                         "required": ["action", *sorted(fields - {"building_id", "model"})]})
    return {"type": "array", "minItems": 1, "maxItems": 10, "items": {"anyOf": variants}}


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
    settings = ai.settings()
    if use_ai and settings.get("ai_enabled", True) and not any(a["action"] in ("campaign", "civic", "invite") for a in rules):
        try:
            res = await ai.chat(action_messages(state, text), model=ai.role_model("diplomacy"), priority=3,
                                request_id=request_id, label="Разбор приказа",
                                response_schema=_order_schema(), think=False,
                                options={"temperature": 0.2, "num_predict": 400})
            parsed = extract_json(res.get("content", ""))
            ai_actions = normalize_ai_actions(parsed, state, original=text)
            # A partial reply must not silently discard a clause or replace a
            # concrete order with a non-binding discussion of the same subject.
            raw = parsed.get("actions", [parsed]) if isinstance(parsed, dict) else parsed
            complete = isinstance(raw, list) and len(ai_actions) == len(raw) and ai_actions and len(ai_actions) >= len(rules) and all(
                a["action"] != "none" and (a["action"] not in ("campaign", "civic") or a["order"])
                for a in ai_actions)
            if complete and not any(
                proposed["action"] == "initiative" and fallback["action"] != "initiative"
                for proposed, fallback in zip(ai_actions, rules)
            ):
                actions = ai_actions
                parser = "ai"
            else:
                notice = "Подготовлен вариант по правилам игры."
        except OllamaCancelled:
            cancelled = True
            notice = "Генерация ИИ отменена — использован разбор по правилам."
        except OllamaError as e:
            notice = "Локальная модель недоступна. Приказ разобран по правилам."
        except Exception as e:
            notice = "Приказ разобран по правилам."
    if not actions:
        actions = sanitize_actions(rules, state)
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


async def generate_advance_events(ai: OllamaClient, state: dict, days: int,
                                  request_id: str | None = None) -> tuple[list[dict], dict]:
    """Generate one bounded batch per time advance, with curated fallback on model failure."""
    count = events_mod.advance_event_count(state, days)
    settings = ai.settings()

    def fallback(warning: str | None = None) -> tuple[list[dict], dict]:
        items = []
        return items, {
            "source": "curated",
            "count": len(items),
            "target": count,
            "accepted_by_model": 0,
            "rejected": 0,
            "minimum_realism_score": events_mod.MIN_REALISM_SCORE,
            "warning": warning,
        }

    if not settings.get("ai_enabled", True):
        return fallback("ИИ отключён; использованы контекстные события движка.")
    try:
        result = await ai.chat(
            turn_messages(state, days, count),
            model=ai.role_model("events"),
            priority=4,
            request_id=request_id,
            label="Сводка хода",
            response_schema={"type": "object", "required": ["events"], "properties": {
                "events": {"type": "array", "maxItems": count, "items": {
                    "type": "object", "required": ["country", "title", "description", "realism_score"],
                    "properties": {"country": {"type": "string"}, "title": {"type": "string"},
                                   "description": {"type": "string"}, "category": {"type": "string"},
                                   "realism_score": {"type": "integer"}, "importance": {"type": "integer"}}}}}},
            options={"temperature": 0.78, "num_predict": 1000 if days <= 7 else 1800},
            think=False,
        )
    except OllamaCancelled:
        return fallback("Генерация ИИ отменена; использованы контекстные события движка.")
    except OllamaError as exc:
        return fallback("Локальная модель недоступна. Сводка составлена по журналу хода.")
    except Exception as exc:
        _log.exception("Не удалось сгенерировать события хода")
        return fallback("Сводка составлена по журналу хода.")

    parsed = extract_json(result.get("content", ""))
    if not isinstance(parsed, dict) or not isinstance(parsed.get("events"), list):
        return fallback("Модель вернула неполный формат; использованы контекстные события движка.")
    items, stats = events_mod.prepare_advance_batch(state, parsed, days, count)
    stats["source"] = "ai" if items else "curated"
    stats["count"] = len(items)
    stats["warning"] = None
    return items, stats


async def evaluate_custom_event_response(ai: OllamaClient, state: dict, event: dict,
                                         response: str, request_id: str | None = None) -> dict:
    if not ai.settings().get("ai_enabled", True):
        raise OllamaError("Для оценки собственного варианта включите Ollama в настройках ИИ")
    result = await ai.chat(
        event_response_messages(state, event, response),
        model=ai.role_model("events"),
        priority=2,
        request_id=request_id,
        label=f"Оценка решения · {event.get('title', 'событие')}",
        options={"temperature": 0.2, "num_predict": 300},
        think=False,
    )
    parsed = extract_json(result.get("content", ""))
    if not isinstance(parsed, dict) or "assessment_score" not in parsed:
        raise OllamaError("Модель не смогла оценить собственный вариант решения")
    return parsed


def turn_messages(state, days, count):
    from .prompts import story_messages
    for event in state.get("events", []):
        if event.get("source")=="story" and event["day"] > state["day"]-days:
            return story_messages(state, event)
    return advance_event_messages(state, days, count)


async def map_proposal(ai, state, text, ids, request_id):
    from .prompts import map_messages
    if not isinstance(ids,list) or not ids or len(ids)>80 or any(i not in state["countries"][state["player"]]["regions"] for i in ids):
        raise ValueError("Проверьте выбранные регионы")
    fields = {"name":{"type":"string"}, "capital_region_id":{"type":"string","enum":ids},
              "region_ids":{"type":"array","items":{"type":"string","enum":ids}}}
    try:
        result = await ai.chat(map_messages(state,text,ids), model=ai.role_model("diplomacy"),
                  request_id=request_id, label="Редактор карты", think=False, timeout=15, retries=0,
                  response_schema={"type":"object","properties":fields,"required":list(fields),"additionalProperties":False})
    except OllamaCancelled:
        raise ValueError("Разбор отменён")
    except OllamaError:
        return None
    data = extract_json(result.get("content",""))
    if not isinstance(data,dict) or set(data)!=set(fields) or data["region_ids"]!=ids or data["capital_region_id"] not in ids:
        return None
    if not isinstance(data["name"],str) or data["name"].casefold() not in text.casefold():
        return None
    if "перв" in text.lower() and data["capital_region_id"] != ids[0]:
        return None
    return dict(action="create_polity", **data)
