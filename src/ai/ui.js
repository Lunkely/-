/* AI panels: diplomacy chat, advisor, free actions. Works with existing panel() shell. */
const M=window.M, ST=window.MState, AI=window.MAI;
const $=(s,r=document)=>r.querySelector(s);
const box=()=>$('section');
function h2(title){ return '<h2>'+title+'<button id="close" style="float:right;padding:0 7px" onclick="panel(-1)">×</button></h2>'; }
function btn(t,a){ return '<button onclick="'+a+'">'+t+'</button>'; }
function isAI(){ return !!(ST?.ollama?.ok); }
function countryCtx(cc){
  const c=ST.countries?.[cc]||{};
  const s=M.s;
  const d=Object.values(M.dat).find(v=>v.name===cc||v.name===(c.name_ru||''))||{};
  const snap=[
    `Население: ${c.population||d.pop?.[0]||'нет данных'}`,
    `ВВП, млрд $: ${c.gdp_bln_usd||d.gdp?.[0]||'нет данных'}`,
    `Форма правления: ${c.government_ru||'нет данных'}`,
    `Дата в игре: ${M.dateAt(s.day)}`,
    `Отношение к игроку: ${(s.relations&&s.relations[cc])||'нейтральное'}`,
    `Соглашения: ${(s.treaties||[]).filter(t=>t.parties&&t.parties.includes(cc)).map(t=>t.title).join(', ')||'нет'}`,
  ].join('\n');
  return { countryName:c.name_ru||cc, snapshot:snap };
}
function memoryLines(cc){
  const key=`diplomacy:${cc}`;
  return ((M.s.aiMemory&&M.s.aiMemory[key])||[]).slice(-12).map(x=>x.text||x);
}
function remember(cc, role, text){
  M.s.aiMemory=M.s.aiMemory||{};
  const arr=(M.s.aiMemory['diplomacy:'+cc]??=[]);
  arr.push({role,text,day:M.s.day,t:Date.now()}); if(arr.length>60)arr.shift();
}
function roomsKey(ids){ return ids.slice().sort().join('-'); }

