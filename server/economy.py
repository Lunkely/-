"""Economic simulation for the player country and the rest of the world."""
from __future__ import annotations

import math
import random
from typing import Any

from .config import DIFFICULTY
from .lifecycle import add_news, date_str, next_id
from . import politics


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def _mods(state: dict, cc: str, field: str) -> float:
    total = 0.0
    day = state["day"]
    for m in state.get("modifiers", []):
        if not isinstance(m, dict):
            continue
        if m.get("cc") not in (cc, "*") or m.get("field") != field:
            continue
        try:
            expires = float(m.get("expires_day", 0))
            delta = float(m.get("delta", 0.0))
        except (TypeError, ValueError):
            continue
        if math.isfinite(expires) and math.isfinite(delta) and expires > day:
            total += delta
    return total


def _cleanup_modifiers(state: dict) -> None:
    day = state["day"]
    out = []
    for m in state.get("modifiers", []):
        if not isinstance(m, dict):
            continue
        try:
            expires = float(m.get("expires_day", 0))
        except (TypeError, ValueError):
            continue
        if math.isfinite(expires) and expires > day:
            out.append(m)
    state["modifiers"] = out


def resource_unit_scale(unit: Any) -> float:
    """Physical units per stored resource unit, derived from the unit label."""
    u = str(unit or "").lower()
    if u.startswith("млн"):
        return 1_000_000.0
    if u.startswith("тыс"):
        return 1_000.0
    if "гвт" in u:  # GWh of electricity, price is per MWh
        return 1_000.0
    return 1.0


def _finite_price(value: Any) -> float | None:
    try:
        num = float(value)
    except Exception:
        return None
    if not math.isfinite(num) or num < 0.0:
        return None
    return num


def resource_price_local(state: dict, cs: dict, key: str) -> float:
    """World price in bn local currency per stored resource unit.

    The engine stores resource flows in aggregated game units and prices them
    at market_price / 1000 world-currency units, matching construction and
    production steel accounting. Invalid market values fall back to the base
    price, then to the reference catalogue price.
    """
    m = (state.get("market") or {}).get(key) or {}
    price_f = _finite_price(m.get("price"))
    if price_f is None:
        price_f = _finite_price(m.get("base_price"))
    if price_f is None:
        try:
            from .world import world
            info = world.resource_cfg.get("resources", {}).get(key) or {}
        except Exception:
            info = {}
        price_f = _finite_price(info.get("price"))
    if price_f is None:
        price_f = 100.0
    try:
        fx = float(cs.get("fx", 1.0))
    except Exception:
        fx = 1.0
    if not math.isfinite(fx) or fx <= 0.0:
        fx = 1.0
    return price_f / 1000.0 * fx


def _resource_reserve_days(key: str) -> float:
    try:
        from .world import world
        return max(1.0, float(world.resource_cfg.get("resources", {}).get(key, {}).get("reserve_days", 45.0)))
    except Exception:
        return 45.0


def resource_effective_production(state: dict, cs: dict, key: str, r: dict) -> float:
    """Base production multiplied by active modifiers without compounding state."""
    base = max(0.0, float(r.get("production", 0.0) or 0.0))
    cc = str(cs.get("cc") or state.get("player") or "")
    factor = 1.0 + _mods(state, cc, f"prod_{key}")
    bonus = (cs.get("prod_bonus") or {}).get(key, 0.0)
    try:
        factor += float(bonus)
    except Exception:
        pass
    return max(0.0, base * max(0.0, factor))


def add_modifier(state: dict, cc: str, field: str, delta: float, days: int, source: str = "") -> None:
    state.setdefault("modifiers", []).append({
        "id": next_id(state, "m"),
        "cc": cc,
        "field": field,
        "delta": delta,
        "expires_day": state["day"] + days,
        "source": source,
    })


def spending_total(cs: dict) -> float:
    return sum(float(v) for v in cs.get("spending", {}).values()) + politics.modifiers(cs)["spending"]


