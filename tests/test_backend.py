"""Integration tests for MERIDIAN authoritative backend (FastAPI TestClient).

Covers: world/scenario, economy/budget, construction lifecycle, production/units,
diplomacy/agreements, advisor isolation, actions parser/executor, time control
(advance, interrupts, cancel, rollback, branch), saves/import/export/legacy, static.
"""
from __future__ import annotations

import json
import threading
import time

from conftest import submit_and_process, new_game


def _state(client):
    r = client.get("/api/game/state")
    assert r.status_code == 200, r.text[:300]
    return r.json()


def _region_point(st, idx=0):
    regs = [r for r in st["regions"].values() if r.get("centroid")]
    assert regs, "no regions with centroid in client state"
    r = regs[idx % len(regs)]
    return r, r["centroid"][0], r["centroid"][1]


def test_health_options_catalog_and_countries(client):
    h = client.get("/api/health").json()
    assert h["ok"] is True and h["engine"] == "authoritative"

    opts = client.get("/api/options").json()
    assert {"scenarios", "difficulties", "rules", "ai_modes"} <= set(opts)
    assert {s["id"] for s in opts["scenarios"]} >= {"world2026", "world2024"}

    countries = client.get("/api/world/countries").json()
    rows = countries.get("countries") or countries.get("rows") or []
    assert len(rows) >= 250
    assert any(c["cc"] == "DE" for c in rows)

    dossier = client.get("/api/world/countries/DE").json()
    assert dossier["ok"] is True
    d = dossier["dossier"]
    assert d["name"] == "Германия" and d["capital"]
    assert "parties" in d and "regions_count" in d

    cat = client.get("/api/catalog").json()
    assert len(cat["buildings"]) > 10 and cat["production"]

    idx = client.get("/")
    assert idx.status_code == 200 and "Меридиан" in idx.text
    assert "src/engine.js" in idx.text


def test_new_game_scenarios(client):
    r = new_game(client, "DE", "world2026")
    assert r["day"] == 0 and r["date"] == "2026-01-01"
    st = r["state"]
    assert st["player"] == "DE" and st["player_country"]["name"] == "Германия"
    assert len(st["countries"]) == 258
    assert st["regions"] and st["buildings"]

    # Compatibility scenario 2024
    r2 = new_game(client, "FR", "world2024")
    st2 = r2["state"]
    assert st2["scenario"] == "world2024" and st2["date"] == "2024-06-01"
    assert st2["player"] == "FR"

    # Any country is playable (small state)
    r3 = new_game(client, "LU")
    assert r3["state"]["player"] == "LU"
    assert r3["state"]["player_country"]["name"]
    new_game(client, "DE")  # restore primary test country


def test_economy_budget_and_preview(client):
    new_game(client, "DE")
    eco = client.get("/api/economy").json()
    assert eco["ok"] is True
    science0 = eco["spending"].get("science", 0)

    res = submit_and_process(client, "/api/budget", json={"field": "science", "value": 0.5, "mode": "delta"}).json()
    assert res["ok"] is True
    st = _state(client)
    assert abs(st["player_country"]["spending"]["science"] - (science0 + 0.5)) < 0.02

    # Out-of-range values are clamped by the engine.
    res2 = submit_and_process(client, "/api/budget", json={"field": "tax", "value": 999}).json()
    assert res2["ok"] is True
    assert _state(client)["player_country"]["tax"] <= 70

    prev = client.get("/api/game/preview?days=30").json()
    assert prev["days"] == 30 and "balance" in prev and "cash" in prev
    prev_post = client.post("/api/game/preview", json={"days": 7}).json()
    assert prev_post["days"] == 7

    # Invalid field rejected by engine
    bad = submit_and_process(client, "/api/budget", json={"field": "nonsense", "value": 1}).json()
    assert bad["ok"] is False


