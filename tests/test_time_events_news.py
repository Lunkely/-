"""Core 1.0-rc package 3: time advance, events, news and journal integrity."""
from __future__ import annotations

import copy

from conftest import new_game
from server import economy, events, scenarios
from server.validation import validate_state


def _state(client):
    r = client.get("/api/game/state")
    assert r.status_code == 200, r.text[:300]
    return r.json()


def _event_mods(st, source="event:Испытание эффектов"):
    return [m for m in st.get("modifiers", []) if m.get("source") == source]


def test_event_effects_apply_to_state_and_expire(client, game_module):
    new_game(client, "DE")
    gm = game_module.game
    with gm.lock:
        st = gm.require_state()
        base = copy.deepcopy(st)
        cs = st["countries"]["DE"]
        rel_fr0 = float(cs["relations"].get("FR", 50.0))
        fr_de0 = float(st["countries"]["FR"]["relations"].get("DE", 50.0))
        ev = events.add_event(st, "DE", {
            "title": "Испытание эффектов",
            "description": "Событие проверяет все поддерживаемые эффекты.",
            "category": "Общество",
            "importance": 3,
            "growth": 0.5,
            "inflation": 0.4,
            "stability": -2.0,
            "life": 1.5,
            "support": 2.5,
            "unemployment": -1.2,
            "relation_all": 0.5,
            "duration": 30,
            "lon": 13.4,
            "lat": 52.5,
        }, source="test")
        assert ev["id"].startswith("ev-")
        assert ev["title"] == "Испытание эффектов"
        assert ev["description"] == ev["text"]
        assert ev["importance"] == 3 and ev["lon"] == 13.4 and ev["lat"] == 52.5
        for key, expected in (("growth", 0.5), ("inflation", 0.4), ("stability", -2.0),
                              ("life", 1.5), ("support", 2.5), ("unemployment", -1.2),
                              ("relation_all", 0.5)):
            assert abs(float(ev["effects"][key]) - expected) < 1e-9, (key, ev["effects"])
        assert st["events"][0] is ev
        assert any(n["title"] == ev["title"] and n["lon"] == 13.4 and n["lat"] == 52.5
                   for n in st["news"])
        assert any("Испытание эффектов" in j["text"] for j in st["journal"])
        mods = _event_mods(st)
        fields = {m["field"]: float(m["delta"]) for m in mods}
        for key, expected in (("growth", 0.5), ("inflation", 0.4), ("stability", -2.0),
                              ("life", 1.5), ("support", 2.5), ("unemployment", -1.2)):
            assert abs(fields[key] - expected) < 1e-9, fields
        assert len(mods) == 6
        assert all(m["expires_day"] == st["day"] + 30 for m in mods)
        assert abs(cs["relations"]["FR"] - min(100.0, round(rel_fr0 + 0.5, 1))) < 0.11
        assert abs(st["countries"]["FR"]["relations"]["DE"] - min(100.0, round(fr_de0 + 0.5, 1))) < 0.11

        # Compare identical states one day later with and without the event modifiers.
        without = base
        economy.player_step(without)
        economy.player_step(st)
        c_ev = st["countries"]["DE"]
        c_no = without["countries"]["DE"]
        assert economy._mods(st, "DE", "life") > 0
        assert c_ev["gov_support"] > c_no["gov_support"] + 0.005
        assert c_ev["unemployment"] < c_no["unemployment"] - 0.0005
        assert c_ev["life"] > c_no["life"] + 0.0002
        assert c_ev["gdp"] > c_no["gdp"] + 0.001
        assert c_ev["stability"] < c_no["stability"] - 0.001
        validate_state(st, repair=False, context="event effects")

        # Expired modifiers are cleaned up by the next daily tick.
        st["day"] = 30
        economy.player_step(st)
        assert _event_mods(st) == []
        assert economy._mods(st, "DE", "life") == 0.0


