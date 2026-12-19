"""Server-side movement of player formations along paths."""
from __future__ import annotations

import math

from .lifecycle import add_journal, add_news

SPEED = {
    "infantry": 35.0, "tank": 62.0, "apc": 85.0, "artillery": 49.0,
    "aircraft": 640.0, "helicopter": 290.0, "missile": 45.0, "ship": 450.0,
}


def haversine_km(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def _speed(unit: dict, state: dict) -> float:
    kind = unit.get("kind", "infantry")
    from .fleet import pace
    base = pace(kind, unit.get("model"))
    if kind not in ("ship", "aircraft", "helicopter"):
        for b in state.get("buildings", []):
            if b["type"] == "road" and b["status"] == "active" and b["country"] == unit["country"] and haversine_km(unit["lon"],unit["lat"],b["lon"],b["lat"]) <= 50:
                base *= 1.3
                break
    return base * max(0.35, float(unit.get("hp", 100)) / 100.0)


def order_move(state: dict, unit_ids: list[str], lon: float, lat: float, path: list[dict] | None = None) -> list[dict]:
    cc = state["player"]
    moved = []
    wants = set(unit_ids)
    for u in state["units"]:
        if u["id"] not in wants or u.get("country") != cc:
            continue
        pts = []
        for p in (path or []):
            try:
                pts.append({"lon": float(p["lon"]), "lat": float(p["lat"])})
            except Exception:
                continue
        pts.append({"lon": float(lon), "lat": float(lat)})
        total = 0.0
        prev = (float(u["lon"]), float(u["lat"]))
        for p in pts:
            total += haversine_km(prev[0], prev[1], p["lon"], p["lat"])
            prev = (p["lon"], p["lat"])
        spd = _speed(u, state)
        eta = max(1, int(math.ceil(total / spd))) if total > 0.5 else 0
        u["goal"] = {
            "lon": float(lon), "lat": float(lat), "path": pts,
            "eta_days": eta, "total_km": round(total, 1),
        }
        u["status"] = "moving" if eta > 0 else "ready"
        if eta == 0:
            u["lon"], u["lat"] = float(lon), float(lat)
            u["goal"] = None
        moved.append(u)
    if moved and any(u.get("status") == "moving" for u in moved):
        names = ", ".join(u["name"] for u in moved[:3])
        add_journal(state, f"Приказ на перемещение: {names}" + ("…" if len(moved) > 3 else ""))
    return moved


def stop_units(state: dict, unit_ids: list[str]) -> list[dict]:
    wants = set(unit_ids)
    out = []
    for u in state["units"]:
        if u["id"] in wants and u.get("country") == state["player"]:
            if u.get("goal"):
                u["goal"] = None
                u["status"] = "ready"
                out.append(u)
    if out:
        add_journal(state, f"Перемещение остановлено: {len(out)} формирований")
    return out


def simulate_units(state: dict) -> None:
    for u in state["units"]:
        goal = u.get("goal")
        if not goal:
            continue
        speed = _speed(u, state)
        budget = speed
        path = goal.get("path") or [{"lon": goal["lon"], "lat": goal["lat"]}]
        x, y = float(u["lon"]), float(u["lat"])
        while budget > 1e-6 and path:
            dest = path[0]
            d = haversine_km(x, y, dest["lon"], dest["lat"])
            if d <= 0.02:
                path.pop(0)
                continue
            f = min(1.0, budget / d)
            x += (dest["lon"] - x) * f
            y += (dest["lat"] - y) * f
            budget -= d * f
            if f >= 1.0:
                path.pop(0)
        u["lon"], u["lat"] = round(x, 4), round(y, 4)
        if not path:
            u["goal"] = None
            u["status"] = "ready"
            if u.get("country") == state["player"]:
                add_journal(state, f"Формирование прибыло к месту назначения: {u['name']}")
                add_news(state, f"Формирование «{u['name']}» завершило марш передислокацию",
                         "Подразделение прибыло в назначенный район.",
                         "Моя страна", 1, u.get("country"), u["lon"], u["lat"])
        else:
            goal["path"] = path
            goal["lon"], goal["lat"] = path[-1]["lon"], path[-1]["lat"]
            # Re-estimate distance and ETA.
            rem = 0.0
            px, py = x, y
            for p in path:
                rem += haversine_km(px, py, p["lon"], p["lat"])
                px, py = p["lon"], p["lat"]
            goal["total_km"] = round(rem, 1)
            goal["eta_days"] = max(1, int(math.ceil(rem / max(1.0, speed))))
            u["status"] = "moving"
