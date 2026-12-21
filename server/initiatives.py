"""Player proposals. Only the engine assigns costs and bounded consequences."""
import re

from . import diplomacy, events, politics
from .lifecycle import date_at

# category, local recognition, pilot, benefits and trade-offs
PROGRAMS = {
    "Общество": (r"фестивал|праздник|концерт|музе|спорт|культур", "Провести открытый отбор участников",
                 {"support": 0.3, "inflation": 0.05}),
    "Технологии": (r"наук|косм|изобрет|лаборатор|технолог|робот", "Объявить конкурс прототипов",
                   {"growth": 0.12, "inflation": 0.06}),
    "Экология": (r"лес|парк|эколог|зел[её]н|мусор|природ", "Привлечь местные экологические службы",
                 {"life": 0.18, "growth": -0.06}),
    "Экономика": (r"бизнес|торгов|промышлен|рынок|эконом|инвест", "Запустить пилот с малым бизнесом",
                  {"unemployment": -0.12, "inflation": 0.08}),
    "Транспорт": (r"поезд|трамва|транспорт|автобус|дорог", "Испытать программу на одном маршруте",
                  {"life": 0.13, "inflation": 0.04}),
    "Политика": (r"реформ|парламент|закон|конституц", "Вынести проект на парламентские слушания",
                 {"stability": 0.25, "support": -0.1}),
}
DEFAULT = ("", "Проверить идею в одном регионе", {"support": 0.15, "growth": -0.04})


def category_for(text):
    return next((k for k, (pattern, _, _) in PROGRAMS.items() if re.search(pattern, text, re.I)), "Мир")


QUESTIONS = {
    "Общество": "Местные организаторы готовы начать с одной площадки. Стоит ли расширять программу до обсуждения с жителями?",
    "Технологии": "Научные центры предлагают сначала проверить идею на прототипе. Как учитывать риск неудачи?",
    "Экология": "Местные службы готовы начать работу, но предприятия опасаются временного снижения выпуска. Как поступить?",
    "Экономика": "Предприниматели рассчитывают на новые рабочие места. Как проверить спрос, не разгоняя цены?",
    "Транспорт": "Городские службы предлагают испытания на одном маршруте. Как учесть интересы остальных районов?",
    "Политика": "Парламент готов к слушаниям, а муниципалитеты хотят сначала обсудить проект на местах. Кому дать слово первым?",
    "Мир": "Стоит ли начать с эксперимента в одном регионе или сначала собрать мнения жителей?",
}


def describe(topic, category, dilemma, pilot):
    """Keep the order playable even if the model simply echoes the title."""
    inferred = category_for(topic)
    if inferred != "Мир" or category not in PROGRAMS:
        category = inferred
    words = set(_words(topic))
    if len(set(_words(dilemma)) - words) < 2:
        dilemma = QUESTIONS[category]
    if not set(_words(pilot)) - words:
        pilot = PROGRAMS.get(category, DEFAULT)[1]
    return category, dilemma, pilot


def _words(text):
    return (word[:4] for word in re.findall(r"\w{3,}", text.casefold()))


def submit(state, order):
    player = state["player"]
    cs = state["countries"][player]
    who = order.get("country")
    invite = order["action"] == "invite"
    topic = order["topic"]
    if not topic:
        raise ValueError("Укажите тему")
    if invite and (who == player or who not in state["countries"]):
        raise ValueError("Выберите страну, которой адресовано приглашение")
    if not invite and re.search("студент", topic, re.I) and re.search("проезд|транспорт", topic, re.I):
        if cs.get("student_pass"):
            raise ValueError("Программа проезда уже действует")
        stats = [state["regions"][rid].get("infrastructure", 0) for rid in cs["regions"]]
        reach = min(.85, max(.05, sum(stats)/max(1, len(stats))/100))
        passengers = round(cs["population"] * .025 * reach)
        price = round(cs["gdp"]*.00004*reach, 4)
        if cs["cash"] < price:
            raise ValueError("В казне не хватает средств на месяц проезда")
        cs["cash"] -= price
        cs["student_pass"] = dict(end=state["day"]+30, passengers=passengers, price=price)
        return (f"Студенческий проезд · 30 дней · охват до {passengers:,} человек · расходы {price:.4f}",
                {"days":30, "cost":price})
    cost, days = (3, 1) if invite else (8, 3)
    power = cs.get("political_power", 50)
    if power < cost:
        raise ValueError(f"Требуется {cost} ед. политической власти, доступно {power:g}")
    queue = cs.get("initiatives", [])
    if any((invite and q.get("country") == who) or
           (not invite and q["topic"].casefold() == topic.casefold()) for q in queue):
        raise ValueError("Запрос уже в работе")
    due = state["day"] + days
    if invite:
        chat = diplomacy.ensure_bilateral(state, who)
        message = "Приглашаем главу вашего государства на неформальную встречу за чашкой чая." if "чай" in topic.casefold() else topic
        diplomacy.add_message(state, chat["id"], player, message)
        label = "Приглашение · " + state["countries"][who]["name"] + " · ответ в чате"
    else:
        label = "Проект на рассмотрение · " + order["category"] + " · решение в событиях"
    politics.ensure_country(cs)
    cs["political_power"] = round(power - cost, 2)
    cs.setdefault("initiatives", []).append({**order, "due": due})
    return f"{label} · {date_at(state, due)} · −{cost} политической власти", {"days": days, "power": cost}