def test_add_event_sanitizes_invalid_payload_and_uses_fallbacks(client, game_module):
    new_game(client, "DE")
    gm = game_module.game
    with gm.lock:
        st = gm.require_state()
        rels_before = copy.deepcopy(st["countries"]["DE"]["relations"])
        ev = events.add_event(st, "DE", {
            "title": "Модель прислала мусор",
            "description": None,
            "category": "Неизвестная категория",
            "importance": "4.0",
            "growth": "oops",
            "inflation": float("nan"),
            "stability": "NaN",
            "life": True,
            "support": "2.5",
            "unemployment": "-1",
            "relation_all": "плохо",
            "duration": "abc",
            "lon": 999,
            "lat": "bad",
        }, source="ai")
        assert ev and ev["importance"] == 4
        assert ev["category"] == "Мир"
        assert ev["duration"] == 60
        assert ev["growth"] == 0.0 and ev["inflation"] == 0.0 and ev["stability"] == 0.0
        assert ev["life"] == 0.0 and ev["support"] == 2.5 and ev["unemployment"] == -1.0
        assert ev["relation_all"] == 0.0
        assert -180.0 <= ev["lon"] <= 180.0 and -90.0 <= ev["lat"] <= 90.0
        assert ev["lon"] != 999
        applied = ev["effects"]
        assert "life" not in applied and "growth" not in applied and "relation_all" not in applied
        assert abs(applied["support"] - 2.5) < 1e-9 and abs(applied["unemployment"] + 1.0) < 1e-9
        mods = [m for m in st["modifiers"] if m.get("source") == "event:Модель прислала мусор"]
        assert {m["field"] for m in mods} == {"support", "unemployment"}
        assert st["countries"]["DE"]["relations"] == rels_before
        assert events.add_event(st, "DE", "not-a-dict") == {}
        assert events.add_event(st, "XX", {"title": "Нет страны"}) == {}
        validate_state(st, repair=False, context="sanitized event")

        # EVENT_POOL contains stop-worthy events and preserves life effects.
        assert any(int(e.get("importance", 1)) >= 4 for e in events.EVENT_POOL)
        sick = next(e for e in events.EVENT_POOL if e["title"] == "Сезонная вспышка заболеваемости")
        ev2 = events.add_event(st, "DE", sick, source="world")
        assert ev2["life"] == -0.1 and abs(ev2["effects"]["life"] + 0.1) < 1e-9
        assert any(m["field"] == "life" and abs(float(m["delta"]) + 0.1) < 1e-9
                   for m in st["modifiers"] if m.get("source") == "event:Сезонная вспышка заболеваемости")


