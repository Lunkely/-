"""Tests for the scenario editor (theme 41), map layers (theme 42) and science/technology (theme 20)."""
from __future__ import annotations

import copy

from conftest import submit_and_process, new_game


def _delete_scenario(client, sid: str) -> None:
    client.delete(f"/api/scenarios/{sid}")


def _save_scenario(client, scenario: dict) -> dict:
    sid = scenario.get("id")
    if sid:
        _delete_scenario(client, sid)
    r = client.post("/api/scenarios", json=scenario)
    body = r.json()
    assert r.status_code == 200 and body.get("ok"), body
    return body


def _template(client) -> dict:
    r = client.get("/api/scenarios/template")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["scenario"]["format"] == "meridian-scenario"
    assert body["scenario"]["version"] == 1
    return body["scenario"]


def test_scenario_validation_crud_and_errors(client):
    listing = client.get("/api/scenarios").json()
    assert listing["ok"] is True and listing["format"] == "meridian-scenario"
    ids = {s["id"] for s in listing["scenarios"]}
    assert {"world2026", "world2024"} <= ids

    tpl = _template(client)
    assert tpl["id"] == "cold-peace-2030"
    assert tpl["player"] == "DE"
    assert tpl["countries"]["NEW"]["flag"] == "⚓"
    assert "_documentation" in tpl

    # Valid template passes both raw and wrapped validation.
    for payload in (tpl, {"scenario": tpl}):
        v = client.post("/api/scenarios/validate", json=payload).json()
        assert v["ok"] is True, v
        assert v["errors"] == []
        assert v["scenario"]["start_date"] == "2030-03-01"
        assert v["scenario"]["countries"]["NEW"]["capital"] == "Гданьск"

    # Warnings for unknown fields/rules, but still valid.
    warn = copy.deepcopy(tpl)
    warn["id"] = "pytest-warnings"
    warn["rules"]["unknown_rule"] = 1
    warn["countries"]["DE"]["mystery"] = "ignored"
    wv = client.post("/api/scenarios/validate", json=warn).json()
    assert wv["ok"] is True, wv
    assert any("unknown_rule" in w for w in wv["warnings"])
    assert any("mystery" in w for w in wv["warnings"])
    assert "unknown_rule" not in wv["scenario"]["rules"]

    bad_cases = []
    bad_id = copy.deepcopy(tpl)
    bad_id["id"] = "BAD ID"
    bad_cases.append((bad_id, "id"))
    bad_pop = copy.deepcopy(tpl)
    bad_pop["countries"]["NEW"]["population"] = -5
    bad_cases.append((bad_pop, "population"))
    bad_flag = copy.deepcopy(tpl)
    bad_flag["countries"]["NEW"]["flag"] = ""
    bad_cases.append((bad_flag, "flag"))
    bad_color = copy.deepcopy(tpl)
    bad_color["countries"]["NEW"]["color"] = "red"
    bad_cases.append((bad_color, "color"))
    bad_new = copy.deepcopy(tpl)
    bad_new["id"] = "pytest-no-territory"
    bad_new["countries"]["ZZZ"] = {"name": "Нигде"}
    bad_cases.append((bad_new, "ZZZ"))
    bad_region = copy.deepcopy(tpl)
    bad_region["regions"]["XX-1"] = "NEW"
    bad_cases.append((bad_region, "regions"))
    bad_region_cc = copy.deepcopy(tpl)
    bad_region_cc["regions"]["DE-117"] = "ZZ"
    bad_cases.append((bad_region_cc, "regions"))
    bad_player = copy.deepcopy(tpl)
    bad_player["player"] = "ZZ"
    bad_cases.append((bad_player, "player"))
    bad_base = copy.deepcopy(tpl)
    bad_base["base"] = "world1999"
    bad_cases.append((bad_base, "base"))
    bad_date = copy.deepcopy(tpl)
    bad_date["start_date"] = "2030-13-45"
    bad_cases.append((bad_date, "start_date"))
    bad_rule = copy.deepcopy(tpl)
    bad_rule["rules"]["aggression"] = 99
    bad_cases.append((bad_rule, "aggression"))
    bad_tech = copy.deepcopy(tpl)
    bad_tech["technologies"] = {"NEW": ["warp_drive_9"]}
    bad_cases.append((bad_tech, "warp_drive_9"))
    bad_rel = copy.deepcopy(tpl)
    bad_rel["relations"] = [{"a": "DE", "b": "DE", "value": 50}]
    bad_cases.append((bad_rel, "relations"))
    bad_org = copy.deepcopy(tpl)
    bad_org["organizations"] = [{"id": "x", "name": "Союз", "members": ["ZZ"]}]
    bad_cases.append((bad_org, "organizations"))
    for bad, needle in bad_cases:
        v = client.post("/api/scenarios/validate", json=bad).json()
        assert v["ok"] is False, (needle, bad)
        assert any(needle in e for e in v["errors"]), (needle, v["errors"])

    # Malformed JSON returns an explicit JSON error.
    r = client.post("/api/scenarios/validate", content=b"{oops",
                    headers={"content-type": "application/json"})
    assert r.status_code == 400
    assert r.json()["ok"] is False and "JSON" in r.json()["error"]

    # Saving an invalid scenario is rejected and nothing is stored.
    bad_save = client.post("/api/scenarios", json=bad_id)
    assert bad_save.status_code == 400
    assert bad_save.json()["ok"] is False
    assert client.get("/api/scenarios/pytest-bad").status_code == 404

    # Save, read back, list, then delete a custom scenario.
    sc = copy.deepcopy(tpl)
    sc["id"] = "pytest-scenario-crud"
    sc["name"] = "Проверочный сценарий"
    saved = _save_scenario(client, sc)
    assert saved["id"] == "pytest-scenario-crud"
    assert any(s["id"] == "pytest-scenario-crud" and s.get("custom")
               for s in saved["scenarios"])
    got = client.get("/api/scenarios/pytest-scenario-crud").json()
    assert got["ok"] is True and got["custom"] is True
    assert got["scenario"]["name"] == "Проверочный сценарий"
    assert "_documentation" not in got["scenario"]
    builtin = client.get("/api/scenarios/world2026").json()
    assert builtin["ok"] is True and builtin["custom"] is False
    assert client.get("/api/scenarios/no-such-scenario").status_code == 404

    # Built-in scenarios cannot be deleted; missing ones return 404.
    r = client.delete("/api/scenarios/world2026")
    assert r.status_code == 400 and r.json()["ok"] is False
    assert client.delete("/api/scenarios/no-such-scenario").status_code == 404

    deleted = client.delete("/api/scenarios/pytest-scenario-crud").json()
    assert deleted["ok"] is True
    assert all(s["id"] != "pytest-scenario-crud" for s in deleted["scenarios"])
    assert client.get("/api/scenarios/pytest-scenario-crud").status_code == 404


