import { el } from '../api.js';

const glyph = {all:'▦',energy:'⚡',industry:'⚙',transport:'⇄',medicine:'✚',it:'⌘',robotics:'⚙',agriculture:'⚘',communications:'◉',space:'✧',ecology:'♧',materials:'⬡',defense:'⛨'};
const types = {ship:'Флот',tank:'Бронетехника',apc:'БМП и БТР',aircraft:'Самолёты',helicopter:'Вертолёты',infantry:'Пехота'};
const years = {'Т-72':1973,'Т-72Б':1985,'Т-72Б3':2012,'Т-72Б3М':2016,'Т-80':1976,'Т-80БВ':1985,'Т-80У':1985,'Т-80БВМ':2017,'Т-90':1992,'Т-90А':2004,'Т-90М':2020,'Leopard 1':1965,'Leopard 2':1979,'Leopard 2A4':1985,'Leopard 2A5':1995,'Leopard 2A6':2001,'Leopard 2A7':2014};
let group = '';
const positions = new Map();

function graph(width,height) {
  const canvas = el('div',{class:'rdGraph',style:{width:width+'px',height:height+'px'}});
  const svg = document.createElementNS('http://www.w3.org/2000/svg','svg');
  svg.setAttribute('width',width);
  svg.setAttribute('height',height);
  canvas.append(svg);
  function connect(a,b,horizontal,done) {
    const path = document.createElementNS(svg.namespaceURI,'path');
    const x = (a.x+b.x)/2, y = (a.y+b.y)/2;
    path.setAttribute('d', 'M'+a.x+' '+a.y+(horizontal ? ' H'+x+' V'+b.y+' H'+b.x : ' V'+y+' H'+b.x+' V'+b.y));
    path.setAttribute('stroke', done ? '#67cead' : '#516575');
    path.setAttribute('stroke-width', '2');
    path.setAttribute('fill','none');
    svg.append(path);
  }
  return {canvas,connect};
}

export function researchTree(d,items,branch,selected,labels,change,pick) {
  const tech = new Map(d.technologies.map(t=>[t.id,t]));
  const fleet = items.filter(i=>i.variants?.length);
  if(!fleet.some(it=>it.recipe===group))group='';
  const tabs = el('div',{class:'rdTabs',id:'techBranch'});
  const view = el('div',{class:'rdView'});
  const key = branch+'/'+group;
  const root = el('div',{class:'rdRoot'},tabs,view);
  const remember = ()=>positions.set(key,[view.scrollLeft,view.scrollTop]);
  view.onscroll = remember;
  function tab(id,name,icon,kind='') {
    const active = branch===id && group===kind;
    tabs.append(el('button',{title:name,'aria-label':name,'aria-pressed':String(active),
      onclick:()=>{remember();group=kind;change(id)}},icon, ' '+name));
  }
  tab('all','Обзор',glyph.all);
  for(const br of d.branches) tab(br.id,br.name,glyph[br.id]);
  if(branch==='defense') for(const i of fleet) tab('defense',types[i.recipe]||i.name,'',i.recipe);
  const item = fleet.find(i=>i.recipe===group);
  function card(canvas,p,t,model) {
    const status = t?.status || (model?.unlocked?'researched':'locked');
    const name = model?.name || t.name;
    const hint = model?.unlocked?'К производству':labels[status];
    const req = (t?.requires||[]).map(id=>tech.get(id)?.name||id);
    const btn = el('button',{class:'rdNode'+(t && selected===t.id?' rdSelected':''),
      title:[name,hint,...req].join(' · '),
      dataset:model?{fleetId:model.requires||model.name,status}:{techId:t.id,status},
      style:{left:p.x+'px',top:p.y+'px'},
      onclick:()=>{remember();if(model?.unlocked) import('./industry.js').then(m=>m.orderSetup(item,undefined,model.name));else if(t) pick(t.id)}},
      model ? el('img',{src:'photos/'+model.photo+'.jpg',alt:'',loading:'lazy'}) : el('i',{},glyph[t.branch]),
      el('span',{},el('strong',{},name),el('small',{},[years[name],hint,t&&!model?.unlocked?t.days+' дн.':''].filter(Boolean).join(' · '))));
    canvas.append(btn);
  }
  if(item && branch==='defense') {
    const rows=[], nodes=new Map();
    let depth=0;
    for(const model of item.variants) {
      const t=tech.get(model.requires);
      const base=item.recipe==='ship'?'naval':model.photo;
      const parent=t ? (nodes.get(t.requires?.[0]) || nodes.get('base/'+base)) : null;
      const col=parent?parent.col+1:0;
      let row=parent?parent.row:rows.length;
      if(rows[row]?.[col]) row=rows.length;
      const p={x:110+col*244,y:85+row*100,col,row,model,parent,t};
      (rows[row]??=[])[col]=p;
      nodes.set(model.requires||'base/'+base,p);
      depth=Math.max(depth,col);
    }
    const {canvas,connect}=graph(220+depth*244,rows.length*100+44);
    for(let i=0;i<=depth;i++) canvas.append(el('b',{style:{left:110+i*244+'px'}},i?'Этап '+i:'Базовые модели'));
    for(const p of rows.flat()) {
      if(p.parent) connect(p.parent,p,true,p.parent.model.unlocked);
      card(canvas,p,p.t,p.model);
    }
    view.append(canvas);
  } else {
    for(const br of d.branches.filter(b=>branch==='all'||b.id===branch)) {
      const list=d.technologies.filter(t=>t.branch===br.id&&!t.id.startsWith('fleet_'));
      const {canvas,connect}=graph(408,462);
      const points=new Map();
      canvas.append(el('b',{style:{left:'204px'}},br.name));
      for(const t of list) {
        const x=t.id.endsWith('_alt')?304:t.tier>=3?104:204;
        points.set(t.id,{x,y:80+(t.tier-1)*110});
      }
      for(const t of list) {
        const p=points.get(t.id);
        for(const id of t.requires||[]) if(points.has(id)) connect(points.get(id),p,false,['licensed','researched'].includes(tech.get(id).status));
        card(canvas,p,t);
      }
      view.append(canvas);
    }
  }
  const [x,y]=positions.get(key)||[0,0];
  requestAnimationFrame(()=>{view.scrollTo(x,y);const active=tabs.querySelector('[aria-pressed=true]');if(active) tabs.scrollLeft=active.offsetLeft-tabs.clientWidth/2});
  return root;
}
export function resetGroup(kind=''){group=kind}
