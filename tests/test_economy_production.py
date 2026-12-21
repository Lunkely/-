"""Core 1.0-rc package 2: economy, resources, market and production."""
from __future__ import annotations

import copy
import math

import pytest

from conftest import submit_and_process, new_game
from server import economy, production
from server.production import resolve_recipe


def _state(client):
    r = client.get("/api/game/state")
    assert r.status_code == 200, r.text[:300]
    return r.json()


def _zero_resources(cs):
    for r in cs["resources"].values():
        if isinstance(r, dict):
            r["production"] = 0.0
            r["consumption"] = 0.0
            r["stock"] = 0.0
            r["import"] = 0.0
            r["export"] = 0.0
            r["trade_value"] = 0.0


def test_political_laws_cabinet_and_power(client, game_module):
    new_game(client, "DE")
    initial = client.get("/api/economy").json()
    politics = initial["politics"]
    assert politics["political_power"] == 50
    assert politics["laws"]["economic_model"] == "mixed"
    with game_module.game.lock:
        cs = game_module.game.require_state()["countries"]["DE"]
        spending = economy.spending_total(cs)
        cs["laws"]["welfare"] = "broad"
        assert economy.spending_total(cs) == pytest.approx(spending + 2)
        cs["laws"]["welfare"] = "balanced"

    enacted = client.post("/api/politics/law", json={"law": "economic_model", "choice": "market"})
    assert enacted.status_code == 200 and enacted.json()["politics"]["laws"]["economic_model"] == "market"
    assert enacted.json()["politics"]["political_power"] == 25

    opposition = next(p["name"] for p in initial["parties"] if p["name"] != initial["government"])
    appointed = client.post(
        "/api/politics/cabinet", json={"ministry": "social", "party": opposition}
    )
    assert appointed.status_code == 200
    assert appointed.json()["politics"]["cabinet"]["social"] == opposition
    assert appointed.json()["politics"]["political_power"] == 5

    before = appointed.json()["politics"]["political_power"]
    invalid = client.post("/api/politics/law", json={"law": "unknown", "choice": "anything"})
    assert invalid.status_code >= 400
    assert client.get("/api/economy").json()["politics"]["political_power"] == before

    advanced = client.post("/api/game/advance", json={"days": 30, "stop": []})
    assert advanced.status_code == 200
    assert client.get("/api/economy").json()["politics"]["political_power"] > before


def test_resource_modifiers_do_not_compound_and_expire(client, game_module):
    new_game(client, "DE")
    gm = game_module.game
    with gm.lock:
        st = gm.require_state()
        cs = st["countries"]["DE"]
        _zero_resources(cs)
        steel = cs["resources"]["steel"]
        steel["production"] = 1.0
        economy.add_modifier(st, "DE", "prod_steel", 0.5, 30, "test-a")
        economy.add_modifier(st, "DE", "prod_steel", 0.5, 30, "test-b")

        assert abs(economy.resource_effective_production(st, cs, "steel", steel) - 2.0) < 1e-9
        economy._country_resources_step(st, cs)
        assert steel["production"] == 1.0
        assert abs(steel["stock"] - 2.0) < 1e-4

        economy._country_resources_step(st, cs)
        assert steel["production"] == 1.0
        # Second day adds another 2.0, not 2.0 * 2.0 (no compounding).
        assert abs(steel["stock"] - 4.0) < 1e-4
        assert abs(economy.resource_effective_production(st, cs, "steel", steel) - 2.0) < 1e-9

        # Expired modifiers are removed at the start of the player's day.
        for m in st["modifiers"]:
            if str(m.get("source", "")).startswith("test-"):
                m["expires_day"] = st["day"]
        economy.player_step(st)
        assert all(not str(m.get("source", "")).startswith("test-") for m in st.get("modifiers", []))
        assert abs(economy.resource_effective_production(st, cs, "steel", steel) - 1.0) < 1e-9


