"""Tests for integrity hardening: validation, snapshot ownership, safe imports and cache reload."""
from __future__ import annotations

import json
import os

from conftest import new_game
from server import technology
from server.game import fuzzy_number


def _state(client):
    r = client.get("/api/game/state")
    assert r.status_code == 200, r.text[:300]
    return r.json()


def test_advance_payload_validation(client):
    new_game(client, "DE")
    bad_payloads = [
        {"days": -1},
        {"days": 0},
        {"days": 40000},
        {"days": "abc"},
        {"days": True},
        {"days": 1, "stop": 123},
        {"days": 1, "stop": [1]},
        {"days": 1, "stop": ["x" * 80]},
        {"days": 1, "stop_event_importance": 9},
        {"days": 1, "target_date": "not-a-date"},
    ]
    for payload in bad_payloads:
        r = client.post("/api/game/advance", json=payload)
        body = r.json()
        assert body.get("ok") is False, (payload, body)
        assert body.get("error"), payload
    st = _state(client)
    assert st["day"] == 0

    # Invalid raw JSON is rejected with a JSON error, not an HTML traceback.
    r = client.post("/api/game/advance", content=b"{not json", headers={"content-type": "application/json"})
    assert r.status_code in (400, 422)
    assert "application/json" in r.headers.get("content-type", "")


def test_new_game_parameter_validation(client):
    r = client.post("/api/game/new", json={"player": "DE", "scenario": "no-such"}).json()
    assert r["ok"] is False and "Сценарий не найден" in r["error"]
    r = client.post("/api/game/new", json={"player": "DE", "difficulty": "impossible"}).json()
    assert r["ok"] is False
    r = client.post("/api/game/new", json={"player": "D"}).json()
    assert r["ok"] is False
    r = client.post("/api/game/new", json={"player": "DE", "rules": {"unknown": True}}).json()
    assert r["ok"] is False
    r = client.post("/api/game/new", json={"player": "DE", "rules": {"aggression": 99}}).json()
    assert r["ok"] is False
    r = client.post("/api/game/new", json={"player": "DE", "rules": {"historical": "yes"}}).json()
    assert r["ok"] is False
    r = client.post("/api/game/new", content=b"[1,2,3]", headers={"content-type": "application/json"})
    assert r.status_code in (400, 422) and r.json().get("ok") is False


def test_rollback_and_branch_reject_foreign_or_invalid_snapshot(client):
    new_game(client, "DE")
    adv = client.post("/api/game/advance", json={"days": 3, "stop": []}).json()
    assert adv["ok"] is True
    old_snaps = client.get("/api/game/snapshots").json()["snapshots"]
    assert old_snaps
    foreign_snap = old_snaps[0]["id"]

    new_game(client, "FR")
    st = _state(client)
    assert st["player"] == "FR" and st["day"] == 0

    rb = client.post("/api/game/rollback", json={"snapshot_id": foreign_snap}).json()
    assert rb["ok"] is False and "текущем сохранении" in rb["error"]
    assert _state(client)["day"] == 0 and _state(client)["player"] == "FR"

    br = client.post("/api/game/branch", json={"snapshot_id": foreign_snap, "name": "Чужая"}).json()
    assert br["ok"] is False and _state(client)["save_id"] == st["save_id"]

    # Bad steps values must not rollback or branch unexpectedly.
    for steps in (0, -1, True, "2", 99):
        r = client.post("/api/game/rollback", json={"steps": steps}).json()
        assert r["ok"] is False, (steps, r)
    assert _state(client)["day"] == 0


