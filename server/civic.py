"""Match cabinet, electoral, legislative and research orders against game catalogs."""
import re

from . import politics, technology
from .lifecycle import add_journal

RESEARCH = re.compile(r'^(изучи(?:ть|те)?|исследуй(?:те)?|исследовать|нач(?:ни|ать) исследование|отмен(?:и|ить) исследование)\s+(.+)$', re.I)
ELECTION = re.compile(r'^(?:поддерж(?:и|ать)|нач(?:ни|ать) (?:предвыборную )?кампанию за)\s+', re.I)
MINISTRIES = {"экономик": "economy", "оборон": "defense", "иностранн": "foreign",
              "внешн": "foreign", "социальн": "social"}


def _key(value):
    return re.sub(r'[\W_]+', ' ', value.lower().replace('ё', 'е')).strip()


def _party(cs, text):
    return next((p['name'] for p in cs.get('parties', []) if
                 ' ' + _key(p['name']) + ' ' in ' ' + _key(text) + ' '), None)


def _law(text):
    for law, entry in politics.LAW_OPTIONS.items():
        for choice, option in entry['choices'].items():
            label = option['label'].lower()
            if label in text and (law == 'service' or entry['label'].lower() in text):
                return law, choice


def matches(cs, text):
    low = text.lower()
    return (RESEARCH.match(text) or (ELECTION.match(text) and ('парти' in low or _party(cs, text)))
            or (low.startswith(('назнач', 'переда', 'передай')) and 'министр' in low)
            or (low.startswith(('введ', 'ввест', 'установ', 'прим', 'перей', 'смен')) and _law(low)))


def resolve(state, text):
    cc = state['player']
    cs = state['countries'][cc]
    if not matches(cs, text):
        raise ValueError('Уточните название проекта, партии или закона')
    request = RESEARCH.match(text)
    if request:
        query = _key(request[2])
        techs = technology.catalog()['techs']
        matches_by_name = [k for k, t in techs.items() if t.get('nation', cc) == cc
                           and query in (_key(k), _key(t['name']))]
        if not matches_by_name:
            matches_by_name = [k for k, t in techs.items() if t.get('nation', cc) == cc
                               and len(query) >= 3 and query in _key(t['name'])]
        if len(matches_by_name) != 1:
            names = ', '.join(techs[k]['name'] for k in matches_by_name[:4])
            raise ValueError('Уточните технологию · ' + names if names else 'В дереве страны нет такой технологии')
        tech_id = matches_by_name[0]
        if request[1].lower().startswith('отмен'):
            technology.cancel_research(state, cc, tech_id)
            return 'Отмена исследования · ' + techs[tech_id]['name'], {}
        technology.start_research(state, cc, tech_id)
        project = technology.ensure_country(state, cc)['projects'][-1]
        return (f"Исследование · {project['name']} · {project['daily_player']:g} {cs.get('symbol', '')} в день",
                {"days": project["total_days"]})
    low = text.lower()
    before = cs.get("political_power", 50)
    option = _law(low)
    if option:
        law, choice = option
        politics.enact_law(cs, law, choice)
        entry = politics.LAW_OPTIONS[law]
        label = entry['label'] + ' · ' + entry['choices'][choice]['label']
    else:
        party = _party(cs, text)
        if not party:
            raise ValueError('Укажите название зарегистрированной партии')
        if ELECTION.match(text):
            politics.campaign(cs, party, state['day'])
            label = 'Предвыборная кампания · ' + party
        else:
            ministry = next((value for stem, value in MINISTRIES.items() if stem in low), None)
            if not ministry:
                raise ValueError('Уточните министерство')
            politics.appoint_minister(cs, ministry, party)
            label = politics.MINISTRIES[ministry] + ' · ' + party
    add_journal(state, label)
    return label, {"power": before - cs["political_power"]}
