from __future__ import annotations

import copy

import pytest

from server import units
from conftest import submit_and_process, new_game


class CorridorWorld:
    zones = [{"cc": "DE"}, {"cc": "NL"}]

    def zone_at(self, lon, lat):
        return 1 if 7.0 <= lon <= 7.15 else 0


def _formation(kind="infantry", x=6.7, y=50.5, composition=None):
    return {
        "id": "u1",
        "name": "Test formation",
        "country": "DE",
        "kind": kind,
        "lon": x,
        "lat": y,
        "hp": 100,
        "status": "ready",
        "composition": composition or [],
    }


def _state(unit, agreements=None):
    return {
        "player": "DE",
        "units": [unit],
        "buildings": [],
        "regions": {},
        "day": 0,
        "date": "2026-01-01",
        "journal": [],
        "news": [],
        "agreements": agreements or [],
    }


def test_group_route_is_computed_once_and_paths_are_independent(monkeypatch):
    from unittest.mock import Mock
    monkeypatch.setattr(units, "_cell_flag", lambda x, y: 4)
    route = Mock(wraps=units._find_land_route)
    monkeypatch.setattr(units, "_find_land_route", route)
    state = _state(_formation())
    state["units"].append(dict(_formation("tank"), id="u2"))
    a, b = units.order_move(state, ["u1", "u2"], 6.95, 50.5, world=CorridorWorld())
    assert route.call_count == 1
    assert a["goal"]["path"] == b["goal"]["path"]
    a["goal"]["path"].clear()
    assert b["goal"]["path"]


def test_ground_route_requires_transit_for_foreign_territory(monkeypatch):
    monkeypatch.setattr(units, "_cell_flag", lambda x, y: 4)
    state = _state(_formation())

    with pytest.raises(ValueError, match="маршрут"):
        units.order_move(state, ["u1"], 7.4, 50.5, world=CorridorWorld())

    assert state["units"][0].get("goal") is None


def test_active_transit_agreement_opens_partner_territory(monkeypatch):
    monkeypatch.setattr(units, "_cell_flag", lambda x, y: 4)
    agreement = {"type": "transit", "status": "active", "parties": ["DE", "NL"]}
    state = _state(_formation(), [agreement])

    moved = units.order_move(state, ["u1"], 7.4, 50.5, world=CorridorWorld())

    assert moved == [state["units"][0]]
    assert state["units"][0]["goal"]["path"]
    assert any(point["lon"] >= 7.0 for point in state["units"][0]["goal"]["path"])


def test_expired_transit_does_not_grant_access(monkeypatch):
    monkeypatch.setattr(units, "_cell_flag", lambda x, y: 4)
    expired = {"type": "transit", "status": "expired", "parties": ["DE", "NL"]}
    state = _state(_formation(), [expired])
    with pytest.raises(ValueError):
        units.order_move(state, ["u1"], 7.4, 50.5, world=CorridorWorld())


def test_withdrawn_transit_stops_a_march_before_partner_territory(monkeypatch):
    monkeypatch.setattr(units, "_cell_flag", lambda x, y: 4)
    agreement = {"type": "transit", "status": "active", "parties": ["DE", "NL"]}
    state = _state(_formation(), [agreement])
    unit = units.order_move(state, ["u1"], 7.4, 50.5, world=CorridorWorld())[0]
    agreement["status"] = "terminated"

    units.simulate_units(state, CorridorWorld())

    assert unit["goal"] is None
    assert unit["lon"] < 7.0


def test_transit_agreement_is_compatible_with_validated_saves(client, game_module):
    new_game(client, "DE")
    state = copy.deepcopy(game_module.game.require_state())
    unit = state["units"][0]
    unit["goal"] = {
        "x": unit["lon"] + 0.01,
        "y": unit["lat"],
        "path": [{"x": unit["lon"], "y": unit["lat"]}],
        "eta_days": 1,
        "total_km": 0.7,
    }
    agreement = {
        "id": "test-transit",
        "type": "transit",
        "status": "active",
        "parties": ["DE", "NL"],
        "signed_day": state["day"],
        "start_day": state["day"],
        "end_day": 0,
    }
    state["agreements"].append(agreement)
    validated = game_module._validate_state(state, repair=True, context="тест сохранения")
    assert validated["agreements"][-1] == agreement
    assert validated["units"][0]["goal"] == unit["goal"]
    state["agreements"][-1]["parties"] = ["DE", "MISSING"]
    with pytest.raises(ValueError, match="agreements"):
        game_module._validate_state(state, repair=True, context="тест повреждённого сохранения")


def test_move_endpoint_rejects_invalid_coordinates_without_mutating_units(client):
    new_game(client, "DE")
    before = client.get("/api/game/state").json()
    unit_id = before["units"][0]["id"]

    response = submit_and_process(client,
        "/api/units/move",
        json={"unit_ids": [unit_id], "lon": True, "lat": 52.0},
    )

    assert response.status_code == 400
    after = client.get("/api/game/state").json()
    assert next(unit for unit in after["units"] if unit["id"] == unit_id).get("goal") is None


def test_move_endpoint_returns_authoritative_road_route(client, game_module):
    new_game(client, "DE")
    state = game_module.game.require_state()
    unit = state["units"][0]
    unit.update(kind="infantry", lon=13.4, lat=52.52, status="ready", goal=None, composition=[])
    game_module.game.commit()

    response = submit_and_process(client,
        "/api/units/move",
        json={"unit_ids": [unit["id"]], "lon": 11.58, "lat": 48.14},
    )

    assert response.status_code == 200, response.text
    result = response.json()
    route = next(item for item in result["units"] if item["id"] == unit["id"])["goal"]
    assert route["route_version"] == 1
    assert route["path"] and route["eta_days"] > 0


