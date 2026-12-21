import json
from . import designs
import hashlib
import re
from functools import lru_cache
from pathlib import Path


def row_fields(row):
    """Return a consistent view of legacy tuple rows and metadata-rich rows."""
    if isinstance(row, dict):
        return {
            "name": row.get("name", ""),
            "photo": row.get("photo"),
            "ident": row.get("id") or row.get("ident") or "",
            "requires": row.get("requires"),
            "metadata": row.get("metadata") or {},
        }
    if not isinstance(row, (list, tuple)) or len(row) < 3:
        return {"name": "", "photo": None, "ident": "", "requires": None, "metadata": {}}
    return {
        "name": row[0],
        "photo": row[1],
        "ident": row[2],
        "requires": row[3] if len(row) > 3 else None,
        "metadata": row[4] if len(row) > 4 and isinstance(row[4], dict) else {},
    }


DATA = json.loads(Path(__file__).with_name("data").joinpath("fleet.json").read_text("utf8"))
_MODERN_PATH = Path(__file__).with_name("data").joinpath("military_systems.json")
if _MODERN_PATH.exists():
    for country, categories in json.loads(_MODERN_PATH.read_text("utf8")).items():
        target = DATA.setdefault(country, {})
        for category, models in categories.items():
            target.setdefault(category, []).extend(models)

_ADDITIONS_PATH = Path(__file__).with_name("data").joinpath("equipment_additions.json")
if _ADDITIONS_PATH.exists():
    additions = json.loads(_ADDITIONS_PATH.read_text("utf8"))
    for country, categories in additions.items():
        target = DATA.setdefault(country, {})
        for category, models in categories.items():
            rows = target.setdefault(category, [])
            by_name = {str(row[0] if isinstance(row, (list, tuple)) else row.get("name")): row for row in rows}
            used_ids = {str(row_fields(row)["ident"]) for row in rows if row_fields(row)["ident"]}
            for name, photo, year, family, role, description in models:
                slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
                if not slug:
                    slug = hashlib.sha1(name.encode("utf-8")).hexdigest()[:10]
                ident = f"fleet_{country}_{category}_{slug}"
                if not name.isascii() or ident in used_ids:
                    suffix = hashlib.sha1(name.encode("utf-8")).hexdigest()[:8]
                    ident = f"{ident}_{suffix}"
                metadata = {
                    "year": int(year),
                    "family": family,
                    "role": role,
                    "description": description,
                    "source": "https://wiki.warthunder.ru/",
                }
                existing = by_name.get(name)
                if existing is not None:
                    if isinstance(existing, list):
                        while len(existing) < 5:
                            existing.append(None)
                        existing[4] = metadata
                    continue
                row = [name, photo, ident, None, metadata]
                rows.append(row)
                by_name[name] = row
                used_ids.add(ident)

designs.extend(DATA)


@lru_cache(maxsize=1)
def _model_photos(modified):
    path = Path(__file__).with_name("data").joinpath("model_photos.json")
    return json.loads(path.read_text("utf8"))



CATALOG_PHOTOS = json.loads(Path(__file__).with_name("data").joinpath("catalog_photos.json").read_text("utf8"))


def catalog_photo(kind, name, fallback):
    entry = CATALOG_PHOTOS.get(name)
    if entry and entry["category"] == kind:
        return entry["photo"]
    # A stock photo of a different model is misleading. Use the class symbol instead.
    if fallback in {"patriot", "m109", "m270", "uav", "ru"} and fallback not in name.lower():
        return None
    return fallback

def options(state, cc, kind):
    from .technology import owned_ids
    have = owned_ids(state, cc)
    photo_path = Path(__file__).with_name("data").joinpath("model_photos.json")
    photographs = _model_photos(photo_path.stat().st_mtime_ns) if photo_path.exists() else {}
    out = []
    for row in (*DATA.get(cc, {}).get(kind, []), *DATA["*"].get(kind, [])):
        fields = row_fields(row)
        ident = fields["ident"]
        required_ids = [ident] if ident else []
        credit = CATALOG_PHOTOS.get(fields["name"], {})
        if credit.get("category") != kind:
            credit = {}
        out.append(dict(
            name=fields["name"],
            pace=pace(kind, fields["name"]),
            photo=catalog_photo(kind, fields["name"], photographs.get(fields["name"], {}).get("photo") or (None if ident else fields["photo"])),
            photo_credit=credit or None,
            family_photo=fields["photo"],
            requires=ident or None,
            unlocked=all(req in have for req in required_ids),
            **fields["metadata"],
        ))
    return out

# Representative offshore assembly points, not real ship positions.
PORTS = {"RU":(132.0,42.8),"US":(-75.7,36.9),"CN":(122.6,30.8),"DE":(10.3,54.6),
         "FR":(-4.9,48.3),"GB":(-1.1,50.6),"JP":(139.8,35.2),"IN":(72.5,18.8),
         "IT":(9.8,43.9),"KR":(129.2,35.0)}

# Abstract campaign movement per day. Uncalibrated models inherit their class.
def pace(kind, model):
    from .units import SPEED
    if model in designs.MOBILITY:
        return round(SPEED.get(kind, 40) * designs.MOBILITY[model], 1)
    return {"Т-72":55, "Т-72Б":57, "Т-72Б3":59, "Т-72Б3М":60,
            "Т-80":66,"Т-80БВ":67,"Т-80У":69,"Т-80БВМ":70,
            "Т-90":62,"Т-90А":63,"Т-90М":65,"Leopard 1":60,"Leopard 2":64,
            "Leopard 2A4":65,"Leopard 2A5":64,"Leopard 2A6":63,"Leopard 2A7":62,
            "БМП-2":77,"БТР-80":84,"БТР-82А":88,"Ми-8":245,"Ми-24":275,
            "Су-25":480,"Су-27":650,"Су-30":660,"Су-35":680,"Су-57":700
            }.get(model,SPEED.get(kind,40.0))