def test_load_rejects_corrupted_save_and_import_rejects_bad_state(client, game_module):
    new_game(client, "DE")
    good = client.post("/api/game/save_as", json={"name": "Для порчи"}).json()
    assert good["ok"] is True
    sid = good["id"]
    new_game(client, "DE")
    original_id = client.get("/api/health").json()["save_id"]

    storage = game_module.storage
    with storage._lock:
        storage._conn.execute("UPDATE saves SET state=? WHERE id=?", ("{broken json", sid))
        storage._conn.commit()
    try:
        r = client.post("/api/game/load", json={"id": sid}).json()
        assert r["ok"] is False and "повреждён" in r["error"].lower()
        assert client.get("/api/health").json()["save_id"] == original_id
        r2 = client.get("/api/game/state").json()
        assert r2.get("active") is not False and r2.get("day") == 0
    finally:
        client.post("/api/game/delete", json={"id": sid})

    bad_states = [
        {"countries": {}, "player": "DE"},
        {"countries": {"DE": {"name": "Германия"}}, "player": "XX", "regions": {}, "day": 0, "date": "2026-01-01"},
        {"countries": {"DE": {"name": "Германия", "gdp": float("nan")}}, "player": "DE",
         "regions": {}, "day": 0, "date": "2026-01-01"},
        [],
    ]
    # NaN cannot be sent with standard JSON encoder; use an invalid type instead.
    bad_states[2]["countries"]["DE"]["gdp"] = "not-a-number"
    before = len(client.get("/api/game/saves").json()["saves"])
    for bad in bad_states:
        r = client.post("/api/game/import", json={"state": bad, "name": "Плохой импорт"}).json()
        assert r["ok"] is False, (bad, r)
    assert len(client.get("/api/game/saves").json()["saves"]) == before


def test_import_legacy_handles_bad_numbers(client):
    new_game(client, "DE")
    r = client.post("/api/game/import_legacy", json={
        "state": {
            "playerCountry": "FR",
            "cash": "12abc",
            "day": "abc",
            "policy": {"tax": "oops", "stability": 999, "vote": 50, "life": "77,5"},
        },
        "name": "Грязный импорт",
    }).json()
    assert r["ok"] is True, r
    st = r["state"]
    assert st["player"] == "FR"
    assert st["player_country"]["gov_support"] == 50
    assert st["player_country"]["life"] == 77.5
    assert st["player_country"]["stability"] <= 98
    # cash/policy.tax/day were invalid and ignored with warnings.
    assert any("cash" in w for w in st["legacy"]["warnings"])
    assert any("day" in w for w in st["legacy"]["warnings"])
    assert any("policy.tax" in w for w in st["legacy"]["warnings"])

    assert fuzzy_number("1 234,5") == 1234.5
    assert fuzzy_number("1,234.5") == 1234.5
    assert fuzzy_number("12abc") is None
    assert fuzzy_number(True) is None
    assert fuzzy_number(float("nan")) is None


def test_delete_save_cleans_snapshots(game_module):
    client = None
    storage = game_module.storage
    storage.save_game("save-clean-test", "Тест очистки", {
        "scenario": "world2026", "player": "DE", "day": 0, "date": "2026-01-01",
        "countries": {}, "regions": {},
    }, make_current=False, snapshot_label="Снимок")
    assert storage.list_snapshots("save-clean-test")
    storage.delete_save("save-clean-test")
    assert storage.save_meta("save-clean-test") is None
    assert storage.list_snapshots("save-clean-test") == []


def test_technology_catalog_reloads_on_file_change(tmp_path, monkeypatch):
    orig_catalog, orig_key = technology._CATALOG, technology._CATALOG_KEY
    catalog_file = tmp_path / "technologies.json"
    base = {"branches": [{"id": "energy", "name": "Энергетика"}],
            "techs": {"energy_1": {"name": "Первая", "branch": "energy", "tier": 1}}}
    catalog_file.write_text(json.dumps(base, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(technology, "SERVER_DATA_DIR", tmp_path)
    try:
        first = technology.catalog()
        assert first["techs"]["energy_1"]["name"] == "Первая"

        # Rewrite with a different size/content; mtime/size key must trigger reload.
        base["techs"]["energy_1"]["name"] = "Обновлённая технология"
        base["techs"]["energy_2"] = {"name": "Вторая", "branch": "energy", "tier": 2}
        stat = catalog_file.stat()
        catalog_file.write_text(json.dumps(base, ensure_ascii=False), encoding="utf-8")
        os.utime(catalog_file, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000))
        reloaded = technology.catalog()
        assert reloaded["techs"]["energy_1"]["name"] == "Обновлённая технология"
        assert "energy_2" in reloaded["techs"]

        # Broken JSON must raise a clear error and not poison the last good cache.
        catalog_file.write_text("{oops", encoding="utf-8")
        try:
            technology.catalog()
            assert False, "ожидалась ошибка повреждённого файла"
        except ValueError as exc:
            assert "повреждён" in str(exc)
        # Restore valid catalog for subsequent calls in the same process.
        catalog_file.write_text(json.dumps(base, ensure_ascii=False), encoding="utf-8")
        assert "energy_2" in technology.catalog()["techs"]
    finally:
        technology._CATALOG, technology._CATALOG_KEY = orig_catalog, orig_key