def test_custom_scenario_new_game_events_and_map(client):
    tpl = _template(client)
    sc = copy.deepcopy(tpl)
    sc["id"] = "pytest-new-country"
    sc["name"] = "Балтийский тест"
    sc["player"] = "NEW"
    sc["countries"]["NEW"]["cash"] = 30
    sc["technologies"] = {"DE": ["industry_2"], "NEW": ["energy_1", "transport_1"], "PL": ["energy_2"]}
    _save_scenario(client, sc)
    try:
        r = client.post("/api/game/new", json={"player": "NEW", "scenario": "pytest-new-country"})
        body = r.json()
        assert r.status_code == 200 and body["ok"] is True, body
        st = body["state"]
        assert st["scenario"] == "pytest-new-country"
        assert st["scenario_name"] == "Балтийский тест"
        assert st["start_date"] == "2030-03-01"
        assert st["date"] == "2030-03-01" and st["day"] == 0
        assert "2030" in st["date_label"]
        assert st["player"] == "NEW"
        pc = st["player_country"]
        assert pc["name"] == "Балтийский союз" and pc["flag"] == "⚓"
        assert pc["capital"] == "Гданьск" and pc["symbol"] == "€"
        assert pc["regions"] == 2 and len(pc["region_ids"]) == 2
        assert pc["cash"] == 30
        assert st["countries"]["NEW"]["name"] == "Балтийский союз"
        assert st["countries"]["NEW"]["regions_count"] == 2
        assert st["countries"]["DE"]["relation"] == 68.0
        assert any("Запущен сценарий" in j["text"] for j in st["journal"])
        assert any("Историческая предыстория сценария" in j["text"] for j in st["journal"])
        assert any("Балтийский тест" in n["title"] for n in st["news"])

        # Map data reflects the custom state, including the new country.
        md = client.get("/api/map/data").json()
        assert md["ok"] is True
        assert md["scenario"] == "pytest-new-country"
        assert md["scenario_name"] == "Балтийский тест"
        assert md["player"] == "NEW"
        assert md["countries"]["NEW"]["name"] == "Балтийский союз"
        assert md["countries"]["NEW"]["flag"] == "⚓"
        assert any(z[0] == "NEW" for z in md["zones"])

        # Advance past the scripted event and verify it fires (news + journal).
        adv = client.post("/api/game/advance", json={"days": 93, "stop": []}).json()
        assert adv["ok"] is True, adv
        assert adv["state"]["date"] == "2030-06-02"
        assert any("Балтийский экономический форум" in n["title"] for n in adv["state"]["news"])
        assert any("Сценарное событие: Балтийский экономический форум" in j["text"]
                   for j in adv["state"]["journal"])
    finally:
        _delete_scenario(client, "pytest-new-country")


