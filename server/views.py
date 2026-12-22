"""Compact client views of the authoritative state."""
from __future__ import annotations

import copy
from typing import Any

from . import construction, diplomacy, economy, production
from .lifecycle import date_at, date_str
from .world import CONTINENTS


def country_summary(state: dict, cc: str) -> dict:
    cs = state["countries"][cc]
    player = state["player"]
    return {
        "cc": cc,
        "fuel_output": {k: cs.get("resources", {}).get(k, {}).get("production", 0)
                        for k in ("oil", "gas", "coal")},
        "name": cs["name"],
        "flag": cs.get("flag", cc),
        "color": cs.get("color", "#4f8fb0"),
        "continent": CONTINENTS.get(cc) if cs.get("continent") in ("Другое", "", None) and cc in CONTINENTS else cs.get("continent", ""),
        "capital": cs.get("capital", ""),
        "gdp_usd": round(cs.get("gdp_usd", 0.0), 2),
        "gdp": round(cs.get("gdp", 0.0), 2),
        "population": round(cs.get("population", 0.0)),
        "currency": cs.get("currency", "USD"),
        "symbol": cs.get("symbol", "$"),
        "fx": cs.get("fx", 1.0),
        "stability": round(cs.get("stability", 0.0), 1),
        "growth": round(cs.get("growth", 0.0), 2),
        "government": cs.get("government", ""),
        "relation": None if cc == player else round(float(state["countries"][player].get("relations", {}).get(cc, 50.0)), 1),
        "regions_count": len(cs.get("regions", [])),
    }


def player_view(state: dict) -> dict:
    cc = state["player"]
    cs = copy.deepcopy(state["countries"][cc])
    cs.pop("relations", None)
    cs["relation_count"] = len(state["countries"][cc].get("relations", {}))
    cs["region_ids"] = list(cs.get("regions", []))
    cs["regions"] = len(cs.get("regions", []))
    return cs


def client_state(state: dict, save_id: str | None = None, meta: dict | None = None,
                 snapshots: list[dict] | None = None) -> dict:
    cc = state["player"]
    try:
        from .world import world as _world
    except Exception:
        _world = None
    from .frontiers import borders, sector
    player_regions = {}
    for rid in state["countries"][cc].get("regions", []):
        r = state["regions"].get(rid)
        if r:
            rr = dict(r)
            rr["history"] = (rr.get("history") or [])[:8]
            if _world is not None:
                zi = rr.get("zone")
                if isinstance(zi, int) and 0 <= zi < len(_world.zones):
                    z = _world.zones[zi]
                    c = z.get("centroid")
                    if c:
                        rr["centroid"] = [round(float(c[0]), 4), round(float(c[1]), 4)]
                    rr["bbox"] = z.get("bbox")
            player_regions[rid] = rr
    active_mods = [m for m in state.get("modifiers", []) if m.get("cc") in (cc, "*") and m.get("expires_day", 0) > state["day"]]
    player_units = [u for u in state.get("units", []) if u.get("country") == cc]
    orders = [production.order_view(state, o) for o in state["production"].get("orders", []) if o.get("country") == cc]
    agreements = sorted(state.get("agreements", []), key=lambda a: (a.get("status") != "active", -a.get("signed_day", 0)))[:120]
    all_events = state.get("events", [])
    pending_events = [
        event for event in all_events
        if event.get("decision_status") == "pending" and event.get("choices")
    ]
    pending_event_ids = {event["id"] for event in pending_events}
    visible_events = pending_events + [
        event for event in all_events if event.get("id") not in pending_event_ids
    ][:max(0, 60 - len(pending_events))]
    # Keep historical items in the save, but never mix them into the current turn.
    start = (state.get("summary") or {}).get("from_day")
    all_news = [n for n in state.get("news", []) if start is None or n.get("day", -1) > start]
    pending_news = [
        item for item in all_news if item.get("event_id") in pending_event_ids
    ]
    pending_news_ids = {item.get("id") for item in pending_news}
    visible_news = pending_news + [
        item for item in all_news if item.get("id") not in pending_news_ids
    ][:max(0, 100 - len(pending_news))]
    return {
        "save_id": save_id,
        "meta": meta,
        "day": state["day"],
        "date": state["date"],
        "date_label": date_at(state, state["day"]),
        "scenario": state.get("scenario", "world2026"),
        "scenario_name": state.get("scenario_name") or ("Современный мир 2026" if state.get("scenario") == "world2026" else "Мир 2024"),
        "start_date": state.get("start_date") or ("2026-01-01" if state.get("scenario") == "world2026" else "2024-06-01"),
        "epoch_day": state.get("epoch_day", 0),
        "difficulty": state.get("difficulty", "normal"),
        "rules": state.get("rules", {}),
        "player": cc,
        "player_country": player_view(state),
        "regions": player_regions,
        "countries": {c: country_summary(state, c) for c in state["countries"]},
        "buildings": construction.list_buildings(state, cc),
        "production": {**production.catalog_view(state, cc), "orders_all": orders[-80:]},
        "units": player_units,
        "damaged_homes": {str(r["zone"]): r["damaged_homes"] for r in state["regions"].values()
                          if r.get("damaged_homes") and "zone" in r},
        "frontiers": borders(state, _world),
        "conflicts": {zone: {**{k: v for k, v in entry.items() if k != "return_points"},
                             "ring": sector(entry["zone"],entry["progress"],entry.get("east",False)) if 0 < entry["progress"] < 100 else None}
                      for zone, entry in state.get("conflicts", {}).items()},
        "chats": diplomacy.list_chats(state, cc),
        "advisor": state.get("advisor", {"messages": []}),
        "news": visible_news,
        "journal": state.get("journal", [])[:100],
        "agreements": agreements,
        "events": visible_events,
        "market": state.get("market", {}),
        "modifiers": active_mods,
        "snapshots": snapshots or [],
        "can_undo_turn": bool(state.get("turn_undo")) and any(
            s["id"] == state.get("turn_undo") for s in snapshots or []),
        "stats": {
            **economy.snapshot_stats(state),
            "history": (state.get("stats", {}).get("history") or [])[-120:],
        },
        "owner_changes": state.get("owner_changes", {}),
        "plans": state.get("plans", []),
        "plan_history": state.get("plan_history", [])[-30:],
        "summary": state.get("summary"),
        "action_drafts": state.get("action_drafts", [])[:40],
        "ai_memory": state.get("ai_memory", {}),
        "created_at": state.get("created_at"),
        "legacy": state.get("legacy"),
        "branch_info": state.get("branch_info"),
    }
