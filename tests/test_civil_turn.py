from collections import Counter
from conftest import new_game
from server import technology


def test_civil_tree(client, game_module):
    new_game(client, "DE")
    state = game_module.game.require_state()
    cat = technology.catalog()["techs"]
    civil = {k:v for k,v in cat.items() if v['branch'] != 'defense' and not k.startswith('fleet_')}
    assert len(civil) == len({v['name'] for v in civil.values()}) == 575
    assert set(Counter(v['branch'] for v in civil.values()).values()) == {45, 50, 55}
    assert len(technology.catalog()["legacy"]) == 30
    assert technology.tx("civil_industry_10_1")["effects"]
    known = set()
    while len(known) < len(civil):
        reachable = {k for k,v in civil.items() if set(v['requires']) <= known}
        assert reachable - known
        known.update(reachable)
    track = [k for k in civil if k.startswith('civil_energy_01_')]
    assert len(track) == 5
    for k in track:
        assert civil[k]['effects'] and civil[k]['days'] and civil[k]['cost']
    before = technology.bonuses(state, 'DE')['power']
    technology.start_research(state, 'DE', track[0])
    technology.ensure_country(state, 'DE')['projects'][0]['days_left'] = .1
    technology.step(state)
    assert technology.bonuses(state, 'DE')['power'] > before
    assert not technology._missing_requires(state,'DE',civil[track[1]])


def test_turn_news_and_single_undo(client, game_module):
    new_game(client, "DE")
    st = game_module.game.require_state()
    st["scripted_events"] = [dict(day=d, country="DE", title=f"Событие {d}", text="Сводка за день",
                                importance=3, effects={}, fired=False) for d in [1, 3]]
    def advance():
        return client.post('/api/game/advance', json={'days':2}).json()['state']
    first = advance()
    second = advance()
    assert first['news'] and second['news']
    assert all(n['day'] > first['day'] for n in second['news'])
    assert not {n['id'] for n in first['news']} & {n['id'] for n in second['news']}
    assert second['can_undo_turn']
    client.post('/api/game/snapshot',json={'label':'Ручная точка'})
    restored = client.post('/api/game/rollback',json={'last_turn':True}).json()['state']
    assert restored['day'] == first['day'] and not restored['can_undo_turn']
    assert restored['news'] == first['news']
    assert not client.post('/api/game/rollback',json={'last_turn':True}).is_success