def daily_budget(state: dict, cs: dict) -> dict:
    """Return detailed daily budget figures in bn local currency."""
    gdp = max(1.0, float(cs["gdp"]))
    revenue = gdp * float(cs["tax"]) / 100.0 / 365.0
    # Consumption taxes and other revenues make actual revenue slightly higher than tax share.
    revenue *= 1.06
    interest_rate = 1.5 + max(0.0, cs["debt_pct"] - 60.0) * 0.035
    interest = cs["debt"] * interest_rate / 100.0 / 365.0
    spending = gdp * spending_total(cs) / 100.0 / 365.0 + interest
    balance = revenue - spending
    return {
        "revenue": revenue,
        "spending": spending,
        "interest": interest,
        "balance": balance,
        "interest_rate": interest_rate,
    }


def _region_average(state: dict, cs: dict, field: str) -> float:
    regs = [state["regions"][r] for r in cs.get("regions", []) if r in state["regions"]]
    if not regs:
        return 50.0
    total = sum(float(r.get(field, 50.0)) * max(1.0, r.get("population", 1)) for r in regs)
    weight = sum(max(1.0, r.get("population", 1)) for r in regs)
    return total / weight if weight else 50.0


def player_step(state: dict) -> dict:
    """Advance the player's country by one day."""
    cc = state["player"]
    cs = state["countries"][cc]
    political = politics.modifiers(cs)
    diff = DIFFICULTY.get(state.get("difficulty", "normal"), DIFFICULTY["normal"])
    rules = state.get("rules", {})
    realism = _clamp(float(rules.get("economy_realism", 0.7)), 0.0, 1.0)
    rng = random.Random(state["rng_seed"] + state["day"] * 7919 + 17)
    _cleanup_modifiers(state)

    gdp = max(1.0, float(cs["gdp"]))
    education = _region_average(state, cs, "education")
    healthcare = _region_average(state, cs, "healthcare")
    infrastructure = _region_average(state, cs, "infrastructure")
    power = _region_average(state, cs, "power")
    industry = sum(float(state["regions"][r].get("industry", 0.0)) for r in cs.get("regions", []) if r in state["regions"])
    spending = cs["spending"]
    tax = float(cs["tax"])
    deficit_ratio = (spending_total(cs) + 3.0 - (tax * 1.06)) / 100.0

    # Growth: fundamentals minus tax drag and deficit pressure plus random shocks.
    base_growth = 1.6 + diff["growth"] + (education - 50) * 0.012 + (infrastructure - 50) * 0.014
    base_growth += (healthcare - 50) * 0.004 + (power - 50) * 0.006 + min(1.2, industry * 0.06)
    base_growth -= (tax - 40) * 0.035 + max(0.0, deficit_ratio) * 4.0
    base_growth += float(spending.get("science", 0)) * 0.12 + float(spending.get("infra", 0)) * 0.08
    base_growth -= float(spending.get("def", 0)) * 0.02
    base_growth += political["growth"]
    base_growth += float(cs.get("building_growth", 0.0))
    base_growth += _mods(state, cc, "growth") + cs.get("growth_shock", 0.0) * 0.5
    try:
        from . import technology
        tb = technology.bonuses(state, cc)
        base_growth += float(tb.get("growth", 0.0)) + float(tb.get("infrastructure", 0.0)) * 0.02
    except Exception:
        pass
    base_growth = _clamp(base_growth, -8.0, 8.0)

    # Regional industry supports productivity, but diminishing returns.
    productivity = 1.0 + min(0.35, industry * 0.008)
    today_growth = base_growth * productivity + rng.gauss(0, 0.06) * (0.4 + realism)
    cs["growth"] = round(cs["growth"] * 0.92 + base_growth * 0.08, 3)
    gdp_new = gdp * (1.0 + today_growth / 100.0 / 365.0)

    # Budget.
    bud = daily_budget(state, cs)
    cs["cash"] += bud["balance"]
    deficit = False
    borrowed = 0.0
    if cs["cash"] < 0:
        borrowed = -cs["cash"]
        deficit = True
        cs["debt"] += borrowed
        cs["cash"] = 0.0
    elif cs["cash"] > gdp * 0.02 and cs["debt"] > 0:
        repay = min(cs["cash"] - gdp * 0.015, cs["debt"])
        cs["debt"] -= repay
        cs["cash"] -= repay
    cs["gdp"] = gdp_new
    cs["gdp_local"] = gdp_new
    fx = float(cs.get("fx", 1.0) or 1.0)
    if not math.isfinite(fx) or fx <= 0.0:
        fx = 1.0
    cs["gdp_usd"] = gdp_new / fx
    cs["gdp_per_capita"] = cs["gdp_usd"] * 1e9 / max(1.0, cs["population"])
    cs["debt_pct"] = cs["debt"] / max(1.0, gdp_new) * 100.0

    # Inflation: mean-reverting target with demand and energy pressure.
    target_infl = 2.0 + (today_growth - base_growth) * 0.5 + _mods(state, cc, "inflation") + float(spending.get("social", 0)) * 0.005
    cs["inflation"] += (target_infl - cs["inflation"]) * (1.0 / 180.0) + rng.gauss(0, 0.004)
    cs["inflation"] = _clamp(cs["inflation"], -3.0, 200.0)

    # Apply changes in actual industrial employment once, including closures.
    from . import production
    jobs = sum(b.get("jobs", 0) * b.get("level", 1) for b in state.get("buildings", [])
               if b.get("country") == state["player"] and b.get("status") == "active")
    jobs += sum(o.get("manpower", 0) for o in state.get("production", {}).get("orders", [])
                if o.get("country") == state["player"] and o.get("status") == "active"
                and o.get("recipe") not in production.MILITARY_RECIPES)
    workforce = max(1, cs["population"] * .5)
    cs["unemployment"] -= 100 * (jobs - cs.get("industrial_jobs", 0)) / workforce
    cs["industrial_jobs"] = jobs
    # Unemployment: Okun's law (annual % gap / 365) with sluggish adjustment.
    potential = 1.8 + float(diff.get("growth", 0.0))
    gap = today_growth - potential
    cs["unemployment"] += -0.35 * gap / 365.0 + rng.gauss(0, 0.002)
    cs["unemployment"] += _mods(state, cc, "unemployment") * 0.001
    cs["unemployment"] = _clamp(cs["unemployment"], 1.2, 60.0)
    try:
        from . import technology
        tb = technology.bonuses(state, cc)
        if tb.get("life"):
            cs["life"] = _clamp(cs["life"] + float(tb["life"]) * 0.00015, 35.0, 95.0)
        if tb.get("stability"):
            cs["stability"] = _clamp(cs["stability"] + float(tb["stability"]) * 0.002, 4.0, 98.0)
    except Exception:
        pass

    # Life expectancy target depends on health spending and income.
    health_pc = gdp_new * 1e9 * float(spending.get("health", 5.0)) / 100.0 / max(1.0, cs["population"])
    life_target = _clamp(64.0 + math.log10(max(100.0, health_pc)) * 5.2 + (healthcare - 50) * 0.05, 45.0, 88.0)
    cs["life"] += (life_target - cs["life"]) * (1.0 / 900.0) + _mods(state, cc, "life") * 0.0006
    cs["life"] = _clamp(cs["life"], 35.0, 90.0)

    # Stability and government support.
    support_target = 42.0 + (cs["life"] - 74.0) * 1.1 - (cs["unemployment"] - 6.0) * 1.2 - (cs["inflation"] - 3.0) * 0.35 - max(0.0, deficit_ratio) * 120.0
    support_target += _mods(state, cc, "support") + _mods(state, cc, "stability") * 0.6
    support_target += political["support"]
    cs["gov_support"] += (support_target - cs["gov_support"]) * (1.0 / 240.0)
    cs["gov_support"] = _clamp(cs["gov_support"], 3.0, 97.0)

    stability_target = 62.0 + (cs["life"] - 74.0) * 0.9 + (cs["gov_support"] - 45.0) * 0.45
    stability_target -= max(0.0, cs["unemployment"] - 8.0) * 1.2 + max(0.0, cs["inflation"] - 6.0) * 0.5
    stability_target += _mods(state, cc, "stability") + diff["stability"] * 0.5
    stability_target += political["stability"]
    cs["stability"] += (stability_target - cs["stability"]) * (1.0 / 300.0)
    cs["stability"] = _clamp(cs["stability"], 5.0, 98.0)

    # Popularity of parties drifts with government support.
    _sync_parties(cs)
    politics.advance(cs)

    # Credit rating.
    if cs["debt_pct"] < 45 and cs["growth"] > 1:
        cs["credit_rating"] = "AA"
    elif cs["debt_pct"] < 65:
        cs["credit_rating"] = "A"
    elif cs["debt_pct"] < 90:
        cs["credit_rating"] = "BBB"
    elif cs["debt_pct"] < 120:
        cs["credit_rating"] = "BB"
    else:
        cs["credit_rating"] = "B"

    # Resource production/consumption update for player.
    _country_resources_step(state, cs)

    # Player cash used by the UI mirrors state cash in bn local currency.
    # Monthly checks.
    if state["day"] % 30 == 0:
        _monthly_record(state, cs)

    return {
        "gdppc": cs["gdp_per_capita"],
        "balance": bud["balance"],
        "deficit": deficit,
        "borrowed": round(borrowed, 3),
    }


