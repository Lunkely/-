"""Abstract campaign control. Legal ownership is independent of occupation."""
from . import diplomacy, events, production
from .lifecycle import add_news, add_journal

GROUND = {"infantry", "tank", "apc", "artillery"}


def command(state, zone, action, model="", world=None):
    player = state["player"]
    region = next((r for r in state["regions"].values() if r.get("zone") == zone), None)
    if not region or region["country"] == player:
        raise ValueError("Выберите иностранный регион")
    country = region["country"]
    enemy = state["countries"][country]
    battles = state.setdefault("conflicts", {})
    key = str(zone)
    battle = battles.get(key)
    if action == "begin":
        if battle or state.get("rules", {}).get("peaceful"):
            raise ValueError("Конфликт недоступен")
        battle = {"zone": zone, "country": country, "name": region["name"], "progress": 0,
                  "damage": 0, "day": state["day"], "controlled": False}
        battle["cities"] = [city[0] for city in region.get("cities", [])[:3]]
        battle["resistance"] = round(1 + region.get("urbanization", 0) / 50, 1)
        battle["return_points"] = {
            unit["id"]: [unit["lon"], unit["lat"]] for unit in state["units"]
            if unit["country"] == player and unit["kind"] in GROUND
        }
        battles[key] = battle
        diplomacy.change_relation(state, player, country, -50, "Военный конфликт")
        title = "Начался конфликт · " + region["name"]
        add_news(state, title, "Отношения с государством «" + enemy["name"] + "» ухудшились.", "Кризис", 5, player)
    elif not battle:
        raise ValueError("Конфликт уже завершён")
    elif action == "peace":
        if world and not any(k != key and other["country"] == country for k, other in battles.items()):
            from .lifecycle import capital_coords
            territory = {r["zone"] for r in state["regions"].values() if r["country"] == country}
            capital = capital_coords(world, player)
            for unit in state["units"]:
                if unit["country"] != player or unit["kind"] not in GROUND:
                    continue
                if world.zone_at(unit["lon"], unit["lat"]) in territory:
                    origin = battle.get("return_points", {}).get(unit["id"], capital)
                    if world.zone_at(*origin) in territory:
                        origin = capital
                    unit.update(lon=origin[0], lat=origin[1], goal=None, status="ready")
        del battles[key]
        title = "Прекращение огня · " + region["name"]
        add_news(state, title, "Регион вернулся под управление прежней администрации. Начато восстановление.", "Дипломатия", 4, player)
    elif action in ("drone", "missile"):
        if battle["controlled"] or battle.get("support_day") == state["day"]:
            raise ValueError("Поддержка сейчас недоступна")
        if world and not any(
            u["country"] == player and u["kind"] in GROUND and not u.get("goal")
            and u.get("hp", 100) > 10 and world.zone_at(u["lon"], u["lat"]) == zone
            for u in state["units"]
        ):
            raise ValueError("Для поддержки требуется формирование в регионе")
        stock = production._inventory(state, player)["stock"]
        resource = production.catalog()["items"][action]["stock"]
        if stock.get(resource, 0) < 1 or production._model_stock(state, player, action, model) < 1:
            raise ValueError("Нет выбранной модели на складе")
        production._change_model_stock(state, player, action, model, -1)
        stock[resource] -= 1
        battle["support_day"] = state["day"]
        title = "Поддержка на один ход · " + model
    else:
        raise ValueError("Неизвестное действие")
    add_journal(state, title)


def step(state, world):
    battles = state.get("conflicts", {})
    if not battles and not state.get("recovering_regions"):
        return
    player = state["player"]
    recovering = state.setdefault("recovering_regions", {})
    regions = {str(r["zone"]): r for r in state["regions"].values() if "zone" in r}
    for key in list(recovering):
        if key in battles or key not in regions:
            continue
        repair = min(0.2, recovering[key])
        regions[key]["infrastructure"] = min(100, regions[key]["infrastructure"] + repair)
        recovering[key] -= repair
        if recovering[key] <= 0:
            del recovering[key]
    if not battles:
        return
    forces = {}
    for unit in state["units"]:
        if unit["country"] == player and unit["kind"] in GROUND and not unit.get("goal"):
            zone = world.zone_at(unit["lon"], unit["lat"])
            if str(zone) in battles and unit.get("hp", 100) > 10:
                forces.setdefault(str(zone), []).append(unit)
    for key, battle in battles.items():
        region = regions[key]
        troops = forces.get(key, [])
        held = battle["controlled"]
        if not troops:
            battle["progress"] = max(0, battle["progress"] - 5)
        elif not held:
            support = battle.get("support_day") == state["day"] - 1
            gain = min(12, sum(u.get("hp", 100) / 25 for u in troops)) + (6 if support else 0)
            resistance = battle.get("resistance", 1)
            battle["progress"] = min(100, round(battle["progress"] + max(0.5, gain - resistance), 1))
            for unit in troops:
                unit["hp"] = max(10, unit.get("hp", 100) - 2)
            damage = min(region["infrastructure"], 1 if support else 0.4)
            region["infrastructure"] -= damage
            recovering[key] = recovering.get(key, 0) + damage
            battle["damage"] = round(battle["damage"] + damage, 1)
            if battle["damage"] >= 2 and not battle.get("relief_event"):
                battle["relief_event"] = True
                events.add_event(state, player, {
                    "title": "Перебои с городскими службами · " + battle["name"],
                    "category": "Кризис", "importance": 4,
                    "description": "Из-за повреждений инфраструктуры жители нуждаются в помощи. Местные службы запросили транспорт и материалы.",
                    "choices": [
                        {"title": "Выделить резервные материалы", "description": "Ремонт сетей поддержит качество жизни, но замедлит другие проекты.",
                         "effects": {"life": 0.4, "growth": -0.15}, "duration": 30},
                        {"title": "Открыть временные пункты помощи", "description": "Поддержка жителей потребует дополнительных закупок.",
                         "effects": {"support": 0.3, "inflation": 0.1}, "duration": 30},
                    ],
                }, source="conflict")
        battle["controlled"] = battle["progress"] >= 100
        cities = battle.get("cities", [])
        battle["held_cities"] = cities[:int(len(cities) * battle["progress"] / 100)]
        if battle["controlled"] != held:
            title = ("Установлен контроль · " if battle["controlled"] else "Утрачен контроль · ") + region["name"]
            add_news(state, title, f"Ущерб инфраструктуре за конфликт · {battle['damage']}", "Кризис", 4, player)
            add_journal(state, title)
