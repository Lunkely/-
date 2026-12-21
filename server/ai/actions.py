"""Free-form orders: parsing, preview, execution, drafts, ideas and split helpers.

Every action is normalised against an explicit allowlist before it can reach the
engine.  The LLM can only propose structured data; the engine validates funds,
resources, technology, production capacity, regions and compatibility with the
rest of the order, executing mutations exclusively through engine functions.
"""
from __future__ import annotations

import copy
import math
import re
from typing import Any

from ..construction import (catalog as building_catalog, estimate, start_building,
                            cancel_building)
from ..diplomacy import ensure_bilateral, post_player_message
from ..lifecycle import add_journal, next_id
from ..production import (catalog as production_catalog, resolve_recipe, create_order,
                          estimate_order, order_quote)
from .. import production as production_mod
from ..world import world
from .. import orders, initiatives, civic

NUMBER_WORDS = {
    "один": 1, "одну": 1, "одна": 1, "два": 2, "две": 2, "три": 3, "четыре": 4, "пять": 5,
    "шесть": 6, "семь": 7, "восемь": 8, "девять": 9, "десять": 10, "пару": 2, "несколько": 3,
}

ALLOWED_ACTION_KEYS = {"build", "budget", "produce", "diplomacy", "cancel_build", "campaign", "civic", "invite", "initiative", "none"}
ACTION_PRIORITIES = ("low", "normal", "high")
_PRIORITY_RANK = {"high": 0, "normal": 1, "low": 2}
_BUDGET_FIELDS = ("tax", "social", "health", "edu", "def", "infra", "science")
_BUDGET_LIMITS = {
    "tax": (10, 70), "social": (2, 35), "health": (0.5, 18), "edu": (0.5, 14),
    "def": (0.2, 12), "infra": (0.2, 12), "science": (0.1, 6),
}
_BUDGET_LABELS = {
    "tax": "налоги", "social": "социальные расходы", "health": "здравоохранение",
    "edu": "образование", "def": "оборону", "infra": "инфраструктуру", "science": "науку",
}
MAX_ACTIONS = 20
MAX_DRAFTS = 40

# Fields permitted in stored/request actions, per action kind.  Everything
# outside this allowlist is dropped during normalisation and rejected by state
# validation, so scripts/extra keys can never be persisted or executed.
ACTION_FIELDS: dict[str, set[str]] = {
    "build": {"building_type", "region", "count"},
    "budget": {"field", "value", "mode"},
    "produce": {"recipe", "model", "quantity"},
    "diplomacy": {"country", "message"},
    "campaign": {"order"},
    "civic": {"order"},
    "invite": {"country", "topic"},
    "initiative": {"topic", "category", "dilemma", "pilot"},
    "cancel_build": {"building_id", "query"},
    "none": {"reason"},
}

BUILD_SYNONYMS = [
    ("полупровод", "semiconductor_fab"), ("электронн", "electronics_factory"),
    ("автомобильн", "auto_factory"), ("военн", "military_factory"), ("металлург", "steel_plant"),
    ("машиностро", "machine_plant"), ("химич", "chemical_plant"), ("нефтеперераб", "refinery"),
    ("текстильн", "textile_factory"), ("пищев", "food_plant"), ("судостро", "shipyard"),
    ("гражданск", "civil_factory"),
    ("атомн", "nuclear_plant"), ("гидроэлектро", "hydro_plant"), ("солнечн", "solar_plant"),
    ("ветрян", "wind_plant"), ("ветро", "wind_plant"), ("газов", "gas_plant"), ("электросет", "power_grid"),
    ("тепло", "thermal_plant"),
    ("поликлиник", "clinic"), ("больниц", "hospital"), ("университет", "university"),
    ("школ", "school"), ("научн", "science_center"), ("жил", "housing"), ("офисн", "office_center"),
    ("административн", "admin_building"), ("экстренн", "emergency"),
    ("автомагистрал", "highway"), ("железн", "railway"), ("мост", "bridge"), ("тоннел", "tunnel"),
    ("вокзал", "station"), ("аэропорт", "airport"), ("порт", "seaport"), ("логистич", "logistics"),
    ("дорог", "road"),
    ("нефтян", "oil_well"), ("скважин", "gas_well"), ("шахт", "mine"), ("карьер", "quarry"),
    ("лесозагот", "logging"), ("лесн", "logging"), ("сельск", "farm"), ("ферм", "farm"),
    ("танков", "military_factory"), ("оружейн", "military_factory"), ("военкомат", "admin_building"),
    ("завод", "civil_factory"), ("фабрик", "civil_factory"), ("электростанц", "thermal_plant"),
]

BUDGET_FIELDS = [
    ("образован", "edu"), ("школ", "edu"), ("наук", "science"), ("здравоохран", "health"),
    ("медицин", "health"), ("социальн", "social"), ("оборон", "def"), ("арми", "def"),
    ("инфраструктур", "infra"), ("налог", "tax"),
]

COUNTRY_ALIASES = {
    "сша": "US", "америк": "US", "великобритани": "GB", "британи": "GB", "англи": "GB",
    "германи": "DE", "франци": "FR", "кита": "CN", "росси": "RU", "япони": "JP", "инди": "IN",
    "турци": "TR", "польш": "PL", "украин": "UA", "итали": "IT", "испани": "ES", "канад": "CA",
    "бразили": "BR", "австрали": "AU", "коре": "KR", "иран": "IR", "израил": "IL", "египт": "EG",
    "саудовск": "SA", "казахстан": "KZ", "индонези": "ID", "мексик": "MX", "аргентин": "AR",
}


class _ActionError(Exception):
    def __init__(self, message: str, alternative: str = "", details: dict | None = None):
        super().__init__(message)
        self.alternative = alternative
        self.details = details or {}


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def _finite(v: Any, default: float | None = None) -> float | None:
    if isinstance(v, bool) or v is None:
        return default
    try:
        x = float(v)
    except Exception:
        return default
    return x if math.isfinite(x) else default


def _int_bounded(v: Any, lo: int, hi: int, default: int) -> int:
    if isinstance(v, bool):
        return default
    try:
        x = int(v)
    except Exception:
        return default
    return max(lo, min(hi, x))


def _str_bounded(v: Any, limit: int, default: str = "") -> str:
    if v is None:
        return default
    if isinstance(v, (dict, list, tuple, set)):
        return default
    return str(v).strip()[:limit]


def _lower_first(text: str) -> str:
    return text[:1].lower() + text[1:] if text else text


def parse_count(text: str) -> int:
    low = text.lower()
    m = re.search(r"(?<![\w-])(\d{1,16})\b", low)
    if m:
        return max(1, min(production_mod.MAX_ORDER_QUANTITY, int(m.group(1))))
    for w, n in NUMBER_WORDS.items():
        if re.search(r"\b" + w + r"\b", low):
            return n
    return 1


def find_building_type(text: str) -> str | None:
    low = text.lower()
    for stem, key in BUILD_SYNONYMS:
        if stem in low:
            return key
    # Exact type names from the catalog.
    for key, item in building_catalog().items():
        if item["name"].lower() in low:
            return key
    return None


def _word_parts(text: str) -> list[str]:
    return [w for w in re.split(r"[^0-9a-zа-яё]+", text.lower()) if w]


def find_region(state: dict, text: str) -> dict | None:
    low = text.lower()
    player = state["player"]
    regions = [r for r in state["regions"].values() if r["country"] == player]
    tokens = _word_parts(text)
    best = None
    best_score = None
    for r in regions:
        name = r["name"].lower()
        # Exact spelling wins outright.
        if name == low.strip():
            return r
        parts = _word_parts(name)
        if not parts:
            continue
        # Every word of the region name must match a word in the order (case endings allowed).
        if all(any(t[:4] == p[:4] or (len(p) >= 5 and p in t) for t in tokens) for p in parts):
            score = (len(parts), sum(len(p) for p in parts), len(name))
            if best_score is None or score > best_score:
                best, best_score = r, score
    if best:
        return best
    # Try by region id suffix.
    for r in regions:
        if r["id"].lower() in low:
            return r
    return None