def test_scripted_scenario_events_apply_once_and_survive_save_load_rollback(client, game_module):
    new_game(client, "DE")
    orig_id = client.get("/api/health").json()["save_id"]
    gm = game_module.game
    with gm.lock:
        st = gm.require_state()
        cs = st["countries"]["DE"]
        cs["cash"] = 500.0
        st["scripted_events"] = [{
            "day": 1, "date": st["date"], "title": "Сценарный кризис",
            "text": "Проверка сценарного события.", "category": "Кризис", "importance": 4,
            "country": "DE",
            "effects": {"stability": -2.5, "gov_support": -1.5, "gdp": 2.0,
                        "cash": 12.5, "inflation": 0.3, "life": 0.5},
            "fired": False,
        }]
        events.add_event(st, "DE", {
            "title": "Модификатор для отката", "description": "Длительный эффект для проверки снимков.",
            "importance": 2, "growth": 0.4, "life": 0.5, "duration": 30,
        }, source="test")

        # Unit check of the exact scripted effects on an identical copy at day 1.
        probe = copy.deepcopy(st)
        probe["day"] = 1
        pcs = probe["countries"]["DE"]
        fx = float(pcs.get("fx", 1.0))
        gdp0, sup0, stab0, cash0, infl0, life0 = (
            float(pcs["gdp"]), float(pcs["gov_support"]), float(pcs["stability"]),
            float(pcs["cash"]), float(pcs["inflation"]), float(pcs["life"]),
        )
        fired = scenarios.events_step(probe)
        assert len(fired) == 1 and fired[0]["title"] == "Сценарный кризис"
        pev = fired[0]
        assert pev["source"] == "scenario" and pev["importance"] == 4
        assert pev["description"] == pev["text"] == "Проверка сценарного события."
        assert -180.0 <= pev["lon"] <= 180.0 and -90.0 <= pev["lat"] <= 90.0
        assert abs(pev["effects"]["stability"] + 2.5) < 1e-9
        assert abs(pev["effects"]["gov_support"] + 1.5) < 1e-9
        assert abs(pev["effects"]["gdp"] - 2.0) < 1e-9
        assert abs(pev["effects"]["cash"] - 12.5) < 1e-9
        assert abs(pcs["stability"] - max(0.0, min(100.0, stab0 - 2.5))) < 1e-6
        assert abs(pcs["gov_support"] - max(0.0, min(100.0, sup0 - 1.5))) < 1e-6
        assert abs(pcs["gdp"] - round(gdp0 * 1.02, 2)) < 1e-6
        assert abs(pcs["gdp_usd"] - round(pcs["gdp"] / fx, 2)) < 1e-6
        assert abs(pcs["cash"] - round(cash0 + 12.5, 2)) < 1e-6
        assert abs(pcs["inflation"] - round(max(-20.0, min(500.0, infl0 + 0.3)), 2)) < 1e-6
        assert abs(pcs["life"] - round(max(25.0, min(100.0, life0 + 0.5)), 1)) < 1e-6
        assert probe["scripted_events"][0]["fired"] is True
        assert scenarios.events_step(probe) == []
        assert len([e for e in probe["events"] if e["title"] == "Сценарный кризис"]) == 1
        assert len([n for n in probe["news"] if n["title"] == "Сценарный кризис"]) == 1
        assert any("Сценарное событие: Сценарный кризис" in j["text"] for j in probe["journal"])

    snap = client.post("/api/game/snapshot", json={"label": "До сценарного события"}).json()
    assert snap["ok"] is True, snap
    pre_snap_id = next(s["id"] for s in snap["snapshots"] if s["label"] == "До сценарного события")

    adv = client.post("/api/game/advance", json={"days": 2, "stop": []}).json()
    assert adv["ok"] is True, adv
    assert adv["summary"]["days"] == 2
    assert any(e.get("title") == "Сценарный кризис" for e in adv["summary"]["events"])
    assert any(n.get("title") == "Сценарный кризис" for n in adv["summary"]["new_news"])
    assert adv["state"]["summary"]["days"] == 2
    assert any(e.get("title") == "Сценарный кризис" for e in adv["state"]["events"])

    api_events = client.get("/api/events").json()
    assert api_events["ok"] is True
    api_event = next(e for e in api_events["events"] if e["title"] == "Сценарный кризис")
    assert api_event["source"] == "scenario" and api_event["effects"]["gdp"] == 2.0
    api_news = client.get("/api/news").json()
    assert any(n["title"] == "Сценарный кризис" for n in api_news["news"])

    adv2 = client.post("/api/game/advance", json={"days": 1, "stop": []}).json()
    assert adv2["ok"] is True
    with gm.lock:
        st = gm.require_state()
        assert st["day"] == 3
        assert st["scripted_events"][0]["fired"] is True
        assert len([e for e in st["events"] if e["title"] == "Сценарный кризис"]) == 1
        assert len([n for n in st["news"] if n["title"] == "Сценарный кризис"]) == 1
        assert len([j for j in st["journal"] if "Сценарный кризис" in j["text"]]) == 1
        assert _event_mods(st, "event:Модификатор для отката")
        assert st["summary"]["days"] == 1

    # Independent copy at day 3; advancing it must not mutate the original save.
    sa = client.post("/api/game/save_as", json={"name": "Сценарный снимок"}).json()
    assert sa["ok"] is True and sa["id"] != orig_id
    copy_id = sa["id"]
    adv3 = client.post("/api/game/advance", json={"days": 5, "stop": []}).json()
    assert adv3["ok"] is True and adv3["state"]["day"] == 8

    loaded = client.post("/api/game/load", json={"id": orig_id}).json()
    assert loaded["ok"] is True, loaded
    lst = loaded["state"]
    assert lst["day"] == 3
    assert any(e["title"] == "Сценарный кризис" for e in lst["events"])
    # Reloading restores the archive, but the last turn's feed excludes earlier stories.
    assert not any(n["title"] == "Сценарный кризис" for n in lst["news"])
    assert {n["id"] for n in lst["news"]} == {n["id"] for n in adv2["state"]["news"]}
    assert any(m["source"] == "event:Модификатор для отката" for m in lst["modifiers"])
    assert lst["summary"]["days"] == 1
    with gm.lock:
        st = gm.require_state()
        assert st["scripted_events"][0]["fired"] is True
        assert len([e for e in st["events"] if e["title"] == "Сценарный кризис"]) == 1
        assert len([n for n in st["news"] if n["title"] == "Сценарный кризис"]) == 1
        assert _event_mods(st, "event:Модификатор для отката")
    assert any(e["title"] == "Сценарный кризис" for e in client.get("/api/events").json()["events"])

    # Rollback to the pre-advance snapshot restores events/news/fired and the event modifier.
    rb = client.post("/api/game/rollback", json={"snapshot_id": pre_snap_id}).json()
    assert rb["ok"] is True, rb
    rst = rb["state"]
    assert rst["day"] == 0
    assert not any(e["title"] == "Сценарный кризис" for e in rst["events"])
    assert not any(n["title"] == "Сценарный кризис" for n in rst["news"])
    assert any(e["title"] == "Модификатор для отката" for e in rst["events"])
    assert any(m["source"] == "event:Модификатор для отката" for m in rst["modifiers"])
    with gm.lock:
        st = gm.require_state()
        assert st["scripted_events"][0]["fired"] is False
        assert not any(e["title"] == "Сценарный кризис" for e in st["events"])
        assert not any(n["title"] == "Сценарный кризис" for n in st["news"])
        assert _event_mods(st, "event:Модификатор для отката")

    re_fired = client.post("/api/game/advance", json={"days": 1, "stop": []}).json()
    assert re_fired["ok"] is True
    with gm.lock:
        st = gm.require_state()
        assert st["day"] == 1
        assert st["scripted_events"][0]["fired"] is True
        assert len([e for e in st["events"] if e["title"] == "Сценарный кризис"]) == 1
        assert len([n for n in st["news"] if n["title"] == "Сценарный кризис"]) == 1
        assert _event_mods(st, "event:Модификатор для отката")
    # Cleanup the independent copy save (the original stays as current save).
    client.post("/api/game/delete", json={"id": copy_id})