def test_research_with_partner_validation_and_completion(client, game_module):
    tpl = _template(client)
    sc = copy.deepcopy(tpl)
    sc["id"] = "pytest-research"
    sc["name"] = "Научный тест"
    sc["player"] = "DE"
    sc["relations"] = [{"a": "DE", "b": "IT", "value": 90},
                       {"a": "DE", "b": "FR", "value": 10},
                       {"a": "DE", "b": "NEW", "value": 68},
                       {"a": "NL", "b": "NEW", "value": 74}]
    sc["countries"]["DE"]["cash"] = 50
    sc["technologies"] = {"PL": ["energy_2"]}
    _save_scenario(client, sc)
    try:
        new_game(client, "DE", "pytest-research")

        tv = client.get("/api/technology").json()
        assert tv["ok"] is True and len(tv["branches"]) == 12
        assert len(tv["technologies"]) >= 48
        row = next(t for t in tv["technologies"] if t["id"] == "energy_2")
        assert row["status"] == "available"
        assert row["requires"] == ["energy_1"]
        assert row["cost"] > 0 and row["days"] > 0 and row["daily_cost"] > 0

        partners = client.get("/api/technology/partners/energy_2").json()
        assert partners["ok"] is True
        pccs = {p["cc"] for p in partners["partners"]}
        assert "IT" in pccs and "FR" not in pccs
        bad_partner = client.get("/api/technology/partners/no-such-tech").json()
        assert bad_partner["ok"] is False and "Неизвестная технология" in bad_partner["error"]

        bad_starts = [
            ({"tech_id": "energy_2", "partners": ["FR"]}, "не готова"),
            ({"tech_id": "energy_2", "partners": ["ZZ"]}, "не найдена"),
            ({"tech_id": "energy_2", "funding": "abc"}, "funding"),
            ({"tech_id": "energy_2", "funding": True}, "funding"),
            ({"tech_id": "energy_2", "partners": ["IT", "NL", "FR"]}, "не более двух"),
            ({"tech_id": "no-such-tech"}, "Неизвестная технология"),
        ]
        for payload, needle in bad_starts:
            rr = submit_and_process(client, "/api/technology/research", json=payload).json()
            assert rr["ok"] is False, (payload, rr)
            assert needle in rr["error"], (payload, rr)

        started = submit_and_process(client, "/api/technology/research", json={
            "tech_id": "energy_2", "funding": 1.25, "partners": ["IT"],
        }).json()
        assert started["ok"] is True, started
        active = started["active"]
        assert active["tech"] == "energy_2"
        assert active["name"] == "Умные энергосети"
        assert active["funding"] == 1.25
        assert active["partners"] == ["IT"]
        assert active["partner_share"] == 0.2
        assert active["speed"] > 1.25
        assert active["days_left"] == active["total_days"] == 270
        assert active["daily_player"] < active["daily_cost"]

        second = submit_and_process(client, "/api/technology/research", json={"tech_id": "industry_2"}).json()
        assert second["ok"] is True and len(second["active_projects"]) == 2
        third = submit_and_process(client, "/api/technology/research", json={"tech_id": "transport_2"}).json()
        assert third["ok"] is True and len(third["active_projects"]) == 3
        extra = ["medicine_2", "civil_energy_01_1", "civil_energy_02_1"]
        for count, tid in enumerate(extra, 4):
            result = submit_and_process(client, "/api/technology/research", json={"tech_id": tid}).json()
            assert result["ok"] and len(result["active_projects"]) == count, result
        seventh = submit_and_process(client, "/api/technology/research", json={"tech_id": "civil_energy_03_1"}).json()
        assert not seventh["ok"] and "не более 6" in seventh["error"]
        for tid in extra:
            assert submit_and_process(client, "/api/technology/cancel", json={"tech_id": tid}).json()["ok"]

        cancelled = submit_and_process(client, "/api/technology/cancel", json={"tech_id": "energy_2"}).json()
        assert cancelled["ok"] is True and len(cancelled["active_projects"]) == 2
        cancelled = submit_and_process(client, "/api/technology/cancel", json={"tech_id": "industry_2"}).json()
        assert cancelled["ok"] is True and len(cancelled["active_projects"]) == 1
        cancelled = submit_and_process(client, "/api/technology/cancel", json={}).json()
        assert cancelled["ok"] is True and cancelled["active"] is None
        again_cancel = submit_and_process(client, "/api/technology/cancel", json={}).json()
        assert again_cancel["ok"] is False and "не найдено" in again_cancel["error"]

        # Restart with a partner and advance until the technology completes.
        started = submit_and_process(client, "/api/technology/research", json={
            "tech_id": "energy_2", "funding": 1.5, "partners": ["IT"],
        }).json()
        assert started["ok"] is True, started
        researched_before = started["researched_count"]
        adv = client.post("/api/game/advance", json={"days": 200, "stop": []}).json()
        assert adv["ok"] is True, adv
        after = client.get("/api/technology").json()
        assert after["active"] is None
        assert after["researched_count"] == researched_before + 1
        assert after["licenses_count"] == 0
        row = next(t for t in after["technologies"] if t["id"] == "energy_2")
        assert row["status"] == "researched"
        st = client.get("/api/game/state").json()
        assert any("Исследование завершено: Умные энергосети" in j["text"] for j in st["journal"])
        assert any("международный проект с IT" in j["text"] for j in st["journal"])
        # The partner that joined the project also receives the technology.
        full = game_module.game.require_state()
        assert "energy_2" in full["countries"]["IT"]["technology"]["researched"]
    finally:
        _delete_scenario(client, "pytest-research")