def test_wide_rivers_require_a_hidden_crossing(monkeypatch):
    x, y = 5400, 1185
    flags = {(x, y): 28}
    crossings: set[tuple[int, int]] = set()
    monkeypatch.setattr(units, "_cell_flag", lambda cx, cy: flags.get((cx, cy), 4))
    monkeypatch.setattr(units, "_is_hidden_crossing", lambda cx, cy: (cx, cy) in crossings)

    bmp = _formation("apc", composition=[{"kind": "apc", "name": "БМП-2", "quantity": 1}])
    wheeled = _formation("apc", composition=[{"kind": "apc", "name": "БТР-82А", "quantity": 1}])

    # A road on a wide river is not a ford unless it is a hidden crossing.
    assert not units._cell_passable(bmp, x, y)
    assert not units._cell_passable(wheeled, x, y)
    crossings.add((x, y))
    assert units._cell_passable(bmp, x, y)
    assert units._cell_passable(wheeled, x, y)

    # Tracked IFVs cannot ford a plain wide-river cell either.
    crossings.clear()
    flags[(x, y)] = 20
    assert not units._cell_passable(bmp, x, y)

    # Any water cell without a hidden bridge is impassable, even for a BMP.
    flags[(x, y)] = 16
    assert not units._cell_passable(bmp, x, y)
    flags[(x, y)] = units._LAKE
    assert not units._cell_passable(bmp, x, y)
    flags[(x, y)] = 0
    assert not units._cell_passable(bmp, x, y)


def test_roads_are_faster_and_movement_coordinates_are_validated(monkeypatch):
    road_x, road_y = units._grid_index(6.7, 50.5)
    monkeypatch.setattr(
        units, "_cell_flag",
        lambda x, y: 12 if (x, y) == (road_x, road_y) else 4,
    )
    formation = _formation()
    road_speed = units._movement_multiplier(formation, 6.7, 50.5)
    offroad_speed = units._movement_multiplier(formation, 6.8, 50.5)
    assert road_speed > offroad_speed

    with pytest.raises(ValueError, match="границ"):
        units.order_move(_state(formation), ["u1"], float("nan"), 50.5, world=CorridorWorld())
    with pytest.raises(ValueError, match="числами"):
        units.order_move(_state(formation), ["u1"], True, 50.5, world=CorridorWorld())


def test_real_terrain_route_uses_land_and_rejects_open_water():
    from server.main import world

    formation = _formation(x=13.4, y=52.52)
    state = _state(formation)
    moved = units.order_move(state, ["u1"], 11.58, 48.14, world=world)
    assert moved and formation["goal"]["path"]
    road_points = sum(
        bool(units._cell_flag(*units._grid_index(point["lon"], point["lat"])) & units._ROAD)
        for point in formation["goal"]["path"]
    )
    assert road_points > len(formation["goal"]["path"]) // 2

    with pytest.raises(ValueError, match="море"):
        units.order_move(state, ["u1"], 0.0, 0.0, world=world)


def test_hidden_crossing_bitmap_is_not_served_to_players(client):
    response = client.get("/crossings.gz")

    assert response.status_code == 404


def test_generated_wide_rivers_block_vehicles_except_at_hidden_bridges():
    bmp = _formation("apc", composition=[{"kind": "apc", "name": "БМП-2", "quantity": 1}])
    infantry = _formation()

    # Middle Mississippi: one river cell has a hidden road crossing, another
    # nearby stretch has none.
    blocked = units._grid_index(-90.95, 32.4)
    bridged = units._grid_index(-90.95, 32.35)
    assert units._cell_flag(*blocked) & units._RIVER
    assert not units._is_hidden_crossing(*blocked)
    assert not units._cell_passable(infantry, *blocked)
    assert not units._cell_passable(bmp, *blocked)

    assert units._cell_flag(*bridged) & units._RIVER
    assert units._is_hidden_crossing(*bridged)
    assert units._cell_passable(infantry, *bridged)
    assert units._cell_passable(bmp, *bridged)

    # Amazon main stem is similarly impassable away from roads.
    amazon = units._grid_index(-60.75, -2.65)
    assert units._cell_flag(*amazon) & units._RIVER
    assert not units._is_hidden_crossing(*amazon)
    assert not units._cell_passable(bmp, *amazon)


def test_generated_lakes_are_impassable_for_every_ground_unit():
    lake = units._grid_index(-87.0, 43.0)  # Lake Michigan
    assert units._cell_flag(*lake) & units._LAKE
    for kind in ("infantry", "tank", "apc"):
        assert not units._cell_passable(_formation(kind), *lake)


def test_routes_go_around_lakes_by_the_shortest_land_path(monkeypatch):
    class FlatWorld:
        zones = [{"cc": "DE"}]

        def zone_at(self, lon, lat):
            return 0

    centre_x, centre_y = 7000, 2000
    lake = {(centre_x + 2, centre_y + dy) for dy in range(-2, 3)}
    monkeypatch.setattr(
        units, "_cell_flag",
        lambda x, y: units._LAKE if (x, y) in lake else units._LAND,
    )
    monkeypatch.setattr(units, "_is_hidden_crossing", lambda x, y: False)

    unit = _formation()
    start = (units._grid_lon(centre_x), units._grid_lat(centre_y))
    end = (units._grid_lon(centre_x + 4), units._grid_lat(centre_y))
    path, _cost = units._find_land_route(unit, start, end, _state(unit), FlatWorld(), {"DE"})

    cells = [units._grid_index(point["lon"], point["lat"]) for point in path]
    assert cells
    assert not any(cell in lake for cell in cells)
    assert any(abs(y - centre_y) >= 3 for _x, y in cells)