def _sync_parties(cs: dict) -> None:
    parties = cs.get("parties") or []
    if not parties:
        return
    gov = next((p for p in parties if p["name"] == cs.get("government")), None)
    if gov is not None:
        gov["support"] = round(cs["gov_support"], 1)
    # Normalize all parties to ~100%.
    total = sum(float(p["support"]) for p in parties) or 1.0
    if abs(total - 100.0) > 0.5:
        for p in parties:
            p["support"] = round(max(0.5, float(p["support"]) * 100.0 / total), 1)


def _monthly_record(state: dict, cs: dict) -> None:
    hist = state.setdefault("stats", {}).setdefault("history", [])
    hist.append({
        "day": state["day"],
        "gdp": round(cs["gdp"], 2),
        "population": cs["population"],
        "debt": round(cs["debt"], 2),
        "unemployment": round(cs["unemployment"], 2),
        "inflation": round(cs["inflation"], 2),
        "stability": round(cs["stability"], 2),
        "cash": round(cs["cash"], 2),
    })
    if len(hist) > 600:
        state["stats"]["history"] = hist[-600:]


def _settle_resource(state: dict, cs: dict, key: str, r: dict, days: int = 1) -> float:
    """Move one resource stock through flows for ``days`` days.

    Modifiers scale effective daily production for the calculation without
    compounding it back into state. Surplus above the reserve target is
    exported, deficit is covered from stock and then imported. Returns the
    trade value in bn local currency (positive = export income).
    """
    price_local = resource_price_local(state, cs, key)
    try:
        fx = float(cs.get("fx", 1.0))
    except Exception:
        fx = 1.0
    if not math.isfinite(fx) or fx <= 0.0:
        fx = 1.0
    r["price"] = round(price_local * 1000.0 / fx, 5)
    base_prod = max(0.0, float(r.get("production", 0.0) or 0.0))
    cons = max(0.0, float(r.get("consumption", 0.0) or 0.0))
    eff_prod = resource_effective_production(state, cs, key, r)
    r["production"] = round(base_prod, 8)
    r["consumption"] = round(cons, 5)
    days = max(1, int(days))
    net = (eff_prod - cons) * days
    stock = max(0.0, float(r.get("stock", 0.0) or 0.0))
    target = max(eff_prod, cons) * _resource_reserve_days(key) * 0.8
    order = r.get("order", {})
    if order.get("mode") in ("import", "export", "stop"):
        amount = max(0.0, min(1e6, float(order.get("amount", 0)))) * days
        imported = amount if order["mode"] == "import" else 0.0
        exported = min(amount, max(0, stock + net)) if order["mode"] == "export" else 0.0
        stock += net + imported - exported
        r["import"], r["export"] = round(imported/days, 5), round(exported/days, 5)
        trade_value = (exported-imported)*price_local
    elif net >= 0.0:
        room = max(0.0, target - stock)
        to_stock = min(net, room)
        exported = max(0.0, net - to_stock)
        stock += to_stock
        r["import"] = 0.0
        r["export"] = round(exported / days, 5)
        trade_value = exported * price_local
    else:
        deficit = -net
        from_stock = min(stock, deficit)
        stock -= from_stock
        imported = max(0.0, deficit - from_stock)
        r["import"] = round(imported / days, 5)
        r["export"] = 0.0
        trade_value = -imported * price_local
    r["shortage"] = round(max(0, -stock)/days, 5)
    r["stock"] = round(max(0, stock), 8)
    r["trade_value"] = round(trade_value, 6)
    return trade_value


