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
    assert region['infrastructure'] < before
    conflict.command(state, zone, 'peace', world=world)
    assert not state['conflicts']
    assert all(world.zone_at(u['lon'],u['lat']) != zone for u in group)
    for _ in range(30):
        conflict.step(state, world)
    assert abs(region['infrastructure'] - before) < 0.001