def test_resource_trade_updates_cash_survives_save_and_rollback(client, game_module):
    new_game(client, "DE")
    gm = game_module.game
    with gm.lock:
        st = gm.require_state()
        cs = st["countries"]["DE"]
        _zero_resources(cs)
        cs["fx"] = 1.2
        cs["cash"] = 100.0
        cs["debt"] = 0.0
        cs["debt_pct"] = 0.0
        steel = cs["resources"]["steel"]
        steel["production"] = 2.0
        steel["consumption"] = 0.0
        steel["stock"] = 1000.0  # Above reserve target: surplus exported.
        price = economy.resource_price_local(st, cs, "steel")
        assert abs(price - (float(st["market"]["steel"]["price"]) / 1000.0 * 1.2)) < 1e-9

        economy._country_resources_step(st, cs, days=1)
        assert abs(steel["export"] - 2.0) < 1e-6 and steel["import"] == 0.0
        assert abs(steel["trade_value"] - 2.0 * price) < 1e-5
        assert abs(cs["cash"] - (100.0 + 2.0 * price)) < 1e-4
        assert abs(cs["resource_trade_daily"] - round(2.0 * price, 6)) < 1e-6
        total_after_export = cs["resource_trade_total"]
        assert total_after_export > 0

        # Deficit draws down stock and then imports, reducing cash and trade balance.
        steel["production"] = 0.0
        steel["consumption"] = 2.0
        steel["stock"] = 0.0
        cash_before = cs["cash"]
        economy._country_resources_step(st, cs, days=1)
        assert abs(steel["import"] - 2.0) < 1e-6 and steel["export"] == 0.0
        assert abs(steel["trade_value"] + 2.0 * price) < 1e-5
        assert abs(cs["cash"] - (cash_before - 2.0 * price)) < 1e-4
        assert cs["resource_trade_total"] < total_after_export

    payload = client.get("/api/economy").json()
    assert payload["ok"] is True
    assert "resource_trade_daily" in payload and "resource_trade_total" in payload
    saved = client.post("/api/game/save", json={"name": "Resource trade test"}).json()
    assert saved["ok"] is True
    sid = saved.get("id") or saved.get("meta", {}).get("id")
    assert sid
    controlled_cash = payload["cash"]
    controlled_total = payload["resource_trade_total"]

    # Advance five weeks: market keeps weekly history and computes a 30-day trend.
    adv = client.post("/api/game/advance", json={"days": 35, "stop": []}).json()
    assert adv["ok"] is True, adv
    market = client.get("/api/world/market").json()
    assert market["ok"] is True
    for row in market["market"]:
        assert isinstance(row["change_30d"], (int, float)) and math.isfinite(float(row["change_30d"]))
        assert isinstance(row["trade_value"], (int, float))
    steel_row = next(r for r in market["market"] if r["key"] == "steel")
    assert len(steel_row["history"]) >= 2

    # Rollback restores the pre-advance resource/market state.
    rb = client.post("/api/game/rollback", json={"steps": 1}).json()
    assert rb["ok"] is True, rb
    rb_cs = rb["state"]["player_country"]
    assert abs(float(rb_cs["cash"]) - controlled_cash) < 0.01
    assert abs(float(rb_cs["resource_trade_total"]) - controlled_total) < 0.01

    # Load restores the saved controlled state with the same resource fields.
    loaded = client.post("/api/game/load", json={"id": sid}).json()
    assert loaded["ok"] is True, loaded
    loaded_cs = loaded["state"]["player_country"]
    assert abs(float(loaded_cs["cash"]) - controlled_cash) < 0.01
    assert abs(float(loaded_cs["resource_trade_total"]) - controlled_total) < 0.01
    assert "steel" in loaded["state"]["market"]


def test_market_weekly_history_and_30d_change(client, game_module):
    new_game(client, "DE")
    gm = game_module.game
    with gm.lock:
        st = gm.require_state()
        market = st["market"]
        for d in range(1, 36):
            economy.market_step(st, day=d)
        steel = market["steel"]
        assert len(steel["history"]) >= 5
        ref = steel["history"][-5] if len(steel["history"]) >= 5 else steel["base_price"]
        # The implementation compares against the price four weekly entries back (28 days).
        hist_before_last = steel["history"][:-1]
        ref = hist_before_last[-4] if len(hist_before_last) >= 4 else steel["base_price"]
        assert abs(steel["change_30d"] - round((steel["price"] / ref - 1.0) * 100.0, 2)) < 0.011
        assert len(steel["history"]) <= 320


