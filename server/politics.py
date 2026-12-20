"""Political laws, cabinet appointments, and political-power economy."""
from __future__ import annotations

LAW_OPTIONS = {
    "economic_model": {
        "label": "Экономический курс",
        "cost": 25,
        "choices": {
            "market": {"label": "Рыночный", "description": "Выше потенциал роста, больше социальные компромиссы.",
                       "growth": 0.2, "support": -0.15, "stability": -0.1},
            "mixed": {"label": "Смешанный", "description": "Сбалансированное сочетание частного и государственного сектора.",
                      "growth": 0.0, "support": 0.0, "stability": 0.0},
            "state_led": {"label": "Государственный", "description": "Выше управляемость, ниже динамика частного сектора.",
                          "growth": -0.15, "support": 0.1, "stability": 0.2},
        },
    },
    "welfare": {
        "label": "Социальная политика",
        "cost": 25,
        "choices": {
            "lean": {"label": "Сдержанная", "description": "Меньше нагрузка на бюджет, ниже общественная поддержка.",
                     "growth": 0.1, "support": -0.7, "stability": -0.2, "spending": -1.0},
            "balanced": {"label": "Сбалансированная", "description": "Умеренный уровень социальных обязательств.",
                         "growth": 0.0, "support": 0.0, "stability": 0.0, "spending": 0.0},
            "broad": {"label": "Расширенная", "description": "Выше поддержка населения при большей нагрузке на бюджет.",
                      "growth": -0.1, "support": 0.7, "stability": 0.2, "spending": 2.0},
        },
    },
    "service": {
        "label": "Военная служба",
        "cost": 25,
        "choices": {
            "professional": {"label": "Профессиональная армия", "description": "Ставка на контрактную службу.",
                             "growth": 0.05, "support": 0.1, "stability": 0.1},
            "selective": {"label": "Избирательный призыв", "description": "Ограниченный призыв для пополнения резерва.",
                          "growth": 0.0, "support": -0.1, "stability": 0.0},
            "universal": {"label": "Всеобщий призыв", "description": "Крупный резерв при высокой нагрузке на общество.",
                          "growth": -0.1, "support": -0.5, "stability": -0.1},
        },
    },
}

MINISTRIES = {
    "economy": "Экономика",
    "defense": "Оборона",
    "foreign": "Внешняя политика",
    "social": "Социальная политика",
}

INITIAL_LAWS = {
    "economic_model": "mixed",
    "welfare": "balanced",
    "service": "professional",
}


def initial_state(government: str) -> dict:
    return {
        "political_power": 50.0,
        "laws": dict(INITIAL_LAWS),
        "cabinet": {ministry: government for ministry in MINISTRIES},
    }


def ensure_country(cs: dict) -> None:
    defaults = initial_state(str(cs.get("government") or "Правительство"))
    power = cs.get("political_power")
    if isinstance(power, (int, float)) and not isinstance(power, bool):
        cs["political_power"] = max(0.0, min(200.0, float(power)))
    else:
        cs["political_power"] = defaults["political_power"]
    if not isinstance(cs.get("laws"), dict):
        cs["laws"] = dict(defaults["laws"])
    else:
        for law, choice in INITIAL_LAWS.items():
            cs["laws"].setdefault(law, choice)
    if not isinstance(cs.get("cabinet"), dict):
        cs["cabinet"] = defaults["cabinet"]
    else:
        for ministry, party in defaults["cabinet"].items():
            cs["cabinet"].setdefault(ministry, party)


def advance(cs: dict, days: int = 1) -> None:
    ensure_country(cs)
    stability = max(0.0, min(100.0, float(cs.get("stability", 50.0))))
    support = max(0.0, min(100.0, float(cs.get("gov_support", 50.0))))
    daily_gain = 0.045 + max(0.0, stability - 50.0) * 0.0003 + max(0.0, support - 50.0) * 0.0002
    cs["political_power"] = round(min(200.0, cs["political_power"] + daily_gain * max(0, days)), 2)