def find_country(text: str, state: dict | None = None) -> str | None:
    low = text.lower()
    for stem, cc in COUNTRY_ALIASES.items():
        if stem in low:
            return cc
    best, best_len = None, 0
    sources = []
    if isinstance(state, dict):
        sources.append(state.get("countries") or {})
    sources.append(world.countries)
    for countries in sources:
        for cc, c in countries.items():
            name = str(c.get("name") or "").lower()
            stem = name[:5]
            if len(stem) >= 4 and stem in low and len(name) > best_len:
                best, best_len = cc, len(name)
    return best


def find_field(text: str) -> tuple[str, str] | None:
    low = text.lower()
    field = None
    for stem, f in BUDGET_FIELDS:
        if stem in low:
            field = f
            break
    if not field:
        return None
    mode = "delta"
    if any(w in low for w in ("установи", "сделай", "снизь до", "подними до", "увеличь до")):
        # If a target value with % is present, treat as set.
        if re.search(r"\d+(?:[.,]\d+)?\s*%", low):
            mode = "set"
    return field, mode


def parse_value(text: str) -> float | None:
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*%", text)
    if m:
        return float(m.group(1).replace(",", "."))
    m = re.search(r"на\s+(\d+(?:[.,]\d+)?)", text, re.I)
    if m:
        return float(m.group(1).replace(",", "."))
    m = re.search(r"(\d+(?:[.,]\d+)?)", text)
    if m:
        v = float(m.group(1).replace(",", "."))
        return v
    return None


def _split_clauses(text: str) -> list[str]:
    """Split compound orders into clauses; keep the longest list where every clause parses."""
    raw = [p.strip() for p in re.split(r"[\n;]+|(?<=\.)\s+(?=[А-ЯA-Z])", text) if p.strip()]
    if len(raw) == 1:
        # Conjunctions between imperative clauses: "постройте X и увеличьте Y".
        joined = re.split(
            r"(?:,\s*|\s+)и\s+(?=(?:изучи|исследуй|поддержи|введи|приглас|позов|запусти|пусти|напади|объяви|назначь|построй|постро|возвед|созда|открой|залож|увелич|уменьш|сократ|сниз|подним|установ|закаж|закажи|произвед|выпуст|начни|начните|отмен|заключ|предлож|напиш|свяжись|переговор))",
            text, flags=re.I,
        )
        if len(joined) > 1:
            raw = [p.strip(" ,") for p in joined if p.strip(" ,")]
    return raw


def rule_parse(state: dict, text: str) -> list[dict]:
    actions = []
    for part in _split_clauses(text) or [text.strip()]:
        act = _rule_one(state, part, part.lower())
        if act is None:
            act = {"action": "initiative", "topic": part[:500], "category": initiatives.category_for(part)}
        actions.append(act)
    return actions


def _rule_one(state: dict, part: str, lowp: str) -> dict | None:
    if re.search("студент", lowp) and re.search("проезд|транспорт", lowp):
        return {"action":"initiative", "topic":part, "category":"Транспорт"}
    normalized = orders.normalize(part)
    if civic.matches(state["countries"][state["player"]], normalized):
        return {"action": "civic", "order": normalized}
    if orders.PREFIX.match(normalized):
        return {"action": "campaign", "order": normalized}
    if re.search(r"\b(?:приглас\w*|позов\w*|позвать|зови|приглаш\w*|попить чай с)\b", lowp):
        cc = find_country(part, state) or ""
        return {"action": "invite", "country": cc if cc != state["player"] else "", "topic": part[:500]}
    # Diplomacy
    if any(w in lowp for w in ("переговор", "предлож", "напиши", "свяжись", "сообщи", "спроси")):
        cc = find_country(part, state)
        if cc and cc != state["player"]:
            msg = part
            m = (re.search(r"(?:текст|сообщение)\s*[:—-]\s*(.+)$", part, re.I)
                 or re.search(r"\bчто\s+(.+)$", part, re.I)
                 or re.search(r"[:—]\s*(.+)$", part))
            if m:
                msg = m.group(1).strip().strip("«»\"' ")
            if not msg:
                msg = part
            return {"action": "diplomacy", "country": cc, "message": msg}
    # Cancel construction
    if re.search(r"(отмен|останов|замороз).*стро[йи]", lowp):
        return {"action": "cancel_build", "query": part}
    # Budget
    field_mode = find_field(part)
    if field_mode and any(w in lowp for w in ("увелич", "уменьш", "сократ", "сниз", "подним", "установ", "расход", "налог", "финансир", "выдели")):
        field, mode = field_mode
        val = parse_value(part)
        if val is None:
            if "налог" in lowp:
                val = 2.0
            elif field == "def":
                val = 0.5
            else:
                val = 1.0
        if re.search(r"\bдо\s*\d", lowp):
            return {"action": "budget", "field": field, "value": val, "mode": "set"}
        if field == "tax":
            if any(w in lowp for w in ("сниз", "сократ", "уменьш")):
                mode = "delta"
                val = -abs(val)
            elif any(w in lowp for w in ("увелич", "подним", "повыс")):
                mode = "delta"
                val = abs(val)
        else:
            if any(w in lowp for w in ("сниз", "сократ", "уменьш")):
                mode = "delta"
                val = -abs(val)
            elif any(w in lowp for w in ("увелич", "подним", "повыс", "выдели", "добавь")):
                if mode != "set":
                    mode = "delta"
                    val = abs(val)
        return {"action": "budget", "field": field, "value": val, "mode": mode}
    # Buildings first: "постройте танковый завод" must build, not order tanks.
    btype = find_building_type(part)
    build_verbs = ("построй", "постро", "возвед", "созда", "открой", "залож", "строй", "постро")
    if btype and any(w in lowp for w in build_verbs):
        region = find_region(state, part)
        return {
            "action": "build",
            "building_type": btype,
            "region": region["id"] if region else "",
            "count": parse_count(part),
        }
    # Production
    if any(w in lowp for w in ("произвед", "закаж", "заказ", "выпуст", "построй")):
        recipe = None
        if any(w in lowp for w in ("танк",)):
            recipe = "tank"
        elif any(w in lowp for w in ("брон", "бмп", "бтр")):
            recipe = "apc"
        elif any(w in lowp for w in ("истребител", "самолёт", "самолет", "авиац")):
            recipe = "aircraft"
        elif any(w in lowp for w in ("вертолёт", "вертолет")):
            recipe = "helicopter"
        elif any(w in lowp for w in ("дрон", "бпла", "беспилотник")):
            recipe = "drone"
        elif any(w in lowp for w in ("ракет",)):
            recipe = "missile"
        elif any(w in lowp for w in ("корабл", "флот", "суд")):
            recipe = "ship"
        elif any(w in lowp for w in ("артиллер", "пво", "гаубиц")):
            recipe = "artillery"
        elif any(w in lowp for w in ("электроник", "микросхем")):
            recipe = "electronics"
        elif any(w in lowp for w in ("станк", "оборудован", "машин")):
            recipe = "machinery"
        elif any(w in lowp for w in ("медицин", "лекарств")):
            recipe = "medical"
        elif any(w in lowp for w in ("потребител", "товар")):
            recipe = "consumer"
        elif any(w in lowp for w in ("боеприпас", "патрон", "снаряд")):
            recipe = "ammo"
        elif any(w in lowp for w in ("пехот", "солдат", "дивиз")):
            recipe = "infantry"
        if recipe:
            return {"action": "produce", "recipe": recipe, "quantity": parse_count(part)}
    # Buildings
    btype = find_building_type(part)
    if btype and any(w in lowp for w in ("построй", "построить", "возвед", "создай", "открой", "залож", "постро", "строй")):
        region = find_region(state, part)
        return {
            "action": "build",
            "building_type": btype,
            "region": region["id"] if region else "",
            "count": parse_count(part),
        }
    # A bare building request with region (e.g. "три больницы в Баварии").
    if btype and find_region(state, part):
        region = find_region(state, part)
        return {"action": "build", "building_type": btype, "region": region["id"],
                "count": parse_count(part)}
    return None


