import {frameArmy} from '../store.js';
/* Army and unit panels, selection and movement orders. */
import {showFleet} from './technology.js';

import {icon} from '../icons.js';
import {flag} from '../flags.js';
import { M, box, el, esc, fmt, toast, errorText, get, post } from '../api.js';
import { ui, adoptState, countryName, dateAt, photoKey, KIND_LABEL, currency, regionForZone } from '../store.js';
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
    formationType: u.formation_type || null,
    personnel: u.personnel == null ? null : Number(u.personnel),
    composition: Array.isArray(u.composition) ? u.composition : [],
    region: regionForZone(window.zoneAt?.(x, y)?.i)?.name || null,
    borderCountry: u.border_country || null,
    borderRelation: u.border_relation == null ? null : Number(u.border_relation),
    frontPriority: Number(u.front_priority || 0),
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
  return (ui.state.units || []).filter(u => sel?.has(u.id)).map(normUnit);
}

function unitCard(u) {
  const d = el('div', { class: 'unit-card', style: { display: 'flex', gap: '8px', padding: '7px', margin: '6px 0', borderRadius: '12px', background: '#ffffff0a', border: '1px solid #ffffff14', alignItems: 'center' } });
  const img = el('img', { src: u.k.startsWith('generic_')?'src/unit.svg':window.equipmentPhotoUrl(u.k), alt: '', style: { width: '74px', height: '52px', objectFit: 'cover', borderRadius: '9px', flex: '0 0 auto' } });
  img.onerror = () => { img.style.display = 'none'; };
  d.append(img);
  const info = el('div', { style: { flex: '1 1 auto', minWidth: 0 } });
  info.append(el('div', { style: { fontWeight: 600 } }, u.tag || u.name || KIND_LABEL[u.kind] || 'Формирование'));
  const status = u.goal ? `В пути · ${u.goal.eta_days != null ? Math.round(Number(u.goal.eta_days)) + ' дн.' : 'маршрут задан'}` : (u.status === 'moving' ? 'В пути' : 'На месте');
  const sm = (text, color = '#a7bdc9') => el('div', { style: { fontSize: '11px', color, marginTop: '1px' } }, text);
  if (u.region) info.append(sm(u.region));
  if (u.composition.length && Number.isFinite(u.personnel)) {
    const formationName = {
      mechanized: 'Мотопехотная бригада', armored: 'Танковая бригада',
      infantry: 'Пехотная бригада', artillery: 'Артиллерийская группа',
      recon: 'Разведывательный батальон', reserve: 'Резервная группа',
    }[u.formationType] || 'Общевойсковая группа';
    info.append(sm(`${formationName} · ${fmt(u.personnel, 0)} чел. · ${status}`));
    const composition = u.composition.map(part =>
      `${fmt(part.quantity, 0)} ${KIND_LABEL[part.kind] || part.kind}${part.name ? ` · ${part.name}` : ''}`
    ).join(' · ');
    info.append(sm(composition, '#c2d8e0'));
  } else {
    info.append(sm(`${KIND_LABEL[u.kind] || u.kind || ''} · ${fmt(u.quantity,0)} ед. · ${status}`));
  }
  info.append(sm(`${fmt(u.x, 2)}, ${fmt(u.y, 2)}`));
  if (u.goal) info.append(sm(`Цель: ${fmt(u.goal.x, 2)}, ${fmt(u.goal.y, 2)}`, '#f0c674'));
  d.append(info);
  return d;
}