def _country_resources_step(state: dict, cs: dict, days: int = 1) -> None:
    days = max(1, int(days))
    total_trade = 0.0
    for key, r in (cs.get("resources") or {}).items():
        if not isinstance(r, dict):
            continue
        total_trade += _settle_resource(state, cs, key, r, days)
    cs["resource_trade_daily"] = round(total_trade / days, 6)
    cs["resource_trade_total"] = round(float(cs.get("resource_trade_total", 0.0) or 0.0) + total_trade, 6)
    if total_trade:
        cs["cash"] = float(cs.get("cash", 0.0) or 0.0) + total_trade
        if cs["cash"] < 0.0:
            cs["debt"] = float(cs.get("debt", 0.0) or 0.0) - cs["cash"]
            cs["cash"] = 0.0
            cs["debt_pct"] = cs["debt"] / max(1.0, float(cs.get("gdp", 1.0))) * 100.0
        elif float(cs.get("debt", 0.0) or 0.0) > 0.0 and cs["cash"] > float(cs.get("gdp", 1.0)) * 0.02:
            repay = min(cs["cash"] - float(cs.get("gdp", 1.0)) * 0.015, float(cs["debt"]))
            cs["debt"] -= repay
            cs["cash"] -= repay
            cs["debt_pct"] = cs["debt"] / max(1.0, float(cs.get("gdp", 1.0))) * 100.0


