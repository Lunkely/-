"""Estimated starting formations deployed along the player's land borders."""
from __future__ import annotations

import math
from collections import defaultdict

from .fleet import DATA, row_fields
from .lifecycle import next_id, capital_coords

GENERIC = {
    "infantry": "Мотопехотное подразделение",
    "tank": "Основной боевой танк",
    "apc": "БТР / БМП",
    "artillery": "Артиллерия и ПВО",
    "aircraft": "Разведывательный БПЛА",
    "helicopter": "Ударный вертолёт",
}
ROLE_LABELS = {
    "mechanized": "Мотопехотная бригада",
    "armored": "Танковая бригада",
    "infantry": "Пехотная бригада",
    "artillery": "Артиллерийская группа",
    "recon": "Разведывательный батальон",
    "reserve": "Резервная группа",
}
ROLE_EQUIPMENT = {
    "mechanized": (18, 58, 14, 0, 1),
    "armored": (38, 42, 18, 0, 2),
    "infantry": (7, 32, 14, 0, 0),
    "artillery": (9, 24, 34, 0, 0),
    "recon": (5, 24, 9, 4, 1),
    "reserve": (10, 34, 12, 0, 0),
}


def _owner_by_zone(state: dict, world) -> list[str]:
    owners = [str(zone.get("cc") or "") for zone in world.zones]
    for region in state.get("regions", {}).values():
        if not isinstance(region, dict):
            continue
        try:
            index = int(region.get("zone"))
        except (TypeError, ValueError):
            continue
        if 0 <= index < len(owners) and region.get("country"):
            owners[index] = str(region["country"])
    return owners


def _border_sectors(state: dict, world) -> dict[str, dict[str, tuple[int, ...]]]:
    owners = _owner_by_zone(state, world)
    signature = tuple(owners)
    cache = getattr(world, "_starting_border_cache", None)
    if not isinstance(cache, dict):
        cache = {}
        world._starting_border_cache = cache
    if signature in cache:
        return cache[signature]

    edge_owners: dict[tuple[tuple[float, float], tuple[float, float]], set[tuple[str, int]]] = defaultdict(set)
    for index, zone in enumerate(world.zones):
        country = owners[index]
        for ring in zone.get("rings", []):
            points = [(round(float(point[0]), 4), round(float(point[1]), 4)) for point in ring]
            if len(points) < 2:
                continue
            if points[0] != points[-1]:
                points.append(points[0])
            for start, end in zip(points, points[1:]):
                if start == end:
                    continue
                edge = (start, end) if start < end else (end, start)
                edge_owners[edge].add((country, index))

    sectors: dict[str, dict[str, set[int]]] = defaultdict(lambda: defaultdict(set))
    for adjacent in edge_owners.values():
        if len(adjacent) < 2:
            continue
        for country, index in adjacent:
            for other, _other_index in adjacent:
                if country and other and country != other:
                    sectors[country][other].add(index)

    result = {
        country: {
            neighbor: tuple(sorted(zone_ids))
            for neighbor, zone_ids in neighbors.items()
        }
        for country, neighbors in sectors.items()
    }
    # The Russia–North Korea land border is missing from the source polygons' shared edges.
    russian_border_zone = world.zone_at(130.75, 42.4, "RU")
    if russian_border_zone is not None and owners[russian_border_zone] == "RU":
        result.setdefault("RU", {}).setdefault("KP", (russian_border_zone,))
    if len(cache) >= 8:
        cache.clear()
    cache[signature] = result
    return result


def _relation(state: dict, country: str, neighbor: str) -> float:
    relations = state["countries"][country].get("relations") or {}
    other_relations = state["countries"].get(neighbor, {}).get("relations") or {}
    value = relations.get(neighbor, other_relations.get(country, 50.0))
    try:
        return max(0.0, min(100.0, float(value)))
    except (TypeError, ValueError):
        return 50.0


def _country_sites(zone_ids: list[int] | tuple[int, ...], world) -> list[tuple[float, float, int]]:
    sites: list[tuple[float, float, int]] = []
    seen: set[tuple[int, float, float]] = set()
    for index in zone_ids:
        places = world.places_by_zone.get(index, [])
        if places:
            top_places = sorted(places, key=lambda place: float(place[0] or 0), reverse=True)[:4]
            candidates = [(float(place[1]), float(place[2])) for place in top_places]
        else:
            candidates = [tuple(world.zones[index]["centroid"])]
        for lon, lat in candidates:
            key = (index, round(lon, 4), round(lat, 4))
            if key not in seen:
                sites.append((lon, lat, index))
                seen.add(key)
    return sites


