"""Длительные сюжеты. У каждого три наблюдаемых сигнала, решение и проверка результата."""
from . import events

# Название, два способа реагирования и их временные эффекты.
STORIES = {
    "credit": ("Дорожают заимствования", "Сократить расходы", {"inflation": -.6, "support": -1},
               "Поддержать занятость", {"unemployment": -.4, "inflation": .3}),
    "energy": ("Перегрузка энергосети", "Ограничить промышленное потребление", {"growth": -.3, "life": .4},
               "Сохранить выпуск", {"growth": .2, "inflation": .4}),
    "autonomy": ("Регионы требуют полномочий", "Передать часть полномочий", {"stability": 1, "support": -.5},
                 "Созвать местные советы", {"support": .7, "growth": -.1}),
    "politics": ("Кризис доверия", "Начать переговоры с оппозицией", {"stability": 1, "support": -.5},
                 "Объявить социальную программу", {"support": 1, "inflation": .3}),
    "science": ("Университеты предлагают обмен", "Открыть лаборатории", {"growth": .3, "inflation": .1},
                "Финансировать стипендии", {"life": .5, "support": .3}),
    "trade": ("Спор о поставках", "Пересмотреть тарифы", {"growth": -.1, "inflation": -.4},
              "Поддержать местных поставщиков", {"unemployment": -.3, "inflation": .2}),
    "war": ("Конфликт затягивается", "Открыть гуманитарные пункты", {"life": .5, "growth": -.2},
            "Запросить посредничество", {"stability": .8, "support": -.2}),
    "repair": ("Восстановление районов", "Начать с жилья", {"life": .7, "growth": -.2},
               "Восстановить предприятия", {"growth": .3, "unemployment": -.2}),
}


def signals(st):
    c = st["countries"][st["player"]]
    regions = [st["regions"][i] for i in c["regions"]]
    wars = list(st.get("conflicts", {}).values())
    damaged = [r for r in st["regions"].values() if r.get("damaged_homes") and str(r["zone"]) in st.get("recovering_regions", {})]
    active = [b for b in st["buildings"] if b["country"] == st["player"] and b["status"] == "active"]
    return {
        "credit": (c["inflation"] > 12, c["growth"] < -2, c["unemployment"] > 14),
        "energy": (any(r.get("power", 50) < 25 for r in regions), c["inflation"] > 7,
                   any(r.get("power", 50) < r.get("industry", 0)/2 for r in regions)),
        "autonomy": (c["stability"] < 48, any(r.get("infrastructure", 50) < 30 for r in regions), c["gov_support"] < 35),
        "politics": (c["stability"] < 32, c["gov_support"] < 25, c["unemployment"] > 20),
        "science": (any(b.get("contributions") for b in active), bool(c.get("research")),
                    any(b["type"] == "university" for b in active)),
        "trade": (any(v < 20 for v in c["relations"].values()), c["inflation"] > 8, c["growth"] < 0),
        "war": (any(st["day"]-b["day"] >= 12 for b in wars), any(b.get("damage", 0)>5 for b in wars), len(wars)>1),
        "repair": (bool(damaged), len(damaged)>1, any(r["damaged_homes"]>50 for r in damaged)),
    }


def step(st):
    d, p = st["day"], st["player"]
    book = st.setdefault("story_book", {})
    current = book.get("current")
    if current:
        event = next((e for e in st["events"] if e["id"] == current["id"]), None)
        if not event:
            book.pop("current")
            return []
        decision = event.get("decision")
        if decision and not current.get("review"):
            current["review"] = d + 14
        if d < current.get("review", current["expires"]):
            return []
        key = current["key"]
        persists = sum(signals(st)[key]) >= 2
        if not decision:
            event["decision_status"] = "expired"
        text = ("Принято решение «"+decision["title"]+"». " if decision else "Срок ответа истёк. ")
        text += "Условия сохраняются." if persists else "Условия изменились."
        consequence = 0 if key == "science" else (-1 if not decision and persists else 0)
        if key == "politics" and consequence and st["countries"][p]["stability"] < 25:
            st["countries"][p]["election_day"] = d + 7
            text += " Через неделю пройдут досрочные выборы."
        follow = events.add_event(st, p, dict(title=event["title"]+" · итоги", description=text,
                                  importance=3, stability=consequence), source="story")
        follow["parent_id"] = event["id"]
        book.pop("current")
        book[key] = d + 120
        book["next"] = d + 14
        return [follow]
    if d < book.get("next", 12) or d % 3 or not st.get("rules", {}).get("events", 1):
        return []
    for key, tests in signals(st).items():
        if sum(tests)<2 or d < book.get(key, 0):
            continue
        title, a, first, b, second = STORIES[key]
        c = st["countries"][p]
        description = (f"{c['name']} · инфляция {c['inflation']:.1f} %, безработица {c['unemployment']:.1f} %, "
                       f"стабильность {c['stability']:.1f} %. На решение есть 21 день.")
        event = events.add_event(st, p, dict(title=title, description=description, importance=4,
                                  choices=[dict(title=a, effects=first), dict(title=b, effects=second)]), source="story")
        book["current"] = dict(id=event["id"], key=key, expires=d+21)
        return [event]
    return []