def test_advance_interrupts_rollback_and_branch(client):
    new_game(client, "DE")
    st0 = _state(client)
    assert st0["day"] == 0

    # Create a building project so a project-completion interrupt can fire.
    region, lon, lat = _region_point(st0)
    pv = client.post("/api/construction/preview", json={"building_type": "school", "lon": lon, "lat": lat}).json()
    assert pv["ok"] is True
    started = submit_and_process(client, "/api/construction/start", json={"building_type": "school", "lon": lon, "lat": lat}).json()
    assert started["ok"] is True
    bid = started["building"]["id"]

    adv = client.post("/api/game/advance", json={"days": 400, "stop": ["project"]}).json()
    assert adv["ok"] is True
    summ = adv["summary"]
    assert summ["days"] >= 1
    assert summ["stop_reason"] in ("project", "event", None)
    assert adv["state"]["day"] == summ["to_day"]
    snap_day = summ["from_day"]

    # Snapshot before advance exists at the starting day; rollback restores it.
    snaps = client.get("/api/game/snapshots").json()["snapshots"]
    assert snaps
    target = next((s for s in snaps if s["day"] == snap_day), snaps[-1])
    rb = client.post("/api/game/rollback", json={"snapshot_id": target["id"]}).json()
    assert rb["ok"] is True and rb["state"]["day"] == snap_day
    assert any(b["id"] == bid for b in rb["state"]["buildings"])

    # Advance partially then branch into alternate history.
    adv2 = client.post("/api/game/advance", json={"days": 5, "stop": []}).json()
    assert adv2["ok"] is True and adv2["state"]["day"] == 5
    br = client.post("/api/game/branch", json={"name": "Тестовая ветвь"}).json()
    assert br["ok"] is True
    stb = br["state"]
    assert stb["day"] == 5
    assert stb["branch_info"] and stb["branch_info"]["from_day"] == 5
    assert stb["rules"].get("alternate_history") is True
    assert stb["save_id"] != rb["state"]["save_id"]


def test_cancel_advance(client):
    new_game(client, "DE")
    result = {}

    def run():
        r = client.post("/api/game/advance", json={"days": 3000, "stop": []})
        result["json"] = r.json()

    t = threading.Thread(target=run)
    t.start()
    time.sleep(0.15)
    cancel = client.post("/api/game/cancel").json()
    assert cancel["ok"] is True
    t.join(timeout=60)
    assert not t.is_alive(), "advance did not stop after cancel"
    data = result["json"]
    assert data["ok"] is True
    summ = data["summary"]
    if summ.get("stop_reason") == "cancelled":
        assert summ["days"] < 3000
    assert data["state"]["day"] == summ["to_day"]


def test_construction_lifecycle(client):
    new_game(client, "DE")
    st = _state(client)
    region, lon, lat = _region_point(st)
    before = len(st["buildings"])

    pv = client.post("/api/construction/preview", json={"building_type": "hospital", "lon": lon, "lat": lat}).json()
    assert pv["ok"] is True
    est = pv["preview"]
    assert est["cost"] > 0 and est["days"] > 0

    # Building outside own territory rejected.
    bad = submit_and_process(client, "/api/construction/start", json={"building_type": "hospital", "lon": 2.35, "lat": 48.85}).json()
    assert bad["ok"] is False

    started = submit_and_process(client, "/api/construction/start", json={"building_type": "hospital", "lon": lon, "lat": lat}).json()
    assert started["ok"] is True
    b = started["building"]
    bid = b["id"]
    assert b["status"] == "building"
    assert len(_state(client)["buildings"]) == before + 1

    # Pause / resume / funding / cancel
    p = submit_and_process(client, f"/api/construction/{bid}/pause", json={}).json()
    assert p["ok"] is True and p["building"].get("paused") is True
    r = submit_and_process(client, f"/api/construction/{bid}/resume", json={}).json()
    assert r["ok"] is True and not r["building"].get("paused")
    f = submit_and_process(client, f"/api/construction/{bid}/funding", json={"funding": 1.5}).json()
    assert f["ok"] is True
    c = submit_and_process(client, f"/api/construction/{bid}/cancel", json={}).json()
    assert c["ok"] is True
    assert all(x["id"] != bid for x in _state(client)["buildings"])

    # Existing active civil factory can be upgraded / closed.
    active = [x for x in st["buildings"] if x.get("status") == "active"]
    if active:
        target = active[0]["id"]
        up = submit_and_process(client, f"/api/construction/{target}/upgrade", json={}).json()
        assert up["ok"] is True
        closed = submit_and_process(client, f"/api/construction/{target}/close", json={}).json()
        assert closed["ok"] is True