def test_budget_stop_and_new_items_when_news_and_journal_are_full(client, game_module):
    new_game(client, "DE")
    gm = game_module.game
    with gm.lock:
        st = gm.require_state()
        cs = st["countries"]["DE"]
        date = st["date"]
        st["news"] = [{
            "id": f"seed-n-{i}", "day": 0, "date": date, "date_label": date,
            "category": "Мир", "title": f"Старая новость {i}", "text": "архив",
            "country": "DE", "importance": 1, "lon": None, "lat": None,
        } for i in range(400)]
        st["journal"] = [{
            "id": f"seed-j-{i}", "day": 0, "date": date, "date_label": date,
            "kind": "action", "text": f"Старая запись {i}",
        } for i in range(400)]
        cs["cash"] = 0.0
        cs["tax"] = 1.0
        for key in list(cs["spending"].keys()):
            cs["spending"][key] = 20.0
        cs["election_day"] = 1
        cs["election_interval"] = 4
        seed_news_ids = {n["id"] for n in st["news"]}
        seed_journal_ids = {j["id"] for j in st["journal"]}

    adv = client.post("/api/game/advance", json={"days": 5, "stop": ["budget"]}).json()
    assert adv["ok"] is True, adv
    summ = adv["summary"]
    assert summ["days"] == 1
    assert summ["stop_reason"] == "budget"
    assert "Казна исчерпана" in (summ["stop_detail"] or "")
    assert "заём" in (summ["stop_detail"] or "")
    # The client view returns compact slices, so verify caps and ids on the raw GameState.
    assert len(adv["state"]["journal"]) == 100
    assert {n["id"] for n in adv["state"]["news"]} == {n["id"] for n in summ["new_news"]}
    assert not seed_news_ids.intersection(n["id"] for n in adv["state"]["news"])
    with gm.lock:
        st = gm.require_state()
        assert len(st["news"]) == 400
        assert len(st["journal"]) == 400
        current_news_ids = {n["id"] for n in st["news"]}
        current_journal_ids = {j["id"] for j in st["journal"]}
        assert len(seed_news_ids - current_news_ids) > 0
        assert len(seed_journal_ids - current_journal_ids) > 0
        assert st["news"][0]["id"] not in seed_news_ids
        assert st["journal"][0]["id"] not in seed_journal_ids
        validate_state(st, repair=False, context="full containers")
    assert summ["new_news"], "new_news must not be empty when the news list is already at the 400 cap"
    assert all(n["id"] not in seed_news_ids and n["id"] in current_news_ids for n in summ["new_news"])
    assert any(("выбор" in (n["title"] + " " + n["text"]).lower()) for n in summ["new_news"])
    assert summ["new_journal"], "new_journal must not be empty when the journal is at the 400 cap"
    assert all(j["id"] not in seed_journal_ids and j["id"] in current_journal_ids for j in summ["new_journal"])
    assert any("Время:" in j["text"] for j in summ["new_journal"])
    assert adv["state"]["day"] == 1
    assert adv["state"]["player_country"]["cash"] == 0.0