function productionBoard(panel, catalog) {
  const groups = {
    'Бронетехника':['tank','apc'], 'Артиллерия и ПВО':['artillery','air_defense'],
    'Авиация':['aircraft','helicopter','drone'], 'Флот':['ship'],
    'Ракеты':['missile','launcher','missile_silo'], 'Оснащение':[]
  };
  const tabs = el('div', {class:'productionTabs'});
  const list = el('div', {class:'productionModels'});
  const queue = el('div', {class:'productionQueue'}, el('h3', {}, 'Производственные линии'));
  const obsolete = el('input', {type:'checkbox'});
  const catalogue = el('div', {class:'modelDrawer'}, el('h3', {}, 'Выбор модели'),
    el('label', {}, obsolete, ' Показать модели до 1990 года'), list);
  const yards = (ui.state.buildings || []).filter(b => b.type === 'shipyard' && b.status === 'active' && (!b.country || b.country === ui.state.player)).length;
  const header = el('div', {class:'factoryHeader'}, el('h3', {}, 'Производство'),
    el('span', {}, 'Свободные линии　' + catalog.free + ' / ' + catalog.capacity),
    el('span', {}, 'Действующие верфи　' + yards));
  panel.append(el('div', {class:'productionBoard'}, el('div', {class:'lineColumn'}, header, tabs, queue), catalogue));
  const recipes = new Map((catalog.items || []).map(item => [item.recipe, item]));
  const orders = (catalog.orders || []).filter(order => recipes.get(order.recipe)?.military);
  for (const order of orders) {
    const row = el('div', {class:'productionOrder'});
    if (order.photo) row.append(el('img', {src:window.equipmentPhotoUrl(order.photo), alt:''}));
    const resources = Object.entries(order.materials_need || {}).map(([key, amount]) => key + ' ' + fmt(amount, 2));
    if (order.steel) resources.unshift('Сталь ' + fmt(order.steel, 1));
    row.append(el('div', {}, el('strong', {}, order.model || order.name),
      el('small', {}, 'Заводы · ' + (order.factories || 1) + '　 Партия · ' + order.quantity),
      el('small', {}, resources.join(' · ')), el('progress', {max:1, value:order.progress})),
      el('div', {}, el('b', {}, order.days_left + ' дн.'), el('small', {}, order.status==='queued'?order.status_label:'До выпуска')));
    queue.append(row);
  }
  if (!orders.length) queue.append(el('small', {}, 'Выберите модель справа, чтобы открыть линию.'));
  const editor = el('form', {class:'lineEditor', hidden:true});
  queue.querySelector('h3').after(editor);
  function selectModel(item, model) {
    editor.hidden = false;
    const count = el('input', {type:'number', min:1, max:catalog.max_quantity || Number.MAX_SAFE_INTEGER, value:1, required:true});
    const factories = el('input', {type:'number', min:1,  value:1, required:true});
    const estimate = el('output');
    const submit = el('button', {type:'submit', class:'blue'}, 'Запустить линию');

    editor.replaceChildren(el('strong', {}, model.name), el('label', {}, 'Количество', count),
      el('label', {}, 'Заводы', factories), estimate, submit);
    const update = () => {
      submit.textContent=Number(factories.value)>catalog.free?'В очередь':'Запустить линию';
      estimate.textContent = 'Базовая стоимость ' + money(item.cost * Number(count.value), 2) +
        ' · ' + Math.ceil(item.days * Number(count.value)*100/(model.efficiency||100) / Math.max(1, Number(factories.value))) + ' дн.';
    };
    editor.oninput = update;
    update();
    editor.onsubmit = async event => {
      event.preventDefault();
      if (submit.disabled) return;
      submit.disabled = true;
      try {
        const response = await post('/api/production/order', {recipe:item.recipe, model:model === item ? null : model.name,
          quantity:Number(count.value), factories:Number(factories.value)});
        adoptState(response.state);
        await armyPanel();
      } catch (error) { toast(errorText(error)); submit.disabled = false; }
    };
  }
  function render(category) {
    list.replaceChildren();
    for (const button of tabs.children) button.setAttribute('aria-pressed', String(button.textContent === category));
    for (const item of catalog.items || []) {
      const domain = Object.keys(groups).find(key => groups[key].includes(item.recipe)) || 'Оснащение';
      if (!item.military || domain !== category || item.available === false) continue;
      const models = item.variants?.length ? item.variants.filter(model => model.unlocked) : [item];
      for (const model of models) {
        if (!obsolete.checked && model.year && model.year < 1990) continue;
        const button = action(list, model.name, () => selectModel(item, model));
        button.append(el('small', {}, money(item.cost, 2)));
        if (!model.photo)button.prepend(icon(item.recipe));
        if (model.photo) button.prepend(el('img', {src:window.equipmentPhotoUrl(model.photo), alt:'', loading:'lazy'}));
      }
    }
    if (!list.children.length) list.append(el('small', {}, 'Доступных моделей пока нет.'));
  }
  let selected = 'Бронетехника';
  for (const name of Object.keys(groups)) action(tabs, name, () => { selected = name; render(name); });
  obsolete.onchange = () => render(selected);
  render(selected);
}

