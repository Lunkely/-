"""Military and civilian production orders."""
from __future__ import annotations

import json
import math
from typing import Any

from .config import SERVER_DATA_DIR
from .construction import cost_multiplier
from .lifecycle import add_journal, add_news, capital_coords, next_id
from .world import world

_CATALOG: dict | None = None


def catalog() -> dict:
    global _CATALOG
    if _CATALOG is None:
        _CATALOG = json.loads((SERVER_DATA_DIR / "production.json").read_text("utf-8"))
    return _CATALOG


MAX_ORDER_QUANTITY = 50


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


MILITARY_RECIPES = {"infantry", "tank", "apc", "artillery", "aircraft", "helicopter", "missile", "ship", "ammo"}
UNIT_NAMES = {
    "infantry": "Пехотная группа", "tank": "Танковый взвод", "apc": "Отделение бронемашин",
    "artillery": "Артиллерийская батарея", "aircraft": "Авиационное звено",
    "helicopter": "Вертолётное звено", "missile": "Ракетная батарея", "ship": "Боевой корабль",
}


def capacity(state: dict) -> int:
    prod = state["production"]
    return int(prod.get("capacity_base", 12)) + int(prod.get("capacity_bonus", 0))


def active_orders(state: dict, cc: str) -> list[dict]:
    return [o for o in state["production"]["orders"] if o.get("country") == cc and o.get("status") == "active"]


def free_lines(state: dict, cc: str) -> int:
    return max(0, capacity(state) - len(active_orders(state, cc)))


def resolve_recipe(state: dict, cc: str, item: str | None, category: str | None, model: str | None) -> tuple[str, str]:
    cat = catalog()
    items = cat["items"]
    cmap = cat.get("category_map", {})
    candidates = [item, category]
    for c in candidates:
        if isinstance(c, str) and c in items:
            return c, model or c
    for c in candidates:
        if isinstance(c, str) and c in cmap and cmap[c] in items:
            return cmap[c], model or cmap[c]
    for c in candidates + [model]:
        if isinstance(c, str) and c.strip():
            low = c.strip().lower()
            for key, it in items.items():
                if low == key.lower() or low == str(it.get("name", "")).lower():
                    return key, model or key
    raise ValueError(f"Неизвестная продукция: {item or category or model}")


def steel_price_local(state: dict, cc: str) -> float:
    """Local-currency price per stored steel unit (bn local per unit)."""
    cs = state["countries"][cc]
    try:
        from .economy import resource_price_local
        return resource_price_local(state, cs, "steel")
    except Exception:
        price = float(state.get("market", {}).get("steel", {}).get("price", 650.0)) / 1000.0
        return price * float(cs.get("fx", 1.0))


def estimate_order(state: dict, cc: str, recipe: str) -> dict:
    cs = state["countries"][cc]
    items = catalog()["items"]
    if recipe not in items:
        raise ValueError("Неизвестный рецепт производства")
    it = items[recipe]
    mult = cost_multiplier(state, cc)
    try:
        from . import technology
        tb = technology.bonuses(state, cc)
    except Exception:
        tb = {}
    # Military products are cheaper in industrial economies; civilian goods use standard multiplier.
    cost = round(float(it["cost"]) * mult * (1.0 - min(0.3, float(tb.get("construction", 0.0)) / 300.0)), 3)
    d = float(cs["spending"].get("def", 2.0))
    reg_industry = float(state["regions"].get(cs["regions"][0], {}).get("industry", 0)) if cs.get("regions") else 0.0
    speed = _clamp((1.0 + (d - 1.84) * 0.07 + reg_industry * 0.004) * (1.0 + min(0.6, float(tb.get("production", 0.0)) / 100.0 * 0.5)), 0.65, 2.4)
    days = max(7, int(it["days"] / speed))
    return {
        "recipe": recipe,
        "name": it["name"],
        "cost": cost,
        "currency_symbol": cs.get("symbol", "$"),
        "steel": it["steel"],
        "manpower": it["manpower"],
        "days": days,
        "units": it["units"],
        "stock": it["stock"],
        "military": recipe in MILITARY_RECIPES,
        "steel_price": round(steel_price_local(state, cc), 6),
    }