def test_election_stop_triggers_when_incumbent_party_keeps_majority(client, game_module):
    new_game(client, "DE")
    gm = game_module.game
    with gm.lock:
        st = gm.require_state()
        cs = st["countries"]["DE"]
        gov = cs["government"]
        parties = cs.get("parties") or []
        assert parties
        assert any(p["name"] == gov for p in parties)
        for p in parties:
            p["support"] = 90.0 if p["name"] == gov else 2.0
        cs["stability"] = 80.0
        cs["gov_support"] = 65.0
        cs["election_day"] = 1
        cs["election_interval"] = 4
        st["rules"]["events"] = 0.0

    adv = client.post("/api/game/advance", json={"days": 5, "stop": ["election"]}).json()
    assert adv["ok"] is True, adv
    summ = adv["summary"]
    assert summ["days"] == 1
    assert summ["stop_reason"] == "election"
    assert "сохранила большинство" in (summ["stop_detail"] or "")
    assert adv["state"]["player_country"]["government"] == gov
    assert adv["state"]["day"] == 1
    assert any(e.get("title") == summ["stop_detail"] or e.get("text") == summ["stop_detail"]
               for e in summ["events"])


def test_event_stop_threshold_and_scripted_events(client, game_module):
    new_game(client, "DE")
    gm = game_module.game
    with gm.lock:
        st = gm.require_state()
        st["rules"]["events"] = 0.0
        date = st["date"]
        st["scripted_events"] = [{
            "day": 1, "date": date, "title": "Малозначимое событие", "text": "Не должно останавливать.",
            "category": "Мир", "importance": 2, "country": "DE", "effects": {}, "fired": False,
        }]

    adv = client.post("/api/game/advance", json={"days": 2, "stop": ["event"]}).json()
    assert adv["ok"] is True, adv
    assert adv["summary"]["days"] == 2
    assert adv["summary"]["stop_reason"] is None
    assert any(e.get("title") == "Малозначимое событие" for e in adv["state"]["events"])

    with gm.lock:
        st = gm.require_state()
        st["scripted_events"].append({
            "day": st["day"] + 1, "date": st["date"], "title": "Пороговое событие",
            "text": "Важность три при пороге три.", "category": "Политика", "importance": 3,
            "country": "DE", "effects": {"stability": 1.0}, "fired": False,
        })

    adv2 = client.post("/api/game/advance", json={
        "days": 3, "stop": ["event"], "stop_event_importance": 3,
    }).json()
    assert adv2["ok"] is True, adv2
    assert adv2["summary"]["days"] == 1
    assert adv2["summary"]["stop_reason"] == "event"
    assert adv2["summary"]["stop_detail"] == "Пороговое событие"
    assert adv2["state"]["day"] == 3
    assert any(e.get("title") == "Пороговое событие" for e in adv2["summary"]["events"])


