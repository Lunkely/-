import { el, fmt, toast, errorText, get, post } from '../api.js';
import { ui, adoptState, dateAt, dateIso, dayFromIso } from '../store.js';
import { panelHead, action, ensureState, money } from './base.js';

const PRESETS = [
  ['1 день', 1], ['3 дня', 3], ['1 неделя', 7], ['2 недели', 14],
  ['1 месяц', 30], ['3 месяца', 90], ['6 месяцев', 180], ['1 год', 365],
];

let presetDays = 30;
let targetDate = '';
let stops = { event: true, project: true, crisis: false, election: false, budget: false };


function stopLabels() {
  return [
    ['event', 'Важные события'],
    ['project', 'Завершение проекта'],
    ['crisis', 'Кризис'],
    ['election', 'Выборы'],
    ['budget', 'Исчерпание казны'],
  ];
}

function undoButton(parent) {
  if(!ui.state.can_undo_turn)return;
  action(parent,'Откатить ход',async()=>{
    if(!confirm('Вернуться к началу последнего хода? Действия после него будут отменены.'))return;
    const res=await post('/api/game/rollback',{last_turn:true});
    adoptState(res.state);
    ui.lastReport=null;
    targetDate='';
    timePanel();
  });
}

export function timePanel() {
  if(!ensureState())return;
  if(ui.advanceBusy)return renderAdvanceBusy();
  if(ui.lastReport?.saveId===ui.state.save_id && ui.lastReport?.to_day===ui.state.day && !ui._reportDismissed)
    return reportPanel(ui.lastReport);
  const b=panelHead('Следующий ход');
  const card=el('div',{class:'turnCard'});
  b.append(card);
  const current=ui.state.day;
  targetDate='';
  const destination=el('b');
  card.append(el('div',{class:'turnDates'},el('span',{},dateAt(current)),el('i',{},'→'),destination));
  const presets=el('div',{id:'timePresets'});
  const num=el('input',{id:'customDays',type:'number',min:1,max:15000,'aria-label':'Число дней'});
  const date=el('input',{id:'untilDate',type:'date',min:dateIso(current+1),max:dateIso(current+15000),'aria-label':'До даты'});
  card.append(presets,el('div',{class:'turnCustom'},el('label',{},'Дней',num),el('label',{},'До даты',date)));
  const stopWrap=el('details',{id:'timeStops'});
  const title=el('summary');
  const count=()=>title.textContent='Условия остановки · '+Object.values(stops).filter(Boolean).length;
  count();
  stopWrap.append(title);
  for(const [key,label] of stopLabels()){
    const check=el('input',{type:'checkbox',checked:stops[key]});
    check.onchange=()=>{stops[key]=check.checked;count()};
    stopWrap.append(el('label',{},check,label));
  }
  const forecast=el('div',{id:'timePreview'});
  const row=el('div',{class:'turnActions'});
  card.append(stopWrap,forecast,row);
  undoButton(row);
  const advance=action(row,'',()=>doAdvance(presetDays),'blue');
  advance.id='advanceBtn';
  let request=0;
  function select(days,custom=false){
    presetDays=Math.max(1,Math.min(15000,Math.floor(days)||1));
    targetDate=custom?dateIso(current+presetDays):'';
    num.value=presetDays;
    date.value=dateIso(current+presetDays);
    destination.textContent=dateAt(current+presetDays);
    for(const button of presets.children)button.setAttribute('aria-pressed',String(Number(button.dataset.days)===presetDays));
    advance.textContent='Пропустить '+fmt(presetDays,0)+' дн.  →';
    const id=++request;
    forecast.textContent='';
    if(presetDays<=3650)get('/api/game/preview?days='+presetDays).then(p=>{
      if(id===request)forecast.replaceChildren(el('span',{},'Прогноз казны'),el('b',{},'≈ '+money(p.cash,1)));
    }).catch(()=>{});
  }
  for(const [label,days] of PRESETS)action(presets,label,()=>select(days)).dataset.days=days;
  num.onchange=()=>select(Number(num.value));
  date.onchange=()=>select(date.value?dayFromIso(date.value)-current:presetDays,true);
  select(presetDays);
}

function renderAdvanceBusy(){
  const b=panelHead('Идёт ход');
  b.append(el('progress',{'aria-label':'Расчёт хода'}));
  action(b,'Отменить перемотку',async(_,btn)=>{
    await post('/api/game/cancel',{});
    btn.disabled=true;
    btn.textContent='Останавливаем…';
  });
}

async function doAdvance(days) {
  if (ui.advanceBusy) return;
  days = Math.max(1, Math.min(15000, Number(days) || 0));
  ui.advanceBusy = true;
  ui._reportDismissed = false;
  renderAdvanceBusy();
  const stop = Object.entries(stops).filter(([, on]) => on).map(([k]) => k);
  if (targetDate) stop.push('date');
  const payload = { days, stop };
  if (targetDate) payload.target_date = targetDate;
  try {
    const res = await post('/api/game/advance', payload);
    adoptState(res.state);
    targetDate='';
    ui.lastReport = {...res.summary, saveId:ui.state.save_id};
    ui.advanceBusy = false;
    if (res.summary?.days === 0) toast('Время не продвинулось');
    reportPanel(res.summary);
  } catch (e) {
    ui.advanceBusy = false;
    toast('Ошибка перемотки: ' + errorText(e));
    timePanel();
  }
}

function reportPanel(s) {
  const b=panelHead('Итоги перемотки');
  const card=el('div',{class:'turnCard'});
  b.append(card);
  card.append(el('div',{class:'turnDates'},el('span',{},s.from_label),el('i',{},'→'),el('b',{},s.to_label)));
  if(s.stop_detail)card.append(el('div',{class:'turnStop'},'Остановка · '+s.stop_detail));
  const metrics=el('div',{class:'turnMetrics'});
  for(const [key,name] of [['cash','Казна'],['gdp','ВВП'],['stability','Стабильность']]){
    const n=s.delta?.[key];
    if(!Number.isFinite(n))continue;
    metrics.append(el('div',{},el('small',{},name),el('b',{class:n<0?'down':''},(n>0?'+':'')+(key==='stability'?fmt(n,2):money(n,2)))));
  }
  card.append(metrics);
  const projects=s.projects||[];
  if(projects.length){
    const list=el('details',{},el('summary',{},'Завершено проектов · '+projects.length));
    for(const project of projects)list.append(el('div',{},project.name));
    card.append(list);
  }
  const news=ui.state.news||[];
  if(news.length)action(card,'Новости хода · '+news.length+'  ›',()=>window.panel(2),'turnNews');
  const row=el('div',{class:'turnActions'});
  card.append(row);
  undoButton(row);
  action(row,'Следующий ход  →',()=>{ui.lastReport=null;timePanel()},'blue');
}

export function calendar(){return timePanel()}