function chatView(){
  const s=M.s;
  s.aiRooms??={};
  const group=M.group||[0];
  const names=group.map(j=>(M.teams||[])[j]||('Страна '+j));
  const key=roomsKey(names);
  const log=s.aiRooms[key]??(s.aiRooms[key]=[]);
  const b=box();
  b.innerHTML=h2('Дипломатические чаты')+
    `<details style="margin-bottom:8px"><summary style="cursor:pointer;color:#ade3da">Участники: ${names.join(' · ')} ⌄</summary>
      <div id="people">${(M.teams||[]).map((a,i)=>`<button class="${group.includes(i)?'on':''}" onclick="window.M.selectPartner(${i});window.MAIChat.chatView()">${a}</button>`).join('')}</div></details>
      <div id="aiThread" style="overflow:auto;min-height:90px;height:clamp(110px,28vh,320px);display:flex;flex-direction:column;gap:7px;padding-right:5px"></div>
      <div id="compose"><textarea id="aiMsg" placeholder="Дипломатическое послание…"></textarea><button class="blue" id="aiSend" title="Отправить">↑</button></div>
      <div class="row" style="display:flex;gap:6px"><button id="aiQuickTrade">Предложить поставки</button><button id="aiQuickAlliance">Предложить союз</button><button id="aiQuickConf">Конференция</button></div>
      <small>${isAI()?'ИИ подключён. Ответы генерируются локальной моделью.':'ИИ недоступен: ответы будут шаблонными (fallback).'}</small>`;
  const thread=$('#aiThread');
  for(const m of log){
    const d=document.createElement('div'); d.className='msg'+(m.mine?' mine':'');
    const u=document.createElement('small'); u.textContent=(m.who||'')+' · '+(m.date||''); d.append(u,document.createTextNode(m.text||'')); thread.append(d);
  }
  thread.scrollTop=thread.scrollHeight;
  const send=async()=>{
    const txt=$('#aiMsg').value.trim(); if(!txt)return;
    $('#aiMsg').value='';
    log.push({who:'Вы ('+(s.playerCountryName||'Германия')+')',text:txt,date:M.dateAt(s.day),mine:true});
    chatView();
    // generate reply from each relevant state, but not every one in group chat
    const responders=group.length===1?[group[0]]:[group[Math.floor(Math.random()*group.length)]];
    for(const j of responders){
      const cname=names[group.indexOf(j)]||(M.teams||[])[j];
      const cc=Object.keys(ST.countries||{}).find(k=>(ST.countries[k].name_ru||ST.countries[k].name_en)===cname)||cname;
      const ctx={...countryCtx(cc), prompt:txt, history:log.map(m=>({role:m.mine?'user':'assistant',text:m.text})).slice(-8), memory:memoryLines(cc)};
      const outEl=$('#aiTyping');
      const reply=await AI.generate('diplomacy',ctx,{priority:'diplomacy',onChunk:(ch,all)=>{ if(outEl){outEl.textContent=all+' ▌';$('#aiThread').scrollTop=$('#aiThread').scrollHeight;} }});
      log.push({who:cname,text:reply,date:M.dateAt(s.day),mine:false});
      remember(cc,'assistant',reply); remember(cc,'user',txt);
      chatView();
    }
  };
  $('#aiSend').onclick=send;
  $('#aiMsg').onkeydown=e=>{ if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();send();} };
  $('#aiQuickTrade').onclick=()=>{ $('#aiMsg').value='Предлагаем соглашение о поставках электроэнергии ивзаимно  выгодной торговле на 5 лет. Уточните условия.'; $('#aiMsg').focus(); };
  $('#aiQuickAlliance').onclick=()=>{ $('#aiMsg').value='Предлагаем укрепить сотрудничество и обсудить совместные инфраструктурные проекты.'; $('#aiMsg').focus(); };
  $('#aiQuickConf').onclick=()=>{ $('#aiMsg').value='Предлагаем созвать международную конференцию по экономическому сотрудничеству.'; $('#aiMsg').focus(); };
  const typ=document.createElement('small'); typ.id='aiTyping'; typ.style.color='#8fd4c8'; b.append(typ);
}

function snapshotPlayer(){
  const s=M.s,p=s.policy||{};
  return [
    `Страна игрока: ${s.playerCountryName||s.playerCountry||'Германия'}`,
    `Дата: ${M.dateAt(s.day)}`,
    `Казна, млрд: ${s.cash}`, `ВВП, млрд: ${p.gdp}`,
    `Стабильность: ${p.stability}`, `Поддержка правительства: ${p.vote}`,
    `Строящиеся объекты: ${(s.sites||[]).filter(o=>o.end).length}`,
    `Подразделений: ${(s.forces||[]).length}`,
    `Последние новости: ${(s.news||[]).slice(0,3).join(' | ')}`
  ].join('\n');
}
function advisorPanel(){
  const s=M.s; s.advisorChat??=[];
  box().innerHTML=h2('Советник')+`
    <div id="advThread" style="overflow:auto;min-height:80px;height:clamp(100px,28vh,300px);display:flex;flex-direction:column;gap:7px"></div>
    <div id="compose"><textarea id="advMsg" placeholder="Спросите советника…"></textarea><button class="blue" id="advSend">↑</button></div>
    <small>Переписка с советником полностью отделена от симуляции мира. Другие государства не видят её.</small>`;
  box().querySelector('small').textContent='Переписка с советником полностью отделена от симуляции мира. Другие государства не видят её. Чтобы применить совет — используйте панель действий.';
  const th=$('#advThread');
  for(const m of s.advisorChat){
    const d=document.createElement('div');d.className='msg'+(m.mine?' mine':'');d.textContent=m.text;th.append(d);
  }
  th.scrollTop=th.scrollHeight;
  const ask=async()=>{
    const txt=$('#advMsg').value.trim();if(!txt)return;
    $('#advMsg').value='';
    s.advisorChat.push({mine:true,text:txt,day:s.day}); advisorPanel();
    const ctx={prompt:txt,snapshot:snapshotPlayer(),history:s.advisorChat.slice(-10).map(m=>({role:m.mine?'user':'assistant',text:m.text}))};
    const reply=await AI.generate('advisor',ctx,{priority:'dialog',onChunk:(ch,all)=>{const p=$('#advTyping');if(p){p.textContent=all+' ▌';$('#advThread').scrollTop=$('#advThread').scrollHeight;}}});
    s.advisorChat.push({mine:false,text:reply,day:s.day}); advisorPanel();
  };
  $('#advSend').onclick=ask;
  $('#advMsg').onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();ask();}};
  const p=document.createElement('small');p.id='advTyping';p.style.color='#8fd4c8';box().append(p);
  box().append(Object.assign(document.createElement('button'),{textContent:'⚡ Перенести идею в действия',onclick:()=>{const last=[...s.advisorChat].reverse().find(m=>!m.mine);$('#actionText').value=last?last.text:'';actionsPanel();}}));
}

