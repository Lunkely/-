"""Approximate mineral occurrence clusters derived from the USGS MRDS atlas."""
from __future__ import annotations

import gzip
import json
import math

from .config import SERVER_DATA_DIR

with gzip.open(SERVER_DATA_DIR / "resource_atlas.json.gz", "rt", encoding="utf-8") as source:
    RESOURCE_ATLAS = json.load(source)

RESOURCE_BY_ID = {item["id"]: item for item in RESOURCE_ATLAS["resources"]}
_CELL_SIZE = float(RESOURCE_ATLAS["cell_size_degrees"])
_RESOURCE_CELLS = {
    item["id"]: {(int(x), int(y)): int(count) for x, y, count in item.get("cells", [])}
    for item in RESOURCE_ATLAS["resources"]
}

SITES = {
    "mine": "coal",
    "oil_well": "oil",
    "gas_well": "gas",
    "iron_ore_mine": "iron_ore",
    "copper_mine": "copper",
    "aluminum_mine": "aluminum",
    "uranium_mine": "uranium",
    "gold_mine": "gold",
    "silver_mine": "silver",
    "nickel_mine": "nickel",
    "lithium_mine": "lithium",
    "rare_earth_mine": "rare_earth",
    "lead_mine": "lead",
    "zinc_mine": "zinc",
    "cobalt_mine": "cobalt",
}

MINERAL_BUILDING_TYPES = {"mine", "quarry"}
LEGACY_MINERAL_BUILDINGS = {
    "iron_ore": "iron_ore_mine",
    "copper": "copper_mine",
    "aluminum": "aluminum_mine",
    "uranium": "uranium_mine",
    "gold": "gold_mine",
    "silver": "silver_mine",
    "nickel": "nickel_mine",
    "lithium": "lithium_mine",
    "rare_earth": "rare_earth_mine",
    "lead": "lead_mine",
    "zinc": "zinc_mine",
    "cobalt": "cobalt_mine",
}
MINERAL_RESOURCES = {
    key: item.get("name", key)
    for key, item in RESOURCE_BY_ID.items()
    if key not in ("oil", "gas") and key in {"coal", *LEGACY_MINERAL_BUILDINGS}
}
# The atlas records occurrences, not deposit depth; these factors model method suitability.
_METHOD_SUITABILITY = {
    "mine": {
        "coal": 1.0, "iron_ore": 0.85, "copper": 0.9, "aluminum": 0.75,
        "uranium": 1.0, "gold": 0.85, "silver": 0.9, "nickel": 1.0,
        "lithium": 0.9, "rare_earth": 1.0, "lead": 1.0, "zinc": 1.0, "cobalt": 1.0,
    },
    "quarry": {
        "coal": 0.65, "iron_ore": 1.2, "copper": 1.15, "aluminum": 1.25,
        "uranium": 0.75, "gold": 1.0, "silver": 0.95, "nickel": 0.85,
        "lithium": 1.1, "rare_earth": 0.8, "lead": 0.9, "zinc": 0.9, "cobalt": 0.85,
    },
}


def yield_at(kind: str, lon: float, lat: float, resource: str | None = None) -> tuple[float, str]:
    resource = resource or SITES.get(kind)
    if kind in MINERAL_BUILDING_TYPES and resource not in MINERAL_RESOURCES:
        return 0.0, ""
    if resource is None or not (-180 <= lon <= 180 and -90 <= lat <= 90):
        return 0.0, ""
    x = max(0, min(int(360 / _CELL_SIZE) - 1, int((lon + 180.0) / _CELL_SIZE)))
    y = max(0, min(int(180 / _CELL_SIZE) - 1, int((lat + 90.0) / _CELL_SIZE)))
    site_count = _RESOURCE_CELLS.get(resource, {}).get((x, y), 0)
    if site_count <= 0:
        return 0.0, ""
    factor = min(1.4, 0.7 + 0.2 * math.log1p(site_count))
    if kind in MINERAL_BUILDING_TYPES:
        factor *= _METHOD_SUITABILITY[kind][resource]
    return round(factor, 3), f"Оценочный кластер · {site_count} записей MRDS"