def test_validation_rejects_corrupt_news_events_scripted_modifiers_and_keeps_legacy(client, game_module):
    new_game(client, "DE")
    gm = game_module.game
    with gm.lock:
        st = gm.require_state()
        events.add_event(st, "DE", {
            "title": "Событие для проверки", "description": "Описание события.",
            "importance": 3, "growth": 0.2, "duration": 30,
        }, source="test")
        st["scripted_events"] = [{
            "day": 5, "date": st["date"], "title": "Сценарное событие", "text": "Текст",
            "category": "Сценарий", "importance": 3, "country": "DE",
            "effects": {"stability": 1.0}, "fired": False,
        }]
    exported = client.get("/api/game/export").json()
    assert exported["news"] and exported["journal"] and exported["events"]
    assert exported["modifiers"] and exported["scripted_events"]
    before_saves = len(client.get("/api/game/saves").json()["saves"])

    def expect_fail(state_obj, needle, name="Плохое состояние"):
        r = client.post("/api/game/import", json={"state": state_obj, "name": name}).json()
        assert r["ok"] is False, (needle, r)
        assert needle in r["error"], (needle, r["error"])

    bad = copy.deepcopy(exported)
    bad["news"][0]["title"] = ""
    expect_fail(bad, "news[0].title")

    bad = copy.deepcopy(exported)
    bad["news"][1]["id"] = bad["news"][0]["id"]
    expect_fail(bad, "дублир")

    bad = copy.deepcopy(exported)
    bad["news"][0]["category"] = 123
    expect_fail(bad, "news[0].category")

    bad = copy.deepcopy(exported)
    bad["news"][0]["importance"] = 9
    expect_fail(bad, "news[0].importance")

    bad = copy.deepcopy(exported)
    bad["news"][0]["importance"] = "высокая"
    expect_fail(bad, "news[0].importance")

    bad = copy.deepcopy(exported)
    bad["news"][0]["date"] = "не-дата"
    expect_fail(bad, "news[0].date")

    bad = copy.deepcopy(exported)
    bad["news"][0]["day"] = -1
    expect_fail(bad, "news[0].day")

    bad = copy.deepcopy(exported)
    bad["news"][0]["lon"] = "восток"
    expect_fail(bad, "news[0].lon")

    bad = copy.deepcopy(exported)
    bad["news"][0]["lat"] = 999.0
    expect_fail(bad, "news[0].lat")

    bad = copy.deepcopy(exported)
    bad["journal"][0]["text"] = ""
    expect_fail(bad, "journal[0].text")

    bad = copy.deepcopy(exported)
    bad["events"][0]["title"] = ""
    expect_fail(bad, "events[0].title")

    bad = copy.deepcopy(exported)
    bad["events"][0]["category"] = ""
    expect_fail(bad, "events[0].category")

    bad = copy.deepcopy(exported)
    bad["events"][0]["importance"] = 0
    expect_fail(bad, "events[0].importance")

    bad = copy.deepcopy(exported)
    bad["events"][0]["day"] = "вчера"
    expect_fail(bad, "events[0].day")

    bad = copy.deepcopy(exported)
    bad["events"][0]["date"] = "01.01.2026"
    expect_fail(bad, "events[0].date")

    bad = copy.deepcopy(exported)
    bad["events"][0]["lon"] = 200.0
    expect_fail(bad, "events[0].lon")

    bad = copy.deepcopy(exported)
    bad["events"][0]["effects"]["growth"] = "много"
    expect_fail(bad, "events[0].effects.growth")

    bad = copy.deepcopy(exported)
    bad["events"].append(copy.deepcopy(bad["events"][0]))
    expect_fail(bad, "дублир")

    bad = copy.deepcopy(exported)
    bad["scripted_events"][0]["title"] = ""
    expect_fail(bad, "scripted_events[0].title")

    bad = copy.deepcopy(exported)
    bad["scripted_events"][0]["fired"] = "да"
    expect_fail(bad, "scripted_events[0].fired")

    bad = copy.deepcopy(exported)
    bad["scripted_events"][0]["effects"]["stability"] = "много"
    expect_fail(bad, "scripted_events[0].effects.stability")

    bad = copy.deepcopy(exported)
    bad["scripted_events"][0]["effects"]["cash"] = 999999999
    expect_fail(bad, "scripted_events[0].effects.cash")

    bad = copy.deepcopy(exported)
    bad["scripted_events"][0]["effects"]["gdp"] = 1000000
    expect_fail(bad, "scripted_events[0].effects.gdp")

    bad = copy.deepcopy(exported)
    bad["scripted_events"][0]["effects"]["hack"] = 1
    expect_fail(bad, "scripted_events[0].effects.hack")

    bad = copy.deepcopy(exported)
    bad["events"][0]["effects"]["growth"] = 50
    expect_fail(bad, "events[0].effects.growth")

    bad = copy.deepcopy(exported)
    bad["events"][0]["effects"]["unknown"] = 1
    expect_fail(bad, "events[0].effects.unknown")

    bad = copy.deepcopy(exported)
    bad["scripted_events"][0]["importance"] = 6
    expect_fail(bad, "scripted_events[0].importance")

    bad = copy.deepcopy(exported)
    bad["modifiers"][0]["delta"] = "много"
    expect_fail(bad, "modifiers[0].delta")

    bad = copy.deepcopy(exported)
    bad["modifiers"][0]["expires_day"] = "никогда"
    expect_fail(bad, "modifiers[0].expires_day")

    bad = copy.deepcopy(exported)
    bad["modifiers"][0]["cc"] = ""
    expect_fail(bad, "modifiers[0].cc")

    bad = copy.deepcopy(exported)
    bad["market"]["steel"]["price"] = "рыночная"
    expect_fail(bad, "market.steel.price")

    assert len(client.get("/api/game/saves").json()["saves"]) == before_saves

    # Old saves without the optional new containers are repaired instead of rejected.
    legacy = copy.deepcopy(exported)
    for key in ("news", "journal", "events", "scripted_events", "modifiers"):
        legacy.pop(key, None)
    r = client.post("/api/game/import", json={"state": legacy, "name": "Старое сохранение без списков"}).json()
    assert r["ok"] is True, r
    for key in ("news", "journal", "events", "modifiers"):
        assert r["state"][key] == []
    assert "scripted_events" not in r["state"] or r["state"].get("scripted_events") in (None, [])
    validate_state(legacy, repair=True, context="legacy missing containers")


