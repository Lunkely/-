"""User scenario editor backend: open JSON format, strict validation and safe apply.

A custom scenario is stored as documented JSON and applied on top of a base built-in
world. All mutations happen through the authoritative game state.
"""
from __future__ import annotations

import copy
import json
import math
import re
import time
from datetime import date, timedelta
from typing import Any

from . import construction, technology
from .config import DIFFICULTY
from .lifecycle import add_journal, add_news, capital_coords, date_at, date_str, next_id
from .world import WorldData, build_new_state, country_color, flag_from_cc, make_initial_resources
from .validation import SCRIPTED_EVENT_EFFECTS as EVENT_EFFECTS

FORMAT = "meridian-scenario"
VERSION = 1
BUILTIN_IDS = ("world2026", "world2024", "world2027")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,47}$")
CC_RE = re.compile(r"^[A-Z]{2,6}$")
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
DEFAULT_SPENDING = {"social": 18.0, "health": 6.0, "edu": 4.5, "def": 2.0, "infra": 3.0, "science": 1.2}

ALLOWED_RULES = {
    "nuclear_crisis": (bool, None, None),
    "historical": (bool, None, None),
    "aggression": (float, 0.0, 1.0),
    "events": (float, 0.0, 3.0),
    "crises": (float, 0.0, 3.0),
    "sim_speed": (float, 0.5, 2.0),
    "economy_realism": (float, 0.0, 1.0),
    "alternate_history": (bool, None, None),
    "sandbox": (bool, None, None),
}

COUNTRY_NUMERIC = {
    "population": (1000.0, 3_000_000_000.0),
    "gdp_usd": (0.1, 500_000.0),
    "tax": (0.0, 95.0),
    "stability": (0.0, 100.0),
    "gov_support": (0.0, 100.0),
    "life": (25.0, 100.0),
    "unemployment": (0.0, 70.0),
    "inflation": (-20.0, 500.0),
    "debt_pct": (0.0, 500.0),
    "fx": (0.01, 100_000.0),
    "cash": (-1_000_000.0, 1_000_000.0),
    "debt": (0.0, 10_000_000.0),
    "difficulty": (0.0, 1.0),
}

COUNTRY_STRINGS = ("name", "capital", "flag", "color", "currency", "symbol", "regime",
                   "leader", "gov_leader", "government", "religions", "industries", "note", "continent")

def builtin_meta() -> list[dict]:
    return [
        {"id": "world2026", "name": "Современный мир 2026", "start_date": "2026-01-01",
         "description": "Базовый сценарий. Свежие доступные оценки; год источника указан в досье.",
         "base": "world2026", "custom": False},
        {"id": "world2027", "name": "Мир 2027 · прогноз", "start_date": "2027-01-01",
         "description": "Прогнозы МВФ, где доступны. Региональные показатели, запасы и казна моделируются.",
         "base": "world2027", "custom": False},
        {"id": "world2024", "name": "Мир 2024 (совместимость v0.11)", "start_date": "2024-06-01",
         "description": "Классический сценарий для совместимости со старыми сохранениями.",
         "base": "world2024", "custom": False},
    ]


def _custom_store(storage) -> dict[str, dict]:
    data = storage.get_kv("custom_scenarios", {})
    return data if isinstance(data, dict) else {}


def set_custom_store(storage, data: dict[str, dict]) -> None:
    storage.set_kv("custom_scenarios", data)


def list_custom(storage) -> list[dict]:
    out = []
    for sid, sc in _custom_store(storage).items():
        out.append({
            "id": sid, "name": sc.get("name", sid), "description": sc.get("description", ""),
            "start_date": sc.get("start_date", "2026-01-01"), "player": sc.get("player", "DE"),
            "base": sc.get("base", "world2026"), "custom": True,
            "updated_at": sc.get("updated_at"),
            "countries_count": len(sc.get("countries") or {}),
            "events_count": len(sc.get("events") or []),
        })
    out.sort(key=lambda r: str(r.get("name", "")).lower())
    return out


def get_custom(storage, sid: str) -> dict | None:
    sc = _custom_store(storage).get(sid)
    return copy.deepcopy(sc) if isinstance(sc, dict) else None


def save_custom(storage, scenario: dict) -> dict:
    data = _custom_store(storage)
    sc = copy.deepcopy(scenario)
    sc["updated_at"] = int(time.time() * 1000)
    data[sc["id"]] = sc
    set_custom_store(storage, data)
    return sc


def delete_custom(storage, sid: str) -> bool:
    data = _custom_store(storage)
    if sid in data:
        del data[sid]
        set_custom_store(storage, data)
        return True
    return False


def all_scenarios(storage) -> list[dict]:
    rows = builtin_meta()
    rows += list_custom(storage)
    return rows


def _region_ids(world: WorldData) -> set[str]:
    out: set[str] = set()
    for cc, zones in world.zones_by_cc.items():
        for zi in zones:
            out.add(f"{cc}-{zi}")
    return out


def _num(val: Any, lo: float, hi: float) -> float | None:
    if isinstance(val, bool):
        return None
    try:
        x = float(val)
    except Exception:
        return None
    if x != x or x < lo or x > hi:
        return None
    return x


def _clean_str(val: Any, maxlen: int) -> str | None:
    if not isinstance(val, str):
        return None
    s = val.strip()
    if not s or len(s) > maxlen:
        return None
    return s