def test_production_orders_add_military_equipment_to_stock(client):
    new_game(client, "DE")
    st = _state(client)
    units_before = len(st["units"])
    cat = client.get("/api/production/catalog").json()
    assert cat["ok"] is True
    items = cat.get("items") or cat.get("recipes") or []
    assert items
    mil = [it for it in items if it.get("military") or it.get("category") == "military" or it.get("kind") == "military"]
    assert mil, "no military recipes in catalog"
    recipe = mil[0]["recipe"]

    order = submit_and_process(client, "/api/production/order", json={"recipe": recipe, "quantity": 1}).json()
    assert order["ok"] is True
    o = order["order"]
    assert o["status"] in ("active", "in_progress", "queued")
    days = int(o.get("total_days") or o.get("days") or 30)

    # Cancel a second order
    order2 = submit_and_process(client, "/api/production/order", json={"recipe": recipe, "quantity": 1}).json()
    assert order2["ok"] is True
    cancelled = submit_and_process(client, "/api/production/cancel", json={"order_id": order2["order"]["id"]}).json()
    assert cancelled["ok"] is True

    # Completed military production is stored for manual deployment into a formation.
    adv = client.post("/api/game/advance", json={"days": days + 5, "stop": []}).json()
    assert adv["ok"] is True
    units = adv["state"]["units"]
    assert len(units) == units_before, "produced equipment must not create an unassigned unit"
    item = next(item for item in items if item["recipe"] == recipe)
    assert adv["state"]["production"]["stock"][item["stock"]] >= o["units_total"]
    done = next(item for item in adv["state"]["production"]["orders_all"] if item["id"] == o["id"])
    assert "spawned_units" not in done
    assert adv["state"]["production"]["model_stock"][recipe][o["model"]] >= o["units_total"]
    u = units[0]
    assert u["country"] == "DE" and u["hp"] > 0

    units_api = client.get("/api/units").json()
    assert units_api["ok"] is True and len(units_api.get("units", [])) >= 1

    # Rename, move, stop
    ren = client.post("/api/units/rename", json={"unit_id": u["id"], "name": "Тестовый батальон"}).json()
    assert ren["ok"] is True

    # Move to another region centroid (land inside country)
    st_adv = adv["state"]
    regions = [r for r in st_adv["regions"].values() if r.get("centroid")]
    dest = regions[-1]["centroid"]
    mv = submit_and_process(client, "/api/units/move", json={"unit_ids": [u["id"]], "lon": dest[0], "lat": dest[1]}).json()
    # Land path may or may not be reachable (sea crossing) — accept either, but must never 500.
    assert "ok" in mv
    if mv.get("ok"):
        stop = submit_and_process(client, "/api/units/stop", json={"unit_ids": [u["id"]]}).json()
        assert stop["ok"] is True
        goal = next(x for x in _state(client)["units"] if x["id"] == u["id"]).get("goal")
        assert goal is None

    # Unknown unit rejected cleanly
    bad = submit_and_process(client, "/api/units/move", json={"unit_ids": ["none"], "lon": 1, "lat": 1}).json()
    assert bad["ok"] is False


def test_diplomacy_chat_reply_proposal_and_agreement(client, game_module):
    new_game(client, "DE")
    created = client.post("/api/chats/create", json={"participants": ["FR"]}).json()
    assert created["ok"] is True
    chat = created["chat"]
    cid = chat["id"]

    msg = client.post(f"/api/chats/{cid}/message", json={"text": "Предлагаю торговое соглашение и сотрудничество."}).json()
    assert msg["ok"] is True

    # AI disabled -> deterministic fallback reply via NDJSON endpoint, stream false.
    rep = client.post(f"/api/chats/{cid}/reply", json={"responder": "FR", "stream": False})
    assert rep.status_code == 200
    events = [json.loads(line) for line in rep.text.splitlines() if line.strip()]
    done = [e for e in events if e.get("type") == "done"]
    assert done, rep.text[:300]
    m = done[0]["message"]
    assert m["role"] == "country" and m["text"]
    assert m["meta"].get("fallback") is True

    # Streaming mode yields token events then done.
    rep_s = client.post(f"/api/chats/{cid}/reply", json={"responder": "FR", "stream": True})
    ev_s = [json.loads(line) for line in rep_s.text.splitlines() if line.strip()]
    assert any(e.get("type") == "token" for e in ev_s)
    assert any(e.get("type") == "done" for e in ev_s)

    # Group chat with two partners.
    grp = client.post("/api/chats/create", json={"participants": ["FR", "PL"], "title": "Групповой тест"}).json()
    assert grp["ok"] is True
    assert set(grp["chat"]["participants"]) == {"DE", "FR", "PL"}

    # Inject an incoming proposal through engine validation, then accept via API.
    from server import diplomacy
    game = game_module.game
    st = game.require_state()
    chat_obj = diplomacy.get_chat(st, cid)
    prop = diplomacy.validate_proposal(st, chat_obj, "FR", {
        "type": "trade", "title": "Торговое соглашение", "duration_days": 365,
        "effects": {"trade": 5, "relation": 3},
    })
    assert prop is not None and prop["status"] == "proposed"
    pmsg = diplomacy.add_message(st, cid, "FR", "Предлагаем заключить торговое соглашение.", role="country", proposal=prop)
    game.commit()

    acc = submit_and_process(client, f"/api/chats/{cid}/proposal/{pmsg['id']}", json={"accept": True}).json()
    assert acc["ok"] is True and acc["accepted"] is True
    ag = acc["agreement"]
    assert ag["status"] == "active" and ag["type"] == "trade"
    assert any(a["id"] == ag["id"] and a["status"] == "active" for a in _state(client)["agreements"])

    # Duplicate response rejected by engine.
    dup = submit_and_process(client, f"/api/chats/{cid}/proposal/{pmsg['id']}", json={"accept": True}).json()
    assert dup["ok"] is False

    ags = client.get("/api/agreements?status=active").json()
    assert ags["ok"] is True and any(a["id"] == ag["id"] for a in ags["agreements"])

    term = submit_and_process(client, f"/api/agreements/{ag['id']}/terminate", json={}).json()
    assert term["ok"] is True and term["agreement"]["status"] != "active"

    # Decline path
    st = game.require_state()
    chat_obj = diplomacy.get_chat(st, cid)
    prop2 = diplomacy.validate_proposal(st, chat_obj, "FR", {"type": "science", "title": "Наука", "duration_days": 180})
    pmsg2 = diplomacy.add_message(st, cid, "FR", "Предлагаем научное сотрудничество.", role="country", proposal=prop2)
    game.commit()
    dec = submit_and_process(client, f"/api/chats/{cid}/proposal/{pmsg2['id']}", json={"accept": False}).json()
    assert dec["ok"] is True and dec["accepted"] is False and dec["agreement"] is None


