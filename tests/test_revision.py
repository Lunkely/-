import copy

import pytest
from conftest import submit_and_process, new_game
from server import economy, construction, fleet, production, technology
from server.ai.service import fallback_diplomat_reply
from server.basins import yield_at
from server.units import _speed

def test_market_orders(client,game_module):
    new_game(client,'RU','world2027')
    st=game_module.game.require_state()
    cs=st['countries']['RU']
    r=cs['resources']['coal']
    r.update(stock=2,production=0,consumption=0)
    for mode,amount,stock,change in [('import',2,4,-2),('export',1,3,1),('stop',0,3,0),('export',10,0,3)]:
        result=client.post('/api/world/trade',json=dict(key='coal',mode=mode,amount=amount))
        assert result.status_code==200
        r=cs['resources']['coal']
        price=economy.resource_price_local(st,cs,'coal')
        assert economy._settle_resource(st,cs,'coal',r)==pytest.approx(change*price)
        assert r['stock']==stock
    assert client.post('/api/world/trade',json=dict(key='coal',mode='import',amount=-1)).status_code>=400

def test_local_extraction(client,game_module):
    new_game(client,'DE')
    st=game_module.game.require_state()
    p=construction.preview(st,'DE','iron_ore_mine',6.25,49.25)
    assert p['efficiency']>0 and p['resource']=='iron_ore'
    assert yield_at('mine',11.57,48.14)[0]==0
    with pytest.raises(ValueError,match='сырьевой'):
        construction.start_building(st,'DE','iron_ore_mine',11.57,48.14)
    r=st['countries']['DE']['resources']['iron_ore']
    initial=r['production']
    b=dict(type='iron_ore_mine',country='DE',region=p['region'],lon=6.25,lat=49.25)
    construction._apply_effects(st,b)
    assert r['production']==pytest.approx(initial+p['output'])
    construction._revert_effects(st,b)
    assert r['production']==pytest.approx(initial)

def test_generic_mine_and_quarry_use_selected_ore(client,game_module):
    new_game(client,'DE')
    st=game_module.game.require_state()
    mine=construction.preview(st,'DE','mine',6.25,49.25,resource='iron_ore')
    quarry=construction.preview(st,'DE','quarry',6.25,49.25,resource='iron_ore')
    assert mine['resource']=='iron_ore' and quarry['resource']=='iron_ore'
    assert quarry['efficiency']>mine['efficiency']>0
    response=submit_and_process(client, '/api/construction/start',json={
        'type':'quarry','resource':'iron_ore','lon':6.25,'lat':49.25,'region':quarry['region']
    })
    assert response.status_code==200 and response.json()['building']['resource']=='iron_ore'
    st=game_module.game.require_state()
    building=st['buildings'][-1]
    resources=st['countries']['DE']['resources']['iron_ore']
    initial=resources['production']
    construction._apply_effects(st,building)
    assert resources['production']==pytest.approx(initial+quarry['output'])
    construction._revert_effects(st,building)
    assert resources['production']==pytest.approx(initial)
    catalog=client.get('/api/construction/catalog').json()
    types={item['type'] for item in catalog['items']}
    assert {'mine','quarry'} <= types
    assert 'iron_ore_mine' not in types and 'copper_mine' not in types

def test_fleet_and_chat(client,game_module):
    new_game(client,'RU','world2027',rules={'sandbox':True})
    st=game_module.game.require_state()
    assert 40<=len(st['units'])<=60
    reply=fallback_diplomat_reply(st,dict(messages=[dict(role='player',text='привет')]),'BY')
    assert 'Привет' in reply['reply']
    assert 'fleet_RU_t80_1' in technology.tx('fleet_RU_t80_3')['requires']
    assert technology.tx('fleet_RU_t80_2')['requires']==['defense_1']
    for name,key in [('Т-80','t80'),('Т-90','t90')]:
        units_before=len(st['units'])
        o=production.create_order(st,'RU','tank',name)
        o['days_left']=1
        production.production_step(st)
        assert len(st['units'])==units_before
        assert o['model']==name and o['photo']==key
        assert st['production']['stock_by_model'][f'tank|{name}']==1
        assert _speed(st['units'][-1],st)>0
    for cc,variant in [('RU','empire'),('DE','union'),('CN','civic'),('US','crown')]:
        response=client.get(f'/api/flags/{cc}/{variant}.svg')
        assert response.status_code==200 and response.text.startswith('<svg')
    for cc,variant in [('RU','ru-cprf'),('RU','ru-ldpr'),('DE','party-social-democratic')]:
        response=client.get(f'/api/flags/{cc}/{variant}.svg')
        assert response.status_code==200 and response.text.startswith('<svg')

