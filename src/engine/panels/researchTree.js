import { el } from '../api.js';

import {scienceIcon} from './science.js';
import {icon,techIcon} from '../icons.js';
const types = {artillery:'Артиллерия',ship:'Флот',tank:'Танки',apc:'БМП и БТР',aircraft:'Самолёты',helicopter:'Вертолёты',infantry:'Пехота',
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
  view.addEventListener('scroll',remember);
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
    for (const br of d.branches) tab(br.id,br.name,icon(br.id));
  } else {
    for (const i of fleet) tab('defense',types[i.recipe]||i.name,icon(i.recipe),i.recipe);
  }
  if(branch !== 'defense') {
    const jump = el('select',{'aria-label':'Перейти к направлению'},el('option',{value:''},'Базовые исследования'));
    for(const track of new Set(d.technologies.filter(t=>t.branch===branch && t.track).map(t=>t.track))) {
      jump.append(el('option',{value:track},track));
    }
    jump.onchange=()=>{
      search.value='';
      filter();
      const matches = d.technologies.filter(t=>t.branch===branch && (t.track||'')===jump.value);
      const next = matches.find(t=>t.status==='available') || matches[0];
      if(next) pick(next.id);
    };
    const search = el('input',{type:'search',placeholder:'Поиск среди гражданских технологий', 'aria-label':'Найти технологию'});
    const results = el('div',{class:'rdMatches'});
    const civil = d.technologies.filter(t=>t.branch!=='defense' && !t.id.startsWith('fleet_'));

    const filter = () => {
      const query = search.value.trim().toLowerCase().replaceAll('ё','е');
      results.replaceChildren();
      const show = query.length>0;
      view.hidden=show;
      if(!show) return;
      for(const t of civil) {
        if(!(t.name+' '+t.branch_name+' '+(t.track||'')).toLowerCase().replaceAll('ё','е').includes(query))continue;
        results.append(el('button',{onclick:()=>pick(t.id,t.branch)},
          scienceIcon(t),el('strong',{},t.name),el('small',{},[t.branch_name,t.track,labels[t.status]].filter(Boolean).join(' · '))));
      }
      if(!results.childElementCount)results.append(el('small',{},'Нет подходящих проектов'));
    };
    search.oninput=filter;

    root.insertBefore(el('div',{class:'rdSearch'},search,jump),view);
    root.insertBefore(results,view);
  }
  const item = fleet.find(i=>i.recipe===group);
  function card(canvas,p,t,model) {
    const prerequisite = model?.unlocked && item?.missing_requires?.[0];
    const status = prerequisite?'locked':t?.status || (model?.unlocked?'researched':'locked');
    const name = model?.name || t.name;
    const hint = prerequisite?'Нужна технология':model?.unlocked?'К производству':labels[status];
    const req = (t?.requires||[]).map(id=>tech.get(id)?.name||id);
    const btn = el('button',{class:'rdNode'+(t && selected===t.id?' rdSelected':''),
      title:[name,model?.description||t?.desc,model?.role,hint,...req].filter(Boolean).join(' · '),
      dataset:model?{fleetId:model.requires||model.name,status}:{techId:t.id,status},
      style:{left:p.x+'px',top:p.y+'px'},
      onclick:()=>{remember();if(prerequisite)return pick(prerequisite);if(model?.unlocked) import('./industry.js').then(m=>m.orderSetup(item,undefined,model.name));else if(t) pick(t.id)}},
      model ? !model.photo ? icon(item.recipe) : el('img',{src:window.equipmentPhotoUrl(model.photo),alt:'',loading:'lazy'}) : branch==='defense' ? techIcon(t) : scienceIcon(t),
      el('span',{},el('strong',{},name),el('small',{},[hint,model?.fictional?'Проект':model?.year||years[name],t&&!model?.unlocked?t.days+' дн.':''].filter(Boolean).join(' · '))));
    canvas.append(btn);
    return btn;
  }
  if(item && branch==='defense') {
    const eras = [1980, 1990, 2000, 2010, 2015, 2020, 2025, 2030, 2035, 2040];
    const families = new Map();
    for (const model of item.variants) {
      const family = model.family || model.family_photo || model.photo || model.name;
      if (!families.has(family)) families.set(family, []);
      families.get(family).push(model);
    }
    const lines=[...families.values()];
    // Show families with real progressions before the standalone models.
    if(item.recipe!=='tank'){
      const depth=line=>new Set(line.map(m=>m.year||years[m.name]||0)).size;
      lines.sort((a,b)=>depth(b)-depth(a));
    }
    const points = [];
    const byProject = new Map();
    for (const models of lines) {
      for (const model of models) {
        const node = {model, t:tech.get(model.requires), family:models};
        points.push(node);
        if (model.requires) byProject.set(model.requires, node);
      }
    }
    function stage(node, visiting = new Set()) {
      if (node.stage !== undefined) return node.stage;
      if (visiting.has(node)) return 0;
      visiting.add(node);
      const year = Number(node.model.year || years[node.model.name]);
      const era = year ? eras.findLastIndex(start => start <= year) + 1 : 0;
      const parents = (node.t?.requires || []).map(id => byProject.get(id)).filter(Boolean);
      const previous = parents.map(parent => stage(parent, visiting) + 1);
      visiting.delete(node);
      node.stage = Math.max(era, ...previous);
      return node.stage;
    }
    const stages = [...new Set(points.map(node => stage(node)))].sort((a,b) => a-b);
    // Direct prerequisites get their own lane, including isolated national models.
    for(const p of points){
      if(!p.t || p.family.some(m=>!m.requires) || p.t.requires.some(id=>byProject.has(id)))continue;
      p.root=p.t.requires.map(id=>tech.get(id)).find(Boolean);
    }
    const shift=points.some(p=>p.root) ? 1 : 0;
    let row = 0;
    for (const models of lines) {
      const occupied = new Map();
      for (const node of points.filter(point => point.family === models)) {
        node.col = stages.indexOf(node.stage)+shift;
        const offset = occupied.get(node.col) || 0;
        occupied.set(node.col, offset + 1);
        node.x = 114 + node.col * 238;
        node.y = 86 + (row + offset) * 96;
      }
      row += Math.max(1, ...occupied.values());
    }
    const {canvas, connect} = graph(228 + (stages.length+shift - 1) * 238, 55 + row * 96);
    canvas.classList.add('modelTree');
    if(shift)canvas.append(el('b',{style:{left:'114px'}},'Подготовка'));
    stages.forEach((stage, i) => {
      const col=i+shift;
      const dated = points.some(p => p.col === col && (p.model.year || years[p.model.name]));
      const label = !stage ? (points.some(p => p.col === col && !p.model.unlocked && !p.model.year && !years[p.model.name]) ? 'Модели' : 'Базовые модели') : dated && eras[stage-1] ? eras[stage-1] + ' год' : 'Этап ' + stage;
      canvas.append(el('b', {style:{left:114 + col * 238 + 'px'}}, label));
    });

    const roots=new Map();
    for(const p of points){
      if(!p.root)continue;
      if(points.some(q=>q.root && q.y===p.y && q.x<p.x))continue;
      const key=p.root.id;
      const spot=roots.get(key);
      if(!spot || p.y-spot.last>96 || p.col!==1){
        const pos={x:114,y:p.y,last:p.y};
        roots.set(key,pos);
        const label=p.root.branch==='defense'?'Базовые технологии · '+p.root.tier:p.root.name;
        card(canvas,pos,{...p.root,name:label},null);
      }
      const from=roots.get(key);
      from.last=p.y;
      const start={x:from.x+94,y:from.y};
      const end={x:p.x-94,y:p.y};
      const known=['researched','licensed'].includes(p.root.status);
      connect(start,end,true,known);
    }
    for (const p of points) {
      if (!p.t) continue;
      const parents = (p.t.requires || []).map(id => byProject.get(id)).filter(Boolean);
      if (!parents.length) {
        const base = points.find(other => other.family === p.family && !other.model.requires);
        if (base) parents.push(base);
      }
      for (const parent of parents) {
        // Route long dependencies through the open space between rows and columns.
        const from = {x:parent.x+94, y:parent.y};
        const end = {x:p.x-94, y:p.y};
        if(p.col===parent.col+1) connect(from,end,true,parent.model.unlocked);
        else {
          const lane=parent.y+48;
          const path=document.createElementNS('http://www.w3.org/2000/svg','path');
          path.setAttribute('d',`M${from.x} ${from.y}h20 V${lane} H${end.x-20} V${end.y} H${end.x}`);
          path.setAttribute('fill','none');
          path.setAttribute('stroke',parent.model.unlocked?'#67cead':'#7893a3');
          path.setAttribute('stroke-width',1.7);
          path.setAttribute('stroke-linejoin','round');
          path.setAttribute('marker-end','url(#'+canvas.querySelector('marker').id+')');
          canvas.querySelector('svg').append(path);
        }
      }
    }
    for (const p of points) card(canvas, p, p.t, p.model);
    view.append(canvas);
  } else {
    for(const br of d.branches.filter(b=>branch==='all'||b.id===branch)) {
      const list=d.technologies.filter(t=>t.branch===br.id&&!t.id.startsWith('fleet_'));
      const core=list.filter(t=>!t.track);
      const tracks=[...new Set(list.filter(t=>t.track).map(t=>t.track))];
      if(branch!=='all' && tracks.length){
        // One coordinate space for the connectors and the responsive card grid.
        const rows=tracks.length+2, width=1000, height=rows*60;
        const {canvas,connect}=graph(width,height);
        canvas.classList.add('civilGraph');
        const svg=canvas.querySelector('svg');
        svg.setAttribute('viewBox','0 0 '+width+' '+height);
        svg.setAttribute('preserveAspectRatio','none');
        canvas.style.cssText='width:100%;height:100%;--rows:'+rows;
        const points=new Map();
        for(const t of list){
          const col=(t.stage||t.tier)-1;
          const row=t.track ? tracks.indexOf(t.track)+2 : Number(t.id.endsWith('_alt'));
          points.set(t.id,{x:100+col*200,y:30+row*60});
        }
        for(const t of list){
          const p=points.get(t.id);
          for(const id of t.requires || []){
            const a=points.get(id);
            if(!a || tech.get(id).track!==t.track)continue;
            connect({...a,x:a.x+90},{...p,x:p.x-90},true,['licensed','researched'].includes(tech.get(id).status));
          }
          const btn=card(canvas,p,t);
          btn.style.left=p.x/width*100+'%';
          btn.style.top=p.y/height*100+'%';
          btn.title += ' · '+t.days+' дн.';
        }
        view.append(canvas);
        continue;
      }
      const {canvas,connect}=graph(408,tracks.length?525:462);
      if(tracks.length)canvas.append(el('button',{class:'rdExplore',onclick:()=>change(br.id)},
        tracks.length+' направлений · '+list.length+' проектов  →'));
      const points=new Map();
      canvas.append(el('b',{style:{left:'204px'}},br.name));
      for(const t of core) {
        const x=t.id.endsWith('_alt')?304:t.tier>=3?104:204;
        points.set(t.id,{x,y:80+(t.tier-1)*110});
      }
      for(const t of core) {
        const p=points.get(t.id);
        for(const id of t.requires||[]) if(points.has(id)) connect(points.get(id),p,false,['licensed','researched'].includes(tech.get(id).status));
        card(canvas,p,t);
      }
      view.append(canvas);
    }
  }
  const [x,y]=positions.get(key)||[0,0];
  requestAnimationFrame(()=>{view.scrollTo(x,y);
    const target=view.querySelector('.rdSelected[data-tech-id]');
    if(target) {
      const node=target.getBoundingClientRect(), area=view.getBoundingClientRect();
      if(node.left<area.left||node.right>area.right)view.scrollLeft+=node.left-area.left+(node.width-area.width)/2;
      if(node.top<area.top||node.bottom>area.bottom)view.scrollTop+=node.top-area.top+(node.height-area.height)/2;
    }
    const active=tabs.querySelector('[aria-pressed=true]');if(active) tabs.scrollLeft=active.offsetLeft-tabs.clientWidth/2});
  return root;
}
export function resetGroup(kind=''){group=kind}
