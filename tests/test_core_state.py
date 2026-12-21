"""Core 1.0-rc package 1: GameState, construction mechanics and save integrity."""
from __future__ import annotations

import copy
import math

from conftest import submit_and_process, new_game
from server import construction, technology
from server.validation import validate_state


def _state(client):
    r = client.get("/api/game/state")
    assert r.status_code == 200, r.text[:300]
    return r.json()


def _region_point(st, idx=0):
    regs = [r for r in st["regions"].values() if r.get("centroid")]
    assert regs, "no regions with centroid in client state"
    r = regs[idx % len(regs)]
    return r, r["centroid"][0], r["centroid"][1]


def _free_region_point(st):
    buildings = st.get("buildings") or []
    for r in st.get("regions", {}).values():
        if not r.get("centroid"):
            continue
        lon, lat = r["centroid"]
        if all(abs(lon - float(b.get("lon", 999.0))) > 0.06
               or abs(lat - float(b.get("lat", 999.0))) > 0.06 for b in buildings):
            return r, lon, lat
    raise AssertionError("no free region centroid in client state")


def _start_at_free_point(state: dict, btype: str, region_id: str, lon: float, lat: float):
    """Try region centroid and small offsets until a free point inside the region is found."""
    for dx, dy in ((0.0, 0.0), (0.18, 0.1), (-0.18, 0.12), (0.1, -0.18),
                   (-0.12, -0.16), (0.26, 0.2), (-0.26, 0.18)):
        try:
            return construction.start_building(state, state["player"], btype,
                                               lon + dx, lat + dy)
        except ValueError as exc:
            if "Рядом уже расположен объект" in str(exc) or "Точка" in str(exc):
                continue
            raise
    raise AssertionError("не найдено свободное место для строительства")


def test_construction_steel_materials_and_funding_accounting(client, game_module):
    new_game(client, "DE")
    st_ui = _state(client)
    _, lon, lat = _region_point(st_ui)
    gm = game_module.game

    with gm.lock:
        st = gm.require_state()
        cs = st["countries"][st["player"]]
        cs["resources"]["steel"]["stock"] = 99999.0
    pv = client.post("/api/construction/preview",
                     json={"building_type": "hospital", "lon": lon, "lat": lat}).json()
    assert pv["ok"] is True, pv
    p = pv["preview"]
    assert p["steel_shortfall"] == 0 and p["materials_cost"] == 0
    assert abs(p["total_cost"] - p["cost"]) < 1e-6

    with gm.lock:
        st = gm.require_state()
        cs = st["countries"][st["player"]]
        cs["resources"]["steel"]["stock"] = 0.0
        cs["cash"] = 1e9
        cash0 = float(cs["cash"])
        n0 = len(st["buildings"])
    pv2 = client.post("/api/construction/preview",
                      json={"building_type": "hospital", "lon": lon, "lat": lat}).json()
    assert pv2["ok"] is True, pv2
    p2 = pv2["preview"]
    assert p2["steel_shortfall"] > 0 and p2["materials_cost"] > 0
    assert abs(p2["total_cost"] - (p2["cost"] + p2["materials_cost"])) < 0.01

    started = submit_and_process(client, "/api/construction/start", json={
        "building_type": "hospital", "lon": lon, "lat": lat, "funding": 1.5,
    }).json()
    assert started["ok"] is True, started
    b = started["building"]
    assert b["funding"] == 1.5
    assert b["speed_surcharge"] > 0 and b["materials_cost"] > 0
    expected_total = p2["cost"] + p2["materials_cost"] + b["speed_surcharge"]
    assert abs(b["cost"] - expected_total) < 0.02
    expected_days = max(7, int(round(p2["days"] / (1.0 + 0.5 * 0.8))))
    assert b["total_days"] == expected_days
    with gm.lock:
        st = gm.require_state()
        cs = st["countries"][st["player"]]
        assert abs((cash0 - float(cs["cash"])) - float(b["cost"])) < 0.02
        assert float(cs["resources"]["steel"]["stock"]) == 0.0
        assert len(st["buildings"]) == n0 + 1

    # Invalid inputs are rejected with JSON errors and do not mutate state.
    bad = submit_and_process(client, "/api/construction/start", json={
        "building_type": "hospital", "lon": 2.35, "lat": 48.85,
    }).json()
    assert bad["ok"] is False
    bad_json = client.post("/api/construction/preview", content=b"{oops",
                           headers={"content-type": "application/json"})
    assert bad_json.status_code in (400, 422) and bad_json.json().get("ok") is False
    st_fresh = _state(client)
    _, lon_free, lat_free = _free_region_point(st_fresh)
    bad_funding = submit_and_process(client, "/api/construction/start", json={
        "building_type": "hospital", "lon": lon_free, "lat": lat_free, "funding": "abc",
    }).json()
    assert bad_funding["ok"] is False

    with gm.lock:
        st = gm.require_state()
        before_n = len(st["buildings"])
        before_cash = float(st["countries"][st["player"]]["cash"])
        try:
            construction._clean_funding(float("nan"))
            assert False, "NaN funding must be rejected"
        except ValueError:
            pass
    # Insufficient funds must not append a building or change cash.
    with gm.lock:
        st = gm.require_state()
        st["countries"][st["player"]]["cash"] = 0.0
    st_fresh = _state(client)
    _, lon_free, lat_free = _free_region_point(st_fresh)
    poor = submit_and_process(client, "/api/construction/start", json={
        "building_type": "hospital", "lon": lon_free, "lat": lat_free,
    }).json()
    assert poor["ok"] is False and "Недостаточно средств" in poor["error"]
    with gm.lock:
        st = gm.require_state()
        assert len(st["buildings"]) == before_n
        assert float(st["countries"][st["player"]]["cash"]) == 0.0
    assert before_cash >= 0