def test_production_quote_cancel_manpower_sandbox_and_recipes(client, game_module):
    new_game(client, "DE")
    gm = game_module.game
    cat = client.get("/api/production/catalog").json()
    assert cat["ok"] is True
    assert cat["max_quantity"] > 999
    assert "steel_available" in cat and "steel_price" in cat
    tank = next(it for it in cat["items"] if it["recipe"] == "tank")

    with gm.lock:
        st = gm.require_state()
        cs = st["countries"]["DE"]
        cs["cash"] = 1000.0
        cs["manpower_used"] = 0.0
        cs["resources"]["steel"]["stock"] = 1.5

    out = submit_and_process(client, "/api/production/order", json={"recipe": "tank", "quantity": 2}).json()
    assert out["ok"] is True, out
    order = out["order"]
    steel_price = float(cat["steel_price"])
    base = round(float(tank["cost"]) * 2, 3)
    shortfall = 4.0 - 1.5
    import_cost = round(shortfall * steel_price, 3)
    assert order["quantity"] == 2
    assert abs(order["base_cost"] - base) < 0.011
    assert abs(order["import_cost"] - import_cost) < 0.011
    assert abs(order["cost"] - round(base + import_cost, 3)) < 0.011
    assert abs(order["manpower"] - 96.0) < 1e-6
    with gm.lock:
        st = gm.require_state()
        cs = st["countries"]["DE"]
        assert abs(cs["cash"] - (1000.0 - order["cost"])) < 0.011
        assert cs["resources"]["steel"]["stock"] == 0.0
        assert abs(cs["manpower_used"] - 96.0) < 1e-6

    cancelled = submit_and_process(client, "/api/production/cancel", json={"order_id": order["id"]}).json()
    assert cancelled["ok"] is True, cancelled
    with gm.lock:
        st = gm.require_state()
        cs = st["countries"]["DE"]
        expected_refund = round(float(order["cost"]) * 0.35, 3)
        assert abs(cs["cash"] - (1000.0 - order["cost"] + expected_refund)) < 0.02
        assert cs["manpower_used"] == 0.0

    # Sandbox orders neither charge the budget nor refund on cancellation.
    with gm.lock:
        st = gm.require_state()
        st["rules"]["sandbox"] = True
        cs = st["countries"]["DE"]
        cs["cash"] = 100.0
        cs["manpower_used"] = 0.0
        cs["resources"]["steel"]["stock"] = 100.0
    sandbox_order = submit_and_process(client, "/api/production/order", json={"recipe": "infantry", "quantity": 1}).json()
    assert sandbox_order["ok"] is True, sandbox_order
    with gm.lock:
        cs = gm.require_state()["countries"]["DE"]
        assert abs(cs["cash"] - 100.0) < 1e-6
    sandbox_cancel = submit_and_process(client, "/api/production/cancel", json={"order_id": sandbox_order["order"]["id"]}).json()
    assert sandbox_cancel["ok"] is True, sandbox_cancel
    with gm.lock:
        st = gm.require_state()
        cs = st["countries"]["DE"]
        assert abs(cs["cash"] - 100.0) < 1e-6
        assert cs["manpower_used"] == 0.0
        st["rules"]["sandbox"] = False

    # Recipe resolution: ammo is its own recipe, never fallback to missiles.
    with gm.lock:
        st = gm.require_state()
    assert resolve_recipe(st, "DE", None, "ammo", None) == ("ammo", "ammo")
    assert resolve_recipe(st, "DE", "ammo", None, "ammo") == ("ammo", "ammo")
    assert resolve_recipe(st, "DE", None, "Пехота", None) == ("infantry", "infantry")
    # A model-only "ammo" request resolves to the ammo recipe, never a missile fallback.
    assert resolve_recipe(st, "DE", None, None, "ammo") == ("ammo", "ammo")
    with pytest.raises(ValueError):
        resolve_recipe(st, "DE", None, None, "unknown-model")