export async function armyPanel() {
  if (!ensureState()) return;
  const units = (ui.state.units || []).map(normUnit);
  const p = ui.state.production || {};
  const b = panelHead('Вооружённые силы');
  const top = el('div', { style: { display: 'flex', gap: '6px', flexWrap: 'wrap', marginBottom: '6px' } });
  b.querySelector('h2').append(flag(ui.state.player,ui.state.player_country.flag));
  const staff = ui.state.player_country.special_groups || [];
  const scheduled = Object.values(ui.state.conflicts || {}).filter(x => x.pending);
  if (staff.length || scheduled.length) {
    const box = el('div',{style:{padding:'10px',borderLeft:'2px solid #72c8bc',background:'#152633',marginBottom:'10px'}});
    box.append(el('strong',{},'Штаб'));
    for (const g of staff) box.append(el('div',{},g.kind+' «'+g.name+'» · '+(g.office ? 'Офис '+g.office : 'Без офиса')));
    for (const x of scheduled) box.append(el('div',{},x.pending.label));
    b.append(box);
  }
  const totals=new Map();
  let totalPersonnel=0;
  for(const u of units) {
    if (Number.isFinite(u.personnel)) totalPersonnel+=u.personnel;
    if (u.composition.length) {
      for (const part of u.composition) totals.set(part.kind,(totals.get(part.kind)||0)+part.quantity);
    } else {
      totals.set(u.kind,(totals.get(u.kind)||0)+u.quantity);
    }
  }
  const grid=el('div',{class:'armyStrength',style:{display:'flex',gap:'4px',flexDirection:'column'}});
  b.append(grid);
  if (totalPersonnel) {
    const button=el('div',{dataset:{strength:'personnel'}},'Личный состав · '+fmt(totalPersonnel,0)+' чел.');
    grid.append(button);
  }
  for(const [kind,total] of totals){
    const button=el('div',{dataset:{strength:kind}},
      (KIND_LABEL[kind]||kind)+' · '+fmt(total,0)+' ед.');
    grid.append(button);
  }
  b.append(top);
  action(top, 'Исследование', () => showFleet(''), 'blue');
  productionBoard(b, p);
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
    card.onclick = event => {
      const sel = M.selected;
      if (!event.shiftKey) sel.clear();
      if (sel.has(u.id)) sel.delete(u.id);
      else sel.add(u.id);
      try { M.redraw(); } catch { /* ignore */ }
      try { if (M.view?.setView) M.view.setView([u.y, u.x], 8.5); } catch { /* ignore */ }
      unitPanel([...sel]);
    };
    box().append(card);
  }
  note('Выберите формирование и нажмите правой кнопкой на карте: дальние маршруты прокладываются по дорогам, короткий путь вне дорог медленнее. Чужая территория требует действующего соглашения о транзите. Сухопутные части не проходят через открытое море; переправы и небольшие озёра доступны только БМП и другим гусеничным боевым машинам пехоты.');
}

async function reload() {
  try { const st = await get('/api/game/state'); adoptState(st); } catch (e) { toast(errorText(e)); }
}