def test_construction_effects_apply_upgrade_and_revert_exactly(client, game_module):
    new_game(client, "DE", rules={"sandbox": True})
    st_ui = _state(client)
    region_info, lon, lat = _region_point(st_ui)
    rid = region_info["id"]
    with game_module.game.lock:
        st = copy.deepcopy(game_module.game.require_state())
    cs = st["countries"][st["player"]]
    cap0 = int(st["production"].get("capacity_base", 12))
    cash0 = float(cs["cash"])

    b = _start_at_free_point(st, "military_factory", rid, lon, lat)
    industry0 = float(st["regions"][b["region"]].get("industry", 0.0))
    assert float(cs["cash"]) == cash0  # sandbox must not charge cash
    for _ in range(int(b["total_days"]) + 2):
        st["day"] += 1
        construction.construction_step(st)
        if b["status"] == "active":
            break
    assert b["status"] == "active"
    assert int(st["production"]["capacity_base"]) == cap0 + 2
    assert abs(float(st["regions"][b["region"]]["industry"]) - (industry0 + 5.0)) < 1e-6
    assert b["applied"]["military_lines"] == 2

    construction.upgrade_building(st, b["id"])
    assert b.get("upgrade")
    try:
        construction.upgrade_building(st, b["id"])
        assert False, "повторная модернизация должна отклоняться"
    except ValueError as exc:
        assert "уже идёт" in str(exc)
    for _ in range(int(b["upgrade"]["days_left"]) + 1):
        st["day"] += 1
        construction.construction_step(st)
        if "upgrade" not in b:
            break
    assert b["level"] == 2 and "upgrade" not in b
    assert int(st["production"]["capacity_base"]) == cap0 + 4
    assert abs(float(st["regions"][b["region"]]["industry"]) - (industry0 + 10.0)) < 1e-6
    assert b["applied"]["military_lines"] == 4

    construction.close_building(st, b["id"])
    assert b["status"] == "closed"
    assert int(st["production"]["capacity_base"]) == cap0
    assert abs(float(st["regions"][b["region"]]["industry"]) - industry0) < 1e-6
    assert b.get("applied") is None


