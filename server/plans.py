"""Подтверждённые решения кампании. Данные хранятся вместе с миром."""
import copy
import json
import re
import uuid
from datetime import date

from . import construction, diplomacy
from .ai import actions

SPECIAL = {"joint_build", "create_polity"}


def constraints(st, text):
    from .lifecycle import _state_base
    match = re.search(r"не раньше\s+(\d{4}-\d{2}-\d{2}|\d{2}\.\d{2}\.\d{4})", text, re.I)
    due = st["day"] + 1
    if match:
        value = match[1]
        try:
            when = date.fromisoformat("-".join(reversed(value.split("."))) if "." in value else value)
        except ValueError:
            raise ValueError("Укажите существующую дату")
        due = max(due, (when - _state_base(st)).days)
        text = text[:match.start()] + text[match.end():]
    if re.search(r"\b(если|только после|не раньше|не больше|не более|не превышая|не строй|не начинай|не запускай)\b", text, re.I):
        raise ValueError("Условие пока не поддерживается. Уточните срок или ограничение до подтверждения")
    return text.strip(" ,."), due


def parse(text, context):
    low = text.lower()
    ids = context.get("region_ids", [])
    if re.search(r"независим|выдели.*республик", low):
        match = re.search(r"(?:республик[ауи]|государство)\s+[«\"]?([А-Яа-яЁё-]+)", text, re.I)
        if not match or not ids or (re.search(r"\b(три|3)\b", low) and len(ids) != 3):
            raise ValueError("Отметьте нужные регионы и укажите название республики")
        if "столиц" in low and "перв" not in low:
            raise ValueError("Для столицы укажите первый отмеченный регион")
        return {"action": "create_polity", "name": match[1], "region_ids": ids, "capital_region_id": ids[0]}
    kind = actions.find_building_type(text)
    if kind and re.search(r"вместе|совместн|пополам|половин|соинвест|партн[её]р", low):
        if not context.get("partner") or len(ids) != 1:
            raise ValueError("Выберите одну область и страну для переговоров")
        limit = re.search(r"(?:превышать|более|больше|лимит|до|максимум|свыше)\s*(\d+(?:[.,]\d+)?)\s*%", low)
        share = re.search(r"(?:оплатят|внесут|покроют|доля партн[её]ра)\s*(\d+)\s*%", low)
        if not limit or not (share or re.search("половин|пополам|50\\s*%", low)):
            raise ValueError("Укажите долю партнёра и предел расходов в процентах казны")
        if re.search(r"не стро|не начин|не раньше|только после|кроме|при условии|или |если .*если", low):
            raise ValueError("Дополнительное условие требует уточнения")
        return {"action": "joint_build", "building_type": kind, "region": ids[0],
                "partner": context["partner"], "share": int(share[1]) if share else 50,
                "limit_pct": float(limit[1].replace(",", "."))}
    return None


def quote(st, a):
    p = st["player"]
    if a["action"] == "create_polity":
        if set(a) != {"action","name","region_ids","capital_region_id"}:
            raise ValueError("Проверьте параметры новой страны")
        from .polity import check
        regions = check(st, a)
        return f"Республика {a['name']} · столица — {st['regions'][a['capital_region_id']]['name']} · " + ", ".join(r["name"] for r in regions), {}
    if set(a) != {"action","region","partner","building_type","share","limit_pct"}:
        raise ValueError("Проверьте параметры проекта")
    if any(type(a[k]) not in (int,float) for k in ("share","limit_pct")):
        raise ValueError("Укажите проценты числами")
    partner = a["partner"]
    if partner not in st["countries"] or partner == p:
        raise ValueError("Выберите другую страну")
    if not 0 < a["share"] < 100 or not 0 < a["limit_pct"] <= 100:
        raise ValueError("Проверьте проценты участия и лимит")
    rid = a["region"]
    region = st["regions"].get(rid)
    if not region or region["country"] != p or str(region["zone"]) in st.get("conflicts", {}):
        raise ValueError("Для стройки нужен свой бесспорный регион")
    kind = a["building_type"]
    if kind not in construction.catalog():
        raise ValueError("Объект не найден")
    points = actions._placement_points(st, rid, 1)
    if not points:
        raise ValueError("Нет места для стройки")
    est = construction.preview(st, p, kind, *points[0], rid)
    total = est["total_cost"]
    cost = round(total * (100-a["share"]) / 100, 6)
    cap = st["countries"][p]["cash"] * a["limit_pct"] / 100
    title = (f"{est['name']} · {region['name']} · {est['days']} дн. · всего {total:.3f}. "
             f"{st['countries'][partner]['name']} оплачивает {a['share']} % ({total-cost:.3f}). "
             f"Наша доля {cost:.3f}, предел {cap:.3f} ({a['limit_pct']:g} % казны)")
    return title, dict(cost=cost, total=total, cap=cap, point=points[0], days=est["days"], steel=est["steel_need"])


