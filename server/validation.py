"""Integrity validation for game state, saves, snapshots and imports.

The engine is authoritative: every state that enters the game from storage, a
snapshot or an external JSON file must pass these structural checks before it
is used.  ``repair=True`` fills missing optional containers with safe defaults
(for backward compatibility), while core fields are always checked strictly.
"""
from __future__ import annotations

import copy
import math
from datetime import date
from typing import Any

MAX_DAY = 1_000_000

_DEFAULT_LISTS = ("buildings", "units", "chats", "news", "journal", "agreements", "events",
                  "modifiers", "selected", "action_drafts")
_DEFAULT_DICTS = ("rules", "settings", "production", "stats", "market", "ai_memory")
_DEFAULT_PRODUCTION = {"lines": [], "stock": {}, "capacity_base": 12, "orders": []}
_DEFAULT_STATS = {"history": []}

_COUNTRY_NUMERIC = ("population", "gdp", "gdp_usd", "cash", "debt", "stability", "life",
                    "tax", "gov_support", "unemployment", "inflation", "fx",
                    "resource_trade_daily", "resource_trade_total")
_BUILDING_STATUSES = {"building", "active", "closed", "cancelled"}
_BUILDING_NUMERIC = ("lon", "lat", "start_day", "end_day", "days_left", "total_days", "progress",
                     "level", "funding", "power", "jobs", "cost", "maintenance", "completed_day",
                     "cancelled_day", "closed_day", "materials_cost", "speed_surcharge",
                     "steel_shortfall", "total_cost")
_RESOURCE_NUMERIC = ("production", "consumption", "stock", "price", "import", "export", "trade_value")
_ACTION_KINDS = {"build", "budget", "produce", "diplomacy", "cancel_build", "none"}
_ACTION_PRIORITIES = {"low", "normal", "high"}
_ACTION_FIELDS = {
    "build": {"building_type", "region", "count"},
    "budget": {"field", "value", "mode"},
    "produce": {"recipe", "model", "quantity"},
    "diplomacy": {"country", "message"},
    "cancel_build": {"building_id", "query"},
    "none": {"reason"},
}
_BUDGET_ACTION_FIELDS = {"tax", "social", "health", "edu", "def", "infra", "science"}
_MAX_DRAFTS = 40
# Applied event modifier effects (events.effects) and scenario event deltas (scripted_events.effects).
SCRIPTED_EVENT_EFFECTS = {
    "stability": (-50.0, 50.0), "gov_support": (-50.0, 50.0), "gdp": (-30.0, 30.0),
    "cash": (-1000.0, 1000.0), "inflation": (-20.0, 50.0), "life": (-10.0, 10.0),
}
# The events log stores both modifier-based effects and applied scenario effects.
EVENTS_EFFECT_BOUNDS = {
    "growth": (-2.0, 2.0), "inflation": (-20.0, 50.0), "stability": (-50.0, 50.0),
    "life": (-10.0, 10.0), "support": (-5.0, 5.0), "unemployment": (-5.0, 5.0),
    "relation_all": (-3.0, 3.0), "gov_support": (-50.0, 50.0), "gdp": (-30.0, 30.0),
    "cash": (-1000.0, 1000.0),
}


def _finite_number(value: Any) -> bool:
    return (not isinstance(value, bool) and isinstance(value, (int, float))
            and math.isfinite(float(value)))


