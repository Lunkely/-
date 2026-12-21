"""Time advance orchestration: day-by-day authoritative simulation with interrupts."""
from __future__ import annotations

from datetime import date
from typing import Any

from . import construction, diplomacy, economy, events, initiatives, production, scenarios, technology, units
from .config import MAX_ADVANCE_DAYS
from .lifecycle import add_journal, add_news, date_at, date_str


def _target_day(state: dict, target_date: str | None) -> int | None:
    if not target_date:
        return None
    try:
        d = date.fromisoformat(str(target_date)[:10])
    except Exception:
        return None
    if state.get("start_date"):
        try:
            base = date.fromisoformat(str(state["start_date"])[:10])
            return (d - base).days
        except Exception:
            pass
    base = date(2026, 1, 1)
    return (d - base).days - int(state.get("epoch_day", 0) or 0)


def _snapshot(state: dict) -> dict:
    cs = state["countries"][state["player"]]
    return {
        "gdp": round(cs["gdp"], 2), "population": round(cs["population"]),
        "debt_pct": round(cs["debt_pct"], 1), "unemployment": round(cs["unemployment"], 2),
        "inflation": round(cs["inflation"], 2), "stability": round(cs["stability"], 1),
        "support": round(cs["gov_support"], 1), "cash": round(cs["cash"], 2),
        "life": round(cs["life"], 2), "government": cs.get("government"),
    }


def operational_report(state: dict, completed_projects: list[dict]) -> dict:
    """Build the practical construction, production and shortage report for the player."""
    cc = state["player"]
    cs = state["countries"][cc]
    buildings = [
        {
            "id": b.get("id"), "name": b.get("name") or b.get("type"),
            "region": (state.get("regions", {}).get(b.get("region")) or {}).get("name", ""),
            "days_left": max(0, int(b.get("days_left", 0) or 0)),
            "progress": round(float(b.get("progress", 0.0) or 0.0) * 100),
            "paused": bool(b.get("paused")),
        }
        for b in state.get("buildings", [])
        if b.get("country") == cc and b.get("status") == "building"
    ]
    orders = [
        {
            "id": o.get("id"), "name": o.get("name") or o.get("recipe"),
            "quantity": int(o.get("quantity", 1) or 1),
            "days_left": max(0, int(o.get("days_left", 0) or 0)),
        }
        for o in (state.get("production") or {}).get("orders", [])
        if o.get("country") == cc and o.get("status") == "active"
    ]
    resources: list[dict] = []
    shortages: list[str] = []
    try:
        from .world import world as world_data
        resource_labels = {
            key: value.get("name", key)
            for key, value in world_data.resource_cfg.get("resources", {}).items()
        }
    except Exception:
        resource_labels = {}
    for key, resource in (cs.get("resources") or {}).items():
        if not isinstance(resource, dict):
            continue
        stock = max(0.0, float(resource.get("stock", 0.0) or 0.0))
        production_rate = max(0.0, float(resource.get("production", 0.0) or 0.0))
        consumption = max(0.0, float(resource.get("consumption", 0.0) or 0.0))
        import_rate = max(0.0, float(resource.get("import", 0.0) or 0.0))
        if consumption <= production_rate:
            continue
        cover_days = stock / consumption if consumption > 0 else None
        record = {
            "key": key,
            "name": resource_labels.get(key, key.replace("_", " ").capitalize()),
            "stock": round(stock, 3),
            "production_daily": round(production_rate, 5),
            "consumption_daily": round(consumption, 5),
            "import_daily": round(import_rate, 5),
            "reserve_days": round(cover_days, 1) if cover_days is not None else None,
        }
        resources.append(record)
        if cover_days is not None and cover_days < 14:
            shortages.append(
                f"{record['name']}: запас примерно на {cover_days:.0f} дн.; "
                f"потребность покрывается импортом"
            )
    resources.sort(key=lambda r: (r["reserve_days"] if r["reserve_days"] is not None else 10**9))
    production_state = state.get("production") or {}
    line_capacity = int(production_state.get("capacity_base", 12)) + int(production_state.get("capacity_bonus", 0))
    used_lines = len(orders)
    manpower_base = float(cs.get("reservists", 0.0) or 0.0)
    if manpower_base <= 0:
        manpower_base = max(1000.0, float(cs.get("population", 0.0) or 0.0) * 0.005)
    manpower = max(0.0, manpower_base - float(cs.get("manpower_used", 0.0) or 0.0))
    if used_lines >= line_capacity:
        shortages.append("Нет свободных производственных линий.")
    if manpower < 1000:
        shortages.append(f"Мало доступного личного состава: {manpower:.0f}.")
    try:
        budget = economy.daily_budget(state, cs)
        daily_balance = float(budget.get("balance", 0.0) or 0.0)
        if daily_balance < 0 and float(cs.get("cash", 0.0) or 0.0) < abs(daily_balance) * 30:
            shortages.append("Казны при текущем дефиците может хватить менее чем на месяц.")
    except (TypeError, ValueError):
        daily_balance = 0.0
    return {
        "completed_buildings": [p for p in completed_projects if p.get("type") == "building"],
        "completed_orders": [p for p in completed_projects if p.get("type") == "order"],
        "construction": buildings[:80],
        "production_orders": orders[:80],
        "production_lines": {"used": used_lines, "capacity": line_capacity, "free": max(0, line_capacity - used_lines)},
        "manpower_available": round(manpower),
        "resource_watch": resources[:12],
        "shortages": shortages[:20],
        "daily_budget_balance": round(daily_balance, 4),
    }


