import { el } from '../api.js';

const glyph = {all:'▦',energy:'⚡',industry:'⚙',transport:'⇄',medicine:'✚',it:'⌘',robotics:'⚙',agriculture:'⚘',communications:'◉',space:'✧',ecology:'♧',materials:'⬡',defense:'⛨'};
const types = {ship:'Флот',tank:'Танки',apc:'БМП и БТР',aircraft:'Самолёты',helicopter:'Вертолёты',infantry:'Пехота',
  missile:'Ракеты',drone:'Беспилотники',air_defense:'ПВО',launcher:'Мобильные пусковые',missile_silo:'Шахтные комплексы'};
const years = {'Т-72':1973,'Т-72Б':1985,'Т-72Б3':2012,'Т-72Б3М':2016,'Т-80':1976,'Т-80БВ':1985,'Т-80У':1985,'Т-80БВМ':2017,'Т-90':1992,'Т-90А':2004,'Т-90М':2020,'Leopard 1':1965,'Leopard 2':1979,'Leopard 2A4':1985,'Leopard 2A5':1995,'Leopard 2A6':2001,'Leopard 2A7':2014};
let group = '';
const positions = new Map();

function graph(width,height) {
  const canvas = el('div',{class:'rdGraph',style:{width:width+'px',height:height+'px'}});
  const svg = document.createElementNS('http://www.w3.org/2000/svg','svg');
  svg.setAttribute('width',width);
  svg.setAttribute('height',height);
  Object.assign(svg.style, {position:'absolute', inset:'0', width:'100%', height:'100%', pointerEvents:'none'});
  const marker = document.createElementNS(svg.namespaceURI, 'marker');
  const markerId = 'researchArrow' + Math.random().toString(36).slice(2);
  marker.setAttribute('id', markerId);
  marker.setAttribute('viewBox', '0 0 10 10');
  marker.setAttribute('refX', '9');
  marker.setAttribute('refY', '5');
  marker.setAttribute('markerWidth', '5');
  marker.setAttribute('markerHeight', '5');
  marker.setAttribute('orient', 'auto');
  const arrow = document.createElementNS(svg.namespaceURI, 'path');
  arrow.setAttribute('d', 'M0 0 L10 5 L0 10 Z');
  arrow.setAttribute('fill', '#7893a3');
  marker.append(arrow);
  svg.append(marker);
  canvas.append(svg);
  function connect(a,b,horizontal,done) {
    const path = document.createElementNS(svg.namespaceURI,'path');
    const y = (a.y+b.y)/2;
    const bend = Math.max(34, Math.abs(b.x - a.x) / 2);
    const route = horizontal
      ? ' C'+(a.x + bend)+' '+a.y+' '+(b.x - bend)+' '+b.y+' '+b.x+' '+b.y
      : ' C'+a.x+' '+y+' '+b.x+' '+y+' '+b.x+' '+b.y;
    path.setAttribute('d', 'M'+a.x+' '+a.y+route);
    path.setAttribute('stroke', done ? '#67cead' : '#516575');
    path.setAttribute('stroke-width', '2');
    path.setAttribute('fill','none');
    path.setAttribute('marker-end', 'url(#' + markerId + ')');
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
  view.addEventListener('pointerdown', event => {
    if (event.button !== 0 || event.target.closest('button')) return;
    const startX = event.clientX, startY = event.clientY;
    const left = view.scrollLeft, top = view.scrollTop;
    view.setPointerCapture(event.pointerId);
    const move = current => {
      view.scrollLeft = left + startX - current.clientX;
      view.scrollTop = top + startY - current.clientY;
    };
    const stop = () => {
      view.removeEventListener('pointermove', move);
      view.removeEventListener('lostpointercapture', stop);
    };
    view.addEventListener('pointermove', move);
    view.addEventListener('lostpointercapture', stop);
  });
  function tab(id,name,icon,kind='') {
    const active = branch===id && group===kind;
    tabs.append(el('button',{title:name,'aria-label':name,'aria-pressed':String(active),
      onclick:()=>{remember();group=kind;change(id)}},icon, ' '+name));
  }
  if (branch !== 'defense') {
    tab('all','Обзор',glyph.all);
    for (const br of d.branches) tab(br.id,br.name,glyph[br.id]);
  } else {
    for (const i of fleet) tab('defense',types[i.recipe]||i.name,'',i.recipe);
  }
  const item = fleet.find(i=>i.recipe===group);
  function card(canvas,p,t,model) {
    const status = t?.status || (model?.unlocked?'researched':'locked');
    const name = model?.name || t.name;
    const hint = model?.unlocked?'К производству':labels[status];
    const req = (t?.requires||[]).map(id=>tech.get(id)?.name||id);
    const btn = el('button',{class:'rdNode'+(t && selected===t.id?' rdSelected':''),
      title:[name,model?.description||t?.desc,model?.role,hint,...req].filter(Boolean).join(' · '),
      dataset:model?{fleetId:model.requires||model.name,status}:{techId:t.id,status},
      style:{left:p.x+'px',top:p.y+'px'},
      onclick:()=>{remember();if(model?.unlocked) import('./industry.js').then(m=>m.orderSetup(item,undefined,model.name));else if(t) pick(t.id)}},
      model ? el('img',{src:'photos/'+model.photo+'.jpg',alt:'',loading:'lazy'}) : el('i',{},glyph[t.branch]),
      el('span',{},el('strong',{},name),el('small',{},[model?.year||years[name],model?.role,hint,t&&!model?.unlocked?t.days+' дн.':''].filter(Boolean).join(' · '))));
    canvas.append(btn);
  }
  if (item && branch === 'defense' && item.recipe !== 'tank') {
    const models = item.variants.slice().sort((a,b) =>
      String(a.family || a.photo || '').localeCompare(String(b.family || b.photo || '')) ||
      Number(a.year || 0) - Number(b.year || 0));
    const nodes = models.map(model => ({model, t:tech.get(model.requires)}));
    const byId = new Map(nodes.filter(node => node.t).map(node => [node.t.id, node]));
    const columns = [];
    function place(node, visiting = new Set()) {
      if (node.col !== undefined) return node.col;
      if (visiting.has(node)) return 0;
      visiting.add(node);
      node.parents = [];
      for (const id of node.t?.requires || []) {
        if (!tech.has(id)) continue;
        if (!byId.has(id)) byId.set(id, {t:tech.get(id), prerequisite:true});
        node.parents.push(byId.get(id));
      }
      const col = node.prerequisite ? 0 : Math.max(-1, ...node.parents.map(parent => place(parent, visiting))) + 1;
      visiting.delete(node);
      node.col = col;
      (columns[col] ||= []).push(node);
      return col;
    }
    nodes.forEach(node => place(node));
    // Independent models in the same stage occupy short horizontal rows.
    let x = 16;
    const headings = [];
    let height = 0;
    for (const [index, column] of columns.entries()) {
      const across = Math.min(4, column.length);
      headings.push({x:x + across * 105, label:index ? 'Освоение · ' + index : 'Исходные технологии и модели'});
      column.forEach((node,i) => {
        node.x = x + 96 + (i % across) * 212;
        node.y = 82 + Math.floor(i / across) * 94;
        height = Math.max(height, node.y + 52);
      });
      x += across * 212 + 24;
    }
    const {canvas, connect} = graph(x, height);
    for (const h of headings) canvas.append(el('b',{style:{left:h.x+'px'}},h.label));
    for (const node of nodes) {
      for (const parent of node.parents || []) {
        connect({x:parent.x+93,y:parent.y},{x:node.x-93,y:node.y},true,
          parent.model?.unlocked || parent.t.status === 'researched');
      }
    }
    for (const column of columns) for (const node of column) card(canvas,node,node.t,node.model);
    view.append(canvas);
  } else if(item && branch==='defense') {
    const eras = [1980, 1990, 2000, 2010, 2015, 2020, 2025, 2030, 2035, 2040];
    const families = new Map();
    for (const model of item.variants) {
      const family = model.family || model.photo || model.name;
      if (!families.has(family)) families.set(family, []);
      families.get(family).push(model);
    }
    const points = [];
    let row = 0;
    for (const models of families.values()) {
      const occupied = new Map();
      for (const model of models) {
        const year = Number(model.year || years[model.name]);
        const col = Number.isFinite(year) && year > 0
          ? Math.max(0, eras.findLastIndex(era => era <= year) + 1) : 0;
        const offset = occupied.get(col) || 0;
        occupied.set(col, offset + 1);
        points.push({x: 118 + col * 260, y: 82 + (row + offset) * 102,
          col, model, t: tech.get(model.requires), family: models});
      }
      row += 1 + Math.max(1, ...occupied.values());
    }
    const lastColumn = Math.max(0, ...points.map(p => p.col));
    const {canvas, connect} = graph(236 + lastColumn * 260, 50 + Math.max(1, row) * 102);
    for (let col = 0; col <= lastColumn; col++) {
      canvas.append(el('b', {style: {left: (118 + col * 260) + 'px'}}, col ? eras[col - 1] + ' год' : 'Базовые'));
    }
    const projects = new Map(points.filter(p => p.model.requires).map(p => [p.model.requires, p]));
    for (const p of points) {
      if (!p.t) continue;
      const parents = (p.t.requires || []).map(id => projects.get(id)).filter(Boolean);
      if (!parents.length) {
        const base = points.find(other => other.family === p.family && !other.model.requires);
        if (base) parents.push(base);
      }
      for (const parent of parents) {
        if (parent.col === p.col) {
          const direction = Math.sign(p.y - parent.y);
          connect({...parent, y: parent.y + direction * 39}, {...p, y: p.y - direction * 39}, false, parent.model.unlocked);
        } else {
          const direction = Math.sign(p.col - parent.col);
          connect({...parent, x: parent.x + direction * 93}, {...p, x: p.x - direction * 93}, true, parent.model.unlocked);
        }
      }
    }
    for (const p of points) card(canvas, p, p.t, p.model);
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