# ---------------------------------------------------------------------------
# Normalisation / sanitising
# ---------------------------------------------------------------------------
def normalize_action(raw: Any, state: dict | None = None) -> dict | None:
    """Return a safe copy of one action containing only allowlisted fields."""
    if not isinstance(raw, dict):
        return None
    kind = _str_bounded(raw.get("action"), 30).lower()
    if kind not in ALLOWED_ACTION_KEYS:
        return None
    pr_raw = _str_bounded(raw.get("priority"), 20).lower()
    priority = pr_raw if pr_raw in ACTION_PRIORITIES else "normal"
    a: dict[str, Any] = {"action": kind, "priority": priority}
    if kind == "initiative":
        a["topic"] = _str_bounded(raw.get("topic"), 500)
        a["dilemma"] = _str_bounded(raw.get("dilemma"), 240)
        a["pilot"] = _str_bounded(raw.get("pilot"), 90)
        category = _str_bounded(raw.get("category"), 30)
        a["category"], a["dilemma"], a["pilot"] = initiatives.describe(
            a["topic"], category, a["dilemma"], a["pilot"])
    elif kind == "invite":
        a["topic"] = _str_bounded(raw.get("topic"), 500)
        a["country"] = _str_bounded(raw.get("country"), 12).upper()
    elif kind in ("campaign", "civic"):
        a["order"] = _str_bounded(raw.get("order"), 180)
    elif kind == "build":
        btype = _str_bounded(raw.get("building_type") if raw.get("building_type") is not None
                             else raw.get("buildingType"), 80)
        if state is not None and btype and btype not in building_catalog():
            btype = find_building_type(btype) or btype
        a["building_type"] = btype[:80]
        region_raw = raw.get("region")
        if region_raw is None:
            region_raw = raw.get("region_id") if raw.get("region_id") is not None else raw.get("regionName")
        region = ""
        if isinstance(region_raw, str) and region_raw.strip():
            region = region_raw.strip()[:120]
            if state is not None:
                if region in state.get("regions", {}):
                    pass
                else:
                    found = find_region(state, region)
                    if found:
                        region = found["id"]
        a["region"] = region
        a["count"] = _int_bounded(raw.get("count"), 1, 5, 1)
    elif kind == "budget":
        field = _str_bounded(raw.get("field"), 30).lower()
        a["field"] = field
        val = _finite(raw.get("value"), 0.0) or 0.0
        a["value"] = round(_clamp(val, -50.0, 50.0), 4)
        a["mode"] = "set" if _str_bounded(raw.get("mode"), 10).lower() == "set" else "delta"
    elif kind == "produce":
        recipe = _str_bounded(raw.get("recipe") if raw.get("recipe") is not None
                              else raw.get("category"), 80)
        model = _str_bounded(raw.get("model"), 80)
        if state is not None:
            try:
                recipe, model = resolve_recipe(state, state["player"], recipe, None, model or None)
            except Exception:
                pass
        a["recipe"] = recipe[:80]
        a["model"] = model[:80]
        a["quantity"] = _int_bounded(raw.get("quantity"), 1, production_mod.MAX_ORDER_QUANTITY, 1)
    elif kind == "diplomacy":
        country_raw = raw.get("country")
        cc = _str_bounded(country_raw, 80)
        if state is not None and cc:
            up = cc.upper()
            if up in state.get("countries", {}):
                cc = up
            else:
                found = find_country(cc, state)
                if found:
                    cc = found
        a["country"] = cc.upper()[:12] if cc else ""
        a["message"] = _str_bounded(raw.get("message"), 1500)
    elif kind == "cancel_build":
        a["building_id"] = _str_bounded(raw.get("building_id") if raw.get("building_id") is not None
                                        else raw.get("buildingId"), 80)
        a["query"] = _str_bounded(raw.get("query"), 300)
    elif kind == "none":
        a["reason"] = _str_bounded(raw.get("reason"), 300,
                                   "Уточните цель")
    return a


def sanitize_actions(raw_actions: Any, state: dict | None = None, *,
                     limit: int = MAX_ACTIONS, keep_invalid: bool = True) -> list[dict]:
    """Normalise an action list.  Invalid entries become explicit ``none`` errors."""
    if not isinstance(raw_actions, list):
        return []
    out: list[dict] = []
    for raw in raw_actions[:limit]:
        clean = normalize_action(raw, state)
        if clean is None:
            if not keep_invalid:
                continue
            clean = {"action": "none", "priority": "normal",
                     "reason": "Недопустимое или неизвестное действие"}
        out.append(clean)
    return out


def priority_sort(actions: list[dict]) -> list[tuple[int, dict]]:
    """Stable execution order: high priority first, original index preserved."""
    return sorted(enumerate(actions), key=lambda p: (_PRIORITY_RANK.get(p[1].get("priority", "normal"), 1), p[0]))


def _owned_tech(state: dict, cc: str) -> set[str]:
    try:
        from .. import technology
        return set(technology.owned_ids(state, cc))
    except Exception:
        return set()


def _missing_tech(state: dict, cc: str, requires: Any) -> list[str]:
    if not requires:
        return []
    owned = _owned_tech(state, cc)
    return [str(r) for r in requires if str(r) not in owned]


def _default_region(state: dict) -> dict | None:
    player = state["player"]
    regs = [r for r in state.get("regions", {}).values() if r.get("country") == player]
    if not regs:
        return None
    return max(regs, key=lambda r: float(r.get("population", 0.0) or 0.0))


def _resolve_build_region(state: dict, region_raw: str) -> dict | None:
    player = state["player"]
    if region_raw:
        region = state.get("regions", {}).get(region_raw)
        if region is None:
            region = find_region(state, region_raw)
        if region is None:
            raise _ActionError(f"Регион не найден: {region_raw}",
                               "Укажите регион своей страны, например из списка регионов в панели строительства.")
        if region.get("country") != player:
            raise _ActionError("Строить можно только на территории своей страны",
                               "Выберите регион своей страны.")
        return region
    region = _default_region(state)
    if region is None:
        raise _ActionError("У страны нет доступных регионов", "Сначала выберите страну с регионами.")
    return region


def _placement_points(state: dict, region_id: str, count: int,
                      reserved: set[tuple[float, float]] | None = None,
                      exclude_ids: set[str] | None = None) -> list[tuple[float, float]]:
    """Pick deterministic free points inside a region around its centroid."""
    region = state["regions"].get(region_id)
    if not region:
        return []
    z = world.zones[region["zone"]]
    original = region_id.rsplit("-",1)[0] if str(region["zone"]) in state.get("owner_changes", {}) else region["country"]
    lon, lat = z["centroid"]
    if world.zone_at(lon, lat, original) != z["i"]:
        ring = z["rings"][0] if z["rings"] else []
        if ring:
            lon, lat = ring[0][0], ring[0][1]
    occupied: list[tuple[float, float]] = []
    for b in state["buildings"]:
        if b.get("id") in (exclude_ids or set()):
            continue
        if b.get("status") in ("building", "active"):
            occupied.append((float(b["lon"]), float(b["lat"])))
    occupied.extend(reserved or set())
    pts: list[tuple[float, float]] = []
    offsets: list[tuple[float, float]] = [(0.0, 0.0), (0.18, 0.1), (-0.2, 0.12), (0.1, -0.2),
                                         (-0.12, -0.16), (0.3, 0.22), (-0.32, 0.2), (0.25, -0.3)]
    for k in range(1, 120):
        angle = k * 2.399963
        radius = 0.05 + 0.018 * k
        offsets.append((math.cos(angle) * radius, math.sin(angle) * radius))

    def free(cand: tuple[float, float]) -> bool:
        for x, y in occupied:
            if abs(cand[0] - x) < 0.045 and abs(cand[1] - y) < 0.045:
                return False
        return not any(abs(cand[0] - p[0]) < 0.045 and abs(cand[1] - p[1]) < 0.045 for p in pts)

    for dx, dy in offsets:
        if len(pts) >= count:
            break
        cand = (round(lon + dx, 4), round(lat + dy, 4))
        if world.zone_at(cand[0], cand[1], original) != z["i"]:
            cand = (round(lon + dx * 0.15, 4), round(lat + dy * 0.15, 4))
            if world.zone_at(cand[0], cand[1], original) != z["i"]:
                continue
        if not free(cand):
            continue
        pts.append(cand)
    while len(pts) < count:
        n = len(pts)
        cand = (round(lon + 0.035 * (n + 1), 4), round(lat + 0.025 * (n + 1), 4))
        for x, y in occupied:
            if abs(cand[0] - x) < 0.045 and abs(cand[1] - y) < 0.045:
                cand = (round(lon - 0.035 * (n + 1), 4), round(lat - 0.025 * (n + 1), 4))
                break
        if not any(abs(cand[0] - p[0]) < 0.045 and abs(cand[1] - p[1]) < 0.045 for p in pts):
            pts.append(cand)
    return pts


