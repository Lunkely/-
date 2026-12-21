"""Deterministic campaign orders. Time slots are phases of a game turn."""
import re
from datetime import timedelta
from . import conflict, production
from .lifecycle import add_journal, day_to_date, capital_coords

PREFIX = re.compile(
    r'^(?:напади|напасть|объяви войну|начни войну|заключи перемирие|заключи мир|создай (?:чвк|кибер\s*батальон)|'
    r'назначь офис|(?:за)?пусти(?:ть|те)?(?=\s+(?:\d+\s+)?(?:дрон|бпла|ракет|беспилотник))|'
    r'восстанови жиль[её])\b', re.I)
ALIASES = {
    'объявить войну': 'объяви войну', 'начать войну': 'начни войну',
    'заключить мир': 'заключи мир', 'создать': 'создай', 'назначить': 'назначь',
    'восстановить': 'восстанови', 'атаковать': 'напади', 'атакуй': 'напади',
}


def normalize(text):
    text = re.sub(r'\s+', ' ', text.strip(' .!'))
    text = re.sub(r'^(?:пожалуйста,? |я хочу |хочу |давай |приказываю )+', '', text, flags=re.I)
    for alias, verb in ALIASES.items():
        if text.lower().startswith(alias + ' '):
            text = verb + text[len(alias):]
            break
    return re.sub(r'^(?:отправить|отправь|направь|направить|запускай)\b', 'запусти', text, flags=re.I)


def _region(state, place):
    def key(name):
        return name.casefold().replace('ё', 'е').strip(' «»"')
    name = key(place)
    matches = [r for r in state['regions'].values()
               if name == key(r['name']) or any(name == key(c[0]) for c in r.get('cities', []))]
    if not matches:
        raise ValueError('На карте нет совпадения для «' + place + '». Укажите название региона.')
    # The atlas contains separate polygons with the same administrative name.
    if len({(r['country'], key(r['name'])) for r in matches}) == 1:
        matches = [max(matches, key=lambda r: (sum(pop for city, pop in r.get('cities', []) if key(city) == name),
                                               r.get('population', 0)))]
    if len(matches) > 1:
        raise ValueError('Уточните регион · ' + ', '.join(r['name'] for r in matches[:5]))
    region = matches[0]
    if region['country'] == state['player']:
        raise ValueError('Это ваш регион. Поддержка доступна только за рубежом.')
    return region