def world_step_monthly(state: dict) -> None:
    """Update all non-player countries once per month (lightweight)."""
    day = state["day"]
    _cleanup_modifiers(state)
    try:
        from . import technology
        technology.ai_diffusion(state)
    except Exception:
        pass
    rng = random.Random(state["rng_seed"] + day * 104729)
    diff = DIFFICULTY.get(state.get("difficulty", "normal"), DIFFICULTY["normal"])
    rules = state.get("rules", {})
    crisis_scale = float(rules.get("crises", 1.0)) * diff["crisis"]
    for cc, cs in state["countries"].items():
        if cc == state["player"]:
            continue
        political = politics.modifiers(cs)
        # GDP growth with mean reversion and occasional shocks.
        potential = cs.get("potential_growth", 1.8) + (0.5 if cs["gdp_usd"] < 200 else 0.0) - (0.5 if cs["gdp_usd"] > 4000 else 0.0)
        shock = rng.gauss(0, 0.45) + _mods(state, cc, "growth")
        try:
            from . import technology
            shock += float(technology.bonuses(state, cc).get("growth", 0.0)) * 0.6
        except Exception:
            pass
        if rng.random() < 0.004 * crisis_scale:
            shock -= 3.5 + rng.random() * 3
            if cs["gdp_usd"] > 300:
                add_news(state, f"Финансовые рынки обеспокоены ситуацией в {cs['name']}",
                         "Инвесторы пересматривают риски в преддверии публикации экономической статистики.",
                         "Экономика", 3, cc)
        growth = _clamp(potential * 0.4 + cs.get("growth", 1.8) * 0.6 + shock + political["growth"], -10.0, 10.0)
        cs["growth"] = round(growth, 2)
        cs["gdp"] *= 1.0 + growth / 100.0 / 12.0
        cs["gdp_local"] = cs["gdp"]
        try:
            fx = float(cs.get("fx", 1.0))
        except Exception:
            fx = 1.0
        if not math.isfinite(fx) or fx <= 0.0:
            fx = 1.0
        cs["fx"] = fx
        cs["gdp_usd"] = cs["gdp"] / fx

        # Population drift based on life expectancy (very small).
        pop_growth = _clamp((cs["life"] - 68.0) * 0.00025 + rng.gauss(0, 0.0004), -0.004, 0.008)
        cs["population"] = max(1000.0, cs["population"] * (1.0 + pop_growth / 12.0))
        cs["gdp_per_capita"] = cs["gdp_usd"] * 1e9 / max(1.0, cs["population"])

        # Budget and debt.
        cs["budget"] = round(cs["gdp"] * (cs["tax"] - spending_total(cs) - 3.5) / 100.0 / 365.0, 4)
        cs["debt"] *= 1.0 + (1.5 + max(0.0, cs["debt_pct"] - 60.0) * 0.035) / 100.0 / 12.0
        primary = cs["gdp"] * (spending_total(cs) - cs["tax"] * 1.06) / 100.0 / 12.0
        cs["debt"] = max(0.0, cs["debt"] + primary)
        cs["debt_pct"] = cs["debt"] / max(1.0, cs["gdp"]) * 100.0
        cs["unemployment"] = _clamp(
            cs["unemployment"] + (2.2 - growth) * 0.018 + _mods(state, cc, "unemployment") * 0.03 + rng.gauss(0, 0.03),
            1.0, 50.0)
        infl_target = 2.2 + _mods(state, cc, "inflation") - growth * 0.08
        cs["inflation"] = _clamp(cs["inflation"] + (infl_target - cs["inflation"]) * 0.08 + rng.gauss(0, 0.05), -2.0, 300.0)
        life_target = _clamp(64.0 + math.log10(max(500.0, cs["gdp_per_capita"] * float(cs["spending"].get("health", 5.0)) / 100.0)) * 5.6, 45.0, 88.0)
        cs["life"] = _clamp(cs["life"] + (life_target - cs["life"]) * 0.02 + _mods(state, cc, "life") * 0.02, 35.0, 90.0)
        stability_target = _clamp(66.0 + (cs["life"] - 72.0) * 0.8 - max(0.0, cs["unemployment"] - 8.0) * 1.1 - max(0.0, cs["inflation"] - 6.0) * 0.25 + _mods(state, cc, "stability") + political["stability"], 5.0, 97.0)
        cs["stability"] = _clamp(cs["stability"] + (stability_target - cs["stability"]) * 0.08 + rng.gauss(0, 0.4), 4.0, 98.0)
        cs["gov_support"] = _clamp(
            cs["gov_support"] + rng.gauss(0, 0.35) + (cs["stability"] - 60.0) * 0.01 + _mods(state, cc, "support") * 0.05 + political["support"],
            3.0, 97.0)
        _sync_parties(cs)
        politics.advance(cs, 30)

        # Resources update monthly (aggregate) using the same flow rules as the player.
        _country_resources_step(state, cs, days=30)
        cs["debt_pct"] = cs["debt"] / max(1.0, cs["gdp"]) * 100.0

        # Elections for non-player countries.
        if day >= cs.get("election_day", 10**9):
            _hold_election(state, cc, rng)
            cs["election_day"] = day + int(cs.get("election_interval", 4) * 365) + rng.randint(-20, 20)


