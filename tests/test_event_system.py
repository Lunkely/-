"""Batch event generation, realism filtering, decisions and end-of-turn reporting."""
from __future__ import annotations

import json
from collections import Counter

from conftest import new_game
from server import events, starting_army
from server.world import world
from server.views import client_state


def test_advance_generates_scored_batch_and_operational_report(client):
    new_game(client, "DE")
    response = client.post("/api/game/advance", json={"days": 1, "stop": []})
    result = response.json()
    assert result["ok"] is True, result
    summary = result["summary"]
    generated = summary["news_generation"]
    assert generated["count"] == 0
    assert generated["source"] == "curated"
    events_in_batch = [
        e for e in result["state"]["events"]
        if e.get("source") == "auto" and e.get("day") == result["state"]["day"]
    ]
    assert len(events_in_batch) == generated["count"]
    assert all(0 <= e["realism_score"] <= 100 for e in events_in_batch)
    assert all(e["importance"] <= 2 for e in events_in_batch)
    assert not events_in_batch
    assert summary["operations"]["production_lines"]["capacity"] > 0
    assert "construction" in summary["operations"]
    assert "shortages" in summary["operations"]


def test_generated_batch_filters_unrealistic_events_without_padding(client, game_module):
    new_game(client, "DE")
    with game_module.game.lock:
        state = game_module.game.require_state()
        player = state["player"]
        batch, stats = events.prepare_advance_batch(state, {
            "events": [
                {"country": "XX", "title": "Несуществующая страна", "description": "Слишком короткий тест.", "realism_score": 99},
                {"country": player, "title": "Неправдоподобный заголовок", "description": "Описание для проверки фильтрации.", "realism_score": 12},
                {"country": player, "title": "Региональная транспортная программа", "description": "Правительство рассматривает ремонт нескольких важных транспортных узлов.", "category": "Транспорт", "importance": 5, "realism_score": 93, "choices": []},
                {"country": "FR", "title": "Франция готовит экспортные консультации", "description": "Профильные ведомства начали консультации с торговыми партнёрами.", "category": "Дипломатия", "importance": 3, "realism_score": 91},
            ]
        }, days=1, count=8)
    assert len(batch) == 2
    assert stats["rejected"] == 2
    assert all(item["importance"] <= 2 for item in batch)
    assert sum(item["country"] == player for item in batch) == 1
    assert any(item.get("choices") for item in batch if item["country"] == player)
    assert all(item["realism_score"] >= events.MIN_REALISM_SCORE for item in batch)


def test_event_choice_and_custom_response_are_applied_once(client, game_module, monkeypatch):
    new_game(client, "DE")
    state = game_module.game.require_state()
    for title in ("Изменение бюджета", "Развитие транспорта"):
        events.add_event(state, "DE", {"title": title, "description": "Нужен ответ правительства",
                         "choices": events._default_choices("Экономика")}, source="auto")
    response = client.post("/api/game/advance", json={"days": 1, "stop": []}).json()
    pending = next(
        e for e in response["state"]["events"]
        if e.get("decision_status") == "pending" and e.get("choices")
    )
    choice = pending["choices"][0]
    chosen = client.post(
        f"/api/events/{pending['id']}/decision", json={"choice_id": choice["id"]})
    assert chosen.json()["ok"] is True, chosen.text
    assert chosen.json()["queued"]
    assert next(e for e in chosen.json()["state"]["events"] if e["id"] == pending["id"])["decision_status"] == "pending"
    applied = client.post("/api/game/advance", json={"days": 1}).json()
    resolved = next(e for e in applied["state"]["events"] if e["id"] == pending["id"])
    assert resolved["decision_status"] == "resolved"
    assert resolved["decision"]["title"] == choice["title"]
    duplicate = client.post(
        f"/api/events/{pending['id']}/decision", json={"choice_id": choice["id"]})
    assert duplicate.json()["ok"] is False

    custom_pending = next(
        e for e in applied["state"]["events"]
        if e.get("decision_status") == "pending" and e.get("choices")
    )
    main = game_module
    monkeypatch.setattr(main.ai, "settings", lambda: {"ai_enabled": True, "model": "qwen3.5:latest", "events_model": ""})

    async def fake_chat(*args, **kwargs):
        return {"content": json.dumps({
            "assessment_score": 91,
            "assessment": "Ответ соразмерен событию и не требует недоступных игровых действий.",
            "effects": {"stability": 1.5, "growth": 0.4, "unknown": 999},
            "relation_delta": 2.5,
        }, ensure_ascii=False)}

    monkeypatch.setattr(main.ai, "chat", fake_chat)
    custom = client.post(
        f"/api/events/{custom_pending['id']}/decision",
        json={"custom_text": "Провести дипломатические консультации и подготовить адресную программу."},
    )
    custom_result = custom.json()
    assert custom_result["ok"] is True, custom.text
    decision = custom_result["decision"]
    assert decision["assessment_score"] == 91
    assert decision["effects"]["stability"] == 1.5
    assert "unknown" not in decision["effects"]
    assert decision["relation_delta"] == 2.5


