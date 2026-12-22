import pytest
from conftest import new_game
from server import diplomacy, plans


@pytest.fixture
def state(client, game_module):
    new_game(client)
    st = game_module.game.require_state()
    diplomacy.set_relation(st, "DE", "FR", 60)
    for cc in ("DE", "FR"):
        st["countries"][cc]["cash"] = 100000
    return st


def joint(st):
    ctx = dict(region_ids=st["countries"]["DE"]["regions"][:1], partner="FR")
    a = plans.parse("Предложи им вместе построить университет здесь. Начинай, только если они оплатят половину. Наша доля не должна превышать 2 % текущего остатка казны", ctx)
    assert a == plans.parse("Совместный университет пополам, не более 2% казны", ctx)
    plans.enqueue(st, [a], "Совместный университет")
    return st["plans"][0]


@pytest.mark.parametrize("case", ["ok", "counter", "reject", "poor", "limit"])
def test_joint(state, case):
    st = state
    if case == "limit":
        st["countries"]["DE"]["cash"] = 0.01
    item = joint(st)
    if case == "poor":
        st["countries"]["FR"]["cash"] = 0
    if case == "limit":
        st["countries"]["DE"]["cash"] = 100000
    diplomacy.set_relation(st, "DE", "FR", {"counter": 40, "reject": 5}.get(case, 60))
    before = len(st["buildings"])
    st["day"] += 1
    result = plans.process(st, None)[0]
    assert result["status"] == {"ok": "done", "counter": "counter"}.get(case, "failed"), result
    assert len(st["buildings"]) == before + (case == "ok")
    if case == "ok":
        assert st["countries"]["DE"]["cash"] == pytest.approx(100000 - item["details"]["cost"])
    else:
        assert st["countries"]["DE"]["cash"] == 100000


def test_polity(state):
    from server.validation import validate_state
    from server.world import world
    st = state
    home = st["countries"]["DE"]
    ids = home["regions"][:3]
    text = "Выдели три отмеченных региона в независимую республику Северия со столицей в первом"
    a = plans.parse(text, {"region_ids": ids})
    st["regions"][ids[0]]["disputed"] = True
    with pytest.raises(ValueError):
        plans.enqueue(st, [a], text)
    st["regions"][ids[0]]["disputed"] = False
    plans.enqueue(st, [a], text)
    st["day"] += 1
    result = plans.process(st, world)[0]
    assert result["status"] == "done", result
    cc = st["regions"][ids[0]]["country"]
    assert st["countries"][cc]["name"] == "Северия"
    for field in ("population", "cash", "gdp"):
        assert st["countries"][cc][field]+st["countries"]["DE"][field] == pytest.approx(home[field])
    validate_state(st, repair=False)


def test_campaign(state):
    from server.validation import validate_state
    from server.world import world
    from server.simulation import advance
    state["rng_seed"] = 358
    for _ in range(30):
        advance(state, 1, world=world)
        validate_state(state, repair=False)


def test_real_turn_counter_and_completion(client, state):
    st = state
    diplomacy.set_relation(st, "DE", "FR", 40)
    job = joint(st)
    out = client.post("/api/game/advance", json=dict(days=60)).json()
    assert out["summary"]["days"] == 1
    assert out["state"]["plans"][0]["status"] == "counter"
    result = client.post("/api/plans/"+job["id"], json=dict(mode="accept",revision=out["state"]["revision"])).json()
    assert result["ok"], result.get("error")
    out = client.post("/api/game/advance", json=dict(days=1)).json()
    assert out["summary"]["plan_results"][0]["status"] == "done"
    building = next(b for b in st["buildings"] if b.get("contributions"))
    assert set(building["contributions"]) == {"DE", "FR"}
    from server import construction
    for _ in range(building["days_left"]):
        construction.construction_step(st)
    assert building["status"] == "active"


def test_story_interrupt(state):
    from server import simulation, stories, events
    from server.world import world
    state["countries"]["DE"].update(inflation=35, unemployment=25, growth=-8)
    assert len(stories.signals(state)) == 8
    assert all(len(s) == 3 for s in stories.signals(state).values())
    summary = simulation.advance(state, 365, world=world)
    assert summary["days"] == 12, summary["stop_detail"]
    ev = next(e for e in state["events"] if e["source"] == "story")
    events.resolve_event_decision(state, ev["id"], choice_id="choice-1")
    simulation.advance(state, 16, world=world)
    assert any(e.get("parent_id") == ev["id"] for e in state["events"])


def test_partial_treaty(state):
    import json
    from server import conflict, frontiers
    from server.world import world
    from server.validation import validate_state
    region = next(r for r in state["regions"].values() if r["country"] == "FR")
    zone = region["zone"]
    conflict.command(state, zone, "begin", world=world)
    state["conflicts"][str(zone)].update(progress=42, damage=20)
    for action in ("truce", "negotiate"):
        conflict.command(state, zone, action, world=world)
    state["day"] += 3
    conflict.step(state, world)
    conflict.command(state, zone, "ratify", world=world)
    restored = json.loads(json.dumps(state))
    validate_state(restored, repair=False)
    assert region["country"] == "FR"
    assert frontiers.borders(restored,world)[str(zone)][0]["share"] == 42
    conflict.command(restored, zone, "begin", world=world)
    assert restored["conflicts"][str(zone)]["progress"] == 42