def test_production_quantity_stocks_military_equipment_and_civilian_output(client, game_module):
    new_game(client, "DE")
    gm = game_module.game
    with gm.lock:
        st = gm.require_state()
        cs = st["countries"]["DE"]
        cs["cash"] = 1000.0
        cs["manpower_used"] = 0.0
        cs["resources"]["steel"]["stock"] = 1000.0
        units_before = len(st["units"])
        infantry_stock_before = int(st["production"]["stock"].get("infantry", 0))

    order = submit_and_process(client, "/api/production/order", json={"recipe": "infantry", "quantity": 3}).json()
    assert order["ok"] is True, order
    oid = order["order"]["id"]
    with gm.lock:
        st = gm.require_state()
        rec = next(o for o in st["production"]["orders"] if o["id"] == oid)
        rec["days_left"] = 1
        assert abs(st["countries"]["DE"]["manpower_used"] - 300.0) < 1e-6
    adv = client.post("/api/game/advance", json={"days": 1, "stop": []}).json()
    assert adv["ok"] is True, adv
    with gm.lock:
        st = gm.require_state()
        assert len(st["units"]) == units_before
        assert int(st["production"]["stock"]["infantry"]) == infantry_stock_before + 3
        assert int(st["production"]["stock_by_model"][f"{rec['recipe']}|{rec['model']}"]) == 3
        rec = next(o for o in st["production"]["orders"] if o["id"] == oid)
        assert rec["status"] == "done" and "spawned_units" not in rec
        assert st["countries"]["DE"]["manpower_used"] == 0.0

    # Civilian output reaches both the production warehouse and country resources.
    civil = submit_and_process(client, "/api/production/order", json={"recipe": "electronics", "quantity": 1}).json()
    assert civil["ok"] is True, civil
    cid = civil["order"]["id"]
    with gm.lock:
        st = gm.require_state()
        cs = st["countries"]["DE"]
        res = cs["resources"]["electronics"]
        res["production"] = 0.0
        res["consumption"] = 0.0
        res["stock"] = 5.0
        stock_before = int(st["production"]["stock"].get("electronics", 0))
        rec = next(o for o in st["production"]["orders"] if o["id"] == cid)
        rec["days_left"] = 1
        units_total = int(rec["units_total"])
    adv2 = client.post("/api/game/advance", json={"days": 1, "stop": []}).json()
    assert adv2["ok"] is True, adv2
    with gm.lock:
        st = gm.require_state()
        cs = st["countries"]["DE"]
        assert int(st["production"]["stock"].get("electronics", 0)) == stock_before + units_total
        assert abs(float(cs["resources"]["electronics"]["stock"]) - (5.0 + units_total)) < 1e-3
        assert cs["manpower_used"] == 0.0


def test_equipment_can_be_added_to_a_formation_and_returned_to_stock(client, game_module):
    new_game(client, "DE")
    gm = game_module.game
    catalog = client.get("/api/production/catalog").json()
    tank = next(item for item in catalog["items"] if item["recipe"] == "tank")
    model = next(variant["name"] for variant in tank["variants"] if variant["unlocked"])
    with gm.lock:
        st = gm.require_state()
        unit = st["units"][0]
        unit_id = unit["id"]
        already_in_unit = sum(part["quantity"] for part in unit.get("composition", [])
                              if part.get("kind") == "tank" and part.get("name") == model)
        st["production"]["stock"]["tank"] = 2
        st["production"]["stock_by_model"][f"tank|{model}"] = 2

    added = submit_and_process(client, "/api/units/equipment/add", json={
        "unit_id": unit_id, "recipe": "tank", "model": model, "quantity": 2,
    }).json()
    assert added["ok"] is True, added
    unit = next(unit for unit in _state(client)["units"] if unit["id"] == unit_id)
    tank_part = next(part for part in unit["composition"] if part["kind"] == "tank" and part["name"] == model)
    assert tank_part["quantity"] == already_in_unit + 2
    assert _state(client)["production"]["stock"]["tank"] == 0
    assert _state(client)["production"]["model_stock"]["tank"][model] == 0

    rejected = submit_and_process(client, "/api/units/equipment/add", json={
        "unit_id": unit_id, "recipe": "tank", "model": model, "quantity": 1,
    }).json()
    assert rejected["ok"] is False

    removed = submit_and_process(client, "/api/units/equipment/remove", json={
        "unit_id": unit_id, "recipe": "tank", "model": model, "quantity": 1,
    }).json()
    assert removed["ok"] is True, removed
    unit = next(unit for unit in _state(client)["units"] if unit["id"] == unit_id)
    tank_part = next(part for part in unit["composition"] if part["kind"] == "tank" and part["name"] == model)
    assert tank_part["quantity"] == already_in_unit + 1
    assert _state(client)["production"]["stock"]["tank"] == 1
    assert _state(client)["production"]["model_stock"]["tank"][model] == 1