def _reply(state, player, request):
    cc = request["country"]
    name = state["countries"][cc]["name"]
    relation = diplomacy._rel(state, player, cc)
    conflict = any(b["country"] == cc for b in state.get("conflicts", {}).values())
    accepted = not conflict and relation >= 35
    tea = "чай" in request["topic"].casefold()
    if accepted:
        answer = ("С удовольствием встретимся за чашкой чая." if tea else "Благодарим за приглашение. Мы согласны на встречу.")
        answer += " Какой формат вы предлагаете?"
        choices = [
            dict(title="Встреча без прессы", description="Обсудить спорные вопросы с глазу на глаз.", relation_delta=2),
            dict(title="Совместное заявление", description="Подчеркнуть открытость диалога.", relation_delta=1,
                 effects={"support": 0.2}, duration=21),
        ]
    else:
        answer = "Сейчас личная встреча преждевременна. Готовы сохранить рабочий контакт через посольство."
        choices = [
            dict(title="Продолжить переписку", description="Сохранить канал связи.", relation_delta=0.5),
            dict(title="Отложить визит", description="Оставить вопрос открытым."),
        ]
    chat = diplomacy.ensure_bilateral(state, cc)
    diplomacy.add_message(state, chat["id"], cc, answer, role="country")
    events.add_event(state, cc, dict(title=name + (" · приглашение принято" if accepted else " · визит отложен"),
                     description=request["topic"] + "\n" + answer, category="Дипломатия", importance=4,
                     choices=choices), source="invitation")


def step(state):
    player = state["player"]
    cs = state["countries"][player]
    program = cs.get("student_pass")
    if program and state["day"] >= program["end"]:
        passengers = program["passengers"]
        gain = min(1.0, passengers/max(1, cs["population"])*40)
        cs["gov_support"] = min(100, cs["gov_support"]+gain)
        events.add_event(state, player, dict(title="Итоги льготного проезда",
                         description=f"Расчётный охват — {passengers:,} студентов. Расходы — {program['price']:.4f}.",
                         category="Транспорт", importance=4,
                         choices=[dict(title="Пересмотреть маршруты", effects={"life":.2,"growth":-.1}),
                                  dict(title="Завершить программу", effects={"support":-.1})]), source="initiative")
        del cs["student_pass"]
    for request in list(cs.get("initiatives", [])):
        if request["due"] > state["day"]:
            continue
        if request["action"] == "invite":
            _reply(state, player, request)
        else:
            category = request["category"]
            _, pilot, effects = PROGRAMS.get(category, DEFAULT)
            topic = request["topic"]
            dilemma = request.get("dilemma") or "Ведомства спорят, стоит ли начинать с эксперимента или сначала собрать мнения жителей."
            choices = [
                dict(title=request.get("pilot") or pilot, description="Ограниченный проект на 30 дней.",
                     effects=effects, duration=30),
                dict(title="Провести общественные слушания", description="Уточнить условия до запуска.",
                     effects={"stability": 0.12}, duration=14),
                dict(title="Снять с рассмотрения", description="Закрыть проект без дополнительных расходов."),
            ]
            events.add_event(state, player, dict(title="Инициатива · " + topic[:110], description=topic + "\n" + dilemma,
                             category=category, importance=4, choices=choices), source="initiative")
        cs["initiatives"].remove(request)