def test_treaty(state):
    from server import conflict
    from server.world import world
    from server.validation import validate_state
    r = next(r for r in state["regions"].values() if r["country"] == "FR")
    zone = r["zone"]
    conflict.command(state, zone, "begin", world=world)
    battle = state["conflicts"][str(zone)]
    battle.update(controlled=True, progress=100, damage=20)
    conflict.command(state, zone, "truce", world=world)
    conflict.command(state, zone, "negotiate", world=world)
    state["day"] += 3
    conflict.step(state, world)
    assert battle["progress"] == 100 and r["country"] == "FR"
    conflict.command(state, zone, "ratify", world=world)
    assert r["country"] == "DE"
    with pytest.raises(ValueError):
        conflict.command(state, zone, "ratify", world=world)
    validate_state(state, repair=False)


def test_buttons_and_budget_collision(state, client):
    from server import construction
    from server.ai import actions
    rid = state["countries"]["DE"]["regions"][0]
    pts = actions._placement_points(state, rid, 2)
    cost = construction.estimate(state, "DE", "school", rid)["total_cost"]
    state["countries"]["DE"]["cash"] = cost
    for x,y in pts:
        response = client.post("/api/build", json=dict(type="school", lon=x, lat=y, region=rid)).json()
        assert response["queued"]
        assert response["state"]["player_country"]["cash"] == cost
    result = client.post("/api/game/advance", json={"days":1}).json()
    assert [r["status"] for r in result["summary"]["plan_results"]] == ["done", "failed"]
    restored = client.post("/api/game/rollback",json={"last_turn":True}).json()["state"]
    assert len(restored["plans"]) == 2 and restored["player_country"]["cash"] == cost


def test_polity_roundtrip(state, client, game_module):
    ids = state["countries"]["DE"]["regions"][:3]
    payload = dict(actions=[dict(action="create_polity", region_ids=ids, capital_region_id=ids[0], name="Северия")])
    result = client.post("/api/actions/execute",json=payload).json()
    assert result["ok"], result.get("error")
    out = client.post("/api/game/advance",json=dict(days=1)).json()
    assert out["ok"], out.get("error")
    cc = out["state"]["owner_changes"][ids[0].split("-")[-1]]
    assert client.get(f"/api/flags/{cc}/civic.svg").status_code == 200
    game = game_module.game
    exported = game.export_state()
    game.rollback(last_turn=True)
    assert cc not in game.require_state()["countries"]
    game.import_state(exported, name="Северия")
    assert game.require_state()["countries"][cc]["name"] == "Северия"


def test_crisis_once_and_recovery(state):
    from server import scenarios, technology
    st = state
    rid = st["countries"]["DE"]["regions"][0]
    event = dict(kind="nuclear_crisis", day=0, region=rid, country="FR",
                 required_tech=next(iter(technology.owned_ids(st, "FR"))), title="Сценарный кризис")
    st["scripted_events"] = [dict(event)]
    assert not scenarios.events_step(st)
    st["rules"]["nuclear_crisis"] = True
    st["scripted_events"] = [event]
    region = st["regions"][rid]
    industry = region["industry"]
    assert scenarios.events_step(st)
    assert diplomacy._rel(st,"DE","FR") == 10
    assert not scenarios.events_step(st)
    assert region["uninhabitable_until"] == 730
    st["day"] = 730
    scenarios.events_step(st)
    assert region["industry"] == pytest.approx(industry)


def test_late_answer_same_day(state, client, game_module, monkeypatch):
    async def delayed(*args, **kwargs):
        game = game_module.game
        game.load(game.save_id)
        return [{"title":"Запоздалый ответ"}], {}
    monkeypatch.setattr(game_module.ai_service,"generate_advance_events",delayed)
    response = client.post("/api/game/advance", json=dict(days=1, operation_id="late"))
    assert response.status_code == 400
    assert not any(e["title"]=="Запоздалый ответ" for e in game_module.game.require_state()["events"])


def test_later_and_student_pass(state, client):
    from server.ai import actions
    for word,mode in [("до","set"),("на","delta")]:
        order = actions.rule_parse(state,"Снизить расходы на науку "+word+" 2 %")[0]
        assert order["mode"] == mode
    text = "Ввести бесплатный проезд для студентов не раньше 2026-01-03"
    res = client.post("/api/actions/parse",json=dict(text=text,use_ai=False)).json()
    assert res["ok"]
    plans.enqueue(state,res["actions"],text)
    client.post("/api/game/advance",json=dict(days=1))
    assert not state["countries"]["DE"].get("student_pass")
    client.post("/api/game/advance",json=dict(days=1))
    assert state["countries"]["DE"]["student_pass"]["passengers"] > 0


def test_foreign_agreement(state):
    st = state
    for cc, country in st["countries"].items():
        country["stability"] = 65
        country["relations"] = {}
    st["day"] = 30
    diplomacy.foreign_step(st)
    assert "DE" not in st["foreign_offer"]["parties"]
    st["day"] += 7
    diplomacy.foreign_step(st)
    assert st["agreements"][-1]["status"] == "active"
    assert "DE" not in st["agreements"][-1]["parties"]


def test_map_model_is_constrained(state,client,game_module,monkeypatch):
    ids=state["countries"]["DE"]["regions"][:3]
    monkeypatch.setattr(game_module.ai,"settings",lambda:{"ai_enabled":True})
    async def invalid(*args,**kwargs):
        return {"content":'{"name":"Северия","region_ids":["R1"],"capital_region_id":"R1"}'}
    monkeypatch.setattr(game_module.ai,"chat",invalid)
    out=client.post("/api/actions/parse",json=dict(region_ids=ids,text="Выдели три региона в независимую республику Северия со столицей в первом")).json()
    assert out["actions"][0]["region_ids"] == ids
    assert out["actions"][0]["capital_region_id"] == ids[0]
