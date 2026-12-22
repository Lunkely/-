"""Abstract campaign control. Legal ownership is independent of occupation."""
from . import diplomacy, events, production
from .lifecycle import add_news, add_journal

GROUND = {"infantry", "tank", "apc", "artillery"}


def command(state, zone, action, model="", world=None, *, count=1, scheduled=False):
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
        previous = state.get("partition", {}).get(key)
        if previous and previous["cc"] == player:
            battle.update(progress=previous["share"], east=previous["east"], baseline=previous["share"])
        elif world and world.zones_by_cc.get(player):
            center = world.zones[zone]["centroid"][0]
            battle["east"] = min((world.zones[i]["centroid"][0] for i in world.zones_by_cc[player]), key=lambda x: abs(x-center)) > center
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
    elif action == "truce":
        if battle.get("truce"):
            raise ValueError("Перемирие уже действует")
        for front in battles.values():
            if front["country"] == country:
                front["truce"] = True
                front.pop("pending", None)
        title = "Прекращение огня · " + enemy["name"]
        add_news(state, title, "Стороны остановили боевые действия. Границы контроля зафиксированы.", "Дипломатия", 4, player)
    elif action == "negotiate":
        if not battle.get("truce") or battle["progress"] <= battle.get("baseline",0) or battle.get("offer"):
            raise ValueError("Передача обсуждается после перемирия в контролируемом регионе")
        if battle["controlled"] and len(enemy["regions"]) <= 1:
            raise ValueError("Нельзя передать последний регион")
        battle["offer"] = state["day"] + 3
        title = "Предложен мир по линии контроля · " + region["name"]
    elif action == "ratify":
        if not battle.get("truce") or not battle.get("accepted") or battle["progress"] <= battle.get("baseline",0):
            raise ValueError("Нет согласованных условий")
        from .polity import transfer
        from .frontiers import sector
        if battle["controlled"]:
            transfer(state, region, player)
        else:
            east = battle.get("east",False)
            state.setdefault("partition", {})[key] = dict(cc=player,share=battle["progress"],east=east,
                ring=sector(zone,battle["progress"],east))
        del battles[key]
        for front in list(battles.values()):
            if front["country"] == country and front["progress"] <= front.get("baseline",0):
                command(state, front["zone"], "peace", world=world)
        title = "Мирный договор · " + region["name"]
        state.setdefault("peace_treaties", []).append(dict(day=state["day"], parties=[player, country], region=region["id"],share=battle["progress"]))
        add_news(state, title, f"Договор закрепил контроль над {battle['progress']}% региона. Другие занятые области требуют отдельных соглашений.", "Дипломатия", 4, player)
    elif action == "peace":
        region["controller"] = country
        del battles[key]
        title = "Прекращение огня · " + region["name"]
        add_news(state, title, "Регион вернулся под управление прежней администрации. Начато восстановление.", "Дипломатия", 4, player)
    elif battle.get("truce"):
        raise ValueError("Действует перемирие")
    elif action in ("drone", "missile"):
        if battle["controlled"] or battle.get("support_day") == state["day"]:
            raise ValueError("Поддержка сейчас недоступна")
        if world and not scheduled and not any(
            u["country"] == player and u["kind"] in GROUND and not u.get("goal")
            and u.get("hp", 100) > 10 and world.zone_at(u["lon"], u["lat"]) == zone
            for u in state["units"]
        ):
            raise ValueError("Для поддержки требуется формирование в регионе")
        inventory = production._inventory(state, player)
        stock = inventory["stock"]
        resource = production.catalog()["items"][action]["stock"]
        models = [model] if model else [key.split("|", 1)[1] for key in inventory["stock_by_model"]
                                       if key.startswith(action + "|")]
        available = {m: production._model_stock(state, player, action, m) for m in models}
        if not 1 <= count <= 100 or stock.get(resource, 0) < count or sum(available.values()) < count:
            raise ValueError("Недостаточно техники выбранной модели на складе")
        remaining = count
        for name, amount in available.items():
            used = min(remaining, amount)
            if used:
                production._change_model_stock(state, player, action, name, -used)
                remaining -= used
        stock[resource] -= count
        battle["support_day"] = state["day"]
        battle["support_count"] = count
        title = f"Поддержка на один ход · {model or resource} × {count}"
    else:
        raise ValueError("Неизвестное действие")
    if world and action in ("ratify","peace") and not any(b["country"] == country for b in battles.values()):
        from .lifecycle import capital_coords
        from .frontiers import borders
        from .world import _point_in_ring
        parts = borders(state, world)
        territory = {r["zone"] for r in state["regions"].values() if r["country"] == country}
        def outside(lon, lat):
            i = world.zone_at(lon, lat)
            return i in territory and not any(p["cc"] == player and _point_in_ring(lon,lat,p["ring"])
                                               for p in parts.get(str(i), []))
        capital = capital_coords(world, player)
        for unit in state["units"]:
            if unit["country"] == player and unit["kind"] in GROUND and outside(unit["lon"],unit["lat"]):
                origin = battle.get("return_points", {}).get(unit["id"], capital)
                if outside(*origin):
                    origin = capital
                unit.update(lon=origin[0], lat=origin[1], goal=None, status="ready")
    add_journal(state, title)