def test_scripted_event_effects_clamped_and_advance_limit_consistent(client, game_module):
    new_game(client, "DE")
    gm = game_module.game
    with gm.lock:
        base = copy.deepcopy(gm.require_state())
    # Even if a corrupted state bypasses import validation, engine-side bounds hold.
    cs = base["countries"]["DE"]
    cash0, gdp0, stab0 = cs["cash"], cs["gdp"], cs["stability"]
    base["scripted_events"] = [{
        "day": 0, "date": base["date"], "title": "Подмена эффектов", "text": "Текст",
        "category": "Сценарий", "importance": 3, "country": "DE", "fired": False,
        "effects": {"cash": 999999999, "gdp": 1000000, "stability": 999, "unknown": 1},
    }]
    fired = scenarios.events_step(base)
    assert len(fired) == 1 and fired[0]["effects"]["cash"] == 1000.0
    assert fired[0]["effects"]["gdp"] == 30.0 and fired[0]["effects"]["stability"] == 50.0
    assert "unknown" not in fired[0]["effects"]
    assert abs(cs["cash"] - (cash0 + 1000.0)) < 0.01
    assert abs(cs["gdp"] / gdp0 - 1.3) < 1e-6
    assert cs["stability"] <= 100.0
    # The engine-side clamped result is valid per validate_state.
    validate_state(base, repair=False, context="clamped scripted event")

    # The advance limit is consistently 15000 in API, GameManager and simulation.
    over = client.post("/api/game/advance", json={"days": 15001}).json()
    assert over["ok"] is False and "15000" in over["error"]
    far = client.post("/api/game/advance", json={"days": 1, "target_date": "2099-01-01"}).json()
    assert far["ok"] is False and "15000" in far["error"]
    try:
        gm.advance(15001)
        raise AssertionError("GameManager accepted more than 15000 days")
    except ValueError as e:
        assert "15000" in str(e)
    assert _state(client)["day"] == 0
