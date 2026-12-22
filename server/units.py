"""Server-side movement of player formations along legal, terrain-aware paths."""
from __future__ import annotations

import gzip
import heapq
import math
from functools import lru_cache

from .config import ROOT
from .fleet import pace
from .lifecycle import add_journal, add_news

SPEED = {
    "infantry": 35.0, "tank": 62.0, "apc": 85.0, "artillery": 49.0,
    "aircraft": 640.0, "helicopter": 290.0, "missile": 45.0, "ship": 450.0,
}

_GRID_W = 14_400
_GRID_H = 7_200
_GRID_SIZE = _GRID_W * _GRID_H
_CELLS_PER_DEGREE = 40
_LAND = 4
_ROAD = 8
_RIVER = 16
_LAKE = 32
_TERRAIN: bytes | None = None
_CROSSINGS: bytes | None = None
_MAX_ROUTE_EXPANSIONS = 500_000


def haversine_km(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1, math.sqrt(a)))


def _terrain() -> bytes:
    global _TERRAIN
    if _TERRAIN is None:
        with gzip.open(ROOT / "terrain.gz", "rb") as source:
            data = source.read()
        if len(data) != _GRID_SIZE:
            raise ValueError("Невозможно загрузить данные проходимости карты")
        _TERRAIN = data
    return _TERRAIN


def _crossings() -> bytes:
    """Server-only bitmap of hidden road/river crossings.

    This file is intentionally not in the browser's static asset allowlist:
    crossings exist for route calculations but are invisible in the UI.
    """
    global _CROSSINGS
    if _CROSSINGS is None:
        try:
            with gzip.open(ROOT / "crossings.gz", "rb") as source:
                data = source.read()
        except FileNotFoundError:
            data = bytes(_GRID_SIZE)
        if len(data) != _GRID_SIZE:
            raise ValueError("Невозможно загрузить данные скрытых переходов карты")
        _CROSSINGS = data
    return _CROSSINGS


def _grid_index(lon: float, lat: float) -> tuple[int, int]:
    x = int(math.floor((((lon + 180.0) % 360.0) * _CELLS_PER_DEGREE)))
    y = int(math.floor((90.0 - lat) * _CELLS_PER_DEGREE))
    return min(_GRID_W - 1, x), max(0, min(_GRID_H - 1, y))


def _cell_flag(x: int, y: int) -> int:
    return _terrain()[y * _GRID_W + (x % _GRID_W)]


def _is_hidden_crossing(x: int, y: int) -> bool:
    return bool(_crossings()[y * _GRID_W + (x % _GRID_W)])


def _grid_lon(x: int) -> float:
    return ((x + 0.5) / _CELLS_PER_DEGREE) - 180.0


def _grid_lat(y: int) -> float:
    return 90.0 - ((y + 0.5) / _CELLS_PER_DEGREE)


def _is_ground_unit(unit: dict) -> bool:
    return unit.get("kind", "infantry") not in {"ship", "aircraft", "helicopter"}


def _base_speed(unit: dict) -> float:
    transport = 1.0
    if unit.get("kind") == "infantry":
        vehicles = sum(part.get("quantity", 0) for part in (unit.get("composition") or [])
                       if part.get("kind") in {"apc", "light_vehicle", "truck"})
        transport += min(0.35, vehicles * 0.05)
    return transport * pace(unit.get("kind", "infantry"), unit.get("model")) * max(
        0.35, float(unit.get("hp", 100)) / 100.0,
    )


def _movement_multiplier(unit: dict, lon: float, lat: float, state: dict | None = None) -> float:
    if not _is_ground_unit(unit):
        return 1.0
    x, y = _grid_index(lon, lat)
    flag = _cell_flag(x, y)
    multiplier = 1.3 if (flag & _ROAD or _is_hidden_crossing(x, y)) else 0.65
    if state:
        for building in state.get("buildings", []):
            if (building.get("type") == "road" and building.get("status") == "active"
                    and building.get("country") == unit.get("country")
                    and haversine_km(lon, lat, building["lon"], building["lat"]) <= 30):
                multiplier *= 1.3
                break
    if flag & 1:
        multiplier /= 1.3
    if flag & 2:
        multiplier /= 1.55
    return multiplier