const OBJECT_ALIASES={
  'больница':'hospital','больницы':'hospital','поликлиника':'hospital','школа':'school','университет':'university','научный центр':'university',
  'завод':'civil','гражданский завод':'civil','военный завод':'military','электростанция':'power','тепловая электростанция':'power',
  'железная дорога':'rail','морской порт':'port','шахта':'mine','карьер':'mine','сельхозпредприятие':'farm','жилой район':'housing',
  'автомобильная дорога':'road','автомагистраль':'road','электронный завод':'civil','металлургический завод':'civil'
};
const BUDGET_ALIASES={education:'edu','образование':'edu','обучение':'edu',health:'health','здравоохранение':'health','медицина':'health',defense:'def','оборона':'def',social:'social','социальные':'social',taxes:'tax','налог':'tax','инфраструктура':'infra','инфраструктура':'infra'};
const KNOWN_OBJECTS=['Гражданский завод','Военный завод','Автомобильный завод','Электронный завод','Металлургический завод','Химическое предприятие','Нефтеперерабатывающий завод','Текстильная фабрика','Пищевое предприятие','Судостроительная верфь','Полупроводники','Тепловая электростанция','Газовая электростанция','Гидроэлектростанция','Атомная электростанция','Солнечная электростанция','Ветряная электростанция','Электросети','Больница','Поликлиника','Школа','Университет','Научный центр','Жилой район','Офисный центр','Административное здание','Автомобильная дорога','Автомагистраль','Железная дорога','Мост','Тоннель','Вокзал','Аэропорт','Морской порт','Логистический центр','Шахта','Карьер','Нефтяная скважина','Газовая скважина','Лесозаготовка','Сельскохозяйственное предприятие'];
function knownRegions(){ return (M.zones||[]).filter(z=>z.cc===(M.s.playerCountry||'DE')).map(z=>z.name).slice(0,60); }
function applyPlan(plan, text){
  const s=M.s; let done=0, errors=[];
  const regions=knownRegions();
  for(const a of (plan.actions||[])){
    try{
      if(a.type==='build'){
        const raw=String(a.object||a.name||'').toLowerCase().trim();
        const key=Object.keys(OBJECT_ALIASES).sort((x,y)=>y.length-x.length).find(k=>raw.includes(k));
        if(!key){ errors.push('Неизвестный объект: '+(a.object||'')); continue; }
        const count=Math.max(1,Math.min(10,Number(a.amount)||1));
        for(let i=0;i<count;i++){
          const r=MWorld.startProject(OBJECT_ALIASES[key], a.region||'Административный центр');
          if(!r.ok){ errors.push(r.error); break; }
          done++;
        }
      } else if(a.type==='budget'){
        const p=s.policy||{};
        const raw=String(a.object||a.target||'').toLowerCase();
        const key=Object.keys(BUDGET_ALIASES).sort((x,y)=>y.length-x.length).find(k=>raw.includes(k));
        const amount=Number(a.amount);
        if(!key||!Number.isFinite(amount)){ errors.push('Не удалось понять бюджетное распоряжение: '+(a.object||a.target||'')); continue; }
        p[BUDGET_ALIASES[key]]=Math.max(0,Math.min(100,p[BUDGET_ALIASES[key]]+amount));
        M.logEvent(`Приказ: изменение бюджета ${BUDGET_ALIASES[key]} на ${amount} п.п.`); done++;
      } else if(a.type==='produce'){
        const k=window.catalog&&Object.keys(window.catalog).find(k=>window.catalog[k][0].toLowerCase().includes((a.object||'').toLowerCase()));
        if(!k){ errors.push('Неизвестная продукция: '+(a.object||'')); continue; }
        const d=Math.max(30,Number(a.amount)||1)*30;
        s.lines.push({k,end:s.day+d,x:10.4,y:51.5}); M.logEvent('Приказ: заказ на производство · '+window.catalog[k][0]); done++;
      } else if(a.type==='diplomacy'){
        const cc=Object.keys(ST.countries||{}).find(c=>(ST.countries[c].name_ru||'').includes(a.country||a.object||'')||c===(a.country||''));
        if(!cc){ errors.push('Страна не найдена'); continue; }
        s.treaties=s.treaties||[];
        s.treaties.push({id:'t'+Date.now(),title:a.title||'Соглашение',parties:[s.playerCountry||'DE',cc],signed:s.day,expires:s.day+Math.max(30,Number(a.years||5)*365),status:'active',terms:String(a.reason||'')});
        M.logEvent('Приказ: направлено предложение о соглашении · '+cc); done++;
      } else errors.push('Неизвестный тип действия: '+(a.type||''));
    }catch(e){ errors.push('Ошибка: '+e.message); }
  }
  if(done){ M.refresh(); }
  return {done,errors};
}

