"""Map layers data (theme 42): 18 informational modes over the same world map.

The payload is deliberately compact: one shared array of region metrics and a
small country dictionary, so the browser can render any of the 18 layers
without changing the basemap style.
"""
from __future__ import annotations
from .basins import BASINS

import math
from typing import Any

from .world import _hash01

# Zone tuple layout (index = zone index used by /regions.gz and map Path2D).
Z_CC = 0
Z_POP = 1
Z_AREA = 2
Z_GDP = 3
Z_LIFE = 4
Z_EDU = 5
Z_HEALTH = 6
Z_IND = 7
Z_POWER = 8
Z_INFRA = 9
Z_ECO = 10
Z_MOOD = 11
Z_RES = 12
Z_SITES = 13
Z_UNEMP = 14

LAYER_DEFS: list[dict[str, Any]] = [
    {"id": "political", "name": "Политическая карта", "short": "Политическая",
     "desc": "Государства и их официальные цвета", "unit": "", "kind": "category", "scale": "linear"},
    {"id": "regions", "name": "Административные регионы", "short": "Регионы",
     "desc": "Границы и индивидуальный оттенок каждого из регионов", "unit": "", "kind": "category", "scale": "linear"},
    {"id": "population", "name": "Население", "short": "Население",
     "desc": "Численность населения региона", "unit": "чел.", "kind": "numeric", "scale": "log"},
    {"id": "density", "name": "Плотность населения", "short": "Плотность",
     "desc": "Человек на квадратный километр", "unit": "чел./км²", "kind": "numeric", "scale": "log"},
    {"id": "economy", "name": "Экономическое развитие", "short": "Развитие",
     "desc": "Расчётный ВРП на жителя", "unit": "$/чел.", "kind": "numeric", "scale": "log"},
    {"id": "gdp_regions", "name": "ВВП регионов", "short": "ВВП регионов",
     "desc": "Оценка ВРП в общей валюте", "unit": "млрд $", "kind": "numeric", "scale": "log"},
    {"id": "quality", "name": "Уровень жизни", "short": "Уровень жизни",
     "desc": "Продолжительность жизни, образование и медицина", "unit": "0–100", "kind": "numeric", "scale": "linear"},
    {"id": "industry", "name": "Промышленность", "short": "Промышленность",
     "desc": "Промышленный потенциал региона", "unit": "0–100", "kind": "numeric", "scale": "linear"},
    {"id": "resources", "name": "Ресурсы", "short": "Ресурсы",
     "desc": "Индекс складских запасов и производства страны · модель", "unit": "0–100", "kind": "numeric", "scale": "log"},
    {"id": "power", "name": "Электроэнергия", "short": "Электроэнергия",
     "desc": "Энергообеспеченность региона", "unit": "0–100", "kind": "numeric", "scale": "linear"},
    {"id": "transport", "name": "Инфраструктура", "short": "Инфраструктура",
     "desc": "Развитие транспортной инфраструктуры", "unit": "0–100", "kind": "numeric", "scale": "linear"},
    {"id": "trade", "name": "Торговля", "short": "Торговля",
     "desc": "Торговая активность и действующие соглашения страны", "unit": "0–100", "kind": "numeric", "scale": "linear"},
    {"id": "relations", "name": "Дипломатические отношения", "short": "Отношения",
     "desc": "Отношение страны к государству игрока", "unit": "0–100", "kind": "numeric", "scale": "linear"},
    {"id": "blocs", "name": "Международные союзы", "short": "Союзы",
     "desc": "Членство стран в международных объединениях", "unit": "", "kind": "category", "scale": "linear"},
    {"id": "support", "name": "Политическая поддержка", "short": "Поддержка",
     "desc": "Поддержка власти и общественные настроения в регионе", "unit": "0–100", "kind": "numeric", "scale": "linear"},
    {"id": "construction", "name": "Строительство", "short": "Строительство",
     "desc": "Объекты, которые строятся или приостановлены в регионе", "unit": "объектов", "kind": "numeric", "scale": "linear"},
    {"id": "ecology", "name": "Экология", "short": "Экология",
     "desc": "Экологическая обстановка в регионе", "unit": "0–100", "kind": "numeric", "scale": "linear"},
    {"id": "military", "name": "Военные подразделения", "short":"Армия", "kind":"category",
     "desc":"Собственные формирования · условное размещение", "unit":"", "scale":"linear",
     "legend_low":"Зелёный — на месте", "legend_high":"Янтарный — в движении"},
]