def _response(state, battle, region, world, troops):
    """Regional influence model. Game zones do not describe real weapon ranges."""
    from .designs import RATINGS
    player, rival = state["player"], battle["country"]
    enemy = state["countries"][rival]
    frontline = max(1, sum(b["country"] == rival for b in state["conflicts"].values()))
    resources = enemy.get("resources", {})
    supplies = sum(resources.get(k, {}).get("stock", 0) > 0 for k in ("oil", "steel", "food"))
    economy = min(1, max(0, enemy.get("gdp_usd", 0)) / 750)
    readiness = (.2 + economy * .45 + supplies * .1) / frontline
    alliances = {player: 0, rival: 0}
    for treaty in state.get("agreements", []):
        if treaty["status"] != "active" or treaty["type"] not in ("guarantee", "union"):
            continue
        for side, other in ((player, rival), (rival, player)):
            if side in treaty["parties"] and other not in treaty["parties"]:
                alliances[side] += .3
    blocs = {"NATO", "НАТО", "ОДКБ", "CSTO"}
    if blocs.intersection(enemy.get("orgs") or []) - set(state["countries"][player].get("orgs") or []):
        alliances[rival] += .25
    allies = min(.65, alliances[player]) - min(.65, alliances[rival])
    day = state["day"] - battle["day"]
    reserves = min(1, day/14) * readiness
    if not troops:
        stance = "Возврат контроля"
    elif battle["progress"] >= 50 and readiness >= .5:
        stance = "Контрнаступление"
        reserves += .25
    else:
        stance = "Подкрепления" if day >= 7 else "Оборона"
    x, y = world.zones[battle["zone"]]["centroid"]
    air = sea = 0
    for unit in state["units"]:
        if unit["country"] != player or unit.get("goal") or unit.get("hp", 100) <= 10:
            continue
        kind = unit["kind"]
        if kind not in ("aircraft", "helicopter", "ship"):
            continue
        if kind == "ship" and world.zone_at(unit["lon"], unit["lat"]) is not None:
            continue
        if abs((unit["lon"] - x + 180) % 360 - 180) > 4 or abs(unit["lat"] - y) > 4:
            continue
        value = RATINGS.get(unit.get("model"), 50) / 100
        if kind == "ship":
            sea += value
        else:
            air += value
    air_balance = min(2, air) - readiness
    battle.update(stance=stance, reinforcement=round(reserves, 2),
                  air="Преимущество" if air_balance > .3 else "Противодействие" if air else "Нет поддержки",
                  sea=round(min(.7, sea), 2), allies=round(allies, 2))
    return reserves - allies - max(0, air_balance) - battle["sea"]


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
        if recovering[key] <= 1e-8:
            del recovering[key]
            continue
        repair = min(0.8 if regions[key].get("repair_until", -1) >= state["day"] else 0.2, recovering[key])
        regions[key]["infrastructure"] = min(100, regions[key]["infrastructure"] + repair)
        region = regions[key]
        homes = region.get("damaged_homes", 0)
        if homes:
            remaining = max(0, homes - max(1, round(homes * repair / recovering[key])))
            region["damaged_homes"] = remaining
            if not remaining:
                add_journal(state, "Восстановлен жилой фонд · " + region["name"])
        recovering[key] -= repair
        if recovering[key] <= 1e-8:
            del recovering[key]
    if not battles:
        return
    forces = {}
    for unit in state["units"]:
        if unit["country"] == player and unit["kind"] in GROUND and not unit.get("goal"):
            zone = world.zone_at(unit["lon"], unit["lat"])
            if str(zone) in battles and unit.get("hp", 100) > 10:
                forces.setdefault(str(zone), []).append(unit)
    from .orders import dispatch
    offices = {b["id"] for b in state.get("buildings", []) if b.get("status") == "active"
               and b.get("country") == player and b.get("type") == "office_center"}
    active = {g["kind"] for g in state["countries"][player].get("special_groups", [])
              if g.get("office") in offices}
    for key, battle in battles.items():
        if battle.get("truce"):
            if battle.get("offer") and not battle.get("answered") and state["day"] >= battle["offer"]:
                enemy = state["countries"][battle["country"]]
                battle["answered"] = True
                battle["accepted"] = enemy["stability"] < 45 or battle["damage"] >= 15 or state["day"]-battle["day"] >= 30
                text = "Передача согласована. Требуется ратификация." if battle["accepted"] else "Предложение отклонено. Стороны сохраняют перемирие."
                add_news(state, "Переговоры · "+battle["name"], text, "Дипломатия", 4, player)
            continue
        dispatch(state, battle, world)
        region = regions[key]
        troops = forces.get(key, [])
        held = battle["controlled"]
        response = _response(state, battle, region, world, troops)
        if not troops:
            if battle.get("support_day") in (state["day"], state["day"] - 1):
                battle.pop("support_day")
                battle["pressure_until"] = state["day"] + min(7, 1 + battle.get("support_count", 1))
                add_journal(state, f"{region['name']} · сопротивление снижено на 1 до дня {battle['pressure_until']}")
            battle["progress"] = max(0, round(battle["progress"] - 5 - response, 1))
        elif not held:
            support = battle.get("support_day") in (state["day"], state["day"] - 1)
            if support:
                battle.pop("support_day")
            bonus = min(12, 5 + battle.get("support_count", 1)) if support else 0
            gain = min(12.75, sum(u.get("hp", 100) / 25 for u in troops)) + bonus + int("ЧВК" in active)
            resistance = response + battle.get("resistance", 1) - 0.5 * ("Кибербатальон" in active)
            if battle.get("pressure_until", -1) >= state["day"]:
                resistance = max(0, resistance - 1)
            battle["progress"] = min(100, round(battle["progress"] + max(-2, gain - resistance), 1))
            for unit in troops:
                unit["hp"] = max(10, unit.get("hp", 100) - 2)
            damage = min(region["infrastructure"], 1 if support else 0.4)
            # Scenario estimates, not coordinates or a census of individual houses.
            if damage > 0:
                region["damaged_homes"] = region.get("damaged_homes", 0) + round(damage * 10)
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
        battle["progress"] = max(battle.get("baseline",0), battle["progress"])
        battle["sectors"] = [round(min(1, max(0, battle["progress"]/20-i)), 3) for i in range(5)]
        battle["controlled"] = battle["progress"] >= 100
        region["controller"] = player if battle["controlled"] else region["country"]
        cities = battle.get("cities", [])
        if 0 < battle["progress"] < 100:
            from .frontiers import sector
            from .world import _point_in_ring
            ring = sector(battle["zone"], battle["progress"], battle.get("east",False))
            battle["held_cities"] = [p[3] for p in world.places_by_zone.get(battle["zone"], [])
                                     if p[3] in cities and _point_in_ring(p[1],p[2],ring)]
        else:
            battle["held_cities"] = cities[:] if battle["controlled"] else []
        if battle["controlled"] != held:
            title = ("Установлен контроль · " if battle["controlled"] else "Утрачен контроль · ") + region["name"]
            add_news(state, title, f"Ущерб инфраструктуре за конфликт · {battle['damage']}", "Кризис", 4, player)
            add_journal(state, title)