def _hold_election(state: dict, cc: str, rng: random.Random) -> None:
    cs = state["countries"][cc]
    if cc == state["player"]:
        _player_election(state, cs)
        return
    parties = cs.get("parties") or []
    if not parties:
        return
    # Incumbent gets a small incumbency bonus; support otherwise tracks approval.
    gov = next((p for p in parties if p["name"] == cs.get("government")), parties[0])
    incumbent_bonus = 4.0 if cs["stability"] > 55 else -4.0
    scores = []
    for p in parties:
        base = float(p["support"]) + (incumbent_bonus if p is gov else 0.0) + rng.gauss(0, 3.0)
        scores.append((max(1.0, base), p))
    scores.sort(key=lambda x: -x[0])
    winner = scores[0][1]
    total = sum(s for s, _ in scores)
    for s, p in scores:
        p["support"] = round(s / total * 100.0, 1)
    old = cs.get("government")
    cs["government"] = winner["name"]
    politics.form_cabinet(cs, winner["name"])
    cs["gov_support"] = round(winner["support"], 1)
    if winner["name"] != old:
        add_news(state, f"В {cs['name']} сформировано новое правительство",
                 f"По итогам выборов правительство возглавит политическая сила «{winner['name']}».",
                 "Политика", 3, cc, None, None)