_ORG_PALETTE = [
    "#4f8fb0", "#c96b5c", "#8a9a5b", "#9b6fb0", "#d0a04f", "#5ba39a",
    "#b06f8f", "#6c84c9", "#a8784f", "#5f9a6b", "#c05f7a", "#7b8fa8",
]
_NO_ORG = "Без объединений"


def _r(x: Any, digits: int = 2) -> float:
    try:
        v = float(x or 0.0)
    except Exception:
        v = 0.0
    if not math.isfinite(v):
        v = 0.0
    return round(v, digits)


def _org_color(name: str) -> str:
    return _ORG_PALETTE[int(_hash01("org:" + name) * len(_ORG_PALETTE)) % len(_ORG_PALETTE)]


def _fmt_num(v: float, layer_id: str) -> str:
    if layer_id in ("population",):
        return f"{v:,.0f}".replace(",", " ")
    if layer_id in ("density",):
        return f"{v:,.1f}".replace(",", " ") if v < 100 else f"{v:,.0f}".replace(",", " ")
    if layer_id in ("quality", "industry", "resources", "power", "transport", "trade", "relations",
                    "support", "ecology"):
        return f"{v:.0f}"
    if layer_id == "construction":
        return f"{v:.0f}"
    if v >= 1000:
        return f"{v:,.0f}".replace(",", " ")
    if v >= 10:
        return f"{v:.1f}".replace(".", ",")
    return f"{v:.2f}".replace(".", ",")


def _country_orgs(state: dict, cc: str, cs: dict, org_meta: dict[str, dict]) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    for raw in cs.get("orgs") or []:
        key = str(raw)
        meta = org_meta.get(key)
        if meta:
            name, color = meta["name"], meta["color"]
        else:
            name, color = key, _org_color(key)
        if not name or name in seen:
            continue
        seen.add(name)
        out.append({"name": name, "color": color})
    return out


