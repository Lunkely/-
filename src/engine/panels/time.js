/* Time control: preview, advance with interrupts, cancel, summary, rollback, branch. */
import { M, box, el, esc, fmt, toast, errorText, get, post, ApiError } from '../api.js';
import { ui, adoptState, dateAt, dateIso, dayFromIso, scenario, currency, countryName } from '../store.js';
import { panelHead, line, stat, action, chip, note, ensureState, money, sectionTitle } from './base.js';
import { summaryPanel } from './countries.js';

const PRESETS = [
  ['1 день', 1], ['3 дня', 3], ['1 неделя', 7], ['2 недели', 14],
  ['1 месяц', 30], ['3 месяца', 90], ['6 месяцев', 180], ['1 год', 365],
];

let presetDays = 30;
let targetDate = '';
let stops = { event: true, project: true, crisis: false, election: false, budget: false };
let previewData = null;

function stopLabels() {
  return [
    ['event', 'Важные события'],
    ['project', 'Завершение проекта'],
    ['crisis', 'Кризис'],
    ['election', 'Выборы'],
    ['budget', 'Исчерпание казны'],
  ];
}

export async function timePanel() {
  if (!ensureState()) return;
  if (ui.advanceBusy) { renderAdvanceBusy(); return; }
  if (ui.lastReport && !ui._reportDismissed) { return reportPanel(ui.lastReport); }
  const b = panelHead('Перемотка времени', `${dateAt(ui.state.day)} · день ${ui.state.day} · ${scenario() === 'world2026' ? 'сценарий 2026' : 'сценарий 2024'}`);
  const modes = el('div', { style: { display: 'flex', gap: '6px', flexWrap: 'wrap', marginBottom: '8px' } });
  b.append(modes);
  const presetsRow = el('div', { id: 'timePresets' });
  const customRow = el('div', { id: 'timeCustom' });
  b.append(presetsRow, customRow);

  const renderPresets = () => {
    presetsRow.replaceChildren();
    presetsRow.append(el('div', { style: { fontSize: '11px', color: '#8fb4c4', margin: '4px 0' } }, 'Быстрый период'));
    const grid = el('div', { style: { display: 'flex', gap: '5px', flexWrap: 'wrap' } });
    presetsRow.append(grid);
    for (const [label, d] of PRESETS) {
      const on = !targetDate && presetDays === d;
      const btn = el('button', { class: on ? 'blue' : '', onclick: () => { presetDays = d; targetDate = ''; previewData = null; renderAll(); } }, label);
      btn.dataset.days = String(d);
      grid.append(btn);
    }
    customRow.replaceChildren();
    const customWrap = el('div', { style: { display: 'flex', gap: '6px', alignItems: 'center', flexWrap: 'wrap', marginTop: '6px' } });
    customWrap.append(el('span', { style: { fontSize: '12px' } }, 'Свой срок:'));
    const num = el('input', { type: 'number', min: 1, max: 15000, value: String(presetDays), style: { width: '78px' }, id: 'customDays' });
    num.onchange = () => { const v = Math.max(1, Math.min(15000, Number(num.value) || 1)); presetDays = v; targetDate = ''; previewData = null; renderAll(); };
    customWrap.append(num, el('span', { style: { fontSize: '12px' } }, 'дн.'));
    const dateInp = el('input', { type: 'date', id: 'untilDate', value: targetDate || dateIso(ui.state.day + presetDays) });
    const minIso = dateIso(ui.state.day + 1);
    dateInp.min = minIso;
    dateInp.onchange = () => {
      const iso = dateInp.value;
      if (!iso) { targetDate = ''; renderAll(); return; }
      const d = dayFromIso(iso);
      if (d == null || d <= ui.state.day) { toast('Дата должна быть позже текущей'); dateInp.value = dateIso(ui.state.day + presetDays); return; }
      targetDate = iso;
      presetDays = d - ui.state.day;
      previewData = null;
      renderAll();
    };
    customWrap.append(el('span', { style: { fontSize: '12px' } }, 'до даты:'), dateInp);
    customRow.append(customWrap);
  };

  const renderAll = () => {
    renderPresets();
    renderStopAndPreview();
  };

  function selectedDays() {
    if (targetDate) {
      const d = dayFromIso(targetDate);
      return d != null ? d - ui.state.day : presetDays;
    }
    return presetDays;
  }

  const stopWrap = el('div', { id: 'timeStops' });
  const previewWrap = el('div', { id: 'timePreview', style: { marginTop: '8px' } });
  b.append(stopWrap, previewWrap);
  const advRow = el('div', { id: 'timeAdvanceRow', style: { display: 'flex', gap: '6px', flexWrap: 'wrap', marginTop: '10px' } });
  b.append(advRow);

  function renderStopAndPreview() {
    stopWrap.replaceChildren();
    stopWrap.append(el('div', { style: { fontSize: '11px', color: '#8fb4c4', margin: '8px 0 4px' } }, 'Остановить перемотку при:'));
    for (const [key, label] of stopLabels()) {
      const lab = el('label', { style: { display: 'flex', gap: '6px', alignItems: 'center', fontSize: '12px', margin: '3px 0' } });
      const cb = el('input', { type: 'checkbox' });
      cb.checked = !!stops[key];
      cb.onchange = () => { stops[key] = cb.checked; };
      lab.append(cb, document.createTextNode(label));
      stopWrap.append(lab);
    }
    previewWrap.replaceChildren();
    const days = selectedDays();
    previewWrap.append(el('div', { style: { fontSize: '12px', color: '#ade3da', marginBottom: '3px' } }, `Период: ${fmt(days, 0)} дн. · до ${dateAt(ui.state.day + days)}`));
    if (days >= 1) {
      previewWrap.append(el('small', {}, 'Оценка экономики на конец периода…'));
      get('/api/game/preview?days=' + Math.min(3650, days)).then(p => {
        if (selectedDays() !== days) return;
        previewData = p;
        previewWrap.replaceChildren();
        previewWrap.append(el('div', { style: { fontSize: '12px', color: '#ade3da', marginBottom: '3px' } }, `Период: ${fmt(days, 0)} дн. · до ${dateAt(ui.state.day + days)}`));
        previewWrap.append(el('small', {}, `Прогноз: доходы ${money(p.revenue, 1)} · расходы ${money(p.spending, 1)} · проценты ${money(p.interest, 1)} · баланс ${p.balance >= 0 ? '+' : ''}${money(p.balance, 1)} · казна ≈ ${money(p.cash, 1)}`));
      }).catch(() => {
        previewWrap.replaceChildren();
        previewWrap.append(el('div', { style: { fontSize: '12px', color: '#ade3da', marginBottom: '3px' } }, `Период: ${fmt(days, 0)} дн. · до ${dateAt(ui.state.day + days)}`));
      });
    }
    advRow.replaceChildren();
    const btn = action(advRow, `Перемотать ${fmt(days, 0)} дн.`, () => doAdvance(days), 'blue');
    btn.id = 'advanceBtn';
    action(advRow, 'Сохранить игру', async () => {
      const out = await post('/api/game/save', {});
      adoptState(out.state);
      toast('Сохранено: ' + (out.meta?.name || ''));
    });
    action(advRow, 'Журнал', () => window.MEngine?.journal());
    action(advRow, 'Меню и снимки', () => window.MEngine?.openMenu('saves'));
  }

  renderAll();
  const shots = await loadSnapshots();
  renderSnapshots(b, shots);
  note('Перемотка выполняется серверным движком по дням: экономика, строительство, производство, движение войск, выборы и события. Большие периоды могут занять несколько секунд — перемотку можно прервать кнопкой отмены.');
}

