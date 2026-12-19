/* World simulation: countries, resources, diplomacy, events, news, save/load state helpers. */
const M=window.M, ST=window.MState;
const RESOURCES=['neft','gaz','ugol','zhelezo','stal','alyuminiy','med','litiy','nikel','redkozem','derevo','stroy','electro','prod','voda','electronika','poluprovod','mashiny','medtech','consumer'];
const CATEGORIES=['Промышленность','Энергетика','Общественные объекты','Транспорт','Добыча ресурсов'];
const BUILDING_DEFS={
 civil:{name:'Гражданский завод',cost:2.4,days:540,effect:{industry:2}},
 military:{name:'Военный завод',cost:3.8,days:900,effect:{capacity:2}},
 hospital:{name:'Больница',cost:.6,days:420,effect:{life:2}},
 school:{name:'Школа',cost:.4,days:300,effect:{education:1}},
 university:{name:'Университет',cost:1.2,days:730,effect:{research:1}},
 power:{name:'Электростанция',cost:2.8,days:730,effect:{power:100}},
 rail:{name:'Железная дорога',cost:1.1,days:400,effect:{transport:1}},
 port:{name:'Морской порт',cost:2.0,days:800,effect:{trade:1}},
 mine:{name:'Шахта',cost:1.4,days:500,effect:{resource:1}},
 farm:{name:'Сельхозпредприятие',cost:.9,days:365,effect:{food:1}},
 housing:{name:'Жилой район',cost:.7,days:360,effect:{housing:1}},
 road:{name:'Автомобильная дорога',cost:.5,days:300,effect:{transport:1}},
};
function freshCountry(cc,c={}){
  const pop=c.population||10_000_000;
  const gdp=c.gdp_bln_usd||100;
  return {
    id:cc,name:c.name_ru||cc,population:pop,gdp:gdp,gdpPerCapita:gdp*1e9/pop,
    growth:1.5,inflation:2.5,unemployment:6,debt:gdp*.4,
    budget:{tax:32,health:7,edu:5,def:2,social:20,infra:3},
    stability:70,approval:45,resources:Object.fromEntries(RESOURCES.map(r=>[r,0])),
    buildings:[],queues:[],tech:{energy:1,industry:1,transport:1,medicine:1,it:1},
    relations:{},treaties:[],government:c.government_ru||'Республика',
    election:null,parties:[],flags:{player:false}
  };
}
function ensureWorld(){
  const s=M.s;
  s.world??={countries:{},markets:{},date:'2026-01-01',events:[],news:[],trade:[]};
  const countries=ST.countries||{};
  // seed selected country and a limited set of major powers to keep state sane
  const seeds=[s.playerCountry||'DE','FR','US','CN','RU','GB','DE','JP','IN','BR','IT','CA','AU','TR','IR','KR','UA','PL'];
  for(const cc of seeds) if(!s.world.countries[cc]&&countries[cc]) s.world.countries[cc]=freshCountry(cc,countries[cc]);
  if(s.playerCountry && s.world.countries[s.playerCountry]) s.world.countries[s.playerCountry].flags.player=true;
  for(const r of RESOURCES) if(!s.world.markets[r]) s.world.markets[r]={price:100,supply:0,demand:0,trend:0};
  return s.world;
}
function snapshotCountry(cc){
  ensureWorld(); const c=ST.countries?.[cc]||{}; const w=s.world.countries[cc]||freshCountry(cc,c);
  return `${w.name}: население ${Math.round(w.population)}, ВВП ${w.gdp.toFixed(1)} млрд, рост ${w.growth.toFixed(2)}%, инфляция ${w.inflation.toFixed(2)}%, безработица ${w.unemployment.toFixed(1)}%, стабильность ${w.stability.toFixed(0)}, долг ${w.debt.toFixed(1)} млрд`;
}
function addNews(title,text,cat='world',importance=1,region=null){
  const s=M.s; ensureWorld();
  s.world.news.unshift({id:'n'+Date.now()+Math.random().toString(36).slice(2),date:M.dateAt(s.day),title,text,category:cat,importance,region});
  if(s.world.news.length>200)s.world.news.length=200;
}
function addEvent(ev){
  const s=M.s; ensureWorld();
  s.world.events.unshift({id:'e'+Date.now()+Math.random().toString(36).slice(2),day:s.day,applied:false,...ev});
}
const clamp=(v,a,b)=>Math.max(a,Math.min(b,v));
function simulateDaily(n=1){
  const s=M.s,w=ensureWorld();
  const active=Object.values(w.countries);
  for(let d=0;d<n;d++){
    for(const c of active){
      if(!c.population||c.population<1000)continue;
      const b=c.budget;
      const taxRate=b.tax/100;
      const revenue=c.gdp*taxRate*.32+b.health*.001*c.gdp+b.edu*.0005*c.gdp;
      const spend=c.gdp*(b.health+b.edu+b.def+b.social+b.infra)/100;
      const deficit=revenue-spend;
      c.debt=Math.max(0,c.debt-deficit/365);
      const eduEffect=Math.max(0,b.edu-4)*.02;
      const healthEffect=Math.max(0,b.health-6)*.03;
      c.growth=clamp(c.growth+(eduEffect-healthEffect*.1-deficit/Math.max(1,c.gdp)*2)/365,-8,12);
      c.gdp=Math.max(1,c.gdp*(1+c.growth/36500));
      c.inflation=clamp(c.inflation+(Math.abs(deficit)/Math.max(1,c.gdp)*3-2)*.01/365,0,40);
      c.population*=1+ (0.003 - 0.00001*c.gdpPerCapita/1000)/365;
      c.unemployment=clamp(c.unemployment-(eduEffect*.5)/365+Math.max(0,2-c.growth)*.001,0,30);
      c.stability=clamp(c.stability+(healthEffect*.1+eduEffect*.05-(c.unemployment-6)*.01)/365,5,99);
      c.approval=clamp(c.approval+(c.stability-c.approval)*.002/365,1,99);
    }
    // construction queues for player + AI
    for(const c of active){
      c.queues=c.queues.filter(q=>{
        if(s.day+d<q.end)return true;
        c.buildings.push({key:q.key,name:q.name,day:s.day+d});
        addNews(`${c.name}: завершено строительство ${q.name}`, `В регионе ${q.region||'—'} завершён проект «${q.name}».`, 'economy', 2, q.region);
        return false;
      });
    }
    // markets: simple supply/demand mean reversion
    for(const [r,m] of Object.entries(w.markets)){
      m.price=clamp(m.price*(1+(m.demand-m.supply)/10000/365)+ (100-m.price)*.0005,5,1000);
      m.trend=(m.price-100)/100;
    }
    // treaties expire
    for(const c of active){
      c.treaties=c.treaties.filter(t=>!t.expires||t.expires>s.day+d);
    }
  }
}
function startProject(key,region,cc){
  const def=BUILDING_DEFS[key]; if(!def)return {ok:false,error:'Неизвестный проект'};
  const s=M.s,w=ensureWorld();
  const c=w.countries[cc||s.playerCountry||'DE'];
  if(!c)return {ok:false,error:'Страна не инициализирована'};
  const price=def.cost;
  if((s.playerCountry===cc||!cc) && s.cash<price)return {ok:false,error:'Недостаточно средств: требуется '+price+' млрд'};
  if(cc===s.playerCountry||!cc) s.cash-=price;
  c.queues.push({key,name:def.name,region,start:s.day,end:s.day+def.days,cost:price});
  addNews(`${c.name}: начато строительство ${def.name}`, `Объявлен проект «${def.name}» в регионе ${region||'—'}. Срок — ${def.days} дней.`, 'economy', 1, region);
  return {ok:true,end:s.day+def.days};
}
function negotiate(cc,title,terms){
  const s=M.s,w=ensureWorld();
  const me=w.countries[s.playerCountry||'DE'],other=w.countries[cc];
  if(!me||!other)return {ok:false,error:'Страна не найдена'};
  const rel=me.relations[cc]||0;
  const accept=rel>-40 && Math.random()>.25;
  const t={id:'t'+Date.now(),title,parties:[me.id,other.id],signed:s.day,expires:s.day+5*365,terms:String(terms||''),status:accept?'active':'rejected'};
  if(accept){ me.treaties.push(t); other.treaties.push({...t}); me.relations[cc]=rel+8; other.relations[me.id]=(other.relations[me.id]||0)+8; }
  addNews(`${me.name} — ${other.name}: ${accept?'соглашение достигнуто':'переговоры не увенчались успехом'}`, title, 'diplomacy',2);
  return {ok:true,accepted:accept,treaty:t};
}

window.MWorld={RESOURCES,BUILDING_DEFS,CATEGORIES,freshCountry,ensureWorld,snapshotCountry,addNews,addEvent,simulateDaily,startProject,negotiate,clamp};