async function equipmentEditor(parent, unitId) {
  const section = el('div', { style: { marginTop: '12px' } });
  parent.append(section);
  section.append(el('h3', {}, 'Состав техники'), el('small', {}, 'Снятая техника возвращается на склад.'));
  try {
    const catalog = await get('/api/production/catalog');
    if (!section.isConnected) return;
    const unit = (ui.state.units || []).find(item => item.id === unitId);
    if (!unit) return;
    const equipment = (unit.composition || []).filter(part => part && part.kind && part.name);
    if (equipment.length) {
      for (const part of equipment) {
        const row = el('div', { style: { display: 'flex', justifyContent: 'space-between', gap: '8px', alignItems: 'center', margin: '5px 0' } });
        row.append(el('span', {}, `${KIND_LABEL[part.kind] || part.kind} · ${part.name} · ${fmt(part.quantity, 0)} ед.`));
        action(row, 'Снять 1', async () => {
          const result = await post('/api/units/equipment/remove', {
            unit_id: unitId, recipe: part.kind, model: part.name, quantity: 1,
          });
          adoptState(result.state);
          unitPanel([unitId]);
        });
        section.append(row);
      }
    } else {
      section.append(el('small', {}, 'Техники в составе пока нет.'));
    }

    const choices = [];
    for (const item of catalog.items || []) {
      if (!['tank', 'apc', 'artillery', 'aircraft', 'helicopter', 'missile', 'ship',
        'drone', 'air_defense', 'launcher'].includes(item.recipe)) continue;
      const variants = item.variants || [];
      if (variants.length) {
        for (const variant of variants) {
          const stock = Number(catalog.model_stock?.[item.recipe]?.[variant.name] || 0);
          if (stock > 0) choices.push({ recipe: item.recipe, model: variant.name, stock });
        }
      } else {
        for (const variant of item.variants || []) {
          const stock = Number(catalog.model_stock?.[item.recipe]?.[variant.name] || 0);
          if (stock > 0) choices.push({ recipe: item.recipe, model: variant.name, stock });
        }
        const stock = Number(catalog.model_stock?.[item.recipe]?.[item.recipe] || 0);
        if (stock > 0) choices.push({ recipe: item.recipe, model: item.recipe, stock, label: item.name });
      }
    }
    const form = el('div', { style: { display: 'flex', gap: '6px', alignItems: 'center', flexWrap: 'wrap', marginTop: '8px' } });
    const model = el('select', { 'aria-label': 'Модель техники' });
    for (const choice of choices) {
      const label = choice.label || choice.model;
      model.append(el('option', { value: JSON.stringify([choice.recipe, choice.model]) },
        `${label} · склад ${fmt(choice.stock, 0)}`));
    }
    const quantity = el('input', { type: 'number', min: 1, step: 1, value: 1, style: { width: '66px' } });
    const add = action(form, 'Добавить в формирование', async () => {
      const choice = choices[model.selectedIndex];
      if (!choice) return toast('На складе нет доступной техники');
      const amount = Number(quantity.value);
      if (!Number.isInteger(amount) || amount < 1 || amount > choice.stock) {
        return toast(`Введите количество от 1 до ${choice.stock}`);
      }
      const result = await post('/api/units/equipment/add', {
        unit_id: unitId, recipe: choice.recipe, model: choice.model, quantity: amount,
      });
      adoptState(result.state);
      unitPanel([unitId]);
    }, 'blue');
    if (!choices.length) {
      model.append(el('option', { value: '' }, 'Нет техники на складе'));
      quantity.disabled = true;
      add.disabled = true;
      section.append(el('small', {}, 'Сначала произведите технику в разделе «Производство».'));
    }
    form.prepend(model, quantity);
    section.append(form);
  } catch (e) {
    toast(`Не удалось загрузить склад техники: ${errorText(e)}`);
  }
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
  const b = panelHead(units.length === 1 ? 'Формирование' : 'Выбрано · ' + units.length);
  b.querySelector('#close').onclick = () => {
    M.selected.clear();
    window.panel(-1);
    M.redraw();
  };
  setNavNone();
  const selected = el('div', {class:'selectionSummary'});
  b.append(selected);
  for (const unit of units) {
    const status = unit.goal ? 'В пути · ' + unit.goal.eta_days + ' дн.' : 'На месте';
    selected.append(el('strong', {}, unit.tag), el('small', {}, [unit.region, status, 'Состояние ' + fmt(unit.hp,0) + '%'].filter(Boolean).join(' · ')));
  }
  note('ПКМ по карте — маршрут · Shift — добавить к группе');
  const row = el('div', { style: { display: 'flex', gap: '6px', flexWrap: 'wrap', marginTop: '8px' } });
  b.append(row);
  action(row, 'Остановить', async () => {
    const res = await post('/api/units/stop', { unit_ids: units.map(u => u.id) });
    adoptState(res.state);
    toast('Остановка в очереди');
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
    const details = el('details', {}, el('summary', {}, 'Состав и оснащение'));
    b.append(details);
    details.addEventListener('toggle', () => {
      if (details.open && details.childElementCount === 1) equipmentEditor(details, units[0].id);
    });
  }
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
    toast(`Маршрут в очереди · ${res.units?.length || ids.length} формирований`);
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
  toast('Остановка в очереди');
}