def test_technology_license_market_funding_and_purchase(client):
    tpl = _template(client)
    poor = copy.deepcopy(tpl)
    poor["id"] = "pytest-license-poor"
    poor["player"] = "DE"
    poor["countries"]["DE"]["cash"] = 0
    poor["technologies"] = {"PL": ["energy_2"]}
    _save_scenario(client, poor)
    rich = copy.deepcopy(poor)
    rich["id"] = "pytest-license-rich"
    rich["countries"]["DE"]["cash"] = 30
    _save_scenario(client, rich)
    try:
        new_game(client, "DE", "pytest-license-poor")
        tv = client.get("/api/technology").json()
        market = {m["id"]: m for m in tv["license_market"]}
        assert "energy_2" in market
        assert [s["cc"] for s in market["energy_2"]["sellers"]] == ["PL"]
        assert market["energy_2"]["price"] > 0
        assert tv["license_sellers_interest"] >= 1

        # No money in the treasury: license and research are rejected explicitly.
        rr = submit_and_process(client, "/api/technology/license", json={"tech_id": "energy_2"}).json()
        assert rr["ok"] is False and "недостаточно средств" in rr["error"].lower()
        rr = submit_and_process(client, "/api/technology/license", json={"tech_id": "energy_2", "seller": "PL"}).json()
        assert rr["ok"] is False and "недостаточно средств" in rr["error"].lower()
        rr = submit_and_process(client, "/api/technology/license", json={"tech_id": "energy_2", "seller": "US"}).json()
        assert rr["ok"] is False and "не владеет" in rr["error"]
        rr = submit_and_process(client, "/api/technology/license", json={"tech_id": "no-such-tech"}).json()
        assert rr["ok"] is False and "Неизвестная технология" in rr["error"]
        rr = submit_and_process(client, "/api/technology/license", json={"tech_id": "energy_4"}).json()
        assert rr["ok"] is False and "не у кого купить" in rr["error"]
        rr = submit_and_process(client, "/api/technology/research", json={"tech_id": "energy_2"}).json()
        assert rr["ok"] is False and "недостаточно средств" in rr["error"].lower()

        # With enough cash the license is purchased from the chosen seller.
        new_game(client, "DE", "pytest-license-rich")
        before = client.get("/api/game/state").json()["player_country"]["cash"]
        bought = submit_and_process(client, "/api/technology/license",
                             json={"tech_id": "energy_2", "seller": "PL"}).json()
        assert bought["ok"] is True, bought
        assert bought["seller"] == "PL" and bought["price"] > 0
        assert bought["licenses_count"] == 1
        row = next(t for t in bought["technologies"] if t["id"] == "energy_2")
        assert row["status"] == "licensed"
        assert "energy_2" not in {m["id"] for m in bought["license_market"]}
        after = client.get("/api/game/state").json()["player_country"]["cash"]
        assert after < before
        assert any("Приобретена лицензия: Умные энергосети у Польша" in j["text"]
                   for j in client.get("/api/game/state").json()["journal"])
        again = submit_and_process(client, "/api/technology/license", json={"tech_id": "energy_2"}).json()
        assert again["ok"] is False and "уже доступна" in again["error"]
    finally:
        _delete_scenario(client, "pytest-license-poor")
        _delete_scenario(client, "pytest-license-rich")