def test_advisor_isolated_memory(client):
    new_game(client, "DE")
    before = _state(client)
    rel_before = client.get("/api/world/countries/FR").json()["dossier"]["relation_to_player"]
    r = client.post("/api/advisor/ask", json={"question": "Какие приоритеты бюджета посоветуешь?", "stream": False})
    assert r.status_code == 200
    events = [json.loads(line) for line in r.text.splitlines() if line.strip()]
    done = [e for e in events if e.get("type") == "done"]
    assert done and done[0]["text"]
    assert done[0]["meta"].get("fallback") is True

    hist = client.get("/api/advisor").json()
    assert hist["ok"] is True
    msgs = hist["advisor"]["messages"]
    assert len(msgs) >= 2 and msgs[-2]["role"] == "user" and msgs[-1]["role"] == "assistant"

    after = _state(client)
    # Advisor chat must not alter diplomatic chats/agreements/relations.
    assert after["chats"] == before["chats"]
    assert after["agreements"] == before["agreements"]
    rel_after = client.get("/api/world/countries/FR").json()["dossier"]["relation_to_player"]
    assert rel_after == rel_before

    cleared = client.delete("/api/advisor")
    assert cleared.status_code == 200
    hist2 = client.get("/api/advisor").json()
    assert hist2["advisor"]["messages"] == []


def test_actions_rules_parse_preview_execute_and_idempotency(client):
    new_game(client, "DE")
    st = _state(client)
    before_buildings = len(st["buildings"])
    sci0 = st["player_country"]["spending"]["science"]

    parsed = client.post("/api/actions/parse", json={
        "text": "Постройте больницу в Саксонии и увеличьте расходы на науку на 0.5",
        "use_ai": False,
    }).json()
    assert parsed["ok"] is True and parsed["parser"] == "rules"
    acts = parsed["actions"]
    kinds = [a["action"] for a in acts]
    assert kinds == ["build", "budget"]
    assert parsed["preview"][0]["status"] == "ok" and parsed["preview"][1]["status"] == "ok"

    ex = client.post("/api/actions/execute", json={
        "actions": acts, "day": st["day"], "request_id": "pytest-req-1",
    }).json()
    assert ex["ok"] is True
    assert len(ex["state"]["buildings"]) == before_buildings
    assert len(ex["state"]["plans"]) == len(acts)
    ex2 = client.post("/api/actions/execute", json={
        "actions": acts, "day": st["day"], "request_id": "pytest-req-1",
    }).json()
    assert ex2.get("duplicate") is True
    assert len(ex2["state"]["plans"]) == len(acts)
    turn = client.post("/api/game/advance", json={"days": 1, "operation_id": "first"}).json()
    assert len(turn["state"]["buildings"]) == before_buildings + 1
    assert abs(turn["state"]["player_country"]["spending"]["science"] - (sci0 + 0.5)) < 0.02
    assert not client.post("/api/game/advance", json={"days": 1, "operation_id": "first"}).json()["ok"]

    # Stale day rejected.
    stale = client.post("/api/actions/execute", json={"actions": acts, "day": st["day"] + 5, "request_id": "pytest-req-2"}).json()
    assert stale["ok"] is False

    # Compound production + multiple buildings rule parsing.
    p2 = client.post("/api/actions/parse", json={"text": "Постройте три школы в Баварии", "use_ai": False}).json()
    assert p2["ok"] and p2["actions"][0]["building_type"] == "school" and p2["actions"][0]["count"] == 3
    p3 = client.post("/api/actions/parse", json={"text": "Закажите 2 танка", "use_ai": False}).json()
    assert p3["ok"] and p3["actions"][0]["action"] == "produce"

    caps = client.get("/api/actions/capabilities").json()
    assert caps["ok"] is True and len(caps["buildings"]) > 10