def _speed(unit: dict, state: dict) -> float:
    return _base_speed(unit) * _movement_multiplier(
        unit, float(unit["lon"]), float(unit["lat"]), state,
    )


def transit_partners(state: dict, country: str) -> set[str]:
    partners = set()
    for agreement in state.get("agreements", []):
        if (not isinstance(agreement, dict) or agreement.get("status") != "active"
                or agreement.get("type") != "transit"):
            continue
        parties = agreement.get("parties")
        if isinstance(parties, list) and country in parties:
            partners.update(
                party for party in parties
                if isinstance(party, str) and party and party != country
            )
    if country == state["player"]:
        partners.update(b["country"] for b in state.get("conflicts", {}).values())
    return partners


def _cell_passable(unit: dict, x: int, y: int) -> bool:
    flag = _cell_flag(x, y)
    if _is_hidden_crossing(x, y) and flag & (_LAND | _RIVER):
        # A hidden bridge is the only way a ground formation enters a wide
        # river.  It is never advertised as a player-visible building.
        return True
    if flag & _LAKE:
        # Lakes are hard collisions for every ground unit, including tracked
        # IFVs.  A* simply routes around them along the shortest land path.
        return False
    if flag & _LAND:
        return not (flag & _RIVER)
    return False


def _zone_owners(state: dict, world) -> list:
    owners = [str(zone.get("cc") or "") for zone in world.zones]
    for region in state.get("regions", {}).values():
        try:
            zone = int(region.get("zone"))
        except (TypeError, ValueError):
            continue
        if 0 <= zone < len(owners) and region.get("country"):
            owners[zone] = str(region["country"])
    from .frontiers import borders
    for key, parts in borders(state, world).items():
        owners[int(key)] = (owners[int(key)], parts)
    return owners


@lru_cache(maxsize=250_000)
def _static_zone(world, x, y):
    # Only geography is immutable. Ownership and transit are resolved per order.
    return world.zone_at(_grid_lon(x), _grid_lat(y))


def _country_for_cell(world, owners: list, x: int, y: int, cache: dict[int, str | None]):
    key = y * _GRID_W + x
    if key not in cache:
        zone = _static_zone(world, x, y)
        cache[key] = owners[zone] if zone is not None and 0 <= zone < len(owners) else None
        if isinstance(cache[key], tuple):
            from .world import _point_in_ring
            owner, parts = cache[key]
            cache[key] = next((p["cc"] for p in reversed(parts)
                               if _point_in_ring(_grid_lon(x), _grid_lat(y), p["ring"])), owner)
    return cache[key]