def test_country_model_stocks_start_separately_and_legacy_stock_stays_with_player(client, game_module):
    new_game(client, "DE")
    state = game_module.game.require_state()
    inventories = state["production"]["stock_by_country"]
    assert set(inventories) == set(state["countries"])
    assert all(bucket["stock"] and bucket["stock_by_model"] for bucket in inventories.values()), [
        cc for cc, bucket in inventories.items() if not bucket["stock"] or not bucket["stock_by_model"]
    ]

    german_tank_key = next(key for key in inventories["DE"]["stock_by_model"] if key.startswith("tank|"))
    german_model = german_tank_key.split("|", 1)[1]
    before_us = production._model_stock(state, "US", "tank", german_model)
    before_de = production._model_stock(state, "DE", "tank", german_model)
    assert before_de > 0
    production._change_model_stock(state, "DE", "tank", german_model, -1)
    assert production._model_stock(state, "DE", "tank", german_model) == before_de - 1
    assert production._model_stock(state, "US", "tank", german_model) == before_us

    legacy = copy.deepcopy(state)
    legacy["production"].pop("stock_by_country", None)
    legacy["production"].pop("_legacy_stock_migrated", None)
    legacy["production"]["stock"] = {"tank": 7}
    legacy["production"]["stock_by_model"] = {"tank|Leopard 2": 7}
    migrated = production.catalog_view(legacy, "DE")
    assert migrated["stock"]["tank"] == 7
    assert production._model_stock(legacy, "US", "tank", "Leopard 2") == 0


def test_modern_drone_production_requires_research_and_consumes_multiple_materials(client, game_module):
    new_game(client, "DE")
    gm = game_module.game
    model = "Luna NG · reconnaissance UAV"
    with gm.lock:
        state = gm.require_state()
        technology = state["countries"]["DE"].setdefault("technology", {})
        technology.setdefault("researched", []).extend(
            tech for tech in ("defense_3", "fleet_DE_drone_luna_ng")
            if tech not in technology.get("researched", [])
        )
        cs = state["countries"]["DE"]
        cs["cash"] = 1000.0
        cs["resources"]["steel"]["stock"] = 100.0
        cs["resources"]["aluminum"]["stock"] = 0.01
        cs["resources"]["electronics"]["stock"] = 0.02
        cs["resources"]["semiconductors"]["stock"] = 0.001

    catalog = client.get("/api/production/catalog").json()
    drone = next(item for item in catalog["items"] if item["recipe"] == "drone")
    assert drone["available"] is True
    variant = next(item for item in drone["variants"] if item["name"] == model)
    assert variant["unlocked"] is True

    result = submit_and_process(client, "/api/production/order", json={
        "recipe": "drone", "model": model, "quantity": 1,
    }).json()
    assert result["ok"] is True, result
    order = result["order"]
    assert order["materials_need"] == {"aluminum": 0.05, "electronics": 0.12, "semiconductors": 0.015}
    assert order["materials_shortfall"]["aluminum"] > 0
    assert order["materials_import_cost"] > 0
    with gm.lock:
        resources = gm.require_state()["countries"]["DE"]["resources"]
        assert resources["aluminum"]["stock"] == 0
        assert resources["electronics"]["stock"] == 0
        assert resources["semiconductors"]["stock"] == 0