function renderAdvanceBusy() {
  const b = panelHead('Перемотка времени', 'Движок обрабатывает дни…');
  b.append(el('div', { style: { display: 'flex', alignItems: 'center', gap: '10px', margin: '12px 0' } },
    el('span', { class: 'spinner', style: { width: '18px', height: '18px', border: '2px solid #ffffff33', borderTopColor: '#8fd4c8', borderRadius: '50%', display: 'inline-block', animation: 'spin 0.9s linear infinite' } }),
    el('span', {}, 'Идёт симуляция. Вы можете прервать перемотку — прогресс до последнего дня сохранится.')));
  action(b, 'Отменить перемотку', async () => {
    try { await post('/api/game/cancel', {}); toast('Запрошена отмена…'); }
    catch (e) { toast(errorText(e)); }
  }, 'blue');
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
    ui.lastReport = res.summary;
    ui.advanceBusy = false;
    if (res.summary?.days === 0) toast('Время не продвинулось');
    reportPanel(res.summary);
  } catch (e) {
    ui.advanceBusy = false;
    toast('Ошибка перемотки: ' + errorText(e));
    timePanel();
  }
}

function reportPanel(summary) {
  const s = summary || {};
  const b = panelHead('Итоги перемотки', `${s.from_label || dateAt(s.from_day || ui.state.day)} → ${s.to_label || dateAt(s.to_day || ui.state.day)}`);
  stat('Прошло дней', `${fmt(s.days || 0, 0)}${s.stop_reason ? ' · остановка: ' + (s.stop_detail || s.stop_reason) : ''}`);
  if (s.delta && Object.keys(s.delta).length) {
    const names = { gdp: 'ВВП', cash: 'Казна', debt: 'Долг', debt_pct: 'Долг % ВВП', stability: 'Стабильность', inflation: 'Инфляция', unemployment: 'Безработица', life: 'Уровень жизни', gov_support: 'Поддержка' };
    const bits = Object.entries(s.delta).filter(([k]) => names[k]).map(([k, v]) => `${names[k]} ${v >= 0 ? '+' : ''}${fmt(v, 2)}`);
    if (bits.length) stat('Изменения', bits.join(' · '));
  }
  if ((s.projects || []).length) {
    sectionTitle('Завершённые проекты', String(s.projects.length));
    for (const p of s.projects) line(`${p.type === 'order' ? 'Заказ' : 'Объект'}: ${p.name}${p.region ? ' · ' + p.region : ''}${p.quantity ? ' × ' + p.quantity : ''}`, true);
  }
  const operations = s.operations || {};
  if (operations.construction?.length) {
    sectionTitle('Строительство продолжается', String(operations.construction.length));
    for (const p of operations.construction.slice(0, 10)) {
      line(`${p.name}${p.region ? ' · ' + p.region : ''} · ${p.progress}% · ${p.paused ? 'пауза' : `${p.days_left} дн.`}`, true);
    }
  }
  if (operations.production_orders?.length) {
    sectionTitle('Производственные заказы', String(operations.production_orders.length));
    for (const p of operations.production_orders.slice(0, 10)) line(`${p.name} × ${p.quantity} · ${p.days_left} дн.`, true);
  }
  if (operations.production_lines) {
    const p = operations.production_lines;
    stat('Линии / личный состав', `${p.used}/${p.capacity} занято · свободно ${p.free} · ${fmt(operations.manpower_available, 0)}`);
  }
  if (operations.shortages?.length) {
    sectionTitle('Риски и нехватка');
    for (const shortage of operations.shortages) line(shortage, true);
  }
  if (s.news_generation) {
    const g = s.news_generation;
    stat('Новости хода', `${g.count || 0} · ${g.source === 'ai' ? 'ИИ' : 'контекстный резервный режим'}${g.accepted_by_model ? ` · правдоподобных принято ${g.accepted_by_model}` : ''}`);
    if (g.warning) note(g.warning);
  }
  if ((s.events || []).length) {
    sectionTitle('События периода', String(s.events.length));
    for (const e of s.events) {
      const d = el('div', { style: { padding: '4px 0', borderBottom: '1px solid #ffffff0c' } });
      d.append(el('div', { style: { fontWeight: 600, fontSize: '13px' } }, e.title || e.text || ''));
      if (e.text && e.text !== e.title) d.append(el('small', {}, e.text));
      b.append(d);
    }
  }
  if ((s.new_news || []).length) {
    sectionTitle('Новые публикации', String(s.new_news.length));
    for (const n of s.new_news.slice(0, 12)) line(`${n.date_label || ''} · ${n.title || ''}`, true);
  }
  const row = el('div', { style: { display: 'flex', gap: '6px', flexWrap: 'wrap', marginTop: '10px' } });
  b.append(row);
  action(row, 'Продолжить перемотку', () => { ui._reportDismissed = true; ui.lastReport = null; timePanel(); }, 'blue');
  if ((s.events || []).some(e => e.choices?.length && e.decision_status === 'pending')) {
    action(row, 'Решить события', () => window.panel(2));
  }
  action(row, 'Журнал', () => window.MEngine?.journal());
  action(row, 'Откатить ход', async () => {
    const snaps = await loadSnapshots();
    if (!snaps.length) return toast('Снимков нет');
    const target = snaps.find(x => x.day === s.from_day) || snaps[0];
    if (!confirm(`Откатить игру к «${target.label}» (${target.date || dateAt(target.day)})?`)) return;
    try {
      const res = await post('/api/game/rollback', { snapshot_id: target.id });
      adoptState(res.state);
      ui.lastReport = null;
      toast('Игра откатена к ' + (target.date || dateAt(target.day)));
      timePanel();
    } catch (e) { toast(errorText(e)); }
  });
  action(row, 'Снимки и ветви', () => window.MEngine?.openMenu('saves'));
}