def preview(st, batch):
    json.dumps(batch, allow_nan=False)
    if not batch or len(batch) > actions.MAX_ACTIONS or not all(isinstance(a, dict) for a in batch):
        raise ValueError("Проверьте состав приказа")
    if any(a.get("action") in SPECIAL for a in batch):
        if len(batch) != 1:
            raise ValueError("Подтвердите международное решение отдельно")
        a = batch[0]
        title, details = quote(st, a)
        return [dict(index=0, order=0, status="ok", action=a["action"], message=title, details=details)]
    return actions.preview_actions(st, batch)


def enqueue(st, batch, text, replace_id=None):
    checks = preview(st, batch)
    if len(checks) != len(batch):
        raise ValueError("Не все части приказа распознаны")
    due = st["day"] + 1
    if batch[0].get("action") not in SPECIAL:
        _, due = constraints(st, text)
        batch = actions.sanitize_actions(batch, st, limit=actions.MAX_ACTIONS, keep_invalid=True)
    queue = list(st.get("plans", []))
    pos = len(queue)
    if replace_id:
        pos = next((i for i,p in enumerate(queue) if p["id"] == replace_id), -1)
        if pos < 0:
            raise ValueError("Изменяемый приказ уже снят")
        queue.pop(pos)
    if len(queue)+len(batch) > 80:
        raise ValueError("Сначала проведите ход или освободите очередь")
    if any(c["status"] != "ok" for c in checks):
        raise ValueError(next(c["message"] for c in checks if c["status"] != "ok"))
    for c in sorted(checks, key=lambda x: x["order"]):
        a = batch[c["index"]]
        queue.insert(pos, dict(id=uuid.uuid4().hex, action=a, text=text[:1500], actor=st["player"], due=due,
                          title=c["message"], details=c["details"], day=st["day"], status="queued"))
        pos += 1
    st["plans"] = queue
    return checks


def joint(st, item):
    a = item["action"]
    _, d = quote(st, a)
    p, partner = st["player"], a["partner"]
    home, other = st["countries"][p], st["countries"][partner]
    rel = diplomacy._rel(st, p, partner)
    if rel < 30:
        raise ValueError("Партнёр отказался из-за напряжённых отношений")
    if rel < 50 and a["share"] > 30:
        item.update(status="counter", deadline=st["day"]+14, offer=30)
        return "Партнёр предлагает оплатить 30 %. На ответ есть 14 дней"
    if st.get("rules", {}).get("sandbox"):
        raise ValueError("Совместная оплата требует включённого бюджета")
    cost = d["cost"]
    contribution = d["total"] - cost
    foreign = contribution * other["fx"] / home["fx"]
    if cost > item["details"]["cap"]:
        raise ValueError("Превышен подтверждённый лимит казны")
    if home["cash"] < cost or other["cash"] < foreign:
        raise ValueError("Одной из сторон не хватает средств")
    home["cash"] += contribution
    other["cash"] -= foreign
    b = construction.start_building(st, p, a["building_type"], *d["point"], a["region"])
    b["contributions"] = {p: cost, partner: foreign}
    item["building_id"] = b["id"]
    diplomacy.change_relation(st, p, partner, 2, "совместная стройка")
    return f"{b['name']} · наша доля {cost:.3f}, партнёр {contribution:.3f} · {d['days']} дн."


def process(st, world):
    results = []
    for item in list(st.get("plans", [])):
        if st["day"] < item.get("due", 0):
            continue
        if item["status"] == "counter" and st["day"] <= item["deadline"]:
            continue
        a = item["action"]
        trial = copy.deepcopy(st)
        status = "done"
        try:
            if item["actor"] != st["player"]:
                raise ValueError("Изменился исполнитель")
            if item["status"] == "counter":
                raise ValueError("Срок ответа партнёру истёк")
            if a["action"] == "command":
                _, apply = COMMANDS[a["name"]]
                apply(trial, a["body"], **a["params"])
                message = item["title"]
            elif a["action"] == "joint_build":
                message = joint(trial, item)
                if item["status"] == "counter":
                    status = "counter"
            elif a["action"] == "create_polity":
                from .polity import create
                message = create(trial, a, world)
            else:
                check = actions.preview_actions(trial, [a])[0]
                if check["status"] != "ok":
                    raise ValueError(check["message"])
                res = actions.execute_actions(trial, [a])[0]
                if res["status"] != "ok":
                    raise ValueError(res["message"])
                message = res["message"]
            if status == "done":
                trial["plans"] = st["plans"]
                st.update(trial)
        except (ValueError, KeyError, TypeError) as exc:
            status = "failed"
            message = str(exc) if isinstance(exc, ValueError) else "Параметры приказа устарели"
        if status != "counter":
            st["plans"].remove(item)
        results.append(dict(id=item["id"], day=st["day"], title=item["title"], status=status, message=message))
    if results:
        st["plan_history"] = (st.get("plan_history", []) + results)[-300:]
    return results