def test_map_data_keeps_only_density_and_resource_layers(client):
    new_game(client, "DE")
    md = client.get("/api/map/data").json()
    assert md["ok"] is True
    expected = ["density", "resources"]
    assert [layer["id"] for layer in md["layers"]] == expected
    assert len(md["layers"]) == 2
    by_id = {layer["id"]: layer for layer in md["layers"]}
    assert by_id["density"]["kind"] == "numeric"
    assert by_id["density"]["min"] <= by_id["density"]["max"]
    assert by_id["density"]["unit"] == "чел./км²"
    assert by_id["resources"]["kind"] == "category"

    assert md["countries"]["DE"]["name"] == "Германия"
    assert md["countries"]["DE"]["flag"] == "🇩🇪"
    assert md["countries"]["DE"]["color"].startswith("#")
    assert len(md["zones"]) > 1000
    assert md["zone_fields"]["cc"] == 0 and md["zone_fields"]["ecology"] == 10
    field_count = len(md["zone_fields"])
    assert all(len(z) == field_count for z in md["zones"][:50])

    atlas = client.get("/api/map/resources").json()
    assert atlas["ok"] is True
    resources = {item["id"]: item for item in atlas["resources"]}
    assert {"coal", "iron_ore", "gold", "silver", "copper", "uranium"} <= resources.keys()
    silver = resources["silver"]
    assert silver["site_count"] > 0 and silver["bands"]
    assert all(ring[0] == ring[-1] for band in silver["bands"] for ring in band["rings"])
