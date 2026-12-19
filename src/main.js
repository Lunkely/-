/* Meridian 1.0 bootstrap/enhancements. Hooks into existing v0.11 globals (window.M). */
const API = '';
const S = window.M;
const state = {
  settings: {
    model: 'qwen3.5:latest', advisorModel: '', diplomacyModel: '', eventsModel: '',
    temperature: 0.7, num_ctx: 16384, num_predict: 512,
    think: false, stream: true, aiMode: 'balanced', uiScale: 100,
    animations: true, autosave: true,
  },
  ollama: { ok:false, models:[], checkedAt:0 },
  playerCountry: 'DE', saveId: localStorage.getItem('meridian_save_id') || '',
  countries: null, menuOpen:false, busy:false,
};
window.MState = state;

function $(sel, root=document){ return root.querySelector(sel); }
function el(tag, attrs={}, ...kids){
  const n = document.createElement(tag);
  for (const [k,v] of Object.entries(attrs||{})){
    if (k==='class') n.className=v;
    else if (k==='style' && typeof v==='object') Object.assign(n.style,v);
    else if (k.startsWith('on') && typeof v==='function') n.addEventListener(k.slice(2), v);
    else if (v!==false && v!=null) n.setAttribute(k, v===true?'':v);
  }
  for (const k of kids.flat()) if (k!=null) n.append(k.nodeType ? k : document.createTextNode(String(k)));
  return n;
}
async function jget(url){ const r=await fetch(url); return r.json(); }
async function jpost(url, body){ const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}); return r.json(); }
function escapeHtml(s){ return String(s).replace(/[&<>"]/g, m=>({ '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;' }[m])); }
function fmtNum(n){ if(n==null||Number.isNaN(n)) return '—'; return Number(n).toLocaleString('ru'); }

async function loadCountries(){
  if (state.countries) return state.countries;
  const r = await fetch('src/data/countries.json');
  state.countries = await r.json();
  return state.countries;
}
async function checkOllama(){
  try{ state.ollama = { ...(await jget('/api/ollama/status')), checkedAt:Date.now() }; }
  catch(e){ state.ollama = { ok:false, models:[], error:String(e), checkedAt:Date.now() }; }
  renderOllamaBadge(); return state.ollama;
}
function renderOllamaBadge(){
  let b = $('#ollamaBadge');
  if (!b){ b = el('div',{id:'ollamaBadge'}); document.body.append(b); }
  b.textContent = state.ollama.ok ? `ИИ: Ollama · ${state.settings.model}` : 'ИИ: fallback · Ollama недоступен';
  b.style.cssText = 'position:absolute;left:18px;top:58px;z-index:5;padding:4px 10px;border-radius:12px;font:11px Inter,Arial;color:#d7e6ec;background:#101d29cc;border:1px solid #ffffff1a;pointer-events:none;opacity:.9';
}

function ensureMenu(){
  if ($('#mainMenu')) return;
  const menu = el('div',{id:'mainMenu'});
  menu.innerHTML = `
  <div class="mm-bg"></div><div class="mm-card">
    <div class="mm-brand"><div class="mm-kicker">ГЕОПОЛИТИЧЕСКАЯ СТРАТЕГИЯ</div><h1>MERIDIAN</h1><div class="mm-sub">Версия 1.0 · сценарий современного мира</div></div>
    <div class="mm-actions">
      <button id="mmContinue" class="primary">Продолжить игру</button>
      <button id="mmNew">Новая игра</button>
      <button id="mmLoad">Загрузить игру</button>
      <button id="mmScenario">Сценарии</button>
      <button id="mmSettings">Настройки</button>
      <button id="mmAI">Настройки ИИ</button>
      <button id="mmHelp">Справка</button>
    </div>
    <div class="mm-side" id="mmSide"></div>
    <div class="mm-foot">Карта мира · локальные модели Ollama · сохранения на этом ПК</div>
  </div>`;
  menu.querySelector('.mm-sub').textContent = 'Версия 1.0 · сценарий современного мира';
  document.body.append(menu);
  const style = el('style');
  style.textContent = `
  #mainMenu{position:fixed;inset:0;z-index:50;display:none;align-items:center;justify-content:center;font-family:Inter,Arial;color:#edf3f6}
  #mainMenu.show{display:flex}
  #mainMenu .mm-bg{position:absolute;inset:0;background:radial-gradient(ellipse at 30% 30%, #17384acc, #08131bcc 70%),linear-gradient(180deg,#0b2232dd,#09141ddd);backdrop-filter:blur(4px)}
  #mainMenu .mm-card{position:relative;width:min(1080px,94vw);min-height:min(640px,88vh);display:grid;grid-template-columns:340px 1fr;grid-template-rows:auto 1fr auto;gap:18px;padding:34px;border-radius:26px;background:#101d29d8;box-shadow:0 20px 80px #0008,inset 0 0 0 1px #ffffff18}
  #mainMenu .mm-brand{grid-column:1/2}#mainMenu .mm-kicker{font-size:11px;letter-spacing:2px;color:#9dc0ce;margin-bottom:10px}
  #mainMenu h1{margin:0;font-size:54px;letter-spacing:-1.5px;font-weight:600}#mainMenu .mm-sub{color:#a9bfca;margin-top:8px;font-size:13px}
  #mainMenu .mm-actions{grid-column:1/2;display:flex;flex-direction:column;gap:8px;align-self:start}
  #mainMenu .mm-actions button,#mainMenu .mm-side button,#mainMenu .mm-side input,#mainMenu .mm-side select{background:#ffffff10;color:#edf3f6;border:0;border-radius:12px;padding:12px 14px;font:14px Inter,Arial;text-align:left;cursor:pointer}
  #mainMenu .mm-actions button:hover,#mainMenu .mm-side button:hover{background:#2f6d86}#mainMenu .mm-actions button.primary{background:#2f6d86}
  #mainMenu .mm-side{grid-column:2/3;grid-row:1/3;background:#0b1722a8;border-radius:18px;padding:18px;overflow:auto;min-height:360px;box-shadow:inset 0 0 0 1px #ffffff10}
  #mainMenu .mm-foot{grid-column:1/3;color:#8ea7b3;font-size:12px}#mainMenu h2{margin:0 0 10px 0;font-size:20px}#mainMenu .muted{color:#a9bfca;font-size:12px;line-height:1.6}
  #mainMenu .row{display:flex;gap:8px;align-items:center;margin:8px 0;flex-wrap:wrap}#mainMenu .list{display:grid;gap:6px;max-height:420px;overflow:auto;padding-right:4px}
  #mainMenu .country-item{display:flex;justify-content:space-between;gap:10px}#mainMenu .country-item small{color:#a9bfca}
  #mainMenu .pill{display:inline-block;padding:3px 8px;border-radius:999px;background:#ffffff12;font-size:11px;color:#cfe2ea}
  #mainMenu .grid2{display:grid;grid-template-columns:1fr 1fr;gap:10px}#mainMenu label{display:block;font-size:12px;color:#adc1cb;margin:8px 0 4px}#mainMenu input[type=range]{width:100%}
  #mainMenu .danger{background:#7a3030}@media(max-width:900px){#mainMenu .mm-card{grid-template-columns:1fr;min-height:auto}#mainMenu .mm-side{grid-column:1;grid-row:auto}}
  `;
  document.head.append(style);
  $('#mmContinue').onclick = () => closeMenu();
  $('#mmNew').onclick = () => showNewGame();
  $('#mmLoad').onclick = () => showLoad();
  $('#mmScenario').onclick = () => showScenario();
  $('#mmSettings').onclick = () => showSettings();
  $('#mmAI').onclick = () => showAISettings();
  $('#mmHelp').onclick = () => showHelp();
}
function openMenu(view='new'){
  ensureMenu(); $('#mainMenu').classList.add('show'); state.menuOpen=true;
  if(view==='load') showLoad(); else if(view==='settings') showSettings(); else if(view==='ai') showAISettings(); else if(view==='help') showHelp(); else showNewGame();
}
function closeMenu(){ const m=$('#mainMenu'); if(m)m.classList.remove('show'); state.menuOpen=false; }
function side(html){ $('#mmSide').innerHTML = html; }
function sideEl(node){ const s=$('#mmSide'); s.innerHTML=''; s.append(node); }
function info(label,val){ return el('div',{style:{background:'#ffffff0a',padding:'10px',borderRadius:'10px'}}, el('div',{style:{fontSize:'11px',color:'#a9bfca',marginBottom:'4px'}},label), el('div',{},String(val))); }
function difficultyFor(c){
  const p=c.population||0;
  if(p>100_000_000||(c.gdp_bln_usd||0)>2000)return 'Нормально / сложно (крупная держава)';
  if(p>20_000_000)return 'Нормально'; if(p>5_000_000)return 'Сложно'; return 'Очень сложно (малое государство)';
}

async function showNewGame(){
  const countries = await loadCountries();
  const list = Object.entries(countries).sort((a,b)=>(a[1].name_ru||a[0]).localeCompare(b[1].name_ru||b[0],'ru'));
  side(`<h2>Новая игра</h2><div class="muted">Выберите государство. Можно начать за любую доступную страну мира. Базовый сценарий — современный мир (оценочные данные помечены).</div>
    <label>Поиск страны</label><input id="ngSearch" placeholder="Например: Франция, Brazil, Japan"/>
    <div class="row"><span class="pill" id="ngCount"></span><span class="pill">Сценарий: 2026 (оценка)</span></div><div class="list" id="ngList"></div>`);
  const q=$('#ngSearch'), listEl=$('#ngList');
  function render(){
    const query=q.value.trim().toLowerCase();
    const f=list.filter(([cc,c])=>!query||(c.name_ru||'').toLowerCase().includes(query)||(c.name_en||'').toLowerCase().includes(query)||cc.toLowerCase()===query).slice(0,250);
    $('#ngCount').textContent='Найдено: '+f.length; listEl.innerHTML='';
    for(const [cc,c] of f) listEl.append(el('button',{class:'country-item',onclick:()=>showCountryCard(cc,c)}, el('span',{},c.name_ru||c.name_en||cc), el('small',{},`${cc} · ${c.capital_ru||c.capital||'—'}`)));
  }
  q.oninput=render; render();
}
async function showCountryCard(cc,c){
  sideEl(el('div',{},
    el('button',{onclick:()=>showNewGame()},'← К списку стран'),
    el('h2',{style:{marginTop:'10px'}},c.name_ru||cc),
    el('div',{class:'muted'},`${c.name_en||''} · ${cc}`),
    el('div',{class:'grid2',style:{marginTop:'12px'}},
      info('Столица',c.capital_ru||c.capital||'—'), info('Регион',c.region||'—'),
      info('Население',c.population?fmtNum(c.population)+' чел.':'—'),
      info('ВВП (оценка)',c.gdp_bln_usd?'$ '+fmtNum(c.gdp_bln_usd)+' млрд':'—'),
      info('ВВП на душу',(c.gdp_bln_usd&&c.population)?'$ '+fmtNum(Math.round(c.gdp_bln_usd*1e9/c.population)):'—'),
      info('Форма правления',c.government_ru||'—'), info('Валюта',c.currency||'—'), info('Сложность',difficultyFor(c))),
    el('div',{class:'muted',style:{marginTop:'12px'}},c.note||'Данные: оценка на основе открытых источников (World Bank/UN/descriptive). Год источника указан в data/countries.json.'),
    el('div',{class:'row',style:{marginTop:'16px'}},
      el('button',{class:'primary',onclick:()=>startNewGame(cc,c)},'Начать игру за эту страну'),
      el('button',{onclick:()=>focusCountryOnMap(cc,c)},'Показать на карте'))));
}
function focusCountryOnMap(cc,c){
  closeMenu();
  if(c.lat&&c.lon){ S.view.setView([c.lat,c.lon],c.zoom||5.5); return; }
  const name=c.name_ru;
  const entry=Object.entries(S.dat).find(([k,v])=>k===cc||v.name===name);
  if(entry){
    const zs=S.zones.filter(z=>z.cc===entry[0]);
    if(zs.length){ const a=zs[0]; const lat=Math.atan(Math.sinh((.5-(a.t+a.b)/2/S.N)*2*Math.PI))*180/Math.PI; const lon=((a.l+a.r)/2/S.N*360+540)%360-180; S.view.setView([lat,lon],5.2); S.regionChoice=a; S.redraw(); }
  }
}
async function startNewGame(cc,c){
  localStorage.removeItem('meridian1');
  const s=S.s;
  const base=window.M.makeFreshState ? window.M.makeFreshState() : null;
  for(const k of Object.keys(s)) delete s[k];
  if(base) Object.assign(s,base);
  s.playerCountry=cc; s.playerCountryName=c.name_ru||c.name_en||cc;
  s.scenario='modern_2026'; s.day=0; s.startDate='2026-01-01';
  s.cash=Math.max(10,Math.round(((c.gdp_bln_usd||200)*0.03)*10)/10);
  s.policy=s.policy||{}; s.policy.gdp=c.gdp_bln_usd||s.policy.gdp||200; s.policy.countryName=s.playerCountryName; s.policy.party='Независимое правительство';
  s.news=[`${s.playerCountryName}: начало новой партии. Выберите первый проект развития.`];
  s.chat=[]; s.rooms={}; s.messages=[]; s.claimed=[]; s.summary=null; s.formations=s.formations||[];
  state.playerCountry=cc; state.saveId=''; localStorage.setItem('meridian_save_id','');
  S.refresh(); closeMenu(); S.toast('Новая игра: '+s.playerCountryName);
  focusCountryOnMap(cc,c); await autosave('Старт: '+s.playerCountryName);
}
async function autosave(name){
  if(state.settings.autosave===false) return;
  try{
    const payload={id:state.saveId||undefined,name:name||('Автосохранение '+(S.s.playerCountryName||'Игра')),state:S.s,preview:`${S.s.playerCountryName||S.s.playerCountry||'DE'} · день ${S.s.day}`};
    const res=await jpost('/api/saves',payload);
    if(res&&res.id){ state.saveId=res.id; localStorage.setItem('meridian_save_id',res.id); }
  }catch(e){ console.warn('autosave failed',e); }
}

async function showLoad(){
  let saves=[]; try{ saves=(await jget('/api/saves')).saves||[]; }catch(e){}
  side(`<h2>Загрузить игру</h2><div class="muted">Сохранения хранятся локально в meridian.db.</div><div class="list" id="saveList"></div>
    <div class="row" style="margin-top:10px"><button id="importSaveBtn">Импорт JSON</button><input type="file" id="importSaveFile" accept="application/json" style="display:none"></div>`);
  const list=$('#saveList');
  if(!saves.length) list.innerHTML='<div class="muted">Пока нет сохранений. Начните новую игру.</div>';
  for(const sv of saves){
    const row=el('div',{style:{display:'grid',gridTemplateColumns:'1fr auto auto',gap:'6px',alignItems:'center'}});
    row.append(el('button',{onclick:()=>loadSave(sv.id)}, el('div',{},escapeHtml(sv.name||'Сохранение')), el('div',{class:'muted'},`${escapeHtml(sv.country||'')} · день ${sv.day??0} · ${new Date(sv.updated_at||Date.now()).toLocaleString('ru')}`)),
      el('button',{onclick:()=>exportSave(sv.id)},'Экспорт'), el('button',{class:'danger',onclick:()=>delSave(sv.id)},'Удалить'));
    list.append(row);
  }
  $('#importSaveBtn').onclick=()=>$('#importSaveFile').click();
  $('#importSaveFile').onchange=async(e)=>{
    const f=e.target.files[0]; if(!f)return;
    try{ const data=JSON.parse(await f.text()); await jpost('/api/saves',{name:data.name||f.name.replace(/\.json$/,''),state:data.state||data}); S.toast('Сохранение импортировано'); showLoad(); }
    catch(err){ S.toast('Ошибка импорта: '+err.message); }
  };
}
async function loadSave(id){
  try{
    const data=await jget('/api/saves/'+id), st=data.state;
    if(!st) throw new Error('Пустое сохранение');
    for(const k of Object.keys(S.s)) delete S.s[k]; Object.assign(S.s,st);
    state.saveId=id; localStorage.setItem('meridian_save_id',id);
    state.playerCountry=S.s.playerCountry||'DE'; S.refresh(); closeMenu(); S.toast('Загружено: '+(data.name||'сохранение'));
  }catch(e){ S.toast('Не удалось загрузить: '+e.message); }
}
async function exportSave(id){
  const data=await jget('/api/saves/'+id);
  const blob=new Blob([JSON.stringify(data,null,2)],{type:'application/json'});
  const a=document.createElement('a'); a.href=URL.createObjectURL(blob); a.download=(data.name||'meridian-save')+'.json'; a.click();
  setTimeout(()=>URL.revokeObjectURL(a.href),1000);
}
async function delSave(id){
  if(!confirm('Удалить сохранение?')) return;
  await fetch('/api/saves/'+id,{method:'DELETE'});
  if(state.saveId===id){ state.saveId=''; localStorage.setItem('meridian_save_id',''); }
  showLoad();
}
function showScenario(){
  side(`<h2>Сценарии</h2><div class="list">
    <button id="scModern"><div>Современный мир 2026 (базовый)</div><div class="muted">Старт: январь 2026. Данные оценочные, на базе последних доступных источников.</div></button>
    <button id="sc2024"><div>Мир 2024 (классический)</div><div class="muted">Совместимость с v0.11: старт за Германию, 1 июня 2024.</div></button>
    </div><div class="muted" style="margin-top:12px">Пользовательские сценарии JSON — в разработке; импорт состояния доступен через «Загрузить игру».</div>`);
  $('#scModern').onclick=showNewGame; $('#sc2024').onclick=()=>{ localStorage.removeItem('meridian1'); location.reload(); };
}
function showSettings(){
  const st=state.settings;
  side(`<h2>Настройки</h2><div class="muted">Базовые настройки игры.</div>
    <label>Масштаб интерфейса</label><input id="uiScale" type="range" min="80" max="130" value="${st.uiScale||100}"><div class="row"><span class="pill" id="uiScaleVal"></span></div>
    <label><input type="checkbox" id="setAnim" ${st.animations===false?'':'checked'}> Плавные анимации</label>
    <label><input type="checkbox" id="setAutosave" ${st.autosave===false?'':'checked'}> Автосохранение после действий и перемотки</label>
    <label>Скорость симуляции (для ИИ): <select id="aiMode"><option value="economy">Экономный</option><option value="balanced">Балансированный</option><option value="immersion">Максимальное погружение</option></select></label>
    <div class="row" style="margin-top:14px"><button id="saveSettings">Сохранить</button><button id="quickSave">Быстрое сохранение</button></div>
    <div class="muted" style="margin-top:14px">Горячие клавиши: Esc — закрыть панель · колесо — масштаб · ЛКМ — выбор · ПКМ — маршрут · Shift — группа.</div>`);
  $('#aiMode').value=st.aiMode;
  const r=$('#uiScale'),v=$('#uiScaleVal');
  const upd=()=>{ v.textContent=r.value+'%'; document.documentElement.style.fontSize=(13*r.value/100)+'px'; }; r.oninput=upd; upd();
  $('#saveSettings').onclick=async()=>{
    st.uiScale=+r.value; st.animations=$('#setAnim').checked; st.autosave=$('#setAutosave').checked; st.aiMode=$('#aiMode').value;
    await jpost('/api/settings',{game:st}); S.toast('Настройки сохранены');
  };
  $('#quickSave').onclick=async()=>{ await autosave('Быстрое сохранение'); S.toast('Сохранено'); };
}
async function showAISettings(){
  let status=state.ollama;
  if(!status.checkedAt) status=await checkOllama();
  const st=state.settings;
  const models=status.models||[];
  const opt=(v)=>models.map(m=>`<option value="${escapeHtml(m)}" ${m===v?'selected':''}>${escapeHtml(m)}</option>`).join('');
  side(`<h2>Настройки ИИ</h2>
    <div class="muted">Локальный сервер Ollama: <b>${escapeHtml(status.url||'http://127.0.0.1:11434')}</b>. ${status.ok?'Соединение установлено.':'Соединение недоступно — игра работает в базовом режиме.'}</div>
    <div class="row"><button id="aiTest">Проверить подключение</button><button id="aiRefresh">Обновить список моделей</button></div>
    <label>Основная модель</label><select id="mMain"><option value="">— по умолчанию —</option>${opt(st.model)}</select>
    <label>Модель советника</label><select id="mAdv"><option value="">— основная —</option>${opt(st.advisorModel)}</select>
    <label>Модель дипломатии</label><select id="mDip"><option value="">— основная —</option>${opt(st.diplomacyModel)}</select>
    <label>Модель событий</label><select id="mEv"><option value="">— основная —</option>${opt(st.eventsModel)}</select>
    <label>Контекст (num_ctx): <span id="ctxVal">${st.num_ctx}</span></label><input id="numCtx" type="range" min="2048" max="65536" step="1024" value="${st.num_ctx}">
    <label>Длина ответа (num_predict): <span id="npVal">${st.num_predict}</span></label><input id="numPred" type="range" min="64" max="2048" step="64" value="${st.num_predict}">
    <label>Температура: <span id="tempVal">${st.temperature}</span></label><input id="temp" type="range" min="0" max="1.5" step="0.05" value="${st.temperature}">
    <label><input type="checkbox" id="think" ${st.think?'checked':''}> Thinking (если поддерживается моделью)</label>
    <label><input type="checkbox" id="stream" ${st.stream?'checked':''}> Потоковая генерация</label>
    <div class="row" style="margin-top:12px"><button id="aiSave">Сохранить настройки ИИ</button></div>
    <div class="muted" id="aiTestOut" style="margin-top:12px"></div>`);
  $('#numCtx').oninput=e=>$('#ctxVal').textContent=e.target.value;
  $('#numPred').oninput=e=>$('#npVal').textContent=e.target.value;
  $('#temp').oninput=e=>$('#tempVal').textContent=e.target.value;
  $('#aiTest').onclick=async()=>{
    $('#aiTestOut').textContent='Проверяем…';
    const r=await checkOllama();
    $('#aiTestOut').textContent=r.ok?`Ollama доступен. Моделей: ${(r.models||[]).length}.`:('Ошибка: '+(r.error||'нет ответа'));
  };
  $('#aiRefresh').onclick=async()=>{ await checkOllama(); showAISettings(); };
  $('#aiSave').onclick=async()=>{
    st.model=$('#mMain').value||'qwen3.5:latest'; st.advisorModel=$('#mAdv').value; st.diplomacyModel=$('#mDip').value; st.eventsModel=$('#mEv').value;
    st.num_ctx=+$('#numCtx').value; st.num_predict=+$('#numPred').value; st.temperature=+$('#temp').value;
    st.think=$('#think').checked; st.stream=$('#stream').checked;
    await jpost('/api/settings',{ai:st}); renderOllamaBadge(); S.toast('Настройки ИИ сохранены');
  };
}
function showHelp(){
  side(`<h2>Справка</h2><div class="muted">
    <p><b>Управление картой:</b> колесо мыши — масштаб, перетаскивание — перемещение. Клик по региону открывает панель, по стране — досье.</p>
    <p><b>Подразделения:</b> ЛКМ — выбор, Shift+ЛКМ — группа, ПКМ по карте — маршрут.</p>
    <p><b>ИИ:</b> настройте модель в разделе «Настройки ИИ». Если Ollama недоступен, игра продолжает работать в базовом режиме.</p>
    <p><b>Сохранения:</b> автосохранение после ключевых действий; ручное — в «Настройках»; загрузка — в главном меню.</p>
    <p>Данные об источниках и допущениях — в досье стран и файле DATA_SOURCES.md.</p>
  </div>`);
}

window.openMenu = openMenu;
window.closeMenu = closeMenu;
window.autosave = autosave;
checkOllama();
jget('/api/settings').then(d=>{ const a=d.ai||d.game||null; if(a) Object.assign(state.settings,a); renderOllamaBadge(); }).catch(()=>{});
