from __future__ import annotations

import gzip
import hashlib
import json
import math
from collections import defaultdict
from pathlib import Path
from typing import Any

from .config import ROOT, SERVER_DATA_DIR
from . import politics

# ---------------------------------------------------------------------------
# Geography helpers
# ---------------------------------------------------------------------------


def _hash01(text: str) -> float:
    """Deterministic pseudo-random number in [0, 1) for stable world generation."""
    h = hashlib.md5(text.encode("utf-8")).digest()
    return int.from_bytes(h[:4], "big") / 2**32


def _ring_area_km2(ring: list[list[float]]) -> float:
    if len(ring) < 3:
        return 0.0
    lat0 = sum(p[1] for p in ring) / len(ring)
    coslat = max(0.05, math.cos(math.radians(lat0)))
    s = 0.0
    for i in range(len(ring)):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % len(ring)]
        s += x1 * y2 - x2 * y1
    return abs(s) * 0.5 * (111.32 * 111.32) * coslat


def _point_in_ring(lon: float, lat: float, ring: list[list[float]]) -> bool:
    inside = False
    n = len(ring)
    j = n - 1
    for i in range(n):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if ((yi > lat) != (yj > lat)) and (
            lon < (xj - xi) * (lat - yi) / ((yj - yi) or 1e-12) + xi
        ):
            inside = not inside
        j = i
    return inside


def _zone_bbox(rings: list[list[list[float]]]) -> tuple[float, float, float, float]:
    xs = [p[0] for r in rings for p in r]
    ys = [p[1] for r in rings for p in r]
    if not xs:
        return (0.0, 0.0, 0.0, 0.0)
    return (min(xs), min(ys), max(xs), max(ys))


# ---------------------------------------------------------------------------
# Static catalogs loaded from server/data
# ---------------------------------------------------------------------------


def _load_json(name: str, default: Any) -> Any:
    path = SERVER_DATA_DIR / name
    if not path.exists():
        return default
    return json.loads(path.read_text("utf-8"))


def _load_gzip_json(name: str, default: Any) -> Any:
    path = SERVER_DATA_DIR / name
    if not path.exists():
        return default
    with gzip.open(path, "rt", encoding="utf-8") as source:
        return json.load(source)


CONTINENTS: dict[str, str] = {
    "DE": "Европа", "FR": "Европа", "IT": "Европа", "ES": "Европа", "GB": "Европа",
    "PL": "Европа", "UA": "Европа", "NL": "Европа", "BE": "Европа", "SE": "Европа",
    "NO": "Европа", "FI": "Европа", "DK": "Европа", "CH": "Европа", "AT": "Европа",
    "CZ": "Европа", "GR": "Европа", "PT": "Европа", "IE": "Европа", "HU": "Европа",
    "RO": "Европа", "RU": "Европа", "TR": "Европа", "US": "Северная Америка",
    "CA": "Северная Америка", "MX": "Северная Америка", "BR": "Южная Америка",
    "AR": "Южная Америка", "CL": "Южная Америка", "PE": "Южная Америка",
    "CO": "Южная Америка", "CN": "Азия", "JP": "Азия", "IN": "Азия",
    "KR": "Азия", "ID": "Азия", "VN": "Азия", "TH": "Азия", "SA": "Азия",
    "AE": "Азия", "IL": "Азия", "IR": "Азия", "IQ": "Азия", "KZ": "Азия",
    "PK": "Азия", "BD": "Азия", "EG": "Африка", "ZA": "Африка", "NG": "Африка",
    "KE": "Африка", "ET": "Африка", "MA": "Африка", "DZ": "Африка",
    "AU": "Океания", "NZ": "Океания",
}


CONTINENTS.update(_load_json("continents.json", {}))
FORECAST = _load_json("forecast.json", {})
ADMIN = _load_json("admin_weights.json", {})
FLAG_EMOJI_BASE = 0x1F1E6