def test_supplemental_equipment_is_researched_not_deployed(client,game_module):
    from server.fleet import DATA,row_fields
    new_game(client,'DE','world2027')
    st=game_module.game.require_state()
    tech=technology.tx('fleet_DE_leo_5')
    assert tech['name']=='Leopard 2A8'
    assert tech['tier']==4 and 'defense_4' in tech['requires']
    assert tech['equipment']['year']==2023
    model=next(item for item in fleet.options(st,'DE','tank') if item['name']=='Leopard 2A8')
    assert model['requires']=='fleet_DE_leo_5' and not model['unlocked']
    assert all(item['name']!='Leopard 2A8' for unit in st['units'] for item in unit.get('composition',[]))
    ids=[(cc,kind,row_fields(row)['ident']) for cc,kinds in DATA.items()
         for kind,rows in kinds.items() for row in rows if row_fields(row)['ident']]
    assert len(ids)==len(set(ids))

def test_services_and_legacy(client,game_module):
    from server.validation import validate_state
    new_game(client,'DE')
    st=game_module.game.require_state()
    town=construction.local_effects('hospital','DE',13.405,52.52)
    far=construction.local_effects('hospital','DE',0,0)
    assert town['healthcare']>far['healthcare']
    del st['market']['gold']
    del st['countries']['DE']['resources']['gold']
    st=validate_state(st)
    assert 'gold' in st['countries']['DE']['resources']
    st['countries']['DE']['resources']['gold']['order']={'mode':'export','amount':-1}
    with pytest.raises(ValueError):
        validate_state(st)

def test_cancel_during_snapshot(client,game_module,monkeypatch):
    new_game(client,'DE')
    gm=game_module.game
    original=gm.storage.add_snapshot
    def interrupt(*args,**kwargs):
        gm.cancel_advance()
        return original(*args,**kwargs)
    monkeypatch.setattr(gm.storage,'add_snapshot',interrupt)
    gm.advance(5)
    assert gm.require_state()['day']==0

def test_old_capital_start(client,game_module):
    from server.validation import validate_state
    from server.lifecycle import capital_coords
    from server.world import world
    new_game(client,'RU')
    st=game_module.game.require_state()
    x,y=capital_coords(world,'RU')
    st.pop('army_version')
    st['units']=[dict(id=f'u-{i+1}',kind=k,lon=x+.35*i,lat=y+.18*i,country='RU',hp=100,status='ready',goal=None,name=k)
                 for i,k in enumerate(['infantry','tank','apc'])]
    st=validate_state(st)
    assert 40<=len(st['units'])<=60 and len({u['lon'] for u in st['units']})>=30
    assert sum(part['quantity'] for u in st['units'] for part in u.get('composition', [])
               if part['kind']=='tank')<=2600
    assert all(u.get('personnel', 0)>0 for u in st['units'])
    assert validate_state(st)['units']==st['units']
    bad_personnel=copy.deepcopy(st)
    bad_personnel['units'][0]['personnel']=1.5
    with pytest.raises(ValueError):
        validate_state(bad_personnel,repair=False)
    bad_formation=copy.deepcopy(st)
    bad_formation['units'][0]['formation_type']='unknown'
    with pytest.raises(ValueError):
        validate_state(bad_formation,repair=False)

def test_russia_starting_forces_prioritize_korea_and_limit_kaliningrad(client,game_module):
    new_game(client,'RU','world2027')
    units=game_module.game.require_state()['units']
    deployments={}
    for unit in units:
        neighbor=unit.get('border_country')
        if neighbor:
            deployments.setdefault(neighbor,[]).append(unit)
    assert 'KP' in deployments
    assert 'US' not in deployments
    assert len(deployments.get('PL',[]))<=2
    assert len(deployments.get('LT',[]))<=2
    assert all(unit['lon']>130.6 and unit['lon']<131 for unit in deployments['KP'])