def _find_bilateral_chat(state: dict, cc: str) -> dict | None:
    player = state["player"]
    for chat in state.get("chats", []):
        parts = chat.get("participants") or []
        if len(parts) == 2 and set(parts) == {player, cc}:
            return chat
    return None


def _find_cancel_target(state: dict, action: dict, cancelled_ids: set[str] | None = None):
    player = state["player"]
    bid = _str_bounded(action.get("building_id"), 80)
    query = _str_bounded(action.get("query") or bid, 300).lower()
    cancelled = cancelled_ids or set()
    for b in state.get("buildings", []):
        if b.get("country") != player or b.get("status") != "building":
            continue
        if b.get("id") in cancelled:
            continue
        if (bid and b.get("id") == bid) or (query and query in str(b.get("name", "")).lower()):
            return b
    if bid:
        return None
    builds = [b for b in state.get("buildings", [])
              if b.get("country") == player and b.get("status") == "building"
              and b.get("id") not in cancelled]
    return builds[-1] if builds else None


def _cheapest_building(state: dict, player: str) -> dict | None:
    best = None
    for key, item in building_catalog().items():
        try:
            est = estimate(state, player, key, None)
            cost = float(est["cost"])
        except Exception:
            continue
        if best is None or cost < best[0]:
            best = (cost, key, item["name"])
    if not best:
        return None
    return {"type": best[1], "name": best[2], "cost": round(best[0], 3)}