def build_map_data(state: dict, world) -> dict:
    """Build the compact payload used by all 18 map layers."""
    countries_state: dict[str, dict] = state.get("countries", {})
    player = state.get("player")
    player_cs = countries_state.get(player, {})
    player_rels = player_cs.get("relations", {}) or {}

    # Scenario-defined organizations take priority; built-in world uses names.
    org_meta: dict[str, dict] = {}
    for org in state.get("organizations") or []:
        if isinstance(org, dict) and org.get("id"):
            org_meta[str(org["id"])] = {
                "name": str(org.get("name") or org["id"]),
                "color": str(org.get("color") or _org_color(str(org.get("name") or org["id"]))),
            }
        elif isinstance(org, dict) and org.get("name"):
            org_meta[str(org["name"])] = {
                "name": str(org["name"]),
                "color": str(org.get("color") or _org_color(str(org["name"]))),
            }

    # Active construction sites per region and per country.
    sites_region: dict[str, int] = {}
    sites_country: dict[str, int] = {}
    for b in state.get("buildings", []) or []:
        if b.get("status") in ("building", "paused"):
            rid = str(b.get("region") or "")
            sites_region[rid] = sites_region.get(rid, 0) + 1
            cc = str(b.get("country") or "")
            sites_country[cc] = sites_country.get(cc, 0) + 1

    # Resource endowment score per country (0..100, log scale).
    raw_res: dict[str, float] = {}
    for cc, cs in countries_state.items():
        total = 0.0
        for key, res in (cs.get("resources") or {}).items():
            try:
                price = float(res.get("price", 100.0) or 100.0) / 100.0
                stock = float(res.get("stock", 0.0) or 0.0)
                prod = float(res.get("production", 0.0) or 0.0)
            except Exception:
                continue
            total += (stock * 0.35 + prod * 120.0) * price
        raw_res[cc] = math.log1p(max(0.0, total))
    rmin = min(raw_res.values()) if raw_res else 0.0
    rmax = max(raw_res.values()) if raw_res else 1.0

    # Active trade-related agreements per country.
    trade_ag: dict[str, int] = {}
    trade_types = {"trade", "customs_union", "union", "supply", "license", "economic"}
    for ag in state.get("agreements", []) or []:
        if ag.get("status") != "active" or ag.get("type") not in trade_types:
            continue
        for party in ag.get("parties") or []:
            trade_ag[str(party)] = trade_ag.get(str(party), 0) + 1

    countries_out: dict[str, dict] = {}
    org_counts: dict[str, dict] = {}
    for cc, cs in countries_state.items():
        orgs = _country_orgs(state, cc, cs, org_meta)
        primary = orgs[0] if orgs else {"name": _NO_ORG, "color": "#5c7482"}
        for org in orgs:
            rec = org_counts.setdefault(org["name"], {"name": org["name"], "color": org["color"], "count": 0})
            rec["count"] += 1
        if cc == player:
            relation = 100.0
        else:
            try:
                relation = float(player_rels.get(cc, 50.0))
            except Exception:
                relation = 50.0
            # Use symmetric relation if the player side was not initialised.
            if cc not in player_rels:
                try:
                    relation = float((cs.get("relations") or {}).get(player, 50.0))
                except Exception:
                    relation = 50.0
        flow = 0.0
        for _rk, res in (cs.get("resources") or {}).items():
            try:
                price = float(res.get("price", 100.0) or 100.0) / 100.0
                flow += (float(res.get("export", 0.0) or 0.0) + float(res.get("import", 0.0) or 0.0)) * price
            except Exception:
                continue
        trade_score = min(100.0, 25.0 + 15.0 * float(trade_ag.get(cc, 0))
                          + 7.5 * math.log1p(max(0.0, flow * 365.0)))
        countries_out[cc] = {
            "name": cs.get("name", cc),
            "flag": cs.get("flag", ""),
            "color": cs.get("color", "#4f8fb0"),
            "gdp_usd": _r(cs.get("gdp_usd", 0.0), 2),
            "gdp_pc": _r(cs.get("gdp_per_capita", 0.0), 1),
            "life": _r(cs.get("life", 0.0), 1),
            "stability": _r(cs.get("stability", 0.0), 1),
            "support": _r(cs.get("gov_support", 0.0), 1),
            "relation": _r(relation, 1),
            "trade": _r(trade_score, 1),
            "sites": int(sites_country.get(cc, 0)),
            "org": primary["name"],
            "org_color": primary["color"],
            "orgs": [o["name"] for o in orgs],
        }

    # Zones array aligned with world.zones indices.
    zones_out: list[list[Any] | None] = [None] * len(world.zones)
    for rid, region in state.get("regions", {}).items():
        try:
            zi = int(region.get("zone"))
        except Exception:
            continue
        if zi < 0 or zi >= len(zones_out):
            continue
        cc = str(region.get("country") or "")
        if cc not in countries_state:
            continue
        if rmax > rmin:
            base_res = 100.0 * (raw_res.get(cc, rmin) - rmin) / (rmax - rmin)
        else:
            base_res = 50.0
        res_score = base_res
        zones_out[zi] = [
            cc,
            _r(region.get("population", 0.0), 1),
            _r(region.get("area_km2", 0.0), 1),
            _r(region.get("gdp", 0.0)/(countries_state[cc].get("fx") or 1), 3),
            _r(region.get("life", 0.0), 1),
            _r(region.get("education", 0.0), 1),
            _r(region.get("healthcare", 0.0), 1),
            _r(region.get("industry", 0.0), 1),
            _r(region.get("power", 0.0), 1),
            _r(region.get("infrastructure", 0.0), 1),
            _r(region.get("ecology", 0.0), 1),
            _r(region.get("mood", 0.0), 1),
            _r(res_score, 1),
            int(sites_region.get(rid, 0)),
            _r(region.get("unemployment", 0.0), 1),
        ]

    # Compute numeric ranges for compact legends.
    def zone_value(row: list[Any], layer_id: str) -> float:
        cc = row[Z_CC]
        c = countries_out.get(cc, {})
        if layer_id == "population":
            return float(row[Z_POP])
        if layer_id == "density":
            return float(row[Z_POP]) / max(1.0, float(row[Z_AREA]))
        if layer_id == "economy":
            return max(0.,float(row[Z_GDP]))*1e9/max(1.,float(row[Z_POP]))
        if layer_id == "gdp_regions":
            return max(0.0, float(row[Z_GDP]))
        if layer_id == "quality":
            return 0.55 * float(row[Z_LIFE]) + 0.25 * float(row[Z_EDU]) + 0.20 * float(row[Z_HEALTH])
        if layer_id == "industry":
            return float(row[Z_IND])
        if layer_id == "resources":
            return float(row[Z_RES])
        if layer_id == "power":
            return float(row[Z_POWER])
        if layer_id == "transport":
            return float(row[Z_INFRA])
        if layer_id == "trade":
            return float(c.get("trade", 0.0))
        if layer_id == "relations":
            return float(c.get("relation", 0.0))
        if layer_id == "support":
            return float(row[Z_MOOD])
        if layer_id == "construction":
            return float(row[Z_SITES])
        if layer_id == "ecology":
            return float(row[Z_ECO])
        return 0.0

    sample_rows = [r for r in zones_out if r is not None]
    layers_out: list[dict[str, Any]] = []
    for definition in LAYER_DEFS:
        layer = dict(definition)
        if layer["kind"] == "numeric":
            vals = [zone_value(r, layer["id"]) for r in sample_rows]
            lo = min(vals) if vals else 0.0
            hi = max(vals) if vals else 1.0
            if hi <= lo:
                hi = lo + 1.0
            layer["min"] = round(lo, 4)
            layer["max"] = round(hi, 4)
            layer["legend_low"] = _fmt_num(lo, layer["id"])
            layer["legend_high"] = _fmt_num(hi, layer["id"])
        elif layer["id"] == "political":
            top = sorted(countries_out.items(), key=lambda kv: -float(kv[1].get("gdp_usd", 0.0)))[:8]
            layer["swatches"] = [{"label": v["name"], "color": v["color"]} for _, v in top]
            layer["legend_low"] = "Цвет государства"
            layer["legend_high"] = "8 крупнейших"
        elif layer["id"] == "regions":
            layer["legend_low"] = f"{len(sample_rows)} регионов"
            layer["legend_high"] = "Индивидуальные оттенки"
        elif layer["id"] == "blocs":
            orgs_sorted = sorted(org_counts.values(), key=lambda o: (-o["count"], o["name"]))
            layer["swatches"] = [{"label": f"{o['name']} · {o['count']}", "color": o["color"]}
                                 for o in orgs_sorted[:12]]
            if not layer["swatches"]:
                layer["swatches"] = [{"label": _NO_ORG, "color": "#5c7482"}]
            layer["legend_low"] = f"{len(orgs_sorted)} объединений"
            layer["legend_high"] = "Членство стран"
        layers_out.append(layer)

    return {
        "ok": True,
        "day": int(state.get("day", 0)),
        "date": state.get("date", ""),
        "scenario": state.get("scenario", "world2026"),
        "scenario_name": state.get("scenario_name", ""),
        "player": player,
        "zone_fields": {
            "cc": Z_CC, "population": Z_POP, "area": Z_AREA, "gdp": Z_GDP, "life": Z_LIFE,
            "education": Z_EDU, "healthcare": Z_HEALTH, "industry": Z_IND, "power": Z_POWER,
            "infrastructure": Z_INFRA, "ecology": Z_ECO, "mood": Z_MOOD, "resources": Z_RES,
            "construction": Z_SITES, "unemployment": Z_UNEMP,
        },
        "country_fields": {
            "name": "Название", "flag": "Флаг", "color": "Цвет", "gdp_usd": "ВВП, млрд $",
            "gdp_pc": "ВВП на душу, $", "life": "Жизнь", "stability": "Стабильность",
            "support": "Поддержка", "relation": "Отношение к игроку", "trade": "Торговля",
            "sites": "Стройки", "org": "Основное объединение", "org_color": "Цвет объединения",
            "orgs": "Объединения",
        },
        "basins": BASINS,
        "layers": layers_out,
        "countries": countries_out,
        "orgs": sorted(org_counts.values(), key=lambda o: (-o["count"], o["name"])),
        "zones": zones_out,
    }