def test_construction_resource_and_tech_bonus_revert(client, game_module):
    new_game(client, "DE", rules={"sandbox": True})
    st_ui = _state(client)
    region_info, lon, lat = _region_point(st_ui)
    rid = region_info["id"]
    with game_module.game.lock:
        st = copy.deepcopy(game_module.game.require_state())
    cs = st["countries"][st["player"]]
    steel0 = float(cs["resources"]["steel"]["production"])
    infra0 = technology.science_infra(st, cs)
    fx = float(cs.get("fx", 1.0))

    plant = _start_at_free_point(st, "steel_plant", rid, lon, lat)
    for _ in range(int(plant["total_days"]) + 2):
        st["day"] += 1
        construction.construction_step(st)
        if plant["status"] == "active":
            break
    assert plant["status"] == "active"
    expected_steel = steel0 + 0.6 * 0.35  # physical output is independent of currency
    assert abs(float(cs["resources"]["steel"]["production"]) - expected_steel) < 1e-4
    # FX change after construction must not change the amount reverted on closure.
    cs["fx"] = fx * 1.8
    construction.close_building(st, plant["id"])
    assert abs(float(cs["resources"]["steel"]["production"]) - steel0) < 1e-4
    cs["fx"] = fx

    # A science-oriented building applies tech_bonus to the country and science_infra.
    region2, lon2, lat2 = _region_point(st_ui, 1)
    uni = _start_at_free_point(st, "university", region2["id"], lon2, lat2)
    for _ in range(int(uni["total_days"]) + 2):
        st["day"] += 1
        construction.construction_step(st)
        if uni["status"] == "active":
            break
    assert uni["status"] == "active"
    assert abs(float(cs.get("building_tech_bonus", 0.0)) - 0.1) < 1e-6
    assert technology.science_infra(st, cs) > infra0
    construction.close_building(st, uni["id"])
    assert float(cs.get("building_tech_bonus", 0.0)) == 0.0
    assert abs(technology.science_infra(st, cs) - infra0) < 1e-6


def test_sandbox_cancel_does_not_credit_cash_and_copy_save_ids_are_unique(client, game_module, tmp_path):
    new_game(client, "DE", rules={"sandbox": True})
    st_ui = _state(client)
    region_info, lon, lat = _free_region_point(st_ui)
    rid = region_info["id"]
    with game_module.game.lock:
        st = copy.deepcopy(game_module.game.require_state())
    cs = st["countries"][st["player"]]
    cash0 = float(cs["cash"])
    b = _start_at_free_point(st, "school", rid, lon, lat)
    construction.cancel_building(st, b["id"])
    assert b["status"] == "cancelled"
    assert float(cs["cash"]) == cash0

    # Storage.copy_save creates distinct ids even when called twice in the same millisecond.
    storage = game_module.storage
    new_game(client, "DE")
    saved = client.post("/api/game/save", json={}).json()
    src_id = saved["meta"]["id"]
    c1 = storage.copy_save(src_id, "Копия 1")
    c2 = storage.copy_save(src_id, "Копия 2")
    assert c1 and c2 and c1["id"] != c2["id"]
    for meta in (c1, c2):
        storage.delete_save(meta["id"])


def test_save_load_advance_and_rollback_keep_construction_state(client, game_module):
    r = new_game(client, "DE")
    orig_id = r["id"]
    st = _state(client)
    _, lon, lat = _region_point(st)
    started = submit_and_process(client, "/api/construction/start", json={
        "building_type": "school", "lon": lon, "lat": lat,
    }).json()
    assert started["ok"] is True, started
    bid = started["building"]["id"]
    b0 = started["building"]

    adv1 = client.post("/api/game/advance", json={"days": 30, "stop": []}).json()
    assert adv1["ok"] is True and adv1["summary"]["days"] == 30
    st30 = _state(client)
    b30 = next(b for b in st30["buildings"] if b["id"] == bid)
    assert b30["status"] == "building"
    assert b30["days_left"] == b0["days_left"] - 30
    news30 = len(st30["news"])

    sa = client.post("/api/game/save_as", json={"name": "Пакет 1: состояние"}).json()
    assert sa["ok"] is True and sa["id"] != orig_id
    copy_id = sa["id"]

    adv2 = client.post("/api/game/advance", json={"days": 40, "stop": []}).json()
    assert adv2["ok"] is True and adv2["summary"]["days"] == 40
    st70 = _state(client)
    assert st70["day"] == 70

    # Original save was not mutated by advancing the copied game.
    loaded = client.post("/api/game/load", json={"id": orig_id}).json()
    assert loaded["ok"] is True and loaded["state"]["day"] == 30
    loaded_b = next(b for b in loaded["state"]["buildings"] if b["id"] == bid)
    assert loaded_b["days_left"] == b30["days_left"]

    # The copy saved at day 70 reloads with the same construction progress.
    loaded2 = client.post("/api/game/load", json={"id": copy_id}).json()
    assert loaded2["ok"] is True and loaded2["state"]["day"] == 70
    loaded2_b = next(b for b in loaded2["state"]["buildings"] if b["id"] == bid)
    assert loaded2_b["days_left"] == b30["days_left"] - 40

    # Rollback one step returns to the pre-advance state (day 30) and drops future news.
    rb = client.post("/api/game/rollback", json={"steps": 1}).json()
    assert rb["ok"] is True, rb
    assert rb["state"]["day"] == 30
    rb_b = next(b for b in rb["state"]["buildings"] if b["id"] == bid)
    assert rb_b["days_left"] == b30["days_left"]
    assert len(rb["state"]["news"]) == news30
    assert all(int(n.get("day", 0)) <= 30 for n in rb["state"]["news"])