def _allocate_border_groups(count: int, neighbors: list[str], relations: dict[str, float]) -> dict[str, int]:
    if not neighbors:
        return {}
    if count < len(neighbors):
        return {
            neighbor: 1
            for neighbor in sorted(neighbors, key=lambda item: (relations[item], item))[:count]
        }
    border_count = min(count, max(len(neighbors), round(count * 0.88)))
    allocation = {neighbor: 1 for neighbor in neighbors}
    remaining = border_count - len(neighbors)
    if remaining <= 0:
        return allocation
    weights = {
        neighbor: 0.3 + ((100.0 - relations[neighbor]) / 100.0) ** 2 * 2.7
        for neighbor in neighbors
    }
    total_weight = sum(weights.values())
    quotas = {neighbor: remaining * weights[neighbor] / total_weight for neighbor in neighbors}
    for neighbor, quota in quotas.items():
        allocation[neighbor] += math.floor(quota)
    leftovers = border_count - sum(allocation.values())
    priority = sorted(
        neighbors,
        key=lambda neighbor: (-(quotas[neighbor] % 1), relations[neighbor], neighbor),
    )
    for neighbor in priority[:leftovers]:
        allocation[neighbor] += 1
    return allocation


def _models_for_country(country: str) -> dict[str, list[tuple[str, str | None]]]:
    models = {}
    for kind, rows in DATA.get(country, {}).items():
        if kind not in GENERIC:
            continue
        models[kind] = [
            (fields["name"], fields["photo"])
            for fields in (row_fields(row) for row in rows)
            if not fields["ident"]
        ]
    return models


def _equipment_for_group(role: str, personnel: int, models: dict, group_index: int) -> list[dict]:
    tank, apc, artillery, aircraft, helicopter = ROLE_EQUIPMENT[role]
    scale = max(0.35, personnel / 3500)
    counts = {
        "tank": round(tank * scale),
        "apc": round(apc * scale),
        "artillery": round(artillery * scale),
        "aircraft": round(aircraft * scale),
        "helicopter": round(helicopter * scale),
    }
    equipment = []
    for offset, (kind, quantity) in enumerate(counts.items()):
        if quantity <= 0:
            continue
        choices = models.get(kind) or [(GENERIC[kind], None)]
        name, photo = choices[(group_index + offset) % len(choices)]
        item = {"kind": kind, "name": name, "quantity": quantity}
        if photo:
            item["photo"] = photo
        equipment.append(item)
    return equipment


def _tank_inventory(state: dict, country: str, staff: int) -> int:
    if country == "RU":
        return 2600
    total = 0
    for row in state["countries"][country].get("tanks") or []:
        if not isinstance(row, (list, tuple)) or len(row) < 2:
            continue
        try:
            total += max(0, int(str(row[1]).replace(",", "").strip()))
        except ValueError:
            continue
    return total or max(1, round(staff * 0.002))


def _limit_tanks(formations: list[dict], inventory: int) -> None:
    requests = [next((item["quantity"] for item in unit["composition"] if item["kind"] == "tank"), 0)
                for unit in formations]
    total = sum(requests)
    if total <= inventory or not total:
        return
    exact = [inventory * quantity / total for quantity in requests]
    allocated = [math.floor(value) for value in exact]
    remainder = inventory - sum(allocated)
    order = sorted(range(len(exact)), key=lambda index: (-(exact[index] - allocated[index]), index))
    for index in order[:remainder]:
        allocated[index] += 1
    for unit, quantity in zip(formations, allocated):
        for item in unit["composition"]:
            if item["kind"] == "tank":
                item["quantity"] = quantity
                break
        unit["composition"] = [item for item in unit["composition"] if item["quantity"] > 0]


