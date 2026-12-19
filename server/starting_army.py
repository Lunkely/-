"""Scenario strength in deployed equipment, independent of production reserves."""
from .fleet import DATA, PORTS
from .lifecycle import next_id, capital_coords

# Gameplay estimates. Counts are spread over counters, not real deployments.
RU = dict(infantry=320000,tank=2600,apc=8600,artillery=3200,aircraft=1250,helicopter=950,ship=70)
WEIGHTS = dict(infantry=30,tank=16,apc=18,artillery=13,aircraft=10,helicopter=8,ship=5)
GENERIC = dict(infantry="Линейная пехота",tank="Танковая группа",apc="Бронетранспортёры",
               artillery="Артиллерия",aircraft="Тактическая авиация",helicopter="Вертолётная группа")

def deploy(state, world, reuse=()):
    cc = state['player']
    cs = state['countries'][cc]
    staff = int(cs.get('staff') or 0)
    models = {k:[(name,photo) for name,photo,req in rows if not req]
              for k,rows in DATA.get(cc,{}).items() if k in WEIGHTS}
    models = {k:v for k,v in models.items() if v}
    if not models and cc in DATA and not staff:
        return
    models.setdefault('infantry',[(GENERIC['infantry'],None)])
    if staff>=50000:
        for kind in ('artillery','apc','helicopter','aircraft'):
            models.setdefault(kind,[(GENERIC[kind],None)])
    tanks = sum(int(n.replace(',','')) for _,v in cs.get('tanks') or []
                if (n:=str(v).strip()).replace(',','').isdigit())
    if tanks: models.setdefault('tank',[(GENERIC['tank'],None)])
    scale = dict(infantry=.28,tank=.002,apc=.007,artillery=.0025,aircraft=.001,
                 helicopter=.0008,ship=.00008)
    totals = {k:max(len(v),round(staff*scale[k])) for k,v in models.items()}
    if tanks: totals['tank']=max(tanks,len(models['tank']))
    if cc=='RU': totals.update(RU)
    counts = {k:len(v) for k,v in models.items()}
    target = min(60,round(staff/24000))
    for u in reuse:
        k=u['kind']
        if k not in counts: return
        counts[k]=max(counts[k],sum(v['kind']==k for v in reuse))
    while sum(counts.values()) < target:
        eligible = [k for k in counts if counts[k]<totals[k]]
        if not eligible: break
        counts[max(eligible,key=lambda k: WEIGHTS[k]/(counts[k]+1))]+=1
    towns = [tuple(t[1:3]) for t in world.places_by_cc.get(cc,[])] or [capital_coords(world,cc)]
    # Spread across the country even where the largest cities form one cluster.
    pool = list(dict.fromkeys(towns[:max(100,4*sum(counts.values()))]))
    sites = [pool.pop(0)]
    while pool and len(sites)<sum(counts.values()):
        site=max(pool,key=lambda p:min(((p[0]-q[0]+180)%360-180)**2*.45+(p[1]-q[1])**2 for q in sites))
        sites.append(site)
        pool.remove(site)
    remaining=list(reuse)
    index=0
    for j in range(max(counts.values())):
        for kind,n in counts.items():
            if j>=n: continue
            name,photo=models[kind][j%len(models[kind])]
            x,y=sites[index%len(sites)]
            if kind=='ship':
                x,y=PORTS[cc]
                x+=j*.18
            else: index+=1
            qty,extra=divmod(totals[kind],n)
            old=next((u for u in remaining if u['kind']==kind),None)
            if old: remaining.remove(old)
            unit=old or dict(id=next_id(state,'u'),country=cc,hp=100,status='ready',goal=None)
            unit.update(kind=kind,name=name,photo=photo,model=name,lon=x,lat=y,quantity=qty+int(j<extra))
            if not old: state['units'].append(unit)
    state['army_version']=2

def repair_start(st):
    if st.get('army_version') or st.get('day')!=0 or st.get('scenario') not in ('world2024','world2026','world2027'):
        return
    from .world import world
    from .units import haversine_km
    cc=st['player']
    us=st['units']
    if cc not in world.countries or not us or any(u.get('goal') or u.get('country')!=cc or u.get('quantity') for u in us):
        return
    old=[('u-1','infantry'),('u-2','tank'),('u-3','apc')]
    if [(u['id'],u['kind']) for u in us]==old and all(not u.get('model') for u in us):
        x,y=capital_coords(world,cc)
        if all(haversine_km(x,y,u['lon'],u['lat'])<120 for u in us):
            deploy(st,world,us)
    elif all(u.get('model')==u.get('name') and u['id']==f'u-{i+1}' for i,u in enumerate(us)):
        # Rebuild only pristine day-zero national deployments from the previous version.
        towns=world.places_by_cc.get(cc,[])
        if not towns: return
        rows=[(k,name) for k,variants in DATA.get(cc,{}).items() for name,_,req in variants if not req]
        if not rows: return
        for i,u in enumerate(us):
            if (u['kind'],u['name'])!=rows[i%len(rows)]: return
            if u['kind']!='ship' and tuple(towns[i%len(towns)][1:3])!=(u['lon'],u['lat']): return
        deploy(st,world,us)