def flag_from_cc(cc: str) -> str:
    code = "".join(ch for ch in (cc or "").upper() if "A" <= ch <= "Z")
    if len(code) != 2:
        return ""
    return chr(FLAG_EMOJI_BASE + ord(code[0]) - 65) + chr(FLAG_EMOJI_BASE + ord(code[1]) - 65)


_COUNTRY_PALETTE = [
    "#4f8fb0", "#c96b5c", "#8a9a5b", "#9b6fb0", "#d0a04f", "#5ba39a",
    "#b06f8f", "#6c84c9", "#a8784f", "#5f9a6b", "#c05f7a", "#7b8fa8",
    "#b8954a", "#5d8c9e", "#a56b5a", "#718a5c", "#9a739f", "#4f9a8a",
]


def country_color(cc: str) -> str:
    return _COUNTRY_PALETTE[int(_hash01("color:" + (cc or "")) * len(_COUNTRY_PALETTE)) % len(_COUNTRY_PALETTE)]


class WorldData:
    def __init__(self) -> None:
        self.countries: dict[str, dict] = {}
        self.zones: list[dict] = []
        self.zones_by_cc: dict[str, list[int]] = defaultdict(list)
        self.places: list[list] = []
        self.places_by_cc: dict[str, list[list]] = defaultdict(list)
        self.places_by_zone: dict[int, list[list]] = defaultdict(list)
        self.extra: dict[str, dict] = _load_json("countries_extra.json", {})
        self.politics: dict[str, dict] = _load_json("politics.json", {})
        self.resource_cfg: dict = _load_json("resources.json", {})
        self.resource_atlas: dict = _load_gzip_json("resource_atlas.json.gz", {})
        self.resource_sites_by_zone: dict[int, dict[str, int]] = defaultdict(dict)
        self.resource_sites_by_country: dict[str, dict[str, int]] = defaultdict(dict)
        for resource, rows in (self.resource_atlas.get("zone_sites") or {}).items():
            for zone, count in rows:
                self.resource_sites_by_zone[int(zone)][resource] = int(count)
        for resource, countries in (self.resource_atlas.get("country_sites") or {}).items():
            for cc, count in countries.items():
                self.resource_sites_by_country[cc][resource] = int(count)
        self.zone_bucket_size = 2.0
        self.zone_buckets: dict[tuple[int, int], list[int]] = defaultdict(list)
        self._load()

    # -- loading ---------------------------------------------------------
    def _load(self) -> None:
        with gzip.open(ROOT / "regions.gz", "rt", encoding="utf-8") as f:
            g = json.load(f)
        dat, zones_raw, _rails_raw, sites_raw = g[0], g[1], g[2], g[3]
        self.sites = sites_raw
        for cc, d in dat.items():
            pop = d.get("pop") or [0, None]
            gdp = d.get("gdp") or [0, None]
            mil = d.get("mil") or [None, None]
            self.countries[cc] = {
                "cc": cc,
                "name": d.get("name") or cc,
                "iso": d.get("iso") or cc,
                "capital": d.get("cap") or "",
                "population": float(pop[0] or 0),
                "population_year": pop[1],
                "gdp_usd": float(gdp[0] or 0),
                "gdp_year": gdp[1],
                "mil_pct": float(mil[0]) if mil[0] is not None else None,
                "mil_year": mil[1],
                "enterprises": d.get("ent"),
                "staff": d.get("staff"),
                "reservists": d.get("reservists"),
                "tanks": d.get("tanks") or [],
            }
        for i, z in enumerate(zones_raw):
            cc, name, rings = z[0], z[1], z[2]
            bbox = _zone_bbox(rings)
            area = sum(_ring_area_km2(r) for r in rings)
            zone = {
                "i": i,
                "cc": cc,
                "name": name,
                "rings": rings,
                "bbox": bbox,
                "area": max(area, 1.0),
                "centroid": self._centroid(rings),
                "cities": [],
            }
            self.zones.append(zone)
            self.zones_by_cc[cc].append(i)
            cell_size = self.zone_bucket_size
            x0 = max(0, min(int(360 / cell_size) - 1, int((bbox[0] - 0.01 + 180) // cell_size)))
            x1 = max(0, min(int(360 / cell_size) - 1, int((bbox[2] + 0.01 + 180) // cell_size)))
            y0 = max(0, min(int(180 / cell_size) - 1, int((bbox[1] - 0.01 + 90) // cell_size)))
            y1 = max(0, min(int(180 / cell_size) - 1, int((bbox[3] + 0.01 + 90) // cell_size)))
            for bx in range(x0, x1 + 1):
                for by in range(y0, y1 + 1):
                    self.zone_buckets[(bx, by)].append(i)
        self.places = json.loads((ROOT / "places.json").read_text("utf-8"))
        for p in self.places:
            cc = p[5] if len(p) > 5 else None
            if cc:
                self.places_by_cc[cc].append(p)
        self._assign_cities()

    @staticmethod
    def _centroid(rings: list[list[list[float]]]) -> tuple[float, float]:
        pts = rings[0] if rings else [[0, 0]]
        return (
            sum(p[0] for p in pts) / max(1, len(pts)),
            sum(p[1] for p in pts) / max(1, len(pts)),
        )

    def zone_at(self, lon: float, lat: float, cc: str | None = None) -> int | None:
        """Return zone index containing the point. Optional country filter."""
        lon = ((lon + 180) % 360) - 180
        cell_size = self.zone_bucket_size
        bx = max(0, min(int(360 / cell_size) - 1, int((lon + 180) // cell_size)))
        by = max(0, min(int(180 / cell_size) - 1, int((lat + 90) // cell_size)))
        candidates = self.zone_buckets.get((bx, by), ())
        best = None
        best_dist = 1e18
        for i in candidates:
            z = self.zones[i]
            if cc and z["cc"] != cc:
                continue
            l, b, r, t = z["bbox"]
            if not (l - 0.01 <= lon <= r + 0.01 and b - 0.01 <= lat <= t + 0.01):
                continue
            for ring in z["rings"]:
                if _point_in_ring(lon, lat, ring):
                    return i
            # keep nearest candidate as fallback for tiny islands / coastal noise
            cx, cy = z["centroid"]
            d = (cx - lon) ** 2 + (cy - lat) ** 2
            if d < best_dist:
                best_dist = d
                best = i
        return best

    def _assign_cities(self) -> None:
        for cc, places in self.places_by_cc.items():
            for p in places:
                pop, lon, lat, name, en, _ = p[0], p[1], p[2], p[3], p[4], p[5]
                zi = self.zone_at(lon, lat, cc)
                if zi is None:
                    continue
                self.places_by_zone[zi].append(p)
                self.zones[zi]["cities"].append([name, float(pop)])

    # -- per-country scenario profile ------------------------------------
    def profile(self, cc: str) -> dict:
        base = self.countries.get(cc)
        if not base:
            return {}
        ex = self.extra.get(cc, {})
        pol = self.politics.get(cc, {})
        gdp = base["gdp_usd"] or 0.0
        pop = base["population"] or 0.0
        gdp_pc = (gdp * 1e9 / pop) if pop > 0 else 0.0
        return {
            "cc": cc,
            "name": base["name"],
            "flag": ex.get("flag") or flag_from_cc(cc),
            "color": ex.get("color") or country_color(cc),
            "iso": base["iso"],
            "capital": base["capital"],
            "continent": CONTINENTS.get(cc) or ex.get("continent") or "Другое",
            "population": pop,
            "population_year": base["population_year"],
            "gdp_usd": gdp,
            "gdp_year": base["gdp_year"],
            "gdp_per_capita": gdp_pc,
            "currency": ex.get("currency", "USD"),
            "currency_symbol": ex.get("symbol", "$"),
            "fx": ex.get("fx", 1.0),
            "regime": ex.get("regime", "Республика"),
            "leader": ex.get("leader", ""),
            "gov_leader": ex.get("gov_leader", ""),
            "debt_pct": ex.get("debt", 60.0),
            "unemployment": ex.get("unemployment", 5.5 + 4 * _hash01(cc + "unemp")),
            "inflation": ex.get("inflation", 2.5 + 3 * _hash01(cc + "infl")),
            "life": ex.get("life", 68 + 14 * min(1.0, gdp_pc / 45000)),
            "stability": ex.get("stability", 62 - 8 * _hash01(cc + "stab")),
            "gov_support": ex.get("support", 45 - 5 * _hash01(cc + "sup")),
            "tax": ex.get("tax", 38.0),
            "spending": ex.get("spending", {"social": 18.0, "health": 6.0, "edu": 4.5, "def": 2.0, "infra": 3.0, "science": 1.2}),
            "parties": pol.get("parties") or self._default_parties(cc),
            "election_interval": pol.get("election_interval", 4),
            "religions": ex.get("religions", "не указано"),
            "industries": ex.get("industries", "сфера услуг, промышленность"),
            "orgs": ex.get("orgs", []),
            "note": ex.get("note", ""),
            "difficulty": ex.get("difficulty", 0.5),
            "mil_pct": base["mil_pct"],
            "enterprises": base["enterprises"],
            "staff": base["staff"],
            "reservists": base["reservists"],
            "tanks": base["tanks"],
            "data_year": base["gdp_year"] or base["population_year"],
        }

    def _default_parties(self, cc: str) -> list[dict]:
        # Deterministic scenario parties for countries without a curated table.
        names = ["Правительство", "Одна из оппозиционных сил", "Другие движения"]
        ideology = ["правящая коалиция", "оппозиция", "внепарламентские силы"]
        colors = ["#5b8fb0", "#c96b5c", "#8a9a5b"]
        support = 44.0 + 6 * _hash01(cc + "p0")
        return [
            {"name": names[i], "support": round(support if i == 0 else (100 - support) * w, 1),
             "color": colors[i], "ideology": ideology[i]}
            for i, w in enumerate([1.0, 0.62, 0.38])
        ]

    def country_detail(self, cc: str) -> dict:
        p = self.profile(cc)
        if not p:
            return {}
        zone_ids = self.zones_by_cc.get(cc, [])
        p["regions_count"] = len(zone_ids)
        p["cities_count"] = len(self.places_by_cc.get(cc, []))
        p["tanks"] = self.countries[cc]["tanks"]
        p["population_year"] = self.countries[cc]["population_year"]
        p["gdp_year"] = self.countries[cc]["gdp_year"]
        p["mil_year"] = self.countries[cc]["mil_year"]
        return p

    def dossiers(self) -> list[dict]:
        out = []
        for cc in self.countries:
            p = self.profile(cc)
            out.append({
                "cc": cc, "name": p["name"], "capital": p["capital"], "continent": p["continent"],
                "population": p["population"], "population_year": p["population_year"],
                "gdp_usd": p["gdp_usd"], "gdp_year": p["gdp_year"],
                "gdp_per_capita": p["gdp_per_capita"],
                "currency": p["currency"], "currency_symbol": p["currency_symbol"],
                "regime": p["regime"], "leader": p["leader"], "gov_leader": p["gov_leader"],
                "stability": p["stability"], "life": p["life"],
            })
        out.sort(key=lambda x: -x["gdp_usd"])
        return out


# ---------------------------------------------------------------------------
# Initial game state
# ---------------------------------------------------------------------------


def _make_regions(world: WorldData, cc: str, profile: dict) -> dict[str, dict]:
    zones = world.zones_by_cc.get(cc, [])
    if not zones:
        return {}
    country_pop = profile["population"]
    country_gdp_local = profile["gdp_usd"] * profile["fx"]

    # First pass: population weights from cities + area
    raw_pop: dict[int, float] = {}
    city_total = 0.0
    for zi in zones:
        z = world.zones[zi]
        city_pop = sum(c[1] for c in z["cities"])
        raw_pop[zi] = city_pop
        city_total += city_pop
    cap_city = country_pop * 0.72 if country_pop else 0.0
    city_scale = min(1.0, cap_city / city_total) if city_total > 0 else 0.0
    remaining = max(0.0, country_pop - city_total * city_scale)
    area_weights = {zi: world.zones[zi]["area"] ** 0.72 for zi in zones}
    area_sum = sum(area_weights.values()) or 1.0
    for zi in zones:
        raw_pop[zi] = raw_pop[zi] * city_scale + remaining * area_weights[zi] / area_sum

    observed = {i:ADMIN[str(i)][1] for i in zones if str(i) in ADMIN}
    if country_pop and observed:
        observed_total = sum(observed.values())
        missing = [i for i in zones if i not in observed]
        if not missing or observed_total < country_pop:
            rest = sum(raw_pop[i] for i in missing) or 1
            for i in missing:
                raw_pop[i] *= (country_pop-observed_total)/rest
            raw_pop.update(observed)
        else:
            for i in observed:
                raw_pop[i] = observed[i]
        norm = country_pop / (sum(raw_pop.values()) or 1)
        for i in zones:
            raw_pop[i] *= norm
    for zi in zones:
        if cc == "RU" and world.zones[zi]["name"] == "Брянская область":
            other = sum(raw_pop.values()) - raw_pop[zi]
            if other > 0:
                for j in zones:
                    raw_pop[j] = 1132795 if j == zi else raw_pop[j]*(country_pop-1132795)/other
    total_pop = sum(raw_pop.values()) or 1.0
    weights = sum((v/total_pop)**1.12 for v in raw_pop.values()) or 1
    out: dict[str, dict] = {}
    for zi in zones:
        z = world.zones[zi]
        pop = raw_pop[zi] * (country_pop / total_pop) if country_pop else 0.0
        share = pop / country_pop if country_pop else 0.0
        gdp_share = share ** 1.12 / weights if share > 0 else 0.0
        gdp = country_gdp_local * gdp_share
        h = _hash01(f"{cc}:{z['name']}:{zi}")
        h2 = _hash01(f"{cc}:{z['name']}:v{zi}")
        cities = sorted(z["cities"], key=lambda c: -c[1])[:60]
        urban = min(96.0, max(18.0, (sum(c[1] for c in cities) * city_scale / pop * 100) if pop > 0 else 30.0))
        rid = f"{cc}-{zi}"
        out[rid] = {
            "id": rid,
            "zone": zi,
            "country": cc,
            "name": z["name"],
            "population": round(pop),
            "area_km2": round(z["area"]),
            "gdp": round(gdp, 3),
            "urbanization": round(urban, 1),
            "life": round(max(35.0, min(88.0, profile["life"] + (h - 0.5) * 8)), 1),
            "unemployment": round(max(1.0, profile["unemployment"] + (h2 - 0.5) * 5), 1),
            "infrastructure": round(max(10.0, min(100.0, 50 + (profile["gdp_per_capita"] / 1000) + (h - 0.5) * 25)), 1),
            "power": round(max(20.0, min(100.0, 55 + (profile["gdp_per_capita"] / 1200) + (h2 - 0.5) * 20)), 1),
            "water": round(max(25.0, min(100.0, 68 + (h - 0.5) * 25)), 1),
            "education": round(max(20.0, min(100.0, 50 + (profile["gdp_per_capita"] / 1400) + (h - 0.25) * 20)), 1),
            "healthcare": round(max(20.0, min(100.0, 45 + (profile["gdp_per_capita"] / 1300) + (h2 - 0.25) * 20)), 1),
            "ecology": round(max(20.0, min(100.0, 62 + (h - 0.5) * 22)), 1),
            "mood": round(max(5.0, min(95.0, profile["gov_support"] + (h2 - 0.5) * 20)), 1),
            "autonomy": 0,
            "resource_sites": dict(world.resource_sites_by_zone.get(zi, {})),
            "industry": round(max(5.0, min(95.0, 22.0 + profile["gdp_per_capita"] / 1300.0 + (h2 - 0.5) * 18.0)), 1),
            "priority": "balanced",
            "funding": 1.0,
            "resources": {},
            "cities": cities,
            "history": [],
        }
    largest = max(out.values(), key=lambda r:r["population"])
    largest["population"] += round(country_pop)-sum(r["population"] for r in out.values())
    largest["gdp"] = round(largest["gdp"]+country_gdp_local-sum(r["gdp"] for r in out.values()),3)
    return out


def _make_country_state(world: WorldData, cc: str, player: bool) -> dict:
    p = world.profile(cc)
    if not p:
        raise KeyError(cc)
    fx = p["fx"] or 1.0
    gdp_local = p["gdp_usd"] * fx
    spending = dict(p["spending"])
    # Normalize spending to plausible total ~ tax burden.
    total_spend = sum(spending.values()) + 3.5  # + debt service / other
    tax = p["tax"]
    # Election day in days from scenario start (approx).
    year = 2026
    cycle = max(2, int(p["election_interval"]))
    phase = _hash01(cc + "election") * cycle
    years_to = cycle - ((year - 2000) % cycle) - phase
    election = int(max(15, abs(years_to) * 365))

    parties = sorted(p["parties"], key=lambda x: -x["support"])
    gov_party = parties[0]["name"] if parties else "Правительство"

    state = {
        "cc": cc,
        "name": p["name"],
        "flag": p.get("flag") or flag_from_cc(cc),
        "color": p.get("color") or country_color(cc),
        "iso": p["iso"],
        "capital": p["capital"],
        "continent": p["continent"],
        "population": p["population"],
        "population_year": p["population_year"],
        "gdp_usd": p["gdp_usd"],
        "gdp_year": p["gdp_year"],
        "gdp": round(gdp_local, 2),
        "gdp_local": round(gdp_local, 2),
        "currency": p["currency"],
        "symbol": p["currency_symbol"],
        "fx": fx,
        "gdp_per_capita": p["gdp_per_capita"],
        "debt_pct": p["debt_pct"],
        "debt": round(gdp_local * p["debt_pct"] / 100, 2),
        "unemployment": round(p["unemployment"], 1),
        "inflation": round(p["inflation"], 1),
        "life": round(p["life"], 1),
        "stability": round(p["stability"], 1),
        "gov_support": round(p["gov_support"], 1),
        "budget": round(gdp_local * (tax - sum(spending.values()) - 3.5) / 100 / 365, 4),
        "cash": round(gdp_local * 0.012, 2),  # liquid reserves of government, bn local
        "tax": tax,
        "spending": spending,
        "growth": round(1.8 + (0.6 if cc in ("IN", "CN", "VN", "ID") else 0.0) + (_hash01(cc + "g") - 0.5) * 2, 2),
        "potential_growth": 2.0,
        "credit_rating": "A" if p["debt_pct"] < 60 else ("BBB" if p["debt_pct"] < 90 else "BB"),
        "regime": p["regime"],
        "leader": p["leader"],
        "gov_leader": p["gov_leader"],
        "government": gov_party,
        "parties": parties,
        **politics.initial_state(gov_party),
        "election_day": election,
        "religions": p["religions"],
        "industries": p["industries"],
        "orgs": p["orgs"],
        "note": p["note"],
        "difficulty": p["difficulty"],
        "mil_pct": p["mil_pct"],
        "enterprises": p["enterprises"],
        "staff": p["staff"],
        "reservists": p["reservists"],
        "tanks": p["tanks"],
        "relations": {},
        "agreements": [],
        "memory": {"summary": "", "facts": [], "promises": [], "broken": [], "events": []},
        "tech": {"energy": 1, "industry": 1, "transport": 1, "medicine": 1, "it": 1, "robotics": 1, "agriculture": 1, "communications": 1, "space": 1, "ecology": 1, "materials": 1, "defense": 1},
        "research": None,
        "resources": {},
        "regions": [],
        "player": player,
    }
    return state


def make_initial_resources(world: WorldData, cc: str, gdp_usd: float, population: float) -> dict:
    """Generate deterministic resource endowments for a country.

    Production/consumption are daily-ish scenario flows expressed in game units.
    """
    cfg = world.resource_cfg
    producers = cfg.get("producers", {})
    base = cfg.get("resources", {})
    gdp_share = max(0.0, gdp_usd) / 110_000.0
    pop_share = max(0.0, population) / 8_100_000_000.0
    out: dict[str, dict] = {}
    for key, info in base.items():
        geological = world.resource_sites_by_country.get(cc, {})
        # The occurrence catalogue is particularly sparse for fuels. Use the
        # scenario's production weights separately from extraction-site geometry.
        if key in ("oil", "gas", "coal") and producers.get(key):
            weights = producers[key]
            share = weights.get(cc, 0.0) / max(1, sum(weights.values()))
            prod = info.get("world_production", 1000.0) * share
        elif key in (world.resource_atlas.get("country_sites") or {}):
            total_sites = sum(
                int(country.get(key, 0)) for country in world.resource_sites_by_country.values()
            )
            share = int(geological.get(key, 0)) / total_sites if total_sites else 0.0
            prod = info.get("world_production", 1000.0) * share
        else:
            weights = producers.get(key, {})
            total_w = sum(float(v) for v in weights.values()) or 1.0
            share = float(weights.get(cc, 0.0)) / total_w
            if share > 0:
                prod = info.get("world_production", 1000.0) * share
            else:
                prod = 0 if key in ("gold", "uranium") else info.get("world_production", 1000.0) * 0.0025 * (0.4 + _hash01(cc + key))
        cons = info.get("world_production", 1000.0) * (
            gdp_share * info.get("gdp_weight", 0.2) + pop_share * info.get("pop_weight", 0.05)
        )
        # Trade: importers buy the gap, exporters sell the surplus.
        imp = max(0.0, cons - prod)
        exp = max(0.0, prod - cons)
        stock = max(prod, cons) * info.get("reserve_days", 45) / 365.0 * 0.65
        out[key] = {
            "production": round(prod / 365.0, 5),
            "consumption": round(cons / 365.0, 5),
            "stock": round(stock, 4),
            "import": round(imp / 365.0, 5),
            "export": round(exp / 365.0, 5),
            "price": info.get("price", 100.0),
        }
    return out


def build_new_state(world: WorldData, player_cc: str, scenario: str = "world2026", difficulty: str = "normal", settings: dict | None = None) -> dict:
    if player_cc not in world.countries:
        raise KeyError(player_cc)
    from datetime import date

    start = date(2027, 1, 1) if scenario == "world2027" else date(2026, 1, 1) if scenario == "world2026" else date(2024, 6, 1)
    day_epoch = date(2026, 1, 1)
    base_day = (start - day_epoch).days

    countries: dict[str, dict] = {}
    regions: dict[str, dict] = {}
    for cc in world.countries:
        cs = _make_country_state(world, cc, cc == player_cc)
        if start.year == 2024 and scenario != "world2026":
            # Pre-2026 scenario: slightly smaller population/GDP projection.
            cs["population"] = round(cs["population"] * 0.985)
            cs["gdp"] = round(cs["gdp"] * 0.955, 2)
            cs["gdp_local"] = cs["gdp"]
        if scenario == "world2027":
            data = FORECAST.get(cc, {})
            if data.get("LP",0)>0:
                cs.update(population=round(data["LP"]*1e6), population_year=2027)
            if data.get("NGDPD",0)>0:
                cs.update(gdp_usd=data["NGDPD"], gdp_year=2027, gdp=round(data["NGDPD"]*cs["fx"],2))
            for field, indicator in (("growth","NGDP_RPCH"),("inflation","PCPIPCH"),("debt_pct","GGXWDG_NGDP")):
                if indicator in data:
                    cs[field]=data[indicator]
        if scenario=="world2024":
            cs["gdp_usd"]=cs["gdp"]/cs["fx"]
        cs.update(gdp_local=cs["gdp"], gdp_per_capita=cs["gdp_usd"]*1e9/max(1,cs["population"]),
                  cash=round(cs["gdp"]*.012,2), debt=round(cs["gdp"]*cs["debt_pct"]/100,2),
                  budget=round(cs["gdp"]*(cs["tax"]-sum(cs["spending"].values())-3.5)/36500,4))
        cs["resources"] = make_initial_resources(world, cc, cs["gdp_usd"], cs["population"])
        countries[cc] = cs
        if cc == player_cc or world.zones_by_cc.get(cc):
            regs = _make_regions(world, cc, dict(world.profile(cc), population=cs["population"], gdp_usd=cs["gdp"]/cs["fx"]))
            for rid, r in regs.items():
                regions[rid] = r
            cs["regions"] = list(regs.keys())

    # Initial diplomatic relations: deterministic, seeded by shared blocs / geography.
    player = countries[player_cc]
    for cc, cs in countries.items():
        if cc == player_cc:
            continue
        pair = {player_cc, cc}
        west = set("DE FR GB US CA PL IT ES NL BE DK NO SE FI CZ LT LV EE PT RO BG GR".split())
        common = set(player.get("orgs") or []) & set(cs.get("orgs") or [])
        common -= {"ООН", "ВТО", "UN", "WTO"}
        rel = 50 + min(15, 5*len(common))
        if player.get("continent") == cs.get("continent"): rel += 3
        if player.get("regime") and player["regime"] == cs.get("regime"): rel += 2
        if pair <= {"JP","KR","AU","US","NZ"}: rel = 75
        if pair in ({"CN","US"},{"IL","IR"},{"CN","TW"},{"AM","AZ"}): rel = 20
        if "RU" in pair and pair & {"JP","AU","NZ","CH"}: rel = 23
        if pair <= west: rel = 78
        if "UA" in pair and pair & west: rel = 75
        if "RU" in pair and pair & west: rel = 16
        if pair == {"RU", "BY"}: rel = 90
        if pair == {"RU", "CN"}: rel = 76
        if pair == {"RU", "UA"}: rel = 1
        if pair in ({"IN","PK"}, {"KP","KR"}): rel = 10
        player["relations"][cc] = round(rel, 1)
        cs["relations"][player_cc] = round(rel, 1)

    # World market.
    market = {}
    for key, info in world.resource_cfg.get("resources", {}).items():
        market[key] = {
            "name": info.get("name", key),
            "unit": info.get("unit", "ед."),
            "price": info.get("price", 100.0),
            "base_price": info.get("price", 100.0),
            "history": [info.get("price", 100.0)],
        }

    state = {
        "version": 1,
        "scenario": scenario,
        "player": player_cc,
        "date": start.isoformat(),
        "day": 0,
        "epoch_day": base_day,
        "start_date": start.isoformat(),
        "scenario_name": {"world2027":"Мир 2027 · прогноз", "world2026":"Современный мир 2026"}.get(scenario,"Мир 2024"),
        "difficulty": difficulty,
        "rules": {
            "historical": True,
            "aggression": 0.4,
            "events": 1.0,
            "crises": 1.0,
            "sim_speed": 1.0,
            "economy_realism": 0.7,
            "alternate_history": False,
            "sandbox": False,
        },
        "settings": settings or {},
        "countries": countries,
        "regions": regions,
        "buildings": [],
        "production": {
            "lines": [],
            "stock": {},
            "stock_by_model": {},
            "stock_by_country": {},
            "capacity_base": 12,
            "orders": [],
        },
        "units": [],
        "chats": [],
        "advisor": {"messages": []},
        "news": [],
        "journal": [],
        "agreements": [],
        "events": [],
        "modifiers": [],
        "market": market,
        "rng_seed": 20260101,
        "next_id": 1,
        "summary": None,
        "ai_memory": {},
        "action_drafts": [],
        "stats": {"history": []},
        "selected": [],
        "created_at": None,
    }
    from .lifecycle import seed_initial_game
    seed_initial_game(state, world)
    return state


# Shared world atlas instance (loaded once per process).
world = WorldData()