def deploy(state, world, reuse=()):
    country = state["player"]
    country_state = state["countries"][country]
    staff = max(0, int(country_state.get("staff") or world.countries.get(country, {}).get("staff") or 0))
    forward_staff = min(staff, max(18000, round(staff * 0.30))) if staff else 12000
    sectors = _border_sectors(state, world)
    neighbor_zones = sectors.get(country, {})
    relations = {neighbor: _relation(state, country, neighbor) for neighbor in neighbor_zones}
    neighbors = sorted(neighbor_zones, key=lambda neighbor: (relations[neighbor], neighbor))
    minimum_groups = len(neighbors) + 2
    desired_groups = max(6, minimum_groups, math.ceil(forward_staff / 4500))
    if staff >= 100000:
        desired_groups = max(desired_groups, 3 * len(neighbors) + 2)
    group_count = min(60, desired_groups)
    border_allocation = _allocate_border_groups(group_count, neighbors, relations)
    if country == "RU":
        for neighbor in ("PL", "LT"):
            if neighbor in border_allocation:
                border_allocation[neighbor] = min(border_allocation[neighbor], 2)
    border_zone_ids = {index for zone_ids in neighbor_zones.values() for index in zone_ids}
    owners = _owner_by_zone(state, world)
    owned_zones = [index for index, owner in enumerate(owners) if owner == country]
    region_by_zone = {}
    for region_id, region in state.get("regions", {}).items():
        if isinstance(region, dict) and isinstance(region.get("zone"), int):
            region_by_zone[region["zone"]] = region_id

    specs = []
    for neighbor in neighbors:
        sites = _country_sites(neighbor_zones[neighbor], world)
        if country == "RU" and neighbor == "KP":
            sites = [(130.72, 42.45, world.zone_at(130.72, 42.45, "RU"))]
        if not sites:
            sites = _country_sites([index for index in owned_zones if index in border_zone_ids], world)
        count = border_allocation[neighbor]
        for ordinal in range(count):
            site = sites[ordinal % len(sites)] if sites else (*world.zones[owned_zones[0]]["centroid"], owned_zones[0])
            relation = relations[neighbor]
            if relation < 35:
                role = ("armored", "mechanized", "artillery", "mechanized", "recon")[ordinal % 5]
            elif relation < 60:
                role = ("mechanized", "infantry", "artillery", "recon")[ordinal % 4]
            else:
                role = ("infantry", "mechanized", "recon", "artillery")[ordinal % 4]
            specs.append((role, site, neighbor, relation, "border"))

    reserve_count = group_count - len(specs)
    reserve_zones = [index for index in owned_zones if index not in border_zone_ids]
    reserve_sites = _country_sites(reserve_zones, world)
    if not reserve_sites:
        reserve_sites = _country_sites(owned_zones, world)
    if not reserve_sites:
        reserve_sites = [(*capital_coords(world, country), None)]
    for ordinal in range(reserve_count):
        role = ("mechanized", "artillery", "recon")[ordinal % 3]
        specs.append((role, reserve_sites[ordinal % len(reserve_sites)], None, None, "reserve"))

    models = _models_for_country(country)
    formations = []
    base_personnel, remainder = divmod(forward_staff, len(specs))
    for index, (role, site, neighbor, relation, deployment) in enumerate(specs):
        lon, lat, zone_index = site
        personnel = base_personnel + int(index < remainder)
        equipment = _equipment_for_group(role, personnel, models, index)
        if not equipment:
            equipment = _equipment_for_group("mechanized", personnel, models, index)
        primary_kind = {
            "mechanized": "apc", "armored": "tank", "infantry": "apc",
            "artillery": "artillery", "recon": "aircraft", "reserve": "apc",
        }[role]
        primary = next((item for item in equipment if item["kind"] == primary_kind), equipment[0])
        neighbor_name = state["countries"].get(neighbor, {}).get("name", neighbor) if neighbor else ""
        if neighbor:
            suffix = f" · граница с {neighbor_name}"
        else:
            suffix = " · внутренний резерв"
        unit_name = f"{index + 1}-я {ROLE_LABELS[role].lower()}{suffix}"
        formations.append({
            "kind": "infantry",
            "name": unit_name,
            "photo": primary.get("photo"),
            "model": primary["name"],
            "formation_type": role,
            "deployment": deployment,
            "border_country": neighbor,
            "border_relation": round(relation, 1) if relation is not None else None,
            "front_priority": int(round(1 + (100 - relation) / 25)) if relation is not None else 0,
            "region": region_by_zone.get(zone_index) if zone_index is not None else None,
            "zone": zone_index,
            "personnel": personnel,
            "composition": equipment,
            "quantity": 1,
            "lon": round(lon, 4),
            "lat": round(lat, 4),
            "hp": 100,
            "status": "ready",
            "goal": None,
        })

    _limit_tanks(formations, _tank_inventory(state, country, staff))
    existing = list(reuse)
    for index, formation in enumerate(formations):
        if index < len(existing):
            unit = existing[index]
            unit.update(formation)
        else:
            unit = {
                "id": next_id(state, "u"),
                "country": country,
                **formation,
            }
            state["units"].append(unit)
    state["army_version"] = 3

def repair_start(st):
    if st.get('army_version') or st.get('day')!=0 or st.get('scenario') not in ('world2024','world2026','world2027'):
        return
    from .world import world
    from .units import haversine_km
    cc=st['player']
    us=st['units']
    if cc not in world.countries or not us or any(u.get('goal') or u.get('country')!=cc or u.get('quantity') for u in us):
        return
    old=[('u-1','infantry'),('u-2','tank'),('u-3','apc')]
    if [(u['id'],u['kind']) for u in us]==old and all(not u.get('model') for u in us):
        x,y=capital_coords(world,cc)
        if all(haversine_km(x,y,u['lon'],u['lat'])<120 for u in us):
            deploy(st,world,us)
    elif all(u.get('model')==u.get('name') and u['id']==f'u-{i+1}' for i,u in enumerate(us)):
        # Rebuild only pristine day-zero national deployments from the previous version.
        towns=world.places_by_cc.get(cc,[])
        if not towns: return
        rows=[
            (kind, fields["name"])
            for kind, variants in DATA.get(cc, {}).items()
            for fields in (row_fields(row) for row in variants)
            if not fields["ident"]
        ]
        if not rows: return
        for i,u in enumerate(us):
            if (u['kind'],u['name'])!=rows[i%len(rows)]: return
            if u['kind']!='ship' and tuple(towns[i%len(towns)][1:3])!=(u['lon'],u['lat']): return
        deploy(st,world,us)