def _find_land_route(unit: dict, start: tuple[float, float], end: tuple[float, float],
                     state: dict, world, permitted: set[str]) -> tuple[list[dict], float]:
    sx, sy = _grid_index(*start)
    ex, ey = _grid_index(*end)
    if not _cell_passable(unit, ex, ey):
        raise ValueError("Сухопутное формирование нельзя направить в открытое море")
    if not _cell_passable(unit, sx, sy):
        raise ValueError("Текущее положение формирования не находится на проходимой суше")
    owners = _zone_owners(state, world)
    country_cache: dict[int, str | None] = {}

    @lru_cache(maxsize=32768)
    def owner_allowed(x: int, y: int) -> bool:
        if not _cell_passable(unit, x, y):
            return False
        owner = _country_for_cell(world, owners, x, y, country_cache)
        return bool(owner and owner in permitted)

    if not owner_allowed(sx, sy):
        raise ValueError("Формирование находится вне доступной территории")
    if not owner_allowed(ex, ey):
        raise ValueError("Для входа на территорию этой страны требуется действующее соглашение о транзите")

    source, target = sy * _GRID_W + sx, ey * _GRID_W + ex
    if source == target:
        distance = haversine_km(*start, *end)
        if distance <= 0.02:
            return [], 0.0
        multiplier = _movement_multiplier(unit, *start, state)
        return [{"lon": end[0], "lat": end[1]}], distance / multiplier

    target_lon, target_lat = _grid_lon(ex), _grid_lat(ey)
    # Weighted A* for long trips. Retain the original local road search.
    weight = 1.55 if haversine_km(*start, *end) > 180 else 1.0
    def heuristic(x: int, y: int) -> float:
        return haversine_km(_grid_lon(x), _grid_lat(y), target_lon, target_lat) * weight / 1.3

    frontier = [(heuristic(sx, sy), 0.0, source)]
    costs = {source: 0.0}
    parent: dict[int, int] = {}
    settled = set()
    expansions = 0
    while frontier and expansions < _MAX_ROUTE_EXPANSIONS:
        _estimate, negative_cost, current = heapq.heappop(frontier)
        current_cost = -negative_cost
        if current in settled:
            continue
        settled.add(current)
        if current == target:
            cells = []
            cell = current
            while cell != source:
                cells.append(cell)
                cell = parent[cell]
            cells.reverse()
            return _route_waypoints(
                cells, start, end,
                lambda x, y: _country_for_cell(world, owners, x, y, country_cache),
            ), current_cost
        expansions += 1
        x, y = current % _GRID_W, current // _GRID_W
        lat = _grid_lat(y)
        longitude_scale = max(0.01, math.cos(math.radians(lat)))
        for dy in (-1, 0, 1):
            ny = y + dy
            if not 0 <= ny < _GRID_H:
                continue
            for dx in (-1, 0, 1):
                if not (dx or dy):
                    continue
                nx = (x + dx) % _GRID_W
                neighbor = ny * _GRID_W + nx
                if neighbor in settled or not owner_allowed(nx, ny):
                    continue
                # Do not let diagonal steps cut across an intervening lake or border.
                if dx and dy:
                    if (not owner_allowed(nx, y)
                            or not owner_allowed(x, ny)):
                        continue
                step_km = 111.2 / _CELLS_PER_DEGREE * math.hypot(
                    dx * longitude_scale, dy,
                )
                flag = _cell_flag(nx, ny)
                multiplier = 1.3 if (flag & _ROAD or _is_hidden_crossing(nx, ny)) else 0.65
                if flag & 1:
                    multiplier /= 1.3
                if flag & 2:
                    multiplier /= 1.55
                next_cost = current_cost + step_km / multiplier
                if next_cost >= costs.get(neighbor, math.inf):
                    continue
                costs[neighbor] = next_cost
                parent[neighbor] = current
                heapq.heappush(
                    frontier,
                    (next_cost + heuristic(nx, ny), -next_cost, neighbor),
                )
    raise ValueError(
        "Не удалось построить маршрут без открытого моря или территории стран, "
        "с которыми нет соглашения о транзите"
    )


