import {frameArmy} from '../store.js';
/* Army and unit panels, selection and movement orders. */
import {showFleet} from './technology.js';
import {flag} from '../flags.js';
import { M, box, el, esc, fmt, toast, errorText, get, post } from '../api.js';
import { ui, adoptState, countryName, dateAt, photoKey, KIND_LABEL, currency } from '../store.js';
import { panelHead, line, stat, action, note, ensureState, money, sectionTitle } from './base.js';

function normUnit(u) {
  const kind = u.kind || '';
  const x = u.x != null ? Number(u.x) : Number(u.lon);
  const y = u.y != null ? Number(u.y) : Number(u.lat);
  const g = u.goal;
  return {
    id: u.id, quantity:u.quantity||1,
    kind,
    k: u.photo || u.k || photoKey(kind),
    name: u.name,
    tag: u.tag || u.name || KIND_LABEL[kind] || 'Формирование',
    x, y,
    hp: u.hp ?? 100,
    status: u.status,
    goal: g ? {
      x: g.x != null ? Number(g.x) : Number(g.lon),
      y: g.y != null ? Number(g.y) : Number(g.lat),
      eta_days: g.eta_days,
      total_km: g.total_km,
    } : null,
  };
}

function selectedUnits() {
  const sel = M.selected;
  const forces = M.s?.forces || [];
  return forces.filter(u => sel && sel.has(u.id)).map(normUnit);
}

function unitCard(u) {
  const d = el('div', { class: 'unit-card', style: { display: 'flex', gap: '8px', padding: '7px', margin: '6px 0', borderRadius: '12px', background: '#ffffff0a', border: '1px solid #ffffff14', alignItems: 'center' } });
  const img = el('img', { src: u.k.startsWith('generic_')?'src/unit.svg':`photos/${u.k}.jpg`, alt: '', style: { width: '74px', height: '52px', objectFit: 'cover', borderRadius: '9px', flex: '0 0 auto' } });
  img.onerror = () => { img.style.display = 'none'; };
  d.append(img);
  const info = el('div', { style: { flex: '1 1 auto', minWidth: 0 } });
  info.append(el('div', { style: { fontWeight: 600 } }, u.tag || u.name || KIND_LABEL[u.kind] || 'Формирование'));
  const status = u.goal ? `В пути · ${u.goal.eta_days != null ? Math.round(Number(u.goal.eta_days)) + ' дн.' : 'маршрут задан'}` : (u.status === 'moving' ? 'В пути' : 'На месте');
  const sm = (text, color = '#a7bdc9') => el('div', { style: { fontSize: '11px', color, marginTop: '1px' } }, text);
  info.append(sm(`${KIND_LABEL[u.kind] || u.kind || ''} · ${fmt(u.quantity,0)} ${u.kind==='infantry'?'чел.':'ед.'} · ${status}`));
  info.append(sm(`${fmt(u.x, 2)}, ${fmt(u.y, 2)}`));
  if (u.goal) info.append(sm(`Цель: ${fmt(u.goal.x, 2)}, ${fmt(u.goal.y, 2)}`, '#f0c674'));
  d.append(info);
  return d;
}

export async function armyPanel() {
  if (!ensureState()) return;
  const units = (ui.state.units || []).map(normUnit);
  const p = ui.state.production || {};
  const b = panelHead('Вооружённые силы', `${units.length} формирований · личный состав доступен: ${fmt(p.manpower_available, 0)}`);
  const top = el('div', { style: { display: 'flex', gap: '6px', flexWrap: 'wrap', marginBottom: '6px' } });
  if(ui.state.player_country.staff)stat('Военнослужащие · оценка',fmt(ui.state.player_country.staff,0));
  note('Значок обозначает игровую группу. Размещение условное, фотографии показывают семейство техники.');
  b.querySelector('h2').prepend(flag(ui.state.player,ui.state.player_country.flag));
  const totals=new Map();
  for(const u of units)totals.set(u.kind,(totals.get(u.kind)||0)+u.quantity);
  const grid=el('div',{class:'armyStrength',style:{display:'flex',gap:'8px',flexWrap:'wrap'}});
  b.append(grid);
  for(const [kind,total] of totals){
    const button=el('button',{dataset:{strength:kind},onclick:()=>b.querySelector('[data-kind="'+kind+'"]')?.scrollIntoView({block:'center'})},
      (KIND_LABEL[kind]||kind)+' · '+fmt(total,0)+(kind==='infantry'?' чел.':' ед.'));
    grid.append(button);
  }
  note('В строю · сценарная оценка. Цифра в синем круге — число формирований в группе.');
  b.append(top);
  action(top,'Показать всю армию',()=>{window.panel(-1);frameArmy()});

  for(const item of p.items||[]) if(item.variants?.length)
    action(top,'⑂ '+item.name,()=>showFleet(item.recipe));
  action(top, 'Производство', () => window.factory(), 'blue');
  action(top, 'Строительство', () => window.panel(3));
  action(top, 'Обновить', async () => { await reload(); armyPanel(); });
  if (!units.length) {
    note('Формирований пока нет. Закажите военную технику в разделе «Производство» — готовые подразделения появятся здесь и на карте.');
    return;
  }
  sectionTitle('Формирования', 'клик — выбрать и показать на карте');
  let group='';
  for (const u of units.sort((a,b)=>a.kind.localeCompare(b.kind))) {
    if(group!==u.kind){group=u.kind;sectionTitle(KIND_LABEL[group]||group,'')}
    const card = unitCard(u);
    card.dataset.kind=u.kind;
    card.style.cursor = 'pointer';
    card.onclick = () => {
      const sel = M.selected;
      if (sel) { if (sel.has(u.id)) sel.delete(u.id); else sel.add(u.id); }
      try { M.redraw(); } catch { /* ignore */ }
      try { if (M.view?.setView) M.view.setView([u.y, u.x], 8.5); } catch { /* ignore */ }
      unitPanel([...sel]);
    };
    box().append(card);
  }
  note('Выберите формирование на карте или в списке, затем нажмите правой кнопкой мыши на карте, чтобы задать маршрут. Shift + щелчок выбирает несколько формирований. Маршрут выполняет серверный движок по дням.');
}

