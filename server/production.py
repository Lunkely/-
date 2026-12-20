"""Military and civilian production orders."""
from __future__ import annotations

import json
from typing import Any
from collections import Counter

from .config import SERVER_DATA_DIR
from .construction import cost_multiplier
from .lifecycle import add_journal, add_news, next_id

_CATALOG: dict | None = None


def catalog() -> dict:
    global _CATALOG
    if _CATALOG is None:
        _CATALOG = json.loads((SERVER_DATA_DIR / "production.json").read_text("utf-8"))
    return _CATALOG


MAX_ORDER_QUANTITY = 2**53 - 1  # Exact integer range shared with the browser.


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


MILITARY_RECIPES = {
    "infantry", "tank", "apc", "artillery", "aircraft", "helicopter", "missile", "ship",
    "ammo", "drone", "air_defense", "launcher", "missile_silo",
}
TRANSFERABLE_RECIPES = {
    "tank", "apc", "artillery", "aircraft", "helicopter", "missile", "ship",
    "drone", "air_defense", "launcher",
}
INITIAL_RESERVE = {
    "tank": 1, "apc": 2, "artillery": 1, "aircraft": 1, "helicopter": 1,
    "missile": 4, "drone": 1, "air_defense": 1, "launcher": 1,
}


def _model_stock_key(recipe: str, model: str) -> str:
    return f"{recipe}|{model}"


def _inventory(state: dict, cc: str) -> dict:
    prod = state["production"]
    inventories = prod.setdefault("stock_by_country", {})
    if cc not in inventories or not isinstance(inventories[cc], dict):
        inventories[cc] = {"stock": {}, "stock_by_model": {}}
    inventory = inventories[cc]
    inventory.setdefault("stock", {})
    inventory.setdefault("stock_by_model", {})
    # Old saves had one inventory and only the player's country could see it.
    # Keep that stock under its owner instead of making it available worldwide.
    if cc == state.get("player") and not prod.get("_legacy_stock_migrated"):
        has_inventory = any(
            isinstance(row, dict) and (row.get("stock") or row.get("stock_by_model"))
            for key, row in inventories.items() if key != cc
        )
        if not has_inventory:
            if not inventory["stock"]:
                inventory["stock"].update({
                    key: value for key, value in prod.get("stock", {}).items()
                    if float(value or 0) > 0
                })
            if not inventory["stock_by_model"]:
                inventory["stock_by_model"].update({
                    key: value for key, value in prod.get("stock_by_model", {}).items()
                    if float(value or 0) > 0
                })
        prod["_legacy_stock_migrated"] = True
    if cc == state.get("player"):
        prod["stock"] = inventory["stock"]
        prod["stock_by_model"] = inventory["stock_by_model"]
    return inventory


def _model_stock(state: dict, cc: str, recipe: str, model: str) -> int:
    models = _inventory(state, cc)["stock_by_model"]
    return max(0, int(models.get(_model_stock_key(recipe, model), 0))) + max(0, int(models.get(model, 0)))


def _change_model_stock(state: dict, cc: str, recipe: str, model: str, delta: int) -> None:
    models = _inventory(state, cc)["stock_by_model"]
    key = _model_stock_key(recipe, model)
    if delta >= 0:
        models[key] = int(models.get(key, 0)) + delta
        return
    amount = -delta
    if _model_stock(state, cc, recipe, model) < amount:
        raise ValueError(f"Недостаточно техники модели «{model}» на складе")
    for stock_key in (key, model):
        available = max(0, int(models.get(stock_key, 0)))
        taken = min(available, amount)
        if taken:
            models[stock_key] = available - taken
            amount -= taken
        if amount == 0:
            break


def initialize_country_reserves(state: dict) -> None:
    """Give each country a small, isolated opening reserve of its own models."""
    player = state.get("player")
    if player:
        _inventory(state, player)
    for cc in state.get("countries", {}):
        inventory = _inventory(state, cc)
        if (any(float(value or 0) > 0 for value in inventory["stock"].values())
                or any(float(value or 0) > 0 for value in inventory["stock_by_model"].values())):
            continue
        for recipe, quantity in INITIAL_RESERVE.items():
            item = catalog()["items"].get(recipe)
            if not item:
                continue
            variants = options(state, cc, recipe)
            unlocked = next((variant["name"] for variant in variants if variant.get("unlocked")), None)
            if variants:
                model = unlocked or variants[0]["name"]
            else:
                if item.get("requires"):
                    continue
                model = recipe
            inventory["stock"][item.get("stock", recipe)] = int(
                inventory["stock"].get(item.get("stock", recipe), 0)
            ) + quantity
            key = _model_stock_key(recipe, model)
            inventory["stock_by_model"][key] = int(inventory["stock_by_model"].get(key, 0)) + quantity
    if player:
        _inventory(state, player)