def _player_election(state: dict, cs: dict) -> None:
    rng = random.Random(state["rng_seed"] + state["day"] * 31 + 7)
    parties = cs.get("parties") or []
    if not parties:
        return
    # The player continues to govern the cabinet; voters may change the leading party.
    gov = next((p for p in parties if p["name"] == cs.get("government")), parties[0])
    incumbent_bonus = 5.0 if cs["stability"] > 60 and cs["gov_support"] > 40 else -5.0
    campaign = cs.pop("campaign", None) or {}
    scored = []
    for p in parties:
        base = float(p["support"]) + (incumbent_bonus if p is gov else 0.0) + rng.gauss(0, 2.5)
        if p["name"] == campaign.get("party"):
            base += 8.0
        scored.append((max(1.0, base), p))
    scored.sort(key=lambda x: -x[0])
    winner = scored[0][1]
    total = sum(s for s, _ in scored) or 1.0
    for s, p in scored:
        p["support"] = round(s / total * 100.0, 1)
    old = cs["government"]
    if old != winner["name"]:
        politics.election_flag(cs, winner)
    cs["government"] = winner["name"]
    politics.form_cabinet(cs, winner["name"])
    cs["gov_support"] = round(winner["support"], 1)
    if winner["name"] != old:
        add_news(state, f"Выборы в {cs['name']}: победа «{winner['name']}»",
                 f"Избиратели поддержали новую правящую силу. Правительство возглавит «{winner['name']}».",
                 "Политика", 4, cs["cc"])
        state["journal"].insert(0, {
            "id": next_id(state, "j"), "day": state["day"], "date": date_str(state),
            "date_label": date_str(state), "kind": "election",
            "text": f"Выборы: правительство возглавила политическая сила «{winner['name']}».",
        })
    else:
        add_news(state, f"Правящая партия «{winner['name']}» сохранила большинство в {cs['name']}",
                 "Итоги выборов подтвердили поддержку действующего курса.",
                 "Политика", 3, cs["cc"])
    cs["election_day"] = state["day"] + int(cs.get("election_interval", 4) * 365) + rng.randint(-14, 14)


def check_elections(state: dict) -> list[dict]:
    """Called daily. Returns list of news events created."""
    events = []
    day = state["day"]
    rng = random.Random(state["rng_seed"] + day * 131)
    for cc, cs in state["countries"].items():
        if day >= cs.get("election_day", 10**9):
            before_ids = {n.get("id") for n in state["news"] if isinstance(n, dict)}
            _hold_election(state, cc, rng)
            if cc == state["player"]:
                cs["election_day"] = day + int(cs.get("election_interval", 4) * 365) + rng.randint(-14, 14)
            for n in state["news"]:
                if isinstance(n, dict) and n.get("id") not in before_ids:
                    events.append(n)
    return events


def market_step(state: dict, day: int | None = None) -> None:
    """Update world resource prices with mean reversion and shocks."""
    d = state["day"] if day is None else day
    rng = random.Random(state["rng_seed"] + d * 65537)
    for key, m in state.get("market", {}).items():
        price = float(m.get("price", 100.0))
        base = float(m.get("base_price", 100.0))
        shock = rng.gauss(0, 0.006)
        # Energy prices are more volatile; prices revert slowly to base.
        vol = 1.6 if key in ("oil", "gas", "electricity") else 1.0
        price *= 1.0 + shock * vol + _mods(state, "*", f"price_{key}") * 0.0005
        price += (base - price) * 0.0018
        m["price"] = round(max(base * 0.15, price), 3)
        hist = m.setdefault("history", [])
        # Weekly history: four entries back is ~28 days (30-day trend).
        ref = hist[-4] if len(hist) >= 4 else base
        m["change_30d"] = round((m["price"] / ref - 1.0) * 100.0, 2) if ref else 0.0
        if d % 7 == 0:
            hist.append(m["price"])
            if len(hist) > 320:
                m["history"] = hist[-320:]


def snapshot_stats(state: dict) -> dict:
    cs = state["countries"][state["player"]]
    return {
        "gdp": round(cs["gdp"], 2),
        "population": round(cs["population"]),
        "debt": round(cs["debt"], 2),
        "debt_pct": round(cs["debt_pct"], 1),
        "unemployment": round(cs["unemployment"], 2),
        "inflation": round(cs["inflation"], 2),
        "life": round(cs["life"], 2),
        "stability": round(cs["stability"], 2),
        "support": round(cs["gov_support"], 2),
        "cash": round(cs["cash"], 3),
        "credit_rating": cs["credit_rating"],
        "budget": daily_budget(state, cs),
    }