function actionsPanel(){
  const s=M.s; s.actionDrafts??=[];
  box().innerHTML=h2('Свободные действия')+`
    <textarea id="actionText" placeholder="Например: Постройте три больницы в Баварии и увеличьте расходы на образование" style="min-height:110px"></textarea>
    <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:8px">
      <button id="actHelp">Улучшить формулировку</button><button id="actExplain">Объяснить последствия</button><button id="actEstimate">Оценка стоимости</button><button id="actSplit">Разделить</button>
    </div>
    <div style="display:flex;gap:6px;margin-top:8px"><button id="actSend" class="blue">Выполнить</button><button id="actDraft">В черновик</button><button id="actCancel">Отмена</button><button id="actBuild">Проекты строительства</button></div>
    <div id="actResult" style="margin-top:10px"></div>
    <small>Приказы разбираются локальной моделью, затем проверяются игровым движком. Никакой произвольный код/команды недопустимы. ${isAI()?'Модель подключена.':'Модель недоступна — используйте ручные действия через интерфейс.'}</small>`;
  box().querySelector('small').textContent='Приказы разбираются локальной моделью, затем проверяются игровым движком. Никакой произвольный код или команды ОС недопустимы. '+(isAI()?'Модель подключена.':'Модель недоступна — используйте ручные действия через интерфейс.');
  const send=async()=>{
    const text=$('#actionText').value.trim(); if(!text)return;
    $('#actResult').textContent='Разбираем приказ…';
    const ctx={prompt:text,snapshot:snapshotPlayer(),memory:['Доступные объекты: '+KNOWN_OBJECTS.slice(0,10).join(', ')+' …','Регионы игрока: '+knownRegions().slice(0,8).join(', ')]};
    const raw=await AI.generate('actions',ctx,{priority:'action'});
    const plan=AI.extractJSON(raw);
    if(ST.ollama?.ok&&!plan){ $('#actResult').textContent='Модель вернула некорректный ответ. Попробуйте переформулировать или повторите.'; return; }
    const p=plan||{actions:[],clarification:'Модель недоступна',summary:''};
    if(p.clarification&&!(p.actions||[]).length){ $('#actResult').textContent='Уточнение: '+p.clarification; return; }
    const r=applyPlan(p,text);
    $('#actResult').innerHTML='<div class="stat">Выполнено действий <b>'+r.done+'</b></div>'+(r.errors.length?'<div class="stat">Ошибки <b>'+r.errors.join('; ')+'</b></div>':'')+(p.summary?'<div class="muted">'+p.summary+'</div>':'');
  };
  $('#actBuild').onclick=()=>{
    box().innerHTML=h2('Проекты строительства')+`<small>Выберите проект. Цена и сроки — игровые параметры; приказ проверяется движком.</small>`+
      Object.entries(MWorld.BUILDING_DEFS).map(([k,d])=>`<button onclick="window.MAIChat.startBuild('${k}')">${d.name} · ${d.cost} млрд · ${d.days} дн.</button>`).join('')+
      `<button onclick="window.actionsPanel()">← Свободные действия</button>`;
  };
  $('#actSend').onclick=send;
  $('#actDraft').onclick=()=>{ s.actionDrafts.push($('#actionText').value); M.toast('Черновик сохранён'); };
  $('#actCancel').onclick=()=>{ $('#actionText').value=''; $('#actResult').textContent=''; };
  $('#actHelp').onclick=async()=>{ $('#actResult').textContent='Улучшаем…'; const r=await AI.generate('dialog',{prompt:'Переформулируй это распоряжение яснее для игры MERIDIAN, сохрани смысл:\n'+$('#actionText').value},{priority:'action'}); $('#actionText').value=r.replace(/^«|»$/g,''); $('#actResult').textContent=''; };
  $('#actExplain').onclick=async()=>{ $('#actResult').textContent='Анализируем…'; const r=await AI.generate('advisor',{prompt:'Объясни последствия этого игрового распоряжения кратко:\n'+$('#actionText').value,snapshot:snapshotPlayer()},{priority:'action'}); $('#actResult').textContent=r; };
  $('#actEstimate').onclick=async()=>{ $('#actResult').textContent='Оцениваем…'; const r=await AI.generate('advisor',{prompt:'Оцени стоимость и срокиэто  в игре MERIDIAN. Ответь кратко: число млрд и дней.\n'+$('#actionText').value,snapshot:snapshotPlayer()},{priority:'action'}); $('#actResult').textContent=r; };
  $('#actSplit').onclick=async()=>{ const r=await AI.generate('actions',{prompt:'Раздели это сложное распоряжение на отдельные простые действия. JSON как в системном промпте.\n'+$('#actionText').value,snapshot:snapshotPlayer()},{priority:'action'}); const p=AI.extractJSON(r); $('#actResult').textContent=p?(p.actions||[]).map(a=>a.type+': '+(a.object||'')).join('\n'):r; };
}