def test_resource_atlas_is_geological_and_mining_uses_its_cells(client):
    from server.basins import MINERAL_RESOURCES, RESOURCE_ATLAS, yield_at

    new_game(client, "DE")
    atlas = client.get("/api/map/resources").json()
    assert atlas["ok"] is True
    assert atlas["source_url"] == "https://mrdata.usgs.gov/mrds/"
    assert set(MINERAL_RESOURCES) <= {item["id"] for item in atlas["resources"]}
    resource_by_id = {item["id"]: item for item in atlas["resources"]}
    for key in MINERAL_RESOURCES:
        bands = resource_by_id[key]["bands"]
        assert [band["level"] for band in bands] == sorted(band["level"] for band in bands)
        assert len(bands) == 3 and all(band["rings"] for band in bands)
    silver = next(item for item in atlas["resources"] if item["id"] == "silver")
    assert silver["site_count"] > 0 and len(silver["bands"]) == 3
    assert all(band["rings"] for band in silver["bands"])
    assert any(
        abs((point[0] + 180) * 2 - round((point[0] + 180) * 2)) > 1e-5
        for band in silver["bands"] for ring in band["rings"] for point in ring
    )
    cell = next(cell for cell in RESOURCE_ATLAS["resources"]
                if cell["id"] == "silver")["cells"][0]
    lon = -180 + (cell[0] + 0.25) * RESOURCE_ATLAS["cell_size_degrees"]
    lat = -90 + (cell[1] + 0.25) * RESOURCE_ATLAS["cell_size_degrees"]
    factor, _district = yield_at("silver_mine", lon, lat)
    assert factor > 0
    assert yield_at("silver_mine", 0, 0)[0] == 0


def test_validation_rejects_corrupt_production_and_legacy_orders_still_load(client, game_module):
    new_game(client, "DE")
    exported = client.get("/api/game/export").json()
    before_saves = len(client.get("/api/game/saves").json()["saves"])

    bad_orders = copy.deepcopy(exported)
    bad_orders["production"]["orders"] = ["oops"]
    r = client.post("/api/game/import", json={"state": bad_orders, "name": "Плохие заказы"}).json()
    assert r["ok"] is False and "production.orders" in r["error"]

    bad_dup = copy.deepcopy(exported)
    order = {"id": "o_dup", "country": exported["player"], "recipe": "infantry", "status": "done"}
    bad_dup["production"]["orders"] = [dict(order), dict(order)]
    r = client.post("/api/game/import", json={"state": bad_dup, "name": "Дубли заказов"}).json()
    assert r["ok"] is False and "дублир" in r["error"]

    bad_stock = copy.deepcopy(exported)
    bad_stock["production"]["stock"] = {"tank": "many"}
    r = client.post("/api/game/import", json={"state": bad_stock, "name": "Плохой склад"}).json()
    assert r["ok"] is False and "production.stock" in r["error"]

    bad_model_stock = copy.deepcopy(exported)
    bad_model_stock["production"]["stock_by_model"] = {"tank|T-90": -1}
    r = client.post("/api/game/import", json={"state": bad_model_stock, "name": "Плохой модельный склад"}).json()
    assert r["ok"] is False and "stock_by_model" in r["error"]

    bad_quantity = copy.deepcopy(exported)
    bad_quantity["production"]["orders"] = [{**order, "id": "o_badq", "quantity": "много"}]
    r = client.post("/api/game/import", json={"state": bad_quantity, "name": "Плохое количество"}).json()
    assert r["ok"] is False and "quantity" in r["error"]

    assert len(client.get("/api/game/saves").json()["saves"]) == before_saves

    # A legacy-style minimal order without optional numeric fields remains loadable.
    legacy = copy.deepcopy(exported)
    legacy["production"]["orders"] = [{"id": "o_legacy", "country": legacy["player"],
                                       "recipe": "infantry", "status": "done"}]
    legacy["production"].pop("stock", None)
    imp = client.post("/api/game/import", json={"state": legacy, "name": "Старый заказ"}).json()
    assert imp["ok"] is True, imp
    new_game(client, "DE")


