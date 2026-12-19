"""Game lifecycle helpers: seeding, date math, ids."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

EPOCH = date(2026, 1, 1)
EPOCH_2024 = date(2024, 6, 1)


def _state_base(state: dict) -> date:
    if state.get("start_date"):
        try:
            return date.fromisoformat(str(state["start_date"])[:10])
        except Exception:
            pass
    if state.get("epoch_day") is not None and "epoch_day" in state:
        try:
            return EPOCH + timedelta(days=int(state.get("epoch_day") or 0))
        except Exception:
            pass
    return EPOCH if state.get("scenario") == "world2026" else EPOCH_2024


def day_to_date(state: dict) -> date:
    return _state_base(state) + timedelta(days=int(state.get("day", 0)))


def date_str(state: dict) -> str:
    return day_to_date(state).isoformat()


def format_date(d: date | str) -> str:
    if isinstance(d, str):
        d = date.fromisoformat(d)
    months = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"]
    return f"{d.day} {months[d.month-1]} {d.year}"


def date_at(state: dict, day: int) -> str:
    d = _state_base(state) + timedelta(days=int(day))
    months = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"]
    return f"{d.day} {months[d.month-1]} {d.year}"


def next_id(state: dict, prefix: str) -> str:
    n = state.get("next_id", 1)
    state["next_id"] = n + 1
    return f"{prefix}-{n}"


def capital_coords(world, cc: str) -> tuple[float, float]:
    base = world.countries.get(cc) or {}
    cap = (base.get("capital") or "").lower()
    places = world.places_by_cc.get(cc, [])
    best = None
    for p in places:
        if p[3].lower() == cap or p[4].lower() == cap:
            return float(p[1]), float(p[2])
        if best is None:
            best = p
    if places:
        top = max(places, key=lambda p: p[0])
        return float(top[1]), float(top[2])
    zones = world.zones_by_cc.get(cc, [])
    if zones:
        z = world.zones[zones[0]]
        return z["centroid"]
    return 0.0, 0.0


def add_news(state: dict, title: str, text: str = "", category: str = "Мир", importance: int = 2,
             cc: str | None = None, lon: float | None = None, lat: float | None = None) -> dict:
    item = {
        "id": next_id(state, "n"),
        "day": state["day"],
        "date": date_str(state),
        "date_label": date_at(state, state["day"]),
        "category": category,
        "title": title,
        "text": text or title,
        "country": cc,
        "importance": importance,
        "lon": lon,
        "lat": lat,
    }
    state["news"].insert(0, item)
    if len(state["news"]) > 400:
        state["news"] = state["news"][:400]
    return item


def add_journal(state: dict, text: str, kind: str = "action") -> dict:
    item = {
        "id": next_id(state, "j"),
        "day": state["day"],
        "date": date_str(state),
        "date_label": date_at(state, state["day"]),
        "kind": kind,
        "text": text,
    }
    state["journal"].insert(0, item)
    if len(state["journal"]) > 400:
        state["journal"] = state["journal"][:400]
    return item


def seed_initial_game(state: dict, world) -> None:
    state["created_at"] = date_str(state)
    player = state["player"]
    p = state["countries"][player]

    from .fleet import DATA, PORTS
    lon, lat = capital_coords(world, player)
    roster = [(kind, name, photo) for kind, models in DATA.get(player, {}).items()
              for name, photo, req in models if not req]
    if not roster and player not in DATA:
        roster = [("infantry", "Территориальная группа", None)]
    towns = world.places_by_cc.get(player, [])
    # Strategic counters, not the actual locations of military units.
    count = max(len(roster), min(60, round((p.get("staff") or 0)/24000)))
    for i in range(count if roster else 0):
        kind, name, photo = roster[i % len(roster)]
        x, y = towns[i % len(towns)][1:3] if towns else (lon, lat)
        if kind == "ship":
            x,y = PORTS[player]
            x += (i%5)*0.03
        state["units"].append(dict(id=next_id(state, "u"), kind=kind, name=name, photo=photo,
            model=name, lon=x, lat=y, country=player, hp=100, status="ready", goal=None))

    # Existing industrial sites (open list of Volkswagen Group factories for DE).
    if player == "DE":
        seen = set()
        for site in world.sites:
            s_lon, s_lat, name = site[0], site[1], site[2]
            zi = world.zone_at(s_lon, s_lat, "DE")
            if zi is None or zi in seen:
                continue
            seen.add(zi)
            rid = f"DE-{zi}"
            if rid not in state["regions"]:
                continue
            b = {
                "id": next_id(state, "b"),
                "type": "civil_factory",
                "name": name,
                "country": "DE",
                "region": rid,
                "lon": s_lon,
                "lat": s_lat,
                "status": "active",
                "start_day": 0,
                "end_day": 0,
                "progress": 1.0,
                "level": 1,
                "funding": 1.0,
                "legacy_kind": 0,
                "existing": True,
            }
            state["buildings"].append(b)
            state["regions"][rid]["industry"] = state["regions"][rid].get("industry", 0) + 4
            if len(seen) >= 10:
                break
    else:
        # Seed two existing industrial facilities for other countries.
        zones = world.zones_by_cc.get(player, [])[:2]
        for zi in zones:
            cx, cy = world.zones[zi]["centroid"]
            rid = f"{player}-{zi}"
            state["buildings"].append({
                "id": next_id(state, "b"),
                "type": "civil_factory",
                "name": "Действующее промышленное предприятие",
                "country": player,
                "region": rid,
                "lon": cx,
                "lat": cy,
                "status": "active",
                "start_day": 0,
                "end_day": 0,
                "progress": 1.0,
                "level": 1,
                "funding": 1.0,
                "legacy_kind": 0,
                "existing": True,
            })
            state["regions"][rid]["industry"] = state["regions"][rid].get("industry", 0) + 4

    # Player country announced in news.
    add_news(
        state,
        f"Сценарий «{state.get('scenario_name', state['scenario'])}»: {p['name']}",
        f"Под управлением игрока — {p['name']}. Столица: {p['capital']}. Данные сценария: {p['gdp_year']}.",
        "Моя страна", 3, player, lon, lat,
    )
    add_news(state, "Мировая экономика начала год с умеренного роста",
             "Инвесторы оценивают перспективы промышленности и энергетики неоднозначно.",
             "Экономика", 2)
    add_news(state, "ООН призвала страны к расширению научного сотрудничества",
             "Инициатива касается энергетики, медицины и климатических исследований.",
             "Дипломатия", 2)

    state["advisor"]["messages"] = [{
        "role": "assistant",
        "text": "Здравствуйте. Я ваш советник. Помогу разобраться в экономике, бюджете и механиках игры. "
                "Переписка со мной не влияет на мир и не видна другим государствам.",
        "day": 0,
    }]

    state["stats"]["history"] = [{
        "day": 0,
        "gdp": p["gdp"],
        "population": p["population"],
        "debt": p["debt"],
        "unemployment": p["unemployment"],
        "inflation": p["inflation"],
        "stability": p["stability"],
        "cash": p["cash"],
    }]

    # Production stock initialization.
    for key in ("infantry", "tank", "apc", "artillery", "aircraft", "helicopter", "missile", "ship",
                "ammo", "electronics", "machinery", "consumer", "medical"):
        state["production"]["stock"].setdefault(key, 0)

    state["production"]["capacity_base"] = 12