def _route_waypoints(cells: list[int], start: tuple[float, float],
                     end: tuple[float, float], country_at) -> list[dict]:
    """Compress straight, uniform-terrain stretches while retaining safe turns."""
    out: list[dict] = []
    previous_direction: tuple[int, int] | None = None
    previous_class: tuple[bool, bool, bool, bool, str | None] | None = None
    last_point = None
    previous_x, previous_y = _grid_index(*start)
    for key in cells:
        x, y = key % _GRID_W, key // _GRID_W
        dx = (x - previous_x + _GRID_W // 2) % _GRID_W - _GRID_W // 2
        dy = y - previous_y
        direction = (0 if not dx else (1 if dx > 0 else -1),
                     0 if not dy else (1 if dy > 0 else -1))
        flag = _cell_flag(x, y)
        feature = (bool(flag & _ROAD), bool(flag & _RIVER), bool(flag & _LAKE),
                   bool(flag & 1), bool(flag & 2), country_at(x, y))
        point = {"lon": _grid_lon(x), "lat": _grid_lat(y)}
        if (last_point is not None
                and (direction != previous_direction or feature != previous_class)):
            out.append(last_point)
        last_point = point
        previous_direction, previous_class = direction, feature
        previous_x, previous_y = x, y
    if last_point is not None:
        out.append(last_point)
    if not out or haversine_km(out[-1]["lon"], out[-1]["lat"], end[0], end[1]) > 0.05:
        out.append({"lon": end[0], "lat": end[1]})
    return out


def _validate_coordinate(lon: float, lat: float) -> tuple[float, float]:
    if isinstance(lon, bool) or isinstance(lat, bool):
        raise ValueError("Координаты маршрута должны быть числами")
    try:
        x, y = float(lon), float(lat)
    except (TypeError, ValueError) as exc:
        raise ValueError("Координаты маршрута должны быть числами") from exc
    if not math.isfinite(x) or not math.isfinite(y) or not -180 <= x <= 180 or not -90 <= y <= 90:
        raise ValueError("Координаты маршрута вне допустимых границ")
    return x, y


def order_move(state: dict, unit_ids: list[str], lon: float, lat: float,
               path: list[dict] | None = None, world=None) -> list[dict]:
    # Keep the optional legacy parameter, but always rebuild routes from trusted map data.
    cc = state["player"]
    lon, lat = _validate_coordinate(lon, lat)
    wants = set(unit_ids)
    selected = [u for u in state["units"] if u["id"] in wants and u.get("country") == cc]
    if not selected:
        return []

    permitted = {cc}
    if world is not None:
        permitted.update(transit_partners(state, cc))

    # Plan all selected routes before changing any unit, so a rejected order is atomic.
    plans: list[tuple[dict, list[dict], float, float]] = []
    routes = {}
    for unit in selected:
        start = _validate_coordinate(unit.get("lon"), unit.get("lat"))
        if _is_ground_unit(unit):
            if world is None:
                raise ValueError("Для сухопутного маршрута недоступны данные карты")
            # Ground formations share terrain rules, but advance independently.
            if start not in routes:
                routes[start] = _find_land_route(unit, start, (lon, lat), state, world, permitted)
            route, weighted_distance = routes[start]
            points = [point.copy() for point in route]
        else:
            points = [{"lon": lon, "lat": lat}]
            weighted_distance = haversine_km(*start, lon, lat)
        total = sum(
            haversine_km(
                start[0] if i == 0 else points[i - 1]["lon"],
                start[1] if i == 0 else points[i - 1]["lat"],
                point["lon"], point["lat"],
            )
            for i, point in enumerate(points)
        )
        eta = max(1, int(math.ceil(weighted_distance / max(1.0, _base_speed(unit))))) if total > 0.5 else 0
        plans.append((unit, points, total, eta))

    for unit, points, total, eta in plans:
        unit["goal"] = {
            "lon": lon, "lat": lat, "path": points,
            "eta_days": eta, "total_km": round(total, 1), "route_version": 1,
        }
        unit["status"] = "moving" if eta > 0 else "ready"
        if eta == 0:
            unit["lon"], unit["lat"] = lon, lat
            unit["goal"] = None
    if plans and any(unit.get("status") == "moving" for unit, *_ in plans):
        names = ", ".join(unit["name"] for unit, *_ in plans[:3])
        add_journal(state, f"Приказ на перемещение: {names}" + ("…" if len(plans) > 3 else ""))
    return [unit for unit, *_ in plans]


def stop_units(state: dict, unit_ids: list[str]) -> list[dict]:
    wants = set(unit_ids)
    out = []
    for u in state["units"]:
        if u["id"] in wants and u.get("country") == state["player"]:
            if u.get("goal"):
                u["goal"] = None
                u["status"] = "ready"
                out.append(u)
    if out:
        add_journal(state, f"Перемещение остановлено: {len(out)} формирований")
    return out


def simulate_units(state: dict, world=None) -> None:
    for u in state["units"]:
        goal = u.get("goal")
        if not goal:
            continue
        path = goal.get("path") or [{"lon": goal["lon"], "lat": goal["lat"]}]
        if world is not None and _is_ground_unit(u):
            permitted = {state["player"], *transit_partners(state, state["player"])}
            if goal.get("route_version") != 1:
                try:
                    route, cost = _find_land_route(
                        u, (float(u["lon"]), float(u["lat"])),
                        (float(goal["lon"]), float(goal["lat"])), state, world, permitted,
                    )
                except (KeyError, TypeError, ValueError):
                    route = None
                if route is None:
                    u["goal"] = None
                    u["status"] = "ready"
                    if u.get("country") == state["player"]:
                        add_journal(state, f"Маршрут прекращён: для {u['name']} нет законного сухопутного пути")
                    continue
                if not route:
                    u["lon"], u["lat"] = float(goal["lon"]), float(goal["lat"])
                    u["goal"] = None
                    u["status"] = "ready"
                    continue
                path = route
                goal["path"] = route
                goal["route_version"] = 1
                goal["eta_days"] = max(1, int(math.ceil(cost / max(1.0, _base_speed(u)))))

            owners = _zone_owners(state, world)
            country_cache: dict[int, str | None] = {}
            current_x, current_y = _grid_index(float(u["lon"]), float(u["lat"]))
            current_owner = _country_for_cell(world, owners, current_x, current_y, country_cache)
            if (current_owner not in permitted or not path
                    or not _cell_passable(u, *_grid_index(
                        float(path[0]["lon"]), float(path[0]["lat"]),
                    ))):
                u["goal"] = None
                u["status"] = "ready"
                if u.get("country") == state["player"]:
                    add_journal(state, f"Маршрут остановлен: нет доступа к следующему участку пути {u['name']}")
                continue
            next_x, next_y = _grid_index(float(path[0]["lon"]), float(path[0]["lat"]))
            next_owner = _country_for_cell(world, owners, next_x, next_y, country_cache)
            if next_owner not in permitted:
                u["goal"] = None
                u["status"] = "ready"
                if u.get("country") == state["player"]:
                    add_journal(state, f"Маршрут остановлен: соглашение о транзите больше не действует для {u['name']}")
                continue
        budget = _base_speed(u)
        x, y = float(u["lon"]), float(u["lat"])
        route_blocked = False
        while budget > 1e-6 and path:
            dest = path[0]
            if world is not None and _is_ground_unit(u):
                dest_x, dest_y = _grid_index(float(dest["lon"]), float(dest["lat"]))
                if (not _cell_passable(u, dest_x, dest_y)
                        or _country_for_cell(world, owners, dest_x, dest_y, country_cache) not in permitted):
                    route_blocked = True
                    break
            d = haversine_km(x, y, dest["lon"], dest["lat"])
            if d <= 0.02:
                path.pop(0)
                continue
            multiplier = _movement_multiplier(
                u, (x + float(dest["lon"])) / 2, (y + float(dest["lat"])) / 2, state,
            )
            possible_km = budget * multiplier
            fraction = min(1.0, possible_km / d)
            x += (dest["lon"] - x) * fraction
            y += (dest["lat"] - y) * fraction
            budget -= d * fraction / multiplier
            if fraction >= 1.0:
                path.pop(0)
        if route_blocked:
            u["goal"] = None
            u["status"] = "ready"
            if u.get("country") == state["player"]:
                add_journal(state, f"Маршрут остановлен: транзитный доступ отозван для {u['name']}")
            continue
        u["lon"], u["lat"] = round(x, 4), round(y, 4)
        if not path:
            u["goal"] = None
            u["status"] = "ready"
            if u.get("country") == state["player"]:
                add_journal(state, f"Формирование прибыло к месту назначения: {u['name']}")
                add_news(state, f"Формирование «{u['name']}» завершило марш передислокацию",
                         "Подразделение прибыло в назначенный район.",
                         "Моя страна", 1, u.get("country"), u["lon"], u["lat"])
        else:
            goal["path"] = path
            goal["lon"], goal["lat"] = path[-1]["lon"], path[-1]["lat"]
            remaining = 0.0
            remaining_cost = 0.0
            px, py = x, y
            for point in path:
                distance = haversine_km(px, py, point["lon"], point["lat"])
                multiplier = _movement_multiplier(
                    u, (px + float(point["lon"])) / 2, (py + float(point["lat"])) / 2, state,
                )
                remaining += distance
                remaining_cost += distance / multiplier
                px, py = point["lon"], point["lat"]
            goal["total_km"] = round(remaining, 1)
            goal["eta_days"] = max(1, int(math.ceil(remaining_cost / max(1.0, _base_speed(u)))))
            u["status"] = "moving"