def resolve(state, text, world):
    from .ai.actions import find_country
    text = normalize(text)
    match = PREFIX.match(text)
    if not match:
        raise ValueError('Уточните приказ')
    verb = match[0].lower()
    target = text[match.end():].strip(' «»"')
    player = state['player']
    cs = state['countries'][player]
    if verb.startswith('создай') or verb == 'назначь офис':
        groups = cs.setdefault('special_groups', [])
        if verb == 'назначь офис':
            group = next((g for g in groups if g['name'].casefold() == target.casefold()), None)
            if not group or group.get('office'):
                raise ValueError('Укажите название группы без офиса')
            office = next((b for b in state['buildings'] if b['country'] == player
                           and b['type'] == 'office_center' and b['status'] == 'active'
                           and not any(g.get('office') == b['id'] for g in groups)), None)
            if not office:
                raise ValueError('Постройте свободный офисный центр')
            group['office'] = office['id']
            return 'Офис закреплён за группой «' + group['name'] + '»'
        kind = 'ЧВК' if 'чвк' in verb else 'Кибербатальон'
        name = target or ('Связь' if kind != 'ЧВК' else '')
        if not re.fullmatch(r'[\w -]{2,48}', name) or len(groups) >= 12:
            raise ValueError('Название от 2 до 48 символов, максимум 12 групп')
        if any(g['name'].casefold() == name.casefold() for g in groups):
            raise ValueError('Название уже занято')
        groups.append(dict(name=name, kind=kind))
        return f'{kind} «{name}» · для активации назначьте офис'
    battles = state.get('conflicts', {})
    if verb.startswith(('пусти', 'запусти')):
        m = re.fullmatch(r'(\d{1,3})?\s*(дрон\w*|бпла|ракет\w*|беспилотник\w*)\s+(?:на|в)\s+(.+?)( ночью| днём| днем)?(?: через (\d{1,3}) д\w*)?', target.lower())
        if not m or not 1 <= int(m[1] or 1) <= 100:
            raise ValueError('Укажите количество (1–100), тип и регион конфликта')
        region = _region(state, m[3])
        zone = region['zone']
        battle = battles.get(str(zone), {})
        if battle.get('truce'):
            raise ValueError('Действует перемирие')
        if battle.get('controlled'):
            raise ValueError('Регион уже под вашим контролем')
        kind = 'missile' if m[2].startswith('ракет') else 'drone'
        count = int(m[1] or 1)
        delay = int(m[5] or 1)
        if not 1 <= delay <= 365 or battle.get('pending'):
            raise ValueError('Один приказ на регион, срок от 1 до 365 суток')
        stock = production._inventory(state, player)
        resource = production.catalog()['items'][kind]['stock']
        available = sum(v for k,v in stock['stock_by_model'].items() if k.startswith(kind+'|'))
        reserved = sum(b['pending']['count'] for b in battles.values()
                       if b.get('pending', {}).get('kind') == kind)
        free = max(0, min(available, stock['stock'].get(resource, 0)) - reserved)
        if free < count:
            raise ValueError(f'На складе свободно {free} из необходимых {count}. В очереди уже {reserved}.')
        warning = ''
        if not battle:
            if state.get('rules', {}).get('peaceful'):
                raise ValueError('В этом сценарии включён мирный режим')
            conflict.command(state, zone, 'begin', world=world)
            battle = state['conflicts'][str(zone)]
            country = state['countries'][region['country']]['name']
            warning = f'Начнётся конфликт · {country} · отношения −50. '
        phase = 'Ночь' if m[4] == ' ночью' else 'День'
        date = (day_to_date(state) + timedelta(days=delay)).strftime('%d.%m.%Y')
        label = f"{phase} · {date} · {battle['name']} · {count} шт. ({'ракеты' if kind == 'missile' else 'БПЛА'})"
        battle['pending'] = dict(day=state['day']+delay, night=phase == 'Ночь', count=count, kind=kind, label=label)
        return warning + label + ' · без наземных частей контроль не меняется'
    cc = find_country(target, state)
    if not cc or cc == player or cc not in state['countries']:
        raise ValueError('Укажите иностранное государство')
    regions = [r for r in state['regions'].values() if r['country'] == cc and r.get('zone') is not None]
    active = [r for r in regions if str(r['zone']) in battles]
    if verb == 'заключи перемирие':
        if not active:
            raise ValueError('Нет активного конфликта')
        conflict.command(state, active[0]['zone'], 'truce', world=world)
        return 'Перемирие · ' + state['countries'][cc]['name']
    if verb == 'заключи мир':
        if not active:
            raise ValueError('Нет активного конфликта')
        for region in active:
            conflict.command(state, region['zone'], 'peace', world=world)
        return 'Прекращение огня · ' + state['countries'][cc]['name']
    if verb.startswith('восстанови'):
        damaged = [r for r in regions if state.get('recovering_regions', {}).get(str(r['zone']), 0) > 0 and r not in active]
        if not damaged:
            raise ValueError('Нет повреждённых мирных регионов')
        for r in damaged:
            r['repair_until'] = state['day'] + 30
        return f'Ускоренное восстановление на 30 дней · регионов {len(damaged)}'
    if active or not regions:
        raise ValueError('Конфликт уже идёт или нет доступного региона')
    capital = world.zone_at(*capital_coords(world, cc))
    region = next((r for r in regions if r["zone"] == capital), regions[0])
    conflict.command(state, region['zone'], 'begin', world=world)
    return f"Начать конфликт · {state['countries'][cc]['name']} · {region['name']} · отношения −50"


def dispatch(state, battle, world):
    pending = battle.get('pending')
    if not pending or pending['day'] > state['day']:
        return
    del battle['pending']
    try:
        conflict.command(state, battle['zone'], pending['kind'], world=world, count=pending['count'], scheduled=True)
        status = 'Выполнено'
    except ValueError as exc:
        status = 'Отменено · ' + str(exc)
    add_journal(state, pending['label'] + ' · ' + status)