window.MAIChat={chatView};
window.advisorPanel=advisorPanel;
window.actionsPanel=actionsPanel;

// override original chat panel so nav "Chats" uses AI chat
window.panel=(function(orig){ return function(i){
  const r=orig(i);
  if(i===0){ window.MAIChat.chatView(); document.querySelectorAll('nav button').forEach((b,j)=>b.classList.toggle('current',j===0)); }
  return r;
}; })(window.panel);

// --- world/news/politics/resource panels ---
function newsPanel(){
  MWorld.ensureWorld();
  const w=M.s.world;
  box().innerHTML=h2('Новости')+`<div style="display:flex;gap:6px;flex-wrap:wrap" id="newsFilters">
    <button class="blue" data-cat="all">Все</button><button data-cat="economy">Экономика</button><button data-cat="politics">Политика</button><button data-cat="diplomacy">Дипломатия</button><button data-cat="society">Общество</button><button data-cat="crisis">Кризисы</button></div>
    <div id="newsList"></div><small>Новости формируются из событий симуляции. Журнал ваших действий доступен в разделе «Действия» → «Журнал».</small>`;
  const render=(cat)=>{
    const list=$('#newsList'); list.innerHTML='';
    const items=w.news.filter(n=>cat==='all'||n.category===cat).slice(0,80);
    if(!items.length)list.innerHTML='<div class="muted">Новостей пока нет. Перемотайте время.</div>';
    for(const n of items){
      const d=document.createElement('div');d.style.cssText='padding:8px 0;border-bottom:1px solid #ffffff12';
      d.innerHTML=`<div><b>${n.title||''}</b> ${n.importance>=3?'<span class="pill">важно</span>':''}</div><small>${n.date||''} · ${n.category||''}</small><div class="muted">${(n.text||'').replace(/</g,'&lt;')}</div>`;
      list.append(d);
    }
  };
  for(const b of $('#newsFilters').querySelectorAll('button')) b.onclick=()=>{for(const x of $('#newsFilters').querySelectorAll('button'))x.classList.remove('blue');b.classList.add('blue');render(b.dataset.cat)};
  render('all');
}
function resourcesPanel(){
  const w=MWorld.ensureWorld();
  const rows=MWorld.RESOURCES.map(r=>{
    const m=w.markets[r]||{},c=w.countries[M.s.playerCountry||'DE']||{resources:{}};
    return `<div class="stat"><span>${r}</span><b>${(c.resources?.[r]??0)} · цена ${(m.price??100).toFixed(1)} (${(m.trend??0)>0?'+':''}${((m.trend??0)*100).toFixed(1)}%)</b></div>`;
  }).join('');
  box().innerHTML=h2('Ресурсы и рынок')+'<small>Объёмы в абстрактных игровых единицах. Мировые цены зависят от спроса и предложения.</small>'+rows;
}
function worldPanel(){
  const w=MWorld.ensureWorld();
  box().innerHTML=h2('Мир')+`<small>Все состояния симулируются математически; языковая модель подключается для значимых решений и дипломатии.</small>`+
    Object.values(w.countries).map(c=>`<button onclick="window.MAIChat.countryDossier('${c.id}')">${c.name} · ВВП ${c.gdp.toFixed(0)} млрд · стабильность ${c.stability.toFixed(0)}%</button>`).join('');
}
function countryDossier(cc){
  const c=MWorld.ensureWorld().countries[cc];
  const info=ST.countries?.[cc]||{};
  if(!c)return;
  box().innerHTML=h2(info.name_ru||c.name)+
    `<div class="stat"><span>Население</span><b>${Math.round(c.population).toLocaleString('ru')}</b></div>
     <div class="stat"><span>ВВП</span><b>${c.gdp.toFixed(1)} млрд</b></div>
     <div class="stat"><span>Рост / инфляция</span><b>${c.growth.toFixed(2)}% / ${c.inflation.toFixed(2)}%</b></div>
     <div class="stat"><span>Безработица</span><b>${c.unemployment.toFixed(1)}%</b></div>
     <div class="stat"><span>Стабильность</span><b>${c.stability.toFixed(0)}%</b></div>
     <div class="stat"><span>Отношение к игроку</span><b>${(c.relations?.[M.s.playerCountry]||0)>10?'дружественное':(c.relations?.[M.s.playerCountry]||0)<-10?'враждебное':'нейтральное'}</b></div>
     <button onclick="window.panel(0)">Открыть чат</button>
     <small>Источники данных: ${info.note||'оценка'}</small>`;
}
window.MAIChat.countryDossier=countryDossier;
window.MAIChat.startBuild=(key)=>{
  const r=MWorld.startProject(key,'Административный центр');
  M.toast(r.ok?'Проект принят · завершение '+M.dateAt(r.end):('Отказ: '+r.error));
  window.actionsPanel();
};

window.panel=(function(orig){return function(i){
  const r=orig(i);
  if(i===2){newsPanel();document.querySelectorAll('nav button').forEach((b,j)=>b.classList.toggle('current',j===2));}
  if(i===5){ /* economy panel reserved: add world snapshot below */ box().append(Object.assign(document.createElement('button'),{textContent:'Ресурсы и мировой рынок →',onclick:()=>resourcesPanel()})); }
  return r;
};})(window.panel);