def order_quote(state: dict, cc: str, recipe: str, quantity: int = 1) -> dict:
    """Quote a production batch including steel import costs and manpower."""
    cs = state.get("countries", {}).get(cc) or {}
    quantity = max(1, min(MAX_ORDER_QUANTITY, int(quantity)))
    est = estimate_order(state, cc, recipe)
    base_cost = round(est["cost"] * quantity, 3)
    steel_need = round(float(est["steel"]) * quantity, 5)
    steel_res = (cs.get("resources") or {}).get("steel")
    available_steel = float(steel_res.get("stock", 0.0) or 0.0) if steel_res else steel_need
    shortfall = round(max(0.0, steel_need - available_steel), 5)
    import_cost = round(shortfall * float(est["steel_price"]), 3)
    manpower = float(est["manpower"]) * quantity
    return {
        **est,
        "quantity": quantity,
        "base_cost": base_cost,
        "steel_need": steel_need,
        "steel_available": round(max(0.0, available_steel), 5),
        "steel_shortfall": shortfall,
        "import_cost": import_cost,
        "total_cost": round(base_cost + import_cost, 3),
        "manpower_total": manpower,
    }


def _manpower_available(state: dict, cs: dict) -> float:
    base = float(cs.get("reservists") or 0)
    if base <= 0:
        base = max(1000.0, float(cs.get("population", 0)) * 0.005)
    used = float(cs.get("manpower_used", 0.0))
    return max(0.0, base - used)


from .fleet import options

def catalog_view(state: dict, cc: str) -> dict:
    items = catalog()["items"]
    cs = state["countries"][cc]
    steel_res = (cs.get("resources") or {}).get("steel") or {}
    return {
        "capacity": capacity(state),
        "used": len(active_orders(state, cc)),
        "free": free_lines(state, cc),
        "orders": [order_view(state, o) for o in active_orders(state, cc)],
        "stock_by_model": state["production"].get("stock_by_model", {}),
        "items": [dict(estimate_order(state, cc, k), variants=options(state, cc, k)) for k in items],
        "stock": state["production"].get("stock", {}),
        "manpower_available": _manpower_available(state, cs),
        "steel_available": round(max(0.0, float(steel_res.get("stock", 0.0) or 0.0)), 3),
        "steel_price": round(steel_price_local(state, cc), 6),
        "max_quantity": MAX_ORDER_QUANTITY,
    }


def order_view(state: dict, o: dict) -> dict:
    out = dict(o)
    out["progress"] = round(1.0 - int(o.get("days_left", 0)) / max(1, int(o.get("total_days", 1))), 4)
    out["status_label"] = {"active": "В производстве", "done": "Готово", "cancelled": "Отменён"}.get(o.get("status"), o.get("status"))
    return out


def create_order(state: dict, cc: str, recipe: str, model: str | None = None, quantity: int = 1) -> dict:
    cs = state["countries"].get(cc)
    if not cs:
        raise ValueError("Неизвестная страна")
    variants = options(state, cc, recipe)
    pick = next((v for v in variants if v["name"] == model), None)
    if variants and model in (None, "", recipe):
        pick = variants[0]
    if variants and (not pick or not pick["unlocked"]):
        raise ValueError("Модель недоступна для этой страны или требуется исследование")
    if pick:
        model = pick["name"]
    quote = order_quote(state, cc, recipe, quantity)
    quantity = quote["quantity"]
    if free_lines(state, cc) < 1:
        raise ValueError("Нет свободных производственных линий")
    sandbox = bool(state.get("rules", {}).get("sandbox"))
    manpower = quote["manpower_total"]
    if manpower > _manpower_available(state, cs) + 1e-9:
        raise ValueError(
            f"Недостаточно личного состава: требуется {manpower:.0f}, доступно {_manpower_available(state, cs):.0f}"
        )
    total_cost = quote["total_cost"]
    if cs["cash"] < total_cost and not sandbox:
        raise ValueError(
            f"Недостаточно средств: нужно {total_cost:.2f} {cs.get('symbol','')}, доступно {cs['cash']:.2f}"
        )
    if not sandbox:
        cs["cash"] -= total_cost
    steel_res = (cs.get("resources") or {}).get("steel")
    if steel_res is not None:
        available_steel = max(0.0, float(steel_res.get("stock", 0.0) or 0.0))
        steel_res["stock"] = round(max(0.0, available_steel - quote["steel_need"]), 4)
    cs["manpower_used"] = float(cs.get("manpower_used", 0.0)) + manpower
    order = {
        "id": next_id(state, "o"),
        "country": cc,
        "recipe": recipe,
        "model": model or recipe,
        "name": pick["name"] if pick else quote["name"], "photo": pick["photo"] if pick else None,
        "quantity": quantity,
        "units_total": quote["units"] * quantity,
        "cost": total_cost,
        "base_cost": quote["base_cost"],
        "import_cost": quote["import_cost"],
        "steel": quote["steel_need"],
        "steel_shortfall": quote["steel_shortfall"],
        "manpower": manpower,
        "start_day": state["day"],
        "total_days": quote["days"],
        "days_left": quote["days"],
        "end_day": state["day"] + quote["days"],
        "status": "active",
    }
    state["production"]["orders"].append(order)
    add_journal(state, f"Производственный заказ: {quote['name']} × {quantity} · {quote['days']} дн.")
    return order