async function loadSnapshots() {
  try {
    const res = await get('/api/game/snapshots?limit=24');
    return res.snapshots || [];
  } catch { return ui.state?.snapshots || []; }
}

function renderSnapshots(b, snaps) {
  sectionTitle('Точки сохранения и отката', `${snaps.length}`);
  const row = el('div', { style: { display: 'flex', gap: '6px', flexWrap: 'wrap', marginBottom: '6px' } });
  b.append(row);
  action(row, 'Создать снимок', async () => {
    const label = prompt('Название снимка', 'Ручная точка · ' + dateAt(ui.state.day));
    if (label === null) return;
    const res = await post('/api/game/snapshot', { label: label.trim() || 'Ручная точка' });
    adoptState(res.state);
    toast('Снимок создан');
    timePanel();
  });
  action(row, 'Новая ветвь истории', async () => {
    const name = prompt('Название новой ветви (альтернативная история)', `${ui.state.player_country?.name || ''} · ветвь ${dateAt(ui.state.day)}`);
    if (name === null) return;
    try {
      const res = await post('/api/game/branch', { name: name.trim() || undefined });
      adoptState(res.state);
      ui.lastReport = null;
      toast('Создана ветвь: ' + (res.result?.name || res.result?.id || ''));
      timePanel();
    } catch (e) { toast(errorText(e)); }
  });
  if (!snaps.length) { note('Снимков пока нет — они создаются автоматически перед перемоткой.'); return; }
  for (const s of snaps.slice(0, 12)) {
    const d = el('div', { style: { padding: '6px 0', borderBottom: '1px solid #ffffff10' } });
    d.append(el('div', { class: 'stat' }, el('span', {}, `${s.label || 'Снимок'}`), el('b', {}, s.date || dateAt(s.day))));
    const r = el('div', { style: { display: 'flex', gap: '5px', flexWrap: 'wrap', marginTop: '4px' } });
    d.append(r);
    action(r, 'Откатить', async () => {
      if (!confirm(`Откатить игру к «${s.label}» (${s.date || dateAt(s.day)})?`)) return;
      try {
        const res = await post('/api/game/rollback', { snapshot_id: s.id });
        adoptState(res.state);
        ui.lastReport = null;
        toast('Игра откатена к ' + (s.date || dateAt(s.day)));
        timePanel();
      } catch (e) { toast(errorText(e)); }
    });
    action(r, 'Ветвь отсюда', async () => {
      const name = prompt('Название ветви', `Ветвь от ${s.date || dateAt(s.day)}`);
      if (name === null) return;
      try {
        const res = await post('/api/game/branch', { snapshot_id: s.id, name: name.trim() || undefined });
        adoptState(res.state);
        ui.lastReport = null;
        toast('Создана ветвь: ' + (res.result?.name || res.result?.id || ''));
        timePanel();
      } catch (e) { toast(errorText(e)); }
    });
    b.append(d);
  }
}

export function calendar() {
  return timePanel();
}
