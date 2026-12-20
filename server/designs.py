"""Fictional research programmes. Numbers are game balance values, not specifications."""

# Programme, role, relative mobility. The common series is also available to custom countries.
SERIES = {
    "infantry": ("Дозор", "Мобильная пехота", 1.05),
    "tank": ("Рубеж", "Линейная бронегруппа", .94),
    "apc": ("Тропа", "Транспорт пехоты", 1.06),
    "artillery": ("Гром", "Поддержка соединений", .91),
    "aircraft": ("Зенит", "Контроль воздушной зоны", 1.04),
    "helicopter": ("Бриз", "Воздушная мобильность", 1.08),
    "drone": ("Стриж", "Беспилотная поддержка", 1.1),
    "air_defense": ("Свод", "Защита воздушной зоны", .92),
    "missile": ("Комета", "Резерв поддержки", 1.0),
    "launcher": ("Скат", "Мобильный комплекс", .98),
    "missile_silo": ("Гранит", "Стационарный комплекс", 0),
    "ship": ("Океан", "Морское присутствие", .95),
}
PROGRAMMES = {
    "drone": dict(RU="Роса", US="Cirrus", CN="Юнь", GB="Linnet", FR="Aurore", DE="Fink",
                  IN="Нила", JP="Сора", KR="Нури", IT="Vela", TR="Bulut", BR="Arara",
                  CA="Maple", AU="Wren", SE="Vind", PL="Obłok", UA="Обрій", ES="Bruma"),
    "air_defense": dict(RU="Арка", DE="Kuppel", US="Vault", CN="Шань"),
    "ship": dict(FR="Alizé", GB="Firth", JP="Минамо", IT="Levante", US="Harbour"),
    "helicopter": dict(IT="Vento", RU="Иволга", US="Pine", CN="Лу", FR="Azur"),
    "launcher": dict(US="Mesa", CN="Юэ", RU="Плато", DE="Kamm", IN="Гири"),
    "missile": dict(US="Comet Trail", FR="Éclair", CN="Гуан", IN="Джоти", GB="Glint"),
}
MOBILITY = {}
RATINGS = {}


def extend(data):
    for kind, (base, role, mobility) in SERIES.items():
        programmes = {"*": base, **PROGRAMMES.get(kind, {})}
        for index, (cc, family) in enumerate(programmes.items()):
            rows = data.setdefault(cc, {}).setdefault(kind, [])
            previous = None
            for generation, year in enumerate((2010, 2020, 2030, 2040)):
                name = f"{family} {('I','II','III','IV')[generation]}"
                code = f"fleet_{'common' if cc=='*' else cc}_{kind}_series_{generation}"
                requires = [previous] if previous else []
                if generation or cc != "*":
                    requires.append(f"defense_{min(4, generation+1)}")
                rating = 35 + generation * 12 + index % 6
                efficiency = 100 + generation * 5 - index % 6
                RATINGS[name] = rating
                MOBILITY[name] = round(mobility * (1 + generation * .04 - index % 4 * .01), 2)
                rows.append({"name": name, "id": code if generation or cc != "*" else "",
                             "requires": requires, "metadata": {
                                 "family": family, "role": role, "year": year,
                                 "fictional": True, "rating": rating, "efficiency": efficiency,
                                 "description": f"{name} · условный проект. {role}. Сила {rating} · выпуск {efficiency}%."}})
                previous = rows[-1]["id"]
