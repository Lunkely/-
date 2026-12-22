"""Research and technology system: 12 directions, prerequisites, international projects and licenses.

All effects are applied by the authoritative engine (economy, production, construction).
The LLM never decides research outcomes.
"""
from __future__ import annotations

import json
import math
import random
from typing import Any

from .config import SERVER_DATA_DIR
from .lifecycle import add_journal, add_news, date_at

_CATALOG: dict | None = None
_CATALOG_KEY: tuple[str, int, int, int] | None = None
_BRANCHES = ("energy", "industry", "transport", "medicine", "it", "robotics",
             "agriculture", "communications", "space", "ecology", "materials", "defense")
MAX_ACTIVE_PROJECTS = 3
_EQUIPMENT_BRANCH_NAMES = {
    "infantry": "Пехота",
    "tank": "Танки",
    "apc": "БМП и БТР",
    "artillery": "Артиллерия",
    "aircraft": "Авиация",
    "helicopter": "Вертолёты",
    "ship": "Флот",
    "drone": "Беспилотные системы",
    "air_defense": "ПВО",
    "launcher": "Ракетные комплексы",
    "missile_silo": "Стратегические комплексы",
    "missile": "Ракетное вооружение",
}


def _equipment_tier(year: int) -> int:
    if year < 1990:
        return 1
    if year < 2000:
        return 2
    if year < 2010:
        return 3
    return 4


