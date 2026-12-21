"""Construction system: catalog, estimates, orders, lifecycle effects."""
from __future__ import annotations

import json
import math
from typing import Any

from .config import SERVER_DATA_DIR
from .lifecycle import add_journal, add_news, date_at, next_id
from .world import _hash01

_CATALOG: dict | None = None
_REGION_EFFECT_KEYS = ("industry", "healthcare", "education", "infrastructure", "power",
                       "ecology", "mood", "stability", "life", "housing", "science", "trade")


def catalog() -> dict:
    global _CATALOG
    if _CATALOG is None:
        _CATALOG = json.loads((SERVER_DATA_DIR / "buildings.json").read_text("utf-8"))
    return _CATALOG


def _resource_base_output(resource: str) -> float:
    from .basins import LEGACY_MINERAL_BUILDINGS

    building_type = LEGACY_MINERAL_BUILDINGS.get(resource, "mine")
    return float(catalog()[building_type]["effects"]["resources"][resource])


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def _finite(value: Any, context: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{context}: ожидается число")
    try:
        x = float(value)
    except Exception as exc:
        raise ValueError(f"{context}: ожидается число") from exc
    if not math.isfinite(x):
        raise ValueError(f"{context}: ожидается конечное число")
    return x


def _clean_funding(value: Any) -> float:
    x = _finite(value, "funding")
    if x < 0.5 or x > 1.5:
        x = _clamp(x, 0.5, 1.5)
    return x


def _speed_divisor(funding: float) -> float:
    """Build speed divisor matching start_building's funding formula."""
    return funding if funding <= 1.0 else 1.0 + (funding - 1.0) * 0.8


def cost_multiplier(state: dict, cc: str) -> float:
    cs = state["countries"].get(cc)
    if not cs:
        return 1.0
    gdp_pc = float(cs.get("gdp_per_capita") or 0.0)
    base = _clamp((max(3000.0, gdp_pc) / 45000.0) ** 0.65, 0.18, 4.5)
    try:
        from . import technology
        b = technology.bonuses(state, cc)
        base *= 1.0 - min(0.45, float(b.get("construction", 0.0)) / 200.0)
    except Exception:
        pass
    return base


def estimate(state: dict, cc: str, btype: str, region_id: str | None = None) -> dict:
    cat = catalog()
    if btype not in cat:
        raise ValueError(f"Неизвестный тип объекта: {btype}")
    item = cat[btype]
    cs = state["countries"].get(cc)
    if not cs:
        raise ValueError("Неизвестная страна")
    mult = cost_multiplier(state, cc)
    cost = round(item["cost"] * mult, 3)
    steel_need = round(cost * (90.0 if item["category"] in ("Промышленность", "Транспорт") else 35.0), 1)
    days = int(item["days"])
    region = state["regions"].get(region_id) if region_id else None
    if region:
        infra = float(region.get("infrastructure", 50.0))
        days = int(days * _clamp(1.25 - infra / 250.0, 0.75, 1.3))
        if float(region.get("power", 60.0)) < item.get("power", 0) * 2:
            days = int(days * 1.15)
    # Domestic steel stock covers part (or all) of the need; the rest is bought
    # on the world market in local currency.
    steel_res = cs.get("resources", {}).get("steel")
    if isinstance(steel_res, dict):
        steel_stock = max(0.0, float(steel_res.get("stock", 0.0) or 0.0))
        steel_shortfall = max(0.0, steel_need - steel_stock)
    else:
        # Countries without a steel entry get steel as part of the base cost.
        steel_stock = steel_need
        steel_shortfall = 0.0
    steel_price = 0.65  # thousand local currency per thousand tonnes (scenario)
    steel_market = state.get("market", {}).get("steel", {})
    if steel_market:
        steel_price = float(steel_market.get("price", 650.0)) / 1000.0 * float(cs.get("fx", 1.0))
    materials_cost = round(steel_shortfall * steel_price, 3)
    total_cost = round(cost + materials_cost, 3)
    return {
        "type": btype,
        "name": item["name"],
        "category": item["category"],
        "cost": cost,
        "total_cost": total_cost,
        "currency_symbol": cs.get("symbol", "$"),
        "days": days,
        "steel_need": steel_need,
        "steel_stock": round(steel_stock, 4),
        "steel_shortfall": round(steel_shortfall, 4),
        "materials_cost": materials_cost,
        "power": item.get("power", 0),
        "maintenance": round(item.get("maintenance", 0.0) * mult, 3),
        "jobs": item.get("jobs", 0),
        "effects": item.get("effects", {}),
        "description": item.get("desc", ""),
        "legacy_kind": item.get("legacy", 0),
        "restrictions": [
            "Только территория вашей страны",
            "Нельзя размещать поверх другого объекта",
        ],
        "steel_price_per_t": round(steel_price, 3),
    }


def _get_country(state: dict, cc: str) -> dict:
    if cc not in state["countries"]:
        raise ValueError("Неизвестная страна")
    return state["countries"][cc]


SERVICE_KM = {"hospital":45, "school":15, "university":85, "chemical_plant":30}

def local_effects(kind, cc, lon, lat):
    from .world import world
    from .units import haversine_km
    effects = dict(catalog()[kind].get("effects", {}))
    radius = SERVICE_KM.get(kind)
    if not radius:
        return effects
    distance = min((haversine_km(lon, lat, c[1], c[2]) for c in world.places_by_cc.get(cc, [])
                    if abs(lat-c[2]) <= radius/110), default=radius)
    proximity = max(0, 1-distance/radius)
    if kind=="chemical_plant":
        effects.update(mood=-round(1+7*proximity,2), resources={"consumer":2})
    else:
        # Regional baseline for small settlements absent from the city dataset.
        for key in ("education","healthcare","life","mood"):
            if key in effects:
                effects[key] = round(effects[key]*(0.35+0.65*proximity),3)
    return effects


def preview(state: dict, cc: str, btype: str, lon: float, lat: float,
            region_id: str | None = None, resource: str | None = None) -> dict:
    from .world import world

    lon = _finite(lon, "lon")
    lat = _finite(lat, "lat")
    if resource is not None and (not isinstance(resource, str) or not resource):
        raise ValueError("resource: ожидается строковый идентификатор ископаемого")
    if not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
        raise ValueError("Координаты вне допустимого диапазона")
    if region_id is not None and not isinstance(region_id, str):
        raise ValueError("region: ожидается строка")
    if cc != state["player"] and not state.get("rules", {}).get("sandbox"):
        raise ValueError("Строительство доступно только в своей стране")
    zi = world.zone_at(lon, lat, cc)
    if state.get("owner_changes"):
        actual = world.zone_at(lon, lat)
        if str(actual) in state["owner_changes"]:
            if state["owner_changes"][str(actual)] != cc:
                raise ValueError("Регион принадлежит другой стране")
            zi = actual
    if zi is None:
        raise ValueError("Точка вне территории страны")
    rid = f"{cc}-{zi}"
    if str(zi) in state.get("owner_changes", {}):
        rid = next((i for i, r in state["regions"].items() if r["zone"] == zi and r["country"] == cc), rid)
    if rid not in state["regions"] or state["regions"][rid]["country"] != cc:
        raise ValueError("Регион не найден")
    if state["regions"][rid].get("uninhabitable_until"):
        raise ValueError("Регион временно непригоден для строительства")
    if region_id and region_id != rid:
        raise ValueError("Точка не входит в выбранный регион")
    est = estimate(state, cc, btype, rid)
    from .basins import MINERAL_BUILDING_TYPES, MINERAL_RESOURCES, SITES, yield_at
    if btype in SERVICE_KM:
        est.update(service_km=SERVICE_KM[btype], effects=local_effects(btype,cc,lon,lat))
        if "life" in est["effects"]:
            est["effects"]["life"] *= 0.25
    selected_resource = resource
    if btype == "mine" and selected_resource is None:
        selected_resource = "coal"
    if btype in MINERAL_BUILDING_TYPES and selected_resource is not None:
        if selected_resource not in MINERAL_RESOURCES:
            raise ValueError("Для шахты или карьера выберите ископаемое из списка")
        if selected_resource not in state["countries"][cc].get("resources", {}):
            raise ValueError("В стране нет учёта этого сырья")
        factor, district = yield_at(btype, lon, lat, selected_resource)
        base_output = _resource_base_output(selected_resource)
        est["effects"] = dict(est["effects"])
        est["effects"]["resources"] = {selected_resource: base_output}
        est.update(
            name=f"{'Шахта' if btype == 'mine' else 'Карьер'} · {MINERAL_RESOURCES[selected_resource]}",
            efficiency=factor,
            district=district,
            resource=selected_resource,
            output=round(base_output * factor, 8),
        )
    elif btype in SITES:
        site_resource = SITES[btype]
        factor, district = yield_at(btype, lon, lat, site_resource)
        est["effects"] = dict(est["effects"])
        est["effects"].pop("resources", None)
        est.update(efficiency=factor, district=district, resource=site_resource,
                   output=round(_resource_base_output(site_resource) * factor, 8))
    est.update({"region": rid, "region_name": state["regions"][rid]["name"], "lon": lon, "lat": lat})
    return est


def start_building(state: dict, cc: str, btype: str, lon: float, lat: float,
                   region_id: str | None = None, funding: float = 1.0,
                   resource: str | None = None) -> dict:
    if cc != state["player"] and not state.get("rules", {}).get("sandbox"):
        raise ValueError("Строительство доступно только в своей стране")
    p = preview(state, cc, btype, lon, lat, region_id, resource)
    if p.get("efficiency") == 0:
        raise ValueError("Нет подходящей сырьевой зоны. Проверьте карту ресурсов.")
    cs = _get_country(state, cc)
    funding = _clean_funding(funding)
    sandbox = bool(state.get("rules", {}).get("sandbox"))
    est = p
    cost = float(est["cost"])
    # Check duplicate placement (not needed for linear transport? still require spacing).
    for b in state["buildings"]:
        if b.get("status") in ("building", "active") and abs(float(b["lon"]) - lon) < 0.04 and abs(float(b["lat"]) - lat) < 0.04:
            raise ValueError("Рядом уже расположен объект. Выберите другое место")
    # Steel: use domestic stock first, buy shortfall on the world market.
    need = float(est["steel_need"])
    steel_res = cs.get("resources", {}).get("steel")
    if isinstance(steel_res, dict):
        available = max(0.0, float(steel_res.get("stock", 0.0) or 0.0))
        shortfall = max(0.0, need - available)
    else:
        available = need
        shortfall = 0.0
    materials_cost = round(shortfall * float(est["steel_price_per_t"]), 3)
    speed_surcharge = round(cost * (funding - 1.0) * 0.5, 3) if funding > 1.0 else 0.0
    total_cost = round(cost + materials_cost + speed_surcharge, 3)
    if not sandbox and cs["cash"] < total_cost:
        detail = f"строительство {cost:.2f}"
        if materials_cost > 0:
            detail += f" + материалы {materials_cost:.2f}"
        if speed_surcharge > 0:
            detail += f" + ускорение {speed_surcharge:.2f}"
        raise ValueError(
            f"Недостаточно средств: нужно {total_cost:.2f} {cs.get('symbol','')} ({detail}), "
            f"доступно {cs['cash']:.2f}"
        )
    if not sandbox:
        cs["cash"] -= total_cost
    if isinstance(steel_res, dict):
        steel_res["stock"] = round(max(0.0, available - need), 4)
    speed_divisor = _speed_divisor(funding)
    duration = max(7, int(round(float(est["days"]) / speed_divisor)))
    region = state["regions"][p["region"]]
    b = {
        "id": next_id(state, "b"),
        "type": btype,
        "name": est["name"],
        **({"resource": est["resource"]} if est.get("resource") else {}),
        "country": cc,
        "region": p["region"],
        "lon": lon,
        "lat": lat,
        "status": "building",
        "start_day": state["day"],
        "end_day": state["day"] + duration,
        "days_left": duration,
        "total_days": duration,
        "progress": 0.0,
        "level": 1,
        "funding": funding,
        "legacy_kind": est["legacy_kind"],
        "priority": region.get("priority", "balanced"),
        "cost": total_cost,
        "materials_cost": materials_cost,
        "speed_surcharge": speed_surcharge,
        "steel_shortfall": round(shortfall, 4),
        "maintenance": est["maintenance"],
        "power": est["power"],
        "jobs": est["jobs"],
        "existing": False,
        "applied": None,
        "effects_level": 0,
    }
    state["buildings"].append(b)
    add_journal(state, f"Начато строительство: {est['name']} · {region['name']} · {duration} дн.")
    return b


def retool(state: dict, b: dict, target: str) -> dict:
    types = catalog()
    if (b["status"] != "active" or b.get("upgrade") or target == b["type"]
            or any(types.get(t, {}).get("category") != "Промышленность" for t in (target, b["type"]))):
        raise ValueError("Выберите другое действующее промышленное предприятие")
    est = estimate(state, b["country"], target)
    cs = state["countries"][b["country"]]
    price = round(est["cost"] * .35 * b.get("level", 1), 3)
    if not state.get("rules", {}).get("sandbox"):
        if cs["cash"] < price:
            raise ValueError("Недостаточно средств для переоснащения")
        cs["cash"] -= price
    _revert_effects(state, b)
    duration = max(1, round(est["days"] * .25))
    b.update({key: est[key] for key in ("type", "name", "jobs", "power", "maintenance", "legacy_kind")})
    b.update(status="building", cost=price, days_left=duration, total_days=duration,
             start_day=state["day"], end_day=state["day"]+duration, progress=0, paused=False, funding=1)
    add_journal(state, f"Переоснащение: {b['name']} · {duration} дн.")
    return b


def _find(state: dict, bid: str) -> dict:
    for b in state["buildings"]:
        if b["id"] == bid:
            return b
    raise ValueError("Объект не найден")


def pause_building(state: dict, bid: str) -> dict:
    b = _find(state, bid)
    if b.get("status") != "building" or b.get("paused"):
        raise ValueError("Объект нельзя приостановить")
    b["paused"] = True
    add_journal(state, f"Строительство приостановлено: {b['name']}")
    return b


def resume_building(state: dict, bid: str) -> dict:
    b = _find(state, bid)
    if b.get("status") != "building" or not b.get("paused"):
        raise ValueError("Объект не приостановлен")
    b["paused"] = False
    b["end_day"] = state["day"] + int(b.get("days_left", 0))
    add_journal(state, f"Строительство возобновлено: {b['name']}")
    return b


def cancel_building(state: dict, bid: str) -> dict:
    b = _find(state, bid)
    if b.get("status") != "building":
        raise ValueError("Объект уже нельзя отменить")
    cs = state["countries"][b["country"]]
    sandbox = bool(state.get("rules", {}).get("sandbox"))
    spent_ratio = 1.0 - (int(b.get("days_left", 0)) / max(1, int(b.get("total_days", 1))))
    refund = round(float(b.get("cost", 0.0)) * 0.4 * max(0.0, 1.0 - spent_ratio * 0.7), 3)
    if not sandbox:
        contributions = b.get("contributions")
        if contributions:
            ratio = refund / max(b["cost"], 1e-9)
            for cc, amount in contributions.items():
                state["countries"][cc]["cash"] += amount * ratio
            refund = contributions.get(b["country"], 0) * ratio
        else:
            cs["cash"] += refund
    b["status"] = "cancelled"
    b["cancelled_day"] = state["day"]
    add_journal(state, f"Строительство отменено: {b['name']} · возврат {refund:.2f} {cs.get('symbol','')}")
    return b


def set_funding(state: dict, bid: str, funding: float) -> dict:
    b = _find(state, bid)
    if b.get("status") != "building":
        raise ValueError("Объект уже завершён")
    old = float(b.get("funding", 1.0))
    funding = _clean_funding(funding)
    if abs(funding - old) < 0.01:
        return b
    if old <= 0:
        old = 1.0
    cs = state["countries"].get(b.get("country"))
    sandbox = bool(state.get("rules", {}).get("sandbox"))
    total_cost = float(b.get("cost", 0.0) or 0.0)
    materials_cost = float(b.get("materials_cost", 0.0) or 0.0)
    old_surcharge = float(b.get("speed_surcharge", 0.0) or 0.0)
    base_cost = max(0.0, total_cost - materials_cost - old_surcharge)
    new_surcharge = round(base_cost * (funding - 1.0) * 0.5, 3) if funding > 1.0 else 0.0
    surcharge_delta = round(new_surcharge - old_surcharge, 3)
    if cs is not None and not sandbox and abs(surcharge_delta) >= 0.0005:
        if surcharge_delta > 0 and float(cs.get("cash", 0.0)) < surcharge_delta:
            raise ValueError(
                f"Недостаточно средств для изменения финансирования: нужно {surcharge_delta:.2f} "
                f"{cs.get('symbol', '')}, доступно {float(cs.get('cash', 0.0)):.2f}"
            )
    # Recalculate remaining duration proportionally to funding change, keeping
    # elapsed days so progress stays within 0..1 and days_left <= total_days.
    total = max(1, int(b.get("total_days", 1)))
    days_left = max(1, int(b.get("days_left", 1)))
    elapsed = max(0, total - days_left)
    remaining = max(1, int(round(days_left * _speed_divisor(old) / _speed_divisor(funding))))
    if cs is not None and not sandbox and abs(surcharge_delta) >= 0.0005:
        cs["cash"] = float(cs.get("cash", 0.0)) - surcharge_delta
    if abs(surcharge_delta) >= 0.0005:
        b["speed_surcharge"] = new_surcharge
        b["cost"] = round(base_cost + materials_cost + new_surcharge, 3)
    b["total_days"] = elapsed + remaining
    b["days_left"] = remaining
    b["progress"] = round(_clamp(elapsed / b["total_days"], 0.0, 1.0), 4)
    b["funding"] = funding
    b["end_day"] = state["day"] + remaining
    add_journal(state, f"Финансирование объекта изменено: {b['name']} · {funding:.2f}×")
    return b


def set_priority(state: dict, bid: str, priority: str) -> dict:
    if priority not in ("low", "balanced", "high"):
        raise ValueError("Недопустимый приоритет")
    b = _find(state, bid)
    old = b.get("priority", "balanced")
    b["priority"] = priority
    if old != priority:
        add_journal(state, f"Приоритет объекта изменён: {b['name']} · {priority}")
    return b


def upgrade_building(state: dict, bid: str) -> dict:
    b = _find(state, bid)
    if b.get("status") != "active":
        raise ValueError("Модернизировать можно только готовый объект")
    if b.get("upgrade"):
        raise ValueError("Модернизация этого объекта уже идёт")
    cs = state["countries"][b["country"]]
    sandbox = bool(state.get("rules", {}).get("sandbox"))
    base = catalog().get(b["type"], {})
    mult = cost_multiplier(state, b["country"])
    cost = round(base.get("cost", 1.0) * mult * 0.7 * (b.get("level", 1) + 1), 3)
    if cs["cash"] < cost and not sandbox:
        raise ValueError(f"Недостаточно средств на модернизацию: нужно {cost:.2f}")
    if not sandbox:
        cs["cash"] -= cost
    days = int(base.get("days", 300) * 0.5)
    b["upgrade"] = {"days_left": days, "end_day": state["day"] + days, "cost": cost}
    add_journal(state, f"Начата модернизация: {b['name']} · до уровня {b.get('level',1)+1}")
    return b


def close_building(state: dict, bid: str) -> dict:
    b = _find(state, bid)
    if b.get("status") != "active":
        raise ValueError("Закрыть можно только действующий объект")
    b["status"] = "closed"
    b["closed_day"] = state["day"]
    b.pop("upgrade", None)
    _revert_effects(state, b)
    add_journal(state, f"Объект закрыт: {b['name']}")
    return b


def _apply_effects(state: dict, b: dict, target_level: int | None = None) -> None:
    """Apply building effects for levels not yet accounted in ``b['applied']``.

    Effects are accumulated in ``b['applied']`` so closing the building removes
    exactly what was added (including after several upgrades).  Saves created
    before ``effects_level`` existed are assumed to have effects applied for
    their current level.
    """
    cat = catalog()
    item = cat.get(b["type"], {})
    effects = dict(item.get("effects", {}))
    from .basins import MINERAL_BUILDING_TYPES, MINERAL_RESOURCES
    resource = b.get("resource")
    if b["type"] in MINERAL_BUILDING_TYPES and resource in MINERAL_RESOURCES:
        effects["resources"] = {resource: _resource_base_output(resource)}
    level = max(1, int(b.get("level", 1) or 1))
    if target_level is None:
        target_level = level
    prev_level = b.get("effects_level")
    if prev_level is None:
        prev_level = level if b.get("applied") else 0
    steps = max(0, int(target_level) - int(prev_level))
    applied = b.get("applied")
    if not isinstance(applied, dict):
        applied = {}
    if steps <= 0:
        b["applied"] = applied
        b["effects_level"] = int(target_level)
        return
    cs = state["countries"][b["country"]]
    region = state["regions"].get(b.get("region"))
    if region is not None:
        if b["type"] in SERVICE_KM:
            effects = local_effects(b["type"], b["country"], b["lon"], b["lat"])
        for key in _REGION_EFFECT_KEYS:
            if key not in effects:
                continue
            delta = float(effects[key]) * steps
            if key == "life":
                delta *= 0.25
            if key in ("mood", "stability", "ecology"):
                before = float(region.get(key, 50.0))
                after = _clamp(before + delta, 0.0, 100.0)
            else:
                before = float(region.get(key, 0.0))
                after = _clamp(before + delta, 0.0, 200.0)
            region[key] = after
            actual = after - before
            if abs(actual) > 1e-12:
                applied[key] = round(float(applied.get(key, 0.0)) + actual, 6)
        region.setdefault("history", []).insert(0, {"day": state["day"], "text": f"Завершено строительство: {item.get('name', b['type'])}"})
        region["history"] = region["history"][:30]
    if "gdp_bonus" in effects:
        delta = float(effects["gdp_bonus"]) * steps
        cs["building_growth"] = float(cs.get("building_growth", 0.0)) + delta * 0.12
        applied["gdp_bonus"] = round(float(applied.get("gdp_bonus", 0.0)) + delta, 6)
    if "tech_bonus" in effects:
        delta = float(effects["tech_bonus"]) * steps
        cs["building_tech_bonus"] = float(cs.get("building_tech_bonus", 0.0)) + delta
        applied["tech_bonus"] = round(float(applied.get("tech_bonus", 0.0)) + delta, 6)
    if "military_lines" in effects:
        bonus = int(effects["military_lines"]) * steps
        state["production"]["capacity_base"] = int(state["production"].get("capacity_base", 12)) + bonus
        applied["military_lines"] = int(applied.get("military_lines", 0)) + bonus
    for key, val in (effects.get("resources") or {}).items():
        r = cs.setdefault("resources", {}).get(key)
        if r is None:
            continue
        delta = float(val) * steps
        from .basins import SITES, yield_at
        if b["type"] in MINERAL_BUILDING_TYPES and resource in MINERAL_RESOURCES:
            factor = yield_at(b["type"], b["lon"], b["lat"], resource)[0]
        else:
            factor = yield_at(b["type"], b["lon"], b["lat"])[0] if b["type"] in SITES else 0.35
        actual = round(delta * factor, 8)
        r["production"] = round(float(r.get("production", 0.0)) + actual, 8)
        res_applied = applied.setdefault("resources", {})
        res_applied[key] = round(float(res_applied.get(key, 0.0)) + delta, 6)
        # Remember the exact production delta in case FX changes before closure.
        actual_map = applied.setdefault("resources_actual", {})
        actual_map[key] = round(float(actual_map.get(key, 0.0)) + actual, 8)
    b["applied"] = applied
    b["effects_level"] = int(target_level)


def _revert_effects(state: dict, b: dict) -> None:
    applied = b.get("applied") or {}
    if not isinstance(applied, dict):
        applied = {}
    region = state["regions"].get(b["region"])
    if region is not None:
        for key in _REGION_EFFECT_KEYS:
            if key in applied:
                lo, hi = (0.0, 100.0) if key in ("mood", "stability", "ecology") else (0.0, 200.0)
                region[key] = _clamp(float(region.get(key, 0.0)) - float(applied[key]), lo, hi)
    if "military_lines" in applied:
        state["production"]["capacity_base"] = max(0, int(state["production"].get("capacity_base", 12)) - int(applied["military_lines"]))
    cs = state["countries"].get(b.get("country"))
    if cs:
        actual_res = applied.get("resources_actual")
        for key, val in (applied.get("resources") or {}).items():
            r = cs.get("resources", {}).get(key)
            if r is not None:
                if isinstance(actual_res, dict) and key in actual_res:
                    delta = float(actual_res[key])
                else:
                    # Legacy saves stored effect units only; fall back to current FX.
                    delta = float(val) * float(cs.get("fx", 1.0)) * 0.35
                r["production"] = max(0.0, round(float(r.get("production", 0.0)) - delta, 8))
        if "gdp_bonus" in applied:
            cs["building_growth"] = max(0.0, float(cs.get("building_growth", 0.0)) - float(applied["gdp_bonus"]) * 0.12)
        if "tech_bonus" in applied:
            cs["building_tech_bonus"] = max(0.0, float(cs.get("building_tech_bonus", 0.0)) - float(applied["tech_bonus"]))
    b["applied"] = None
    b["effects_level"] = 0


def construction_step(state: dict) -> list[dict]:
    """Advance all construction and upgrades by one day. Returns completed building view list."""
    completed = []
    for b in state["buildings"]:
        if b.get("status") == "building":
            if b.get("paused"):
                continue
            left = int(b.get("days_left", 0)) - 1
            b["days_left"] = max(0, left)
            total = max(1, int(b.get("total_days", 1)))
            b["progress"] = round(_clamp(1.0 - b["days_left"] / total, 0.0, 1.0), 4)
            if b["days_left"] <= 0:
                b["status"] = "active"
                b["progress"] = 1.0
                b["completed_day"] = state["day"]
                b["end_day"] = state["day"]
                _apply_effects(state, b, int(b.get("level", 1)))
                region = state["regions"].get(b.get("region")) or {}
                rname = region.get("name") or ""
                cs = state["countries"][b["country"]]
                add_journal(state, f"Объект введён в эксплуатацию: {b['name']} · {rname}")
                if b["country"] == state["player"]:
                    add_news(state, f"В регионе {rname} завершено строительство: {b['name']}",
                             f"Новый объект повысит качество инфраструктуры и экономический потенциал региона.",
                             "Моя страна", 2, b["country"], b.get("lon"), b.get("lat"))
                else:
                    add_news(state, f"{cs['name']}: завершено строительство объекта «{b['name']}»",
                             "Реализация проекта должна укрепить региональную экономику.",
                             "Экономика", 2, b["country"], b.get("lon"), b.get("lat"))
                completed.append(building_view(state, b))
        elif b.get("upgrade") and b.get("status") == "active":
            up = b.get("upgrade")
            if not isinstance(up, dict):
                # Malformed legacy upgrade marker: drop it instead of crashing the tick.
                b.pop("upgrade", None)
                continue
            up["days_left"] = int(up.get("days_left", 0) or 0) - 1
            if up["days_left"] <= 0:
                old_level = int(b.get("level", 1))
                if b.get("effects_level") is None:
                    b["effects_level"] = old_level if b.get("applied") else 0
                b["level"] = old_level + 1
                _apply_effects(state, b, old_level + 1)
                add_journal(state, f"Модернизация завершена: {b['name']} · уровень {b['level']}")
                b.pop("upgrade", None)
    return completed


def building_view(state: dict, b: dict) -> dict:
    cat = catalog().get(b["type"], {})
    region = state["regions"].get(b.get("region", ""), {})
    out = dict(b)
    out["type_name"] = b.get("name") or cat.get("name", b["type"])
    out["region_name"] = region.get("name", "")
    out["category"] = cat.get("category", "")
    out["desc"] = cat.get("desc", "")
    out["status_label"] = {
        "building": "Строится", "active": "Действует", "closed": "Закрыт", "cancelled": "Отменён",
    }.get(b.get("status", ""), b.get("status", ""))
    if b.get("paused"):
        out["status_label"] = "Приостановлен"
    if b.get("upgrade"):
        out["status_label"] = "Модернизируется"
    return out


def list_buildings(state: dict, cc: str | None = None, region_id: str | None = None) -> list[dict]:
    cc = cc or state["player"]
    out = []
    for b in state["buildings"]:
        if b.get("country") != cc:
            continue
        if region_id and b.get("region") != region_id:
            continue
        if b.get("status") in ("cancelled",):
            continue
        out.append(building_view(state, b))
    order = {"building": 0, "active": 1, "closed": 2}
    out.sort(key=lambda b: (order.get(b.get("status"), 3), b.get("end_day", 0)))
    return out
