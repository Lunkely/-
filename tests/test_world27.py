import pytest
from server.world import world, build_new_state
from server import construction, production
from server.units import _speed
from conftest import submit_and_process, new_game

def test_2027(client):
    st = new_game(client,'RU','world2027')['state']
    assert st['date']=='2027-01-01'
    assert st['countries']['UA']['relation']==1
    assert st['player_country']['gdp_usd']==pytest.approx(2675.035,abs=.01)
    assert st['player_country']['population']==143044000
    assert len(set(u['lon'] for u in st['units']))>10
    assert not any(u['photo']=='leo' for u in st['units'])
    r=next(r for r in st['regions'].values() if r['name']=='Брянская область')
    assert r['population']==1132795 and ['Брянск',372123] in r['cities']
    preview=client.get('/api/countries?scenario=world2027').json()['countries']['RU']
    assert preview['population']==st['player_country']['population']
    assert submit_and_process(client, '/api/production/order',json=dict(recipe='tank',model='Leopard 2')).status_code>=400
    o=submit_and_process(client, '/api/production/order',json=dict(recipe='tank',model='Т-80')).json()
    assert o['order']['model']=='Т-80'
    assert client.post('/api/game/advance',json={'days':1}).json()['state']['date']=='2027-01-02'

def test_totals():
    st=build_new_state(world,'DE','world2027')
    for c in st['countries'].values():
        rows=[st['regions'][i] for i in c['regions']]
        if rows:
            assert sum(r['population'] for r in rows)==round(c['population'])
            assert sum(r['gdp'] for r in rows)==pytest.approx(c['gdp'],abs=.01)
            assert min(r['population'] for r in rows)>=0

def test_infrastructure():
    st=build_new_state(world,'RU','world2027')
    r=next(r for r in st['regions'].values() if r['name']=='Брянская область')
    b=dict(region=r['id'],country='RU',type='chemical_plant',lon=34.3214,lat=53.271,status='active')
    old=r['mood']
    construction._apply_effects(st,b)
    assert r['mood']==pytest.approx(old-8)
    construction._revert_effects(st,b)
    assert r['mood']==pytest.approx(old)
    b.update(type='road')
    u=dict(country='RU',lon=b['lon'],lat=b['lat'],kind='tank')
    base=_speed(u,st)
    st['buildings'].append(b)
    assert _speed(u,st)==pytest.approx(base*1.3)


def test_variant_unlock(client):
    new_game(client,'RU','world2027',rules={'sandbox':True})
    tech='fleet_RU_t80_1'
    rows=client.get('/api/technology').json()['technologies']
    assert next(r for r in rows if r['id']==tech)['status']=='available'
    assert not any(r['id'].startswith('fleet_DE_') for r in rows)
    order=dict(recipe='tank',model='Т-80БВ')
    assert submit_and_process(client, '/api/production/order',json=order).status_code>=400
    res=submit_and_process(client, '/api/technology/research',json={'tech_id':tech})
    assert res.status_code==200,res.text[:150]
    client.post('/api/game/advance',json={'days':200})
    assert submit_and_process(client, '/api/production/order',json=order).status_code==200