def _civil_tracks(data, path):
    """The line ID, not its position or translated title, identifies saved progress."""
    branch_names = {b["id"]: b["name"] for b in data["branches"]}
    amounts = {"growth": .02, "production": .28, "construction": .32, "science": .3,
               "power": .4, "life": .18, "ecology": .4, "infrastructure": .4, "stability": .1}
    for row in path.read_text("utf-8").splitlines():
        if not row or row.startswith("#"):
            continue
        if row.startswith("["):
            branch = row[1:-1]
            continue
        number, track, fields, *names = row.split("|")
        primary, secondary = fields.split()
        previous = branch + "_1"
        for stage, name in enumerate(names, 1):
            ident = f"civil_{branch}_{number}_{stage}"
            if ident in data["techs"] or previous not in data["techs"]:
                raise ValueError(f"Нарушена последовательность технологий: {ident}")
            requires = [previous]
            if stage in (3, 5):
                requires.append(f"{branch}_{2 if stage == 3 else 3}")
            focus = secondary if stage in (2, 4) else primary
            effects = {focus: round(amounts[focus] * (1 + .15 * (stage - 1)), 2)}
            if stage == 5:
                effects[secondary] = amounts[secondary]
            data["techs"][ident] = dict(
                id=ident, branch=branch, branch_name=branch_names[branch], name=name,
                track=track, stage=stage, tier=min(4, 1 + stage // 2),
                desc=f"{track} · этап {stage} из {len(names)}" +
                     (f". Открывает проект «{names[stage]}»." if stage < len(names) else ". Завершает направление."),
                requires=requires, cost=round(.25 * stage ** 2 + int(number) * .04, 2),
                days=35 + stage * 22 + int(number), specialists=2 + stage * 3,
                science_infra=6 + 7 * stage, effects=effects)
            previous = ident


def catalog() -> dict:
    """Load the technology catalog and reload it automatically when the file changes."""
    global _CATALOG, _CATALOG_KEY
    path = SERVER_DATA_DIR / "technologies.json"
    tracks = path.with_name("civil_tracks.txt")
    try:
        stat = path.stat()
        key = (str(path), int(stat.st_mtime_ns), int(stat.st_size), tracks.stat().st_mtime_ns if tracks.exists() else 0)
    except OSError as exc:
        raise ValueError("Файл каталога технологий недоступен") from exc
    if _CATALOG is None or _CATALOG_KEY != key:
        try:
            data = json.loads(path.read_text("utf-8"))
        except Exception as exc:
            raise ValueError("Файл каталога технологий повреждён") from exc
        if (not isinstance(data, dict) or not isinstance(data.get("techs"), dict)
                or not isinstance(data.get("branches"), list) or not data["techs"]):
            raise ValueError("Файл каталога технологий имеет неверную структуру")
        if tracks.exists():
            _civil_tracks(data, tracks)
            # Old saves retain completed bonuses and can finish ongoing projects.
            archived = ("civil_industry_10_", "civil_it_02_", "civil_agriculture_06_",
                        "civil_communications_08_", "civil_communications_09_", "civil_ecology_10_")
            data["legacy"] = {k: data["techs"].pop(k) for k in list(data["techs"])
                              if k.startswith(archived)}
        from .fleet import DATA, catalog_photo, row_fields
        # Each variant is a scenario project. Prerequisites are gameplay rules.
        for nation, kinds in DATA.items():
            for kind, rows in kinds.items():
                previous = {}
                previous_family = {}
                for row in rows:
                    fields = row_fields(row)
                    name, photo, ident = fields["name"], fields["photo"], fields["ident"]
                    metadata = fields["metadata"]
                    explicit_requires = fields["requires"]
                    if not ident:
                        continue
                    year = metadata.get("year")
                    family = metadata.get("family")
                    if explicit_requires is not None:
                        requires = list(explicit_requires) if isinstance(explicit_requires, (list, tuple)) else [explicit_requires]
                    elif isinstance(year, int):
                        requires = [f"defense_{_equipment_tier(year)}"]
                        if family and family in previous_family:
                            requires.append(previous_family[family])
                    else:
                        requires = [previous.get(photo, "defense_1")]
                    if not metadata and name in ("Т-80У", "Т-80БВМ", "Т-90М", "Rafale C", "Rafale M"):
                        requires = ["defense_1"]
                    if not metadata and name == "Т-80БВМ":
                        requires = ["fleet_RU_t80_1"]
                    if not metadata and name == "Т-90М":
                        requires = ["fleet_RU_t90_1"]
                    if ident.startswith(f"fleet_{nation}_ship_"):
                        requires = [previous.get("naval","defense_1")] if name!="Проект 20385" else ["defense_1"]
                        previous["naval"] = ident
                    tier = _equipment_tier(year) if isinstance(year, int) else 2
                    data["techs"][ident] = dict(
                        id=ident, nation=nation, name=name, branch="defense",
                        branch_name=f"Техника · {_EQUIPMENT_BRANCH_NAMES.get(kind, kind)}",
                        tier=tier, requires=requires,
                        desc=metadata.get(
                            "description",
                            "Освоение модели открывает её производство; игровые характеристики класса абстрагированы.",
                        ),
                        cost=1.2 + tier * 0.6, days=120 + tier * 45,
                        specialists=2 + tier, science_infra=12 + tier * 8,
                        effects={}, photo=catalog_photo(kind, name, photo), equipment=metadata,
                    )
                    if nation == "*":
                        data["techs"][ident].pop("nation")
                    if family and isinstance(year, int):
                        previous_family[family] = ident
                    previous[photo] = ident
        _CATALOG = data
        _CATALOG_KEY = key
    return _CATALOG


def tx(tech_id: str) -> dict | None:
    data = catalog()
    return data["techs"].get(tech_id) or data.get("legacy", {}).get(tech_id)


def branches() -> list[dict]:
    return catalog()["branches"]


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def _avg_region(state: dict, cs: dict, field: str) -> float:
    regs = [state["regions"][rid] for rid in cs.get("regions", []) if rid in state.get("regions", {})]
    if not regs:
        return 50.0
    total = sum(float(r.get(field, 50.0)) * max(1.0, float(r.get("population", 1.0))) for r in regs)
    weight = sum(max(1.0, float(r.get("population", 1.0))) for r in regs)
    return total / weight if weight else 50.0


def _science_buildings(state: dict, cs: dict) -> int:
    cids = set(cs.get("regions", []))
    n = 0
    for b in state.get("buildings", []):
        if b.get("country") != cs.get("cc") and b.get("region") not in cids:
            continue
        if b.get("status") == "active" and b.get("type") in ("university", "science_center"):
            n += 1
    return n


def _infer_initial_researched(cs: dict) -> list[str]:
    """Scenario baseline: developed countries start with tier-1 applied sciences."""
    cat = catalog()["techs"]
    gdp_pc = float(cs.get("gdp_per_capita") or 0.0)
    gdp_usd = float(cs.get("gdp_usd") or 0.0)
    score = max(gdp_pc, gdp_usd * 1e9 / max(1.0, float(cs.get("population") or 1.0)))
    levels = cs.get("tech") or {}
    out: list[str] = []
    for branch in _BRANCHES:
        lvl = int(levels.get(branch, 1) or 0)
        if lvl <= 0:
            continue
        # Low-income / small economies start with fewer applied branches.
        if score < 2500 and branch not in ("energy", "agriculture", "transport", "industry"):
            continue
        if score < 8000 and branch in ("space", "materials", "communications", "defense"):
            continue
        out.append(f"{branch}_1")
    return out


def ensure_country(state: dict, cc: str) -> dict:
    cs = state["countries"][cc]
    tech = cs.get("technology")
    if not isinstance(tech, dict):
        researched = _infer_initial_researched(cs)
        tech = {
            "researched": researched,
            "licenses": [],
            "active": None,
            "funding": 1.0,
            "started_count": len(researched),
            "completed_count": 0,
        }
        cs["technology"] = tech
        cs["research"] = None
    tech.setdefault("researched", [])
    tech.setdefault("licenses", [])
    tech.setdefault("active", None)
    projects = tech.get("projects")
    if not isinstance(projects, list):
        projects = [tech["active"]] if isinstance(tech.get("active"), dict) else []
    else:
        projects = [project for project in projects if isinstance(project, dict)]
        if not projects and isinstance(tech.get("active"), dict):
            projects = [tech["active"]]
    tech["projects"] = projects[:MAX_ACTIVE_PROJECTS]
    tech["active"] = tech["projects"][0] if tech["projects"] else None
    tech.setdefault("funding", 1.0)
    tech.setdefault("started_count", len(tech["researched"]))
    tech.setdefault("completed_count", 0)
    return tech


def specialists_available(state: dict, cs: dict) -> float:
    """Thousands of available scientific specialists."""
    pop = max(0.0, float(cs.get("population") or 0.0))
    edu = _avg_region(state, cs, "education")
    return round(pop * 0.0005 * (1.0 + edu / 100.0) / 1000.0, 2)


def science_infra(state: dict, cs: dict) -> float:
    edu = _avg_region(state, cs, "education")
    buildings = _science_buildings(state, cs)
    spend = float((cs.get("spending") or {}).get("science", 0.0))
    base = 10.0 + edu * 0.30 + buildings * 6.0 + spend * 1.5
    # Completed research-oriented facilities (electronics, universities) add a
    # bounded tech bonus kept by the construction system.
    tech_bonus = max(0.0, min(0.30, float(cs.get("building_tech_bonus", 0.0) or 0.0)))
    return round(base * (1.0 + tech_bonus), 1)


def owned_ids(state: dict, cc: str) -> set[str]:
    tech = ensure_country(state, cc)
    return set(tech["researched"]) | set(tech["licenses"])


def has_tech(state: dict, cc: str, tech_id: str) -> bool:
    return tech_id in owned_ids(state, cc)


def tech_cost(state: dict, cc: str, tech_id: str) -> tuple[float, int, float]:
    """Return (total cost in local bn, days, daily cost)."""
    t = tx(tech_id)
    cs = state["countries"][cc]
    if not t:
        return 0.0, 0, 0.0
    fx = float(cs.get("fx", 1.0) or 1.0)
    total = round(float(t["cost"]) * fx, 3)
    days = max(7, int(t["days"]))
    return total, days, round(total / days, 5)


def bonuses(state: dict, cc: str) -> dict[str, float]:
    if cc not in state.get("countries", {}):
        return {}
    out: dict[str, float] = {}
    for tid in owned_ids(state, cc):
        t = tx(tid)
        if not t:
            continue
        for k, v in (t.get("effects") or {}).items():
            out[k] = round(out.get(k, 0.0) + float(v), 4)
    return out


def _missing_requires(state: dict, cc: str, t: dict, partner_ids: list[str] | None = None) -> list[str]:
    have = owned_ids(state, cc)
    for p in partner_ids or []:
        if p in state["countries"]:
            have |= owned_ids(state, p)
    return [r for r in (t.get("requires") or []) if r not in have]


def _has_specialists(state: dict, cs: dict, t: dict) -> bool:
    return specialists_available(state, cs) >= float(t.get("specialists", 0)) - 1e-9


def _has_infra(state: dict, cs: dict, t: dict) -> bool:
    return science_infra(state, cs) >= float(t.get("science_infra", 0)) - 1e-9


def partner_candidates(state: dict, cc: str, tech_id: str) -> list[dict]:
    """Countries that can join a research project (relations >= 45 or already own tech)."""
    cs = state["countries"][cc]
    rels = cs.get("relations", {})
    own = owned_ids(state, cc)
    out = []
    if tech_id in own:
        return out
    for other, ocs in state["countries"].items():
        if other == cc:
            continue
        rel = float(rels.get(other, 50.0))
        has = has_tech(state, other, tech_id)
        if has or rel >= 45.0 or state.get("rules", {}).get("sandbox"):
            out.append({"cc": other, "name": ocs.get("name", other), "relation": round(rel, 1),
                        "has_tech": has, "gdp_usd": round(float(ocs.get("gdp_usd", 0.0)), 1)})
    out.sort(key=lambda r: (-int(r["has_tech"]), -r["relation"], -r["gdp_usd"]))
    return out[:40]


def catalog_view(state: dict, cc: str) -> dict:
    cs = state["countries"][cc]
    tech = ensure_country(state, cc)
    own = owned_ids(state, cc)
    own_res = set(tech["researched"])
    own_lic = set(tech["licenses"])
    spec = specialists_available(state, cs)
    infra = science_infra(state, cs)
    active_projects = []
    for active in tech["projects"]:
        total_days = max(1, int(active.get("total_days", 1)))
        active_projects.append({
            **active,
            "progress": round(1.0 - int(active.get("days_left", 0)) / total_days, 4),
            "name": (tx(active.get("tech", "")) or {}).get("name", active.get("tech")),
        })
    active_view = active_projects[0] if active_projects else None
    rows = []
    for tid, t in catalog()["techs"].items():
        if t.get("nation", cc) != cc:
            continue
        if tid in own_res:
            status = "researched"
        elif tid in own_lic:
            status = "licensed"
        elif any(project.get("tech") == tid for project in tech["projects"]):
            status = "active"
        else:
            missing = _missing_requires(state, cc, t)
            lacks_spec = not _has_specialists(state, cs, t)
            lacks_infra = not _has_infra(state, cs, t)
            if missing:
                status = "locked"
            else:
                status = "available"
            total, days, daily = tech_cost(state, cc, tid)
            row = {"id": tid, "branch": t["branch"], "branch_name": t["branch_name"], "tier": t["tier"],
                   "track": t.get("track"), "stage": t.get("stage"),
                   "name": t["name"], "desc": t["desc"], "cost": total, "days": days, "daily_cost": daily,
                   "specialists_req": t["specialists"], "infra_req": t["science_infra"],
                   "requires": t.get("requires", []), "effects": t.get("effects", {}),
                   "photo": t.get("photo"), "equipment": t.get("equipment", {}),
                   "missing_requires": missing, "lacks_specialists": lacks_spec, "lacks_infra": lacks_infra,
                   "status": status}
            rows.append(row)
            continue
        total, days, daily = tech_cost(state, cc, tid)
        rows.append({"id": tid, "branch": t["branch"], "branch_name": t["branch_name"], "tier": t["tier"],
                   "track": t.get("track"), "stage": t.get("stage"),
                     "name": t["name"], "desc": t["desc"], "cost": total, "days": days, "daily_cost": daily,
                     "specialists_req": t["specialists"], "infra_req": t["science_infra"],
                     "requires": t.get("requires", []), "effects": t.get("effects", {}),
                     "photo": t.get("photo"), "equipment": t.get("equipment", {}),
                     "missing_requires": [], "lacks_specialists": False, "lacks_infra": False,
                     "status": status})
    # License market: techs the player lacks that some country already knows.
    market = []
    holdings = {o: owned_ids(state, o) for o in state["countries"] if o != cc}
    for tid, t in catalog()["techs"].items():
        if t.get("nation", cc) != cc:
            continue
        if tid in own:
            continue
        sellers = [{"cc": o, "name": ocs.get("name", o), "gdp_usd": round(float(ocs.get("gdp_usd", 0.0)), 1)}
                   for o, ocs in state["countries"].items() if o != cc and tid in holdings[o]]
        if sellers:
            sellers.sort(key=lambda r: -r["gdp_usd"])
            total, _, _ = tech_cost(state, cc, tid)
            market.append({"id": tid, "name": t["name"], "branch_name": t["branch_name"],
                           "price": round(total * 0.6, 3), "sellers": sellers[:8]})
    buyers = []
    for tid in own:
        t = tx(tid)
        if not t:
            continue
        rows_b = [{"cc": o, "name": ocs.get("name", o), "can_pay": float(ocs.get("cash", 0.0)) > 0.0}
                  for o, ocs in state["countries"].items() if o != cc and tid not in holdings[o]]
        buyers.append({"id": tid, "name": t["name"], "buyers": len(rows_b)})
    return {
        "ok": True,
        "branches": branches(),
        "technologies": rows,
        "researched_count": len(tech["researched"]),
        "licenses_count": len(tech["licenses"]),
        "specialists": spec,
        "science_infra": infra,
        "active": active_view,
        "active_projects": active_projects,
        "max_active_projects": MAX_ACTIVE_PROJECTS,
        "bonuses": bonuses(state, cc),
        "orgs": cs.get("orgs", []),
        "license_market": market[:30],
        "license_sellers_interest": len(buyers),
        "currency_symbol": cs.get("symbol", "$"),
        "funding": float(tech.get("funding", 1.0)),
    }


def start_research(state: dict, cc: str, tech_id: str, funding: float = 1.0,
                   partners: list[str] | None = None) -> dict:
    cs = state["countries"].get(cc)
    if not cs:
        raise ValueError("Неизвестная страна")
    if not isinstance(tech_id, str):
        raise ValueError("tech_id: ожидается строка")
    t = catalog()["techs"].get(tech_id)
    if not t or t.get("nation", cc) != cc:
        raise ValueError("Неизвестная технология")
    if isinstance(funding, bool):
        raise ValueError("funding: ожидается число от 0.5 до 1.5")
    try:
        funding_num = float(funding)
    except Exception as exc:
        raise ValueError("funding: ожидается число от 0.5 до 1.5") from exc
    if not math.isfinite(funding_num):
        raise ValueError("funding: ожидается конечное число от 0.5 до 1.5")
    if partners is not None and not isinstance(partners, (list, tuple)):
        raise ValueError("partners: ожидается список кодов стран")
    raw_partners = list(partners or [])
    if len(raw_partners) > 2:
        raise ValueError("В международном проекте может участвовать не более двух партнёров")
    tech = ensure_country(state, cc)
    if any(project.get("tech") == tech_id for project in tech["projects"]):
        raise ValueError("Эта технология уже исследуется")
    if len(tech["projects"]) >= MAX_ACTIVE_PROJECTS:
        raise ValueError(f"Одновременно можно вести не более {MAX_ACTIVE_PROJECTS} исследований")
    if has_tech(state, cc, tech_id):
        raise ValueError("Эта технология уже доступна")
    funding = _clamp(funding_num, 0.5, 1.5)
    partners_out: list[str] = []
    for p in raw_partners:
        if not isinstance(p, str):
            raise ValueError("partners: коды стран должны быть строками")
        p = p.strip().upper()
        if p == cc or p in partners_out:
            continue
        if p not in state["countries"]:
            raise ValueError(f"Страна-партнёр не найдена: {p}")
        rel = float(cs.get("relations", {}).get(p, 50.0))
        if not (has_tech(state, p, tech_id) or rel >= 45.0
                or state.get("rules", {}).get("sandbox")):
            raise ValueError(f"Страна-партнёр {p} не готова к совместному проекту (отношения {rel:.0f})")
        partners_out.append(p)
    missing = _missing_requires(state, cc, t, partners_out)
    if missing:
        names = ", ".join((tx(m) or {}).get("name", m) for m in missing)
        raise ValueError(f"Не выполнены предыдущие исследования: {names}")
    if not _has_specialists(state, cs, t):
        raise ValueError("Недостаточно научных специалистов")
    if not _has_infra(state, cs, t):
        raise ValueError("Недостаточно научной инфраструктуры (университеты и научные центры)")
    total, days, daily_base = tech_cost(state, cc, tech_id)
    if float(cs.get("cash", 0.0)) < daily_base * 3 and not state.get("rules", {}).get("sandbox"):
        raise ValueError("В казне недостаточно средств для начала исследований")
    partner_share = 0.2 if partners_out else 0.0
    daily_player = round(daily_base * funding * (1.0 - partner_share * len(partners_out)), 5)
    speed = round(funding * (1.0 + bonuses(state, cc).get("science", 0.0) / 100.0)
                  * (1.0 + 0.25 * len(partners_out)), 4)
    active = {
        "tech": tech_id,
        "name": t["name"],
        "branch": t["branch"],
        "total_days": days,
        "days_left": days,
        "funding": funding,
        "daily_cost": daily_base * funding,
        "daily_player": daily_player,
        "partner_share": partner_share,
        "partners": partners_out,
        "started_day": state["day"],
        "started_date": state.get("date"),
        "speed": speed,
        "spent": 0.0,
    }
    tech["projects"].append(active)
    tech["active"] = tech["projects"][0]
    tech["funding"] = funding
    cs["research"] = {"tech": tech["active"]["tech"], "days_left": tech["active"]["days_left"],
                      "total_days": tech["active"]["total_days"]}
    add_journal(state, f"Начато исследование: {t['name']} · {days} дн."
                       + (f" · международный проект с {', '.join(partners_out)}" if partners_out else ""))
    add_news(state, f"{cs['name']} начала исследования: {t['name']}",
             f"Направление «{t['branch_name']}». Расчётный срок: {days} дней."
             + (f" Партнёры проекта: {', '.join(partners_out)}." if partners_out else ""),
             "Наука", 3, cc)
    return catalog_view(state, cc)


def cancel_research(state: dict, cc: str, tech_id: str | None = None) -> dict:
    tech = ensure_country(state, cc)
    active = next((project for project in tech["projects"]
                   if tech_id is None or project.get("tech") == tech_id), None)
    if not active:
        raise ValueError("Активное исследование не найдено")
    t = tx(active.get("tech", "")) or {"name": active.get("tech")}
    tech["projects"].remove(active)
    tech["active"] = tech["projects"][0] if tech["projects"] else None
    state["countries"][cc]["research"] = (
        {"tech": tech["active"]["tech"], "days_left": tech["active"]["days_left"],
         "total_days": tech["active"]["total_days"]} if tech["active"] else None
    )
    add_journal(state, f"Исследование отменено: {t.get('name')}")
    return catalog_view(state, cc)


def _complete(state: dict, cc: str, tech_id: str, partners: list[str]) -> None:
    t = tx(tech_id)
    if not t:
        return
    cs = state["countries"][cc]
    tech = ensure_country(state, cc)
    tech["projects"] = [project for project in tech["projects"] if project.get("tech") != tech_id]
    tech["active"] = tech["projects"][0] if tech["projects"] else None
    tech["funding"] = 1.0
    cs["research"] = (
        {"tech": tech["active"]["tech"], "days_left": tech["active"]["days_left"],
         "total_days": tech["active"]["total_days"]} if tech["active"] else None
    )
    if tech_id not in tech["researched"]:
        tech["researched"].append(tech_id)
    if tech_id in tech["licenses"]:
        tech["licenses"].remove(tech_id)
    tech["completed_count"] = int(tech.get("completed_count", 0)) + 1
    cs.setdefault("tech", {})[t["branch"]] = max(int(cs.setdefault("tech", {}).get(t["branch"], 1) or 1), int(t["tier"]))
    # Real, lasting impact on the country's regions.
    eff = t.get("effects") or {}
    for rid in cs.get("regions", []):
        r = state["regions"].get(rid)
        if not r:
            continue
        if eff.get("infrastructure"):
            r["infrastructure"] = round(_clamp(float(r.get("infrastructure", 50.0)) + float(eff["infrastructure"]) * 0.25, 0.0, 100.0), 1)
        if eff.get("power"):
            r["power"] = round(_clamp(float(r.get("power", 60.0)) + float(eff["power"]) * 0.25, 0.0, 100.0), 1)
        if eff.get("ecology"):
            r["ecology"] = round(_clamp(float(r.get("ecology", 55.0)) + float(eff["ecology"]) * 0.25, 0.0, 100.0), 1)
        if eff.get("life"):
            r["life"] = round(_clamp(float(r.get("life", 70.0)) + float(eff["life"]) * 0.35, 35.0, 90.0), 1)
    if eff.get("life"):
        cs["life"] = round(_clamp(float(cs.get("life", 70.0)) + float(eff["life"]) * 0.6, 35.0, 92.0), 1)
    if eff.get("stability"):
        cs["stability"] = round(_clamp(float(cs.get("stability", 60.0)) + float(eff["stability"]) * 0.8, 4.0, 98.0), 1)
    add_journal(state, f"Исследование завершено: {t['name']} · эффект: {', '.join(f'{k} +{v}' for k, v in eff.items())}")
    add_news(state, f"{cs['name']} завершила исследование «{t['name']}»",
             f"Направление «{t['branch_name']}». Технология внедрена в экономику и инфраструктуру.",
             "Наука", 3, cc)
    for p in partners or []:
        pcs = state["countries"].get(p)
        if not pcs:
            continue
        ptech = ensure_country(state, p)
        if tech_id not in ptech["researched"]:
            ptech["researched"].append(tech_id)
            ptech["completed_count"] = int(ptech.get("completed_count", 0)) + 1
            pcs.setdefault("tech", {})[t["branch"]] = max(int(pcs.setdefault("tech", {}).get(t["branch"], 1) or 1), int(t["tier"]))
            add_journal(state, f"Международный проект: {pcs['name']} получила технологию «{t['name']}»")


def acquire_license(state: dict, cc: str, tech_id: str, seller: str | None = None) -> dict:
    cs = state["countries"].get(cc)
    if not cs:
        raise ValueError("Неизвестная страна")
    if not isinstance(tech_id, str):
        raise ValueError("tech_id: ожидается строка")
    t = catalog()["techs"].get(tech_id)
    if not t or t.get("nation", cc) != cc:
        raise ValueError("Неизвестная технология")
    tech = ensure_country(state, cc)
    if has_tech(state, cc, tech_id):
        raise ValueError("Технология уже доступна")
    if seller is not None and not isinstance(seller, str):
        raise ValueError("seller: ожидается код страны")
    sellers = [o for o, ocs in state["countries"].items() if o != cc and has_tech(state, o, tech_id)]
    if not sellers:
        raise ValueError("Ни одна страна ещё не владеет этой технологией — лицензию не у кого купить")
    if seller:
        seller = seller.strip().upper()
        if seller not in sellers:
            raise ValueError("Выбранная страна не владеет этой технологией")
    else:
        seller = max(sellers, key=lambda o: float(state["countries"][o].get("gdp_usd", 0.0)))
    total, _, _ = tech_cost(state, cc, tech_id)
    price = round(total * 0.6, 3)
    if float(cs.get("cash", 0.0)) < price and not state.get("rules", {}).get("sandbox"):
        raise ValueError(f"Недостаточно средств: лицензия стоит {price:.2f} {cs.get('symbol', '')}")
    cs["cash"] = round(float(cs.get("cash", 0.0)) - price, 4)
    scs = state["countries"][seller]
    scs["cash"] = round(float(scs.get("cash", 0.0)) + price, 4)
    if tech_id not in tech["licenses"]:
        tech["licenses"].append(tech_id)
    cs.setdefault("tech", {})[t["branch"]] = max(int(cs.setdefault("tech", {}).get(t["branch"], 1) or 1), int(t["tier"]))
    add_journal(state, f"Приобретена лицензия: {t['name']} у {scs.get('name', seller)} за {price:.2f}")
    add_news(state, f"{cs['name']} приобрела лицензию на технологию «{t['name']}»",
             f"Продавец: {scs.get('name', seller)}. Сумма сделки: {price:.2f}.", "Наука", 2, cc)
    return {"tech": tech_id, "seller": seller, "price": price, **catalog_view(state, cc)}


def _pay(cs: dict, amount: float) -> None:
    if amount <= 0:
        return
    cs["cash"] = round(float(cs.get("cash", 0.0)) - amount, 4)
    if cs["cash"] < 0:
        cs["debt"] = round(float(cs.get("debt", 0.0)) + (-cs["cash"]), 4)
        cs["cash"] = 0.0


def step(state: dict) -> list[dict]:
    """Advance each country's active research projects by one day."""
    done: list[dict] = []
    for cc, cs in state.get("countries", {}).items():
        tech = ensure_country(state, cc)
        for active in list(tech["projects"]):
            t = tx(active.get("tech", ""))
            if t:
                partners = [p for p in active.get("partners", []) if p in state["countries"]]
                share = float(active.get("partner_share", 0.0))
                base_cost = float(active.get("daily_cost", 0.0))
                player_cost = base_cost * (1.0 - share * len(partners))
                _pay(cs, player_cost)
                for p in partners:
                    _pay(state["countries"][p], base_cost * share)
                active["spent"] = round(float(active.get("spent", 0.0)) + player_cost, 4)
                sp = float(active.get("speed", 1.0))
                active["days_left"] = round(float(active.get("days_left", 0.0)) - sp, 4)
                if active["days_left"] <= 0:
                    tech_id = active["tech"]
                    _complete(state, cc, tech_id, partners)
                    done.append({"type": "technology", "id": tech_id, "name": t["name"], "country": cc})
        tech["active"] = tech["projects"][0] if tech["projects"] else None
        cs["research"] = (
            {"tech": tech["active"]["tech"],
             "days_left": max(0, int(math.ceil(float(tech["active"].get("days_left", 0))))),
             "total_days": tech["active"].get("total_days", 1),
             "progress": round(1.0 - float(tech["active"].get("days_left", 0))
                               / max(1.0, float(tech["active"].get("total_days", 1))), 4)}
            if tech["active"] else None
        )
    return done


def ai_diffusion(state: dict) -> None:
    """Monthly: other countries gradually discover technologies (deterministic)."""
    d = int(state.get("day", 0))
    if d % 30 != 0:
        return
    rng = random.Random(int(state.get("rng_seed", 1)) + d * 13)
    cat = catalog()["techs"]
    for cc, cs in state["countries"].items():
        if cc == state["player"]:
            continue
        tech = ensure_country(state, cc)
        # One advancement opportunity per country every ~4 months, scaled by income.
        if (d // 30 + sum(ord(ch) for ch in cc)) % 4 != 0:
            continue
        own = owned_ids(state, cc)
        gdp_pc = float(cs.get("gdp_per_capita") or 0.0)
        chance = 0.65 if gdp_pc > 25000 else (0.4 if gdp_pc > 8000 else 0.18)
        if rng.random() > chance:
            continue
        avail = [tid for tid, t in cat.items() if t.get("nation",cc)==cc and tid not in own and all(r in own for r in t.get("requires", []))]
        if not avail:
            continue
        tid = avail[rng.randrange(len(avail))]
        tech["researched"].append(tid)
        tech["completed_count"] = int(tech.get("completed_count", 0)) + 1
        cs.setdefault("tech", {})[cat[tid]["branch"]] = max(int(cs.setdefault("tech", {}).get(cat[tid]["branch"], 1) or 1), int(cat[tid]["tier"]))