def test_saves_export_import_legacy(client):
    new_game(client, "DE")
    saved = client.post("/api/game/save", json={}).json()
    assert saved["ok"] is True and saved["meta"]["id"]

    sa = client.post("/api/game/save_as", json={"name": "Копия для теста"}).json()
    assert sa["ok"] is True
    new_id = sa["id"]
    assert sa["state"]["save_id"] == new_id

    ren = client.post("/api/game/rename", json={"name": "Переименованная копия"}).json()
    assert ren["ok"] is True

    saves = client.get("/api/game/saves").json()
    assert saves["ok"] is True
    row = next(s for s in saves["saves"] if s["id"] == new_id)
    assert row["name"] == "Переименованная копия"
    assert row["country"] == "DE" and row.get("player") == "DE"

    exported = client.get("/api/game/export").json()
    assert exported["player"] == "DE" and "countries" in exported

    # Modify and re-import the exported state as a new save.
    exported["day"] = 0
    imp = client.post("/api/game/import", json={"state": exported, "name": "Импорт тест"}).json()
    assert imp["ok"] is True and imp["state"]["player"] == "DE"
    imp_id = imp["state"]["save_id"]
    assert imp_id != new_id

    # Load old save.
    loaded = client.post("/api/game/load", json={"id": new_id}).json()
    assert loaded["ok"] is True and loaded["state"]["save_id"] == new_id

    # Legacy v0.11 state import.
    leg = client.post("/api/game/import_legacy", json={
        "state": {"playerCountry": "FR", "cash": 123.45, "day": 0, "policy": {"tax": 31, "stability": 60}},
        "name": "Импорт v0.11 тест",
    }).json()
    assert leg["ok"] is True
    st = leg["state"]
    assert st["player"] == "FR"
    assert abs(st["player_country"]["cash"] - 123.45) < 0.02
    assert st["player_country"]["tax"] == 31
    assert st["legacy"]["imported_from"] == "0.11"

    # Delete non-current save.
    d = client.post("/api/game/delete", json={"id": imp_id}).json()
    assert d["ok"] is True and all(s["id"] != imp_id for s in d["saves"])

    # Cleanup our test saves except current active.
    cur = client.get("/api/health").json().get("save_id")
    for s in client.get("/api/game/saves").json()["saves"]:
        if s["id"] != cur and s["name"] in ("Копия для теста", "Переименованная копия", "Импорт тест"):
            client.post("/api/game/delete", json={"id": s["id"]})


def test_world_market_news_journal_and_errors(client):
    new_game(client, "DE")
    wm = client.get("/api/world/market").json()
    assert wm["ok"] is True
    news = client.get("/api/news").json()
    assert news["ok"] is True and isinstance(news.get("news"), list)
    journal = client.get("/api/journal").json()
    assert journal["ok"] is True and isinstance(journal.get("journal"), list)
    regions = client.get("/api/world/regions/DE").json()
    assert regions["ok"] is True and len(regions.get("regions", [])) > 5

    # Errors come back as JSON with ok=false rather than HTML tracebacks.
    r = submit_and_process(client, "/api/construction/start", json={"building_type": "nope", "lon": 10, "lat": 51}).json()
    assert r["ok"] is False and r.get("error")
    r2 = client.get("/api/game/state")
    assert r2.status_code in (200, 404)
