"""Deterministic campaign orders. Time slots are phases of a game turn."""
import re
from datetime import timedelta
from . import conflict, production
from .lifecycle import add_journal, day_to_date, capital_coords

PREFIX = re.compile(r'^(?:напади|напасть|объяви войну|начни войну|заключи мир|создай (?:чвк|кибер\s*батальон)|назначь офис|пусти|запусти|восстанови жиль[её])\b', re.I)


def resolve(state, text, world):
    from .ai.actions import find_country
    text = text.strip(' .!')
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
    if verb in ('пусти', 'запусти'):
        m = re.fullmatch(r'(\d{1,3})?\s*(дрон\w*|бпла|ракет\w*)\s+(?:на|в)\s+(.+?)( ночью| днём| днем)?(?: через (\d{1,3}) д\w*)?', target.lower())
        if not m or not 1 <= int(m[1] or 1) <= 100:
            raise ValueError('Укажите количество (1–100), тип и регион конфликта')
        matches = [b for b in battles.values() if m[3] in [n.lower() for n in [b['name'], *b.get('cities', [])]]]
        if len(matches) != 1 or matches[0]['controlled']:
            raise ValueError('Нужен один активный спорный регион или город из его списка')
        battle = matches[0]
        kind = 'missile' if m[2].startswith('ракет') else 'drone'
        count = int(m[1] or 1)
        delay = int(m[5] or 1)
        if not 1 <= delay <= 365 or battle.get('pending'):
            raise ValueError('Один приказ на регион, срок от 1 до 365 суток')
        stock = production._inventory(state, player)
        resource = production.catalog()['items'][kind]['stock']
        available = sum(v for k,v in stock['stock_by_model'].items() if k.startswith(kind+'|'))
        if min(available, stock['stock'].get(resource, 0)) < count:
            raise ValueError('Недостаточно техники на складе')
        phase = 'Ночь' if m[4] == ' ночью' else 'День'
        date = (day_to_date(state) + timedelta(days=delay)).strftime('%d.%m.%Y')
        label = f"{phase} · {date} · {battle['name']} · {count} шт. ({'ракеты' if kind == 'missile' else 'БПЛА'})"
        battle['pending'] = dict(day=state['day']+delay, night=phase == 'Ночь', count=count, kind=kind, label=label)
        return label + ' · проверка склада и присутствия войск при выполнении'
    cc = find_country(target, state)
    if not cc or cc == player or cc not in state['countries']:
        raise ValueError('Укажите иностранное государство')
    regions = [r for r in state['regions'].values() if r['country'] == cc and r.get('zone') is not None]
    active = [r for r in regions if str(r['zone']) in battles]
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
        conflict.command(state, battle['zone'], pending['kind'], world=world, count=pending['count'])
        status = 'Выполнено'
    except ValueError as exc:
        status = 'Отменено · ' + str(exc)
    add_journal(state, pending['label'] + ' · ' + status)
