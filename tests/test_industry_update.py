"""Integration coverage for multi-turn state added to existing saves."""
import json

import pytest

from conftest import submit_and_process, new_game
from server import construction, diplomacy, economy, fleet, production, technology


def test_queue_materials_and_retool(client, game_module):
    new_game(client, "DE")
    st = game_module.game.require_state()
    cs = st["countries"]["DE"]
    cs["cash"] = 100000
    cs["resources"]["timber"]["stock"] = 500
    pending = production.create_order(st, "DE", "furniture", quantity=80)
    assert pending["status"] == "queued"
    assert cs["resources"]["timber"]["stock"] == 260
    assert pending["total_days"] == production.estimate_order(st, "DE", "furniture")["days"] * 80
    production.production_step(st)
    assert pending["days_left"] == pending["total_days"]
    production.cancel_order(st, pending["id"])
    assert cs["resources"]["timber"]["stock"] == pytest.approx(500)
    assert cs["cash"] == pytest.approx(100000)
    b = construction.start_building(st, "DE", "civil_factory", 11.57, 48.14)
    b["days_left"] = 1
    construction.construction_step(st)
    assert b["status"] == "active"
    pending = production.create_order(st, "DE", "furniture", quantity=2)
    res = submit_and_process(client, f"/api/construction/{b['id']}/retool",json={"type":"furniture_factory"})
    assert res.json()["ok"], res.text[:150]
    cs = st["countries"]["DE"]
    b = next(x for x in st["buildings"] if x["id"] == b["id"])
    pending = next(x for x in st["production"]["orders"] if x["id"] == pending["id"])
    assert b["status"] == "building"
    b["days_left"] = 1
    construction.construction_step(st)
    production.production_step(st)
    assert pending["status"] == "active"
    economy.player_step(st)
    assert cs["industrial_jobs"] >= b["jobs"] + pending["manpower"]
    before = cs["resources"]["consumer"]["stock"]
    pending["days_left"] = 1
    production.production_step(st)
    assert cs["resources"]["consumer"]["stock"] == pytest.approx(before+24, abs=.0001)


def test_capacity_and_technology(client, game_module):
    new_game(client, "DE")
    st = game_module.game.require_state()
    cs = st["countries"]["DE"]
    cs["cash"] = 100000
    st["production"]["capacity_base"] = 1
    first = production.create_order(st, "DE", "consumer")
    next_order = production.create_order(st, "DE", "consumer")
    assert next_order["status"] == "queued"
    first["days_left"] = 1
    production.production_step(st)
    assert next_order["status"] == "queued"
    production.production_step(st)
    assert next_order["status"] == "active"
    for kind in ("drone","air_defense","missile","launcher","ship","infantry"):
        models = fleet.options(st, "DE", kind)
        assert len(models) >= 4
        for m in models:
            if m.get("requires"):
                assert technology.tx(m["requires"])
    for kind, minimum in [("drone",100),("air_defense",50)]:
        names = {fleet.row_fields(r)["name"] for c in fleet.DATA.values() for r in c.get(kind, [])}
        assert len(names) >= minimum
    model = next(m for m in fleet.options(st, "DE", "tank") if m["name"] == "Рубеж II")
    with pytest.raises(ValueError):
        production.create_order(st, "DE", "tank", model["name"])
    technology.ensure_country(st,"DE")["researched"].append(model["requires"])
    assert production.create_order(st, "DE", "tank", model["name"])["model"] == "Рубеж II"


def test_incoming_and_history(client, game_module):
    new_game(client, "DE")
    st = game_module.game.require_state()
    st["day"] = 14
    msg = diplomacy.incoming_step(st)
    assert msg["proposal"]["status"] == "proposed"
    assert diplomacy.incoming_step(st) is None
    chat = diplomacy.ensure_bilateral(st, msg["sender"])
    assert diplomacy.confirm_agreement(st,chat["id"],msg["id"])["status"] == "active"
    st["day"] = 28
    st["conflicts"] = {"1":{"country":"RU"}}
    warning = diplomacy.incoming_step(st)
    assert warning["sender"] == "RU" and not warning["proposal"]


def test_edit_advisor_pair(client, game_module):
    new_game(client, "DE")
    client.post("/api/ai/settings", json={"settings":{"ai_enabled":False}})
    def ask(question, **fields):
        data = {"question":question, **fields}
        return json.loads(client.post("/api/advisor/ask", json=data).text.strip())
    assert ask("Бюджет")["meta"]["ai_error"]
    ask("Строительство")
    ask("Доходы", index=1, mode="edit", original="Бюджет")
    ask("Доходы", index=1, mode="retry", original="Доходы")
    def history():
        return client.get("/api/advisor").json()["advisor"]["messages"]
    assert [m["text"] for m in history()[1::2]] == ["Доходы","Строительство"]
    assert ask("test", index=1, mode="edit", original="Бюджет")["type"] == "error"
    assert client.post("/api/advisor/message",json={"index":1,"original":"Доходы"}).json()["ok"]
    assert len(history()) == 3 and history()[1]["text"] == "Строительство"