def validate_scenario(raw: Any, world: WorldData) -> tuple[dict, list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    norm: dict[str, Any] = {
        "format": FORMAT, "version": VERSION, "id": "", "name": "", "description": "",
        "base": "world2026", "start_date": "2026-01-01", "player": "", "difficulty": "normal",
        "rules": {}, "lore": "", "countries": {}, "regions": {}, "organizations": [],
        "relations": [], "buildings": [], "events": [], "technologies": {},
    }
    if not isinstance(raw, dict):
        return norm, ["Сценарий должен быть JSON-объектом"], warnings
    data = copy.deepcopy(raw)
    data.pop("_documentation", None)
    if data.get("format") not in (None, FORMAT):
        errors.append(f"Неизвестный формат: ожидается «{FORMAT}»")
    if data.get("version") not in (None, VERSION):
        errors.append(f"Неподдерживаемая версия формата: {data.get('version')}")

    sid = data.get("id")
    if not isinstance(sid, str) or not SLUG_RE.match(sid.strip().lower()):
        errors.append("id: латиница, цифры, дефис; 2–48 символов (например my-world)")
        sid = ""
    else:
        sid = sid.strip().lower()
    if sid in BUILTIN_IDS:
        errors.append(f"id «{sid}» зарезервирован для встроенного сценария")
    norm["id"] = sid
    name = _clean_str(data.get("name"), 120)
    if not name:
        errors.append("name: укажите название сценария (до 120 символов)")
    norm["name"] = name or ""
    desc = data.get("description", "")
    if not isinstance(desc, str) or len(desc) > 4000:
        errors.append("description: строка до 4000 символов")
    else:
        norm["description"] = desc.strip()
    base = data.get("base", "world2026")
    if base not in BUILTIN_IDS:
        errors.append("base: допускаются только world2026 или world2024")
        base = "world2026"
    norm["base"] = base
    start_iso = data.get("start_date", "2026-01-01")
    start_d: date | None = None
    try:
        if not isinstance(start_iso, str):
            raise ValueError
        start_d = date.fromisoformat(start_iso[:10])
        if start_d < date(1900, 1, 1) or start_d > date(2100, 12, 31):
            raise ValueError
        norm["start_date"] = start_d.isoformat()
    except Exception:
        errors.append("start_date: дата в формате ГГГГ-ММ-ДД в диапазоне 1900–2100")
        start_d = date(2026, 1, 1)
    diff = data.get("difficulty", "normal")
    if diff not in DIFFICULTY:
        errors.append("difficulty: " + ", ".join(DIFFICULTY))
    else:
        norm["difficulty"] = diff
    lore = data.get("lore") or data.get("history") or ""
    if not isinstance(lore, str) or len(lore) > 10000:
        errors.append("lore: историческая предыстория — строка до 10000 символов")
    else:
        norm["lore"] = lore.strip()

    # Rules.
    rules = data.get("rules") or {}
    if not isinstance(rules, dict):
        errors.append("rules: должен быть объектом")
        rules = {}
    for k, v in rules.items():
        if k not in ALLOWED_RULES:
            warnings.append(f"rules.{k}: неизвестное правило проигнорировано")
            continue
        typ, lo, hi = ALLOWED_RULES[k]
        if typ is bool:
            if isinstance(v, bool):
                norm["rules"][k] = v
            else:
                errors.append(f"rules.{k}: ожидается true/false")
        else:
            x = _num(v, lo, hi)
            if x is None:
                errors.append(f"rules.{k}: число от {lo} до {hi}")
            else:
                norm["rules"][k] = x

    # Countries.
    raw_countries = data.get("countries") or {}
    if not isinstance(raw_countries, dict):
        errors.append("countries: должен быть объектом вида {«CC»: {...}}")
        raw_countries = {}
    patches: dict[str, dict] = {}
    for raw_cc, patch in raw_countries.items():
        cc = str(raw_cc).strip().upper()
        if not CC_RE.match(cc):
            errors.append(f"countries.{raw_cc}: код страны — 2–6 заглавных латинских букв")
            continue
        if not isinstance(patch, dict):
            errors.append(f"countries.{cc}: ожидается объект с параметрами страны")
            continue
        out: dict[str, Any] = {}
        for key, val in patch.items():
            if key in COUNTRY_NUMERIC:
                lo, hi = COUNTRY_NUMERIC[key]
                x = _num(val, lo, hi)
                if x is None:
                    errors.append(f"countries.{cc}.{key}: число от {lo} до {hi}")
                else:
                    out[key] = x
            elif key == "spending":
                if not isinstance(val, dict):
                    errors.append(f"countries.{cc}.spending: объект расходов")
                    continue
                sp: dict[str, float] = {}
                for sk, sv in val.items():
                    if sk not in ("social", "health", "edu", "def", "infra", "science"):
                        warnings.append(f"countries.{cc}.spending.{sk}: неизвестная статья")
                        continue
                    x = _num(sv, 0.0, 60.0)
                    if x is None:
                        errors.append(f"countries.{cc}.spending.{sk}: число от 0 до 60")
                    else:
                        sp[sk] = x
                out["spending"] = sp
            elif key in COUNTRY_STRINGS:
                if key == "name":
                    s = _clean_str(val, 80)
                    if not s:
                        errors.append(f"countries.{cc}.name: непустая строка до 80 символов")
                    else:
                        out[key] = s
                elif key == "color":
                    if not isinstance(val, str) or not COLOR_RE.match(val):
                        errors.append(f"countries.{cc}.color: цвет в формате #RRGGBB")
                    else:
                        out[key] = val.lower()
                elif key == "flag":
                    if not isinstance(val, str) or not val.strip() or len(val.strip()) > 16:
                        errors.append(f"countries.{cc}.flag: флаг (эмодзи или код) до 16 символов")
                    else:
                        out[key] = val.strip()
                else:
                    if not isinstance(val, str) or len(val) > 160:
                        errors.append(f"countries.{cc}.{key}: строка до 160 символов")
                    else:
                        out[key] = val.strip()
            elif key == "relations":
                if not isinstance(val, dict):
                    errors.append(f"countries.{cc}.relations: объект вида {{\"FR\": 70}}")
                    continue
                rels: dict[str, float] = {}
                for ok, ov in val.items():
                    occ = str(ok).strip().upper()
                    x = _num(ov, 0.0, 100.0)
                    if x is None:
                        errors.append(f"countries.{cc}.relations.{ok}: число от 0 до 100")
                    else:
                        rels[occ] = x
                out["relations"] = rels
            elif key == "parties":
                if not isinstance(val, list) or len(val) > 30:
                    errors.append(f"countries.{cc}.parties: список до 30 партий")
                    continue
                parties = []
                for i, pv in enumerate(val):
                    if not isinstance(pv, dict) or not _clean_str(pv.get("name"), 80):
                        errors.append(f"countries.{cc}.parties[{i}]: нужны name и support")
                        continue
                    sup = _num(pv.get("support", 0), 0.0, 100.0)
                    if sup is None:
                        errors.append(f"countries.{cc}.parties[{i}].support: число 0–100")
                        continue
                    parties.append({"name": str(pv["name"]).strip()[:80], "support": sup,
                                    "color": pv.get("color") if isinstance(pv.get("color"), str) and COLOR_RE.match(pv.get("color", "")) else "#6c84c9",
                                    "ideology": str(pv.get("ideology", "пользовательская"))[:80]})
                if parties:
                    out["parties"] = parties
            else:
                warnings.append(f"countries.{cc}.{key}: неизвестное поле проигнорировано")
        if cc not in world.countries and "name" not in out:
            errors.append(f"countries.{cc}: для нового государства обязательно поле name")
        patches[cc] = out
    norm["countries"] = patches

    all_ccs = set(world.countries) | set(patches)
    # Player.
    player = data.get("player")
    if player is None or player == "":
        player = "DE" if "DE" in all_ccs else next(iter(sorted(all_ccs)))
    player = str(player).strip().upper()
    if player not in all_ccs:
        errors.append(f"player: страна «{player}» отсутствует в сценарии")
    norm["player"] = player

    # Regions ownership.
    valid_rids = _region_ids(world)
    raw_regions = data.get("regions") or {}
    if not isinstance(raw_regions, dict):
        errors.append("regions: объект вида {«ID региона»: «CC»}")
        raw_regions = {}
    reg_map: dict[str, str] = {}
    for rid, cc_raw in raw_regions.items():
        rid = str(rid)
        if rid not in valid_rids:
            errors.append(f"regions.{rid}: регион не найден в базовой карте")
            continue
        cc = str(cc_raw).strip().upper()
        if not CC_RE.match(cc) or cc not in all_ccs:
            errors.append(f"regions.{rid}: страна «{cc_raw}» не существует в сценарии")
            continue
        reg_map[rid] = cc
    norm["regions"] = reg_map
    # New countries must receive territory.
    existing_region_owners = {f"{world.zones[zi]['cc']}-{zi}": world.zones[zi]["cc"]
                              for zi in range(len(world.zones))}
    final_owner = {rid: reg_map.get(rid, owner) for rid, owner in existing_region_owners.items()}
    for cc in patches:
        if cc not in world.countries:
            owned = [rid for rid, oc in final_owner.items() if oc == cc]
            if not owned:
                errors.append(f"countries.{cc}: новое государство должно получить хотя бы один регион через regions")
    for cc in patches:
        if cc in world.countries and not any(oc == cc for oc in final_owner.values()):
            warnings.append(f"countries.{cc}: у страны не осталось регионов после перераспределения")

    # Relations (top-level list/dict).
    norm_rel: dict[tuple[str, str], float] = {}
    for cc, patch in patches.items():
        for oc, val in (patch.get("relations") or {}).items():
            if oc not in all_ccs:
                errors.append(f"countries.{cc}.relations: страна «{oc}» отсутствует")
                continue
            if oc == cc:
                errors.append(f"countries.{cc}.relations: отношение к самой себе недопустимо")
                continue
            key = tuple(sorted((cc, oc)))
            norm_rel[key] = float(val)
    raw_rel = data.get("relations")
    if raw_rel is not None:
        pairs: list[tuple[Any, Any, Any]] = []
        if isinstance(raw_rel, list):
            for i, item in enumerate(raw_rel):
                if not isinstance(item, dict):
                    errors.append(f"relations[{i}]: ожидается {{a, b, value}}")
                    continue
                pairs.append((item.get("a"), item.get("b"), item.get("value")))
        elif isinstance(raw_rel, dict):
            for k, v in raw_rel.items():
                if isinstance(v, dict):
                    pairs.append((v.get("a", k.split("-")[0] if "-" in k else ""), v.get("b", k.split("-")[1] if "-" in k else ""), v.get("value")))
                else:
                    parts = re.split(r"[-:_]", str(k))
                    if len(parts) == 2:
                        pairs.append((parts[0], parts[1], v))
                    else:
                        errors.append(f"relations.{k}: ключ должен быть вида «DE-FR»")
        else:
            errors.append("relations: список {a,b,value} или объект «DE-FR»: значение")
        for a, b, val in pairs:
            ac, bc = str(a or "").strip().upper(), str(b or "").strip().upper()
            x = _num(val, 0.0, 100.0)
            if ac not in all_ccs or bc not in all_ccs:
                errors.append(f"relations: страна отсутствует ({ac} — {bc})")
                continue
            if ac == bc:
                errors.append(f"relations: отношение {ac} к самой себе")
                continue
            if x is None:
                errors.append(f"relations {ac}–{bc}: значение от 0 до 100")
                continue
            norm_rel[tuple(sorted((ac, bc)))] = float(x)
    norm["relations"] = [{"a": a, "b": b, "value": v} for (a, b), v in sorted(norm_rel.items())]

    # Organizations.
    raw_orgs = data.get("organizations") or []
    if not isinstance(raw_orgs, list):
        errors.append("organizations: список")
        raw_orgs = []
    if len(raw_orgs) > 100:
        errors.append("organizations: не более 100 объединений")
        raw_orgs = raw_orgs[:100]
    seen_org = set()
    orgs = []
    for i, org in enumerate(raw_orgs):
        if not isinstance(org, dict):
            errors.append(f"organizations[{i}]: ожидается объект")
            continue
        oid = _clean_str(org.get("id") or org.get("name"), 48)
        oname = _clean_str(org.get("name"), 120)
        if not oid or not oname:
            errors.append(f"organizations[{i}]: нужны id и name")
            continue
        oid_slug = re.sub(r"[^a-z0-9_-]", "-", oid.lower()).strip("-") or f"org-{i}"
        if oid_slug in seen_org:
            errors.append(f"organizations[{i}]: повторяющийся id «{oid_slug}»")
            continue
        seen_org.add(oid_slug)
        members_raw = org.get("members")
        if not isinstance(members_raw, list) or not members_raw:
            errors.append(f"organizations[{i}] ({oname}): укажите members — список стран")
            continue
        members = []
        for m in members_raw:
            mc = str(m).strip().upper()
            if mc not in all_ccs:
                errors.append(f"organizations[{i}] ({oname}): страна «{mc}» отсутствует")
            elif mc not in members:
                members.append(mc)
        color = org.get("color", "#5f8fa8")
        if not isinstance(color, str) or not COLOR_RE.match(color):
            errors.append(f"organizations[{i}].color: цвет #RRGGBB")
            color = "#5f8fa8"
        orgs.append({"id": oid_slug, "name": oname, "members": members,
                     "color": color.lower(), "type": str(org.get("type", "политическое"))[:60]})
    norm["organizations"] = orgs

    # Technologies.
    raw_tech = data.get("technologies") or {}
    if not isinstance(raw_tech, dict):
        errors.append("technologies: объект вида {«CC»: [id технологий]}")
        raw_tech = {}
    techs_norm: dict[str, list[str]] = {}
    cat_tech = technology.catalog()["techs"]
    for raw_cc, tlist in raw_tech.items():
        cc = str(raw_cc).strip().upper()
        if cc not in all_ccs:
            errors.append(f"technologies.{cc}: страна отсутствует")
            continue
        if isinstance(tlist, dict):
            expanded = []
            for branch, lvl in tlist.items():
                try:
                    n = int(lvl)
                except Exception:
                    errors.append(f"technologies.{cc}.{branch}: ожидается уровень 1–4")
                    continue
                for i in range(1, max(0, min(4, n)) + 1):
                    tid = f"{branch}_{i}"
                    if tid in cat_tech:
                        expanded.append(tid)
            tlist = expanded
        if not isinstance(tlist, list):
            errors.append(f"technologies.{cc}: список id технологий")
            continue
        tids = []
        for raw_tid in tlist:
            tid = str(raw_tid).strip()
            if tid not in cat_tech:
                errors.append(f"technologies.{cc}: неизвестная технология «{tid}»")
            elif tid not in tids:
                tids.append(tid)
        techs_norm[cc] = tids
    norm["technologies"] = techs_norm

    # Scenario buildings.
    raw_buildings = data.get("buildings") or []
    if not isinstance(raw_buildings, list):
        errors.append("buildings: список объектов")
        raw_buildings = []
    if len(raw_buildings) > 500:
        errors.append("buildings: не более 500 объектов")
        raw_buildings = raw_buildings[:500]
    bcat = construction.catalog()
    buildings = []
    for i, item in enumerate(raw_buildings):
        if not isinstance(item, dict):
            errors.append(f"buildings[{i}]: ожидается объект")
            continue
        btype = str(item.get("type") or "").strip()
        if btype not in bcat:
            errors.append(f"buildings[{i}]: неизвестный тип объекта «{btype}»")
            continue
        cc = str(item.get("country") or norm["player"]).strip().upper()
        if cc not in all_ccs:
            errors.append(f"buildings[{i}]: страна «{cc}» отсутствует")
            continue
        lon, lat = _num(item.get("lon"), -180.0, 180.0), _num(item.get("lat"), -85.0, 85.0)
        if lon is None or lat is None:
            errors.append(f"buildings[{i}]: координаты lon (-180..180) и lat (-85..85)")
            continue
        zi = world.zone_at(lon, lat)
        if zi is None:
            errors.append(f"buildings[{i}]: точка вне территории карты")
            continue
        rid = f"{world.zones[zi]['cc']}-{zi}"
        if final_owner.get(rid) != cc:
            errors.append(f"buildings[{i}]: точка не принадлежит стране {cc}")
            continue
        if item.get("region") and str(item["region"]) != rid:
            errors.append(f"buildings[{i}]: регион {item['region']} не соответствует координатам ({rid})")
            continue
        buildings.append({"type": btype, "country": cc, "region": rid, "lon": round(float(lon), 5),
                          "lat": round(float(lat), 5), "name": str(item.get("name") or bcat[btype]["name"])[:120]})
    norm["buildings"] = buildings

    # Scripted events.
    raw_events = data.get("events") or []
    if not isinstance(raw_events, list):
        errors.append("events: список событий")
        raw_events = []
    if len(raw_events) > 500:
        errors.append("events: не более 500 событий")
        raw_events = raw_events[:500]
    events = []
    for i, ev in enumerate(raw_events):
        if not isinstance(ev, dict):
            errors.append(f"events[{i}]: ожидается объект")
            continue
        title = _clean_str(ev.get("title"), 160)
        if not title:
            errors.append(f"events[{i}].title: непустая строка до 160 символов")
            continue
        day_offset = None
        if ev.get("day") is not None:
            d = _num(ev.get("day"), 0, 36500)
            if d is None:
                errors.append(f"events[{i}].day: число дней от 0 до 36500")
                continue
            day_offset = int(d)
        else:
            ev_date = ev.get("date")
            try:
                dd = date.fromisoformat(str(ev_date)[:10])
                if dd < start_d:
                    raise ValueError
                day_offset = (dd - start_d).days
                if day_offset > 36500:
                    raise ValueError
            except Exception:
                errors.append(f"events[{i}].date: дата ГГГГ-ММ-ДД не раньше start_date")
                continue
        imp = _num(ev.get("importance", 3), 1, 5)
        if imp is None:
            errors.append(f"events[{i}].importance: целое от 1 до 5")
            imp = 3
        eff_raw = ev.get("effects") or {}
        eff: dict[str, float] = {}
        if not isinstance(eff_raw, dict):
            errors.append(f"events[{i}].effects: объект эффектов")
            eff_raw = {}
        for ek, evv in eff_raw.items():
            if ek not in EVENT_EFFECTS:
                errors.append(f"events[{i}].effects.{ek}: допустимы {', '.join(EVENT_EFFECTS)}")
                continue
            lo, hi = EVENT_EFFECTS[ek]
            x = _num(evv, lo, hi)
            if x is None:
                errors.append(f"events[{i}].effects.{ek}: число от {lo} до {hi}")
            else:
                eff[ek] = x
        cc = ev.get("country")
        if cc:
            cc = str(cc).strip().upper()
            if cc not in all_ccs:
                errors.append(f"events[{i}].country: страна «{cc}» отсутствует")
                continue
        else:
            cc = None
        crisis = {}
        if ev.get("kind") == "nuclear_crisis":
            rid = ev.get("region")
            tech = ev.get("required_tech")
            if not cc or rid not in valid_rids or tech not in cat_tech or not norm["rules"].get("nuclear_crisis"):
                errors.append(f"events[{i}]: нужны разрешение сценария, инициатор, регион и технология")
                continue
            crisis = dict(kind="nuclear_crisis", region=rid, required_tech=tech)
        events.append({**crisis, "date": (start_d + timedelta(days=day_offset)).isoformat(), "day": day_offset,
                       "title": title, "text": str(ev.get("text") or title)[:4000],
                       "importance": int(round(imp)), "category": str(ev.get("category") or "Сценарий")[:40],
                       "country": cc, "effects": eff})
    norm["events"] = sorted(events, key=lambda e: (e["day"], e["title"]))
    return norm, errors, warnings


def template_scenario(world: WorldData) -> dict:
    """Documented example showing every capability of the scenario format."""
    de_zones = list(world.zones_by_cc.get("DE", []))[:2]
    if len(de_zones) < 2:
        de_zones = list(range(min(2, len(world.zones))))
    de_regions = {f"DE-{zi}": "NEW" for zi in de_zones}
    return {
        "_documentation": {
            "format": FORMAT, "version": VERSION,
            "fields": {
                "id": "уникальный slug (латиница, цифры, дефис)",
                "name": "название сценария", "description": "описание",
                "base": "world2026 или world2024", "start_date": "ГГГГ-ММ-ДД",
                "player": "код страны игрока по умолчанию",
                "difficulty": "very_easy|easy|normal|hard|very_hard",
                "rules": "historical, alternate_history, sandbox (bool); aggression 0..1; events/crises 0..3; sim_speed 0.5..2; economy_realism 0..1",
                "lore": "историческая предыстория мира",
                "countries": "{CC: {name, flag, color, capital, population, gdp_usd, currency, symbol, fx, tax, spending{social,health,edu,def,infra,science}, stability, gov_support, life, unemployment, inflation, debt_pct, regime, leader, gov_leader, government, parties[], religions, industries, note, continent, cash, debt, difficulty, relations{CC:0..100}}}",
                "regions": "{ID региона: код страны} — перераспределение регионов; ID имеет вид «DE-123»",
                "organizations": "[{id, name, members[CC], color, type}]",
                "relations": "[{a, b, value 0..100}] — стартовые отношения",
                "buildings": "[{type, country, lon, lat, name?}] — объекты из /api/construction/catalog",
                "technologies": "{CC: [id технологий из /api/technology]}",
                "events": "[{date|day, title, text, importance 1..5, country?, category?, effects{stability,gov_support,gdp,cash,inflation,life}}]",
            },
            "notes": "Новое государство создаётся через countries с новым кодом и обязательно получает регионы через regions. Экспорт и импорт используют этот же JSON.",
        },
        "format": FORMAT, "version": VERSION,
        "id": "cold-peace-2030",
        "name": "Холодный мир 2030",
        "description": "Пример пользовательского сценария: новое государство, перераспределение регионов, союз и событие.",
        "base": "world2026",
        "start_date": "2030-03-01",
        "player": "DE",
        "difficulty": "normal",
        "lore": "После долгого периода напряжённости в Европе появилось новое государство и новые союзы.",
        "rules": {"historical": False, "alternate_history": True, "sandbox": False, "aggression": 0.3, "events": 1.0, "crises": 0.8, "economy_realism": 0.7},
        "countries": {
            "DE": {"name": "Федеративная Республика Германия", "color": "#4f8fb0", "capital": "Берлин",
                   "tax": 44.0, "spending": {"science": 2.2, "infra": 4.2}, "stability": 62.0},
            "NL": {"name": "Нидерланды", "color": "#d0a04f"},
            "NEW": {"name": "Балтийский союз", "flag": "⚓", "color": "#5ba39a", "capital": "Гданьск",
                    "currency": "EUR", "symbol": "€", "fx": 0.92, "population": 4500000, "gdp_usd": 180.0,
                    "tax": 38.0, "spending": {"social": 16.0, "health": 6.5, "edu": 5.0, "def": 2.5, "infra": 3.5, "science": 1.8},
                    "stability": 58.0, "regime": "Парламентская республика", "leader": "Президент", "gov_leader": "Премьер-министр",
                    "government": "Союз реформ", "life": 77.0, "unemployment": 6.0, "inflation": 2.8},
        },
        "regions": de_regions,
        "organizations": [
            {"id": "baltic-union", "name": "Балтийский союз", "members": ["NEW", "NL"], "color": "#5ba39a", "type": "экономический"},
            {"id": "eu", "name": "Европейский союз", "members": ["DE", "NL"], "color": "#4f8fb0", "type": "интеграционный"},
        ],
        "relations": [{"a": "DE", "b": "NEW", "value": 68}, {"a": "NL", "b": "NEW", "value": 74}],
        "technologies": {"DE": ["industry_2"], "NEW": ["energy_1", "transport_1"]},
        "events": [{"date": "2030-06-01", "title": "Балтийский экономический форум", "text": "Новое государство ищет инвестиции для инфраструктуры.", "importance": 3, "country": "NEW", "effects": {"stability": 2, "gov_support": 1}}],
        "buildings": [],
    }


def build_state_from_scenario(world: WorldData, scenario: dict, player: str | None,
                              difficulty: str | None, settings: dict | None, rules: dict | None = None) -> dict:
    norm, errors, _warnings = validate_scenario(scenario, world)
    if errors:
        raise ValueError("Некорректный сценарий: " + "; ".join(errors[:5]))
    sc = copy.deepcopy(norm)
    cc = str(player or sc.get("player") or "DE").upper()
    all_ccs = set(world.countries) | set((sc.get("countries") or {}).keys())
    if cc not in all_ccs:
        raise ValueError(f"Страна игрока {cc} отсутствует в сценарии")
    base = sc.get("base", "world2026")
    base_player = cc if cc in world.countries else "DE"
    st = build_new_state(world, base_player, base, difficulty or sc.get("difficulty") or "normal", settings or {})
    apply_scenario(st, sc, world, cc, rules=rules, validated=True)
    return st


def _new_country_state(world: WorldData, cc: str, patch: dict) -> dict:
    name = patch.get("name") or cc
    color = patch.get("color") or country_color(cc)
    flag = patch.get("flag") or flag_from_cc(cc)
    spending = {**DEFAULT_SPENDING, **(patch.get("spending") or {})}
    fx = float(patch.get("fx", 1.0))
    gdp_usd = float(patch.get("gdp_usd", 0.0))
    gdp = round(gdp_usd * fx, 2)
    pop = float(patch.get("population", 0.0))
    parties = patch.get("parties") or [
        {"name": "Правительство", "support": 46.0, "color": "#4f8fb0", "ideology": "правящая коалиция"},
        {"name": "Оппозиция", "support": 34.0, "color": "#c96b5c", "ideology": "оппозиция"},
        {"name": "Независимые", "support": 20.0, "color": "#8a9a5b", "ideology": "независимые"},
    ]
    gov = patch.get("government") or (parties[0]["name"] if parties else "Правительство")
    regime = patch.get("regime") or "Республика"
    return {
        "cc": cc, "name": name, "flag": flag, "color": color, "iso": cc,
        "capital": patch.get("capital") or "—", "continent": patch.get("continent") or "Другое",
        "population": pop, "population_year": date.today().year,
        "gdp_usd": gdp_usd, "gdp_year": date.today().year,
        "gdp": gdp, "gdp_local": gdp,
        "currency": patch.get("currency") or "USD", "symbol": patch.get("symbol") or "$", "fx": fx,
        "gdp_per_capita": (gdp_usd * 1e9 / pop) if pop > 0 else 0.0,
        "debt_pct": float(patch.get("debt_pct", 40.0)),
        "debt": round(gdp * float(patch.get("debt_pct", 40.0)) / 100.0, 2),
        "unemployment": float(patch.get("unemployment", 6.0)),
        "inflation": float(patch.get("inflation", 3.0)),
        "life": float(patch.get("life", 72.0)),
        "stability": float(patch.get("stability", 60.0)),
        "gov_support": float(patch.get("gov_support", 50.0)),
        "budget": 0.0,
        "cash": float(patch.get("cash", round(gdp * 0.012, 2))),
        "tax": float(patch.get("tax", 38.0)),
        "spending": {k: float(v) for k, v in spending.items()},
        "growth": 1.8, "potential_growth": 2.0, "credit_rating": "BBB",
        "regime": regime, "leader": patch.get("leader", "Глава государства"),
        "gov_leader": patch.get("gov_leader", "Глава правительства"), "government": gov,
        "parties": parties, "election_day": 365,
        "religions": patch.get("religions", "не указано"),
        "industries": patch.get("industries", "сфера услуг, промышленность"),
        "orgs": [], "note": patch.get("note", "Пользовательское государство"),
        "difficulty": float(patch.get("difficulty", 0.5)),
        "mil_pct": 1.5, "enterprises": 0, "staff": 0, "reservists": max(1000, int(pop * 0.004)), "tanks": [],
        "relations": {}, "agreements": [],
        "memory": {"summary": "", "facts": [], "promises": [], "broken": [], "events": []},
        "tech": {b: 1 for b in technology._BRANCHES},
        "research": None, "resources": {}, "regions": [], "player": False,
    }


def _recompute_from_regions(state: dict, cc: str) -> None:
    cs = state["countries"][cc]
    rids = [r for r in cs.get("regions", []) if r in state["regions"]]
    if not rids:
        return
    pop = sum(float(state["regions"][r].get("population", 0.0)) for r in rids)
    gdp = sum(float(state["regions"][r].get("gdp", 0.0)) for r in rids)
    if pop > 0:
        cs["population"] = round(pop)
    if gdp > 0:
        cs["gdp"] = round(gdp, 2)
        cs["gdp_local"] = round(gdp, 2)
        cs["gdp_usd"] = round(gdp / max(0.01, float(cs.get("fx", 1.0) or 1.0)), 2)
    if cs.get("population", 0) > 0:
        cs["gdp_per_capita"] = cs.get("gdp_usd", 0.0) * 1e9 / cs["population"]


def apply_scenario(state: dict, scenario: dict, world: WorldData, player: str | None = None,
                   rules: dict | None = None, validated: bool = False) -> dict:
    """Apply a scenario to an already-built state.

    Unvalidated scenarios (for example a tampered record loaded from storage)
    are always re-validated before touching the authoritative state.
    """
    if not validated:
        norm, errors, _warnings = validate_scenario(scenario, world)
        if errors:
            raise ValueError("Некорректный сценарий: " + "; ".join(errors[:5]))
        sc = copy.deepcopy(norm)
    else:
        sc = copy.deepcopy(scenario)
    sid = sc["id"]
    player = str(player or sc.get("player") or "DE").upper()
    start = date.fromisoformat(str(sc.get("start_date", "2026-01-01"))[:10])
    state["scenario"] = sid
    state["scenario_name"] = sc.get("name", sid)
    state["scenario_info"] = {"id": sid, "name": sc.get("name", sid), "description": sc.get("description", ""),
                              "custom": sid not in BUILTIN_IDS}
    state["start_date"] = start.isoformat()
    state["epoch_day"] = (start - date(2026, 1, 1)).days
    state["date"] = start.isoformat()
    state["day"] = 0
    state["lore"] = sc.get("lore", "")
    state["scripted_events"] = []
    state["rules"]["nuclear_crisis"] = bool(sc.get("rules", {}).get("nuclear_crisis"))
    for k, v in (sc.get("rules") or {}).items():
        if k in state.get("rules", {}):
            state["rules"][k] = v
    if rules:
        for k, v in rules.items():
            if k in state.get("rules", {}):
                try:
                    state["rules"][k] = type(state["rules"][k])(v) if not isinstance(state["rules"][k], bool) else bool(v)
                except Exception:
                    state["rules"][k] = v

    patches = sc.get("countries") or {}
    affected: set[str] = set()
    # 1. Create new countries.
    for cc, patch in patches.items():
        if cc not in state["countries"]:
            state["countries"][cc] = _new_country_state(world, cc, patch)
            state["countries"][cc]["player"] = False
            affected.add(cc)
    # 2. Reassign regions.
    for rid, new_cc in (sc.get("regions") or {}).items():
        region = state["regions"].get(rid)
        if not region:
            continue
        old_cc = region.get("country")
        if old_cc in state["countries"]:
            state["countries"][old_cc]["regions"] = [r for r in state["countries"][old_cc].get("regions", []) if r != rid]
            affected.add(old_cc)
        region["country"] = new_cc
        if new_cc in state["countries"] and rid not in state["countries"][new_cc].setdefault("regions", []):
            state["countries"][new_cc]["regions"].append(rid)
        affected.add(new_cc)
    # 3. Recompute aggregates for countries that gained/lost regions.
    for cc in affected:
        _recompute_from_regions(state, cc)
    # 4. Apply country patches.
    for cc, patch in patches.items():
        cs = state["countries"].get(cc)
        if not cs:
            continue
        for key in ("name", "flag", "color", "capital", "currency", "symbol", "regime",
                    "leader", "gov_leader", "government", "religions", "industries", "note", "continent"):
            if key in patch:
                cs[key] = patch[key]
        if "regime" in patch and "flag" not in patch:
            regime = cs["regime"].strip().lower()
            style = {"российская империя":"empire", "германская империя":"reich1871",
                     "сценарная монархия":"crown","сценарная федерация":"union",
                     "сценарная республика":"civic"}.get(regime)
            if style: cs["flag"] = "@"+style
        if "fx" in patch:
            cs["fx"] = float(patch["fx"])
            cs["gdp_usd"] = round(float(cs.get("gdp", 0.0)) / max(0.01, cs["fx"]), 2)
        if "population" in patch:
            cs["population"] = float(patch["population"])
        if "gdp_usd" in patch:
            cs["gdp_usd"] = float(patch["gdp_usd"])
            cs["gdp"] = round(cs["gdp_usd"] * float(cs.get("fx", 1.0)), 2)
            cs["gdp_local"] = cs["gdp"]
        if "gdp_usd" in patch or "population" in patch or "fx" in patch:
            if cs.get("population", 0) > 0:
                cs["gdp_per_capita"] = float(cs.get("gdp_usd", 0.0)) * 1e9 / cs["population"]
        for key in ("tax", "stability", "gov_support", "life", "unemployment", "inflation", "debt_pct", "difficulty"):
            if key in patch:
                cs[key] = float(patch[key])
        if "cash" in patch:
            cs["cash"] = float(patch["cash"])
        if "debt" in patch:
            cs["debt"] = float(patch["debt"])
        elif "debt_pct" in patch:
            cs["debt"] = round(float(cs.get("gdp", 0.0)) * cs["debt_pct"] / 100.0, 2)
        if "spending" in patch:
            sp = cs.setdefault("spending", {})
            sp.update({k: float(v) for k, v in patch["spending"].items()})
        if "parties" in patch:
            cs["parties"] = copy.deepcopy(patch["parties"])
            if patch["parties"]:
                top = max(patch["parties"], key=lambda p: p.get("support", 0))
                cs["government"] = top["name"]
                cs["gov_support"] = float(top["support"])
        if "government" in patch and patch["government"]:
            cs["government"] = patch["government"]
        # Recalculate derived fields.
        fx = max(0.01, float(cs.get("fx", 1.0) or 1.0))
        cs["fx"] = fx
        cs["gdp_local"] = cs.get("gdp", 0.0)
        cs["gdp_usd"] = round(float(cs.get("gdp", 0.0)) / fx, 2)
        if cs.get("population", 0) > 0:
            cs["gdp_per_capita"] = float(cs.get("gdp_usd", 0.0)) * 1e9 / float(cs["population"])
        cs.setdefault("debt", round(float(cs.get("gdp", 0.0)) * float(cs.get("debt_pct", 40.0)) / 100.0, 2))
        cs["budget"] = round(float(cs.get("gdp", 0.0)) * (float(cs.get("tax", 38.0)) - sum(cs.get("spending", {}).values()) - 3.5) / 100.0 / 365.0, 4)
        affected.add(cc)
    # 5. Relations.
    relation_pairs: dict[tuple[str, str], float] = {}
    for cc, patch in patches.items():
        for oc, val in (patch.get("relations") or {}).items():
            if oc in state["countries"] and oc != cc:
                relation_pairs[tuple(sorted((cc, oc)))] = float(val)
    for item in sc.get("relations") or []:
        a, b, val = item["a"], item["b"], float(item["value"])
        if a in state["countries"] and b in state["countries"] and a != b:
            relation_pairs[tuple(sorted((a, b)))] = val
    for (a, b), val in relation_pairs.items():
        state["countries"][a].setdefault("relations", {})[b] = round(val, 1)
        state["countries"][b].setdefault("relations", {})[a] = round(val, 1)
    # New countries get default relations to everyone else.
    for cc in affected:
        cs = state["countries"][cc]
        if cc not in world.countries:
            cs.setdefault("relations", {})
            for other in state["countries"]:
                if other == cc:
                    continue
                cs["relations"].setdefault(other, 50.0)
                state["countries"][other].setdefault("relations", {}).setdefault(cc, 50.0)
    # 6. Organizations.
    state["organizations"] = sc.get("organizations") or []
    for org in state["organizations"]:
        for member in org.get("members", []):
            cs = state["countries"].get(member)
            if cs is not None and org["id"] not in cs.setdefault("orgs", []):
                cs["orgs"].append(org["id"])
    # 7. Technologies.
    for cc, tids in (sc.get("technologies") or {}).items():
        cs = state["countries"].get(cc)
        if not cs:
            continue
        tech = technology.ensure_country(state, cc)
        for tid in tids:
            t = technology.tx(tid)
            if not t:
                continue
            if tid not in tech["researched"]:
                tech["researched"].append(tid)
            cs.setdefault("tech", {})[t["branch"]] = max(int(cs.setdefault("tech", {}).get(t["branch"], 1) or 1), int(t["tier"]))
        affected.add(cc)
    # 8. Buildings.
    bcat = construction.catalog()
    for item in sc.get("buildings") or []:
        btype = item["type"]
        info = bcat[btype]
        region = state["regions"].get(item["region"])
        if not region:
            continue
        b = {
            "id": next_id(state, "b"), "type": btype, "name": item.get("name") or info["name"],
            "country": item["country"], "region": item["region"], "lon": float(item["lon"]),
            "lat": float(item["lat"]), "status": "active", "start_day": 0, "end_day": 0,
            "progress": 1.0, "level": 1, "funding": 1.0, "legacy_kind": info.get("legacy", 0),
            "existing": True, "scenario": True,
        }
        state["buildings"].append(b)
        if info.get("category") in ("Промышленность", "Энергетика"):
            region["industry"] = round(float(region.get("industry", 20.0)) + 3.0, 1)
    # 9. Resources recompute for changed countries.
    for cc in affected:
        cs = state["countries"].get(cc)
        if not cs:
            continue
        cs["resources"] = make_initial_resources(world, cc, float(cs.get("gdp_usd", 0.0)), float(cs.get("population", 0.0)))
    # 10. Player setup.
    state["player"] = player
    for cc, cs in state["countries"].items():
        cs["player"] = cc == player
    if player not in world.countries:
        cs = state["countries"][player]
        rid = cs["regions"][0] if cs.get("regions") else None
        region = state["regions"].get(rid) if rid else None
        zi = region.get("zone") if region else None
        z = world.zones[zi] if zi is not None and 0 <= zi < len(world.zones) else None
        lon, lat = (z["centroid"] if z else (0.0, 0.0))
        # Give a new scenario country the same border deployment as built-in countries.
        state["units"] = [u for u in state.get("units", []) if u.get("country") != player]
        from .starting_army import deploy
        deploy(state, world)
        if rid and not any(b.get("country") == player for b in state["buildings"]):
            state["buildings"].append({
                "id": next_id(state, "b"), "type": "civil_factory", "name": "Действующее промышленное предприятие",
                "country": player, "region": rid, "lon": round(lon, 4), "lat": round(lat, 4),
                "status": "active", "start_day": 0, "end_day": 0, "progress": 1.0, "level": 1,
                "funding": 1.0, "legacy_kind": 0, "existing": True, "scenario": True,
            })
            if rid in state["regions"]:
                state["regions"][rid]["industry"] = round(float(state["regions"][rid].get("industry", 20.0)) + 4.0, 1)
    # 11. Scripted events queue.
    state["scripted_events"] = [dict(e, fired=False) for e in sorted(sc.get("events") or [], key=lambda e: e["day"])]
    # 12. Fix starter news to mention the scenario, and historical background journal entry.
    pc = state["countries"][player]
    for n in state.get("news", []):
        if n.get("category") == "Моя страна" and "Сценарий" in str(n.get("title", "")):
            n["title"] = f"Сценарий «{state['scenario_name']}»: {pc['name']}"
            n["text"] = (f"Под управлением игрока — {pc['name']}. Столица: {pc['capital']}."
                         + (f" {state.get('lore')}" if state.get("lore") else ""))
            break
    if state.get("lore"):
        add_journal(state, f"Историческая предыстория сценария: {state['lore']}", kind="scenario")
    add_journal(state, f"Запущен сценарий «{state['scenario_name']}» · {start.isoformat()}", kind="scenario")
    state["stats"]["history"] = [{
        "day": 0, "gdp": pc.get("gdp", 0.0), "population": pc.get("population", 0.0),
        "debt": pc.get("debt", 0.0), "unemployment": pc.get("unemployment", 0.0),
        "inflation": pc.get("inflation", 0.0), "stability": pc.get("stability", 0.0),
        "cash": pc.get("cash", 0.0),
    }]
    return state


def events_step(state: dict) -> list[dict]:
    """Trigger scripted scenario events when their day arrives.

    Applies each event once (the ``fired`` flag is part of GameState, so it
    survives saves and is restored by rollback), records a real engine event,
    a news item with capital coordinates and a journal entry.
    """
    out: list[dict] = []
    for rid, when in list(state.get("recovery_dates", {}).items()):
        if state["day"] >= when:
            r = state["regions"][rid]
            r["industry"] += r.pop("lost_industry", 0)
            r.pop("uninhabitable_until", None)
            del state["recovery_dates"][rid]
            add_news(state, "Регион восстановлен", r["name"], "Экономика", 3, r["country"])
    for ev in state.get("scripted_events") or []:
        if not isinstance(ev, dict) or ev.get("fired"):
            continue
        try:
            due = int(ev.get("day", 0)) <= int(state.get("day", 0))
        except (TypeError, ValueError):
            due = False
        if not due:
            continue
        ev["fired"] = True
        cc = ev.get("country") or state["player"]
        if cc not in state["countries"]:
            cc = state["player"]
        if ev.get("kind") == "nuclear_crisis":
            if not state["rules"].get("nuclear_crisis") or not technology.has_tech(state, cc, ev.get("required_tech")):
                continue
            rid = ev.get("region")
            r = state["regions"].get(rid)
            if not r or r.get("uninhabitable_until"):
                continue
            from .diplomacy import change_relation
            for other in state["countries"]:
                if other != cc:
                    change_relation(state, cc, other, -50, "Международный кризис")
            state.setdefault("recovery_dates", {})[rid] = state["day"] + 730
            r["uninhabitable_until"] = state["day"] + 730
            r["lost_industry"] = r.get("industry", 0)*.8
            r["industry"] = r.get("industry", 0)-r["lost_industry"]
            ev.update(importance=5, category="Кризис", effects={}, text=r["name"]+" · регион непригоден на два года. Промышленность −80 %, отношения с инициатором −50.")
        cs = state["countries"][cc]
        eff = ev.get("effects") if isinstance(ev.get("effects"), dict) else {}
        applied: dict[str, float] = {}
        for key, target, lo, hi in (
            ("stability", "stability", 0.0, 100.0),
            ("gov_support", "gov_support", 0.0, 100.0),
            ("inflation", "inflation", -20.0, 500.0),
            ("life", "life", 25.0, 100.0),
        ):
            if key not in eff:
                continue
            try:
                delta = float(eff[key])
            except (TypeError, ValueError):
                continue
            if not math.isfinite(delta) or delta == 0.0:
                continue
            dlo, dhi = EVENT_EFFECTS[key]
            delta = max(dlo, min(dhi, delta))
            cs[target] = max(lo, min(hi, float(cs.get(target, 0.0)) + delta))
            applied[key] = delta
        if eff.get("cash") is not None:
            try:
                delta = float(eff["cash"])
            except (TypeError, ValueError):
                delta = 0.0
            dlo, dhi = EVENT_EFFECTS["cash"]
            delta = max(dlo, min(dhi, delta)) if math.isfinite(delta) else 0.0
            if delta != 0.0:
                cs["cash"] = round(float(cs.get("cash", 0.0)) + delta, 2)
                applied["cash"] = delta
        if eff.get("gdp") is not None:
            try:
                delta_pct = float(eff["gdp"])
            except (TypeError, ValueError):
                delta_pct = 0.0
            dlo, dhi = EVENT_EFFECTS["gdp"]
            delta_pct = max(dlo, min(dhi, delta_pct)) if math.isfinite(delta_pct) else 0.0
            if delta_pct != 0.0:
                mult = 1.0 + delta_pct / 100.0
                cs["gdp"] = round(float(cs.get("gdp", 0.0)) * mult, 2)
                cs["gdp_local"] = cs["gdp"]
                try:
                    fx = float(cs.get("fx", 1.0))
                except (TypeError, ValueError):
                    fx = 1.0
                if not math.isfinite(fx) or fx <= 0.0:
                    fx = 1.0
                cs["gdp_usd"] = round(cs["gdp"] / fx, 2)
                if cs.get("population", 0) > 0:
                    cs["gdp_per_capita"] = cs["gdp_usd"] * 1e9 / float(cs["population"])
                applied["gdp"] = delta_pct
        ev["effects"] = dict(applied)
        title = (str(ev.get("title") or "Событие сценария").strip() or "Событие сценария")[:160]
        text = str(ev.get("text") or title)[:800]
        category = str(ev.get("category") or "Сценарий")[:40]
        try:
            importance = int(float(ev.get("importance", 3) or 3))
        except (TypeError, ValueError):
            importance = 3
        importance = max(1, min(5, importance))
        try:
            from .world import world as world_data
            lon, lat = capital_coords(world_data, cc)
        except Exception:
            lon, lat = None, None
        add_news(state, title, text, category, importance, cc, lon, lat)
        event = {
            "id": next_id(state, "ev"),
            "day": state["day"],
            "date": date_str(state),
            "date_label": date_at(state, state["day"]),
            "country": cc,
            "source": "scenario",
            "title": title,
            "description": text,
            "text": text,
            "category": category,
            "importance": importance,
            "effects": applied,
            "lon": lon,
            "lat": lat,
        }
        state.setdefault("events", []).insert(0, event)
        if len(state["events"]) > 300:
            state["events"] = [e for i,e in enumerate(state["events"]) if i<300 or e.get("decision_status")=="pending"]
        add_journal(state, f"Сценарное событие: {title}", kind="event")
        out.append(event)
    return out