async function reload() {
  try { const st = await get('/api/game/state'); adoptState(st); } catch (e) { toast(errorText(e)); }
}

export function unitPanel(ids = null) {
  if (!ensureState()) return;
  if (ids && !Array.isArray(ids)) ids = [ids];
  let units = selectedUnits();
  if (!units.length && ids) {
    const byId = new Map((ui.state.units || []).map(u => [u.id, normUnit(u)]));
    units = ids.map(id => byId.get(id)).filter(Boolean);
  }
  if (!units.length) { window.panel?.(-1); return; }
  const b = box();
  b.scrollTop = 0;
  b.innerHTML = '';
  setNavNone();
  b.append(el('h2', {}, el('button', { id: 'close', style: { float: 'right', padding: '0 7px' }, onclick: () => { M.selected?.clear?.(); window.panel?.(-1); M.redraw?.(); } }, '×'), `Выбрано · ${units.length}`));
  b.append(el('small', {}, 'Shift + щелчок выбирает несколько. Правая кнопка мыши на карте задаёт маршрут выбранным.'));
  let group='';
  for (const u of units.sort((a,b)=>a.kind.localeCompare(b.kind))) {
    if(group!==u.kind){group=u.kind;sectionTitle(KIND_LABEL[group]||group,'')}
    const card = unitCard(u);
    if (M.selected?.has(u.id)) card.style.borderColor = '#ffcf65';
    box().append(card);
  }
  const row = el('div', { style: { display: 'flex', gap: '6px', flexWrap: 'wrap', marginTop: '8px' } });
  b.append(row);
  action(row, 'Остановить', async () => {
    const res = await post('/api/units/stop', { unit_ids: units.map(u => u.id) });
    adoptState(res.state);
    toast('Маршрут отменён');
    unitPanel(units.map(u => u.id));
  });
  action(row, 'Переименовать', async () => {
    if (units.length !== 1) return toast('Выберите одно формирование');
    const name = prompt('Новое название формирования', units[0].tag || units[0].name || '');
    if (!name || !name.trim()) return;
    const res = await post('/api/units/rename', { unit_id: units[0].id, name: name.trim() });
    adoptState(res.state);
    toast('Формирование переименовано');
    unitPanel([units[0].id]);
  });
  action(row, 'Показать на карте', () => {
    const u = units[0];
    try { if (M.view?.setView) M.view.setView([u.y, u.x], 9); } catch { /* ignore */ }
  });
  action(row, 'Снять выделение', () => { M.selected?.clear?.(); window.panel?.(-1); M.redraw?.(); });
  if (units.length === 1) {
    stat('Координаты', `${fmt(units[0].x, 3)}, ${fmt(units[0].y, 3)}`);
    stat('Состояние', units[0].goal ? `В пути · цель ${fmt(units[0].goal.x, 2)}, ${fmt(units[0].goal.y, 2)} · ${units[0].goal.eta_days ?? '—'} дн.` : (units[0].status || 'готово'));
  }
  note('Кликните правой кнопкой мыши по точке на карте, чтобы отправить выбранные формирования. Для сухопутных частей цель должна быть на суше.');
  action(box(), '‹ Все формирования', () => armyPanel());
}

function setNavNone() {
  document.querySelectorAll('nav button').forEach(b => b.classList.remove('current'));
}

export function armyMenu() {
  return armyPanel();
}

export async function moveSelectedTo(lon, lat) {
  const sel = selectedUnits();
  const ids = sel.map(u => u.id);
  if (!ids.length) { toast('Сначала выберите формирование на карте'); return false; }
  try {
    const res = await post('/api/units/move', { unit_ids: ids, lon, lat });
    adoptState(res.state);
    toast(`Маршрут задан · ${res.units?.length || ids.length} формирований`);
    const active = sel.map(u => u.id);
    M.redraw?.();
    unitPanel(active);
    return true;
  } catch (e) {
    toast('Маршрут не задан: ' + errorText(e));
    return false;
  }
}

export async function stopSelected() {
  const ids = selectedUnits().map(u => u.id);
  if (!ids.length) return;
  const res = await post('/api/units/stop', { unit_ids: ids });
  adoptState(res.state);
  toast('Маршрут отменён');
}