def change(st, identifier, mode):
    queue = st.get("plans", [])
    item = next((p for p in queue if p["id"] == identifier), None)
    if not item:
        raise ValueError("Решение уже снято или исполнено")
    i = queue.index(item)
    if mode == "remove":
        queue.remove(item)
    elif mode in ("first", "up", "down"):
        target = 0 if mode == "first" else max(0, i + (1 if mode == "down" else -1))
        queue.insert(target, queue.pop(i))
    elif mode == "accept" and item["status"] == "counter":
        a = dict(item["action"], share=item["offer"])
        title, d = quote(st, a)
        if d["cost"] > item["details"]["cap"]:
            raise ValueError("Встречная доля превышает лимит. Измените решение")
        d["cap"] = item["details"]["cap"]
        item.update(action=a, status="queued", title=title, details=d)
    else:
        raise ValueError("Недоступная операция с очередью")


COMMANDS = {}


def command(title):
    def register(func):
        COMMANDS[func.__name__] = (title, func)
        return func
    return register


def enqueue_command(st, name, body, params):
    json.dumps([body, params], allow_nan=False)
    queue = st.setdefault("plans", [])
    if any(p.get("action",{}).get("name")==name and p["action"].get("params")==params and p["action"].get("body")==body for p in queue) and name not in ("_production_order", "_set_budget"):
        raise ValueError("Этот приказ уже в очереди")
    if len(queue) >= 80:
        raise ValueError("Очередь заполнена")
    title, apply = COMMANDS[name]
    a = dict(action="command", name=name, body=body, params=params)
    trial = copy.deepcopy(st)
    out = apply(trial, body, **params)
    player = st["player"]
    price = max(0, st["countries"][player]["cash"]-trial["countries"][player]["cash"])
    record = out.get("building") or out.get("order") or out.get("active") or out.get("agreement") or {}
    desc = record.get("name") or record.get("title") or body.get("model")
    if desc:
        title += " · " + str(desc)[:120]
    queue.append(dict(id=uuid.uuid4().hex, action=a, text="", actor=player, title=title,
                      details=dict(cost=price, days=record.get("days_left", 0), factories=record.get("factories", 0)),
                      day=st["day"], status="queued"))
    if name == "_units_move":
        # Only for map previews. Execution still recalculates the route.
        queue[-1]["route_preview"] = {str(u["id"]): u.get("goal") for u in out["units"]}
    return out


def validate_queue(st):
    queue = st.get("plans", [])
    if not isinstance(queue, list) or len(queue)>80:
        raise ValueError
    seen = set()
    for item in queue:
        json.dumps(item, allow_nan=False)
        if not isinstance(item["text"], str) or not isinstance(item["day"], int):
            raise ValueError
        if not isinstance(item.get("due", 0), int) or not isinstance(item["title"], str):
            raise ValueError
        if not isinstance(item["id"], str) or item["id"] in seen or item["actor"] != st["player"]:
            raise ValueError
        seen.add(item["id"])
        a = item["action"]
        kind = a["action"]
        if item["status"] not in ("queued", "counter") or not isinstance(item["details"], dict):
            raise ValueError
        if item["status"] == "counter" and (kind != "joint_build" or not isinstance(item["deadline"], int)):
            raise ValueError
        if kind == "command":
            if a["name"] not in COMMANDS or not isinstance(a["body"], dict) or not isinstance(a["params"], dict):
                raise ValueError
        elif kind == "joint_build":
            if a["region"] not in st["regions"] or a["partner"] not in st["countries"] or item["details"]["cap"] < 0:
                raise ValueError
        elif kind == "create_polity":
            if not all(i in st["regions"] for i in a["region_ids"]):
                raise ValueError
        elif kind not in actions.ALLOWED_ACTION_KEYS or kind == "none":
            raise ValueError
    for zone, cc in st.get("owner_changes", {}).items():
        if cc not in st["countries"] or not any(str(r["zone"]) == zone and r["country"] == cc for r in st["regions"].values()):
            raise ValueError