def test_funding_reduction_keeps_progress_valid_and_save_loadable(client, game_module):
    new_game(client, "DE", rules={"sandbox": True})
    st_ui = _state(client)
    region_info, lon, lat = _free_region_point(st_ui)
    rid = region_info["id"]
    with game_module.game.lock:
        st = copy.deepcopy(game_module.game.require_state())
    b = _start_at_free_point(st, "school", rid, lon, lat)
    b["total_days"] = 100
    b["days_left"] = 100
    b["progress"] = 0.0
    construction.set_funding(st, b["id"], 0.5)
    assert b["funding"] == 0.5
    assert b["total_days"] == b["days_left"] == 200
    assert 0.0 <= b["progress"] <= 1.0
    st["day"] += 1
    construction.construction_step(st)
    assert b["status"] == "building"
    assert b["days_left"] <= b["total_days"]
    assert 0.0 <= b["progress"] <= 1.0
    validate_state(st, repair=False, context="funding test")

    # Funding changes after start settle the same speed surcharge as start_building.
    st["rules"]["sandbox"] = False
    cs = st["countries"][st["player"]]
    cs["cash"] = 100.0
    b["funding"] = 1.0
    b["total_days"] = 100
    b["days_left"] = 100
    b["progress"] = 0.0
    b["cost"] = 10.0
    b["materials_cost"] = 0.0
    b["speed_surcharge"] = 0.0
    construction.set_funding(st, b["id"], 1.5)
    assert abs(b["speed_surcharge"] - 2.5) < 1e-6 and abs(b["cost"] - 12.5) < 1e-6
    assert abs(cs["cash"] - 97.5) < 1e-6
    construction.set_funding(st, b["id"], 1.0)
    assert b["speed_surcharge"] == 0.0 and abs(b["cost"] - 10.0) < 1e-6
    assert abs(cs["cash"] - 100.0) < 1e-6
    cs["cash"] = 0.1
    try:
        construction.set_funding(st, b["id"], 1.5)
        assert False, "недостаточно средств на ускорение"
    except ValueError as exc:
        assert "Недостаточно средств" in str(exc)
    assert b["funding"] == 1.0 and abs(cs["cash"] - 0.1) < 1e-6

    # Partial progress is preserved consistently when funding changes mid-project.
    cs["cash"] = 100.0
    b["total_days"] = 100
    b["days_left"] = 50
    b["progress"] = 0.5
    construction.set_funding(st, b["id"], 1.5)
    elapsed = b["total_days"] - b["days_left"]
    assert elapsed == 50
    assert abs(b["progress"] - (50 / b["total_days"])) < 1e-3
    validate_state(st, repair=False, context="funding test 2")

    # The same flow through the API survives save/load.
    st2_ui = _state(client)
    _, lon2, lat2 = _free_region_point(st2_ui)
    started = submit_and_process(client, "/api/construction/start", json={
        "building_type": "school", "lon": lon2, "lat": lat2,
    }).json()
    assert started["ok"] is True, started
    bid = started["building"]["id"]
    with game_module.game.lock:
        stg = game_module.game.require_state()
        bl = next(x for x in stg["buildings"] if x["id"] == bid)
        bl["total_days"] = 100
        bl["days_left"] = 100
        bl["progress"] = 0.0
    assert submit_and_process(client, f"/api/construction/{bid}/funding", json={"funding": 0.5}).json()["ok"] is True
    adv = client.post("/api/game/advance", json={"days": 1, "stop": []}).json()
    assert adv["ok"] is True and adv["summary"]["days"] == 1
    saved = client.post("/api/game/save", json={"name": "Funding regression"}).json()
    assert saved["ok"] is True, saved
    sid = saved.get("id") or saved.get("meta", {}).get("id")
    loaded = client.post("/api/game/load", json={"id": sid}).json()
    assert loaded["ok"] is True, loaded
    lb = next(x for x in loaded["state"]["buildings"] if x["id"] == bid)
    assert 0.0 <= lb["progress"] <= 1.0 and lb["days_left"] <= lb["total_days"]