def capacity(state: dict) -> int:
    prod = state["production"]
    return int(prod.get("capacity_base", 12)) + int(prod.get("capacity_bonus", 0))


def active_orders(state: dict, cc: str) -> list[dict]:
    return [o for o in state["production"]["orders"] if o.get("country") == cc and o.get("status") == "active"]


def used_lines(state: dict, cc: str) -> int:
    return sum(order.get("factories", 1) for order in active_orders(state, cc))


def free_lines(state: dict, cc: str) -> int:
    return max(0, capacity(state) - used_lines(state, cc))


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


def _resource_price_local(state: dict, cs: dict, key: str) -> float:
    try:
        from .economy import resource_price_local
        return resource_price_local(state, cs, key)
    except Exception:
        price = float(state.get("market", {}).get(key, {}).get("price", 100.0)) / 1000.0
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
        "materials": {
            key: round(float(amount), 5)
            for key, amount in (it.get("materials") or {}).items()
        },
    }


def order_quote(state: dict, cc: str, recipe: str, quantity: int = 1) -> dict:
    """Quote a batch including material imports and manpower."""
    cs = state.get("countries", {}).get(cc) or {}
    if type(quantity) is not int or not 1 <= quantity <= MAX_ORDER_QUANTITY:
        raise ValueError("Укажите целое положительное количество")
    est = estimate_order(state, cc, recipe)
    base_cost = round(est["cost"] * quantity, 3)
    steel_need = round(float(est["steel"]) * quantity, 5)
    steel_res = (cs.get("resources") or {}).get("steel")
    available_steel = float(steel_res.get("stock", 0.0) or 0.0) if steel_res else steel_need
    shortfall = round(max(0.0, steel_need - available_steel), 5)
    import_cost = round(shortfall * float(est["steel_price"]), 3)
    material_quotes = {}
    material_import_cost = 0.0
    for key, per_unit in est["materials"].items():
        need = round(float(per_unit) * quantity, 5)
        resource = (cs.get("resources") or {}).get(key)
        available = max(0.0, float(resource.get("stock", 0.0) or 0.0)) if isinstance(resource, dict) else 0.0
        material_shortfall = round(max(0.0, need - available), 5)
        price = steel_price_local(state, cc) if key == "steel" else _resource_price_local(state, cs, key)
        material_cost = round(material_shortfall * price, 3)
        material_import_cost += material_cost
        material_quotes[key] = {
            "need": need,
            "available": round(available, 5),
            "shortfall": material_shortfall,
            "price": round(price, 6),
            "import_cost": material_cost,
        }
    manpower = float(est["manpower"]) * quantity
    return {
        **est,
        "quantity": quantity,
        "days": est["days"] * quantity,
        "base_cost": base_cost,
        "steel_need": steel_need,
        "steel_available": round(max(0.0, available_steel), 5),
        "steel_shortfall": shortfall,
        "import_cost": import_cost,
        "materials": material_quotes,
        "materials_need": {key: row["need"] for key, row in material_quotes.items()},
        "materials_shortfall": {key: row["shortfall"] for key, row in material_quotes.items()},
        "materials_import_cost": round(material_import_cost, 3),
        "total_cost": round(base_cost + import_cost + material_import_cost, 3),
        "full_cost": round(base_cost + import_cost + material_import_cost, 3),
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
    inventory = _inventory(state, cc)
    model_stock = {}
    variants_by_recipe = {key: options(state, cc, key) for key in items}
    for recipe, variants in variants_by_recipe.items():
        names = [variant["name"] for variant in variants] or [recipe]
        model_stock[recipe] = {name: _model_stock(state, cc, recipe, name) for name in names}
    material_ids = {
        key for item in items.values() for key in (item.get("materials") or {})
    }
    material_resources = {}
    for key in material_ids:
        resource = (cs.get("resources") or {}).get(key) or {}
        material_resources[key] = {
            "stock": round(max(0.0, float(resource.get("stock", 0.0) or 0.0)), 5),
            "price": round(_resource_price_local(state, cs, key), 6),
        }
    from .technology import has_tech
    missing_requirements = {
        recipe: [req for req in (item.get("requires") or []) if not has_tech(state, cc, req)]
        for recipe, item in items.items()
    }
    item_views = []
    for key, item in items.items():
        variants = variants_by_recipe[key]
        unlocked = [variant for variant in variants if variant.get("unlocked")]
        item_views.append({
            **estimate_order(state, cc, key),
            "factory": item.get("factory"),
            "factory_name": factory_name(item.get("factory")),
            "variants": variants,
            "requires": item.get("requires", []),
            "available": not missing_requirements[key] and (not variants or bool(unlocked)),
            "missing_requires": missing_requirements[key],
        })
    return {
        "capacity": capacity(state),
        "used": used_lines(state, cc),
        "free": free_lines(state, cc),
        "orders": [order_view(state, o) for o in state["production"]["orders"] if o["country"] == cc and o["status"] in ("active", "queued")],
        "stock_by_model": inventory["stock_by_model"],
        "model_stock": model_stock,
        "items": item_views,
        "stock": inventory["stock"],
        "manpower_available": _manpower_available(state, cs),
        "steel_available": round(max(0.0, float(steel_res.get("stock", 0.0) or 0.0)), 3),
        "steel_price": round(steel_price_local(state, cc), 6),
        "material_resources": material_resources,
        "max_quantity": MAX_ORDER_QUANTITY,
    }


def _equipment_quantity(value: Any) -> int:
    if isinstance(value, bool):
        raise ValueError("Количество техники должно быть целым числом от 1 до 1000")
    try:
        amount = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("Количество техники должно быть целым числом от 1 до 1000") from exc
    if amount < 1 or amount > 1000 or str(value).strip() != str(amount):
        raise ValueError("Количество техники должно быть целым числом от 1 до 1000")
    return amount


def add_equipment(state: dict, cc: str, unit_id: str, recipe: str, model: str, quantity: Any) -> dict:
    amount = _equipment_quantity(quantity)
    if recipe not in TRANSFERABLE_RECIPES:
        raise ValueError("Этот вид продукции нельзя включить в состав формирования")
    unit = next((item for item in state.get("units", [])
                 if item.get("id") == unit_id and item.get("country") == cc), None)
    if not unit:
        raise ValueError("Формирование не найдено")
    model = str(model or "").strip()
    if not model:
        raise ValueError("Не выбрана модель техники")
    variants = options(state, cc, recipe)
    available_model_stock = _model_stock(state, cc, recipe, model)
    if variants:
        selected = next((variant for variant in variants if variant.get("name") == model), None)
        if not selected or (not selected.get("unlocked") and available_model_stock < amount):
            raise ValueError("Модель недоступна для этой страны или требуется исследование")
    elif model != recipe:
        raise ValueError("Неизвестная модель техники")
    composition = unit.setdefault("composition", [])
    existing = next((part for part in composition
                     if part.get("kind") == recipe and part.get("name") == model), None)
    if not existing and len(composition) >= 16:
        raise ValueError("В составе формирования уже достигнут лимит в 16 типов техники")
    if available_model_stock < amount:
        raise ValueError(f"На складе недостаточно техники модели «{model}»")
    stock_key = catalog()["items"][recipe].get("stock", recipe)
    stock = state["production"].setdefault("stock", {})
    if int(stock.get(stock_key, 0)) < amount:
        raise ValueError(f"Общий склад техники «{model}» не совпадает с модельным запасом")
    inventory = _inventory(state, cc)
    _change_model_stock(state, cc, recipe, model, -amount)
    inventory["stock"][stock_key] = int(inventory["stock"].get(stock_key, 0)) - amount
    if existing:
        existing["quantity"] = int(existing.get("quantity", 0)) + amount
    else:
        composition.append({"kind": recipe, "name": model, "quantity": amount})
    add_journal(state, f"В формирование «{unit.get('name', unit_id)}» передано: {model} × {amount}")
    return unit


def remove_equipment(state: dict, cc: str, unit_id: str, recipe: str, model: str, quantity: Any) -> dict:
    amount = _equipment_quantity(quantity)
    if recipe not in TRANSFERABLE_RECIPES:
        raise ValueError("Этот вид продукции нельзя снять из состава формирования")
    unit = next((item for item in state.get("units", [])
                 if item.get("id") == unit_id and item.get("country") == cc), None)
    if not unit:
        raise ValueError("Формирование не найдено")
    model = str(model or "").strip()
    composition = unit.get("composition")
    existing = next((part for part in composition or []
                     if part.get("kind") == recipe and part.get("name") == model), None)
    if not existing or int(existing.get("quantity", 0)) < amount:
        raise ValueError(f"В формировании недостаточно техники модели «{model}»")
    existing["quantity"] = int(existing["quantity"]) - amount
    if existing["quantity"] == 0:
        composition.remove(existing)
    stock_key = catalog()["items"][recipe].get("stock", recipe)
    inventory = _inventory(state, cc)
    stock = inventory["stock"]
    _change_model_stock(state, cc, recipe, model, amount)
    stock[stock_key] = int(stock.get(stock_key, 0)) + amount
    add_journal(state, f"Из формирования «{unit.get('name', unit_id)}» снято: {model} × {amount}")
    return unit


def factory_name(key):
    from .construction import catalog as buildings
    return buildings().get(key, {}).get("name")


def _line_pool(state, cc):
    pool = Counter({None: capacity(state)})
    for b in state.get("buildings", []):
        if b.get("country") == cc and b.get("status") == "active":
            pool[b["type"]] += b.get("level", 1)
    return pool


def _allocate(pool, recipe, factories):
    key = catalog()["items"].get(recipe, {}).get("factory")
    if key and pool[key] < factories:
        return f"{factory_name(key)} · требуется линий: {factories}"
    if pool[None] < factories:
        return f"Ожидание свободных линий: {factories}"
    pool[None] -= factories
    if key:
        pool[key] -= factories
    return ""


def wait_reason(state, cc, recipe, factories):
    pool = _line_pool(state, cc)
    for order in active_orders(state, cc):
        _allocate(pool, order["recipe"], order.get("factories", 1))
    return _allocate(pool, recipe, factories)


def order_view(state: dict, o: dict) -> dict:
    out = dict(o)
    out["progress"] = round(1.0 - int(o.get("days_left", 0)) / max(1, int(o.get("total_days", 1))), 4)
    out["status_label"] = {"queued": "В очереди · "+o.get("wait_reason", ""), "active": "В производстве", "done": "Готово", "cancelled": "Отменён"}.get(o.get("status"), o.get("status"))
    return out


def create_order(state: dict, cc: str, recipe: str, model: str | None = None, quantity: int = 1, factories: int = 1) -> dict:
    cs = state["countries"].get(cc)
    if not cs:
        raise ValueError("Неизвестная страна")
    variants = options(state, cc, recipe)
    pick = next((v for v in variants if v["name"] == model), None)
    if variants and model in (None, "", recipe):
        pick = next((v for v in variants if v.get("unlocked")), None)
    if variants and (not pick or not pick["unlocked"]):
        raise ValueError("Модель недоступна для этой страны или требуется исследование")
    if pick:
        model = pick["name"]
    elif model not in (None, "", recipe):
        raise ValueError("Неизвестная модель продукции для этой страны")
    requirements = catalog()["items"][recipe].get("requires") or []
    try:
        from .technology import has_tech
        missing = [required for required in requirements if not has_tech(state, cc, required)]
    except Exception:
        missing = []
    if missing:
        raise ValueError("Требуется исследование: " + ", ".join(missing))
    quote = order_quote(state, cc, recipe, quantity)
    quantity = quote["quantity"]
    if type(factories) is not int or factories < 1:
        raise ValueError("Укажите целое число заводов от 1")
    reason = wait_reason(state, cc, recipe, factories)
    efficiency = int((pick or {}).get("efficiency", 100))
    rate = factories * efficiency
    days = max(1, (quote["days"] * 100 + rate - 1) // rate)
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
    for key, need in quote["materials_need"].items():
        resource = (cs.get("resources") or {}).get(key)
        if isinstance(resource, dict):
            available = max(0.0, float(resource.get("stock", 0.0) or 0.0))
            resource["stock"] = round(max(0.0, available - float(need)), 4)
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
        "materials_need": quote["materials_need"],
        "materials_shortfall": quote["materials_shortfall"],
        "materials_import_cost": quote["materials_import_cost"],
        "steel": quote["steel_need"],
        "steel_shortfall": quote["steel_shortfall"],
        "manpower": manpower,
        "start_day": state["day"],
        "factories": factories,
        "total_days": days,
        "days_left": days,
        "end_day": state["day"] + days,
        "status": "queued" if reason else "active",
        "wait_reason": reason,
        "reserved": {"steel": quote["steel_need"]-quote["steel_shortfall"],
                     **{k: v-quote["materials_shortfall"][k] for k,v in quote["materials_need"].items()}},
    }
    state["production"]["orders"].append(order)
    add_journal(state, f"Производственный заказ: {quote['name']} × {quantity} · {days} дн.")
    return order


def cancel_order(state: dict, oid: str) -> dict:
    order = next((o for o in state["production"]["orders"] if o["id"] == oid), None)
    if not order or order.get("status") not in ("active", "queued"):
        raise ValueError("Заказ не найден или уже завершён")
    cs = state["countries"][order["country"]]
    spent = 1.0 - int(order.get("days_left", 0)) / max(1, int(order.get("total_days", 1)))
    refund = round(float(order.get("cost", 0.0)) * 0.35 * max(0.0, 1.0 - spent * 0.7), 3)
    if not state.get("rules", {}).get("sandbox"):
        cs["cash"] += order["cost"] if order["status"] == "queued" and spent == 0 else refund
    if order["status"] == "queued" and spent == 0:
        refund = order["cost"]
        for key, amount in order.get("reserved", {}).items():
            if key in cs.get("resources", {}):
                cs["resources"][key]["stock"] += amount
    # Cancelled production releases all reserved manpower.
    cs["manpower_used"] = max(0.0, float(cs.get("manpower_used", 0.0)) - float(order.get("manpower", 0.0)))
    order["status"] = "cancelled"
    order["cancelled_day"] = state["day"]
    add_journal(state, f"Производственный заказ отменён: {order['name']} · возврат {refund:.2f}")
    return order


def production_step(state: dict) -> list[dict]:
    completed = []
    items = catalog()["items"]
    pools = {}
    # Fill active lines first. A closure can put an order on hold without losing its progress.
    pending = [o for o in state["production"]["orders"] if o.get("status") in ("active", "queued")]
    for order in sorted(pending, key=lambda o: o["status"] != "active"):
        cc = order["country"]
        if cc not in pools:
            pools[cc] = _line_pool(state, cc)
        reason = _allocate(pools[cc], order["recipe"], order.get("factories", 1))
        order["wait_reason"] = reason
        if reason:
            order["status"] = "queued"
        elif order["status"] == "queued":
            if order["days_left"] == order["total_days"]:
                order["start_day"] = state["day"]
            order["status"] = "active"
    # All lines are allocated before any order can release a line on completion.
    for order in pending:
        if order.get("status") != "active":
            continue
        order["days_left"] = max(0, int(order.get("days_left", 0)) - 1)
        order["end_day"] = state["day"] + order["days_left"]
        if order["days_left"] <= 0:
            order["status"] = "done"
            order["completed_day"] = state["day"]
            recipe = order["recipe"]
            cc = order["country"]
            units_per_order = max(1, int(items.get(recipe, {}).get("units", 1)))
            max_output = MAX_ORDER_QUANTITY * units_per_order
            qty = min(max_output, max(0, int(order.get("units_total", units_per_order))))
            stock_key = items.get(recipe, {}).get("stock", recipe)
            inventory = _inventory(state, cc)
            stock = inventory["stock"]
            stock[stock_key] = int(stock.get(stock_key, 0)) + qty
            if cc == state.get("player"):
                state["production"]["stock"] = stock
            if recipe in MILITARY_RECIPES:
                _change_model_stock(state, cc, recipe, str(order.get("model") or recipe), qty)
            cs = state["countries"][cc]
            # Completed order releases the manpower reserved at start.
            cs["manpower_used"] = max(0.0, float(cs.get("manpower_used", 0.0)) - float(order.get("manpower", 0.0)))
            # Civilian output enters the country's resource stock as well.
            if recipe not in MILITARY_RECIPES:
                res = (cs.get("resources") or {}).get(stock_key)
                if isinstance(res, dict):
                    res["stock"] = round(max(0.0, float(res.get("stock", 0.0) or 0.0) + qty), 4)
            add_journal(state, f"Производство завершено: {order['name']} · {qty} ед.")
            if cc == state["player"]:
                add_news(state, f"Промышленность: завершён заказ «{order['name']}»",
                         f"Произведено {qty} ед. продукции. Изделия переданы в распоряжение государства.",
                         "Моя страна", 2, cc)
            completed.append(order_view(state, order))
    return completed