def cancel_order(state: dict, oid: str) -> dict:
    order = next((o for o in state["production"]["orders"] if o["id"] == oid), None)
    if not order or order.get("status") != "active":
        raise ValueError("Заказ не найден или уже завершён")
    cs = state["countries"][order["country"]]
    spent = 1.0 - int(order.get("days_left", 0)) / max(1, int(order.get("total_days", 1)))
    refund = round(float(order.get("cost", 0.0)) * 0.35 * max(0.0, 1.0 - spent * 0.7), 3)
    if not state.get("rules", {}).get("sandbox"):
        cs["cash"] += refund
    # Cancelled production releases all reserved manpower.
    cs["manpower_used"] = max(0.0, float(cs.get("manpower_used", 0.0)) - float(order.get("manpower", 0.0)))
    order["status"] = "cancelled"
    order["cancelled_day"] = state["day"]
    add_journal(state, f"Производственный заказ отменён: {order['name']} · возврат {refund:.2f}")
    return order


def production_step(state: dict) -> list[dict]:
    completed = []
    items = catalog()["items"]
    for order in state["production"]["orders"]:
        if order.get("status") != "active":
            continue
        order["days_left"] = max(0, int(order.get("days_left", 0)) - 1)
        order["end_day"] = state["day"] + order["days_left"]
        if order["days_left"] <= 0:
            order["status"] = "done"
            order["completed_day"] = state["day"]
            recipe = order["recipe"]
            cc = order["country"]
            qty = int(order.get("units_total", items.get(recipe, {}).get("units", 1)))
            batch_qty = max(1, min(MAX_ORDER_QUANTITY, int(order.get("quantity", 1) or 1)))
            stock_key = items.get(recipe, {}).get("stock", recipe)
            stock = state["production"].setdefault("stock", {})
            if order.get("photo"):
                models = state["production"].setdefault("stock_by_model", {})
                models[order["name"]] = models.get(order["name"], 0)+qty
            stock[stock_key] = int(stock.get(stock_key, 0)) + qty
            cs = state["countries"][cc]
            # Completed order releases the manpower reserved at start.
            cs["manpower_used"] = max(0.0, float(cs.get("manpower_used", 0.0)) - float(order.get("manpower", 0.0)))
            # Civilian output enters the country's resource stock as well.
            if recipe not in MILITARY_RECIPES:
                res = (cs.get("resources") or {}).get(stock_key)
                if isinstance(res, dict):
                    res["stock"] = round(max(0.0, float(res.get("stock", 0.0) or 0.0) + qty), 4)
            # Deploy produced military equipment as formations (one per batch).
            if recipe in UNIT_NAMES and recipe != "ammo":
                lon, lat = capital_coords(world, cc)
                # Prefer an existing military factory location.
                mil = next((b for b in state["buildings"] if b.get("country") == cc and b.get("status") == "active" and b.get("type") == "military_factory"), None)
                if mil:
                    lon, lat = mil["lon"], mil["lat"]
                if recipe=="ship":
                    from .fleet import PORTS
                    lon, lat = PORTS.get(cc,(lon, lat))
                spawned: list[str] = []
                for i in range(batch_qty):
                    # Golden-angle spiral gives every batch in a large order a
                    # distinct map position instead of cycling the same offset.
                    angle = i * 2.399963229728653
                    radius = 0.03 + 0.04 * math.sqrt(i)
                    dlon = round(radius * math.cos(angle), 4)
                    dlat = round(radius * math.sin(angle) * 0.7, 4)
                    unit = {
                        "id": next_id(state, "u"),
                        "kind": recipe,
                        "name": order["name"] if order.get("photo") else UNIT_NAMES.get(recipe, order["name"]), "photo": order.get("photo"),
                        "model": order.get("model"),
                        "quantity": qty // batch_qty + int(i < qty % batch_qty),
                        "lon": round(lon + dlon, 4),
                        "lat": round(lat + dlat, 4),
                        "country": cc,
                        "hp": 100,
                        "status": "ready",
                        "goal": None,
                    }
                    state["units"].append(unit)
                    spawned.append(unit["id"])
                order["spawned_unit"] = spawned[0]
                order["spawned_units"] = spawned
            add_journal(state, f"Производство завершено: {order['name']} · {qty} ед.")
            if cc == state["player"]:
                add_news(state, f"Промышленность: завершён заказ «{order['name']}»",
                         f"Произведено {qty} ед. продукции. Изделия переданы в распоряжение государства.",
                         "Моя страна", 2, cc)
            completed.append(order_view(state, order))
    return completed
