from conftest import new_game
from server import conflict, economy, units


def test_campaign_and_transfers(client, game_module):
    new_game(client, 'RU')
    state = game_module.game.require_state()
    cs = state['countries']['RU']
    party = cs['parties'][1]['name']
    cs['political_power'] = 100
    for p in cs['parties']:
        p['support'] = 90 if p['name'] == party else 1
    assert client.post('/api/politics/campaign', json={'party': party}).is_success
    assert not client.post('/api/politics/campaign', json={'party': party}).is_success
    assert cs['political_power'] == 70
    economy._player_election(state, cs)
    assert cs['government'] == party and not cs.get('campaign')
    assert cs['flag'].startswith('@')
    unit = {'kind':'infantry', 'hp':100}
    speed = units._base_speed(unit)
    unit['composition'] = [{'kind':'apc','quantity':2}]
    assert units._base_speed(unit) > speed


def test_conflict_recovery(client, game_module):
    new_game(client, 'RU')
    state = game_module.game.require_state()
    world = game_module.world
    zone = world.zone_at(2.35, 48.86)
    region = next(r for r in state['regions'].values() if r['zone'] == zone)
    before = region['infrastructure']
    conflict.command(state, zone, 'begin', world=world)
    group = [u for u in state['units'] if u['country']=='RU' and u['kind'] in conflict.GROUND][:4]
    for u in group:
        u.update(lon=2.35, lat=48.86, goal=None)
    for _ in range(12):
        state['day'] += 1
        conflict.step(state, world)
    assert state['conflicts'][str(zone)]['controlled']
    assert region['damaged_homes'] > 0
    assert region['infrastructure'] < before
    conflict.command(state, zone, 'peace', world=world)
    assert not state['conflicts']
    assert all(world.zone_at(u['lon'],u['lat']) != zone for u in group)
    for _ in range(30):
        conflict.step(state, world)
    assert region['damaged_homes'] == 0
    assert abs(region['infrastructure'] - before) < 0.001


def test_staff_orders(client, game_module):
    from server.ai.actions import rule_parse, preview_actions, execute_actions
    from server import production
    new_game(client, 'RU')
    state = game_module.game.require_state()
    world = game_module.world
    commands = rule_parse(state, 'Создай ЧВК Патриоты; создай кибербатальон; напади на Францию')
    assert all(x['status'] == 'ok' for x in preview_actions(state, commands))
    assert not state.get('conflicts')
    assert not state['countries']['RU'].get('special_groups')
    assert all(x['status'] == 'ok' for x in execute_actions(state, commands))
    zone = world.zone_at(2.35, 48.86)
    battle = state['conflicts'][str(zone)]
    unit = next(u for u in state['units'] if u['country']=='RU' and u['kind'] in conflict.GROUND)
    unit.update(lon=2.35, lat=48.86, goal=None)
    order = rule_parse(state, 'Пусти 2 ракеты на ' + battle['name'] + ' ночью через 2 дня')
    stock = production._inventory(state, 'RU')['stock']
    key = production.catalog()['items']['missile']['stock']
    before = stock[key]
    assert execute_actions(state, order)[0]['status'] == 'ok'
    assert execute_actions(state, order)[0]['status'] == 'error'
    for expected in [before, before-2, before-2]:
        state['day'] += 1
        conflict.step(state, world)
        assert stock[key] == expected
    assert execute_actions(state, rule_parse(state, 'заключи мир с Францией'))[0]['status'] == 'ok'
    assert not state['conflicts']