def modifiers(cs: dict) -> dict[str, float]:
    ensure_country(cs)
    result = {"growth": 0.0, "support": 0.0, "stability": 0.0, "spending": 0.0}
    for law, choice in cs["laws"].items():
        option = LAW_OPTIONS.get(law, {}).get("choices", {}).get(choice)
        if option:
            for key in result:
                result[key] += float(option.get(key, 0.0))
    parties = {party.get("name") for party in cs.get("parties", []) if isinstance(party, dict)}
    government = cs.get("government")
    cabinet = cs["cabinet"]
    if parties:
        cohesion = sum(cabinet.get(role) == government for role in MINISTRIES) / len(MINISTRIES)
        result["stability"] += (cohesion - 0.5) * 0.4
        result["support"] += (cohesion - 0.5) * 0.3
    return result


def view(cs: dict) -> dict:
    defaults = initial_state(str(cs.get("government") or "Правительство"))
    return {
        "political_power": float(cs.get("political_power", defaults["political_power"])),
        "laws": {**defaults["laws"], **(cs.get("laws") if isinstance(cs.get("laws"), dict) else {})},
        "cabinet": {**defaults["cabinet"], **(cs.get("cabinet") if isinstance(cs.get("cabinet"), dict) else {})},
        "campaign": cs.get("campaign"),
        "law_options": LAW_OPTIONS,
        "ministries": MINISTRIES,
        "modifiers": modifiers(cs),
    }


def enact_law(cs: dict, law: str, choice: str) -> None:
    ensure_country(cs)
    options = LAW_OPTIONS.get(law)
    if not options or choice not in options["choices"]:
        raise ValueError("Неизвестный закон или вариант")
    if cs["laws"].get(law) == choice:
        raise ValueError("Этот закон уже действует")
    cost = int(options["cost"])
    if cs["political_power"] < cost:
        raise ValueError(f"Недостаточно политической силы: требуется {cost}")
    cs["political_power"] = round(cs["political_power"] - cost, 2)
    cs["laws"][law] = choice


def appoint_minister(cs: dict, ministry: str, party: str) -> None:
    ensure_country(cs)
    if ministry not in MINISTRIES:
        raise ValueError("Неизвестное министерство")
    if not any(isinstance(item, dict) and item.get("name") == party for item in cs.get("parties", [])):
        raise ValueError("Указанная партия не представлена в стране")
    if cs["cabinet"].get(ministry) == party:
        raise ValueError("Эта партия уже руководит министерством")
    cost = 20
    if cs["political_power"] < cost:
        raise ValueError(f"Недостаточно политической силы: требуется {cost}")
    cs["political_power"] = round(cs["political_power"] - cost, 2)
    cs["cabinet"][ministry] = party


def form_cabinet(cs: dict, government: str) -> None:
    ensure_country(cs)
    cs["cabinet"] = {ministry: government for ministry in MINISTRIES}

def campaign(cs: dict, party: str, day: int) -> None:
    ensure_country(cs)
    if not any(p["name"] == party for p in cs.get("parties", [])):
        raise ValueError("Выберите зарегистрированную партию")
    if cs.get("campaign"):
        raise ValueError("Партия на эти выборы уже выбрана")
    if cs["political_power"] < 30:
        raise ValueError("Для кампании нужно 30 политической силы")
    cs["political_power"] -= 30
    cs["campaign"] = {"party": party, "day": day}


def election_flag(cs: dict, winner: dict) -> None:
    cs.setdefault("original_government", cs.get("government"))
    cs.setdefault("original_flag", cs.get("flag", cs["cc"]))
    name = winner["name"]
    if name == cs["original_government"]:
        cs["flag"] = cs["original_flag"]
    elif cs["cc"] == "RU" and name in ("КПРФ", "ЛДПР"):
        cs["flag"] = "@ru-cprf" if name == "КПРФ" else "@ru-ldpr"
    else:
        from .flags import PARTY_STYLES
        ideology = str(winner.get("ideology", "")).lower()
        aliases = {"коммунизм": "communist", "социализм": "socialist", "либерализм": "liberal",
                   "консерватизм": "conservative", "социал-демократия": "social-democratic",
                   "национализм": "nationalist", "центризм": "centrist", "зелёные": "green"}
        style = ideology if ideology in PARTY_STYLES else aliases.get(ideology, "other")
        cs["flag"] = "@party-" + style