def test_pending_event_remains_visible_after_news_feed_rolls_over(client, game_module):
    new_game(client, "DE")
    with game_module.game.lock:
        state = game_module.game.require_state()
        player = state["player"]
        for index in range(130):
            events.add_event(state, player, {
                "title": f"Обычная публикация {index}",
                "description": "Проверка сохранения видимости старого события.",
            })
        pending = events.add_event(state, player, {
            "title": "Событие, ожидающее решения",
            "description": "Решение должно оставаться доступным после прокрутки новостей.",
            "choices": [
                {"title": "Поддержать консультации"},
                {"title": "Сохранить текущий курс"},
            ],
        })
        for index in range(130):
            events.add_event(state, player, {
                "title": f"Новая публикация {index}",
                "description": "Новые записи вытесняют старые из обычной ленты.",
            })
        view = client_state(state)

    assert pending["id"] in {event["id"] for event in view["events"]}
    assert pending["id"] in {item.get("event_id") for item in view["news"]}


def test_cancelling_advance_targets_its_event_generation_request(client, game_module, monkeypatch):
    new_game(client, "DE")
    cancelled = []
    monkeypatch.setattr(
        game_module.ai, "cancel",
        lambda request_id: cancelled.append(request_id) or {"cancelled": [request_id]},
    )

    async def fake_generate(ai, state, days, request_id=None):
        assert request_id and request_id.startswith("advance-events-")
        await game_module.game_cancel()
        return [], {"source": "curated", "count": 0}

    monkeypatch.setattr(game_module.ai_service, "generate_advance_events", fake_generate)
    response = client.post("/api/game/advance", json={"days": 1, "stop": []})

    assert response.json()["ok"] is True, response.text
    assert len(cancelled) == 1
    assert cancelled[0].startswith("advance-events-")


def test_starting_army_is_composite_and_weighted_toward_hostile_borders(client, game_module):
    new_game(client, "DE")
    state = game_module.game.require_state()
    formations = state["units"]
    front = [unit for unit in formations if unit.get("deployment") == "border"]
    sectors = starting_army._border_sectors(state, world)["DE"]
    counts = Counter(unit["border_country"] for unit in front)

    assert len(formations) >= 12
    assert set(counts) == set(sectors)
    assert all(unit.get("composition") and unit.get("personnel", 0) > 0 for unit in formations)
    assert all(unit.get("zone") in range(len(world.zones)) for unit in formations)
    assert all(unit.get("region") in state["regions"] for unit in formations)
    assert all(unit["quantity"] == 1 for unit in formations)
    assert len({part["kind"] for unit in formations for part in unit["composition"]}) >= 4
    assert sum(unit["personnel"] for unit in formations) == round(state["countries"]["DE"]["staff"] * 0.30)

    relations = {neighbor: starting_army._relation(state, "DE", neighbor) for neighbor in sectors}
    hostile = min(relations, key=relations.get)
    friendly = max(relations, key=relations.get)
    assert relations[hostile] < relations[friendly]
    assert counts[hostile] > counts[friendly]

    limited = starting_army._allocate_border_groups(
        2, ["A", "B", "C"], {"A": 10, "B": 50, "C": 90},
    )
    assert limited == {"A": 1, "B": 1}