def advance(state: dict, days: int = 1, stop: list[str] | None = None, target_date: str | None = None,
            stop_event_importance: int = 4, cancel_event=None, world=None) -> dict:
    """Advance the world day by day. Returns a summary; state is mutated in place.

    stop tokens: "event" (significant world/player event), "project" (construction/order finished),
    "crisis", "election", "budget", "date" (target_date reached). Max days capped at 15000.
    """
    days = int(max(1, min(MAX_ADVANCE_DAYS, days)))
    stop = set(stop or [])
    target_day = _target_day(state, target_date) if ("date" in stop or target_date) else None
    start_day = state["day"]
    start_date = date_str(state)
    start_snapshot = _snapshot(state)
    known_news = {n.get("id") for n in state["news"] if isinstance(n, dict)}
    known_journal = {j.get("id") for j in state["journal"] if isinstance(j, dict)}
    stop_reason = None
    stop_detail = None
    days_done = 0
    results = []
    project_done: list[dict] = []
    significant_events: list[dict] = []

    for _ in range(days):
        if cancel_event is not None and cancel_event.is_set():
            stop_reason = "cancelled"
            stop_detail = "Перемотка времени отменена игроком"
            break
        state["day"] += 1
        days_done += 1
        d = state["day"]
        state["date"] = date_str(state)

        from . import plans
        daily = plans.process(state, world)
        results.extend(daily)
        counter = next((r for r in daily if r["status"] == "counter"), None)
        if counter:
            stop_reason, stop_detail = "decision", counter["message"]

        # 1. Movement and construction/production.
        from . import conflict
        # The night leading into this date precedes daytime movement.
        from .orders import dispatch
        for battle in state.get("conflicts", {}).values():
            if battle.get("pending", {}).get("night"):
                dispatch(state, battle, world)
        units.simulate_units(state, world)
        conflict.step(state, world)
        before_events = state["events"][0]["id"] if state["events"] else None
        initiatives.step(state)
        if state["events"] and state["events"][0]["id"] != before_events:
            event = state["events"][0]
            if event.get("decision_status") == "pending" and event.get("importance",0)>=4:
                significant_events.append(event)
                stop_reason, stop_detail = "decision", event["title"]
        completed = construction.construction_step(state)
        for b in completed:
            if b.get("country") == state["player"]:
                project_done.append({"type": "building", "id": b["id"], "name": b["name"], "region": b.get("region_name")})
        tech_done = technology.step(state)
        for t in tech_done:
            if t.get("country") == state["player"]:
                project_done.append(t)
        finished_orders = production.production_step(state)
        for o in finished_orders:
            if o.get("country") == state["player"]:
                project_done.append({"type": "order", "id": o["id"], "name": o["name"], "quantity": o.get("units_total")})

        # 2. Player economy daily.
        step_info = economy.player_step(state)

        # 3. Market daily; world countries monthly.
        economy.market_step(state)
        if d % 30 == 0:
            economy.world_step_monthly(state)
        diplomacy.agreements_step(state)
        diplomacy.incoming_step(state)
        diplomacy.foreign_step(state)

        # 4. Elections and events.
        for n in economy.check_elections(state):
            if not isinstance(n, dict):
                continue
            if n.get("importance", 0) >= 3 and n.get("country") == state["player"]:
                significant_events.append(n)
                election_text = (str(n.get("title") or "") + " " + str(n.get("text") or "")).lower()
                if "election" in stop and "выбор" in election_text:
                    stop_reason = "election"
                    stop_detail = n.get("title") or n.get("text")
        daily_events = list(events.events_step(state))
        from . import stories
        daily_events.extend(stories.step(state))
        daily_events.extend(scenarios.events_step(state))
        for ev in daily_events:
            if not isinstance(ev, dict) or not ev:
                continue
            try:
                ev_importance = int(ev.get("importance", 0) or 0)
            except (TypeError, ValueError):
                ev_importance = 0
            if ev.get("decision_status") == "pending" and ev.get("country") == state["player"] and ev_importance >= 4:
                stop_reason, stop_detail = "decision", ev.get("title")
            if ev_importance >= stop_event_importance:
                significant_events.append(ev)

        # 5. Stop checks.
        cs = state["countries"][state["player"]]
        if stop_reason is None:
            if target_day is not None and d >= target_day:
                stop_reason = "date"
                stop_detail = date_at(state, d)
            elif "project" in stop and project_done:
                stop_reason = "project"
                stop_detail = project_done[-1].get("name")
            elif "crisis" in stop and (cs["stability"] < 32 or cs["inflation"] > 22 or cs["unemployment"] > 18):
                stop_reason = "crisis"
                stop_detail = f"стабильность {cs['stability']:.0f}%, инфляция {cs['inflation']:.1f}%, безработица {cs['unemployment']:.1f}%"
            elif "event" in stop and significant_events:
                stop_reason = "event"
                stop_detail = significant_events[-1].get("title")
            elif "budget" in stop and step_info.get("deficit"):
                stop_reason = "budget"
                borrowed = float(step_info.get("borrowed", 0.0) or 0.0)
                stop_detail = "Казна исчерпана" + (f": заём {borrowed:.2f}" if borrowed > 0 else "")
        if stop_reason:
            break

    end_snapshot = _snapshot(state)
    delta = {}
    for k in end_snapshot:
        a, b = start_snapshot.get(k), end_snapshot.get(k)
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            delta[k] = round(b - a, 3)
    if days_done > 0:
        add_journal(
            state,
            f"Время: {date_at(state, start_day)} → {date_at(state, state['day'])} ({days_done} дн.)"
            + (f" · остановка: {stop_detail}" if stop_reason else ""),
            kind="time",
        )
    new_news = [n for n in state["news"] if isinstance(n, dict) and n.get("id") not in known_news]
    new_journal = [j for j in state["journal"] if isinstance(j, dict) and j.get("id") not in known_journal]
    summary = {
        "plan_results": results,
        "days": days_done,
        "from_day": start_day,
        "to_day": state["day"],
        "from_date": start_date,
        "to_date": date_str(state),
        "from_label": date_at(state, start_day),
        "to_label": date_at(state, state["day"]),
        "stop_reason": stop_reason,
        "stop_detail": stop_detail,
        "new_news": new_news,
        "new_journal": new_journal,
        "projects": project_done,
        "operations": operational_report(state, project_done),
        "events": significant_events[:20],
        "delta": delta,
        "snapshot": end_snapshot,
        "stats": economy.snapshot_stats(state),
    }
    return summary


def projection(state: dict, days: int) -> dict:
    """Cheap estimate of change over N days for the time-advance preview (no state mutation)."""
    cs = state["countries"][state["player"]]
    bud = economy.daily_budget(state, cs)
    days = max(1, min(3650, int(days)))
    return {
        "days": days,
        "balance": round(bud["balance"] * days, 2),
        "cash": round(cs["cash"] + bud["balance"] * days, 2),
        "interest": round(bud["interest"] * days, 2),
        "revenue": round(bud["revenue"] * days, 2),
        "spending": round(bud["spending"] * days, 2),
    }