def validate_state(raw: Any, *, repair: bool = True, context: str = "сохранение") -> dict:
    """Return a validated deep copy of a game state or raise ``ValueError``.

    Core invariants checked: object shape, countries/player, regions, day/date,
    scenario and finite numeric fields of every country.  Optional containers
    are either checked or filled with defaults when ``repair`` is enabled.
    """
    if not isinstance(raw, dict):
        raise ValueError(f"Некорректное состояние ({context}): ожидается JSON-объект")
    st = copy.deepcopy(raw)
    errors: list[str] = []

    countries = st.get("countries")
    if not isinstance(countries, dict) or not countries:
        errors.append("отсутствует непустой словарь стран countries")
    player = st.get("player")
    if not isinstance(player, str) or not player.strip():
        errors.append("не указана страна игрока player")
    elif isinstance(countries, dict) and player not in countries:
        errors.append(f"страна игрока «{player}» отсутствует в countries")

    if not isinstance(st.get("regions"), dict):
        errors.append("отсутствует словарь регионов regions")

    day = st.get("day")
    if isinstance(day, bool) or not isinstance(day, int) or day < 0 or day > MAX_DAY:
        errors.append(f"day должен быть целым числом от 0 до {MAX_DAY}")

    raw_date = st.get("date")
    try:
        if not isinstance(raw_date, str):
            raise ValueError
        date.fromisoformat(raw_date[:10])
    except Exception:
        errors.append("date должен быть датой в формате ГГГГ-ММ-ДД")

    scenario = st.get("scenario")
    if not isinstance(scenario, str) or not scenario.strip():
        if repair:
            st["scenario"] = "world2026"
        else:
            errors.append("scenario должен быть непустой строкой")

    for key in _DEFAULT_DICTS:
        value = st.get(key)
        if not isinstance(value, dict):
            if not repair:
                errors.append(f"{key} должен быть объектом")
            elif key == "production":
                st[key] = copy.deepcopy(_DEFAULT_PRODUCTION)
            elif key == "stats":
                st[key] = copy.deepcopy(_DEFAULT_STATS)
            else:
                st[key] = {}
    for key in _DEFAULT_LISTS:
        value = st.get(key)
        if not isinstance(value, list):
            if not repair:
                errors.append(f"{key} должен быть списком")
            else:
                st[key] = []

    if isinstance(st.get("production"), dict):
        prod = st["production"]
        for key, default in _DEFAULT_PRODUCTION.items():
            if not isinstance(prod.get(key), type(default)):
                if repair:
                    prod[key] = copy.deepcopy(default)
                else:
                    errors.append(f"production.{key}: неверный тип")
        if isinstance(prod.get("stock"), dict):
            for sk, sv in prod["stock"].items():
                if not _finite_number(sv):
                    errors.append(f"production.stock.{sk}: должно быть конечным числом")
        if isinstance(prod.get("orders"), list):
            seen_oids: set[str] = set()
            for i, order in enumerate(prod["orders"]):
                if not isinstance(order, dict):
                    errors.append(f"production.orders[{i}]: ожидается объект")
                    continue
                oid = order.get("id")
                if not isinstance(oid, str) or not oid.strip():
                    errors.append(f"production.orders[{i}].id: отсутствует идентификатор")
                elif oid in seen_oids:
                    errors.append(f"production.orders[{i}].id: дублирующийся идентификатор «{oid}»")
                else:
                    seen_oids.add(oid)
                ocountry = order.get("country")
                if not isinstance(ocountry, str) or not ocountry.strip():
                    errors.append(f"production.orders[{i}].country: отсутствует страна")
                elif isinstance(countries, dict) and ocountry not in countries:
                    errors.append(f"production.orders[{i}].country: страна «{ocountry}» отсутствует")
                orecipe = order.get("recipe")
                if not isinstance(orecipe, str) or not orecipe.strip():
                    errors.append(f"production.orders[{i}].recipe: отсутствует рецепт")
                ostatus = order.get("status")
                if ostatus is not None and not isinstance(ostatus, str):
                    errors.append(f"production.orders[{i}].status: ожидается строка")
                for field in ("days_left", "total_days", "cost", "quantity", "units_total",
                              "manpower", "steel", "steel_shortfall", "import_cost", "base_cost"):
                    if field in order and not _finite_number(order[field]):
                        errors.append(f"production.orders[{i}].{field}: должно быть конечным числом")
                if "quantity" in order and _finite_number(order["quantity"]):
                    qnum = float(order["quantity"])
                    if qnum != int(qnum) or not (1 <= int(qnum) <= 50):
                        errors.append(f"production.orders[{i}].quantity: целое число от 1 до 50")
                spawned_units = order.get("spawned_units")
                if spawned_units is not None and (
                    not isinstance(spawned_units, list)
                    or any(not isinstance(x, str) or not x.strip() for x in spawned_units)
                ):
                    errors.append(f"production.orders[{i}].spawned_units: ожидается список идентификаторов")
    if isinstance(st.get("market"), dict):
        for mk, mv in st["market"].items():
            if not isinstance(mv, dict):
                errors.append(f"market.{mk}: ожидается объект")
                continue
            for field in ("price", "base_price", "change_30d", "supply", "demand", "supply_demand"):
                if field in mv and mv[field] is not None and not _finite_number(mv[field]):
                    errors.append(f"market.{mk}.{field}: должно быть конечным числом")
            hist = mv.get("history")
            if hist is not None:
                if not isinstance(hist, list):
                    errors.append(f"market.{mk}.history: ожидается список")
                elif any(not _finite_number(x) for x in hist):
                    errors.append(f"market.{mk}.history: значения должны быть конечными числами")
    if isinstance(st.get("stats"), dict) and not isinstance(st["stats"].get("history"), list):
        if repair:
            st["stats"]["history"] = []
        else:
            errors.append("stats.history должен быть списком")

    if isinstance(countries, dict):
        for cc, cs in countries.items():
            if not isinstance(cs, dict):
                errors.append(f"countries.{cc}: ожидается объект")
                continue
            if not isinstance(cs.get("name"), str) or not cs.get("name").strip():
                errors.append(f"countries.{cc}.name: отсутствует название")
            for field in _COUNTRY_NUMERIC:
                if field in cs and not _finite_number(cs[field]):
                    errors.append(f"countries.{cc}.{field}: должно быть конечным числом")
            if isinstance(cs.get("spending"), dict):
                for sk, sv in cs["spending"].items():
                    if not _finite_number(sv):
                        errors.append(f"countries.{cc}.spending.{sk}: должно быть числом")
            if isinstance(cs.get("parties"), list):
                for i, party in enumerate(cs["parties"]):
                    if not isinstance(party, dict) or not isinstance(party.get("name"), str):
                        errors.append(f"countries.{cc}.parties[{i}]: некорректная запись")
            resources = cs.get("resources")
            if resources is not None:
                if not isinstance(resources, dict):
                    errors.append(f"countries.{cc}.resources: ожидается объект")
                else:
                    for rkey, rval in resources.items():
                        if not isinstance(rval, dict):
                            errors.append(f"countries.{cc}.resources.{rkey}: ожидается объект")
                            continue
                        order = rval.get("order", {})
                        if (not isinstance(order,dict) or order.get("mode","auto") not in ("auto","import","export","stop")
                                or not _finite_number(order.get("amount",0)) or not 0 <= order.get("amount",0) <= 1e6):
                            errors.append(f"countries.{cc}.resources.{rkey}: некорректный торговый приказ")
                        for field in _RESOURCE_NUMERIC:
                            if field in rval and not _finite_number(rval[field]):
                                errors.append(f"countries.{cc}.resources.{rkey}.{field}: должно быть конечным числом")

    regions = st.get("regions")
    if isinstance(regions, dict):
        for rid, region in regions.items():
            if not isinstance(region, dict):
                errors.append(f"regions.{rid}: ожидается объект")
                continue
            if not isinstance(region.get("name"), str) or not region.get("name").strip():
                errors.append(f"regions.{rid}.name: отсутствует название региона")
            for field in ("population", "area_km2", "gdp"):
                if field in region and not _finite_number(region[field]):
                    errors.append(f"regions.{rid}.{field}: должно быть конечным числом")

    if isinstance(st.get("buildings"), list):
        seen_bids: set[str] = set()
        for i, item in enumerate(st["buildings"]):
            if not isinstance(item, dict):
                errors.append(f"buildings[{i}]: ожидается объект")
                continue
            bid = item.get("id")
            if not isinstance(bid, str) or not bid.strip():
                errors.append(f"buildings[{i}].id: отсутствует идентификатор")
            elif bid in seen_bids:
                errors.append(f"buildings[{i}].id: дублирующийся идентификатор «{bid}»")
            else:
                seen_bids.add(bid)
            btype = item.get("type")
            if not isinstance(btype, str) or not btype.strip():
                errors.append(f"buildings[{i}].type: отсутствует тип объекта")
            country = item.get("country")
            if not isinstance(country, str) or not country.strip():
                errors.append(f"buildings[{i}].country: отсутствует страна")
            elif isinstance(countries, dict) and country not in countries:
                errors.append(f"buildings[{i}].country: страна «{country}» отсутствует")
            region_id = item.get("region")
            if not isinstance(region_id, str) or not region_id.strip():
                errors.append(f"buildings[{i}].region: отсутствует регион")
            elif isinstance(regions, dict) and region_id not in regions:
                errors.append(f"buildings[{i}].region: регион «{region_id}» отсутствует")
            status = item.get("status")
            if status is None:
                if repair:
                    item["status"] = "active"
                else:
                    errors.append(f"buildings[{i}].status: отсутствует статус")
            elif not isinstance(status, str) or status not in _BUILDING_STATUSES:
                errors.append(f"buildings[{i}].status: недопустимый статус")
            for field in ("lon", "lat"):
                if field not in item:
                    errors.append(f"buildings[{i}].{field}: отсутствует координата")
            for field in _BUILDING_NUMERIC:
                if field not in item:
                    continue
                val = item[field]
                if not _finite_number(val):
                    errors.append(f"buildings[{i}].{field}: должно быть конечным числом")
                    continue
                num = float(val)
                if field == "lon" and not -180.0 <= num <= 180.0:
                    errors.append(f"buildings[{i}].lon: вне диапазона -180..180")
                if field == "lat" and not -90.0 <= num <= 90.0:
                    errors.append(f"buildings[{i}].lat: вне диапазона -90..90")
                if field == "progress" and not 0.0 <= num <= 1.0:
                    errors.append(f"buildings[{i}].progress: вне диапазона 0..1")
                if field == "level" and (num < 1 or num != int(num)):
                    errors.append(f"buildings[{i}].level: целое число от 1")
            if "applied" in item and item["applied"] is not None and not isinstance(item["applied"], dict):
                errors.append(f"buildings[{i}].applied: ожидается объект или null")
            upgrade = item.get("upgrade")
            if upgrade is not None:
                if not isinstance(upgrade, dict):
                    errors.append(f"buildings[{i}].upgrade: ожидается объект или null")
                else:
                    for uf in ("days_left", "end_day", "cost"):
                        if uf in upgrade and not _finite_number(upgrade[uf]):
                            errors.append(f"buildings[{i}].upgrade.{uf}: должно быть конечным числом")

    if isinstance(st.get("units"), list):
        seen_uids: set[str] = set()
        for i, item in enumerate(st["units"]):
            if not isinstance(item, dict):
                errors.append(f"units[{i}]: ожидается объект")
                continue
            uid = item.get("id")
            if uid is not None:
                if not isinstance(uid, str) or not uid.strip():
                    errors.append(f"units[{i}].id: некорректный идентификатор")
                elif uid in seen_uids:
                    errors.append(f"units[{i}].id: дублирующийся идентификатор «{uid}»")
                else:
                    seen_uids.add(uid)
            for field in ("lon", "lat", "hp"):
                if field in item and not _finite_number(item[field]):
                    errors.append(f"units[{i}].{field}: должно быть конечным числом")

    def _valid_day(value: Any) -> bool:
        return _finite_number(value) and float(value).is_integer() and 0.0 <= float(value) <= MAX_DAY

    def _valid_importance(value: Any) -> bool:
        return _finite_number(value) and float(value).is_integer() and 1.0 <= float(value) <= 5.0

    def _valid_date_string(value: Any) -> bool:
        if not isinstance(value, str) or len(value.strip()) < 10:
            return False
        try:
            date.fromisoformat(value.strip()[:10])
        except Exception:
            return False
        return True

    def _check_records(key: str, text_field: str, *, numeric: tuple[str, ...] = (),
                       require_category: bool = False, require_importance: bool = False,
                       require_day: bool = False, require_date: bool = False) -> None:
        records = st.get(key)
        if not isinstance(records, list):
            return
        seen: set[str] = set()
        for i, rec in enumerate(records):
            label = f"{key}[{i}]"
            if not isinstance(rec, dict):
                errors.append(f"{label}: ожидается объект")
                continue
            rid = rec.get("id")
            if rid is not None:
                if not isinstance(rid, str) or not rid.strip():
                    errors.append(f"{label}.id: некорректный идентификатор")
                elif rid in seen:
                    errors.append(f"{label}.id: дублирующийся идентификатор «{rid}»")
                else:
                    seen.add(rid)
            text_val = rec.get(text_field)
            if not isinstance(text_val, str) or not text_val.strip():
                errors.append(f"{label}.{text_field}: отсутствует текст")
            if require_category:
                cat = rec.get("category")
                if not isinstance(cat, str) or not cat.strip():
                    errors.append(f"{label}.category: отсутствует категория")
            elif rec.get("category") is not None and (
                not isinstance(rec.get("category"), str) or not rec["category"].strip()
            ):
                errors.append(f"{label}.category: ожидается непустая строка")
            if require_importance:
                if not _valid_importance(rec.get("importance")):
                    errors.append(f"{label}.importance: целое число от 1 до 5")
            elif rec.get("importance") is not None and not _valid_importance(rec.get("importance")):
                errors.append(f"{label}.importance: целое число от 1 до 5")
            if require_day:
                if not _valid_day(rec.get("day")):
                    errors.append(f"{label}.day: целое число дней от 0 до {MAX_DAY}")
            elif rec.get("day") is not None and not _valid_day(rec.get("day")):
                errors.append(f"{label}.day: целое число дней от 0 до {MAX_DAY}")
            if require_date:
                if not _valid_date_string(rec.get("date")):
                    errors.append(f"{label}.date: ожидается дата ГГГГ-ММ-ДД")
            elif rec.get("date") is not None and not _valid_date_string(rec.get("date")):
                errors.append(f"{label}.date: ожидается дата ГГГГ-ММ-ДД")
            for field in numeric:
                if field in ("day", "importance"):
                    continue
                if field in rec and rec[field] is not None and not _finite_number(rec[field]):
                    errors.append(f"{label}.{field}: должно быть конечным числом")
            for field in ("lon", "lat"):
                val = rec.get(field)
                if val is None:
                    continue
                if not _finite_number(val):
                    continue
                lo, hi = (-180.0, 180.0) if field == "lon" else (-90.0, 90.0)
                if not lo <= float(val) <= hi:
                    errors.append(f"{label}.{field}: вне диапазона {lo:.0f}..{hi:.0f}")
            for sf in ("text", "description", "date_label", "kind", "source"):
                if sf in rec and rec[sf] is not None and not isinstance(rec[sf], str):
                    errors.append(f"{label}.{sf}: ожидается строка")

    _check_records("news", "title", numeric=("day", "importance", "lon", "lat"),
                   require_category=True, require_importance=True, require_day=True, require_date=True)
    _check_records("journal", "text", numeric=("day",),
                   require_day=True, require_date=True)
    _check_records("events", "title",
                   numeric=("day", "importance", "growth", "inflation", "stability",
                            "life", "support", "unemployment", "duration",
                            "relation_all", "lon", "lat"),
                   require_category=True, require_importance=True, require_day=True, require_date=True)
    if isinstance(st.get("events"), list):
        for i, ev in enumerate(st["events"]):
            if not isinstance(ev, dict):
                continue
            if ev.get("country") is not None and not isinstance(ev.get("country"), str):
                errors.append(f"events[{i}].country: ожидается строка")
            eff = ev.get("effects")
            if eff is not None:
                if not isinstance(eff, dict):
                    errors.append(f"events[{i}].effects: ожидается объект")
                else:
                    for ek, evv in eff.items():
                        if ek not in EVENTS_EFFECT_BOUNDS:
                            errors.append(f"events[{i}].effects.{ek}: недопустимый эффект")
                        elif not _finite_number(evv):
                            errors.append(f"events[{i}].effects.{ek}: должно быть конечным числом")
                        else:
                            lo, hi = EVENTS_EFFECT_BOUNDS[ek]
                            if not lo <= float(evv) <= hi:
                                errors.append(f"events[{i}].effects.{ek}: вне диапазона {lo:g}..{hi:g}")

    scripted = st.get("scripted_events")
    if scripted is not None:
        if not isinstance(scripted, list):
            errors.append("scripted_events: ожидается список")
        else:
            for i, ev in enumerate(scripted):
                label = f"scripted_events[{i}]"
                if not isinstance(ev, dict):
                    errors.append(f"{label}: ожидается объект")
                    continue
                if not isinstance(ev.get("title"), str) or not ev["title"].strip():
                    errors.append(f"{label}.title: отсутствует название")
                if "day" in ev and ev.get("day") is not None and not _valid_day(ev.get("day")):
                    errors.append(f"{label}.day: целое число дней от 0 до {MAX_DAY}")
                if "importance" in ev and ev.get("importance") is not None and not _valid_importance(ev.get("importance")):
                    errors.append(f"{label}.importance: целое число от 1 до 5")
                if "date" in ev and ev.get("date") is not None and not _valid_date_string(ev.get("date")):
                    errors.append(f"{label}.date: ожидается дата ГГГГ-ММ-ДД")
                if "country" in ev and ev.get("country") is not None and not isinstance(ev.get("country"), str):
                    errors.append(f"{label}.country: ожидается строка")
                if "fired" in ev and not isinstance(ev.get("fired"), bool):
                    errors.append(f"{label}.fired: ожидается логическое значение")
                for sf in ("text", "category", "description", "date_label"):
                    if sf in ev and ev.get(sf) is not None and not isinstance(ev.get(sf), str):
                        errors.append(f"{label}.{sf}: ожидается строка")
                for field in ("lon", "lat"):
                    val = ev.get(field)
                    if val is None:
                        continue
                    if not _finite_number(val):
                        errors.append(f"{label}.{field}: должно быть конечным числом")
                        continue
                    lo, hi = (-180.0, 180.0) if field == "lon" else (-90.0, 90.0)
                    if not lo <= float(val) <= hi:
                        errors.append(f"{label}.{field}: вне диапазона {lo:.0f}..{hi:.0f}")
                eff = ev.get("effects")
                if eff is not None:
                    if not isinstance(eff, dict):
                        errors.append(f"{label}.effects: ожидается объект")
                    else:
                        for ek, evv in eff.items():
                            if ek not in SCRIPTED_EVENT_EFFECTS:
                                errors.append(f"{label}.effects.{ek}: недопустимый эффект")
                            elif not _finite_number(evv):
                                errors.append(f"{label}.effects.{ek}: должно быть конечным числом")
                            else:
                                lo, hi = SCRIPTED_EVENT_EFFECTS[ek]
                                if not lo <= float(evv) <= hi:
                                    errors.append(f"{label}.effects.{ek}: вне диапазона {lo:g}..{hi:g}")

    if isinstance(st.get("modifiers"), list):
        seen_mids: set[str] = set()
        for i, m in enumerate(st["modifiers"]):
            label = f"modifiers[{i}]"
            if not isinstance(m, dict):
                errors.append(f"{label}: ожидается объект")
                continue
            mid = m.get("id")
            if mid is not None:
                if not isinstance(mid, str) or not mid.strip():
                    errors.append(f"{label}.id: некорректный идентификатор")
                elif mid in seen_mids:
                    errors.append(f"{label}.id: дублирующийся идентификатор «{mid}»")
                else:
                    seen_mids.add(mid)
            for sf in ("cc", "field"):
                val = m.get(sf)
                if not isinstance(val, str) or not val.strip():
                    errors.append(f"{label}.{sf}: отсутствует обязательное поле")
            if "source" in m and m.get("source") is not None and not isinstance(m.get("source"), str):
                errors.append(f"{label}.source: ожидается строка")
            if not _finite_number(m.get("delta")):
                errors.append(f"{label}.delta: должно быть конечным числом")
            expires = m.get("expires_day")
            if not _finite_number(expires):
                errors.append(f"{label}.expires_day: должно быть конечным числом")
            elif not float(expires).is_integer() or float(expires) < 0.0:
                errors.append(f"{label}.expires_day: ожидается целое неотрицательное число")

    if isinstance(st.get("ai_memory"), dict):
        for cc, entry in st["ai_memory"].items():
            label = f"ai_memory.{cc}"
            if not isinstance(entry, dict):
                errors.append(f"{label}: ожидается объект")
                continue
            if "summary" in entry and not isinstance(entry.get("summary"), str):
                errors.append(f"{label}.summary: ожидается строка")
            kp = entry.get("key_points")
            if kp is not None and (not isinstance(kp, list)
                                   or any(not isinstance(x, str) for x in kp)):
                errors.append(f"{label}.key_points: ожидается список строк")
            if "day" in entry and entry.get("day") is not None and not _valid_day(entry["day"]):
                errors.append(f"{label}.day: целое число дней от 0 до {MAX_DAY}")

    if isinstance(st.get("action_drafts"), list):
        drafts = st["action_drafts"]
        if len(drafts) > _MAX_DRAFTS:
            errors.append(f"action_drafts: слишком много черновиков (максимум {_MAX_DRAFTS})")
        seen_drafts: set[str] = set()
        for i, d in enumerate(drafts):
            label = f"action_drafts[{i}]"
            if not isinstance(d, dict):
                errors.append(f"{label}: ожидается объект")
                continue
            did = d.get("id")
            if not isinstance(did, str) or not did.strip():
                errors.append(f"{label}.id: отсутствует идентификатор")
            elif did in seen_drafts:
                errors.append(f"{label}.id: дублирующийся идентификатор «{did}»")
            else:
                seen_drafts.add(did)
            title = d.get("title")
            if not isinstance(title, str) or not title.strip():
                errors.append(f"{label}.title: отсутствует название")
            text_val = d.get("text")
            if text_val is not None and not isinstance(text_val, str):
                errors.append(f"{label}.text: ожидается строка")
            for f in ("day", "created_day", "updated_day"):
                if f in d and d.get(f) is not None and not _valid_day(d[f]):
                    errors.append(f"{label}.{f}: целое число дней от 0 до {MAX_DAY}")
            acts = d.get("actions")
            if not isinstance(acts, list):
                errors.append(f"{label}.actions: ожидается список")
                continue
            if len(acts) > 20:
                errors.append(f"{label}.actions: слишком много действий (максимум 20)")
            for j, a in enumerate(acts):
                alabel = f"{label}.actions[{j}]"
                if not isinstance(a, dict):
                    errors.append(f"{alabel}: ожидается объект")
                    continue
                kind = a.get("action")
                if not isinstance(kind, str) or kind not in _ACTION_KINDS:
                    errors.append(f"{alabel}.action: недопустимое действие")
                    continue
                allowed = {"action", "priority"} | _ACTION_FIELDS[kind]
                extra = sorted(set(a.keys()) - allowed)
                if extra:
                    errors.append(f"{alabel}: недопустимые поля {', '.join(extra)}")
                if "priority" in a and a.get("priority") not in _ACTION_PRIORITIES:
                    errors.append(f"{alabel}.priority: допустимо low|normal|high")
                if kind == "build":
                    if not isinstance(a.get("building_type"), str) or not a["building_type"].strip():
                        errors.append(f"{alabel}.building_type: отсутствует тип объекта")
                    if "region" in a and not isinstance(a.get("region"), str):
                        errors.append(f"{alabel}.region: ожидается строка")
                    if "count" in a:
                        cnt = a.get("count")
                        if not _finite_number(cnt) or float(cnt) != int(float(cnt)) or not 1 <= int(float(cnt)) <= 5:
                            errors.append(f"{alabel}.count: целое число от 1 до 5")
                elif kind == "budget":
                    if a.get("field") not in _BUDGET_ACTION_FIELDS:
                        errors.append(f"{alabel}.field: недопустимая статья бюджета")
                    val = a.get("value")
                    if not _finite_number(val) or not -50.0 <= float(val) <= 50.0:
                        errors.append(f"{alabel}.value: число от -50 до 50")
                    if a.get("mode") not in ("delta", "set"):
                        errors.append(f"{alabel}.mode: допустимо delta|set")
                elif kind == "produce":
                    if not isinstance(a.get("recipe"), str) or not a["recipe"].strip():
                        errors.append(f"{alabel}.recipe: отсутствует рецепт")
                    if "model" in a and not isinstance(a.get("model"), str):
                        errors.append(f"{alabel}.model: ожидается строка")
                    if "quantity" in a:
                        qty = a.get("quantity")
                        if not _finite_number(qty) or float(qty) != int(float(qty)) or not 1 <= int(float(qty)) <= 50:
                            errors.append(f"{alabel}.quantity: целое число от 1 до 50")
                elif kind == "diplomacy":
                    if not isinstance(a.get("country"), str) or not a["country"].strip():
                        errors.append(f"{alabel}.country: отсутствует страна")
                    if "message" in a and not isinstance(a.get("message"), str):
                        errors.append(f"{alabel}.message: ожидается строка")
                elif kind == "cancel_build":
                    for f in ("building_id", "query"):
                        if f in a and not isinstance(a.get(f), str):
                            errors.append(f"{alabel}.{f}: ожидается строка")
                elif kind == "none":
                    if "reason" in a and not isinstance(a.get("reason"), str):
                        errors.append(f"{alabel}.reason: ожидается строка")

    summary = st.get("summary")
    if summary is not None and not isinstance(summary, dict):
        errors.append("summary: ожидается объект или null")

    if errors:
        raise ValueError(f"Некорректное состояние ({context}): " + "; ".join(errors[:8]))
    if repair and isinstance(st.get("market"),dict):
        from .starting_army import repair_start
        repair_start(st)
        from .world import world, make_initial_resources
        for key in ("gold","uranium"):
            if key in st["market"]: continue
            info = world.resource_cfg["resources"][key]
            st["market"][key] = dict(name=info["name"],unit=info["unit"],price=info["price"],
                                      base_price=info["price"],history=[info["price"]])
            for cc,cs in st["countries"].items():
                if isinstance(cs.get("resources"),dict):
                    base = make_initial_resources(world,cc,cs.get("gdp_usd") or 0,cs.get("population") or 0)
                    cs["resources"].setdefault(key,base[key])
    return st


def ensure_compatible_snapshot(snapshot: dict, current: dict, *, context: str = "снимок") -> dict:
    """Validate a snapshot and check that it belongs to the same game/player."""
    st = validate_state(snapshot, repair=True, context=context)
    if st.get("player") != current.get("player"):
        raise ValueError(f"{context.capitalize()} несовместим с текущей игрой: другая страна игрока")
    if st.get("scenario") and current.get("scenario") and st["scenario"] != current["scenario"]:
        raise ValueError(f"{context.capitalize()} несовместим с текущей игрой: другой сценарий")
    return st