def test_market_fallback_ai_per_capita_and_hardened_imports(client, game_module):
    new_game(client, "DE")
    exported = client.get("/api/game/export").json()
    gm = game_module.game
    with gm.lock:
        st = gm.require_state()
        cs = st["countries"]["DE"]
        steel_m = st["market"]["steel"]
        price_before = float(steel_m["price"])
        base = float(steel_m.get("base_price") or price_before)
        steel_m["price"] = float("nan")
        p = economy.resource_price_local(st, cs, "steel")
        expected = base / 1000.0 * float(cs.get("fx", 1.0))
        assert math.isfinite(p) and abs(p - expected) < 1e-9

        r = cs["resources"]["steel"]
        r["production"] = 0.0
        r["consumption"] = 0.0
        r["stock"] = 0.0
        economy._country_resources_step(st, cs, days=1)
        assert math.isfinite(float(r["price"])) and abs(float(r["price"]) - base) < 1e-3
        assert math.isfinite(float(r["trade_value"]))
        steel_m["price"] = price_before

        # AI country monthly per-capita uses USD GDP even when FX != 1.
        other = next(cc for cc in st["countries"] if cc != "DE")
        ocs = st["countries"][other]
        ocs["fx"] = 2.0
        ocs["gdp"] = 200.0
        ocs["gdp_usd"] = 100.0
        ocs["population"] = 1_000_000.0
        st["day"] = 30
        economy.world_step_monthly(st)
        assert abs(ocs["gdp_usd"] - ocs["gdp"] / 2.0) < 1e-6
        assert abs(ocs["gdp_per_capita"] - ocs["gdp_usd"] * 1e9 / ocs["population"]) < 1e-3

        # Defensive engine clamp: a legacy order with an absurd quantity cannot hang.
        probe = copy.deepcopy(st)
        probe["production"]["orders"] = [{
            "id": "o_huge", "country": "DE", "recipe": "infantry", "name": "Пехотная группа",
            "quantity": 999, "units_total": 999, "manpower": 0.0, "days_left": 1,
            "total_days": 10, "status": "active",
        }]
        before_units = len(probe["units"])
        stock_before = int(probe["production"].get("stock", {}).get("infantry", 0))
        production.production_step(probe)
        assert len(probe["units"]) == before_units
        assert probe["production"]["stock"]["infantry"] - stock_before == 999

    bad_market = copy.deepcopy(exported)
    bad_market["market"]["steel"]["price"] = "abc"
    r = client.post("/api/game/import", json={"state": bad_market, "name": "Битый рынок"}).json()
    assert r["ok"] is False and "market.steel.price" in r["error"]

    bad_hist = copy.deepcopy(exported)
    bad_hist["market"]["steel"]["history"] = [100.0, "x"]
    r = client.post("/api/game/import", json={"state": bad_hist, "name": "Битая история"}).json()
    assert r["ok"] is False and "market.steel.history" in r["error"]

    bad_qty = copy.deepcopy(exported)
    bad_qty["production"]["orders"] = [{
        "id": "o_big", "country": exported["player"], "recipe": "infantry",
        "status": "active", "quantity": 2**53,
    }]
    r = client.post("/api/game/import", json={"state": bad_qty, "name": "Слишком много"}).json()
    assert r["ok"] is False and "quantity" in r["error"]

    bad_trade = copy.deepcopy(exported)
    bad_trade["countries"][exported["player"]]["resource_trade_total"] = "много"
    r = client.post("/api/game/import", json={"state": bad_trade, "name": "Битый баланс"}).json()
    assert r["ok"] is False and "resource_trade_total" in r["error"]


def test_scenario_new_country_per_capita_uses_usd():
    from server import scenarios
    from server.world import world
    cs = scenarios._new_country_state(world, "NEW", {
        "name": "Тест", "gdp_usd": 100.0, "fx": 2.0, "population": 1_000_000,
    })
    assert cs["gdp"] == 200.0 and cs["gdp_usd"] == 100.0
    assert abs(cs["gdp_per_capita"] - 100.0 * 1e9 / 1_000_000) < 1e-6
