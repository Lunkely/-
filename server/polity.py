"""Мирное выделение регионов без перезапуска сценария."""
import copy
import re
from . import diplomacy, production, scenarios
from .lifecycle import add_news


def check(st, a):
    ids, name = a.get("region_ids"), a.get("name")
    if not isinstance(name, str) or not re.fullmatch(r"[А-Яа-яЁёA-Za-z][А-Яа-яЁёA-Za-z -]{1,48}", name):
        raise ValueError("Укажите название республики")
    if any(c["name"].casefold() == name.strip().casefold() for c in st["countries"].values()):
        raise ValueError("Страна с таким названием уже есть")
    if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids) or len(set(ids)) != len(ids):
        raise ValueError("Выберите разные регионы")
    if a.get("capital_region_id") not in ids:
        raise ValueError("Столица должна быть в одном из отмеченных регионов")
    home = st["countries"][st["player"]]
    regions = []
    for rid in ids:
        r = st["regions"].get(rid)
        if not r or r["country"] != st["player"] or rid not in home["regions"]:
            raise ValueError("Можно выделять только свои регионы")
        if str(r["zone"]) in st.get("conflicts", {}) or r.get("disputed") or r.get("controller") not in (None, st["player"]):
            raise ValueError("Спорный регион. Сначала согласуйте его статус на переговорах")
        regions.append(r)
    if len(ids) >= len(home["regions"]):
        raise ValueError("У исходной страны должен остаться хотя бы один регион")
    return regions


def create(st, a, world):
    regions = check(st, a)
    ids = a["region_ids"]
    p = st["player"]
    home = st["countries"][p]
    cc = next(f"R{i:02}" for i in range(1, 10000) if f"R{i:02}" not in st["countries"])
    capital = st["regions"][a["capital_region_id"]]
    cs = scenarios._new_country_state(world, cc, dict(name=a["name"].strip(), capital=capital["name"],
            flag="@civic", **{k: home[k] for k in ("currency", "symbol", "fx", "continent")}))
    cs.update(regions=list(ids), capital_region_id=a["capital_region_id"], election_day=st["day"]+365)
    st["countries"][cc] = cs
    # Региональные веса исходного сценария могут отличаться от текущих национальных итогов.
    for field, keys in (("population", ["population"]), ("gdp", ["gdp", "gdp_local", "gdp_usd", "debt", "cash", "budget"])):
        total = sum(st["regions"][i].get(field, 0) for i in home["regions"])
        fraction = sum(r.get(field, 0) for r in regions)/total if total else len(ids)/len(home["regions"])
        for k in keys:
            cs[k] = round(home.get(k, 0)*fraction, 0 if k == "population" else 6)
            home[k] = home.get(k, 0)-cs[k]
    for country in (cs, home):
        country["gdp_per_capita"] = country["gdp_usd"]*1e9/max(1, country["population"])
    cs["resources"] = copy.deepcopy(home.get("resources", {}))
    for key, resource in cs["resources"].items():
        for k in ("production", "consumption", "stock"):
            if k in resource:
                resource[k] *= fraction
                home["resources"][key][k] -= resource[k]
    troops = min(1000, int(production._manpower_available(st, home)), int(cs["population"]))
    home["manpower_used"] = home.get("manpower_used", 0) + troops
    cs.update(reservists=troops, manpower_used=troops, staff=troops)
    capital["garrison"] = troops
    home["regions"] = [rid for rid in home["regions"] if rid not in ids]
    for region in regions:
        region.update(country=cc, controller=cc)
        st.setdefault("owner_changes", {})[str(region["zone"])] = cc
    for b in st["buildings"]:
        if b["region"] in ids and b["country"] == p:
            b["country"] = cc
    diplomacy.set_relation(st, p, cc, 65)
    msg = f"Создана республика {cs['name']} · регионов {len(ids)} · гарнизон {troops}"
    add_news(st, msg, "Столица — " + cs["capital"], "Политика", 4, p)
    return msg


def transfer(st, region, recipient):
    """Передача по соглашению с сохранением идентификатора региона."""
    old = region["country"]
    origin, target = st["countries"][old], st["countries"][recipient]
    rid = region["id"]
    if len(origin["regions"]) <= 1 or origin.get("capital_region_id") == rid:
        raise ValueError("Нельзя передать столицу или последний регион")
    for field in ("population", "gdp"):
        total = sum(st["regions"][i].get(field, 0) for i in origin["regions"])
        fraction = region.get(field, 0)/total if total else 1/len(origin["regions"])
        amount = round(origin[field]*fraction, 0 if field == "population" else 6)
        origin[field] -= amount
        target[field] += amount if field == "population" else amount*target["fx"]/origin["fx"]
    for cs in (origin, target):
        cs["gdp_local"] = cs["gdp"]
        cs["gdp_usd"] = cs["gdp"]/cs["fx"]
        cs["gdp_per_capita"] = cs["gdp_usd"]*1e9/max(1, cs["population"])
    origin["regions"].remove(rid)
    target["regions"].append(rid)
    region.update(country=recipient, controller=recipient)
    st.get("partition", {}).pop(str(region["zone"]), None)
    st.setdefault("owner_changes", {})[str(region["zone"])] = recipient
    for b in st["buildings"]:
        if b["region"] == rid and b["country"] == old:
            b["country"] = recipient