# ---------------------------------------------------------------------------
# Preview (dry-run simulation, never mutates state)
# ---------------------------------------------------------------------------
def preview_actions(state: dict, actions: list[dict]) -> list[dict]:
    """Dry-run validation, costs, timelines, cumulative checks and alternatives."""
    clean = sanitize_actions(actions, state, limit=MAX_ACTIONS, keep_invalid=True)
    player = state["player"]
    cs = state["countries"][player]
    sandbox = bool(state.get("rules", {}).get("sandbox"))
    cash = float(cs.get("cash", 0.0) or 0.0)
    steel_res = (cs.get("resources") or {}).get("steel")
    steel_stock: float | None = float(steel_res.get("stock", 0.0) or 0.0) if isinstance(steel_res, dict) else None
    material_stock = {
        key: max(0.0, float(value.get("stock", 0.0) or 0.0))
        for key, value in (cs.get("resources") or {}).items() if isinstance(value, dict)
    }
    try:
        manpower_left = float(production_mod._manpower_available(state, cs))
    except Exception:
        manpower_left = float(cs.get("reservists") or 0.0)
    reserved_pts: set[tuple[float, float]] = set()
    cancelled_ids: set[str] = set()
    sim_budget: dict[str, float] = {}
    spent_before = 0.0
    ordered = priority_sort(clean)
    order_pos = {idx: pos for pos, (idx, _) in enumerate(ordered)}
    results: list[dict | None] = [None] * len(clean)

    def line(kind: str, a: dict) -> str:
        if kind == "build":
            return f"Строительство: {a.get('building_type') or 'объект'}"
        if kind == "produce":
            return f"Производство: {a.get('recipe') or 'заказ'}"
        if kind == "budget":
            return f"Бюджет: {a.get('field') or ''}"
        if kind == "diplomacy":
            return f"Дипломатия: {a.get('country') or ''}"
        if kind == "cancel_build":
            return "Отмена строительства"
        if kind == "none":
            return "Уточните цель"
        return kind

    campaign_state = None
    for orig_idx, a in ordered:
        kind = a.get("action")
        item: dict[str, Any] = {
            "index": orig_idx, "order": order_pos[orig_idx], "action": kind,
            "priority": a.get("priority", "normal"), "label": line(kind, a),
            "raw": copy.deepcopy(a), "status": "ok", "message": "", "details": {},
        }
        try:
            if kind in ("campaign", "civic", "invite", "initiative"):
                if campaign_state is None:
                    campaign_state = copy.deepcopy(state)
                item["label"] = {"campaign": "Штаб", "civic": "Управление", "invite": "Приглашение", "initiative": "Инициатива"}[kind]
                if kind == "civic":
                    campaign_state["countries"][player]["cash"] = cash
                    item["message"], item["details"] = civic.resolve(campaign_state, a["order"])
                elif kind == "campaign":
                    item["message"] = orders.resolve(campaign_state, a["order"], world)
                else:
                    item["message"], item["details"] = initiatives.submit(campaign_state, a)
            elif kind == "build":
                btype = a.get("building_type")
                cat = building_catalog()
                if not btype or btype not in cat:
                    examples = ", ".join(f"{v['name']} ({k})" for k, v in list(cat.items())[:4])
                    raise _ActionError(f"Неизвестный тип объекта: {btype or 'не указан'}",
                                       f"Доступные объекты: {examples} …")
                b_item = cat[btype]
                missing_tech = _missing_tech(state, player, b_item.get("requires"))
                if missing_tech:
                    raise _ActionError(
                        f"Недоступна технология для объекта «{b_item['name']}»: {', '.join(missing_tech)}",
                        "Сначала исследуйте технологию или выберите другой доступный объект.")
                region = _resolve_build_region(state, a.get("region") or "")
                assert region is not None
                count = _int_bounded(a.get("count"), 1, 5, 1)
                pts = _placement_points(state, region["id"], count, reserved_pts, cancelled_ids)
                est = estimate(state, player, btype, region["id"])
                steel_need_unit = float(est["steel_need"])
                price_t = float(est["steel_price_per_t"])
                unit_base = float(est["cost"])
                total_cost = 0.0
                materials_cost = 0.0
                steel_after = steel_stock
                steel_shortfall_total = 0.0
                for _ in range(count):
                    if steel_after is not None:
                        avail = max(0.0, steel_after)
                        short = max(0.0, steel_need_unit - avail)
                        steel_after = max(0.0, avail - steel_need_unit)
                    else:
                        short = 0.0
                    mc = short * price_t
                    materials_cost += mc
                    steel_shortfall_total += short
                    total_cost += unit_base + mc
                total_cost = round(total_cost, 3)
                materials_cost = round(materials_cost, 3)
                details = {
                    "building_type": btype, "region": region["id"], "region_name": region["name"],
                    "count": count, "cost": total_cost, "unit_cost": round(unit_base, 3),
                    "days": int(est["days"]), "points": pts,
                    "steel_need": round(steel_need_unit * count, 3),
                    "steel_shortfall": round(steel_shortfall_total, 3),
                    "materials_cost": materials_cost, "estimate": est,
                    "priority": a.get("priority", "normal"),
                }
                if not sandbox and cash + 1e-9 < total_cost:
                    deficit = total_cost - cash
                    avg_unit = total_cost / max(1, count)
                    affordable = int(cash // avg_unit) if avg_unit > 0 else count
                    cheapest = _cheapest_building(state, player)
                    if affordable >= 1:
                        alt = (f"Уменьшите количество до {min(count, affordable)} (доступно {cash:.2f} {cs.get('symbol','')}) "
                               f"или выберите более дешёвый объект" +
                               (f" — например, {cheapest['name']} ({cheapest['cost']:.2f})" if cheapest else "") + ".")
                    else:
                        alt = (f"Не хватает {deficit:.2f} {cs.get('symbol','')}. Выберите более дешёвый объект" +
                               (f" — например, {cheapest['name']} ({cheapest['cost']:.2f} {cs.get('symbol','')})" if cheapest else "") +
                               " или пополните казну.")
                    if spent_before > 1e-9:
                        alt += " Часть средств уже занята другими действиями приказа."
                    raise _ActionError(
                        f"Недостаточно средств: нужно {total_cost:.2f} {cs.get('symbol','')}, "
                        f"доступно {cash:.2f}", alt, details)
                # Commit simulation changes.
                if not sandbox:
                    cash -= total_cost
                    spent_before += total_cost
                steel_stock = steel_after
                reserved_pts.update(pts)
                item["details"] = details
                item["message"] = (f"{est['name']} × {count} · {region['name']} · "
                                   f"{total_cost:.2f} {cs.get('symbol','')} · {est['days']} дн.")
            elif kind == "budget":
                field = a.get("field")
                if field not in _BUDGET_FIELDS:
                    raise _ActionError(f"Неизвестная статья бюджета: {field or 'не указана'}",
                                       "Допустимые статьи: " + ", ".join(_BUDGET_FIELDS))
                cur = sim_budget.get(field)
                if cur is None:
                    cur = float(cs.get(field, 0.0) or 0.0) if field == "tax" else float(
                        (cs.get("spending") or {}).get(field, 0.0) or 0.0)
                mode = "set" if a.get("mode") == "set" else "delta"
                val = float(a.get("value", 0.0) or 0.0)
                requested = val if mode == "set" else cur + val
                lo, hi = _BUDGET_LIMITS[field]
                new = _clamp(requested, lo, hi)
                sim_budget[field] = new
                msg = f"{_BUDGET_LABELS[field]}: {cur:.2f}% → {new:.2f}%"
                if abs(new - requested) > 1e-6:
                    msg += f" (ограничено диапазоном {lo:g}–{hi:g}%)"
                item["details"] = {
                    "field": field, "field_label": _BUDGET_LABELS[field], "mode": mode,
                    "current": round(cur, 3), "new": round(new, 3), "delta": round(new - cur, 3),
                    "requested": round(requested, 3), "clamped": abs(new - requested) > 1e-6,
                }
                item["message"] = msg
            elif kind == "produce":
                recipe_raw = a.get("recipe") or ""
                try:
                    recipe, model = resolve_recipe(state, player, recipe_raw, None, a.get("model") or None)
                except Exception:
                    recipes = ", ".join(f"{v['name']} ({k})" for k, v in list(production_catalog()["items"].items())[:5])
                    raise _ActionError(f"Неизвестная продукция: {recipe_raw or 'не указана'}",
                                       f"Доступные рецепты: {recipes} …")
                p_item = production_catalog()["items"][recipe]
                missing_tech = _missing_tech(state, player, p_item.get("requires"))
                if missing_tech:
                    raise _ActionError(
                        f"Недоступна технология для производства «{p_item['name']}»: {', '.join(missing_tech)}",
                        "Сначала исследуйте технологию или выберите другой доступный рецепт.")
                qty = _int_bounded(a.get("quantity"), 1, production_mod.MAX_ORDER_QUANTITY, 1)
                est = estimate_order(state, player, recipe)
                quote = order_quote(state, player, recipe, qty)
                steel_need = float(quote["steel_need"])
                steel_price = float(quote.get("steel_price") or 0.0)
                if steel_stock is not None:
                    steel_avail = max(0.0, steel_stock)
                    steel_short = max(0.0, steel_need - steel_avail)
                    steel_after = max(0.0, steel_avail - steel_need)
                else:
                    steel_short = 0.0
                    steel_after = None
                import_cost = round(steel_short * steel_price, 3)
                materials_shortfall = {}
                material_import_cost = 0.0
                for key, need in quote["materials_need"].items():
                    available = material_stock.get(key, 0.0)
                    shortfall = max(0.0, float(need) - available)
                    material_stock[key] = max(0.0, available - float(need))
                    materials_shortfall[key] = round(shortfall, 5)
                    material_import_cost += shortfall * float(quote["materials"][key]["price"])
                material_import_cost = round(material_import_cost, 3)
                total_cost = round(float(quote["base_cost"]) + import_cost + material_import_cost, 3)
                manpower_need = float(quote["manpower_total"])
                details = {
                    "recipe": recipe, "model": model, "quantity": qty,
                    "cost": round(total_cost, 3), "days": int(quote["days"]),
                    "estimate": est, "steel_need": round(steel_need, 4),
                    "steel_shortfall": round(steel_short, 4),
                    "import_cost": import_cost,
                    "materials_need": quote["materials_need"],
                    "materials_shortfall": materials_shortfall,
                    "materials_import_cost": material_import_cost,
                    "manpower": round(manpower_need, 2), "priority": a.get("priority", "normal"),
                }
                if manpower_need > manpower_left + 1e-9:
                    per = float(p_item.get("manpower", 0) or 0)
                    max_by_mp = int(manpower_left // per) if per > 0 else 0
                    alt = (f"Уменьшите количество до {max(1, min(qty, max_by_mp))} "
                           f"(доступно личного состава: {manpower_left:.0f})" if max_by_mp >= 1 else
                           "Недостаточно личного состава: выберите менее людоедкий рецепт или подождите возврата резервистов.")
                    raise _ActionError(
                        f"Недостаточно личного состава: требуется {manpower_need:.0f}, "
                        f"доступно {manpower_left:.0f}", alt, details)
                if not sandbox and cash + 1e-9 < total_cost:
                    per_cost = total_cost / max(1, qty)
                    max_by_cash = int(cash // per_cost) if per_cost > 0 else 0
                    alt = (f"Уменьшите количество до {max(1, min(qty, max_by_cash))} "
                           f"(доступно {cash:.2f} {cs.get('symbol','')})." if max_by_cash >= 1 else
                           f"Не хватает {total_cost - cash:.2f} {cs.get('symbol','')}: выберите более дешёвый рецепт или пополните казну.")
                    if spent_before > 1e-9:
                        alt += " Часть средств уже занята другими действиями приказа."
                    raise _ActionError(
                        f"Недостаточно средств: нужно {total_cost:.2f} {cs.get('symbol','')}, "
                        f"доступно {cash:.2f}", alt, details)
                # Commit simulation changes.
                if not sandbox:
                    cash -= total_cost
                    spent_before += total_cost
                steel_stock = steel_after
                manpower_left -= manpower_need
                item["details"] = details
                item["message"] = (f"{p_item['name']} × {qty} · {total_cost:.2f} {cs.get('symbol','')} · "
                                   f"{quote['days']} дн.")
            elif kind == "diplomacy":
                cc = a.get("country")
                if not cc or cc not in state.get("countries", {}) or cc == player:
                    raise _ActionError("Страна-адресат не найдена или совпадает с вашей",
                                       "Укажите другое государство, например «Напишите Франции: предлагаю сотрудничество».")
                message = a.get("message") or "Предлагаю обсудить сотрудничество."
                chat = _find_bilateral_chat(state, cc)
                item["details"] = {
                    "country": cc, "country_name": state["countries"][cc]["name"],
                    "message": message, "chat_id": chat.get("id") if chat else None,
                    "will_create_chat": chat is None,
                }
                item["message"] = (f"Сообщение для {state['countries'][cc]['name']}: {message[:80]}"
                                   + ("" if chat else " (чат будет создан)"))
            elif kind == "cancel_build":
                target = _find_cancel_target(state, a, cancelled_ids)
                if not target:
                    raise _ActionError(
                        "Строящиеся объекты не найдены",
                        "Сейчас нет активных строек для отмены. Дождитесь начала строительства или выберите другой приказ.")
                spent_ratio = 1.0 - (int(target.get("days_left", 0)) / max(1, int(target.get("total_days", 1))))
                refund = round(float(target.get("cost", 0.0)) * 0.4 * max(0.0, 1.0 - spent_ratio * 0.7), 3)
                if not sandbox:
                    cash += refund
                cancelled_ids.add(target["id"])
                item["details"] = {
                    "building_id": target["id"], "name": target.get("name", ""),
                    "refund": refund, "region": target.get("region"),
                }
                item["message"] = f"Отмена строительства: {target.get('name', '')} · возврат {refund:.2f} {cs.get('symbol','')}"
            elif kind == "none":
                raise _ActionError(
                    a.get("reason") or "Уточните цель",
                    "Добавьте цель или уточните объект действия.")
            else:
                raise _ActionError("Неизвестное действие", "Допустимы строительство, бюджет, производство, дипломатия и отмена стройки.")
        except _ActionError as e:
            item["status"] = "error"
            item["message"] = str(e)
            if e.alternative:
                item["alternative"] = e.alternative
            if e.details:
                item["details"] = e.details
        except Exception as e:
            item["status"] = "error"
            item["message"] = str(e)
        results[orig_idx] = item
    return [r for r in results if r is not None]


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------
def execute_actions(state: dict, actions: list[dict]) -> list[dict]:
    """Execute validated actions in priority order.  Failures never abort other actions."""
    clean = sanitize_actions(actions, state, limit=MAX_ACTIONS, keep_invalid=True)
    player = state["player"]
    cs = state["countries"][player]
    sandbox = bool(state.get("rules", {}).get("sandbox"))
    reserved_pts: set[tuple[float, float]] = set()
    ordered = priority_sort(clean)
    results: list[dict | None] = [None] * len(clean)
    for order_pos, (orig_idx, a) in enumerate(ordered):
        kind = a.get("action")
        res: dict[str, Any] = {
            "index": orig_idx, "order": order_pos, "action": kind,
            "priority": a.get("priority", "normal"), "status": "ok",
            "message": "", "details": {},
        }
        try:
            if kind in ("initiative", "invite"):
                res["message"], res["details"] = initiatives.submit(state, a)
            elif kind == "civic":
                res["message"], res["details"] = civic.resolve(state, a["order"])
            elif kind == "campaign":
                res["message"] = orders.resolve(state, a["order"], world)
            elif kind == "build":
                btype = a.get("building_type")
                cat = building_catalog()
                if not btype or btype not in cat:
                    raise _ActionError(f"Неизвестный тип объекта: {btype or 'не указан'}",
                                       "Выберите объект из каталога строительства.")
                missing_tech = _missing_tech(state, player, cat[btype].get("requires"))
                if missing_tech:
                    raise _ActionError(
                        f"Недоступна технология для объекта «{cat[btype]['name']}»: {', '.join(missing_tech)}",
                        "Сначала исследуйте технологию или выберите другой объект.")
                region = _resolve_build_region(state, a.get("region") or "")
                assert region is not None
                count = _int_bounded(a.get("count"), 1, 5, 1)
                pts = _placement_points(state, region["id"], count, reserved_pts)
                built = []
                errors = []
                for (lon, lat) in pts:
                    try:
                        b = start_building(state, player, btype, lon, lat, region["id"])
                        built.append({"id": b["id"], "lon": b["lon"], "lat": b["lat"], "end_day": b["end_day"]})
                        reserved_pts.add((lon, lat))
                    except Exception as e:
                        errors.append(str(e))
                if not built:
                    raise _ActionError(errors[0] if errors else "Не удалось начать строительство",
                                       f"Проверьте свободные средства, сталь и свободное место в регионе {region['name']}, "
                                       "либо уменьшите количество объектов.")
                res["message"] = (f"Начато строительство: {cat[btype]['name']} × {len(built)} · "
                                  f"{region['name']} · {int(a.get('count', 1))} запланировано")
                if errors:
                    res["message"] += f" (не выполнено: {len(errors)})"
                res["details"] = {"built": built, "region": region["id"], "errors": errors}
            elif kind == "budget":
                field = a.get("field")
                if field not in _BUDGET_FIELDS:
                    raise _ActionError(f"Неизвестная статья бюджета: {field or 'не указана'}",
                                       "Допустимые статьи: " + ", ".join(_BUDGET_FIELDS))
                mode = "set" if a.get("mode") == "set" else "delta"
                val = float(a.get("value", 0.0) or 0.0)
                if field == "tax":
                    cur = float(cs["tax"])
                else:
                    cur = float((cs.get("spending") or {}).get(field, 0.0))
                new = _clamp(val if mode == "set" else cur + val, *_BUDGET_LIMITS[field])
                if field == "tax":
                    cs["tax"] = round(new, 2)
                else:
                    cs.setdefault("spending", {})[field] = round(new, 2)
                add_journal(state, f"Бюджет: {field} {cur:.2f}% → {new:.2f}% (приказ игрока)")
                res["message"] = f"Бюджет изменён: {_BUDGET_LABELS[field]} {cur:.2f}% → {new:.2f}%"
                res["details"] = {"field": field, "old": cur, "new": new, "delta": new - cur}
            elif kind == "produce":
                recipe, model = resolve_recipe(state, player, a.get("recipe"), None, a.get("model") or None)
                p_item = production_catalog()["items"][recipe]
                missing_tech = _missing_tech(state, player, p_item.get("requires"))
                if missing_tech:
                    raise _ActionError(
                        f"Недоступна технология для производства «{p_item['name']}»: {', '.join(missing_tech)}",
                        "Сначала исследуйте технологию или выберите другой рецепт.")
                qty = _int_bounded(a.get("quantity"), 1, production_mod.MAX_ORDER_QUANTITY, 1)
                order = create_order(state, player, recipe, model, qty)
                res["message"] = f"Заказ принят: {order['name']} × {qty} · {order['total_days']} дн."
                res["details"] = {"order_id": order["id"], "end_day": order["end_day"],
                                  "quantity": qty, "cost": order.get("cost")}
            elif kind == "diplomacy":
                cc = a.get("country")
                if not cc or cc not in state.get("countries", {}) or cc == player:
                    raise _ActionError("Страна-адресат не найдена или совпадает с вашей",
                                       "Укажите другое государство.")
                chat = ensure_bilateral(state, cc)
                msg = post_player_message(state, chat["id"], a.get("message") or "Предлагаю обсудить сотрудничество.")
                res["message"] = f"Сообщение отправлено: {state['countries'][cc]['name']}"
                res["details"] = {"chat_id": chat["id"], "message_id": msg["id"], "country": cc}
            elif kind == "cancel_build":
                target = _find_cancel_target(state, a)
                if not target:
                    raise _ActionError("Строящиеся объекты не найдены",
                                       "Сейчас нет активных строек для отмены.")
                cancel_building(state, target["id"])
                res["message"] = f"Строительство отменено: {target['name']}"
                res["details"] = {"building_id": target["id"]}
            elif kind == "none":
                raise _ActionError(a.get("reason") or "Уточните цель",
                                   "Уточните приказ или отредактируйте действие.")
            else:
                raise _ActionError("Неизвестное действие", "Недопустимое действие.")
        except _ActionError as e:
            res["status"] = "error"
            res["message"] = str(e)
            if e.alternative:
                res["alternative"] = e.alternative
        except Exception as e:
            res["status"] = "error"
            res["message"] = str(e)
            try:
                pv = preview_actions(state, [a])
                if pv and pv[0].get("alternative"):
                    res["alternative"] = pv[0]["alternative"]
            except Exception:
                pass
        results[orig_idx] = res
    return [r for r in results if r is not None]


# ---------------------------------------------------------------------------
# Ideas / refinement / explanation / split / clarification
# ---------------------------------------------------------------------------
def format_actions(state: dict, actions: list[dict]) -> str:
    """Canonical imperative Russian text for structured actions."""
    cleaned = sanitize_actions(actions, state, limit=MAX_ACTIONS, keep_invalid=False)
    parts: list[str] = []
    for a in cleaned:
        kind = a.get("action")
        if kind in ("initiative", "invite", "campaign", "civic"):
            parts.append(a.get("order") or a.get("topic", ""))
        elif kind == "build":
            name = building_catalog().get(a.get("building_type"), {}).get("name", a.get("building_type") or "объект")
            region = state.get("regions", {}).get(a.get("region") or "")
            reg = f" в регионе «{region['name']}»" if region else ""
            cnt = int(a.get("count", 1))
            if cnt > 1:
                parts.append(f"Постройте объект «{name}» × {cnt}{reg}")
            else:
                parts.append(f"Постройте объект «{name}»{reg}")
        elif kind == "budget":
            field = a.get("field")
            label = _BUDGET_LABELS.get(field, field or "статью")
            val = float(a.get("value", 0.0))
            if a.get("mode") == "set":
                if field == "tax":
                    parts.append(f"Установите налоги на {val:g}%")
                else:
                    parts.append(f"Установите расходы на {label} на {val:g}%")
            elif val < 0:
                parts.append(f"Снизьте расходы на {label} на {abs(val):g}%")
            else:
                parts.append(f"Увеличьте расходы на {label} на {val:g}%")
        elif kind == "produce":
            item = production_catalog()["items"].get(a.get("recipe"), {})
            name = item.get("name", a.get("recipe") or "продукция")
            qty = int(a.get("quantity", 1))
            parts.append(f"Закажите «{name}» × {qty}")
        elif kind == "diplomacy":
            cc = a.get("country")
            name = state.get("countries", {}).get(cc, {}).get("name", cc or "стране")
            msg = a.get("message") or "предлагаю сотрудничество"
            parts.append(f"Напишите {name}: {msg}")
        elif kind == "cancel_build":
            parts.append("Отмените последнюю стройку")
        elif kind == "none":
            continue
    text = " и ".join(p for p in parts if p)
    return (text[:1].upper() + text[1:]) if text else ""


def refine_order_rules(state: dict, text: str) -> dict:
    """Rule-based wording improvement (no state mutation)."""
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    clean = re.sub(r"\s+([,.;:!?])", r"\1", clean)
    if not clean:
        return {"text": "", "changed": False, "parser": "rules", "actions": []}
    actions = sanitize_actions(rule_parse(state, clean), state, keep_invalid=False)
    meaningful = [a for a in actions if a.get("action") != "none"]
    if meaningful:
        canonical = format_actions(state, meaningful)
        if canonical:
            return {"text": canonical, "changed": canonical != str(text).strip(),
                    "parser": "rules", "actions": meaningful}
    improved = clean[:1].upper() + clean[1:]
    return {"text": improved, "changed": improved != str(text).strip(),
            "parser": "rules", "actions": []}


def clarify_actions(state: dict, text: str, actions: list[dict], preview: list[dict],
                    parser: str = "rules", ai_note: str | None = None) -> dict:
    """Return a clarification request for ambiguous orders (and optional options)."""
    notes: list[str] = []
    options: list[str] = []
    clean = sanitize_actions(actions, state, keep_invalid=True)
    meaningful = [a for a in clean if a.get("action") != "none"]
    if ai_note:
        notes.append(str(ai_note)[:300])
    first_region = _default_region(state)
    region_name = first_region["name"] if first_region else "регионе"
    if not meaningful:
        notes.append("Какого результата вы хотите добиться?")
    else:
        for i, a in enumerate(clean):
            if a.get("action") == "build" and not a.get("region"):
                pv = next((p for p in preview if p.get("index") == i), None)
                chosen = (pv or {}).get("details", {}).get("region_name") or region_name
                notes.append(
                    f"Регион для действия {i + 1} не указан — по умолчанию выбран «{chosen}». "
                    "Уточните регион или отредактируйте действие.")
                regs = [r["name"] for r in state.get("regions", {}).values()
                        if r.get("country") == state["player"]][:5]
                if not options and regs:
                    options = regs
            elif a.get("action") == "diplomacy" and not a.get("message"):
                notes.append(
                    f"Текст сообщения для {state.get('countries', {}).get(a.get('country'), {}).get('name', a.get('country'))} "
                    "не указан — будет отправлено предложение о сотрудничестве. Уточните формулировку.")
    return {"clarification": " ".join(notes) if notes else None,
            "clarification_options": options}


def rule_ideas(state: dict, limit: int = 6) -> list[dict]:
    """Deterministic, engine-valid suggestions for the player's country."""
    limit = _int_bounded(limit, 1, 10, 6)
    player = state["player"]
    cs = state["countries"][player]
    sym = cs.get("symbol", "")
    ideas: list[dict] = []

    def add(text: str, reason: str, category: str) -> None:
        if text and all(i["text"] != text for i in ideas):
            ideas.append({"text": text, "reason": reason, "category": category})

    region = _default_region(state)
    reg_name = region["name"] if region else "столичном регионе"
    reg_phrase = f"в регионе «{region['name']}»" if region else "в столичном регионе"
    cash = float(cs.get("cash", 0.0) or 0.0)
    cat = building_catalog()
    for key, item in cat.items():
        if key in ("hospital", "school", "power_grid", "road", "housing", "university"):
            try:
                est = estimate(state, player, key, region["id"] if region else None)
            except Exception:
                continue
            if float(est["cost"]) <= max(0.01, cash * 0.9) and not _missing_tech(state, player, item.get("requires")):
                add(f"Постройте объект «{item['name']}» {reg_phrase}",
                    f"Стоимость {est['cost']:.2f} {sym}, срок {est['days']} дн.: {item.get('desc', '')}",
                    "build")
                break
    if not any(i["category"] == "build" for i in ideas):
        cheapest = _cheapest_building(state, player)
        if cheapest:
            add(f"Постройте объект «{cheapest['name']}» {reg_phrase}",
                f"Самый доступный объект: {cheapest['cost']:.2f} {sym}.", "build")

    try:
        from ..economy import daily_budget
        bud = daily_budget(state, cs)
        balance = float(bud.get("balance", 0.0)) * 365
    except Exception:
        balance = 0.0
    if balance < -0.05:
        add("Снизьте расходы на социальную сферу на 0.5%",
            f"Годовой баланс отрицательный ({balance:+.1f} {sym}): сокращение расходов уменьшит рост долга.",
            "budget")
        add("Увеличьте налоги на 1%", f"Дополнительные доходы помогут закрыть дефицит ({balance:+.1f} {sym}/год).",
            "budget")
    else:
        add("Увеличьте расходы на образование на 0.5%",
            "Инвестиции в образование постепенно повышают человеческий капитал и науку.", "budget")
        add("Увеличьте расходы на науку на 0.5%",
            "Наука ускоряет исследования и технологические бонусы экономики.", "budget")

    try:
        free = production_mod.free_lines(state, player)
    except Exception:
        free = 0
    if free > 0:
        p_cat = production_catalog()["items"]
        for rec_key, phrase in (("tank", "Закажите 2 танка"), ("infantry", "Закажите 4 пехотные группы"),
                                ("medical", "Закажите 2 медицинские партии")):
            if rec_key not in p_cat:
                continue
            try:
                q = order_quote(state, player, rec_key, parse_count(phrase))
            except Exception:
                continue
            if float(q["total_cost"]) <= max(0.01, cash * 0.9):
                add(phrase, f"Свободных линий: {free}; партия стоит {q['total_cost']:.2f} {sym}, срок {q['days']} дн.",
                    "produce")
                break
    else:
        add(f"Постройте объект «Военный завод» {reg_phrase}",
            "Все производственные линии заняты: новый завод добавит две линии.", "produce")

    try:
        rels = cs.get("relations") or {}
        others = [(cc, float(v)) for cc, v in rels.items() if cc != player and cc in state["countries"]]
        others.sort(key=lambda x: (-x[1], x[0]))
        if others:
            cc, rel = others[0]
            cname = state["countries"][cc]["name"]
            add(f"Напишите {cname}: предлагаю торговое соглашение",
                f"Наиболее тёплые отношения ({rel:.0f}/100): торговля может усилить экономику.", "diplomacy")
    except Exception:
        pass

    if any(b.get("country") == player and b.get("status") == "building" for b in state.get("buildings", [])):
        add("Отмените последнюю стройку",
            "Отмена освободит часть уже потраченных средств (частичный возврат).", "cancel")

    return ideas[:limit]


def explain_actions(state: dict, actions: list[dict]) -> dict:
    """Explain consequences, total cost and timelines for a list of actions."""
    preview = preview_actions(state, actions)
    player = state["player"]
    cs = state["countries"][player]
    sym = cs.get("symbol", "")
    items: list[dict] = []
    lines: list[str] = []
    warnings: list[str] = []
    total_cost = 0.0
    max_days = 0
    feasible = True
    for p in sorted(preview, key=lambda x: int(x.get("order", 0))):
        a = p.get("raw") or {}
        d = p.get("details") or {}
        kind = p.get("action")
        cost = float(d.get("cost") or 0.0)
        days = int(d.get("days") or 0)
        total_cost += cost
        max_days = max(max_days, days)
        effects_txt = ""
        if kind == "build":
            eff = (d.get("estimate") or {}).get("effects") or {}
            if eff:
                effects_txt = ", ".join(f"{k}: {v:+g}" if isinstance(v, (int, float)) else f"{k}: {v}"
                                        for k, v in eff.items())
        summary = p.get("message", "")
        consequence = ""
        if p.get("status") == "ok":
            if kind == "build":
                consequence = (f"Будет начато строительство: {d.get('count', 1)} × {d.get('estimate', {}).get('name', '')} "
                               f"в {d.get('region_name', '')}; срок {days} дн., стоимость {cost:.2f} {sym}"
                               + (f"; эффекты: {effects_txt}" if effects_txt else "") + ".")
            elif kind == "budget":
                consequence = (f"Статья «{d.get('field_label', d.get('field'))}» изменится "
                               f"с {d.get('current', 0):.2f}% до {d.get('new', 0):.2f}% "
                               f"({d.get('delta', 0):+.2f} п.п.). Это повлияет на ежедневный бюджет.")
            elif kind == "produce":
                consequence = (f"Заказ «{d.get('estimate', {}).get('name', '')}» × {d.get('quantity', 1)} "
                               f"стоимостью {cost:.2f} {sym}, срок {days} дн., личный состав {d.get('manpower', 0):.0f}. "
                               "Заказ займёт одну производственную линию.")
            elif kind == "diplomacy":
                consequence = (f"Сообщение стране {d.get('country_name', d.get('country'))}: "
                               f"«{str(d.get('message', ''))[:120]}». "
                               + ("Чат будет создан." if d.get("will_create_chat") else "Сообщение появится в существующем чате."))
            elif kind == "cancel_build":
                consequence = (f"Стройка «{d.get('name', '')}» будет отменена, "
                               f"возврат {d.get('refund', 0):.2f} {sym}.")
            else:
                consequence = summary
        else:
            feasible = False
            consequence = f"Действие невозможно: {summary}"
            if p.get("alternative"):
                consequence += f" Вариант: {p['alternative']}"
                warnings.append(p["alternative"])
            else:
                warnings.append(summary)
        items.append({
            "index": p.get("index"), "order": p.get("order"), "action": kind,
            "status": p.get("status"), "priority": p.get("priority", "normal"),
            "cost": round(cost, 2), "days": days, "message": summary,
            "alternative": p.get("alternative"), "consequence": consequence,
        })
        if consequence:
            lines.append(consequence)
    summary = (f"Действий: {len(items)}, готово: {sum(1 for i in items if i['status'] == 'ok')}, "
               f"общая стоимость: {total_cost:.2f} {sym}, максимальный срок: {max_days} дн.")
    if warnings:
        summary += " Есть замечания: " + " ".join(warnings[:3])
    return {
        "feasible": feasible, "items": items, "total_cost": round(total_cost, 2),
        "total_days": max_days, "warnings": warnings, "summary": summary,
        "explanation": " ".join([summary, *lines])[:4000],
    }


def split_actions(state: dict, actions: list[dict]) -> dict:
    """Split compound/sized actions into elementary independent actions."""
    clean = sanitize_actions(actions, state, keep_invalid=True)
    out: list[dict] = []
    truncated = False
    for a in clean:
        kind = a.get("action")
        if kind == "build" and int(a.get("count", 1)) > 1:
            pieces = [{**a, "count": 1} for _ in range(int(a["count"]))]
        elif kind == "produce" and int(a.get("quantity", 1)) > 1:
            pieces = [{**a, "quantity": 1} for _ in range(int(a["quantity"]))]
        else:
            pieces = [copy.deepcopy(a)]
        for piece in pieces:
            if len(out) >= MAX_ACTIONS:
                truncated = True
                break
            out.append(piece)
    return {"actions": out, "split": len(out) != len(clean), "truncated": truncated}


def list_action_capabilities(state: dict) -> dict:
    player = state["player"]
    return {
        "buildings": [{"type": k, "name": v["name"], "category": v["category"],
                       "cost": estimate(state, player, k)["cost"],
                       "days": estimate(state, player, k)["days"]} for k, v in building_catalog().items()],
        "recipes": [{"recipe": k, **v} for k, v in production_catalog()["items"].items()],
        "player_country": player,
        "priorities": list(ACTION_PRIORITIES),
    }


# ---------------------------------------------------------------------------
# Drafts stored in GameState
# ---------------------------------------------------------------------------
def list_drafts(state: dict) -> list[dict]:
    return copy.deepcopy(state.get("action_drafts") or [])


def save_draft(state: dict, payload: Any) -> dict:
    """Create or update a draft order inside GameState (caller commits)."""
    if not isinstance(payload, dict):
        raise ValueError("Черновик: ожидается объект")
    drafts = state.setdefault("action_drafts", [])
    if not isinstance(drafts, list):
        drafts = []
        state["action_drafts"] = drafts
    draft_id = _str_bounded(payload.get("id"), 80)
    existing = None
    if draft_id:
        existing = next((d for d in drafts if isinstance(d, dict) and d.get("id") == draft_id), None)
        if existing is None:
            raise ValueError("Черновик не найден")
    text = _str_bounded(payload.get("text"), 1500)
    raw_actions = payload.get("actions")
    if raw_actions is not None and not isinstance(raw_actions, list):
        raise ValueError("actions черновика: ожидается список")
    if isinstance(raw_actions, list) and len(raw_actions) > MAX_ACTIONS:
        raise ValueError(f"Слишком много действий в черновике (максимум {MAX_ACTIONS})")
    actions = sanitize_actions(raw_actions or [], state, limit=MAX_ACTIONS, keep_invalid=False)
    if not text and not actions:
        raise ValueError("Черновик пуст: добавьте текст приказа или действия")
    title = _str_bounded(payload.get("title"), 120)
    if not title and existing is not None:
        title = _str_bounded(existing.get("title"), 120)
    if not title:
        title = (text[:80] if text else format_actions(state, actions)[:80]) or "Черновик приказа"
    day = int(state.get("day", 0))
    if existing is None:
        if len(drafts) >= MAX_DRAFTS:
            raise ValueError(f"Достигнут лимит черновиков ({MAX_DRAFTS}) — удалите ненужные")
        draft = {
            "id": next_id(state, "d"),
            "title": title,
            "text": text,
            "actions": actions,
            "day": day,
            "created_day": day,
            "updated_day": day,
        }
        drafts.append(draft)
        return copy.deepcopy(draft)
    existing["title"] = title
    existing["text"] = text
    existing["actions"] = actions
    existing["day"] = day
    existing["updated_day"] = day
    existing.setdefault("created_day", day)
    return copy.deepcopy(existing)


def delete_draft(state: dict, draft_id: str) -> dict:
    did = _str_bounded(draft_id, 80)
    drafts = state.get("action_drafts")
    if not isinstance(drafts, list):
        raise ValueError("Черновик не найден")
    idx = next((i for i, d in enumerate(drafts) if isinstance(d, dict) and d.get("id") == did), -1)
    if idx < 0:
        raise ValueError("Черновик не найден")
    removed = drafts.pop(idx)
    return {"id": removed.get("id"), "title": removed.get("title")}