def test_validation_and_import_reject_corrupt_buildings_and_units(client, game_module):
    new_game(client, "DE")
    exported = client.get("/api/game/export").json()
    before_saves = len(client.get("/api/game/saves").json()["saves"])

    bad_lon = copy.deepcopy(exported)
    bad_lon["buildings"][0]["lon"] = 999.0
    r = client.post("/api/game/import", json={"state": bad_lon, "name": "Плохой объект"}).json()
    assert r["ok"] is False and "buildings" in r["error"]

    bad_status = copy.deepcopy(exported)
    bad_status["buildings"][0]["status"] = "exploded"
    r = client.post("/api/game/import", json={"state": bad_status, "name": "Плохой статус"}).json()
    assert r["ok"] is False and "status" in r["error"]

    bad_dup = copy.deepcopy(exported)
    bad_dup["buildings"].append(copy.deepcopy(bad_dup["buildings"][0]))
    r = client.post("/api/game/import", json={"state": bad_dup, "name": "Дубликат объекта"}).json()
    assert r["ok"] is False and "дублир" in r["error"]

    bad_res = copy.deepcopy(exported)
    cc = bad_res["player"]
    bad_res["countries"][cc]["resources"]["steel"]["stock"] = "oops"
    r = client.post("/api/game/import", json={"state": bad_res, "name": "Плохой ресурс"}).json()
    assert r["ok"] is False and "resources" in r["error"]

    bad_unit = copy.deepcopy(exported)
    bad_unit["units"][0]["hp"] = float("nan")
    try:
        validate_state(bad_unit, repair=True, context="тест")
        assert False, "NaN в hp должен отклоняться"
    except ValueError as exc:
        assert "units" in str(exc)

    # No failed import may create a save or switch the current game.
    assert len(client.get("/api/game/saves").json()["saves"]) == before_saves
    assert _state(client)["save_id"] != ""

    # Optional containers are repaired when missing, so old saves remain loadable.
    minimal = copy.deepcopy(exported)
    minimal.pop("buildings", None)
    minimal.pop("journal", None)
    imp = client.post("/api/game/import", json={"state": minimal, "name": "Восстановленный"}).json()
    assert imp["ok"] is True, imp
    assert imp["state"]["buildings"] == []
    new_game(client, "DE")


def test_import_rejects_bad_upgrade_coords_and_region(client, game_module):
    new_game(client, "DE")
    exported = client.get("/api/game/export").json()
    before_saves = len(client.get("/api/game/saves").json()["saves"])

    active = next((b for b in exported["buildings"] if b.get("status") == "active"), None)
    assert active is not None
    bad_upgrade = copy.deepcopy(exported)
    next(b for b in bad_upgrade["buildings"] if b["id"] == active["id"])["upgrade"] = "oops"
    r = client.post("/api/game/import", json={"state": bad_upgrade, "name": "Плохая модернизация"}).json()
    assert r["ok"] is False and "upgrade" in r["error"]

    bad_coords = copy.deepcopy(exported)
    bad_coords["buildings"][0].pop("lon", None)
    r = client.post("/api/game/import", json={"state": bad_coords, "name": "Без координат"}).json()
    assert r["ok"] is False and "lon" in r["error"]

    bad_region = copy.deepcopy(exported)
    rid = bad_region["buildings"][0]["region"]
    bad_region["regions"][rid].pop("name", None)
    r = client.post("/api/game/import", json={"state": bad_region, "name": "Без названия региона"}).json()
    assert r["ok"] is False and "regions" in r["error"] and "name" in r["error"]

    # Even if a malformed upgrade sneaks past validation, the daily tick must not crash.
    direct = copy.deepcopy(exported)
    nb = next(b for b in direct["buildings"] if b["id"] == active["id"])
    nb["upgrade"] = "oops"
    construction.construction_step(direct)
    assert next(b for b in direct["buildings"] if b["id"] == active["id"]).get("upgrade") is None

    assert len(client.get("/api/game/saves").json()["saves"]) == before_saves
    new_game(client, "DE")
